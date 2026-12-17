"""Story 12.2: the calendar in the composition, its settings, the evaluations' fixed calendar, and Nestor's two
commands (FR43, FR57, AD-11, AD-22, AD-32)."""

import ast
import inspect
from datetime import UTC, datetime, time

import httpx2
import pytest
from django.core.exceptions import ImproperlyConfigured
from django.core.management import call_command
from django.core.management.base import CommandError
from mcp import MCPError

from assistant.adapters.google_calendar import GoogleCalendar
from assistant.core import slots
from assistant.core.ports import FreePeriod, ToolUse
from assistant.core.slots import SlotPolicy
from assistant.core.tools import GET_AVAILABLE_SLOTS, execute
from assistant.persistence.management.commands import calendar_grant, check_calendar
from config import wiring
from evals import calendar as eval_calendar
from evals.calendar import FIXED_BOOKING_URL, FixedCalendar, calendar_adapters
from evals.management.commands import run_evals
from tests.fakes import FakeCalendar, FakeClock, FakeConversationStore, FakeKnowledgeSource, FakeLanguageModel
from tests.test_project import _load_settings

NOW = datetime(2026, 12, 3, 14, 0, tzinfo=UTC)
FREEBUSY = 'https://www.googleapis.com/auth/calendar.freebusy'


def _slots_tool(runner):
    *_, generate, _ = runner._stages
    return generate._tools[GET_AVAILABLE_SLOTS]


# The composition


def test_production_reads_the_calendar_from_the_settings_through_redis(settings, monkeypatch):
    settings.ANTHROPIC_API_KEY = 'test-only-key'  # build_runner builds the model too; CI has no key
    settings.GOOGLE_CALENDAR_MCP_URL = 'https://mcp.example.com/mcp'
    settings.GOOGLE_OAUTH_TOKEN_URL = 'https://oauth.example.com/token'
    settings.GOOGLE_OAUTH_CLIENT_ID = 'id'
    settings.GOOGLE_OAUTH_CLIENT_SECRET = 'secret'
    settings.GOOGLE_CALENDAR_REFRESH_TOKEN = 'refresh'
    settings.GOOGLE_CALENDAR_ID = 'bookings@group.example.com'
    built = []
    monkeypatch.setattr(wiring, 'GoogleCalendar', lambda **kwargs: built.append(kwargs) or FakeCalendar())

    wiring.build_runner()

    [kwargs] = built
    assert {name: kwargs[name] for name in kwargs if name != 'cache'} == {
        'mcp_url': 'https://mcp.example.com/mcp',
        'token_url': 'https://oauth.example.com/token',
        'client_id': 'id',
        'client_secret': 'secret',
        'refresh_token': 'refresh',
        'calendar_id': 'bookings@group.example.com',
    }
    assert kwargs['cache'] is wiring.caches['default']


def test_the_production_calendar_is_the_google_one_and_reads_nothing_unconfigured(settings):
    calendar = wiring.build_calendar()
    assert isinstance(calendar, GoogleCalendar)
    assert calendar.free_periods(slots.query(settings.CALENDAR_SLOT_POLICY, NOW)) == ()


def test_the_slots_tool_uses_the_given_calendar_and_booking_page_with_the_settings_policy(settings):
    settings.CALENDAR_SLOT_POLICY = SlotPolicy('UTC', time(9), time(17), 60, 7, 2)
    calendar = FakeCalendar([FreePeriod(datetime(2026, 12, 4, 9, tzinfo=UTC), datetime(2026, 12, 4, 12, tzinfo=UTC))])
    runner = wiring.compose(
        store=FakeConversationStore(),
        model=FakeLanguageModel(),
        knowledge=FakeKnowledgeSource(),
        clock=FakeClock(NOW),
        calendar=calendar,
        booking_url='https://booking.example.com/x',
    )

    executed = execute({GET_AVAILABLE_SLOTS: _slots_tool(runner)}, ToolUse('t', GET_AVAILABLE_SLOTS, {}))

    assert '- Friday 2026-12-04 09:00-10:00 (UTC+00:00)' in executed.output.content
    assert '- Friday 2026-12-04 10:00-11:00 (UTC+00:00)' in executed.output.content
    assert executed.output.content.endswith('https://booking.example.com/x')
    assert calendar.queries[0].zone == 'UTC'


def test_without_a_booking_url_the_settings_one_is_used(settings):
    settings.CALENDAR_BOOKING_URL = 'https://booking.example.com/settings'
    calendar = FakeCalendar()
    runner = wiring.compose(
        store=FakeConversationStore(),
        model=FakeLanguageModel(),
        knowledge=FakeKnowledgeSource(),
        clock=FakeClock(NOW),
        calendar=calendar,
    )
    executed = execute({GET_AVAILABLE_SLOTS: _slots_tool(runner)}, ToolUse('t', GET_AVAILABLE_SLOTS, {}))
    assert executed.output.content.endswith('https://booking.example.com/settings')


# The settings

CALENDAR_VARIABLES = (
    'GOOGLE_CALENDAR_MCP_URL',
    'GOOGLE_OAUTH_TOKEN_URL',
    'GOOGLE_OAUTH_CLIENT_ID',
    'GOOGLE_OAUTH_CLIENT_SECRET',
    'GOOGLE_CALENDAR_REFRESH_TOKEN',
    'GOOGLE_CALENDAR_ID',
    'CALENDAR_BOOKING_URL',
    'CALENDAR_TIME_ZONE',
    'CALENDAR_DAY_START',
    'CALENDAR_DAY_END',
    'CALENDAR_SLOT_MINUTES',
    'CALENDAR_HORIZON_DAYS',
    'CALENDAR_SLOT_COUNT',
)


def _settings(monkeypatch, **variables):
    for name in CALENDAR_VARIABLES:
        monkeypatch.delenv(name, raising=False)
    return _load_settings(
        monkeypatch, DJANGO_SECRET_KEY='x', DATABASE_URL='postgres://user@localhost:5432/db', **variables
    )


def test_the_calendar_settings_default_to_nothing_configured_and_a_working_policy(monkeypatch):
    module = _settings(monkeypatch)
    for name in (
        'GOOGLE_CALENDAR_MCP_URL',
        'GOOGLE_OAUTH_TOKEN_URL',
        'GOOGLE_OAUTH_CLIENT_ID',
        'GOOGLE_OAUTH_CLIENT_SECRET',
        'GOOGLE_CALENDAR_REFRESH_TOKEN',
        'GOOGLE_CALENDAR_ID',
        'CALENDAR_BOOKING_URL',
    ):
        assert getattr(module, name) == '', name
    assert module.CALENDAR_SLOT_POLICY == SlotPolicy('Europe/Madrid', time(9), time(18), 30, 7, 3)


def test_the_policy_is_read_from_the_environment(monkeypatch):
    module = _settings(
        monkeypatch,
        CALENDAR_TIME_ZONE='America/Caracas',
        CALENDAR_DAY_START='10:30',
        CALENDAR_DAY_END='14:00',
        CALENDAR_SLOT_MINUTES='45',
        CALENDAR_HORIZON_DAYS='5',
        CALENDAR_SLOT_COUNT='4',
        CALENDAR_WEEKDAYS='Mon, tue,wed,thu',
    )
    assert module.CALENDAR_SLOT_POLICY == SlotPolicy(
        'America/Caracas', time(10, 30), time(14), 45, 5, 4, frozenset({0, 1, 2, 3})
    )


@pytest.mark.parametrize(
    'variables',
    [
        {'CALENDAR_TIME_ZONE': 'Mars/Olympus'},
        {'CALENDAR_TIME_ZONE': ''},
        {'CALENDAR_DAY_START': 'nine'},
        {'CALENDAR_DAY_START': '18:00', 'CALENDAR_DAY_END': '09:00'},
        {'CALENDAR_SLOT_MINUTES': '0'},
        {'CALENDAR_WEEKDAYS': ''},
        {'CALENDAR_WEEKDAYS': 'mon,sat'},
        {'CALENDAR_WEEKDAYS': 'monday'},
    ],
)
def test_a_policy_that_cannot_work_stops_startup(monkeypatch, variables):
    with pytest.raises(ImproperlyConfigured, match='CALENDAR_'):
        _settings(monkeypatch, **variables)


# The evaluations


def test_the_fixed_calendar_is_free_on_weekday_mornings_and_afternoons_in_the_querys_zone():
    query = slots.query(SlotPolicy('Europe/Madrid', time(9), time(18), 30, 7, 3), NOW)
    calendar = FixedCalendar()
    periods = calendar.free_periods(query)

    assert calendar.queries == [query]
    assert {(period.start.hour, period.end.hour) for period in periods} == {(10, 12), (15, 17)}
    assert {period.start.weekday() for period in periods} == {0, 1, 2, 3, 4}
    assert all(query.start <= period.start and period.end <= query.end for period in periods)


def test_every_evaluation_gets_a_fresh_fixed_calendar_and_the_example_booking_page():
    first, second = calendar_adapters(), calendar_adapters()
    assert first['calendar'] is not second['calendar']
    assert first['booking_url'] == FIXED_BOOKING_URL == 'https://booking.example.com/nestor'


def test_the_fixed_calendar_imports_nothing_that_could_reach_a_network():
    tree = ast.parse(inspect.getsource(eval_calendar))
    imported = {node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)} | {
        alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names
    }
    assert imported == {'datetime', 'zoneinfo', 'assistant.core.ports'}


def test_both_tiers_compose_with_the_fixed_calendar():
    live = inspect.getsource(run_evals)
    assert (
        live.count('compose(') == live.count('**calendar_adapters(), **lead_adapters(), **answer_cache_adapters(') == 2
    )
    from evals import scripted

    assert '**calendar_adapters()' in inspect.getsource(scripted.run_scripted)


# calendar_grant


def test_the_grant_command_prints_a_consent_url_for_one_free_busy_scope_with_offline_access(settings, capsys):
    settings.GOOGLE_OAUTH_CLIENT_ID = 'client-id'
    call_command('calendar_grant', auth_url='https://auth.example.com/o', redirect_uri='http://localhost:8765')
    url = capsys.readouterr().out.strip()
    assert url.startswith('https://auth.example.com/o?client_id=client-id&')
    assert 'scope=https%3A%2F%2Fwww.googleapis.com%2Fauth%2Fcalendar.freebusy&' in url
    assert 'access_type=offline' in url and 'prompt=consent' in url and 'response_type=code' in url


def _token_endpoint(monkeypatch, body, status=200):
    requests = []

    def post(url, *, data, timeout, follow_redirects):
        requests.append(data)
        return httpx2.Response(status, json=body, request=httpx2.Request('POST', url))

    monkeypatch.setattr(calendar_grant.httpx2, 'post', post)
    monkeypatch.setattr(check_calendar.httpx2, 'post', post)
    return requests


@pytest.fixture
def oauth(settings):
    settings.GOOGLE_OAUTH_CLIENT_ID = 'client-id'
    settings.GOOGLE_OAUTH_CLIENT_SECRET = 'client-secret'
    settings.GOOGLE_OAUTH_TOKEN_URL = 'https://oauth.example.com/token'
    return settings


def test_the_grant_command_prints_the_refresh_token_of_a_free_busy_grant(oauth, monkeypatch, capsys):
    requests = _token_endpoint(
        monkeypatch, {'access_token': 'a', 'refresh_token': 'refresh-xyz', 'scope': FREEBUSY, 'expires_in': 3599}
    )
    call_command('calendar_grant', code='the-code', redirect_uri='http://localhost:8765')
    out = capsys.readouterr().out
    assert 'GOOGLE_CALENDAR_REFRESH_TOKEN=refresh-xyz' in out
    assert requests == [
        {
            'grant_type': 'authorization_code',
            'code': 'the-code',
            'redirect_uri': 'http://localhost:8765',
            'client_id': 'client-id',
            'client_secret': 'client-secret',
        }
    ]


def test_the_grant_command_withholds_the_token_of_a_broader_grant(oauth, monkeypatch, capsys):
    _token_endpoint(
        monkeypatch,
        {
            'access_token': 'a',
            'refresh_token': 'refresh-xyz',
            'scope': f'{FREEBUSY} https://www.googleapis.com/auth/calendar',
        },
    )
    with pytest.raises(CommandError, match='more than free/busy'):
        call_command('calendar_grant', code='c', redirect_uri='http://localhost:8765')
    assert 'refresh-xyz' not in capsys.readouterr().out


def test_the_grant_command_says_when_no_refresh_token_came_back(oauth, monkeypatch, capsys):
    _token_endpoint(monkeypatch, {'access_token': 'a', 'scope': FREEBUSY, 'expires_in': 3599})
    with pytest.raises(CommandError, match='No refresh token'):
        call_command('calendar_grant', code='c', redirect_uri='http://localhost:8765')
    assert 'GOOGLE_CALENDAR_REFRESH_TOKEN' not in capsys.readouterr().out


def test_the_grant_command_takes_a_percent_encoded_code_and_an_auth_url_with_a_query(oauth, monkeypatch, capsys):
    requests = _token_endpoint(monkeypatch, {'access_token': 'a', 'refresh_token': 'r', 'scope': FREEBUSY})
    call_command('calendar_grant', code='4%2F0Abc', redirect_uri='http://localhost:8765')
    assert requests[0]['code'] == '4/0Abc'
    call_command('calendar_grant', auth_url='https://auth.example.com/o?hd=x', redirect_uri='http://localhost:8765')
    assert capsys.readouterr().out.strip().splitlines()[-1].startswith('https://auth.example.com/o?hd=x&client_id=')


def test_the_grant_command_says_when_google_refused_the_code(oauth, monkeypatch):
    _token_endpoint(monkeypatch, {'error': 'invalid_grant'}, status=400)
    with pytest.raises(CommandError, match='HTTP 400'):
        call_command('calendar_grant', code='c', redirect_uri='http://localhost:8765')


# check_calendar


def test_the_check_command_names_the_missing_settings(settings):
    with pytest.raises(CommandError, match='GOOGLE_CALENDAR_MCP_URL'):
        call_command('check_calendar')


@pytest.fixture
def configured(oauth):
    oauth.GOOGLE_CALENDAR_MCP_URL = 'https://mcp.example.com/mcp'
    oauth.GOOGLE_CALENDAR_REFRESH_TOKEN = 'refresh'
    oauth.GOOGLE_CALENDAR_ID = 'bookings@group.example.com'
    return oauth


def test_the_check_command_fails_on_a_broad_grant_before_reading_or_writing(configured, monkeypatch):
    _token_endpoint(monkeypatch, {'access_token': 'a', 'scope': 'https://www.googleapis.com/auth/calendar'})
    calls = []
    monkeypatch.setattr(check_calendar, '_call', lambda *args: calls.append(args))
    with pytest.raises(CommandError, match='broad_grant'):
        call_command('check_calendar', try_write=True)
    assert calls == []


def _fake_server(monkeypatch, answers):
    calls = []

    async def call(url, token, name, arguments):
        calls.append((name, arguments))
        answer = answers[name]
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(check_calendar, '_call', call)
    return calls


class _Result:
    def __init__(self, structured=None, is_error=False):
        self.structured_content = structured
        self.is_error = is_error
        self.content = []


def test_the_check_command_reads_the_week_and_passes_when_the_write_is_refused(configured, monkeypatch, capsys):
    _token_endpoint(monkeypatch, {'access_token': 'a', 'scope': FREEBUSY, 'expires_in': 3599})
    calls = _fake_server(
        monkeypatch,
        {
            'suggest_time': _Result({'timeSlots': [], 'omittedAttendees': []}),
            'create_event': _Result(is_error=True),
        },
    )
    call_command('check_calendar', try_write=True)
    out = capsys.readouterr().out
    assert 'free/busy only' in out and 'Free periods' in out and 'Write refused' in out
    assert [name for name, _ in calls] == ['suggest_time', 'create_event']
    assert calls[1][1]['calendarId'] == 'bookings@group.example.com'


def test_the_check_command_fails_loudly_if_a_write_succeeds(configured, monkeypatch):
    _token_endpoint(monkeypatch, {'access_token': 'a', 'scope': FREEBUSY})
    _fake_server(
        monkeypatch,
        {'suggest_time': _Result({'timeSlots': []}), 'create_event': _Result({'id': 'event'})},
    )
    with pytest.raises(CommandError, match='THE WRITE SUCCEEDED'):
        call_command('check_calendar', try_write=True)


def test_an_mcp_error_on_the_write_is_a_refusal_and_a_network_failure_is_inconclusive(configured, monkeypatch, capsys):
    _token_endpoint(monkeypatch, {'access_token': 'a', 'scope': FREEBUSY})
    _fake_server(
        monkeypatch,
        {'suggest_time': _Result({'timeSlots': []}), 'create_event': MCPError(-32603, 'insufficient scope')},
    )
    call_command('check_calendar', try_write=True)
    assert 'Write refused, as it should be (MCP error -32603: insufficient scope)' in capsys.readouterr().out

    _fake_server(monkeypatch, {'suggest_time': _Result({'timeSlots': []}), 'create_event': httpx2.ConnectError('down')})
    with pytest.raises(CommandError, match='Inconclusive'):
        call_command('check_calendar', try_write=True)


def test_an_http_403_on_the_write_is_a_refusal_even_inside_an_exception_group(configured, monkeypatch, capsys):
    # Google's Calendar MCP server answers a write the free/busy scope does not cover with HTTP 403, which the MCP
    # client raises from its task group
    request = httpx2.Request('POST', 'https://mcp.example.com/mcp')
    forbidden = httpx2.HTTPStatusError('403', request=request, response=httpx2.Response(403, request=request))
    _token_endpoint(monkeypatch, {'access_token': 'a', 'scope': FREEBUSY})
    _fake_server(
        monkeypatch,
        {'suggest_time': _Result({'timeSlots': []}), 'create_event': ExceptionGroup('task group', [forbidden])},
    )
    call_command('check_calendar', try_write=True)
    assert 'Write refused, as it should be (HTTP 403)' in capsys.readouterr().out

    server_error = httpx2.HTTPStatusError('500', request=request, response=httpx2.Response(500, request=request))
    _fake_server(
        monkeypatch,
        {'suggest_time': _Result({'timeSlots': []}), 'create_event': ExceptionGroup('task group', [server_error])},
    )
    with pytest.raises(CommandError, match='Inconclusive'):
        call_command('check_calendar', try_write=True)


def test_an_mcp_error_inside_nested_exception_groups_is_a_refusal(configured, monkeypatch, capsys):
    # How Google's 403 reached check_calendar in production: an MCP error inside two exception groups
    nested = ExceptionGroup('outer', [ExceptionGroup('inner', [MCPError(403, 'Forbidden')])])
    _token_endpoint(monkeypatch, {'access_token': 'a', 'scope': FREEBUSY})
    _fake_server(monkeypatch, {'suggest_time': _Result({'timeSlots': []}), 'create_event': nested})
    call_command('check_calendar', try_write=True)
    assert 'Write refused, as it should be (MCP error 403: Forbidden)' in capsys.readouterr().out


def test_the_check_command_says_when_the_calendar_was_omitted(configured, monkeypatch):
    _token_endpoint(monkeypatch, {'access_token': 'a', 'scope': FREEBUSY})
    _fake_server(monkeypatch, {'suggest_time': _Result({'timeSlots': [], 'omittedAttendees': ['x']})})
    with pytest.raises(CommandError, match='omitted'):
        call_command('check_calendar')
