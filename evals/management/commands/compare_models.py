"""The paired comparison of the two models on the complex cases, never a gating run (FR127, FR128, AD-27, AD-53,
NFR39; story 22.4).

    python manage.py compare_models [--report eval-output/comparison.json] [--summary eval-output/comparison.md]
                                    [--estimate-only]
    python manage.py compare_models --pool eval-output/comparison-1.json eval-output/comparison-2.json ...

A run asks every case of `evals/cases.yaml` whose expected complexity is `complex`, `pending` or not, through the
production composition `run_evals` builds (production's stages, prompt, models and retrieval; the store, the calendar,
the lead store and the answer cache in memory), once with the router on, the strong arm, and, for each case the router
sent to the strong model, once with the router off, the cheap arm. Both arms are judged by `EVAL_JUDGE_MODEL_STRONG`,
the judge of the strong model's answers, so the arms differ only in the model that answered (`evals.comparison`). No
retry and no second measurement. Each arm has its own in-memory embedding cache, so neither pays Voyage less for being
asked second.

It is not a flag of `run_evals`, as AD-27 first wrote it: `run_evals` decides the gating run, and a change to it calls
the providers on every pull request (`evals/ci.py`). It reuses that command's preflight, estimates and judging by
inheritance, unchanged, and decides nothing: it exits 0 whatever the figures, and 1 only when it refused to start or
stopped before every case ran.

Before any call it runs `run_evals`'s preflight (keys, the strong judge's price, the cases, the index, a production
composition that builds, the output paths), then prints what the run can cost: for each case the strong turn, the
cheap turn and two judgements by the strong judge, plus the classifier's warm-up, once with every call made once and
once with every retry (both a token per character, every output at its cap, so both err high), and the most one step
can cost. The budget checks each step's bound before it, as `run_evals` does, so a run whose expected cost plus one
step passes `EVAL_RUN_BUDGET_EUR` could stop before its last case: it refuses to start (NFR39). The total with every
retry is printed, never required: as a total it overstates a run many times over, as story 22.2's replay found.
`--estimate-only` prints the figures and stops. A run the budget stops all the same writes its report, `partial`, and
exits 1.

It writes one JSON report (`kind: model_comparison`), every string masked with the confidential terms, and a Markdown
summary with the two arms side by side, case by case, and FR127's conditions 1 to 4 for that run alone. `--pool`
reads the reports of several runs, makes no call and needs no key, and prints the conditions pooled over them: the
figures the router's decision (story 23.2) reads.
"""

import json
import time
from collections import Counter
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

from django.conf import settings
from django.core.cache.backends.locmem import LocMemCache
from django.core.management.base import CommandError

from assistant.adapters import anthropic_classifier, anthropic_model
from assistant.adapters.pgvector_knowledge import query_text
from assistant.adapters.pgvector_lookup import PgvectorLookup
from assistant.core.confidential import mask
from assistant.core.stages.generate import MAX_MODEL_CALLS, REWRITE_CALLS
from assistant.core.turn import COMPLEX
from assistant.persistence.voyage_embeddings import MAX_RETRIES as EMBEDDING_RETRIES
from config.wiring import build_classifier, compose, current_guard, current_prompt
from evals.answer_cache import answer_cache_adapters
from evals.budget import ANSWERING, EMBEDDING, GUARDING, BudgetExceeded, RunBudget, estimate_eur
from evals.cache_timing import LOCATION, TimedCacheStore
from evals.calendar import calendar_adapters
from evals.capabilities import CapabilitiesError, capabilities
from evals.cases import asked
from evals.checks import ERROR, CheckResult, Outcome, check_case, fill_placeholders, reason_name
from evals.comparison import (
    CHEAP,
    STRONG,
    Answered,
    ComparisonReportError,
    Judged,
    build_report,
    compare,
    pool,
    render_pooled,
    render_run,
)
from evals.judge import ATTEMPTS as JUDGE_ATTEMPTS
from evals.judge import GROUNDED, GROUNDED_CATEGORIES, INSTRUCTIONS_SHA256, JudgeRequest, build_judge
from evals.leads import lead_adapters
from evals.lookup import RecordingLookup
from evals.management.commands import run_evals
from evals.management.commands.run_evals import (
    FIXED_REPLIES,
    OUTPUT_DIR,
    PROMPT_SLACK_CHARS,
    _errors,
    _judged_knowledge,
    _split,
    navigable_pages,
    not_judged_grounded,
)
from evals.management.commands.warm_guardrail import QUESTION as WARM_UP_QUESTION
from evals.store import CaseStore, request_events

REPORT = OUTPUT_DIR / 'comparison.json'
SUMMARY = OUTPUT_DIR / 'comparison.md'


class Command(run_evals.Command):
    help = (
        'Compare the two models on the complex cases, both arms judged by the strong judge; never a gating run. '
        '--pool pools earlier runs without any call.'
    )

    def add_arguments(self, parser):
        parser.add_argument('--report', default=str(REPORT), help='the JSON report to write (default: %(default)s)')
        parser.add_argument('--summary', default=str(SUMMARY), help='the Markdown summary (default: %(default)s)')
        parser.add_argument(
            '--estimate-only', action='store_true', help='print the estimates after the preflight, and make no call'
        )
        parser.add_argument(
            '--pool',
            nargs='+',
            metavar='REPORT',
            help="pool these runs' reports and print FR127's conditions 1 to 4; makes no call",
        )

    def handle(self, *args, **options):
        terms = tuple(settings.CONFIDENTIAL_TERMS)
        self.terms = terms
        if options['pool']:
            self.stdout.write(mask(render_pooled(self._pooled(options['pool'])), terms))
            return
        self.sample = False
        report_path, summary_path = Path(options['report']), Path(options['summary'])
        cases, _, _, commit, clean, index = self._preflight(report_path, summary_path)
        cases = [case for case in cases if case.complexity == COMPLEX]
        if not cases:
            raise CommandError('No case of evals/cases.yaml expects the complex label: nothing to compare')
        filled, skipped = [], []
        for case in cases:
            done, _ = fill_placeholders(case, terms, ci=settings.EVAL_IN_CI)
            if done is None:
                skipped.append(case.id)  # Locally, a placeholder without a term
            else:
                filled.append(done)

        self.prices = settings.EVAL_PRICES
        self.k = settings.RETRIEVAL_K
        prompt = current_prompt()
        self._prepare_estimates(prompt)
        expected, ceiling, step = self._estimates(filled)
        limit = settings.EVAL_RUN_BUDGET_EUR
        self.stdout.write(
            f'{len(filled)} complex cases ({len(skipped)} skipped), two arms each: about {expected:.4f} EUR at most '
            f'with every call made once, {ceiling:.4f} EUR with every retry (a token per character, every output at '
            f'its cap); one step can cost up to {step:.4f} EUR; the run budget is {limit} EUR (EVAL_RUN_BUDGET_EUR), '
            f'and it needs at least {expected + step:.4f} EUR'
        )
        if options['estimate_only']:
            return
        if expected + step > limit:
            raise CommandError(
                f'The comparison cannot start: {expected:.4f} EUR expected plus {step:.4f} EUR for one step passes '
                f'EVAL_RUN_BUDGET_EUR of {limit} EUR, so the run could stop before its last case; raise it for this '
                'run (and the workspace limit)'
            )
        self.pages = navigable_pages()
        try:
            self.capabilities = capabilities()
        except CapabilitiesError as error:
            raise CommandError(f'The list of what Clio can do cannot be built: {error}') from None

        strong_judge = settings.EVAL_JUDGE_MODEL_STRONG
        version = {
            'commit': commit,
            'worktree_clean': clean,
            'prompt_version': prompt.version,
            'prompt_hash': prompt.hash,
            'index_version': index,
            'cheap_model': settings.ANTHROPIC_MODEL_CHEAP,
            'strong_model': settings.ANTHROPIC_MODEL_STRONG,
            'judge_model': strong_judge,
            'judge_instructions_sha256': INSTRUCTIONS_SHA256,
            'embedding_model': settings.EMBEDDING_MODEL,
            'guardrail_model': settings.GUARDRAIL_MODEL,
            'guard_version': current_guard()[0],
            'k': self.k,
        }
        started_at = datetime.now(UTC)
        clock = time.monotonic()
        self.budget = RunBudget(limit, self.prices)
        self.judges = {strong_judge: build_judge(model=strong_judge)}
        pairs, stopped = [], None
        try:
            classifier = build_classifier()
            # One untimed call first, as `run_evals` warms it, so neither arm's first turn pays a cold classifier
            warm_up = classifier.classify(WARM_UP_QUESTION, {})
            if warm_up.usage is not None:
                self.budget.add(GUARDING, (warm_up.usage,))
            self.classifier = classifier
            # A store per arm, each its own in-memory cache: `LocMemCache` shares its data between caches of one name
            self.cache_stores = {arm: TimedCacheStore(LocMemCache(f'{LOCATION}-{arm}', {})) for arm in (STRONG, CHEAP)}
            compare(filled, self._answer, self._judged, strong_model=settings.ANTHROPIC_MODEL_STRONG, into=pairs)
        except BudgetExceeded as error:
            stopped = str(error)
        except KeyboardInterrupt:  # Ctrl-C still leaves the report of what was paid for
            stopped = 'interrupted'
        except Exception as error:  # A paid run always leaves its report; the failure is named
            stopped = f'the comparison failed: {type(error).__name__}'

        budget = self.budget
        spend = {
            'total_eur': float(round(budget.spent_eur, 6)),
            'budget_eur': float(budget.limit_eur),
            'by_kind': {kind: float(round(spent.cost_eur, 6)) for kind, spent in budget.by_kind.items()},
        }
        report = build_report(
            version=version,
            pairs=pairs,
            asked=filled,
            skipped=skipped,
            spend=spend,
            started_at=started_at.isoformat(timespec='seconds'),
            duration_seconds=time.monotonic() - clock,
            stopped=stopped,
            terms=terms,
        )
        self._write(report_path, json.dumps(report, ensure_ascii=False, indent=2) + '\n')
        self._write(summary_path, mask(render_run(report), terms))
        paired = sum(1 for pair in pairs if pair.unpaired is None)
        self.stdout.write(
            f'{len(pairs)} of {len(filled)} complex cases asked, {paired} paired, {spend["total_eur"]:.4f} EUR of '
            f'{spend["budget_eur"]:.2f}, {report["duration_seconds"]:.0f} s'
        )
        self.stdout.write(mask(f'Report: {report_path}; summary: {summary_path}', terms))
        if stopped:
            raise CommandError(mask(f'The comparison stopped before every case ran: {stopped}', terms))

    # Before any call

    def _judge_models(self) -> tuple[str, ...]:
        """One judge for both arms, the strong model's (FR127 condition 1): the preflight requires its price only."""
        return (settings.EVAL_JUDGE_MODEL_STRONG,)

    def _turn_bound(self, case, model, once=False) -> Decimal:
        """One turn of `case` answered by `model`, as `run_evals` bounds a turn: the answer calls, the query's
        embedding and the classifier's call; with `once`, each of those made once, no retry and no second call of the
        tool loop."""
        history = sum(len(exchange.question) + len(exchange.answer) for exchange in case.history)
        answer = estimate_eur(
            self.prices,
            model,
            self.prompt_chars + history + len(asked(case)),
            settings.MODEL_MAX_TOKENS.get(model, settings.ANTHROPIC_MAX_TOKENS),
            1 if once else anthropic_model.MAX_RETRIES + MAX_MODEL_CALLS + REWRITE_CALLS,
            cached_tokens=self.cached_chars,
        )
        embedding = estimate_eur(
            self.prices,
            settings.EMBEDDING_MODEL,
            len(query_text(asked(case), case.history, case.page_title)),
            0,
            1 if once else EMBEDDING_RETRIES + 1,
        )
        guarding = estimate_eur(
            self.prices,
            settings.GUARDRAIL_MODEL,
            PROMPT_SLACK_CHARS + len(asked(case)) + len(case.page_title or ''),
            anthropic_classifier.MAX_TOKENS,
            cached_tokens=self.guard_cached_chars,
        )
        return answer + embedding + guarding

    def _judgement_bound(self, case, once=False) -> Decimal:
        """One judgement of `case` by the strong judge, with room for an answer of twice the larger cap; with `once`,
        one call instead of the judge's `ATTEMPTS`."""
        criteria = self._first_criteria(case)
        if not criteria:
            return Decimal(0)
        request = JudgeRequest(asked(case), case.history, '', self.knowledge_bound, criteria)
        answer_tokens = 2 * max(
            settings.MODEL_MAX_TOKENS.get(model, settings.ANTHROPIC_MAX_TOKENS)
            for model in (settings.ANTHROPIC_MODEL_CHEAP, settings.ANTHROPIC_MODEL_STRONG)
        )
        bound = self._judge_estimate(request, settings.EVAL_JUDGE_MODEL_STRONG, answer_tokens)
        return bound / JUDGE_ATTEMPTS if once else bound

    def _estimates(self, cases) -> tuple[Decimal, Decimal, Decimal]:
        """What the run is printed and checked against before any call (NFR39): the classifier's warm-up, then per
        case both turns and both judgements, each call made once (`expected`) and every retry made (`ceiling`), and
        the most one step of the run can cost (`step`), which the budget checks before it. Both totals err high: a
        token per character and every output at its cap; the per-case figures assume every case is paired."""
        warm_up = estimate_eur(
            self.prices,
            settings.GUARDRAIL_MODEL,
            PROMPT_SLACK_CHARS + len(WARM_UP_QUESTION),
            anthropic_classifier.MAX_TOKENS,
            cached_tokens=self.guard_cached_chars,
        )
        strong, cheap = settings.ANTHROPIC_MODEL_STRONG, settings.ANTHROPIC_MODEL_CHEAP

        def total(once):
            return warm_up + sum(
                (
                    self._turn_bound(case, strong, once)
                    + self._turn_bound(case, cheap, once)
                    + 2 * self._judgement_bound(case, once)
                    for case in cases
                ),
                Decimal(0),
            )

        step = max(
            (
                max(self._turn_bound(case, strong), self._turn_bound(case, cheap), self._judgement_bound(case))
                for case in cases
            ),
            default=Decimal(0),
        )
        return total(True), total(False), step

    # One arm

    def _answer(self, case, arm) -> Answered:
        """One turn of `case`, the router on for the strong arm and off for the cheap one; never judged here."""
        budget = self.budget
        model = settings.ANTHROPIC_MODEL_STRONG if arm == STRONG else settings.ANTHROPIC_MODEL_CHEAP
        budget.require(self._turn_bound(case, model), f'the {arm} arm of case {case.id}')
        spent = budget.spent_eur
        store = CaseStore(case.history)
        lookup = RecordingLookup(PgvectorLookup())
        cache = self.cache_stores[arm]
        raised, started = None, None
        try:
            own = {'store': store, 'classifier': self.classifier, 'lookup': lookup, 'cache_store': cache}
            runner = compose(
                **own,
                router_enabled=arm == STRONG,
                **calendar_adapters(),
                **lead_adapters(),
                **answer_cache_adapters(cache),
            )
            started = time.monotonic()
            turn = runner.run(
                case.question,
                case.page_language,
                store.conversation_id,
                page_path=case.page_path,
                page_title=case.page_title,
                section=case.section,
                fragment=case.fragment,
                trigger=case.trigger,
                events=request_events(case),
                memory=case.memory,
            )
        except Exception as error:  # A turn that cannot run is an arm in error, never a pass
            raised = error
        latency = None if started is None else (time.monotonic() - started) * 1000
        record = store.records[-1] if store.records else None
        knowledge = None if record is None else record.turn.knowledge
        if record is not None:
            budget.add(ANSWERING, record.turn.usages)
            budget.add(GUARDING, record.turn.guard_usages)
            if knowledge is not None:
                budget.add(EMBEDDING, knowledge.usages)
        criteria = self._first_criteria(case)
        found = {
            'model': record.turn.routed_model if record is not None and record.turn.usages else None,
            'route': None if record is None else record.turn.route,
            'complexity': None if record is None else record.turn.guard_complexity,
            'cost_eur': budget.spent_eur - spent,
            'criteria': criteria,
        }
        if raised is not None:
            detail = f'the run raised {type(raised).__name__}'
            return Answered(
                **found,
                answer=None,
                reason=None,
                checks=(CheckResult('run', ERROR, detail),),
                latency_ms=None,
                preset=_errors(criteria, f'not judged: {detail}'),
            )
        tool_calls = () if record is None else record.turn.tool_calls
        outcome = Outcome(
            answer=turn.answer,
            cited_source_ids=tuple(source.id for source in turn.sources),
            reason=turn.reason,
            tool_calls=tool_calls,
            navigation=turn.navigation,
            memory_offer=turn.memory_offer,
        )
        checks = check_case(case, outcome, self.terms, self.pages)
        if knowledge is not None and knowledge.degraded:
            checks = (*checks, CheckResult('retrieval', ERROR, f'retrieval degraded: {knowledge.degraded_kind}'))
        reason = reason_name(turn.reason)
        preset = ()
        if GROUNDED in criteria and reason in FIXED_REPLIES:
            criteria = tuple(criterion for criterion in criteria if criterion is not GROUNDED)
            preset = ((GROUNDED, not_judged_grounded(reason)),)
        request = None
        if criteria:
            request = JudgeRequest(
                question=asked(case),
                history=case.history,
                answer=turn.answer,
                knowledge=_judged_knowledge(
                    knowledge,
                    lookup.recorded,
                    self.capabilities if case.category in GROUNDED_CATEGORIES else None,
                ),
                criteria=criteria,
            )
        return Answered(
            **{**found, 'criteria': criteria},
            answer=turn.answer,
            reason=reason,
            checks=checks,
            latency_ms=latency,
            request=request,
            preset=preset,
        )

    def _judged(self, answered: Answered) -> Judged:
        """The strong judge's verdicts on one arm: the one judge of both arms (FR127 condition 1)."""
        judge = settings.EVAL_JUDGE_MODEL_STRONG
        spent = self.budget.spent_eur
        verdicts = ()
        if answered.request is not None:
            self.budget.require(self._judge_estimate(answered.request, judge), 'judging an arm')
            verdicts = self._judge(judge, answered.request)
        split = _split((*answered.preset, *verdicts))
        return Judged(
            judged=split['judged'],
            grounded=split['grounded'],
            personality=split['personality'],
            cost_eur=self.budget.spent_eur - spent,
        )

    # Pooling

    def _pooled(self, paths):
        """The runs' reports at `paths`, pooled; each path once, and each run once."""
        if len({Path(name).resolve() for name in paths}) != len(paths):
            raise CommandError('A report is given twice: each run can be pooled once')
        reports = []
        for name in paths:
            path = Path(name)
            try:
                reports.append(json.loads(path.read_text(encoding='utf-8')))
            except (OSError, ValueError) as error:
                raise CommandError(f'{path} cannot be read: {getattr(error, "strerror", None) or error}') from None
        runs = Counter(
            (report.get('started_at'), str(report.get('version'))) for report in reports if isinstance(report, dict)
        )
        if any(count > 1 for count in runs.values()):
            raise CommandError('The same run is given twice under two names: each run can be pooled once')
        try:
            pooled = pool(reports)
        except ComparisonReportError as error:
            raise CommandError(f'The reports cannot be pooled: {error}') from None
        except (KeyError, TypeError, AttributeError, ArithmeticError) as error:
            raise CommandError(
                f'The reports cannot be pooled: a report is malformed ({type(error).__name__}: {error})'
            ) from None
        commits = Counter(report['version']['commit'] for report in reports)
        if len(commits) > 1:
            self.stdout.write(f'Note: the runs measured {len(commits)} commits: {", ".join(commits)}')
        return pooled
