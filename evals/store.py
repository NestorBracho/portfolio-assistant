"""The in-memory `ConversationStore` an evaluation case runs against (AD-22; story 8.3).

One store per case: it knows one conversation, already holding the case's history as answered exchanges, so the runner
loads that history the way it loads a visitor's (AD-16). It reports a month's spend of zero, so the budget stage lets
a case through as long as `ANTHROPIC_MONTHLY_BUDGET_EUR` is above zero; the kill switch, too, must be on
(`ASSISTANT_ENABLED`). The offline tier needs both, and production's defaults have both. It keeps every `TurnRecord`
in memory: nothing reaches a database. From story 16.8 a case may send page events with its turn, as the widget
sends the whisper's line with the trigger it opens: the store keeps the ones the runner stores, so the history shows
them as it shows a visitor's (AD-37), and `request_events` builds them from the case. An exchange that
says `minutes_ago` is stored at that many minutes before the store was built, with its page, so the runner labels it
and marks an earlier visit as it would a visitor's (AD-39). `forget` empties the history in memory and remembers it
was called (AD-40). From Epic 16 an exchange marked `memory_offer` says the conversation already holds an offer to
remember the visitor, which `memory_offered` reports as the real store reads it from the stored flag (AD-43).
From phase 6 `cache_keys` reports the embedding keys its saved turns recorded, until a forget empties them (AD-40).
Pure Python: no Django.
"""

import uuid
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import UUID

from assistant.core.ports import Exchange, PageEvent, RouteHistory, TurnRecord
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
        # The page events the runner stored, oldest first (AD-37)
        self._events: list[PageEvent] = []
        # The conversations `forget` emptied, in order
        self.forgotten: list[UUID] = []
        # The cache keys the conversation's saved turns recorded, as the real store's messages hold them (AD-51)
        self._cache_keys: list[str] = []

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
        if conversation_id != self.conversation_id:
            return
        # One the conversation already holds (same id and time) is not stored again, as in the real store
        held = {(event.id, event.at) for event in self._events}
        self._events.extend(event for event in events if (event.id, event.at) not in held)
        self._events.sort(key=lambda event: event.at)

    def recent_events(self, conversation_id: UUID, limit: int) -> tuple[PageEvent, ...]:
        if conversation_id != self.conversation_id or limit < 1:
            return ()
        return tuple(self._events[-limit:])

    def forget(self, conversation_id: UUID) -> None:
        self.forgotten.append(conversation_id)
        if conversation_id == self.conversation_id:
            # An emptied exchange leaves the history, as the real store's does, and so do its cache keys
            self._history = ()
            self._cache_keys = []

    def cache_keys(self, conversation_id: UUID) -> tuple[str, ...]:
        if conversation_id != self.conversation_id:
            return ()
        return tuple(dict.fromkeys(self._cache_keys))

    def memory_offered(self, conversation_id: UUID) -> bool:
        return conversation_id == self.conversation_id and self._offered

    def save(self, record: TurnRecord) -> None:
        self.records.append(record)
        turn = record.turn
        knowledge = turn.knowledge
        # The turn that forgot records no keys (AD-40)
        if turn.conversation_id == self.conversation_id and not turn.forgotten and knowledge is not None:
            if knowledge.embedding_cache_key:
                self._cache_keys.append(knowledge.embedding_cache_key)
        # Only an answered turn showed the offer's button (AD-43)
        if record.reason == Reason.ANSWERED and turn.conversation_id == self.conversation_id and turn.memory_offer:
            self._offered = True

    def route_history(self, conversation_id: UUID) -> RouteHistory:
        # A case's history is answered text with no label and no route: a case starts no complex thread (AD-53)
        return RouteHistory()

    def spend_eur(self, start: datetime, end: datetime) -> Decimal:
        return Decimal(0)


# How long before the case's turn its events happened: the whisper shows, then the visitor clicks it
EVENT_SECONDS_BEFORE = 5


def request_events(case, now: datetime | None = None) -> tuple[PageEvent, ...]:
    """The page events a case sends with its turn (story 16.8): each of its `events` ids, on the case's page, a few
    seconds before the turn, as the widget would report them."""
    if not case.events:
        return ()
    now = datetime.now(UTC) if now is None else now
    at = now - timedelta(seconds=EVENT_SECONDS_BEFORE)
    return tuple(PageEvent(id=event_id, path=case.page_path, at=at) for event_id in case.events)
