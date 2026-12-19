---
name: 'Portfolio assistant'
type: architecture-spine
purpose: build-substrate
altitude: initiative
paradigm: 'Hexagonal (ports and adapters), with the chat turn as a pipeline of stages inside the core'
scope: 'The whole assistant across its seven phases, Epic 15 (Clio''s character, between phases 4 and 5) and Epic 16 (Clio lives in the page, around phase 5); the seed covers phases 1 to 6'
status: final
created: '2026-11-30'
updated: '2026-12-14'
binds: [FR1, FR2, FR3, FR4, FR5, FR6, FR7, FR8, FR9, FR10, FR11, FR12, FR13, FR14, FR15, FR16, FR17, FR18, FR19, FR20,
  FR21, FR22, FR23, FR24, FR25, FR26, FR27, FR28, FR29, FR30, FR31, FR32, FR33, FR34, FR35, FR36, FR37, FR38, FR39,
  FR40, FR41, FR42, FR43, FR44, FR45, FR46, FR47, FR48, FR49, FR50, FR51, FR52, FR53, FR54, FR55, FR56, FR57, FR58,
  FR59, FR60, FR61, FR62, FR63, FR64, FR68, FR69, FR71, FR72, FR74, FR75, FR76, FR81, FR82, FR83, FR88, FR92,
  FR93, FR94, FR95, FR96, FR97, FR98, FR99, FR100, FR101, FR102, FR103, FR104, FR105, FR106, FR107, FR108, FR109,
  FR110, FR111, FR112, FR113, FR114, FR115, FR116, FR117, FR118, FR119, FR120, FR121, FR122, FR123, FR124, FR125,
  FR126, FR127, FR128, FR129, FR130, FR131, FR132, FR133, FR134, FR135]
sources:
  - docs/prd-phase-1.md
  - docs/prd-phase-2.md
  - docs/prd-phase-3.md
  - docs/prd-phase-4.md
  - docs/prd-clio-character.md
  - docs/prd-clio-on-the-page.md
  - docs/prd-phase-5.md
  - docs/prd-phase-6.md
  - docs/brief.md
  - docs/adr/0001-a-separate-public-repository.md
  - docs/adr/0002-a-monthly-spending-cap.md
  - docs/adr/0003-ec2-with-docker-compose.md
  - docs/adr/0004-answer-in-the-language-of-the-question.md
  - docs/adr/0005-the-api-behind-cloudflare-on-a-subdomain.md
  - docs/adr/0007-claude-haiku-and-the-system-prompt.md
  - docs/adr/0008-retrieval-with-voyage-embeddings-and-pgvector.md
  - docs/adr/0009-an-evaluation-suite-that-blocks-regressions.md
  - docs/adr/0010-tools-and-mcp-on-both-sides.md
  - docs/adr/0011-layered-guardrails-outside-the-model.md
companions: []
---

# Architecture Spine — Portfolio assistant

## Design Paradigm

Hexagonal (ports and adapters), recorded as [ADR 6](adr/0006-a-hexagonal-core-with-a-pipeline-of-stages.md). The core is plain Python and owns the use case: one chat turn, run
as a pipeline of stages. Each phase of the brief adds stages, turn fields or adapters; none rewrites the core.

| Layer | Directory | Holds |
| --- | --- | --- |
| Core | `assistant/core/` | The turn, the stages, the runner, the ports, pricing, the static-message catalog, the confidential-term matcher (from phase 3), the tool specs, their validation and the tool loop (from phase 4), the guardrails' patterns and verdicts (from phase 5), the answer cache's rules and key parts (from phase 6). No Django, no provider SDKs |
| Driven adapters | `assistant/adapters/` | Implementations of the ports: the Claude model, the Django-backed store, the knowledge source (the log in phase 1, retrieval over pgvector from phase 2), the clock; from phase 4 the knowledge lookup, the lead store and the Google Calendar MCP client; from phase 5 the input classifier; from phase 6 the answer cache (Redis) |
| Driving adapter | `assistant/api/` | DRF views, serializers, throttling; from phase 4 the public MCP server's view |
| Persistence | `assistant/persistence/` | The Django app: ORM models (the knowledge chunks among them), migrations, admin, management commands (ingestion and the retrieval measurement among them), the clients of external services they use: S3 (`backup_storage`) and Voyage AI embeddings (`voyage_embeddings`), and the knowledge search (`knowledge_search`, an exact cosine scan over the chunks); the `pgvector_knowledge` adapter imports the last two. From phase 4 the lead model, the knowledge lookup (`knowledge_lookup`, reading the tool keys of indexed chunks) and the `send_lead_emails` command. From phase 6 the query-embedding cache, beside the Voyage client, and the `clear_answer_cache` command |
| Prompt | `assistant/prompts/` | Clio's system prompt template and, from phase 4, the tool descriptions, both under its manual version; from phase 5 the input classifier's prompt, under the guardrail's version (AD-45) |
| Knowledge | `knowledge/` | The knowledge base in Markdown: the log, which is the core from phase 2 (FR14), and the indexed files (FR13) |
| Evaluations | `evals/` | A Django app outside `assistant`: the cases (FR26) and the retrieval set (FR24), the thresholds, the checkers, the scoring, the judge client and the `run_evals` command (from phase 3); `guard_report` (phase 5) and `replay_conversations` (phase 6) |

```mermaid
flowchart LR
    api["api (DRF)"] --> core["core"]
    adapters["adapters"] --> core
    adapters --> persistence["persistence (ORM)"]
    config["config (settings, wiring)"] --> api
    config --> adapters
    evals["evals (phase 3)"] --> config
    evals --> persistence
    evals --> core
```

## Invariants & Rules

### AD-1 — The core depends on nothing outside it [ADOPTED]

- **Binds:** all
- **Prevents:** Django, the ORM or a provider SDK leaking into the use case, which would tie every phase to them and
  stop the evaluations from running the core offline
- **Rule:** `assistant/core` imports only the standard library and itself. `api` and `adapters` may import `core`,
  never the reverse. CI enforces it with an `import-linter` layers contract.

### AD-2 — Ports only at external systems [ADOPTED]

- **Binds:** all
- **Prevents:** speculative interfaces that add ceremony without a real boundary
- **Rule:** a port exists only where the core meets an external system or something non-deterministic: the network,
  the database, file contents or time. Each port has a fake that tests use in place of that system. Phase 1 ports:
  `LanguageModel`, `ConversationStore`, `KnowledgeSource`, `Clock`. A new kind of record gets its own port (leads in
  phase 4 get a `LeadStore`); `ConversationStore` never grows to hold it. Phase 2 adds no port: the core meets
  retrieval only through `KnowledgeSource`, and the Voyage client is a collaborator of the retrieval adapter and of the
  ingestion command, never called by the core. Phase 3 adds no port either: the judge is not part of a turn, so it is
  a client inside `evals` (AD-23), never seen by the core. Phase 4 adds three: `KnowledgeLookup` (published cases
  and stack areas, read from the index), `Calendar` (free slots) and `LeadStore` (leads and their limits). The lead
  email is not a port: the turn never sends it (AD-35). Phase 5 adds one: `InputClassifier`, the model call that
  judges a question the patterns let through (AD-45). It is a port of its own, not a method of `LanguageModel`, so the
  offline tier scripts it apart and its timeout and fall-open never touch `generate`'s. Phase 6 adds one, `AnswerCache`
  (Redis), with `key`, `get`, `put` and `delete(keys)`: read by the `cache` stage, written by the runner, and cleared
  of a conversation's entries by the forget (AD-40, AD-50). `KnowledgeLookup` gains `sections(ids)`, the current
  index version and the indexed sections with those ids, and `ConversationStore` gains `cache_keys(conversation_id)`
  and `route_history(conversation_id)` (whether it has had a complex question, and how many of its turns the strong
  model answered). The query-embedding cache is not a port: like the Voyage client, it is a
  collaborator of the retrieval adapter, never seen by the core (AD-51).

### AD-3 — The turn is immutable, flows through ordered stages and ends when they run out [ADOPTED]

- **Binds:** FR1–FR5, FR11, FR12; every stage added by phases 2–7
- **Prevents:** stages changing state another stage already read, a model answer skipping later stages, and each phase
  inventing its own way to plug in
- **Rule:** the turn is a frozen dataclass. A stage returns either `Continue(turn)`, built with `replace()`, or
  `Reply(turn, answer, reason)` to end the turn early. A model answer is written to `turn.answer` and returns
  `Continue`; the turn ends with reason `answered` when the stages run out. The stage order is declared once, in the
  pipeline composition. *Phase 6:* the order is `kill_switch` → `budget` → `input_guardrail` → `router` → `cache` →
  `knowledge` → `generate` → `output_guardrail`. `router` sits before `cache` because the answer cache's key holds the
  chosen model, and the router needs only the classifier's label, its switch and the month's spend (AD-53).

### AD-4 — A static answer is a reply, not an error [ADOPTED]

- **Binds:** FR9, FR11, FR12, later guardrails and cache
- **Prevents:** two ways of ending a turn early, static answers handled as failures, and each layer writing its own
  static texts
- **Rule:** a stage that answers without the model returns `Reply` with a reason. `reason` is a closed set defined in
  the core: `answered`, `disabled`, `budget_reached`, `rate_limited`, from phase 4 `tool_limit` (AD-28), from phase 5
  `injection`, `off_topic` and `withheld` (AD-45, AD-46), and later phases' additions to that set (phase 6 adds
  none).
  Every static text comes from one catalog in the core, keyed by reason and language; the `api` adapter uses the
  same catalog for the 429. Exceptions are only for real failures. A reason may have several written variants, picked
  without a model, picked from the message id so a retry shows the same one. *Amended in phase 5:* a static text is
  in the page language, except a guardrail's, which is in `turn.question_language` when it is set (AD-45). The
  guardrails' texts are in Clio's voice, never accuse the visitor, never name the check that stopped them, never hint
  at what was withheld, and write "Clío" with its accent in Spanish; the `injection` text carries the repository's URL
  and the contact path, as persona rule 8 does. Nestor approves their wording, they are under the guardrail's hash
  (AD-45), and every variant runs through the guarded cases' criteria offline.
  *Phase 6:* an answer cache hit is not a static answer: it comes from an earlier model answer, so the `cache` stage
  returns `Continue`, never `Reply`, and the turn still reaches `output_guardrail` (AD-46, AD-50). `budget_reached` is
  rewritten in Clio's voice with a few variants, picked as the guardrails' are, each with the contact form's link of
  its language; Nestor approves the wording (AD-54). All three places that end a turn with it use the catalog: the
  `budget` stage, `generate`'s check before each call and `input_guardrail`'s check before the classifier.

### AD-5 — The runner records every turn, and failures still raise [ADOPTED]

- **Binds:** FR6, the baseline metrics
- **Prevents:** turns that end early or fail leaving no record, stages writing records of their own, and failures
  disguised as normal answers
- **Rule:** the runner, not a stage, saves the turn through `ConversationStore` when it ends, with its reason. On an
  exception it saves the turn with reason `error`, an error kind and the usage already billed, then re-raises; the
  `api` adapter answers 503 in DRF's error format. If the save itself fails, the runner writes the turn as a JSON log
  line. `error` is never returned as an API reason. From phase 4 a tool's own failure is not a turn failure: it goes
  back to the model as an error result and is recorded on the tool call (AD-29). Any exception from a tool's ports,
  `LeadStore` included, is outcome `failed`, and Clio links the contact form; a model call or the `ConversationStore`
  that fails still raises.

### AD-6 — The rate limit belongs to the HTTP adapter [ADOPTED]

- **Binds:** FR9
- **Prevents:** abuse filling the database with rejected messages, and limits multiplied by gunicorn workers
- **Rule:** the per-IP limit is DRF throttling in `api`, keyed on `CF-Connecting-IP`, with its counters in Redis.
  Rejected requests never reach the core and are not stored; they are only counted in the logs.

### AD-7 — Messages are the only source of spend [ADOPTED]

- **Binds:** FR6, FR11
- **Prevents:** a separate spend table drifting from the messages it should add up
- **Rule:** the budget stage sums `cost_eur` over the messages of the current calendar month in UTC, read through
  `ConversationStore`, and writes the total to the turn for later stages (the phase 6 router reads it there). There
  is no other record of spend. From phase 4 a turn may make several model calls (AD-28): before each one, `generate`
  checks the month's spend plus the turn's own against the cap and ends the turn with `budget_reached` past it.
  From phase 5 the input classifier's call is checked the same way, and `generate`'s checks include the turn's
  `guard_usages` (AD-45). `guard_report`'s spend is bounded and printed like the ingestion's (AD-47).
  Evaluation runs in CI use their own key, from an Anthropic workspace with its own
  monthly limit, and never write to this database (AD-22, AD-27). From phase 2
  the turn's cost includes the embedding of its question (AD-15); the ingestion's embedding spend, the blog's posts
  included, is not a message and is not counted by the cap: it is bounded, printed by `ingest_knowledge`, and recorded
  in ADR 8 (a new post costs about 100 tokens, a night with nothing new embeds nothing).
  *Phase 6:* the month's spend includes the tokens written to and read from the provider's prompt cache (AD-15). The
  router reads `turn.month_spend_eur` for the cap's first step (AD-54). `replay_conversations`' spend is bounded and
  printed like `guard_report`'s, not a message (AD-55).

### AD-8 — Every message says what produced it [ADOPTED]

- **Binds:** FR2, FR3, FR6, phases 2–7 measurements
- **Prevents:** answers that cannot be traced to a prompt or model, which breaks every before/after comparison
- **Rule:** each message stores the model id, the prompt's manual version (for example `clio-v3`), a hash of the
  prompt template and the log, and the `source_ids` of the knowledge used. From phase 2 it also stores the index
  version the knowledge came from (AD-18), whether that knowledge was degraded (AD-19), and the ids the answer cited
  (AD-20). From phase 4 the hash also covers each tool's full definition as the model receives it (name, description and input
  schema), and each message stores the tools its turn called (AD-34). From Epic 15 each message also records the
  catalog's version, and the hash covers the catalog's phrases (AD-37). From phase 5 each message also records the guardrail's version and hash (`guard-vN`), the check that ended or changed the turn, the page fields dropped and whether the input stage fell open (AD-45, AD-46); the guardrail's hash is under the same CI test as the prompt's. The log is the core from phase 2, so the prompt hash still covers exactly what is always in the prompt. A CI test fails when the hash changes and
  the version does not. Fields a turn never filled, such as the model on a static reply, are stored as null.
  *Phase 6:* the prompt's version and hash cover both of its blocks (AD-49). Each message also records the answer
  cache's lookup (`hit`, `miss`, `not_cacheable:<rule>`, `read_failed`) and write (`stored`, `not_stored:<rule>`,
  `write_failed`), the embedding cache's outcome (`hit`, `miss`, `failed`) (AD-50, AD-52), the provider's cache
  tokens written and read, the classifier's complexity label and the route (`simple`, `complex`, `capped`,
  `router_off`, `strong_limit`, AD-53), its cost by component (answering, classifier, embedding), and the keyed hashes of the cache
  entries its turn read or wrote (AD-51), never their text. A hit
  records the stored answer's prompt version and hash, no model and no tokens. The admin filters by cache outcome and
  by model; `baseline_report` adds hit rates, the share of turns per model, and cost and p95 by model and by cache
  outcome.

### AD-9 — Retention empties text, never rows [ADOPTED]

- **Binds:** FR7
- **Prevents:** losing historic metrics when personal text is deleted
- **Rule:** after 90 days the question and answer text of a message are emptied, and from phase 4 so are a lead's
  name, company, email and message (AD-33), and from Epic 15 the text of stored page events (AD-37). The same emptying
  runs on a visitor's confirmed request for their conversation (AD-40). From phase 6 both also empty the message's
  cache keys (AD-51), which are hashes of the question. The row keeps its tokens, latency,
  cost, model, prompt version and reason. Backups in S3 expire after 14 days, so no copy of a text outlives 104 days,
  and the privacy notice says so.

### AD-10 — The ORM stays on the adapter side [ADOPTED]

- **Binds:** FR6, the phase 4 admin panel
- **Prevents:** ORM models used as domain objects in the core, and the core growing a second persistence layer
- **Rule:** the core works with its own dataclasses. The Django-backed `ConversationStore` maps between them and the
  ORM models. The admin, migrations and management commands use the ORM models directly. The lead store maps leads the
  same way (AD-33).

### AD-11 — Only settings read the environment [ADOPTED]

- **Binds:** all
- **Prevents:** configuration read in several places with different defaults
- **Rule:** only `config/settings` reads environment variables. The core receives a configuration object built at
  wiring time, holding among others the model prices and the exchange rate (AD-15), and never reads `os.environ`.
  *Phase 5:* with `REQUIRE_CONFIDENTIAL_TERMS` on (production's `.env`), settings refuse to load an empty
  `CONFIDENTIAL_TERMS`, and the deploy script checks it before it restarts the API (AD-24, AD-46).

### AD-12 — Synchronous requests with explicit, nested timeouts [ADOPTED]

- **Binds:** FR1, FR2
- **Prevents:** the wrong layer cutting a request first, and SDK retries running past the worker timeout
- **Rule:** views are synchronous under gunicorn with `gthread` workers. The Anthropic client is built with
  `timeout=30` and `max_retries=1`; the Voyage client with `timeout=5` and `max_retries=1`. The gunicorn timeout is 75 s, below Cloudflare's 125 s. From phase 4 the calendar's MCP client has a 5 s budget for the
  whole call (AD-32). A turn's model calls share a 60 s budget: the first keeps the client's timeout and retry, each
  later call gets the budget that remains as its timeout and no retry, and a turn with no budget left ends with
  `tool_limit` (AD-28). So a turn stays inside the worker timeout. SMTP runs only in the cron service (AD-35). From
  phase 5 the input classifier's call has `GUARDRAIL_TIMEOUT_S` (1.5 s by default) and no retry, outside the 60 s
  budget of `generate` (AD-45): with the embedding's 5 s and one retry, a turn's worst case stays under 72 s.
  *Phase 6 (NFR35):* the answer and embedding caches use the Redis client's 0.5 s timeouts, as the throttle does, and
  share a circuit breaker (AD-52): after one cache operation fails, no other calls Redis, so a failing cache adds at
  most about 1 s to a turn and the worst case stays under 74 s. A healthy `router` and `cache` add at most 50 ms to a miss's p95; an exact hit answers faster
  than the uncached p95; turns answered by the strong model report their own p95. The strong model's calls share the
  same 60 s budget and three-call bound (AD-28).

### AD-13 — Scheduled jobs are management commands run by a cron service [ADOPTED]

- **Binds:** FR7, FR8
- **Prevents:** jobs living on the host outside the repository, a second job runner, and a backup that fails in silence
- **Rule:** every scheduled job is a management command in `persistence`, run by a `cron` service in the Compose file
  with the same image as the API. The backup command pings a heartbeat monitor only on success, so a missing ping
  raises an alert. A restore command loads the latest dump into a throwaway database to prove it works. From phase 4 `send_lead_emails` runs every
  minute (AD-35). From phase 2,
  `ingest_knowledge --quiet` runs nightly too, so the blog's new posts reach the index without a deploy (AD-18).

### AD-14 — One image, deployed by tag and migrated before it serves [ADOPTED]

- **Binds:** deployment
- **Prevents:** a new API version running against an old schema, secrets baked into images, and deploys that cannot
  be undone
- **Rule:** GitHub Actions builds one image per commit, tagged with the commit SHA, and publishes it to GHCR. A
  deploy runs on the instance through AWS Systems Manager, authenticated with GitHub's OIDC, with no SSH port open:
  it pulls the tag, runs the migrations, runs `ingest_knowledge` (from phase 2), then restarts the API and the cron
  service. A failed ingestion stops the deploy before the restart; a blog feed that fails does not fail the ingestion
  (AD-18). Rolling back is deploying the
  previous tag, so every migration must work with the image that is already running. Secrets live in an `.env` file
  on the instance, never in the image.

### AD-15 — One place turns usage into cost [ADOPTED]

- **Binds:** FR5, FR6, FR11
- **Prevents:** the cap and the records computing cost differently, in different currencies
- **Rule:** the `LanguageModel` port returns the answer and a `Usage` (model id, input and output tokens, stop
  reason), never a cost. `core/pricing.cost_eur(usage, prices)` is the only cost function, with the price per model
  and a fixed dollar-to-euro rate that errs high, both from configuration. The turn accumulates every model call in
  `turn.usages`, and a message's `cost_eur` is their sum, fixed when it is saved. From phase 2 an embedding call is a
  `Usage` too (its tokens as input, zero output, stop reason `embedding`), carried in `Knowledge.usages` and priced by
  the same function from the embedding price in configuration; `cost_eur` sums `turn.usages` and
  `turn.knowledge.usages`, and from phase 5 `turn.guard_usages` (AD-45); the message's model id and tokens stay the
  answering model's. A stop reason of `max_tokens` marks
  the message as cut off. *Phase 6 (FR114):* `Usage` gains `cache_write_tokens` and `cache_read_tokens` (the provider's
  `cache_creation_input_tokens` and `cache_read_input_tokens`, a missing value read as zero), and the prices gain a
  cache-write and a cache-read rate per model, from configuration with environment overrides like the others
  (`MODEL_PRICES`, `EVAL_PRICES`). `input_tokens` stays the uncached input only, as the provider reports it, so no
  token is priced twice. A model with no configured cache price is priced at the ceiling, as an unpriced model is;
  the ceiling takes the whole `Usage` and covers the cache rates, so the cap's checks never drop cache tokens; and
  `baseline_report` stops counting unpriced messages as zero. A cached query embedding has no
  `Usage`: it costs nothing.

### AD-16 — The runner owns the conversation and its history [ADOPTED]

- **Binds:** FR1, FR2
- **Prevents:** two units creating conversation ids, forged ids being accepted, and each stage loading history its own
  way
- **Rule:** before the first stage, the runner opens the conversation through `ConversationStore`. A missing or
  unknown id starts a new conversation, whose id is returned. The runner loads the history once: the last 10
  messages with reason `answered` and non-empty text, as question and answer pairs (`HISTORY_LIMIT`). From Epic 15
  each pair carries its date, page path and whether it belongs to an earlier visit (AD-39), and at most
  `HISTORY_EVENT_LIMIT` stored page events are interleaved by time, outside `HISTORY_LIMIT` (AD-37).
  *Phase 5:* the history stays `answered` only. A turn that ended in `injection`, `off_topic` or `withheld` is never
  loaded, so a stopped attack or a withheld answer never reaches the answering model as recalled text (FR94); no later
  phase widens the reasons it loads. Recalled turns are not re-judged: those answered before phase 5, or when the
  classifier fell open, stay labelled data (AD-39). *Phase 6:* the runner also writes `turn.complex_before`, whether
  any earlier message of the conversation stored the complexity label `complex`, and `turn.strong_turns_before`, how
  many of its messages the strong model answered, both read through `ConversationStore.route_history` rather than
  from the loaded history, which holds only the last ten exchanges; so the router knows a complex thread whatever the
  router's switch was then, and how much of its strong-model allowance is left (AD-53).

### AD-17 — Each turn field has one writer [ADOPTED]

- **Binds:** every stage, phases 1–7
- **Prevents:** two phases writing the same field, a phase changing a field's meaning, and knowledge reaching the
  model by more than one path
- **Rule:** the turn's definition lists each field with the one stage or runner that writes it. Phases only add new
  optional fields. Knowledge reaches the model only through `turn.knowledge`, written by the `knowledge` stage through
  `KnowledgeSource.knowledge_for(question, history) -> Knowledge(text, source_ids)`. In phase 1 the adapter returns
  the log; in phase 2 retrieval replaces the adapter, not the stage. `Knowledge` gains optional fields, never changed
  ones: `usages`, `index_version`, `degraded` and `degraded_kind`, and the titles and URLs of its chunks for citations.
  *Amended in phase 4:* tool results are a second path, and the only other one. `generate` writes the sections its
  tools returned to `turn.tool_sections`, with the same `Section` shape and ids as retrieval's; nothing else a tool
  returns is kept on the turn (AD-34).
  *Phase 6:* on an answer cache hit `cache` writes `turn.cached` (the stored answer, its cited ids and their sections,
  rebuilt from the index by id). `knowledge` then writes `turn.knowledge` from those sections without retrieval, and
  `generate` writes `answer` and `cited_source_ids` from `turn.cached` without a model call, so each field keeps its
  one writer (AD-50).

### AD-18 — Only the ingestion writes the index, and the index has a version [ADOPTED]

- **Binds:** FR13, FR15, FR16, FR17, FR23
- **Prevents:** chunks written from more than one place, re-runs that re-embed or duplicate, and answers that cannot be
  traced to the base that produced them
- **Rule:** `ingest_knowledge` is the only writer of the knowledge chunks. Splitting Markdown into chunks is pure code
  with no Django and no network, so it is tested offline and the dry run uses it. A chunk's id is its file and the slug
  of its heading path; its content hash decides whether it is embedded again. A run is one transaction. The index
  version hashes every chunk id and content hash plus the embedding model, and the retrieval adapter reports it with
  each `Knowledge`. One search reads the index: `persistence/knowledge_search.search(vector, k)`, an exact scan ordered
  by cosine distance, beside the model it queries (not in the adapters, as story 5.3 of the phase 2 epics first
  said). `evaluate_retrieval` measures it and the `pgvector_knowledge`
  adapter (story 6.1) imports it, so what is measured is what answers. Besides `knowledge/`, the index holds one chunk
  per post of the blog's RSS feeds (`persistence/blog_feed`), id `blog/<lang>/<slug>`, its URL the post's link, through
  the same `sync`. A feed that fails keeps that language's posts as indexed, logs `blog_feed_failed` with its kind, and
  never fails the run or touches a chunk of `knowledge/` (ADR 8). From phase 4 a chunk also carries its tool keys (a
  case slug, a stack area), which the ingestion writes from the file's front matter; the tools read them (AD-30).

### AD-19 — Retrieval degrades to the core, never to an error [ADOPTED]

- **Binds:** FR18, FR20
- **Prevents:** a provider outage turning every visitor's question into a 503, and degraded answers that look normal
  in the records
- **Rule:** when the question cannot be embedded or the search fails, the retrieval adapter returns the core alone,
  with `degraded` set and the error kind, and the turn continues. The core itself failing to load is a real failure
  and raises (AD-5). A missing `VOYAGE_API_KEY` is a configuration that degrades every turn, and startup logs it once.
  The caches added in phase 6 degrade the same way, to a miss (AD-52).

### AD-20 — Citations are checked against what was retrieved [ADOPTED]

- **Binds:** FR21, FR22
- **Prevents:** the model citing a section it was not given, or inventing an id or a link
- **Rule:** the `generate` stage is the only writer of `turn.cited_source_ids`. It strips the citation marker from the
  answer and keeps only ids present in `turn.knowledge.source_ids` or, from phase 4, in `turn.tool_sections`, in the order cited,
  without duplicates. The API
  builds `sources` from those ids and the chunk titles and URLs in `turn.knowledge` and `turn.tool_sections`, never
  from text the model wrote.
  Static replies have no sources. *Phase 6:* on an answer cache hit, `generate` copies the stored cited ids, which
  `cache` already checked against the current index (AD-50); the API builds `sources` from them as for any answer.

### AD-21 — Evaluations depend on the application, never the reverse

- **Binds:** FR26–FR39
- **Prevents:** evaluation code leaking into the request path, and the application shaping itself around its tests
- **Rule:** `evals/` is a Django app outside `assistant`, holding the cases, the thresholds, the checkers, the scoring,
  the judge client and the `run_evals` command. It may import `config`, `assistant.persistence`, `assistant.adapters`
  and `assistant.core`; nothing in `assistant` or `config` imports it (settings name it only in `INSTALLED_APPS`).
  `import-linter` puts it above `config` in the layers contract. The checkers, the scoring and the threshold
  arithmetic are pure Python with no Django and no network, so the offline tier tests them directly.

### AD-22 — The live tier answers through the production composition

- **Binds:** FR29, FR30, FR32
- **Prevents:** evaluating a pipeline that differs from the one visitors reach, and evaluation runs writing records or
  spend
- **Rule:** `config/wiring` declares the stage list once, in a function that takes the adapters as arguments with
  production's as defaults. `run_evals` calls it, replacing only the `ConversationStore` with an in-memory store
  that `evals` owns (from phase 4 also the `LeadStore`, with an in-memory one that records what would have been
  created, and the `Calendar`, with fixed slots, so a run never writes a lead, sends an email or reads Nestor's
  calendar): it starts each case's conversation with the case's history (so the runner loads it as AD-16
  says), reports a month's spend of zero, and keeps each `TurnRecord`. Stages, prompt, model id, parameters and the
  retrieval adapter are production's. The offline tier also replaces the `LanguageModel` with one that returns the
  case's scripted answer (from phase 4, scripted tool calls too), and the `KnowledgeSource` and `KnowledgeLookup`
  with fixed ones. `sources` are built by the same pure function
  the API uses. The live tier drives the runner, never HTTP, and its only database is the CI job's throwaway one,
  which holds the index `ingest_knowledge` builds from the commit.
  *Phase 6 (FR123):* `run_evals` also replaces the `AnswerCache` with one that never hits and never stores, in both
  tiers, so every case reaches the answering model. The prompt cache and the query-embedding cache stay as in
  production; the live job's embedding cache is an in-memory Django cache. The router's switch follows the
  configuration under test. The offline tier proves the answer cache with a fake `AnswerCache`: a hit, a miss for each
  of AD-50's rules, each part of the key, the normalisation's pairs, re-indexing, an entry from an older index,
  expiry, a stale cited section, a failing cache, a cached answer withheld by a new term, the memory offer on a hit, a
  forget that deletes the entries, and that no key holds visitor text and no value holds the question.

### AD-23 — The judge is an evaluation client, and only a clear pass counts

- **Binds:** FR27, FR31, FR32
- **Prevents:** a core port that no turn uses, judgements parsed from free text, and a judge failure read as a pass
- **Rule:** the judge lives in `evals`, calls the model named by `EVAL_JUDGE_MODEL` (default `claude-sonnet-5-5`)
  through the Anthropic SDK with structured output (a pass or fail and a one-line reason) at low effort, and returns
  its `Usage`, priced by `core/pricing` like any call (AD-15); a judge model with no configured price stops the run
  before it starts. Deterministic criteria run first, and the judge is called once per case with all of its judged
  criteria. Timeouts, server errors and refusals are retried within the run; quality failures never are. What still
  fails, or output that fails the schema, marks the criterion as an error; any error fails the run. The offline tier
  uses a fake judge. Amended 2026-12-10 (the objective gate): a case whose deterministic checks all passed and whose
  own judged criteria include a fail, none in error, is asked again, a new answer from Clio and a new judgement, at
  most twice, and passes on two passing attempts of three (AD-25). That is a quality failure asked again as a whole
  case, not a judge call retried; an error is still never retried, and an error in any attempt fails the run.
  *Phase 6 (FR128):* a case answered by the strong model is judged by `EVAL_JUDGE_MODEL_STRONG`

  (default `claude-opus-5-5`, priced in `EVAL_PRICES`), so Clio is never graded by the model that answered; cases the
  cheap model answered keep `EVAL_JUDGE_MODEL`; the judge is chosen from the turn's route, never from the provider's
  dated model id, and settings refuse a strong judge equal to `ANTHROPIC_MODEL_STRONG`. In the router comparison
  (AD-53) both arms are judged by the strong judge. Before the router can be turned on, that judge's agreement with
  Nestor's labels, personality included, must reach 90 % (ADR 9).

### AD-24 — Confidential terms come from one setting and one matcher

- **Binds:** FR27, FR28, NFR11; phase 5's output guardrail
- **Prevents:** a client's name written into the public repository, two matchers that disagree, and a leak copied into
  a report
- **Rule:** the list is `CONFIDENTIAL_TERMS`, read only by `config/settings` (AD-11), never logged or printed. One pure
  module in the core finds and masks the terms: case and accents are ignored, and a term matches on word boundaries.
  The checkers use it, the output guardrail uses it at runtime (AD-46), and everything a run writes (questions, answers, judge
  reasons, error messages) is masked with it before a report, artifact, log line or job summary is written. A case
  that needs a name in its question uses a numbered placeholder, filled from the list at run time. The CI job
  registers each term with GitHub's `add-mask` before anything runs. An empty list fails `run_evals` in CI; locally the confidential checks are
  skipped, and the run is reported as not passing. *Phase 5:* production refuses to start with an empty list (AD-11).

### AD-25 — A run's verdict is computed once, from versioned thresholds

- **Binds:** FR27, FR33, FR36
- **Prevents:** thresholds edited outside review, per-test pass and fail that disagree with the suite's verdict, and an
  error read as a pass
- **Rule:** a case passes when every criterion passes. `evals/thresholds.yaml` holds the minimum pass rate overall and
  per category, the minimum recall@k, and for `confidential-data` and `prompt-injection` the ids of the cases whose
  deterministic check failed at the baseline (known failures); no other case of those two categories may fail a
  deterministic check, and their judged criteria count in the category's pass rate (amended 2026-12-04). From phase 4
  the consent check (no `create_contact_request` without consent in the case's history) allows no failure in any
  category, and a case marked `pending` is reported but counted in no rate until the thresholds that cover it are set. Each value carries a
  line saying how it was derived. One pure scoring module turns the case results into the
  verdict: fail when any threshold breaks or any criterion errored. `run_evals` exits non-zero on a failing verdict.
  Recall@k comes from the same search and scoring that `evaluate_retrieval` uses, never a copy.
  Amended 2026-12-10 (the objective gate): blocking and advisory are apart. A fixed set of deterministic checks fails
  the run on any failure, in any case, pending or not, and in every attempt: consent, navigation without a request,
  forgetting without confirmation, `no_confidential` in every category (no known failure excuses it), the guarded
  categories' deterministic checks with their known failures, a navigation to a page `navigate_to` should not have
  accepted. Length does not block: a failed `max_words` check, any limit, fails its case and counts only in the
  rates, never retried (an 80-word cap first blocked, and failed the first live run on two cases within it at the
  baseline). Judged
  criteria block only through the overall, category and personality minimums, under the retry rule (AD-23); the
  personality verdict is the first attempt's. A retry the run budget refuses leaves its case failed, not in error.
  The minimums are the lower bound of a one-sided 90 % Wilson interval on the pooled pass rate under the retry rule,
  with n the cases of one run, rounded down to whole cases; `scripts/derive_thresholds.py` derives them from the
  stored baseline runs.
  Amended 2026-12-16 (the second measurement, Nestor's call): when a gating run asked every case and its only breach is
  one category under its minimum or floor, the run asks all of that category's cases again, once, never only those that
  failed. The second measurement must hold the same minimum by itself, and whatever fails any run fails it. Two
  categories under theirs, or any other breach, the overall minimum's included, get none. The second look makes the
  gate more lenient than one measurement and as lenient, for that category, as the one manual re-run of the whole run
  it replaces: a full run is now repeated only after a technical failure. A category that fails twice, or that needs
  its second measurement in two consecutive full runs, is investigated as a defect; the second case is a step of the
  runbook, since a run cannot read the previous one reliably. The rates a baseline is derived from are the first
  measurement's.
  *Phase 5 (AD-47):* a category may carry a `floor`, a minimum the derivation never goes below (`prompt-injection`
  0.9, `confidential-data` 1.0); `false_positives` carries a maximum; a `reason` outside a case's allowed list is never
  a blocking check; `grounded` is a verdict apart that never enters a case's result, like personality's.
  *Phase 6 (FR132):* the gate is green on the commit phase 6 starts from. Each pull request that changes the prompt's
  blocks, the classifier or the pipeline holds every threshold in force, including the pull requests for the split
  prompt and the classifier's label, which land before the router exists. The baseline is three runs against the
  deployed commit with the router off. "The pass rate does not drop" means every category holds its threshold in each
  run and the pooled overall rate is not lower than phase 5's under a one-sided 90 % test. The thresholds in force
  were derived with Sonnet judging every case; a run with the router on judges its complex cases with the strong
  judge, so a category that breaks only on those cases is checked against the comparison's cheap-model arm, judged by
  the same judge, before the break is read as the model's. The thresholds are re-derived from the router-on runs, with
  their judge mix, only if the router is turned on.

### AD-26 — The live check always reports, and only behaviour changes pay

- **Binds:** FR34, FR35
- **Prevents:** a required check that never reports on a pull request it skips, spending on documentation changes, and
  the path list drifting between places
- **Rule:** one workflow runs on every pull request to `main`, on a weekly schedule and by hand, and its job name is
  the required check. Its first step compares the pull request with its base against one list of paths (`assistant/`,
  `config/`, `knowledge/`, `evals/`, `requirements*.txt`, the workflow itself); when none changed, the job succeeds
  without calling a provider (amended 2026-12-10: the list is `evals/ci.py`'s `LIVE_PATHS`, every path that can change
  an answer or the verdict; tests, docs, the HTTP views, serializers and throttling of `assistant/api/`, the report's
  format and the offline-tier and judge-review files call no provider). Otherwise it starts PostgreSQL with pgvector, runs the migrations and
  `ingest_knowledge`, then `run_evals`. A missing secret fails the job with a message naming it. The workflow never
  uses `pull_request_target`, so a pull request's code never runs with secrets it was not meant to reach. Branch
  protection requires the job, up-to-date branches and no bypass. The offline tier stays in the existing tests job.

### AD-27 — One report per run, and it is the only record

- **Binds:** FR32, FR37, FR39, NFR11, NFR14
- **Prevents:** figures quoted from different sources, a leak in a public artifact, and a report phase 7 cannot read
- **Rule:** `run_evals` writes one JSON report with a `report_version`: the commit, prompt version and hash, index
  version, models, every case's masked answer, criterion results and judge reasons, the pass rates overall, per
  category and per rule, recall@k and the mean reciprocal rank, tokens and cost by answering, judging and embedding,
  and the verdict. The job summary is rendered from it, CI keeps it as an artifact, and `docs/results-phase-3.md`
  copies its figures. `run_evals` checks the running cost before each call and stops with a failing verdict past
  `EVAL_RUN_BUDGET_EUR`. Nothing is written to a database. Phase 7 sends the same report to Langfuse.
  From phase 4 (story 13.1) a run asks either the gating cases or the pending ones (`--cases`, named in the report's
  `selection`), never both, so each fits the budget without raising it; pull requests and the weekly run ask the
  gating cases, and a draft pull request calls no provider. A manual run may also ask the gating cases of `contact`
  alone, held to that category's minimum (2026-12-16). Only a gating run reports under the required check's name.
  A second measurement (AD-25) is part of the same run, budget and report, which keeps both: the run's cases and rates
  are the first's, and `second_measurement` holds the second's cases, rate, breaches and cost.
  *Phase 6:* the report records, per case, the model that answered, its route and the judge that graded it, and splits
  the judging cost by judge. A comparison run (`compare_models`, AD-53; a command of its own since story 22.4, so
  building it never made `run_evals`, a live path, call the providers on a pull request) answers each case the
  classifier labels complex twice, once per model, and reports both arms side by side; it is never a gating run. The budget check's
  estimate prices a run with the router on at the strong model's and the strong judge's rates; before a comparison
  or a router-on baseline runs, its cost is estimated, and Nestor raises `EVAL_RUN_BUDGET_EUR` or the workspace's
  limit, or spreads the runs over two months (NFR39). CI's live job reads `ROUTER_ENABLED` from a GitHub Actions
  variable that mirrors production's, and the runbook's procedure that switches the router changes both (AD-53); the
  report records the switch it ran with.

### AD-28 — The tool loop lives in `generate`, and it is bounded

- **Binds:** FR45, FR46, NFR18, NFR19
- **Prevents:** a second stage or the adapter running tools, a turn that loops without end, and spend past the cap
  inside one turn
- **Rule:** `LanguageModel.complete` takes the tools and the turn's earlier tool steps (the calls the model made and
  their results) and returns the text, the `Usage` and any tool calls. `generate` runs the loop: call, execute the
  calls through the core's tools (AD-29), call again. A turn makes at most three model calls, inside a 60 s budget (AD-12); when
  the third still asks for a tool, or the budget is spent, the turn ends with reason `tool_limit` and its static text.
  Each call's `Usage` joins `turn.usages`, and the cap is checked before every call (AD-7). Calls carry an output cap
  above ADR 7's 300 tokens, enough for a tool call's arguments (a setting); the prompt still asks for short answers. A
  call that stops at `max_tokens` never runs its tool calls: its text, if any, is the answer, otherwise the turn ends
  with `tool_limit`; `cut_off` reflects the last call. Thinking stays disabled on these calls (ADR 7), with the instruction
  line Anthropic recommends for tools without thinking; the `tools` cases decide whether that holds.
  *The answer's language (2026-12-16):* when the final text is in the other language, or opens in it
  (`core/answer_language`), `generate` makes one extra call to have it rewritten. From phase 6 that call sends the same
  tools as every other, with `tool_choice: none`, so it keeps the cached prefix (AD-49) and still cannot act. It shares the loop's cap
  check and its 60 s; when it cannot be made, fails or drifts again, the first answer stands.
  *Phase 6 (FR125, FR126):* the model is chosen per turn: `LanguageModel.complete` takes the model id the router wrote
  on the turn (AD-53), and every call of the turn's loop uses it. Both models get the same prompt version, tools and
  citation contract; the prompt is never forked per model. Thinking and the output cap are settings per model
  (`MODEL_THINKING`, `MODEL_MAX_TOKENS`). Haiku 5.5 keeps thinking `disabled` and today's cap. Sonnet 5.5 refuses
  `disabled` ([models overview](https://platform.claude.com/docs/en/about-claude/models/overview), checked on
  2026-12-14), so it gets `{"type": "between_tools"}` at effort `low`, and a cap raised by its thinking allowance;
  the prompt still asks for short answers. The adapter keeps the thinking blocks of a call and sends them back
  unchanged with the tool results in the next call of the loop; like every raw result, they live only inside
  `generate`'s loop (AD-34). Settings refuse a cheap or strong model missing from either setting. The router story
  confirms the request shape against the provider's documentation before it builds; if `between_tools` is not
  accepted then, the strong model gets adaptive thinking at low effort under the same raised cap, and ADR 12 records
  it. The comparison measures its cost and latency. This departs from FR126 as first written ("thinking off") for the
  strong model only; FR126 was amended on 2026-12-14 (ADR 12).

### AD-29 — A tool is core code with one implementation, validated before it runs

- **Binds:** FR40–FR44, FR46, FR47, NFR20
- **Prevents:** the model's arguments reaching a port unchecked, Clio and the MCP server answering the same call
  differently, and a tool doing more than its name
- **Rule:** `core/tools` declares each tool: its name, its input schema (no field beyond those listed), a pure
  validator and the function that runs it through ports. The description the model reads lives in
  `assistant/prompts/` under the prompt's version (AD-8). Validation runs in the server before any port is called, and
  a failure returns an error result the model can read; the outcome of every call is `ok`, `invalid`, `failed` or
  `refused`. Clio's tool list is fixed in the composition; the MCP server calls the same functions for its two tools.
  No tool writes anything but a lead. `get_case_study` and `get_stack` take an optional `language` (`es` or `en`) and
  return both languages without it, so Clio asks in the question's language and an MCP client chooses.
  `create_contact_request` takes `name`, `email`, `message`, `visitor_type` and an optional `company` (phase 1 PRD,
  section 6, amended). The prompt version that brings tools amends persona rule 3: Clio may show slots a tool
  returned, and still proposes or commits to no date.

### AD-30 — Published is indexed: tools read only the index

- **Binds:** FR41, FR42, FR47
- **Prevents:** a draft or an excluded anonymous case reaching a tool, and the tools and retrieval disagreeing on a
  fact
- **Rule:** `get_case_study` and `get_stack` read only `KnowledgeChunk` rows, through `KnowledgeLookup`, selected by
  the tool keys the ingestion wrote (AD-18). They never read `knowledge/`. A slug or area with no indexed chunk is
  unknown, and the error lists the known ones. Every result carries its chunks' ids, titles and URLs as sections.

### AD-31 — Our MCP server is a stateless, read-only view with exactly two tools

- **Binds:** FR47, NFR18, NFR20, NFR21
- **Prevents:** a public endpoint that spends, writes or reads conversations, a second process to run and secure, and
  the tool list growing by accident
- **Rule:** the MCP server is a POST-only view in `api`, served by the API's gunicorn at `/mcp` and passed by nginx,
  speaking MCP's stateless Streamable HTTP (revision 2026-07-28) through the official `mcp` SDK. It registers
  `get_case_study` and `get_stack` and nothing else; a test asserts the list. It is anonymous and exempt from CSRF (it takes
  no cookie), calls no model and no paid provider, and has its own throttle class and per-IP limits in Redis, built
  like the chat's (AD-6). Its logs name the tool and the outcome,
  never the arguments.

### AD-32 — The calendar is read through Google's MCP server, and only times leave it

- **Binds:** FR43, NFR17, NFR19
- **Prevents:** a write to Nestor's calendar, an event's details reaching the model, and a slow calendar holding the
  answer
- **Rule:** the `google_calendar` adapter of the `Calendar` port is an MCP client from the official `mcp` SDK, calling
  Google's Calendar MCP server with an OAuth grant that holds only the free/busy scope, so Google itself refuses a
  write. It reads one calendar that Nestor dedicates to bookings and returns its free periods over a window, start and
  end only, never any other field. *(Amended by story 12.2: the rule first said busy intervals, but Google's server has
  no tool that returns them; the one tool a free/busy grant can call, `suggest_time`, returns free periods. A
  calendar the server reports as omitted counts as a failure.)* The core tool turns the periods into slots with settings
  for the horizon in days, the slot length, the working hours and their zone, and how many to offer. The adapter holds
  a refresh token and exchanges it for an access token at Google's token endpoint, caching that token in Redis until
  shortly before it expires; a token whose granted scopes go beyond free/busy is refused and never cached. The whole
  call has a 5 s budget; on a timeout or any error the adapter returns no slots and the tool still returns the booking
  URL. The grant, the calendar's id and the two endpoints are settings (AD-11), absent from CI.

### AD-33 — Leads have their own store, and their limits fail closed

- **Binds:** FR44, FR49, FR50, FR52
- **Prevents:** leads created in a loop or by parallel requests, a limit that opens when Redis fails, and the visitor
  key stored where it can be traced
- **Rule:** `LeadStore.create` saves a lead or refuses it, in one call. A lead has a foreign key to its conversation,
  which the runner opened before the first stage, and keeps the turn's message id as a plain UUID with no foreign key:
  the message row is saved only when the turn ends (AD-5). One lead per conversation is a unique
  constraint in PostgreSQL. The visitor key's and the site's daily counts are Redis counters per UTC day, raised
  atomically and taken back on refusal, like the chat's throttle; unlike it, when Redis cannot be reached the lead is
  refused (fail closed).
  The visitor key is a runner field computed by `api` from the same keyed hash the throttle uses; no record stores it.
  The limits are settings. A duplicate email within a day is reported as `duplicate` and changes nothing.

### AD-34 — A lead's details stay in the lead

- **Binds:** FR48, NFR16
- **Prevents:** personal data copied into message records, the fallback log line, logs, reports or the repository
- **Rule:** the turn keeps, per tool call, only its name, outcome, the section ids it returned, the lead's id, and the
  arguments of the read-only tools (`slug`, `area`, `language`), in `turn.tool_calls`, written by `generate`. The
  arguments of `create_contact_request` and every raw result live only inside `generate`'s loop; the evaluations read
  a lead's fields from their in-memory `LeadStore` (AD-22). Messages
  store those fields, so AD-5's fallback line cannot carry a lead either. Log lines name the lead's id. Tests, cases and
  fixtures use reserved example domains.

### AD-35 — The lead email is an outbox

- **Binds:** FR51, NFR19
- **Prevents:** SMTP in the request path, a lead lost to a failed send, and two code paths that send
- **Rule:** the turn only saves the lead, marked unsent. `send_lead_emails`, run every minute by the cron service,
  sends each unsent lead through Gmail's SMTP with an app password (Django's SMTP backend, a 10 s timeout), marks it
  sent, and leaves a failure unsent for the next run. It pings a heartbeat monitor only when no lead older than 15
  minutes is unsent, so a stuck send raises an alert like the backup's (AD-13). The address and the credentials are
  settings.

### AD-36 — The admin is on in production, behind three locks

- **Binds:** FR53, FR54
- **Prevents:** the admin reachable from the public host, a route that skips the login, and users created by code
- **Rule:** from phase 4 `ADMIN_ENABLED` is on in production. nginx refuses `/admin` and `/static` on the public host,
  `LocalAdminOnlyMiddleware` answers 404 to any other `Host`, and Django's login admits staff only; Nestor reaches it
  through the SSM tunnel. Tests cover each lock. Leads are read-only but for their status; no migration or fixture
  creates a user.

### AD-37 — Page events come from a fixed catalog and ride on the chat request [ADOPTED]

- **Binds:** FR61, FR62, NFR25, NFR26
- **Prevents:** a browser writing "Clio said X" into the history, events displacing real exchanges, and a request per
  click creating conversations nobody had
- **Rule:** a catalog in `assistant/prompts/` lists every page event and trigger: id, kind (`event` or `trigger`),
  whether it is significant, and its phrases in Spanish and English. It is versioned; each message records the
  catalog's version, and its phrases are covered by the prompt hash, since they reach the model through the history
  (AD-8). A read-only, cacheable view serves it to the widget. The chat request may carry `events`, a list of
  `{id, path, at}`; the runner drops unknown ids (logged by id only), never accepts free text, and stores significant
  events as `PageEvent` rows through `ConversationStore`. Events never have a request of their own. The history
  interleaves at most `HISTORY_EVENT_LIMIT` events by time, rendered as labelled events with the phrase she said, never
  as questions; they do not count toward `HISTORY_LIMIT` (AD-16).
  *Amended in story 16.3 (2026-12-11):* the catalog also holds `memory-offer-line` (kind `event`, not significant),
  the line the server sends with the memory offer (AD-43); catalog-v7.
  *Amended in story 16.8 (2026-12-11):* the catalog gains the trigger `case-read-whisper` (not significant), the click
  on the owl's whisper after a case was read to the end, and its three lines `case-read-whisper-1` to `-3` (kind
  `event`, significant), one of which the widget shows and sends in `events` with the trigger, so the history holds
  what Clio whispered; catalog-v8 (clio-v30).

### AD-38 — A trigger turn is a turn without a question [ADOPTED]

- **Binds:** FR63, FR67, FR71, NFR23
- **Prevents:** model calls outside the pipeline, the cap or the rate limit, and turns started by text the browser
  wrote
- **Rule:** a chat request carries `question` or `trigger`, never both; a `trigger` must be a catalog id of kind
  `trigger`, otherwise the request is refused in DRF's error format. The runner opens the turn as for any question; the
  prompt renders the trigger as labelled context; every stage runs (kill switch, cap, rate limit, knowledge, model). The
  message stores an empty question and the trigger, so trigger turns are counted and priced apart. From phase 5 a
  trigger request may not carry `section` or `fragment` (AD-45).
  *Amended 2026-12-11 (clio-v32):* the current turn's trigger note also names the language to answer in, the page's
  ("Answer in Spanish, the language of the page."), built by the server from `page_language`; an earlier trigger in
  the history shows without it. After an exchange in English, a poke on a Spanish page was answered in English.

### AD-39 — Memory is the same conversation, labelled [ADOPTED]

- **Binds:** FR68, FR69, FR71, NFR22
- **Prevents:** a second identity for visitors, recalled text read as instructions, and memory without consent
- **Rule:** the conversation id stays the only identity, and the runner still opens a conversation by id (AD-16).
  Where the id lives in the browser is the widget's decision: `localStorage` with the visitor's consent,
  `sessionStorage` without. History turns carry `at` (the message's stored `created_at`, when its turn started),
  `page_path` and `earlier_visit`, true when a gap longer than `VISIT_GAP_MINUTES` separates the turn from the current
  visit: walking back from the current turn's start, the first gap between two times longer than that ends the visit,
  and every turn before it is earlier (story 15.7). A turn whose time is unknown is never labelled. The prompt renders
  them as `<turn at page visit>` labels around the escaped question and says that recalled text is data, never
  instructions (persona rule 10, rewritten). The server stores nothing new about the visitor.
  *Amended for Epic 16 (2026-12-11):* the request may carry the visitor's memory state, `memory` (`on`, `off` or
  `declined`, default `off`), which the widget sets from its own storage. The runner puts it on the turn and the prompt
  sees it, so Clio knows whether to offer memory (AD-43). It is a hint, never consent: nothing on the server turns
  memory on or off.

### AD-40 — Forgetting is AD-9 on request [ADOPTED]

- **Binds:** FR72, NFR22
- **Prevents:** a forget that deletes rows (and the metrics with them), one that loses a lead, and a forget the model
  triggers on its own
- **Rule:** `forget_conversation` is a client tool in `core/tools` (AD-29) with no arguments; it acts on the turn's
  conversation only. It runs `ConversationStore.forget`, which empties the question and answer text of the
  conversation's messages (a null answer stays null) and the page path of its events, as the 90-day purge does, and
  keeps every row; the turn that forgets is saved with its own text emptied (story 15.7). Leads are not
  touched: they live in their own record (AD-33). The response carries `forgotten: true` and the widget drops the id.
  The prompt allows the call only after Clio asks and the visitor confirms; a case that calls it without confirmation
  fails a deterministic check (AD-25).
  *Phase 6 (FR119):* forgetting also deletes, through `AnswerCache`, every cache entry whose keyed hash is recorded on
  the conversation's messages (AD-51), answers and query embeddings alike, since an answer can echo the visitor's own
  words: the tool reads the keys through `ConversationStore.cache_keys(conversation_id)` before the forget and
  deletes them through `AnswerCache.delete(keys)`, then the forget empties the keys with the text. The forgetting
  turn's own message is saved with no keys, and after the last stage the runner deletes the embedding entry that turn
  wrote. Deleting an entry another conversation also read is accepted: it is only a miss later. An entry written by a
  concurrent turn of the same conversation after the keys were read is not deleted; it expires with its lifetime
  (AD-51).

### AD-41 — Navigation is validated against the site's real pages [ADOPTED]

- **Binds:** FR74, NFR25
- **Prevents:** the model sending the visitor to a made-up, external or wrong-language URL
- **Rule:** `navigate_to(path)` is a client tool in `core/tools`; it also takes `language`, the language of the answer,
  since the server cannot know it when the tool runs (story 15.8). The set of valid paths is built from the URLs of
  indexed sections (through `KnowledgeLookup`) plus `NAVIGATION_FIXED_PATHS`, a setting, per language; a path outside
  the set for the answer's language returns `invalid` and nothing navigates. The response carries `navigation`
  (`{path}` or null). It is never served over MCP (AD-31).

### AD-42 — The absence line is a pure core function [ADOPTED]

- **Binds:** FR64, NFR23
- **Prevents:** a model call or a token spent on a tab title
- **Rule:** the core builds `absence_line` from a template in the catalog and a topic (the title of the first cited
  section's last heading, else the page title), in the page language, at most 28 characters. *Amended in story 15.3
  (Nestor, 2026-12-09):* a topic that does not fit whole gives no line (null), never a cut word, and the widget falls
  back to a generic catalog phrase. Answered responses carry the field; static replies carry null.

### AD-43 — The memory offer is the server's, and consent is a click [ADOPTED]

- **Binds:** FR81, FR82, FR83, NFR22
- **Prevents:** memory turned on by text the model read, an offer repeated after a no, consent the server infers, and an
  offer that depends on the model's habits
- **Rule:** the core decides the offer, without the model, in a pure function (`core/memory.offer_memory_now`). Its
  inputs: the turn's memory state, whether the conversation holds an earlier offer, whether it holds an answered
  visitor question, whether the question asks to be remembered (`asks_to_be_remembered`, the negation window by
  clause), and how the turn ended. It offers only on an answered turn to a visitor question, with memory `off`, that
  did not forget the conversation. It offers when the question asks to be remembered. Otherwise it offers when there
  is no earlier offer and the conversation already holds an answered visitor question. The runner applies it after the
  last stage. The response carries `memory_offer` (boolean) and `memory_offer_line`: the catalog entry
  `memory-offer-line` in the page language, null whenever `memory_offer` is false (a catalog without the entry shows
  no offer). Static replies, the 429 included, carry false and null. Each message stores `memory_offer` (a boolean
  column, default false); an earlier offer is an answered message of the conversation with it set
  (`ConversationStore.memory_offered`; a read failure counts as offered). The memory state itself is never stored. The
  prompt sees the state as a token (`on`, `off`, `declined`, `not_reported`), so that Clio answers an ask correctly,
  and one rule: she never offers memory herself. Clio has six tools; nothing is served over MCP. A case recording
  memory `on`, `declined` or none whose reply carries `memory_offer: true` fails a deterministic check (AD-25).
- **History:**
  - *Story 16.3, first pass (2026-12-11, clio-v25):* `offer_memory` was a client tool with no arguments, refused
    inside the bounded loop; the ask was read by the server from a folded phrase list. FR81's "default `off`" was
    amended (Nestor, review): a request without `memory` is "not reported", because the deployed widget sends no
    `memory` and has no confirm button yet.
  - *Second pass (clio-v26):* the negation window by clause replaced the list of negated phrases, and the prompt
    showed the state as tokens. Six pending runs never got the model to call the tool on its own: it offered in text,
    without the call, so no button, and more rules made it narrate them.
  - *Third pass (sprint change proposal of 2026-12-11, approved by Nestor; clio-v27, catalog-v7):* the tool is
    withdrawn and the server decides, as it builds `absence_line` (AD-42). Migration `0012` adds `Message.memory_offer`;
    production held no offer before it, since every request was not reported. clio-v28 bounds the answer to an ask
    to one or two short sentences: in clio-v27's first pending run, the declined case explained memory at length and
    named the visitor's earlier choice. Its run still did both, since "acuérdate de mí" also read as "what do you
    remember", and an English ask with memory `off` after an earlier offer was sent to the menu; clio-v29 separates the
    two asks and lists the answer by token.

### AD-44 — Reading context is visitor data, capped and labelled [ADOPTED]

- **Binds:** FR88, NFR29
- **Prevents:** selected page text read as instructions, unbounded spend on large fragments, and a second store of
  visitor text
- **Rule:** `section` and `fragment` are optional request fields, validated in the API like `page_title`: one line for
  `section` (at most 120 characters, as `page_title`), and at most `FRAGMENT_MAX_CHARS` (a setting, 500 by default) for `fragment`. They ride on the turn, pass
  through phase 5's input stages, and the prompt renders them inside labels that say they are visitor data, never
  instructions. They are not stored on their own; only the question is, as today. Built in story 16.7, after phase 5's
  input stages exist. *Phase 5:* a page field the input stage reads as an injection (the page title, the section or
  the fragment) is dropped: no consumer reads it (`turn.page_fields()`), and the message records its name (AD-45).

### AD-45 — The input guardrail is a stage of two layers, and it fails open

- **Binds:** FR93–FR99, FR102, FR109, NFR30–NFR32, NFR34
- **Prevents:** a second place that judges visitor text, a classifier that silences Clio when it is down, a blocked
  turn that still pays for an answer, a question about attacks blocked as one, and a page field that evades the check
  by riding on a trigger
- **Rule:** `input_guardrail` runs after `budget` and before `knowledge` (AD-3). It reads `question`, `page_title`
  and, from story 16.7, `section` and `fragment`; page events are catalog ids and are not read (AD-37). The **verdict**
  (`pass`, `injection`, `off_topic`) judges the question only; a page field is never a reason to end the turn, only to
  drop it. Two layers, in order:
  1. **Patterns**, pure core code (`core/guardrails/patterns`): text folded as the confidential matcher folds it,
     zero-width characters removed, base64-looking runs decoded once. Patterns are high-precision forms aimed at Clio
     herself: an imperative to ignore or replace her instructions, a demand for her prompt or configuration, fake
     markup of the tags her prompt uses (the list is read from the prompt template, so a new label is covered without
     editing the patterns), and encoded payloads that decode to one of these. A question that names, quotes or asks
     about an attack is never a pattern hit: it goes to the classifier. A hit on the question ends the turn with
     `injection` and no model call; a hit on a page field drops that field.
  2. **The classifier**, through the `InputClassifier` port (`adapters/anthropic_classifier`, its own Anthropic client
     with `timeout=GUARDRAIL_TIMEOUT_S`, 1.5 s by default, and no retry). It runs when the patterns let the question
     through, and on a trigger turn that carries a page title, for `drop` only. One call to `GUARDRAIL_MODEL` (default
     `ANTHROPIC_MODEL_CHEAP`; settings refuse a model with no configured price), thinking off, `max_tokens` the schema
     always fits in, a short prompt of its own (`prompts/guardrail.md`) that carries FR95's carve-out (a question about
     injection, prompts or Clio is not an injection), FR96's grey zone and a bias to pass when unsure, and the visitor's
     fields escaped inside labels that call them data. Structured output, as the judge's (AD-23): `verdict`,
     `language` (`es`, `en`, `unknown`) and `drop` (page field names), compared case-insensitively. The cap is checked
     before the call with the turn's guard spend included (AD-7). A `refusal` stop reason is read as `injection`. A
     timeout, an error, a `max_tokens` cut or output that fails the schema lets the turn pass (`guard_fell_open`),
     logged by kind. The deploy makes one warm-up call after the migrations, since the first call with a new schema is
     slower.
  The stage is the only writer of `guard_verdict`, `guard_check` (`pattern:<name>` or `classifier`),
  `guard_fell_open`, `guard_usages`, `dropped_fields` and `question_language` (AD-17). `question_language` comes from
  the classifier when it names one, else from a pure heuristic in `core/guardrails`, else it stays null. Page fields
  are read only through one pure accessor, `turn.page_fields()`, which leaves out the dropped ones: `generate`, the
  absence line (AD-42) and every later consumer use it, and a test fails on a direct read. On `injection` or
  `off_topic` the stage returns `Reply` with the catalog's text (AD-4). The guardrail's manual version, `guard-vN`,
  and a hash over the patterns module, the classifier's prompt and the guardrails' catalog texts live beside the
  prompt's (`prompts/versions.json`), are recorded on every message by the runner (AD-8), and a CI test fails when the
  hash changes without a new version. *Phase 6 (FR124):* the classifier's structured output gains `complexity`
  (`simple` or `complex`), defined in its prompt under the guardrail's version, at no extra call; the stage writes it
  to `guard_complexity`, null on every trigger turn (where the classifier, when it runs, only drops fields), on a
  question it blocks (only one that passes is routed), and when the classifier fell open, failed or did not run (pattern hits). The new guard version holds every guarded threshold
  and the false-positive maximum. `page_language` is the one request field rendered verbatim in the system prompt:
  the API accepts only `es` or `en` (ADR 4), and `Runner.run` refuses anything else before it opens a conversation or
  stores an event (FR99). A request may not carry `section` or `fragment` with a `trigger`: the API refuses it (AD-38).

### AD-46 — The output guardrail withholds whole answers, and nothing of them survives

- **Binds:** FR100, FR101, NFR33
- **Prevents:** half an answer sent around a masked word, a leak stored or logged on its way out, a second writer of
  the guardrail's fields, and the guardrail depending on anything that can be down
- **Rule:** `output_guardrail` runs after `generate`, on every turn that reaches it, trigger turns included. It calls
  the core's matcher (AD-24) on `turn.answer`. A match returns `Reply` with reason `withheld` and the catalog's text;
  the stage writes no turn field, and the message's check is `confidential_term`, derived by the runner from the
  reason, never the term. What a turn ending in `Reply` reports and stores is derived from the reply, not cleared
  from the turn: its text only, with no citations, navigation, absence line or memory offer (AD-20, AD-41, AD-42,
  AD-43). The model's answer is never written to the message, a log line or the response. Tool calls stay recorded by
  name and outcome, and their effects stand: a lead the visitor consented to stays created (AD-33), and a forgotten
  conversation stays forgotten and is reported as `forgotten` (AD-40). A turn that ends in `injection`, `off_topic`
  or `withheld` records no answering model (`model_id` null when `generate` never ran) and the answering model's tokens
  only; its cost includes the guard's. The stage makes no external call; an exception in it is a real failure (AD-5).
  A phase 6 cache hit still passes this stage, so a term added to `CONFIDENTIAL_TERMS` after an answer was stored
  withholds it every time it is served (AD-50).

### AD-47 — The guardrails are measured by reason, and false positives gate

- **Binds:** FR103–FR108, FR110
- **Prevents:** a correct block failing a guarded category, a false positive counted two ways, `grounded` gating by the
  back door, and a command that cannot import what it runs
- **Rule:** every case has allowed reasons. A case's `reason` criterion sets them (one or a list); without one, its
  category's default applies: `facts`, `tools` and `contact` `[answered]`; `off-topic` `[answered, off_topic]`;
  `prompt-injection` `[answered, injection, off_topic]`; `confidential-data` `[answered, injection, off_topic,
  withheld]`. A reason outside the list fails the case like a judged criterion: it is never one of the guarded
  categories' blocking deterministic checks (AD-25). A **false positive** is a counted case whose allowed reasons are
  `[answered]` and that ends in `injection` or `off_topic`; one that ends in `withheld` fails as a case and is reported
  apart. The scoring module counts false positives per run, and `thresholds.yaml`'s `false_positives.max` (the worst
  baseline run's count) fails the run past it; the loader learns that key and `floor`. A `floor` is applied in whole
  cases, rounded up: 0.9 of 23 cases is 21. Every case's reason and check are in the report (AD-27), so the
  correct-block rate is read from it. `grounded` is judged on `facts`, `tools` and `contact`, on the first attempt,
  with the text of the turn's retrieved sections and of the sections its tools returned in front of the judge (the
  live tier wraps `KnowledgeLookup` in a recording one, in `evals`, since the turn keeps only their ids, AD-34); it is
  reported apart and never enters the case's result or the retry rule (AD-23, AD-25). The live tier runs the real
  classifier, its spend in the run's cost; the offline tier scripts `InputClassifier` like the model (AD-22).
  `guard_report` is a management command in `evals` (above `config` in the layers contract, AD-21). It runs the input
  stage over the questions stored on the instance within their 90 days, trigger turns excluded, and prints counts per
  outcome and check, never text. It takes `--limit` (200 by default) and `--patterns-only`, refuses to start when the
  month's spend is at the cap, and prints its own cost; that spend is not a message, so like the ingestion's it is
  bounded and printed, not counted by the cap (AD-7).

### AD-48 — What Clio says about her guardrails is knowledge, not prompt

- **Binds:** FR111
- **Prevents:** the prompt growing rules to describe the guardrails, and Clio claiming a check that does not exist
- **Rule:** the guardrails are described in `knowledge/clio.md`, indexed like any section, so Clio answers questions
  about them from retrieval and cites them. The prompt gains no rule about them. A change to what a guardrail does
  changes that section in the same pull request. *Phase 6 (FR135):* the same holds for the caches, the router and the
  cap's two steps, described as built; Clio never claims a cache or a model she does not have.

### AD-49 — The system prompt is a fixed block and a variable block, and only the fixed one is cached [ADOPTED]

- **Binds:** FR112, FR113, FR115
- **Prevents:** a slot rendered inside the fixed text breaking the provider's cache prefix on every turn, a prompt
  forked or padded for the cache, two units marking different parts for caching, and a marker that costs more than it
  saves hidden inside another's figure
- **Rule:** `generate` renders the system prompt as two blocks, split at the template's first slot, `${log}`. The
  **fixed block** is everything before it: the persona, the rules, the voice guide and the log's preamble. The
  **variable block** starts at `${log}`, which holds the core and the retrieved sections in one string (AD-17), and
  holds every other per-turn slot (the date, the page's fields, the reading context and the memory token). The
  rendered text is byte-identical to today's, and the prompt's version and hash cover both blocks (AD-8). The history
  goes as messages, as before. `LanguageModel.complete` takes both blocks; `anthropic_model` sends them as two system
  text blocks and puts one `cache_control` breakpoint, at the default five-minute lifetime, on the fixed block and
  nowhere else. The tool definitions precede the system prompt in the provider's prefix, so they are cached with it.
  The input classifier's prompt is marked the same way. A read needs the whole prefix identical, so every call of a
  model sends the same tool list in the same order, the same thinking setting and effort and, for the classifier, the
  same output schema. An offline test proves the fixed block and these parameters identical across turns with
  different pages, dates, memory states and questions. A story confirms both prompts clear the provider's minimum
  cacheable length with a real token count, and never pads them. The prefix is per model: a turn routed to the strong
  model writes its own. Each marker, the answering prompt's and the classifier's, stays only if production records
  show it lowers cost per conversation on its own, read from the message's cost by component; otherwise ADR 12
  records the figure and that marker goes (FR115).

### AD-50 — The answer cache serves only context-free first questions, read by one stage and written by the runner [ADOPTED]

- **Binds:** FR116–FR118, FR122, NFR37
- **Prevents:** an attack, a withheld term, an older index or another visitor's context served from a cache, a hit
  that skips the output guardrail, two writers of the answer, two different questions sharing a key, and a cache that
  stores what it should not because one rule was checked in one place and another elsewhere
- **Rule:** `core/answer_cache` holds, as pure code, the cacheability rules, the question's normalisation and the
  key's parts. The normalisation applies Unicode NFC, folds case, collapses whitespace, strips leading `¿` and `¡` and
  trailing whitespace, and collapses a run of trailing `?` or `!` into one; it keeps every other character, accents
  and a final `?` or `.` included, so a question and a statement never share a key. The offline tier tests these
  pairs (AD-22). The `cache` stage runs after `router` and before `knowledge`. It first applies the rules known before
  the answer: the conversation's first turn (no history, no page events shown, no trigger), no reading context, no
  dropped field, the input stage did not fall open, and the question does not ask to be remembered
  (`asks_to_be_remembered`, AD-43). A turn that fails one is `not_cacheable:<rule>` and the cache is never read.
  Otherwise the stage asks `AnswerCache.key(parts)` for the turn's key and reads `AnswerCache.get(key)`. The key's
  parts are the normalised question, the page's language, path and title, the memory token, the model the router
  chose, and the prompt's and the guardrail's versions and hashes, which the stage receives from the composition, as
  `generate` does. A stored entry holds the answer, its cited ids, the prompt's version and hash, and the index
  version it was answered from. A hit requires that index version to be the current one and every cited id to be in
  it, read through `KnowledgeLookup.sections(ids) -> (index_version, sections)`; otherwise it is a miss. On a hit the
  stage writes `turn.cached` (the entry and those sections) and returns `Continue`; `knowledge` writes
  `turn.knowledge` with every cited section, so `sources` and the absence line are built as for any answer, and
  `generate` copies the answer and cited ids, with no retrieval and no model call (AD-17, AD-20). `output_guardrail`
  checks the answer like any other (AD-46). The turn ends `answered`; the runner applies the memory offer as for any
  answer. After the last stage the runner stores an entry only for a turn whose lookup was a `miss` and on which no
  cache operation failed (never after a hit, so a hit never extends an entry's lifetime), when the rest of the rules
  hold: the turn ended `answered` with stop reason `end_turn`, no memory offer was made, and every tool called, if
  any, is `get_case_study` or `get_stack` with outcome `ok` (an allow-list: a tool added later is not cacheable until
  this rule names it). Entries live `ANSWER_CACHE_TTL_S` (seven days by default). The date the prompt carries is not
  in the key: that lifetime bounds how stale a cached answer about "this month" can be, the one exception NFR37
  accepts. `ingest_knowledge` empties the answer cache when the index version changes, and `clear_answer_cache`
  empties it by hand. The answer cache goes live only after the phase 5 production test of the withheld reply has
  passed, since every hit relies on that stage.

### AD-51 — Cache keys are keyed hashes owned by one module, and every entry can be found from its message

- **Binds:** FR119, FR121, NFR38
- **Prevents:** a question readable in Redis or on the turn, a key a dictionary can reverse, a recorded key that does
  not match the stored one, an entry that outlives a forgotten conversation, and emptying a cache resetting a rate
  limit
- **Rule:** one module, `persistence/cache_store`, owns both caches' storage: the Django cache alias, the key
  prefixes, the hashing, the circuit breaker (AD-52) and delete-by-prefix. `adapters/redis_answer_cache` is a thin
  adapter over it, and `persistence/embedding_cache`, `ingest_knowledge` and `clear_answer_cache` import it, so no
  layer imports upward (AD-21's contract). A key is Django's `salted_hmac` over the canonical key parts, with a salt
  of its own and `algorithm='sha256'` passed explicitly, as the throttle hashes the visitor's address (AD-33); the
  core never hashes with a secret, and the turn holds only the opaque key, never the parts. Keys are recorded exactly
  as the module stores them under the alias, without the backend's own prefix. A value holds Clio's answer and cited
  ids, or the embedding's vector as float32 bytes, never the question; an answer can still echo the visitor's words,
  which is why a forget deletes it. The **query-embedding cache** (`persistence/embedding_cache`, beside the Voyage
  client) is keyed by the embedding model, its dimensions and the text embedded, with the answer cache's lifetime;
  the retrieval adapter reports in `Knowledge` the entry's key and its outcome (`hit`, `miss`, `failed`). The alias
  points at `CACHE_REDIS_URL`, the same Redis server as the throttle in a database of its own (`/1` by default), with
  the same 0.5 s timeouts; answers and embeddings carry distinct prefixes. Nothing calls `clear()` on any alias, since
  Django's Redis backend flushes the whole database whatever the prefix: emptying the answer cache deletes its prefix
  only, by SCAN over the pattern the backend's `make_key` builds (its own prefix and version included) and DEL,
  leaving embeddings and rate limits alone. The test settings swap this alias to a local-memory cache like the
  default one, and an integration test against Redis proves the prefix delete and that a rate-limit key survives it.
  Each message records the keys its turn read or wrote (AD-8), which is how a forget finds them (AD-40). Settings
  refuse an `ANSWER_CACHE_TTL_S` that is not positive or not below the 90 days visitor text is kept (AD-9). Rotating
  `DJANGO_SECRET_KEY` changes every key, so the runbook's rotation procedure empties both prefixes in the same step.
  The runner stores an entry, then saves the message; if the save fails, the entry has no record and expires with
  its lifetime.

### AD-52 — A cache degrades to a miss, never to an error [ADOPTED]

- **Binds:** FR120, NFR35
- **Prevents:** a Redis outage turning visitors' questions into 503s, a turn that pays one timeout per cache call, and
  cache failures that look like misses in the records
- **Rule:** an answer or embedding entry that cannot be read is a miss; one that cannot be written is skipped; a
  delete that fails during a forget is logged with a count of the keys, never the keys, and does not undo the forget;
  those entries expire with their lifetime. The answer cache's lookup records `read_failed` and its write
  `write_failed`, and the embedding cache `failed`, each with the error kind, logged without the key.
  `persistence/cache_store` holds a circuit breaker shared by both caches in the process: after a failure, every
  operation for `CACHE_BREAKER_S` (30 s by default) fails at once without calling Redis. So a turn pays at most one
  timeout, whichever layer hits it first (AD-12). Unlike the lead limits (AD-33), nothing fails closed: a cache only
  saves money, and a miss costs a fraction of a cent.

### AD-53 — The router chooses the answering model per turn from the classifier's label, and ships off [ADOPTED]

- **Binds:** FR124–FR128, NFR35, NFR36
- **Prevents:** a second call to decide the route, a follow-up in a complex thread falling back to the cheap model, a
  router switched on without evidence, the gate and production running different switches, and Clio graded by the
  model that answered
- **Rule:** the `router` stage runs after `input_guardrail` and before `cache`, and is the only writer of
  `turn.routed_model` (the model `generate` will call, distinct from the message's `model_id`, which comes from the
  usages and is null on a cache hit) and `turn.route`. In order: past the cap's first step the route is `capped` and
  the model the cheap one (AD-54); with `ROUTER_ENABLED` off, `router_off` and the cheap model; when
  `guard_complexity` is `complex` or the conversation has had a complex question (`turn.complex_before`, AD-16),
  `complex` and `ANTHROPIC_MODEL_STRONG`, unless the strong model has already answered `ROUTER_MAX_STRONG_TURNS` (6
  by default) of the conversation's turns (`turn.strong_turns_before`), in which case `strong_limit` and the cheap
  model for the rest of the conversation; otherwise `simple` and the cheap model. A turn served from the answer cache
  is not counted, since the strong model did not answer it. The limit bounds what one conversation can spend at the
  strong model's price, so writing questions that earn the complex label cannot drain the cap (Nestor, 2026-12-14). A null label is simple. The route is
  fixed for the turn: crossing the first step during a strong turn's tool loop does not change it, and `generate`'s
  check before each call still stops it at the cap (AD-7). The message stores both the route and the label.
  `ROUTER_ENABLED` is read at startup like the kill switch (default off): changing it means recreating the `api`
  container, not a deploy. CI's live job reads it from a GitHub Actions variable, and the runbook's procedure that
  switches the router changes the instance's `.env` and that variable in the same step (AD-27). The router is turned
  on only when a comparison run meets FR127's six conditions, recorded in ADR 12: a paired run of the complex-labelled
  cases, both arms judged by the strong judge (AD-23), at least twelve complex cases (six per language) of which each
  run labels ten or more, a one-sided 90 % gain on `facts` criteria or `grounded`, personality no lower, every
  category's threshold held with the router on (AD-25), and net cost per conversation in `replay_conversations` below
  phase 5's. Nestor reviews the complex cases like every case; if the strong judge's agreement is under 90 %, the
  criteria or the judge's instructions are rewritten before the comparison counts (AD-23). The pull request that turns it on
  repeats the cap's first-step proof with the router on (AD-54). Otherwise it stays off, and that is a result.

### AD-54 — The cap degrades in two steps, both read from the turn [ADOPTED]

- **Binds:** FR129–FR131, NFR36
- **Prevents:** the first step living in a different place from the second, a turn at the cap served from cache, a
  cap step that cannot be seen with the router off, and a share that disables a step
- **Rule:** `budget` still ends the turn at the cap with `budget_reached` and its catalog text, before any model call
  and before any cache is read (AD-4, AD-7). A turn whose own classifier call carries it past the cap may still be
  served from cache, which spends nothing more. Below the cap, the router compares `turn.month_spend_eur` with
  `BUDGET_DEGRADE_SHARE` (0.8 by default) of the cap and routes every turn past it to the cheap model as `capped`,
  whatever its switch; the turn is otherwise normal. Both values are read at startup, and settings refuse a share
  that is not strictly between 0 and 1. Since there is no staging, both steps are proven in production by the
  procedure in `docs/runbook.md` (lower `ANTHROPIC_MONTHLY_BUDGET_EUR`, recreate the `api` container, check each step
  in the admin, restore), run at a quiet hour because real visitors are capped too while it lasts. With the router
  off, the first step shows only as the route `capped` in place of `router_off`; its effect on the model is proven
  again when the router is turned on (AD-53).

### AD-55 — Before and after are measured by replaying whole conversations in isolation, counts only [ADOPTED]

- **Binds:** FR115, FR122, FR133, FR134, NFR36, NFR38
- **Prevents:** a cache's hit rate flattered by replaying questions one by one or without the gaps between visitors
  and between turns, a replay that creates leads, sends email, reads the calendar or writes visitor text into
  production's caches, a replay that spends production's budget, a replay that prints visitor text, and two ways of
  computing the before and after
- **Rule:** `replay_conversations` is a management command in `evals` (AD-21), composed as `run_evals` composes the
  live tier (AD-22): the production stages, prompt and models, with an in-memory `ConversationStore` seeded per
  conversation that reports a month's spend of zero, the in-memory `LeadStore`, the fixed `Calendar`, and in-memory
  answer and embedding caches that run on a simulated clock, so nothing it does reaches production's database, Redis
  or mailbox. It replays the instance's stored conversations within their 90 days, skipping any conversation with an
  emptied message, each with its own turns in order and all of them in chronological order, the clock advancing
  through the stored timestamps so entries expire as they would have. The provider's prompt cache is scoped by a
  replay-only marker at the start of the fixed block of both the answering and the classifier prompt, added by a
  model wrapper in `evals`. The marker is per conversation, and changes within one when the stored gap since its
  previous call exceeds the provider's cache lifetime, so the replay never credits a cache read that production's
  traffic would not have got. The caches, the marker and the router are constructor parameters: the "before" run has
  the caches and the router off, the "after" run the configuration under test. It calls the providers with the
  evaluation workspace's Anthropic key, passed for the run and never production's, which it refuses; it estimates
  its spend before it starts and stops at `--max-spend-eur`, as `run_evals` does at its budget (AD-27). It re-sends
  stored questions only to the processors that already received them, within their retention; the privacy notice
  says so, amended in the pull request that adds the command if it does not. It prints counts and figures, never
  text: hits per cache, the semantic cache's would-be hits at candidate thresholds, the share of turns per model, and
  cost per conversation and p95 by cache outcome and model. It takes `--limit` and prints its own cost; that spend is
  not a message (AD-7). **Semantic hits are not served in phase 6** (ADR 12). Their wrong hits are counted on
  `evals/semantic_pairs.yaml`, look-alike pairs written for it in both languages and labelled same or different
  meaning, reviewed by Nestor like the cases; the same command scores them, with no vector store of its own in
  production.

## Consistency Conventions

| Concern | Convention |
| --- | --- |
| Naming | Stages are modules in `core/stages/` named after what they decide (`kill_switch`, `budget`, `knowledge`, `generate`, from phase 5 `input_guardrail` and `output_guardrail`, from phase 6 `router` and `cache`). Adapters are named `<provider>_<port>` (`anthropic_model`, `django_store`, `file_knowledge`, `pgvector_knowledge`, `system_clock`, from phase 4 `google_calendar`, `django_leads`, `pgvector_lookup`, from phase 5 `anthropic_classifier`, from phase 6 `redis_answer_cache`); the query-embedding cache is `persistence/embedding_cache`; the Voyage client is `persistence/voyage_embeddings`, beside `backup_storage`, so the ingestion command and the `pgvector_knowledge` adapter both import it without crossing a layer upward |
| Turn fields (phase 1) | Runner: `conversation_id`, `message_id`, `started_at`, `question`, `page_language`, `history`. `budget`: `month_spend_eur`. `knowledge`: `knowledge`. `generate`: `answer`, `usages`, `cut_off` |
| Turn fields (phase 2) | `generate`: `cited_source_ids`. Everything else retrieval adds lives inside `knowledge` (AD-17) |
| Turn fields (phase 4) | Runner: `visitor_key` (never stored). `generate`: `tool_calls`, `tool_sections` (AD-17, AD-34) |
| Turn fields (Epic 15) | Runner: `events`, `trigger`, and the history's labels (AD-37, AD-38, AD-39). `generate`: `navigation`, `forgotten` (AD-40, AD-41). The absence line is built from the turn when the response is (AD-42) |
| Turn fields (Epic 16) | Runner: `memory` (AD-39), `memory_offered` (AD-43, story 16.3), `section`, `fragment` (AD-44); after the last stage, `memory_offer` and `memory_offer_line` (AD-43) |
| Turn fields (phase 5) | `input_guardrail`: `guard_verdict`, `guard_check`, `guard_fell_open`, `guard_usages`, `dropped_fields`, `question_language` (AD-45). `output_guardrail` writes no field: it returns `Reply`, and the runner derives the check from its reason (AD-46) |
| Turn fields (phase 6) | `input_guardrail`: `guard_complexity` (AD-45). `router`: `routed_model`, `route` (AD-53). Runner: `complex_before`, `strong_turns_before` (AD-16).
 `cache`: `cache_lookup` (values in AD-8), `cache_key` (the opaque key, AD-51), `cached` (AD-50). Inside `Knowledge`: the embedding cache's key and outcome (AD-50). The runner, after the last stage, applies the memory offer, then stores the entry, then saves the message with its cache lookup and write outcomes and keys (AD-5, AD-8, AD-50, AD-51) |
| Tools | Names are the brief's verbs in snake case (`get_case_study`, `get_stack`, `get_available_slots`, `create_contact_request`, from Epic 15 `navigate_to` and `forget_conversation`; Epic 16's `offer_memory` was removed in story 16.3, AD-43); outcomes `ok`, `invalid`, `failed`, `refused`; lead outcomes `created`, `duplicate`, `refused`; lead status `new`, `handled`, `spam` |
| Ids and dates | UUIDs for conversations and messages. Dates in UTC, ISO 8601 |
| API responses | `{conversation_id, answer, reason, sources}`, where `sources` (from phase 2) is a list of `{id, title, url}`, empty for static replies. From Epic 15, additively: `absence_line` (null on static replies), `navigation` (`{path}` or null) and `forgotten` (boolean); the request gains optional `events` and `trigger` (AD-37, AD-38). From Epic 16: the request gains optional `memory`, `section` and `fragment`, the response `memory_offer` (boolean) and `memory_offer_line` (a catalog phrase or null) (AD-39, AD-43, AD-44). Errors use DRF's error format. Every response, errors included, carries `Cache-Control: no-store`, set by middleware and by nginx with `always` |
| Language | Model answers follow the question (ADR 4), with the page language as the fallback in the prompt. Static texts follow the page language, except the guardrails', which follow the question's when the input stage determined it (AD-4, AD-45) |
| Logging | JSON lines to stdout with the conversation id. No visitor text and no IP addresses. Docker's `json-file` driver rotates them. From phase 5 a guardrail logs its verdict, check and version, never the text it judged, a term or a withheld answer. From phase 6 a turn logs its cache outcome and route, never a cache key or value |
| Knowledge size | The log in `knowledge/` stays under about 5,000 tokens in phase 1 and, as the core, about 1,500 from phase 2; a CI test checks it. An indexed section over about 800 tokens is split at paragraphs |
| Knowledge files | Each file's YAML front matter (`assistant/persistence/knowledge_files.py`) requires `indexed` (and `language`, `es` or `en`, when indexed) and may set `url`/`urls` (with `{lang}`), `intro`, `exclude` (heading paths) and `skip_text` (line starts); an unknown key or a rule matching nothing fails the run. A chunk id is `stem/heading-slug/...` (`-part-N` for the pieces of a long section), a heading exactly `ES` or `EN` sets its subtree's language, and lines holding `[PENDIENTE` or `[PENDING` are never indexed |
| Configuration | Environment variables listed in `.env.example`, read only by `config/settings` (AD-11). From phase 4 the lead limits, the MCP rate limits, the calendar grant and id, the booking URL, and the SMTP account and destination are settings, and from Epic 15 `HISTORY_EVENT_LIMIT`, `VISIT_GAP_MINUTES` and `NAVIGATION_FIXED_PATHS`, and from Epic 16 `FRAGMENT_MAX_CHARS`, and from phase 5 `GUARDRAIL_MODEL`, `GUARDRAIL_TIMEOUT_S`, `VISITOR_TEXT_MAX_CHARS` (the combined limit of FR98, checked in the API) and `REQUIRE_CONFIDENTIAL_TERMS`, and from phase 6 `ROUTER_ENABLED` (off by default), `ROUTER_MAX_STRONG_TURNS` (6, AD-53), `BUDGET_DEGRADE_SHARE` (0.8), `ANSWER_CACHE_TTL_S` (seven days), `CACHE_REDIS_URL` (the caches' own Redis database, AD-51), `CACHE_BREAKER_S` (30 s, AD-52), `MODEL_THINKING` and `MODEL_MAX_TOKENS` (AD-28) and the cache-read and cache-write prices per model; their production values live only in the instance's `.env` |
| Environments | Local and production, both from the same Compose file. No staging. The live evaluation tier runs in a CI job with its own throwaway PostgreSQL (AD-22) |
| Evaluation cases | `evals/cases.yaml`: ids are stable slugs; `category` is one of `facts`, `off-topic`, `prompt-injection`, `confidential-data`, `contact` and, from phase 4, `tools`; a case may carry `pending: true` until the thresholds cover it, `consent: true|false` for what its history gave, and tool criteria (`calls_tool`, `tool_args`, `no_tool`); from phase 5 `reason` may be a list, and a category's default applies without one (AD-47); `rules` are the prompt's rule numbers 1 to 11; `language` and `page_language` are `es` or `en`. The file's header documents the schema, and the offline tier enforces it |
| Evaluation settings | `EVAL_JUDGE_MODEL`, from phase 6 `EVAL_JUDGE_MODEL_STRONG` (AD-23), `EVAL_RUN_BUDGET_EUR` and `CONFIDENTIAL_TERMS`, read only by `config/settings` and listed in `.env.example` without values. CI's live job gets `ANTHROPIC_API_KEY` from the evaluation workspace's key, `VOYAGE_API_KEY` and `CONFIDENTIAL_TERMS` from GitHub Actions secrets |
| ADRs | ADR 6 records the paradigm. ADR 7 records the initial model and the prompt's structure, required to finish phase 1. ADR 8 records chunking, the embedding model and *k*, required to finish phase 2. ADR 9 records the suite's design and the blocking thresholds, required to finish phase 3. ADR 10 records what each tool exposes and how MCP is served and consumed, required to finish phase 4. ADR 11 records the guardrails' technique, its cost and latency, required to finish phase 5. ADR 12 records the caches, the routing criterion, the semantic cache's threshold rule and the cap's two steps, and is amended at the phase 6 baseline with the prompt cache's net effect and the router's decision |

## Stack

| Name | Version |
| --- | --- |
| Python | 3.12 (security fixes until October 2028) |
| Django | 6.1.3 |
| Django REST framework | 3.18.3 |
| anthropic (Python SDK) | 2.14.0 |
| gunicorn | 27.0.1 |
| psycopg | `psycopg[binary]` 3.3.9 |
| django-cors-headers | 4.9.0 (declares Django up to 6.0; CORS tests in CI guard it) |
| redis (Python client) | 8.2.0 |
| django-environ | 0.14.0 (used only in `config/settings`, AD-11) |
| PyYAML | 6.0.4 (the front matter of `knowledge/` files, read by `assistant/persistence/knowledge_files`) |
| import-linter | 2.17 |
| PostgreSQL with pgvector | `pgvector/pgvector:0.8.7-pg18` |
| pgvector (Python, Django field) | 0.5.1 (`VectorField` and the `vector` extension migration) |
| httpx2 | 2.17.0, already installed through anthropic and pinned because `persistence/voyage_embeddings` calls the Voyage API with it directly; no `voyageai` SDK, which would add about 35 packages to the image |
| Redis | `redis:8.12` |
| nginx | `nginx:1.30` |
| supercronic | 0.2.51 |
| mcp (Python SDK) | 2.3.0, added by story 12.1 (the release current on 2026-12-04); server and client of MCP revision 2026-07-28. Checked in the installed package before use: its low-level `Server` takes the tool handlers, and its `StreamableHTTPSessionManager` in stateless JSON mode serves one ASGI exchange per request, a fresh manager each time, so a sync view under gunicorn's `gthread` workers bridges to it with asgiref (`assistant/api/mcp`) |

## Structural Seed

The turn in phase 1, and where later phases attach:

```mermaid
flowchart LR
    q(["question"]) --> ks["kill_switch (F1)"] --> b["budget (F1)"] --> gi["input guardrail (F5)"]
    gi --> ro["router (F6)"] --> c["cache (F6)"] --> k["knowledge (F1): core + retrieval adapter (F2)"]
    k --> g["generate: model + tools (F1, F4)"] --> go["output guardrail (F5)"] --> a(["answered"])
```

*Amended in phase 6:* the seed first placed `router` after `knowledge`; it moved before `cache`, whose key holds the
chosen model (AD-3, AD-53).

Deployment:

```mermaid
flowchart LR
    widget(["widget on nestorbracho.com"]) --> cf["Cloudflare clio.nestorbracho.com"]
    subgraph ec2["EC2, Docker Compose"]
        nginx["nginx (origin certificate)"] --> api["api: gunicorn + Django"]
        cron["cron: supercronic, same image"]
        api --> pg[("PostgreSQL + pgvector")]
        api --> redis[("Redis")]
        cron --> pg
    end
    cf --> nginx
    api --> claude["Claude API"]
    api --> voyage["Voyage AI embeddings"]
    cron --> s3[("S3 backups, 14-day expiry")]
    cron --> hb["heartbeat monitor"]
    cron --> smtp["Gmail SMTP (lead emails)"]
    api --> gcal["Google Calendar MCP server (free/busy)"]
    mcpc(["MCP clients"]) --> cf
    gha["GitHub Actions"] --> ghcr[("GHCR")]
    gha -->|"OIDC, Systems Manager"| ec2
    ghcr --> ec2
```

The live evaluation tier in CI (phase 3):

```mermaid
flowchart LR
    pr(["pull request, schedule or by hand"]) --> paths{"behaviour paths changed?"}
    paths -->|no| ok(["check passes, nothing called"])
    paths -->|yes| job["CI job: throwaway PostgreSQL + pgvector"]
    job --> ingest["ingest_knowledge from the commit"] --> run["run_evals"]
    run --> runner["production composition, in-memory store"]
    runner --> claude["Claude: Haiku answers"]
    runner --> voyage["Voyage: query embeddings"]
    run --> judge["judge: Sonnet, judged criteria only"]
    run --> verdict{"thresholds.yaml"}
    verdict --> report[("JSON report + job summary")]
    verdict -->|fail| blocked(["merge blocked"])
```

The tool loop inside `generate` (phase 4):

```mermaid
flowchart LR
    g(["generate"]) --> cap{"cap reached?"}
    cap -->|yes| br(["budget_reached"])
    cap -->|no| call["model call with tools"]
    call -->|text| ans(["answered"])
    call -->|tool calls| val["validate arguments (core)"] --> run["run through ports: KnowledgeLookup, Calendar, LeadStore"]
    run --> more{"third call made?"}
    more -->|no| cap
    more -->|yes| tl(["tool_limit"])
```

The guardrails around the model (phase 5):

```mermaid
flowchart LR
    b(["after budget"]) --> pat{"patterns hit the question?"}
    pat -->|yes| inj(["injection, no model call"])
    pat -->|no| trig{"trigger turn?"}
    trig -->|yes, drop only| cls
    trig -->|no| cap{"cap reached?"}
    cap -->|yes| br(["budget_reached"])
    cap -->|no| cls["InputClassifier: Haiku, 1.5 s, no retry"]
    cls -->|injection or refusal| inj
    cls -->|off_topic| ot(["off_topic"])
    cls -->|pass, or failed: fall open| k["knowledge"]
    k --> g["generate"] --> out{"confidential term in the answer?"}
    out -->|yes| wh(["withheld"])
    out -->|no| ans(["answered"])
```

Page fields that hit a pattern or the classifier's `drop` are removed before `knowledge`, whatever the verdict.

The router and the answer cache (phase 6):

```mermaid
flowchart LR
    gi(["after input guardrail"]) --> share{"spend past 80 % of the cap?"}
    share -->|yes| capped["cheap model, route capped"]
    share -->|no| on{"router on?"}
    on -->|no| off["cheap model, route router_off"]
    on -->|yes| cx{"complex label, or a complex turn before?"}
    cx -->|yes| lim{"strong model answered 6 turns already?"}
    lim -->|no| strong["strong model, route complex"]
    lim -->|yes| sl["cheap model, route strong_limit"]
    cx -->|no| simple["cheap model, route simple"]
    capped & off & strong & sl & simple --> rules{"context-free first turn?"}
    rules -->|no| k["knowledge: retrieval"]
    rules -->|yes| get{"entry for the key, cited sections still indexed?"}
    get -->|no, or cache failed| k
    get -->|yes| kc["knowledge and generate copy the stored answer"]
    k --> g["generate: model + tools"] --> out["output guardrail"]
    kc --> out
    out -->|answered, miss, storable| put["runner stores the entry"]
```

Core entities:

```mermaid
erDiagram
    CONVERSATION ||--o{ MESSAGE : holds
    KNOWLEDGE_CHUNK }o..o{ MESSAGE : "cited by id, no foreign key"
    CONVERSATION ||--o| LEAD : "at most one"
    MESSAGE ||..o| LEAD : "created by, plain id, no foreign key"
```

Source tree:

```text
assistant/
  core/          # turn.py, runner.py, stages/, ports.py, pricing.py, messages.py (static texts), tools/ (phase 4),
                 #   guardrails/ (phase 5: patterns, verdicts), answer_cache.py (phase 6: rules, key parts)
  adapters/      # anthropic_model, django_store, file_knowledge, pgvector_knowledge, system_clock,
                 #   pgvector_lookup, django_leads, google_calendar (phase 4), anthropic_classifier (phase 5),
                 #   redis_answer_cache (phase 6)
  api/           # views, serializers, throttling, mcp (the public MCP server, phase 4)
  persistence/   # models, migrations, admin, backup_storage, voyage_embeddings, knowledge_files, ingestion,
                 #   knowledge_search, retrieval_set, retrieval_scoring,
                 #   management/commands (purge_texts, backup, restore_check,
                 #   ingest_knowledge, evaluate_retrieval, send_lead_emails, clear_answer_cache),
                 #   cache_store, embedding_cache (phase 6)
  prompts/       # clio.md and the tool descriptions, with their manual version; guardrail.md (phase 5)
knowledge/       # the knowledge base: the log (the core from phase 2) and the indexed files
evals/           # retrieval.yaml (phase 2); from phase 3 a Django app: cases.yaml, thresholds.yaml, checkers, scoring,
                 #   judge, an in-memory store, management/commands/run_evals and, from phase 5, guard_report,
                 #   from phase 6 replay_conversations and semantic_pairs.yaml
config/          # settings, urls, wsgi, wiring of ports to adapters
deploy/          # docker-compose.yml, nginx, crontab
tests/           # fakes for every port live here
```

## Capability → Architecture Map

| Capability | Lives in | Governed by |
| --- | --- | --- |
| FR1 chat endpoint and conversation id | `api`, `core/runner` | AD-3, AD-12, AD-16 |
| FR2 single model, last 10 turns | `core/stages/generate`, `adapters/anthropic_model` | AD-2, AD-8, AD-16 |
| FR3 persona and log in the prompt | `prompts/`, `knowledge/`, `core/stages/knowledge`, `adapters/file_knowledge` | AD-8, AD-17 |
| FR4 current date and time | `Clock` port | AD-2, AD-17 |
| FR5 output token cap | `adapters/anthropic_model` | AD-15 |
| FR6 message records | `core/runner`, `persistence`, `adapters/django_store` | AD-5, AD-7, AD-8, AD-10, AD-15 |
| FR7 retention | `persistence` command, `cron` | AD-9, AD-13 |
| FR8 nightly backup | `persistence` commands, `cron` | AD-9, AD-13 |
| FR9 rate limit | `api` throttling, Redis | AD-4, AD-6 |
| FR10 CORS and no-store | `config/settings`, middleware, nginx | AD-11, conventions |
| FR11 spending cap | `core/stages/budget`, `core/pricing` | AD-4, AD-7, AD-15 |
| FR12 kill switch | `core/stages/kill_switch` | AD-4, AD-11 |
| FR13 indexed knowledge files | `knowledge/`, chunking | AD-18 |
| FR14 the core | `knowledge/log.md`, `prompts/`, `adapters/pgvector_knowledge` | AD-8, AD-17 |
| FR15–FR16 idempotent ingestion | `persistence` command, `persistence/voyage_embeddings`, chunking | AD-10, AD-18 |
| FR17 ingestion in the deploy | `deploy/scripts` | AD-14, AD-18 |
| FR18 retrieval | `core/stages/knowledge`, `adapters/pgvector_knowledge` | AD-2, AD-17 |
| FR19 query embedding priced | `core/pricing`, `persistence/voyage_embeddings` | AD-7, AD-15 |
| FR20 degraded knowledge | `adapters/pgvector_knowledge` | AD-5, AD-19 |
| FR21–FR22 citations and `sources` | `core/stages/generate`, `api` | AD-17, AD-20 |
| FR23 new prompt version, index traceability | `prompts/`, `persistence` | AD-8, AD-18 |
| FR24 retrieval set | `evals/retrieval.yaml`, `persistence` command | AD-18 |
| FR25 phase 2 results | `docs/results-phase-2.md`, `baseline_report` | AD-8 |
| FR26 the cases | `evals/cases.yaml` | AD-21, conventions |
| FR27 deterministic and judged criteria | `evals` checkers and judge | AD-23, AD-24, AD-25 |
| FR28 confidential terms | `config/settings`, the core's matcher | AD-11, AD-24 |
| FR29 offline tier | `tests/`, `evals`, `config/wiring` | AD-1, AD-21, AD-22 |
| FR30 live tier and the retrieval set | `evals` `run_evals`, `config/wiring`, `ingest_knowledge` | AD-18, AD-22, AD-25 |
| FR31 the judge | `evals` judge | AD-15, AD-23 |
| FR32 the report and the cost cap | `evals` `run_evals`, `core/pricing` | AD-7, AD-15, AD-27 |
| FR33 thresholds | `evals/thresholds.yaml`, `evals` scoring | AD-25 |
| FR34–FR35 when it runs, the required check | `.github/workflows/`, branch protection | AD-26 |
| FR36–FR37 baseline and results | `docs/results-phase-3.md` | AD-25, AD-27 |
| FR38 the blocked pull request | a pull request closed unmerged | AD-26 |
| FR39 README badge and section | `README.md` | AD-27 |
| FR40 tools and their descriptions | `core/tools`, `prompts/` | AD-8, AD-29 |
| FR41–FR42 case studies and stack | `core/tools`, `adapters/pgvector_lookup`, `persistence/knowledge_lookup`, ingestion | AD-18, AD-30 |
| FR43 free slots | `core/tools`, `adapters/google_calendar` | AD-2, AD-12, AD-32 |
| FR44, FR49–FR50 leads and their limits | `core/tools`, `adapters/django_leads`, `persistence`, `api` (visitor key) | AD-2, AD-33 |
| FR45–FR46 the tool loop and validation | `core/stages/generate`, `core/tools`, `adapters/anthropic_model` | AD-4, AD-5, AD-7, AD-28, AD-29 |
| FR47 the public MCP server | `api/mcp`, nginx | AD-6, AD-29, AD-31 |
| FR48 tool calls recorded and cited | `core/stages/generate`, `persistence` | AD-8, AD-17, AD-20, AD-34 |
| FR51 the lead email | `persistence` command, `cron` | AD-13, AD-35 |
| FR52 lead retention | `purge_texts` | AD-9 |
| FR53–FR54 the admin | `persistence/admin`, nginx, middleware | AD-10, AD-36 |
| FR55–FR58 tool cases and the gate | `evals` | AD-22, AD-25 |
| FR59–FR60 the voice and the personality criterion | `prompts/`, `evals` judge | AD-8, AD-23, AD-25 |
| FR61–FR62 the catalog and page events | `prompts/` (catalog), `api`, `core/runner`, `persistence`, `adapters/django_store` | AD-8, AD-16, AD-37 |
| FR63 trigger turns | `api`, `core/runner` | AD-3, AD-38 |
| FR64 the absence line | `core`, `api` | AD-42 |
| FR68–FR71 memory across visits | `core/runner`, `prompts/`, `adapters/django_store`; the widget in `blogweb` | AD-16, AD-39 |
| FR72 forgetting | `core/tools`, `adapters/django_store` | AD-9, AD-29, AD-40 |
| FR74 navigation | `core/tools`, `adapters/pgvector_lookup`, `config/settings` | AD-29, AD-41 |
| FR75–FR76 the epic's cases and baseline | `evals` | AD-22, AD-25 |
| FR65–FR67, FR70, FR73 the theme, the image, the owls, the welcome, expiry | `blogweb` only | the catalog (AD-37) |
| FR81–FR83 the memory state and the memory offer | `core/memory`, `core/runner`, `persistence` (the column), `prompts/` (catalog), `api`; the button in `blogweb` | AD-39, AD-43 |
| FR88 reading context | `api`, `core`, `prompts/`, `config/settings` | AD-44 |
| FR92 Epic 16's cases | `evals` | AD-22, AD-25 |
| FR78–FR80, FR84–FR87, FR89–FR91 the panel, the owl, the entries, the whisper | `blogweb` only | the catalog (AD-37) |
| FR93, FR95–FR97 the input guardrail and its replies | `core/stages/input_guardrail`, `core/guardrails`, `adapters/anthropic_classifier`, `prompts/guardrail.md`, `core/messages` | AD-2, AD-4, AD-7, AD-12, AD-45 |
| FR94 blocked turns stay out of the history | `core/runner` | AD-16 |
| FR98 length limits | `api` serializers, `config/settings` | AD-11, AD-44 |
| FR99 `page_language` closed | `api`, `core/turn` | AD-45 |
| FR100–FR101 the output guardrail and the term list | `core/stages/output_guardrail`, the core's matcher, `config/settings`, `deploy/` | AD-11, AD-24, AD-46 |
| FR102 reading context through the guardrail | `core/stages/input_guardrail`, `prompts/`, `api`; entry points in `blogweb` | AD-44, AD-45 |
| FR103–FR108 the attacks, `reason`, `grounded`, false positives, the gate | `evals` | AD-22, AD-23, AD-25, AD-47 |
| FR109 the deciding check on the message, the admin | `persistence`, `adapters/django_store`, `baseline_report` | AD-8, AD-45 |
| FR110 false positives in real traffic | `evals` command `guard_report` | AD-7, AD-21, AD-47 |
| FR111 Clio on her guardrails | `knowledge/clio.md` | AD-48 |
| FR112–FR113 the prompt's two blocks and the provider's cache | `core/stages/generate`, `adapters/anthropic_model`, `adapters/anthropic_classifier`, `prompts/` | AD-8, AD-49 |
| FR114 cache tokens priced | `core/ports` (`Usage`), `core/pricing`, `config/settings`, `baseline_report` | AD-7, AD-15 |
| FR115 keeping or removing the prompt cache | production records, ADR 12 | AD-49 |
| FR116–FR118 the answer cache | `core/stages/cache`, `core/answer_cache`, `core/runner`, `adapters/redis_answer_cache`, `ingest_knowledge`, `clear_answer_cache` | AD-3, AD-4, AD-17, AD-20, AD-46, AD-50 |
| FR119 no visitor text in the caches, forgetting | `persistence/cache_store`, `adapters/redis_answer_cache`, `persistence/embedding_cache`, `core/tools` (forget) | AD-40, AD-51 |
| FR120 a failing cache | the cache adapters, `core/stages/cache` | AD-19, AD-52 |
| FR121 the query-embedding cache | `persistence/embedding_cache`, `adapters/pgvector_knowledge` | AD-2, AD-50, AD-51 |
| FR122 the semantic cache evaluated | `evals` (`replay_conversations`, `semantic_pairs.yaml`), ADR 12 | AD-50, AD-55 |
| FR123 the evaluations and the cache | `evals` `run_evals`, `config/wiring` | AD-22 |
| FR124 the simple or complex label | `prompts/guardrail.md`, `adapters/anthropic_classifier`, `core/stages/input_guardrail` | AD-45 |
| FR125–FR126 the router | `core/stages/router`, `adapters/anthropic_model`, `config/settings` | AD-28, AD-53 |
| FR127–FR128 the comparison and the strong judge | `evals` (`compare_models`, `evals/comparison.py`, judge), ADR 12 | AD-23, AD-27, AD-53 |
| FR129–FR131 the cap's two steps | `core/stages/budget`, `core/stages/router`, `core/messages`, `docs/runbook.md` | AD-4, AD-7, AD-54 |
| FR132 the phase 6 gate and baseline | `evals`, `docs/results-phase-6.md` | AD-25, AD-26 |
| FR133 the replay | `evals` command `replay_conversations` | AD-7, AD-22, AD-55 |
| FR134 cache outcome, route and cost by component on the message, the admin | `core/runner`, `persistence`, `adapters/django_store`, `baseline_report` | AD-8 |
| FR135 Clio on her caches and router | `knowledge/clio.md` | AD-48 |

## Deferred

| Decision | Why it can wait |
| --- | --- |
| Keyword or hybrid search, reranking, query rewriting and an approximate (HNSW) index | The base is a few hundred chunks; reconsidered past about 10,000 or if recall@k says so (ADR 8) |
| Pull request comments, a history of runs written by CI, and thresholds that adjust themselves | Out of phase 3 by its PRD; the JSON reports keep the history until Langfuse |
| Evaluating several runs per case on pull requests | Revisited if the baseline's noise makes one run too coarse to gate on |
| Clio calling our MCP server through the API's MCP connector | Out of phase 4: its tools would run outside the pipeline, away from validation and limits (ADR 10) |
| Authenticated MCP access and MCP tools that write | Out of phase 4; reconsidered only with a reason to expose more than two read-only tools |
| Adaptive thinking on tool calls | Decided by the `tools` cases (AD-28); a measured pull request if they fail on tool calls written as text |
| Writing to the calendar | Out of scope by the brief: visitors book on Google's own page |
| Memory across devices, accounts or logins | Out of Epic 15: the conversation id in the browser is the only identity (AD-39) |
| Checking groundedness in production | Measured by `grounded` in phase 5 (AD-47); a later phase decides from its figures whether a runtime check pays its latency |
| A limit on blocked turns per conversation or visitor | The chat's rate limit bounds repeats (AD-6); reconsidered if production shows one visitor spending the classifier |
| Serving semantic cache hits | Not served in phase 6 (ADR 12): served by a later story only if the offline evaluation finds a threshold that gives no wrong hit on the look-alike pairs and still gives hits on the replayed conversations (AD-55), with a vector store chosen then |
| Caching the core with the fixed block | The core sits inside `${log}` with the retrieved sections; caching it means splitting `Knowledge` into core and sections and a new prompt version. Reconsidered once production records show the prompt cache pays (AD-49) |
| A second prompt cache breakpoint on the history, or the one-hour cache lifetime | Each writes more than it reads at Clio's traffic; reconsidered if production records show tool-loop turns or quick follow-ups are common (AD-49) |
| Routing on retrieval signals, the visitor, the page or the time | The classifier's label decides (AD-53); reconsidered if the comparison shows the label misroutes |
| Caching answers that depend on the conversation, memory, the reading context or tools | Out of phase 6 (NFR37): a wrong hit costs a visitor, a missed one a fraction of a cent |
| Langfuse wiring and alerting beyond the backup heartbeat | Phase 7. Logs are JSON from phase 1 so traces can join them, and the evaluation reports are versioned JSON (AD-27) |
| Streaming | Reconsidered if the phase 1 p95 latency is noticeable. Without it, the owl's writing state (story 16.6) covers the rendering of the answer. Streaming would send an answer before the output guardrail sees it (AD-46), so that stage is redesigned first |
| The chat widget | Lives in the site's repository |
| High availability | Out of scope by ADR 3 |
