import json
import logging
import uuid
from dataclasses import replace
from decimal import Decimal

import pytest

from assistant.core.catalog import Catalog, CatalogEntry, EntryKind
from assistant.core.messages import message_for
from assistant.core.ports import Exchange, Knowledge, RouteHistory, Section, Usage
from assistant.core.runner import HISTORY_LIMIT, NoAnswerError, Runner
from assistant.core.stages.kill_switch import KillSwitch
from assistant.core.turn import COMPLEX, Continue, Reason, Reply, StageFailed, ToolCallRecord
from tests.fakes import FakeClock, FakeConversationStore

QUESTION = 'What did Nestor build last year?'
ANSWER = 'He built a portfolio assistant.'
USAGE = Usage(model_id='claude-test', input_tokens=120, output_tokens=40, stop_reason='end_turn', cache_read_tokens=700)
EMBEDDING = Usage(
    model_id='voyage-test', input_tokens=9, output_tokens=0, stop_reason='embedding', cache_write_tokens=3
)


class StageFailedError(Exception):
    pass


@pytest.fixture
def store():
    return FakeConversationStore()


@pytest.fixture
def clock():
    return FakeClock()


def passing(turn):
    return Continue(turn)


def answering(turn):
    return Continue(replace(turn, answer=ANSWER, usages=(*turn.usages, USAGE)))


def billing(turn):
    return Continue(replace(turn, usages=(*turn.usages, USAGE)))


def failing(turn):
    raise StageFailedError('the stage broke')


class Spy:
    """A stage that records the turns it receives, then passes them on."""

    def __init__(self, then=passing):
        self.turns = []
        self.then = then

    def __call__(self, turn):
        self.turns.append(turn)
        return self.then(turn)


def test_a_new_conversation_is_opened_and_history_is_not_queried(store, clock):
    spy = Spy(then=answering)
    result = Runner(store, clock, (spy,)).run(QUESTION, 'en')

    assert result.conversation_id in store.conversations
    assert spy.turns[0].conversation_id == result.conversation_id
    assert spy.turns[0].history == ()
    assert store.recent_exchanges_calls == []


def test_an_unknown_id_opens_a_new_conversation(store, clock):
    unknown = uuid.uuid4()
    spy = Spy(then=answering)
    result = Runner(store, clock, (spy,)).run(QUESTION, 'en', unknown)

    assert result.conversation_id != unknown
    assert result.conversation_id in store.conversations
    assert spy.turns[0].history == ()
    assert store.recent_exchanges_calls == []


def test_a_known_conversation_loads_its_last_answered_exchanges_once(store, clock):
    conversation_id = store.add_conversation()
    for number in range(12):
        answer = '' if number == 5 else f'a{number}'
        store.add_message(conversation_id, f'q{number}', answer)
    store.add_message(conversation_id, 'q-off', 'off', Reason.DISABLED)

    spy, second = Spy(), Spy(then=answering)
    result = Runner(store, clock, (spy, second)).run(QUESTION, 'en', conversation_id)

    assert result.conversation_id == conversation_id
    expected = tuple(Exchange(f'q{number}', f'a{number}') for number in (1, 2, 3, 4, 6, 7, 8, 9, 10, 11))
    assert spy.turns[0].history == expected
    assert second.turns[0].history == expected
    assert store.recent_exchanges_calls == [(conversation_id, HISTORY_LIMIT)]


def test_the_turn_is_answered_when_the_stages_run_out(store, clock):
    def slow_answer(turn):
        clock.advance(milliseconds=1234, microseconds=900)
        return answering(turn)

    first, last = Spy(), Spy(then=slow_answer)
    result = Runner(store, clock, (first, last)).run(QUESTION, 'es')

    assert (result.answer, result.reason) == (ANSWER, Reason.ANSWERED)
    assert last.turns == first.turns
    [record] = store.saved
    assert record.reason is Reason.ANSWERED
    assert record.answer == ANSWER
    assert record.latency_ms == 1234
    assert record.error_kind is None
    assert record.turn.question == QUESTION
    assert record.turn.page_language == 'es'
    assert record.turn.started_at == FakeClock().now()
    assert record.turn.usages == (USAGE,)


def test_an_early_reply_skips_the_remaining_stages(store, clock):
    def replying(turn):
        return Reply(replace(turn, month_spend_eur=Decimal('5')), 'off', Reason.DISABLED)

    second = Spy(then=answering)
    result = Runner(store, clock, (replying, second)).run(QUESTION, 'en')

    assert (result.answer, result.reason) == ('off', Reason.DISABLED)
    assert second.turns == []
    [record] = store.saved
    assert (record.reason, record.answer, record.error_kind) == (Reason.DISABLED, 'off', None)
    assert record.turn.month_spend_eur == Decimal('5')


SECTION_A = Section('cv/a', 'CV › A', '/en/cv/')
SECTION_B = Section('case/b', 'Cases › B', None)


def citing(turn):
    knowledge = Knowledge(text='Core.', source_ids=('log', 'cv/a', 'case/b'), sections=(SECTION_A, SECTION_B))
    return Continue(replace(turn, knowledge=knowledge, answer=ANSWER, cited_source_ids=('case/b', 'cv/a')))


def test_an_answer_carries_the_sections_it_cites_in_cited_order(store, clock):
    result = Runner(store, clock, (citing,)).run(QUESTION, 'en')

    assert result.sources == (SECTION_B, SECTION_A)
    assert store.saved[0].turn.cited_source_ids == ('case/b', 'cv/a')


TOOL_SECTION = Section('home-cases/portal/en', 'Portal › EN', '/en/cases/portal/')


def citing_a_tool_section(turn):
    knowledge = Knowledge(text='Core.', source_ids=('log', 'cv/a'), sections=(SECTION_A,))
    return Continue(
        replace(
            turn,
            knowledge=knowledge,
            answer=ANSWER,
            tool_sections=(TOOL_SECTION,),
            cited_source_ids=('home-cases/portal/en', 'cv/a'),
        )
    )


def test_sources_are_built_from_retrieved_and_tool_sections_in_cited_order(store, clock):
    result = Runner(store, clock, (citing_a_tool_section,)).run(QUESTION, 'en')

    assert result.sources == (TOOL_SECTION, SECTION_A)


def test_a_tool_section_alone_can_be_a_source(store, clock):
    def no_knowledge(turn):
        return Continue(
            replace(turn, answer=ANSWER, tool_sections=(TOOL_SECTION,), cited_source_ids=('home-cases/portal/en',))
        )

    assert Runner(store, clock, (no_knowledge,)).run(QUESTION, 'en').sources == (TOOL_SECTION,)


def test_an_answer_citing_nothing_has_no_sources(store, clock):
    assert Runner(store, clock, (answering,)).run(QUESTION, 'en').sources == ()


def test_a_static_reply_has_no_sources(store, clock):
    result = Runner(store, clock, (KillSwitch(enabled=False), citing)).run(QUESTION, 'en')

    assert (result.reason, result.sources) == (Reason.DISABLED, ())


TAB_CATALOG = Catalog(
    version='catalog-v9',
    entries={
        'tab-absence-line': CatalogEntry(
            id='tab-absence-line',
            kind=EntryKind.EVENT,
            significant=True,
            label='the tab',
            phrases={'es': 'Sobre {topic}, te decía…', 'en': 'About {topic}, I was saying…'},
        )
    },
)


def test_an_answer_carries_an_absence_line_on_its_first_cited_section_in_the_page_language(store, clock):
    result = Runner(store, clock, (citing,), TAB_CATALOG).run(QUESTION, 'es', page_title='Una página')

    # The first cited section is B ("Cases › B"), not the first retrieved
    assert result.absence_line == 'Sobre B, te decía…'


def test_an_answer_citing_nothing_takes_the_page_title_as_its_topic(store, clock):
    result = Runner(store, clock, (answering,), TAB_CATALOG).run(QUESTION, 'en', page_title='The WMS')

    assert result.absence_line == 'About The WMS, I was saying…'


def test_a_topic_that_does_not_fit_gives_no_absence_line(store, clock):
    result = Runner(store, clock, (answering,), TAB_CATALOG).run(QUESTION, 'en', page_title='Rebuilding a WMS')

    assert (result.reason, result.absence_line) == (Reason.ANSWERED, None)


def test_a_static_reply_has_no_absence_line(store, clock):
    runner = Runner(store, clock, (KillSwitch(enabled=False), citing), TAB_CATALOG)

    assert runner.run(QUESTION, 'en', page_title='WMS').absence_line is None


def test_without_a_catalog_an_answer_has_no_absence_line(store, clock):
    assert Runner(store, clock, (citing,)).run(QUESTION, 'en').absence_line is None


def test_the_kill_switch_reply_is_recorded_like_any_static_reply(store, clock):
    second = Spy(then=answering)
    result = Runner(store, clock, (KillSwitch(enabled=False), second)).run(QUESTION, 'es')

    assert (result.answer, result.reason) == (message_for(Reason.DISABLED, 'es'), Reason.DISABLED)
    assert second.turns == []
    [record] = store.saved
    assert (record.reason, record.answer, record.error_kind) == (Reason.DISABLED, result.answer, None)
    assert record.turn.usages == ()


def test_a_failing_stage_is_recorded_with_the_usage_already_billed_and_re_raised(store, clock):
    with pytest.raises(StageFailedError):
        Runner(store, clock, (billing, failing, answering)).run(QUESTION, 'en')

    [record] = store.saved
    assert record.reason is Reason.ERROR
    assert record.error_kind == 'StageFailedError'
    assert record.answer is None
    assert record.turn.usages == (USAGE,)


def test_running_out_of_stages_without_an_answer_is_a_failure(store, clock):
    with pytest.raises(NoAnswerError):
        Runner(store, clock, (billing, passing)).run(QUESTION, 'en')

    [record] = store.saved
    assert (record.reason, record.error_kind) == (Reason.ERROR, 'NoAnswerError')
    assert record.turn.usages == (USAGE,)


def test_a_blank_answer_is_no_answer(store, clock):
    with pytest.raises(NoAnswerError):
        Runner(store, clock, (lambda turn: Continue(replace(turn, answer='')),)).run(QUESTION, 'en')

    assert store.saved[0].error_kind == 'NoAnswerError'


def test_an_interrupt_is_recorded_and_re_raised(store, clock):
    def interrupted(turn):
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        Runner(store, clock, (billing, interrupted)).run(QUESTION, 'en')

    [record] = store.saved
    assert (record.reason, record.error_kind) == (Reason.ERROR, 'KeyboardInterrupt')
    assert record.turn.usages == (USAGE,)


def test_a_clock_that_steps_back_gives_zero_latency(store, clock):
    def stepping_back(turn):
        clock.advance(seconds=-5)
        return answering(turn)

    Runner(store, clock, (stepping_back,)).run(QUESTION, 'en')

    assert store.saved[0].latency_ms == 0


def test_a_stage_returning_something_else_is_a_failure(store, clock):
    with pytest.raises(TypeError):
        Runner(store, clock, (lambda turn: turn,)).run(QUESTION, 'en')

    assert store.saved[0].error_kind == 'TypeError'


def _log_lines(caplog):
    return [record for record in caplog.records if record.name == 'assistant.core.runner']


def test_a_failed_save_after_a_failing_stage_is_logged_and_the_stage_error_re_raised(store, clock, caplog):
    store.fail_on_save = True
    with caplog.at_level(logging.ERROR, logger='assistant.core.runner'):
        with pytest.raises(StageFailedError):
            Runner(store, clock, (billing, failing)).run(QUESTION, 'en')

    [line] = _log_lines(caplog)
    fields = json.loads(line.getMessage())
    assert fields['reason'] == 'error'
    assert fields['error_kind'] == 'StageFailedError'
    assert fields['save_error_kind'] == 'SaveFailedError'
    assert fields['usages'] == [
        {
            'model_id': 'claude-test',
            'input_tokens': 120,
            'output_tokens': 40,
            'cache_write_tokens': 0,
            'cache_read_tokens': 700,
            'stop_reason': 'end_turn',
        }
    ]
    # No knowledge was looked up
    assert (fields['source_ids'], fields['index_version'], fields['knowledge_usages']) == (None, None, [])
    assert (fields['knowledge_degraded'], fields['knowledge_degraded_kind']) == (None, None)


def test_a_failed_save_on_a_good_turn_is_logged_and_the_answer_returned(store, clock, caplog):
    def with_knowledge(turn):
        knowledge = Knowledge(
            text='Secret knowledge text',
            source_ids=('log', 'cv/a'),
            usages=(EMBEDDING,),
            index_version='idx-1',
            degraded=True,
            degraded_kind='RuntimeError',
            embedding_cache='hit',
            embedding_cache_key='embedding:' + 'e' * 64,
        )
        return Continue(
            replace(
                turn,
                month_spend_eur=Decimal('12.34'),
                knowledge=knowledge,
                guard_verdict='pass',
                guard_check='pattern:ignore_instructions',
                guard_fell_open=False,
                dropped_fields=('page_title',),
                question_language='en',
                guard_complexity='complex',
            )
        )

    def generating(turn):
        return answering(
            replace(
                turn,
                cut_off=True,
                # Story 20.2: the answer cache's lookup and key, as `cache` writes them
                cache_lookup='miss',
                cache_key='answer:' + 'k' * 64,
                prompt_version='clio-v1',
                prompt_hash='abc123',
                cited_source_ids=('cv/a',),
                tool_calls=(ToolCallRecord('get_stack', 'ok', ('cv/a',), {'area': 'ai'}),),
                tool_sections=(Section('cv/a', 'CV › A', None),),
            )
        )

    conversation_id = store.add_conversation()
    store.add_message(conversation_id, 'An earlier visitor question', 'An earlier answer')
    store.fail_on_save = True
    with caplog.at_level(logging.ERROR, logger='assistant.core.runner'):
        result = Runner(
            store, clock, (with_knowledge, generating), Catalog(version='catalog-v2'), guard=('guard-v1', 'f' * 64)
        ).run(QUESTION, 'en', conversation_id, page_path='/en/cases/wms/', page_title='A distinctive page title')

    assert (result.answer, result.reason) == (ANSWER, Reason.ANSWERED)
    [line] = _log_lines(caplog)
    message = line.getMessage()
    fields = json.loads(message)
    assert fields['conversation_id'] == str(conversation_id)
    assert fields['reason'] == 'answered'
    assert fields['error_kind'] is None
    assert fields['source_ids'] == ['log', 'cv/a']
    assert fields['index_version'] == 'idx-1'
    assert (fields['knowledge_degraded'], fields['knowledge_degraded_kind']) == (True, 'RuntimeError')
    # The embedding cache's outcome, never its key (AD-52)
    assert fields['embedding_cache'] == 'hit' and 'e' * 64 not in message
    # Story 20.2 (AD-8, AD-52): the answer cache's lookup and write, never its key. No cache given, so no write
    assert (fields['cache_lookup'], fields['cache_write']) == ('miss', None) and 'k' * 64 not in message
    assert fields['knowledge_usages'] == [
        {
            'model_id': 'voyage-test',
            'input_tokens': 9,
            'output_tokens': 0,
            'cache_write_tokens': 3,
            'cache_read_tokens': 0,
            'stop_reason': 'embedding',
        }
    ]
    assert fields['month_spend_eur'] == '12.34'
    assert (fields['cut_off'], fields['prompt_version'], fields['prompt_hash']) == (True, 'clio-v1', 'abc123')
    assert fields['cited_source_ids'] == ['cv/a']
    assert fields['catalog_version'] == 'catalog-v2'
    assert fields['tool_calls'] == [
        {'name': 'get_stack', 'outcome': 'ok', 'section_ids': ['cv/a'], 'arguments': {'area': 'ai'}, 'lead_id': None}
    ]
    assert fields['page_path'] == '/en/cases/wms/'
    # The input guardrail's fields (AD-45): names only
    assert (fields['guard_verdict'], fields['guard_check'], fields['guard_fell_open']) == (
        'pass',
        'pattern:ignore_instructions',
        False,
    )
    assert (fields['dropped_fields'], fields['question_language'], fields['guard_usages']) == (['page_title'], 'en', [])
    assert fields['guard_complexity'] == 'complex'
    assert (fields['guard_version'], fields['guard_hash']) == ('guard-v1', 'f' * 64)
    for text in (
        QUESTION,
        ANSWER,
        'An earlier visitor question',
        'An earlier answer',
        'Secret knowledge text',
        'A distinctive page title',
    ):
        assert text not in message
    assert line.exc_info is None


def test_a_failure_before_the_turn_exists_raises_without_a_record(clock):
    class OpenFailedError(Exception):
        pass

    class BrokenStore(FakeConversationStore):
        def open(self, conversation_id):
            raise OpenFailedError()

    store = BrokenStore()
    with pytest.raises(OpenFailedError):
        Runner(store, clock, (answering,)).run(QUESTION, 'en')
    assert store.saved == []


def test_the_page_is_written_to_the_turn(store, clock):
    spy = Spy(then=answering)
    Runner(store, clock, (spy,)).run(QUESTION, 'en', page_path='/en/cases/wms/', page_title='Rebuilding a WMS')

    [turn] = spy.turns
    assert (turn.page_path, turn.page_title) == ('/en/cases/wms/', 'Rebuilding a WMS')
    [record] = store.saved
    assert record.turn.page_path == '/en/cases/wms/'


def test_without_page_arguments_the_turn_has_no_page(store, clock):
    spy = Spy(then=answering)
    Runner(store, clock, (spy,)).run(QUESTION, 'en', None)

    [turn] = spy.turns
    assert (turn.page_path, turn.page_title) == (None, None)


def test_the_page_arguments_are_keyword_only(store, clock):
    with pytest.raises(TypeError):
        Runner(store, clock, (answering,)).run(QUESTION, 'en', None, '/en/')


def test_a_stage_failing_after_billing_calls_is_recorded_with_them_and_the_cause_re_raised(store, clock):
    record = ToolCallRecord('get_stack', 'ok', ('cv/a',), {'area': 'ai'})

    def failing_after_a_call(turn):
        billed = replace(turn, usages=(USAGE,), tool_calls=(record,))
        try:
            raise StageFailedError('the second call failed')
        except StageFailedError as error:
            raise StageFailed(billed) from error

    with pytest.raises(StageFailedError):
        Runner(store, clock, (failing_after_a_call,)).run(QUESTION, 'en')

    [saved] = store.saved
    assert (saved.reason, saved.error_kind, saved.answer) == (Reason.ERROR, 'StageFailedError', None)
    assert saved.turn.usages == (USAGE,)
    assert saved.turn.tool_calls == (record,)


# Phase 6 (AD-16, AD-53): the route history, read over every earlier message


def test_a_new_conversation_starts_with_no_complex_question_and_no_strong_turn(store, clock):
    spy = Spy(then=answering)

    Runner(store, clock, (spy,)).run(QUESTION, 'en')

    assert (spy.turns[0].complex_before, spy.turns[0].strong_turns_before) == (False, 0)
    assert store.route_history_calls == []


def test_a_complex_thread_is_kept_past_the_loaded_history(store, clock):
    conversation_id = store.add_conversation()
    for number in range(HISTORY_LIMIT + 2):
        store.add_message(conversation_id, f'Question {number}?', f'Answer {number}.')
    # The complex question and the strong turns are older than the last HISTORY_LIMIT exchanges the history loads
    store.route_histories[conversation_id] = RouteHistory(complex_before=True, strong_turns=4)
    spy = Spy(then=answering)

    Runner(store, clock, (spy,)).run(QUESTION, 'en', conversation_id)

    [turn] = spy.turns
    assert len(turn.history) == HISTORY_LIMIT
    assert (turn.complex_before, turn.strong_turns_before) == (True, 4)
    assert store.route_history_calls == [conversation_id]


def test_the_route_history_counts_the_turns_the_runner_saved(store, clock):
    conversation_id = store.add_conversation()

    def strong(turn):
        turn = replace(turn, guard_complexity=COMPLEX, route=COMPLEX, routed_model='strong')
        return answering(turn)

    Runner(store, clock, (strong,)).run(QUESTION, 'en', conversation_id)
    spy = Spy(then=answering)
    Runner(store, clock, (spy,)).run(QUESTION, 'en', conversation_id)

    assert (spy.turns[0].complex_before, spy.turns[0].strong_turns_before) == (True, 1)


def test_a_turn_served_without_a_model_call_is_not_a_strong_turn(store, clock):
    # A turn answered from the answer cache (story 20.2) has route `complex` but no usage: the strong model did not
    # answer it (AD-53)
    conversation_id = store.add_conversation()

    def served(turn):
        return Continue(replace(turn, route=COMPLEX, routed_model='strong', answer=ANSWER))

    Runner(store, clock, (served,)).run(QUESTION, 'en', conversation_id)
    spy = Spy(then=answering)
    Runner(store, clock, (spy,)).run(QUESTION, 'en', conversation_id)

    assert spy.turns[0].strong_turns_before == 0


def test_the_unsaved_turn_s_log_line_carries_the_route(store, clock, caplog):
    store.fail_on_save = True

    def routed(turn):
        return answering(replace(turn, route=COMPLEX, routed_model='strong'))

    with caplog.at_level(logging.ERROR):
        Runner(store, clock, (routed,)).run(QUESTION, 'en')

    [line] = [json.loads(record.getMessage()) for record in caplog.records if 'turn_not_saved' in record.getMessage()]
    assert (line['route'], line['routed_model']) == (COMPLEX, 'strong')
    assert (line['complex_before'], line['strong_turns_before']) == (False, 0)
