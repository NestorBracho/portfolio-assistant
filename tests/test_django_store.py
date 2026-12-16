"""The PostgreSQL-backed `ConversationStore` (story 1.6: FR6, AD-8, AD-10, AD-15, AD-16)."""

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from assistant.adapters.django_store import DjangoConversationStore
from assistant.core import pricing
from assistant.core.ports import ConversationStore, Exchange, Knowledge, PageEvent, TurnRecord, Usage
from assistant.core.stages.budget import Budget
from assistant.core.turn import Continue, Reason, Reply, ToolCallRecord, Turn
from assistant.persistence.models import Conversation, Message
from assistant.persistence.models import PageEvent as PageEventRow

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


def test_a_new_conversation_and_message_start_unlabelled_and_unflagged(store):
    conversation_id = store.open(None)
    message = save(store, conversation_id)

    assert Conversation.objects.get(pk=conversation_id).visitor_type == 'unlabelled'
    assert (message.bad_answer, message.bad_answer_note) == (False, '')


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


EMBEDDING = Usage(model_id='voyage-4', input_tokens=50_000, output_tokens=0, stop_reason='embedding')
RETRIEVAL_PRICES = pricing.Prices(
    per_model={
        'claude-haiku-5-5': pricing.ModelPrice(input_usd_per_mtok=Decimal('1'), output_usd_per_mtok=Decimal('5')),
        'voyage-4': pricing.ModelPrice(input_usd_per_mtok=Decimal('0.06'), output_usd_per_mtok=Decimal('0')),
    },
    usd_to_eur=Decimal('1.25'),
)


def _retrieved(usages=(EMBEDDING,), index_version='v' * 64):
    return Knowledge(text='Core.', source_ids=('log', 'cv/a'), usages=usages, index_version=index_version)


def test_save_prices_the_embedding_into_the_cost_and_keeps_tokens_the_models():
    store = DjangoConversationStore(RETRIEVAL_PRICES)
    usage = Usage(model_id='claude-haiku-5-5', input_tokens=1000, output_tokens=200, stop_reason='end_turn')

    message = save(store, store.open(None), knowledge=_retrieved(), usages=(usage,))

    # (1000 * 1 + 200 * 5 + 50000 * 0.06) / 1M dollars, at 1.25 euros per dollar
    assert message.cost_eur == Decimal('0.006250')
    assert (message.model_id, message.input_tokens, message.output_tokens) == ('claude-haiku-5-5', 1000, 200)
    assert message.index_version == 'v' * 64
    assert message.source_ids == ['log', 'cv/a']


def test_save_prices_both_usage_tuples_through_the_one_cost_function(store, priced):
    usage = Usage(model_id='claude-haiku-5-5', input_tokens=100, output_tokens=40, stop_reason='end_turn')

    save(store, store.open(None), knowledge=_retrieved(), usages=(usage,))

    assert priced == [(usage, PRICES), (EMBEDDING, PRICES)]


def test_an_error_after_the_embedding_keeps_its_cost_without_model_or_tokens():
    store = DjangoConversationStore(RETRIEVAL_PRICES)

    message = save(
        store, store.open(None), reason=Reason.ERROR, answer=None, error_kind='APIError', knowledge=_retrieved()
    )

    # 50000 * 0.06 / 1M dollars, at 1.25
    assert message.cost_eur == Decimal('0.003750')
    assert (message.model_id, message.input_tokens, message.output_tokens) == (None, None, None)


def test_knowledge_without_an_index_stores_a_null_version(store):
    message = save(store, store.open(None), knowledge=Knowledge(text='Core.', source_ids=('log',)))

    assert message.index_version is None
    assert message.cost_eur is None
    assert (message.knowledge_degraded, message.knowledge_degraded_kind) == (False, None)


def test_a_degraded_turn_stores_the_flag_its_kind_and_the_kept_embeddings_cost():
    store = DjangoConversationStore(RETRIEVAL_PRICES)
    knowledge = Knowledge(
        text='Core.',
        source_ids=('log',),
        usages=(EMBEDDING,),
        index_version='v' * 64,
        degraded=True,
        degraded_kind='OperationalError',
    )
    usage = Usage(model_id='claude-haiku-5-5', input_tokens=1000, output_tokens=200, stop_reason='end_turn')

    message = save(store, store.open(None), knowledge=knowledge, usages=(usage,))

    assert (message.knowledge_degraded, message.knowledge_degraded_kind) == (True, 'OperationalError')
    assert message.index_version == 'v' * 64
    assert message.source_ids == ['log']
    # (1000 * 1 + 200 * 5 + 50000 * 0.06) / 1M dollars, at 1.25 euros per dollar: the embedding is still billed
    assert message.cost_eur == Decimal('0.006250')


def test_a_turn_that_never_looked_for_knowledge_stores_null_degradation(store):
    message = save(store, store.open(None), reason=Reason.BUDGET_REACHED, answer='Static.')

    assert (message.knowledge_degraded, message.knowledge_degraded_kind) == (None, None)


def _answering_record(store, cited_source_ids):
    turn = make_turn(store.open(None), answer='Backends.', cited_source_ids=cited_source_ids)
    store.save(TurnRecord(turn=turn, reason=Reason.ANSWERED, answer=turn.answer, latency_ms=850, error_kind=None))
    return Message.objects.get(pk=turn.message_id)


def test_an_answer_stores_the_sections_it_cites_in_order(store):
    assert _answering_record(store, ('case/b', 'cv/a')).cited_source_ids == ['case/b', 'cv/a']


def test_an_answer_citing_nothing_stores_an_empty_list(store):
    assert _answering_record(store, ()).cited_source_ids == []


@pytest.mark.parametrize(
    ('reason', 'answer', 'error_kind'),
    [(Reason.DISABLED, 'Static.', None), (Reason.RATE_LIMITED, 'Static.', None), (Reason.ERROR, None, 'Boom')],
)
def test_a_turn_the_model_never_answered_stores_null_citations(store, reason, answer, error_kind):
    message = save(store, store.open(None), reason=reason, answer=answer, error_kind=error_kind)

    assert message.cited_source_ids is None


def test_an_error_after_generate_wrote_an_answer_stores_null_citations(store):
    turn = make_turn(store.open(None), answer=' ', cited_source_ids=('cv/a',))
    store.save(TurnRecord(turn=turn, reason=Reason.ERROR, answer=None, latency_ms=850, error_kind='NoAnswerError'))

    assert Message.objects.get(pk=turn.message_id).cited_source_ids is None


# Story 19.1 (FR114, FR134, AD-8, AD-15): cache tokens, and the cost by component

CACHE_PRICES = pricing.Prices(
    per_model={
        'claude-haiku-5-5': pricing.ModelPrice(Decimal('1'), Decimal('5'), Decimal('1.25'), Decimal('0.1')),
        'claude-plain': pricing.ModelPrice(Decimal('2'), Decimal('4')),
        'voyage-4': pricing.ModelPrice(Decimal('0.06'), Decimal('0')),
    },
    usd_to_eur=Decimal('1'),
)
GUARD = Usage(model_id='claude-haiku-5-5', input_tokens=400, output_tokens=20, stop_reason='end_turn')


def test_save_records_the_cache_tokens_and_the_cost_by_component():
    store = DjangoConversationStore(CACHE_PRICES)
    first = Usage('claude-haiku-5-5', 100, 50, 'tool_use', cache_write_tokens=4000, cache_read_tokens=0)
    second = Usage('claude-haiku-5-5', 30, 60, 'end_turn', cache_write_tokens=0, cache_read_tokens=4000)

    message = save(store, store.open(None), knowledge=_retrieved(), usages=(first, second), guard_usages=(GUARD,))

    # Answering: 130 x 1 + 110 x 5 + 4000 x 1.25 + 4000 x 0.1 = 6080 USD per million; classifier 400 + 100 = 500;
    # embedding 50000 x 0.06 = 3000
    assert (message.input_tokens, message.output_tokens) == (130, 110)
    assert (message.cache_write_tokens, message.cache_read_tokens) == (4000, 4000)
    assert message.cost_answering_eur == Decimal('0.006080')
    assert message.cost_classifier_eur == Decimal('0.000500')
    assert message.cost_embedding_eur == Decimal('0.003000')
    assert message.cost_eur == Decimal('0.009580')


def test_a_turn_without_a_component_stores_it_null():
    store = DjangoConversationStore(CACHE_PRICES)

    message = save(store, store.open(None), reason=Reason.OFF_TOPIC, answer='Off topic.', guard_usages=(GUARD,))

    assert (message.cache_write_tokens, message.cache_read_tokens, message.cost_answering_eur) == (None, None, None)
    assert message.cost_embedding_eur is None
    assert message.cost_classifier_eur == message.cost_eur == Decimal('0.000500')


@pytest.mark.parametrize(
    'usage',
    [
        Usage('claude-unpriced-9', 100, 40, 'end_turn'),
        # Priced, but no cache rate for the tokens it read
        Usage('claude-plain', 100, 40, 'end_turn', cache_read_tokens=1000),
    ],
    ids=['unknown-model', 'missing-cache-rate'],
)
def test_an_unpriced_answering_call_leaves_its_cost_null_and_keeps_the_other_components(usage, caplog):
    store = DjangoConversationStore(CACHE_PRICES)
    conversation_id = store.open(None)

    message = save(store, conversation_id, usages=(usage,), guard_usages=(GUARD,), knowledge=_retrieved())

    assert message.cost_eur is None and message.cost_answering_eur is None
    assert (message.cost_classifier_eur, message.cost_embedding_eur) == (Decimal('0.000500'), Decimal('0.003000'))
    [warning] = [record for record in caplog.records if record.name == 'assistant.adapters.django_store']
    assert warning.event == 'cost_unknown'
    # The month's spend counts it at the ceiling (input 2, output 5, cache read 2: no cache rate is below the highest
    # input rate), its cache tokens included, plus its recorded components: 100 x 2 + 40 x 5 + cache reads x 2, then
    # 0.0005 + 0.003
    expected = (Decimal(200 + 200) + Decimal(usage.cache_read_tokens) * 2) / 1_000_000
    assert store.spend_eur(START - timedelta(days=1), START + timedelta(days=1)) == expected + Decimal('0.003500')


UNPRICED_GUARD = Usage('claude-unpriced-9', 400, 20, 'end_turn')
UNPRICED_EMBEDDING = Usage('voyage-unpriced', 50_000, 0, 'embedding')
HAIKU_ANSWER = Usage('claude-haiku-5-5', 100, 40, 'end_turn')


@pytest.mark.parametrize(
    ('fields', 'stored', 'spend'),
    [
        # An off_topic turn whose only call is an unpriced classifier: 400 x 2 + 20 x 5 at the ceiling
        (
            {'reason': Reason.OFF_TOPIC, 'answer': 'Off topic.', 'guard_usages': (UNPRICED_GUARD,)},
            (None, Decimal('0.000900'), None),
            Decimal('0.000900'),
        ),
        # An answered turn (100 x 1 + 40 x 5) with an unpriced classifier
        (
            {'usages': (HAIKU_ANSWER,), 'guard_usages': (UNPRICED_GUARD,)},
            (Decimal('0.000300'), Decimal('0.000900'), None),
            Decimal('0.001200'),
        ),
        # An unpriced embedding: 50000 x 2 at the ceiling
        (
            {'usages': (HAIKU_ANSWER,), 'knowledge': _retrieved(usages=(UNPRICED_EMBEDDING,))},
            (Decimal('0.000300'), None, Decimal('0.100000')),
            Decimal('0.100300'),
        ),
    ],
    ids=['classifier-only', 'answered-with-classifier', 'embedding'],
)
def test_an_unpriced_classifier_or_embedding_is_stored_at_the_ceiling_and_counted(fields, stored, spend, caplog):
    store = DjangoConversationStore(CACHE_PRICES)
    conversation_id = store.open(None)

    message = save(store, conversation_id, **fields)

    assert message.cost_eur is None
    assert (message.cost_answering_eur, message.cost_classifier_eur, message.cost_embedding_eur) == stored
    [warning] = [record for record in caplog.records if record.name == 'assistant.adapters.django_store']
    assert warning.event == 'cost_unknown'
    assert store.spend_eur(START - timedelta(days=1), START + timedelta(days=1)) == spend


class TestSpend:
    """`spend_eur` sums the messages of `[start, end)` (AD-7), counting unpriced tokens at the ceiling (story 2.2)."""

    NOV = (datetime(2026, 11, 1, tzinfo=UTC), datetime(2026, 12, 1, tzinfo=UTC))
    # The ceiling is input 2 (strong) and output 5 (cheap), at 1.25 euros per dollar
    CEILING_PRICES = pricing.Prices(
        per_model={
            'claude-cheap': pricing.ModelPrice(input_usd_per_mtok=Decimal('1'), output_usd_per_mtok=Decimal('5')),
            'claude-strong': pricing.ModelPrice(input_usd_per_mtok=Decimal('2'), output_usd_per_mtok=Decimal('4')),
        },
        usd_to_eur=Decimal('1.25'),
    )

    @pytest.fixture
    def add(self):
        conversation = Conversation.objects.create()

        def add(created_at, cost_eur=None, input_tokens=None, output_tokens=None, **fields):
            Message.objects.create(
                conversation=conversation,
                created_at=created_at,
                question='',
                page_language='en',
                reason=Reason.ANSWERED.value,
                latency_ms=1,
                cost_eur=cost_eur,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                **fields,
            )

        return add

    def test_no_messages_spend_zero(self):
        spend = DjangoConversationStore(self.CEILING_PRICES).spend_eur(*self.NOV)
        assert spend == Decimal('0')
        assert isinstance(spend, Decimal)

    def test_sums_the_costs_of_the_month_only(self, add):
        add(datetime(2026, 10, 31, 23, 59, 59, 999999, tzinfo=UTC), Decimal('7'))
        add(datetime(2026, 11, 1, tzinfo=UTC), Decimal('1.5'))
        add(datetime(2026, 11, 30, 23, 59, 59, 999999, tzinfo=UTC), Decimal('0.000250'))
        add(datetime(2026, 12, 1, tzinfo=UTC), Decimal('9'))
        assert DjangoConversationStore(self.CEILING_PRICES).spend_eur(*self.NOV) == Decimal('1.500250')

    def test_static_replies_without_tokens_add_nothing(self, add):
        add(datetime(2026, 11, 5, tzinfo=UTC), Decimal('2'))
        add(datetime(2026, 11, 6, tzinfo=UTC))
        assert DjangoConversationStore(self.CEILING_PRICES).spend_eur(*self.NOV) == Decimal('2')

    def test_an_unpriced_message_counts_at_the_highest_prices_and_stays_null(self, add):
        add(datetime(2026, 11, 5, tzinfo=UTC), Decimal('2'))
        add(datetime(2026, 11, 6, tzinfo=UTC), None, 1_000_000, 1_000_000)
        # 2 + (2 + 5) * 1.25
        assert DjangoConversationStore(self.CEILING_PRICES).spend_eur(*self.NOV) == Decimal('10.75')
        assert Message.objects.filter(cost_eur__isnull=True).count() == 1

    def test_an_unpriced_messages_cache_tokens_and_recorded_components_count(self, add):
        add(
            datetime(2026, 11, 6, tzinfo=UTC),
            None,
            0,
            0,
            cache_write_tokens=1_000_000,
            cache_read_tokens=1_000_000,
            cost_classifier_eur=Decimal('0.5'),
            cost_embedding_eur=Decimal('0.25'),
        )
        # No model configures a cache rate: both count at the highest input price, 2; (2 + 2) * 1.25 + 0.5 + 0.25
        assert DjangoConversationStore(self.CEILING_PRICES).spend_eur(*self.NOV) == Decimal('5.75')

    def test_a_priced_messages_components_are_not_counted_twice(self, add):
        add(
            datetime(2026, 11, 6, tzinfo=UTC),
            Decimal('1'),
            10,
            10,
            cost_answering_eur=Decimal('0.5'),
            cost_classifier_eur=Decimal('0.5'),
        )
        assert DjangoConversationStore(self.CEILING_PRICES).spend_eur(*self.NOV) == Decimal('1')

    def test_cache_tokens_alone_reach_the_cap(self):
        store = DjangoConversationStore(CACHE_PRICES)
        budget = Budget(store, Decimal('0.1'))
        turn = make_turn(store.open(None))
        assert isinstance(budget(turn), Continue)

        # A call whose only cost is its cache reads: 1M x 0.1 USD
        cached = Usage('claude-haiku-5-5', 0, 0, 'end_turn', cache_read_tokens=1_000_000)
        save(store, store.open(None), usages=(cached,))

        outcome = budget(turn)
        assert isinstance(outcome, Reply) and outcome.reason is Reason.BUDGET_REACHED

    def test_an_unpriced_message_of_another_month_is_ignored(self, add):
        add(datetime(2026, 12, 1, tzinfo=UTC), None, 1_000_000, 1_000_000)
        assert DjangoConversationStore(self.CEILING_PRICES).spend_eur(*self.NOV) == Decimal('0')

    def test_a_message_saved_by_the_store_counts_at_its_saved_cost(self):
        store = DjangoConversationStore(REAL_PRICES)
        usage = Usage(model_id='claude-haiku-5-5', input_tokens=1000, output_tokens=200, stop_reason='end_turn')
        save(store, store.open(None), usages=(usage,))
        assert store.spend_eur(*self.NOV) == Decimal('0.002500')

    def test_embedding_costs_alone_reach_the_cap(self):
        # A turn that failed after its embedding: the cost is the embedding's alone
        store = DjangoConversationStore(RETRIEVAL_PRICES)
        cap = Decimal('0.007')
        budget = Budget(store, cap)
        turn = make_turn(store.open(None))
        assert isinstance(budget(turn), Continue)

        save(store, store.open(None), reason=Reason.ERROR, answer=None, error_kind='APIError', knowledge=_retrieved())
        save(store, store.open(None), reason=Reason.ERROR, answer=None, error_kind='APIError', knowledge=_retrieved())

        assert store.spend_eur(*self.NOV) == Decimal('0.007500')
        outcome = budget(turn)
        assert isinstance(outcome, Reply) and outcome.reason is Reason.BUDGET_REACHED


def test_save_stores_the_page_path(store):
    conversation_id = store.open(None)
    assert save(store, conversation_id, page_path='/en/cases/wms/', page_title='Rebuilding a WMS').page_path == (
        '/en/cases/wms/'
    )
    assert save(store, conversation_id).page_path is None


def test_save_stores_each_tool_call_without_its_result(store):
    calls = (
        ToolCallRecord('get_case_study', 'ok', ('home-cases/portal/en',), {'slug': 'portal', 'language': 'en'}),
        ToolCallRecord('nope', 'invalid'),
    )

    message = save(store, store.open(None), tool_calls=calls)

    assert message.tool_calls == [
        {
            'name': 'get_case_study',
            'outcome': 'ok',
            'section_ids': ['home-cases/portal/en'],
            'arguments': {'slug': 'portal', 'language': 'en'},
            'lead_id': None,
        },
        {'name': 'nope', 'outcome': 'invalid', 'section_ids': [], 'arguments': None, 'lead_id': None},
    ]


def test_a_turn_without_tool_calls_stores_null(store):
    assert save(store, store.open(None)).tool_calls is None


def test_a_tool_limit_reply_is_stored_with_its_reason(store):
    message = save(store, store.open(None), reason=Reason.TOOL_LIMIT, answer='Static.')
    assert message.reason == 'tool_limit'


# Story 15.2 (AD-8, AD-37): page events and the catalog version


def test_exchanges_carry_the_time_their_turn_started(store):
    conversation_id = store.open(None)
    save(store, conversation_id, started_at=START)
    (exchange,) = store.recent_exchanges(conversation_id, 10)
    assert exchange.at == START


def test_a_message_records_the_catalog_version(store):
    conversation_id = store.open(None)
    assert save(store, conversation_id, catalog_version='catalog-v3').catalog_version == 'catalog-v3'
    assert save(store, conversation_id).catalog_version is None


def test_events_are_stored_and_the_last_ones_read_back_oldest_first(store):
    conversation_id = store.open(None)
    other = store.open(None)
    events = tuple(PageEvent(f'owl-{n}', '/es/cv/', START + timedelta(minutes=n)) for n in range(4))
    store.save_events(conversation_id, events)
    store.save_events(other, (PageEvent('owl-x', '/en/', START),))

    assert store.recent_events(conversation_id, 2) == events[2:]
    assert store.recent_events(conversation_id, 0) == ()
    row = PageEventRow.objects.get(event_id='owl-0')
    assert (row.conversation_id, row.page_path, row.occurred_at) == (conversation_id, '/es/cv/', START)


def test_a_purged_event_leaves_the_history(store):
    conversation_id = store.open(None)
    store.save_events(conversation_id, (PageEvent('owl-a', '/es/', START), PageEvent('owl-b', '/es/', START)))
    PageEventRow.objects.filter(event_id='owl-a').update(page_path='')
    assert [event.id for event in store.recent_events(conversation_id, 5)] == ['owl-b']


def test_an_event_already_stored_is_not_stored_again(store):
    # A widget retrying a failed request sends the same events again
    conversation_id = store.open(None)
    owl = PageEvent('owl-a', '/es/', START)
    store.save_events(conversation_id, (owl,))
    store.save_events(conversation_id, (owl, PageEvent('owl-a', '/es/', START + timedelta(seconds=1))))
    assert PageEventRow.objects.filter(conversation_id=conversation_id).count() == 2


# Story 15.6: a trigger turn stores an empty question and its trigger, and comes back in the history (AD-38)


def test_a_trigger_turn_is_stored_and_comes_back_in_the_history(store):
    from assistant.core.catalog import CatalogEntry, EntryKind

    owl = CatalogEntry('owl-first-click', EntryKind.TRIGGER, False, 'the owl was clicked', {'es': 'x', 'en': 'y'})
    conversation_id = store.open(None)
    save(store, conversation_id, question='before', answer='a0', started_at=START)
    save(store, conversation_id, question='', trigger=owl, answer='a1', started_at=START + timedelta(minutes=1))
    # A purged question without a trigger stays out
    save(store, conversation_id, question='', answer='a2', started_at=START + timedelta(minutes=2))

    assert Message.objects.filter(trigger='owl-first-click').values_list('question', flat=True).get() == ''
    assert store.recent_exchanges(conversation_id, 10) == (
        Exchange(question='before', answer='a0'),
        Exchange(question='', answer='a1', trigger='owl-first-click'),
    )
    assert Message.objects.filter(question='before').values_list('trigger', flat=True).get() is None
