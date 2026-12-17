"""The Claude adapter of `LanguageModel` (FR2, FR5, AD-12, AD-15), against a fake client: no network."""

from decimal import Decimal
from types import SimpleNamespace

import pytest
from anthropic.types import RedactedThinkingBlock, TextBlock, ThinkingBlock, ToolUseBlock
from django.core.exceptions import ImproperlyConfigured

from assistant.adapters import anthropic_model
from assistant.adapters.anthropic_model import AnthropicModel
from assistant.core.ports import (
    Completion,
    Exchange,
    LanguageModel,
    PromptBlocks,
    ToolDefinition,
    ToolOutput,
    ToolStep,
    ToolUse,
    Usage,
)
from assistant.core.pricing import ModelPrice
from tests.test_project import _load_settings

SYSTEM_PROMPT = PromptBlocks(fixed='You are Clio.\n', variable='Today is Monday.')
SYSTEM_AS_SENT = [
    {'type': 'text', 'text': 'You are Clio.\n', 'cache_control': {'type': 'ephemeral'}},
    {'type': 'text', 'text': 'Today is Monday.'},
]
HISTORY = (Exchange('Hi', 'Hello.'), Exchange('Who is Nestor?', 'A software engineer.'))
QUESTION = 'What does he build?'
THINKING = ThinkingBlock(type='thinking', thinking='...', signature='sig-1')
THINKING_SENT = {'type': 'thinking', 'thinking': '...', 'signature': 'sig-1'}


def _response(text='He builds assistants.', stop_reason='end_turn', model='claude-haiku-5-5-20261001'):
    return SimpleNamespace(
        model=model,
        content=[THINKING, TextBlock(type='text', text=text)],
        stop_reason=stop_reason,
        usage=SimpleNamespace(input_tokens=1200, output_tokens=42),
    )


class FakeClient:
    def __init__(self, response=None, **kwargs):
        self.built_with = kwargs
        self.response = response or _response()
        self.calls = []
        self.options = []
        self.messages = SimpleNamespace(create=self._create)

    def _create(self, **kwargs):
        self.calls.append(kwargs)
        return self.response

    def with_options(self, **kwargs):
        self.options.append(kwargs)
        return self


def test_the_adapter_sends_one_capped_unstreamed_call_with_the_history_and_question():
    client = FakeClient()

    AnthropicModel('claude-haiku-5-5', client=client).complete(SYSTEM_PROMPT, HISTORY, QUESTION)

    assert client.calls == [
        {
            'model': 'claude-haiku-5-5',
            'max_tokens': 1024,
            'system': SYSTEM_AS_SENT,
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
        # The thinking block, as the provider wrote it, for the next call of the loop (AD-28)
        replay=(THINKING_SENT, {'type': 'text', 'text': 'He builds assistants.'}),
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


# Tools (AD-28)

DEFINITION = ToolDefinition(
    'get_stack',
    'Returns the stack.',
    {'type': 'object', 'properties': {'area': {'type': 'string'}}, 'required': ('area',)},
)


def _tool_response(*blocks, stop_reason='tool_use'):
    return SimpleNamespace(
        model='claude-haiku-5-5-20261001',
        content=list(blocks),
        stop_reason=stop_reason,
        usage=SimpleNamespace(input_tokens=900, output_tokens=60),
    )


def test_the_output_cap_is_the_constructor_argument():
    client = FakeClient()

    AnthropicModel('claude-haiku-5-5', client=client, max_tokens=2048).complete(SYSTEM_PROMPT, (), QUESTION)

    assert client.calls[0]['max_tokens'] == 2048


def test_without_tools_the_request_carries_no_tools_key():
    client = FakeClient()

    AnthropicModel('claude-haiku-5-5', client=client).complete(SYSTEM_PROMPT, (), QUESTION, tools=())

    assert 'tools' not in client.calls[0]
    assert client.options == []


def test_tools_are_sent_as_name_description_and_schema_with_thinking_disabled():
    client = FakeClient()

    AnthropicModel('claude-haiku-5-5', client=client).complete(SYSTEM_PROMPT, (), QUESTION, tools=(DEFINITION,))

    assert client.calls[0]['tools'] == [
        {
            'name': 'get_stack',
            'description': 'Returns the stack.',
            'input_schema': {'type': 'object', 'properties': {'area': {'type': 'string'}}, 'required': ['area']},
        }
    ]
    assert client.calls[0]['thinking'] == {'type': 'disabled'}


def test_earlier_steps_follow_the_question_as_tool_use_and_tool_result_blocks():
    client = FakeClient()
    steps = (
        ToolStep(
            text='Let me look.',
            uses=(ToolUse('toolu_1', 'get_stack', {'area': 'ai'}), ToolUse('toolu_2', 'get_case_study', {'x': 1})),
            outputs=(ToolOutput('toolu_1', '<section id="a">A</section>'), ToolOutput('toolu_2', 'Bad.', True)),
        ),
        ToolStep(
            text='', uses=(ToolUse('toolu_3', 'get_stack', {'area': 'infra'}),), outputs=(ToolOutput('toolu_3', 'I'),)
        ),
    )

    AnthropicModel('claude-haiku-5-5', client=client).complete(
        SYSTEM_PROMPT, HISTORY[:1], QUESTION, tools=(DEFINITION,), steps=steps
    )

    assert client.calls[0]['messages'] == [
        {'role': 'user', 'content': 'Hi'},
        {'role': 'assistant', 'content': 'Hello.'},
        {'role': 'user', 'content': QUESTION},
        {
            'role': 'assistant',
            'content': [
                {'type': 'text', 'text': 'Let me look.'},
                {'type': 'tool_use', 'id': 'toolu_1', 'name': 'get_stack', 'input': {'area': 'ai'}},
                {'type': 'tool_use', 'id': 'toolu_2', 'name': 'get_case_study', 'input': {'x': 1}},
            ],
        },
        {
            'role': 'user',
            'content': [
                {
                    'type': 'tool_result',
                    'tool_use_id': 'toolu_1',
                    'content': '<section id="a">A</section>',
                    'is_error': False,
                },
                {'type': 'tool_result', 'tool_use_id': 'toolu_2', 'content': 'Bad.', 'is_error': True},
            ],
        },
        # A step without text sends no empty text block, which the API refuses
        {
            'role': 'assistant',
            'content': [{'type': 'tool_use', 'id': 'toolu_3', 'name': 'get_stack', 'input': {'area': 'infra'}}],
        },
        {
            'role': 'user',
            'content': [{'type': 'tool_result', 'tool_use_id': 'toolu_3', 'content': 'I', 'is_error': False}],
        },
    ]


def test_the_tool_calls_of_a_response_are_returned_with_its_text_and_usage():
    client = FakeClient(
        _tool_response(
            TextBlock(type='text', text='Checking.'),
            ToolUseBlock(type='tool_use', id='toolu_9', name='get_stack', input={'area': 'backend'}),
        )
    )

    completion = AnthropicModel('claude-haiku-5-5', client=client).complete(
        SYSTEM_PROMPT, (), QUESTION, tools=(DEFINITION,)
    )

    assert completion == Completion(
        text='Checking.',
        usage=Usage('claude-haiku-5-5-20261001', 900, 60, 'tool_use'),
        tool_uses=(ToolUse('toolu_9', 'get_stack', {'area': 'backend'}),),
    )


def test_a_timeout_runs_the_call_with_that_timeout_and_no_retry():
    client = FakeClient()

    AnthropicModel('claude-haiku-5-5', client=client).complete(SYSTEM_PROMPT, (), QUESTION, timeout=12.5)

    assert client.options == [{'timeout': 12.5, 'max_retries': 0}]
    assert len(client.calls) == 1


def test_settings_cap_each_call_at_1024_output_tokens_by_default(monkeypatch):
    monkeypatch.delenv('ANTHROPIC_MAX_TOKENS', raising=False)
    assert _load_settings(monkeypatch, **SETTINGS).ANTHROPIC_MAX_TOKENS == 1024


@pytest.mark.parametrize('value', ['300', '0', 'many'])
def test_settings_refuse_an_output_cap_of_300_or_less(monkeypatch, value):
    with pytest.raises(ImproperlyConfigured, match='ANTHROPIC_MAX_TOKENS'):
        _load_settings(monkeypatch, ANTHROPIC_MAX_TOKENS=value, **SETTINGS)


def test_settings_accept_a_higher_output_cap(monkeypatch):
    assert _load_settings(monkeypatch, ANTHROPIC_MAX_TOKENS='2048', **SETTINGS).ANTHROPIC_MAX_TOKENS == 2048


def test_the_cache_tokens_are_read_apart_from_the_uncached_input():
    # Story 19.1 (FR114): `input_tokens` stays the uncached input only
    response = _response()
    response.usage = SimpleNamespace(
        input_tokens=30, output_tokens=42, cache_creation_input_tokens=0, cache_read_input_tokens=4000
    )

    completion = AnthropicModel('claude-haiku-5-5', client=FakeClient(response)).complete(SYSTEM_PROMPT, (), QUESTION)

    assert completion.usage == Usage('claude-haiku-5-5-20261001', 30, 42, 'end_turn', 0, 4000)


# Phase 6 (FR126, AD-28, AD-53): the model per call, thinking and the cap per model, the thinking blocks round-trip

HAIKU, SONNET = 'claude-haiku-5-5', 'claude-sonnet-5-5'
PER_MODEL = {
    'thinking': {HAIKU: {'type': 'disabled', 'effort': None}, SONNET: {'type': 'between_tools', 'effort': 'low'}},
    'max_tokens_by_model': {HAIKU: 1024, SONNET: 2048},
}


def test_the_cheap_model_s_request_is_the_same_as_before_the_router():
    client = FakeClient()

    AnthropicModel(HAIKU, client=client, **PER_MODEL).complete(SYSTEM_PROMPT, (), QUESTION, model=HAIKU)
    AnthropicModel(HAIKU, client=client).complete(SYSTEM_PROMPT, (), QUESTION)

    assert client.calls[0] == client.calls[1]
    assert client.calls[0]['thinking'] == {'type': 'disabled'}
    assert 'output_config' not in client.calls[0]


def test_the_strong_model_thinks_only_between_tools_at_low_effort_under_its_own_cap():
    # Sonnet 5.5 refuses `disabled`; `between_tools` is accepted at effort high or below and takes no other field
    # (https://platform.claude.com/docs/en/build-with-claude/thinking, checked 2026-12-17)
    client = FakeClient(_response(model=SONNET))

    completion = AnthropicModel(HAIKU, client=client, **PER_MODEL).complete(
        SYSTEM_PROMPT, HISTORY, QUESTION, tools=(DEFINITION,), model=SONNET
    )

    [call] = client.calls
    assert (call['model'], call['max_tokens']) == (SONNET, 2048)
    assert call['thinking'] == {'type': 'between_tools'}
    assert call['output_config'] == {'effort': 'low'}
    # The same prompt blocks and tools as the cheap model's, so both cache their prefix
    assert call['system'] == SYSTEM_AS_SENT
    assert call['tools'] == [DEFINITION.as_sent()]
    assert completion.usage.model_id == SONNET


def test_a_model_without_its_own_setting_is_called_with_thinking_disabled_under_the_default_cap():
    client = FakeClient()

    AnthropicModel(HAIKU, client=client, max_tokens=1500).complete(SYSTEM_PROMPT, (), QUESTION, model=SONNET)

    assert (client.calls[0]['model'], client.calls[0]['max_tokens']) == (SONNET, 1500)
    assert client.calls[0]['thinking'] == {'type': 'disabled'}


def test_a_step_with_thinking_is_sent_back_as_the_provider_wrote_it():
    tool_use = ToolUseBlock(type='tool_use', id='toolu_9', name='get_stack', input={'area': 'backend'})
    client = FakeClient(_tool_response(THINKING, TextBlock(type='text', text=' '), tool_use))
    model = AnthropicModel(HAIKU, client=client, **PER_MODEL)

    first = model.complete(SYSTEM_PROMPT, (), QUESTION, tools=(DEFINITION,), model=SONNET)
    step = ToolStep(
        text=first.text, uses=first.tool_uses, outputs=(ToolOutput('toolu_9', 'Django.'),), replay=first.replay
    )
    model.complete(SYSTEM_PROMPT, (), QUESTION, tools=(DEFINITION,), steps=(step,), model=SONNET)

    assert client.calls[1]['messages'][1:] == [
        {
            'role': 'assistant',
            # The thinking block unchanged, in its place; a blank text block left out, as the API refuses it
            'content': [
                THINKING_SENT,
                {'type': 'tool_use', 'id': 'toolu_9', 'name': 'get_stack', 'input': {'area': 'backend'}},
            ],
        },
        {
            'role': 'user',
            'content': [{'type': 'tool_result', 'tool_use_id': 'toolu_9', 'content': 'Django.', 'is_error': False}],
        },
    ]


def test_a_response_without_thinking_has_nothing_to_replay():
    client = FakeClient(_tool_response(TextBlock(type='text', text='Checking.')))

    completion = AnthropicModel(HAIKU, client=client).complete(SYSTEM_PROMPT, (), QUESTION)

    assert completion.replay == ()


def test_a_redacted_thinking_block_is_sent_back_too():
    redacted = RedactedThinkingBlock(type='redacted_thinking', data='opaque')
    client = FakeClient(_tool_response(redacted, TextBlock(type='text', text='Done.')))

    completion = AnthropicModel(HAIKU, client=client).complete(SYSTEM_PROMPT, (), QUESTION, model=SONNET)

    assert completion.replay == ({'type': 'redacted_thinking', 'data': 'opaque'}, {'type': 'text', 'text': 'Done.'})


# The settings (FR126, AD-28, AD-53)


def test_settings_default_to_haiku_off_and_sonnet_between_tools_at_low_effort(monkeypatch):
    module = _load_settings(monkeypatch, **SETTINGS)
    assert module.MODEL_THINKING == {
        HAIKU: {'type': 'disabled', 'effort': None},
        SONNET: {'type': 'between_tools', 'effort': 'low'},
    }
    assert module.MODEL_MAX_TOKENS == {HAIKU: 1024, SONNET: 2048}
    assert (module.ROUTER_ENABLED, module.ROUTER_MAX_STRONG_TURNS) == (False, 6)


def test_settings_raise_the_strong_cap_with_the_cheap_one(monkeypatch):
    module = _load_settings(monkeypatch, ANTHROPIC_MAX_TOKENS='1500', **SETTINGS)
    assert module.MODEL_MAX_TOKENS == {HAIKU: 1500, SONNET: 2524}


def test_settings_read_both_models_settings(monkeypatch):
    module = _load_settings(
        monkeypatch,
        MODEL_THINKING=f'{HAIKU}=disabled, {SONNET}=adaptive:medium',
        MODEL_MAX_TOKENS=f'{HAIKU}=900,{SONNET}=4000',
        ROUTER_ENABLED='true',
        ROUTER_MAX_STRONG_TURNS='3',
        **SETTINGS,
    )
    assert module.MODEL_THINKING[SONNET] == {'type': 'adaptive', 'effort': 'medium'}
    assert module.MODEL_MAX_TOKENS == {HAIKU: 900, SONNET: 4000}
    assert (module.ROUTER_ENABLED, module.ROUTER_MAX_STRONG_TURNS) == (True, 3)


@pytest.mark.parametrize(
    ('name', 'value', 'match'),
    [
        ('MODEL_THINKING', f'{HAIKU}=disabled', 'must give a value for'),
        ('MODEL_THINKING', f'{SONNET}=between_tools:low', 'must give a value for'),
        ('MODEL_MAX_TOKENS', f'{SONNET}=2048', 'must give a value for'),
        ('MODEL_THINKING', f'{HAIKU}=disabled,{SONNET}=enabled', 'must be one of'),
        ('MODEL_THINKING', f'{HAIKU}=disabled,{SONNET}=disabled', 'refuses disabled'),
        ('MODEL_THINKING', f'{HAIKU}=disabled,{SONNET}=between_tools:xhigh', 'high or below'),
        ('MODEL_THINKING', f'{HAIKU}=disabled:max,{SONNET}=between_tools', 'high or below'),
        ('MODEL_THINKING', f'{HAIKU}=disabled,{SONNET}=adaptive:extreme', 'effort must be one of'),
        ('MODEL_THINKING', f'{HAIKU}=disabled,{HAIKU}=adaptive,{SONNET}=adaptive', 'twice'),
        ('MODEL_THINKING', f'{HAIKU}disabled,{SONNET}=adaptive', 'model=value'),
        ('MODEL_MAX_TOKENS', f'{HAIKU}=300,{SONNET}=2048', 'above 300'),
        ('MODEL_MAX_TOKENS', f'{HAIKU}=1024,{SONNET}=many', 'above 300'),
        ('ROUTER_MAX_STRONG_TURNS', '0', 'ROUTER_MAX_STRONG_TURNS'),
    ],
)
def test_settings_refuse_a_missing_model_or_a_bad_value(monkeypatch, name, value, match):
    with pytest.raises(ImproperlyConfigured, match=match):
        _load_settings(monkeypatch, **{name: value}, **SETTINGS)
