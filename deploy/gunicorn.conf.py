"""gunicorn's logging and hooks. The server settings are the flags in deploy/Dockerfile, so they read in one place."""

# gunicorn's own lines (startup, worker restarts, timeouts) as JSON on stdout, in the API's one log format (spine
# conventions: Logging). gunicorn merges this over its defaults one top-level key at a time, so each key it sets is
# whole. Setting it also switches gunicorn's access log on, so that logger goes to a null handler: Django already
# writes one JSON line per request, without the IP address and user agent gunicorn's line would hold
logconfig_dict = {
    'version': 1,
    'disable_existing_loggers': False,
    'formatters': {'json': {'()': 'assistant.api.json_log.JsonFormatter'}},
    'handlers': {
        'stdout': {'class': 'logging.StreamHandler', 'stream': 'ext://sys.stdout', 'formatter': 'json'},
        'null': {'class': 'logging.NullHandler'},
    },
    'root': {'level': 'INFO', 'handlers': ['stdout']},
    'loggers': {
        'gunicorn.error': {'level': 'INFO', 'handlers': ['stdout'], 'propagate': False},
        'gunicorn.access': {'level': 'INFO', 'handlers': ['null'], 'propagate': False},
    },
}


def when_ready(server):
    # gunicorn logs the worker class but not the timeout: log both, so the logs show AD-12 is in force
    cfg = server.cfg
    server.log.info(
        'Serving with %s %s workers of %s threads, timeout %s s',
        cfg.workers,
        cfg.worker_class_str,
        cfg.threads,
        cfg.timeout,
    )
