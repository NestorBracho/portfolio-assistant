"""The `LanguageModel` port on the Claude API (FR2, FR5, FR45, AD-12, AD-15, AD-28, ADR 7).

Synchronous calls, not streamed, capped at `max_tokens` output tokens (a setting above 300, so a tool call's arguments
fit), with thinking disabled so it cannot use up that cap. The tools go with a call only when there are any; the
turn's earlier tool steps follow the question as the assistant's text and `tool_use` blocks, then a user message of
`tool_result` blocks. A call given a `timeout` (a later call of the tool loop) runs with that timeout and no retry
(AD-12). The adapter returns the answer, a `Usage` and the tool calls, never a cost.

The system prompt goes as two text blocks with one cache breakpoint, on the fixed block (AD-49). The provider's prefix
is the tools, then the system prompt, so the tools are cached with it; a call that may not use them still sends them,
with `tool_choice` `none`, which leaves that prefix alone.
"""

import anthropic

from assistant.adapters.anthropic_cache import cached_block
from assistant.adapters.anthropic_usage import usage_of
from assistant.core.ports import Completion, Exchange, PromptBlocks, ToolDefinition, ToolStep, ToolUse

DEFAULT_MAX_TOKENS = 1024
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


def _step_messages(step: ToolStep) -> list[dict]:
    """One tool step as the API reads it: the assistant's text and calls, then the user's results."""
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


class AnthropicModel:
    def __init__(self, model: str, api_key: str = '', client=None, *, max_tokens: int = DEFAULT_MAX_TOKENS):
        if client is None and not api_key:
            raise ValueError('ANTHROPIC_API_KEY is empty: set it to call the Claude API')
        self._model = model
        self._client = client if client is not None else build_client(api_key)
        self._max_tokens = max_tokens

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
    ) -> Completion:
        client = self._client if timeout is None else self._client.with_options(timeout=timeout, max_retries=0)
        request = {
            'model': self._model,
            'max_tokens': self._max_tokens,
            'system': to_system(system_prompt),
            'messages': to_messages(history, question, steps),
            'thinking': {'type': 'disabled'},
        }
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
        usage = usage_of(response, self._model)
        return Completion(text=text, usage=usage, tool_uses=tool_uses)
