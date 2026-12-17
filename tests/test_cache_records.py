"""Story 20.1 in the database: each message records its embedding cache outcome and the keys its turn read or wrote,
and a forget and the 90-day purge empty those keys with the text (FR119, FR121, AD-8, AD-9, AD-40, AD-51)."""

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from django.core.management import call_command
from django.utils import timezone

from assistant.adapters.django_store import DjangoConversationStore
from assistant.core.ports import Knowledge, TurnRecord
from assistant.core.turn import Reason, Turn
from assistant.persistence.models import Conversation, Message

pytestmark = pytest.mark.django_db

START = datetime(2026, 12, 17, 12, 0, tzinfo=UTC)
KEY = 'embedding:' + 'a' * 64


@pytest.fixture
def store():
    return DjangoConversationStore(object())


def save(store, conversation_id, knowledge=None, forgotten=False, question='¿Qué construye Nestor?'):
    turn = Turn(
        conversation_id=conversation_id,
        message_id=uuid.uuid4(),
        started_at=START,
        question=question,
        page_language='es',
        history=(),
        knowledge=knowledge,
        forgotten=forgotten,
    )
    store.save(TurnRecord(turn=turn, reason=Reason.ANSWERED, answer='Backends.', latency_ms=10, error_kind=None))
    return Message.objects.get(pk=turn.message_id)


def cached(outcome='miss', key=KEY):
    return Knowledge(text='Core.', source_ids=('log',), embedding_cache=outcome, embedding_cache_key=key)


def test_a_message_records_the_outcome_and_the_key(store):
    conversation_id = Conversation.objects.create().id

    message = save(store, conversation_id, cached('hit'))

    assert (message.embedding_cache, message.cache_keys) == ('hit', [KEY])


def test_a_turn_without_a_cache_records_null(store):
    conversation_id = Conversation.objects.create().id
    plain = save(store, conversation_id, Knowledge(text='Core.', source_ids=('log',)))
    static = save(store, conversation_id, None)

    assert (plain.embedding_cache, plain.cache_keys) == (None, None)
    assert (static.embedding_cache, static.cache_keys) == (None, None)


def test_the_forgetting_turn_records_its_outcome_and_no_key(store):
    conversation_id = Conversation.objects.create().id
    message = save(store, conversation_id, cached(), forgotten=True)
    assert (message.embedding_cache, message.cache_keys) == ('miss', None)


def test_cache_keys_lists_each_key_of_the_conversation_once(store):
    conversation_id = Conversation.objects.create().id
    other_id = Conversation.objects.create().id
    second = 'embedding:' + 'b' * 64
    save(store, conversation_id, cached(key=KEY))
    save(store, conversation_id, cached(key=second))
    save(store, conversation_id, cached('hit', key=KEY))
    save(store, conversation_id, None)
    save(store, other_id, cached(key='embedding:' + 'c' * 64))

    assert store.cache_keys(conversation_id) == (KEY, second)
    assert store.cache_keys(uuid.uuid4()) == ()


def test_a_forget_empties_the_keys_with_the_text(store):
    conversation_id = Conversation.objects.create().id
    other_id = Conversation.objects.create().id
    save(store, conversation_id, cached())
    kept = save(store, other_id, cached())

    store.forget(conversation_id)

    assert store.cache_keys(conversation_id) == ()
    assert list(Message.objects.filter(conversation_id=conversation_id).values_list('cache_keys', 'question')) == [
        (None, '')
    ]
    kept.refresh_from_db()
    assert kept.cache_keys == [KEY]


def test_the_purge_empties_an_old_message_s_keys_and_keeps_a_recent_one_s(monkeypatch):
    now = datetime(2026, 12, 17, 2, 45, tzinfo=UTC)
    monkeypatch.setattr(timezone, 'now', lambda: now)
    conversation = Conversation.objects.create()

    def message(created_at, **fields):
        return Message.objects.create(
            conversation=conversation,
            created_at=created_at,
            page_language='es',
            reason='answered',
            latency_ms=10,
            cost_eur=Decimal('0.001'),
            embedding_cache='miss',
            cache_keys=[KEY],
            **fields,
        )

    old = message(now - timedelta(days=91), question='Q', answer='A')
    # Text already emptied, keys still there (a message saved before the purge emptied keys)
    old_keys_only = message(now - timedelta(days=95), question='', answer='')
    recent = message(now - timedelta(days=10), question='Q', answer='A')

    call_command('purge_texts')

    for row in (old, old_keys_only, recent):
        row.refresh_from_db()
    assert (old.question, old.cache_keys, old.embedding_cache) == ('', None, 'miss')
    assert old_keys_only.cache_keys is None
    assert (recent.question, recent.cache_keys) == ('Q', [KEY])
