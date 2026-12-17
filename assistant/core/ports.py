"""The core's ports to external systems, and the data that crosses them (AD-2).

Phase 1 has four ports: `LanguageModel`, `ConversationStore`, `KnowledgeSource` and `Clock`. Phase 4 adds ports
where the tools meet the outside world: `KnowledgeLookup` (the published cases and stack areas, read from the index;
AD-30), `Calendar` (the free periods of Nestor's booking calendar; AD-32) and `LeadStore` (the leads and their limits;
AD-33). Phase 5 adds `InputClassifier`, the model call that judges a question the guardrail's patterns let through
(AD-45). Phase 6 adds `AnswerCache`, the caches' entries (AD-50, AD-51). Each has a fake in `tests/fakes.py`.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime, time
from decimal import Decimal
from enum import StrEnum
from typing import TYPE_CHECKING, Protocol, runtime_checkable
from uuid import UUID

if TYPE_CHECKING:
    from assistant.core.turn import Reason, Turn

# Phase 5 (AD-46): the check a `withheld` turn records, by name only. `turn` imports this module, so the reason is
# compared by its value here
CONFIDENTIAL_TERM_CHECK = 'confidential_term'
WITHHELD_REASON = 'withheld'


@dataclass(frozen=True)
class Exchange:
    """One earlier question and its answer, as history for the model. `at` is when the turn started (the message's
    stored `created_at`), so page events can be placed between exchanges (AD-37) and the exchange labelled with its
    time (AD-39); None when the store does not say. `at`, `page_path` and `earlier_visit` take no part in equality."""

    question: str
    answer: str
    at: datetime | None = field(default=None, compare=False)
    # Epic 15 (AD-38): the catalog id of the trigger that started the turn, whose stored question is empty; None for
    # a typed question. The runner turns it into the labelled note the model reads
    trigger: str | None = None
    # Epic 15 (AD-39): the page the visitor asked from, as the API validated it; None when the request gave none
    page_path: str | None = field(default=None, compare=False)
    # Epic 15 (AD-39): whether the exchange belongs to an earlier visit, as the runner marks it from the gaps between
    # times (`VISIT_GAP_MINUTES`); never set for an exchange whose time is unknown
    earlier_visit: bool = field(default=False, compare=False)


@dataclass(frozen=True)
class PageEvent:
    """A page event as the browser reported it and the API checked it (FR62, AD-37): a catalog id, the site-relative
    path of the page it happened on, and when, timezone-aware. Never text."""

    id: str
    path: str
    at: datetime


@dataclass(frozen=True)
class HistoryEvent:
    """A stored page event as the history shows it (AD-16, AD-37): when and where it happened, what happened (the
    catalog's label) and the phrase Clio said, from the catalog, never from the browser (NFR25)."""

    at: datetime
    path: str
    label: str
    phrase: str


@dataclass(frozen=True)
class Usage:
    """One model call as billed: never a cost, which only `pricing` computes (AD-15). `input_tokens` is the uncached
    input only, as the provider reports it; the tokens written to and read from the provider's prompt cache are counted
    apart (phase 6, FR114), so no token is priced twice."""

    model_id: str
    input_tokens: int
    output_tokens: int
    stop_reason: str
    cache_write_tokens: int = 0
    cache_read_tokens: int = 0


@dataclass(frozen=True)
class Section:
    """One retrieved section of `knowledge/`: its chunk id, its heading path and its site page (None when none)."""

    id: str
    title: str
    url: str | None


@dataclass(frozen=True)
class Knowledge:
    """What the model may know for a turn, and the ids of the sources it came from (AD-17).

    `usages` are the calls spent finding it (a question's embedding), priced into the message's cost like a model
    call; `index_version` names the index the turn found (searched unless degraded), None when none was read;
    `sections` are the retrieved chunks, in rank order, after the core. `degraded` is set when retrieval failed and
    the turn got the core alone, with `degraded_kind` naming why (`no_key`, `empty_index`, `model_mismatch` or an
    exception's class name).

    Phase 6 (FR121, AD-51): `embedding_cache` is the query-embedding cache's outcome (`hit`, `miss` or `failed`), None
    when no cache was consulted; `embedding_cache_key` is that entry's keyed hash, opaque, as the message records it so
    a forget can delete it (AD-40). A hit has no embedding `Usage`: it costs nothing (AD-15).
    """

    text: str
    source_ids: tuple[str, ...]
    usages: tuple[Usage, ...] = ()
    index_version: str | None = None
    sections: tuple[Section, ...] = ()
    degraded: bool = False
    degraded_kind: str | None = None
    embedding_cache: str | None = None
    embedding_cache_key: str | None = None


@dataclass(frozen=True)
class ToolDefinition:
    """A tool as the model receives it (AD-8, AD-29): its name, the description it reads and its JSON input schema."""

    name: str
    description: str
    input_schema: Mapping = field(hash=False)

    def as_sent(self) -> dict:
        """The definition exactly as it is sent to the model, and as the prompt hash covers it."""
        return {'name': self.name, 'description': self.description, 'input_schema': _plain(self.input_schema)}


def _plain(value):
    """`value` with every mapping a dict and every tuple a list, so it serialises as JSON."""
    if isinstance(value, Mapping):
        return {key: _plain(item) for key, item in value.items()}
    if isinstance(value, list | tuple):
        return [_plain(item) for item in value]
    return value


@dataclass(frozen=True)
class ToolUse:
    """One tool call the model asked for: the call's id, the tool's name and its arguments, unchecked."""

    id: str
    name: str
    input: Mapping = field(hash=False)


@dataclass(frozen=True)
class ToolOutput:
    """The result of one tool call, as the model reads it: the text, and whether it is an error."""

    tool_use_id: str
    content: str
    is_error: bool = False


@dataclass(frozen=True)
class ToolStep:
    """One earlier round of a turn's tool loop (AD-28): the text the model wrote with its calls, the calls, and their
    results in the same order. `replay` is the call's own `Completion.replay`, opaque to the core."""

    text: str
    uses: tuple[ToolUse, ...]
    outputs: tuple[ToolOutput, ...]
    replay: tuple[Mapping, ...] = field(default=(), hash=False)


@dataclass(frozen=True)
class Completion:
    """The model's answer to one call, its usage, and the tool calls it asked for (none for a plain answer).

    `replay` is what the adapter needs to send the call's own content back in the next call of the loop, its thinking
    blocks unchanged (phase 6, AD-28): opaque to the core, empty when the adapter rebuilds it from the text and the
    calls. Like every raw result it lives only inside `generate`'s loop (AD-34): no turn field, record or log holds
    it."""

    text: str
    usage: Usage
    tool_uses: tuple[ToolUse, ...] = ()
    replay: tuple[Mapping, ...] = field(default=(), hash=False)


@dataclass(frozen=True)
class LookedUpSection:
    """One indexed chunk a lookup found: the section as a citation names it, its language and its text."""

    section: Section
    language: str
    text: str


@dataclass(frozen=True)
class Lookup:
    """What a lookup found for a key: its sections, ordered by language then id. When there are none, the key is
    unknown and `known` lists the keys that are (AD-30)."""

    sections: tuple[LookedUpSection, ...]
    known: tuple[str, ...] = ()


@dataclass(frozen=True)
class FreeTimeQuery:
    """What the calendar is asked (AD-32): its free time over `[start, end)`, both timezone-aware, read in the IANA
    zone `zone`, within the daily working hours `[day_start, day_end)` of that zone, on weekdays only, in free periods
    of at least `min_minutes`, at most `limit` of them."""

    start: datetime
    end: datetime
    zone: str
    day_start: time
    day_end: time
    min_minutes: int
    limit: int


@dataclass(frozen=True)
class FreePeriod:
    """One free period of the booking calendar: its start and end, timezone-aware, and nothing else (AD-32, NFR17)."""

    start: datetime
    end: datetime


@dataclass(frozen=True)
class LeadRequest:
    """A lead the visitor agreed to pass on (FR44, FR49, AD-33): the turn that asks for it, by its conversation, its
    message id and the visitor key `api` computed (None when the turn has none), and the validated details. The
    details never appear in the representation, so a lead printed by mistake leaks nothing (NFR16)."""

    conversation_id: UUID
    message_id: UUID
    visitor_key: str | None = field(repr=False)
    visitor_type: str
    name: str = field(repr=False)
    email: str = field(repr=False)
    message: str = field(repr=False)
    company: str = field(default='', repr=False)


class LeadOutcome(StrEnum):
    """What `LeadStore.create` did (AD-33)."""

    CREATED = 'created'
    # The same email already made a lead within the last day: nothing changed
    DUPLICATE = 'duplicate'
    # The conversation already has its lead, a daily limit is reached, or the limits cannot be read (fail closed)
    REFUSED = 'refused'


class LeadRefusal(StrEnum):
    """Why a lead was refused, so the model can tell the visitor in those terms (FR44, FR50)."""

    CONVERSATION = 'conversation'
    LIMIT = 'limit'
    UNAVAILABLE = 'unavailable'


@dataclass(frozen=True)
class LeadCreation:
    """The outcome of one `LeadStore.create`, the new lead's id when it was created, and why when it was refused."""

    outcome: LeadOutcome
    lead_id: UUID | None = None
    refusal: LeadRefusal | None = None


@dataclass(frozen=True)
class TurnRecord:
    """A finished turn as the runner saves it (AD-5). `error_kind` is set only when `reason` is `error`.

    `answer` is what the visitor was sent, never `turn.answer`: a turn that ended in `Reply` stores the reply's text,
    so an answer the output guardrail withheld is never saved (AD-46)."""

    turn: Turn
    reason: Reason
    answer: str | None
    latency_ms: int
    error_kind: str | None

    @property
    def guard_check(self) -> str | None:
        """The guardrail check that ended or changed the turn, as the message records it (AD-45, AD-46). The output
        guardrail writes no turn field, so its check, `confidential_term`, is derived from the reason `withheld`,
        and never names the term; any other turn keeps the input guardrail's `turn.guard_check`. The other guard
        fields stay the input guardrail's: a withheld turn's `guard_verdict` is still its verdict on the question
        (`pass`), since the question was fine and the answer was not."""
        if self.reason == WITHHELD_REASON:
            return CONFIDENTIAL_TERM_CHECK
        return self.turn.guard_check


@dataclass(frozen=True)
class Classification:
    """What the input classifier said about a turn's visitor text (AD-45).

    `verdict` is `pass`, `injection` or `off_topic`, and `language` `es`, `en` or None when it could not tell; `drop`
    names the page fields it reads as an injection, among those it was given. `complexity` is `simple` or `complex`
    (FR124), None when the call gave no label. `usage` is the call as billed, None when no response came. `failure`
    names why the classifier could not judge (`timeout`, `error`, `max_tokens` or `schema`): then `verdict` and
    `complexity` are None, `drop` empty, and the stage lets the turn pass (NFR32)."""

    verdict: str | None
    language: str | None = None
    drop: tuple[str, ...] = ()
    usage: Usage | None = None
    failure: str | None = None
    complexity: str | None = None


@runtime_checkable
class InputClassifier(Protocol):
    """The model call that judges a question the patterns let through, and the page fields beside it (AD-2, AD-45).
    A port of its own, apart from `LanguageModel`, so its timeout and its fall-open never touch `generate`'s."""

    def classify(self, question: str, page_fields: Mapping[str, str]) -> Classification:
        """One call, with no retry, on `question` (empty on a trigger turn) and `page_fields` (by the names a message
        records, such as `page_title`). Never raises for the call's own failures: it returns them as `failure`."""
        ...


@dataclass(frozen=True)
class PromptBlocks:
    """The rendered system prompt in two blocks (AD-49): `fixed`, the same on every turn, which the adapter marks for
    the provider's cache, and `variable`, everything from the template's first slot on."""

    fixed: str
    variable: str

    @property
    def text(self) -> str:
        """The whole prompt, as the model reads it."""
        return self.fixed + self.variable


@runtime_checkable
class LanguageModel(Protocol):
    def complete(
        self,
        system_prompt: PromptBlocks,
        history: tuple[Exchange, ...],
        question: str,
        *,
        tools: tuple[ToolDefinition, ...] = (),
        steps: tuple[ToolStep, ...] = (),
        timeout: float | None = None,
        may_use_tools: bool = True,
        model: str | None = None,
    ) -> Completion:
        """One model call: the history, the question, then the turn's earlier tool `steps` (AD-28). `tools` are the
        tools the model may call; `timeout`, when given, is the most this call may take, with no retry (AD-12).
        With `may_use_tools` False the model reads the same `tools` and cannot call one: leaving them out instead
        would change the prefix the provider caches (AD-49). `model` is the model the router chose for the turn
        (AD-53); None is the adapter's own default, the cheap model."""
        ...


@dataclass(frozen=True)
class RouteHistory:
    """What the router needs of a conversation's earlier messages (AD-16, AD-53): whether any was labelled `complex`,
    and how many the strong model answered."""

    complex_before: bool = False
    strong_turns: int = 0


@runtime_checkable
class ConversationStore(Protocol):
    def open(self, conversation_id: UUID | None) -> UUID:
        """Return `conversation_id` if the store knows it, else the id of a new conversation (AD-16)."""
        ...

    def recent_exchanges(self, conversation_id: UUID, limit: int) -> tuple[Exchange, ...]:
        """The last `limit` messages with reason `answered` and a non-empty question and answer, oldest first, each
        with its time and page path."""
        ...

    def save(self, record: TurnRecord) -> None: ...

    def save_events(self, conversation_id: UUID, events: tuple[PageEvent, ...]) -> None:
        """Store `events`, significant ones the runner already checked against the catalog, in the conversation. An
        event the conversation already holds (same id and time) is not stored again."""
        ...

    def recent_events(self, conversation_id: UUID, limit: int) -> tuple[PageEvent, ...]:
        """The last `limit` stored events still holding their page path (the purge empties it), oldest first."""
        ...

    def forget(self, conversation_id: UUID) -> None:
        """Empties the conversation's text at the visitor's request (FR72, AD-40): every message's question and answer
        (a null answer stays null) and every page event's page path, keeping every row and every other field. Never
        touches a lead. Atomic: either all of it is emptied or, raising, none of it. From phase 6 it also empties the
        messages' cache keys (AD-51)."""
        ...

    def cache_keys(self, conversation_id: UUID) -> tuple[str, ...]:
        """Every cache key the conversation's messages recorded, each once (phase 6, AD-40, AD-51): what a forget
        deletes before it empties them."""
        ...

    def memory_offered(self, conversation_id: UUID) -> bool:
        """Whether an answered message of the conversation showed the offer to remember the visitor (AD-43), as the
        message stored it (a static reply showed no button, so it does not count)."""
        ...

    def route_history(self, conversation_id: UUID) -> RouteHistory:
        """Whether any message of the conversation stored the complexity label `complex`, and how many the strong
        model answered, as a route `complex` with a model id says (AD-16, AD-53). Every message counts, not only those
        the history loads."""
        ...

    def spend_eur(self, start: datetime, end: datetime) -> Decimal:
        """The spend of the messages created in `[start, end)`, from their `cost_eur` (AD-7). A message saved without a
        cost but with tokens counts at the highest configured prices; one without tokens adds nothing."""
        ...


@dataclass(frozen=True)
class CachedEntry:
    """A stored answer (phase 6, AD-50, AD-51): Clio's answer without its citation marker, the ids it cites, the
    prompt's version and hash that produced it, and the index version it was answered from. Never the question."""

    answer: str
    cited_ids: tuple[str, ...]
    prompt_version: str
    prompt_hash: str
    index_version: str


@dataclass(frozen=True)
class CachedAnswer:
    """An answer cache hit as the `cache` stage writes it to the turn (AD-17, AD-50): the stored entry and its cited
    sections, read again from the current index by id, in cited order."""

    entry: CachedEntry
    sections: tuple[LookedUpSection, ...]


# A stored value of another shape (an older format, a corrupt entry): read as a miss, so the next answer replaces it
MALFORMED_ENTRY = 'malformed_entry'


class AnswerCacheError(Exception):
    """An answer cache read or write did not complete (AD-52): `kind` is the error's kind, never a key or a value."""

    def __init__(self, kind: str):
        super().__init__(kind)
        self.kind = kind


@runtime_checkable
class AnswerCache(Protocol):
    """The caches' entries as the core reaches them (phase 6, AD-40, AD-50, AD-51): the answer cache's `key`, `get`
    and `put`, read by the `cache` stage and written by the runner, and `delete` for a forget, answers and query
    embeddings alike."""

    def key(self, parts: tuple[str, ...]) -> str:
        """The opaque key of the answer entry for `parts` (`core/answer_cache.key_parts`): a keyed hash, from which no
        part can be read back (AD-51)."""
        ...

    def get(self, key: str) -> CachedEntry | None:
        """The entry stored at `key`, None when there is none. Raises `AnswerCacheError` when it cannot be read."""
        ...

    def put(self, key: str, entry: CachedEntry) -> None:
        """Stores `entry` at `key` for the answer cache's lifetime. Raises `AnswerCacheError` when it cannot."""
        ...

    def delete(self, keys: tuple[str, ...]) -> None:
        """Deletes the entries at `keys`, answers and query embeddings alike, as their messages recorded them. Never
        raises: a delete that fails is logged with a count of the keys, never the keys, and the entries expire with
        their lifetime (AD-52)."""
        ...


@runtime_checkable
class KnowledgeSource(Protocol):
    def knowledge_for(
        self, question: str, history: tuple[Exchange, ...], *, page_title: str | None = None
    ) -> Knowledge:
        """What fits the question and the history. `page_title`, when given, is the title of the page the visitor is
        reading, as the browser reported it: a source may use it to find that page's sections, or ignore it."""
        ...


@runtime_checkable
class Clock(Protocol):
    def now(self) -> datetime:
        """The current time, timezone-aware in UTC."""
        ...


@runtime_checkable
class KnowledgeLookup(Protocol):
    """The published cases and stack areas, read only from the index by the tool keys the ingestion wrote (AD-30)."""

    def case_study(self, slug: str, language: str | None = None) -> Lookup:
        """The indexed chunks of the case `slug`, in `language` when given and it has chunks in it, else in both."""
        ...

    def stack(self, area: str, language: str | None = None) -> Lookup:
        """The indexed chunks of the stack area `area`, in `language` when given and it has chunks in it, else in
        both."""
        ...

    def page_urls(self) -> tuple[str, ...]:
        """Every distinct site URL an indexed chunk carries, sorted: the pages `navigate_to` may take a visitor to,
        with the fixed ones (AD-41)."""
        ...

    def sections(self, ids: tuple[str, ...]) -> tuple[str | None, tuple[LookedUpSection, ...]]:
        """The current index version (None when the index is empty) and the indexed chunks among `ids`, in the order
        of `ids`, an unknown id left out (phase 6, AD-50): what an answer cache hit is checked against."""
        ...


@runtime_checkable
class Calendar(Protocol):
    """The calendar Nestor dedicates to bookings, read-only (AD-32)."""

    def free_periods(self, query: FreeTimeQuery) -> tuple[FreePeriod, ...]:
        """The calendar's free periods for `query`, as start and end times only. A calendar that cannot be read
        within its budget returns none, and logs why by kind only."""
        ...


@runtime_checkable
class LeadStore(Protocol):
    """The leads and their limits (AD-33): one call saves a lead or refuses it."""

    def create(self, request: LeadRequest) -> LeadCreation:
        """Saves `request` as a new, unsent lead, or refuses it: `refused` when the conversation already has a lead or
        a daily limit (per visitor key, per site) is reached or cannot be read; `duplicate`, changing nothing, when
        the same email made a lead within the last day. Never logs or raises with the lead's details."""
        ...
