"""Story 20.1: the caches' storage, the query-embedding cache, and a forget that deletes what its conversation cached
(FR119, FR120, FR121; AD-40, AD-51, AD-52)."""

import json
import logging
import os
import uuid
from datetime import UTC, datetime

import pytest
from django.core.cache import caches
from django.core.cache.backends.locmem import LocMemCache
from django.utils.crypto import salted_hmac

from assistant.adapters.pgvector_knowledge import PgvectorKnowledge
from assistant.adapters.redis_answer_cache import RedisAnswerCache
from assistant.core import tools
from assistant.core.ports import Completion, Knowledge, ToolDefinition, ToolUse, Usage
from assistant.core.runner import Runner
from assistant.core.stages.generate import Generate, SystemPrompt
from assistant.core.stages.knowledge import LookUpKnowledge
from assistant.core.tools import FORGET_CONVERSATION, Outcome, ToolContext
from assistant.core.turn import Reason
from assistant.persistence.cache_store import (
    ANSWER_PREFIX,
    BREAKER_OPEN,
    EMBEDDING_PREFIX,
    SALT,
    Breaker,
    CacheFailed,
    CacheStore,
    cache_key,
)
from assistant.persistence.embedding_cache import FAILED, HIT, MISS, EmbeddingCache, pack, unpack
from assistant.persistence.ingestion import StoredIndex
from assistant.persistence.knowledge_search import Hit
from evals.cache_timing import TimedCacheStore, cache_block
from evals.store import CaseStore
from tests.fakes import FakeAnswerCache, FakeClock, FakeConversationStore, FakeEmbeddings, FakeLanguageModel

QUESTION = '¿Qué hizo Nestor en logística?'
MODEL = 'fake-embedding-model'
DIMENSIONS = 8
NOW = datetime(2026, 12, 17, 12, 0, tzinfo=UTC)
STORE_LOGGER = 'assistant.persistence.embedding_cache'


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


class Broken:
    """A cache backend whose every call fails, as Redis timing out does; it counts the calls that reached it."""

    def __init__(self, error=None):
        self.error = error or TimeoutError('Timeout reading from redis:6379')
        self.calls = 0

    def _fail(self, *args, **kwargs):
        self.calls += 1
        raise self.error

    get = set = delete_many = _fail

    def clear(self):
        raise AssertionError('nothing ever calls clear() on a cache')


def local(name='story-20-1'):
    cache = LocMemCache(name, {})
    cache.clear()
    return cache


def store_over(cache, clock=None):
    return CacheStore(cache=cache, breaker=Breaker(30, clock or Clock()))


def embedding_cache(store, dimensions=DIMENSIONS):
    return EmbeddingCache(store, model=MODEL, dimensions=dimensions, ttl_s=3600)


# --- Keys (AD-51) ---


def test_a_key_is_the_prefix_and_a_salted_sha256_hmac_of_the_canonical_parts():
    key = cache_key(EMBEDDING_PREFIX, (MODEL, '8', QUESTION))

    canonical = json.dumps([EMBEDDING_PREFIX, MODEL, '8', QUESTION], ensure_ascii=False, separators=(',', ':'))
    assert key == f'embedding:{salted_hmac(SALT, canonical, algorithm="sha256").hexdigest()}'
    assert len(key.split(':')[1]) == 64


def test_a_key_holds_no_visitor_text_and_changes_with_every_part():
    keys = {
        cache_key(EMBEDDING_PREFIX, (MODEL, '8', QUESTION)),
        cache_key(EMBEDDING_PREFIX, ('other-model', '8', QUESTION)),
        cache_key(EMBEDDING_PREFIX, (MODEL, '16', QUESTION)),
        cache_key(EMBEDDING_PREFIX, (MODEL, '8', QUESTION + '?')),
        cache_key(ANSWER_PREFIX, (MODEL, '8', QUESTION)),
        # Parts that join to the same text are still different keys
        cache_key(EMBEDDING_PREFIX, (MODEL, '8a', 'b')),
        cache_key(EMBEDDING_PREFIX, (MODEL, '8', 'ab')),
    }
    assert len(keys) == 7
    assert all('logística' not in key and 'Nestor' not in key for key in keys)


def test_a_key_follows_the_secret_key(settings):
    before = cache_key(EMBEDDING_PREFIX, (QUESTION,))
    settings.SECRET_KEY = 'rotated'
    assert cache_key(EMBEDDING_PREFIX, (QUESTION,)) != before


def test_an_unknown_prefix_is_refused():
    with pytest.raises(ValueError):
        cache_key('rates', ('x',))


# --- Storage, the alias and delete-by-prefix (AD-51) ---


def test_the_store_uses_the_caches_own_alias_and_never_the_throttle_s():
    store = CacheStore()
    store.set('embedding:abc', b'x', 60)

    assert caches['cache_store'].get('embedding:abc') == b'x'
    assert caches['default'].get('embedding:abc') is None


def test_a_prefix_delete_leaves_the_other_prefix_and_the_rate_limits_alone():
    store = CacheStore()
    for key in ('answer:1', 'answer:2', 'embedding:1'):
        store.set(key, b'v', 60)
    # A rate-limit counter, in the throttle's alias, and a stray one in the caches' own
    caches['default'].set('chat:20m:visitor', 3)
    caches['cache_store'].set('chat:day:visitor', 4)

    assert store.delete_prefix(ANSWER_PREFIX) == 2

    assert store.get('answer:1') is None and store.get('answer:2') is None
    assert store.get('embedding:1') == b'v'
    assert caches['default'].get('chat:20m:visitor') == 3
    assert caches['cache_store'].get('chat:day:visitor') == 4


def test_delete_many_removes_exactly_the_keys_given():
    store = CacheStore()
    for key in ('embedding:1', 'embedding:2', 'answer:1'):
        store.set(key, b'v', 60)

    store.delete_many(('embedding:1', 'answer:1', 'embedding:1'))

    assert (store.get('embedding:1'), store.get('embedding:2'), store.get('answer:1')) == (None, b'v', None)


def test_a_prefix_delete_never_calls_clear():
    class NoClear(LocMemCache):
        def clear(self):
            raise AssertionError('nothing ever calls clear() on a cache')

    cache = NoClear('no-clear', {})
    cache.set('embedding:1', b'v')
    cache.set('answer:1', b'v')

    assert store_over(cache).delete_prefix(EMBEDDING_PREFIX) == 1
    assert cache.get('answer:1') == b'v'


# --- The breaker (AD-52, AD-12) ---


def test_a_failure_opens_the_breaker_and_no_other_operation_reaches_redis():
    broken, clock = Broken(), Clock()
    store = store_over(broken, clock)

    with pytest.raises(CacheFailed) as first:
        store.get('embedding:1')
    for operation in (lambda: store.get('embedding:1'), lambda: store.set('embedding:1', b'v', 60)):
        with pytest.raises(CacheFailed) as refused:
            operation()
        assert refused.value.kind == BREAKER_OPEN

    assert first.value.kind == 'TimeoutError' and broken.calls == 1


def test_the_breaker_closes_after_its_seconds():
    broken, clock = Broken(), Clock()
    store = store_over(broken, clock)
    with pytest.raises(CacheFailed):
        store.get('k')

    clock.now += 29.9
    with pytest.raises(CacheFailed, match=BREAKER_OPEN):
        store.get('k')
    clock.now += 0.1
    with pytest.raises(CacheFailed, match='TimeoutError'):
        store.get('k')
    assert broken.calls == 2


def test_both_caches_share_the_process_s_breaker(settings):
    settings.CACHE_BREAKER_S = 30
    assert CacheStore().breaker is CacheStore().breaker
    assert RedisAnswerCache()._store.breaker is CacheStore().breaker


def test_a_breaker_must_stay_open_a_positive_time():
    with pytest.raises(ValueError):
        Breaker(0)


# --- The embedding cache (FR121, AD-51, AD-52) ---


def test_a_vector_round_trips_as_float32_bytes():
    vector = [0.5, -0.25, 1.0, 0.0]
    packed = pack(vector)
    assert isinstance(packed, bytes) and len(packed) == 16
    assert unpack(packed, 4) == vector
    assert unpack(packed, 5) is None and unpack('text', 4) is None


def test_a_miss_then_a_hit():
    cache = embedding_cache(store_over(local()))
    vector = [0.5] * DIMENSIONS

    first = cache.lookup(QUESTION)
    assert (first.outcome, first.vector) == (MISS, None)
    assert cache.store(first.key, vector)
    second = cache.lookup(QUESTION)

    assert (second.outcome, second.vector, second.key) == (HIT, vector, first.key)


def test_another_model_or_size_never_reads_the_entry():
    store = store_over(local())
    cache = embedding_cache(store)
    cache.store(cache.lookup(QUESTION).key, [0.5] * DIMENSIONS)

    other = EmbeddingCache(store, model='other', dimensions=DIMENSIONS, ttl_s=60)
    bigger = EmbeddingCache(store, model=MODEL, dimensions=DIMENSIONS * 2, ttl_s=60)
    assert other.lookup(QUESTION).outcome == MISS and bigger.lookup(QUESTION).outcome == MISS


def test_a_stored_value_holds_no_text():
    raw = local()
    cache = embedding_cache(store_over(raw))
    cache.store(cache.lookup(QUESTION).key, [0.5] * DIMENSIONS)

    (value,) = [raw.get(key.split(':', 2)[2]) for key in list(raw._cache)]
    assert isinstance(value, bytes) and QUESTION.encode() not in value


def test_a_failing_read_is_failed_and_logged_without_the_key(caplog):
    cache = embedding_cache(store_over(Broken()))
    with caplog.at_level(logging.WARNING, logger=STORE_LOGGER):
        found = cache.lookup(QUESTION)

    assert (found.outcome, found.vector) == (FAILED, None)
    (record,) = caplog.records
    assert (record.event, record.operation, record.error_kind) == ('embedding_cache_failed', 'read', 'TimeoutError')
    assert found.key not in caplog.text and QUESTION not in caplog.text


def test_a_failing_write_is_skipped():
    cache = embedding_cache(store_over(Broken()))
    assert cache.store('embedding:k', [0.5] * DIMENSIONS) is False


def test_the_lifetime_is_the_answer_cache_s(settings):
    from config import wiring

    settings.ANSWER_CACHE_TTL_S = 1234
    assert wiring.build_embedding_cache()._ttl_s == 1234


# --- Retrieval through the cache (FR121, AD-15, AD-19) ---


INDEX = StoredIndex(version='v1', model=MODEL)
HITS = [Hit(id='cases/a', title='A', url='/es/a/', language='es', text='Text.', similarity=0.9)]


@pytest.fixture
def core(tmp_path):
    path = tmp_path / 'log.md'
    path.write_text('# The core\n', encoding='utf-8')
    return path


def knowledge_with(core, embedder, cache, search=None):
    return PgvectorKnowledge(
        embedder,
        5,
        core,
        model=MODEL,
        index=lambda: INDEX,
        search=search or (lambda vector, k: HITS),
        embedding_cache=cache,
    )


def test_a_repeated_question_pays_the_embedding_once(core):
    embedder = FakeEmbeddings(dimensions=DIMENSIONS, model=MODEL)
    searched = []
    source = knowledge_with(
        core, embedder, embedding_cache(store_over(local())), search=lambda v, k: searched.append(v) or HITS
    )

    first = source.knowledge_for(QUESTION, ())
    second = source.knowledge_for(QUESTION, ())

    assert len(embedder.calls) == 1
    assert (first.embedding_cache, len(first.usages)) == (MISS, 1)
    assert (second.embedding_cache, second.usages) == (HIT, ())
    assert first.embedding_cache_key == second.embedding_cache_key
    assert first.embedding_cache_key.startswith('embedding:')
    assert searched[0] == searched[1] == embedder.vector(QUESTION)
    assert second.source_ids == first.source_ids


def test_a_failing_cache_still_answers_and_says_so(core, caplog):
    embedder = FakeEmbeddings(dimensions=DIMENSIONS, model=MODEL)
    broken = Broken()
    source = knowledge_with(core, embedder, embedding_cache(store_over(broken)))

    with caplog.at_level(logging.INFO):
        knowledge = source.knowledge_for(QUESTION, ())

    assert not knowledge.degraded and knowledge.embedding_cache == FAILED and len(knowledge.usages) == 1
    # The read failed and opened the breaker: the write never reached Redis, so the turn paid one timeout
    assert broken.calls == 1
    lines = [record for record in caplog.records if getattr(record, 'event', None) == 'embedding_cache']
    assert [line.outcome for line in lines] == [FAILED]
    assert knowledge.embedding_cache_key not in caplog.text and QUESTION not in caplog.text


def test_a_failing_write_is_recorded_as_failed(core):
    class ReadsOnly(LocMemCache):
        def set(self, *args, **kwargs):
            raise ConnectionError('down')

    embedder = FakeEmbeddings(dimensions=DIMENSIONS, model=MODEL)
    knowledge = knowledge_with(core, embedder, embedding_cache(store_over(ReadsOnly('reads-only', {})))).knowledge_for(
        QUESTION, ()
    )
    assert knowledge.embedding_cache == FAILED and not knowledge.degraded


def test_a_degraded_turn_keeps_the_entry_s_key(core):
    embedder = FakeEmbeddings(dimensions=DIMENSIONS, model=MODEL)

    def failing(vector, k):
        raise RuntimeError('search down')

    knowledge = knowledge_with(core, embedder, embedding_cache(store_over(local())), search=failing).knowledge_for(
        QUESTION, ()
    )
    assert knowledge.degraded and knowledge.embedding_cache == MISS and knowledge.embedding_cache_key


def test_without_a_cache_nothing_is_reported(core):
    knowledge = knowledge_with(core, FakeEmbeddings(dimensions=DIMENSIONS, model=MODEL), None).knowledge_for(
        QUESTION, ()
    )
    assert (knowledge.embedding_cache, knowledge.embedding_cache_key) == (None, None)


def test_production_retrieval_is_cached_in_the_caches_alias(settings):
    from config import wiring

    settings.VOYAGE_API_KEY = ''
    knowledge = wiring.build_knowledge()
    assert isinstance(knowledge._embedding_cache, EmbeddingCache)
    assert knowledge._embedding_cache._store.cache is caches['cache_store']


# --- The forget (FR119, AD-40, AD-52) ---


FORGET_CALL = ToolUse('toolu_1', FORGET_CONVERSATION, {})
PROMPT = SystemPrompt(version='clio-vX', hash='c' * 64, template='${log}')
USAGE = Usage(model_id='claude-haiku-5-5', input_tokens=10, output_tokens=10, stop_reason='end_turn')


def _asks(*uses):
    return Completion(text='', usage=USAGE, tool_uses=uses)


def test_a_forget_deletes_the_recorded_entries_before_it_empties_the_keys():
    store, answer_cache = FakeConversationStore(), FakeAnswerCache()
    context = ToolContext(uuid.uuid4(), uuid.uuid4())
    store.keys[context.conversation_id] = ['embedding:1', 'embedding:2', 'embedding:1']
    order = []
    forget = store.forget
    store.forget = lambda conversation_id: order.append('forget') or forget(conversation_id)
    delete = answer_cache.delete
    answer_cache.delete = lambda keys: order.append('delete') or delete(keys)

    executed = tools.execute(
        {FORGET_CONVERSATION: tools.forget_conversation(store, answer_cache)}, FORGET_CALL, context
    )

    assert executed.forgotten and order == ['delete', 'forget']
    assert answer_cache.deleted == [('embedding:1', 'embedding:2')]
    assert store.cache_keys(context.conversation_id) == ()


def test_a_delete_that_raises_never_stops_the_forget(caplog):
    store, answer_cache = FakeConversationStore(), FakeAnswerCache()
    answer_cache.raises = RuntimeError('embedding:1 failed')
    context = ToolContext(uuid.uuid4(), uuid.uuid4())
    store.keys[context.conversation_id] = ['embedding:1']

    executed = tools.execute(
        {FORGET_CONVERSATION: tools.forget_conversation(store, answer_cache)}, FORGET_CALL, context
    )

    assert executed.forgotten and executed.record.outcome == Outcome.OK
    assert store.forgotten == [context.conversation_id]
    assert 'embedding:1' not in caplog.text


def test_a_conversation_without_keys_deletes_nothing():
    store, answer_cache = FakeConversationStore(), FakeAnswerCache()
    tools.execute(
        {FORGET_CONVERSATION: tools.forget_conversation(store, answer_cache)},
        FORGET_CALL,
        ToolContext(uuid.uuid4(), uuid.uuid4()),
    )
    assert answer_cache.deleted == []


class KeyedKnowledge:
    """A source whose every turn wrote one embedding entry, keyed by the question."""

    def knowledge_for(self, question, history, *, page_title=None):
        return Knowledge(
            text='The core.',
            source_ids=('log',),
            embedding_cache=MISS,
            embedding_cache_key=f'embedding:{len(question)}',
        )


def _runner(store, answer_cache, script):
    generate = Generate(
        FakeLanguageModel(script=script),
        FakeClock(NOW),
        PROMPT,
        tools=(tools.forget_conversation(store, answer_cache),),
        definitions=(ToolDefinition(FORGET_CONVERSATION, 'F.', {}),),
    )
    return Runner(store, FakeClock(NOW), (LookUpKnowledge(KeyedKnowledge()), generate), answer_cache=answer_cache)


def test_the_forgetting_turn_s_own_entry_is_deleted_after_the_last_stage_and_never_recorded():
    store, answer_cache = FakeConversationStore(), FakeAnswerCache()
    conversation_id = store.add_conversation()
    _runner(store, answer_cache, [Completion(text='Hola.', usage=USAGE)]).run('Hola', 'es', conversation_id)
    assert store.cache_keys(conversation_id) == ('embedding:4',)

    result = _runner(store, answer_cache, [_asks(FORGET_CALL), Completion(text='Hecho.', usage=USAGE)]).run(
        'Sí, olvídala.', 'es', conversation_id
    )

    assert result.forgotten and result.reason == Reason.ANSWERED
    # The earlier message's entry by the tool, then this turn's own by the runner
    assert answer_cache.deleted == [('embedding:4',), ('embedding:13',)]
    assert store.cache_keys(conversation_id) == ()


def test_a_turn_that_forgets_nothing_deletes_nothing():
    store, answer_cache = FakeConversationStore(), FakeAnswerCache()
    _runner(store, answer_cache, [Completion(text='Hola.', usage=USAGE)]).run('Hola', 'es')
    assert answer_cache.deleted == []


def test_the_own_entry_is_deleted_when_the_turn_fails_after_the_forget():
    store, answer_cache = FakeConversationStore(), FakeAnswerCache()
    runner = _runner(store, answer_cache, [_asks(FORGET_CALL), RuntimeError('down')])

    with pytest.raises(RuntimeError):
        runner.run('Sí, olvídala.', 'es')

    assert answer_cache.deleted == [('embedding:13',)]


def test_a_delete_that_raises_never_fails_the_turn():
    store, answer_cache = FakeConversationStore(), FakeAnswerCache()
    answer_cache.raises = RuntimeError('down')
    result = _runner(store, answer_cache, [_asks(FORGET_CALL), Completion(text='Hecho.', usage=USAGE)]).run(
        'Sí, olvídala.', 'es'
    )
    assert result.forgotten and store.saved[-1].reason == Reason.ANSWERED


def test_the_adapter_logs_a_failed_delete_with_a_count_never_the_keys(caplog):
    answer_cache = RedisAnswerCache(store_over(Broken()))

    with caplog.at_level(logging.WARNING, logger='assistant.adapters.redis_answer_cache'):
        answer_cache.delete(('embedding:secret-1', 'answer:secret-2', 'embedding:secret-1'))

    (record,) = caplog.records
    assert (record.event, record.keys, record.error_kind) == ('cache_delete_failed', 2, 'TimeoutError')
    assert 'secret' not in caplog.text


def test_the_adapter_deletes_through_the_store():
    store = CacheStore()
    store.set('embedding:1', b'v', 60)
    RedisAnswerCache(store).delete(('embedding:1',))
    assert store.get('embedding:1') is None


def test_the_evaluations_store_reports_and_forgets_its_keys():
    store = CaseStore()
    answer_cache = FakeAnswerCache()
    runner = _runner(store, answer_cache, [Completion(text='Hola.', usage=USAGE)])
    runner.run('Hola', 'es', store.conversation_id)
    assert store.cache_keys(store.conversation_id) == ('embedding:4',)
    store.forget(store.conversation_id)
    assert store.cache_keys(store.conversation_id) == ()


# --- The live tier's cache (AD-22, NFR35) ---


def test_the_live_tier_times_its_in_memory_cache():
    ticks = iter(index * 0.001 for index in range(100))
    # Each operation reads the clock twice: it takes a millisecond
    timed = TimedCacheStore(local('timed'), monotonic=lambda: next(ticks))
    cache = embedding_cache(timed)

    found = cache.lookup(QUESTION)
    cache.store(found.key, [0.5] * DIMENSIONS)
    cache.lookup(QUESTION)

    block = cache_block(timed)
    assert block['backend'] == 'in-memory' and block['lookups'] == 2
    assert block['outcomes'] == {HIT: 1, MISS: 1}
    assert block['miss_p95_ms'] == pytest.approx(2.0, abs=0.01) and block['within_budget'] is True
    assert block['budget_ms'] == 50
    assert cache_block(None) is None


def test_the_live_tier_composes_its_own_cache_store():
    from evals.management.commands import run_evals

    source = open(run_evals.__file__, encoding='utf-8').read()
    assert "'cache_store': self.cache_store" in source and 'TimedCacheStore()' in source


# --- Settings (AD-51) ---


def _load(monkeypatch, **variables):
    from tests.test_project import _load_settings

    for name in ('CACHE_REDIS_URL', 'CACHE_BREAKER_S', 'ANSWER_CACHE_TTL_S', 'REDIS_URL'):
        monkeypatch.delenv(name, raising=False)
    return _load_settings(monkeypatch, DJANGO_SECRET_KEY='x', DATABASE_URL='postgres://a@localhost/a', **variables)


def test_the_caches_default_to_database_one_of_the_throttle_s_redis(monkeypatch):
    loaded = _load(monkeypatch, REDIS_URL='redis://redis:6379/0')
    assert loaded.CACHE_REDIS_URL == 'redis://redis:6379/1'
    alias = loaded.CACHES[loaded.CACHE_STORE_ALIAS]
    assert alias['LOCATION'] == 'redis://redis:6379/1'
    assert (
        alias['OPTIONS']
        == {'socket_connect_timeout': 0.5, 'socket_timeout': 0.5}
        == loaded.CACHES['default']['OPTIONS']
    )
    assert (loaded.ANSWER_CACHE_TTL_S, loaded.CACHE_BREAKER_S) == (7 * 86400, 30)


def test_the_caches_never_share_the_rate_limits_database(monkeypatch):
    from django.core.exceptions import ImproperlyConfigured

    with pytest.raises(ImproperlyConfigured, match='CACHE_REDIS_URL'):
        _load(monkeypatch, REDIS_URL='redis://redis:6379/1')
    with pytest.raises(ImproperlyConfigured, match='CACHE_REDIS_URL'):
        _load(monkeypatch, REDIS_URL='redis://redis:6379', CACHE_REDIS_URL='redis://redis:6379/0')
    with pytest.raises(ImproperlyConfigured, match='CACHE_REDIS_URL'):
        _load(monkeypatch, REDIS_URL='redis://localhost/0', CACHE_REDIS_URL='redis://127.0.0.1:6379?db=0')
    assert _load(monkeypatch, REDIS_URL='redis://redis:6379/1', CACHE_REDIS_URL='redis://redis:6379/2')


@pytest.mark.parametrize(
    ('redis_url', 'derived'),
    [
        ('redis://redis:6379?db=0', 'redis://redis:6379?db=1'),
        ('unix:///run/redis.sock?db=0', 'unix:///run/redis.sock?db=1'),
        ('unix:///run/redis.sock', 'unix:///run/redis.sock?db=1'),
        ('redis://:pw@redis:6379/0?socket_keepalive=true', 'redis://:pw@redis:6379/1?socket_keepalive=true'),
    ],
)
def test_the_derived_database_is_the_one_redis_reads(monkeypatch, redis_url, derived):
    assert _load(monkeypatch, REDIS_URL=redis_url).CACHE_REDIS_URL == derived


def test_a_cache_url_of_its_own_is_kept(monkeypatch):
    assert _load(monkeypatch, CACHE_REDIS_URL='redis://cache:6379/3').CACHE_REDIS_URL == 'redis://cache:6379/3'


@pytest.mark.parametrize('ttl', ['0', '-5', 'week', str(90 * 86400), str(100 * 86400)])
def test_a_lifetime_that_is_not_positive_or_not_below_ninety_days_is_refused(monkeypatch, ttl):
    from django.core.exceptions import ImproperlyConfigured

    with pytest.raises(ImproperlyConfigured, match='ANSWER_CACHE_TTL_S'):
        _load(monkeypatch, ANSWER_CACHE_TTL_S=ttl)


def test_a_lifetime_just_below_ninety_days_loads(monkeypatch):
    assert _load(monkeypatch, ANSWER_CACHE_TTL_S=str(90 * 86400 - 1)).ANSWER_CACHE_TTL_S == 90 * 86400 - 1


def test_the_settings_are_in_the_example_env():
    from pathlib import Path

    example = (Path(__file__).resolve().parent.parent / '.env.example').read_text(encoding='utf-8')
    for name in ('CACHE_REDIS_URL', 'CACHE_BREAKER_S', 'ANSWER_CACHE_TTL_S'):
        assert f'\n{name}=' in example


# --- Against Redis (CI only: REDIS_TEST_URL) ---


# The CI job's Redis, for this test alone: not a setting of the application, so it is read here (AD-11 binds the app)
REDIS_TEST_URL = os.environ.get('REDIS_TEST_URL', '')  # noqa: TID251


@pytest.mark.skipif(not REDIS_TEST_URL, reason='needs a Redis server: REDIS_TEST_URL (set in CI)')
def test_against_redis_a_prefix_delete_leaves_the_other_prefix_and_a_rate_limit_alone():
    from django.core.cache.backends.redis import RedisCache

    options = {'OPTIONS': {'socket_connect_timeout': 0.5, 'socket_timeout': 0.5}}
    caches_redis = RedisCache(REDIS_TEST_URL, options)
    # The throttle's counters, in the same database: the worst case, should both ever share one
    throttle = RedisCache(REDIS_TEST_URL, options)
    store = CacheStore(cache=caches_redis, breaker=Breaker(30))
    store.delete_prefix(ANSWER_PREFIX)
    store.delete_prefix(EMBEDDING_PREFIX)
    answers = [cache_key(ANSWER_PREFIX, (str(n),)) for n in range(1200)]
    for key in answers:
        store.set(key, b'a', 60)
    embedding = cache_key(EMBEDDING_PREFIX, ('one',))
    store.set(embedding, b'e', 60)
    throttle.set('chat:20m:visitor', 7, 60)

    assert store.delete_prefix(ANSWER_PREFIX) == 1200

    assert all(store.get(key) is None for key in answers[:5])
    assert store.get(embedding) == b'e'
    assert throttle.get('chat:20m:visitor') == 7
    store.delete_many((embedding,))
    assert store.get(embedding) is None
    throttle.delete('chat:20m:visitor')


# --- Review follow-ups ---


def test_an_error_of_this_code_fails_the_operation_without_opening_the_breaker():
    class Unpicklable(LocMemCache):
        def set(self, *args, **kwargs):
            raise TypeError('cannot pickle')

    clock = Clock()
    cache = Unpicklable('unpicklable', {})
    store = store_over(cache, clock)

    with pytest.raises(CacheFailed, match='TypeError'):
        store.set('embedding:1', object(), 60)
    assert store.get('embedding:1') is None
    assert not store.breaker.is_open


def test_a_store_that_cannot_list_its_keys_never_stops_the_forget(caplog):
    store, answer_cache = FakeConversationStore(), FakeAnswerCache()
    context = ToolContext(uuid.uuid4(), uuid.uuid4())

    def failing(conversation_id):
        raise RuntimeError('database down')

    store.cache_keys = failing
    executed = tools.execute(
        {FORGET_CONVERSATION: tools.forget_conversation(store, answer_cache)}, FORGET_CALL, context
    )

    assert executed.forgotten and store.forgotten == [context.conversation_id]
    assert any(getattr(record, 'event', None) == 'cache_delete_failed' for record in caplog.records)


def test_the_own_entry_is_deleted_when_a_later_stage_raises():
    store, answer_cache = FakeConversationStore(), FakeAnswerCache()
    runner = _runner(store, answer_cache, [_asks(FORGET_CALL), Completion(text='Hecho.', usage=USAGE)])

    def failing(turn):
        raise RuntimeError('output stage down')

    runner._stages = (*runner._stages, failing)
    with pytest.raises(RuntimeError):
        runner.run('Sí, olvídala.', 'es')

    assert answer_cache.deleted == [('embedding:13',)]
    assert store.saved[-1].reason == Reason.ERROR


def test_a_mis_sized_vector_is_logged_apart_from_an_outage(caplog):
    cache = embedding_cache(store_over(local()))
    with caplog.at_level(logging.WARNING, logger=STORE_LOGGER):
        assert cache.store('embedding:k', [0.5] * (DIMENSIONS + 1)) is False
    (record,) = caplog.records
    assert record.error_kind == 'dimension_mismatch'


def test_the_live_tier_never_times_a_cache_it_would_flush():
    from django.core.cache.backends.redis import RedisCache

    with pytest.raises(TypeError):
        TimedCacheStore(RedisCache('redis://localhost:6379/1', {}))


def test_production_composes_the_forget_and_the_runner_over_the_knowledge_cache(settings):
    from config import wiring

    settings.VOYAGE_API_KEY = ''
    cache_store_ = CacheStore(cache=local('composed'), breaker=Breaker(30))
    store = FakeConversationStore()
    runner = wiring.compose(store=store, model=FakeLanguageModel(), cache_store=cache_store_)

    assert runner._answer_cache._store is cache_store_
    (knowledge,) = [stage for stage in runner._stages if isinstance(stage, LookUpKnowledge)]
    assert knowledge._source._embedding_cache._store is cache_store_
    (generate,) = [stage for stage in runner._stages if isinstance(stage, Generate)]
    forget = generate._tools[FORGET_CONVERSATION]
    conversation_id = store.add_conversation()
    store.keys[conversation_id] = ['embedding:1']
    cache_store_.set('embedding:1', b'v', 60)

    forget.run({}, ToolContext(conversation_id, uuid.uuid4()))

    assert cache_store_.get('embedding:1') is None
