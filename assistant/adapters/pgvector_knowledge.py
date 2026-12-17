"""The `KnowledgeSource` port on retrieval: the core, then the sections of `knowledge/` nearest the question (FR18,
ADR 8, AD-17; stories 6.1 and 6.2).

The core is the log, read once at construction through `read_log`, as `FileKnowledge` reads it, and passed on as
read, so the prompt hash covers exactly what the model sees (AD-8). Each turn embeds, one per line, the title of the
page the visitor is reading (when one is given), then the previous question (when there is history), then the
question. It takes the `k` nearest chunks with `knowledge_search.search`, the very function `evaluate_retrieval`
measures, and returns the core followed by the chunks in rank order. The embedding's `Usage` rides in the
`Knowledge`, so the store prices it into the message's cost and the spending cap counts it.

The index is read on every turn, before the paid embedding, so a manual `ingest_knowledge` shows up without a restart
and an index that is empty, embedded with another model or unreadable costs nothing. A retrieval failure never stops
the turn (AD-19): it gets the core alone, marked `degraded` with a kind (`no_key`, `empty_index`, `model_mismatch`, or
the exception's class name), keeping any embedding already paid. With no embedder (an empty `VOYAGE_API_KEY`) every
turn degrades as `no_key`, logged once at construction rather than per turn. Log lines carry only the kind, never an
exception's message or visitor text. A core that cannot be read still raises at construction.

From story 20.1 (FR121, AD-51, AD-52) the query is looked up in the embedding cache first, when one is given: a hit
skips Voyage and carries no `Usage`; a miss embeds and stores the vector; a cache that fails embeds as on a miss and
writes nothing more. `Knowledge` reports the entry's key and the outcome (`hit`, `miss`, `failed`), even when the turn
then degrades, so a forget can delete what was written. One log line per lookup carries the outcome, never the key.
"""

import logging
from pathlib import Path

from assistant.adapters.file_knowledge import SOURCE_ID
from assistant.core.markup import escape
from assistant.core.ports import Exchange, Knowledge, Section
from assistant.persistence.embedding_cache import FAILED, MISS, EmbeddingCache
from assistant.persistence.ingestion import stored_index
from assistant.persistence.knowledge_search import search as search_index
from assistant.prompts.versions import LOG_PATH, read_log

logger = logging.getLogger('assistant.adapters.pgvector_knowledge')

NO_KEY = 'no_key'
EMPTY_INDEX = 'empty_index'
MODEL_MISMATCH = 'model_mismatch'
# The width of `Message.knowledge_degraded_kind`
KIND_LENGTH = 64


def query_text(question: str, history: tuple[Exchange, ...], page_title: str | None = None) -> str:
    """What is embedded for a turn: the title of the page the visitor is reading when one is given, then the previous
    question when there is one, then the question, one per line. Without a title, the text embedded before pages were
    reported."""
    lines = [page_title] if page_title else []
    if history:
        lines.append(history[-1].question)
    lines.append(question)
    return '\n'.join(lines)


def render(core: str, hits) -> str:
    """The core, then each hit as a `<section>` labelled with its id and title, separated by blank lines. With no hits,
    the core exactly as read."""
    if not hits:
        return core
    blocks = [core.rstrip()]
    for hit in hits:
        blocks.append(f'<section id="{escape(hit.id)}" title="{escape(hit.title)}">\n{hit.text}\n</section>')
    return '\n\n'.join(blocks)


def _kind(error):
    """The kind of a retrieval fault: its class name, clipped to fit the column."""
    return type(error).__name__[:KIND_LENGTH]


class PgvectorKnowledge:
    """The core plus the top `k` chunks of the index for each question; the core alone, degraded, when retrieval
    fails. `model` is the configured embedding model, which the index's rows must have been embedded with."""

    def __init__(
        self,
        embedder,
        k: int,
        path: Path = LOG_PATH,
        *,
        model: str,
        search=search_index,
        index=stored_index,
        embedding_cache: EmbeddingCache | None = None,
    ):
        if k < 1:
            raise ValueError(f'k must be at least 1, not {k}')
        text = read_log(path)
        if text is None:
            raise FileNotFoundError(f'the log {path} does not exist')
        if not text.strip():
            raise ValueError(f'the log {path} is blank')
        # As read, so the model sees exactly the text the prompt hash covers (AD-8)
        self._core = text
        self._embedder = embedder
        self._k = k
        self._model = model
        self._search = search
        self._index = index
        self._embedding_cache = embedding_cache
        if embedder is None:
            # Once, here: every turn then degrades as `no_key` without a log line of its own
            logger.warning('retrieval off', extra={'event': 'retrieval_off', 'error_kind': NO_KEY})

    def knowledge_for(
        self, question: str, history: tuple[Exchange, ...], *, page_title: str | None = None
    ) -> Knowledge:
        if self._embedder is None:
            return self._core_alone(NO_KEY, log=False)
        # Before the paid embedding, so an index that is empty, mismatched or unreadable fails without spending
        try:
            stored = self._index()
        except Exception as error:  # Any retrieval fault degrades the turn (AD-19)
            return self._core_alone(_kind(error))
        if stored is None:
            return self._core_alone(EMPTY_INDEX)
        if stored.model != self._model:
            return self._core_alone(MODEL_MISMATCH, index_version=stored.version)
        text = query_text(question, history, page_title)
        cached = self._embedding_cache.lookup(text) if self._embedding_cache is not None else None
        cache = {} if cached is None else {'embedding_cache': cached.outcome, 'embedding_cache_key': cached.key}
        vector, usages = (cached.vector, ()) if cached is not None else (None, ())
        if vector is None:
            try:
                vector, usage = self._embedder.embed_query(text)
            except Exception as error:  # Any retrieval fault degrades the turn (AD-19)
                return self._core_alone(_kind(error), index_version=stored.version, cache=cache)
            usages = (usage,)
            # After a failed read the breaker is open: no second timeout (AD-52)
            if cached is not None and cached.outcome == MISS and not self._embedding_cache.store(cached.key, vector):
                cache['embedding_cache'] = FAILED
        if cached is not None:
            logger.info('embedding cache', extra={'event': 'embedding_cache', 'outcome': cache['embedding_cache']})
        try:
            hits = self._search(vector, self._k)
        except Exception as error:  # Any retrieval fault degrades the turn (AD-19); the embedding stays billed
            return self._core_alone(_kind(error), index_version=stored.version, usages=usages, cache=cache)
        return Knowledge(
            text=render(self._core, hits),
            source_ids=(SOURCE_ID, *(hit.id for hit in hits)),
            usages=usages,
            index_version=stored.version,
            sections=tuple(Section(id=hit.id, title=hit.title, url=hit.url or None) for hit in hits),
            **cache,
        )

    def _core_alone(self, kind, index_version=None, usages=(), log=True, cache=None):
        if log:
            logger.warning('knowledge degraded', extra={'event': 'knowledge_degraded', 'error_kind': kind})
        return Knowledge(
            text=self._core,
            source_ids=(SOURCE_ID,),
            usages=usages,
            index_version=index_version,
            degraded=True,
            degraded_kind=kind,
            **(cache or {}),
        )
