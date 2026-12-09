"""The `KnowledgeLookup` port on the knowledge index (FR41, FR42; AD-2, AD-30; story 11.1).

It reads the chunks through `persistence/knowledge_lookup`, selected by the tool keys the ingestion wrote, and maps
them to the core's types: each chunk is a `Section` (id, title, URL, as retrieval's are) with its language and text.
For an unknown key it returns no section and the known keys. It touches no database when it is built, so the wiring
can build it before the database is reachable.
"""

from assistant.core.ports import LookedUpSection, Lookup, Section
from assistant.persistence import knowledge_lookup


def _lookup(rows, known) -> Lookup:
    if not rows:
        return Lookup(sections=(), known=tuple(known()))
    return Lookup(
        sections=tuple(
            LookedUpSection(
                section=Section(id=row.id, title=row.title, url=row.url or None), language=row.language, text=row.text
            )
            for row in rows
        )
    )


class PgvectorLookup:
    def case_study(self, slug: str, language: str | None = None) -> Lookup:
        return _lookup(knowledge_lookup.case_chunks(slug, language), knowledge_lookup.known_slugs)

    def stack(self, area: str, language: str | None = None) -> Lookup:
        return _lookup(knowledge_lookup.stack_chunks(area, language), knowledge_lookup.known_areas)

    def page_urls(self) -> tuple[str, ...]:
        return tuple(knowledge_lookup.page_urls())
