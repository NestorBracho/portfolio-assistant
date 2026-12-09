"""The production setup (story 2.4, ADR 5): hardened settings, the Compose files and nginx's configuration.

The infrastructure files are checked as text, the way Docker and nginx read them; nothing here runs Docker.
"""

import re
import threading
import urllib.error
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
import yaml
from django.core.management import call_command
from django.test import override_settings

from tests.test_project import _load_settings

DEPLOY = Path(__file__).resolve().parent.parent / 'deploy'

PRODUCTION_ENV = {
    # Long and varied enough for check --deploy's security.W009, and plainly not a real key
    'DJANGO_SECRET_KEY': 'test-only-' + 'abcdefghijklmnopqrstuvwxyz0123456789' * 2,
    'DJANGO_DEBUG': 'False',
    'ALLOWED_HOSTS': 'clio.nestorbracho.com',
    'CORS_ALLOWED_ORIGINS': 'https://nestorbracho.com',
    'DATABASE_URL': 'postgres://assistant@postgres:5432/assistant',
    'POSTGRES_PASSWORD': 'test-only',
}

# Configuring these afresh would reload the apps, reconnect or reconfigure logging; the deploy checks don't read them
_NOT_OVERRIDDEN = {'DATABASES', 'INSTALLED_APPS', 'LOGGING'}


def _settings_values(module):
    return {name: getattr(module, name) for name in dir(module) if name.isupper() and name not in _NOT_OVERRIDDEN}


# --- Settings ---


def test_production_settings_pass_the_deploy_checks_without_warnings(monkeypatch):
    module = _load_settings(monkeypatch, **PRODUCTION_ENV)
    with override_settings(**_settings_values(module)):
        # Raises SystemCheckError on any warning that is not silenced on purpose
        call_command('check', deploy=True, fail_level='WARNING')


def test_production_settings_are_hardened(monkeypatch):
    module = _load_settings(monkeypatch, **PRODUCTION_ENV)
    assert module.DEBUG is False
    assert module.SECURE_PROXY_SSL_HEADER == ('HTTP_X_FORWARDED_PROTO', 'https')
    assert module.SESSION_COOKIE_SECURE is True
    assert module.CSRF_COOKIE_SECURE is True
    assert module.SECURE_HSTS_SECONDS == 31_536_000
    assert module.SECURE_HSTS_INCLUDE_SUBDOMAINS is True
    assert not getattr(module, 'SECURE_HSTS_PRELOAD', False)
    assert not getattr(module, 'SECURE_SSL_REDIRECT', False)
    assert set(module.SILENCED_SYSTEM_CHECKS) == {'security.W008', 'security.W021'}


def test_local_development_keeps_cookies_and_hsts_off(monkeypatch):
    module = _load_settings(monkeypatch, **{**PRODUCTION_ENV, 'DJANGO_DEBUG': 'True'})
    assert not getattr(module, 'SESSION_COOKIE_SECURE', False)
    assert not getattr(module, 'CSRF_COOKIE_SECURE', False)
    assert not getattr(module, 'SECURE_HSTS_SECONDS', 0)


def test_the_admin_is_off_by_default_and_adds_localhost_only_when_on(monkeypatch):
    module = _load_settings(monkeypatch, **PRODUCTION_ENV)
    assert module.ADMIN_ENABLED is False
    assert module.ALLOWED_HOSTS == ['clio.nestorbracho.com']

    module = _load_settings(monkeypatch, **{**PRODUCTION_ENV, 'ADMIN_ENABLED': 'True'})
    assert module.ADMIN_ENABLED is True
    # The healthcheck sends the first entry, which stays the configured host
    assert module.ALLOWED_HOSTS == ['clio.nestorbracho.com', 'localhost', '127.0.0.1']
    # Production cookies stay secure with the admin on
    assert module.SESSION_COOKIE_SECURE is True
    assert module.CSRF_COOKIE_SECURE is True


def test_the_admin_adds_no_host_twice(monkeypatch):
    module = _load_settings(monkeypatch, **{**PRODUCTION_ENV, 'ALLOWED_HOSTS': 'localhost', 'ADMIN_ENABLED': 'True'})
    assert module.ALLOWED_HOSTS == ['localhost', '127.0.0.1']


def test_production_settings_with_the_admin_on_pass_the_deploy_checks(monkeypatch):
    module = _load_settings(monkeypatch, **{**PRODUCTION_ENV, 'ADMIN_ENABLED': 'True'})
    with override_settings(**_settings_values(module)):
        call_command('check', deploy=True, fail_level='WARNING')


def test_the_database_connection_gives_up_after_3_seconds(monkeypatch):
    module = _load_settings(monkeypatch, **PRODUCTION_ENV)
    assert module.DATABASES['default']['OPTIONS']['connect_timeout'] == 3


# --- Compose ---


class _Reset:
    def __init__(self, value):
        self.value = value


class _Override(_Reset):
    pass


class _ComposeLoader(yaml.SafeLoader):
    """SafeLoader plus Compose's `!reset` and `!override` tags."""


for _tag, _kind in (('!reset', _Reset), ('!override', _Override)):
    _ComposeLoader.add_constructor(
        _tag,
        lambda loader, node, kind=_kind: kind(
            loader.construct_sequence(node) if isinstance(node, yaml.SequenceNode) else loader.construct_scalar(node)
        ),
    )


def _compose(name):
    return yaml.load((DEPLOY / name).read_text(encoding='utf-8'), Loader=_ComposeLoader)


def test_local_development_still_builds_the_api_and_publishes_8000():
    api = _compose('docker-compose.yml')['services']['api']
    assert 'build' in api
    assert api['ports'] == ['8000:8000']


def test_production_publishes_only_nginx_on_443_and_the_api_on_the_hosts_loopback():
    services = _compose('docker-compose.prod.yml')['services']
    # !override replaces the base file's 8000:8000, which would listen on every interface (story 4.2)
    assert type(services['api']['ports']) is _Override
    assert services['api']['ports'].value == ['127.0.0.1:8000:8000']
    assert services['api']['image'].startswith('${API_IMAGE:-')
    assert services['nginx']['image'] == 'nginx:1.30'
    assert services['nginx']['ports'] == ['443:443']
    assert all('ports' not in service for name, service in services.items() if name not in {'api', 'nginx'})


def test_production_mounts_the_nginx_conf_and_certificates_read_only():
    volumes = _compose('docker-compose.prod.yml')['services']['nginx']['volumes']
    assert './nginx/api.conf:/etc/nginx/conf.d/default.conf:ro' in volumes
    assert all(volume.endswith(':ro') for volume in volumes)


def test_every_production_service_rotates_its_logs():
    base = _compose('docker-compose.yml')['services']
    production = _compose('docker-compose.prod.yml')['services']
    assert set(base) <= set(production)
    for name, service in production.items():
        logging = service['logging']
        assert logging['driver'] == 'json-file', name
        assert logging['options']['max-size'], name
        assert logging['options']['max-file'], name


def _healthcheck_code():
    test = _compose('docker-compose.yml')['services']['api']['healthcheck']['test']
    assert test[:3] == ['CMD', 'python', '-c']
    return test[3]


@pytest.fixture
def fake_api():
    """A local server standing in for gunicorn, answering /healthz with `status` and recording the Host it got."""
    state = {'status': 200, 'hosts': []}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            state['hosts'].append((self.path, self.headers['Host']))
            self.send_response(state['status'])
            self.end_headers()

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    state['port'] = server.server_address[1]
    yield state
    server.shutdown()
    server.server_close()


def _run_healthcheck(monkeypatch, port):
    code = _healthcheck_code()
    assert "'http://127.0.0.1:8000/healthz'" in code
    monkeypatch.setenv('ALLOWED_HOSTS', 'clio.nestorbracho.com, localhost')
    exec(code.replace('127.0.0.1:8000', f'127.0.0.1:{port}'), {})


def test_the_healthcheck_gets_healthz_with_the_first_allowed_host(monkeypatch, fake_api):
    _run_healthcheck(monkeypatch, fake_api['port'])
    assert fake_api['hosts'] == [('/healthz', 'clio.nestorbracho.com')]


def test_the_healthcheck_fails_when_healthz_does_not_answer_200(monkeypatch, fake_api):
    fake_api['status'] = 503
    with pytest.raises(urllib.error.HTTPError):
        _run_healthcheck(monkeypatch, fake_api['port'])


# --- nginx ---


def _nginx_directives():
    """(depth, directive) for every directive of deploy/nginx/api.conf, comments dropped; depth 1 is a server."""
    text = re.sub(r'#[^\n]*', '', (DEPLOY / 'nginx' / 'api.conf').read_text(encoding='utf-8'))
    directives, depth, current, quote = [], 0, '', None
    for char in text:
        # Braces in a quoted string, such as the JSON log format, are not blocks
        if quote:
            quote = None if char == quote else quote
            current += char
        elif char in '\'"':
            quote = char
            current += char
        elif char in '{;}':
            if current.strip():
                directives.append((depth, ' '.join(current.split())))
            current = ''
            depth += {'{': 1, '}': -1, ';': 0}[char]
        else:
            current += char
    assert depth == 0
    return directives


def _named(name):
    return [(depth, directive) for depth, directive in _nginx_directives() if directive.split()[0] == name]


def test_nginx_listens_only_on_443_and_rejects_unknown_hostnames():
    assert {directive for _, directive in _named('listen')} == {'listen 443 ssl default_server', 'listen 443 ssl'}
    assert [directive for _, directive in _named('ssl_reject_handshake')] == ['ssl_reject_handshake on']
    assert [directive for _, directive in _named('server_name')] == ['server_name clio.nestorbracho.com']


def test_nginx_sends_exactly_one_no_store_on_every_response_but_the_catalogs_200():
    assert _named('proxy_hide_header') == [(1, 'proxy_hide_header Cache-Control')]
    # Only at server level: an add_header inside a location would drop the server's
    assert _named('add_header') == [(1, 'add_header Cache-Control $api_cache_control always')]
    # no-store by default; only the page-event catalog's 200 is cacheable (story 15.2), never its errors
    directives = _nginx_directives()
    start = directives.index((0, 'map "$uri $status" $api_cache_control'))
    assert directives[start + 1 : start + 3] == [
        (1, 'default "no-store"'),
        (1, '"/api/catalog/ 200" "public, max-age=3600"'),
    ]
    assert len([directive for directive in directives if directive[1].startswith('map ')]) == 1


def test_nginx_refuses_bodies_over_64_kb():
    assert [directive for _, directive in _named('client_max_body_size')] == ['client_max_body_size 64k']


def test_nginx_refuses_the_admin_and_static_files_before_django():
    directives = _nginx_directives()
    for prefix in ('/admin', '/static'):
        # ^~ without a trailing slash: /admin and /admin/ alike, and no regex location can win over it
        start = directives.index((1, f'location ^~ {prefix}'))
        assert directives[start + 1] == (2, 'return 404')
    assert (1, 'merge_slashes on') in directives
    # The raw path, which Django receives, may hold no dot segment: /admin/../healthz matches as /healthz
    start = directives.index((1, r'if ($request_uri ~* "^[^?]*(\.|%2e)(\.|%2e)")'))
    assert directives[start + 1] == (2, 'return 404')
    assert [d for _, d in _named('location')] == ['location ^~ /admin', 'location ^~ /static', 'location /']


@pytest.mark.parametrize(
    ('raw', 'refused'),
    [
        ('/admin/../healthz', True),
        ('/static/..%2Fhealthz', True),
        ('/admin/%2e%2E/healthz', True),
        ('/admin/.%2e/healthz', True),
        ('/healthz', False),
        ('/api/chat/', False),
        ('/api/chat/?a=1..2', False),
        ('/mcp', False),
    ],
)
def test_nginx_dot_segment_pattern(raw, refused):
    (directive,) = [d for _, d in _named('if')]
    pattern = re.search(r'~\* "(.*)"\)$', directive).group(1)
    # nginx's ~* is a case-insensitive PCRE; this one is plain enough for Python's re
    assert bool(re.search(pattern, raw, re.IGNORECASE)) is refused


def test_nginx_passes_the_mcp_server_like_the_chat():
    """/mcp (story 12.1) reaches the api through the one proxied location, as /api/chat/ does: no location of its
    own that could drop the server's headers or limits, and no refusing prefix that matches it."""
    locations = [directive for _, directive in _named('location')]
    assert locations == ['location ^~ /admin', 'location ^~ /static', 'location /']
    refusing = [location.split()[-1] for location in locations if location.startswith('location ^~')]
    assert not any('/mcp'.startswith(prefix) for prefix in refusing)
    start = _nginx_directives().index((1, 'location /'))
    assert (2, 'proxy_pass http://api') in _nginx_directives()[start:]


def test_nginx_passes_the_host_and_https_but_never_x_forwarded_for():
    headers = {directive for _, directive in _named('proxy_set_header')}
    assert 'proxy_set_header Host $host' in headers
    assert 'proxy_set_header X-Forwarded-Proto https' in headers
    assert 'proxy_set_header X-Forwarded-For ""' in headers
    conf = ' '.join(directive for _, directive in _nginx_directives()).lower()
    assert conf.count('x-forwarded-for') == 1
    assert 'proxy_add_x_forwarded_for' not in conf
    assert 'real_ip' not in conf
    assert [directive for _, directive in _named('proxy_pass')] == ['proxy_pass http://api']


def test_nginx_logs_no_address_user_agent_or_query_string():
    # The one exception: the dot-segment guard reads $request_uri to refuse a path, and logs nothing (story 4.2)
    guards = [directive for _, directive in _named('if')]
    assert all(directive.startswith('if ($request_uri ~* ') for directive in guards)
    conf = ' '.join(directive for _, directive in _nginx_directives() if directive not in guards)
    for variable in (
        'remote_addr',
        'http_x_forwarded_for',
        'http_cf_connecting_ip',
        'http_user_agent',
        'request',
        'request_uri',
        'args',
        'query_string',
        'is_args',
    ):
        assert not re.search(rf'\${variable}\b', conf), variable
    assert [directive for _, directive in _named('access_log')] == ['access_log /dev/stdout api_json']
    assert [directive for _, directive in _named('error_log')] == ['error_log /dev/stderr warn']


# --- The cron service (story 3.1, AD-13) ---


def test_cron_runs_supercronic_over_the_crontab_with_the_apis_build_and_settings():
    services = _compose('docker-compose.yml')['services']
    api, cron = services['api'], services['cron']
    assert cron['build'] == api['build']
    assert cron['command'] == ['supercronic', '-json', '-passthrough-logs', 'deploy/crontab']
    assert cron['env_file'] == api['env_file']
    assert cron['environment']['DATABASE_URL'] == api['environment']['DATABASE_URL']
    assert cron['depends_on']['postgres'] == {'condition': 'service_healthy'}
    assert cron['restart'] == 'unless-stopped'
    assert 'ports' not in cron
    assert 'volumes' not in cron
    assert 'healthcheck' not in cron


def test_production_cron_runs_the_api_image_and_rotates_its_logs():
    services = _compose('docker-compose.prod.yml')['services']
    assert services['cron']['image'] == services['api']['image']
    assert services['cron']['image'].startswith('${API_IMAGE:-')
    assert 'ports' not in services['cron']
    assert 'volumes' not in services['cron']
    assert services['cron']['logging']['driver'] == 'json-file'


def _crontab_jobs():
    lines = (DEPLOY / 'crontab').read_text(encoding='utf-8').splitlines()
    return [line for line in lines if line.strip() and not line.lstrip().startswith('#')]


def test_the_crontab_ingests_at_0215_then_purges_texts_at_0245_utc():
    jobs = _crontab_jobs()
    assert jobs[:2] == [
        '15 2 * * * python manage.py ingest_knowledge --quiet',
        '45 2 * * * python manage.py purge_texts',
    ]
    assert 'UTC' in (DEPLOY / 'crontab').read_text(encoding='utf-8')


def test_the_crontab_sends_lead_emails_every_minute():
    # FR51, AD-35: the outbox, from the cron service only, never in a request
    assert '* * * * * python manage.py send_lead_emails' in _crontab_jobs()


def test_no_service_mounts_the_docker_socket():
    for name in ('docker-compose.yml', 'docker-compose.prod.yml'):
        assert 'docker.sock' not in (DEPLOY / name).read_text(encoding='utf-8')


def test_the_image_pins_supercronic_by_version_and_sha1_and_tests_the_crontab():
    dockerfile = (DEPLOY / 'Dockerfile').read_text(encoding='utf-8')
    assert 'ARG SUPERCRONIC_VERSION=0.2.51\n' in dockerfile
    assert (
        'https://github.com/aptible/supercronic/releases/download/v${SUPERCRONIC_VERSION}/supercronic-linux-${TARGETARCH}'
        in dockerfile
    )
    # The SHA1 sums the 0.2.51 release publishes, the only sums it publishes
    assert 'amd64) sha1=1692066e350a88ff4d7d6474fe3c7a6c41ec5e89 ;;' in dockerfile
    assert 'arm64) sha1=9d4c2000493215a1898502b2fc2dada3e8ea8c7a ;;' in dockerfile
    assert re.search(r'\*\) echo [^\n]*exit 1 ;;', dockerfile), 'another architecture must fail the build'
    assert '| sha1sum -c -' in dockerfile
    # The check comes before the binary is installed, and the crontab is tested after it is copied in
    assert dockerfile.index('sha1sum -c') < dockerfile.index('/usr/local/bin/supercronic')
    assert dockerfile.index('COPY . .') < dockerfile.index('RUN supercronic -test deploy/crontab')


# --- The nightly backup (story 3.2, FR8, AD-9, AD-13) ---


def test_the_crontab_backs_up_at_0315_utc_after_the_purge():
    jobs = _crontab_jobs()
    assert '15 3 * * * python manage.py backup' in jobs
    assert jobs.index('45 2 * * * python manage.py purge_texts') < jobs.index('15 3 * * * python manage.py backup')


def test_the_image_installs_postgresql_client_18_from_pgdg():
    dockerfile = (DEPLOY / 'Dockerfile').read_text(encoding='utf-8')
    assert '/usr/share/postgresql-common/pgdg/apt.postgresql.org.sh -y' in dockerfile
    assert 'apt-get install -y --no-install-recommends postgresql-client-18' in dockerfile
    assert 'rm -rf /var/lib/apt/lists/*' in dockerfile
    # The build fails unless the installed pg_dump is major 18, the server's
    assert "pg_dump --version | grep -q ' 18\\.'" in dockerfile
    assert re.search(r"grep -q ' 18\\\.' \\\n\s*\|\| \{ echo [^\n]*exit 1; \}; \}", dockerfile)
    assert dockerfile.index('postgresql-client-18') < dockerfile.index('pg_dump --version')
    # The repository is added before the client is installed, and the image never carries an AWS key
    assert dockerfile.index('apt.postgresql.org.sh') < dockerfile.index('postgresql-client-18')
    assert 'AWS_ACCESS_KEY_ID' not in dockerfile
    assert 'AWS_SECRET_ACCESS_KEY' not in dockerfile


def test_no_aws_key_is_named_in_the_settings_or_the_example_env():
    root = DEPLOY.parent
    for path in (root / '.env.example', root / 'config' / 'settings.py'):
        text = path.read_text(encoding='utf-8')
        assert 'AWS_ACCESS_KEY_ID' not in text, path.name
        assert 'AWS_SECRET_ACCESS_KEY' not in text, path.name
    example = (root / '.env.example').read_text(encoding='utf-8')
    for name in ('BACKUP_BUCKET=', 'AWS_REGION=', 'HEALTHCHECK_BACKUP_URL='):
        assert f'\n{name}\n' in example, name


class _CloudFormationLoader(yaml.SafeLoader):
    """SafeLoader that keeps CloudFormation's short-form tags (!Ref, !Sub, !GetAtt) as {tag: value}."""


_CloudFormationLoader.add_multi_constructor(
    '!',
    lambda loader, suffix, node: {
        suffix: loader.construct_sequence(node)
        if isinstance(node, yaml.SequenceNode)
        else loader.construct_mapping(node)
        if isinstance(node, yaml.MappingNode)
        else loader.construct_scalar(node)
    },
)


def _backup_template():
    return yaml.load((DEPLOY / 'backup-bucket.yml').read_text(encoding='utf-8'), Loader=_CloudFormationLoader)


def _resources(kind):
    resources = _backup_template()['Resources']
    return [resource for resource in resources.values() if resource['Type'] == kind]


def test_the_bucket_encrypts_blocks_public_access_and_expires_after_14_days():
    (bucket,) = _resources('AWS::S3::Bucket')
    properties = bucket['Properties']
    (encryption,) = properties['BucketEncryption']['ServerSideEncryptionConfiguration']
    assert encryption['ServerSideEncryptionByDefault'] == {'SSEAlgorithm': 'AES256'}
    assert properties['PublicAccessBlockConfiguration'] == {
        'BlockPublicAcls': True,
        'BlockPublicPolicy': True,
        'IgnorePublicAcls': True,
        'RestrictPublicBuckets': True,
    }
    (rule,) = properties['LifecycleConfiguration']['Rules']
    assert rule['Status'] == 'Enabled'
    assert rule['ExpirationInDays'] == 14
    assert rule['AbortIncompleteMultipartUpload'] == {'DaysAfterInitiation': 1}
    assert 'Prefix' not in rule and 'Filter' not in rule, 'every object expires, not only some'
    # Versioning off: a noncurrent version would outlive the 14 days
    assert 'VersioningConfiguration' not in properties
    # A generated name, and deleting the stack keeps the backups
    assert 'BucketName' not in properties
    assert bucket['DeletionPolicy'] == 'Retain'
    assert bucket['UpdateReplacePolicy'] == 'Retain'


def test_the_bucket_denies_plain_http():
    (policy,) = _resources('AWS::S3::BucketPolicy')
    (statement,) = policy['Properties']['PolicyDocument']['Statement']
    assert statement['Effect'] == 'Deny'
    assert statement['Action'] == 's3:*'
    assert statement['Condition'] == {'Bool': {'aws:SecureTransport': 'false'}}
    assert policy['DeletionPolicy'] == 'Retain'


def test_the_role_may_only_put_and_get_backups_and_list_their_prefix():
    (role_policy,) = _resources('AWS::IAM::RolePolicy')
    assert role_policy['Properties']['RoleName'] == {'Ref': 'InstanceRoleName'}
    statements = role_policy['Properties']['PolicyDocument']['Statement']
    assert all(statement['Effect'] == 'Allow' for statement in statements)
    objects, listing = statements
    assert sorted(objects['Action']) == ['s3:GetObject', 's3:PutObject']
    assert objects['Resource'] == {'Sub': '${BackupBucket.Arn}/backups/*'}
    assert listing['Action'] == 's3:ListBucket'
    assert listing['Resource'] == {'GetAtt': 'BackupBucket.Arn'}
    assert listing['Condition'] == {'StringLike': {'s3:prefix': 'backups/*'}}
    # Expiry is the bucket's job: nothing in the template grants a delete, or any wildcard action
    text = (DEPLOY / 'backup-bucket.yml').read_text(encoding='utf-8')
    assert 'Delete' not in text.replace('DeletionPolicy', '')
    actions = [objects['Action'], listing['Action']]
    assert not any('*' in action for group in actions for action in ([group] if isinstance(group, str) else group))


def test_the_template_outputs_the_bucket_and_holds_no_account_id():
    template = _backup_template()
    assert template['Outputs']['BucketName']['Value'] == {'Ref': 'BackupBucket'}
    assert list(template['Parameters']) == ['InstanceRoleName']
    assert not re.search(r'\b\d{12}\b', (DEPLOY / 'backup-bucket.yml').read_text(encoding='utf-8'))
