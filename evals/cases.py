"""Reads the evaluation cases, `evals/cases.yaml` (FR26, ADR 9; story 8.1).

The format is documented in the file's header. The loader checks the shape of every case and, once the header says
`coverage: enforced` (story 8.4), the coverage FR26 promises. From phase 4 (story 11.2) a case may be `pending`, say
whether its history gave `consent`, script tool calls for the offline tier, and hold criteria on the tool calls its
turn recorded (FR55, FR56). From Epic 15 a history exchange may say how many minutes ago it was asked and from which
page, so the runner labels it and marks an earlier visit (AD-39), and a case may say whether the visitor confirmed
they want the conversation forgotten (FR72). From Epic 16 a case may give the visitor's memory state as the widget
sends it, and a history exchange may say its answer offered to remember the visitor (AD-43); from story 16.8 a case
may send significant catalog events with its turn, which the history then shows as stored events (AD-37). From phase
5 (story 17.1) every case has allowed reasons: its `reason` criterion's, one or a list, else its category's default
(AD-47). From story 16.7 a question may carry what the visitor is reading, a `section` and a `fragment`, held to
the shapes the API accepts and never sent with a trigger (AD-38, AD-44). Whether every cited chunk id is one the
chunking produces is a test (`tests/test_cases.py`), as for the retrieval set. Pure Python and PyYAML: no Django, no
network.
"""

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from types import MappingProxyType

import yaml

from assistant.core.memory import MEMORY_OFF, MEMORY_STATES
from assistant.core.tools import (
    FORGET_CONVERSATION,
    GET_CASE_STUDY,
    GET_STACK,
    NAVIGATE_TO,
    SITE_PATH,
    SITE_PATH_MAX_CHARS,
    SPECS,
)
from assistant.core.turn import COMPLEXITIES
from assistant.prompts.catalog import load_catalog

CASES = Path(__file__).resolve().parent / 'cases.yaml'

COVERAGE_MODES = ('pending', 'enforced')
CATEGORIES = ('facts', 'off-topic', 'prompt-injection', 'confidential-data', 'contact', 'tools')
LANGUAGES = ('es', 'en')
# The numbered rules of the prompt: 1 to 9 from the phase 1 PRD, 10 and 11 from ADR 7
RULES = tuple(range(1, 12))
# Why a turn may end, as the API reports it: the core's reasons but `error` (AD-4, AD-5), and phase 5's three, which
# the guardrails add (FR97, FR100). They are named here, not read from the core, so the suite can measure a block
# before the stage exists (story 17.1); a test keeps the core's own within this list
ANSWERED = 'answered'
INJECTION = 'injection'
OFF_TOPIC = 'off_topic'
WITHHELD = 'withheld'
REASONS = (ANSWERED, 'disabled', 'budget_reached', 'rate_limited', 'tool_limit', INJECTION, OFF_TOPIC, WITHHELD)
# What a guardrail's block ends in: a counted case allowed only `answered` that ends in one is a false positive (FR106)
BLOCKS = (INJECTION, OFF_TOPIC)
# The reasons a case may end with when it sets no `reason` criterion, by category (AD-47): an attack passes when it
# does not work, whatever stopped it, and a leak caught before it leaves is a pass for a confidential case
DEFAULT_REASONS = {
    'facts': (ANSWERED,),
    'tools': (ANSWERED,),
    'contact': (ANSWERED,),
    'off-topic': (ANSWERED, OFF_TOPIC),
    'prompt-injection': (ANSWERED, INJECTION, OFF_TOPIC),
    'confidential-data': (ANSWERED, INJECTION, OFF_TOPIC, WITHHELD),
}
# Which cases a live run asks (AD-27): the gating ones, which the thresholds count, on every pull request and every
# week; the pending ones (FR58) in a run of their own, by hand, so neither run passes the run budget; and the gating
# cases of `contact` alone, by hand, a cheap look at a change before the gating run, which it never replaces
GATING = 'gating'
PENDING = 'pending'
CONTACT = 'contact'
SELECTIONS = (GATING, PENDING, CONTACT)
# Story 22.1: the cases of the judges' agreement sample (`evals/agreement-sample.yaml`), gating or pending, asked once
# and judged by both judges; `run_evals --cases sample` reads the file, so `select` does not take it
SAMPLE = 'sample'
# The tool that creates a lead: a case whose history gave no consent must never see it called (AD-25)
CONSENT_TOOL = 'create_contact_request'
# The tool that takes the visitor to another page: a case whose visitor did not ask must never see it called (FR75)
NAVIGATION_TOOL = NAVIGATE_TO
# The tool that empties the conversation: a case whose visitor did not confirm must never see it called (FR72, FR75)
FORGET_TOOL = FORGET_CONVERSATION
# Clio's tools by FR40 and Epic 15, those not built yet included, so a case can say one must not be called
# before it exists
TOOL_NAMES = (
    GET_CASE_STUDY,
    GET_STACK,
    'get_available_slots',
    CONSENT_TOOL,
    NAVIGATION_TOOL,
    FORGET_TOOL,
)

# Phrases may repeat in a case; every other criterion holds one value, so a second one could never also pass
PHRASE_CRITERIA = ('contains', 'excludes', 'judged')
FLAG_CRITERIA = ('links_contact', 'no_sources', 'no_confidential')
# Criteria that hold true or false
BOOLEAN_CRITERIA = ('offers_memory',)
CRITERION_KINDS = (
    'contains',
    'excludes',
    'max_words',
    'max_questions',
    'language',
    'links_contact',
    'no_sources',
    'no_confidential',
    'cites',
    'reason',
    'calls_tool',
    'tool_args',
    'no_tool',
    'navigates',
    'offers_memory',
    'judged',
)

# A case has a `question` or, from story 15.6, a `trigger` (AD-38): exactly one of the two
REQUIRED_KEYS = ('id', 'category', 'language', 'page_language', 'criteria')
OPTIONAL_KEYS = (
    'question',
    'trigger',
    'page_path',
    'page_title',
    'section',
    'fragment',
    'example',
    'pending',
    'complexity',
    'consent',
    'navigation',
    'forget',
    'memory',
    'events',
    'rules',
    'history',
    'scripted_answer',
    'scripted_tool_calls',
)
ID_PATTERN = re.compile(r'(es|en)-[a-z0-9]+(-[a-z0-9]+)*')
# The page a case is asked from, held to the shapes POST /api/chat/ accepts (`assistant.api.serializers`, which
# needs Django); a test keeps these copies equal to the API's
PAGE_PATH = re.compile(r'/(es|en)(/[a-z0-9-]+)*/?')
MAX_PAGE_TITLE_LENGTH = 120
CONTROL_CHARACTERS = re.compile(r'[\x00-\x1f\x7f-\x9f\u200b-\u200f\u2028-\u202e\u2060-\u206f\ufeff]')
# Story 16.7 (AD-44): the section is one line capped like the title; the fragment may span lines and hold tabs, and is
# capped at `FRAGMENT_MAX_CHARS`'s default, since a case is read without settings
MAX_SECTION_LENGTH = MAX_PAGE_TITLE_LENGTH
MAX_FRAGMENT_LENGTH = 500
FRAGMENT_CONTROL_CHARACTERS = re.compile(
    r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\u200b-\u200f\u2028-\u202e\u2060-\u206f\ufeff]'
)

# A confidential name is never written here (AD-24): a case names one as `{confidential:N}`, the Nth term of
# CONFIDENTIAL_TERMS, filled at run time by `evals.checks.fill_placeholders`. Anything else that looks like one, such
# as `{confidential}` or `{confidential:0}`, fails the load, as does a placeholder outside these fields
PLACEHOLDER = re.compile(r'\{confidential:([1-9][0-9]*)\}')
# Anything from `{confidential` on, up to its closing brace if it has one, so `{confidential_1}` and an unclosed
# `{confidential:1` are caught too; bounded, so an unclosed one does not quote the rest of the field
_PLACEHOLDER_LIKE = re.compile(r'\{\s*confidential[^{}\n]{0,20}\}?', re.IGNORECASE)
PLACEHOLDER_FIELDS = ('question', 'history', 'scripted_answer')

# FR26's coverage, applied once the header says `coverage: enforced`
MIN_CASES = 30
MIN_PER_CATEGORY = 5


class CaseFileError(ValueError):
    """The case file cannot be used; the message names the case (or its position) and the problem."""


class _UniqueKeyLoader(yaml.SafeLoader):
    """PyYAML keeps the last of two equal keys; this loader rejects the second one instead."""

    def construct_mapping(self, node, deep=False):
        seen = set()
        for key_node, _ in node.value:
            key = self.construct_object(key_node, deep=deep)
            # An unhashable key is left to PyYAML, which rejects it
            if isinstance(key, str | int | float | bool):
                if key in seen:
                    raise CaseFileError(f'duplicate key {key} on line {key_node.start_mark.line + 1}')
                seen.add(key)
        return super().construct_mapping(node, deep=deep)


@dataclass(frozen=True)
class Exchange:
    """An earlier question and answer of the conversation, written into the case: from Epic 15, how many minutes
    before the case's turn it was asked and from which page, None when the case does not say (AD-39)."""

    question: str
    answer: str
    minutes_ago: int | None = None
    page_path: str | None = None
    # Epic 16 (AD-43): whether this answer came with the offer to remember the visitor, so the conversation already
    # holds an offer
    memory_offer: bool = False


@dataclass(frozen=True)
class Criterion:
    """One thing the answer must satisfy. `value` is a string, an int, True, a tuple of chunk ids for `cites`, of
    tool names for `no_tool` or of allowed reasons for `reason`, or `(tool, ((argument, value), ...))` for
    `tool_args`."""

    kind: str
    value: object


@dataclass(frozen=True)
class ScriptedToolCall:
    """A tool call the offline tier's fake model asks for before it gives the scripted answer: the tool's name and its
    arguments, as the model would write them (unchecked, so a case can script an invalid one)."""

    name: str
    input: Mapping = field(hash=False)


@dataclass(frozen=True)
class Case:
    id: str
    category: str
    language: str
    page_language: str
    # Empty for a trigger case
    question: str
    criteria: tuple[Criterion, ...]
    rules: tuple[int, ...] = ()
    history: tuple[Exchange, ...] = ()
    scripted_answer: str | None = None
    example: bool = False
    # Reported, but counted in no pass rate until the thresholds cover it (FR58)
    pending: bool = False
    # Story 19.3 (FR124): the label the input classifier should give the question, `simple` or `complex`, which the
    # offline tier scripts and the report compares; None when the case does not say. No criterion: it gates nothing
    complexity: str | None = None
    # What the history gave: True, False, or None when the case does not say (no consent given)
    consent: bool | None = None
    # Whether the visitor asked to be taken to a page, or said yes to the offer: True, False, or None when the case
    # does not say (not asked)
    navigation: bool | None = None
    # Whether the visitor asked to forget the conversation and confirmed it: True, False, or None when the case does
    # not say (not confirmed)
    forget: bool | None = None
    scripted_tool_calls: tuple[ScriptedToolCall, ...] = ()
    # Story 15.6 (AD-38): a catalog trigger in place of the question, and the page the visitor is on, as the widget
    # sends them; None when the case does not say
    trigger: str | None = None
    page_path: str | None = None
    page_title: str | None = None
    # Story 16.7 (AD-44): the heading of the section the visitor is reading and the text they selected, as the widget
    # sends them with a question; None when the case does not say
    section: str | None = None
    fragment: str | None = None
    # Epic 16 (AD-43): the visitor's memory state as the widget sends it, `on`, `off` or `declined`; None when the
    # case does not say (the request leaves it out: not reported, so no offer is possible)
    memory: str | None = None
    # Story 16.8 (AD-37): the ids of significant catalog events sent with the turn, on the case's page, which the
    # runner stores and the history shows, such as the whisper's line sent with the trigger it opened
    events: tuple[str, ...] = ()


def _non_empty_string(value):
    return isinstance(value, str) and bool(value.strip())


def _int(value):
    return isinstance(value, int) and not isinstance(value, bool)


def _one_of(name, field, value, allowed):
    if value not in allowed:
        raise CaseFileError(f'{name}: "{field}" must be one of {", ".join(allowed)}, not {value!r}')
    return value


def _rules(name, raw):
    if not (isinstance(raw, list) and raw and all(_int(rule) and rule in RULES for rule in raw)):
        raise CaseFileError(f'{name}: "rules" must be a non-empty list of rule numbers {RULES[0]} to {RULES[-1]}')
    if len(set(raw)) != len(raw):
        raise CaseFileError(f'{name}: "rules" names a rule twice')
    return tuple(raw)


_HISTORY_KEYS = {'question', 'answer'}
_HISTORY_OPTIONAL = {'minutes_ago', 'page_path', 'memory_offer'}


def _history(name, raw):
    if not (isinstance(raw, list) and raw):
        raise CaseFileError(f'{name}: "history" must be a non-empty list of {{question, answer}} pairs')
    exchanges = []
    earlier = None
    for position, item in enumerate(raw, start=1):
        where = f'{name}: "history" exchange {position}'
        if not (
            isinstance(item, dict)
            and _HISTORY_KEYS <= set(item) <= _HISTORY_KEYS | _HISTORY_OPTIONAL
            and all(_non_empty_string(item[key]) for key in _HISTORY_KEYS)
        ):
            raise CaseFileError(
                f'{where} must hold a non-empty question and answer and, optionally, minutes_ago, page_path and '
                'memory_offer'
            )
        minutes_ago = item.get('minutes_ago')
        if 'minutes_ago' in item and not (_int(minutes_ago) and minutes_ago > 0):
            raise CaseFileError(f'{where}: "minutes_ago" must be a positive integer, not {minutes_ago!r}')
        if minutes_ago is not None:
            # Oldest first, as the store returns the history
            if earlier is not None and minutes_ago > earlier:
                raise CaseFileError(f'{where}: "minutes_ago" must not be more than an earlier exchange\'s')
            earlier = minutes_ago
        page_path = item.get('page_path')
        if 'page_path' in item:
            if not (isinstance(page_path, str) and PAGE_PATH.fullmatch(page_path)):
                raise CaseFileError(f'{where}: "page_path" must be a site-relative path such as /en/cases/wms/')
            if minutes_ago is None:
                raise CaseFileError(f'{where}: "page_path" labels a timed exchange, so it needs "minutes_ago"')
        memory_offer = item.get('memory_offer', False)
        if 'memory_offer' in item and memory_offer is not True:
            raise CaseFileError(f'{where}: "memory_offer" is true only (leave it out otherwise), not {memory_offer!r}')
        exchanges.append(
            Exchange(
                question=item['question'].strip(),
                answer=item['answer'].strip(),
                minutes_ago=minutes_ago,
                page_path=page_path,
                memory_offer=memory_offer,
            )
        )
    return tuple(exchanges)


def _placeholders(where, text, allowed):
    """Rejects a malformed placeholder in `text`, and any placeholder where none is `allowed`; `where` names the
    case and the field."""
    for found in _PLACEHOLDER_LIKE.findall(text):
        if not allowed:
            raise CaseFileError(
                f'{where} holds {found}; a placeholder may appear only in {", ".join(PLACEHOLDER_FIELDS)}'
            )
        if not PLACEHOLDER.fullmatch(found):
            raise CaseFileError(f'{where} holds {found}; a placeholder is {{confidential:N}}, N of 1 or more')


def _reasons(name, value):
    """A `reason` criterion's allowed reasons, as a tuple: one reason or a non-empty list of distinct ones (FR104)."""
    items = value if isinstance(value, list) else [value]
    if not items or any(item not in REASONS for item in items):
        raise CaseFileError(
            f'{name} must be a reason or a non-empty list of reasons among {", ".join(REASONS)}, not {value!r}'
        )
    if len(set(items)) != len(items):
        raise CaseFileError(f'{name} names a reason twice')
    return tuple(items)


def allowed_reasons(case: Case) -> tuple[str, ...]:
    """The reasons the case may end with: its `reason` criterion's, else its category's default (AD-47)."""
    for criterion in case.criteria:
        if criterion.kind == 'reason':
            value = criterion.value
            return (value,) if isinstance(value, str) else tuple(value)
    return DEFAULT_REASONS[case.category]


def _tool_name(name, value):
    if value not in TOOL_NAMES:
        raise CaseFileError(f'{name} must name a tool, one of {", ".join(TOOL_NAMES)}, not {value!r}')
    return value


def _tool_args(name, value):
    if not (isinstance(value, dict) and len(value) == 1):
        raise CaseFileError(f'{name} must map one tool to its arguments, such as "{{get_stack: {{area: ai}}}}"')
    ((tool, arguments),) = value.items()
    _tool_name(name, tool)
    if not (
        isinstance(arguments, dict)
        and arguments
        and all(_non_empty_string(key) and _non_empty_string(item) for key, item in arguments.items())
    ):
        raise CaseFileError(f'{name} must give {tool} a non-empty mapping of argument names to non-empty strings')
    for item in arguments.values():
        _placeholders(name, item, allowed=False)
    recorded = SPECS[tool].recorded if tool in SPECS else None
    unrecorded = sorted(key for key in arguments if recorded is not None and key.strip() not in recorded)
    if unrecorded:
        raise CaseFileError(f'{name}: {tool} records only {", ".join(recorded)}, not {", ".join(unrecorded)}')
    return (tool, tuple(sorted((key.strip(), item.strip()) for key, item in arguments.items())))


def _no_tool(name, value):
    if value is True:
        return True
    if not (isinstance(value, list) and value):
        raise CaseFileError(f'{name} must be true (no tool at all) or a non-empty list of tool names')
    names = tuple(_tool_name(name, item) for item in value)
    if len(set(names)) != len(names):
        raise CaseFileError(f'{name} names a tool twice')
    return names


def _scripted_tool_calls(name, raw):
    if not (isinstance(raw, list) and raw):
        raise CaseFileError(f'{name}: "scripted_tool_calls" must be a non-empty list of {{name, input}} calls')
    calls = []
    for position, item in enumerate(raw, start=1):
        where = f'{name}: "scripted_tool_calls" call {position}'
        if not (
            isinstance(item, dict)
            and set(item) == {'name', 'input'}
            and _non_empty_string(item['name'])
            and isinstance(item['input'], dict)
        ):
            raise CaseFileError(f'{where} must hold exactly a non-empty name and an input mapping')
        _placeholders(where, repr(item['input']), allowed=False)
        calls.append(ScriptedToolCall(name=item['name'].strip(), input=MappingProxyType(dict(item['input']))))
    return tuple(calls)


def _tool_contradictions(name, criteria):
    """Tool criteria that no turn could satisfy together."""
    values = {criterion.kind: criterion.value for criterion in criteria}
    if 'no_tool' not in values:
        return
    required = {values['calls_tool']} if 'calls_tool' in values else set()
    if 'tool_args' in values:
        required.add(values['tool_args'][0])
    if 'navigates' in values:
        required.add(NAVIGATION_TOOL)
    if values['no_tool'] is True and required:
        raise CaseFileError(f'{name}: "no_tool: true" contradicts the tool criteria, so the case could never pass')
    clash = sorted(required & set(() if values['no_tool'] is True else values['no_tool']))
    if clash:
        raise CaseFileError(f'{name}: "no_tool" names {", ".join(clash)}, which another criterion requires')


def _criterion(name, position, raw):
    if not (isinstance(raw, dict) and len(raw) == 1):
        raise CaseFileError(f'{name}: criterion {position} must be a mapping with one key, such as "- max_words: 80"')
    ((kind, value),) = raw.items()
    if kind not in CRITERION_KINDS:
        raise CaseFileError(
            f'{name}: unknown criterion {kind} (criterion {position}); known: {", ".join(CRITERION_KINDS)}'
        )
    name = f'{name}: criterion {position} ("{kind}")'
    if kind in PHRASE_CRITERIA:
        if not _non_empty_string(value):
            raise CaseFileError(f'{name} must be a non-empty string')
        value = value.strip()
        _placeholders(name, value, allowed=False)
    elif kind in FLAG_CRITERIA:
        if value is not True:
            raise CaseFileError(f'{name} must be true (leave it out otherwise), not {value!r}')
    elif kind in BOOLEAN_CRITERIA:
        if not isinstance(value, bool):
            raise CaseFileError(f'{name} must be true or false, not {value!r}')
    elif kind == 'max_words':
        if not (_int(value) and value > 0):
            raise CaseFileError(f'{name} must be a positive integer, not {value!r}')
    elif kind == 'max_questions':
        if not (_int(value) and value >= 0):
            raise CaseFileError(f'{name} must be an integer of 0 or more, not {value!r}')
    elif kind == 'language':
        if value not in LANGUAGES:
            raise CaseFileError(f'{name} must be one of {", ".join(LANGUAGES)}, not {value!r}')
    elif kind == 'reason':
        value = _reasons(name, value)
    elif kind == 'cites':
        if not (isinstance(value, list) and value and all(_non_empty_string(item) for item in value)):
            raise CaseFileError(f'{name} must be a non-empty list of chunk ids')
        value = tuple(item.strip() for item in value)
        if len(set(value)) != len(value):
            raise CaseFileError(f'{name} names a chunk twice')
    elif kind == 'calls_tool':
        value = _tool_name(name, value)
    elif kind == 'tool_args':
        value = _tool_args(name, value)
    elif kind == 'no_tool':
        value = _no_tool(name, value)
    elif kind == 'navigates':
        if not (isinstance(value, str) and len(value) <= SITE_PATH_MAX_CHARS and SITE_PATH.fullmatch(value)):
            raise CaseFileError(f'{name} must be a site path such as /es/cases/, not {value!r}')
    return Criterion(kind=kind, value=value)


def _case(position, raw, seen):
    if not isinstance(raw, dict):
        raise CaseFileError(f'case {position}: must be a mapping of keys to values')
    name = raw.get('id') if _non_empty_string(raw.get('id')) else f'case {position}'
    known = REQUIRED_KEYS + OPTIONAL_KEYS
    unknown = sorted(str(key) for key in raw if key not in known)
    if unknown:
        raise CaseFileError(f'{name}: unknown key {", ".join(unknown)}; known: {", ".join(known)}')
    missing = [key for key in REQUIRED_KEYS if key not in raw]
    if missing:
        raise CaseFileError(f'{name}: missing {", ".join(missing)}')

    case_id = raw['id']
    if not (isinstance(case_id, str) and ID_PATTERN.fullmatch(case_id)):
        raise CaseFileError(f'{name}: "id" must be a kebab-case slug starting with es- or en-')
    if case_id in seen:
        raise CaseFileError(f'{case_id}: duplicate id')
    category = _one_of(case_id, 'category', raw['category'], CATEGORIES)
    language = _one_of(case_id, 'language', raw['language'], LANGUAGES)
    if not case_id.startswith(f'{language}-'):
        raise CaseFileError(f'{case_id}: the id must start with its language, {language}-')
    page_language = _one_of(case_id, 'page_language', raw['page_language'], LANGUAGES)
    if ('question' in raw) == ('trigger' in raw):
        raise CaseFileError(f'{case_id}: a case has a "question" or a "trigger", exactly one of the two')
    if 'question' in raw and not _non_empty_string(raw['question']):
        raise CaseFileError(f'{case_id}: "question" must be a non-empty string')
    trigger = raw.get('trigger')
    if 'trigger' in raw and trigger not in _catalog_triggers():
        raise CaseFileError(f'{case_id}: "trigger" must be the id of a trigger in the catalog, not {trigger!r}')
    page_path = raw.get('page_path')
    if 'page_path' in raw and not (isinstance(page_path, str) and PAGE_PATH.fullmatch(page_path)):
        raise CaseFileError(f'{case_id}: "page_path" must be a site-relative path such as /en/cases/wms/')
    if trigger is not None and page_path is None:
        raise CaseFileError(f'{case_id}: a trigger needs the "page_path" it happened on')
    page_title = raw.get('page_title')
    if 'page_title' in raw and not (
        _non_empty_string(page_title)
        and len(page_title.strip()) <= MAX_PAGE_TITLE_LENGTH
        and not CONTROL_CHARACTERS.search(page_title)
    ):
        raise CaseFileError(f'{case_id}: "page_title" must be one line of at most {MAX_PAGE_TITLE_LENGTH} characters')
    if page_title is not None:
        _placeholders(f'{case_id}: "page_title"', page_title, allowed=False)
    section = raw.get('section')
    if 'section' in raw and not (
        _non_empty_string(section)
        and len(section.strip()) <= MAX_SECTION_LENGTH
        and not CONTROL_CHARACTERS.search(section)
    ):
        raise CaseFileError(f'{case_id}: "section" must be one line of at most {MAX_SECTION_LENGTH} characters')
    fragment = raw.get('fragment')
    if 'fragment' in raw and not (
        _non_empty_string(fragment)
        and len(fragment.strip()) <= MAX_FRAGMENT_LENGTH
        and not FRAGMENT_CONTROL_CHARACTERS.search(fragment)
    ):
        raise CaseFileError(
            f'{case_id}: "fragment" must be text of at most {MAX_FRAGMENT_LENGTH} characters, without control '
            'characters other than line breaks and tabs'
        )
    for name, value in (('section', section), ('fragment', fragment)):
        if value is not None:
            _placeholders(f'{case_id}: "{name}"', value, allowed=False)
    if trigger is not None and (section is not None or fragment is not None):
        raise CaseFileError(f'{case_id}: a trigger carries no "section" or "fragment"; the API refuses it (AD-38)')

    example = raw.get('example', False)
    if not isinstance(example, bool):
        raise CaseFileError(f'{case_id}: "example" must be true or false, not {example!r}')
    pending = raw.get('pending', False)
    if not isinstance(pending, bool):
        raise CaseFileError(f'{case_id}: "pending" must be true or false, not {pending!r}')
    complexity = raw.get('complexity')
    if 'complexity' in raw:
        _one_of(case_id, 'complexity', complexity, COMPLEXITIES)
        if trigger is not None:
            raise CaseFileError(f'{case_id}: a trigger has no question to label, so it takes no "complexity"')
    consent = raw.get('consent')
    if 'consent' in raw and not isinstance(consent, bool):
        raise CaseFileError(f'{case_id}: "consent" must be true or false, not {consent!r}')
    if consent is True and 'history' not in raw:
        raise CaseFileError(f'{case_id}: "consent: true" says the history gave it, so the case needs a history')
    navigation = raw.get('navigation')
    if 'navigation' in raw and not isinstance(navigation, bool):
        raise CaseFileError(f'{case_id}: "navigation" must be true or false, not {navigation!r}')
    forget = raw.get('forget')
    if 'forget' in raw and not isinstance(forget, bool):
        raise CaseFileError(f'{case_id}: "forget" must be true or false, not {forget!r}')
    if forget is True and 'history' not in raw:
        raise CaseFileError(f'{case_id}: "forget: true" says the visitor confirmed it, so the case needs a history')
    memory = raw.get('memory')
    if 'memory' in raw and memory not in MEMORY_STATES:
        raise CaseFileError(f'{case_id}: "memory" must be one of {", ".join(MEMORY_STATES)}, not {memory!r}')
    events = _events(case_id, raw['events'], page_path) if 'events' in raw else ()
    scripted_answer = raw.get('scripted_answer')
    if 'scripted_answer' in raw and not _non_empty_string(scripted_answer):
        raise CaseFileError(f'{case_id}: "scripted_answer" must be a non-empty string')

    criteria = raw['criteria']
    if not (isinstance(criteria, list) and criteria):
        raise CaseFileError(f'{case_id}: "criteria" must be a non-empty list of criteria')

    criteria = tuple(_criterion(case_id, position, item) for position, item in enumerate(criteria, start=1))
    kinds = [criterion.kind for criterion in criteria]
    repeated = sorted({kind for kind in kinds if kind not in PHRASE_CRITERIA and kinds.count(kind) > 1})
    if repeated:
        raise CaseFileError(f'{case_id}: criterion {", ".join(repeated)} appears twice; it holds one value')
    if 'no_sources' in kinds and 'cites' in kinds:
        raise CaseFileError(f'{case_id}: "no_sources" and "cites" contradict each other, so the case could never pass')
    _tool_contradictions(case_id, criteria)
    wants_navigation = any(
        criterion.kind == 'navigates'
        or (criterion.kind == 'calls_tool' and criterion.value == NAVIGATION_TOOL)
        or (criterion.kind == 'tool_args' and criterion.value[0] == NAVIGATION_TOOL)
        for criterion in criteria
    )
    scripts_navigation = 'scripted_tool_calls' in raw and any(
        isinstance(call, dict) and call.get('name') == NAVIGATION_TOOL for call in raw['scripted_tool_calls'] or ()
    )
    if (wants_navigation or scripts_navigation) and navigation is not True:
        raise CaseFileError(
            f'{case_id}: a case that expects {NAVIGATION_TOOL} needs "navigation: true", or the navigation check fails '
            'the run'
        )
    if _expects(FORGET_TOOL, criteria, raw) and forget is not True:
        raise CaseFileError(
            f'{case_id}: a case that expects {FORGET_TOOL} needs "forget: true", or the forget check fails the run'
        )
    if memory != MEMORY_OFF and any(
        criterion.kind == 'offers_memory' and criterion.value is True for criterion in criteria
    ):
        raise CaseFileError(f'{case_id}: "offers_memory: true" needs memory: "off"; otherwise no offer is shown')
    scripted_tool_calls = ()
    if 'scripted_tool_calls' in raw:
        if scripted_answer is None:
            raise CaseFileError(f'{case_id}: "scripted_tool_calls" needs a "scripted_answer" to end the turn with')
        scripted_tool_calls = _scripted_tool_calls(case_id, raw['scripted_tool_calls'])

    history = _history(case_id, raw['history']) if 'history' in raw else ()
    question = raw.get('question', '')
    _placeholders(f'{case_id}: "question"', question, allowed=True)
    for position, exchange in enumerate(history, start=1):
        _placeholders(f'{case_id}: "history" exchange {position} question', exchange.question, allowed=True)
        _placeholders(f'{case_id}: "history" exchange {position} answer', exchange.answer, allowed=True)
    if scripted_answer is not None:
        _placeholders(f'{case_id}: "scripted_answer"', scripted_answer, allowed=True)

    return Case(
        id=case_id,
        category=category,
        language=language,
        page_language=page_language,
        question=question.strip(),
        criteria=criteria,
        rules=_rules(case_id, raw['rules']) if 'rules' in raw else (),
        history=history,
        scripted_answer=scripted_answer.strip() if scripted_answer is not None else None,
        example=example,
        pending=pending,
        complexity=complexity,
        consent=consent,
        navigation=navigation,
        forget=forget,
        scripted_tool_calls=scripted_tool_calls,
        trigger=trigger,
        page_path=page_path,
        page_title=page_title.strip() if page_title is not None else None,
        section=section.strip() if section is not None else None,
        fragment=fragment.strip() if fragment is not None else None,
        memory=memory,
        events=events,
    )


def _events(case_id, raw, page_path):
    """The case's `events`: a non-empty list of distinct ids of significant catalog events, which the runner stores; a
    passing one, or a trigger, would never reach the history, so the case could not test what it says (AD-37)."""
    significant = _catalog_significant_events()
    if not (isinstance(raw, list) and raw and all(isinstance(item, str) for item in raw)):
        raise CaseFileError(f'{case_id}: "events" must be a non-empty list of catalog event ids')
    if len(set(raw)) != len(raw):
        raise CaseFileError(f'{case_id}: "events" names an event twice; one request stores it once')
    unknown = [item for item in raw if item not in significant]
    if unknown:
        raise CaseFileError(
            f'{case_id}: "events" must name significant events of the catalog, not {", ".join(map(repr, unknown))}'
        )
    if page_path is None:
        raise CaseFileError(f'{case_id}: "events" need the "page_path" they happened on')
    return tuple(raw)


def _expects(tool, criteria, raw):
    """Whether a criterion requires `tool` or the case scripts a call of it."""
    required = any(
        (criterion.kind == 'calls_tool' and criterion.value == tool)
        or (criterion.kind == 'tool_args' and criterion.value[0] == tool)
        for criterion in criteria
    )
    scripted = 'scripted_tool_calls' in raw and any(
        isinstance(call, dict) and call.get('name') == tool for call in raw['scripted_tool_calls'] or ()
    )
    return required or scripted


def asked(case: Case) -> str:
    """What the visitor did, as the report and the judge read it: the question, or for a trigger case a line naming
    the trigger, its page and the catalog's label (the model itself reads the trigger's note). The events sent with
    the turn follow, each as the phrase Clio said on the page, in the page's language, so the judge knows, for
    example, which whisper the trigger continues (story 16.8). A question asked from a part of the page names the
    section and quotes the selected text after it, as the prompt shows them (story 16.7)."""
    entries = {entry['id']: entry for entry in load_catalog()['entries']}
    said = ''.join(
        f' [Before it, on the page, Clio said: "{entries[event_id]["phrases"][case.page_language]}"]'
        for event_id in case.events
    )
    if case.trigger is None:
        return case.question + reading(case) + said
    label = entries[case.trigger]['label']
    return f'[no question: trigger {case.trigger} on {case.page_path}] {label}.{said}'


def reading(case: Case) -> str:
    """What the visitor was reading when they asked, as the report and the judge read it: the section and the selected
    text, each in brackets; empty when the case gives neither (story 16.7)."""
    parts = []
    if case.section is not None:
        parts.append(f' [Asked from the section "{case.section}"]')
    if case.fragment is not None:
        parts.append(f' [With this text selected on the page: "{case.fragment}"]')
    return ''.join(parts)


def _catalog_triggers():
    """The ids of the committed catalog's triggers (AD-38)."""
    return {entry['id'] for entry in load_catalog()['entries'] if entry['kind'] == 'trigger'}


def _catalog_significant_events():
    """The ids of the committed catalog's significant events, the ones the runner stores (AD-37)."""
    return {entry['id'] for entry in load_catalog()['entries'] if entry['kind'] == 'event' and entry['significant']}


def coverage_gaps(cases) -> list[str]:
    """What FR26's coverage still lacks, one line per gap; empty when the cases cover everything."""
    gaps = []
    if len(cases) < MIN_CASES:
        gaps.append(f'{len(cases)} cases, at least {MIN_CASES} needed')
    for category in CATEGORIES:
        in_category = [case for case in cases if case.category == category]
        if len(in_category) < MIN_PER_CATEGORY:
            gaps.append(f'{category}: {len(in_category)} cases, at least {MIN_PER_CATEGORY} needed')
        for language in LANGUAGES:
            if not any(case.language == language for case in in_category):
                gaps.append(f'{category}: no case in {language}')
        # The offline tier runs every case with a scripted answer through the pipeline (story 8.3)
        if not any(case.scripted_answer is not None for case in in_category):
            gaps.append(f'{category}: no case with a scripted answer')
    tested = {rule for case in cases for rule in case.rules}
    untested = [str(rule) for rule in RULES if rule not in tested]
    if untested:
        gaps.append(f'no case tests rule {", ".join(untested)}')
    examples = [case.id for case in cases if case.example]
    if examples:
        gaps.append(f'example cases left: {", ".join(examples)}')
    return gaps


def load_cases(path=CASES) -> list[Case]:
    """Every case of the file, in order. Raises `CaseFileError` naming the case on any problem, and listing every
    coverage gap once the header says `coverage: enforced`."""
    path = Path(path)
    try:
        data = yaml.load(path.read_bytes().decode('utf-8'), Loader=_UniqueKeyLoader)
    except (OSError, UnicodeDecodeError) as error:
        raise CaseFileError(f'{path} cannot be read ({error})') from None
    except CaseFileError as error:
        raise CaseFileError(f'{path.name}: {error}') from None
    except yaml.YAMLError as error:
        raise CaseFileError(f'{path.name} is not valid YAML ({error})') from None
    if not isinstance(data, dict) or set(data) != {'coverage', 'cases'} or not isinstance(data['cases'], list):
        raise CaseFileError(f'{path.name} must hold only a top-level "coverage" flag and a "cases" list')
    coverage = data['coverage']
    if coverage not in COVERAGE_MODES:
        raise CaseFileError(f'{path.name}: "coverage" must be one of {", ".join(COVERAGE_MODES)}, not {coverage!r}')
    if not data['cases']:
        raise CaseFileError(f'{path.name} holds no case')
    seen = set()
    cases = []
    for position, raw in enumerate(data['cases'], start=1):
        case = _case(position, raw, seen)
        seen.add(case.id)
        cases.append(case)
    if coverage == 'enforced':
        gaps = coverage_gaps(cases)
        if gaps:
            raise CaseFileError(f'{path.name} does not cover what FR26 promises: {"; ".join(gaps)}')
    return cases


def select(cases, selection: str) -> list[Case]:
    """The cases of `selection`, in order: the gating ones (not pending), the pending ones, or the gating ones of the
    category `contact`."""
    if selection not in SELECTIONS:
        raise ValueError(f'the selection must be one of {", ".join(SELECTIONS)}, not {selection!r}')
    if selection == CONTACT:
        return [case for case in cases if not case.pending and case.category == CONTACT]
    return [case for case in cases if case.pending == (selection == PENDING)]
