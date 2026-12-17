# 10. Tools, and MCP on both sides

- **Status:** Accepted
- **Date:** 2026-12-04

## Context

Phase 4 lets Clio act ([PRD phase 4](../prd-phase-4.md), [brief, section 5](../brief.md#5-fases)). She looks up a
project or the stack, offers free slots from Nestor's calendar, and passes a visitor's details on as a lead. The brief
asks for an ADR on what each tool exposes and why. Nestor also wanted the phase to use the Model Context Protocol, so
it serves MCP and consumes it, and this ADR records how.

Four constraints shape it. Every argument the model writes is untrusted, because a visitor can steer the model. A
lead holds personal data, and the repository and everything CI publishes are public
([ADR 1](0001-a-separate-public-repository.md)). Every model call costs money under a monthly cap
([ADR 2](0002-a-monthly-spending-cap.md)), and a tool call means at least one more model call. And the core is
hexagonal ([ADR 6](0006-a-hexagonal-core-with-a-pipeline-of-stages.md)): a tool that reaches the database, a calendar
or a store does so through a port, and the evaluations swap those ports for fakes.

## Decision

**What each tool exposes.**

| Tool | Who can call it | What it returns | What it never does |
| --- | --- | --- | --- |
| `get_case_study(slug, language)` | Clio, and anyone through our MCP server | A published case's sections, in the language asked for or in both: title, problem, what Nestor did, stack, outcome, public URL, and the sections' ids | Serve a case the index does not hold, so no draft and no excluded anonymous case; name a confidential client |
| `get_stack(area, language)` | Clio, and anyone through our MCP server | The technologies of `backend`, `frontend`, `infra` or `ai`, with the projects behind each and their sections' ids | Read anything but the index |
| `get_available_slots()` | Clio only | A few free slots of the coming days, with their zone, and the URL of Nestor's booking page | Write to the calendar; return an event's title, attendees, description or location |
| `create_contact_request(name, email, message, visitor_type, company)` | Clio only, after the visitor's explicit consent | Whether the lead was created, was a duplicate, or was refused by a limit | Run over MCP; run past its limits; let its arguments reach a log, a message record or a report |

The read-only tools exist because retrieval returns prose ranked by similarity, and a question that names a project or
an area deserves the whole of it. They read only what the ingestion indexed, so "published" has one definition, and
retrieval and the tools cannot disagree. The calendar tool exists so that phase 1's lead criteria can end in a call
whose dates are always Nestor's: the visitor books on Google's own page. The lead tool is the only one that writes, and
it writes only a lead.

**Where tools run.** All four are client tools: the model asks, and the `generate` stage runs them in our server,
validates every argument first, and returns the result. A tool is core code with one implementation, and its
description lives beside the prompt, under the prompt's version. A turn makes at most three model calls inside a 60-second budget, and checks the
monthly cap before each. Calls carry a larger output cap than ADR 7's 300 tokens, so a tool call's arguments fit. Thinking stays disabled, as ADR 7 set it, with the instruction Anthropic recommends for tools
without thinking. The tool-selection cases decide whether that holds.

**MCP, serving.** `get_case_study` and `get_stack` are also a public MCP server: a POST-only view at `/mcp` in the API's
own gunicorn, built on the official `mcp` Python SDK 2.x, speaking the stateless Streamable HTTP of MCP revision
2026-07-28. It is anonymous and read-only, calls no model, and is rate-limited per IP like the chat. It serves exactly
those two tools.

**MCP, consuming.** `get_available_slots` reads a calendar Nestor dedicates to bookings through Google's Calendar MCP
server, with an MCP client from the same SDK. The OAuth grant holds only the free/busy scope, so Google refuses any
write. The adapter keeps start and end times only. It gives the call 5 seconds, and when the calendar does not answer
it returns the booking URL alone.

**Leads.** A lead has its own store. One lead per conversation is a database constraint. Per-visitor and site-wide
daily limits are atomic Redis counters that refuse when Redis is down. The visitor key is the throttle's keyed hash of
the IP and is never stored. The turn only saves the lead. A cron command sends unsent leads every minute through
Gmail's SMTP with an app password, retries what failed, and raises an alert through a heartbeat when a lead stays
unsent. The lead's details are emptied after 90 days, like message text. The copy in Nestor's inbox is his.

**Evaluations.** A `tools` category and deterministic criteria on the tool calls a turn recorded. The live tier
replaces the lead store and the calendar, so it never writes a lead, sends mail or reads the calendar. A lead created
without consent fails any case.

**Alternatives considered.**

- *Clio calling our MCP server through the Messages API's MCP connector.* One code path for her and for outside
  clients, but Anthropic would make the calls from its own servers: the tools would run outside the pipeline, with no
  visitor key for the limits and nothing to stop a model-written argument before a port. Clio calls the same functions
  in process instead.
- *`create_contact_request` over MCP with a signed per-turn token.* It would make the lead tool reachable from any MCP
  client, and abuse would no longer depend on the chat at all.
- *A separate ASGI service for the MCP server.* It is the SDK's standard shape, but it adds a process, an nginx upstream
  and another database connection for two read-only tools. A stateless revision of the protocol fits a plain view.
- *`django-stateless-mcp`.* Less code of our own, but it is alpha, has one maintainer and has had no release since
  August 2026, and it does not declare the Django version in use.
- *Hand-written JSON-RPC to Google's server.* Fewer dependencies, but the protocol would be ours to keep current, and the
  phase is meant to show the SDK on both sides.
- *Amazon SES, Resend or Postmark for the email.* Nestor chose Gmail's SMTP: no domain to verify and no new provider.
  The outbox makes the provider replaceable.
- *Sending the email in the request.* It reaches the inbox sooner, but it puts SMTP in the request path and needs a
  second path for retries anyway.
- *Adaptive thinking at low effort from the start.* Tool use is more robust with thinking on, but it changes the cost
  and latency of every answer at once. It is kept as the measured next step.

## Consequences

- Clio can answer "tell me about that project" with the whole case, and a qualified visitor can book a call or leave
  details without leaving the chat.
- Anyone can query Nestor's portfolio from their own MCP client at no model cost to him. The project shows MCP served
  and consumed with the official SDK.
- A turn with a tool costs up to about three plain turns. The cap holds because it is checked before every call, but
  the month's budget buys fewer conversations that use tools.
- The image gains the `mcp` SDK and its dependencies, and the host gains two external dependencies: Google's Calendar
  MCP server and Gmail. Each fails soft: the booking URL alone, and the outbox's retry.
- The tool descriptions are prompt: a change to one needs a new prompt version and runs the live suite.
- New secrets on the instance: the calendar's OAuth grant and the SMTP account. None reaches CI.
- Earlier rules change, each recorded in the [architecture spine](../architecture-spine.md): FR11 (the cap per call),
  persona rule 3 (slots from a tool), phase 1's section 6 (the lead tool's arguments), FR26 and FR33 (a sixth
  category, the consent check), ADR 7 (the output cap and up to three calls), and AD-2, AD-4, AD-5, AD-7, AD-8, AD-9,
  AD-10, AD-12, AD-13, AD-17, AD-18, AD-20, AD-22 and AD-25. The new rules are AD-28 to AD-36.

## Measured

Added by story 14.1, from runs already done; the figures and how they were counted are in
[results phase 4](../results-phase-4.md).

- **Tool selection holds with thinking disabled**, but for one tool. On phase 5's baseline (`clio-v33`, 2026-12-12)
  the `tools` category passed **101 of 108 cases pooled over three runs (93.5 %)**; its threshold is at least 31 of
  36. Across nine runs on three prompt versions, no tool was ever called when a case said it must not be (144 of 144
  checks), so no lead was created without consent. Every miss was `get_case_study` not called when a question named a
  case (15 of 27 must-call checks passed for it; `get_stack`, `create_contact_request`, `navigate_to` and
  `forget_conversation` all of theirs). Adaptive thinking stays the next step, now with a single target.
- **The MCP server answers an outside MCP client** with exactly its two tools, and refuses past its per-minute limit
  with a JSON-RPC 429 (2026-12-17). The admin answers 404 on the public host.
- **Still open:** the leads emailed and retried, the lead limits refused and restored, and the calendar's fallback,
  proved on the instance by Nestor; and the production metrics (leads against conversations, tool use per tool, p95
  with and without tools), which need traffic.
