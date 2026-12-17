---
title: "Story 20.2: A context-free first question is answered from the cache"
type: 'feature'
created: '2026-12-17'
status: 'done'
route: 'dispatch'
baseline_commit: '72241914'
review_loop_iteration: 0
context:
  - '{project-root}/docs/epics-phase-6.md'
  - '{project-root}/docs/architecture-spine.md'
  - '{project-root}/_bmad-output/implementation-artifacts/epic-20-context.md'
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** A recruiter's common first question costs a retrieval and a model call every time, though the same
question on the same page was answered minutes or days ago.

**Approach:** A `cache` stage between `router` and `knowledge` reads the answer cache for context-free first questions;
on a hit `knowledge` and `generate` copy the stored entry without retrieval or a model call, and `output_guardrail`
still checks it. The runner stores a miss's answer when AD-50's rules hold. `ingest_knowledge` and `clear_answer_cache`
empty the answer prefix.

Approval: the brief from the session that started this one (story 20.2 scope, on Nestor's behalf) is the approved
intent. It asks for no checkpoint and a DRAFT PR; merged but deployed only after the phase 5 withheld-reply test.

## Boundaries & Constraints

**Always:** a hit returns `Continue` and passes `output_guardrail` (AD-50); each turn field has one writer; keys are
`cache_store.cache_key(ANSWER_PREFIX, parts)`, the turn holds only the opaque key; values never hold the question; a
cache failure is `read_failed`/`write_failed`, never an error; logs carry outcomes and kinds, never keys or text;
`budget` stays before `cache`; the key holds `turn.routed_model`.

**Never:** a semantic cache (FR122); baseline_report hit rates (23.1); the `capped` route or 21.2's cache test; a
report format bump; a live evaluation; a deploy.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Hit | first turn, entry at key, index current, cited ids present | no retrieval, no model; answered; lookup `hit`, key recorded, write null | N/A |
| Not cacheable | history, events, trigger, reading context, dropped field, fell open, asks to be remembered | `not_cacheable:<rule>`, cache never read | N/A |
| Miss stored | answered, `end_turn`, no offer, tools only ok get_case_study/get_stack, not degraded, no failure | lookup `miss`, write `stored`, key recorded | N/A |
| Miss not stored | any rule fails | `not_stored:<rule>` | N/A |
| Stale | older index version, or a cited id gone | miss | N/A |
| Read/write fails | Redis down | `read_failed` / `write_failed` with kind logged | turn goes on |
| Withheld hit | term added after storing | `withheld`, cached answer never sent | N/A |

</frozen-after-approval>

## Code Map

- `assistant/core/answer_cache.py` -- NEW pure: `normalise`, `not_cacheable(turn)`, `key_parts(turn, prompt, guard)`, `not_storable(turn, reason)`, outcome constants, `CachedEntry`, `CachedAnswer`.
- `assistant/core/ports.py` -- `AnswerCache.key/get/put`, `AnswerCacheError(kind)`; `KnowledgeLookup.sections(ids) -> (index_version, sections)`.
- `assistant/core/turn.py` -- `cache_lookup`, `cache_key`, `cached` (writer `cache`); `cache_write` (runner).
- `assistant/core/stages/cache.py` -- NEW stage. `knowledge.py`, `generate.py` -- copy from `turn.cached`.
- `assistant/core/runner.py` -- store after the memory offer, before the record; log fields.
- `assistant/adapters/redis_answer_cache.py`, `pgvector_lookup.py`, `persistence/knowledge_lookup.py` -- adapters.
- `assistant/adapters/django_store.py`, `persistence/models.py`, migration `0019`, `persistence/admin.py` -- record and filter.
- `ingest_knowledge.py`, NEW `clear_answer_cache.py` -- empty the answer prefix.
- `config/wiring.py` -- `compose(answer_cache=None)`, stage order.
- `evals/answer_cache.py` NEW `BypassAnswerCache`; `evals/scripted.py`, `run_evals.py`, `evals/lookup.py` -- both tiers bypass.
- `tests/fakes.py` -- fakes gain the new methods.

## Tasks & Acceptance

**Execution:**
- [x] core module, ports, turn, stages, runner -- the cache path
- [x] adapters, store, model, migration, admin, commands, wiring -- storage and records
- [x] evals bypass in both tiers
- [x] offline tests for every FR123 item; docs, `.env.example`, runbook, journal, deferred-work, sprint-status

**Acceptance Criteria:**
- Given the story's ACs in `docs/epics-phase-6.md`, when the offline tier runs, then every item of its test list is proven.

## Implementation Notes

- Implemented directly in the planning session (it held the whole investigation), not by a dispatched subagent, as 20.1.
- Migration `0019_message_cache_lookup_and_write`; no report format bump (the eval records say what production would
  have done, through `BypassAnswerCache`).
- `RecordingLookup.sections` (the judge's recorded sections) became `recorded`: the port's new `sections(ids)` took the
  name.
- On a hit `knowledge.source_ids` are the cited sections only (no core id): the hit used no core.
- `normalise` collapses a run of one trailing mark (`??`, `!!!`); mixed runs (`?!`) are kept, as the AD reads them.
- `evals/answer_cache.py` joins the live gate's paths (`evals/ci.py`).

## Spec Change Log

## Review Triage Log

| Finding | Verdict | Evidence / route |
|---|---|---|
| `key()` raising fails the turn | medium | patch: key built inside the guard, `read_failed`, tested |
| Malformed stored value stuck as `read_failed` for the TTL | medium | patch: `malformed_entry` is a miss, the answer replaces it; tested |
| A miss that then errors records a null write | low | patch: error path records `not_stored:reason`; tested |
| Withheld miss not tested at runner level | medium | patch: `test_a_withheld_miss_is_never_stored` |
| `turn_not_saved` cache fields unpinned | low | patch: asserted in tests/test_runner.py, key absent |
| Bypass test could not catch a storing bypass | medium | patch: fake inner, gets/puts asserted empty; live tier's call pinned |
| Docstring promises a log line per turn | low | patch: "per cacheable turn" |
| Stale evidence on the closed deferred entry | low | patch: evidence rewritten |
| Model settings outside the key | low | patch: runbook says to empty the cache after changing them; prompt hash covers tools and catalog |
| `bad_answer` cannot delete one entry | medium | defer: deferred-work.md |
| Cited id not indexed rewritten every ask | false | `citations.cite` keeps only retrieved or tool sections, all index chunks; a re-index empties the cache |
| Version and chunks read in two queries | low | rejected: the window is a re-index commit, which then empties the cache |
| No composed test with the router before the cache | low | rejected: key_parts test and the wiring order test cover it; 21.2's cap test deferred |
| `normalise` keeps mixed or spaced trailing marks | low | rejected: AD-50's rule as written; a missed hit costs a cent |
| Hit's `source_ids` lack the core id | low | rejected: the hit used no core |
| `entry_for` with no prompt version | false | an answered turn always ran `generate`, which writes it |

## Verification

**Commands:**
- `pytest` (local: no DB/Redis tests), `lint-imports`, pre-commit, `python manage.py makemigrations --check --dry-run`
