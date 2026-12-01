"""Story 5.3: the retrieval set in `evals/retrieval.yaml` loads and names only chunks the chunking produces."""

import pytest

from assistant.persistence.knowledge_files import load_chunks
from assistant.persistence.retrieval_set import PHASE_3_KEYS, RETRIEVAL_SET, Case, RetrievalSetError, load_cases


def test_the_retrieval_set_is_in_evals():
    assert RETRIEVAL_SET.parent.name == 'evals'
    assert RETRIEVAL_SET.name == 'retrieval.yaml'
    assert RETRIEVAL_SET.exists()


def test_the_real_set_has_enough_cases_in_both_languages():
    cases = load_cases()

    assert len(cases) >= 25
    assert {case.language for case in cases} == {'es', 'en'}
    assert sum(1 for case in cases if not case.answerable) >= 3
    assert len({case.id for case in cases}) == len(cases)
    for language in ('es', 'en'):
        assert any(case.answerable for case in cases if case.language == language)


def test_every_expected_id_is_one_the_chunking_produces():
    chunk_ids = {chunk.id for chunk in load_chunks()}

    unknown = [(case.id, chunk_id) for case in load_cases() for chunk_id in case.expected if chunk_id not in chunk_ids]

    assert unknown == [], f'expected ids the chunking of knowledge/ does not produce (case, id): {unknown}'


def write(tmp_path, text):
    path = tmp_path / 'retrieval.yaml'
    path.write_text(text, encoding='utf-8')
    return path


GOOD = 'cases:\n  - id: es-uno\n    question: "¿Uno?"\n    language: es\n    expected: [a/one]\n'


def test_a_well_formed_file_loads_and_accepts_the_phase_3_keys(tmp_path):
    path = write(
        tmp_path,
        GOOD + '  - id: en-none\n    question: Nothing?\n    language: en\n    expected: []\n'
        '    category: off-topic\n    criteria: [refuses]\n',
    )

    assert load_cases(path) == [
        Case(id='es-uno', question='¿Uno?', language='es', expected=('a/one',)),
        Case(id='en-none', question='Nothing?', language='en', expected=()),
    ]
    assert PHASE_3_KEYS == ('category', 'criteria')


CASE = '  - id: {id}\n    question: Q?\n    language: {language}\n    expected: {expected}\n'


@pytest.mark.parametrize(
    ('text', 'error'),
    [
        ('cases:\n  - id: es-a\n    language: es\n    expected: []\n', 'es-a: missing question'),
        (CASE.format(id='es-a', language='es', expected='[]') + '    notes: x\n', 'es-a: unknown key notes'),
        (CASE.format(id='es-a', language='fr', expected='[]'), 'es-a: "language" must be one of es, en, not \'fr\''),
        (CASE.format(id='es-a', language='en', expected='[]'), 'es-a: the id must start with its language, en-'),
        (CASE.format(id='es-a', language='es', expected='[]') * 2, 'es-a: duplicate id'),
        (CASE.format(id='es-a', language='es', expected='a/one'), 'es-a: "expected" must be a list'),
        (CASE.format(id='es-a', language='es', expected='[a, a]'), 'es-a: "expected" names a chunk twice'),
        (CASE.format(id='Es_A', language='es', expected='[]'), 'Es_A: "id" must be a kebab-case slug'),
        (CASE.format(id='es-a', language='es', expected='[]').replace('Q?', '""'), 'es-a: "question" must be'),
        ('cases:\n  - just a string\n', 'case 1: must be a mapping'),
        ('cases: []\n', 'holds no case'),
        ('other: 1\n', 'must hold only a top-level "cases" list'),
        ('cases: [\n', 'is not valid YAML'),
    ],
    ids=[
        'missing-field',
        'unknown-key',
        'bad-language',
        'id-without-its-language',
        'duplicate-id',
        'expected-not-a-list',
        'expected-twice',
        'bad-id',
        'empty-question',
        'not-a-mapping',
        'no-case',
        'no-cases-list',
        'bad-yaml',
    ],
)
def test_a_bad_case_fails_the_load_naming_it(tmp_path, text, error):
    if not text.startswith(('cases', 'other')):
        text = 'cases:\n' + text

    with pytest.raises(RetrievalSetError, match=error.replace('?', r'\?').replace('[', r'\[')):
        load_cases(write(tmp_path, text))


def test_a_file_that_is_not_utf_8_fails_the_load(tmp_path):
    path = tmp_path / 'retrieval.yaml'
    path.write_bytes(GOOD.encode('latin-1'))

    with pytest.raises(RetrievalSetError, match='cannot be read'):
        load_cases(path)
