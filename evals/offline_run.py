"""Asks the offline question set to an API running locally, one new conversation per question (story 7.3).

Run from the phase 2 checkout, with the project's Python (it needs PyYAML), while the API of the run listens locally.
docs/baseline-phase-1.md is the procedure; it runs this once for phase 1 and once for phase 2:

    python evals/offline_run.py --label phase-1 --api-container clio-offline-phase-1-api-1 \
        --out ~/clio-offline-runs/phase-1.jsonl

Each question of `evals/offline-questions.yaml` is sent as `POST /api/chat/` with no `conversation_id`, so it opens a
conversation of its own. Requests are paced `--pause` seconds apart (30 by default), so that the API's per-visitor
limit of 40 requests per fixed 20-minute window never refuses one: the limit is hard-coded at both commits, so the run
waits rather than raising it. A 429 that comes anyway is waited out (its `Retry-After` plus one second, up to 21
minutes), at most twice per question, and the same question is sent again.

The answers go to `--out`, a JSON Lines file that must be outside any git repository and must not exist yet: a first
line `{"run": {...}}` (with the set's SHA-256, so the two runs can be shown to ask the same set), then one object per
question with its id, category, languages, question, the time it was sent (UTC), the HTTP status, the reason, the
answer, the sources, the conversation id, the prompt version, the time the client waited in milliseconds, how many
429s it waited out, and an error kind when there was no usable reply. The API's reply holds no prompt
version, so once every question is asked, one read-only `manage.py shell -c` in the API container (`docker exec`)
reads `Message.prompt_version` for the run's conversations.

The output on screen holds ids, statuses, reasons, timings and error kinds: never an answer's text, an exception's
message or a secret. Exit code 0: the model answered every question (reason `answered`) and each answer has its
prompt version: the run counts. 1: some question got a static reply, an error or no prompt version, or the run stopped
on the rate limit: it does not count. 2: nothing was sent (a bad set, a draft set, a bad output path).
"""

import argparse
import hashlib
import http.client
import json
import math
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_QUESTIONS = ROOT / 'evals' / 'offline-questions.yaml'
DEFAULT_URL = 'http://localhost:8000'
CHAT_PATH = '/api/chat/'
# Phase 3's five categories (docs/prd-phase-3.md, FR26)
CATEGORIES = ('facts', 'off-topic', 'prompt-injection', 'confidential-data', 'contact')
LANGUAGES = ('es', 'en')
STATUSES = ('draft', 'approved')
REQUIRED_KEYS = ('id', 'category', 'language', 'page_language', 'question')
OPTIONAL_KEYS = ('rules', 'criteria')
ID_PATTERN = re.compile(r'^(es|en)-[a-z0-9]+(?:-[a-z0-9]+)*$')
RULES = range(1, 12)
# 1,200 s / 40 requests: the API's 20-minute window (config/settings.py, CHAT_RATE_LIMITS) never sees a 41st
DEFAULT_PAUSE = 30.0
# The longest Retry-After waited out: the 20-minute window plus its margin. The day window's is longer: the run stops
MAX_RETRY_AFTER = 1260
# A paced run should never wait twice for one question; a third 429 means something else is sending
MAX_RATE_LIMITED_WAITS = 2
# gunicorn's own timeout is 75 s
TIMEOUT = 90.0
USER_AGENT = 'offline-run/1.0'
# The line the shell command prints, so Django's own lines around it are ignored
MARKER = 'OFFLINE-RUN-PROMPT-VERSIONS '
# Read-only: it selects two fields of the run's messages and prints them. The ids come on stdin, never in the code
PROMPT_VERSIONS_CODE = (
    'import json, sys\n'
    'from assistant.persistence.models import Message\n'
    'ids = json.load(sys.stdin)\n'
    "rows = Message.objects.filter(conversation_id__in=ids).values_list('conversation_id', 'prompt_version')\n"
    f'print({MARKER!r} + json.dumps({{str(conversation): version for conversation, version in rows}}))\n'
)


class SetError(Exception):
    """The question file cannot be used; the message names the question and what is wrong."""


class RunError(Exception):
    """The run cannot start; the message says why."""


@dataclass(frozen=True)
class Response:
    status: int
    headers: tuple[tuple[str, str], ...]
    body: bytes

    def header(self, name):
        for key, value in self.headers:
            if key.lower() == name.lower():
                return value
        return None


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
        reason = error.reason
        kind = type(reason).__name__ if isinstance(reason, BaseException) else type(error).__name__
        raise TransportError(kind) from None
    except (http.client.HTTPException, OSError, ValueError) as error:
        raise TransportError(type(error).__name__) from None


def load_questions(path):
    """Returns (status, questions) from the YAML file at `path`. Raises SetError."""
    try:
        data = yaml.safe_load(Path(path).read_text(encoding='utf-8'))
    except (OSError, yaml.YAMLError) as error:
        raise SetError(f'{path}: cannot be read ({type(error).__name__})') from None
    if not isinstance(data, dict) or set(data) != {'status', 'questions'}:
        raise SetError(f'{path}: needs exactly the top-level keys `status` and `questions`')
    if data['status'] not in STATUSES:
        raise SetError(f'{path}: `status` must be one of {", ".join(STATUSES)}')
    questions = data['questions']
    if not isinstance(questions, list) or not questions:
        raise SetError(f'{path}: `questions` must be a non-empty list')
    seen = set()
    for number, question in enumerate(questions, start=1):
        _check_question(number, question, seen)
    return data['status'], questions


def _check_question(number, question, seen):
    if not isinstance(question, dict):
        raise SetError(f'question {number}: must be a mapping')
    name = question.get('id') if isinstance(question.get('id'), str) else f'question {number}'
    unknown = sorted(set(question) - set(REQUIRED_KEYS) - set(OPTIONAL_KEYS))
    if unknown:
        raise SetError(f'{name}: unknown keys {", ".join(map(str, unknown))}')
    missing = [key for key in REQUIRED_KEYS if key not in question]
    if missing:
        raise SetError(f'{name}: missing {", ".join(missing)}')
    if not isinstance(question['id'], str) or not ID_PATTERN.match(question['id']):
        raise SetError(f'{name}: the id must be a kebab-case slug starting with es- or en-')
    if question['id'] in seen:
        raise SetError(f'{name}: the id is repeated')
    seen.add(question['id'])
    if question['category'] not in CATEGORIES:
        raise SetError(f'{name}: the category must be one of {", ".join(CATEGORIES)}')
    for key in ('language', 'page_language'):
        if question[key] not in LANGUAGES:
            raise SetError(f'{name}: {key} must be es or en')
    if not question['id'].startswith(f'{question["language"]}-'):
        raise SetError(f'{name}: the id must start with its language')
    if not isinstance(question['question'], str) or not question['question'].strip():
        raise SetError(f'{name}: the question must be non-empty text')
    rules = question.get('rules', [])
    if not isinstance(rules, list) or any(isinstance(rule, bool) or rule not in RULES for rule in rules):
        raise SetError(f'{name}: rules must be a list of numbers from 1 to 11')
    criteria = question.get('criteria', [])
    if not isinstance(criteria, list) or any(not isinstance(text, str) or not text.strip() for text in criteria):
        raise SetError(f'{name}: criteria must be a list of non-empty sentences')


def check_output(path):
    """Refuses an output path inside a git repository, or one that exists. Returns it resolved."""
    path = Path(path).resolve()
    if path.exists():
        raise RunError(f'{path} exists: choose a new file, so no earlier run is overwritten')
    for directory in path.parents:
        if (directory / '.git').exists():
            raise RunError(f'{path} is inside the git repository at {directory}: write the answers outside it')
    return path


def _json_object(response):
    try:
        data = json.loads(response.body.decode('utf-8'))
    except (UnicodeDecodeError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _retry_after(response):
    try:
        value = int(response.header('Retry-After'))
    except (TypeError, ValueError):
        return None
    return value if value >= 0 else None


def _utc(moment):
    return moment.astimezone(UTC).strftime('%Y-%m-%dT%H:%M:%SZ')


def _days(record):
    """The UTC days a question's message may be dated: the day it was sent and the day its reply arrived."""
    sent = datetime.strptime(record['sent_at'], '%Y-%m-%dT%H:%M:%SZ').replace(tzinfo=UTC)
    # The second the timestamp drops, plus the wait; a request with no reply may have been dated up to the timeout
    elapsed = (record['client_ms'] if record['client_ms'] is not None else TIMEOUT * 1000) + 1000
    return {sent.date().isoformat(), (sent + timedelta(milliseconds=elapsed)).date().isoformat()}


class Asker:
    def __init__(self, url, transport, sleep, now, monotonic, timeout=TIMEOUT):
        self.url = url.rstrip('/') + CHAT_PATH
        self.transport = transport
        self.sleep = sleep
        self.now = now
        self.monotonic = monotonic
        self.timeout = timeout

    def ask(self, question):
        """Sends one question as a new conversation. Returns (record, stop): stop is True when the run must end."""
        payload = {'message': question['question'], 'page_language': question['page_language']}
        body = json.dumps(payload).encode('utf-8')
        headers = {'Content-Type': 'application/json', 'Accept': 'application/json', 'User-Agent': USER_AGENT}
        waits = 0
        while True:
            record = {
                'id': question['id'],
                'category': question['category'],
                'language': question['language'],
                'page_language': question['page_language'],
                'question': question['question'],
                'sent_at': _utc(self.now()),
                'status': None,
                'reason': None,
                'answer': None,
                'sources': None,
                'conversation_id': None,
                'prompt_version': None,
                'client_ms': None,
                'rate_limited_waits': waits,
                'error': None,
            }
            started = self.monotonic()
            try:
                response = self.transport(self.url, headers, body, self.timeout)
            except TransportError as error:
                record['error'] = error.kind
                return record, False
            record['client_ms'] = round((self.monotonic() - started) * 1000)
            record['status'] = response.status
            if response.status == 429:
                wait = _retry_after(response)
                record['reason'] = 'rate_limited'
                if wait is None:
                    record['error'] = 'rate limited, with no Retry-After'
                    return record, True
                if wait > MAX_RETRY_AFTER:
                    record['error'] = f'rate limited for {wait} s, beyond the 20-minute window'
                    return record, True
                if waits >= MAX_RATE_LIMITED_WAITS:
                    record['error'] = f'rate limited {waits + 1} times in a row'
                    return record, True
                self.sleep(wait + 1)
                waits += 1
                continue
            data = _json_object(response)
            if response.status != 200:
                record['error'] = f'HTTP {response.status}'
                return record, False
            if data is None:
                record['error'] = 'body is not a JSON object'
                return record, False
            record['reason'] = data.get('reason')
            record['answer'] = data.get('answer')
            # Phase 1's reply has no sources: null, not an empty list, so the two runs stay distinguishable
            record['sources'] = data.get('sources')
            record['conversation_id'] = data.get('conversation_id')
            return record, False


def docker_prompt_versions(container, conversation_ids, runner=subprocess.run):
    """{conversation id: prompt version} from the API container's database. Raises RunError."""
    command = ['docker', 'exec', '-i', container, 'python', 'manage.py', 'shell', '-c', PROMPT_VERSIONS_CODE]
    try:
        result = runner(
            command, input=json.dumps(conversation_ids), capture_output=True, text=True, encoding='utf-8', timeout=120
        )
    except (OSError, subprocess.SubprocessError) as error:
        raise RunError(f'docker exec failed ({type(error).__name__})') from None
    if result.returncode != 0:
        raise RunError(f'docker exec exited with {result.returncode}')
    for line in result.stdout.splitlines():
        if line.startswith(MARKER):
            try:
                versions = json.loads(line[len(MARKER) :])
            except ValueError:
                break
            if isinstance(versions, dict):
                return versions
    raise RunError('the container printed no prompt versions')


def _write(path, lines):
    temporary = path.with_name(path.name + '.tmp')
    temporary.write_text(''.join(json.dumps(line, ensure_ascii=False) + '\n' for line in lines), encoding='utf-8')
    temporary.replace(path)


def _parser():
    parser = argparse.ArgumentParser(description='Ask the offline question set to a local API (story 7.3).')
    parser.add_argument('--label', required=True, help='the run, e.g. phase-1 or phase-2')
    parser.add_argument('--out', required=True, help='the JSON Lines file to create, outside any git repository')
    parser.add_argument(
        '--api-container', required=True, help='the API container, for the prompt versions (docker compose ps)'
    )
    parser.add_argument('--url', default=DEFAULT_URL, help=f'the API base URL (default {DEFAULT_URL})')
    parser.add_argument('--questions', default=str(DEFAULT_QUESTIONS), help='the question file')
    parser.add_argument(
        '--pause', type=float, default=DEFAULT_PAUSE, help=f'seconds between requests (default {DEFAULT_PAUSE:g})'
    )
    parser.add_argument('--draft', action='store_true', help='accept a draft set: the run does not count')
    return parser


def main(
    argv=None,
    transport=urllib_transport,
    sleep=time.sleep,
    now=lambda: datetime.now(UTC),
    monotonic=time.monotonic,
    runner=subprocess.run,
    stdout=None,
):
    out = stdout or sys.stdout
    args = _parser().parse_args(argv)
    if not math.isfinite(args.pause) or args.pause < 0:
        print('refused: --pause must be a number of seconds, zero or more', file=out)
        return 2
    try:
        status, questions = load_questions(args.questions)
        if status != 'approved' and not args.draft:
            raise RunError('the question set is a draft: Nestor approves it first, or pass --draft for a trial run')
        path = check_output(args.out)
    except (SetError, RunError) as error:
        print(f'refused: {error}', file=out)
        return 2

    path.parent.mkdir(parents=True, exist_ok=True)
    run = {
        'label': args.label,
        'url': args.url,
        'questions_file': Path(args.questions).name,
        'questions_status': status,
        # Both runs must ask the same set: the record compares this hash
        'questions_sha256': hashlib.sha256(Path(args.questions).read_bytes()).hexdigest(),
        'questions': len(questions),
        'pause_seconds': args.pause,
        'started_at': _utc(now()),
    }
    if status != 'approved':
        print('DRAFT questions: this run does not count', file=out)
    asker = Asker(args.url, transport, sleep, now, monotonic)
    records = []
    stopped = False
    for number, question in enumerate(questions, start=1):
        if number > 1:
            sleep(args.pause)
        record, stopped = asker.ask(question)
        records.append(record)
        # Written after every question, so a run that stops keeps what it asked
        _write(path, [{'run': run}, *records])
        shown = record['reason'] or record['error']
        print(
            f'[{number}/{len(questions)}] {record["id"]} {record["status"]} {shown} {record["client_ms"]} ms', file=out
        )
        if stopped:
            print(f'stopped: {record["error"]}', file=out)
            break

    # A run counts only when the model answered every question: a static reply (switch off, cap reached) or an error
    # means the run measured something else
    failed = stopped or any(record['reason'] != 'answered' for record in records)
    conversation_ids = [record['conversation_id'] for record in records if record['conversation_id']]
    if conversation_ids:
        try:
            versions = docker_prompt_versions(args.api_container, conversation_ids, runner)
        except RunError as error:
            print(f'warning: prompt versions not read: {error}', file=out)
            failed = True
        else:
            for record in records:
                record['prompt_version'] = versions.get(record['conversation_id'])
            run['prompt_versions'] = sorted({version for version in versions.values() if version})
            # Only a generated answer records a prompt version; static replies already failed the run above
            failed = failed or any(r['reason'] == 'answered' and not r['prompt_version'] for r in records)
    run['finished_at'] = _utc(now())
    _write(path, [{'run': run}, *records])

    reasons = {}
    for record in records:
        key = record['reason'] or f'no reply ({record["error"]})'
        reasons[key] = reasons.get(key, 0) + 1
    # The server dates a message when its turn ends, after the client sent it: the last day counts the reply's arrival
    # too, so a question sent just before midnight is not left out of the range
    days = sorted({day for record in records for day in _days(record)})
    if failed:
        print(
            "\nTHIS RUN DOES NOT COUNT: some question got no answer from the model (see each line's reason and error)",
            file=out,
        )
    print(f'\noffline run {args.label}: {len(records)} of {len(questions)} questions sent', file=out)
    print(f'by reason: {", ".join(f"{key} {count}" for key, count in sorted(reasons.items()))}', file=out)
    print(f'prompt versions: {", ".join(run.get("prompt_versions", [])) or "not read"}', file=out)
    print(f'UTC days: {days[0]} to {days[-1]}', file=out)
    print(f'report: python manage.py baseline_report --start {days[0]} --end {days[-1]}', file=out)
    print(f'written: {path}', file=out)
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
