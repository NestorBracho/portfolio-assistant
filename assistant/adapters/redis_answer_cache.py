"""The `AnswerCache` port over `persistence/cache_store` (FR119, FR120, AD-40, AD-51, AD-52; story 20.1).

A thin adapter: the storage, the keys, the breaker and the prefixes are `cache_store`'s. Story 20.1 gives it `delete`
alone, so a forget deletes the query embeddings its conversation recorded from their first deploy; story 20.2 adds the
answer cache's `key`, `get` and `put`.

A delete that fails (Redis down, the breaker open) never undoes the forget that asked for it: it is logged with how
many keys it held, never the keys, and the entries expire with their lifetime (AD-52).
"""

import logging

from assistant.persistence.cache_store import CacheFailed, CacheStore

logger = logging.getLogger('assistant.adapters.redis_answer_cache')


class RedisAnswerCache:
    def __init__(self, store: CacheStore | None = None):
        self._store = CacheStore() if store is None else store

    def delete(self, keys: tuple[str, ...]) -> None:
        if not keys:
            return
        try:
            self._store.delete_many(keys)
        except CacheFailed as failed:
            logger.warning(
                'cache entries not deleted',
                extra={'event': 'cache_delete_failed', 'keys': len(set(keys)), 'error_kind': failed.kind},
            )
