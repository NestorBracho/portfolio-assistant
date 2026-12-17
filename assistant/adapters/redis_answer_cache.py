"""The `AnswerCache` port over `persistence/cache_store` (FR119, FR120, AD-40, AD-51, AD-52; story 20.1).

A thin adapter: the storage, the keys, the breaker and the prefixes are `cache_store`'s. Story 20.1 gave it `delete`,
so a forget deletes the query embeddings its conversation recorded from their first deploy; story 20.2 adds the
answer cache's `key`, `get` and `put` (FR116, FR117, AD-50). A key is `cache_store.cache_key` under the answer prefix;
a value is a plain dict of the entry's fields, never the question, stored for `ANSWER_CACHE_TTL_S`. A read or write
that fails, or a value of another shape, raises `AnswerCacheError` with its kind, and the core records it.

A delete that fails (Redis down, the breaker open) never undoes the forget that asked for it: it is logged with how
many keys it held, never the keys, and the entries expire with their lifetime (AD-52).
"""

import logging

from django.conf import settings

from assistant.core.ports import MALFORMED_ENTRY, AnswerCacheError, CachedEntry
from assistant.persistence.cache_store import ANSWER_PREFIX, CacheFailed, CacheStore, cache_key

logger = logging.getLogger('assistant.adapters.redis_answer_cache')

# A stored value of another shape (an older format, a corrupt entry) is never served
MALFORMED = MALFORMED_ENTRY
_TEXT_FIELDS = ('answer', 'prompt_version', 'prompt_hash', 'index_version')


class RedisAnswerCache:
    def __init__(self, store: CacheStore | None = None, *, ttl_s: int | None = None):
        self._store = CacheStore() if store is None else store
        self._ttl_s = settings.ANSWER_CACHE_TTL_S if ttl_s is None else ttl_s

    def key(self, parts: tuple[str, ...]) -> str:
        return cache_key(ANSWER_PREFIX, tuple(parts))

    def get(self, key: str) -> CachedEntry | None:
        try:
            value = self._store.get(key)
        except CacheFailed as failed:
            raise AnswerCacheError(failed.kind) from None
        if value is None:
            return None
        return _entry(value)

    def put(self, key: str, entry: CachedEntry) -> None:
        value = {
            'answer': entry.answer,
            'cited_ids': list(entry.cited_ids),
            'prompt_version': entry.prompt_version,
            'prompt_hash': entry.prompt_hash,
            'index_version': entry.index_version,
        }
        try:
            self._store.set(key, value, self._ttl_s)
        except CacheFailed as failed:
            raise AnswerCacheError(failed.kind) from None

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


def _entry(value) -> CachedEntry:
    """The entry a stored value holds; `AnswerCacheError` when it holds anything else."""
    if not isinstance(value, dict) or set(value) != {*_TEXT_FIELDS, 'cited_ids'}:
        raise AnswerCacheError(MALFORMED)
    cited = value['cited_ids']
    if not all(isinstance(value[name], str) and value[name] for name in _TEXT_FIELDS) or not (
        isinstance(cited, list) and all(isinstance(item, str) and item for item in cited)
    ):
        raise AnswerCacheError(MALFORMED)
    return CachedEntry(
        answer=value['answer'],
        cited_ids=tuple(cited),
        prompt_version=value['prompt_version'],
        prompt_hash=value['prompt_hash'],
        index_version=value['index_version'],
    )
