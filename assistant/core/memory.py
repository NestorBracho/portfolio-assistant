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
"""

from dataclasses import replace
from datetime import UTC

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
