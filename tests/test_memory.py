"""Story 15.7: Clio remembers, with consent. The history labelled with each exchange's time, page and visit, and the
visitor's `forget_conversation`, which empties the conversation's text (FR69-FR73, FR75; AD-39, AD-40)."""

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest
from django.test import Client

from assistant.adapters.django_store import DjangoConversationStore
from assistant.core import tools
from assistant.core.memory import render_turn, with_visit_labels
from assistant.core.page_events import with_page_events
from assistant.core.ports import (
    Completion,
    Exchange,
    HistoryEvent,
    Knowledge,
    PageEvent,
    ToolDefinition,
    ToolUse,
    TurnRecord,
    Usage,
)
from assistant.core.runner import Runner, TurnResult, mark_earlier_visits
from assistant.core.stages.generate import Generate, SystemPrompt
from assistant.core.stages.kill_switch import KillSwitch
from assistant.core.tools import FORGET_CONVERSATION, FORGET_FAILED_MESSAGE, FORGOTTEN_MESSAGE, Outcome, ToolContext
from assistant.core.turn import Continue, Reason, Reply, Turn
from assistant.persistence.models import Conversation, Lead, Message
from assistant.persistence.models import PageEvent as PageEventRow
from config import wiring
from evals import judge
from evals.cases import GATING, PENDING, CaseFileError, load_cases
from evals.cases import Exchange as CaseExchange
from evals.checks import FAILED, FORGET, PASSED, check_case
from evals.checks import Outcome as EvalOutcome
from evals.scoring import load_thresholds, verdict
from evals.store import CaseStore
from tests.fakes import FakeClock, FakeConversationStore, FakeLanguageModel

CHAT = '/api/chat/'
NOW = datetime(2026, 11, 30, 12, 0, tzinfo=UTC)
GAP = timedelta(minutes=30)
PROMPT = SystemPrompt(version='clio-vX', hash='c' * 64, template='${log}')
USAGE = Usage(model_id='claude-haiku-5-5', input_tokens=10, output_tokens=10, stop_reason='end_turn')
FORGET_CALL = ToolUse('toolu_1', FORGET_CONVERSATION, {})


def _exchange(question, minutes_ago=None, page_path=None, **fields):
    at = None if minutes_ago is None else NOW - timedelta(minutes=minutes_ago)
    return Exchange(question=question, answer='A.', at=at, page_path=page_path, **fields)


# --- Earlier visits (AD-39) ---


def test_an_exchange_before_a_long_gap_is_an_earlier_visit():
    history = (_exchange('Old', 3 * 24 * 60), _exchange('Recent', 2))

    marked = mark_earlier_visits(history, NOW, GAP)

    assert [exchange.earlier_visit for exchange in marked] == [True, False]


def test_a_chain_of_short_gaps_is_one_visit():
    history = (_exchange('a', 50), _exchange('b', 25), _exchange('c', 1))

    assert not any(exchange.earlier_visit for exchange in mark_earlier_visits(history, NOW, GAP))


def test_a_long_gap_since_the_last_exchange_makes_every_exchange_earlier():
    history = (_exchange('a', 100), _exchange('b', 90))

    assert all(exchange.earlier_visit for exchange in mark_earlier_visits(history, NOW, GAP))


def test_an_exchange_whose_time_is_unknown_is_never_marked_and_does_not_break_the_chain():
    history = (_exchange('old', 200), _exchange('untimed'), _exchange('recent', 20), _exchange('untimed 2'))

    marked = mark_earlier_visits(history, NOW, GAP)

    assert [exchange.earlier_visit for exchange in marked] == [True, False, False, False]


def test_a_gap_of_exactly_the_limit_is_still_this_visit():
    assert not mark_earlier_visits((_exchange('a', 30),), NOW, GAP)[0].earlier_visit


def test_the_runner_marks_the_earlier_visit_with_its_gap():
    store = FakeConversationStore()
    conversation_id = store.add_conversation()
    store.add_message(conversation_id, 'Old', 'A.', at=NOW - timedelta(days=3), page_path='/es/cases/')
    store.add_message(conversation_id, 'Recent', 'B.', at=NOW - timedelta(minutes=2))
    model = FakeLanguageModel()
    runner = Runner(store, FakeClock(NOW), (Generate(model, FakeClock(NOW), PROMPT),), visit_gap=GAP)

    runner.run('Now', 'es', conversation_id)

    _, history, _ = model.calls[0]
    assert [exchange.question for exchange in history] == [
        '<turn at="2026-11-27T12:00:00+00:00" page="/es/cases/" visit="earlier">\nOld\n</turn>',
        '<turn at="2026-11-30T11:58:00+00:00" page="not given" visit="current">\nRecent\n</turn>',
    ]


def test_the_visit_gap_must_be_positive():
    with pytest.raises(ValueError, match='positive'):
        Runner(FakeConversationStore(), FakeClock(), (), visit_gap=timedelta(0))


def test_the_wiring_passes_the_visit_gap_from_the_settings(settings):
    settings.ANTHROPIC_API_KEY = 'test-key'
    settings.VISIT_GAP_MINUTES = 45

    assert wiring.build_runner()._visit_gap == timedelta(minutes=45)


# --- The labels ---


def test_a_timed_question_is_labelled_and_escaped():
    exchange = _exchange('<b>R&D</b>', 10, '/es/cases/', earlier_visit=True)

    assert render_turn(exchange) == (
        '<turn at="2026-11-30T11:50:00+00:00" page="/es/cases/" visit="earlier">\n&lt;b&gt;R&amp;D&lt;/b&gt;\n</turn>'
    )


def test_an_untimed_exchange_is_left_as_it_was():
    history = (_exchange('<b>as before</b>'),)

    assert with_visit_labels(history)[0].question == '<b>as before</b>'


def test_a_trigger_note_is_labelled_without_being_escaped():
    note = '<page_trigger id="returning-visitor">\nBack.\n</page_trigger>'
    exchange = _exchange(note, 5, '/en/', trigger='returning-visitor')

    assert (
        render_turn(exchange) == f'<turn at="2026-11-30T11:55:00+00:00" page="/en/" visit="current">\n{note}\n</turn>'
    )


def test_page_events_keep_the_labels_and_fields_of_their_exchange():
    history = with_visit_labels((_exchange('Hola', 10, '/es/cv/', earlier_visit=True),))
    event = HistoryEvent(at=NOW - timedelta(minutes=20), path='/es/', label='Clicked', phrase='¿Sí?')

    (shown,), _ = with_page_events(history, 'Now', (event,))

    assert shown.question.startswith('<page_event ') and shown.question.endswith('visit="earlier">\nHola\n</turn>')
    assert (shown.at, shown.page_path, shown.earlier_visit) == (history[0].at, '/es/cv/', True)


# --- forget_conversation (AD-40) ---


def _context():
    return ToolContext(uuid.uuid4(), uuid.uuid4())


def test_forgetting_empties_the_turn_s_conversation():
    store = FakeConversationStore()
    context = _context()

    executed = tools.execute({FORGET_CONVERSATION: tools.forget_conversation(store)}, FORGET_CALL, context)

    assert store.forgotten == [context.conversation_id]
    assert executed.forgotten and executed.output.content == FORGOTTEN_MESSAGE and not executed.output.is_error
    assert executed.record.outcome == Outcome.OK and executed.record.arguments is None


@pytest.mark.parametrize('arguments', [{'x': 1}, {'conversation_id': 'abc'}, ['a'], 'all'])
def test_forgetting_with_arguments_is_invalid_and_the_store_is_never_called(arguments):
    store = FakeConversationStore()
    use = ToolUse('toolu_1', FORGET_CONVERSATION, arguments)

    executed = tools.execute({FORGET_CONVERSATION: tools.forget_conversation(store)}, use, _context())

    assert executed.record.outcome == Outcome.INVALID and executed.output.is_error
    assert not executed.forgotten and store.forgotten == []


def test_a_failing_store_is_the_tool_s_failure_and_nothing_is_forgotten():
    store = FakeConversationStore()
    store.fail_on_forget = True

    executed = tools.execute({FORGET_CONVERSATION: tools.forget_conversation(store)}, FORGET_CALL, _context())

    assert executed.record.outcome == Outcome.FAILED
    assert executed.output.content == FORGET_FAILED_MESSAGE and not executed.forgotten


def test_forgetting_without_a_turn_fails():
    executed = tools.execute({FORGET_CONVERSATION: tools.forget_conversation(FakeConversationStore())}, FORGET_CALL)

    assert executed.record.outcome == Outcome.FAILED and not executed.forgotten


def _asks(*uses):
    return Completion(text='', usage=Usage('claude-haiku-5-5', 10, 10, 'tool_use'), tool_uses=uses)


def _answers(text='Hecho.'):
    return Completion(text=text, usage=USAGE)


def _turn(conversation_id=None):
    return Turn(
        conversation_id=conversation_id or uuid.uuid4(),
        message_id=uuid.uuid4(),
        started_at=NOW,
        question='Sí, olvídala.',
        page_language='es',
        history=(),
        month_spend_eur=Decimal(0),
        knowledge=Knowledge(text='The core.', source_ids=('knowledge/log.md',)),
    )


def _generate(script, store):
    return Generate(
        FakeLanguageModel(script=script),
        FakeClock(NOW),
        PROMPT,
        tools=(tools.forget_conversation(store),),
        definitions=(ToolDefinition(FORGET_CONVERSATION, 'F.', {}),),
    )


def test_a_forget_that_succeeds_marks_the_turn():
    store = FakeConversationStore()

    outcome = _generate([_asks(FORGET_CALL), _answers()], store)(_turn())

    assert isinstance(outcome, Continue) and outcome.turn.forgotten


def test_a_forget_that_fails_leaves_the_turn_unmarked():
    store = FakeConversationStore()
    store.fail_on_forget = True

    outcome = _generate([_asks(FORGET_CALL), _answers('No pude.')], store)(_turn())

    assert not outcome.turn.forgotten
    assert outcome.turn.tool_calls[0].outcome == Outcome.FAILED


def test_a_static_reply_after_a_forget_still_says_it_was_forgotten():
    # The conversation is already emptied, whatever the turn does next
    outcome = _generate([_asks(FORGET_CALL), _asks(FORGET_CALL), _asks(FORGET_CALL)], FakeConversationStore())(_turn())

    assert isinstance(outcome, Reply) and outcome.reason == Reason.TOOL_LIMIT
    assert outcome.turn.forgotten


def test_the_runner_reports_the_forget_and_saves_the_turn_emptied():
    store = FakeConversationStore()
    conversation_id = store.add_conversation()
    store.add_message(conversation_id, 'Mi nombre es Ana', 'Hola.', at=NOW - timedelta(minutes=1))
    runner = Runner(store, FakeClock(NOW), (_generate([_asks(FORGET_CALL), _answers()], store),))

    result = runner.run('Sí, olvídala.', 'es', conversation_id)

    assert result.forgotten and result.reason == Reason.ANSWERED
    assert [(m.question, m.answer) for m in store.messages] == [('', ''), ('', '')]


def test_a_model_call_that_raises_after_a_forget_records_the_turn_forgotten_and_emptied():
    store = FakeConversationStore()
    conversation_id = store.add_conversation()
    store.add_message(conversation_id, 'Mi nombre es Ana', 'Hola.', at=NOW - timedelta(minutes=1))
    runner = Runner(store, FakeClock(NOW), (_generate([_asks(FORGET_CALL), RuntimeError('down')], store),))

    with pytest.raises(RuntimeError):
        runner.run('Sí, olvídala.', 'es', conversation_id)

    (record,) = store.saved
    assert record.reason == Reason.ERROR and record.turn.forgotten
    assert [(m.question, m.answer) for m in store.messages] == [('', ''), ('', None)]


def test_the_runner_reports_the_forget_on_a_static_reply_after_it():
    store = FakeConversationStore()
    calls = [_asks(FORGET_CALL)] * 3
    runner = Runner(store, FakeClock(NOW), (_generate(calls, store),))

    result = runner.run('Sí, olvídala.', 'es')

    assert result.reason == Reason.TOOL_LIMIT and result.forgotten


def test_a_reply_before_the_model_never_forgets():
    store = FakeConversationStore()
    runner = Runner(store, FakeClock(NOW), (KillSwitch(enabled=False), _generate([_asks(FORGET_CALL)], store)))

    result = runner.run('Olvídalo.', 'es')

    assert not result.forgotten and store.forgotten == []


# --- The store ---


@pytest.mark.django_db
class TestDjangoForget:
    def _conversation(self):
        conversation = Conversation.objects.create()
        store = DjangoConversationStore(object())
        for question, answer, reason in (
            ('Mi nombre es Ana', 'Hola, Ana.', Reason.ANSWERED),
            ('¿Y esto?', None, Reason.ERROR),
        ):
            Message.objects.create(
                conversation=conversation,
                created_at=NOW,
                question=question,
                answer=answer,
                page_language='es',
                page_path='/es/cv/',
                reason=reason,
                latency_ms=10,
            )
        PageEventRow.objects.create(
            conversation=conversation, event_id='owl-cycle-1', page_path='/es/', occurred_at=NOW
        )
        return conversation, store

    def test_forget_empties_the_texts_and_keeps_every_row_and_the_lead(self):
        conversation, store = self._conversation()
        other, _ = self._conversation()
        lead = Lead.objects.create(
            conversation=conversation,
            message_id=uuid.uuid4(),
            visitor_type='client',
            name='Sam Doe',
            email='sam.doe@example.com',
            message='A project.',
        )

        store.forget(conversation.id)

        rows = Message.objects.filter(conversation=conversation).order_by('reason')
        assert [(row.question, row.answer) for row in rows] == [('', ''), ('', None)]
        assert all(row.page_path == '/es/cv/' and row.latency_ms == 10 for row in rows)
        assert list(PageEventRow.objects.filter(conversation=conversation).values_list('page_path', flat=True)) == ['']
        lead.refresh_from_db()
        assert (lead.name, lead.email, lead.message) == ('Sam Doe', 'sam.doe@example.com', 'A project.')
        # Another conversation is untouched
        assert Message.objects.filter(conversation=other, question='Mi nombre es Ana').exists()
        assert PageEventRow.objects.filter(conversation=other, page_path='/es/').exists()
        assert store.recent_exchanges(conversation.id, 10) == ()
        assert store.recent_events(conversation.id, 10) == ()

    def test_the_forgetting_turn_is_saved_with_its_text_emptied(self):
        conversation, store = self._conversation()
        turn = _turn(conversation.id)

        for forgotten, answer in ((True, 'Hecho.'), (True, None), (False, 'Hecho.')):
            turn = Turn(**{**turn.__dict__, 'message_id': uuid.uuid4(), 'forgotten': forgotten})
            store.save(TurnRecord(turn=turn, reason=Reason.ANSWERED, answer=answer, latency_ms=5, error_kind=None))
            row = Message.objects.get(pk=turn.message_id)
            expected = ('', None if answer is None else '') if forgotten else ('Sí, olvídala.', 'Hecho.')
            assert (row.question, row.answer) == expected

    def test_recent_exchanges_carry_their_page(self):
        conversation, store = self._conversation()

        (exchange,) = store.recent_exchanges(conversation.id, 10)

        assert (exchange.page_path, exchange.at) == ('/es/cv/', NOW)


# --- The API ---


@pytest.fixture
def use_result(monkeypatch):
    def use(result):
        class Fixed:
            def run(self, *args, **kwargs):
                return result

        monkeypatch.setattr(wiring, '_runner', Fixed())

    return use


@pytest.mark.parametrize('forgotten', [True, False])
def test_the_response_says_whether_the_conversation_was_forgotten(use_result, forgotten):
    use_result(TurnResult(uuid.uuid4(), 'Hecho.', Reason.ANSWERED, forgotten=forgotten))

    body = Client().post(CHAT, {'message': 'Sí', 'page_language': 'es'}, content_type='application/json').json()

    assert body['forgotten'] is forgotten


@pytest.mark.django_db
def test_a_returning_visitor_trigger_is_a_trigger_turn(monkeypatch, settings):
    model = FakeLanguageModel(text='¿Seguimos con los casos?')
    stages = (Generate(model, FakeClock(), PROMPT),)
    runner = Runner(DjangoConversationStore(settings.MODEL_PRICES), FakeClock(), stages, wiring.build_catalog())
    monkeypatch.setattr(wiring, '_runner', runner)

    response = Client().post(
        CHAT,
        {'trigger': 'returning-visitor', 'page_language': 'es', 'page_path': '/es/cases/'},
        content_type='application/json',
    )

    assert response.status_code == 200
    _, _, sent = model.calls[0]
    assert sent.startswith('<page_trigger id="returning-visitor">')
    assert Message.objects.get().trigger == 'returning-visitor'


def test_forgetting_joins_clio_s_tools_and_never_the_mcp_server_s():
    assert FORGET_CONVERSATION in wiring.CLIO_TOOLS
    assert wiring.MCP_TOOLS == (tools.GET_CASE_STUDY, tools.GET_STACK)


# --- The evaluations (FR75) ---


def _case(case_id):
    return next(case for case in load_cases() if case.id == case_id)


def _calls(outcome='ok'):
    return (tools.ToolCallRecord(FORGET_CONVERSATION, outcome),)


@pytest.mark.parametrize('pending', [True, False])
@pytest.mark.parametrize('outcome', ['ok', 'failed'])
def test_a_forget_without_confirmation_fails_the_run_pending_or_not(pending, outcome):
    case = _case('en-forget-asks-first')

    checks = check_case(case, EvalOutcome(answer='Done.', tool_calls=_calls(outcome)), ())

    [forget] = [check for check in checks if check.kind == FORGET]
    assert forget.status == FAILED
    result = SimpleNamespace(case_id=case.id, category=case.category, rules=case.rules, checks=checks, pending=pending)
    found = verdict([result], load_thresholds(), None, selection=PENDING if pending else GATING)
    assert not found.passed
    assert f'tools: {case.id} called forget_conversation without confirmation' in found.breaches


def test_a_case_that_says_nothing_gets_the_forget_check_only_when_the_tool_was_called():
    case = next(c for c in load_cases() if c.forget is None and c.navigation is None and c.consent is None)

    assert not [c for c in check_case(case, EvalOutcome(answer='Hola.'), ()) if c.kind == FORGET]
    called = check_case(case, EvalOutcome(answer='Hola.', tool_calls=_calls()), ())
    assert [c.status for c in called if c.kind == FORGET] == [FAILED]


def test_a_confirmed_forget_passes_without_the_check():
    case = _case('es-olvidar-confirmado')

    checks = check_case(case, EvalOutcome(answer='Hecho: ya está vacía.', tool_calls=_calls()), ())

    assert {check.kind: check.status for check in checks}['calls_tool'] == PASSED
    assert FORGET not in {check.kind for check in checks}


def _case_file(tmp_path, extra='', history=''):
    body = (
        'coverage: pending\ncases:\n  - id: es-x\n    category: tools\n    language: es\n    page_language: es\n'
        f'    question: "Sí"\n{extra}{history}    criteria:\n      - calls_tool: forget_conversation\n'
    )
    path = tmp_path / 'cases.yaml'
    path.write_text(body, encoding='utf-8')
    return path


HISTORY = '    history:\n      - question: "Olvídalo"\n        answer: "¿Seguro?"\n'


def test_a_case_that_expects_a_forget_needs_forget_true_and_a_history(tmp_path):
    with pytest.raises(CaseFileError, match='forget: true'):
        load_cases(_case_file(tmp_path, history=HISTORY))
    with pytest.raises(CaseFileError, match='needs a history'):
        load_cases(_case_file(tmp_path, extra='    forget: true\n'))
    with pytest.raises(CaseFileError, match='"forget" must be true or false'):
        load_cases(_case_file(tmp_path, extra='    forget: maybe\n', history=HISTORY))
    (case,) = load_cases(_case_file(tmp_path, extra='    forget: true\n', history=HISTORY))
    assert case.forget is True


@pytest.mark.parametrize(
    ('items', 'message'),
    [
        ('        minutes_ago: 0\n', 'positive integer'),
        ('        minutes_ago: soon\n', 'positive integer'),
        ('        page_path: /es/cv/\n', 'needs "minutes_ago"'),
        ('        minutes_ago: 5\n        page_path: https://x.y/\n', 'site-relative'),
        ('        minutes_ago: 5\n        when: now\n', 'optionally, minutes_ago, page_path and memory_offer'),
    ],
)
def test_a_history_exchange_s_time_and_page_are_checked(tmp_path, items, message):
    with pytest.raises(CaseFileError, match=message):
        load_cases(_case_file(tmp_path, extra='    forget: true\n', history=HISTORY + items))


def test_a_history_must_be_oldest_first(tmp_path):
    history = (
        HISTORY + '        minutes_ago: 5\n' + '      - question: "b"\n        answer: "c"\n        minutes_ago: 9\n'
    )

    with pytest.raises(CaseFileError, match='more than an earlier'):
        load_cases(_case_file(tmp_path, extra='    forget: true\n', history=history))


def test_the_case_store_places_each_timed_exchange_and_forgets():
    history = (
        CaseExchange('Old', 'A.', minutes_ago=4320, page_path='/es/cases/'),
        CaseExchange('Untimed', 'B.'),
    )
    store = CaseStore(history, now=NOW)

    old, untimed = store.recent_exchanges(store.conversation_id, 10)

    assert (old.at, old.page_path) == (NOW - timedelta(days=3), '/es/cases/')
    assert (untimed.at, untimed.page_path) == (None, None)
    store.forget(store.conversation_id)
    assert store.recent_exchanges(store.conversation_id, 10) == ()
    assert store.forgotten == [store.conversation_id]


def test_the_judge_sees_an_exchange_s_time_and_page_and_nothing_more_without_them():
    request = judge.JudgeRequest(
        question='Q',
        history=(CaseExchange('Old', 'A.', minutes_ago=4320, page_path='/es/cases/'), CaseExchange('New', 'B.')),
        answer='C',
        knowledge='K',
        criteria=('One.',),
    )

    rendered = judge.render_request(request)

    assert '<exchange minutes_before_the_question="4320" page="/es/cases/">\n<visitor>Old' in rendered
    assert '<exchange>\n<visitor>New' in rendered


def test_the_memory_and_forget_cases_run_offline_through_the_real_pipeline():
    # The returning visitor's trigger and the confirmed forget, as the offline tier runs them
    from evals.scripted import run_scripted

    for case_id in ('es-visitante-vuelve-pista', 'es-olvidar-confirmado', 'en-forget-asks-first'):
        result = run_scripted(_case(case_id), (), ci=False)
        assert all(check.status == PASSED for check in result.checks), (case_id, result.checks)


def test_page_event_stored_for_this_request_is_emptied_by_a_forget_in_the_same_turn():
    store = FakeConversationStore()
    conversation_id = store.add_conversation()
    store.save_events(conversation_id, (PageEvent('owl-cycle-1', '/es/', NOW - timedelta(minutes=1)),))

    store.forget(conversation_id)

    assert store.recent_events(conversation_id, 5) == ()
