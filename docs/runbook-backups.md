# Backups

Every night at 03:15 UTC the `cron` service runs `python manage.py backup` (FR8, AD-13): `pg_dump` writes the whole
database in PostgreSQL's custom format, the dump goes to an S3 bucket as `backups/<UTC time>.dump` (for example
`backups/2026-11-30T031500Z.dump`), and only then the command pings a [Healthchecks.io](https://healthchecks.io)
check. A night without a ping, because the backup failed or never ran, makes Healthchecks.io email me.

- **Where:** one S3 bucket, encrypted at rest (SSE-S3), all public access blocked, plain-HTTP requests denied,
  versioning off. Its name is generated; it lives in `.env` as `BACKUP_BUCKET`.
- **How long:** every object expires 14 days after it was written, so no copy of a visitor's text outlives 104 days
  (90 in the database, AD-9, plus 14 in a backup), as the privacy notice says.
- **Who:** the EC2 instance's IAM role, through the instance metadata service. It may write and read objects under
  `backups/` and list that prefix, nothing else, and it can never delete: expiry is the bucket's job. No AWS key is
  ever put in `.env` or the image.
- **How:** [`deploy/backup-bucket.yml`](../deploy/backup-bucket.yml), a CloudFormation template, creates the bucket,
  its policy and the role's policy. `pg_dump` 18 is installed in the API image, which the `cron` service shares.

This page holds no ids, addresses or secrets. Where a command needs one, it is written as `<role-name>`,
`<bucket>` and so on; the values live in the AWS console and in my password manager. Restoring a backup is
story 3.3.

## 1. Create the bucket and the role's access (once)

From a machine with AWS credentials for the account (not from the instance: its role can't create stacks), in the
region of the instance:

```bash
aws cloudformation deploy \
  --stack-name portfolio-assistant-backups \
  --template-file deploy/backup-bucket.yml \
  --parameter-overrides InstanceRoleName=<role-name> \
  --capabilities CAPABILITY_IAM
aws cloudformation describe-stacks --stack-name portfolio-assistant-backups \
  --query 'Stacks[0].Outputs' --output table
```

`<role-name>` is the name of the instance's role (section 1 of the [host runbook](runbook-production-host.md)),
not its ARN. The outputs are `BucketName` and `Region`, for `.env` (section 3). The console works too:
CloudFormation, **Create stack**, **With new resources**, upload the template, fill in `InstanceRoleName`, and
acknowledge that it creates IAM resources.

The stack adds an inline policy, `portfolio-assistant-backups`, to the role; the role keeps
`AmazonSSMManagedInstanceCore`. Deleting the stack keeps the bucket, its policy and the role's policy (all are
`Retain`), so it never deletes a backup or stops the nightly one; remove them by hand if that is really meant.

### The instance metadata hop limit

boto3 in the container reaches the role's credentials through IMDSv2, one network hop further than a process on the
host. The instance needs a PUT response hop limit of 2 (Amazon Linux 2023's default); with 1, every backup fails at
the `upload` stage with `NoCredentialsError`. Check it, and set it if needed:

```bash
aws ec2 describe-instances --instance-ids <instance-id> \
  --query 'Reservations[0].Instances[0].MetadataOptions'
aws ec2 modify-instance-metadata-options --instance-id <instance-id> \
  --http-tokens required --http-put-response-hop-limit 2
```

## 2. Create the Healthchecks.io check (once)

In Healthchecks.io (the free plan), in the project for this API:

1. **Add Check**, named `portfolio-assistant backup`.
2. Schedule: **Cron**, expression `15 3 * * *`, time zone `UTC`, grace time **2 hours** (a dump is killed after
   one hour, and the upload follows it).
3. Integrations: **Email**, to my address (the account's own email integration is enough).
4. Copy the check's **ping URL** (`https://hc-ping.com/<uuid>`). It goes into `.env` and the password manager only:
   anyone holding it can ping the check and hide a missing backup, so it is never logged, committed or pasted.

## 3. The settings

In `/opt/portfolio-assistant/.env` on the host (section 6 of the [host runbook](runbook-production-host.md)):

| Variable                 | Value                                       |
|--------------------------|---------------------------------------------|
| `BACKUP_BUCKET`          | the stack's `BucketName` output             |
| `AWS_REGION`             | the stack's `Region` output                 |
| `HEALTHCHECK_BACKUP_URL` | the check's ping URL                        |

Never add `AWS_ACCESS_KEY_ID` or `AWS_SECRET_ACCESS_KEY`: boto3 would use them before the role. With
`BACKUP_BUCKET` or `AWS_REGION` empty, every backup fails at the `config` stage, on purpose, so an unconfigured host
raises the alert. With `HEALTHCHECK_BACKUP_URL` empty, backups run and nothing is pinged.

The `cron` container reads `.env` when it is created, so recreate it after editing (on the host, as root, in
`/opt/portfolio-assistant`):

```bash
COMPOSE="docker compose --env-file .env -f deploy/docker-compose.yml -f deploy/docker-compose.prod.yml"
$COMPOSE up -d --wait --force-recreate --no-deps --no-build cron
```

## 4. Check it

Run one backup by hand in the running `cron` container (`$COMPOSE` as in section 3), then look for its line, its
object and its ping:

```bash
$COMPOSE exec cron python manage.py backup
$COMPOSE logs --tail 20 cron
```

A good run logs one JSON line, `"message": "backup uploaded"`, with `key`, `bytes` (the dump's size) and `seconds`;
the check in Healthchecks.io turns green with a new ping. From a machine with AWS credentials:
`aws s3 ls s3://<bucket>/backups/`. A run by hand is safe at any time: it only adds one more dump, which expires
like the others.

## 5. When the alert comes

Healthchecks.io emails when a night's ping is missing. Read the night's lines of the `cron` service (the
`backup` job's line and supercronic's own `error running command` line):

```bash
$COMPOSE logs --since 24h cron | grep -E 'backup|error running command'
```

A failed run logs one line, `"message": "backup failed"`, with `stage` and `error_kind` (the error's class, never
its message), and exits with status 1:

| `stage`  | What failed                                                         | What to do |
|----------|---------------------------------------------------------------------|------------|
| `config` | `BACKUP_BUCKET` or `AWS_REGION` is empty                            | Fill them in (section 3) and recreate `cron` |
| `dump`   | `pg_dump` exited with `exit_status`, ran over an hour (`TimeoutExpired`), or is missing (`FileNotFoundError`) | Run pg_dump by hand, below, to read its message |
| `upload` | S3 refused or couldn't be reached; `error_kind` is boto3's (`NoCredentialsError`, `ClientError`, `S3UploadFailedError`, ...) | Check the role's policy (section 1), the hop limit, the bucket name and region |

The command discards pg_dump's own messages (they are not JSON). To read them, run the same dump by hand in the
`cron` container, writing nowhere:

```bash
$COMPOSE exec cron sh -c 'PGPASSWORD="$POSTGRES_PASSWORD" pg_dump --format=custom --no-owner --no-privileges --no-password \
  --host=postgres --username=assistant --dbname=assistant --file=/dev/null'
```

No line at all for the night means the job never ran: check that the `cron` container is up (`$COMPOSE ps`). A
`"message": "heartbeat not sent"` line means the backup reached S3 but the ping did not reach Healthchecks.io (its
`error_kind` says why); the next good night clears the alert. Once the cause is fixed, run a backup by hand
(section 4) so the check is green again.
