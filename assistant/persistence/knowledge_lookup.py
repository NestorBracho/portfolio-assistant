"""Reads the indexed chunks by the tool keys the ingestion wrote: a case's slug and the stack areas (FR41, FR42; AD-18,
AD-30; story 11.1).

The tools read only `KnowledgeChunk` rows, never `knowledge/`: what is published is what is indexed, so a draft or an
excluded case, which has no chunk, is unknown here. Rows come ordered by language then id. When a language is asked
for and the key has no chunk in it, every chunk of the key is returned, so a case written in one language still
answers. The `pgvector_lookup` adapter maps these rows to the core's types.
"""

from dataclasses import dataclass

from assistant.persistence.models import KnowledgeChunk

_FIELDS = ('id', 'title', 'url', 'language', 'text')


@dataclass(frozen=True)
class Row:
    """One indexed chunk as a tool returns it."""

    id: str
    title: str
    url: str
    language: str
    text: str


def _rows(queryset, language):
    if language is not None:
        in_language = queryset.filter(language=language)
        if in_language.exists():
            queryset = in_language
    return [Row(*values) for values in queryset.order_by('language', 'id').values_list(*_FIELDS)]


def case_chunks(slug: str, language: str | None = None) -> list[Row]:
    """The chunks of the case `slug`, in `language` when it has any in it; empty when the slug is unknown."""
    return _rows(KnowledgeChunk.objects.filter(case_slug=slug), language)


def stack_chunks(area: str, language: str | None = None) -> list[Row]:
    """The chunks of the stack area `area`, in `language` when it has any in it; empty when the area is unknown."""
    return _rows(KnowledgeChunk.objects.filter(stack_areas__contains=[area]), language)


def known_slugs() -> list[str]:
    """Every case slug some chunk carries, sorted."""
    return sorted(set(KnowledgeChunk.objects.exclude(case_slug='').values_list('case_slug', flat=True)))


def page_urls() -> list[str]:
    """Every distinct non-empty URL some chunk carries, sorted."""
    return sorted(set(KnowledgeChunk.objects.exclude(url='').values_list('url', flat=True)))


def known_areas() -> list[str]:
    """Every stack area some chunk carries, sorted."""
    return sorted({area for areas in KnowledgeChunk.objects.values_list('stack_areas', flat=True) for area in areas})


def chunks_by_id(ids) -> list[Row]:
    """The chunks whose ids are among `ids`, in the order of `ids`; an unknown id is left out (story 20.2)."""
    ids = list(dict.fromkeys(ids))
    if not ids:
        return []
    rows = (Row(*values) for values in KnowledgeChunk.objects.filter(id__in=ids).values_list(*_FIELDS))
    found = {row.id: row for row in rows}
    return [found[chunk_id] for chunk_id in ids if chunk_id in found]
