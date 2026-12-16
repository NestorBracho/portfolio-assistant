"""Stored page events as the model reads them: labelled notes interleaved with the history by time (AD-16, AD-37).

Each event becomes a `<page_event>` note saying where and when it happened, what happened (the catalog's label) and
the phrase Clio said (the catalog's, never the browser's: NFR25). A note goes at the start of the first visitor message
after it: the question of the first exchange that started at or after it (an event rides on the request whose question
follows it, and never carries a later time than that turn's start), or the turn's question when none did; an exchange
whose time is unknown counts as earlier. The note says it is not the visitor's words, so the model never reads an event
as a question. With no events, the history and the question are returned unchanged.

A trigger (AD-38) becomes a `<page_trigger>` note with the catalog's label, which the model reads in place of the
question the visitor never typed, in this turn and in the history of later ones. The current turn's note also names
the language to answer in, the page's: the note and the label are in English, and a conversation held in the other
language pulled the answer into it.

A question asked from a part of the page (AD-44) gets a `<reading_context>` note before it, built by the server, that
names the language to answer in, the question's (clio-v34): the reading context's labels are English too, and a
Spanish question on a Spanish page came back in English once its fragment was dropped. The whole note is written in
that language: an English note right before a Spanish question pulled the answer into English itself, and one last
line in Spanish did not make up for it (the live runs of PR #122 and PR #126).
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


# The page languages a trigger note can name, as the prompt calls them
LANGUAGE_NAMES = {'es': 'Spanish', 'en': 'English'}
# The reading note's text, all of it in the language it asks for: no English reaches the model beside a Spanish question
READING_NOTES = {
    'es': (
        'Nota del servidor, no del visitante: la pregunta que sigue es sobre la parte de la página que tiene delante.\n'
        'Responde en español, el idioma de la pregunta, desde la primera palabra, y háblale directamente de tú.'
    ),
    'en': (
        "A note from the server, not the visitor's words: the question below is about the part of the page in front of "
        'them.\n'
        'Answer in English, the language of the question, from the first word, and speak to them directly.'
    ),
}


def render_trigger(entry: CatalogEntry, page_language: str | None = None) -> str:
    """A trigger as the model reads it in place of a question (AD-38): a labelled note with the catalog's label, never
    text the browser sent (NFR25). For the current turn, `page_language` adds the language to answer in, the page's,
    whatever language the conversation so far is in; an earlier trigger turn in the history shows without it."""
    language = LANGUAGE_NAMES.get(page_language) if page_language else None
    answer_in = f'Answer in {language}, the language of the page.\n' if language else ''
    return (
        f'<page_trigger id="{escape(entry.id)}">\n'
        f'{escape(entry.label)}.\n'
        'A note of what happened on the page: the visitor typed nothing.\n'
        f'{answer_in}'
        '</page_trigger>'
    )


def render_reading_note(language: str) -> str:
    """The note the server puts right before a question asked from a part of the page (AD-44, clio-v34): it names
    the language to answer in, the question's, one of `READING_NOTES`, and is written in it, so the English labels of
    the reading context do not pull the answer into English, as they did on a Spanish page once the fragment was
    dropped. Never the visitor's text: the section and the fragment stay in the visit's labelled lines."""
    return f'<reading_context>\n{READING_NOTES[language]}\n</reading_context>'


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
