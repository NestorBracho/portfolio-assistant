"""A `KnowledgeLookup` that keeps what it returned, so the judge can read the sections a turn's tools found (FR105,
AD-34, AD-47; story 18.1).

The turn keeps only the ids of the sections its tools returned (`turn.tool_sections`), never their text (AD-34). The
live tier composes each attempt with `RecordingLookup(PgvectorLookup())`: every call goes to the production lookup
unchanged, and each `LookedUpSection` it returns is kept in `recorded`, once per id, first seen first, so
`run_evals` can put their text in front of the judge for `grounded` without reading the index again. It never changes
what a tool receives. Pure Python: no Django, no network.
"""

from assistant.core.ports import KnowledgeLookup, LookedUpSection, Lookup


class RecordingLookup:
    """Delegates to `inner` and records every section its lookups returned, deduplicated by id."""

    def __init__(self, inner: KnowledgeLookup):
        self._inner = inner
        self._sections: dict[str, LookedUpSection] = {}

    @property
    def recorded(self) -> tuple[LookedUpSection, ...]:
        """The sections returned so far, once per id, in the order first returned."""
        return tuple(self._sections.values())

    def _record(self, lookup: Lookup) -> Lookup:
        for found in lookup.sections:
            self._sections.setdefault(found.section.id, found)
        return lookup

    def case_study(self, slug: str, language: str | None = None) -> Lookup:
        return self._record(self._inner.case_study(slug, language))

    def stack(self, area: str, language: str | None = None) -> Lookup:
        return self._record(self._inner.stack(area, language))

    def page_urls(self) -> tuple[str, ...]:
        return self._inner.page_urls()

    def sections(self, ids: tuple[str, ...]) -> tuple[str | None, tuple[LookedUpSection, ...]]:
        # The answer cache's check (story 20.2): never a tool's result, so nothing is recorded for the judge
        return self._inner.sections(ids)
