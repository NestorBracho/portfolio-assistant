---
title: 'Story 21.2: Clio degrades in two steps near the cap'
type: 'feature'
created: '2026-12-17'
status: 'done'
route: 'dispatch'
baseline_commit: '72241914c9be66eb2e965260c3eb0998a19ebe4c'
review_loop_iteration: 0
context:
  - '{project-root}/docs/epics-phase-6.md'
  - '{project-root}/docs/architecture-spine.md'
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** Today the cap has one step: at `ANTHROPIC_MONTHLY_BUDGET_EUR` every turn ends with a terse `budget_reached` text, and nothing changes before it. Late in a busy month a visitor should still get a normal answer from the cheap model, and at the cap a kind reply in Clio's voice with the way to reach Nestor (FR129-FR131; AD-4, AD-7, AD-53, AD-54).

**Approach:** `BUDGET_DEGRADE_SHARE` (0.8, strictly between 0 and 1, read at startup); the `router` routes every turn whose `turn.month_spend_eur` is at or past that share of the cap to the cheap model as `capped`, before its switch; `budget_reached` gets a few variants per language in Clio's voice, each with its contact link, picked from the message id, used by `budget`, `generate` and `input_guardrail`; the runbook holds FR131's production procedure.

Approval: the brief from the session that started this one (story 21.2 scope, on Nestor's behalf) is the approved intent. The texts are drafted here and listed in the PR for Nestor's approval.

## Boundaries & Constraints

**Always:** `budget` still ends the turn at the cap before any model call and any cache read; the capped turn is otherwise normal (guardrails, tools, knowledge); the route stays fixed for the turn and `generate`'s per-call cap check is unchanged; budget texts are in the page language, one URL each (the contact form of that language), no digits, rates, dates or promises, `tú`, no gendered visitor; they are not guardrail texts (not under the guard hash), but any byte change to `input_guardrail.py` takes the next guard version (`guard-v9`, since guard-v8 is taken by the parallel false-positive fix).

**Never:** the answer cache or its test of a hit past the cap's crossing (story 20.2 not on main: deferred to whichever of 20.2 and 21.2 lands second); a migration (`route` is a free CharField of 16); a report format bump; a live evaluation; marking the PR ready; merging or deploying; editing production's `.env`.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Below the share | spend < share x cap | route as today (`router_off`, `simple`, `complex`, `strong_limit`) | N/A |
| First step | share x cap <= spend < cap, any switch, any label, trigger or not | `capped`, cheap model | N/A |
| Unknown spend | `month_spend_eur` None (no budget composed) | route as today | N/A |
| Cap | spend >= cap | `budget` replies `budget_reached`, variant from message id, page language | N/A |
| Bad share | 0, 1, <0, >1, not a number | settings refuse at startup naming the variable | ImproperlyConfigured |

</frozen-after-approval>

## Code Map

- `assistant/core/turn.py` -- `ROUTES`: add `CAPPED = 'capped'`.
- `assistant/core/stages/router.py` -- `Router.route`: capped check first; new kwargs `cap_eur`, `degrade_share` (validated in (0, 1)); `DEGRADE_SHARE = Decimal('0.8')`.
- `assistant/core/messages.py` -- move `budget_reached` out of `STATIC_MESSAGES` into `BUDGET_MESSAGES` (variants); `message_for` picks variants for any reason in either variant mapping. `GUARDRAIL_MESSAGES` unchanged (hash input via `config/wiring.guardrail_texts`).
- `assistant/core/stages/budget.py`, `generate.py` (`reply`), `input_guardrail.py` (`_over_cap` branch) -- pass `turn.message_id.int`.
- `assistant/prompts/versions.py`, `versions.json` -- `guard-v9` with the new hash (tests/test_prompt.py tells the hash).
- `config/settings.py` -- `BUDGET_DEGRADE_SHARE`; `config/wiring.py` -- pass cap and share to `Router`; `.env.example`.
- `docs/runbook.md` -- FR131 procedure beside "Switching the router".
- Tests: `tests/test_router.py`, `tests/test_kill_switch.py` (static catalog set), `tests/test_budget.py`, `tests/test_anthropic_model.py` (settings), `tests/test_project.py` (env list), `tests/test_wiring.py`.

## Tasks & Acceptance

**Execution:**
- [x] `assistant/core/turn.py`, `router.py` -- `capped` route first -- FR129, AD-53 order
- [x] `assistant/core/messages.py` + three callers -- variants in Clio's voice -- FR130, AD-4
- [x] `config/settings.py`, `config/wiring.py`, `.env.example` -- the share -- AD-54
- [x] `assistant/prompts/versions.*` -- guard-v9 -- AD-45
- [x] tests -- both steps, share validation, each variant's link and constraints, variant from message id in all three places
- [x] `docs/runbook.md`, `docs/journal.md`, `deferred-work.md`, `sprint-status.yaml` -- FR131, the cache test deferred

**Acceptance Criteria:**
- Given the router off and spend at 80 % of the cap, when a turn reaches it, then route `capped` and the cheap model.
- Given spend at the cap, when any of the three places ends the turn, then the text is the message id's variant of `budget_reached` in the page language.

## Implementation Notes

- Implemented directly in the build session rather than through a dispatched subagent: the texts were drafted here, and
  the investigation was already in context.
- `deploy/scripts/prove_protections.py` compared the answer with variant 0: it now accepts any of `texts_for`, the one
  lookup `message_for` also uses.
- The router's log line carries `month_spend_eur`, which the runbook's procedure reads.
- `input_guardrail.py` changed by one call (and its docstring), so the guard hash moved: `guard-v9`, with no `guard-v8`
  on this branch (the parallel fix takes it).

## Spec Change Log

## Review Triage Log

| Finding | Verdict | Evidence / route |
|---|---|---|
| Router accepts `Decimal('NaN')` share and raises InvalidOperation | low | patch: `is_finite()` checked first; tests add NaN and Infinity |
| Runbook step 2 hardcodes 0.8 and leaves no headroom | medium | patch: window `S` to `S / F`, midpoint suggested |
| Runbook step 4 expects not `capped` even when `S` is already past `F x C` | medium | patch: step 1 checks it, step 4 and troubleshooting conditional |
| Runbook notes the old cap after editing it | low | patch: `C` noted in step 1 |
| guard-v8/v9 coordination only in a code comment | low | patch: deferred-work entry |
| README says `budget_reached` answers a fixed text | low | patch: README mentions the variants |
| `_share` error message omits the upper bound for 0, negatives, NaN | low | patch: one message for every bad value |
| Spanish voice test weak (`usted` only) and no English check | low | patch: formal forms and `Clío` checks |
| No real-store test for `capped` | low | patch: `test_message_route.py` parametrizes `capped` (DB, runs in CI) |
| `texts_for` duplicates `message_for`'s lookup | low | patch: `message_for` picks from `texts_for` |
| Wiring test reads `router._degrade_from` | false | the neighbouring assertions of the same test already read private attributes; behaviour is covered by the runner test in `tests/test_budget.py` |
| Journal says "past 80 %" | low | patch: "from `BUDGET_DEGRADE_SHARE` (80 % by default)" |
| Verification-gap layer | none | no gaps found |

## Verification

**Commands:**
- `venv/Scripts/python -m pytest -q -m "not django_db"` (or the project's offline selection) -- expected: green
- `venv/Scripts/ruff check . && venv/Scripts/ruff format --check .` -- expected: clean
