"""The `LanguageModel` port on the Claude API (FR2, FR5, AD-12, AD-15, ADR 7).

One synchronous call per turn, not streamed, capped at 300 output tokens, with thinking disabled so it cannot use up
that cap. The adapter returns the answer and a `Usage`, never a cost.
"""

import anthropic

from assistant.core.ports import Completion, Exchange, Usage

MAX_TOKENS = 300
TIMEOUT_SECONDS = 30
MAX_RETRIES = 1


def build_client(api_key: str) -> anthropic.Anthropic:
    """The client with the timeouts of AD-12: 30 s per attempt and a single retry."""
    return anthropic.Anthropic(api_key=api_key, timeout=TIMEOUT_SECONDS, max_retries=MAX_RETRIES)


def to_messages(history: tuple[Exchange, ...], question: str) -> list[dict]:
    """The history as alternating user and assistant messages, ending with the question."""
    messages = []
    for exchange in history:
        messages.append({'role': 'user', 'content': exchange.question})
        messages.append({'role': 'assistant', 'content': exchange.answer})
    messages.append({'role': 'user', 'content': question})
    return messages


class AnthropicModel:
    def __init__(self, model: str, api_key: str = '', client=None):
        if client is None and not api_key:
            raise ValueError('ANTHROPIC_API_KEY is empty: set it to call the Claude API')
        self._model = model
        self._client = client if client is not None else build_client(api_key)

    def complete(self, system_prompt: str, history: tuple[Exchange, ...], question: str) -> Completion:
        response = self._client.messages.create(
            model=self._model,
            max_tokens=MAX_TOKENS,
            system=system_prompt,
            messages=to_messages(history, question),
            thinking={'type': 'disabled'},
        )
        text = ''.join(block.text for block in response.content if block.type == 'text')
        usage = Usage(
            model_id=response.model,
            input_tokens=response.usage.input_tokens,
            output_tokens=response.usage.output_tokens,
            stop_reason=response.stop_reason or '',
        )
        return Completion(text=text, usage=usage)
