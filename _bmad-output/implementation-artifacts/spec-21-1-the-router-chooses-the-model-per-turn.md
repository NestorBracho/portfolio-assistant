---
title: 'Story 21.1: The router chooses the model per turn, and ships off'
type: 'feature'
created: '2026-12-17'
status: 'done'
route: 'dispatch'
baseline_commit: '7aea1bb6909ebe864d76bd37466bade417451938'
review_loop_iteration: 0
context:
  - '{project-root}/docs/epics-phase-6.md'
  - '{project-root}/docs/architecture-spine.md'
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** Every turn is answered by the cheap model. Phase 6 needs a `router` stage that can send a complex question, and the rest of its conversation up to six strong turns, to Sonnet 5.5 in Clio's voice, shipped off so production keeps answering with Haiku until a comparison (epic 22) earns it (FR123, FR125, FR126, FR134; AD-7, AD-8, AD-16, AD-27, AD-28, AD-34, AD-53).

**Approach:** A `router` stage after `input_guardrail` is the only writer of `turn.routed_model` and `turn.route`; the runner reads `complex_before` and `strong_turns_before` through `ConversationStore.route_history`; `LanguageModel.complete` takes the model per call, with thinking and the output cap per model from settings; the message stores the route, the admin filters by model and route, and `run_evals` reports each case's model and route and the switch it ran with.

Approval: the brief from the session that started this one (story 21.1 scope, on Nestor's behalf) is the approved intent. Story 21.1 stays whole (Nestor, 2026-12-14).

## Boundaries & Constraints

**Always:** `ROUTER_ENABLED` defaults off and is read at startup; with it off every request the cheap model receives is byte-identical to today's; both models get the same prompt blocks, tools and citation contract; thinking blocks are sent back unchanged inside the loop only; `generate`'s cap check before each call is unchanged; one additive nullable migration; logs never carry visitor text.

**Never:** the cap's first step and `capped` (21.2); the answer cache (20.1, 20.2); a live evaluation; marking the PR ready; merging or deploying; editing the production `.env`.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Off | `ROUTER_ENABLED` off, any label | `router_off`, cheap | N/A |
| Complex | on, label `complex`, under the limit | `complex`, strong | N/A |
| Complex thread | on, label `simple` or null, `complex_before` | `complex`, strong | N/A |
| Limit | on, complex, `strong_turns_before` ≥ `ROUTER_MAX_STRONG_TURNS` | `strong_limit`, cheap | N/A |
| Simple | on, label `simple` or null, no complex before | `simple`, cheap | N/A |
| Strong loop | strong route, tool call, then answer | second call carries the first call's thinking blocks unchanged, same model | N/A |
| Cap mid-loop | strong route, spend crosses the cap after call one | `budget_reached` before call two | N/A |
| Bad settings | a model missing from `MODEL_THINKING` or `MODEL_MAX_TOKENS`, bad value | startup refused | `ImproperlyConfigured` |

</frozen-after-approval>

## Code Map

- `assistant/core/turn.py` -- `Turn`: add `complex_before`, `strong_turns_before` (runner) and `routed_model`, `route` (router); route names.
- `assistant/core/ports.py` -- `LanguageModel.complete(model=...)`; `Completion.replay` and `ToolStep.replay` (opaque assistant blocks, thinking included); `RouteHistory` and `ConversationStore.route_history`.
- `assistant/core/stages/router.py` (new) -- the stage; one JSON log line.
- `assistant/core/stages/generate.py` -- pass `turn.routed_model` to every call, the rewrite included; carry `completion.replay` into `ToolStep`.
- `assistant/core/runner.py` -- read `route_history` for a known conversation; `_loggable_fields` gains the route fields.
- `assistant/adapters/anthropic_model.py` -- per-model thinking, effort (`output_config`) and `max_tokens`; replay assistant content from the response, thinking blocks dumped unchanged.
- `assistant/adapters/django_store.py`, `assistant/persistence/models.py`, migration `0018_message_route`, `assistant/persistence/admin.py` -- `Message.route`; `route_history`; filters by `model_id` and `route`.
- `config/settings.py`, `config/wiring.py`, `.env.example` -- `MODEL_THINKING`, `MODEL_MAX_TOKENS`, `ROUTER_ENABLED`, `ROUTER_MAX_STRONG_TURNS`; `Router` after `InputGuardrail`.
- `evals/store.py`, `evals/scripted.py`, `evals/results.py`, `evals/report.py`, `evals/management/commands/run_evals.py`, `.github/workflows/evals.yml` -- `route_history` in memory; per-case `model` and `route`; `router_enabled` in the report; estimate at the strong model when on; `ROUTER_ENABLED: ${{ vars.ROUTER_ENABLED }}`.
- Fakes: `tests/fakes.py`, `tests/test_generate.py`, `tests/test_run_evals.py` take `model`.

## Tasks & Acceptance

**Execution:**
- [x] core: turn fields, ports, `Router`, `generate`, runner
- [x] adapter: per-model request shape and thinking replay
- [x] persistence: field, migration 0018 (after 20.1's 0017), store, admin
- [x] settings, wiring, `.env.example`
- [x] evals and workflow: report format 14 (after 20.1's 13)
- [x] tests for every matrix row, the runner's route history, the adapter's request per model, the settings' refusals, the report fields
- [x] docs: runbook procedure, ADR 12 note on the confirmed shape, deferred-work entry for 20.2, journal, sprint status

**Acceptance Criteria:**
- Given the router off, when a turn runs, then the request to the cheap model equals today's (thinking `disabled`, no `output_config`, `ANTHROPIC_MAX_TOKENS`).
- Given a live run, when it ends, then the report names the switch and each case's model and route.

## Design Notes

Request shape confirmed on 2026-12-17 in [Thinking](https://platform.claude.com/docs/en/build-with-claude/thinking): Sonnet 5.5 rejects `disabled` and takes `{"type": "between_tools"}` "at effort high or below", with no other field; effort goes in `output_config.effort`; thinking counts toward `max_tokens`; blocks are passed back unchanged. Haiku 5.5 takes `disabled` at `high` or below.

Settings use `env.dict`: `MODEL_THINKING=claude-haiku-5-5=disabled,claude-sonnet-5-5=between_tools:low`, `MODEL_MAX_TOKENS=claude-haiku-5-5=1024,claude-sonnet-5-5=2048`. Unset, they default to those, the cheap cap from `ANTHROPIC_MAX_TOKENS`. 2048 is today's cap plus a 1024 allowance for the short notes `between_tools` writes between tools.

`strong_turns_before` counts the conversation's messages with route `complex` and a model id (a turn that made a strong call); `complex_before` any message labelled `complex`.

## Implementation Notes

- Implemented directly (as in 19.3), against the brief's approval of the intent.
- Sonnet 5.5's request shape confirmed on 2026-12-17 at https://platform.claude.com/docs/en/build-with-claude/thinking:
  `disabled` is a 400; `{"type": "between_tools"}` alone, effort high or below, `output_config.effort` `low`.
- The replay is empty when a response has no thinking block, so the cheap model's request is unchanged byte for byte.
- `cache` (20.2) is not merged: `router` sits right after `input_guardrail`, and the cache key's `routed_model` is a
  deferred-work entry for 20.2.
- The manual live calls were not made: the local key answers 401 (checked again 2026-12-17). Left to Nestor.

## Spec Change Log

## Review Triage Log

| # | Finding | Verdict | Route | Evidence |
|---|---------|---------|-------|----------|
| 1 | Wiring of the router's models and limit untested | medium | patch | Only `isinstance` was checked; a swapped pair passed. Test added in test_wiring. |
| 2 | Wiring of `MODEL_THINKING`/`MODEL_MAX_TOKENS` into the adapter untested | medium | patch | Dropping the kwargs sends Sonnet `disabled`, a 400; test added. |
| 3 | Router-on estimate untested | medium | patch | The stub ignored model and output; router-on test added for model, cap and judge tokens. |
| 4 | Settings accept `disabled` for Sonnet 5.5 | medium | patch | `_thinking` checked syntax only; now refuses it, and the default is by model, so a Sonnet in the cheap slot gets `between_tools:low`. |
| 5 | `.env.example` fixed values made `ANTHROPIC_MAX_TOKENS` dead | low | patch | Both set empty, pairs shown as commented samples. |
| 6 | Trigger turns in a complex thread routed strong and spent strong turns | medium | patch | `route` checked `complex_before` before the trigger; a trigger asks nothing, so it is now `simple`. Test added. |
| 7 | Runbook check step 4 contradicts stickiness | low | patch | Now two separate conversations. |
| 8 | Eval case store has no route history | medium | defer | `CaseStore.route_history` is always empty; deferred-work entry for epic 22. |
| 9 | Report `model` was the response's id, not the settings' alias | low | patch | Now `turn.routed_model` when `generate` called the model. |
| 10 | Router-on eval test never checked the model | low | patch | Asserts the strong model now. |
| 11 | `route_history` failure untested | low | reject | Same placement and failure as the history load before it, which the runner already treats so. |
| 12 | Switching on mid-conversation uses earlier labels | low | patch | Intended (the label is the classifier's); runbook says so. |
| 13 | `_replay` rebuilt text and tool_use, dropped other blocks; shallow copy | low | patch | Every non-blank block is now the SDK's own dump; deep copy in `_step_messages`. |
| 14 | `_per_model` keeps unused model ids | low | reject | Harmless; extra pairs change no request. |
| 15 | Concurrent turns can overshoot the strong-turn limit | low | reject | One visitor's turns are sequential in the widget; an overshoot of one turn is negligible. |
| 16 | `MODEL_MAX_TOKENS` has no upper bound | low | reject | The provider refuses it loudly on the first call; no known ceiling to encode. |
| 17 | Route history is queried with the router off | low | reject | One indexed aggregate; keeps the runner free of the router's switch. |

## Verification

**Commands** (with the repository's venv; DB tests run only in CI):
- `pytest -m "not django_db"` -- expected: green
- `ruff check . && ruff format --check .` -- expected: clean
- `lint-imports` -- expected: clean
- `python manage.py makemigrations --check --dry-run` -- expected: no changes
