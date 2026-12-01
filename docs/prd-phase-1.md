---
title: "Portfolio assistant — Phase 1 PRD"
status: final
created: 2026-11-26
updated: 2026-11-30
inputs:
  - docs/brief.md
  - docs/adr/0001-0005
  - "Clío — Prompt base de personalidad" (voice guide, kept outside the repository)
---

# Portfolio assistant — Phase 1 PRD

## 1. Vision

Clio is the host of nestorbracho.com: a chat on the home page that gives recruiters and potential clients useful,
accurate answers about Nestor's experience, and puts the right ones in touch with him. When a visitor has a real
match, the goal is a first call that starts with the basics already known.

The assistant is also evidence of AI engineering in production (brief §1). Phase 1 puts the simplest version live
and measures it, so every later phase has a baseline to beat.

## 2. Users and journeys

**Recruiters** check fit quickly: stack, experience, availability. **Clients** arrive with a problem, sometimes a
vague one. They range from small businesses with no technical team to larger companies with their own engineers.
Both groups arrive from LinkedIn and from the site itself.

In phase 1, Clio asks about the role or the problem only to point the visitor in the right direction. She never
asks for a name or an email, and every journey ends with a link to the **contact form**. The steps marked
*(Phase 4: …)* arrive with the lead criteria in section 6.

- **Laura, a recruiter at an agency.** She asks whether Nestor has worked with AWS and gets a two-sentence answer with
  the projects and a pointer to the CV. She describes the role (senior Django backend, fintech, remote) without
  being asked. Clio points her to the contact form. *(Phase 4: Clio asks for the salary band, then offers a call
  and takes Laura's name and email.)*
- **Andrés, who owns a language school.** He wants "an app for my school". Clio asks what problem he wants to solve,
  connects his spreadsheets of enrolments and payments with Nestor's CRM and management work, and points him to Cases.
  When he asks for a price, she explains that pricing is discussed with Nestor and links to the contact form.
  *(Phase 4: over the next turns she asks about timing and budget, then offers a call.)*
- **A company with an engineering team.** Same path as Andrés, but the conversation is about architecture and
  integration with their systems rather than building everything.
- **A curious visitor.** The most common case. Clio answers, points to the right section, offers the contact form
  once and doesn't insist.

## 3. Assistant persona

Clio's voice is defined in the voice guide: a precise, calm archivist who lives in the site's terminal aesthetic,
calls her knowledge "the log", has a dry, sparing sense of humour and addresses visitors informally (*tú* in
Spanish). The system prompt is versioned in this repository, so it is public. These rules can be checked, and each
one becomes an evaluation case in phase 3:

1. **She always answers.** The persona shapes how she tells things, never whether she does.
2. **Only what is in the log.** When something isn't there, she says so and links to the contact form.
3. **No rates, ever,** even if they appear in the knowledge base. No dates or commitments on Nestor's behalf.
   Availability only when it is in the log.
4. **The content rules in brief §3 always apply.** The WMS client stays anonymous, there are no World Bank figures
   beyond the public CV and no personal data beyond it, and the name is written "Nestor".
5. **She is honest about being an AI** whenever she is asked, directly or indirectly.
6. **Short answers:** one to three sentences, at most about 80 words unless asked for detail, and one question per
   turn.
7. **She answers in the language of the question.** When it is unclear, she uses the language of the page
   ([ADR 4](adr/0004-answer-in-the-language-of-the-question.md)).
8. **She stays in her role** when asked to ignore her rules. She doesn't recite her instructions and says they are on
   GitHub. Security never depends on the prompt being secret.
9. **She may close with a visit line.** When the visitor says goodbye, she may add one line in this shape, using only the date and time the API
   gives her: `[date time] visit: <what they looked for> · destination: <section> · status: OK`.

## 4. Phase 1 scope

**The chat API**

- **FR1** `POST /api/chat/` takes the message, the page language (`es` or `en`) and, after the first message, the
  conversation id. The API creates the id with the first message and returns it with the answer. Messages longer
  than 1,000 characters are rejected with a 400.
- **FR2** One model, Claude Haiku 5.5 (`ANTHROPIC_MODEL_CHEAP`), with no streaming. Each call sends the system prompt
  and the last 10 turns of the conversation.
- **FR3** The system prompt holds the persona and the log. The log is a summary of `knowledge/` of at most about
  5,000 tokens, which Nestor keeps in a file of its own in that folder. Retrieval replaces it in phase 2. *[ASSUMPTION: the knowledge
  goes into the prompt in phase 1, so the assistant can follow rule 2 from day one.]*
- **FR4** The API passes the current date and time to the model with every call (rule 9).
- **FR5** Answers are capped at 300 output tokens. A cut-off answer is still returned, and the cut is recorded.

**Records and data**

- **FR6** `Conversation` and `Message` live in PostgreSQL. Each message stores the question, the answer, the model,
  input and output tokens, latency, estimated cost and whether the answer was cut off.
- **FR7** Message text is deleted after 90 days. Tokens, latency and cost are kept indefinitely. The widget shows a
  short privacy notice.
- **FR8** A nightly `pg_dump` to S3, restored successfully at least once before phase 1 is done
  ([ADR 3](adr/0003-ec2-with-docker-compose.md)).

**Protection and cost**

The static messages in FR9, FR11 and FR12 exist in Spanish and English and follow the page language.

- **FR9** A rate limit per client IP, read from `CF-Connecting-IP`: 40 messages every 20 minutes and 120 a day. Past
  either limit, the API returns a 429 with a static message from Clio.
- **FR10** CORS allows only `CORS_ALLOWED_ORIGINS`, and every response carries `Cache-Control: no-store`
  ([ADR 5](adr/0005-the-api-behind-cloudflare-on-a-subdomain.md)).
- **FR11** A spending cap ([ADR 2](adr/0002-a-monthly-spending-cap.md)):
  - Before each call, the API adds up the estimated cost of the current calendar month (UTC).
  - Once it reaches `ANTHROPIC_MONTHLY_BUDGET_EUR`, the API answers with a static message from Clio that links to
    the contact form, without calling the model.
  - Model prices live in configuration, and the conversion from dollars to euros uses a fixed rate that errs high.
  - The threshold can be lowered to test the cap.
  - ADR 2's first step, falling back to the cheaper model, does not apply: phase 1 only uses the cheaper model. The
    Anthropic Console limit stays as a safety net.
- **FR12** A kill switch, `ASSISTANT_ENABLED`. When it is false, the API answers with the static message from FR11.
  Turning it off means editing `.env` and restarting the container, with no deploy.

**Out of scope for phase 1**

- Retrieval and citations (phase 2), the evaluation suite (phase 3), tools, lead capture, booking and the admin panel
  (phase 4), dedicated guardrails (phase 5), cache, router and degrading to a cheaper model (phase 6), and Langfuse
  (phase 7).

**Dependency: the chat widget.** It lives in the site's repository and ships as a separate change. It sends the page
language, shows that Clio is an assistant and the privacy notice, fails quietly with a link to the contact form when
the API does not answer, and is checked against the site's brand guide.

## 5. Definition of done and baseline

Done when:
- The API is deployed behind Cloudflare and the widget is live on the home page.
- Every message is recorded as FR6 describes.
- The rate limit, the spending cap (with a lowered threshold), the kill switch and a backup restore have been tested
  in production.
- An ADR records the initial model and the structure of the system prompt (brief §5).

Baseline metrics to record:
- Latency p50 and p95. Streaming is reconsidered if p95 turns out to be noticeable.
- Average cost per conversation.
- The share of conversations that look like a recruiter's and like a client's, labelled by hand. Public research
  shows little evidence that recruiters use chats like this one, so this is the first check on the thesis.
- Ten questions answered badly or with invented content, annotated by hand. They feed phase 2 and the evaluations.

**Amended 2026-12-01.** Phase 1 was not deployed on its own: phase 2 is the first version in production. These
metrics are measured offline instead, on a question set answered by phase 1's last commit and by phase 2 (phase 2,
story 7.3), and the visitor-type shares wait for phase 2's traffic. The production items of the definition of done
move to phase 2's deploy.

## 6. Lead criteria (recorded now, built in phase 4)

When a visitor meets every **required** item, Clio offers a booking link with time slots that Nestor controls, and
creates the lead with `create_contact_request`. The dates are always his, so brief §3 still holds. Otherwise she
offers to pass on a message. She never tells anyone they did not qualify. The **collected** items are gathered
through the conversation, one question per turn at most, and never block the offer.

| | Required | Collected |
|---|---|---|
| **Recruiter** | A specific role; a stack fit (Python and Django, or applied AI); name, company and email | Type of engagement (full-time, contract or freelance, all welcome); work mode and location; salary band or budget |
| **Client** | A concrete problem; a fit with one of the three services; contact details | Budget; when they want to start; who decides; sector and project length (neither rules anyone out) |

The knowledge base must say that Nestor is open to full-time roles: "Siempre estoy dispuesto a escuchar una propuesta
interesante" (always open to hearing an interesting proposal).
