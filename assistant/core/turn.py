"""The chat turn and what a stage returns (AD-3, AD-4, AD-17).

Each `Turn` field names its one writer in its metadata. The runner writes its fields when it builds the turn; every
other field defaults to None or empty until its stage writes it with `dataclasses.replace()`. Phases only add new
optional fields.
"""

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from uuid import UUID

from assistant.core.ports import Exchange, Knowledge, Usage

RUNNER = 'runner'


class Reason(StrEnum):
    """Why a turn ended: a closed set (AD-4). `error` is only for records, never a reply or an API reason (AD-5)."""

    ANSWERED = 'answered'
    DISABLED = 'disabled'
    BUDGET_REACHED = 'budget_reached'
    RATE_LIMITED = 'rate_limited'
    ERROR = 'error'


def _written_by(writer, **kwargs):
    return field(metadata={'writer': writer}, **kwargs)


@dataclass(frozen=True)
class Turn:
    # Written by the runner before the first stage
    conversation_id: UUID = _written_by(RUNNER)
    message_id: UUID = _written_by(RUNNER)
    started_at: datetime = _written_by(RUNNER)
    question: str = _written_by(RUNNER)
    page_language: str = _written_by(RUNNER)
    history: tuple[Exchange, ...] = _written_by(RUNNER)
    # The page the visitor is reading, as the browser reported it and the API validated it; None when not given
    page_path: str | None = _written_by(RUNNER, default=None)
    page_title: str | None = _written_by(RUNNER, default=None)
    # Written by the stages, in pipeline order
    month_spend_eur: Decimal | None = _written_by('budget', default=None)
    knowledge: Knowledge | None = _written_by('knowledge', default=None)
    answer: str | None = _written_by('generate', default=None)
    usages: tuple[Usage, ...] = _written_by('generate', default=())
    cut_off: bool = _written_by('generate', default=False)
    # The retrieved sections the answer cites, from its marker, in cited order (story 6.5)
    cited_source_ids: tuple[str, ...] = _written_by('generate', default=())
    prompt_version: str | None = _written_by('generate', default=None)
    prompt_hash: str | None = _written_by('generate', default=None)


@dataclass(frozen=True)
class Continue:
    """Pass the turn to the next stage; when the stages run out, the turn ends with reason `answered`."""

    turn: Turn


@dataclass(frozen=True)
class Reply:
    """End the turn early with an answer that did not come from the model (AD-4)."""

    turn: Turn
    answer: str
    reason: Reason

    def __post_init__(self):
        reason = Reason(self.reason)  # an unknown value raises ValueError
        object.__setattr__(self, 'reason', reason)
        if reason is Reason.ERROR:
            raise ValueError('A stage raises on failure; it never replies with reason error (AD-5)')


# A plain alias, not a `type` statement: deploy/scripts/prove_protections.py imports this module on Python 3.11
Stage = Callable[[Turn], Continue | Reply]
