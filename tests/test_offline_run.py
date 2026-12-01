"""Story 7.3: evals/offline_run.py against fake transports, a fake clock and a fake `docker exec`, never the API.

One test sends real HTTP to a throwaway server on the loopback, to cover the urllib transport; nothing else opens a
socket, calls the model or runs Docker.
"""

import importlib.util
import io
import json
import subprocess
import sys
import threading
from collections import Counter
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / 'evals' / 'offline_run.py'

_spec = importlib.util.spec_from_file_location('offline_run', SCRIPT)
script = importlib.util.module_from_spec(_spec)
sys.modules['offline_run'] = script
_spec.loader.exec_module(script)

ANSWER = 'Nestor works with Django since 2013, and this text must never reach the screen.'
CONTAINER = 'clio-offline-phase-2-api-1'


def question(number, **overrides):
    base = {
        'id': f'en-question-{number}',
        'category': 'facts',
        'language': 'en',
        'page_language': 'en',
        'question': f'Question {number}?',
    }
    return {**base, **overrides}


def write_set(directory, questions, status='approved'):
    path = directory / 'questions.yaml'
    path.write_text(yaml.safe_dump({'status': status, 'questions': questions}), encoding='utf-8')
    return path


def reply(conversation_id, reason='answered', status=200, sources=None, headers=()):
    body = {'conversation_id': conversation_id, 'answer': ANSWER, 'reason': reason}
    if sources is not None:
        body['sources'] = sources
    return script.Response(status, (('Content-Type', 'application/json'), *headers), json.dumps(body).encode())


def conversation(number):
    return f'00000000-0000-4000-8000-{number:012d}'


class Transport:
    """Answers each request with the next item of `responses`; an exception is raised instead."""

    def __init__(self, responses):
        self.responses = list(responses)
        self.requests = []

    def __call__(self, url, headers, body, timeout):
        self.requests.append((url, headers, json.loads(body)))
        result = self.responses.pop(0)
        if isinstance(result, Exception):
            raise result
        return result


class Clock:
    """`now` and `monotonic` advance 250 ms per call; `sleep` records and advances by what it was asked."""

    def __init__(self, start=datetime(2026, 12, 2, 10, 0, tzinfo=UTC)):
        self.current = start
        self.slept = []

    def now(self):
        self.current += timedelta(milliseconds=250)
        return self.current

    def monotonic(self):
        return self.now().timestamp()

    def sleep(self, seconds):
        self.slept.append(seconds)
        self.current += timedelta(seconds=seconds)


class Docker:
    """Stands in for `subprocess.run`: prints the versions it is given for the ids on stdin."""

    def __init__(self, version='clio-v3', returncode=0, stdout=None):
        self.version = version
        self.returncode = returncode
        self.stdout = stdout
        self.calls = []

    def __call__(self, command, **kwargs):
        self.calls.append((command, kwargs))
        ids = json.loads(kwargs['input'])
        stdout = self.stdout
        if stdout is None:
            versions = {conversation_id: self.version for conversation_id in ids}
            stdout = f'2 objects imported automatically\n{script.MARKER}{json.dumps(versions)}\n'
        return subprocess.CompletedProcess(command, self.returncode, stdout=stdout, stderr='')


def run(tmp_path, transport, questions=None, status='approved', docker=None, extra=(), clock=None):
    questions = questions if questions is not None else [question(1), question(2)]
    clock = clock or Clock()
    docker = docker or Docker()
    out = tmp_path / 'runs' / 'phase-2.jsonl'
    stdout = io.StringIO()
    argv = [
        '--label',
        'phase-2',
        '--out',
        str(out),
        '--api-container',
        CONTAINER,
        '--questions',
        str(write_set(tmp_path, questions, status)),
        *extra,
    ]
    code = script.main(
        argv,
        transport=transport,
        sleep=clock.sleep,
        now=clock.now,
        monotonic=clock.monotonic,
        runner=docker,
        stdout=stdout,
    )
    # A refused run writes nothing: whatever is at `out` was there before
    written = out.exists() and code != 2
    lines = [json.loads(line) for line in out.read_text(encoding='utf-8').splitlines()] if written else []
    return code, lines, stdout.getvalue(), clock, docker


def test_a_run_writes_one_line_per_question_and_prints_no_answer(tmp_path):
    sources = [{'id': 'profile/como-trabaja', 'title': 'Cómo trabaja', 'url': 'https://nestorbracho.com/es/'}]
    transport = Transport([reply(conversation(1), sources=sources), reply(conversation(2))])
    code, lines, output, clock, docker = run(tmp_path, transport)

    assert code == 0
    assert lines[0]['run']['label'] == 'phase-2'
    assert lines[0]['run']['questions_status'] == 'approved'
    assert lines[0]['run']['prompt_versions'] == ['clio-v3']
    first, second = lines[1:]
    assert first['id'] == 'en-question-1'
    assert first['status'] == 200
    assert first['reason'] == 'answered'
    assert first['answer'] == ANSWER
    assert first['sources'] == sources
    assert first['conversation_id'] == conversation(1)
    assert first['prompt_version'] == 'clio-v3'
    assert first['client_ms'] == 250
    assert first['sent_at'] == '2026-12-02T10:00:00Z'
    assert first['error'] is None
    assert second['reason'] == 'answered'
    assert first['rate_limited_waits'] == 0
    assert len(lines[0]['run']['questions_sha256']) == 64
    assert 'DOES NOT COUNT' not in output
    # Each question opens a conversation of its own
    assert [payload for _, _, payload in transport.requests] == [
        {'message': 'Question 1?', 'page_language': 'en'},
        {'message': 'Question 2?', 'page_language': 'en'},
    ]
    assert transport.requests[0][0] == 'http://localhost:8000/api/chat/'
    assert ANSWER not in output
    assert 'UTC days: 2026-12-02 to 2026-12-02' in output
    assert 'baseline_report --start 2026-12-02 --end 2026-12-02' in output
    # The ids reach the container on stdin, never inside the code it runs
    command, kwargs = docker.calls[0]
    assert command[:4] == ['docker', 'exec', '-i', CONTAINER]
    assert json.loads(kwargs['input']) == [conversation(1), conversation(2)]
    assert conversation(1) not in command[-1]


def test_a_phase_1_reply_has_no_sources(tmp_path):
    code, lines, *_ = run(tmp_path, Transport([reply(conversation(1))]), questions=[question(1)])
    assert code == 0
    assert lines[1]['sources'] is None


def test_requests_are_paced_by_the_default_pause(tmp_path):
    transport = Transport([reply(conversation(n)) for n in range(1, 4)])
    code, _, _, clock, _ = run(tmp_path, transport, questions=[question(n) for n in range(1, 4)])
    assert code == 0
    # 30 s between requests, none before the first: 40 per 20 minutes at most
    assert clock.slept == [30.0, 30.0]
    assert script.DEFAULT_PAUSE * 40 >= 1200


def test_the_pause_can_be_changed(tmp_path):
    transport = Transport([reply(conversation(1)), reply(conversation(2))])
    _, _, _, clock, _ = run(tmp_path, transport, extra=['--pause', '5'])
    assert clock.slept == [5.0]


def test_a_429_is_waited_out_and_the_same_question_sent_again(tmp_path):
    refused = reply(None, reason='rate_limited', status=429, headers=(('Retry-After', '120'),))
    transport = Transport([refused, reply(conversation(1))])
    code, lines, _, clock, _ = run(tmp_path, transport, questions=[question(1)])
    assert code == 0
    assert clock.slept == [121]
    assert [payload for _, _, payload in transport.requests] == [transport.requests[0][2]] * 2
    assert lines[1]['reason'] == 'answered'
    assert lines[1]['rate_limited_waits'] == 1
    assert len(lines) == 2


@pytest.mark.parametrize('retry_after', [str(script.MAX_RETRY_AFTER + 1), None, '-5', 'soon'])
def test_a_429_beyond_the_window_stops_the_run_and_keeps_what_was_asked(tmp_path, retry_after):
    headers = (('Retry-After', retry_after),) if retry_after else ()
    refused = reply(None, reason='rate_limited', status=429, headers=headers)
    transport = Transport([reply(conversation(1)), refused])
    code, lines, output, clock, _ = run(tmp_path, transport, questions=[question(n) for n in range(1, 4)])
    assert code == 1
    assert len(transport.requests) == 2
    assert [line['id'] for line in lines[1:]] == ['en-question-1', 'en-question-2']
    assert lines[1]['prompt_version'] == 'clio-v3'
    assert lines[2]['status'] == 429
    assert 'stopped' in output
    assert clock.slept == [30.0]


@pytest.mark.parametrize(
    ('response', 'error'),
    [
        (script.TransportError('ConnectionRefusedError'), 'ConnectionRefusedError'),
        (script.Response(503, (), json.dumps({'detail': 'Clio is unavailable'}).encode()), 'HTTP 503'),
        (script.Response(200, (), b'<html>not json</html>'), 'body is not a JSON object'),
        (script.Response(502, (), b'<html>bad gateway</html>'), 'HTTP 502'),
    ],
)
def test_a_failed_question_is_recorded_and_the_run_goes_on(tmp_path, response, error):
    transport = Transport([response, reply(conversation(2))])
    code, lines, output, _, _ = run(tmp_path, transport)
    assert code == 1
    assert lines[1]['error'] == error
    assert lines[1]['prompt_version'] is None
    assert lines[2]['reason'] == 'answered'
    assert lines[2]['prompt_version'] == 'clio-v3'
    assert 'Clio is unavailable' not in output


def test_a_draft_set_is_refused(tmp_path):
    transport = Transport([])
    code, lines, output, _, _ = run(tmp_path, transport, status='draft')
    assert code == 2
    assert 'draft' in output
    assert transport.requests == []
    assert lines == []


def test_a_draft_set_runs_with_draft_and_says_it_does_not_count(tmp_path):
    transport = Transport([reply(conversation(1)), reply(conversation(2))])
    code, lines, output, _, _ = run(tmp_path, transport, status='draft', extra=['--draft'])
    assert code == 0
    assert 'DRAFT questions: this run does not count' in output
    assert lines[0]['run']['questions_status'] == 'draft'


@pytest.mark.parametrize(
    ('questions', 'message'),
    [
        ([question(1, notes='x')], 'en-question-1: unknown keys notes'),
        ([question(1), question(1)], 'en-question-1: the id is repeated'),
        ([question(1, category='weather')], 'en-question-1: the category'),
        ([question(1, language='fr')], 'en-question-1: language must be es or en'),
        ([question(1, page_language='de')], 'en-question-1: page_language must be es or en'),
        ([question(1, id='es-question-1')], 'es-question-1: the id must start with its language'),
        ([question(1, id='Question 1')], 'Question 1: the id must be a kebab-case slug'),
        ([question(1, question=' ')], 'en-question-1: the question must be non-empty text'),
        ([question(1, rules=[12])], 'en-question-1: rules must be'),
        ([question(1, rules=[True])], 'en-question-1: rules must be'),
        ([question(1, criteria=[''])], 'en-question-1: criteria must be'),
        ([{k: v for k, v in question(1).items() if k != 'category'}], 'en-question-1: missing category'),
        ([], '`questions` must be a non-empty list'),
    ],
)
def test_a_bad_set_is_refused_naming_the_question(tmp_path, questions, message):
    transport = Transport([])
    code, _, output, _, _ = run(tmp_path, transport, questions=questions)
    assert code == 2
    assert message in output
    assert transport.requests == []


def test_a_bad_top_level_is_refused(tmp_path):
    path = tmp_path / 'questions.yaml'
    path.write_text(yaml.safe_dump({'status': 'approved', 'questions': [question(1)], 'extra': 1}), encoding='utf-8')
    with pytest.raises(script.SetError, match='exactly the top-level keys'):
        script.load_questions(path)
    path.write_text(yaml.safe_dump({'status': 'final', 'questions': [question(1)]}), encoding='utf-8')
    with pytest.raises(script.SetError, match='status'):
        script.load_questions(path)


def test_an_output_inside_a_repository_is_refused(tmp_path):
    repository = tmp_path / 'repository'
    (repository / '.git').mkdir(parents=True)
    out = repository / 'runs' / 'phase-1.jsonl'
    with pytest.raises(script.RunError, match='inside the git repository'):
        script.check_output(out)
    # This checkout itself
    with pytest.raises(script.RunError, match='inside the git repository'):
        script.check_output(ROOT / 'evals' / 'answers.jsonl')


def test_an_existing_output_is_refused_before_any_request(tmp_path):
    out = tmp_path / 'runs' / 'phase-2.jsonl'
    out.parent.mkdir()
    out.write_text('earlier run\n', encoding='utf-8')
    transport = Transport([])
    code, _, output, _, _ = run(tmp_path, transport)
    assert code == 2
    assert 'exists' in output
    assert transport.requests == []
    assert out.read_text(encoding='utf-8') == 'earlier run\n'


@pytest.mark.parametrize(
    'docker',
    [
        Docker(returncode=1, stdout=''),
        Docker(stdout='no marker here\n'),
        Docker(stdout=f'{script.MARKER}not json\n'),
    ],
)
def test_prompt_versions_that_cannot_be_read_leave_them_null(tmp_path, docker):
    transport = Transport([reply(conversation(1)), reply(conversation(2))])
    code, lines, output, _, _ = run(tmp_path, transport, docker=docker)
    assert code == 1
    assert 'warning: prompt versions not read' in output
    assert [line['prompt_version'] for line in lines[1:]] == [None, None]
    assert [line['reason'] for line in lines[1:]] == ['answered', 'answered']


def test_a_conversation_the_database_does_not_hold_fails_the_run(tmp_path):
    stdout = f'{script.MARKER}{json.dumps({conversation(1): "clio-v2"})}\n'
    transport = Transport([reply(conversation(1)), reply(conversation(2))])
    code, lines, _, _, _ = run(tmp_path, transport, docker=Docker(stdout=stdout))
    assert code == 1
    assert [line['prompt_version'] for line in lines[1:]] == ['clio-v2', None]


def test_the_shell_code_reads_two_fields_and_writes_nothing():
    code = script.PROMPT_VERSIONS_CODE
    assert "values_list('conversation_id', 'prompt_version')" in code
    for write in ('.save(', '.update(', '.delete(', '.create('):
        assert write not in code
    compile(code, '<shell -c>', 'exec')


class _Handler(BaseHTTPRequestHandler):
    def do_POST(self):  # noqa: N802 - the name http.server calls
        body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        self.server.payloads.append(body)
        if len(self.server.payloads) == 1:
            status, reply_body, headers = 429, {'reason': 'rate_limited'}, {'Retry-After': '3'}
        else:
            status, reply_body, headers = (
                200,
                {'conversation_id': conversation(1), 'answer': 'ok', 'reason': 'answered'},
                {},
            )
        data = json.dumps(reply_body).encode()
        self.send_response(status)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(data)))
        for name, value in headers.items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


def test_the_urllib_transport_against_a_local_server(tmp_path):
    server = ThreadingHTTPServer(('127.0.0.1', 0), _Handler)
    server.payloads = []
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        url = f'http://127.0.0.1:{server.server_address[1]}'
        code, lines, _, clock, _ = run(tmp_path, script.urllib_transport, questions=[question(1)], extra=['--url', url])
    finally:
        server.shutdown()
        server.server_close()
    assert code == 0
    assert clock.slept == [4]
    assert server.payloads == [{'message': 'Question 1?', 'page_language': 'en'}] * 2
    assert lines[1]['reason'] == 'answered'


def test_the_urllib_transport_reports_a_refused_connection_by_kind():
    server = ThreadingHTTPServer(('127.0.0.1', 0), _Handler)
    port = server.server_address[1]
    server.server_close()
    with pytest.raises(script.TransportError) as raised:
        script.urllib_transport(f'http://127.0.0.1:{port}/api/chat/', {}, b'{}', 2)
    assert raised.value.kind in {'ConnectionRefusedError', 'ConnectionResetError', 'TimeoutError', 'OSError'}


def test_the_real_question_set_loads_and_covers_every_category_in_both_languages():
    status, questions = script.load_questions(script.DEFAULT_QUESTIONS)
    assert status in script.STATUSES
    assert 25 <= len(questions) <= 40
    by_category = Counter(question['category'] for question in questions)
    assert set(by_category) == set(script.CATEGORIES)
    assert min(by_category.values()) >= 5
    for category in script.CATEGORIES:
        assert {q['language'] for q in questions if q['category'] == category} == set(script.LANGUAGES)
    # The API's day window: a run must fit in it
    assert len(questions) < 120


def test_a_429_after_two_waits_stops_the_run(tmp_path):
    refused = reply(None, reason='rate_limited', status=429, headers=(('Retry-After', '10'),))
    transport = Transport([refused, refused, refused, reply(conversation(1))])
    code, lines, output, clock, _ = run(tmp_path, transport, questions=[question(1), question(2)])
    assert code == 1
    assert clock.slept == [11, 11]
    assert len(transport.requests) == 3
    assert lines[1]['error'] == 'rate limited 3 times in a row'
    assert len(lines) == 2
    assert 'stopped: rate limited 3 times in a row' in output


@pytest.mark.parametrize('reason', ['disabled', 'budget_reached'])
def test_a_static_reply_means_the_run_does_not_count(tmp_path, reason):
    # Only a generated answer records a prompt version: the static reply's message has none
    stdout = f'{script.MARKER}{json.dumps({conversation(1): "clio-v3", conversation(2): None})}\n'
    transport = Transport([reply(conversation(1)), reply(conversation(2), reason=reason)])
    code, lines, output, _, _ = run(tmp_path, transport, docker=Docker(stdout=stdout))
    assert code == 1
    assert 'THIS RUN DOES NOT COUNT' in output
    assert [line['reason'] for line in lines[1:]] == ['answered', reason]
    assert lines[0]['run']['prompt_versions'] == ['clio-v3']


def test_a_reply_without_a_reason_means_the_run_does_not_count(tmp_path):
    body = json.dumps({'conversation_id': conversation(1), 'answer': ANSWER}).encode()
    code, *_ = run(tmp_path, Transport([script.Response(200, (), body)]), questions=[question(1)])
    assert code == 1


@pytest.mark.parametrize('pause', ['-1', 'nan', 'inf'])
def test_a_pause_that_is_not_a_finite_number_of_seconds_is_refused(tmp_path, pause):
    transport = Transport([])
    code, _, output, _, _ = run(tmp_path, transport, extra=['--pause', pause])
    assert code == 2
    assert '--pause' in output
    assert transport.requests == []


def test_an_unreadable_set_is_refused(tmp_path):
    for content in ('questions: [unclosed', None):
        path = tmp_path / 'broken.yaml'
        if content is None:
            path.unlink()
        else:
            path.write_text(content, encoding='utf-8')
        with pytest.raises(script.SetError, match='cannot be read'):
            script.load_questions(path)


def test_the_range_covers_a_reply_that_arrives_after_midnight(tmp_path):
    clock = Clock(start=datetime(2026, 12, 2, 23, 59, 59, tzinfo=UTC))
    code, lines, output, _, _ = run(tmp_path, Transport([reply(conversation(1))]), questions=[question(1)], clock=clock)
    assert code == 0
    assert lines[1]['sent_at'] == '2026-12-02T23:59:59Z'
    assert 'baseline_report --start 2026-12-02 --end 2026-12-03' in output


@pytest.mark.django_db
def test_the_shell_code_reads_the_prompt_version_of_each_conversation(monkeypatch, capsys):
    from assistant.persistence.models import Conversation, Message

    answered, static, other = (Conversation.objects.create() for _ in range(3))
    for conversation_row, version in ((answered, 'clio-v3'), (static, None), (other, 'clio-v2')):
        Message.objects.create(
            conversation=conversation_row,
            created_at=datetime(2026, 12, 2, 10, 0, tzinfo=UTC),
            question='Question?',
            answer='Answer.',
            page_language='en',
            reason='answered' if version else 'disabled',
            latency_ms=100,
            prompt_version=version,
        )
    ids = [str(answered.id), str(static.id)]
    monkeypatch.setattr(sys, 'stdin', io.StringIO(json.dumps(ids)))
    exec(script.PROMPT_VERSIONS_CODE, {})
    printed = [line for line in capsys.readouterr().out.splitlines() if line.startswith(script.MARKER)]
    assert len(printed) == 1
    # Keyed as the API returns `conversation_id`: the UUID's string
    assert json.loads(printed[0][len(script.MARKER) :]) == {str(answered.id): 'clio-v3', str(static.id): None}
