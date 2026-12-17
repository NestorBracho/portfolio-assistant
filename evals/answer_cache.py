"""The answer cache every evaluation runs with: one that never hits and never stores (FR123, AD-22; story 20.2).

Both tiers pass it to `compose`, so every case reaches the answering model and the pass rate measures Clio, never a
stored answer. Its keys are production's (`inner.key`), so the stage and the runner run exactly as in production and a
case's record says what production would have done (`miss`, then `stored` or `not_stored:<rule>`), but `get` always
finds nothing and `put` writes nothing. `delete` goes to the real adapter, so a forget still deletes the query
embeddings the run's cache holds. It counts its reads and writes, so a test can prove nothing was served or stored.
"""

from assistant.adapters.redis_answer_cache import RedisAnswerCache
from assistant.core.ports import AnswerCache, CachedEntry


class BypassAnswerCache:
    """Never a hit, never a write; keys and deletes as `inner` does them."""

    def __init__(self, inner: AnswerCache):
        self._inner = inner
        self.reads = 0
        self.writes = 0

    def key(self, parts: tuple[str, ...]) -> str:
        return self._inner.key(parts)

    def get(self, key: str) -> CachedEntry | None:
        self.reads += 1
        return None

    def put(self, key: str, entry: CachedEntry) -> None:
        self.writes += 1

    def delete(self, keys: tuple[str, ...]) -> None:
        self._inner.delete(keys)


def answer_cache_adapters(cache_store=None) -> dict:
    """What every evaluation passes to `compose` for the answer cache: a bypass over production's adapter, on the run's
    own cache store when it has one."""
    return {'answer_cache': BypassAnswerCache(RedisAnswerCache(cache_store))}
