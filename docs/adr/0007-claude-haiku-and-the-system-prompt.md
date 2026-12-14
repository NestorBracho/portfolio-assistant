# 7. Claude Haiku and a versioned system prompt

- **Status:** Accepted
- **Date:** 2026-11-30

## Context

Phase 1 puts the simplest assistant live and measures it, so every later phase has a baseline to beat
([brief, section 5](../brief.md#5-fases)). Its definition of done asks for a record of the initial model and of the
system prompt's structure.

Two things make the prompt a design decision rather than a detail. In phase 1 there is no retrieval, so Clio can only
follow "only what is in the log" if the log itself is in the prompt. And every later phase compares answers before
and after a change, which only works if each answer can be traced to the exact prompt that produced it
([AD-8](../architecture-spine.md)). The repository is public ([ADR 1](0001-a-separate-public-repository.md)), so the
prompt is too.

## Decision

**The model.** Phase 1 uses one model, Claude Haiku 5.5, named by `ANTHROPIC_MODEL_CHEAP`. Calls are not streamed,
answers are capped at 300 output tokens, and each call sends the system prompt and the last 10 turns of the
conversation. Haiku is the cheapest model, and we assume it can follow the persona's rules; the phase 3 evaluations
check that assumption. A short answer streamed or not reads the same; streaming is reconsidered if the p95 latency
turns out to be noticeable. Thinking is disabled on the call (`thinking: {"type": "disabled"}`): Haiku 5.5 thinks by
default, and thinking tokens count towards the same 300-token cap, so they would cut answers short.

**The prompt.** Clio's system prompt is `assistant/prompts/clio.md`, written in English, in this order:

1. Identity and voice: who Clio is, who visits, and how she sounds. Her name is "Clío" in Spanish answers and "Clio"
   in English ones.
2. The rules. Rules 1 to 9 are the nine persona rules of the [PRD, section 3](../prd-phase-1.md#3-assistant-persona),
   in the same order, so each keeps its number as an evaluation case in phase 3. Rules 10 (no memory of past visits)
   and 11 (stay on topic) are added after them.
3. The content rules of [brief, section 3](../brief.md#3-restricciones-de-contenido-obligatorias): anonymous clients (the
   WMS and any other the log marks anonymous), nothing about the World Bank Group beyond the public CV, no personal
   data, no rates or dates, "Nestor" without an accent.
4. Where to send visitors.
5. Signature touches: optional quirks of the voice (gentle pedantry, the meaning of her name, how she pictures
   herself, replies to terminal commands), at most one per reply and never ahead of being useful.
6. The language rule of [ADR 4](0004-answer-in-the-language-of-the-question.md).
7. The log, then the visit, filled through three `string.Template` slots: `${log}`, `${current_datetime}` and
   `${page_language}`. `${current_datetime}` is ISO 8601 in UTC with its offset, to the second
   (`2026-11-30T12:00:00+00:00`); `${log}` is empty when there is no log.

Static text comes first and the slots last, so the unchanging part can be cached later. `string.Template` is used
because the braces of Markdown and JSON would clash with `str.format`. A test fails if a slot is misspelt, missing or
added.

**Versioning.** The template's front matter holds a manual version, `clio-v<N>`. A SHA-256 hash covers the template
and the log (`knowledge/log.md`), with line endings normalised to LF so Windows and CI agree; when there is no log
yet, the hash covers the template alone. `assistant/prompts/versions.json` records the hash of every version ever
shipped and is only appended to. A CI test fails when the template or the log changes and the version does not, and
its message gives the hash to record. Another test compares the record with its copy on `main` and fails if an entry
was changed or removed, so a version always names one prompt. Each message stores the version and the hash (AD-8).

## Consequences

- Any answer can be traced to the prompt and log that produced it, so before and after comparisons across phases are
  sound.
- Every edit to the log, even a typo, needs a version bump. That is deliberate: the log is part of what the model
  sees, so it is part of the prompt.
- The prompt is public. It says so, and nothing in the assistant's security depends on it staying secret; guardrails
  outside the model arrive in phase 5.
- The log is limited to about 5,000 tokens, which keeps the prompt cheap. Retrieval replaces it in phase 2, and the
  prompt's structure changes then with a new version.
- *Amended on 2026-12-04 ([ADR 10](0010-tools-and-mcp-on-both-sides.md)):* from phase 4 the call carries tools, a turn
  may make up to three calls, and the tool descriptions are covered by the prompt's version and hash. Thinking stays
  disabled; the tool-selection cases decide whether it should not.
- *Amended on 2026-12-11 ([ADR 11](0011-layered-guardrails-outside-the-model.md)):* the guardrails outside the model
  arrive in phase 5, as two stages around it. The prompt's own rules stay; a short Haiku call classifies questions
  before the answering call, under a version and hash of its own.
- *Amended on 2026-12-14 ([ADR 12](0012-caches-before-the-model-and-a-router-that-earns-its-place.md)):* the fixed
  part of the prompt is sent as its own block, marked for the provider's prompt cache, and the slots follow in a
  second block. Haiku still answers by default. If the router is switched on, Sonnet answers the questions the
  classifier labels complex, from the same prompt. Thinking and the output cap become settings per model: Haiku keeps
  thinking disabled and its cap; Sonnet 5.5 refuses disabled thinking, so it thinks between tool calls at low effort
  under a cap raised for that.
