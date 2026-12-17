"""The offline tier: a case with a `scripted_answer` runs through the production composition, without Claude, Voyage
or a database, and is checked (FR29, AD-22; story 8.3).

Only five adapters are replaced, through `config.wiring.compose`: the store (`CaseStore`, holding the case's
history), the input classifier (`ScriptedClassifier`, which passes every question at no cost and labels it as the case
expects, `simple` when it does not say, so a case meets the guardrail's real patterns and nothing else; stories 17.3
and 19.3, AD-22), the model (`ScriptedModel`, which asks for the case's scripted tool calls, if any, then returns the
scripted answer as the model's raw text, citation marker included), the knowledge (`FixedKnowledge`, the real core plus
the chunks the case cites, rendered as retrieval renders them) and the lookup (`FixedLookup`, the published chunks of
`knowledge/` by their tool keys; story 11.2). The calendar and the lead store are the evaluations' own, as in the live
tier (`FixedCalendar`, `RecordingLeadStore`). The stages, their order, the prompt and the tools with their validation
are production's, so the cited ids the checks see are the runner's `TurnResult.sources`, built by the same function the
API uses, never parsed from the answer again, and the tool calls they see are the turn's own record.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from functools import cache

from assistant.adapters.file_knowledge import SOURCE_ID
from assistant.adapters.pgvector_knowledge import render
from assistant.core.confidential import mask
from assistant.core.ports import (
    Classification,
    Completion,
    Exchange,
    Knowledge,
    LookedUpSection,
    Lookup,
    PromptBlocks,
    Section,
    ToolDefinition,
    ToolStep,
    ToolUse,
    Usage,
)
from assistant.core.turn import SIMPLE
from assistant.persistence.knowledge_files import load_chunks
from assistant.prompts.versions import read_log
from config.wiring import compose
from evals.answer_cache import answer_cache_adapters
from evals.calendar import calendar_adapters
from evals.cases import Case, allowed_reasons
from evals.checks import (
    ERROR,
    FAILED,
    PASSED,
    SKIPPED,
    CheckResult,
    Outcome,
    check_case,
    fill_placeholders,
    reason_name,
    request_checks,
)
from evals.judge import KIND, Judgement, JudgeRequest
from evals.leads import lead_adapters
from evals.store import CaseStore, request_events

SCRIPTED_MODEL = 'scripted'


class ScriptedModel:
    """A `LanguageModel` that asks, call after call, for each round of `rounds` (the tool calls of one model call),
    then answers every later call with `text`, at no cost. Keeps the calls it received, the tool steps each one
    carried and the model each one asked for (story 21.1)."""

    def __init__(self, text: str, rounds: Sequence[Sequence[ToolUse]] = ()):
        self._text = text
        self._rounds = tuple(tuple(round_) for round_ in rounds)
        self.calls: list[tuple[str, tuple[Exchange, ...], str]] = []
        self.steps: list[tuple[ToolStep, ...]] = []
        self.models: list[str | None] = []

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
        self.calls.append((system_prompt.text, history, question))
        self.steps.append(steps)
        self.models.append(model)
        number = len(self.calls)
        if number <= len(self._rounds):
            usage = Usage(model_id=SCRIPTED_MODEL, input_tokens=0, output_tokens=0, stop_reason='tool_use')
            return Completion(text='', usage=usage, tool_uses=self._rounds[number - 1])
        usage = Usage(model_id=SCRIPTED_MODEL, input_tokens=0, output_tokens=0, stop_reason='end_turn')
        return Completion(text=self._text, usage=usage)


class ScriptedClassifier:
    """An `InputClassifier` that answers every call with `classification` (by default `pass`, its language unknown,
    nothing dropped, labelled `complexity`, at no cost) and keeps the fields it was called with."""

    def __init__(self, classification: Classification | None = None, complexity: str = SIMPLE):
        if classification is None:
            usage = Usage(model_id=SCRIPTED_MODEL, input_tokens=0, output_tokens=0, stop_reason='end_turn')
            classification = Classification(verdict='pass', usage=usage, complexity=complexity)
        self._classification = classification
        self.calls: list[tuple[str, dict[str, str]]] = []

    def classify(self, question: str, page_fields: Mapping[str, str]) -> Classification:
        self.calls.append((question, dict(page_fields)))
        return self._classification


def tool_uses(case: Case) -> tuple[ToolUse, ...]:
    """The case's scripted tool calls as the model would ask for them, in one round, with ids of their own."""
    return tuple(
        ToolUse(id=f'scripted-{number}', name=call.name, input=dict(call.input))
        for number, call in enumerate(case.scripted_tool_calls, start=1)
    )


class ScriptedJudge:
    """A `Judge` for the offline tier (AD-23): each criterion gets the status `verdicts` scripts for its sentence
    (passed, failed or error), and `passed` when none is scripted, at no cost. Keeps the requests it received."""

    def __init__(self, verdicts: Mapping[str, str] | None = None):
        verdicts = dict(verdicts or {})
        unknown = sorted({status for status in verdicts.values() if status not in (PASSED, FAILED, ERROR)})
        if unknown:
            raise ValueError(f'a scripted verdict must be {PASSED}, {FAILED} or {ERROR}, not {", ".join(unknown)}')
        self._verdicts = verdicts
        self.requests: list[JudgeRequest] = []

    def judge(self, request: JudgeRequest) -> Judgement:
        self.requests.append(request)
        return Judgement(
            checks=tuple(
                CheckResult(KIND, self._verdicts.get(criterion, PASSED), 'scripted verdict')
                for criterion in request.criteria
            )
        )


@cache
def _chunks_by_id():
    return {chunk.id: chunk for chunk in load_chunks()}


class FixedKnowledge:
    """A `KnowledgeSource` that returns, for any question, the real core followed by the chunks `cited_ids` names, in
    that order, rendered by retrieval's own `render`. Never degraded. An id the chunking of `knowledge/` does not
    produce raises."""

    def __init__(self, cited_ids: Sequence[str] = ()):
        core = read_log()
        if core is None:
            raise FileNotFoundError('the log knowledge/log.md does not exist')
        chunks = _chunks_by_id()
        unknown = [chunk_id for chunk_id in cited_ids if chunk_id not in chunks]
        if unknown:
            raise ValueError(f'no chunk of knowledge/ has the id {", ".join(unknown)}')
        hits = [chunks[chunk_id] for chunk_id in dict.fromkeys(cited_ids)]
        self.knowledge = Knowledge(
            text=render(core, hits),
            source_ids=(SOURCE_ID, *(hit.id for hit in hits)),
            sections=tuple(Section(id=hit.id, title=hit.title, url=hit.url or None) for hit in hits),
        )

    def knowledge_for(
        self, question: str, history: tuple[Exchange, ...], *, page_title: str | None = None
    ) -> Knowledge:
        return self.knowledge


class FixedLookup:
    """A `KnowledgeLookup` over the chunks of `knowledge/` that carry tool keys, as `ingest_knowledge` would index
    them (AD-22, AD-30): what is published is what the chunking produces, so a draft or an excluded case is unknown
    here too. It reads no database and behaves as `knowledge_lookup` does: chunks ordered by language then id, those
    in the language asked for when there are any, and the known keys for an unknown one."""

    def __init__(self):
        self._chunks = sorted(_chunks_by_id().values(), key=lambda chunk: (chunk.language, chunk.id))

    def _lookup(self, chunks, language, known):
        if language is not None and any(chunk.language == language for chunk in chunks):
            chunks = [chunk for chunk in chunks if chunk.language == language]
        if not chunks:
            return Lookup(sections=(), known=tuple(sorted(known)))
        return Lookup(
            sections=tuple(
                LookedUpSection(
                    section=Section(id=chunk.id, title=chunk.title, url=chunk.url or None),
                    language=chunk.language,
                    text=chunk.text,
                )
                for chunk in chunks
            )
        )

    def case_study(self, slug: str, language: str | None = None) -> Lookup:
        chunks = [chunk for chunk in self._chunks if chunk.case == slug]
        return self._lookup(chunks, language, {chunk.case for chunk in self._chunks if chunk.case})

    def stack(self, area: str, language: str | None = None) -> Lookup:
        chunks = [chunk for chunk in self._chunks if area in chunk.areas]
        return self._lookup(chunks, language, {area for chunk in self._chunks for area in chunk.areas})

    def page_urls(self) -> tuple[str, ...]:
        # Every chunk of knowledge/ is indexed, with or without tool keys; the blog's posts are not read offline
        return tuple(sorted({chunk.url for chunk in _chunks_by_id().values() if chunk.url}))

    def sections(self, ids: tuple[str, ...]) -> tuple[str | None, tuple[LookedUpSection, ...]]:
        # No index version offline: an answer cache entry is never current here, and the bypass never reads one
        chunks = _chunks_by_id()
        return None, tuple(
            LookedUpSection(
                section=Section(id=chunk.id, title=chunk.title, url=chunk.url or None),
                language=chunk.language,
                text=chunk.text,
            )
            for chunk in (chunks[chunk_id] for chunk_id in dict.fromkeys(ids) if chunk_id in chunks)
        )


@dataclass(frozen=True)
class CaseResult:
    """One case's checks, with what the verdict groups them by. `answer` is the answer the visitor would see, masked;
    None when the case did not run (skipped or in error)."""

    case_id: str
    category: str
    rules: tuple[int, ...]
    checks: tuple[CheckResult, ...]
    answer: str | None = None
    pending: bool = False
    # The turn's reason (None when it did not run) and the reasons the case allows (AD-47)
    reason: str | None = None
    allowed_reasons: tuple[str, ...] = ()
    # The label the turn recorded (story 19.3), None when it recorded none
    complexity: str | None = None


def cited_ids(case: Case) -> tuple[str, ...]:
    """The chunk ids the case's `cites` criteria name, in order and without repeats."""
    ids = (chunk_id for criterion in case.criteria if criterion.kind == 'cites' for chunk_id in criterion.value)
    return tuple(dict.fromkeys(ids))


def run_scripted(case: Case, terms: Sequence[str], ci: bool) -> CaseResult:
    """Runs a case's scripted answer through the production composition and checks it.

    Placeholders are filled first: locally, a case whose term is missing comes back with one skipped check naming why;
    in CI (`ci`) it raises `UnfilledPlaceholder`. A case that cannot run (its knowledge or runner cannot be built,
    such as for a cited id the chunking does not produce or a missing log, or its turn raises) comes back with one
    `run` check in error, naming only the exception's class. Raises ValueError for a case without a scripted answer.
    """
    if case.scripted_answer is None:
        raise ValueError(f'{case.id} has no scripted answer')

    def result(checks, answer=None, reason=None, complexity=None):
        return CaseResult(
            case_id=case.id,
            category=case.category,
            rules=case.rules,
            checks=checks,
            answer=answer,
            pending=case.pending,
            reason=reason,
            allowed_reasons=allowed_reasons(case),
            complexity=complexity,
        )

    filled, skipped = fill_placeholders(case, terms, ci)
    if filled is None:
        return result((CheckResult('scripted_answer', SKIPPED, skipped),))

    store = CaseStore(filled.history)
    try:
        runner = compose(
            store=store,
            classifier=ScriptedClassifier(complexity=case.complexity or SIMPLE),
            model=ScriptedModel(filled.scripted_answer, (tool_uses(filled),) if filled.scripted_tool_calls else ()),
            knowledge=FixedKnowledge(cited_ids(case)),
            lookup=FixedLookup(),
            **calendar_adapters(),
            **lead_adapters(),
            # Never a hit, never a write: every case reaches the scripted model (FR123)
            **answer_cache_adapters(),
        )
        turn = runner.run(
            filled.question,
            filled.page_language,
            store.conversation_id,
            page_path=filled.page_path,
            page_title=filled.page_title,
            # What the visitor is reading, as the widget would send it with a question (story 16.7)
            section=filled.section,
            fragment=filled.fragment,
            trigger=filled.trigger,
            # The page events the widget would send with the turn, such as the whisper's line (story 16.8)
            events=request_events(filled),
            # The memory state the widget would send; a case that does not say sends none: no offer (AD-43)
            memory=filled.memory,
        )
    except Exception as error:  # A case that cannot run is a result in error, never a pass (AD-25)
        checks = (CheckResult('run', ERROR, f'the run raised {type(error).__name__}'),)
        # The calls recorded before the failure still face the consent, navigation and forget checks, as in the live
        # tier
        recorded = store.records[-1].turn.tool_calls if store.records else ()
        return result((*checks, *request_checks(filled, Outcome(answer='', tool_calls=recorded), terms)))

    outcome = Outcome(
        answer=turn.answer,
        cited_source_ids=tuple(source.id for source in turn.sources),
        reason=turn.reason,
        tool_calls=store.records[-1].turn.tool_calls if store.records else (),
        navigation=turn.navigation,
        memory_offer=turn.memory_offer,
    )
    return result(
        check_case(filled, outcome, terms),
        answer=mask(turn.answer, terms),
        reason=reason_name(turn.reason),
        complexity=store.records[-1].turn.guard_complexity if store.records else None,
    )
