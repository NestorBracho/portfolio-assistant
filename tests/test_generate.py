"""The `generate` stage (FR2, FR4, AD-8, AD-15): renders the prompt, asks the model, writes the answer."""

import json
import uuid
from datetime import UTC, datetime, timedelta, timezone

import pytest

from assistant.core.ports import Exchange, Knowledge, Usage
from assistant.core.stages.generate import Generate, SystemPrompt, render_datetime
from assistant.core.turn import Continue, Turn
from assistant.prompts.versions import RECORD_PATH, load_current
from tests.fakes import FakeClock, FakeLanguageModel

QUESTION = 'What does Nestor do?'
TEMPLATE = 'Log:\n${log}\nNow: ${current_datetime}\nPage: ${page_language}\n'
PROMPT = SystemPrompt(version='clio-v9', hash='a' * 64, template=TEMPLATE)
HISTORY = tuple(Exchange(question=f'question {n}', answer=f'answer {n}') for n in range(10))
KNOWLEDGE = Knowledge(text='Nestor builds things.', source_ids=('log',))
EARLIER_USAGE = Usage(model_id='claude-haiku-5-5', input_tokens=1, output_tokens=1, stop_reason='end_turn')


def _turn(knowledge=KNOWLEDGE, history=HISTORY, usages=()):
    return Turn(
        conversation_id=uuid.uuid4(),
        message_id=uuid.uuid4(),
        started_at=datetime(2026, 11, 30, 12, 0, tzinfo=UTC),
        question=QUESTION,
        page_language='es',
        history=history,
        knowledge=knowledge,
        usages=usages,
    )


def test_an_answered_turn_carries_the_answer_usage_and_prompt():
    model = FakeLanguageModel(text='He integrates language models.')
    stage = Generate(model, FakeClock(), PROMPT)

    outcome = stage(_turn(usages=(EARLIER_USAGE,)))

    assert isinstance(outcome, Continue)
    assert model.calls == [
        ('Log:\nNestor builds things.\nNow: 2026-11-30T12:00:00+00:00\nPage: es\n', HISTORY, QUESTION)
    ]
    turn = outcome.turn
    assert turn.answer == 'He integrates language models.'
    assert turn.usages == (EARLIER_USAGE, model.completion.usage)
    assert turn.cut_off is False
    assert (turn.prompt_version, turn.prompt_hash) == ('clio-v9', 'a' * 64)


def test_an_answer_stopped_by_the_token_cap_is_kept_and_marked_cut_off():
    usage = Usage(model_id='claude-haiku-5-5', input_tokens=900, output_tokens=300, stop_reason='max_tokens')
    stage = Generate(FakeLanguageModel(text='He integrates lang', usage=usage), FakeClock(), PROMPT)

    turn = stage(_turn()).turn

    assert turn.answer == 'He integrates lang'
    assert turn.cut_off is True


def test_without_knowledge_the_log_slot_is_empty_and_the_model_is_still_called():
    model = FakeLanguageModel()

    Generate(model, FakeClock(), PROMPT)(_turn(knowledge=None))

    assert model.calls[0][0].startswith('Log:\n\nNow: ')


def test_dollar_signs_in_the_log_are_not_read_as_slots():
    model = FakeLanguageModel()
    knowledge = Knowledge(text='Costs $5 and ${page_language}.', source_ids=('log',))

    Generate(model, FakeClock(), PROMPT)(_turn(knowledge=knowledge))

    assert 'Costs $5 and ${page_language}.' in model.calls[0][0]


def test_a_naive_clock_raises_before_calling_the_model():
    model = FakeLanguageModel()
    stage = Generate(model, FakeClock(now=datetime(2026, 11, 30, 12, 0)), PROMPT)

    with pytest.raises(ValueError):
        stage(_turn())
    assert model.calls == []


class ModelFailedError(Exception):
    pass


class FailingModel:
    def complete(self, system_prompt, history, question):
        raise ModelFailedError('the API is down')


def test_a_model_failure_propagates():
    with pytest.raises(ModelFailedError):
        Generate(FailingModel(), FakeClock(), PROMPT)(_turn())


@pytest.mark.parametrize(
    ('now', 'expected'),
    [
        (datetime(2026, 11, 30, 12, 0, tzinfo=UTC), '2026-11-30T12:00:00+00:00'),
        (datetime(2026, 11, 30, 12, 0, 5, 999_999, tzinfo=UTC), '2026-11-30T12:00:05+00:00'),
        (datetime(2026, 11, 30, 13, 0, tzinfo=timezone(timedelta(hours=1))), '2026-11-30T12:00:00+00:00'),
    ],
    ids=['utc', 'microseconds-dropped', 'converted-to-utc'],
)
def test_the_datetime_is_iso_8601_in_utc_to_the_second(now, expected):
    assert render_datetime(now) == expected


def test_the_committed_prompt_renders_fully_with_its_recorded_version_and_hash():
    current = load_current()
    model = FakeLanguageModel()
    stage = Generate(model, FakeClock(), SystemPrompt(current.version, current.hash, current.template))

    turn = stage(_turn()).turn

    rendered = model.calls[0][0]
    assert '${' not in rendered
    assert 'Nestor builds things.' in rendered
    assert '2026-11-30T12:00:00+00:00' in rendered
    record = json.loads(RECORD_PATH.read_text(encoding='utf-8'))
    assert record[turn.prompt_version] == turn.prompt_hash
