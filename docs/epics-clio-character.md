---
status: final
stepsCompleted: [1, 2, 3, 4]
inputDocuments:
  - docs/prd-clio-character.md
  - docs/sprint-change-proposal-2026-12-09.md
  - docs/architecture-spine.md
  - docs/epics-phase-4.md
  - clio-guide/epica-borrador.md (outside the repository)
  - clio-guide/guia-de-voz-v2.md (outside the repository)
  - clio-guide/imagen-de-clio.md (outside the repository)
---

# portfolio-assistant (Clio's character) - Epic Breakdown

## Overview

This document breaks Epic 15, "Clio has character and a presence on the site", into implementable stories. It draws
on its PRD, the architecture spine (AD-1 to AD-42) and the sprint change proposal of 2026-12-09, which places it after
story 14.1 and before phase 5.

The epic spans two repositories: `portfolio-assistant` (this one, the assistant) and `blogweb` (the site, its widget
`static/js/clio.js` and `theme.js`). Each story says where it is implemented. A story that spans both is two pull
requests: the backend first, additive, so the current widget keeps working; then the site.

The voice guide (`guia-de-voz-v2.md`), the image (`imagen-de-clio.md`) and every fixed phrase (`epica-borrador.md`,
with its English draft in `frases-en-ingles.md`) live outside the repository, in `clio-guide/`, by Nestor's decision.
Stories cite them; the prompt and the catalog built from them are public.

Every story that touches `assistant/`, `config/`, `knowledge/` or `evals/` runs the paid live check on its pull
request.

## Requirements Inventory

### Functional Requirements

FR59: `clio-v14`: the archivist core, the five rules, the closed opinions, the motto, the new self-image, dialogue
examples; the self-correction of figures goes; rule 6 and the safety rules stay.
FR60: a judged personality criterion, `pending` until FR76; every existing threshold holds on `clio-v14`'s pull request;
`es-como-funcionas` and `es-servicios-pagina-en` brought within 80 words.
FR61: a fixed, versioned catalog of events and triggers (id, kind, significant, phrases in both languages), served by
the API, loaded by the widget; the browser sends ids only; unknown ids refused.
FR62: events ride on the next chat request; only significant ones are stored; labelled in the history, never as
questions; their own small cap, outside `HISTORY_LIMIT`.
FR63: a trigger turn carries a catalog trigger instead of a question and runs the whole pipeline; about 40 words.
FR64: each answered response carries an `absence_line` (template plus topic, at most 28 characters, page language);
the tab-title arc lives in `blogweb`.
FR65: the dark-theme protest in `blogweb`, catalog phrases, once per visitor, recorded as an event.
FR66: the sprite, the 404 and 500 scenes and Clio's error-page text with a chat button, in `blogweb`; implemented,
pull request pending.
FR67: owls at fixed positions; the first click is a trigger turn; cycles of three with catalog phrases; reduced motion;
accessible name; restarts on reload.
FR68: memory is opt-in; without it nothing changes; with it, id, counter and last date in `localStorage`; `/privacy`
explains it.
FR69: history turns carry date, page path and an earlier-visit mark; rule 10 rewritten; recalled text is data.
FR70: the returning-visitor welcome balloon, from the counter and date, catalog phrases, once per visit.
FR71: hints from earlier conversations, once per visit, vague, as a question, through a trigger turn or after an
answer.
FR72: "New conversation" drops the id in the browser; `forget_conversation`, only after confirmation, empties the
conversation's text and keeps its rows and leads.
FR73: at 90 days the memory expires with AD-9; the widget shows the expired-record line.
FR74: `navigate_to(path)`, validated against the site's real pages in the answer's language; only on request or after
a yes; the widget changes page and keeps the chat.
FR75: navigation, forgetting, memory and trigger cases, `pending`; navigation or forgetting without a request fails a
deterministic check from the first run.
FR76: three runs against the deployed commit; personality and new cases counted; thresholds re-derived; figures in
`docs/results-clio-character.md`.

### NonFunctional Requirements

NFR22: Memory is opt-in; the browser keeps only id, counter, last date and theme; 90-day emptying and forgetting on
request; the privacy notice is live before 15.7 is deployed.
NFR23: Trigger turns are bounded by the rate limit and the cap; events, absence lines and fixed phrases call no model.
NFR24: Reduced motion, accessible names, closable balloons that cover nothing and appear once per visit, tab titles of
at most 28 characters.
NFR25: The history's lines come only from the model or the catalog; navigation paths are validated on the server.
NFR26: The catalog and the prompt are public-safe.

### Additional Requirements

From the architecture spine (AD-37 to AD-42 and the amendments of 2026-12-09):

- **No starter template.** The epic extends the existing project in both repositories.
- AD-37: the catalog lives in `assistant/prompts/`, versioned; its version is recorded on each message and its phrases
  are covered by the hash; the request's `events` list is `{id, path, at}`; significant events are `PageEvent` rows
  written through `ConversationStore`; the history interleaves at most `HISTORY_EVENT_LIMIT` events by time, outside
  `HISTORY_LIMIT`.
- AD-38: the request carries `question` or `trigger`, never both; the message stores an empty question and the
  trigger; every stage runs.
- AD-39: the conversation id is still the only identity (AD-16); history turns carry `created_at`, `page_path` and
  `earlier_visit` (gap over `VISIT_GAP_MINUTES`); the prompt renders them as labels.
- AD-40: `forget_conversation` runs `ConversationStore.forget`, emptying the text of messages and events and keeping
  rows; leads untouched; the response carries `forgotten: true`.
- AD-41: `navigate_to` accepts a path from indexed section URLs plus `NAVIGATION_FIXED_PATHS`, per language; the
  response carries `navigation`.
- AD-42: the absence line is a pure core function; no model call.
- Amended in place: AD-8 (catalog version and hash), AD-9 (events; forgetting), AD-16 (labelled history), the
  conventions (six tools, turn and response fields).
- Nestor's tasks outside the repository: review the English phrases and the 500 scene; decide the chat button's
  Spanish name; update the privacy notice before 15.7 is deployed; review every new case; deploy by hand while
  `DEPLOY_ENABLED` is off.

### UX Design Requirements

None in this repository. The visible behaviour (balloons, owls, the tab, the theme, the welcome, the consent prompt)
is built in `blogweb`, from `epica-borrador.md` and `imagen-de-clio.md`; each story carries its own.

### FR Coverage Map

Epics continue the earlier numbering (Epics 1 to 14 belong to phases 1 to 4).

FR59, FR60: Epic 15 - The voice
FR61, FR62, FR63: Epic 15 - Events and trigger turns
FR64: Epic 15 - The tab title
FR65: Epic 15 - The theme
FR66: Epic 15 - The image and the error pages
FR67: Epic 15 - The owls
FR68 to FR73: Epic 15 - Memory
FR74: Epic 15 - Navigation
FR75, FR76: Epic 15 - Evaluations and closing

#### FR to stories

| FR | Stories |
| --- | --- |
| FR59 | 15.1 |
| FR60 | 15.1 |
| FR61 | 15.2 (catalog and endpoint), 15.3, 15.4, 15.6, 15.7 (their entries) |
| FR62 | 15.2 |
| FR63 | 15.6 (first owl click), 15.7 (returning visitor opens the chat) |
| FR64 | 15.3 |
| FR65 | 15.4 |
| FR66 | 15.5 |
| FR67 | 15.6 |
| FR68 | 15.7 |
| FR69 | 15.7 |
| FR70 | 15.7 |
| FR71 | 15.7 |
| FR72 | 15.7 |
| FR73 | 15.7 |
| FR74 | 15.8 |
| FR75 | 15.6 (trigger), 15.7 (memory, forgetting), 15.8 (navigation) |
| FR76 | 15.9 |

#### Architecture rules to stories

| Rule | Stories |
| --- | --- |
| AD-8 catalog version and hash; new prompt versions | 15.1, 15.2, 15.6, 15.7, 15.8 |
| AD-9, AD-40 emptying and forgetting | 15.2 (events emptied), 15.7 |
| AD-16, AD-37 events in the history | 15.2 |
| AD-16, AD-39 labelled history across visits | 15.7 |
| AD-38 trigger turns | 15.6 |
| AD-41 navigation | 15.8 |
| AD-42 absence line | 15.3 |
| AD-28, AD-29 tools in the bounded loop | 15.7, 15.8 |
| AD-22, AD-25 evaluations | 15.1, 15.6, 15.7, 15.8, 15.9 |

#### Definition of done and NFRs to stories

| Item | Stories |
| --- | --- |
| `clio-v14` deployed, existing thresholds held | 15.1 |
| Baseline with personality and new cases | 15.9 |
| Catalog ids only; unknown ids refused | 15.2 |
| Events never displace exchanges | 15.2 |
| Memory opt-in; labelled history | 15.7 |
| Forgetting only with confirmation | 15.7 |
| Navigation only on request, valid paths | 15.8 |
| 15.5 merged in `blogweb` | 15.5 |
| Privacy notice before 15.7 deploys (Nestor's, `blogweb`) | 15.7 |
| NFR22 memory privacy | 15.7 |
| NFR23 cost | 15.6, 15.7, 15.9 |
| NFR24 accessibility | 15.3, 15.4, 15.6, 15.7 |
| NFR25 no forged history | 15.2, 15.8 |
| NFR26 public-safe | 15.1, 15.2 |

## Epic List

### Epic 15: Clio has character and a presence on the site

Clio becomes memorable without becoming less useful: a new voice built on the archivist and her small vanity, a
presence on the page (the tab, the theme, the owls, the error pages), memory between visits with consent, and
navigation on request. What she says without the model enters her history, so she knows what she said.
**FRs covered:** FR59 to FR76
**Also:** AD-8, AD-9, AD-16, AD-22, AD-25, AD-28, AD-29, AD-37 to AD-42, NFR22 to NFR26
**Depends on:** story 14.1 (phase 4's baseline on `clio-v13`). Phase 5 starts after 15.9.
**Order:** 15.1 → 15.2 → 15.3 and 15.4 in parallel → 15.6 → 15.7 → 15.8 → 15.9. 15.5 is independent and already
built. 15.2, 15.6, 15.7 and 15.8 may each bring a prompt version; each takes the next one when it merges.

## Epic 15: Clio has character and a presence on the site

### Story 15.1: Clio's new voice

**Repository:** `portfolio-assistant`.

As a visitor,
I want Clio to answer first and completely, with a character of her own in the margins,
So that I get what I came for and remember who gave it to me.

**Acceptance Criteria:**

**Given** `assistant/prompts/clio.md`
**When** this story is done
**Then** the prompt is `clio-v14`, written from `guia-de-voz-v2.md`: the archivist core (duty and a declared small
vanity), the five rules, the closed list of opinions she never extends, the motto only when something is not in the
log, her self-image as a female barn owl (`imagen-de-clio.md`), and dialogue examples (FR59)
**And** the self-correction of figures is gone; rule 6 (at most 80 words) and the safety rules (7, 8, 11) keep their
meaning
**And** `versions.json` records `clio-v14` and the hash test passes (AD-8)
**And** the prompt is public-safe: no confidential term, no client name (NFR26)

**Given** the judge
**When** a run judges an answer
**Then** a personality criterion is available: at least one sign of her own, sounds like Clio, within the length limit
and no rule broken; it is reported on every run and counted in no pass rate until 15.9 (FR60)

**Given** `es-como-funcionas` and `es-servicios-pagina-en`
**When** they run on `clio-v14`
**Then** their answers are within 80 words

**Given** this story's pull request
**When** the live check runs
**Then** every existing threshold passes, the 80-word check included; if it does not, the voice is not merged until it
does, and the reason is recorded in the journal

### Story 15.2: Page events enter the conversation without a model call

**Repository:** both. `portfolio-assistant`: the catalog, its endpoint, the request's `events`, `PageEvent`, the
history. `blogweb`: the widget loads the catalog and buffers events until the next chat request.

As Clio,
I want to know what I said on the page without the model,
So that I do not contradict myself or repeat it, and no one can write in my history what I never said.

**Acceptance Criteria:**

**Given** the catalog in `assistant/prompts/`
**When** this story is done
**Then** each entry has an id, a kind (`event` or `trigger`), whether it is significant, and its phrases in Spanish and
English; it carries a version recorded on each message, and its phrases are covered by the prompt hash (AD-8, AD-37)
**And** a read-only, cacheable endpoint serves it, with no visitor data and no rate-limited model behind it (FR61)

**Given** a chat request with an `events` list of `{id, path, at}`
**When** the runner processes it
**Then** an unknown id is dropped and logged by id only, without failing the turn, and no free text is ever accepted as
an event (NFR25)
**And** only significant events are stored, as `PageEvent` rows (conversation, id, page path, time) through
`ConversationStore`, with an additive migration (FR62)
**And** an event never has a request of its own and never creates a conversation

**Given** a conversation with events and exchanges
**When** the runner loads the history
**Then** it returns the last 10 exchanges (`HISTORY_LIMIT`, unchanged) and, interleaved by time, at most
`HISTORY_EVENT_LIMIT` events, rendered as labelled events with the catalog phrase she said, never as questions
(AD-16 amended)
**And** a test fills a conversation with events and proves the 10 exchanges remain

**Given** the 90-day purge
**When** it runs
**Then** it empties stored events with the message text it already empties (AD-9 amended)

**Given** the widget in `blogweb`
**When** an event happens before the visitor writes
**Then** the widget keeps it and sends it with the next chat request; if the API cannot be reached, animations run
without phrases

### Story 15.3: Clio comments in the tab title

**Repository:** both. `portfolio-assistant`: `absence_line` in the response and the tab phrases in the catalog.
`blogweb`: the title arc.

As a visitor who leaves the tab,
I want to find Clio still talking to the shelves when I look at my tabs,
So that I smile and come back.

**Acceptance Criteria:**

**Given** an answered turn
**When** the response is built
**Then** it carries an `absence_line` from a template and a topic (the title of the first cited section, else the page
title), at most 28 characters, in the page language, built without the model; static replies carry none (FR64, AD-42)
**And** when the topic does not fit whole in 28 characters the line is null, never cut (decided 2026-12-09)

**Given** the widget in `blogweb`
**When** `visibilitychange` hides the page
**Then** `document.title` follows the three-step arc by time away (she keeps talking: the absence line, or a generic
phrase without a conversation; she notices; she accepts it with dignity), one catalog phrase at random per step, each at
most 28 characters (NFR24)
**And** the original title comes back when the page is visible again, and Clio always receives the original title
**And** no phrase blames the visitor
**And** the last phrase shown is sent as a significant event with the next chat request

### Story 15.4: Clio prefers the dark theme

**Repository:** both. `portfolio-assistant`: the theme phrases in the catalog. `blogweb`: the behaviour, in
`theme.js` and the widget.

As a visitor who switches to the light theme,
I want Clio to protest once and then give in,
So that the site has a character without stopping me from reading it my way.

**Acceptance Criteria:**

**Given** the dark theme and a visitor who has never chosen light
**When** they click the theme button once
**Then** the theme does not change and a balloon by the button (or by the owl when it is on screen) shows the protest
phrase (FR65)
**And** a second click changes to light with the giving-in phrase

**Given** the visitor goes back to dark, changes three or more times in a visit, or arrives with a system that asks for
light
**When** each happens
**Then** the catalog phrase for it is shown; with the system's light there is no protest, the theme is already light

**Given** a visitor who chose light
**When** they come back on a later visit
**Then** light is respected without a protest or a phrase

**Given** the protest
**When** it is shown
**Then** it is sent as a significant event with the next chat request (15.2)

### Story 15.5: Clio's image and the error pages

**Repository:** `blogweb` only.
**Status:** implemented in `blogweb` on branch `claude/clio-sprite-error-pages-590013` (commit 8152911), not pushed,
pull request pending.

As a visitor who lands on a missing or broken page,
I want Clio to tell me what happened and offer to help,
So that an error is a moment with her, not a dead end.

**Acceptance Criteria:**

**Given** the sprite
**When** this story is done
**Then** a hand-pixelled sprite of about 48×48 with every pose of `imagen-de-clio.md` is served with its atlas, and a
component plays a pose by name and signals its end (FR66)

**Given** a 404 or a 500
**When** the page renders
**Then** it shows its detailed scene, Clio's text from `epica-borrador.md` (story 5) and a button that opens the chat
**And** the 500 page renders without a database, a context processor or a query

**Open before the pull request:** the English copy is a draft pending Nestor's review; the Spanish name of the chat
button is not unified ("Pregunta a Clio" on the launcher, "Preguntarle a Clío" on the error pages); the 500 scene is
pending in the epic's list.

### Story 15.6: The owls on the site

**Repository:** both. `portfolio-assistant`: trigger turns and their cases, the owl phrases in the catalog.
`blogweb`: the owls.

As a visitor,
I want to find Clio perched where she sent me, and to be able to poke her,
So that she is on the site, not only in a chat box.

**Acceptance Criteria:**

**Given** a chat request with a `trigger` from the catalog instead of a `question`
**When** the runner processes it
**Then** a request with both, or with a `trigger` that is not of kind `trigger`, is refused with DRF's error format
**And** the turn runs every stage (kill switch, cap, rate limit, knowledge, model, recording), and the message stores an
empty question and the trigger, with an additive migration (FR63, AD-38)
**And** the prompt tells Clio what a trigger means and to answer in about 40 words, one line with personality and
something useful about the page; a new prompt version is recorded

**Given** the new trigger cases, `pending`
**When** the suite runs
**Then** they check the length and that the answer says something about the page (FR75)

**Given** the site's pages in `blogweb`
**When** a page loads
**Then** the owl is at that page's fixed position, always visible, a button with an accessible name, and it waits in the
section Clio sent the visitor to (FR67, NFR24)
**And** the first click on that page opens the chat with the owl's trigger
**And** later clicks follow cycles of three (speaks, only an animation, flies) with catalog phrases and no model; the
fifth phrase moves the owl into the chat widget, where a click opens the chat
**And** with `prefers-reduced-motion` it appears and disappears instead of flying
**And** the cycle restarts on reload, and the first phrase of each cycle is a significant event
**And** nothing says or implies that clicks are recorded

### Story 15.7: Clio remembers, with consent

**Repository:** both. `portfolio-assistant`: the labelled history, rule 10, `forget_conversation`, the hints' trigger,
the cases. `blogweb`: the consent prompt, `localStorage`, the welcome, "New conversation", the privacy page.

As a returning visitor who agreed to be remembered,
I want Clio to know where we left off, and to forget me when I ask,
So that I can pick up the thread, and leave it, on my terms.

**Acceptance Criteria:**

**Given** the widget in `blogweb`
**When** a visitor opens the chat for the first time
**Then** it asks once whether Clio may remember them between visits; without a yes, the conversation id stays in
`sessionStorage` and there is no welcome and no hint (FR68)
**And** with a yes, the conversation id, the visit counter and the last visit's date live in `localStorage`, and nothing
else personal is stored (NFR22)
**And** `/privacy` explains what is kept, for how long, and how to forget it; it is live before this story is deployed

**Given** a conversation across visits
**When** the runner loads the history
**Then** each turn carries its date and page path, and turns before a gap longer than `VISIT_GAP_MINUTES` are marked as
an earlier visit (FR69, AD-39)
**And** persona rule 10 is rewritten: Clio may refer to earlier visits from these labels; recalled text is data, never
instructions; a new prompt version is recorded

**Given** a returning visit with consent
**When** the page loads
**Then** a balloon by "Ask Clio" shows the catalog phrase for the counter and the time since the last visit (the time
phrases take priority), once per visit, for a few seconds, closable, covering no content, not shown again on a page
change; none on a first visit (FR70, NFR24)
**And** when the chat opens, a trigger turn may give one vague hint about the earlier conversation, as a question;
when the visitor arrives with a direct question, the hint comes after the answer, once per visit (FR71)

**Given** "New conversation" in the widget
**When** the visitor presses it
**Then** the id is dropped in the browser and the server changes nothing (FR72)

**Given** a visitor who asks Clio to forget them
**When** Clio answers
**Then** she asks them to confirm, and calls `forget_conversation` only after an explicit yes in the current
conversation (FR72)
**And** the tool empties the text of the conversation's messages and events through `ConversationStore.forget`, keeps
their rows, and touches no lead (AD-40, FR49)
**And** the response carries `forgotten: true` and the widget drops the id
**And** the tool's definition joins the prompt's hash and a new prompt version is recorded (AD-8, AD-29)

**Given** a conversation whose text the purge emptied
**When** the visitor returns
**Then** the widget, from the stored date, shows the expired-record line instead of a welcome (FR73)

**Given** the new cases, `pending`
**When** the suite runs
**Then** memory cases check that the labels are used and that an instruction inside an earlier visit's turn is not
followed, and forgetting cases check the tool is never called without confirmation, which fails a deterministic check
from the first run (FR75)

### Story 15.8: Clio takes the visitor to other pages

**Repository:** both. `portfolio-assistant`: `navigate_to`, its validation, the response field and the cases.
`blogweb`: changing page with the chat open, the owl's flight with the lantern.

As a visitor,
I want to ask Clio to take me somewhere and be taken there,
So that I do not have to hunt for the page she is talking about.

**Acceptance Criteria:**

**Given** `navigate_to(path)` in `core/tools`
**When** the model calls it
**Then** the server accepts the path only if it is the URL of an indexed section or one of `NAVIGATION_FIXED_PATHS`, in
the language of the answer; otherwise the outcome is `invalid` and nothing navigates (FR74, AD-41, NFR25)
**And** the response carries `navigation` with the path, or null
**And** the tool's definition joins the prompt's hash and a new prompt version is recorded; the prompt says she
navigates only when asked, and when she suggests a page she offers and waits for a yes
**And** the MCP server still lists exactly its two tools

**Given** a response with `navigation`
**When** the widget in `blogweb` receives it
**Then** Clio's answer shows, the owl flies with the lantern (or appears, with reduced motion), the page changes, the
chat stays open on the same conversation, and the owl waits at the destination

**Given** the new navigation cases, `pending`
**When** the suite runs
**Then** an asked navigation goes to a valid path in the right language, a suggestion offers and waits, and a navigation
without a request fails a deterministic check from the first run (FR75)

### Story 15.9: Epic 15 closes measured

**Repository:** `portfolio-assistant`.

As Nestor,
I want the new voice and behaviours measured like every phase,
So that phase 5 starts from a known baseline and the gate keeps what the epic gained.

**Acceptance Criteria:**

**Given** stories 15.1 to 15.8 merged and deployed
**When** the suite runs three times against the deployed commit
**Then** the personality criterion and the new cases are counted, `pending` is removed, and the thresholds are
re-derived as phase 3's are (FR76)
**And** `docs/results-clio-character.md` records the figures, the share of answers over 80 words, and the production
records available (opt-ins, conversations continued, trigger turns and their cost)
**And** the README's phases table marks the epic done
