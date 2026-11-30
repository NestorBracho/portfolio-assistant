"""The PostgreSQL-backed `ConversationStore` (story 1.6: FR6, AD-8, AD-10, AD-15, AD-16)."""

import importlib
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from django.contrib.admin.sites import site
from django.test import RequestFactory

from assistant.adapters.django_store import DjangoConversationStore
from assistant.core import pricing
from assistant.core.ports import ConversationStore, Exchange, Knowledge, TurnRecord, Usage
from assistant.core.turn import Reason, Turn
from assistant.persistence.models import Conversation, Message

pytestmark = pytest.mark.django_db

PRICES = object()  # opaque to the store: only `pricing.cost_eur` reads it
START = datetime(2026, 11, 30, 12, 0, tzinfo=UTC)


@pytest.fixture
def priced(monkeypatch):
    """Stand in for `pricing.cost_eur` with a known cost per usage, and keep the calls it received."""
    calls = []

    def fake_cost_eur(usage, prices):
        calls.append((usage, prices))
        return Decimal('0.000100') * usage.output_tokens

    monkeypatch.setattr('assistant.adapters.django_store.cost_eur', fake_cost_eur)
    return calls


@pytest.fixture
def store():
    return DjangoConversationStore(PRICES)


def make_turn(conversation_id, started_at=START, question='What does Nestor build?', **fields):
    return Turn(
        conversation_id=conversation_id,
        message_id=uuid.uuid4(),
        started_at=started_at,
        question=question,
        page_language='en',
        history=(),
        **fields,
    )


def save(store, conversation_id, reason=Reason.ANSWERED, answer='Backends.', error_kind=None, **turn_fields):
    turn = make_turn(conversation_id, **turn_fields)
    store.save(TurnRecord(turn=turn, reason=reason, answer=answer, latency_ms=850, error_kind=error_kind))
    return Message.objects.get(pk=turn.message_id)


def test_store_satisfies_the_port(store):
    assert isinstance(store, ConversationStore)


def test_store_uses_the_one_cost_function():
    assert DjangoConversationStore.save.__globals__['cost_eur'] is pricing.cost_eur


class TestOpen:
    def test_no_id_opens_a_new_conversation(self, store):
        opened = store.open(None)
        assert type(opened) is uuid.UUID
        assert Conversation.objects.filter(pk=opened).exists()

    def test_unknown_id_opens_a_new_conversation(self, store):
        unknown = uuid.uuid4()
        opened = store.open(unknown)
        assert opened != unknown
        assert list(Conversation.objects.values_list('pk', flat=True)) == [opened]

    def test_known_id_is_returned_without_a_new_row(self, store):
        known = Conversation.objects.create().id
        assert store.open(known) == known
        assert Conversation.objects.count() == 1


def test_history_is_the_last_ten_answered_non_empty_pairs_oldest_first(store):
    conversation_id = store.open(None)
    other = store.open(None)
    for minute in range(12):
        save(
            store,
            conversation_id,
            started_at=START + timedelta(minutes=minute),
            question=f'q{minute}',
            answer=f'a{minute}',
        )
    save(store, conversation_id, started_at=START + timedelta(minutes=20), question='emptied', answer='')
    save(store, conversation_id, started_at=START + timedelta(minutes=21), question='', answer='emptied too')
    save(store, conversation_id, reason=Reason.DISABLED, answer='Off.', started_at=START + timedelta(minutes=22))
    save(
        store,
        conversation_id,
        reason=Reason.ERROR,
        answer=None,
        error_kind='TimeoutError',
        started_at=START + timedelta(minutes=23),
    )
    save(store, other, started_at=START + timedelta(minutes=30), question='elsewhere', answer='elsewhere')

    history = store.recent_exchanges(conversation_id, 10)

    assert history == tuple(Exchange(question=f'q{minute}', answer=f'a{minute}') for minute in range(2, 12))
    assert all(type(exchange) is Exchange for exchange in history)


def test_save_answered_stores_everything_that_produced_it(store, priced):
    conversation_id = store.open(None)
    usage = Usage(model_id='claude-haiku-5-5', input_tokens=1200, output_tokens=300, stop_reason='max_tokens')

    message = save(
        store,
        conversation_id,
        knowledge=Knowledge(text='The log.', source_ids=('log',)),
        answer='Backends.',
        usages=(usage,),
        cut_off=True,
        prompt_version='clio-v1',
        prompt_hash='abc123',
    )

    assert message.conversation_id == conversation_id
    assert message.created_at == START
    assert (message.question, message.answer, message.page_language) == ('What does Nestor build?', 'Backends.', 'en')
    assert (message.reason, message.error_kind) == ('answered', None)
    assert (message.model_id, message.input_tokens, message.output_tokens) == ('claude-haiku-5-5', 1200, 300)
    assert message.latency_ms == 850
    assert message.cost_eur == Decimal('0.030000')
    assert priced == [(usage, PRICES)]
    assert message.cut_off is True
    assert (message.prompt_version, message.prompt_hash) == ('clio-v1', 'abc123')
    assert message.source_ids == ['log']


def test_save_static_reply_leaves_unfilled_fields_null(store, priced):
    message = save(store, store.open(None), reason=Reason.DISABLED, answer='Clio is resting.')

    assert message.reason == 'disabled'
    assert message.answer == 'Clio is resting.'
    for name in ('model_id', 'input_tokens', 'output_tokens', 'cost_eur', 'prompt_version', 'prompt_hash'):
        assert getattr(message, name) is None, name
    assert message.source_ids is None
    assert message.cut_off is False
    assert priced == []


def test_save_error_stores_its_kind_and_no_answer(store):
    message = save(store, store.open(None), reason=Reason.ERROR, answer=None, error_kind='TimeoutError')

    assert (message.reason, message.answer, message.error_kind) == ('error', None, 'TimeoutError')


def test_save_with_two_usages_sums_tokens_and_cost(store, priced):
    first = Usage(model_id='claude-haiku-5-5', input_tokens=100, output_tokens=40, stop_reason='end_turn')
    second = Usage(model_id='claude-sonnet-5-5', input_tokens=200, output_tokens=60, stop_reason='end_turn')

    message = save(store, store.open(None), usages=(first, second))

    assert (message.input_tokens, message.output_tokens) == (300, 100)
    assert message.cost_eur == Decimal('0.010000')
    assert message.model_id == 'claude-sonnet-5-5'


def test_save_error_after_a_model_call_keeps_its_usage_out_of_history(store, priced):
    conversation_id = store.open(None)
    usage = Usage(model_id='claude-haiku-5-5', input_tokens=100, output_tokens=40, stop_reason='end_turn')

    message = save(store, conversation_id, reason=Reason.ERROR, answer=None, error_kind='ValueError', usages=(usage,))

    assert (message.input_tokens, message.output_tokens, message.cost_eur) == (100, 40, Decimal('0.004000'))
    assert store.recent_exchanges(conversation_id, 10) == ()


@pytest.mark.parametrize('model', [Conversation, Message])
def test_admin_is_read_only(model, admin_user):
    request = RequestFactory().get('/admin/')
    request.user = admin_user
    model_admin = site._registry[model]

    assert model_admin.has_view_permission(request)
    assert not model_admin.has_add_permission(request)
    assert not model_admin.has_change_permission(request)
    assert not model_admin.has_delete_permission(request)


@pytest.mark.parametrize(('debug', 'mounted'), [(False, False), (True, True)])
def test_admin_is_mounted_only_in_debug(debug, mounted, settings):
    settings.DEBUG = debug
    import config.urls

    try:
        urls = importlib.reload(config.urls)
        assert any(str(pattern.pattern) == 'admin/' for pattern in urls.urlpatterns) is mounted
    finally:
        settings.DEBUG = False
        importlib.reload(config.urls)


REAL_PRICES = pricing.Prices(
    per_model={
        'claude-haiku-5-5': pricing.ModelPrice(input_usd_per_mtok=Decimal('1'), output_usd_per_mtok=Decimal('5')),
    },
    usd_to_eur=Decimal('1.25'),
)


def test_save_fixes_the_cost_from_the_real_prices():
    store = DjangoConversationStore(REAL_PRICES)
    usage = Usage(model_id='claude-haiku-5-5', input_tokens=1000, output_tokens=200, stop_reason='end_turn')

    message = save(store, store.open(None), usages=(usage,))

    # (1000 * 1 + 200 * 5) / 1M dollars, at 1.25 euros per dollar
    assert message.cost_eur == Decimal('0.002500')


def test_save_with_an_unpriced_model_keeps_the_message_without_a_cost(caplog):
    store = DjangoConversationStore(REAL_PRICES)
    usage = Usage(model_id='claude-unpriced-9', input_tokens=100, output_tokens=40, stop_reason='end_turn')
    conversation_id = store.open(None)

    message = save(store, conversation_id, question='Visitor text', answer='Model text', usages=(usage,))

    assert message.cost_eur is None
    assert (message.model_id, message.input_tokens, message.output_tokens) == ('claude-unpriced-9', 100, 40)
    [warning] = [record for record in caplog.records if record.name == 'assistant.adapters.django_store']
    assert warning.event == 'cost_unknown'
    assert warning.conversation_id == str(conversation_id)
    assert warning.model_ids == ['claude-unpriced-9']
    assert 'Visitor text' not in caplog.text and 'Model text' not in caplog.text
