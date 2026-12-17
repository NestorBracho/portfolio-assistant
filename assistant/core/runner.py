"""Runs one chat turn through an ordered tuple of stages and always records it (AD-3, AD-5, AD-16).

From Epic 15 a turn may bring page events (AD-37): the runner keeps those the catalog knows as significant events,
stores them in the conversation, and shows the last `HISTORY_EVENT_LIMIT` stored events beside the history, outside
`HISTORY_LIMIT`. An unknown id is dropped and logged by id only; a failure storing or reading events never fails the
turn.

A turn may also start from a catalog trigger instead of a question (AD-38): the runner checks the id before anything
is opened or stored, and raises `UnknownTrigger` when it is not a trigger the catalog knows. The turn then runs every
stage with an empty question and the entry on `turn.trigger`. An earlier trigger turn comes back in the history with
its labelled note in place of the empty question; one whose trigger the catalog no longer knows is left out.

Each exchange of the history keeps its time and page, and the runner marks those of an earlier visit (AD-39): walking
back from the turn's start, the first gap between two times longer than `visit_gap` ends this visit, and every
exchange before it belongs to an earlier one. An exchange whose time is unknown is never marked and does not break the
chain. The conversation id is the only identity: nothing more is stored about the visitor.

From Epic 16 (AD-43) a turn carries the visitor's memory state as the request said it (`on`, `off` or `declined`, or
None when it did not report one), never stored, and whether the conversation already holds an answer that showed the
offer. A failure reading that never fails the turn: it reads as already offered, so Clio does not offer twice.

From phase 5 (AD-45) the page language is checked before anything is opened or stored: it is the one request field
rendered verbatim in the system prompt, so anything but `es` or `en` raises `ValueError` (the API refuses it first).
Every message records the guardrail's version and hash, given to the runner at wiring time (AD-8), and the record's
log line carries the guardrail's fields, never the text it judged. A turn the output guardrail ends (`withheld`)
reports and stores the reply's text only, like every `Reply`: the answer `generate` wrote stays on the turn but is
never the record's `answer`, and the record derives the check `confidential_term` from the reason (AD-46).

From story 16.7 (AD-44) a question may carry what the visitor is reading: the section's heading and the text they
selected, blank meaning not given. A trigger never carries them (AD-38): the runner raises `ValueError` before it opens
anything, as the API refuses the request first. Both ride on the turn for the input guardrail and, through
`turn.page_fields()`, the prompt; neither is stored or logged, only which of the two the turn carried, by name
(`turn.reading_context()`), on the message and on the record's fallback log line (NFR29).

From phase 6 (FR119, AD-40) a turn that forgot its conversation is saved with no cache keys, so after the last stage,
on every outcome, the runner deletes through the `AnswerCache` the query-embedding entry that turn wrote or read: the
forget deleted only the entries earlier messages recorded. An entry is keyed by its text, not its conversation, so on a
hit this may delete one another conversation also recorded; that costs it only a miss (AD-40). A delete that fails
never fails the turn (AD-52).

From story 20.2 (FR117, AD-50, AD-51) the runner writes the answer cache: after the last stage and the memory offer,
and before the message is saved, a turn whose lookup was a `miss` is stored when `answer_cache.not_storable` finds no
rule it fails, else recorded `not_stored:<rule>`; a write that fails is `write_failed`, logged with its kind, and the
turn goes on. A hit is never stored again, so it never extends an entry's lifetime. The entry holds the answer, its
cited ids, the prompt and the index version, never the question; if the save then fails, the entry has no record and
expires with its lifetime.
"""

import json
import logging
import uuid
from collections.abc import Iterable
from dataclasses import dataclass, replace
from datetime import timedelta
from uuid import UUID

from assistant.core import answer_cache as answer_rules
from assistant.core.absence import absence_line_for
from assistant.core.catalog import ID_PATTERN, Catalog
from assistant.core.memory import MEMORY_OFFER_LINE_ID, MEMORY_STATES, offer_memory_now
from assistant.core.messages import FALLBACK_LANGUAGE
from assistant.core.page_events import render_trigger
from assistant.core.ports import (
    AnswerCache,
    AnswerCacheError,
    Clock,
    ConversationStore,
    HistoryEvent,
    PageEvent,
    RouteHistory,
    Section,
    TurnRecord,
)
from assistant.core.turn import Continue, Reason, Reply, Stage, StageFailed, Turn

HISTORY_LIMIT = 10
# AD-37: the stored page events the history shows, outside HISTORY_LIMIT, so they never displace an exchange
HISTORY_EVENT_LIMIT = 5
# AD-39: a gap between two exchanges longer than this starts a new visit (`VISIT_GAP_MINUTES` in production)
VISIT_GAP = timedelta(minutes=30)
# The languages a page path starts with; any other path shows the phrase in the turn's language
_PATH_LANGUAGES = ('es', 'en')
# FR99 (AD-45): the page languages a turn may carry, since the page language reaches the system prompt verbatim
PAGE_LANGUAGES = ('es', 'en')

logger = logging.getLogger(__name__)


class NoAnswerError(Exception):
    """The stages ran out and none wrote `turn.answer`."""


class UnknownTrigger(ValueError):
    """The request's trigger is not an id of kind `trigger` in the catalog; nothing was opened or stored (AD-38)."""


@dataclass(frozen=True)
class TurnResult:
    conversation_id: UUID
    answer: str
    reason: Reason
    # The sections the answer cites, retrieved or returned by a tool, in cited order; empty for a static reply
    # (story 6.5, AD-20)
    sources: tuple[Section, ...] = ()
    # The tab title's continuation of the answer, from the catalog's template, without the model; None for a static
    # reply, or when the topic does not fit (FR64, AD-42)
    absence_line: str | None = None
    # Epic 15 (AD-41): the site path the answer takes the visitor to; None for a static reply or when none
    navigation: str | None = None
    # Epic 15 (AD-40): whether this turn emptied the conversation's text at the visitor's request; false for a reply
    # before the model (kill switch, budget)
    forgotten: bool = False
    # Epic 16 (AD-43): whether the answer shows the offer to remember the visitor, as the server decided it; false
    # for every static reply
    memory_offer: bool = False
    # Epic 16 (AD-43): the offer's line, from the catalog in the page language; None whenever `memory_offer` is false
    memory_offer_line: str | None = None


class Runner:
    def __init__(
        self,
        store: ConversationStore,
        clock: Clock,
        stages: tuple[Stage, ...],
        catalog: Catalog | None = None,
        *,
        visit_gap: timedelta = VISIT_GAP,
        guard: tuple[str, str] | None = None,
        answer_cache: AnswerCache | None = None,
    ):
        if visit_gap <= timedelta(0):
            raise ValueError('The visit gap must be positive')
        # The guardrail's version and hash (AD-8, AD-45); without them no message records a guardrail
        self._guard_version, self._guard_hash = (None, None) if guard is None else guard
        self._store = store
        # Phase 6 (AD-40): where a forgetting turn's own embedding entry is deleted; without it nothing is
        self._answer_cache = answer_cache
        self._visit_gap = visit_gap
        self._clock = clock
        self._stages = tuple(stages)
        # Without a catalog every event is dropped and no message records a catalog version
        self._catalog = Catalog() if catalog is None else catalog

    def run(
        self,
        question: str,
        page_language: str,
        conversation_id: UUID | None = None,
        *,
        page_path: str | None = None,
        page_title: str | None = None,
        visitor_key: str | None = None,
        events: Iterable[PageEvent] = (),
        trigger: str | None = None,
        memory: str | None = None,
        section: str | None = None,
        fragment: str | None = None,
    ) -> TurnResult:
        if memory is not None and memory not in MEMORY_STATES:
            raise ValueError(f'The memory state must be one of {", ".join(MEMORY_STATES)}')
        # Story 16.7 (AD-44): reading context is text or nothing; blank is not given
        for name, value in (('section', section), ('fragment', fragment)):
            if value is not None and not isinstance(value, str):
                raise ValueError(f'The {name} must be text')
        section = section if section and section.strip() else None
        fragment = fragment if fragment and fragment.strip() else None
        # Before anything is opened: a trigger turn reads only the page it happened on (AD-38, AD-45)
        if trigger is not None and (section or fragment):
            raise ValueError('A trigger turn carries no section or fragment')
        # Before anything is opened or stored: the page language reaches the system prompt verbatim (FR99, AD-45)
        if page_language not in PAGE_LANGUAGES:
            raise ValueError(f'The page language must be one of {", ".join(PAGE_LANGUAGES)}')
        # Before anything is opened: a refused trigger leaves no conversation and no record (AD-38)
        entry = None
        if trigger is not None:
            entry = self._catalog.trigger(trigger)
            if entry is None:
                raise UnknownTrigger(trigger)
            if question:
                raise ValueError('A turn carries a question or a trigger, never both')
        # A failure before the turn exists raises without a record
        started_at = self._clock.now()
        opened_id = self._store.open(conversation_id)
        is_known = conversation_id is not None and opened_id == conversation_id
        history = self._history(opened_id, started_at) if is_known else ()
        # The events ride on this request, so they land in the conversation it opened: never one of their own
        stored = self._store_events(opened_id, events, started_at)
        history_events = self._history_events(opened_id, page_language) if is_known or stored else ()
        memory_offered = self._memory_offered(opened_id) if is_known else False
        # Phase 6 (AD-16, AD-53): read over every earlier message, not the loaded history; it fails like the history
        routes = self._store.route_history(opened_id) if is_known else RouteHistory()
        turn = Turn(
            conversation_id=opened_id,
            message_id=uuid.uuid4(),
            started_at=started_at,
            question=question,
            page_language=page_language,
            history=tuple(history),
            page_path=page_path,
            page_title=page_title,
            page_section=section,
            page_fragment=fragment,
            visitor_key=visitor_key,
            history_events=history_events,
            catalog_version=self._catalog.version,
            trigger=entry,
            memory=memory,
            memory_offered=memory_offered,
            guard_version=self._guard_version,
            guard_hash=self._guard_hash,
            complex_before=routes.complex_before,
            strong_turns_before=routes.strong_turns,
        )

        try:
            for stage in self._stages:
                outcome = stage(turn)
                if not isinstance(outcome, Continue | Reply):
                    raise TypeError(f'A stage must return Continue or Reply, not {type(outcome).__name__}')
                turn = outcome.turn
                if isinstance(outcome, Reply):
                    answer, reason, sources = outcome.answer, outcome.reason, ()
                    absence, navigation = None, None
                    turn = self._stored(turn, reason)
                    break
            else:
                if turn.answer is None or not turn.answer.strip():
                    raise NoAnswerError('The stages ran out without an answer')
                answer, reason = turn.answer, Reason.ANSWERED
                sources = _sources(turn)
                # The page title as every consumer reads it: without it when the input guardrail dropped it (AD-45)
                absence = absence_line_for(
                    self._catalog, turn.page_language, FALLBACK_LANGUAGE, sources, turn.page_fields().title
                )
                navigation = turn.navigation
                turn = self._with_memory_offer(turn)
                turn = self._stored(turn, reason)
        except StageFailed as failed:
            # The stage's own turn holds calls it billed before failing; callers see the original exception
            cause = failed.__cause__ if failed.__cause__ is not None else failed
            failed_turn = self._stored(failed.turn, Reason.ERROR)
            self._delete_own_entries(failed_turn)
            self._record(failed_turn, Reason.ERROR, None, type(cause).__name__)
            raise cause from None
        except BaseException as error:
            # `turn` is the last turn a stage returned, so it holds the usage already billed
            turn = self._stored(turn, Reason.ERROR)
            self._delete_own_entries(turn)
            self._record(turn, Reason.ERROR, None, type(error).__name__)
            raise

        self._delete_own_entries(turn)
        self._record(turn, reason, answer, None)
        return TurnResult(
            conversation_id=opened_id,
            answer=answer,
            reason=reason,
            sources=sources,
            absence_line=absence,
            navigation=navigation,
            # On both paths: a forget that succeeded before a static reply still emptied the conversation (AD-40)
            forgotten=turn.forgotten,
            # False and None on every static reply: only an answered turn is given an offer (AD-43)
            memory_offer=turn.memory_offer,
            memory_offer_line=turn.memory_offer_line,
        )

    def _stored(self, turn: Turn, reason: Reason) -> Turn:
        """The turn with its answer cache write (AD-50): an entry stored for a miss that every rule allows, else why
        not. Only a miss is written; any other lookup leaves the write null. Never raises (AD-52)."""
        if turn.cache_lookup != answer_rules.MISS or not turn.cache_key or self._answer_cache is None:
            return turn
        rule = answer_rules.not_storable(turn, reason)
        if rule is not None:
            return replace(turn, cache_write=answer_rules.write_outcome(rule))
        try:
            self._answer_cache.put(turn.cache_key, answer_rules.entry_for(turn))
        except Exception as error:  # Never a failed turn: the entry is skipped (AD-52)
            kind = error.kind if isinstance(error, AnswerCacheError) else type(error).__name__
            # The kind only: never the key or the answer
            logger.warning(
                json.dumps(
                    {
                        'event': 'answer_cache_write',
                        'outcome': answer_rules.WRITE_FAILED,
                        'error_kind': kind,
                        'conversation_id': str(turn.conversation_id),
                        'message_id': str(turn.message_id),
                    }
                )
            )
            return replace(turn, cache_write=answer_rules.WRITE_FAILED)
        return replace(turn, cache_write=answer_rules.STORED)

    def _delete_own_entries(self, turn: Turn) -> None:
        """After the last stage of a turn that forgot its conversation: deletes the embedding entry the turn wrote or
        read, which no message records (AD-40). Never raises."""
        knowledge = turn.knowledge
        if not turn.forgotten or self._answer_cache is None or knowledge is None or not knowledge.embedding_cache_key:
            return
        try:
            self._answer_cache.delete((knowledge.embedding_cache_key,))
        except Exception as error:  # The port never raises; if one does, the turn still ends (AD-52)
            logger.error(json.dumps(_event_failure('cache_delete_failed', turn.conversation_id, error)))

    def _with_memory_offer(self, turn: Turn) -> Turn:
        """The answered turn with the server's decision on the memory offer and its catalog line (AD-43). No line in
        the catalog means no offer: a button with nothing to say is never shown."""
        offers = offer_memory_now(
            turn.question,
            turn.memory,
            offered=turn.memory_offered,
            history=turn.history,
            trigger=turn.trigger,
            answered=True,
            forgotten=turn.forgotten,
        )
        entry = self._catalog.event(MEMORY_OFFER_LINE_ID) if offers else None
        if entry is None:
            return turn
        return replace(turn, memory_offer=True, memory_offer_line=entry.phrase(turn.page_language, FALLBACK_LANGUAGE))

    def _memory_offered(self, conversation_id):
        """Whether the conversation holds an earlier answer that showed the offer; True when it cannot be read,
        so a failure never leads to a second offer (AD-43)."""
        try:
            return bool(self._store.memory_offered(conversation_id))
        except Exception as error:
            logger.error(json.dumps(_event_failure('memory_offer_not_read', conversation_id, error)))
            return True

    def _history(self, conversation_id, started_at):
        """The last exchanges, those of an earlier visit marked, an earlier trigger turn shown by its note; one the
        catalog no longer knows left out."""
        shown = []
        stored = mark_earlier_visits(
            self._store.recent_exchanges(conversation_id, HISTORY_LIMIT), started_at, self._visit_gap
        )
        for exchange in stored:
            if exchange.trigger is None:
                shown.append(exchange)
                continue
            entry = self._catalog.trigger(exchange.trigger)
            if entry is not None:
                shown.append(replace(exchange, question=render_trigger(entry)))
        return tuple(shown)

    def _store_events(self, conversation_id, events, started_at):
        """Stores the significant events the catalog knows, at no later than the turn's start; True when any was."""
        kept = []
        for event in events:
            entry = self._catalog.event(event.id)
            if entry is None:
                # By id only, and only an id of the catalog's shape: never text the browser sent (NFR25)
                logged_id = event.id if isinstance(event.id, str) and ID_PATTERN.fullmatch(event.id) else None
                logger.warning(
                    json.dumps(
                        {
                            'event': 'page_event_dropped',
                            'event_id': logged_id,
                            'conversation_id': str(conversation_id),
                            'catalog_version': self._catalog.version,
                        }
                    )
                )
            elif entry.significant:
                # A browser clock ahead of the server's cannot place an event after the question it rode on
                placed = replace(event, at=min(event.at, started_at))
                # The same event twice in one request is one event; the store ignores one it already holds
                if placed not in kept:
                    kept.append(placed)
        if not kept:
            return False
        try:
            self._store.save_events(conversation_id, tuple(kept))
        except Exception as error:
            logger.error(json.dumps(_event_failure('page_events_not_saved', conversation_id, error)))
            return False
        return True

    def _history_events(self, conversation_id, page_language):
        """The last stored events the catalog still knows, as the history shows them; none when they cannot be read."""
        try:
            stored = self._store.recent_events(conversation_id, HISTORY_EVENT_LIMIT)
        except Exception as error:
            logger.error(json.dumps(_event_failure('page_events_not_read', conversation_id, error)))
            return ()
        shown = []
        for event in stored:
            entry = self._catalog.event(event.id)
            if entry is None:
                continue
            language = _path_language(event.path) or page_language
            shown.append(
                HistoryEvent(
                    at=event.at, path=event.path, label=entry.label, phrase=entry.phrase(language, FALLBACK_LANGUAGE)
                )
            )
        return tuple(shown)

    def _record(self, turn, reason, answer, error_kind):
        # A wall clock can step back; a latency is never negative
        latency_ms = max(0, (self._clock.now() - turn.started_at) // timedelta(milliseconds=1))
        record = TurnRecord(turn=turn, reason=reason, answer=answer, latency_ms=latency_ms, error_kind=error_kind)
        try:
            self._store.save(record)
        except Exception as save_error:
            # No exc_info: a database error can quote the visitor's text
            logger.error(json.dumps(_loggable_fields(record, type(save_error).__name__)))


def mark_earlier_visits(history, started_at, gap):
    """`history` with `earlier_visit` set on each exchange of an earlier visit (AD-39): walking back from `started_at`,
    every timed exchange at or before the first gap longer than `gap` between two times. An untimed exchange is never
    marked and does not break the chain."""
    marked = list(history)
    later = started_at
    earlier = False
    for index in range(len(marked) - 1, -1, -1):
        exchange = marked[index]
        if exchange.at is None:
            continue
        if not earlier and later - exchange.at > gap:
            earlier = True
        later = exchange.at
        if earlier:
            marked[index] = replace(exchange, earlier_visit=True)
    return tuple(marked)


def _path_language(path):
    parts = path.split('/')
    return parts[1] if len(parts) > 1 and parts[0] == '' and parts[1] in _PATH_LANGUAGES else None


def _event_failure(event, conversation_id, error):
    # The error's kind only: a database error can quote a row
    return {'event': event, 'error_kind': type(error).__name__, 'conversation_id': str(conversation_id)}


def _sources(turn):
    """The sections `generate` found cited, built only from the turn's retrieved chunks and the sections its tools
    returned, never from model text (AD-20)."""
    retrieved = () if turn.knowledge is None else turn.knowledge.sections
    by_id = {}
    for section in (*retrieved, *turn.tool_sections):
        by_id.setdefault(section.id, section)
    return tuple(by_id[source_id] for source_id in turn.cited_source_ids if source_id in by_id)


def _loggable_fields(record, save_error_kind):
    """The record's fields without any visitor or model text: no question, answer, history or knowledge text."""
    turn = record.turn
    knowledge = turn.knowledge
    return {
        'event': 'turn_not_saved',
        'save_error_kind': save_error_kind,
        'conversation_id': str(turn.conversation_id),
        'message_id': str(turn.message_id),
        'started_at': turn.started_at.isoformat(),
        'page_language': turn.page_language,
        'page_path': turn.page_path,
        # Story 16.7 (NFR29): which reading-context fields the turn carried, by name, never their text
        'reading_context': list(turn.reading_context()),
        'reason': str(record.reason),
        'latency_ms': record.latency_ms,
        'error_kind': record.error_kind,
        'month_spend_eur': None if turn.month_spend_eur is None else str(turn.month_spend_eur),
        'source_ids': None if knowledge is None else list(knowledge.source_ids),
        'index_version': None if knowledge is None else knowledge.index_version,
        'knowledge_degraded': None if knowledge is None else knowledge.degraded,
        'knowledge_degraded_kind': None if knowledge is None else knowledge.degraded_kind,
        # Phase 6 (AD-8, AD-52): the embedding cache's outcome, never its key
        'embedding_cache': None if knowledge is None else knowledge.embedding_cache,
        # Story 20.2 (AD-8, AD-52): the answer cache's lookup and write, never the key
        'cache_lookup': turn.cache_lookup,
        'cache_write': turn.cache_write,
        'usages': [_loggable_usage(usage) for usage in turn.usages],
        'knowledge_usages': [] if knowledge is None else [_loggable_usage(usage) for usage in knowledge.usages],
        'cut_off': turn.cut_off,
        'cited_source_ids': list(turn.cited_source_ids),
        # Names, outcomes, section ids and the read-only tools' arguments only: never a result (AD-34)
        'tool_calls': [record.as_dict() for record in turn.tool_calls],
        'prompt_version': turn.prompt_version,
        'prompt_hash': turn.prompt_hash,
        'catalog_version': turn.catalog_version,
        # Whether the turn emptied its conversation: the store then empties this turn's text too (AD-40)
        'forgotten': turn.forgotten,
        # The memory state is a hint and never stored; whether this turn offered is in its tool calls (AD-43)
        'memory_offer': turn.memory_offer,
        # The input guardrail's fields (AD-45): names, never the text it judged
        'guard_verdict': turn.guard_verdict,
        # The check as the message records it: `confidential_term` for a withheld turn, derived from its reason (AD-46)
        'guard_check': record.guard_check,
        'guard_fell_open': turn.guard_fell_open,
        'guard_usages': [_loggable_usage(usage) for usage in turn.guard_usages],
        'dropped_fields': list(turn.dropped_fields),
        'question_language': turn.question_language,
        'guard_complexity': turn.guard_complexity,
        # Phase 6 (FR134, AD-53): the route and what it was chosen from
        'route': turn.route,
        'routed_model': turn.routed_model,
        'complex_before': turn.complex_before,
        'strong_turns_before': turn.strong_turns_before,
        'guard_version': turn.guard_version,
        'guard_hash': turn.guard_hash,
    }


def _loggable_usage(usage):
    return {
        'model_id': usage.model_id,
        'input_tokens': usage.input_tokens,
        'output_tokens': usage.output_tokens,
        'cache_write_tokens': usage.cache_write_tokens,
        'cache_read_tokens': usage.cache_read_tokens,
        'stop_reason': usage.stop_reason,
    }
