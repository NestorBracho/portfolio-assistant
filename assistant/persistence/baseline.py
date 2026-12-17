"""The baseline numbers, computed from message metric rows and rendered as plain text (story 4.1, NFR7).

Phase 1's five sections come first; story 7.1 appends how retrieval behaved (cited sources, degradations, index and
prompt versions), and story 13.2 how the turns used their tools (calls and outcomes per tool) and, last, the leads
against the conversations (by status and visitor type). The command prints one range per run; whoever reads it
compares a phase 1 run with a phase 2 run line by line. Story 18.1 adds, after the tools, what the guardrails did: the
blocks per reason and per check, the page fields dropped, the fall-opens and the latency of blocked turns against
answered ones (FR109, NFR30). Story 16.7 adds, after them, how many turns carried reading context and what they cost
(NFR29). Story 19.1 (FR114, FR134) counts an unpriced message at the ceiling instead of as zero, its answering tokens
(cache tokens included) at the highest configured prices plus its recorded classifier and embedding costs, as the
cap's spend does, and adds to the cost section the cost by component and the cache tokens written and read. Story 22.2
(FR134) adds, last before the leads, each cache's hit rate, the share of messages per model and per route, and the mean
cost and p95 latency by model and by answer cache outcome (`caches_and_routes`), which `replay_conversations` prints
too.

The `baseline_report` command reads `Message.objects.values(*METRIC_FIELDS)` for a UTC date range and hands the rows
to `report()`, with the leads created in the same range as `LEAD_FIELDS` rows and the configured prices, then prints
`render()` of the result. `report()` gives every row a `counted_cost_eur` (its cost, or its ceiling when unpriced)
before the sections read it.
This module imports no Django: a row is any mapping with the keys in `METRIC_FIELDS` (or `LEAD_FIELDS`), so its tests
need no database.

Extending it: add the new metric fields to `METRIC_FIELDS` (never a text field such as `question`,
`answer`, `error_kind` or `bad_answer_note`), write one builder `rows -> Section` and append it to `SECTIONS`. Its
section then prints after the existing message sections, and before the leads; nothing else changes. A lead's name,
company, email or message is never read (NFR16): `LEAD_FIELDS` holds none of them.
"""

import math
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from assistant.core.ports import Usage
from assistant.core.pricing import Prices, ceiling_cost_eur
from assistant.core.turn import READING_CONTEXT, Reason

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
    # Story 7.1: what retrieval recorded (stories 6.1, 6.2, 6.5) and the prompt that answered. `cited_source_ids` is
    # read only to count non-empty lists, never printed
    'prompt_version',
    'index_version',
    'knowledge_degraded',
    'knowledge_degraded_kind',
    'cited_source_ids',
    # Story 13.2: the tools the turn called (AD-34). Only each call's name and outcome are read; its section ids and
    # arguments are never printed, and it holds no lead's details
    'tool_calls',
    # Story 18.1: what the guardrails recorded (FR109, AD-8, AD-45, AD-46): the deciding check by name, the page fields
    # dropped by name, and whether the input stage fell open. Never the text judged or a term
    'guard_check',
    'dropped_fields',
    'guard_fell_open',
    # Story 16.7 (NFR29): which reading-context fields a turn carried, by name (`section`, `fragment`); never their
    # text, which is not stored
    'reading_context',
    # Story 19.1 (FR114, FR134): the answering model's cache tokens and the cost by component
    'cache_write_tokens',
    'cache_read_tokens',
    'cost_answering_eur',
    'cost_classifier_eur',
    'cost_embedding_eur',
    # Story 22.2 (FR134, NFR35): the model that answered, the router's route and the caches' outcomes, by name; never a
    # cache key
    'model_id',
    'route',
    'cache_lookup',
    'embedding_cache',
)

# What `report()` adds to every row: the message's cost as the report counts it, and an unpriced message's answering
# tokens at the ceiling (None when priced)
COUNTED_COST = 'counted_cost_eur'
ANSWERING_CEILING = 'answering_ceiling_eur'
# The tokens of a message's answering calls, cache tokens included
ANSWERING_TOKENS = ('input_tokens', 'output_tokens', 'cache_write_tokens', 'cache_read_tokens')
COMPONENTS = (
    ('answering', 'cost_answering_eur'),
    ('classifier', 'cost_classifier_eur'),
    ('embedding', 'cost_embedding_eur'),
)
COMPONENT_FIELDS = tuple(field for _, field in COMPONENTS)

# The only columns of a lead the report reads: never its name, company, email or message (NFR16)
LEAD_FIELDS = ('conversation_id', 'status', 'visitor_type')

# `persistence.models.LeadStatus` and `LeadVisitorType`'s values, in their order; a test keeps them equal
LEAD_STATUSES = ('new', 'handled', 'spam')
LEAD_VISITOR_TYPES = ('recruiter', 'client', 'other')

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


def _has_answering_tokens(row: Row) -> bool:
    return any(row.get(name) is not None for name in ANSWERING_TOKENS)


def _unpriced(row: Row) -> bool:
    """A message saved without a cost (django_store's `cost_unknown` path) that billed tokens or recorded a
    component."""
    return row['cost_eur'] is None and (
        _has_answering_tokens(row) or any(row.get(field) is not None for field in COMPONENT_FIELDS)
    )


def _answering_ceiling_eur(row: Row, prices: Prices) -> Decimal | None:
    """An unpriced message's answering tokens, cache tokens included, at the highest configured prices (AD-15), when
    its answering cost is not recorded; None otherwise."""
    if not _unpriced(row) or row.get('cost_answering_eur') is not None or not _has_answering_tokens(row):
        return None
    tokens = {name: row.get(name) or 0 for name in ANSWERING_TOKENS}
    return ceiling_cost_eur(Usage(model_id='', stop_reason='', **tokens), prices)


def _counted_eur(row: Row, answering_ceiling: Decimal | None) -> Decimal:
    if row['cost_eur'] is not None:
        return row['cost_eur']
    recorded = sum((row.get(field) or Decimal(0) for field in COMPONENT_FIELDS), Decimal(0))
    return recorded + (answering_ceiling or Decimal(0))


def counted_cost_eur(row: Row, prices: Prices) -> Decimal:
    """A message's cost as the cap's spend counts it (`spend_eur`): its stored cost, else its recorded components plus,
    when its answering cost is not recorded, its answering tokens at the ceiling; never zero for billed tokens."""
    return _counted_eur(row, _answering_ceiling_eur(row, prices))


def _total(rows: Iterable[Row]) -> Decimal:
    """The rows' counted cost; a row that did not pass through `report()` counts its stored cost alone."""
    return sum((row.get(COUNTED_COST, row['cost_eur'] or Decimal(0)) for row in rows), Decimal(0))


def cost(rows: Sequence[Row]) -> Section:
    """The total and the average per conversation, unpriced messages counted at the ceiling; then how many messages
    recorded their components (from story 19.1), the cost by component, an unrecorded answering cost of an unpriced
    message at the ceiling, and the answering model's cache tokens written and read. Over a range with no priced
    message older than story 19.1, the component lines add up to the total."""
    total = _total(rows)
    conversations = len({row['conversation_id'] for row in rows})
    average = _eur(total / conversations) if conversations else NOT_AVAILABLE
    unpriced = sum(1 for row in rows if _unpriced(row))
    # From story 19.1 a message with any call records its components, and one with an answering call its cache tokens
    recorded = [
        row for row in rows if any(row.get(field) is not None for field in (*COMPONENT_FIELDS, 'cache_write_tokens'))
    ]
    lines = [
        ('total', _eur(total)),
        ('average per conversation', average),
        ('unpriced messages', f'{unpriced} (counted at the ceiling)'),
        ('recorded by component', str(len(recorded))),
    ]
    for name, field in COMPONENTS:
        amount = sum((row.get(field) or Decimal(0) for row in rows), Decimal(0))
        if name == 'answering':
            # An unrecorded answering cost of an unpriced message is the ceiling the total counted for it
            amount += sum((row.get(ANSWERING_CEILING) or Decimal(0) for row in rows), Decimal(0))
        lines.append((f'cost {name}', _eur(amount)))
    for label, field in (('cache tokens written', 'cache_write_tokens'), ('cache tokens read', 'cache_read_tokens')):
        lines.append((label, str(sum(row.get(field) or 0 for row in rows))))
    return Section('Cost, all reasons', tuple(lines))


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


def _counted(part: int, whole: int) -> str:
    return f'{part} ({_share(part, whole)})'


def _by_name(values: Iterable[object], missing: str) -> list[tuple[str, int]]:
    """Counts of each value, sorted by name ignoring case, with null counted as `missing` and listed last."""
    counts = Counter(values)
    named = sorted(
        ((value, n) for value, n in counts.items() if value is not None), key=lambda item: str(item[0]).casefold()
    )
    return [(str(value), n) for value, n in named] + ([(missing, counts[None])] if None in counts else [])


def retrieval(rows: Sequence[Row]) -> Section:
    """Story 7.1: how often answers cite a source, how often retrieval degraded and why, and which index and prompt
    answered. Shares are over the answered messages retrieval recorded (`knowledge_degraded` not null), so a range
    that spans the phase 2 deploy is not diluted by phase 1 answers; the version lines are over every answered
    message, null as `none`. Prints no cited id."""
    answered = _answered(rows)
    recorded = [row for row in answered if row['knowledge_degraded'] is not None]
    lines = [('recorded by retrieval', str(len(recorded)))]
    if recorded:
        cited = sum(1 for row in recorded if row['cited_source_ids'])
        degraded = [row for row in recorded if row['knowledge_degraded']]
        lines.append(('with a cited source', _counted(cited, len(recorded))))
        lines.append(('degraded', _counted(len(degraded), len(recorded))))
        kinds = _by_name((row['knowledge_degraded_kind'] for row in degraded), 'unknown')
        lines += [(f'degraded {kind}', _counted(n, len(recorded))) for kind, n in kinds]
        indexes = _by_name((row['index_version'] for row in answered), 'none')
        lines += [(f'index {version}', _counted(n, len(answered))) for version, n in indexes]
    else:
        lines += [
            ('with a cited source', NOT_AVAILABLE),
            ('degraded', NOT_AVAILABLE),
            ('index versions', NOT_AVAILABLE),
        ]
    if answered:
        prompts = _by_name((row['prompt_version'] for row in answered), 'none')
        lines += [(f'prompt {version}', _counted(n, len(answered))) for version, n in prompts]
    else:
        lines.append(('prompt versions', NOT_AVAILABLE))
    return Section('Retrieval, answered messages only', tuple(lines))


def tools(rows: Sequence[Row]) -> Section:
    """Story 13.2: how many messages called a tool, and per tool, by name, its calls and their outcomes. Shares of
    outcomes are over that tool's calls. Prints no argument, section id or lead id."""
    calls = [call for row in rows for call in (row['tool_calls'] or ())]
    with_calls = sum(1 for row in rows if row['tool_calls'])
    lines = [('messages with a tool call', _counted(with_calls, len(rows))), ('tool calls', str(len(calls)))]
    by_tool: dict[str, list[object]] = {}
    for call in calls:
        by_tool.setdefault(str(call.get('name')), []).append(call.get('outcome'))
    for name in sorted(by_tool, key=str.casefold):
        outcomes = by_tool[name]
        lines.append((f'{name} calls', str(len(outcomes))))
        lines += [(f'{name} {outcome}', _counted(n, len(outcomes))) for outcome, n in _by_name(outcomes, 'unknown')]
    return Section('Tool use, per tool', tuple(lines))


def _mean_cost(rows: Sequence[Row]) -> str:
    if not rows:
        return NOT_AVAILABLE
    return _eur(_total(rows) / len(rows))


def reading_context(rows: Sequence[Row]) -> Section:
    """Story 16.7 (NFR29): the share of messages whose turn carried reading context (a section, a fragment or both),
    and the mean cost of a message with and without it, unpriced ones counted at the ceiling (story 19.1). Over the
    messages that recorded it (`reading_context` not null), so a range that spans the deploy is not diluted by older
    ones. Prints no text."""
    recorded = [row for row in rows if row.get('reading_context') is not None]
    carried = [row for row in recorded if row['reading_context']]
    without = [row for row in recorded if not row['reading_context']]
    lines = [
        ('recorded', str(len(recorded))),
        ('with reading context', _counted(len(carried), len(recorded)) if recorded else NOT_AVAILABLE),
    ]
    for name in READING_CONTEXT:
        count = sum(1 for row in carried if name in row['reading_context'])
        lines.append((f'with a {name}', _counted(count, len(recorded)) if recorded else NOT_AVAILABLE))
    lines += [('mean cost with', _mean_cost(carried)), ('mean cost without', _mean_cost(without))]
    return Section('Reading context, all reasons', tuple(lines))


def leads(rows: Sequence[Row], lead_rows: Sequence[Row]) -> Section:
    """Story 13.2: the leads created in the range against the conversations in it, and the leads by the status Nestor
    gave them and by the visitor type the visitor gave. Counts only: no lead's details are ever read."""
    conversations = len({row['conversation_id'] for row in rows})
    lines = [('leads', str(len(lead_rows))), ('per conversation', _share(len(lead_rows), conversations))]
    by_status = Counter(row['status'] for row in lead_rows)
    lines += [(f'leads {status}', _counted(by_status[status], len(lead_rows))) for status in LEAD_STATUSES]
    by_type = Counter(row['visitor_type'] for row in lead_rows)
    lines += [(f'leads {kind}', _counted(by_type[kind], len(lead_rows))) for kind in LEAD_VISITOR_TYPES]
    return Section('Leads against conversations', tuple(lines))


# The reasons a guardrail ends a turn with (AD-45, AD-46)
BLOCKED = (Reason.INJECTION, Reason.OFF_TOPIC, Reason.WITHHELD)


def _p95(values: Sequence[int]) -> str:
    return f'{percentile(values, 95)} ms' if values else NOT_AVAILABLE


def guardrails(rows: Sequence[Row]) -> Section:
    """Story 18.1: the turns the guardrails blocked, per reason and per deciding check, as shares of the messages; the
    page fields dropped and the fall-opens of the input stage, over the messages it judged (`guard_fell_open` not
    null); and p95 latency of blocked turns against answered ones (NFR30). Names and counts only: never a text or a
    term."""
    blocked = [row for row in rows if row['reason'] in BLOCKED]
    lines = [('blocked', _counted(len(blocked), len(rows)))]
    by_reason = Counter(row['reason'] for row in blocked)
    lines += [(f'blocked {reason.value}', _counted(by_reason[reason.value], len(rows))) for reason in BLOCKED]
    # The check that decided each block; one that only dropped a page field of an answered turn counts below
    checks = _by_name((row['guard_check'] for row in blocked), 'unknown')
    lines += [(f'blocked by {name}', _counted(n, len(rows))) for name, n in checks]
    judged = [row for row in rows if row['guard_fell_open'] is not None]
    lines.append(('judged by the input stage', str(len(judged))))
    dropped = Counter(field for row in judged for field in (row['dropped_fields'] or ()))
    lines.append(('with a dropped field', _counted(sum(1 for row in judged if row['dropped_fields']), len(judged))))
    lines += [(f'dropped {name}', _counted(dropped[name], len(judged))) for name in sorted(dropped, key=str.casefold)]
    lines.append(('fell open', _counted(sum(1 for row in judged if row['guard_fell_open']), len(judged))))
    lines.append(('p95 blocked', _p95([row['latency_ms'] for row in blocked])))
    lines.append(('p95 answered', _p95([row['latency_ms'] for row in _answered(rows)])))
    return Section('Guardrails, all reasons (nearest rank)', tuple(lines))


# What a message's answer cache lookup is grouped under for cost and latency: each `not_cacheable:<rule>` as one
NOT_CACHEABLE = 'not_cacheable'
NONE = 'none'


def _lookup_group(value: object) -> str:
    if value is None:
        return NONE
    return NOT_CACHEABLE if str(value).startswith(NOT_CACHEABLE) else str(value)


def _hit_rate(values: Sequence[object]) -> str:
    """Hits over the lookups that were made: null (no cache consulted) and `not_cacheable:<rule>` (a turn the cache
    was never read for, such as a follow-up) are left out, so the rate says how often a lookup found an entry."""
    made = [value for value in values if value is not None and not str(value).startswith(NOT_CACHEABLE)]
    return _counted(sum(1 for value in made if value == 'hit'), len(made)) if made else NOT_AVAILABLE


def _cost_and_p95(label: str, rows: Sequence[Row]) -> list[tuple[str, str]]:
    return [
        (f'{label} messages', str(len(rows))),
        (f'{label} mean cost', _mean_cost(rows)),
        (f'{label} p95', _p95([row['latency_ms'] for row in rows])),
    ]


def caches_and_routes(rows: Sequence[Row]) -> Section:
    """Story 22.2 (FR134, NFR35): the hit rate of each cache over the lookups made (`_hit_rate`), each cache's outcomes
    as shares of the messages that recorded one, the share of messages per answering model (`none` when no model
    answered: a static reply or a cache hit) and per route, then each model's and each answer cache outcome's mean cost
    and p95 latency, unpriced messages counted at the ceiling. `replay_conversations` prints this same section for its
    before and after runs, so production and the replay are computed one way (AD-55). Names, counts and figures only:
    never a key."""
    lookups = [row.get('cache_lookup') for row in rows]
    embeddings = [row.get('embedding_cache') for row in rows]
    lines = [
        ('answer cache hit rate', _hit_rate(lookups)),
        ('embedding cache hit rate', _hit_rate(embeddings)),
    ]
    made = sum(1 for value in lookups if value is not None)
    lines += [(f'answer cache {name}', _counted(n, made)) for name, n in _by_name(lookups, NONE) if name != NONE]
    made = sum(1 for value in embeddings if value is not None)
    lines += [(f'embedding cache {name}', _counted(n, made)) for name, n in _by_name(embeddings, NONE) if name != NONE]
    lines += [
        (f'model {name}', _counted(n, len(rows))) for name, n in _by_name((row.get('model_id') for row in rows), NONE)
    ]
    lines += [
        (f'route {name}', _counted(n, len(rows))) for name, n in _by_name((row.get('route') for row in rows), NONE)
    ]
    by_model: dict[str, list[Row]] = {}
    for row in rows:
        by_model.setdefault(str(row.get('model_id') or NONE), []).append(row)
    for name in sorted(by_model, key=lambda value: (value == NONE, value.casefold())):
        lines += _cost_and_p95(f'model {name}', by_model[name])
    by_lookup: dict[str, list[Row]] = {}
    for row in rows:
        by_lookup.setdefault(_lookup_group(row.get('cache_lookup')), []).append(row)
    for name in sorted(by_lookup, key=lambda value: (value == NONE, value.casefold())):
        lines += _cost_and_p95(f'answer cache {name}', by_lookup[name])
    return Section('Caches and routes, all reasons (nearest rank)', tuple(lines))


def _with_counted_cost(row: Row, prices: Prices) -> dict[str, object]:
    ceiling = _answering_ceiling_eur(row, prices)
    return {**row, COUNTED_COST: _counted_eur(row, ceiling), ANSWERING_CEILING: ceiling}


# In print order. The leads print after them, last
SECTIONS: tuple[Callable[[Sequence[Row]], Section], ...] = (
    volume,
    latency,
    cost,
    cut_off,
    labels,
    retrieval,
    tools,
    guardrails,
    reading_context,
    caches_and_routes,
)


def report(rows: Iterable[Row], lead_rows: Iterable[Row] = (), *, prices: Prices) -> list[Section]:
    """The sections, from the message rows, the lead rows and the prices an unpriced message is counted with."""
    rows = [_with_counted_cost(row, prices) for row in rows]
    return [*(build(rows) for build in SECTIONS), leads(rows, list(lead_rows))]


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
