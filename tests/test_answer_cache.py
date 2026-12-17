"""Story 20.2: a context-free first question is answered from the cache, and still checked before it is sent (FR116,
FR117, FR119, FR120, FR123, FR134, NFR37, NFR38; AD-3, AD-4, AD-17, AD-20, AD-46, AD-50, AD-51, AD-52).

The offline tier proves the answer cache with a fake `AnswerCache`, without calling a model: a hit, a miss for each
rule, each part of the key, the normalisation's pairs, re-indexing, an entry from an older index, expiry, a stale cited
section, a failing read and write, a cached answer withheld by a term added after it was stored, the memory offer on a
hit, a forget that deletes the entries, and that no key holds visitor text and no value holds the question.
"""

import dataclasses
import json
import logging
import uuid
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal

import pytest

from assistant.adapters.redis_answer_cache import MALFORMED, RedisAnswerCache
from assistant.core import answer_cache
from assistant.core import runner as runner_module
from assistant.core.answer_cache import key_parts, normalise, not_storable
from assistant.core.catalog import CatalogEntry, EntryKind
from assistant.core.ports import (
    AnswerCacheError,
    CachedEntry,
    HistoryEvent,
    Knowledge,
    Section,
    ToolUse,
)
from assistant.core.pricing import ModelPrice, Prices, cost_eur
from assistant.core.runner import Runner
from assistant.core.stages.budget import Budget
from assistant.core.stages.cache import Cache
from assistant.core.stages.generate import Generate, SystemPrompt
from assistant.core.stages.input_guardrail import InputGuardrail
from assistant.core.stages.knowledge import LookUpKnowledge
from assistant.core.stages.output_guardrail import OutputGuardrail
from assistant.core.stages.router import Router
from assistant.core.tools import ToolContext, forget_conversation
from assistant.core.turn import ROUTE_SIMPLE, Reason, ToolCallRecord, Turn
from assistant.persistence.cache_store import ANSWER_PREFIX, EMBEDDING_PREFIX, CacheFailed, CacheStore, cache_key
from config import wiring
from tests.fakes import (
    DEFAULT_USAGE,
    GUARD_USAGE,
    FakeAnswerCache,
    FakeClock,
    FakeConversationStore,
    FakeInputClassifier,
    FakeKnowledgeLookup,
    FakeKnowledgeSource,
    FakeLanguageModel,
)

QUESTION = '¿Qué construye Nestor?'
PROMPT = SystemPrompt(version='clio-v35', hash='p' * 64, template='${log}')
GUARD = ('guard-v7', 'g' * 64)
INDEX = 'index-v1'
CITED = ('cases/wms/what-it-solved',)
CHUNKS = {CITED[0]: ('What it solved', 'https://nestorbracho.com/es/cases/wms/', 'es', 'The WMS text.')}
SECTIONS = (Section(id=CITED[0], title='What it solved', url='https://nestorbracho.com/es/cases/wms/'),)
ANSWER = 'Nestor construye sistemas de gestión de almacenes y aplicaciones web con Django para sus clientes.'
MODEL_TEXT = f'{ANSWER} [fuentes: {CITED[0]}]'


def knowledge(index_version=INDEX, **fields):
    return Knowledge(
        text='Core.', source_ids=('knowledge/log.md', *CITED), index_version=index_version, sections=SECTIONS, **fields
    )


class Pipeline:
    """The stages from `cache` on, as the composition orders them, with fakes for every port."""

    def __init__(self, *, terms=(), cache=None, lookup=None, source=None, model=None, store=None, clock=None):
        self.clock = clock or FakeClock()
        self.cache = cache if cache is not None else FakeAnswerCache()
        self.lookup = lookup or FakeKnowledgeLookup(chunks=CHUNKS)
        self.source = source or FakeKnowledgeSource(knowledge())
        self.model = model or FakeLanguageModel(MODEL_TEXT)
        self.store = store or FakeConversationStore()
        self.terms = terms

    def runner(self):
        stages = (
            Cache(self.cache, self.lookup, prompt=(PROMPT.version, PROMPT.hash), guard=GUARD),
            LookUpKnowledge(self.source),
            Generate(self.model, self.clock, PROMPT),
            OutputGuardrail(self.terms),
        )
        return Runner(self.store, self.clock, stages, wiring.build_catalog(), guard=GUARD, answer_cache=self.cache)

    def ask(self, question=QUESTION, conversation_id=None, **kwargs):
        result = self.runner().run(question, 'es', conversation_id, page_path='/es/', page_title='Inicio', **kwargs)
        return result, self.store.saved[-1]


def stored_pipeline(**kwargs):
    """A pipeline whose cache already holds the answer to `QUESTION`, stored by a first conversation."""
    pipeline = Pipeline(**kwargs)
    _, record = pipeline.ask()
    assert record.turn.cache_write == answer_cache.STORED
    pipeline.model.calls.clear()
    pipeline.source.calls.clear()
    return pipeline


# The normalisation (AD-50)


@pytest.mark.parametrize(
    ('first', 'second'),
    [
        ('¿Qué construye Nestor?', 'qué construye nestor?'),
        ('¿Qué construye Nestor?', '  ¿¿Qué   construye\tNestor???  '),
        ('¡Hola Clío!', 'hola clío!!!'),
        ('What does Nestor build?', 'WHAT DOES NESTOR BUILD?'),
        # NFC: a precomposed and a decomposed accent are one question
        ('¿Qué es Clío?', '¿Qué es Clío?'),
    ],
)
def test_these_questions_share_a_key(first, second):
    assert normalise(first) == normalise(second)


@pytest.mark.parametrize(
    ('first', 'second'),
    [
        # A question and a statement never share a key
        ('Nestor builds Django?', 'Nestor builds Django.'),
        ('Nestor builds Django?', 'Nestor builds Django'),
        ('¿Qué construye Nestor?', '¿Qué construyó Nestor?'),
        ('What did Nestor build for the WMS?', 'What did Nestor build before the WMS?'),
        ('Hola!', 'Hola?'),
        ('¿Qué es Clío?', '¿Que es Clio?'),
    ],
)
def test_these_questions_never_share_a_key(first, second):
    assert normalise(first) != normalise(second)


def test_normalisation_keeps_every_other_character():
    assert normalise('  ¿Cuánto cuesta, en €, el WMS (v2)?? ') == 'cuánto cuesta, en €, el wms (v2)?'


# The key's parts (AD-50, AD-51)


def turn(**fields):
    base = {
        'conversation_id': uuid.uuid4(),
        'message_id': uuid.uuid4(),
        'started_at': FakeClock().now(),
        'question': QUESTION,
        'page_language': 'es',
        'history': (),
        'page_path': '/es/',
        'page_title': 'Inicio',
        'memory': 'off',
        'routed_model': 'claude-haiku-5-5',
        'route': ROUTE_SIMPLE,
    }
    return Turn(**{**base, **fields})


@pytest.mark.parametrize(
    'change',
    [
        {'question': '¿Qué construyó Nestor?'},
        {'page_language': 'en'},
        {'page_path': '/es/cases/'},
        {'page_title': 'Casos'},
        {'memory': 'on'},
        {'memory': None},
        {'routed_model': 'claude-sonnet-5-5'},
    ],
)
def test_each_part_of_the_turn_changes_the_key(change):
    prompt = (PROMPT.version, PROMPT.hash)
    assert key_parts(turn(), prompt, GUARD) != key_parts(turn(**change), prompt, GUARD)


@pytest.mark.parametrize(
    ('prompt', 'guard'),
    [
        (('clio-v36', 'p' * 64), GUARD),
        (('clio-v35', 'q' * 64), GUARD),
        (('clio-v35', 'p' * 64), ('guard-v8', 'g' * 64)),
        (('clio-v35', 'p' * 64), ('guard-v7', 'h' * 64)),
    ],
)
def test_the_prompt_and_the_guardrail_versions_and_hashes_change_the_key(prompt, guard):
    assert key_parts(turn(), prompt, guard) != key_parts(turn(), (PROMPT.version, PROMPT.hash), GUARD)


def test_the_key_reads_the_routed_model_not_the_route():
    # The router chose the model (story 21.1): the same question routed to the other model never shares an entry
    assert 'claude-haiku-5-5' in key_parts(turn(), ('v', 'h'), GUARD)
    assert key_parts(turn(route='router_off'), ('v', 'h'), GUARD) == key_parts(turn(), ('v', 'h'), GUARD)


def test_the_adapter_s_key_is_a_keyed_hash_that_holds_no_visitor_text():
    cache = RedisAnswerCache(CacheStore())
    parts = key_parts(turn(question='¿Trabajó Nestor con Lucía en Zorvex?'), ('v', 'h'), GUARD)

    key = cache.key(parts)

    assert key == cache_key(ANSWER_PREFIX, parts)
    assert key.startswith('answer:') and len(key) == len('answer:') + 64
    for word in ('trabajó', 'nestor', 'lucía', 'zorvex', 'inicio', '/es/'):
        assert word not in key.lower()


# The rules known before the answer: never read (FR117, AD-50)


@pytest.mark.parametrize(
    ('fields', 'rule'),
    [
        (
            {'trigger': CatalogEntry(id='poke', kind=EntryKind.TRIGGER, significant=True, label='Poke', phrases={})},
            'trigger',
        ),
        ({'history_events': (HistoryEvent(at=FakeClock().now(), path='/es/', label='l', phrase='p'),)}, 'page_events'),
        ({'page_section': 'Qué resolvió'}, 'reading_context'),
        ({'page_fragment': 'texto'}, 'reading_context'),
        ({'dropped_fields': ('page_title',)}, 'dropped_field'),
        ({'guard_fell_open': True}, 'fell_open'),
        ({'question': '¿Te acuerdas de mí la próxima vez? Acuérdate de mí'}, 'remember'),
    ],
)
def test_a_turn_that_fails_a_rule_is_not_cacheable_and_the_cache_is_never_read(fields, rule):
    cache = FakeAnswerCache()
    stage = Cache(cache, FakeKnowledgeLookup(), prompt=('v', 'h'), guard=GUARD)

    after = stage(turn(**fields)).turn

    assert after.cache_lookup == f'not_cacheable:{rule}'
    assert (after.cache_key, after.cached) == (None, None)
    assert cache.keys == cache.gets == []


def test_a_follow_up_turn_is_not_cacheable():
    from assistant.core.ports import Exchange

    cache = FakeAnswerCache()
    stage = Cache(cache, FakeKnowledgeLookup(), prompt=('v', 'h'), guard=GUARD)

    after = stage(turn(history=(Exchange('Hola', 'Hola, soy Clío.'),))).turn

    assert after.cache_lookup == 'not_cacheable:history'
    assert cache.gets == []


# A hit (FR116, AD-4, AD-17, AD-20, AD-50)


def test_a_repeated_first_question_is_answered_from_the_cache_without_retrieval_or_a_model_call(caplog):
    pipeline = stored_pipeline()

    caplog.clear()
    with caplog.at_level(logging.INFO):
        result, record = pipeline.ask()

    assert (result.reason, result.answer) == (Reason.ANSWERED, ANSWER)
    assert [section.id for section in result.sources] == list(CITED)
    assert pipeline.model.calls == [] and pipeline.source.calls == []
    hit = record.turn
    assert (hit.cache_lookup, hit.cache_write) == (answer_cache.HIT, None)
    # No model and no tokens; the stored answer's prompt version and hash (FR134)
    assert hit.usages == () and hit.tool_calls == ()
    assert (hit.prompt_version, hit.prompt_hash) == (PROMPT.version, PROMPT.hash)
    assert hit.cited_source_ids == CITED
    assert hit.knowledge.sections == SECTIONS and hit.knowledge.index_version == INDEX
    assert hit.knowledge.embedding_cache is None
    # A hit is never stored again: nothing extends its lifetime
    assert len(pipeline.cache.puts) == 1
    # One line per lookup with its outcome, never the key, the question or the answer
    lines = [json.loads(r.message) for r in caplog.records if r.name == 'assistant.core.stages.cache']
    assert [line['outcome'] for line in lines] == [answer_cache.HIT]
    assert hit.cache_key not in caplog.text and 'Nestor' not in caplog.text and ANSWER not in caplog.text


def test_the_hit_continues_and_never_replies():
    pipeline = stored_pipeline()
    stage = Cache(pipeline.cache, pipeline.lookup, prompt=(PROMPT.version, PROMPT.hash), guard=GUARD)

    outcome = stage(turn(memory=None, routed_model=None, route=None))

    assert type(outcome).__name__ == 'Continue'
    assert outcome.turn.cached.entry.answer == ANSWER


def test_a_stored_entry_holds_no_question():
    pipeline = stored_pipeline()

    [(_, entry)] = pipeline.cache.puts

    assert entry == CachedEntry(
        answer=ANSWER, cited_ids=CITED, prompt_version=PROMPT.version, prompt_hash=PROMPT.hash, index_version=INDEX
    )
    assert {field.name for field in dataclasses.fields(CachedEntry)} == {
        'answer',
        'cited_ids',
        'prompt_version',
        'prompt_hash',
        'index_version',
    }


def test_a_cached_answer_is_withheld_by_a_term_added_after_it_was_stored():
    # AD-46, AD-50: the output stage checks every hit, so the term withholds it every time it is served
    pipeline = stored_pipeline()
    pipeline.terms = ('Django',)

    result, record = pipeline.ask()

    assert result.reason == Reason.WITHHELD
    assert ANSWER not in result.answer and result.sources == ()
    assert record.answer == result.answer
    assert record.turn.cache_lookup == answer_cache.HIT
    assert pipeline.model.calls == []


def test_the_runner_applies_the_memory_offer_to_a_hit_as_to_any_answer(monkeypatch):
    pipeline = stored_pipeline()
    decided = []

    def offer(question, memory, **kwargs):
        decided.append((question, memory, kwargs['answered']))
        return True

    monkeypatch.setattr(runner_module, 'offer_memory_now', offer)

    result, record = pipeline.ask()

    assert decided == [(QUESTION, None, True)]
    assert result.memory_offer is True and result.memory_offer_line
    assert record.turn.cache_lookup == answer_cache.HIT


def test_a_first_turn_hit_with_memory_off_shows_no_offer():
    # A cacheable turn has no history and does not ask to be remembered, so the runner never offers on it
    pipeline = Pipeline()
    pipeline.ask(memory='off')

    result, record = pipeline.ask(memory='off')

    assert record.turn.cache_lookup == answer_cache.HIT
    assert (result.memory_offer, result.memory_offer_line) == (False, None)


# Misses (FR116, NFR37)


def test_an_entry_from_an_older_index_is_a_miss_and_re_indexing_stores_it_again():
    pipeline = stored_pipeline()
    pipeline.lookup.index_version = 'index-v2'
    pipeline.source.knowledge = knowledge('index-v2')

    result, record = pipeline.ask()

    assert result.reason == Reason.ANSWERED and len(pipeline.model.calls) == 1
    assert (record.turn.cache_lookup, record.turn.cache_write) == (answer_cache.MISS, answer_cache.STORED)
    assert pipeline.cache.puts[-1][1].index_version == 'index-v2'
    pipeline.model.calls.clear()
    assert pipeline.ask()[1].turn.cache_lookup == answer_cache.HIT
    assert pipeline.model.calls == []


def test_an_empty_index_is_a_miss():
    pipeline = stored_pipeline()
    pipeline.lookup.index_version = None

    assert pipeline.ask()[1].turn.cache_lookup == answer_cache.MISS


def test_a_stale_cited_section_is_a_miss():
    pipeline = stored_pipeline()
    pipeline.lookup.chunks = {}

    result, record = pipeline.ask()

    assert record.turn.cache_lookup == answer_cache.MISS
    assert len(pipeline.model.calls) == 1 and result.reason == Reason.ANSWERED


def test_an_entry_from_another_prompt_is_a_miss():
    pipeline = stored_pipeline()
    [(key, entry)] = pipeline.cache.puts
    pipeline.cache.entries[key] = replace(entry, prompt_hash='z' * 64)

    assert pipeline.ask()[1].turn.cache_lookup == answer_cache.MISS


def test_an_unreadable_index_during_the_check_is_a_miss(caplog):
    pipeline = stored_pipeline()
    pipeline.lookup.error = RuntimeError('the database is down')

    with caplog.at_level(logging.WARNING):
        _, record = pipeline.ask()

    assert record.turn.cache_lookup == answer_cache.MISS
    assert 'stale_check_failed' in caplog.text


def test_an_expired_entry_is_a_miss():
    clock = FakeClock()
    pipeline = stored_pipeline(cache=FakeAnswerCache(clock=clock, ttl=timedelta(days=7)), clock=clock)
    clock.current += timedelta(days=7)

    _, record = pipeline.ask()

    assert record.turn.cache_lookup == answer_cache.MISS


def test_the_adapter_stores_each_entry_for_the_configured_lifetime():
    written = []

    class Store:
        def set(self, key, value, ttl_s):
            written.append((key, value, ttl_s))

    RedisAnswerCache(Store(), ttl_s=604800).put('answer:k', CachedEntry(ANSWER, CITED, 'v', 'h', INDEX))

    [(key, value, ttl_s)] = written
    assert (key, ttl_s) == ('answer:k', 604800)
    assert value == {
        'answer': ANSWER,
        'cited_ids': list(CITED),
        'prompt_version': 'v',
        'prompt_hash': 'h',
        'index_version': INDEX,
    }


# Failures degrade (FR120, AD-52)


def test_a_failing_read_is_read_failed_and_the_model_answers(caplog):
    pipeline = stored_pipeline()
    pipeline.cache.read_fails = 'ConnectionError'

    with caplog.at_level(logging.WARNING):
        result, record = pipeline.ask()

    assert result.reason == Reason.ANSWERED and len(pipeline.model.calls) == 1
    assert (record.turn.cache_lookup, record.turn.cache_write) == (answer_cache.READ_FAILED, None)
    assert '"error_kind": "ConnectionError"' in caplog.text
    assert record.turn.cache_key not in caplog.text


def test_a_failing_write_is_write_failed_and_the_turn_is_answered(caplog):
    pipeline = Pipeline()
    pipeline.cache.write_fails = 'TimeoutError'

    with caplog.at_level(logging.WARNING):
        result, record = pipeline.ask()

    assert result.reason == Reason.ANSWERED and result.answer == ANSWER
    assert (record.turn.cache_lookup, record.turn.cache_write) == (answer_cache.MISS, answer_cache.WRITE_FAILED)
    assert 'answer_cache_write' in caplog.text and record.turn.cache_key not in caplog.text
    # Nothing written, so no key to record
    assert pipeline.store.cache_keys(record.turn.conversation_id) == ()


def test_the_adapter_turns_a_cache_failure_into_an_answer_cache_error():
    class Failing:
        def get(self, key):
            raise CacheFailed('breaker_open')

        def set(self, key, value, ttl_s):
            raise CacheFailed('ConnectionError')

    cache = RedisAnswerCache(Failing(), ttl_s=60)
    with pytest.raises(AnswerCacheError) as read:
        cache.get('answer:k')
    with pytest.raises(AnswerCacheError) as write:
        cache.put('answer:k', CachedEntry(ANSWER, CITED, 'v', 'h', INDEX))
    assert (read.value.kind, write.value.kind) == ('breaker_open', 'ConnectionError')


@pytest.mark.parametrize(
    'value',
    [
        'an answer',
        {'answer': ANSWER},
        {'answer': ANSWER, 'cited_ids': 'x', 'prompt_version': 'v', 'prompt_hash': 'h', 'index_version': INDEX},
        {'answer': '', 'cited_ids': [], 'prompt_version': 'v', 'prompt_hash': 'h', 'index_version': INDEX},
        {
            'answer': ANSWER,
            'cited_ids': [],
            'prompt_version': 'v',
            'prompt_hash': 'h',
            'index_version': INDEX,
            'question': QUESTION,
        },
    ],
)
def test_a_value_of_another_shape_is_never_served(value):
    class Holding:
        def get(self, key):
            return value

    with pytest.raises(AnswerCacheError) as failed:
        RedisAnswerCache(Holding(), ttl_s=60).get('answer:k')
    assert failed.value.kind == MALFORMED


def test_the_adapter_round_trips_an_entry_and_reads_none_for_a_missing_key():
    cache = RedisAnswerCache(CacheStore(), ttl_s=60)
    entry = CachedEntry(ANSWER, CITED, 'v', 'h', INDEX)

    cache.put('answer:k', entry)

    assert cache.get('answer:k') == entry
    assert cache.get('answer:other') is None


# The rules known after the last stage (FR117, AD-50)


def answered(**fields):
    base = {
        'cache_lookup': answer_cache.MISS,
        'cache_key': 'answer:k',
        'knowledge': knowledge(),
        'answer': ANSWER,
        'usages': (DEFAULT_USAGE,),
        'cited_source_ids': CITED,
        'prompt_version': PROMPT.version,
        'prompt_hash': PROMPT.hash,
    }
    return turn(**{**base, **fields})


@pytest.mark.parametrize(
    ('fields', 'reason', 'rule'),
    [
        ({}, Reason.WITHHELD, 'reason'),
        ({}, Reason.TOOL_LIMIT, 'reason'),
        ({'cut_off': True}, Reason.ANSWERED, 'stop_reason'),
        ({'usages': (replace(DEFAULT_USAGE, stop_reason='refusal'),)}, Reason.ANSWERED, 'stop_reason'),
        ({'usages': ()}, Reason.ANSWERED, 'stop_reason'),
        ({'memory_offer': True}, Reason.ANSWERED, 'memory_offer'),
        ({'tool_calls': (ToolCallRecord('navigate_to', 'ok'),)}, Reason.ANSWERED, 'tool'),
        ({'tool_calls': (ToolCallRecord('get_available_slots', 'ok'),)}, Reason.ANSWERED, 'tool'),
        ({'tool_calls': (ToolCallRecord('create_contact_request', 'ok'),)}, Reason.ANSWERED, 'tool'),
        ({'tool_calls': (ToolCallRecord('forget_conversation', 'ok'),)}, Reason.ANSWERED, 'tool'),
        ({'tool_calls': (ToolCallRecord('get_case_study', 'invalid'),)}, Reason.ANSWERED, 'tool'),
        ({'tool_calls': (ToolCallRecord('a_tool_added_later', 'ok'),)}, Reason.ANSWERED, 'tool'),
        ({'knowledge': knowledge(degraded=True, degraded_kind='no_key')}, Reason.ANSWERED, 'degraded'),
        ({'knowledge': knowledge(index_version=None)}, Reason.ANSWERED, 'degraded'),
        ({'knowledge': knowledge(embedding_cache='failed')}, Reason.ANSWERED, 'cache_failed'),
    ],
)
def test_a_miss_that_fails_a_rule_is_not_stored(fields, reason, rule):
    assert not_storable(answered(**fields), reason) == rule


def test_a_miss_that_read_only_the_index_through_its_tools_is_stored():
    calls = (ToolCallRecord('get_case_study', 'ok', CITED), ToolCallRecord('get_stack', 'ok'))
    assert not_storable(answered(tool_calls=calls), Reason.ANSWERED) is None


def test_a_withheld_miss_is_never_stored():
    # The model's answer names a confidential term: withheld, and never written to the cache
    pipeline = Pipeline(terms=('Django',))

    result, record = pipeline.ask()

    assert result.reason == Reason.WITHHELD
    assert (record.turn.cache_lookup, record.turn.cache_write) == (answer_cache.MISS, 'not_stored:reason')
    assert pipeline.cache.puts == []


def test_a_miss_that_then_fails_records_why_it_was_not_stored():
    pipeline = Pipeline(model=FakeLanguageModel(script=[RuntimeError('provider down')]))

    with pytest.raises(RuntimeError):
        pipeline.ask()

    record = pipeline.store.saved[-1]
    assert record.reason == Reason.ERROR
    assert (record.turn.cache_lookup, record.turn.cache_write) == (answer_cache.MISS, 'not_stored:reason')
    assert pipeline.cache.puts == []


def test_a_key_that_cannot_be_built_is_read_failed_and_the_turn_is_answered():
    class Keyless(FakeAnswerCache):
        def key(self, parts):
            raise ValueError('no secret')

    pipeline = Pipeline(cache=Keyless())

    result, record = pipeline.ask()

    assert result.reason == Reason.ANSWERED
    assert (record.turn.cache_lookup, record.turn.cache_key, record.turn.cache_write) == ('read_failed', None, None)
    assert pipeline.cache.gets == [] and pipeline.cache.puts == []


def test_a_malformed_entry_is_a_miss_and_the_answer_replaces_it():
    class Malformed(FakeAnswerCache):
        def get(self, key):
            if key not in self.entries:
                raise AnswerCacheError(MALFORMED)
            return super().get(key)

    pipeline = Pipeline(cache=Malformed())

    _, record = pipeline.ask()

    assert (record.turn.cache_lookup, record.turn.cache_write) == (answer_cache.MISS, answer_cache.STORED)
    assert pipeline.ask()[1].turn.cache_lookup == answer_cache.HIT


def test_the_runner_records_why_a_miss_was_not_stored_and_writes_nothing():
    pipeline = Pipeline(model=FakeLanguageModel(MODEL_TEXT, usage=replace(DEFAULT_USAGE, stop_reason='max_tokens')))

    _, record = pipeline.ask()

    assert (record.turn.cache_lookup, record.turn.cache_write) == (answer_cache.MISS, 'not_stored:stop_reason')
    assert pipeline.cache.puts == []
    assert pipeline.store.cache_keys(record.turn.conversation_id) == ()


def test_a_turn_that_called_a_tool_with_effects_is_not_stored():
    navigate = ToolUse(id='t1', name='navigate_to', input={'path': '/es/'})
    model = FakeLanguageModel(
        script=[
            dataclasses.replace(
                FakeLanguageModel(MODEL_TEXT).completion, text='', tool_uses=(navigate,), usage=DEFAULT_USAGE
            ),
            FakeLanguageModel(MODEL_TEXT).completion,
        ]
    )
    pipeline = Pipeline(model=model)

    _, record = pipeline.ask()

    assert record.turn.tool_calls[0].name == 'navigate_to'
    assert record.turn.cache_write == 'not_stored:tool'
    assert pipeline.cache.puts == []


def test_a_not_cacheable_turn_records_no_write():
    pipeline = Pipeline()

    _, record = pipeline.ask(section='Qué resolvió')

    assert (record.turn.cache_lookup, record.turn.cache_write) == ('not_cacheable:reading_context', None)
    assert pipeline.cache.gets == [] and pipeline.cache.puts == []


def test_a_static_reply_before_the_cache_records_neither():
    store = FakeConversationStore()

    def disabled(turn):
        from assistant.core.turn import Reply

        return Reply(turn, 'Off.', Reason.DISABLED)

    cache = FakeAnswerCache()
    Runner(store, FakeClock(), (disabled,), answer_cache=cache).run(QUESTION, 'es')

    turn_ = store.saved[-1].turn
    assert (turn_.cache_lookup, turn_.cache_write, turn_.cache_key) == (None, None, None)


# Near the cap (FR130, AD-54; story 21.2's criterion, written here as 20.2 landed second)

CAP = Decimal('10')
CAP_PRICES = Prices(
    per_model={
        'fake-guard': ModelPrice(Decimal('1'), Decimal('5')),
        'fake-model': ModelPrice(Decimal('1'), Decimal('5')),
    },
    usd_to_eur=Decimal('1'),
)


def capped_runner(store, cache, model, classifier):
    """The composition's order from `budget` on, with the cap and the prices: `budget`, the classifier, the router (off,
    so every route is the cheap model), `cache`, `knowledge`, `generate` and `output_guardrail`."""
    clock = FakeClock()
    stages = (
        Budget(store, CAP),
        InputGuardrail({'log'}, classifier, prices=CAP_PRICES, cap_eur=CAP),
        Router(False, 'cheap-m', 'strong-m', cap_eur=CAP),
        Cache(cache, FakeKnowledgeLookup(chunks=CHUNKS), prompt=(PROMPT.version, PROMPT.hash), guard=GUARD),
        LookUpKnowledge(FakeKnowledgeSource(knowledge())),
        Generate(model, clock, PROMPT, prices=CAP_PRICES, cap_eur=CAP),
        OutputGuardrail(()),
    )
    return Runner(store, clock, stages, wiring.build_catalog(), guard=GUARD, answer_cache=cache)


def test_a_turn_the_classifier_carries_past_the_cap_is_still_served_from_the_cache():
    cache = FakeAnswerCache()
    model = FakeLanguageModel(MODEL_TEXT)
    # Early in the month the answer is stored, routed `router_off` to the cheap model
    early = FakeConversationStore()
    capped_runner(early, cache, model, FakeInputClassifier()).run(QUESTION, 'es', page_path='/es/', page_title='Inicio')
    assert (early.saved[-1].turn.route, early.saved[-1].turn.cache_write) == ('router_off', answer_cache.STORED)
    model.calls.clear()

    # Late in the month the spend is under the cap, and the classifier's own call carries the turn past it
    guard_cost = cost_eur(GUARD_USAGE, CAP_PRICES)
    spend = CAP - guard_cost / 2
    late = FakeConversationStore()
    late.add_spend(FakeClock().now(), spend)
    classifier = FakeInputClassifier()

    result = capped_runner(late, cache, model, classifier).run(QUESTION, 'es', page_path='/es/', page_title='Inicio')

    turn_ = late.saved[-1].turn
    assert turn_.month_spend_eur == spend and spend + guard_cost >= CAP
    assert len(classifier.calls) == 1 and turn_.guard_usages == (GUARD_USAGE,)
    # The first step's route, the same cheap model, so the same key: the stored answer, with no model call
    assert (turn_.route, turn_.routed_model, turn_.cache_lookup) == ('capped', 'cheap-m', answer_cache.HIT)
    assert (result.reason, result.answer) == (Reason.ANSWERED, ANSWER)
    assert model.calls == [] and turn_.usages == ()

    # Without the entry the same turn ends at the cap: `generate` counts the classifier's call before its own
    missed = FakeConversationStore()
    missed.add_spend(FakeClock().now(), spend)
    result = capped_runner(missed, FakeAnswerCache(), model, FakeInputClassifier()).run(
        QUESTION, 'es', page_path='/es/', page_title='Inicio'
    )
    assert result.reason is Reason.BUDGET_REACHED and model.calls == []
    assert missed.saved[-1].turn.cache_lookup == answer_cache.MISS


# The forget deletes the entries (FR119, AD-40, AD-51)


def test_a_forget_deletes_the_answer_entries_its_conversation_stored_or_read():
    pipeline = stored_pipeline()
    writer = pipeline.store.saved[0].turn
    _, hit = pipeline.ask()
    [(key, _)] = pipeline.cache.puts

    assert pipeline.store.cache_keys(writer.conversation_id) == (key,)
    assert pipeline.store.cache_keys(hit.turn.conversation_id) == (key,)
    forget = forget_conversation(pipeline.store, pipeline.cache)
    forget.run({}, ToolContext(writer.conversation_id, uuid.uuid4()))

    assert pipeline.cache.deleted == [(key,)]
    assert key not in pipeline.cache.entries
    assert pipeline.store.cache_keys(writer.conversation_id) == ()


# The evaluations (FR123, AD-22)


def test_the_evaluations_answer_cache_never_hits_and_never_stores():
    from evals.answer_cache import BypassAnswerCache

    inner = FakeAnswerCache()
    bypass = BypassAnswerCache(inner)
    pipeline = Pipeline(cache=bypass)

    first, record = pipeline.ask()
    second, _ = pipeline.ask()

    assert len(pipeline.model.calls) == 2
    assert bypass.reads == 2 and inner.gets == [] and inner.puts == [] and inner.entries == {}
    # The record says what production would have done
    assert record.turn.cache_lookup == answer_cache.MISS
    bypass.delete(('embedding:k',))
    assert inner.deleted == [('embedding:k',)]


def test_the_offline_tier_composes_with_the_bypass_and_never_stores(monkeypatch):
    from evals import answer_cache as eval_answer_cache
    from evals import scripted
    from evals.answer_cache import BypassAnswerCache
    from evals.cases import load_cases

    inner = FakeAnswerCache()
    monkeypatch.setattr(eval_answer_cache, 'RedisAnswerCache', lambda store=None: inner)
    composed = []
    real = scripted.compose

    def spy(**adapters):
        composed.append(adapters)
        return real(**adapters)

    monkeypatch.setattr(scripted, 'compose', spy)
    case = next(case for case in load_cases() if case.scripted_answer and not case.history and not case.trigger)
    scripted.run_scripted(case, (), ci=False)

    [adapters] = composed
    bypass = adapters['answer_cache']
    assert isinstance(bypass, BypassAnswerCache) and bypass._inner is inner
    assert inner.gets == [] and inner.puts == [] and inner.entries == {}


def test_the_live_tier_passes_the_bypass_on_its_own_cache_store():
    import inspect

    from evals.management.commands import run_evals

    source = inspect.getsource(run_evals)
    assert '**answer_cache_adapters(self.cache_store)' in source


# The store prefix commands (FR117, FR118, AD-51)


def test_clear_answer_cache_empties_the_answers_and_leaves_the_embeddings(capsys):
    from django.core.management import call_command

    store = CacheStore()
    store.set(f'{ANSWER_PREFIX}:one', {'answer': ANSWER}, 60)
    store.set(f'{ANSWER_PREFIX}:two', {'answer': ANSWER}, 60)
    store.set(f'{EMBEDDING_PREFIX}:one', b'\x00', 60)

    call_command('clear_answer_cache')

    assert store.get(f'{ANSWER_PREFIX}:one') is None and store.get(f'{ANSWER_PREFIX}:two') is None
    assert store.get(f'{EMBEDDING_PREFIX}:one') == b'\x00'
    assert '2 cached answers removed' in capsys.readouterr().out


def test_clear_answer_cache_fails_loudly_when_the_cache_cannot_be_reached(monkeypatch):
    from django.core.management import CommandError, call_command

    def failing(self, prefix):
        raise CacheFailed('ConnectionError')

    monkeypatch.setattr(CacheStore, 'delete_prefix', failing)
    with pytest.raises(CommandError, match='ConnectionError'):
        call_command('clear_answer_cache')


def test_the_ingestion_s_clear_logs_a_failure_and_never_raises(monkeypatch, caplog):
    from assistant.persistence.management.commands import ingest_knowledge

    def failing(self, prefix):
        assert prefix == ANSWER_PREFIX
        raise CacheFailed('breaker_open')

    monkeypatch.setattr(CacheStore, 'delete_prefix', failing)
    with caplog.at_level(logging.WARNING):
        assert ingest_knowledge.clear_answers() is None
    assert [record.event for record in caplog.records] == ['answer_cache_not_cleared']
