"""The phase 1 baseline numbers, computed from message metric rows and rendered as plain text (story 4.1, NFR7).

The `baseline_report` command reads `Message.objects.values(*METRIC_FIELDS)` for a UTC date range and hands the rows
to `report()`, then prints `render()` of the result. This module imports no Django: a row is any mapping with the keys
in `METRIC_FIELDS`, so its tests need no database.

Extending it: add the new metric fields to `METRIC_FIELDS` (never a text field such as `question`,
`answer`, `error_kind` or `bad_answer_note`), write one builder `rows -> Section` and append it to `SECTIONS`. Its
section then prints after the existing ones; nothing else changes.
"""

import math
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from assistant.core.turn import Reason

# The only columns the report reads. No visitor text, ever.
METRIC_FIELDS = (
    'conversation_id',
    'reason',
    'latency_ms',
    'cost_eur',
    'cut_off',
    'input_tokens',
    'output_tokens',
    # Story 4.2's labels: the conversation's visitor type (through the join) and the bad-answer flag, never its note
    'conversation__visitor_type',
    'bad_answer',
)

# `persistence.models.VisitorType`'s values, in its order; this module imports no Django, and a test keeps them equal
VISITOR_TYPES = ('recruiter', 'client', 'curious', 'other', 'unlabelled')

# `cost_eur` is stored with 6 decimals (AD-15), and printed with them
EUR = Decimal('0.000001')
TENTH = Decimal('0.1')
NOT_AVAILABLE = 'n/a'

Row = Mapping[str, object]


@dataclass(frozen=True)
class Section:
    title: str
    lines: tuple[tuple[str, str], ...]


def percentile(values: Iterable[int], p: int | Decimal) -> int:
    """The nearest-rank percentile: sorted ascending, the value at 1-based rank ceil(p/100 × n). Always observed."""
    ordered = sorted(values)
    if not ordered:
        raise ValueError('percentile of no values')
    if not 0 < p <= 100:
        raise ValueError('p must be in (0, 100]')
    rank = math.ceil(Decimal(p) * len(ordered) / 100)
    return ordered[max(rank, 1) - 1]


def _answered(rows: Sequence[Row]) -> list[Row]:
    return [row for row in rows if row['reason'] == Reason.ANSWERED]


def _eur(value: Decimal) -> str:
    return f'{value.quantize(EUR, rounding=ROUND_HALF_UP)} EUR'


def volume(rows: Sequence[Row]) -> Section:
    by_reason = Counter(row['reason'] for row in rows)
    lines = [
        ('conversations', str(len({row['conversation_id'] for row in rows}))),
        ('messages', str(len(rows))),
    ]
    lines += [(f'messages {reason.value}', str(by_reason[reason.value])) for reason in Reason]
    return Section('Volume', tuple(lines))


def latency(rows: Sequence[Row]) -> Section:
    latencies = [row['latency_ms'] for row in _answered(rows)]
    if not latencies:
        p50 = p95 = NOT_AVAILABLE
    else:
        p50, p95 = (f'{percentile(latencies, p)} ms' for p in (50, 95))
    return Section(
        'Latency, answered messages only (nearest rank)',
        (('sample size', str(len(latencies))), ('p50', p50), ('p95', p95)),
    )


def cost(rows: Sequence[Row]) -> Section:
    total = sum((row['cost_eur'] or Decimal(0) for row in rows), Decimal(0))
    conversations = len({row['conversation_id'] for row in rows})
    average = _eur(total / conversations) if conversations else NOT_AVAILABLE
    # Billed tokens whose price was unknown at save time (django_store's cost_unknown path): spend the total misses
    unpriced = sum(
        1
        for row in rows
        if row['cost_eur'] is None and (row['input_tokens'] is not None or row['output_tokens'] is not None)
    )
    return Section(
        'Cost, all reasons',
        (
            ('total', _eur(total)),
            ('average per conversation', average),
            ('unpriced messages', f'{unpriced} (counted as 0)'),
        ),
    )


def cut_off(rows: Sequence[Row]) -> Section:
    answered = _answered(rows)
    cut = sum(1 for row in answered if row['cut_off'])
    share = _share(cut, len(answered))
    return Section(
        'Cut-off answers',
        (('cut off', str(cut)), ('answered', str(len(answered))), ('share', share)),
    )


def _share(part: int, whole: int) -> str:
    return f'{(Decimal(part) * 100 / whole).quantize(TENTH, rounding=ROUND_HALF_UP)} %' if whole else NOT_AVAILABLE


def labels(rows: Sequence[Row]) -> Section:
    """Story 4.2: conversations by the visitor type Nestor gave them, and how many answers he flagged. No note."""
    visitor_type = {row['conversation_id']: row['conversation__visitor_type'] for row in rows}
    by_type = Counter(visitor_type.values())
    conversations = len(visitor_type)
    lines = [
        (f'conversations {kind}', f'{by_type[kind]} ({_share(by_type[kind], conversations)})') for kind in VISITOR_TYPES
    ]
    lines.append(('flagged answers', str(sum(1 for row in rows if row['bad_answer']))))
    return Section('Labels, set by hand in the admin', tuple(lines))


# In print order
SECTIONS: tuple[Callable[[Sequence[Row]], Section], ...] = (volume, latency, cost, cut_off, labels)


def report(rows: Iterable[Row]) -> list[Section]:
    rows = list(rows)
    return [build(rows) for build in SECTIONS]


def header(start: date, end: date) -> str:
    return (
        f'Baseline report: {start.isoformat()} to {end.isoformat()} (UTC days, both inclusive)\n'
        'Messages are selected by their own created_at: a conversation that crosses an edge of the range is split,\n'
        'and only its messages inside the range count here.'
    )


def empty(start: date, end: date) -> str:
    return f'No messages between {start.isoformat()} and {end.isoformat()} (UTC).'


def render(sections: Iterable[Section]) -> str:
    blocks = []
    for section in sections:
        width = max((len(label) for label, _ in section.lines), default=0)
        body = [f'  {label + ":":<{width + 1}} {value}' for label, value in section.lines]
        blocks.append('\n'.join([section.title, *body]))
    return '\n\n'.join(blocks)
