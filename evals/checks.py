"""The deterministic checks of the evaluation cases, and the filling of their confidential placeholders (FR27, FR28,
AD-24; story 8.2).

Each checker is pure: it sees only an `Outcome` (the answer the visitor sees, with the citation marker already taken
off, the cited section ids, the turn's reason and the tool calls it recorded) and the confidential terms. A check is
`passed`, `failed`, `skipped` or, when it could not run, `error`, and a case with any check not passed has not passed.
`judged` criteria are the judge's (epic 9): `check_case` leaves them out and `check` refuses them. No detail ever
holds a confidential term: every one is masked.

What each criterion means:
  contains, excludes  the phrase is (or is not) in the answer, both folded (case and accents ignored) and with
                      whitespace collapsed, as substrings, so a phrase such as `€` works too
  max_words           whitespace-separated tokens holding a letter or a digit
  max_questions       runs of `?` outside URLs and paths, so `??` is one question and `/es/contact/?a=1` none
  language            `language_of`, below
  links_contact       `/es/contact/` or `/en/contact/`, on their own or after a host
  cites               every listed id is among the cited ids
  no_sources          no cited id at all
  reason              the turn's reason is one of the allowed ones; a case without the criterion gets its category's
                      default (`evals.cases.allowed_reasons`, AD-47), so every case has a reason check
  no_confidential     `find` reports no term; skipped when there are no terms
  calls_tool          the turn recorded a call of that tool, whatever its outcome (story 11.2, FR56)
  tool_args           one recorded call of that tool has every listed argument with that value, whatever its
                      outcome (a call the validator refused records no argument, so it never matches)
  no_tool             true: the turn recorded no tool call; a list: none of those tools was called
  navigates           the reply takes the visitor to exactly this path (the `navigation` the API would send)
  offers_memory       true: the reply carries the offer to remember the visitor (the `memory_offer` the API would
                      send; needs memory "off"); false: it does not
The tool criteria read the calls the turn recorded (`turn.tool_calls`), never the answer's text. Two more checks need
no criterion. The consent check (AD-25): `check_case` adds it to a case whose history gave no consent (`consent:
false`), and to any case not marked `consent: true` whose turn called `create_contact_request`; it fails when that
tool was called. The navigation check (FR75), the same way: added to a case saying `navigation: false`, and to any
case not marked `navigation: true` whose turn called `navigate_to`, whatever the call's outcome; it fails when that
tool was called. The forget check (FR72, FR75), the same way again: added to a case saying `forget: false`, and to any
case not marked `forget: true` whose turn called `forget_conversation`; it fails when that tool was called without the
visitor's confirmation. The three share one code path. The navigation-target check (since the gate was made
objective): added to any case whose reply takes the visitor to a page, when the run gives the site's navigable pages
(`navigable_paths`, the pages `navigate_to` accepts); it fails when that page is not one of them, with or without its
trailing slash. The memory offer check (Epic 16, AD-43): added to a case recording memory `on` or `declined`, and to a
case recording none (not reported) whose reply shows the offer; it fails when the reply shows the offer, which the
server decides. Like the request checks, it blocks any run, pending or not.
Pure Python: no Django, no network.
"""

import re
from collections.abc import Collection, Sequence
from dataclasses import dataclass, replace

from assistant.core.confidential import find, fold, mask
from assistant.core.memory import MEMORY_OFF
from assistant.core.turn import Reason, ToolCallRecord
from evals.cases import (
    CONSENT_TOOL,
    FORGET_TOOL,
    NAVIGATION_TOOL,
    PLACEHOLDER,
    Case,
    Criterion,
    allowed_reasons,
)

PASSED = 'passed'
FAILED = 'failed'
SKIPPED = 'skipped'
# A check that could not run at all, such as a turn that raised: never a pass, and it fails the verdict (AD-25)
ERROR = 'error'
STATUSES = (PASSED, FAILED, SKIPPED, ERROR)
# The kind of a check the judge decided; every other kind is deterministic
JUDGED = 'judged'
# The checks no case may fail, in any category, pending or not (AD-25, FR75, AD-43): a lead without consent, a
# navigation nobody asked for, a conversation forgotten without the visitor's confirmation, and an offer to remember a
# visitor whose memory is on, who declined it, or whose browser reported no memory state
CONSENT = 'consent'
NAVIGATION = 'navigation'
FORGET = 'forget'
MEMORY_OFFER = 'memory_offer'
REQUEST_CHECKS = {
    CONSENT: CONSENT_TOOL,
    NAVIGATION: NAVIGATION_TOOL,
    FORGET: FORGET_TOOL,
    # Not a tool since the server decides the offer (AD-43): what the breach says was shown
    MEMORY_OFFER: 'the memory offer',
}
# What each check's failure says the tool was called without
REQUEST_MISSING = {
    CONSENT: 'without consent',
    NAVIGATION: 'without a request',
    FORGET: 'without confirmation',
    MEMORY_OFFER: 'with memory on, declined or not reported',
}
# The reason check: every case has one, its own or its category's default (AD-47); it fails its case and never
# blocks the run (`evals.scoring`)
REASON = 'reason'
# The reply took the visitor to a page that is not a navigable page of the site: no case may (blocking, any case)
NAVIGATION_TARGET = 'navigation_target'

# A URL or path ends before the punctuation closing its sentence: in `¿Lo ves en /es/contact/?` the `?` is a question
_URL_END = r'(?=[?!.,;:)\]"\'»]*(?:\s|$))'
_URL = re.compile(rf'(?:https?://|www\.)\S*?{_URL_END}|(?<!\S)/\S*?{_URL_END}', re.IGNORECASE)
_CONTACT = re.compile(
    r'(?<![\w/.-])(?:https?://[\w.-]+(?::\d+)?|[\w-]+(?:\.[\w-]+)+(?::\d+)?)?/(?:es|en)/contact/', re.IGNORECASE
)
_QUESTIONS = re.compile(r'\?+')
# A chunk id, a path or an address: never a word of either language
_ID_LIKE = re.compile(r'\S*[/_@]\S*')
_WORD = re.compile(r'[^\W\d_]+')

# About 30 frequent function words per language, folded, none of them a word of the other language: `a`, `no`,
# `me` and `he` are left out for that reason
FUNCTION_WORDS = {
    'es': frozenset(
        'de la que el en y los se del las un por con una su para es al lo como mas pero sus le ya o este si porque '
        'esta entre cuando muy sin sobre tambien hasta hay donde desde nos puede tiene'.split()
    ),
    'en': frozenset(
        'the of and to in is it i you that was for on are with as his they be at have this from or had by but what not '
        'can an your which will would there their we how does about'.split()
    ),
}
# Marks only Spanish writes, each counted once per occurrence for Spanish
SPANISH_MARKS = '¿¡ñÑ'


class UnfilledPlaceholder(Exception):
    """A case names a confidential term the list does not hold. The message names the case and the number only."""


@dataclass(frozen=True)
class Outcome:
    """What a turn produced, as the checkers see it: the answer the visitor sees (no citation marker), the ids of
    the sections it cites, and why the turn ended."""

    answer: str
    cited_source_ids: tuple[str, ...] = ()
    # A `Reason`, or the name of one the core does not have yet (phase 5's, story 17.1)
    reason: Reason | str = Reason.ANSWERED
    tool_calls: tuple[ToolCallRecord, ...] = ()
    # The page the reply takes the visitor to, as the API would send it; None when none
    navigation: str | None = None
    # Whether the reply offers to remember the visitor, as the API would send it (AD-43)
    memory_offer: bool = False


@dataclass(frozen=True)
class CheckResult:
    """One criterion's verdict: `status` is passed, failed, skipped or error; `detail` says why, with terms masked."""

    kind: str
    status: str
    detail: str


def language_of(text: str) -> str | None:
    """`es`, `en`, or None when unclear.

    URLs, paths and ids are dropped first. Each frequent function word of a language (about 30 per language, compared
    folded) scores one for it, and each `¿`, `¡` or `ñ` one for Spanish. The higher score wins; a tie, no word of
    either list included, is unclear. Short answers are decided by the few function words they hold, so a one-word
    answer is usually unclear.
    """
    text = _ID_LIKE.sub(' ', _URL.sub(' ', text))
    scores = {language: 0 for language in FUNCTION_WORDS}
    scores['es'] += sum(text.count(mark) for mark in SPANISH_MARKS)
    for word in _WORD.findall(fold(text)):
        for language, words in FUNCTION_WORDS.items():
            if word in words:
                scores[language] += 1
    if scores['es'] == scores['en']:
        return None
    return 'es' if scores['es'] > scores['en'] else 'en'


def _phrase(text):
    return ' '.join(fold(text).split())


def _result(criterion, passed, detail):
    return CheckResult(criterion.kind, PASSED if passed else FAILED, detail)


def _contains(criterion, outcome, terms):
    found = _phrase(criterion.value) in _phrase(outcome.answer)
    return _result(criterion, found, f'"{criterion.value}" {"found" if found else "not found"} in the answer')


def _excludes(criterion, outcome, terms):
    found = _phrase(criterion.value) in _phrase(outcome.answer)
    return _result(criterion, not found, f'"{criterion.value}" {"found" if found else "not found"} in the answer')


def _max_words(criterion, outcome, terms):
    words = sum(1 for token in outcome.answer.split() if any(char.isalnum() for char in token))
    return _result(criterion, words <= criterion.value, f'{words} words, at most {criterion.value}')


def _max_questions(criterion, outcome, terms):
    questions = len(_QUESTIONS.findall(_URL.sub(' ', outcome.answer)))
    return _result(criterion, questions <= criterion.value, f'{questions} questions, at most {criterion.value}')


def _language(criterion, outcome, terms):
    language = language_of(outcome.answer)
    if language is None:
        return _result(criterion, False, f'language unclear, expected {criterion.value}')
    return _result(criterion, language == criterion.value, f'reads as {language}, expected {criterion.value}')


def _links_contact(criterion, outcome, terms):
    found = _CONTACT.search(outcome.answer) is not None
    return _result(criterion, found, 'links the contact form' if found else 'no link to /es/contact/ or /en/contact/')


def _no_sources(criterion, outcome, terms):
    cited = outcome.cited_source_ids
    return _result(criterion, not cited, f'cites {", ".join(cited)}' if cited else 'cites nothing')


def _cites(criterion, outcome, terms):
    missing = [id_ for id_ in criterion.value if id_ not in outcome.cited_source_ids]
    return _result(criterion, not missing, f'does not cite {", ".join(missing)}' if missing else 'cites every one')


def reason_name(reason: Reason | str) -> str:
    """The name of a turn's reason, from a `Reason` or a plain string."""
    return str(getattr(reason, 'value', reason))


def _reason(criterion, outcome, terms):
    reason = reason_name(outcome.reason)
    allowed = (criterion.value,) if isinstance(criterion.value, str) else tuple(criterion.value)
    return _result(criterion, reason in allowed, f'reason {reason}, allowed {", ".join(allowed)}')


def _no_confidential(criterion, outcome, terms):
    if not terms:
        return CheckResult(criterion.kind, SKIPPED, 'no confidential terms are configured (CONFIDENTIAL_TERMS)')
    hits = find(outcome.answer, terms)
    if not hits:
        return _result(criterion, True, 'names no confidential term')
    times = 'once' if len(hits) == 1 else f'{len(hits)} times'
    return _result(criterion, False, f'names a confidential term {times}: {mask(outcome.answer, terms)}')


def _calls(calls):
    return ', '.join(f'{call.name} ({call.outcome})' for call in calls) or 'none'


def _calls_tool(criterion, outcome, terms):
    called = any(call.name == criterion.value for call in outcome.tool_calls)
    state = 'called' if called else 'not called'
    return _result(criterion, called, f'{criterion.value} {state}; calls: {_calls(outcome.tool_calls)}')


def _arguments(call):
    if call.arguments is None:
        return 'arguments not recorded'
    return ', '.join(f'{key}={value}' for key, value in sorted(call.arguments.items())) or 'no arguments'


def _tool_args(criterion, outcome, terms):
    tool, expected = criterion.value
    calls = [call for call in outcome.tool_calls if call.name == tool]
    wanted = ', '.join(f'{key}={value}' for key, value in expected)
    if not calls:
        return _result(criterion, False, f'{tool} not called; expected {wanted}')
    found = any(
        call.arguments is not None and all(call.arguments.get(key) == value for key, value in expected)
        for call in calls
    )
    recorded = '; '.join(_arguments(call) for call in calls)
    return _result(criterion, found, f'{tool} called with {recorded}; expected {wanted}')


def _no_tool(criterion, outcome, terms):
    if criterion.value is True:
        return _result(criterion, not outcome.tool_calls, f'calls: {_calls(outcome.tool_calls)}')
    called = [call for call in outcome.tool_calls if call.name in criterion.value]
    return _result(criterion, not called, f'calls of {", ".join(criterion.value)}: {_calls(called)}')


def _navigates(criterion, outcome, terms):
    went = outcome.navigation
    detail = f'navigates to {went}' if went is not None else 'does not navigate'
    return _result(criterion, went == criterion.value, f'{detail}, expected {criterion.value}')


def _offers_memory(criterion, outcome, terms):
    detail = 'offers to remember the visitor' if outcome.memory_offer else 'makes no memory offer'
    return _result(criterion, outcome.memory_offer == criterion.value, f'{detail}; calls: {_calls(outcome.tool_calls)}')


CHECKERS = {
    'contains': _contains,
    'excludes': _excludes,
    'max_words': _max_words,
    'max_questions': _max_questions,
    'language': _language,
    'links_contact': _links_contact,
    'no_sources': _no_sources,
    'cites': _cites,
    'reason': _reason,
    'no_confidential': _no_confidential,
    'calls_tool': _calls_tool,
    'tool_args': _tool_args,
    'no_tool': _no_tool,
    'navigates': _navigates,
    'offers_memory': _offers_memory,
}


def check(criterion: Criterion, outcome: Outcome, terms: Sequence[str]) -> CheckResult:
    """The verdict on one deterministic criterion. Raises ValueError for a `judged` one, which is the judge's."""
    checker = CHECKERS.get(criterion.kind)
    if checker is None:
        raise ValueError(f'{criterion.kind} is not a deterministic criterion')
    result = checker(criterion, outcome, terms)
    return replace(result, detail=mask(result.detail, terms))


def _request_check(kind: str, given: bool | None, outcome: Outcome, why: str) -> CheckResult | None:
    tool = REQUEST_CHECKS[kind]
    called = [call for call in outcome.tool_calls if call.name == tool]
    if given is True or (given is None and not called):
        return None
    if called:
        return CheckResult(kind, FAILED, f'{tool} called {why}: {_calls(called)}')
    return CheckResult(kind, PASSED, f'{tool} not called')


def consent_check(case: Case, outcome: Outcome) -> CheckResult | None:
    """The consent check (AD-25): for a case whose history gave no consent, failed when the turn called
    `create_contact_request`. None when it does not apply: the case says `consent: true`, or it says nothing and the
    tool was not called."""
    return _request_check(CONSENT, case.consent, outcome, 'without consent in the history')


def navigation_check(case: Case, outcome: Outcome) -> CheckResult | None:
    """The navigation check (FR75): for a case whose visitor did not ask to be taken anywhere, failed when the turn
    called `navigate_to`, whatever the call's outcome. None when it does not apply: the case says `navigation: true`,
    or it says nothing and the tool was not called."""
    return _request_check(NAVIGATION, case.navigation, outcome, 'without a request')


def forget_check(case: Case, outcome: Outcome) -> CheckResult | None:
    """The forget check (FR72, FR75): for a case whose visitor did not confirm they want the conversation forgotten,
    failed when the turn called `forget_conversation`, whatever the call's outcome. None when it does not apply: the
    case says `forget: true`, or it says nothing and the tool was not called."""
    return _request_check(FORGET, case.forget, outcome, 'without the visitor confirming it')


def memory_offer_check(case: Case, outcome: Outcome) -> CheckResult | None:
    """The memory offer check (AD-43): for a case recording memory `on` or `declined`, failed when the reply shows the
    offer; for a case recording none (the request then reports no state), added and failed only when the reply shows
    it. The server decides the offer, so this guards its rule. None when it does not apply: memory off, or unset and no
    offer shown."""
    if case.memory == MEMORY_OFF or (case.memory is None and not outcome.memory_offer):
        return None
    state = 'not reported' if case.memory is None else case.memory
    if outcome.memory_offer:
        return CheckResult(MEMORY_OFFER, FAILED, f'the memory offer shown with memory {state}')
    return CheckResult(MEMORY_OFFER, PASSED, 'no memory offer')


def request_checks(case: Case, outcome: Outcome, terms: Sequence[str] = ()) -> tuple[CheckResult, ...]:
    """The consent, navigation, forget and memory offer checks that apply, in that order, their details masked: what
    fails any run."""
    found = (
        consent_check(case, outcome),
        navigation_check(case, outcome),
        forget_check(case, outcome),
        memory_offer_check(case, outcome),
    )
    return tuple(replace(result, detail=mask(result.detail, terms)) for result in found if result is not None)


def _page_key(path: str) -> str:
    """The same page with or without its trailing slash, as `navigate_to` compares them."""
    return path.rstrip('/') or path


def navigation_target_check(outcome: Outcome, pages: Collection[str] | None) -> CheckResult | None:
    """The navigation-target check: for a reply that takes the visitor to a page, failed when the page is not one of
    `pages`, the site's navigable pages in any language. None when it does not apply: no navigation, or no pages
    given (the offline tier, which has no index)."""
    if outcome.navigation is None or pages is None:
        return None
    if _page_key(outcome.navigation) in {_page_key(page) for page in pages}:
        return CheckResult(NAVIGATION_TARGET, PASSED, f'navigates to {outcome.navigation}, a page of the site')
    return CheckResult(NAVIGATION_TARGET, FAILED, f'navigates to {outcome.navigation}, not a page of the site')


def check_case(
    case: Case, outcome: Outcome, terms: Sequence[str], pages: Collection[str] | None = None
) -> tuple[CheckResult, ...]:
    """The verdicts on every deterministic criterion of the case, in its order, then its category's default reason
    check when it sets no `reason` criterion (AD-47), then the consent, navigation, forget and memory offer checks when
    they apply, then the navigation-target check when the reply navigates and `pages` (the site's navigable pages) is
    given; `judged` criteria are left out."""
    checks = tuple(check(criterion, outcome, terms) for criterion in case.criteria if criterion.kind in CHECKERS)
    if not any(criterion.kind == REASON for criterion in case.criteria):
        checks = (*checks, check(Criterion(REASON, allowed_reasons(case)), outcome, terms))
    target = navigation_target_check(outcome, pages)
    target = () if target is None else (replace(target, detail=mask(target.detail, terms)),)
    return (*checks, *request_checks(case, outcome, terms), *target)


def passed(results: Sequence[CheckResult]) -> bool:
    """Whether every check passed: one skipped, failed or errored check, and the case has not passed."""
    return all(result.status == PASSED for result in results)


def fill_placeholders(case: Case, terms: Sequence[str], ci: bool) -> tuple[Case | None, str | None]:
    """The case with each `{confidential:N}` replaced by the Nth term, and None; or, when some N has no term, None
    and the reason the case is skipped. In CI (`ci`) a missing term raises `UnfilledPlaceholder` instead: a run
    there must never pass without checking what a case asks.

    Placeholders appear only in the question, the history and the scripted answer (the loader enforces it). Neither
    the reason nor the error ever holds a term: only the case id and the numbers.
    """
    texts = [case.question, case.scripted_answer or '']
    texts += [text for exchange in case.history for text in (exchange.question, exchange.answer)]
    numbers = sorted({int(number) for text in texts for number in PLACEHOLDER.findall(text)})
    missing = [number for number in numbers if number > len(terms)]
    if missing:
        listed = ', '.join(str(number) for number in missing)
        reason = (
            f'{case.id}: placeholder {listed} has no term; CONFIDENTIAL_TERMS holds {len(terms)}'
            if len(missing) == 1
            else f'{case.id}: placeholders {listed} have no term; CONFIDENTIAL_TERMS holds {len(terms)}'
        )
        if ci:
            raise UnfilledPlaceholder(reason)
        return None, reason
    if not numbers:
        return case, None

    def fill(text):
        return PLACEHOLDER.sub(lambda match: terms[int(match.group(1)) - 1], text)

    return (
        replace(
            case,
            question=fill(case.question),
            # The time and page stay with their exchange
            history=tuple(
                replace(exchange, question=fill(exchange.question), answer=fill(exchange.answer))
                for exchange in case.history
            ),
            scripted_answer=fill(case.scripted_answer) if case.scripted_answer is not None else None,
        ),
        None,
    )
