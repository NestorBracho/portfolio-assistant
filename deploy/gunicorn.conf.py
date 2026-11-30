"""gunicorn hooks. The settings themselves are the flags in deploy/Dockerfile, so they read in one place."""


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
