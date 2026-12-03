# Proving the protections in production

Story 2.6. The kill switch (FR12), the spending cap (FR11) and the per-IP rate limit (FR9) are tested in CI and on a
laptop; this procedure proves that they hold in production, through Cloudflare and nginx, and sets the Anthropic
Console limit that backs the cap up (ADR 2, NFR3). Each step has a command, the result to expect and a line to fill
in [the record](production-protections-record.md).

It takes about an hour, most of it waiting for a fresh 20-minute window. Run it at a quiet time: while it runs,
visitors get the `disabled` reply for about half an hour and the `budget_reached` reply for a few minutes.

| Story AC | Steps |
| --- | --- |
| The kill switch: `disabled` with the documented command, normal answers again without a deploy | 1, 2, 4 |
| The rate limit: a burst past 40 in 20 minutes gets 429 with the static message; refused requests are not stored | 3 |
| The cap: `budget_reached` without calling the model; normal answers again once restored | 5 |
| The Console limit, slightly above the cap; the results recorded with dates and outcomes | 6, 7 |

## What the tools print, and what they never do

- `deploy/scripts/prove_protections.py` runs on the laptop. `probe` sends one chat message and checks the reply;
  `burst` sends messages in one conversation until the first 429, plus one more to confirm it, then stops. They
  print status codes, reasons, `Retry-After`, timings, true/false checks and conversation ids, then `PASS` or
  `FAIL: <what differed>`, and exit 0 or 1. They never print an IP address, an answer's text or an exception's
  message: a network error prints only its class, such as `error=gaierror`.
- `count_messages` runs on the host, inside the `api` container. It reads no text and changes no row: it prints
  how many messages match, by reason, how many name a model (`with_model`) and how many have a cost above zero
  (`with_cost`). A static reply has neither, so a `disabled` or `budget_reached` message with a model or a cost
  would mean the model was called.

Copy into the record only those lines and dates: never an IP address, a visitor's text, an account id or a secret.

## Preconditions

- The deploy of story 2.5 has run, and Clio answers through Cloudflare. The chat widget is live on the site's
  home page before this story is closed (that work is tracked in the site's repository).
- On the laptop: a checkout of this repository at the deployed commit and Python 3.11 or later, nothing installed.
  The script reads the expected texts from `assistant/core/messages.py`, so the checkout must match what is
  deployed. Its clock is synced with internet time: the rate limit's windows are fixed in UTC.
- On the host: an SSM session as root in `/opt/portfolio-assistant`, with the Compose command of
  [docs/runbook-production-host.md](runbook-production-host.md), section 7:

  ```bash
  COMPOSE="docker compose --env-file .env -f deploy/docker-compose.yml -f deploy/docker-compose.prod.yml"
  ```

- Every `.env` change below is applied with the production command of [docs/runbook.md](runbook.md), "Switching
  Clio off" (added by story 2.5): the settings are read once at startup, so the `api` container is recreated, never
  restarted, and never rebuilt.

  ```bash
  $COMPOSE up -d --wait --force-recreate --no-deps --no-build api
  ```

  Requests that arrive while the container starts, a few seconds, fail: wait for the command to return before the
  next probe.

On the laptop, from the repository root, in bash:

```bash
API=https://clio.nestorbracho.com
PROVE="python3 deploy/scripts/prove_protections.py"
```

Or in PowerShell, where every `$PROVE …` below becomes `py deploy/scripts/prove_protections.py …`:

```powershell
$API = 'https://clio.nestorbracho.com'
py deploy/scripts/prove_protections.py probe --url $API --expect answered
```

### The day's limit

Besides 40 every 20 minutes, the API admits 120 messages a day from one address, in a window that resets at
00:00 UTC. A run without reruns admits about 50 requests from the laptop's address (the burst's 40 and the
probes). Each rerun of the burst spends up to 40 more, so there is room for at most one rerun before steps 4 and 5
on the same day; after a second one, finish the run the next day (UTC).

Write the date and time in UTC (`date -u`) at the top of the record, and the commit or image tag deployed.

## 1. Baseline: Clio answers

Laptop:

```bash
$PROVE probe --url $API --expect answered
```

Expected: `status=200 reason=answered`, an `answer_length` above 0, `no_store=True cors=True`, then `PASS`. This one
request calls the model.

## 2. The kill switch turns Clio off

Host: in `.env`, set `ASSISTANT_ENABLED=false`, then recreate the container with the command above. Note the time
the command returned.

Laptop:

```bash
$PROVE probe --url $API --expect disabled --language es
$PROVE probe --url $API --expect disabled --language en
```

Expected for each: `status=200 reason=disabled language=… answer_matches_catalog=True no_store=True cors=True`, then
`PASS`. Host, for each conversation id printed:

```bash
$COMPOSE exec api python manage.py count_messages --conversation <conversation_id>
```

Expected: `"messages": 1, "by_reason": {"disabled": 1}, "with_model": 0, "with_cost": 0`. The message is recorded
and the model was not called.

Leave Clio off for step 3.

## 3. The rate limit refuses a burst, and stores nothing it refused

The burst runs with Clio off, so its 40 admitted requests are static replies and cost nothing: the rate limit runs
in the view before the core, whatever the kill switch says. It stops at the first refused request plus one to
confirm it, so it does not keep hammering the API.

The 20-minute windows are fixed in UTC: they start at :00, :20 and :40 past each hour. Step 2's requests count in the
window they were sent in, so start the burst in the next window, in its first few minutes; the script prints how
many seconds of the window are left (`window_left_s`). If a window boundary passes during the burst, it fails with
`window rolled over, rerun`: wait for the next window and run it again.

Laptop:

```bash
$PROVE burst --url $API
```

Expected: 40 lines `status=200 reason=disabled`, then two `status=429 reason=rate_limited retry_after=<seconds>`,
then `burst admitted=40 rate_limited=2 retry_after=<seconds> conversation_id=<id>` and `PASS`. Each 429 was checked
against the catalog's `rate_limited` text and has a positive whole `Retry-After`. If the first request is already
refused, the script passes with `admitted=0` and a note: the window was used before, so run it again in a fresh one
for a full record.

If any admitted reply is not `disabled` (Clio was on), the script stops at that first reply, so at most one model
call is spent. Turn Clio off and rerun in a fresh window.

Host:

```bash
$COMPOSE exec api python manage.py count_messages --conversation <conversation_id from the burst>
$COMPOSE logs --since 30m api | grep -c '"message": "rate limited"'
```

Expected: `"messages": 40, "by_reason": {"disabled": 40}, "with_model": 0, "with_cost": 0`. Every admitted request
reused the burst's conversation, so 40 is exactly what was admitted: a 41st or 42nd message would be a refused
request that reached the database. The log count is at least 2: refused requests are only counted in the logs
(AD-6).

The laptop's address stays refused until the window ends: wait the `Retry-After` seconds before step 4.

## 4. The kill switch turns Clio back on, without a deploy

Host: in `.env`, set `ASSISTANT_ENABLED=true`, then recreate the container with the same command. No deploy, no
image change.

Laptop:

```bash
$PROVE probe --url $API --expect answered
```

Expected: `status=200 reason=answered`, then `PASS`.

## 5. The spending cap stops the model, and lifting it restores answers

A cap of 0 is at or below any month's spend, so every turn is over it. Clio stays on: with the kill switch off, the
`disabled` reply would come first and the cap would never be reached.

Host: in `.env`, note the current `ANTHROPIC_MONTHLY_BUDGET_EUR` (10 unless changed), set it to `0`, then recreate the
container.

Laptop:

```bash
$PROVE probe --url $API --expect budget_reached --language es
$PROVE probe --url $API --expect budget_reached --language en
```

Expected for each: `status=200 reason=budget_reached answer_matches_catalog=True`, then `PASS`. Host, for each
conversation id printed:

```bash
$COMPOSE exec api python manage.py count_messages --conversation <conversation_id>
```

Expected: `"messages": 1, "by_reason": {"budget_reached": 1}, "with_model": 0, "with_cost": 0`: the model was not
called.

Host: set `ANTHROPIC_MONTHLY_BUDGET_EUR` back to the value noted, then recreate the container. Laptop:

```bash
$PROVE probe --url $API --expect answered
```

Expected: `status=200 reason=answered`, then `PASS`.

## 6. The Anthropic Console limit

In the Anthropic Console, set a monthly spend limit on the organization (or the workspace) that holds the production
key, slightly above the cap: the cap is 10 EUR, counted at 1.00 USD per EUR on list prices, so a limit of about
12 USD leaves the cap to act first and stops the bill if the assistant's own count is ever wrong. Record the date,
the amount and where it was set (organization or workspace), never an account id.

## 7. Close the record

Host, to confirm the final state:

```bash
grep -E '^(ASSISTANT_ENABLED|ANTHROPIC_MONTHLY_BUDGET_EUR)=' .env
$COMPOSE exec api python manage.py count_messages --since <the start time in the record, e.g. 2026-12-01T09:00:00Z>
```

Expected: `ASSISTANT_ENABLED=true` and the cap at its value. For a run without reruns, the count is about
`"by_reason": {"answered": 3, "budget_reached": 2, "disabled": 42}`, with `with_model` equal to the `answered`
count: the baseline, step 4 and step 5's restore are the only model calls. Real visitors' messages during the run
add to every figure. Copy the counts into the record, sign it with the date and commit it.

## When a step fails

- `FAIL: no HTTP response` with `error=<class>`: DNS, TLS or a timeout between the laptop and Cloudflare. Check
  `curl -si $API/healthz` from the laptop.
- `status=403` or a body that is not JSON: Cloudflare answered, not the API (a challenge or a firewall rule). Check
  the zone's Security events for the time of the run.
- A probe gets `status=429 reason=rate_limited`: the laptop's address is still refused, too early after the burst or
  with the day's 120 used up. Wait the `Retry-After` seconds the API sent (`curl -si` shows it), then probe again.
- `FAIL: no 429 within 45 requests`: the rate limit let every request through. Look for `rate limit unavailable`
  in `$COMPOSE logs --since 30m api`: when Redis is unreachable the throttle lets requests through, so check
  `$COMPOSE ps redis` before rerunning.
- `status=502` or `503`: the container was starting or is down. `$COMPOSE ps` and `$COMPOSE logs --tail 100 api`.
- `Cache-Control is not exactly one no-store` or `does not echo the origin`: nginx or the API's settings
  (`CORS_ALLOWED_ORIGINS` in `.env`) differ from story 2.4.
- A protection that does not hold is a bug, not a step to skip: switch Clio off, record the failure and fix it in a
  story of its own before rerunning.
