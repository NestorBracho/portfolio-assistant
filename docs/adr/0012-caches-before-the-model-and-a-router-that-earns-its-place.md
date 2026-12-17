# 12. Caches before the model, and a router that earns its place

- **Status:** Accepted
- **Date:** 2026-12-14

## Context

Phase 6 is the phase the brief's CV line waits for: cost per conversation down, p95 down, "with a cache in Redis and
routing between models" ([brief, section 6](../brief.md#6-entregables-para-el-cv-y-la-marca)). The line may only be
filled with measured figures ([PRD phase 6](../prd-phase-6.md)).

Five facts shape the choice:

- Clio already answers everything with Haiku, the cheap model ([ADR 7](0007-claude-haiku-and-the-system-prompt.md)).
  A router can only send questions up, to Sonnet, which costs twenty times as much per token and answers more slowly.
  The savings have to come from caches; the router can only buy quality.
- The system prompt is most of every call's input, about 7,000 tokens, and its template has put the fixed text first
  since phase 1 so that it could be cached. Nothing marks it for the provider's prompt cache yet, and cache tokens are
  not priced, so the cap would undercount spending and be reached late.
- Traffic is small: about three conversations a day, 2.7 turns each. A cache of whole answers will hit rarely, and a
  wrong hit (a confident answer to a different question) costs the very visitor the site exists for.
- The guardrails run outside the model ([ADR 11](0011-layered-guardrails-outside-the-model.md)). Whatever is cached
  must not let an attack or a withheld term through.
- The core is hexagonal ([ADR 6](0006-a-hexagonal-core-with-a-pipeline-of-stages.md)), and a stage that answers
  without the model ends the turn. A cached answer has to reach the output stage anyway.

## Decision

**Two new stages, `router` and `cache`, in this order:** `kill_switch` → `budget` → `input_guardrail` → `router` →
`cache` → `knowledge` → `generate` → `output_guardrail`.

**The provider's prompt cache is the main lever.** The system prompt is sent as two blocks, split at the template's
first slot: a fixed one (the persona, the rules and the voice guide) marked with one cache breakpoint, and a variable
one with the log, the date, the page and the memory state. The tool definitions come before it in the provider's
prefix and are cached with it. The rendered text does not change by a byte, and the classifier's prompt is marked
the same way. Both prompts clear the provider's 512-token minimum for Haiku 5.5 and Sonnet 5.5. At the five-minute
lifetime a write costs 1.25 times a normal input token and a read a tenth on Haiku (a twentieth on Sonnet), so a
write pays for itself with one read: the second and third calls of a turn's tool loop, or the next turn within five
minutes. Cache tokens are priced and counted by the cap. Each marker stays only if production records show it lowers
cost per conversation; otherwise this ADR records the figure and that marker goes.

**The query embedding is cached** by the embedding model and the text embedded, inside the retrieval adapter, so a
repeated first question, a retried turn or a replay does not pay Voyage again.

**The answer cache serves only context-free first questions.** It sits after the input stage and the router, so every
question is judged before anything is served and the key can hold the chosen model; and before the output stage, so
a cached answer is checked again every time it is served. A hit continues through the pipeline rather than ending it:
retrieval and the model are skipped, the output stage is not. An answer is stored only from a conversation's first
turn with no context, that ended normally and called no tool other than the two that read published work. An entry
is served only while the index it was answered from is current. Keys are keyed hashes of the question and what else
the model saw, entries live seven days, and forgetting a conversation deletes the entries its messages recorded. A
cache that fails is a miss, never an error.

**The semantic cache is not served in phase 6.** Serving an answer to a question that is only close to a stored one
fails silently: "what did Nestor build for the WMS?" and "what did Nestor build before the WMS?" are close in wording
and different in meaning. Its threshold is set by one rule: just above the highest similarity of any look-alike pair
of different meaning, in either language, provided that threshold still gives hits on the replayed conversations.
The evaluation runs offline, in the replay command and on look-alike pairs written for it and reviewed by Nestor, with
no vector store of its own in production. If it finds such a threshold, a later story serves it and this ADR is
amended with the number; if not, the semantic cache stays out.

**The routing criterion is the classifier's label.** The input classifier returns one more field in the same call,
`simple` or `complex`. A question is complex when answering it well needs reasoning over several sources (comparing
projects, weighing trade-offs, relating Nestor's work to the visitor's situation) or a long, structured answer;
greetings, single facts, contact and scheduling are simple. A turn with no label (the classifier fell open, a trigger,
a pattern hit) is simple. The classifier does not see the history, so a conversation that has had a complex question
keeps the strong model, for at most six of its turns. Both models answer from the same prompt and tools.

**Thinking and the output limit are set per model.** Thinking stays off on Haiku, with today's limit. Sonnet 5.5
refuses to have thinking disabled, so Sonnet thinks only between tool calls, at low effort, under a limit raised by
that allowance (shape confirmed on 2026-12-17 against https://platform.claude.com/docs/en/build-with-claude/thinking:
`{"type": "between_tools"}` with `output_config.effort` `low`; story 21.1). That departs from the PRD as first
written ("thinking off") for the strong model only; FR126 is amended to match, and the comparison measures what it
costs.

**The router ships off.** It is switched on only when a paired comparison shows that Sonnet answers the complex cases
better on facts or groundedness under a one-sided 90 % test, without lowering Clio's personality, with every category
holding its threshold and net cost per conversation still below phase 5's. Both arms are judged by Opus, so Clio is
never graded by the model that answered and a difference is the model's, not the judge's. A router that does not earn
its place stays off, and this ADR records that as the result.

**The cap degrades in two steps**, as [ADR 2](0002-a-monthly-spending-cap.md) promised. From 80 % of the cap every turn
goes to the cheap model, recorded as `capped` even with the router off. At the cap the turn ends before any model call
or cache read, as today, with the fixed reply, now in Clio's voice and with the contact form's link. Since there is no
staging, both steps are proven in production by lowering the cap for a few minutes with the runbook's procedure.

**Measured by replay.** A command replays the stored conversations whole and in order, on a simulated clock, once as
Clio was and once as she is. The provider's cache is scoped to each conversation, and every store, cache, calendar
and lead is in memory, as the evaluations compose them. It prints counts and figures, never text. Its figures and
production's fill the before-and-after table.

## Alternatives considered

- **The answer cache before the input stage.** A hit would also skip the classifier, about 0.9 s and its cost. But a
  borderline question that passed once would be served for a week without being judged again, and the key could not
  hold the router's choice, which needs the classifier's label.
- **Routing on heuristics**: length, comparison words, the number of documents retrieved. Free and auditable, but
  brittle in two languages, and the retrieval signals would put the router after retrieval, out of the cache's key.
- **Haiku escalating on its own**, answering or asking for the strong model through a tool. No classification up
  front, but every escalation pays two answers and their latency.
- **A second cache breakpoint on the history.** It would let the tool loop's later calls and quick follow-ups read the
  history from cache too, but every turn would pay a 1.25× write on its variable part, which most turns never read.
- **A fully static system prompt**, with the page, date and memory moved into the visitor's message. More of the
  prompt would be cacheable, but Clio would read her context from another place, and the prompt would have to be
  rewritten and tuned again.
- **A semantic cache in shadow in production**, with a vector table recording what it would have served. Real data,
  but a new table and a new path for about three conversations a day; the replay gives the same counts offline.
- **Dropping the semantic cache without measuring it.** The brief asks for a threshold or a reasoned no; the
  look-alike pairs are cheap to write and make the no a measured one.

## Consequences

- Most of the saving comes from the prompt cache, and that saving depends on visitors asking again within five
  minutes. A conversation of one short turn only writes, and costs a little more than today.
- The answer cache will hit rarely in production: a poke at the owl before the first question already makes that
  question a second turn. Its value is latency on common first questions, and the figures say how much.
- A cached answer relies on the output stage every time it is served. The phase 5 production test of the withheld
  reply is run before the answer cache goes live.
- Each message records its cache outcomes, cache tokens, route and cost by component, so every figure in the results
  is a query, as the cap's is.
- The live evaluations never read the answer cache, so a regression cannot hide behind a stored answer. They still
  use the prompt and embedding caches, which change cost, not answers.
- Turning the router on costs more in evaluation as well: Sonnet answers the complex cases and Opus judges them, about
  3.5 to 4 EUR per run against a budget of 3 EUR. The comparison's cost is estimated before it runs, and Nestor raises
  the budget or spreads the runs over two months.
- A complex label keeps a conversation on Sonnet, and anyone can write questions that earn it. So Sonnet answers at
  most six turns of a conversation, a setting; after them the cheap model answers the rest, recorded as
  `strong_limit`.
- Caching the core with the fixed block would save about 1,500 more tokens a call, but the core and the retrieved
  sections arrive in one slot; splitting them is left until the production figures show the prompt cache pays.
- The router's switch and the cap's first step are read at startup, so changing either means recreating the `api`
  container, as the kill switch does.
- This ADR is amended at the phase 6 baseline with each prompt cache marker's net effect, the semantic cache's
  evaluation and the router's decision.
