"""The `kill_switch` stage: first in the pipeline, it ends the turn before anything is spent (FR12, AD-4).

The flag comes from `ASSISTANT_ENABLED`, read once by `config/settings` when the process starts and passed in by the
wiring (AD-11). A disabled turn ends with a static reply the runner records like any other: the model is never called.
"""

from assistant.core.messages import message_for
from assistant.core.turn import Continue, Reason, Reply, Turn


class KillSwitch:
    """Replies with reason `disabled` when switched off; otherwise passes the turn on unchanged."""

    def __init__(self, enabled: bool):
        self._enabled = enabled

    def __call__(self, turn: Turn) -> Continue | Reply:
        if self._enabled:
            return Continue(turn)
        return Reply(turn, message_for(Reason.DISABLED, turn.page_language), Reason.DISABLED)
