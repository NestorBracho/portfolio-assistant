"""Story 21.1: what a message records of the router, the store's route history, the admin and the migration (FR134;
AD-8, AD-14, AD-16, AD-53)."""

import uuid
from datetime import UTC, datetime
from importlib import import_module

import pytest
from django.conf import settings
from django.contrib.admin.sites import site

from assistant.adapters.django_store import DjangoConversationStore
from assistant.core.ports import RouteHistory, TurnRecord, Usage
from assistant.core.turn import CAPPED, COMPLEX, ROUTER_OFF, SIMPLE, STRONG_LIMIT, Reason, Turn
from assistant.persistence.models import Conversation, Message

START = datetime(2026, 12, 17, 12, 0, tzinfo=UTC)
STRONG = 'claude-sonnet-5-5'


def _save(conversation_id, *, complexity=None, route=None, model=STRONG, reason=Reason.ANSWERED):
    usages = () if model is None else (Usage(model, 100, 20, 'end_turn'),)
    turn = Turn(
        conversation_id=conversation_id,
        message_id=uuid.uuid4(),
        started_at=START,
        question='Hi',
        page_language='en',
        history=(),
        guard_verdict='pass',
        guard_complexity=complexity,
        route=route,
        routed_model=None if route is None else model,
        usages=usages,
    )
    DjangoConversationStore(settings.MODEL_PRICES).save(
        TurnRecord(turn=turn, reason=reason, answer='Hello.', latency_ms=5, error_kind=None)
    )
    return turn.message_id


@pytest.mark.django_db
@pytest.mark.parametrize('route', [None, SIMPLE, COMPLEX, ROUTER_OFF, STRONG_LIMIT, CAPPED])
def test_a_message_stores_its_route_beside_the_label(route):
    conversation = Conversation.objects.create()
    message_id = _save(conversation.id, complexity=SIMPLE, route=route)
    message = Message.objects.get(pk=message_id)
    assert (message.route, message.guard_complexity) == (route, SIMPLE)


@pytest.mark.django_db
def test_the_route_history_reads_every_message_of_the_conversation():
    conversation = Conversation.objects.create()
    other = Conversation.objects.create()
    # A complex question long ago, then more turns than the history loads, one of them a static reply
    _save(conversation.id, complexity=COMPLEX, route=COMPLEX)
    for _ in range(12):
        _save(conversation.id, complexity=SIMPLE, route=COMPLEX)
    _save(conversation.id, route=COMPLEX, reason=Reason.TOOL_LIMIT)
    # Not strong turns: the router off, past the limit, and a turn served without a model call (a cache hit)
    _save(conversation.id, complexity=COMPLEX, route=ROUTER_OFF, model='claude-haiku-5-5')
    _save(conversation.id, route=STRONG_LIMIT, model='claude-haiku-5-5')
    _save(conversation.id, route=COMPLEX, model=None)
    _save(other.id, complexity=COMPLEX, route=COMPLEX)

    store = DjangoConversationStore(settings.MODEL_PRICES)
    assert store.route_history(conversation.id) == RouteHistory(complex_before=True, strong_turns=14)
    assert store.route_history(uuid.uuid4()) == RouteHistory()


@pytest.mark.django_db
def test_a_conversation_without_a_complex_label_has_no_complex_question_before():
    conversation = Conversation.objects.create()
    _save(conversation.id, complexity=SIMPLE, route=SIMPLE, model='claude-haiku-5-5')
    _save(conversation.id, route=ROUTER_OFF, model='claude-haiku-5-5')
    assert DjangoConversationStore(settings.MODEL_PRICES).route_history(conversation.id) == RouteHistory(False, 0)


def test_the_route_migration_only_adds_a_nullable_column():
    module = import_module('assistant.persistence.migrations.0018_message_route')
    [operation] = module.Migration.operations
    assert (type(operation).__name__, operation.name) == ('AddField', 'route')
    assert operation.field.null
    assert module.Migration.dependencies == [('persistence', '0017_message_embedding_cache_and_cache_keys')]


def test_the_admin_filters_messages_by_model_and_route_and_shows_the_route_read_only():
    model_admin = site._registry[Message]
    assert {'model_id', 'route'} <= set(model_admin.list_filter)
    assert 'route' in model_admin.list_display
    assert 'route' in model_admin.readonly_fields
