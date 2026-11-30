# The first production restore: record

Story 3.3 (FR8). Filled in by Nestor after the first `restore_check` that passes in production, following
[the restore runbook](runbook-restore.md). FR8 is done when this record shows a passed restore. It holds dates,
outcomes, counts and the lines the command prints: never a visitor's text, an id, an IP address, a bucket name, an
account id or a secret. Times are UTC.

| | |
| --- | --- |
| Run on | _YYYY-MM-DD, HH:MM UTC_ |
| Run by | _Nestor, by hand / the Sunday cron run_ |
| Deployed commit or image tag | _sha_ |
| Backup key restored | _backups/…_ (the key only, never the bucket) |
| Backup taken on | _YYYY-MM-DD, HH:MM UTC_ |

## Outcome

| Check | Expected | Outcome |
| --- | --- | --- |
| Exit status | 0 | |
| `django_migrations` rows | more than 0 | |
| `persistence_conversation` rows | more than 0 | |
| `persistence_message` rows | more than 0 | |
| Throwaway database dropped (`throwaway_dropped`) | `true`, and no `restore_check_…` database left | |
| Ping sent (`ping_sent`) | `true`, and the `restore-check` check in Healthchecks.io turned green | |
| Duration (`duration_ms`) | | |

**Result:** _PASSED / FAILED_

## The command's line

Paste the one JSON line `restore check passed` (or `restore check failed`) as printed. It holds no text and no id;
if it ever does, leave it out and note it as a bug.

```text

```

## Notes

_Anything that went differently from the runbook, and what was changed because of it._
