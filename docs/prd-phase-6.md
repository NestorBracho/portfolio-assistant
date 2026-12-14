---
title: "Portfolio assistant — Phase 6 PRD (cache and router)"
status: final
created: 2026-12-13
updated: 2026-12-14
inputs:
  - docs/brief.md (section 2, principles 2 and 4; section 5, "Fase 6 — Caché + router"; section 6, the deliverable and the CV line)
  - docs/prd-phase-5.md (FR93 to FR111, NFR30 to NFR34)
  - docs/prd-clio-character.md (FR72, forgetting a conversation)
  - docs/results-phase-5.md
  - docs/architecture-spine.md (AD-3, AD-4, AD-7, AD-8, AD-12, AD-15, AD-17 to AD-20, AD-22, AD-23, AD-25 to AD-28, AD-37, AD-38, AD-40, AD-43, AD-45 to AD-48; the deferred decisions)
  - docs/adr/0002, 0007, 0008, 0009, 0011
  - docs/runbook.md
  - _bmad-output/implementation-artifacts/deferred-work.md
  - evals/cases.yaml, evals/thresholds.yaml
  - knowledge/clio.md
---

# Portfolio assistant — Phase 6 PRD (cache and router)

## 1. Goal

Phase 6 is the phase the brief's CV line waits for: "cost per conversation down __ %, p95 from __ s to __ s, with a
cache in Redis and routing between models" ([brief, section 6](brief.md#6-entregables-para-el-cv-y-la-marca)). The
line may only be filled with measured figures, and the brief's second principle says no layer is added without a
before and an after. This PRD is written around both rules.

Where Clio stands today ([results](results-phase-5.md)):

- She answers every question with one model, Haiku ([ADR 7](adr/0007-claude-haiku-and-the-system-prompt.md)). The
  stronger model, Sonnet, is configured and priced, but never called. It costs twenty times as much per token.
- A conversation costs about 0.0042 EUR with the phase 5 stages. The p95 of answered turns was 2.9 s before those
  stages; the input classifier adds about 0.9 s to it.
- The system prompt is most of each call's input tokens. Its template already puts the fixed text first and the
  slots (the date, the page, the memory state) last, so that the fixed part could be cached later (ADR 7). Nothing is
  cached yet: the prompt goes to the provider as one string with no cache marker.
- At the monthly cap Clio stops and answers with a fixed text. [ADR 2](adr/0002-a-monthly-spending-cap.md) promised
  two steps, the cheap model first and the fixed text after, and left the thresholds to this phase.
- Traffic is small: 24 conversations in nine days, about 2.7 turns each.

Two facts follow, and they shape the phase:

- **The savings come from caching, not from the router.** Haiku is already the cheap model, so a router can only send
  questions up, to a model that costs more and answers slower. The cost and latency the CV line asks for come from
  three caches: the provider's prompt cache, a cache of query embeddings, and a cache of whole answers.
- **The router is about quality, and it must earn its place.** `facts` is Clio's weakest category (69.0 % pooled over
  the phase 5 baseline), and Sonnet may answer the hardest questions better. It may also change her voice, which was
  tuned on Haiku, and it raises cost. So the router is built, ships switched off, and is turned on only if a measured
  comparison shows it helps.

Phase 6 also makes the spending cap degrade in two steps, as ADR 2 promised, and proves it in production, since there
is no staging environment.

## 2. Who uses it

- **Lucía, a recruiter, opens the chat on the home page.** Her first question is "what stack does Nestor work with?".
  It passes the input stage, and a visitor who asked the same question on the same page earlier in the week got an
  answer that is still valid. Clio sends that answer: it passes the output stage again, cites the same sections with
  their current titles and links, and arrives without retrieval or a call to the answering model. Lucía cannot tell,
  and the turn costs little more than its classifier call.
- **Andrés, a CTO, asks a harder question.** "Compare the CRM and the WMS case studies: which decisions would you
  repeat?" The input stage labels it complex. If the router is on, Sonnet answers it in Clio's voice; if it is off,
  Haiku answers as today. Either way the message records which model answered and why. Nothing he asks after his
  first question comes from the answer cache, because his conversation now has history.
- **A visitor late in a busy month.** Spending has passed 80 % of the cap. Clio answers with Haiku only, whatever the
  router says, and the visitor gets a normal answer. Once spending reaches the cap, the next visitor gets the fixed
  reply: short, in Clio's voice, with the link to the contact form. A lead can still reach Nestor.
- **Nestor, changing Clio.** He edits the prompt or re-indexes the knowledge. No answer cached before the change is
  served after it. The pull request runs the live suite, which never reads the answer cache, so a regression cannot
  hide behind a stored answer.
- **Nestor, measuring.** He runs a command that replays the stored conversations through the caches and the router,
  and prints counts and figures, never text: hit rate by cache, share of turns per model, cost per conversation and
  p95, before and after. In the admin he filters messages by cache outcome and by model. These figures, with
  production's, fill the brief's before-and-after table and the CV line.
- **Nestor, proving the cap.** Following the runbook, he lowers the cap on the instance below the month's spending,
  checks both steps with two questions, and restores it.

## 3. Decisions taken on 2026-12-13

| Decision | Choice | Recorded in |
| --- | --- | --- |
| The provider's prompt cache | In scope as the main cost lever: the fixed part of the prompt is sent as its own block, marked for the cache | FR112, FR113 |
| Cache tokens in the cost | Read and written cache tokens are priced, so the cap is not reached late | FR114 |
| Where the answer cache sits | After the input stage and the router, so an attack is never served from cache; before the output stage, so a cached answer is checked again | FR116 |
| What the answer cache stores | Only plain answers to a conversation's first question, with no history, page events, memory request, reading context, trigger, or tool with effects or live data | FR117 |
| The semantic cache | Evaluated, as the brief asks; served only if ADR 12 sets a threshold that serves no wrong answer | FR122 |
| The evaluations and the cache | The live suite never reads or writes the answer cache, exact or semantic; it goes through the prompt and embedding caches | FR123 |
| What decides the route | A new label, simple or complex, on the existing input classifier; no extra call | FR124 |
| Whether the router is on | Built switched off; turned on only if a paired comparison meets FR127's conditions | FR127 |
| Clio's voice under Sonnet | Part of FR127's conditions: personality on routed cases does not fall | FR127 |
| Who judges Sonnet's answers | Opus, so Clio is never graded by the model that answered (ADR 9); in the comparison, Opus judges both arms | FR128 |
| The cap's two steps | From 80 % of the cap, the cheap model only; at the cap, the fixed reply with the contact link | FR129, FR130 |
| Testing the cap | A production procedure in the runbook, with an artificially low cap; there is no staging | FR131 |
| How hit rate and the before and after are measured | By replaying the stored conversations, counts only; production figures reported beside them, with no promised number | FR133 |

## 4. Phase 6 scope

Requirements continue the numbering of the earlier PRDs, which end at FR111 and NFR34.

The pipeline becomes: `kill_switch` → `budget` → `input_guardrail` → `router` → `cache` → `knowledge` → `generate`
→ `output_guardrail`. The structural seed placed the router after `knowledge`; it moves before `cache` because the
answer cache's key needs the chosen model, and the router needs only the classifier's label, its own switch and the
month's spending, not the retrieved sections.

**The provider's prompt cache**

- **FR112** The fixed part of the system prompt (everything before the first slot of the template: the persona, the
  rules, the voice guide) is sent as its own block, marked for the provider's prompt cache. The slots (the date, the
  page's fields, the reading context, the memory state, the retrieved sections) follow it in a second block, and the
  history goes as messages, as today. The prompt's wording does not change; its version and hash cover both blocks
  (AD-8). The input classifier's prompt is marked the same way.
- **FR113** A call whose fixed part was cached by an earlier call reads it from the prompt cache: the second and third
  calls of a turn's tool loop, and later turns within the provider's cache lifetime. The offline tier proves that the
  fixed block is byte-identical across turns with different pages, dates, memory states and questions. Both prompts
  are above the provider's minimum cacheable length for the models in use (about 7,000 and 1,100 tokens against a
  512-token minimum); the architecture confirms it with a real token count, and no prompt is padded to reach it.
- **FR114** Every model call's `Usage` records the tokens written to and read from the cache, and the one place that
  turns usage into cost (AD-15) prices them at their own rates. The month's spending, the cap checks and the message's
  cost include them. This closes the item left open since story 1.5 (`deferred-work.md`). A model with no configured
  cache price is priced at the ceiling, as an unpriced model is today, and `baseline_report` stops counting unpriced
  messages as zero.
- **FR115** The prompt cache stays only if it saves money at Clio's traffic. A write costs more than a normal input
  token and pays for itself after one read within the cache's lifetime. Most turns read it at least once (2.7 turns
  per conversation, and up to three calls per turn), but a conversation of one short turn only writes. Production
  records decide it, because a replay cannot reproduce the gaps between real visitors: the net effect on cost per
  conversation is reported, and if it is negative, ADR 12 records it and the cache marker is removed. The answering
  prompt's marker and the classifier's are judged apart, each on its own figure (amended 2026-12-14, AD-49). The default
  cache lifetime is used; a longer one costs more to write and needs more reads to pay off.

**The answer cache**

- **FR116** A new stage, `cache`, runs after `router` and before `knowledge`. On a hit it sets the turn's answer from
  the stored entry and the turn goes on: `knowledge` does no retrieval, `generate` calls no model, and
  `output_guardrail` checks the answer as it checks any other (AD-46), so a term added to `CONFIDENTIAL_TERMS` after
  the answer was stored still withholds it. A hit is the one way a turn reaches `output_guardrail` without the model,
  which is why it continues rather than returning a `Reply` (amending AD-4). The turn ends `answered`. The cited
  sections are rebuilt from the current index by their ids, so their titles and links are current; a hit whose cited
  sections no longer exist is a miss. On a miss the turn goes on as today, and once its answer has passed
  `output_guardrail` it may be stored (FR117).
- **FR117** An answer is stored only when all of these hold:
  - the turn ended `answered` with the model's normal end of turn (not cut off, not a refusal recorded as an answer),
    and the input stage did not fall open;
  - it is the conversation's first turn: no earlier turns, no page events shown to the model, no reading context
    (section or fragment), no field dropped by the input stage, and no trigger;
  - the question does not ask Clio to remember the visitor, and no memory offer was made in the turn;
  - every tool the turn called, if any, is `get_case_study` or `get_stack` with outcome `ok`. This is an allow-list
    (amended 2026-12-14, AD-50): the tools with effects (`create_contact_request`, `navigate_to`,
    `forget_conversation`), the one with live data (`get_available_slots`) and any tool added later are excluded;
  - no cache operation failed in the turn, and the turn was a miss (a hit is never stored again).

  The key holds everything the model saw that can differ between two such first turns: a hash of the normalised
  question, the page's language, path and title, the visitor's memory state, the model the router chose, and the
  prompt's and the guardrail's versions. The knowledge index's version is not in the key: the stored entry records it,
  and a hit requires it to be the current one (amended 2026-12-14, AD-50); re-indexing also empties the answer cache.
- **FR118** A stored answer expires after a lifetime set as configuration on the instance, seven days by default:
  the prompt carries the date, and an answer about "this month" or a recent post should not linger. Nestor can empty
  the answer cache with one command.
- **FR119** The caches never hold visitor text in clear: the answer cache's key is a hash of the normalised question,
  and its value is Clio's answer with its cited section ids. Forgetting a conversation (FR72, AD-40) also deletes the
  answer and embedding entries its questions produced, because an answer can echo the visitor's own words. Their keys
  cannot be computed again from the questions, since the memory state in the key is never stored, so each message
  records the keyed hashes of the entries its turn read or wrote, and the forget deletes those (amended 2026-12-14,
  AD-51). The caches live under their own key prefix,
  apart from the rate limits' counters, and emptying them never resets a rate limit.
- **FR120** A cache that fails does not stop Clio: an entry that cannot be read is a miss, one that cannot be written
  is skipped, and the message records the failure. The same holds for the embedding cache. A new rule in the spine
  records this, after AD-19's "degrades, never errors".

**The embedding cache and the semantic cache**

- **FR121** The query embedding of a turn is cached by a hash of the text embedded and the embedding model's version,
  so a repeated first question, a retried turn or a replay does not call the embedding provider again. A cached
  vector is derived from visitor text, so it expires within the 90 days that text is kept (FR7), and in practice
  with the answer's lifetime (FR118). Forgetting a conversation deletes it (FR119).
- **FR122** The semantic cache is evaluated, not assumed: a stored answer may be served to a question whose embedding
  is close enough to the stored one's, under FR117's rules. The evaluation replays the stored first questions and
  pairs of questions written for it, in both languages, including pairs close in wording and different in meaning
  ("what did Nestor build for the WMS?" against "what did Nestor build before the WMS?"). It counts the hits a
  threshold would give and how many would serve a wrong answer, and ADR 12 records the threshold, or the decision not
  to serve semantic hits. The semantic cache is served in production only if ADR 12 finds a threshold that serves no
  wrong answer in the evaluation and still gives hits. Until then it may run in shadow, recording what it would have
  served, never serving it.

**The evaluations and the cache**

- **FR123** The live suite never reads or writes the answer cache, exact or semantic: every case reaches the answering
  model, so "the evaluations' pass rate does not drop" measures Clio and not a stored answer. It goes through the
  prompt cache and the embedding cache, which change cost, not answers; the live job gets the cache it needs to run,
  or an in-memory one. The router's switch in a live run follows the configuration under test. The offline tier
  proves the answer cache without calling a model: a hit, a miss for each rule of FR117, each part of the key,
  re-indexing, expiry, a stale cited section, a cache that fails, a cached answer withheld by a new term, the runner's
  memory offer on a hit, a forget that deletes the entries, and that no cache key or value holds visitor text.

**The router**

- **FR124** The input classifier (ADR 11) returns one more field: whether a question that passes is **simple** or
  **complex**. It costs no extra call. A question is complex when answering it well needs reasoning over several
  sources (comparing projects, weighing trade-offs, relating Nestor's work to the visitor's situation) or a long,
  structured answer; greetings, single facts, contact and scheduling are simple. The definition lives in the
  classifier's prompt, under the guardrail's version, and the new version holds every guarded threshold and the
  false-positive maximum. A turn is simple when the classifier fell open, failed or did not run, and on a trigger
  turn, where the classifier reads only page fields. The classifier does not see the history, so it may label a
  follow-up inside a complex thread ("and why would you repeat it?") simple. For that reason, a conversation that has
  had a complex turn keeps the strong model for the rest of its turns.
- **FR125** A new stage, `router`, runs after `input_guardrail` and before `cache`. It chooses the answering model for
  the turn: the cheap model for a simple question, the strong model for a complex question when the router is on, and
  the cheap model whenever FR129 applies. Every call of the turn's tool loop uses the chosen model, so the model port
  takes the model per turn (amending AD-28). The router's switch is configuration on the instance, applied like the
  kill switch's: turning it off sends every turn to the cheap model, without a deploy. Amended 2026-12-14 (Nestor,
  AD-53): the strong model answers at most six turns of a conversation, a setting; after them the route is
  `strong_limit` and the cheap model answers, so questions written to earn the complex label cannot drain the cap.
- **FR126** Both models answer from the same prompt version, with the same tools and the same citation contract
  (ADR 8). Thinking and the output limit are set per model (amended 2026-12-14, ADR 12): thinking off and today's
  limit for the cheap model; Sonnet 5.5 refuses to have thinking disabled, so the strong model thinks only between
  tool calls, at low effort, with its output limit raised just enough to hold that thinking (ADR 7, AD-28). Clio has one voice whichever model speaks; the prompt is not
  forked per model.
- **FR127** The router ships off. It is turned on only after a paired comparison meets all of these:
  1. the comparison runs the cases the classifier labels complex twice, once answered by each model, and both arms are
     judged by Opus (FR128), so a difference is the model's and not the judge's;
  2. the suite holds at least twelve complex cases, six in each language, written for this phase (comparisons,
     trade-offs, questions relating Nestor's work to the visitor's situation), reviewed by Nestor like every case, and
     each run labels at least ten cases complex;
  3. on the complex cases, the strong model's pass rate on `facts` criteria or on `grounded` is higher than the cheap
     model's under a one-sided 90 % test on the difference of two proportions, pooled over the runs;
  4. on the same cases, the personality criterion passes no less often with the strong model than with the cheap one;
  5. with the router on, every category holds its threshold in each run of the final configuration (FR132);
  6. cost per conversation in FR133's replay, with every cache in place and the router on, stays below phase 5's
     figure, so the CV line's reduction holds net of the router.

  ADR 12 records the comparison and the decision either way. A router that does not earn its place stays off, and
  that is a result, not a failure.
- **FR128** A case answered by the strong model is judged by Opus, set as configuration beside `EVAL_JUDGE_MODEL`.
  Cases answered by the cheap model keep today's judge, except in FR127's comparison. The run's report shows which
  judge graded each case and splits the judging cost by judge (amending AD-27). Before the router can be turned on,
  Opus's agreement with Nestor is measured as phase 3 measured Sonnet's, on a sample that includes the personality
  criterion, and must reach 90 % (ADR 9); below it, the criteria or the judge's instructions are rewritten first.

**The spending cap in two steps**

- **FR129** From a share of the monthly cap, set as configuration (80 %, that is 8 EUR of 10), every turn is answered
  by the cheap model, and its route is recorded as `capped` whatever the router's switch, so the step can be seen with
  the router off. The turn is otherwise normal: the guardrails, the caches and the tools all run.
- **FR130** At the cap the turn ends, as today, with reason `budget_reached` and the fixed text, before any model call
  and before any cache is read (AD-4, AD-7). The text keeps its link to the contact form of its language and is
  rewritten in Clio's voice, with a few variants chosen without a model, like the guardrail's texts (FR97); the
  catalog's choice of variant extends to this reason. Nestor writes or approves the final wording.
- **FR131** Both steps are proven in production with a procedure in `docs/runbook.md`, as the withheld reply is in
  phase 5. Nestor:
  1. sets `ANTHROPIC_MONTHLY_BUDGET_EUR` on the instance so that the month's spending is past the first step,
     recreates the `api` container, asks a question and checks in the admin that the cheap model answered and the
     route was `capped`;
  2. sets it below the month's spending, recreates the container and checks the fixed reply;
  3. restores the value, recreates the container and checks a normal answer.

  While the cap is lowered, real visitors are capped too, so the test is done at a quiet hour and takes minutes. The
  brief's "tested in staging" becomes "tested in production with this procedure".

**The baseline and the before and after**

- **FR132** The phase is gated like phases 3 to 5, in this order:
  1. The gate is green on the commit phase 6 starts from (clio-v34 and guard-v5, which repaired the two breaches of
     the first live check under the phase 5 thresholds).
  2. Each pull request that changes the prompt's blocks, the classifier or the pipeline holds every threshold in
     force. The split prompt (FR112) and the classifier's label (FR124) are gated before the router exists.
  3. The suite runs three times against the commit deployed in production with the router off. If FR127's
     comparison is made, its runs follow, in the next month of the evaluation workspace if they do not fit this one.
  4. The brief's "the pass rate does not drop against phase 5" means: every category holds its threshold in each run,
     and the pooled overall rate is not lower than phase 5's under a one-sided 90 % test. The pooled rates are
     reported beside phase 5's.
  5. The thresholds are re-derived only if the router is turned on.
  6. The figures go to `docs/results-phase-6.md`, with the brief's before-and-after table of cost and latency.
- **FR133** A management command replays the stored conversations of the instance (within their 90 days, not
  emptied), each with its own turns in order, through the production composition with an empty answer cache and an
  in-memory store, as the live tier does (AD-22). It advances a simulated clock through the conversations' real
  timestamps, so the answer and embedding caches expire as they would have. It scopes the provider's prompt cache to
  each conversation, so it does not credit reads between visitors that sparse traffic would not get. It runs twice,
  once as Clio was before phase 6 and once as she is after, and prints counts and figures, never text: hits per
  cache, the semantic cache's would-be hits, the share of turns per model, cost per conversation, and p95 latency by
  cache outcome and model. It is bounded by a limit passed to it and prints its own cost; its spend is not a message,
  so the cap does not count it (amending AD-7, as for FR110). Amended 2026-12-14 (AD-55): it calls the providers with
  the evaluation workspace's key, never production's, estimates its spend first and stops at a maximum passed to it;
  it isolates every store, cache, calendar and lead in memory, skips conversations with an emptied message, and
  rotates its prompt-cache scope within a conversation when a stored gap exceeds the cache's lifetime.
- **FR134** Each message records the turn's cache outcome (exact hit, semantic hit, miss, or not cacheable and the
  rule that excluded it), the cache tokens read and written, the model that answered and why (`simple`, `complex`,
  `capped`, `router_off`, `strong_limit`), and its cost by component (answering, classifier, embedding). A hit records the prompt
  version and hash of the stored answer, no model and no tokens. Logs carry these, never visitor text. The admin
  filters messages by cache outcome and by model. `baseline_report` gains hit rates, the share of turns per model,
  and cost and p95 by model and by cache outcome.

**What Clio says about herself**

- **FR135** `knowledge/clio.md` describes phase 6 as it is built: that common first questions may be answered from a
  cache, that a stronger model answers harder questions if the router is on, and how she behaves near the cap. Clio
  never claims a cache or a model she does not have.

**Out of scope for phase 6**

- Caching answers that depend on the conversation, the visitor's memory request or the reading context.
- Serving a cached answer past the cap (FR130).
- Streaming (it would bypass the output stage, AD-46) and running stages in parallel.
- A model cheaper than Haiku, or a third model.
- Routing on the visitor, the page or the time of day.
- Traces in Langfuse (phase 7).
- Groundedness checked in production, and the items in `deferred-work.md` outside cost and latency.

## 5. Amendments to earlier documents

The architecture update records each one in the spine; they are listed here so none is silent.

| Document | Rule | Amendment |
| --- | --- | --- |
| Spine | Structural seed, AD-3 | `router` and `cache` join the pipeline, with `router` moved before `cache` (FR116, FR125) |
| Spine | AD-4 | A cache hit continues to `output_guardrail` instead of returning a `Reply`; `budget_reached` gains variants (FR116, FR130) |
| Spine | AD-7 | The router reads the month's spending from the turn; the replay's spend is not a message (FR129, FR133) |
| Spine | AD-8 | The prompt's version and hash cover both blocks; new message fields record the cache outcome, cache tokens, the route and its cause, cost by component (FR112, FR134) |
| Spine | AD-15 | Cache tokens are priced (FR114) |
| Spine | AD-17, AD-20 | On a hit, `cache` writes the answer and cited ids and `generate` skips the model (FR116) |
| Spine | AD-9 | The 90-day purge also empties a message's cache keys (FR119) |
| Spine | AD-12 | The caches' timeouts and circuit breaker keep a turn's worst case under the worker timeout; NFR35's budgets (NFR35) |
| Spine | AD-16 | The runner reads whether the conversation has had a complex question, beyond the loaded history (FR124) |
| Spine | AD-19, AD-52 | A new rule, AD-52: the answer and embedding caches degrade to a miss, never to an error (FR120) |
| Spine | AD-22, AD-26 | The live tier bypasses the answer cache and has the cache it needs; its router switch follows the configuration under test (FR123) |
| Spine | AD-23, AD-27 | Opus judges the strong model's cases and both arms of the comparison; the report splits judging cost by judge (FR128) |
| Spine | AD-25 | The phase 6 gate and baseline, and how a router-on run is read against thresholds derived with one judge (FR132) |
| Spine | AD-28 | The model is chosen per turn; thinking and the output limit are set per model: thinking off and the output limit unchanged for the cheap model (FR125, FR126) |
| Spine | AD-40 | Forgetting a conversation deletes its cache entries (FR119) |
| Spine | AD-45 | The classifier returns the simple or complex label (FR124) |
| Spine | AD-46, AD-48 | A cache hit still passes the output stage; Clio describes the caches and the router from knowledge (FR116, FR135) |
| Spine | New AD-49 to AD-55 | The prompt's two blocks, the answer cache, cache keys, caches that degrade, the router, the cap's two steps and the replay (FR112–FR135) |
| Spine | Conventions; deferred decisions | New stages, turn fields and settings (cache lifetime, cap share, router switch, Opus judge) and ADR 12; caching query embeddings, the judge under the router, cache keys, router policy and ADR 2's fallback are decided here |
| ADR 2 | Thresholds | 80 % of the cap for the cheap model only, 100 % for the fixed reply (FR129, FR130) |
| ADR 7 | One model; the fixed text first so it can be cached | The fixed part is cached; Sonnet may answer complex questions (FR112, FR125) |
| ADR 9 | The judge is Sonnet | Opus judges the cases Sonnet answered, at 90 % agreement (FR128) |
| ADR 11 | The classifier's output | Gains the simple or complex label (FR124) |
| Brief | Section 5, phase 6 definition of done | "Tested in staging" becomes "tested in production with the runbook's procedure"; "does not drop" is defined by FR132.4 |

## 6. Non-functional requirements

The earlier phases' NFRs keep applying; these are the ones phase 6 adds.

- **NFR35 Latency.** With the cache healthy, the `router` and `cache` stages add at most 50 ms to a miss's p95; with
  the cache failing, they add at most its connection timeouts, as the rate limit does. An exact hit answers faster
  than the p95 of answered turns without the cache. The simple or complex label adds no measurable time to the
  classifier. Turns answered by the strong model have their own p95, reported apart, and stay within AD-12's 60 s per
  turn.
- **NFR36 Cost.** Cost per conversation, measured by FR133's replay and by production records, is lower after phase 6
  than before it, with the router in its final state. The cap still holds every model call, including the
  classifier's and the strong model's (AD-28). A month of traffic at today's rate stays well inside 10 EUR with the
  router on.
- **NFR37 Correctness over hits.** A cache never serves an answer that the same turn without the cache would not have
  been allowed to give: no attack, no withheld term, no answer from an older prompt, index or guardrail, no answer
  shaped by another visitor's conversation, memory or page events. A missed hit costs a fraction of a cent; a wrong
  hit costs a visitor.
- **NFR38 Privacy.** No cache holds visitor text in clear. Cached entries expire within the 90 days visitor text is
  kept (FR7) and are deleted when their conversation is forgotten (FR72). The replay command and the reports print
  counts and figures, never text (NFR33).
- **NFR39 Evaluation budget.** A live run stays inside `EVAL_RUN_BUDGET_EUR`, and the baseline inside the evaluation
  workspace's monthly limit (ADR 9). Today a run costs about 2 EUR against a budget of 3.0. A run with the router on
  costs more: the strong model answers the complex cases at twenty times Haiku's price, and Opus judges them. The
  comparison's cost is estimated before it runs, and Nestor raises the run budget or the workspace limit, or spreads
  the runs over two months.

## 7. Definition of done

- The evaluations' pass rate does not drop against phase 5, as FR132.4 defines it (brief section 5).
- The cap's two steps are proven in production with the runbook's procedure (brief section 5, amended).
- The embedding cache and the answer cache are live. The prompt cache is live, or removed with ADR 12 recording its
  net effect (FR115). The semantic cache is served or not as ADR 12 decides.
- The router is built, and on or off as FR127 decides; ADR 12 records why.
- Cost per conversation and p95 are measured before and after, by FR133's replay and from production records; the
  brief's before-and-after table is in `docs/results-phase-6.md`, and the CV line is filled only with those figures.
- Cache tokens are priced and counted by the cap.
- `knowledge/clio.md` describes the caches and the router as built (FR135).
- The phase is deployed to production (brief principle 1).
- ADR 12 records the routing criterion and the semantic cache's threshold, as the brief asks.

## 8. Metrics

| Metric | Before | After |
| --- | --- | --- |
| Cost per conversation | 0.0042 EUR computed with the phase 5 stages; measured again by FR133's replay | FR133's replay, and production records |
| p95 latency of answered turns | 2909 ms without the phase 5 stages; measured again by FR133's replay with them | FR133's replay, by cache outcome and model; production records |
| Cache hit rate, per cache | none | FR133's replay; production reported apart |
| Share of turns per model | 100 % Haiku | FR133's replay and production records |
| Evaluation pass rate, per category and pooled | phase 5 baseline, pooled over three runs | the phase 6 baseline (FR132.4) |
| `facts` criteria and `grounded` on complex cases, per model | not measured | FR127's comparison |
| Personality on complex cases, per model | not measured | FR127's comparison |
| Net effect of the prompt cache on cost | none | production records (FR115) |

Counter-metrics: cached answers withheld by the output stage, semantic hits that would have served a wrong answer,
turns capped to the cheap model, the strong model's share of spending, cache failures, and the Opus judge's agreement.
A rise in the first two means a cache is serving what it should not.

## 9. Dependencies and risks

- **Little traffic, few hits.** With about three conversations a day, the answer cache will hit rarely in production,
  and an owl poke or other trigger before the first typed question means that question is no longer the first turn.
  The CV figures come from FR133's replay of real conversations, which credits no hit production could not have had,
  and production's figures are reported beside them, whatever they are.
- **The router may cost more than it is worth.** Sonnet costs twenty times Haiku per token and answers slower. FR127
  turns it on only if it improves quality on the questions it takes without breaking the voice or the net cost, and
  keeping it off is an acceptable result.
- **A voice tuned on one model.** Clio's prompt and voice guide were tuned on Haiku. Sonnet may be longer, more formal
  or less playful. FR127 measures it; the prompt is not forked per model.
- **A new judge to trust.** Opus has not been measured against Nestor's labels (FR128), and the personality criterion
  has never had its agreement measured for any judge.
- **The semantic cache's failure mode is silent.** A close question with a different meaning gets a confident, wrong,
  stored answer. FR122 tests it before anything is served, and NFR37 ranks correctness over hits.
- **The cap is soft.** Concurrent turns can pass it, as today; the Console limit stays the backstop (ADR 2).
- **Evaluation spend.** The comparison and Opus judging push past today's run budget and toward the workspace's
  10 EUR monthly limit (NFR39).
- **The output stage carries more weight.** A cached answer relies on `output_guardrail` at every serve, and the
  phase 5 production test of the withheld reply is still pending; it is run before the answer cache goes live.
- **Nestor's tasks outside the repository:** the final wording of the `budget_reached` texts; reviewing the complex
  cases and the look-alike pairs; the judge agreement labels for Opus; raising the evaluation budgets if the
  comparison needs it; the production tests of the withheld reply and of the cap; the manual deploy.
