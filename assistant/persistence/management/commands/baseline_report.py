"""Prints the baseline numbers for a range of UTC days, as plain text (story 4.1, NFR7).

    python manage.py baseline_report --start 2026-11-01 --end 2026-11-30

Both days are UTC and both are inclusive: it reads the messages created from `--start` 00:00Z up to, not including,
the day after `--end` 00:00Z. It prints the conversations and messages in the range, the messages by reason, latency
p50/p95 over `answered` messages, the average cost per conversation, the share of cut-off answers, and (story 4.2)
the share of conversations by visitor type and the number of flagged answers, and (story 7.1) over `answered`
messages the share with a cited source, the share degraded by kind, and the index and prompt versions that answered,
and (story 13.2) the tool calls per tool with their outcomes, and (story 18.1) the guardrails' blocks per reason and
per check as shares of the messages, the page fields dropped, the input stage's fall-opens and p95 latency of blocked
turns against answered ones, and the leads created in the range against its conversations, by status and visitor
type; from story 19.1 the cost counts an unpriced message at the highest configured prices instead of as zero and
adds the cost by component and the cache tokens written and read; the numbers are computed in
`assistant.persistence.baseline`. Read-only: it selects only metric and label
fields (no question, answer, error, bad-answer note or `source_ids`; `cited_source_ids` is read only to count
non-empty lists and is never printed; of `tool_calls` only names and outcomes are printed; of the guardrails only
check and field names) and, of a lead, only its conversation, status and visitor type, never its name, company, email
or message (NFR16). It prints no id and changes no row.
"""

from datetime import UTC, date, datetime, time, timedelta

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from assistant.persistence import baseline
from assistant.persistence.models import Lead, Message


def _day(name, value):
    try:
        return datetime.strptime(value, '%Y-%m-%d').date()
    except ValueError:
        raise CommandError(f'--{name} must be a date as YYYY-MM-DD, such as 2026-11-30') from None


def _midnight(day: date) -> datetime:
    return datetime.combine(day, time.min, tzinfo=UTC)


class Command(BaseCommand):
    help = (
        'Print the baseline numbers (latency, cost, volume, reasons, cut-off share, visitor types, flagged answers, '
        'cited sources, degraded retrieval, index and prompt versions, tool use, guardrails, leads) for a range of UTC '
        'days.'
    )

    def add_arguments(self, parser):
        parser.add_argument('--start', required=True, help='first UTC day of the range, YYYY-MM-DD, inclusive')
        parser.add_argument('--end', required=True, help='last UTC day of the range, YYYY-MM-DD, inclusive')

    def handle(self, *args, start, end, **options):
        first, last = _day('start', start), _day('end', end)
        if last < first:
            raise CommandError('--end must not be before --start')
        in_range = {'created_at__gte': _midnight(first), 'created_at__lt': _midnight(last + timedelta(days=1))}
        rows = list(Message.objects.filter(**in_range).order_by().values(*baseline.METRIC_FIELDS))
        if not rows:
            self.stdout.write(baseline.empty(first, last))
            return
        self.stdout.write(baseline.header(first, last))
        self.stdout.write('')
        lead_rows = list(Lead.objects.filter(**in_range).order_by().values(*baseline.LEAD_FIELDS))
        self.stdout.write(baseline.render(baseline.report(rows, lead_rows, prices=settings.MODEL_PRICES)))
