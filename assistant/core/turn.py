"""The chat turn and what a stage returns (AD-3, AD-4, AD-17).

Each `Turn` field names its one writer in its metadata. The runner writes its fields when it builds the turn; every
other field defaults to None or empty until its stage writes it with `dataclasses.replace()`. Phases only add new
optional fields.
"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from uuid import UUID

from assistant.core.catalog import CatalogEntry
from assistant.core.ports import CachedAnswer, Exchange, HistoryEvent, Knowledge, Section, Usage

RUNNER = 'runner'


class Reason(StrEnum):
    """Why a turn ended: a closed set (AD-4). `error` is only for records, never a reply or an API reason (AD-5)."""

    ANSWERED = 'answered'
    DISABLED = 'disabled'
    BUDGET_REACHED = 'budget_reached'
    RATE_LIMITED = 'rate_limited'
    # The model still wanted a tool after the turn's last allowed call, or the turn's model budget ran out (AD-28)
    TOOL_LIMIT = 'tool_limit'
    # Phase 5 (AD-45, AD-46): the input guardrail stopped an injection or an off-topic question before the model, or
    # the output guardrail withheld an answer naming a confidential term
    INJECTION = 'injection'
    OFF_TOPIC = 'off_topic'
    WITHHELD = 'withheld'
    ERROR = 'error'


# Phase 5 (AD-45): the input guardrail's verdict on the question
GUARD_PASS = 'pass'
# Phase 6 (FR124, AD-45): how much work the question takes, as the input classifier labels it in the same call
SIMPLE = 'simple'
COMPLEX = 'complex'
COMPLEXITIES = (SIMPLE, COMPLEX)
# Phase 6 (FR125, FR134, AD-53): why the router chose the turn's model. `simple` and `complex` share the labels' names;
# `router_off` when `ROUTER_ENABLED` is off, `strong_limit` when the conversation has used up its strong turns; from
# story 21.2 (FR129, AD-54) `capped` when the month's spend is past the cap's first step, whatever the switch
ROUTE_SIMPLE = SIMPLE
ROUTE_COMPLEX = COMPLEX
ROUTER_OFF = 'router_off'
STRONG_LIMIT = 'strong_limit'
CAPPED = 'capped'
ROUTES = (ROUTE_SIMPLE, ROUTE_COMPLEX, ROUTER_OFF, STRONG_LIMIT, CAPPED)
# The page fields `input_guardrail` may drop, by the name a message records and the classifier's labels; from story
# 16.7 the section and the fragment, the reading context (AD-44), which a message also records by name when a turn
# carried them
PAGE_TITLE = 'page_title'
SECTION = 'section'
FRAGMENT = 'fragment'
PAGE_FIELDS = (PAGE_TITLE, SECTION, FRAGMENT)
READING_CONTEXT = (SECTION, FRAGMENT)


@dataclass(frozen=True)
class ToolCallRecord:
    """What a turn keeps of one tool call (AD-34): the tool's name, the call's outcome (`ok`, `invalid`, `failed` or
    `refused`), the ids of the sections it returned, the read-only tools' arguments (None for a tool whose arguments
    are never kept, or a name no tool has) and the id of the lead it created, if any. Never a raw result."""

    name: str
    outcome: str
    section_ids: tuple[str, ...] = ()
    arguments: Mapping[str, str] | None = None
    lead_id: str | None = None

    def as_dict(self) -> dict:
        """The record as JSON-ready values, as a message stores it and a log line writes it."""
        return {
            'name': self.name,
            'outcome': str(self.outcome),
            'section_ids': list(self.section_ids),
            'arguments': None if self.arguments is None else dict(self.arguments),
            'lead_id': self.lead_id,
        }


def _written_by(writer, **kwargs):
    return field(metadata={'writer': writer}, **kwargs)


@dataclass(frozen=True)
class PageFields:
    """The page fields the visitor's browser sent, without those the input guardrail dropped (AD-44, AD-45): the page
    title, and from story 16.7 the section the visitor is reading and the text they selected."""

    title: str | None = None
    section: str | None = None
    fragment: str | None = None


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
    # Story 16.7 (AD-44): what the visitor is reading, as the API validated it; None when not given. The heading of the
    # section (one line) and the text they selected. Visitor data: read only through `page_fields()`, never stored
    page_section: str | None = _written_by(RUNNER, default=None)
    page_fragment: str | None = _written_by(RUNNER, default=None)
    # Phase 4 (AD-33): the keyed hash of the visitor's IP that `api` computed, as the chat's throttle keys it, for the
    # lead limits. None when the turn did not come through the API. No record stores it, and it is never printed
    visitor_key: str | None = _written_by(RUNNER, default=None, repr=False)
    # Epic 15 (AD-37): the stored page events the history shows, oldest first, at most `HISTORY_EVENT_LIMIT`, outside
    # `history`; and the version of the catalog they came from, which every message records (AD-8)
    history_events: tuple[HistoryEvent, ...] = _written_by(RUNNER, default=())
    catalog_version: str | None = _written_by(RUNNER, default=None)
    # Epic 15 (AD-38): the catalog trigger that started a turn without a question (then `question` is empty); None for
    # a typed question
    trigger: CatalogEntry | None = _written_by(RUNNER, default=None)
    # Epic 16 (AD-43): the visitor's memory state as the request said it (`on`, `off` or `declined`; None when the
    # request did not report it, and then no offer is possible), a hint for the prompt and the offer, never consent
    # and never stored; and whether the conversation already holds an answer that showed the offer
    memory: str | None = _written_by(RUNNER, default=None)
    memory_offered: bool = _written_by(RUNNER, default=False)
    # Epic 16 (AD-43), written by the runner after the last stage: whether this answered turn shows the offer to
    # remember the visitor, as the server decides it, so the widget shows the line and its confirm button; and the
    # line, the catalog's `memory-offer-line` in the page language. False and None on every static reply
    memory_offer: bool = _written_by(RUNNER, default=False)
    memory_offer_line: str | None = _written_by(RUNNER, default=None)
    # Phase 5 (AD-8, AD-45): the guardrail's manual version (`guard-vN`) and hash, recorded on every message
    guard_version: str | None = _written_by(RUNNER, default=None)
    guard_hash: str | None = _written_by(RUNNER, default=None)
    # Phase 6 (AD-16, AD-53): whether an earlier message of the conversation was labelled `complex`, and how many of its
    # messages the strong model answered, read through `ConversationStore.route_history`, not from the loaded history,
    # which holds only the last exchanges. False and 0 on a new conversation
    complex_before: bool = _written_by(RUNNER, default=False)
    strong_turns_before: int = _written_by(RUNNER, default=0)
    # Written by the stages, in pipeline order
    month_spend_eur: Decimal | None = _written_by('budget', default=None)
    # Phase 5 (AD-45): the input guardrail's verdict on the question (`pass`, `injection` or `off_topic`); the check
    # that decided it or dropped a field (`pattern:<name>`, from story 17.3 `classifier`), None when nothing did;
    # whether the stage fell open (None when it never ran); the usages of its own calls; the page fields it dropped,
    # by name; and the question's language when it could tell (`es` or `en`), else None. All None or empty until the
    # stage runs, and on every turn that ended before it
    guard_verdict: str | None = _written_by('input_guardrail', default=None)
    guard_check: str | None = _written_by('input_guardrail', default=None)
    guard_fell_open: bool | None = _written_by('input_guardrail', default=None)
    guard_usages: tuple[Usage, ...] = _written_by('input_guardrail', default=())
    dropped_fields: tuple[str, ...] = _written_by('input_guardrail', default=())
    question_language: str | None = _written_by('input_guardrail', default=None)
    # Phase 6 (FR124, AD-45): whether the question is `simple` or `complex`, as the classifier labelled one that passes.
    # None on a trigger turn, a blocked one, and when the classifier fell open, failed or did not run
    guard_complexity: str | None = _written_by('input_guardrail', default=None)
    # Phase 6 (FR125, AD-53): the model `generate` calls on every call of the turn, and why (`ROUTES`). Distinct from
    # the message's model id, which comes from the usages. None on every turn that ended before the router
    routed_model: str | None = _written_by('router', default=None)
    route: str | None = _written_by('router', default=None)
    # Phase 6 (FR116, FR134, AD-8, AD-50, AD-51): the answer cache's lookup (`hit`, `miss`, `not_cacheable:<rule>` or
    # `read_failed`), the entry's opaque key when one was asked for, and on a hit the stored entry with its sections,
    # read again from the current index. None on every turn that ended before the stage
    cache_lookup: str | None = _written_by('cache', default=None)
    cache_key: str | None = _written_by('cache', default=None, repr=False)
    cached: CachedAnswer | None = _written_by('cache', default=None, repr=False)
    knowledge: Knowledge | None = _written_by('knowledge', default=None)
    answer: str | None = _written_by('generate', default=None)
    usages: tuple[Usage, ...] = _written_by('generate', default=())
    cut_off: bool = _written_by('generate', default=False)
    # The retrieved sections the answer cites, from its marker, in cited order (story 6.5)
    cited_source_ids: tuple[str, ...] = _written_by('generate', default=())
    prompt_version: str | None = _written_by('generate', default=None)
    prompt_hash: str | None = _written_by('generate', default=None)
    # Phase 4 (AD-17, AD-28, AD-34): the tool calls the turn made, in order, and the sections they returned,
    # deduplicated by id, first seen first. Citations and `sources` may use those sections as well as retrieved ones
    tool_calls: tuple[ToolCallRecord, ...] = _written_by('generate', default=())
    tool_sections: tuple[Section, ...] = _written_by('generate', default=())
    # Epic 15 (AD-41): the site path an answered turn takes the visitor to, from its last `navigate_to` call; None
    # when that call was refused or failed, when there was none, and on every turn that did not end answered
    navigation: str | None = _written_by('generate', default=None)
    # Epic 15 (AD-40): whether a `forget_conversation` call of this turn emptied the conversation's text; once true it
    # stays true on every outcome after it, and the store then saves this turn's own message with its text emptied
    forgotten: bool = _written_by('generate', default=False)
    # Phase 6 (FR117, FR134, AD-50), written by the runner after the last stage and the memory offer: the answer
    # cache's write (`stored`, `not_stored:<rule>` or `write_failed`); None when the lookup was not a miss
    cache_write: str | None = _written_by(RUNNER, default=None)

    def page_fields(self) -> PageFields:
        """The page fields every consumer reads (AD-45): those the browser sent, without the ones the input guardrail
        dropped. The one way to read them: a test fails on a direct read of `page_title`, `page_section` or
        `page_fragment` outside this module and the input guardrail."""
        return PageFields(
            title=None if PAGE_TITLE in self.dropped_fields else self.page_title,
            section=None if SECTION in self.dropped_fields else self.page_section,
            fragment=None if FRAGMENT in self.dropped_fields else self.page_fragment,
        )

    def reading_context(self) -> tuple[str, ...]:
        """The reading-context fields this turn carried (`section`, `fragment`), by name, whether or not the input
        guardrail dropped them: what a message records and the baseline counts (NFR29). Never their text."""
        carried = {SECTION: self.page_section, FRAGMENT: self.page_fragment}
        return tuple(name for name in READING_CONTEXT if carried[name])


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


class StageFailed(Exception):
    """A stage failed after it had already billed calls: `turn` holds them, and `__cause__` is the real failure.

    The runner records `turn` with the cause's kind and re-raises the cause, so callers see the original exception and
    no spend already made is lost (AD-5, AD-7).
    """

    def __init__(self, turn: Turn):
        super().__init__('a stage failed after billing calls')
        self.turn = turn


# A plain alias, not a `type` statement: deploy/scripts/prove_protections.py imports this module on Python 3.11
Stage = Callable[[Turn], Continue | Reply]
