"""The `budget` stage: the only writer of `turn.month_spend_eur`, and the end of the turn once the cap is reached
(FR11, ADR 2, AD-4, AD-7).

The month is the UTC calendar month of `turn.started_at`, the runner's clock, and its spend is read from the messages
through `ConversationStore`: there is no other record of spend. The cap comes from `ANTHROPIC_MONTHLY_BUDGET_EUR`, read
once by `config/settings` when the process starts and passed in by the wiring (AD-11). At or above the cap the turn ends
with a static reply the runner records like any other: knowledge is not looked up, no cache is read and the model is
never called. From phase 6 the reply is one of the catalog's `budget_reached` variants, picked from the message id
(AD-4, AD-54), and `router` reads the spend written here for the cap's first step (FR129). The cap is soft: concurrent
turns, and the one turn that starts just under it, can overshoot it by a few turns' cost; the Anthropic Console limit
(story 2.6) is the backstop.
"""

from dataclasses import replace
from datetime import UTC, datetime
from decimal import Decimal

from assistant.core.messages import message_for
from assistant.core.ports import ConversationStore
from assistant.core.turn import Continue, Reason, Reply, Turn


def month_bounds(at: datetime) -> tuple[datetime, datetime]:
    """The UTC calendar month holding `at`, as `[first day 00:00 UTC, first day of the next month 00:00 UTC)`."""
    if at.tzinfo is None:
        raise ValueError('The turn must start at a timezone-aware time')
    start = at.astimezone(UTC).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    if start.month == 12:
        return start, start.replace(year=start.year + 1, month=1)
    return start, start.replace(month=start.month + 1)


class Budget:
    """Writes the month's spend to the turn, and replies with reason `budget_reached` once it is at or above the cap."""

    def __init__(self, store: ConversationStore, cap_eur: Decimal):
        self._store = store
        self._cap_eur = cap_eur

    def __call__(self, turn: Turn) -> Continue | Reply:
        spend = self._store.spend_eur(*month_bounds(turn.started_at))
        turn = replace(turn, month_spend_eur=spend)
        if spend >= self._cap_eur:
            return Reply(
                turn, message_for(Reason.BUDGET_REACHED, turn.page_language, turn.message_id.int), Reason.BUDGET_REACHED
            )
        return Continue(turn)
