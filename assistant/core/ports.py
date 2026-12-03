"""The core's ports to external systems, and the data that crosses them (AD-2).

Phase 1 has exactly four ports: `LanguageModel`, `ConversationStore`, `KnowledgeSource` and `Clock`. Each has a fake
in `tests/fakes.py`.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import TYPE_CHECKING, Protocol, runtime_checkable
from uuid import UUID

if TYPE_CHECKING:
    from assistant.core.turn import Reason, Turn


@dataclass(frozen=True)
class Exchange:
    """One earlier question and its answer, as history for the model."""

    question: str
    answer: str


@dataclass(frozen=True)
class Usage:
    """One model call as billed: never a cost, which only `pricing` computes (AD-15)."""

    model_id: str
    input_tokens: int
    output_tokens: int
    stop_reason: str


@dataclass(frozen=True)
class Section:
    """One retrieved section of `knowledge/`: its chunk id, its heading path and its site page (None when none)."""

    id: str
    title: str
    url: str | None


@dataclass(frozen=True)
class Knowledge:
    """What the model may know for a turn, and the ids of the sources it came from (AD-17).

    `usages` are the calls spent finding it (a question's embedding), priced into the message's cost like a model
    call; `index_version` names the index the turn found (searched unless degraded), None when none was read;
    `sections` are the retrieved chunks, in rank order, after the core. `degraded` is set when retrieval failed and
    the turn got the core alone, with `degraded_kind` naming why (`no_key`, `empty_index`, `model_mismatch` or an
    exception's class name).
    """

    text: str
    source_ids: tuple[str, ...]
    usages: tuple[Usage, ...] = ()
    index_version: str | None = None
    sections: tuple[Section, ...] = ()
    degraded: bool = False
    degraded_kind: str | None = None


@dataclass(frozen=True)
class Completion:
    """The model's answer to one call, and its usage."""

    text: str
    usage: Usage


@dataclass(frozen=True)
class TurnRecord:
    """A finished turn as the runner saves it (AD-5). `error_kind` is set only when `reason` is `error`."""

    turn: Turn
    reason: Reason
    answer: str | None
    latency_ms: int
    error_kind: str | None


@runtime_checkable
class LanguageModel(Protocol):
    def complete(self, system_prompt: str, history: tuple[Exchange, ...], question: str) -> Completion: ...


@runtime_checkable
class ConversationStore(Protocol):
    def open(self, conversation_id: UUID | None) -> UUID:
        """Return `conversation_id` if the store knows it, else the id of a new conversation (AD-16)."""
        ...

    def recent_exchanges(self, conversation_id: UUID, limit: int) -> tuple[Exchange, ...]:
        """The last `limit` messages with reason `answered` and a non-empty question and answer, oldest first."""
        ...

    def save(self, record: TurnRecord) -> None: ...

    def spend_eur(self, start: datetime, end: datetime) -> Decimal:
        """The spend of the messages created in `[start, end)`, from their `cost_eur` (AD-7). A message saved without a
        cost but with tokens counts at the highest configured prices; one without tokens adds nothing."""
        ...


@runtime_checkable
class KnowledgeSource(Protocol):
    def knowledge_for(
        self, question: str, history: tuple[Exchange, ...], *, page_title: str | None = None
    ) -> Knowledge:
        """What fits the question and the history. `page_title`, when given, is the title of the page the visitor is
        reading, as the browser reported it: a source may use it to find that page's sections, or ignore it."""
        ...


@runtime_checkable
class Clock(Protocol):
    def now(self) -> datetime:
        """The current time, timezone-aware in UTC."""
        ...
