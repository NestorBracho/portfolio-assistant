"""The `router` stage: chooses the model that answers the turn, and why (FR124, FR125, FR129, FR134; AD-7, AD-53,
AD-54).

It runs after `input_guardrail`, whose label it reads, and before the stages that spend on the answer; it is the only
writer of `turn.routed_model` and `turn.route`. In order: past the cap's first step, when the month's spend that
`budget` wrote to the turn (`turn.month_spend_eur`) is at or past `degrade_share` of the cap (`BUDGET_DEGRADE_SHARE` of
`ANTHROPIC_MONTHLY_BUDGET_EUR`), `capped` and the cheap model, whatever the switch, so the step shows with the router
off; with the router off (`ROUTER_ENABLED`), `router_off` and the cheap model; when the classifier labelled the
question `complex`, or an earlier message of the conversation was (`turn.complex_before`, AD-16), `complex` and the
strong model, unless the strong model has already answered `max_strong_turns` of the conversation's messages
(`turn.strong_turns_before`), then `strong_limit` and the cheap model; otherwise `simple` and the cheap model. All the
settings are read once at startup and passed in by the wiring (AD-11). A null label is simple: the classifier fell
open, failed or did not run (FR124). A trigger turn (`turn.trigger`) asks no question, so it is `simple` and the cheap
model even in a complex conversation, and spends none of its strong turns.

The cap itself is `budget`'s: a turn at it never reaches the router (AD-54). The first step reads the month's spend
only, not the turn's own classifier call: `generate` still checks the cap, with that call, before each of its own. The
route is fixed for the turn (AD-7). The stage spends nothing and never ends a turn. Its log line names the route, the
model, the month's spend and what decided them, never the question.
"""

import json
import logging
from dataclasses import replace
from decimal import Decimal

from assistant.core.turn import (
    CAPPED,
    COMPLEX,
    ROUTE_COMPLEX,
    ROUTE_SIMPLE,
    ROUTER_OFF,
    STRONG_LIMIT,
    Continue,
    Turn,
)

# AD-53: how many of a conversation's messages the strong model may answer, by default (`ROUTER_MAX_STRONG_TURNS`)
MAX_STRONG_TURNS = 6
# AD-54: the share of the cap past which every turn goes to the cheap model, by default (`BUDGET_DEGRADE_SHARE`)
DEGRADE_SHARE = Decimal('0.8')

logger = logging.getLogger(__name__)


class Router:
    """Writes the turn's model and route; passes the turn on."""

    def __init__(
        self,
        enabled: bool,
        cheap_model: str,
        strong_model: str,
        *,
        max_strong_turns: int = MAX_STRONG_TURNS,
        cap_eur: Decimal | None = None,
        degrade_share: Decimal = DEGRADE_SHARE,
    ):
        if max_strong_turns < 1:
            raise ValueError('The strong model must be allowed at least one turn')
        if not degrade_share.is_finite() or not 0 < degrade_share < 1:
            raise ValueError('The share of the cap must be strictly between 0 and 1')
        self._enabled = enabled
        self._cheap = cheap_model
        self._strong = strong_model
        self._max_strong_turns = max_strong_turns
        # Without a cap there is no first step: a caller that composes no budget
        self._degrade_from = None if cap_eur is None else cap_eur * degrade_share

    def route(self, turn: Turn) -> tuple[str, str]:
        """The turn's route and model."""
        if self._capped(turn):
            return CAPPED, self._cheap
        if not self._enabled:
            return ROUTER_OFF, self._cheap
        if turn.trigger is not None:
            return ROUTE_SIMPLE, self._cheap
        if turn.guard_complexity == COMPLEX or turn.complex_before:
            if turn.strong_turns_before >= self._max_strong_turns:
                return STRONG_LIMIT, self._cheap
            return ROUTE_COMPLEX, self._strong
        return ROUTE_SIMPLE, self._cheap

    def _capped(self, turn: Turn) -> bool:
        # An unknown spend is no step: `budget` did not run
        return (
            self._degrade_from is not None
            and turn.month_spend_eur is not None
            and (turn.month_spend_eur >= self._degrade_from)
        )

    def __call__(self, turn: Turn) -> Continue:
        route, model = self.route(turn)
        turn = replace(turn, route=route, routed_model=model)
        logger.info(
            json.dumps(
                {
                    'event': 'route',
                    'route': route,
                    'model': model,
                    'complexity': turn.guard_complexity,
                    'month_spend_eur': None if turn.month_spend_eur is None else str(turn.month_spend_eur),
                    'complex_before': turn.complex_before,
                    'strong_turns_before': turn.strong_turns_before,
                    'conversation_id': str(turn.conversation_id),
                    'message_id': str(turn.message_id),
                }
            )
        )
        return Continue(turn)
