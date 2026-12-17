"""Story 11.1: the tool loop in `generate` (FR45, FR46, FR48; AD-7, AD-12, AD-15, AD-17, AD-20, AD-28, AD-29)."""

import uuid
from dataclasses import replace
from datetime import UTC, datetime
from decimal import Decimal

import pytest

from assistant.core import tools
from assistant.core.messages import BUDGET_MESSAGES, message_for
from assistant.core.ports import Completion, Knowledge, Section, ToolDefinition, ToolUse, Usage
from assistant.core.pricing import ModelPrice, Prices, cost_eur
from assistant.core.runner import Runner
from assistant.core.stages.generate import MIN_CALL_SECONDS, Generate, SystemPrompt
from assistant.core.tools import Outcome
from assistant.core.turn import Continue, Reason, Reply, StageFailed, ToolCallRecord, Turn
from tests.fakes import FakeClock, FakeConversationStore, FakeKnowledgeLookup, FakeLanguageModel

PROMPT = SystemPrompt(version='clio-v9', hash='b' * 64, template='Log:\n${log}\n')
MODEL = 'claude-haiku-5-5'
PRICES = Prices(
    per_model={
        MODEL: ModelPrice(Decimal(1), Decimal(5), Decimal('1.25'), Decimal('0.1')),
        'voyage-4': ModelPrice(Decimal('0.06'), Decimal(0)),
    },
    usd_to_eur=Decimal(1),
)
DEFINITIONS = (ToolDefinition('get_case_study', 'C.', {}), ToolDefinition('get_stack', 'S.', {}))
CASE_ROWS = [('home-cases/portal/en', 'Portal › EN', '/en/cases/portal/', 'en', 'The portal.')]
RETRIEVED = Section('cv/en/skills', 'EN › Technical skills', '/en/cv/')


def usage(stop='end_turn', input_tokens=1000, output_tokens=100, model=MODEL):
    return Usage(model_id=model, input_tokens=input_tokens, output_tokens=output_tokens, stop_reason=stop)


def asks(*uses, text='', stop='tool_use'):
    return Completion(text=text, usage=usage(stop), tool_uses=tuple(uses))


def answers(text, stop='end_turn'):
    return Completion(text=text, usage=usage(stop))


CASE_CALL = ToolUse('toolu_1', 'get_case_study', {'slug': 'portal', 'language': 'en'})


def _turn(page_language='en', month_spend_eur=Decimal(0), knowledge=None):
    return Turn(
        conversation_id=uuid.uuid4(),
        message_id=uuid.uuid4(),
        started_at=datetime(2026, 12, 4, 12, 0, tzinfo=UTC),
        question='Tell me about the portal.',
        page_language=page_language,
        history=(),
        month_spend_eur=month_spend_eur,
        knowledge=knowledge
        or Knowledge(text='The core.', source_ids=('knowledge/log.md', RETRIEVED.id), sections=(RETRIEVED,)),
    )


class Monotonic:
    """A monotonic clock that a test moves by hand, or by `step` seconds on every read."""

    def __init__(self, step=0.0):
        self.now = 1000.0
        self.step = step

    def __call__(self):
        value = self.now
        self.now += self.step
        return value


def _stage(model, lookup=None, cap_eur=None, monotonic=None, prices=PRICES, **kwargs):
    lookup = lookup or FakeKnowledgeLookup(cases={'portal': CASE_ROWS})
    return Generate(
        model,
        FakeClock(),
        PROMPT,
        tools=(tools.get_case_study(lookup), tools.get_stack(lookup)),
        definitions=DEFINITIONS,
        prices=prices,
        cap_eur=cap_eur,
        monotonic=monotonic or Monotonic(),
        **kwargs,
    )


def test_an_answer_without_tools_is_one_call_as_before():
    model = FakeLanguageModel(text='The portal is a case.')

    outcome = _stage(model)(_turn())

    assert isinstance(outcome, Continue)
    assert len(model.calls) == 1
    assert model.requests == [
        {'tools': DEFINITIONS, 'steps': (), 'timeout': None, 'may_use_tools': True, 'model': None}
    ]
    assert outcome.turn.answer == 'The portal is a case.'
    assert (outcome.turn.tool_calls, outcome.turn.tool_sections) == ((), ())


def test_one_lookup_runs_the_tool_feeds_its_result_back_and_may_be_cited():
    lookup = FakeKnowledgeLookup(cases={'portal': CASE_ROWS})
    model = FakeLanguageModel(
        script=[
            asks(CASE_CALL, text='Let me check.'),
            answers('It is a portal.\n\n[sources: home-cases/portal/en, cv/en/skills, made/up]'),
        ]
    )

    outcome = _stage(model, lookup)(_turn())

    assert lookup.calls == [('case_study', 'portal', 'en')]
    [step] = model.requests[1]['steps']
    assert step.text == 'Let me check.'
    assert step.uses == (CASE_CALL,)
    [output] = step.outputs
    assert (output.tool_use_id, output.is_error) == ('toolu_1', False)
    assert '<section id="home-cases/portal/en"' in output.content
    turn = outcome.turn
    assert isinstance(outcome, Continue)
    # An earlier step's text never joins the answer
    assert turn.answer == 'It is a portal.'
    assert turn.usages == (usage('tool_use'), usage())
    assert turn.tool_calls == (
        ToolCallRecord('get_case_study', Outcome.OK, ('home-cases/portal/en',), {'slug': 'portal', 'language': 'en'}),
    )
    assert turn.tool_sections == (Section('home-cases/portal/en', 'Portal › EN', '/en/cases/portal/'),)
    assert turn.cited_source_ids == ('home-cases/portal/en', 'cv/en/skills')
    assert (turn.prompt_version, turn.prompt_hash, turn.cut_off) == ('clio-v9', 'b' * 64, False)


def test_a_section_the_tools_did_not_return_cannot_be_cited():
    model = FakeLanguageModel(
        script=[asks(ToolUse('t', 'get_case_study', {'slug': 'wms'})), answers('X.\n\n[sources: home-cases/portal/en]')]
    )

    turn = _stage(model)(_turn()).turn

    assert turn.cited_source_ids == ()
    assert turn.tool_sections == ()


@pytest.mark.parametrize(
    'use',
    [
        ToolUse('t', 'get_case_study', {'slug': 'portal', 'extra': 'x'}),
        ToolUse('t', 'get_case_study', {'slug': 'Bad Slug'}),
        ToolUse('t', 'get_stack', {'area': 'devops'}),
        ToolUse('t', 'send_email', {'to': 'someone@example.com'}),
        ToolUse('t', 'get_case_study', {'slug': 'wms'}),
    ],
    ids=['extra-key', 'bad-slug', 'area-not-in-enum', 'unknown-tool', 'unknown-slug'],
)
def test_an_invalid_call_returns_an_error_result_and_the_turn_continues(use):
    model = FakeLanguageModel(script=[asks(use), answers('Here is what I know.')])

    outcome = _stage(model)(_turn())

    assert isinstance(outcome, Continue)
    assert outcome.turn.answer == 'Here is what I know.'
    [output] = model.requests[1]['steps'][0].outputs
    assert output.is_error is True
    [record] = outcome.turn.tool_calls
    assert record.outcome is Outcome.INVALID


def test_a_port_that_raises_is_failed_and_the_turn_continues():
    lookup = FakeKnowledgeLookup(error=RuntimeError('database gone'))
    model = FakeLanguageModel(script=[asks(CASE_CALL), answers('From what I have.')])

    outcome = _stage(model, lookup)(_turn())

    assert outcome.turn.answer == 'From what I have.'
    [output] = model.requests[1]['steps'][0].outputs
    assert (output.is_error, output.content) == (True, tools.FAILED_MESSAGE)
    assert 'database gone' not in output.content
    assert outcome.turn.tool_calls[0].outcome is Outcome.FAILED


def test_every_call_of_one_response_runs_in_order():
    stack_call = ToolUse('toolu_2', 'get_stack', {'area': 'ai'})
    model = FakeLanguageModel(script=[asks(CASE_CALL, stack_call), answers('Both.')])

    turn = _stage(model)(_turn()).turn

    assert [record.name for record in turn.tool_calls] == ['get_case_study', 'get_stack']
    assert [record.outcome for record in turn.tool_calls] == [Outcome.OK, Outcome.INVALID]
    assert [output.tool_use_id for output in model.requests[1]['steps'][0].outputs] == ['toolu_1', 'toolu_2']


@pytest.mark.parametrize('language', ['es', 'en'])
def test_a_third_call_that_still_wants_a_tool_ends_with_tool_limit(language):
    model = FakeLanguageModel(script=[asks(CASE_CALL), asks(CASE_CALL), asks(CASE_CALL, text='One more.')])

    outcome = _stage(model)(_turn(page_language=language))

    assert isinstance(outcome, Reply)
    assert outcome.reason is Reason.TOOL_LIMIT
    assert outcome.answer == message_for(Reason.TOOL_LIMIT, language)
    assert len(model.calls) == 3
    turn = outcome.turn
    assert len(turn.usages) == 3
    # The third call's tools never run
    assert len(turn.tool_calls) == 2
    assert turn.tool_sections == (Section('home-cases/portal/en', 'Portal › EN', '/en/cases/portal/'),)
    assert turn.answer is None
    assert (turn.prompt_version, turn.prompt_hash) == ('clio-v9', 'b' * 64)


def test_tool_sections_are_deduplicated_first_seen_first():
    model = FakeLanguageModel(script=[asks(CASE_CALL), asks(CASE_CALL), answers('Done.')])

    turn = _stage(model)(_turn()).turn

    assert [section.id for section in turn.tool_sections] == ['home-cases/portal/en']
    assert len(turn.tool_calls) == 2


def test_later_calls_get_the_remaining_budget_as_their_timeout():
    monotonic = Monotonic()
    model = FakeLanguageModel(script=[asks(CASE_CALL), asks(CASE_CALL), answers('Done.')])
    stage = _stage(model, monotonic=monotonic)
    original = model.complete

    def slow(*args, **kwargs):
        monotonic.now += 20
        return original(*args, **kwargs)

    model.complete = slow
    stage(_turn())

    assert [request['timeout'] for request in model.requests] == [None, 40, 20]


def test_a_spent_budget_ends_the_turn_with_tool_limit_before_the_next_call():
    monotonic = Monotonic()
    model = FakeLanguageModel(script=[asks(CASE_CALL), answers('Too late.')])
    original = model.complete

    def slow(*args, **kwargs):
        monotonic.now += 60
        return original(*args, **kwargs)

    model.complete = slow
    outcome = _stage(model, monotonic=monotonic)(_turn())

    assert isinstance(outcome, Reply)
    assert outcome.reason is Reason.TOOL_LIMIT
    assert len(model.calls) == 1
    assert len(outcome.turn.tool_calls) == 1


def test_the_cap_is_checked_before_the_first_call_with_the_knowledge_usage():
    embedding = Usage('voyage-4', 1_000_000, 0, 'embedding')
    knowledge = Knowledge(text='The core.', source_ids=('knowledge/log.md',), usages=(embedding,))
    model = FakeLanguageModel()
    cap = Decimal('5')

    outcome = _stage(model, cap_eur=cap)(_turn(month_spend_eur=cap - cost_eur(embedding, PRICES), knowledge=knowledge))

    assert isinstance(outcome, Reply)
    assert outcome.reason is Reason.BUDGET_REACHED
    assert model.calls == []


def test_the_cap_is_checked_before_the_first_call_with_the_guards_usage():
    # Phase 5 (AD-7, AD-45): the input guardrail's own calls count against the cap like the embedding's
    guard = usage(input_tokens=1_000_000, output_tokens=0)
    model = FakeLanguageModel()
    cap = Decimal('5')

    turn = replace(_turn(month_spend_eur=cap - cost_eur(guard, PRICES)), guard_usages=(guard,))
    outcome = _stage(model, cap_eur=cap)(turn)

    assert isinstance(outcome, Reply)
    assert outcome.reason is Reason.BUDGET_REACHED
    assert model.calls == []


def test_the_cap_reached_mid_turn_stops_before_the_next_call():
    model = FakeLanguageModel(script=[asks(CASE_CALL), answers('Never sent.')])
    first_call = cost_eur(usage('tool_use'), PRICES)

    outcome = _stage(model, cap_eur=Decimal('1'))(_turn(month_spend_eur=Decimal('1') - first_call))

    assert isinstance(outcome, Reply)
    assert outcome.reason is Reason.BUDGET_REACHED
    assert outcome.answer == message_for(Reason.BUDGET_REACHED, 'en', outcome.turn.message_id.int)
    assert outcome.answer in BUDGET_MESSAGES[Reason.BUDGET_REACHED, 'en']
    assert len(model.calls) == 1
    assert outcome.turn.usages == (usage('tool_use'),)


@pytest.mark.parametrize('number', [0, 1, 2, 3])
@pytest.mark.parametrize('language', ['es', 'en'])
def test_the_cap_reply_is_the_budget_variant_for_the_message_id_in_the_page_language(number, language):
    # Story 21.2 (FR130, AD-54): as `budget` and `input_guardrail` end it
    model = FakeLanguageModel(script=[answers('Never sent.')])
    turn = replace(_turn(page_language=language, month_spend_eur=Decimal('1')), message_id=uuid.UUID(int=number))
    outcome = _stage(model, cap_eur=Decimal('1'))(turn)
    variants = BUDGET_MESSAGES[Reason.BUDGET_REACHED, language]
    assert outcome.answer == variants[number % len(variants)]
    assert model.calls == []


def test_under_the_cap_the_loop_goes_on():
    model = FakeLanguageModel(script=[asks(CASE_CALL), answers('Done.')])

    outcome = _stage(model, cap_eur=Decimal('1'))(_turn(month_spend_eur=Decimal('0.5')))

    assert isinstance(outcome, Continue)
    assert len(model.calls) == 2


def test_an_unpriced_model_counts_at_the_ceiling_price():
    model = FakeLanguageModel(
        script=[Completion('', usage(model='unpriced-model', input_tokens=1_000_000), (CASE_CALL,)), answers('No.')]
    )

    # 1M input tokens at the ceiling input price (1 USD) reach a cap of 1 EUR
    outcome = _stage(model, cap_eur=Decimal('1'))(_turn())

    assert outcome.reason is Reason.BUDGET_REACHED


def test_a_call_whose_only_cost_is_cache_tokens_reaches_the_cap_before_the_next_call():
    # Story 19.1 (FR114, AD-7): 1M cache-read tokens at 0.1 USD fill the 0.1 EUR left under the cap
    cached = Usage(MODEL, 0, 0, 'tool_use', cache_read_tokens=1_000_000)
    model = FakeLanguageModel(script=[Completion('', cached, (CASE_CALL,)), answers('Never sent.')])

    outcome = _stage(model, cap_eur=Decimal('1'))(_turn(month_spend_eur=Decimal('0.9')))

    assert outcome.reason is Reason.BUDGET_REACHED
    assert len(model.calls) == 1
    assert cost_eur(cached, PRICES) == Decimal('0.1')


def test_the_guards_cache_tokens_alone_reach_the_cap_before_the_first_call():
    guard = Usage(MODEL, 0, 0, 'end_turn', cache_write_tokens=1_000_000)
    model = FakeLanguageModel()

    turn = replace(_turn(month_spend_eur=Decimal('3.75')), guard_usages=(guard,))
    outcome = _stage(model, cap_eur=Decimal('5'))(turn)

    assert outcome.reason is Reason.BUDGET_REACHED
    assert model.calls == []


def test_cache_tokens_of_a_model_without_a_cache_rate_count_at_the_ceiling():
    # `voyage-4` is priced but has no cache rate: the whole call counts at the ceiling, its cache reads at 1 USD (the
    # highest input rate, above the configured 0.1)
    cached = Usage('voyage-4', 0, 0, 'tool_use', cache_read_tokens=1_000_000)
    model = FakeLanguageModel(script=[Completion('', cached, (CASE_CALL,)), answers('Never sent.')])

    outcome = _stage(model, cap_eur=Decimal('1'))(_turn(month_spend_eur=Decimal('0.9')))

    assert outcome.reason is Reason.BUDGET_REACHED


def test_a_cut_off_call_that_asks_for_tools_never_runs_them_and_ends_with_tool_limit():
    lookup = FakeKnowledgeLookup(cases={'portal': CASE_ROWS})
    model = FakeLanguageModel(script=[asks(CASE_CALL, text='Let me look that up', stop='max_tokens')])

    outcome = _stage(model, lookup)(_turn())

    # Its text is only a preamble to the calls, never the answer
    assert isinstance(outcome, Reply)
    assert outcome.reason is Reason.TOOL_LIMIT
    assert lookup.calls == []
    assert outcome.turn.cut_off is True
    assert outcome.turn.tool_calls == ()


def test_a_cut_off_call_without_tools_answers_with_its_text():
    model = FakeLanguageModel(script=[answers('The portal is', stop='max_tokens')])

    outcome = _stage(model)(_turn())

    assert isinstance(outcome, Continue)
    assert (outcome.turn.answer, outcome.turn.cut_off) == ('The portal is', True)


def test_a_blank_cut_off_answer_without_tools_stays_blank_as_before_phase_4():
    model = FakeLanguageModel(script=[answers('  ', stop='max_tokens')])

    outcome = _stage(model)(_turn())

    # The runner then fails the turn with NoAnswerError, as before the tools
    assert isinstance(outcome, Continue)
    assert outcome.turn.answer == '  '


def test_a_blank_answer_after_tool_steps_ends_with_tool_limit():
    model = FakeLanguageModel(script=[asks(CASE_CALL), answers(' ')])

    outcome = _stage(model)(_turn())

    assert isinstance(outcome, Reply)
    assert outcome.reason is Reason.TOOL_LIMIT
    assert len(outcome.turn.tool_calls) == 1


def test_a_cut_off_call_without_text_ends_with_tool_limit():
    model = FakeLanguageModel(script=[asks(CASE_CALL), asks(CASE_CALL, text='  ', stop='max_tokens')])

    outcome = _stage(model)(_turn())

    assert isinstance(outcome, Reply)
    assert outcome.reason is Reason.TOOL_LIMIT
    assert outcome.turn.cut_off is True
    assert len(outcome.turn.tool_calls) == 1


def test_cut_off_reflects_the_last_call_only():
    model = FakeLanguageModel(script=[asks(CASE_CALL), answers('Done.')])

    assert _stage(model)(_turn()).turn.cut_off is False


class ModelDownError(Exception):
    pass


def test_a_model_failure_on_the_first_call_raises_as_is():
    with pytest.raises(ModelDownError):
        _stage(FakeLanguageModel(script=[ModelDownError('down')]))(_turn())


def test_a_model_failure_on_a_later_call_carries_the_calls_already_billed():
    model = FakeLanguageModel(script=[asks(CASE_CALL), ModelDownError('down')])

    with pytest.raises(StageFailed) as raised:
        _stage(model)(_turn())

    assert isinstance(raised.value.__cause__, ModelDownError)
    turn = raised.value.turn
    assert turn.usages == (usage('tool_use'),)
    assert [record.name for record in turn.tool_calls] == ['get_case_study']
    assert [section.id for section in turn.tool_sections] == ['home-cases/portal/en']


def test_a_later_call_is_not_sent_with_less_than_the_minimum_budget_left():
    monotonic = Monotonic()
    model = FakeLanguageModel(script=[asks(CASE_CALL), answers('Too late.')])
    original = model.complete

    def slow(*args, **kwargs):
        monotonic.now += 60 - MIN_CALL_SECONDS + 0.5
        return original(*args, **kwargs)

    model.complete = slow
    outcome = _stage(model, monotonic=monotonic)(_turn())

    assert isinstance(outcome, Reply)
    assert outcome.reason is Reason.TOOL_LIMIT
    assert len(model.calls) == 1


def test_a_cap_without_prices_is_refused():
    with pytest.raises(ValueError, match='prices'):
        Generate(FakeLanguageModel(), FakeClock(), PROMPT, cap_eur=Decimal(1))


def test_without_tools_the_model_gets_no_definitions():
    model = FakeLanguageModel()

    Generate(model, FakeClock(), PROMPT)(_turn())

    assert model.requests == [{'tools': (), 'steps': (), 'timeout': None, 'may_use_tools': True, 'model': None}]


def test_the_runner_records_a_later_failure_with_call_1s_usage_and_tool_call():
    store = FakeConversationStore()
    model = FakeLanguageModel(script=[asks(CASE_CALL), ModelDownError('down')])

    def with_knowledge(turn):
        return Continue(replace(turn, knowledge=_turn().knowledge, month_spend_eur=Decimal(0)))

    with pytest.raises(ModelDownError):
        Runner(store, FakeClock(), (with_knowledge, _stage(model))).run('Tell me about the portal.', 'en')

    [saved] = store.saved
    assert (saved.reason, saved.error_kind) == (Reason.ERROR, 'ModelDownError')
    assert saved.turn.usages == (usage('tool_use'),)
    assert [(record.name, record.outcome) for record in saved.turn.tool_calls] == [('get_case_study', Outcome.OK)]


# Phase 6 (FR125, FR126, AD-28, AD-53): the router's model on every call, and the thinking blocks round-trip

STRONG = 'claude-sonnet-5-5'
STRONG_PRICES = Prices(
    per_model={**PRICES.per_model, STRONG: ModelPrice(Decimal(2), Decimal(10), Decimal('2.5'), Decimal('0.1'))},
    usd_to_eur=Decimal(1),
)
THINKING = {'type': 'thinking', 'thinking': '', 'signature': 'sig-1'}


def _strong_turn(**kwargs):
    return replace(_turn(**kwargs), route='complex', routed_model=STRONG)


def test_every_call_of_a_strong_turn_asks_the_strong_model_and_sends_its_thinking_back():
    first = Completion(
        text='',
        usage=usage('tool_use', model=STRONG),
        tool_uses=(CASE_CALL,),
        replay=(THINKING, {'type': 'tool_use', 'id': 'toolu_1', 'name': 'get_case_study', 'input': {}}),
    )
    model = FakeLanguageModel(script=[first, answers('The portal is a case.')])

    outcome = _stage(model, prices=STRONG_PRICES)(_strong_turn())

    assert isinstance(outcome, Continue)
    assert [request['model'] for request in model.requests] == [STRONG, STRONG]
    [step] = model.requests[1]['steps']
    # The first call's own content, thinking block unchanged, goes back with the tool results
    assert step.replay == first.replay
    assert step.outputs[0].tool_use_id == 'toolu_1'
    # And lives only in the loop: nothing on the turn holds it
    assert 'sig-1' not in repr(outcome.turn)


def test_the_cap_still_stops_a_strong_turn_before_its_next_call():
    model = FakeLanguageModel(
        script=[Completion(text='', usage=usage('tool_use', model=STRONG), tool_uses=(CASE_CALL,)), answers('No.')]
    )
    first_call = cost_eur(usage('tool_use', model=STRONG), STRONG_PRICES)

    outcome = _stage(model, cap_eur=Decimal('1'), prices=STRONG_PRICES)(
        _strong_turn(month_spend_eur=Decimal('1') - first_call)
    )

    assert isinstance(outcome, Reply)
    assert outcome.reason is Reason.BUDGET_REACHED
    assert [request['model'] for request in model.requests] == [STRONG]


def test_the_rewrite_in_the_other_language_asks_the_same_model():
    spanish = 'El portal es un caso de estudio que Nestor construyó para una empresa de logística, con su equipo.'
    model = FakeLanguageModel(script=[answers(spanish), answers('The portal is a case study.')])

    _stage(model, prices=STRONG_PRICES)(_strong_turn())

    assert [(request['model'], request['may_use_tools']) for request in model.requests] == [
        (STRONG, True),
        (STRONG, False),
    ]
