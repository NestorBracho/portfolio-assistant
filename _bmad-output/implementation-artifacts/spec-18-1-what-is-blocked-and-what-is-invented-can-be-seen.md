---
title: 'Story 18.1: What is blocked, and what is invented, can be seen'
type: 'feature'
created: '2026-12-12'
status: 'done'
route: 'dispatch'
baseline_commit: 'b3c79c1'
review_loop_iteration: 0
context:
  - '{project-root}/docs/epics-phase-5.md'
  - '{project-root}/docs/architecture-spine.md'
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** Phase 5 cannot yet say how much Clio invents, how often each guardrail fires in real traffic, or what the guardrails cost in latency (FR105, FR109, FR110, NFR30, NFR33).

**Approach:** A judged criterion `grounded`, asked on the first attempt of `facts`, `tools` and `contact` cases with the text of the sections the turn retrieved and its tools returned (a recording `KnowledgeLookup` in `evals`), reported apart; a management command `evals guard_report` that reruns the input stage over stored questions and prints counts only; and a guardrail section in `baseline_report`.

Approval: the brief from the session that started this one (story 18.1 scope, on Nestor's behalf) is the approved intent.

## Boundaries & Constraints

**Always:** `grounded` never enters `CaseRun.judged`, `Result`, the retry rule or any threshold; it rides on the case's existing judge call (one extra call only for a case without judged criteria); the run stays within `EVAL_RUN_BUDGET_EUR`. `guard_report` prints counts, check names, the guard version and its cost; it refuses to start when it would call the classifier and the month's spend is at the cap; its spend is not a message. Layers: `evals` may import `config`; `persistence` imports neither adapters nor config.

**Never:** a visitor's question, a page title or a section's text in stdout, a log or the report beyond what the report already holds; a stored row changed by `guard_report`; a minimum for `grounded`; a change to `judge-instructions.md` (its hash names the judge).

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Grounded on a judged facts case | first attempt | criteria `(*own, GROUNDED, PERSONALITY)`; `grounded` verdict on the case, not in `judged` | judge error → `grounded` error, case unaffected |
| Tools case without judged criteria | first attempt | one call with `(GROUNDED,)`; no personality | budget refuses → `grounded` error, run stops as today |
| Retry | rule wants it | criteria `(*own, PERSONALITY)`, no `grounded` | as today |
| Off-topic/injection/confidential case | any | no `grounded` | — |
| `guard_report` | 3 stored questions, 1 trigger, 1 purged, 1 older than 90 days | 3 judged; counts per outcome, per check, fell-open, outcome per stored reason; cost | at cap (classifier mode) → CommandError before any call |
| `guard_report --patterns-only` | any | no classifier built, no cost, no cap check | — |
| `baseline_report` | blocked and answered messages | Guardrails section: blocks per reason and per check with share of messages, dropped fields, fell-open, p95 blocked vs answered | no blocked turns → `n/a` |

</frozen-after-approval>

## Code Map

- `evals/judge.py` -- add `GROUNDED` sentence and `GROUNDED_CATEGORIES = ('facts', 'tools', 'contact')`.
- `evals/lookup.py` (new, live path) -- `RecordingLookup(inner)`: delegates `case_study`, `stack`, `page_urls`; records each returned `LookedUpSection` (deduped by id, first seen).
- `evals/management/commands/run_evals.py` -- compose with `lookup=RecordingLookup(PgvectorLookup())` per attempt; `_judged_knowledge(knowledge, recorded)` renders recorded tool sections with `render` (no index re-read); `_run_case` builds first-attempt criteria with `GROUNDED`, retries without it; `_split` peels `PERSONALITY` and `GROUNDED` by identity; `CaseRun.grounded`.
- `evals/results.py` -- `CaseRun.grounded: CheckResult | None` (not in `result()`).
- `evals/report.py` -- FORMAT 8; per case `grounded`; block `grounded` {overall, categories} via a shared rates helper; summary section `## Grounded`.
- `evals/ci.py` -- `evals/lookup.py` live; `guard_report.py` not live (and listed in `tests/test_ci_gate.py`).
- `evals/management/commands/guard_report.py` (new) -- `InputGuardrail(markup_tags(current_prompt().template), classifier)` without cap; `Turn` per stored message (id, conversation, created_at, question, page_language, history `()`); input_guardrail logger silenced during the run (its lines would read as real turns); warm-up call counted in cost; cost priced with `MODEL_PRICES`.
- `assistant/persistence/baseline.py` -- `METRIC_FIELDS` += `guard_check`, `dropped_fields`, `guard_fell_open`; section `guardrails` in `SECTIONS`.
- `assistant/persistence/management/commands/baseline_report.py` -- docstring/help only.

## Tasks & Acceptance

**Execution:**
- [x] `evals/judge.py`, `evals/lookup.py`, `evals/results.py`, `evals/management/commands/run_evals.py` -- grounded criterion with recorded sections -- FR105, AD-47
- [x] `evals/report.py` -- report and summary -- reported apart
- [x] `evals/management/commands/guard_report.py`, `evals/ci.py` -- FR110
- [x] `assistant/persistence/baseline.py` + command doc -- FR109, NFR30
- [x] `tests/test_run_evals.py`, `tests/test_guard_report.py`, `tests/test_baseline_report.py`, `tests/test_ci_gate.py` -- matrix rows
- [x] `docs/journal.md`, sprint-status -- lessons; 18-1 review, epic-18 in-progress

**Acceptance Criteria:**
- Given a live run, when it ends, then the report and summary show `grounded` per case and per run and the verdict is unchanged by it.
- Given `guard_report` output, when inspected, then it contains no stored question text.

## Implementation Notes

## Verification

The worktree has no venv: put `C:/Users/nesto/Documents/Personal/portfolio-assistant/venv/Scripts` first on `PATH` (Bash: `export PATH="/c/Users/nesto/Documents/Personal/portfolio-assistant/venv/Scripts:$PATH"`); the worktree's `.env` points at the local Postgres. Do not commit; do not touch `uv.lock`.

**Commands:**
- `pytest -q` -- all pass (except the known local `test_no_fixture_creates_a_user`)
- `lint-imports` -- contracts kept
- `ruff check . && ruff format --check .` -- clean

## Review Triage Log

| Finding | Verdict | Evidence / action |
|---------|---------|-------------------|
| `baseline_report` counted `guard_check` over every message, so a page-title drop on an answered turn read as a block | medium | Fixed: checks counted over blocked turns (`blocked by <check>`); drops have their own lines |
