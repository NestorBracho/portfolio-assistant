"""Story 12.2: the `google_calendar` adapter reads free periods through an MCP client of the official SDK, with an
access token from a free/busy-only refresh token cached in Redis, inside a 5 s budget, and returns no periods on any
failure, logged by kind only (FR43, AD-12, AD-32, NFR17).

Google's server is replaced by an in-memory MCP server of the same SDK; the token endpoint by a recorded `post`."""

import logging
import socket
import threading
import time as clock
from contextlib import asynccontextmanager
from datetime import UTC, datetime, time
from types import SimpleNamespace

import anyio
import httpx2
import pytest
import uvicorn
from mcp import Client
from mcp.server.mcpserver import MCPServer
from mcp.types import TextContent

from assistant.adapters import google_calendar
from assistant.adapters.google_calendar import TOKEN_CACHE_KEY, GoogleCalendar
from assistant.core.ports import FreePeriod, FreeTimeQuery
from assistant.persistence import google_calendar_client as client_module
from assistant.persistence.google_calendar_client import (
    BadResponse,
    OmittedCalendar,
    ToolFailed,
    periods_from,
    result_data,
    suggest_time_arguments,
)

FREEBUSY = 'https://www.googleapis.com/auth/calendar.freebusy'
EVENTS = 'https://www.googleapis.com/auth/calendar.events'
CALENDAR_ID = 'bookings@group.example.com'
QUERY = FreeTimeQuery(
    start=datetime(2026, 12, 3, 23, 0, tzinfo=UTC),
    end=datetime(2026, 12, 10, 23, 0, tzinfo=UTC),
    zone='Europe/Madrid',
    day_start=time(9),
    day_end=time(18),
    min_minutes=30,
    limit=50,
)
SLOT = {
    'start': {'dateTime': '2026-12-04T09:00:00+01:00', 'timeZone': 'Europe/Madrid'},
    'end': {'dateTime': '2026-12-04T11:00:00+01:00', 'timeZone': 'Europe/Madrid'},
    # Fields the adapter must never pass on, were the server to send them
    'summary': 'Private meeting',
    'attendees': [{'email': 'someone@example.com'}],
}


class Recorder:
    """A token endpoint: answers `body` (or raises `error`) and keeps every request."""

    def __init__(self, body=None, status=200, error=None):
        self.body = {'access_token': 'access-1', 'expires_in': 3599, 'scope': FREEBUSY} if body is None else body
        self.status = status
        self.error = error
        self.requests = []

    def __call__(self, url, *, data, timeout, follow_redirects):
        self.requests.append({'url': url, 'data': data, 'timeout': timeout, 'follow_redirects': follow_redirects})
        if self.error is not None:
            raise self.error
        return httpx2.Response(self.status, json=self.body, request=httpx2.Request('POST', url))


def _server(answer=None, delay=0.0, error=None):
    """An MCP server with a `suggest_time` tool that records its calls and the token it was opened with."""
    server = MCPServer('calendar')
    server.calls = []

    @server.tool(name='suggest_time')
    async def suggest_time(
        attendeeEmails: list[str],
        startTime: str,
        endTime: str,
        timeZone: str | None = None,
        durationMinutes: int = 30,
        preferences: dict | None = None,
    ) -> dict:
        server.calls.append(
            {
                'attendeeEmails': attendeeEmails,
                'startTime': startTime,
                'endTime': endTime,
                'timeZone': timeZone,
                'durationMinutes': durationMinutes,
                'preferences': preferences,
            }
        )
        if delay:
            await anyio.sleep(delay)
        if error is not None:
            raise error
        return {'timeSlots': [SLOT], 'omittedAttendees': []} if answer is None else answer

    return server


def _opener(server):
    tokens = []

    @asynccontextmanager
    async def open_client(token, timeout):
        tokens.append((token, timeout))
        async with Client(server) as client:
            yield client

    open_client.tokens = tokens
    return open_client


def _calendar(cache, server=None, post=None, budget_seconds=5.0, **settings):
    values = {
        'mcp_url': 'https://mcp.example.com/mcp',
        'token_url': 'https://oauth.example.com/token',
        'client_id': 'client-id',
        'client_secret': 'client-secret',
        'refresh_token': 'refresh-1',
        'calendar_id': CALENDAR_ID,
        **settings,
    }
    opener = _opener(server or _server())
    calendar = GoogleCalendar(
        **values, cache=cache, budget_seconds=budget_seconds, open_client=opener, post=post or Recorder()
    )
    return calendar, opener


def _kinds(caplog):
    return [
        (record.event, record.error_kind)
        for record in caplog.records
        if record.name == 'assistant.adapters.google_calendar'
    ]


# The call


def test_suggest_time_is_asked_in_local_time_with_the_zone_and_the_policy():
    assert suggest_time_arguments(CALENDAR_ID, QUERY) == {
        'attendeeEmails': [CALENDAR_ID],
        'startTime': '2026-12-04T00:00:00',
        'endTime': '2026-12-11T00:00:00',
        'timeZone': 'Europe/Madrid',
        'durationMinutes': 30,
        'preferences': {'startHour': '09:00', 'endHour': '18:00', 'excludeWeekends': True, 'pageSize': 50},
    }


def test_free_periods_come_back_as_start_and_end_only(cache):
    server = _server()
    calendar, opener = _calendar(cache, server)

    periods = calendar.free_periods(QUERY)

    assert periods == (
        FreePeriod(
            start=datetime.fromisoformat('2026-12-04T09:00:00+01:00'),
            end=datetime.fromisoformat('2026-12-04T11:00:00+01:00'),
        ),
    )
    assert server.calls == [suggest_time_arguments(CALENDAR_ID, QUERY)]
    [(token, timeout)] = opener.tokens
    assert token == 'access-1'
    assert 0 < timeout <= 5


@pytest.mark.parametrize(
    ('value', 'expected'),
    [
        ({'dateTime': '2026-12-04T09:00:00', 'timeZone': 'Europe/Madrid'}, '2026-12-04T09:00:00+01:00'),
        ({'dateTime': '2026-12-04T09:00:00'}, '2026-12-04T09:00:00+01:00'),
        ({'date': '2026-12-04'}, '2026-12-04T00:00:00+01:00'),
        ({'dateTime': '2026-12-04T08:00:00Z'}, '2026-12-04T08:00:00+00:00'),
    ],
)
def test_a_time_without_an_offset_is_read_in_its_zone(value, expected):
    [period] = periods_from({'timeSlots': [{'start': value, 'end': {'dateTime': '2026-12-04T20:00:00+01:00'}}]}, QUERY)
    assert period.start == datetime.fromisoformat(expected)


def test_unreadable_slots_are_skipped_and_an_unreadable_answer_is_refused():
    answer = {
        'timeSlots': [{'start': {'dateTime': 'soon'}, 'end': {}}, 'x', {'start': SLOT['end'], 'end': SLOT['start']}]
    }
    assert periods_from(answer, QUERY) == ()
    assert periods_from({}, QUERY) == ()
    with pytest.raises(BadResponse):
        periods_from(['not', 'an', 'object'], QUERY)
    with pytest.raises(BadResponse):
        periods_from({'timeSlots': 'many'}, QUERY)


def test_a_calendar_the_server_omitted_is_unusable():
    with pytest.raises(OmittedCalendar):
        periods_from({'timeSlots': [SLOT], 'omittedAttendees': [CALENDAR_ID]}, QUERY)


# The token


def test_the_refresh_token_is_exchanged_once_and_the_access_token_cached(cache):
    post = Recorder()
    calendar, opener = _calendar(cache, post=post)

    calendar.free_periods(QUERY)
    calendar.free_periods(QUERY)

    [request] = post.requests
    assert request['url'] == 'https://oauth.example.com/token'
    assert request['data'] == {
        'grant_type': 'refresh_token',
        'refresh_token': 'refresh-1',
        'client_id': 'client-id',
        'client_secret': 'client-secret',
    }
    assert request['follow_redirects'] is False
    assert 0 < request['timeout'] <= 5
    assert cache.get(TOKEN_CACHE_KEY) == 'access-1'
    assert [token for token, _ in opener.tokens] == ['access-1', 'access-1']


def test_the_token_is_cached_until_shortly_before_it_expires(cache, monkeypatch):
    seen = {}
    monkeypatch.setattr(cache, 'set', lambda key, value, timeout: seen.update({key: (value, timeout)}))
    _calendar(cache)[0].free_periods(QUERY)
    assert seen == {TOKEN_CACHE_KEY: ('access-1', 3599 - google_calendar.TOKEN_MARGIN_SECONDS)}


@pytest.mark.parametrize(
    'scope', [f'{FREEBUSY} {EVENTS}', EVENTS, 'https://www.googleapis.com/auth/calendar.readonly', '', None]
)
def test_a_token_with_any_scope_beyond_free_busy_reads_nothing_and_is_never_cached(cache, caplog, scope):
    body = {'access_token': 'broad', 'expires_in': 3599}
    if scope is not None:
        body['scope'] = scope
    server = _server()
    calendar, _ = _calendar(cache, server, post=Recorder(body))

    with caplog.at_level(logging.WARNING, logger='assistant.adapters.google_calendar'):
        assert calendar.free_periods(QUERY) == ()

    assert server.calls == []
    assert cache.get(TOKEN_CACHE_KEY) is None
    assert _kinds(caplog) == [('calendar_unavailable', 'broad_grant')]


def test_both_free_busy_scopes_are_accepted(cache):
    body = {'access_token': 'ok', 'expires_in': 3599, 'scope': ' '.join(sorted(client_module.FREEBUSY_SCOPES))}
    assert _calendar(cache, post=Recorder(body))[0].free_periods(QUERY) != ()


def test_a_refused_refresh_token_reads_nothing_and_logs_the_kind_only(cache, caplog):
    post = Recorder({'error': 'invalid_grant', 'error_description': 'Token has been revoked.'}, status=400)
    with caplog.at_level(logging.WARNING, logger='assistant.adapters.google_calendar'):
        assert _calendar(cache, post=post)[0].free_periods(QUERY) == ()
    assert _kinds(caplog) == [('calendar_unavailable', 'HTTPStatusError')]
    assert 'revoked' not in caplog.text


def test_a_call_that_raises_forgets_the_cached_token(cache):
    @asynccontextmanager
    async def rejected(token, timeout):
        raise PermissionError('401')
        yield

    cache.set(TOKEN_CACHE_KEY, 'stale')
    calendar = GoogleCalendar(
        mcp_url='u',
        token_url='t',
        client_id='c',
        client_secret='s',
        refresh_token='r',
        calendar_id=CALENDAR_ID,
        cache=cache,
        open_client=rejected,
        post=Recorder(),
    )
    assert calendar.free_periods(QUERY) == ()
    assert cache.get(TOKEN_CACHE_KEY) is None


def test_a_cache_that_fails_costs_an_exchange_never_the_call(cache, monkeypatch, caplog):
    def down(*args, **kwargs):
        raise ConnectionError('redis down')

    for name in ('get', 'set', 'delete'):
        monkeypatch.setattr(cache, name, down)
    with caplog.at_level(logging.WARNING, logger='assistant.adapters.google_calendar'):
        assert _calendar(cache)[0].free_periods(QUERY) != ()
    assert {kind for _, kind in _kinds(caplog)} == {'ConnectionError'}


# Failures


@pytest.mark.parametrize(
    'missing', ['mcp_url', 'token_url', 'client_id', 'client_secret', 'refresh_token', 'calendar_id']
)
def test_a_missing_setting_reads_nothing_and_calls_nobody(cache, caplog, missing):
    post = Recorder()
    server = _server()
    calendar, _ = _calendar(cache, server, post=post, **{missing: ' '})
    with caplog.at_level(logging.WARNING, logger='assistant.adapters.google_calendar'):
        assert calendar.free_periods(QUERY) == ()
    assert (post.requests, server.calls) == ([], [])
    assert _kinds(caplog) == [('calendar_unavailable', 'not_configured')]


def test_a_slow_calendar_is_cut_at_the_budget(cache, caplog):
    calendar, _ = _calendar(cache, _server(delay=5), budget_seconds=0.3)
    started = datetime.now(UTC)
    with caplog.at_level(logging.WARNING, logger='assistant.adapters.google_calendar'):
        assert calendar.free_periods(QUERY) == ()
    assert (datetime.now(UTC) - started).total_seconds() < 2
    assert _kinds(caplog) == [('calendar_unavailable', 'TimeoutError')]


def test_a_spent_budget_after_the_exchange_reads_nothing(cache, caplog):
    now = [0.0]
    post = Recorder()

    def slow_post(*args, **kwargs):
        now[0] = 10.0  # the exchange took the whole budget
        return post(*args, **kwargs)

    server = _server()
    calendar, _ = _calendar(cache, server, post=slow_post)
    calendar._monotonic = lambda: now[0]
    with caplog.at_level(logging.WARNING, logger='assistant.adapters.google_calendar'):
        assert calendar.free_periods(QUERY) == ()
    assert len(post.requests) == 1
    assert server.calls == []
    assert _kinds(caplog) == [('calendar_unavailable', 'TimeoutError')]


def test_a_slow_token_endpoint_is_cut_at_the_budget(cache, caplog):
    def hanging_post(*args, **kwargs):
        clock.sleep(2)
        return Recorder()(*args, **kwargs)

    server = _server()
    calendar, _ = _calendar(cache, server, post=hanging_post, budget_seconds=0.3)
    started = clock.monotonic()
    with caplog.at_level(logging.WARNING, logger='assistant.adapters.google_calendar'):
        assert calendar.free_periods(QUERY) == ()
    assert clock.monotonic() - started < 1.5
    assert server.calls == []
    assert _kinds(caplog) == [('calendar_unavailable', 'TimeoutError')]


def test_a_timeout_keeps_the_cached_token_and_a_tool_error_drops_it(cache):
    cache.set(TOKEN_CACHE_KEY, 'good')
    _calendar(cache, _server(delay=5), budget_seconds=0.3)[0].free_periods(QUERY)
    assert cache.get(TOKEN_CACHE_KEY) == 'good'

    _calendar(cache, _server(error=ValueError('unauthorised')))[0].free_periods(QUERY)
    assert cache.get(TOKEN_CACHE_KEY) is None


@pytest.mark.parametrize(
    ('server', 'kind'),
    [
        (_server(error=ValueError('Private meeting with someone@example.com')), 'tool_error'),
        (_server(answer={'timeSlots': [SLOT], 'omittedAttendees': [CALENDAR_ID]}), 'omitted'),
    ],
)
def test_a_tool_error_or_an_omitted_calendar_reads_nothing_and_logs_the_kind_only(cache, caplog, server, kind):
    with caplog.at_level(logging.WARNING, logger='assistant.adapters.google_calendar'):
        assert _calendar(cache, server)[0].free_periods(QUERY) == ()
    assert _kinds(caplog) == [('calendar_unavailable', kind)]
    ours = [record for record in caplog.records if record.name == 'assistant.adapters.google_calendar']
    assert not any('someone@example.com' in str(record.__dict__) for record in ours)


def test_an_answer_in_a_text_block_is_read_as_json_and_anything_else_is_refused():
    def result(*blocks, is_error=False):
        return SimpleNamespace(structured_content=None, content=list(blocks), is_error=is_error)

    assert result_data(result(TextContent(type='text', text='{"timeSlots": []}'))) == {'timeSlots': []}
    with pytest.raises(BadResponse):
        result_data(result(TextContent(type='text', text='not json')))
    with pytest.raises(BadResponse):
        result_data(result())
    with pytest.raises(ToolFailed):
        result_data(result(TextContent(type='text', text='{}'), is_error=True))


@pytest.fixture
def http_server():
    """An MCP server of the same SDK over real Streamable HTTP on a free local port, recording each request's
    Authorization header."""
    server = _server()
    app = server.streamable_http_app(stateless_http=True, json_response=True)
    headers = []

    async def recording(scope, receive, send):
        if scope['type'] == 'http':
            headers.append(dict(scope['headers']).get(b'authorization'))
        await app(scope, receive, send)

    sock = socket.socket()
    sock.bind(('127.0.0.1', 0))
    runner = uvicorn.Server(uvicorn.Config(recording, log_level='warning', lifespan='on'))
    thread = threading.Thread(target=runner.run, kwargs={'sockets': [sock]}, daemon=True)
    thread.start()
    deadline = clock.monotonic() + 10
    while not runner.started and clock.monotonic() < deadline:
        clock.sleep(0.05)
    yield SimpleNamespace(url=f'http://127.0.0.1:{sock.getsockname()[1]}/mcp', server=server, headers=headers)
    runner.should_exit = True
    thread.join(10)


def test_the_production_client_reaches_a_streamable_http_server_with_the_bearer_token(cache, http_server):
    calendar = GoogleCalendar(
        mcp_url=http_server.url,
        token_url='https://oauth.example.com/token',
        client_id='c',
        client_secret='s',
        refresh_token='r',
        calendar_id=CALENDAR_ID,
        cache=cache,
        post=Recorder(),
    )

    periods = calendar.free_periods(QUERY)

    assert [period.start.isoformat() for period in periods] == ['2026-12-04T09:00:00+01:00']
    assert http_server.server.calls == [suggest_time_arguments(CALENDAR_ID, QUERY)]
    assert http_server.headers and set(http_server.headers) == {b'Bearer access-1'}


def test_the_adapter_calls_no_tool_but_suggest_time():
    source = (google_calendar.__file__, client_module.__file__)
    text = ''.join(open(path, encoding='utf-8').read() for path in source)
    assert "SUGGEST_TIME = 'suggest_time'" in text
    assert 'call_tool(SUGGEST_TIME' in text
    assert text.count('call_tool(') == 1
