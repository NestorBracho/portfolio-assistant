"""The `generate` stage: asks the model, runs the tools it calls, and writes its answer to the turn (FR2, FR4, FR45,
FR46, FR48; AD-7, AD-8, AD-15, AD-28).

The core does not read the prompt files (they belong to `assistant.prompts`), so the stage receives the template
body, its version and its hash as a `SystemPrompt` built at wiring time, and the tool definitions as the model reads
them.

The tool loop (AD-28) makes at most `MAX_MODEL_CALLS` calls inside a `budget_seconds` model budget: the first call
keeps the client's own timeout and retry, each later one gets what remains of the budget as its timeout and no retry,
and the turn ends with `tool_limit` when less than `MIN_CALL_SECONDS` remain. Before every call the month's spend
plus the turn's own cost so far is checked against the cap (AD-7). A call that answers with text ends the loop; a
call that asks for tools has each one validated and run through the core's tools (AD-29), and the next call sees the
calls and their results. The turn ends with `tool_limit` when the last allowed call still asks for a tool, when a
call stopped at `max_tokens` asked for tools (they never run), and when the final text is blank after tool steps.
Each call's `Usage` joins `turn.usages`, and only the last call's text can become the answer. The page the last
`navigate_to` call takes the visitor to (none when that call was refused or failed) is written to the turn only when
it ends answered (AD-41). A `forget_conversation` call that succeeds marks the turn `forgotten` on every outcome after
it (AD-40): the conversation's text is already emptied, whatever the turn does next. The prompt sees the visitor's
memory state as the `${memory}` token; whether the turn offers to remember them is the runner's decision, after this
stage, never the model's (AD-43).
The history reaches the model with each timed exchange labelled with its time, page and visit (AD-39), then with the
page events' notes placed among them (AD-37).
A later call that raises is re-raised as `StageFailed` carrying the turn with the calls already billed, so the runner
records them.
"""

import time
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from decimal import Decimal
from string import Template

from assistant.core import citations
from assistant.core.markup import escape
from assistant.core.memory import with_visit_labels
from assistant.core.messages import message_for
from assistant.core.page_events import (
    LANGUAGE_NAMES,
    NOTE_SEPARATOR,
    render_reading_note,
    render_trigger,
    with_page_events,
)
from assistant.core.ports import Clock, LanguageModel, Section, ToolDefinition, ToolStep, Usage
from assistant.core.pricing import Prices, UnknownModelError, ceiling_cost_eur, cost_eur
from assistant.core.tools import FORGET_CONVERSATION, NAVIGATE_TO, Tool, ToolContext, execute
from assistant.core.turn import Continue, Reason, Reply, StageFailed, Turn

# What the prompt shows for a memory state the request did not report (AD-43): a token for Clio to read, never to
# repeat to the visitor, as `on`, `off` and `declined` are
MEMORY_NOT_REPORTED = 'not_reported'
CUT_OFF_STOP_REASON = 'max_tokens'
# What the prompt shows for a page the request did not report
NOT_GIVEN = 'not given'
# AD-28: a turn's model calls, and the budget in seconds they share (AD-12)
MAX_MODEL_CALLS = 3
BUDGET_SECONDS = 60
# A later call with less budget left than this would only time out: the turn ends with `tool_limit` instead
MIN_CALL_SECONDS = 5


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


def render_memory(memory: str | None) -> str:
    """The visitor's memory state as the prompt's visit shows it (AD-43), as one token nobody quotes: `on`, `off`,
    `declined`, or `not_reported` when the request gave none. All come from the server's own values, never from visitor
    text."""
    return MEMORY_NOT_REPORTED if memory is None else memory


def _cost(usage: Usage, prices: Prices) -> Decimal:
    """A call's cost, at the highest configured prices for a model without one, as the store counts it."""
    try:
        return cost_eur(usage, prices)
    except UnknownModelError:
        return ceiling_cost_eur(usage.input_tokens, usage.output_tokens, prices)


def _unique(sections: Iterable[Section]) -> tuple[Section, ...]:
    """The sections without a repeated id, first seen first."""
    unique: dict[str, Section] = {}
    for section in sections:
        unique.setdefault(section.id, section)
    return tuple(unique.values())


class Generate:
    """Renders the system prompt for the turn, runs the tool loop, and records the answer, the usages of every call,
    whether the last call was cut off, the tool calls and the sections they returned, and the prompt that produced
    it. The answer loses its citation marker, and the sections it cites, retrieved or returned by a tool, become
    `cited_source_ids` (story 6.5, AD-20)."""

    def __init__(
        self,
        model: LanguageModel,
        clock: Clock,
        system_prompt: SystemPrompt,
        *,
        tools: Iterable[Tool] = (),
        definitions: Iterable[ToolDefinition] = (),
        prices: Prices | None = None,
        cap_eur: Decimal | None = None,
        budget_seconds: float = BUDGET_SECONDS,
        monotonic: Callable[[], float] = time.monotonic,
    ):
        if cap_eur is not None and prices is None:
            raise ValueError('A spending cap needs the prices to count the turn against it')
        self._model = model
        self._clock = clock
        self._system_prompt = system_prompt
        self._tools: Mapping[str, Tool] = {tool.name: tool for tool in tools}
        self._definitions = tuple(definitions)
        self._prices = prices
        self._cap_eur = cap_eur
        self._budget_seconds = budget_seconds
        self._monotonic = monotonic

    def render(self, turn: Turn) -> str:
        # The page fields as every consumer reads them: "not given" when the input guardrail dropped one (AD-45)
        page = turn.page_fields()
        return Template(self._system_prompt.template).substitute(
            log='' if turn.knowledge is None else turn.knowledge.text,
            current_datetime=render_datetime(self._clock.now()),
            page_language=turn.page_language,
            # As the browser reported them: the API validated both, and both are escaped so they read as data
            page_path=escape(turn.page_path) if turn.page_path else NOT_GIVEN,
            page_title=escape(page.title) if page.title else NOT_GIVEN,
            # Story 16.7 (AD-44): what the visitor is reading, escaped too, so neither can close a label or a tag; the
            # fragment keeps its line breaks inside its own tag block
            section=escape(page.section) if page.section else NOT_GIVEN,
            fragment=escape(page.fragment) if page.fragment else NOT_GIVEN,
            memory=render_memory(turn.memory),
        )

    def _over_cap(self, turn: Turn, usages: tuple[Usage, ...]) -> bool:
        if self._cap_eur is None:
            return False
        knowledge_usages = () if turn.knowledge is None else turn.knowledge.usages
        # From phase 5 the input guardrail's own calls count too (AD-7, AD-45)
        spent = sum(
            (_cost(usage, self._prices) for usage in (*usages, *knowledge_usages, *turn.guard_usages)), Decimal(0)
        )
        return (turn.month_spend_eur or Decimal(0)) + spent >= self._cap_eur

    def __call__(self, turn: Turn) -> Continue | Reply:
        system_prompt = self.render(turn)
        # A trigger turn has no question: the model reads the trigger's labelled note in its place (AD-38)
        asked = turn.question if turn.trigger is None else render_trigger(turn.trigger, turn.page_language)
        # A question asked from a part of the page, its fields dropped or not, opens with the server's note naming the
        # language to answer in: the question's as the input guardrail told it, else the page's (AD-44, clio-v34). The
        # note sits right before the question, after any stored events' notes
        language = turn.question_language or turn.page_language
        if turn.trigger is None and turn.reading_context() and language in LANGUAGE_NAMES:
            asked = f'{render_reading_note(language)}{NOTE_SEPARATOR}{asked}'
        # Stored page events reach the model as labelled notes beside the history, never as questions (AD-37)
        # Recalled exchanges reach the model as labelled, escaped data (AD-39), then the events' notes among them
        history, question = with_page_events(with_visit_labels(turn.history), asked, turn.history_events)
        started = self._monotonic()
        usages = turn.usages
        steps: tuple[ToolStep, ...] = ()
        records = []
        returned: list[Section] = []
        navigation = None
        forgotten = turn.forgotten
        cut_off = False

        def written() -> Turn:
            return replace(
                turn,
                usages=usages,
                cut_off=cut_off,
                tool_calls=tuple(records),
                tool_sections=_unique(returned),
                prompt_version=self._system_prompt.version,
                prompt_hash=self._system_prompt.hash,
                forgotten=forgotten,
            )

        def reply(reason: Reason) -> Reply:
            return Reply(written(), message_for(reason, turn.page_language), reason)

        for number in range(1, MAX_MODEL_CALLS + 1):
            if self._over_cap(turn, usages):
                return reply(Reason.BUDGET_REACHED)
            timeout = None
            if number > 1:
                timeout = self._budget_seconds - (self._monotonic() - started)
                if timeout < MIN_CALL_SECONDS:
                    return reply(Reason.TOOL_LIMIT)
            try:
                completion = self._model.complete(
                    system_prompt,
                    history,
                    question,
                    tools=self._definitions,
                    steps=steps,
                    timeout=timeout,
                )
            except Exception as error:
                if number == 1:
                    raise
                # The earlier calls are billed: the runner records them with this failure (AD-5, AD-7)
                raise StageFailed(written()) from error
            usages = (*usages, completion.usage)
            cut_off = completion.usage.stop_reason == CUT_OFF_STOP_REASON
            if cut_off and completion.tool_uses:
                # A call cut off mid-way never runs its tool calls, whose arguments may be cut too, and its text is
                # only a preamble to them
                return reply(Reason.TOOL_LIMIT)
            if cut_off or not completion.tool_uses:
                if steps and not completion.text.strip():
                    # The tools ran but no answer came back
                    return reply(Reason.TOOL_LIMIT)
                return Continue(self._answered(written, turn, completion.text, navigation))
            if number == MAX_MODEL_CALLS:
                return reply(Reason.TOOL_LIMIT)
            outputs = []
            context = ToolContext(turn.conversation_id, turn.message_id, turn.visitor_key)
            for use in completion.tool_uses:
                executed = execute(self._tools, use, context)
                outputs.append(executed.output)
                records.append(executed.record)
                returned.extend(executed.sections)
                if use.name == NAVIGATE_TO:
                    # The last call decides: a refused one after an accepted one leaves the visitor where they are,
                    # as its error tells the model
                    navigation = executed.navigation
                if use.name == FORGET_CONVERSATION and executed.forgotten:
                    forgotten = True
            steps = (*steps, ToolStep(text=completion.text, uses=completion.tool_uses, outputs=tuple(outputs)))
        raise AssertionError('the tool loop ends within its calls')  # pragma: no cover

    def _answered(self, written: Callable[..., Turn], turn: Turn, text: str, navigation: str | None) -> Turn:
        answer, cited = citations.split(text)
        draft = written()
        retrieved = () if turn.knowledge is None else turn.knowledge.sections
        return replace(
            draft,
            answer=answer,
            cited_source_ids=citations.cite(cited, (*retrieved, *draft.tool_sections)),
            # Only an answer takes the visitor anywhere: a static reply after a navigation leaves them where they are
            navigation=navigation,
        )
