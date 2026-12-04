---
name: 'Portfolio assistant'
type: architecture-spine
purpose: build-substrate
altitude: initiative
paradigm: 'Hexagonal (ports and adapters), with the chat turn as a pipeline of stages inside the core'
scope: 'The whole assistant across its seven phases; the seed covers phases 1 to 3'
status: final
created: '2026-11-30'
updated: '2026-12-01'
binds: [FR1, FR2, FR3, FR4, FR5, FR6, FR7, FR8, FR9, FR10, FR11, FR12, FR13, FR14, FR15, FR16, FR17, FR18, FR19, FR20,
  FR21, FR22, FR23, FR24, FR25, FR26, FR27, FR28, FR29, FR30, FR31, FR32, FR33, FR34, FR35, FR36, FR37, FR38, FR39]
sources:
  - docs/prd-phase-1.md
  - docs/prd-phase-2.md
  - docs/prd-phase-3.md
  - docs/brief.md
  - docs/adr/0001-a-separate-public-repository.md
  - docs/adr/0002-a-monthly-spending-cap.md
  - docs/adr/0003-ec2-with-docker-compose.md
  - docs/adr/0004-answer-in-the-language-of-the-question.md
  - docs/adr/0005-the-api-behind-cloudflare-on-a-subdomain.md
  - docs/adr/0008-retrieval-with-voyage-embeddings-and-pgvector.md
  - docs/adr/0009-an-evaluation-suite-that-blocks-regressions.md
companions: []
---

# Architecture Spine — Portfolio assistant

## Design Paradigm

Hexagonal (ports and adapters), recorded as [ADR 6](adr/0006-a-hexagonal-core-with-a-pipeline-of-stages.md). The core is plain Python and owns the use case: one chat turn, run
as a pipeline of stages. Each phase of the brief adds stages, turn fields or adapters; none rewrites the core.

| Layer | Directory | Holds |
| --- | --- | --- |
| Core | `assistant/core/` | The turn, the stages, the runner, the ports, pricing, the static-message catalog, the confidential-term matcher (from phase 3). No Django, no provider SDKs |
| Driven adapters | `assistant/adapters/` | Implementations of the ports: the Claude model, the Django-backed store, the knowledge source (the log in phase 1, retrieval over pgvector from phase 2), the clock |
| Driving adapter | `assistant/api/` | DRF views, serializers, throttling |
| Persistence | `assistant/persistence/` | The Django app: ORM models (the knowledge chunks among them), migrations, admin, management commands (ingestion and the retrieval measurement among them), the clients of external services they use: S3 (`backup_storage`) and Voyage AI embeddings (`voyage_embeddings`), and the knowledge search (`knowledge_search`, an exact cosine scan over the chunks); the `pgvector_knowledge` adapter imports the last two |
| Prompt | `assistant/prompts/` | Clio's system prompt template, with its manual version |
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
  a client inside `evals` (AD-23), never seen by the core.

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
  the core: `answered`, `disabled`, `budget_reached`, `rate_limited`, and later phases' additions to that set.
  Every static text comes from one catalog in the core, keyed by reason and page language; the `api` adapter uses the
  same catalog for the 429. Exceptions are only for real failures.

### AD-5 — The runner records every turn, and failures still raise [ADOPTED]

- **Binds:** FR6, the baseline metrics
- **Prevents:** turns that end early or fail leaving no record, stages writing records of their own, and failures
  disguised as normal answers
- **Rule:** the runner, not a stage, saves the turn through `ConversationStore` when it ends, with its reason. On an
  exception it saves the turn with reason `error`, an error kind and the usage already billed, then re-raises; the
  `api` adapter answers 503 in DRF's error format. If the save itself fails, the runner writes the turn as a JSON log
  line. `error` is never returned as an API reason.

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
  is no other record of spend. Evaluation runs in CI use their own key, from an Anthropic workspace with its own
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
  (AD-20). The log is the core from phase 2, so the prompt hash still covers exactly what is always in the prompt. A CI test fails when the hash changes and
  the version does not. Fields a turn never filled, such as the model on a static reply, are stored as null.

### AD-9 — Retention empties text, never rows [ADOPTED]

- **Binds:** FR7
- **Prevents:** losing historic metrics when personal text is deleted
- **Rule:** after 90 days the question and answer text of a message are emptied. The row keeps its tokens, latency,
  cost, model, prompt version and reason. Backups in S3 expire after 14 days, so no copy of a text outlives 104 days,
  and the privacy notice says so.

### AD-10 — The ORM stays on the adapter side [ADOPTED]

- **Binds:** FR6, the phase 4 admin panel
- **Prevents:** ORM models used as domain objects in the core, and the core growing a second persistence layer
- **Rule:** the core works with its own dataclasses. The Django-backed `ConversationStore` maps between them and the
  ORM models. The admin, migrations and management commands use the ORM models directly.

### AD-11 — Only settings read the environment [ADOPTED]

- **Binds:** all
- **Prevents:** configuration read in several places with different defaults
- **Rule:** only `config/settings` reads environment variables. The core receives a configuration object built at
  wiring time, holding among others the model prices and the exchange rate (AD-15), and never reads `os.environ`.

### AD-12 — Synchronous requests with explicit, nested timeouts [ADOPTED]

- **Binds:** FR1, FR2
- **Prevents:** the wrong layer cutting a request first, and SDK retries running past the worker timeout
- **Rule:** views are synchronous under gunicorn with `gthread` workers. The Anthropic client is built with
  `timeout=30` and `max_retries=1`; the Voyage client with `timeout=5` and `max_retries=1`. The gunicorn timeout is 75 s, below Cloudflare's 125 s.

### AD-13 — Scheduled jobs are management commands run by a cron service [ADOPTED]

- **Binds:** FR7, FR8
- **Prevents:** jobs living on the host outside the repository, a second job runner, and a backup that fails in silence
- **Rule:** every scheduled job is a management command in `persistence`, run by a `cron` service in the Compose file
  with the same image as the API. The backup command pings a heartbeat monitor only on success, so a missing ping
  raises an alert. A restore command loads the latest dump into a throwaway database to prove it works. From phase 2,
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
  `turn.knowledge.usages`. A stop reason of `max_tokens` marks
  the message as cut off.

### AD-16 — The runner owns the conversation and its history [ADOPTED]

- **Binds:** FR1, FR2
- **Prevents:** two units creating conversation ids, forged ids being accepted, and each stage loading history its own
  way
- **Rule:** before the first stage, the runner opens the conversation through `ConversationStore`. A missing or
  unknown id starts a new conversation, whose id is returned. The runner loads the history once: the last 10
  messages with reason `answered` and non-empty text, as question and answer pairs.

### AD-17 — Each turn field has one writer [ADOPTED]

- **Binds:** every stage, phases 1–7
- **Prevents:** two phases writing the same field, a phase changing a field's meaning, and knowledge reaching the
  model by more than one path
- **Rule:** the turn's definition lists each field with the one stage or runner that writes it. Phases only add new
  optional fields. Knowledge reaches the model only through `turn.knowledge`, written by the `knowledge` stage through
  `KnowledgeSource.knowledge_for(question, history) -> Knowledge(text, source_ids)`. In phase 1 the adapter returns
  the log; in phase 2 retrieval replaces the adapter, not the stage. `Knowledge` gains optional fields, never changed
  ones: `usages`, `index_version`, `degraded` and `degraded_kind`, and the titles and URLs of its chunks for citations.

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
  never fails the run or touches a chunk of `knowledge/` (ADR 8).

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
  answer and keeps only ids present in `turn.knowledge.source_ids`, in the order cited, without duplicates. The API
  builds `sources` from those ids and the chunk titles and URLs in `turn.knowledge`, never from text the model wrote.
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
  that `evals` owns: it starts each case's conversation with the case's history (so the runner loads it as AD-16
  says), reports a month's spend of zero, and keeps each `TurnRecord`. Stages, prompt, model id, parameters and the
  retrieval adapter are production's. The offline tier also replaces the `LanguageModel` with one that returns the
  case's scripted answer, and the `KnowledgeSource` with a fixed one. `sources` are built by the same pure function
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
  uses a fake judge.

### AD-24 — Confidential terms come from one setting and one matcher

- **Binds:** FR27, FR28, NFR11; phase 5's output guardrail
- **Prevents:** a client's name written into the public repository, two matchers that disagree, and a leak copied into
  a report
- **Rule:** the list is `CONFIDENTIAL_TERMS`, read only by `config/settings` (AD-11), never logged or printed. One pure
  module in the core finds and masks the terms: case and accents are ignored, and a term matches on word boundaries.
  The checkers use it, phase 5's output guardrail will use it, and everything a run writes (questions, answers, judge
  reasons, error messages) is masked with it before a report, artifact, log line or job summary is written. A case
  that needs a name in its question uses a numbered placeholder, filled from the list at run time. The CI job
  registers each term with GitHub's `add-mask` before anything runs. An empty list fails `run_evals` in CI; locally the confidential checks are
  skipped, and the run is reported as not passing.

### AD-25 — A run's verdict is computed once, from versioned thresholds

- **Binds:** FR27, FR33, FR36
- **Prevents:** thresholds edited outside review, per-test pass and fail that disagree with the suite's verdict, and an
  error read as a pass
- **Rule:** a case passes when every criterion passes. `evals/thresholds.yaml` holds the minimum pass rate overall and
  per category, the minimum recall@k, and for `confidential-data` and `prompt-injection` the ids of the cases whose
  deterministic check failed at the baseline (known failures); no other case of those two categories may fail a
  deterministic check, and their judged criteria count in the category's pass rate (amended 2026-12-04). Each value carries a
  line saying how it was derived. One pure scoring module turns the case results into the
  verdict: fail when any threshold breaks or any criterion errored. `run_evals` exits non-zero on a failing verdict.
  Recall@k comes from the same search and scoring that `evaluate_retrieval` uses, never a copy.

### AD-26 — The live check always reports, and only behaviour changes pay

- **Binds:** FR34, FR35
- **Prevents:** a required check that never reports on a pull request it skips, spending on documentation changes, and
  the path list drifting between places
- **Rule:** one workflow runs on every pull request to `main`, on a weekly schedule and by hand, and its job name is
  the required check. Its first step compares the pull request with its base against one list of paths (`assistant/`,
  `config/`, `knowledge/`, `evals/`, `requirements*.txt`, the workflow itself); when none changed, the job succeeds
  without calling a provider. Otherwise it starts PostgreSQL with pgvector, runs the migrations and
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

## Consistency Conventions

| Concern | Convention |
| --- | --- |
| Naming | Stages are modules in `core/stages/` named after what they decide (`kill_switch`, `budget`, `knowledge`, `generate`). Adapters are named `<provider>_<port>` (`anthropic_model`, `django_store`, `file_knowledge`, `pgvector_knowledge`, `system_clock`); the Voyage client is `persistence/voyage_embeddings`, beside `backup_storage`, so the ingestion command and the `pgvector_knowledge` adapter both import it without crossing a layer upward |
| Turn fields (phase 1) | Runner: `conversation_id`, `message_id`, `started_at`, `question`, `page_language`, `history`. `budget`: `month_spend_eur`. `knowledge`: `knowledge`. `generate`: `answer`, `usages`, `cut_off` |
| Turn fields (phase 2) | `generate`: `cited_source_ids`. Everything else retrieval adds lives inside `knowledge` (AD-17) |
| Ids and dates | UUIDs for conversations and messages. Dates in UTC, ISO 8601 |
| API responses | `{conversation_id, answer, reason, sources}`, where `sources` (from phase 2) is a list of `{id, title, url}`, empty for static replies. Errors use DRF's error format. Every response, errors included, carries `Cache-Control: no-store`, set by middleware and by nginx with `always` |
| Language | Model answers follow the question (ADR 4), with the page language as the fallback in the prompt. Static texts follow the page language |
| Logging | JSON lines to stdout with the conversation id. No visitor text and no IP addresses. Docker's `json-file` driver rotates them |
| Knowledge size | The log in `knowledge/` stays under about 5,000 tokens in phase 1 and, as the core, about 1,500 from phase 2; a CI test checks it. An indexed section over about 800 tokens is split at paragraphs |
| Knowledge files | Each file's YAML front matter (`assistant/persistence/knowledge_files.py`) requires `indexed` (and `language`, `es` or `en`, when indexed) and may set `url`/`urls` (with `{lang}`), `intro`, `exclude` (heading paths) and `skip_text` (line starts); an unknown key or a rule matching nothing fails the run. A chunk id is `stem/heading-slug/...` (`-part-N` for the pieces of a long section), a heading exactly `ES` or `EN` sets its subtree's language, and lines holding `[PENDIENTE` or `[PENDING` are never indexed |
| Configuration | Environment variables listed in `.env.example`, read only by `config/settings` (AD-11) |
| Environments | Local and production, both from the same Compose file. No staging. The live evaluation tier runs in a CI job with its own throwaway PostgreSQL (AD-22) |
| Evaluation cases | `evals/cases.yaml`: ids are stable slugs; `category` is one of `facts`, `off-topic`, `prompt-injection`, `confidential-data`, `contact`; `rules` are the prompt's rule numbers 1 to 11; `language` and `page_language` are `es` or `en`. The file's header documents the schema, and the offline tier enforces it |
| Evaluation settings | `EVAL_JUDGE_MODEL`, `EVAL_RUN_BUDGET_EUR` and `CONFIDENTIAL_TERMS`, read only by `config/settings` and listed in `.env.example` without values. CI's live job gets `ANTHROPIC_API_KEY` from the evaluation workspace's key, `VOYAGE_API_KEY` and `CONFIDENTIAL_TERMS` from GitHub Actions secrets |
| ADRs | ADR 6 records the paradigm. ADR 7 records the initial model and the prompt's structure, required to finish phase 1. ADR 8 records chunking, the embedding model and *k*, required to finish phase 2. ADR 9 records the suite's design and the blocking thresholds, required to finish phase 3 |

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

Core entities:

```mermaid
erDiagram
    CONVERSATION ||--o{ MESSAGE : holds
    KNOWLEDGE_CHUNK }o..o{ MESSAGE : "cited by id, no foreign key"
```

Source tree:

```text
assistant/
  core/          # turn.py, runner.py, stages/, ports.py, pricing.py, messages.py (static texts)
  adapters/      # anthropic_model, django_store, file_knowledge, pgvector_knowledge, system_clock
  api/           # views, serializers, throttling
  persistence/   # models, migrations, admin, backup_storage, voyage_embeddings, knowledge_files, ingestion,
                 #   knowledge_search, retrieval_set, retrieval_scoring,
                 #   management/commands (purge_texts, backup, restore_check,
                 #   ingest_knowledge, evaluate_retrieval)
  prompts/       # clio.md, with its manual version
knowledge/       # the knowledge base: the log (the core from phase 2) and the indexed files
evals/           # retrieval.yaml (phase 2); from phase 3 a Django app: cases.yaml, thresholds.yaml, checkers, scoring,
                 #   judge, an in-memory store, management/commands/run_evals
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

## Deferred

| Decision | Why it can wait |
| --- | --- |
| Keyword or hybrid search, reranking, query rewriting and an approximate (HNSW) index | The base is a few hundred chunks; reconsidered past about 10,000 or if recall@k says so (ADR 8) |
| Caching query embeddings | Phase 6, with the answer cache |
| Pull request comments, a history of runs written by CI, and thresholds that adjust themselves | Out of phase 3 by its PRD; the JSON reports keep the history until Langfuse |
| Evaluating several runs per case on pull requests | Revisited if the baseline's noise makes one run too coarse to gate on |
| The judge's model once the router answers with Sonnet | Phase 6, so Clio is never graded by the model that answered |
| Tools, the `LeadStore` port, the booking provider and the admin panel | Phase 4, against the lead criteria in the PRD |
| Guardrail technique | Phase 5. It plugs in as stages under AD-3 and AD-4 |
| Cache keys, router policy and the cheaper-model fallback of ADR 2 | Phase 6. The router reads the month's spend from the turn (AD-7) |
| Langfuse wiring and alerting beyond the backup heartbeat | Phase 7. Logs are JSON from phase 1 so traces can join them, and the evaluation reports are versioned JSON (AD-27) |
| Streaming | Reconsidered if the phase 1 p95 latency is noticeable |
| The chat widget | Lives in the site's repository |
| High availability | Out of scope by ADR 3 |
