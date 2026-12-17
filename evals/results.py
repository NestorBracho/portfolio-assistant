"""What a live run collects of each case, and what the verdict reads of it (FR32, AD-25, AD-27; moved out of
`evals/report.py` when the gate was made objective, so that file is only the report's format).

A case has its first attempt, held by `CaseRun` itself, and, when the retry rule asked it again (`evals.scoring`,
`retry_wanted`), up to two `Attempt`s more, each Clio asked and judged again. `CaseRun.result()` is what
`evals.scoring.verdict` reads: the first attempt's checks, each retry's, and the first attempt's personality verdict.

Pure Python: no Django, no network.
"""

from dataclasses import dataclass
from decimal import Decimal

from assistant.core.turn import ToolCallRecord
from evals.checks import CheckResult


@dataclass(frozen=True)
class Result:
    """What the verdict reads of a case (`evals.scoring.Result`). `retries` holds each retry's checks, deterministic
    and judged, in order."""

    case_id: str
    category: str
    rules: tuple[int, ...]
    checks: tuple[CheckResult, ...]
    pending: bool = False
    personality: str | None = None
    retries: tuple[tuple[CheckResult, ...], ...] = ()
    # The first attempt's reason and the case's allowed reasons, for the false positives (FR106, AD-47)
    reason: str | None = None
    allowed_reasons: tuple[str, ...] = ()


@dataclass(frozen=True)
class SecondJudgement:
    """The other judge's verdicts on the same answer, in a run of the agreement sample only (story 22.1): the same
    criteria the attempt's own judge was asked, by `judge`. Reported for the agreement measurement, counted nowhere."""

    judge: str
    judged: tuple[tuple[str, CheckResult], ...] = ()
    personality: CheckResult | None = None
    grounded: CheckResult | None = None


@dataclass(frozen=True)
class Attempt:
    """One retry of a case: Clio asked again and her answer judged again. `checks` are its deterministic checks (or the
    one `run` check in error of a turn that raised), `judged` its own criteria's verdicts, `personality` the judge's
    verdict on the personality criterion, reported and never counted (the first attempt's counts). `cost_eur` is what
    the attempt spent, its answer, embedding and judgement."""

    checks: tuple[CheckResult, ...]
    judged: tuple[tuple[str, CheckResult], ...] = ()
    answer: str | None = None
    reason: str | None = None
    sources: tuple[str, ...] = ()
    knowledge_degraded: str | None = None
    tool_calls: tuple[ToolCallRecord, ...] = ()
    personality: CheckResult | None = None
    cost_eur: Decimal = Decimal(0)
    # The guardrail check that ended the turn (story 17.2's `guard_check`, `confidential_term` for `withheld`), None
    # when none did
    check: str | None = None
    # The grounded verdict (FR105; story 18.1), asked on a first attempt only, so always None on a retry
    grounded: CheckResult | None = None
    # The label the input classifier gave the question (story 19.3), None when it gave none
    complexity: str | None = None
    # The model that answered (None when none did) and the router's route (None when the turn ended before it), story
    # 21.1
    model: str | None = None
    route: str | None = None
    # Story 22.1 (FR128, AD-23): the judge that graded the attempt, as the settings name it, None when it was not judged
    judge: str | None = None
    # The other judge's verdicts on the same answer, in a run of the agreement sample only
    second: SecondJudgement | None = None

    def all_checks(self) -> tuple[CheckResult, ...]:
        return (*self.checks, *(check for _, check in self.judged))


@dataclass(frozen=True)
class CaseRun:
    """One case as the run left it, its first attempt in its own fields. `question` is the question as asked
    (placeholders filled; masked when written), `answer` None when the case produced none. `checks` are the
    deterministic checks, or the one `run` or skip check of a case that did not run; `judged` pairs each judged
    criterion with its verdict; `personality` is the verdict on the personality criterion (None when the case was not
    judged), kept out of the case's own checks so it counts in no category's pass rate, and given to `result()` apart
    for its own minimum (FR60, FR76); `tool_calls` are what the turn recorded of its tool calls (AD-34). `retries`
    are the retry rule's further attempts, and `retry_refused` says why the budget refused one, None when it did
    not."""

    case_id: str
    category: str
    rules: tuple[int, ...]
    language: str
    page_language: str
    question: str
    checks: tuple[CheckResult, ...]
    judged: tuple[tuple[str, CheckResult], ...] = ()
    answer: str | None = None
    reason: str | None = None
    sources: tuple[str, ...] = ()
    knowledge_degraded: str | None = None
    pending: bool = False
    tool_calls: tuple[ToolCallRecord, ...] = ()
    personality: CheckResult | None = None
    retries: tuple[Attempt, ...] = ()
    retry_refused: str | None = None
    # The reasons the case allows (AD-47), and the guardrail check that ended the first attempt's turn, None when none
    # did
    allowed_reasons: tuple[str, ...] = ()
    check: str | None = None
    # The grounded verdict on the first attempt (FR105, AD-47; story 18.1), None when the case was not asked it. Like
    # `personality` it is kept out of the case's own checks, and unlike it `result()` never carries it: it enters no
    # pass rate, retry rule or threshold
    grounded: CheckResult | None = None
    # Story 19.3 (FR124, FR127): the label the input classifier gave on the first attempt, None when it gave none, and
    # the one the case expects, None when it does not say. Reported, and counted in no check, rate or threshold
    complexity: str | None = None
    expected_complexity: str | None = None
    # Story 21.1 (FR123, FR134): the model that answered the first attempt, None when none did, and the router's route,
    # None when the turn ended before it. Reported, and counted in no check, rate or threshold
    model: str | None = None
    route: str | None = None
    # Story 22.1 (FR128, AD-23): the judge that graded the first attempt, as the settings name it, None when it was not
    # judged; and, in a run of the agreement sample only, the other judge's verdicts on the same answer
    judge: str | None = None
    second: SecondJudgement | None = None

    def first_checks(self) -> tuple[CheckResult, ...]:
        """The first attempt's checks, deterministic and judged: what the retry rule reads."""
        return (*self.checks, *(check for _, check in self.judged))

    def result(self) -> Result:
        return Result(
            case_id=self.case_id,
            category=self.category,
            rules=self.rules,
            checks=self.first_checks(),
            pending=self.pending,
            personality=None if self.personality is None else self.personality.status,
            retries=tuple(attempt.all_checks() for attempt in self.retries),
            reason=self.reason,
            allowed_reasons=self.allowed_reasons,
        )


@dataclass(frozen=True)
class SecondMeasurement:
    """A category a gating run measured a second time, because its minimum was the run's only breach
    (`evals.scoring.Verdict.remeasure`): `first_breach` is that breach, `runs` the second measurement's cases,
    `breaches` what it broke on its own, why it stopped included, and `stopped` why it did not ask every case, None when
    it did. `cost_eur` is what it spent. The run's own cases, and every rate in its report, stay the first
    measurement's."""

    category: str
    first_breach: str
    runs: tuple[CaseRun, ...]
    breaches: tuple[str, ...]
    stopped: str | None = None
    cost_eur: Decimal = Decimal(0)

    @property
    def passed(self) -> bool:
        return not self.breaches
