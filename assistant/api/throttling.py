"""The per-visitor rate limits of POST /api/chat/ (FR9, AD-6, ADR 5) and of POST /mcp (FR47, AD-31).

Each throttle reads its own limits from settings, `CHAT_RATE_LIMITS` or `MCP_RATE_LIMITS`, and keeps its own
counters, so a flood of one never uses up the other. Each limit is a fixed window, aligned to the epoch: a 20-minute
window starts at a multiple of 20 minutes since the epoch, a day at 00:00 UTC. A window is one integer per visitor in
the `default` cache (Redis), raised with `add` and `incr`, which are atomic there, so every gunicorn worker and thread
counts in the same place and parallel requests never admit more than the limit. DRF's `SimpleRateThrottle` is not
used: it reads a list of timestamps and writes it back, so parallel requests from one visitor each admit themselves.

A refused request takes back its increments, so it costs the visitor nothing. When the cache cannot be reached the
request is let through, and the increments it already made are taken back: Clio stays up and the monthly cap still
bounds spend. A take-back that fails itself leaves its count in place until the window ends.
"""

import ipaddress
import logging
import math
import time

from django.conf import settings
from django.core.cache import caches
from django.utils.crypto import salted_hmac
from redis.exceptions import RedisError
from rest_framework.throttling import BaseThrottle

logger = logging.getLogger(__name__)

# Every request without a valid `CF-Connecting-IP` shares this bucket; no other header ever replaces it (ADR 5)
UNKNOWN_CLIENT = 'unknown'
_KEY_SALT = 'assistant.api.throttling.client_key'
# Counters outlive their window by this much, so one is never dropped while it still counts
_EXPIRY_MARGIN_SECONDS = 60
# What a cache call raises when Redis is unreachable or a counter is gone (Django's `incr` on a missing key raises
# ValueError); anything else is a bug and propagates
_CACHE_ERRORS = (RedisError, OSError, ValueError)


def client_key(request):
    """The visitor's bucket: a keyed hash of the `CF-Connecting-IP` address, never the raw address.

    IPv4 is keyed by the full address, IPv6 by its /64 network, which one subscriber usually holds whole. A missing
    or malformed header gives `UNKNOWN_CLIENT`.
    """
    try:
        address = ipaddress.ip_address(request.META.get('HTTP_CF_CONNECTING_IP', ''))
    except ValueError:
        return UNKNOWN_CLIENT
    if address.version == 6:
        if address.ipv4_mapped is not None:
            address = address.ipv4_mapped
        else:
            address = ipaddress.IPv6Network((int(address) >> 64 << 64, 64))
    return salted_hmac(_KEY_SALT, str(address), algorithm='sha256').hexdigest()


class WindowRateThrottle(BaseThrottle):
    """Counts each POST of one visitor in every window of the settings named by `limits_setting`; other methods pass
    free. A subclass names its settings and the prefix of its counters."""

    limits_setting = None
    key_prefix = None
    # The time source, replaced by tests
    clock = staticmethod(time.time)

    def __init__(self):
        self._wait = None

    def allow_request(self, request, view):
        if request.method != 'POST':
            return True
        visitor = client_key(request)
        now = self.clock()
        cache = caches['default']
        counted = []
        refused = []
        try:
            for name, limit, seconds in getattr(settings, self.limits_setting):
                start = int(now // seconds) * seconds
                key = f'{self.key_prefix}:{name}:{start}:{visitor}'
                cache.add(key, 0, timeout=seconds + _EXPIRY_MARGIN_SECONDS)
                # Checked after its own increment: of parallel requests, only those within the limit see a count
                # within it
                count = cache.incr(key)
                counted.append(key)
                if count > limit:
                    refused.append((start + seconds, name))
        except _CACHE_ERRORS as error:
            logger.error('rate limit unavailable', extra={'error_kind': type(error).__name__})
            self._take_back(cache, counted)
            return True
        if not refused:
            return True
        self._take_back(cache, counted)
        ends, window = max(refused)
        self._wait = max(1, math.ceil(ends - now))
        # Which bucket, never the address: a flood in `unknown` means requests are bypassing Cloudflare
        bucket = UNKNOWN_CLIENT if visitor == UNKNOWN_CLIENT else 'visitor'
        logger.info('rate limited', extra={'window': window, 'bucket': bucket, 'throttle': self.key_prefix})
        return False

    def wait(self):
        """Whole seconds until the window that refused ends, the later one when both did."""
        return self._wait

    @staticmethod
    def _take_back(cache, keys):
        # A refused request does not count, so waiting out the 20-minute window is enough
        for key in keys:
            try:
                cache.decr(key)
            except _CACHE_ERRORS as error:
                logger.error('rate limit unavailable', extra={'error_kind': type(error).__name__})


class ChatRateThrottle(WindowRateThrottle):
    """The chat's limits (FR9)."""

    limits_setting = 'CHAT_RATE_LIMITS'
    key_prefix = 'chat-rate'


class McpRateThrottle(WindowRateThrottle):
    """The public MCP server's limits, apart from the chat's (AD-31)."""

    limits_setting = 'MCP_RATE_LIMITS'
    key_prefix = 'mcp-rate'
