---
title: "Story 22.1: Sonnet's answers are judged by a model that did not write them"
type: 'feature'
created: '2026-12-17'
status: 'done'
route: 'dispatch'
baseline_commit: '7538938556aa409e0b2388c5efdf9b6e237002e0'
review_loop_iteration: 0
context:
  - '{project-root}/docs/epics-phase-6.md'
  - '{project-root}/docs/architecture-spine.md'
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** With the router on, Sonnet answers the complex cases and Sonnet (`EVAL_JUDGE_MODEL`) would grade them: a model grading itself. And no judge's agreement with Nestor on the personality criterion, nor Opus's on anything, has ever been measured (FR128, AD-23, AD-27, ADR 9, NFR39).

**Approach:** `EVAL_JUDGE_MODEL_STRONG` (default `claude-opus-5-5`) judges every attempt the router sent to the strong model (route `complex` with a model call), chosen from the route; the report (format 15) names each attempt's judge and splits judging spend by judge; the estimates price a router-on run at the strong judge. A new `--cases sample` run asks the cases of `evals/agreement-sample.yaml` (every complex case plus a few per category) once, no retries, and judges each answer with both judges, so Nestor labels one report blind (`export_judge_review --all-criteria`, personality and grounded included) and `compare_judge_review` reports each judge's agreement per criterion kind and per category.

Approval: the brief from the session that started this one (story 22.1 scope, on Nestor's behalf) is the approved intent. No paid call is made here: the sample run is Nestor's, by hand.

## Boundaries & Constraints

**Always:** settings refuse a strong judge equal to `ANTHROPIC_MODEL_STRONG` or without a price; with the router off (production, CI) every case is judged by `EVAL_JUDGE_MODEL` exactly as today; the judge is picked from `route`, never from `Usage.model_id`; a sample run gates nothing but what fails any run; old reports and filled review files still read and compare as before.

**Never:** a paid call; marking the PR ready; merging or deploying; changing the judge's instructions or any criterion; a confidential term in any file.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Router off | route `router_off` | `EVAL_JUDGE_MODEL` judges; report `judge` names it | N/A |
| Strong answered | route `complex`, model called | `EVAL_JUDGE_MODEL_STRONG` judges | N/A |
| Complex, no call | route `complex`, no usage | `EVAL_JUDGE_MODEL` | N/A |
| capped / strong_limit / simple | cheap model | `EVAL_JUDGE_MODEL` | N/A |
| Same model | `EVAL_JUDGE_MODEL_STRONG == ANTHROPIC_MODEL_STRONG` | startup refused | ImproperlyConfigured |
| Sample | `--cases sample` | both judges per answer, `second_judge` in the report, no retries | unknown id, missing complex case, case without judged criteria: refused before any call |

</frozen-after-approval>

## Code Map

- `config/settings.py` -- `EVAL_JUDGE_MODEL_STRONG`, `_judge_price` per prefix, `EVAL_PRICES` with both judges.
- `.env.example` -- the new setting and its optional prices.
- `evals/judge.py` -- `judge_model_for(route, answered)`, `build_judge(model=)`, `require_price` naming the right variables.
- `evals/budget.py` -- `RunBudget.add(..., judge=)` and `by_judge`.
- `evals/results.py` -- `Attempt.judge`, `CaseRun.judge`, `CaseRun.second` (`SecondJudgement`).
- `evals/report.py` -- FORMAT 15: `report_version.strong_judge_model`, per case/retry `judge`, `second_judge`, `criterion` in personality/grounded entries, `spend.judging_by_judge`, the `judges` counts; summary lines.
- `evals/scoring.py` -- `SAMPLE` verdict like `pending`.
- `evals/management/commands/run_evals.py` -- judges by route, estimates, `--cases sample`, printed ceiling.
- `evals/agreement.py`, `export_judge_review.py`, `compare_judge_review.py` -- kinds, both judges, sample loader.
- `evals/agreement-sample.yaml` -- the sample.
- `.github/workflows/evals.yml` -- `sample` option, router on for it.
- `docs/runbook.md`, `docs/journal.md` -- the procedure and learnings.

## Tasks & Acceptance

**Execution:**
- [x] settings, `.env.example` -- the strong judge and its refusals.
- [x] `evals/judge.py`, `budget.py`, `results.py`, `report.py`, `scoring.py` -- choice by route, split, format 15.
- [x] `run_evals.py` -- per-attempt judge, estimates, sample mode.
- [x] `agreement.py` and both commands, `agreement-sample.yaml` -- the agreement tooling.
- [x] workflow, runbook, journal, tests (pure ones prove the choice and the split; `django_db` ones run in CI).

**Acceptance Criteria:**
- Given a scripted run with the router on, when a complex case and a simple one run, then the complex one's `judge` is the strong judge and `spend.judging_by_judge` holds both.
- Given a filled review of a sample report, when compared, then each judge's agreement is printed per kind (judged, grounded, personality) and per category, with a warning under 90 %.

## Implementation Notes

Implemented directly in this session (the planning context was larger than the spec could carry). A throwaway local
pgvector container ran the `django_db` tests: 3835 passed; the one failure, `test_lead_admin::test_no_fixture_creates_a_user`,
is the worktree's own `.claude/skills` fixture, unrelated. Report format 15. The sample has 24 cases, at most 84
criteria to label.

## Review Triage Log

| Finding | Verdict | Evidence / route |
|---|---|---|
| Settings refusal can stop production if Opus becomes the strong model | low | Real, but the AC asks settings to refuse it; patched: `.env.example` warns. |
| Exact string comparison of model ids | false | Settings name models by alias; dated ids never reach settings. |
| Sample run with the router off measures the wrong answers | medium | patch: preflight refuses `sample` without `ROUTER_ENABLED`; test added. |
| Sample with one judge | medium | patch: preflight refuses; test added. |
| Strong judge when any model answered | false | `found['model']` is `routed_model`, the strong model for route `complex`. |
| Criterion texts come from today's code, not the run | maybe-false | defer: a sentence change between run and export would go unnoticed. |
| Own judge's error hides the second judge's verdict | low | defer: rare; counted nowhere. |
| compare drops a judge with nothing compared | medium | patch: named and warned. |
| A kind no verdict measured passes silently | medium | patch: warned as `not measured`. |
| Opus not split by route; complex cases not checked to route complex | maybe-false | defer: the per-category/kind figures read it; worth a per-route line. |
| Cross-references (runbook title, story in warning) | low | patch. |
| Runbook cost breakdown and partial run | low | patch. |
| Ceiling counts skipped cases | low | patch. |
| Router-on gating budget growth not followed through | maybe-false | defer to 23.x: router stays off. |
| read_sample does not enforce two per category | low | reject: the test pins the sample's makeup. |
| Retry `judge` not asserted | gap | patch: assertion added. |
| Preflight for an unpriced strong judge untested | gap | patch: parametrized row added. |
| Sample ceiling figures untested | gap | defer. |
| Format-15 case with judge null falls back to default judge | low | reject: only error verdicts of unjudged cases, counted as errors either way. |

## Verification

**Commands:**
- `ruff check . && ruff format --check .` -- clean
- `pytest -m "not django_db"` -- passes (DB tests run in CI)
