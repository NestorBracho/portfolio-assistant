"""Reads the retrieval set, `evals/retrieval.yaml`: the labelled questions `evaluate_retrieval` scores search on
(FR24, ADR 8; story 5.3), and phase 3's evaluation runner reuses.

The format is documented in the file's header. The loader checks only the shape: whether every expected id is one the
chunking produces is a test (`tests/test_retrieval_set.py`), so the check runs offline in CI.
"""

import re
from dataclasses import dataclass
from pathlib import Path

import yaml

RETRIEVAL_SET = Path(__file__).resolve().parent.parent.parent / 'evals' / 'retrieval.yaml'

LANGUAGES = ('es', 'en')
REQUIRED_KEYS = ('id', 'question', 'language', 'expected')
# Reserved for phase 3's runner: accepted and ignored for now
PHASE_3_KEYS = ('category', 'criteria')
ID_PATTERN = re.compile(r'(es|en)-[a-z0-9]+(-[a-z0-9]+)*')


class RetrievalSetError(ValueError):
    """The retrieval set cannot be read; the message names the case and the problem."""


@dataclass(frozen=True)
class Case:
    """One labelled question. An empty `expected` means the knowledge base cannot answer it."""

    id: str
    question: str
    language: str
    expected: tuple[str, ...]

    @property
    def answerable(self):
        return bool(self.expected)


def _non_empty_string(value):
    return isinstance(value, str) and bool(value.strip())


def _case(position, raw, seen):
    if not isinstance(raw, dict):
        raise RetrievalSetError(f'case {position}: must be a mapping of keys to values')
    name = raw.get('id') if _non_empty_string(raw.get('id')) else f'case {position}'
    unknown = sorted(str(key) for key in raw if key not in REQUIRED_KEYS + PHASE_3_KEYS)
    if unknown:
        raise RetrievalSetError(
            f'{name}: unknown key {", ".join(unknown)}; known: {", ".join(REQUIRED_KEYS + PHASE_3_KEYS)}'
        )
    missing = [key for key in REQUIRED_KEYS if key not in raw]
    if missing:
        raise RetrievalSetError(f'{name}: missing {", ".join(missing)}')
    case_id, question, language, expected = (raw[key] for key in REQUIRED_KEYS)
    if not (isinstance(case_id, str) and ID_PATTERN.fullmatch(case_id)):
        raise RetrievalSetError(f'{name}: "id" must be a kebab-case slug starting with es- or en-')
    if case_id in seen:
        raise RetrievalSetError(f'{case_id}: duplicate id')
    if not _non_empty_string(question):
        raise RetrievalSetError(f'{case_id}: "question" must be a non-empty string')
    if language not in LANGUAGES:
        raise RetrievalSetError(f'{case_id}: "language" must be one of {", ".join(LANGUAGES)}, not {language!r}')
    if not case_id.startswith(f'{language}-'):
        raise RetrievalSetError(f'{case_id}: the id must start with its language, {language}-')
    if not (isinstance(expected, list) and all(_non_empty_string(item) for item in expected)):
        raise RetrievalSetError(f'{case_id}: "expected" must be a list of chunk ids, [] when unanswerable')
    if len(set(expected)) != len(expected):
        raise RetrievalSetError(f'{case_id}: "expected" names a chunk twice')
    return Case(id=case_id, question=question.strip(), language=language, expected=tuple(expected))


def load_cases(path=RETRIEVAL_SET) -> list[Case]:
    """Every case of the file, in order. Raises `RetrievalSetError` naming the case on any problem."""
    path = Path(path)
    try:
        data = yaml.safe_load(path.read_bytes().decode('utf-8'))
    except (OSError, UnicodeDecodeError) as error:
        raise RetrievalSetError(f'{path} cannot be read ({error})') from None
    except yaml.YAMLError as error:
        raise RetrievalSetError(f'{path.name} is not valid YAML ({error})') from None
    if not isinstance(data, dict) or set(data) != {'cases'} or not isinstance(data['cases'], list):
        raise RetrievalSetError(f'{path.name} must hold only a top-level "cases" list')
    if not data['cases']:
        raise RetrievalSetError(f'{path.name} holds no case')
    seen = set()
    cases = []
    for position, raw in enumerate(data['cases'], start=1):
        case = _case(position, raw, seen)
        seen.add(case.id)
        cases.append(case)
    return cases
