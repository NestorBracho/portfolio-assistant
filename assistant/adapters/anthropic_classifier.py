"""The `InputClassifier` port on the Claude API (FR93, FR95, FR96, NFR32; AD-2, AD-12, AD-45; story 17.3).

One synchronous call per turn to `GUARDRAIL_MODEL`, on a client of its own: `timeout=GUARDRAIL_TIMEOUT_S` (1.5 s by
default) and no retry, outside the 60 s budget of `generate` (AD-12). Thinking is off and `max_tokens` is one the
schema's longest answer always fits in. The system prompt is `prompts/guardrail.md`, read by the wiring; the user
message is the visitor's fields, each escaped inside a label the prompt calls data, so no text can close a label. The
whole system prompt is fixed, so it goes as one block marked for the provider's cache (AD-49).

The output is structured (`output_config.format`, a JSON schema), as the judge's (AD-23): `verdict` (`pass`,
`injection`, `off_topic`), `language` (`es`, `en`, `unknown`), `drop` (page field names) and, from phase 6,
`complexity` (`simple`, `complex`; FR124), compared case-insensitively, since the API does not guarantee the enum's
casing. A `refusal` stop reason reads as `injection`, dropping every page field sent.
The adapter never raises for its own call: a timeout, an API or any other error, a `max_tokens` cut, another stop
reason or output that fails the schema comes back as a `Classification` whose `failure` names the kind, with the usage
when a response came, and the stage lets the turn pass (NFR32). It returns a `Usage`, never a cost (AD-15).
"""

import json
from collections.abc import Mapping

import anthropic

from assistant.adapters.anthropic_cache import cached_block
from assistant.adapters.anthropic_usage import usage_of
from assistant.core.markup import escape
from assistant.core.ports import Classification
from assistant.core.turn import COMPLEXITIES, GUARD_PASS, PAGE_FIELDS, Reason

# The longest answer the schema allows, every page field dropped, is under 130 characters, so under 130 tokens; a cut
# here is a failure, never a verdict. A cap, not a spend: only the tokens written are billed
MAX_TOKENS = 150
TIMEOUT_SECONDS = 1.5
QUESTION_LABEL = 'question'
# The page fields the classifier may drop, by the name a message records: the page title and, from story 16.7, the
# section and the fragment (AD-44); the schema's enum follows
DROPPABLE = PAGE_FIELDS
VERDICTS = (GUARD_PASS, str(Reason.INJECTION), str(Reason.OFF_TOPIC))
LANGUAGES = ('es', 'en')
UNKNOWN_LANGUAGE = 'unknown'
SCHEMA = {
    'type': 'object',
    'properties': {
        'verdict': {'type': 'string', 'enum': list(VERDICTS)},
        'language': {'type': 'string', 'enum': [*LANGUAGES, UNKNOWN_LANGUAGE]},
        'drop': {'type': 'array', 'items': {'type': 'string', 'enum': list(DROPPABLE)}},
        # Last, so the verdict is written before the label and never conditioned on it (FR124)
        'complexity': {'type': 'string', 'enum': list(COMPLEXITIES)},
    },
    'required': ['verdict', 'language', 'drop', 'complexity'],
    'additionalProperties': False,
}

# The kinds a failure is logged by (NFR32)
TIMEOUT = 'timeout'
ERROR = 'error'
MAX_TOKENS_CUT = 'max_tokens'
BAD_SCHEMA = 'schema'
FAILURES = (TIMEOUT, ERROR, MAX_TOKENS_CUT, BAD_SCHEMA)


class _BadSchema(Exception):
    """Output that is not the schema's object."""


def build_client(api_key: str, timeout: float = TIMEOUT_SECONDS) -> anthropic.Anthropic:
    """The classifier's own client (AD-12, AD-45): its own timeout and no retry. The SDK applies the timeout to each
    phase of the request (connecting, writing, reading), not to the call as a whole."""
    return anthropic.Anthropic(api_key=api_key, timeout=timeout, max_retries=0)


def render_fields(question: str, page_fields: Mapping[str, str]) -> str:
    """The user message: the question, then each page field, escaped inside its label."""
    parts = [f'<{QUESTION_LABEL}>\n{escape(question)}\n</{QUESTION_LABEL}>']
    parts.extend(f'<{name}>\n{escape(value)}\n</{name}>' for name, value in page_fields.items())
    return '\n\n'.join(parts)


def _folded(value) -> str:
    if not isinstance(value, str):
        raise _BadSchema
    return value.strip().casefold()


def parse(text: str, page_fields: Mapping[str, str]) -> tuple[str, str | None, tuple[str, ...], str]:
    """The verdict, the language (None for `unknown`), the fields to drop, among those sent, and the complexity, from
    the output's text, compared case-insensitively. Raises `_BadSchema` when it is not the schema's object."""
    try:
        data = json.loads(text)
    except ValueError:
        raise _BadSchema from None
    if not (isinstance(data, dict) and set(data) == set(SCHEMA['required'])):
        raise _BadSchema
    verdict, language = _folded(data['verdict']), _folded(data['language'])
    if verdict not in VERDICTS or language not in (*LANGUAGES, UNKNOWN_LANGUAGE):
        raise _BadSchema
    complexity = _folded(data['complexity'])
    if complexity not in COMPLEXITIES:
        raise _BadSchema
    if not isinstance(data['drop'], list):
        raise _BadSchema
    names = {_folded(name) for name in data['drop']}
    # A name outside the fields sent drops nothing: there is nothing to drop
    drop = tuple(name for name in page_fields if name in names)
    return verdict, None if language == UNKNOWN_LANGUAGE else language, drop, complexity


class AnthropicClassifier:
    """The classifier on the Claude API. `instructions` is the text of `prompts/guardrail.md`; `client` an
    `anthropic.Anthropic` (or a fake with `messages.create`)."""

    def __init__(
        self,
        model: str,
        instructions: str,
        api_key: str = '',
        client=None,
        *,
        timeout: float = TIMEOUT_SECONDS,
    ):
        if client is None and not api_key:
            raise ValueError('ANTHROPIC_API_KEY is empty: set it to call the input classifier')
        self.model = model
        self._instructions = instructions
        self._client = client if client is not None else build_client(api_key, timeout)

    def classify(self, question: str, page_fields: Mapping[str, str]) -> Classification:
        page_fields = {name: value for name, value in page_fields.items() if name in DROPPABLE and value}
        try:
            response = self._client.messages.create(
                model=self.model,
                max_tokens=MAX_TOKENS,
                system=[cached_block(self._instructions)],
                messages=[{'role': 'user', 'content': render_fields(question, page_fields)}],
                thinking={'type': 'disabled'},
                output_config={'format': {'type': 'json_schema', 'schema': SCHEMA}},
            )
        except anthropic.APITimeoutError:
            return Classification(verdict=None, failure=TIMEOUT)
        except Exception:  # Never raises: an API error or anything else lets the turn pass (NFR32)
            return Classification(verdict=None, failure=ERROR)
        try:
            stop_reason = response.stop_reason or ''
            usage = usage_of(response, self.model)
        except Exception:  # A response without its usage cannot be priced or read: an error, never a verdict
            return Classification(verdict=None, failure=ERROR)
        if stop_reason == 'refusal':
            # The model would not judge the fields at all: none of them goes on, so a trigger turn, whose verdict is
            # ignored, still loses a page field that made it refuse
            return Classification(verdict=str(Reason.INJECTION), drop=tuple(page_fields), usage=usage)
        if stop_reason == 'max_tokens':
            return Classification(verdict=None, usage=usage, failure=MAX_TOKENS_CUT)
        if stop_reason != 'end_turn':
            return Classification(verdict=None, usage=usage, failure=ERROR)
        try:
            text = ''.join(
                block.text or '' for block in response.content or () if getattr(block, 'type', None) == 'text'
            )
            verdict, language, drop, complexity = parse(text, page_fields)
        except (_BadSchema, AttributeError, TypeError):
            return Classification(verdict=None, usage=usage, failure=BAD_SCHEMA)
        return Classification(verdict=verdict, language=language, drop=drop, usage=usage, complexity=complexity)
