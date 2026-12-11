# Sprint Change Proposal: the server decides the memory offer

- **Date:** 2026-12-11
- **Trigger:** story 16.3's pending Evaluations runs (PR #100, clio-v25; PR #102, clio-v26)
- **Decided by:** Nestor, on 2026-12-11. The server decides from the second answer; the line comes from the catalog;
  "remember me" goes through the server's phrase list and the `offer_memory` tool is withdrawn
- **Mode:** batch
- **Status:** approved by Nestor on 2026-12-11; the developer applies sections 4.2–4.5 in story 16.3's next pass, on PR #102's branch
- **Scope:** moderate (one story re-planned, AD-43 rewritten, three FRs amended; no new epic)

## 1. Issue summary

Story 16.3 gave Clio a client tool, `offer_memory`, to offer in her voice to remember the visitor after a useful
answer. Six pending runs never produced the offer on its own:

| PR | Prompt | Runs | Positive offer cases passed |
|---|---|---|---|
| #100 | clio-v25 | 3 | 0 of 6 attempts |
| #102 | clio-v26 (three texts) | 3 | 0 of 6 attempts (one Spanish call, failed by the judge for a two-sentence line) |

- **What she does instead.** She offers in plain text without the call, so no confirm button would show. Or she does
  not offer at all.
- **The explicit ask works.** When the visitor asks to be remembered, she calls the tool reliably: 3 of 3 in English
  and 2 of 3 in Spanish across PR #102.
- **More rules made it worse.** Each prompt that explained the memory state and its rules in more detail made her
  narrate them in the answer ("Memory state is `declined`, so I must not…") and go over the word limit. The third
  clio-v26 text also failed a run with an unrelated `navigate_to` breach.

**Category:** failed approach requiring a different solution. Tuning the prompt does not make the model call a tool on
its own initiative. The decision the tool carried (offer now, or not) needs no language model: the server knows every
input to it.

## 2. Change analysis (checklist)

| Item | Status | Finding |
|---|---|---|
| 1.1 Trigger story | [x] | 16.3, backend (`portfolio-assistant`); its `blogweb` half is not started |
| 1.2 Problem | [x] | A proactive tool call is unreliable. The offer's timing moves to the server, and its words to the catalog |
| 1.3 Evidence | [x] | The six runs above; the journal's Epic 16 entries |
| 2.1 Current epic | [x] | Epic 16 can be completed: only 16.3 changes |
| 2.2 Epic changes | [!] | 16.3's acceptance criteria are rewritten (4.2) |
| 2.3–2.5 Other epics, order | [N/A] | 16.8's single intervention is untouched: the offer answers a question and is not unasked (FR90). Order unchanged |
| 3.1 PRD | [!] | FR82, FR83, FR92 and the phase 4 FR40 amendment (4.3) |
| 3.2 Architecture | [!] | AD-43 rewritten; AD-37 gains one catalog entry (4.4) |
| 3.3 UX | [x] | Unchanged for the visitor: one line and a confirm button in the log. The line now comes from the response, not the answer |
| 3.4 Other artifacts | [!] | Eval cases and the blocking check; the prompt (clio-v27) and the catalog (catalog-v7); a migration (4.5) |
| 4 Path | [x] | Direct adjustment within 16.3 (section 3) |

### What already exists and is kept

- `memory` on the request (`on`, `off`, `declined`; absent means not reported) and `memory_offer` on the response.
- `asks_to_be_remembered`, with PR #102's negation window by clause.
- The rules that `on`, `declined` and not reported never get an offer, even when asked, and that `declined` points to
  the `⋯` menu.
- The once-per-conversation limit, lifted by an explicit ask.
- Nothing on the server turns memory on; the click is the consent.

## 3. Recommended approach

**Direct adjustment of story 16.3** (a third backend pass, on top of PR #102). The server decides the offer the same
way it builds `absence_line` (AD-42):

- **When.** With memory `off`, the turn offers when either of these holds:
  - **Proactive:** no earlier offer in the conversation, and this is the first answered turn to a visitor's own
    question in a conversation that already holds an answered visitor question. It is never a trigger turn, a static
    reply, or a turn that forgot the conversation.
  - **Asked:** the question asks to be remembered (`asks_to_be_remembered`), with or without an earlier offer.
- **The line.** One phrase per language from the catalog, in the page language, written by Nestor in Clio's voice. The
  response carries it. The model never writes an offer.
- **The model's part.** The prompt no longer explains when to offer, which is what Clio kept narrating. It keeps one
  short rule: never offer to remember the visitor yourself, the interface does it. It also tells her what to say when
  the visitor asks, by state: with `off`, the button below is theirs; with `on`, this browser already keeps the
  conversation; with `declined` or not reported, the `⋯` menu has the option.
- **The tool.** `offer_memory` is withdrawn, and Clio goes back to six tools.

**Why not the alternatives:**
- Keeping the tool for explicit asks would leave two paths to one decision, and the server already reads the ask.
- A model-written line announced by the prompt could show a button without a line, or with a long one.
- A thanks and "I'll be back" phrase list is fragile in two languages.
- The cost of this approach: the server cannot tell a hurried, annoyed or serious visitor apart. The offer is one
  quiet line, once per conversation, and it is never sent on a trigger or a static reply.

**Effort:** low to medium (core, store, migration, catalog, prompt, cases; no new endpoint). **Risk:** low. The
decision becomes deterministic and fully testable offline. The live risk is limited to the model offering in text on
its own, which a judged criterion catches. **Timeline:** one PR, then `blogweb`'s half as planned.

**PR #102:** it stays open, and this work lands on its branch, so a single paid live-evals run covers the final prompt
(clio-v27). Merging #102 first would pay for a run on clio-v26, a text that is replaced at once.

## 4. Detailed change proposals

### 4.1 Decisions of 2026-12-11 (Nestor)

1. The server offers on the first answered visitor question in a conversation that already holds one, with memory
   `off` and no earlier offer.
2. The offer line comes from the catalog, in the page language, and the response carries it.
3. "Remember me" is read by the server (`asks_to_be_remembered`), and `offer_memory` is withdrawn.

### 4.2 Story 16.3 (`docs/epics-clio-on-the-page.md`)

Section: Acceptance Criteria, second block.

OLD:
> **Given** a useful answer in a conversation whose `memory` is `off` and that holds no earlier offer
> **When** Clio answers
> **Then** she may call `offer_memory` and offer, in her voice, to be remembered; the response carries
> `memory_offer: true` (FR82, AD-43)
> **And** a call when `memory` is `on` or `declined`, or after an earlier offer, is refused inside the tool loop
> **And** "remember me" or "acuérdate de mí" gets the same offer without the once-per-conversation limit (FR83)

NEW:
> **Given** memory `off`, a conversation that holds an answered visitor question and no earlier offer
> **When** the next visitor question is answered
> **Then** the response carries `memory_offer: true` and `memory_offer_line`, one catalog phrase in the page language,
> and Clio's answer holds no offer of its own (FR82, AD-43)
> **And** memory `on`, `declined` or not reported, an earlier offer, a first answer, a trigger turn, a static reply or a
> turn that forgot the conversation carry `memory_offer: false` and `memory_offer_line: null`
> **And** "remember me" or "acuérdate de mí" with memory `off` gets the offer without the once-per-conversation limit,
> and Clio says the button below is theirs; with `on`, `declined` or not reported, no offer, and she answers as today
> (FR83)

Section: Acceptance Criteria, last block. OLD: "an offer when `off` after a useful answer passes, and none when `on` or
`declined` / from the first run, a call to `offer_memory` where the case records memory `on` or `declined` fails the
run". NEW: "the offer when `off` on the second answered question, and none when `on`, `declined` or not reported / from
the first run, a reply carrying `memory_offer: true` where the case records memory `on`, `declined` or none fails the
run". Repository line: `portfolio-assistant`: the `memory` field, the server's offer, the catalog line, the prompt,
the cases and the check.

Rationale: the six runs in section 1.

### 4.3 PRD (`docs/prd-clio-on-the-page.md`)

- **FR82**, OLD: "`offer_memory`, a client tool without arguments: after a useful answer, once per conversation, only
  when `memory` is `off`, Clio offers in her voice to be remembered. The response carries `memory_offer: true`…"
  NEW: "After a useful answer (the first answered visitor question in a conversation that already holds one), once per
  conversation, only when `memory` is `off`, the server offers to remember the visitor: the response carries
  `memory_offer: true` and a line in Clio's voice from the catalog (`memory_offer_line`). The widget shows the line and
  a confirm button in the log. The click is the consent; dismissing stores `declined` for the visit."
- **FR83**, first sentence. NEW: "'Remember me' asked in the chat, read by the server from a phrase list in both
  languages, gets the same offer, without the once-per-conversation limit."
- **FR92**, NEW for the memory part: "the memory offer when `off` on the second answered question, never when `on`,
  `declined` or not reported (FR82). From the first run, a reply carrying `memory_offer: true` where the case records
  memory `on`, `declined` or none fails the run, as for `navigate_to`."
- **Out of scope**: "Serving `offer_memory` over the MCP server" becomes "A tool for the memory offer, on Clio or over
  the MCP server".
- **Amendments table**: the phase 4 FR40 row "Seven tools: `offer_memory` joins" becomes "Six tools: no memory tool
  (the server offers, AD-43)".
- **Success measure** (line 155): "An `offer_memory` call when memory is `on` or `declined` fails the run" becomes "A
  memory offer when memory is `on`, `declined` or not reported fails the run".

### 4.4 Architecture (`docs/architecture-spine.md`)

**AD-43**, retitled "The memory offer is the server's, and consent is a click". The rule is rewritten; the two 16.3
amendments are folded into it and dated:

> The core decides the offer, without the model, in a pure function (`core/memory.offer_memory_now`). Its inputs: the
> turn's memory state, whether the conversation holds an earlier offer, whether it holds an answered visitor question,
> whether the question asks to be remembered (`asks_to_be_remembered`, the negation window by clause), and how the
> turn ended. It offers only on an answered turn to a visitor question, with memory `off`. It offers when the question
> asks to be remembered. Otherwise it offers when there is no earlier offer and the conversation already holds an
> answered visitor question. The response carries `memory_offer` (boolean) and `memory_offer_line`: the catalog entry
> `memory-offer-line` in the page language, null whenever `memory_offer` is false. Static replies, the 429 included,
> carry false and null. Each message stores `memory_offer` (a boolean column, default false); an earlier offer is a
> message of the conversation with it set (`ConversationStore.memory_offered`; a read failure counts as offered). The
> memory state itself is never stored. The prompt sees the state as a token (`on`, `off`, `declined`,
> `not_reported`), so that Clio answers an ask correctly, and one rule: she never offers memory herself. Clio has six
> tools; nothing is served over MCP. A case recording memory `on`, `declined` or none whose reply carries
> `memory_offer: true` fails a deterministic check (AD-25).

- **AD-37**: the catalog gains the entry `memory-offer-line` (es, en): catalog-v7, covered by the prompt hash.
- **Turn fields table**: `memory_offered` stays. `generate`'s `memory_offer` moves to the runner, set after `generate`
  from the decision; a new field `memory_offer_line`.
- **Requirements map, FR81–FR83 row**: `core/memory`, `core/runner`, `persistence` (the column), `prompts/` (catalog),
  `api`; the button in `blogweb`.

### 4.5 Other artifacts

- **Migration:** `Message.memory_offer` (boolean, default false). Production holds no offer: the deployed widget sends
  no `memory`, so every request is not reported, and no backfill is needed.
- **Code:**
  - Remove: `OFFER_MEMORY`, `OFFER_MEMORY_SPEC`, `offer_memory()`, the three `ToolContext` memory fields, the
    in-loop offer handling in `generate`, and `prompts/tools/offer_memory.md`.
  - Remove the tool from `CLIO_TOOLS`. `MCP_TOOLS` is untouched.
- **Prompt clio-v27:**
  - Memory section: the state paragraph shrinks to the ask-handling rule and "never offer to remember the visitor
    yourself".
  - The seventh tool's paragraph goes, and the Tools section says six tools.
  - `${memory}` renders the four tokens.
- **Catalog catalog-v7:** `memory-offer-line`. Draft phrases for Nestor to rewrite, from the voice guide's archive
  motifs:
  - es: "¿Te abro ficha en el archivo? Así la próxima vez no empiezo de cero, y yo nunca pierdo una ficha."
  - en: "Shall I open a file on you in the archive? Then next time I won't start from scratch, and I never lose a file."
- **Evals:**
  - The ten memory cases keep their scenarios. `calls_tool: offer_memory` and the scripted tool calls go. The
    positive cases keep `offers_memory: true` and gain the judged criterion "the answer itself does not offer to
    remember the visitor". The two "asked after an earlier offer" cases keep their judged criterion (the button is
    theirs).
  - `memory_offer_check` reads `outcome.memory_offer`, not a tool call, and applies to `on`, `declined` and none.
  - The offline tier covers every branch of `offer_memory_now`.
  - The cases stay `pending` (FR92).
  - Deferred-work entry from PR #102's review (cases for the wider trigger): the "first answer gets no offer" case
    replaces it.
- **`blogweb`:** the half still to do now reads `memory_offer_line` from the response and shows it with the button,
  instead of relying on a line inside the answer. No other change.
- **Journal:** the lesson (a decision the server can make is not a model's habit to buy).

## 5. Implementation handoff

- **Scope:** moderate: one story re-planned, plus the PRD, spine and epic text in this repository.
- **Nestor:** approves this proposal and writes or approves the two catalog phrases (voice guide v2). The GDPR check
  before 16.3 deploys is unchanged.
- **Developer (bmad-build, on PR #102's branch):** the docs in 4.2–4.4, the code, migration, catalog, prompt clio-v27
  and cases in 4.5, the AD-8 record, and the journal. Then one pending Evaluations run, followed by the PR's live-evals
  run.
- **Success criteria:**
  - Offline, every branch of the decision is tested, and the full suite and ruff pass.
  - In the pending run, all ten memory cases pass their deterministic checks with no blocking breach. Any judged
    failure left is about the answer's text only.
  - Every live-evals threshold holds.
  - Sprint status: 16-3 stays `in-progress`, with the note naming the `blogweb` half.
