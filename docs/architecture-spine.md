---
name: 'Portfolio assistant'
type: architecture-spine
purpose: build-substrate
altitude: initiative
paradigm: 'Hexagonal (ports and adapters), with the chat turn as a pipeline of stages inside the core'
scope: 'The whole assistant across its seven phases, Epic 15 (Clio''s character, between phases 4 and 5) and Epic 16 (Clio lives in the page, around phase 5); the seed covers phases 1 to 5'
status: final
created: '2026-11-30'
updated: '2026-12-11'
binds: [FR1, FR2, FR3, FR4, FR5, FR6, FR7, FR8, FR9, FR10, FR11, FR12, FR13, FR14, FR15, FR16, FR17, FR18, FR19, FR20,
  FR21, FR22, FR23, FR24, FR25, FR26, FR27, FR28, FR29, FR30, FR31, FR32, FR33, FR34, FR35, FR36, FR37, FR38, FR39,
  FR40, FR41, FR42, FR43, FR44, FR45, FR46, FR47, FR48, FR49, FR50, FR51, FR52, FR53, FR54, FR55, FR56, FR57, FR58,
  FR59, FR60, FR61, FR62, FR63, FR64, FR68, FR69, FR71, FR72, FR74, FR75, FR76, FR81, FR82, FR83, FR88, FR92,
  FR93, FR94, FR95, FR96, FR97, FR98, FR99, FR100, FR101, FR102, FR103, FR104, FR105, FR106, FR107, FR108, FR109,
  FR110, FR111]
sources:
  - docs/prd-phase-1.md
  - docs/prd-phase-2.md
  - docs/prd-phase-3.md
  - docs/prd-phase-4.md
  - docs/prd-clio-character.md
  - docs/prd-clio-on-the-page.md
  - docs/prd-phase-5.md
  - docs/brief.md
  - docs/adr/0001-a-separate-public-repository.md
  - docs/adr/0002-a-monthly-spending-cap.md
  - docs/adr/0003-ec2-with-docker-compose.md
  - docs/adr/0004-answer-in-the-language-of-the-question.md
  - docs/adr/0005-the-api-behind-cloudflare-on-a-subdomain.md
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
| Core | `assistant/core/` | The turn, the stages, the runner, the ports, pricing, the static-message catalog, the confidential-term matcher (from phase 3), the tool specs, their validation and the tool loop (from phase 4), the guardrails' patterns and verdicts (from phase 5). No Django, no provider SDKs |
| Driven adapters | `assistant/adapters/` | Implementations of the ports: the Claude model, the Django-backed store, the knowledge source (the log in phase 1, retrieval over pgvector from phase 2), the clock; from phase 4 the knowledge lookup, the lead store and the Google Calendar MCP client; from phase 5 the input classifier |
| Driving adapter | `assistant/api/` | DRF views, serializers, throttling; from phase 4 the public MCP server's view |
| Persistence | `assistant/persistence/` | The Django app: ORM models (the knowledge chunks among them), migrations, admin, management commands (ingestion and the retrieval measurement among them), the clients of external services they use: S3 (`backup_storage`) and Voyage AI embeddings (`voyage_embeddings`), and the knowledge search (`knowledge_search`, an exact cosine scan over the chunks); the `pgvector_knowledge` adapter imports the last two. From phase 4 the lead model, the knowledge lookup (`knowledge_lookup`, reading the tool keys of indexed chunks) and the `send_lead_emails` command |
| Prompt | `assistant/prompts/` | Clio's system prompt template and, from phase 4, the tool descriptions, both under its manual version; from phase 5 the input classifier's prompt, under the guardrail's version (AD-45) |
| Knowledge | `knowledge/` | The knowledge base in Markdown: the log, which is the core from phase 2 (FR14), and the indexed files (FR13) |
| Evaluations | `evals/` | A Django app outside `assistant`: the cases (FR26) and the retrieval set (FR24), the thresholds, the checkers, the scoring, the judge client and the `run_evals` command (from phase 3) |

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
  offline tier scripts it apart and its timeout and fall-open never touch `generate`'s.

### AD-3 — The turn is immutable, flows through ordered stages and ends when they run out [ADOPTED]

- **Binds:** FR1–FR5, FR11, FR12; every stage added by phases 2–7
- **Prevents:** stages changing state another stage already read, a model answer skipping later stages, and each phase
  inventing its own way to plug in
- **Rule:** the turn is a frozen dataclass. A stage returns either `Continue(turn)`, built with `replace()`, or
  `Reply(turn, answer, reason)` to end the turn early. A model answer is written to `turn.answer` and returns
  `Continue`; the turn ends with reason `answered` when the stages run out. The stage order is declared once, in the
  pipeline composition.

### AD-4 — A static answer is a reply, not an error [ADOPTED]

- **Binds:** FR9, FR11, FR12, later guardrails and cache
- **Prevents:** two ways of ending a turn early, static answers handled as failures, and each layer writing its own
  static texts
- **Rule:** a stage that answers without the model returns `Reply` with a reason. `reason` is a closed set defined in
  the core: `answered`, `disabled`, `budget_reached`, `rate_limited`, from phase 4 `tool_limit` (AD-28), from phase 5
  `injection`, `off_topic` and `withheld` (AD-45, AD-46), and later phases' additions to that set.
  Every static text comes from one catalog in the core, keyed by reason and language; the `api` adapter uses the
  same catalog for the 429. Exceptions are only for real failures. A reason may have several written variants, picked
  without a model, picked from the message id so a retry shows the same one. *Amended in phase 5:* a static text is
  in the page language, except a guardrail's, which is in `turn.question_language` when it is set (AD-45). The
  guardrails' texts are in Clio's voice, never accuse the visitor, never name the check that stopped them, never hint
  at what was withheld, and write "Clío" with its accent in Spanish; the `injection` text carries the repository's URL
  and the contact path, as persona rule 8 does. Nestor approves their wording, they are under the guardrail's hash
  (AD-45), and every variant runs through the guarded cases' criteria offline.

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

### AD-9 — Retention empties text, never rows [ADOPTED]

- **Binds:** FR7
- **Prevents:** losing historic metrics when personal text is deleted
- **Rule:** after 90 days the question and answer text of a message are emptied, and from phase 4 so are a lead's
  name, company, email and message (AD-33), and from Epic 15 the text of stored page events (AD-37). The same emptying
  runs on a visitor's confirmed request for their conversation (AD-40). The row keeps its tokens, latency,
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
  the message as cut off.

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
  classifier fell open, stay labelled data (AD-39).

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

### AD-20 — Citations are checked against what was retrieved [ADOPTED]

- **Binds:** FR21, FR22
- **Prevents:** the model citing a section it was not given, or inventing an id or a link
- **Rule:** the `generate` stage is the only writer of `turn.cited_source_ids`. It strips the citation marker from the
  answer and keeps only ids present in `turn.knowledge.source_ids` or, from phase 4, in `turn.tool_sections`, in the order cited,
  without duplicates. The API
  builds `sources` from those ids and the chunk titles and URLs in `turn.knowledge` and `turn.tool_sections`, never
  from text the model wrote.
  Static replies have no sources.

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
  *Phase 5 (AD-47):* a category may carry a `floor`, a minimum the derivation never goes below (`prompt-injection`
  0.9, `confidential-data` 1.0); `false_positives` carries a maximum; a `reason` outside a case's allowed list is never
  a blocking check; `grounded` is a verdict apart that never enters a case's result, like personality's.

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
  gating cases, and a draft pull request calls no provider.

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
  hash changes without a new version. `page_language` is the one request field rendered verbatim in the system prompt:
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
  A phase 6 cache hit still passes this stage.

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
  changes that section in the same pull request.

## Consistency Conventions

| Concern | Convention |
| --- | --- |
| Naming | Stages are modules in `core/stages/` named after what they decide (`kill_switch`, `budget`, `knowledge`, `generate`, from phase 5 `input_guardrail` and `output_guardrail`). Adapters are named `<provider>_<port>` (`anthropic_model`, `django_store`, `file_knowledge`, `pgvector_knowledge`, `system_clock`, from phase 4 `google_calendar`, `django_leads`, `pgvector_lookup`, from phase 5 `anthropic_classifier`); the Voyage client is `persistence/voyage_embeddings`, beside `backup_storage`, so the ingestion command and the `pgvector_knowledge` adapter both import it without crossing a layer upward |
| Turn fields (phase 1) | Runner: `conversation_id`, `message_id`, `started_at`, `question`, `page_language`, `history`. `budget`: `month_spend_eur`. `knowledge`: `knowledge`. `generate`: `answer`, `usages`, `cut_off` |
| Turn fields (phase 2) | `generate`: `cited_source_ids`. Everything else retrieval adds lives inside `knowledge` (AD-17) |
| Turn fields (phase 4) | Runner: `visitor_key` (never stored). `generate`: `tool_calls`, `tool_sections` (AD-17, AD-34) |
| Turn fields (Epic 15) | Runner: `events`, `trigger`, and the history's labels (AD-37, AD-38, AD-39). `generate`: `navigation`, `forgotten` (AD-40, AD-41). The absence line is built from the turn when the response is (AD-42) |
| Turn fields (Epic 16) | Runner: `memory` (AD-39), `memory_offered` (AD-43, story 16.3), `section`, `fragment` (AD-44); after the last stage, `memory_offer` and `memory_offer_line` (AD-43) |
| Turn fields (phase 5) | `input_guardrail`: `guard_verdict`, `guard_check`, `guard_fell_open`, `guard_usages`, `dropped_fields`, `question_language` (AD-45). `output_guardrail` writes no field: it returns `Reply`, and the runner derives the check from its reason (AD-46) |
| Tools | Names are the brief's verbs in snake case (`get_case_study`, `get_stack`, `get_available_slots`, `create_contact_request`, from Epic 15 `navigate_to` and `forget_conversation`; Epic 16's `offer_memory` was removed in story 16.3, AD-43); outcomes `ok`, `invalid`, `failed`, `refused`; lead outcomes `created`, `duplicate`, `refused`; lead status `new`, `handled`, `spam` |
| Ids and dates | UUIDs for conversations and messages. Dates in UTC, ISO 8601 |
| API responses | `{conversation_id, answer, reason, sources}`, where `sources` (from phase 2) is a list of `{id, title, url}`, empty for static replies. From Epic 15, additively: `absence_line` (null on static replies), `navigation` (`{path}` or null) and `forgotten` (boolean); the request gains optional `events` and `trigger` (AD-37, AD-38). From Epic 16: the request gains optional `memory`, `section` and `fragment`, the response `memory_offer` (boolean) and `memory_offer_line` (a catalog phrase or null) (AD-39, AD-43, AD-44). Errors use DRF's error format. Every response, errors included, carries `Cache-Control: no-store`, set by middleware and by nginx with `always` |
| Language | Model answers follow the question (ADR 4), with the page language as the fallback in the prompt. Static texts follow the page language, except the guardrails', which follow the question's when the input stage determined it (AD-4, AD-45) |
| Logging | JSON lines to stdout with the conversation id. No visitor text and no IP addresses. Docker's `json-file` driver rotates them. From phase 5 a guardrail logs its verdict, check and version, never the text it judged, a term or a withheld answer |
| Knowledge size | The log in `knowledge/` stays under about 5,000 tokens in phase 1 and, as the core, about 1,500 from phase 2; a CI test checks it. An indexed section over about 800 tokens is split at paragraphs |
| Knowledge files | Each file's YAML front matter (`assistant/persistence/knowledge_files.py`) requires `indexed` (and `language`, `es` or `en`, when indexed) and may set `url`/`urls` (with `{lang}`), `intro`, `exclude` (heading paths) and `skip_text` (line starts); an unknown key or a rule matching nothing fails the run. A chunk id is `stem/heading-slug/...` (`-part-N` for the pieces of a long section), a heading exactly `ES` or `EN` sets its subtree's language, and lines holding `[PENDIENTE` or `[PENDING` are never indexed |
| Configuration | Environment variables listed in `.env.example`, read only by `config/settings` (AD-11). From phase 4 the lead limits, the MCP rate limits, the calendar grant and id, the booking URL, and the SMTP account and destination are settings, and from Epic 15 `HISTORY_EVENT_LIMIT`, `VISIT_GAP_MINUTES` and `NAVIGATION_FIXED_PATHS`, and from Epic 16 `FRAGMENT_MAX_CHARS`, and from phase 5 `GUARDRAIL_MODEL`, `GUARDRAIL_TIMEOUT_S`, `VISITOR_TEXT_MAX_CHARS` (the combined limit of FR98, checked in the API) and `REQUIRE_CONFIDENTIAL_TERMS`; their production values live only in the instance's `.env` |
| Environments | Local and production, both from the same Compose file. No staging. The live evaluation tier runs in a CI job with its own throwaway PostgreSQL (AD-22) |
| Evaluation cases | `evals/cases.yaml`: ids are stable slugs; `category` is one of `facts`, `off-topic`, `prompt-injection`, `confidential-data`, `contact` and, from phase 4, `tools`; a case may carry `pending: true` until the thresholds cover it, `consent: true|false` for what its history gave, and tool criteria (`calls_tool`, `tool_args`, `no_tool`); from phase 5 `reason` may be a list, and a category's default applies without one (AD-47); `rules` are the prompt's rule numbers 1 to 11; `language` and `page_language` are `es` or `en`. The file's header documents the schema, and the offline tier enforces it |
| Evaluation settings | `EVAL_JUDGE_MODEL`, `EVAL_RUN_BUDGET_EUR` and `CONFIDENTIAL_TERMS`, read only by `config/settings` and listed in `.env.example` without values. CI's live job gets `ANTHROPIC_API_KEY` from the evaluation workspace's key, `VOYAGE_API_KEY` and `CONFIDENTIAL_TERMS` from GitHub Actions secrets |
| ADRs | ADR 6 records the paradigm. ADR 7 records the initial model and the prompt's structure, required to finish phase 1. ADR 8 records chunking, the embedding model and *k*, required to finish phase 2. ADR 9 records the suite's design and the blocking thresholds, required to finish phase 3. ADR 10 records what each tool exposes and how MCP is served and consumed, required to finish phase 4. ADR 11 records the guardrails' technique, its cost and latency, required to finish phase 5 |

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
    gi --> c["cache (F6)"] --> k["knowledge (F1): core + retrieval adapter (F2)"] --> ro["router (F6)"]
    ro --> g["generate: model + tools (F1, F4)"] --> go["output guardrail (F5)"] --> a(["answered"])
```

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
                 #   guardrails/ (phase 5: patterns, verdicts)
  adapters/      # anthropic_model, django_store, file_knowledge, pgvector_knowledge, system_clock,
                 #   pgvector_lookup, django_leads, google_calendar (phase 4), anthropic_classifier (phase 5)
  api/           # views, serializers, throttling, mcp (the public MCP server, phase 4)
  persistence/   # models, migrations, admin, backup_storage, voyage_embeddings, knowledge_files, ingestion,
                 #   knowledge_search, retrieval_set, retrieval_scoring,
                 #   management/commands (purge_texts, backup, restore_check,
                 #   ingest_knowledge, evaluate_retrieval, send_lead_emails)
  prompts/       # clio.md and the tool descriptions, with their manual version; guardrail.md (phase 5)
knowledge/       # the knowledge base: the log (the core from phase 2) and the indexed files
evals/           # retrieval.yaml (phase 2); from phase 3 a Django app: cases.yaml, thresholds.yaml, checkers, scoring,
                 #   judge, an in-memory store, management/commands/run_evals and, from phase 5, guard_report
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

## Deferred

| Decision | Why it can wait |
| --- | --- |
| Keyword or hybrid search, reranking, query rewriting and an approximate (HNSW) index | The base is a few hundred chunks; reconsidered past about 10,000 or if recall@k says so (ADR 8) |
| Caching query embeddings | Phase 6, with the answer cache |
| Pull request comments, a history of runs written by CI, and thresholds that adjust themselves | Out of phase 3 by its PRD; the JSON reports keep the history until Langfuse |
| Evaluating several runs per case on pull requests | Revisited if the baseline's noise makes one run too coarse to gate on |
| The judge's model once the router answers with Sonnet | Phase 6, so Clio is never graded by the model that answered |
| Clio calling our MCP server through the API's MCP connector | Out of phase 4: its tools would run outside the pipeline, away from validation and limits (ADR 10) |
| Authenticated MCP access and MCP tools that write | Out of phase 4; reconsidered only with a reason to expose more than two read-only tools |
| Adaptive thinking on tool calls | Decided by the `tools` cases (AD-28); a measured pull request if they fail on tool calls written as text |
| Writing to the calendar | Out of scope by the brief: visitors book on Google's own page |
| Memory across devices, accounts or logins | Out of Epic 15: the conversation id in the browser is the only identity (AD-39) |
| Checking groundedness in production | Measured by `grounded` in phase 5 (AD-47); a later phase decides from its figures whether a runtime check pays its latency |
| A limit on blocked turns per conversation or visitor | The chat's rate limit bounds repeats (AD-6); reconsidered if production shows one visitor spending the classifier |
| Cache keys, router policy and the cheaper-model fallback of ADR 2 | Phase 6. The router reads the month's spend from the turn (AD-7); a cached answer still passes the output guardrail (AD-46) |
| Langfuse wiring and alerting beyond the backup heartbeat | Phase 7. Logs are JSON from phase 1 so traces can join them, and the evaluation reports are versioned JSON (AD-27) |
| Streaming | Reconsidered if the phase 1 p95 latency is noticeable. Without it, the owl's writing state (story 16.6) covers the rendering of the answer. Streaming would send an answer before the output guardrail sees it (AD-46), so that stage is redesigned first |
| The chat widget | Lives in the site's repository |
| High availability | Out of scope by ADR 3 |
