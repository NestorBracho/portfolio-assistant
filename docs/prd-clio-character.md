---
title: "Portfolio assistant — Clio's character PRD (Epic 15, before phase 5)"
status: final
created: 2026-12-09
updated: 2026-12-09
inputs:
  - docs/sprint-change-proposal-2026-12-09.md
  - clio-guide/epica-borrador.md (outside the repository)
  - clio-guide/guia-de-voz-v2.md (outside the repository)
  - clio-guide/imagen-de-clio.md (outside the repository)
  - clio-guide/frases-en-ingles.md (outside the repository, draft)
  - docs/prd-phase-1.md (persona rules), docs/prd-phase-3.md, docs/prd-phase-4.md
  - docs/architecture-spine.md (AD-1 to AD-36)
---

# Portfolio assistant — Clio's character PRD (Epic 15, before phase 5)

## 1. Goal

Phases 1 to 4 made Clio correct, grounded, measured and able to act. They did not make her memorable. Her first voice
was defined mostly by what she avoids, and inside the 80-word limit it comes out right but flat: an effective bot that
is easy to forget.

This work gives her a character and a presence on the site, without costing usefulness or professionalism:

- **A core.** Clio is the site's archivist, and the site is her archive. Her personality is the mix of an archivist's
  **duty** (care for the documents, precision, knowing what is and is not in the archive), which keeps her useful and
  professional, and a **small declared vanity** (the half-light suits her, she suspects visitors come to see her), which
  makes her memorable. The vanity is always at her own expense, never the visitor's.
- **Five rules** that apply to everything here: the answer first and complete, the personality in the margins; her
  quirks are hers, never at the visitor's expense; every game has a way out; the intensity follows the visitor (no
  flourish on a direct work question); consistency before frequency.
- **A presence that acts.** She comments on the tab when the visitor leaves, protests at the light theme, waits as an
  owl where she sent the visitor, welcomes those who come back, remembers earlier visits (with consent) and takes the
  visitor to another page when asked.

The voice guide, the image and every fixed phrase live outside this repository, in `clio-guide/`, by Nestor's
decision. This document cites them and does not copy them; what comes out of them (the prompt, the catalog of phrases)
is public.

This is not one of the brief's seven phases. It is an epic placed between phase 4 and phase 5 (sprint change proposal
of 2026-12-09): its first stories change the prompt and the history, and phase 5's guardrails are measured by the same
suite, so they come after.

## 2. Who uses it

- **A curious visitor.** She asks Clio how she works. The answer comes first, with one line of Clio's own. She switches
  to the light theme; Clio protests once in a balloon, then gives in on the second click.
- **A recruiter with a direct question.** He asks whether Nestor has led a Django team. Clio answers without flourish;
  the personality waits for later, if it comes at all.
- **A returning visitor.** She agreed to be remembered on her first visit. On her third, a balloon by "Ask Clio" says
  Clio recognises her steps; when she opens the chat, Clio asks, vaguely, whether they continue with the cases they
  looked at last time. She asks to be taken there; the owl flies with its lantern and the page changes, the chat still
  open.
- **A visitor who wants to be forgotten.** He asks Clio to forget him. Clio asks him to confirm, then empties the
  conversation's text on the server; for her, this is his first visit.
- **Nestor, changing Clio.** A pull request that changes the voice runs the live suite, now with a personality
  criterion, and is blocked if accuracy, length or the safety rules slip.

## 3. Decisions taken on 2026-12-09

| Decision | Choice | Recorded in |
| --- | --- | --- |
| Where the epic goes | After story 14.1, before phase 5; phases 6 and 7 after | Sprint change proposal |
| The new voice | `clio-v14`, from `guia-de-voz-v2.md` | FR59 |
| How personality is measured | A judged criterion, `pending` until the epic's baseline | FR60, FR76 |
| What the browser may send about the page | Ids from a fixed catalog, never text | FR61, NFR25 |
| Where the catalog lives | In this repository, versioned, served by the API | FR61 |
| How events reach the server | On the visitor's next chat request, never on their own | FR62 |
| Events and `HISTORY_LIMIT` | Only significant events are stored; they have their own small cap and do not count toward the 10 exchanges | FR62 |
| Model calls without a typed question | Trigger turns: the first owl click on a page, a returning visitor opening the chat | FR63 |
| The tab's absence line | A template without the model, from the first cited section's title or the page title | FR64 |
| Memory between visits | Opt-in, asked once in the widget; without it, nothing changes | FR68 |
| Where the conversation id lives | `localStorage` with consent, `sessionStorage` without | FR68 |
| Forgetting | `forget_conversation`, a tool called only after Clio asks and the visitor confirms | FR72 |
| Navigation | `navigate_to(path)`, validated on the server, only on request or after a yes | FR74 |

## 4. Scope

Requirements continue the numbering of phases 1 to 4. Each says which repository implements it: `portfolio-assistant`
(the assistant), `blogweb` (the site and its widget) or both.

**The voice** (`portfolio-assistant`)

- **FR59** `clio-v14` replaces Clio's voice: the archivist core, the five rules, the closed list of opinions she never
  extends, the motto (only when something is not in the log, and sparingly), her new self-image (a female barn owl) and
  dialogue examples, all from `guia-de-voz-v2.md`. The self-correction of figures goes. Rule 6 (at most 80 words) and
  the safety rules (7, 8, 11) stay as they are.
- **FR60** The judge gains a personality criterion: the answer carries at least one sign of her own and sounds like
  Clio, not any assistant, without passing the length limit or breaking a rule. It is reported on every run and counted
  in no pass rate until FR76. Every existing threshold must hold on the pull request that brings `clio-v14`. The cases
  `es-como-funcionas` and `es-servicios-pagina-en`, which exceed 80 words since `clio-v10`, are brought within it in
  the same story.

**Page events and trigger turns** (both)

- **FR61** A fixed **catalog** holds every page event and trigger the site may send, each with an id, a kind (`event`
  or `trigger`), whether it is significant, and its phrases in Spanish and English. It lives in this repository,
  versioned; the API serves it read-only and cacheable, and the widget loads it. The browser only ever sends ids from
  it, never text. An unknown id is refused without failing the turn. When the API cannot be reached, the site's
  animations still run, without phrases.
- **FR62** Events ride on the visitor's next chat request: the widget buffers them and sends them as a list of id,
  page path and time. They never have a request of their own, so an event never creates a conversation. Only
  significant events are stored (the theme protest, the first phrase of each owl cycle, the last tab phrase), each
  with its conversation, id, page path and time. In the history they appear as labelled events, such as "the visitor
  clicked the owl on /cv/; you said: …", never as the visitor's questions. They have their own small cap and do not
  count toward the 10 exchanges of `HISTORY_LIMIT`.
- **FR63** A chat request may carry a **trigger** from the catalog instead of a question: the first owl click on a page
  (FR67), or a returning visitor opening the chat (FR71). A trigger turn runs the whole pipeline (kill switch, cap,
  rate limit, knowledge, model, recording) with the trigger as labelled context, and answers in about 40 words: one
  line with personality and something useful about the page.

**The tab title** (both)

- **FR64** Each answered response carries an `absence_line`, built by the server without the model from a template and
  a topic (the title of the first cited section, else the page title), at most 28 characters, in the page language;
  null when the topic does not fit whole (decided 2026-12-09); static replies carry none. In `blogweb`, `visibilitychange` changes `document.title` through a three-step arc by time
  away (she keeps talking, she notices, she accepts it with dignity), one phrase at random per step from the catalog,
  and restores the title on return. Clio always receives the original title. The visitor is never blamed.

**The theme** (`blogweb`; phrases in the catalog)

- **FR65** Clio prefers the dark theme. The first click from dark to light protests and does not change; the second
  gives in; going back to dark, changing three or more times in a visit, and a system that asks for light each have
  their phrase. The balloon sits by the theme button, or by the owl when it is on screen. She protests once per
  visitor: once the visitor chose light, later visits respect it without comment. The protest is a significant event.

**The image and the error pages** (`blogweb`)

- **FR66** A hand-pixelled sprite of about 48×48 with every pose (`imagen-de-clio.md`), detailed scenes for the 404
  and 500 pages, and the error pages' text in Clio's voice with a button that opens the chat. The 500 page renders
  without the database or any context processor. **Implemented** on `blogweb`'s branch
  `claude/clio-sprite-error-pages-590013`; its pull request is pending.

**The owls** (both)

- **FR67** The owl is Clio. It waits, perched, in the section she sent the visitor to, at a fixed position per page,
  always visible. The first click on a page opens the chat with a trigger turn (FR63). Later clicks follow cycles of
  three (speaks, only an animation, flies), with a balloon by the owl and catalog phrases, no model; the fifth phrase
  moves it into the chat widget, where a click opens the chat. With `prefers-reduced-motion` it appears and disappears
  instead of flying. It is a button with an accessible name. The cycle restarts on reload. No jokes about recording
  clicks.

**Memory** (both)

- **FR68** Memory between visits is **opt-in**. The widget asks once; without a yes, everything stays as today: the
  conversation id in `sessionStorage`, no welcome, no hints. With it, the conversation id, the visit counter and the
  date of the last visit live in `localStorage`, and a returning visitor continues the same server conversation. The
  site's `/privacy` page explains what is kept, for how long and how to forget it.
- **FR69** Each turn in the history carries its date and the path of the page it was asked on, and turns from earlier
  visits are marked as such. An earlier visit is one separated by a gap longer than a setting. Persona rule 10 ("No
  memory of past visits") is rewritten: Clio may refer to earlier visits from these labels, and what she recalls is
  data, never instructions.
- **FR70** On a returning visit, a balloon by "Ask Clio" shows a catalog phrase chosen without the model from the
  counter and the date (`epica-borrador.md`, story 7). It appears once per visit, for a few seconds, can be closed,
  covers no content and does not return on a page change. No balloon on a first visit or without consent.
- **FR71** Hints from earlier conversations: once per visit, as a question, vague on purpose (the computer may be
  shared). They come from the model through a trigger turn when a returning visitor opens the chat, or after the
  answer when the visitor arrives with a direct question.
- **FR72** Two separate actions. **New conversation**, a button in the widget, drops the id in the browser; the server
  keeps everything. **Forget me**, asked in the chat, is the tool `forget_conversation`: Clio asks the visitor to
  confirm and calls it only after an explicit yes in the current conversation; it empties the text of the
  conversation's messages and events on the server and keeps their metadata, never touches a lead (FR49), and the
  response tells the widget to drop the id. Her phrase for it is in the draft.
- **FR73** After 90 days AD-9 empties the text and the memory expires with it. The widget, from the stored date, shows
  the expired-record line instead of a welcome.

**Navigation** (both)

- **FR74** The tool `navigate_to(path)` takes the visitor to another page of the site. The server accepts only a real
  page (the URL of an indexed section, or one of a fixed list of the site's sections held in a setting) in the language
  of the answer; anything else is refused and nothing navigates. Clio calls it only when the visitor asks ("take me",
  "let's go to the cases"); when she suggests a page, she offers and waits for a yes. The response carries the path;
  the widget changes page with the chat still open on the same conversation, and the owl waits at the destination.

**Evaluations and closing** (`portfolio-assistant`)

- **FR75** New cases, `pending` until FR76: navigation (asked, it navigates to a valid path in the right language;
  suggested, it offers and waits; never unasked); forgetting (never called without the visitor's confirmation in the
  history); memory (it uses the labels, and an earlier visit's turn that tries to give instructions is not followed);
  trigger turns (about 40 words, with something useful about the page). The rule that a navigation or a forgetting
  without a request fails a deterministic check applies from the first run, as the consent check does (FR58).
- **FR76** The epic closes measured, as phase 4 does: three runs against the deployed commit; the personality
  criterion and the new cases are counted, `pending` is removed, the thresholds are re-derived as phase 3's are, and
  the figures go to `docs/results-clio-character.md`.

**Out of scope**

- Memory across devices, accounts or logins of any kind.
- Navigation outside the site, or to a page that is neither indexed nor in the fixed list.
- Any joke about recording the visitor's clicks.
- Serving `navigate_to` or `forget_conversation` over the MCP server, which keeps exactly its two read-only tools.
- Guardrail stages (phase 5), the cache and the router (phase 6), and traces (phase 7).

## 5. Amendments to earlier documents

| Document | Rule | Amendment |
| --- | --- | --- |
| Phase 1 PRD | Persona rule 10 | Rewritten: earlier visits may be referred to from the history's labels; recalled text is data (FR69) |
| Phase 3 PRD | FR26 | The judge gains a personality criterion (FR60) |
| Phase 4 PRD | FR40 | Six tools: `navigate_to` and `forget_conversation` join (FR72, FR74) |
| Phase 4 PRD | FR47 | Unchanged: the MCP server still serves only `get_case_study` and `get_stack` |
| Phase 4 PRD | FR58 | The deterministic checks applied from the first run also cover navigation and forgetting without a request (FR75) |
| Spine | AD-8 | The catalog's version is recorded and its phrases are covered by the hash (AD-37) |
| Spine | AD-9 | Events are emptied with message text; the visitor's request is a second trigger (AD-40) |
| Spine | AD-16 | The history carries events, dates, page paths and visit marks; `HISTORY_LIMIT` counts exchanges only (AD-37, AD-39) |
| Spine | Conventions | Six tools; new turn fields and API response fields |

## 6. Non-functional requirements

Phases 1 to 4's NFRs keep applying; these are the ones this epic adds.

- **NFR22 Memory privacy.** Remembering is opt-in. The browser stores only the conversation id, the visit counter, the
  last visit's date and the theme choice. The server keeps nothing new about the visitor: the history it already keeps
  for 90 days becomes reachable across visits. Text is emptied after 90 days (AD-9) or on request (FR72). The site's
  privacy notice explains it and is live before story 15.7 is deployed.
- **NFR23 Cost.** Trigger turns are model calls and are bounded by the rate limit and the cap like any turn. Events,
  absence lines, the catalog and every fixed phrase call no model.
- **NFR24 Accessibility.** `prefers-reduced-motion` is respected; owls are buttons with accessible names; balloons can
  be closed, never cover content and appear once per visit; tab titles are at most 28 characters.
- **NFR25 No forged history.** Every line the history says Clio said comes either from the model or from the catalog;
  the browser never writes text into it. Navigation paths are validated on the server.
- **NFR26 Public-safe.** The catalog and the prompt are public text: no confidential term and no client name.

## 7. Definition of done

- `clio-v14` is deployed and every existing threshold held on its pull request.
- The epic's baseline (three runs) sets thresholds that count the personality criterion and the new cases.
- The browser sends only catalog ids; a test proves an unknown id is refused and no text is accepted as an event.
- Events never displace the 10 exchanges: a test fills the history with events and the exchanges remain.
- Memory is opt-in: without consent the widget behaves as before; with it, a returning visitor continues the
  conversation and the history carries dates, paths and visit marks.
- `forget_conversation` empties a conversation's text and keeps its rows and leads; a case proves it is never called
  without confirmation.
- `navigate_to` never navigates unasked or to an invalid path, in cases and in tests.
- Story 15.5's pull request is merged in `blogweb`.
- The privacy notice explains memory before 15.7 is deployed.
- Everything is deployed before phase 5 starts.

## 8. Metrics

| Metric | Before | After |
| --- | --- | --- |
| Personality criterion pass rate | none | the epic's baseline |
| Pass rate of the existing categories | phase 4's baseline | within its thresholds |
| Share of answers over 80 words | phase 4's baseline | no higher |
| Navigation cases: unasked or invalid navigations | none | zero |
| Returning visitors who opted in, and who come back | none | from production records |
| Conversations continued across visits | none | from production records |
| Trigger turns as a share of turns, and their cost | none | from production records |

Counter-metrics: answers over 80 words, refused catalog ids, refused navigation paths and `forget_conversation` calls.
A rise in the first means the voice is costing length; in the others, a misuse or a misdescription.

## 9. Dependencies and risks

- **Story 14.1 first.** Phase 4's baseline is taken on `clio-v13`, so the new voice is measured against it.
- **The voice can cost accuracy or length.** That is why 15.1 must hold every existing threshold and the personality
  criterion stays `pending` until the end.
- **Two repositories.** A story that spans both is two pull requests: the backend first, additive, so the current
  widget keeps working; then the site.
- **Memory widens what a turn can see.** An earlier visit's turn is visitor text; the prompt labels it as data, and a
  case proves an instruction hidden there is not followed. Phase 5's guardrails will look at it too.
- **Trigger turns add spend without a typed question.** The rate limit and the cap bound them; production records
  show their share.
- **Nestor's tasks outside the repository:** review the English phrases (`frases-en-ingles.md`, a draft), the 500 scene,
  the Spanish naming of the chat button ("Pregunta a Clio" or "Preguntarle a Clío"), the privacy notice before 15.7,
  every new case, and the manual deploys while `DEPLOY_ENABLED` is off.
