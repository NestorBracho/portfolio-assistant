"""The `knowledge` stage: the only writer of `turn.knowledge` (FR3, AD-17).

Knowledge reaches the model only through this stage, which asks a `KnowledgeSource` for what fits the question and
the history. In phase 1 the source is the log, whatever the question; retrieval replaces it in phase 2 behind the same
port.

A trigger turn (AD-38) has no question: the source is asked with the trigger's label and the page's path, so what it
finds is about the page the visitor is on (the page's title, when given, already reaches the source).

From phase 6, on an answer cache hit (`turn.cached`, AD-50) the source is never asked: the turn's knowledge is the
cached answer's cited sections, read again from the current index by the `cache` stage, so `sources` and the absence
line are built from them as for any answer (AD-17, AD-20). Its text is those sections, rendered as retrieval renders
them; no model reads it.
"""

from dataclasses import replace

from assistant.core.markup import escape
from assistant.core.ports import CachedAnswer, Knowledge, KnowledgeSource
from assistant.core.turn import Continue, Turn


class LookUpKnowledge:
    """Writes `turn.knowledge` from the source and changes nothing else. A source error propagates to the runner."""

    def __init__(self, source: KnowledgeSource):
        self._source = source

    def __call__(self, turn: Turn) -> Continue:
        if turn.cached is not None:
            return Continue(replace(turn, knowledge=_from_cache(turn.cached)))
        # The page title as every consumer reads it: without it when the input guardrail dropped it (AD-45)
        knowledge = self._source.knowledge_for(_asked(turn), turn.history, page_title=turn.page_fields().title)
        return Continue(replace(turn, knowledge=knowledge))


def _asked(turn: Turn) -> str:
    """What the source is asked: the question, or for a trigger turn its label and the page's path."""
    if turn.trigger is None:
        return turn.question
    return '\n'.join(part for part in (turn.trigger.label, turn.page_path) if part)


def _from_cache(cached: CachedAnswer) -> Knowledge:
    """The knowledge of a cache hit: its cited sections, from the index version they were checked against."""
    found = cached.sections
    return Knowledge(
        text='\n\n'.join(
            f'<section id="{escape(item.section.id)}" title="{escape(item.section.title)}">\n{item.text}\n</section>'
            for item in found
        ),
        source_ids=tuple(item.section.id for item in found),
        index_version=cached.entry.index_version,
        sections=tuple(item.section for item in found),
    )
