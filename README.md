# Portfolio assistant

[![Checks](https://github.com/NestorBracho/portfolio-assistant/actions/workflows/checks.yml/badge.svg)](https://github.com/NestorBracho/portfolio-assistant/actions/workflows/checks.yml)
![Python 3.12](https://img.shields.io/badge/python-3.12-3776AB?logo=python&logoColor=white)
[![Ruff](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/astral-sh/ruff/main/assets/badge/v2.json)](https://github.com/astral-sh/ruff)
![Status: planning](https://img.shields.io/badge/status-planning-lightgrey)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue)](LICENSE)

The backend of an AI assistant for my site, **[nestorbracho.com](https://nestorbracho.com)**: a chat on the home
page that answers questions about my experience, my projects and the stack I work with. It has two audiences:

- **Recruiters**: "Has he worked with AWS?", "What did he do for the World Bank?", "Is he available?"
- **Freelance clients**: "Can he build me a WMS?", "How does he work?", "How do I get in touch?"

It is also meant to be evidence of AI engineering in production: retrieval-augmented generation, tool use,
guardrails, automated evaluations, caching, model routing and observability, each one added with a measured
before and after.

**Live demo:** coming soon.

## Where to look

| To see...                      | Look at                                                            |
|--------------------------------|--------------------------------------------------------------------|
| What is being built and why    | [`docs/brief.md`](docs/brief.md): goals, constraints, phases (in Spanish) |
| What phase 1 delivers          | [`docs/prd-phase-1.md`](docs/prd-phase-1.md): the assistant's persona, requirements and lead criteria |
| How it is built                | [`docs/architecture.md`](docs/architecture.md): the architecture explained, and the [spine](docs/architecture-spine.md) with its binding rules |
| How phase 1 is broken down     | [`docs/epics-phase-1.md`](docs/epics-phase-1.md): epics and stories, mapped to every requirement and rule |
| Why it is built this way       | [`docs/adr/`](docs/adr): architecture decision records             |
| What the assistant knows       | [`knowledge/`](knowledge): the versioned knowledge base, in Markdown |
| The settings it will need      | [`.env.example`](.env.example)                                     |
| How production is hosted       | [`docs/runbook-production-host.md`](docs/runbook-production-host.md): the EC2 host, its security group, nginx and Cloudflare |
| How it is deployed and rolled back | [`docs/runbook-deploy.md`](docs/runbook-deploy.md): every merge to `main` deployed by commit SHA, and a rollback by SHA |

## Principles

1. **In production from phase 1.** Every phase ends deployed, not on a branch.
2. **Measure before optimizing.** No layer is added without a metric from before and after it.
3. **No invented experience.** The assistant only states what is in the knowledge base. When it doesn't know, it
   says so and offers a way to get in touch.
4. **Controlled cost.** There is a monthly spending cap of 10 EUR, and the assistant degrades gracefully when it
   reaches it ([ADR 2](docs/adr/0002-a-monthly-spending-cap.md)).
5. **Everything documented.** Every relevant decision is recorded as an ADR in [`docs/adr/`](docs/adr).

## Design decisions

1. [A separate, public repository](docs/adr/0001-a-separate-public-repository.md)
2. [A monthly spending cap of 10 EUR](docs/adr/0002-a-monthly-spending-cap.md)
3. [A single EC2 instance with Docker Compose](docs/adr/0003-ec2-with-docker-compose.md)
4. [Answer in the language of the question](docs/adr/0004-answer-in-the-language-of-the-question.md)
5. [The API behind Cloudflare, on a subdomain](docs/adr/0005-the-api-behind-cloudflare-on-a-subdomain.md)
6. [A hexagonal core with a pipeline of stages](docs/adr/0006-a-hexagonal-core-with-a-pipeline-of-stages.md)

## Planned architecture

```mermaid
flowchart LR
    widget(["Chat widget<br/>nestorbracho.com"]) -->|"HTTPS"| cloudflare["Cloudflare<br/>api.nestorbracho.com"]
    cloudflare -->|"HTTPS, origin certificate"| api["Django + DRF API<br/>rate limits, input guardrails"]
    api --> router{"Router"}
    router -->|"simple questions"| cheap["Cheaper Claude model"]
    router -->|"complex questions"| strong["Stronger Claude model"]
    api --> rag[("PostgreSQL + pgvector<br/>CV, cases, stack, FAQs")]
    api --> tools["Tools<br/>get_case_study, get_stack,<br/>create_contact_request"]
    api --> cache[("Redis<br/>answers, embeddings")]
    api -.->|"traces"| langfuse["Langfuse<br/>latency, cost, quality"]
    evals[["Evals<br/>pytest + GitHub Actions"]] -.->|"block regressions"| api
```

## Planned stack

- **Backend:** Python 3.12, Django, Django REST Framework
- **LLM:** the Claude API, routing between a cheaper model (Haiku family) and a stronger one (Sonnet family)
- **Retrieval:** PostgreSQL with pgvector, so the vectors live in the same database as everything else
- **Cache:** Redis
- **Observability:** Langfuse, self-hosted with Docker
- **CI:** GitHub Actions, running the evaluations on every pull request
- **Infrastructure:** AWS and Docker, on a single EC2 instance with Docker Compose
  ([ADR 3](docs/adr/0003-ec2-with-docker-compose.md)), behind Cloudflare at `api.nestorbracho.com`
  ([ADR 5](docs/adr/0005-the-api-behind-cloudflare-on-a-subdomain.md))
- **Tooling:** ruff, pre-commit, gitleaks

## Phases

Each phase is done only when it meets its definition of done and its metrics are recorded. The details are in
[`docs/brief.md`](docs/brief.md#5-fases).

| # | Phase                        | What it adds                                                                 | Status  |
|---|------------------------------|------------------------------------------------------------------------------|---------|
| 1 | Model, prompt and logging    | `POST /api/chat/`, a system prompt, every message logged with tokens, latency and cost | planned |
| 2 | RAG                          | Knowledge base ingestion into pgvector, retrieval and citations              | planned |
| 3 | Evaluations                  | A suite of at least 30 cases in CI that blocks deploys on regressions        | planned |
| 4 | Tools and access control     | `get_case_study`, `get_stack`, `create_contact_request`, an admin panel       | planned |
| 5 | Guardrails                   | Prompt injection and off-topic detection, checks on confidential data        | planned |
| 6 | Cache and router             | Redis cache, a cheap/strong model router and the monthly spending cap         | planned |
| 7 | Observability                | Langfuse traces, evaluation scores over time, user feedback and alerts       | planned |

The evaluations come third on purpose, so every later layer is measured against them.

## Run it locally

The API, PostgreSQL and Redis run with Docker Compose. Copy [`.env.example`](.env.example) to `.env` and set at least
`DJANGO_SECRET_KEY` and `POSTGRES_PASSWORD`; the real `.env` is never committed. Then, from the repository root:

```bash
docker compose --env-file .env -f deploy/docker-compose.yml up -d --wait
docker compose --env-file .env -f deploy/docker-compose.yml exec api python manage.py check
```

The API listens on port 8000. To run the checks CI runs, with Python 3.12:

```bash
python3.12 -m venv .venv
source .venv/bin/activate
pip install -r requirements-dev.txt
pre-commit install  # ruff and gitleaks before every commit
pre-commit run --all-files
lint-imports        # the core depends on nothing outside it (AD-1)
pytest              # needs DJANGO_SECRET_KEY and DATABASE_URL, from .env or the environment
```

The tests need a PostgreSQL where the `DATABASE_URL` user can create a test database. Compose does not publish its
database port, so for the tests run one of your own, for example
`docker run -d -p 5432:5432 -e POSTGRES_USER=assistant -e POSTGRES_PASSWORD=<any> pgvector/pgvector:0.8.7-pg18`
with `DATABASE_URL=postgres://assistant:<any>@localhost:5432/assistant`.

With `DJANGO_DEBUG=True`, conversations and messages can be browsed read-only in the Django admin at `/admin/`,
after `python manage.py migrate` and `python manage.py createsuperuser`. The admin is not mounted otherwise.

## Content rules

The repository is public. It never holds secrets or client data, and the knowledge base only contains what is
already public on my CV and my site. Some clients are presented anonymously, and the assistant must keep them that
way even when asked directly. The full rules are in section 3 of the [brief](docs/brief.md#3-restricciones-de-contenido-obligatorias).
gitleaks runs before every commit to keep keys out of the history, and CI
([`.github/workflows/checks.yml`](.github/workflows/checks.yml)) scans the whole history again on every push and pull
request. The few values that are public on purpose, like certificate IDs on the CV, are listed in
[`.gitleaks.toml`](.gitleaks.toml).

## How this was built

The brief, the phases and the decisions in [`docs/adr/`](docs/adr) are mine. The code is written with Claude Code as
a pair programmer, following the BMAD Method for planning; commits it co-wrote say so in a `Co-Authored-By: Claude`
trailer.

## License

The code is released under the [MIT License](LICENSE).
