"""Stories 1.7, 2.1 and 2.2: the ports bound to their adapters, and the pipeline `kill_switch`, `budget`, `knowledge`,
`generate`."""

import importlib
import logging
import sys
import uuid
from decimal import Decimal

import pytest
from django.test import Client

from assistant.adapters.anthropic_model import AnthropicModel
from assistant.adapters.django_leads import DjangoLeadStore, LeadLimits
from assistant.adapters.django_store import DjangoConversationStore
from assistant.adapters.file_knowledge import SOURCE_ID
from assistant.adapters.pgvector_knowledge import PgvectorKnowledge
from assistant.adapters.pgvector_lookup import PgvectorLookup
from assistant.adapters.redis_answer_cache import RedisAnswerCache
from assistant.adapters.system_clock import SystemClock
from assistant.core.guardrails.patterns import markup_tags
from assistant.core.ports import Completion, Knowledge, ToolUse, Usage
from assistant.core.pricing import cost_eur
from assistant.core.runner import Runner
from assistant.core.stages.budget import Budget
from assistant.core.stages.cache import Cache
from assistant.core.stages.generate import Generate
from assistant.core.stages.input_guardrail import InputGuardrail
from assistant.core.stages.kill_switch import KillSwitch
from assistant.core.stages.knowledge import LookUpKnowledge
from assistant.core.stages.output_guardrail import OutputGuardrail
from assistant.core.stages.router import Router
from assistant.core.tools import (
    CASE_STUDY_SPEC,
    FORGET_SPEC,
    LEAD_SPEC,
    NAVIGATE_SPEC,
    SLOTS_SPEC,
    STACK_SPEC,
    ToolContext,
)
from assistant.core.turn import Reason
from assistant.persistence import knowledge_search
from assistant.persistence.ingestion import stored_index_version
from assistant.persistence.models import KnowledgeChunk, Message
from assistant.persistence.voyage_embeddings import EmbeddingError, VoyageEmbeddings
from assistant.prompts.versions import load_current, read_log
from config import wiring
from tests.fakes import (
    FakeClock,
    FakeConversationStore,
    FakeEmbeddings,
    FakeKnowledgeLookup,
    FakeKnowledgeSource,
    FakeLanguageModel,
    FakeLeadStore,
)


@pytest.fixture(autouse=True)
def fresh_runner(monkeypatch, settings):
    settings.ANTHROPIC_API_KEY = 'test-only-key'
    settings.ASSISTANT_ENABLED = True
    settings.ANTHROPIC_MONTHLY_BUDGET_EUR = Decimal('10')
    # The core alone unless a test gives a key: a local .env must not reach Voyage
    settings.VOYAGE_API_KEY = ''
    monkeypatch.setattr(wiring, '_runner', None)


def test_the_ports_are_bound_to_their_adapters():
    runner = wiring.build_runner()
    assert isinstance(runner, Runner)
    assert isinstance(runner._store, DjangoConversationStore)
    assert isinstance(runner._clock, SystemClock)


def test_the_store_prices_messages_with_the_settings_prices(settings):
    assert wiring.build_runner()._store._prices is settings.MODEL_PRICES


def test_kill_switch_runs_first_then_budget_then_the_input_guardrail_then_knowledge_then_generate_then_the_output(
    settings,
):
    settings.CONFIDENTIAL_TERMS = ('Zorvex Placeholder',)
    kill_switch, budget, guardrail, router, cache, knowledge, generate, output = wiring.build_runner()._stages
    assert isinstance(kill_switch, KillSwitch)
    assert isinstance(budget, Budget)
    assert isinstance(guardrail, InputGuardrail)
    # Phase 6 (AD-53): the router right after the input guardrail, whose label it reads
    assert isinstance(router, Router)
    # Story 20.2 (AD-50): the answer cache right after the router, whose model is part of its key, before knowledge;
    # with the current prompt and guardrail, and the runner writing the same cache
    assert isinstance(cache, Cache)
    assert cache._prompt == (wiring.current_prompt().version, wiring.current_prompt().hash)
    assert cache._guard == wiring.current_guard()
    assert isinstance(cache._cache, RedisAnswerCache)
    assert wiring.build_runner()._answer_cache is not None
    # The fake-markup pattern covers every tag the prompt template uses (AD-45)
    assert guardrail._tags == markup_tags(wiring.current_prompt().template)
    assert isinstance(knowledge, LookUpKnowledge)
    assert isinstance(knowledge._source, PgvectorKnowledge)
    assert isinstance(generate, Generate)
    # Last, with the settings' terms (AD-24, AD-46)
    assert isinstance(output, OutputGuardrail)
    assert output._terms == ('Zorvex Placeholder',)


def test_generate_uses_the_cheap_model_the_system_clock_and_the_current_prompt(settings):
    *_, generate, _ = wiring.build_runner()._stages
    assert isinstance(generate._model, AnthropicModel)
    assert isinstance(generate._clock, SystemClock)
    prompt = wiring.current_prompt()
    assert (generate._system_prompt.version, generate._system_prompt.hash) == (prompt.version, prompt.hash)
    assert generate._system_prompt.template == prompt.template


@pytest.mark.django_db
def test_a_wired_turn_gives_the_model_the_log_and_records_its_source(monkeypatch):
    # Only the network is faked: `generate` renders an empty log if `knowledge` has not run before it
    model = FakeLanguageModel(text='Nestor works on Clio.')
    monkeypatch.setattr(wiring, 'AnthropicModel', lambda *args, **kwargs: model)
    result = wiring.get_runner().run('Who is Nestor?', 'en', None)
    system_prompt, _, question = model.calls[0]
    assert question == 'Who is Nestor?'
    assert read_log().strip() in system_prompt
    message = Message.objects.get(conversation_id=result.conversation_id)
    assert message.source_ids == [SOURCE_ID]


def test_knowledge_retrieves_k_sections_with_the_settings_model_and_dimensions(settings):
    settings.VOYAGE_API_KEY = 'test-only-voyage-key'
    settings.RETRIEVAL_K = 7
    settings.EMBEDDING_MODEL = 'voyage-test'
    settings.EMBEDDING_DIMENSIONS = 16
    _, _, _, _, _, knowledge, _, _ = wiring.build_runner()._stages
    source = knowledge._source
    assert source._k == 7
    assert isinstance(source._embedder, VoyageEmbeddings)
    assert (source._embedder._model, source._embedder._dimensions) == ('voyage-test', 16)
    assert source._search is knowledge_search.search
    assert source._model == 'voyage-test'


def test_without_a_voyage_key_knowledge_has_no_embedder_and_startup_goes_on(caplog):
    with caplog.at_level(logging.WARNING, logger='assistant.adapters.pgvector_knowledge'):
        _, _, _, _, _, knowledge, _, _ = wiring.build_runner()._stages
    assert knowledge._source._embedder is None
    [record] = [record for record in caplog.records if record.name == 'assistant.adapters.pgvector_knowledge']
    assert (record.event, record.error_kind) == ('retrieval_off', 'no_key')


@pytest.mark.django_db
def test_a_wired_turn_without_a_voyage_key_answers_from_the_core_and_records_no_key(monkeypatch):
    model = FakeLanguageModel(text='Nestor works on Clio.')
    monkeypatch.setattr(wiring, 'AnthropicModel', lambda *args, **kwargs: model)

    result = wiring.get_runner().run('Who is Nestor?', 'en', None)

    assert result.reason is Reason.ANSWERED
    message = Message.objects.get(conversation_id=result.conversation_id)
    assert (message.knowledge_degraded, message.knowledge_degraded_kind) == (True, 'no_key')


def _index_one_chunk(embedder, question, model):
    KnowledgeChunk.objects.create(
        id='acme/first',
        file='a.md',
        title='Title acme/first',
        language='en',
        url='',
        text='Text of acme/first.',
        content_hash='acme/first',
        embedding_model=model,
        embedding=embedder.vector(question),
    )


@pytest.mark.django_db
def test_a_wired_turn_whose_embedding_fails_answers_through_the_api_from_the_core(monkeypatch, settings, caplog):
    settings.VOYAGE_API_KEY = 'test-only-voyage-key'
    question = 'What did Nestor build at Acme?'
    embedder = FakeEmbeddings(
        dimensions=settings.EMBEDDING_DIMENSIONS,
        model=settings.EMBEDDING_MODEL,
        error=EmbeddingError('Voyage timed out'),
    )
    monkeypatch.setattr(wiring, 'VoyageEmbeddings', lambda *args: embedder)
    # A marker citing a chunk the turn never retrieved: stripped, and nothing is cited
    model = FakeLanguageModel(text='He built a CRM.\n\n[sources: acme/first]')
    monkeypatch.setattr(wiring, 'AnthropicModel', lambda *args, **kwargs: model)
    _index_one_chunk(embedder, question, settings.EMBEDDING_MODEL)

    with caplog.at_level(logging.DEBUG):
        response = Client(raise_request_exception=False).post(
            '/api/chat/', {'message': question, 'page_language': 'en'}, content_type='application/json'
        )

    assert response.status_code == 200
    body = response.json()
    assert (body['answer'], body['reason'], body['sources']) == ('He built a CRM.', 'answered', [])
    system_prompt, _, _ = model.calls[0]
    assert read_log().strip() in system_prompt
    # The template describes the section tags since clio-v3; the slot itself holds the core alone
    slot = system_prompt.split('<log>\n', 1)[1].split('\n</log>', 1)[0]
    assert '<section ' not in slot
    message = Message.objects.get(conversation_id=body['conversation_id'])
    assert message.reason == Reason.ANSWERED
    assert (message.knowledge_degraded, message.knowledge_degraded_kind) == (True, 'EmbeddingError')
    assert message.source_ids == [SOURCE_ID]
    assert message.index_version == stored_index_version()
    assert message.cited_source_ids == []
    assert question not in caplog.text


@pytest.mark.django_db
def test_a_wired_turn_whose_search_fails_keeps_the_embedding_in_the_cost(monkeypatch, settings):
    settings.VOYAGE_API_KEY = 'test-only-voyage-key'
    question = 'What did Nestor build at Acme?'
    embedder = FakeEmbeddings(dimensions=settings.EMBEDDING_DIMENSIONS, model=settings.EMBEDDING_MODEL)
    monkeypatch.setattr(wiring, 'VoyageEmbeddings', lambda *args: embedder)
    answer_usage = Usage(settings.ANTHROPIC_MODEL_CHEAP, input_tokens=2000, output_tokens=100, stop_reason='end_turn')
    model = FakeLanguageModel(text='He built a CRM.', usage=answer_usage)
    monkeypatch.setattr(wiring, 'AnthropicModel', lambda *args, **kwargs: model)
    _index_one_chunk(embedder, question, settings.EMBEDDING_MODEL)

    def broken_search(vector, k):
        raise RuntimeError('the database is gone')

    runner = wiring.build_runner()
    runner._stages[5]._source._search = broken_search
    result = runner.run(question, 'en', None)

    assert result.reason is Reason.ANSWERED
    message = Message.objects.get(conversation_id=result.conversation_id)
    assert (message.knowledge_degraded, message.knowledge_degraded_kind) == (True, 'RuntimeError')
    embedding_usage = embedder.embed_query(question)[1]
    expected = cost_eur(answer_usage, settings.MODEL_PRICES) + cost_eur(embedding_usage, settings.MODEL_PRICES)
    assert message.cost_eur == expected.quantize(Decimal('0.000001'))


@pytest.mark.django_db
def test_a_wired_turn_retrieves_sections_after_the_core_and_records_them(monkeypatch, settings):
    settings.VOYAGE_API_KEY = 'test-only-voyage-key'
    settings.RETRIEVAL_K = 2
    question = 'What did Nestor build at Acme?'
    embedder = FakeEmbeddings(dimensions=settings.EMBEDDING_DIMENSIONS, model=settings.EMBEDDING_MODEL)
    monkeypatch.setattr(wiring, 'VoyageEmbeddings', lambda *args: embedder)
    answer_usage = Usage(settings.ANTHROPIC_MODEL_CHEAP, input_tokens=2000, output_tokens=100, stop_reason='end_turn')
    model = FakeLanguageModel(text='He built a CRM.', usage=answer_usage)
    monkeypatch.setattr(wiring, 'AnthropicModel', lambda *args, **kwargs: model)
    vector = embedder.vector(question)
    for chunk_id, sign in (('acme/first', 1), ('acme/second', 0.5), ('other/far', -1)):
        KnowledgeChunk.objects.create(
            id=chunk_id,
            file='a.md',
            title=f'Title {chunk_id}',
            language='en',
            url='',
            text=f'Text of {chunk_id}.',
            content_hash=chunk_id,
            embedding_model=settings.EMBEDDING_MODEL,
            embedding=[sign * value + (0.3 if i == 0 and sign == 0.5 else 0) for i, value in enumerate(vector)],
        )

    result = wiring.get_runner().run(question, 'en', None)

    system_prompt, _, _ = model.calls[0]
    core = system_prompt.index(read_log().strip())
    first = system_prompt.index('<section id="acme/first"')
    second = system_prompt.index('<section id="acme/second"')
    assert core < first < second
    assert 'other/far' not in system_prompt
    message = Message.objects.get(conversation_id=result.conversation_id)
    assert message.source_ids == [SOURCE_ID, 'acme/first', 'acme/second']
    assert message.index_version == stored_index_version()
    assert (message.knowledge_degraded, message.knowledge_degraded_kind) == (False, None)
    embedding_usage = embedder.embed_query(question)[1]
    expected = cost_eur(answer_usage, settings.MODEL_PRICES) + cost_eur(embedding_usage, settings.MODEL_PRICES)
    assert cost_eur(embedding_usage, settings.MODEL_PRICES) > 0
    assert message.cost_eur == expected.quantize(Decimal('0.000001'))
    assert (message.model_id, message.input_tokens) == (settings.ANTHROPIC_MODEL_CHEAP, 2000)


@pytest.mark.django_db
def test_a_wired_answer_through_the_api_lists_only_the_retrieved_sections_it_cites(monkeypatch, settings):
    settings.VOYAGE_API_KEY = 'test-only-voyage-key'
    question = 'What did Nestor build at Acme?'
    embedder = FakeEmbeddings(dimensions=settings.EMBEDDING_DIMENSIONS, model=settings.EMBEDDING_MODEL)
    monkeypatch.setattr(wiring, 'VoyageEmbeddings', lambda *args: embedder)
    model = FakeLanguageModel(text=f'He built a CRM.\n\n[sources: made/up, {SOURCE_ID}, acme/first, acme/second]')
    monkeypatch.setattr(wiring, 'AnthropicModel', lambda *args, **kwargs: model)
    vector = embedder.vector(question)
    for chunk_id, url in (('acme/first', '/en/cases/'), ('acme/second', '')):
        KnowledgeChunk.objects.create(
            id=chunk_id,
            file='a.md',
            title=f'Title {chunk_id}',
            language='en',
            url=url,
            text=f'Text of {chunk_id}.',
            content_hash=chunk_id,
            embedding_model=settings.EMBEDDING_MODEL,
            embedding=vector,
        )

    response = Client(raise_request_exception=False).post(
        '/api/chat/', {'message': question, 'page_language': 'en'}, content_type='application/json'
    )

    assert response.status_code == 200
    body = response.json()
    assert (body['answer'], body['reason']) == ('He built a CRM.', 'answered')
    assert body['sources'] == [
        {'id': 'acme/first', 'title': 'Title acme/first', 'url': '/en/cases/'},
        {'id': 'acme/second', 'title': 'Title acme/second', 'url': None},
    ]
    message = Message.objects.get(conversation_id=body['conversation_id'])
    assert message.answer == 'He built a CRM.'
    assert message.cited_source_ids == ['acme/first', 'acme/second']


@pytest.mark.parametrize('enabled', [True, False])
def test_the_kill_switch_takes_the_settings_flag(settings, enabled):
    settings.ASSISTANT_ENABLED = enabled
    kill_switch, *_ = wiring.build_runner()._stages
    assert kill_switch._enabled is enabled


@pytest.mark.django_db
def test_a_wired_turn_switched_off_never_calls_the_model(monkeypatch, settings):
    settings.ASSISTANT_ENABLED = False
    model = FakeLanguageModel()
    monkeypatch.setattr(wiring, 'AnthropicModel', lambda *args, **kwargs: model)
    result = wiring.get_runner().run('Who is Nestor?', 'en', None)
    assert result.reason is Reason.DISABLED
    assert model.calls == []


def test_budget_reads_the_runners_store_against_the_settings_cap(settings):
    settings.ANTHROPIC_MONTHLY_BUDGET_EUR = Decimal('3.5')
    runner = wiring.build_runner()
    _, budget, *_ = runner._stages
    assert budget._store is runner._store
    assert budget._cap_eur == Decimal('3.5')


@pytest.mark.django_db
def test_a_wired_turn_at_the_cap_never_calls_the_model(monkeypatch, settings):
    settings.ANTHROPIC_MONTHLY_BUDGET_EUR = Decimal('0')
    model = FakeLanguageModel()
    monkeypatch.setattr(wiring, 'AnthropicModel', lambda *args, **kwargs: model)
    result = wiring.get_runner().run('Who is Nestor?', 'en', None)
    assert result.reason is Reason.BUDGET_REACHED
    assert model.calls == []


def test_the_runner_is_built_once():
    assert wiring.get_runner() is wiring.get_runner()


def test_startup_fails_without_an_api_key(monkeypatch, settings):
    settings.ANTHROPIC_API_KEY = ''
    monkeypatch.delitem(sys.modules, 'config.wsgi', raising=False)
    with pytest.raises(ValueError):
        importlib.import_module('config.wsgi')
    monkeypatch.delitem(sys.modules, 'config.wsgi', raising=False)


def test_startup_wires_the_runner(monkeypatch):
    monkeypatch.delitem(sys.modules, 'config.wsgi', raising=False)
    importlib.import_module('config.wsgi')
    assert isinstance(wiring._runner, Runner)
    monkeypatch.delitem(sys.modules, 'config.wsgi', raising=False)


def test_compose_replaces_only_the_adapters_it_is_given():
    # Story 8.3: the evaluations reach the same stages, in the same order, with their own adapters (AD-22)
    store, model, source, clock = FakeConversationStore(), FakeLanguageModel(), FakeKnowledgeSource(), FakeClock()
    runner = wiring.compose(store=store, model=model, knowledge=source, clock=clock)

    _, budget, _, _, _, knowledge, generate, _ = runner._stages
    assert (runner._store, runner._clock, budget._store) == (store, clock, store)
    assert knowledge._source is source
    assert (generate._model, generate._clock) == (model, clock)
    production = wiring.build_runner()
    assert [type(stage) for stage in runner._stages] == [type(stage) for stage in production._stages]
    assert generate._system_prompt == production._stages[-2]._system_prompt


def test_a_composed_turn_records_the_guardrails_version_and_hash():
    # AD-8, AD-45: the runner compose() builds stamps every message with the current guard
    store = FakeConversationStore()
    runner = wiring.compose(
        store=store,
        model=FakeLanguageModel(),
        knowledge=FakeKnowledgeSource(),
        clock=FakeClock(),
        lookup=FakeKnowledgeLookup(),
        leads=FakeLeadStore(),
    )
    runner.run('What does Nestor build?', 'en')

    [record] = store.saved
    assert (record.turn.guard_version, record.turn.guard_hash) == wiring.current_guard()


def test_compose_builds_no_production_adapter_it_was_given_a_replacement_for(monkeypatch, settings):
    settings.ANTHROPIC_API_KEY = ''

    def refuse(*args, **kwargs):
        raise AssertionError('a production adapter was built')

    for name in ('AnthropicModel', 'DjangoConversationStore', 'build_knowledge', 'SystemClock'):
        monkeypatch.setattr(wiring, name, refuse)
    wiring.compose(
        store=FakeConversationStore(), model=FakeLanguageModel(), knowledge=FakeKnowledgeSource(), clock=FakeClock()
    )


def test_build_runner_is_compose_with_production_adapters(monkeypatch):
    calls = []
    monkeypatch.setattr(wiring, 'compose', lambda **kwargs: calls.append(kwargs) or 'runner')
    assert wiring.build_runner() == 'runner'
    assert calls == [{}]


# Story 11.1: the tools


def test_clios_tools_are_fixed_and_their_definitions_join_spec_and_description():
    names = [
        'get_case_study',
        'get_stack',
        'get_available_slots',
        'create_contact_request',
        'navigate_to',
        'forget_conversation',
    ]
    assert list(wiring.CLIO_TOOLS) == names
    definitions = wiring.tool_definitions()
    assert [definition.name for definition in definitions] == names
    assert [definition.input_schema for definition in definitions] == [
        CASE_STUDY_SPEC.input_schema,
        STACK_SPEC.input_schema,
        SLOTS_SPEC.input_schema,
        LEAD_SPEC.input_schema,
        NAVIGATE_SPEC.input_schema,
        FORGET_SPEC.input_schema,
    ]
    assert all(definition.description.strip() for definition in definitions)


def test_generate_runs_the_tools_over_the_index_with_the_settings_cap_and_prices(settings):
    settings.ANTHROPIC_MONTHLY_BUDGET_EUR = Decimal('4.5')
    *_, generate, _ = wiring.build_runner()._stages
    assert list(generate._tools) == [
        'get_case_study',
        'get_stack',
        'get_available_slots',
        'create_contact_request',
        'navigate_to',
        'forget_conversation',
    ]
    assert generate._definitions == wiring.tool_definitions()
    assert (generate._cap_eur, generate._prices) == (Decimal('4.5'), settings.MODEL_PRICES)
    assert generate._budget_seconds == 60


def test_production_judges_with_the_classifier_from_settings_and_checks_the_cap(settings, classifier_scripted):
    # Story 17.3 (AD-7, AD-45): the production runner's guardrail has the classifier, the prices and the cap
    settings.ANTHROPIC_MONTHLY_BUDGET_EUR = Decimal('4.5')
    settings.GUARDRAIL_MODEL = 'claude-haiku-5-5'
    settings.GUARDRAIL_TIMEOUT_S = 1.25
    _, _, guardrail, *_ = wiring.build_runner()._stages

    [classifier] = classifier_scripted
    assert guardrail._classifier is classifier
    assert (guardrail._cap_eur, guardrail._prices) == (Decimal('4.5'), settings.MODEL_PRICES)
    (model, instructions, _key), options = classifier.built_with
    assert (model, options) == ('claude-haiku-5-5', {'timeout': 1.25})
    assert instructions == wiring.read_text(wiring.GUARDRAIL_PROMPT_PATH).replace('\r\n', '\n')


def test_a_composition_that_scripts_the_model_builds_no_classifier(classifier_scripted):
    runner = wiring.compose(
        store=FakeConversationStore(), model=FakeLanguageModel(), knowledge=FakeKnowledgeSource(), clock=FakeClock()
    )
    assert classifier_scripted == []
    assert runner._stages[2]._classifier is None


def test_the_warm_up_waits_longer_than_a_visitor(classifier_scripted):
    wiring.build_classifier(timeout=15)
    [classifier] = classifier_scripted
    assert classifier.built_with[1] == {'timeout': 15}


def test_the_model_is_built_with_the_settings_output_cap(monkeypatch, settings):
    settings.ANTHROPIC_MAX_TOKENS = 2048
    *_, generate, _ = wiring.build_runner()._stages
    assert generate._model._max_tokens == 2048


def test_the_model_and_the_router_are_built_with_the_settings_per_model_and_routing_values(settings):
    settings.MODEL_THINKING = {'cheap-m': {'type': 'disabled', 'effort': None}}
    settings.MODEL_MAX_TOKENS = {'cheap-m': 900}
    settings.ANTHROPIC_MODEL_CHEAP, settings.ANTHROPIC_MODEL_STRONG = 'cheap-m', 'strong-m'
    settings.ROUTER_ENABLED, settings.ROUTER_MAX_STRONG_TURNS = True, 3
    # Story 21.2 (AD-54): the cap's first step, from the cap and its share
    settings.ANTHROPIC_MONTHLY_BUDGET_EUR, settings.BUDGET_DEGRADE_SHARE = Decimal('20'), Decimal('0.5')
    stages = wiring.build_runner()._stages
    model = stages[-2]._model
    assert (model._thinking, model._max_tokens_by_model) == (settings.MODEL_THINKING, settings.MODEL_MAX_TOKENS)
    router = stages[3]
    assert (router._enabled, router._cheap, router._strong, router._max_strong_turns) == (
        True,
        'cheap-m',
        'strong-m',
        3,
    )
    assert router._degrade_from == Decimal('10')


def test_the_prompt_hash_covers_the_tools_as_sent():
    *_, generate, _ = wiring.build_runner()._stages
    with_tools = load_current(
        tools=[definition.as_sent() for definition in wiring.tool_definitions()], catalog=wiring.catalog_data()
    )
    assert generate._system_prompt.hash == with_tools.hash != load_current().hash


def test_production_tools_read_the_index_through_pgvector_lookup(monkeypatch):
    built = []
    monkeypatch.setattr(wiring, 'PgvectorLookup', lambda: built.append('lookup') or PgvectorLookup())
    wiring.build_runner()
    assert built == ['lookup']


TOOL_SECTION_URL = '/en/cases/local-development-portal/'


@pytest.mark.django_db
def test_a_wired_turn_runs_a_tool_stores_its_call_and_lists_its_section_as_a_source():
    lookup = FakeKnowledgeLookup(
        cases={
            'local-development-portal': [
                ('home-cases/caso-1/en', 'Caso 1 › EN', TOOL_SECTION_URL, 'en', 'A local development portal.')
            ]
        }
    )
    usage = Usage('claude-haiku-5-5', 1000, 50, 'tool_use')
    model = FakeLanguageModel(
        script=[
            Completion('', usage, (ToolUse('toolu_1', 'get_case_study', {'slug': 'local-development-portal'}),)),
            Completion(
                'It is a local development portal.\n\n[sources: home-cases/caso-1/en]',
                Usage('claude-haiku-5-5', 1500, 40, 'end_turn'),
            ),
        ]
    )
    knowledge = FakeKnowledgeSource(Knowledge(text='The core.', source_ids=('knowledge/log.md',)))
    runner = wiring.compose(model=model, knowledge=knowledge, lookup=lookup)

    result = runner.run('What is the local development portal?', 'en', None)

    assert lookup.calls == [('case_study', 'local-development-portal', None)]
    assert (result.answer, result.reason) == ('It is a local development portal.', Reason.ANSWERED)
    assert [(source.id, source.url) for source in result.sources] == [('home-cases/caso-1/en', TOOL_SECTION_URL)]
    message = Message.objects.get(conversation_id=result.conversation_id)
    assert message.tool_calls == [
        {
            'name': 'get_case_study',
            'outcome': 'ok',
            'section_ids': ['home-cases/caso-1/en'],
            'arguments': {'slug': 'local-development-portal'},
            'lead_id': None,
        }
    ]
    assert message.cited_source_ids == ['home-cases/caso-1/en']
    assert (message.input_tokens, message.output_tokens) == (2500, 90)
    assert len(model.calls) == 2


# Story 13.1: the lead tool


def test_the_lead_tool_runs_over_the_django_store_with_the_settings_limits(settings):
    settings.LEAD_LIMIT_PER_VISITOR_DAY = 2
    settings.LEAD_LIMIT_PER_SITE_DAY = 7
    leads = wiring.build_leads()
    assert isinstance(leads, DjangoLeadStore)
    assert leads._limits == LeadLimits(per_visitor_day=2, per_site_day=7)


def test_compose_takes_the_evaluations_lead_store():
    store = FakeLeadStore()
    *_, generate, _ = wiring.compose(leads=store, store=FakeConversationStore())._stages
    tool = generate._tools['create_contact_request']
    arguments = {'name': 'Sam', 'email': 'sam@example.com', 'message': 'Hi', 'visitor_type': 'other', 'company': ''}
    tool.run(arguments, ToolContext(uuid.uuid4(), uuid.uuid4()))
    assert len(store.requests) == 1
