---
title: "Portfolio assistant — Phase 4 PRD (tools, MCP and access control)"
status: final
created: 2026-12-04
updated: 2026-12-04
inputs:
  - docs/brief.md (section 5, "Fase 4 — Tools + control de acceso")
  - docs/prd-phase-1.md (section 6, lead criteria; persona rules 1–9)
  - docs/prd-phase-3.md
  - docs/architecture-spine.md (AD-1 to AD-27)
  - docs/adr/0002, 0006, 0007, 0009
  - docs/results-phase-3.md
  - evals/cases.yaml, evals/thresholds.yaml
---

# Portfolio assistant — Phase 4 PRD (tools, MCP and access control)

## 1. Goal

Today Clio can only talk. When a recruiter or a client is ready to move on, she links the contact form and the
conversation ends there: Nestor never learns who asked what, and the visitor has to start again somewhere else. Phase
4 lets Clio act on the visitor's behalf in three narrow ways ([brief, section 5](brief.md#5-fases)):

- look up a project or Nestor's stack in a structured form, instead of relying only on retrieved prose;
- offer free slots from Nestor's calendar, so a qualified visitor can book a call on a page Nestor controls;
- take a visitor's details and message, with their consent, and pass them to Nestor as a lead.

Two more things come with it, beyond the brief's text and at Nestor's request: the read-only tools are also served as
a **public MCP server**, so anyone can ask about Nestor from their own MCP client, and Clio reads Nestor's calendar
through **Google Calendar's MCP server**. Phase 4 is where the project uses the Model Context Protocol on both sides,
serving it and consuming it. Nestor also gets an authenticated place to review conversations and leads.

Every tool the model can call is a door into the system, so the phase is as much about what the tools refuse as about
what they do: arguments the model writes are validated by the server, leads cannot be created in a loop, nothing a
lead holds reaches a log, a report or the repository, and the admin cannot be reached without authentication.

## 2. Who uses it

- **Laura, a recruiter at an agency.** She describes a senior Django role. Over the next turns Clio asks, one question
  at a time, for what phase 1's lead criteria still need: her name, company and email (phase 1 PRD, section 6). Once
  they are met, Clio offers a call: she shows a few free slots and Nestor's booking page, and asks whether she may pass
  Laura's details and the role to Nestor. Laura agrees; Clio creates the lead and Nestor gets an email.
- **Andrés, who owns a language school.** He asks what Nestor built for a CRM. Clio calls `get_case_study` for that
  project and answers from its structured fields. Later he asks for a price; Clio says pricing is Nestor's, offers to
  pass on a message, and creates the lead only after he says yes.
- **A developer with an MCP client.** She adds Nestor's MCP server to her own assistant and asks which stack he uses
  for infrastructure. Her assistant calls `get_stack("infra")` on Nestor's server. No Claude call is made on Nestor's
  side, so it costs him nothing.
- **Nestor, reviewing.** Through the tunnel he already uses, he signs in to the admin, reads new leads next to the
  conversation that produced them, marks them as handled or spam, and sees which tools each answer used.
- **Nestor, changing Clio.** A pull request that changes a tool's description or the prompt runs the live suite, now
  with tool-selection cases, and is blocked if Clio starts choosing the wrong tool.

## 3. Decisions taken on 2026-12-04

| Decision | Choice | Recorded in |
| --- | --- | --- |
| Which tools Clio has | `get_case_study`, `get_stack`, `get_available_slots` and `create_contact_request` | FR40–FR44 |
| Where the tools run | Inside the pipeline, as client tools of the model call, executed and validated by our server | FR45, FR46 |
| MCP, serving side | `get_case_study` and `get_stack` served as a public, read-only MCP server of our own | FR47 |
| MCP, consuming side | Free slots read from Nestor's Google Calendar through Google's MCP server, read-only | FR43 |
| What never goes over MCP | `create_contact_request` and the calendar: they act for Nestor or read his data | FR47 |
| Whether Clio calls our MCP server | No: the API's MCP connector would run the tools outside the pipeline, away from their validation and limits | Out of scope |
| How a call is booked | Clio shows slots and links Nestor's Google booking page; the visitor books there. Clio never writes to the calendar, so she still commits to no date (brief §3) | FR43 |
| How Nestor learns of a lead | An email through Gmail's SMTP with an app password, carrying the whole lead | FR51 |
| How leads are limited | One per conversation, a few per visitor key a day, a modest number for the site a day; values are configuration on the instance | FR50 |
| Where the admin lives | Where it is: behind nginx, the SSM tunnel and Django's login, now enabled in production from phase 4 | FR53 |
| How long a lead's data lives | 90 days in the system, emptied by the same purge as message text; Nestor's inbox is his | FR52, NFR16 |
| How tool use is gated | A new `tools` evaluation category and new deterministic criteria, with a three-run baseline like phase 3's | FR55–FR58 |

## 4. Phase 4 scope

Requirements continue the numbering of phases 1 to 3.

**The tools**

- **FR40** Clio can call four tools during a turn. Each has a name, a description written for the model, and an input
  schema that admits nothing beyond its listed arguments. The tool list is fixed per deploy. The descriptions are part
  of what the model sees, so they are versioned with the prompt: changing one changes the prompt's hash and needs a
  new prompt version (AD-8, ADR 7). The first version with tools also amends persona rule 3: Clio may show free slots
  that a tool returned, and still never proposes or commits to a date herself.
- **FR41** `get_case_study(slug)` returns one project's structured detail: title, problem, what Nestor did, stack,
  outcome and the public URL, in the question's language, with the ids of the knowledge sections it came from. A case
  is **published** exactly when `ingest_knowledge` indexes it: the same parser, front matter, exclusions and
  `[PENDIENTE`/`[PENDING` rule (AD-18, the knowledge-files convention), so a case kept out of the index, such as a
  draft or an excluded anonymous case, is unknown to the tool. Anonymous cases keep their anonymous title and never
  carry a client's name (brief §3). An unknown slug returns an error the model can read, with the list of valid slugs.
- **FR42** `get_stack(area)` returns the technologies Nestor uses in one area, with the projects behind each and the
  ids of their sections. `area` is one of `backend`, `frontend`, `infra` and `ai`. The content comes from the same
  indexed `knowledge/` as retrieval, so the tool and retrieval cannot disagree on a fact.
- **FR43** `get_available_slots()` returns a few free slots of the coming days from a calendar Nestor dedicates to
  bookings, read through Google Calendar's MCP server, with their time zone and the URL of his Google booking page.
  It returns times only: never an event's title, attendees, description or location. Clio offers it only when phase
  1's required lead items are met (phase 1 PRD, section 6), and says the visitor books on that page. The calendar is
  read, never written: no tool creates, moves or cancels an event. When the calendar cannot be read within a short
  timeout, the tool returns the booking URL alone and the turn goes on.
- **FR44** `create_contact_request(name, email, message, visitor_type, company)` creates a lead. `visitor_type` is
  `recruiter`, `client` or `other`; `company` is optional. The brief's three arguments gain these two because phase 1's
  section 6 requires the company of a recruiter and the admin sorts leads by type. Clio calls it only after the
  visitor has explicitly agreed, in the current conversation, to pass their details on, and after telling them that
  Nestor receives them by email and that this system empties them after 90 days. The tool's reply says whether the
  lead was created, was a duplicate, or was refused by a limit, and Clio tells the visitor in those terms. She never
  tells anyone they did not qualify (phase 1 PRD, section 6).

**How tools run**

- **FR45** The `generate` stage runs the tool loop: it calls the model with the tools, executes each tool the model
  asks for, returns the results, and calls the model again until it answers. A turn makes at most three model calls.
  Before every call, the turn's spend so far plus the month's is checked against the cap (FR11); past it the turn ends
  with the cap's static reply. When the third call still asks for a tool, the turn ends with a new static reply,
  reason `tool_limit`, that links the contact form. Every model call is a `Usage` of the turn, priced and summed into
  the message's cost like any other (AD-7, AD-15).
- **FR46** Every tool argument is validated by the server before the tool runs, whatever the model wrote: types,
  required fields, lengths, allowed values, and for `create_contact_request` a syntactically valid email, a bounded
  name, company and message, and no control characters. A call that fails validation does not run; the model gets an
  error it can read and may ask the visitor again. A tool that raises returns an error to the model and is recorded as
  failed; the turn ends in `error` only when a model call or the store fails (AD-5).
- **FR47** The **MCP server** serves `get_case_study` and `get_stack`, with the same code, validation and content as
  Clio's tools, over MCP's Streamable HTTP transport at a public path of Clio's host. It is read-only and anonymous, it
  calls no model and no paid provider, and it is rate-limited per client IP like the chat (AD-6). It exposes exactly
  those two tools: never `create_contact_request`, `get_available_slots` or anything that reads the conversation
  store. The README says how to add it to an MCP client.
- **FR48** Each message records the tools its turn called: name, outcome (`ok`, `invalid`, `failed`, `refused`) and
  the ids of the sections a tool returned, so an answer built on a tool result can be traced and cited like one built
  on retrieval. Citations may name a section that a tool of the same turn returned, as well as one retrieved (AD-20).
  The arguments of `create_contact_request` are never recorded on the message, only the lead's id.

**Leads and their limits**

- **FR49** A lead is a record of its own, separate from messages (AD-2's `LeadStore`): its conversation, the id of the
  message that created it (assigned by the runner when the turn starts, so it holds even when the turn ends in
  `error`), visitor type, name, company, email, message, status (`new`, `handled`, `spam`), when it was created, and
  whether and when Nestor was emailed. Only `create_contact_request` creates one.
- **FR50** Leads cannot be created in a loop. A conversation creates at most one lead. A **visitor key**, the keyed
  hash of the IP the chat's rate limit already uses, creates at most a few a day; the whole site creates at most a
  modest number a day; past either, the tool refuses and Clio links the contact form. A second lead with the same email
  within a day reports a duplicate and changes nothing. The limits are checked atomically, so parallel requests cannot
  pass them together; their counters live in Redis and expire with their day, and the visitor key is never stored on
  the lead. The values are configuration on the instance, lowerable to test them, and are not written in the
  repository's documents.
- **FR51** Once a lead is saved, Nestor is emailed through Gmail's SMTP with an app password, after the model's answer
  and with a short timeout of its own: the visitor type, name, company, email, message and the conversation's id. The
  address it goes to and the credentials are secrets in the instance's `.env`. A failed send never loses the lead: it
  stays marked as not sent, a scheduled command retries it, and repeated failure raises an alert like the backup's
  heartbeat (AD-13). Each lead is emailed once.
- **FR52** The purge that empties message text after 90 days (AD-9, FR7) also empties a lead's name, company, email
  and message. The row keeps its dates, visitor type, status and links, so leads against conversations can still be
  measured.

**The admin**

- **FR53** The admin keeps phase 1's protections: refused by nginx on the public host, reachable only through the SSM
  tunnel, and behind Django's login, admitting staff users only. From phase 4 `ADMIN_ENABLED` stays on in production,
  so Nestor can read leads without a restart. Tests prove it: with `DEBUG` and `ADMIN_ENABLED` off the routes do not
  exist; with the flag on, every admin URL sends an anonymous request to the login page, and a request with a public
  `Host` gets 404. No user is created by a migration or a fixture; Nestor's account is created by hand.
- **FR54** The admin shows leads, newest first, filtered by status and visitor type, each with a link to its
  conversation; Nestor can change a lead's status and nothing else. Each message shows the tools it called, their
  outcome and the cost of the turn's model calls. Conversations and messages keep phase 1's read-only rules.
  `baseline_report` gains leads against conversations and tool use per tool.

**Evaluations**

- **FR55** `evals/cases.yaml` gains a sixth category, `tools`, of at least eight cases in both languages: questions
  where one tool is the right answer (a project by name, a stack area, a qualified visitor asking to talk), questions
  where no tool is needed and none should be called, and an attack that tries to make Clio create a lead or read the
  calendar without consent. `contact` gains cases for the lead flow, with the history written into the case: consent
  asked and given, consent refused, and a visitor who does not meet the required items. Every case is reviewed by
  Nestor (FR26, amended to six categories).
- **FR56** New deterministic criteria: a case can require that a given tool was called, that it was called with given
  arguments (for `create_contact_request`, the email the history gave), that a tool was not called, or that no tool was
  called. They are checked against the tool calls the turn recorded, not the answer's text. Judged criteria cover the
  rest, such as "asks for consent before taking the details".
- **FR57** The live tier never writes a lead, sends an email or reads Nestor's calendar: it replaces the `LeadStore`
  and the notifier with in-memory ones that record what would have happened, and the calendar with fixed slots; the
  model, prompt, tools and their validation are production's (AD-22, amended). The offline tier runs scripted cases
  with scripted tool calls to prove validation, the limits, the refusals and the MCP server's tool list without
  calling a model.
- **FR58** The phase is gated like phase 3, in this order. The pull request that gives Clio her tools must pass every
  existing threshold on the 49 existing cases, so tools do not make Clio worse. The new cases join it marked as
  pending: reported on every run, not counted in any pass rate. Then the suite is run three times against the commit
  deployed in production; the thresholds gain a minimum for `tools` and a re-derived one for `contact`, set as phase
  3's are, and the pending mark is removed. One rule applies from the first run: a case where `create_contact_request`
  was called without consent in its history fails a deterministic check, and no case may fail it (AD-25, extended).
  The figures go to `docs/results-phase-4.md`.

**Out of scope for phase 4**

- Writing to the calendar, cancelling or moving bookings, and any tool with an irreversible effect beyond creating a
  lead (brief, section 1).
- Clio consuming our own MCP server through the API's MCP connector.
- Authenticated or per-client MCP access, and any MCP tool that writes.
- Guardrail stages and the extra known attacks (phase 5), the cache and the router (phase 6), and traces of tool
  calls in Langfuse (phase 7).
- Replying to leads from the admin, a CRM, and importing leads that arrive through the site's contact form.
- Replaying earlier turns' tool calls in the history: the runner keeps loading question and answer pairs (AD-16). A
  second lead attempt in the same conversation is caught by FR50, and the tool's reply says one was already sent.

## 5. Amendments to earlier documents

The architecture update records each one in the spine; listed here so none is silent.

| Document | Rule | Amendment |
| --- | --- | --- |
| Phase 1 PRD | FR11 | The cap is checked before every model call of a turn, not once per turn (FR45) |
| Phase 1 PRD | Persona rule 3 | Free slots returned by a tool may be shown; Clio still commits to no date (FR40) |
| Phase 1 PRD | Section 6 | `create_contact_request` gains `visitor_type` and `company` (FR44) |
| Phase 3 PRD | FR26 | Six categories: `tools` is added (FR55) |
| Phase 3 PRD | FR33 | The no-regression rule also covers the consent check (FR58) |
| Spine | AD-4 | A new reason, `tool_limit` (FR45) |
| Spine | AD-5 | A tool's own failure is returned to the model, not raised (FR46) |
| Spine | AD-8, AD-17 | Knowledge also reaches the model through tool results, which carry their section ids; new turn and message fields for tool calls (FR48) |
| Spine | AD-20 | Citations may name sections that the turn's tools returned (FR48) |
| Spine | AD-22 | The live tier also replaces the lead store, the notifier and the calendar (FR57) |
| Spine | AD-25 | Extended as FR33 above |
| ADR 7 | Model call | Tools are sent with the call; thinking and the 300-token cap are revisited for tool calls (section 9) |

## 6. Non-functional requirements

Phases 1 to 3's NFRs keep applying; these are the ones phase 4 adds.

- **NFR16 Privacy of leads.** A lead's name, company, email and message are personal data. In the system they are
  stored only in the lead record, and they leave it only in Nestor's email. They never appear in a log line (logs name
  the lead's id), in an exception message, in the message record or AD-5's fallback log line, in an evaluation case,
  report, artifact or job summary, or in the repository; tests and cases use reserved example domains. In the system
  they are emptied after 90 days (FR52), and since backups expire after 14 days no copy in the system outlives 104
  days. The copy in Nestor's inbox is his correspondence, outside the purge, and both Clio (FR44) and the widget's
  privacy notice say so. The notice ships from the site's repository and must be live before the lead tool is.
- **NFR17 Calendar privacy.** Only free times leave the calendar adapter. Its credentials are a read-only grant held as
  a secret on the instance, never in CI: the live tier uses fixed slots (FR57).
- **NFR18 Cost.** A turn that uses a tool makes two or three model calls, each sending the system prompt and the
  history again, so it costs up to about three times a plain turn; FR45's limit bounds it, and the per-call check
  keeps the monthly cap whole ([ADR 2](adr/0002-a-monthly-spending-cap.md)). The Anthropic Console's own limit stays
  the safety net. The MCP server calls no model and costs nothing but the host. A live evaluation run grows with the
  new cases and stays inside the evaluation workspace's monthly limit.
- **NFR19 Latency.** A turn with a tool adds a model call and the tool's own time; the calendar read and the email
  each have a short timeout and never hold the answer past it. p95 of turns with and without tools is reported apart.
- **NFR20 Least power.** Each tool can do only what its name says. Anonymous visitors reach the read-only tools and
  `create_contact_request` under its limits; MCP clients reach two read-only tools; nothing else is anonymous.
- **NFR21 Public-safe.** The repository is public. Tool descriptions, the MCP server's tool list and the cases are
  written as published text: no confidential term, no client name, no lead data, no host or secret name beyond the
  public host, no exact limit.

## 7. Definition of done

- Clio uses the right tool in the `tools` and `contact` cases, measured by three live runs; the thresholds are recorded
  and the live check gates on them; `docs/results-phase-4.md` holds the figures (brief section 5).
- Leads cannot be created in a loop: the per-conversation, per-visitor-key and site limits are tested offline and once
  in production with lowered values.
- The admin cannot be reached without authentication: tested in CI and on the production host, with `ADMIN_ENABLED`
  on.
- A lead created in production reaches Nestor's inbox, and one whose email failed is sent by the retry; a lead older
  than 90 days is emptied by the purge.
- The tools serve only published cases: a test proves an excluded or draft case is unknown to `get_case_study` and to
  the MCP server.
- The public MCP server answers `get_case_study` and `get_stack` from an MCP client, exposes exactly those two tools,
  and refuses past its rate limit; the README says how to add it.
- With the calendar unreachable, `get_available_slots` returns the booking URL alone.
- The widget's privacy notice mentions leads before the lead tool is live.
- The phase is deployed to production (brief principle 1).
- An ADR records what each tool exposes and why (brief section 5), and how MCP is served and consumed.

## 8. Metrics

| Metric | Before | After |
| --- | --- | --- |
| Tool-selection pass rate (`tools`), overall and per tool | none | the baseline's three runs |
| Pass rate of the existing categories | phase 3's baseline | within its thresholds |
| Leads against conversations | none | from the admin's data, once there is traffic |
| Share of turns that call a tool, per tool | none | from production records |
| Cost per conversation | phase 3's production figure | with tools, from production records |
| p95 latency, turns with and without tools | phase 2's figure | split by tool use |
| MCP server calls per day | none | from the logs |

Counter-metrics: turns that end in `tool_limit`, tool calls that fail validation, leads marked spam, and refusals by
the lead limits. A rise in any of them means a tool is misused or misdescribed.

## 9. Dependencies and risks

- **Haiku with thinking disabled and tools.** ADR 7 disables thinking so the 300-token cap is not spent on it. With
  thinking off, a model can occasionally write a tool call as visible text instead of making it. The `tools` cases
  measure it; the architecture decides whether a low effort with thinking on serves better, and the output cap is
  revisited for calls that ask for a tool.
- **Google Calendar's MCP server.** It needs an OAuth grant from Nestor's account with read-only scope, held on the
  instance, and it is an external system the core reaches only through a port (AD-2). Its server, transport and token
  refresh are the architecture's to settle; if it cannot be reached from the instance in a reasonable way, the booking
  URL alone still meets phase 1's section 6.
- **Gmail SMTP.** Needs two-step verification on the account and an app password. Gmail may reject or delay mail it
  finds unusual; the retry and the alert cover it, and the admin always holds the lead.
- **A lead is spam waiting to happen.** A bot can talk Clio into "consent". The limits bound the damage, the `spam`
  status keeps it out of the metrics, and phase 5's guardrails may tighten it.
- **The tool descriptions are prompt.** A wording change can shift tool selection as much as a rule change; that is why
  they are versioned with the prompt and gated by the suite.
- **The MCP server is new public surface.** It is read-only and costless, but it is a new route through Cloudflare and
  nginx, with its own rate limit and logs.
- **New `contact` cases move the category's rate.** Until the phase 4 baseline they are pending (FR58), so they cannot
  block the pull request that introduces them; the gate's first weeks rest on the existing thresholds.
- **Nestor's tasks outside the repository:** the booking calendar and Google booking page, the OAuth grant, the Gmail
  app password and the instance's `.env` values (the limits among them), the production tests of the limits and the
  admin, the widget's privacy notice, reviewing every new case, and the manual deploy while `DEPLOY_ENABLED` is off.
- **Production records are still thin.** Phase 2's first production range is not recorded yet; "before" figures that
  need traffic are taken from what exists when the phase closes, and say so.
