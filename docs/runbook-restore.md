# Restoring a backup

Story 3.3 (FR8, AD-13). The nightly `backup` job (story 3.2) puts a `pg_dump` in S3; `restore_check` proves, every
Sunday, that the latest one brings Clio back. This page says how to run that check by hand, how to set up its alert,
and how to restore into the live database for real. The first production restore is recorded in
[restore-record.md](restore-record.md).

All commands run on the host: an SSM session, as root, in `/opt/portfolio-assistant`
([production host runbook](runbook-production-host.md)), with

```sh
COMPOSE="docker compose --env-file .env -f deploy/docker-compose.yml -f deploy/docker-compose.prod.yml"
```

## What `restore_check` does

1. Drops the throwaway databases a killed run left behind, once their name stamps them more than 6 hours old (each
   holds a copy of visitors' texts that the 90-day purge never reaches).
2. Asks the backup storage for the latest key under `backups/` and downloads it into a temporary directory.
3. Creates a throwaway database on the same PostgreSQL server, named `restore_check_<UTC stamp>_<8 hex>`, and runs
   `pg_restore --no-owner --no-privileges --exit-on-error` into it.
4. Checks that `django_migrations`, `persistence_conversation` and `persistence_message` exist and hold rows.
5. Drops the throwaway database, whatever happened in 3 and 4, and removes the downloaded dump.
6. Only if everything passed, pings the restore check of Healthchecks.io (`HEALTHCHECK_RESTORE_URL`).

It never writes to the live database: it refuses to run when the throwaway name is the live database's, and it only
drops names of its own pattern. The `cron` service runs it Sundays at 05:00 UTC ([`deploy/crontab`](../deploy/crontab)),
after the night's backup.

**Every table must hold rows.** A production database with no conversation yet fails the check (`failed_step:
check`, `table: persistence_conversation`): that is expected until the first visitor has talked to Clio.

## Running it by hand

```sh
$COMPOSE exec cron python manage.py restore_check
```

It is safe at any time, the Sunday run included: a run by hand never sweeps a throwaway database less than 6 hours
old. It prints one JSON line and exits 0 or 1:

- `"message": "restore check passed"`, with `backup_key`, `rows` (the row count of each checked table),
  `duration_ms`, `swept` (leftovers dropped), `throwaway_dropped` and `ping_sent` (whether a ping was attempted: `false` when `HEALTHCHECK_RESTORE_URL` is
  empty). A ping that cannot be delivered does not fail the check: the heartbeat logs its own `heartbeat not sent`
  line, and Healthchecks.io alerts as if the run had failed.
- `"message": "restore check failed"`, with `failed_step` and `error_kind` (the error's class, never its message), and
  `table` when a check failed. Neither line ever holds a text, an id, a password or `pg_restore`'s output.

| `failed_step` | Meaning | What to do |
| --- | --- | --- |
| `guard` | The throwaway name was refused | A bug: never expected. Nothing was created or dropped |
| `sweep` | A leftover could not be dropped | The run stopped before restoring anything: drop the leftover by hand (below), then run it again |
| `latest_key` | No backup in the bucket, or the bucket could not be listed | Check the backup job's logs and heartbeat (story 3.2) |
| `download` | The dump could not be fetched | Check the instance role and the bucket (story 3.2) |
| `create` | The throwaway database could not be created | Disk full, or the database user lost `CREATEDB` |
| `restore` | `pg_restore` failed or is missing | The dump is corrupt or from a newer major version: restore it by hand into a scratch database to read the error |
| `check` | `table` is missing or empty | See the note above about an empty production; otherwise the dump is incomplete |
| `drop` | The throwaway database could not be dropped | Drop it by hand (below) |
| `unexpected` | An error outside the steps, such as the temporary directory not being created | Read `error_kind` (a full disk, say); the throwaway database, if created, is dropped by the next run once it is 6 hours old |

A throwaway database left behind is dropped by the next run once it is 6 hours old. To drop one by hand, list them,
then drop by name:

```sh
$COMPOSE exec postgres psql -U assistant -d postgres -c "SELECT datname FROM pg_database WHERE datname LIKE 'restore_check_%'"
$COMPOSE exec postgres psql -U assistant -d postgres -c 'DROP DATABASE "restore_check_..." WITH (FORCE)'
```

## The alert: a second Healthchecks.io check

Only once production holds its first conversation: before that the check fails every Sunday (every table must hold
rows), and with the URL set it would alert every week. Then, once, in Healthchecks.io (the project that holds the
backup check of story 3.2):

1. Add a check named `restore-check`. Schedule: cron `0 5 * * 0`, time zone UTC, grace time 3 hours.
2. Leave the email integration on, so a missing Sunday ping emails Nestor.
3. Copy its ping URL into the host's `.env`:

   ```text
   HEALTHCHECK_RESTORE_URL=https://hc-ping.com/<uuid>
   ```

   The URL is a secret of sorts (anyone with it can mark the check up): it lives only in `.env`, never in the
   repository.
4. Recreate the `cron` container so it reads the value, then run the check by hand once; it logs
   `restore check passed` with `ping_sent: true`, and the check in Healthchecks.io turns green:

   ```sh
   $COMPOSE up -d --force-recreate --no-deps --no-build cron
   $COMPOSE exec cron python manage.py restore_check
   ```

With `HEALTHCHECK_RESTORE_URL` empty the check still runs and logs `ping_sent: false`.

## Restoring into the live database for real

Only when the live database is lost or damaged. Everything written since the backup is lost, so take the newest
backup there is. If it is the first time, write down the time of each step in the Notes section of
[restore-record.md](restore-record.md).

1. **Stop the writers.** Switch Clio off ([runbook](runbook.md), "Switching Clio off"), then stop `api` and `cron`
   so nothing writes while the database is replaced:

   ```sh
   $COMPOSE stop api cron
   ```

   On a new host after the old one was lost, follow the [production host runbook](runbook-production-host.md) up to
   `.env`, then start only PostgreSQL: `$COMPOSE up -d --wait postgres`.

2. **Check the dump first.** If `restore_check` has not passed on the backup you are about to use, run it now (it
   needs only `postgres`):

   ```sh
   $COMPOSE run --rm --no-deps cron python manage.py restore_check
   ```

   It must log `restore check passed`. Note `backup_key`.

3. **Empty the live database.** This deletes everything in it:

   ```sh
   $COMPOSE exec postgres dropdb -U assistant --force assistant
   $COMPOSE exec postgres createdb -U assistant --template template0 assistant
   ```

4. **Download and restore the dump** in a one-off container of the API image, which has `pg_restore` 18 and the
   instance role's access to the bucket. Replace `<backup_key>` with the key from step 2:

   ```sh
   $COMPOSE run --rm --no-deps cron sh -c '
     python manage.py shell -c "
   from pathlib import Path
   from assistant.persistence.backup_storage import backup_storage_from_settings
   backup_storage_from_settings().download(\"<backup_key>\", Path(\"/tmp/restore.dump\"))" &&
     PGPASSWORD="$POSTGRES_PASSWORD" pg_restore --no-owner --no-privileges --exit-on-error --no-password \
       --host postgres --username assistant --dbname assistant /tmp/restore.dump'
   ```

   It prints nothing on success. Any error stops it; go back to step 3 before trying again.

5. **Check it.** `count_messages` reads the restored rows (counts only, no text); its `messages` should match the
   `persistence_message` count `restore_check` logged in step 2:

   ```sh
   $COMPOSE run --rm --no-deps cron python manage.py count_messages --since 2000-01-01T00:00:00Z
   ```

6. **Start again.** The dump holds the schema of the image that ran when it was taken. If the running image is newer
   (a deploy since that backup, or a new host on the latest tag), migrate first; with the same image it changes
   nothing:

   ```sh
   $COMPOSE run --rm --no-deps api python manage.py migrate --noinput
   $COMPOSE up -d --wait --no-build
   ```

   That brings `api` and `cron` back. Switch Clio back on.

Texts already purged before the backup stay purged; texts the dump still holds are purged by the next 02:45 run if
they are older than 90 days.
