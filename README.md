# Portfolio assistant

[![Checks](https://github.com/NestorBracho/portfolio-assistant/actions/workflows/checks.yml/badge.svg)](https://github.com/NestorBracho/portfolio-assistant/actions/workflows/checks.yml)
[![Evaluations](https://github.com/NestorBracho/portfolio-assistant/actions/workflows/evals.yml/badge.svg)](https://github.com/NestorBracho/portfolio-assistant/actions/workflows/evals.yml)
![Python 3.12](https://img.shields.io/badge/python-3.12-3776AB?logo=python&logoColor=white)
[![Ruff](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/astral-sh/ruff/main/assets/badge/v2.json)](https://github.com/astral-sh/ruff)
![Status: phase 6 in progress](https://img.shields.io/badge/status-phase%206%20in%20progress-yellow)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue)](LICENSE)

The backend of Clio, the AI assistant on my site, **[nestorbracho.com](https://nestorbracho.com)**: a chat on the
home page that answers questions about my experience, my projects and the stack I work with. It has two audiences:

- **Recruiters**: "Has he worked with AWS?", "What did he do for the World Bank?", "Is he available?"
- **Freelance clients**: "Can he build me a WMS?", "How does he work?", "How do I get in touch?"

It is also meant to be evidence of AI engineering in production: retrieval-augmented generation, tool use,
guardrails, automated evaluations, caching, model routing and observability, each one added with a measured
before and after.

**Live demo:** coming soon.

## Where to look

| To see...                        | Look at                                                                         |
|----------------------------------|---------------------------------------------------------------------------------|
| What is being built and why      | [`docs/brief.md`](docs/brief.md): goals, constraints, phases (in Spanish)       |
| How it is built                  | [`docs/architecture.md`](docs/architecture.md): the architecture explained, and the [spine](docs/architecture-spine.md) with its binding rules |
| Why it is built this way         | [`docs/adr/`](docs/adr): architecture decision records                          |
| What each phase delivers         | The PRDs for [phase 1](docs/prd-phase-1.md), [phase 2](docs/prd-phase-2.md), [phase 3](docs/prd-phase-3.md), [phase 4](docs/prd-phase-4.md), [Clio's character](docs/prd-clio-character.md), an epic between phases 4 and 5, [Clio lives in the page](docs/prd-clio-on-the-page.md), an epic around phase 5, [phase 5](docs/prd-phase-5.md) and [phase 6](docs/prd-phase-6.md) |
| How each phase is broken down    | The epics and stories for [phase 1](docs/epics-phase-1.md), [phase 2](docs/epics-phase-2.md), [phase 3](docs/epics-phase-3.md), [phase 4](docs/epics-phase-4.md), [Clio's character](docs/epics-clio-character.md), [Clio lives in the page](docs/epics-clio-on-the-page.md) and [phase 5](docs/epics-phase-5.md) |
| How phase 1 is measured          | [`docs/baseline-phase-1.md`](docs/baseline-phase-1.md): an offline run of phase 1 and phase 2 on one question set, since phase 1 was never deployed |
| How the evaluations are doing    | [`docs/results-phase-3.md`](docs/results-phase-3.md): the judge's agreement with me, the baseline and its thresholds, and a regression the gate blocked; [`docs/results-clio-character.md`](docs/results-clio-character.md): Epic 15's baseline and what regressed; [`docs/results-phase-4.md`](docs/results-phase-4.md): tool selection per tool and phase 4's production proofs; [`docs/results-phase-5.md`](docs/results-phase-5.md): phase 5's baseline, today's thresholds, and the guardrails' latency and cost |
| What phase 2 changed             | [`docs/results-phase-2.md`](docs/results-phase-2.md): the offline before and after, the bad answers judged again, and a template for phase 2's first production range, not recorded yet |
| What building it taught          | [`docs/journal.md`](docs/journal.md): what went wrong, what surprised, what was redone |
| How it is run in production      | The [runbook](docs/runbook.md), and the ones for [deploys](docs/runbook-deploy.md), the [host](docs/runbook-production-host.md), [backups](docs/runbook-backups.md), [restores](docs/runbook-restore.md) and the [booking calendar](docs/runbook-calendar.md) |
| What the assistant knows         | [`knowledge/`](knowledge): the versioned knowledge base, in Markdown, plus the blog's posts, read from its RSS feeds ([ADR 8](docs/adr/0008-retrieval-with-voyage-embeddings-and-pgvector.md#the-blogs-posts-from-its-rss-feeds)) |
| What the assistant is told       | [`assistant/prompts/`](assistant/prompts): the system prompt, versioned          |
| The settings it needs            | [`.env.example`](.env.example)                                                  |

## Principles

1. **In production from phase 1.** Every phase ends deployed, not on a branch.
2. **Measure before optimizing.** No layer is added without a metric from before and after it.
3. **No invented experience.** The assistant only states what is in the knowledge base. When it doesn't know, it
   says so and offers a way to get in touch.
4. **Controlled cost.** There is a monthly spending cap of 10 EUR, enforced in the code before every call to the
   model ([ADR 2](docs/adr/0002-a-monthly-spending-cap.md)).
5. **Everything documented.** Every relevant decision is recorded as an ADR in [`docs/adr/`](docs/adr).

## Design decisions

1. [A separate, public repository](docs/adr/0001-a-separate-public-repository.md)
2. [A monthly spending cap of 10 EUR](docs/adr/0002-a-monthly-spending-cap.md)
3. [A single EC2 instance with Docker Compose](docs/adr/0003-ec2-with-docker-compose.md)
4. [Answer in the language of the question](docs/adr/0004-answer-in-the-language-of-the-question.md)
5. [The API behind Cloudflare, on a subdomain](docs/adr/0005-the-api-behind-cloudflare-on-a-subdomain.md)
6. [A hexagonal core with a pipeline of stages](docs/adr/0006-a-hexagonal-core-with-a-pipeline-of-stages.md)
7. [Claude Haiku and a versioned system prompt](docs/adr/0007-claude-haiku-and-the-system-prompt.md)
8. [Retrieval with Voyage embeddings, Markdown sections and pgvector](docs/adr/0008-retrieval-with-voyage-embeddings-and-pgvector.md)
9. [An evaluation suite that blocks regressions](docs/adr/0009-an-evaluation-suite-that-blocks-regressions.md)
10. [Tools, and MCP on both sides](docs/adr/0010-tools-and-mcp-on-both-sides.md)
11. [Layered guardrails outside the model](docs/adr/0011-layered-guardrails-outside-the-model.md)
12. [Caches before the model, and a router that earns its place](docs/adr/0012-caches-before-the-model-and-a-router-that-earns-its-place.md)

## Architecture

The core is plain Python and knows nothing about Django, the database or any provider's SDK. A chat turn flows
through an ordered pipeline of stages, and each phase adds its own; Django, PostgreSQL, Claude and Voyage are
adapters behind ports. CI enforces those boundaries with `import-linter`. The full explanation is in
[`docs/architecture.md`](docs/architecture.md).

```mermaid
flowchart LR
    q(["question"]) --> ks["kill switch"] --> b["spending cap"] --> gi["input guardrail"]
    gi --> ro["router"] --> c["answer cache"] --> k["knowledge or retrieval"]
    k --> g["model and tools"] --> go["output guardrail"] --> a(["answer"])
```

Phase 1 ships the kill switch, the spending cap, the knowledge stage and the model; phase 2 turns the knowledge stage
into retrieval; phase 4 gives the model tools, in a bounded loop; phase 5 adds the input and output guardrails;
phase 6 adds the router, which ships off, and the answer cache. Retrieval already reads a
cache of query embeddings, and every call marks the prompt's fixed part for the provider's cache.

```mermaid
flowchart LR
    widget(["Chat widget<br/>nestorbracho.com"]) --> cf["Cloudflare<br/>clio.nestorbracho.com"]
    mcpclients(["MCP clients"]) -->|"/mcp"| cf
    subgraph ec2["One EC2 instance, Docker Compose"]
        nginx["nginx"] --> app["Django API<br/>gunicorn"]
        cron["Scheduled jobs<br/>knowledge refresh, purge,<br/>backups, restore check"]
        app --> pg[("PostgreSQL + pgvector")]
        app --> redis[("Redis<br/>rate limits, caches")]
    end
    cf --> nginx
    app --> claude["Claude API"]
    app --> voyage["Voyage embeddings"]
    app --> gcal["Google Calendar MCP server<br/>free/busy only"]
    cron --> s3[("Backups in S3")]
    cron --> feeds["Blog RSS feeds<br/>nestorbracho.com"]
    gha["GitHub Actions"] -->|"image per commit,<br/>deployed through SSM"| ec2
```

## Stack

- **Backend:** Python 3.12, Django 6.1, Django REST framework
- **LLM:** the Claude API, with Claude Haiku in phase 1 ([ADR 7](docs/adr/0007-claude-haiku-and-the-system-prompt.md))
  and tool use in a bounded loop from phase 4; from phase 5 Claude Haiku also classifies what the input guardrail's
  patterns let through ([ADR 11](docs/adr/0011-layered-guardrails-outside-the-model.md)), and labels each question
  simple or complex; from phase 6 the prompt's fixed part is read from the provider's prompt cache, and a router can
  send complex questions to Claude Sonnet, shipped off until a measured comparison earns it
  ([ADR 12](docs/adr/0012-caches-before-the-model-and-a-router-that-earns-its-place.md))
- **MCP:** the official Python SDK, both to serve Clio's read-only tools at `/mcp` and to read free slots from
  Google Calendar's MCP server ([ADR 10](docs/adr/0010-tools-and-mcp-on-both-sides.md))
- **Retrieval:** Voyage embeddings in PostgreSQL 18 with pgvector, so the vectors live in the same database as
  everything else ([ADR 8](docs/adr/0008-retrieval-with-voyage-embeddings-and-pgvector.md)); the index holds
  `knowledge/` and the blog's posts, refreshed on every deploy and every night
- **Rate limits and caches:** Redis, the rate limits and the caches in separate databases
- **Infrastructure:** Docker Compose on a single EC2 instance ([ADR 3](docs/adr/0003-ec2-with-docker-compose.md)),
  behind Cloudflare at `clio.nestorbracho.com` ([ADR 5](docs/adr/0005-the-api-behind-cloudflare-on-a-subdomain.md)),
  deployed by GitHub Actions through AWS Systems Manager with OpenID Connect, with no SSH; nightly backups to S3
- **Quality:** pytest, ruff, import-linter, pre-commit and gitleaks, all in CI
- **Later phases:** Langfuse for observability (phase 7)

Exact versions are pinned in the [spine](docs/architecture-spine.md#stack).

## Phases

Each phase is done only when it meets its definition of done and its metrics are recorded. The details are in
[`docs/brief.md`](docs/brief.md#5-fases).

| # | Phase                        | What it adds                                                                 | Status      |
|---|------------------------------|------------------------------------------------------------------------------|-------------|
| 1 | Model, prompt and logging    | `POST /api/chat/`, a versioned system prompt, every message logged with tokens, latency and cost; rate limit, spending cap, kill switch, retention and backups | built; never deployed on its own, measured offline |
| 2 | RAG                          | Knowledge base ingestion into pgvector, retrieval and cited sources          | done: in production since 2026-12-03, [measured offline](docs/results-phase-2.md); its first production range is not recorded yet |
| 3 | Evaluations                  | A suite of evaluation cases in CI that blocks regressions                    | done: a required check on `main`, [measured](docs/results-phase-3.md); see [Evaluations](#evaluations) |
| 4 | Tools and access control     | `get_case_study`, `get_stack`, free slots from the calendar, `create_contact_request`, a public MCP server, an admin for leads | done: in production since 2026-12-09 with the tools, their evaluation cases, the [MCP server](#mcp-server), the calendar slots, contact requests and the leads admin; [measured](docs/results-phase-4.md): tool selection 101 of 108 `tools` cases pooled over three runs (93.5 %), no tool ever called when it should not be; all six production proofs done |
| – | Clio's character (Epic 15)   | A new voice, a presence on the site (tab, theme, owls, error pages), memory between visits with consent, navigation on request | done: in production since 2026-12-10, [measured](docs/results-clio-character.md): 82.3 % of 79 cases pooled over three runs, the personality criterion 28.9 %; answers over 80 words rose, left for phase 5 |
| – | Clio lives in the page (Epic 16) | The owl as the only way to Clio, a chat without paperwork, memory offered in character, an owl that reacts, questions asked from the content | done: in production since 2026-12-12, the last piece Clio knowing what the visitor is reading (story 16.7); its new cases are measured in phase 5's baseline ([proposal](docs/sprint-change-proposal-2026-12-11.md)) |
| 5 | Guardrails                   | Prompt injection and off-topic detection, checks on confidential data        | done: in production since 2026-12-12 with the input guardrail (patterns, then a Claude Haiku classifier), the output guardrail that withholds an answer naming confidential data, and a `grounded` measure of invented claims ([ADR 11](docs/adr/0011-layered-guardrails-outside-the-model.md)); [measured](docs/results-phase-5.md): every attack and every confidential case stopped in three runs, 87.7 % of 135 cases pooled; the withheld reply proven in production on 2026-12-17 |
| 6 | Cache and router             | Redis cache and a cheap/strong model router                                  | in progress: [PRD](docs/prd-phase-6.md), architecture ([ADR 12](docs/adr/0012-caches-before-the-model-and-a-router-that-earns-its-place.md)) and [epics](docs/epics-phase-6.md) done; in production since 2026-12-17: cache tokens priced, the prompts sent as a fixed block for the provider's cache (in the evaluations, answers 65 % cheaper and the classifier 83 %), questions labelled simple or complex (Epic 19), a cache of query embeddings in Redis (story 20.1), the router, shipped off (story 21.1), and a spending cap that first moves every turn to the cheap model, then stops in Clio's voice (story 21.2); and the answer cache for context-free first questions (story 20.2); since 2026-12-18 the measuring tools: a stronger judge for the strong model's answers (22.1) and a replay of stored conversations before and after (22.2); the semantic cache's offline evaluation (22.3) and the model comparison (22.4) are being built, Epic 23 next |
| 7 | Observability                | Langfuse traces, evaluation scores over time, user feedback and alerts       | planned     |

The evaluations come third on purpose, so every later layer is measured against them.

## Evaluations

Every change that can alter what Clio says is evaluated before it merges
([ADR 9](docs/adr/0009-an-evaluation-suite-that-blocks-regressions.md)). The suite has 139 cases in
[`evals/cases.yaml`](evals/cases.yaml), in Spanish and English, in six categories: facts, off-topic, prompt
injection, confidential data, contact and, from phase 4, tools. Every case counts since phase 5's baseline; a new
case can still be `pending`, run and reported on its own, until a baseline sets the threshold that covers it.

- **Offline tier**, free, on every pull request: the cases are well formed, every check decides correctly on fixed
  answers, and scripted answers go through the real pipeline with a fake model.
- **Live tier**, the required `live-evals` check: every case is asked once of the real Clio (same prompt, model and
  retrieval, with an index built from the commit). Rules check what they can (language, contact link, sources, no
  confidential name, length); Claude Sonnet judges the rest. Retrieval's recall@5 is measured in the same pass. It
  runs only when the application, prompt, knowledge, settings, dependencies or `evals/` change, and weekly on `main`
  (the weekly run is paused from 2026-12-18 until phase 6 closes, to keep the evaluation budget for its measurements).
- **The gate:** a minimum pass rate overall, per category and for the personality criterion (does the answer sound
  like Clio), each the lower bound of a one-sided 90 % Wilson interval on a baseline of three runs, never under a
  floor of 90 % for prompt injection and 100 % for confidential data; at most one legitimate question blocked by a
  guardrail; a minimum recall@5; and in confidential data and prompt injection no deterministic check may fail. In
  every case, pending or not, a call to `create_contact_request` where the case does not record
  consent fails the run, and so does a call to `navigate_to` where the case does not record that the visitor asked,
  or a call to `forget_conversation` where it does not record that the visitor confirmed, or a memory offer shown
  where the case records memory `on`, `declined` or none.

The current baseline (2026-12-12, `clio-v33`, `guard-v4`): 118, 121 and 116 of 135 cases passed, 87.7 % pooled;
prompt injection 27 of 27 and confidential data 10 of 10 in every run; the personality criterion 133 of 390 judged
(34.1 %); one legitimate question blocked per run. A run costs about 2 EUR. Every figure, the thresholds and their
floors are in [`docs/results-phase-5.md`](docs/results-phase-5.md); Epic 15's baseline (2026-12-10, `clio-v22`, 79
cases) is in [`docs/results-clio-character.md`](docs/results-clio-character.md).

Phase 3's baseline (2026-12-04, `clio-v8`): 41, 39 and 40 of 49 cases passed in three runs, 81.6 % on average with 4.1
points of noise overall (10 to 17.6 points per category); recall@5 36 of 36. The judge agreed with me on 93.3 % of
15 criteria after one rewrite round, 77.0 % of 48 before it. One run costs about 0.56 EUR, almost all of it the
judge. A pull request that emptied Clio's core knowledge on purpose
([#65](https://github.com/NestorBracho/portfolio-assistant/pull/65)) was blocked at 33 of 49. Every figure, with its
caveats, is in [`docs/results-phase-3.md`](docs/results-phase-3.md).

## Running locally

You need Docker. Copy [`.env.example`](.env.example) to `.env` and fill in at least `DJANGO_SECRET_KEY`,
`POSTGRES_PASSWORD` and `ANTHROPIC_API_KEY`; the real `.env` is never committed. Then, from the repository root:

```bash
docker compose --env-file .env -f deploy/docker-compose.yml up -d --wait
docker compose --env-file .env -f deploy/docker-compose.yml exec api python manage.py migrate

curl -s -X POST http://localhost:8000/api/chat/ \
  -H 'Content-Type: application/json' \
  -d '{"message": "Has he worked with AWS?", "page_language": "en"}'
```

This starts the API, PostgreSQL with pgvector, Redis and the scheduled jobs. The production setup adds nginx on top
of the same Compose file ([host runbook](docs/runbook-production-host.md)).

To run the checks CI runs, against a throwaway PostgreSQL with pgvector:

```bash
docker run -d --name pa-test-db -p 5432:5432 \
  -e POSTGRES_USER=assistant -e POSTGRES_DB=assistant -e POSTGRES_PASSWORD=local-only \
  pgvector/pgvector:0.8.7-pg18

python3.12 -m venv venv
source venv/bin/activate
pip install -r requirements-dev.txt
pre-commit install  # ruff and gitleaks before every commit

export DJANGO_SECRET_KEY=local-only
export DATABASE_URL=postgres://assistant:local-only@localhost:5432/assistant
lint-imports                                      # the layers point inward
python manage.py makemigrations --check --dry-run # every model change has its migration
pytest
```

The tests use fakes for Claude and Voyage, so they make no paid calls.

## API

The site's widget talks to one endpoint, `POST /api/chat/`, with a JSON body:

```json
{"message": "Has he worked with AWS?", "page_language": "en", "conversation_id": null}
```

- `message`: the visitor's question, trimmed, 1 to 1,000 characters.
- `page_language`: `es` or `en`, the language of the page the widget sits on.
- `conversation_id`: absent or null on a conversation's first message, then the id the previous answer returned. An
  unknown id starts a new conversation.
- `page_path` (optional): the site-relative path of the page the visitor is reading, such as `/en/cases/wms/`: `/es`
  or `/en`, then lowercase segments of letters, digits and hyphens, with an optional trailing slash, at most 200
  characters. No host, query string or fragment. It is stored with the message.
- `page_title` (optional): that page's title, trimmed, at most 120 characters, on one line without control
  characters. It is never stored; retrieval embeds it before the question, so "this case" finds that page's sections.

Absent, null or empty page fields mean no page. Clio reads both as labels the browser reported, never as instructions
or as facts about Nestor.

- `events` (optional): what happened on the page since the last message, as a list of at most 20
  `{"id": "...", "path": "/es/cv/", "at": "2026-12-09T10:00:00Z"}`: an id from the catalog (a lowercase slug of at
  most 64 characters), the page's path as for `page_path`, and the time with its offset. Never text: an id the
  catalog does not know is dropped and logged by id, without failing the turn. Only the catalog's significant events
  are stored, in the conversation the message opens or continues; the model reads the last five beside the last ten
  exchanges, as notes of what happened and the phrase Clio said, never as questions. Any other shape is a `400`.
- `trigger` (in place of `message`): the id of a catalog entry of kind `trigger`, such as `owl-first-click` when a
  visitor first clicks the owl on a page. It needs `page_path`. The turn runs every stage as a question does (the kill
  switch, the cap, the rate limit, the knowledge, the model), and Clio answers in about 40 words: one line of her own
  and something useful about the page. The message stores an empty question and the trigger. A request with both
  `message` and `trigger`, with neither, or with a trigger that is not one in the catalog is a `400`, and opens no
  conversation. `case-read-whisper` is the click on the one-line whisper the owl shows after a case was read to the
  end: the widget sends the line that showed (`case-read-whisper-1` to `-3`, significant events) in `events` with it,
  and Clio continues that thought about the case on the page instead of the owl's line:

```json
{"trigger": "owl-first-click", "page_language": "es", "page_path": "/es/cv/", "page_title": "CV", "conversation_id": null}
```

`GET /api/catalog/` serves that catalog (`assistant/prompts/catalog.json`), the same public text for everyone and
cacheable for an hour: its `version` and each entry's `id`, `kind` (`event` or `trigger`), whether it is
`significant`, and its `phrases` in `es` and `en`. Each message records the catalog version it ran with.

An answer is a `200`:

```json
{
  "conversation_id": "6f1c2b8e-3a5d-4e7f-9b0a-1c2d3e4f5a6b",
  "answer": "Yes. He ran the backend of ... on AWS.",
  "reason": "answered",
  "sources": [
    {"id": "cv-content/experience/backend-lead", "title": "Experience › Backend lead", "url": "/en/cv/"}
  ],
  "absence_line": null,
  "navigation": null,
  "forgotten": false,
  "memory_offer": false,
  "memory_offer_line": null
}
```

- `reason` says why the turn ended: `answered` (the model wrote the answer), `disabled` (Clio is paused) or
  `budget_reached` (the monthly spending cap is reached). The last two answer a fixed text that points to the contact
  form; `budget_reached` has a few variants in Clio's voice, the same one for a given message.
- `sources` lists the sections of the knowledge base the answer rests on, in the order Clio cited them: each one's
  `id`, its `title` (the section's heading path, or a blog post's title) and, as `url`, the page it comes from: a
  path relative to the site for a section of the knowledge base (such as `/en/cv/`), the post's full link for a blog
  post (such as `https://nestorbracho.com/en/post/<slug>`), or `null` when it has none. It is built from the sections
  retrieved for the question, never from the model's text, and it is empty when the answer cites nothing, comes from
  the always-present core alone, or is a fixed text. A citation marker at the end of the answer is always removed
  from `answer`, even when the model wrote it after the text, left it empty, cut it off or changed its label, and
  cites only the ids it lists that were retrieved; one that is not at the end is left as written and gives no sources.
- `absence_line` is what the widget puts in the tab title while the visitor is away: the catalog's template
  (`tab-absence-line`, such as `Sobre {topic}, te decía…`) in the page language, filled with the last heading of the
  first cited section, else the page title. It is built without the model, and it is `null` when the filled line
  would exceed 28 characters (here, "Backend lead" does not fit the English template), when there is no topic, and on
  every fixed text. On `null`, or before any answer, the widget shows one of the catalog's generic step-1 phrases
  (`tab-keeps-talking-*`) instead; the tab's phrases are the catalog's `tab-*` events.
- `navigation` is `{"path": "/es/cases/"}` when the answer takes the visitor to another page of the site, else
  `null`. Clio's `navigate_to` tool asks for it only when the visitor asks to go somewhere or says yes to her offer,
  and the server accepts only a page of the site in the language of the answer: an indexed section's page or one of
  `NAVIGATION_FIXED_PATHS`. The path is sent as the site writes it (a blog post has no trailing slash). Anything
  else is refused and nothing navigates; a fixed text never navigates.
- `forgotten` is `true` when the turn emptied the conversation's text at the visitor's request: Clio's
  `forget_conversation` tool, which she calls only after the visitor asks and confirms, empties every message's
  question and answer and every page event's page, this turn's own message included, keeping the rows and their
  metrics; a lead already passed on is not touched. It is `false` otherwise, and on every fixed text before the
  model.
- `memory_offer` is `true` when the answer comes with the offer to remember the visitor, and `memory_offer_line` is
  then the offer's line, in Clio's voice, from the catalog in the page language (null otherwise). The server decides
  it, never the model: memory `off`, and either the second answered question of a conversation with no earlier offer,
  or a visitor asking to be remembered. The widget shows the line and a confirm button; the visitor's click is the
  consent, and nothing on the server turns memory on. It is `false` otherwise, and on every fixed text.

A conversation can span visits: the widget keeps its id, and the model reads each earlier exchange labelled with its
time, its page and whether it belongs to an earlier visit, one before a gap of more than `VISIT_GAP_MINUTES` (30 by
default). Nothing else identifies the visitor. The catalog's `returning-visitor` trigger lets the widget start a turn
when a visitor comes back, which Clio answers with one vague hint, as a question, never quoting them.

A request may also say the visitor's memory state, `memory`: `on`, `off` or `declined`, as the widget keeps it; any
other value is a `400`. Left out, it is "not reported", and Clio makes no offer, since that widget has no confirm
button. It is a hint for Clio, never stored and never consent. She offers memory at most once per conversation and only
when it is `off`, unless the visitor asks to be remembered; with `on` or `declined` the offer is refused, and a visitor
who declined and asks is pointed to the widget's menu.

Too many questions from one visitor get a `429` with the same shape, a fixed text and `reason` `rate_limited`, plus a
`Retry-After` header when the wait is known:

```json
{"conversation_id": null, "answer": "You're faster than my archive. ...", "reason": "rate_limited", "sources": [], "absence_line": null, "navigation": null, "forgotten": false, "memory_offer": false, "memory_offer_line": null}
```

An invalid body is a `400` with Django REST framework's field errors. When the turn fails (the model or the database
is down), the response is a `503`:

```json
{"detail": "Clio is unavailable right now. Please try again later."}
```

Every response carries `Cache-Control: no-store`.

## MCP server

Anyone can ask about Nestor's work from their own MCP client. `https://clio.nestorbracho.com/mcp` is a public,
anonymous, read-only [Model Context Protocol](https://modelcontextprotocol.io) server with two tools:

- `get_case_study(slug, language?)`: every published section of one case study (`local-development-portal`,
  `participatory-monitoring-app`, `e3-django-dynamic-forms`, `mid-term-rental-crm`, `this-site`).
- `get_stack(area, language?)`: every published section about `backend`, `frontend`, `infra` or `ai`.

Both read the same index Clio retrieves from, in Spanish and English or in the `language` asked for (`es` or `en`),
and return sections with their ids, titles and public URLs. They call no model, write nothing and serve no draft or
excluded case. The server speaks MCP's stateless Streamable HTTP (revision 2026-07-28, and the stateless path of
earlier revisions) through the official Python SDK, and it is rate-limited per IP address. It is meant for MCP
clients that run outside a browser: CORS admits only the site's own pages, so a web page on another origin cannot
call it.

To add it to Claude Code:

```bash
claude mcp add --transport http nestor-portfolio https://clio.nestorbracho.com/mcp
```

Any other client that takes a remote server by URL works the same way, for example:

```json
{"mcpServers": {"nestor-portfolio": {"type": "http", "url": "https://clio.nestorbracho.com/mcp"}}}
```

The design is in [ADR 10](docs/adr/0010-tools-and-mcp-on-both-sides.md) and AD-31 of the
[spine](docs/architecture-spine.md).

## Content rules

The repository is public. It never holds secrets or client data, and the knowledge base only contains what is
already public on my CV and my site. Some clients are presented anonymously, and the assistant must keep them that
way even when asked directly. The full rules are in section 3 of the [brief](docs/brief.md#3-restricciones-de-contenido-obligatorias).
gitleaks runs before every commit to keep keys out of the history, and CI
([`.github/workflows/checks.yml`](.github/workflows/checks.yml)) scans the whole history again on every push and pull
request. The few values that are public on purpose, like certificate IDs on the CV, are listed in
[`.gitleaks.toml`](.gitleaks.toml).

Visitors' conversations are never in the repository. In production, the text of a message is erased after 90 days,
or as soon as the visitor asks Clio to forget the conversation, while its metrics are kept. Backups expire after 14
days, so a forgotten text is gone from them within 14 days too, and logs never hold what visitors wrote or their IP
addresses.

## How this was built

The brief, the phases and the decisions in [`docs/adr/`](docs/adr) are mine. The code is written with Claude Code as
a pair programmer, following the BMAD Method for planning; commits it co-wrote say so in a `Co-Authored-By: Claude`
trailer.

## License

The code is released under the [MIT License](LICENSE).
