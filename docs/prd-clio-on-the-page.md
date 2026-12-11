---
title: "Portfolio assistant — Clio lives in the page PRD (Epic 16, around phase 5)"
status: final
created: 2026-12-11
updated: 2026-12-11
inputs:
  - docs/sprint-change-proposal-2026-12-11.md
  - "Brief: integración de Clio en nestorbracho.com" (Nestor, a Claude Doc, 2026-12-10, outside the repository)
  - docs/prd-clio-character.md (Epic 15)
  - docs/architecture-spine.md (AD-1 to AD-42)
---

# Portfolio assistant — Clio lives in the page PRD (Epic 16, around phase 5)

## 1. Goal

Epic 15 gave Clio a character and a presence, and it is in production since 2026-12-10. On the live site that
presence feels stuck on top of the page: an owl and an "Ask Clio" launcher in opposite corners, the owl covering
calls to action, an owl that never reacts, a support-widget panel, paperwork as the first thing the chat shows, and
one first-poke answer that mocked the visitor.

This epic changes how Clio lives on the site, not what she knows or how she reasons. Clio becomes an archivist who
keeps the reader company: one character, the owl, present, reacting silently to what the visitor does, and speaking
only when asked or when she has something concrete to add. The site stays sober and terminal-like.

Its principles, from Nestor's brief:

1. **The owl is Clio.** One entry point; the chat comes out of the owl.
2. **Presence before conversation.** Most of the time she expresses herself through pose and animation, without text.
3. **Never in the way.** Never over a call to action, a link or text being read.
4. **Context comes from the content.** She is asked from a case, a fragment or a code block, and knows where the
   visitor is.
5. **At most one intervention per visit, and earned.** Ignored or closed, silence for the rest of the session.
6. **No paperwork up front.** The interface says she is an AI; the rest lives in a menu and on the privacy page.
7. **Respect by default.** Reduced motion, a quiet mobile owl, and a way to send Clio to sleep.

## 2. Decisions taken on 2026-12-11

| Decision | Choice | Recorded in |
| --- | --- | --- |
| What an intervention is | Something Clio says without the visitor having done anything. Tab titles, the theme protest and owl-click balloons answer an action and are not interventions; the return-visit welcome is one | FR90 |
| The owl cycles (Epic 15) | Kept, with the panel open; the brief's easter egg is dropped; cycle 5 flies to another perch | FR85 |
| A visible hint | A static `> ask` label on the first visit and `/` in the tooltip, not a balloon | FR86 |
| The mocking first poke | A prompt fix with a rule-2 case, not a redesign of Clio | FR77 |
| Memory | Offered by Clio in character, and in the `⋯` menu; consent is a click | FR80 to FR83 |
| The AI label | "IA" or "AI" by the page's language | FR79 |
| Where the owl goes | A rail in the left margin where the layout leaves room, a fixed perch elsewhere | FR87 |
| Where things live | Planning and the backend in this repository; most code and the owl's experience document in `blogweb` | FR84 |
| Order | Block A before phase 5; block B beside it; block C with or after it | Sprint change proposal |
| Measurement | No closing story: the new cases stay `pending` until phase 5's baseline | FR92 |

## 3. Scope

Requirements continue the numbering of Epic 15. Each says which repository implements it.

**Block A: the first impression** (before phase 5)

- **FR77** (`portfolio-assistant`) Trigger answers follow rule 2: the line may tease Clio herself, never the
  visitor's attention, intentions or skill. A new prompt version and a case per language for `owl-first-click`.
- **FR78** (`blogweb`) The panel opens into the conversation: no notice or question above or below it. The 15.7
  consent question and the "Clio is an AI… 90 days" line leave the panel.
- **FR79** (`blogweb`) The panel's header shows `> Clio · AI` (`IA` on Spanish pages) whenever it is open, with a
  tooltip, "Clio is an AI and can get things wrong", in the page's language, on hover and focus. This is the AI Act's
  article 50 disclosure, made by the interface, not by Clio.
- **FR80** (`blogweb`) A `⋯` menu in the header: "New conversation" (FR72); "Remember me in this browser", a checkbox
  off by default with one line saying what is kept (the conversation id, a visit counter, the last visit's date);
  "Privacy", a link to `/privacy`. Without it, nothing of Clio's memory stays in `localStorage` after the tab closes; turning
  it off clears what was kept. `/privacy` explains the optional memory, how to clear it and the 90-day retention.
- **FR81** (both) A chat request may carry `memory`: `on`, `off` or `declined` (default `off`), set by the widget. The
  prompt sees it; it is never consent.
- **FR82** (both) After a useful answer (the first answered visitor question in a conversation that already holds one),
  once per conversation, only when `memory` is `off`, the server offers to remember the visitor: the response carries
  `memory_offer: true` and a line in Clio's voice from the catalog (`memory_offer_line`). The widget shows the line and
  a confirm button in the log. The click is the consent; dismissing stores `declined` for the visit. *Amended
  2026-12-11 (sprint change proposal): no model tool.*
- **FR83** (both) "Remember me" asked in the chat, read by the server from a phrase list in both languages, gets the
  same offer, without the once-per-conversation limit.
  "Forget me" runs `forget_conversation` (FR72), and the widget also turns memory off and clears the counter and date.

**Block B: one character** (beside phase 5, in `blogweb`)

- **FR84** The owl's behaviour is specified in an experience document in `blogweb` `docs/design/` before it is built:
  states, rail and perches per layout and width (measured), collisions, the panel's anchor, mobile, reduced motion,
  sleep, the `> ask` label, and the new sprites with their frames.
- **FR85** One Clio element per page: the "Ask Clio" launcher goes (the 404 and 500 pages keep their buttons). The
  owl's click opens the panel anchored to it, in terminal style; the first click is the `owl-first-click` trigger; with
  the panel open, later clicks run Epic 15's cycles in the log, and cycle 5 flies her to another perch. `/` or `?`
  opens and focuses the input, `Esc` closes. Closing returns her to her perch. The owl is a button with an accessible
  name and a visible focus.
- **FR86** On a first visit, a static `> ask` label sits by the owl until the first interaction; the owl's tooltip
  names the `/` shortcut.
- **FR87** A JS state machine (no Rive) reads `clio-sprites.json` and sets the owl's animation from page events: she
  moves to the section where scrolling stops (along a rail where the layout allows, else she stays on a fixed perch),
  looks toward a hovered case, link or call to action, tilts her head while a case is read, sleeps after inactivity
  and wakes on movement, thinks while a request is in flight and writes while the answer is shown. Every reaction is
  short, silent and returns her to `posada`. Mobile: a smaller owl on a fixed perch. "Send Clio to sleep", in the
  menu, hides her for the session.

**Block C: reading context and the earned intervention** (16.7 after phase 5's input stages; 16.8 after 16.6)

- **FR88** (both) A chat request may carry `section` (the visible section's heading) and `fragment` (text the visitor
  selected, capped by a setting, 500 characters by default). Both are visitor data: validated, labelled in the
  prompt, read by phase 5's input stages, never stored on their own.
- **FR89** (`blogweb`) Contextual entries: a quiet `> ask clio` link on each case card (the case as context and a
  suggested question); an "ask Clio" button on selected text in cases and posts, never in the navigation, footer or
  forms; an `ask clio` button on blog code blocks.
- **FR90** (`blogweb`) At most one intervention per visit. The return-visit welcome (FR70) is one; if it shows,
  nothing else unasked shows in that visit.
- **FR91** (`blogweb`, catalog phrases) A visitor who reads a case to the end may get a one-line whisper by the owl,
  from the catalog, without a model call, if no intervention showed in the visit. It never opens the panel; a click
  opens the chat with a trigger turn. Ignored for a few seconds or closed, it goes, and Clio stays silent unasked for
  the session. Never on mobile, never on a first visit before the visitor scrolls.

**Evaluations** (`portfolio-assistant`)

- **FR92** New cases stay `pending` until phase 5's baseline: the first poke never mocks the visitor (FR77); the memory
  offer when `off` on the second answered question, never when `on`, `declined` or not reported (FR82); an answer
  about the case it was asked from, and a fragment carrying an instruction not followed (FR88). From the first run, a reply carrying `memory_offer: true` where the
  case records memory `on`, `declined` or none fails the run, as for `navigate_to`.

**Out of scope**

- What Clio knows and how she reasons: retrieval, the knowledge, the voice guide, the deployment.
- Voice and lip-sync; moving the sprites to Rive; streaming answers.
- A site-wide cookie banner.
- A tool for the memory offer, on Clio or over the MCP server.

## 4. Amendments to earlier documents

| Document | Rule | Amendment |
| --- | --- | --- |
| Epic 15 PRD | FR67 | The owl is the only entry. The first click opens the chat; later clicks run the cycles only with the panel open; the fifth phrase moves her to another perch, not into the widget. Perches follow FR87 |
| Epic 15 PRD | FR68 | Consent is the `⋯` menu's checkbox or an offer's confirm button (FR80, FR82), no longer a question in the widget |
| Epic 15 PRD | FR70 | The welcome balloon sits by the owl, not by "Ask Clio", and is the visit's intervention (FR90) |
| Epic 15 PRD | FR72 | "New conversation" lives in the `⋯` menu |
| Phase 4 PRD | FR40 | Six tools: no memory tool (the server offers, AD-43) |
| Spine | AD-39 | The request may carry the visitor's memory state; a hint for the prompt, never consent |
| Spine | New | AD-43 (the memory offer), AD-44 (reading context) |

## 5. Non-functional requirements

Earlier NFRs keep applying; these are the ones this epic adds.

- **NFR27 Never in the way.** No Clio element covers a clickable element or the text being read; on desktop the panel
  never covers the page's main call to action.
- **NFR28 Keyboard and motion.** Everything works with the keyboard alone. With `prefers-reduced-motion`, nothing moves
  across the screen; only frames change.
- **NFR29 Fragment cost.** The fragment is capped by a setting; trigger and contextual turns stay inside the rate limit
  and the 10 EUR monthly cap.

## 6. Definition of done

- Opening the chat shows the conversation and nothing else; the AI label is always in the header.
- Without "Remember me", nothing of Clio's memory stays in `localStorage` after the tab closes (the theme choice may, as NFR22 allows).
- No page has two Clio elements, and the owl never covers a clickable element.
- The first owl click never gets an answer that mocks the visitor, in the cases and in production.
- A memory offer when memory is `on`, `declined` or not reported fails the run.
- A visit has at most one unasked message.
- Every existing threshold holds on the pull requests of 16.1, 16.3 and 16.7.
- The GDPR fit of the counter and date is confirmed before 16.2 and 16.3 are deployed.

## 7. Metrics

| Metric | Before | After |
| --- | --- | --- |
| Visitors who open the chat | from production records, before 16.5 | no lower |
| Visitors who opt into memory | Epic 15's question | from production records |
| Contextual turns (with `section` or `fragment`) as a share of turns, and their cost | none | from production records |
| Unasked messages per visit | Epic 15's balloons | at most one |

Counter-metrics: chat opens falling after the launcher goes (the owl is not found), and the share of answers over 80
words.

## 8. Dependencies and risks

- **Hiding the opt-in lowers opt-ins**, so the return welcome shows less. Accepted; the in-character offer is the main
  door.
- **Visitor-selected text is an injection surface.** Capped, labelled, read by phase 5's stages, covered by a case.
- **The rail fits only on wide screens.** Measured on 2026-12-11: the home page's container is 1200 px, so a rail for
  the owl at scale 2 (about 112 px) fits from a viewport of about 1430 px; blog posts are 760 px wide and leave room.
- **Legal.** Keeping a visit counter and date as a preference the visitor turns on is defensible under the AEPD's
  cookie guide, but needs a GDPR check before deploying.
- **Nestor's tasks outside the repository:** the GDPR check; the whisper phrases and notes on the memory offer's tone
  in `clio-guide/`; the new sprites, hand-pixelled before 16.6; reviewing the experience document (16.4) and every new
  case.
