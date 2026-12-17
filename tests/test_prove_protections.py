"""Story 2.6: deploy/scripts/prove_protections.py against fake transports, never the network.

Every test runs the script's `main` with a transport that answers in memory, and checks that the output holds no IP
address and no answer text. The last test runs a burst through the real view, throttle, runner and store, and counts
what it stored with `count_messages`.
"""

import ast
import http.client
import importlib.util
import io
import json
import re
import socket
import ssl
import sys
import urllib.error
import uuid
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlsplit

import pytest
from django.conf import settings as django_settings
from django.core.management import call_command
from django.test import Client

from assistant.adapters.django_store import DjangoConversationStore
from assistant.api.throttling import ChatRateThrottle
from assistant.core.messages import BUDGET_MESSAGES, message_for
from assistant.core.runner import Runner
from assistant.core.stages.kill_switch import KillSwitch
from assistant.core.turn import Reason
from config import wiring
from tests.fakes import FakeClock

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / 'deploy' / 'scripts' / 'prove_protections.py'

_spec = importlib.util.spec_from_file_location('prove_protections', SCRIPT)
script = importlib.util.module_from_spec(_spec)
sys.modules['prove_protections'] = script
_spec.loader.exec_module(script)

URL = 'https://api.test'
ORIGIN = 'https://nestorbracho.com'
CONVERSATION_ID = '6f1c2b8e-3a5d-4e7f-9b0a-1c2d3e4f5a6b'
VISITOR = '203.0.113.7'
# A model answer that quotes an address: neither may reach the output
ANSWER = f'Nestor builds backends; your address is {VISITOR}.'
# Five minutes into a 20-minute window
WINDOW_START = 1_790_000_400
assert WINDOW_START % 1200 == 0

IPV4 = re.compile(r'\b\d{1,3}(?:\.\d{1,3}){3}\b')
IPV6 = re.compile(r'\b[0-9a-f]{0,4}(?::[0-9a-f]{0,4}){2,7}\b', re.IGNORECASE)
CATALOG_TEXTS = [
    message_for(reason, language)
    for reason in script.STATIC_REASONS + (Reason.RATE_LIMITED,)
    for language in ('en', 'es')
]


def response(status=200, reason='disabled', language='en', answer=None, conversation_id=CONVERSATION_ID, **overrides):
    """A response as the API sends it through Cloudflare, with an address in a header the script must not print."""
    if answer is None and reason in ('disabled', 'budget_reached', 'rate_limited'):
        answer = message_for(Reason(reason), language)
    body = overrides.pop('body', None)
    if body is None:
        body = json.dumps({'conversation_id': conversation_id, 'answer': answer, 'reason': reason}).encode()
    headers = {
        'Content-Type': 'application/json',
        'Cache-Control': 'no-store',
        'Access-Control-Allow-Origin': ORIGIN,
        'Access-Control-Expose-Headers': 'retry-after',
        'X-Visitor': VISITOR,
    }
    headers.update(overrides.pop('headers', {}))
    pairs = [(key, value) for key, value in headers.items() if value is not None]
    pairs += overrides.pop('extra_headers', [])
    assert not overrides
    return script.Response(status, tuple(pairs), body)


class Transport:
    """Answers each request with the next response in `responses`, or with what `respond(number, payload)` returns."""

    def __init__(self, responses=(), respond=None):
        self.responses = list(responses)
        self.respond = respond
        self.requests = []

    def __call__(self, url, headers, body, timeout):
        payload = json.loads(body)
        self.requests.append((url, headers, payload))
        if self.respond is not None:
            result = self.respond(len(self.requests), payload)
        else:
            result = self.responses.pop(0)
        if isinstance(result, Exception):
            raise result
        return result


class Server:
    """The API's 20-minute limit in miniature: `used` requests already counted, refused ones taken back."""

    def __init__(self, limit=40, used=0, reason='disabled'):
        self.limit = limit
        self.used = used
        self.reason = reason

    def __call__(self, number, payload):
        language = payload['page_language']
        if self.used >= self.limit:
            return response(
                429,
                'rate_limited',
                language,
                conversation_id=payload.get('conversation_id'),
                headers={'Retry-After': '900'},
            )
        self.used += 1
        return response(200, self.reason, language, answer=ANSWER if self.reason == 'answered' else None)


class WallClock:
    """Advances one second per reading; jumps to `jump_to` from reading `jump_at` on."""

    def __init__(self, start=WINDOW_START + 300, jump_at=None, jump_to=None):
        self.now = start
        self.readings = 0
        self.jump_at = jump_at
        self.jump_to = jump_to

    def __call__(self):
        self.readings += 1
        if self.jump_at is not None and self.readings == self.jump_at:
            self.now = self.jump_to
        self.now += 1
        return self.now


def run(capsys, argv, transport, wall_clock=None):
    code = script.main(argv, transport=transport, wall_clock=wall_clock or WallClock())
    output = capsys.readouterr().out
    assert_clean(output)
    return code, output.splitlines()


def assert_clean(output):
    assert not IPV4.search(output), output
    assert not IPV6.search(output.replace(CONVERSATION_ID, '')), output
    assert 'Nestor builds' not in output
    for text in CATALOG_TEXTS:
        assert text not in output


def probe(capsys, transport, expect='disabled', language='en'):
    return run(capsys, ['probe', '--url', URL, '--expect', expect, '--language', language], transport)


def burst(capsys, transport, *extra, wall_clock=None):
    return run(capsys, ['burst', '--url', URL, *extra], transport, wall_clock)


# --- The script's imports ---


@pytest.mark.parametrize('module', ['assistant/core/messages.py', 'assistant/core/turn.py', 'assistant/core/ports.py'])
def test_what_the_script_imports_parses_on_python_3_11(module):
    # The laptop may run 3.11; a `type` statement or another 3.12 syntax would stop the script before it starts
    ast.parse((ROOT / module).read_text(encoding='utf-8'), feature_version=(3, 11))
    ast.parse(SCRIPT.read_text(encoding='utf-8'), feature_version=(3, 11))


def test_the_script_imports_only_the_standard_library_and_the_core():
    tree = ast.parse(SCRIPT.read_text(encoding='utf-8'))
    modules = {
        alias.name.split('.')[0] for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names
    }
    modules |= {node.module.split('.')[0] for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}
    assert modules - {'assistant'} <= set(sys.stdlib_module_names)
    from_assistant = {
        node.module
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom) and node.module.startswith('assistant')
    }
    assert from_assistant == {'assistant.core.messages', 'assistant.core.turn'}


# --- probe ---


@pytest.mark.parametrize('expect', ['disabled', 'budget_reached'])
@pytest.mark.parametrize('language', ['es', 'en'])
def test_probe_passes_on_the_static_reply_it_expects(capsys, expect, language):
    transport = Transport([response(200, expect, language)])
    code, lines = probe(capsys, transport, expect, language)
    assert code == 0
    assert lines[-1] == 'PASS'
    assert f'reason={expect}' in lines[0]
    assert 'answer_matches_catalog=True no_store=True cors=True' in lines[0]
    assert f'conversation_id={CONVERSATION_ID}' in lines[0]
    url, headers, payload = transport.requests[0]
    assert url == URL + '/api/chat/'
    assert headers['Origin'] == ORIGIN
    assert payload['page_language'] == language
    assert 'conversation_id' not in payload


@pytest.mark.parametrize('language', ['es', 'en'])
def test_probe_passes_on_any_budget_variant_and_fails_on_another_text(capsys, language):
    # Story 21.2 (AD-4): the variant comes from a message id the probe does not choose
    for variant in BUDGET_MESSAGES[Reason.BUDGET_REACHED, language]:
        code, lines = probe(
            capsys, Transport([response(200, 'budget_reached', language, answer=variant)]), 'budget_reached', language
        )
        assert (code, lines[-1]) == (0, 'PASS')
    other = message_for(Reason.DISABLED, language)
    code, lines = probe(
        capsys, Transport([response(200, 'budget_reached', language, answer=other)]), 'budget_reached', language
    )
    assert code == 1
    assert 'answer_matches_catalog=False' in lines[0]


def test_probe_answered_prints_the_answers_length_only(capsys):
    code, lines = probe(capsys, Transport([response(200, 'answered', answer=ANSWER)]), 'answered')
    assert code == 0
    assert f'answer_length={len(ANSWER)}' in lines[0]
    assert lines[-1] == 'PASS'


@pytest.mark.parametrize(
    ('reply', 'problem'),
    [
        (response(503, body=b'{"detail": "Clio is unavailable right now."}'), 'status=503, expected 200'),
        (response(200, 'answered', answer=ANSWER), 'reason=answered, expected disabled'),
        (response(200, 'disabled', answer='Some other text'), 'answer is not the catalog text'),
        (response(200, 'disabled', language='es'), 'answer is not the catalog text'),
        (response(200, headers={'Cache-Control': None}), 'Cache-Control is not exactly one no-store'),
        (response(200, extra_headers=[('Cache-Control', 'no-store')]), 'Cache-Control is not exactly one no-store'),
        (response(200, headers={'Cache-Control': 'public, max-age=60'}), 'Cache-Control is not exactly one no-store'),
        (response(200, headers={'Access-Control-Allow-Origin': None}), 'does not echo the origin'),
        (response(200, headers={'Access-Control-Allow-Origin': '*'}), 'does not echo the origin'),
        (response(200, conversation_id='not-a-uuid'), 'conversation_id is not a UUID'),
        (response(200, body=b'<html>Cloudflare</html>'), 'body is not a JSON object'),
    ],
)
def test_probe_fails_naming_each_mismatch(capsys, reply, problem):
    code, lines = probe(capsys, Transport([reply]))
    assert code == 1
    assert lines[-1].startswith('FAIL: ')
    assert problem in lines[-1]


def test_probe_names_every_mismatch_at_once(capsys):
    reply = response(429, 'rate_limited', headers={'Cache-Control': None, 'Access-Control-Allow-Origin': None})
    code, lines = probe(capsys, Transport([reply]))
    assert code == 1
    for problem in ('status=429', 'reason=rate_limited', 'catalog text', 'Cache-Control', 'origin'):
        assert problem in lines[-1]


@pytest.mark.parametrize('reason', ['disabled', 'budget_reached', 'rate_limited'])
def test_probe_expecting_an_answer_fails_on_a_static_reply(capsys, reason):
    status = 429 if reason == 'rate_limited' else 200
    code, lines = probe(capsys, Transport([response(status, reason)]), 'answered')
    assert code == 1
    assert f'reason={reason}, expected answered' in lines[-1]


@pytest.mark.parametrize('expect', ['answered', 'disabled'])
def test_probe_fails_on_an_empty_or_missing_answer(capsys, expect):
    code, lines = probe(capsys, Transport([response(200, expect, answer='')]), expect)
    assert code == 1
    assert ('answer is empty' if expect == 'answered' else 'catalog text') in lines[-1]


def test_a_reason_outside_the_catalog_is_never_printed(capsys):
    reply = response(200, reason=f'You asked from {VISITOR}', answer='x')
    code, lines = probe(capsys, Transport([reply]))
    assert code == 1
    assert 'reason=other' in lines[0]


def test_probe_prints_a_network_errors_class_only(capsys):
    code, lines = probe(capsys, Transport([script.TransportError('gaierror')]))
    assert code == 1
    assert lines == ['error=gaierror', 'FAIL: no HTTP response']


# --- The urllib transport ---


class _RaisingOpener:
    def __init__(self, error):
        self.error = error

    def __call__(self, request, timeout):
        raise self.error


@pytest.mark.parametrize(
    ('error', 'kind'),
    [
        (urllib.error.URLError(socket.gaierror(f'cannot resolve, asked by {VISITOR}')), 'gaierror'),
        (urllib.error.URLError(ConnectionRefusedError(f'refused by {VISITOR}')), 'ConnectionRefusedError'),
        (urllib.error.URLError('unknown url type'), 'URLError'),
        (urllib.error.URLError(ssl.SSLError(f'certificate for {VISITOR} failed')), 'SSLError'),
        (http.client.IncompleteRead(f'partial from {VISITOR}'.encode()), 'IncompleteRead'),
        (http.client.BadStatusLine(f'garbage from {VISITOR}'), 'BadStatusLine'),
        (TimeoutError(f'timed out talking to {VISITOR}'), 'TimeoutError'),
        (ConnectionResetError(f'reset by {VISITOR}'), 'ConnectionResetError'),
    ],
)
def test_the_urllib_transport_keeps_a_network_errors_class_not_its_message(monkeypatch, capsys, error, kind):
    monkeypatch.setattr(script.urllib.request, 'urlopen', _RaisingOpener(error))
    with pytest.raises(script.TransportError) as raised:
        script.urllib_transport(URL, {}, b'{}', 5)
    assert raised.value.kind == kind
    code, lines = run(capsys, ['probe', '--url', URL, '--expect', 'disabled'], script.urllib_transport)
    assert code == 1
    assert lines == [f'error={kind}', 'FAIL: no HTTP response']


def test_the_urllib_transport_returns_an_http_error_as_a_response(monkeypatch):
    body = json.dumps({'reason': 'rate_limited'}).encode()
    error = urllib.error.HTTPError(URL, 429, 'Too Many Requests', {'Retry-After': '60'}, io.BytesIO(body))
    monkeypatch.setattr(script.urllib.request, 'urlopen', _RaisingOpener(error))
    result = script.urllib_transport(URL, {}, b'{}', 5)
    assert (result.status, result.header_values('retry-after'), result.body) == (429, ['60'], body)


class _FailingBody(io.BytesIO):
    def read(self, *args):
        raise http.client.IncompleteRead(f'partial from {VISITOR}'.encode())


def test_an_http_error_whose_body_fails_to_read_is_a_transport_error(monkeypatch, capsys):
    error = urllib.error.HTTPError(URL, 502, 'Bad Gateway', {}, _FailingBody())
    monkeypatch.setattr(script.urllib.request, 'urlopen', _RaisingOpener(error))
    code, lines = run(capsys, ['probe', '--url', URL, '--expect', 'disabled'], script.urllib_transport)
    assert code == 1
    assert lines == ['error=IncompleteRead', 'FAIL: no HTTP response']


def test_a_url_without_a_scheme_prints_only_the_errors_class(capsys):
    code, lines = run(capsys, ['probe', '--url', 'api.test', '--expect', 'disabled'], script.urllib_transport)
    assert code == 1
    assert lines == ['error=ValueError', 'FAIL: no HTTP response']


# --- burst ---


def test_burst_in_a_fresh_window_stops_just_past_the_limit(capsys):
    transport = Transport(respond=Server())
    code, lines = burst(capsys, transport)
    assert code == 0
    assert len(transport.requests) == 42
    assert [line.split()[1] for line in lines[1:43]] == ['status=200'] * 40 + ['status=429'] * 2
    assert 'retry_after=900' in lines[41]
    assert lines[-2] == f'burst admitted=40 rate_limited=2 retry_after=900 conversation_id={CONVERSATION_ID}'
    assert lines[-1] == 'PASS'
    # One conversation: the first reply's id is sent with every later request
    assert 'conversation_id' not in transport.requests[0][2]
    assert {payload['conversation_id'] for _, _, payload in transport.requests[1:]} == {CONVERSATION_ID}


def test_burst_with_the_window_already_used_passes_with_a_note(capsys):
    transport = Transport(respond=Server(used=40))
    code, lines = burst(capsys, transport)
    assert code == 0
    assert len(transport.requests) == 2
    assert lines[-3] == 'burst admitted=0 rate_limited=2 retry_after=900 conversation_id=None'
    assert lines[-2].startswith('note: 40 requests of this window')
    assert 'rerun in a fresh 20-minute window' in lines[-2]
    assert lines[-1] == 'PASS'


def test_burst_across_a_window_boundary_fails(capsys):
    # The clock is read once at the start and once after each response: the 11th reading is past the boundary
    clock = WallClock(jump_at=11, jump_to=WINDOW_START + 1200)
    transport = Transport(respond=Server())
    code, lines = burst(capsys, transport, wall_clock=clock)
    assert code == 1
    assert len(transport.requests) == 10
    assert lines[-1] == 'FAIL: window rolled over, rerun'


def test_burst_prints_how_long_the_window_has_left(capsys):
    _, lines = burst(capsys, Transport(respond=Server()), wall_clock=WallClock(start=WINDOW_START + 299))
    assert lines[0] == 'burst limit=40 max=45 window_left_s=900'


def test_burst_fails_without_a_429_within_max(capsys):
    transport = Transport(respond=Server(limit=1000))
    code, lines = burst(capsys, transport, '--max', '45')
    assert code == 1
    assert len(transport.requests) == 45
    assert lines[-1] == 'FAIL: no 429 within 45 requests'


def test_burst_sends_the_confirming_request_even_at_max(capsys):
    transport = Transport(respond=Server(limit=40))
    code, _ = burst(capsys, transport, '--max', '41')
    assert code == 0
    assert len(transport.requests) == 42


@pytest.mark.parametrize(
    ('refusal', 'problem'),
    [
        (response(429, 'rate_limited'), 'Retry-After is not a positive integer'),
        (response(429, 'rate_limited', headers={'Retry-After': '0'}), 'Retry-After is not a positive integer'),
        (response(429, 'rate_limited', headers={'Retry-After': '1.5'}), 'Retry-After is not a positive integer'),
        (response(429, 'rate_limited', headers={'Retry-After': '²'}), 'Retry-After is not a positive integer'),
        (
            response(429, 'rate_limited', headers={'Retry-After': '60'}, extra_headers=[('Retry-After', '60')]),
            'Retry-After is not a positive integer',
        ),
        (response(429, 'rate_limited', answer='Slow down', headers={'Retry-After': '60'}), 'catalog text'),
        (response(429, 'rate_limited', language='es', headers={'Retry-After': '60'}), 'catalog text'),
        (response(429, 'disabled', headers={'Retry-After': '60'}), 'reason=disabled, expected rate_limited'),
        (response(429, body=b'{"detail": "Request was throttled."}', headers={'Retry-After': '60'}), 'reason=None'),
    ],
)
def test_burst_fails_on_a_malformed_429(capsys, refusal, problem):
    transport = Transport(
        [response(), response(), refusal, response(429, 'rate_limited', headers={'Retry-After': '60'})]
    )
    code, lines = burst(capsys, transport)
    assert code == 1
    assert len(transport.requests) == 3
    assert lines[-1].startswith('FAIL: malformed 429: ')
    assert problem in lines[-1]


@pytest.mark.parametrize(
    ('headers', 'problem'),
    [
        ({'Access-Control-Allow-Origin': None}, 'Access-Control-Allow-Origin does not echo the origin'),
        ({'Access-Control-Allow-Origin': '*'}, 'Access-Control-Allow-Origin does not echo the origin'),
        ({'Access-Control-Expose-Headers': None}, 'Access-Control-Expose-Headers does not include retry-after'),
        ({'Access-Control-Expose-Headers': 'x-other'}, 'Access-Control-Expose-Headers does not include retry-after'),
    ],
)
def test_burst_fails_on_a_429_the_widget_cannot_read(capsys, headers, problem):
    refusal = response(429, 'rate_limited', headers={'Retry-After': '60', **headers})
    code, lines = burst(capsys, Transport([response(), refusal]))
    assert code == 1
    assert lines[-1].startswith('FAIL: malformed 429: ')
    assert problem in lines[-1]


def test_burst_reads_the_exposed_headers_in_any_case(capsys):
    refusal = response(
        429, 'rate_limited', headers={'Retry-After': '60', 'Access-Control-Expose-Headers': 'X-A, Retry-After'}
    )
    code, _ = burst(capsys, Transport([response(), refusal, refusal]))
    assert code == 0


def test_burst_fails_when_more_than_the_limit_is_admitted(capsys):
    code, lines = burst(capsys, Transport(respond=Server(limit=42)))
    assert code == 1
    assert lines[-1] == 'FAIL: admitted=42, more than the limit of 40'


def test_the_scripts_window_matches_the_apis_20_minute_limit():
    (name, limit, seconds), *_ = django_settings.CHAT_RATE_LIMITS
    assert name == '20m'
    assert (script.DEFAULT_LIMIT, script.WINDOW_SECONDS) == (limit, seconds)


def test_burst_fails_on_a_200_after_a_429(capsys):
    transport = Transport([response(), response(429, 'rate_limited', headers={'Retry-After': '60'}), response()])
    code, lines = burst(capsys, transport)
    assert code == 1
    assert lines[-1] == 'FAIL: a 200 after a 429'


@pytest.mark.parametrize('status', [403, 400, 500, 502, 503])
def test_burst_fails_on_any_other_status(capsys, status):
    transport = Transport([response(), response(status, body=b'<html>error</html>')])
    code, lines = burst(capsys, transport)
    assert code == 1
    assert len(transport.requests) == 2
    assert lines[-1] == f'FAIL: unexpected status {status}'


def test_burst_stops_at_the_first_reply_that_called_the_model(capsys):
    # Clio left on by mistake: the first answered reply stops the burst, so it costs one model call, not forty
    transport = Transport(respond=Server(reason='answered'))
    code, lines = burst(capsys, transport)
    assert code == 1
    assert len(transport.requests) == 1
    assert lines[-1] == 'FAIL: admitted reply reason=answered, expected disabled'


def test_burst_can_expect_another_admitted_reason(capsys):
    code, _ = burst(capsys, Transport(respond=Server(reason='budget_reached')), '--expect-admitted', 'budget_reached')
    assert code == 0


def test_burst_fails_when_the_conversation_changes(capsys):
    transport = Transport([response(), response(conversation_id=str(uuid.uuid4()))])
    code, lines = burst(capsys, transport)
    assert code == 1
    assert lines[-1] == 'FAIL: admitted reply did not keep the conversation id'


def test_burst_fails_on_a_network_error_printing_its_class(capsys):
    transport = Transport([response(), script.TransportError('SSLError')])
    code, lines = burst(capsys, transport)
    assert code == 1
    assert '2 error=SSLError' in lines
    assert lines[-1] == 'FAIL: no HTTP response'


@pytest.mark.parametrize('argv', [['burst'], ['probe', '--url', URL], ['burst', '--url', URL, '--max', '0']])
def test_bad_arguments_exit_with_a_usage_error(argv):
    with pytest.raises(SystemExit) as exited:
        script.main(argv, transport=Transport())
    assert exited.value.code == 2


# --- End to end: the real view, throttle, runner and store ---


@pytest.mark.django_db
def test_a_burst_through_the_real_api_stores_only_the_admitted_requests(capsys, monkeypatch, settings):
    """The procedure's burst, with Clio off: 40 static replies stored, the two refused requests not stored."""
    settings.CORS_ALLOWED_ORIGINS = [ORIGIN]
    settings.CHAT_RATE_LIMITS = (('20m', 40, 1200), ('day', 120, 86400))
    now = WINDOW_START + 300
    monkeypatch.setattr(ChatRateThrottle, 'clock', staticmethod(lambda: now))
    runner = Runner(DjangoConversationStore(settings.MODEL_PRICES), FakeClock(), (KillSwitch(False),))
    monkeypatch.setattr(wiring, '_runner', runner)
    client = Client(raise_request_exception=False)

    def through_django(url, headers, body, timeout):
        reply = client.post(
            urlsplit(url).path,
            body,
            content_type=headers['Content-Type'],
            headers={'Origin': headers['Origin'], 'CF-Connecting-IP': VISITOR},
        )
        return script.Response(reply.status_code, tuple(reply.headers.items()), reply.content)

    code, lines = run(capsys, ['burst', '--url', 'http://testserver'], through_django, wall_clock=lambda: now)
    assert code == 0
    assert lines[-1] == 'PASS'
    assert lines[-2].startswith('burst admitted=40 rate_limited=2 retry_after=900 conversation_id=')
    conversation_id = lines[-2].rsplit('=', 1)[1]

    call_command('count_messages', '--conversation', conversation_id)
    counts = json.loads(capsys.readouterr().out)
    assert counts == {
        'conversation': conversation_id,
        'since': None,
        'messages': 40,
        'by_reason': {'disabled': 40},
        'with_model': 0,
        'with_cost': 0,
    }
    since = datetime.fromtimestamp(0, UTC).isoformat()
    call_command('count_messages', '--since', since)
    assert json.loads(capsys.readouterr().out)['messages'] == 40
