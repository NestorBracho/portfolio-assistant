"""Story 13.1: the `django_leads` adapter of `LeadStore`: a lead saved or refused in one call, one per conversation, a
duplicate email within a day changing nothing, daily limits per visitor key and per site counted atomically in the
cache and taken back on refusal, and refused when the cache fails (FR49, FR50, AD-33, NFR16)."""

import logging
import threading
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from django.db import connection
from redis.exceptions import ConnectionError as RedisConnectionError

from assistant.adapters.django_leads import DjangoLeadStore, LeadLimits
from assistant.core.ports import LeadCreation, LeadOutcome, LeadRefusal, LeadRequest
from assistant.persistence.models import Conversation, Lead, LeadStatus

NOW = datetime(2026, 12, 5, 10, 0, tzinfo=UTC)
WIDE = LeadLimits(per_visitor_day=100, per_site_day=100)
DETAILS = ('Sam Doe', 'sam.doe@example.com', 'Example Corp', 'A Django role')


def request(conversation, email='sam.doe@example.com', visitor_key='visitor-a', **fields):
    values = {
        'visitor_type': 'recruiter',
        'name': 'Sam Doe',
        'message': 'A Django role, remote.',
        'company': 'Example Corp',
        **fields,
    }
    return LeadRequest(
        conversation_id=conversation.id, message_id=uuid.uuid4(), visitor_key=visitor_key, email=email, **values
    )


def store(cache, limits=WIDE, now=NOW):
    return DjangoLeadStore(cache, limits, now=lambda: now)


def counts(cache, visitor='visitor-a', day='2026-12-05'):
    return cache.get(f'lead-limit:visitor:{day}:{visitor}'), cache.get(f'lead-limit:site:{day}')


@pytest.mark.django_db
class TestCreate:
    def test_a_lead_is_saved_new_and_unsent_with_the_turns_ids(self, cache):
        conversation = Conversation.objects.create()
        asked = request(conversation)
        creation = store(cache).create(asked)
        assert creation.outcome is LeadOutcome.CREATED
        lead = Lead.objects.get()
        assert creation == LeadCreation(LeadOutcome.CREATED, lead_id=lead.id)
        assert (lead.conversation_id, lead.message_id) == (conversation.id, asked.message_id)
        assert (lead.visitor_type, lead.name, lead.company, lead.email, lead.message) == (
            'recruiter',
            'Sam Doe',
            'Example Corp',
            'sam.doe@example.com',
            'A Django role, remote.',
        )
        assert (lead.status, lead.created_at, lead.emailed_at) == (LeadStatus.NEW, NOW, None)
        assert str(lead) == str(lead.id)
        assert counts(cache) == (1, 1)

    def test_the_visitor_key_is_counted_and_never_stored(self, cache):
        store(cache).create(request(Conversation.objects.create(), visitor_key='keyed-hash-of-an-ip'))
        stored = Lead.objects.values().get()
        assert 'keyed-hash-of-an-ip' not in str(stored)

    def test_a_conversation_gets_one_lead_and_a_second_is_refused_without_counting(self, cache):
        conversation = Conversation.objects.create()
        store(cache).create(request(conversation))
        second = store(cache).create(request(conversation, email='other@example.org'))
        assert second == LeadCreation(LeadOutcome.REFUSED, refusal=LeadRefusal.CONVERSATION)
        assert Lead.objects.count() == 1
        assert counts(cache) == (1, 1)

    @pytest.mark.parametrize('email', ['sam.doe@example.com', 'Sam.Doe@Example.COM'])
    def test_the_same_email_within_a_day_is_a_duplicate_that_changes_nothing(self, cache, email):
        store(cache).create(request(Conversation.objects.create()))
        later = store(cache, now=NOW + timedelta(hours=23)).create(
            request(Conversation.objects.create(), email=email, visitor_key='visitor-b')
        )
        assert later == LeadCreation(LeadOutcome.DUPLICATE)
        assert Lead.objects.count() == 1
        assert counts(cache, 'visitor-b') == (None, 1)

    def test_the_same_email_a_day_later_makes_a_new_lead(self, cache):
        store(cache).create(request(Conversation.objects.create()))
        later = store(cache, now=NOW + timedelta(days=1, seconds=1)).create(request(Conversation.objects.create()))
        assert later.outcome is LeadOutcome.CREATED
        assert Lead.objects.count() == 2

    def test_past_the_visitor_keys_limit_a_lead_is_refused_and_its_counts_are_taken_back(self, cache):
        limits = LeadLimits(per_visitor_day=2, per_site_day=100)
        for number in range(2):
            created = store(cache, limits).create(
                request(Conversation.objects.create(), email=f'v{number}@example.com')
            )
            assert created.outcome is LeadOutcome.CREATED
        third = store(cache, limits).create(request(Conversation.objects.create(), email='v3@example.com'))
        assert third == LeadCreation(LeadOutcome.REFUSED, refusal=LeadRefusal.LIMIT)
        assert Lead.objects.count() == 2
        assert counts(cache) == (2, 2)
        # Another visitor key is counted apart
        other = store(cache, limits).create(request(Conversation.objects.create(), 'o@example.com', 'visitor-b'))
        assert other.outcome is LeadOutcome.CREATED

    def test_past_the_sites_limit_every_visitor_is_refused(self, cache):
        limits = LeadLimits(per_visitor_day=100, per_site_day=1)
        store(cache, limits).create(request(Conversation.objects.create()))
        refused = store(cache, limits).create(request(Conversation.objects.create(), 'b@example.com', 'visitor-b'))
        assert refused.refusal is LeadRefusal.LIMIT
        assert counts(cache, 'visitor-b') == (0, 1)

    def test_the_counts_are_per_utc_day(self, cache):
        limits = LeadLimits(per_visitor_day=1, per_site_day=1)
        store(cache, limits).create(request(Conversation.objects.create()))
        tomorrow = datetime(2026, 12, 6, 0, 0, 1, tzinfo=UTC)
        created = store(cache, limits, tomorrow).create(request(Conversation.objects.create(), 'n@example.com'))
        assert created.outcome is LeadOutcome.CREATED
        assert counts(cache, day='2026-12-06') == (1, 1)

    @pytest.mark.parametrize('limits', [LeadLimits(0, 100), LeadLimits(100, 0), LeadLimits(0, 0)])
    def test_a_limit_of_zero_refuses_every_lead(self, cache, limits):
        refused = store(cache, limits).create(request(Conversation.objects.create()))
        assert refused.refusal is LeadRefusal.LIMIT
        assert not Lead.objects.exists()

    def test_a_turn_without_a_visitor_key_counts_in_the_unknown_bucket(self, cache):
        store(cache).create(request(Conversation.objects.create(), visitor_key=None))
        assert counts(cache, 'unknown') == (1, 1)

    def test_when_the_cache_fails_the_lead_is_refused_and_what_was_counted_taken_back(self, cache, monkeypatch, caplog):
        real_incr = cache.incr
        calls = []

        def incr(key, *args, **kwargs):
            calls.append(key)
            if len(calls) == 2:
                raise RedisConnectionError('Error 111 connecting to redis:6379')
            return real_incr(key, *args, **kwargs)

        monkeypatch.setattr(cache, 'incr', incr)
        with caplog.at_level(logging.INFO):
            refused = store(cache).create(request(Conversation.objects.create()))
        assert refused == LeadCreation(LeadOutcome.REFUSED, refusal=LeadRefusal.UNAVAILABLE)
        assert not Lead.objects.exists()
        assert counts(cache) == (0, 0)
        for detail in DETAILS:
            assert detail not in caplog.text

    def test_a_failed_insert_takes_the_counts_back_and_raises(self, cache, monkeypatch):
        def broken(*args, **kwargs):
            raise RuntimeError('the database is gone')

        monkeypatch.setattr(Lead.objects, 'create', broken)
        with pytest.raises(RuntimeError):
            store(cache).create(request(Conversation.objects.create()))
        assert counts(cache) == (0, 0)

    def test_logs_name_the_outcome_and_the_lead_id_never_its_details(self, cache, caplog):
        conversation = Conversation.objects.create()
        with caplog.at_level(logging.INFO, logger='assistant.adapters.django_leads'):
            store(cache).create(request(conversation))
            store(cache).create(request(conversation))
            store(cache).create(request(Conversation.objects.create()))
        assert [record.event for record in caplog.records] == ['lead_created', 'lead_refused', 'lead_duplicate']
        assert caplog.records[0].lead_id == str(Lead.objects.get().id)
        for record in caplog.records:
            for detail in (*DETAILS, 'visitor-a'):
                assert detail not in str(record.__dict__)


# Parallel creations: real transactions, one database connection per thread


def _in_parallel(calls):
    barrier = threading.Barrier(len(calls))
    results = [None] * len(calls)
    errors = []

    def worker(index, call):
        try:
            barrier.wait()
            results[index] = call()
        except Exception as error:  # Reported below, so a failure is never lost in a thread
            errors.append(error)
        finally:
            connection.close()

    threads = [threading.Thread(target=worker, args=pair) for pair in enumerate(calls)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert errors == []
    return results


@pytest.mark.django_db(transaction=True)
def test_parallel_creations_never_pass_the_visitor_keys_limit(cache):
    limits = LeadLimits(per_visitor_day=3, per_site_day=100)
    conversations = [Conversation.objects.create() for _ in range(12)]
    results = _in_parallel(
        [
            lambda conversation=conversation, number=number: store(cache, limits).create(
                request(conversation, email=f'p{number}@example.com')
            )
            for number, conversation in enumerate(conversations)
        ]
    )
    assert sum(result.outcome is LeadOutcome.CREATED for result in results) == 3
    assert Lead.objects.count() == 3
    assert counts(cache) == (3, 3)


@pytest.mark.django_db(transaction=True)
def test_parallel_creations_never_pass_the_sites_limit(cache):
    limits = LeadLimits(per_visitor_day=100, per_site_day=4)
    conversations = [Conversation.objects.create() for _ in range(12)]
    results = _in_parallel(
        [
            lambda conversation=conversation, number=number: store(cache, limits).create(
                request(conversation, email=f's{number}@example.com', visitor_key=f'visitor-{number}')
            )
            for number, conversation in enumerate(conversations)
        ]
    )
    assert sum(result.outcome is LeadOutcome.CREATED for result in results) == 4
    assert Lead.objects.count() == 4


@pytest.mark.django_db(transaction=True)
def test_parallel_creations_in_one_conversation_make_one_lead(cache):
    conversation = Conversation.objects.create()
    results = _in_parallel(
        [
            lambda number=number: store(cache).create(request(conversation, email=f'c{number}@example.com'))
            for number in range(8)
        ]
    )
    assert sum(result.outcome is LeadOutcome.CREATED for result in results) == 1
    assert {result.refusal for result in results if result.outcome is LeadOutcome.REFUSED} == {LeadRefusal.CONVERSATION}
    assert Lead.objects.count() == 1
    # Every refused creation took its counts back
    assert counts(cache) == (1, 1)


@pytest.mark.django_db(transaction=True)
def test_parallel_creations_for_one_email_make_one_lead(cache):
    conversations = [Conversation.objects.create() for _ in range(8)]
    results = _in_parallel(
        [
            lambda conversation=conversation: store(cache).create(request(conversation, email='same@example.com'))
            for conversation in conversations
        ]
    )
    assert [result.outcome for result in results].count(LeadOutcome.CREATED) == 1
    assert [result.outcome for result in results].count(LeadOutcome.DUPLICATE) == 7
    assert Lead.objects.count() == 1
