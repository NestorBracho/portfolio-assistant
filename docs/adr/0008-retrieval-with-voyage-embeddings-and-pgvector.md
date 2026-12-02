# 8. Retrieval with Voyage embeddings, Markdown sections and pgvector

- **Status:** Accepted
- **Date:** 2026-11-30

## Context

Phase 2 replaces "the log in the prompt" with retrieval over all of `knowledge/`
([PRD phase 2](../prd-phase-2.md), [brief, section 5](../brief.md#5-fases)). The brief asks for an ADR on three
things: the chunking strategy, the embedding model and the value of *k*.

The vectors live in PostgreSQL with pgvector, as the brief's stack and the Compose file already fixed. What is not
fixed is who turns text into vectors: Anthropic has no embeddings API, so this is a new external provider. The
constraints are the usual ones here: the questions and the base are in Spanish and English; spend is capped at 10 EUR
a month ([ADR 2](0002-a-monthly-spending-cap.md)); everything runs on one small EC2 instance
([ADR 3](0003-ec2-with-docker-compose.md)); and the repository is public ([ADR 1](0001-a-separate-public-repository.md)).

The base is small: about 66 KB, a few hundred sections. Retrieval quality matters more than throughput, and an exact
search is fast enough.

## Decision

**The embedding model.** Voyage AI's `voyage-4`, at 1,024 dimensions, called with `input_type` set to `document` when
ingesting and `query` when retrieving. Voyage is the provider Anthropic recommends for embeddings, and `voyage-4` is
described as optimised for multilingual retrieval, which `voyage-4-lite` is not. Its list price is 0.06 USD per
million tokens, and the first 200 million tokens of an account are free. A full ingestion of today's base is a few
tens of thousands of tokens, and a question is a few dozen, so the cost is negligible either way. The spending cap
still counts the list price, so it errs high. The model, the dimensions and the price live in configuration
(`EMBEDDING_*` in `.env.example`); the key is `VOYAGE_API_KEY`.

**Chunking.** One chunk per Markdown section: each heading starts a chunk that runs until the next heading of the same
or a higher level, and the chunk's title is its heading path (for example "Caso 4 · CRM de media estancia › ES").
Spanish and English sections are separate chunks, since the files keep them apart, and the question's language does
not filter the search. A section longer than about 800 tokens is split at paragraph boundaries, and each piece keeps
the section's title. Each file's front matter says whether it is indexed and which sections are left out, and lines
holding `[PENDIENTE]` are dropped. A chunk's id is its file and the slug of its heading path, so it stays stable
while the heading does, and evaluation cases can name it.

**Idempotency.** Each chunk stores a SHA-256 of its normalised text. A run embeds only chunks whose hash is new,
deletes chunks whose id is gone, and does it in one transaction. The index version is a hash of every chunk's id and
content hash plus the embedding model, so changing the model re-embeds everything.

**Storage and search.** One table of chunks with a `vector(1024)` column, searched by cosine distance with an exact
scan and no approximate index. A few hundred rows make an index pointless; it is reconsidered past about 10,000.

***k*.** Five to start. `evaluate_retrieval` measures recall@k and mean reciprocal rank for *k* = 3, 5 and 8 on the
retrieval set, and the value is settled from that and recorded below. Five sections of a few hundred tokens each keep
the prompt well under phase 1's, which carried the whole log.

**The query.** The question, plus the previous question when there is history, so a follow-up keeps its subject. No
model rewrites the query in phase 2.

**The core.** The log shrinks to about 1,500 tokens that stay in the prompt on every turn: who Nestor is, his
availability, what he offers, where to send visitors and what Clio is. Retrieval adds detail; the answers that must
never depend on a search (availability, contact, Clio being an AI) do not.

**Citations.** The prompt asks Clio to end an answer that used retrieved sections with a marker listing their ids.
The `generate` stage strips the marker and keeps only ids retrieved in that turn, and the API returns them as
`sources`. The Messages API's own citations were considered and left out: they put the retrieved text in the user
turn as document blocks, tying where knowledge reaches the model and the shape of the answer to one provider. Phase 6
routes between models, so the citation contract stays in the core.

**Failure.** The Voyage client has a 5-second timeout and one retry, well inside the request timeouts of AD-12. If the
query cannot be embedded or the search fails, the turn goes on with the core alone, and the message records that its
knowledge was degraded.

**Alternatives considered.**

- *Amazon Bedrock* (Titan or Cohere embeddings): no new key, since the instance's IAM role would cover it, but local
  development and CI would need AWS credentials, and it adds an AWS service the project does not use yet.
- *A local model* (for example multilingual-e5 with sentence-transformers): no provider and no per-token cost, but it
  adds PyTorch to the image and memory to a small instance, for a base that costs nothing to embed.
- *OpenAI embeddings*: comparable, but a second LLM vendor when Anthropic already recommends Voyage.
- *Fixed windows of tokens with overlap*: they cut sections in the middle, lose the heading that gives a chunk its
  meaning, and make chunk ids unstable when text moves.

## Consequences

- A new secret, `VOYAGE_API_KEY`, lives in `.env` on the instance and as a CI secret only where retrieval is measured.
- Every message records the index version beside the prompt version, so phase 2's comparisons know which base answered.
- Editing any indexed file changes the index version on the next deploy. Editing the core still needs a prompt version
  bump, as ADR 7 requires, since the core is part of the prompt.
- Ingestion does not count against the spending cap, the blog's posts included (below). It is bounded and printed by
  the command, and at today's size it sits inside the free allowance.
- Retrieval adds one network call per turn. Its latency is measured against phase 1's offline run, on the same questions.

## The blog's posts, from its RSS feeds

Added on 2026-12-02. The core and the profile said the blog had two posts from June 2025; it has more and keeps
growing, so Clio denied posts that existed. The blog lives in another repository (`blogweb`), and copying each post
into `knowledge/` would go stale the day the next one is published.

**Decision.** `ingest_knowledge` also reads the blog's two RSS 2.0 feeds, `/es/feed.xml` and `/en/feed.xml` (the latest
20 posts of each; the URLs and a 5-second timeout are `BLOG_FEED_*` settings). Each item becomes one chunk,
`blog/<lang>/<slug>`, whose text is the post's title, date, one-sentence summary and link, and whose URL is the post's
link, so an answer that cites it carries the post in `sources`. Post bodies are never fetched: the summary says what a
post is about, and the visitor follows the link to read it. The posts go through the same `sync` as `knowledge/`:
idempotent by hash, a post that left the feed is deleted, and the index version covers them. The core and the profile
no longer count posts; they point to `/es/blog/` and `/en/blog/`.

This is the first knowledge that does not live in this repository. The index is refreshed on every deploy and nightly
by the `cron` service (`deploy/crontab`, 02:15 UTC), so a post published today is known by the next morning without a
deploy. The index follows the feeds, not the blog's archive: once a language has more than 20 posts, the oldest leave
its feed and so the index, and Clio no longer finds them. Knowing every post would need another source, such as a
full-archive feed or sitemap.

**Failure.** A feed is taken whole or not at all. Unreachable, a timeout, a status other than 2xx, over 1 MB, not RSS,
an item missing a field or with a link off the `https://<host>/<lang>/post/<slug>` pattern, or no item at all: that
language keeps the posts already indexed, one JSON line `blog_feed_failed` records the language and the error's kind
(never a message or a body), and the run goes on. The other language still refreshes, and a feed problem never writes
or deletes a chunk of `knowledge/`, nor fails a deploy or the night's job. An empty feed URL turns that language off and
removes its posts.

**Cost.** A new post is about 100 tokens to embed, an edited one the same, and a night with no new post embeds nothing.
Like the rest of the ingestion, this stays outside the spending cap (AD-7). It is bounded: a feed carries its latest 20
posts, and one with more than 50 items, a title over 300 characters or a summary over 1,000 (after collapsing
whitespace) is rejected whole as `malformed`, so a run embeds at most 100 short texts, each well within Voyage's input
limit. It sits inside Voyage's free allowance.

## *k*, as measured

Measured on 2026-12-01 (UTC) with `evaluate_retrieval`, against index version
`75a665401c121f7c6a50876d94f4824f51bb6f87f69322ebca8f42ca001e9b0d`: 40 chunks embedded with `voyage-4` by
`ingest_knowledge` from commit `7ab508b`, locally, since phase 2 is not deployed yet. The core (`knowledge/log.md`)
is in every prompt and not indexed, so the retrieval set leaves out the questions it answers: 24 answerable cases and
4 unanswerable ones.

| *k* | recall@*k* | MRR@*k* |
|-----|------------|---------|
| 3   | 1.000      | 1.000   |
| 5   | 1.000      | 1.000   |
| 8   | 1.000      | 1.000   |

**Chosen: *k* = 5, unchanged.** Every answerable case finds an expected chunk at rank 1, so the set cannot separate
the three values; five keeps a margin for questions phrased outside the set or answered by several sections, and five
short sections cost little in the prompt. An earlier run on commit `0601aca`, before the core's copies left the index,
had two cases at ranks 2 and 3 (recall 1.000 and MRR 0.961 at every *k*).

**Known misses.** None: every answerable case has an expected chunk in the top 8.

The similarities overlap: the four unanswerable cases have top similarities between 0.191 and 0.416, while answerable
cases go as low as 0.157 (`en-who-is-nestor`) and 0.182 (`en-selia-payments`). A similarity threshold could not tell
them apart, so whether Clio says "not in the log" stays with the model and is measured by phase 3's evaluation.
