"""The `LanguageModel` port on the Claude API (FR2, FR5, FR45, AD-12, AD-15, AD-28, ADR 7).

Synchronous calls, not streamed, capped at `max_tokens` output tokens (a setting above 300, so a tool call's arguments
fit), with thinking disabled so it cannot use up that cap. The tools go with a call only when there are any; the
turn's earlier tool steps follow the question as the assistant's text and `tool_use` blocks, then a user message of
`tool_result` blocks. A call given a `timeout` (a later call of the tool loop) runs with that timeout and no retry
(AD-12). The adapter returns the answer, a `Usage` and the tool calls, never a cost.

The system prompt goes as two text blocks with one cache breakpoint, on the fixed block (AD-49). The provider's prefix
is the tools, then the system prompt, so the tools are cached with it; a call that may not use them still sends them,
with `tool_choice` `none`, which leaves that prefix alone.

From phase 6 a call names its model (AD-53), and thinking, effort and the output cap are set per model (AD-28,
`MODEL_THINKING` and `MODEL_MAX_TOKENS`): Haiku 5.5 keeps thinking `disabled`, no effort and today's cap, so its
request is the same as before the router; Sonnet 5.5 refuses `disabled` and gets `{"type": "between_tools"}` at effort
`low` under a raised cap, as the provider documents it
(https://platform.claude.com/docs/en/build-with-claude/thinking, checked 2026-12-17). Thinking counts toward the cap.
A call's own content is returned as `replay`, its thinking blocks as the provider sent them, so the next call of the
loop sends them back unchanged with the tool results.
"""

import copy
from collections.abc import Mapping

import anthropic

from assistant.adapters.anthropic_cache import cached_block
from assistant.adapters.anthropic_usage import usage_of
from assistant.core.ports import Completion, Exchange, PromptBlocks, ToolDefinition, ToolStep, ToolUse

DEFAULT_MAX_TOKENS = 1024
# Thinking off: the cheap model's setting, and today's request for any model without one of its own
DISABLED = 'disabled'
# The response blocks sent back unchanged: the provider checks they are the ones it produced
THINKING_BLOCKS = ('thinking', 'redacted_thinking')
TIMEOUT_SECONDS = 30
MAX_RETRIES = 1


def build_client(api_key: str) -> anthropic.Anthropic:
    """The client with the timeouts of AD-12: 30 s per attempt and a single retry."""
    return anthropic.Anthropic(api_key=api_key, timeout=TIMEOUT_SECONDS, max_retries=MAX_RETRIES)


def to_system(prompt: PromptBlocks) -> list[dict]:
    """The system prompt as the API reads it: the fixed block, marked for the cache, then the variable one. The API
    refuses an empty text block, so an empty one is left out."""
    blocks = [cached_block(prompt.fixed)] if prompt.fixed else []
    if prompt.variable:
        blocks.append({'type': 'text', 'text': prompt.variable})
    return blocks


def _replay(response) -> tuple[dict, ...]:
    """The response's content as the next call sends it back, in order and as the provider wrote it, every block but a
    blank text one (which the API refuses). Empty when it has no thinking block: the step is then rebuilt from its text
    and calls, as before phase 6, so a model with thinking off sends the same request as it always did."""
    if not any(block.type in THINKING_BLOCKS for block in response.content):
        return ()
    return tuple(
        block.model_dump(mode='json', exclude_none=True)
        for block in response.content
        if block.type != 'text' or block.text.strip()
    )


def _step_messages(step: ToolStep) -> list[dict]:
    """One tool step as the API reads it: the assistant's content, then the user's results. The content is the call's
    own `replay` when it has one, thinking blocks included, else its text and calls."""
    if step.replay:
        content = copy.deepcopy(list(step.replay))
    else:
        content = [{'type': 'text', 'text': step.text}] if step.text.strip() else []
        content.extend({'type': 'tool_use', 'id': use.id, 'name': use.name, 'input': use.input} for use in step.uses)
    results = [
        {
            'type': 'tool_result',
            'tool_use_id': output.tool_use_id,
            'content': output.content,
            'is_error': output.is_error,
        }
        for output in step.outputs
    ]
    return [{'role': 'assistant', 'content': content}, {'role': 'user', 'content': results}]


def to_messages(history: tuple[Exchange, ...], question: str, steps: tuple[ToolStep, ...] = ()) -> list[dict]:
    """The history as alternating user and assistant messages, then the question, then the turn's tool steps."""
    messages = []
    for exchange in history:
        messages.append({'role': 'user', 'content': exchange.question})
        messages.append({'role': 'assistant', 'content': exchange.answer})
    messages.append({'role': 'user', 'content': question})
    for step in steps:
        messages.extend(_step_messages(step))
    return messages


def thinking_request(setting: Mapping | None) -> tuple[dict, dict | None]:
    """The request's `thinking` and `output_config` for a model's setting (`type`, and `effort` or None): thinking
    `disabled` and no effort when the model has none."""
    if setting is None:
        return {'type': DISABLED}, None
    effort = setting.get('effort')
    return {'type': setting['type']}, None if effort is None else {'effort': effort}


class AnthropicModel:
    """Calls `model` unless a call names another. `thinking` and `max_tokens` map a model id to its setting; a model
    without one is called as the default model always was, thinking disabled under `default_max_tokens`."""

    def __init__(
        self,
        model: str,
        api_key: str = '',
        client=None,
        *,
        max_tokens: int = DEFAULT_MAX_TOKENS,
        thinking: Mapping[str, Mapping] | None = None,
        max_tokens_by_model: Mapping[str, int] | None = None,
    ):
        if client is None and not api_key:
            raise ValueError('ANTHROPIC_API_KEY is empty: set it to call the Claude API')
        self._model = model
        self._client = client if client is not None else build_client(api_key)
        self._max_tokens = max_tokens
        self._thinking = dict(thinking or {})
        self._max_tokens_by_model = dict(max_tokens_by_model or {})

    def complete(
        self,
        system_prompt: PromptBlocks,
        history: tuple[Exchange, ...],
        question: str,
        *,
        tools: tuple[ToolDefinition, ...] = (),
        steps: tuple[ToolStep, ...] = (),
        timeout: float | None = None,
        may_use_tools: bool = True,
        model: str | None = None,
    ) -> Completion:
        client = self._client if timeout is None else self._client.with_options(timeout=timeout, max_retries=0)
        model = self._model if model is None else model
        thinking, output_config = thinking_request(self._thinking.get(model))
        request = {
            'model': model,
            'max_tokens': self._max_tokens_by_model.get(model, self._max_tokens),
            'system': to_system(system_prompt),
            'messages': to_messages(history, question, steps),
            'thinking': thinking,
        }
        if output_config is not None:
            request['output_config'] = output_config
        if tools:
            request['tools'] = [definition.as_sent() for definition in tools]
            if not may_use_tools:
                request['tool_choice'] = {'type': 'none'}
        response = client.messages.create(**request)
        text = ''.join(block.text for block in response.content if block.type == 'text')
        tool_uses = tuple(
            ToolUse(id=block.id, name=block.name, input=block.input)
            for block in response.content
            if block.type == 'tool_use'
        )
        usage = usage_of(response, model)
        return Completion(text=text, usage=usage, tool_uses=tool_uses, replay=_replay(response))
