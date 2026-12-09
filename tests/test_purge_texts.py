"""Story 3.1: `purge_texts` empties the texts of messages older than 90 days and keeps every row (FR7, AD-9); from
story 13.1 it empties the details of leads older than 90 days too, keeping the row (FR52)."""

import io
import json
import logging
import uuid
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from django.core.management import call_command
from django.db import OperationalError
from django.db.models import QuerySet
from django.forms.models import model_to_dict
from django.utils import timezone

from assistant.adapters.django_store import DjangoConversationStore
from assistant.api.json_log import JsonFormatter
from assistant.core.runner import Runner
from assistant.core.turn import Continue
from assistant.persistence.management.commands.purge_texts import RETENTION_DAYS
from assistant.persistence.models import Conversation, Lead, Message, PageEvent
from tests.fakes import FakeClock

pytestmark = pytest.mark.django_db

NOW = datetime(2026, 11, 30, 2, 45, tzinfo=UTC)
CUTOFF = NOW - timedelta(days=90)
QUESTION = 'Is Nestor free in March? Write me at visitor@example.com, from 203.0.113.7'
ANSWER = 'He is, from the 10th.'
LOGGER = 'assistant.persistence.purge_texts'


@pytest.fixture
def frozen(monkeypatch):
    monkeypatch.setattr(timezone, 'now', lambda: NOW)


def message(conversation, created_at, question=QUESTION, answer=ANSWER, reason='answered', **fields):
    values = {
        'page_language': 'en',
        'model_id': 'claude-haiku-5-5',
        'input_tokens': 1200,
        'output_tokens': 80,
        'latency_ms': 850,
        'cost_eur': Decimal('0.001234'),
        'cut_off': True,
        'prompt_version': 'clio-v3',
        'prompt_hash': 'abc123',
        'source_ids': ['log'],
        **fields,
    }
    return Message.objects.create(
        conversation=conversation, created_at=created_at, question=question, answer=answer, reason=reason, **values
    )


def lead(conversation, created_at, **fields):
    values = {
        'message_id': uuid.UUID('00000000-0000-4000-8000-000000000001'),
        'visitor_type': 'recruiter',
        'name': 'Sam Doe',
        'company': 'Example Corp',
        'email': 'sam.doe@example.com',
        'message': 'A Django role, remote.',
        'status': 'handled',
        'emailed_at': created_at + timedelta(minutes=1),
        **fields,
    }
    return Lead.objects.create(conversation=conversation, created_at=created_at, **values)


def purge():
    out = io.StringIO()
    call_command('purge_texts', stdout=out)
    return out.getvalue()


def _purge_records(caplog):
    return [record for record in caplog.records if record.name == LOGGER]


def _without_texts(row):
    return {key: value for key, value in model_to_dict(row).items() if key not in {'question', 'answer'}}


def test_the_retention_is_90_days():
    assert RETENTION_DAYS == 90


def test_an_old_answered_message_loses_its_texts_and_keeps_everything_else(frozen):
    conversation = Conversation.objects.create()
    old = message(conversation, NOW - timedelta(days=91))
    before = _without_texts(old)

    purge()

    old.refresh_from_db()
    assert old.question == ''
    assert old.answer == ''
    assert _without_texts(old) == before
    assert old.created_at == NOW - timedelta(days=91)
    assert Conversation.objects.filter(pk=conversation.pk).exists()


def test_a_recent_message_and_one_exactly_at_the_cutoff_are_untouched(frozen):
    conversation = Conversation.objects.create()
    recent = message(conversation, NOW - timedelta(days=89))
    boundary = message(conversation, CUTOFF)

    purge()

    for row in (recent, boundary):
        row.refresh_from_db()
        assert (row.question, row.answer) == (QUESTION, ANSWER)


def test_an_old_error_keeps_its_null_answer(frozen):
    conversation = Conversation.objects.create()
    error = message(
        conversation, NOW - timedelta(days=100), answer=None, reason='error', error_kind='TimeoutError', cost_eur=None
    )

    purge()

    error.refresh_from_db()
    assert error.question == ''
    assert error.answer is None
    assert error.error_kind == 'TimeoutError'
    assert error.reason == 'error'


def test_no_row_is_deleted(frozen):
    conversation = Conversation.objects.create()
    for days in (200, 120, 91, 90, 30, 0):
        message(conversation, NOW - timedelta(days=days))

    purge()

    assert Message.objects.count() == 6
    assert Conversation.objects.count() == 1
    assert Message.objects.filter(question='').count() == 3


def test_a_second_run_changes_nothing_and_counts_zero(frozen, caplog):
    conversation = Conversation.objects.create()
    message(conversation, NOW - timedelta(days=91))
    message(conversation, NOW - timedelta(days=95), answer=None, reason='error')
    message(conversation, NOW - timedelta(days=1))

    with caplog.at_level(logging.INFO, logger=LOGGER):
        purge()
        after_first = sorted((str(row.pk), row.question, row.answer) for row in Message.objects.all())
        purge()
    after_second = sorted((str(row.pk), row.question, row.answer) for row in Message.objects.all())

    assert after_second == after_first
    first, second = _purge_records(caplog)
    assert first.emptied == 2
    assert second.emptied == 0


def test_a_message_already_emptied_by_hand_is_not_counted(frozen, caplog):
    conversation = Conversation.objects.create()
    message(conversation, NOW - timedelta(days=91), question='', answer='')
    message(conversation, NOW - timedelta(days=91), question='', answer=None, reason='error')
    message(conversation, NOW - timedelta(days=91), question='', answer=ANSWER)

    with caplog.at_level(logging.INFO, logger=LOGGER):
        purge()

    (record,) = _purge_records(caplog)
    assert record.emptied == 1
    assert not Message.objects.exclude(question='').exists()
    assert not Message.objects.exclude(answer__isnull=True).exclude(answer='').exists()


def test_it_logs_one_json_line_with_the_count_and_cutoff_and_no_text_or_id(frozen, caplog):
    conversation = Conversation.objects.create()
    old = message(conversation, NOW - timedelta(days=91))
    message(conversation, NOW - timedelta(days=92))

    with caplog.at_level(logging.INFO, logger=LOGGER):
        out = purge()

    assert out == ''
    (record,) = _purge_records(caplog)
    assert record.levelname == 'INFO'
    line = JsonFormatter().format(record)
    assert '\n' not in line
    assert json.loads(line) == {
        'time': json.loads(line)['time'],
        'level': 'INFO',
        'logger': LOGGER,
        'message': 'texts purged',
        'event': 'texts_purged',
        'emptied': 2,
        'leads_emptied': 0,
        'events_emptied': 0,
        'cutoff': '2026-09-01T02:45:00Z',
    }
    for secret in (QUESTION, ANSWER, 'visitor@example.com', '203.0.113.7', str(conversation.id), str(old.id)):
        assert secret not in line


def test_the_cutoff_follows_djangos_clock():
    conversation = Conversation.objects.create()
    now = timezone.now()
    old = message(conversation, now - timedelta(days=90, minutes=5))
    recent = message(conversation, now - timedelta(days=89, hours=23))

    purge()

    old.refresh_from_db()
    recent.refresh_from_db()
    assert old.question == ''
    assert recent.question == QUESTION


def test_a_continued_conversation_sends_only_the_texts_still_kept(frozen):
    conversation = Conversation.objects.create()
    message(conversation, NOW - timedelta(days=120), question='old question', answer='old answer')
    message(conversation, NOW - timedelta(days=100), question='older error', answer=None, reason='error')
    message(conversation, NOW - timedelta(days=95), question='old question 2', answer='old answer 2')
    message(conversation, NOW - timedelta(days=10), question='recent question', answer='recent answer')

    purge()

    seen = []

    def answering(turn):
        seen.append(turn.history)
        return Continue(replace(turn, answer='Still here.'))

    runner = Runner(DjangoConversationStore(prices=object()), FakeClock(NOW), (answering,))
    result = runner.run('And in April?', 'en', conversation.id)

    assert result.conversation_id == conversation.id
    ((exchange,),) = seen
    assert (exchange.question, exchange.answer) == ('recent question', 'recent answer')
    # The purged rows are still there, with their metrics
    assert Message.objects.filter(conversation=conversation).count() == 5
    assert Message.objects.filter(conversation=conversation, question='', input_tokens=1200).count() == 3


def test_every_conversation_is_purged(frozen):
    first, second = Conversation.objects.create(), Conversation.objects.create()
    message(first, NOW - timedelta(days=91))
    message(second, NOW - timedelta(days=91))

    purge()

    assert not Message.objects.exclude(question='').exists()


def test_an_old_message_with_an_empty_answer_still_loses_its_question_and_is_counted(frozen, caplog):
    conversation = Conversation.objects.create()
    row = message(conversation, NOW - timedelta(days=91), answer='')

    with caplog.at_level(logging.INFO, logger=LOGGER):
        purge()

    row.refresh_from_db()
    assert (row.question, row.answer) == ('', '')
    (record,) = _purge_records(caplog)
    assert record.emptied == 1


def test_an_empty_table_logs_zero(frozen, caplog):
    with caplog.at_level(logging.INFO, logger=LOGGER):
        purge()

    (record,) = _purge_records(caplog)
    assert record.emptied == 0


def test_it_makes_one_update_per_table_in_one_transaction(frozen, django_assert_num_queries):
    conversation = Conversation.objects.create()
    message(conversation, NOW - timedelta(days=91))
    message(conversation, NOW - timedelta(days=1))
    lead(conversation, NOW - timedelta(days=91))

    # The savepoint, the three updates and its release: the test's own transaction wraps the command's
    with django_assert_num_queries(5):
        purge()


def test_a_database_error_logs_one_line_without_its_message_and_exits_1(frozen, caplog, monkeypatch):
    conversation = Conversation.objects.create()
    message(conversation, NOW - timedelta(days=91))

    def broken_update(self, **values):
        raise OperationalError(f'server closed the connection while updating "{QUESTION}"')

    monkeypatch.setattr(QuerySet, 'update', broken_update)

    with caplog.at_level(logging.INFO, logger=LOGGER), pytest.raises(SystemExit) as exit_info:
        purge()

    assert exit_info.value.code == 1
    (record,) = _purge_records(caplog)
    assert record.levelname == 'ERROR'
    assert record.exc_info is None
    line = JsonFormatter().format(record)
    assert '\n' not in line
    parsed = json.loads(line)
    assert parsed['message'] == 'texts not purged'
    assert parsed['event'] == 'texts_purge_failed'
    assert parsed['error_kind'] == 'OperationalError'
    assert QUESTION not in line
    assert 'server closed' not in line


LEAD_DETAILS = ('name', 'company', 'email', 'message')


def test_leads_older_than_90_days_lose_their_details_and_keep_the_rest(frozen, caplog):
    old_conversation, new_conversation, edge_conversation = (Conversation.objects.create() for _ in range(3))
    old = lead(old_conversation, CUTOFF - timedelta(seconds=1))
    edge = lead(edge_conversation, CUTOFF, email='edge@example.org')
    new = lead(new_conversation, NOW - timedelta(days=1), email='new@example.net')
    before = model_to_dict(old)

    with caplog.at_level(logging.INFO, logger=LOGGER):
        purge()

    old.refresh_from_db()
    assert {field: getattr(old, field) for field in LEAD_DETAILS} == dict.fromkeys(LEAD_DETAILS, '')
    after = model_to_dict(old)
    for field in ('conversation', 'message_id', 'visitor_type', 'status', 'created_at', 'emailed_at'):
        assert after[field] == before[field], field
    # Strictly before the cutoff, as for messages
    for kept in (edge, new):
        kept.refresh_from_db()
        assert kept.name == 'Sam Doe' and kept.email and kept.message
    (record,) = _purge_records(caplog)
    assert record.leads_emptied == 1
    line = JsonFormatter().format(record)
    for secret in ('Sam Doe', 'Example Corp', 'sam.doe@example.com', 'A Django role', str(old.id)):
        assert secret not in line


def test_a_second_run_empties_no_lead_again(frozen, caplog):
    lead(Conversation.objects.create(), NOW - timedelta(days=91))
    purge()
    caplog.clear()
    with caplog.at_level(logging.INFO, logger=LOGGER):
        purge()
    (record,) = _purge_records(caplog)
    assert record.leads_emptied == 0


def test_an_old_page_event_loses_its_page_and_keeps_its_row(frozen, caplog):
    # AD-9 amended (story 15.2): the purge empties stored page events with the texts it already empties
    conversation = Conversation.objects.create()
    old = PageEvent.objects.create(
        conversation=conversation, event_id='owl-cv', page_path='/es/cv/', occurred_at=NOW - timedelta(days=91)
    )
    recent = PageEvent.objects.create(
        conversation=conversation, event_id='owl-cv', page_path='/es/cv/', occurred_at=NOW - timedelta(days=89)
    )

    with caplog.at_level(logging.INFO, logger=LOGGER):
        purge()

    old.refresh_from_db()
    recent.refresh_from_db()
    assert (old.event_id, old.page_path, old.occurred_at) == ('owl-cv', '', NOW - timedelta(days=91))
    assert recent.page_path == '/es/cv/'
    (record,) = _purge_records(caplog)
    assert record.events_emptied == 1


def test_a_second_run_empties_no_page_event_again(frozen, caplog):
    conversation = Conversation.objects.create()
    PageEvent.objects.create(
        conversation=conversation, event_id='owl-cv', page_path='/es/cv/', occurred_at=NOW - timedelta(days=91)
    )
    purge()
    caplog.clear()
    with caplog.at_level(logging.INFO, logger=LOGGER):
        purge()
    (record,) = _purge_records(caplog)
    assert record.events_emptied == 0
