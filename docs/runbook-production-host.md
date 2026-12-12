# The production host

How the EC2 instance behind `clio.nestorbracho.com` is built and kept, by hand, in the AWS and Cloudflare consoles
([ADR 3](adr/0003-ec2-with-docker-compose.md), [ADR 5](adr/0005-the-api-behind-cloudflare-on-a-subdomain.md)).
This page covers the host; deploying new versions to it, and rolling them back, is in
[the deploy runbook](runbook-deploy.md).

The shape of it: visitors reach Cloudflare over HTTPS; Cloudflare reaches the instance on port 443, the only open
port, and only from its own published ranges; nginx on the instance terminates that connection with a Cloudflare
origin certificate and passes the request to gunicorn in the `api` container. The `api` is also published on
`127.0.0.1:8000`, for the admin's tunnel: the security group, with no inbound rule on 8000, is what keeps it private,
and the loopback bind and Django's localhost-only admin are extra layers. Nobody logs in over SSH: shell access, and
that tunnel, go through AWS Systems Manager.

This page holds no ids, addresses or secrets. Where a command needs one, it is written as `<instance-id>`,
`<security-group-id>` and so on; the values live in the AWS console and in my password manager.

## 1. Build the instance

1. **IAM role.** Create a role for EC2 with the managed policy `AmazonSSMManagedInstanceCore` and nothing else.
2. **Security group.** Create one with **no inbound rules** and the default outbound rule. Section 3 fills it with
   Cloudflare's ranges on 443. Never add port 22, or 443 from `0.0.0.0/0`.
3. **Instance.** Launch Amazon Linux 2023 (it ships the SSM agent), arm64 or x86_64, with:
   - the role above as its instance profile, the security group above, and **no key pair**;
   - a gp3 root volume of 20 GB or more (images, PostgreSQL data and the rotated logs);
   - IMDSv2 required (the console default).
4. **Elastic IP.** Allocate one and associate it with the instance, so the DNS record survives a stop and start.
5. **Docker.** In an SSM session (section 2):

   ```bash
   sudo dnf install -y docker git
   sudo systemctl enable --now docker
   sudo mkdir -p /usr/local/lib/docker/cli-plugins
   # Docker Compose v2.24.4 or later is needed for the !override tag in deploy/docker-compose.prod.yml. Pick the current
   # release from https://github.com/docker/compose/releases. The binary is checked against the release's own
   # checksum file before it is installed
   base="https://github.com/docker/compose/releases/download/<version>"
   asset="docker-compose-linux-$(uname -m)"
   cd "$(mktemp -d)"
   curl -fsSLO "$base/$asset"
   curl -fsSLO "$base/$asset.sha256"
   sha256sum -c "$asset.sha256"
   sudo install -m 755 "$asset" /usr/local/lib/docker/cli-plugins/docker-compose
   docker compose version
   ```

6. **The repository.** The Compose files and the nginx configuration come from a checkout:

   ```bash
   sudo git clone https://github.com/NestorBracho/portfolio-assistant.git /opt/portfolio-assistant
   ```

## 2. Get a shell (SSM)

From the console: EC2, the instance, **Connect**, **Session Manager**. From a terminal with the AWS CLI and the
Session Manager plugin:

```bash
aws ssm start-session --target <instance-id>
```

Sessions start as `ssm-user`; use `sudo` for Docker and for anything under `/opt` and `/etc/ssl`.

## 3. The security group follows Cloudflare

[`deploy/scripts/cloudflare-ips-sg.sh`](../deploy/scripts/cloudflare-ips-sg.sh) compares the group's inbound TCP 443
rules with [Cloudflare's published ranges](https://www.cloudflare.com/ips/). Run it from a machine with AWS
credentials for that account, not from the instance (its role can't change security groups, on purpose):

```bash
bash deploy/scripts/cloudflare-ips-sg.sh <security-group-id>           # dry run: prints what differs
bash deploy/scripts/cloudflare-ips-sg.sh <security-group-id> --apply   # authorizes missing, revokes stale
```

Run it once with `--apply` when building the host, then monthly or whenever Cloudflare announces a change to its
ranges. Stale means a TCP 443 rule (exactly 443 to 443) from a range Cloudflare doesn't publish, so a stray
`0.0.0.0/0` on 443 is removed too. Rules that open 443 more broadly, such as all traffic or a port range like
0-65535, are listed as `broad` and counted as differences, but the script never revokes them: remove those by hand
in the console, then run it again until it reports that the group matches.

## 4. The origin certificate

Cloudflare reaches nginx with **Full (strict)**, so nginx needs a certificate Cloudflare trusts. The private key is
generated on the instance and never leaves it (ADR 5):

```bash
sudo mkdir -p /etc/ssl/cloudflare-origin
sudo chmod 755 /etc/ssl/cloudflare-origin     # owned by root; nginx's master process runs as root
cd /etc/ssl/cloudflare-origin
sudo openssl req -new -newkey rsa:2048 -nodes -keyout origin.key -out origin.csr -subj "/CN=clio.nestorbracho.com"
sudo chmod 600 origin.key
sudo cat origin.csr
```

In Cloudflare: the zone, **SSL/TLS**, **Origin Server**, **Create Certificate**, **Use my private key and CSR**.
Paste the CSR, list the hostname `clio.nestorbracho.com` only, pick the validity (15 years is the longest), and
create it. Save the certificate it shows, PEM format, and delete the CSR:

```bash
sudo tee /etc/ssl/cloudflare-origin/origin.pem > /dev/null   # paste the certificate, then Ctrl-D
sudo chmod 644 /etc/ssl/cloudflare-origin/origin.pem
sudo rm /etc/ssl/cloudflare-origin/origin.csr
```

nginx reads both files from this directory, read-only, as `deploy/docker-compose.prod.yml` mounts it.

To replace it, repeat the steps, then check and restart nginx (section 7).

## 5. Cloudflare

In the `nestorbracho.com` zone:

- **DNS:** an `A` record `clio` pointing at the Elastic IP, **Proxied** (orange cloud). No `AAAA` record unless the
  instance gets IPv6.
- **SSL/TLS, Overview:** **Full (strict)**. This setting is zone-wide; the main site already runs with it.
- **SSL/TLS, Edge Certificates:** **Always Use HTTPS** on, so visitors on HTTP are redirected before reaching the
  instance. nginx listens only on 443 and Django doesn't redirect.
- **Caching:** nothing to configure. Every API response carries `Cache-Control: no-store`, which Cloudflare
  respects.

## 6. The `.env` file

The settings live in `/opt/portfolio-assistant/.env`, owned by root with mode 600, never in the repository. Compose
reads it twice: whole into the `api` container, and through `--env-file` to fill `POSTGRES_PASSWORD` and
`API_IMAGE`.

To recreate it, copy [`.env.example`](../.env.example) and fill in the values from the password manager:

```bash
cd /opt/portfolio-assistant
sudo cp .env.example .env
sudo chmod 600 .env
sudo vi .env
```

The production values that differ from the example:

| Variable               | Production value                                                       |
|------------------------|------------------------------------------------------------------------|
| `DJANGO_SECRET_KEY`    | its own, generated as the example says, never reused from development  |
| `DJANGO_DEBUG`         | `False`                                                                |
| `ALLOWED_HOSTS`        | `clio.nestorbracho.com`, alone (the healthcheck sends the first entry)  |
| `CORS_ALLOWED_ORIGINS` | `https://nestorbracho.com` (`www` redirects to it)                     |
| `POSTGRES_PASSWORD`    | its own; changing it later needs the password changed in PostgreSQL too |
| `ANTHROPIC_API_KEY`    | the production key                                                     |
| `VOYAGE_API_KEY`       | the production Voyage AI key: every deploy embeds `knowledge/` with it and fails without it ([deploy runbook](runbook-deploy.md#the-first-deploy-of-phase-2-the-knowledge-index)) |
| `API_IMAGE`            | written by every deploy ([deploy runbook](runbook-deploy.md)); unset, Compose builds from the checkout |
| `ADMIN_ENABLED`        | `True`, from phase 4: it stays on, reached only through the SSM tunnel ([runbook](runbook.md#the-admin-in-production)) |
| `CONFIDENTIAL_TERMS`   | the client names Clio must never say, `;`-separated, from the password manager (the same list as the workflow's secret); never in the repository, a log or a report |
| `REQUIRE_CONFIDENTIAL_TERMS` | `true`, from phase 5: the settings refuse to load with an empty `CONFIDENTIAL_TERMS`, and the deploy script refuses to deploy before it changes anything |

`DATABASE_URL` and `REDIS_URL` are overridden by Compose and can stay as in the example. With `DJANGO_DEBUG=False`
the Django admin is mounted only when `ADMIN_ENABLED=True`, which stays on from phase 4 so Nestor can review leads,
and even then nginx refuses `/admin` and `/static` with a 404: the admin is reached only through an SSM tunnel to the
api's loopback port, as the [runbook](runbook.md#the-admin-in-production) describes. Leave `ALLOWED_HOSTS` as `clio.nestorbracho.com` alone:
`ADMIN_ENABLED` adds `localhost` and `127.0.0.1` after it.

From phase 5 the output guardrail withholds any answer that names one of `CONFIDENTIAL_TERMS` (AD-46), so the list
must be complete on the instance: a term missing here is a name Clio could say. After editing the list, recreate the
api container as the [runbook](runbook.md#switching-clio-off) does for the kill switch, so it reads the new value.

## 7. Start, verify, restart

All from `/opt/portfolio-assistant`, as root. The database is migrated before nginx starts serving:

```bash
COMPOSE="docker compose --env-file .env -f deploy/docker-compose.yml -f deploy/docker-compose.prod.yml"
$COMPOSE config --quiet                     # the files and .env are valid
$COMPOSE build api                          # without API_IMAGE: build the image from the checkout
$COMPOSE pull api                           # or, with API_IMAGE set: pull that image instead (never build it)
$COMPOSE run --rm api python manage.py migrate
$COMPOSE up -d --wait                       # start, wait for every healthcheck; no --build
$COMPOSE exec api python manage.py check --deploy --fail-level WARNING
$COMPOSE ps                                 # api healthy (127.0.0.1:8000 only), nginx up and the only public port (443)
```

Run either `build` or `pull`, not both. Once deploys run, `deploy/scripts/deploy.sh` does the `API_IMAGE` path on
every merge to `main`: check out the commit, pull its image, migrate, record the image in `.env`, start and verify
([deploy runbook](runbook-deploy.md)). By hand, use `up` without `--build`, so the deployed image keeps running.

The `api` healthcheck calls `GET /healthz` inside the container, so healthy means Django answers and reaches
PostgreSQL. From a laptop, through Cloudflare:

```bash
curl -si https://clio.nestorbracho.com/healthz        # 200, {"status":"ok"}, one Cache-Control: no-store, HSTS
curl -si --max-time 10 https://<elastic-ip>/healthz -k   # times out: the security group drops it
curl -si https://clio.nestorbracho.com/admin/          # 404 from nginx, whether the admin is enabled or not
```

After editing `.env`, `$COMPOSE up -d --wait` recreates the services whose configuration changed. For a new
certificate, check nginx's configuration before restarting it, so a mistake doesn't take it down:

```bash
$COMPOSE exec nginx nginx -t && $COMPOSE restart nginx
```

`deploy/nginx/api.conf` is mounted as a single file, which a checkout replaces rather than edits, so a changed
configuration is checked in a new container and then nginx is recreated (a deploy does this on its own):
`$COMPOSE run --rm --no-deps nginx nginx -t && $COMPOSE up -d --force-recreate --wait nginx`.
Stopping everything: `$COMPOSE down` (the database volume is kept; never add `-v`).

## 8. Logs

Every service logs to Docker's `json-file` driver, rotated at 10 MB with 3 files each, so logs can't fill the disk.

```bash
$COMPOSE logs --tail 100 -f api     # Django's JSON access lines, one per request
$COMPOSE logs --tail 100 -f nginx   # nginx's JSON access lines, then warnings and errors
```

Neither access log holds an IP address, user agent or query string. nginx's error lines name the connecting
address, which is always a Cloudflare edge, never the visitor.

## 9. Keeping it patched

- **The host:** `sudo dnf upgrade --refresh` monthly, in an SSM session, then reboot if the kernel changed. Or
  install `dnf-automatic` and enable `dnf-automatic.timer` with `upgrade_type = security`, so security updates
  apply on their own.
- **The images:** nginx, PostgreSQL and Redis are pinned in the Compose files. When the pins change in the
  repository, the next deploy checks out the new files and `up` pulls and starts the new images. The checkout is
  detached at the deployed commit, so never `git pull` on the host, and never edit tracked files there: a deploy
  refuses to run over them.
- **Old images:** every deploy leaves the previous SHA-tagged image on the disk. Monthly, remove those older than
  30 days: `sudo docker image prune -a --filter "until=720h"`. The deployed image is in use, so it stays; a rollback
  to a removed one pulls it again.

## 10. Later

The instance, its role, security group, Elastic IP and the Cloudflare records are set up by hand for now. Once
they settle, they are worth describing in Terraform, so the host can be rebuilt from the repository; that would be
recorded in an ADR of its own.
