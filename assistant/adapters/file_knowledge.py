"""The `KnowledgeSource` port on Nestor's log, `knowledge/log.md` (FR3, AD-8, AD-17).

The log is read once, at construction, through the same path and normalisation as the prompt hash, so the text the
model sees is the text hashed at startup. Later edits to the file are not picked up until the process restarts.
"""

from pathlib import Path

from assistant.core.ports import Exchange, Knowledge
from assistant.prompts.versions import LOG_PATH, read_log

SOURCE_ID = 'knowledge/log.md'


class FileKnowledge:
    """Returns the whole log for every question (phase 1 has no retrieval)."""

    def __init__(self, path: Path = LOG_PATH):
        text = read_log(path)
        if text is None:
            raise FileNotFoundError(f'the log {path} does not exist')
        if not text.strip():
            raise ValueError(f'the log {path} is blank')
        self._knowledge = Knowledge(text=text, source_ids=(SOURCE_ID,))

    def knowledge_for(
        self, question: str, history: tuple[Exchange, ...], *, page_title: str | None = None
    ) -> Knowledge:
        return self._knowledge
