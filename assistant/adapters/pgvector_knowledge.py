"""The `KnowledgeSource` port on retrieval: the core, then the sections of `knowledge/` nearest the question (FR18,
ADR 8, AD-17; story 6.1).

The core is the log, read once at construction through `read_log`, as `FileKnowledge` reads it, and passed on as
read, so the prompt hash covers exactly what the model sees (AD-8). Each turn embeds the question (after the previous
question, when there is history), takes the `k` nearest chunks with `knowledge_search.search`, the very function
`evaluate_retrieval` measures, and returns the core followed by the chunks in rank order. The embedding's
`Usage` rides in the `Knowledge`, so the store prices it into the message's cost and the spending cap counts it.

The index version is read on every turn, so a manual `ingest_knowledge` shows up without a restart. With no embedder
(an empty `VOYAGE_API_KEY`) the turn gets the core alone. An embedding or search error propagates: story 6.2 turns it
into a degraded turn.
"""

from pathlib import Path

from assistant.adapters.file_knowledge import SOURCE_ID
from assistant.core.ports import Exchange, Knowledge, Section
from assistant.persistence.ingestion import stored_index_version
from assistant.persistence.knowledge_search import search as search_index
from assistant.prompts.versions import LOG_PATH, read_log

_ESCAPES = (('&', '&amp;'), ('"', '&quot;'), ('<', '&lt;'), ('>', '&gt;'))


def _attribute(value):
    for raw, escaped in _ESCAPES:
        value = value.replace(raw, escaped)
    return value


def query_text(question: str, history: tuple[Exchange, ...]) -> str:
    """What is embedded for a turn: the question, after the previous question when there is one."""
    if history:
        return f'{history[-1].question}\n{question}'
    return question


def render(core: str, hits) -> str:
    """The core, then each hit as a `<section>` labelled with its id and title, separated by blank lines. With no hits,
    the core exactly as read."""
    if not hits:
        return core
    blocks = [core.rstrip()]
    for hit in hits:
        blocks.append(f'<section id="{_attribute(hit.id)}" title="{_attribute(hit.title)}">\n{hit.text}\n</section>')
    return '\n\n'.join(blocks)


class PgvectorKnowledge:
    """The core plus the top `k` chunks of the index for each question."""

    def __init__(
        self, embedder, k: int, path: Path = LOG_PATH, search=search_index, index_version=stored_index_version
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
        self._search = search
        self._index_version = index_version

    def knowledge_for(self, question: str, history: tuple[Exchange, ...]) -> Knowledge:
        if self._embedder is None:
            return Knowledge(text=self._core, source_ids=(SOURCE_ID,))
        # Before the paid embedding, so an index that cannot be versioned fails without spending
        index_version = self._index_version()
        vector, usage = self._embedder.embed_query(query_text(question, history))
        hits = self._search(vector, self._k)
        return Knowledge(
            text=render(self._core, hits),
            source_ids=(SOURCE_ID, *(hit.id for hit in hits)),
            usages=(usage,),
            index_version=index_version,
            sections=tuple(Section(id=hit.id, title=hit.title, url=hit.url or None) for hit in hits),
        )
