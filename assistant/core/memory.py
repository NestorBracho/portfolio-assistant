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
and for the server's offer, never consent: nothing on the server turns memory on or stores it. `asks_to_be_remembered`
says whether the current question asks to be remembered, from a short folded phrase list in both languages; a phrase
with a negation, or "do you" or "did you", among the few words before it in its clause does not count. A false
positive only lifts the once-per-conversation limit of the offer, never memory itself.

The server, not the model, decides when the offer shows (`offer_memory_now`; sprint change proposal of 2026-12-11):
six pending runs never got the model to call a tool for it on its own. On an answered turn to a visitor's question,
with memory `off`, the offer shows when the visitor asks to be remembered, or with the second answered question of a
conversation that holds no earlier offer. Its line is the catalog's `memory-offer-line`, in the page language.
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
    'do not forget me',
    'keep a file on me',
    'open a file on me',
)
# A phrase with one of these among the words just before it, in the same clause, is negated ("I don't want you to
# remember me", "No necesitas acordarte de mí"); so is any word ending in "n't"
NEGATION_WORDS = frozenset(
    {
        'no',
        'not',
        'dont',
        'never',
        'cant',
        'cannot',
        'wont',
        'doesnt',
        'didnt',
        'shouldnt',
        'nunca',
        'jamas',
        'tampoco',
        'ni',
        'sin',
    }
)
NEGATION_WINDOW = 4
# A phrase with one of these among the window's words before it, in its clause, asks a question, not a favour ("Do
# you still remember me?")
QUESTION_OPENERS = (('do', 'you'), ('did', 'you'))
# Phrases match across any whitespace, a line break included
_REMEMBER = re.compile(
    r'\b(?:' + '|'.join(r'\s'.join(map(re.escape, phrase.split(' '))) for phrase in REMEMBER_PHRASES) + r')\b'
)
_WORD = re.compile(r"[a-z0-9']+")
# Where a clause ends: the window never looks past one ("No, don't forget me!")
_CLAUSE_END = re.compile(r'[.!?\u00a1\u00bf,;:\n]')
_APOSTROPHES = str.maketrans({'\u2018': "'", '\u2019': "'", '\u02bc': "'"})


def _negated_or_asked(before: str) -> bool:
    """Whether the folded text before a phrase, from the start of its clause, negates it or makes it a question."""
    window = _WORD.findall(_CLAUSE_END.split(before)[-1])[-NEGATION_WINDOW:]
    if any(word in NEGATION_WORDS or word.endswith("n't") for word in window):
        return True
    return any(pair in QUESTION_OPENERS for pair in zip(window, window[1:], strict=False))


def _collapse(text: str) -> str:
    """Each run of whitespace as one space, or as one line break when it holds one, so a line break still ends a
    clause."""
    return re.sub(r'\s+', lambda run: '\n' if '\n' in run.group() or '\r' in run.group() else ' ', text).strip()


def asks_to_be_remembered(question: str) -> bool:
    """Whether `question` asks Clio to remember the visitor, by the folded phrase list (AD-43). A phrase does not
    count when one of the `NEGATION_WINDOW` words before it, in its clause (ended by `. ! ? ¡ ¿ , ; :` or a line
    break), is a negation (`NEGATION_WORDS` or a word ending in "n't"), or when "do you" or "did you" is among those
    words. Pure; an empty question (a trigger turn) never asks."""
    folded = _collapse(fold(question.translate(_APOSTROPHES)))
    return any(not _negated_or_asked(folded[: match.start()]) for match in _REMEMBER.finditer(folded))


# The catalog entry that holds the offer's line, one per language (AD-37, AD-43)
MEMORY_OFFER_LINE_ID = 'memory-offer-line'


def offer_memory_now(
    question: str,
    memory: str | None,
    *,
    offered: bool,
    history: tuple[Exchange, ...],
    trigger: object | None = None,
    answered: bool,
    forgotten: bool = False,
) -> bool:
    """Whether this turn shows the offer to remember the visitor (FR82, FR83, AD-43), decided by the server, never by
    the model. Only an answered turn to a visitor's own question (no trigger) that did not forget the conversation, with
    memory `off` (never `on`, `declined` or not reported). Then a question that asks to be remembered always offers,
    earlier offer or not; otherwise the turn offers when the conversation holds no earlier offer and already holds an
    answered visitor question: the offer comes with the second answered question. Pure."""
    if not answered or forgotten or trigger is not None or memory != MEMORY_OFF:
        return False
    if asks_to_be_remembered(question):
        return True
    if offered:
        return False
    return any(exchange.trigger is None and exchange.answer.strip() for exchange in history)
