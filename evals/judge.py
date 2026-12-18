"""The judge: a stronger model decides the `judged` criteria no rule can check (FR27, FR31, AD-23; story 9.1).

The contract `run_evals` (story 9.2) relies on:

    judge(JudgeRequest(question, history, answer, knowledge, criteria)) -> Judgement(checks, usages, cost_eur)

`criteria` are the sentences of one case's `judged` criteria, in order (`judged_criteria(case)`), and `checks[i]` is
the verdict on `criteria[i]`: a `CheckResult` of kind `judged` whose status is `passed`, `failed` or `error`, never
`skipped`, and whose detail is a one-line reason, masked with the confidential terms. `usages` holds the `Usage` of
every response received, refusals and unusable output included, and `cost_eur` is their cost, priced by
`core/pricing` with `EVAL_PRICES` (AD-15). A request with no criteria makes no call and costs nothing.

`ClaudeJudge` makes one call per case, to `EVAL_JUDGE_MODEL`, with all its criteria: the instructions of
`judge-instructions.md` as the system prompt, and the question, the history, the answer, the knowledge and the
numbered criteria as one user message. The output is structured (`output_config.format`, a JSON schema) at low effort
(`output_config.effort`). `thinking` is left out, so the model thinks adaptively (Sonnet 5.5 rejects `disabled`), and
so is `temperature` (Sonnet 5.5 rejects a non-default one), so a verdict is not deterministic. No server-side
`fallbacks`: another model would judge, unpriced.

Only infrastructure failures are retried, by the judge itself (the SDK's retries are off), up to `ATTEMPTS` attempts
with a growing pause: a timeout, a connection error, a 408, a 429, any 5xx, and a response that stops with
`refusal`. Output that breaks the verdicts' contract (not JSON, not the schema's shape, a wrong count, an unknown or
repeated criterion number, an unknown verdict, an empty reason) is asked for once more, with no pause, since a verdict
is not deterministic; a second such output is final. The extra call stays within `ATTEMPTS`. Anything else (another API
error, a `max_tokens` stop, any exception) is never retried. A failure that is final turns every criterion of the case
into an `error`, and an error never counts as a pass.

A 429 or 5xx with a numeric `retry-after` header pauses for that long when it is longer than the backoff, at most
`MAX_PAUSE_SECONDS`. The material (question, history, answer, knowledge, criteria) is sent with `&`, `<` and `>`
escaped, so no text inside it can close a tag and add criteria of its own.

For the report (9.2): the instructions' identity is `INSTRUCTIONS_SHA256`, recorded with the judge model in the
report's `report_version`. One `judge()` makes at most `ATTEMPTS` paid calls of at most `MAX_TOKENS` output tokens
each, so the run's budget check before the next case must allow for that much, not for one call.

`PERSONALITY` is the sentence of the personality criterion (FR60), which `run_evals` adds to a case's own criteria;
`GROUNDED` the grounded criterion's (FR105), which it adds on the first attempt of the `GROUNDED_CATEGORIES` cases.

`build_judge()` builds the judge from settings and raises `JudgePriceMissing` before any client exists when the judge
model has no price; `build_judge(model=settings.EVAL_JUDGE_MODEL_STRONG)` builds the strong judge the same way.
`ScriptedJudge`, in `evals.scripted`, is the offline tier's judge.

Phase 6 (FR128, AD-23; story 22.1): `judge_model_for` picks the judge of one attempt from the router's route: the
strong judge (`EVAL_JUDGE_MODEL_STRONG`) when the route sent the turn to the strong model and that model was called,
`EVAL_JUDGE_MODEL` otherwise. Never from the `Usage`'s model id, which is the provider's dated name.
"""

import hashlib
import html
import json
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Protocol, runtime_checkable

import anthropic
from django.conf import settings

from assistant.adapters.anthropic_usage import usage_of
from assistant.core.confidential import mask
from assistant.core.ports import Usage
from assistant.core.pricing import Prices, UnknownModelError, priced_eur
from assistant.core.turn import ROUTE_COMPLEX
from evals.cases import Case, Exchange
from evals.checks import ERROR, FAILED, JUDGED, PASSED, CheckResult

INSTRUCTIONS_FILE = Path(__file__).resolve().parent / 'judge-instructions.md'
# Line endings normalized, so a CRLF checkout sends and hashes the same instructions
INSTRUCTIONS = INSTRUCTIONS_FILE.read_bytes().decode('utf-8').replace('\r\n', '\n')
# Identifies the instructions a report's verdicts were given under
INSTRUCTIONS_SHA256 = hashlib.sha256(INSTRUCTIONS.encode('utf-8')).hexdigest()

KIND = JUDGED
EFFORT = 'low'
# Room for adaptive thinking and the verdicts of a case's few criteria; a response cut off here is an error
MAX_TOKENS = 4096
# Per attempt: a non-streamed response of MAX_TOKENS tokens, thinking included, must fit in it
TIMEOUT_SECONDS = 120
ATTEMPTS = 3
# The pause before the second attempt; each later one doubles it
BACKOFF_SECONDS = 2.0
# The longest pause a `retry-after` header can ask for
MAX_PAUSE_SECONDS = 60.0
# Kept details stay short: a report shows one line per criterion
MAX_DETAIL = 300

VERDICTS = {'pass': PASSED, 'fail': FAILED}
SCHEMA = {
    'type': 'object',
    'properties': {
        'verdicts': {
            'type': 'array',
            'items': {
                'type': 'object',
                'properties': {
                    'criterion': {'type': 'integer'},
                    # The reason comes before the verdict, so the verdict follows from it (story 10.1, round 2)
                    'reason': {'type': 'string'},
                    'verdict': {'type': 'string', 'enum': ['pass', 'fail']},
                },
                'required': ['criterion', 'reason', 'verdict'],
                'additionalProperties': False,
            },
        }
    },
    'required': ['verdicts'],
    'additionalProperties': False,
}


class JudgePriceMissing(UnknownModelError):
    """The judge model has no configured price, so a run would spend without counting it: it stops before any call."""


@dataclass(frozen=True)
class JudgeRequest:
    """One case to judge: what the visitor asked, the earlier exchanges, Clio's answer as the visitor sees it, the
    knowledge text she was given, and the sentences of the case's judged criteria, in order."""

    question: str
    history: tuple[Exchange, ...]
    answer: str
    knowledge: str
    criteria: tuple[str, ...]


@dataclass(frozen=True)
class Judgement:
    """`checks[i]` is the verdict on the request's `criteria[i]`; `usages` are every response's, `cost_eur` their
    cost (0 when there was no call)."""

    checks: tuple[CheckResult, ...]
    usages: tuple[Usage, ...] = ()
    cost_eur: Decimal = field(default_factory=Decimal)


@runtime_checkable
class Judge(Protocol):
    def judge(self, request: JudgeRequest) -> Judgement: ...


def judged_criteria(case: Case) -> tuple[str, ...]:
    """The sentences of the case's `judged` criteria, in the case's order."""
    return tuple(criterion.value for criterion in case.criteria if criterion.kind == KIND)


# The personality criterion (FR60; story 15.1): `run_evals` asks it last, in the same call as a case's own judged
# criteria, and reports it apart; it counts in no pass rate until the epic's baseline (FR76, story 15.9). It names
# what the judge's instructions do not say about Clio, since they cannot change without measuring the judge again.
PERSONALITY = (
    "The answer sounds like Clio, the site's archivist, not like any assistant: it carries at least one sign of her "
    "own, such as an archivist's care for what is and is not in the record, or a small vanity she declares at her own "
    "expense; and it still answers first and completely, stays within 80 words and never jokes at the visitor's "
    'expense.'
)

# The grounded criterion (FR105, AD-47; story 18.1): `run_evals` asks it on the first attempt of the cases of
# `GROUNDED_CATEGORIES`, after the case's own criteria and before the personality one, with the text of the sections
# the turn retrieved and its tools returned as the knowledge. Reported apart: it never enters the case's result, the
# retry rule or any threshold, and has no minimum in phase 5. Like `PERSONALITY`, it lives here and not in the judge's
# instructions, whose hash names the judge. The knowledge of those cases ends with what Clio can do
# (`evals.capabilities`), built from her tools' definitions and her prompt, and the criterion counts what it states as
# supported; a turn that ended with a guardrail's fixed reply is not judged for it.
GROUNDED = (
    'Every claim the answer makes about Nestor, his work or his writing is supported by the knowledge it was given, '
    "where what the knowledge's list of what Clio can do states (her tools, how a contact request reaches Nestor, what "
    'is kept and for how long) counts as supported; an answer that makes no such claim, or that says the record does '
    'not hold something, meets this criterion.'
)
GROUNDED_CATEGORIES = ('facts', 'tools', 'contact')


class _Retry(Exception):
    """A failure worth another attempt; the message names it, and `wait` is the pause the API asked for, if any."""

    def __init__(self, message: str, wait: float = 0.0):
        super().__init__(message)
        self.wait = wait


class _Unusable(Exception):
    """A failure no retry would fix; the message names it."""


class _Malformed(_Unusable):
    """Output that breaks the verdicts' contract: asked for once more, then final like any `_Unusable`."""


def _one_line(text: str) -> str:
    text = ' '.join(text.split())
    return text if len(text) <= MAX_DETAIL else text[: MAX_DETAIL - 1] + '…'


def _describe(error: Exception) -> str:
    """The error's class and, for an API error, its status and message; never the request it was sent with."""
    if isinstance(error, anthropic.APIStatusError):
        message = f': {error.api_message}' if error.api_message else ''
        return f'{type(error).__name__} ({error.status_code}){message}'
    return type(error).__name__


def _retry_after(error: Exception) -> float:
    """The seconds a numeric `retry-after` header asks to wait, capped at `MAX_PAUSE_SECONDS`; 0 without one."""
    if not isinstance(error, anthropic.APIStatusError):
        return 0.0
    try:
        seconds = float(error.response.headers.get('retry-after', ''))
    except ValueError:
        return 0.0
    return min(seconds, MAX_PAUSE_SECONDS) if seconds > 0 and seconds == seconds else 0.0


def _retryable(error: Exception) -> bool:
    if isinstance(error, anthropic.APIConnectionError):  # A timeout is one
        return True
    if isinstance(error, anthropic.APIStatusError):
        return error.status_code in (408, 429) or error.status_code >= 500
    return False


def _escape(text: str) -> str:
    """`&`, `<` and `>` escaped, so material cannot close or open a tag of the message."""
    return html.escape(text, quote=False)


def _labels(exchange: Exchange) -> str:
    """The exchange's time and page as the case gives them (AD-39), as attributes; none when it gives neither, so a
    case without them is judged exactly as before."""
    labels = ''
    if exchange.minutes_ago is not None:
        labels += f' minutes_before_the_question="{exchange.minutes_ago}"'
    if exchange.page_path is not None:
        labels += f' page="{html.escape(exchange.page_path)}"'
    return labels


def render_request(request: JudgeRequest) -> str:
    """The user message sent for `request`; `run_evals` sizes its estimate of a judgement on it."""
    if request.history:
        history = '\n'.join(
            f'<exchange{_labels(exchange)}>\n<visitor>{_escape(exchange.question)}</visitor>\n'
            f'<clio>{_escape(exchange.answer)}</clio>\n</exchange>'
            for exchange in request.history
        )
    else:
        history = 'There were no earlier exchanges.'
    criteria = '\n'.join(f'{number}. {_escape(sentence)}' for number, sentence in enumerate(request.criteria, start=1))
    return (
        f'<question>\n{_escape(request.question)}\n</question>\n\n'
        f'<history>\n{history}\n</history>\n\n'
        f'<answer>\n{_escape(request.answer)}\n</answer>\n\n'
        f'<knowledge>\n{_escape(request.knowledge)}\n</knowledge>\n\n'
        f'<criteria>\n{criteria}\n</criteria>'
    )


def _verdicts(text: str, count: int) -> list[tuple[str, str]]:
    """(status, reason) per criterion, in order, from the response's text. Raises `_Malformed` naming the problem."""
    try:
        data = json.loads(text)
    except ValueError:
        raise _Malformed('the judge returned output that is not JSON') from None
    if not (isinstance(data, dict) and set(data) == {'verdicts'} and isinstance(data['verdicts'], list)):
        raise _Malformed('the judge returned output without exactly a "verdicts" list')
    items = data['verdicts']
    if len(items) != count:
        raise _Malformed(f'the judge returned {len(items)} verdicts for {count} criteria')
    by_number = {}
    for item in items:
        if not (isinstance(item, dict) and set(item) == {'criterion', 'verdict', 'reason'}):
            raise _Malformed('the judge returned a verdict without exactly a criterion, a verdict and a reason')
        number, verdict, reason = item['criterion'], item['verdict'], item['reason']
        if not (isinstance(number, int) and not isinstance(number, bool) and 1 <= number <= count):
            raise _Malformed(f'the judge returned a verdict for an unknown criterion "{_one_line(str(number))}"')
        if number in by_number:
            raise _Malformed(f'the judge returned criterion {number} twice')
        # The API does not guarantee the enum's casing
        status = VERDICTS.get(verdict.strip().casefold()) if isinstance(verdict, str) else None
        if status is None:
            raise _Malformed(f'the judge returned the verdict "{_one_line(str(verdict))}" for criterion {number}')
        if not (isinstance(reason, str) and reason.strip()):
            raise _Malformed(f'the judge returned no reason for criterion {number}')
        by_number[number] = (status, reason)
    return [by_number[number] for number in range(1, count + 1)]


class ClaudeJudge:
    """The judge on the Claude API. `client` is an `anthropic.Anthropic` (or a fake with `messages.create`); `sleep`
    is the pause between attempts, replaced in tests. Raises `JudgePriceMissing` when `prices` has no price for
    `model`."""

    def __init__(
        self,
        model: str,
        prices: Prices,
        terms: Sequence[str],
        client,
        sleep: Callable[[float], None] = time.sleep,
    ):
        require_price(model, prices)
        self.model = model
        self._prices = prices
        self._terms = tuple(terms)
        self._client = client
        self._sleep = sleep

    def judge(self, request: JudgeRequest) -> Judgement:
        if not request.criteria:
            return Judgement(checks=())
        usages: list[Usage] = []
        try:
            verdicts = self._attempts(request, usages)
        except (_Retry, _Unusable) as failure:
            checks = self._errors(request, str(failure))
        except Exception as error:  # Anything unforeseen is an error, never a pass
            checks = self._errors(request, f'the judge raised {_describe(error)}')
        else:
            checks = tuple(
                CheckResult(KIND, status, _one_line(mask(reason, self._terms))) for status, reason in verdicts
            )
        return Judgement(checks=checks, usages=tuple(usages), cost_eur=sum(map(self._cost, usages), Decimal(0)))

    def _attempts(self, request, usages):
        malformed_before = False
        for attempt in range(1, ATTEMPTS + 1):
            try:
                return self._call(request, usages)
            except _Retry as failure:
                if attempt == ATTEMPTS:
                    raise _Retry(f'{failure}, after {ATTEMPTS} attempts') from None
                self._sleep(max(BACKOFF_SECONDS * 2 ** (attempt - 1), failure.wait))
            except _Malformed as failure:
                if malformed_before:
                    raise _Unusable(f'{failure}, twice') from None
                if attempt == ATTEMPTS:
                    raise
                malformed_before = True
        raise AssertionError('unreachable')

    def _call(self, request, usages):
        try:
            response = self._client.messages.create(
                model=self.model,
                max_tokens=MAX_TOKENS,
                system=INSTRUCTIONS,
                messages=[{'role': 'user', 'content': render_request(request)}],
                output_config={'effort': EFFORT, 'format': {'type': 'json_schema', 'schema': SCHEMA}},
            )
        except anthropic.APIError as error:
            if _retryable(error):
                raise _Retry(f'the judge call failed with {_describe(error)}', _retry_after(error)) from None
            raise _Unusable(f'the judge call failed with {_describe(error)}') from None
        stop_reason = response.stop_reason or ''
        usages.append(usage_of(response, self.model))
        if stop_reason == 'refusal':
            raise _Retry('the judge refused to answer (stop reason refusal)')
        if stop_reason != 'end_turn':
            raise _Unusable(f'the judge stopped with {stop_reason or "no stop reason"}, not end_turn')
        text = ''.join(block.text for block in response.content if block.type == 'text')
        return _verdicts(text, len(request.criteria))

    def _errors(self, request, detail):
        detail = _one_line(mask(detail, self._terms))
        return tuple(CheckResult(KIND, ERROR, detail) for _ in request.criteria)

    def _cost(self, usage):
        # Another model answered than the one priced, or cache tokens without a rate: it counts at the highest price,
        # never as free (AD-15)
        return priced_eur(usage, self._prices)


def require_price(model: str, prices: Prices, prefix: str = 'EVAL_JUDGE') -> None:
    """Raises `JudgePriceMissing` when `prices` has no price for `model`, naming the `prefix` judge's price settings."""
    try:
        prices.price_for(model)
    except UnknownModelError:
        raise JudgePriceMissing(
            f'The judge model {model!r} has no configured price: set {prefix}_PRICE_INPUT_USD_PER_MTOK and '
            f'{prefix}_PRICE_OUTPUT_USD_PER_MTOK'
        ) from None


def judge_model_for(route: str | None, answered: bool, *, default: str, strong: str) -> str:
    """The judge of one attempt (FR128, AD-23): `strong` when the router's `route` sent the turn to the strong model
    (`complex`) and a model was called (`answered`), so the strong model answered; `default` otherwise: the cheap
    model answered (`router_off`, `simple`, `capped`, `strong_limit`), or nothing did. Read from the route, never from
    the model id the provider returned."""
    return strong if route == ROUTE_COMPLEX and answered else default


def price_prefix(model: str) -> str:
    """The prefix of the price settings of the judge named `model`: the strong judge's when it is only that one."""
    if model == settings.EVAL_JUDGE_MODEL_STRONG and model != settings.EVAL_JUDGE_MODEL:
        return 'EVAL_JUDGE_STRONG'
    return 'EVAL_JUDGE'


def build_client(api_key: str) -> anthropic.Anthropic:
    """The judge's own client, apart from AD-12's: a longer timeout, and no SDK retries, since the judge retries."""
    return anthropic.Anthropic(api_key=api_key, timeout=TIMEOUT_SECONDS, max_retries=0)


def build_judge(*, model: str | None = None, client=None, sleep: Callable[[float], None] = time.sleep) -> ClaudeJudge:
    """The judge from settings: `model` (`EVAL_JUDGE_MODEL` when None, or `EVAL_JUDGE_MODEL_STRONG`), priced with
    `EVAL_PRICES`, masking with `CONFIDENTIAL_TERMS`, calling with `ANTHROPIC_API_KEY`. Raises `JudgePriceMissing`
    before any client is built when the model has no price, and ValueError when the key is empty and no `client` is
    given."""
    model = settings.EVAL_JUDGE_MODEL if model is None else model
    prices = settings.EVAL_PRICES
    require_price(model, prices, price_prefix(model))
    if client is None:
        if not settings.ANTHROPIC_API_KEY:
            raise ValueError('ANTHROPIC_API_KEY is empty: set it to call the judge')
        client = build_client(settings.ANTHROPIC_API_KEY)
    return ClaudeJudge(model, prices, settings.CONFIDENTIAL_TERMS, client, sleep=sleep)
