"""Story 2.1: the static-message catalog (AD-4) and the `kill_switch` stage (FR12)."""

import re
import uuid
from datetime import UTC, datetime

import pytest

from assistant.core.messages import BUDGET_MESSAGES, FALLBACK_LANGUAGE, STATIC_MESSAGES, message_for
from assistant.core.stages.kill_switch import KillSwitch
from assistant.core.turn import Continue, Reason, Reply, Turn

STATIC_REASONS = (Reason.DISABLED, Reason.BUDGET_REACHED, Reason.RATE_LIMITED, Reason.TOOL_LIMIT)
LANGUAGES = ('es', 'en')
NAME = {'es': 'Clío', 'en': 'Clio'}


def _turn(page_language='en'):
    return Turn(
        conversation_id=uuid.uuid4(),
        message_id=uuid.uuid4(),
        started_at=datetime(2026, 11, 30, 12, 0, tzinfo=UTC),
        question='Who is Nestor?',
        page_language=page_language,
        history=(),
    )


# The catalog


def test_the_catalog_holds_exactly_the_static_reasons_in_both_languages():
    # From phase 6 `budget_reached` has variants, in their own mapping (FR130, AD-54)
    single = {
        (reason, language) for reason in STATIC_REASONS if reason != Reason.BUDGET_REACHED for language in LANGUAGES
    }
    assert set(STATIC_MESSAGES) == single
    assert set(BUDGET_MESSAGES) == {(Reason.BUDGET_REACHED, language) for language in LANGUAGES}


@pytest.mark.parametrize('language', LANGUAGES)
@pytest.mark.parametrize('reason', STATIC_REASONS)
def test_every_text_points_to_the_contact_form_of_its_language_and_no_other_url(reason, language):
    text = message_for(reason, language)
    assert text.strip()
    assert f'/{language}/contact/' in text
    assert re.findall(r'(?:https?://|www\.|/[a-z]{2}/[\w/-]*)', text) == [f'/{language}/contact/']


@pytest.mark.parametrize('language', LANGUAGES)
@pytest.mark.parametrize('reason', STATIC_REASONS)
def test_no_text_gives_rates_dates_or_amounts(reason, language):
    text = message_for(reason, language)
    assert not re.search(r'\d|€|\$|EUR|USD', text.replace(f'/{language}/contact/', ''))


@pytest.mark.parametrize('language', LANGUAGES)
def test_the_disabled_text_names_clio_as_she_is_written_in_its_language(language):
    text = message_for(Reason.DISABLED, language)
    assert NAME[language] in text
    other = NAME['en' if language == 'es' else 'es']
    assert other not in text


def test_spanish_texts_use_tu_not_usted():
    for reason in STATIC_REASONS:
        assert 'usted' not in message_for(reason, 'es').lower()


@pytest.mark.parametrize('language', ['fr', '', 'EN', 'es-ES'])
def test_an_unknown_language_gets_english(language):
    assert FALLBACK_LANGUAGE == 'en'
    for reason in STATIC_REASONS:
        assert message_for(reason, language) == message_for(reason, 'en')


@pytest.mark.parametrize('reason', [Reason.ANSWERED, Reason.ERROR])
def test_a_reason_without_a_text_is_a_caller_bug(reason):
    with pytest.raises(KeyError):
        message_for(reason, 'en')


def test_the_lookup_accepts_the_reasons_string_value():
    assert message_for('disabled', 'es') == message_for(Reason.DISABLED, 'es')


# The stage


@pytest.mark.parametrize('language', LANGUAGES)
def test_switched_off_the_turn_ends_with_the_disabled_text_in_the_page_language(language):
    turn = _turn(language)
    outcome = KillSwitch(enabled=False)(turn)
    assert isinstance(outcome, Reply)
    assert outcome.reason is Reason.DISABLED
    assert outcome.answer == message_for(Reason.DISABLED, language)
    assert outcome.turn == turn


def test_switched_on_the_turn_passes_unchanged():
    turn = _turn()
    outcome = KillSwitch(enabled=True)(turn)
    assert isinstance(outcome, Continue)
    assert outcome.turn is turn
