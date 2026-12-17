"""The `ConversationStore` port backed by PostgreSQL through the Django ORM (AD-10, AD-15, AD-16).

Every value that leaves this module is a core type (`UUID`, `Exchange`, `PageEvent`): no model or queryset reaches the
core.
"""

import logging
from datetime import datetime
from decimal import Decimal
from uuid import UUID

from django.db import transaction
from django.db.models import Case, Count, Q, Sum, TextField, Value, When

from assistant.core.answer_cache import answer_key
from assistant.core.ports import Exchange, PageEvent, RouteHistory, TurnRecord, Usage
from assistant.core.pricing import UnknownModelError, ceiling_cost_eur, cost_eur, priced_eur
from assistant.core.turn import COMPLEX, ROUTE_COMPLEX, Reason
from assistant.persistence.models import Conversation, Message
from assistant.persistence.models import PageEvent as PageEventRow

logger = logging.getLogger(__name__)


class DjangoConversationStore:
    def __init__(self, prices):
        # The configuration object built in config/settings, as `pricing.cost_eur` takes it (AD-11, AD-15)
        self._prices = prices

    def open(self, conversation_id: UUID | None) -> UUID:
        if conversation_id is not None and Conversation.objects.filter(pk=conversation_id).exists():
            return conversation_id
        return Conversation.objects.create().id

    def recent_exchanges(self, conversation_id: UUID, limit: int) -> tuple[Exchange, ...]:
        # `answered` only (AD-16): a turn that ended in `injection`, `off_topic` or `withheld` is never recalled, so a
        # stopped attack never reaches the answering model as history (FR94); its question is still stored
        rows = (
            Message.objects.filter(conversation_id=conversation_id, reason=Reason.ANSWERED)
            # A trigger turn's question is empty by design (AD-38); any other empty question was purged
            .exclude(Q(question='') & (Q(trigger__isnull=True) | Q(trigger='')))
            .exclude(answer__isnull=True)
            .exclude(answer='')
            .order_by('-created_at', '-id')  # the id only makes ties deterministic
            .values_list('question', 'answer', 'created_at', 'trigger', 'page_path')[:limit]
        )
        # `at` is the stored `created_at`, when the turn started (AD-39)
        return tuple(
            Exchange(question=question, answer=answer, at=at, trigger=trigger or None, page_path=page_path or None)
            for question, answer, at, trigger, page_path in reversed(rows)
        )

    def forget(self, conversation_id: UUID) -> None:
        # As `purge_texts` empties them, at the visitor's request and for this conversation only (FR72, AD-40): every
        # row and every other field stays, and a lead is never touched
        with transaction.atomic():
            Message.objects.filter(conversation_id=conversation_id).update(
                question='',
                answer=Case(When(answer__isnull=True, then=Value(None)), default=Value(''), output_field=TextField()),
                # Phase 6 (AD-51): the keys are hashes of the question; the tool deleted their entries first (AD-40)
                cache_keys=None,
            )
            PageEventRow.objects.filter(conversation_id=conversation_id).exclude(page_path='').update(page_path='')

    def cache_keys(self, conversation_id: UUID) -> tuple[str, ...]:
        rows = Message.objects.filter(conversation_id=conversation_id, cache_keys__isnull=False).values_list(
            'cache_keys', flat=True
        )
        keys = (key for row in rows if isinstance(row, list) for key in row if isinstance(key, str) and key)
        return tuple(dict.fromkeys(keys))

    def memory_offered(self, conversation_id: UUID) -> bool:
        # An answered message that showed the offer (AD-43): a static reply shows no button. The purge and `forget`
        # keep the flag, which holds no visitor text
        return Message.objects.filter(
            conversation_id=conversation_id, reason=Reason.ANSWERED, memory_offer=True
        ).exists()

    def route_history(self, conversation_id: UUID) -> RouteHistory:
        # Every message of the conversation, whatever its reason (AD-16, AD-53): a complex question stays complex after
        # a static reply, and a strong call is a strong turn even when the turn then ended otherwise. A turn served
        # without a call has no model id, so it is never a strong turn
        totals = Message.objects.filter(conversation_id=conversation_id).aggregate(
            complex_before=Count('id', filter=Q(guard_complexity=COMPLEX)),
            strong_turns=Count('id', filter=Q(route=ROUTE_COMPLEX, model_id__isnull=False)),
        )
        return RouteHistory(complex_before=bool(totals['complex_before']), strong_turns=totals['strong_turns'])

    def save_events(self, conversation_id: UUID, events: tuple[PageEvent, ...]) -> None:
        rows = [
            PageEventRow(conversation_id=conversation_id, event_id=event.id, page_path=event.path, occurred_at=event.at)
            for event in events
        ]
        # An event already stored (a retried request) is left as it is
        PageEventRow.objects.bulk_create(rows, ignore_conflicts=True)

    def recent_events(self, conversation_id: UUID, limit: int) -> tuple[PageEvent, ...]:
        if limit < 1:
            return ()
        rows = (
            PageEventRow.objects.filter(conversation_id=conversation_id)
            .exclude(page_path='')
            .order_by('-occurred_at', '-id')
            .values_list('event_id', 'page_path', 'occurred_at')[:limit]
        )
        return tuple(PageEvent(id=event_id, path=path, at=at) for event_id, path, at in reversed(rows))

    def save(self, record: TurnRecord) -> None:
        turn = record.turn
        usages = turn.usages
        knowledge = turn.knowledge
        knowledge_usages = knowledge.usages if knowledge is not None else ()
        # The turn that forgot the conversation is saved with its text emptied too (AD-40)
        question, answer = turn.question, record.answer
        if turn.forgotten:
            question, answer = '', None if answer is None else ''
        # Fixed now, never recomputed: a later price change does not rewrite past spend (AD-15). Each component is null
        # when the turn made no such call. An answering component whose price is unknown is null too (its tokens are on
        # the row, and the spend counts them at the ceiling); a classifier or embedding one is stored at the ceiling,
        # since its tokens are not. The total is null whenever any price was unknown (`cost_unknown`)
        answering, answering_known = self._component_eur(usages)
        embedding, embedding_known = self._component_eur(knowledge_usages)
        classifier, classifier_known = self._component_eur(turn.guard_usages)
        components = {
            'cost_answering_eur': answering if answering_known else None,
            'cost_embedding_eur': embedding,
            'cost_classifier_eur': classifier,
        }
        all_usages = (*usages, *knowledge_usages, *turn.guard_usages)
        cost = None
        if all_usages:
            if answering_known and embedding_known and classifier_known:
                cost = sum((value for value in components.values() if value is not None), Decimal(0))
            else:
                self._warn_cost_unknown(turn.conversation_id, all_usages)
        Message.objects.create(
            id=turn.message_id,
            conversation_id=turn.conversation_id,
            created_at=turn.started_at,
            question=question,
            answer=answer,
            page_language=turn.page_language,
            page_path=turn.page_path,
            reason=Reason(record.reason).value,
            error_kind=record.error_kind,
            # A turn that made no model call leaves the model, tokens and cost null (AD-8)
            model_id=usages[-1].model_id if usages else None,
            input_tokens=sum(usage.input_tokens for usage in usages) if usages else None,
            output_tokens=sum(usage.output_tokens for usage in usages) if usages else None,
            # Phase 6 (FR114, AD-8): the answering model's cache tokens, apart from its uncached input
            cache_write_tokens=sum(usage.cache_write_tokens for usage in usages) if usages else None,
            cache_read_tokens=sum(usage.cache_read_tokens for usage in usages) if usages else None,
            latency_ms=record.latency_ms,
            # It includes the calls spent finding the knowledge (a question's embedding) and, from phase 5, the input
            # guardrail's own calls; the model and tokens above stay the answering model's. From phase 6 (FR134) it is
            # also stored by component
            cost_eur=cost,
            **components,
            cut_off=turn.cut_off,
            prompt_version=turn.prompt_version,
            prompt_hash=turn.prompt_hash,
            source_ids=list(knowledge.source_ids) if knowledge is not None else None,
            index_version=knowledge.index_version if knowledge is not None else None,
            # Null when the turn never looked for knowledge (kill switch, budget)
            knowledge_degraded=knowledge.degraded if knowledge is not None else None,
            knowledge_degraded_kind=knowledge.degraded_kind if knowledge is not None else None,
            # Only an answered turn cites; an empty list when it cited nothing, null for any other reason
            cited_source_ids=list(turn.cited_source_ids) if record.reason == Reason.ANSWERED else None,
            # One entry per tool call, never a result or a lead's details (AD-34); null when the turn called none
            tool_calls=[call.as_dict() for call in turn.tool_calls] if turn.tool_calls else None,
            catalog_version=turn.catalog_version,
            # A trigger turn stores an empty question and the trigger's id (AD-38)
            trigger=None if turn.trigger is None else turn.trigger.id,
            # Only an answered turn shows the offer (AD-43)
            memory_offer=turn.memory_offer and record.reason == Reason.ANSWERED,
            # Phase 5 (AD-8, AD-45, AD-46): the deciding check and the dropped fields by name, never the text judged;
            # null when no guardrail decided (kill switch, budget). A withheld turn's check, `confidential_term`, is
            # derived from its reason and never names the term
            guard_check=record.guard_check,
            dropped_fields=list(turn.dropped_fields) if turn.guard_verdict is not None else None,
            guard_fell_open=turn.guard_fell_open,
            # Phase 6 (FR134): the classifier's `simple` or `complex`; null when it labelled nothing
            guard_complexity=turn.guard_complexity,
            # Phase 6 (FR134, AD-53): why the router chose the model; null when the turn ended before it
            route=turn.route,
            guard_version=turn.guard_version,
            guard_hash=turn.guard_hash,
            # Story 16.7 (NFR29): the reading-context fields the turn carried, by name; their text is never stored
            reading_context=list(turn.reading_context()),
            # Phase 6 (AD-8, AD-52): the embedding cache's outcome; null when no cache was consulted
            embedding_cache=knowledge.embedding_cache if knowledge is not None else None,
            # Story 20.2 (FR134, AD-8, AD-50): the answer cache's lookup and write
            cache_lookup=turn.cache_lookup,
            cache_write=turn.cache_write,
            # Phase 6 (AD-40, AD-51): the entries the turn read or wrote, by key; none on the turn that forgot, whose
            # own entry the runner deletes after the last stage
            cache_keys=_cache_keys(turn),
        )

    def spend_eur(self, start: datetime, end: datetime) -> Decimal:
        unpriced = Q(cost_eur__isnull=True)
        # Of those, the rows whose answering calls have no recorded cost: their tokens count at the ceiling
        unpriced_answering = unpriced & Q(cost_answering_eur__isnull=True)
        totals = Message.objects.filter(created_at__gte=start, created_at__lt=end).aggregate(
            priced=Sum('cost_eur'),
            unpriced_input=Sum('input_tokens', filter=unpriced_answering),
            unpriced_output=Sum('output_tokens', filter=unpriced_answering),
            unpriced_cache_write=Sum('cache_write_tokens', filter=unpriced_answering),
            unpriced_cache_read=Sum('cache_read_tokens', filter=unpriced_answering),
            unpriced_answering=Sum('cost_answering_eur', filter=unpriced),
            unpriced_classifier=Sum('cost_classifier_eur', filter=unpriced),
            unpriced_embedding=Sum('cost_embedding_eur', filter=unpriced),
        )
        # Sum skips nulls: a static reply or an error before any model call (no tokens) adds nothing
        spend = totals['priced'] or Decimal(0)
        # A row saved without a cost (`cost_unknown`) counts its recorded components, and its answering tokens, cache
        # tokens included, at the highest configured prices when its answering cost is null, so the spend errs high
        # (AD-15); the rows themselves keep their null cost
        unpriced = Usage(
            model_id='',
            input_tokens=totals['unpriced_input'] or 0,
            output_tokens=totals['unpriced_output'] or 0,
            stop_reason='',
            cache_write_tokens=totals['unpriced_cache_write'] or 0,
            cache_read_tokens=totals['unpriced_cache_read'] or 0,
        )
        if unpriced.input_tokens or unpriced.output_tokens or unpriced.cache_write_tokens or unpriced.cache_read_tokens:
            spend += ceiling_cost_eur(unpriced, self._prices)
        for name in ('unpriced_answering', 'unpriced_classifier', 'unpriced_embedding'):
            spend += totals[name] or Decimal(0)
        return spend

    def _component_eur(self, usages):
        """The calls' cost and whether every price was known: None when there are none; when one has no price (a
        model, or cache tokens), the cost with that call at the ceiling (`priced_eur`), never as free."""
        if not usages:
            return None, True
        try:
            return sum((cost_eur(usage, self._prices) for usage in usages), Decimal(0)), True
        except UnknownModelError:
            return sum((priced_eur(usage, self._prices) for usage in usages), Decimal(0)), False

    @staticmethod
    def _warn_cost_unknown(conversation_id, usages):
        # The message is still saved, with its tokens: losing the row would lose the spend too
        logger.warning(
            'cost_unknown',
            extra={
                'event': 'cost_unknown',
                'conversation_id': str(conversation_id),
                'model_ids': [usage.model_id for usage in usages],
            },
        )


def _cache_keys(turn):
    """The keys the message records: the embedding entry the turn read or wrote, and the answer entry it was served
    from or stored (story 20.2); null when there are none or the turn forgot its conversation (AD-40)."""
    knowledge = turn.knowledge
    keys = [knowledge.embedding_cache_key] if knowledge is not None and knowledge.embedding_cache_key else []
    if answer_key(turn):
        keys.append(turn.cache_key)
    return keys if keys and not turn.forgotten else None
