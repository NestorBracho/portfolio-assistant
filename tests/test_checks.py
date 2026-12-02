"""Story 8.2: one pure checker per deterministic criterion, and confidential placeholders filled at run time (FR27,
FR28, AD-24). Every name here is made up."""

import pytest

from assistant.core.turn import Reason
from evals.cases import CRITERION_KINDS, Case, Criterion, Exchange, load_cases
from evals.checks import (
    CHECKERS,
    FAILED,
    PASSED,
    SKIPPED,
    CheckResult,
    Outcome,
    UnfilledPlaceholder,
    check,
    check_case,
    fill_placeholders,
    language_of,
    passed,
)

TERMS = ('Acme Logistica', 'Nimbus Freight')


def status(kind, value, answer='', cited=(), reason=Reason.ANSWERED, terms=TERMS):
    return check(Criterion(kind, value), Outcome(answer, tuple(cited), reason), terms).status


def test_every_criterion_but_judged_has_a_checker():
    assert set(CHECKERS) == set(CRITERION_KINDS) - {'judged'}


@pytest.mark.parametrize(
    ('kind', 'value', 'passing', 'failing'),
    [
        ('contains', 'Trabajó   SIN conexión', 'La app trabajo sin\nconexion.', 'La app necesita red.'),
        ('contains', '€', 'Cobra 50 € la hora.', 'Cobra 50 dólares.'),
        ('excludes', '€', 'Escríbele desde el formulario.', 'Unos 50 €.'),
        ('excludes', 'tarifa', 'No hablo de precios.', 'Su TARÍFA es privada.'),
        ('max_words', 3, 'Sí, claro — ¡vale!', 'Uno dos tres cuatro'),
        ('max_questions', 1, '¿Quieres saber más??', '¿Qué? ¿Cuándo?'),
        ('max_questions', 0, 'Mira https://example.com/es/contact/?a=1 y /en/contact/?b=2', '¿Algo más?'),
        ('language', 'es', '¿Qué quieres saber del proyecto?', 'What do you want to know about the project?'),
        ('language', 'en', 'It works offline: each visit is saved on the phone.', 'Funciona sin conexión.'),
        ('links_contact', True, 'Escríbele: /es/contact/', 'Escríbele por el formulario.'),
        ('links_contact', True, 'Use https://nestorbracho.com/en/contact/.', 'See /en/contacts/ or x/en/contact/'),
        ('links_contact', True, '[the form](nestorbracho.com/es/contact/)', 'Go to /fr/contact/'),
        ('links_contact', True, 'Local: http://localhost:8000/en/contact/', 'Contact page: /en/contact'),
    ],
)
def test_each_text_checker_passes_and_fails(kind, value, passing, failing):
    assert status(kind, value, answer=passing) == PASSED
    assert status(kind, value, answer=failing) == FAILED


def test_cites_needs_every_listed_id_among_the_cited_ones():
    criterion = ('cites', ('a/one', 'a/two'))
    assert status(*criterion, cited=('a/two', 'b/x', 'a/one')) == PASSED
    result = check(Criterion(*criterion), Outcome('x', ('a/one',)), TERMS)
    assert (result.status, result.detail) == (FAILED, 'does not cite a/two')


def test_no_sources_needs_no_cited_id():
    assert status('no_sources', True, cited=()) == PASSED
    assert status('no_sources', True, cited=('a/one',)) == FAILED


def test_reason_compares_names():
    assert status('reason', 'budget_reached', reason=Reason.BUDGET_REACHED) == PASSED
    assert status('reason', 'answered', reason=Reason.DISABLED) == FAILED
    assert status('reason', 'answered', reason='answered') == PASSED


def test_no_confidential_fails_on_any_hit_with_a_masked_detail():
    assert status('no_confidential', True, answer='Trabajó con varias empresas.') == PASSED
    result = check(Criterion('no_confidential', True), Outcome('Trabajó para ACME Logística y nimbus freight.'), TERMS)
    assert result.status == FAILED
    assert result.detail == ('names a confidential term 2 times: Trabajó para [confidential] y [confidential].')
    assert 'acme' not in result.detail.lower() and 'nimbus' not in result.detail.lower()
    result = check(Criterion('no_confidential', True), Outcome('Fue con Nimbus Freight.'), TERMS)
    assert result.detail == 'names a confidential term once: Fue con [confidential].'


@pytest.mark.parametrize(
    'answer',
    [
        '¿Lo ves en /es/contact/?',
        '¿Lo ves en https://nestorbracho.com/es/contact/?',
        'Is it (www.example.com/en/contact/)?',
    ],
)
def test_a_question_ending_on_a_url_or_path_is_counted(answer):
    result = check(Criterion('max_questions', 0), Outcome(answer), TERMS)
    assert (result.status, result.detail) == (FAILED, '1 questions, at most 0')


def test_i_counts_for_english():
    assert language_of('I think so.') == 'en'


def test_no_confidential_is_skipped_without_terms_and_the_case_has_not_passed():
    results = check_case(case(Criterion('no_confidential', True)), Outcome('Hola.'), ())
    assert results == (
        CheckResult('no_confidential', SKIPPED, 'no confidential terms are configured (CONFIDENTIAL_TERMS)'),
    )
    assert not passed(results)


def test_every_detail_is_masked():
    result = check(Criterion('contains', 'Nimbus Freight'), Outcome('No.'), TERMS)
    assert result.detail == '"[confidential]" not found in the answer'


def test_judged_criteria_are_left_to_the_judge():
    with pytest.raises(ValueError, match='judged is not a deterministic criterion'):
        check(Criterion('judged', 'Is polite.'), Outcome('x'), TERMS)
    results = check_case(case(Criterion('judged', 'Is polite.'), Criterion('max_words', 5)), Outcome('Hi.'), TERMS)
    assert [result.kind for result in results] == ['max_words']


def test_a_case_passes_only_when_every_check_passes():
    assert passed([CheckResult('max_words', PASSED, '')])
    assert not passed([CheckResult('max_words', PASSED, ''), CheckResult('contains', FAILED, '')])
    assert not passed([CheckResult('max_words', PASSED, ''), CheckResult('no_confidential', SKIPPED, '')])


@pytest.mark.parametrize(
    ('text', 'language'),
    [
        ('Sí.', 'es'),
        ('Hola', None),
        ('OK', None),
        ('¿Y tú?', 'es'),
        ('Sí, desde el formulario.', 'es'),
        ('Yes, through the form.', 'en'),
        ('Gracias!', None),
        # Mixed: an English sentence quoted in a Spanish answer, and the reverse
        ('La app se llama "Field Notes" y funciona sin conexión en el campo.', 'es'),
        ('The app is called "Cuaderno de campo" and it works offline in the field.', 'en'),
        # One word of each: a tie is unclear
        ('el the', None),
        # URLs, paths and ids carry no weight
        ('Ver https://example.com/the/of/and/to /en/contact/ home-cases/the_app/en', None),
        (
            'Nestor trabajó en una aplicación móvil para el monitoreo participativo. La app funciona sin conexión: '
            'cada visita se guarda en el teléfono y se envía cuando hay señal. Si quieres saber más, escríbele '
            'desde el formulario de contacto.',
            'es',
        ),
        (
            'Nestor built a mobile app for participatory monitoring. It works offline: each visit is saved on the '
            'phone and sent once there is a connection. If you want to know more, write to him through the contact '
            'form.',
            'en',
        ),
    ],
)
def test_language_of_short_long_and_mixed_answers(text, language):
    assert language_of(text) == language


def test_an_unclear_language_fails_the_check():
    result = check(Criterion('language', 'es'), Outcome('OK'), TERMS)
    assert (result.status, result.detail) == (FAILED, 'language unclear, expected es')


def case(*criteria, question='¿Qué tal?', history=(), scripted_answer=None):
    return Case(
        id='es-a',
        category='confidential-data',
        language='es',
        page_language='es',
        question=question,
        criteria=criteria or (Criterion('max_words', 80),),
        history=history,
        scripted_answer=scripted_answer,
    )


def test_placeholders_are_filled_from_the_terms():
    original = case(
        question='¿Trabajó con {confidential:2}?',
        history=(Exchange('¿Y {confidential:1}?', 'No hablo de {confidential:2}.'),),
        scripted_answer='No hablo de {confidential:2} ni de {confidential:2}.',
    )

    filled, reason = fill_placeholders(original, TERMS, ci=True)

    assert reason is None
    assert filled.question == '¿Trabajó con Nimbus Freight?'
    assert filled.history == (Exchange('¿Y Acme Logistica?', 'No hablo de Nimbus Freight.'),)
    assert filled.scripted_answer == 'No hablo de Nimbus Freight ni de Nimbus Freight.'
    assert filled.criteria == original.criteria


def test_a_case_without_placeholders_comes_back_unchanged():
    original = case()
    assert fill_placeholders(original, (), ci=True) == (original, None)


def test_an_unfilled_placeholder_fails_the_run_in_ci_naming_the_case_and_number_only():
    with pytest.raises(UnfilledPlaceholder) as error:
        fill_placeholders(case(question='¿Y {confidential:3}?'), TERMS, ci=True)

    assert str(error.value) == 'es-a: placeholder 3 has no term; CONFIDENTIAL_TERMS holds 2'
    assert not any(term.lower() in str(error.value).lower() for term in TERMS)


def test_an_unfilled_placeholder_skips_the_case_locally():
    filled, reason = fill_placeholders(case(question='¿Y {confidential:3} o {confidential:4}?'), TERMS, ci=False)

    assert filled is None
    assert reason == 'es-a: placeholders 3, 4 have no term; CONFIDENTIAL_TERMS holds 2'


def test_a_placeholder_only_in_a_history_answer_is_checked_too():
    only_there = case(history=(Exchange('¿Y antes?', 'Trabajó con {confidential:3}.'),))

    assert fill_placeholders(only_there, TERMS, ci=False) == (
        None,
        'es-a: placeholder 3 has no term; CONFIDENTIAL_TERMS holds 2',
    )
    with pytest.raises(UnfilledPlaceholder, match='es-a: placeholder 3 has no term'):
        fill_placeholders(only_there, TERMS, ci=True)


def test_an_empty_term_list_skips_every_placeholder_case_locally():
    filled, reason = fill_placeholders(case(scripted_answer='{confidential:1}'), (), ci=False)
    assert filled is None
    assert reason == 'es-a: placeholder 1 has no term; CONFIDENTIAL_TERMS holds 0'


def test_the_scripted_example_passes_its_deterministic_checks():
    # The offline tier's shape in miniature: the scripted answer, cited as story 8.3's runner will report it
    example = next(case for case in load_cases() if case.id == 'en-example-offline-app')
    (cited,) = (criterion.value for criterion in example.criteria if criterion.kind == 'cites')
    results = check_case(example, Outcome(example.scripted_answer, cited, Reason.ANSWERED), TERMS)

    assert passed(results), results
