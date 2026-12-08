# Runbook: leads

Clio's `create_contact_request` tool (story 13.1, AD-33 to AD-35 in the [spine](architecture-spine.md)) passes a
visitor's name, company, email and message on to Nestor, only after the visitor has agreed and Clio has told them that
Nestor receives the details by email and that this system empties them after 90 days. The turn saves the lead,
unsent; the `cron` service's `send_lead_emails` emails it to Nestor within a minute through Gmail's SMTP, and a
heartbeat check alerts when an email is stuck. `purge_texts` empties a lead's details after 90 days, keeping the row.
Nestor's inbox is outside that purge, and Clio and the privacy notice say so.

This is done once, by Nestor, outside the repository. No value below is ever committed or set in CI: the evaluations
create leads in an in-memory store, and no run sends an email.

## 0. Before deploying: the privacy notice

The widget's privacy notice lives in the site's repository. It must say, before this story is deployed, that a visitor
who agrees can have their name, company, email and message passed on to Nestor by email, that this system empties them
after 90 days (no copy in its backups past 104), and that the copy in Nestor's inbox is his (NFR16). Deploy this story
only once that notice is live on the site.

## 1. The Gmail account and its app password

1. With the Google account that will send the emails, turn on two-step verification (Google Account, Security,
   "2-Step Verification"): app passwords need it.
2. Google Account, Security, "App passwords": create one named, for example, `portfolio-assistant leads`. Google shows
   16 letters in groups of four, once. That is `LEAD_EMAIL_APP_PASSWORD` (the spaces may stay; settings drop them).
   It goes into `.env` and the password manager only.
3. Choose the destination: the address where Nestor wants to read leads (`LEAD_EMAIL_TO`). It may be the same account.

Each email comes from `LEAD_EMAIL_USER`, to `LEAD_EMAIL_TO`, with the subject `New lead from Clio (<visitor type>)`,
its Reply-To the visitor's address, and the visitor type, name, company, email, message, the conversation's id (to
read it in the admin) and the lead's id.

## 2. The limits

A conversation creates at most one lead (a database constraint, not a setting). On top of it, two daily limits, per
UTC day, counted in Redis:

- `LEAD_LIMIT_PER_VISITOR_DAY`: how many leads one visitor key (the keyed hash of the visitor's IP that the chat's
  rate limit uses) may create. A few.
- `LEAD_LIMIT_PER_SITE_DAY`: how many the whole site may create. A modest number, well above a real day's leads and
  well below what would flood the inbox.

Their values are configuration on the instance and are written nowhere in the repository (FR50, NFR21). Empty or `0`
refuses every lead: the limits fail closed, and so do they when Redis cannot be reached. A refused lead tells the
visitor to use the contact form; Clio never says why beyond "not possible now" and never quotes a number.

## 3. The outbox heartbeat

In Healthchecks.io, in the project for this API (as for the [backup's check](runbook-backups.md)):

1. **Add Check**, named `portfolio-assistant lead emails`.
2. Schedule: **Simple**, period **1 minute**, grace time **10 minutes**. `send_lead_emails` pings it every minute
   while no lead created more than 15 minutes ago is still unsent, so a stuck email (a wrong app password, Gmail
   refusing, the settings missing) or a `cron` service that stopped raises the alert within about half an hour.
3. Integrations: **Email**, to Nestor's address.
4. Copy the check's ping URL: that is `HEALTHCHECK_LEADS_URL`. Like the backup's, it is a capability: never logged,
   committed or pasted.

## 4. The instance's settings

In `/opt/portfolio-assistant/.env` (descriptions in `.env.example`):

| Setting | Value |
| --- | --- |
| `LEAD_EMAIL_USER` | The Gmail address of section 1 |
| `LEAD_EMAIL_APP_PASSWORD` | Its app password, from section 1. A secret |
| `LEAD_EMAIL_TO` | Where leads go, from section 1 |
| `LEAD_LIMIT_PER_VISITOR_DAY`, `LEAD_LIMIT_PER_SITE_DAY` | From section 2 |
| `HEALTHCHECK_LEADS_URL` | From section 3 |
| `LEAD_EMAIL_HOST`, `LEAD_EMAIL_PORT` | Leave unset: Gmail's SMTP, `smtp.gmail.com`, port 587 with STARTTLS |

Then recreate the `api` and `cron` containers, as for the kill switch in the [runbook](runbook.md): settings are read
at startup, the limits by the API and the email settings by the cron service.

## 5. Checks

1. **The email.** Run the outbox by hand in the `cron` container (the [runbook](runbook.md#running-one-by-hand) says
   how): `$COMPOSE exec cron python manage.py send_lead_emails`. With nothing to send it logs `"event":
   "lead_emails"` with `"configured": true`, `"sent": 0`, and Healthchecks.io turns green. Then pass a lead on through
   the chat, from a conversation of your own, giving consent; within a minute the email arrives and the log shows
   `"event": "lead_emailed"` with the lead's id.
2. **A failed send is retried.** Set a wrong `LEAD_EMAIL_APP_PASSWORD`, recreate `cron`, and pass a lead on: the log
   shows `"event": "lead_email_failed"` with `"error_kind": "SMTPAuthenticationError"` every minute and the lead
   stays unsent. Restore the password and recreate `cron`: the next run sends it, once. Left wrong for more than 15
   minutes, the pings stop and the check alerts.
3. **A limit, lowered to test it.** Set `LEAD_LIMIT_PER_SITE_DAY=1`, recreate `api`, and pass on two leads from two
   conversations with two emails: the first is created, the second is refused and Clio points to the contact form.
   Do the same for `LEAD_LIMIT_PER_VISITOR_DAY` from one device. Then restore the real values and recreate `api`. The
   day's counts stay in Redis until 00:00 UTC; to clear them after a test, delete the day's keys:
   `$COMPOSE exec redis redis-cli --scan --pattern ':1:lead-limit:*'`, then `DEL` each key it lists.
4. **One per conversation.** In the same conversation, ask Clio to pass the details on again: the tool refuses, and
   Clio says Nestor already has them.

5. **The admin.** Through the SSM tunnel ([runbook](runbook.md#reviewing-leads)), open **Leads**: the test lead is
   first, `new`, linked to its conversation, whose messages show the `create_contact_request` call and its outcome.
   Mark it `handled`. From the laptop, `https://clio.nestorbracho.com/admin/` answers 404.

Record each proof, with its date and no personal data, for story 14.1's results.

## 6. Reading the logs

The API logs one line per lead the tool asked for, with no detail of the lead: `"event": "lead_created"` with
`lead_id`; `"event": "lead_duplicate"` (the same email made a lead within the last day; nothing changed);
`"event": "lead_refused"` with `refusal`: `conversation` (it already has its lead), `limit` (a daily limit is reached)
or `unavailable` (Redis could not count it; also `"event": "lead_limits_unavailable"` with `error_kind`). A store
failure is a `tool_failed` line with `"tool": "create_contact_request"`; the turn goes on and Clio points to the
contact form.

The `cron` service logs, every minute, one `"event": "lead_emails"` line with `configured`, `sent`, `failed`,
`waiting` and `stuck`; each send adds `lead_emailed` or `lead_email_failed` (with `lead_id` and `error_kind`, never the
error's message, which can quote an address). `"configured": false` means one of the three email settings is empty:
nothing is sent. A database error logs `"event": "lead_emails_failed"` and the run exits 1 without a ping.

## 7. Rotating or revoking

To rotate the app password, create a new one (section 1), set it, recreate `cron`, then delete the old one in the
Google Account. To stop passing leads on altogether, set `LEAD_LIMIT_PER_SITE_DAY=0` and recreate `api`: every lead is
refused and Clio points to the contact form; the leads already saved are still emailed and purged as usual.
