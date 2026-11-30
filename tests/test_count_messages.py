"""Story 2.6: `count_messages` counts a test's messages without reading any text, and changes nothing."""

import io
import json
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from django.core.management import CommandError, call_command
from django.db import connection
from django.test.utils import CaptureQueriesContext

from assistant.persistence.models import Conversation, Message

pytestmark = pytest.mark.django_db

START = datetime(2026, 11, 30, 10, 0, tzinfo=UTC)
QUESTION = 'What does Nestor build? Ask 203.0.113.7'
ANSWER = 'Backends, mostly.'


def message(conversation, minutes, reason='answered', model_id='claude-haiku-5-5', cost_eur=Decimal('0.0012')):
    return Message.objects.create(
        conversation=conversation,
        created_at=START + timedelta(minutes=minutes),
        question=QUESTION,
        answer=ANSWER,
        page_language='en',
        reason=reason,
        model_id=model_id,
        cost_eur=cost_eur,
        latency_ms=850,
    )


@pytest.fixture
def conversations():
    tested = Conversation.objects.create()
    other = Conversation.objects.create()
    message(other, -30)
    message(tested, 0, 'disabled', None, None)
    message(tested, 1, 'disabled', None, None)
    message(tested, 2, 'budget_reached', None, None)
    message(tested, 3)
    # A model call whose cost was unknown at save time still names its model (django_store)
    message(other, 5, model_id='claude-unknown', cost_eur=None)
    return tested, other


def count(*args):
    out = io.StringIO()
    call_command('count_messages', *args, stdout=out)
    return out.getvalue()


def test_counts_one_conversation(conversations):
    tested, _ = conversations
    assert json.loads(count('--conversation', str(tested.id))) == {
        'conversation': str(tested.id),
        'since': None,
        'messages': 4,
        'by_reason': {'answered': 1, 'budget_reached': 1, 'disabled': 2},
        'with_model': 1,
        'with_cost': 1,
    }


def test_counts_since_a_moment_in_utc(conversations):
    report = json.loads(count('--since', '2026-11-30T10:01:00Z'))
    assert report['since'] == '2026-11-30T10:01:00Z'
    assert report['messages'] == 4
    assert report['by_reason'] == {'answered': 2, 'budget_reached': 1, 'disabled': 1}
    assert (report['with_model'], report['with_cost']) == (2, 1)


def test_a_moment_with_another_offset_is_converted_to_utc(conversations):
    report = json.loads(count('--since', '2026-11-30T11:01:00+01:00'))
    assert report['since'] == '2026-11-30T10:01:00Z'
    assert report['messages'] == 4


def test_counts_a_conversation_since_a_moment(conversations):
    tested, _ = conversations
    report = json.loads(count('--conversation', str(tested.id), '--since', '2026-11-30T10:02:00Z'))
    assert report['messages'] == 2
    assert report['by_reason'] == {'answered': 1, 'budget_reached': 1}


def test_an_unknown_conversation_counts_zero(conversations):
    unknown = str(uuid.uuid4())
    assert json.loads(count('--conversation', unknown)) == {
        'conversation': unknown,
        'since': None,
        'messages': 0,
        'by_reason': {},
        'with_model': 0,
        'with_cost': 0,
    }


@pytest.mark.parametrize(
    ('args', 'error'),
    [
        ((), 'Give --conversation, --since or both'),
        (('--conversation', 'not-a-uuid'), '--conversation must be a UUID'),
        (('--since', 'yesterday'), '--since must be an ISO 8601 timestamp'),
        (('--since', '2026-13-01T00:00:00Z'), '--since must be an ISO 8601 timestamp'),
        (('--since', '2026-11-30T10:00:00'), '--since needs a time zone'),
        (('--since', '2026-11-30'), '--since needs a time zone'),
    ],
)
def test_invalid_arguments_raise_a_command_error(args, error):
    with pytest.raises(CommandError, match=error):
        count(*args)


def test_reads_no_text_and_changes_no_row(conversations):
    tested, _ = conversations
    before = list(Message.objects.order_by('id').values())
    with CaptureQueriesContext(connection) as queries:
        output = count('--conversation', str(tested.id), '--since', '2026-11-30T09:00:00Z')
    assert queries.captured_queries
    for query in queries.captured_queries:
        sql = query['sql'].lower()
        assert sql.lstrip().startswith('select'), sql
        for column in ('"question"', '"answer"', '"error_kind"', '"source_ids"'):
            assert column not in sql, sql
    assert list(Message.objects.order_by('id').values()) == before
    assert QUESTION not in output
    assert ANSWER not in output
    assert '203.0.113.7' not in output
