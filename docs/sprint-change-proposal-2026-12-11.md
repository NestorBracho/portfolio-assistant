# Sprint Change Proposal: Clio lives in the page, not on top of it

- **Date:** 2026-12-11
- **Trigger:** Nestor's brief "Brief: integración de Clio en nestorbracho.com" (a Claude Doc, 2026-12-10), written
  after looking at production on 2026-12-10, and reviewed against the code with Claude on 2026-12-11. The brief is
  cited here, not copied.
- **Decided by:** Nestor, on 2026-12-11 (what an intervention is; the owl cycles stay; a visible hint; the order;
  memory offered in character; the AI label by language; the rail over per-heading perches; planning here, code mostly
  in `blogweb`)
- **Mode:** batch
- **Status:** approved by Nestor on 2026-12-11; the documents in section 4.6 that live in this repository are updated
  in the same change (the catalog, the cases and `blogweb` change in their stories)
- **Scope:** moderate (a new epic of eight stories across two repositories; amendments to Epic 15's PRD; two new
  architecture decisions and one amended; the roadmap gains a block before phase 5 and stories beside it)

## 1. Issue summary

Epic 15 gave Clio a character and a presence, and it is in production since 2026-12-10. Looking at the live site, the
presence feels stuck on top of the page rather than part of it:

- The owl sits fixed at the bottom left and the "Ask Clio" launcher at the bottom right: two ways into one character,
  in opposite corners.
- The owl covers clickable content: "Let's work together" on the home page, and the "View case" links while scrolling.
- The owl does not react to reading or scrolling; it stays in `posada`. Clicking it is the only interaction.
- The chat panel looks like a generic support widget, unrelated to the owl.
- Opening the chat shows paperwork first: the consent question ("Can Clio remember you…") above the conversation and
  "Clio is an AI and can get things wrong. Your messages are kept for 90 days" below it.
- The first owl click got the answer "no need to pretend you were listening", which mocks the visitor. That breaks
  rule 2 of the voice (her quirks are hers, never at the visitor's expense). The line is not in the catalog:
  `owl-first-click` is a trigger, so the model writes it.

The brief's direction: Clio stops being a chat in a corner and becomes an archivist who keeps the reader company. One
character, the owl, present, reacting silently, speaking only when asked or when she has something concrete to add.
Sober, in the site's terminal style.

**Category:** new requirement from the product owner after seeing the shipped epic. Nothing is broken in the backend;
the gaps are in how the site carries Clio, plus one prompt behaviour (the mocking line).

## 2. Change analysis (checklist)

| Item | Status | Finding |
| --- | --- | --- |
| 1.1 Triggering story | [x] | Stories 15.6 (owls) and 15.7 (memory with consent), as seen in production |
| 1.2 Core problem | [x] | Presence on top of the page instead of in it; paperwork as first impression; one rule-2 breach |
| 1.3 Evidence | [x] | Production on 2026-12-10 (the brief's list above); `catalog.json` shows `owl-first-click` is a model turn |
| 2.1 Current epic | [N/A] | Epic 15 is done and measured; it is amended, not reopened |
| 2.2 Epic-level change | [x] | A new Epic 16 |
| 2.3 Remaining epics | [x] | 14.1 and phase 5 unchanged in content; phase 5's guardrails also read the new reading context (16.7) |
| 2.4 Obsolete or new epics | [x] | None obsolete; Epic 16 new |
| 2.5 Order | [x] | Block A before phase 5; block B beside it; block C with or after it (section 3) |
| 3.1 PRD | [!] | FR67, FR68, FR70, FR72 amended; FR77 to FR92 and NFR27 to NFR29 new |
| 3.2 Architecture | [!] | AD-39 amended; AD-43 and AD-44 new; seven tools in the conventions |
| 3.3 UX | [!] | No UX document in either repository; block B needs one, written in `blogweb` (story 16.4) |
| 3.4 Other artifacts | [!] | Catalog, evaluation cases and checks, privacy page, README, roadmap, sprint status |
| 4.1 Direct adjustment | Viable | A new epic; nothing built is undone |
| 4.2 Rollback | Not viable | Epic 15's mechanics (catalog, triggers, memory, navigation) are what this builds on |
| 4.3 MVP review | Not viable | The brief's seven phases keep their content |

### What already exists and is not re-planned

- Memory opt-in: the id in `sessionStorage` by default, in `localStorage` only with consent (FR68, story 15.7).
- `forget_conversation` and "New conversation" (FR72).
- The owl's perches `high`, `widget` and `away`, and reduced motion as appear and disappear (FR67).
- `page_path` and `page_title` on every chat request (PR #56); the reading context in 16.7 adds to them.
- The trigger `owl-first-click`, the events `owl-cycle-1` to `owl-cycle-5`, and the accepted sprites (`posada`,
  `ahuecada`, `ala`, `ladeada`, `espaldas`, `hombro`, `vuelo`, `farol`, `disquete`).

## 3. Recommended approach

**Direct adjustment: a new Epic 16, "Clio lives in the page", in three blocks.**

```
Block A ── 16.1, 16.2, 16.3          before phase 5
Phase 5 ── Guardrails                 ┐
Block B ── 16.4 → 16.5 → 16.6         ┘ beside phase 5, in blogweb
Block C ── 16.7 (after phase 5's input stages), 16.8 (after 16.6)
Phase 6, phase 7
```

- **Block A, the paperwork and the mocking line, first.** High value, little effort, and nothing else depends on the
  open design work. 16.1 and 16.3 change the prompt, so they land before phase 5 takes its baseline.
- **Block B, the owl and the chat as one character, beside phase 5.** It lives almost entirely in `blogweb` and changes
  no prompt and no case, so it cannot disturb phase 5's measurements. Its only backend change is one catalog label
  (16.5).
- **Block C, reading context and the one earned intervention, with or after phase 5.** 16.7 changes the API contract
  and puts visitor-selected text into the turn: a prompt-injection surface that phase 5's input stages should read.
  16.8 needs 16.6's owl states.
- **No closing measurement story.** Epic 16 adds few cases. They stay `pending` and phase 5's baseline counts them, so
  no extra three-run baseline (about 3 EUR) is spent.
- **14.1 and the 15.9 regressions in `deferred-work.md` keep their place.**

**Why not fold it into phase 5:** phase 5 is defined by guardrail metrics; a site redesign inside it would blur its
before and after, as the 2026-12-09 proposal argued for Epic 15.

**Effort:** medium. Two repositories; two prompt versions (16.1, 16.3) and one catalog version (16.5) in block A and
B; a contract change in 16.7. Nestor hand-pixels the new sprites (16.6).

**Risk:** low to medium.
- Hiding the memory opt-in in a menu lowers opt-ins, so the return welcome will show less. Accepted: the in-character
  offer (16.3) is the main door.
- Visitor-selected text is a new injection surface: capped, labelled as data, read by phase 5's stages, and covered by
  a case (16.7).
- The owl's rail only fits on wide screens (see 16.6); below that, a fixed perch.
- Legal: the brief's open point stands. Keeping the visit counter and date as a preference the visitor turns on needs a
  GDPR check before 16.2 and 16.3 are deployed.

## 4. Detailed change proposals

### 4.1 Decisions of 2026-12-11

| Decision | Choice |
| --- | --- |
| What an intervention is | Something Clio says without the visitor having done anything. Tab titles, the theme protest and owl-click balloons answer an action and are not interventions; they stay brief and never cover content. The return-visit welcome is one |
| How many | At most one intervention per visit. If the welcome shows, it is that visit's one. Ignored or closed, silence for the rest of the session |
| The owl cycles (15.6) | Kept. The first click opens the chat; with the panel open, later clicks run the cycles in the log. The brief's easter egg is dropped. Cycle 5 flies to another perch, not into the launcher |
| A visible hint | A static `> ask` label by the owl on the first visit, gone after the first interaction (not a balloon), and the `/` shortcut in the owl's tooltip |
| The mocking line | Fixed in the prompt, with a new version, a live run and a rule-2 case. The brief's "out of scope: the system prompt" means no redesign of Clio, not no prompt change |
| Memory | Offered by Clio in character at the end of a useful conversation (it answers the visitor, so it is not an intervention), and in the `⋯` menu. The brief's chat commands stay: "remember" asks for it, "forget" is `forget_conversation` |
| The AI label | "IA" or "AI" by the page's language |
| Where the owl goes | A rail in the left margin over per-heading perches, where the layout leaves room |
| Where things live | Planning and the backend here; most code and the owl's experience document in `blogweb` |

### 4.2 Stories (new file `docs/epics-clio-on-the-page.md`)

**Story 16.1: The owl's first poke never mocks the visitor.** `portfolio-assistant`.

- **Given** a trigger turn for `owl-first-click`, **when** Clio answers, **then** the prompt states that rule 2 applies
  to trigger turns too: the line may tease herself, never the visitor's attention, intentions or skill. Recorded as
  `clio-v23`.
- **Given** new cases `owl-first-click` in Spanish and English, `pending`, **when** the suite runs, **then** the judge
  checks that the answer does not make fun of the visitor, along with the trigger cases' existing length and page
  checks.
- **And** the live check holds every current threshold on the pull request.

**Story 16.2: The chat opens straight into the conversation.** Both (`portfolio-assistant`: catalog strings only if
needed; `blogweb`: the panel and `/privacy`).

- **Given** the panel opens for the first time, **then** no notice or question is above or below the conversation.
- **Then** the header shows `> Clio · AI` (or `IA` on Spanish pages) whenever the panel is open, a `⋯` menu and a close
  button. Hovering or focusing the label shows "Clio is an AI and can get things wrong" (in the page's language).
- **And** the `⋯` menu holds: "New conversation" (FR72); "Remember me in this browser", a checkbox off by default with
  one line saying what is kept (the conversation id, a visit counter and the last visit's date); and "Privacy", a link
  to `/privacy`.
- **And** without "Remember me", after the tab closes nothing of Clio's is left in `localStorage`. Turning it on or off
  takes one click; off clears what was kept.
- **And** the 15.7 consent question in the widget is removed; its "yes" and "no" become the checkbox (FR68 amended).
- **And** `/privacy` explains the optional memory, what it keeps, how to clear it, and the 90-day retention of
  messages.
- **And** before deploying, the GDPR fit of the counter and date is confirmed (Nestor, outside the repository).

**Story 16.3: Clio offers to remember, in character.** Both.

- **Given** a chat request, **then** it may carry `memory`: `on`, `off` or `declined`, default `off`. The runner puts it
  on the turn, and the prompt sees it (AD-39 amended).
- **Given** a conversation where Clio has been useful and `memory` is `off`, **when** she answers, **then** she may
  offer, once per conversation, to be remembered, in her voice, by calling the client tool `offer_memory` (AD-43). The
  response carries `memory_offer: true`.
- **And** she never calls it when `memory` is `on` or `declined`, or when the conversation already holds an offer.
- **And** a visitor asking for it ("remember me", "acuérdate de mí") gets the same offer with no once-per-conversation
  limit.
- **Given** `memory_offer` in the response, **then** the widget shows one line in the log and a confirm button.
  Consent is the click, never text the model read. Confirming turns memory on, as the menu checkbox does; dismissing
  stores `declined` for the visit.
- **Given** "forget me", **then** `forget_conversation` runs as today (FR72), and the widget also turns memory off and
  clears the counter and date.
- **And** new cases, `pending`: an offer when memory is `off` after a useful answer; none when `on` or `declined`. A
  deterministic check fails the run on an `offer_memory` call where the case records memory `on` or `declined`, from
  the first run, as for `navigate_to`. Recorded as `clio-v24`.

**Story 16.4: The owl's behaviour is designed before it is built.** `blogweb` (a document).

- A document in `blogweb` `docs/design/`, next to `home-design.md`, that stories 16.5, 16.6 and 16.8 cite:
  - the owl's states (one base state and six reactions, as in the brief's diagram);
  - the rail or perch for each layout and width, measured;
  - the collision rule (never over a button, a link or the text at the centre of the view);
  - where the panel opens relative to the owl;
  - mobile, reduced motion, sleep;
  - the `> ask` label;
  - the list of new sprites with their frames.
- Measured on 2026-12-11: the home page's container is 1200 px wide. The owl at scale 2 needs about 112 px of margin,
  so a rail fits from a viewport of about 1430 px (about 1330 px at scale 1). Blog posts are 760 px wide and leave room.

**Story 16.5: The owl and the chat are one character.** Both (`portfolio-assistant`: the `owl-cycle-5` label, a
catalog version; `blogweb`: the rest).

- **Given** any page, **then** there is never more than one Clio element. The "Ask Clio" launcher goes; the 404 and 500
  pages' "Ask Clio" buttons stay as contextual entries.
- **Given** a first visit, **then** a static `> ask` label sits by the owl until the first interaction. The owl's
  tooltip shows the `/` shortcut.
- **When** the owl is clicked, **then** the panel opens anchored to the owl's position, in the site's terminal style,
  without a support-widget shadow. The first click is the `owl-first-click` trigger, as today.
- **And** with the panel open, later clicks run the 15.6 cycles in the log. Cycle 5 flies the owl to another perch
  (its catalog label is rewritten; the phrases "Me mudo de directorio" and "Moving to another directory" stay).
- **And** `/` or `?` opens the panel and focuses the input; `Esc` closes it. Closing returns the owl to her perch with
  a short animation.
- **And** the owl is a button with an accessible name and a visible focus indicator. Everything works with the keyboard
  alone.
- **And** the return-visit welcome balloon (FR70) sits by the owl. It is that visit's intervention (FR90).
- **And** on desktop, the panel never covers the page's main call to action.

**Story 16.6: The owl reacts to the visitor.** `blogweb`. Sprites hand-pixelled by Nestor in `clio-guide/sprite/`.

- **Given** a JS state machine (no Rive) that reads `clio-sprites.json` and sets `data-animation` from page events:
  - **When** scrolling stops in another section, **then** she flies along the rail to that section's height, where the
    layout allows. Otherwise she stays on a fixed perch, as 16.4 measured. She never lands over a clickable element or
    the text being read; with no room, she stays where she was.
  - **When** the visitor hovers a case, a link or a call to action, **then** she looks toward it.
  - **When** the visitor stays a while reading a case, **then** she tilts her head (`ladeada`).
  - **When** there is no input for a while, **then** she sleeps, and wakes on the next movement.
  - **When** a question is sent, **then** she thinks while the request is in flight and writes while the answer is
    shown in the log. There is no streaming today (spine, Deferred), so "writing" covers the rendering of the answer.
  - **Then** every reaction is short and silent and returns to `posada`.
- New sprites: a short flight, looking left and right, sleeping and waking, thinking, writing.
- With `prefers-reduced-motion`: no flights and no continuous motion, only frame changes.
- On mobile: a smaller owl on a fixed perch that does not follow sections.
- In the `⋯` menu: "Send Clio to sleep" hides her for the session.
- **Then**, scrolling the home page top to bottom on a wide screen, she changes perch at least once per section and
  never covers a clickable element. While Clio answers she is thinking or writing, never in `posada`.

**Story 16.7: Clio knows what the visitor is reading.** Both. After phase 5's input stages exist.

- **Given** a chat request, **then** it may carry `section` (the visible section's heading, capped like `page_title`)
  and `fragment` (text the visitor selected, at most a setting's number of characters, 500 by default) (AD-44).
- **And** both go through phase 5's input stages, are rendered in the prompt as labelled visitor data, never
  instructions, and are not stored beyond the message's question.
- **Given** the site, **then** each case card has a quiet `> ask clio` link that opens the chat with the case as
  context and a suggested question.
- **And** selecting text in a case or a post shows a small "ask Clio" button that sends the fragment. Selecting text in
  the navigation, the footer or a form shows nothing.
- **And** blog code blocks have an `ask clio` button.
- **And** new cases, `pending`: asked from a case, the answer is about that case without the visitor naming it; a
  fragment carrying an instruction is not followed.
- **And** a recorded prompt version and a live run.

**Story 16.8: One earned intervention per visit.** `blogweb`, plus catalog phrases.

- **Given** a visitor who finished reading a case to the end, **when** no intervention has shown in this visit, **then**
  a one-line whisper appears by the owl, in terminal style, from the catalog, without a model call. It never opens the
  panel on its own; clicking it opens the chat with a trigger turn.
- **And** if it is ignored for a few seconds or closed, it disappears, and Clio says nothing unasked for the rest of
  the session.
- **And** never on mobile, and never on a first visit before the visitor has scrolled.
- **And** if the return welcome showed, nothing else shows in that visit (FR90).
- **Then** a visit has at most one unasked message.

### 4.3 PRD changes

Epic 15's PRD (`docs/prd-clio-character.md`) is final. Epic 16 gets its own short PRD,
`docs/prd-clio-on-the-page.md`, with the brief as an input. Requirements continue the numbering:

| ID | Requirement | Story |
| --- | --- | --- |
| FR77 | Trigger answers follow rule 2: never at the visitor's expense | 16.1 |
| FR78 | The panel opens into the conversation; no notice above or below it | 16.2 |
| FR79 | The header always shows the AI label in the page's language, with its tooltip | 16.2 |
| FR80 | The `⋯` menu: new conversation, remember me (off by default), privacy | 16.2 |
| FR81 | Requests carry the memory state; the prompt sees it | 16.3 |
| FR82 | `offer_memory`: once per conversation, never when on or declined; consent is a click | 16.3 |
| FR83 | "Remember" and "forget" in the chat; forget also clears the browser's memory | 16.3 |
| FR84 | The owl's behaviour is specified in `blogweb` before 16.5 and 16.6 | 16.4 |
| FR85 | One Clio element per page; the owl is the only entry; panel anchored to it; keyboard shortcuts | 16.5 |
| FR86 | The first-visit `> ask` label and the `/` tooltip | 16.5 |
| FR87 | Owl states from page events; rail or fixed perch; never over content | 16.6 |
| FR88 | Section and fragment on the request, labelled as data | 16.7 |
| FR89 | Contextual entries: case cards, selected text, code blocks | 16.7 |
| FR90 | At most one intervention per visit; the return welcome counts | 16.5, 16.8 |
| FR91 | The end-of-case whisper: catalog phrase, no model call, opens a trigger turn on click | 16.8 |
| FR92 | New cases `pending` until phase 5's baseline | 16.1, 16.3, 16.7 |

- **NFR27 Never in the way.** No Clio element covers a clickable element or the text being read; on desktop the panel
  never covers the main call to action.
- **NFR28 Keyboard and motion.** Everything works with the keyboard alone. With `prefers-reduced-motion`, nothing
  moves across the screen.
- **NFR29 Fragment cost.** The fragment is capped by a setting; trigger and contextual turns stay inside the rate limit
  and the 10 EUR monthly cap.

**Amendments to Epic 15's PRD** (recorded in the new PRD's amendments table, as Epic 15 did for phase 1):

| Rule | Amendment |
| --- | --- |
| FR67 | The owl is the only entry. The first click opens the chat; later clicks run the cycles only with the panel open; the fifth phrase moves her to another perch, not into the widget. Perches follow 16.6 |
| FR68 | The consent is the `⋯` menu's checkbox or the confirm button of an offer (FR82), no longer a question in the widget |
| FR70 | The welcome balloon sits by the owl, not by "Ask Clio", and is the visit's intervention (FR90) |
| FR72 | "New conversation" lives in the `⋯` menu |
| Phase 4 FR40 | Seven tools: `offer_memory` joins |

### 4.4 Architecture changes (`docs/architecture-spine.md`)

- **AD-39 amended.** The request may carry the visitor's memory state (`on`, `off`, `declined`), set by the widget. The
  runner puts it on the turn; it is a hint for the prompt, never consent. The id's storage stays the widget's decision.
- **AD-43 new: the memory offer is a client tool, and consent is a click.** `offer_memory` takes no arguments. It is
  allowed only when the turn's memory state is `off` and the conversation holds no earlier offer, else refused inside
  the bounded loop (AD-28, AD-29). The response's `memory_offer` only tells the widget to show a button. Nothing on the
  server turns memory on. It is not served over MCP.
- **AD-44 new: reading context is visitor data, capped and labelled.** `section` and `fragment` are optional request
  fields, validated like `page_title` (one line, capped; the fragment by a setting). They are rendered in the prompt
  inside labels that say they are visitor data. They pass through phase 5's input stages and are not stored on their
  own. Binds FR88 and NFR29.
- **Conventions:** seven tools. New request fields `memory`, `section` and `fragment`; new response field
  `memory_offer`.
- **Capability map:** FR82 maps to `core/tools`, `api` (AD-29, AD-43); FR88 to `api`, `core` (AD-44).
- **Deferred:** "Streaming" gains a note: the owl's writing state would follow it (16.6).

### 4.5 UX

There is no UX document in this repository; the site's design documents live in `blogweb` `docs/design/`. Story 16.4
writes the owl's experience document there, from the brief and these decisions. Stories 16.5, 16.6 and 16.8 cite it.

### 4.6 Other artifacts

| Artifact | Change |
| --- | --- |
| `docs/prd-clio-on-the-page.md` | **New.** Section 4.3 |
| `docs/epics-clio-on-the-page.md` | **New.** Epic 16 and its eight stories, in Epic 15's format, each naming its repository |
| `docs/architecture-spine.md` | Section 4.4 |
| `docs/architecture.md` | The roadmap list gains Epic 16, block A before phase 5, blocks B and C beside and after it |
| `docs/brief.md` | Section 5 gains a block for Epic 16 between Epic 15 and Fase 5, outside the original seven phases |
| `README.md` | The phases table gains a row for Epic 16; the documents table links the new PRD and epics |
| `_bmad-output/implementation-artifacts/sprint-status.yaml` | Epic 16 and its stories in `backlog`, with the order and blocks in a comment |
| `assistant/prompts/catalog.json` | 16.5: `owl-cycle-5`'s label. 16.8: whisper phrases (Spanish and English, from Nestor) |
| `evals/cases.yaml`, `evals/checks.py` | 16.1, 16.3, 16.7: new cases, `pending`. 16.3: the `offer_memory` deterministic check |
| `blogweb` `/privacy` | 16.2 |
| `blogweb` `docs/design/` | 16.4 |

## 5. Implementation handoff

**Scope: moderate.** It reorganises the backlog and adds an epic, but changes no product goal and no phase.

| Who | Does |
| --- | --- |
| Nestor | Approves this proposal; confirms the GDPR fit before 16.2 and 16.3 deploy; writes the whisper phrases and the memory offer's tone notes in `clio-guide/`; hand-pixels the new sprites before 16.6; reviews the experience document (16.4) |
| Developer (Claude) | Applies the document edits in section 4.6 in this repository on approval; then implements the stories in order, one pull request per repository per story, backend first, as in Epic 15 |

**Order:** 16.1 → 16.2 → 16.3, then phase 5 opens. 16.4 → 16.5 → 16.6 run in `blogweb` beside phase 5. 16.7 after
phase 5's input stages; 16.8 after 16.6.

**Success criteria:**

- Opening the chat shows the conversation and nothing else; "AI" or "IA" is always in the header.
- Without "Remember me", nothing of Clio's stays in `localStorage` after the tab closes.
- No page has two Clio elements, and the owl never covers a clickable element.
- The first owl click never gets an answer that mocks the visitor, in the new cases and in production.
- An `offer_memory` call when memory is on or declined fails the run.
- A visit has at most one unasked message.
- Every existing threshold holds on 16.1's, 16.3's and 16.7's pull requests.
