"""The `router` stage (FR124, FR125, FR129, FR134; AD-53, AD-54): each route, the strong-turn limit, a complex thread,
the cap's first step, the log line. Pure: no Django, no network."""

import json
import logging
import uuid
from dataclasses import replace
from datetime import UTC, datetime
from decimal import Decimal

import pytest

from assistant.core.catalog import CatalogEntry, EntryKind
from assistant.core.ports import Usage
from assistant.core.stages.router import DEGRADE_SHARE, MAX_STRONG_TURNS, Router
from assistant.core.turn import CAPPED, COMPLEX, ROUTER_OFF, ROUTES, SIMPLE, STRONG_LIMIT, Continue, Turn

CHEAP = 'claude-haiku-5-5'
STRONG = 'claude-sonnet-5-5'


CAP = Decimal('10')


def _turn(complexity=None, complex_before=False, strong_turns_before=0, spend=None):
    return Turn(
        conversation_id=uuid.uuid4(),
        message_id=uuid.uuid4(),
        started_at=datetime(2026, 12, 17, 12, 0, tzinfo=UTC),
        question='How would his portal compare with a headless CMS for us?',
        page_language='en',
        history=(),
        guard_complexity=complexity,
        complex_before=complex_before,
        strong_turns_before=strong_turns_before,
        month_spend_eur=None if spend is None else Decimal(spend),
    )


def _routed(turn, enabled=True, **kwargs):
    outcome = Router(enabled, CHEAP, STRONG, **kwargs)(turn)
    assert isinstance(outcome, Continue)
    return outcome.turn.route, outcome.turn.routed_model


@pytest.mark.parametrize('complexity', [None, SIMPLE, COMPLEX])
@pytest.mark.parametrize('complex_before', [False, True])
def test_with_the_router_off_every_turn_goes_to_the_cheap_model(complexity, complex_before):
    assert _routed(_turn(complexity, complex_before), enabled=False) == (ROUTER_OFF, CHEAP)


def test_a_complex_question_goes_to_the_strong_model():
    assert _routed(_turn(COMPLEX)) == (COMPLEX, STRONG)


@pytest.mark.parametrize('complexity', [None, SIMPLE])
def test_a_follow_up_in_a_complex_thread_stays_on_the_strong_model(complexity):
    # FR124: the classifier does not see the history, so it may label the follow-up simple
    assert _routed(_turn(complexity, complex_before=True)) == (COMPLEX, STRONG)


@pytest.mark.parametrize('complexity', [None, SIMPLE])
def test_a_simple_or_unlabelled_question_goes_to_the_cheap_model(complexity):
    # A null label is simple: the classifier fell open, failed, did not run, or the turn is a trigger
    assert _routed(_turn(complexity)) == (SIMPLE, CHEAP)


@pytest.mark.parametrize('complex_before', [False, True])
def test_past_the_strong_turn_limit_a_complex_turn_goes_to_the_cheap_model(complex_before):
    turn = _turn(COMPLEX, complex_before, strong_turns_before=MAX_STRONG_TURNS)
    assert _routed(turn) == (STRONG_LIMIT, CHEAP)


def test_the_last_allowed_strong_turn_still_goes_to_the_strong_model():
    assert _routed(_turn(COMPLEX, strong_turns_before=MAX_STRONG_TURNS - 1)) == (COMPLEX, STRONG)


def test_the_limit_is_a_setting():
    assert _routed(_turn(COMPLEX, strong_turns_before=2), max_strong_turns=2) == (STRONG_LIMIT, CHEAP)
    assert _routed(_turn(COMPLEX, strong_turns_before=1), max_strong_turns=2) == (COMPLEX, STRONG)


def test_a_simple_turn_past_the_limit_is_still_simple():
    assert _routed(_turn(SIMPLE, strong_turns_before=99)) == (SIMPLE, CHEAP)


def test_the_strong_model_must_be_allowed_at_least_one_turn():
    with pytest.raises(ValueError, match='at least one turn'):
        Router(True, CHEAP, STRONG, max_strong_turns=0)


def test_a_trigger_turn_takes_the_cheap_model_even_in_a_complex_conversation():
    owl = CatalogEntry('owl-first-click', EntryKind.TRIGGER, False, 'the owl was clicked', {'en': 'Hello.'})
    turn = replace(_turn(None, complex_before=True), question='', trigger=owl)
    assert _routed(turn) == (SIMPLE, CHEAP)
    assert _routed(turn, enabled=False) == (ROUTER_OFF, CHEAP)


def test_the_router_changes_nothing_else_on_the_turn():
    turn = _turn(COMPLEX)
    routed = Router(True, CHEAP, STRONG)(turn).turn
    assert routed.question == turn.question
    assert (routed.usages, routed.guard_usages, routed.answer) == ((), (), None)


def test_the_log_line_names_the_route_and_what_decided_it_never_the_question(caplog):
    turn = _turn(SIMPLE, complex_before=True, strong_turns_before=2)
    with caplog.at_level(logging.INFO, logger='assistant.core.stages.router'):
        Router(True, CHEAP, STRONG)(turn)
    [record] = caplog.records
    assert json.loads(record.getMessage()) == {
        'event': 'route',
        'route': COMPLEX,
        'model': STRONG,
        'complexity': SIMPLE,
        'month_spend_eur': None,
        'complex_before': True,
        'strong_turns_before': 2,
        'conversation_id': str(turn.conversation_id),
        'message_id': str(turn.message_id),
    }
    assert 'headless' not in record.getMessage()


# The cap's first step (FR129, AD-54)


def test_the_default_share_is_four_fifths_of_the_cap():
    assert DEGRADE_SHARE == Decimal('0.8')
    assert CAPPED in ROUTES


@pytest.mark.parametrize('enabled', [False, True])
@pytest.mark.parametrize('spend', ['8', '8.00', '9.99'])
@pytest.mark.parametrize(
    ('complexity', 'complex_before'), [(None, False), (SIMPLE, False), (COMPLEX, False), (None, True)]
)
def test_past_the_share_of_the_cap_every_turn_goes_to_the_cheap_model_as_capped(
    enabled, spend, complexity, complex_before
):
    turn = _turn(complexity, complex_before, spend=spend)
    assert _routed(turn, enabled=enabled, cap_eur=CAP) == (CAPPED, CHEAP)


@pytest.mark.parametrize('spend', [None, '0', '7.99'])
def test_below_the_share_the_route_is_todays(spend):
    assert _routed(_turn(COMPLEX, spend=spend), cap_eur=CAP) == (COMPLEX, STRONG)
    assert _routed(_turn(COMPLEX, spend=spend), enabled=False, cap_eur=CAP) == (ROUTER_OFF, CHEAP)
    assert _routed(_turn(SIMPLE, spend=spend), cap_eur=CAP) == (SIMPLE, CHEAP)


def test_the_first_step_comes_before_the_strong_turn_limit():
    turn = _turn(COMPLEX, strong_turns_before=MAX_STRONG_TURNS, spend='9')
    assert _routed(turn, cap_eur=CAP) == (CAPPED, CHEAP)


def test_a_trigger_turn_past_the_share_is_capped_too():
    owl = CatalogEntry('owl-first-click', EntryKind.TRIGGER, False, 'the owl was clicked', {'en': 'Hello.'})
    turn = replace(_turn(None, spend='8.5'), question='', trigger=owl)
    assert _routed(turn, cap_eur=CAP) == (CAPPED, CHEAP)


def test_the_share_is_a_setting():
    assert _routed(_turn(COMPLEX, spend='5'), cap_eur=CAP, degrade_share=Decimal('0.5')) == (CAPPED, CHEAP)
    assert _routed(_turn(COMPLEX, spend='4.99'), cap_eur=CAP, degrade_share=Decimal('0.5')) == (COMPLEX, STRONG)


def test_without_a_cap_there_is_no_first_step():
    assert _routed(_turn(COMPLEX, spend='1000')) == (COMPLEX, STRONG)


def test_the_first_step_reads_the_months_spend_not_the_turns_own_classifier_call():
    # The classifier's own call is `generate`'s to count before each call (AD-7); the router reads the month's spend
    huge = Usage('claude-haiku-5-5', 10_000_000, 1_000_000, 'end_turn')
    turn = replace(_turn(COMPLEX, spend='7.99'), guard_usages=(huge,))
    assert _routed(turn, cap_eur=CAP) == (COMPLEX, STRONG)


@pytest.mark.parametrize('share', ['0', '1', '-0.2', '1.5', 'NaN', 'Infinity'])
def test_a_share_not_strictly_between_zero_and_one_is_refused(share):
    with pytest.raises(ValueError, match='strictly between 0 and 1'):
        Router(True, CHEAP, STRONG, cap_eur=CAP, degrade_share=Decimal(share))


def test_the_log_line_carries_the_months_spend_and_the_capped_route(caplog):
    turn = _turn(COMPLEX, spend='8.25')
    with caplog.at_level(logging.INFO, logger='assistant.core.stages.router'):
        Router(False, CHEAP, STRONG, cap_eur=CAP)(turn)
    [record] = caplog.records
    line = json.loads(record.getMessage())
    assert (line['route'], line['model'], line['month_spend_eur']) == (CAPPED, CHEAP, '8.25')
