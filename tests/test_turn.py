import dataclasses
import uuid
from datetime import UTC, datetime

import pytest

from assistant.core.turn import RUNNER, Continue, Reason, Reply, Turn

STAGE_WRITERS = {'budget', 'input_guardrail', 'router', 'cache', 'knowledge', 'generate'}
RUNNER_FIELDS = {
    'conversation_id',
    'message_id',
    'started_at',
    'question',
    'page_language',
    'visitor_key',
    'history_events',
    'catalog_version',
    'trigger',
    'history',
    'page_path',
    'page_title',
    'page_section',
    'page_fragment',
    'memory',
    'memory_offered',
    'memory_offer',
    'memory_offer_line',
    'guard_version',
    'guard_hash',
    'complex_before',
    'strong_turns_before',
    'cache_write',
}


def _turn():
    return Turn(
        conversation_id=uuid.uuid4(),
        message_id=uuid.uuid4(),
        started_at=datetime(2026, 11, 30, tzinfo=UTC),
        question='Hello?',
        page_language='en',
        history=(),
    )


def test_every_field_declares_one_writer():
    for field in dataclasses.fields(Turn):
        assert field.metadata.get('writer') in STAGE_WRITERS | {RUNNER}, f'{field.name} declares no known writer'


def test_the_runner_writes_exactly_its_fields():
    assert {field.name for field in dataclasses.fields(Turn) if field.metadata['writer'] == RUNNER} == RUNNER_FIELDS


def test_every_stage_written_field_has_a_default():
    for field in dataclasses.fields(Turn):
        if field.metadata['writer'] != RUNNER:
            has_default = field.default is not dataclasses.MISSING or field.default_factory is not dataclasses.MISSING
            assert has_default, f'{field.name} is written by a stage and needs a default'


def test_stage_written_fields_start_empty():
    turn = _turn()
    assert turn.month_spend_eur is None
    assert turn.knowledge is None
    assert turn.answer is None
    assert turn.usages == ()
    assert turn.cut_off is False
    assert turn.cited_source_ids == ()
    assert turn.prompt_version is None
    assert turn.prompt_hash is None
    assert (turn.tool_calls, turn.tool_sections) == ((), ())


def test_only_generate_writes_the_tool_calls_and_their_sections():
    writers = {field.name: field.metadata['writer'] for field in dataclasses.fields(Turn)}
    assert (writers['tool_calls'], writers['tool_sections']) == ('generate', 'generate')


def test_only_generate_writes_the_cited_source_ids():
    [field] = [field for field in dataclasses.fields(Turn) if field.name == 'cited_source_ids']
    assert field.metadata['writer'] == 'generate'


def test_the_turn_is_frozen():
    with pytest.raises(dataclasses.FrozenInstanceError):
        _turn().answer = 'changed'


def test_reason_is_a_closed_set():
    assert {reason.value for reason in Reason} == {
        'answered',
        'disabled',
        'budget_reached',
        'rate_limited',
        'tool_limit',
        'injection',
        'off_topic',
        'withheld',
        'error',
    }


@pytest.mark.parametrize('reason', [reason for reason in Reason if reason is not Reason.ERROR])
def test_reply_accepts_every_reason_but_error(reason):
    assert Reply(_turn(), 'static', reason).reason is reason


@pytest.mark.parametrize('reason', [Reason.ERROR, 'error', 'not_a_reason'])
def test_reply_rejects_error_and_unknown_reasons(reason):
    with pytest.raises(ValueError):
        Reply(_turn(), 'oops', reason)


def test_reply_normalises_a_string_reason():
    assert Reply(_turn(), 'off', 'disabled').reason is Reason.DISABLED


def test_continue_carries_the_turn():
    turn = _turn()
    assert Continue(turn).turn is turn
