"""The catalog of page events and triggers, as the core reads it (FR61, AD-37).

The catalog's file lives in `assistant/prompts/`; the core never reads it, it receives a `Catalog` built at wiring
time. Each entry has an id, a kind (`event` or `trigger`), whether it is significant (stored and shown in the history),
a label the model reads (what happened on the page, in English) and one phrase per language: what Clio said. One
phrase per language, so the history's "you said" is always exactly what the page showed (NFR25); a cycle of phrases
is several entries.
"""

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum

# The shape of an event id: a lowercase slug of at most 64 characters (the same as `assistant.prompts.catalog`)
ID_PATTERN = re.compile(r'(?=.{1,64}\Z)[a-z0-9]+(-[a-z0-9]+)*')


class EntryKind(StrEnum):
    EVENT = 'event'
    TRIGGER = 'trigger'


@dataclass(frozen=True)
class CatalogEntry:
    id: str
    kind: EntryKind
    significant: bool
    label: str
    # Language code ('es', 'en') to the phrase Clio said in it
    phrases: Mapping[str, str] = field(hash=False)

    def phrase(self, language: str, fallback: str) -> str:
        """The phrase in `language`, else in `fallback`, else any; '' when the entry has none."""
        for code in (language, fallback):
            if code in self.phrases:
                return self.phrases[code]
        return next(iter(self.phrases.values()), '')


@dataclass(frozen=True)
class Catalog:
    """A version and its entries by id. An empty catalog (no version) knows no id, so every event is dropped."""

    version: str | None = None
    entries: Mapping[str, CatalogEntry] = field(default_factory=dict, hash=False)

    def event(self, event_id: str) -> CatalogEntry | None:
        """The entry for `event_id` when it is an event, else None: an unknown id or a trigger is not an event."""
        entry = self.entries.get(event_id)
        return entry if entry is not None and entry.kind is EntryKind.EVENT else None

    def trigger(self, trigger_id: str) -> CatalogEntry | None:
        """The entry for `trigger_id` when it is a trigger (AD-38), else None: an unknown id or an event is not one."""
        entry = self.entries.get(trigger_id)
        return entry if entry is not None and entry.kind is EntryKind.TRIGGER else None
