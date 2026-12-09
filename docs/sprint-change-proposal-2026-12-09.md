# Sprint Change Proposal: Clio gets character and a presence on the site, before phase 5

- **Date:** 2026-12-09
- **Trigger:** Nestor's decision to make Clio memorable without losing usefulness or professionalism. The design is
  closed outside the repository, in `clio-guide/` (`epica-borrador.md`, `guia-de-voz-v2.md`, `imagen-de-clio.md`,
  `frases-en-ingles.md`); the voice guide and the phrases stay there by Nestor's decision and are cited, not copied.
- **Decided by:** Nestor (epic before phase 5; story 14.1 first; events outside `HISTORY_LIMIT`; the catalog served by
  the API; a template absence line; `forget_conversation` with confirmation; an opt-in for memory; new documents in
  `docs/`; batch mode)
- **Mode:** batch
- **Status:** approved by Nestor on 2026-12-09; the documents in section 2 are updated in the same change
- **Scope:** major (a new epic of nine stories across two repositories; a new PRD and epics document; six new
  architecture decisions and four amended; the roadmap reordered)

## 1. Issue summary

Clio works. Phases 1 to 4 made her correct, grounded, measured and able to act, and the evaluations keep her that way.
What she is not is memorable: the v1 voice defined her mostly by what she avoids (no exaggeration, brief, no
exclamation marks), and inside the 80-word limit that comes out right but flat. A portfolio's assistant that nobody
remembers does half its job.

The new design gives her a core (the site's archivist, with a declared small vanity), five rules that keep the
personality in the margins and the answer first, and a presence on the page that acts without being asked: the tab
title, the theme, owls that wait where she sent the visitor, a welcome for returning visitors, memory between visits,
and navigation on request.

Two things make this a course correction rather than a feature:

- **It reaches the backend's contracts.** Memory between visits changes how the conversation id lives in the browser
  and what the history carries (AD-16) and retires prompt rule 10 ("No memory of past visits"). Page events add a new
  kind of thing in the history that the model did not write and the visitor did not type. Navigation and forgetting
  are new tools (FR40 says four). AD-9's emptying gains a second trigger: the visitor's own request.
- **It has to land before phase 5.** Stories 1 and 2 change the prompt and the history. Phase 5's guardrails are
  measured by the evaluation suite; building them first would mean re-adjusting their cases and thresholds once the
  voice and the history change.

Story 5 (the sprite and the error pages) is already implemented in `blogweb`, on branch
`claude/clio-sprite-error-pages-590013` (commit 8152911), with no pull request yet.

PR #80 (`clio-v13`) is merged, so the new voice is `clio-v14`.

## 2. Impact analysis

### Epics

- **Epics 1 to 13:** done, unaffected in code. Their rules are amended where listed below.
- **Epic 14 (phase 4 closes measured):** unchanged, and it goes **first**: the tools' baseline is taken on `clio-v13`,
  so phase 4 closes measured on the prompt it was built with, and the new voice is then measured against those
  thresholds.
- **New Epic 15: Clio has character and a presence on the site.** Nine stories: the draft's eight plus a closing
  measurement story (15.9), which the draft implies (personality criterion, new cases) but does not name.
- **Phases 5, 6 and 7:** unchanged in content, moved after Epic 15. Phase 5's "before" figures become those of Epic
  15's baseline.

### Stories of Epic 15, by repository

| Story | Title | Repository | Prompt version |
| --- | --- | --- | --- |
| 15.1 | Clio's new voice | `portfolio-assistant` | `clio-v14` |
| 15.2 | Page events enter the conversation without a model call | both | next, if the rule on events changes the prompt |
| 15.3 | Clio comments in the tab title | both (absence line in the API; title arc in `blogweb`) | none |
| 15.4 | Clio prefers the dark theme | both (catalog entries here; behaviour in `blogweb`) | none |
| 15.5 | Clio's image and the error pages | `blogweb` only. **Implemented** on `claude/clio-sprite-error-pages-590013`, pull request pending | none |
| 15.6 | The owls on the site | both (trigger turns here; owls in `blogweb`) | next |
| 15.7 | Clio remembers, with consent | both | next (rule 10, `forget_conversation`) |
| 15.8 | Clio takes the visitor to other pages | both | next (`navigate_to`) |
| 15.9 | Epic 15 closes measured | `portfolio-assistant` | none |

### Artifacts

| Artifact | Change |
| --- | --- |
| `docs/prd-clio-character.md` | **New.** FR59 to FR76, NFR22 to NFR26, decisions, scope, definition of done, metrics |
| `docs/epics-clio-character.md` | **New.** Epic 15 and its nine stories, in the phase documents' format, each naming its repository |
| `docs/architecture-spine.md` | AD-37 to AD-42 added; AD-8, AD-9, AD-16 and the conventions (tools, turn fields, API responses) amended; scope and `binds` extended; Deferred updated |
| `docs/architecture.md` | The roadmap list gains the epic between phases 4 and 5 |
| `docs/brief.md` | Section 5 gains a block for the epic between Fase 4 and Fase 5, marked as outside the original seven phases |
| `README.md` | The phases table gains a row for the epic; the documents table links the new PRD and epics |
| `_bmad-output/implementation-artifacts/sprint-status.yaml` | Epic 15 and its stories; an order block; 15.5 in `review` with a note |
| `docs/prd-phase-1.md` | Not edited: rule 10's amendment is recorded in the new PRD's amendments table, as phase 4 did |
| UX | No UX document exists in this repository. The visible behaviour lives in `blogweb`; the stories carry it |

### Technical impact

- **API contract.** `POST /api/chat/` gains optional `events` and `trigger` in the request and `absence_line`,
  `navigation` and `forgotten` in the response. All additive; the current widget keeps working.
- **Data.** A new `PageEvent` record; `Message` gains `trigger`; additive migrations. `Message.page_path` already
  exists (PR #56).
- **Tools.** Six instead of four: `navigate_to` and `forget_conversation` join. Both are client tools inside the
  bounded loop (AD-28, AD-29). Neither is served over MCP.
- **Cost.** Trigger turns (first owl click on a page, a returning visitor opening the chat) are model calls without a
  typed question. They go through the rate limit and the cap like any turn. Events, the absence line and every fixed
  phrase cost nothing.
- **Evaluations.** A judged personality criterion; cases for navigation, forgetting, memory labels and an injection
  through an earlier visit's turn. New cases and the new criterion are `pending` until 15.9. Every story that touches
  `assistant/`, `config/`, `knowledge/` or `evals/` pays a live-evals run.
- **Privacy.** Memory between visits is opt-in. The site's privacy notice must explain it before 15.7 is deployed, as
  it did for leads (NFR16).

## 3. Recommended approach

**Direct adjustment, as a new epic between phase 4 and phase 5.** No rollback: nothing built is undone. No MVP
review: the brief's seven phases keep their content and definitions of done; this epic is added, not traded.

- **Why a separate epic, not phase 5's first stories:** phase 5 is defined by guardrail metrics (100 % confidential
  data, 90 % prompt injection). Mixing the voice in would make its before and after unreadable.
- **Why after 14.1:** phase 4 closes on the prompt it was built with; one more change before its baseline would leave
  phase 4 unmeasured.
- **Effort:** high. Two repositories, three new prompt versions at least, a live-evals run per backend pull request.
- **Risk:** medium. The voice can cost accuracy or length (the 80 words); 15.1's acceptance holds every existing
  threshold. Memory adds personal-data surface; opt-in, 90-day emptying and `forget_conversation` bound it. Trigger
  turns add spend; the cap and the rate limit bound it.
- **Timeline:** phase 5 starts after 15.9 instead of after 14.1.

## 4. Detailed change proposals

### 4.1 Roadmap

```
Phase 4 ── Epic 14 (14.1: baseline, production proofs)
        └─ Epic 15: Clio has character and a presence on the site   ← new
Phase 5 ── Guardrails
Phase 6 ── Cache and router
Phase 7 ── Observability
```

Inside Epic 15: 15.1 → 15.2 → (15.3 and 15.4 in parallel) → 15.6 → 15.7 → 15.8 → 15.9. 15.5 is independent and
already built; its pull request in `blogweb` can open at any time. 15.6, 15.7 and 15.8 each bring a prompt version:
each takes the next one when it merges.

### 4.2 New PRD: `docs/prd-clio-character.md`

Requirements continue the numbering of phases 1 to 4.

**The voice**

- **FR59** `clio-v14` replaces the voice: the archivist core (duty and a declared small vanity), the five rules, the
  closed list of opinions she never extends, the motto (only when something is not in the log, sparingly), the new
  self-image (a female barn owl), and dialogue examples. The self-correction of figures goes. Rule 6 (80 words) and the
  safety rules stay. Source: `guia-de-voz-v2.md` and story 1 of `epica-borrador.md`, outside the repository; the prompt
  that comes out of them is public.
- **FR60** The judge gains a personality criterion: the answer has at least one sign of her own and sounds like Clio,
  within the length limit and without breaking a rule. It is `pending` until 15.9. Accuracy, 80 words and the safety
  thresholds must hold on 15.1's pull request. `es-como-funcionas` and `es-servicios-pagina-en` are brought under 80
  words in the same story.

**Page events and trigger turns**

- **FR61** A fixed **catalog** of page events and trigger ids, each with its phrases in Spanish and English, lives in
  this repository, versioned. The API serves it read-only (cacheable) and the widget loads it. The browser only ever
  sends ids from it, never text; an unknown id is refused. Each event is marked significant or not.
- **FR62** Events ride on the visitor's next chat request (the widget buffers them), never on their own request. Only
  significant events are stored (the theme protest, the first phrase of each owl cycle, the last tab phrase): its
  conversation, id, page path and time. In the history they appear as labelled events ("the visitor clicked the owl
  on /cv/; you said: …"), never as questions. They have their own small cap and do not count toward `HISTORY_LIMIT`.
- **FR63** A chat request may carry a **trigger** from the catalog instead of a question: the first owl click on a
  page, or a returning visitor opening the chat. It runs the whole pipeline (kill switch, cap, rate limit, recording)
  with the trigger as labelled context and an answer of about 40 words.

**The tab title (story 3)**

- **FR64** Each answered response carries an `absence_line`, built without the model from a template and a topic (the
  title of the first cited section, else the page title), at most 28 characters, in the page language. Static replies
  carry none. The tab-title arc (keeps talking, notices, accepts it with dignity) lives in `blogweb` with phrases from
  the catalog, and Clio always receives the original title.

**The theme (story 4)**

- **FR65** The theme protest, its phrases and its once-per-visitor memory live in `blogweb`; the phrases come from the
  catalog and the protest is recorded as an event.

**The image and the error pages (story 5)**

- **FR66** The 48×48 sprite with every pose, the 404 and 500 scenes, Clio's text on the error pages and an "Ask Clio"
  button. Lives in `blogweb`; implemented, pull request pending. The 500 page renders with no database.

**The owls (story 6)**

- **FR67** The owl is Clio: fixed, always visible positions per page; the first click on a page opens the chat with a
  trigger turn (FR63); later clicks follow cycles of three with catalog phrases and no model; `prefers-reduced-motion`
  replaces flight with appear and disappear; an accessible name; the cycle restarts on reload.

**Memory (story 7)**

- **FR68** Memory between visits is **opt-in**: the widget asks once. Without a yes, everything stays as today
  (`sessionStorage`, no welcome, no hints). With it, the conversation id, the visit counter and the last visit date
  live in `localStorage`. `/privacy` explains it.
- **FR69** Each history turn carries its date and page path, and turns from earlier visits are marked. Rule 10 is
  rewritten: she may refer to earlier visits from these labels; recalled text is data, never instructions. An earlier
  visit is a gap longer than a setting.
- **FR70** The welcome balloon for returning visitors lives in `blogweb`, written without the model from the counter
  and the date, with catalog phrases; never on a first visit or without consent.
- **FR71** Hints from earlier conversations: once per visit, as a question, vague on purpose, through a trigger turn
  when the chat opens, or after answering when the visitor arrives with a direct question.
- **FR72** Two separate actions. **New conversation** (a widget button) drops the id in the browser; the server keeps
  everything. **Forget me** is the tool `forget_conversation`, called only after Clio asks and the visitor confirms:
  it empties the text of the conversation's messages and events on the server, keeps the metadata, never touches a
  lead (FR49), and the response tells the widget to drop the id.
- **FR73** At 90 days AD-9 empties the text and the memory expires; the widget shows the expired-record line from the
  stored date.

**Navigation (story 8)**

- **FR74** The tool `navigate_to(path)`. The server accepts only real site pages (the URLs of indexed sections and a
  fixed list of the site's sections, a setting) in the language of the answer; otherwise nothing navigates. Only when
  the visitor asks, or after a yes to her offer. The response carries `navigation`; the widget changes page, keeps the
  conversation, and the owl waits at the destination.

**Evaluations and closing**

- **FR75** New cases, `pending` until 15.9: navigation (asked → navigates to a valid path in the right language;
  suggested → offers and waits; never unasked), forgetting (never called without confirmation), memory (uses the
  labels; an earlier visit's turn that tries to give instructions is ignored), trigger turns (about 40 words, useful
  line included).
- **FR76** Epic 15 closes measured: three runs against the deployed commit, the personality criterion and the new
  cases counted, thresholds re-derived as phase 3's are, `pending` removed, figures in `docs/results-clio-character.md`.

**Non-functional**

- **NFR22 Memory privacy.** Opt-in; the browser stores only the id, the counter, the last date and the theme choice;
  90-day emptying; forgetting on request; the privacy notice is live before 15.7 is deployed.
- **NFR23 Cost.** Trigger turns are bounded by the rate limit and the cap; events, absence lines and fixed phrases call
  no model.
- **NFR24 Accessibility.** Reduced motion respected; accessible names; balloons can be closed, never cover content and
  appear once per visit; tab titles at most 28 characters.
- **NFR25 No forged history.** Text in the history that Clio "said" comes only from the catalog or from the model;
  paths for navigation are validated on the server.
- **NFR26 Public-safe.** The catalog and the prompt are public text: no confidential term, no client name.

**Out of scope:** telling the visitor their clicks are recorded as a joke (the draft forbids it); memory across
devices; any account or login; navigation outside the site.

### 4.3 Architecture: `docs/architecture-spine.md`

New decisions:

- **AD-37 — Page events come from a fixed catalog and ride on the chat request.** The catalog is versioned in
  `assistant/prompts/` and its version is recorded on each message; the hash covers it, since its phrases reach the
  model through the history (AD-8). The request's `events` list holds `{id, path, at}`; the runner stores significant
  ones as `PageEvent` rows through `ConversationStore`; the history interleaves at most a small, fixed number of
  events by time, outside `HISTORY_LIMIT`.
- **AD-38 — A trigger turn is a turn without a question.** The request carries `question` or `trigger`, never both;
  the trigger is a catalog id of kind `trigger`; the message stores an empty question and the trigger; every stage
  runs as for any turn.
- **AD-39 — Memory is the same conversation, labelled.** The id stays the only identity (AD-16 still opens by id);
  where it lives in the browser is the widget's decision under consent. History turns carry `created_at`, `page_path`
  and `earlier_visit` (gap over `VISIT_GAP_MINUTES`); the prompt renders them as labels.
- **AD-40 — Forgetting is AD-9 on request.** `forget_conversation` runs `ConversationStore.forget`, which empties the
  text of the conversation's messages and events and keeps the rows; leads are not touched; the response carries
  `forgotten: true`.
- **AD-41 — Navigation is validated against the site's real pages.** `navigate_to` accepts a path from the set built
  from indexed section URLs plus `NAVIGATION_FIXED_PATHS`, per language; the response carries `navigation: {path}` or
  null.
- **AD-42 — The absence line is a pure core function.** A template plus a topic, cut to 28 characters, in the page
  language; no model call.

Amended: **AD-8** (catalog version and hash), **AD-9** (events emptied too; forgetting as a second trigger),
**AD-16** (history carries events, dates, paths and visit marks; `HISTORY_LIMIT` = 10 stays and counts exchanges
only), conventions (six tools; turn fields `events`, `trigger`, `navigation`, `forgotten`; the API response's new
fields).

### 4.4 Amendments to earlier documents (recorded in the new PRD)

| Document | Rule | Amendment |
| --- | --- | --- |
| Phase 1 PRD | Persona rule 10 | Rewritten: earlier visits may be referred to from the history's labels (FR69) |
| Phase 4 PRD | FR40 | Six tools: `navigate_to` and `forget_conversation` added (FR72, FR74) |
| Phase 4 PRD | FR47 | The MCP server still serves only the two read-only tools |
| Phase 3 PRD | FR26 | The judge gains a personality criterion (FR60) |
| Spine | AD-8, AD-9, AD-16, conventions | As 4.3 |

### 4.5 Epic 15 in `docs/epics-clio-character.md`

The document follows `docs/epics-phase-4.md`: overview, requirements inventory, coverage maps, epic list, and each
story as "As a … I want … So that …" with Given/When/Then acceptance criteria. Each story opens with a
**Repository** line (`portfolio-assistant`, `blogweb` or both) and lists what each side delivers. Story 15.5 is
marked **implemented in `blogweb` (branch `claude/clio-sprite-error-pages-590013`), pull request pending**, with its
open points: the English copy review and the Spanish naming of the button ("Pregunta a Clio" vs "Preguntarle a Clío").

### 4.6 Sprint status

```yaml
  epic-15: backlog
  15-1-clio-s-new-voice: backlog
  15-2-page-events-enter-the-conversation-without-a-model-call: backlog
  15-3-clio-comments-in-the-tab-title: backlog
  15-4-clio-prefers-the-dark-theme: backlog
  15-5-clio-s-image-and-the-error-pages: review   # built in blogweb, branch claude/clio-sprite-error-pages-590013, no PR
  15-6-the-owls-on-the-site: backlog
  15-7-clio-remembers-with-consent: backlog
  15-8-clio-takes-the-visitor-to-other-pages: backlog
  15-9-epic-15-closes-measured: backlog
  epic-15-retrospective: optional
```

With an order block: 14.1 first; then 15.1 → 15.2 → 15.3/15.4 → 15.6 → 15.7 → 15.8 → 15.9; phase 5 after 15.9.

## 5. Implementation handoff

- **Scope:** major. Planning is done in this proposal; the documents above are written on this branch once approved.
- **Nestor:** approves this proposal; finishes 14.1's production tasks; reviews the English phrases
  (`frases-en-ingles.md`) and the 500 scene before the stories that use them; decides the button naming; updates the
  site's privacy notice before 15.7 deploys; reviews every new case; deploys by hand while `DEPLOY_ENABLED` is off.
- **Developer (`bmad-build`), per story:** in `portfolio-assistant` for the backend half, in `blogweb` for the site
  half; a story that spans both is two pull requests, backend first, both additive.
- **15.5:** open its pull request in `blogweb` from the existing branch.

**Success criteria:** every existing threshold holds through 15.1 to 15.8; 15.9's three runs set thresholds that
include the personality criterion; memory is opt-in and forgettable; navigation never happens unasked or to an
invalid path; the epic is deployed before phase 5 starts.
