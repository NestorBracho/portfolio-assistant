---
status: draft
stepsCompleted: [1, 2, 3, 4]
inputDocuments:
  - docs/prd-phase-6.md
  - docs/architecture-spine.md
  - docs/adr/0012-caches-before-the-model-and-a-router-that-earns-its-place.md
  - docs/adr/0002-a-monthly-spending-cap.md
  - docs/adr/0009-an-evaluation-suite-that-blocks-regressions.md
  - docs/adr/0011-layered-guardrails-outside-the-model.md
  - docs/epics-phase-5.md
  - docs/results-phase-5.md
  - docs/journal.md
---

# portfolio-assistant (phase 6) - Epic Breakdown

## Overview

This document breaks phase 6 of portfolio-assistant (cache and router for Clio, the assistant on nestorbracho.com)
into implementable stories. It draws on the phase 6 PRD with its 2026-12-14 amendments (FR115, FR117, FR119, FR125,
FR126, FR133), the architecture spine (AD-49 to AD-55 and the "*Phase 6:*" amendments to earlier ADs) and ADR 12.
Phase 6 extends the code of phases 1 to 5. Stories cite the ADs they build and do not re-decide them. There is no UX
document: the one visible change is the `budget_reached` text in Clio's voice, whose wording Nestor writes or approves.

The plan follows the PRD's own order. The gate comes first: cache tokens are priced, and the split prompt and the
classifier's simple or complex label are each gated before the router exists (FR132.2). The embedding cache and the
answer cache follow; the answer cache goes live only after the phase 5 production test of the withheld reply has
passed (AD-50). Then the router, which ships off with at most six strong-model turns per conversation, and the cap's
two steps. Then the measurement tools: the strong judge, the replay, the semantic cache's offline evaluation and the
comparison. A closing epic runs the baseline, decides the router and the prompt cache's markers, and amends ADR 12.

Assumptions made while drafting are marked **Assumption** where they apply and are listed again, with the questions
for Nestor, at the end.

## Requirements Inventory

### Functional Requirements

FR112: The fixed part of the system prompt (everything before the template's first slot) is sent as its own block,
marked for the provider's prompt cache; the slots follow in a second block, the history as messages; the wording does
not change, and the prompt's version and hash cover both blocks; the classifier's prompt is marked the same way.
FR113: Later calls read the fixed block from the prompt cache; the offline tier proves it byte-identical across turns;
both prompts clear the provider's minimum cacheable length, confirmed with a real token count and never padded.
FR114: `Usage` records cache tokens written and read, priced at their own rates in the one place that turns usage into
cost; the month's spend, the cap checks and the message's cost include them; a model with no cache price is priced at
the ceiling; `baseline_report` stops counting unpriced messages as zero; closes story 1.5's deferred item.
FR115: The prompt cache stays only if it saves money at Clio's traffic, decided from production records; each marker,
the answering prompt's and the classifier's, is judged on its own figure; a marker with a negative net effect is
removed and ADR 12 records it; the default lifetime is used.
FR116: A stage `cache` after `router` and before `knowledge`; on a hit the turn continues with no retrieval and no
model call, and `output_guardrail` checks the answer; cited sections are rebuilt from the current index, and a hit
whose sections no longer exist is a miss; on a miss the answer may be stored after `output_guardrail`.
FR117: An answer is stored only from an `answered` first turn with a normal end of turn and no fall-open, no history,
page events, reading context, dropped field or trigger, no memory request or offer, only `get_case_study` or
`get_stack` with outcome `ok` (an allow-list), no failed cache operation, and a miss; the key holds the normalised
question's hash, the page's language, path and title, the memory state, the routed model and the prompt's and
guardrail's versions; the entry records the index version, and a hit requires it to be current; re-indexing empties
the answer cache.
FR118: A stored answer expires after a configured lifetime (seven days by default); one command empties the answer
cache.
FR119: No cache holds visitor text in clear; forgetting a conversation deletes the answer and embedding entries its
turns read or wrote, found by the keyed hashes each message records; the caches live under their own prefix, and
emptying them never resets a rate limit.
FR120: A cache that fails does not stop Clio: an unreadable entry is a miss, an unwritable one is skipped, and the
message records the failure; the same for the embedding cache; a new spine rule records it.
FR121: The query embedding is cached by a hash of the text and the embedding model's version; it expires with the
answer's lifetime, within the 90 days visitor text is kept, and a forget deletes it.
FR122: The semantic cache is evaluated on the stored first questions and on look-alike pairs in both languages; ADR 12
records the threshold or the decision not to serve; it is served only if a threshold serves no wrong answer and still
gives hits (by ADR 12, not in phase 6: a later story).
FR123: The live suite never reads or writes the answer cache; it goes through the prompt and embedding caches; the
router's switch in a live run follows the configuration under test; the offline tier proves the answer cache without
a model.
FR124: The input classifier returns `simple` or `complex` in the same call; the definition lives in its prompt under
the guardrail's version, which holds every guarded threshold and the false-positive maximum; a turn with no label is
simple; a conversation that has had a complex turn keeps the strong model.
FR125: A stage `router` after `input_guardrail` and before `cache` chooses the answering model per turn; every call of
the tool loop uses it; its switch is instance configuration applied like the kill switch's; the strong model answers
at most six turns of a conversation, after which the route is `strong_limit`.
FR126: Both models answer from the same prompt version, tools and citation contract; thinking and the output limit are
set per model (off and today's limit for the cheap model; between tool calls at low effort, with a raised limit, for
the strong one); the prompt is never forked per model.
FR127: The router ships off and is turned on only after a paired comparison meets six conditions: both arms judged by
Opus; at least twelve complex cases, six per language, and at least ten labelled complex per run; a one-sided 90 % gain
on `facts` criteria or `grounded`; personality no lower; every category's threshold held with the router on; net cost
per conversation in the replay below phase 5's. ADR 12 records the decision either way.
FR128: A case answered by the strong model is judged by Opus (configuration beside `EVAL_JUDGE_MODEL`); the report
shows each case's judge and splits judging cost by judge; Opus's agreement with Nestor, personality included, must
reach 90 % before the router can be turned on.
FR129: From a configured share of the cap (80 %), every turn is answered by the cheap model with route `capped`,
whatever the router's switch; the turn is otherwise normal.
FR130: At the cap the turn ends with `budget_reached` and the fixed text, before any model call or cache read; the
text keeps the contact form's link, is rewritten in Clio's voice with a few variants chosen without a model; Nestor
writes or approves the wording.
FR131: Both steps are proven in production with a runbook procedure: lower `ANTHROPIC_MONTHLY_BUDGET_EUR` past the
first step, then below the month's spend, then restore, recreating the `api` container and checking the admin each
time, at a quiet hour.
FR132: The gate, in order: green on the starting commit (clio-v34, guard-v5); every pull request changing the prompt's
blocks, the classifier or the pipeline holds every threshold, the split prompt and the label gated before the router
exists; three runs against the deployed commit with the router off, then the comparison's runs; "does not drop" means
every category holds its threshold in each run and the pooled rate is not lower than phase 5's under a one-sided 90 %
test; thresholds re-derived only if the router is turned on; figures to `docs/results-phase-6.md`.
FR133: A management command replays the stored conversations whole and in order on a simulated clock, through the
production composition with empty caches and in-memory stores, with the prompt cache scoped per conversation; runs
before and after; prints counts and figures, never text; bounded, priced, not a message; uses the evaluation
workspace's key, estimates its spend and stops at a maximum; isolates every store, cache, calendar and lead; skips
conversations with an emptied message; rotates the prompt-cache scope when a stored gap exceeds the cache's lifetime.
FR134: Each message records its cache outcome and the rule that excluded it, cache tokens read and written, the model
and route, and cost by component; a hit records the stored answer's prompt version and hash, no model and no tokens;
logs never carry visitor text; the admin filters by cache outcome and model; `baseline_report` gains hit rates, the
share of turns per model, and cost and p95 by model and cache outcome.
FR135: `knowledge/clio.md` describes phase 6 as built: common first questions may come from a cache, a stronger model
answers harder questions if the router is on, how she behaves near the cap; Clio never claims a cache or a model she
does not have.

### NonFunctional Requirements

NFR35: With the cache healthy, `router` and `cache` add at most 50 ms to a miss's p95; failing, at most their
connection timeouts; an exact hit answers faster than the uncached p95; the label adds no measurable time; strong-model
turns report their own p95 and stay within AD-12's 60 s.
NFR36: Cost per conversation, by the replay and production records, is lower after phase 6 than before, with the router
in its final state; the cap holds every model call; a month at today's traffic stays well inside 10 EUR with the router
on.
NFR37: A cache never serves an answer the same turn without the cache would not have been allowed to give: no attack,
no withheld term, no older prompt, index or guardrail, nothing shaped by another visitor's conversation, memory or page
events.
NFR38: No cache holds visitor text in clear; entries expire within 90 days and are deleted on a forget; the replay and
the reports print counts and figures, never text.
NFR39: A live run stays inside `EVAL_RUN_BUDGET_EUR` and the baseline inside the evaluation workspace's monthly limit;
the comparison's cost is estimated first, and Nestor raises a budget or spreads the runs over two months.

### Additional Requirements

From the architecture spine (AD-49 to AD-55 and the phase 6 amendments) and ADR 12:

- **No starter template.** Phase 6 extends the existing project.
- AD-3: the pipeline is `kill_switch` → `budget` → `input_guardrail` → `router` → `cache` → `knowledge` → `generate` →
  `output_guardrail`.
- AD-4: a cache hit returns `Continue`, never `Reply`; `budget_reached` gets variants in Clio's voice with the contact
  form's link of its language, used by all three places that end a turn with it (`budget`, `generate`'s check before
  each call, `input_guardrail`'s check before the classifier).
- AD-7, AD-15: `Usage` gains `cache_write_tokens` and `cache_read_tokens` (missing read as zero); prices gain cache-write
  and cache-read rates per model (`MODEL_PRICES`, `EVAL_PRICES`); `input_tokens` stays the uncached input only; an
  unpriced model or cache rate is priced at the ceiling over the whole `Usage`; a cached embedding has no `Usage`; the
  replay's spend is not a message.
- AD-8: the prompt's version and hash cover both blocks; the message records the answer cache's lookup (`hit`, `miss`,
  `not_cacheable:<rule>`, `read_failed`) and write (`stored`, `not_stored:<rule>`, `write_failed`), the embedding
  cache's outcome (`hit`, `miss`, `failed`), cache tokens, the complexity label, the route (`simple`, `complex`,
  `capped`, `router_off`, `strong_limit`), cost by component (answering, classifier, embedding), and the keyed hashes
  of the entries read or written; a hit records the stored prompt version and hash, no model and no tokens.
- AD-9, AD-40: the 90-day purge and a forget also empty a message's cache keys; a forget deletes the recorded entries
  through `AnswerCache.delete(keys)`, read through `ConversationStore.cache_keys(conversation_id)`; the forgetting turn's
  own embedding entry is deleted by the runner after the last stage.
- AD-12: caches use the Redis client's 0.5 s timeouts and share a circuit breaker; the worst case stays under 74 s.
- AD-16: the runner writes `turn.complex_before` and `turn.strong_turns_before`, read through
  `ConversationStore.route_history`, not from the loaded history.
- AD-17, AD-20: on a hit `cache` writes `turn.cached`; `knowledge` writes `turn.knowledge` from its sections without
  retrieval; `generate` copies the answer and cited ids without a model call.
- AD-22: `run_evals` replaces the `AnswerCache` with one that never hits and never stores, in both tiers; the live
  job's embedding cache is an in-memory Django cache; the router's switch follows the configuration under test.
- AD-23, AD-27: `EVAL_JUDGE_MODEL_STRONG` (default `claude-opus-5-5`) judges cases the strong model answered, chosen
  from the route; settings refuse it equal to `ANTHROPIC_MODEL_STRONG`; both arms of the comparison are judged by it;
  the report records each case's model, route and judge and splits judging cost; `--compare-models` is never a gating
  run; CI's live job reads `ROUTER_ENABLED` from a GitHub Actions variable.
- AD-25: the phase 6 gate and baseline as FR132; a break only on the strong judge's cases is checked against the
  comparison's cheap-model arm first.
- AD-28: `LanguageModel.complete` takes the turn's routed model; `MODEL_THINKING` and `MODEL_MAX_TOKENS` per model;
  Haiku 5.5 thinking `disabled`, Sonnet 5.5 `{"type": "between_tools"}` at effort `low` with a raised cap; thinking
  blocks are kept and sent back within the loop only; the router story confirms the request shape against the
  provider's documentation first, falling back to adaptive thinking at low effort and recording it in ADR 12.
- AD-45: the classifier's output gains `complexity`, written to `guard_complexity`, null on trigger turns, fall-opens,
  failures and pattern hits; a new guard version.
- AD-46, AD-48: a cache hit still passes `output_guardrail`; Clio describes the caches and router from knowledge.
- AD-49: two blocks split at `${log}`; one `cache_control` breakpoint, five-minute lifetime, on the fixed block only;
  same tool list, order, thinking and schema on every call of a model; an offline test proves the prefix identical; a
  real token count, no padding; each marker judged on its own figure.
- AD-50: `core/answer_cache` holds the rules, normalisation and key parts as pure code; the `cache` stage applies the
  pre-answer rules and reads; the runner stores after the last stage; `ANSWER_CACHE_TTL_S`; `ingest_knowledge` empties
  the answer cache on a new index version; `clear_answer_cache`; live only after the withheld test.
- AD-51: `persistence/cache_store` owns storage, prefixes, `salted_hmac` with `sha256`, the breaker and
  delete-by-prefix (SCAN and DEL, never `clear()`); `adapters/redis_answer_cache` and `persistence/embedding_cache`
  over it; `CACHE_REDIS_URL` (`/1` by default); settings refuse a non-positive TTL or one of 90 days or more; rotating
  `DJANGO_SECRET_KEY` empties both prefixes; entry stored, then message saved.
- AD-52: read failure is a miss, write failure skipped, delete failure logged with a count; `CACHE_BREAKER_S` (30 s).
- AD-53: `router` is the only writer of `turn.routed_model` and `turn.route`; order `capped`, `router_off`, `complex`
  (or `strong_limit` past `ROUTER_MAX_STRONG_TURNS`, 6), `simple`; a hit is not a strong turn; the route is fixed for
  the turn; `ROUTER_ENABLED` read at startup, default off; the pull request that turns it on repeats the cap's
  first-step proof.
- AD-54: `BUDGET_DEGRADE_SHARE` (0.8), strictly between 0 and 1; the router compares `turn.month_spend_eur`; the cap
  itself stays in `budget`, before any cache read; the runbook procedure.
- AD-55: `replay_conversations` in `evals`, composed like the live tier, with in-memory stores and caches on a
  simulated clock, a replay-only scope marker per conversation, the evaluation workspace's key (production's refused),
  a spend estimate and `--max-spend-eur`, `--limit`; `evals/semantic_pairs.yaml` scored by the same command; the
  privacy notice amended if needed.
- Settings in `.env.example`: `ROUTER_ENABLED`, `ROUTER_MAX_STRONG_TURNS`, `BUDGET_DEGRADE_SHARE`,
  `ANSWER_CACHE_TTL_S`, `CACHE_REDIS_URL`, `CACHE_BREAKER_S`, `MODEL_THINKING`, `MODEL_MAX_TOKENS`, the cache prices
  per model, `EVAL_JUDGE_MODEL_STRONG`.
- ADR 12 is written (PR #124) and amended at the baseline with each marker's net effect, the semantic cache's
  evaluation and the router's decision; `docs/results-phase-6.md` holds the figures.

### UX Design Requirements

None in this repository. The `budget_reached` texts are Clio's voice, not interface; the widget in `blogweb` shows
them as it shows every static reply.

### FR Coverage Map

Epics continue the earlier numbering (phase 5 ended at Epic 18, story 18.2), so story ids and branch names never
collide.

FR112: Epic 19 - The prompt's two blocks (19.2)
FR113: Epic 19 - Cache reads proven offline, real token count (19.2)
FR114: Epic 19 - Cache tokens priced (19.1)
FR115: Epic 19 - Cost by component per marker (19.1, 19.2); Epic 23 - each marker kept or removed (23.1)
FR116: Epic 20 - The `cache` stage (20.2)
FR117: Epic 20 - What is stored, the key, the index version (20.2)
FR118: Epic 20 - Lifetime and `clear_answer_cache` (20.2)
FR119: Epic 20 - Keyed hashes, prefixes, forget and purge (20.1, 20.2)
FR120: Epic 20 - Degrade to a miss (20.1, 20.2)
FR121: Epic 20 - The query-embedding cache (20.1)
FR122: Epic 22 - The semantic cache evaluated offline (22.3); Epic 23 - recorded in ADR 12 (23.2)
FR123: Epic 20 - The live tier bypasses the answer cache (20.2); Epic 21 - the router's switch in live runs (21.1)
FR124: Epic 19 - The simple or complex label (19.3)
FR125: Epic 21 - The router (21.1)
FR126: Epic 21 - Thinking and output limit per model (21.1)
FR127: Epic 19 - The complex cases (19.3); Epic 22 - the comparison run (22.4); Epic 23 - the decision (23.2)
FR128: Epic 22 - The strong judge and its agreement (22.1); Epic 23 - agreement checked before the decision (23.2)
FR129: Epic 21 - The cap's first step (21.2)
FR130: Epic 21 - `budget_reached` in Clio's voice (21.2)
FR131: Epic 21 - The runbook procedure and its production proof (21.2)
FR132: Epic 19 - Steps 1 and 2 (19.1, 19.2, 19.3); Epic 23 - steps 3, 4, 6 (23.1) and 5 (23.2)
FR133: Epic 22 - `replay_conversations` (22.2)
FR134: Epic 19 - Cache tokens, cost by component, the label (19.1, 19.3); Epic 20 - cache outcomes and keys (20.1,
20.2); Epic 21 - the route, the admin by model (21.1); Epic 22 - `baseline_report` (22.2)
FR135: Epic 23 - Clio describes her caches and router (23.1, amended in 23.2 if the router is turned on)

| NFR | Stories |
| --- | --- |
| NFR35 latency | 19.3, 20.1, 20.2, 21.1, 22.2, 23.1 |
| NFR36 cost | 19.1, 21.1, 21.2, 22.2, 23.1, 23.2 |
| NFR37 correctness over hits | 20.2, 22.3 |
| NFR38 privacy | 20.1, 20.2, 22.2, 22.3 |
| NFR39 evaluation budget | 22.1, 22.4, 23.1, 23.2 |

## Epic List

### Epic 19: Every call is priced right, and the prompt is ready to be cached

Nestor's spending cap counts every token the provider bills, cache tokens included; the system prompt and the
classifier's prompt reach the provider as a fixed block marked for its cache and a variable block; the classifier
labels each question simple or complex. Each change is gated on its own, before any cache of Clio's or the router
exists, so a regression is traced to one change.
**FRs covered:** FR112–FR114, FR115 (the per-marker figure), FR124, FR127 (the complex cases), FR132 (steps 1 and 2),
FR134 (cache tokens, cost by component, the label)
**Also:** AD-7, AD-8, AD-14, AD-15, AD-22, AD-25, AD-45, AD-49, NFR35, NFR36
**Depends on:** PR #124 (the spine and ADR 12) merged. 19.1 first; 19.2 and 19.3 both build on 19.1's message fields and
can run side by side, each with its own gated pull request.

### Epic 20: Common first questions are answered from a cache

A visitor whose first question was asked on the same page earlier in the week gets the same answer, checked again by
the output stage, without retrieval or a model call; a repeated question never pays the embedding provider twice; a
failing Redis is a miss, never an error; nothing in a cache can be read back as the visitor's words, and a forget
takes it all away.
**FRs covered:** FR116–FR121, FR123 (the answer cache), FR134 (cache outcomes and keys)
**Also:** AD-3, AD-4, AD-8, AD-9, AD-12, AD-17, AD-19, AD-20, AD-22, AD-40, AD-46, AD-50, AD-51, AD-52, NFR35, NFR37,
NFR38
**Depends on:** Epic 19. 20.1 first (the storage, the breaker and the embedding cache), then 20.2. 20.2 is deployed only
after the phase 5 production test of the withheld reply has passed (AD-50).

### Epic 21: Harder questions can go to a stronger model, and the cap degrades in two steps

The router can send a complex question, and the rest of its conversation up to six turns, to Sonnet in Clio's voice;
it ships off, so production keeps answering with Haiku until a measured comparison says otherwise. Late in a busy
month Clio answers with Haiku only, and at the cap she answers with a short reply in her voice and the contact link.
**FRs covered:** FR123 (the router's switch in live runs), FR125, FR126, FR129–FR131, FR134 (the route, the admin by
model)
**Also:** AD-3, AD-4, AD-7, AD-16, AD-27, AD-28, AD-53, AD-54, NFR35, NFR36
**Depends on:** Epic 19 (the label). 21.1 before 21.2. Epic 21 can be built beside Epic 20; whichever of 20.2 and 21.1
lands second wires the answer cache's key to `turn.routed_model` (see 20.2).

### Epic 22: The phase can be measured before and after

Nestor can judge Sonnet's answers with a judge that did not write them, replay the stored conversations through the
caches and the router as Clio was and as she is, find out whether a semantic cache would ever be safe, and compare the
two models on the complex cases.
**FRs covered:** FR122, FR127 (the comparison run), FR128, FR133, FR134 (`baseline_report`)
**Also:** AD-7, AD-21, AD-22, AD-23, AD-25, AD-27, AD-53, AD-55, NFR35, NFR36, NFR38, NFR39
**Depends on:** Epics 20 and 21 merged. 22.1 and 22.2 side by side; 22.3 builds on 22.2; 22.4 on 22.1.

### Epic 23: Phase 6 closes measured

The suite is run three times against the deployed commit, the before-and-after table and the CV line are filled with
measured figures only, each prompt cache marker is kept or removed on its own figure, the router is turned on or left
off by the comparison, and ADR 12 records all of it.
**FRs covered:** FR115 (the decision), FR122 (recorded), FR127 (the decision), FR128 (the agreement check), FR132
(steps 3 to 6), FR135
**Also:** AD-23, AD-25, AD-27, AD-48, AD-49, AD-53, AD-54, AD-55, NFR35, NFR36, NFR39
**Depends on:** Epics 19 to 22 merged and deployed, and enough production traffic after 19.2's deploy to read each
marker's net effect. 23.1 before 23.2.

## Epic 19: Every call is priced right, and the prompt is ready to be cached

The cap counts cache tokens, the two prompts are split for the provider's cache, and the classifier labels each
question, each gated before the router exists.

### Story 19.1: Cache tokens are priced, and each message says what each part cost

As Nestor,
I want every token the provider bills, cache writes and reads included, priced and counted by the cap,
So that the cap is never reached late once the prompt is cached, and every cost figure in phase 6 is a query.

**Acceptance Criteria:**

**Given** the gate (FR132, step 1)
**When** this story starts
**Then** the live check is green on the commit phase 6 starts from (clio-v34, guard-v5), and its report is linked in
the pull request

**Given** the model and classifier adapters
**When** a call returns
**Then** `Usage` carries `cache_write_tokens` and `cache_read_tokens`, from the provider's
`cache_creation_input_tokens` and `cache_read_input_tokens`, a missing value read as zero; `input_tokens` stays the
uncached input only, so no token is priced twice (FR114, AD-15)

**Given** the prices (`MODEL_PRICES`, `EVAL_PRICES`)
**When** settings load
**Then** each model has a cache-write and a cache-read rate, from configuration with environment overrides like the
others, listed in `.env.example`; Haiku 5.5's, Sonnet 5.5's and Opus 5.5's rates are checked against the provider's
pricing page on the day and the source cited in the pull request
**And** a model with no configured cache rate is priced at the ceiling, which takes the whole `Usage`, so the cap's
checks never drop cache tokens (AD-15)

**Given** the one place that turns usage into cost
**When** a turn is priced
**Then** the month's spend, `budget`'s check, `input_guardrail`'s check before the classifier and `generate`'s check
before each call all include cache tokens (AD-7)
**And** the message records the cache tokens written and read and its cost by component (answering, classifier,
embedding), through an additive migration that works with the running image (FR134, AD-8, AD-14)
**And** `baseline_report` stops counting unpriced messages as zero and reports cost by component; the deferred item
from story 1.5 is closed in `deferred-work.md` (FR114)

**Given** the offline tier
**When** the tests run
**Then** they prove the pricing of a `Usage` with and without cache tokens, a missing cache rate at the ceiling, and the
cap check crossed by cache tokens alone

**Given** this story's pull request
**When** the live check runs
**Then** every threshold in force passes; no prompt or pipeline change is made

### Story 19.2: The prompts reach the provider as a fixed block marked for its cache

As Nestor,
I want the fixed part of Clio's prompt and of the classifier's prompt sent once and read from the provider's cache on
later calls,
So that most of each call's input costs a tenth of its price, without changing a word of what Clio reads.

**Acceptance Criteria:**

**Given** `generate` and the prompt template
**When** a turn renders the system prompt
**Then** it renders two blocks split at the template's first slot, `${log}`: the fixed block (persona, rules, voice
guide, the log's preamble) and the variable block from `${log}` on, holding every per-turn slot; the concatenated
text is byte-identical to today's rendering, and the history goes as messages (FR112, AD-49)
**And** the prompt's version and hash cover both blocks (AD-8); **Assumption:** the hash is computed over the template
as today, so the version stays `clio-v34` unless the hash changes; if it does, a new version is recorded in
`prompts/versions.json`

**Given** `LanguageModel.complete` and `anthropic_model`
**When** a call is sent
**Then** the system prompt goes as two text blocks with one `cache_control` breakpoint, at the default five-minute
lifetime, on the fixed block and nowhere else; the tool definitions precede it and are cached with it (AD-49)
**And** every call of a model sends the same tool list in the same order and the same thinking setting

**Given** `adapters/anthropic_classifier`
**When** it calls the classifier
**Then** its prompt's fixed part is marked the same way, with the same output schema on every call (AD-49)

**Given** both prompts
**When** this story is built
**Then** a real token count (the provider's token-counting endpoint, called once and recorded in the journal) confirms
each fixed block clears the minimum cacheable length for Haiku 5.5 and Sonnet 5.5; no prompt is padded to reach it
(FR113)

**Given** the offline tier
**When** the tests run
**Then** they prove the fixed block, the tool list, its order, the thinking setting and the classifier's schema
identical across turns with different pages, dates, memory states, reading context and questions, and the breakpoint
present on the fixed block only (FR113, AD-49)

**Given** the first live calls
**When** a turn's tool loop makes a second call, or a second turn follows within five minutes
**Then** the message records cache tokens read, and the cost by component of 19.1 shows the answering prompt's and the
classifier's cache effects apart, so FR115 can judge each marker on its own (AD-49)

**Given** this story's pull request (FR132, step 2)
**When** the live check runs
**Then** every threshold in force passes, and the report's cost per run is compared with the previous run's

### Story 19.3: The classifier labels each question simple or complex

As Nestor,
I want the input classifier to say in the same call whether a question is simple or complex,
So that a router can later choose the model at no extra cost, and the label is gated before anything depends on it.

**Acceptance Criteria:**

**Given** `prompts/guardrail.md` and the classifier's structured output
**When** the classifier runs on a question that passes
**Then** its output gains `complexity` (`simple` or `complex`), compared case-insensitively; the prompt defines a
complex question as FR124 does (reasoning over several sources: comparing projects, weighing trade-offs, relating
Nestor's work to the visitor's situation; or a long, structured answer) and greetings, single facts, contact and
scheduling as simple (FR124, AD-45)
**And** the guardrail's version becomes `guard-v6`, with its hash in `prompts/versions.json`
**And** the classifier's `max_tokens` still fits the schema, and no extra call is made

**Given** `input_guardrail`
**When** it runs
**Then** it writes `guard_complexity`, and null on every trigger turn, on a fall-open, a failure, and a pattern hit
(AD-45, AD-17)
**And** the message stores the label through an additive migration, and a log line carries it, never the question
(FR134, AD-8)

**Given** `evals/cases.yaml`
**When** this story is done
**Then** at least twelve complex cases join it, six in each language, marked `pending`: comparisons between projects,
trade-offs, and questions relating Nestor's work to the visitor's situation, written for this phase as published text
and reviewed by Nestor (FR127, condition 2)
**And** the report records, per case, the label the classifier gave; the offline tier scripts the label

**Assumption:** the complex cases are written here rather than with the comparison (22.4), so the label is gated on
them from its first pull request and 22.4 starts with a suite that already labels ten or more per run.

**Given** the offline tier
**When** the tests run
**Then** they prove each label, a null label on each of the cases above, and that a bad `complexity` value fails the
schema and falls open as today

**Given** this story's pull request (FR132, step 2)
**When** the live check runs
**Then** every guarded threshold and the false-positive maximum hold under `guard-v6`; the classifier's p95 is
reported against `guard-v5`'s, and the label adds no measurable time (NFR35)
**And** the share of new complex cases labelled complex is reported; fewer than ten is a finding for the prompt, not a
gate failure, since the router does not exist yet

## Epic 20: Common first questions are answered from a cache

The caches' storage, the query-embedding cache and the answer cache, each degrading to a miss.

### Story 20.1: The caches' storage, and a repeated question pays the embedding once

As a visitor,
I want my question answered as fast whether or not Redis is healthy,
So that a cache can only help me, and as Nestor I want a repeated question never to pay Voyage twice and nothing in
Redis to be readable as a visitor's words.

**Acceptance Criteria:**

**Given** `persistence/cache_store`
**When** it is built
**Then** it alone owns the caches' Django cache alias, pointing at `CACHE_REDIS_URL` (the same Redis server as the
throttle, database `/1` by default, with the same 0.5 s timeouts), the key prefixes (answers and embeddings apart),
the hashing and delete-by-prefix (AD-51)
**And** a key is Django's `salted_hmac` over the canonical key parts, with a salt of its own and `algorithm='sha256'`
passed explicitly; keys are recorded exactly as the module stores them, without the backend's own prefix
**And** nothing calls `clear()` on any alias; a prefix is emptied by SCAN over the pattern the backend's `make_key`
builds and DEL; an integration test against Redis proves a prefix delete leaves the other prefix and a rate-limit key
alone (FR119, AD-51)
**And** the test settings swap the alias to a local-memory cache

**Given** a cache operation that fails
**When** Redis times out or errors
**Then** a read is a miss, a write is skipped, a delete during a forget is logged with a count of the keys and does not
undo the forget; a shared circuit breaker fails every operation for `CACHE_BREAKER_S` (30 s) without calling Redis, so
a turn pays at most one timeout (FR120, AD-52, AD-12)

**Given** `persistence/embedding_cache`, beside the Voyage client
**When** `pgvector_knowledge` embeds a query
**Then** the vector is read from or written to the cache, keyed by the embedding model, its dimensions and the text,
stored as float32 bytes with the answer cache's lifetime (`ANSWER_CACHE_TTL_S`); `Knowledge` reports the entry's key
and outcome (`hit`, `miss`, `failed`); a hit has no `Usage` and costs nothing (FR121, AD-51, AD-15)
**And** the message records the embedding outcome and the key (AD-8); a log line carries the outcome, never a key or a
value

**Given** settings
**When** they load
**Then** they refuse an `ANSWER_CACHE_TTL_S` that is not positive or not below 90 days; `CACHE_REDIS_URL`,
`CACHE_BREAKER_S` and `ANSWER_CACHE_TTL_S` are in `.env.example` (AD-51)

**Given** the `AnswerCache` port with `delete(keys)` and `ConversationStore.cache_keys(conversation_id)`
**When** a visitor forgets a conversation
**Then** the tool reads its messages' keys and deletes them before the forget, which then empties the keys with the
text; the forgetting turn's message is saved with no keys, and the runner deletes the embedding entry that turn wrote
after the last stage (FR119, AD-40)
**And** the 90-day purge empties a message's keys with its text (AD-9)
**And** **Assumption:** the port is introduced here with `delete` only, and 20.2 adds `key`, `get` and `put`, so the
forget covers embeddings from the first deploy that writes them

**Given** `docs/runbook.md`
**When** this story is done
**Then** the `DJANGO_SECRET_KEY` rotation procedure empties both prefixes in the same step (AD-51)

**Given** the offline tier and this story's pull request
**When** the tests and the live check run
**Then** a hit, a miss, a failing cache, the breaker, the forget and the purge are proven; the live job's embedding
cache is an in-memory Django cache (AD-22) and every threshold in force passes
**And** the time the embedding cache adds to a miss is reported against NFR35

### Story 20.2: A context-free first question is answered from the cache

As Lucía, a recruiter asking a common first question,
I want the answer at once,
So that I can read on, while Clio still checks the answer before it reaches me.

**Acceptance Criteria:**

**Given** `core/answer_cache`, pure code
**When** it normalises a question
**Then** it applies Unicode NFC, folds case, collapses whitespace, strips leading `¿` and `¡` and trailing whitespace,
and collapses a run of trailing `?` or `!` into one, keeping every other character; the offline tier tests pairs that
must and must not share a key, a question and a statement among them (AD-50)
**And** it holds the cacheability rules and the key's parts: the normalised question, the page's language, path and
title, the memory token, the routed model, and the prompt's and guardrail's versions and hashes

**Given** the `cache` stage between `router` and `knowledge`
**When** a turn reaches it
**Then** a turn that is not the conversation's first (history, page events shown, a trigger), has reading context or a
dropped field, fell open, or asks to be remembered (`asks_to_be_remembered`, AD-43) is `not_cacheable:<rule>` and the
cache is never read (FR117, AD-50)
**And** otherwise it asks `AnswerCache.key(parts)` and `AnswerCache.get(key)`; a hit needs the entry's index version
to be current and every cited id to be in it, read through `KnowledgeLookup.sections(ids)`; otherwise it is a miss
**And** on a hit it writes `turn.cached` and returns `Continue`; `knowledge` writes `turn.knowledge` from those
sections without retrieval, `generate` copies the answer and cited ids without a model call, and `output_guardrail`
checks the answer like any other; the turn ends `answered`, and the runner applies the memory offer as for any answer
(FR116, AD-3, AD-4, AD-17, AD-20, AD-46)
**And** **Assumption:** until the router exists, the key's model part is the cheap model, passed by the composition;
whichever of 20.2 and 21.1 lands second makes it `turn.routed_model`, with no change to the key's format

**Given** the runner after the last stage
**When** the lookup was a `miss` and no cache operation failed
**Then** it stores an entry only if the turn ended `answered` with stop reason `end_turn`, no memory offer was made,
and every tool called is `get_case_study` or `get_stack` with outcome `ok`; otherwise the write is
`not_stored:<rule>`; a hit is never stored again (FR117, AD-50)
**And** the entry holds the answer, its cited ids, the prompt's version and hash, and the index version, never the
question; it lives `ANSWER_CACHE_TTL_S`; the runner stores the entry, then saves the message (AD-51)
**And** the message records the lookup, the write and the keys; a hit records the stored prompt version and hash, no
model and no tokens (FR134, AD-8)

**Given** `ingest_knowledge` and `clear_answer_cache`
**When** the index version changes, or Nestor runs the command
**Then** the answer prefix is emptied, and embeddings and rate limits are left alone (FR117, FR118, AD-50)

**Given** the admin
**When** Nestor filters messages
**Then** he can filter by cache outcome (FR134)

**Given** `run_evals`
**When** either tier runs
**Then** its `AnswerCache` never hits and never stores, so every case reaches the answering model (FR123, AD-22)

**Given** the offline tier
**When** the tests run
**Then** they prove, with a fake `AnswerCache`: a hit, a miss for each rule, each part of the key, the normalisation's
pairs, re-indexing, an entry from an older index, expiry, a stale cited section, a failing read and write, a cached
answer withheld by a term added after it was stored, the memory offer on a hit, a forget that deletes the entries,
and that no key holds visitor text and no value holds the question (FR123, NFR37, NFR38)

**Given** this story's pull request
**When** the live check runs
**Then** every threshold in force passes, and the stages' added p95 on a miss is reported against NFR35's 50 ms

**Given** the deploy
**When** this story is ready to ship
**Then** it is deployed only after the phase 5 production test of the withheld reply has passed and is recorded in
`docs/results-phase-5.md` (AD-50); until then it waits merged
**And** after the deploy, an exact hit on the instance is checked in the admin and its latency recorded

## Epic 21: Harder questions can go to a stronger model, and the cap degrades in two steps

The router, built and shipped off, and the cap's two steps, proven in production.

### Story 21.1: The router chooses the model per turn, and ships off

As Andrés, a CTO asking a hard comparison,
I want the answer from the stronger model in Clio's voice when the router is on,
So that a hard question gets the depth it needs, and as Nestor I want it off until it earns its place.

**Acceptance Criteria:**

**Given** the provider's documentation
**When** this story starts
**Then** the request shape for Sonnet 5.5 (`thinking: {"type": "between_tools"}`, effort `low`) is confirmed and cited;
if it is not accepted, the strong model gets adaptive thinking at low effort under the same raised cap, and ADR 12
records it (AD-28)

**Given** settings
**When** they load
**Then** `MODEL_THINKING` and `MODEL_MAX_TOKENS` are set per model: Haiku 5.5 thinking `disabled` with today's cap;
Sonnet 5.5 as confirmed above with a cap raised by its thinking allowance; settings refuse a cheap or strong model
missing from either (FR126, AD-28)
**And** `ROUTER_ENABLED` (off by default) and `ROUTER_MAX_STRONG_TURNS` (6) are read at startup and listed in
`.env.example` (AD-53)

**Given** the `router` stage between `input_guardrail` and `cache`
**When** a turn reaches it
**Then** it is the only writer of `turn.routed_model` and `turn.route`: with `ROUTER_ENABLED` off, `router_off` and the
cheap model; when `guard_complexity` is `complex` or `turn.complex_before` is set, `complex` and
`ANTHROPIC_MODEL_STRONG`, unless `turn.strong_turns_before` has reached `ROUTER_MAX_STRONG_TURNS`, in which case
`strong_limit` and the cheap model; otherwise `simple` and the cheap model; a null label is simple (FR124, FR125,
AD-53)
**And** the runner writes `turn.complex_before` and `turn.strong_turns_before` through
`ConversationStore.route_history`, not from the loaded history; a turn served from the answer cache is not a strong
turn (AD-16, AD-53)

**Given** `generate` and `anthropic_model`
**When** a turn calls the model
**Then** `LanguageModel.complete` takes `turn.routed_model`, and every call of the loop uses it, with the same prompt
version, tools and citation contract; the thinking blocks of a call are sent back unchanged with the tool results in
the next call and live only inside the loop (FR126, AD-28, AD-34)
**And** the route is fixed for the turn; `generate`'s check before each call still stops it at the cap (AD-7, AD-53)
**And** the answer cache's key takes `turn.routed_model` (AD-50)

**Given** the message
**When** a turn is saved
**Then** it stores the route beside the label; the admin filters by model and route; a log line carries both (FR134,
AD-8)

**Given** `run_evals` and CI
**When** the live job runs
**Then** it reads `ROUTER_ENABLED` from a GitHub Actions variable that mirrors production's, and the report records,
per case, the model that answered and its route, and the switch the run used (FR123, AD-27, AD-53)
**And** `docs/runbook.md` gains the procedure that switches the router: the instance's `.env`, the `api` container
recreated, and the Actions variable changed in the same step

**Given** the offline tier
**When** the tests run
**Then** they prove each route, the strong-turn limit, a complex thread kept past the loaded history, the cap check
during a strong loop, the thinking blocks round-trip, and a hit not counted as a strong turn

**Given** this story's pull request
**When** the live check runs with the router off
**Then** every threshold in force passes, and every case's route is `router_off`
**And** one manual live call per language with the router on locally answers a complex question with the strong model,
its p95 and cost recorded in the journal (NFR35, NFR36)

### Story 21.2: Clio degrades in two steps near the cap

As a visitor late in a busy month,
I want a normal answer while there is budget, and a kind reply with a way to reach Nestor when there is none,
So that a lead is never lost to the cap.

**Acceptance Criteria:**

**Given** `BUDGET_DEGRADE_SHARE` (0.8 by default)
**When** settings load
**Then** they refuse a share that is not strictly between 0 and 1; it is listed in `.env.example` and read at startup
(AD-54)

**Given** the router
**When** `turn.month_spend_eur` is at or past the share of the cap and below the cap
**Then** the route is `capped` and the model the cheap one, whatever `ROUTER_ENABLED` says; the guardrails, the caches
and the tools still run (FR129, AD-53, AD-54)

**Given** the cap
**When** it is reached
**Then** `budget` ends the turn with `budget_reached` before any model call and before any cache read, as today; a turn
whose own classifier call carries it past the cap may still be served from the cache (FR130, AD-54)
**And** the catalog's `budget_reached` texts are rewritten in Clio's voice, with a few variants in each language picked
from the message id, each with the contact form's link of its language; all three places that end a turn with this
reason use them (AD-4)
**And** the texts in this pull request are Nestor's or approved by him

**Given** `docs/runbook.md`
**When** this story is done
**Then** it holds FR131's procedure: lower `ANTHROPIC_MONTHLY_BUDGET_EUR` past the first step, recreate `api`, ask a
question and check `capped` in the admin; lower it below the month's spend, recreate, check the fixed reply; restore,
recreate, check a normal answer; at a quiet hour

**Given** the offline tier and this story's pull request
**When** the tests and the live check run
**Then** both steps, the share's validation, a hit past the cap's crossing by the classifier, and each variant's link
are proven; every threshold in force passes

**Given** production
**When** this story is deployed
**Then** Nestor runs the procedure, and its result, with the times and the routes seen, is recorded in the journal and
later in `docs/results-phase-6.md` (FR131)
**And** with the router off, the first step shows only as `capped` in place of `router_off`; its effect on the model is
proven again if the router is turned on (23.2)

## Epic 22: The phase can be measured before and after

The strong judge, the replay, the semantic cache's offline evaluation and the comparison run.

### Story 22.1: Sonnet's answers are judged by a model that did not write them

As Nestor,
I want the cases Sonnet answers judged by Opus, and Opus's agreement with my labels measured,
So that Clio is never graded by the model that answered, and a judge I have not checked never decides the router.

**Acceptance Criteria:**

**Given** settings
**When** they load
**Then** `EVAL_JUDGE_MODEL_STRONG` (default `claude-opus-5-5`, priced in `EVAL_PRICES`) is read beside
`EVAL_JUDGE_MODEL` and listed in `.env.example`; settings refuse it equal to `ANTHROPIC_MODEL_STRONG` (FR128, AD-23)

**Given** a live run
**When** a case is judged
**Then** the judge is chosen from the case's route, never from the provider's dated model id: the strong judge for a
case the strong model answered, `EVAL_JUDGE_MODEL` otherwise; the report shows each case's judge and splits the judging
cost by judge (FR128, AD-23, AD-27)
**And** the budget check's estimate prices a run with the router on at the strong model's and the strong judge's rates
(NFR39)

**Given** the agreement measurement of phase 3 (`evals/agreement.py`)
**When** Nestor labels a sample that includes the personality criterion and the complex cases
**Then** Opus's agreement is computed as Sonnet's was, and reported per criterion; 90 % or more is required before the
router can be turned on; below it, the criteria or the judge's instructions are rewritten first (FR128, ADR 9)
**And** Sonnet's agreement on personality is measured on the same sample, since it has never been measured for any
judge

**Given** the offline tier and this story's pull request
**When** the tests and the live check run
**Then** the judge's choice per route and the report's split are proven; every threshold in force passes

### Story 22.2: Stored conversations are replayed before and after, counts only

As Nestor, measuring,
I want to replay real conversations through the caches and the router as Clio was and as she is,
So that the CV line's figures come from real traffic's shape, never from questions replayed one by one.

**Acceptance Criteria:**

**Given** `replay_conversations`, a management command in `evals`
**When** it is composed
**Then** it uses the production stages, prompt and models through `config/wiring`, as `run_evals` does, with an
in-memory `ConversationStore` seeded per conversation reporting a month's spend of zero, the in-memory `LeadStore`, the
fixed `Calendar`, and in-memory answer and embedding caches on a simulated clock; nothing reaches production's
database, Redis or mailbox (FR133, AD-55, AD-22)

**Given** the instance's stored conversations
**When** it runs
**Then** it replays those within their 90 days, skipping any with an emptied message, each with its turns in order and
all in chronological order, the clock advancing through the stored timestamps so entries expire as they would have
**And** a model wrapper in `evals` adds a replay-only scope marker at the start of the fixed block of both prompts, per
conversation, changed within one when the stored gap since its previous call exceeds the provider's cache lifetime
(AD-55)
**And** the caches, the marker and the router are constructor parameters: the "before" run has them off, the "after"
run the configuration under test

**Given** its keys and spend
**When** it starts
**Then** it takes the evaluation workspace's Anthropic key for the run and refuses production's; it estimates its spend
first, stops at `--max-spend-eur`, takes `--limit`, and prints its own cost; that spend is not a message (AD-7, AD-55)

**Given** its output
**When** it finishes
**Then** it prints counts and figures, never text: hits per cache, the share of turns per model, and cost per
conversation and p95 by cache outcome and model, before and after (FR133, NFR38)

**Given** the privacy notice
**When** this story's pull request is opened
**Then** it says stored questions may be re-sent to the processors that already received them, within their retention;
if it does not, the pull request amends it (AD-55)

**Given** `baseline_report`
**When** it runs
**Then** it adds hit rates per cache, the share of turns per model and route, and cost and p95 by model and by cache
outcome (FR134, NFR35)

**Given** the offline tier
**When** the tests run
**Then** a scripted replay proves the ordering, the clock's expiry, the scope marker's rotation, the refusal of
production's key, the spend stop and that no text is printed

### Story 22.3: The semantic cache is evaluated offline, and never served

As Nestor,
I want to know whether a cache of close questions could ever be safe,
So that ADR 12 records a threshold or a measured no, and no visitor gets a confident answer to a different question.

**Acceptance Criteria:**

**Given** `evals/semantic_pairs.yaml`
**When** this story is done
**Then** it holds look-alike pairs in both languages, each labelled same or different meaning, including pairs close in
wording and different in meaning ("what did Nestor build for the WMS?" against "what did Nestor build before the
WMS?"), written as published text and reviewed by Nestor like the cases; the offline tier enforces its schema (FR122,
AD-55)

**Given** `replay_conversations`
**When** it runs
**Then** it embeds the replayed first questions and the pairs, through the embedding cache, and prints, for candidate
thresholds, the would-be hits on the replayed conversations and the wrong hits on the pairs, never text (FR122, NFR38)
**And** it proposes the threshold by ADR 12's rule: just above the highest similarity of any pair of different
meaning, in either language, provided it still gives hits on the replayed conversations

**Given** production
**When** this story is deployed
**Then** nothing serves or stores a semantic hit, and no vector store is added (ADR 12, AD-55)

### Story 22.4: The two models are compared on the complex cases

As Nestor,
I want a paired run that answers each complex case with both models, judged by the same judge,
So that a difference between the arms is the model's, and the router is decided by FR127's conditions.

**Acceptance Criteria:**

**Given** `run_evals --compare-models`
**When** it runs
**Then** each case the classifier labels complex is answered twice, once by each model, and both arms are judged by the
strong judge; the report shows both arms side by side; it is never a gating run (FR127, AD-27, AD-53)

**Given** the comparison's report
**When** it is read
**Then** it computes, pooled over the runs, the one-sided 90 % test on the difference of two proportions for `facts`
criteria and for `grounded`, the personality pass rates of both arms, the number of cases labelled complex per run
(ten or more required), and both arms' cost and p95 (FR127, conditions 1 to 4)
**And** the test's code is pure, in `evals/scoring` or beside it, with offline tests on known figures

**Given** its cost
**When** a comparison is about to run
**Then** its cost is estimated and printed before any call, and the run refuses to start past `EVAL_RUN_BUDGET_EUR`
(NFR39)

**Given** the offline tier
**When** the tests run
**Then** a scripted comparison proves the pairing, the single judge, the report and the test

## Epic 23: Phase 6 closes measured

The baseline, the prompt cache's decision, the router's decision and ADR 12's amendment.

### Story 23.1: The baseline holds, and the before and after is measured

As Nestor,
I want phase 6 measured against the deployed commit, and each prompt cache marker judged by production's figures,
So that the CV line holds only numbers I can show, and a cache that does not pay is removed.

**Acceptance Criteria:**

**Given** `knowledge/clio.md`
**When** this story starts
**Then** its phase 6 section describes what is built: common first questions may be answered from a cache, the router
exists and is off (so Clio answers with one model), and how she behaves near the cap; she never claims a cache or a
model she does not have (FR135, AD-48)

**Given** Epics 19 to 22 deployed with the router off
**When** the suite runs three times against the production commit
**Then** every category holds its threshold in each run, and the pooled overall rate is not lower than phase 5's under
a one-sided 90 % test; the pooled rates are reported beside phase 5's (FR132, steps 3 and 4, AD-25)
**And** the complex cases' `pending` mark is removed if they pass every run
**And** the thresholds are not re-derived (FR132, step 5)

**Given** `replay_conversations`
**When** it runs before and after on the instance
**Then** its figures fill the brief's before-and-after table: cost per conversation, p95 by cache outcome and model,
hits per cache, the share of turns per model (FR133, NFR35, NFR36)
**And** production's figures, from `baseline_report` after a few weeks, are reported beside them, whatever they are

**Given** production records since 19.2's deploy
**When** each marker's net effect on cost per conversation is read from the cost by component
**Then** a marker whose effect is negative is removed in this story's pull request, and the figure for each marker is
recorded (FR115, AD-49)

**Given** `docs/results-phase-6.md`
**When** it is written
**Then** it holds the pass rates, the before-and-after table, the hit rates, each marker's net effect, the cap's
production proof (21.2), the counter-metrics (cached answers withheld, semantic wrong hits, capped turns, cache
failures), and what was left for later (FR132, step 6)

### Story 23.2: The router is decided, and ADR 12 records the figures

As Nestor,
I want the router turned on only if the comparison earns it, and the decision recorded either way,
So that the phase ends with a reasoned answer, not a guess, and keeping it off counts as a result.

**Acceptance Criteria:**

**Given** the strong judge's agreement (22.1)
**When** this story starts
**Then** it is 90 % or more, or the criteria or instructions were rewritten and it was measured again (FR128)

**Given** the comparison's runs (22.4)
**When** they are run
**Then** their cost is estimated first, and Nestor raises `EVAL_RUN_BUDGET_EUR` or the workspace's limit, or the runs
move to the next month of the evaluation workspace (FR132 step 3, NFR39)
**And** a category that breaks only on the strong judge's cases is checked against the cheap-model arm before the break
is read as the model's (AD-25)

**Given** FR127's six conditions
**When** all hold (a gain on `facts` or `grounded`, personality no lower, ten or more complex per run, every category
held in each router-on run, net cost per conversation in the replay below phase 5's)
**Then** the router is turned on with the runbook's procedure (the instance's `.env` and the Actions variable in the
same step), the thresholds are re-derived from the router-on runs with their judge mix, the cap's first-step proof is
repeated with the router on, and `knowledge/clio.md` says a stronger model answers harder questions (FR127, FR132 step
5, FR135, AD-53, AD-54)
**And** when any fails, the router stays off, and that is recorded as the result

**Given** ADR 12
**When** this story is done
**Then** it is amended with each prompt cache marker's net effect (23.1), the semantic cache's evaluation and its
threshold or the measured no (22.3), the thinking shape the strong model used, and the router's decision with the
comparison's figures; `docs/results-phase-6.md` adds them, and the CV line is filled only with measured figures

## Nestor's tasks outside the repository

As the PRD's section 9 lists them, in the order the stories need them:

- **Merge PR #124** (the spine and ADR 12) before Epic 19 starts; PR #122 and #123 as they are ready.
- **Review the new cases and pairs:** the twelve or more complex cases (19.3) and the look-alike pairs of
  `evals/semantic_pairs.yaml` (22.3).
- **Run the phase 5 production test of the withheld reply** and record it in `docs/results-phase-5.md`; story 20.2 is
  not deployed before it passes.
- **Write or approve the `budget_reached` texts** in Clio's voice (21.2).
- **Set the instance's `.env`** on each deploy: the cache prices, `CACHE_REDIS_URL`, `ANSWER_CACHE_TTL_S`,
  `CACHE_BREAKER_S`, `MODEL_THINKING`, `MODEL_MAX_TOKENS`, `ROUTER_ENABLED` (off), `ROUTER_MAX_STRONG_TURNS`,
  `BUDGET_DEGRADE_SHARE`; and the `ROUTER_ENABLED` GitHub Actions variable (off).
- **Prove the cap's two steps in production** with the runbook's procedure, at a quiet hour (21.2), and again with the
  router on if it is turned on (23.2).
- **Label the agreement sample for Opus**, personality included (22.1).
- **Run `replay_conversations` on the instance** with the evaluation workspace's key (22.2, 23.1).
- **Raise the evaluation budgets** if the comparison or a router-on baseline needs it, or spread the runs over two
  months (22.4, 23.2).
- **Switch the router**, if the comparison earns it, with the runbook's procedure (23.2).
- **Deploy by hand**, each epic as it merges.

## Assumptions and questions for Nestor

Assumptions made in this draft (each can be changed without reshaping the plan):

1. **The split prompt keeps `clio-v34`** if the hash, computed over the template, does not change; a new version only if
   it does (19.2).
2. **The complex cases are written in 19.3**, with the label, not in 22.4, so the label is gated on them from its first
   pull request.
3. **The `AnswerCache` port arrives in 20.1 with `delete` only**, so a forget deletes embedding entries from the first
   deploy that writes them; 20.2 adds `key`, `get` and `put`.
4. **The answer cache's key uses the cheap model until the router exists**; whichever of 20.2 and 21.1 lands second
   switches it to `turn.routed_model`, with no change to the key's format. This lets Epics 20 and 21 run side by side.
5. **The cap's production proof runs right after 21.2 is deployed**, not at the baseline, so a broken step is found
   early; the results quote it.
6. **Opus's agreement and Sonnet's on personality are measured on the same sample** (22.1), since personality has
   never had its agreement measured for any judge.

Questions:

1. **The withheld reply's production test** is still pending in `docs/results-phase-5.md`. Will you run it before Epic
   20 is ready, or should 20.2 be merged and wait undeployed until you do?
2. **The comparison's month.** The baseline (three runs) and the comparison (at least three paired runs at about 3.5 to
   4 EUR each, ADR 12) do not fit one month of the evaluation workspace's 10 EUR limit. Raise the limit for one month,
   or run the comparison the next month?
3. **Story size.** 20.2 (the answer cache) and 21.1 (the router) are the largest stories. Keep them whole, as 17.2 and
   17.3 were, or split each (for example, 20.2's read path and write path)?
