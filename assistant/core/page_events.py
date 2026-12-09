"""Stored page events as the model reads them: labelled notes interleaved with the history by time (AD-16, AD-37).

Each event becomes a `<page_event>` note saying where and when it happened, what happened (the catalog's label) and
the phrase Clio said (the catalog's, never the browser's: NFR25). A note goes at the start of the first visitor message
after it: the question of the first exchange that started at or after it (an event rides on the request whose question
follows it, and never carries a later time than that turn's start), or the turn's question when none did; an exchange
whose time is unknown counts as earlier. The note says it is not the visitor's words, so the model never reads an event
as a question. With no events, the history and the question are returned unchanged.

A trigger (AD-38) becomes a `<page_trigger>` note with the catalog's label, which the model reads in place of the
question the visitor never typed, in this turn and in the history of later ones.
"""

from dataclasses import replace
from datetime import UTC

from assistant.core.catalog import CatalogEntry
from assistant.core.markup import escape
from assistant.core.ports import Exchange, HistoryEvent

NOTE_SEPARATOR = '\n\n'


def render_note(event: HistoryEvent) -> str:
    """One event as a labelled note."""
    at = event.at.astimezone(UTC).isoformat(timespec='seconds')
    return (
        f'<page_event at="{at}" page="{escape(event.path)}">\n'
        f'{escape(event.label)}. You said: "{escape(event.phrase)}"\n'
        "A note of what happened on the page, not the visitor's words.\n"
        '</page_event>'
    )


def render_trigger(entry: CatalogEntry) -> str:
    """A trigger as the model reads it in place of a question (AD-38): a labelled note with the catalog's label, never
    text the browser sent (NFR25). The same note stands for an earlier trigger turn in the history."""
    return (
        f'<page_trigger id="{escape(entry.id)}">\n'
        f'{escape(entry.label)}.\n'
        'A note of what happened on the page: the visitor typed nothing.\n'
        '</page_trigger>'
    )


def with_page_events(
    history: tuple[Exchange, ...], question: str, events: tuple[HistoryEvent, ...]
) -> tuple[tuple[Exchange, ...], str]:
    """The history and the question with each event's note placed before the first visitor message after it."""
    if not events:
        return history, question
    notes: list[list[str]] = [[] for _ in range(len(history) + 1)]
    for event in sorted(events, key=lambda event: event.at):
        position = next(
            (index for index, exchange in enumerate(history) if exchange.at is not None and exchange.at >= event.at),
            len(history),
        )
        notes[position].append(render_note(event))

    def joined(position: int, text: str) -> str:
        return NOTE_SEPARATOR.join((*notes[position], text))

    # Every other field kept: the trigger, the page and the visit label stay with their exchange (AD-39)
    shown = tuple(
        replace(exchange, question=joined(index, exchange.question)) for index, exchange in enumerate(history)
    )
    return shown, joined(len(history), question)
