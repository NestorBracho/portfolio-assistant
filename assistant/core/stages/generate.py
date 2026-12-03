"""The `generate` stage: asks the model and writes its answer to the turn (FR2, FR4, AD-8, AD-15).

The core does not read the prompt files (they belong to `assistant.prompts`), so the stage receives the template
body, its version and its hash as a `SystemPrompt` built at wiring time.
"""

from dataclasses import dataclass, replace
from datetime import UTC, datetime
from string import Template

from assistant.core import citations
from assistant.core.markup import escape
from assistant.core.ports import Clock, LanguageModel
from assistant.core.turn import Continue, Turn

CUT_OFF_STOP_REASON = 'max_tokens'
# What the prompt shows for a page the request did not report
NOT_GIVEN = 'not given'


@dataclass(frozen=True)
class SystemPrompt:
    """Clio's system prompt template (its body, without front matter), its manual version and its hash (AD-8)."""

    version: str
    hash: str
    template: str


def render_datetime(now: datetime) -> str:
    """ISO 8601 in UTC with its offset, to the second: `2026-11-30T12:00:00+00:00`. A naive time is refused."""
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError('The clock returned a naive datetime; it must be timezone-aware')
    return now.astimezone(UTC).isoformat(timespec='seconds')


class Generate:
    """Renders the system prompt for the turn, calls the model with the history and the question, and records the
    answer, its usage, whether it was cut off, and the prompt that produced it. The answer loses its citation
    marker, and the retrieved sections it cites become `cited_source_ids` (story 6.5)."""

    def __init__(self, model: LanguageModel, clock: Clock, system_prompt: SystemPrompt):
        self._model = model
        self._clock = clock
        self._system_prompt = system_prompt

    def render(self, turn: Turn) -> str:
        return Template(self._system_prompt.template).substitute(
            log='' if turn.knowledge is None else turn.knowledge.text,
            current_datetime=render_datetime(self._clock.now()),
            page_language=turn.page_language,
            # As the browser reported them: the API validated both, and both are escaped so they read as data
            page_path=escape(turn.page_path) if turn.page_path else NOT_GIVEN,
            page_title=escape(turn.page_title) if turn.page_title else NOT_GIVEN,
        )

    def __call__(self, turn: Turn) -> Continue:
        completion = self._model.complete(self.render(turn), turn.history, turn.question)
        answer, cited = citations.split(completion.text)
        sections = () if turn.knowledge is None else turn.knowledge.sections
        return Continue(
            replace(
                turn,
                answer=answer,
                cited_source_ids=citations.cite(cited, sections),
                usages=(*turn.usages, completion.usage),
                cut_off=completion.usage.stop_reason == CUT_OFF_STOP_REASON,
                prompt_version=self._system_prompt.version,
                prompt_hash=self._system_prompt.hash,
            )
        )
