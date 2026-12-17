"""The answer and embedding caches' storage, in one place (FR119, FR120, AD-51, AD-52; story 20.1).

This module alone owns:

- the Django cache alias, `settings.CACHE_STORE_ALIAS`, which points at `CACHE_REDIS_URL` (the throttle's Redis
  server, database 1 by default, with the same 0.5 s timeouts) and which the tests swap for a local-memory cache;
- the key prefixes, `answer` and `embedding`, so each cache can be emptied without the other;
- the hashing: a key is `<prefix>:<hex>`, the hex being Django's `salted_hmac` over the canonical key parts, with a
  salt of this module's own and `sha256` passed explicitly, as the throttle hashes a visitor's address. A key is
  recorded exactly as it is passed to the alias, without the backend's own prefix and version, so a forget deletes
  what was stored (AD-40). No part, and so no visitor text, can be read back from a key;
- the circuit breaker, shared by both caches in the process (AD-52): after an operation fails on a backend error
  (Redis down, slow or refusing), every operation for `CACHE_BREAKER_S` fails at once without calling Redis, so a turn
  pays at most one timeout (AD-12);
- delete-by-prefix: nothing ever calls `clear()`, which on Django's Redis backend flushes the whole database whatever
  the prefix. A prefix is emptied by SCAN over the pattern the backend's `make_key` builds (its own prefix and version
  included) and DEL, leaving the other prefix and the rate limits alone.

Every operation raises `CacheFailed`, with the error's kind, when the backend fails or the breaker is open. The
callers decide what a failure means (a miss, a skipped write, a logged delete); none of them lets it reach a visitor.
Nothing here logs a key or a value.
"""

import fnmatch
import json
import threading
import time
from collections.abc import Callable, Iterable, Sequence

from django.conf import settings
from django.core.cache import caches
from django.utils.crypto import salted_hmac
from redis.exceptions import RedisError

ANSWER_PREFIX = 'answer'
EMBEDDING_PREFIX = 'embedding'
PREFIXES = (ANSWER_PREFIX, EMBEDDING_PREFIX)
# This module's own salt: a key never matches another use of DJANGO_SECRET_KEY, such as the throttle's visitor key
SALT = 'assistant.persistence.cache_store'
# What a failure is called when the breaker refused the call without reaching Redis
BREAKER_OPEN = 'breaker_open'
# How many keys one DEL carries while a prefix is emptied
DELETE_BATCH = 500
# What a backend raises when Redis is down, slow or refuses: only these open the breaker. Any other error is this
# code's own, and fails the one operation without switching both caches off for everyone
BACKEND_ERRORS = (RedisError, OSError)


class CacheFailed(Exception):
    """A cache operation did not complete: Redis failed, or the breaker is open. `kind` is the error's class name, or
    `breaker_open`; never a key or a value."""

    def __init__(self, kind: str):
        super().__init__(kind)
        self.kind = kind


class Breaker:
    """Open for `seconds` after a failure: while open, `check` raises without any call being made (AD-52)."""

    def __init__(self, seconds: float, monotonic: Callable[[], float] = time.monotonic):
        if seconds <= 0:
            raise ValueError(f'the breaker must stay open a positive time, not {seconds}')
        self._seconds = seconds
        self._monotonic = monotonic
        self._opened_at: float | None = None
        self._lock = threading.Lock()

    @property
    def is_open(self) -> bool:
        with self._lock:
            if self._opened_at is None:
                return False
            if self._monotonic() - self._opened_at >= self._seconds:
                self._opened_at = None
                return False
            return True

    def check(self) -> None:
        if self.is_open:
            raise CacheFailed(BREAKER_OPEN)

    def trip(self) -> None:
        with self._lock:
            self._opened_at = self._monotonic()


def cache_key(prefix: str, parts: Sequence[str]) -> str:
    """The key of the entry for `parts` under `prefix`: `<prefix>:<hex>`, a keyed hash of the parts' canonical form
    (a JSON array, so no two lists of parts collide), with the prefix inside the hash too."""
    if prefix not in PREFIXES:
        raise ValueError(f'unknown cache prefix {prefix!r}')
    canonical = json.dumps([prefix, *parts], ensure_ascii=False, separators=(',', ':'))
    return f'{prefix}:{salted_hmac(SALT, canonical, algorithm="sha256").hexdigest()}'


_shared_breaker: Breaker | None = None
_breaker_lock = threading.Lock()


def shared_breaker() -> Breaker:
    """The process's breaker, shared by both caches, built on first use with `CACHE_BREAKER_S`."""
    global _shared_breaker
    if _shared_breaker is None:
        with _breaker_lock:
            if _shared_breaker is None:
                _shared_breaker = Breaker(settings.CACHE_BREAKER_S)
    return _shared_breaker


class CacheStore:
    """The caches' operations over one Django cache, behind the breaker. `cache` defaults to the alias, looked up on
    each call as Django advises across threads; the evaluations pass an in-memory one (AD-22)."""

    def __init__(self, cache=None, breaker: Breaker | None = None):
        self._cache = cache
        self._breaker = breaker

    @property
    def cache(self):
        return self._cache if self._cache is not None else caches[settings.CACHE_STORE_ALIAS]

    @property
    def breaker(self) -> Breaker:
        return self._breaker if self._breaker is not None else shared_breaker()

    def get(self, key: str):
        """The value stored at `key`, None when there is none."""
        return self._call(lambda cache: cache.get(key))

    def set(self, key: str, value, ttl_s: int) -> None:
        self._call(lambda cache: cache.set(key, value, timeout=ttl_s))

    def delete_many(self, keys: Iterable[str]) -> None:
        keys = list(dict.fromkeys(keys))
        if keys:
            self._call(lambda cache: cache.delete_many(keys))

    def delete_prefix(self, prefix: str) -> int:
        """Deletes every entry under `prefix` and nothing else, returning how many were deleted."""
        if prefix not in PREFIXES:
            raise ValueError(f'unknown cache prefix {prefix!r}')
        return self._call(lambda cache: _delete_matching(cache, cache.make_key(f'{prefix}:*')))

    def _call(self, operation):
        breaker = self.breaker
        breaker.check()
        try:
            return operation(self.cache)
        except BACKEND_ERRORS as error:
            breaker.trip()
            raise CacheFailed(type(error).__name__) from None
        except Exception as error:  # Still degraded by the caller (AD-52), but it is no outage: the breaker stays shut
            raise CacheFailed(type(error).__name__) from None


def _delete_matching(cache, pattern: str) -> int:
    """Deletes the backend's raw keys matching `pattern`: SCAN and DEL on Redis, the same walk over a local-memory
    cache's own store. Never `clear()`."""
    if hasattr(cache, '_cache') and hasattr(cache._cache, 'get_client'):
        client = cache._cache.get_client(None, write=True)
        deleted, batch = 0, []
        for raw in client.scan_iter(match=pattern, count=DELETE_BATCH):
            batch.append(raw)
            if len(batch) >= DELETE_BATCH:
                deleted += client.delete(*batch)
                batch = []
        if batch:
            deleted += client.delete(*batch)
        return deleted
    if hasattr(cache, '_lock') and hasattr(cache, '_delete'):
        with cache._lock:
            matching = [raw for raw in list(cache._cache) if fnmatch.fnmatchcase(raw, pattern)]
            return sum(1 for raw in matching if cache._delete(raw))
    raise TypeError(f'cannot delete by prefix on {type(cache).__name__}')
