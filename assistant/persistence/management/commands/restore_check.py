"""Restores the latest backup into a throwaway database, checks it and drops it (FR8, AD-13, story 3.3).

    python manage.py restore_check

The `cron` service runs it every Sunday (deploy/crontab). It downloads the latest dump through the backup storage of
story 3.2 into a temporary directory, creates a throwaway database on the same PostgreSQL server, named
`restore_check_<UTC stamp>_<8 hex>`, runs `pg_restore --no-owner --no-privileges` into it, and checks that
`django_migrations`, the conversation table and the message table exist and hold rows. The throwaway database is
always dropped, after a failed check too. Only on success does it ping the restore heartbeat
(`HEALTHCHECK_RESTORE_URL`), so a backup that cannot be restored raises an alert before the day it is needed. A ping
that cannot be delivered is logged by the heartbeat itself, as `heartbeat not sent`.

It never writes to the live database: it refuses to run when the throwaway name equals the live database's name, and
it only ever drops names of its own pattern. Each run first drops the throwaway databases left by a run killed more
than 6 hours ago, since each holds a copy of visitors' texts the purge never reaches (AD-9).

It logs one JSON line: `restore check passed`, with the backup key, the row counts and the duration, or
`restore check failed`, with the step that failed and the error's class. Never a text, an id, a password or
`pg_restore`'s output, which can quote rows. On any failure it exits with status 1 and pings nothing.
"""

import logging
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import psycopg
from django.conf import settings
from django.core.management.base import BaseCommand
from django.db import connection
from psycopg import sql

from assistant.persistence.models import Conversation, Message

PREFIX = 'restore_check_'
STAMP_FORMAT = '%Y%m%dT%H%M%SZ'
NAME_PATTERN = re.compile(r'^restore_check_(\d{8}t\d{6}z)_[0-9a-f]{8}$')
# A leftover is only swept once its stamp is this old, so a run by hand never drops the cron run in flight
LEFTOVER_AGE = timedelta(hours=6)
# Generous for a phase 1 database; a pg_restore that hangs is a failure, not a cron job that never ends
RESTORE_TIMEOUT_SECONDS = 3600
BACKUP_PREFIX = 'backups/'

logger = logging.getLogger('assistant.persistence.restore_check')


def backup_storage_from_settings():
    """The backup storage of story 3.2. Tests replace this function with a fake."""
    from assistant.persistence.backup_storage import backup_storage_from_settings as from_settings

    return from_settings()


def ping(url):
    """Story 3.2's heartbeat ping. Tests replace this function with a fake."""
    from assistant.persistence.heartbeat import ping as heartbeat_ping

    heartbeat_ping(url)


def now():
    return datetime.now(UTC)


def throwaway_name():
    stamp = now().strftime(STAMP_FORMAT).lower()
    return f'{PREFIX}{stamp}_{secrets.token_hex(4)}'


def checked_tables():
    return ('django_migrations', Conversation._meta.db_table, Message._meta.db_table)


class StepFailed(Exception):
    def __init__(self, step, error, **details):
        super().__init__(step)
        self.step = step
        self.error_kind = type(error).__name__
        self.details = details


class GuardRefused(Exception):
    """The throwaway name is the live database's, or not one of this command's names."""


class TableMissing(Exception):
    pass


class TableEmpty(Exception):
    pass


def _live_names():
    with connection.cursor() as cursor:
        cursor.execute('SELECT current_database()')
        (current,) = cursor.fetchone()
    return {settings.DATABASES['default']['NAME'], connection.settings_dict['NAME'], current}


def _guard(name, live_names):
    if not NAME_PATTERN.fullmatch(name) or name in live_names:
        raise GuardRefused()


def _execute_on_server(statement):
    """CREATE and DROP DATABASE through Django's connection, which is in autocommit outside a transaction."""
    with connection.cursor() as cursor:
        cursor.execute(statement.as_string(cursor.connection))


def _create(name, live_names):
    _guard(name, live_names)
    _execute_on_server(sql.SQL('CREATE DATABASE {} TEMPLATE template0').format(sql.Identifier(name)))


def _drop(name, live_names):
    _guard(name, live_names)
    _execute_on_server(sql.SQL('DROP DATABASE IF EXISTS {} WITH (FORCE)').format(sql.Identifier(name)))


def _sweep(live_names):
    """Drops the throwaway databases whose name stamps them older than LEFTOVER_AGE, and counts them."""
    with connection.cursor() as cursor:
        cursor.execute('SELECT datname FROM pg_database WHERE starts_with(datname, %s)', [PREFIX])
        names = [row[0] for row in cursor.fetchall()]
    swept = 0
    cutoff = now() - LEFTOVER_AGE
    for name in names:
        match = NAME_PATTERN.fullmatch(name)
        if not match or name in live_names:
            continue
        try:
            stamped = datetime.strptime(match.group(1).upper(), STAMP_FORMAT).replace(tzinfo=UTC)
        except ValueError:
            continue
        if stamped < cutoff:
            _drop(name, live_names)
            swept += 1
    return swept


def _server():
    database = connection.settings_dict
    return {
        'host': database.get('HOST') or '',
        'port': str(database.get('PORT') or ''),
        'user': database.get('USER') or '',
        'password': database.get('PASSWORD') or '',
        'connect_timeout': (database.get('OPTIONS') or {}).get('connect_timeout', 10),
    }


def _pg_restore(dump_path, name):
    executable = shutil.which('pg_restore')
    if executable is None:
        raise FileNotFoundError('pg_restore')
    server = _server()
    # Not resolved: on Debian it is a link to pg_wrapper, which picks the program by the name it was called with
    argv = [str(Path(executable).absolute()), '--no-owner', '--no-privileges', '--exit-on-error', '--no-password']
    if server['host']:
        argv += ['--host', server['host']]
    if server['port']:
        argv += ['--port', server['port']]
    if server['user']:
        argv += ['--username', server['user']]
    argv += ['--dbname', name, str(dump_path)]
    # Output is thrown away, never logged: it can quote rows
    subprocess.run(
        argv,
        env={'PGPASSWORD': server['password'], 'PGCONNECT_TIMEOUT': str(server['connect_timeout'])},
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        timeout=RESTORE_TIMEOUT_SECONDS,
        check=True,
    )


def _count_rows(name):
    server = _server()
    params = {key: value for key, value in server.items() if value not in ('', None)}
    counts = {}
    table = None
    try:
        with psycopg.connect(dbname=name, autocommit=True, **params) as throwaway:
            for table in checked_tables():
                (found,) = throwaway.execute('SELECT to_regclass(%s)', (f'public.{table}',)).fetchone()
                if found is None:
                    raise TableMissing()
                (rows,) = throwaway.execute(
                    sql.SQL('SELECT count(*) FROM {}').format(sql.Identifier('public', table))
                ).fetchone()
                if rows == 0:
                    raise TableEmpty()
                counts[table] = rows
    except Exception as error:
        details = {'table': table} if table is not None else {}
        raise StepFailed('check', error, **details) from error
    return counts


class Command(BaseCommand):
    help = 'Restore the latest backup into a throwaway database, check its tables hold rows, then drop it.'

    def handle(self, *args, **options):
        started = time.monotonic()
        state = {'swept': 0}
        try:
            counts = self._run(state)
        except StepFailed as failure:
            logger.error(
                'restore check failed',
                extra={
                    'event': 'restore_check_failed',
                    'failed_step': failure.step,
                    'error_kind': failure.error_kind,
                    **failure.details,
                    **state,
                },
            )
            sys.exit(1)
        except Exception as error:
            # Anything outside the steps (the temporary directory, say) still ends in one JSON line, not a traceback
            logger.error(
                'restore check failed',
                extra={
                    'event': 'restore_check_failed',
                    'failed_step': 'unexpected',
                    'error_kind': type(error).__name__,
                    **state,
                },
            )
            sys.exit(1)
        logger.info(
            'restore check passed',
            extra={
                'event': 'restore_check_passed',
                'rows': counts,
                'duration_ms': round((time.monotonic() - started) * 1000),
                **state,
            },
        )

    def _run(self, state):
        name = throwaway_name()
        try:
            live_names = _live_names()
            _guard(name, live_names)
        except Exception as error:
            raise StepFailed('guard', error) from error

        try:
            state['swept'] = _sweep(live_names)
        except Exception as error:
            raise StepFailed('sweep', error) from error

        try:
            storage = backup_storage_from_settings()
            key = storage.latest_key(prefix=BACKUP_PREFIX)
            if not key:
                raise LookupError('no backup')
        except Exception as error:
            raise StepFailed('latest_key', error) from error
        state['backup_key'] = key

        with tempfile.TemporaryDirectory(prefix='restore_check_') as directory:
            dump_path = Path(directory) / 'latest.dump'
            try:
                storage.download(key, dump_path)
            except Exception as error:
                raise StepFailed('download', error) from error

            failure = None
            counts = None
            try:
                try:
                    _create(name, live_names)
                except Exception as error:
                    raise StepFailed('create', error) from error
                try:
                    _pg_restore(dump_path, name)
                except Exception as error:
                    raise StepFailed('restore', error) from error
                counts = _count_rows(name)
            except StepFailed as error:
                failure = error
            finally:
                # Always dropped, after a failed step too; a failed drop is itself a failure
                try:
                    _drop(name, live_names)
                    state['throwaway_dropped'] = True
                except Exception as error:
                    state['throwaway_dropped'] = False
                    if failure is None:
                        failure = StepFailed('drop', error)
            if failure is not None:
                raise failure

        url = settings.HEALTHCHECK_RESTORE_URL
        # heartbeat.ping never raises: a ping it cannot deliver it logs itself, as `heartbeat not sent`
        state['ping_sent'] = bool(url)
        if url:
            ping(url)
        return counts
