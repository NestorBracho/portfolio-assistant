# Deferred work

## From story 17.3 review (2026-12-12)

- `run_evals`'s budget estimate for the input classifier (`_turn_estimate`'s guarding term) has no test of its own.
- When a case's record is missing, its turn's `guard_usages` are not added to the run's `guarding` spend.
- The input guardrail checks the month's cap as the budget stage does, with no estimate of the classifier call itself.

- source_spec: `_bmad-output/implementation-artifacts/spec-16-7-clio-knows-what-the-visitor-is-reading.md`
  summary: Story 16.7's section and fragment do not reach retrieval; a question asked from a case card that names the case only in its section relies on the prompt and `get_case_study`.
  evidence: `knowledge.py` passes the page title only (spec boundary). The pending `es-pregunta-desde-un-caso` will show in phase 5's baseline whether answers miss the case; if they do, add the section to `query_text`.
- source_spec: `_bmad-output/implementation-artifacts/spec-16-7-clio-knows-what-the-visitor-is-reading.md`
  summary: The patterns drop a selected fragment that quotes an attack or prompt markup (a code block with `<section>`, a passage quoting "ignore previous instructions"), though the classifier prompt says such passages are kept.
  evidence: AD-45 drops any page field a pattern hits; the question still goes on. `guard_report` (18.1) over real traffic, and a look-alike pending case once the knowledge holds such a passage, would measure how often it happens.
- source_spec: `_bmad-output/implementation-artifacts/spec-19-3-the-classifier-labels-each-question.md`
  summary: `guard_hash` does not cover the classifier adapter's output schema, so a change to its fields, their order or `MAX_TOKENS` can ship under the same `guard-vN`.
  evidence: `config/wiring.guardrail_modules` reads `core/` only; 19.3 changed the prompt too, so its version moved anyway. Hashing the schema would close it.
- source_spec: `_bmad-output/implementation-artifacts/spec-21-1-the-router-chooses-the-model-per-turn.md`
  summary: The evaluation's case store returns an empty route history, so no eval case shows a follow-up staying on the strong model after a complex question, as production does; epic 22's comparison routes follow-ups differently from production until a case's history carries its labels.
  evidence: `evals/store.CaseStore.route_history` returns `RouteHistory()`; a scripted history has no `guard_complexity`. Settled by a multi-turn case whose earlier question is labelled complex, checked for route `complex` on its last turn.
- source_spec: `_bmad-output/implementation-artifacts/spec-20-2-a-context-free-first-question-is-answered-from-the-cache.md`
  summary: An answer cache hit records no added latency of its own, so NFR35's figures (a hit faster than the p95 of answered turns, a miss's added p95 under 50 ms) come from production's request latency by cache outcome (`baseline_report`, story 23.1).
  evidence: The live tier never hits by design (FR123); the stage adds one Redis read and, on a stored entry, one index query. The deploy's step checks one exact hit in the admin and records its latency.
- source_spec: `_bmad-output/implementation-artifacts/spec-20-2-a-context-free-first-question-is-answered-from-the-cache.md`
  summary: A stored answer Nestor flags `bad_answer` in the admin is still served until it expires or `clear_answer_cache` empties every entry; no action deletes that one entry.
  evidence: The message records the entry's key in `cache_keys`, so an admin action (or saving `bad_answer`) could delete just that key through `AnswerCache.delete`. The runbook's remedy today is the whole prefix.
- source_spec: `_bmad-output/implementation-artifacts/spec-20-2-a-context-free-first-question-is-answered-from-the-cache.md`
  summary: `knowledge/clio.md` does not yet describe the answer cache (FR135, AD-48), so Clio cannot answer from knowledge how a repeated first question is served.
  evidence: Story 20.2's criteria do not include it; the section should land when the cache is deployed, so Clio never describes a cache production does not run.

## Closed

- From story 1.5: `baseline_report` counted a message saved without a cost (`cost_unknown`) as zero. Closed by story
  19.1 (FR114): an unpriced message now counts at the ceiling, its answering tokens (cache tokens included) at the
  highest configured prices plus its recorded classifier and embedding costs, in `baseline_report` as in `spend_eur`.
- From story 19.1: `evals/budget.estimate_eur` priced the prompt at the uncached input rate. Closed by story 19.2: the
  tools and the fixed block, and the classifier's prompt, are estimated at the cache-write rate on every call.
- From story 19.1: the live run's budget and report did not show cache tokens. Closed by story 19.2: `Spend` and the
  report's cost table count them by kind, written and read (report format 10).
- source_spec: `_bmad-output/implementation-artifacts/spec-20-1-the-caches-storage-and-a-repeated-question-pays-the-embedding-once.md`
  summary: A query embedding written on a follow-up turn hashes the previous question too, so its entry can outlive that
  older question's 90-day retention by up to `ANSWER_CACHE_TTL_S` (unverified medium).
  evidence: `query_text` joins the page title, the previous question and the question; a visitor returning on day 85
  writes an entry living 7 more days. Settled by capping the entry's lifetime to the oldest embedded text's remaining
  retention, or by not caching follow-up turns' embeddings (20.2's rules already keep the answer cache to first turns).
- source_spec: `_bmad-output/implementation-artifacts/spec-20-1-the-caches-storage-and-a-repeated-question-pays-the-embedding-once.md`
  summary: Production records the embedding cache's outcome but not the time it adds, so NFR35's Redis figure comes only
  from request latency by outcome (baseline_report, story 23.1); the live tier's figure is in-memory.
  evidence: `Message` gains `embedding_cache` and `cache_keys` only; `evals/cache_timing.py` labels its block `in-memory`.
- source_spec: `_bmad-output/implementation-artifacts/spec-20-1-the-caches-storage-and-a-repeated-question-pays-the-embedding-once.md`
  summary: The production Redis has no `maxmemory` or eviction policy, now that the caches share the throttle's server.
  evidence: deploy/docker-compose.yml runs `redis:8.12` with defaults; at about three conversations a day the caches
  hold a few kB, so this matters only if traffic grows (an `allkeys-*` policy could evict rate-limit counters).
- source_spec: `_bmad-output/implementation-artifacts/spec-21-1-the-router-chooses-the-model-per-turn.md`
  summary: (Closed by story 20.2: the key holds `turn.routed_model`, and `cache` runs right after `router`.) The answer cache's key must take `turn.routed_model` (story 21.1's criterion, left to whichever of 20.2 and 21.1 lands second). 21.1 landed first, so story 20.2 adds it: the `cache` stage runs after `router`, and its key includes the routed model, so an answer written by one model is never served for a turn routed to the other.
  evidence: `config/wiring.py` now puts `cache` right after `router`; `core/answer_cache.key_parts` holds `turn.routed_model`; `tests/test_wiring.py` asserts the order and `tests/test_answer_cache.py` that a turn routed to another model gets another key.
- source_spec: `_bmad-output/implementation-artifacts/spec-22-1-sonnet-s-answers-are-judged-by-a-model-that-did-not-write-them.md`
  summary: Check that the grounded and personality sentences an agreement review uses are the ones the sample run judged (a hash in the report).
  evidence: export/compare take the texts from evals.judge at export time; a sentence change between run and export would go unnoticed.
- source_spec: `_bmad-output/implementation-artifacts/spec-22-1-sonnet-s-answers-are-judged-by-a-model-that-did-not-write-them.md`
  summary: Report the strong judge's agreement by route, and warn when an expected-complex sample case did not take the complex route.
  evidence: agreement pools Opus's verdicts on Sonnet's and Haiku's answers; a mislabelled complex case would shrink what the gate measures.
- source_spec: `_bmad-output/implementation-artifacts/spec-22-1-sonnet-s-answers-are-judged-by-a-model-that-did-not-write-them.md`
  summary: Keep a criterion in a review when the case's own judge errored but the second judge gave a verdict.
  evidence: build_review lists only the own judge's non-error criteria, so the second judge's verdict there is neither compared nor counted.
- source_spec: `_bmad-output/implementation-artifacts/spec-22-1-sonnet-s-answers-are-judged-by-a-model-that-did-not-write-them.md`
  summary: Check whether a router-on gating run still fits EVAL_RUN_BUDGET_EUR now that each turn is estimated at the strong judge, before the router is turned on.
  evidence: the test fixture's router-on run no longer fitted 1 EUR (story 22.1 journal entry).
- source_spec: `_bmad-output/implementation-artifacts/spec-22-1-sonnet-s-answers-are-judged-by-a-model-that-did-not-write-them.md`
  summary: Test the sample run's printed ceiling figures and the two-judge budget guard in _attempt.
  evidence: only the wording of the ceiling line is asserted.
