---
name: 'Portfolio assistant'
type: architecture-spine
purpose: build-substrate
altitude: initiative
paradigm: 'Hexagonal (ports and adapters), with the chat turn as a pipeline of stages inside the core'
scope: 'The whole assistant across its seven phases; the seed covers phase 1'
status: final
created: '2026-11-30'
updated: '2026-11-30'
binds: [FR1, FR2, FR3, FR4, FR5, FR6, FR7, FR8, FR9, FR10, FR11, FR12]
sources:
  - docs/prd-phase-1.md
  - docs/brief.md
  - docs/adr/0001-a-separate-public-repository.md
  - docs/adr/0002-a-monthly-spending-cap.md
  - docs/adr/0003-ec2-with-docker-compose.md
  - docs/adr/0004-answer-in-the-language-of-the-question.md
  - docs/adr/0005-the-api-behind-cloudflare-on-a-subdomain.md
companions: []
---

# Architecture Spine — Portfolio assistant

## Design Paradigm

Hexagonal (ports and adapters), recorded as [ADR 6](adr/0006-a-hexagonal-core-with-a-pipeline-of-stages.md). The core is plain Python and owns the use case: one chat turn, run
as a pipeline of stages. Each phase of the brief adds stages, turn fields or adapters; none rewrites the core.

| Layer | Directory | Holds |
| --- | --- | --- |
| Core | `assistant/core/` | The turn, the stages, the runner, the ports, pricing, the static-message catalog. No Django, no provider SDKs |
| Driven adapters | `assistant/adapters/` | Implementations of the ports: the Claude model, the Django-backed store, the file knowledge source, the clock |
| Driving adapter | `assistant/api/` | DRF views, serializers, throttling |
| Persistence | `assistant/persistence/` | The Django app: ORM models, migrations, admin, management commands |
| Prompt | `assistant/prompts/` | Clio's system prompt template, with its manual version |
| Knowledge | `knowledge/` | The knowledge base in Markdown, including the log (FR3) |

```mermaid
flowchart LR
    api["api (DRF)"] --> core["core"]
    adapters["adapters"] --> core
    adapters --> persistence["persistence (ORM)"]
    config["config (settings, wiring)"] --> api
    config --> adapters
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
  phase 4 get a `LeadStore`); `ConversationStore` never grows to hold it.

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
  is no other record of spend. Evaluation runs in CI use their own key and never write to this database.

### AD-8 — Every message says what produced it [ADOPTED]

- **Binds:** FR2, FR3, FR6, phases 2–7 measurements
- **Prevents:** answers that cannot be traced to a prompt or model, which breaks every before/after comparison
- **Rule:** each message stores the model id, the prompt's manual version (for example `clio-v3`), a hash of the
  prompt template and the log, and the `source_ids` of the knowledge used. A CI test fails when the hash changes and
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
  `timeout=30` and `max_retries=1`. The gunicorn timeout is 75 s, below Cloudflare's 125 s.

### AD-13 — Scheduled jobs are management commands run by a cron service [ADOPTED]

- **Binds:** FR7, FR8
- **Prevents:** jobs living on the host outside the repository, a second job runner, and a backup that fails in silence
- **Rule:** every scheduled job is a management command in `persistence`, run by a `cron` service in the Compose file
  with the same image as the API. The backup command pings a heartbeat monitor only on success, so a missing ping
  raises an alert. A restore command loads the latest dump into a throwaway database to prove it works.

### AD-14 — One image, deployed by tag and migrated before it serves [ADOPTED]

- **Binds:** deployment
- **Prevents:** a new API version running against an old schema, secrets baked into images, and deploys that cannot
  be undone
- **Rule:** GitHub Actions builds one image per commit, tagged with the commit SHA, and publishes it to GHCR. A
  deploy runs on the instance through AWS Systems Manager, authenticated with GitHub's OIDC, with no SSH port open:
  it pulls the tag, runs the migrations, then restarts the API and the cron service. Rolling back is deploying the
  previous tag, so every migration must work with the image that is already running. Secrets live in an `.env` file
  on the instance, never in the image.

### AD-15 — One place turns usage into cost [ADOPTED]

- **Binds:** FR5, FR6, FR11
- **Prevents:** the cap and the records computing cost differently, in different currencies
- **Rule:** the `LanguageModel` port returns the answer and a `Usage` (model id, input and output tokens, stop
  reason), never a cost. `core/pricing.cost_eur(usage, prices)` is the only cost function, with the price per model
  and a fixed dollar-to-euro rate that errs high, both from configuration. The turn accumulates every model call in
  `turn.usages`, and a message's `cost_eur` is their sum, fixed when it is saved. A stop reason of `max_tokens` marks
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
  the log; in phase 2 retrieval replaces the adapter, not the stage.

## Consistency Conventions

| Concern | Convention |
| --- | --- |
| Naming | Stages are modules in `core/stages/` named after what they decide (`kill_switch`, `budget`, `knowledge`, `generate`). Adapters are named `<provider>_<port>` (`anthropic_model`, `django_store`, `file_knowledge`, `system_clock`) |
| Turn fields (phase 1) | Runner: `conversation_id`, `message_id`, `started_at`, `question`, `page_language`, `history`. `budget`: `month_spend_eur`. `knowledge`: `knowledge`. `generate`: `answer`, `usages`, `cut_off` |
| Ids and dates | UUIDs for conversations and messages. Dates in UTC, ISO 8601 |
| API responses | `{conversation_id, answer, reason}`. Errors use DRF's error format. Every response, errors included, carries `Cache-Control: no-store`, set by middleware and by nginx with `always` |
| Language | Model answers follow the question (ADR 4), with the page language as the fallback in the prompt. Static texts follow the page language |
| Logging | JSON lines to stdout with the conversation id. No visitor text and no IP addresses. Docker's `json-file` driver rotates them |
| Knowledge size | The log in `knowledge/` stays under about 5,000 tokens; a CI test checks it |
| Configuration | Environment variables listed in `.env.example`, read only by `config/settings` (AD-11) |
| Environments | Local and production, both from the same Compose file. No staging |
| ADRs | ADR 6 records the paradigm. ADR 7 records the initial model and the prompt's structure, required to finish phase 1 |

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
| import-linter | 2.17 |
| PostgreSQL with pgvector | `pgvector/pgvector:0.8.7-pg18` |
| Redis | `redis:8.12` |
| nginx | `nginx:1.30` |
| supercronic | 0.2.51 |

## Structural Seed

The turn in phase 1, and where later phases attach:

```mermaid
flowchart LR
    q(["question"]) --> ks["kill_switch (F1)"] --> b["budget (F1)"] --> gi["input guardrail (F5)"]
    gi --> c["cache (F6)"] --> k["knowledge (F1), retrieval adapter (F2)"] --> ro["router (F6)"]
    ro --> g["generate: model + tools (F1, F4)"] --> go["output guardrail (F5)"] --> a(["answered"])
```

Deployment:

```mermaid
flowchart LR
    widget(["widget on nestorbracho.com"]) --> cf["Cloudflare api.nestorbracho.com"]
    subgraph ec2["EC2, Docker Compose"]
        nginx["nginx (origin certificate)"] --> api["api: gunicorn + Django"]
        cron["cron: supercronic, same image"]
        api --> pg[("PostgreSQL + pgvector")]
        api --> redis[("Redis")]
        cron --> pg
    end
    cf --> nginx
    api --> claude["Claude API"]
    cron --> s3[("S3 backups, 14-day expiry")]
    cron --> hb["heartbeat monitor"]
    gha["GitHub Actions"] --> ghcr[("GHCR")]
    gha -->|"OIDC, Systems Manager"| ec2
    ghcr --> ec2
```

Core entities:

```mermaid
erDiagram
    CONVERSATION ||--o{ MESSAGE : holds
```

Source tree:

```text
assistant/
  core/          # turn.py, runner.py, stages/, ports.py, pricing.py, messages.py (static texts)
  adapters/      # anthropic_model, django_store, file_knowledge, system_clock
  api/           # views, serializers, throttling
  persistence/   # models, migrations, admin, management/commands (purge_texts, backup, restore_check)
  prompts/       # clio.md, with its manual version
knowledge/       # the knowledge base, including the log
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

## Deferred

| Decision | Why it can wait |
| --- | --- |
| Chunking, embedding model, the pgvector `KnowledgeSource` adapter and where embedding spend is counted | Phase 2. The port and the stage already exist (AD-17) |
| Evaluation harness and how CI calls the real model | Phase 3. AD-1 and AD-2 already let it run the core with fakes |
| Tools, the `LeadStore` port, the booking provider and the admin panel | Phase 4, against the lead criteria in the PRD |
| Guardrail technique | Phase 5. It plugs in as stages under AD-3 and AD-4 |
| Cache keys, router policy and the cheaper-model fallback of ADR 2 | Phase 6. The router reads the month's spend from the turn (AD-7) |
| Langfuse wiring and alerting beyond the backup heartbeat | Phase 7. Logs are JSON from phase 1 so traces can join them |
| Streaming | Reconsidered if the phase 1 p95 latency is noticeable |
| The chat widget | Lives in the site's repository |
| High availability | Out of scope by ADR 3 |
