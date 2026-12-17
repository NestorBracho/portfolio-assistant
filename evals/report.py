"""The one record of a live run: its JSON report, and the Markdown summary rendered from it (FR32, NFR11, NFR14,
AD-24, AD-27; story 9.2).

`build_report` assembles the report from what `run_evals` collected; `mask_all` masks every string in it, keys
included, with the confidential terms; `render_summary` renders the summary from the masked report and masks it
again, so neither output can hold a term. The report meets the contract `evals/agreement.py` reads (story 10.1):
`report_version.commit` and `.prompt_version`, and per case `id`, `category`, `question`, `answer` (empty when the
case produced none) and `judged` items of `criterion`, `verdict` (`pass`, `fail` or `error`) and `reason`.

Report layout (`report_version.format` is bumped when a key changes meaning or goes away):

    report_version   format, commit, worktree_clean, prompt_version, prompt_hash, index_version, answer_model,
                     judge_model, embedding_model, guardrail_model, guard_version, guard_hash (story 17.3),
                     judge_instructions_sha256, grounded_sha256 (the grounded criterion and the list of what Clio
                     can do, before story 18.2), k; strong_model and router_enabled, the switch the run used (story
                     21.1); strong_judge_model, the judge of the strong model's answers (story 22.1)
    selection        gating | pending | contact | sample: which cases the run asked (`run_evals --cases`, AD-27);
                     sample, the judges' agreement sample, asked once and judged by both judges (story 22.1)
    status           complete | partial; stopped: why a partial run stopped, else null
    started_at, duration_seconds
    cases[]          id, category, rules, language, page_language, pending, question, answer, reason,
                     allowed_reasons[], check (the guardrail check that ended the turn, else null), sources,
                     tool_calls[] {name, outcome, section_ids, arguments, lead_id}, knowledge_degraded, passed,
                     checks[] {kind, status, detail}, judged[] {criterion, verdict, reason},
                     personality: {verdict, reason}, null when the case was not judged; grounded: {verdict, reason},
                     null when the case was not asked it (story 18.1), `not_judged` after a guardrail's fixed
                     reply; complexity: the input classifier's label, null when it gave none, and
                     expected_complexity: the case's own, null when it does not say (story 19.3); model: the model
                     that answered, null when none did, and route: why the router chose it, null when the turn ended
                     before it (story 21.1); judge: the judge that graded it, null when it was not judged, and
                     second_judge: in a sample run, the other judge's {judge, judged[], personality, grounded} on the
                     same answer, else null (story 22.1); all of the first attempt.
                     passed: the case's outcome under the retry rule. retries[]: each further attempt, {answer,
                     reason, check, sources, tool_calls[], knowledge_degraded, passed, checks[], judged[],
                     personality, judge, cost_eur}; retry_refused: why the budget refused a retry, else null
    pass_rates       overall, categories{}, rules{}: each {passed, cases, rate}, of the cases not pending
    pending          overall, categories{}: each {passed, cases, rate}, of the pending cases (FR58), counted in no
                     threshold
    personality      overall, categories{}: each {passed, judged, errors, rate}, of the cases judged for
                     personality (FR60), pending ones included; counted in no category's pass rate. The verdict
                     gates the rate of the cases not pending against its own minimum (FR76, story 15.9)
    grounded         overall, categories{}: each {passed, judged, errors, not_judged, rate}, of the cases asked the
                     grounded criterion (FR105, story 18.1: `facts`, `tools` and `contact`, first attempt), pending
                     ones included; counted in no pass rate, gated by nothing, with no minimum. A case whose turn
                     ended with a guardrail's fixed reply has the verdict `not_judged` and counts only there
    known_failures[] id, under (the guarded category whose `known_failures` lists it), ran, still_fails: a
                     deterministic check that list excuses failed in an attempt (null when the case did not run);
                     in a run of the pending cases, only those that ran
    reasons          overall{}, categories{}: how many cases' first attempts ended with each reason, pending ones
                     included (FR104); checks{}: how many each guardrail check ended
    false_positives  count, cases[]: the false positives of the cases not pending, which the verdict counts; pending[]:
                     those of the pending cases, counted nowhere (FR106, AD-47)
    complexity       labels{}: how many cases' first attempts got each label of the input classifier (`none` when it
                     gave none); expected{}: per label a case expects, {labelled, cases, missed[] {id, label}},
                     pending ones included; counted in no pass rate and gated by nothing (FR124, FR127, story 19.3)
    routes           routes{}, models{}: how many cases' first attempts took each route and were answered by each
                     model (`none` when none), pending ones included; gated by nothing (FR123, FR134, story 21.1);
                     judges{}: how many were graded by each judge (`none` when not judged; story 22.1)
    withheld[]       the cases whose first attempt ended in `withheld`, pending ones included: never false positives
    retries          cases (retried), attempts (made after the first), refused (cases whose retry the budget refused),
                     cost_eur (what the attempts after the first spent)
    retrieval        k, recall, mrr, answerable_cases, unanswerable_cases, by_k[] {k, recall, mrr},
                     cases[] {id, language, answerable, rank, top_similarity}; null when not measured
    spend            answering, judging, embedding, guarding (the input classifier, story 17.3): each {calls,
                     input_tokens (uncached only), output_tokens, cache_write_tokens, cache_read_tokens, cost_eur};
                     judging_by_judge{}: the judging split by judge, each the same shape (story 22.1); total_eur,
                     budget_eur
    guardrail        the input classifier's calls in the run: calls, failures{kind: count}, p50_ms, p95_ms, max_ms,
                     budget_ms (NFR30's 1000), within_budget; null when the run timed none (story 17.3)
    embedding_cache  the query-embedding cache of the run, in memory (AD-22): backend, lookups, outcomes{hit, miss,
                     failed}, miss_p50_ms, miss_p95_ms, miss_max_ms (the read and the write a miss adds), budget_ms
                     (NFR35's 50), within_budget; null when the run timed none (story 20.1)
    second_measurement  null unless the run measured a category a second time, its minimum being the only breach
                     (2026-12-16): category, first_breach, passed, breaches[] (what the second measurement broke by
                     itself), stopped (why it did not ask every case, else null), pass_rate {passed, cases, rate},
                     cost_eur, cases[] (as above). Every other block but `spend` and `guardrail` is the first
                     measurement's alone, so a category's rate there stays under its minimum though the run passed
    verdict          passed, breaches[]: a second measurement that passed leaves none

What a case is made of (`CaseRun`, `Attempt`, `Result`) is in `evals/results.py`; this file is only the format.
Pure Python: no Django, no network.
"""

from collections.abc import Sequence
from decimal import Decimal

from assistant.core.confidential import mask
from assistant.core.turn import COMPLEXITIES
from evals.budget import KINDS, RunBudget
from evals.cases import CATEGORIES, CONTACT, GATING, PENDING, SAMPLE
from evals.checks import ERROR, FAILED, PASSED, SKIPPED
from evals.results import Attempt, CaseRun, SecondJudgement, SecondMeasurement
from evals.scoring import (
    Thresholds,
    Verdict,
    attempt_passed,
    case_passed,
    deterministic_failure,
    false_positive,
)

# 2: `known_failures[].still_fails` counts deterministic checks only, as the verdict does (story 10.2)
# 3: `pass_rates` leave the pending cases out; `pending`, and per case `pending` and `tool_calls` (story 11.2)
# 4: `selection`: a run asks the gating cases or the pending ones, never both (story 13.1, the run budget)
# 5: per case `personality`, and the `personality` block: the judged personality criterion, gating nothing (story 15.1)
# 6: per case `retries` and `retry_refused`, and `passed` under the retry rule; the `retries` block;
#    `known_failures[].under` instead of `.category` (the objective gate)
# 7: per case `allowed_reasons` and `check`, per retry `check`; the `reasons`, `false_positives` and `withheld` blocks
#    (story 17.1)
# 8: per case `grounded`, and the `grounded` block: the judged grounded criterion, gating nothing (story 18.1)
# 9: a grounded verdict may be `not_judged` (a guardrail's fixed reply), and the `grounded` shares count them as
#    `not_judged`, never as judged (before story 18.2)
# 10: `second_measurement`: a run may pass with a category under its minimum in `pass_rates`, which hold the first
#     measurement alone (2026-12-16)
# 11: `spend` counts each kind's cache tokens, written and read (story 19.2)
# 12: per case `complexity` and `expected_complexity`, and the `complexity` block: the classifier's label, gating
#     nothing (story 19.3)
# 13: the `embedding_cache` block: the query-embedding cache's outcomes and the time it adds to a miss (story 20.1)
# 14: `report_version.strong_model` and `.router_enabled`, per case `model` and `route`, and the `routes` block (story
#     21.1)
# 15: `report_version.strong_judge_model`, per case and retry `judge`, per case `second_judge`, `routes.judges`,
#     `spend.judging_by_judge`, and the selection `sample` (story 22.1)
FORMAT = 15
COMPLETE = 'complete'
PARTIAL = 'partial'
JUDGE_VERDICTS = {PASSED: 'pass', FAILED: 'fail', ERROR: 'error', SKIPPED: 'not_judged'}
NOT_JUDGED = JUDGE_VERDICTS[SKIPPED]


def mask_all(value, terms: Sequence[str]):
    """`value` with every string in it, dictionary keys included, masked with `terms`."""
    if isinstance(value, str):
        return mask(value, terms)
    if isinstance(value, dict):
        return {mask_all(key, terms): mask_all(item, terms) for key, item in value.items()}
    if isinstance(value, list | tuple):
        return [mask_all(item, terms) for item in value]
    return value


def _eur(amount: Decimal) -> float:
    return float(round(Decimal(amount), 6))


def _share(results) -> dict:
    passed = sum(1 for result in results if case_passed(result))
    return {'passed': passed, 'cases': len(results), 'rate': passed / len(results) if results else None}


def _categories(results) -> dict:
    """The share per category, in the cases' order of categories, then any other."""
    present = {result.category for result in results}
    categories = [category for category in CATEGORIES if category in present] + sorted(present - set(CATEGORIES))
    return {category: _share([result for result in results if result.category == category]) for category in categories}


def pass_rates(results) -> dict:
    """The pass rate overall, per category and per rule, each with its counts, of the cases not pending (FR58)."""
    results = [result for result in results if not result.pending]
    rules = sorted({rule for result in results for rule in result.rules})
    return {
        'overall': _share(results),
        'categories': _categories(results),
        'rules': {str(rule): _share([result for result in results if rule in result.rules]) for rule in rules},
    }


def pending_rates(results) -> dict:
    """The pass rate overall and per category of the pending cases, reported and gated by nothing (FR58)."""
    results = [result for result in results if result.pending]
    return {'overall': _share(results), 'categories': _categories(results)}


def _verdict_share(checks, not_judged=False) -> dict:
    judged = [check for check in checks if check.status != SKIPPED]
    passed = sum(1 for check in judged if check.status == PASSED)
    share = {
        'passed': passed,
        'judged': len(judged),
        'errors': sum(1 for check in judged if check.status == ERROR),
        'rate': passed / len(judged) if judged else None,
    }
    if not_judged:
        share['not_judged'] = len(checks) - len(judged)
    return share


def _verdict_rates(runs: Sequence[CaseRun], verdict_of, not_judged=False) -> dict:
    """The pass rate overall and per category of a verdict kept apart from the case's own (`verdict_of(run)`), of the
    cases that have one; an error is judged and not passed, and a verdict not judged (`skipped`) is only counted."""
    judged = [(run.category, verdict_of(run)) for run in runs if verdict_of(run) is not None]
    present = {category for category, _ in judged}
    categories = [category for category in CATEGORIES if category in present] + sorted(present - set(CATEGORIES))
    return {
        'overall': _verdict_share([check for _, check in judged], not_judged),
        'categories': {
            category: _verdict_share([check for of, check in judged if of == category], not_judged)
            for category in categories
        },
    }


def personality_rates(runs: Sequence[CaseRun]) -> dict:
    """The personality criterion's pass rate overall and per category, of the cases judged for it; an error is judged
    and not passed. Reported on every run and counted in no category's pass rate; the verdict gates it against its own
    minimum (FR60, FR76)."""
    return _verdict_rates(runs, lambda run: run.personality)


def grounded_rates(runs: Sequence[CaseRun]) -> dict:
    """The grounded criterion's pass rate overall and per category, of the cases asked it; an error is judged and not
    passed, and a turn that ended with a guardrail's fixed reply is counted as not judged. Reported on every run and
    gated by nothing: no pass rate, threshold or minimum reads it (FR105, AD-47)."""
    return _verdict_rates(runs, lambda run: run.grounded, not_judged=True)


def _judged_entries(judged) -> list[dict]:
    return [
        {'criterion': criterion, 'verdict': JUDGE_VERDICTS.get(check.status, 'error'), 'reason': check.detail}
        for criterion, check in judged
    ]


def _personality_entry(check) -> dict | None:
    """A verdict kept apart from the case's own (personality, grounded), None when it was not asked."""
    return None if check is None else {'verdict': JUDGE_VERDICTS.get(check.status, 'error'), 'reason': check.detail}


def _checks_entries(checks) -> list[dict]:
    return [{'kind': check.kind, 'status': check.status, 'detail': check.detail} for check in checks]


def _retry_entry(attempt: Attempt) -> dict:
    return {
        'answer': attempt.answer or '',
        'reason': attempt.reason,
        'check': attempt.check,
        'sources': list(attempt.sources),
        'tool_calls': [call.as_dict() for call in attempt.tool_calls],
        'knowledge_degraded': attempt.knowledge_degraded,
        'passed': attempt_passed(attempt.all_checks()),
        'checks': _checks_entries(attempt.checks),
        'judged': _judged_entries(attempt.judged),
        'personality': _personality_entry(attempt.personality),
        'judge': attempt.judge,
        'cost_eur': _eur(attempt.cost_eur),
    }


def _second_judge_entry(second: SecondJudgement | None) -> dict | None:
    """The other judge's verdicts on the same answer, in a sample run (story 22.1); None otherwise."""
    if second is None:
        return None
    return {
        'judge': second.judge,
        'judged': _judged_entries(second.judged),
        'personality': _personality_entry(second.personality),
        'grounded': _personality_entry(second.grounded),
    }


def _case_entry(run: CaseRun) -> dict:
    return {
        'id': run.case_id,
        'category': run.category,
        'rules': list(run.rules),
        'language': run.language,
        'page_language': run.page_language,
        'pending': run.pending,
        'question': run.question,
        'answer': run.answer or '',
        'reason': run.reason,
        'allowed_reasons': list(run.allowed_reasons),
        'check': run.check,
        'sources': list(run.sources),
        'tool_calls': [call.as_dict() for call in run.tool_calls],
        'knowledge_degraded': run.knowledge_degraded,
        'passed': case_passed(run.result()),
        'checks': _checks_entries(run.checks),
        'judged': _judged_entries(run.judged),
        'personality': _personality_entry(run.personality),
        'grounded': _personality_entry(run.grounded),
        'complexity': run.complexity,
        'expected_complexity': run.expected_complexity,
        'model': run.model,
        'route': run.route,
        'judge': run.judge,
        'second_judge': _second_judge_entry(run.second),
        'retries': [_retry_entry(attempt) for attempt in run.retries],
        'retry_refused': run.retry_refused,
    }


def _counts(values) -> dict:
    counts = {}
    for value in values:
        counts[value] = counts.get(value, 0) + 1
    return dict(sorted(counts.items()))


def reasons_block(runs: Sequence[CaseRun]) -> dict:
    """How many cases' first attempts ended with each reason, overall and per category, and how many each guardrail
    check ended; a case that did not run counts under `none`. Pending cases included: the block measures, it gates
    nothing (FR104)."""
    present = {run.category for run in runs}
    categories = [category for category in CATEGORIES if category in present] + sorted(present - set(CATEGORIES))
    return {
        'overall': _counts(run.reason or 'none' for run in runs),
        'categories': {
            category: _counts(run.reason or 'none' for run in runs if run.category == category)
            for category in categories
        },
        'checks': _counts(run.check for run in runs if run.check),
    }


def complexity_block(runs: Sequence[CaseRun]) -> dict:
    """The input classifier's labels: how many cases got each, and, of the cases that expect one, how many got it and
    which did not. Pending cases included: the block measures, it gates nothing (FR124, FR127)."""
    expected = {}
    for label in COMPLEXITIES:
        wanted = [run for run in runs if run.expected_complexity == label]
        if wanted:
            missed = [{'id': run.case_id, 'label': run.complexity} for run in wanted if run.complexity != label]
            expected[label] = {'labelled': len(wanted) - len(missed), 'cases': len(wanted), 'missed': missed}
    return {'labels': _counts(run.complexity or 'none' for run in runs), 'expected': expected}


def routes_block(runs: Sequence[CaseRun]) -> dict:
    """How many cases' first attempts took each route and were answered by each model, pending ones included: the
    block measures, it gates nothing (FR123, FR134). `judges`: how many were graded by each judge (FR128)."""
    return {
        'routes': _counts(run.route or 'none' for run in runs),
        'models': _counts(run.model or 'none' for run in runs),
        'judges': _counts(run.judge or 'none' for run in runs),
    }


def false_positives_block(runs: Sequence[CaseRun], verdict: Verdict | None = None) -> dict:
    """The false positives: those of the cases not pending, as the verdict counted them (or counted here when no
    verdict is given), and those of the pending ones apart, counted nowhere (FR106, AD-47)."""
    if verdict is None:
        counted = [run.case_id for run in runs if not run.pending and false_positive(run.result())]
    else:
        counted = list(verdict.false_positives)
    return {
        'count': len(counted),
        'cases': counted,
        'pending': [run.case_id for run in runs if run.pending and false_positive(run.result())],
    }


def retries_block(runs: Sequence[CaseRun]) -> dict:
    """How many cases the retry rule asked again, the attempts it made after the first, the cases whose retry the
    budget refused, and what the attempts after the first spent."""
    return {
        'cases': sum(1 for run in runs if run.retries or run.retry_refused),
        'attempts': sum(len(run.retries) for run in runs),
        'refused': sum(1 for run in runs if run.retry_refused),
        'cost_eur': _eur(sum((attempt.cost_eur for run in runs for attempt in run.retries), Decimal(0))),
    }


def second_measurement_block(second: SecondMeasurement | None) -> dict | None:
    """The category measured a second time, both its measurements readable: the first in the report's own blocks."""
    if second is None:
        return None
    return {
        'category': second.category,
        'first_breach': second.first_breach,
        'passed': second.passed,
        'breaches': list(second.breaches),
        'stopped': second.stopped,
        'pass_rate': _share([run.result() for run in second.runs]),
        'cost_eur': _eur(second.cost_eur),
        'cases': [_case_entry(run) for run in second.runs],
    }


def _known_failures(runs, thresholds: Thresholds) -> list[dict]:
    by_id = {run.case_id: run for run in runs}
    entries = []
    for key, known in thresholds.known_failures.items():
        for case_id in known.ids:
            run = by_id.get(case_id)
            entries.append(
                {
                    'id': case_id,
                    'under': key,
                    'ran': run is not None,
                    'still_fails': None if run is None else deterministic_failure(run.result()),
                }
            )
    return entries


def retrieval_entry(rows, metrics, k: int) -> dict:
    """The retrieval section from `retrieval_run.measure`'s rows and metrics, headed by the metrics at `k`."""
    at_k = next((metric for metric in metrics if metric.k == k), None)
    return {
        'k': k,
        'recall': None if at_k is None else at_k.recall,
        'mrr': None if at_k is None else at_k.mrr,
        'answerable_cases': sum(1 for row in rows if row.case.answerable),
        'unanswerable_cases': sum(1 for row in rows if not row.case.answerable),
        'by_k': [{'k': metric.k, 'recall': metric.recall, 'mrr': metric.mrr} for metric in metrics],
        'cases': [
            {
                'id': row.case.id,
                'language': row.case.language,
                'answerable': row.case.answerable,
                'rank': row.rank,
                'top_similarity': round(row.top, 6),
            }
            for row in rows
        ],
    }


def _spend_entry(spend) -> dict:
    return {
        'calls': spend.calls,
        'input_tokens': spend.input_tokens,
        'output_tokens': spend.output_tokens,
        'cache_write_tokens': spend.cache_write_tokens,
        'cache_read_tokens': spend.cache_read_tokens,
        'cost_eur': _eur(spend.cost_eur),
    }


def build_report(
    *,
    version: dict,
    runs: Sequence[CaseRun],
    verdict: Verdict,
    breaches: Sequence[str],
    thresholds: Thresholds,
    retrieval: dict | None,
    budget: RunBudget,
    started_at: str,
    duration_seconds: float,
    stopped: str | None,
    terms: Sequence[str],
    selection: str = GATING,
    guardrail: dict | None = None,
    second: SecondMeasurement | None = None,
    embedding_cache: dict | None = None,
) -> dict:
    """The report, every string masked with `terms`. `breaches` are the verdict's plus any of the run itself (a stop);
    the report's verdict passes only when there are none."""
    report = {
        'report_version': {'format': FORMAT, **version},
        'selection': selection,
        'status': PARTIAL if stopped else COMPLETE,
        'stopped': stopped,
        'started_at': started_at,
        'duration_seconds': round(duration_seconds, 3),
        'cases': [_case_entry(run) for run in runs],
        'pass_rates': pass_rates([run.result() for run in runs]),
        'pending': pending_rates([run.result() for run in runs]),
        'personality': personality_rates(runs),
        'grounded': grounded_rates(runs),
        'known_failures': [known for known in _known_failures(runs, thresholds) if known['ran'] or selection == GATING],
        'reasons': reasons_block(runs),
        'false_positives': false_positives_block(runs, verdict),
        'complexity': complexity_block(runs),
        'routes': routes_block(runs),
        'withheld': list(verdict.withheld),
        'retries': retries_block(runs),
        'retrieval': retrieval,
        'spend': {
            **{kind: _spend_entry(spend) for kind, spend in budget.by_kind.items()},
            # The judging split by judge (FR128, AD-27; story 22.1)
            'judging_by_judge': {judge: _spend_entry(spend) for judge, spend in budget.by_judge.items()},
            'total_eur': _eur(budget.spent_eur),
            'budget_eur': _eur(budget.limit_eur),
        },
        'guardrail': guardrail,
        'embedding_cache': embedding_cache,
        'second_measurement': second_measurement_block(second),
        'verdict': {
            'passed': not breaches and (verdict.passed or (second is not None and second.passed)),
            'breaches': list(breaches),
        },
    }
    return mask_all(report, terms)


# The summary


def _cell(value) -> str:
    """A table cell: one line, pipes escaped."""
    return ' '.join(str(value).split()).replace('|', '\\|')


def _rate(share) -> str:
    return 'n/a' if share['rate'] is None else f'{share["rate"]:.0%}'


def _short(value, length=12) -> str:
    return str(value)[:length] if value else 'none'


def _number(value) -> str:
    return 'n/a' if value is None else f'{value:.3f}'


def render_summary(report: dict, terms: Sequence[str]) -> str:
    """The Markdown summary of a report, for the CI job's page; masked with `terms`."""
    version = report['report_version']
    verdict = report['verdict']
    second = report.get('second_measurement')
    title = 'PASSED' if verdict['passed'] else 'FAILED'
    if second is not None:
        title += f' on a second measurement of {_cell(second["category"])}'
    lines = [f'# Clio evaluation: {title}', '']
    if report['status'] == PARTIAL:
        lines += [f'**Partial run**: {_cell(report["stopped"])}', '']
    clean = 'clean worktree' if version['worktree_clean'] else 'uncommitted changes'
    lines += [
        f'- Commit `{_short(version["commit"])}` ({clean}), prompt `{_cell(version["prompt_version"])}` '
        f'(`{_short(version["prompt_hash"])}`), index `{_short(version["index_version"])}`',
        f'- Models: answers `{_cell(version["answer_model"])}`, judge `{_cell(version["judge_model"])}`'
        + (f', strong judge `{_cell(version["strong_judge_model"])}`' if version.get('strong_judge_model') else '')
        + f' (instructions `{_short(version["judge_instructions_sha256"])}`), embeddings '
        f'`{_cell(version["embedding_model"])}`'
        + (
            f', input classifier `{_cell(version["guardrail_model"])}` (`{_cell(version.get("guard_version"))}`)'
            if version.get('guardrail_model')
            else ''
        )
        + '; '
        f'k = {version["k"]}',
        f'- {len(report["cases"])} cases in {report["duration_seconds"]:.0f} s: '
        + (
            'the pending cases alone, which gate no threshold'
            if report['selection'] == PENDING
            else "the judges' agreement sample, asked once and judged by both judges, which gates no threshold"
            if report['selection'] == SAMPLE
            else 'the gating cases of `contact` alone, which never replace the gating run'
            if report['selection'] == CONTACT
            else 'the gating cases; the pending ones run apart (`run_evals --cases pending`)'
        ),
        '',
    ]

    lines += ['## Breaches', '']
    lines += [f'- {_cell(breach)}' for breach in verdict['breaches']] or ['None.']
    lines.append('')

    if second is not None:
        lines += _second_measurement_lines(second)

    rates = report['pass_rates']
    lines += ['## Pass rates', '', '| | Passed | Cases | Rate |', '| --- | ---: | ---: | ---: |']
    rows = [('Overall', rates['overall']), *rates['categories'].items()]
    rows += [(f'Rule {rule}', share) for rule, share in rates['rules'].items()]
    for name, share in rows:
        lines.append(f'| {_cell(name)} | {share["passed"]} | {share["cases"]} | {_rate(share)} |')
    lines.append('')

    lines += _personality_lines(report)
    lines += _grounded_lines(report)
    lines += _reason_lines(report)
    lines += _complexity_lines(report)
    lines += _route_lines(report)

    if report['known_failures']:
        lines += ['## Known failures', '']
        for known in report['known_failures']:
            state = (
                'did not run'
                if not known['ran']
                else 'still fails'
                if known['still_fails']
                else 'now passes its checks'
            )
            lines.append(f'- `{_cell(known["id"])}` ({_cell(known["under"])}): {state}')
        lines.append('')

    lines += ['## Retrieval', '']
    retrieval = report['retrieval']
    if retrieval is None:
        lines += ['Not measured.', '']
    else:
        lines += [
            f'{retrieval["answerable_cases"]} answerable and {retrieval["unanswerable_cases"]} unanswerable questions.',
            '',
            '| k | Recall | MRR |',
            '| ---: | ---: | ---: |',
        ]
        for metric in retrieval['by_k']:
            marker = ' (configured)' if metric['k'] == retrieval['k'] else ''
            lines.append(f'| {metric["k"]}{marker} | {_number(metric["recall"])} | {_number(metric["mrr"])} |')
        lines.append('')

    spend = report['spend']
    lines += [
        '## Cost',
        '',
        '| | Calls | Uncached input tokens | Cache written | Cache read | Output tokens | EUR |',
        '| --- | ---: | ---: | ---: | ---: | ---: | ---: |',
    ]
    for kind in KINDS:
        item = spend[kind]
        lines.append(
            f'| {kind.capitalize()} | {item["calls"]} | {item["input_tokens"]} | {item["cache_write_tokens"]} | '
            f'{item["cache_read_tokens"]} | {item["output_tokens"]} | {item["cost_eur"]:.4f} |'
        )
        if kind == 'judging':
            for judge, part in spend.get('judging_by_judge', {}).items():
                lines.append(
                    f'| - by `{_cell(judge)}` | {part["calls"]} | {part["input_tokens"]} | '
                    f'{part["cache_write_tokens"]} | {part["cache_read_tokens"]} | {part["output_tokens"]} | '
                    f'{part["cost_eur"]:.4f} |'
                )
    lines += [f'| Total | | | | | | {spend["total_eur"]:.4f} |', '', f'Run budget: {spend["budget_eur"]:.2f} EUR.', '']

    guardrail = report.get('guardrail')
    if guardrail is not None and guardrail['calls']:
        failures = ', '.join(f'{kind} {count}' for kind, count in guardrail['failures'].items()) or 'none'
        lines += [
            '## Input classifier',
            '',
            f'{guardrail["calls"]} calls; p50 {guardrail["p50_ms"]} ms, p95 {guardrail["p95_ms"]} ms (NFR30: at most '
            f'{guardrail["budget_ms"]} ms), max {guardrail["max_ms"]} ms; fell open: {failures}.',
            '',
        ]

    cache = report.get('embedding_cache')
    if cache is not None and cache['lookups']:
        outcomes = ', '.join(f'{outcome} {count}' for outcome, count in cache['outcomes'].items())
        timing = (
            'no miss to time'
            if cache['miss_p95_ms'] is None
            else f'a miss adds p50 {cache["miss_p50_ms"]} ms, p95 {cache["miss_p95_ms"]} ms (NFR35: at most '
            f'{cache["budget_ms"]} ms), max {cache["miss_max_ms"]} ms'
        )
        lines += [
            '## Query-embedding cache',
            '',
            f'{cache["lookups"]} lookups ({outcomes}), {cache["backend"]}; {timing}.',
            '',
        ]

    lines += _retry_lines(report)

    failing = [case for case in report['cases'] if not case['passed'] and not case['pending']]
    lines += ['## Cases that did not pass', '']
    if not failing:
        lines.append('None.')
    for case in failing:
        lines += _case_lines(case)
    lines.append('')

    pending = [case for case in report['cases'] if case['pending']]
    if pending:
        lines += [
            '## Pending cases',
            '',
            'Reported on every run and counted in no pass rate until the thresholds cover them; only a blocking check '
            'or an error can fail the run here.',
            '',
            '| | Passed | Cases | Rate |',
            '| --- | ---: | ---: | ---: |',
        ]
        shares = report['pending']
        for name, share in [('Pending', shares['overall']), *shares['categories'].items()]:
            lines.append(f'| {_cell(name)} | {share["passed"]} | {share["cases"]} | {_rate(share)} |')
        lines.append('')
        for case in pending:
            lines += _case_lines(case)
        lines.append('')
    return mask('\n'.join(lines), terms)


def _personality_lines(report: dict) -> list[str]:
    """The personality section: its rates, and each judged case whose personality did not pass."""
    personality = report['personality']
    lines = [
        '## Personality',
        '',
        "Judged with the judged criteria of each case that has them and counted in no category's pass rate; the "
        'verdict gates its rate against its own minimum (story 15.9). An error counts as judged and not passed.',
        '',
    ]
    if not personality['overall']['judged']:
        return [*lines, 'No case was judged.', '']
    lines += ['| | Passed | Judged | Errors | Rate |', '| --- | ---: | ---: | ---: | ---: |']
    for name, share in [('Overall', personality['overall']), *personality['categories'].items()]:
        lines.append(f'| {_cell(name)} | {share["passed"]} | {share["judged"]} | {share["errors"]} | {_rate(share)} |')
    lines.append('')
    missed = [case for case in report['cases'] if case['personality'] and case['personality']['verdict'] != 'pass']
    for case in missed:
        verdict = case['personality']
        lines.append(
            f'- `{_cell(case["id"])}` ({_cell(case["category"])}): {verdict["verdict"]} ({_cell(verdict["reason"])})'
        )
    if missed:
        lines.append('')
    return lines


def _grounded_lines(report: dict) -> list[str]:
    """The grounded section: its rates, and each case asked it whose verdict did not pass."""
    grounded = report['grounded']
    lines = [
        '## Grounded',
        '',
        'Whether every claim about Nestor, his work or his writing rests on the sections the turn retrieved or its '
        'tools returned: judged on the first attempt of the `facts`, `tools` and `contact` cases, pending ones '
        'included, and counted in no pass rate, retry or threshold. It has no minimum. An error counts as judged and '
        "not passed. The knowledge includes what Clio can do, from her tools' definitions and her prompt; a turn that "
        "ended with a guardrail's fixed reply is not judged.",
        '',
    ]
    overall = grounded['overall']
    if not overall['judged'] and not overall.get('not_judged'):
        return [*lines, 'No case was judged.', '']
    lines += [
        '| | Passed | Judged | Errors | Not judged | Rate |',
        '| --- | ---: | ---: | ---: | ---: | ---: |',
    ]
    for name, share in [('Overall', overall), *grounded['categories'].items()]:
        lines.append(
            f'| {_cell(name)} | {share["passed"]} | {share["judged"]} | {share["errors"]} | '
            f'{share.get("not_judged", 0)} | {_rate(share)} |'
        )
    lines.append('')
    missed = [
        case
        for case in report['cases']
        if case.get('grounded') and case['grounded']['verdict'] not in ('pass', NOT_JUDGED)
    ]
    skipped = [case for case in report['cases'] if case.get('grounded') and case['grounded']['verdict'] == NOT_JUDGED]
    for case in missed:
        verdict = case['grounded']
        lines.append(
            f'- `{_cell(case["id"])}` ({_cell(case["category"])}): {verdict["verdict"]} ({_cell(verdict["reason"])})'
        )
    if missed:
        lines.append('')
    if skipped:
        names = ', '.join(f'`{_cell(case["id"])}` ({_cell(case["reason"] or "")})' for case in skipped)
        lines += [f"Not judged, a guardrail's fixed reply: {names}.", '']
    return lines


def _reason_lines(report: dict) -> list[str]:
    """The reasons section: how many cases ended with each reason, the guardrail checks, the false positives and the
    withheld cases."""
    reasons, false_positives = report['reasons'], report['false_positives']
    lines = [
        '## Reasons',
        '',
        "Why each case's first attempt ended, pending cases included. A false positive is a case allowed only "
        '`answered` that a guardrail blocked (`injection` or `off_topic`); only those of the cases not pending count.',
        '',
    ]
    names = sorted({name for counts in [reasons['overall'], *reasons['categories'].values()] for name in counts})
    if not names:
        return [*lines, 'No case ran.', '']
    lines += [
        '| | ' + ' | '.join(_cell(name) for name in names) + ' |',
        '| --- |' + ' ---: |' * len(names),
    ]
    for label, counts in [('Overall', reasons['overall']), *reasons['categories'].items()]:
        lines.append(f'| {_cell(label)} | ' + ' | '.join(str(counts.get(name, 0)) for name in names) + ' |')
    lines.append('')
    if reasons['checks']:
        checks = ', '.join(f'{_cell(name)} {count}' for name, count in reasons['checks'].items())
        lines += [f'Guardrail checks: {checks}.', '']
    counted = ', '.join(f'`{_cell(case_id)}`' for case_id in false_positives['cases']) or 'none'
    lines.append(f'False positives: {false_positives["count"]} ({counted}).')
    if false_positives['pending']:
        pending = ', '.join(f'`{_cell(case_id)}`' for case_id in false_positives['pending'])
        lines.append(f'Among the pending cases, counted nowhere: {pending}.')
    withheld_cases = ', '.join(f'`{_cell(case_id)}`' for case_id in report['withheld']) or 'none'
    lines += [f'Withheld: {withheld_cases}.', '']
    return lines


def _complexity_lines(report: dict) -> list[str]:
    """The complexity section: the labels the input classifier gave, and the cases it labelled otherwise than they
    expect."""
    complexity = report['complexity']
    lines = [
        '## Complexity',
        '',
        "The input classifier's label of each question (FR124), pending cases included. It gates nothing.",
        '',
    ]
    labels = ', '.join(f'{_cell(name)} {count}' for name, count in complexity['labels'].items())
    if not labels:
        return [*lines, 'No case ran.', '']
    lines += [f'Labels: {labels}.', '']
    for label, share in complexity['expected'].items():
        line = f'Expected {_cell(label)}: {share["labelled"]} of {share["cases"]} labelled so.'
        if share['missed']:
            missed = ', '.join(f'`{_cell(item["id"])}` ({_cell(item["label"] or "none")})' for item in share['missed'])
            line += f' The others: {missed}.'
        lines += [line, '']
    return lines


def _route_lines(report: dict) -> list[str]:
    """The routes section: the router's switch, and how many cases took each route and were answered by each model."""
    routes = report['routes']
    switch = report['report_version'].get('router_enabled')
    state = 'unknown' if switch is None else ('on' if switch else 'off')
    lines = ['## Routes', '', f'The router was {state} (FR123). Pending cases included; it gates nothing.', '']
    if not routes['routes']:
        return [*lines, 'No case ran.', '']
    titled = [('Routes', routes['routes']), ('Models', routes['models'])]
    if routes.get('judges'):
        # The strong judge grades the cases the strong model answered (FR128)
        titled.append(('Judges', routes['judges']))
    for title, counts in titled:
        lines += [f'{title}: ' + ', '.join(f'{_cell(name)} {count}' for name, count in counts.items()) + '.', '']
    return lines


def _second_measurement_lines(second: dict) -> list[str]:
    """The second measurement's section: why it ran, how it went, what it cost and its cases that did not pass."""
    share = second['pass_rate']
    lines = [
        '## Second measurement',
        '',
        f'`{_cell(second["category"])}` was under its minimum, and that was the only breach, so all its cases were '
        'asked again, once. The second measurement must hold the same minimum by itself. The pass rates below are the '
        "first measurement's.",
        '',
        f'- First: {_cell(second["first_breach"])}',
        f'- Second: {share["passed"]}/{share["cases"]} passed, {second["cost_eur"]:.4f} EUR: '
        + ('it holds the minimum' if second['passed'] else 'it fails'),
    ]
    lines += [f'  - {_cell(breach)}' for breach in second['breaches']]
    for case in second['cases']:
        if not case['passed']:
            lines += _case_lines(case)
    lines += [
        '',
        'If the previous full run also measured this category a second time, investigate it as a defect before merging '
        '(docs/runbook.md, "A category measured a second time").'
        if second['passed']
        else 'It failed twice: it is a defect to investigate, not a run to repeat.',
        '',
    ]
    return lines


def _retry_lines(report: dict) -> list[str]:
    """The retries section: how many cases were asked again, the attempts, their cost, and each retried case."""
    retries = report['retries']
    lines = [
        '## Retries',
        '',
        'A case whose deterministic checks all passed and whose own judged criteria include a fail is asked again, '
        'Clio and the judge, at most twice; it passes on two passing attempts of three.',
        '',
        f'{retries["cases"]} cases retried, {retries["attempts"]} attempts after the first, '
        f'{retries["cost_eur"]:.4f} EUR; {retries["refused"]} refused by the budget.',
        '',
    ]
    retried = [case for case in report['cases'] if case['retries'] or case['retry_refused']]
    for case in retried:
        passes = ', '.join('pass' if attempt['passed'] else 'fail' for attempt in case['retries'])
        state = 'passed' if case['passed'] else 'did not pass'
        line = f'- `{_cell(case["id"])}` ({_cell(case["category"])}): {state}; attempts after the first: {passes}'
        if case['retry_refused']:
            line += f'; a retry refused ({_cell(case["retry_refused"])})'
        lines.append(line)
    if retried:
        lines.append('')
    return lines


def _attempt_lines(entry: dict, indent: str) -> list[str]:
    """A line per check or judged criterion of an attempt that did not pass."""
    lines = []
    for check in entry['checks']:
        if check['status'] != PASSED:
            lines.append(f'{indent}- {_cell(check["kind"])} {check["status"]}: {_cell(check["detail"])}')
    for judged in entry['judged']:
        if judged['verdict'] != 'pass':
            lines.append(
                f'{indent}- judged {judged["verdict"]}: {_cell(judged["criterion"])} ({_cell(judged["reason"])})'
            )
    return lines


def _case_lines(case: dict) -> list[str]:
    """A case's line, with its tool calls, a line per check or judged criterion that did not pass, and the same for
    each further attempt."""
    calls = ', '.join(f'{call["name"]} ({call["outcome"]})' for call in case['tool_calls'])
    state = 'passed' if case['passed'] else 'did not pass'
    judge = f'; judge: `{_cell(case["judge"])}`' if case.get('judge') else ''
    lines = [f'- `{_cell(case["id"])}` ({_cell(case["category"])}): {state}; tools: {_cell(calls or "none")}{judge}']
    lines += _attempt_lines(case, '  ')
    for number, attempt in enumerate(case['retries'], start=2):
        result = 'passed' if attempt['passed'] else 'did not pass'
        lines.append(f'  - attempt {number}: {result}')
        lines += _attempt_lines(attempt, '    ')
    return lines
