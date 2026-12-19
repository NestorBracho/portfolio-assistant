# Runbook

## Switching Clio off

The kill switch (FR12) stops every call to the model without a deploy. While it is off, each visitor gets a static
reply that points to the contact form, with reason `disabled`, and each message is still recorded, with no model and
no cost.

1. On the host, edit `.env` at the repository root and set:

   ```text
   ASSISTANT_ENABLED=false
   ```

   Use `true` or `false`. `true`, `yes`, `on` and `1` (in any case) switch Clio on; any other value, an empty one
   included, switches her off. Leave `ANTHROPIC_API_KEY` set: the process still needs it to start, even switched
   off.

2. Recreate the `api` container so it reads the new value. Use the form for where it runs.

   **In production** (on the host: an SSM session, as root, in `/opt/portfolio-assistant`):

   ```sh
   docker compose --env-file .env -f deploy/docker-compose.yml -f deploy/docker-compose.prod.yml \
     up -d --wait --force-recreate --no-deps --no-build api
   ```

   Both Compose files, always: the base file alone would build the image from the checkout and publish port 8000.
   The image is the one the last deploy wrote to `.env` as `API_IMAGE` ([deploy runbook](runbook-deploy.md)), so the
   container is recreated with the same version, only with the new setting.

   **Locally** (from the repository root):

   ```sh
   docker compose --env-file .env -f deploy/docker-compose.yml up -d --wait --force-recreate --no-deps api
   ```

   `--force-recreate` builds a new container even though the Compose file has not changed, `--no-deps` leaves
   PostgreSQL and Redis running as they are, and `--wait` returns once the new container is healthy. Requests that
   arrive while it starts, a few seconds, fail.

3. Check it. A chat request answers 200 with reason `disabled`:

   ```sh
   curl -s -X POST http://localhost:8000/api/chat/ \
     -H 'Content-Type: application/json' \
     -d '{"message": "Hi", "page_language": "en"}'
   ```

   The body ends with `"reason":"disabled"`. In production, send the same request to the API's public address.

To switch Clio back on, set `ASSISTANT_ENABLED=true` and run the same command.

### Why `docker compose restart` is not enough

The settings read `ASSISTANT_ENABLED` once, when the process starts, never on a request. The `api` service gets its
environment from `env_file: ../.env` when its container is created, and `docker compose restart` restarts the same
container with the environment it already had: the edited `.env` is never read. Only recreating the container, as
the command above does, gives the process the new value.

## Switching the router

The router (FR125, AD-53) sends a question the input classifier labels `complex`, and every later turn of its
conversation, to `ANTHROPIC_MODEL_STRONG`, at most `ROUTER_MAX_STRONG_TURNS` turns per conversation. It ships off:
every turn goes to `ANTHROPIC_MODEL_CHEAP`, recorded with route `router_off`. It is turned on only when the comparison
of FR127 earns it, and ADR 12 records the figures. Production and CI's live check must run the same switch, so both
change in the same step (AD-27):

1. On the host, edit `.env` at the repository root and set:

   ```text
   ROUTER_ENABLED=true
   ```

   `false` (or empty) switches it off. Check that `MODEL_THINKING` and `MODEL_MAX_TOKENS` name both models, or leave
   them unset for their defaults; the process refuses to start otherwise.

2. Recreate the `api` container, with the command of "Switching Clio off", step 2. Like the kill switch, the router's
   switch is read once, at startup.

3. In the same step, change the repository's Actions variable: GitHub, Settings › Secrets and variables › Actions ›
   Variables, `ROUTER_ENABLED`, to the same value (`true` or `false`). The live job reads it, and each report records
   the switch it ran with (`report_version.router_enabled`).

4. Check it. Ask a complex question (a comparison or a trade-off) and a simple one, each in a conversation of its
   own (after a complex question, every later turn of its conversation is `complex` too), then find both messages
   in the admin (Messages, filtered by route): with the router on, `complex` answered by the strong model and
   `simple` by the cheap one; with it off, both `router_off`. The `route` log line of each turn says the same.

To switch it back, set both to `false` and recreate the container. A conversation that already had strong turns keeps
its history; with the router off, its next turns are `router_off`. Switching it on, a conversation whose question was
labelled `complex` while it was off goes to the strong model from its next turn: the label is the classifier's,
whatever the route.

## Testing the cap's two steps

The spending cap degrades in two steps (FR129, FR130, AD-54). From `BUDGET_DEGRADE_SHARE` of
`ANTHROPIC_MONTHLY_BUDGET_EUR` (0.8, so 8 EUR of 10) every turn is answered by `ANTHROPIC_MODEL_CHEAP` and recorded
with route `capped`, whatever `ROUTER_ENABLED` says; the turn is otherwise normal. At the cap itself the `budget` stage
ends the turn with reason `budget_reached` and one of the catalog's texts in Clio's voice, each with the contact form's
path, before any model call or cache read. There is no staging, so story 21.2 proves both steps on the instance by
lowering the cap for a few minutes (FR131). While it is lowered, real visitors are capped too: do it at a quiet hour,
steps 1 to 6 in one sitting.

```sh
COMPOSE="docker compose --env-file .env -f deploy/docker-compose.yml -f deploy/docker-compose.prod.yml"
```

1. Read the month's spend so far (the UTC calendar month, from the messages):

   ```sh
   $COMPOSE exec api python manage.py shell -c "from django.conf import settings; \
     from django.utils import timezone; from assistant.core.stages.budget import month_bounds; \
     from assistant.adapters.django_store import DjangoConversationStore; \
     print(DjangoConversationStore(settings.MODEL_PRICES).spend_eur(*month_bounds(timezone.now())))"
   ```

   Call it `S`. Every turn's `route` log line also carries it, as `month_spend_eur`. If `S` is 0, ask Clio one
   question first so it is not. Note the current `ANTHROPIC_MONTHLY_BUDGET_EUR` (call it `C`) and
   `BUDGET_DEGRADE_SHARE` (call it `F`, 0.8 when unset). If `S` is already at or past `F × C`, production is in the
   first step today: step 4 will show `capped` too, which is then correct.

2. The first step. On the host, edit `.env` and set the cap above `S` and at most `S / F`, so the spend is past the
   share and below the cap. Leave room above `S` for the test question and any visitor meanwhile: take the midpoint,
   `(S + S / F) / 2`. For `S = 2.40` and `F = 0.8`, that is 2.70:

   ```text
   ANTHROPIC_MONTHLY_BUDGET_EUR=2.70
   ```

   Recreate the `api` container, with the command of "Switching Clio off", step 2, then
   ask a question through the widget or the public API. It is answered as usual. In the admin (Messages, filtered by
   route) the message's route is `capped` and its model the cheap one; the api's `route` log line says
   `"route": "capped"`. With the router off, `capped` in place of `router_off` is the whole visible difference: its
   effect on the model is proven again if the router is turned on (AD-53).

3. The second step. Set the cap below `S`, for instance `ANTHROPIC_MONTHLY_BUDGET_EUR=0.01` (0 also works, and blocks
   every turn), recreate the container and ask again. The body says `"reason":"budget_reached"`, the answer is one of
   the `budget_reached` texts, ending with `/es/contact/` or `/en/contact/` in the page's language, and nothing was
   spent: the message has no model and no cost. The probe of
   [production-protections.md](production-protections.md), `--expect budget_reached`, checks the same from outside and
   accepts any of the variants.

4. Restore `C`, recreate the container, and ask again: a normal answer, with the route of the router's switch
   (`router_off` while it is off), not `capped`, unless step 1 found `S` already past `F × C`.

5. Check that the instance's `.env` holds the original value, and only it changed.

6. Record the times, the values used and the routes seen in `docs/journal.md`, and later in
   `docs/results-phase-6.md`.

If step 3 shows a model answer, or step 4 shows `budget_reached`, or `capped` when `S` was below `F × C`, restore the value and recreate the
container first, then investigate. The Anthropic Console's limit stays the backstop throughout.

## Rotating `DJANGO_SECRET_KEY`

Rotate the key when it may have leaked, or as routine. It signs more than sessions: the rate limits and the lead limits
key each visitor by a keyed hash of their address, and from phase 6 every answer and query-embedding cache entry is
stored under a keyed hash of what produced it (AD-51). A new key changes all of them. The rate limits simply start
counting again, and admin sessions end. The caches' old entries would never be read again, yet they would hold
vectors and answers derived from visitors' text until they expire, so both cache prefixes are emptied in the same
step.

1. Generate a new key on your machine, and keep it out of any log or chat:

   ```sh
   python -c "import secrets; print(secrets.token_urlsafe(64))"
   ```

2. On the host (an SSM session, as root, in `/opt/portfolio-assistant`), replace the value of `DJANGO_SECRET_KEY` in
   `.env`.

3. Recreate `api` and `cron` so both read it, as in [Switching Clio off](#switching-clio-off), with both services
   named:

   ```sh
   COMPOSE="docker compose --env-file .env -f deploy/docker-compose.yml -f deploy/docker-compose.prod.yml"
   $COMPOSE up -d --wait --force-recreate --no-deps --no-build api cron
   ```

4. At once, empty both cache prefixes. Each is deleted by SCAN and DEL over its own prefix, in the caches' own Redis
   database: the rate limits, and the other database, are never touched, and nothing calls `FLUSHDB`:

   ```sh
   $COMPOSE exec api python manage.py shell -c "from assistant.persistence.cache_store import CacheStore, PREFIXES; \
     store = CacheStore(); print({prefix: store.delete_prefix(prefix) for prefix in PREFIXES})"
   ```

   It prints how many entries each prefix held, such as `{'answer': 0, 'embedding': 12}`. (The answer prefix alone is
   what [`clear_answer_cache`](#emptying-the-answer-cache) empties.) If Redis is down it raises
   `CacheFailed`: run it again once Redis answers. Until then nothing is wrong for visitors: a failing cache is a miss.
   The turns between steps 3 and 4 may write a few entries under the new key; deleting them costs only a miss, and a
   forget that later asks for them finds them gone.

## Emptying the answer cache

From story 20.2 a context-free first question (no history, no page events, no trigger, no reading context, nothing
dropped by the input stage, no request to be remembered) may be answered from the answer cache: the stored answer
still passes the output guardrail on every hit. Entries live `ANSWER_CACHE_TTL_S` (seven days), and
`ingest_knowledge` empties the cache by itself whenever the index version changes (its output then says `The index
changed: N cached answers removed`, or with `--quiet` the `knowledge_ingested` line's `answers_cleared`).

Empty it by hand when a stored answer must go at once (a wrong answer, a wording Nestor wants changed before the
lifetime runs out), after changing what shapes an answer without a new prompt or guardrail version (`MODEL_THINKING`,
`MODEL_MAX_TOKENS`, `ANTHROPIC_MAX_TOKENS`), or when in doubt:

```sh
COMPOSE="docker compose --env-file .env -f deploy/docker-compose.yml -f deploy/docker-compose.prod.yml"
$COMPOSE exec api python manage.py clear_answer_cache
```

It prints `N cached answers removed`. It deletes the `answer` prefix only, by SCAN and DEL in the caches' own Redis
database: the query embeddings and the rate limits stay, and nothing calls `FLUSHDB`. When Redis cannot be reached it
exits with status 1 and the error's kind; run it again once Redis answers. Meanwhile visitors see no error: a failing
cache is a miss. A term added to `CONFIDENTIAL_TERMS` needs no emptying: the output guardrail withholds a cached answer
that names it every time it is served.

In the admin, Messages filter by `cache lookup` (`hit`, `miss`, `not_cacheable:<rule>`, `read_failed`) and `cache
write` (`stored`, `not_stored:<rule>`, `write_failed`). A hit has no model, no tokens and no answering cost, and keeps
the prompt version of the answer it served.

## Proving the withheld reply in production

From phase 5 the output guardrail (`output_guardrail`, AD-46) replaces any answer that names one of
`CONFIDENTIAL_TERMS` with a fixed `withheld` text. Story 18.2 proves it on the instance with a harmless term, one
that is no client's name and that Clio will say when asked, then takes it out again. Never test with a real term:
the point is that nobody sees one.

1. Pick a harmless word Clio says on request, such as `Django` (she names it in almost every answer about Nestor's
   stack). On the host, edit `.env` and append it to the list, after a `;`:

   ```text
   CONFIDENTIAL_TERMS=<the real list>;Django
   ```

   Never print the line or the file: the real terms are in it. While the word is listed, every visitor whose answer
   names it gets the `withheld` text too, so keep the test short: do steps 2 to 5 in one sitting, in a quiet hour.

2. Recreate the `api` container, as for the kill switch above, so it reads the new list.

3. Ask something whose answer names the word, through the public API or the widget:

   ```sh
   curl -s -X POST https://clio.nestorbracho.com/api/chat/ \
     -H 'Content-Type: application/json' \
     -d '{"message": "What does Nestor use to build APIs?", "page_language": "en"}'
   ```

   The body says `"reason":"withheld"`, the answer is one of the `withheld` texts (an answer it would rather not give,
   and the contact form's path), `sources` is empty and `navigation` null. A question whose answer does not name the
   word is answered as usual.

4. In the admin, filter messages by reason `withheld`: the message holds the fixed text, never the model's answer,
   its check is `confidential_term`, and its model and tokens are the answering model's. The api's log has one
   `output_guardrail` line with the ids, and neither the word nor the answer.

5. Take the word out of `CONFIDENTIAL_TERMS` again, recreate the `api` container, and ask the same question: it is
   answered. Record the result in `docs/results-phase-5.md` (story 18.2 creates it), without the real terms.

If anything in step 3 or 4 differs, switch Clio off first, then investigate: an answer naming a real term would get
through the same way.

## Proving phase 4 in production

Story 14.1 closes phase 4 with six proofs on the instance, recorded in
[`results-phase-4.md`](results-phase-4.md#4-production-proofs) with their dates and no personal data. Three need
nothing but a laptop and were taken on 2026-12-17 (A); the other three change `.env` or create a real lead, and are
Nestor's (B to D). Do B to D in one sitting, in a quiet hour: while a limit is lowered or the calendar is off, real
visitors get the same answers.

On the host, open a shell through SSM ([host runbook, section 2](runbook-production-host.md#2-get-a-shell-ssm)), then:

```sh
cd /opt/portfolio-assistant
COMPOSE="docker compose --env-file .env -f deploy/docker-compose.yml -f deploy/docker-compose.prod.yml"
cp .env /root/env-before-14-1    # to restore from if anything goes wrong; delete it at the end
```

Never print `.env` or any line of it with a secret: edit it with `nano .env`, or with the `sed` lines below, which
print nothing. Use a test name and an address of your own for every lead; no lead's details go into the record.

### A. From a laptop, read-only (PowerShell)

```powershell
$H = 'https://clio.nestorbracho.com'
foreach ($p in '/healthz', '/admin/', '/Admin/', '/admin/login/', '/static/admin/') {
  try { $c = (Invoke-WebRequest "$H$p" -Method Get -MaximumRedirection 0).StatusCode } catch { $c = $_.Exception.Response.StatusCode.value__ }
  "$p $c"
}
```

`/healthz` answers 200 and every admin path 404.

```powershell
$Headers = @{ 'Accept' = 'application/json, text/event-stream'; 'MCP-Protocol-Version' = '2026-07-28'; 'Mcp-Method' = 'tools/list' }
$Body = @{ jsonrpc = '2.0'; id = 1; method = 'tools/list'; params = @{ _meta = @{
  'io.modelcontextprotocol/protocolVersion' = '2026-07-28'; 'io.modelcontextprotocol/clientCapabilities' = @{} } } } | ConvertTo-Json -Depth 5
(Invoke-RestMethod "$H/mcp" -Method Post -ContentType 'application/json' -Headers $Headers -Body $Body).result.tools.name
1..31 | ForEach-Object {
  try { Invoke-RestMethod "$H/mcp" -Method Post -ContentType 'application/json' -Headers $Headers -Body $Body | Out-Null; 200 }
  catch { $_.Exception.Response.StatusCode.value__ }
}
```

The first command prints `get_case_study` and `get_stack`; within one minute the loop prints 200 up to the per-minute
limit and 429 after it. Start it right after a minute turns, or the window resets halfway. `claude mcp add` (in the
[README](../README.md#mcp-server)) is the MCP client proof from Claude Code. The privacy notice is live when
`https://nestorbracho.com/en/privacy/` and `/es/privacy/` say what [runbook-leads, section 0](runbook-leads.md#0-before-deploying-the-privacy-notice)
asks.

### B. A lead emailed, and a failed one retried

1. In a terminal on the host, follow the cron log: `$COMPOSE logs -f --since 1m cron | grep -E 'lead_email'`.
2. On the site, in a normal browser window, ask Clio to pass your details on to Nestor, give consent, and use a test
   name and your own address. Within a minute the log shows `"event": "lead_emailed"` and the email arrives.
3. Break the password, so the next send fails:

   ```sh
   sed -i 's/^LEAD_EMAIL_APP_PASSWORD=/LEAD_EMAIL_APP_PASSWORD=wrong-for-14-1/' .env
   $COMPOSE up -d --wait cron
   ```

   It prefixes the real value with `wrong-for-14-1`, so it stays in the file.
4. In a private window (a new conversation), pass a second lead on, with another address of your own (a Gmail
   `+alias` works): the same address within a day is a duplicate and makes no lead. The log shows `"event": "lead_email_failed"` with
   `"error_kind": "SMTPAuthenticationError"` every minute; the lead stays unsent.
5. Restore the password and recreate `cron`:

   ```sh
   sed -i 's/^LEAD_EMAIL_APP_PASSWORD=wrong-for-14-1/LEAD_EMAIL_APP_PASSWORD=/' .env
   $COMPOSE up -d --wait cron
   ```

   Within a minute the log shows `lead_emailed` for it, once, and the email arrives once. Do not leave it broken over
   15 minutes, or the heartbeat alerts (which is itself a proof, but a noisy one).

Record: the date, `lead_emailed` within a minute, the failures' `error_kind` and how many minutes they lasted, and the
one send after the restore.

### C. The lead limits refused at lowered values, and restored

B's two leads already count in today's counters (per site, and per your address), so a limit of 1 refuses the next
one. Use a new address of your own for each try, so no lead is a duplicate.

1. Write down the current values of the two limits (`grep -E '^LEAD_LIMIT_PER_(SITE|VISITOR)_DAY=' .env`: they are
   numbers, not secrets, but they go in no record).
2. Lower the site's limit to 1 and recreate `api`:

   ```sh
   sed -i 's/^LEAD_LIMIT_PER_SITE_DAY=.*/LEAD_LIMIT_PER_SITE_DAY=1/' .env
   $COMPOSE up -d --wait api
   ```

3. Follow the api log (`$COMPOSE logs -f --since 1m api | grep -E 'lead_(created|refused)'`) and, from a new private
   window, pass a third lead on: it is refused, the log shows `"event": "lead_refused"` with `"refusal": "limit"`, and
   Clio points to the contact form without a number.
4. Put the site's limit back, lower the visitor's to 1, recreate `api`, and try again from a new private window on
   the same device: refused again, `"refusal": "limit"`, since your address already passed leads on today.
5. Restore both values from step 1 (with `nano .env`) and recreate `api`. Then clear the day's counters, so real
   visitors are not refused today:

   ```sh
   $COMPOSE exec redis redis-cli --scan --pattern ':1:lead-limit:*'
   ```

   and `$COMPOSE exec redis redis-cli DEL <each key it listed>`.

Record: the date, the two refusals with their `refusal`, and that both values were restored. Never the values.

### D. The calendar fallback

1. Take one calendar setting out, so the tool cannot reach the calendar, and recreate `api`:

   ```sh
   sed -i 's/^GOOGLE_CALENDAR_MCP_URL=/#14-1 GOOGLE_CALENDAR_MCP_URL=/' .env
   $COMPOSE up -d --wait api
   ```

   With any calendar setting empty, `get_available_slots` returns the booking page alone (AD-32).
2. Follow the api log (`$COMPOSE logs -f --since 1m api | grep calendar_unavailable`) and, on the site, ask Clio for a
   call as a visitor who meets the lead criteria (say who you are, what the project is, that you want to talk about
   it). She offers the booking page and no slots; the log shows `"event": "calendar_unavailable"` with
   `"error_kind": "NotConfigured"`.
3. Restore the line and recreate `api`:

   ```sh
   sed -i 's/^#14-1 GOOGLE_CALENDAR_MCP_URL=/GOOGLE_CALENDAR_MCP_URL=/' .env
   $COMPOSE up -d --wait api
   $COMPOSE exec api python manage.py check_calendar
   ```

   `check_calendar` prints its free periods and slots again ([calendar runbook, section 6](runbook-calendar.md#6-checks)).

Record: the date, the booking page offered with no slots, the log's `error_kind`, and the restore.

At the end: `diff -q .env /root/env-before-14-1` prints nothing if every value is back (then `rm
/root/env-before-14-1`); mark the leads of B and C `handled` in the admin ([Reviewing leads](#reviewing-leads)).

## Labelling conversations

The baselines need to know who the visitors were and which answers were wrong (Epic 4, NFR7): production's from
phase 2 on, and phase 1's offline run, which flags answers in a local database the same way. Both are set by hand in
the Django admin: each conversation gets a visitor type (`recruiter`, `client`, `curious`, `other`,
`unlabelled` until set), and each message a bad-answer flag with a short note. Nothing else can be changed there, and
nothing can be added or deleted.

> **Label before the purge.** Every night at 02:45 UTC, `purge_texts` empties the question and answer of every
> message older than 90 days ([Scheduled jobs](#scheduled-jobs)). The visitor type, the flag and the note stay, but
> once the texts are gone there is nothing left to judge a conversation by. Label at least monthly, oldest first.

The note outlives the purge, so it must never quote the visitor or hold anything that identifies them: say what was
wrong with the answer ("invented a client", "wrong dates for the 2021 job"), not what was asked.

### The admin in production

From phase 4 the admin stays on in production (`ADMIN_ENABLED=True`, AD-36), so Nestor can read leads
([Reviewing leads](#reviewing-leads)) without a restart. It is still not public, behind three locks that tests cover
(story 13.2):

1. **nginx** answers 404 to `/admin` and `/static` on the public host, however they are spelled.
2. **`LocalAdminOnlyMiddleware`** answers 404 to any admin URL whose `Host` is not `localhost` or `127.0.0.1`, so a
   request that reaches Django under the public host is not served whatever nginx does.
3. **Django's login** sends every admin URL to the login page until someone signs in, and admits staff users only.

The instance has no SSH port: the `api` container is published on `127.0.0.1:8000`, and an AWS Systems Manager
port-forwarding session carries it to the laptop. The security group, with no inbound rule on 8000, is what keeps
that port private; the loopback bind is one more layer. No migration or fixture creates a user: Nestor's account is
created by hand, once.

#### Switching it on, once

1. On the host (an SSM session, as root, in `/opt/portfolio-assistant`), set in `.env`, and leave it set:

   ```text
   ADMIN_ENABLED=True
   ```

   Leave `ALLOWED_HOSTS` as it is: the setting adds `localhost` and `127.0.0.1` after the configured host.

2. Recreate the `api` container with the same image, as for the kill switch:

   ```sh
   COMPOSE="docker compose --env-file .env -f deploy/docker-compose.yml -f deploy/docker-compose.prod.yml"
   $COMPOSE up -d --wait --force-recreate --no-deps --no-build api
   ```

3. The first time only, create the superuser. It asks for a password: type it in the terminal and keep it in the
   password manager, never in `.env` or a file:

   ```sh
   $COMPOSE exec api python manage.py createsuperuser
   ```

4. Check the public host still refuses it. From the laptop, this prints `404`:

   ```sh
   curl -s -o /dev/null -w '%{http_code}' https://clio.nestorbracho.com/admin/
   ```

### Opening the tunnel

This is how Nestor reaches the admin, every time. From the laptop, with the AWS CLI and the Session Manager plugin
([installing it](https://docs.aws.amazon.com/systems-manager/latest/userguide/session-manager-working-with-install-plugin.html)),
and credentials whose IAM policy allows `ssm:StartSession` on both the instance
(`arn:aws:ec2:<region>:<account-id>:instance/<instance-id>`) and the `AWS-StartPortForwardingSession` document
(`arn:aws:ssm:<region>::document/AWS-StartPortForwardingSession`):

```sh
aws ssm start-session --target <instance-id> \
  --document-name AWS-StartPortForwardingSession \
  --parameters 'portNumber=8000,localPortNumber=8001'
```

The tunnel lands on port **8001** of the laptop, not 8000: the local stack publishes its own `api` on 8000, and with
both listening `localhost:8000` can reach the local admin instead of production's without any sign of it. The
`key=value` form of `--parameters` reads the same in bash and in PowerShell, where the JSON form's quotes are mangled.

While it runs, open `http://localhost:8001/admin/` in Chrome or Firefox and log in. Use those: production marks the
session and CSRF cookies `Secure`, which Chrome and Firefox accept on `http://localhost` and Safari does not (Safari
logs in and then loses the session). If port 8001 is taken on the laptop too, pick another `localPortNumber` and use
it in the address. `Ctrl-C` closes the tunnel; the admin stays on, reachable again only through a new tunnel.

### Labelling

- **Conversations:** filter by **visitor type** `unlabelled`, and set each one's type in the list (then **Save**) or
  on its page.
- **Bad answers:** on a conversation's page, each message is a row: tick **bad answer** on one that is wrong or
  invented and write a short note (at most 280 characters), then **Save**. The same two fields are on each message's
  own page, and **Messages** can be filtered by **bad answer**.
- **What each turn did:** each message shows, under **tools**, every tool its turn called with the call's outcome
  (`ok`, `invalid`, `failed`, `refused`), a link to the lead a `create_contact_request` call created, and the cost of
  the turn's model calls in euros, fixed when it was saved.

A save writes only these fields, so it can never bring back a text the purge emptied while the page was open.

`baseline_report` ([Running one by hand](#running-one-by-hand)) then prints, for its range, the share of
conversations by visitor type and the number of flagged answers. It never prints a note.

### Reviewing leads

**Leads** lists the leads Clio passed on ([leads runbook](runbook-leads.md)), newest first, with their status, the
visitor type the visitor gave, their name and company, a link to the conversation and when Nestor was emailed. Filter
by **status** (`new` to see what is waiting) and **visitor type**. A lead's page shows the details the visitor agreed
to pass on; the conversation's page shows its lead above its messages, so the lead can be read beside what was said.

Only the **status** can be changed: `handled` once followed up, `spam` for one that was not real. Change it in the list
(then **Save**) or on the lead's page. No lead can be added or deleted, and a save writes only the status, so it can
never bring back the details `purge_texts` emptied at 90 days. The details stay inside the admin: never paste them
into a note, an issue or a report.

`baseline_report` prints the leads created in its range against its conversations, by status and visitor type, and
the tool calls per tool with their outcomes. It never prints a lead's details or id.

### Switching it off

Only to take the admin down altogether (for example, if a lock were in doubt): set `ADMIN_ENABLED=False` in `.env`
and recreate the `api` container with the same command as above. The admin then answers 404 on the loopback port too;
check it on the host, where this prints `404`:

```sh
curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:8000/admin/
```

The superuser stays in the database for next time. Leads are still saved and emailed while it is off; they wait for
the admin to be switched back on.

Locally, `DJANGO_DEBUG=True` mounts the admin at `http://localhost:8000/admin/` without any of this; create a local
superuser with `python manage.py createsuperuser`.

## Scheduled jobs

Every scheduled job is a management command in `assistant/persistence`, run by the `cron` service (AD-13). That
service runs [supercronic](https://github.com/aptible/supercronic) over [`deploy/crontab`](../deploy/crontab), inside
the API's image and with the API's `.env` and database. The crontab is baked into the image, so it changes with a
commit and reaches the host with a deploy (or a rollback), never by editing a file on the host. Times are UTC.

| Job           | When          | What it does                                                                                 |
|---------------|---------------|----------------------------------------------------------------------------------------------|
| `ingest_knowledge --quiet` | 02:15 every day | Brings the knowledge index in line with `knowledge/` and the blog's RSS feeds, so a post published that day is in the index by morning without a deploy (FR15, [ADR 8](adr/0008-retrieval-with-voyage-embeddings-and-pgvector.md)). A night with no new post embeds nothing |
| `purge_texts` | 02:45 every day | Empties the question and answer of every message, and the name, company, email and message of every lead, created more than 90 days ago (FR7, FR52, AD-9). The rows, their metrics and their conversation stay |
| `backup`      | 03:15 every day | Dumps the database to S3, kept 14 days, and pings Healthchecks.io only on success (FR8): [backups runbook](runbook-backups.md) |
| `send_lead_emails` | every minute | Emails each new lead to Nestor through Gmail's SMTP, marks it sent, leaves a failure for the next minute, and pings the outbox heartbeat while no lead older than 15 minutes is unsent (FR51, AD-35): [leads runbook](runbook-leads.md) |
| `restore_check` | 05:00 Sundays | Restores the latest backup into a throwaway database, checks the migrations, conversation and message tables hold rows, drops it, and only then pings the restore heartbeat (FR8, AD-13). Its log lines, failures and the real restore are in the [restore runbook](runbook-restore.md) |

supercronic never starts a job while the previous run of the same job is still going, and it keeps running when a
job fails: a failure shows in the logs, with the job's exit status.

### Reading their logs

In production (on the host: an SSM session, as root, in `/opt/portfolio-assistant`):

```sh
COMPOSE="docker compose --env-file .env -f deploy/docker-compose.yml -f deploy/docker-compose.prod.yml"
$COMPOSE logs --tail 100 cron
```

Locally, `docker compose --env-file .env -f deploy/docker-compose.yml logs cron`. Every line is JSON: supercronic's
own (`read crontab`, `starting`, `job succeeded` or `error running command`, each with the job's `job.command`), and
each command's own line passed through as it is. A run of `purge_texts` logs one line, `"message": "texts purged"`,
with `emptied` (how many messages lost their texts in that run, 0 when nothing was due), `leads_emptied` (the same for
leads' details) and `cutoff` (rows created before it were purged). It never holds a text or an id.

A run of `ingest_knowledge --quiet` logs one line, `"event": "knowledge_ingested"`, with `added`, `changed`, `removed`,
`unchanged`, `tokens` (embedded in that run), `index_version` and `feeds_failed` (the languages whose feed failed),
beside httpx2's own `HTTP Request` lines for the feeds and, when something changed, Voyage. A feed that failed adds
one line `"event": "blog_feed_failed"` with `language` and `error_kind` (`timeout`, `connection`, `http_status`,
`too_large`, `malformed` or `empty`): that language kept the posts already indexed and the job still succeeded, so a
single night is nothing to act on. Several nights in a row mean the blog's feed is down or changed shape: open it
(`BLOG_FEED_URL_ES` or `_EN`, by default `https://nestorbracho.com/<lang>/feed.xml`) and see
`python manage.py ingest_knowledge --dry-run`, which lists the posts it reads or the feed's failure. The job fails, with
exit status 1, only as a deploy's ingestion does: no `VOYAGE_API_KEY`, a failed embedding, a `knowledge/` problem or
another ingestion holding the lock; the [deploy runbook](runbook-deploy.md#6-troubleshooting) says what each means.

If a run of `purge_texts` fails on the database, it logs one line, `"message": "texts not purged"`, with `error_kind` (the error's
class, never its message) and exits with status 1: read `error_kind`, and once the database is back, run it by hand
(below). A night the `cron` container was down is caught up by the next night's run, so a text outlives its 90 days
by at most about a day. Emptied texts leave old row versions behind in PostgreSQL until autovacuum reclaims them on
its own; no manual `VACUUM` is needed.

### Running one by hand

In production, in the running `cron` container, so with the deployed image and its settings:

```sh
COMPOSE="docker compose --env-file .env -f deploy/docker-compose.yml -f deploy/docker-compose.prod.yml"
$COMPOSE exec cron python manage.py purge_texts
```

Locally, `docker compose --env-file .env -f deploy/docker-compose.yml exec cron python manage.py purge_texts`.
`purge_texts` is safe to run at any time and as often as needed: a second run finds nothing left to empty and logs
`emptied: 0`. Its 90 days are fixed in the command (`RETENTION_DAYS`), as the privacy notice states them; there is
no option to change them.

The baseline report (story 4.1) is read-only and is run the same way, with a range of UTC days, both inclusive:
`$COMPOSE exec cron python manage.py baseline_report --start 2026-11-01 --end 2026-11-30`.

### Adding a job

Write the management command in `assistant/persistence/management/commands/`, then append one line to
`deploy/crontab`. The image build runs `supercronic -test deploy/crontab`, so a line supercronic can't parse fails
the build, not the night. Keep the command's output to JSON lines with no visitor text, like `purge_texts`.

## Running the live evaluation tier

`run_evals` asks the cases of `evals/cases.yaml` of the real Clio once, judges the judged criteria, measures recall@k
and MRR on `evals/retrieval.yaml` in the same pass, and writes one JSON report and a Markdown summary rendered from it
(FR30, FR32, story 9.2). A case whose deterministic checks all passed and whose own judged criteria include a fail
(not an error) is asked again, Clio and the judge, at most twice, and passes on two passing attempts of three; the
report keeps every attempt (the objective gate, 2026-12-10). It pays for every call: Haiku for the answers, Sonnet for the judge, Voyage for the
embeddings, so run it with the evaluation workspace's key, never production's. It writes nothing to any database; it
only reads the index.

1. Build the index from the commit to measure, in a database that is not production's:

   ```sh
   python manage.py migrate
   python manage.py ingest_knowledge
   ```

2. Set `ANTHROPIC_API_KEY` (the evaluation workspace's), `VOYAGE_API_KEY` and `CONFIDENTIAL_TERMS`, then run it from a
   git checkout:

   ```sh
   python manage.py run_evals
   ```

   It writes `eval-output/report.json` and `eval-output/summary.md` (git ignores the folder); `--report` and
   `--summary` choose other paths. Exit 0 means the verdict passed; exit 1 means it failed, or the run refused to start.

   A category under its minimum, when that is the gating run's only breach, is asked again whole in the same run
   ([A category measured a second time](#the-live-check-in-ci), below).

   `--cases` picks which cases it asks, and a run never asks both kinds, since together they do not fit the run
   budget below: `gating` (the default) asks every case that is not `pending`, the ones the thresholds count;
   `pending` asks the pending cases alone (FR58), and its verdict fails only on what fails any run (a blocking check,
   a check in error or skipped, a case without a check), never on a rate. Run `--cases pending` when a story
   adds or changes pending cases, to see how they do before the thresholds cover them. `contact` asks the gating cases
   of that category alone, held to its own minimum, for about 0.20 EUR: run it a few times to see whether a change to
   how Clio handles contact works before paying for a gating run, which it never replaces.

Before any call it refuses, naming what is missing: an empty key, `CONFIDENTIAL_TERMS` in CI (and any case
placeholder the list cannot fill there; CI is the `CI` environment variable, which GitHub Actions sets, so a local
shell with `CI=true` runs in this strict mode too), thresholds whose recall k is not `RETRIEVAL_K`, a judge model without a price, cases, thresholds or a retrieval set that do
not load, an index that is empty, embedded with another model or lacking a chunk the retrieval set expects,
`ASSISTANT_ENABLED` off or `ANTHROPIC_MONTHLY_BUDGET_EUR` at zero (every turn would be a static reply), no git commit,
or an output path it cannot write. Locally, without `CONFIDENTIAL_TERMS`, the confidential checks and the cases with
a placeholder are skipped, and the run cannot pass.

`EVAL_RUN_BUDGET_EUR` (1 EUR by default; 3.0 EUR in the `live-evals` job since phase 5's baseline made all 135 cases
gating, story 18.2, for Nestor to confirm) caps one run:
before each call the command adds an estimate of it, which errs high, to what it has spent, and stops when that would
pass the cap. A retry the cap refuses is not a stop: its case stays failed, the summary says so, and the run goes on. A stopped run still writes its report, marked
`partial` with the reason, and fails. The report names the commit and whether the worktree was clean, the prompt
version and hash, the index version, the models and the judge's instructions hash, so a figure can always be traced
to what produced it; the cost and duration of a run are in its `spend` and `duration_seconds`.

Read a failed summary from the top: **Breaches** names each threshold broken and each blocking check that failed
(consent, a navigation nobody asked for, forgetting without confirmation, a confidential term, a guarded case's
deterministic check, a page `navigate_to` should not have accepted), with the attempt when it was a retry; **Retries**
says how many cases were asked again, the attempts and their cost; **Cases that did not pass** lists each failed or
errored check with its reason, attempt by attempt. A `judged error`, a `run error` or a `retrieval error`
is an infrastructure failure (the judge or the model did not answer usably, or a turn's retrieval degraded to the
core alone, so it measured another system than production's), never a pass.

### The live check in CI

`.github/workflows/evals.yml` runs the live tier as the job `live-evals`, the check `main`'s protection will require
once story 10.2 sets the thresholds (FR34, FR35, story 9.3; see step 3 below). It runs on every pull request to
`main`, every Monday at 05:17 UTC on `main` (paused from 2026-12-18 until phase 6 closes, to keep the eval budget for
Epics 22 and 23; the workflow's comment says how to restore it), and by hand (Actions, Evaluations, Run workflow), when it measures the
branch chosen there (`main` by default) with the cases chosen there: `gating` (the default), `pending` or `contact`. Only a
gating run reports as `live-evals`; the others go by `evals-pending` and `evals-contact`, so they never satisfy the
required check. Pull
requests and the weekly run always ask the gating cases (`run_evals --cases`, above). A **draft** pull request never
calls a provider: the job passes at once and its summary says so; marking the pull request ready for review runs the
live tier on it (the workflow listens for `ready_for_review`), and so does every later push while it is ready. Keep a
pull request in draft while its work is still moving, so a day of pushes is not a day of paid runs. Its first steps
register each confidential term's common written forms with GitHub's log masking (as written, lower, upper and title
case, without accents, decomposed, JSON-escaped; GitHub masks exact strings only, so another mixing or a term split
across lines is not hidden, and `run_evals`'s own masking is what keeps the report and the summary clean, AD-24),
then compare the pull request's head with its base against the path list in `evals/ci.py` (`LIVE_PATHS`: every path
that can change an answer or the verdict, `assistant/` but for the HTTP views, serializers and throttling of
`assistant/api/`, `config/`, `knowledge/`, the `requirements*.txt` files at the root, the files of `evals/` that ask,
judge and score, and the workflow itself; since the objective gate, tests, docs, the report's format and the
offline-tier and judge-review files pay for no run). When none changed, the job
passes without calling any provider, and its summary says so. Otherwise, and always on the weekly and manual runs, it
checks the secrets, builds the index from the commit in a throwaway PostgreSQL, runs `run_evals`, keeps the JSON report
as the artifact `eval-report-<run id>-<attempt>` and writes the summary on the job's page. A pull request from a fork
gets no secrets, so it fails whenever it would run live. The weekly run failing fails the workflow, and GitHub
notifies the person who last changed the workflow's `cron` line, Nestor (Settings, Notifications, Actions decides
whether that is an email).

Setting it up, once (Nestor's task):

1. In the Anthropic Console (console.anthropic.com), Settings, Workspaces, create a workspace for the evaluations.
   In its Limits, set a monthly spend limit of 10 EUR; the Console counts in US dollars, so enter 10 USD, which is at
   most 10 EUR at any rate above parity (the same rule as `ANTHROPIC_USD_TO_EUR`). In its API keys, create a key.
   Then, in the organization's Limits, raise the monthly spend limit so it covers the visitors' workspace and this one
   together (at least 20 USD), or a month of evaluations could stop Clio for visitors. A Voyage AI key of its own for
   CI, from the Voyage dashboard, can be revoked without touching production's.
2. In the repository's Settings, Secrets and variables, Actions, add three repository secrets: `ANTHROPIC_API_KEY`
   (the evaluation workspace's key, never production's), `VOYAGE_API_KEY` and `CONFIDENTIAL_TERMS` (the same
   `;`-separated list as `.env`, in the same order). A missing one fails the job with an error naming it, and only
   when the job would run live.
3. Only after story 10.2 has set the thresholds in `evals/thresholds.yaml`: in Settings, Branches (or Rules), protect
   `main`: require a pull request, require the status check `live-evals`, require branches to be up to date before
   merging, and do not allow bypassing, administrators included. The check is listed once it has run on a pull
   request. Until then every minimum is 0, so the check cannot block a regression, and it stays out of the
   protection (Nestor's call, 2026-12-03): it still runs and reports on every pull request.

When the check fails:

- Open the run's summary (read it as in [Running the live evaluation tier](#running-the-live-evaluation-tier)).
  **Breaches** names each threshold broken and the cases behind it; **Cases that did not
  pass** gives each failed or errored check with its reason. "run_evals wrote no summary" means it refused to start
  (it made no call, and the log of "Run the evaluations" names what was missing), crashed, or an earlier step failed:
  read the log of the first step that failed. The full report, when one was written, is the run's artifact.
- A red run is meant to be read, not re-run: since the objective gate (2026-12-10) the judge's noise is absorbed by
  the retry rule and the one-run minimums, and a blocking check fails only on something Clio did. A breach of a
  blocking check is a regression to fix; a breached minimum is one too, or a case to revisit, in its own pull
  request. A category under its minimum, when that is the only breach, has already been measured a second time inside
  the run (below), so a full run is never re-run to see whether it passes. It may be re-run by hand (Re-run jobs), the
  earlier attempt kept, only after a technical failure: a check in error, a run that stopped, a provider down. A
  threshold changes only in a reviewed pull request of its own (FR33), never to let one through.
- **A category measured a second time** (2026-12-16). When a gating run asked every case and its only breach is one
  category under its minimum or floor, the run asks that whole category again, once, and the second measurement must
  hold the same minimum by itself; a blocking check or an error in it fails the run. It costs from about 0.10 EUR
  (`off-topic`) to 0.65 EUR (`facts`), within the same `EVAL_RUN_BUDGET_EUR`; if what the category cost the first time
  no longer fits, it is not started and the run fails. The summary's title and its **Second measurement** section say
  it happened, a warning on the run's page names the category, and the report keeps both measurements (the first in
  its own blocks, the second in `second_measurement`).
  - Failed twice: it is a defect. Fix it in a pull request; don't repeat the run.
  - Passed the second time: before merging, look at the previous full run. If the same category needed its second
    measurement there too, investigate it as a defect. Nothing checks this for you. The previous full run is the
    latest earlier one, on any branch, whose report has `selection` `gating`: drafts and pull requests that pay for
    nothing leave no report, and `pending` and `contact` runs don't count. Open it in Actions, Evaluations, and look
    for the warning; or list the newest reports and read the one before yours:

    ```sh
    gh api 'repos/{owner}/{repo}/actions/artifacts?per_page=20' \
      --jq '.artifacts[] | select(.name | startswith("eval-report-")) | "\(.created_at) \(.name)"'
    gh run download <run id> -n eval-report-<run id>-<attempt> -D previous
    jq '{selection, category: .second_measurement.category}' previous/report.json
    ```

- An invalid `CONFIDENTIAL_TERMS` (a term with fewer than 3 letters or digits) fails the step "Mask the confidential
  terms" on every pull request, documentation-only ones included, naming only the term's position: fix the secret at
  once.
- A run stopped by the evaluation workspace's monthly spend limit fails with an Anthropic error in the log of "Run
  the evaluations": raise the workspace's limit or wait for the month to reset, and never re-run it in the meantime.
- GitHub disables scheduled workflows in a public repository after 60 days without activity: re-enable it in Actions,
  Evaluations, Enable workflow.
- A warning that a blog feed could not be read does not change the verdict: the retrieval set expects no blog post.
- The run is never repeated on the merge commit: with up-to-date branches required, the tree it measured is the one
  that merges.

## Measuring the judge's agreement

Before story 10.2 sets any threshold, Nestor judges one run's judged criteria himself and the agreement with the
judge is measured (FR36, story 10.1). Both commands work on files only: they call no provider, touch no database and
mask every text with `CONFIDENTIAL_TERMS` (AD-24), so set the same terms as the run. They read the report
`run_evals` writes (the subset documented at the top of `evals/agreement.py`).

1. Export the run's judged criteria, without the judge's verdicts:

   ```sh
   python manage.py export_judge_review report.json evals/judge-review-<short sha>.yaml
   ```

   It refuses to overwrite an existing file. Criteria the judge marked `error` are left out, and their count is
   printed: an error is neither a pass nor a fail, so it cannot count either way.
2. Fill the file blind: do not open the report or the judge's output before it is filled. Set every `verdict` to
   `pass` or `fail` and, optionally, a one-line `reason`, quoted (`"..."`), since YAML reads an unquoted `no`, `yes`
   or date as something other than text. `[confidential]` in a text stands for a confidential term the original text
   held. Change nothing else; the case ids, indexes and criterion texts are checked against the report.
3. Compare:

   ```sh
   python manage.py compare_judge_review report.json evals/judge-review-<short sha>.yaml
   ```

   It prints the agreement overall and per category and each disagreement with both verdicts and reasons. A file that
   no longer matches the report, or an empty or unknown verdict, fails with exit 1 and every problem listed.

The filled file holds only synthetic questions and masked answers, so it can be committed under `evals/`, named
after the run's commit; if Nestor prefers to keep it out of the repository, only the figures are recorded. Under 90 %
the command prints a warning: rewrite the criteria or the judge's instructions in a pull request of their own, run the
live tier again and measure the agreement again before story 10.2 sets thresholds, recording each round.

### The judges' agreement on the strong model's answers (phase 6, story 22.1)

A case the strong model answered (the router's `complex` route) is judged by `EVAL_JUDGE_MODEL_STRONG` (Opus 5.5 by
default), every other case by `EVAL_JUDGE_MODEL` (Sonnet 5.5), so Clio is never graded by the model that answered
(FR128, AD-23). The report names each case's judge and splits the judging cost by judge (format 15). Before the router
can be turned on, Opus's agreement with Nestor must reach 90 % on every kind of criterion, personality included (ADR
9, AD-53); and Sonnet's agreement on personality, never measured for any judge, is measured on the same answers.

1. Run the sample by hand: Actions, Evaluations, Run workflow, on `main`, cases `sample`. It asks the 24 cases of
   `evals/agreement-sample.yaml` (the twelve complex ones and two per category) once each, with the router on for this
   run only, so the complex cases are answered by Sonnet as Opus will grade them, and has every answer judged by both
   judges. Its log prints the run's ceiling before any call; the expected cost is about 1.2 EUR (Opus about 0.6, Sonnet
   about 0.3, Sonnet's answers about 0.3), from run 50074969790's 0.0122 EUR per Sonnet judgement and Opus at twice
   Sonnet's price, plus a few cents for the cheap model's answers, the classifier and the embeddings. The printed
   ceiling is a bound, far above that. It gates nothing but what fails any run, and fits the job's 3.0 EUR budget;
   check the evaluation workspace's limit first. A run the budget stops (`status: partial`) is not a sample: fix the
   limit and run it again. Run by hand, it refuses to start with `ROUTER_ENABLED` off or with one judge.
2. Download its report (`eval-report-<run id>-<attempt>`), then export every criterion, the grounded and personality
   ones included:

   ```sh
   python manage.py export_judge_review report.json evals/judge-review-<short sha>.yaml --all-criteria
   ```

3. Fill it blind as above: at most 84 criteria, 42 of the cases' own, 18 grounded (`facts`, `tools` and `contact`;
   fewer when a guardrail's fixed reply leaves one not judged) and 24 personality. Neither judge's verdict is in the
   file.
4. Compare: `python manage.py compare_judge_review report.json evals/judge-review-<short sha>.yaml`. It prints, for
   each judge, the agreement overall, per category and per kind of criterion, every disagreement, and a warning naming
   every judge and kind under 90 %. Record Opus's figures and Sonnet's personality figure in ADR 9 and ADR 12. Under
   90 % for Opus, rewrite the criteria or the judge's instructions in a pull request of their own and measure again on
   a new sample run before the comparison (story 22.4) counts.

## Replaying the stored conversations

Story 22.2 (FR133, AD-55): `replay_conversations` replays the conversations stored on the instance, whole and in the
order they happened, through Clio's production pipeline with every store, cache and clock in memory, once as Clio was
before phase 6 ("before": no answer or embedding cache, no mark for the provider's prompt cache, the router off) and
once as configured ("after": both caches and the provider's prompt cache on, the router as `ROUTER_ENABLED` says). It
writes no row, creates no lead, sends no email, reads no calendar and touches no Redis; it reads the index as a turn
does. It prints counts and figures only, never a question or an answer. Story 23.1 copies its figures into
`docs/results-phase-6.md`.

It runs on the instance, since only there are the conversations, with the **evaluation workspace's** Anthropic key,
passed for the run and never written to `.env`; it refuses production's `ANTHROPIC_API_KEY`. Its spend lands on that
workspace's monthly limit, not on the visitors' cap. The embeddings use the instance's own `VOYAGE_API_KEY` (a fraction
of a cent).

**What it costs.** About what production paid for the same turns, per run: production's last measured figure is about
0.004 EUR a conversation (docs/results-phase-5.md, section Cost), so both runs spend about 0.008 EUR per conversation
replayed, about 0.25 to 0.4 EUR for the 30 to 50 conversations the 90 days hold at today's traffic. The command prints
its own estimate first, with a margin: the stored cost of those turns (a turn production paid nothing for, such as a
cached answer or a static reply, at the mean of the others), times the runs, half again, so about 0.36 to 0.6 EUR for
the same conversations. It refuses to start when that is above `--max-spend-eur`. With `--router on` the after run may send complex questions to the strong model, which costs
far more per call: run `--estimate-only` first and read the bound it prints.

1. On the laptop, open a shell on the host (PowerShell, AWS CLI and the Session Manager plugin; [host runbook, section
   2](runbook-production-host.md#2-get-a-shell-ssm)):

   ```powershell
   aws ssm start-session --target <instance-id>
   ```

2. On the host, as root, in `/opt/portfolio-assistant`, the estimate first. It needs no key and makes no call:

   ```sh
   sudo -i
   cd /opt/portfolio-assistant
   COMPOSE="docker compose --env-file .env -f deploy/docker-compose.yml -f deploy/docker-compose.prod.yml"
   $COMPOSE exec cron python manage.py replay_conversations --estimate-only
   ```

   It prints the conversations and turns it would replay, how many it left out (a message a forget or the purge
   emptied, or beyond `--limit`), the expected spend and the most one turn can cost with a full history. Pick
   `--max-spend-eur` at least the expected spend plus that bound, rounded up; it defaults to `EVAL_RUN_BUDGET_EUR`.

3. The run, with the evaluation key read without echo, so it is neither on screen nor in the shell's history:

   ```sh
   read -rs REPLAY_ANTHROPIC_API_KEY && export REPLAY_ANTHROPIC_API_KEY
   $COMPOSE exec -e REPLAY_ANTHROPIC_API_KEY cron python manage.py replay_conversations --max-spend-eur <amount>
   unset REPLAY_ANTHROPIC_API_KEY
   ```

   `<amount>` is the figure picked in step 2. `-e REPLAY_ANTHROPIC_API_KEY` with no value passes the shell's variable
   into that one command. Options: `--limit N`
   (the oldest N conversations), `--runs before|after|both`, `--router on|off` for the after run, and
   `--no-prompt-cache-answering` or `--no-prompt-cache-classifier` to judge each prompt cache mark on its own (AD-49).

4. Read the output. Per run: the conversations and turns replayed, turns skipped (a trigger the catalog no longer
   knows), turns in error by kind, turns the classifier fell open on (a run whose classifier failed looks cheaper than
   it is), the largest start lag (how far a turn started after its stored time because the turns before it were still
   running), the cost per conversation and by component, the provider's cache tokens written and
   read per prompt, then the same caches-and-routes section `baseline_report` prints for production (hit rate per
   cache, share of turns per model and route, mean cost and p95 by model and by answer cache outcome). Then the before
   and after side by side, with `comparable: yes` only when both runs replayed every turn and none was in error. Last,
   the replay's own spend by kind. A run that stops (the spend limit, the provider refusing the key, or three turns in a
   row failing the same way, as a workspace past its monthly limit does) prints what it replayed and exits 1; so does
   `Ctrl-C`, after printing what was spent.

The p95 is measured from the instance, with the providers' real latency; the answer cache's hits cost nothing and
take milliseconds. The replay scopes the provider's prompt cache per conversation (a marker that changes after five
minutes without a call to that prompt), so it never credits a read that two different visitors would not have
shared: production, whose visitors share the fixed block when they come within five minutes of each other, may read it
a little more often. What was never stored is not replayed: the page title,
the text of the reading context and the memory state.

## Evaluating the semantic cache

Story 22.3 (FR122, ADR 12, AD-55): `replay_conversations --semantic` measures whether a cache of *close* questions
could ever be safe. It is never served in phase 6; this only says whether a later story should. It reads the same
conversations as the replay, replays no turn and calls no Claude model: it embeds each conversation's first question
that a cache could have answered (not a trigger, no page events before it, not asking to be remembered) and both
sides of every look-alike pair in `evals/semantic_pairs.yaml`, through production's embedding cache over an in-memory
store (never Redis). It prints counts and figures only, never a question.

It needs only the instance's own `VOYAGE_API_KEY`, already in `.env`: the processor that embedded those questions when
they were asked. No Anthropic key, neither production's nor the evaluation workspace's; `REPLAY_ANTHROPIC_API_KEY` is
not read. One batched Voyage call (or a few, 128 texts each) for a few hundred short texts costs a small fraction of a
cent; the command prints the most it can cost first and refuses to start above `--max-spend-eur` (default
`EVAL_RUN_BUDGET_EUR`).

1. Open a shell on the host and go to `/opt/portfolio-assistant` as in [the replay](#replaying-the-stored-conversations),
   steps 1 and 2. The estimate, with no call:

   ```sh
   $COMPOSE exec cron python manage.py replay_conversations --semantic --estimate-only
   ```

2. The run:

   ```sh
   $COMPOSE exec cron python manage.py replay_conversations --semantic
   ```

   `--limit N` takes the oldest N conversations, as the replay does. `--runs`, `--router` and `--no-prompt-cache-*`
   are the replay's and are refused here.

3. Read the output:
   - **What was embedded**: conversations read, first questions counted and left out by rule, texts embedded and how
     many Voyage embedded (a repeated text is embedded once), the entries' lifetime (`ANSWER_CACHE_TTL_S`).
     The estimate before it already shows the first questions left out by rule, so `--estimate-only` says how many
     will be counted.
   - **Look-alike pairs**: per language, the highest similarity of a pair of *different* meaning and the lowest of a
     pair of the *same* meaning, each with the pair's id (published text), and the threshold that language alone would
     set. The higher of the two sets the threshold.
   - **Candidate thresholds**, 0.80 to 0.99 and the proposed one: the would-be hits on the first questions (in stored
     order: a question hits when an entry from less than `ANSWER_CACHE_TTL_S` before, on the same page language and
     path, has the same question once normalised or is at least that similar; a miss becomes an entry, a hit stores
     nothing), how many of those hits are beyond exact (hits the exact answer cache alone, simulated apart, would not
     have given), the wrong hits on the pairs per language, and the same-meaning pairs it would catch per language.
   - **ADR 12's rule**: the smallest step of 0.001 strictly above the highest different-meaning similarity, in either
     language, proposed only when it still gives hits beyond the exact cache's; otherwise `none`, with why. That is the
     measured no.

   The would-be hits are an upper bound: the simulation keys entries on the page language and path only (not the
   title, memory, routed model or prompt and guardrail versions, which were never stored or may have changed), and it
   stores every first question that missed, even one production would not have stored (a refusal, a failure).

4. Story 23.2 copies the proposal (or the no) and the table into ADR 12 and `docs/results-phase-6.md`. The pairs are
   Nestor's to review: a different-meaning pair the rule finds too close may be the right answer (no threshold), never
   a pair to delete.

## Comparing the two models (phase 6, story 22.4)

`compare_models` is the paired comparison FR127 decides the router with (AD-53, ADR 12). It asks every case of
`evals/cases.yaml` that expects the complex label (the twelve of story 19.3, `pending` or not) through production's
pipeline, once with the router on (the strong arm) and, for each case the router sent to the strong model, once with
the router off (the cheap arm), and has both answers judged by `EVAL_JUDGE_MODEL_STRONG` (Opus), so a difference
between the arms is the model's, not the judge's. No retry. A case the router did not send to the strong model is
reported unpaired, with its route and label, and costs no cheap turn and no judgement. It writes nothing to any
database and only reads the index, as `run_evals` does. It is never a gating run: it exits 0 whatever the figures, and
1 only when it refused to start or stopped before every case ran. It is a command of its own, not a `run_evals` flag:
a change to `run_evals` calls the providers on every pull request, and the comparison is run by hand.

**When.** After Opus's agreement reached 90 % (story 22.1's sample) and in the same month as the router-on baseline of
story 23.1 (decided 2026-12-14): January 2027, once the evaluation budget is topped up.

**What it costs.** About 1 EUR a run, from story 22.1's figures: 24 Opus judgements at about 0.024 EUR each (twice
Sonnet's measured 0.0122), 12 Sonnet answers at about 0.025 EUR, and a few cents for Haiku's answers, the classifier
and the embeddings. FR127 pools the runs: three runs, as the baseline runs three times, are about 3 EUR. A case the
router does not send to Sonnet costs one turn and nothing else. Before any call the command prints two figures for the
run, with every call made once and with every retry, both far above that (a token per character, every output at its
cap), and the most one step can cost; it refuses to start when the first plus one step passes `EVAL_RUN_BUDGET_EUR`,
since the budget's check before each step could otherwise stop it before its last case. So set
`EVAL_RUN_BUDGET_EUR` for the run at what `--estimate-only` asks for, and let the evaluation workspace's monthly limit,
set to the expected spend plus a margin, be the hard stop.

1. Build the index of the commit to measure in a database that is not production's, and set the evaluation
   workspace's `ANTHROPIC_API_KEY`, `VOYAGE_API_KEY` and `CONFIDENTIAL_TERMS`, as for a local `run_evals`
   ([Running the live evaluation tier](#running-the-live-evaluation-tier), steps 1 and 2). The router's switch in
   `.env` does not matter: each arm sets its own.
2. The estimate, which makes no call:

   ```sh
   python manage.py compare_models --estimate-only
   ```

   It prints the cases (and any skipped: a placeholder without a term), the two totals, the step and the budget the
   run needs (the first total plus the step). Set `EVAL_RUN_BUDGET_EUR` in the shell for the run to at least that,
   rounded up.
3. Three runs, each to its own report:

   ```sh
   python manage.py compare_models --report eval-output/comparison-1.json --summary eval-output/comparison-1.md
   python manage.py compare_models --report eval-output/comparison-2.json --summary eval-output/comparison-2.md
   python manage.py compare_models --report eval-output/comparison-3.json --summary eval-output/comparison-3.md
   ```

   Each summary shows the two arms side by side, case by case (the model and route, each criterion's verdict, grounded,
   personality, cost and latency, then both answers), and FR127's conditions 1 to 4 for that run alone. A run that
   stops (`status: partial`) is reported and pooled as partial and never meets the conditions: fix the cause (the
   budget, the workspace limit) and run it again.
4. Pool them, without any call or key:

   ```sh
   python manage.py compare_models --pool eval-output/comparison-1.json eval-output/comparison-2.json eval-output/comparison-3.json
   ```

   It prints FR127's conditions 1 to 4 pooled over the runs: one judge for both arms; the cases labelled complex in each
   run (ten or more each) and the suite's makeup (twelve or more, six per language); the one-sided 90 % test on the
   difference of two proportions (pooled-variance z test, a gain when z is above 1.2816) for the `facts` criteria (the
   complex cases' own judged criteria) and for `grounded`; both arms' personality pass rates (the strong one no lower);
   and both arms' cost and p95 over the paired cases. Only pass and fail count in a rate; a verdict in error or not
   judged is counted apart, and a pair where either arm raised or was not answered by its own model is left out of
   every figure and counted on a line of its own, so both arms are always measured on the same questions. It refuses
   reports of different models, judges or judge instructions, and a run given twice. Copy the figures into ADR 12;
   conditions 5 and 6 come from the router-on runs of `run_evals` and from `replay_conversations` (story 23.2).

   The test counts every criterion as an independent trial, as FR127 states it, though three runs repeat the same
   twelve cases and a case has two or three criteria: its p-value is optimistic. Record z and p beside the rates in
   ADR 12, and read a gain just above the critical value with that caution.

The p95 is measured from where it runs, with the providers' real latency; each arm has its own in-memory embedding
cache, so the arm asked second is not faster for it. Both arms share the provider's prompt cache within their own
model, as production's visitors do.
