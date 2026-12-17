"""Proves the kill switch, the spending cap and the rate limit against a running API (story 2.6).

Run from a checkout of this repository, on the laptop, with Python 3.11 or later and nothing else installed. The
order of the runs is in docs/production-protections.md.

    python deploy/scripts/prove_protections.py probe --url https://api.example.com --expect disabled --language es
    python deploy/scripts/prove_protections.py probe --url https://api.example.com --expect answered
    python deploy/scripts/prove_protections.py burst --url https://api.example.com

`probe` sends one chat message and checks the reply: the status, the reason, the catalog's text for a static reason
(or a non-empty answer), one `Cache-Control: no-store` and the CORS origin echoed. `burst` sends messages in one
conversation until the first 429, plus one more to confirm it, and checks every 429.

The expected texts come from `assistant/core/messages.py`, the API's own catalog (AD-4), which imports only the
standard library (AD-1). Output holds only status codes, reasons, `Retry-After`, timings, booleans and conversation
ids: never an IP address, an answer's text or an exception's message. Exit code 0 is PASS, 1 is FAIL.
"""

import argparse
import http.client
import json
import sys
import time
import urllib.error
import urllib.request
import uuid
from dataclasses import dataclass
from pathlib import Path

if sys.version_info < (3, 11):  # noqa: UP036 - the laptop's Python may be older than the API's
    sys.exit('prove_protections.py needs Python 3.11 or later')

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from assistant.core.messages import texts_for  # noqa: E402
from assistant.core.turn import Reason  # noqa: E402

CHAT_PATH = '/api/chat/'
DEFAULT_ORIGIN = 'https://nestorbracho.com'
# The API's 20-minute window: fixed, aligned to the epoch (assistant/api/throttling.py, settings.CHAT_RATE_LIMITS)
WINDOW_SECONDS = 1200
DEFAULT_LIMIT = 40
QUESTIONS = {'en': 'What does Nestor build?', 'es': '¿Qué construye Nestor?'}
STATIC_REASONS = (Reason.DISABLED, Reason.BUDGET_REACHED)
# Cloudflare may refuse urllib's default user agent
USER_AGENT = 'prove-protections/1.0'


@dataclass(frozen=True)
class Response:
    status: int
    headers: tuple[tuple[str, str], ...]
    body: bytes

    def header_values(self, name):
        return [value for key, value in self.headers if key.lower() == name.lower()]


class TransportError(Exception):
    """A request that got no HTTP response. `kind` names the error's class, never its message."""

    def __init__(self, kind):
        super().__init__(kind)
        self.kind = kind


def urllib_transport(url, headers, body, timeout):
    """POSTs `body` and returns the response, whatever its status. A network failure raises TransportError."""
    try:
        request = urllib.request.Request(url, data=body, headers=headers, method='POST')
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return Response(response.status, tuple(response.headers.items()), response.read())
    except urllib.error.HTTPError as error:
        try:
            with error:
                return Response(error.code, tuple(error.headers.items()), error.read())
        except (http.client.HTTPException, OSError, ValueError) as read_error:
            raise TransportError(type(read_error).__name__) from None
    except urllib.error.URLError as error:
        # The underlying error (DNS, TLS, refused) is more telling than URLError, and its class is enough
        reason = error.reason
        kind = type(reason).__name__ if isinstance(reason, BaseException) else type(error).__name__
        raise TransportError(kind) from None
    except (http.client.HTTPException, OSError, ValueError) as error:
        raise TransportError(type(error).__name__) from None


class Client:
    def __init__(self, base_url, origin, transport, timeout, clock=time.monotonic):
        self.url = base_url.rstrip('/') + CHAT_PATH
        self.origin = origin
        self.transport = transport
        self.timeout = timeout
        self.clock = clock

    def chat(self, language, conversation_id=None):
        """One message; returns (response, elapsed milliseconds). Raises TransportError."""
        payload = {'message': QUESTIONS[language], 'page_language': language}
        if conversation_id is not None:
            payload['conversation_id'] = conversation_id
        headers = {
            'Content-Type': 'application/json',
            'Accept': 'application/json',
            'Origin': self.origin,
            'User-Agent': USER_AGENT,
        }
        started = self.clock()
        response = self.transport(self.url, headers, json.dumps(payload).encode('utf-8'), self.timeout)
        return response, round((self.clock() - started) * 1000)


def _json_body(response):
    try:
        data = json.loads(response.body.decode('utf-8'))
    except (UnicodeDecodeError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _valid_uuid(value):
    try:
        return isinstance(value, str) and str(uuid.UUID(value)) == value.lower()
    except ValueError:
        return False


def _no_store(response):
    values = response.header_values('Cache-Control')
    return len(values) == 1 and values[0].strip().lower() == 'no-store'


def _static_reply_problems(data, reason, language):
    """What is wrong with a static reply's body, as short labels; empty when nothing is."""
    if data is None:
        return ['body is not a JSON object']
    problems = []
    if data.get('reason') != str(reason):
        problems.append(f'reason={_printable_reason(data.get("reason"))}, expected {reason}')
    # From phase 6 `budget_reached` has variants, picked from a message id the probe does not choose (AD-4)
    if data.get('answer') not in texts_for(reason, language):
        problems.append('answer is not the catalog text')
    return problems


def _printable_reason(value):
    # A reason is one of a closed set; anything else might be text, so it is not printed
    if value is None:
        return None
    return value if isinstance(value, str) and value in {str(reason) for reason in Reason} else 'other'


def _error_line(error, out):
    out(f'error={error.kind}')
    out('FAIL: no HTTP response')
    return 1


def probe(client, expect, language, out=print):
    """One message; PASS when the reply is the one `expect` names. Returns the exit code."""
    expect = Reason(expect)
    try:
        response, elapsed_ms = client.chat(language)
    except TransportError as error:
        return _error_line(error, out)
    data = _json_body(response)
    reason = _printable_reason(data.get('reason')) if data else None
    conversation_id = data.get('conversation_id') if data else None
    problems = []
    if response.status != 200:
        problems.append(f'status={response.status}, expected 200')
    if expect in STATIC_REASONS:
        problems += _static_reply_problems(data, expect, language)
        answer_field = (
            f'answer_matches_catalog={data is not None and data.get("answer") in texts_for(expect, language)}'
        )
    else:
        answer = data.get('answer') if data else None
        if data is None:
            problems.append('body is not a JSON object')
        elif reason != str(expect):
            problems.append(f'reason={reason}, expected {expect}')
        if not (isinstance(answer, str) and answer.strip()):
            problems.append('answer is empty')
        answer_field = f'answer_length={len(answer) if isinstance(answer, str) else 0}'
    if not _valid_uuid(conversation_id):
        problems.append('conversation_id is not a UUID')
        conversation_id = None
    no_store = _no_store(response)
    if not no_store:
        problems.append('Cache-Control is not exactly one no-store')
    cors = response.header_values('Access-Control-Allow-Origin') == [client.origin]
    if not cors:
        problems.append('Access-Control-Allow-Origin does not echo the origin')
    out(
        f'probe status={response.status} reason={reason} language={language} {answer_field} '
        f'no_store={no_store} cors={cors} elapsed_ms={elapsed_ms} conversation_id={conversation_id}'
    )
    return _verdict(problems, out)


def burst(client, language, limit, maximum, expect_admitted, wall_clock=time.time, out=print):
    """Messages in one conversation until the first 429 plus one confirming request. Returns the exit code.

    Every request must fall in the 20-minute window the first one fell in: a burst that crosses a boundary counts
    in two windows and proves nothing.
    """
    expect_admitted = Reason(expect_admitted)
    now = wall_clock()
    window = int(now // WINDOW_SECONDS)
    out(f'burst limit={limit} max={maximum} window_left_s={int((window + 1) * WINDOW_SECONDS - now)}')
    conversation_id = None
    admitted = 0
    refused = []
    problems = []
    number = 0
    # `maximum` bounds the search for the first 429; the confirming request after it is always sent
    while len(refused) < 2:
        number += 1
        if not refused and number > maximum:
            problems.append(f'no 429 within {maximum} requests')
            break
        try:
            response, elapsed_ms = client.chat(language, conversation_id)
        except TransportError as error:
            out(f'{number} error={error.kind}')
            problems.append('no HTTP response')
            break
        if int(wall_clock() // WINDOW_SECONDS) != window:
            out(f'{number} status={response.status} elapsed_ms={elapsed_ms}')
            problems.append('window rolled over, rerun')
            break
        data = _json_body(response)
        reason = _printable_reason(data.get('reason')) if data else None
        if response.status == 200:
            out(f'{number} status=200 reason={reason} elapsed_ms={elapsed_ms}')
            if refused:
                problems.append('a 200 after a 429')
                break
            if reason != str(expect_admitted):
                # Stops at once: with Clio on by mistake, every admitted request would cost a model call
                problems.append(f'admitted reply reason={reason}, expected {expect_admitted}')
                break
            replied_id = data.get('conversation_id')
            if not _valid_uuid(replied_id) or (conversation_id is not None and replied_id != conversation_id):
                problems.append('admitted reply did not keep the conversation id')
                break
            conversation_id = replied_id
            admitted += 1
        elif response.status == 429:
            retry_after = response.header_values('Retry-After')
            retry_value = retry_after[0].strip() if len(retry_after) == 1 else ''
            retry_ok = retry_value.isascii() and retry_value.isdigit() and int(retry_value) > 0
            out(
                f'{number} status=429 reason={reason} retry_after={retry_value if retry_ok else "invalid"} '
                f'elapsed_ms={elapsed_ms}'
            )
            malformed = _static_reply_problems(data, Reason.RATE_LIMITED, language)
            if not retry_ok:
                malformed.append('Retry-After is not a positive integer')
            # The widget reads Retry-After from another origin: CORS must allow the page and expose the header
            if response.header_values('Access-Control-Allow-Origin') != [client.origin]:
                malformed.append('Access-Control-Allow-Origin does not echo the origin')
            exposed = {
                name.strip().lower()
                for value in response.header_values('Access-Control-Expose-Headers')
                for name in value.split(',')
            }
            if 'retry-after' not in exposed:
                malformed.append('Access-Control-Expose-Headers does not include retry-after')
            if malformed:
                problems.append('malformed 429: ' + '; '.join(malformed))
                break
            refused.append(int(retry_value))
        else:
            out(f'{number} status={response.status} reason={reason} elapsed_ms={elapsed_ms}')
            problems.append(f'unexpected status {response.status}')
            break
    if not problems and admitted > limit:
        problems.append(f'admitted={admitted}, more than the limit of {limit}')
    out(
        f'burst admitted={admitted} rate_limited={len(refused)} '
        f'retry_after={refused[0] if refused else None} conversation_id={conversation_id}'
    )
    if not problems and admitted < limit:
        out(
            f'note: {limit - admitted} requests of this window (or the day) were used before the burst; '
            'rerun in a fresh 20-minute window for a full record'
        )
    return _verdict(problems, out)


def _verdict(problems, out):
    if problems:
        out('FAIL: ' + '; '.join(problems))
        return 1
    out('PASS')
    return 0


def _positive_int(value):
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError('must be a positive integer')
    return number


def build_parser():
    parser = argparse.ArgumentParser(description='Prove the kill switch, the spending cap and the rate limit.')
    commands = parser.add_subparsers(dest='command', required=True)
    for name, help_text in (('probe', 'one message, checked'), ('burst', 'messages until the rate limit refuses')):
        command = commands.add_parser(name, help=help_text)
        command.add_argument('--url', required=True, help='the API base URL, e.g. https://api.example.com')
        command.add_argument(
            '--origin', default=DEFAULT_ORIGIN, help=f'the page origin sent (default {DEFAULT_ORIGIN})'
        )
        command.add_argument('--language', choices=sorted(QUESTIONS), default='en')
        command.add_argument('--timeout', type=float, default=30.0, help='seconds per request (default 30)')
    probe_command = commands.choices['probe']
    probe_command.add_argument(
        '--expect', required=True, choices=[str(Reason.ANSWERED)] + [str(reason) for reason in STATIC_REASONS]
    )
    burst_command = commands.choices['burst']
    burst_command.add_argument('--limit', type=_positive_int, default=DEFAULT_LIMIT, help='the 20-minute limit')
    burst_command.add_argument('--max', type=_positive_int, default=DEFAULT_LIMIT + 5, help='requests at most')
    burst_command.add_argument(
        '--expect-admitted',
        default=str(Reason.DISABLED),
        choices=[str(Reason.ANSWERED)] + [str(reason) for reason in STATIC_REASONS],
        help='the reason of every admitted reply (default disabled: Clio off, so nothing calls the model)',
    )
    return parser


def main(argv=None, transport=urllib_transport, wall_clock=time.time, monotonic=time.monotonic):
    args = build_parser().parse_args(argv)
    client = Client(args.url, args.origin, transport, args.timeout, clock=monotonic)
    if args.command == 'probe':
        return probe(client, args.expect, args.language)
    return burst(client, args.language, args.limit, args.max, args.expect_admitted, wall_clock=wall_clock)


if __name__ == '__main__':
    sys.exit(main())
