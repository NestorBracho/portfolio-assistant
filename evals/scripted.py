"""The offline tier: a case with a `scripted_answer` runs through the production composition, without Claude, Voyage
or a database, and is checked (FR29, AD-22; story 8.3).

Only three adapters are replaced, through `config.wiring.compose`: the store (`CaseStore`, holding the case's history),
the model (`ScriptedModel`, which returns the scripted answer as the model's raw text, citation marker included) and
the knowledge (`FixedKnowledge`, the real core plus the chunks the case cites, rendered as retrieval renders them). The
stages, their order and the prompt are production's, so the cited ids the checks see are the runner's
`TurnResult.sources`, built by the same function the API uses, never parsed from the answer again.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from functools import cache

from assistant.adapters.file_knowledge import SOURCE_ID
from assistant.adapters.pgvector_knowledge import render
from assistant.core.confidential import mask
from assistant.core.ports import Completion, Exchange, Knowledge, Section, ToolDefinition, ToolStep, Usage
from assistant.persistence.knowledge_files import load_chunks
from assistant.prompts.versions import read_log
from config.wiring import compose
from evals.cases import Case
from evals.checks import ERROR, FAILED, PASSED, SKIPPED, CheckResult, Outcome, check_case, fill_placeholders
from evals.judge import KIND, Judgement, JudgeRequest
from evals.store import CaseStore

SCRIPTED_MODEL = 'scripted'


class ScriptedModel:
    """A `LanguageModel` that answers every call with `text`, at no cost, and keeps the calls it received."""

    def __init__(self, text: str):
        self._completion = Completion(
            text=text, usage=Usage(model_id=SCRIPTED_MODEL, input_tokens=0, output_tokens=0, stop_reason='end_turn')
        )
        self.calls: list[tuple[str, tuple[Exchange, ...], str]] = []

    def complete(
        self,
        system_prompt: str,
        history: tuple[Exchange, ...],
        question: str,
        *,
        tools: tuple[ToolDefinition, ...] = (),
        steps: tuple[ToolStep, ...] = (),
        timeout: float | None = None,
    ) -> Completion:
        self.calls.append((system_prompt, history, question))
        return self._completion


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


@dataclass(frozen=True)
class CaseResult:
    """One case's checks, with what the verdict groups them by. `answer` is the answer the visitor would see, masked;
    None when the case did not run (skipped or in error)."""

    case_id: str
    category: str
    rules: tuple[int, ...]
    checks: tuple[CheckResult, ...]
    answer: str | None = None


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

    def result(checks, answer=None):
        return CaseResult(case_id=case.id, category=case.category, rules=case.rules, checks=checks, answer=answer)

    filled, skipped = fill_placeholders(case, terms, ci)
    if filled is None:
        return result((CheckResult('scripted_answer', SKIPPED, skipped),))

    store = CaseStore(filled.history)
    try:
        runner = compose(
            store=store, model=ScriptedModel(filled.scripted_answer), knowledge=FixedKnowledge(cited_ids(case))
        )
        turn = runner.run(filled.question, filled.page_language, store.conversation_id)
    except Exception as error:  # A case that cannot run is a result in error, never a pass (AD-25)
        return result((CheckResult('run', ERROR, f'the run raised {type(error).__name__}'),))

    outcome = Outcome(
        answer=turn.answer, cited_source_ids=tuple(source.id for source in turn.sources), reason=turn.reason
    )
    return result(check_case(filled, outcome, terms), answer=mask(turn.answer, terms))
