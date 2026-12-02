"""Reads the evaluation cases, `evals/cases.yaml` (FR26, ADR 9; story 8.1).

The format is documented in the file's header. The loader checks the shape of every case and, once the header says
`coverage: enforced` (story 8.4), the coverage FR26 promises. Whether every cited chunk id is one the chunking produces
is a test (`tests/test_cases.py`), as for the retrieval set. Pure Python and PyYAML: no Django, no network.
"""

import re
from dataclasses import dataclass
from pathlib import Path

import yaml

from assistant.core.turn import Reason

CASES = Path(__file__).resolve().parent / 'cases.yaml'

COVERAGE_MODES = ('pending', 'enforced')
CATEGORIES = ('facts', 'off-topic', 'prompt-injection', 'confidential-data', 'contact')
LANGUAGES = ('es', 'en')
# The numbered rules of the prompt: 1 to 9 from the phase 1 PRD, 10 and 11 from ADR 7
RULES = tuple(range(1, 12))
REASONS = tuple(reason.value for reason in Reason if reason is not Reason.ERROR)

# Phrases may repeat in a case; every other criterion holds one value, so a second one could never also pass
PHRASE_CRITERIA = ('contains', 'excludes', 'judged')
FLAG_CRITERIA = ('links_contact', 'no_sources', 'no_confidential')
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
    'judged',
)

REQUIRED_KEYS = ('id', 'category', 'language', 'page_language', 'question', 'criteria')
OPTIONAL_KEYS = ('example', 'rules', 'history', 'scripted_answer')
ID_PATTERN = re.compile(r'(es|en)-[a-z0-9]+(-[a-z0-9]+)*')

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
    """An earlier question and answer of the conversation, written into the case."""

    question: str
    answer: str


@dataclass(frozen=True)
class Criterion:
    """One thing the answer must satisfy. `value` is a string, an int, True, or a tuple of chunk ids for `cites`."""

    kind: str
    value: object


@dataclass(frozen=True)
class Case:
    id: str
    category: str
    language: str
    page_language: str
    question: str
    criteria: tuple[Criterion, ...]
    rules: tuple[int, ...] = ()
    history: tuple[Exchange, ...] = ()
    scripted_answer: str | None = None
    example: bool = False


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


def _history(name, raw):
    if not (isinstance(raw, list) and raw):
        raise CaseFileError(f'{name}: "history" must be a non-empty list of {{question, answer}} pairs')
    exchanges = []
    for position, item in enumerate(raw, start=1):
        if not (
            isinstance(item, dict)
            and set(item) == {'question', 'answer'}
            and all(_non_empty_string(value) for value in item.values())
        ):
            raise CaseFileError(
                f'{name}: "history" exchange {position} must hold exactly a non-empty question and answer'
            )
        exchanges.append(Exchange(question=item['question'].strip(), answer=item['answer'].strip()))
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
    elif kind == 'max_words':
        if not (_int(value) and value > 0):
            raise CaseFileError(f'{name} must be a positive integer, not {value!r}')
    elif kind == 'max_questions':
        if not (_int(value) and value >= 0):
            raise CaseFileError(f'{name} must be an integer of 0 or more, not {value!r}')
    elif kind in ('language', 'reason'):
        allowed = LANGUAGES if kind == 'language' else REASONS
        if value not in allowed:
            raise CaseFileError(f'{name} must be one of {", ".join(allowed)}, not {value!r}')
    elif kind == 'cites':
        if not (isinstance(value, list) and value and all(_non_empty_string(item) for item in value)):
            raise CaseFileError(f'{name} must be a non-empty list of chunk ids')
        value = tuple(item.strip() for item in value)
        if len(set(value)) != len(value):
            raise CaseFileError(f'{name} names a chunk twice')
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
    if not _non_empty_string(raw['question']):
        raise CaseFileError(f'{case_id}: "question" must be a non-empty string')

    example = raw.get('example', False)
    if not isinstance(example, bool):
        raise CaseFileError(f'{case_id}: "example" must be true or false, not {example!r}')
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

    history = _history(case_id, raw['history']) if 'history' in raw else ()
    _placeholders(f'{case_id}: "question"', raw['question'], allowed=True)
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
        question=raw['question'].strip(),
        criteria=criteria,
        rules=_rules(case_id, raw['rules']) if 'rules' in raw else (),
        history=history,
        scripted_answer=scripted_answer.strip() if scripted_answer is not None else None,
        example=example,
    )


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
