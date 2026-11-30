"""Story 3.3: `restore_check` restores the latest backup into a throwaway database, checks it and drops it (FR8, AD-13).

Storage and ping are fakes. `pg_restore` is a fake too, unless the machine has a `pg_dump` and `pg_restore` of the
server's major version: then one test makes a real dump of the test database and restores it.
"""

import json
import logging
import re
import shutil
import subprocess
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import psycopg
import pytest
from django.core.management import call_command
from django.db import OperationalError, connection
from django.utils import timezone
from psycopg import sql

from assistant.api.json_log import JsonFormatter
from assistant.persistence.management.commands import restore_check
from assistant.persistence.models import Conversation, Message

pytestmark = pytest.mark.django_db(transaction=True)

LOGGER = 'assistant.persistence.restore_check'
KEY = 'backups/2026-11-29T030000Z.dump'
PING_URL = 'https://hc-ping.example/restore-check-test'
QUESTION = 'Is Nestor free in March? Write me at visitor@example.com'
TABLES = ('django_migrations', Conversation._meta.db_table, Message._meta.db_table)
GOOD_ROWS = {'django_migrations': 3, Conversation._meta.db_table: 2, Message._meta.db_table: 5}
DEPLOY = Path(__file__).resolve().parent.parent / 'deploy'


class FakeStorage:
    def __init__(self, key=KEY, content=b'PGDMP fake dump', download_error=None):
        self.key = key
        self.content = content
        self.download_error = download_error
        self.prefixes = []
        self.downloads = []

    def latest_key(self, prefix='backups/'):
        self.prefixes.append(prefix)
        return self.key

    def download(self, key, path):
        self.downloads.append((key, path))
        if self.download_error is not None:
            raise self.download_error
        Path(path).write_bytes(self.content)


class FakePgRestore:
    """Stands in for `subprocess.run`: builds the given tables, with that many rows, in the database it is given."""

    def __init__(self, tables=None, returncode=0):
        self.tables = GOOD_ROWS if tables is None else tables
        self.returncode = returncode
        self.calls = []

    def __call__(self, argv, **kwargs):
        self.calls.append((argv, kwargs))
        dump = Path(argv[-1])
        assert dump.read_bytes() == b'PGDMP fake dump'
        database = argv[argv.index('--dbname') + 1]
        with _connect(database) as throwaway:
            for table, rows in self.tables.items():
                throwaway.execute(sql.SQL('CREATE TABLE {} (id integer, question text)').format(sql.Identifier(table)))
                for number in range(rows):
                    throwaway.execute(
                        sql.SQL('INSERT INTO {} VALUES (%s, %s)').format(sql.Identifier(table)), (number, QUESTION)
                    )
        if self.returncode:
            # What a real pg_restore prints can quote a row
            raise subprocess.CalledProcessError(self.returncode, argv, stderr=f'ERROR: {QUESTION}'.encode())
        return subprocess.CompletedProcess(argv, 0)


def _connect(database):
    server = connection.settings_dict
    return psycopg.connect(
        dbname=database,
        host=server['HOST'] or None,
        port=server['PORT'] or None,
        user=server['USER'],
        password=server['PASSWORD'],
        autocommit=True,
    )


def _throwaways():
    with connection.cursor() as cursor:
        cursor.execute("SELECT datname FROM pg_database WHERE starts_with(datname, 'restore_check_')")
        return sorted(row[0] for row in cursor.fetchall())


def _create_database(name):
    with connection.cursor() as cursor:
        cursor.execute(sql.SQL('CREATE DATABASE {}').format(sql.Identifier(name)).as_string(cursor.connection))


def _drop_database(name):
    with connection.cursor() as cursor:
        cursor.execute(
            sql.SQL('DROP DATABASE IF EXISTS {} WITH (FORCE)').format(sql.Identifier(name)).as_string(cursor.connection)
        )


@pytest.fixture(autouse=True)
def no_leftovers():
    for name in _throwaways():
        _drop_database(name)
    yield
    for name in _throwaways():
        _drop_database(name)


@pytest.fixture
def storage(monkeypatch):
    fake = FakeStorage()
    monkeypatch.setattr(restore_check, 'backup_storage_from_settings', lambda: fake)
    return fake


@pytest.fixture
def pings(monkeypatch, settings):
    settings.HEALTHCHECK_RESTORE_URL = PING_URL
    calls = []
    monkeypatch.setattr(restore_check, 'ping', calls.append)
    return calls


@pytest.fixture
def pg_restore(monkeypatch, tmp_path):
    fake = FakePgRestore()
    executable = tmp_path / 'bin' / 'pg_restore'
    monkeypatch.setattr(restore_check.shutil, 'which', lambda name: str(executable) if name == 'pg_restore' else None)
    monkeypatch.setattr(restore_check.subprocess, 'run', fake)
    fake.executable = executable
    return fake


@pytest.fixture
def live():
    conversation = Conversation.objects.create()
    Message.objects.create(
        conversation=conversation,
        created_at=timezone.now(),
        question=QUESTION,
        answer='He is.',
        page_language='en',
        reason='answered',
        latency_ms=800,
        cost_eur=Decimal('0.0012'),
    )
    return conversation


def _live_snapshot():
    return (
        sorted(str(pk) for pk in Conversation.objects.values_list('pk', flat=True)),
        sorted((str(row.pk), row.question, row.answer) for row in Message.objects.all()),
    )


def run(caplog):
    with caplog.at_level(logging.INFO, logger=LOGGER):
        try:
            call_command('restore_check')
        except SystemExit as exit_:
            return exit_.code, _records(caplog)
    return 0, _records(caplog)


def _records(caplog):
    return [record for record in caplog.records if record.name == LOGGER]


def _line(record):
    return json.loads(JsonFormatter().format(record))


# --- A good dump ---


def test_a_good_dump_passes_drops_the_throwaway_leaves_the_live_database_and_pings_once(
    storage, pings, pg_restore, live, caplog
):
    before = _live_snapshot()

    status, records = run(caplog)

    assert status == 0
    assert _throwaways() == []
    assert _live_snapshot() == before
    assert pings == [PING_URL]
    assert storage.prefixes == ['backups/']
    (record,) = records
    line = _line(record)
    assert line['level'] == 'INFO'
    assert line['message'] == 'restore check passed'
    assert line['event'] == 'restore_check_passed'
    assert line['backup_key'] == KEY
    assert line['rows'] == GOOD_ROWS
    assert isinstance(line['duration_ms'], int)
    assert line['swept'] == 0
    assert line['throwaway_dropped'] is True
    assert line['ping_sent'] is True


def test_pg_restore_runs_by_absolute_path_with_safe_flags_and_only_the_password_in_its_environment(
    storage, pings, pg_restore, caplog
):
    run(caplog)

    ((argv, kwargs),) = pg_restore.calls
    assert Path(argv[0]).is_absolute()
    assert Path(argv[0]) == pg_restore.executable
    for flag in ('--no-owner', '--no-privileges', '--exit-on-error', '--no-password'):
        assert flag in argv
    database = argv[argv.index('--dbname') + 1]
    assert re.fullmatch(r'restore_check_\d{8}t\d{6}z_[0-9a-f]{8}', database)
    assert database != connection.settings_dict['NAME']
    assert argv[argv.index('--username') + 1] == connection.settings_dict['USER']
    timeout = str(connection.settings_dict['OPTIONS']['connect_timeout'])
    assert kwargs['env'] == {'PGPASSWORD': connection.settings_dict['PASSWORD'], 'PGCONNECT_TIMEOUT': timeout}
    assert kwargs['check'] is True
    # Its output never reaches the logs
    assert kwargs['stdout'] == subprocess.DEVNULL
    assert kwargs['stderr'] == subprocess.DEVNULL


def test_the_dump_is_downloaded_into_a_temporary_directory_removed_at_the_end(storage, pings, pg_restore, caplog):
    run(caplog)

    ((key, path),) = storage.downloads
    assert key == KEY
    # A pathlib.Path, as the BackupStorage contract of story 3.2 takes
    assert isinstance(path, Path)
    assert not path.exists()
    assert not path.parent.exists()


def test_without_a_restore_url_it_passes_and_pings_nothing(storage, pg_restore, monkeypatch, settings, caplog):
    settings.HEALTHCHECK_RESTORE_URL = ''
    calls = []
    monkeypatch.setattr(restore_check, 'ping', calls.append)

    status, (record,) = run(caplog)

    assert status == 0
    assert calls == []
    assert _line(record)['ping_sent'] is False


# --- Failures: exit 1, no throwaway left, no ping ---


def _assert_failed(status, records, pings, step):
    assert status == 1
    assert pings == []
    assert _throwaways() == []
    (record,) = records
    line = _line(record)
    assert line['level'] == 'ERROR'
    assert line['message'] == 'restore check failed'
    assert line['event'] == 'restore_check_failed'
    assert line['failed_step'] == step
    raw = JsonFormatter().format(record)
    for secret in (QUESTION, 'visitor@example.com', connection.settings_dict['PASSWORD']):
        assert secret not in raw
    return line


def test_no_backup_creates_nothing(storage, pings, pg_restore, caplog):
    storage.key = None

    status, records = run(caplog)

    line = _assert_failed(status, records, pings, 'latest_key')
    assert line['error_kind'] == 'LookupError'
    assert storage.downloads == []
    assert pg_restore.calls == []


def test_a_failed_download_creates_nothing(storage, pings, pg_restore, caplog):
    storage.download_error = OSError('connection reset')

    status, records = run(caplog)

    line = _assert_failed(status, records, pings, 'download')
    assert line['error_kind'] == 'OSError'
    assert line['backup_key'] == KEY
    assert pg_restore.calls == []


def test_a_failed_restore_drops_the_throwaway_and_logs_no_stderr(storage, pings, pg_restore, caplog):
    pg_restore.returncode = 1

    status, records = run(caplog)

    line = _assert_failed(status, records, pings, 'restore')
    assert line['error_kind'] == 'CalledProcessError'
    assert line['throwaway_dropped'] is True


def test_a_missing_pg_restore_is_a_failed_restore(storage, pings, monkeypatch, caplog):
    monkeypatch.setattr(restore_check.shutil, 'which', lambda name: None)

    status, records = run(caplog)

    line = _assert_failed(status, records, pings, 'restore')
    assert line['error_kind'] == 'FileNotFoundError'


@pytest.mark.parametrize('table', TABLES)
def test_an_empty_table_fails_the_check_and_names_it(storage, pings, pg_restore, caplog, table):
    pg_restore.tables = {**GOOD_ROWS, table: 0}

    status, records = run(caplog)

    line = _assert_failed(status, records, pings, 'check')
    assert line['table'] == table
    assert line['error_kind'] == 'TableEmpty'


@pytest.mark.parametrize('table', TABLES)
def test_a_missing_table_fails_the_check_and_names_it(storage, pings, pg_restore, caplog, table):
    pg_restore.tables = {name: rows for name, rows in GOOD_ROWS.items() if name != table}

    status, records = run(caplog)

    line = _assert_failed(status, records, pings, 'check')
    assert line['table'] == table
    assert line['error_kind'] == 'TableMissing'


def test_a_failed_drop_after_passing_checks_is_a_failure(storage, pings, pg_restore, monkeypatch, caplog):
    real_drop = restore_check._drop
    attempted = []

    def failing_drop(name, live_names):
        attempted.append(name)
        raise OperationalError('drop refused')

    monkeypatch.setattr(restore_check, '_drop', failing_drop)

    status, records = run(caplog)

    assert status == 1
    assert pings == []
    (record,) = records
    line = _line(record)
    assert line['failed_step'] == 'drop'
    assert line['error_kind'] == 'OperationalError'
    assert line['throwaway_dropped'] is False
    (name,) = attempted
    assert _throwaways() == [name]
    real_drop(name, {connection.settings_dict['NAME']})


def test_a_failed_drop_after_a_failed_check_still_reports_the_check(storage, pings, pg_restore, monkeypatch, caplog):
    pg_restore.tables = {**GOOD_ROWS, Message._meta.db_table: 0}

    def failing_drop(name, live_names):
        raise OperationalError('drop refused')

    monkeypatch.setattr(restore_check, '_drop', failing_drop)

    status, (record,) = run(caplog)

    assert status == 1
    line = _line(record)
    assert line['failed_step'] == 'check'
    assert line['throwaway_dropped'] is False


def test_an_unexpected_error_outside_the_steps_logs_one_line_and_exits_1(
    storage, pings, pg_restore, monkeypatch, caplog
):
    def failing_directory(*args, **kwargs):
        raise OSError('no space left')

    monkeypatch.setattr(restore_check.tempfile, 'TemporaryDirectory', failing_directory)

    status, records = run(caplog)

    line = _assert_failed(status, records, pings, 'unexpected')
    assert line['error_kind'] == 'OSError'
    assert line['backup_key'] == KEY
    assert pg_restore.calls == []


# --- The guard ---


@pytest.mark.parametrize('name', ['live', 'assistant_copy', 'restore_check_20261130t050000z_xyz', 'RESTORE_CHECK_x'])
def test_a_throwaway_name_that_is_the_live_one_or_not_its_own_creates_and_drops_nothing(
    storage, pings, pg_restore, monkeypatch, caplog, name
):
    if name == 'live':
        name = connection.settings_dict['NAME']
    monkeypatch.setattr(restore_check, 'throwaway_name', lambda: name)
    dropped = []
    monkeypatch.setattr(restore_check, '_drop', lambda *args: dropped.append(args))

    status, records = run(caplog)

    line = _assert_failed(status, records, pings, 'guard')
    assert line['error_kind'] == 'GuardRefused'
    assert storage.prefixes == []
    assert pg_restore.calls == []
    assert dropped == []


def test_the_guard_refuses_the_live_name_even_when_it_matches_the_pattern(monkeypatch):
    name = 'restore_check_20261130t050000z_0123abcd'
    with pytest.raises(restore_check.GuardRefused):
        restore_check._guard(name, {name})
    with pytest.raises(restore_check.GuardRefused):
        restore_check._drop('assistant', {'test_assistant'})


def test_the_throwaway_name_has_a_utc_stamp_and_8_hex_and_fits_postgresql(monkeypatch):
    monkeypatch.setattr(restore_check, 'now', lambda: datetime(2026, 11, 29, 5, 0, 7, tzinfo=UTC))

    name = restore_check.throwaway_name()

    assert re.fullmatch(r'restore_check_20261129t050007z_[0-9a-f]{8}', name)
    assert len(name) <= 63
    assert name != restore_check.throwaway_name()


# --- Leftovers ---


def _stamped(age):
    stamp = (datetime.now(UTC) - age).strftime('%Y%m%dT%H%M%SZ').lower()
    return f'restore_check_{stamp}_0123abcd'


def test_a_leftover_older_than_6_hours_is_swept_and_a_recent_one_kept(storage, pings, pg_restore, caplog):
    old, recent = _stamped(timedelta(hours=7)), _stamped(timedelta(hours=1))
    unrelated = 'restore_check_by_hand'
    for name in (old, recent, unrelated):
        _create_database(name)

    status, (record,) = run(caplog)

    assert status == 0
    assert _throwaways() == sorted([recent, unrelated])
    assert _line(record)['swept'] == 1


def test_leftovers_are_swept_even_when_there_is_no_backup(storage, pings, pg_restore, caplog):
    storage.key = None
    _create_database(_stamped(timedelta(days=2)))

    status, (record,) = run(caplog)

    assert status == 1
    assert _throwaways() == []
    assert _line(record)['swept'] == 1


# --- The crontab ---


def test_the_crontab_runs_restore_check_sundays_at_0500_utc_after_the_backup():
    lines = (DEPLOY / 'crontab').read_text(encoding='utf-8').splitlines()
    jobs = [line for line in lines if line.strip() and not line.lstrip().startswith('#')]
    assert jobs.count('0 5 * * 0 python manage.py restore_check') == 1
    for job in jobs:
        if job.endswith('manage.py backup'):
            minute, hour, day, month, weekday = job.split()[:5]
            assert (day, month, weekday) == ('*', '*', '*'), 'the backup runs every night'
            assert (int(hour), int(minute)) < (5, 0), 'the backup runs before the restore check'


# --- A real dump, when this machine has the PostgreSQL client of the server's major version ---


def _client_major(binary):
    path = shutil.which(binary)
    if path is None:
        return None
    output = subprocess.run([path, '--version'], capture_output=True, text=True, check=True).stdout
    match = re.search(r'(\d+)(?:\.\d+)+', output)
    return int(match.group(1)) if match else None


def test_a_real_pg_dump_restores_and_passes(pings, monkeypatch, tmp_path, live, caplog):
    server_major = connection.pg_version // 10000
    if _client_major('pg_dump') != server_major or _client_major('pg_restore') != server_major:
        pytest.skip(f'needs pg_dump and pg_restore {server_major} on the PATH')

    server = connection.settings_dict
    dump = tmp_path / 'real.dump'
    argv = [shutil.which('pg_dump'), '--format=custom', '--no-password', '--file', str(dump)]
    argv += ['--host', server['HOST'], '--port', str(server['PORT']), '--username', server['USER'], server['NAME']]
    subprocess.run(argv, env={'PGPASSWORD': server['PASSWORD']}, check=True, capture_output=True)
    fake = FakeStorage(content=dump.read_bytes())
    monkeypatch.setattr(restore_check, 'backup_storage_from_settings', lambda: fake)

    status, (record,) = run(caplog)

    assert status == 0
    line = _line(record)
    assert line['rows'][Conversation._meta.db_table] == 1
    assert line['rows'][Message._meta.db_table] == 1
    assert line['rows']['django_migrations'] > 0
    assert pings == [PING_URL]
    assert _throwaways() == []


def test_it_reaches_storage_and_heartbeat_through_story_3_2s_modules():
    from assistant.persistence import backup_storage, heartbeat

    assert restore_check.backup_storage_from_settings is backup_storage.backup_storage_from_settings
    assert restore_check.ping is heartbeat.ping
    assert restore_check.BACKUP_PREFIX == 'backups/'


class StubS3Client:
    """The two boto3 calls S3BackupStorage makes to find and fetch the latest dump."""

    def __init__(self, keys, content):
        self.keys = keys
        self.content = content
        self.downloaded = []

    def get_paginator(self, operation):
        assert operation == 'list_objects_v2'
        client = self

        class Paginator:
            def paginate(self, Bucket, Prefix):  # noqa: N803 (boto3's argument names)
                yield {'Contents': [{'Key': key} for key in client.keys if key.startswith(Prefix)]}

        return Paginator()

    def download_file(self, bucket, key, path):
        self.downloaded.append(key)
        Path(path).write_bytes(self.content)


def test_the_real_s3_storage_hands_over_the_latest_dump(monkeypatch, pings, pg_restore, caplog):
    from assistant.persistence.backup_storage import S3BackupStorage

    client = StubS3Client(
        ['backups/2026-11-28T031500Z.dump', 'backups/2026-11-29T031500Z.dump', 'other/2026-12-31T000000Z.dump'],
        b'PGDMP fake dump',
    )
    monkeypatch.setattr(
        restore_check, 'backup_storage_from_settings', lambda: S3BackupStorage('bucket', 'region', client=client)
    )

    status, (record,) = run(caplog)

    assert status == 0
    assert client.downloaded == ['backups/2026-11-29T031500Z.dump']
    assert record.backup_key == 'backups/2026-11-29T031500Z.dump'
