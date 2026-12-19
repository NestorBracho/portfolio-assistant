---
title: 'Story 22.3: The semantic cache is evaluated offline, and never served'
type: 'feature'
created: '2026-12-19'
status: 'done'
route: 'dispatch'
baseline_commit: '87fe485af385bd658f599cd40ced761cd9435dd6'
review_loop_iteration: 0
context:
  - '{project-root}/docs/epics-phase-6.md'
  - '{project-root}/docs/architecture-spine.md'
  - '{project-root}/docs/adr/0012-caches-before-the-model-and-a-router-that-earns-its-place.md'
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** ADR 12 must record either a semantic cache threshold or a measured no, and nothing measures it yet: there are no look-alike pairs and the replay does not embed the first questions (FR122, NFR37, NFR38, AD-55).

**Approach:** `evals/semantic_pairs.yaml` holds look-alike pairs in English and Spanish, labelled `same` or `different` meaning, with a schema the offline tier enforces. `replay_conversations --semantic` reads the same stored conversations as the replay, embeds the context-free first questions and both sides of every pair through production's `EmbeddingCache` over the replay's in-memory `SimulatedCache` (Voyage only, no Claude call), and prints per candidate threshold the would-be hits on the replayed first questions and the wrong hits on the pairs, counts and figures only, then the threshold ADR 12's rule proposes, or a measured no.

Approval: the brief from the session that started this one (story 22.3 scope, on Nestor's behalf) is the approved intent. Nestor reviews the pairs in the draft PR.

Decisions:
- A first question counts when it is the conversation's first turn, not a trigger, with a question, no page events carried and not asking to be remembered: the `not_cacheable` rules a stored message can answer (the reading context and page title are not stored).
- Would-be hits are simulated per threshold in chronological order: a question hits when a live entry (stored less than `ANSWER_CACHE_TTL_S` before, same page language and path, the stored parts of the answer key besides the question) has cosine similarity at or above the threshold; a miss becomes an entry. Hits whose normalised question equals a live entry's are also counted as `exact`: the answer cache already gets those.
- The rule: the proposal is the smallest multiple of 0.001 strictly above the highest similarity of any `different` pair, in either language; it is proposed only if it gives at least one hit beyond the exact ones on the replayed first questions, else the output says no threshold (a measured no).

## Boundaries & Constraints

**Always:** no path of `evals/ci.py`'s `LIVE_PATHS` changes (`git diff --name-only origin/main...HEAD | python -m evals.ci gate` prints `false`); new `evals/` files are named in `tests/test_ci_gate.py`'s not-live lists; the output never holds a question, a vector or a key (a pair's id, published text, may be named); the run's Voyage spend is estimated first, bounded by `--max-spend-eur` and printed.

**Never:** serving or storing a semantic hit; a vector store; production's Redis or database written; a Claude call or `REPLAY_ANTHROPIC_API_KEY` needed in `--semantic`; a client name or a `CONFIDENTIAL_TERMS` value in the pairs; marking the PR ready, merging or deploying.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Happy path | stored first questions, pairs | per-threshold table, pair figures per language, proposal | N/A |
| Repeated text | same question twice, a text in two pairs | embedded once (embedding cache hit) | N/A |
| No different pair below 1 | a different pair at similarity 1.0 | "no threshold" | exits 0 |
| No hit beyond exact | proposal gives only exact hits | "no threshold: no hit beyond the exact cache" | exits 0 |
| No Voyage key | `VOYAGE_API_KEY` empty | refused before any call | CommandError |
| Spend above limit | estimate > `--max-spend-eur` | refused before any call | CommandError |
| Bad pairs file | duplicate id, unknown label, a == b | load fails listing every problem | offline test |

</frozen-after-approval>

## Code Map

- `evals/replay.py` -- `Selection`, `StoredTurn`, `read_stored`, `SimulatedCache`, `SimulatedClock`, `eur`, `spend`; reuse, extend docstring only.
- `evals/management/commands/replay_conversations.py` -- add `--semantic`; its own preflight (Voyage key only) and estimate.
- `assistant/persistence/embedding_cache.py` -- `EmbeddingCache.lookup/store` (read-only use; live path).
- `assistant/persistence/cache_store.py` -- `CacheStore`, `Breaker`, `EMBEDDING_PREFIX` (read-only use).
- `assistant/persistence/voyage_embeddings.py` -- `VoyageEmbeddings.embed_queries` (batched, one `Usage`).
- `assistant/core/answer_cache.py` -- `normalise` (exact repeats); `assistant/core/memory.asks_to_be_remembered`.
- `evals/budget.py` -- `RunBudget`, `estimate_eur`, `EMBEDDING` (live path: use, never edit).
- `tests/test_replay.py`, `tests/fakes.FakeEmbeddings` -- the fixtures to follow.
- `tests/test_ci_gate.py` -- not-live lists (two places).

## Tasks & Acceptance

**Execution:**
- [x] `evals/semantic_pairs.yaml` -- header documenting the schema; >= 10 pairs per language, both labels in each, close-wording different-meaning pairs from the published cases.
- [x] `evals/semantic.py` -- `load_pairs` (schema, all problems at once), `first_questions`, `embed` through the cache, `cosine`, `simulate`, `pair_figures`, `propose`, `sections`.
- [x] `evals/management/commands/replay_conversations.py` -- `--semantic` mode.
- [x] `tests/test_semantic.py` -- schema of the real file and of broken ones, simulation, rule, command (no text printed, no Claude call, refusals).
- [x] `tests/test_ci_gate.py` -- name `evals/semantic.py` and `evals/semantic_pairs.yaml` as not live.
- [x] `docs/runbook.md`, `docs/journal.md`, sprint-status -- runbook section, learnings, status `review`.

**Acceptance Criteria:**
- Given the pairs file, when the offline tier runs, then its schema is enforced and no confidential term is in it.
- Given `--semantic`, when it runs, then only Voyage is called, nothing is written outside memory, and the output holds counts and figures only.

## Implementation Notes

- Implemented in this session (the context was already loaded); the per-language pair figures live in `sections`, not a `pair_figures` function.
- `evals/replay.py` docstring only: 22.3 reads the selection's first questions instead of `on_turn`.
- After review: `simulate` puts the exact cache in front (a normalised repeat always hits) and counts `exact` against the exact cache simulated alone (`exact_hits`); paths compare `None` as `''`; a proposal of 1.000 or more is a no; spend titled for the instance's Voyage key; failed reads printed; per-language same-pair hits and per-language `just_above`; pairs file errors are a CommandError; estimate shows left-out rules; four more different-meaning pairs per language (negation, year, Clio/Nestor, freelance/full-time); docs say the would-be hits are an upper bound and cross-language closeness is not measured.

## Spec Change Log

## Review Triage Log

| Finding | Verdict | Evidence / route |
|---|---|---|
| Hit stores nothing untested (chained paraphrases) | medium | No test separated it; patch: test added |
| Per-language pair figures and wrong hits unasserted | medium | Only titles asserted; patch: command test asserts them |
| Spend and `--limit` unobserved | medium | Fake ignored limit; patch: asserted |
| EmbeddingError path untested | low | patch: test added |
| Exact counted against semantic entries, not the exact cache alone | high | Q2 semantic hit, Q3 = Q2 counted beyond exact; patch: `exact_hits` |
| Key looser than the answer key (title, memory, model, versions) | medium | Not stored or changed; patch: documented as upper bound |
| `None` vs `''` path | low | key uses `or ''`; patch |
| Every miss becomes an entry, even unstorable | medium | reason not in StoredTurn; patch: documented as upper bound |
| No cross-language pairs | low | patch: header and docstring say not measured |
| Missing one-word traps (negation, year, Clio, freelance) | low | patch: pairs added |
| Command test tied to published pair count | medium | `2[0-9]`; patch: fixed pair set |
| Failed lookup outcome untested and unprinted | low | patch: test and output line |
| Empty conversation IndexError | false | `select` never yields a conversation without turns |
| Estimate lacks left-out rules; bound label | low | patch |
| No per-language same recall / proposal | low | patch |
| Journal "January" context; story 23.2 not in backlog | low / false | patch wording; 23.2 is in sprint-status |
| Pairs file error is a traceback | low | patch: CommandError |
| Non-string keys TypeError | low | patch: `map(str, ...)` |
| Tokens may exceed characters | low | rejected: characters bound Voyage's tokens for these texts; budget checked once more before the call |
| Earlier batches' spend unreported on a later failure | low | rejected: in `VoyageEmbeddings` (live path), a fraction of a cent |
| Threshold rounds to 1.000 | medium | patch: `>= 1` is a no |
| Spec names `pair_figures` | low | noted in Implementation Notes |
| Spend titled "evaluation workspace" | low | patch: own title |

## Verification

**Commands:**
- `python -m pytest tests/test_semantic.py tests/test_replay.py tests/test_ci_gate.py -q` -- pass
- `ruff check . && ruff format --check .` -- clean
- `git diff --name-only origin/main...HEAD | python -m evals.ci gate` -- prints `false`
