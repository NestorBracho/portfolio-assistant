---
title: "Story 20.1: The caches' storage, and a repeated question pays the embedding once"
type: 'feature'
created: '2026-12-17'
status: 'done'
route: 'dispatch'
baseline_commit: '7aea1bb6909ebe864d76bd37466bade417451938'
review_loop_iteration: 0
context:
  - '{project-root}/docs/epics-phase-6.md'
  - '{project-root}/docs/architecture-spine.md'
  - '{project-root}/_bmad-output/implementation-artifacts/epic-20-context.md'
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** Every turn pays Voyage for its query embedding, even a question asked a minute ago, and phase 6's caches have no storage: no keyed hashing, no prefix that can be emptied without resetting a rate limit, no breaker that keeps a failing Redis from costing every turn a timeout, and no way for a forget to find an entry.

**Approach:** `persistence/cache_store` owns a Django cache alias on `CACHE_REDIS_URL` (database `/1` of the throttle's Redis by default, same 0.5 s timeouts), the prefixes, `salted_hmac` keys, a shared breaker and delete-by-prefix. `persistence/embedding_cache` caches the query vector as float32 bytes; `pgvector_knowledge` reports its key and outcome in `Knowledge`; the message records both. An `AnswerCache` port with `delete(keys)` and `ConversationStore.cache_keys` let a forget delete the recorded entries; the purge and the forget empty the keys.

Approval: the brief from the session that started this one (story 20.1 scope, on Nestor's behalf) is the approved intent. It asks for no checkpoint and a draft PR.

## Boundaries & Constraints

**Always:** a cache failure is a miss or a skipped write, never an error; one shared breaker (`CACHE_BREAKER_S`, 30 s); keys are `prefix:hex` exactly as passed to the alias; nothing calls `clear()`; no key, value or visitor text in a log line; the migration only adds nullable columns; the live tier's embedding cache is in memory (AD-22).

**Never:** the answer cache's `key`, `get`, `put`, the `cache` stage, `clear_answer_cache` (20.2); the router (21.1); a live evaluation; editing production's `.env`.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Miss | text not cached | Voyage called, vector stored, outcome `miss`, key recorded | N/A |
| Hit | same model, dimensions, text | no Voyage call, no `Usage`, outcome `hit` | N/A |
| Read fails | Redis times out | Voyage called, no write, outcome `failed`, breaker open | logged by kind |
| Breaker open | failure < 30 s ago | no Redis call at all, outcome `failed` | N/A |
| Forget | conversation with recorded keys | keys deleted, then text and keys emptied; forgetting turn saved with no keys; its own embedding entry deleted after the last stage | delete failure logged with a count, forget stands |
| Purge | message older than 90 days | text and keys emptied | N/A |

</frozen-after-approval>

## Code Map

- `config/settings.py` -- `CACHES['cache_store']`, `CACHE_REDIS_URL` (empty: `REDIS_URL` with database 1, so Compose's host override carries over), `CACHE_BREAKER_S`, `ANSWER_CACHE_TTL_S` (7 days, refused unless 0 < ttl < 90 days).
- `assistant/persistence/cache_store.py` -- NEW: `CacheStore` (get, set, delete_many, delete_prefix), `CacheFailed`, `Breaker`, `ANSWER_PREFIX`, `EMBEDDING_PREFIX`, `cache_key`.
- `assistant/persistence/embedding_cache.py` -- NEW: `EmbeddingCache.lookup(text)` and `.store(key, vector)`, never raising.
- `assistant/adapters/pgvector_knowledge.py` -- optional `embedding_cache`; fills `Knowledge.embedding_cache` and `.embedding_cache_key`.
- `assistant/adapters/redis_answer_cache.py` -- NEW: `RedisAnswerCache.delete(keys)`.
- `assistant/core/ports.py` -- `Knowledge` gains two defaulted fields; `AnswerCache` port; `ConversationStore.cache_keys`.
- `assistant/core/tools.py` -- `forget_conversation(store, answer_cache=None)` deletes the keys first.
- `assistant/core/runner.py` -- optional `answer_cache`; deletes a forgetting turn's own embedding entry after the stages.
- `assistant/adapters/django_store.py`, `assistant/persistence/models.py`, migration `0017` -- `embedding_cache`, `cache_keys`; `cache_keys()`; forget empties keys.
- `assistant/persistence/management/commands/purge_texts.py` -- empties keys.
- `config/wiring.py` -- `compose(cache_store=None)`; builds the embedding cache and the answer cache.
- `evals/` -- run_evals live composes an in-memory `CacheStore`, timed; report block `embedding_cache`, format 13; `evals/store.py` gets `cache_keys`.
- `tests/fakes.py`, `tests/conftest.py`, `.github/workflows/checks.yml` (redis service, `REDIS_TEST_URL`), `.env.example`, `docs/runbook.md`.

## Tasks & Acceptance

**Execution:**
- [x] settings, cache_store, embedding_cache, pgvector_knowledge, wiring -- storage and the embedding cache
- [x] ports, tools, runner, store, model, migration, purge, redis_answer_cache -- forget and purge
- [x] evals live composition, report block, format 13
- [x] tests (unit with LocMem and fakes; Redis integration skipped without `REDIS_TEST_URL`), CI service, docs

**Acceptance Criteria:**
- Given the story's ACs in `docs/epics-phase-6.md`, when the offline tier runs, then a hit, a miss, a failing cache, the breaker, the forget and the purge are proven.

## Implementation Notes

- Implemented directly in the planning session (it held the whole investigation), not by a dispatched subagent.
- `CACHE_REDIS_URL` empty derives REDIS_URL's server with database 1 (a `db` query or a unix socket carry it in the
  query); settings refuse a cache URL naming the rate limits' database.
- The breaker opens only on backend errors (`RedisError`, `OSError`); the code's own errors fail one operation.
- Report format 13 adds the `embedding_cache` block; `evals/cache_timing.py` joins the live gate's paths.
- Migration 0017 adds `Message.embedding_cache` and `Message.cache_keys`, both nullable.

## Spec Change Log

## Review Triage Log

| Finding | Verdict | Evidence / route |
|---|---|---|
| Same-database guard bypassed by `?db=`, host aliases, unix sockets | medium | patch: `_redis_target` reads redis-py's precedence; derivation keeps the socket |
| Breaker tripped by the code's own errors (TypeError, pickling) | medium | patch: only `RedisError` and `OSError` trip it |
| `store.cache_keys` read outside the try in the forget | low | patch: read inside the try, the forget always runs |
| Dimension mismatch recorded as `failed` without a log | low | patch: logged as `dimension_mismatch` |
| `TimedCacheStore` would call `clear()` on a non-memory cache | low | patch: refuses any cache but LocMem |
| Summary prints `None ms` with no miss | low | patch: says "no miss to time" |
| Runner docs say "wrote" though a hit may be shared | low | patch: docs say wrote or read; shared deletion accepted (AD-40) |
| Production composition not tested to give the forget its cache | medium | patch: a test composes and forgets through the store |
| Report block and summary section untested in a run | medium | patch: the happy-path run asserts them |
| BaseException path of the own-entry delete untested | low | patch: a test with a raising later stage |
| Fallback log's `embedding_cache` untested | low | patch: asserted, and the key absent |
| Embedding entry may outlive the 90 days of an older history question | maybe-false | defer (medium, unverified) |
| No production latency for NFR35 | medium | defer: baseline_report by outcome, story 23.1 |
| No `maxmemory` on the shared Redis | low | defer: no real risk at today's traffic |
| Failed delete during a forget loses the keys | false | AD-52 accepts it: entries expire with their lifetime |
| Concurrent turn's key nulled by the forget | false | AD-40 accepts it explicitly |
| Breaker half-open stampede | low | rejected: one 0.5 s timeout per thread per 30 s |
| Glob characters in KEY_PREFIX | false | no KEY_PREFIX is configured |
| LocMem delete count includes expired entries | low | rejected: tests only |
| Timed store's hit vs unpack's miss | low | rejected: needs a corrupt value in a fresh in-memory cache |
| Private Django internals in `_delete_matching` | low | rejected: the Redis CI test fails if they change |
| `redis:8.12` tag may not exist | false | deploy/docker-compose.yml already runs it |
| Source-grep test of run_evals | low | kept, now backed by the run's own assertions |
| Redis CI test does not clean up on failure | low | rejected: throwaway service |
| Purge count includes rows with keys only | low | rejected: they did hold hashes of the question |

## Verification

**Commands:**
- `pytest` (local: no DB/Redis tests) -- non-DB tests pass
- `lint-imports`, `ruff` via pre-commit, `python manage.py makemigrations --check --dry-run`
