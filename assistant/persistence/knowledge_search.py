"""Searches the knowledge index for the chunks nearest a query vector (FR18, ADR 8; story 5.3).

An exact scan ordered by cosine distance, with no approximate index: the base is a few hundred chunks. It lives here,
beside the model it queries and the Voyage client, so `evaluate_retrieval` measures the very search that the
`pgvector_knowledge` adapter (story 6.1) imports.
"""

from dataclasses import dataclass

from pgvector.django import CosineDistance

from assistant.persistence.models import KnowledgeChunk


@dataclass(frozen=True)
class Hit:
    """One chunk a search found; `similarity` is 1 minus its cosine distance to the query."""

    id: str
    title: str
    url: str
    language: str
    text: str
    similarity: float


def search(vector, k) -> list[Hit]:
    """The `k` chunks nearest `vector` by cosine distance, nearest first; ties go to the smaller id."""
    if k < 1:
        raise ValueError(f'k must be at least 1, not {k}')
    rows = (
        KnowledgeChunk.objects.annotate(distance=CosineDistance('embedding', vector))
        .order_by('distance', 'id')
        .values_list('id', 'title', 'url', 'language', 'text', 'distance')[:k]
    )
    return [
        Hit(id=row_id, title=title, url=url, language=language, text=text, similarity=1 - distance)
        for row_id, title, url, language, text, distance in rows
    ]
