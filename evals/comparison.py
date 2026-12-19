"""The paired comparison of the two models on the complex cases (FR127, FR128, AD-27, AD-53; story 22.4).

`compare_models` asks each case whose expected complexity is `complex` with the router on: the strong arm. A case is
paired when the router sent that turn to the strong model (route `complex`, the model called), which is what "a case
the classifier labels complex" means for the router; the same case is then asked with the router off, the cheap arm,
and both answers are judged by one judge, the strong judge (`EVAL_JUDGE_MODEL_STRONG`), so a difference between the
arms is the model's and not the judge's. A case the router did not send to the strong model is reported unpaired, with
its reason, and costs no cheap turn and no judgement.

This module is the part that holds no Django and no network: the pairing (`compare`), the report a run writes
(`build_report`), the pooling of one or several runs' reports (`pool`, which gives a run's own figures too), the
one-sided two-proportion test (`two_proportion_test`) and the Markdown both are printed as. `compare` is given the
two things that call a provider, `answer(case, arm)` and `judge(answered)`, so the offline tier scripts them.

FR127's conditions 1 to 4, pooled over the runs (`pool`):
  1. both arms judged by one judge (`single_judge`);
  2. ten or more cases labelled complex in each run (`complex_per_run`), of a suite of twelve or more, six per
     language (`complex_cases`);
  3. the strong arm's pass rate on the `facts` criteria (the case's own judged criteria, in `facts` cases) or on
     `grounded` higher than the cheap arm's under a one-sided 90 % test on the difference of two proportions, the
     pooled-variance z test: z = (p1 - p2) / sqrt(p (1 - p) (1/n1 + 1/n2)), p the pooled proportion, a gain when z
     is above the normal distribution's 90th percentile (1.2816);
  4. the personality criterion passing no less often with the strong model than with the cheap one (the point rates).
Conditions 5 and 6 (every category's threshold with the router on, and the replay's net cost) are measured by the
router-on runs of `run_evals` and by `replay_conversations`, never here.

Only pass and fail count in a proportion: a verdict in error (a judge that failed) or not judged (the grounded
criterion of a guardrail's fixed reply) is counted apart. A pair counts only when both arms were answered by their
own model and neither turn raised (`counted_pair`): otherwise its verdicts, cost and latency all stay out, and it is
counted among the excluded pairs, so both arms are always measured on the same questions.

The test treats every criterion as an independent trial, as FR127 states it, though the runs repeat the same cases
and a case has several criteria; its p-value is therefore optimistic, and a gain near the critical value deserves the
caution ADR 12 records with it.
"""

import math
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from decimal import Decimal
from statistics import NormalDist

from assistant.core.confidential import mask
from assistant.core.turn import COMPLEX, ROUTE_COMPLEX
from evals.checks import ERROR, FAILED, PASSED, SKIPPED, CheckResult
from evals.guardrail_timing import percentile

FORMAT = 1
KIND = 'model_comparison'
COMPLETE = 'complete'
PARTIAL = 'partial'
STRONG = 'strong'
CHEAP = 'cheap'
ARMS = (STRONG, CHEAP)
FACTS = 'facts'
CONFIDENCE = 0.90
# FR127 condition 2: each run labels at least ten cases complex, of a suite of twelve, six in each language
MIN_COMPLEX_PER_RUN = 10
MIN_COMPLEX_CASES = 12
MIN_COMPLEX_PER_LANGUAGE = 6
LANGUAGES = ('es', 'en')
VERDICTS = {PASSED: 'pass', FAILED: 'fail', ERROR: 'error', SKIPPED: 'not_judged'}
COUNTED = ('pass', 'fail', 'error', 'not_judged')


class ComparisonReportError(ValueError):
    """A report `pool` cannot read: not a comparison report, another format, or runs of other models or judges."""


@dataclass(frozen=True)
class Answered:
    """What one arm's turn left, before the judge. `criteria` are what the judge is asked (the case's own, grounded,
    personality); `preset` the verdicts given without the judge (grounded not judged on a fixed reply, or every
    criterion in error when the turn raised); `request` what the judge reads, None when there is nothing to judge.
    `cost_eur` is the turn's spend (answer, classifier, embedding), `latency_ms` its time, None when it raised."""

    model: str | None
    route: str | None
    complexity: str | None
    answer: str | None
    reason: str | None
    checks: tuple[CheckResult, ...]
    cost_eur: Decimal
    latency_ms: float | None
    criteria: tuple[str, ...] = ()
    request: object | None = None
    preset: tuple[tuple[str, CheckResult], ...] = ()


@dataclass(frozen=True)
class Judged:
    """The judge's verdicts on one arm, split as `run_evals` splits them, and what judging it cost."""

    judged: tuple[tuple[str, CheckResult], ...]
    grounded: CheckResult | None
    personality: CheckResult | None
    cost_eur: Decimal


@dataclass(frozen=True)
class Arm:
    """One arm of a case: its turn and, when the case is paired, its judgement (`judged` None otherwise)."""

    answered: Answered
    judged: Judged | None = None


@dataclass(frozen=True)
class Pair:
    """A case of the comparison. `unpaired` says why there is no cheap arm, None when the case is paired."""

    case_id: str
    category: str
    language: str
    question: str
    strong: Arm
    cheap: Arm | None = None
    unpaired: str | None = None


def _raised(checks) -> CheckResult | None:
    """The `run` check in error of a turn that raised, None when it did not."""
    return next((check for check in checks if check.kind == 'run' and check.status == ERROR), None)


def unpaired_reason(answered: Answered, strong_model: str) -> str | None:
    """Why the strong arm's turn does not pair the case, None when the router sent it to the strong model and the
    turn ended without raising."""
    raised = _raised(answered.checks)
    if raised is not None:
        return f'the strong arm raised: {raised.detail}'
    if answered.model is None:
        return f'no model answered the strong arm: reason {answered.reason}, route {answered.route}'
    if answered.route != ROUTE_COMPLEX or answered.model != strong_model:
        return f'not answered by the strong model: route {answered.route}, label {answered.complexity}'
    return None


def compare(
    cases: Iterable,
    answer: Callable[[object, str], Answered],
    judge: Callable[[Answered], Judged],
    *,
    strong_model: str,
    into: list[Pair],
) -> None:
    """Asks each case, the strong arm first, and the cheap arm only when the strong one pairs it; both arms of a pair
    are judged by `judge`, the one judge of the run. Each case is added to `into` as it ends, so a failure keeps what
    ran: a pair a failure leaves incomplete is added unpaired, its strong turn kept, before whatever `answer` or
    `judge` raised (`BudgetExceeded` included) is raised again."""
    for case in cases:
        strong = answer(case, STRONG)
        base = {'case_id': case.id, 'category': case.category, 'language': case.language}
        reason = unpaired_reason(strong, strong_model)
        if reason is not None:
            into.append(Pair(**base, question=case.question, strong=Arm(strong), unpaired=reason))
            continue
        try:
            cheap = answer(case, CHEAP)
            arms = Arm(strong, judge(strong)), Arm(cheap, judge(cheap))
        except BaseException as error:
            stopped = f'stopped before the pair was complete: {type(error).__name__}'
            into.append(Pair(**base, question=case.question, strong=Arm(strong), unpaired=stopped))
            raise
        into.append(Pair(**base, question=case.question, strong=arms[0], cheap=arms[1]))


# The report of one run


def _eur(amount) -> float:
    return float(round(Decimal(amount), 6))


def _verdict(check: CheckResult | None) -> dict | None:
    return None if check is None else {'verdict': VERDICTS[check.status], 'reason': check.detail}


def _arm_entry(arm: Arm, judge_model: str) -> dict:
    answered, judged = arm.answered, arm.judged
    return {
        'model': answered.model,
        'route': answered.route,
        'complexity': answered.complexity,
        'answer': answered.answer,
        'reason': answered.reason,
        'checks': [
            {'kind': check.kind, 'verdict': VERDICTS[check.status], 'detail': check.detail} for check in answered.checks
        ],
        'cost_eur': _eur(answered.cost_eur),
        'latency_ms': None if answered.latency_ms is None else round(answered.latency_ms),
        'judge': None if judged is None else judge_model,
        'judging_eur': None if judged is None else _eur(judged.cost_eur),
        'judged': None
        if judged is None
        else [{'criterion': criterion, **_verdict(check)} for criterion, check in judged.judged],
        'grounded': None if judged is None else _verdict(judged.grounded),
        'personality': None if judged is None else _verdict(judged.personality),
    }


def _case_entry(pair: Pair, judge_model: str) -> dict:
    return {
        'id': pair.case_id,
        'category': pair.category,
        'language': pair.language,
        'question': pair.question,
        'paired': pair.unpaired is None,
        'unpaired': pair.unpaired,
        'labelled_complex': pair.strong.answered.complexity == COMPLEX,
        'arms': {
            STRONG: _arm_entry(pair.strong, judge_model),
            CHEAP: None if pair.cheap is None else _arm_entry(pair.cheap, judge_model),
        },
    }


def build_report(
    *,
    version: dict,
    pairs: Sequence[Pair],
    asked: Sequence,
    skipped: Sequence[str],
    spend: dict,
    started_at: str,
    duration_seconds: float,
    stopped: str | None,
    terms: Sequence[str],
) -> dict:
    """The run's JSON report, every string masked with `terms`. `asked` are the cases the run set out to ask (for the
    suite's makeup), `skipped` the ids of those it could not (a placeholder without a term)."""
    judge_model = version['judge_model']
    makeup = {language: sum(1 for case in asked if case.language == language) for language in LANGUAGES}
    report = {
        'kind': KIND,
        'format': FORMAT,
        'status': PARTIAL if stopped else COMPLETE,
        'stopped': stopped,
        'started_at': started_at,
        'duration_seconds': round(duration_seconds, 1),
        'version': {**version, 'complex_cases': makeup},
        'skipped': list(skipped),
        'cases': [_case_entry(pair, judge_model) for pair in pairs],
        'spend': spend,
    }
    return _masked(report, terms)


def _masked(value, terms):
    if isinstance(value, str):
        return mask(value, terms)
    if isinstance(value, dict):
        return {key: _masked(item, terms) for key, item in value.items()}
    if isinstance(value, list | tuple):
        return [_masked(item, terms) for item in value]
    return value


# The statistics


@dataclass(frozen=True)
class ProportionTest:
    """The one-sided test that the strong arm's pass rate is higher than the cheap arm's. `z` and `p_value` are None
    when it cannot be measured: an arm with nothing counted, or every verdict the same on both arms."""

    strong_passed: int
    strong_total: int
    cheap_passed: int
    cheap_total: int
    z: float | None
    p_value: float | None
    critical: float
    gain: bool

    @property
    def strong_rate(self) -> float | None:
        return self.strong_passed / self.strong_total if self.strong_total else None

    @property
    def cheap_rate(self) -> float | None:
        return self.cheap_passed / self.cheap_total if self.cheap_total else None


def two_proportion_test(
    strong_passed: int, strong_total: int, cheap_passed: int, cheap_total: int, confidence: float = CONFIDENCE
) -> ProportionTest:
    """The pooled-variance z test of `strong rate > cheap rate`, one-sided at `confidence`."""
    for passed, total in ((strong_passed, strong_total), (cheap_passed, cheap_total)):
        if not 0 <= passed <= total:
            raise ValueError(f'{passed} passed of {total} is not a proportion')
    critical = NormalDist().inv_cdf(confidence)
    z = p_value = None
    if strong_total and cheap_total:
        pooled = (strong_passed + cheap_passed) / (strong_total + cheap_total)
        variance = pooled * (1 - pooled) * (1 / strong_total + 1 / cheap_total)
        if variance > 0:
            z = (strong_passed / strong_total - cheap_passed / cheap_total) / math.sqrt(variance)
            p_value = 1 - NormalDist().cdf(z)
    return ProportionTest(
        strong_passed, strong_total, cheap_passed, cheap_total, z, p_value, critical, z is not None and z > critical
    )


def _counts() -> dict:
    return dict.fromkeys(COUNTED, 0)


@dataclass(frozen=True)
class Pooled:
    """FR127's conditions 1 to 4 over one or more runs' reports."""

    runs: int
    judges: tuple[str, ...]
    complex_cases: dict
    complex_per_run: tuple[int, ...]
    paired_per_run: tuple[int, ...]
    facts: ProportionTest
    grounded: ProportionTest
    counts: dict
    cost_eur: dict
    cost_per_case_eur: dict
    p95_ms: dict
    judging_eur: Decimal
    partial_runs: int
    excluded_pairs: int = 0

    @property
    def single_judge(self) -> bool:
        return len(self.judges) == 1

    @property
    def enough_complex(self) -> bool:
        suite = self.complex_cases
        return (
            bool(self.complex_per_run)
            and all(count >= MIN_COMPLEX_PER_RUN for count in self.complex_per_run)
            and sum(suite.values()) >= MIN_COMPLEX_CASES
            and all(suite.get(language, 0) >= MIN_COMPLEX_PER_LANGUAGE for language in LANGUAGES)
        )

    def rate(self, arm: str, kind: str) -> float | None:
        counts = self.counts[arm][kind]
        total = counts['pass'] + counts['fail']
        return counts['pass'] / total if total else None

    @property
    def personality_holds(self) -> bool | None:
        strong, cheap = self.rate(STRONG, 'personality'), self.rate(CHEAP, 'personality')
        return None if strong is None or cheap is None else strong >= cheap

    @property
    def gain(self) -> bool:
        return self.facts.gain or self.grounded.gain

    @property
    def conditions_hold(self) -> bool:
        """Conditions 1 to 4 together, and every run complete."""
        return (
            self.single_judge
            and self.enough_complex
            and self.gain
            and bool(self.personality_holds)
            and not self.partial_runs
        )


def counted_pair(case: dict, version: dict) -> bool:
    """Whether a paired case's two arms count: each answered by its own model, and neither turn raised."""
    models = {STRONG: version['strong_model'], CHEAP: version['cheap_model']}
    for arm in ARMS:
        entry = case['arms'][arm]
        if entry is None or entry['model'] != models[arm]:
            return False
        if any(check['kind'] == 'run' and check['verdict'] == 'error' for check in entry['checks']):
            return False
    return True


def _check_report(report: dict, first: dict | None) -> None:
    if not isinstance(report, dict) or report.get('kind') != KIND:
        raise ComparisonReportError('not a comparison report (compare_models)')
    if report.get('format') != FORMAT:
        raise ComparisonReportError(f'format {report.get("format")}, but this command reads format {FORMAT}')
    if first is not None:
        for key in ('cheap_model', 'strong_model', 'judge_model', 'judge_instructions_sha256'):
            if report['version'].get(key) != first['version'].get(key):
                raise ComparisonReportError(
                    f'runs of different {key}s ({first["version"].get(key)} and {report["version"].get(key)}) '
                    'cannot be pooled'
                )


def pool(reports: Sequence[dict]) -> Pooled:
    """Pools the runs' reports: every count is read again from the cases, never from a figure a report printed."""
    if not reports:
        raise ComparisonReportError('no report to pool')
    for report in reports:
        _check_report(report, reports[0])
    counts = {arm: {kind: _counts() for kind in (FACTS, 'grounded', 'personality')} for arm in ARMS}
    cost = {arm: Decimal(0) for arm in ARMS}
    latencies = {arm: [] for arm in ARMS}
    judges, complex_per_run, paired_per_run = set(), [], []
    judging, paired_total, excluded = Decimal(0), 0, 0
    for report in reports:
        cases = report['cases']
        complex_per_run.append(sum(1 for case in cases if case['labelled_complex']))
        paired = [case for case in cases if case['paired']]
        paired_per_run.append(len(paired))
        for case in paired:
            if not counted_pair(case, report['version']):
                excluded += 1
                continue
            for arm in ARMS:
                entry = case['arms'][arm]
                judges.add(entry['judge'])
                judging += Decimal(str(entry['judging_eur'] or 0))
                cost[arm] += Decimal(str(entry['cost_eur']))
                if entry['latency_ms'] is not None:
                    latencies[arm].append(entry['latency_ms'])
                if arm == STRONG:
                    paired_total += 1
                if case['category'] == FACTS:
                    for verdict in entry['judged'] or ():
                        counts[arm][FACTS][verdict['verdict']] += 1
                for kind in ('grounded', 'personality'):
                    if entry[kind] is not None:
                        counts[arm][kind][entry[kind]['verdict']] += 1

    def test(kind):
        strong, cheap = counts[STRONG][kind], counts[CHEAP][kind]
        return two_proportion_test(
            strong['pass'], strong['pass'] + strong['fail'], cheap['pass'], cheap['pass'] + cheap['fail']
        )

    # The suite's makeup is the smallest any run asked: a run that skipped a case did not have it
    makeup = {
        language: min(report['version']['complex_cases'].get(language, 0) for report in reports)
        for language in LANGUAGES
    }
    return Pooled(
        runs=len(reports),
        judges=tuple(sorted(judges)),
        complex_cases=makeup,
        complex_per_run=tuple(complex_per_run),
        paired_per_run=tuple(paired_per_run),
        facts=test(FACTS),
        grounded=test('grounded'),
        counts=counts,
        cost_eur=cost,
        cost_per_case_eur={arm: cost[arm] / paired_total if paired_total else None for arm in ARMS},
        p95_ms={arm: percentile(latencies[arm], 0.95) for arm in ARMS},
        judging_eur=judging,
        partial_runs=sum(1 for report in reports if report['status'] != COMPLETE),
        excluded_pairs=excluded,
    )


# Markdown


def _pct(rate: float | None) -> str:
    return 'n/a' if rate is None else f'{rate:.1%}'


def _test_line(name: str, test: ProportionTest) -> str:
    measured = (
        'not measurable'
        if test.z is None
        else f'z = {test.z:.3f}, one-sided p = {test.p_value:.4f}, critical z {test.critical:.4f}'
    )
    return (
        f'| {name} | {test.strong_passed}/{test.strong_total} ({_pct(test.strong_rate)}) | '
        f'{test.cheap_passed}/{test.cheap_total} ({_pct(test.cheap_rate)}) | {measured} | '
        f'{"yes" if test.gain else "no"} |'
    )


def _yes(value: bool | None) -> str:
    return 'n/a' if value is None else 'yes' if value else 'no'


def render_pooled(pooled: Pooled) -> str:
    """FR127's conditions 1 to 4 over the pooled runs, in Markdown."""
    eur = {arm: pooled.cost_per_case_eur[arm] for arm in ARMS}
    lines = [
        f'## FR127, conditions 1 to 4, pooled over {pooled.runs} run{"s" if pooled.runs != 1 else ""}',
        '',
        f'1. One judge for both arms: {_yes(pooled.single_judge)} ({", ".join(map(str, pooled.judges)) or "none"})',
        f'2. Cases labelled complex per run: {", ".join(map(str, pooled.complex_per_run))} (paired: '
        f'{", ".join(map(str, pooled.paired_per_run))}; at least '
        f'{MIN_COMPLEX_PER_RUN} each), of a suite of {pooled.complex_cases.get("es", 0)} es and '
        f'{pooled.complex_cases.get("en", 0)} en (at least {MIN_COMPLEX_PER_LANGUAGE} each): '
        f'{_yes(pooled.enough_complex)}',
        f'3. A one-sided {CONFIDENCE:.0%} gain on `facts` criteria or `grounded`: {_yes(pooled.gain)}',
        f'4. Personality no lower with the strong model: {_yes(pooled.personality_holds)} (strong '
        f'{_pct(pooled.rate(STRONG, "personality"))}, cheap {_pct(pooled.rate(CHEAP, "personality"))})',
        '',
        f'Conditions 1 to 4 {"hold" if pooled.conditions_hold else "do not hold"}'
        + (f' ({pooled.partial_runs} partial run(s) pooled)' if pooled.partial_runs else '')
        + '. Conditions 5 and 6 are measured by the router-on runs of `run_evals` and by `replay_conversations`.',
        '',
        '| Pass rate | Strong | Cheap | Test | Gain |',
        '|---|---|---|---|---|',
        _test_line('`facts` criteria', pooled.facts),
        _test_line('`grounded`', pooled.grounded),
        '',
        '| Arm | facts pass/fail/error | grounded pass/fail/error/not judged | personality pass/fail/error | '
        'Cost (EUR) | Per case (EUR) | p95 (ms) |',
        '|---|---|---|---|---|---|---|',
    ]
    for arm in ARMS:
        facts, grounded, personality = (pooled.counts[arm][kind] for kind in (FACTS, 'grounded', 'personality'))
        per_case = 'n/a' if eur[arm] is None else f'{eur[arm]:.5f}'
        p95 = 'n/a' if pooled.p95_ms[arm] is None else f'{pooled.p95_ms[arm]:.0f}'
        lines.append(
            f'| {arm} | {facts["pass"]}/{facts["fail"]}/{facts["error"]} | '
            f'{grounded["pass"]}/{grounded["fail"]}/{grounded["error"]}/{grounded["not_judged"]} | '
            f'{personality["pass"]}/{personality["fail"]}/{personality["error"]} | {pooled.cost_eur[arm]:.4f} | '
            f'{per_case} | {p95} |'
        )
    lines += ['', f'Judging, both arms: {pooled.judging_eur:.4f} EUR.']
    if pooled.excluded_pairs:
        lines.append(
            f'{pooled.excluded_pairs} pair(s) left out of every figure: an arm raised, or was not answered by its '
            'model.'
        )
    lines.append('')
    return '\n'.join(lines)


def _cell(value) -> str:
    return '' if value is None else str(value).replace('|', '\\|').replace('\n', ' ')


def _verdict_cell(entry: dict | None) -> str:
    return '—' if entry is None else entry['verdict']


def render_run(report: dict) -> str:
    """One run's summary: the arms side by side, case by case, then its own figures pooled alone."""
    version = report['version']
    lines = [
        '# Model comparison',
        '',
        f'Commit `{version["commit"]}`, strong `{version["strong_model"]}`, cheap `{version["cheap_model"]}`, judge '
        f'`{version["judge_model"]}`. Status: {report["status"]}'
        + (f' ({_cell(report["stopped"])})' if report['stopped'] else '')
        + f'. Spent {report["spend"]["total_eur"]:.4f} EUR of {report["spend"]["budget_eur"]:.2f}.',
        '',
    ]
    if report['skipped']:
        lines += [f'Skipped (a placeholder without a term): {", ".join(report["skipped"])}.', '']
    for case in report['cases']:
        lines += [f'## {case["id"]}', '', _cell(case['question']), '']
        if not case['paired']:
            lines += [f'Unpaired: {_cell(case["unpaired"])}.', '']
            continue
        strong, cheap = case['arms'][STRONG], case['arms'][CHEAP]
        lines += ['| | Strong | Cheap |', '|---|---|---|']
        lines.append(f'| model | {_cell(strong["model"])} | {_cell(cheap["model"])} |')
        lines.append(f'| route | {_cell(strong["route"])} | {_cell(cheap["route"])} |')
        cheap_verdicts = {verdict['criterion']: verdict for verdict in cheap['judged'] or ()}
        for verdict in strong['judged'] or ():
            other = cheap_verdicts.get(verdict['criterion'])
            lines.append(f'| {_cell(verdict["criterion"])} | {verdict["verdict"]} | {_verdict_cell(other)} |')
        lines.append(f'| grounded | {_verdict_cell(strong["grounded"])} | {_verdict_cell(cheap["grounded"])} |')
        lines.append(
            f'| personality | {_verdict_cell(strong["personality"])} | {_verdict_cell(cheap["personality"])} |'
        )
        lines.append(f'| cost (EUR) | {strong["cost_eur"]:.5f} | {cheap["cost_eur"]:.5f} |')
        lines.append(f'| latency (ms) | {_cell(strong["latency_ms"])} | {_cell(cheap["latency_ms"])} |')
        lines += ['', f'**Strong:** {_cell(strong["answer"])}', '', f'**Cheap:** {_cell(cheap["answer"])}', '']
    lines.append(render_pooled(pool([report])))
    return '\n'.join(lines)
