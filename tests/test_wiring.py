"""Story 1.7: the ports bound to their adapters, and the pipeline composition `knowledge` then `generate`."""

import importlib
import sys

import pytest

from assistant.adapters.anthropic_model import AnthropicModel
from assistant.adapters.django_store import DjangoConversationStore
from assistant.adapters.file_knowledge import SOURCE_ID, FileKnowledge
from assistant.adapters.system_clock import SystemClock
from assistant.core.runner import Runner
from assistant.core.stages.generate import Generate
from assistant.core.stages.knowledge import LookUpKnowledge
from assistant.persistence.models import Message
from assistant.prompts.versions import load_current, read_log
from config import wiring
from tests.fakes import FakeLanguageModel


@pytest.fixture(autouse=True)
def fresh_runner(monkeypatch, settings):
    settings.ANTHROPIC_API_KEY = 'test-only-key'
    monkeypatch.setattr(wiring, '_runner', None)


def test_the_ports_are_bound_to_their_adapters():
    runner = wiring.build_runner()
    assert isinstance(runner, Runner)
    assert isinstance(runner._store, DjangoConversationStore)
    assert isinstance(runner._clock, SystemClock)


def test_the_store_prices_messages_with_the_settings_prices(settings):
    assert wiring.build_runner()._store._prices is settings.MODEL_PRICES


def test_knowledge_runs_before_generate():
    knowledge, generate = wiring.build_runner()._stages
    assert isinstance(knowledge, LookUpKnowledge)
    assert isinstance(knowledge._source, FileKnowledge)
    assert isinstance(generate, Generate)


def test_generate_uses_the_cheap_model_the_system_clock_and_the_current_prompt(settings):
    _, generate = wiring.build_runner()._stages
    assert isinstance(generate._model, AnthropicModel)
    assert isinstance(generate._clock, SystemClock)
    prompt = load_current()
    assert (generate._system_prompt.version, generate._system_prompt.hash) == (prompt.version, prompt.hash)
    assert generate._system_prompt.template == prompt.template


@pytest.mark.django_db
def test_a_wired_turn_gives_the_model_the_log_and_records_its_source(monkeypatch):
    # Only the network is faked: `generate` renders an empty log if `knowledge` has not run before it
    model = FakeLanguageModel(text='Nestor works on Clio.')
    monkeypatch.setattr(wiring, 'AnthropicModel', lambda *args: model)
    result = wiring.get_runner().run('Who is Nestor?', 'en', None)
    system_prompt, _, question = model.calls[0]
    assert question == 'Who is Nestor?'
    assert read_log().strip() in system_prompt
    message = Message.objects.get(conversation_id=result.conversation_id)
    assert message.source_ids == [SOURCE_ID]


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
