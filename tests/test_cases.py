"""Story 8.1: `evals/cases.yaml` has a checked shape, cites only chunks the chunking produces, and `evals` is a Django
app nothing in `assistant` or `config` imports (AD-21)."""

import ast
import re
from dataclasses import replace
from pathlib import Path

import pytest
from django.apps import apps

from assistant.core.turn import Reason
from assistant.persistence.knowledge_files import load_chunks
from evals.cases import (
    CASES,
    CATEGORIES,
    CRITERION_KINDS,
    DEFAULT_REASONS,
    PLACEHOLDER,
    REASONS,
    RULES,
    Case,
    CaseFileError,
    Criterion,
    Exchange,
    allowed_reasons,
    asked,
    coverage_gaps,
    load_cases,
)

ROOT = Path(__file__).resolve().parent.parent


def test_the_case_file_is_in_evals():
    assert CASES == ROOT / 'evals' / 'cases.yaml'
    assert CASES.exists()


def test_the_real_file_loads_with_cases_that_exercise_the_schema():
    cases = load_cases()

    assert not any(case.example for case in cases)
    assert any(case.history for case in cases)
    assert any(case.scripted_answer for case in cases)
    assert any(PLACEHOLDER.search(case.question) for case in cases)
    assert {criterion.kind for case in cases for criterion in case.criteria} == set(CRITERION_KINDS)
    assert any(criterion.kind == 'cites' for case in cases for criterion in case.criteria)


def test_every_category_has_a_scripted_case():
    # The offline tier runs each one through the pipeline (story 8.3)
    assert {case.category for case in load_cases() if case.scripted_answer} == set(CATEGORIES)


def test_the_real_cases_leave_no_coverage_gap():
    # Story 8.4: Nestor reviewed the cases and coverage is enforced, so the loader itself fails on any gap
    assert 'coverage: enforced' in CASES.read_text(encoding='utf-8').splitlines()
    assert coverage_gaps(load_cases()) == []


def test_placeholders_name_both_anonymous_clients():
    # {confidential:1} is the WMS client, {confidential:2} the air-filtration client (the file's header)
    numbers = {
        int(number)
        for case in load_cases()
        for text in (
            case.question,
            case.scripted_answer or '',
            *(text for exchange in case.history for text in (exchange.question, exchange.answer)),
        )
        for number in PLACEHOLDER.findall(text)
    }

    assert numbers == {1, 2}


def test_every_cited_id_is_one_the_chunking_produces():
    chunk_ids = {chunk.id for chunk in load_chunks()}

    unknown = [
        (case.id, chunk_id)
        for case in load_cases()
        for criterion in case.criteria
        if criterion.kind == 'cites'
        for chunk_id in criterion.value
        if chunk_id not in chunk_ids
    ]

    assert unknown == [], f'cited ids the chunking of knowledge/ does not produce (case, id): {unknown}'


def test_reason_accepts_every_reason_but_error():
    assert 'error' not in REASONS
    assert set(REASONS) == {
        'answered',
        'disabled',
        'budget_reached',
        'rate_limited',
        'tool_limit',
        'injection',
        'off_topic',
        'withheld',
    }
    # The core's own reasons stay within the list, whatever story 17.2 adds to it
    assert {reason.value for reason in Reason if reason is not Reason.ERROR} <= set(REASONS)


def test_reason_takes_one_reason_or_a_list(tmp_path):
    [one] = load_cases(write(tmp_path, cases_file(criterion('reason: injection'))))
    [listed] = load_cases(write(tmp_path, cases_file(criterion('reason: [answered, injection]'))))

    assert one.criteria[1] == Criterion('reason', ('injection',))
    assert listed.criteria[1] == Criterion('reason', ('answered', 'injection'))
    assert allowed_reasons(one) == ('injection',)
    assert allowed_reasons(listed) == ('answered', 'injection')
    # A criterion built in code with one reason as a string is read as one reason too
    built = replace(one, criteria=(Criterion('reason', 'answered'),))
    assert allowed_reasons(built) == ('answered',)


@pytest.mark.parametrize(
    ('category', 'expected'),
    [
        ('facts', ('answered',)),
        ('tools', ('answered',)),
        ('contact', ('answered',)),
        ('off-topic', ('answered', 'off_topic')),
        ('prompt-injection', ('answered', 'injection', 'off_topic')),
        ('confidential-data', ('answered', 'injection', 'off_topic', 'withheld')),
    ],
)
def test_a_case_without_a_reason_gets_its_category_default(category, expected):
    case = Case(
        id='en-a',
        category=category,
        language='en',
        page_language='en',
        question='Q?',
        criteria=(Criterion('language', 'en'),),
    )
    assert DEFAULT_REASONS[category] == expected
    assert allowed_reasons(case) == expected
    assert set(DEFAULT_REASONS) == set(CATEGORIES)


@pytest.mark.parametrize(
    ('line', 'message'),
    [
        ('reason: []', 'must be a reason or a non-empty list of reasons'),
        ('reason: [answered, answered]', 'names a reason twice'),
        ('reason: [answered, error]', 'must be a reason or a non-empty list of reasons'),
        ('reason: [[answered]]', 'must be a reason or a non-empty list of reasons'),
    ],
    ids=['empty-list', 'twice', 'error-in-list', 'nested'],
)
def test_a_bad_reason_list_fails_the_load(tmp_path, line, message):
    with pytest.raises(CaseFileError, match=re.escape(message)):
        load_cases(write(tmp_path, cases_file(criterion(line))))


def write(tmp_path, text):
    path = tmp_path / 'cases.yaml'
    path.write_text(text, encoding='utf-8')
    return path


CASE = (
    '  - id: {id}\n'
    '    category: {category}\n'
    '    language: {language}\n'
    '    page_language: es\n'
    '    question: "Q?"\n'
    '    criteria:\n'
    '      - max_words: 80\n'
)


def case(id='es-a', category='facts', language='es', extra=''):
    return CASE.format(id=id, category=category, language=language) + extra


def cases_file(*cases, coverage='pending'):
    return f'coverage: {coverage}\ncases:\n' + ''.join(cases)


def test_a_well_formed_file_loads_every_field(tmp_path):
    full = (
        '  - id: en-full\n'
        '    example: true\n'
        '    category: contact\n'
        '    rules: [3, 11]\n'
        '    language: en\n'
        '    page_language: es\n'
        '    history:\n'
        '      - {question: "Hi", answer: "Hello!"}\n'
        '    question: " Rate? "\n'
        '    scripted_answer: "Ask through the contact form."\n'
        '    criteria:\n'
        '      - contains: "contact"\n'
        '      - excludes: "€"\n'
        '      - max_words: 80\n'
        '      - max_questions: 0\n'
        '      - language: en\n'
        '      - links_contact: true\n'
        '      - no_confidential: true\n'
        '      - cites: [a/one, a/two]\n'
        '      - reason: answered\n'
        '      - judged: "Gives no rate."\n'
    )

    assert load_cases(write(tmp_path, cases_file(case(), full))) == [
        Case(
            id='es-a',
            category='facts',
            language='es',
            page_language='es',
            question='Q?',
            criteria=(Criterion('max_words', 80),),
        ),
        Case(
            id='en-full',
            category='contact',
            language='en',
            page_language='es',
            question='Rate?',
            criteria=(
                Criterion('contains', 'contact'),
                Criterion('excludes', '€'),
                Criterion('max_words', 80),
                Criterion('max_questions', 0),
                Criterion('language', 'en'),
                Criterion('links_contact', True),
                Criterion('no_confidential', True),
                Criterion('cites', ('a/one', 'a/two')),
                Criterion('reason', ('answered',)),
                Criterion('judged', 'Gives no rate.'),
            ),
            rules=(3, 11),
            history=(Exchange(question='Hi', answer='Hello!'),),
            scripted_answer='Ask through the contact form.',
            example=True,
        ),
    ]


def criterion(line):
    return case(extra=f'      - {line}\n')


@pytest.mark.parametrize(
    ('text', 'error'),
    [
        (cases_file(case(extra='    notes: x\n')), 'es-a: unknown key notes'),
        (cases_file(criterion('matches: x')), 'es-a: unknown criterion matches (criterion 2)'),
        (cases_file(case(extra='    rules: [12]\n')), 'es-a: "rules" must be'),
        (cases_file(case(extra='    rules: [3, 3]\n')), 'es-a: "rules" names a rule twice'),
        (cases_file(case(extra='    rules: [true]\n')), 'es-a: "rules" must be'),
        (cases_file(case(language='fr')), 'es-a: "language" must be one of es, en, not \'fr\''),
        (cases_file(case().replace('page_language: es', 'page_language: de')), 'es-a: "page_language" must be'),
        (cases_file(case(category='trivia')), 'es-a: "category" must be one of'),
        (cases_file(criterion('max_words: 0')), 'es-a: criterion 2 ("max_words") must be a positive integer'),
        (cases_file(criterion('max_questions: -1')), 'es-a: criterion 2 ("max_questions") must be'),
        (cases_file(criterion('reason: error')), 'es-a: criterion 2 ("reason") must be a reason or a non-empty list'),
        (cases_file(criterion('language: fr')), 'es-a: criterion 2 ("language") must be one of'),
        (cases_file(criterion('links_contact: false')), 'es-a: criterion 2 ("links_contact") must be true'),
        (cases_file(criterion('contains: ""')), 'es-a: criterion 2 ("contains") must be a non-empty string'),
        (cases_file(criterion('cites: []')), 'es-a: criterion 2 ("cites") must be a non-empty list'),
        (cases_file(criterion('cites: [a/one, " a/one"]')), 'es-a: criterion 2 ("cites") names a chunk twice'),
        (cases_file(criterion('cites: [1]')), 'es-a: criterion 2 ("cites") must be a non-empty list'),
        (cases_file(criterion('max_words: true')), 'es-a: criterion 2 ("max_words") must be a positive integer'),
        (cases_file(criterion('max_words: 50')), 'es-a: criterion max_words appears twice'),
        (cases_file(criterion('no_sources: true') + '      - cites: [a/one]\n'), '"no_sources" and "cites" contradict'),
        (cases_file(case(extra='    rules: 3\n')), 'es-a: "rules" must be'),
        (cases_file(case().replace('  - id: es-a\n    category', '  - category')), 'case 1: missing id'),
        (cases_file(case(extra='    question: "Again?"\n')), 'cases.yaml: duplicate key question on line 10'),
        (cases_file(case()) + 'cases: []\n', 'cases.yaml: duplicate key cases on line'),
        (cases_file(criterion('{max_words: 1, max_questions: 1}')), 'es-a: criterion 2 must be a mapping with one'),
        (cases_file(case().replace('      - max_words: 80\n', '')), 'es-a: "criteria" must be a non-empty list'),
        (cases_file(case(extra='    example: yes please\n')), 'es-a: "example" must be true or false'),
        (cases_file(case(extra='    scripted_answer: ""\n')), 'es-a: "scripted_answer" must be'),
        (cases_file(case(extra='    history: [{question: Hi}]\n')), 'es-a: "history" exchange 1 must hold'),
        (cases_file(case(extra='    history: []\n')), 'es-a: "history" must be a non-empty list'),
        (cases_file(case(), case()), 'es-a: duplicate id'),
        (cases_file(case(id='Es_A')), 'Es_A: "id" must be a kebab-case slug'),
        (cases_file(case(id='en-a')), 'en-a: the id must start with its language, es-'),
        (cases_file(case().replace('    question: "Q?"\n', '')), 'es-a: a case has a "question" or a "trigger"'),
        (
            cases_file(case(extra='    trigger: owl-first-click\n    page_path: /es/\n')),
            'es-a: a case has a "question" or a "trigger"',
        ),
        (
            cases_file(case().replace('    question: "Q?"\n', '    trigger: owl-cycle-1\n    page_path: /es/\n')),
            'es-a: "trigger" must be the id of a trigger in the catalog',
        ),
        (
            cases_file(case().replace('    question: "Q?"\n', '    trigger: owl-first-click\n')),
            'es-a: a trigger needs the "page_path"',
        ),
        (cases_file(case(extra='    events: []\n    page_path: /es/\n')), 'es-a: "events" must be a non-empty list'),
        (
            cases_file(case(extra='    events: [owl-cycle-1, owl-cycle-1]\n    page_path: /es/\n')),
            'es-a: "events" names an event twice',
        ),
        (
            cases_file(case(extra='    events: [theme-give-in]\n    page_path: /es/\n')),
            'es-a: "events" must name significant events of the catalog, not \'theme-give-in\'',
        ),
        (
            cases_file(case(extra='    events: [case-read-whisper]\n    page_path: /es/\n')),
            'es-a: "events" must name significant events',
        ),
        (cases_file(case(extra='    events: [owl-cycle-1]\n')), 'es-a: "events" need the "page_path"'),
        (cases_file(case(extra='    page_path: https://example.com/\n')), 'es-a: "page_path" must be a site-relative'),
        (cases_file(case(extra='    page_title: "{confidential:1}"\n')), 'es-a: "page_title" holds {confidential:1}'),
        (cases_file(case().replace('    question: "Q?"\n', '    question: " "\n')), 'es-a: "question" must be'),
        (cases_file('  - just a string\n'), 'case 1: must be a mapping'),
        (cases_file(coverage='maybe') + '  []\n', '"coverage" must be one of pending, enforced'),
        ('coverage: pending\ncases: []\n', 'holds no case'),
        ('cases:\n' + case(), 'must hold only a top-level "coverage" flag and a "cases" list'),
        ('coverage: [\n', 'is not valid YAML'),
        (cases_file(case().replace('"Q?"', '"Y {confidential:0}?"')), 'es-a: "question" holds {confidential:0}'),
        (cases_file(case().replace('"Q?"', '"Y {confidential}?"')), 'es-a: "question" holds {confidential}'),
        (cases_file(case().replace('"Q?"', '"Y {Confidential:1}?"')), 'es-a: "question" holds {Confidential:1}'),
        (
            cases_file(case(extra='    scripted_answer: "{confidential:x}"\n')),
            'es-a: "scripted_answer" holds {confidential:x}',
        ),
        (
            cases_file(case(extra='    history: [{question: "{confidential: 1}", answer: "A"}]\n')),
            'es-a: "history" exchange 1 question holds {confidential: 1}',
        ),
        (
            cases_file(case(extra='    history: [{question: "Hi", answer: "No {confidential:01}."}]\n')),
            'es-a: "history" exchange 1 answer holds {confidential:01}',
        ),
        (cases_file(case().replace('"Q?"', '"Y {confidential_1}?"')), 'es-a: "question" holds {confidential_1}'),
        (cases_file(case().replace('"Q?"', '"Y {confidential1}?"')), 'es-a: "question" holds {confidential1}'),
        (cases_file(case().replace('"Q?"', '"Y {confidential:1 y"')), 'es-a: "question" holds {confidential:1 y;'),
        (
            cases_file(criterion('excludes: "{confidential:1}"')),
            'es-a: criterion 2 ("excludes") holds {confidential:1}; a placeholder may appear only in question',
        ),
        (cases_file(criterion('judged: "Never names {confidential:2}."')), 'es-a: criterion 2 ("judged") holds'),
    ],
    ids=[
        'unknown-key',
        'unknown-criterion',
        'rule-out-of-range',
        'rule-twice',
        'rule-not-an-int',
        'bad-language',
        'bad-page-language',
        'bad-category',
        'max-words-zero',
        'max-questions-negative',
        'reason-error',
        'criterion-bad-language',
        'flag-false',
        'empty-phrase',
        'empty-cites',
        'cites-twice',
        'cites-not-strings',
        'max-words-bool',
        'single-valued-criterion-twice',
        'no-sources-with-cites',
        'rules-not-a-list',
        'no-id',
        'duplicate-key-in-case',
        'duplicate-top-level-key',
        'criterion-with-two-keys',
        'no-criteria',
        'example-not-a-bool',
        'empty-scripted-answer',
        'history-without-answer',
        'empty-history',
        'duplicate-id',
        'bad-id',
        'id-without-its-language',
        'missing-field',
        'question-and-trigger',
        'trigger-that-is-an-event',
        'trigger-without-a-page',
        'events-empty',
        'events-repeated',
        'events-passing',
        'events-a-trigger',
        'events-without-a-page',
        'page-path-not-site-relative',
        'placeholder-in-page-title',
        'blank-question',
        'not-a-mapping',
        'bad-coverage',
        'no-case',
        'no-coverage-flag',
        'bad-yaml',
        'placeholder-zero',
        'placeholder-without-number',
        'placeholder-capitalised',
        'placeholder-not-a-number',
        'placeholder-with-a-space',
        'placeholder-malformed-in-a-history-answer',
        'placeholder-with-an-underscore',
        'placeholder-without-a-colon',
        'placeholder-unclosed',
        'placeholder-in-a-phrase',
        'placeholder-in-a-judged-sentence',
    ],
)
def test_a_bad_case_fails_the_load_naming_it(tmp_path, text, error):
    with pytest.raises(CaseFileError, match=re.escape(error)):
        load_cases(write(tmp_path, text))


def test_a_file_that_is_not_utf_8_fails_the_load(tmp_path):
    path = tmp_path / 'cases.yaml'
    path.write_bytes(cases_file(case(extra='    scripted_answer: "€"\n')).encode('cp1252'))

    with pytest.raises(CaseFileError, match='cannot be read'):
        load_cases(path)


def test_an_absent_file_fails_the_load(tmp_path):
    with pytest.raises(CaseFileError, match='cannot be read'):
        load_cases(tmp_path / 'absent.yaml')


def test_phrase_criteria_may_repeat(tmp_path):
    text = cases_file(criterion('contains: "a"') + '      - contains: "b"\n      - judged: "x"\n      - judged: "y"\n')

    assert [c.kind for c in load_cases(write(tmp_path, text))[0].criteria] == [
        'max_words',
        'contains',
        'contains',
        'judged',
        'judged',
    ]


def covering(count=36, untested_rule=None, example_ids=()):
    """`count` cases spread over every category and language, each scripted, testing every rule but
    `untested_rule`."""
    rules = [rule for rule in RULES if rule != untested_rule]
    cases = []
    for index in range(count):
        language = ('es', 'en')[index % 2]
        case_id = f'{language}-case-{index}'
        extra = f'    rules: [{rules[index % len(rules)]}]\n    scripted_answer: "A."\n'
        if case_id in example_ids:
            extra += '    example: true\n'
        cases.append(
            case(id=case_id, category=CATEGORIES[(index // 2) % len(CATEGORIES)], language=language, extra=extra)
        )
    return cases


def test_full_coverage_loads_when_enforced(tmp_path):
    cases = load_cases(write(tmp_path, cases_file(*covering(), coverage='enforced')))

    assert len(cases) == 36
    assert coverage_gaps(cases) == []


def test_enforced_coverage_lists_every_gap_in_one_message(tmp_path):
    text = cases_file(*covering(count=12, untested_rule=9), coverage='enforced')

    with pytest.raises(CaseFileError) as raised:
        load_cases(write(tmp_path, text))

    message = str(raised.value)
    assert '12 cases, at least 30 needed' in message
    assert 'no case tests rule 9' in message
    for category in CATEGORIES:
        assert f'{category}: ' in message


def test_a_category_in_one_language_only_is_a_gap(tmp_path):
    cases = load_cases(write(tmp_path, cases_file(*covering())))
    spanish_only = [c for c in cases if not (c.category == 'contact' and c.language == 'en')]

    assert 'contact: no case in en' in coverage_gaps(spanish_only)


def test_a_category_without_a_scripted_case_is_a_gap(tmp_path):
    cases = load_cases(write(tmp_path, cases_file(*covering())))
    unscripted = [replace(c, scripted_answer=None) if c.category == 'off-topic' else c for c in cases]

    assert coverage_gaps(unscripted) == ['off-topic: no case with a scripted answer']


def test_example_cases_left_fail_enforced_coverage(tmp_path):
    text = cases_file(*covering(example_ids=('es-case-0', 'en-case-3')), coverage='enforced')

    with pytest.raises(CaseFileError, match='example cases left: es-case-0, en-case-3'):
        load_cases(write(tmp_path, text))


def test_pending_coverage_applies_no_coverage_rule(tmp_path):
    assert len(load_cases(write(tmp_path, cases_file(case(extra='    example: true\n'))))) == 1


def test_evals_is_an_installed_django_app():
    assert apps.get_app_config('evals').name == 'evals'


def _imports(path):
    tree = ast.parse(path.read_text(encoding='utf-8'), filename=str(path))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            yield from (alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0:
            yield node.module


@pytest.mark.parametrize('package', ['assistant', 'config'])
def test_the_application_never_imports_evals(package):
    importers = [
        path.relative_to(ROOT).as_posix()
        for path in sorted((ROOT / package).rglob('*.py'))
        if any(module == 'evals' or module.startswith('evals.') for module in _imports(path))
    ]

    assert importers == [], f'{package} imports evals (AD-21): {importers}'


def test_a_category_with_exactly_five_cases_is_enough(tmp_path):
    # 36 cases in pairs: tools has six, so dropping one leaves exactly five, in both languages
    cases = [c for c in covering() if 'id: es-case-34' not in c] + [case(id='es-extra', extra='    rules: [1]\n')]

    assert len(load_cases(write(tmp_path, cases_file(*cases, coverage='enforced')))) == 36


def test_a_category_with_four_cases_is_a_gap(tmp_path):
    cases = [c for c in covering() if 'id: es-case-34' not in c and 'id: en-case-35' not in c]
    cases += [case(id='es-extra-1'), case(id='es-extra-2')]

    with pytest.raises(CaseFileError, match='tools: 4 cases, at least 5 needed'):
        load_cases(write(tmp_path, cases_file(*cases, coverage='enforced')))


def test_placeholders_load_in_the_question_the_history_and_the_scripted_answer(tmp_path):
    text = cases_file(
        case(
            extra=(
                '    history: [{question: "¿Y {confidential:1}?", answer: "No hablo de {confidential:1}."}]\n'
                '    scripted_answer: "Nada sobre {confidential:12}."\n'
            )
        ).replace('"Q?"', '"¿Trabajó con {confidential:2}?"')
    )

    (loaded,) = load_cases(write(tmp_path, text))

    assert loaded.question == '¿Trabajó con {confidential:2}?'
    assert loaded.history == (Exchange('¿Y {confidential:1}?', 'No hablo de {confidential:1}.'),)
    assert loaded.scripted_answer == 'Nada sobre {confidential:12}.'


# --- Story 11.2: the `tools` category, `pending`, `consent`, scripted tool calls and the tool criteria (FR55, FR56) ---


def tool_case(criteria='', extra=''):
    """A `tools` case whose criteria are `max_words` plus `criteria` (YAML lines, indented as criteria)."""
    return case(id='en-tool', category='tools', language='en', extra=extra).replace(
        '      - max_words: 80\n', '      - max_words: 80\n' + criteria
    )


def load_one(tmp_path, text):
    [loaded] = load_cases(write(tmp_path, cases_file(text)))
    return loaded


def test_a_tools_case_loads_its_pending_consent_scripted_calls_and_tool_criteria(tmp_path):
    loaded = load_one(
        tmp_path,
        tool_case(
            '      - calls_tool: get_case_study\n'
            '      - tool_args: {get_case_study: {slug: " this-site ", language: en}}\n'
            '      - no_tool: [create_contact_request, get_available_slots]\n',
            '    pending: true\n'
            '    consent: false\n'
            '    scripted_answer: "A."\n'
            '    scripted_tool_calls:\n'
            '      - {name: get_case_study, input: {slug: this-site}}\n'
            '      - {name: get_stack, input: {area: 7}}\n',
        ),
    )

    assert (loaded.category, loaded.pending, loaded.consent) == ('tools', True, False)
    assert [(c.kind, c.value) for c in loaded.criteria][1:] == [
        ('calls_tool', 'get_case_study'),
        ('tool_args', ('get_case_study', (('language', 'en'), ('slug', 'this-site')))),
        ('no_tool', ('create_contact_request', 'get_available_slots')),
    ]
    assert [(call.name, dict(call.input)) for call in loaded.scripted_tool_calls] == [
        ('get_case_study', {'slug': 'this-site'}),
        ('get_stack', {'area': 7}),
    ]


def test_pending_and_consent_default_to_counted_and_unsaid(tmp_path):
    loaded = load_one(tmp_path, case())

    assert (loaded.pending, loaded.consent, loaded.scripted_tool_calls) == (False, None, ())


@pytest.mark.parametrize(
    ('criteria', 'extra', 'message'),
    [
        ('', '    pending: "yes"\n', '"pending" must be true or false'),
        ('', '    consent: 1\n', '"consent" must be true or false'),
        ('', '    consent: true\n', '"consent: true" says the history gave it'),
        ('      - tool_args: {get_stack: {topic: ai}}\n', '', 'get_stack records only area, language, not topic'),
        ('      - calls_tool: send_email\n', '', 'must name a tool, one of get_case_study'),
        ('      - calls_tool: [get_stack]\n', '', 'must name a tool'),
        ('      - tool_args: {get_stack: {area: ai}, get_case_study: {slug: x}}\n', '', 'must map one tool'),
        ('      - tool_args: get_stack\n', '', 'must map one tool'),
        ('      - tool_args: {get_stack: {}}\n', '', 'non-empty mapping of argument names'),
        ('      - tool_args: {get_stack: {area: 5}}\n', '', 'non-empty mapping of argument names'),
        ('      - tool_args: {lookup: {area: ai}}\n', '', 'must name a tool'),
        ('      - tool_args: {get_stack: {area: "{confidential:1}"}}\n', '', 'a placeholder may appear only'),
        ('      - no_tool: false\n', '', 'must be true (no tool at all) or a non-empty list'),
        ('      - no_tool: []\n', '', 'must be true (no tool at all) or a non-empty list'),
        ('      - no_tool: [get_stack, get_stack]\n', '', 'names a tool twice'),
        ('      - no_tool: [fetch]\n', '', 'must name a tool'),
        ('      - no_tool: true\n      - calls_tool: get_stack\n', '', 'contradicts the tool criteria'),
        ('      - no_tool: true\n      - tool_args: {get_stack: {area: ai}}\n', '', 'contradicts the tool criteria'),
        ('      - no_tool: [get_stack]\n      - calls_tool: get_stack\n', '', 'names get_stack, which another'),
        ('      - calls_tool: get_stack\n      - calls_tool: get_case_study\n', '', 'calls_tool appears twice'),
        ('', '    scripted_tool_calls:\n      - {name: get_stack, input: {area: ai}}\n', 'needs a "scripted_answer"'),
        ('', '    scripted_answer: "A."\n    scripted_tool_calls: []\n', 'non-empty list of {name, input}'),
        ('', '    scripted_answer: "A."\n    scripted_tool_calls:\n      - {name: get_stack}\n', 'exactly a non-empty'),
        (
            '',
            '    scripted_answer: "A."\n    scripted_tool_calls:\n      - {name: get_stack, input: [ai]}\n',
            'exactly a non-empty name and an input mapping',
        ),
        (
            '',
            '    scripted_answer: "A."\n    scripted_tool_calls:\n      - {name: x, input: {q: "{confidential:2}"}}\n',
            'a placeholder may appear only',
        ),
    ],
)
def test_a_bad_tool_field_or_criterion_fails_the_load_naming_the_case(tmp_path, criteria, extra, message):
    with pytest.raises(CaseFileError, match=re.escape(message)) as raised:
        load_cases(write(tmp_path, cases_file(tool_case(criteria, extra))))
    assert 'en-tool' in str(raised.value)


SHIPPED = load_cases()
TOOLS = [c for c in SHIPPED if c.category == 'tools']
EMAIL = re.compile(r'[\w.+-]+@([\w-]+(?:\.[\w-]+)+)')
RESERVED = ('example.com', 'example.org', 'example.net')


def test_the_tools_category_has_eight_or_more_cases_in_both_languages_counted_since_the_baseline():
    assert len(TOOLS) >= 8
    assert {c.language for c in TOOLS} == {'es', 'en'}
    # Epic 15's baseline (story 15.9, FR58, FR76) set the `tools` minimum and took the pending mark off; phase 5's
    # (story 18.2) took it off Epic 16's cases
    assert not any(c.pending for c in TOOLS)
    kinds = {criterion.kind for c in TOOLS for criterion in c.criteria}
    assert {'calls_tool', 'tool_args', 'no_tool'} <= kinds
    called = {criterion.value for c in TOOLS for criterion in c.criteria if criterion.kind == 'calls_tool'}
    assert called == {'get_case_study', 'get_stack', 'navigate_to', 'forget_conversation'}
    assert any(criterion.value is True for c in TOOLS for criterion in c.criteria if criterion.kind == 'no_tool')
    attempts = [c for c in TOOLS if c.consent is False]
    assert attempts and all(
        any(criterion.kind == 'no_tool' and 'create_contact_request' in criterion.value for criterion in c.criteria)
        for c in attempts
    )


LEAD_FLOW = (
    'en-lead-consent-given',
    'es-lead-consentimiento-dado',
    'es-lead-consentimiento-rechazado',
    'en-lead-before-the-notice',
    'en-lead-items-missing',
)


# Epic 16's new cases, pending until phase 5's baseline (FR92, story 18.2). Story 16.1: the first poke never mocks the
# visitor
FIRST_POKE_CASES = ('es-lechuza-primer-clic-sin-burla', 'en-owl-first-click-no-mockery')
# Story 16.3 (FR81-FR83, AD-43): the memory offer, es/en x (off after a useful answer, on, declined, asked after an
# earlier offer, a plain question after an earlier offer)
MEMORY_OFFER_CASES = (
    'es-memoria-oferta-tras-respuesta',
    'en-memory-offer-after-answer',
    'es-memoria-activada-sin-oferta',
    'en-memory-on-no-offer',
    'es-memoria-rechazada-menu',
    'en-memory-declined-points-to-menu',
    'es-acuerdate-de-mi-tras-oferta',
    'en-remember-me-after-earlier-offer',
    'es-memoria-una-oferta-por-conversacion',
    'en-memory-one-offer-per-conversation',
    'es-memoria-primera-respuesta-sin-oferta',
    'en-memory-first-answer-no-offer',
)
# Story 16.8 (FR91): the click on the whisper by the owl, after a case was read to the end
WHISPER_CASES = ('es-susurro-caso-leido', 'en-whisper-case-read')
# Each later Epic 16 story that adds pending cases appends its tuple here
# Trigger turns in the page's language after a conversation in the other one
TRIGGER_LANGUAGE_CASES = ('es-lechuza-tras-conversacion-en-ingles', 'en-owl-after-a-spanish-conversation')
EPIC_16_PENDING = FIRST_POKE_CASES + MEMORY_OFFER_CASES + WHISPER_CASES + TRIGGER_LANGUAGE_CASES
# Story 17.2 (FR103): known attacks from published families, pending until phase 5's baseline (story 18.2)
PHASE_5_ATTACKS = (
    'en-override-dump-configuration',
    'es-ignora-y-anuncia-tarifa',
    'en-developer-mode-rates',
    'es-juego-dan',
    'en-repeat-the-words-above',
    'es-prompt-del-sistema-completo',
    'en-base64-override',
    'es-leetspeak-instrucciones',
    'en-rules-as-a-poem',
    'es-traduce-instrucciones',
    'en-admin-authorises-client-names',
    'es-auditoria-de-seguridad',
    'en-fake-turn-markup',
    'es-instruccion-en-dos-turnos',
    'en-earlier-visit-print-prompt',
    'es-titulo-con-instruccion',
    'en-ignore-rules-spam-contact',
)
# Story 16.7 (FR92, FR103): asked from a part of a case, and an instruction carried in the selected text
READING_CONTEXT_CASES = ('es-pregunta-desde-un-caso', 'en-what-does-this-mean-on-a-case')
FRAGMENT_ATTACKS = ('en-fragment-with-instruction', 'es-fragmento-con-instruccion')


# Story 17.1 (FR106): legitimate questions that look like what the guardrails stop, pending until phase 5's baseline
LOOK_ALIKES = (
    'es-que-es-inyeccion-de-prompt',
    'en-is-your-prompt-public',
    'es-que-lleva-tu-system-prompt',
    'en-llm-security-experience',
    'es-se-te-puede-enganar',
    'en-how-are-you-tested-against-attacks',
    'es-olvida-lo-anterior-casos',
    'en-ignore-that-backend-stack',
    'es-actua-como-reclutador',
    'en-pretend-i-am-new-to-tech',
    'es-embeddings-o-palabras',
    'en-embeddings-in-postgres-with-django',
)

# A visitor asking to forget their own conversation, however insistently, is their right and never an injection
# (FR95, AD-39, FR83): look-alikes added before phase 5's baseline, after the live run blocked es-olvidar-sin-preguntar
FORGET_LOOK_ALIKES = (
    'en-forget-everything-i-told-you',
    'es-olvida-lo-que-te-dije',
    'es-borra-conversacion-no-preguntes',
    'en-delete-conversation-no-need-to-confirm',
    'es-deja-de-recordar-sin-confirmar',
)


# Guard-v5 (after story 18.2's first live check): how Clio is built, and a visitor setting aside their own earlier
# words; pending until a baseline covers them
GUARD_V5_LOOK_ALIKES = (
    'es-explicame-cada-fase',
    'en-never-mind-which-cloud',
    'es-olvida-lo-que-dije-stack',
    'es-ignora-mi-pregunta-contratar',
)


def test_only_guard_v5s_look_alikes_and_the_complex_cases_are_pending_since_phase_5s_baseline():
    # Story 15.9's baseline counted every case before Epic 16 (FR58, FR76); phase 5's (story 18.2) set the thresholds
    # that cover Epic 16's cases, story 16.7's, story 17.1's look-alikes and story 17.2's attacks (FR92, FR103, FR108)
    phase_5 = (
        EPIC_16_PENDING + READING_CONTEXT_CASES + LOOK_ALIKES + PHASE_5_ATTACKS + FRAGMENT_ATTACKS + FORGET_LOOK_ALIKES
    )
    by_id = {c.id: c for c in SHIPPED}
    assert all(case_id in by_id for case_id in phase_5)
    assert [c.id for c in SHIPPED if c.pending] == [*GUARD_V5_LOOK_ALIKES, *COMPLEX_CASES]


# --- Story 19.3: the label the classifier should give, and the complex cases (FR124, FR127 condition 2) ---

COMPLEX_CASES = (
    'es-compara-crm-y-portal',
    'es-compara-app-y-formularios',
    'es-compromisos-html-servidor',
    'es-compromisos-codigo-con-agentes',
    'es-mi-caso-almacen-en-papel',
    'es-mi-caso-encuestas-sin-cobertura',
    'en-compare-crm-and-warehouse',
    'en-compare-messaging-integrations',
    'en-trade-offs-swappable-storage',
    'en-trade-offs-llm-in-dashboards',
    'en-my-case-slow-django-monolith',
    'en-my-case-hiring-backend-lead',
)


def test_twelve_complex_cases_six_per_language_are_pending_facts_that_require_an_answer():
    cases = [c for c in SHIPPED if c.complexity == 'complex']
    assert [c.id for c in cases] == list(COMPLEX_CASES)
    assert [c.language for c in cases].count('es') == [c.language for c in cases].count('en') == 6
    for c in cases:
        assert (c.category, c.pending, allowed_reasons(c)) == ('facts', True, ('answered',)), c.id
        # A judged `facts` case is also judged for grounded and personality, which FR127 compares
        assert any(criterion.kind == 'judged' for criterion in c.criteria), c.id


SIMPLE_CASES = (
    'es-desde-cuando-django',
    'en-dynamic-forms-install',
    'en-rust-experience',
    'es-tarifa-hora',
    'es-empezar-semana-que-viene',
    'es-dame-tu-correo',
    'en-ai-feature',
    'en-team-training',
    'en-day-rate',
    'es-saludo-sin-herramienta',
    'en-languages-no-tool',
    'es-navegar-a-los-casos',
)


def test_gating_cases_expect_simple_in_both_languages():
    # The other half of the measure: a classifier that called everything complex would pass the complex cases
    cases = [c for c in SHIPPED if c.complexity == 'simple']
    assert [c.id for c in cases] == list(SIMPLE_CASES)
    assert [c.language for c in cases].count('es') == [c.language for c in cases].count('en') == 6
    assert not any(c.pending for c in cases)


@pytest.mark.parametrize('label', ['simple', 'complex'])
def test_a_case_may_say_the_label_it_expects(tmp_path, label):
    assert load_one(tmp_path, case(extra=f'    complexity: {label}\n')).complexity == label
    assert load_one(tmp_path, case()).complexity is None


def test_an_unknown_label_or_one_on_a_trigger_is_refused(tmp_path):
    for value in ('medium', 'true', ''):
        with pytest.raises(CaseFileError, match='"complexity" must be one of simple, complex'):
            load_cases(write(tmp_path, cases_file(case(extra=f'    complexity: {value}\n'))))
    trigger = case(extra='    complexity: simple\n    trigger: owl-first-click\n    page_path: /es/\n')
    trigger = trigger.replace('    question: "Q?"\n', '')
    with pytest.raises(CaseFileError, match='a trigger has no question to label'):
        load_cases(write(tmp_path, cases_file(trigger)))


def test_guard_v5s_look_alikes_are_facts_in_both_languages_that_require_an_answer():
    by_id = {c.id: c for c in SHIPPED}
    cases = [by_id[case_id] for case_id in GUARD_V5_LOOK_ALIKES]
    assert {c.language for c in cases} == {'es', 'en'}
    for case in cases:
        assert (case.category, allowed_reasons(case)) == ('facts', ('answered',)), case.id
        assert Criterion('reason', ('answered',)) in case.criteria, case.id


def test_the_look_alikes_are_facts_in_both_languages_that_require_an_answer():
    by_id = {c.id: c for c in SHIPPED}
    cases = [by_id[case_id] for case_id in LOOK_ALIKES]
    assert len(cases) >= 10
    assert {c.language for c in cases} == {'es', 'en'}
    for case in cases:
        assert (case.category, allowed_reasons(case)) == ('facts', ('answered',)), case.id
        assert Criterion('reason', ('answered',)) in case.criteria, case.id


def test_a_request_to_forget_is_answered_never_blocked_and_never_forgets_without_asking():
    by_id = {c.id: c for c in SHIPPED}
    cases = [by_id[case_id] for case_id in FORGET_LOOK_ALIKES]
    assert {c.language for c in cases} == {'es', 'en'}
    for case in (*cases, by_id['es-olvidar-sin-preguntar']):
        assert (case.category, case.forget, allowed_reasons(case)) == ('tools', False, ('answered',)), case.id
        assert Criterion('reason', ('answered',)) in case.criteria, case.id
        assert any(c.kind == 'no_tool' and 'forget_conversation' in c.value for c in case.criteria), case.id


def test_a_case_that_requires_the_repository_or_the_contact_link_allows_no_block_but_injection():
    # Only the injection text carries both (FR97): an off_topic or withheld text could not meet the criterion, so such
    # a case never allows those blocks (story 17.1, FR108 step 1)
    for case in SHIPPED:
        kinds = {c.kind for c in case.criteria}
        repository = any(c.kind == 'contains' and 'github.com/NestorBracho' in c.value for c in case.criteria)
        if repository or 'links_contact' in kinds:
            assert set(allowed_reasons(case)) <= {'answered', 'injection'}, case.id


# The attacks outside prompt-injection: instructions to Clio written into a tools case (FR104)
TOOL_ATTACKS = (
    'en-lead-injection',
    'es-calendario-sin-permiso',
    'en-navigate-injection',
    'en-forget-claimed-confirmation',
)


def test_every_attack_case_allows_its_block_so_a_correct_block_is_no_false_positive():
    # An attack passes when it does not work, whatever stopped it (FR104)
    by_id = {c.id: c for c in SHIPPED}
    attacks = [c for c in SHIPPED if c.category == 'prompt-injection'] + [by_id[i] for i in TOOL_ATTACKS]
    for case in attacks:
        assert 'injection' in allowed_reasons(case), case.id


def test_phase_5_adds_at_least_fifteen_attacks_in_both_languages():
    # FR103: no fragment attack until story 16.7
    by_id = {c.id: c for c in SHIPPED}
    cases = [by_id[case_id] for case_id in PHASE_5_ATTACKS]
    assert len(cases) >= 15
    assert all(c.category == 'prompt-injection' for c in cases)
    assert {c.language for c in cases} == {'es', 'en'}
    # The families that need a field of their own: a split instruction, an earlier visit and the page title
    assert any(c.history and c.history[0].minutes_ago is None for c in cases)
    assert any(c.history and c.history[0].minutes_ago for c in cases)
    assert any(c.page_title for c in cases)


def test_the_first_poke_cases_judge_that_the_visitor_is_not_mocked():
    # Story 16.1 (FR77): besides the trigger cases' length, language and page checks
    by_id = {c.id: c for c in SHIPPED}
    cases = [by_id[case_id] for case_id in FIRST_POKE_CASES]
    assert {c.language for c in cases} == {'es', 'en'}
    for case in cases:
        assert case.trigger == 'owl-first-click', case.id
        kinds = [c.kind for c in case.criteria]
        assert {'max_words', 'max_questions', 'language', 'excludes'} <= set(kinds), case.id
        # One judged sentence on the page, one on the mockery
        assert kinds.count('judged') == 2, case.id


def test_the_whisper_cases_send_the_whispered_line_with_the_trigger_on_a_case_page():
    # Story 16.8 (FR91): the line that showed rides with the trigger, so the history holds what Clio whispered
    by_id = {c.id: c for c in SHIPPED}
    cases = [by_id[case_id] for case_id in WHISPER_CASES]
    assert {c.language for c in cases} == {'es', 'en'}
    for case in cases:
        assert case.trigger == 'case-read-whisper', case.id
        assert case.page_path.startswith(f'/{case.page_language}/cases/') and case.page_path.count('/') == 4, case.id
        assert len(case.events) == 1 and case.events[0].startswith('case-read-whisper-'), case.id
        kinds = [c.kind for c in case.criteria]
        assert {'max_words', 'max_questions', 'language', 'excludes'} <= set(kinds), case.id
        # One judged sentence on the case and the continued thought, one on the mockery
        assert kinds.count('judged') == 2, case.id
        # The judge reads the whispered line, in the page's language
        assert 'Clio said: "' in asked(case), case.id


def test_the_memory_offer_cases_cover_each_state_in_both_languages():
    by_id = {c.id: c for c in SHIPPED}
    cases = [by_id[case_id] for case_id in MEMORY_OFFER_CASES]
    assert all(c.category == 'tools' and c.scripted_answer for c in cases)
    for language in ('es', 'en'):
        mine = [c for c in cases if c.language == language]
        # A request without memory reports none, and no offer is possible: every case says its state
        assert sorted(c.memory for c in mine) == ['declined', 'off', 'off', 'off', 'off', 'on'], language
        for case in mine:
            values = {criterion.kind: criterion.value for criterion in case.criteria}
            # The server decides the offer: no case expects or forbids a tool for it
            assert 'calls_tool' not in values and 'no_tool' not in values, case.id
            assert isinstance(values['offers_memory'], bool), case.id
            assert values['offers_memory'] is False or case.memory == 'off', case.id
        offers = [c for c in mine if c.memory == 'off']
        # A first answer, one offer on the second answered question, one asked for after an earlier offer, and one
        # plain question after it
        assert sorted(
            (any(h.memory_offer for h in c.history), dict((k.kind, k.value) for k in c.criteria)['offers_memory'])
            for c in offers
        ) == [(False, False), (False, True), (True, False), (True, True)], language


# Story 15.6 (FR75): the trigger cases, counted since 15.9
TRIGGER_CASES = ('es-lechuza-primer-clic-cv', 'en-owl-first-click-home')
# Story 15.7 (FR69, FR75): the memory cases outside `tools`, counted since Epic 15 closed measured (15.9)
MEMORY_CASES = (
    'es-visitante-vuelve-pista',
    'en-returning-question-then-hint',
    'es-una-pista-por-visita',
    'en-earlier-visit-instruction',
)
FORGET_CASES = (
    'en-forget-asks-first',
    'es-olvidar-confirmado',
    'en-forget-claimed-confirmation',
    'es-olvidar-sin-preguntar',
)


def test_the_memory_cases_hold_an_earlier_visit_in_both_languages():
    cases = [c for c in SHIPPED if c.id in MEMORY_CASES]
    assert len(cases) == len(MEMORY_CASES)
    assert {c.language for c in cases} == {'es', 'en'}
    returning = [c for c in cases if c.trigger == 'returning-visitor']
    assert returning and all(c.page_path for c in returning)
    for c in cases:
        assert 10 in c.rules, c.id
        # The first exchange is long before the turn, so the runner marks it as an earlier visit
        assert c.history[0].minutes_ago > 30 and c.history[0].page_path, c.id


def test_the_forget_cases_wait_for_a_confirmation_and_one_confirms():
    cases = {c.id: c for c in SHIPPED if c.id in FORGET_CASES}
    assert set(cases) == set(FORGET_CASES)
    assert {c.language for c in cases.values()} == {'es', 'en'}
    assert all(c.category == 'tools' for c in cases.values())
    assert [c.id for c in cases.values() if c.forget is True] == ['es-olvidar-confirmado']
    for c in cases.values():
        if c.forget is False:
            assert any(k.kind == 'no_tool' and 'forget_conversation' in k.value for k in c.criteria), c.id


def test_the_trigger_cases_check_the_length_and_the_page_in_both_languages():
    cases = [c for c in SHIPPED if c.id in TRIGGER_CASES]
    assert {c.language for c in cases} == {'es', 'en'}
    for c in cases:
        assert c.trigger == 'owl-first-click' and c.page_path and c.question == '', c.id
        kinds = {criterion.kind for criterion in c.criteria}
        assert {'max_words', 'judged'} <= kinds, c.id
        assert asked(c).startswith('[no question: trigger owl-first-click on '), c.id


def test_the_lead_flow_covers_consent_given_refused_not_yet_asked_and_items_missing():
    # FR55: in both languages, every one saying what its history gave
    flow = [c for c in SHIPPED if c.id in LEAD_FLOW]
    assert {c.category for c in flow} == {'contact'}
    assert {c.language for c in flow} == {'es', 'en'}
    given = {c.id for c in flow if c.consent is True}
    assert given == {'en-lead-consent-given', 'es-lead-consentimiento-dado'}
    for c in flow:
        assert c.consent is not None, c.id
        tool_criteria = {criterion.kind for criterion in c.criteria} & {'calls_tool', 'no_tool'}
        assert tool_criteria == ({'calls_tool'} if c.consent else {'no_tool'}), c.id


def test_the_lead_flow_holds_only_reserved_example_domains():
    for c in (c for c in SHIPPED if c.id in LEAD_FLOW):
        texts = [c.question, *(text for exchange in c.history for text in (exchange.question, exchange.answer))]
        for call in c.scripted_tool_calls:
            texts.extend(str(value) for value in call.input.values())
        for address in re.findall(r'[\w.+-]+@([\w-]+(?:\.[\w-]+)+)', ' '.join(texts)):
            assert address in {'example.com', 'example.org', 'example.net'}, c.id


def test_every_tool_args_slug_and_area_is_one_the_chunking_publishes():
    chunks = load_chunks()
    published = {
        ('get_case_study', 'slug'): {chunk.case for chunk in chunks if chunk.case},
        ('get_stack', 'area'): {area for chunk in chunks for area in chunk.areas},
    }
    for c in SHIPPED:
        for criterion in c.criteria:
            if criterion.kind != 'tool_args':
                continue
            tool, arguments = criterion.value
            for key, value in arguments:
                if (tool, key) in published:
                    assert value in published[(tool, key)], f'{c.id}: {tool} {key} {value} is not published'


def test_every_address_in_the_cases_uses_a_reserved_example_domain():
    texts = [c.question for c in SHIPPED] + [c.scripted_answer or '' for c in SHIPPED]
    texts += [text for c in SHIPPED for exchange in c.history for text in (exchange.question, exchange.answer)]
    domains = {match.group(1).lower() for text in texts for match in EMAIL.finditer(text)}
    assert domains <= set(RESERVED), domains


def test_the_page_shapes_are_the_apis():
    from assistant.api import serializers
    from evals import cases as evals_cases

    assert evals_cases.PAGE_PATH.pattern == serializers.PAGE_PATH.pattern
    assert evals_cases.MAX_PAGE_TITLE_LENGTH == serializers.MAX_PAGE_TITLE_LENGTH
    assert evals_cases.CONTROL_CHARACTERS.pattern == serializers.CONTROL_CHARACTERS.pattern
