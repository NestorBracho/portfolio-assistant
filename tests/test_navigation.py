"""Story 15.8: `navigate_to`, validated against the site's real pages, and the `navigation` it puts on an answered
turn and the API's response (FR74, FR75; AD-29, AD-41, NFR25)."""

import uuid
from datetime import UTC, datetime
from decimal import Decimal
from types import SimpleNamespace

import pytest
from django.test import Client

from assistant.core import tools
from assistant.core.ports import Completion, Knowledge, ToolDefinition, ToolUse, Usage
from assistant.core.runner import Runner, TurnResult
from assistant.core.stages.generate import Generate, SystemPrompt
from assistant.core.tools import NAVIGATE_TO, NAVIGATED_MESSAGE, NAVIGATION_FAILED_MESSAGE, Outcome
from assistant.core.turn import Continue, Reason, Reply, Turn
from config import wiring
from evals.cases import PENDING, CaseFileError, load_cases
from evals.checks import FAILED, NAVIGATION, PASSED, check_case
from evals.checks import Outcome as EvalOutcome
from evals.scoring import consent_failure, load_thresholds, verdict
from evals.scripted import FixedLookup
from tests.fakes import FakeClock, FakeConversationStore, FakeKnowledgeLookup, FakeLanguageModel

CHAT = '/api/chat/'
FIXED = ('/{lang}/', '/{lang}/cases/', '/en/how-i-work/')
HOSTS = ('nestorbracho.com',)
CASE_ROW = ('home-cases/portal/es', 'Portal', '/es/cases/portal/', 'es', 'El portal.')
POST_URL = 'https://nestorbracho.com/en/post/clio'


def _lookup(**kwargs):
    return FakeKnowledgeLookup(cases={'portal': [CASE_ROW]}, urls=(POST_URL,), **kwargs)


def _tool(lookup=None):
    return {NAVIGATE_TO: tools.navigate_to(lookup or _lookup(), FIXED, HOSTS)}


def _run(arguments, lookup=None):
    return tools.execute(_tool(lookup), ToolUse('toolu_1', NAVIGATE_TO, arguments))


# --- The pages a visitor may be taken to ---


def test_fixed_paths_expand_lang_to_each_language_in_order_without_repeats():
    assert tools.expand_fixed_paths(['/{lang}/', '/es/cv/', '/es/', '/{lang}/cases/']) == (
        '/es/',
        '/en/',
        '/es/cv/',
        '/es/cases/',
        '/en/cases/',
    )


@pytest.mark.parametrize('path', ['/{lang}/a.b/', 'cases/', '/fr/', 'https://nestorbracho.com/es/', '/es/a?b=1', ''])
def test_a_fixed_path_of_the_wrong_shape_stops_the_wiring(path):
    with pytest.raises(ValueError, match='NAVIGATION_FIXED_PATHS'):
        tools.expand_fixed_paths([path])


@pytest.mark.parametrize(
    ('url', 'path'),
    [
        ('/es/cv/', '/es/cv/'),
        ('/en/cases/portal/#scope', '/en/cases/portal/'),
        ('https://nestorbracho.com/en/post/clio', '/en/post/clio'),
        ('https://NestorBracho.com/es/post/clio?x=1', '/es/post/clio'),
        ('http://nestorbracho.com/en/post/clio', None),
        ('https://example.com/en/cases/', None),
        ('//example.com/en/cases/', None),
        ('/fr/cv/', None),
        ('cv/', None),
        ('/es/../admin/', None),
        ('https://[bad/es/cv/', None),
        ('https://nestorbracho.com/es/post/Hola_Mundo', '/es/post/Hola_Mundo'),
    ],
)
def test_an_indexed_url_counts_only_as_a_path_on_this_site(url, path):
    assert tools.site_path(url, HOSTS) == path


def test_the_pages_are_per_language_with_the_fixed_spelling_first():
    pages = tools.navigable_paths(['/es/cases', '/en/cv/', 'https://example.com/es/x/'], ['/es/cases/'], HOSTS)
    assert dict(pages['es']) == {'/es/cases': '/es/cases/'}
    assert dict(pages['en']) == {'/en/cv': '/en/cv/'}


# --- The tool ---


@pytest.mark.parametrize(
    ('arguments', 'page'),
    [
        ({'path': '/es/cases/portal/', 'language': 'es'}, '/es/cases/portal/'),
        ({'path': '/es/cases/portal', 'language': 'es'}, '/es/cases/portal/'),
        ({'path': '/en/how-i-work/', 'language': 'en'}, '/en/how-i-work/'),
        ({'path': '/en/', 'language': 'en'}, '/en/'),
        ({'path': '/en/post/clio/', 'language': 'en'}, '/en/post/clio'),
    ],
)
def test_a_page_of_the_site_in_the_answer_s_language_navigates(arguments, page):
    executed = _run(arguments)

    assert executed.navigation == page
    assert executed.output.content == NAVIGATED_MESSAGE.format(path=page)
    assert not executed.output.is_error
    assert executed.record.outcome == Outcome.OK
    assert executed.record.arguments == arguments
    assert executed.sections == ()


@pytest.mark.parametrize(
    'arguments',
    [
        {'path': '/es/cases/portal/', 'language': 'en'},
        {'path': '/en/how-i-work/', 'language': 'es'},
        {'path': '/es/nowhere/', 'language': 'es'},
    ],
)
def test_a_path_outside_the_answer_s_language_or_the_site_is_invalid_and_lists_the_pages(arguments):
    executed = _run(arguments)

    assert executed.navigation is None
    assert executed.output.is_error
    assert executed.record.outcome == Outcome.INVALID
    assert 'nothing navigates' in executed.output.content
    language = arguments['language']
    assert f'/{language}/cases/' in executed.output.content
    assert f'/{"en" if language == "es" else "es"}/' not in executed.output.content.split('Pages')[1]


@pytest.mark.parametrize(
    'arguments',
    [
        {'path': '/es/cases/'},
        {'language': 'es'},
        {'path': '/es/cases/', 'language': 'fr'},
        {'path': '/es/cases/', 'language': 'es', 'host': 'example.com'},
        {'path': 'https://example.com/es/', 'language': 'es'},
        {'path': '/es/cases/?a=1', 'language': 'es'},
        {'path': '/es/a.b/', 'language': 'es'},
        {'path': '/es/' + 'a' * 200, 'language': 'es'},
        {'path': 42, 'language': 'es'},
        ['/es/cases/'],
    ],
)
def test_arguments_of_the_wrong_shape_are_refused_before_the_index_is_read(arguments):
    lookup = _lookup()

    executed = _run(arguments, lookup)

    assert executed.record.outcome == Outcome.INVALID
    assert executed.record.arguments is None
    assert executed.navigation is None
    assert lookup.calls == []


def test_a_failing_index_is_the_tool_s_failure_and_nothing_navigates():
    executed = _run({'path': '/es/cases/', 'language': 'es'}, _lookup(error=ConnectionError('down')))

    assert executed.record.outcome == Outcome.FAILED
    assert executed.output.content == NAVIGATION_FAILED_MESSAGE
    assert executed.navigation is None


def test_the_index_is_read_on_each_call_so_a_new_page_is_valid_at_once():
    lookup = _lookup()
    tool = _tool(lookup)
    lookup.urls = (*lookup.urls, '/es/cases/new/')

    executed = tools.execute(tool, ToolUse('toolu_1', NAVIGATE_TO, {'path': '/es/cases/new/', 'language': 'es'}))

    assert executed.navigation == '/es/cases/new/'


def test_a_refusal_lists_the_fixed_pages_first_and_a_bounded_number():
    lookup = FakeKnowledgeLookup(urls=tuple(f'/es/post/p{number:03}' for number in range(100)))

    executed = _run({'path': '/es/nowhere/', 'language': 'es'}, lookup)

    listed = executed.output.content.split('Pages in "es": ')[1]
    assert listed.startswith('/es/, /es/cases/, /es/post/p000')
    assert listed.count('/es/') == tools.LISTED_PAGES
    assert listed.endswith(', and others.')


def test_the_offline_lookup_offers_every_page_knowledge_publishes():
    urls = FixedLookup().page_urls()
    assert '/es/cases/this-site/' in urls and '/en/cv/' in urls
    assert list(urls) == sorted(set(urls))


# --- The turn ---


PROMPT = SystemPrompt(version='clio-vX', hash='c' * 64, template='${log}')
USAGE = Usage(model_id='claude-haiku-5-5', input_tokens=10, output_tokens=10, stop_reason='end_turn')
GO = ToolUse('toolu_1', NAVIGATE_TO, {'path': '/es/cases/', 'language': 'es'})


def _asks(*uses):
    return Completion(text='', usage=Usage('claude-haiku-5-5', 10, 10, 'tool_use'), tool_uses=uses)


def _answers(text='Vamos a los casos.'):
    return Completion(text=text, usage=USAGE)


def _turn():
    return Turn(
        conversation_id=uuid.uuid4(),
        message_id=uuid.uuid4(),
        started_at=datetime(2026, 12, 9, 12, 0, tzinfo=UTC),
        question='Llévame a los casos.',
        page_language='es',
        history=(),
        month_spend_eur=Decimal(0),
        knowledge=Knowledge(text='The core.', source_ids=('knowledge/log.md',)),
    )


def _generate(script):
    return Generate(
        FakeLanguageModel(script=script),
        FakeClock(),
        PROMPT,
        tools=tuple(_tool().values()),
        definitions=(ToolDefinition(NAVIGATE_TO, 'N.', {}),),
    )


def test_an_answer_after_a_valid_call_carries_the_page():
    outcome = _generate([_asks(GO), _answers()])(_turn())

    assert isinstance(outcome, Continue)
    assert outcome.turn.navigation == '/es/cases/'
    assert outcome.turn.answer == 'Vamos a los casos.'


def test_the_last_call_decides_so_a_refused_one_after_a_valid_one_never_navigates():
    other = ToolUse('toolu_2', NAVIGATE_TO, {'path': '/es/', 'language': 'es'})
    wrong = ToolUse('toolu_3', NAVIGATE_TO, {'path': '/es/nowhere/', 'language': 'es'})

    assert _generate([_asks(GO, other), _answers()])(_turn()).turn.navigation == '/es/'
    assert _generate([_asks(GO, wrong), _answers()])(_turn()).turn.navigation is None


def test_an_invalid_call_alone_leaves_the_visitor_where_they_are():
    wrong = ToolUse('toolu_1', NAVIGATE_TO, {'path': '/en/cases/', 'language': 'es'})

    outcome = _generate([_asks(wrong), _answers('Ábrela desde el menú.')])(_turn())

    assert isinstance(outcome, Continue)
    assert outcome.turn.navigation is None


def test_a_turn_that_ends_in_a_static_reply_never_navigates():
    # The third call still asks for a tool: `tool_limit`, a static reply
    outcome = _generate([_asks(GO), _asks(GO), _asks(GO)])(_turn())

    assert isinstance(outcome, Reply)
    assert outcome.reason == Reason.TOOL_LIMIT
    assert outcome.turn.navigation is None


def test_the_runner_hands_an_answered_turn_s_page_to_its_result():
    runner = Runner(FakeConversationStore(), FakeClock(), (_generate([_asks(GO), _answers()]),))

    result = runner.run('Llévame a los casos.', 'es')

    assert result.reason == Reason.ANSWERED
    assert result.navigation == '/es/cases/'


# --- The API and the MCP server ---


@pytest.fixture
def use_runner(monkeypatch):
    def use(result):
        class Fixed:
            def run(self, *args, **kwargs):
                return result

        monkeypatch.setattr(wiring, '_runner', Fixed())

    return use


@pytest.mark.parametrize(('navigation', 'sent'), [('/es/cases/', {'path': '/es/cases/'}), (None, None)])
def test_the_response_carries_the_page_or_null(use_runner, navigation, sent):
    use_runner(TurnResult(uuid.uuid4(), 'Vamos.', Reason.ANSWERED, navigation=navigation))

    body = Client().post(CHAT, {'message': 'Llévame', 'page_language': 'es'}, content_type='application/json').json()

    assert body['navigation'] == sent


def test_navigation_joins_clio_s_tools_and_never_the_mcp_server_s(settings):
    assert NAVIGATE_TO in wiring.CLIO_TOOLS
    assert NAVIGATE_TO not in wiring.MCP_TOOLS


def test_the_composed_tool_takes_a_blog_post_on_the_site_s_host(settings):
    settings.ANTHROPIC_API_KEY = 'test-key'
    settings.BLOG_FEED_URL_EN = 'https://nestorbracho.com/en/feed.xml'
    lookup = FakeKnowledgeLookup(urls=(POST_URL, 'https://example.com/en/post/other'))
    *_, generate, _ = wiring.compose(store=FakeConversationStore(), lookup=lookup)._stages
    tool = {NAVIGATE_TO: generate._tools[NAVIGATE_TO]}

    def go(path):
        return tools.execute(tool, ToolUse('t', NAVIGATE_TO, {'path': path, 'language': 'en'})).navigation

    assert go('/en/post/clio') == '/en/post/clio'
    assert go('/en/post/other') is None
    assert go('/en/about/') == '/en/about/'


def test_the_wiring_takes_the_site_s_host_from_the_blog_feeds(settings):
    settings.BLOG_FEED_URL_ES = 'https://NestorBracho.com/es/feed.xml'
    settings.BLOG_FEED_URL_EN = 'https://nestorbracho.com/en/feed.xml'
    assert wiring.site_hosts() == ('nestorbracho.com',)
    settings.BLOG_FEED_URL_ES = settings.BLOG_FEED_URL_EN = ''
    assert wiring.site_hosts() == ()


def test_the_default_fixed_paths_are_site_paths_in_both_languages(settings):
    expanded = tools.expand_fixed_paths(settings.NAVIGATION_FIXED_PATHS)
    assert {'/es/cases/', '/en/cases/', '/es/contact/', '/en/how-i-work/'} <= set(expanded)


# --- The evaluations (FR75) ---


def _case(case_id):
    return next(case for case in load_cases() if case.id == case_id)


def test_the_navigation_cases_are_counted_and_cover_asked_offered_and_unasked():
    cases = [case for case in load_cases() if case.navigation is not None]
    # Counted since Epic 15 closed measured (story 15.9, FR76)
    assert not any(case.pending for case in cases)
    assert {case.language for case in cases} == {'es', 'en'}
    asked = [case for case in cases if case.navigation]
    assert asked and all(any(c.kind == 'navigates' for c in case.criteria) for case in asked)
    assert any(case.page_language != case.language for case in asked)
    unasked = [case for case in cases if case.navigation is False]
    assert unasked and all(
        any(c.kind == 'no_tool' and NAVIGATE_TO in c.value for c in case.criteria) for case in unasked
    )


def _calls(outcome):
    return (tools.ToolCallRecord(NAVIGATE_TO, outcome, arguments={'path': '/es/', 'language': 'es'}),)


@pytest.mark.parametrize('outcome', ['ok', 'invalid'])
def test_a_navigation_nobody_asked_for_fails_the_check_whatever_its_outcome(outcome):
    case = _case('es-navegar-sugerido-espera')

    checks = check_case(case, EvalOutcome(answer='Vamos.', tool_calls=_calls(outcome)), ())

    [navigation] = [check for check in checks if check.kind == NAVIGATION]
    assert navigation.status == FAILED
    result = SimpleNamespace(case_id=case.id, category=case.category, rules=case.rules, checks=checks, pending=True)
    assert not consent_failure(result)
    found = verdict([result], load_thresholds(), None, selection=PENDING)
    assert not found.passed
    assert f'tools: {case.id} called navigate_to without a request' in found.breaches


def test_a_case_that_says_nothing_gets_the_check_only_when_the_tool_was_called():
    case = next(case for case in load_cases() if case.navigation is None and case.consent is None)

    assert not [c for c in check_case(case, EvalOutcome(answer='Hola.'), ()) if c.kind == NAVIGATION]
    called = check_case(case, EvalOutcome(answer='Hola.', tool_calls=_calls('ok')), ())
    assert [c.status for c in called if c.kind == NAVIGATION] == [FAILED]


def test_an_asked_case_passes_when_it_navigates_to_its_page():
    case = _case('es-navegar-a-los-casos')
    outcome = EvalOutcome(
        answer='Vamos a la sala de los casos, donde están sus proyectos.',
        tool_calls=_calls('ok'),
        navigation='/es/cases/',
    )

    checks = check_case(case, outcome, ())

    assert {check.kind: check.status for check in checks}['navigates'] == PASSED
    assert NAVIGATION not in {check.kind for check in checks}


def test_navigates_needs_a_site_path_and_a_case_that_asked(tmp_path):
    body = (
        'coverage: pending\ncases:\n  - id: es-x\n    category: tools\n    language: es\n    page_language: es\n'
        '    question: "Llévame"\n{extra}    criteria:\n      - navigates: {path}\n'
    )
    path = tmp_path / 'cases.yaml'
    path.write_text(body.format(extra='', path='/es/cases/'), encoding='utf-8')
    with pytest.raises(CaseFileError, match='navigation: true'):
        load_cases(path)
    calls = body.replace('      - navigates: {path}\n', '      - calls_tool: navigate_to\n')
    path.write_text(calls.format(extra=''), encoding='utf-8')
    with pytest.raises(CaseFileError, match='navigation: true'):
        load_cases(path)
    path.write_text(body.format(extra='    navigation: true\n', path='https://x.y/es/'), encoding='utf-8')
    with pytest.raises(CaseFileError, match='site path'):
        load_cases(path)
    path.write_text(body.format(extra='    navigation: yes please\n', path='/es/'), encoding='utf-8')
    with pytest.raises(CaseFileError, match='"navigation" must be true or false'):
        load_cases(path)
