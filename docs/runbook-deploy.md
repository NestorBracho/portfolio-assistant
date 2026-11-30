# Deploying and rolling back

How a commit on `main` reaches the production host, and how to undo it ([AD-14](architecture-spine.md)). The host
itself is built as [the production host runbook](runbook-production-host.md) describes; this page covers the
one-time AWS and GitHub setup, done by hand in their consoles, and what to do when a deploy goes wrong.

This page holds no account ids, ARNs with real ids, instance ids or secrets. Where one is needed it is written as
`<account-id>`, `<region>`, `<instance-id>` and so on.

## How it works

1. **Every pull request and push** runs [Checks](../.github/workflows/checks.yml). After lint, tests, the deploy
   configuration and the secrets scan pass, the `image` job builds the image and deploys it on the runner in the
   production Compose shape (nginx, a throwaway self-signed certificate, PostgreSQL and Redis) with the same
   [deploy script](../deploy/scripts/deploy.sh) the host runs, until `/healthz` answers 200 through nginx. A pull
   request stops there: nothing is pushed.
2. **On a push to `main`**, the same job then pushes the image to GHCR as
   `ghcr.io/nestorbracho/portfolio-assistant:<sha>`, the full 40-character commit SHA and no other tag, and the
   `deploy` job calls the [Deploy workflow](../.github/workflows/deploy.yml). That job runs only when the repository
   variable `DEPLOY_ENABLED` is `true` ([section 2](#2-one-time-setup-in-github)); until then it is skipped, so `main`
   stays green while no host exists. Images are still pushed, and a deploy by hand works either way.
3. **Deploy** starts with a `gate` job, outside the `production` environment, that checks the SHA is a full SHA on
   `main` and that its image can be pulled anonymously. An automatic deploy whose SHA is no longer `main`'s head is
   skipped (the newer commit's own run deploys it), so it never undoes a newer one; a deploy by hand goes ahead for
   any SHA on `main`. A skipped deploy never reaches the `production` environment, so it doesn't appear in its
   history. The `deploy` job then runs in `production`: it exchanges GitHub's OIDC token for the deploy role's
   short-lived credentials (no AWS keys are stored anywhere), checks that the instance is online in Systems Manager,
   and sends it one `AWS-RunShellScript` command. On the host, as root in `/opt/portfolio-assistant`, that command
   fetches the repository and runs `deploy/scripts/deploy.sh` as it is at the workflow's commit, which:
   - refuses to run if another deploy holds the host's lock, or if a tracked file in the checkout was edited;
   - checks out the SHA, detached, and pulls its image;
   - checks nginx's configuration with `nginx -t` if it changed, so a configuration nginx rejects fails here;
   - runs `migrate` in a one-off container of the new image, while the running one keeps serving;
   - if anything so far failed, puts the checkout back at the commit it was at, so the host is as it was;
   - writes `API_IMAGE=<image>` to `.env`, so later manual Compose commands keep the deployed image;
   - runs `up -d --wait`, which recreates the `api` and `cron` containers (both run `API_IMAGE`, so the scheduled
     jobs and their crontab move with the code) and waits for every healthcheck;
   - recreates nginx if its configuration changed;
   - checks that the `api` and `cron` containers run the new image and that `/healthz` answers 200 through nginx.

   The workflow prints the host's output and fails unless the command ended with `Success`. Deploys never overlap:
   the workflow has one concurrency group and the host has a lock. Nothing is rolled back on its own.

## 1. One-time setup in AWS

### The OIDC provider

IAM, **Identity providers**, **Add provider**: OpenID Connect, provider URL `https://token.actions.githubusercontent.com`,
audience `sts.amazonaws.com`. One per account; skip this if it already exists.

### The deploy role

IAM, **Roles**, **Create role**, **Web identity**, the provider above, audience `sts.amazonaws.com`. Name it, for
example, `portfolio-assistant-deploy`, then replace its trust policy with this one. The `sub` names the repository and
its `production` environment: a job that names that environment gets exactly this subject, and the environment's
branch rule (section 2) lets only `main` use it.

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Effect": "Allow",
      "Principal": {
        "Federated": "arn:aws:iam::<account-id>:oidc-provider/token.actions.githubusercontent.com"
      },
      "Action": "sts:AssumeRoleWithWebIdentity",
      "Condition": {
        "StringEquals": {
          "token.actions.githubusercontent.com:aud": "sts.amazonaws.com",
          "token.actions.githubusercontent.com:sub": "repo:NestorBracho/portfolio-assistant:environment:production"
        }
      }
    }
  ]
}
```

Give it one inline policy, and nothing else. It can run the one shell document on the one instance, and read the
result; it can't open a session, change the instance or read anything else:

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "RunTheDeployOnTheInstance",
      "Effect": "Allow",
      "Action": "ssm:SendCommand",
      "Resource": [
        "arn:aws:ssm:<region>::document/AWS-RunShellScript",
        "arn:aws:ec2:<region>:<account-id>:instance/<instance-id>"
      ]
    },
    {
      "Sid": "FollowTheDeploy",
      "Effect": "Allow",
      "Action": ["ssm:GetCommandInvocation", "ssm:DescribeInstanceInformation"],
      "Resource": "*"
    }
  ]
}
```

The instance's own role keeps only `AmazonSSMManagedInstanceCore` ([host runbook](runbook-production-host.md),
section 1): it pulls the public image anonymously and needs no registry credential.

## 2. One-time setup in GitHub

In the repository, **Settings**, **Environments**, **New environment** named `production`:

- **Deployment branches and tags:** **Selected branches and tags**, with the single rule `main`.
- **Environment variables** (variables, not secrets: none of them is secret, and they stay out of the repository):

  | Variable              | Value                                       |
  |-----------------------|---------------------------------------------|
  | `AWS_DEPLOY_ROLE_ARN` | the deploy role's ARN                       |
  | `AWS_REGION`          | the instance's region, for example `<region>` |
  | `EC2_INSTANCE_ID`     | `<instance-id>`                             |

No other secret is needed: pushing to GHCR uses the workflow's own `GITHUB_TOKEN`.

Automatic deploys are off until the repository variable (**Settings**, **Secrets and variables**, **Actions**,
**Variables**, a repository variable, not an environment one) `DEPLOY_ENABLED` is set to `true`. Set it only after
the first deploy by hand works (section 3); delete it, or set it to anything else, to stop deploying on every merge.

## 3. The first deploy

1. The host is built and running as the [host runbook](runbook-production-host.md) describes, with `.env` in place.
   If the checkout was ever edited by hand, `git status` must be clean, or the deploy refuses to start.
2. Make sure `main` has an image: every push to `main` makes the `image` job push one, whether or not
   `DEPLOY_ENABLED` is set. A new GHCR package is private, and the host pulls anonymously.
3. Make the package public, once: on GitHub, the profile's **Packages**, `portfolio-assistant`, **Package settings**,
   **Change visibility**, **Public**. Check that it is linked to this repository.
4. Deploy by hand (next section) with the SHA of `main`'s head.
5. Once it works, set `DEPLOY_ENABLED` to `true` (section 2). Every later merge deploys on its own.

## 4. Deploying a SHA by hand, and rolling back

A rollback is a deploy of an earlier commit on `main` whose image exists. In GitHub: **Actions**, **Deploy**, **Run
workflow**, branch `main`, and paste the full 40-character SHA. Or from a terminal:

```bash
gh workflow run deploy.yml --ref main -f sha=<full-sha>
gh run watch
```

The SHAs of past deploys are in the **Deploy** runs and in the `production` environment's deployment history. The
workflow refuses, before reaching AWS, a SHA that is short, not on `main` or without a published image.

The deploy runs today's `deploy.sh` against the old commit's Compose files and image. Its `up` runs with
`--remove-orphans`, so a rollback to a commit from before the `cron` service stops the newer `cron` container rather
than leaving it running. The schema is not rolled back: migrations only ever move forward, which is why the next rule
matters.

Things to know:

- **Check that a dispatched rollback actually ran.** Deploys share one concurrency group, `production-deploy`, which
  holds one run in progress and at most one waiting: a newer run queued behind it replaces the waiting one, which is
  cancelled. If a deploy was in progress when you dispatched, look for your run's `deploy` job in **Actions** and
  check that it ended with success.
- **A rollback lasts until the next merge.** Any merge to `main` after it deploys `main`'s head again. To keep the
  rollback, revert the bad commit on `main` instead of merging something else on top.
- **When the newest commit's checks fail, nothing deploys**, not even the commit before it, which a newer commit had
  made no longer `main`'s head. Production stays on what it was; dispatch the last good SHA by hand if it should
  move.

## 5. The migration rule

A deploy migrates the database while the previous image is still serving, and a rollback runs an older image against
the newer schema. So **every migration must work with the image that is already running** (AD-14):

- Adding a table, or a nullable column or one with a database default, is safe in one release.
- Renaming or removing a column, or making one required, takes two releases: first a release whose code no longer
  reads it (or writes both the old and the new), then the release with the migration that drops or changes it.
- A data migration must be safe to run while the old code reads and writes the same rows.

A rollback past a release with such a migration needs the second step reverted first; otherwise deploy forward with a
fix.

## 6. Troubleshooting

The workflow's **Output on the host** and **Errors on the host** groups hold what `deploy.sh` printed. Every message
from the script starts with `deploy:`. Systems Manager returns at most 24,000 characters of each stream, so a long
output is cut; the full logs are on the host, with `$COMPOSE logs`. Skipped automatic deploys appear only in the
**Deploy** runs (as a `gate` job and a skipped `deploy` job), never in the `production` environment's history. On the
host (an SSM session, `sudo`), from `/opt/portfolio-assistant`:

```bash
COMPOSE="docker compose --env-file .env -f deploy/docker-compose.yml -f deploy/docker-compose.prod.yml"
$COMPOSE ps
$COMPOSE logs --tail 100 api
$COMPOSE logs --tail 100 cron    # the scheduled jobs (runbook, "Scheduled jobs")
grep '^API_IMAGE=' .env          # the image the last deploy that got past its migrations recorded
git log -1 --format='%H %s'       # the commit the checkout is at
```

Never print the whole `.env`, or `$COMPOSE config` without `--quiet`: both show secrets.

| The deploy failed with                       | Meaning, and what to do                                                                 |
|----------------------------------------------|----------------------------------------------------------------------------------------|
| `is not published, or the package is not public` | The `image` job didn't push it, or the package is private (section 3)              |
| `the instance is not online in Systems Manager` | The instance is stopped, or its SSM agent or role is broken ([host runbook](runbook-production-host.md), section 2) |
| `another deploy is running on this host`     | A deploy is in progress, or one died holding the lock; the lock is released when its process ends. Wait and run it again |
| `the checkout has edited tracked files`      | Someone edited a tracked file on the host. Put the change in a commit, then `git checkout -- <file>` on the host, and deploy again |
| a failed `migrate`                           | The checkout is put back at the commit it was at, the old image is still serving and `.env` was not touched. Fix the migration and merge again |
| a failed `nginx -t`                          | The new nginx configuration was rejected before migrating; the checkout is put back and nothing else changed. Fix `deploy/nginx/api.conf` and merge again |
| `could not read the command's status`        | The deploy role can't read the command (its permission policy, section 1). The command may still be running on the host: check there before deploying again |
| `answered 502` or the `up` step timing out   | The new image doesn't become healthy. `.env` already names it, so restarts keep it: roll back (section 4) to the previous SHA, then look at the api's logs |
| `the api container runs ..., not ...`        | Something else started the `api` container. Run the deploy again                    |
| `the cron container runs ..., not ...`       | The `cron` container wasn't recreated with the new image, or something else started it. `.env` already names the new image: run the deploy again. If it fails the same way, look at `$COMPOSE ps cron` and `$COMPOSE logs --tail 100 cron` |
| `no cron container is running`               | The `cron` service didn't start, or exited. Look at `$COMPOSE logs --tail 100 cron`, then run the deploy again |

The command gives up after 20 minutes and the workflow after 30.
