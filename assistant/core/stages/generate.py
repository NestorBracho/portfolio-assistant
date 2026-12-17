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

The system prompt is rendered in two blocks, split at the template's first slot, so the provider can cache the fixed
one (AD-49). A cache read needs the whole prefix identical, so every call sends the same tools, the rewrite in the
right language included: that one is told it may not call them.
An answer that came back in the other language is asked for once more, with no tool allowed, as a rewrite of itself
(`core/answer_language`). That call is extra to the loop's, and it is held to the same cap and the same model budget;
when it cannot be made, fails or drifts again, the first answer stands. Each rewrite logs `answer_language`.
A later call that raises is re-raised as `StageFailed` carrying the turn with the calls already billed, so the runner
records them.
From phase 6 every call of the turn, the rewrite included, asks the model the router chose (`turn.routed_model`,
AD-53), with the same prompt, tools and citation contract; each later call of the loop sends the earlier calls' own
content back as the adapter returned it, thinking blocks unchanged (AD-28), and that content lives only in the loop.
On an answer cache hit (`turn.cached`, AD-50) the stage calls no model: it copies the stored answer, its cited ids and
the prompt version and hash that produced it, which `cache` already checked against the current index (AD-20).
"""

import json
import logging
import time
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from decimal import Decimal
from string import Template

from assistant.core import citations
from assistant.core.answer_language import REWRITE_NOTES, drifted, expected_language
from assistant.core.markup import escape
from assistant.core.memory import with_visit_labels
from assistant.core.messages import message_for
from assistant.core.page_events import (
    NOTE_SEPARATOR,
    READING_NOTES,
    render_reading_note,
    render_trigger,
    with_page_events,
)
from assistant.core.ports import (
    Clock,
    Exchange,
    LanguageModel,
    PromptBlocks,
    Section,
    ToolDefinition,
    ToolStep,
    Usage,
)
from assistant.core.pricing import Prices, priced_eur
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
# The one extra call that rewrites an answer in the other language
REWRITE_CALLS = 1
BUDGET_SECONDS = 60
# A later call with less budget left than this would only time out: the turn ends with `tool_limit` instead
MIN_CALL_SECONDS = 5

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class SystemPrompt:
    """Clio's system prompt template (its body, without front matter), its manual version and its hash (AD-8)."""

    version: str
    hash: str
    template: str


def split_at_first_slot(template: str) -> tuple[str, str]:
    """The template before its first slot, the same on every turn, and the rest (AD-49). An escaped `$$` is no slot."""
    for match in Template.pattern.finditer(template):
        if match['named'] or match['braced']:
            return template[: match.start()], template[match.start() :]
    return template, ''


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
        fixed, self._variable_template = split_at_first_slot(system_prompt.template)
        self._fixed_block = Template(fixed).substitute()
        self._tools: Mapping[str, Tool] = {tool.name: tool for tool in tools}
        self._definitions = tuple(definitions)
        self._prices = prices
        self._cap_eur = cap_eur
        self._budget_seconds = budget_seconds
        self._monotonic = monotonic

    def render(self, turn: Turn) -> PromptBlocks:
        # The page fields as every consumer reads them: "not given" when the input guardrail dropped one (AD-45)
        page = turn.page_fields()
        variable = Template(self._variable_template).substitute(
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
        return PromptBlocks(fixed=self._fixed_block, variable=variable)

    def _over_cap(self, turn: Turn, usages: tuple[Usage, ...]) -> bool:
        if self._cap_eur is None:
            return False
        knowledge_usages = () if turn.knowledge is None else turn.knowledge.usages
        # From phase 5 the input guardrail's own calls count too (AD-7, AD-45)
        spent = sum(
            (priced_eur(usage, self._prices) for usage in (*usages, *knowledge_usages, *turn.guard_usages)), Decimal(0)
        )
        return (turn.month_spend_eur or Decimal(0)) + spent >= self._cap_eur

    def __call__(self, turn: Turn) -> Continue | Reply:
        if turn.cached is not None:
            entry = turn.cached.entry
            return Continue(
                replace(
                    turn,
                    answer=entry.answer,
                    cited_source_ids=tuple(entry.cited_ids),
                    prompt_version=entry.prompt_version,
                    prompt_hash=entry.prompt_hash,
                )
            )
        system_prompt = self.render(turn)
        # A trigger turn has no question: the model reads the trigger's labelled note in its place (AD-38)
        asked = turn.question if turn.trigger is None else render_trigger(turn.trigger, turn.page_language)
        # A question asked from a part of the page, its fields dropped or not, opens with the server's note naming the
        # language to answer in: the question's, else the page's (AD-44, clio-v34). The note sits right before the
        # question, after any stored events' notes. A trigger turn is answered in the page's language
        language = (
            turn.page_language
            if turn.trigger is not None
            else expected_language(turn.question, turn.question_language, turn.page_language)
        )
        if turn.trigger is None and turn.reading_context() and language in READING_NOTES:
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
            return Reply(written(), message_for(reason, turn.page_language, turn.message_id.int), reason)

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
                    # The router's choice, the same on every call of the turn (AD-53)
                    model=turn.routed_model,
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
                text = completion.text
                if not cut_off and drifted(text, language):
                    rewritten, usages = self._rewritten(
                        turn, system_prompt, history, question, text, language, usages, started
                    )
                    text = rewritten or text
                return Continue(self._answered(written, turn, text, navigation, fallback=completion.text))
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
            # The call's own content goes back with its results, thinking blocks unchanged, and only inside this loop
            steps = (
                *steps,
                ToolStep(
                    text=completion.text,
                    uses=completion.tool_uses,
                    outputs=tuple(outputs),
                    replay=completion.replay,
                ),
            )
        raise AssertionError('the tool loop ends within its calls')  # pragma: no cover

    def _rewritten(
        self,
        turn: Turn,
        system_prompt: PromptBlocks,
        history: tuple[Exchange, ...],
        question: str,
        text: str,
        language: str,
        usages: tuple[Usage, ...],
        started: float,
    ) -> tuple[str | None, tuple[Usage, ...]]:
        """The answer written again in `language`, or None to keep the first, and the turn's usages, this call's
        included. It never raises: the visitor already has an answer."""

        def ended(outcome: str, rewritten: str | None = None) -> tuple[str | None, tuple[Usage, ...]]:
            # Names only, never the question or an answer
            logger.info(
                json.dumps(
                    {
                        'event': 'answer_language',
                        'expected': language,
                        'outcome': outcome,
                        'conversation_id': str(turn.conversation_id),
                        'message_id': str(turn.message_id),
                    }
                )
            )
            return rewritten, usages

        if self._over_cap(turn, usages):
            return ended('over_cap')
        timeout = self._budget_seconds - (self._monotonic() - started)
        if timeout < MIN_CALL_SECONDS:
            return ended('no_time')
        try:
            completion = self._model.complete(
                system_prompt,
                (*history, Exchange(question, text)),
                REWRITE_NOTES[language],
                tools=self._definitions,
                timeout=timeout,
                # A rewrite never acts; the tools go with it only to keep the cached prefix (AD-49)
                may_use_tools=False,
                model=turn.routed_model,
            )
        except Exception:
            return ended('failed')
        usages = (*usages, completion.usage)
        if completion.usage.stop_reason == CUT_OFF_STOP_REASON or not completion.text.strip():
            return ended('unusable')
        if drifted(completion.text, language):
            return ended('drifted_again')
        return ended('rewritten', completion.text)

    def _answered(
        self, written: Callable[..., Turn], turn: Turn, text: str, navigation: str | None, *, fallback: str
    ) -> Turn:
        """The turn with its answer. `fallback` is the model's first answer: its citations stand when a rewrite lost
        the marker."""
        answer, cited = citations.split(text)
        cited = cited or citations.split(fallback)[1]
        draft = written()
        retrieved = () if turn.knowledge is None else turn.knowledge.sections
        return replace(
            draft,
            answer=answer,
            cited_source_ids=citations.cite(cited, (*retrieved, *draft.tool_sections)),
            # Only an answer takes the visitor anywhere: a static reply after a navigation leaves them where they are
            navigation=navigation,
        )
