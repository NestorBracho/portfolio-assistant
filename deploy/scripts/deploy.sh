#!/usr/bin/env bash
# Deploys one published image of the API, by commit SHA (AD-14, story 2.5). From the repository root:
#
#   bash deploy/scripts/deploy.sh <image> <sha>
#
# <sha> is the full 40-character commit and <image> its tag, <registry>/<owner>/<repo>:<sha>. In order:
#   1. refuses a malformed argument, an empty CONFIDENTIAL_TERMS in .env while REQUIRE_CONFIDENTIAL_TERMS is on, a
#      deploy already running on this host, and a checkout with edited tracked files, all before changing anything;
#   2. moves the checkout to <sha>, detached, so the Compose files and nginx's configuration match the image;
#   3. pulls the image if it is not on the host yet;
#   4. checks nginx's configuration with nginx -t, if it differs from what the running nginx reads;
#   5. runs the migrations in a one-off container of the new image, while the running api keeps serving the old one;
#  5b. runs ingest_knowledge in a one-off container of the new image, so the pgvector index matches the knowledge/ of
#      <sha> and the blog's RSS feeds (FR17, ADR 8); a feed that fails keeps its posts and never fails this step. It
#      writes in one transaction, so the running api keeps the previous index until it commits, and a failure leaves
#      that index as it was. A commit from before story 5.2 (no assistant/persistence/ingestion.py,
#      so its image has no real ingestion and its code ignores the index) skips this step and leaves the index as it is,
#      so a rollback to phase 1 still works;
#   6. writes API_IMAGE=<image> to .env, so later manual Compose commands (the kill switch) keep this image;
#   7. starts what changed (the api and cron services, whose image is <image>) and waits for every healthcheck,
#      removing services the checkout's Compose files no longer define (a rollback to before cron stops it), then
#      recreates nginx if its configuration changed;
#   8. checks that the api and cron containers run <image> and that /healthz answers 200 through nginx.
# Any failure stops the script with a non-zero status. A failure before step 6 (a pull, the Compose files, nginx -t,
# a migration, the ingestion) puts the checkout back at the commit it was at, so the host is as it was: the old image
# serving, .env untouched. Like a migration, a successful ingestion is not undone. From step 6 on nothing is undone: a
# rollback is a deploy of an earlier SHA (docs/runbook-deploy.md).
#
# DEPLOY_INGESTION chooses step 5b: unset or empty, the real ingestion (it needs VOYAGE_API_KEY in .env); 'dry-run',
# ingest_knowledge --dry-run, which reads the files and the blog's feeds and writes nothing. Only CI's smoke deploy
# sets it, having no key; any other value is refused before anything changes.
#
# GitHub Actions runs this script through AWS Systems Manager on the host, and in CI's smoke test, where the
# checkout is already at <sha> and the image already loaded, so steps 2 and 3 do nothing. It never prints .env or an
# expanded Compose configuration, which hold secrets. Needs bash, git, flock, curl and Docker Compose v2.24.4 or later (for !override).
set -euo pipefail

usage() {
    echo "usage: $0 <image> <sha>" >&2
    exit 2
}

fail() {
    echo "deploy: $*" >&2
    exit 1
}

log() {
    echo "deploy: $*"
}

[ "$#" -eq 2 ] || usage
image="$1"
sha="$2"

# The only values that reach a command line, so both are checked before anything runs
[[ "$sha" =~ ^[0-9a-f]{40}$ ]] || fail "the SHA must be 40 lowercase hex characters"
[[ "$image" =~ ^[a-z0-9][a-z0-9._/-]*:[0-9a-f]{40}$ ]] || fail "the image must be <registry>/<name>:<sha>"
[ "${image##*:}" = "$sha" ] || fail "the image tag must be the SHA being deployed"

# The deploy never skips the real ingestion silently: an unknown value is a mistake, not a way to turn it off
ingestion="${DEPLOY_INGESTION:-}"
case "$ingestion" in
    '' | dry-run) ;;
    *) fail "DEPLOY_INGESTION must be unset or 'dry-run'" ;;
esac

[ -f deploy/docker-compose.prod.yml ] || fail "run this from the repository root"
[ -f .env ] || fail "no .env in the repository root (docs/runbook-production-host.md, section 6)"

# The confidential terms (FR101, AD-11, AD-46): with REQUIRE_CONFIDENTIAL_TERMS on, as in production's .env, an empty
# CONFIDENTIAL_TERMS would start an API whose output guardrail withholds nothing. Checked before anything changes, and
# again by the settings when the new image migrates; neither value is ever printed
env_value() {
    # The last assignment wins, as in Compose, `export` allowed before the name; an unquoted value ends at a ` #`
    # comment, as Compose reads it
    sed -n "s/^[[:space:]]*\(export[[:space:]]\{1,\}\)\{0,1\}$1[[:space:]]*=//p" .env | tail -n 1 |
        sed -e 's/^[[:space:]]*//' -e "/^[\"']/!s/^#.*$//" -e "/^[\"']/!s/[[:space:]]#.*$//"
}
require="$(env_value REQUIRE_CONFIDENTIAL_TERMS | tr -d "\"' \t\r" | tr '[:upper:]' '[:lower:]')"
case "$require" in
    true | on | ok | y | yes | 1)
        terms="$(env_value CONFIDENTIAL_TERMS | tr -d "\"'; \t\r")"
        [ -n "$terms" ] || fail "REQUIRE_CONFIDENTIAL_TERMS is on and CONFIDENTIAL_TERMS is empty in .env; nothing changed"
        unset terms
        log "the confidential terms are set"
        ;;
esac

# One deploy at a time on this host; the workflow's concurrency group is the other half
git_dir="$(git rev-parse --git-dir)"
exec 9>"$git_dir/deploy.lock"
flock --nonblock 9 || fail "another deploy is running on this host"

# Hand edits on the host would be overwritten by the checkout, or would deploy something no commit holds
if [ -n "$(git status --porcelain --untracked-files=no)" ]; then
    git status --short --untracked-files=no >&2
    fail "the checkout has edited tracked files; nothing changed"
fi

compose() {
    API_IMAGE="$image" docker compose --env-file .env -f deploy/docker-compose.yml -f deploy/docker-compose.prod.yml "$@"
}

# Until .env names the new image, a failure puts the checkout back where it was, to match the running containers
previous="$(git rev-parse HEAD)"
settled=false
env_tmp=''
on_exit() {
    local status=$?
    [ -z "$env_tmp" ] || rm -f "$env_tmp"
    if [ "$status" -ne 0 ] && [ "$settled" = false ] && [ "$(git rev-parse HEAD)" != "$previous" ]; then
        echo "deploy: failed; putting the checkout back at $previous" >&2
        git checkout --quiet --detach "$previous" || echo "deploy: could not put the checkout back" >&2
    fi
}
trap on_exit EXIT

# --- The checkout ---

if [ "$(git rev-parse HEAD)" != "$sha" ]; then
    log "checking out $sha"
    git fetch --quiet --no-tags origin
    git cat-file -e "$sha^{commit}" 2>/dev/null || fail "commit $sha is not in origin"
    git checkout --quiet --detach "$sha"
fi
compose config --quiet

# --- The image ---

if ! docker image inspect "$image" >/dev/null 2>&1; then
    log "pulling $image"
    docker pull --quiet "$image"
fi

# nginx's configuration is a single-file bind mount, which a checkout replaces rather than edits: the running nginx
# still reads the old file. When the checkout's differs (or nginx isn't running), check it before anything else moves
nginx_differs() {
    ! compose exec -T nginx cat /etc/nginx/conf.d/default.conf | cmp -s - deploy/nginx/api.conf
}
if nginx_differs; then
    log "checking nginx's configuration"
    compose run --rm --no-deps nginx nginx -t
fi

# --- Migrations, before the new image serves (every migration works with the image already running) ---

log "migrating"
compose run --rm api python manage.py migrate --noinput

# --- One input classifier call, so the first visitor does not pay for a cold schema (story 17.3, AD-45). It never
# stops the deploy: a classifier that is down only lets questions pass unjudged. A commit from before story 17.3 has
# no classifier to warm ---

if [ -f evals/management/commands/warm_guardrail.py ]; then
    log "warming up the input classifier"
    compose run --rm --no-deps api python manage.py warm_guardrail \
        || log "the input classifier's warm-up failed; the deploy goes on"
fi

# --- The index, from the new image's knowledge/ (FR17); the running api keeps the previous one until it commits ---

if [ ! -f assistant/persistence/ingestion.py ]; then
    log "commit $sha predates the ingestion (story 5.2): the index is left as it is"
elif [ "$ingestion" = dry-run ]; then
    log "listing knowledge/ only (DEPLOY_INGESTION=dry-run): nothing is embedded"
    compose run --rm api python manage.py ingest_knowledge --dry-run || fail "the ingestion's dry run failed"
else
    log "ingesting knowledge/"
    compose run --rm api python manage.py ingest_knowledge || fail "the ingestion failed; the index is as it was"
fi

# --- .env names the image being deployed, from now on ---

# The copy holds secrets, so it lives in the git directory, never in the checkout; same filesystem, so mv is atomic
env_tmp="$(mktemp "$git_dir/env.deploy.XXXXXX")"
chmod 600 "$env_tmp"
{ grep -v '^API_IMAGE=' .env || true; } >"$env_tmp"
echo "API_IMAGE=$image" >>"$env_tmp"
mv "$env_tmp" .env
env_tmp=''
settled=true
log ".env now names $image"

# --- Start ---

log "starting"
compose up -d --wait --wait-timeout 180 --no-build --remove-orphans

# nginx still reads the old configuration when it changed: recreate it (nginx -t accepted it above)
if nginx_differs; then
    log "nginx's configuration changed: recreating nginx"
    compose up -d --wait --wait-timeout 60 --no-build --no-deps --force-recreate nginx
fi

# --- Verify ---

# The api and the cron service both run the one image (AD-13, AD-14); up recreated each whose image changed. A
# rollback to a commit from before the cron service (story 3.1) has no cron to check
expected="$(docker image inspect --format '{{.Id}}' "$image")"
defined="$(compose config --services)"
services=api
if grep -qx cron <<<"$defined"; then
    services='api cron'
fi
for service in $services; do
    container="$(compose ps --quiet "$service")"
    [ -n "$container" ] || fail "no $service container is running"
    running="$(docker inspect --format '{{.Image}}' "$container")"
    [ "$running" = "$expected" ] || fail "the $service container runs $running, not $image"
done

# Through nginx, with the name Cloudflare sends; -k because the origin certificate is not publicly trusted
host='clio.nestorbracho.com'
status=''
for _ in 1 2 3 4 5 6 7 8 9 10; do
    status="$(curl --silent --insecure --max-time 10 --output /dev/null --write-out '%{http_code}' \
        --resolve "$host:443:127.0.0.1" "https://$host/healthz" || true)"
    [ "$status" = 200 ] && break
    sleep 3
done
[ "$status" = 200 ] || fail "/healthz through nginx answered ${status:-nothing}, not 200"

log "deployed $image"
