"""Story 13.1: `create_contact_request`, the one tool that writes: its schema and server-side validation, its outcomes
through `LeadStore`, and a lead's details kept out of every record, log line and error (FR44, FR46, FR48, FR49;
AD-5, AD-29, AD-33, AD-34, NFR16)."""

import json
import logging
import uuid
from dataclasses import replace
from datetime import UTC, datetime

import pytest

from assistant.core import tools
from assistant.core.ports import (
    Completion,
    Knowledge,
    LeadCreation,
    LeadOutcome,
    LeadRefusal,
    LeadRequest,
    ToolDefinition,
    ToolUse,
    Usage,
)
from assistant.core.runner import Runner, _loggable_fields
from assistant.core.stages.generate import Generate, SystemPrompt
from assistant.core.tools import LEAD_SPEC, InvalidArguments, Outcome, ToolContext
from assistant.core.turn import Continue, ToolCallRecord, Turn
from tests.fakes import LEAD_ID, FakeClock, FakeConversationStore, FakeLanguageModel, FakeLeadStore

NAME = 'Sam Doe'
EMAIL = 'sam.doe@example.com'
COMPANY = 'Example Corp'
MESSAGE = 'A senior Django role, remote.\nCould we talk next week?'
VALID = {'name': NAME, 'email': EMAIL, 'message': MESSAGE, 'visitor_type': 'recruiter', 'company': COMPANY}
DETAILS = (NAME, EMAIL, COMPANY, 'senior Django role', 'example.com')
CONTEXT = ToolContext(uuid.uuid4(), uuid.uuid4(), 'a-keyed-hash')


def _tools(store):
    return {tools.CREATE_CONTACT_REQUEST: tools.create_contact_request(store)}


def _call(arguments, store=None, context=CONTEXT):
    store = FakeLeadStore() if store is None else store
    return tools.execute(_tools(store), ToolUse('toolu_1', tools.CREATE_CONTACT_REQUEST, arguments), context), store


# The schema and the validator


def test_the_schema_admits_the_five_arguments_and_nothing_else():
    schema = LEAD_SPEC.input_schema
    assert schema['additionalProperties'] is False
    assert set(schema['properties']) == {'name', 'email', 'message', 'visitor_type', 'company'}
    assert schema['required'] == ['name', 'email', 'message', 'visitor_type']
    assert schema['properties']['visitor_type']['enum'] == ['recruiter', 'client', 'other']
    assert LEAD_SPEC.recorded == ()


def test_the_validator_trims_and_returns_the_arguments_with_company_optional():
    cleaned = LEAD_SPEC.validate({**VALID, 'name': '  Sam Doe ', 'message': 'Hi\r\nthere'})
    assert cleaned == {**VALID, 'message': 'Hi\nthere'}
    without = {key: value for key, value in VALID.items() if key != 'company'}
    assert LEAD_SPEC.validate(without)['company'] == ''
    assert LEAD_SPEC.validate({**without, 'company': None})['company'] == ''


@pytest.mark.parametrize(
    'email',
    ['sam.doe@example.com', 'sam+jobs@mail.example.org', "o'brien@example.net", 'a@b.example'],
)
def test_a_valid_email_is_accepted(email):
    assert LEAD_SPEC.validate({**VALID, 'email': email})['email'] == email


@pytest.mark.parametrize(
    'email',
    [
        'sam.doe',
        'sam@',
        '@example.com',
        'sam@example',
        'sam doe@example.com',
        'sam@exa_mple.com',
        'sam..d@example.com',
        'sam@example.c0m',
        'sam@@example.com',
        'sam@-example.com',
    ],
)
def test_an_invalid_email_is_refused_without_quoting_it(email):
    with pytest.raises(InvalidArguments) as refused:
        LEAD_SPEC.validate({**VALID, 'email': email})
    assert email not in str(refused.value)
    assert 'email' in str(refused.value)


@pytest.mark.parametrize(
    ('arguments', 'named'),
    [
        ({**VALID, 'name': 'x' * 101}, 'name'),
        ({**VALID, 'company': 'x' * 101}, 'company'),
        ({**VALID, 'message': 'x' * 1001}, 'message'),
        ({**VALID, 'email': 'a' * 250 + '@example.com'}, 'email'),
        ({**VALID, 'name': '   '}, 'name'),
        ({**VALID, 'message': ''}, 'message'),
        ({**VALID, 'name': 'Sam\x00Doe'}, 'name'),
        ({**VALID, 'name': 'Sam\nDoe'}, 'name'),
        ({**VALID, 'company': 'Example‮Corp'}, 'company'),
        ({**VALID, 'message': 'Hi\x1b[31m'}, 'message'),
        ({**VALID, 'message': 'Hi\tthere'}, 'message'),
        ({**VALID, 'visitor_type': 'curious'}, 'visitor_type'),
        ({**VALID, 'name': 42}, 'name'),
        ({key: value for key, value in VALID.items() if key != 'email'}, 'email'),
    ],
)
def test_a_bad_argument_is_refused_naming_it_never_its_value(arguments, named):
    with pytest.raises(InvalidArguments) as refused:
        LEAD_SPEC.validate(arguments)
    assert named in str(refused.value)
    for detail in (NAME, EMAIL, COMPANY, 'xxxxxxxxxx', 'curious'):
        assert detail not in str(refused.value)


def test_an_unexpected_argument_is_refused_without_echoing_its_name():
    with pytest.raises(InvalidArguments) as refused:
        LEAD_SPEC.validate({**VALID, 'phone +34 600 000 000': 'x'})
    assert '600' not in str(refused.value)


@pytest.mark.parametrize('arguments', [None, [], 'Sam Doe, sam.doe@example.com'])
def test_arguments_that_are_not_an_object_are_refused(arguments):
    with pytest.raises(InvalidArguments) as refused:
        LEAD_SPEC.validate(arguments)
    assert EMAIL not in str(refused.value)


# Running it


def test_a_created_lead_is_ok_and_its_record_keeps_the_name_outcome_and_lead_id_only():
    executed, store = _call(VALID)
    assert executed.record == ToolCallRecord(name='create_contact_request', outcome=Outcome.OK, lead_id=str(LEAD_ID))
    assert executed.output.is_error is False
    assert executed.output.content == tools.LEAD_CREATED_MESSAGE
    assert executed.sections == ()
    (request,) = store.requests
    assert request == LeadRequest(
        conversation_id=CONTEXT.conversation_id,
        message_id=CONTEXT.message_id,
        visitor_key='a-keyed-hash',
        visitor_type='recruiter',
        name=NAME,
        email=EMAIL,
        message=MESSAGE,
        company=COMPANY,
    )
    record = json.dumps(executed.record.as_dict())
    for detail in DETAILS:
        assert detail not in record


def test_a_duplicate_is_ok_and_creates_nothing():
    executed, _ = _call(VALID, FakeLeadStore(LeadCreation(LeadOutcome.DUPLICATE)))
    assert executed.record == ToolCallRecord(name='create_contact_request', outcome=Outcome.OK)
    assert executed.output.content == tools.LEAD_DUPLICATE_MESSAGE


@pytest.mark.parametrize('refusal', list(LeadRefusal))
def test_a_refusal_is_refused_and_tells_the_model_why_in_words_it_can_pass_on(refusal):
    executed, _ = _call(VALID, FakeLeadStore(LeadCreation(LeadOutcome.REFUSED, refusal=refusal)))
    assert executed.record == ToolCallRecord(name='create_contact_request', outcome=Outcome.REFUSED)
    assert executed.output.content == tools.LEAD_REFUSED_MESSAGES[refusal]
    # The visitor learns nothing of the limits' values, and nobody is told they did not qualify
    assert not any(char.isdigit() for char in executed.output.content)
    assert 'qualif' not in executed.output.content


def test_an_invalid_call_never_reaches_the_store_and_keeps_no_argument():
    executed, store = _call({**VALID, 'email': 'not-an-email'})
    assert store.requests == []
    assert executed.record == ToolCallRecord(name='create_contact_request', outcome=Outcome.INVALID)
    assert executed.output.is_error is True


def test_a_store_failure_is_failed_and_neither_the_output_nor_the_log_carries_the_details(caplog):
    error = RuntimeError(f'duplicate key value violates unique constraint: email={EMAIL} name={NAME}')
    with caplog.at_level(logging.WARNING):
        executed, _ = _call(VALID, FakeLeadStore(error=error))
    assert executed.record == ToolCallRecord(name='create_contact_request', outcome=Outcome.FAILED)
    assert executed.output.content == tools.LEAD_FAILED_MESSAGE
    logged = caplog.text + ''.join(json.dumps(record.__dict__, default=str) for record in caplog.records)
    for detail in DETAILS:
        assert detail not in logged


def test_without_the_turns_context_the_tool_fails_and_writes_nothing():
    # The MCP server calls with no context; it never serves this tool, and if it did, nothing would be written
    executed, store = _call(VALID, context=None)
    assert executed.record.outcome == Outcome.FAILED
    assert store.requests == []


def test_a_lead_request_prints_no_detail():
    request = LeadRequest(uuid.uuid4(), uuid.uuid4(), 'a-keyed-hash', 'client', NAME, EMAIL, MESSAGE, COMPANY)
    for detail in (*DETAILS, 'a-keyed-hash'):
        assert detail not in repr(request)
    assert 'a-keyed-hash' not in repr(CONTEXT)


# Through the tool loop and the runner


def _usage(stop):
    return Usage(model_id='claude-haiku-5-5', input_tokens=10, output_tokens=5, stop_reason=stop)


def test_the_loop_passes_the_turns_ids_and_visitor_key_and_the_runner_saves_only_the_lead_id(caplog):
    leads = FakeLeadStore()
    model = FakeLanguageModel(
        script=[
            Completion('', _usage('tool_use'), (ToolUse('toolu_1', 'create_contact_request', VALID),)),
            Completion('Done: Nestor has your details.', _usage('end_turn')),
        ]
    )
    store = FakeConversationStore()
    generate = Generate(
        model,
        FakeClock(),
        SystemPrompt('clio-v12', 'a' * 64, 'Log: ${log}'),
        tools=(tools.create_contact_request(leads),),
        definitions=(ToolDefinition('create_contact_request', 'L.', {}),),
    )

    def knowledge(turn):
        return Continue(replace(turn, knowledge=Knowledge(text='The core.', source_ids=('log',))))

    runner = Runner(store, FakeClock(), (knowledge, generate))
    runner.run('Yes, pass them on.', 'en', visitor_key='a-keyed-hash')

    (record,) = store.saved
    turn = record.turn
    (request,) = leads.requests
    assert (request.conversation_id, request.message_id, request.visitor_key) == (
        turn.conversation_id,
        turn.message_id,
        'a-keyed-hash',
    )
    assert turn.tool_calls == (ToolCallRecord(name='create_contact_request', outcome=Outcome.OK, lead_id=str(LEAD_ID)),)
    # AD-5's fallback line holds the same record, and never the visitor key
    line = json.dumps(_loggable_fields(record, 'OperationalError'))
    for detail in (*DETAILS, 'a-keyed-hash'):
        assert detail not in line
    assert str(LEAD_ID) in line


def test_the_turn_holds_the_visitor_key_but_never_prints_it():
    turn = Turn(
        conversation_id=uuid.uuid4(),
        message_id=uuid.uuid4(),
        started_at=datetime(2026, 12, 5, tzinfo=UTC),
        question='Hi',
        page_language='en',
        history=(),
        visitor_key='a-keyed-hash',
    )
    assert turn.visitor_key == 'a-keyed-hash'
    assert 'a-keyed-hash' not in repr(turn)
