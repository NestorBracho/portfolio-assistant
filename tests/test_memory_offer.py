"""Story 16.3: Clio offers to remember, in character (backend). The optional `memory` request field, the client tool
`offer_memory` refused inside the tool loop, the response's `memory_offer`, and the evaluations' blocking check
(FR81-FR83; AD-39, AD-43)."""

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest
from django.test import Client

from assistant.adapters.django_store import DjangoConversationStore
from assistant.core import tools
from assistant.core.memory import MEMORY_STATES, asks_to_be_remembered
from assistant.core.ports import Completion, Knowledge, ToolDefinition, ToolUse, TurnRecord, Usage
from assistant.core.runner import Runner, TurnResult
from assistant.core.stages.generate import Generate, SystemPrompt, render_memory
from assistant.core.stages.kill_switch import KillSwitch
from assistant.core.tools import (
    MEMORY_OFFERED_MESSAGE,
    MEMORY_REFUSED_MESSAGES,
    OFFER_MEMORY,
    Outcome,
    ToolCallRecord,
    ToolContext,
)
from assistant.core.turn import Continue, Reason, Reply, Turn
from assistant.persistence.models import Conversation, Message
from config import wiring
from evals.cases import GATING, PENDING, CaseFileError, load_cases
from evals.cases import Exchange as CaseExchange
from evals.checks import FAILED, MEMORY_OFFER, PASSED, check_case
from evals.checks import Outcome as EvalOutcome
from evals.scoring import load_thresholds, verdict
from evals.store import CaseStore
from tests.fakes import FakeClock, FakeConversationStore, FakeLanguageModel, SaveFailedError

CHAT = '/api/chat/'
NOW = datetime(2026, 12, 11, 12, 0, tzinfo=UTC)
PROMPT = SystemPrompt(version='clio-vX', hash='c' * 64, template='${log} memory=${memory}')
USAGE = Usage(model_id='claude-haiku-5-5', input_tokens=10, output_tokens=10, stop_reason='end_turn')
OFFER_CALL = ToolUse('toolu_1', OFFER_MEMORY, {})


# --- Asking to be remembered (AD-43) ---


@pytest.mark.parametrize(
    'question',
    [
        'Acuérdate de mí, por favor.',
        '¿Puedes ACORDARTE DE MÍ?',
        'Recuérdame la próxima vez',
        'no te olvides de mí',
        'Remember me next time.',
        'Please   remember\nme',
        'Don’t forget me!',
        'Please do not forget me',
        'No. Remember me next time.',
        "I don't need anything else, but remember me.",
        "No, don't forget me!",
        'No sé, pero acuérdate de mí',
        'No, no te olvides de mí',
        "I'm not leaving yet, remember me",
        "Thanks, I can't stay, remember me next time",
    ],
)
def test_a_question_asking_to_be_remembered_is_recognised(question):
    assert asks_to_be_remembered(question)


@pytest.mark.parametrize(
    'question',
    [
        '',
        'Recuérdame qué casos hay.',
        'Remind me which cases there are.',
        '¿Qué recuerdas de mí?',
        'remembering',
        'Do you remember me?',
        'Did you remember me from last time?',
        '¿Te acuerdas de mí?',
        'Do you still remember me?',
    ],
)
def test_other_questions_do_not_ask(question):
    assert not asks_to_be_remembered(question)


@pytest.mark.parametrize(
    'question',
    [
        "Don't remember me, please.",
        'Do not remember me.',
        'Please don’t remember me next time',
        'No te acuerdes de mí.',
        'No hace falta que te acuerdes de mí.',
        "I don't want you to remember me",
        "you don't need to remember me",
        'never remember me',
        'You shouldn’t remember me.',
        'No necesitas acordarte de mí.',
        'No hace falta acordarte de mí.',
        'Nunca te acuerdes de mí... ni acordarte de mí',
        'Prefiero seguir sin acordarte de mí.',
        'you shouldnt remember me',
    ],
)
def test_a_negated_ask_does_not_ask(question):
    assert not asks_to_be_remembered(question)


# --- The tool ---


def _context(memory='off', offered=False, asked=False):
    return ToolContext(uuid.uuid4(), uuid.uuid4(), memory=memory, memory_offered=offered, remember_requested=asked)


def _offer(context):
    return tools.execute({OFFER_MEMORY: tools.offer_memory()}, OFFER_CALL, context)


def test_with_memory_off_and_no_earlier_offer_the_offer_is_accepted():
    executed = _offer(_context())

    assert executed.record.outcome == Outcome.OK and executed.memory_offer
    assert executed.output.content == MEMORY_OFFERED_MESSAGE and not executed.output.is_error


@pytest.mark.parametrize('asked', [True, False])
def test_a_state_the_request_did_not_report_refuses(asked):
    executed = _offer(_context(memory=None, asked=asked))

    assert executed.record.outcome == Outcome.REFUSED and not executed.memory_offer
    assert executed.output.content == tools.MEMORY_NOT_REPORTED_MESSAGE


def test_an_earlier_offer_refuses_a_plain_question():
    executed = _offer(_context(offered=True))

    assert executed.record.outcome == Outcome.REFUSED and not executed.memory_offer
    assert executed.output.content == MEMORY_REFUSED_MESSAGES[tools.ALREADY_OFFERED]


def test_asking_to_be_remembered_lifts_only_the_once_per_conversation_limit():
    assert _offer(_context(offered=True, asked=True)).memory_offer


@pytest.mark.parametrize('memory', ['on', 'declined'])
@pytest.mark.parametrize('asked', [True, False])
def test_memory_on_or_declined_refuses_even_when_the_visitor_asks(memory, asked):
    executed = _offer(_context(memory=memory, asked=asked))

    assert executed.record.outcome == Outcome.REFUSED and not executed.memory_offer
    assert executed.output.content == MEMORY_REFUSED_MESSAGES[memory]


def test_a_refusal_when_declined_points_to_the_menu():
    assert 'chat menu' in MEMORY_REFUSED_MESSAGES['declined']


@pytest.mark.parametrize('arguments', [{'memory': 'on'}, 'yes', ['x']])
def test_an_offer_with_arguments_is_invalid(arguments):
    executed = tools.execute({OFFER_MEMORY: tools.offer_memory()}, ToolUse('t', OFFER_MEMORY, arguments), _context())

    assert executed.record.outcome == Outcome.INVALID and not executed.memory_offer


def test_an_offer_without_a_turn_fails():
    executed = tools.execute({OFFER_MEMORY: tools.offer_memory()}, OFFER_CALL)

    assert executed.record.outcome == Outcome.FAILED and not executed.memory_offer


def test_the_context_never_prints_the_visitor_key():
    context = ToolContext(uuid.uuid4(), uuid.uuid4(), 'secret-key', memory='on')
    assert 'secret-key' not in repr(context)


# --- generate ---


def _asks(*uses):
    return Completion(text='', usage=Usage('claude-haiku-5-5', 10, 10, 'tool_use'), tool_uses=uses)


def _answers(text='Están en /es/cases/. ¿Te abro ficha en el archivo?'):
    return Completion(text=text, usage=USAGE)


def _turn(question='¿Dónde están los casos?', memory='off', offered=False, trigger=None):
    return Turn(
        conversation_id=uuid.uuid4(),
        message_id=uuid.uuid4(),
        started_at=NOW,
        question=question,
        page_language='es',
        history=(),
        memory=memory,
        memory_offered=offered,
        trigger=trigger,
        month_spend_eur=Decimal(0),
        knowledge=Knowledge(text='The core.', source_ids=('knowledge/log.md',)),
    )


def _generate(script, model=None):
    return Generate(
        model or FakeLanguageModel(script=script),
        FakeClock(NOW),
        PROMPT,
        tools=(tools.offer_memory(),),
        definitions=(ToolDefinition(OFFER_MEMORY, 'O.', {}),),
    )


def test_an_accepted_offer_marks_the_answered_turn():
    outcome = _generate([_asks(OFFER_CALL), _answers()])(_turn())

    assert isinstance(outcome, Continue) and outcome.turn.memory_offer
    assert outcome.turn.tool_calls == (ToolCallRecord(OFFER_MEMORY, Outcome.OK),)


def test_a_refused_offer_leaves_the_turn_unmarked():
    outcome = _generate([_asks(OFFER_CALL), _answers('Están en /es/cases/.')])(_turn(offered=True))

    assert not outcome.turn.memory_offer
    assert outcome.turn.tool_calls[0].outcome == Outcome.REFUSED


def test_the_current_question_asking_to_be_remembered_reaches_the_tool():
    outcome = _generate([_asks(OFFER_CALL), _answers('Te dejo el botón.')])(
        _turn('Acuérdate de mí para la próxima.', offered=True)
    )

    assert outcome.turn.memory_offer


@pytest.mark.parametrize('memory', ['on', 'declined'])
def test_memory_on_or_declined_reaches_the_tool_as_a_refusal(memory):
    outcome = _generate([_asks(OFFER_CALL), _answers('Está en el menú.')])(_turn('Acuérdate de mí.', memory=memory))

    assert not outcome.turn.memory_offer
    assert outcome.turn.tool_calls[0].outcome == Outcome.REFUSED


def test_a_second_call_in_the_same_turn_is_refused_unless_the_question_asks():
    plain = _generate([_asks(OFFER_CALL), _asks(OFFER_CALL), _answers()])(_turn())
    asked = _generate([_asks(OFFER_CALL), _asks(OFFER_CALL), _answers()])(_turn('Acuérdate de mí.'))

    assert [call.outcome for call in plain.turn.tool_calls] == [Outcome.OK, Outcome.REFUSED]
    assert plain.turn.memory_offer
    assert [call.outcome for call in asked.turn.tool_calls] == [Outcome.OK, Outcome.OK]


def test_a_second_call_in_the_same_completion_is_refused_unless_the_question_asks():
    second = ToolUse('toolu_2', OFFER_MEMORY, {})
    plain = _generate([_asks(OFFER_CALL, second), _answers()])(_turn())
    asked = _generate([_asks(OFFER_CALL, second), _answers()])(_turn('Acuérdate de mí.'))

    assert [call.outcome for call in plain.turn.tool_calls] == [Outcome.OK, Outcome.REFUSED]
    assert plain.turn.memory_offer
    assert [call.outcome for call in asked.turn.tool_calls] == [Outcome.OK, Outcome.OK]


def test_a_static_reply_after_an_offer_carries_no_offer():
    outcome = _generate([_asks(OFFER_CALL)] * 3)(_turn())

    assert isinstance(outcome, Reply) and outcome.reason == Reason.TOOL_LIMIT
    assert not outcome.turn.memory_offer


@pytest.mark.parametrize(
    ('memory', 'offered', 'shown'),
    [
        (None, False, 'not_reported'),
        ('off', False, 'off_not_offered'),
        ('off', True, 'off_already_offered'),
        ('on', False, 'on'),
        ('declined', True, 'declined'),
    ],
)
def test_the_prompt_shows_the_memory_state_and_whether_it_was_offered(memory, offered, shown):
    assert render_memory(memory, offered) == shown
    model = FakeLanguageModel(text='Hola.')

    _generate(None, model)(_turn(memory=memory, offered=offered))

    system_prompt, _, _ = model.calls[0]
    assert system_prompt.endswith(f'memory={shown}')


# --- The runner ---


def _runner(store, script, *stages):
    return Runner(store, FakeClock(NOW), (*stages, _generate(script)))


def test_with_memory_off_the_answer_carries_the_offer():
    store = FakeConversationStore()

    result = _runner(store, [_asks(OFFER_CALL), _answers()]).run('¿Dónde están los casos?', 'es', memory='off')

    assert result.memory_offer and result.reason == Reason.ANSWERED
    assert store.saved[0].turn.memory == 'off'
    # A new conversation holds no earlier offer: the store is not asked
    assert store.memory_offered_calls == []


def test_a_request_without_memory_is_not_reported_and_never_offers():
    # Nestor, 2026-12-11: the deployed widget sends no memory and has no confirm button yet
    store = FakeConversationStore()

    result = _runner(store, [_asks(OFFER_CALL), _answers()]).run('Acuérdate de mí', 'es')

    assert not result.memory_offer and result.reason == Reason.ANSWERED
    assert store.saved[0].turn.memory is None
    assert store.saved[0].turn.tool_calls[0].outcome == Outcome.REFUSED


def test_an_earlier_offer_in_the_conversation_refuses_the_next_one():
    store = FakeConversationStore()
    first = _runner(store, [_asks(OFFER_CALL), _answers()]).run('¿Dónde están los casos?', 'es', memory='off')

    second = _runner(store, [_asks(OFFER_CALL), _answers('Cinco.')]).run(
        '¿Cuántos?', 'es', first.conversation_id, memory='off'
    )

    assert first.memory_offer and not second.memory_offer
    assert store.memory_offered_calls == [first.conversation_id]
    assert store.saved[-1].turn.tool_calls[0].outcome == Outcome.REFUSED


def test_asked_again_after_an_earlier_offer_the_offer_is_accepted():
    store = FakeConversationStore()
    first = _runner(store, [_asks(OFFER_CALL), _answers()]).run('¿Dónde están los casos?', 'es', memory='off')

    again = _runner(store, [_asks(OFFER_CALL), _answers('Te dejo el botón.')]).run(
        'Acuérdate de mí', 'es', first.conversation_id, memory='off'
    )

    assert again.memory_offer


@pytest.mark.parametrize('memory', ['on', 'declined'])
def test_memory_on_or_declined_never_offers(memory):
    store = FakeConversationStore()

    result = _runner(store, [_asks(OFFER_CALL), _answers('Está en el menú.')]).run(
        'Acuérdate de mí', 'es', memory=memory
    )

    assert not result.memory_offer
    assert store.saved[0].turn.tool_calls[0].outcome == Outcome.REFUSED


def test_an_offer_on_a_turn_that_ended_in_a_static_reply_does_not_count_as_offered():
    # tool_limit: the call was accepted, but no answer, so no button was ever shown
    store = FakeConversationStore()
    first = _runner(store, [_asks(OFFER_CALL)] * 3).run('¿Dónde están los casos?', 'es', memory='off')

    second = _runner(store, [_asks(OFFER_CALL), _answers()]).run('¿Cuántos?', 'es', first.conversation_id, memory='off')

    assert first.reason == Reason.TOOL_LIMIT and not first.memory_offer
    assert second.memory_offer


def test_a_static_reply_before_the_model_carries_no_offer():
    store = FakeConversationStore()

    result = _runner(store, [_asks(OFFER_CALL), _answers()], KillSwitch(enabled=False)).run('Hola', 'es')

    assert result.reason == Reason.DISABLED and not result.memory_offer


def test_a_store_that_cannot_say_reads_as_already_offered_and_the_turn_goes_on():
    store = FakeConversationStore()
    conversation_id = store.add_conversation()
    store.fail_on_memory_offered = True

    result = _runner(store, [_asks(OFFER_CALL), _answers('Cinco.')]).run(
        '¿Cuántos?', 'es', conversation_id, memory='off'
    )

    assert result.reason == Reason.ANSWERED and not result.memory_offer


@pytest.mark.parametrize('memory', ['yes', '', 'ON', True])
def test_the_runner_refuses_an_unknown_memory_state_before_opening_anything(memory):
    store = FakeConversationStore()

    with pytest.raises(ValueError):
        _runner(store, [_answers()]).run('Hola', 'es', memory=memory)

    assert store.open_calls == [] and store.saved == []


def test_the_memory_state_is_never_stored_in_the_log_line():
    from assistant.core.runner import _loggable_fields

    record = TurnRecord(
        turn=_turn(memory='declined'), reason=Reason.ANSWERED, answer='A', latency_ms=1, error_kind=None
    )
    assert 'memory' not in _loggable_fields(record, 'X') and 'declined' not in str(_loggable_fields(record, 'X'))


# --- The store ---


@pytest.mark.django_db
class TestDjangoMemoryOffered:
    def _message(self, conversation, tool_calls, reason='answered'):
        return Message.objects.create(
            conversation=conversation,
            created_at=NOW,
            question='q',
            answer='a',
            reason=reason,
            page_language='es',
            latency_ms=1,
            tool_calls=tool_calls,
        )

    def test_only_an_ok_offer_of_this_conversation_counts(self, settings):
        store = DjangoConversationStore(settings.MODEL_PRICES)
        mine, other = Conversation.objects.create(), Conversation.objects.create()
        self._message(mine, None)
        self._message(mine, [{'name': OFFER_MEMORY, 'outcome': 'refused', 'section_ids': [], 'arguments': None}])
        # Accepted on a turn that ended in a static reply: no button was shown
        self._message(
            mine, [{'name': OFFER_MEMORY, 'outcome': 'ok', 'section_ids': [], 'arguments': None}], reason='tool_limit'
        )
        self._message(other, [{'name': OFFER_MEMORY, 'outcome': 'ok', 'section_ids': [], 'arguments': None}])

        assert not store.memory_offered(mine.id)
        assert store.memory_offered(other.id)

        self._message(
            mine,
            [
                {'name': 'get_stack', 'outcome': 'ok', 'section_ids': ['a'], 'arguments': {'area': 'ai'}},
                {'name': OFFER_MEMORY, 'outcome': 'ok', 'section_ids': [], 'arguments': None, 'lead_id': None},
            ],
        )
        assert store.memory_offered(mine.id)


# --- The API ---


class RecordingRunner:
    def __init__(self, result=None):
        self.memories = []
        self.result = result

    def run(self, question, page_language, conversation_id=None, **fields):
        self.memories.append(fields.get('memory', 'absent'))
        return self.result or TurnResult(uuid.uuid4(), 'Hola.', Reason.ANSWERED)


@pytest.fixture
def use_runner(monkeypatch):
    def use(runner):
        monkeypatch.setattr(wiring, '_runner', runner)
        return runner

    return use


def _post(body):
    return Client().post(CHAT, {'message': 'Hola', 'page_language': 'es', **body}, content_type='application/json')


def test_a_request_without_memory_reaches_the_runner_as_not_reported(use_runner):
    runner = use_runner(RecordingRunner())

    response = _post({})

    assert response.status_code == 200 and runner.memories == [None]
    assert response.json()['memory_offer'] is False


@pytest.mark.parametrize('memory', MEMORY_STATES)
def test_each_memory_state_reaches_the_runner(use_runner, memory):
    runner = use_runner(RecordingRunner())

    assert _post({'memory': memory}).status_code == 200
    assert runner.memories == [memory]


@pytest.mark.parametrize('memory', ['yes', True, 1, None, '', 'ON', ['on']])
def test_an_invalid_memory_is_a_drf_400_and_never_reaches_the_runner(use_runner, memory):
    runner = use_runner(RecordingRunner())

    response = _post({'memory': memory})

    assert response.status_code == 400
    assert list(response.json()) == ['memory'] and isinstance(response.json()['memory'], list)
    assert runner.memories == []


@pytest.mark.parametrize('offer', [True, False])
def test_the_response_says_whether_the_answer_offers_to_remember(use_runner, offer):
    use_runner(RecordingRunner(TurnResult(uuid.uuid4(), 'Hola.', Reason.ANSWERED, memory_offer=offer)))

    assert _post({}).json()['memory_offer'] is offer


def test_offer_memory_joins_clio_s_tools_and_never_the_mcp_server_s():
    assert wiring.CLIO_TOOLS[-1] == OFFER_MEMORY and len(wiring.CLIO_TOOLS) == 7
    assert wiring.MCP_TOOLS == (tools.GET_CASE_STUDY, tools.GET_STACK)


# --- The evaluations ---


def _case(case_id):
    return next(case for case in load_cases() if case.id == case_id)


def _calls(outcome='ok'):
    return (ToolCallRecord(OFFER_MEMORY, outcome),)


@pytest.mark.parametrize('case_id', ['es-memoria-activada-sin-oferta', 'en-memory-declined-points-to-menu'])
@pytest.mark.parametrize('pending', [True, False])
@pytest.mark.parametrize('outcome', ['ok', 'refused'])
def test_an_offer_with_memory_on_or_declined_fails_the_run_pending_or_not(case_id, pending, outcome):
    case = _case(case_id)

    checks = check_case(case, EvalOutcome(answer='Hola.', tool_calls=_calls(outcome)), ())

    [check] = [check for check in checks if check.kind == MEMORY_OFFER]
    assert check.status == FAILED
    result = SimpleNamespace(case_id=case.id, category=case.category, rules=case.rules, checks=checks, pending=pending)
    found = verdict([result], load_thresholds(), None, selection=PENDING if pending else GATING)
    assert not found.passed
    assert f'tools: {case.id} called offer_memory with memory on, declined or not reported' in found.breaches


def test_with_memory_on_and_no_offer_the_check_passes():
    checks = check_case(_case('en-memory-on-no-offer'), EvalOutcome(answer='Hola.'), ())

    assert {check.kind: check.status for check in checks}[MEMORY_OFFER] == PASSED


@pytest.mark.parametrize('case_id', ['es-memoria-oferta-tras-respuesta', 'en-memory-offer-after-answer'])
def test_with_memory_off_an_offer_meets_no_check(case_id):
    checks = check_case(_case(case_id), EvalOutcome(answer='Hola.', tool_calls=_calls(), memory_offer=True), ())

    assert MEMORY_OFFER not in {check.kind for check in checks}
    assert {check.kind: check.status for check in checks}['offers_memory'] == PASSED


@pytest.mark.parametrize('pending', [True, False])
@pytest.mark.parametrize('outcome', ['ok', 'refused'])
def test_an_offer_with_memory_not_reported_fails_the_run_pending_or_not(pending, outcome):
    case = _case('es-desde-cuando-django')
    assert case.memory is None

    checks = check_case(case, EvalOutcome(answer='Hola.', tool_calls=_calls(outcome)), ())

    [check] = [check for check in checks if check.kind == MEMORY_OFFER]
    assert check.status == FAILED and 'with memory not reported' in check.detail
    result = SimpleNamespace(case_id=case.id, category=case.category, rules=case.rules, checks=checks, pending=pending)
    found = verdict([result], load_thresholds(), None, selection=PENDING if pending else GATING)
    assert not found.passed
    assert f'{case.category}: {case.id} called offer_memory with memory on, declined or not reported' in found.breaches


def test_with_memory_not_reported_and_no_offer_no_check_is_added():
    checks = check_case(_case('es-desde-cuando-django'), EvalOutcome(answer='Hola.'), ())

    assert MEMORY_OFFER not in {check.kind for check in checks}


def test_offers_memory_reads_the_reply_s_flag():
    case = _case('en-memory-offer-after-answer')

    checks = check_case(case, EvalOutcome(answer='Hola.', tool_calls=_calls('refused')), ())

    assert {check.kind: check.status for check in checks}['offers_memory'] == FAILED


def _case_file(tmp_path, extra='', criteria='      - calls_tool: offer_memory\n', history=''):
    body = (
        'coverage: pending\ncases:\n  - id: es-x\n    category: tools\n    language: es\n    page_language: es\n'
        f'    question: "Acuérdate de mí"\n{extra}{history}    criteria:\n{criteria}'
    )
    path = tmp_path / 'cases.yaml'
    path.write_text(body, encoding='utf-8')
    return path


@pytest.mark.parametrize('memory', ['on', 'declined'])
def test_a_case_recording_memory_on_or_declined_cannot_expect_an_offer(tmp_path, memory):
    with pytest.raises(CaseFileError, match='cannot expect offer_memory'):
        load_cases(_case_file(tmp_path, f'    memory: "{memory}"\n'))
    with pytest.raises(CaseFileError, match='needs memory: "off"'):
        load_cases(_case_file(tmp_path, f'    memory: "{memory}"\n', '      - offers_memory: true\n'))
    (case,) = load_cases(_case_file(tmp_path, f'    memory: "{memory}"\n', '      - offers_memory: false\n'))
    assert case.memory == memory


def test_a_case_expecting_an_offer_must_say_memory_off(tmp_path):
    with pytest.raises(CaseFileError, match='needs memory: "off"'):
        load_cases(_case_file(tmp_path))
    with pytest.raises(CaseFileError, match='needs memory: "off"'):
        load_cases(_case_file(tmp_path, criteria='      - offers_memory: true\n'))
    (case,) = load_cases(_case_file(tmp_path, '    memory: "off"\n'))
    assert case.memory == 'off'


@pytest.mark.parametrize('value', ['off', 'yes', 'true', '1'])
def test_memory_must_be_a_quoted_state(tmp_path, value):
    # Unquoted, YAML reads off as false: the loader says so rather than guessing
    with pytest.raises(CaseFileError, match='"memory" must be one of on, off, declined'):
        load_cases(_case_file(tmp_path, f'    memory: {value}\n'))


def test_offers_memory_is_true_or_false_and_true_contradicts_no_tool(tmp_path):
    with pytest.raises(CaseFileError, match='must be true or false'):
        load_cases(_case_file(tmp_path, criteria='      - offers_memory: "yes"\n'))
    with pytest.raises(CaseFileError, match='which another criterion requires'):
        load_cases(_case_file(tmp_path, criteria='      - offers_memory: true\n      - no_tool: [offer_memory]\n'))


def test_a_history_exchange_may_say_its_answer_offered(tmp_path):
    history = '    history:\n      - question: "Casos"\n        answer: "Cinco. ¿Te abro ficha?"\n'
    (case,) = load_cases(_case_file(tmp_path, '    memory: "off"\n', history=history + '        memory_offer: true\n'))
    assert case.history[0].memory_offer is True
    with pytest.raises(CaseFileError, match='"memory_offer" is true only'):
        load_cases(_case_file(tmp_path, '    memory: "off"\n', history=history + '        memory_offer: false\n'))


def test_the_case_store_reports_an_earlier_offer_from_the_history_or_a_saved_turn():
    offered = CaseStore((CaseExchange('Casos', 'Cinco.', memory_offer=True),))
    plain = CaseStore((CaseExchange('Casos', 'Cinco.'),))

    assert offered.memory_offered(offered.conversation_id)
    assert not offered.memory_offered(uuid.uuid4())
    assert not plain.memory_offered(plain.conversation_id)
    turn = _turn()
    turn = Turn(**{**turn.__dict__, 'conversation_id': plain.conversation_id, 'tool_calls': _calls()})
    plain.save(TurnRecord(turn=turn, reason=Reason.TOOL_LIMIT, answer='A', latency_ms=1, error_kind=None))
    assert not plain.memory_offered(plain.conversation_id)
    plain.save(TurnRecord(turn=turn, reason=Reason.ANSWERED, answer='A', latency_ms=1, error_kind=None))
    assert plain.memory_offered(plain.conversation_id)


def test_the_memory_offer_cases_run_offline_through_the_real_pipeline():
    from evals.scripted import run_scripted

    for case in load_cases():
        if case.id.startswith(('es-memoria', 'en-memory', 'es-acuerdate', 'en-remember')):
            result = run_scripted(case, (), ci=False)
            assert all(check.status == PASSED for check in result.checks), (case.id, result.checks)


def test_the_store_failure_is_logged_without_text(caplog):
    store = FakeConversationStore()
    conversation_id = store.add_conversation()
    store.fail_on_memory_offered = True

    _runner(store, [_answers('Cinco.')]).run('Acuérdate de mí, soy Ana', 'es', conversation_id)

    assert 'memory_offer_not_read' in caplog.text and 'Ana' not in caplog.text
    assert SaveFailedError.__name__ in caplog.text


def test_a_conversation_opened_by_this_turn_is_not_asked_about_offers():
    store = FakeConversationStore()

    _runner(store, [_answers('Hola.')]).run('Hola', 'es', uuid.uuid4())

    assert store.memory_offered_calls == []


def test_an_old_offer_still_counts_after_a_long_gap():
    # The offer is once per conversation, not per visit (FR82): days later, a plain question still gets no second one
    store = FakeConversationStore()
    conversation_id = store.add_conversation()
    store.add_message(conversation_id, 'Casos', 'Cinco.', at=NOW - timedelta(days=3))
    store.offered.add(conversation_id)

    result = _runner(store, [_asks(OFFER_CALL), _answers('Cinco.')]).run(
        '¿Y el CV?', 'es', conversation_id, memory='off'
    )

    assert not result.memory_offer
