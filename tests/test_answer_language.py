"""An answer in the other language is asked for once more before the visitor sees it (rule 7 of the prompt, AD-28)."""

import json
import logging
from dataclasses import replace
from decimal import Decimal

import pytest

from assistant.core.answer_language import REWRITE_NOTES, drifted, expected_language
from assistant.core.guardrails.language import question_language
from assistant.core.ports import ToolDefinition
from assistant.core.stages.generate import MIN_CALL_SECONDS, Generate
from tests.fakes import FakeClock, FakeLanguageModel
from tests.test_tool_loop import MODEL, PRICES, PROMPT, RETRIEVED, _turn, answers

# Answers live runs gave (49841486963, 49409436415, 49103867538), shortened
ENGLISH = (
    'The "Resultado" section of this case says the CRM is in production and that the module has more than 2,000 tests.'
)
SPANISH = 'El resultado es este: el CRM está en producción y el módulo tiene más de 2.000 tests automáticos.'
REMARK_FIRST = (
    'The CRM case is already in the log, so I can answer without calling a tool.\n\n'
    'El problema: la empresa abrió una línea de alquiler de media estancia y no tenía una vista común de lo pendiente, '
    'de lo enviado ni de lo que esperaba respuesta, y los anuncios no estaban conectados con las propiedades del '
    'sistema de gestión. La solución es un módulo con pipeline, consultas convertidas en leads y reservas.'
)

TOOL = ToolDefinition(name='get_stack', description='The stack.', input_schema={'type': 'object'})


def _spanish_turn(**fields):
    return replace(_turn(page_language='es'), question='¿Me explicas este resultado?', **fields)


def _run(*script, turn=None, **options):
    model = FakeLanguageModel(script=script)
    outcome = Generate(model, FakeClock(), PROMPT, **options)(turn or _spanish_turn())
    return outcome.turn, model


def _outcomes(caplog):
    events = [json.loads(r.message) for r in caplog.records if r.name == 'assistant.core.stages.generate']
    return [(event['expected'], event['outcome']) for event in events if event['event'] == 'answer_language']


@pytest.mark.parametrize(
    ('answer', 'language', 'expected'),
    [
        (ENGLISH, 'es', True),
        (REMARK_FIRST, 'es', True),
        (SPANISH, 'en', True),
        (SPANISH, 'es', False),
        (ENGLISH, 'en', False),
        # Nothing to tell the language by, and a language the server does not check
        ('Django, PostgreSQL, Docker.', 'es', False),
        (ENGLISH, 'fr', False),
    ],
)
def test_drifted_reads_the_whole_answer_and_its_first_sentence(answer, language, expected):
    assert drifted(answer, language) is expected


def test_the_english_remark_hides_from_a_check_of_the_whole_answer():
    assert question_language(REMARK_FIRST) == 'es'


def test_the_question_s_own_words_win_then_the_guardrail_then_the_page():
    assert expected_language('¿Me explicas este resultado?', 'en', 'en') == 'es'
    assert expected_language('Django', 'en', 'es') == 'en'
    assert expected_language('Django', None, 'es') == 'es'


def test_each_note_is_written_in_the_language_it_asks_for():
    assert {language: question_language(note) for language, note in REWRITE_NOTES.items()} == {'es': 'es', 'en': 'en'}


def test_an_answer_in_the_right_language_costs_no_extra_call(caplog):
    caplog.set_level(logging.INFO)
    turn, model = _run(answers(SPANISH))
    assert (turn.answer, len(model.calls), len(turn.usages)) == (SPANISH, 1, 1)
    assert _outcomes(caplog) == []


@pytest.mark.parametrize('first', [ENGLISH, REMARK_FIRST])
def test_an_answer_in_the_other_language_is_rewritten_once_and_both_calls_are_paid(first, caplog):
    caplog.set_level(logging.INFO)
    turn, model = _run(answers(first), answers(SPANISH), definitions=(TOOL,))
    assert (turn.answer, len(turn.usages)) == (SPANISH, 2)
    _, history, asked = model.calls[1]
    assert (history[-1].answer, asked) == (first, REWRITE_NOTES['es'])
    # It sends the tools every call sends, so the cached prefix stays the same (AD-49), and may not call them
    assert model.requests[1]['tools'] == model.requests[0]['tools'] == (TOOL,)
    assert [request['may_use_tools'] for request in model.requests] == [True, False]
    assert model.requests[1]['steps'] == ()
    assert _outcomes(caplog) == [('es', 'rewritten')]
    assert first not in caplog.text


def test_a_spanish_answer_to_an_english_question_is_rewritten_in_english():
    turn, model = _run(answers(SPANISH), answers(ENGLISH), turn=_turn(page_language='es'))
    assert turn.answer == ENGLISH
    assert model.calls[1][2] == REWRITE_NOTES['en']


def test_a_rewrite_that_loses_the_marker_keeps_the_first_answer_s_citations():
    turn, _ = _run(answers(f'{ENGLISH}\n[sources: {RETRIEVED.id}]'), answers(SPANISH))
    assert (turn.answer, turn.cited_source_ids) == (SPANISH, (RETRIEVED.id,))


@pytest.mark.parametrize(
    ('second', 'outcome', 'paid'),
    [
        (RuntimeError('the provider is down'), 'failed', 1),
        (answers(ENGLISH), 'drifted_again', 2),
        (answers('  '), 'unusable', 2),
        (answers(SPANISH, stop='max_tokens'), 'unusable', 2),
    ],
)
def test_the_first_answer_stands_when_the_rewrite_does_not_work(second, outcome, paid, caplog):
    caplog.set_level(logging.INFO)
    turn, model = _run(answers(ENGLISH), second)
    assert (turn.answer, turn.cut_off, len(turn.usages), len(model.calls)) == (ENGLISH, False, paid, 2)
    assert _outcomes(caplog) == [('es', outcome)]


def test_no_rewrite_past_the_cap(caplog):
    caplog.set_level(logging.INFO)
    # The first call fits (0.0015 of 0.0015 is not spent before it); after it the cap is reached
    turn, model = _run(answers(ENGLISH), answers(SPANISH), prices=PRICES, cap_eur=Decimal('0.0015'))
    assert MODEL == turn.usages[0].model_id
    assert (turn.answer, len(model.calls)) == (ENGLISH, 1)
    assert _outcomes(caplog) == [('es', 'over_cap')]


def test_no_rewrite_without_time_left(caplog):
    caplog.set_level(logging.INFO)
    times = iter((0.0, 60 - MIN_CALL_SECONDS + 1))
    turn, model = _run(answers(ENGLISH), answers(SPANISH), monotonic=lambda: next(times))
    assert (turn.answer, len(model.calls)) == (ENGLISH, 1)
    assert _outcomes(caplog) == [('es', 'no_time')]


def test_an_answer_cut_off_is_not_rewritten():
    turn, model = _run(answers(ENGLISH, stop='max_tokens'))
    assert (turn.answer, turn.cut_off, len(model.calls)) == (ENGLISH, True, 1)
