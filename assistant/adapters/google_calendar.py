"""The `Calendar` port over Google's Calendar MCP server (FR43, AD-32, NFR17).

An MCP client from the official `mcp` SDK calls the server's `suggest_time` tool for the one calendar Nestor dedicates
to bookings. It is the server's only tool a free/busy grant can call, and it answers with free periods: this adapter
keeps their start and end and drops everything else. It never calls another tool.

The grant is a refresh token from Nestor's account, exchanged at Google's token endpoint for an access token that is
cached in Redis until shortly before it expires. The exchange answers with the scopes the token holds; a token that
holds any scope beyond free/busy is refused and never cached, so a grant made too broad by mistake reads nothing.

The whole call, the exchange included, has a 5 s budget (AD-12). Any failure, a missing setting among them, returns
no periods and is logged by its kind only, never by its message, which could quote a response.
"""

import logging
import time
from collections.abc import Callable
from functools import partial

import anyio
import anyio.to_thread
import httpx2

from assistant.core.ports import FreePeriod, FreeTimeQuery
from assistant.persistence.google_calendar_client import (
    SUGGEST_TIME,
    CalendarError,
    NotConfigured,
    OpenClient,
    periods_from,
    refresh,
    result_data,
    streamable_http,
    suggest_time_arguments,
)

logger = logging.getLogger(__name__)

BUDGET_SECONDS = 5.0
TOKEN_CACHE_KEY = 'google_calendar:access_token'
# The token is dropped from the cache this long before Google says it expires
TOKEN_MARGIN_SECONDS = 60


def _cache_failed(error: Exception) -> None:
    logger.warning('token cache unavailable', extra={'event': 'calendar_cache', 'error_kind': type(error).__name__})


class GoogleCalendar:
    """The booking calendar, read through Google's Calendar MCP server with a free/busy-only grant."""

    def __init__(
        self,
        *,
        mcp_url: str,
        token_url: str,
        client_id: str,
        client_secret: str,
        refresh_token: str,
        calendar_id: str,
        cache,
        budget_seconds: float = BUDGET_SECONDS,
        open_client: OpenClient | None = None,
        post: Callable[..., httpx2.Response] | None = None,
        monotonic: Callable[[], float] = time.monotonic,
    ):
        self._settings = (mcp_url, token_url, client_id, client_secret, refresh_token, calendar_id)
        self._token_url = token_url
        self._client_id = client_id
        self._client_secret = client_secret
        self._refresh_token = refresh_token
        self._calendar_id = calendar_id
        self._cache = cache
        self._budget = budget_seconds
        self._open_client = streamable_http(mcp_url) if open_client is None else open_client
        self._post = httpx2.post if post is None else post
        self._monotonic = monotonic

    def free_periods(self, query: FreeTimeQuery) -> tuple[FreePeriod, ...]:
        deadline = self._monotonic() + self._budget
        try:
            if not all(value.strip() for value in self._settings):
                raise NotConfigured
            return anyio.run(self._read, query, deadline)
        except Exception as error:  # Any failure leaves the booking page alone (AD-32)
            kind = error.kind if isinstance(error, CalendarError) else type(error).__name__
            logger.warning('calendar unavailable', extra={'event': 'calendar_unavailable', 'error_kind': kind})
            return ()

    def _remaining(self, deadline: float) -> float:
        remaining = deadline - self._monotonic()
        if remaining <= 0:
            raise TimeoutError
        return remaining

    async def _read(self, query: FreeTimeQuery, deadline: float) -> tuple[FreePeriod, ...]:
        """The exchange and the call under one deadline: past it, whatever is running is abandoned."""
        with anyio.fail_after(self._remaining(deadline)):
            token = await self._access_token(deadline)
            try:
                async with self._open_client(token, self._remaining(deadline)) as client:
                    result = await client.call_tool(SUGGEST_TIME, suggest_time_arguments(self._calendar_id, query))
                data = result_data(result)
            except TimeoutError:
                raise  # A slow server says nothing about the token
            except Exception:
                # A rejected token must not stay cached until it expires: the next call exchanges again
                self._forget_token()
                raise
        return periods_from(data, query)

    def _cached_token(self) -> str | None:
        try:
            token = self._cache.get(TOKEN_CACHE_KEY)
        except Exception as error:  # Redis down costs an exchange, never the call
            _cache_failed(error)
            return None
        return token if isinstance(token, str) and token else None

    def _forget_token(self) -> None:
        try:
            self._cache.delete(TOKEN_CACHE_KEY)
        except Exception as error:
            _cache_failed(error)

    async def _access_token(self, deadline: float) -> str:
        token = self._cached_token()
        if token is not None:
            return token
        # In a worker thread, so the deadline can abandon it: httpx2's timeout bounds each phase, not the request
        grant = await anyio.to_thread.run_sync(
            partial(
                refresh,
                self._post,
                self._token_url,
                self._client_id,
                self._client_secret,
                self._refresh_token,
                self._remaining(deadline),
            ),
            abandon_on_cancel=True,
        )
        if grant.expires_in is not None and grant.expires_in > TOKEN_MARGIN_SECONDS:
            try:
                self._cache.set(TOKEN_CACHE_KEY, grant.access_token, timeout=grant.expires_in - TOKEN_MARGIN_SECONDS)
            except Exception as error:
                _cache_failed(error)
        return grant.access_token
