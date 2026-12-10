# How the assistant is built

This page explains the architecture of Clio, the assistant on [nestorbracho.com](https://nestorbracho.com), and why
it is shaped this way. The binding rules for the code are in the [architecture spine](architecture-spine.md), and each
decision is recorded in [`docs/adr/`](adr).

## The problem it is shaped around

The assistant is built in seven phases, and each one ships to production with a measured before and after
([brief, section 5](brief.md#5-fases)):

1. Model, prompt and logging
2. Retrieval over a knowledge base (RAG)
3. Automated evaluations in CI
4. Tools: case studies, stack, contact requests

   Then Epic 15, outside the seven phases: Clio's character, memory between visits and navigation
   ([PRD](prd-clio-character.md))

   Then Epic 16's block A, outside the seven phases: Clio lives in the page, first the chat without paperwork, the
   first poke fixed and the memory offer ([PRD](prd-clio-on-the-page.md)). Its block B (the owl as the only entry and
   her reactions, in `blogweb`) runs beside phase 5; block C (reading context, the one earned intervention) with or
   after it

5. Guardrails against prompt injection and off-topic use
6. A cache and a router between a cheaper and a stronger model
7. Observability with Langfuse

Almost every phase adds a step between a visitor's question and Clio's answer. The architecture has one job: let each
phase add its step without rewriting the ones before it, and let each step be switched off to measure what it adds.

## The shape: a hexagon with a pipeline inside

```mermaid
flowchart LR
    subgraph outside["Adapters"]
        api["HTTP API<br/>Django REST framework"]
        model["Claude"]
        store["PostgreSQL<br/>via the Django ORM"]
        knowledge["Knowledge base"]
        clock["Clock"]
    end
    subgraph core["Core: plain Python"]
        runner["Turn runner"] --> stages["Ordered stages"]
    end
    api --> runner
    stages -.->|"LanguageModel port"| model
    runner -.->|"ConversationStore port"| store
    stages -.->|"KnowledgeSource port"| knowledge
    stages -.->|"Clock port"| clock
```

The **core** is plain Python. It knows nothing about Django, the database or Anthropic's SDK, and CI fails if it ever
imports them. It talks to the outside world only through four **ports**: the language model, the conversation store,
the knowledge source and the clock. Django, PostgreSQL and Claude are **adapters** plugged into those ports.

Inside the core, a chat turn is a **pipeline of stages**. The turn is an immutable value. Each stage receives it and
either passes on a new version or ends the turn early with a reply and a reason. This is how a question travels once
all seven phases are in place:

```mermaid
flowchart LR
    q(["question"]) --> ks["kill switch"] --> b["spending cap"] --> gi["input guardrail"]
    gi --> c["cache"] --> k["knowledge or retrieval"] --> ro["router"]
    ro --> g["model and tools"] --> go["output guardrail"] --> a(["answer"])
```

Phase 1 ships the kill switch, the spending cap, the knowledge stage and the model. Later phases add the rest.

## What this buys

- **Most evaluations run in seconds and cost nothing.** Every port has a fake. Most evaluations run the core with a
  fake model and a fake store, so they are fast and deterministic. Only those that judge the quality of an answer
  call Claude.
- **A model router that is just configuration.** Two models are two adapters of the same port. Changing a model, or
  the provider, does not touch the core.
- **Layers that can be measured.** Each layer is a stage. Leaving a stage out of the list is how its before and after
  is measured.
- **Answers that can be traced.** Each message records the model, the prompt's version and a hash of its content. If an
  answer gets worse, it is clear which change produced it. CI fails if the prompt changes and its version does not.

## Rules that keep it honest

A few rules stop the design from drifting as phases are added. The full list is in the
[spine](architecture-spine.md).

- **A port needs a real boundary.** There is no interface "in case we need it later". A port exists only where the core
  meets an external system or something non-deterministic.
- **One way to end a turn early.** The kill switch, the spending cap, and later the guardrails and the cache, all end
  a turn the same way: a reply with a reason from a closed list. Real failures are exceptions, recorded and then
  raised.
- **One owner per piece of data.** One runner records every turn. One function turns token usage into euros. Each
  field of the turn has one writer.
- **Cost is controlled in the code.** Before calling the model, the spending-cap stage adds up this month's cost from
  the recorded messages. At 10 EUR it answers with a static message instead
  ([ADR 2](adr/0002-a-monthly-spending-cap.md)).
- **Privacy is a rule, not a promise.** The text of a conversation is erased after 90 days, while its metrics are
  kept. Backups expire after 14 days. Logs never hold what visitors wrote or their IP addresses.

## Running it

```mermaid
flowchart LR
    widget(["Chat widget"]) --> cf["Cloudflare<br/>clio.nestorbracho.com"]
    subgraph ec2["One EC2 instance, Docker Compose"]
        nginx["nginx"] --> app["Django API<br/>gunicorn"]
        cron["Scheduled jobs"]
        app --> pg[("PostgreSQL + pgvector")]
        app --> redis[("Redis")]
    end
    cf --> nginx
    app --> claude["Claude API"]
    cron --> s3[("Backups in S3")]
    gha["GitHub Actions"] -->|"image by commit"| ec2
```

- **One instance, one Compose file** ([ADR 3](adr/0003-ec2-with-docker-compose.md)). The same file runs the whole
  system locally.
- **Behind Cloudflare** ([ADR 5](adr/0005-the-api-behind-cloudflare-on-a-subdomain.md)). The instance only accepts
  traffic from Cloudflare, and the per-IP rate limit reads the visitor's real address from
  Cloudflare.
- **Deploys without SSH.** GitHub Actions builds one image per commit and deploys it through AWS Systems Manager,
  authenticated with OpenID Connect. Rolling back means deploying the previous commit's image.
- **Backups that are checked.** A nightly dump goes to S3, a restore is tested, and a heartbeat monitor sends an alert
  if a night's backup does not finish.

## Stack

Python 3.12, Django 6.1 and Django REST framework, the Claude API, PostgreSQL 18 with pgvector, Redis, nginx, Docker
Compose on AWS, Cloudflare and GitHub Actions. Exact versions are pinned in the [spine](architecture-spine.md#stack).

## Where to read more

- [Phase 1 PRD](prd-phase-1.md): what phase 1 delivers and how it is measured
- [Architecture spine](architecture-spine.md): every architecture rule, with what it prevents
- [ADR 6](adr/0006-a-hexagonal-core-with-a-pipeline-of-stages.md): why a hexagonal core with a pipeline
- [Brief](brief.md) (in Spanish): goals, content rules and all seven phases
