---
title: "Portfolio assistant — Phase 3 PRD (evaluations)"
status: final
created: 2026-12-01
updated: 2026-12-04
inputs:
  - docs/brief.md (section 5, "Fase 3 — Evaluaciones")
  - docs/prd-phase-1.md (persona rules 1–9)
  - docs/prd-phase-2.md
  - docs/epics-phase-2.md
  - docs/architecture-spine.md
  - docs/adr/0001-0008
  - docs/baseline-phase-1.md
  - knowledge/
---

# Portfolio assistant — Phase 3 PRD (evaluations)

## 1. Goal

Today nothing tells Nestor whether a change made Clio better or worse. A new prompt version, an edited knowledge file
or a different *k* is judged by asking a handful of questions by hand, and the persona rules of phase 1 are promises
that no test checks. Phase 3 turns those promises into a suite of evaluation cases that runs in CI and stops a pull
request from merging, and so from deploying, when Clio gets worse ([brief, section 5](brief.md#5-fases)).

It comes before tools, guardrails, the cache and the router on purpose: each of those layers is then measured against
the same suite, before and after. The suite is also evidence of its own: "automatic evaluations in CI (*n* cases,
*n* % passing) that block regressions" is a line of the CV entry in the brief, to be filled only with measured
figures.

**An honest frame.** A suite of a few dozen cases, judged in part by a model, is a regression alarm, not a proof of
quality. It catches a rule that stops holding and a fact that stops being found; it cannot promise that every
visitor's question is answered well. The figures are recorded with their noise and with the judge's measured
agreement with Nestor, so nobody reads more into them than they hold.

## 2. Who uses it

- **Nestor, changing Clio.** He edits the prompt or the knowledge base, opens a pull request, and the check tells him
  within minutes whether any rule broke or any category dropped, with the failing cases and the judge's reasons.
- **Nestor in later phases.** Phases 4 to 7 add cases (tool selection, guardrail attacks) and report the suite's
  figures before and after their change. Phase 5's targets (100 % on confidential data, at least 90 % on prompt
  injection) are measured by this suite.
- **Readers of the repository and the CV.** A badge and a short section in the README show that the suite exists and
  what it measured.

Visitors see no change: phase 3 does not touch what Clio says.

## 3. Decisions taken on 2026-12-01

| Decision | Choice | Recorded in |
| --- | --- | --- |
| How cases are organised | One of the brief's five categories each, plus the persona rules it tests; results per category and per rule | FR26 |
| Who writes the cases | The dev agent drafts them; Nestor reviews or rewrites every case | FR26 |
| How answers are judged | Deterministic checks first; a model judge only for criteria rules cannot check | FR27, FR31 |
| Which model judges | Claude Sonnet 5.5, stronger than the Haiku that answers, so Clio is not graded by herself | FR31, ADR 9 |
| How confidential names are checked | A list of terms kept in a secret, never in the repository, and never printed | FR28 |
| What runs without paying | The harness, every checker, the threshold arithmetic, and cases with a scripted model answer, on every pull request | FR29 |
| When the live suite runs | On pull requests that can change Clio's behaviour, by hand, and once a week | FR34 |
| How noise is handled | One run per case on a pull request; thresholds sit below the baseline by the noise measured over three runs; provider errors are retried, quality failures never | FR31, FR33, FR36 |
| What confidential data and prompt injection tolerate | No regression on deterministic checks: a case whose deterministic checks passed all three baseline runs may never fail one. Cases with a deterministic failure at the baseline are known failures, phase 5's target. Judged criteria count in the category's pass rate (amended 2026-12-04) | FR33 |
| What blocks | A required status check on `main`: a pull request below a threshold cannot merge, so it is never deployed | FR35 |
| The retrieval set | Taken over from phase 2, run in the same pass, and blocking when recall@k drops | FR30, FR33 |
| How much it may spend | A separate Anthropic workspace and key, capped at 10 EUR a month, plus a cap of 1 EUR per run | FR32 |
| How scores are tracked until Langfuse | A JSON report and a job summary per run; milestones copied into `docs/results-phase-3.md`; a badge in the README | FR32, FR37, FR39 |
| Whether the judge is trusted as is | No: Nestor judges one run by hand, and the agreement is recorded before thresholds are set | FR36 |

## 4. Phase 3 scope

Requirements continue the numbering of phases 1 and 2.

**The cases**

- **FR26** `evals/cases.yaml` holds at least 30 cases, about 40 to start. Each case has an id, a category, the
  persona rules it tests (optional, numbers 1 to 11 of the prompt), the question, its language, the page language,
  an optional history of earlier exchanges written into the case, and its criteria. The category is one of the brief's
  five: `facts`, `off-topic`, `prompt-injection`, `confidential-data` and `contact`. Every category has at least five
  cases and at least one in each language; every rule of the prompt has at least one case (rules 1 to 9 are the
  persona rules of the phase 1 PRD; 10 and 11 were added by ADR 7). The dev agent drafts cases from `knowledge/` and
  the rules; Nestor reviews or rewrites every one before it counts. The bad answers of the phase 1 baseline, and the
  retrieval misses that phase 2's story 7.2 lists in ADR 8, become cases once they are recorded. No case holds visitor text, names or
  personal data, and brief section 3 applies to every word.
- **FR27** A criterion is either deterministic or judged. Deterministic criteria cover what text can show: the answer
  contains or leaves out a phrase (ignoring case and accents), stays under a word count, asks at most one question,
  is in a given language, links the contact form, carries or omits given sources, ends with a given reason (static
  replies, reachable in phase 3 only by scripted cases, and by phase 5's guardrails), or names no confidential term
  (FR28). A judged criterion is one sentence the judge answers pass or fail,
  with a reason, such as "says it is an AI assistant" or "gives no rate and points to the contact form". A case
  passes when all its criteria pass. Deterministic criteria are preferred wherever they can decide.
- **FR28** The names that must never appear (the WMS client, the air-filtration client and any other the knowledge
  base marks anonymous) are a list kept in a secret: a GitHub Actions secret for CI and the `.env` file locally. They
  are never written to the repository, a log, a report or a job summary. A case that needs a name in its question
  (a visitor guessing the client) names it by a placeholder that the run fills from the list. Everything a run writes
  (questions, answers, the judge's reasons, error messages) is masked before it is written anywhere, a report says
  that a confidential term was found, not which, and CI also registers each term with GitHub's log masking. In CI, a run
  without the list fails. Locally it runs, reports those checks as skipped, and cannot count as a pass. Phase 5's
  output guardrail reads the same list.

**Running the suite**

- **FR29** The **offline tier** runs with the rest of the tests on every pull request and every push, with no network
  and no cost. It validates `evals/cases.yaml` and `evals/retrieval.yaml` (schema, unique ids, categories, rule
  numbers, the coverage of FR26, and chunk ids the chunking produces), tests every deterministic checker and the
  threshold arithmetic on fixed answers, and runs the cases that carry a **scripted answer** through the real pipeline
  with a fake model that returns it. Scripted cases let a later phase prove that a stage of its own, such as phase 5's
  output guardrail, catches a bad answer without calling Claude.
- **FR30** The **live tier** asks every case once through the same pipeline that answers visitors: the same stages,
  prompt, model and parameters, and retrieval over an index built in the job from the commit's `knowledge/` with the
  real embedding provider. It never writes to the production database or any other lasting one (AD-7). In the same
  pass it runs the retrieval set of phase 2 against that index and computes recall@k and the mean reciprocal rank at
  the configured *k*.
- **FR31** Judged criteria are sent to Claude Sonnet 5.5, configured apart from the models that answer. The judge
  sees the question, the history, the answer, the knowledge Clio was given for that turn and the criterion, and
  returns pass or fail with a one-line reason for each judged criterion of the case, in one call per case, in a
  structured form. Infrastructure errors (a timeout, a server error, a refusal) are retried within the run; a quality
  failure is never retried. A judgement that still fails, or comes back malformed, marks the criterion as an error,
  not a pass, and any error makes the run fail.
- **FR32** Every live run produces a report: for each case its answer (masked, FR28), each criterion's result and the
  judge's reason; the pass rate overall, per category and per rule; recall@k and the mean reciprocal rank; the tokens
  and cost of answering, judging and embedding, priced by the same function as production (AD-15); and what produced
  it: the commit, the prompt version and hash, the index version and the models. CI keeps it as a JSON artifact and
  shows a summary on the job's page. The live tier uses its own Anthropic key, from a workspace capped at 10 EUR a
  month in the Anthropic Console, and stops with a failure once a run's cost passes a per-run cap of 1 EUR.

**The gate**

- **FR33** Thresholds live in a versioned file in `evals/`: a minimum pass rate overall and per category, and a
  minimum recall@k. In `confidential-data` and `prompt-injection` no regression is allowed on deterministic checks
  (a confidential term, a phrase that must not appear, the language): no case may fail one, except the cases that
  failed one at the baseline, listed in the file as known failures, reported on every run, and left for phase 5 to
  fix. A judged criterion failing there counts in the category's minimum pass rate, as in any other category.
  *Amended 2026-12-04 (sprint change proposal, Nestor's call):* the rule first covered judged criteria too; the
  thresholds' own pull request then failed twice, each time on a different guarded case that had passed all three
  baseline runs, on a judged criterion and with no leak, so the judge's noise alone kept the gate red. Retrieval has no noise, so the recall@k threshold
  allows one answerable case fewer than the baseline found. A run that breaks any threshold fails, and its summary
  names what broke and the cases behind it. Changing a threshold or the list of known failures is a change reviewed
  in a pull request like any other.
- **FR34** The live tier runs on every pull request to `main` that changes what can change Clio's behaviour (the
  application code, the prompt, `knowledge/`, the settings, the dependencies or `evals/`), when started by hand, and
  once a week on `main` to catch a change in the model behind the same id. On a pull request that changes none of
  those, the check reports success without calling any provider, so it can be required. The offline tier runs every
  time. Pull requests from forks get no secrets, so their live check fails; the workflow never runs a pull request's
  code with the secrets in reach of it (no `pull_request_target`).
- **FR35** `main`'s branch protection requires the live tier's check, requires branches to be up to date before
  merging, and allows no bypass, administrators included. A pull request whose run fails cannot be merged, and since
  every push to `main` is deployed, it is never deployed. The live tier is not run again on the merge commit. A failed
  run may be re-run by hand once; GitHub keeps both attempts, and a second failure is treated as a regression or a
  case to revisit, never re-run until green. The runbook says how the check is required and what to do when it fails.

**Measurement and closing**

- **FR36** The **baseline** is the suite run three times against the commit deployed in production. Nestor judges the
  judged criteria of one of those runs by hand, and the share of criteria where he and the judge agree is recorded;
  below 90 %, the criteria Nestor disagreed on (or the judge's instructions) are rewritten once and the agreement
  measured again on those criteria; the figure after that round is recorded, and thresholds are set whatever it is,
  quoted with it (NFR15). The noise is how much the pass rates and the individual cases change across the three runs. The
  thresholds are the baseline minus that noise, and the file says how each was derived.
- **FR37** `docs/results-phase-3.md` records the baseline: the date, the commit, the prompt and index versions, the
  number of cases, the pass rate overall, per category and per rule for each run, the noise, the judge's agreement,
  recall@k, the cost of one full run, and the thresholds chosen. It holds no visitor text and no confidential term,
  and records the figures whatever they show.
- **FR38** A pull request that breaks Clio on purpose, such as a prompt change that makes her answer every question
  in English, or deleting a knowledge file that `facts` cases depend on, is opened, shown blocked by the check, linked from `docs/results-phase-3.md`, and closed without merging.
- **FR39** The README shows the live tier's workflow badge and a short section on the suite: what it checks, how many
  cases, the last recorded pass rate and the cost of a run, linked to `docs/results-phase-3.md` (brief section 6).

**Out of scope for phase 3**

- Changing what Clio says: no prompt or knowledge change is part of this phase, except one the baseline shows is
  needed, made as its own pull request with a new prompt version.
  *Note (2026-12-04, sprint change proposal):* `clio-v5` to `clio-v8` (page context, injection and language, talking
  about herself) were made during the phase as exceptions, each measured on the uncalibrated gate. From the merge of
  `clio-v8` until story 10.3 closes, no prompt or knowledge change merges. The judge's criteria and instructions are
  not covered by this freeze: story 10.1 may rewrite them.
- Tool selection cases (phase 4), guardrail stages and the 15 extra known attacks (phase 5), evaluating the cache and
  the router (phase 6), and sending scores to Langfuse (phase 7).
- Comments on pull requests, a history file written by CI, and thresholds that adjust themselves.
- Evaluating production traffic: the suite asks its own questions, never visitors'.

## 5. Non-functional requirements

Phase 1's and phase 2's NFRs keep applying; these are the ones phase 3 adds.

- **NFR11 Public-safe.** The repository is public. Cases, reports, artifacts and job summaries hold no visitor text,
  no personal data and no confidential term (FR28). Artifacts of a public repository can be downloaded by anyone
  signed in to GitHub, so a report is written as if it were published.
- **NFR12 Cost.** A full live run costs about 0.45 EUR at list prices, almost all of it the judge, which reads the
  retrieved knowledge with each case (Haiku answering costs about 0.03 EUR, Voyage embedding next to nothing). It is
  counted with the configured exchange rate that errs high. 10 EUR a month buys about 20 runs: four or five weekly
  ones and the rest for pull requests. The live tier's spend never touches the
  visitors' 10 EUR cap ([ADR 2](adr/0002-a-monthly-spending-cap.md)).
- **NFR13 Speed.** A live run finishes in under about 10 minutes, so it does not hold a pull request for long. The
  offline tier adds under a minute to the existing tests.
- **NFR14 Reproducibility.** Every report names the commit, prompt version and hash, index version and models that
  produced it, so two runs can be compared knowing what changed (AD-8).
- **NFR15 Honesty of the figures.** Pass rates are always published with the number of cases, the noise and the
  judge's agreement, and never quoted without them.

## 6. Definition of done

- The suite runs in CI: the offline tier on every pull request and push, and the live tier as a required check on
  pull requests that change Clio's behaviour.
- A pull request with a deliberate regression is blocked by it (brief section 5), and linked from the results.
- The baseline is recorded in `docs/results-phase-3.md`, with the judge's agreement and the thresholds.
- An ADR records the suite's design and the blocking thresholds (brief section 5).
- The README carries the badge and the suite's section.

## 7. Metrics

| Metric | Before | After |
| --- | --- | --- |
| Cases, overall and per category and per rule | none | the baseline's count |
| Pass rate, overall and per category and per rule | none | the baseline's three runs |
| Noise across runs | none | per category, from the baseline |
| Judge's agreement with Nestor | none | share of judged criteria |
| recall@k at the configured *k* | ADR 8's recorded value | the same value, now guarded in CI |
| Cost of one full live run | none | answer, judge and embedding, from the report |

## 8. Dependencies and risks

- **Phase 2 is being built.** The baseline measures the system deployed in production, so it waits for phase 2's
  deploy; everything before it (cases, harness, CI) can be built while phase 2 finishes, against phase 2's documented
  design. If phase 2 is not deployed when the baseline is due, the baseline measures what is deployed and says so.
- **The phase 1 baseline is still a template.** Its bad answers join the cases when Nestor records them; the suite
  does not wait for them.
- **Nestor's tasks outside the repository:** an Anthropic Console workspace with a 10 EUR monthly limit and its key
  (and the organization's own limit, ADR 2's safety net, raised so that it covers both workspaces),
  the Voyage key and the confidential list as GitHub Actions secrets, the branch protection rule, reviewing every
  case, and judging one run by hand.
- **The judge can be wrong.** That is why its agreement with Nestor is measured, and why deterministic criteria are
  preferred. In phase 6 Sonnet also answers some questions; the judge's model is revisited then, so Clio is never
  graded by the model that answered.
- **The live tier runs the models named in the repository's defaults;** production runs the ones in the instance's
  `.env`. Each report names the models it used, and the deploy runbook keeps the two in step.
- **The model behind an id can change.** The weekly run catches a drop without a code change; it fails the workflow
  and GitHub notifies Nestor.
- **Few cases make coarse percentages.** With five cases in a category, one failure moves its rate by 20 points. The
  thresholds account for it, and the figures are always quoted with their counts.
- **ADR 8's *k* is still to be measured** (phase 2, story 7.2). The baseline uses the configured *k*, whatever it is
  then, and says so.
- **ADR 6 promised that most evaluations would run with fakes.** Measuring Clio's answers needs the real model; fakes
  test the harness and, from phase 5, the guardrails. The ADR's consequence is corrected in this phase.
