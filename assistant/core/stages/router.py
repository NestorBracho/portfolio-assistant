"""The `router` stage: chooses the model that answers the turn, and why (FR124, FR125, FR134; AD-7, AD-53).

It runs after `input_guardrail`, whose label it reads, and before the stages that spend on the answer; it is the only
writer of `turn.routed_model` and `turn.route`. In order: with the router off (`ROUTER_ENABLED`, read once at startup
and passed in by the wiring, AD-11), `router_off` and the cheap model; when the classifier labelled the question
`complex`, or an earlier message of the conversation was (`turn.complex_before`, AD-16), `complex` and the strong
model, unless the strong model has already answered `max_strong_turns` of the conversation's messages
(`turn.strong_turns_before`), then `strong_limit` and the cheap model; otherwise `simple` and the cheap model. A null
label is simple: the classifier fell open, failed or did not run (FR124). A trigger turn (`turn.trigger`) asks no
question, so it is `simple` and the cheap model even in a complex conversation, and spends none of its strong turns.
The route is fixed
for the turn; `generate` still checks the cap before each call (AD-7). The stage spends nothing and never ends a turn.
Its log line names the route, the model and what decided them, never the question.
"""

import json
import logging
from dataclasses import replace

from assistant.core.turn import COMPLEX, ROUTE_COMPLEX, ROUTE_SIMPLE, ROUTER_OFF, STRONG_LIMIT, Continue, Turn

# AD-53: how many of a conversation's messages the strong model may answer, by default (`ROUTER_MAX_STRONG_TURNS`)
MAX_STRONG_TURNS = 6

logger = logging.getLogger(__name__)


class Router:
    """Writes the turn's model and route; passes the turn on."""

    def __init__(self, enabled: bool, cheap_model: str, strong_model: str, *, max_strong_turns: int = MAX_STRONG_TURNS):
        if max_strong_turns < 1:
            raise ValueError('The strong model must be allowed at least one turn')
        self._enabled = enabled
        self._cheap = cheap_model
        self._strong = strong_model
        self._max_strong_turns = max_strong_turns

    def route(self, turn: Turn) -> tuple[str, str]:
        """The turn's route and model."""
        if not self._enabled:
            return ROUTER_OFF, self._cheap
        if turn.trigger is not None:
            return ROUTE_SIMPLE, self._cheap
        if turn.guard_complexity == COMPLEX or turn.complex_before:
            if turn.strong_turns_before >= self._max_strong_turns:
                return STRONG_LIMIT, self._cheap
            return ROUTE_COMPLEX, self._strong
        return ROUTE_SIMPLE, self._cheap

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
                    'complex_before': turn.complex_before,
                    'strong_turns_before': turn.strong_turns_before,
                    'conversation_id': str(turn.conversation_id),
                    'message_id': str(turn.message_id),
                }
            )
        )
        return Continue(turn)
