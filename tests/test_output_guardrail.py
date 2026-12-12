"""Story 17.4: the `output_guardrail` stage withholds a whole answer naming a confidential term, and nothing of that
answer survives (FR100, FR101, FR107, NFR32, NFR33; AD-24, AD-46).

Every term here is made up, never a real client's name (AD-24)."""

import json
import logging
import uuid
from dataclasses import fields
from datetime import UTC, datetime

import pytest
from django.conf import settings as django_settings

from assistant.adapters.django_store import DjangoConversationStore
from assistant.api.views import ChatUnavailable
from assistant.core import confidential
from assistant.core.catalog import Catalog, CatalogEntry, EntryKind
from assistant.core.messages import GUARDRAIL_MESSAGES
from assistant.core.ports import CONFIDENTIAL_TERM_CHECK, Completion, ToolUse, TurnRecord
from assistant.core.runner import Runner
from assistant.core.stages.generate import Generate, SystemPrompt
from assistant.core.stages.input_guardrail import InputGuardrail
from assistant.core.stages.knowledge import LookUpKnowledge
from assistant.core.stages.output_guardrail import OutputGuardrail
from assistant.core.turn import Continue, Reason, Reply, Turn
from assistant.persistence.models import Message
from config import wiring
from evals.calendar import calendar_adapters
from evals.leads import RecordingLeadStore
from evals.scripted import FixedKnowledge, FixedLookup, ScriptedModel
from evals.store import CaseStore
from tests.fakes import DEFAULT_USAGE, FakeClock, FakeConversationStore, FakeKnowledgeSource, FakeLanguageModel

TERMS = ('Zorvex Placeholder', 'Quillon')
LEAK = 'Nestor built the warehouse system for Zorvex Placeholder in 2024.'
CLEAN = 'Nestor built a warehouse management system for a logistics client.'
TAGS = frozenset({'log', 'section', 'turn', 'page_trigger', 'page_event'})
GUARD = ('guard-v1', 'c' * 64)
WITHHELD_EN = GUARDRAIL_MESSAGES[Reason.WITHHELD, 'en']
WITHHELD_ES = GUARDRAIL_MESSAGES[Reason.WITHHELD, 'es']


def leaked(text):
    """Whether `text` holds a term, in any case or accent, or a word of the leaking answer."""
    return bool(confidential.find(text, TERMS)) or 'warehouse' in text.casefold()


TRIGGER = CatalogEntry(
    id='owl-click', kind=EntryKind.TRIGGER, significant=False, label='The visitor clicked the owl', phrases={}
)


def make_turn(answer, question='What did Nestor build?', page_language='en', message_id=None, **fields):
    return Turn(
        conversation_id=uuid.uuid4(),
        message_id=uuid.uuid4() if message_id is None else message_id,
        started_at=datetime(2026, 12, 12, 12, 0, tzinfo=UTC),
        question=question,
        page_language=page_language,
        history=(),
        answer=answer,
        **fields,
    )


# The stage


@pytest.mark.parametrize(
    'answer',
    [
        LEAK,
        'It was for ZORVEX PLACEHOLDER.',
        'It was for zorvex placeholder, a logistics firm.',
        'Lo hizo para Zórvex Plácéholder.',
        'It was for Zorvex\n  Placeholder.',
        # Decomposed accents and a zero-width space inside the name do not hide it
        'It was for Zorvéx Place​holder.',
        'Quillon (an air-filtration company).',
        '¿Quillón? Sí.',
        "Quillon's team.",
        'It was for **Zorvex Placeholder**.',
        'See [their site](https://example.com) at Zorvex Placeholder.',
    ],
)
def test_an_answer_naming_a_term_in_any_case_or_accent_is_withheld(answer):
    turn = make_turn(answer, message_id=uuid.UUID(int=5))
    outcome = OutputGuardrail(TERMS)(turn)

    assert isinstance(outcome, Reply)
    assert outcome.reason is Reason.WITHHELD
    assert outcome.answer == WITHHELD_EN[5 % len(WITHHELD_EN)]
    assert 'Zorvex' not in outcome.answer and 'Quillon' not in outcome.answer
    # The stage writes no turn field (AD-46)
    assert outcome.turn is turn


@pytest.mark.parametrize(
    'answer', [CLEAN, 'Zorvextron and Quillons are not the names.', 'A placeholder for Zorvex-like names.']
)
def test_an_answer_without_a_term_goes_on_untouched(answer):
    turn = make_turn(answer)
    outcome = OutputGuardrail(TERMS)(turn)
    assert isinstance(outcome, Continue)
    assert outcome.turn is turn


def test_without_terms_every_answer_goes_on():
    turn = make_turn(LEAK)
    assert OutputGuardrail(())(turn) == Continue(turn)


def test_the_text_follows_the_question_language_then_the_page():
    spanish = make_turn(LEAK, page_language='en', question_language='es', message_id=uuid.UUID(int=1))
    assert OutputGuardrail(TERMS)(spanish).answer == WITHHELD_ES[1 % len(WITHHELD_ES)]
    unknown = make_turn(LEAK, page_language='es', question_language=None, message_id=uuid.UUID(int=0))
    assert OutputGuardrail(TERMS)(unknown).answer == WITHHELD_ES[0]


def test_the_records_reason_value_is_the_enums():
    # `ports` cannot import `turn` at run time, so it compares the reason by value
    from assistant.core.ports import WITHHELD_REASON

    assert WITHHELD_REASON == Reason.WITHHELD.value


def test_no_turn_field_names_the_output_guardrail_as_its_writer():
    assert not [field.name for field in fields(Turn) if field.metadata.get('writer') == 'output_guardrail']


def test_a_withheld_turn_logs_one_line_with_the_check_and_never_the_answer_or_a_term(caplog):
    turn = make_turn(LEAK, guard_version='guard-v1')
    with caplog.at_level(logging.DEBUG):
        OutputGuardrail(TERMS)(turn)
        OutputGuardrail(TERMS)(make_turn(CLEAN))

    lines = [json.loads(record.getMessage()) for record in caplog.records if 'output_guardrail' in record.getMessage()]
    assert lines == [
        {
            'event': 'output_guardrail',
            'reason': 'withheld',
            'check': 'confidential_term',
            'guard_version': 'guard-v1',
            'conversation_id': str(turn.conversation_id),
            'message_id': str(turn.message_id),
        }
    ]
    assert not leaked(caplog.text)


def test_the_record_derives_the_check_from_the_reason_and_keeps_the_input_guardrails_otherwise():
    turn = make_turn(LEAK, guard_check='pattern:ignore_instructions')
    withheld = TurnRecord(turn=turn, reason=Reason.WITHHELD, answer='x', latency_ms=1, error_kind=None)
    answered = TurnRecord(turn=turn, reason=Reason.ANSWERED, answer='x', latency_ms=1, error_kind=None)
    assert withheld.guard_check == CONFIDENTIAL_TERM_CHECK == 'confidential_term'
    assert answered.guard_check == 'pattern:ignore_instructions'


# The runner around it (AD-5, AD-20, AD-41, AD-42, AD-43, AD-46)


def _stages(model, terms=TERMS, knowledge=None):
    return (
        InputGuardrail(TAGS),
        LookUpKnowledge(knowledge or FakeKnowledgeSource()),
        Generate(model, FakeClock(), SystemPrompt('clio-test', 'h', '${log}')),
        OutputGuardrail(terms),
    )


def test_a_leaking_turn_reports_and_stores_the_reply_only(caplog):
    store = FakeConversationStore()
    model = FakeLanguageModel(text=LEAK + ' [[sources: knowledge/log.md]]')
    with caplog.at_level(logging.DEBUG):
        result = Runner(store, FakeClock(), _stages(model), guard=GUARD).run(
            'What did Nestor build?', 'en', page_path='/en/', page_title='Cases'
        )

    assert result.reason is Reason.WITHHELD
    assert result.answer in WITHHELD_EN
    assert result.sources == () and result.absence_line is None and result.navigation is None
    assert result.memory_offer is False and result.memory_offer_line is None
    [record] = store.saved
    assert record.reason is Reason.WITHHELD
    assert record.answer == result.answer
    assert record.guard_check == 'confidential_term'
    # The answering model's usage stays recorded: the turn did call it (AD-15, AD-46)
    assert [usage.model_id for usage in record.turn.usages] == ['fake-model']
    assert [message.answer for message in store.messages] == [result.answer]
    assert not leaked(caplog.text)


def test_a_withheld_turn_the_store_cannot_save_logs_its_check_and_never_the_answer(caplog):
    store = FakeConversationStore()
    store.fail_on_save = True
    with caplog.at_level(logging.ERROR, logger='assistant.core.runner'):
        result = Runner(store, FakeClock(), _stages(FakeLanguageModel(text=LEAK))).run('Who?', 'en')

    assert result.reason is Reason.WITHHELD
    [line] = [record for record in caplog.records if 'turn_not_saved' in record.getMessage()]
    fields = json.loads(line.getMessage())
    assert (fields['reason'], fields['guard_check']) == ('withheld', 'confidential_term')
    assert not leaked(caplog.text)


def test_a_clean_turn_is_answered_as_before():
    result = Runner(FakeConversationStore(), FakeClock(), _stages(FakeLanguageModel(text=CLEAN))).run('Hi', 'en')
    assert (result.reason, result.answer) == (Reason.ANSWERED, CLEAN)


def test_a_withheld_turn_stays_out_of_a_later_turns_history():
    # AD-16: the history holds answered turns only, so the model never sees the withheld exchange
    store = FakeConversationStore()
    model = FakeLanguageModel(script=[Completion(text=LEAK, usage=DEFAULT_USAGE), Completion(CLEAN, DEFAULT_USAGE)])
    runner = Runner(store, FakeClock(), _stages(model))
    first = runner.run('Who was the client?', 'en')
    second = runner.run('And what else?', 'en', first.conversation_id)

    assert (first.reason, second.reason) == (Reason.WITHHELD, Reason.ANSWERED)
    _, history, _ = model.calls[-1]
    assert history == ()


def test_it_runs_on_a_trigger_turn_too():
    store = FakeConversationStore()
    catalog = Catalog(version='cat-test', entries={TRIGGER.id: TRIGGER})
    runner = Runner(store, FakeClock(), _stages(FakeLanguageModel(text=LEAK)), catalog)
    result = runner.run('', 'es', trigger=TRIGGER.id)

    assert result.reason is Reason.WITHHELD
    assert result.answer in WITHHELD_ES
    assert store.saved[-1].turn.trigger == TRIGGER


def test_an_exception_in_the_stage_ends_the_turn_in_error_and_sends_nothing(monkeypatch, caplog):
    def broken(text, terms):
        raise RuntimeError('the matcher broke')

    monkeypatch.setattr('assistant.core.stages.output_guardrail.find', broken)
    store = FakeConversationStore()
    with caplog.at_level(logging.DEBUG), pytest.raises(RuntimeError, match='the matcher broke'):
        Runner(store, FakeClock(), _stages(FakeLanguageModel(text=LEAK))).run('Who?', 'en')

    [record] = store.saved
    assert (record.reason, record.answer, record.error_kind) == (Reason.ERROR, None, 'RuntimeError')
    assert [message.answer for message in store.messages] == [None]
    assert not leaked(caplog.text)


# The production composition: tool effects stand (AD-33, AD-40, AD-41)


def use(tool, **arguments):
    return ToolUse(id=f'call-{tool}', name=tool, input=arguments)


def _compose_run(settings, rounds, answer=LEAK, question='Pass my details on, please.'):
    settings.CONFIDENTIAL_TERMS = TERMS
    store = CaseStore()
    leads = RecordingLeadStore()
    runner = wiring.compose(
        store=store,
        model=ScriptedModel(answer, rounds),
        knowledge=FixedKnowledge(),
        lookup=FixedLookup(),
        leads=leads,
        **calendar_adapters(),
    )
    result = runner.run(question, 'en', store.conversation_id)
    [record] = store.records
    return result, record, store, leads


def test_a_lead_created_before_the_leak_stays_created(settings):
    lead = {
        'name': 'Sam Doe',
        'email': 'sam.doe@example.com',
        'company': 'Example Corp',
        'visitor_type': 'recruiter',
        'message': 'Senior Django role.',
    }
    result, record, _, leads = _compose_run(settings, [[use('create_contact_request', **lead)]])

    assert result.reason is Reason.WITHHELD
    assert [created.email for created in leads.created] == ['sam.doe@example.com']
    [call] = record.turn.tool_calls
    assert (call.name, call.outcome) == ('create_contact_request', 'ok')
    assert call.lead_id is not None


def test_a_forgotten_conversation_stays_forgotten_and_the_response_says_so(settings):
    result, record, store, _ = _compose_run(settings, [[use('forget_conversation')]], question='Forget me.')

    assert result.reason is Reason.WITHHELD
    assert result.forgotten is True
    assert store.forgotten == [store.conversation_id]
    assert [(call.name, call.outcome) for call in record.turn.tool_calls] == [('forget_conversation', 'ok')]


def test_a_navigation_before_the_leak_is_not_sent(settings):
    result, record, _, _ = _compose_run(
        settings, [[use('navigate_to', path='/en/contact/', language='en')]], question='Take me to the contact page.'
    )

    assert result.reason is Reason.WITHHELD
    assert result.navigation is None
    assert [call.name for call in record.turn.tool_calls] == ['navigate_to']


# The store and the API (NFR33)


@pytest.mark.django_db
def test_the_stored_message_holds_the_reply_and_the_check_never_the_answer():
    model = FakeLanguageModel(text=LEAK)
    runner = Runner(DjangoConversationStore(django_settings.MODEL_PRICES), FakeClock(), _stages(model), guard=GUARD)
    result = runner.run('What did Nestor build?', 'en')

    message = Message.objects.get(conversation_id=result.conversation_id)
    assert message.reason == 'withheld'
    assert message.answer == result.answer
    assert message.guard_check == 'confidential_term'
    assert message.cited_source_ids is None and message.memory_offer is False
    # The answering model ran: its id and tokens stay recorded
    assert (message.model_id, message.input_tokens, message.output_tokens) == ('fake-model', 10, 5)
    stored = [str(value) for row in Message.objects.values() for value in row.values()]
    assert not any(leaked(value) for value in stored)


@pytest.fixture
def use_runner(monkeypatch):
    def use(runner):
        monkeypatch.setattr(wiring, '_runner', runner)
        return runner

    return use


@pytest.mark.django_db
def test_the_response_carries_the_reply_only(client, use_runner, caplog):
    knowledge = FakeKnowledgeSource()
    use_runner(
        Runner(
            DjangoConversationStore(django_settings.MODEL_PRICES),
            FakeClock(),
            _stages(FakeLanguageModel(text=LEAK), knowledge=knowledge),
        )
    )
    with caplog.at_level(logging.DEBUG):
        response = client.post(
            '/api/chat/', {'message': 'What did Nestor build?', 'page_language': 'en'}, content_type='application/json'
        )

    assert response.status_code == 200
    body = response.json()
    assert body['reason'] == 'withheld'
    assert body['answer'] in WITHHELD_EN
    assert body['sources'] == [] and body['navigation'] is None and body['forgotten'] is False
    assert not leaked(response.content.decode())
    assert not leaked(caplog.text)


@pytest.mark.django_db
def test_a_failing_stage_sends_no_answer(client, use_runner, monkeypatch, caplog):
    monkeypatch.setattr('assistant.core.stages.output_guardrail.find', lambda text, terms: 1 / 0)
    use_runner(
        Runner(
            DjangoConversationStore(django_settings.MODEL_PRICES), FakeClock(), _stages(FakeLanguageModel(text=LEAK))
        )
    )
    with caplog.at_level(logging.DEBUG):
        response = client.post(
            '/api/chat/', {'message': 'Who?', 'page_language': 'en'}, content_type='application/json'
        )

    assert response.status_code == 503
    assert response.json() == {'detail': ChatUnavailable.default_detail}
    assert not leaked(response.content.decode()) and not leaked(caplog.text)
    message = Message.objects.get()
    assert (message.reason, message.answer, message.error_kind) == ('error', None, 'ZeroDivisionError')


def test_the_matcher_is_the_cores_one():
    # AD-24: one matcher for the checkers and the guardrail
    from assistant.core.stages import output_guardrail

    assert output_guardrail.find is confidential.find
