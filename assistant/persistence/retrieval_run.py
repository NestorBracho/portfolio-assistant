"""One measurement of the knowledge search on the retrieval set: the index checks and the per-case ranking that
`evaluate_retrieval` (story 5.3) and `run_evals` (story 9.2) share, so both score the same search the same way
(AD-25).

`check_index` reads the index and refuses, naming why, when it is empty, embedded with another model than the
configured one (or with several), or lacks a chunk the set expects. `measure` embeds every question in one batch,
searches the index for each and scores the ranks with `retrieval_scoring`. Neither writes a row.
"""

from dataclasses import dataclass

from assistant.core.ports import Usage
from assistant.persistence.ingestion import stored_index_version
from assistant.persistence.knowledge_search import search
from assistant.persistence.models import KnowledgeChunk
from assistant.persistence.retrieval_scoring import KS, Metrics, first_rank, score
from assistant.persistence.retrieval_set import Case


class IndexNotReady(Exception):
    """The index cannot be measured; the message names why and what to run."""


class VectorCountMismatch(Exception):
    """The embedder returned another number of vectors than questions; the message names both."""


@dataclass(frozen=True)
class Row:
    """One case's result: the 1-based rank of its first expected chunk within the search depth (None for a miss or an
    unanswerable case) and the top similarity of the search."""

    case: Case
    rank: int | None
    top: float


def check_index(model: str, cases) -> str:
    """The stored index version, once the index is known to be non-empty, embedded with `model` alone and holding
    every chunk the cases expect. Raises `IndexNotReady` otherwise."""
    try:
        version = stored_index_version()
    except ValueError as error:
        raise IndexNotReady(
            f'The index cannot be scored, {error}; EMBEDDING_MODEL is {model}: '
            'run `manage.py ingest_knowledge` to re-embed it'
        ) from None
    if version is None:
        raise IndexNotReady('The knowledge index is empty: run `manage.py ingest_knowledge` first')
    stored = KnowledgeChunk.objects.values_list('embedding_model', flat=True).first()
    if stored != model:
        raise IndexNotReady(
            f'The index was embedded with {stored}, but EMBEDDING_MODEL is {model}: '
            'run `manage.py ingest_knowledge` to re-embed it'
        )
    expected = {chunk_id for case in cases for chunk_id in case.expected}
    present = set(KnowledgeChunk.objects.filter(id__in=expected).values_list('id', flat=True))
    missing = sorted(expected - present)
    if missing:
        raise IndexNotReady(
            f'The index lacks chunks the retrieval set expects ({", ".join(missing)}): '
            'run `manage.py ingest_knowledge` to rebuild it from this commit'
        )
    return version


def measure(cases, embedder, ks=KS) -> tuple[list[Row], tuple[Metrics, ...], Usage]:
    """Embeds every question as a query in one call, searches the `max(ks)` nearest chunks of each, and returns a row
    per case, recall@k and MRR@k for each k of `ks` over the answerable cases, and the embedding's usage. Raises what
    the embedder raises, and `VectorCountMismatch` when it returns a vector too many or too few."""
    cases = list(cases)
    vectors, usage = embedder.embed_queries([case.question for case in cases])
    if len(vectors) != len(cases):
        raise VectorCountMismatch(f'The embedder returned {len(vectors)} vectors for {len(cases)} questions')
    depth = max(ks)
    rows = []
    for case, vector in zip(cases, vectors, strict=True):
        hits = search(vector, depth)
        top = hits[0].similarity if hits else 0.0
        rank = first_rank(case.expected, [hit.id for hit in hits]) if case.answerable else None
        rows.append(Row(case=case, rank=rank, top=top))
    metrics = score([row.rank for row in rows if row.case.answerable], ks)
    return rows, metrics, usage
