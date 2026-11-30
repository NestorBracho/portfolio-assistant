"""Story 4.1: `baseline_report` prints the baseline for a range of UTC days, reading no text and changing nothing."""

import io
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from django.core.management import CommandError, call_command
from django.db import connection
from django.test.utils import CaptureQueriesContext

from assistant.persistence import baseline
from assistant.persistence.models import Conversation, Message, VisitorType

pytestmark = pytest.mark.django_db

DAY = datetime(2026, 11, 10, 12, 0, tzinfo=UTC)
QUESTION = 'Is Nestor available? Write to visitor@example.com'
ANSWER = 'He is, from January.'


def message(
    conversation,
    created_at,
    reason='answered',
    latency_ms=100,
    cost_eur=Decimal('0.001500'),
    cut_off=False,
    input_tokens=None,
    output_tokens=None,
):
    return Message.objects.create(
        conversation=conversation,
        created_at=created_at,
        question=QUESTION,
        answer=ANSWER,
        page_language='en',
        reason=reason,
        error_kind='SomeError' if reason == 'error' else None,
        model_id='claude-haiku-5-5' if reason == 'answered' else None,
        latency_ms=latency_ms,
        cost_eur=cost_eur,
        cut_off=cut_off,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
    )


@pytest.fixture
def known_set():
    """20 answered (latency 100..2000 step 100, 2 cut off) and 1 disabled, over 3 conversations, in November."""
    conversations = [Conversation.objects.create() for _ in range(3)]
    for i in range(20):
        message(
            conversations[i % 3],
            DAY + timedelta(minutes=i),
            latency_ms=100 * (i + 1),
            cut_off=i in (4, 17),
        )
    message(conversations[0], DAY + timedelta(hours=1), reason='disabled', latency_ms=3, cost_eur=None)
    return conversations


def baseline_report(*args):
    out = io.StringIO()
    call_command('baseline_report', *args, stdout=out)
    return out.getvalue()


def value(output, label):
    for line in output.splitlines():
        if line.strip().startswith(f'{label}:'):
            return line.split(':', 1)[1].strip()
    raise AssertionError(f'{label} not in {output}')


def test_prints_the_known_set(known_set):
    output = baseline_report('--start', '2026-11-01', '--end', '2026-11-30')
    assert output.startswith(
        'Baseline report: 2026-11-01 to 2026-11-30 (UTC days, both inclusive)\n'
        'Messages are selected by their own created_at: a conversation that crosses an edge of the range is split,\n'
        'and only its messages inside the range count here.\n'
        '\n'
        'Volume\n'
    )
    assert value(output, 'conversations') == '3'
    assert value(output, 'messages') == '21'
    assert value(output, 'messages answered') == '20'
    assert value(output, 'messages disabled') == '1'
    assert value(output, 'messages budget_reached') == '0'
    assert value(output, 'messages rate_limited') == '0'
    assert value(output, 'messages error') == '0'
    assert value(output, 'sample size') == '20'
    assert value(output, 'p50') == '1000 ms'
    assert value(output, 'p95') == '1900 ms'
    assert value(output, 'total') == '0.030000 EUR'
    assert value(output, 'average per conversation') == '0.010000 EUR'
    assert value(output, 'unpriced messages') == '0 (counted as 0)'
    assert value(output, 'share') == '10.0 %'


def test_messages_billed_without_a_cost_are_flagged_as_unpriced():
    conversation = Conversation.objects.create()
    message(conversation, DAY, cost_eur=Decimal('0.002000'), input_tokens=500, output_tokens=100)
    message(conversation, DAY, cost_eur=None, input_tokens=1200, output_tokens=300)
    message(conversation, DAY, reason='disabled', cost_eur=None)
    output = baseline_report('--start', '2026-11-10', '--end', '2026-11-10')
    assert value(output, 'total') == '0.002000 EUR'
    assert value(output, 'unpriced messages') == '1 (counted as 0)'


def test_an_empty_range_says_so(known_set):
    assert baseline_report('--start', '2026-12-01', '--end', '2026-12-31') == (
        'No messages between 2026-12-01 and 2026-12-31 (UTC).\n'
    )


def test_no_answered_message_prints_n_a():
    conversation = Conversation.objects.create()
    message(conversation, DAY, reason='disabled', cost_eur=None)
    message(conversation, DAY, reason='budget_reached', cost_eur=None)
    output = baseline_report('--start', '2026-11-10', '--end', '2026-11-10')
    assert value(output, 'messages') == '2'
    assert value(output, 'messages disabled') == '1'
    assert value(output, 'messages budget_reached') == '1'
    assert value(output, 'average per conversation') == '0.000000 EUR'
    assert (value(output, 'p50'), value(output, 'p95'), value(output, 'share')) == ('n/a', 'n/a', 'n/a')


def test_both_edge_days_are_inclusive_and_the_next_day_is_not():
    conversation = Conversation.objects.create()
    message(conversation, datetime(2026, 11, 1, 0, 0, tzinfo=UTC), latency_ms=1)
    message(conversation, datetime(2026, 11, 30, 23, 59, 59, tzinfo=UTC), latency_ms=2)
    message(conversation, datetime(2026, 12, 1, 0, 0, tzinfo=UTC), latency_ms=3)
    message(conversation, datetime(2026, 10, 31, 23, 59, 59, tzinfo=UTC), latency_ms=4)
    output = baseline_report('--start', '2026-11-01', '--end', '2026-11-30')
    assert value(output, 'messages') == '2'
    assert value(output, 'p95') == '2 ms'


def test_a_conversation_across_the_edge_is_split():
    conversation = Conversation.objects.create()
    message(conversation, datetime(2026, 11, 30, 23, 0, tzinfo=UTC), cost_eur=Decimal('0.002000'))
    message(conversation, datetime(2026, 12, 1, 1, 0, tzinfo=UTC), cost_eur=Decimal('0.005000'))
    november = baseline_report('--start', '2026-11-01', '--end', '2026-11-30')
    december = baseline_report('--start', '2026-12-01', '--end', '2026-12-31')
    assert (value(november, 'conversations'), value(november, 'total')) == ('1', '0.002000 EUR')
    assert (value(december, 'conversations'), value(december, 'total')) == ('1', '0.005000 EUR')


@pytest.mark.parametrize(
    ('args', 'error'),
    [
        (('--start', '2026-11-30', '--end', '2026-11-01'), '--end must not be before --start'),
        (('--start', 'yesterday', '--end', '2026-11-01'), '--start must be a date'),
        (('--start', '2026-11-01', '--end', '2026-13-01'), '--end must be a date'),
        (('--start', '2026-11-01T00:00:00Z', '--end', '2026-11-30'), '--start must be a date'),
        (('--start', '2026-11-01'), 'required: --end'),
        ((), 'required'),
    ],
)
def test_a_bad_range_raises_a_command_error(args, error):
    with pytest.raises(CommandError, match=error):
        baseline_report(*args)


def test_reads_no_text_prints_no_id_and_changes_no_row(known_set):
    message(known_set[1], DAY, reason='error', cost_eur=Decimal('0.000700'))
    before = list(Message.objects.order_by('id').values())
    with CaptureQueriesContext(connection) as queries:
        output = baseline_report('--start', '2026-11-01', '--end', '2026-11-30')
    assert value(output, 'messages error') == '1'
    assert value(output, 'messages') == '22'
    assert queries.captured_queries
    for query in queries.captured_queries:
        sql = query['sql'].lower()
        assert sql.lstrip().startswith('select'), sql
        for column in ('"question"', '"answer"', '"error_kind"', '"bad_answer_note"', '"source_ids"'):
            assert column not in sql, sql
    assert list(Message.objects.order_by('id').values()) == before
    for text in (QUESTION, ANSWER, 'visitor@example.com', 'SomeError'):
        assert text not in output
    for row in before:
        assert str(row['id']) not in output
        assert str(row['conversation_id']) not in output


def test_the_report_and_the_model_list_the_same_visitor_types_in_the_same_order():
    assert baseline.VISITOR_TYPES == tuple(VisitorType.values)


def test_prints_visitor_type_shares_and_flagged_answers_but_never_a_note(known_set):
    NOTE = 'Invented a job at visitor@example.com'
    known_set[0].visitor_type = VisitorType.RECRUITER
    known_set[0].save(update_fields=['visitor_type'])
    known_set[1].visitor_type = VisitorType.CLIENT
    known_set[1].save(update_fields=['visitor_type'])
    flagged = Message.objects.filter(conversation=known_set[0]).order_by('created_at')[:2]
    Message.objects.filter(id__in=[m.id for m in flagged]).update(bad_answer=True, bad_answer_note=NOTE)
    with CaptureQueriesContext(connection) as queries:
        output = baseline_report('--start', '2026-11-01', '--end', '2026-11-30')
    assert value(output, 'conversations recruiter') == '1 (33.3 %)'
    assert value(output, 'conversations client') == '1 (33.3 %)'
    assert value(output, 'conversations curious') == '0 (0.0 %)'
    assert value(output, 'conversations other') == '0 (0.0 %)'
    assert value(output, 'conversations unlabelled') == '1 (33.3 %)'
    assert value(output, 'flagged answers') == '2'
    assert NOTE not in output
    assert 'visitor@example.com' not in output
    for query in queries.captured_queries:
        assert '"bad_answer_note"' not in query['sql'].lower()
