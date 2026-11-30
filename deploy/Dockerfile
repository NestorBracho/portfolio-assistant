# The one image for the API and the cron service (AD-13). Secrets come from the environment at run time,
# never from the image (AD-14); .dockerignore keeps .env out of the build context.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

# The home directory holds gunicorn's control socket (~/.gunicorn)
RUN useradd --system --create-home --uid 10001 assistant

# supercronic runs the scheduled jobs of deploy/crontab in the cron service. Pinned, and checked against the SHA1 its
# release publishes for each architecture (it publishes no other sum) before it is installed: a mismatch, or an
# architecture without a pinned sum, fails the build. TARGETARCH is set by BuildKit
ARG TARGETARCH
ARG SUPERCRONIC_VERSION=0.2.51
ADD https://github.com/aptible/supercronic/releases/download/v${SUPERCRONIC_VERSION}/supercronic-linux-${TARGETARCH} /tmp/supercronic
RUN case "${TARGETARCH}" in \
        amd64) sha1=1692066e350a88ff4d7d6474fe3c7a6c41ec5e89 ;; \
        arm64) sha1=9d4c2000493215a1898502b2fc2dada3e8ea8c7a ;; \
        *) echo "no supercronic checksum pinned for architecture '${TARGETARCH}'" >&2; exit 1 ;; \
    esac \
    && echo "${sha1}  /tmp/supercronic" | sha1sum -c - \
    && install -m 0755 /tmp/supercronic /usr/local/bin/supercronic \
    && rm /tmp/supercronic

# pg_dump for the nightly backup (story 3.2): postgresql-client 18, the server's major version, from the PostgreSQL
# project's apt repository (PGDG). postgresql-common's own script adds the repository with the signing key it ships,
# so nothing is fetched unchecked. The cron service shares this image, so no container needs the Docker socket
RUN apt-get update \
    && apt-get install -y --no-install-recommends postgresql-common \
    && /usr/share/postgresql-common/pgdg/apt.postgresql.org.sh -y \
    && apt-get install -y --no-install-recommends postgresql-client-18 \
    && rm -rf /var/lib/apt/lists/* \
    && { pg_dump --version | grep -q ' 18\.' \
        || { echo "pg_dump is not major version 18, the server's: $(pg_dump --version)" >&2; exit 1; }; }

COPY requirements.txt .
RUN pip install -r requirements.txt

COPY . .

# A crontab supercronic can't parse fails the build, not the night's jobs
RUN supercronic -test deploy/crontab

USER assistant

EXPOSE 8000

# Synchronous views under gthread workers; the 75 s timeout sits below Cloudflare's 125 s (AD-12).
# deploy/gunicorn.conf.py only sets the logging (JSON, no access log) and a startup line with these values
CMD ["gunicorn", "config.wsgi", "--config", "deploy/gunicorn.conf.py", "--worker-class", "gthread", "--workers", "2", "--threads", "4", "--timeout", "75", "--bind", "0.0.0.0:8000"]
