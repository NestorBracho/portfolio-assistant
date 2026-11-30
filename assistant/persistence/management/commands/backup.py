"""Dumps the database to S3, then pings the heartbeat monitor (FR8, AD-13, story 3.2).

    python manage.py backup

The `cron` service runs it nightly (deploy/crontab). It runs `pg_dump --format=custom --no-owner --no-privileges` into
a temporary directory, uploads the dump to `BACKUP_BUCKET` as `backups/<UTC time>.dump`, and only then pings
`HEALTHCHECK_BACKUP_URL`, so a night without a backup is a night without a ping, and the monitor alerts. The bucket
expires each dump after 14 days (deploy/backup-bucket.yml, AD-9). The temporary dump is always removed.

pg_dump gets the database's host, port, user and name as arguments, and `--no-password` so it never prompts. Its
environment holds only its password (`PGPASSWORD`) and Django's `connect_timeout` and `sslmode` options
(`PGCONNECT_TIMEOUT`, `PGSSLMODE`): none of the API's other secrets reach it, and the password never appears on a
command line. Its stderr is discarded (it is not JSON, and could quote the database), so only its exit status is
reported. A pg_dump that runs longer than an hour is killed.

It logs one JSON line, `backup uploaded`, with the key, the dump's size in bytes and the run's seconds. On any
failure it logs one JSON line, `backup failed`, with the stage (`config`, `dump` or `upload`) and the error's class,
never its message, and exits with status 1 without pinging. A ping that fails logs `heartbeat not sent` and the
command still exits 0: the backup is in S3, and the missing ping raises the alert anyway.
"""

import logging
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import UTC
from pathlib import Path

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.core.management.base import BaseCommand
from django.utils import timezone

from assistant.persistence import backup_storage, heartbeat

KEY_FORMAT = 'backups/%Y-%m-%dT%H%M%SZ.dump'
DUMP_TIMEOUT_SECONDS = 60 * 60

logger = logging.getLogger('assistant.persistence.backup')


class DumpFailed(Exception):
    """pg_dump exited with a non-zero status."""


def _fail(stage, error, **fields):
    logger.error(
        'backup failed',
        extra={'event': 'backup_failed', 'stage': stage, 'error_kind': type(error).__name__, **fields},
    )
    sys.exit(1)


def _pg_dump_command(path):
    """pg_dump's arguments and environment, from the default database's settings."""
    database = settings.DATABASES['default']
    executable = shutil.which('pg_dump')
    if executable is None:
        raise FileNotFoundError('pg_dump is not installed')
    command = [executable, '--format=custom', '--no-owner', '--no-privileges', '--no-password', f'--file={path}']
    for option, key in (('--host', 'HOST'), ('--port', 'PORT'), ('--username', 'USER')):
        if database.get(key):
            command.append(f'{option}={database[key]}')
    command.append(f'--dbname={database["NAME"]}')
    environment = {}
    if database.get('PASSWORD'):
        environment['PGPASSWORD'] = database['PASSWORD']
    # Django's connection options that libpq also reads, so pg_dump connects as the API does
    options = database.get('OPTIONS', {})
    for option, variable in (('connect_timeout', 'PGCONNECT_TIMEOUT'), ('sslmode', 'PGSSLMODE')):
        if options.get(option) not in (None, ''):
            environment[variable] = str(options[option])
    return command, environment


def _dump(path):
    command, environment = _pg_dump_command(path)
    result = subprocess.run(
        command,
        env=environment,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        timeout=DUMP_TIMEOUT_SECONDS,
        check=False,
    )
    if result.returncode != 0:
        raise DumpFailed(result.returncode)
    return path.stat().st_size


class Command(BaseCommand):
    help = 'Dump the database to the S3 backup bucket, then ping the backup heartbeat.'

    def handle(self, *args, **options):
        started = time.monotonic()
        key = timezone.now().astimezone(UTC).strftime(KEY_FORMAT)

        try:
            if not settings.BACKUP_BUCKET or not settings.AWS_REGION:
                raise ImproperlyConfigured('BACKUP_BUCKET and AWS_REGION must be set')
            storage = backup_storage.backup_storage_from_settings()
        except Exception as error:
            _fail('config', error)

        with tempfile.TemporaryDirectory(prefix='backup-') as directory:
            path = Path(directory) / 'assistant.dump'
            try:
                size = _dump(path)
            except DumpFailed as error:
                _fail('dump', error, exit_status=error.args[0])
            except Exception as error:
                _fail('dump', error)

            try:
                storage.upload(path, key)
            except Exception as error:
                _fail('upload', error)

        logger.info(
            'backup uploaded',
            extra={
                'event': 'backup_uploaded',
                'key': key,
                'bytes': size,
                'seconds': round(time.monotonic() - started, 1),
            },
        )
        heartbeat.ping(settings.HEALTHCHECK_BACKUP_URL)
