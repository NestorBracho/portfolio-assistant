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
  summary: The answer cache's key must take `turn.routed_model` (story 21.1's criterion, left to whichever of 20.2 and 21.1 lands second). 21.1 landed first, so story 20.2 adds it: the `cache` stage runs after `router`, and its key includes the routed model, so an answer written by one model is never served for a turn routed to the other.
  evidence: `config/wiring.py` puts `router` right after `input_guardrail`; there is no `cache` stage yet. `Turn.routed_model` is written by `router` and is None only on turns that ended before it.
- source_spec: `_bmad-output/implementation-artifacts/spec-21-1-the-router-chooses-the-model-per-turn.md`
  summary: The evaluation's case store returns an empty route history, so no eval case shows a follow-up staying on the strong model after a complex question, as production does; epic 22's comparison routes follow-ups differently from production until a case's history carries its labels.
  evidence: `evals/store.CaseStore.route_history` returns `RouteHistory()`; a scripted history has no `guard_complexity`. Settled by a multi-turn case whose earlier question is labelled complex, checked for route `complex` on its last turn.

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
- source_spec: `_bmad-output/implementation-artifacts/spec-21-2-clio-degrades-in-two-steps-near-the-cap.md`
  summary: The offline test that a turn whose own classifier call carries it past the cap may still be served from the
  answer cache (FR130, AD-54) belongs to whichever of 20.2 and 21.2 lands second.
  evidence: the `cache` stage (story 20.2) is not on main yet; `budget` already ends the turn at the cap before the
  `router` and any cache read, and the router reads only the month's spend, so the hit needs only the test.
- source_spec: `_bmad-output/implementation-artifacts/spec-21-2-clio-degrades-in-two-steps-near-the-cap.md`
  summary: guard-v8 (the classifier's false-positive fix) and guard-v9 (story 21.2) are built in parallel; whichever
  lands second must take the higher number and re-record its hash in `assistant/prompts/versions.json` over both changes.
  evidence: `tests/test_prompt.py` pins the hash of `GUARD_VERSION` and requires it to be the highest recorded; 21.2's
  guard-v9 hash excludes guard-v8's code, so it goes stale as soon as the other change merges.
