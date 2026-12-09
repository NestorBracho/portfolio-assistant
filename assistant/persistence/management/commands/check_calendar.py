"""Check the booking calendar's grant on the instance (story 12.2, docs/runbook-calendar.md).

    python manage.py check_calendar [--try-write]

It exchanges the refresh token and prints the scopes the access token holds, failing when they go beyond free/busy;
then reads the coming week's free periods of the booking calendar through Google's Calendar MCP server, as Clio does,
and prints how many came back. With `--try-write`, and only once the scopes held free/busy alone, it asks the server
to create an event on that calendar and passes only when Google refuses (an MCP error, an error result, or HTTP 401
or 403), printing what it said; a write that could
not be tried is inconclusive. It caches nothing and prints no event.
"""

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import anyio
import httpx2
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from mcp import MCPError

from assistant.core import slots
from assistant.persistence.google_calendar_client import (
    SUGGEST_TIME,
    CalendarError,
    periods_from,
    refresh,
    result_data,
    streamable_http,
    suggest_time_arguments,
)

CREATE_EVENT = 'create_event'
TIMEOUT_SECONDS = 10
# Google's MCP server refuses a tool the token's scopes do not cover with the HTTP status itself, not an MCP error
REFUSED_STATUSES = (401, 403)


def _refusal(error: BaseException) -> str | None:
    """What the server said in refusing, when `error` is a refusal: an MCP error or an HTTP 401 or 403, which the MCP
    client may have wrapped in exception groups (Google's 403 arrives as an MCP error inside two of them)."""
    if isinstance(error, MCPError):
        return f'MCP error {error.code}: {error.message[:200]}'
    if isinstance(error, httpx2.HTTPStatusError) and error.response.status_code in REFUSED_STATUSES:
        return f'HTTP {error.response.status_code}'
    if isinstance(error, BaseExceptionGroup):
        for inner in error.exceptions:
            refusal = _refusal(inner)
            if refusal is not None:
                return refusal
    return None


async def _call(url: str, token: str, name: str, arguments: dict):
    with anyio.fail_after(TIMEOUT_SECONDS):
        async with streamable_http(url)(token, TIMEOUT_SECONDS) as client:
            return await client.call_tool(name, arguments)


class Command(BaseCommand):
    help = "Checks that the calendar's grant is free/busy only, reads a week of free periods, and optionally a write."

    def add_arguments(self, parser):
        parser.add_argument(
            '--try-write', action='store_true', help='Also ask the server to create an event, and pass only if refused'
        )

    def handle(self, *args, **options):
        required = (
            'GOOGLE_CALENDAR_MCP_URL',
            'GOOGLE_OAUTH_TOKEN_URL',
            'GOOGLE_OAUTH_CLIENT_ID',
            'GOOGLE_OAUTH_CLIENT_SECRET',
            'GOOGLE_CALENDAR_REFRESH_TOKEN',
            'GOOGLE_CALENDAR_ID',
        )
        missing = [name for name in required if not getattr(settings, name)]
        if missing:
            raise CommandError('Set ' + ', '.join(missing))
        try:
            grant = refresh(
                httpx2.post,
                settings.GOOGLE_OAUTH_TOKEN_URL,
                settings.GOOGLE_OAUTH_CLIENT_ID,
                settings.GOOGLE_OAUTH_CLIENT_SECRET,
                settings.GOOGLE_CALENDAR_REFRESH_TOKEN,
                TIMEOUT_SECONDS,
            )
        except CalendarError as error:
            raise CommandError(f'The grant was refused: {error.kind}. Grant only the free/busy scope') from None
        except Exception as error:
            raise CommandError(f'The refresh token could not be exchanged: {type(error).__name__}') from None
        self.stdout.write('Scopes: ' + ' '.join(sorted(grant.scopes)) + ' (free/busy only)')

        policy = settings.CALENDAR_SLOT_POLICY
        now = datetime.now(UTC)
        query = slots.query(policy, now)
        arguments = suggest_time_arguments(settings.GOOGLE_CALENDAR_ID, query)
        try:
            result = anyio.run(_call, settings.GOOGLE_CALENDAR_MCP_URL, grant.access_token, SUGGEST_TIME, arguments)
            periods = periods_from(result_data(result), query)
        except CalendarError as error:
            raise CommandError(f'The calendar could not be read: {error.kind}') from None
        except Exception as error:
            raise CommandError(f'The calendar could not be read: {type(error).__name__}') from None
        self.stdout.write(f'Free periods from {query.start:%Y-%m-%d} for {policy.horizon_days} days: {len(periods)}')
        offered = slots.compute_slots(periods, policy, now)
        self.stdout.write(f'Slots Clio would offer: {len(offered)}')

        if options['try_write']:
            self._try_write(grant.access_token, policy.zone)

    def _try_write(self, token: str, zone: str):
        # A year ahead, one minute long, so an event that a wrong grant let through is easy to find and harmless
        start = (datetime.now(ZoneInfo(zone)) + timedelta(days=365)).replace(hour=3, minute=0, second=0, microsecond=0)
        arguments = {
            'summary': 'Clio write check',
            'startTime': start.replace(tzinfo=None).isoformat(timespec='seconds'),
            'endTime': (start + timedelta(minutes=1)).replace(tzinfo=None).isoformat(timespec='seconds'),
            'timeZone': zone,
            'calendarId': settings.GOOGLE_CALENDAR_ID,
        }
        try:
            result = anyio.run(_call, settings.GOOGLE_CALENDAR_MCP_URL, token, CREATE_EVENT, arguments)
        except Exception as error:
            refusal = _refusal(error)
            if refusal is not None:
                self.stdout.write(f'Write refused, as it should be ({refusal})')
                return
            # A network failure or a timeout proves nothing about the grant
            raise CommandError(
                f'Inconclusive: the write could not be tried ({type(error).__name__}). Run it again'
            ) from None
        if result.is_error:
            text = ' '.join(getattr(block, 'text', '') for block in result.content)[:200]
            self.stdout.write(f'Write refused, as it should be (the server said: {text or "an error"})')
            return
        raise CommandError(
            'THE WRITE SUCCEEDED: revoke the grant now, delete the event "Clio write check" from the booking calendar, '
            'and grant only the free/busy scope'
        )
