"""The live tier: asks every case of the real Clio once, judges it, measures retrieval in the same pass, and reports
the run (FR30, FR32, AD-22, AD-25, AD-27; story 9.2).

    python manage.py run_evals [--cases gating|pending|contact|sample] [--report eval-output/report.json]
                               [--summary eval-output/summary.md]

`--cases` picks the cases the run asks (AD-27): `gating` (the default), every case not pending, which the
thresholds count, as every pull request and the weekly run ask them; or `pending`, the pending cases alone (FR58),
by hand, whose verdict gates only what fails any run. Never both: together they would not fit `EVAL_RUN_BUDGET_EUR`.
`contact` asks the gating cases of that category alone, by hand, held to its own minimum: a cheap look at a change
before the gating run, which it never replaces. `sample` (story 22.1) asks the cases `evals/agreement-sample.yaml`
names, gating or pending, once each with no retry and no second measurement, and has every answer judged by both
judges, the attempt's own judge first and the other one's verdicts kept apart (`second_judge`): one report for Nestor
to label blind (`export_judge_review --all-criteria`) and for `compare_judge_review` to measure both judges' agreement
on. Its verdict, like a pending run's, gates only what fails any run, and its ceiling is printed before any call.

The judge (FR128, AD-23; story 22.1): an attempt the router sent to the strong model (route `complex`), when that model
was called, is judged by `EVAL_JUDGE_MODEL_STRONG`; every other one by `EVAL_JUDGE_MODEL`. The choice is read from the
route, never from the model id the provider returned. With the router off (production and CI today) every case is
`router_off`, so every case is judged by `EVAL_JUDGE_MODEL`, as before. Judging spend is counted by judge too.

Before any call it checks everything the run needs and refuses, with exit 1, naming what is missing: the keys
(`ANTHROPIC_API_KEY`, `VOYAGE_API_KEY`), `CONFIDENTIAL_TERMS` in CI (`EVAL_IN_CI`) and every case placeholder the
list cannot fill there (CI is the `CI` variable GitHub Actions sets), both judge models' prices, the cases (and,
for `sample`, the sample, which must hold every complex case and only cases with judged criteria), the
thresholds (whose recall k must be `RETRIEVAL_K`) and the retrieval set, `ASSISTANT_ENABLED` on and
`ANTHROPIC_MONTHLY_BUDGET_EUR` above zero (otherwise every turn would be a static reply), the git commit, the index
(not empty, embedded with `EMBEDDING_MODEL` alone, holding every chunk the retrieval set expects), a production
composition that builds, and two distinct, writable output paths. Both default to `eval-output/` at the repository
root, which git ignores.

Then, in order:
  1. Retrieval: every question of `evals/retrieval.yaml` embedded in one batch and searched, recall@k and MRR for
     k = 3, 5, 8 and `RETRIEVAL_K`, through `persistence/retrieval_run`, as `evaluate_retrieval` measures them.
  2. Each case of `evals/cases.yaml` that `--cases` selects, in order: its placeholders filled; a runner composed by
     `config.wiring.compose` with only the store replaced by a `CaseStore`, the calendar by fixed slots and the lead
     store by an in-memory one (production's stages, prompt, model and retrieval; no lead written, no email sent); one
     turn; the deterministic checks, the tool criteria and the consent check reading the tool calls the turn recorded;
     then one judge call with its judged criteria and, last, the personality criterion (`judge.PERSONALITY`, FR60),
     given the sections the tools returned as well as those retrieved. The personality verdict is kept apart from the
     case's own (`CaseRun.personality`) and counts in no pass rate; a case without judged criteria is not judged for
     it. On the first attempt of a `facts`, `tools` or `contact` case the grounded criterion (`judge.GROUNDED`,
     FR105, story 18.1) is asked too, after the case's own and before the personality one, so it rides on the same
     call; a case of those categories without judged criteria gets one call for it alone. The judge reads the text of
     the sections retrieval gave the turn and of those its tools returned, which a `RecordingLookup` (`evals.lookup`)
     wrapped around production's kept, since the turn keeps only their ids (AD-34, AD-47); for every attempt of a case
     of those categories it also reads what Clio can do (`evals.capabilities`), built from her tools' definitions and
     her prompt, which she is given on every turn. A turn that ended with a guardrail's fixed reply (`injection`,
     `off_topic`, `withheld`) is not judged for grounded: its verdict is `skipped`, reported as not judged. Its verdict
     is reported apart (`CaseRun.grounded`): it never enters the case's result, the retry rule or a threshold, has no
     minimum, and a retry never asks it. A `pending` case runs like any other and is reported apart (FR58). A turn
     that raises gives the case one `run` check in error (and the consent check, on the calls it recorded) and every
     judged criterion, the personality and grounded ones included, in error; a turn whose retrieval degraded gets a
     `retrieval` check in error, since it measured another system than production's; a judge that fails gives errors,
     never a pass; any other failure stops the run with a partial report. Locally, a case whose placeholder has no
     term is skipped, and the run cannot pass.
     The navigation-target check compares the page a reply takes the visitor to with the pages `navigate_to` accepts
     (`navigable_pages`, read once per run). The retry rule (`evals.scoring.retry_wanted`): a case whose deterministic
     checks all passed and whose own judged criteria include a fail, none in error, is asked again, a new turn and a
     new judgement, at most twice, stopping once `settled` says the outcome; it passes on two passing attempts of
     three. Every attempt's checks count in the verdict: a blocking failure or an error in a retry fails the run. The
     personality and grounded verdicts are the first attempt's. Every case's first attempt runs first, then the
     retries, in case order, so a retry's spend never stops a later case. Each attempt goes through the budget; a
     retry it refuses leaves the case failed, not in error, and the run goes on.
  3. The second measurement (2026-12-16): when the only breach of a gating run that asked every case is one category
     under its minimum, all that category's cases are asked again, once, retry rule included. It must hold the same
     minimum by itself, and whatever fails any run fails it; passing, it takes the breach away. It starts only when what
     the category cost the first time fits what is left of the budget, and one that cannot ask every case fails. The
     report keeps both measurements.
  4. The verdict from `evals/thresholds.yaml`, the JSON report and the Markdown summary rendered from it, every
     string masked with the confidential terms. Exit 1 when the verdict fails.

Every `Usage` (answers, judgements, embeddings, the input classifier's calls) is priced with `core/pricing` and
`EVAL_PRICES`, a model without a price at the highest configured prices. Before each call the run checks that what
it has spent plus an estimate of the call fits `EVAL_RUN_BUDGET_EUR`, and otherwise stops, writes the report so far
(`status: partial`, with the
reason) and fails. The estimates err high, a token counted as at most one character, except where noted:
  - retrieval: the characters of every question, at the embedding model's price, for each attempt Voyage's client
    may make (`voyage_embeddings.MAX_RETRIES + 1`);
  - a case: the embedding of its query text (as many attempts), plus the answer calls a turn may make (the tool
    loop's `MAX_MODEL_CALLS`, the first with `MAX_RETRIES` retries, and a rewrite's `REWRITE_CALLS`)
    whose input is the template, the log, the k largest chunks of the index as rendered, the tool definitions as sent
    (JSON), the history and the question, and whose output is the answer cap (`ANTHROPIC_MAX_TOKENS`); plus, when it
    has judged criteria, the judgement below
    with room for an answer of twice the answer cap. The tool calls and results a later call carries are not
    counted, so for a turn that uses tools the estimate can fall short;
  - the input classifier (story 17.3), within a case's estimate: one call (no retry) whose input is its prompt and the
    visitor's fields and whose output is its cap; from story 16.7 the section and the fragment are counted, here and in
    the answer call's input, through `asked`, which appends them to the question;
  - a judgement, checked again before the judge is called: `ATTEMPTS` calls whose input is the judge's instructions
    and the rendered request (the personality criterion included), and whose output is the judge's cap, at the
    attempt's judge's prices; before the turn, when the router is on, at the dearer judge's, since either may judge
    (NFR39); in a `sample` run, at both judges' together.
The run writes nothing to any database: the store is in memory, and only the index is read.
"""

import hashlib
import json
import re
import subprocess
import tempfile
import time
from collections import Counter
from dataclasses import replace
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import NamedTuple

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from assistant.adapters import anthropic_classifier, anthropic_model
from assistant.adapters.pgvector_knowledge import query_text, render
from assistant.adapters.pgvector_lookup import PgvectorLookup
from assistant.core.confidential import mask
from assistant.core.ports import CONFIDENTIAL_TERM_CHECK
from assistant.core.stages.generate import MAX_MODEL_CALLS, REWRITE_CALLS, split_at_first_slot
from assistant.core.tools import expand_fixed_paths, navigable_paths
from assistant.persistence.management.commands.ingest_knowledge import build_embedder
from assistant.persistence.models import KnowledgeChunk
from assistant.persistence.retrieval_run import IndexNotReady, VectorCountMismatch, check_index, measure
from assistant.persistence.retrieval_scoring import KS
from assistant.persistence.retrieval_set import RETRIEVAL_SET, RetrievalSetError
from assistant.persistence.retrieval_set import load_cases as load_retrieval_set
from assistant.persistence.voyage_embeddings import MAX_RETRIES as EMBEDDING_RETRIES
from assistant.persistence.voyage_embeddings import EmbeddingError
from assistant.prompts.versions import GUARDRAIL_PROMPT_PATH, canonical_tools, read_log, read_text
from config.wiring import build_classifier, compose, current_guard, current_prompt, site_hosts, tool_definitions
from evals.agreement import SAMPLE_FILE, SampleError, load_sample
from evals.answer_cache import answer_cache_adapters
from evals.budget import ANSWERING, EMBEDDING, GUARDING, JUDGING, BudgetExceeded, RunBudget, estimate_eur
from evals.cache_timing import TimedCacheStore, cache_block
from evals.calendar import calendar_adapters
from evals.capabilities import CapabilitiesError, capabilities
from evals.cases import (
    CASES,
    GATING,
    INJECTION,
    OFF_TOPIC,
    SAMPLE,
    SELECTIONS,
    WITHHELD,
    CaseFileError,
    allowed_reasons,
    asked,
    load_cases,
    select,
)
from evals.checks import (
    ERROR,
    FAILED,
    PASSED,
    SKIPPED,
    CheckResult,
    Outcome,
    UnfilledPlaceholder,
    check_case,
    fill_placeholders,
    reason_name,
    request_checks,
)
from evals.guardrail_timing import TimedClassifier, latency_block
from evals.judge import (
    ATTEMPTS,
    GROUNDED,
    GROUNDED_CATEGORIES,
    INSTRUCTIONS,
    INSTRUCTIONS_SHA256,
    KIND,
    PERSONALITY,
    JudgePriceMissing,
    JudgeRequest,
    build_judge,
    judge_model_for,
    judged_criteria,
    price_prefix,
    require_price,
)
from evals.judge import MAX_TOKENS as JUDGE_MAX_TOKENS
from evals.judge import render_request as render_judge_request
from evals.leads import lead_adapters
from evals.lookup import RecordingLookup
from evals.management.commands.warm_guardrail import QUESTION as WARM_UP_QUESTION
from evals.report import build_report, render_summary, retrieval_entry
from evals.results import Attempt, CaseRun, SecondJudgement, SecondMeasurement
from evals.scoring import (
    MAX_ATTEMPTS,
    THRESHOLDS,
    ThresholdsError,
    case_passed,
    category_verdict,
    load_thresholds,
    retry_wanted,
    settled,
    verdict,
)
from evals.store import CaseStore, request_events

OUTPUT_DIR = Path(settings.BASE_DIR) / 'eval-output'
REPORT = OUTPUT_DIR / 'report.json'
SUMMARY = OUTPUT_DIR / 'summary.md'
# What the template's `$current_datetime` and `$page_language` can add, with room to spare
PROMPT_SLACK_CHARS = 64
_COMMIT = re.compile(r'[0-9a-f]{40}')


def _git(*args: str) -> str:
    """A git command's output in the repository; tests replace it."""
    return subprocess.run(
        ['git', *args], cwd=settings.BASE_DIR, capture_output=True, text=True, check=True, timeout=30
    ).stdout


def git_state() -> tuple[str, bool]:
    """The commit checked out and whether the worktree is clean. Raises CommandError when there is no commit."""
    try:
        commit = _git('rev-parse', 'HEAD').strip()
        status = _git('status', '--porcelain')
    except (OSError, subprocess.SubprocessError):
        commit, status = '', ''
    if not _COMMIT.fullmatch(commit):
        raise CommandError('No git commit: run it from a git checkout, so the report can name the commit it measured')
    return commit, not status.strip()


def _writable(path: Path, name: str) -> None:
    """Refuses unless `path` can be written: not a directory, and its directory exists (made if needed) and takes a
    file."""
    if path.is_dir():
        raise CommandError(f'The {name} path {path} is a directory: give a file path')
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryFile(dir=path.parent):
            pass
    except OSError as error:
        raise CommandError(f'The {name} cannot be written to {path.parent}: {error.strerror or error}') from None


class Command(BaseCommand):
    help = 'Run the live evaluation tier: every case through the real Clio, judged, with retrieval; writes a report.'
    requires_system_checks = []
    # A run of the judges' agreement sample (story 22.1); `handle` sets it from `--cases`
    sample = False

    def add_arguments(self, parser):
        parser.add_argument('--report', default=str(REPORT), help='the JSON report to write (default: %(default)s)')
        parser.add_argument('--summary', default=str(SUMMARY), help='the Markdown summary (default: %(default)s)')
        parser.add_argument(
            '--cases',
            choices=(*SELECTIONS, SAMPLE),
            default=GATING,
            help='the gating cases, which the thresholds count, the pending ones, those of contact alone, or the '
            "judges' agreement sample (default: %(default)s)",
        )

    def handle(self, *args, **options):
        terms = tuple(settings.CONFIDENTIAL_TERMS)
        self.terms = terms
        report_path, summary_path = Path(options['report']), Path(options['summary'])
        selection = options['cases']
        self.sample = selection == SAMPLE
        cases, thresholds, retrieval_set, commit, clean, index = self._preflight(report_path, summary_path)
        if self.sample:
            # The sample's cases, in the cases file's order (checked by the preflight)
            wanted = set(self.sample_ids)
            cases = [case for case in cases if case.id in wanted]
        else:
            cases = select(cases, selection)
        if not cases:
            raise CommandError(f'No {selection} case in evals/cases.yaml: nothing to run')

        prices = settings.EVAL_PRICES
        self.prices = prices
        self.k = settings.RETRIEVAL_K
        prompt = current_prompt()
        self._prepare_estimates(prompt)
        self.pages = navigable_pages()
        # What Clio can do, from her tools' definitions and her prompt, read once per run for the grounded cases
        try:
            self.capabilities = capabilities()
        except CapabilitiesError as error:
            raise CommandError(f'The list of what Clio can do cannot be built: {error}') from None
        version = {
            'commit': commit,
            'worktree_clean': clean,
            'prompt_version': prompt.version,
            'prompt_hash': prompt.hash,
            'index_version': index,
            'answer_model': settings.ANTHROPIC_MODEL_CHEAP,
            # Story 21.1 (FR123, AD-27, AD-53): the model the router may choose, and the switch the run used, which CI
            # reads from the ROUTER_ENABLED Actions variable that mirrors production's
            'strong_model': settings.ANTHROPIC_MODEL_STRONG,
            'router_enabled': settings.ROUTER_ENABLED,
            'judge_model': settings.EVAL_JUDGE_MODEL,
            # Story 22.1 (FR128, AD-23): the judge of the cases the strong model answered
            'strong_judge_model': settings.EVAL_JUDGE_MODEL_STRONG,
            'embedding_model': settings.EMBEDDING_MODEL,
            'guardrail_model': settings.GUARDRAIL_MODEL,
            'guard_version': current_guard()[0],
            'guard_hash': current_guard()[1],
            'judge_instructions_sha256': INSTRUCTIONS_SHA256,
            # The grounded criterion and the list of what Clio can do the judge reads with it: a change to either
            # makes grounded rates incomparable, though the judge's instructions are the same
            'grounded_sha256': hashlib.sha256(f'{GROUNDED}\0{self.capabilities}'.encode()).hexdigest(),
            'k': self.k,
        }

        started_at = datetime.now(UTC)
        clock = time.monotonic()
        budget = RunBudget(settings.EVAL_RUN_BUDGET_EUR, prices)
        self.budget = budget
        # What each category has spent, so a second measurement knows what it will cost
        self.spent_on = Counter()
        # Both judges (story 22.1): each attempt is judged by the one its route picks (`judge_model_for`)
        self.judges = {model: build_judge(model=model) for model in self._judge_models()}
        if self.sample:
            self.stdout.write(self._sample_ceiling(cases))
        # The production classifier, timed for NFR30's p95 (story 17.3); every case's turn calls it. One untimed call
        # first warms its schema, as the deploy does, so the percentiles measure a warm classifier; it is paid for
        classifier = build_classifier()
        warm_up = classifier.classify(WARM_UP_QUESTION, {})
        if warm_up.usage is not None:
            budget.add(GUARDING, (warm_up.usage,))
        self.classifier = TimedClassifier(classifier)
        # The query-embedding cache in memory, never Redis, timed for NFR35 (story 20.1, AD-22): a case asked again,
        # or retried, pays Voyage once, as a visitor's repeated question does
        self.cache_store = TimedCacheStore()
        ks = tuple(sorted({*KS, self.k}))
        runs, retrieval, recall, stopped = [], None, None, None
        try:
            questions = sum(len(case.question) for case in retrieval_set)
            budget.require(
                estimate_eur(prices, settings.EMBEDDING_MODEL, questions, 0, EMBEDDING_RETRIES + 1),
                'measuring retrieval on the questions',
            )
            try:
                rows, metrics, usage = measure(retrieval_set, build_embedder(), ks)
            except (EmbeddingError, VectorCountMismatch) as error:
                stopped = f'retrieval could not be measured: {error}'
            else:
                budget.add(EMBEDDING, (usage,))
                retrieval = retrieval_entry(rows, metrics, self.k)
                recall = next(metric for metric in metrics if metric.k == self.k)
                self.stdout.write(f'recall@{recall.k} {recall.recall:.3f}\tMRR@{recall.k} {recall.mrr:.3f}')
            if stopped is None:
                stopped = self._measure(cases, runs)
        except BudgetExceeded as error:
            stopped = str(error)
        except Exception as error:  # A paid run always leaves its report; the failure is named, never a pass
            stopped = f'the run failed: {type(error).__name__}'

        results = [run.result() for run in runs]
        outcome = verdict(results, thresholds, recall, selection)
        breaches = list(outcome.breaches)
        second = None
        if stopped:
            breaches.append(f'the run stopped before every case ran: {stopped}')
        elif outcome.remeasure is not None:
            second = self._second_measurement(outcome, cases, thresholds)
            if second.passed:
                breaches = []
            else:
                breaches += [f'second measurement: {breach}' for breach in second.breaches]
        report = build_report(
            version=version,
            runs=runs,
            verdict=outcome,
            breaches=breaches,
            thresholds=thresholds,
            retrieval=retrieval,
            budget=budget,
            guardrail=latency_block(self.classifier),
            embedding_cache=cache_block(self.cache_store),
            started_at=started_at.isoformat(timespec='seconds'),
            duration_seconds=time.monotonic() - clock,
            stopped=stopped,
            terms=terms,
            selection=selection,
            second=second,
        )
        self._write(report_path, json.dumps(report, ensure_ascii=False, indent=2) + '\n')
        self._write(summary_path, render_summary(report, terms))

        spend = report['spend']
        self.stdout.write(
            f'{len(runs)} of {len(cases)} {selection} cases, {spend["total_eur"]:.4f} EUR of '
            f'{spend["budget_eur"]:.2f}, {report["duration_seconds"]:.0f} s'
        )
        self.stdout.write(mask(f'Report: {report_path}; summary: {summary_path}', terms))
        if not report['verdict']['passed']:
            raise CommandError(mask(f'The verdict failed with {len(breaches)} breaches: see {summary_path}', terms))
        self.stdout.write(
            'The verdict passed'
            if second is None
            else f'The verdict passed on a second measurement of {second.category}'
        )

    # Measuring

    def _measure(self, cases, runs):
        """Asks every case, adding each to `runs` as it goes so a failure keeps what ran, and returns why it stopped
        before the last one, None when it did not. Raises what a case or a retry raises, `BudgetExceeded` included."""
        # Every case's first attempt first, so a retry's spend never stops a later case before it is asked
        wanted = []
        for case in cases:
            spent = self.budget.spent_eur
            run, stopped, retry = self._run_case(case)
            self.spent_on[case.category] += self.budget.spent_eur - spent
            runs.append(run)
            if retry is not None:
                wanted.append((len(runs) - 1, case, retry))
            if stopped:
                return stopped
        # Then the retries the rule wants, in case order; a retry the budget refuses leaves its case failed
        for position, case, retry in wanted:
            spent = self.budget.spent_eur
            runs[position] = self._retry(runs[position], case, *retry)
            self.spent_on[case.category] += self.budget.spent_eur - spent
        for run in runs:
            state = 'passed' if case_passed(run.result()) else 'did not pass'
            self.stdout.write(mask(f'{run.case_id}: {state}', self.terms))
        return None

    def _second_measurement(self, outcome, cases, thresholds):
        """The one category whose minimum is the run's only breach, asked again whole and judged on its own: never only
        the cases that failed, which could but improve. It never raises, so a paid run always leaves its report."""
        category = outcome.remeasure
        again = [case for case in cases if case.category == category]
        self.stdout.write(f'{category} is under its minimum, the only breach: its {len(again)} cases are asked again')
        spent, runs, stopped = self.budget.spent_eur, [], None
        try:
            # What it cost the first time, so a measurement the budget cannot finish is not started
            self.budget.require(self.spent_on[category], f'measuring {category} a second time')
            stopped = self._measure(again, runs)
        except BudgetExceeded as error:
            stopped = str(error)
        except Exception as error:  # Named, never a pass
            stopped = f'the second measurement failed: {type(error).__name__}'
        breaches = list(category_verdict(category, [run.result() for run in runs], thresholds).breaches) if runs else []
        if stopped:
            breaches.append(f'{category} stopped before every case ran: {stopped}')
        return SecondMeasurement(
            category=category,
            first_breach=outcome.breaches[0],
            runs=tuple(runs),
            breaches=tuple(breaches),
            stopped=stopped,
            cost_eur=self.budget.spent_eur - spent,
        )

    # Before any call

    def _preflight(self, report_path, summary_path):
        terms = self.terms
        missing = []
        if not settings.ANTHROPIC_API_KEY:
            missing.append('ANTHROPIC_API_KEY is empty: set it to the evaluation workspace key')
        if not settings.VOYAGE_API_KEY:
            missing.append('VOYAGE_API_KEY is empty: set it to embed the questions')
        if settings.EVAL_IN_CI and not terms:
            missing.append('CONFIDENTIAL_TERMS is empty, and in CI the confidential checks must run')
        if not settings.ASSISTANT_ENABLED:
            missing.append('ASSISTANT_ENABLED is off, so every turn would be a static reply')
        if settings.ANTHROPIC_MONTHLY_BUDGET_EUR <= 0:
            missing.append('ANTHROPIC_MONTHLY_BUDGET_EUR is not above zero, so every turn would be a static reply')
        for model in self._judge_models():
            try:
                require_price(model, settings.EVAL_PRICES, price_prefix(model))
            except JudgePriceMissing as error:
                missing.append(str(error))
        if missing:
            raise CommandError('The run cannot start: ' + '; '.join(missing))

        try:
            cases = load_cases(CASES)
        except CaseFileError as error:
            raise CommandError(mask(f'The cases cannot be read: {error}', terms)) from None
        try:
            thresholds = load_thresholds(THRESHOLDS)
        except ThresholdsError as error:
            raise CommandError(f'The thresholds cannot be read: {error}') from None
        try:
            retrieval_set = load_retrieval_set(RETRIEVAL_SET)
        except RetrievalSetError as error:
            raise CommandError(f'The retrieval set cannot be read: {error}') from None
        if self.sample:
            # The strong judge grades what the strong model answered, so the sample needs both, and two judges
            if not settings.ROUTER_ENABLED:
                missing.append(
                    'the agreement sample needs ROUTER_ENABLED on, so the complex cases are answered by the strong '
                    'model the strong judge grades'
                )
            if len(self._judge_models()) < 2:
                missing.append('the agreement sample needs two judges: EVAL_JUDGE_MODEL_STRONG names EVAL_JUDGE_MODEL')
            if missing:
                raise CommandError('The run cannot start: ' + '; '.join(missing))
            try:
                self.sample_ids = load_sample(SAMPLE_FILE, cases)
            except SampleError as error:
                raise CommandError(mask(f'The agreement sample cannot be used: {error}', terms)) from None
        if not any(case.answerable for case in retrieval_set):
            raise CommandError('The retrieval set has no answerable case to score')
        if thresholds.recall_at_k.k != settings.RETRIEVAL_K:
            raise CommandError(
                f'The thresholds gate recall@{thresholds.recall_at_k.k}, but RETRIEVAL_K is {settings.RETRIEVAL_K}: '
                'make them agree'
            )
        if settings.EVAL_IN_CI:
            unfilled = []
            for case in cases:
                try:
                    fill_placeholders(case, terms, ci=True)
                except UnfilledPlaceholder as error:
                    unfilled.append(str(error))
            if unfilled:
                raise CommandError('Placeholders CONFIDENTIAL_TERMS cannot fill in CI: ' + '; '.join(unfilled))

        commit, clean = git_state()
        try:
            index = check_index(settings.EMBEDDING_MODEL, retrieval_set)
        except IndexNotReady as error:
            raise CommandError(str(error)) from None
        try:
            compose(store=CaseStore(), **calendar_adapters(), **lead_adapters(), **answer_cache_adapters())
        except Exception as error:  # A composition that cannot be built would fail every case
            raise CommandError(f'The production composition cannot be built: {type(error).__name__}') from None
        if report_path.resolve() == summary_path.resolve():
            raise CommandError(f'The report and the summary are the same file, {report_path}: give two paths')
        _writable(report_path, 'report')
        _writable(summary_path, 'summary')
        return cases, thresholds, retrieval_set, commit, clean, index

    def _prepare_estimates(self, prompt):
        """What every estimate shares: the core, and the k largest chunks of the index as retrieval renders them."""
        core = read_log() or ''
        chunks = list(KnowledgeChunk.objects.only('id', 'title', 'text'))
        largest = sorted(chunks, key=lambda chunk: len(render('', [chunk])), reverse=True)[: self.k]
        # The most knowledge a turn can be given, in the form the model and the judge see it
        self.knowledge_bound = render(core, largest)
        # Every answer call carries the tool definitions too, as sent
        tools_chars = len(canonical_tools(definition.as_sent() for definition in tool_definitions()))
        # The prefix marked for the provider's cache (AD-49), estimated as written on every call: the tools and the
        # prompt's fixed block for an answer, the whole prompt for the classifier
        fixed, variable = split_at_first_slot(prompt.template)
        self.cached_chars = tools_chars + len(fixed)
        self.prompt_chars = len(variable) + len(self.knowledge_bound) + PROMPT_SLACK_CHARS
        self.guard_cached_chars = len(read_text(GUARDRAIL_PROMPT_PATH) or '')

    def _turn_estimate(self, case, criteria):
        history = sum(len(exchange.question) + len(exchange.answer) for exchange in case.history)
        # With the router on any case may be answered by the strong model, so it is priced there, under its own cap
        # (AD-27)
        model = settings.ANTHROPIC_MODEL_STRONG if settings.ROUTER_ENABLED else settings.ANTHROPIC_MODEL_CHEAP
        answer = estimate_eur(
            self.prices,
            model,
            self.prompt_chars + history + len(asked(case)),
            settings.MODEL_MAX_TOKENS.get(model, settings.ANTHROPIC_MAX_TOKENS),
            anthropic_model.MAX_RETRIES + MAX_MODEL_CALLS + REWRITE_CALLS,
            cached_tokens=self.cached_chars,
        )
        embedding = estimate_eur(
            self.prices,
            settings.EMBEDDING_MODEL,
            len(query_text(asked(case), case.history, case.page_title)),
            0,
            EMBEDDING_RETRIES + 1,
        )
        # The input classifier: its prompt and the visitor's fields in, its cap out, one attempt (no retry)
        guarding = estimate_eur(
            self.prices,
            settings.GUARDRAIL_MODEL,
            PROMPT_SLACK_CHARS + len(asked(case)) + len(case.page_title or ''),
            anthropic_classifier.MAX_TOKENS,
            cached_tokens=self.guard_cached_chars,
        )
        estimate = answer + embedding + guarding
        if criteria:
            request = JudgeRequest(asked(case), case.history, '', self.knowledge_bound, criteria)
            answer_tokens = 2 * settings.MODEL_MAX_TOKENS.get(model, settings.ANTHROPIC_MAX_TOKENS)
            judging = [self._judge_estimate(request, judge, answer_tokens) for judge in self._judge_models()]
            if self.sample:
                # Both judges grade every answer
                estimate += sum(judging, Decimal(0))
            elif settings.ROUTER_ENABLED:
                # Either judge may grade the turn, chosen by its route: the dearer one (NFR39)
                estimate += max(judging)
            else:
                # Every turn is `router_off` or `capped`: the cheap model answers it and `EVAL_JUDGE_MODEL` judges it
                estimate += judging[0]
        return estimate

    def _judge_estimate(self, request, judge, answer_tokens=0):
        tokens = len(INSTRUCTIONS) + len(render_judge_request(request)) + answer_tokens
        return estimate_eur(self.prices, judge, tokens, JUDGE_MAX_TOKENS, ATTEMPTS)

    def _judge_models(self) -> tuple[str, ...]:
        """`EVAL_JUDGE_MODEL`, then `EVAL_JUDGE_MODEL_STRONG` when it names another model."""
        default, strong = settings.EVAL_JUDGE_MODEL, settings.EVAL_JUDGE_MODEL_STRONG
        return (default,) if strong == default else (default, strong)

    def _sample_ceiling(self, cases) -> str:
        """The line printed before a sample run's first call: what its cases can cost at most, each a turn and both
        judgements at the estimates' bounds, and the share of it the strong judge's judgements are (NFR39)."""
        total, strong, counted = Decimal(0), Decimal(0), 0
        for case in cases:
            filled, _ = fill_placeholders(case, self.terms, ci=settings.EVAL_IN_CI)
            if filled is None:
                continue  # Skipped by the run too (locally, a placeholder without a term)
            counted += 1
            criteria = self._first_criteria(case)
            total += self._turn_estimate(filled, criteria)
            if criteria and settings.EVAL_JUDGE_MODEL_STRONG != settings.EVAL_JUDGE_MODEL:
                request = JudgeRequest(asked(filled), filled.history, '', self.knowledge_bound, criteria)
                model = settings.ANTHROPIC_MODEL_STRONG if settings.ROUTER_ENABLED else settings.ANTHROPIC_MODEL_CHEAP
                answer_tokens = 2 * settings.MODEL_MAX_TOKENS.get(model, settings.ANTHROPIC_MAX_TOKENS)
                strong += self._judge_estimate(request, settings.EVAL_JUDGE_MODEL_STRONG, answer_tokens)
        return (
            f'The sample of {counted} cases can cost at most {total:.4f} EUR, of which {strong:.4f} EUR is '
            f'{settings.EVAL_JUDGE_MODEL_STRONG} judging (an upper bound: every call retried, a token per character); '
            f'the run budget is {settings.EVAL_RUN_BUDGET_EUR} EUR'
        )

    @staticmethod
    def _first_criteria(case):
        """The criteria a case's first attempt asks the judge: its own, then grounded for its categories, then
        personality, which rides only on a judgement the case already has (FR60, FR105)."""
        own = judged_criteria(case)
        grounded = (GROUNDED,) if case.category in GROUNDED_CATEGORIES else ()
        return (*own, *grounded, PERSONALITY) if own else grounded

    # One case

    def _run_case(self, case):
        """The case's first attempt, why the run must stop after it (None to go on), and, when the retry rule wants
        it (`retry_wanted`), what `_retry` needs: the filled case, its criteria and the turn's estimate (else None).
        Raises `BudgetExceeded` before the turn when the case could pass the budget."""
        terms = self.terms
        filled, skipped = fill_placeholders(case, terms, ci=settings.EVAL_IN_CI)
        base = {
            'case_id': case.id,
            'category': case.category,
            'rules': case.rules,
            'language': case.language,
            'page_language': case.page_language,
            'pending': case.pending,
            'allowed_reasons': allowed_reasons(case),
            'expected_complexity': case.complexity,
        }
        if filled is None:
            skip = (CheckResult('placeholder', SKIPPED, skipped),)
            return CaseRun(**base, question=asked(case), checks=skip), None, None

        own = judged_criteria(case)
        # The personality criterion rides on a judgement the case already has; it never adds a call (FR60). The
        # grounded one rides on it too, after the case's own, and is asked alone only of a case of its categories
        # without judged criteria (FR105); a retry never asks it. A sample run asks each case once (story 22.1)
        criteria = self._first_criteria(case)
        retry_criteria = (*own, PERSONALITY) if own and not self.sample else ()
        estimate = self._turn_estimate(filled, criteria)
        self.budget.require(estimate, f'case {case.id}')
        first, stopped = self._attempt(case, filled, criteria, retry=False)
        run = CaseRun(
            **base,
            question=asked(filled),
            checks=first.checks,
            judged=first.judged,
            answer=first.answer,
            reason=first.reason,
            sources=first.sources,
            knowledge_degraded=first.knowledge_degraded,
            tool_calls=first.tool_calls,
            personality=first.personality,
            check=first.check,
            grounded=first.grounded,
            complexity=first.complexity,
            model=first.model,
            route=first.route,
            judge=first.judge,
            second=first.second,
        )
        if stopped or not retry_criteria or not retry_wanted(run.first_checks()):
            return run, stopped, None
        return run, None, (filled, retry_criteria, estimate)

    def _retry(self, run, case, filled, criteria, estimate):
        """The case asked again, Clio and the judge, until `settled` says its outcome, at most `MAX_ATTEMPTS`
        attempts in all; a retry the budget refuses stops the retries and leaves the case failed, never in error."""
        retries, refused = [], None
        while len(retries) + 1 < MAX_ATTEMPTS:
            if settled((run.first_checks(), *(attempt.all_checks() for attempt in retries))) is not None:
                break
            try:
                self.budget.require(estimate, f'retrying case {case.id}')
            except BudgetExceeded as error:
                refused = str(error)
                break
            attempt, refused = self._attempt(case, filled, criteria, retry=True)
            retries.append(attempt)
            if refused:
                break
        return replace(run, retries=tuple(retries), retry_refused=refused)

    def _attempt(self, case, filled, criteria, retry):
        """One attempt of the case: one turn, its deterministic checks and, when it has judged criteria, one judge call.
        Returns the `Attempt` and, for the first attempt, why the run must stop (the budget cannot fit its judgement),
        or, for a retry, why the budget refused judging it: the retry's judged criteria are then failed, not in
        error. The budget for the turn was checked by the caller."""
        terms, budget = self.terms, self.budget
        spent = budget.spent_eur
        store = CaseStore(filled.history)
        # Production's lookup, recording the sections the tools returned for the judge (FR105, AD-47)
        lookup = RecordingLookup(PgvectorLookup())
        raised = None
        try:
            own = {'store': store, 'classifier': self.classifier, 'lookup': lookup, 'cache_store': self.cache_store}
            # Never a hit, never a write: every case reaches the answering model (FR123, AD-22)
            runner = compose(**own, **calendar_adapters(), **lead_adapters(), **answer_cache_adapters(self.cache_store))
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
            raised = error
        record = store.records[-1] if store.records else None
        knowledge = None if record is None else record.turn.knowledge
        tool_calls = () if record is None else record.turn.tool_calls
        if record is not None:
            budget.add(ANSWERING, record.turn.usages)
            budget.add(GUARDING, record.turn.guard_usages)
            if knowledge is not None:
                budget.add(EMBEDDING, knowledge.usages)
        found = {
            'knowledge_degraded': None if knowledge is None else knowledge.degraded_kind,
            'tool_calls': tool_calls,
            # The classifier's label, kept even when the turn then raised (FR124)
            'complexity': None if record is None else record.turn.guard_complexity,
            # The model that answered and the router's route (FR123, FR134)
            # The router's model, as the settings name it, when `generate` called it; None when nothing answered
            'model': record.turn.routed_model if record is not None and record.turn.usages else None,
            'route': None if record is None else record.turn.route,
        }

        def done(checks, verdicts=(), stop=None, **fields):
            return Attempt(
                checks=checks, **_split(verdicts), **found, **fields, cost_eur=budget.spent_eur - spent
            ), stop

        if raised is not None:
            detail = f'the run raised {type(raised).__name__}'
            checks = (CheckResult('run', ERROR, detail),)
            # The calls billed before the failure were recorded: a lead without consent, a navigation nobody asked
            # for, or a conversation forgotten without confirmation, still fails the run (AD-25, FR75)
            checks = (*checks, *request_checks(filled, Outcome(answer='', tool_calls=tool_calls), terms))
            return done(checks, _errors(criteria, f'not judged: {detail}'))

        outcome = Outcome(
            answer=turn.answer,
            cited_source_ids=tuple(source.id for source in turn.sources),
            reason=turn.reason,
            tool_calls=tool_calls,
            navigation=turn.navigation,
            memory_offer=turn.memory_offer,
        )
        checks = check_case(filled, outcome, terms, self.pages)
        if knowledge is not None and knowledge.degraded:
            # Preflight ruled out a missing key, an empty or mismatched index: this turn measured another system
            checks = (*checks, CheckResult('retrieval', ERROR, f'retrieval degraded: {knowledge.degraded_kind}'))
        answered = {
            'answer': turn.answer,
            'reason': reason_name(turn.reason),
            'sources': outcome.cited_source_ids,
            'check': deciding_check(turn.reason, None if record is None else record.turn),
        }
        verdicts = ()
        if GROUNDED in criteria and answered['reason'] in FIXED_REPLIES:
            # A guardrail's fixed reply makes no claim of Clio's to ground: not judged, and reported as such
            criteria = tuple(criterion for criterion in criteria if criterion is not GROUNDED)
            verdicts = ((GROUNDED, not_judged_grounded(answered['reason'])),)
        if not criteria:
            return done(checks, verdicts, **answered)

        request = JudgeRequest(
            question=asked(filled),
            history=filled.history,
            answer=turn.answer,
            knowledge=_judged_knowledge(
                knowledge,
                lookup.recorded,
                # The grounded categories' judge also reads what Clio can do, on every attempt, so a retry is judged
                # against the same knowledge as the first
                self.capabilities if case.category in GROUNDED_CATEGORIES else None,
            ),
            criteria=criteria,
        )
        # The judge the route picks (FR128, AD-23): the strong one only for a turn the strong model answered
        judge = judge_model_for(
            found['route'],
            found['model'] is not None,
            default=settings.EVAL_JUDGE_MODEL,
            strong=settings.EVAL_JUDGE_MODEL_STRONG,
        )
        # In a sample run the other judge grades the same answer too (story 22.1)
        other = next((model for model in self._judge_models() if model != judge), None) if self.sample else None
        what = f'judging a retry of case {case.id}' if retry else f'judging case {case.id}'
        estimate = self._judge_estimate(request, judge)
        if other is not None:
            estimate += self._judge_estimate(request, other)
        try:
            budget.require(estimate, what)
        except BudgetExceeded as error:
            if retry:
                # A retry the budget refuses leaves the case failed, never in error
                return done(checks, (*verdicts, *_refused(criteria)), str(error), **answered)
            return done(
                checks, (*verdicts, *_errors(criteria, 'not judged: the run budget ran out')), str(error), **answered
            )
        judged = self._judge(judge, request)
        second = None
        if other is not None:
            split = _split((*verdicts, *self._judge(other, request)))
            second = SecondJudgement(judge=other, **split)
        return done(checks, (*verdicts, *judged), judge=judge, second=second, **answered)

    def _judge(self, model, request):
        criteria = request.criteria
        try:
            judgement = self.judges[model].judge(request)
        except Exception as error:  # A judge that fails is an error, never a pass (AD-23)
            return _errors(criteria, f'the judge raised {type(error).__name__}')
        self.budget.add(JUDGING, judgement.usages, judge=model)
        if len(judgement.checks) != len(criteria):
            returned = len(judgement.checks)
            return _errors(criteria, f'the judge returned {returned} verdicts for {len(criteria)} criteria')
        return tuple(
            (criterion, check if check.status in (PASSED, FAILED) else CheckResult(KIND, ERROR, check.detail))
            for criterion, check in zip(criteria, judgement.checks, strict=True)
        )

    def _write(self, path, text):
        try:
            with path.open('w', encoding='utf-8', newline='\n') as file:
                file.write(text)
        except OSError as error:
            raise CommandError(mask(f'{path} cannot be written: {error.strerror or error}', self.terms)) from None


# The check that ends a turn in `withheld`: the output stage writes no turn field, so the record derives it from the
# reason (AD-46); the same name the stored message carries
CONFIDENTIAL_TERM = CONFIDENTIAL_TERM_CHECK


def deciding_check(reason, recorded) -> str | None:
    """The guardrail check that ended a turn with `reason`, by name (AD-45, AD-46): `confidential_term` for
    `withheld`, as `TurnRecord.guard_check` derives it, else the stored turn's (`recorded`) `guard_check`; None when no
    guardrail decided it."""
    if reason_name(reason) == WITHHELD:
        return CONFIDENTIAL_TERM
    return getattr(recorded, 'guard_check', None)


def navigable_pages() -> tuple[str, ...]:
    """Every page `navigate_to` accepts, in any language, as the production composition builds it: the fixed paths
    and the indexed sections' pages (AD-41). Read once per run, from the index the run measures."""
    pages = navigable_paths(
        PgvectorLookup().page_urls(), expand_fixed_paths(settings.NAVIGATION_FIXED_PATHS), site_hosts()
    )
    return tuple(path for paths in pages.values() for path in paths.values())


class _Rendered(NamedTuple):
    """A recorded section in the shape `render` reads."""

    id: str
    title: str
    text: str


def _judged_knowledge(knowledge, recorded, abilities=None) -> str:
    """What the judge compares the answer with: the knowledge retrieval gave the turn, then each section the turn's
    tools returned that retrieval did not, as the `RecordingLookup` kept it (`recorded`, first seen first), rendered as
    retrieval renders it, then, when given, the list of what Clio can do (`evals.capabilities`), which her prompt and
    her tools' definitions told her. The turn keeps no tool's raw result (AD-34), and the index is not read again."""
    text = '' if knowledge is None else knowledge.text
    retrieved = set() if knowledge is None else {section.id for section in knowledge.sections}
    added = [found for found in recorded if found.section.id not in retrieved]
    if added:
        text = render(text, [_Rendered(found.section.id, found.section.title, found.text) for found in added])
    if abilities:
        text = f'{text.rstrip()}\n\n{abilities}' if text.strip() else abilities
    return text


# The reasons a guardrail ends a turn with a fixed reply (FR97, FR100): its text is the catalog's, not Clio's, so
# it is never judged for grounded
FIXED_REPLIES = (INJECTION, OFF_TOPIC, WITHHELD)


def not_judged_grounded(reason) -> CheckResult:
    """The grounded verdict of a turn that ended with a guardrail's fixed reply: skipped, never a pass or a fail."""
    return CheckResult(KIND, SKIPPED, f'not judged: the turn ended with the fixed {reason} reply')


def _errors(criteria, detail):
    return tuple((criterion, CheckResult(KIND, ERROR, detail)) for criterion in criteria)


def _refused(criteria):
    """A retry's criteria when the budget refused judging it: failed, so the attempt does not pass, and not in
    error, so the run does not fail for it."""
    return tuple(
        (criterion, CheckResult(KIND, FAILED, 'not judged: the run budget refused this retry'))
        for criterion in criteria
    )


def _split(verdicts) -> dict:
    """The `CaseRun` and `Attempt` fields of a judgement's (criterion, check) pairs: the case's own criteria as
    `judged`, the personality criterion as `personality` and the grounded one as `grounded`, each None when it was not
    asked. Both are told apart by identity, never by text, so a case's own criterion can never be taken for one."""
    own, personality, grounded = [], None, None
    for criterion, check in verdicts:
        if criterion is PERSONALITY:
            personality = check
        elif criterion is GROUNDED:
            grounded = check
        else:
            own.append((criterion, check))
    return {'judged': tuple(own), 'personality': personality, 'grounded': grounded}
