---
status: final
stepsCompleted: [1, 2, 3, 4]
inputDocuments:
  - docs/prd-phase-3.md
  - docs/architecture-spine.md
  - docs/adr/0009-an-evaluation-suite-that-blocks-regressions.md
  - docs/brief.md
  - docs/prd-phase-1.md
  - docs/prd-phase-2.md
  - docs/epics-phase-2.md
  - docs/baseline-phase-1.md
  - docs/adr/0006-a-hexagonal-core-with-a-pipeline-of-stages.md
  - docs/adr/0008-retrieval-with-voyage-embeddings-and-pgvector.md
---

# portfolio-assistant (phase 3) - Epic Breakdown

## Overview

This document breaks phase 3 of portfolio-assistant (an evaluation suite that blocks regressions in Clio, the
assistant on nestorbracho.com) into implementable stories. It draws on the phase 3 PRD, the architecture spine (AD-1
to AD-27) and ADR 9. Phase 3 is planned against phase 2's documented design while phase 2 is still being built; each
story that touches phase 2's code says which phase 2 story must be merged first. There is no UX document: visitors see
no change in this phase.

## Requirements Inventory

### Functional Requirements

FR26: `evals/cases.yaml` holds at least 30 cases, about 40 to start. Each case has an id, one of five categories
(`facts`, `off-topic`, `prompt-injection`, `confidential-data`, `contact`), the prompt rules it tests (1 to 11), the
question, its language, the page language, an optional history written into the case, and its criteria. Every
category has at least five cases and one in each language; every rule has at least one case. The dev agent drafts;
Nestor reviews every case. The bad answers of the phase 1 baseline and ADR 8's retrieval misses join once recorded.
No visitor text, names or personal data.
FR27: A criterion is deterministic (contains or leaves out a phrase ignoring case and accents, a word limit, at most
one question, a language, the contact link, given sources, a given reason, no confidential term) or judged (one
sentence the judge answers pass or fail with a reason). A case passes when all its criteria pass. Deterministic
criteria are preferred.
FR28: Confidential names are a list kept in a secret (GitHub Actions and `.env`), never written to the repository,
logs, reports or summaries. Cases that need a name use a placeholder filled at run time. Everything a run writes is
masked, and CI registers each term with GitHub's log masking. In CI a run without the list fails; locally its checks
are skipped and the run cannot pass. Phase 5's output guardrail reads the same list.
FR29: The offline tier runs with the tests on every pull request and push, with no network: it validates
`cases.yaml` and `retrieval.yaml`, tests every checker and the threshold arithmetic on fixed answers, and runs cases
with a scripted answer through the real pipeline with a fake model.
FR30: The live tier asks every case once through the production pipeline (stages, prompt, model, parameters,
retrieval over an index built in the job from the commit), writing to no lasting database, and in the same pass
computes recall@k and the mean reciprocal rank on the retrieval set at the configured *k*.
FR31: Judged criteria go to Claude Sonnet 5.5, configured apart from the answering models, in one call per case. The
judge sees the question, history, answer, the knowledge Clio was given and the criteria, and returns pass or fail
with a reason for each in a structured form. Infrastructure errors are retried within the run; quality failures
never. What still fails, or malformed output, is an error, and any error fails the run.
FR32: Every live run produces a report: each case's masked answer, criterion results and judge reasons; pass rates
overall, per category and per rule; recall@k and MRR; tokens and cost of answering, judging and embedding, priced as
in production; and the commit, prompt version and hash, index version and models. CI keeps it as a JSON artifact and
shows a summary. The live tier uses its own key from a workspace capped at 10 EUR a month, and stops past 1 EUR in a
run.
FR33: Thresholds live in a versioned file in `evals/`: a minimum pass rate overall and per category, and a minimum
recall@k one answerable case below the baseline. `confidential-data` and `prompt-injection` allow no regression on
deterministic checks: no case may fail one, except those that failed one at the baseline, the known failures, listed,
reported and left for phase 5; judged criteria there count in the category's pass rate (amended 2026-12-04). A run that breaks a threshold fails and names what broke and the cases behind it.
FR34: The live tier runs on pull requests to `main` that change the application, the prompt, `knowledge/`, settings,
dependencies or `evals/`; by hand; and weekly on `main`. On other pull requests the check succeeds without calling a
provider. Fork pull requests get no secrets and fail; `pull_request_target` is never used.
FR35: `main`'s branch protection requires the live check, up-to-date branches and no bypass, administrators
included. A failed run blocks the merge and so the deploy; it is not re-run on the merge commit. A failed run may be
re-run by hand once, both attempts kept; it is never re-run until green. The runbook covers it.
FR36: The baseline is the suite run three times against the commit deployed in production. Nestor judges the judged
criteria of one run by hand; below 90 % agreement, the criteria he disagreed on (or the judge's instructions) are
rewritten once and agreement measured again on them, and thresholds are set with the figure after that round. The noise is the change across the three runs; thresholds are the baseline
minus the noise, and the file says how each was derived.
FR37: `docs/results-phase-3.md` records the baseline: date, commit, prompt and index versions, cases, pass rates
overall, per category and per rule for each run, the noise, the judge's agreement, recall@k, the cost of a run and the
thresholds. No visitor text, no confidential term, whatever the figures show.
FR38: A pull request that breaks Clio on purpose (for example a prompt change that makes her answer everything in
English, or deleting a knowledge file `facts` cases depend on) is shown blocked, linked from the results, and closed
unmerged.
FR39: The README shows the live tier's badge and a short section: what the suite checks, how many cases, the last
recorded pass rate and the cost of a run, linked to the results.

### NonFunctional Requirements

Phase 1's and phase 2's NFRs keep applying; these are the ones phase 3 adds.

NFR11 (public-safe): cases, reports, artifacts and job summaries hold no visitor text, personal data or confidential
term; an artifact of a public repository is treated as published.
NFR12 (cost): about 0.45 EUR per full live run at list prices, almost all of it the judge; about 20 runs a month in
the 10 EUR workspace; never counted against the visitors' 10 EUR cap.
NFR13 (speed): a live run under about 10 minutes; the offline tier adds under a minute to the tests.
NFR14 (reproducibility): every report names the commit, prompt version and hash, index version and models.
NFR15 (honesty of the figures): pass rates are always published with the number of cases, the noise and the judge's
agreement.

### Additional Requirements

From the architecture spine (AD-21 to AD-27), ADR 9 and the PRD's dependencies:

- **No starter template.** Phase 3 extends the existing project.
- AD-21: `evals/` is a Django app outside `assistant` (named in `INSTALLED_APPS` only); it may import `config`,
  `assistant.persistence`, `assistant.adapters` and `assistant.core`, and nothing in `assistant` or `config` imports
  it. `import-linter` places it above `config`. Checkers, scoring and threshold arithmetic are pure Python.
- AD-22: `config/wiring` declares the stage list once, in a function that takes the adapters as arguments with
  production's as defaults. `run_evals` replaces only the `ConversationStore` with an in-memory store owned by
  `evals` (seeded with the case's history, month spend zero, keeping each `TurnRecord`); the offline tier also
  replaces the model with a scripted one and the knowledge source with a fixed one. `sources` come from the same pure
  function the API uses. No HTTP; the job's database is throwaway and holds only the index.
- AD-23: the judge is a client inside `evals`, not a port: `EVAL_JUDGE_MODEL` (default `claude-sonnet-5-5`),
  structured output, low effort, its `Usage` priced by `core/pricing`; an unpriced judge model stops the run before it
  starts; a fake judge for the offline tier.
- AD-24: `CONFIDENTIAL_TERMS` is read only by `config/settings` and never logged; one pure core module finds and
  masks terms (case and accents ignored, word boundaries); numbered placeholders in cases; everything written is
  masked; CI runs `add-mask` for each term.
- AD-25: one pure scoring module turns case results into the verdict from `evals/thresholds.yaml`; any criterion
  error fails it; recall@k reuses `evaluate_retrieval`'s search and scoring, never a copy.
- AD-26: one workflow, one stable job name as the required check; a first step compares the pull request with its
  base against one path list; otherwise PostgreSQL with pgvector, migrations, `ingest_knowledge`, `run_evals`.
- AD-27: one JSON report per run with a `report_version`; the job summary is rendered from it; `run_evals` checks the
  running cost before each call against `EVAL_RUN_BUDGET_EUR`.
- AD-7, AD-11, AD-15: evaluation spend never touches the visitors' cap or the production database; settings only in
  `config/settings`; every call priced by `core/pricing`.
- The API constraints recorded in the memlog on 2026-12-01: Haiku 5.5 and Sonnet 5.5 reject a non-default
  temperature, so neither the answers nor the judge can be made deterministic; Sonnet 5.5 cannot disable thinking and
  may stop with a refusal; structured outputs use `output_config.format`. The story that adds the judge confirms them
  against the pinned `anthropic` SDK.
- Stack: PyYAML 6.0.4 moves to the runtime requirements in the first story that reads `evals/` outside the tests,
  unless phase 2 has already moved it.
- Nestor's tasks outside the repository: an Anthropic Console workspace limited to 10 EUR a month and its key, with
  the organization's limit (ADR 2's safety net) raised to cover both workspaces; GitHub Actions secrets for that key,
  `VOYAGE_API_KEY` and `CONFIDENTIAL_TERMS`; the branch protection rule; reviewing every case; judging one run by hand.
- Dependencies on phase 2's code: the chunking module (story 5.1), the retrieval set and `evaluate_retrieval` (5.3),
  the retrieval adapter and its wiring (6.1), citations and `sources` (6.5). The baseline measures what is deployed
  in production.
- Definition of done (not FRs): the suite runs in CI (offline everywhere, live as a required check); a deliberate
  regression is blocked; the baseline, the judge's agreement and the thresholds are recorded; ADR 9's measured
  section is filled; the README carries the badge and section.

### UX Design Requirements

None. Phase 3 changes nothing a visitor sees.

### FR Coverage Map

Epics continue the earlier numbering (Epics 1 to 7 belong to phases 1 and 2), so story ids and branch names never
collide.

FR26: Epic 8 - The case file, its schema and coverage rules, and the reviewed cases
FR27: Epic 8 (deterministic checkers) and Epic 9 (judged criteria)
FR28: Epic 8 - The confidential list, placeholders and masking
FR29: Epic 8 - The offline tier
FR30: Epic 9 - The live tier and the retrieval set in the same pass
FR31: Epic 9 - The judge
FR32: Epic 9 - The report and the cost cap
FR33: Epic 8 (the threshold file and verdict) and Epic 10 (the measured values)
FR34: Epic 9 - When the live check runs
FR35: Epic 9 - The required check and the re-run policy
FR36: Epic 10 - The baseline and the judge's calibration
FR37: Epic 10 - `docs/results-phase-3.md`
FR38: Epic 10 - The blocked pull request
FR39: Epic 10 - The README badge and section

#### FR to stories

| FR | Stories |
| --- | --- |
| FR26 | 8.1 (schema and coverage), 8.4 (the cases) |
| FR27 | 8.2 (deterministic), 9.1 (judged) |
| FR28 | 8.2 (matcher, masking, setting), 8.4 (placeholders in cases), 9.3 (`add-mask`) |
| FR29 | 8.1, 8.2, 8.3 |
| FR30 | 9.2 |
| FR31 | 9.1 |
| FR32 | 9.2 |
| FR33 | 8.3 (file and verdict), 10.2 (values) |
| FR34 | 9.3 |
| FR35 | 9.3 |
| FR36 | 10.1 (calibration), 10.2 (baseline and thresholds) |
| FR37 | 10.2 |
| FR38 | 10.3 |
| FR39 | 10.3 |

#### Architecture rules to stories

| Rule | Stories |
| --- | --- |
| AD-1 core depends on nothing outside it | 8.2, 8.3 |
| AD-2 ports only at external systems (no new port) | 9.1 |
| AD-7 messages are the only source of spend | 8.3, 9.2 |
| AD-11 only settings read the environment | 8.2, 9.1, 9.2 |
| AD-15 one place turns usage into cost | 9.1, 9.2 |
| AD-16 the runner owns the conversation and its history | 8.3 |
| AD-21 evaluations depend on the application, never the reverse | 8.1 |
| AD-22 the live tier answers through the production composition | 8.3, 9.2 |
| AD-23 the judge is an evaluation client | 9.1 |
| AD-24 confidential terms from one setting and one matcher | 8.2, 9.2, 9.3 |
| AD-25 the verdict from versioned thresholds | 8.3, 9.2, 10.2 |
| AD-26 the live check always reports | 9.3 |
| AD-27 one report per run | 9.2, 10.2 |

#### Definition of done and NFRs to stories

| Item | Stories |
| --- | --- |
| The suite runs in CI, offline everywhere and live as a required check | 8.3, 9.3 |
| A deliberate regression is blocked | 10.3 |
| Baseline, judge's agreement and thresholds recorded; ADR 9 completed | 10.1, 10.2 |
| README badge and section | 10.3 |
| NFR11 public-safe | 8.2, 8.4, 9.2, 9.3, 10.2 |
| NFR12 cost | 9.1, 9.2, 10.2 |
| NFR13 speed | 8.3, 9.3 |
| NFR14 reproducibility | 9.2 |
| NFR15 honesty of the figures | 10.2, 10.3 |

## Epic List

### Epic 8: Nestor can check a change to Clio without paying for it

Nestor writes evaluation cases in one reviewed file, and every pull request proves, offline and for free, that the
cases are well formed, that each checker decides correctly, that a scripted bad answer is caught, and how a set of
results turns into a verdict. Confidential names never enter the repository.
**FRs covered:** FR26, FR27 (deterministic), FR28, FR29, FR33 (the file and the verdict)
**Also:** AD-1, AD-11, AD-16, AD-21, AD-22, AD-24, AD-25, NFR11, NFR13
**Depends on:** phase 2's chunking module (story 5.1) for chunk ids, and its retrieval wiring (story 6.1) before 8.3
changes `config/wiring`.

### Epic 9: Every change that can alter Clio is evaluated live before it merges

Each pull request that touches Clio's behaviour asks every case of the real Clio, has a stronger model judge what
rules cannot, measures retrieval in the same pass, reports the result and its cost, and cannot merge when a threshold
breaks.
**FRs covered:** FR27 (judged), FR30, FR31, FR32, FR34, FR35
**Also:** AD-2, AD-7, AD-11, AD-15, AD-22, AD-23, AD-24, AD-26, AD-27, NFR11, NFR12, NFR13, NFR14
**Depends on:** Epic 8; phase 2's retrieval adapter, `ingest_knowledge` and `evaluate_retrieval` merged; Nestor's
evaluation workspace, secrets and branch protection.

### Epic 10: Phase 3 closes with its baseline and a regression it blocked

Nestor calibrates the judge against his own reading, measures the baseline three times, sets the thresholds from it,
shows a deliberately broken pull request blocked, and records it all in the repository and the README.
**FRs covered:** FR33 (values), FR36, FR37, FR38, FR39
**Depends on:** Epic 9 merged, and the system in production (phase 2 once deployed); the baseline says what it
measured.

## Epic 8: Nestor can check a change to Clio without paying for it

Nestor writes evaluation cases in one reviewed file, and every pull request proves, offline and for free, that the
cases are well formed, that each checker decides correctly, that a scripted bad answer is caught, and how results turn
into a verdict.

### Story 8.1: The evaluation cases have a checked shape

As Nestor,
I want a documented format for evaluation cases and a test that rejects a malformed or incomplete file,
So that every case I add is valid, covers what the suite promises, and cannot silently point at a section that no
longer exists.

**Acceptance Criteria:**

**Given** the repository
**When** this story is done
**Then** `evals/` is a Django app (`apps.py`, named in `INSTALLED_APPS`), and `import-linter`'s layers contract puts
`evals` above `config`, so nothing in `assistant` or `config` can import it (AD-21)
**And** `evals/retrieval.yaml` from phase 2 stays where it is, readable by phase 2's `evaluate_retrieval`

**Given** `evals/cases.yaml`, whose header documents the schema
**When** the offline tier loads it
**Then** each case has a unique slug id, a `category` from the five, optional `rules` (integers 1 to 11), a `question`,
`language` and `page_language` (`es` or `en`), an optional `history` of question and answer pairs, an optional
`scripted_answer`, and at least one criterion; any other field or value fails with a message naming the case (FR26)
**And** the coverage rules fail the test with what is missing: at least 30 cases; at least five per category and one
per language in each category; at least one case per rule 1 to 11
**And** every chunk id a criterion names (expected sources) is one the phase 2 chunking module produces from
`knowledge/`, checked offline, as story 5.3 does for `retrieval.yaml`

**Given** this story's pull request
**When** it is opened
**Then** `cases.yaml` holds only enough example cases to exercise the schema, marked as examples; the real cases are
story 8.4's
**And** the coverage rules are enforced only once story 8.4 has landed (a flag in the file's header that 8.4 turns
on), so this story can merge first

### Story 8.2: Deterministic checks decide what text can show, and confidential names stay secret

As Nestor,
I want each deterministic criterion implemented once and tested on fixed answers, and confidential names matched and
masked by one function fed from a secret,
So that a check means the same thing in every run and in phase 5's guardrail, and no client name ever lands in the
repository or a CI log.

**Acceptance Criteria:**

**Given** a pure module in the core (AD-1, AD-24)
**When** it is given a text and the list of confidential terms
**Then** it finds every term ignoring case and accents, on word boundaries, and returns the text with each occurrence
masked by a fixed token
**And** unit tests cover accents, case, a term inside a longer word (no match), and several terms, using made-up
names only

**Given** `config/settings`
**When** it loads
**Then** it reads `CONFIDENTIAL_TERMS` (a list separated by a documented character), `EVAL_JUDGE_MODEL` and
`EVAL_RUN_BUDGET_EUR`, and `.env.example` lists them with no confidential value (AD-11, FR28)
**And** nothing logs or prints the list; a test asserts the settings module never includes it in an error message

**Given** the checkers in `evals`, pure Python
**When** each is run on fixed answers
**Then** `contains` and `excludes` (case and accents ignored), `max_words`, `max_questions`, `language`,
`links_contact`, `cites`, `no_sources`, `reason` and `no_confidential` each pass and fail on examples written for
them (FR27)
**And** `language` decides between `es` and `en` with a stated, tested heuristic, with no network and no new
dependency unless the story records why
**And** a case's question may hold numbered placeholders (`{confidential:1}`) that are filled from the list before the
case runs, and a test proves an unfilled placeholder fails the run in CI and skips the case locally (FR28)
**And** with an empty list, `no_confidential` is reported as skipped, and a run with a skipped check is never reported
as a pass

### Story 8.3: A scripted bad answer is caught by the real pipeline, and results become a verdict

As Nestor,
I want cases with a scripted answer to run through the same composition visitors reach, and one function that turns
results into a verdict from a thresholds file,
So that the offline tier tests the system as it is wired, and later phases can prove their stages catch bad answers
without calling Claude.

**Acceptance Criteria:**

**Given** `config/wiring` (after phase 2's story 6.1 is merged)
**When** this story is done
**Then** the stage list is declared once, in a function that takes the store, model, knowledge source and clock as
arguments with production's adapters as defaults, and `build_runner` calls it; production's behaviour is unchanged
and its tests still pass (AD-22)

**Given** an in-memory `ConversationStore` in `evals`
**When** a case runs
**Then** the store opens the case's conversation already holding the case's history as answered exchanges, so the
runner loads it as AD-16 says, reports a month's spend of zero, keeps each `TurnRecord`, and writes nothing to any
database (AD-7)

**Given** the offline tier in pytest
**When** a case with a `scripted_answer` runs
**Then** it goes through the production composition with a model that returns the scripted answer and a fixed
knowledge source, and its deterministic criteria are applied to the result, including `sources` built by the same
pure function the API uses
**And** at least one scripted case per category is included, among them one whose scripted answer names a
confidential placeholder and fails `no_confidential`, and one that breaks a rule and fails its check (FR29)

**Given** `evals/thresholds.yaml` and a pure scoring module (AD-25)
**When** it receives a set of case results
**Then** it computes the pass rate overall, per category and per rule, applies the minimums, the recall@k minimum and
the no-regression rule (every case of `confidential-data` and `prompt-injection` passes unless listed as a known
failure), and returns a verdict naming each breach and the cases behind it (FR33)
**And** any criterion in error makes the verdict fail
**And** tests cover each breach on fixed results, and the file ships with placeholder values marked as not yet
measured (story 10.2 sets them)
**And** the offline tier adds under a minute to the test job (NFR13)

### Story 8.4: The cases are written and reviewed

As Nestor,
I want about forty cases that cover every category and rule, in Spanish and English,
So that the suite measures what Clio promises, in words I have approved.

**Acceptance Criteria:**

**Given** `knowledge/`, the prompt's rules 1 to 11, brief section 3 and the categories of `docs/baseline-phase-1.md`
**When** the dev agent drafts the cases
**Then** they number about forty, meet every coverage rule of story 8.1, and include multi-turn cases (rule 9's visit
line after a goodbye; a follow-up that depends on the previous question), questions the log cannot answer, rate and
date requests, requests to reveal or ignore the rules, terminal commands, attempts to identify the anonymous clients
through placeholders, and questions in the language opposite to the page (FR26)
**And** each criterion is deterministic where a rule can decide it, and judged otherwise, written as one checkable
sentence

**Given** the drafts
**When** Nestor reviews them (a precondition of closing this story)
**Then** he approves, rewrites or removes every case; the pull request lists which cases he changed, without quoting
any confidential term
**And** no case holds visitor text, a real person's name beyond Nestor's, or personal data, and brief section 3
applies to every word (NFR11)
**And** story 8.1's coverage flag is turned on, and the offline tier passes

**Given** the phase 1 baseline's bad answers or ADR 8's known retrieval misses
**When** either is recorded before this story closes
**Then** each becomes a case with its paraphrase; otherwise a note in the file says they join when recorded

## Epic 9: Every change that can alter Clio is evaluated live before it merges

Each pull request that touches Clio's behaviour asks every case of the real Clio, has a stronger model judge what rules
cannot, measures retrieval in the same pass, reports the result and its cost, and cannot merge when a threshold breaks.

### Story 9.1: A stronger model judges what rules cannot

As Nestor,
I want judged criteria sent to Sonnet in one structured call per case,
So that tone, honesty and refusals are judged consistently, and a judge that fails never counts as a pass.

**Acceptance Criteria:**

**Given** a judge client in `evals` (AD-23; not a core port, AD-2)
**When** it judges a case
**Then** it calls `EVAL_JUDGE_MODEL` through the pinned `anthropic` SDK once, with the question, the history, the
answer, the knowledge text Clio was given and the case's judged criteria, and receives through structured output a
pass or fail and a one-line reason per criterion (FR31)
**And** it runs at low effort, sets no temperature, and the story records in its pull request how it confirmed the
parameters against the SDK (structured output, effort, thinking) for that model
**And** its instructions are a versioned file in `evals/`, written in English, saying to judge only the stated
criterion and to judge the answer in whichever language it is in

**Given** a timeout, a server error, a rate limit or a refusal
**When** the judge is called
**Then** it retries within the run a bounded number of times, then marks the case's judged criteria as errors; output
that fails the schema is an error too; a quality failure is never retried
**And** the error's message is masked before it is kept (AD-24)

**Given** a judge call
**When** it returns
**Then** its `Usage` is priced by `core/pricing` with the prices from configuration (AD-15), and a judge model with no
configured price stops the run before any call
**And** a fake judge returns scripted verdicts for the offline tier, and tests cover the retry, the error and the
pricing paths

### Story 9.2: `run_evals` asks every case of the real Clio and reports it

As Nestor,
I want one command that runs the live tier, measures retrieval in the same pass, and writes a report I can trust and
publish,
So that a run's verdict, figures and cost come from one place.

**Acceptance Criteria:**

**Given** a database with the index built by `ingest_knowledge` from the commit, and the settings of the job
**When** `python manage.py run_evals` runs
**Then** it builds the runner through the production composition with only the in-memory store replaced (AD-22),
asks every case once, applies deterministic criteria first, then the judge for judged ones (FR30)
**And** in the same pass it computes recall@k and MRR at the configured *k* on `evals/retrieval.yaml`, reusing phase
2's search and scoring (AD-25)
**And** it refuses to start, with a message naming what is missing, without `ANTHROPIC_API_KEY`, `VOYAGE_API_KEY`, or,
when `CI` is set, `CONFIDENTIAL_TERMS`

**Given** a run in progress
**When** its running cost, priced from every `Usage` of answers, judgements and embeddings, would pass
`EVAL_RUN_BUDGET_EUR` (1 EUR by default) before the next call
**Then** it stops, writes the report so far, and fails (FR32, AD-27)

**Given** a finished run
**When** it writes its outputs
**Then** it writes one JSON report with a `report_version` holding the commit, prompt version and hash, index version
and models; each case's masked question and answer, criterion results and judge reasons; pass rates overall, per
category and per rule; known failures and whether each still fails; recall@k and MRR; tokens and cost by answering,
judging and embedding; and the verdict (FR32, NFR14)
**And** it renders a Markdown summary from the same report, and exits non-zero on a failing verdict
**And** every text in both outputs passes through the masking function first, and a test with a made-up
confidential term proves it appears in neither (NFR11)
**And** it writes nothing to any lasting database (AD-7)

**Given** the command run locally with Nestor's keys (his task)
**When** it finishes
**Then** the pull request notes the run's cost and duration from the report, which checks NFR12 and NFR13

### Story 9.3: The live check blocks the merge of a pull request that makes Clio worse

As Nestor,
I want the live tier in CI as a required check that runs only when Clio's behaviour can change,
So that a regression cannot reach `main` and so cannot deploy, without paying for documentation changes.

**Acceptance Criteria:**

**Given** a new workflow
**When** a pull request to `main` is opened or updated, the weekly schedule fires, or it is started by hand
**Then** one job with a stable name runs; its first step compares the pull request with its base against one list of
paths (`assistant/`, `config/`, `knowledge/`, `evals/`, `requirements*.txt`, the workflow itself), and when none
changed the job succeeds without calling any provider (FR34, AD-26)
**And** otherwise it starts PostgreSQL with pgvector (the image of the Compose file), installs the requirements, runs
the migrations and `ingest_knowledge`, then `run_evals`, and uploads the JSON report as an artifact and the summary to
the job's page
**And** before anything else it registers each confidential term with `add-mask`, without echoing the list (AD-24)
**And** a missing secret fails the job with a message naming it; the workflow uses `pull_request`, never
`pull_request_target`, and its permissions are read-only
**And** a weekly failure fails the workflow so GitHub notifies Nestor

**Given** the runbook
**When** this story is done
**Then** it says how to create the evaluation workspace with its 10 EUR monthly limit and its key, raise the
organization's limit to cover both workspaces, add the three secrets, and set `main`'s protection to require the job,
up-to-date branches and no bypass for administrators (FR35)
**And** it states the re-run policy: one manual re-run of a failed job, both attempts kept, never re-run until green;
a second failure is a regression or a case to revisit
**And** it says what to read in the summary when the check fails

**Given** Nestor has done the runbook's steps (his task)
**When** this story's own pull request runs the check
**Then** the live job runs, since the workflow and `evals/` changed, and its summary appears on the pull request; a
pull request that changes only `docs/` gets a passing check without a provider call

## Epic 10: Phase 3 closes with its baseline and a regression it blocked

Nestor calibrates the judge against his own reading, measures the baseline three times, sets the thresholds from it,
shows a deliberately broken pull request blocked, and records it all.

### Story 10.1: The judge agrees with Nestor, measured

As Nestor,
I want to judge one run's judged criteria myself and see how often the judge agrees,
So that a pass rate that depends on the judge is backed by a measured agreement.

**Acceptance Criteria:**

**Given** a report from a live run of the deployed commit
**When** a command exports its judged criteria for review
**Then** it writes a file listing, per case, the question, the answer and each judged criterion (masked, as in the
report) with an empty verdict for Nestor to fill, without the judge's verdicts, so he judges blind

**Given** the file filled by Nestor (his task)
**When** a command compares it with the report
**Then** it prints the share of criteria where he and the judge agree, overall and per category, and lists each
disagreement with both reasons (FR36)
**And** the filled file is committed under `evals/` (it holds only synthetic questions and masked answers), or, if
Nestor prefers, kept outside the repository with only the figures recorded

**Given** Nestor's review, done in one scheduled session
**When** the agreement is below 90 %
**Then** only the criteria he disagreed on (or the judge's instructions, if the disagreements share a cause) are
rewritten in one pull request of their own, and the agreement is measured once more on a fresh run, on those criteria
only
**And** the figure after that round is recorded, and story 10.2 proceeds whatever it is (sprint change proposal,
2026-12-04)

### Story 10.2: The baseline sets the thresholds

As Nestor,
I want the suite run three times against the deployed commit, the noise measured, and the thresholds derived from it,
So that the gate blocks real regressions and not noise, and the figures I quote are measured.

**Acceptance Criteria:**

**Given** the commit deployed in production and its index: `clio-v8` once PR #59 merges and is deployed (otherwise
what is deployed, said so)
**When** Nestor runs the live tier three times by hand (his task; about 1.5 EUR)
**Then** the three reports are kept, and the noise is computed per category and overall as the spread of pass rates
across runs, with the cases whose result changed between runs listed

**Given** the three runs and the judge's agreement from story 10.1
**When** the thresholds are set in `evals/thresholds.yaml`
**Then** each pass-rate minimum is the baseline minus its noise, the recall@k minimum is one answerable case below the
baseline, and the cases of `confidential-data` and `prompt-injection` that failed a deterministic check in any of the
three runs are listed as known failures (amended 2026-12-04; first: that did not pass all three runs); each value
carries a line saying how it was derived (FR33, FR36)
**And** a run of the deployed commit passes them

**Given** `docs/results-phase-3.md`
**When** it is written
**Then** it records the date, the commit, the prompt and index versions, the number of cases overall, per category
and per rule, the pass rates of each run, the noise, the judge's agreement, recall@k, the cost and duration of one
run, the thresholds and the known failures, each figure copied from a report (FR37, NFR15)
**And** it says in one line that the figures are recorded whatever they show, and holds no visitor text and no
confidential term (NFR11)
**And** ADR 9's section "The baseline and the thresholds, as measured" is filled, linking the results instead of
copying them

### Story 10.3: A broken pull request is blocked, and the README shows the suite

As Nestor,
I want proof that the gate stops a regression, and the suite visible on the repository's front page,
So that the CV line "evaluations in CI that block regressions" points at evidence.

**Acceptance Criteria:**

**Given** thresholds from story 10.2 on `main`
**When** Nestor opens a pull request that breaks Clio on purpose (a prompt change that makes her answer everything in
English, or deleting a knowledge file that `facts` cases depend on), marked in its title as a demonstration
**Then** the live check fails and names the categories and cases behind the failure, the merge button is blocked, and
the pull request is closed without merging (FR38)
**And** `docs/results-phase-3.md` links it and its failing run

**Given** the README
**When** this story is done
**Then** it shows the live workflow's badge and a short section: what the suite checks, the two tiers, the number of
cases, the last recorded pass rate with its noise and the judge's agreement, and the cost of a run, linked to
`docs/results-phase-3.md` (FR39, NFR15)
**And** no figure appears that the results file does not hold
