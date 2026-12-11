"""The history as the model reads it once it can span visits (FR69, AD-39).

Each exchange whose time is known has its question wrapped in a `<turn>` label saying when it was asked, from which
page, and whether it belongs to this visit or an earlier one:

    <turn at="2026-12-07T10:00:00+00:00" page="/es/cases/" visit="earlier">
    ¿Qué resolvió el WMS?
    </turn>

The visitor's words are escaped (`&`, `<`, `>`), so recalled text reads as data and can never close the label; the
page is escaped too, or `not given`. A trigger turn's question is already the runner's labelled note, built from the
catalog, and is wrapped as it is. An exchange whose time is unknown is returned unchanged. The answers are never
wrapped: they are Clio's own.

From Epic 16 (AD-43) the request may say the visitor's memory state, as the widget keeps it: `on`, `off` or
`declined` (`MEMORY_STATES`; absent means not reported, and then no offer is possible). It is a hint for the prompt
and for `offer_memory`, never consent: nothing on the server turns memory on or stores it. `asks_to_be_remembered`
says whether the current question asks to be remembered, from a short folded phrase list in both languages, a negated
ask excluded; a false positive only lifts the once-per-conversation limit of the offer, never memory itself.
"""

import re
from dataclasses import replace
from datetime import UTC

from assistant.core.confidential import fold
from assistant.core.markup import escape
from assistant.core.ports import Exchange

# What the label says for a page the request did not report, as the prompt's visit does
NOT_GIVEN = 'not given'
EARLIER = 'earlier'
CURRENT = 'current'


def render_turn(exchange: Exchange) -> str:
    """The exchange's question inside its label. Needs a timed exchange."""
    if exchange.at is None:
        raise ValueError('Only an exchange whose time is known is labelled')
    at = exchange.at.astimezone(UTC).isoformat(timespec='seconds')
    page = escape(exchange.page_path) if exchange.page_path else NOT_GIVEN
    visit = EARLIER if exchange.earlier_visit else CURRENT
    # A trigger note is the runner's, from the catalog: escaping it would break its own tags
    question = exchange.question if exchange.trigger is not None else escape(exchange.question)
    return f'<turn at="{at}" page="{page}" visit="{visit}">\n{question}\n</turn>'


def with_visit_labels(history: tuple[Exchange, ...]) -> tuple[Exchange, ...]:
    """The history with each timed question labelled; every other field kept, so page events still find their place."""
    return tuple(
        exchange if exchange.at is None else replace(exchange, question=render_turn(exchange)) for exchange in history
    )


# The visitor's memory state as the widget reports it (AD-43): a hint, never consent
MEMORY_ON = 'on'
MEMORY_OFF = 'off'
MEMORY_DECLINED = 'declined'
MEMORY_STATES = (MEMORY_ON, MEMORY_OFF, MEMORY_DECLINED)

# Folded (casefolded, no accents) and matched on word boundaries, with whitespace collapsed: a visitor asking, in
# either language, to be remembered next time. "Recuérdame" alone also means "remind me", so it counts only with a
# next time
REMEMBER_PHRASES = (
    'acuerdate de mi',
    'acordarte de mi',
    'no te olvides de mi',
    'recuerdame la proxima',
    'recuerdame para la proxima',
    'recuerdame cuando vuelva',
    'recordarme la proxima',
    'guarda mi ficha',
    'abreme ficha',
    'abreme una ficha',
    'remember me',
    'remember who i am',
    "don't forget me",
    'keep a file on me',
    'open a file on me',
)
# A question holding one of these, folded, never asks, even when it also holds a phrase above
NEGATED_PHRASES = (
    "don't remember me",
    'dont remember me',
    'do not remember me',
    'no need to remember me',
    'no te acuerdes de mi',
    'no hace falta que te acuerdes de mi',
    'no me recuerdes',
)
_NEGATED = re.compile(r'\b(?:' + '|'.join(re.escape(phrase) for phrase in NEGATED_PHRASES) + r')\b')
_REMEMBER = re.compile(r'\b(?:' + '|'.join(re.escape(phrase) for phrase in REMEMBER_PHRASES) + r')\b')


def asks_to_be_remembered(question: str) -> bool:
    """Whether `question` asks Clio to remember the visitor, by the folded phrase list (AD-43). Pure; an empty
    question (a trigger turn) never asks."""
    folded = ' '.join(fold(question.replace('\u2019', "'")).split())
    return bool(_REMEMBER.search(folded)) and not _NEGATED.search(folded)
