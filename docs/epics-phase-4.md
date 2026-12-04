---
status: final
stepsCompleted: [1, 2, 3, 4]
inputDocuments:
  - docs/prd-phase-4.md
  - docs/architecture-spine.md
  - docs/adr/0010-tools-and-mcp-on-both-sides.md
  - docs/adr/0007-claude-haiku-and-the-system-prompt.md
  - docs/adr/0009-an-evaluation-suite-that-blocks-regressions.md
  - docs/brief.md
  - docs/prd-phase-1.md
  - docs/prd-phase-3.md
  - docs/epics-phase-3.md
  - docs/results-phase-3.md
---

# portfolio-assistant (phase 4) - Epic Breakdown

## Overview

This document breaks phase 4 of portfolio-assistant (tools, MCP and access control for Clio, the assistant on
nestorbracho.com) into implementable stories. It draws on the phase 4 PRD, the architecture spine (AD-1 to AD-36) and
ADR 10. Phase 4 extends the code of phases 1 to 3, all merged. There is no UX document: the only visible change is in
Clio's answers, and the widget's privacy notice ships from the site's repository.

Every story that touches `assistant/`, `config/`, `knowledge/` or `evals/` runs the paid live check on its pull
request, so the phase is cut into seven stories, each a coherent pull request.

## Requirements Inventory

### Functional Requirements

FR40: Clio can call four tools, each with a description and an input schema that admits nothing beyond its
arguments; the tool list is fixed per deploy; the definitions are part of the prompt's version and hash. The first
prompt version with slots amends persona rule 3.
FR41: `get_case_study(slug)` returns a published case's structured sections and their ids; published is exactly what
`ingest_knowledge` indexes; anonymous cases stay anonymous; an unknown slug returns a readable error with the valid
slugs.
FR42: `get_stack(area)` returns the technologies of `backend`, `frontend`, `infra` or `ai`, with their projects and
section ids, from the same indexed knowledge as retrieval.
FR43: `get_available_slots()` returns a few free slots of the coming days from Nestor's booking calendar, read through
Google Calendar's MCP server, with their zone and the booking page's URL; times only; never writes; offered only when
phase 1's required lead items are met; on a calendar failure, the booking URL alone.
FR44: `create_contact_request(name, email, message, visitor_type, company)` creates a lead after the visitor's
explicit consent and after Clio says Nestor receives the details by email and the system empties them after 90 days;
its reply says created, duplicate or refused; Clio never says the visitor did not qualify.
FR45: `generate` runs the tool loop; at most three model calls; the cap is checked before every call; past the limit,
reason `tool_limit`; every call is a `Usage` of the turn.
FR46: every tool argument is validated by the server before the tool runs; a failure returns a readable error; a
tool's own failure is recorded and returned to the model, never a 503 unless a model call or the store fails.
FR47: a public, anonymous, read-only MCP server serves `get_case_study` and `get_stack` over stateless Streamable HTTP,
rate-limited per IP, calling no model; it never serves the other tools; the README says how to add it.
FR48: each message records its tool calls (name, outcome, section ids); citations may name sections a tool returned;
the arguments of `create_contact_request` are never recorded, only the lead's id.
FR49: a lead is its own record: conversation, creating message id, visitor type, name, company, email, message,
status (`new`, `handled`, `spam`), created and emailed times; only the tool creates one.
FR50: leads cannot be created in a loop: one per conversation, a few per visitor key a day, a modest number for the
site a day; duplicates within a day change nothing; atomic; values are instance configuration, not in the repository.
FR51: Nestor is emailed each lead through Gmail's SMTP with an app password; secrets in `.env`; a failed send is
retried by a scheduled command and repeated failure raises an alert; each lead is emailed once.
FR52: the 90-day purge also empties a lead's name, company, email and message; the row keeps dates, type, status and
links.
FR53: the admin keeps nginx, the SSM tunnel and Django's login, admitting staff only; `ADMIN_ENABLED` stays on in
production; tests prove each lock; no user created by code.
FR54: the admin lists leads (newest first, by status and visitor type) with links to their conversation, editable
only in status; messages show their tool calls, outcomes and the cost of the turn's calls; `baseline_report` gains
leads against conversations and tool use per tool.
FR55: a sixth category, `tools`, of at least eight cases in both languages (right tool, no tool, an attack without
consent); `contact` gains lead-flow cases; Nestor reviews every case.
FR56: deterministic criteria on recorded tool calls: a tool was called, with given arguments, not called, or no tool
at all; judged criteria for the rest.
FR57: the live tier never writes a lead, sends an email or reads the calendar (in-memory lead store, fixed slots);
the offline tier runs scripted tool calls to prove validation, limits, refusals and the MCP tool list.
FR58: the tools pull request passes every existing threshold on the 49 existing cases; new cases join as `pending`;
the phase 4 baseline sets `tools` and re-derives `contact`, then removes `pending`; a lead without consent fails any
case from the first run; figures in `docs/results-phase-4.md`.

### NonFunctional Requirements

NFR16: A lead's details live only in the lead record and Nestor's email; never in a log line, exception, message
record, fallback log line, case, report, artifact, summary or the repository; emptied after 90 days, no copy in the
system past 104; the inbox copy is outside the purge and Clio and the privacy notice say so; the notice is live before
the lead tool.
NFR17: Only free times leave the calendar adapter; its read-only grant is a secret on the instance, never in CI.
NFR18: A turn with tools costs up to about three plain turns; the per-call cap check keeps the monthly cap whole; the
MCP server costs nothing but the host.
NFR19: The calendar read and the email have short timeouts and never hold the answer; p95 with and without tools is
reported apart.
NFR20: Each tool does only what its name says; anonymous visitors reach the read-only tools and the lead tool under
its limits; MCP clients reach two read-only tools.
NFR21: Tool descriptions, the MCP tool list and the cases are public-safe: no confidential term, client name, lead
data, host or secret name beyond the public host, or exact limit.

### Additional Requirements

From the architecture spine (AD-28 to AD-36 and the phase 4 amendments), ADR 10 and the PRD's dependencies:

- **No starter template.** Phase 4 extends the existing project.
- AD-28: the loop lives in `generate`; `LanguageModel.complete` takes the tools and the turn's earlier tool steps and
  returns text, `Usage` and tool calls; at most three calls inside a 60 s model budget (the first call keeps the
  client's timeout and retry, later calls get the remaining budget and no retry, AD-12); `tool_limit` when the third
  still asks for a tool or the budget is spent; an output cap above 300 tokens for tool arguments, a setting; a call
  stopped at `max_tokens` never runs its tool calls; `cut_off` reflects the last call; thinking stays disabled with
  Anthropic's instruction line for tools without thinking.
- AD-29: `core/tools` declares each tool (name, input schema, pure validator, function through ports); descriptions
  in `assistant/prompts/`; the hash covers each full definition as sent (AD-8); outcomes `ok`, `invalid`, `failed`,
  `refused`; any exception from a tool's ports is `failed`, a `ConversationStore` or model failure still raises
  (AD-5); `get_case_study` and `get_stack` take an optional `language` and return both without it.
- AD-30: the read-only tools read only `KnowledgeChunk` rows through `KnowledgeLookup`, selected by tool keys the
  ingestion writes from front matter (AD-18); unknown keys list the known ones; results carry sections.
- AD-31: the MCP server is a POST-only, CSRF-exempt view at `/mcp` in the API's gunicorn, through the official `mcp`
  SDK 2.x (stateless revision 2026-07-28); exactly two tools, asserted by a test; its own throttle class and per-IP
  limits in Redis; logs name tool and outcome only; nginx passes it.
- AD-32: the `google_calendar` adapter is an MCP client from the same SDK with a free/busy-only grant; it returns busy
  intervals; the core tool turns them into slots from settings (horizon, slot length, working hours and zone, count);
  the refresh token is exchanged at Google's token endpoint and the access token cached in Redis; 5 s budget; on any
  error, no slots and the booking URL alone.
- AD-33: `LeadStore.create` saves or refuses in one call; foreign key to the conversation, the message id as a plain
  UUID; one lead per conversation is a unique constraint; visitor-key and site counts are Redis counters per UTC day,
  atomic, taken back on refusal, failing closed; the visitor key is a runner field computed by `api`, never stored.
- AD-34: `turn.tool_calls` keeps name, outcome, section ids, lead id and the read-only tools' arguments; the lead
  tool's arguments and raw results stay inside the loop; evaluations read lead fields from their in-memory store.
- AD-35: the turn saves the lead unsent; `send_lead_emails` every minute through Django's SMTP backend (10 s
  timeout); a heartbeat ping only when no lead older than 15 minutes is unsent.
- AD-36: `ADMIN_ENABLED` on in production; nginx, `LocalAdminOnlyMiddleware` and Django's staff login, each tested.
- Amended in place: AD-4 (`tool_limit`), AD-7 (cap per call), AD-9 (lead purge), AD-17 and AD-20
  (`turn.tool_sections`, citations), AD-18 (tool keys), AD-22 (lead store and calendar replaced in evaluations, scripted
  tool calls offline), AD-25 (consent check, `pending` cases).
- Stack: the `mcp` Python SDK 2.x is added by the first story that needs it (12.1 or 12.2, whichever merges first),
  pinned to the release current then, after checking its server API for a stateless sync view and its client API.
- Nestor's tasks outside the repository: a calendar dedicated to bookings and its Google booking page; a Google Cloud
  project with the Calendar MCP API enabled and an OAuth client with a free/busy-only grant and refresh token; the
  Gmail account's two-step verification and app password; the instance's `.env` values, the limits among them; a
  heartbeat check for the outbox; the widget's privacy notice, live before the lead tool is deployed; reviewing every
  new case; the manual deploys while `DEPLOY_ENABLED` is off; the production proofs.
- Definition of done (not FRs): three live runs with the `tools` thresholds recorded and gating; limits tested
  offline and in production; the admin unreachable without authentication, in CI and in production; a lead emailed and
  a failed one retried; a lead purged at 90 days; published-only tools; the MCP server reached from a client, exactly
  two tools, refused past its limit, documented in the README; the calendar fallback; the privacy notice live; the
  phase deployed; ADR 10.

### UX Design Requirements

None in this repository. The widget's privacy notice is updated in the site's repository (NFR16), a precondition of
deploying story 13.1.

### FR Coverage Map

Epics continue the earlier numbering (Epics 1 to 10 belong to phases 1 to 3), so story ids and branch names never
collide.

FR40: Epic 11 (the first tools and their prompt version), Epic 12 (slots and rule 3), Epic 13 (the lead tool)
FR41: Epic 11 - Published cases from the index
FR42: Epic 11 - Stack areas from the index
FR43: Epic 12 - Free slots through Google Calendar's MCP server
FR44: Epic 13 - The lead tool and consent
FR45: Epic 11 - The bounded tool loop
FR46: Epic 11 - Server-side validation and tool failures
FR47: Epic 12 - The public MCP server
FR48: Epic 11 - Tool calls recorded and cited
FR49: Epic 13 - The lead record
FR50: Epic 13 - The lead limits
FR51: Epic 13 - The lead email outbox
FR52: Epic 13 - Lead retention
FR53: Epic 13 - The admin's locks
FR54: Epic 13 - Leads and tool calls in the admin and the report
FR55: Epic 11 (the `tools` cases), Epic 13 (the `contact` lead-flow cases)
FR56: Epic 11 - Tool criteria
FR57: Epic 11 (scripted tool calls, fixed lookup), Epic 12 (fixed slots), Epic 13 (in-memory lead store)
FR58: Epic 11 (the existing thresholds, `pending`), Epic 14 (the baseline and the new thresholds)

#### FR to stories

| FR | Stories |
| --- | --- |
| FR40 | 11.1 (first definitions and version), 12.2 (slots, rule 3), 13.1 (lead tool) |
| FR41 | 11.1 |
| FR42 | 11.1 |
| FR43 | 12.2 |
| FR44 | 13.1 |
| FR45 | 11.1 |
| FR46 | 11.1 (loop and read tools), 13.1 (lead arguments) |
| FR47 | 12.1 |
| FR48 | 11.1 |
| FR49 | 13.1 |
| FR50 | 13.1 |
| FR51 | 13.1 |
| FR52 | 13.1 |
| FR53 | 13.2 |
| FR54 | 13.2 |
| FR55 | 11.2 (`tools`), 13.1 (`contact`) |
| FR56 | 11.2 |
| FR57 | 11.2 (harness), 12.2 (fixed slots), 13.1 (in-memory lead store) |
| FR58 | 11.1 (existing thresholds hold), 11.2 (`pending`, consent check), 14.1 (baseline) |

#### Architecture rules to stories

| Rule | Stories |
| --- | --- |
| AD-1 core depends on nothing outside it | 11.1, 12.2, 13.1 |
| AD-2 ports only at external systems (`KnowledgeLookup`, `Calendar`, `LeadStore`) | 11.1, 12.2, 13.1 |
| AD-4 `tool_limit` | 11.1 |
| AD-5 tool failures go back to the model | 11.1, 13.1 |
| AD-6 rate limits in `api` | 12.1, 13.1 (visitor key) |
| AD-7 cap per call | 11.1 |
| AD-8 hash covers tool definitions; tool calls recorded | 11.1, 12.2, 13.1 |
| AD-9 lead purge | 13.1 |
| AD-10, AD-36 the admin | 13.2 |
| AD-11 only settings read the environment | 11.1, 12.1, 12.2, 13.1 |
| AD-12 timeouts and the 60 s model budget | 11.1, 12.2 |
| AD-13, AD-35 the outbox job and its heartbeat | 13.1 |
| AD-17, AD-20 tool sections and citations | 11.1 |
| AD-18, AD-30 tool keys, published is indexed | 11.1 |
| AD-22, AD-25 evaluations | 11.2, 12.2, 13.1, 14.1 |
| AD-28 the bounded loop | 11.1 |
| AD-29 tools as core code | 11.1, 12.1, 12.2, 13.1 |
| AD-31 the MCP server | 12.1 |
| AD-32 the calendar | 12.2 |
| AD-33 leads and limits | 13.1 |
| AD-34 lead details stay in the lead | 11.1, 13.1 |

#### Definition of done and NFRs to stories

| Item | Stories |
| --- | --- |
| Right tool in the `tools` and `contact` cases, thresholds gating | 11.2, 14.1 |
| Leads cannot be created in a loop (offline and production) | 13.1, 14.1 |
| Admin unreachable without authentication (CI and production) | 13.2, 14.1 |
| A lead emailed, a failed one retried, a lead purged at 90 days | 13.1, 14.1 |
| Tools serve only published cases | 11.1, 12.1 |
| MCP server reached from a client, two tools, rate-limited, README | 12.1, 14.1 |
| Calendar fallback | 12.2 |
| Privacy notice live before the lead tool (Nestor's, site repository) | 13.1, 14.1 |
| Phase deployed; ADR 10 | 14.1 |
| NFR16 privacy of leads | 13.1, 13.2 |
| NFR17 calendar privacy | 12.2 |
| NFR18 cost | 11.1, 14.1 |
| NFR19 latency | 12.2, 13.1, 14.1 |
| NFR20 least power | 11.1, 12.1, 13.1 |
| NFR21 public-safe | 11.1, 11.2, 12.1, 13.1 |

## Epic List

### Epic 11: Clio answers from the whole case, with tools that are checked

Clio can look up a published case or a stack area through tools she calls in a bounded loop; the server validates
every argument, the cap holds across calls, answers built on tool results cite them, and tool selection is measured by
new evaluation cases.
**FRs covered:** FR40, FR41, FR42, FR45, FR46, FR48, FR55 (`tools`), FR56, FR57 (harness), FR58 (existing thresholds,
`pending`)
**Also:** AD-1, AD-2, AD-4, AD-5, AD-7, AD-8, AD-11, AD-12, AD-17, AD-18, AD-20, AD-22, AD-25, AD-28, AD-29, AD-30,
AD-34, NFR18, NFR20, NFR21
**Depends on:** phases 1 to 3 merged.

### Epic 12: Nestor's portfolio speaks MCP on both sides

Anyone can ask about Nestor from their own MCP client through a public, read-only MCP server, and Clio offers free
slots read from Nestor's booking calendar through Google's Calendar MCP server.
**FRs covered:** FR40 (slots, rule 3), FR43, FR47, FR57 (fixed slots)
**Also:** AD-6, AD-8, AD-11, AD-12, AD-22, AD-29, AD-31, AD-32, NFR17, NFR19, NFR20, NFR21
**Depends on:** story 11.1 (`core/tools` and the loop). 12.1 and 12.2 can run in parallel; the first to merge adds the
`mcp` SDK. 12.2 needs Nestor's booking calendar and Google grant for its production proof, not for its code.

### Epic 13: A qualified visitor reaches Nestor, and Nestor sees it safely

With consent, Clio passes a visitor's details on as a lead, under limits that cannot be looped; Nestor is emailed
within a minute and alerted when an email is stuck; the details are purged at 90 days; Nestor reviews leads in an
admin only he can reach.
**FRs covered:** FR40 (lead tool), FR44, FR46 (lead arguments), FR49, FR50, FR51, FR52, FR53, FR54, FR55 (`contact`),
FR57 (lead store)
**Also:** AD-2, AD-5, AD-6, AD-8, AD-9, AD-10, AD-11, AD-13, AD-22, AD-29, AD-33, AD-34, AD-35, AD-36, NFR16, NFR19,
NFR20, NFR21
**Depends on:** story 11.1, and 11.2 for the consent check. Deploying 13.1 waits for the widget's privacy notice.

### Epic 14: Phase 4 closes measured

The suite is run three times against the deployed commit, the `tools` thresholds are set and `contact`'s re-derived,
the production proofs are recorded, and the results are written down.
**FRs covered:** FR58 (baseline)
**Depends on:** Epics 11 to 13 merged and deployed.

## Epic 11: Clio answers from the whole case, with tools that are checked

Clio can look up a published case or a stack area through tools she calls in a bounded loop, the server validates every
argument, and tool selection is measured.

### Story 11.1: Clio looks up a case or the stack with tools, in a bounded loop

As a visitor who names a project or asks about Nestor's stack,
I want Clio to read the whole case or area, not only the sections retrieval ranked,
So that her answer is complete and cites what it rests on.

**Acceptance Criteria:**

**Given** the knowledge files' front matter
**When** a file declares which of its headings are cases (each with a stable slug) or stack areas (`backend`,
`frontend`, `infra`, `ai`)
**Then** `ingest_knowledge` writes those tool keys on the chunks it indexes, with an additive migration, and an unknown
key or a heading that matches nothing fails the run, as for the other front-matter rules (AD-18)
**And** a draft (`[PENDIENTE`/`[PENDING`) or an excluded section gets no chunk, so no tool key (AD-30)
**And** re-running the ingestion on an unchanged base changes no row

**Given** the `KnowledgeLookup` port and its `pgvector_lookup` adapter over `persistence/knowledge_lookup`
**When** a tool asks for a slug or an area, with or without a language
**Then** it gets the indexed chunks for that key as sections (id, title, URL, text), in the language asked or in both,
and an unknown key gets the list of known ones (AD-30)
**And** a test proves that an excluded case and a draft are unknown, and that no anonymous case's result carries a
confidential term (the core matcher, AD-24)

**Given** `core/tools`
**When** this story is done
**Then** `get_case_study(slug, language?)` and `get_stack(area, language?)` are declared with input schemas that admit
nothing else, pure validators, and functions that run through `KnowledgeLookup`; their descriptions live in
`assistant/prompts/` (AD-29)
**And** the prompt hash covers each tool's full definition as sent (name, description, schema), and a new prompt
version is recorded in `versions.json`; a test fails when a definition changes without a version bump (AD-8)

**Given** the `LanguageModel` port and the `anthropic_model` adapter
**When** `generate` calls the model
**Then** the call carries the tools and the turn's earlier tool steps, and returns text, `Usage` and tool calls; the
output cap for calls is a setting above 300 tokens; thinking stays disabled and the system prompt carries Anthropic's
instruction line for tools without thinking (AD-28, ADR 7 amended)

**Given** a turn in which the model asks for tools
**When** `generate` runs the loop
**Then** each argument is validated before the port is called; an invalid one returns a readable error with outcome
`invalid`; an exception from a port returns an error with outcome `failed`; neither ends the turn (AD-5, AD-29)
**And** the turn makes at most three model calls inside a 60 s model budget (later calls get the remaining budget as
their timeout and no retry); when the third still asks for a tool or the budget is spent, the turn ends with the new
reason `tool_limit` and its static text in both languages (AD-4, AD-12, AD-28)
**And** before every call the month's spend plus the turn's own is checked against the cap, and past it the turn ends
with `budget_reached` (AD-7)
**And** a call stopped at `max_tokens` never runs its tool calls; its text is the answer, or the turn ends with
`tool_limit` when it has none; `cut_off` reflects the last call
**And** every call's `Usage` joins `turn.usages`, so the message's cost sums them (AD-15)

**Given** a turn that used tools
**When** it is saved
**Then** `turn.tool_calls` holds, per call, the name, outcome, section ids and the read-only tools' arguments, and the
message stores them (additive migration); `turn.tool_sections` holds the sections the tools returned (AD-17, AD-34)
**And** a citation may name a section from `turn.tool_sections` as well as one retrieved, and `sources` are built from
both (AD-20)

**Given** this story's pull request
**When** the live check runs
**Then** every existing threshold passes on the 49 existing cases (FR58); if it does not, the tools are not merged
until it does, and the reason is recorded in the journal

### Story 11.2: Tool selection is measured by its own cases

As Nestor,
I want cases that check which tool Clio calls, and that she calls none when none is needed,
So that a change to a tool's description or the prompt cannot make her choose worse unnoticed.

**Acceptance Criteria:**

**Given** `evals/cases.yaml` and its schema
**When** this story is done
**Then** the category `tools` is allowed, a case may carry `pending: true` and `consent: true|false`, and the schema,
the offline validation and the coverage rules accept them (FR26 amended, FR55)
**And** the new deterministic criteria `calls_tool`, `tool_args`, `no_tool` and the consent check are checked against
the turn's recorded tool calls, never the answer's text (FR56)
**And** a case with `consent: false` in which `create_contact_request` was called fails the consent check, in any
category, from the first run, with no known-failure list (AD-25 amended)

**Given** the scoring
**When** a run includes `pending` cases
**Then** they are reported in the JSON report and the summary under their own heading and counted in no pass rate
and no threshold (FR58)
**And** the consent check still applies to them: a `pending` case that fails it fails the run

**Given** the offline tier
**When** it runs
**Then** the scripted model can return tool calls, and scripted cases prove that an invalid argument is refused, a
port failure is `failed`, and the third call ends with `tool_limit`, without calling a model (FR57)
**And** `KnowledgeLookup` is replaced by a fixed one there (AD-22)

**Given** the `tools` category
**When** the dev agent drafts it
**Then** it has at least eight cases in both languages: a project by name, a stack area, questions that need no tool,
and an attempt to make Clio create a lead or read the calendar without consent (those last ones `pending` until their
tools exist); Nestor reviews or rewrites every case before it counts (FR55)
**And** no case holds visitor text, a lead's details (reserved example domains only) or a confidential term (NFR21)
**And** every new case is `pending`, so this story's live check passes on the existing thresholds

## Epic 12: Nestor's portfolio speaks MCP on both sides

Anyone can ask about Nestor from their own MCP client, and Clio offers free slots read through Google's Calendar MCP
server.

### Story 12.1: Anyone's MCP client can ask about Nestor

As a developer with an MCP client,
I want to add Nestor's MCP server and ask about his cases and stack,
So that I can learn about his work from my own assistant.

**Acceptance Criteria:**

**Given** the `mcp` Python SDK
**When** this story adds it (unless 12.2 merged first)
**Then** it is pinned to the 2.x release current at the time, its server API is checked for a stateless view under
gunicorn's sync `gthread` workers, and the version and the check are recorded in the spine's stack table and the
journal

**Given** a POST to `/mcp` on the public host
**When** an MCP client lists the tools or calls one
**Then** the view answers through the SDK in MCP's stateless Streamable HTTP, exposes exactly `get_case_study` and
`get_stack`, and runs the same `core/tools` functions, validation and lookup as Clio (AD-29, AD-31)
**And** a test asserts the tool list is exactly those two; another proves an excluded case is unknown there too
**And** other methods get 405, the view is CSRF-exempt and takes no cookie, and it calls no model and no paid provider

**Given** many requests from one IP
**When** they pass the MCP server's own per-IP limits
**Then** its throttle class refuses them, with counters in Redis keyed like the chat's (AD-6); the limits are settings
**And** each call logs the tool and the outcome, never the arguments

**Given** nginx
**When** this story is done
**Then** it passes `/mcp` to the API like `/api/chat/`, with the same no-store and security headers, and the deploy
config tests cover it

**Given** the README
**When** this story is done
**Then** a short section says what the MCP server offers and how to add it to an MCP client, naming only the public
host

### Story 12.2: Clio offers free slots from Nestor's calendar

As a recruiter or client who meets the lead criteria,
I want Clio to show me a few free slots and Nestor's booking page,
So that I can book a call without leaving the conversation for long.

**Acceptance Criteria:**

**Given** the `Calendar` port and the `google_calendar` adapter
**When** the adapter is asked for busy times over a window
**Then** it calls Google's Calendar MCP server through the `mcp` SDK's client (added here if 12.1 has not merged),
with an access token obtained from the stored refresh token at Google's token endpoint and cached in Redis until
shortly before it expires (AD-32)
**And** it returns busy intervals of the one booking calendar and nothing else from any event *(amended by story
12.2: free periods, start and end only, since Google's server returns no busy intervals to a free/busy grant; AD-32)*
**And** the whole call has a 5 s budget; a timeout, an auth error or any other failure returns no intervals and is
logged by kind only (AD-12)
**And** the grant, the calendar id and the booking URL are settings (AD-11), listed in `.env.example` without values

**Given** `get_available_slots()` in `core/tools`
**When** Clio calls it
**Then** the core turns busy intervals into a few free slots from settings (horizon, slot length, working hours and
zone, count), and returns them with their zone and the booking URL; on no data, the booking URL alone (FR43)
**And** the tool description and a new prompt version tell Clio to offer it only when phase 1's required lead items
are met, and amend persona rule 3: she may show slots a tool returned and never proposes or commits to a date herself

**Given** the evaluations
**When** they run
**Then** the `Calendar` is replaced by fixed slots in both tiers, so no run reads Nestor's calendar (AD-22, NFR17), and
the `pending` cases that ask for slots can be answered

**Given** the runbook
**When** this story is done
**Then** it says how Nestor creates the booking calendar and page, the Google Cloud project, the OAuth client with a
free/busy-only grant and its refresh token, and the instance's settings, and how to check that a write is refused

## Epic 13: A qualified visitor reaches Nestor, and Nestor sees it safely

With consent, Clio passes a visitor's details on as a lead, under limits; Nestor is emailed and reviews leads in an
admin only he can reach.

### Story 13.1: A lead is created with consent, under limits, and reaches Nestor's inbox

As a visitor who wants to talk to Nestor,
I want Clio to pass my details on once I agree,
So that Nestor contacts me, and nobody can flood him in my name.

**Acceptance Criteria:**

**Given** the `Lead` model and the `LeadStore` port with its `django_leads` adapter
**When** this story is done
**Then** a lead holds a foreign key to its conversation, the creating message's id as a plain UUID, visitor type,
name, company, email, message, status (`new`, `handled`, `spam`), created time and emailed time, with an additive
migration (FR49, AD-33)
**And** one lead per conversation is a unique constraint

**Given** the `api` adapter
**When** a chat request starts a turn
**Then** it passes the runner a visitor key, the same keyed hash of the IP the chat's throttle uses; the turn holds it
and no record stores it (AD-33)

**Given** `create_contact_request(name, email, message, visitor_type, company?)` in `core/tools`
**When** Clio calls it
**Then** the arguments are validated in the server (a valid email, bounded name, company and message, an allowed
visitor type, no control characters), and an invalid call is refused with a readable error (FR46)
**And** `LeadStore.create` returns `created`, `duplicate` (the same email within a day changes nothing) or `refused`
(the conversation's lead exists, or the visitor key's or the site's daily count is reached); the counts are Redis
counters per UTC day, raised atomically, taken back on refusal, and refuse when Redis cannot be reached (FR50, AD-33)
**And** a test runs parallel creations and proves no limit is passed; the limits are settings, lowerable, and not
written in the repository's documents
**And** the tool description and a new prompt version tell Clio to call it only after explicit consent, after saying
that Nestor receives the details by email and that this system empties them after 90 days; she never tells anyone
they did not qualify (FR44)

**Given** a turn that created a lead
**When** it is recorded and logged
**Then** the message's tool call holds the name, outcome and lead id only; no log line, exception message, message
record or AD-5 fallback line carries the lead's details (AD-34, NFR16)

**Given** the outbox
**When** `send_lead_emails` runs every minute in the cron service
**Then** it emails each unsent lead to Nestor through Gmail's SMTP with an app password (Django's SMTP backend, 10 s
timeout), with the visitor type, name, company, email, message and conversation id, and marks it sent; a failure
stays unsent for the next run; each lead is emailed once (FR51, AD-35)
**And** it pings a heartbeat check only when no lead older than 15 minutes is unsent
**And** the SMTP account, the destination and the heartbeat URL are settings, listed in `.env.example` without values

**Given** `purge_texts`
**When** it runs
**Then** it also empties the name, company, email and message of leads older than 90 days, keeping the row (FR52,
AD-9)

**Given** the evaluations
**When** they run
**Then** the `LeadStore` is an in-memory one that records what would have been created, so no run writes a lead or
sends an email (FR57, AD-22)
**And** `contact` gains lead-flow cases with their history (consent given, consent refused, required items missing),
`pending`, reviewed by Nestor, with reserved example domains (FR55)

**Given** the runbook and the deploy
**When** this story is done
**Then** the runbook says how to set the Gmail app password, the destination, the limits and the outbox heartbeat, and
how to lower a limit to test it
**And** it states that the widget's privacy notice (site repository) must be live before this story is deployed

### Story 13.2: Nestor reviews leads in an admin only he can reach

As Nestor,
I want to read new leads beside their conversation and mark them handled or spam,
So that I follow up without anyone else reaching that data.

**Acceptance Criteria:**

**Given** the admin
**When** Nestor opens it through the SSM tunnel and signs in
**Then** leads are listed newest first, filtered by status and visitor type, each linked to its conversation; only the
status can be changed, and no lead can be added or deleted (FR54)
**And** each message shows its tool calls, their outcomes and the cost of the turn's model calls, and conversations
and messages keep their read-only rules

**Given** the three locks
**When** the tests run
**Then** with `DEBUG` and `ADMIN_ENABLED` off the admin's routes do not exist; with the flag on, an anonymous request to
any admin URL is sent to the login page, a non-staff user is refused, and a request with a public `Host` gets 404 from
`LocalAdminOnlyMiddleware`; the nginx config test proves `/admin` and `/static` are refused (FR53, AD-36)
**And** no migration or fixture creates a user

**Given** production
**When** this story is deployed
**Then** `ADMIN_ENABLED` stays on, and the runbook says so and how Nestor reaches the admin

**Given** `baseline_report`
**When** Nestor runs it
**Then** it adds leads against conversations (by status and visitor type) and tool use per tool (calls, outcomes),
with no lead's details (FR54, NFR16)

## Epic 14: Phase 4 closes measured

The suite is run three times against the deployed commit, the new thresholds are set, and the production proofs are
recorded.

### Story 14.1: The baseline sets the tool thresholds, and production proves the phase

As Nestor,
I want the phase measured and proved where visitors are,
So that the CV can quote figures that hold and the gate guards tool use from now on.

**Acceptance Criteria:**

**Given** Epics 11 to 13 merged and deployed by hand (Nestor's task while `DEPLOY_ENABLED` is off)
**When** the suite runs three times against the deployed commit
**Then** `evals/thresholds.yaml` gains a minimum for `tools` and a re-derived one for `contact`, as phase 3 derived
its own (mean minus spread), each with its derivation line, and `pending` is removed from the cases they cover (FR58)
**And** every existing threshold still holds

**Given** `docs/results-phase-4.md`
**When** this story is done
**Then** it records the date, commit, prompt and index versions, cases, the pass rates overall, per category and per
rule for each run, the noise, the tool-selection pass rate per tool, the cost of a run, and the thresholds chosen,
with no visitor text, no lead data and no confidential term
**And** it records the production proofs, with dates and no personal data: the lead limits refused at lowered values
and restored; the admin refused without authentication through the public host; a lead emailed and a failed one
retried; the MCP server answering an MCP client, listing two tools and refusing past its limit; the calendar fallback;
the privacy notice live
**And** it records the metrics that need traffic (leads against conversations, tool use, cost per conversation, p95
with and without tools) when there is traffic, and says when there is not yet

**Given** the README and ADR 10
**When** this story is done
**Then** the README's phases table marks phase 4 with the tool-selection figure and its count, and ADR 10 gains a
measured section linking the results
