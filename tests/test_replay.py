"""Story 22.2: stored conversations are replayed before and after, counts only (FR133, FR134, NFR38; AD-7, AD-22,
AD-55).

A scripted replay, offline: production's composition with the replay's in-memory store, caches and clock, the
production Claude adapters on a fake client (so the scope marker and the cache marks are read on the requests as the
provider would get them), and fake knowledge and lookup. It proves the ordering, the clock's expiry, the scope
marker's rotation, the refusal of production's key, the spend stop and that no text is printed.
"""

import io
import json
import re
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError

from assistant.core.ports import Knowledge, PageEvent
from assistant.core.pricing import ModelPrice, Prices
from assistant.core.stages.router import Router
from assistant.persistence.cache_store import ANSWER_PREFIX, EMBEDDING_PREFIX, Breaker, CacheStore
from assistant.persistence.embedding_cache import HIT, MISS, EmbeddingCache
from config import wiring
from evals import replay as replays
from evals.budget import RunBudget
from evals.management.commands import replay_conversations
from evals.replay import (
    BEFORE,
    PromptScope,
    ReplayStore,
    ScopedClient,
    SimulatedCache,
    SimulatedClock,
    StoredConversation,
    StoredTurn,
    after,
    composer,
    replay,
    select,
)
from tests.fakes import FakeConversationStore, FakeKnowledgeLookup, FakeKnowledgeSource, FakeLanguageModel

T0 = datetime(2026, 12, 1, 10, 0, tzinfo=UTC)
INDEX = 'index-v1'
# Visitor text a replay must never print
QUESTIONS = ('What does Nestor build with Django?', 'Does he do mobile apps too?', 'Tell me about his WMS project.')
# A question the fake classifier finds off topic: a static reply, no answering call
OFF_TOPIC = 'What is the weather like today?'
ANSWER = 'Nestor builds web applications and warehouse systems with Django for his clients.'


class FakeTime:
    """A monotonic clock that only moves when a test advances it."""

    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


class FakeAnthropic:
    """One fake Claude client for both adapters: the classifier (asked for a JSON schema) passes every question as
    simple, the model answers `ANSWER`. Every request is kept as sent. Usage reports a cache read when the cached
    prefix (the first system block, when marked) was seen before by this client, else a write: a provider's cache,
    without its lifetime."""

    def __init__(self):
        self.requests = []
        self.seen = set()
        self.messages = SimpleNamespace(create=self._create)

    def with_options(self, **options):
        return self

    def _create(self, **request):
        self.requests.append(request)
        first = request['system'][0]
        write = read = 0
        if 'cache_control' in first:
            if first['text'] in self.seen:
                read = 1000
            else:
                write = 1000
                self.seen.add(first['text'])
        if 'output_config' in request and request['output_config'].get('format'):
            verdict = 'off_topic' if OFF_TOPIC in json.dumps(request['messages']) else 'pass'
            text = json.dumps({'verdict': verdict, 'language': 'en', 'drop': [], 'complexity': 'simple'})
        else:
            text = ANSWER
        return SimpleNamespace(
            model=request['model'],
            content=[SimpleNamespace(type='text', text=text)],
            stop_reason='end_turn',
            usage=SimpleNamespace(
                input_tokens=100, output_tokens=20, cache_creation_input_tokens=write, cache_read_input_tokens=read
            ),
        )

    def systems(self, classifier):
        """The first system block of each request, the classifier's or the model's."""
        return [
            request['system'][0]
            for request in self.requests
            if ('output_config' in request and 'format' in request['output_config']) == classifier
        ]


def stored(*questions, at=T0, gap=timedelta(minutes=1), language='en', trigger=None, cost=None):
    return StoredConversation(
        tuple(
            StoredTurn(at=at + index * gap, question=question, page_language=language, trigger=trigger, cost_eur=cost)
            for index, question in enumerate(questions)
        )
    )


@pytest.fixture
def client():
    return FakeAnthropic()


@pytest.fixture
def build(client):
    knowledge = FakeKnowledgeSource(Knowledge(text='Core.', source_ids=('knowledge/log.md',), index_version=INDEX))
    lookup = FakeKnowledgeLookup(index_version=INDEX)
    return composer(
        'eval-key',
        clients={'answering': client, 'classifier': client},
        adapters={'knowledge': knowledge, 'lookup': lookup},
    )


def run(conversations, config, build, *, limit_eur='10', bound=Decimal(0), on_turn=None, prices=None):
    from django.conf import settings

    prices = settings.EVAL_PRICES if prices is None else prices
    budget = RunBudget(Decimal(limit_eur), prices)
    return replay(
        conversations,
        config,
        build=build,
        budget=budget,
        prices=prices,
        bound=lambda turn, history, config_: bound,
        history_limit=10,
        on_turn=on_turn,
    )


# --- What is read ---


def message(at, question='Q?', answer='A.', trigger=None, cost='0.001'):
    return {
        'created_at': at,
        'question': question,
        'answer': answer,
        'page_language': 'en',
        'page_path': '/en/',
        'trigger': trigger,
        'cost_eur': Decimal(cost),
    }


def test_select_leaves_out_emptied_conversations_and_orders_by_first_message():
    later = (message(T0 + timedelta(hours=2)), message(T0 + timedelta(hours=1)))
    earlier = (message(T0),)
    forgotten = (message(T0, question='', answer=''),)
    purged_answer = (message(T0, answer=''),)
    # A trigger turn's question is empty by design, and an error's answer is null: neither is emptied
    trigger = (message(T0 + timedelta(hours=3), question='', trigger='whisper-open'), message(T0, answer=None))

    selection = select([(later, ()), (forgotten, ()), (earlier, ()), (purged_answer, ()), (trigger, ())])

    assert selection.emptied == 2
    starts = [conversation.started_at for conversation in selection.conversations]
    assert starts == sorted(starts) and len(starts) == 3
    # Each conversation's turns in their stored order
    assert [turn.at for turn in selection.conversations[-1].turns] == [T0 + timedelta(hours=1), T0 + timedelta(hours=2)]
    assert select([(later, ()), (earlier, ())], limit=1).beyond_limit == 1


def test_select_gives_each_turn_the_events_since_the_previous_message():
    events = (
        PageEvent(id='scroll-cases', path='/en/', at=T0 - timedelta(seconds=5)),
        PageEvent(id='open-case', path='/en/cases/wms/', at=T0 + timedelta(minutes=3)),
        PageEvent(id='purged', path='', at=T0 + timedelta(minutes=4)),
        PageEvent(id='after-last', path='/en/', at=T0 + timedelta(hours=1)),
    )
    (conversation,) = select([((message(T0), message(T0 + timedelta(minutes=5))), events)]).conversations

    assert [event.id for event in conversation.turns[0].events] == ['scroll-cases']
    assert [event.id for event in conversation.turns[1].events] == ['open-case']


# --- The clock and the caches ---


def test_the_simulated_clock_jumps_to_stored_times_runs_in_between_and_never_goes_back():
    ticks = FakeTime()
    clock = SimulatedClock(T0, monotonic=ticks)
    ticks.now = 2.5
    assert clock.now() == T0 + timedelta(seconds=2.5)
    clock.advance_to(T0 + timedelta(days=1))
    assert clock.now() == T0 + timedelta(days=1)
    clock.advance_to(T0)
    assert clock.now() == T0 + timedelta(days=1)


def test_a_simulated_entry_expires_on_the_simulated_clock_and_a_cache_off_stores_nothing():
    clock = SimulatedClock(T0, monotonic=FakeTime())
    store = CacheStore(cache=SimulatedCache(clock, (EMBEDDING_PREFIX,)), breaker=Breaker(30))
    cache = EmbeddingCache(store, model='voyage', dimensions=2, ttl_s=60)
    key = cache.lookup('a question').key
    assert cache.store(key, [0.5, 0.25])
    assert cache.lookup('a question').outcome == HIT
    clock.advance_to(T0 + timedelta(seconds=61))
    assert cache.lookup('a question').outcome == MISS

    off = CacheStore(cache=SimulatedCache(clock, (EMBEDDING_PREFIX,)), breaker=Breaker(30))
    off.set(f'{ANSWER_PREFIX}:k', {'answer': 'x'}, 60)
    assert off.get(f'{ANSWER_PREFIX}:k') is None


def test_the_answer_cache_hits_within_its_lifetime_and_misses_after_it(build, settings):
    settings.ANSWER_CACHE_TTL_S = 3600
    within = [stored(QUESTIONS[0]), stored(QUESTIONS[0], at=T0 + timedelta(minutes=30))]
    beyond = [stored(QUESTIONS[0]), stored(QUESTIONS[0], at=T0 + timedelta(hours=2))]

    first = run(within, after(router=False), build)
    second = run(beyond, after(router=False), build)

    assert [row['cache_lookup'] for row in first.rows] == ['miss', 'hit']
    # A hit makes no model call: no model, no answering cost
    assert first.rows[1]['model_id'] is None and first.rows[1]['cost_answering_eur'] == 0
    assert [row['cache_lookup'] for row in second.rows] == ['miss', 'miss']


def test_before_has_every_cache_off_and_sends_no_cache_mark(build, client):
    result = run([stored(QUESTIONS[0]), stored(QUESTIONS[0], at=T0 + timedelta(minutes=1))], BEFORE, build)

    # The lookups still run as production's would, but nothing is served or stored
    assert [row['cache_lookup'] for row in result.rows] == ['miss', 'miss']
    assert all(row['model_id'] for row in result.rows)
    assert all('cache_control' not in block for request in client.requests for block in request['system'])
    assert not any(
        block['text'].startswith('Replay scope') for request in client.requests for block in request['system']
    )
    assert result.markers == 0
    assert all(row['route'] == 'router_off' for row in result.rows)


# --- Ordering ---


def test_turns_run_in_chronological_order_each_conversation_in_its_own(build):
    # Two visitors whose turns interleave
    a = stored(QUESTIONS[0], QUESTIONS[1], gap=timedelta(minutes=10))
    b = stored(QUESTIONS[2], QUESTIONS[1], at=T0 + timedelta(minutes=5), gap=timedelta(minutes=10))
    seen = []

    result = run([a, b], BEFORE, build, on_turn=lambda turn, record: seen.append((turn.at, record.turn)))

    assert [at for at, _ in seen] == sorted(at for at, _ in seen)
    assert [turn.question for _, turn in seen] == [QUESTIONS[0], QUESTIONS[2], QUESTIONS[1], QUESTIONS[1]]
    # The turn starts at its stored time (plus the real time the replay took to reach it, since the simulated clock runs
    # at the wall clock's pace between jumps), and a later turn carries its own conversation's history only
    assert all(at <= turn.started_at < at + timedelta(seconds=1) for at, turn in seen)
    assert [exchange.question for exchange in seen[2][1].history] == [QUESTIONS[0]]
    assert [exchange.question for exchange in seen[3][1].history] == [QUESTIONS[2]]
    assert result.conversations == 2 and result.turns == 4


def test_a_trigger_the_catalog_no_longer_knows_is_skipped_and_counted(build):
    result = run([stored('', trigger='no-such-trigger'), stored(QUESTIONS[0])], BEFORE, build)

    assert result.skipped_triggers == 1 and result.turns == 1


# --- The scope marker ---


def test_the_scope_marker_is_per_conversation_and_rotates_past_the_cache_lifetime():
    ticks = FakeTime()
    clock = SimulatedClock(T0, monotonic=ticks)
    ids = iter(range(100))
    scope = PromptScope(clock, new_id=lambda: str(next(ids)))

    scope.enter('a')
    first = scope.marker()
    clock.advance_to(T0 + timedelta(minutes=4))
    assert scope.marker() == first
    # Measured from the conversation's previous call, not its first
    clock.advance_to(T0 + timedelta(minutes=8))
    assert scope.marker() == first
    scope.enter('b')
    other = scope.marker()
    assert other != first
    scope.enter('a')
    clock.advance_to(T0 + timedelta(minutes=13, seconds=1))
    rotated = scope.marker()
    assert rotated not in (first, other)
    assert scope.markers == 3


def test_after_marks_the_fixed_block_of_both_prompts_with_the_scope(build, client):
    conversations = [
        # Two turns inside the lifetime, then one after a long gap
        StoredConversation(
            (
                StoredTurn(at=T0, question=QUESTIONS[0], page_language='en'),
                StoredTurn(at=T0 + timedelta(minutes=2), question=QUESTIONS[1], page_language='en'),
                StoredTurn(at=T0 + timedelta(minutes=30), question=QUESTIONS[2], page_language='en'),
            )
        ),
        stored(QUESTIONS[2], at=T0 + timedelta(minutes=1)),
    ]

    result = run(conversations, after(router=False), build)

    for classifier in (True, False):
        blocks = client.systems(classifier)
        assert all('cache_control' in block and block['text'].startswith('Replay scope ') for block in blocks)
    markers = [block['text'].split('\n', 1)[0] for block in client.systems(classifier=True)]
    # The classifier is called on every turn, in stored order: a, b, a, a
    assert markers[0] == markers[2] and markers[1] != markers[0] and markers[3] not in markers[:3]
    # Each prompt has its own markers, never the other's
    answering = [block['text'].split('\n', 1)[0] for block in client.systems(classifier=False)]
    assert not set(answering) & set(markers)
    assert result.markers == 6
    # No cache read across conversations or after the lifetime: the fake provider only reads within one scope
    reads = [row['classifier_cache_read_tokens'] for row in result.rows]
    assert reads == [0, 0, 1000, 0]


def test_each_prompt_s_mark_is_its_own_flag(build, client):
    run([stored(QUESTIONS[0])], after(router=False, prompt_cache_classifier=False), build)

    assert all('cache_control' not in block for block in client.systems(classifier=True))
    assert all('cache_control' in block for block in client.systems(classifier=False))


def test_the_scoped_client_keeps_the_wrapped_client_s_options():
    inner = FakeAnthropic()
    scope = PromptScope(SimulatedClock(T0, monotonic=FakeTime()))
    scope.enter('a')
    scoped = ScopedClient(inner, scope, cached=True).with_options(timeout=5, max_retries=0)
    scoped.messages.create(
        model='m', system=[{'type': 'text', 'text': 'Fixed.', 'cache_control': {}}], output_config={}
    )

    assert isinstance(scoped, ScopedClient)
    assert inner.requests[0]['system'][0]['text'].endswith('Fixed.')


# --- The router as a parameter ---


def test_the_router_is_a_parameter_of_the_composition(settings):
    settings.ROUTER_ENABLED = False
    for given, expected in ((None, False), (True, True), (False, False)):
        runner = wiring.compose(store=FakeConversationStore(), model=FakeLanguageModel(), router_enabled=given)
        (router,) = [stage for stage in runner._stages if isinstance(stage, Router)]
        assert router._enabled is expected


# --- The store ---


def test_the_store_reports_no_spend_and_opens_what_it_knows():
    store = ReplayStore()
    first, second = store.add(), store.add()
    assert store.open(first) == first and store.open(None) not in (first, second)
    assert store.spend_eur(T0, T0 + timedelta(days=30)) == 0
    assert store.recent_exchanges(first, 10) == () and store.route_history(second).strong_turns == 0


def test_a_forget_takes_the_earlier_turns_and_the_forgetting_one_out_of_the_history(build):
    from dataclasses import replace as replaced

    store = ReplayStore()
    conversation = store.add()
    records = []
    result = run(
        [stored(QUESTIONS[0], QUESTIONS[1])], BEFORE, build, on_turn=lambda turn, record: records.append(record)
    )
    assert result.turns == 2
    first, second = (replaced(record, turn=replaced(record.turn, conversation_id=conversation)) for record in records)
    store.save(first)
    store.forget(conversation)
    # The forgetting turn is saved after the forget, as the runner saves it
    store.save(replaced(second, turn=replaced(second.turn, forgotten=True)))
    assert store.recent_exchanges(conversation, 10) == ()
    store.save(first)
    assert [exchange.question for exchange in store.recent_exchanges(conversation, 10)] == [QUESTIONS[0]]


# --- The spend ---


def test_the_run_stops_before_a_turn_its_budget_cannot_fit(build):
    conversations = [stored(*QUESTIONS)]

    # The first turn's bound fits an empty budget; the second's no longer fits on top of what the first spent
    # Every call at 1000 USD per million tokens: a turn's calls cost well above a tenth of a euro
    prices = Prices(per_model={'any': ModelPrice(*(Decimal(1000),) * 4)}, usd_to_eur=Decimal(1))
    result = run(conversations, BEFORE, build, limit_eur='0.15', bound=Decimal('0.1'), prices=prices)

    assert result.budget.spent_eur > Decimal('0.1')
    assert result.turns == 1
    assert result.stopped is not None and 'the next turn' in result.stopped


# --- The command ---


@pytest.fixture
def command(monkeypatch, build, settings):
    settings.ANTHROPIC_API_KEY = 'production-key'
    settings.REPLAY_ANTHROPIC_API_KEY = 'eval-key'
    settings.VOYAGE_API_KEY = 'voyage-key'
    settings.ASSISTANT_ENABLED = True
    conversations = (
        stored(QUESTIONS[0], QUESTIONS[1], cost=Decimal('0.002')),
        stored(QUESTIONS[0], QUESTIONS[2], at=T0 + timedelta(hours=1), cost=Decimal('0.002')),
    )
    monkeypatch.setattr(replays, 'read_stored', lambda now, limit=None: replays.Selection(conversations, emptied=1))
    monkeypatch.setattr(replays, 'composer', lambda key: build)
    bounds = {'before': Decimal('0.01'), 'after': Decimal('0.01')}
    monkeypatch.setattr(
        replay_conversations.Command, '_bound', lambda self, prices: lambda turn, history, config: bounds[config.name]
    )

    def call(*args, after_bound=None):
        if after_bound is not None:
            bounds['after'] = Decimal(after_bound)
        out, err = io.StringIO(), io.StringIO()
        try:
            call_command('replay_conversations', *args, stdout=out, stderr=err)
        except CommandError as error:
            return out.getvalue(), err.getvalue(), str(error)
        return out.getvalue(), err.getvalue(), None

    return call


@pytest.mark.parametrize(('key', 'why'), [('', 'is empty'), ('production-key', "is production's")])
def test_the_command_refuses_production_s_key_or_none_before_anything(command, settings, client, key, why):
    settings.REPLAY_ANTHROPIC_API_KEY = key

    out, _, error = command()

    assert error is not None and why in error
    assert client.requests == [] and out == ''


def test_the_command_prints_the_before_the_after_and_its_spend_and_never_a_text(command, client):
    out, err, error = command('--max-spend-eur', '1')

    assert error is None
    for title in ('Replay estimate', 'Replay before', 'Replay after', 'Caches and routes', 'Before and after'):
        assert title in out
    assert re.search(r'left out, a message emptied:\s+1\n', out)
    assert 'comparable' in out and 'Replay spend' in out
    assert client.requests
    printed = out + err
    for text in (*QUESTIONS, ANSWER, 'Replay scope', 'eval-key', 'production-key'):
        assert text not in printed


def test_the_command_refuses_when_the_expected_spend_is_above_the_limit(command, client):
    # Stored cost 4 x 0.002, two runs, half again: 0.024 EUR
    out, _, error = command('--max-spend-eur', '0.02')

    assert error is not None and 'expected spend' in error
    assert 'Replay estimate' in out and client.requests == []


def test_the_command_estimates_without_a_key_and_makes_no_call(command, settings, client):
    settings.REPLAY_ANTHROPIC_API_KEY = ''

    out, _, error = command('--estimate-only')

    assert error is None and 'expected spend' in out and client.requests == []


def test_the_command_stops_at_its_spend_and_says_so(command, client):
    # The after run's first turn no longer fits what the before run left
    out, _, error = command('--max-spend-eur', '0.05', after_bound='0.05')

    assert error is not None and 'stopped' in error
    assert 'Replay before' in out and 'Replay after' in out
    assert re.search(r'comparable:\s+no:', out)
    for text in (*QUESTIONS, ANSWER):
        assert text not in out


# --- After the review: the router, the refused key, repeated errors, the answering scope ---


def test_the_after_run_routes_with_the_router_it_is_given(build, client, settings):
    settings.ROUTER_ENABLED = False

    result = run([stored(QUESTIONS[0])], after(router=True), build)

    # The classifier labels it simple: the router, switched on, routes it so
    assert [row['route'] for row in result.rows] == ['simple']


class AuthenticationError(Exception):
    """Named as the SDK's: the replay reads an error's class name."""


class RateLimitError(Exception):
    pass


class FailingAnthropic(FakeAnthropic):
    """The classifier answers; the answering model raises `error`."""

    def __init__(self, error):
        super().__init__()
        self.error = error

    def _create(self, **request):
        if not ('output_config' in request and request['output_config'].get('format')):
            self.requests.append(request)
            raise self.error
        return super()._create(**request)


def failing_build(error):
    client_ = FailingAnthropic(error)
    knowledge = FakeKnowledgeSource(Knowledge(text='Core.', source_ids=('knowledge/log.md',), index_version=INDEX))
    return composer(
        'eval-key',
        clients={'answering': client_, 'classifier': client_},
        adapters={'knowledge': knowledge, 'lookup': FakeKnowledgeLookup(index_version=INDEX)},
    )


def test_a_refused_key_stops_the_run_after_its_first_turn():
    result = run([stored(*QUESTIONS)], BEFORE, failing_build(AuthenticationError('invalid x-api-key')))

    assert result.turns == 1 and result.errors == {'AuthenticationError': 1}
    assert 'refused the run key' in result.stopped


def test_turns_failing_the_same_way_in_a_row_stop_the_run():
    conversations = [stored(*QUESTIONS), stored(*QUESTIONS, at=T0 + timedelta(hours=1))]

    result = run(conversations, BEFORE, failing_build(RateLimitError('spend limit')))

    assert result.turns == replays.REPEATED_ERRORS and 'RateLimitError' in result.stopped
    assert replays.comparison(result, result).lines[-1] == ('comparable', 'no: a run stopped or replayed fewer turns')


def test_runs_with_turns_in_error_are_not_comparable(build):
    clean = run([stored(QUESTIONS[0])], BEFORE, build)
    failed = run([stored(QUESTIONS[0])], BEFORE, failing_build(RuntimeError('overloaded')))

    assert failed.turns == clean.turns == 1
    assert dict(replays.comparison(clean, failed).lines)['comparable'] == 'no: turns in error'
    assert dict(replays.comparison(clean, clean).lines)['comparable'] == 'yes'


def test_the_classifier_never_keeps_the_answering_marker_alive(build, client):
    # The model answers at 0 and at 9 minutes; in between, two off-topic questions call the classifier alone
    conversation = StoredConversation(
        tuple(
            StoredTurn(at=T0 + timedelta(minutes=minutes), question=question, page_language='en')
            for minutes, question in ((0, QUESTIONS[0]), (3, OFF_TOPIC), (6, OFF_TOPIC), (9, QUESTIONS[1]))
        )
    )

    result = run([conversation], after(router=False), build)

    assert [row['reason'] for row in result.rows] == ['answered', 'off_topic', 'off_topic', 'answered']
    answering = [block['text'].split('\n', 1)[0] for block in client.systems(classifier=False)]
    classifier = [block['text'].split('\n', 1)[0] for block in client.systems(classifier=True)]
    # Nine minutes between the model's two calls: a new scope, though the classifier's stayed alive
    assert len(answering) == 2 and answering[0] != answering[1]
    assert len(set(classifier)) == 1
    assert result.rows[-1]['answering_cache_read_tokens'] == 0


def test_the_command_refuses_a_spend_limit_that_is_not_a_finite_number(command):
    for value in ('abc', 'NaN', 'Infinity', '0'):
        with pytest.raises(CommandError):
            call_command('replay_conversations', '--estimate-only', '--max-spend-eur', value)


def test_the_expected_spend_counts_an_unpaid_turn_at_the_mean_of_the_paid_ones():
    turns = [
        StoredTurn(at=T0, question='q', page_language='en', cost_eur=cost)
        for cost in (Decimal('0.002'), Decimal('0.004'), None, Decimal(0))
    ]
    assert replay_conversations.expected_eur(turns) == (Decimal('0.012'), 2)
