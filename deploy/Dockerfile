# The one image for the API (and, later, the cron service). Secrets come from the environment at run time,
# never from the image (AD-14); .dockerignore keeps .env out of the build context.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

# The home directory holds gunicorn's control socket (~/.gunicorn)
RUN useradd --system --create-home --uid 10001 assistant

COPY requirements.txt .
RUN pip install -r requirements.txt

COPY . .

USER assistant

EXPOSE 8000

# Synchronous views under gthread workers; the 75 s timeout sits below Cloudflare's 125 s (AD-12).
# deploy/gunicorn.conf.py only sets the logging (JSON, no access log) and a startup line with these values
CMD ["gunicorn", "config.wsgi", "--config", "deploy/gunicorn.conf.py", "--worker-class", "gthread", "--workers", "2", "--threads", "4", "--timeout", "75", "--bind", "0.0.0.0:8000"]
