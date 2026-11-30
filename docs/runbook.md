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

## Scheduled jobs

Every scheduled job is a management command in `assistant/persistence`, run by the `cron` service (AD-13). That
service runs [supercronic](https://github.com/aptible/supercronic) over [`deploy/crontab`](../deploy/crontab), inside
the API's image and with the API's `.env` and database. The crontab is baked into the image, so it changes with a
commit and reaches the host with a deploy (or a rollback), never by editing a file on the host. Times are UTC.

| Job           | When          | What it does                                                                                 |
|---------------|---------------|----------------------------------------------------------------------------------------------|
| `purge_texts` | 02:45 every day | Empties the question and answer of every message created more than 90 days ago (FR7, AD-9). The row, its metrics and its conversation stay |
| `backup`      | 03:15 every day | Dumps the database to S3, kept 14 days, and pings Healthchecks.io only on success (FR8): [backups runbook](runbook-backups.md) |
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
with `emptied` (how many messages lost their texts in that run, 0 when nothing was due) and `cutoff` (messages created
before it were purged). It never holds a text or an id.

If a run fails on the database, it logs one line, `"message": "texts not purged"`, with `error_kind` (the error's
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
