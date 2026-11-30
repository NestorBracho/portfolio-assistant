"""Story 3.2: `backup` dumps the database to S3 and pings the heartbeat only after the upload (FR8, AD-13).

No test reaches the network: pg_dump, the storage, the S3 client and the heartbeat's HTTP call are all fakes.
"""

import json
import logging
import subprocess
import urllib.error
from datetime import UTC, datetime
from pathlib import Path

import pytest
from django.core.exceptions import ImproperlyConfigured
from django.core.management import call_command
from django.utils import timezone

from assistant.api.json_log import JsonFormatter
from assistant.persistence import backup_storage, heartbeat
from assistant.persistence.backup_storage import S3BackupStorage, backup_storage_from_settings
from assistant.persistence.management.commands import backup

NOW = datetime(2026, 11, 30, 3, 15, 7, tzinfo=UTC)
KEY = 'backups/2026-11-30T031507Z.dump'
BUCKET = 'test-only-backups'
REGION = 'eu-west-1'
CHECK_URL = 'https://hc-ping.example/test-only-check-uuid'
PASSWORD = 'test-only-db-password'
DUMP = b'PGDMP fake custom-format dump'
STDERR = b'pg_dump: error: connection to server failed: FATAL: password authentication failed for user'
LOGGER = 'assistant.persistence.backup'
HEARTBEAT_LOGGER = 'assistant.persistence.heartbeat'


class FakeStorage:
    """Keeps what it was given; `error` makes every upload raise it."""

    def __init__(self, error=None):
        self.error = error
        self.uploads = []

    def upload(self, path, key):
        if self.error is not None:
            raise self.error
        self.uploads.append((Path(path), key, Path(path).read_bytes()))


class FakePgDump:
    """Stands in for subprocess.run: writes a dump to --file, or fails as told."""

    def __init__(self, returncode=0, error=None):
        self.returncode = returncode
        self.error = error
        self.calls = []

    def __call__(self, command, **kwargs):
        self.calls.append((command, kwargs))
        if self.error is not None:
            raise self.error
        (path,) = [argument.removeprefix('--file=') for argument in command if argument.startswith('--file=')]
        self.path = Path(path)
        if self.returncode == 0:
            self.path.write_bytes(DUMP)
        return subprocess.CompletedProcess(command, self.returncode, stdout=None, stderr=STDERR)


@pytest.fixture
def configured(settings, monkeypatch):
    settings.BACKUP_BUCKET = BUCKET
    settings.AWS_REGION = REGION
    settings.HEALTHCHECK_BACKUP_URL = CHECK_URL
    # Only the values pg_dump reads, restored after the test; no test here opens a database connection
    database = settings.DATABASES['default']
    for name, value in {'NAME': 'assistant', 'USER': 'assistant', 'PASSWORD': PASSWORD, 'HOST': 'postgres'}.items():
        monkeypatch.setitem(database, name, value)
    monkeypatch.setitem(database, 'PORT', 5432)
    monkeypatch.setitem(database, 'OPTIONS', {})
    monkeypatch.setattr(timezone, 'now', lambda: NOW)
    monkeypatch.setattr(backup.shutil, 'which', lambda name: f'/usr/bin/{name}')
    return settings


@pytest.fixture
def storage(monkeypatch):
    fake = FakeStorage()
    monkeypatch.setattr(backup_storage, 'backup_storage_from_settings', lambda: fake)
    return fake


@pytest.fixture
def pg_dump(monkeypatch):
    fake = FakePgDump()
    monkeypatch.setattr(backup.subprocess, 'run', fake)
    return fake


@pytest.fixture
def pings(monkeypatch):
    sent = []
    monkeypatch.setattr(heartbeat, 'ping', sent.append)
    return sent


def run_backup():
    call_command('backup')


def _lines(caplog, logger=LOGGER):
    return [record for record in caplog.records if record.name == logger]


def _formatted(caplog):
    return '\n'.join(JsonFormatter().format(record) for record in caplog.records)


def _assert_failed(caplog, stage, error_kind):
    (record,) = _lines(caplog)
    assert record.levelname == 'ERROR'
    assert record.getMessage() == 'backup failed'
    assert record.stage == stage
    assert record.error_kind == error_kind
    return record


# --- The nightly run ---


def test_a_nightly_run_uploads_the_dump_under_its_utc_time_then_pings_once(configured, storage, pg_dump, pings, caplog):
    with caplog.at_level(logging.INFO, logger=LOGGER):
        run_backup()

    ((path, key, content),) = storage.uploads
    assert key == KEY
    assert content == DUMP
    assert pings == [CHECK_URL]
    (record,) = _lines(caplog)
    line = json.loads(JsonFormatter().format(record))
    assert line['message'] == 'backup uploaded'
    assert line['event'] == 'backup_uploaded'
    assert line['key'] == KEY
    assert line['bytes'] == len(DUMP)
    assert isinstance(line['seconds'], float)
    assert line['seconds'] >= 0


def test_the_key_is_utc_whatever_the_clocks_zone(configured, storage, pg_dump, pings, monkeypatch):
    from zoneinfo import ZoneInfo

    monkeypatch.setattr(timezone, 'now', lambda: NOW.astimezone(ZoneInfo('Europe/Madrid')))
    run_backup()
    assert storage.uploads[0][1] == KEY


def test_the_temporary_dump_is_removed_after_the_upload(configured, storage, pg_dump, pings):
    run_backup()
    assert not pg_dump.path.exists()
    assert not pg_dump.path.parent.exists()


def test_pg_dump_writes_a_custom_format_dump_with_only_the_password_in_its_environment(
    configured, storage, pg_dump, pings
):
    run_backup()

    ((command, kwargs),) = pg_dump.calls
    assert command[0] == '/usr/bin/pg_dump'
    assert command[1:5] == ['--format=custom', '--no-owner', '--no-privileges', '--no-password']
    assert '--host=postgres' in command
    assert '--port=5432' in command
    assert '--username=assistant' in command
    assert command[-1] == '--dbname=assistant'
    assert not any(PASSWORD in argument for argument in command)
    assert kwargs['env'] == {'PGPASSWORD': PASSWORD}
    assert kwargs['timeout'] == 3600
    assert kwargs['stderr'] == subprocess.DEVNULL
    assert kwargs['stdin'] == subprocess.DEVNULL
    assert kwargs.get('check') is False


def test_pg_dump_gets_djangos_connect_timeout_and_sslmode(configured, storage, pg_dump, pings, monkeypatch):
    monkeypatch.setitem(configured.DATABASES['default'], 'OPTIONS', {'connect_timeout': 3, 'sslmode': 'require'})

    run_backup()

    ((_, kwargs),) = pg_dump.calls
    assert kwargs['env'] == {'PGPASSWORD': PASSWORD, 'PGCONNECT_TIMEOUT': '3', 'PGSSLMODE': 'require'}


# --- Not configured ---


@pytest.mark.parametrize('missing', ['BACKUP_BUCKET', 'AWS_REGION'])
def test_without_a_bucket_or_region_it_fails_before_dumping(configured, storage, pg_dump, pings, caplog, missing):
    setattr(configured, missing, '')

    with caplog.at_level(logging.INFO, logger=LOGGER), pytest.raises(SystemExit) as exit_:
        run_backup()

    assert exit_.value.code == 1
    assert pg_dump.calls == []
    assert storage.uploads == []
    assert pings == []
    _assert_failed(caplog, 'config', 'ImproperlyConfigured')


# --- pg_dump fails ---


@pytest.mark.parametrize(
    ('fake', 'error_kind'),
    [
        (FakePgDump(returncode=1), 'DumpFailed'),
        (FakePgDump(error=subprocess.TimeoutExpired(['pg_dump'], 3600)), 'TimeoutExpired'),
        (FakePgDump(error=FileNotFoundError('pg_dump')), 'FileNotFoundError'),
    ],
    ids=['non-zero exit', 'timeout', 'missing binary'],
)
def test_a_failed_dump_is_not_uploaded_or_pinged(configured, storage, pings, monkeypatch, caplog, fake, error_kind):
    fake.calls = []
    monkeypatch.setattr(backup.subprocess, 'run', fake)

    with caplog.at_level(logging.INFO, logger=LOGGER), pytest.raises(SystemExit) as exit_:
        run_backup()

    assert exit_.value.code == 1
    assert storage.uploads == []
    assert pings == []
    _assert_failed(caplog, 'dump', error_kind)
    (file_argument,) = [argument for argument in fake.calls[0][0] if argument.startswith('--file=')]
    assert not Path(file_argument.removeprefix('--file=')).parent.exists()


def test_a_failed_dump_reports_its_exit_status_and_never_its_stderr(configured, storage, pings, monkeypatch, caplog):
    fake = FakePgDump(returncode=1)
    monkeypatch.setattr(backup.subprocess, 'run', fake)

    with caplog.at_level(logging.INFO), pytest.raises(SystemExit):
        run_backup()

    record = _assert_failed(caplog, 'dump', 'DumpFailed')
    assert record.exit_status == 1
    assert not fake.path.parent.exists()
    assert STDERR.decode() not in _formatted(caplog)
    assert 'password' not in _formatted(caplog)


def test_without_pg_dump_on_the_path_it_fails_at_the_dump(configured, storage, pg_dump, pings, monkeypatch, caplog):
    monkeypatch.setattr(backup.shutil, 'which', lambda name: None)

    with caplog.at_level(logging.INFO, logger=LOGGER), pytest.raises(SystemExit):
        run_backup()

    assert pg_dump.calls == []
    assert pings == []
    _assert_failed(caplog, 'dump', 'FileNotFoundError')


# --- The upload fails ---


class S3Unreachable(Exception):
    pass


def test_a_failed_upload_is_not_pinged_and_its_dump_is_removed(configured, pg_dump, pings, monkeypatch, caplog):
    failing = FakeStorage(error=S3Unreachable(f'could not reach {BUCKET} with secret detail'))
    monkeypatch.setattr(backup_storage, 'backup_storage_from_settings', lambda: failing)

    with caplog.at_level(logging.INFO, logger=LOGGER), pytest.raises(SystemExit) as exit_:
        run_backup()

    assert exit_.value.code == 1
    assert pings == []
    assert not pg_dump.path.exists()
    assert not pg_dump.path.parent.exists()
    _assert_failed(caplog, 'upload', 'S3Unreachable')
    assert 'secret detail' not in _formatted(caplog)


# --- The heartbeat ---


def test_a_failed_ping_keeps_the_backup_and_exits_zero(configured, storage, pg_dump, monkeypatch, caplog):
    def unreachable(request, timeout):
        raise urllib.error.URLError('no route to host')

    monkeypatch.setattr(heartbeat.urllib.request, 'urlopen', unreachable)

    with caplog.at_level(logging.INFO):
        run_backup()  # no SystemExit

    assert len(storage.uploads) == 1
    (warning,) = _lines(caplog, HEARTBEAT_LOGGER)
    assert warning.levelname == 'WARNING'
    assert warning.getMessage() == 'heartbeat not sent'
    assert warning.error_kind == 'URLError'
    assert CHECK_URL not in _formatted(caplog)
    assert 'test-only-check-uuid' not in _formatted(caplog)


def test_without_a_check_url_the_backup_is_uploaded_and_no_request_is_made(configured, storage, pg_dump, monkeypatch):
    configured.HEALTHCHECK_BACKUP_URL = ''

    def no_request(*args, **kwargs):
        raise AssertionError('no request may be made without a check URL')

    monkeypatch.setattr(heartbeat.urllib.request, 'urlopen', no_request)

    run_backup()

    assert len(storage.uploads) == 1


def test_no_log_line_holds_the_password_or_the_check_url(configured, storage, pg_dump, pings, caplog):
    with caplog.at_level(logging.DEBUG):
        run_backup()
    text = _formatted(caplog)
    assert PASSWORD not in text
    assert CHECK_URL not in text
    for line in text.splitlines():
        json.loads(line)


class _Response:
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def test_ping_sends_one_get_with_a_10_second_timeout(monkeypatch):
    requests = []

    def urlopen(request, timeout):
        requests.append((request.get_method(), request.full_url, timeout))
        return _Response()

    monkeypatch.setattr(heartbeat.urllib.request, 'urlopen', urlopen)

    heartbeat.ping(CHECK_URL)

    assert requests == [('GET', CHECK_URL, 10)]


@pytest.mark.parametrize('url', ['', None])
def test_ping_does_nothing_without_a_url(monkeypatch, url):
    monkeypatch.setattr(heartbeat.urllib.request, 'urlopen', lambda *a, **k: pytest.fail('no request expected'))
    heartbeat.ping(url)


@pytest.mark.parametrize('url', ['file:///etc/passwd', 'ftp://hc-ping.example/x', 'hc-ping.example/x'])
def test_ping_refuses_anything_but_http_and_https(monkeypatch, caplog, url):
    monkeypatch.setattr(heartbeat.urllib.request, 'urlopen', lambda *a, **k: pytest.fail('no request expected'))
    with caplog.at_level(logging.INFO, logger=HEARTBEAT_LOGGER):
        heartbeat.ping(url)
    (warning,) = _lines(caplog, HEARTBEAT_LOGGER)
    assert warning.getMessage() == 'heartbeat not sent'
    assert url not in _formatted(caplog)


@pytest.mark.parametrize(
    'error',
    [
        urllib.error.HTTPError(CHECK_URL, 500, 'Server Error', {}, None),
        TimeoutError('timed out'),
        RuntimeError('anything else'),
    ],
    ids=['http error', 'timeout', 'unexpected'],
)
def test_ping_never_raises_and_logs_only_the_errors_class(monkeypatch, caplog, error):
    def failing(request, timeout):
        raise error

    monkeypatch.setattr(heartbeat.urllib.request, 'urlopen', failing)
    with caplog.at_level(logging.INFO, logger=HEARTBEAT_LOGGER):
        heartbeat.ping(CHECK_URL)
    (warning,) = _lines(caplog, HEARTBEAT_LOGGER)
    assert warning.error_kind == type(error).__name__
    assert CHECK_URL not in _formatted(caplog)


# --- The S3 storage, against a fake client ---


class FakePaginator:
    def __init__(self, pages):
        self.pages = pages
        self.calls = []

    def paginate(self, **kwargs):
        self.calls.append(kwargs)
        return iter(self.pages)


class FakeS3Client:
    def __init__(self, pages=()):
        self.paginator = FakePaginator(list(pages))
        self.calls = []

    def upload_file(self, filename, bucket, key, ExtraArgs=None):  # noqa: N803 - boto3's own keyword
        self.calls.append(('upload_file', filename, bucket, key, ExtraArgs))

    def download_file(self, bucket, key, filename):
        self.calls.append(('download_file', bucket, key, filename))

    def get_paginator(self, name):
        assert name == 'list_objects_v2'
        return self.paginator


def test_upload_asks_for_sse_s3(tmp_path):
    client = FakeS3Client()
    S3BackupStorage(BUCKET, REGION, client=client).upload(tmp_path / 'a.dump', KEY)
    assert client.calls == [('upload_file', str(tmp_path / 'a.dump'), BUCKET, KEY, {'ServerSideEncryption': 'AES256'})]


def test_download_writes_the_key_to_the_path(tmp_path):
    client = FakeS3Client()
    S3BackupStorage(BUCKET, REGION, client=client).download(KEY, tmp_path / 'b.dump')
    assert client.calls == [('download_file', BUCKET, KEY, str(tmp_path / 'b.dump'))]


def test_the_latest_key_is_the_greatest_across_pages():
    pages = [
        {'Contents': [{'Key': 'backups/2026-11-28T031500Z.dump'}, {'Key': 'backups/2026-11-30T031502Z.dump'}]},
        {'Contents': [{'Key': 'backups/2026-11-29T031500Z.dump'}]},
        {'Contents': [{'Key': 'backups/2026-11-30T031501Z.dump'}]},
    ]
    client = FakeS3Client(pages)
    storage = S3BackupStorage(BUCKET, REGION, client=client)
    assert storage.latest_key() == 'backups/2026-11-30T031502Z.dump'
    assert client.paginator.calls == [{'Bucket': BUCKET, 'Prefix': 'backups/'}]


def test_the_latest_key_is_none_when_there_is_no_backup():
    client = FakeS3Client([{'KeyCount': 0}])
    assert S3BackupStorage(BUCKET, REGION, client=client).latest_key() is None


def test_the_latest_key_honours_another_prefix():
    client = FakeS3Client([{'Contents': [{'Key': 'other/x.dump'}]}])
    assert S3BackupStorage(BUCKET, REGION, client=client).latest_key(prefix='other/') == 'other/x.dump'
    assert client.paginator.calls == [{'Bucket': BUCKET, 'Prefix': 'other/'}]


def test_without_a_client_it_builds_boto3s_for_the_region(monkeypatch):
    made = []
    monkeypatch.setattr(backup_storage.boto3, 'client', lambda *args, **kwargs: made.append((args, kwargs)) or 'c')
    storage = S3BackupStorage(BUCKET, REGION)
    assert made == [(('s3',), {'region_name': REGION})]
    assert storage._client == 'c'


def test_the_storage_from_settings_uses_the_bucket_and_region(settings, monkeypatch):
    settings.BACKUP_BUCKET = BUCKET
    settings.AWS_REGION = REGION
    monkeypatch.setattr(backup_storage.boto3, 'client', lambda *args, **kwargs: object())
    storage = backup_storage_from_settings()
    assert isinstance(storage, S3BackupStorage)
    assert (storage.bucket, storage.region) == (BUCKET, REGION)


@pytest.mark.parametrize('missing', ['BACKUP_BUCKET', 'AWS_REGION'])
def test_the_storage_from_settings_needs_both(settings, missing):
    settings.BACKUP_BUCKET = BUCKET
    settings.AWS_REGION = REGION
    setattr(settings, missing, '')
    with pytest.raises(ImproperlyConfigured):
        backup_storage_from_settings()


def test_the_settings_default_to_empty(monkeypatch):
    from tests.test_project import _load_settings

    for name in ('BACKUP_BUCKET', 'AWS_REGION', 'HEALTHCHECK_BACKUP_URL'):
        monkeypatch.delenv(name, raising=False)
    module = _load_settings(
        monkeypatch, DJANGO_SECRET_KEY='test-only', DATABASE_URL='postgres://assistant@localhost:5432/assistant'
    )
    assert (module.BACKUP_BUCKET, module.AWS_REGION, module.HEALTHCHECK_BACKUP_URL) == ('', '', '')
