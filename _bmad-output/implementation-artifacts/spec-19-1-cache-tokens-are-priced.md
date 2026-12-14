---
title: 'Story 19.1: Cache tokens are priced, and each message says what each part cost'
type: 'feature'
created: '2026-12-14'
status: 'done'
route: 'dispatch'
baseline_commit: 'ac2c7d69b12e480087ebb150d51830af1c6c0118'
review_loop_iteration: 0
context:
  - '{project-root}/docs/epics-phase-6.md'
  - '{project-root}/docs/architecture-spine.md'
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** Once 19.2 marks the prompt for the provider's cache, every call bills cache writes (1.25x input) and reads, but `Usage` carries neither, so the cap, the message's cost and the reports would miss them (FR114, AD-7, AD-15). Messages also cannot say what the answering, the classifier and the embedding each cost, which FR115 needs to judge each cache marker on its own (FR134, AD-8).

**Approach:** `Usage` gains `cache_write_tokens` and `cache_read_tokens` from the provider's usage; `ModelPrice` gains a cache-write and a cache-read rate, configured per model with environment overrides; `core/pricing` prices them, and a missing rate prices the whole call at the ceiling. Messages gain the answering model's cache tokens and a cost per component through an additive migration; `spend_eur` and `baseline_report` price unpriced messages at the ceiling, cache tokens included.

Approval: the brief from the session that started this one (story 19.1 scope, on Nestor's behalf) is the approved intent.

## Boundaries & Constraints

**Always:** `input_tokens` stays the uncached input only. Default rates as checked on 2026-12-14 on platform.claude.com/docs/en/about-claude/pricing (USD/MTok, 5-minute write and read): Haiku 5.5 0.125 / 0.01, Sonnet 5.5 2.50 / 0.10, Opus 5.5 5 / 0.20 (added with its 4 / 20 input and output, for 22.1's judge). A model's cache rates are optional when it has no known defaults; a call with cache tokens and no configured rate for them is priced at the ceiling over the whole `Usage`. The ceiling takes each rate's highest configured value (the highest input rate when no model configures a cache rate). Unpriced messages count at the ceiling (answering tokens, cache tokens included) plus their recorded classifier and embedding cost, in `spend_eur` and `baseline_report`. The migration only adds nullable columns.

**Never:** a prompt, pipeline, tool or request-shape change (no `cache_control` yet: 19.2); the complexity label (19.3); a recomputed past `cost_eur`; visitor text in a report.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Cache tokens priced | Haiku Usage 1M in, 1M out, 1M write, 1M read | (0.10 + 0.50 + 0.125 + 0.01) x rate | N/A |
| Old response | provider usage without cache fields, or None | cache tokens 0 | N/A |
| Missing cache rate | model priced without cache rates, Usage with cache reads | whole Usage at the ceiling | N/A |
| No cache tokens, no cache rate | same model, cache tokens 0 | its own input/output price | N/A |
| Unknown model | answering model unpriced | message `cost_eur` and `cost_answering_eur` null, warning `cost_unknown`; spend counts it at the ceiling | logged |
| Cap crossed by cache tokens | spend just under cap, a call whose only cost is cache tokens | `generate` / `input_guardrail` end the turn `budget_reached` | N/A |

</frozen-after-approval>

## Code Map

- `assistant/core/ports.py:70` -- `Usage`: add the two fields with default 0 (existing constructors keep working).
- `assistant/core/pricing.py` -- `ModelPrice`, `Prices.ceiling`, `cost_eur`, `ceiling_cost_eur(input, output, prices)`: the one cost function. The same try/`UnknownModelError`/ceiling helper is duplicated in `core/stages/generate.py:86`, `core/stages/input_guardrail.py:61`, `evals/budget.py:32`, `evals/judge.py:368`, `evals/management/commands/guard_report.py:54`.
- `assistant/adapters/anthropic_model.py:87`, `assistant/adapters/anthropic_classifier.py:134`, `evals/judge.py:350` -- build `Usage` from `response.usage`.
- `config/settings.py:153-178, 288-297, 349-357, 405-441` -- `_KNOWN_PRICES`, `_model_price`, `MODEL_PRICES`, `_judge_price`, `EVAL_PRICES`.
- `assistant/adapters/django_store.py:88-175` -- `save` (`cost_eur` from answering, knowledge and guard usages), `spend_eur`, `_cost_eur`.
- `assistant/persistence/models.py:47` `Message`; migrations end at `0014_message_reading_context.py`; `assistant/persistence/admin.py` shows cost.
- `assistant/persistence/baseline.py` (`METRIC_FIELDS`, `cost`, `_mean_cost`, `report`) and `management/commands/baseline_report.py`.
- `.env.example` -- price variables.
- Tests: `tests/test_pricing.py`, `test_budget.py` (pins defaults), `test_anthropic_model.py`, `test_anthropic_classifier.py`, `test_judge.py`, `test_tool_loop.py`, `test_input_classifier.py`, `test_baseline.py`, `test_baseline_report.py`, `test_django_store.py` (DB, CI only).

## Tasks & Acceptance

**Execution:**
- [x] `assistant/core/ports.py`, `assistant/core/pricing.py` -- cache fields and rates; `ceiling_cost_eur(usage, prices)` over the whole Usage; `priced_eur(usage, prices)` (own price, else ceiling) replaces the duplicated helpers.
- [x] `assistant/adapters/anthropic_usage.py` (new) -- `usage_of(response, model)` read by both adapters and the judge.
- [x] `config/settings.py`, `.env.example` -- known cache defaults (Opus 5.5 added), `ANTHROPIC_PRICE_{slot}_CACHE_{WRITE,READ}_USD_PER_MTOK` both-or-neither; the judge inherits the configured or known rates.
- [x] `assistant/persistence/models.py`, migration `0015` -- `cache_write_tokens`, `cache_read_tokens`, `cost_answering_eur`, `cost_classifier_eur`, `cost_embedding_eur`, all nullable.
- [x] `assistant/adapters/django_store.py` -- save the new fields; `spend_eur` counts unpriced rows as above.
- [x] `assistant/persistence/baseline.py`, `baseline_report.py`, `admin.py` -- prices passed in; unpriced at the ceiling; cost by component and cache tokens in the cost section; admin shows the new fields.
- [x] Tests for every matrix row; `_bmad-output/implementation-artifacts/deferred-work.md` notes the story 1.5 item closed.

**Acceptance Criteria:**
- Given the offline tier, when tests run, then pricing with and without cache tokens, a missing cache rate at the ceiling and the cap crossed by cache tokens alone are each proven.
- Given this PR, when the live check runs, then every threshold passes with no prompt or pipeline change.

## Implementation Notes

- The guard hash covers `core/stages/input_guardrail.py`, so replacing its duplicated cost helper with
  `pricing.priced_eur` changed the hash and the CI test required a bump: `GUARD_VERSION` is `guard-v6`, recorded in
  `versions.json`. No verdict, pattern, prompt or text changed; only the cap check's pricing helper.
- A missing cache rate raises `MissingCacheRateError` (an `UnknownModelError`), so the message keeps a null `cost_eur`
  (and `cost_answering_eur`) with the `cost_unknown` warning, and the spend counts it at the ceiling, like an unknown
  model. The other components are still recorded.
- `baseline.report()` takes `prices` (keyword) and adds `counted_cost_eur` to each row; the cost section adds
  `recorded by component`, `cost answering|classifier|embedding` and `cache tokens written|read`.

## Spec Change Log

## Review Triage Log

| # | Layer | Finding | Verdict | Evidence | Route |
|---|-------|---------|---------|----------|-------|
| 1 | verification-gap, edge, blind | An unpriced classifier or embedding component is stored null with no tokens, so `spend_eur` adds 0 (off_topic turn with an unpriced classifier) | medium | `_component_eur` returns `_UNKNOWN`; no classifier tokens on `Message`; `spend_eur` sums only answering tokens and non-null components | patch |
| 2 | edge, blind | `baseline.counted_cost_eur` returns 0 for a null-cost row with no answering tokens but recorded components, unlike `spend_eur` | medium | `_has_answering_tokens` false short-circuits; `spend_eur` adds recorded components | patch (with 1) |
| 3 | edge, blind | Component lines do not add up to the total when answering is priced but another component unknown | low | total ceilings answering tokens; line adds stored `cost_answering_eur` | patch (with 1) |
| 4 | edge, blind | Ceiling cache rate can be below an input rate | low | `highest()` ignores input rates when any cache rate is configured | patch |
| 5 | edge, blind | Components and `cost_eur` each rounded to 6 places | low | at most a few micro-euros; never seen in reports | reject |
| 6 | edge, blind | Run budget/report omit cache tokens | low | cost includes them; only visibility | defer (19.2) |
| 7 | edge, blind | `estimate_eur` may err low once prompts are cached | maybe-false (medium) | unreachable until 19.2 sends `cache_control` | defer (19.2) |
| 8 | edge, blind | GUARDRAIL cache variables ignored when the guardrail reuses a slot's model | low | same as the existing INPUT/OUTPUT GUARDRAIL variables; docs fixed | patch (docs) |
| 9 | edge, blind | `deferred-work.md` excluded from git | medium | `.git/info/exclude` holds `_bmad-output/`; force-added like `sprint-status.yaml` | patch |
| 10 | blind | Sonnet/Opus read rates may be wrong | false | pricing page 2026-12-14: Sonnet 5.5 $0.10, Opus 5.5 $0.20 (0.05x) | reject |
| 11 | blind | guard-v6 bump not recorded | low | recorded in versions.py; PR and journal say it | patch (PR, journal) |
| 12 | blind | `cost_unknown` log lacks the cause | low | operator can read prices; adds a field | reject |
| 13 | blind | tool-loop test uses `voyage-4` as answering model | low | test still proves the ceiling | reject |
| 14 | blind | `guard_report._cost` docstring stale | low | docstring | patch |
| 15 | blind | no journal entry | low | done at close | patch |

## Verification

Environment: Windows worktree at `C:\Users\nesto\Documents\Personal\portfolio-assistant\.claude\worktrees\story-13-1-leads-c683d1` (`{project-root}`); Python is `C:\Users\nesto\Documents\Personal\portfolio-assistant\venv\Scripts\python.exe`. Write files with LF endings (`newline="\n"`). Docker is not running: DB tests run only in CI. Never write a CONFIDENTIAL_TERMS value, a client name or an email anywhere. Do not commit.

**Commands:**
- `pytest -m "not django_db"` (non-DB tests locally; DB tests in CI) -- expected: green
- `ruff check . && ruff format --check .` -- expected: clean
- `python manage.py makemigrations --check --dry-run` -- expected: no changes
