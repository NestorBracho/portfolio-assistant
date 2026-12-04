"""Google's Calendar MCP server and its OAuth grant, for the `google_calendar` adapter and the calendar commands.

Here, beside `voyage_embeddings`, so the adapter and the management commands both use it without a layer importing
upward. It knows Google's side: the refresh and authorization-code exchanges at the token endpoint, the scopes a
free/busy-only grant may hold, a Streamable HTTP client of the official `mcp` SDK, and `suggest_time`, the one tool of
the server a free/busy grant can call, whose answer it reads as free periods, start and end only (AD-32).
"""

import json
from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from dataclasses import dataclass, field
from datetime import date, datetime
from zoneinfo import ZoneInfo

import httpx2
from mcp import Client
from mcp.client.streamable_http import streamable_http_client

from assistant.core.ports import FreePeriod, FreeTimeQuery

SUGGEST_TIME = 'suggest_time'
# The only scopes a token may hold: availability, never an event (Google's OAuth scopes for the Calendar API)
FREEBUSY_SCOPES = frozenset(
    {
        'https://www.googleapis.com/auth/calendar.freebusy',
        'https://www.googleapis.com/auth/calendar.events.freebusy',
    }
)


class CalendarError(Exception):
    """A failure of the calendar that is recognised; `kind` is what a log line says."""

    kind = 'calendar_error'


class NotConfigured(CalendarError):
    kind = 'not_configured'


class BroadGrant(CalendarError):
    kind = 'broad_grant'


class OmittedCalendar(CalendarError):
    kind = 'omitted'


class ToolFailed(CalendarError):
    kind = 'tool_error'


class BadResponse(CalendarError):
    kind = 'bad_response'


OpenClient = Callable[[str, float], AbstractAsyncContextManager[Client]]


def suggest_time_arguments(calendar_id: str, query: FreeTimeQuery) -> dict:
    """The `suggest_time` call for a query: local times without an offset, as the tool asks, and the zone apart."""
    zone = ZoneInfo(query.zone)

    def local(moment: datetime) -> str:
        return moment.astimezone(zone).replace(tzinfo=None).isoformat(timespec='seconds')

    return {
        'attendeeEmails': [calendar_id],
        'startTime': local(query.start),
        'endTime': local(query.end),
        'timeZone': query.zone,
        'durationMinutes': query.min_minutes,
        'preferences': {
            'startHour': query.day_start.strftime('%H:%M'),
            'endHour': query.day_end.strftime('%H:%M'),
            'excludeWeekends': True,
            'pageSize': query.limit,
        },
    }


def _moment(value: object, zone: ZoneInfo) -> datetime | None:
    """A `DateOrDateTime` as an aware datetime: its `dateTime`, in its own `timeZone` (else the query's) when it has
    no offset, or the start of its `date`. None when it is neither."""
    if not isinstance(value, dict):
        return None
    try:
        own_zone = ZoneInfo(value['timeZone']) if isinstance(value.get('timeZone'), str) else zone
        if isinstance(value.get('dateTime'), str):
            moment = datetime.fromisoformat(value['dateTime'])
            return moment if moment.tzinfo is not None else moment.replace(tzinfo=own_zone)
        if isinstance(value.get('date'), str):
            return datetime.combine(date.fromisoformat(value['date']), datetime.min.time(), own_zone)
    except (ValueError, KeyError):
        return None
    return None


def periods_from(data: object, query: FreeTimeQuery) -> tuple[FreePeriod, ...]:
    """The free periods of a `suggest_time` answer: start and end, nothing else. A calendar the server omitted makes
    the whole answer unusable, since its slots would ignore that calendar's events."""
    if not isinstance(data, dict):
        raise BadResponse
    if data.get('omittedAttendees'):
        raise OmittedCalendar
    slots = data.get('timeSlots', [])
    if not isinstance(slots, list):
        raise BadResponse
    zone = ZoneInfo(query.zone)
    periods = []
    for slot in slots:
        if not isinstance(slot, dict):
            continue
        start, end = _moment(slot.get('start'), zone), _moment(slot.get('end'), zone)
        if start is not None and end is not None and start < end:
            periods.append(FreePeriod(start=start, end=end))
    return tuple(periods)


def result_data(result) -> object:
    """A `CallToolResult`'s data: its structured content, else the JSON of its first text block."""
    if result.is_error:
        raise ToolFailed
    if result.structured_content is not None:
        return result.structured_content
    for block in result.content:
        text = getattr(block, 'text', None)
        if isinstance(text, str):
            try:
                return json.loads(text)
            except ValueError:
                raise BadResponse from None
    raise BadResponse


def streamable_http(url: str) -> OpenClient:
    """Opens a client to the server at `url`, sending `token` and bounding every request by `timeout` seconds."""

    @asynccontextmanager
    async def open_client(token: str, timeout: float) -> AsyncIterator[Client]:
        async with httpx2.AsyncClient(
            headers={'Authorization': f'Bearer {token}'},
            timeout=httpx2.Timeout(timeout),
            follow_redirects=False,
        ) as http_client:
            # Stateless: nothing to terminate when the call ends, so no DELETE spends the budget
            transport = streamable_http_client(url, http_client=http_client, terminate_on_close=False)
            async with Client(transport, read_timeout_seconds=timeout) as client:
                yield client

    return open_client


@dataclass(frozen=True)
class Grant:
    """An access token as the token endpoint returned it: the token, its lifetime in seconds and its scopes."""

    access_token: str = field(repr=False)
    expires_in: int | None
    scopes: frozenset[str]
    refresh_token: str | None = field(default=None, repr=False)


def exchange(post: Callable[..., httpx2.Response], token_url: str, data: dict, timeout: float) -> Grant:
    """One exchange at the token endpoint. An HTTP error raises httpx2's; an answer without a token, `BadResponse`."""
    response = post(token_url, data=data, timeout=timeout, follow_redirects=False)
    response.raise_for_status()
    body = response.json()
    if not isinstance(body, dict) or not isinstance(body.get('access_token'), str) or not body['access_token']:
        raise BadResponse
    scope = body.get('scope')
    expires_in = body.get('expires_in')
    refresh_token = body.get('refresh_token')
    return Grant(
        access_token=body['access_token'],
        expires_in=expires_in if isinstance(expires_in, int) else None,
        scopes=frozenset(scope.split()) if isinstance(scope, str) else frozenset(),
        refresh_token=refresh_token if isinstance(refresh_token, str) and refresh_token else None,
    )


def refresh(
    post: Callable[..., httpx2.Response],
    token_url: str,
    client_id: str,
    client_secret: str,
    refresh_token: str,
    timeout: float,
) -> Grant:
    """A fresh access token from the refresh token, refused with `BroadGrant` unless it holds free/busy scopes only."""
    grant = exchange(
        post,
        token_url,
        {
            'grant_type': 'refresh_token',
            'refresh_token': refresh_token,
            'client_id': client_id,
            'client_secret': client_secret,
        },
        timeout,
    )
    if not grant.scopes or not grant.scopes <= FREEBUSY_SCOPES:
        raise BroadGrant
    return grant
