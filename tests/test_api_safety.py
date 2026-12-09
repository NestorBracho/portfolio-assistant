"""FR10 and the logging convention: CORS for the site's origins only, no-store everywhere, JSON access lines."""

import io
import json
import logging
import math
import sys
from pathlib import Path

import pytest
from django.conf import settings as django_settings
from django.test import Client

from assistant.api.json_log import JsonFormatter
from tests.api_views import CONVERSATION_ID
from tests.test_project import _load_settings

pytestmark = pytest.mark.urls('tests.api_views')

SITE = 'https://nestorbracho.com'
DEPLOY = Path(__file__).resolve().parent.parent / 'deploy'


@pytest.fixture(autouse=True)
def allowed_origins(settings):
    settings.CORS_ALLOWED_ORIGINS = [SITE]


@pytest.fixture
def client():
    # Unhandled exceptions become Django's 500 response, as in production, instead of reaching the test
    return Client(raise_request_exception=False)


@pytest.fixture
def log_lines():
    """Every line that reaches the root logger during the test, parsed. Each must be valid JSON."""
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.addHandler(handler)

    def lines():
        return [json.loads(line) for line in stream.getvalue().splitlines()]

    lines.raw = stream.getvalue
    yield lines
    root.removeHandler(handler)


def _access_lines(lines):
    return [line for line in lines if line['logger'] == 'assistant.api.requests']


def _post(client, path, origin=SITE, question='Where did Nestor work?', **extra):
    return client.post(
        path, {'question': question}, content_type='application/json', headers={'origin': origin}, **extra
    )


def _preflight(client, origin):
    return client.options('/api/echo', headers={'origin': origin, 'access-control-request-method': 'POST'})


# --- CORS ---


def test_an_allowed_preflight_is_answered_for_its_origin(client):
    response = _preflight(client, SITE)
    assert response.status_code == 200
    assert response['Access-Control-Allow-Origin'] == SITE
    assert response['Access-Control-Allow-Methods'] == 'GET, OPTIONS, POST'
    assert response['Access-Control-Allow-Headers'] == 'accept, content-type'
    assert response['Access-Control-Max-Age'] == '86400'
    assert 'Access-Control-Allow-Credentials' not in response
    assert response['Cache-Control'] == 'no-store'


def test_an_allowed_post_gets_the_view_response_and_its_origin(client):
    response = _post(client, '/api/echo')
    assert response.status_code == 200
    assert response.json()['conversation_id'] == CONVERSATION_ID
    assert response['Access-Control-Allow-Origin'] == SITE
    assert 'Access-Control-Allow-Credentials' not in response


@pytest.mark.parametrize(
    'origin',
    [
        'https://evil.example',
        'http://nestorbracho.com',
        'https://nestorbracho.com:8443',
        'https://clio.nestorbracho.com',
    ],
    ids=['other-site', 'other-scheme', 'other-port', 'other-subdomain'],
)
def test_other_origins_get_no_cors_headers(client, origin):
    for response in (_preflight(client, origin), _post(client, '/api/echo', origin=origin)):
        assert not [header for header in response.headers if header.lower().startswith('access-control-allow-')]
        assert response['Cache-Control'] == 'no-store'


def test_no_origin_is_allowed_by_default(monkeypatch):
    monkeypatch.delenv('CORS_ALLOWED_ORIGINS', raising=False)
    module = _load_settings(
        monkeypatch,
        DJANGO_SECRET_KEY='test-only',
        DATABASE_URL='postgres://assistant@localhost:5432/assistant',
    )
    assert module.CORS_ALLOWED_ORIGINS == []
    assert not getattr(module, 'CORS_ALLOW_ALL_ORIGINS', False)
    assert not getattr(module, 'CORS_ALLOW_CREDENTIALS', False)


def test_allowed_origins_come_from_the_environment(monkeypatch):
    module = _load_settings(
        monkeypatch,
        DJANGO_SECRET_KEY='test-only',
        DATABASE_URL='postgres://assistant@localhost:5432/assistant',
        CORS_ALLOWED_ORIGINS='https://nestorbracho.com, https://www.nestorbracho.com,',
    )
    assert module.CORS_ALLOWED_ORIGINS == ['https://nestorbracho.com', 'https://www.nestorbracho.com']


# --- no-store and the access line on every kind of response ---


@pytest.mark.parametrize(
    ('method', 'path', 'host', 'status', 'error'),
    [
        ('post', '/api/echo', 'testserver', 200, None),
        ('post', '/api/invalid', 'testserver', 400, None),
        ('post', '/api/unavailable', 'testserver', 503, None),
        ('post', '/api/broken', 'testserver', 500, 'RuntimeError'),
        ('get', '/api/nowhere', 'testserver', 404, None),
        ('get', '/api/echo', 'not-allowed.example', 400, None),
    ],
    ids=['ok', 'drf-400', 'drf-503', 'unhandled-500', 'django-404', 'bad-host-400'],
)
def test_every_response_is_no_store_with_one_access_line(client, log_lines, method, path, host, status, error):
    request = getattr(client, method)
    if method == 'post':
        response = request(path, {'question': 'q'}, content_type='application/json', HTTP_HOST=host)
    else:
        response = request(path, HTTP_HOST=host)

    assert response.status_code == status
    assert response['Cache-Control'] == 'no-store'
    lines = log_lines()
    assert len(lines) == 1, lines
    [line] = _access_lines(lines)
    assert line['level'] == 'INFO'
    assert line['message'] == 'request'
    assert line['method'] == method.upper()
    assert line['path'] == path
    assert line['status'] == status
    assert isinstance(line['duration_ms'], int)
    assert line['error'] == error
    assert ('stack' in line) == (error is not None)


def test_drf_errors_keep_their_body(client):
    assert _post(client, '/api/invalid').json() == {'question': ['This field is required.']}
    assert _post(client, '/api/unavailable').json() == {'detail': 'The assistant is unavailable.'}


def test_no_store_overwrites_a_view_cache_control(client):
    response = client.get('/api/cached')
    assert response.status_code == 200
    assert response['Cache-Control'] == 'no-store'


def test_a_500_line_carries_the_frames_but_not_the_message(client, log_lines):
    _post(client, '/api/broken', question='my phone is 555-0100')
    [line] = _access_lines(log_lines())
    assert line['error'] == 'RuntimeError'
    assert line['stack'], 'the frames of the exception'
    assert set(line['stack'][-1]) == {'file', 'line', 'function'}
    assert line['stack'][-1]['function'] == 'broken'
    assert '555-0100' not in log_lines.raw()


@pytest.mark.parametrize('path', ['/api/echo', '/api/unavailable-after-turn'])
def test_the_access_line_carries_the_conversation_id(client, log_lines, path):
    _post(client, path)
    [line] = _access_lines(log_lines())
    assert line['conversation_id'] == CONVERSATION_ID


@pytest.mark.parametrize('path', ['/api/invalid', '/api/invalid-conversation-id', '/api/unavailable', '/api/broken'])
def test_the_conversation_id_is_null_when_the_response_has_none(client, log_lines, path):
    _post(client, path)
    [line] = _access_lines(log_lines())
    assert line['conversation_id'] is None


@pytest.mark.parametrize('path', ['/api/echo', '/api/broken'])
def test_no_visitor_data_reaches_a_log_line(client, log_lines, path):
    _post(
        client,
        f'{path}?email=visitor%40example.com',
        question='Is Nestor free in March? my-secret-question',
        REMOTE_ADDR='203.0.113.7',
        HTTP_CF_CONNECTING_IP='198.51.100.9',
        HTTP_X_FORWARDED_FOR='192.0.2.44',
        HTTP_USER_AGENT='VisitorBrowser/1.0',
    )
    raw = log_lines.raw()
    assert raw, 'the access line'
    for value in (
        'my-secret-question',
        'You asked',
        'visitor',
        'email',
        '203.0.113.7',
        '198.51.100.9',
        '192.0.2.44',
        'VisitorBrowser',
    ):
        assert value not in raw
    [line] = _access_lines(log_lines())
    assert line['path'] == path


# --- the JSON formatter and the LOGGING wiring ---


def test_the_formatter_writes_one_json_object_and_drops_what_is_not_json():
    record = logging.LogRecord('assistant.core.runner', logging.ERROR, __file__, 1, 'turn %s', ('not saved',), None)
    record.turn = {'conversation_id': CONVERSATION_ID, 'answer': None}
    record.request = object()
    record.ratio = math.nan
    line = JsonFormatter().format(record)
    assert '\n' not in line
    parsed = json.loads(line)
    assert parsed['level'] == 'ERROR'
    assert parsed['logger'] == 'assistant.core.runner'
    assert parsed['message'] == 'turn not saved'
    assert parsed['time'].endswith('Z')
    assert parsed['turn'] == {'conversation_id': CONVERSATION_ID, 'answer': None}
    assert 'request' not in parsed
    assert 'ratio' not in parsed


def test_the_formatter_leaves_out_the_exception_text():
    try:
        raise RuntimeError('failed on my-secret-question')
    except RuntimeError:
        exc_info = sys.exc_info()
    record = logging.LogRecord('assistant.core.runner', logging.ERROR, __file__, 1, 'turn not saved', (), exc_info)
    line = JsonFormatter().format(record)
    assert 'my-secret-question' not in line
    assert json.loads(line)['message'] == 'turn not saved'


def test_logging_sends_json_lines_to_stdout():
    config = django_settings.LOGGING
    assert config['handlers']['stdout']['stream'] == 'ext://sys.stdout'
    assert config['root'] == {'handlers': ['stdout'], 'level': 'INFO'}
    root = logging.getLogger()
    assert root.level == logging.INFO
    assert any(
        isinstance(handler, logging.StreamHandler) and isinstance(handler.formatter, JsonFormatter)
        for handler in root.handlers
    )


def test_a_500_raised_in_a_middleware_carries_its_exception(client, log_lines, settings):
    settings.MIDDLEWARE = [*settings.MIDDLEWARE, 'tests.api_views.BrokenMiddleware']
    response = _post(client, '/api/echo')
    assert response.status_code == 500
    assert response['Cache-Control'] == 'no-store'
    [line] = _access_lines(log_lines())
    assert line['error'] == 'RuntimeError'
    assert line['stack'][-1]['function'] == '__call__'


@pytest.mark.parametrize(
    ('path', 'host'),
    [('/api/broken', 'testserver'), ('/api/invalid', 'testserver'), ('/api/echo', 'not-allowed.example')],
    ids=['unhandled-500', 'drf-400', 'bad-host-400'],
)
def test_nothing_but_json_lines_reaches_stdout_or_stderr(client, capfd, monkeypatch, path, host):
    # pytest's own capture handlers on the silenced loggers would hide Python's last-resort handler: keep only ours
    for name in ('django.request', 'django.security', 'django.security.DisallowedHost'):
        logger = logging.getLogger(name)
        monkeypatch.setattr(logger, 'handlers', [h for h in logger.handlers if type(h) is logging.NullHandler])
    _post(client, path, question='my-secret-question', HTTP_HOST=host)
    out, err = capfd.readouterr()
    for text in ('my-secret-question', 'Internal Server Error', 'Bad Request', 'Invalid HTTP_HOST'):
        assert text not in out
        assert text not in err


def test_django_loggers_do_not_double_the_access_line():
    # pytest attaches its own capture handlers to non-propagating loggers, so the live handlers are not compared
    loggers = django_settings.LOGGING['loggers']
    assert loggers['django']['handlers'] == [] and loggers['django']['propagate']
    assert logging.getLogger('django').propagate
    assert django_settings.LOGGING['handlers']['null'] == {'class': 'logging.NullHandler'}
    for name in ('django.request', 'django.security'):
        assert loggers[name] == {'handlers': ['null'], 'propagate': False}
        assert not logging.getLogger(name).propagate


def test_the_middleware_wraps_everything_else():
    # The admin's localhost-only 404 sits inside the log and no-store, so it gets both (story 4.2)
    assert django_settings.MIDDLEWARE[:4] == [
        'assistant.api.middleware.RequestLogMiddleware',
        'assistant.api.middleware.NoStoreMiddleware',
        'assistant.api.middleware.LocalAdminOnlyMiddleware',
        'corsheaders.middleware.CorsMiddleware',
    ]
    assert django_settings.MIDDLEWARE.index('corsheaders.middleware.CorsMiddleware') < django_settings.MIDDLEWARE.index(
        'django.middleware.common.CommonMiddleware'
    )
    assert 'corsheaders' in django_settings.INSTALLED_APPS


def test_gunicorn_writes_no_access_log():
    # gunicorn's access log would hold the client's IP address
    for name in ('Dockerfile', 'gunicorn.conf.py', 'docker-compose.yml'):
        text = (DEPLOY / name).read_text(encoding='utf-8')
        assert 'access-log' not in text and 'accesslog' not in text, name
