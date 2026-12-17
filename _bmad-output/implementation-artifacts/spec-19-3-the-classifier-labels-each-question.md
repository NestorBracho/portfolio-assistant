---
title: 'Story 19.3: The classifier labels each question simple or complex'
type: 'feature'
created: '2026-12-16'
status: 'done'
route: 'dispatch'
baseline_commit: '8ed43dfc84676cc9976d38169c7254f2d8208cc0'
review_loop_iteration: 0
context:
  - '{project-root}/docs/epics-phase-6.md'
  - '{project-root}/docs/architecture-spine.md'
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** A later router (epic 21) needs to know whether a question is simple or complex, at no extra call, and the label must be gated before anything depends on it (FR124, FR132 step 2).

**Approach:** The input classifier's structured output gains `complexity` (`simple` or `complex`), defined in `prompts/guardrail.md` under `guard-v7`. `input_guardrail` writes `guard_complexity`, the message stores it and the stage's log line carries it. Twelve complex cases join the suite as pending, and the report records each case's label.

Approval: the brief from the session that started this one (story 19.3 scope, on Nestor's behalf) is the approved intent. It corrects the version: 19.1 already used `guard-v6`.

## Boundaries & Constraints

**Always:** one call, as today; the label never changes a verdict; nothing that varies per turn enters the classifier's prompt; a bad `complexity` fails the schema and falls open; the migration only adds a nullable column; the question is never logged.

**Never:** the router, or anything that reads the label to choose a model; how the prompts are sent (19.2); a live evaluation; a threshold change.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Label | a question that passes | `guard_complexity` is `simple` or `complex`, compared case-insensitively | N/A |
| Bad label | `complexity` missing, unknown or not a string | turn passes, label null | `schema`, fell open |
| Failure | timeout, error, `max_tokens`, raise | turn passes, label null | fell open |
| Pattern hit | attack matched by a pattern | no call, label null | N/A |
| Trigger turn | page title only | label null even when the output has one | N/A |
| Blocked | `injection`, `off_topic` or a refusal | label null: only a question that passes is labelled | N/A |

</frozen-after-approval>

## Code Map

- `assistant/adapters/anthropic_classifier.py` -- `SCHEMA`, `parse`, `MAX_TOKENS`. Do not touch the request's `system` (19.2).
- `assistant/core/turn.py`, `assistant/core/ports.py` (`Classification`), `assistant/core/stages/input_guardrail.py` -- the field, the port, the only writer.
- `assistant/adapters/django_store.py`, `assistant/persistence/models.py`, migration `0016`; the admin lists every field read-only by itself.
- `assistant/prompts/guardrail.md`, `versions.py`, `versions.json` -- `guard-v7`.
- `evals/cases.py` (loader), `cases.yaml`, `scripted.py`, `results.py`, `report.py`, `management/commands/run_evals.py`.

## Tasks & Acceptance

**Execution:**
- [x] core, adapter, prompt and version -- the label and its definition
- [x] model, migration 0016, store -- `Message.guard_complexity`
- [x] evals -- optional case key `complexity` (the label expected, scripted offline); per case `complexity` and `expected_complexity`, and a `complexity` block that gates nothing; report format 12 (10 and 11 went to PR 128 and story 19.2)
- [x] `evals/cases.yaml` -- twelve complex cases, six per language, pending
- [x] tests for every matrix row; epics, sprint status, journal

**Acceptance Criteria:**
- Given the offline tier, when tests run, then each matrix row is proven and no case's verdict changes.
- Given a pending run, when it ends, then its report says how many cases expected complex were labelled complex.

## Implementation Notes

- A question the classifier blocks carries no label: FR124 labels "a question that passes". The spine and the epic say so now.
- `MAX_TOKENS` goes from 100 to 150: the longest answer, every page field dropped, no longer fits 100 characters. It is a cap, not a spend.
- `complexity` is last in the schema, so the verdict is never conditioned on it.
- Twelve gating cases expect `simple`, so a gating run measures that side at no extra cost; a miss fails nothing.
- Implemented in the session itself, not by a subagent; reviewed by three.
- Open: the gating run under `guard-v7` (thresholds, false positives, p95 against `guard-v6`'s) and a pending run (how many of the twelve are labelled complex; fewer than ten is a finding for the prompt).

## Spec Change Log

## Review Triage Log

| # | Layer | Finding | Verdict | Evidence | Route |
|---|-------|---------|---------|----------|-------|
| 1 | blind | `evals/scripted.py` line over 120 | low | ruff E501 | patch |
| 2 | blind, edge | A bad label discards a valid block or a drop | low | real, and the story asks for it: a bad value "fails the schema and falls open as today"; the API enforces the schema | reject (told to Nestor) |
| 3 | blind | Only the complex side is measured | medium | no case expected `simple` | patch |
| 4 | blind | A prompt example repeats `en-explain-every-phase` | medium | near-identical wording | patch |
| 5 | blind | The anti-copy test is weak | low | whitespace split, complex cases only | patch |
| 6 | blind | `simple` and `complex` overlap on hiring | medium | `en-my-case-hiring-backend-lead` matched both | patch |
| 7 | blind | "Cannot sway the verdict" overstated | low | the instructions share the prompt | patch |
| 8 | blind, edge | `none` mixes causes of a missing label | low | the missed list prints `none` apart from `simple`; failures and reasons are in their own blocks | reject |
| 9 | blind | p95 not listed as open | low | sprint note, PR | patch |
| 10 | blind | The target of ten is not in the report | low | the epic and the PR state it; the report shows the share | reject |
| 11 | blind | Null on a block missing from AD-45 and the epic | medium | epic 21 builds on it | patch |
| 12 | blind | The adapter's schema is outside `guard_hash` | medium | `guardrail_modules` covers the core only; older than this story | defer |
| 13 | blind | No admin filter by label | low | FR134 asks for cache outcome and model filters only | reject |
| 14 | blind | Spec bookkeeping | low | tasks unticked | reject (spec) |
| 15 | edge | A repeated name in `drop` could pass the cap | low | older than this story; the cap grew | reject |
| 16 | edge | The offline result drops the label when the turn raises | low | such a case is already in error and nothing reads the label | reject |
| 17 | gap | The label of a turn that raised is never asserted | medium | filed evidence | patch |
| 18 | gap | The `turn_not_saved` line omits the label | low | every other guard field is there | patch |

## Verification

**Commands** (with the repository's venv; DB tests run only in CI):
- `pytest -m "not django_db"` -- expected: green
- `ruff check . && ruff format --check .` -- expected: clean
- `python manage.py makemigrations --check --dry-run` -- expected: no changes
