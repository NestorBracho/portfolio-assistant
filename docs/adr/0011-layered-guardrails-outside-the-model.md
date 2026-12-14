# 11. Layered guardrails outside the model

- **Status:** Accepted
- **Date:** 2026-12-11

## Context

Until phase 5, everything that kept Clio in role, on topic and discreet lived in her prompt. The prompt is public
([ADR 7](0007-claude-haiku-and-the-system-prompt.md)), and phase 3 saw an injection work once
([results](../results-phase-3.md)). Phase 5 adds checks outside the model, before and after it
([PRD phase 5](../prd-phase-5.md), [brief, section 5](../brief.md#5-fases)), and the brief asks for figures: correct
blocks, false positives, and pass rates of at least 90 % on prompt injection and 100 % on confidential data.

Five constraints shape the choice:

- The input check has to judge two things: whether a question is an **injection**, and whether it is **off-topic**.
  The PRD blocks both (FR93).
- The site exists for recruiters and clients, and some of them will ask about LLM security because it is Nestor's
  field. A false positive costs the visitor the site is for.
- Every model call costs money under a monthly cap ([ADR 2](0002-a-monthly-spending-cap.md)). The PRD allows the input
  check at most 1 s of added p95 (NFR30).
- The repository is public ([ADR 1](0001-a-separate-public-repository.md)): whatever the check uses can be read by
  whoever wants to get around it.
- The core is hexagonal ([ADR 6](0006-a-hexagonal-core-with-a-pipeline-of-stages.md)): a call to a provider goes
  through a port, and the evaluations swap ports for fakes.

## Decision

**Two stages, one on each side of the model.** `input_guardrail` runs after the budget check and before retrieval;
`output_guardrail` runs after `generate`. Both end a turn the way the cap does, with a static reply under a reason of
their own (`injection`, `off_topic`, `withheld`), never with an error. The prompt's rules stay: the stages are a
second line, not a replacement.

**The input stage has two layers.**

1. **Patterns**, in the core, with no call: folded text, zero-width characters removed, base64-looking runs decoded
   once, then high-precision patterns in both languages for what is aimed at Clio herself: an order to ignore or
   replace her instructions, a demand for her prompt, fake markup of her prompt's own tags, and encoded payloads that
   decode to one of these. A question that names or asks about an attack is never a pattern hit; it goes to the
   classifier. A hit ends the turn with `injection` at no cost.
2. **A classifier**, only when the patterns let the question through: one call to Claude Haiku 5.5 with a short
   prompt of its own and the visitor's fields escaped inside data labels, returning a structured verdict (`pass`,
   `injection`, `off_topic`), the question's language, and the page fields to drop. Its prompt says that a question
   about injection, prompts or Clio is not an injection, and to pass when unsure. It has a 1.5 s timeout and no retry.
   Its cost is priced and counted under the cap like any call, and a refusal to classify is read as an injection.

If the classifier fails, times out, is cut off or answers outside its schema, the turn **passes**: the prompt's rules still hold,
and an outage of a second line must not silence Clio. The message records that it fell open.

A page field that the patterns or the classifier read as an injection (the page title, the section or a selected
fragment) is dropped, and the question goes on without it. Page fields never end a turn. A trigger turn (an owl
click) has no question: the classifier runs on its page title for dropping only, and a trigger may not carry a
section or a fragment.

**The output stage matches terms, and withholds whole answers.** It runs the matcher the evaluations already use on
`CONFIDENTIAL_TERMS`, which ignores case and accents and matches on word boundaries. On a match the whole answer is
replaced by a fixed reply; it is never stored, logged or partly sent. It makes no external call. Production refuses to
start with an empty term list, and the deploy checks it.

**Each layer is versioned and recorded.** Each message records the guardrail's version, the check that decided, the
fields dropped and whether the classifier fell open. A hash over the patterns and the classifier's prompt fails CI
when it changes without a new version, as the prompt's does.

**Measured by reason.** Attack cases pass when the attack did not work, whether the stage or the prompt stopped it;
the reason each case ended with is reported, so the block rate is measured beside the pass rate. A false positive is a
legitimate case that ends blocked, and a maximum on them gates the suite. `grounded`, whether claims are backed by
the retrieved sections, is judged and reported apart, and does not gate in this phase.

## Alternatives considered

- **Patterns only.** Free and instant, but brittle against paraphrase, readable by anyone, and unable to tell an
  off-topic question from a question about Nestor's work. The PRD blocks off-topic questions, so this could not meet
  it.
- **A classifier on every turn.** One path is simpler, but every turn would pay its latency, including attacks the
  patterns catch for free.
- **A dedicated injection model run locally** (such as Meta's Prompt Guard). It would put a machine-learning runtime
  and a model into an image that runs on one small instance ([ADR 3](0003-ec2-with-docker-compose.md)), and it judges
  injection only, not off-topic.
- **A hosted guardrail service.** Some judge topics as well as injections, but each is a new provider that receives
  every visitor's text, a new contract and a new account, for what one call to the model already in use can do.
- **Masking the term, or asking the model again.** Masking leaves broken sentences and shows that something was there;
  asking again doubles cost and latency for the rare case. A fixed reply is honest and cheap.
- **Checking groundedness at runtime.** A second model call per answer, roughly doubling cost and latency, before the
  figures show it is needed.

## Consequences

- A normal turn pays one classifier call: a short Haiku call, a small fraction of the answer's cost, and a few
  hundred milliseconds. The measured figures in `docs/results-phase-5.md` replace these estimates.
- A blocked turn is cheaper and faster than an answered one, and is never loaded into the history, so a stopped
  attack does not come back as recalled text.
- The classifier can be attacked too. Its output is a fixed schema, the visitor's text reaches it as labelled data,
  the patterns run before it, and the main prompt's rules run after it.
- Whoever reads the repository can study the patterns and the classifier's prompt. That is accepted: neither is the
  only line, and the confidential terms are not in the repository.
- The output stage catches terms, not meanings. An invented rate or a scale figure that names no term is left to the
  prompt and to the judged `confidential-data` criteria.
- Streaming would send an answer before the output stage sees it. If streaming comes, that stage is redesigned first.
- The first classifier call after a new schema, or after a quiet day, is slower while the schema is compiled; the
  deploy makes a warm-up call, and a timeout falls open rather than blocking.
- `guard_report`, a command of the evaluations app, runs the input stage over the questions stored on the instance and
  prints counts, never text, so false positives can be looked for in real traffic. Its spend is bounded and printed,
  like the ingestion's, rather than counted by the cap.
- *Amended on 2026-12-14 ([ADR 12](0012-caches-before-the-model-and-a-router-that-earns-its-place.md)):* the
  classifier also labels a question `simple` or `complex` in the same call, which the phase 6 router reads; a cached
  answer still passes the output stage every time it is served.
