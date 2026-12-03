"""The `knowledge` stage: the only writer of `turn.knowledge` (FR3, AD-17).

Knowledge reaches the model only through this stage, which asks a `KnowledgeSource` for what fits the question and
the history. In phase 1 the source is the log, whatever the question; retrieval replaces it in phase 2 behind the same
port.
"""

from dataclasses import replace

from assistant.core.ports import KnowledgeSource
from assistant.core.turn import Continue, Turn


class LookUpKnowledge:
    """Writes `turn.knowledge` from the source and changes nothing else. A source error propagates to the runner."""

    def __init__(self, source: KnowledgeSource):
        self._source = source

    def __call__(self, turn: Turn) -> Continue:
        knowledge = self._source.knowledge_for(turn.question, turn.history, page_title=turn.page_title)
        return Continue(replace(turn, knowledge=knowledge))
