"""The `input_guardrail` stage: after `budget` and before `knowledge`, it ends an attack or an off-topic question before
the model and drops a page field that carries an attack (FR93, FR95-FR97, NFR30-NFR32; AD-3, AD-4, AD-7, AD-17, AD-45).

Two layers, in order. The named patterns of `core/guardrails/patterns` (story 17.2) come first: a hit on the question
ends the turn with `Reply`, reason `injection`, and the catalog's text, without knowledge, a classifier or a model
call; a hit on a page field (the page title, and from story 16.7 the section and the fragment) drops that field, never
the turn. The classifier (story 17.3), through the `InputClassifier` port, judges what the patterns let through: one
call on the question and the page fields still kept. `injection` and `off_topic` end the turn with their own reason and
text, `pass` continues, and `drop` removes page fields as the patterns do. On a trigger turn there is no question: the
classifier is called only when the turn carries a page field (a trigger carries only the page title, AD-38), for `drop`
alone, and its verdict is ignored. Page events are catalog ids and are never read.

Before the call the month's spend plus the turn's own is checked against the cap, and past it the turn ends with
`budget_reached` and the catalog's variant for the message id, in the page language, as `budget` ends it (AD-7, AD-54).
The call's `Usage` joins `guard_usages`, which the store sums into `cost_eur` and `generate` into its cap checks
(AD-15). The classifier fails open (NFR32): a timeout, an error, a `max_tokens` cut or output that fails the schema (the
adapter's `failure`), or any exception it raises, lets the turn pass with `guard_fell_open` set.
A `refusal` arrives from the adapter as `injection`. A caller that composes no classifier gets the patterns alone.

The stage is the only writer of `guard_verdict`, `guard_check` (`pattern:<name>`, or `classifier` when the classifier
decided the verdict or a drop), `guard_fell_open`, `guard_usages`, `dropped_fields`, `question_language` and
`guard_complexity`, and the only reader of the page fields as sent (`page_title`, `page_section`, `page_fragment`)
besides `Turn` itself.
`question_language` is the classifier's when it names one, else the pure heuristic's, else None. The reply is in the
question's language when known, else in the page's, and its variant is picked from the message id, never at random,
so a message always shows the same one. `guard_complexity` (phase 6, FR124) is the classifier's `simple` or `complex`
for a question that passes, and None on a trigger turn, a block, a fall-open and a pattern hit. A hit, a drop, a
fall-open or a classifier call writes one JSON log line with the verdict, the check, the dropped fields, the
complexity, the failure's kind, the call's time in milliseconds, the guardrail's version and the ids: never the text
judged (NFR33).
"""

import json
import logging
import time
from collections.abc import Callable, Iterable
from dataclasses import replace
from decimal import Decimal

from assistant.core.guardrails.language import question_language
from assistant.core.guardrails.patterns import match
from assistant.core.messages import message_for
from assistant.core.ports import Classification, InputClassifier
from assistant.core.pricing import Prices, priced_eur
from assistant.core.turn import (
    COMPLEXITIES,
    FRAGMENT,
    GUARD_PASS,
    PAGE_TITLE,
    SECTION,
    Continue,
    Reason,
    Reply,
    Turn,
)

PATTERN_CHECK = 'pattern:'
CLASSIFIER_CHECK = 'classifier'
# A failure the classifier itself raised, rather than returned
RAISED = 'error'
# The verdicts that end the turn, with the reason they end it with
_ENDING = {str(Reason.INJECTION): Reason.INJECTION, str(Reason.OFF_TOPIC): Reason.OFF_TOPIC}
_LANGUAGES = ('es', 'en')

logger = logging.getLogger(__name__)


def _sent_page_fields(turn: Turn) -> dict[str, str]:
    """The page fields the browser sent, by the name a message records and the classifier's labels, in that order;
    those not given left out. The stage judges them as sent: every other consumer reads `turn.page_fields()`."""
    values = {PAGE_TITLE: turn.page_title, SECTION: turn.page_section, FRAGMENT: turn.page_fragment}
    return {name: value for name, value in values.items() if value}


class InputGuardrail:
    """Judges the question and the page fields with the patterns, then with the classifier when one is given. `tags` are
    the prompt template's tags, as `patterns.markup_tags` reads them; `prices` and `cap_eur` check the cap before the
    classifier's call (both or neither)."""

    def __init__(
        self,
        tags: Iterable[str],
        classifier: InputClassifier | None = None,
        *,
        prices: Prices | None = None,
        cap_eur: Decimal | None = None,
        monotonic: Callable[[], float] = time.monotonic,
    ):
        if cap_eur is not None and prices is None:
            raise ValueError('A spending cap needs the prices to count the turn against it')
        self._tags = frozenset(tags)
        self._classifier = classifier
        self._prices = prices
        self._cap_eur = cap_eur
        self._monotonic = monotonic

    def __call__(self, turn: Turn) -> Continue | Reply:
        sent = _sent_page_fields(turn)
        dropped: tuple[str, ...] = ()
        check = None
        for name, value in sent.items():
            field_hit = match(value, self._tags)
            if field_hit is not None:
                dropped = (*dropped, name)
                # The first field's check names the turn's, as a single check is recorded
                check = check or PATTERN_CHECK + field_hit
        question_hit = match(turn.question, self._tags) if turn.question else None
        turn = replace(
            turn,
            guard_verdict=GUARD_PASS if question_hit is None else str(Reason.INJECTION),
            guard_check=check if question_hit is None else PATTERN_CHECK + question_hit,
            guard_fell_open=False,
            guard_usages=(),
            dropped_fields=dropped,
            question_language=question_language(turn.question),
            guard_complexity=None,
        )
        if question_hit is not None:
            self._log(turn)
            return self._reply(turn, Reason.INJECTION)

        drop_only = turn.trigger is not None or not turn.question.strip()
        fields = {name: value for name, value in sent.items() if name not in dropped}
        if self._classifier is None or (drop_only and not fields):
            if check is not None:
                self._log(turn)
            return Continue(turn)
        if self._over_cap(turn):
            # Past the cap no call is made, as `budget` and `generate` refuse theirs (AD-7)
            if turn.guard_check is not None:
                self._log(turn)
            return Reply(
                turn, message_for(Reason.BUDGET_REACHED, turn.page_language, turn.message_id.int), Reason.BUDGET_REACHED
            )
        return self._classify(turn, fields, drop_only)

    def _classify(self, turn: Turn, fields: dict[str, str], drop_only: bool) -> Continue | Reply:
        started = self._monotonic()
        try:
            classification = self._classifier.classify('' if drop_only else turn.question, fields)
        except Exception:  # The input stage fails open, whatever the classifier does (NFR32)
            classification = Classification(verdict=None, failure=RAISED)
        if not isinstance(classification, Classification):
            classification = Classification(verdict=None, failure='schema')
        elapsed_ms = round((self._monotonic() - started) * 1000)
        usages = () if classification.usage is None else (classification.usage,)
        failure = classification.failure
        if failure is None and classification.verdict not in (GUARD_PASS, *_ENDING):
            failure = 'schema'
        if failure is not None:
            turn = replace(turn, guard_fell_open=True, guard_usages=usages)
            self._log(turn, failure=failure, classifier_ms=elapsed_ms)
            return Continue(turn)

        drop = tuple(name for name in classification.drop if name in fields)
        # Only a language the catalog has; anything else leaves the heuristic's
        language = classification.language if classification.language in _LANGUAGES else None
        verdict = GUARD_PASS if drop_only else classification.verdict
        # Only a question that passes is labelled, and only with a label the core knows (FR124)
        labelled = not drop_only and verdict == GUARD_PASS and classification.complexity in COMPLEXITIES
        check = turn.guard_check
        if drop or verdict != GUARD_PASS:
            check = CLASSIFIER_CHECK
        turn = replace(
            turn,
            guard_verdict=verdict,
            guard_check=check,
            guard_usages=usages,
            dropped_fields=(*turn.dropped_fields, *drop),
            # A trigger turn has no question whose language the classifier could name
            question_language=turn.question_language if drop_only else language or turn.question_language,
            guard_complexity=classification.complexity if labelled else None,
        )
        self._log(turn, classifier_ms=elapsed_ms)
        if verdict in _ENDING:
            return self._reply(turn, _ENDING[verdict])
        return Continue(turn)

    def _over_cap(self, turn: Turn) -> bool:
        if self._cap_eur is None:
            return False
        spent = sum((priced_eur(usage, self._prices) for usage in turn.guard_usages), Decimal(0))
        return (turn.month_spend_eur or Decimal(0)) + spent >= self._cap_eur

    @staticmethod
    def _reply(turn: Turn, reason: Reason) -> Reply:
        language = turn.question_language or turn.page_language
        return Reply(turn, message_for(reason, language, turn.message_id.int), reason)

    @staticmethod
    def _log(turn: Turn, *, failure: str | None = None, classifier_ms: int | None = None) -> None:
        # Names, kinds, times and ids only: never the question or a page field (NFR33)
        logger.info(
            json.dumps(
                {
                    'event': 'input_guardrail',
                    'verdict': turn.guard_verdict,
                    'check': turn.guard_check,
                    'dropped_fields': list(turn.dropped_fields),
                    'fell_open': turn.guard_fell_open,
                    'complexity': turn.guard_complexity,
                    'failure': failure,
                    'classifier_ms': classifier_ms,
                    # Written by the runner before the first stage (AD-8)
                    'guard_version': turn.guard_version,
                    'conversation_id': str(turn.conversation_id),
                    'message_id': str(turn.message_id),
                }
            )
        )
