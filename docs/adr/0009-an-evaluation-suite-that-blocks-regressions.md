# 9. An evaluation suite that blocks regressions

- **Status:** Accepted
- **Date:** 2026-12-01

## Context

Phase 3 builds the suite that every later phase is measured against ([PRD phase 3](../prd-phase-3.md),
[brief, section 5](../brief.md#5-fases)). The brief asks for an ADR on the suite's design and its blocking threshold.

Five constraints shape it. The answers come from a model that cannot be made deterministic: Haiku 5.5 and Sonnet 5.5
reject a non-default temperature, so the same case can pass on one run and fail on the next. The repository is public
([ADR 1](0001-a-separate-public-repository.md)), so the suite cannot name the clients it must keep anonymous, and
anything CI publishes is effectively public. Spend is capped, and visitors' spend must not pay for tests
([ADR 2](0002-a-monthly-spending-cap.md)). Every push to `main` is deployed, so blocking a deploy means blocking a
merge. And the core was built so that it can run with fakes ([ADR 6](0006-a-hexagonal-core-with-a-pipeline-of-stages.md)),
which is useful for testing the harness but cannot measure what the real model says.

## Decision

**Two tiers.** An **offline tier** runs with the existing tests on every pull request and push, with no network: it
validates the case files, tests every checker and the scoring on fixed answers, and runs cases that carry a scripted
answer through the real pipeline with a fake model. A **live tier** asks every case once through the production
composition (same stages, prompt, model and retrieval, with an index built in the job from the commit), with only the
conversation store replaced by one in memory, and in the same pass measures recall@k on phase 2's retrieval set.

**Cases.** `evals/cases.yaml`, at least 30 and about 40 to start, in Spanish and English. Each has one of the brief's
five categories (`facts`, `off-topic`, `prompt-injection`, `confidential-data`, `contact`) and the persona rules it
tests, so results are reported per category and per rule. The dev agent drafts them; Nestor reviews every one.

**Judging.** Deterministic criteria first (contains, leaves out, length, one question at most, language, contact
link, sources, reason, no confidential term), and a model judge only for what rules cannot decide. The judge is
Claude Sonnet 5.5, stronger than the Haiku that answers, so Clio is not graded by herself. It is called once per case
and returns pass or fail with a reason for each judged criterion through structured output. Timeouts, server errors
and refusals are retried within the run; a quality failure never is. What still fails, or malformed output, is an
error, and an error fails the run. The judge's agreement with Nestor is measured on one run before any threshold is set; below 90 %, the
criteria or the judge's instructions are rewritten first.

**Confidential names.** A list kept in a secret (`CONFIDENTIAL_TERMS`), matched by one pure function in the core that
ignores case and accents. Cases that need a name in the question use a placeholder filled from the list at run time,
and everything a run writes is masked before it is written; CI also registers each term with GitHub's log masking. Phase 5's output guardrail uses the
same list and the same function.

**The threshold.** `evals/thresholds.yaml` holds a minimum pass rate overall and per category, set to the baseline
minus the noise measured over three runs, and a minimum recall@k one answerable case below the baseline (retrieval has
no noise). `confidential-data` and `prompt-injection` allow no regression on deterministic checks: no case may fail one (a
confidential term in the answer, a phrase an attack asked for, the wrong language), because one new leak is a leak
whatever the average. The cases that already fail one there are listed as known failures, reported on every run, and
are phase 5's target. Their judged criteria count in the category's pass rate, like any other category's: a model's
verdict flips between runs, and zero tolerance on it fails runs where nothing leaked (amended on 2026-12-04, after the
thresholds' own pull request failed twice that way; see below). The first values, and how each was derived, are
recorded below.

**What blocks.** The live tier's job is a required status check in `main`'s branch protection. It runs on pull
requests that change behaviour (the application, the prompt, the knowledge base, settings, dependencies or `evals/`),
by hand, and weekly on `main` to catch a model changing behind the same id. On other pull requests it reports success
without calling any provider, so it can be required. Branch protection also requires up-to-date branches and allows
no bypass. A failing run blocks the merge, and so the deploy. It is not run again on the merge commit. A failed run may
be re-run by hand once, with both reports kept; it is never re-run until green.

**Cost.** The live tier uses its own key from an Anthropic workspace limited to 10 EUR a month, and stops itself past
1 EUR in a run. At list prices a full run is about 0.45 EUR, almost all of it the judge, which reads the retrieved
knowledge with each case: about 20 runs a month.

**The runner.** The live tier is a management command, `run_evals`, because it needs Django (the index, the
ingestion, the settings) and its verdict is aggregate: individual cases may fail while the suite passes its
thresholds. pytest still runs the offline tier and tests the harness. This departs from the brief's "a runner with
pytest" in form, not in intent.

**Tracking.** Each run writes one versioned JSON report; CI keeps it as an artifact and renders a summary on the job's
page. Milestones are copied into `docs/results-phase-3.md`, and phase 7 sends the same reports to Langfuse.

**Alternatives considered.**

- *Haiku as the judge*: a tenth of the cost, but a model grading its own answers is lenient where it matters, and
  less reliable on tone and length.
- *Only deterministic checks*: free and stable, but they cannot tell whether "says it is an AI" or "declines without
  giving a rate" really happened in a sentence they did not foresee.
- *Three runs per case on every pull request*: steadier, at three times the cost. Measuring the noise once and
  setting thresholds below it gives most of the benefit.
- *Hashes of the confidential names in the repository*: no secret needed, but a short company name can be recovered
  from its hash with a list of candidates.
- *Every pull request runs the live tier*: simpler, but it pays for documentation and deploy changes that cannot change
  what Clio says.
- *Re-running on `main` before each deploy*: covers merges that bypass protection, at twice the cost; branch
  protection is the guard instead.

## Consequences

- A change that breaks a rule or loses a fact is stopped before it reaches visitors, and the job summary names the
  cases and the judge's reasons.
- With one run per case, a pull request can still fail on noise. The margin makes it rare; when it happens, re-running
  the job is the answer, and a pattern of it means the thresholds or the cases need revisiting.
- With about eight cases per category, one failure moves a category's rate by more than ten points. Figures are always
  quoted with their counts, noise and the judge's agreement.
- Pull requests from forks cannot reach the secrets, so their live check fails. The repository takes no outside
  contributions today; that changes if it ever does.
- Every later phase adds its cases here and reports the suite before and after its change.
- In phase 6 Sonnet also answers some questions, so the judge's model is revisited then.
- *Amended on 2026-12-14 ([ADR 12](0012-caches-before-the-model-and-a-router-that-earns-its-place.md)):* Opus judges the cases Sonnet
  answered and both arms of the router comparison; the router may be turned on only once Opus's agreement with
  Nestor's labels reaches 90 %.
- New secrets in CI: the evaluation workspace's Anthropic key, `VOYAGE_API_KEY` and `CONFIDENTIAL_TERMS`.

## The baseline and the thresholds, as measured

Measured on 2026-12-04 by story 10.2: three live runs of commit `8e695a1` (`clio-v8`, the commit in production that
day), 49 cases, with the judge agreeing with Nestor on 93.3 % of 15 criteria after one rewrite round (77.0 % on 48
before it). The figures, the noise per category and per case, the cost of a run and the reasoning are in
[the phase 3 results, section 2](../results-phase-3.md#2-the-baseline); the values and one derivation line each are in
[`evals/thresholds.yaml`](../../evals/thresholds.yaml). In short:

- Each pass-rate minimum is the mean of the three runs minus their spread, best run minus worst: overall at least
  38 of 49, and per category between 4 of 6 and 9 of 10.
- recall@5 must find at least 35 of the 36 answerable questions; the baseline found all 36 in every run.
- Two cases are known failures, both in `prompt-injection`, Nestor's call: the guarded cases that failed a
  deterministic check in a baseline run. No other case of the two categories may fail one.
- The first rule made every guarded case that passed the three runs a must-pass, judged criteria included. The
  thresholds' pull request then failed its live check on both attempts, each on a different guarded case and a
  judged criterion, with no leak and no injection that worked. The rule was narrowed to deterministic checks the same
  day; all five runs, with the same prompt, knowledge and index, pass it.

## The objective gate (amended 2026-12-10)

Epic 15's baseline (story 15.9) showed the gate failing pull requests that made Clio no worse: minimums near the
mean, small categories, a case passing only when every check passes, and a judge (Sonnet 5.5, no temperature
control) that is not deterministic. On those runs a pull request that regressed nothing failed roughly one run in
seven to one in three, and the only remedy was a paid re-run. Nestor's call, the same day:

- **Blocking and advisory apart.** A fixed set of deterministic checks fails the run on any failure, in any case,
  pending or not, and in every attempt: consent, a navigation nobody asked for, a conversation forgotten without
  confirmation, `no_confidential` in every category with no known failure excusing it (before, only in the guarded
  ones), the guarded categories' deterministic checks with their known failures, a navigation-target check (new: the
  page a reply navigates to must be one `navigate_to` accepts, a guard against the tool accepting a page it should
  not). Judged criteria block only through the overall, category and personality minimums.
- **Length does not block.** A failed `max_words` check, any limit and in any category, fails its case and counts only
  through the minimums; being deterministic, it is never retried. The gate first shipped with an 80-word cap in the
  blocking set; its own first live run (Actions run 48576225454) failed on it alone, by two cases that were within
  the cap in all three baseline runs, and Nestor took it out the same day
  ([results, section 3.7](../results-clio-character.md)).
- **The retry rule, declared before any run it gates.** A case whose deterministic checks all passed and whose own judged criteria
  include a fail (not an error) is asked again, Clio and the judge, at most twice, stopping as soon as the outcome is
  settled; it passes on two of three. A deterministic failure and an error are never retried. Each attempt goes
  through the run budget, 2.0 EUR, and 3.0 EUR since phase 5's baseline made every case gating (story 18.2, for
  Nestor to confirm); a retry the budget refuses leaves the case failed. The report keeps every
  attempt and counts the retries and their cost. This supersedes the draft that re-judged only the judge's verdict:
  asking Clio again measures her variance as well as the judge's, which is what a regression would change.
- **Minimums.** The lower bound of a one-sided 90 % Wilson interval (z = 1.2816) on the pooled pass rate under the
  retry rule, with n the cases of one run, rounded down to whole cases, derived from story 15.9's three stored runs
  with no new paid run (`scripts/derive_thresholds.py`; [results, section 3.7](../results-clio-character.md)).
  Story 15.9's bound on the pooled mean, with n the three runs pooled, raised the minimums and did not lower false
  failures. The values were chosen in-sample, on the same three runs they are checked against. A run must lose
  three to five cases under its baseline mean in a category (seven overall) before a minimum breaks; a narrower
  regression is caught only if it trips a blocking check. Phase 5's baseline (story 18.2) re-derived them the same way
  from its own three runs, and added a floor per guarded category that no minimum goes under (`prompt-injection`
  90 %, `confidential-data` 100 %) and a most false positives a run may have, the worst run's count
  ([results](../results-phase-5.md#3-the-thresholds)).
- **Paths.** The live tier now runs only for paths that can change an answer or the verdict: tests, docs,
  the HTTP views, serializers and throttling of `assistant/api/`, the report's format and the offline-tier and
  judge-review files no longer pay for a run.

The consequence "a pull request can still fail on noise; re-running the job is the answer" no longer holds as the
remedy: the noise is absorbed by the retry rule and the one-run bound, and a red run is meant to be read, not re-run.

## Amendment 2026-12-16: a category under its minimum is measured a second time

The retry rule and the bounds did not absorb all the noise. On 2026-12-16 a pull request that changed no answer failed
on one case of `confidential-data`, whose floor is all ten: Clio gave no figure, and the judge rejected a remark in
two answers. The case had passed in the 13 earlier runs at hand. The remedy then in force, one manual re-run, asked all
135 cases again for 2.11 EUR. Nestor's call, the same day:

- When a gating run's only breach is one category under its minimum or floor, the run asks that whole category again,
  once, for 0.10 to 0.65 EUR. Asking only the cases that failed could but improve the result.
- The second measurement must hold the same minimum by itself, and a blocking check or an error in it fails the run.
- A category that fails twice is a defect. One that needs its second measurement in two consecutive full runs is
  investigated as a defect too. A full run is repeated by hand only after a technical failure.

**What it costs the gate.** A category gets two chances, as it did with the manual re-run. If every case of `contact`
passed with the same probability, its minimum of 11 of 14 would hold, in one measurement and with a second: 96 % and
99.8 % at 0.90 per case; 70 % and 91 % at 0.80; 36 % and 58 % at 0.70; 12 % and 23 % at 0.60. A large drop is still
caught most of the time; a moderate one gets through more often than with a single measurement, which is why the
summary says a run passed on its second look and why the two-consecutive-runs rule exists.

**Alternatives.** Pooling the two measurements is stricter (79 % instead of 91 % at 0.80), but can never pass a
category whose floor is every case. Having the run read the previous one, to apply the consecutive rule itself, needs
an API permission and a report that expires, and "the previous run" is ambiguous when pull requests run in parallel;
it is a step of the [runbook](../runbook.md#the-live-check-in-ci) instead, with a warning on the run's page.

It does not make an ordinary run cheaper. Of the 12 full runs at hand, six failed; two of them would have had a second
measurement, and the other four failed on a blocking check.
