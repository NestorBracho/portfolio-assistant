"""The query-embedding cache of a live run, timed for NFR35 (story 20.1, AD-22, AD-52).

The live tier answers through production's retrieval, whose query embeddings are cached; in the CI job the cache is an
in-memory Django cache, not Redis (AD-22). `TimedCacheStore` is that store: it times each read and write and keeps
each lookup's outcome, so the report's `embedding_cache` block can say how often a case hit and how much time the
cache added to a miss (the read, then the write), against NFR35's 50 ms. In memory the figure measures this code
(the store's calls and the float32 packing), not Redis's round trips, which production's records measure. Never a key
or a value.
"""

import time
from collections import Counter
from collections.abc import Callable

from django.conf import settings
from django.core.cache.backends.locmem import LocMemCache

from assistant.persistence.cache_store import Breaker, CacheFailed, CacheStore
from assistant.persistence.embedding_cache import FAILED, HIT, MISS
from evals.guardrail_timing import percentile

# NFR35: the most the `router` and `cache` stages, the embedding cache among them, may add to a miss's p95
BUDGET_MS = 50
# The in-memory cache's name: one store per run
LOCATION = 'evals-embedding-cache'


class TimedCacheStore(CacheStore):
    """A `CacheStore` over an in-memory cache that times each operation; it never changes a result."""

    def __init__(self, cache=None, monotonic: Callable[[], float] = time.monotonic):
        cache = LocMemCache(LOCATION, {}) if cache is None else cache
        if not isinstance(cache, LocMemCache):
            # Emptied below with clear(), which on Redis would flush a whole database (AD-51): memory only (AD-22)
            raise TypeError(f'the live tier caches in memory, not in {type(cache).__name__}')
        cache.clear()
        super().__init__(cache=cache, breaker=Breaker(settings.CACHE_BREAKER_S))
        self._monotonic = monotonic
        # One entry per read: its outcome, and the milliseconds it and, on a miss, its write took
        self.lookups: list[dict] = []

    def get(self, key):
        started = self._monotonic()
        try:
            value = super().get(key)
        except CacheFailed:
            self.lookups.append({'outcome': FAILED, 'ms': self._since(started), 'written': False})
            raise
        outcome = MISS if value is None else HIT
        self.lookups.append({'outcome': outcome, 'ms': self._since(started), 'written': False})
        return value

    def set(self, key, value, ttl_s):
        started = self._monotonic()
        try:
            super().set(key, value, ttl_s)
        except CacheFailed:
            self._add_write(started, failed=True)
            raise
        self._add_write(started)

    def _add_write(self, started, failed=False):
        last = self.lookups[-1] if self.lookups else None
        if last is not None and last['outcome'] == MISS and not last['written']:
            last['ms'] += self._since(started)
            last['written'] = True
            if failed:
                last['outcome'] = FAILED

    def _since(self, started):
        return (self._monotonic() - started) * 1000


def cache_block(timed: TimedCacheStore | None) -> dict | None:
    """The report's `embedding_cache` block, None when the run composed no timed store."""
    if timed is None:
        return None

    def rounded(value):
        return None if value is None else round(value, 3)

    misses = [lookup['ms'] for lookup in timed.lookups if lookup['outcome'] == MISS]
    p95 = rounded(percentile(misses, 0.95))
    return {
        'backend': 'in-memory',
        'lookups': len(timed.lookups),
        'outcomes': {
            outcome: count for outcome, count in sorted(Counter(lookup['outcome'] for lookup in timed.lookups).items())
        },
        'miss_p50_ms': rounded(percentile(misses, 0.5)),
        'miss_p95_ms': p95,
        'miss_max_ms': rounded(max(misses)) if misses else None,
        'budget_ms': BUDGET_MS,
        'within_budget': None if p95 is None else p95 <= BUDGET_MS,
    }
