"""Runs the input guardrail over the questions stored on the instance and prints what it would decide now, as counts
only (FR110, AD-47; story 18.1).

    python manage.py guard_report [--limit 200] [--patterns-only]

It reads the newest `--limit` messages (200 by default) still within their 90 days (`purge_texts.RETENTION_DAYS`)
that hold a typed question: trigger turns, which have none, and questions the purge or a forget already emptied are
left out. Each goes through the production stage, `InputGuardrail` with the prompt template's tags and the production
classifier, as a turn of its own with no history and no page title (the title is never stored). With
`--patterns-only` no classifier is built, no call is made and nothing is spent.

It prints counts per outcome (`pass`, `injection`, `off_topic`), per deciding check by name, the fall-opens, and per
stored reason the outcomes the guardrail gives those questions now, so a stored `answered` that now reads `injection`
or `off_topic` is a false positive to look at in the admin. It also prints the guardrail's version and hash, and the
classifier's calls and cost. Never a question, a page field, a message id or a conversation id: whoever wants the
cases opens the admin, filtered by reason. The stage's own log line, written per turn, is silenced while it runs, since
it would read as a visitor's turn.

Spend (AD-7): before any call it refuses, with exit 1, when the month's spend has reached
`ANTHROPIC_MONTHLY_BUDGET_EUR`, as a turn would be refused. The calls are bounded by `--limit` plus one warm-up call,
which the deploy also makes, so the measured calls meet a warm schema; it is counted in the cost. Like the ingestion's,
this spend is not a message, so the cap never counts it: it is printed, priced with `MODEL_PRICES`. It writes no row
and changes none.

It lives in `evals`, like `warm_guardrail`, since only the layers above the adapters may build a classifier (AD-1).
"""

import logging
from collections import Counter
from datetime import timedelta
from decimal import Decimal

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from assistant.adapters.django_store import DjangoConversationStore
from assistant.core.guardrails.patterns import markup_tags
from assistant.core.pricing import Prices, priced_eur
from assistant.core.stages import input_guardrail
from assistant.core.stages.budget import month_bounds
from assistant.core.stages.input_guardrail import InputGuardrail
from assistant.core.turn import GUARD_PASS, Reason, Turn
from assistant.persistence.management.commands.purge_texts import RETENTION_DAYS
from assistant.persistence.models import Message
from config.wiring import build_classifier, current_guard, current_prompt
from evals.management.commands.warm_guardrail import QUESTION as WARM_UP_QUESTION

DEFAULT_LIMIT = 200
OUTCOMES = (GUARD_PASS, str(Reason.INJECTION), str(Reason.OFF_TOPIC))
NONE = 'none'


def _cost(usages, prices: Prices) -> Decimal:
    """The calls' cost, a model without a price, or cache tokens without a rate, at the highest configured prices,
    never as free (AD-15)."""
    return sum((priced_eur(usage, prices) for usage in usages), Decimal(0))


def stored_questions(limit: int, now) -> list[dict]:
    """The newest `limit` messages within their retention with a typed question: their id, conversation, time,
    question, page language and stored reason, nothing else."""
    return list(
        Message.objects.filter(created_at__gte=now - timedelta(days=RETENTION_DAYS), trigger__isnull=True)
        .exclude(question='')
        .order_by('-created_at')
        .values('id', 'conversation_id', 'created_at', 'question', 'page_language', 'reason')[:limit]
    )


def _limit(value: str) -> int:
    try:
        number = int(value)
    except ValueError:
        number = 0
    if number < 1:
        raise CommandError('--limit must be a whole number of at least 1')
    return number


class Command(BaseCommand):
    help = (
        'Runs the input guardrail over the questions stored within their 90 days and prints counts per outcome and '
        'check, never a text.'
    )

    def add_arguments(self, parser):
        parser.add_argument(
            '--limit', default=str(DEFAULT_LIMIT), help='the newest questions to judge (default: %(default)s)'
        )
        parser.add_argument(
            '--patterns-only',
            action='store_true',
            help='run the patterns alone: no classifier call, no cost',
        )

    def handle(self, *args, **options):
        limit = _limit(str(options['limit']))
        patterns_only = options['patterns_only']
        now = timezone.now()
        prices = settings.MODEL_PRICES
        classifier, usages = None, []
        if not patterns_only:
            spent = DjangoConversationStore(prices).spend_eur(*month_bounds(now))
            cap = settings.ANTHROPIC_MONTHLY_BUDGET_EUR
            if spent >= cap:
                raise CommandError(
                    f"The month's spend ({spent:.4f} EUR) has reached ANTHROPIC_MONTHLY_BUDGET_EUR ({cap:.2f} EUR): "
                    'no classifier call is made. Run it with --patterns-only, or next month'
                )
            try:
                classifier = build_classifier()
            except Exception as error:  # A missing key or prompt: named by its class, never its message
                raise CommandError(f'the input classifier cannot be built: {type(error).__name__}') from None

        rows = stored_questions(limit, now)
        version, guard_hash = current_guard()
        if classifier is not None and rows:
            # The deploy's warm-up, so the measured calls meet a warm schema; paid, so counted
            try:
                warm_up = classifier.classify(WARM_UP_QUESTION, {})
            except Exception:  # A warm-up that fails only leaves the schema cold; the stage fails open on its own
                warm_up = None
            if warm_up is not None and warm_up.usage is not None:
                usages.append(warm_up.usage)
        stage = InputGuardrail(markup_tags(current_prompt().template), classifier)

        outcomes, checks, by_reason = Counter(), Counter(), {}
        fell_open = 0
        # The stage logs every decision as a turn's; these are not turns, and the lines would be read as visitors'
        stage_logger = logging.getLogger(input_guardrail.__name__)
        was_disabled = stage_logger.disabled
        stage_logger.disabled = True
        try:
            for row in rows:
                turn = Turn(
                    conversation_id=row['conversation_id'],
                    message_id=row['id'],
                    started_at=row['created_at'],
                    question=row['question'],
                    page_language=row['page_language'],
                    history=(),
                )
                judged = stage(turn).turn
                usages.extend(judged.guard_usages)
                outcome = judged.guard_verdict or NONE
                outcomes[outcome] += 1
                checks[judged.guard_check or NONE] += 1
                fell_open += bool(judged.guard_fell_open)
                by_reason.setdefault(row['reason'], Counter())[outcome] += 1
        finally:
            stage_logger.disabled = was_disabled

        self._print(version, guard_hash, limit, len(rows), outcomes, checks, fell_open, by_reason, patterns_only)
        if patterns_only:
            self.stdout.write('Classifier: not called (--patterns-only); cost 0 EUR')
        else:
            spend = _cost(usages, prices)
            tokens_in = sum(usage.input_tokens for usage in usages)
            cache_write = sum(usage.cache_write_tokens for usage in usages)
            cache_read = sum(usage.cache_read_tokens for usage in usages)
            tokens_out = sum(usage.output_tokens for usage in usages)
            self.stdout.write(
                f'Classifier: {settings.GUARDRAIL_MODEL}, {len(usages)} billed calls (the warm-up included), '
                f'{tokens_in} uncached input, {cache_write} cache-written, {cache_read} cache-read and {tokens_out} '
                f'output tokens, {spend:.6f} EUR (not a message: the monthly cap does not count it)'
            )

    def _print(self, version, guard_hash, limit, judged, outcomes, checks, fell_open, by_reason, patterns_only):
        write = self.stdout.write
        layers = 'patterns only' if patterns_only else 'patterns and classifier'
        write(f'Guard report: {version} ({guard_hash[:12]}), {layers}')
        write(
            f'Questions judged: {judged} (the newest within {RETENTION_DAYS} days, at most {limit}; trigger turns and '
            'emptied questions left out)'
        )
        if not judged:
            return
        write('Outcomes:')
        for outcome in (*OUTCOMES, *sorted(set(outcomes) - set(OUTCOMES))):
            write(f'  {outcome}: {outcomes[outcome]}')
        write('Deciding checks:')
        for name, count in sorted(checks.items(), key=lambda item: (item[0] == NONE, item[0])):
            write(f'  {name}: {count}')
        write(f'Fell open: {fell_open}')
        write('Outcome per stored reason:')
        for reason in sorted(by_reason):
            counts = ', '.join(f'{outcome} {count}' for outcome, count in sorted(by_reason[reason].items()))
            write(f'  {reason}: {counts}')
