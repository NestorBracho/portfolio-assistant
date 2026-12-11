"""The in-memory `ConversationStore` an evaluation case runs against (AD-22; story 8.3).

One store per case: it knows one conversation, already holding the case's history as answered exchanges, so the runner
loads that history the way it loads a visitor's (AD-16). It reports a month's spend of zero, so the budget stage lets
a case through as long as `ANTHROPIC_MONTHLY_BUDGET_EUR` is above zero; the kill switch, too, must be on
(`ASSISTANT_ENABLED`). The offline tier needs both, and production's defaults have both. It keeps every `TurnRecord`
in memory: nothing reaches a database. A case brings no page events, so the store keeps none (AD-37). An exchange that
says `minutes_ago` is stored at that many minutes before the store was built, with its page, so the runner labels it
and marks an earlier visit as it would a visitor's (AD-39). `forget` empties the history in memory and remembers it
was called (AD-40). From Epic 16 an exchange marked `memory_offer` says the conversation already holds an offer to
remember the visitor, which `memory_offered` reports as the real store reads it from the stored tool calls (AD-43).
Pure Python: no Django.
"""

import uuid
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import UUID

from assistant.core.ports import Exchange, PageEvent, TurnRecord
from assistant.core.tools import OFFER_MEMORY, Outcome
from assistant.core.turn import Reason


class CaseStore:
    """A store holding one conversation, `conversation_id`, whose history is `history`. Any other id opens a new,
    empty conversation, as the real store does for an unknown one."""

    def __init__(self, history: Iterable = (), now: datetime | None = None):
        self.conversation_id = uuid.uuid4()
        history = tuple(history)
        now = datetime.now(UTC) if now is None else now
        self._history = tuple(
            Exchange(
                question=exchange.question,
                answer=exchange.answer,
                at=None if exchange.minutes_ago is None else now - timedelta(minutes=exchange.minutes_ago),
                page_path=exchange.page_path,
            )
            for exchange in history
        )
        # An exchange whose answer offered to remember the visitor, as the case's history says (AD-43)
        self._offered = any(getattr(exchange, 'memory_offer', False) for exchange in history)
        self._known = {self.conversation_id}
        self.records: list[TurnRecord] = []
        # The conversations `forget` emptied, in order
        self.forgotten: list[UUID] = []

    def open(self, conversation_id: UUID | None) -> UUID:
        if conversation_id in self._known:
            return conversation_id
        opened = uuid.uuid4()
        self._known.add(opened)
        return opened

    def recent_exchanges(self, conversation_id: UUID, limit: int) -> tuple[Exchange, ...]:
        if conversation_id != self.conversation_id or limit < 1:
            return ()
        return self._history[-limit:]

    def save_events(self, conversation_id: UUID, events: tuple[PageEvent, ...]) -> None:
        pass

    def recent_events(self, conversation_id: UUID, limit: int) -> tuple[PageEvent, ...]:
        return ()

    def forget(self, conversation_id: UUID) -> None:
        self.forgotten.append(conversation_id)
        if conversation_id == self.conversation_id:
            # An emptied exchange leaves the history, as the real store's does
            self._history = ()

    def memory_offered(self, conversation_id: UUID) -> bool:
        return conversation_id == self.conversation_id and self._offered

    def save(self, record: TurnRecord) -> None:
        self.records.append(record)
        turn = record.turn
        # Only an answered turn showed the offer's button (AD-43)
        if (
            record.reason == Reason.ANSWERED
            and turn.conversation_id == self.conversation_id
            and any(call.name == OFFER_MEMORY and call.outcome == Outcome.OK for call in turn.tool_calls)
        ):
            self._offered = True

    def spend_eur(self, start: datetime, end: datetime) -> Decimal:
        return Decimal(0)
