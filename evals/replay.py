"""The replay of stored conversations through the production composition, before and after (FR133, FR134, NFR36,
NFR38; AD-7, AD-22, AD-55; story 22.2).

`replay_conversations` reads the instance's stored conversations (`read_stored`) and hands them to `replay` once per
configuration. This module holds everything but the command's preflight and printing:

- `SimulatedClock`: the time the turns see. It jumps to each stored turn's time and runs at the wall clock's pace
  inside a turn, so a turn's latency is real and a cache entry expires as it would have between visitors.
- `SimulatedCache`: an in-memory Django-cache stand-in on that clock, under production's `CacheStore` (keys, prefixes,
  breaker) and so under production's answer and embedding caches. A prefix whose cache is off stores nothing, so every
  lookup is a miss. Nothing reaches Redis.
- `PromptScope` and `ScopedClient`: the replay-only scope marker (AD-55). The client wraps an Anthropic client and,
  when the provider's prompt cache is on, adds the marker at the start of the fixed block, the one marked for the
  cache; when it is off it removes the marks, as Clio sent her prompt before story 19.2. The marker is per
  conversation and changes when the simulated gap since the conversation's previous call exceeds the provider's cache
  lifetime, so the replay is never credited a cache read production's traffic would not have got.
- `ReplayStore`: one in-memory `ConversationStore` holding every replayed conversation, each opened empty and built
  from its replayed turns (its own answers become its history), reporting a month's spend of zero, so the cap never
  ends a turn. Nothing reaches the database.
- `ReplayConfig`: the caches, the provider's prompt cache per prompt (each marker judged on its own, AD-49) and the
  router, as constructor parameters: `BEFORE` has them all off, `after()` is the configuration under test.
- `replay`: every turn of every conversation in chronological order, each conversation's in its own order, through a
  runner composed by `config.wiring.compose` with the in-memory store, leads and calendar; the run's budget is asked
  before each turn and the run stops past it.
- `figures`: counts and figures only, computed by `baseline.caches_and_routes`, the section `baseline_report` prints
  for production, so the before, the after and production are computed one way.

Never a question, an answer, a key or a stored id leaves this module: a `ReplayResult` holds counts, rows of names and
figures, and the run's spend. `replay`'s `on_turn` sees each replayed turn's stored question and its record in memory,
for a caller that needs them; story 22.3's semantic evaluation (`evals.semantic`) reads the same selection's first
questions instead, without replaying a turn, and prints counts only too.
"""

import time
import uuid
from collections import Counter
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from uuid import UUID

from django.conf import settings

from assistant.core.answer_cache import answer_key
from assistant.core.ports import Exchange, PageEvent, RouteHistory, TurnRecord, Usage
from assistant.core.pricing import Prices, priced_eur
from assistant.core.runner import UnknownTrigger
from assistant.core.turn import COMPLEX, Reason
from assistant.persistence import baseline
from assistant.persistence.baseline import Section
from assistant.persistence.cache_store import ANSWER_PREFIX, EMBEDDING_PREFIX
from assistant.persistence.management.commands.purge_texts import RETENTION_DAYS
from evals.budget import ANSWERING, EMBEDDING, GUARDING, BudgetExceeded, RunBudget

# The provider's prompt cache lifetime, the five minutes AD-49 chose for the one breakpoint
CACHE_LIFETIME = timedelta(minutes=5)
# FR7: the texts are emptied 90 days after their message (`purge_texts`); the replay reads only conversations still
# whole
RETENTION = timedelta(days=RETENTION_DAYS)
# The errors that mean the provider refuses the run's key: every later turn would fail the same way
REFUSED_KEY = ('AuthenticationError', 'PermissionDeniedError')
# Turns in a row failing with the same error (a spending limit's 400, a quota's 429): the rest would fail too
REPEATED_ERRORS = 3
# The two prompts the scope marker is kept apart for (AD-49: each has its own breakpoint and its own cache)
ANSWERING_PROMPT = 'answering'
CLASSIFIER_PROMPT = 'classifier'

BEFORE_NAME = 'before'
AFTER_NAME = 'after'


@dataclass(frozen=True)
class StoredTurn:
    """One stored message as the replay asks it again: when it started, the visitor's question (empty for a trigger
    turn), the page language and path, the trigger's catalog id, the page events stored between the previous message
    and this one, and the stored cost (for the estimate). The page title, the reading context's text and the memory
    state were never stored, so they are not replayed."""

    at: datetime
    question: str
    page_language: str
    page_path: str | None = None
    trigger: str | None = None
    events: tuple[PageEvent, ...] = ()
    cost_eur: Decimal | None = None


@dataclass(frozen=True)
class StoredConversation:
    turns: tuple[StoredTurn, ...]

    @property
    def started_at(self) -> datetime:
        return self.turns[0].at


@dataclass(frozen=True)
class Selection:
    """What `read_stored` found: the conversations to replay, oldest first, and how many it left out and why."""

    conversations: tuple[StoredConversation, ...]
    emptied: int = 0
    beyond_limit: int = 0


def emptied(question: str, answer: str | None, trigger: str | None) -> bool:
    """Whether a stored message was emptied by a forget or the purge: a question emptied that was not a trigger's, or
    an answer emptied (a null answer, an error before any reply, stays null)."""
    return (question == '' and not trigger) or answer == ''


def select(
    conversations: Iterable[tuple[tuple[dict, ...], tuple[PageEvent, ...]]], *, limit: int | None = None
) -> Selection:
    """The conversations to replay from their stored messages (dicts with `created_at`, `question`, `answer`,
    `page_language`, `page_path`, `trigger`, `cost_eur`) and their stored page events: any with an emptied message
    left out, the rest oldest first, at most `limit`. Each message carries the page events that happened after the
    previous message and up to it, those whose page path the purge or a forget kept."""
    whole, skipped = [], 0
    for messages, events in conversations:
        messages = sorted(messages, key=lambda message: message['created_at'])
        if not messages:
            continue
        if any(emptied(message['question'], message['answer'], message['trigger']) for message in messages):
            skipped += 1
            continue
        events = sorted((event for event in events if event.path), key=lambda event: event.at)
        turns, previous = [], None
        for message in messages:
            at = message['created_at']
            carried = tuple(event for event in events if (previous is None or event.at > previous) and event.at <= at)
            turns.append(
                StoredTurn(
                    at=at,
                    question=message['question'],
                    page_language=message['page_language'],
                    page_path=message['page_path'] or None,
                    trigger=message['trigger'] or None,
                    events=carried,
                    cost_eur=message['cost_eur'],
                )
            )
            previous = at
        whole.append(StoredConversation(tuple(turns)))
    whole.sort(key=lambda conversation: conversation.started_at)
    beyond = 0
    if limit is not None and len(whole) > limit:
        beyond = len(whole) - limit
        whole = whole[:limit]
    return Selection(tuple(whole), emptied=skipped, beyond_limit=beyond)


def read_stored(now: datetime, *, limit: int | None = None) -> Selection:
    """The instance's conversations started within the last 90 days, read from the database (reads only)."""
    from assistant.persistence.models import Conversation, Message
    from assistant.persistence.models import PageEvent as PageEventRow

    cutoff = now - RETENTION
    ids = list(Conversation.objects.filter(created_at__gte=cutoff).values_list('id', flat=True))
    messages: dict[UUID, list[dict]] = {conversation_id: [] for conversation_id in ids}
    rows = Message.objects.filter(conversation_id__in=ids).values(
        'conversation_id', 'created_at', 'question', 'answer', 'page_language', 'page_path', 'trigger', 'cost_eur'
    )
    for row in rows:
        messages[row.pop('conversation_id')].append(row)
    events: dict[UUID, list[PageEvent]] = {conversation_id: [] for conversation_id in ids}
    for conversation_id, event_id, path, at in PageEventRow.objects.filter(conversation_id__in=ids).values_list(
        'conversation_id', 'event_id', 'page_path', 'occurred_at'
    ):
        events[conversation_id].append(PageEvent(id=event_id, path=path, at=at))
    return select(((tuple(messages[key]), tuple(events[key])) for key in ids), limit=limit)


# --- The simulated clock and caches ---


class SimulatedClock:
    """The `Clock` port on stored time: `advance_to` jumps to a stored turn's time, never back, and between jumps the
    clock runs at the wall clock's pace."""

    def __init__(self, start: datetime, monotonic: Callable[[], float] = time.monotonic):
        self._monotonic = monotonic
        self._at = start
        self._mark = monotonic()

    def now(self) -> datetime:
        return self._at + timedelta(seconds=self._monotonic() - self._mark)

    def advance_to(self, at: datetime) -> None:
        self._at = max(at, self.now())
        self._mark = self._monotonic()


class SimulatedCache:
    """The few Django cache methods `CacheStore` calls, in memory, each entry expiring on the simulated clock. Keys
    under a prefix not in `prefixes` are never stored, so that cache is off: every lookup misses."""

    def __init__(self, clock, prefixes: Iterable[str] = (ANSWER_PREFIX, EMBEDDING_PREFIX)):
        self._clock = clock
        self._prefixes = frozenset(prefixes)
        self._entries: dict[str, tuple[datetime | None, object]] = {}
        self.writes = Counter()

    def _live(self, key):
        held = self._entries.get(key)
        if held is None:
            return None
        expires, value = held
        if expires is not None and self._clock.now() >= expires:
            del self._entries[key]
            return None
        return held

    def get(self, key, default=None):
        held = self._live(key)
        return default if held is None else held[1]

    def set(self, key, value, timeout=None):
        prefix = key.split(':', 1)[0]
        if prefix not in self._prefixes:
            return
        expires = None if timeout is None else self._clock.now() + timedelta(seconds=timeout)
        self._entries[key] = (expires, value)
        self.writes[prefix] += 1

    def delete_many(self, keys):
        for key in keys:
            self._entries.pop(key, None)

    def make_key(self, key, version=None):
        return key


# --- The replay-only scope marker ---


class PromptScope:
    """The marker each call of the current conversation carries (AD-55), kept apart per prompt, since each prompt has
    its own cache: a prompt's first call in a conversation gets a new one, and so does a call more than `lifetime` after
    that prompt's previous call in the conversation, on the simulated clock. The classifier's calls never keep the
    answering prompt's marker alive, nor the other way round."""

    def __init__(self, clock, lifetime: timedelta = CACHE_LIFETIME, new_id: Callable[[], str] | None = None):
        self._clock = clock
        self._lifetime = lifetime
        self._new_id = new_id or (lambda: uuid.uuid4().hex)
        self._current: object = None
        # Per conversation and prompt: its marker and when its last call was made
        self._held: dict[tuple[object, str], tuple[str, datetime]] = {}
        self.markers = 0

    def enter(self, conversation: object) -> None:
        self._current = conversation

    def marker(self, prompt: str = ANSWERING_PROMPT) -> str:
        now = self._clock.now()
        held = self._held.get((self._current, prompt))
        if held is None or now - held[1] > self._lifetime:
            self.markers += 1
            marker = f'Replay scope {self._new_id()}.\n\n'
        else:
            marker = held[0]
        self._held[(self._current, prompt)] = (marker, now)
        return marker


class _Messages:
    def __init__(self, owner):
        self._owner = owner

    def create(self, **request):
        return self._owner._create(**request)


class ScopedClient:
    """An Anthropic client whose calls carry the replay's scope marker at the start of the fixed block when the
    provider's prompt cache is on (`cached`), and no cache mark at all when it is off. Everything else is the wrapped
    client's: the request, its timeouts and its retries."""

    def __init__(self, inner, scope: PromptScope, *, cached: bool, prompt: str = ANSWERING_PROMPT):
        self._inner = inner
        self._scope = scope
        self._cached = cached
        self._prompt = prompt
        self.messages = _Messages(self)

    def with_options(self, **options):
        return ScopedClient(self._inner.with_options(**options), self._scope, cached=self._cached, prompt=self._prompt)

    def _create(self, **request):
        system = request.get('system')
        if isinstance(system, list) and system:
            blocks = [dict(block) for block in system]
            if not self._cached:
                for block in blocks:
                    block.pop('cache_control', None)
            elif 'cache_control' in blocks[0]:
                blocks[0]['text'] = self._scope.marker(self._prompt) + blocks[0]['text']
            request = {**request, 'system': blocks}
        return self._inner.messages.create(**request)


# --- The in-memory store ---


class ReplayStore:
    """Every replayed conversation in memory, as the real store would hold the replayed turns (AD-16, AD-40, AD-43,
    AD-53): the history is a conversation's own answered turns, the route history counts its own records, and the
    month's spend is zero. `records` keeps every saved record in order."""

    def __init__(self):
        self._records: dict[UUID, list[TurnRecord]] = {}
        self._events: dict[UUID, list[PageEvent]] = {}
        self._keys: dict[UUID, list[str]] = {}
        # Per conversation that forgot: how many of its records came before, which the history no longer shows
        self._forgotten: dict[UUID, int] = {}
        self.records: list[TurnRecord] = []

    def add(self) -> UUID:
        conversation_id = uuid.uuid4()
        self._records[conversation_id] = []
        self._events[conversation_id] = []
        self._keys[conversation_id] = []
        return conversation_id

    def open(self, conversation_id: UUID | None) -> UUID:
        return conversation_id if conversation_id in self._records else self.add()

    def recent_exchanges(self, conversation_id: UUID, limit: int) -> tuple[Exchange, ...]:
        if limit < 1:
            return ()
        records = self._records.get(conversation_id, [])
        exchanges = [
            Exchange(
                question=record.turn.question,
                answer=record.answer,
                at=record.turn.started_at,
                trigger=None if record.turn.trigger is None else record.turn.trigger.id,
                page_path=record.turn.page_path,
            )
            for record in records[self._forgotten.get(conversation_id, 0) :]
            if record.reason == Reason.ANSWERED
            and record.answer
            and (record.turn.question or record.turn.trigger is not None)
        ]
        return tuple(exchanges[-limit:])

    def history_chars(self, conversation_id: UUID, limit: int) -> int:
        return sum(
            len(exchange.question) + len(exchange.answer) for exchange in self.recent_exchanges(conversation_id, limit)
        )

    def save(self, record: TurnRecord) -> None:
        turn = record.turn
        self.records.append(record)
        self._records.setdefault(turn.conversation_id, []).append(record)
        if turn.forgotten:
            # As the real store empties it: the forgetting turn's own text never comes back as history (AD-40)
            self._forgotten[turn.conversation_id] = len(self._records[turn.conversation_id])
            return
        knowledge = turn.knowledge
        keys = self._keys.setdefault(turn.conversation_id, [])
        if knowledge is not None and knowledge.embedding_cache_key:
            keys.append(knowledge.embedding_cache_key)
        if answer_key(turn):
            keys.append(answer_key(turn))

    def save_events(self, conversation_id: UUID, events: tuple[PageEvent, ...]) -> None:
        held = self._events.setdefault(conversation_id, [])
        known = {(event.id, event.at) for event in held}
        held.extend(event for event in events if (event.id, event.at) not in known)
        held.sort(key=lambda event: event.at)

    def recent_events(self, conversation_id: UUID, limit: int) -> tuple[PageEvent, ...]:
        if limit < 1:
            return ()
        return tuple(event for event in self._events.get(conversation_id, ()) if event.path)[-limit:]

    def forget(self, conversation_id: UUID) -> None:
        self._forgotten[conversation_id] = len(self._records.get(conversation_id, ()))
        self._keys[conversation_id] = []
        self._events[conversation_id] = [replace(event, path='') for event in self._events.get(conversation_id, ())]

    def cache_keys(self, conversation_id: UUID) -> tuple[str, ...]:
        return tuple(dict.fromkeys(self._keys.get(conversation_id, ())))

    def memory_offered(self, conversation_id: UUID) -> bool:
        return any(
            record.reason == Reason.ANSWERED and record.turn.memory_offer
            for record in self._records.get(conversation_id, ())
        )

    def route_history(self, conversation_id: UUID) -> RouteHistory:
        turns = [record.turn for record in self._records.get(conversation_id, ())]
        return RouteHistory(
            complex_before=any(turn.guard_complexity == COMPLEX for turn in turns),
            strong_turns=sum(1 for turn in turns if turn.route == COMPLEX and turn.usages),
        )

    def spend_eur(self, start: datetime, end: datetime) -> Decimal:
        return Decimal(0)


# --- The configurations and the run ---


@dataclass(frozen=True)
class ReplayConfig:
    """What a run has on: each of Clio's caches, the provider's prompt cache for each prompt, and the router."""

    name: str
    answer_cache: bool = False
    embedding_cache: bool = False
    prompt_cache_answering: bool = False
    prompt_cache_classifier: bool = False
    router: bool = False

    @property
    def prefixes(self) -> tuple[str, ...]:
        return tuple(
            prefix
            for prefix, on in ((ANSWER_PREFIX, self.answer_cache), (EMBEDDING_PREFIX, self.embedding_cache))
            if on
        )

    def described(self) -> str:
        flags = (
            ('answer cache', self.answer_cache),
            ('embedding cache', self.embedding_cache),
            ('prompt cache answering', self.prompt_cache_answering),
            ('prompt cache classifier', self.prompt_cache_classifier),
            ('router', self.router),
        )
        return ', '.join(f'{name} {"on" if on else "off"}' for name, on in flags)


# Clio before phase 6: no cache of hers, no mark for the provider's cache, one model
BEFORE = ReplayConfig(BEFORE_NAME)


def after(*, router: bool, prompt_cache_answering: bool = True, prompt_cache_classifier: bool = True) -> ReplayConfig:
    """The configuration under test: both caches and the provider's prompt cache on, the router as given."""
    return ReplayConfig(
        AFTER_NAME,
        answer_cache=True,
        embedding_cache=True,
        prompt_cache_answering=prompt_cache_answering,
        prompt_cache_classifier=prompt_cache_classifier,
        router=router,
    )


@dataclass
class ReplayResult:
    """What one run did, in counts and figures: never a text."""

    config: ReplayConfig
    rows: list[dict] = field(default_factory=list)
    conversations: int = 0
    turns: int = 0
    skipped_triggers: int = 0
    errors: Counter = field(default_factory=Counter)
    markers: int = 0
    # The most a turn started after its stored time, when the turns before it ran past it (real latency on stored time)
    largest_lag: timedelta = timedelta(0)
    fell_open: int = 0
    stopped: str | None = None
    budget: RunBudget | None = None


# What `replay` composes a runner with: the run's store, clock, caches and model clients by name, given the config
Build = Callable[..., object]
# What a turn may cost at most, asked of the budget before it: (the stored turn, its history's characters, the config)
Bound = Callable[[StoredTurn, int, ReplayConfig], Decimal]


def replay(
    conversations: Sequence[StoredConversation],
    config: ReplayConfig,
    *,
    build: Build,
    budget: RunBudget,
    prices: Prices,
    bound: Bound,
    history_limit: int,
    on_turn: Callable[[StoredTurn, TurnRecord | None], None] | None = None,
) -> ReplayResult:
    """Replays `conversations` under `config`: each turn at its stored time, all of them in chronological order and
    each conversation's in its own. `build(store=, clock=, cache=, scope=, config=)` returns the runner. Before each
    turn the budget is asked for `bound`'s figure; past it the run stops, keeping what it replayed. Each turn's calls
    are priced with `prices` into the budget and its row."""
    start = min((conversation.started_at for conversation in conversations), default=datetime.now(UTC))
    clock = SimulatedClock(start)
    cache = SimulatedCache(clock, config.prefixes)
    scope = PromptScope(clock)
    store = ReplayStore()
    runner = build(store=store, clock=clock, cache=cache, scope=scope, config=config)
    result = ReplayResult(config=config, budget=budget)
    ids = [store.add() for _ in conversations]
    schedule = sorted(
        (turn.at, index, position, turn)
        for index, conversation in enumerate(conversations)
        for position, turn in enumerate(conversation.turns)
    )
    replayed = set()
    repeated, last_error = 0, None
    for _, index, _, turn in schedule:
        conversation_id = ids[index]
        try:
            budget.require(bound(turn, store.history_chars(conversation_id, history_limit), config), 'the next turn')
        except BudgetExceeded as error:
            result.stopped = str(error)
            break
        clock.advance_to(turn.at)
        result.largest_lag = max(result.largest_lag, clock.now() - turn.at)
        scope.enter(conversation_id)
        saved = len(store.records)
        raised = None
        try:
            runner.run(
                turn.question,
                turn.page_language,
                conversation_id,
                page_path=turn.page_path,
                events=turn.events,
                trigger=turn.trigger,
            )
        except UnknownTrigger:
            # The catalog no longer knows it: nothing was opened or stored
            result.skipped_triggers += 1
            continue
        except Exception as error:  # A turn in error is a result, its record saved by the runner
            raised = type(error).__name__
            result.errors[raised] += 1
        replayed.add(index)
        result.turns += 1
        record = store.records[-1] if len(store.records) > saved else None
        if record is not None:
            budget.add(ANSWERING, record.turn.usages)
            budget.add(GUARDING, record.turn.guard_usages)
            if record.turn.knowledge is not None:
                budget.add(EMBEDDING, record.turn.knowledge.usages)
            result.rows.append(row_of(record, prices))
            if record.turn.guard_fell_open:
                result.fell_open += 1
        if on_turn is not None:
            on_turn(turn, record)
        repeated = repeated + 1 if raised is not None and raised == last_error else int(raised is not None)
        last_error = raised
        if raised in REFUSED_KEY:
            result.stopped = f'the provider refused the run key ({raised})'
            break
        if repeated >= REPEATED_ERRORS:
            result.stopped = f'{repeated} turns in a row failed with {raised} (a spending limit or a quota?)'
            break
    result.conversations = len(replayed)
    result.markers = scope.markers
    return result


def _priced(usages: Iterable[Usage], prices: Prices) -> Decimal:
    return sum((priced_eur(usage, prices) for usage in usages), Decimal(0))


def row_of(record: TurnRecord, prices: Prices) -> dict:
    """A replayed turn as a row of `baseline`'s sections: names and figures, never a text or a key."""
    turn = record.turn
    usages = turn.usages
    knowledge = turn.knowledge
    answering = _priced(usages, prices)
    classifier = _priced(turn.guard_usages, prices)
    embedding = _priced(knowledge.usages if knowledge is not None else (), prices)
    total = answering + classifier + embedding
    return {
        'conversation_id': turn.conversation_id,
        'reason': str(Reason(record.reason).value),
        'latency_ms': record.latency_ms,
        'cost_eur': total,
        baseline.COUNTED_COST: total,
        'cost_answering_eur': answering,
        'cost_classifier_eur': classifier,
        'cost_embedding_eur': embedding,
        'model_id': usages[-1].model_id if usages else None,
        'route': turn.route,
        'cache_lookup': turn.cache_lookup,
        'embedding_cache': knowledge.embedding_cache if knowledge is not None else None,
        'answering_cache_write_tokens': sum(usage.cache_write_tokens for usage in usages),
        'answering_cache_read_tokens': sum(usage.cache_read_tokens for usage in usages),
        'classifier_cache_write_tokens': sum(usage.cache_write_tokens for usage in turn.guard_usages),
        'classifier_cache_read_tokens': sum(usage.cache_read_tokens for usage in turn.guard_usages),
    }


# --- The figures ---

EUR = Decimal('0.000001')


def eur(value: Decimal) -> str:
    return f'{value.quantize(EUR, rounding=ROUND_HALF_UP)} EUR'


def per_conversation(result: ReplayResult) -> Decimal | None:
    if not result.conversations:
        return None
    return sum((row['cost_eur'] for row in result.rows), Decimal(0)) / result.conversations


def _p95(rows) -> int | None:
    values = [row['latency_ms'] for row in rows if row['reason'] == Reason.ANSWERED.value]
    return baseline.percentile(values, 95) if values else None


def figures(result: ReplayResult) -> list[Section]:
    """One run's sections: what it replayed, its cost per conversation and by component, the prompt cache's tokens,
    then `baseline.caches_and_routes` over its turns."""
    rows = result.rows
    cost = per_conversation(result)
    p95 = _p95(rows)
    lines = [
        ('configuration', result.config.described()),
        ('conversations', str(result.conversations)),
        ('turns', str(result.turns)),
        ('turns skipped, trigger unknown', str(result.skipped_triggers)),
        ('turns in error', str(sum(result.errors.values()))),
        *((f'turns in error {kind}', str(n)) for kind, n in sorted(result.errors.items())),
        ('turns the classifier fell open on', str(result.fell_open)),
        ('stopped', 'no' if result.stopped is None else 'yes'),
        ('prompt cache scopes', str(result.markers)),
        ('largest start lag', f'{int(result.largest_lag.total_seconds() * 1000)} ms'),
        ('cost per conversation', 'n/a' if cost is None else eur(cost)),
        ('p95 answered', 'n/a' if p95 is None else f'{p95} ms'),
    ]
    for name in ('answering', 'classifier', 'embedding'):
        lines.append((f'cost {name}', eur(sum((row[f'cost_{name}_eur'] for row in rows), Decimal(0)))))
    for name in ('answering', 'classifier'):
        for kind in ('write', 'read'):
            lines.append((f'{name} cache tokens {kind}', str(sum(row[f'{name}_cache_{kind}_tokens'] for row in rows))))
    return [Section(f'Replay {result.config.name}', tuple(lines)), baseline.caches_and_routes(rows)]


def comparison(before: ReplayResult, after_: ReplayResult) -> Section:
    """The before and after side by side: cost per conversation and p95 of answered turns, and the change."""
    lines = []
    costs = per_conversation(before), per_conversation(after_)
    lines.append(('cost per conversation before', 'n/a' if costs[0] is None else eur(costs[0])))
    lines.append(('cost per conversation after', 'n/a' if costs[1] is None else eur(costs[1])))
    if costs[0] and costs[1] is not None:
        change = ((costs[1] - costs[0]) * 100 / costs[0]).quantize(Decimal('0.1'), rounding=ROUND_HALF_UP)
        lines.append(('cost per conversation change', f'{change} %'))
    p95s = _p95(before.rows), _p95(after_.rows)
    lines.append(('p95 answered before', 'n/a' if p95s[0] is None else f'{p95s[0]} ms'))
    lines.append(('p95 answered after', 'n/a' if p95s[1] is None else f'{p95s[1]} ms'))
    if before.stopped is not None or after_.stopped is not None or before.turns != after_.turns:
        comparable = 'no: a run stopped or replayed fewer turns'
    elif before.errors or after_.errors:
        comparable = 'no: turns in error'
    else:
        comparable = 'yes'
    lines.append(('comparable', comparable))
    return Section('Before and after', tuple(lines))


def spend(budget: RunBudget) -> Section:
    """What the replay itself spent on the evaluation workspace, by kind: not a message (AD-7)."""
    lines = [(kind, f'{entry.calls} calls, {eur(entry.cost_eur)}') for kind, entry in budget.by_kind.items()]
    lines.append(('total', eur(budget.spent_eur)))
    lines.append(('limit', eur(budget.limit_eur)))
    return Section('Replay spend (evaluation workspace, not a message)', tuple(lines))


# --- The composition ---


def anthropic_clients(key: str) -> dict:
    """The run's own Claude clients, on `key`, with production's timeouts: the answering model's and the input
    classifier's."""
    from assistant.adapters import anthropic_classifier, anthropic_model

    return {
        'answering': anthropic_model.build_client(key),
        'classifier': anthropic_classifier.build_client(key, settings.GUARDRAIL_TIMEOUT_S),
    }


def composer(key: str, *, clients: dict | None = None, adapters: dict | None = None) -> Build:
    """What `replay` builds its runner with: production's composition (`config.wiring.compose`) with the run's
    in-memory store, clock and caches, the in-memory leads, the fixed calendar, and the answering model and the input
    classifier on the run's clients, each wrapped in a `ScopedClient` for the prompt cache's marks (AD-22, AD-55). The
    answer cache is production's adapter over the simulated store, or the evaluations' bypass when the config has it
    off. `clients` replaces the Claude clients and `adapters` adds to what `compose` is given (the offline tests'
    knowledge and lookup); production's otherwise."""
    from assistant.adapters.anthropic_classifier import AnthropicClassifier
    from assistant.adapters.anthropic_model import AnthropicModel
    from assistant.adapters.redis_answer_cache import RedisAnswerCache
    from assistant.persistence.cache_store import Breaker, CacheStore
    from assistant.prompts.versions import GUARDRAIL_PROMPT_PATH, read_text
    from config.wiring import compose
    from evals.answer_cache import BypassAnswerCache
    from evals.calendar import calendar_adapters
    from evals.leads import lead_adapters

    instructions = read_text(GUARDRAIL_PROMPT_PATH)
    if instructions is None:
        raise FileNotFoundError(f'the input classifier prompt {GUARDRAIL_PROMPT_PATH} does not exist')

    def build(*, store, clock, cache, scope, config):
        own = anthropic_clients(key) if clients is None else clients
        cache_store = CacheStore(cache=cache, breaker=Breaker(settings.CACHE_BREAKER_S))
        answer_cache = RedisAnswerCache(cache_store)
        if not config.answer_cache:
            answer_cache = BypassAnswerCache(answer_cache)
        model = AnthropicModel(
            settings.ANTHROPIC_MODEL_CHEAP,
            client=ScopedClient(own['answering'], scope, cached=config.prompt_cache_answering, prompt=ANSWERING_PROMPT),
            max_tokens=settings.ANTHROPIC_MAX_TOKENS,
            thinking=settings.MODEL_THINKING,
            max_tokens_by_model=settings.MODEL_MAX_TOKENS,
        )
        classifier = AnthropicClassifier(
            settings.GUARDRAIL_MODEL,
            instructions.replace('\r\n', '\n'),
            client=ScopedClient(
                own['classifier'], scope, cached=config.prompt_cache_classifier, prompt=CLASSIFIER_PROMPT
            ),
        )
        return compose(
            store=store,
            model=model,
            classifier=classifier,
            clock=clock,
            cache_store=cache_store,
            answer_cache=answer_cache,
            router_enabled=config.router,
            **calendar_adapters(),
            **lead_adapters(),
            **(adapters or {}),
        )

    return build
