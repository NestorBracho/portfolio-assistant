---
status: final
stepsCompleted: [1, 2, 3, 4]
inputDocuments:
  - docs/prd-phase-1.md
  - docs/architecture-spine.md
  - docs/architecture.md
  - docs/brief.md
  - docs/adr/0001-a-separate-public-repository.md
  - docs/adr/0002-a-monthly-spending-cap.md
  - docs/adr/0003-ec2-with-docker-compose.md
  - docs/adr/0004-answer-in-the-language-of-the-question.md
  - docs/adr/0005-the-api-behind-cloudflare-on-a-subdomain.md
  - docs/adr/0006-a-hexagonal-core-with-a-pipeline-of-stages.md
---

# portfolio-assistant (phase 1) - Epic Breakdown

## Overview

This document provides the complete epic and story breakdown for phase 1 of portfolio-assistant (Clio, the assistant
on nestorbracho.com), decomposing the requirements from the phase 1 PRD and the architecture spine into implementable
stories. There is no UX document: the chat widget lives in the site's repository and is out of scope here.

## Requirements Inventory

### Functional Requirements

FR1: `POST /api/chat/` takes the message, the page language (`es` or `en`) and, after the first message, the
conversation id. The API creates the id with the first message and returns it with the answer. Messages longer than
1,000 characters are rejected with a 400.
FR2: One model, Claude Haiku 5.5 (`ANTHROPIC_MODEL_CHEAP`), with no streaming. Each call sends the system prompt and
the last 10 turns of the conversation.
FR3: The system prompt holds the persona and the log. The log is a summary of `knowledge/` of at most about 4,000
tokens, kept by Nestor in a file of its own in that folder.
FR4: The API passes the current date and time to the model with every call (persona rule 9).
FR5: Answers are capped at 300 output tokens. A cut-off answer is still returned, and the cut is recorded.
FR6: `Conversation` and `Message` live in PostgreSQL. Each message stores the question, the answer, the model, input
and output tokens, latency, estimated cost and whether the answer was cut off.
FR7: Message text is deleted after 90 days. Tokens, latency and cost are kept indefinitely. (The widget's privacy
notice is out of scope: site repository.)
FR8: A nightly `pg_dump` to S3, restored successfully at least once before phase 1 is done.
FR9: A rate limit per client IP, read from `CF-Connecting-IP`: 40 messages every 20 minutes and 120 a day. Past either
limit, the API returns a 429 with a static message from Clio, in the page language.
FR10: CORS allows only `CORS_ALLOWED_ORIGINS`, and every response carries `Cache-Control: no-store`.
FR11: A spending cap: before each call the API sums the estimated cost of the current calendar month (UTC); once it
reaches `ANTHROPIC_MONTHLY_BUDGET_EUR` it answers with a static message (ES/EN) linking to the contact form, without
calling the model. Model prices and a fixed, high-erring USD→EUR rate live in configuration. The threshold can be
lowered to test the cap. No fallback model in phase 1.
FR12: A kill switch, `ASSISTANT_ENABLED`. When false, the API answers with the static message from FR11. Turning it
off means editing `.env` and restarting the container, with no deploy.

### NonFunctional Requirements

NFR1 (persona, PRD §3 rules 1–9): the versioned system prompt encodes Clio's rules — always answers; only what is in
the log, else says so and links the contact form; no rates, dates or commitments; brief §3 content rules; honest about
being an AI; one to three sentences (~80 words) and one question per turn; answers in the language of the question,
page language as fallback (ADR 4); stays in role and points to GitHub instead of reciting instructions; optional visit
line using only the API-provided date and time.
NFR2 (content, brief §3 / ADR 1): the public repository and the knowledge base never hold secrets, client names, World
Bank figures beyond the public CV or personal data beyond it; the name is written "Nestor". gitleaks runs on every
commit and in CI.
NFR3 (cost, ADR 2): worst case is about 10 EUR a month; the Anthropic Console limit is set slightly above the cap as a
safety net.
NFR4 (latency): requests are synchronous; Anthropic client `timeout=30`, `max_retries=1`; gunicorn timeout 75 s,
below Cloudflare's limit (AD-12).
NFR5 (privacy): logs carry no visitor text and no IP addresses; S3 backups expire after 14 days, so no copy of a
text outlives 104 days (AD-9).
NFR6 (security, ADR 5): the instance only accepts HTTPS from Cloudflare's IP ranges, TLS Full (strict) with an origin
certificate whose key never leaves the instance; no SSH port open; `X-Forwarded-For` is never trusted.
NFR7 (measurability): baseline metrics are recorded — latency p50/p95, average cost per conversation, hand-labelled
share of recruiter vs client conversations, ten bad or invented answers annotated.

### Additional Requirements

From the architecture spine (AD-1 to AD-17) and the definition of done:

- **No starter template.** The repository is greenfield (no Django project yet): the first story scaffolds the
  project with the layout in the spine's source tree (`assistant/core`, `adapters`, `api`, `persistence`, `prompts`,
  `config`, `deploy`, `tests`) and the pinned stack versions.
- AD-1: `assistant/core` imports only the standard library; an `import-linter` layers contract enforces it in CI.
- AD-2: ports only at external boundaries — `LanguageModel`, `ConversationStore`, `KnowledgeSource`, `Clock` — each
  with a fake in `tests/`.
- AD-3: the turn is a frozen dataclass; stages return `Continue(turn)` or `Reply(turn, answer, reason)`; stage order
  declared once in the pipeline composition.
- AD-4: closed `reason` set (`answered`, `disabled`, `budget_reached`, `rate_limited`); one static-message catalog in
  the core keyed by reason and page language, also used by the API's 429.
- AD-5: the runner saves every turn when it ends; on exception it saves reason `error` with error kind and billed
  usage, re-raises, and the API answers 503 in DRF's error format; if the save fails, a JSON log line.
- AD-6: rate limit is DRF throttling in `api`, keyed on `CF-Connecting-IP`, counters in Redis; rejected requests are
  not stored, only counted in logs.
- AD-7: spend is only the sum of `cost_eur` over the month's messages, written to `turn.month_spend_eur`.
- AD-8: each message stores model id, prompt manual version, a hash of the prompt template and the log, and the
  knowledge `source_ids`; a CI test fails when the hash changes without the version.
- AD-9: retention empties question and answer text, never rows.
- AD-10: the ORM stays in `persistence`; the Django store maps to core dataclasses.
- AD-11: only `config/settings` reads the environment; the core gets a configuration object (prices, rate, budget).
- AD-12: synchronous gthread workers and nested timeouts (NFR4).
- AD-13: scheduled jobs are management commands (`purge_texts`, `backup`, `restore_check`) run by a supercronic `cron`
  service with the API image; backup pings a heartbeat monitor only on success; a restore command loads the latest
  dump into a throwaway database.
- AD-14: GitHub Actions builds one image per commit tagged with the SHA, pushes to GHCR, and deploys through AWS
  Systems Manager with GitHub OIDC and no SSH: pull tag, migrate, restart API and cron. Rollback = deploy previous
  tag; migrations must stay compatible with the running image. Secrets only in `.env` on the instance.
- AD-15: `LanguageModel` returns answer + `Usage`; `core/pricing.cost_eur` is the only cost function; `turn.usages`
  accumulates calls; `max_tokens` stop reason marks the message cut off.
- AD-16: the runner opens the conversation (missing or unknown id → new one) and loads history once: last 10
  `answered` messages with non-empty text.
- AD-17: each turn field has one writer (see spine conventions); knowledge reaches the model only through
  `turn.knowledge` via `KnowledgeSource.knowledge_for`.
- Conventions: response shape `{conversation_id, answer, reason}`; UUIDs; UTC ISO 8601; `Cache-Control: no-store`
  set by middleware and by nginx with `always`; JSON logs to stdout with the conversation id, rotated by Docker's
  `json-file` driver; a CI test keeps the log under ~4,000 tokens; settings listed in `.env.example`; local and
  production from the same Compose file, no staging.
- Infrastructure: one EC2 instance with Docker Compose (nginx with origin certificate, api, cron, PostgreSQL with
  pgvector, Redis); `api.nestorbracho.com` proxied by Cloudflare; S3 bucket with 14-day expiry.
- The log (FR3) does not exist yet: Nestor writes it in `knowledge/` from the existing material; stories only
  load it and check its size in CI.
- Definition of done (not FRs): ADR 7 on the initial model and the system prompt's structure; deploy through GitHub
  Actions, OIDC and Systems Manager; a backup restore tested; the heartbeat monitor; production tests of the rate
  limit, the spending cap (lowered threshold) and the kill switch; baseline metrics recorded.

### UX Design Requirements

None in this repository. The chat widget (privacy notice, AI disclosure, quiet failure with a contact link, brand
check) ships from the site's repository.

### FR Coverage Map

FR1: Epic 1 - Chat endpoint, page language, conversation id, 400 over 1,000 characters
FR2: Epic 1 - Haiku 5.5 without streaming, system prompt plus the last 10 turns
FR3: Epic 1 - Persona and the log (written by Nestor) in the system prompt
FR4: Epic 1 - Current date and time passed to the model on every call
FR5: Epic 1 - 300 output token cap, cut-off answers returned and recorded
FR6: Epic 1 - Conversation and Message records with tokens, latency, cost and cut-off flag
FR7: Epic 3 - Message text emptied after 90 days, metrics kept
FR8: Epic 3 - Nightly pg_dump to S3, heartbeat, restore tested
FR9: Epic 2 - Per-IP rate limit on CF-Connecting-IP with a static 429
FR10: Epic 1 (middleware) and Epic 2 (nginx `always`) - CORS allow-list and Cache-Control: no-store
FR11: Epic 2 - Monthly spending cap with a static reply, tested with a lowered threshold
FR12: Epic 2 - ASSISTANT_ENABLED kill switch, tested in production

#### FR to stories

| FR | Stories |
| --- | --- |
| FR1 | 1.2 (conversation id), 1.7 (endpoint, 400) |
| FR2 | 1.2 (last 10 turns), 1.5 (Haiku, no streaming) |
| FR3 | 1.3 (log, size check), 1.4 (prompt) |
| FR4 | 1.5 |
| FR5 | 1.5 (cap, cut-off), 1.6 (recorded) |
| FR6 | 1.2 (runner saves), 1.6 (records) |
| FR7 | 3.1 |
| FR8 | 3.2 (backup, heartbeat), 3.3 (restore) |
| FR9 | 2.3, 2.6 (tested in production) |
| FR10 | 1.8 (CORS, middleware), 2.4 (nginx `always`) |
| FR11 | 2.1 (static message catalog), 2.2, 2.6 (tested in production) |
| FR12 | 2.1, 2.6 (tested in production) |

#### Architecture rules to stories

| Rule | Stories |
| --- | --- |
| AD-1 core depends on nothing outside it | 1.1 |
| AD-2 ports only at external systems | 1.2 |
| AD-3 immutable turn, ordered stages | 1.2, 1.5 |
| AD-4 a static answer is a reply | 1.2, 2.1, 2.2, 2.3 |
| AD-5 the runner records every turn | 1.2, 1.7 |
| AD-6 the rate limit belongs to the HTTP adapter | 2.3 |
| AD-7 messages are the only source of spend | 2.2 |
| AD-8 every message says what produced it | 1.4, 1.5, 1.6 |
| AD-9 retention empties text, never rows | 3.1, 3.2 |
| AD-10 the ORM stays on the adapter side | 1.6 |
| AD-11 only settings read the environment | 1.1, 1.5, 2.1 |
| AD-12 synchronous requests, nested timeouts | 1.1, 1.5 |
| AD-13 scheduled jobs are management commands | 3.1, 3.2, 3.3 |
| AD-14 one image, deployed by tag, migrated first | 2.5, 3.1, 4.2 |
| AD-15 one place turns usage into cost | 1.5, 1.6 |
| AD-16 the runner owns the conversation | 1.2, 3.1 |
| AD-17 each turn field has one writer | 1.2, 1.3, 1.5 |

#### Definition of done and NFRs to stories

| Item | Stories |
| --- | --- |
| ADR 7 (initial model, prompt structure) | 1.4 |
| Deploy through GitHub Actions, OIDC and Systems Manager | 2.5 |
| Backup restore tested | 3.3 |
| Heartbeat monitor | 3.2, 3.3 |
| Rate limit, spending cap and kill switch tested in production | 2.6 |
| Baseline metrics recorded | 4.1, 4.2, 4.3 |
| NFR1 persona | 1.4 |
| NFR2 content and public repository | 1.4, 2.4, 4.3 |
| NFR3 cost | 2.2, 2.6 |
| NFR4 latency and timeouts | 1.1, 1.5 |
| NFR5 privacy | 1.8, 3.2 |
| NFR6 network security | 2.4, 2.5 |
| NFR7 measurability | 4.1, 4.2, 4.3 |

## Epic List

### Epic 1: Clio answers questions about Nestor

Running locally with `docker compose up`, a visitor sends questions and Clio answers in her persona from the log,
and every message is recorded with its tokens, latency, cost and the prompt version that produced it.
**FRs covered:** FR1, FR2, FR3, FR4, FR5, FR6, FR10 (middleware)
**Also:** project scaffold and import-linter contract, ADR 7, the log written by Nestor, AD-1–AD-5, AD-8, AD-10,
AD-11, AD-12, AD-15, AD-16, AD-17

### Epic 2: Clio goes live, protected

Clio answers at `api.nestorbracho.com`, and neither abuse nor spend can run away: the kill switch, the spending cap
and the per-IP rate limit are in place before the endpoint is public, deployed by GitHub Actions through OIDC and
Systems Manager, and all three are tested in production.
**FRs covered:** FR9, FR10 (nginx), FR11, FR12
**Also:** AD-4, AD-6, AD-7, AD-11, AD-14, NFR3, NFR6

### Epic 3: Data is kept safely and can be recovered

Message text is emptied after 90 days, a nightly backup lands in S3 and expires after 14 days, a heartbeat monitor
alerts when a backup is missing, and a restore has been tested.
**FRs covered:** FR7, FR8
**Also:** AD-9, AD-13, NFR5

### Epic 4: Phase 1 closes with its baseline

Nestor can extract latency p50/p95 and average cost per conversation, and annotates by hand the share of recruiter
and client conversations and ten bad or invented answers, without visitor data entering the public repository.
**FRs covered:** none (NFR7 and the definition of done)
**Depends on:** real traffic from Epic 2

## Epic 1: Clio answers questions about Nestor

Running locally with `docker compose up`, a visitor sends questions and Clio answers in her persona from the log,
and every message is recorded with its tokens, latency, cost and the prompt version that produced it.

### Story 1.1: A project that runs locally and guards its own layers

As Nestor, the developer,
I want the Django project scaffolded with the spine's layout, pinned stack and layer checks,
So that every later story lands in the right place and the core cannot quietly start depending on Django.

**Acceptance Criteria:**

**Given** a fresh clone with `.env` copied from `.env.example`
**When** I run `docker compose up` with `deploy/docker-compose.yml`
**Then** the `api` (gunicorn, `gthread` workers, timeout 75 s), `postgres` (`pgvector/pgvector:0.8.7-pg18`) and
`redis` (`redis:8.12`) services start, and `manage.py check` passes
**And** the source tree matches the spine (`assistant/core`, `adapters`, `api`, `persistence`, `prompts`, `config`,
`deploy`, `tests`) and dependencies are pinned to the spine's stack versions

**Given** a module in `assistant/core` that imports `django`, `rest_framework`, `anthropic` or anything from
`assistant.api`, `assistant.adapters` or `assistant.persistence`
**When** CI runs
**Then** the `import-linter` layers contract fails the build (AD-1)

**Given** any module outside `config/settings`
**When** it reads `os.environ` or `os.getenv`
**Then** a CI check fails (AD-11)
**And** the existing CI jobs (ruff, gitleaks) keep running, and a `pytest` job is added

### Story 1.2: A chat turn flows through ordered stages and is always recorded

As Nestor, the developer,
I want the core's turn, stages, runner and ports, each port with a fake,
So that every phase can add stages without rewriting the core, and no turn goes unrecorded.

**Acceptance Criteria:**

**Given** the core
**When** I read `core/turn.py`
**Then** the turn is a frozen dataclass whose definition lists each field with its one writer (AD-17), with the
phase 1 fields from the spine's conventions
**And** it also declares the optional fields `prompt_version` and `prompt_hash`, written by `generate` (story 1.5)
and stored by the message (story 1.6), so both stories can run in parallel against the same names (AD-8)
**And** stages return `Continue(turn)` built with `replace()` or `Reply(turn, answer, reason)`, and `reason` is a
closed set in the core: `answered`, `disabled`, `budget_reached`, `rate_limited` (AD-3, AD-4)

**Given** the ports `LanguageModel`, `ConversationStore`, `KnowledgeSource` and `Clock` in `core/ports.py`
**When** tests run
**Then** each has a fake in `tests/` and no other port exists (AD-2)

**Given** a request with no conversation id, or an unknown one
**When** the runner starts a turn
**Then** it opens a new conversation through `ConversationStore` and its id is returned (AD-16)
**And** for a known id it loads the history once: the last 10 messages with reason `answered` and non-empty text,
as question and answer pairs

**Given** a pipeline composition declared in one place
**When** the stages run out without a `Reply`
**Then** the runner ends the turn with reason `answered`; when a stage returns `Reply`, later stages do not run
**And** in both cases the runner, not a stage, saves the turn with its reason and latency (from `Clock`)

**Given** a stage that raises
**When** the runner catches it
**Then** it saves the turn with reason `error`, the error kind and the usage already billed, then re-raises (AD-5)
**And** if the save itself fails, the turn is written as one JSON log line without visitor text

### Story 1.3: Clio's knowledge comes from the log

As a visitor,
I want Clio to know what is in Nestor's log,
So that she only states what is in it (persona rule 2).

**Acceptance Criteria:**

**Given** the log file that Nestor writes in `knowledge/` (Nestor's task, a precondition of this story)
**When** the `knowledge` stage runs
**Then** it writes `turn.knowledge` from `KnowledgeSource.knowledge_for(question, history)`, and the
`file_knowledge` adapter returns the log's text and its `source_ids` (AD-17)
**And** no other path puts knowledge into the prompt

**Given** the log
**When** CI runs
**Then** a test fails if it exceeds about 4,000 tokens, using an offline estimate that errs high
**And** the test runs without network access or an API key

### Story 1.4: Clio's system prompt is versioned and its structure recorded in ADR 7

As Nestor,
I want Clio's system prompt in the repository with a manual version and a checked hash, and ADR 7 recording the
initial model and the prompt's structure,
So that every answer can be traced to the prompt that produced it, and phase 1's definition of done is met.

**Acceptance Criteria:**

**Given** `assistant/prompts/clio.md` with a manual version (for example `clio-v1`)
**When** I read it
**Then** it encodes the nine persona rules of PRD §3, the brief §3 content rules, a slot for the log, a slot for the
current date and time, and a slot for the page language as the fallback language (ADR 4)
**And** it holds no secrets and no client names, and says its instructions are public on GitHub (rule 8)
**And** the dev agent writes the structure and the rules; Nestor writes or reviews the voice (his voice guide lives
outside the repository) before the story is closed

**Given** the prompt template and the log
**When** either changes and the manual version does not
**Then** a CI test fails, comparing their hash against a committed version-to-hash record (AD-8)

**Given** the definition of done
**When** this story is complete
**Then** ADR 7 in `docs/adr/` records the choice of Claude Haiku 5.5 without streaming and the system prompt's
structure, and is listed in `docs/adr/README.md`

### Story 1.5: Clio answers with Claude Haiku

As a visitor,
I want Clio to answer my question with the model, aware of the conversation so far and of today's date,
So that I get a short, relevant answer in my language.

**Acceptance Criteria:**

**Given** a turn with knowledge, history and page language
**When** the `generate` stage runs
**Then** it renders the system prompt with the log, the current date and time from `Clock` (FR4) and the page
language, sends it with the last 10 turns to `LanguageModel`, and writes `answer`, `usages` and `cut_off` (FR2)
**And** it writes the prompt's manual version and hash to `turn.prompt_version` and `turn.prompt_hash` (declared in
story 1.2, written only by this stage), so the message can
store them with `turn.knowledge.source_ids` (AD-8, AD-17)
**And** it returns `Continue`, so the turn ends with reason `answered` (AD-3)

**Given** the `anthropic_model` adapter
**When** it calls the API
**Then** it uses `ANTHROPIC_MODEL_CHEAP`, no streaming, `max_tokens=300` (FR5), `timeout=30` and `max_retries=1`
(AD-12), and returns the answer and a `Usage` (model id, input and output tokens, stop reason), never a cost (AD-15)

**Given** a stop reason of `max_tokens`
**When** the answer comes back
**Then** the cut-off answer is still returned and `turn.cut_off` is true (FR5)

**Given** `core/pricing.cost_eur(usage, prices)`
**When** it computes a cost
**Then** it is the only cost function, using per-model prices and a fixed USD to EUR rate that errs high, both from
the configuration object built in `config/settings` (AD-11, AD-15)
**And** unit tests run the stage with the fake model and fake clock, without network access

### Story 1.6: Every message is recorded in PostgreSQL

As Nestor,
I want each turn stored as a message with everything that produced it,
So that I can measure latency and cost, and compare later phases against this one.

**Acceptance Criteria:**

**Given** the `persistence` app
**When** migrations run
**Then** `Conversation` and `Message` exist with UUID ids; a message stores the question, the answer, page language,
reason, error kind, model id, input and output tokens, latency, `cost_eur`, cut-off flag, prompt version, prompt
hash, `source_ids` and a UTC timestamp (FR6, AD-8)
**And** fields a turn never filled, such as the model on a static reply, are null

**Given** the `django_store` adapter
**When** the runner opens a conversation, loads history or saves a turn
**Then** it maps between the ORM models and the core's dataclasses, and no ORM model reaches the core (AD-10)
**And** `cost_eur` is the sum of `cost_eur` over `turn.usages`, fixed when saved (AD-15)

**Given** the Django admin
**When** I open it locally
**Then** conversations and messages can be browsed read-only

### Story 1.7: A visitor can chat through POST /api/chat/

As a visitor,
I want to send a message and get Clio's answer with a conversation id,
So that I can hold a conversation with her.

**Acceptance Criteria:**

**Given** a body with `message` and `page_language` (`es` or `en`) and no `conversation_id`
**When** I `POST /api/chat/`
**Then** the API returns 200 with `{conversation_id, answer, reason}` and a new UUID (FR1)
**And** sending that id with the next message continues the same conversation

**Given** a message over 1,000 characters, an empty one, a missing or invalid `page_language`, or a malformed id
**When** I post it
**Then** the API returns 400 in DRF's error format, and nothing reaches the core

**Given** the runner raises
**When** the view handles it
**Then** the API answers 503 in DRF's error format, and `error` is never returned as a reason (AD-5)

**Given** the wiring in `config`
**When** the app starts
**Then** the ports are bound to `anthropic_model`, `django_store`, `file_knowledge` and `system_clock`, and the
pipeline composition is `knowledge` then `generate`

**Given** the running API
**When** I `GET /healthz`
**Then** it returns 200 when Django can reach PostgreSQL, without calling the model or the core, and 503 otherwise
**And** the deploy in Epic 2 uses it to confirm a new image is serving

### Story 1.8: The API is safe to call from the site's pages

As Nestor,
I want CORS limited to the site, responses never cached, and logs free of visitor data,
So that only nestorbracho.com can call Clio and no answer or personal detail leaks through caches or logs.

**Acceptance Criteria:**

**Given** a request from an origin in `CORS_ALLOWED_ORIGINS`
**When** the browser sends a preflight or a POST
**Then** the CORS headers allow it; for any other origin they do not (FR10)
**And** CI tests cover both cases, guarding `django-cors-headers` against Django 6.1

**Given** any response, including 400 and 503 errors
**When** it leaves the API
**Then** it carries `Cache-Control: no-store`, set by middleware (FR10)

**Given** any request
**When** the API logs it
**Then** the log is one JSON line on stdout with the conversation id, and holds no visitor text and no IP address

## Epic 2: Clio goes live, protected

Clio answers at `api.nestorbracho.com`, and neither abuse nor spend can run away: the kill switch, the spending cap
and the per-IP rate limit are in place before the endpoint is public, deployed by GitHub Actions through OIDC and
Systems Manager, and all three are tested in production.

### Story 2.1: Nestor can switch Clio off without a deploy

As Nestor,
I want a kill switch that makes Clio answer with a static message instead of calling the model,
So that I can stop all spend at once if something goes wrong.

**Acceptance Criteria:**

**Given** `ASSISTANT_ENABLED=false` in `.env` (listed in `.env.example`, read only by `config/settings`)
**When** a visitor posts a message
**Then** the `kill_switch` stage, first in the pipeline, returns `Reply` with reason `disabled`, the model is not
called, and the API returns 200 with that reason (FR12, AD-4)
**And** the turn is recorded with a null model and zero cost (AD-5, AD-8)

**Given** the core
**When** a stage needs a static answer
**Then** it takes it from one catalog in `core/messages.py`, keyed by reason and page language, with Spanish and
English texts in Clio's voice that link to the contact form (AD-4, FR11 message)

**Given** Clio running in Compose
**When** I flip `ASSISTANT_ENABLED` and run the documented command that recreates the `api` container
**Then** the new value takes effect without a deploy (a plain `docker compose restart` does not reload `.env`, so the
runbook says which command does)

### Story 2.2: Spend stops at the monthly cap

As Nestor,
I want Clio to stop calling the model once the month's estimated spend reaches the cap,
So that a bad month costs about 10 EUR at most (ADR 2).

**Acceptance Criteria:**

**Given** the `budget` stage, after `kill_switch` and before `knowledge`
**When** a turn runs
**Then** it reads the sum of `cost_eur` over the messages of the current calendar month in UTC through
`ConversationStore`, and writes it to `turn.month_spend_eur` (AD-7, FR11)
**And** there is no other record of spend

**Given** the month's spend is at or above `ANTHROPIC_MONTHLY_BUDGET_EUR`
**When** a visitor posts a message
**Then** the stage returns `Reply` with reason `budget_reached` and the static message from the catalog in the page
language, linking to the contact form, and the model is not called
**And** the threshold can be lowered in `.env` to test the cap, with no code change

**Given** the turn of the month in UTC
**When** the first message of a new month arrives
**Then** the sum starts from zero, covered by a test with the fake clock and fake store

**Given** `.env.example`
**When** I read it
**Then** it lists `ASSISTANT_ENABLED`, the model prices and the USD to EUR rate, and its comment on the budget
describes phase 1's behaviour (static reply, no cheaper-model fallback)

### Story 2.3: One visitor cannot flood Clio

As Nestor,
I want a per-IP rate limit at the HTTP layer,
So that a script or a loop cannot run up costs or fill the database.

**Acceptance Criteria:**

**Given** DRF throttling in `api`, keyed on `CF-Connecting-IP` with counters in Redis
**When** one IP sends more than 40 messages in 20 minutes, or more than 120 in a day
**Then** the API returns 429 with a `Retry-After` header and the `rate_limited` static message from the core's
catalog, in the page language of the request (FR9, AD-4, AD-6)
**And** rejected requests never reach the core, are not stored, and are only counted in the logs, without the IP

**Given** a request with `X-Forwarded-For` but a different `CF-Connecting-IP`
**When** it is throttled
**Then** only `CF-Connecting-IP` counts; `X-Forwarded-For` is never trusted (ADR 5)

**Given** several gunicorn workers
**When** the limit is counted
**Then** the counters are shared in Redis, so the limit does not multiply by workers (AD-6)
**And** tests cover both windows and the header choice

**Given** a throttled request whose body has no valid `page_language`
**When** the 429 is built
**Then** the static message is in English

### Story 2.4: A production host that only Cloudflare can reach

As Nestor,
I want the EC2 instance, nginx, the origin certificate and Cloudflare set up as the ADRs describe,
So that Clio has a home at `api.nestorbracho.com` that cannot be reached around Cloudflare.

**Acceptance Criteria:**

**Given** one EC2 instance with Docker Compose and the Systems Manager agent
**When** I inspect its security group
**Then** it accepts only HTTPS from Cloudflare's published IP ranges and has no SSH port open (ADR 3, ADR 5, AD-14)
**And** a documented way exists to refresh those ranges

**Given** nginx in the Compose file
**When** Cloudflare connects
**Then** nginx terminates TLS with a Cloudflare origin certificate whose CSR and private key were generated on the
instance, and SSL/TLS is Full (strict) for `api.nestorbracho.com`, a proxied record in the site's zone
**And** nginx adds `Cache-Control: no-store` with `always` to every response, errors included (FR10)

**Given** the instance
**When** I read the runbook in `docs/`
**Then** it says how the host was built, where `.env` lives (only on the instance, never in the image), and how to
recreate it; it holds no secrets, account ids or IP addresses
**And** Docker uses the `json-file` log driver with rotation

**Given** phase 1's scope
**When** the host is built
**Then** it is built by hand from the runbook (AWS console or CLI), not with infrastructure as code; Terraform is
noted as a later option
**And** the dev agent writes the runbook, the production Compose file and the nginx configuration; Nestor runs the
steps in AWS and Cloudflare

### Story 2.5: Every merge to main can be deployed, and rolled back, by tag

As Nestor,
I want GitHub Actions to build one image per commit and deploy it through OIDC and Systems Manager,
So that deploys are repeatable, need no SSH or stored AWS keys, and can be undone.

**Acceptance Criteria:**

**Given** a push to `main` with passing checks
**When** the workflow runs
**Then** it builds one image tagged with the commit SHA and publishes it to GHCR, with no secrets baked in (AD-14)

**Given** the deploy job
**When** it reaches AWS
**Then** it assumes an IAM role through GitHub's OIDC, trusted only for this repository's `main` branch and
environment, with no long-lived AWS keys in GitHub
**And** it runs a Systems Manager command on the instance that pulls the tag, runs the migrations, restarts the
Compose services that run the image, and checks `/healthz`; a failed check fails the job

**Given** a bad deploy
**When** I run the workflow manually with a previous SHA
**Then** that tag is deployed the same way, which is the rollback; the runbook notes that every migration must work
with the image already running

**Given** the first successful deploy
**When** I post to `https://api.nestorbracho.com/api/chat/` from an allowed origin
**Then** Clio answers through Cloudflare

### Story 2.6: The protections are proven in production

As Nestor,
I want to test the rate limit, the spending cap and the kill switch against production,
So that phase 1's definition of done is met with evidence, not assumptions.

**Acceptance Criteria:**

**Given** production
**When** I run a scripted burst from one IP past 40 messages in 20 minutes
**Then** the API returns 429 with the static message, and the rejected requests are not in the database

**Given** `ANTHROPIC_MONTHLY_BUDGET_EUR` lowered below the month's spend
**When** a visitor posts a message
**Then** Clio answers with the `budget_reached` message without calling the model, and after restoring the threshold
she answers normally

**Given** `ASSISTANT_ENABLED=false` applied with the documented command
**When** a visitor posts a message
**Then** Clio answers with the `disabled` message, and turning it back on restores normal answers, with no deploy

**Given** the Anthropic Console
**When** the tests are done
**Then** a spending limit slightly above the cap is set there as a safety net (ADR 2, NFR3)
**And** the results are recorded in `docs/` with dates and outcomes, and no IP addresses or visitor text
**And** the dev agent writes the test scripts and the record template; Nestor runs them and sets the Console limit

## Epic 3: Data is kept safely and can be recovered

Message text is emptied after 90 days, a nightly backup lands in S3 and expires after 14 days, a heartbeat monitor
alerts when a backup is missing, and a restore has been tested.

### Story 3.1: Visitors' words are forgotten after 90 days

As a visitor,
I want what I wrote, and what Clio answered, to be deleted after 90 days,
So that my conversation is not kept longer than the privacy notice says.

**Acceptance Criteria:**

**Given** a `cron` service in the Compose file, running supercronic 0.2.51 with the API image and a crontab in
`deploy/` (AD-13)
**When** the nightly `purge_texts` management command runs
**Then** it empties the question and answer text of messages older than 90 days, and keeps the rows with their
tokens, latency, cost, model, prompt version and reason (FR7, AD-9)
**And** running it twice changes nothing the second time, and it logs how many messages it emptied, as JSON

**Given** a conversation whose oldest messages were emptied
**When** the visitor continues it
**Then** the runner's history skips the empty messages (AD-16)

**Given** the deploy from Epic 2
**When** a new image is deployed
**Then** the `cron` service is restarted with it, like `api` (AD-14)

### Story 3.2: A nightly backup reaches S3, and silence raises an alert

As Nestor,
I want a nightly `pg_dump` in S3 and an alert when one is missing,
So that losing the instance does not lose the data, and a broken backup does not fail in silence.

**Acceptance Criteria:**

**Given** the `backup` management command, scheduled nightly in the crontab
**When** it runs
**Then** it writes a `pg_dump` of the database to an S3 bucket encrypted at rest, through the instance's IAM role,
with no AWS keys in `.env` or the image (FR8)
**And** the role can only write and read objects in that bucket, and cannot delete them (expiry is the bucket's job)

**Given** the bucket
**When** an object is 14 days old
**Then** a lifecycle rule expires it, so no copy of a text outlives 104 days (AD-9, NFR5)

**Given** a backup that succeeds
**When** it finishes
**Then** it pings the heartbeat monitor (Healthchecks.io, free plan), whose check URL is in `.env`; a failed backup
does not ping, and the monitor emails Nestor when a night's ping is missing (AD-13)
**And** `pg_dump` comes from `postgresql-client` 18, installed in the API image (the `cron` service shares it), so
no container needs access to the Docker socket
**And** the runbook in `docs/` records the bucket, lifecycle and monitor setup without secrets or account ids

### Story 3.3: A restore is proven to work

As Nestor,
I want to restore the latest backup into a throwaway database and check it,
So that phase 1 ends with proof that the backups can bring Clio back.

**Acceptance Criteria:**

**Given** the `restore_check` management command
**When** I run it on the instance
**Then** it downloads the latest dump from S3, loads it into a throwaway database, checks that the migrations table
and the conversation and message tables are present with rows, then drops the throwaway database (AD-13)
**And** it never touches the live database, and it exits non-zero when any check fails

**Given** the definition of done
**When** the first restore in production succeeds
**Then** its date and outcome are recorded in `docs/`, with no visitor data (FR8)
**And** the runbook says how to restore into the live database for real

**Given** the crontab
**When** a week passes
**Then** `restore_check` runs every Sunday and pings a second Healthchecks.io check only on success, so a corrupt
backup raises an alert before it is needed

## Epic 4: Phase 1 closes with its baseline

Nestor can extract latency p50/p95 and average cost per conversation, and annotates by hand the share of recruiter
and client conversations and ten bad or invented answers, without visitor data entering the public repository.

### Story 4.1: Nestor can pull the baseline numbers from production

As Nestor,
I want a report of latency and cost over a date range,
So that phase 1 has measured numbers for every later phase to beat.

**Acceptance Criteria:**

**Given** the `baseline_report` management command and a date range in UTC
**When** I run it on the instance
**Then** it prints latency p50 and p95 over messages with reason `answered`, the average cost per conversation, the
number of conversations and messages, the count of messages by reason and the share of cut-off answers (NFR7)
**And** it reads only the metric fields, so its output never holds visitor text

**Given** a range with no messages
**When** I run it
**Then** it says so instead of failing
**And** tests cover the percentile and average computations against a known set of messages

### Story 4.2: Nestor can label conversations and flag bad answers

As Nestor,
I want to label each conversation by visitor type and flag bad or invented answers in the admin,
So that I can check the recruiter thesis and collect the cases that feed phase 2 and the evaluations.

**Acceptance Criteria:**

**Given** the Django admin
**When** I open a conversation
**Then** I can set a visitor type (`recruiter`, `client`, `curious`, `other`, `unlabelled` by default), and on each
message a bad-answer flag with a short note; every other field stays read-only
**And** the new fields are added with a migration that works with the image already running (AD-14)

**Given** labelled conversations
**When** I run `baseline_report`
**Then** it also prints the share of conversations by visitor type and the number of flagged answers

**Given** the 90-day retention (FR7)
**When** a flagged message's text is emptied
**Then** the flag and note stay, and the runbook warns that annotation must happen before the text is purged

### Story 4.3: The phase 1 baseline is recorded

As Nestor,
I want the baseline written down in the repository,
So that phase 2 starts from a known before, and the case study and CV entry use measured data only.

**Acceptance Criteria:**

**Given** enough real traffic, as Nestor judges it
**When** the baseline is recorded
**Then** `docs/baseline-phase-1.md` holds the date range, the sample size, latency p50 and p95, the average cost per
conversation, the share by visitor type and the share of cut-off answers (NFR7)
**And** it says whether p95 makes streaming worth reconsidering

**Given** the ten bad or invented answers
**When** Nestor records them
**Then** each is rewritten as a paraphrased question with what was wrong and the expected answer, with no visitor
text, names or personal data, ready to become evaluation cases in phase 3
**And** the file follows brief §3 and the public-repository rules of ADR 1
