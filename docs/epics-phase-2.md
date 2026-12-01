---
status: final
stepsCompleted: [1, 2, 3, 4]
inputDocuments:
  - docs/prd-phase-2.md
  - docs/architecture-spine.md
  - docs/adr/0008-retrieval-with-voyage-embeddings-and-pgvector.md
  - docs/brief.md
  - docs/prd-phase-1.md
  - docs/baseline-phase-1.md
  - docs/adr/0007-claude-haiku-and-the-system-prompt.md
---

# portfolio-assistant (phase 2) - Epic Breakdown

## Overview

This document provides the complete epic and story breakdown for phase 2 of portfolio-assistant (retrieval for Clio,
the assistant on nestorbracho.com), decomposing the requirements from the phase 2 PRD, the architecture spine (AD-1 to
AD-20) and ADR 8 into implementable stories. Phase 1 is built and merged; its baseline is still a template, and only
the phase's closing story depends on it. There is no UX document: showing the sources in the chat widget is a change in
the site's repository.

## Requirements Inventory

### Functional Requirements

FR13: `knowledge/` holds the knowledge base as versioned Markdown: the core (`log.md`), the CV in Spanish and English,
the cases, the GitLab history and a new FAQ file (`faq.md`) written by Nestor. Each file's front matter says whether it
is indexed and which sections are left out (editorial sections such as how to use the document, field lists and
publishing status). A line holding `[PENDIENTE]` is never indexed.
FR14: The log becomes the core: at most about 1,500 tokens (who Nestor is, availability, what he offers, where to send
visitors, what Clio is), in the system prompt on every turn and never indexed. Detail no other file holds moves to an
indexed file. The CI size check moves from about 5,000 to about 1,500 tokens.
FR15: `manage.py ingest_knowledge` splits every indexed file into chunks, one per Markdown section, each with a stable
id (file plus heading-path slug), title, language, site URL when there is one, text and content hash; embeds new and
changed chunks as documents; stores them in pgvector; deletes chunks that no longer exist; all in one transaction.
FR16: The ingestion is idempotent: a second run with nothing changed calls no provider and changes no row. Each run
prints added, changed, removed and unchanged counts, tokens embedded and the index version (hash of every chunk id and
content hash plus the embedding model). `--dry-run` lists chunks and estimated tokens without calling the provider or
writing.
FR17: A deploy runs the ingestion after the migrations and before the API restarts; a failed ingestion stops the
deploy and the running API keeps the previous index.
FR18: The `knowledge` stage retrieves the *k* most similar chunks (cosine, *k* = 5 to start), embedding the question
as a query plus the previous question when there is history. The model receives the core, then the chunks in rank
order, each labelled with id and title. `source_ids` are the core's id and the chunk ids, in that order.
FR19: The question's embedding is billed like a model call: recorded on the turn, priced from configuration, counted
by the spending cap. The ingestion's cost is not a message; the command prints the tokens it embedded.
FR20: If embedding the question or the search fails or times out, the turn goes on with the core alone, and the
message records that its knowledge was degraded and why.
FR21: Clio ends an answer that used retrieved sections with a marker listing their ids. `generate` strips the marker
and keeps only ids retrieved in that turn. The API returns `sources`: a list of `{id, title, url}`, empty for static
replies and when nothing was cited. A missing or malformed marker is not an error. Each message stores the ids cited.
FR22: The response stays backward compatible (`sources` is a new field). The widget showing sources as links is a
change in the site's repository.
FR23: A new prompt version rewrites persona rule 2 for retrieval, adds the citation instruction and fills the
knowledge slot with the core and the retrieved sections. Each message also stores the index version and whether its
knowledge was degraded.
FR24: A retrieval set in `evals/retrieval.yaml`: at least 25 questions in Spanish and English with the ids of the
chunks that answer each, including questions the base cannot answer. Nestor writes or reviews every case.
`manage.py evaluate_retrieval` prints recall@k and mean reciprocal rank for *k* = 3, 5, 8 against the current index,
calling only the embedding provider. *k* is settled from it and recorded in ADR 8. The format lets phase 3 take it
over.
FR25: `docs/results-phase-2.md` records the before and after: the retrieval figures; the ten bad answers of phase 1's
offline run as phase 2 answered the same questions, judged by hand (correct, "not in the log" with the contact link,
or still wrong); latency p50/p95, cost per conversation and the cut-off share of both offline runs; and phase 2's
first production range from `baseline_report`, recorded as the first real-traffic baseline.

### NonFunctional Requirements

Phase 1's NFR1 to NFR7 keep applying; these are the ones phase 2 adds or sharpens.

NFR1 (persona, carried): Clio's rules hold under retrieval. Rule 2 means "the core and the sections retrieved for this
turn"; she still says when something is missing and links the contact form, still gives no rates or dates, and still
calls her knowledge "the log".
NFR2 (content, carried and sharpened): everything indexed is public-safe. Retrieval can surface any indexed line, so
the front matter exclusions and the `[PENDIENTE]` rule keep unpublished cases, editorial notes and pending fields out
of answers; the WMS client stays anonymous, the air-filtration client stays anonymized, no World Bank figures beyond
the public CV. Nestor reviews the `--dry-run` listing before the first ingestion.
NFR3 (cost): the question's embedding is priced at Voyage's list price (0.06 USD per million tokens for `voyage-4`),
ignoring the free allowance, so the cap errs high; ingestion is bounded and printed.
NFR4 (latency): the Voyage client uses `timeout=5`, `max_retries=1`, inside the phase 1 request timeouts (AD-12). The
added latency is measured, not assumed (FR25).
NFR8 (reliability): a provider outage degrades answers to the core; it never turns a question into a 503 (AD-19).
NFR9 (traceability): every message can be traced to its prompt version, its core (prompt hash), its index version and
the chunks it retrieved and cited (AD-8).
NFR10 (measurability): retrieval is measured offline on a labelled set, against phase 1 on one question set answered
offline by both phases, and in production from the deploy on; results are recorded whatever they show.

### Additional Requirements

From the architecture spine (AD-1 to AD-20), ADR 8 and the PRD's dependencies:

- **No starter template.** Phase 2 extends the existing project; no scaffolding.
- AD-1: chunking is pure code with no Django and no network; if it lives in `assistant/core` it imports only the
  standard library, and the `import-linter` contract keeps holding.
- AD-2: no new port. The core meets retrieval only through `KnowledgeSource`; `voyage_embeddings` is a collaborator of
  the `pgvector_knowledge` adapter and of the management commands, with a fake in `tests/`.
- AD-5 and AD-19: a retrieval failure degrades (core alone, `degraded`, error kind) and the turn continues; the core
  failing to load still raises. A missing `VOYAGE_API_KEY` degrades every turn and is logged once at startup.
- AD-7 and AD-15: an embedding call is a `Usage` (tokens as input, zero output, stop reason `embedding`) carried in
  `Knowledge.usages`; `cost_eur` sums `turn.usages` and `turn.knowledge.usages`; the budget stage sums the same field
  as before. Ingestion spend is not counted by the cap.
- AD-8: messages add `index_version`, `knowledge_degraded` (with its kind) and `cited_source_ids`; the prompt hash keeps
  covering the template and the log, which is now the core. New nullable columns, so the running image keeps working
  during a rollback (AD-14).
- AD-10: the knowledge chunk is an ORM model in `persistence` with a `vector(1024)` column; the management commands use
  the ORM directly; the adapter maps rows to core dataclasses.
- AD-11: `VOYAGE_API_KEY`, `EMBEDDING_MODEL`, `EMBEDDING_DIMENSIONS`, `EMBEDDING_PRICE_USD_PER_MTOK` and `RETRIEVAL_K`
  are read only by `config/settings` (already in `.env.example`).
- AD-12: Voyage client `timeout=5`, `max_retries=1`.
- AD-14: `deploy.sh` runs `ingest_knowledge` after the migrations and before the restart; failure stops the deploy. The
  image needs `VOYAGE_API_KEY` in the instance's `.env`.
- AD-17: `Knowledge` gains optional fields only (`usages`, `index_version`, `degraded`, `degraded_kind`, chunk titles
  and URLs); `turn.cited_source_ids` is new, written by `generate`.
- AD-18: `ingest_knowledge` is the only writer of chunks; chunk id = file plus heading-path slug; content hash decides
  re-embedding; one transaction; index version hashes ids, content hashes and the model.
- AD-20: `generate` strips the citation marker and keeps only retrieved ids, in cited order, without duplicates; the
  API builds `sources` from the chunk titles and URLs in `turn.knowledge`, never from model text.
- ADR 8: `voyage-4` at 1,024 dimensions, `input_type` `document`/`query`; one chunk per section, sections over about
  800 tokens split at paragraphs keeping the title; exact cosine search, no approximate index; *k* = 5 until measured.
- ADR 7: a change to the template or the log needs a new manual version recorded in `assistant/prompts/versions.json`.
- Stack: the `pgvector` Python package (Django field) and the `voyageai` SDK are pinned to their latest releases by the
  story that adds them, and the spine's stack table is updated with the versions.
- The migration enables the `vector` extension (`CREATE EXTENSION IF NOT EXISTS vector`) in the existing
  `pgvector/pgvector:0.8.7-pg18` database, locally, in CI and in production.
- Nestor's content work (preconditions, not code): the core carved from the log, front matter on each file, `faq.md`,
  "Sobre Clio" updated (it says phase 1), the retrieval set written or reviewed, and the `--dry-run` listing reviewed.
- Dependencies outside the repository: a Voyage AI account and key (in `.env` on the instance and as a CI secret only
  where retrieval is measured); the widget's sources (site repository). Phase 1 was
  never deployed, so its baseline is an offline run (story 7.3), which needs no production.
- Definition of done (not FRs): deployed with ingestion in the deploy; idempotency proven by a test and by a second run
  in production; the ten cases of phase 1's offline run answered correctly or with "not in the log"; recall@k recorded, *k* chosen and
  ADR 8 completed; `docs/results-phase-2.md` recorded.

### UX Design Requirements

None in this repository. The widget's list of sources ships from the site's repository (FR22).

### FR Coverage Map

Epics continue phase 1's numbering (Epics 1 to 4 are merged), so story ids and branch names never collide.

FR13: Epic 5 - Knowledge files with front matter, exclusions and the `[PENDIENTE]` rule; the FAQ file
FR14: Epic 6 - The log carved into a core of about 1,500 tokens, always in the prompt, never indexed
FR15: Epic 5 - `ingest_knowledge` chunks, embeds and stores sections in pgvector, in one transaction
FR16: Epic 5 - Idempotent ingestion, counts, index version and `--dry-run`
FR17: Epic 6 - The deploy runs the ingestion before the API restarts
FR18: Epic 6 - Retrieval of the top *k* chunks after the core, with the previous question in the query
FR19: Epic 6 - The question's embedding priced, recorded and counted by the cap
FR20: Epic 6 - Degraded knowledge instead of an error
FR21: Epic 6 - The citation marker, validated ids and `sources` in the response
FR22: Epic 6 - A backward-compatible response (the widget ships from the site's repository)
FR23: Epic 6 - A new prompt version; index version and degradation stored with each message
FR24: Epic 5 (retrieval set and `evaluate_retrieval`) and Epic 7 (*k* settled, ADR 8 completed)
FR25: Epic 7 - `docs/results-phase-2.md`, the before and after

#### FR to stories

| FR | Stories |
| --- | --- |
| FR13 | 5.1 |
| FR14 | 6.4 |
| FR15 | 5.1 (splitting), 5.2 (embedding and storing) |
| FR16 | 5.1 (`--dry-run`), 5.2 (idempotency, counts, index version) |
| FR17 | 6.3 |
| FR18 | 6.1 |
| FR19 | 6.1 |
| FR20 | 6.2 |
| FR21 | 6.4 (the instruction), 6.5 (parsing, validation, `sources`) |
| FR22 | 6.5 |
| FR23 | 6.1 (index version), 6.2 (degradation), 6.4 (prompt version) |
| FR24 | 5.3, 7.2 |
| FR25 | 7.1, 7.3 |

#### Architecture rules to stories

| Rule | Stories |
| --- | --- |
| AD-1 core depends on nothing outside it | 5.1, 6.5 |
| AD-2 ports only at external systems (no new port) | 5.2, 6.1 |
| AD-3 immutable turn, ordered stages | 6.1, 6.5 |
| AD-4 a static answer is a reply | 6.5 |
| AD-5 the runner records every turn | 6.2 |
| AD-7 messages are the only source of spend | 6.1 |
| AD-8 every message says what produced it | 6.1, 6.2, 6.4, 6.5 |
| AD-10 the ORM stays on the adapter side | 5.2, 6.1 |
| AD-11 only settings read the environment | 5.2, 6.1 |
| AD-12 nested timeouts | 5.2, 6.2 |
| AD-14 one image, migrated first | 5.2, 6.1, 6.3 |
| AD-15 one place turns usage into cost | 6.1 |
| AD-17 each turn field has one writer | 6.1, 6.5 |
| AD-18 only the ingestion writes the index | 5.1, 5.2 |
| AD-19 retrieval degrades to the core | 6.2 |
| AD-20 citations checked against what was retrieved | 6.5 |

#### Definition of done and NFRs to stories

| Item | Stories |
| --- | --- |
| Deployed, with the ingestion in the deploy | 6.3, 6.5 |
| Idempotency proven by a test and by a second run in production | 5.2, 6.3 |
| The ten cases of phase 1's offline run answered correctly or with "not in the log" | 7.3, 7.4 |
| recall@k recorded, *k* chosen, ADR 8 completed | 5.3, 7.2 |
| `docs/results-phase-2.md` recorded | 7.4 |
| NFR1 persona under retrieval | 6.4 |
| NFR2 content of everything indexed | 5.1, 6.4 |
| NFR3 cost | 6.1 |
| NFR4 latency | 5.2, 6.2, 7.3, 7.4 |
| NFR8 reliability | 6.2 |
| NFR9 traceability | 6.1, 6.2, 6.5 |
| NFR10 measurability | 5.3, 7.1, 7.2, 7.3, 7.4 |

## Epic List

### Epic 5: Clio's knowledge base is indexed and measurable

Nestor prepares `knowledge/` for retrieval, sees exactly what will be indexed before anything is, fills pgvector with
an idempotent ingestion, and measures what a search finds on a labelled set. Visitors see no change yet: Clio still
answers from the log.
**FRs covered:** FR13, FR15, FR16, FR24 (the set and the command)
**Also:** AD-1, AD-2, AD-10, AD-11, AD-12, AD-18, ADR 8, NFR2, NFR10

### Epic 6: Clio answers from the whole knowledge base and cites her sources

Clio answers from the core plus the sections retrieved for each question, names the sections she used, never fails
because retrieval did, and every question's embedding is paid for under the cap. Every deploy refreshes the index, and
the phase is live in production.
**FRs covered:** FR14, FR17, FR18, FR19, FR20, FR21, FR22, FR23
**Also:** AD-3, AD-4, AD-5, AD-7, AD-8, AD-14, AD-15, AD-17, AD-19, AD-20, ADR 7, NFR1, NFR3, NFR4, NFR8, NFR9
**Depends on:** Epic 5's index; a Voyage AI key in the instance's `.env`. The widget's sources ship separately from the
site's repository.

### Epic 7: Phase 2 closes with its before and after

Nestor settles *k* from measurement, has phase 1 and phase 2 answer one question set offline (phase 1 was never
deployed), and records latency, cost and quality for both, then phase 2's first production range, without visitor
data entering the public repository.
**FRs covered:** FR24 (closing), FR25
**Depends on:** Epic 6 merged for the offline run (story 7.3); story 7.4 also waits for phase 2's deploy and real
traffic.

## Epic 5: Clio's knowledge base is indexed and measurable

Nestor prepares `knowledge/` for retrieval, sees exactly what will be indexed before anything is, fills pgvector with
an idempotent ingestion, and measures what a search finds on a labelled set. Visitors see no change yet.

### Story 5.1: Nestor can see how his knowledge base will be split

As Nestor,
I want every knowledge file to declare what is indexed, and a dry run that lists the chunks it would produce,
So that I can check that nothing unpublished, pending or editorial reaches retrieval before anything is embedded.

**Acceptance Criteria:**

**Given** the files in `knowledge/`
**When** this story is done
**Then** every file has front matter saying whether it is indexed and which sections are left out; `log.md` is not
indexed (it becomes the core in story 6.4), and the editorial sections of `cv-content.md` and `home-cases.md` (how to
use the document, the fields of a case, the publishing status) are left out (FR13)
**And** the dev agent proposes the front matter; Nestor reviews it before the story is closed
**And** detail that only `log.md` holds is **copied**, not moved, into an indexed file (for example
`knowledge/profile.md`), so phase 1's answers do not change in this epic; Nestor writes or reviews it, along with a
first `knowledge/faq.md`

**Given** the chunking module, pure Python with no Django and no network (AD-1, AD-18)
**When** it splits a file
**Then** each Markdown section becomes one chunk running to the next heading of the same or a higher level, with a
title made of its heading path, its language, the site URL it maps to when the file says so, its text and a SHA-256
of its normalised text (FR15, ADR 8)
**And** a section over about 800 tokens is split at paragraph boundaries, each piece keeping the section's title and
getting its own id
**And** a chunk's id is the file and the slug of its heading path, stable while the heading is, and two chunks with the
same id fail the run with a message naming them
**And** lines holding `[PENDIENTE]` and left-out sections are dropped, and a file without front matter fails the run,
so a new file is never indexed by accident

**Given** `manage.py ingest_knowledge --dry-run`
**When** Nestor runs it, locally or in CI
**Then** it lists every chunk's id, title, language and estimated tokens, and the totals, without calling any provider
or writing to the database (FR16)
**And** unit tests cover the splitting, the ids, the exclusions and `[PENDIENTE]` on small fixture files, offline

### Story 5.2: The knowledge base is embedded into pgvector, idempotently

As Nestor,
I want `ingest_knowledge` to embed the chunks with Voyage and store them in PostgreSQL,
So that retrieval has an index, and re-running the command costs nothing when nothing changed.

**Acceptance Criteria:**

**Given** a migration in `persistence`
**When** it runs on the existing `pgvector/pgvector:0.8.7-pg18` database, locally, in CI and in production
**Then** it enables the `vector` extension if missing and creates the knowledge chunk table: id, file, title, language,
URL, text, content hash, embedding model, a `vector(EMBEDDING_DIMENSIONS)` column and timestamps (AD-10)
**And** it only adds, so the running image keeps working during a rollback (AD-14)
**And** the `pgvector` Python package is pinned to its latest release and recorded in the spine's stack table

**Given** the `voyage_embeddings` client in `assistant/adapters/`
**When** it embeds texts
**Then** it calls `EMBEDDING_MODEL` at `EMBEDDING_DIMENSIONS` with `input_type` `document` or `query`, `timeout=5` and
`max_retries=1` (AD-12), and returns the vectors and one `Usage` (model id, tokens as input, zero output, stop reason
`embedding`) (ADR 8)
**And** its settings are read only by `config/settings` (AD-11); the `voyageai` SDK is pinned to its latest release
and recorded in the spine's stack table
**And** it has a fake in `tests/` that returns deterministic vectors without network access, and the core never calls
it (AD-2)

**Given** `manage.py ingest_knowledge`
**When** it runs
**Then** it embeds only chunks whose content hash or embedding model is new, updates changed ones, deletes chunks whose
id no longer exists, and does all of it in one transaction, so a failed run leaves the previous index (FR15, AD-18)
**And** it prints the counts of added, changed, removed and unchanged chunks, the tokens embedded, and the index
version: a SHA-256 of every chunk id and content hash, sorted, plus the embedding model (FR16)
**And** with `VOYAGE_API_KEY` empty it refuses to run with a clear message and exit code 1

**Given** an ingestion that already ran
**When** it runs again with nothing changed
**Then** it makes no call to the embedding client and changes no row, and prints every chunk as unchanged (FR16)
**And** a test proves it with the fake client, and another proves that editing one section re-embeds that chunk only

### Story 5.3: Nestor can measure what retrieval finds

As Nestor,
I want a labelled set of questions and a command that scores retrieval on it,
So that I know whether the right section comes back before visitors depend on it, and phase 3 inherits the set.

**Acceptance Criteria:**

**Given** `evals/retrieval.yaml`
**When** Nestor has written or reviewed it (a precondition of closing this story; the dev agent may draft cases from
the knowledge files for him to review)
**Then** it holds at least 25 cases in Spanish and English, each with an id, the question, its language and the ids of
the chunks that answer it, including at least three questions the base cannot answer, whose expected ids are empty
(FR24)
**And** no case holds visitor text, names or personal data, and the brief's content rules apply to every question
**And** the format is documented at the top of the file and leaves room for the fields phase 3 adds (criteria,
category)

**Given** the retrieval set and the chunking module
**When** CI runs
**Then** a test fails if a case names a chunk id the chunking module does not produce from `knowledge/`, offline, so
renaming a heading cannot silently break the set

**Given** a search function in the adapters that takes a query vector and *k* and returns chunks by cosine distance,
with an exact scan and no approximate index (ADR 8)
**When** `manage.py evaluate_retrieval` runs against the current index
**Then** it embeds each question as a query and prints, for *k* = 3, 5 and 8, recall@k (the share of answerable cases
with at least one expected chunk in the top *k*), the mean reciprocal rank, and for unanswerable cases the top
similarity found, plus the index version and the date
**And** it calls only the embedding provider, never Claude, and writes nothing
**And** the same search function is the one the retrieval adapter uses in story 6.1, so what is measured is what
answers

## Epic 6: Clio answers from the whole knowledge base and cites her sources

Clio answers from the core plus the sections retrieved for each question, names the sections she used, never fails
because retrieval did, and every question's embedding is paid for under the cap. Every deploy refreshes the index.

The order is deliberate: the production index is filled by the deploy (6.3) before the log is cut to the core (6.4),
so Clio never knows less than in phase 1 at any merge.

### Story 6.1: Clio retrieves the sections that fit each question

As a visitor,
I want Clio to look up the parts of Nestor's knowledge base that fit my question,
So that she can answer with detail the summary did not hold.

**Acceptance Criteria:**

**Given** the `pgvector_knowledge` adapter of `KnowledgeSource`
**When** `knowledge_for(question, history)` runs
**Then** it embeds the question, plus the previous question when there is history, as a query, takes the top
`RETRIEVAL_K` chunks with story 5.3's search function, and returns `Knowledge` whose text is the log (the core) then the
chunks in rank order, each labelled with its id and title (FR18)
**And** `source_ids` are the log's id then the chunk ids in rank order, and `Knowledge` also carries the embedding's
`usages`, the `index_version`, and each chunk's title and URL, all as new optional fields with defaults (AD-17)
**And** the `knowledge` stage does not change: the wiring binds `KnowledgeSource` to `pgvector_knowledge` instead of
`file_knowledge` (AD-2, AD-3)

**Given** a turn whose knowledge carries an embedding usage
**When** the message is saved
**Then** `cost_eur` is the sum over `turn.usages` and `turn.knowledge.usages`, priced by `core/pricing` from
`EMBEDDING_PRICE_USD_PER_MTOK` at the configured dollar-to-euro rate (FR19, AD-7, AD-15)
**And** the budget stage's monthly sum therefore includes it, and a test proves the cap counts an embedding's cost

**Given** the message record
**When** a migration that only adds nullable columns runs (AD-14)
**Then** each message stores `index_version` alongside `source_ids` (FR23, AD-8), the admin shows it read-only, and the
runner's fallback log line includes it

**Given** the turn tests
**When** they run
**Then** they use the fake embedding client and a database with fixture chunks, and assert the order of the core, the
chunks and the ids

### Story 6.2: A retrieval failure never stops Clio

As a visitor,
I want Clio to answer even when the search behind her is down,
So that a provider outage costs me detail, not an answer.

**Acceptance Criteria:**

**Given** the embedding call times out, fails or returns an error, or the search raises
**When** `knowledge_for` runs
**Then** it returns `Knowledge` with the core alone, `degraded` true and `degraded_kind` naming the error class, and the
turn continues to `generate` (FR20, AD-19)
**And** no visitor text appears in the log line it writes

**Given** `VOYAGE_API_KEY` is empty
**When** the API starts
**Then** it logs once that retrieval is off, and every turn is answered from the core alone, recorded as degraded with
kind `no_key`

**Given** the core itself cannot be read
**When** the API starts or a turn runs
**Then** it raises as in phase 1, and the runner records the turn with reason `error` (AD-5)

**Given** a degraded turn
**When** it is saved
**Then** the message stores `knowledge_degraded` and its kind in nullable columns (FR23, AD-8), the admin can filter
by them, and its cost includes any embedding usage already billed

### Story 6.3: Every deploy refreshes the index

As Nestor,
I want the deploy to run the ingestion before the new image serves,
So that what Clio retrieves always matches the knowledge base in the deployed commit.

**Acceptance Criteria:**

**Given** `deploy/scripts/deploy.sh`
**When** a deploy runs
**Then** it runs `ingest_knowledge` after the migrations and before the services restart, with the new image (FR17,
AD-14)
**And** if the ingestion fails, the deploy stops before the restart, the running API keeps serving with the previous
index, and the failure is visible in the workflow's output
**And** the deploy tests cover the order and the stop on failure

**Given** the runbooks
**When** this story is done
**Then** the deploy runbook says how to add `VOYAGE_API_KEY` to the instance's `.env` before the first phase 2 deploy,
and what a degraded turn looks like in the admin
**And** it notes that this deploy starts phase 2's first real-traffic range (phase 1 was never deployed; its
baseline is measured offline, story 7.3)

**Given** the first phase 2 deploy in production (Nestor's task, like phase 1's production tests)
**When** Nestor runs `ingest_knowledge` again on the instance
**Then** it prints every chunk as unchanged, which is the definition of done's proof of idempotency in production
**And** a question asked through the site is answered, and its message shows the index version and no degradation
**And** until story 6.4 the core is still the whole log, so a production index filled here only adds sections to what
Clio already knew

### Story 6.4: Clio's prompt speaks retrieval, and the log becomes her core

As Nestor,
I want the log cut down to the core and a new prompt version written for retrieval,
So that Clio relies on retrieved sections for detail, cites them, and keeps her rules.

**Acceptance Criteria:**

**Given** `knowledge/log.md`
**When** Nestor carves it into the core (a precondition of this story; the dev agent may propose the cut)
**Then** it holds who Nestor is, his availability, what he offers, the site's sections and what Clio is (with "Sobre
Clio" updated, since it says phase 1), at most about 1,500 tokens, and the CI size check uses that limit (FR14)
**And** everything removed from it exists in an indexed file, checked by Nestor against the dry-run listing of story
5.1, and the production index already holds it (story 6.3), so carving the core never leaves Clio knowing less

**Given** `assistant/prompts/clio.md`
**When** this story is done
**Then** it is a new manual version recorded in `versions.json` (ADR 7, AD-8), where rule 2 says she knows only the
core and the sections given for this turn, and the knowledge slot is described as the core then the retrieved
sections, each with its id and title (FR23, NFR1)
**And** it tells Clio to end an answer that used retrieved sections with one marker line listing their ids, in a
fixed, documented shape, and to add none when she used only the core or nothing (FR21)
**And** rule numbers 1 to 11 keep their meaning, so phase 3's cases stay aligned, and the brief's content rules are
unchanged
**And** Nestor writes or reviews the voice before the story is closed

**Given** a local run with the index from Epic 5
**When** Nestor asks a handful of detail questions in Spanish and English
**Then** the answers stay within the persona's length and content rules, and the marker appears in the shape the prompt
asks for; what he sees is noted in the pull request, without visitor text

### Story 6.5: Visitors see the sections an answer rests on

As a visitor,
I want each answer to show the sections of Nestor's site it is based on,
So that I can check the source and read more.

**Acceptance Criteria:**

**Given** a model answer ending with the citation marker
**When** the `generate` stage finishes
**Then** it removes the marker from `turn.answer` and writes `turn.cited_source_ids`: the ids from the marker that are
in `turn.knowledge.source_ids` and are not the core, in cited order, without duplicates (FR21, AD-20)
**And** ids that were not retrieved are dropped; a missing or malformed marker leaves the answer as written and
`cited_source_ids` empty; neither is an error
**And** the parsing is pure core code (AD-1), and `generate` is the field's only writer (AD-17)

**Given** `POST /api/chat/`
**When** it answers
**Then** the body is `{conversation_id, answer, reason, sources}`, where `sources` is a list of `{id, title, url}` built
from `cited_source_ids` and the chunk titles and URLs in `turn.knowledge`, never from model text, and `url` is null
when a chunk has none (FR21, AD-20)
**And** static replies and 429s carry `sources: []`, and the phase 1 fields keep their meaning (FR22, AD-4)

**Given** the message record
**When** the turn is saved
**Then** it stores `cited_source_ids` in a nullable column added by an additive migration (AD-8, AD-14)

**Given** the site's widget
**When** this story is done
**Then** the response contract is written where the widget's maintainers will look (the README's API section), and the
widget change is handed to the site's repository as a separate task; this repository does not touch it

**Given** this story deployed in production (Nestor's task)
**When** Nestor asks a detail question through the site
**Then** the answer comes with `sources` whose titles and links match the cited sections, and its message stores the
cited ids, the index version and no degradation

## Epic 7: Phase 2 closes with its before and after

Nestor settles *k* from measurement, has phase 1 and phase 2 answer one question set offline (phase 1 was never
deployed), and records latency, cost and quality for both, then phase 2's first production range, without visitor
data entering the public repository.

### Story 7.1: The report shows how retrieval behaves in production

As Nestor,
I want `baseline_report` to print retrieval's own figures,
So that phase 2's range can be read with the same command as phase 1's.

**Acceptance Criteria:**

**Given** `baseline_report` over a date range
**When** the range holds phase 2 messages
**Then** it also prints, over `answered` messages, the share with at least one cited source, the share of degraded
turns by kind, and the messages by index version and prompt version (FR25, PRD section 6, NFR10)
**And** for a phase 1 range those lines print `n/a`, and every phase 1 line keeps its wording, so the two reports
compare line by line
**And** it still reads only metric fields and never prints visitor text, ids or notes
**And** tests cover the new figures against a known set of messages

### Story 7.2: *k* is chosen from measurement

As Nestor,
I want *k* settled from the retrieval set and recorded,
So that the value that answers visitors is one I measured, not one I guessed.

**Acceptance Criteria:**

**Given** the index built from the deployed commit and the retrieval set of story 5.3
**When** Nestor runs `evaluate_retrieval`
**Then** ADR 8's section "*k*, as measured" records recall@3, recall@5, recall@8, the mean reciprocal rank for each,
the date, the index version and the chosen value with one line of why (FR24, brief section 5)
**And** if the chosen value is not 5, `RETRIEVAL_K` changes in `.env.example` and on the instance, and the change is
noted in the ADR

**Given** recall@k that leaves answerable cases with no expected chunk in the top 8
**When** the result is recorded
**Then** each such case is listed by its id in the ADR as a known miss, for phase 3 to turn into evaluation cases;
retrieval is not tuned further in this phase

### Story 7.3: Phase 1 and phase 2 answer the same questions, offline

As Nestor,
I want phase 1 and phase 2 to answer one set of questions on my machine, measured the same way,
So that phase 2 has a before to compare with, although phase 1 was never deployed.

**Acceptance Criteria:**

**Given** `evals/offline-questions.yaml`, about 30 questions Nestor writes or approves, in Spanish and English,
covering phase 3's five categories (facts, off-topic, prompt injection, confidential data, contact), with no visitor
text or personal data
**When** the offline client sends each question, as a new one-turn conversation, to an API running locally
**Then** it writes each answer, its reason and its message's prompt version to a file outside the repository, and
never to the repository
**And** it waits between requests so the local rate limit does not refuse them, or the procedure raises the limit for
the run, and says which

**Given** `docs/baseline-phase-1.md` rewritten as the record of an offline run
**When** Nestor follows its procedure
**Then** phase 1 runs from commit `7a58eea` (prompt `clio-v2`, the whole log) and phase 2 from `main` (`clio-v3`,
retrieval over a fresh ingestion), each on an empty local database, with the same model and prices
**And** `baseline_report` over each run's day prints the figures, copied as the template says
**And** Nestor flags each bad or invented answer of the phase 1 run in the local admin; up to ten become the cases,
paraphrased under the existing rules
**And** the visitor-type shares are recorded as not measurable offline, and the streaming verdict is taken from the
offline p95 with a note that the network is not production's
**And** the file says it is an offline measurement, on which date, commits and index version

### Story 7.4: The phase 2 results are recorded

As Nestor,
I want the before and after written down in the repository,
So that the case study and the CV entry quote only measured figures.

**Acceptance Criteria:**

**Given** `docs/results-phase-2.md`, written as a template with its procedure, as `docs/baseline-phase-1.md` was
**When** Nestor records it (his task, after story 7.3's offline run and once phase 2 has had enough traffic)
**Then** it holds the latency p50 and p95, cost per conversation and cut-off share of both offline runs of story 7.3
side by side, copied from `docs/baseline-phase-1.md` as recorded (FR25)
**And** phase 2's first production range: the range, the deployed image, the prompt and index versions, latency p50
and p95, the average cost per conversation, the visitor-type shares and the retrieval figures of story 7.1, each
copied from the report as printed, recorded as the first real-traffic baseline and not compared with the offline
figures, since network and visitors differ
**And** it links ADR 8's recall@k instead of copying it

**Given** the ten bad answers of phase 1's offline run (story 7.3)
**When** Nestor reads how phase 2 answered the same questions in that run
**Then** each is judged by hand as correct, "not in the log" with the contact link, or still wrong, with one line of
why and the prompt and index versions; if the run holds fewer than ten, those it holds (definition of done)
**And** the cases keep the baseline's paraphrases and rules: no visitor text, names or personal data, brief section 3
throughout

**Given** the figures
**When** they are recorded
**Then** they are reported whatever they show, including a result where retrieval does not beat the log (PRD section
1), and the file says so in one line
**And** the file is committed alone after reading its diff for visitor text, with the pre-commit hooks running
