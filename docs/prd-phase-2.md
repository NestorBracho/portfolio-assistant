---
title: "Portfolio assistant — Phase 2 PRD (retrieval)"
status: final
created: 2026-11-30
updated: 2026-11-30
inputs:
  - docs/brief.md (section 5, "Fase 2 — RAG")
  - docs/prd-phase-1.md
  - docs/architecture-spine.md
  - docs/adr/0001-0007
  - docs/baseline-phase-1.md
  - knowledge/
---

# Portfolio assistant — Phase 2 PRD (retrieval)

## 1. Goal

In phase 1 Clio knows only the log, a summary of about 4,000 tokens that Nestor keeps in `knowledge/log.md` (FR3).
Everything else in `knowledge/` is out of her reach: the detail of each case, the full CV, the GitLab history. When a
visitor asks for that detail, she either says it isn't in the log or, worse, fills the gap. Nothing tells the visitor
where an answer came from.

Phase 2 gives Clio the whole knowledge base through retrieval, and shows the visitor the sections each answer rests on
([brief, section 5](brief.md#5-fases)). It also leaves behind a labelled retrieval set that phase 3's evaluations can
take over.

**An honest frame for the measurement.** All of `knowledge/` is about 66 KB today, roughly 17,000 to 20,000 tokens:
small enough to fit in a prompt. Retrieval is chosen because it is the evidence the brief's objective asks for and
because the base will grow (FAQs now, more cases later), not because size forces it. The before and after is recorded
whatever it shows, including a result where retrieval does not beat the log.

## 2. What changes for visitors

- Questions about detail ("what stack did the CRM use?", "what did he do at the World Bank Group?") are answered from
  the source section, within the brief's content rules.
- An answer that uses the knowledge base comes with its sources: the title of each section it rests on, and a link to
  the page on the site when there is one.
- When something isn't in what she was given, Clio still says so and links the contact form. She still calls her
  knowledge "the log": persona rule 2 now means the core plus the sections retrieved for that turn.

## 3. Decisions taken on 2026-11-30

| Decision | Choice | Recorded in |
| --- | --- | --- |
| What happens to the log | Hybrid. The log shrinks to a short **core** that stays in the prompt on every turn; everything else is retrieved | FR14, ADR 8 |
| Where vectors live | PostgreSQL with pgvector, as the brief and the stack already fixed | Spine, stack |
| Who generates the vectors | Voyage AI, `voyage-4` (multilingual), a new external provider with its own key | ADR 8 |
| How the base is split | One chunk per Markdown section, Spanish and English as separate chunks, idempotent by content hash | FR15, FR16, ADR 8 |
| How citations reach the visitor | A structured `sources` field in the API response, validated against what was retrieved; the widget shows it | FR21, FR22 |
| How retrieval is measured | A hand-labelled retrieval set with recall@k, plus one question set answered offline by phase 1 and phase 2 | FR24, FR25 |

## 4. Phase 2 scope

Requirements continue phase 1's numbering, so the spine can bind both phases without ambiguity.

**The knowledge base**

- **FR13** `knowledge/` holds the knowledge base as versioned Markdown: the core (`log.md`), the CV in Spanish and
  English, the cases, the GitLab history, and a new FAQ file (`faq.md`) that Nestor writes. Each file says in its
  front matter whether it is indexed and which of its sections are left out. Sections written for the site's editors
  rather than for visitors (how to use the document, field lists, publishing status) are left out. A line holding
  `[PENDIENTE]` is never indexed.
- **FR14** The log becomes the **core**: at most about 1,500 tokens, holding who Nestor is, his availability, what he
  offers, where to send visitors (the site's sections) and what Clio is. It is in the system prompt on every turn and
  is not indexed. Detail the log held that no other file holds moves to an indexed file, so nothing is lost. The CI
  size check moves from about 5,000 to about 1,500 tokens.

**Ingestion**

- **FR15** `manage.py ingest_knowledge` splits every indexed file into chunks, one per Markdown section, each with a
  stable id (the file and the slug of its heading path), its title, its language, the site URL it maps to when there
  is one, its text and a hash of its content. It embeds new and changed chunks as documents, stores them in
  PostgreSQL with pgvector, and deletes chunks that no longer exist. The run is one transaction: a failed run leaves
  the previous index untouched.
- **FR16** The ingestion is idempotent: a second run with nothing changed makes no call to the embedding provider and
  changes no row. Each run prints how many chunks were added, changed, removed and left unchanged, the tokens
  embedded, and the **index version**: a hash of every chunk's id and content hash plus the embedding model.
  `--dry-run` lists the chunks and their estimated tokens without calling the provider or writing anything, so Nestor
  reviews what will be indexed before it is.
- **FR17** A deploy runs the ingestion after the migrations and before the API restarts. If the ingestion fails, the
  deploy stops and the running API keeps serving with the previous index.

**Retrieval**

- **FR18** For each turn, the `knowledge` stage retrieves the *k* chunks most similar to the question (cosine
  similarity, *k* = 5 to start, settled by FR24), embedding the question as a query. When there is history, the
  previous question is added to the query, so a follow-up like "and on AWS?" keeps its subject. The knowledge the model
  receives is the core, then the retrieved chunks in rank order, each labelled with its id and title. The message's
  `source_ids` are the core's id and the chunks' ids, in that order.
- **FR19** The question's embedding is billed like a model call: its usage is recorded on the turn, priced from
  configuration, and counted by the spending cap (FR11). The ingestion's cost is not a message: the command prints the
  tokens it embedded, and a full run of today's base is a few tens of thousands of tokens.
- **FR20** If the embedding provider or the search fails or times out, the turn goes on with the core alone, and the
  message records that its knowledge was degraded and why. A visitor gets a shorter answer rather than an error.

**Citations**

- **FR21** Clio ends each answer that used retrieved sections with a marker listing their ids. The `generate` stage
  removes the marker from the answer and keeps only ids that were retrieved for that turn; anything else the model
  writes there is dropped. The API returns `sources`: a list of `{id, title, url}`, empty for static replies and when
  nothing was cited. A missing or malformed marker is not an error: `sources` is empty and the message records it.
  Each message stores the ids it cited.
- **FR22** The response stays backward compatible: `sources` is a new field, and the phase 1 fields keep their
  meaning. The widget showing the sources as links is a change in the site's repository, shipped separately.

**Prompt and traceability**

- **FR23** A new prompt version rewrites persona rule 2 for retrieval, adds the citation instruction, and fills the
  knowledge slot with the core and the retrieved sections. Each message also stores the index version (FR16) and
  whether its knowledge was degraded (FR20), so any answer can be traced to the prompt, the core and the index that
  produced it.

**Measurement**

- **FR24** A retrieval set in `evals/retrieval.yaml`: at least 25 questions in Spanish and English, each with the ids
  of the chunks that answer it, including questions the base cannot answer (expected: none). Nestor writes or reviews
  every case. `manage.py evaluate_retrieval` prints recall@k and the mean reciprocal rank for *k* = 3, 5 and 8 against
  the current index, calling only the embedding provider. *k* is settled from its output and recorded in ADR 8. The
  file's format is chosen so phase 3 can take it over.
- **FR25** `docs/results-phase-2.md` records the phase's before and after: the retrieval figures (FR24); the ten bad
  answers of phase 1's offline run, as phase 2 answered the same questions, judged by hand (correct, "not in the log"
  with the contact link, or still wrong); latency p50 and p95, cost per conversation and the cut-off share of both
  offline runs; and phase 2's first production range from `baseline_report`, recorded as the first real-traffic
  baseline. Phase 1 was never deployed, so its side is measured offline (amended 2026-12-01).

**Out of scope for phase 2**

- Keyword or hybrid search, reranking, query rewriting by a model, and an approximate index (HNSW): the base is a few
  hundred chunks, and an exact search is fast enough.
- The embedding and answer caches (phase 6), the evaluation suite in CI and the model as judge (phase 3), tools
  (phase 4) and the check that claims rest on the retrieved context (phase 5).

## 5. Definition of done

- Deployed, with retrieval answering in production and the ingestion run by the deploy.
- The ingestion is idempotent: a test proves it, and a second run in production prints every chunk as unchanged.
- The ten bad answers of phase 1's offline run are answered correctly or with "not in the log" and the contact link.
  If the run holds fewer than ten, those it holds.
- recall@k is recorded, *k* is chosen, and ADR 8 records the chunking, the embedding model and *k* (brief section 5).
- `docs/results-phase-2.md` is recorded.

## 6. Metrics

| Metric | Before | After |
| --- | --- | --- |
| Bad answers of phase 1's offline run answered correctly or with "not in the log" | 0 of ten (phase 1, offline) | *n* of ten (phase 2, same run) |
| recall@k and mean reciprocal rank on the retrieval set | none | for *k* = 3, 5, 8 |
| Latency p50 and p95 of answered messages | phase 1, offline | phase 2, offline; and its first production range |
| Average cost per conversation | phase 1, offline | phase 2, offline; and its first production range |
| Share of recruiter and client conversations | none (phase 1 was never deployed) | phase 2's first production range |
| Share of answers with at least one source, and of degraded turns | none | phase 2 range |

## 7. Dependencies and risks

- **Phase 1 was never deployed.** Its baseline is an offline run: one question set answered locally by phase 1's
  last commit and by phase 2 (amended 2026-12-01). It needs no production, so it can be recorded before or after
  phase 2's deploy; the visitor-type shares wait for phase 2's traffic.
- **The widget** (FR22) is a change in the site's repository.
- **Nestor's content work** comes before ingestion: shrinking the log to the core, the front matter of each file, the
  FAQ file, updating "Sobre Clio" (it says phase 1), and writing or reviewing the retrieval set.
- **A Voyage AI account and key.** The first 200 million tokens are free; the cap still counts the list price, so it
  errs high, as ADR 2 wants.
- **Content rules apply to everything indexed.** Retrieval can surface any indexed line, so the exclusions (FR13) are
  what keep unpublished cases, `[PENDIENTE]` fields and editorial notes out of answers. The `--dry-run` review exists
  for this.
- **The added latency** of embedding the question (one more network call per turn) is measured by FR25.
