"""Story 22.2: what `replay_conversations` reads from the database, and the bound it puts on a turn (AD-55)."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from assistant.core.pricing import ModelPrice, Prices
from assistant.persistence.models import Conversation, KnowledgeChunk, Message, PageEvent
from evals.management.commands.replay_conversations import Command
from evals.replay import BEFORE, StoredTurn, after, read_stored

pytestmark = pytest.mark.django_db

NOW = datetime(2026, 12, 17, 12, 0, tzinfo=UTC)


def conversation(created_at):
    created = Conversation.objects.create()
    Conversation.objects.filter(pk=created.pk).update(created_at=created_at)
    return created


def message(owner, created_at, question='What does Nestor build?', answer='Web applications.', cost='0.003'):
    return Message.objects.create(
        conversation=owner,
        created_at=created_at,
        question=question,
        answer=answer,
        page_language='en',
        page_path='/en/',
        reason='answered',
        latency_ms=900,
        cost_eur=Decimal(cost),
    )


def test_it_reads_the_whole_conversations_of_the_last_90_days_with_their_events():
    old = conversation(NOW - timedelta(days=91))
    message(old, NOW - timedelta(days=91))
    recent = conversation(NOW - timedelta(days=2))
    first = NOW - timedelta(days=2)
    message(recent, first + timedelta(minutes=5), question='And his stack?')
    message(recent, first)
    PageEvent.objects.create(
        conversation=recent, event_id='open-case', page_path='/en/cases/wms/', occurred_at=first + timedelta(minutes=1)
    )
    forgotten = conversation(NOW - timedelta(days=1))
    message(forgotten, NOW - timedelta(days=1), question='', answer='')

    selection = read_stored(NOW)

    assert selection.emptied == 1
    (replayed,) = selection.conversations
    assert [turn.at for turn in replayed.turns] == [first, first + timedelta(minutes=5)]
    assert [turn.question for turn in replayed.turns] == ['What does Nestor build?', 'And his stack?']
    assert replayed.turns[0].events == ()
    (event,) = replayed.turns[1].events
    assert (event.id, event.path, event.at) == ('open-case', '/en/cases/wms/', first + timedelta(minutes=1))
    assert replayed.turns[0].cost_eur == Decimal('0.003') and replayed.turns[0].page_path == '/en/'
    # Reading changes nothing
    assert Message.objects.count() == 4


def test_the_bound_grows_with_the_history_and_prices_the_strong_model_when_the_router_is_on(settings):
    KnowledgeChunk.objects.create(
        id='cases/wms',
        file='cases.md',
        title='WMS',
        language='en',
        text='A warehouse system. ' * 50,
        content_hash='hash',
        embedding_model=settings.EMBEDDING_MODEL,
        embedding=[0.0] * settings.EMBEDDING_DIMENSIONS,
    )
    cheap, strong = settings.ANTHROPIC_MODEL_CHEAP, settings.ANTHROPIC_MODEL_STRONG
    prices = Prices(
        per_model={
            cheap: ModelPrice(Decimal(1), Decimal(5), Decimal('1.25'), Decimal('0.1')),
            strong: ModelPrice(Decimal(10), Decimal(50), Decimal('12.5'), Decimal(1)),
            settings.GUARDRAIL_MODEL: ModelPrice(Decimal(1), Decimal(5), Decimal('1.25'), Decimal('0.1')),
            settings.EMBEDDING_MODEL: ModelPrice(Decimal('0.1'), Decimal(0)),
        },
        usd_to_eur=Decimal(1),
    )
    bound = Command()._bound(prices)
    turn = StoredTurn(at=NOW, question='What does Nestor build?', page_language='en')

    assert Decimal(0) < bound(turn, 0, BEFORE) < bound(turn, 10_000, BEFORE)
    assert bound(turn, 0, after(router=True)) > bound(turn, 0, after(router=False))
