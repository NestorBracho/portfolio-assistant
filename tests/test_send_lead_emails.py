"""Story 13.1: `send_lead_emails`, the outbox: each unsent lead emailed to Nestor once, a failure left for the next
run, and the heartbeat pinged only while no lead older than 15 minutes is unsent (FR51, AD-13, AD-35, NFR16).

No test reaches the network: Django's test environment replaces the mailer with its in-memory one, and the heartbeat's
HTTP call is a fake."""

import logging
import uuid
from datetime import UTC, datetime, timedelta
from smtplib import SMTPAuthenticationError

import pytest
from django.core import mail
from django.core.management import call_command
from django.db import OperationalError
from django.db.models import QuerySet
from django.utils import timezone

from assistant.persistence import heartbeat
from assistant.persistence.management.commands import send_lead_emails
from assistant.persistence.models import Conversation, Lead

pytestmark = pytest.mark.django_db

NOW = datetime(2026, 12, 5, 10, 0, tzinfo=UTC)
CHECK_URL = 'https://hc-ping.example/test-only-leads-check'
LOGGER = 'assistant.persistence.send_lead_emails'
DETAILS = ('Sam Doe', 'sam.doe@example.com', 'Example Corp', 'A Django role')


@pytest.fixture(autouse=True)
def frozen(monkeypatch):
    monkeypatch.setattr(timezone, 'now', lambda: NOW)


@pytest.fixture
def configured(settings):
    settings.LEAD_EMAIL_USER = 'clio.sender@example.com'
    settings.LEAD_EMAIL_APP_PASSWORD = 'test-only-app-password'
    settings.LEAD_EMAIL_TO = 'nestor.inbox@example.com'
    settings.HEALTHCHECK_LEADS_URL = CHECK_URL


@pytest.fixture
def pings(monkeypatch):
    sent = []
    monkeypatch.setattr(heartbeat, 'ping', sent.append)
    return sent


def lead(age=timedelta(minutes=1), **fields):
    values = {
        'message_id': uuid.uuid4(),
        'visitor_type': 'recruiter',
        'name': 'Sam Doe',
        'company': 'Example Corp',
        'email': 'sam.doe@example.com',
        'message': 'A Django role, remote.',
        **fields,
    }
    return Lead.objects.create(conversation=Conversation.objects.create(), created_at=NOW - age, **values)


def run():
    call_command('send_lead_emails')


def _records(caplog):
    return [record for record in caplog.records if record.name == LOGGER]


def test_each_unsent_lead_is_emailed_to_nestor_with_its_details_and_marked_sent(configured, pings):
    first = lead(age=timedelta(minutes=2))
    second = lead(name='Ana Pérez', email='ana@example.org', company='', visitor_type='client')
    run()
    assert [message.to for message in mail.outbox] == [['nestor.inbox@example.com']] * 2
    email = mail.outbox[0]
    assert email.from_email == 'clio.sender@example.com'
    assert email.reply_to == ['sam.doe@example.com']
    assert email.subject == 'New lead from Clio (recruiter)'
    for value in ('recruiter', 'Sam Doe', 'Example Corp', 'sam.doe@example.com', 'A Django role, remote.'):
        assert value in email.body
    assert str(first.conversation_id) in email.body
    assert '90 days' in email.body
    assert 'Company: -' in mail.outbox[1].body
    for sent in (first, second):
        sent.refresh_from_db()
        assert sent.emailed_at == NOW
    assert pings == [CHECK_URL]


def test_a_lead_is_emailed_once(configured, pings):
    lead()
    run()
    run()
    assert len(mail.outbox) == 1


def test_a_failed_send_stays_unsent_for_the_next_run_and_logs_no_detail(configured, pings, monkeypatch, caplog):
    unsent = lead()
    failures = [SMTPAuthenticationError(535, b'5.7.8 Username and Password not accepted for sam.doe@example.com')]
    real_send = mail.backends.locmem.EmailBackend.send_messages

    def send_messages(self, messages):
        if failures:
            raise failures.pop()
        return real_send(self, messages)

    monkeypatch.setattr(mail.backends.locmem.EmailBackend, 'send_messages', send_messages)
    with caplog.at_level(logging.INFO):
        run()
    unsent.refresh_from_db()
    assert unsent.emailed_at is None
    assert mail.outbox == []
    failed = [record for record in _records(caplog) if record.event == 'lead_email_failed']
    assert [(record.lead_id, record.error_kind) for record in failed] == [(str(unsent.id), 'SMTPAuthenticationError')]
    for detail in DETAILS:
        assert detail not in caplog.text
        assert all(detail not in str(record.__dict__) for record in caplog.records)
    # The next minute's run sends it
    run()
    unsent.refresh_from_db()
    assert unsent.emailed_at == NOW
    assert len(mail.outbox) == 1


def test_one_failure_does_not_stop_the_others(configured, pings, monkeypatch):
    lead(age=timedelta(minutes=3), email='first@example.com')
    lead(age=timedelta(minutes=2), email='second@example.com')
    real_send = mail.backends.locmem.EmailBackend.send_messages

    def send_messages(self, messages):
        if messages[0].reply_to == ['first@example.com']:
            raise TimeoutError('timed out')
        return real_send(self, messages)

    monkeypatch.setattr(mail.backends.locmem.EmailBackend, 'send_messages', send_messages)
    run()
    assert [message.reply_to for message in mail.outbox] == [['second@example.com']]


def test_a_lead_stuck_for_more_than_15_minutes_stops_the_heartbeat(configured, pings, monkeypatch):
    lead(age=timedelta(minutes=16))
    monkeypatch.setattr(
        mail.backends.locmem.EmailBackend, 'send_messages', lambda self, messages: (_ for _ in ()).throw(OSError())
    )
    run()
    assert pings == []


def test_a_recent_failure_still_pings_until_it_has_waited_15_minutes(configured, pings, monkeypatch):
    lead(age=timedelta(minutes=14))
    monkeypatch.setattr(
        mail.backends.locmem.EmailBackend, 'send_messages', lambda self, messages: (_ for _ in ()).throw(OSError())
    )
    run()
    assert pings == [CHECK_URL]


def test_with_nothing_to_send_it_pings(configured, pings):
    run()
    assert mail.outbox == []
    assert pings == [CHECK_URL]


@pytest.mark.parametrize('missing', ['LEAD_EMAIL_USER', 'LEAD_EMAIL_APP_PASSWORD', 'LEAD_EMAIL_TO'])
def test_unconfigured_it_sends_nothing_and_a_waiting_lead_stops_the_heartbeat(configured, pings, settings, missing):
    setattr(settings, missing, '')
    waiting = lead(age=timedelta(minutes=20))
    run()
    assert mail.outbox == []
    waiting.refresh_from_db()
    assert waiting.emailed_at is None
    assert pings == []


def test_a_purged_lead_is_never_sent_and_never_stops_the_heartbeat(configured, pings):
    lead(age=timedelta(days=91), name='', company='', email='', message='')
    run()
    assert mail.outbox == []
    assert pings == [CHECK_URL]


def test_it_logs_one_summary_line_with_counts_only(configured, pings, caplog):
    lead()
    with caplog.at_level(logging.INFO, logger=LOGGER):
        run()
    (summary,) = [record for record in _records(caplog) if record.event == 'lead_emails']
    assert (summary.sent, summary.failed, summary.waiting, summary.stuck) == (1, 0, 0, False)
    for detail in DETAILS:
        assert detail not in caplog.text


def test_a_database_error_exits_1_without_a_ping(configured, pings, monkeypatch, caplog):
    lead()

    def broken(self, *args, **kwargs):
        raise OperationalError('server closed the connection while reading "sam.doe@example.com"')

    monkeypatch.setattr(QuerySet, 'values_list', broken)
    with caplog.at_level(logging.ERROR, logger=LOGGER), pytest.raises(SystemExit) as exit_info:
        run()
    assert exit_info.value.code == 1
    assert pings == []
    (record,) = _records(caplog)
    assert (record.event, record.error_kind) == ('lead_emails_failed', 'OperationalError')
    assert 'sam.doe' not in caplog.text


def test_the_mailer_is_gmails_smtp_with_starttls_and_a_10_second_timeout(settings):
    # The production settings, before the test environment swapped in the in-memory backend
    from config import settings as production

    mailer = production.MAILERS['default']
    assert mailer['BACKEND'] == 'django.core.mail.backends.smtp.EmailBackend'
    options = mailer['OPTIONS']
    assert (options['host'], options['port'], options['use_tls'], options['timeout']) == (
        'smtp.gmail.com',
        587,
        True,
        10,
    )
    assert send_lead_emails.STUCK_AFTER == timedelta(minutes=15)
