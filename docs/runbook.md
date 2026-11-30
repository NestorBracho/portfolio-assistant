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
