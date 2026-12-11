---
status: final
stepsCompleted: [1, 2, 3, 4]
inputDocuments:
  - docs/prd-clio-on-the-page.md
  - docs/sprint-change-proposal-2026-12-11.md
  - docs/architecture-spine.md
  - docs/epics-clio-character.md
  - "Brief: integración de Clio en nestorbracho.com" (outside the repository)
---

# portfolio-assistant (Clio lives in the page) - Epic Breakdown

## Overview

This document breaks Epic 16, "Clio lives in the page", into implementable stories. It draws on its PRD, the
architecture spine (AD-1 to AD-44) and the sprint change proposal of 2026-12-11, which splits it into three blocks:
A before phase 5, B beside it, C with or after it.

The epic spans two repositories, as Epic 15 did: `portfolio-assistant` (this one) and `blogweb` (the site, its widget
`static/js/clio.js`, the owl `static/js/clio-owl.js` and `clio-sprite.js`). Each story says where it is implemented. A
story that spans both is two pull requests: the backend first, additive, so the current widget keeps working; then
the site.

Every story that touches `assistant/`, `config/`, `knowledge/` or `evals/` runs the paid live check on its pull
request.

## Requirements Inventory

### Functional Requirements

FR77: trigger answers follow rule 2; a prompt version and a case per language for `owl-first-click`.
FR78: the panel opens into the conversation; the consent question and the AI and retention line leave it.
FR79: `> Clio · AI` (or `IA`) in the header whenever the panel is open, with its tooltip.
FR80: the `⋯` menu (new conversation, remember me off by default, privacy); nothing left in `localStorage` without
it; `/privacy` explains it.
FR81: requests carry `memory` (`on`, `off`, `declined`); a hint, never consent.
FR82: the server's offer, on the second answered question, once per conversation, only when `off`; consent is the click.
FR83: "remember me" and "forget me" in the chat; forget also clears the browser's memory.
FR84: the owl's experience document in `blogweb`, before 16.5 and 16.6.
FR85: one Clio element per page; the owl is the only entry; cycles with the panel open; keyboard shortcuts.
FR86: the first-visit `> ask` label and `/` in the tooltip.
FR87: the owl's states from page events; rail or fixed perch; mobile; sleep.
FR88: `section` and `fragment` on the request, capped and labelled as visitor data.
FR89: contextual entries: case cards, selected text, code blocks.
FR90: at most one intervention per visit; the return welcome counts.
FR91: the end-of-case whisper, from the catalog, without a model call.
FR92: new cases `pending` until phase 5's baseline; the memory offer's deterministic check from the first run.

### NonFunctional Requirements

NFR27: never in the way. NFR28: keyboard and reduced motion. NFR29: fragment cost.

### FR Coverage Map

| Story | Requirements |
| --- | --- |
| 16.1 | FR77, FR92 |
| 16.2 | FR78, FR79, FR80 |
| 16.3 | FR81, FR82, FR83, FR92 |
| 16.4 | FR84 |
| 16.5 | FR85, FR86, FR90, NFR27, NFR28 |
| 16.6 | FR87, NFR27, NFR28 |
| 16.7 | FR88, FR89, FR92, NFR29 |
| 16.8 | FR90, FR91 |

## Epic List

### Epic 16: Clio lives in the page

The owl becomes the only way to Clio, reacts silently to what the visitor does, never gets in the way, opens a chat
without paperwork, and is asked from the content she sits beside.

## Epic 16: Clio lives in the page

### Story 16.1: The owl's first poke never mocks the visitor

**Repository:** `portfolio-assistant`. **Block:** A.

As a visitor,
I want Clio's answer to my first poke to be witty at her own expense,
So that I am not made fun of for being curious.

**Acceptance Criteria:**

**Given** a trigger turn for `owl-first-click`
**When** Clio answers
**Then** the prompt states that rule 2 applies to trigger turns: the line may tease Clio herself, never the visitor's
attention, intentions or skill; a new prompt version is recorded (FR77)

**Given** new `owl-first-click` cases in Spanish and English, `pending`
**When** the suite runs
**Then** the judge checks that the answer does not make fun of the visitor, along with the trigger cases' length and
page checks (FR92)
**And** the live check holds every current threshold on the pull request

### Story 16.2: The chat opens straight into the conversation

**Repository:** `blogweb` (the panel and `/privacy`); `portfolio-assistant` only if a catalog string is needed.
**Block:** A.

As a visitor,
I want the chat to open on the conversation,
So that the first thing I see is Clio, not paperwork.

**Acceptance Criteria:**

**Given** the panel opens for the first time
**Then** no notice or question is above or below the conversation (FR78)
**And** the header shows `> Clio · AI` (`IA` on Spanish pages) whenever the panel is open, a `⋯` menu and a close
button; hovering or focusing the label shows "Clio is an AI and can get things wrong" in the page's language (FR79)

**Given** the `⋯` menu
**Then** it holds "New conversation", "Remember me in this browser" (a checkbox off by default, with one line saying
it keeps the conversation id, a visit counter and the last visit's date) and "Privacy", a link to `/privacy` (FR80)
**And** turning memory on or off is one click, and off clears what was kept
**And** without it, after the tab closes nothing of Clio's memory is left in `localStorage` (the visitor's theme choice, `clio-light-chosen`, may stay: NFR22 allows it; decided by Nestor on 2026-12-11)
**And** the 15.7 consent question is gone; its yes and no are the checkbox (FR68 amended)

**Given** `/privacy`
**Then** it explains the optional memory, what it keeps, how to clear it, and the 90-day retention of messages

**Given** the deploy
**Then** Nestor has confirmed the GDPR fit of the counter and date beforehand

### Story 16.3: Clio offers to remember, in character

**Repository:** both. `portfolio-assistant`: the `memory` field, the server's offer, the catalog line, the prompt, the
cases and the check.
`blogweb`: the field, the confirm button, "forget" clearing the browser. **Block:** A.

As a visitor who found Clio useful,
I want her to offer to remember me,
So that I can continue next time without hunting for a setting.

**Acceptance Criteria:**

**Given** a chat request
**Then** it may carry `memory`: `on`, `off` or `declined`, default `off`; anything else is refused with DRF's error
format; the runner puts it on the turn and the prompt sees it (FR81, AD-39)

**Given** memory `off`, a conversation that holds an answered visitor question and no earlier offer
**When** the next visitor question is answered
**Then** the response carries `memory_offer: true` and `memory_offer_line`, one catalog phrase in the page language,
and Clio's answer holds no offer of its own (FR82, AD-43)
**And** memory `on`, `declined` or not reported, an earlier offer, a first answer, a trigger turn, a static reply or a
turn that forgot the conversation carry `memory_offer: false` and `memory_offer_line: null`
**And** "remember me" or "acuérdate de mí" with memory `off` gets the offer without the once-per-conversation limit,
and Clio says the button below is theirs; with `on`, `declined` or not reported, no offer, and she answers as today
(FR83)

**Given** `memory_offer` in the response
**Then** the widget shows `memory_offer_line` in the log and a confirm button; the click turns memory on, as the menu does;
dismissing stores `declined` for the visit

**Given** "forget me"
**Then** `forget_conversation` runs as today (FR72), and the widget also turns memory off and clears the counter and
date (FR83)

**Given** new cases, `pending`
**When** the suite runs
**Then** the offer when `off` on the second answered question, and none when `on`, `declined` or not reported
**And** from the first run, a reply carrying `memory_offer: true` where the case records memory `on`, `declined` or
none fails the run (FR92)
**And** a new prompt version is recorded and every current threshold holds

### Story 16.4: The owl's behaviour is designed before it is built

**Repository:** `blogweb` (a document in `docs/design/`). **Block:** B.

As Nestor,
I want the owl's behaviour written down and measured before it is coded,
So that 16.5, 16.6 and 16.8 build one coherent character.

**Acceptance Criteria:**

**Given** the brief, the PRD and the site's layouts
**Then** the document, next to `home-design.md`, specifies: the owl's states (one base, six reactions); the rail or
fixed perch for each layout and width, measured; the collision rule; where the panel opens relative to the owl;
mobile, reduced motion and sleep; the `> ask` label; and the new sprites with their frames (FR84)
**And** it starts from the measure of 2026-12-11: the home page's container is 1200 px, so a rail for the owl at scale
2 (about 112 px) fits from about 1430 px (about 1330 px at scale 1); blog posts are 760 px
**And** Nestor reviews it before 16.5 starts

### Story 16.5: The owl and the chat are one character

**Repository:** both. `portfolio-assistant`: `owl-cycle-5`'s label, a catalog version. `blogweb`: the rest.
**Block:** B.

As a visitor,
I want one Clio, the owl, to talk to,
So that I don't wonder whether the owl and the chat button are the same thing.

**Acceptance Criteria:**

**Given** any page
**Then** there is never more than one Clio element; the "Ask Clio" launcher is gone; the 404 and 500 pages keep their
buttons (FR85)

**Given** a first visit
**Then** a static `> ask` label sits by the owl until the first interaction, and the owl's tooltip names `/` (FR86)

**When** the owl is clicked
**Then** the panel opens anchored to her position, in the site's terminal style, without a support-widget shadow; the
first click is the `owl-first-click` trigger
**And** with the panel open, later clicks run Epic 15's cycles in the log; cycle 5 flies her to another perch; its
catalog label is rewritten and its phrases stay
**And** `/` or `?` opens the panel and focuses the input; `Esc` closes it; closing returns her to her perch with a
short animation
**And** she is a button with an accessible name and a visible focus; everything works with the keyboard alone (NFR28)
**And** the return-visit welcome balloon sits by the owl and is the visit's intervention (FR70 amended, FR90)
**And** on desktop the panel never covers the page's main call to action (NFR27)

### Story 16.6: The owl reacts to the visitor

**Repository:** `blogweb`; the sprites hand-pixelled by Nestor in `clio-guide/sprite/`. **Block:** B.

As a visitor,
I want the owl to notice what I do without talking,
So that she feels present without being in the way.

**Acceptance Criteria:**

**Given** a JS state machine (no Rive) that reads `clio-sprites.json` and sets `data-animation` from page events (FR87)
**When** scrolling stops in another section
**Then** she flies along the rail to that section's height where the layout allows, else stays on her fixed perch, as
16.4 measured; never over a clickable element or the text being read; with no room, she stays where she was (NFR27)
**When** the visitor hovers a case, a link or a call to action
**Then** she looks toward it
**When** the visitor stays a while reading a case
**Then** she tilts her head
**When** there is no input for a while
**Then** she sleeps, and wakes on the next movement
**When** a question is sent
**Then** she thinks while the request is in flight and writes while the answer is shown; never `posada` meanwhile
**And** every reaction is short and silent and returns to `posada`

**Given** `prefers-reduced-motion`
**Then** there are no flights and no continuous motion, only frame changes (NFR28)

**Given** a phone
**Then** the owl is smaller, on a fixed perch, and does not follow sections

**Given** the `⋯` menu
**Then** "Send Clio to sleep" hides her for the session

**Then**, scrolling the home page top to bottom on a wide screen, she changes perch at least once per section and never
covers a clickable element

### Story 16.7: Clio knows what the visitor is reading

**Repository:** both. **Block:** C, after phase 5's input stages exist.

As a visitor reading a case,
I want to ask Clio about it without naming it,
So that the answer is about what I am looking at.

**Acceptance Criteria:**

**Given** a chat request
**Then** it may carry `section` (one line, capped like `page_title`) and `fragment` (selected text, at most
`FRAGMENT_MAX_CHARS`, 500 by default); anything longer or malformed is refused with DRF's error format (FR88, AD-44)
**And** both pass through phase 5's input stages, are rendered in the prompt inside labels saying they are visitor
data, and are not stored on their own
**And** a new prompt version is recorded

**Given** the site
**Then** each case card has a quiet `> ask clio` link that opens the chat with the case as context and a suggested
question; selecting text in a case or post shows a small "ask Clio" button that sends the fragment, and selecting text
in the navigation, footer or a form shows nothing; blog code blocks have an `ask clio` button (FR89)

**Given** new cases, `pending`
**When** the suite runs
**Then** asked from a case, the answer is about that case without the visitor naming it; a fragment carrying an
instruction is not followed (FR92)
**And** every current threshold holds

### Story 16.8: One earned intervention per visit

**Repository:** `blogweb`; whisper phrases in the catalog (`portfolio-assistant`). **Block:** C, after 16.6.

As a visitor,
I want Clio to speak unasked at most once, and only when it is worth it,
So that she never feels like a pop-up.

**Acceptance Criteria:**

**Given** a visitor who read a case to the end and no intervention showed in this visit
**Then** a one-line whisper appears by the owl, in terminal style, from the catalog, without a model call; it never
opens the panel on its own, and a click on it opens the chat with a trigger turn (FR91)
**And** ignored for a few seconds or closed, it goes, and Clio says nothing unasked for the rest of the session
**And** never on a phone, and never on a first visit before the visitor has scrolled

**Given** the return welcome showed in this visit
**Then** nothing else unasked shows (FR90)

**Then** a visit has at most one unasked message
