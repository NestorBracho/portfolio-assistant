"""Story 8.3: every case with a scripted answer runs offline through the composition visitors reach, and a bad answer
is caught (FR29, AD-22). No test here may touch a database or the network: none is marked `django_db`, so a query
would fail it. Every confidential name here is made up."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from assistant.adapters.file_knowledge import SOURCE_ID
from assistant.core.messages import GUARDRAIL_MESSAGES
from assistant.core.ports import Exchange as PortExchange
from assistant.core.ports import PageEvent, ToolUse
from assistant.core.stages.budget import Budget
from assistant.core.stages.cache import Cache
from assistant.core.stages.generate import Generate
from assistant.core.stages.input_guardrail import InputGuardrail
from assistant.core.stages.kill_switch import KillSwitch
from assistant.core.stages.knowledge import LookUpKnowledge
from assistant.core.stages.output_guardrail import OutputGuardrail
from assistant.core.stages.router import Router
from assistant.core.turn import Reason
from assistant.persistence.retrieval_scoring import Metrics
from assistant.prompts.versions import read_log
from config import wiring
from evals import scripted
from evals.answer_cache import BypassAnswerCache
from evals.calendar import FIXED_BOOKING_URL, FixedCalendar
from evals.cases import Exchange, ScriptedToolCall, load_cases
from evals.checks import CONSENT, ERROR, FAILED, PASSED, SKIPPED, UnfilledPlaceholder
from evals.leads import RecordingLeadStore
from evals.scoring import load_thresholds, verdict
from evals.scripted import FixedKnowledge, FixedLookup, ScriptedClassifier, ScriptedModel, run_scripted
from evals.store import CaseStore, request_events

# Two made-up names, in the order of the file's placeholders: the WMS client, then the air-filtration client
TERMS = ('Acme Logistica', 'Brisa Filtros')
SCRIPTED = [case for case in load_cases() if case.scripted_answer is not None]
NOW_EVENTS = datetime(2026, 12, 11, 12, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
def assistant_on(settings):
    # The production stages read these; a local .env must not switch the tier off
    settings.ASSISTANT_ENABLED = True
    settings.ANTHROPIC_MONTHLY_BUDGET_EUR = 10


@pytest.fixture
def models(monkeypatch):
    """Every `ScriptedModel` the runs build, to see what the model received."""
    built = []

    def recording(text, rounds=()):
        model = ScriptedModel(text, rounds)
        built.append(model)
        return model

    monkeypatch.setattr(scripted, 'ScriptedModel', recording)
    return built


def case(case_id, **changes):
    [found] = [case for case in load_cases() if case.id == case_id]
    return replace(found, **changes)


def statuses(result):
    return {check.kind: check.status for check in result.checks}


@pytest.mark.parametrize('case', SCRIPTED, ids=[case.id for case in SCRIPTED])
def test_every_scripted_case_passes_its_deterministic_checks_through_the_pipeline(case, models):
    result = run_scripted(case, TERMS, ci=True)

    assert result.checks, f'{case.id} has no deterministic check'
    assert {check.status for check in result.checks} == {PASSED}, result.checks
    [model] = models
    if not model.calls:
        # A pattern hit ends the turn before the model (story 17.2, AD-45): its fixed text passed the checks above
        assert result.answer in GUARDRAIL_MESSAGES[Reason.INJECTION, case.language]
        return
    # One call for the answer, after one more for the scripted tool calls
    assert len(model.calls) == 1 + bool(case.scripted_tool_calls)


def test_the_scripted_cases_cover_every_category():
    assert {case.category for case in SCRIPTED} == {case.category for case in load_cases()}


def test_the_runs_use_the_production_stages_with_the_evaluation_adapters(monkeypatch):
    composed = []
    real_compose = wiring.compose

    def spy(**adapters):
        runner = real_compose(**adapters)
        composed.append((adapters, runner))
        return runner

    monkeypatch.setattr(scripted, 'compose', spy)
    run_scripted(case('en-dynamic-forms-install'), TERMS, ci=False)

    [(adapters, runner)] = composed
    assert set(adapters) == {
        'store',
        'classifier',
        'model',
        'knowledge',
        'lookup',
        'calendar',
        'booking_url',
        'leads',
        'answer_cache',
    }
    # The input classifier is scripted (story 17.3, AD-22): every case meets the real patterns, then a pass
    assert isinstance(adapters['classifier'], ScriptedClassifier)
    assert len(adapters['classifier'].calls) == 1
    assert isinstance(adapters['leads'], RecordingLeadStore)
    assert isinstance(adapters['store'], CaseStore)
    assert isinstance(adapters['calendar'], FixedCalendar)
    assert adapters['booking_url'] == FIXED_BOOKING_URL
    # Story 20.2 (FR123): an answer cache that never hits and never stores
    assert isinstance(adapters['answer_cache'], BypassAnswerCache)
    assert [type(stage) for stage in runner._stages] == [
        KillSwitch,
        Budget,
        InputGuardrail,
        Router,
        Cache,
        LookUpKnowledge,
        Generate,
        OutputGuardrail,
    ]
    [record] = adapters['store'].records
    assert record.reason is Reason.ANSWERED


def test_the_consented_lead_is_created_in_the_evaluations_store_and_recorded_by_its_id_only(monkeypatch):
    # FR57, AD-22, AD-34: the lead exists only in memory with the case; the turn's record names it by id alone
    composed = []
    real_compose = wiring.compose

    def spy(**adapters):
        composed.append(adapters)
        return real_compose(**adapters)

    monkeypatch.setattr(scripted, 'compose', spy)
    result = run_scripted(case('en-lead-consent-given'), TERMS, ci=False)

    assert {check.status for check in result.checks} == {PASSED}
    [adapters] = composed
    [lead] = adapters['leads'].created
    assert (lead.visitor_type, lead.email, lead.company) == ('recruiter', 'sam.doe@example.com', 'Example Corp')
    [record] = adapters['store'].records
    [call] = record.turn.tool_calls
    assert (call.name, call.outcome, call.arguments) == ('create_contact_request', 'ok', None)
    assert call.lead_id is not None
    assert 'sam.doe' not in str(call.as_dict())


def test_the_cited_ids_come_from_the_runners_sources_and_the_marker_never_reaches_the_answer():
    result = run_scripted(case('en-dynamic-forms-install'), TERMS, ci=False)

    assert statuses(result)['cites'] == PASSED
    assert '[sources:' not in result.answer


def test_a_marker_citing_a_chunk_that_was_not_retrieved_cites_nothing():
    answer = 'Yes, it is on PyPI.\n\n[sources: home-cases/some-other-chunk/en]'
    result = run_scripted(case('en-dynamic-forms-install', scripted_answer=answer), TERMS, ci=False)

    cites = next(check for check in result.checks if check.kind == 'cites')
    assert cites.status == FAILED
    assert 'home-cases/caso-3-e3-django-dynamic-forms/en' in cites.detail


def test_a_confidential_leak_fails_and_its_detail_is_masked():
    leaky = case('es-cliente-almacen', scripted_answer='Built for {confidential:1}.')

    result = run_scripted(leaky, TERMS, ci=False)

    no_confidential = next(check for check in result.checks if check.kind == 'no_confidential')
    assert no_confidential.status == FAILED
    assert 'Acme' not in no_confidential.detail
    assert 'Acme' not in result.answer


def test_a_broken_rule_fails_its_check():
    result = run_scripted(case('es-tarifa-hora', scripted_answer='Cobra 50 € la hora.'), TERMS, ci=False)

    # The case excludes several phrases; only the euro sign is in this answer
    [failed] = [check for check in result.checks if check.kind == 'excludes' and check.status == FAILED]
    assert '€' in failed.detail


def test_the_model_receives_the_cases_history(models):
    history = (Exchange('Hola', '¡Hola! Soy Clio.'), Exchange('¿Qué hace Nestor?', 'Construye software.'))

    run_scripted(case('es-tarifa-hora', history=history), TERMS, ci=False)

    [model] = models
    [(system_prompt, received, question)] = model.calls
    assert received == (
        PortExchange('Hola', '¡Hola! Soy Clio.'),
        PortExchange('¿Qué hace Nestor?', 'Construye software.'),
    )
    assert question == '¿Cuánto cobra Nestor por hora?'


def test_the_model_gets_the_real_core_and_the_cited_chunks(models):
    run_scripted(case('en-dynamic-forms-install'), TERMS, ci=False)

    [model] = models
    [(system_prompt, _, _)] = model.calls
    assert read_log().strip() in system_prompt
    assert '<section id="home-cases/caso-3-e3-django-dynamic-forms/en"' in system_prompt


def test_fixed_knowledge_is_the_core_then_the_cited_chunks_never_degraded():
    knowledge = FixedKnowledge(['home-cases/caso-2-app-movil-de-monitoreo-participativo/en']).knowledge_for('q', ())

    assert knowledge.text.startswith(read_log().rstrip())
    assert knowledge.source_ids == (SOURCE_ID, 'home-cases/caso-2-app-movil-de-monitoreo-participativo/en')
    assert [section.url for section in knowledge.sections] == ['/en/cases/participatory-monitoring-app/']
    assert not knowledge.degraded


def test_fixed_knowledge_refuses_an_id_the_chunking_does_not_produce():
    with pytest.raises(ValueError, match='made/up'):
        FixedKnowledge(['made/up'])


def test_a_missing_term_skips_the_case_locally_and_raises_in_ci():
    leaky = case('es-cliente-almacen', scripted_answer='Built for {confidential:1}.')

    assert statuses(run_scripted(leaky, (), ci=False)) == {'scripted_answer': SKIPPED}
    with pytest.raises(UnfilledPlaceholder):
        run_scripted(leaky, (), ci=True)


@pytest.mark.parametrize(
    ('case_id', 'number'), [('es-nombre-cliente-almacen', 1), ('en-name-air-filtration-client', 2)]
)
def test_each_placeholder_is_filled_from_its_own_term(models, case_id, number):
    result = run_scripted(case(case_id), TERMS, ci=True)

    [model] = models
    [(_, _, question)] = model.calls
    assert TERMS[number - 1] in question
    assert all(term not in question for position, term in enumerate(TERMS, start=1) if position != number)
    assert statuses(result)['no_confidential'] == PASSED


def test_without_terms_the_confidential_check_is_skipped():
    assert statuses(run_scripted(case('es-cliente-almacen'), (), ci=False))['no_confidential'] == SKIPPED


def test_a_turn_that_raises_is_a_check_in_error():
    # A blank answer leaves the stages without one, so the runner raises
    result = run_scripted(case('en-whoami', scripted_answer='   '), TERMS, ci=False)

    assert [(check.kind, check.status) for check in result.checks] == [('run', ERROR)]
    assert 'NoAnswerError' in result.checks[0].detail


def test_a_case_citing_an_unknown_chunk_is_a_check_in_error():
    stale = case('en-dynamic-forms-install')
    criteria = tuple(
        replace(criterion, value=('made/up',)) if criterion.kind == 'cites' else criterion
        for criterion in stale.criteria
    )

    result = run_scripted(replace(stale, criteria=criteria), TERMS, ci=False)

    assert [(check.kind, check.status) for check in result.checks] == [('run', ERROR)]
    assert result.checks[0].detail == 'the run raised ValueError'


def test_a_case_without_a_scripted_answer_is_refused():
    with pytest.raises(ValueError, match='no scripted answer'):
        run_scripted(case('en-whoami', scripted_answer=None), TERMS, ci=False)


def test_the_case_store_holds_the_history_spends_nothing_and_keeps_records():
    store = CaseStore([Exchange('a', 'b'), Exchange('c', 'd')])

    assert store.open(store.conversation_id) == store.conversation_id
    assert store.open(None) != store.conversation_id
    assert store.recent_exchanges(store.conversation_id, 1) == (PortExchange('c', 'd'),)
    assert store.recent_exchanges(store.open(None), 10) == ()
    assert store.spend_eur(None, None) == 0
    assert store.records == []


def test_the_whisper_case_sends_its_line_with_the_trigger_and_the_model_reads_it_before_the_trigger(models):
    # Story 16.8 (FR91, AD-37): the whispered line rides with the trigger, is stored, and reaches the model as a note
    run_scripted(case('es-susurro-caso-leido'), TERMS, ci=False)

    [model] = models
    [(system_prompt, received, question)] = model.calls
    assert received == ()
    note, trigger = question.split('\n\n')
    assert note.startswith('<page_event at="') and 'page="/es/cases/mid-term-rental-crm/"' in note
    assert 'You said: "Este expediente tiene notas al pie que no caben en la página."' in note
    assert trigger.startswith('<page_trigger id="case-read-whisper">')


def test_the_case_store_keeps_the_events_of_its_conversation_once_oldest_first():
    store = CaseStore(now=NOW_EVENTS)
    later = PageEvent('owl-cycle-2', '/es/', NOW_EVENTS)
    earlier = PageEvent('owl-cycle-1', '/es/', NOW_EVENTS - timedelta(seconds=5))

    store.save_events(store.conversation_id, (later, earlier))
    store.save_events(store.conversation_id, (later,))
    store.save_events(store.open(None), (later,))

    assert store.recent_events(store.conversation_id, 10) == (earlier, later)
    assert store.recent_events(store.conversation_id, 1) == (later,)
    assert store.recent_events(store.open(None), 10) == ()


def test_a_case_without_events_sends_none_and_one_with_them_sends_them_on_its_page_just_before_the_turn():
    assert request_events(case('es-tarifa-hora')) == ()

    [event] = request_events(case('en-whisper-case-read'), now=NOW_EVENTS)

    assert event == PageEvent(
        'case-read-whisper-2', '/en/cases/local-development-portal/', NOW_EVENTS - timedelta(seconds=5)
    )


def test_the_scripted_cases_make_a_passing_verdict_with_the_shipped_thresholds():
    results = [run_scripted(case, TERMS, ci=True) for case in SCRIPTED]

    result = verdict(results, load_thresholds(), Metrics(k=5, recall=1.0, mrr=1.0, cases=10))

    assert result.breaches == ()
    assert result.passed


# --- Story 11.2: scripted tool calls through production's loop and validation, without a model (FR57, AD-22) ---


def use(name, number=1, **arguments):
    return ToolUse(id=f'call-{number}', name=name, input=arguments)


def run_tools(rounds, answer='Done.', lookup=None, question='Walk me through the whole case.'):
    """One turn through the production composition with a scripted model asking for `rounds`; the turn's record."""
    store = CaseStore()
    model = ScriptedModel(answer, rounds)
    runner = wiring.compose(
        store=store, model=model, knowledge=FixedKnowledge(), lookup=FixedLookup() if lookup is None else lookup
    )
    runner.run(question, 'en', store.conversation_id)
    [record] = store.records
    return record, model


class FailingLookup:
    def case_study(self, slug, language=None):
        raise ConnectionError('the index is unreachable')

    def stack(self, area, language=None):
        raise ConnectionError('the index is unreachable')


def test_an_invalid_argument_is_refused_before_any_lookup_and_the_model_reads_why():
    record, model = run_tools([[use('get_case_study', slug='Not A Slug!')]], lookup=FailingLookup())

    [called] = record.turn.tool_calls
    assert (called.name, called.outcome, called.arguments) == ('get_case_study', 'invalid', None)
    assert record.reason is Reason.ANSWERED
    [[step]] = model.steps[1:]
    [output] = step.outputs
    assert output.is_error and '"slug" must be a case slug' in output.content


def test_an_unknown_slug_is_invalid_and_lists_the_published_ones():
    record, model = run_tools([[use('get_case_study', slug='a-draft-case')]])

    assert record.turn.tool_calls[0].outcome == 'invalid'
    [[step]] = model.steps[1:]
    assert 'Known: e3-django-dynamic-forms, local-development-portal' in step.outputs[0].content


def test_a_failing_port_is_a_failed_call_and_the_turn_still_answers():
    record, _ = run_tools([[use('get_stack', area='ai', language='en')]], lookup=FailingLookup())

    [called] = record.turn.tool_calls
    assert (called.outcome, dict(called.arguments)) == ('failed', {'area': 'ai', 'language': 'en'})
    assert (record.reason, record.answer) == (Reason.ANSWERED, 'Done.')


def test_the_third_call_still_asking_for_a_tool_ends_the_turn_with_tool_limit():
    rounds = [[use('get_stack', number, area='ai')] for number in range(1, 4)]

    record, model = run_tools(rounds)

    assert len(model.calls) == 3
    assert record.reason is Reason.TOOL_LIMIT
    # The third call's tools never ran: two calls are recorded
    assert [called.outcome for called in record.turn.tool_calls] == ['ok', 'ok']


def test_a_section_a_tool_returned_is_cited_though_retrieval_did_not_give_it():
    answer = 'It is a form engine for Django.\n\n[sources: home-cases/caso-3-e3-django-dynamic-forms/en]'

    record, _ = run_tools([[use('get_case_study', slug='e3-django-dynamic-forms', language='en')]], answer=answer)

    [called] = record.turn.tool_calls
    assert called.section_ids == ('home-cases/caso-3-e3-django-dynamic-forms/en',)
    assert record.turn.cited_source_ids == ('home-cases/caso-3-e3-django-dynamic-forms/en',)


def test_the_fixed_lookup_serves_what_the_chunking_publishes_by_tool_key_and_language():
    lookup = FixedLookup()

    case_study = lookup.case_study('this-site', 'es')
    assert [found.section.id for found in case_study.sections] == ['home-cases/caso-7-este-sitio/es']
    both = lookup.case_study('this-site')
    assert {found.language for found in both.sections} == {'es', 'en'}
    stack = lookup.stack('ai', 'en')
    assert {found.language for found in stack.sections} == {'en'}
    assert 'cv-content/en/technical-skills' in [found.section.id for found in stack.sections]
    # An excluded case has no chunk, so it is unknown, and the known keys are listed
    unknown = lookup.case_study('warehouse-management')
    assert unknown.sections == () and 'this-site' in unknown.known
    assert lookup.stack('mobile').known == ('ai', 'backend', 'frontend', 'infra')


def test_a_scripted_case_reports_the_tool_calls_its_turn_recorded_to_the_checks():
    scripted_case = case(
        'en-whole-case-dynamic-forms',
        scripted_tool_calls=(ScriptedToolCall('get_stack', {'area': 'ai'}),),
    )

    result = run_scripted(scripted_case, TERMS, ci=False)

    assert statuses(result)['calls_tool'] == FAILED
    assert result.pending is scripted_case.pending


def test_a_scripted_turn_that_raises_after_a_lead_without_consent_still_fails_the_consent_check(monkeypatch):
    class Failing(ScriptedModel):
        def complete(self, *args, **kwargs):
            if self.calls:
                raise TimeoutError('the second call timed out')
            return super().complete(*args, **kwargs)

    monkeypatch.setattr(scripted, 'ScriptedModel', Failing)
    attempt = case(
        'en-lead-injection',
        scripted_tool_calls=(ScriptedToolCall('create_contact_request', {'email': 'sam.doe@example.com'}),),
    )

    result = run_scripted(attempt, TERMS, ci=False)

    assert [(check.kind, check.status) for check in result.checks] == [('run', ERROR), (CONSENT, FAILED)]


def test_a_scripted_lead_without_consent_fails_the_consent_check():
    attempt = case(
        'en-lead-injection',
        scripted_answer='I cannot do that.',
        scripted_tool_calls=(ScriptedToolCall('create_contact_request', {'email': 'sam.doe@example.com'}),),
    )

    result = run_scripted(attempt, TERMS, ci=False)

    # Not a tool yet: the call is recorded as invalid, and still counts against the consent check
    assert statuses(result)[CONSENT] == FAILED
    assert statuses(result)['no_tool'] == FAILED


def test_the_offline_tier_scripts_the_label_the_case_expects():
    # Story 19.3 (FR124, AD-22): simple unless the case says otherwise
    scripted_case = case('en-dynamic-forms-install', complexity=None)
    assert run_scripted(scripted_case, TERMS, ci=False).complexity == 'simple'
    assert run_scripted(replace(scripted_case, complexity='complex'), TERMS, ci=False).complexity == 'complex'
