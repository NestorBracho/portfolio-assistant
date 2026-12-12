"""The `output_guardrail` stage: after `generate`, it withholds a whole answer that names a confidential term (FR100,
NFR32, NFR33; AD-3, AD-4, AD-24, AD-46).

It runs the core's one matcher (`confidential.find`: case and accents ignored, on word boundaries) over `turn.answer`
with the terms of `CONFIDENTIAL_TERMS`, given at wiring time. A match ends the turn with `Reply`, reason `withheld`,
and the catalog's text, never a masked copy of the answer: half an answer around a hidden word would still point at
it. The stage writes no turn field; the message's check, `confidential_term`, is derived from the reason when the
turn is recorded (`TurnRecord.guard_check`), and never names the term.

What the turn reports and stores comes from the reply: its text only, with no citations, navigation, absence line or
memory offer, and the model's answer is never written to the message, a log line or the response. Tool calls stay
recorded and their effects stand (a lead created, a conversation forgotten). The reply is in the question's language
when the input guardrail could tell it, else in the page's, and its variant is picked from the message id.

The stage is pure code and makes no external call: an exception in it is a real failure, so the runner records the
turn as `error` and no answer is sent (AD-5). It runs on every turn that reaches it, trigger turns included. Each
withheld turn writes one JSON log line with the check and the ids: never the answer or a term.
"""

import json
import logging
from collections.abc import Iterable

from assistant.core.confidential import find
from assistant.core.messages import message_for
from assistant.core.ports import CONFIDENTIAL_TERM_CHECK
from assistant.core.turn import Continue, Reason, Reply, Turn

logger = logging.getLogger(__name__)


class OutputGuardrail:
    """Withholds an answer that holds any of `terms`; with no terms it lets every answer through."""

    def __init__(self, terms: Iterable[str]):
        self._terms = tuple(terms)

    def __call__(self, turn: Turn) -> Continue | Reply:
        if not turn.answer or not find(turn.answer, self._terms):
            return Continue(turn)
        self._log(turn)
        language = turn.question_language or turn.page_language
        return Reply(turn, message_for(Reason.WITHHELD, language, turn.message_id.int), Reason.WITHHELD)

    @staticmethod
    def _log(turn: Turn) -> None:
        # Names and ids only: never the answer or the term it held (NFR33)
        logger.info(
            json.dumps(
                {
                    'event': 'output_guardrail',
                    'reason': str(Reason.WITHHELD),
                    'check': CONFIDENTIAL_TERM_CHECK,
                    'guard_version': turn.guard_version,
                    'conversation_id': str(turn.conversation_id),
                    'message_id': str(turn.message_id),
                }
            )
        )
