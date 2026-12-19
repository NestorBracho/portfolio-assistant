---
title: 'Story 22.4: The two models are compared on the complex cases'
type: 'feature'
created: '2026-12-19'
status: 'done'
baseline_commit: '87fe485af385bd658f599cd40ced761cd9435dd6'
route: 'dispatch'
review_loop_iteration: 0
context:
  - '{project-root}/docs/epics-phase-6.md'
  - '{project-root}/docs/prd-phase-6.md'
  - '{project-root}/docs/architecture-spine.md'
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** The router stays off until a paired comparison meets FR127's conditions, and nothing can run that comparison: answer each complex-labelled case with both models, judge both arms with the strong judge, and test the difference pooled over runs (FR127, FR128, AD-27, AD-53, NFR39).

**Approach:** A new, never-gating management command `compare_models` (not a `run_evals --compare-models` flag: `run_evals` is a live path, and a PR touching it costs about 2 EUR of live evals the budget no longer has). Per run it asks every case whose expected complexity is `complex` with the router on (the strong arm); a case paired is one the router sent to the strong model; that case is then asked with the router off (the cheap arm), and both answers are judged by `EVAL_JUDGE_MODEL_STRONG`. It writes one JSON report and a Markdown summary with the arms side by side; `--pool` reads several reports, without any call, and prints FR127 conditions 1 to 4 pooled: a one-sided 90 % two-proportion test on `facts` criteria and on `grounded`, both arms' personality rates, the cases labelled complex per run (ten or more), both arms' cost and p95. The statistics live in a pure `evals/comparison.py`.

Approval: the brief from the session that started this one (story 22.4 scope, on Nestor's behalf) is the approved intent. No paid call is made here: the comparison runs are Nestor's, by hand, in January.

## Boundaries & Constraints

**Always:** reuse the live modules by import, never edit them; every new `evals/` file is named as not live in `tests/test_ci_gate.py`; the ceiling is printed before any call and the run refuses to start when it passes `EVAL_RUN_BUDGET_EUR`; each call is still checked against the budget as `run_evals` does; reports masked with the confidential terms; exit 0 whatever the figures (never a gate), exit 1 only when the run refused or stopped.

**Never:** a change to any path in `LIVE_PATHS` (`git diff --name-only origin/main...HEAD | python -m evals.ci gate` prints `false`); a workflow path for it; a retry or second measurement; a paid call; marking the PR ready, merging or deploying.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Paired | strong arm route `complex`, model called | cheap arm asked (router off), both judged by the strong judge | N/A |
| Not labelled complex | strong arm route `simple` | unpaired, reason `not labelled complex`; no cheap arm, no judgement | N/A |
| Turn raises | either arm | that arm's criteria in error, excluded from rates; counted | N/A |
| Fixed reply | guardrail reply | grounded `not_judged`, excluded | N/A |
| Ceiling over budget | estimate > `EVAL_RUN_BUDGET_EUR` | refused before any call, ceiling printed | CommandError |
| Budget mid-run | next call would pass | partial report, `stopped`, exit 1 | CommandError after writing |
| Pool | `--pool a.json b.json` | pooled figures, no call, no key | unreadable or foreign report: CommandError |
| No data | n = 0 on either arm | test `not measurable`, never a gain | N/A |

</frozen-after-approval>

## Code Map

- `evals/management/commands/run_evals.py` (LIVE, import only) -- subclass `Command` to reuse `_preflight`, `_prepare_estimates`, `_judge_estimate`, `_first_criteria`, `_judge`, `_write`; helpers `_judged_knowledge`, `_split`, `_errors`, `FIXED_REPLIES`, `not_judged_grounded`, `navigable_pages` (unused here), `git_state`.
- `config/wiring.compose(router_enabled=)` (LIVE, import only) -- the arm switch; strong arm `True`, cheap arm `False`.
- `evals/judge.py` -- `build_judge(model=)`, `JudgeRequest`, `GROUNDED`, `PERSONALITY`, `GROUNDED_CATEGORIES`, `price_prefix`, `require_price`.
- `evals/budget.py` -- `RunBudget`, `estimate_eur`, kinds; `add` returns the cost (per-arm cost).
- `evals/guardrail_timing.percentile` -- nearest-rank p95.
- `evals/report.mask_all`, `JUDGE_VERDICTS` -- masking and verdict names.
- `evals/cases.yaml` -- 12 `complexity: complex` cases, all `facts`, all `pending`: the comparison asks them whatever `pending` says.
- `tests/test_ci_gate.py` -- the two not-live lists.

## Tasks & Acceptance

**Execution:**
- [x] `evals/comparison.py` -- pure: arm/pair records, pairing rule, per-run figures, report (de)serialization, pooling, `two_proportion_test`, Markdown rendering.
- [x] `evals/management/commands/compare_models.py` -- run mode (preflight, ceiling, two composes per case, strong judge for both, report and summary) and `--pool` mode.
- [x] `tests/test_comparison.py` -- the test on known figures, scripted pairing, single judge, report and pooling (offline); `tests/test_compare_models.py` -- the command against a fixture index (`django_db`, CI only); `tests/test_ci_gate.py` -- the two new files not live.
- [x] `docs/runbook.md`, `docs/architecture-spine.md` (AD-27, AD-53 name the command), `docs/journal.md`, sprint-status -- how Nestor runs it and what it costs.

**Acceptance Criteria:**
- Given 45/50 against 35/50, when tested, then z = 2.5 and a gain; given 40/50 against 38/50, then no gain.
- Given a scripted comparison of three cases, one labelled simple, when run, then two pairs, one judge model for all four judgements, and a report whose pooled figures equal the scripted verdicts.
- Given the PR's diff, when gated, then `false`.

## Implementation Notes

Implemented directly in this session, as 22.1 was: the investigation of `run_evals` it rests on is larger than the spec
could carry, and a fresh implementer would risk editing a live path. A throwaway local pgvector container ran the
`django_db` tests of the new command. The refusal before any call uses the total with every call made once plus the
largest single step, not the total with every retry: the worst case as a total overstates a run several times over
(the replay's lesson, story 22.2), and the per-step check is what can stop a run. A strong arm whose turn raised is
unpaired (its route is unknown), so it never enters a rate. `docs/epics-phase-6.md` still says `run_evals
--compare-models` (the story's own text); AD-27 and the FR table of the spine now name `compare_models`.

## Review Triage Log

| Finding | Verdict | Evidence / route |
|---|---|---|
| Both arms share one embedding cache (`LocMemCache` keyed by name) | high | Confirmed in Django's `locmem.py` (`_caches.setdefault(name, ...)`). patch: a cache name per arm; test that Voyage embeds the paired question twice. |
| Skipped cases counted in the suite's makeup (`asked=cases`) | medium | patch: `asked=filled`. |
| Strong arm raised after its model answered is paired with all-error verdicts | medium | patch: `unpaired_reason` reads the `run` error first; test. |
| Fixed reply on the strong arm reported as "did not answer" with an unrelated detail | low | patch: reason and route named; test. |
| Cheap arm raised or not answered by its model: asymmetric proportions | medium | patch: `counted_pair` leaves such a pair out of every figure, counted apart; test. |
| `--pool` of the same report twice doubles n | medium | patch: refused by path and by run identity; test. |
| Malformed report raises AttributeError / InvalidOperation | low | patch: mapped to CommandError; pool computed once; test. |
| Paid strong turn lost when the cheap arm or a judgement fails | medium | patch: incomplete pair kept unpaired, then re-raised; test. |
| Ctrl-C leaves no report | low | patch: `KeyboardInterrupt` caught, report written, exit 1. |
| Latency includes composition | low | patch: clock starts at `runner.run`. |
| `--estimate-only` does not print the needed budget | low | patch: printed; test reads it. |
| Refusal formula unpinned (`expected + step` vs ceiling) | gap | patch: test refuses just under, starts at the threshold, and checks it is below the ceiling. |
| `render_run` matches criteria by position | low | patch: matched by criterion; test. |
| Docstring names a `figures` function; `compare`'s keep-what-ran claim | low | patch: docstrings corrected. |
| `paired_per_run` unused | low | patch: printed beside the labelled count. |
| z test treats repeated criteria as independent | medium | patch (docs): FR127 fixes the test; its optimism is stated in the module and the runbook for ADR 12. |
| Pooling runs of different judge instructions | medium | patch: `judge_instructions_sha256` must match. |
| Prompt, index or guard versions may differ between pooled runs | maybe-false | reject: different commits are printed as a note; pooling across commits is Nestor's call (a fix between runs). |
| Agreement precondition (90 %) not checked | false | Procedural, held by story 23.2 and the runbook; no report records it to check. |
| Generic failure stores only the exception type | low | reject: the same rule as `run_evals` (no unmasked message in a report). |
| Budget label "judging an arm" names no case | low | reject: the run's turn labels name the case; cosmetic. |
| Epics still say `run_evals --compare-models` | low | reject: the story's own frozen text; the spine and runbook name the command, and the PR says why. |
| No test for the different-commits note or a partial run pooled through the command | low | reject: pure tests cover partial pooling; the note is a print. |

## Design Notes

The cheap arm runs only on paired cases, so an unpaired case costs one turn and no judgement. Each arm has its own in-memory embedding cache, so neither pays Voyage less for being second. Proportions count pass and fail only; error and not-judged are reported apart. Condition 4 compares point rates (strong ≥ cheap). The ceiling: per case, the strong turn plus the cheap turn plus two strong-judge judgements, at the estimates' bounds.

## Verification

**Commands:**
- `ruff check . && ruff format --check .` -- clean
- `pytest -m "not django_db"` -- passes
- `git diff --name-only origin/main...HEAD | python -m evals.ci gate` -- prints `false`
