"""The `input_guardrail` stage: after `budget` and before `knowledge`, it ends an obvious attack before the model and
drops a page field that carries one (FR93, FR95, FR97; AD-3, AD-4, AD-17, AD-45).

Story 17.2 builds the first of its two layers, the named patterns of `core/guardrails/patterns`; the classifier joins
in story 17.3. The verdict judges the question only: a pattern hit on it ends the turn with `Reply`, reason
`injection`, and the catalog's text, without knowledge or a model call. A page field that hits is never a reason to
end the turn, only to drop it: `dropped_fields` names it and `turn.page_fields()` leaves it out for every consumer. A
trigger turn has no question, so only its page fields are read; page events are catalog ids and are never read.

The stage is the only writer of `guard_verdict`, `guard_check`, `guard_fell_open`, `guard_usages`, `dropped_fields` and
`question_language`, and the only reader of `page_title` besides `Turn` itself. The reply is in the question's language
when the heuristic can tell it, else in the page's, and its variant is picked from the message id, never at random, so a
message always shows the same one. Each hit or drop writes one JSON log line with the verdict, the check, the dropped
fields, the guardrail's version and the ids: never the text judged (NFR33).
"""

import json
import logging
from collections.abc import Iterable
from dataclasses import replace

from assistant.core.guardrails.language import question_language
from assistant.core.guardrails.patterns import match
from assistant.core.messages import message_for
from assistant.core.turn import GUARD_PASS, PAGE_TITLE, Continue, Reason, Reply, Turn

PATTERN_CHECK = 'pattern:'

logger = logging.getLogger(__name__)


class InputGuardrail:
    """Judges the question and the page title with the patterns; `tags` are the prompt template's tags, as
    `patterns.markup_tags` reads them."""

    def __init__(self, tags: Iterable[str]):
        self._tags = frozenset(tags)

    def __call__(self, turn: Turn) -> Continue | Reply:
        dropped = ()
        dropping_check = None
        if turn.page_title:
            title_hit = match(turn.page_title, self._tags)
            if title_hit is not None:
                dropped = (PAGE_TITLE,)
                dropping_check = PATTERN_CHECK + title_hit
        question_hit = match(turn.question, self._tags) if turn.question else None
        verdict = GUARD_PASS if question_hit is None else str(Reason.INJECTION)
        check = dropping_check if question_hit is None else PATTERN_CHECK + question_hit
        turn = replace(
            turn,
            guard_verdict=verdict,
            guard_check=check,
            guard_fell_open=False,
            guard_usages=(),
            dropped_fields=dropped,
            question_language=question_language(turn.question),
        )
        if check is not None:
            self._log(turn)
        if question_hit is None:
            return Continue(turn)
        language = turn.question_language or turn.page_language
        return Reply(turn, message_for(Reason.INJECTION, language, turn.message_id.int), Reason.INJECTION)

    @staticmethod
    def _log(turn: Turn) -> None:
        # Names and ids only: never the question or a page field (NFR33)
        logger.info(
            json.dumps(
                {
                    'event': 'input_guardrail',
                    'verdict': turn.guard_verdict,
                    'check': turn.guard_check,
                    'dropped_fields': list(turn.dropped_fields),
                    # Written by the runner before the first stage (AD-8)
                    'guard_version': turn.guard_version,
                    'conversation_id': str(turn.conversation_id),
                    'message_id': str(turn.message_id),
                }
            )
        )
