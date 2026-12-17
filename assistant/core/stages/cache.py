"""The `cache` stage: serves a context-free first question from the answer cache (FR116, FR117, FR120, FR134; AD-3,
AD-4, AD-17, AD-46, AD-50, AD-52; story 20.2).

It runs after `router`, whose model is part of the key, and before `knowledge`. A turn that fails a rule known before
the answer (`answer_cache.not_cacheable`) is `not_cacheable:<rule>` and the cache is never read. Otherwise the stage
asks `AnswerCache.key` for the turn's key and reads the entry. A hit needs the entry's prompt to be the current one,
the index it was answered from to be the current one and every id it cites to be in it, read through
`KnowledgeLookup.sections`; anything else is a `miss`. A read that fails, or a key that cannot be built, is
`read_failed`, with its kind logged; a stored value of another shape is a miss, logged with its kind, so the turn's own
answer replaces it; a lookup of the cited sections that fails is a miss.

On a hit the stage writes `turn.cached`, the entry and its sections, and returns `Continue`, never `Reply` (AD-4):
`knowledge` then builds the turn's knowledge from those sections without retrieval, `generate` copies the answer and
its cited ids without a model call, and `output_guardrail` checks the answer like any other, so a term added after it
was stored still withholds it (AD-46). The stage is the only writer of `cache_lookup`, `cache_key` and `cached`. It
logs one line per cacheable turn with the outcome and the error's kind, never the key, the question or the answer; a
`not_cacheable` turn's rule is on its message and its record's log line.
"""

import json
import logging
from dataclasses import replace

from assistant.core import answer_cache
from assistant.core.ports import MALFORMED_ENTRY, AnswerCache, AnswerCacheError, CachedAnswer, KnowledgeLookup
from assistant.core.turn import Continue, Turn

logger = logging.getLogger(__name__)


class Cache:
    """Writes the turn's cache lookup, its key and, on a hit, the cached answer; passes the turn on."""

    def __init__(
        self,
        cache: AnswerCache,
        lookup: KnowledgeLookup,
        *,
        prompt: tuple[str, str],
        guard: tuple[str, str],
    ):
        self._cache = cache
        self._lookup = lookup
        self._prompt = tuple(prompt)
        self._guard = tuple(guard)

    def __call__(self, turn: Turn) -> Continue:
        rule = answer_cache.not_cacheable(turn)
        if rule is not None:
            return Continue(replace(turn, cache_lookup=answer_cache.lookup_outcome(rule)))
        try:
            key = self._cache.key(answer_cache.key_parts(turn, self._prompt, self._guard))
        except Exception as error:  # No key, no lookup and nothing to store: never a failed turn (AD-52)
            return self._ended(turn, None, answer_cache.READ_FAILED, type(error).__name__)
        try:
            entry = self._cache.get(key)
        except AnswerCacheError as error:
            if error.kind == MALFORMED_ENTRY:
                return self._ended(turn, key, answer_cache.MISS, error.kind)
            return self._ended(turn, key, answer_cache.READ_FAILED, error.kind)
        except Exception as error:  # The port never raises anything else; if it does, still a miss (AD-52)
            return self._ended(turn, key, answer_cache.READ_FAILED, type(error).__name__)
        cached = None if entry is None else self._current(turn, entry)
        if cached is None:
            return self._ended(turn, key, answer_cache.MISS)
        return self._ended(turn, key, answer_cache.HIT, cached=cached)

    def _current(self, turn, entry) -> CachedAnswer | None:
        """The hit, when the entry's prompt and index are the current ones and its cited sections still exist."""
        if (entry.prompt_version, entry.prompt_hash) != self._prompt:
            return None
        try:
            version, found = self._lookup.sections(tuple(entry.cited_ids))
        except Exception as error:  # The index cannot be read: retrieval will degrade, and the turn is a miss
            logger.warning(json.dumps(_line(turn, 'stale_check_failed', type(error).__name__)))
            return None
        if not version or version != entry.index_version:
            return None
        by_id = {section.section.id: section for section in found}
        if any(cited not in by_id for cited in entry.cited_ids):
            return None
        return CachedAnswer(entry=entry, sections=tuple(by_id[cited] for cited in dict.fromkeys(entry.cited_ids)))

    @staticmethod
    def _ended(turn, key, outcome, error_kind=None, *, cached=None) -> Continue:
        line = _line(turn, outcome, error_kind)
        if outcome == answer_cache.READ_FAILED:
            logger.warning(json.dumps(line))
        else:
            logger.info(json.dumps(line))
        return Continue(replace(turn, cache_lookup=outcome, cache_key=key, cached=cached))


def _line(turn, outcome, error_kind):
    # Outcomes, kinds and ids only: never the key, the question or an answer (AD-51, AD-52)
    return {
        'event': 'answer_cache',
        'outcome': outcome,
        'error_kind': error_kind,
        'conversation_id': str(turn.conversation_id),
        'message_id': str(turn.message_id),
    }
