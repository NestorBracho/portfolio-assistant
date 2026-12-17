"""The query-embedding cache, beside the Voyage client (FR121, AD-51, AD-52, AD-15; story 20.1).

A repeated first question, a retried turn or a replay embeds the same text again; this cache keeps the vector so Voyage
is paid once. The entry's key is a keyed hash, through `cache_store`, of the embedding model, its dimensions and the
text embedded, so a vector from another model or size is never read; its value is the vector as little-endian float32
bytes, never the text, and it lives `ANSWER_CACHE_TTL_S`, as long as a cached answer and well inside the 90 days the
text is kept.

Neither method raises (AD-52): a read that fails is the outcome `failed` and the caller embeds as on a miss; a write
that fails is skipped and reported, so the turn records `failed`. A value that is not a vector of the configured size
is a miss, and the fresh vector overwrites it. Log lines carry the operation and the error's kind, never a key or a
value.
"""

import logging
import struct
from dataclasses import dataclass

from assistant.persistence.cache_store import EMBEDDING_PREFIX, CacheFailed, CacheStore, cache_key

logger = logging.getLogger('assistant.persistence.embedding_cache')

HIT = 'hit'
MISS = 'miss'
FAILED = 'failed'
OUTCOMES = (HIT, MISS, FAILED)


@dataclass(frozen=True)
class Lookup:
    """What a lookup found: the entry's key, the vector on a hit (None otherwise), and the outcome."""

    key: str
    vector: list[float] | None
    outcome: str


def pack(vector) -> bytes:
    """The vector as little-endian float32 bytes."""
    return struct.pack(f'<{len(vector)}f', *vector)


def unpack(value, dimensions: int) -> list[float] | None:
    """The vector stored as `value`, None unless it is bytes of exactly `dimensions` float32 values."""
    if not isinstance(value, bytes) or len(value) != 4 * dimensions:
        return None
    return list(struct.unpack(f'<{dimensions}f', value))


class EmbeddingCache:
    def __init__(self, store: CacheStore, *, model: str, dimensions: int, ttl_s: int):
        if dimensions < 1 or ttl_s < 1:
            raise ValueError('the dimensions and the lifetime must be positive')
        self._store = store
        self._model = model
        self._dimensions = dimensions
        self._ttl_s = ttl_s

    def key(self, text: str) -> str:
        return cache_key(EMBEDDING_PREFIX, (self._model, str(self._dimensions), text))

    def lookup(self, text: str) -> Lookup:
        """The cached vector of `text`, if any."""
        key = self.key(text)
        try:
            value = self._store.get(key)
        except CacheFailed as failed:
            _log_failure('read', failed.kind)
            return Lookup(key=key, vector=None, outcome=FAILED)
        vector = None if value is None else unpack(value, self._dimensions)
        return Lookup(key=key, vector=vector, outcome=MISS if vector is None else HIT)

    def store(self, key: str, vector) -> bool:
        """Stores `vector` at `key`; False when the write failed and was skipped."""
        if len(vector) != self._dimensions:
            # Not Redis's fault, but nothing was written: logged apart, so the records' `failed` can be told from an
            # outage
            _log_failure('write', 'dimension_mismatch')
            return False
        try:
            self._store.set(key, pack(vector), self._ttl_s)
        except CacheFailed as failed:
            _log_failure('write', failed.kind)
            return False
        return True


def _log_failure(operation, kind):
    logger.warning(
        'embedding cache failed',
        extra={'event': 'embedding_cache_failed', 'operation': operation, 'error_kind': kind},
    )
