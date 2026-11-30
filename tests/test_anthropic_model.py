"""The Claude adapter of `LanguageModel` (FR2, FR5, AD-12, AD-15), against a fake client: no network."""

from decimal import Decimal
from types import SimpleNamespace

import pytest

from assistant.adapters import anthropic_model
from assistant.adapters.anthropic_model import AnthropicModel
from assistant.core.ports import Completion, Exchange, LanguageModel, Usage
from assistant.core.pricing import ModelPrice
from tests.test_project import _load_settings

SYSTEM_PROMPT = 'You are Clio.'
HISTORY = (Exchange('Hi', 'Hello.'), Exchange('Who is Nestor?', 'A software engineer.'))
QUESTION = 'What does he build?'


def _response(text='He builds assistants.', stop_reason='end_turn', model='claude-haiku-5-5-20261001'):
    return SimpleNamespace(
        model=model,
        content=[SimpleNamespace(type='thinking', thinking='...'), SimpleNamespace(type='text', text=text)],
        stop_reason=stop_reason,
        usage=SimpleNamespace(input_tokens=1200, output_tokens=42),
    )


class FakeClient:
    def __init__(self, response=None, **kwargs):
        self.built_with = kwargs
        self.response = response or _response()
        self.calls = []
        self.messages = SimpleNamespace(create=self._create)

    def _create(self, **kwargs):
        self.calls.append(kwargs)
        return self.response


def test_the_adapter_sends_one_capped_unstreamed_call_with_the_history_and_question():
    client = FakeClient()

    AnthropicModel('claude-haiku-5-5', client=client).complete(SYSTEM_PROMPT, HISTORY, QUESTION)

    assert client.calls == [
        {
            'model': 'claude-haiku-5-5',
            'max_tokens': 300,
            'system': SYSTEM_PROMPT,
            'messages': [
                {'role': 'user', 'content': 'Hi'},
                {'role': 'assistant', 'content': 'Hello.'},
                {'role': 'user', 'content': 'Who is Nestor?'},
                {'role': 'assistant', 'content': 'A software engineer.'},
                {'role': 'user', 'content': QUESTION},
            ],
            'thinking': {'type': 'disabled'},
        }
    ]
    assert 'stream' not in client.calls[0]


def test_without_history_the_only_message_is_the_question():
    client = FakeClient()

    AnthropicModel('claude-haiku-5-5', client=client).complete(SYSTEM_PROMPT, (), QUESTION)

    assert client.calls[0]['messages'] == [{'role': 'user', 'content': QUESTION}]


def test_the_adapter_returns_the_text_and_a_usage_named_after_the_responding_model():
    completion = AnthropicModel('claude-haiku-5-5', client=FakeClient()).complete(SYSTEM_PROMPT, HISTORY, QUESTION)

    assert completion == Completion(
        text='He builds assistants.',
        usage=Usage(model_id='claude-haiku-5-5-20261001', input_tokens=1200, output_tokens=42, stop_reason='end_turn'),
    )


def test_a_cut_off_answer_reports_max_tokens():
    client = FakeClient(_response(text='He builds', stop_reason='max_tokens'))

    completion = AnthropicModel('claude-haiku-5-5', client=client).complete(SYSTEM_PROMPT, (), QUESTION)

    assert completion.usage.stop_reason == 'max_tokens'
    assert completion.text == 'He builds'


def test_the_client_is_built_with_a_30_second_timeout_and_one_retry(monkeypatch):
    monkeypatch.setattr(anthropic_model.anthropic, 'Anthropic', FakeClient)

    model = AnthropicModel('claude-haiku-5-5', api_key='test-only')

    assert model._client.built_with == {'api_key': 'test-only', 'timeout': 30, 'max_retries': 1}


def test_an_empty_api_key_is_refused_when_the_adapter_builds_its_client(monkeypatch):
    monkeypatch.setattr(anthropic_model.anthropic, 'Anthropic', FakeClient)

    with pytest.raises(ValueError, match='ANTHROPIC_API_KEY'):
        AnthropicModel('claude-haiku-5-5', api_key='')


def test_the_adapter_implements_the_port():
    assert isinstance(AnthropicModel('claude-haiku-5-5', client=FakeClient()), LanguageModel)


def test_a_model_error_propagates():
    class Boom(Exception):
        pass

    client = FakeClient()

    def fail(**kwargs):
        raise Boom

    client.messages = SimpleNamespace(create=fail)
    with pytest.raises(Boom):
        AnthropicModel('claude-haiku-5-5', client=client).complete(SYSTEM_PROMPT, (), QUESTION)


SETTINGS = {'DJANGO_SECRET_KEY': 'test-only', 'DATABASE_URL': 'postgres://assistant@localhost:5432/assistant'}


def test_settings_price_whichever_cheap_model_is_configured(monkeypatch):
    module = _load_settings(
        monkeypatch,
        ANTHROPIC_MODEL_CHEAP='claude-other-1',
        ANTHROPIC_PRICE_CHEAP_INPUT_USD_PER_MTOK='0.3',
        ANTHROPIC_PRICE_CHEAP_OUTPUT_USD_PER_MTOK='1.5',
        **SETTINGS,
    )
    assert module.MODEL_PRICES.price_for('claude-other-1') == ModelPrice(Decimal('0.3'), Decimal('1.5'))


def test_settings_default_to_haiku(monkeypatch):
    monkeypatch.delenv('ANTHROPIC_MODEL_CHEAP', raising=False)
    module = _load_settings(monkeypatch, **SETTINGS)
    assert module.ANTHROPIC_MODEL_CHEAP == 'claude-haiku-5-5'
