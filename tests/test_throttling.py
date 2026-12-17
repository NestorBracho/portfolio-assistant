"""Story 2.3: one visitor cannot flood Clio (FR9, AD-4, AD-6, ADR 5)."""

import io
import json
import logging
import threading
import uuid
from datetime import UTC, datetime

import pytest
from django.core.cache import caches
from django.core.cache.backends.locmem import LocMemCache
from django.test import Client
from rest_framework.test import APIRequestFactory

from assistant.adapters.django_store import DjangoConversationStore
from assistant.api.json_log import JsonFormatter
from assistant.api.throttling import UNKNOWN_CLIENT, ChatRateThrottle, client_key
from assistant.core.messages import message_for
from assistant.core.runner import Runner, TurnResult
from assistant.core.stages.generate import Generate, SystemPrompt
from assistant.core.stages.knowledge import LookUpKnowledge
from assistant.core.turn import Reason
from assistant.persistence.models import Message
from config import wiring
from tests.fakes import FakeClock, FakeKnowledgeSource, FakeLanguageModel
from tests.test_project import _load_settings

CHAT = '/api/chat/'
CONVERSATION_ID = uuid.UUID('6f1c2b8e-3a5d-4e7f-9b0a-1c2d3e4f5a6b')
MIDNIGHT = datetime(2026, 11, 30, tzinfo=UTC).timestamp()
VISITOR = '203.0.113.7'
OTHER_VISITOR = '198.51.100.23'


class RecordingRunner:
    def __init__(self):
        self.calls = []

    def run(
        self,
        question,
        page_language,
        conversation_id=None,
        *,
        page_path=None,
        page_title=None,
        visitor_key=None,
        events=(),
        trigger=None,
        memory='off',
        section=None,
        fragment=None,
    ):
        self.calls.append((question, page_language, conversation_id))
        return TurnResult(conversation_id or CONVERSATION_ID, 'An answer.', Reason.ANSWERED)


class Clock:
    def __init__(self, now):
        self.now = now

    def __call__(self):
        return self.now


@pytest.fixture
def runner(monkeypatch):
    runner = RecordingRunner()
    monkeypatch.setattr(wiring, '_runner', runner)
    return runner


@pytest.fixture(autouse=True)
def clock(monkeypatch):
    # A fixed time, so no test straddles the end of a window
    clock = Clock(MIDNIGHT + 100)
    monkeypatch.setattr(ChatRateThrottle, 'clock', clock)
    return clock


@pytest.fixture
def client():
    return Client(raise_request_exception=False)


@pytest.fixture
def limits(settings):
    def use(per_20m, per_day):
        settings.CHAT_RATE_LIMITS = (('20m', per_20m, 1200), ('day', per_day, 86400))

    return use


@pytest.fixture
def log_lines():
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


def _chat(client, ip=VISITOR, **body):
    body.setdefault('message', 'Hi')
    body.setdefault('page_language', 'en')
    headers = {} if ip is None else {'CF-Connecting-IP': ip}
    return client.post(CHAT, body, content_type='application/json', headers=headers)


def _statuses(client, count, **kwargs):
    return [_chat(client, **kwargs).status_code for _ in range(count)]


# --- The two windows ---


def test_the_41st_message_in_20_minutes_is_a_static_429_reply_in_the_page_language(client, runner, clock):
    assert _statuses(client, 40) == [200] * 40
    response = _chat(client, message='One more', page_language='es')
    assert response.status_code == 429
    assert response.json() == {
        'conversation_id': None,
        'answer': message_for(Reason.RATE_LIMITED, 'es'),
        'reason': 'rate_limited',
        'sources': [],
        'absence_line': None,
        'navigation': None,
        'forgotten': False,
        'memory_offer': False,
        'memory_offer_line': None,
    }
    assert response['Retry-After'] == str(1200 - 100)
    assert response['Cache-Control'] == 'no-store'
    assert len(runner.calls) == 40


def test_the_121st_message_in_a_utc_day_is_refused_until_midnight(client, runner, clock):
    for window in range(3):
        clock.now = MIDNIGHT + window * 1200 + 10
        assert _statuses(client, 40) == [200] * 40
    clock.now = MIDNIGHT + 3 * 1200 + 10
    response = _chat(client)
    assert response.status_code == 429
    assert response.json()['reason'] == 'rate_limited'
    assert response['Retry-After'] == str(86400 - 3 * 1200 - 10)
    assert len(runner.calls) == 120


def test_when_both_windows_refuse_retry_after_is_the_later_end(client, runner, clock, limits):
    limits(per_20m=1, per_day=1)
    assert _chat(client).status_code == 200
    response = _chat(client)
    assert response.status_code == 429
    assert response['Retry-After'] == str(86400 - 100)


def test_the_next_20_minute_window_accepts_again(client, runner, clock):
    _statuses(client, 40)
    assert _chat(client).status_code == 429
    clock.now = MIDNIGHT + 1200
    assert _chat(client).status_code == 200


def test_refused_requests_do_not_count(client, runner, clock):
    assert _statuses(client, 40) == [200] * 40
    assert _statuses(client, 50) == [429] * 50
    # Had the 50 refusals counted, the day's 120 would run out 50 messages early
    for window in (1, 2):
        clock.now = MIDNIGHT + window * 1200
        assert _statuses(client, 40) == [200] * 40
    assert len(runner.calls) == 120


@pytest.mark.django_db
def test_a_refused_request_never_reaches_the_runner_and_nothing_is_stored(client, monkeypatch, settings, limits):
    limits(per_20m=1, per_day=120)
    model = FakeLanguageModel()
    stages = (LookUpKnowledge(FakeKnowledgeSource()), Generate(model, FakeClock(), SystemPrompt('v', 'h', '${log}')))
    monkeypatch.setattr(wiring, '_runner', Runner(DjangoConversationStore(settings.MODEL_PRICES), FakeClock(), stages))
    assert _chat(client).status_code == 200
    assert _chat(client, message='Again').status_code == 429
    assert len(model.calls) == 1
    assert Message.objects.count() == 1


def test_a_malformed_request_counts_too(client, runner, limits):
    limits(per_20m=1, per_day=120)
    assert _chat(client, page_language='fr').status_code == 400
    assert _chat(client).status_code == 429
    assert runner.calls == []


# --- Who is counted ---


def test_only_cf_connecting_ip_identifies_the_visitor(client, runner, limits):
    limits(per_20m=1, per_day=120)
    first = client.post(
        CHAT,
        {'message': 'Hi', 'page_language': 'en'},
        content_type='application/json',
        headers={'CF-Connecting-IP': VISITOR, 'X-Forwarded-For': '192.0.2.1', 'X-Real-IP': '192.0.2.1'},
        REMOTE_ADDR='10.0.0.1',
    )
    second = client.post(
        CHAT,
        {'message': 'Hi', 'page_language': 'en'},
        content_type='application/json',
        headers={'CF-Connecting-IP': VISITOR, 'X-Forwarded-For': '192.0.2.2', 'X-Real-IP': '192.0.2.2'},
        REMOTE_ADDR='10.0.0.2',
    )
    assert (first.status_code, second.status_code) == (200, 429)


def test_different_cf_connecting_ips_are_counted_apart(client, runner, limits):
    limits(per_20m=1, per_day=120)
    statuses = [
        client.post(
            CHAT,
            {'message': 'Hi', 'page_language': 'en'},
            content_type='application/json',
            headers={'CF-Connecting-IP': ip, 'X-Forwarded-For': '192.0.2.1'},
            REMOTE_ADDR='10.0.0.1',
        ).status_code
        for ip in (VISITOR, OTHER_VISITOR)
    ]
    assert statuses == [200, 200]


@pytest.mark.parametrize('value', [None, '', 'not-an-ip', '203.0.113.7, 198.51.100.23', '999.1.1.1', '010.0.0.1'])
def test_a_missing_or_invalid_header_is_the_shared_unknown_bucket(value):
    meta = {'HTTP_X_FORWARDED_FOR': VISITOR, 'HTTP_X_REAL_IP': VISITOR, 'REMOTE_ADDR': VISITOR}
    if value is not None:
        meta['HTTP_CF_CONNECTING_IP'] = value
    request = APIRequestFactory().post(CHAT, **meta)
    assert client_key(request) == UNKNOWN_CLIENT


def test_requests_without_a_valid_header_share_one_bucket_with_the_same_limits(client, runner, limits):
    limits(per_20m=2, per_day=120)
    assert _chat(client, ip=None).status_code == 200
    assert _chat(client, ip='not-an-ip').status_code == 200
    assert _chat(client, ip=None).status_code == 429
    assert _chat(client, ip=VISITOR).status_code == 200


def _key(ip):
    return client_key(APIRequestFactory().post(CHAT, HTTP_CF_CONNECTING_IP=ip))


def test_ipv6_addresses_in_one_64_share_a_bucket():
    assert _key('2001:db8:1:2::1') == _key('2001:db8:1:2:ffff:ffff:ffff:ffff')
    assert _key('2001:db8:1:2::1') != _key('2001:db8:1:3::1')


def test_ipv4_is_keyed_by_the_full_address():
    assert _key('203.0.113.7') != _key('203.0.113.8')
    assert _key('::ffff:203.0.113.7') == _key('203.0.113.7')


def test_no_raw_address_reaches_a_cache_key(client, runner, cache):
    _chat(client)
    _chat(client, ip='2001:db8:1:2::1')
    keys = list(cache._cache)
    assert len(keys) == 4
    for key in keys:
        assert VISITOR not in key
        assert '2001' not in key


# --- One count for every worker ---


def test_throttle_instances_and_cache_handles_add_up_in_one_cache(limits, clock):
    limits(per_20m=2, per_day=120)
    request = APIRequestFactory().post(CHAT, HTTP_CF_CONNECTING_IP=VISITOR)
    assert ChatRateThrottle().allow_request(request, None)
    assert ChatRateThrottle().allow_request(request, None)
    assert not ChatRateThrottle().allow_request(request, None)
    # A handle another thread would get, as another worker's own connection to Redis
    other = caches.create_connection('default')
    assert other.get(f'chat-rate:20m:{MIDNIGHT // 1200 * 1200:.0f}:{_key(VISITOR)}') == 2


def test_parallel_requests_never_admit_more_than_the_limit(limits):
    limits(per_20m=5, per_day=120)
    request = APIRequestFactory().post(CHAT, HTTP_CF_CONNECTING_IP=VISITOR)
    results = []
    start = threading.Barrier(20)

    def send():
        start.wait()
        results.append(ChatRateThrottle().allow_request(request, None))

    threads = [threading.Thread(target=send) for _ in range(20)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert results.count(True) == 5


def test_the_counters_live_in_redis_at_redis_url(monkeypatch):
    module = _load_settings(
        monkeypatch,
        DJANGO_SECRET_KEY='test-only',
        DATABASE_URL='postgres://assistant@localhost:5432/assistant',
        REDIS_URL='redis://redis:6379/1',
        # From story 20.1 the caches have an alias of their own, never in the rate limits' database (AD-51)
        CACHE_REDIS_URL='redis://redis:6379/2',
    )
    assert module.CACHES['default'] == {
        'BACKEND': 'django.core.cache.backends.redis.RedisCache',
        'LOCATION': 'redis://redis:6379/1',
        'OPTIONS': {'socket_connect_timeout': 0.5, 'socket_timeout': 0.5},
    }
    assert set(module.CACHES) == {'default', module.CACHE_STORE_ALIAS}
    assert module.CHAT_RATE_LIMITS == (('20m', 40, 1200), ('day', 120, 86400))
    assert module.MCP_RATE_LIMITS == (('minute', 30, 60), ('day', 1000, 86400))


# --- The 429 body ---


@pytest.mark.parametrize(
    ('data', 'content_type'),
    [
        ({'message': 'Hi'}, 'application/json'),
        ({'message': 'Hi', 'page_language': 'fr'}, 'application/json'),
        ({'message': 'Hi', 'page_language': ['es']}, 'application/json'),
        ({'message': 'Hi', 'page_language': 1}, 'application/json'),
        ('not json', 'application/json'),
        ('["es"]', 'application/json'),
        ('page_language=es', 'application/x-www-form-urlencoded'),
    ],
)
def test_without_a_valid_page_language_the_429_is_in_english(client, runner, limits, data, content_type):
    limits(per_20m=0, per_day=120)
    response = client.post(CHAT, data, content_type=content_type, headers={'CF-Connecting-IP': VISITOR})
    assert response.status_code == 429
    assert response.json() == {
        'conversation_id': None,
        'answer': message_for(Reason.RATE_LIMITED, 'en'),
        'reason': 'rate_limited',
        'sources': [],
        'absence_line': None,
        'navigation': None,
        'forgotten': False,
        'memory_offer': False,
        'memory_offer_line': None,
    }


@pytest.mark.parametrize(
    ('sent', 'echoed'),
    [
        (str(CONVERSATION_ID), str(CONVERSATION_ID)),
        (None, None),
        ('not-a-uuid', None),
        (42, None),
        ({'id': str(CONVERSATION_ID)}, None),
    ],
)
def test_a_valid_conversation_id_is_echoed_back(client, runner, limits, sent, echoed):
    limits(per_20m=0, per_day=120)
    response = _chat(client, conversation_id=sent)
    assert response.status_code == 429
    assert response.json()['conversation_id'] == echoed


def test_a_429_ignores_the_page_fields_valid_or_not(client, runner, limits):
    limits(per_20m=0, per_day=120)
    for page in ({'page_path': '/en/cases/wms/', 'page_title': 'Rebuilding a WMS'}, {'page_path': 'https://x.y/'}):
        response = _chat(client, page_language='es', **page)
        assert response.status_code == 429
        assert response.json() == {
            'conversation_id': None,
            'answer': message_for(Reason.RATE_LIMITED, 'es'),
            'reason': 'rate_limited',
            'sources': [],
            'absence_line': None,
            'navigation': None,
            'forgotten': False,
            'memory_offer': False,
            'memory_offer_line': None,
        }
    assert runner.calls == []


# --- Logs ---


def test_a_429_is_counted_in_the_logs_without_ip_or_visitor_text(client, runner, limits, log_lines):
    limits(per_20m=0, per_day=120)
    _chat(client, message='a secret question', conversation_id=str(CONVERSATION_ID))
    lines = log_lines()
    [counted] = [line for line in lines if line['message'] == 'rate limited']
    assert counted['logger'] == 'assistant.api.throttling'
    assert (counted['window'], counted['bucket']) == ('20m', 'visitor')
    assert counted['throttle'] == 'chat-rate'
    assert set(counted) == {'time', 'level', 'logger', 'message', 'window', 'bucket', 'throttle'}
    [access] = [line for line in lines if line['logger'] == 'assistant.api.requests']
    assert (access['status'], access['conversation_id']) == (429, str(CONVERSATION_ID))
    assert VISITOR not in log_lines.raw()
    assert 'secret' not in log_lines.raw()


# --- Redis down ---


def test_when_the_cache_is_unreachable_the_request_is_let_through(client, runner, limits, monkeypatch, log_lines):
    def unreachable(*args, **kwargs):
        raise ConnectionError('Error 111 connecting to redis:6379. Connection refused.')

    limits(per_20m=0, per_day=0)
    monkeypatch.setattr(LocMemCache, 'add', unreachable)
    response = _chat(client)
    assert response.status_code == 200
    assert len(runner.calls) == 1
    [unavailable] = [line for line in log_lines() if line['message'] == 'rate limit unavailable']
    assert (unavailable['level'], unavailable['error_kind']) == ('ERROR', 'ConnectionError')
    assert 'redis:6379' not in log_lines.raw()


# --- What is not counted ---


@pytest.mark.django_db
def test_options_get_and_healthz_are_not_counted(client, runner, limits, cache):
    limits(per_20m=0, per_day=0)
    assert client.options(CHAT, headers={'CF-Connecting-IP': VISITOR}).status_code == 200
    assert client.get(CHAT, headers={'CF-Connecting-IP': VISITOR}).status_code == 405
    assert client.get('/healthz', headers={'CF-Connecting-IP': VISITOR}).status_code == 200
    assert list(cache._cache) == []


def test_the_unknown_bucket_is_named_in_the_log_line(client, runner, limits, log_lines):
    limits(per_20m=0, per_day=120)
    _chat(client, ip=None)
    [counted] = [line for line in log_lines() if line['message'] == 'rate limited']
    assert counted['bucket'] == 'unknown'


def test_a_429_to_an_allowed_origin_exposes_retry_after(client, runner, limits, settings):
    settings.CORS_ALLOWED_ORIGINS = ['https://nestorbracho.com']
    limits(per_20m=0, per_day=120)
    response = client.post(
        CHAT,
        {'message': 'Hi', 'page_language': 'en'},
        content_type='application/json',
        headers={'CF-Connecting-IP': VISITOR, 'Origin': 'https://nestorbracho.com'},
    )
    assert response.status_code == 429
    exposed = [name.strip().lower() for name in response['Access-Control-Expose-Headers'].split(',')]
    assert 'retry-after' in exposed


def test_an_oversized_body_still_gets_the_429_reply(client, runner, limits, settings):
    settings.DATA_UPLOAD_MAX_MEMORY_SIZE = 100
    limits(per_20m=0, per_day=120)
    response = _chat(client, message='a' * 500, page_language='es')
    assert response.status_code == 429
    assert response.json() == {
        'conversation_id': None,
        'answer': message_for(Reason.RATE_LIMITED, 'en'),
        'reason': 'rate_limited',
        'sources': [],
        'absence_line': None,
        'navigation': None,
        'forgotten': False,
        'memory_offer': False,
        'memory_offer_line': None,
    }


def test_each_counter_lives_at_least_as_long_as_its_window(client, runner, monkeypatch):
    timeouts = {}
    add = LocMemCache.add

    def recording_add(self, key, value, timeout=None, version=None):
        if key.startswith('chat-rate:'):
            timeouts[key.split(':')[1]] = timeout
        return add(self, key, value, timeout=timeout, version=version)

    monkeypatch.setattr(LocMemCache, 'add', recording_add)
    assert _chat(client).status_code == 200
    assert set(timeouts) == {'20m', 'day'}
    assert timeouts['20m'] >= 1200
    assert timeouts['day'] >= 86400


def test_a_failed_take_back_still_refuses_and_logs_only_the_error_kind(client, runner, limits, monkeypatch, log_lines):
    def unreachable(*args, **kwargs):
        raise ConnectionError('Error 111 connecting to redis:6379. Connection refused.')

    limits(per_20m=0, per_day=120)
    monkeypatch.setattr(LocMemCache, 'decr', unreachable)
    response = _chat(client)
    assert response.status_code == 429
    assert response.json()['answer'] == message_for(Reason.RATE_LIMITED, 'en')
    assert runner.calls == []
    unavailable = [line for line in log_lines() if line['message'] == 'rate limit unavailable']
    assert unavailable
    for line in unavailable:
        assert set(line) == {'time', 'level', 'logger', 'message', 'error_kind'}
        assert line['error_kind'] == 'ConnectionError'


def test_a_cache_failure_part_way_takes_back_what_was_counted(client, runner, monkeypatch, cache):
    incr = LocMemCache.incr

    def failing_on_the_day(self, key, delta=1, version=None):
        if key.startswith('chat-rate:day:'):
            raise ConnectionError('Connection refused.')
        return incr(self, key, delta, version)

    monkeypatch.setattr(LocMemCache, 'incr', failing_on_the_day)
    assert _chat(client).status_code == 200
    window = f'chat-rate:20m:{MIDNIGHT // 1200 * 1200:.0f}:{_key(VISITOR)}'
    assert cache.get(window) == 0


def test_a_bug_in_the_throttle_is_not_mistaken_for_an_unreachable_cache(monkeypatch):
    def broken(*args, **kwargs):
        raise TypeError('a bug')

    monkeypatch.setattr(LocMemCache, 'add', broken)
    request = APIRequestFactory().post(CHAT, HTTP_CF_CONNECTING_IP=VISITOR)
    with pytest.raises(TypeError):
        ChatRateThrottle().allow_request(request, None)
