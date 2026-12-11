"""The `knowledge` stage: the only writer of `turn.knowledge` (FR3, AD-17).

Knowledge reaches the model only through this stage, which asks a `KnowledgeSource` for what fits the question and
the history. In phase 1 the source is the log, whatever the question; retrieval replaces it in phase 2 behind the same
port.

A trigger turn (AD-38) has no question: the source is asked with the trigger's label and the page's path, so what it
finds is about the page the visitor is on (the page's title, when given, already reaches the source).
"""

from dataclasses import replace

from assistant.core.ports import KnowledgeSource
from assistant.core.turn import Continue, Turn


class LookUpKnowledge:
    """Writes `turn.knowledge` from the source and changes nothing else. A source error propagates to the runner."""

    def __init__(self, source: KnowledgeSource):
        self._source = source

    def __call__(self, turn: Turn) -> Continue:
        # The page title as every consumer reads it: without it when the input guardrail dropped it (AD-45)
        knowledge = self._source.knowledge_for(_asked(turn), turn.history, page_title=turn.page_fields().title)
        return Continue(replace(turn, knowledge=knowledge))


def _asked(turn: Turn) -> str:
    """What the source is asked: the question, or for a trigger turn its label and the page's path."""
    if turn.trigger is None:
        return turn.question
    return '\n'.join(part for part in (turn.trigger.label, turn.page_path) if part)
