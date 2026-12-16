"""Story 2.2: the `budget` stage stops spend at the monthly cap (FR11, ADR 2, AD-4, AD-7)."""

import uuid
from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal

import pytest
from django.core.exceptions import ImproperlyConfigured
from django.test import Client

from assistant.adapters.django_store import DjangoConversationStore
from assistant.core.messages import message_for
from assistant.core.pricing import ModelPrice
from assistant.core.runner import Runner
from assistant.core.stages.budget import Budget, month_bounds
from assistant.core.stages.generate import Generate, SystemPrompt
from assistant.core.stages.kill_switch import KillSwitch
from assistant.core.stages.knowledge import LookUpKnowledge
from assistant.core.turn import Continue, Reason, Reply, Turn
from assistant.persistence.models import Conversation, Message
from config import wiring
from tests.fakes import FakeClock, FakeConversationStore, FakeKnowledgeSource, FakeLanguageModel
from tests.test_project import _load_settings

CAP = Decimal('10')
NOV_30 = datetime(2026, 11, 30, 12, 0, tzinfo=UTC)
SETTINGS = {'DJANGO_SECRET_KEY': 'test-only', 'DATABASE_URL': 'postgres://assistant@localhost:5432/assistant'}


def _turn(started_at=NOV_30, page_language='en'):
    return Turn(
        conversation_id=uuid.uuid4(),
        message_id=uuid.uuid4(),
        started_at=started_at,
        question='Who is Nestor?',
        page_language=page_language,
        history=(),
    )


def _store_with(spend, at=NOV_30):
    store = FakeConversationStore()
    store.add_spend(at, spend)
    return store


# Month bounds


@pytest.mark.parametrize(
    ('at', 'start', 'end'),
    [
        (NOV_30, datetime(2026, 11, 1, tzinfo=UTC), datetime(2026, 12, 1, tzinfo=UTC)),
        (
            datetime(2026, 12, 31, 23, 59, 59, tzinfo=UTC),
            datetime(2026, 12, 1, tzinfo=UTC),
            datetime(2027, 1, 1, tzinfo=UTC),
        ),
        (datetime(2026, 12, 1, tzinfo=UTC), datetime(2026, 12, 1, tzinfo=UTC), datetime(2027, 1, 1, tzinfo=UTC)),
        (datetime(2028, 2, 29, 8, tzinfo=UTC), datetime(2028, 2, 1, tzinfo=UTC), datetime(2028, 3, 1, tzinfo=UTC)),
    ],
)
def test_the_month_is_the_utc_calendar_month_of_the_turn(at, start, end):
    assert month_bounds(at) == (start, end)


def test_a_time_in_another_zone_is_placed_in_its_utc_month():
    # 1 December 00:30 in UTC+1 is still 30 November in UTC
    at = datetime(2026, 12, 1, 0, 30, tzinfo=timezone(timedelta(hours=1)))
    assert month_bounds(at) == (datetime(2026, 11, 1, tzinfo=UTC), datetime(2026, 12, 1, tzinfo=UTC))


def test_a_naive_time_is_refused():
    with pytest.raises(ValueError):
        month_bounds(datetime(2026, 11, 30, 12, 0))


# The stage


def test_under_the_cap_the_turn_continues_with_the_months_spend():
    store = _store_with('9.99')
    outcome = Budget(store, CAP)(_turn())
    assert isinstance(outcome, Continue)
    assert outcome.turn.month_spend_eur == Decimal('9.99')
    assert store.spend_eur_calls == [(datetime(2026, 11, 1, tzinfo=UTC), datetime(2026, 12, 1, tzinfo=UTC))]


@pytest.mark.parametrize(('spend', 'language'), [('10', 'es'), ('10', 'en'), ('12', 'en'), ('12', 'es')])
def test_at_or_over_the_cap_the_turn_ends_with_the_budget_text_in_the_page_language(spend, language):
    turn = _turn(page_language=language)
    outcome = Budget(_store_with(spend), CAP)(turn)
    assert isinstance(outcome, Reply)
    assert outcome.reason is Reason.BUDGET_REACHED
    assert outcome.answer == message_for(Reason.BUDGET_REACHED, language)
    assert outcome.turn.month_spend_eur == Decimal(spend)
    assert outcome.turn.knowledge is None and outcome.turn.usages == ()


def test_a_cap_of_zero_blocks_every_turn():
    outcome = Budget(FakeConversationStore(), Decimal('0'))(_turn())
    assert isinstance(outcome, Reply)
    assert outcome.turn.month_spend_eur == Decimal('0')


def test_an_empty_month_spends_zero():
    outcome = Budget(FakeConversationStore(), CAP)(_turn())
    assert isinstance(outcome, Continue)
    assert outcome.turn.month_spend_eur == Decimal('0')


def test_other_months_are_ignored():
    store = FakeConversationStore()
    store.add_spend(datetime(2026, 10, 31, 23, 59, 59, tzinfo=UTC), '50')
    store.add_spend(datetime(2026, 11, 15, tzinfo=UTC), '3')
    store.add_spend(datetime(2026, 12, 1, tzinfo=UTC), '50')
    outcome = Budget(store, CAP)(_turn())
    assert isinstance(outcome, Continue)
    assert outcome.turn.month_spend_eur == Decimal('3')


def test_the_stage_changes_only_the_months_spend():
    turn = _turn()
    outcome = Budget(_store_with('1'), CAP)(turn)
    assert outcome.turn.month_spend_eur == Decimal('1')
    assert outcome.turn == Turn(**{**vars(turn), 'month_spend_eur': Decimal('1')})


# Through the runner


def _pipeline(store, clock, model, knowledge):
    return Runner(
        store,
        clock,
        (
            KillSwitch(enabled=True),
            Budget(store, CAP),
            LookUpKnowledge(knowledge),
            Generate(model, clock, SystemPrompt('v', 'h', '${log}')),
        ),
    )


def test_the_month_rolls_over_at_midnight_utc_on_the_first():
    store = FakeConversationStore()
    store.add_spend(datetime(2026, 11, 3, tzinfo=UTC), '10')
    clock = FakeClock(datetime(2026, 11, 30, 23, 59, tzinfo=UTC))
    model = FakeLanguageModel(text='Nestor builds Clio.')
    knowledge = FakeKnowledgeSource()
    runner = _pipeline(store, clock, model, knowledge)

    november = runner.run('Who is Nestor?', 'es')
    assert november.reason is Reason.BUDGET_REACHED
    assert november.answer == message_for(Reason.BUDGET_REACHED, 'es')
    assert model.calls == [] and knowledge.calls == []
    assert store.saved[-1].turn.month_spend_eur == Decimal('10')

    clock.set(datetime(2026, 12, 1, 0, 0, tzinfo=UTC))
    december = runner.run('Who is Nestor?', 'es')
    assert december.reason is Reason.ANSWERED
    assert december.answer == 'Nestor builds Clio.'
    assert len(model.calls) == 1
    assert store.saved[-1].turn.month_spend_eur == Decimal('0')


def test_a_disabled_turn_never_reads_the_spend():
    store = _store_with('0')
    runner = Runner(store, FakeClock(), (KillSwitch(enabled=False), Budget(store, CAP)))
    assert runner.run('Hi', 'en').reason is Reason.DISABLED
    assert store.spend_eur_calls == []


# Through the API, with the real runner and store


@pytest.mark.django_db
@pytest.mark.parametrize('language', ['es', 'en'])
def test_at_the_cap_the_api_answers_the_static_text_and_records_it_without_cost(monkeypatch, settings, language):
    store = DjangoConversationStore(settings.MODEL_PRICES)
    earlier = Conversation.objects.create()
    Message.objects.create(
        conversation=earlier,
        created_at=datetime(2026, 11, 2, tzinfo=UTC),
        question='',
        page_language='en',
        reason='answered',
        latency_ms=1,
        cost_eur=Decimal('10'),
    )
    model = FakeLanguageModel()
    knowledge = FakeKnowledgeSource()
    monkeypatch.setattr(wiring, '_runner', _pipeline(store, FakeClock(NOV_30), model, knowledge))

    response = Client().post(
        '/api/chat/', {'message': 'Who is Nestor?', 'page_language': language}, content_type='application/json'
    )

    assert response.status_code == 200
    body = response.json()
    assert body['reason'] == 'budget_reached'
    assert body['answer'] == message_for(Reason.BUDGET_REACHED, language)
    assert model.calls == [] and knowledge.calls == []
    message = Message.objects.get(conversation_id=body['conversation_id'])
    assert (message.reason, message.answer, message.page_language) == ('budget_reached', body['answer'], language)
    for name in ('model_id', 'input_tokens', 'output_tokens', 'cost_eur'):
        assert getattr(message, name) is None, name


# Settings


def test_the_cap_prices_and_rate_default_to_todays_values(monkeypatch):
    for name in (
        'ANTHROPIC_MONTHLY_BUDGET_EUR',
        'ANTHROPIC_MODEL_CHEAP',
        'ANTHROPIC_MODEL_STRONG',
        'ANTHROPIC_PRICE_CHEAP_INPUT_USD_PER_MTOK',
        'ANTHROPIC_PRICE_CHEAP_OUTPUT_USD_PER_MTOK',
        'ANTHROPIC_PRICE_STRONG_INPUT_USD_PER_MTOK',
        'ANTHROPIC_PRICE_STRONG_OUTPUT_USD_PER_MTOK',
        *CACHE_PRICE_VARIABLES,
        'ANTHROPIC_USD_TO_EUR',
        'EMBEDDING_MODEL',
        'EMBEDDING_PRICE_USD_PER_MTOK',
    ):
        monkeypatch.delenv(name, raising=False)
    module = _load_settings(monkeypatch, **SETTINGS)
    assert module.ANTHROPIC_MONTHLY_BUDGET_EUR == Decimal('10')
    assert isinstance(module.ANTHROPIC_MONTHLY_BUDGET_EUR, Decimal)
    prices = module.MODEL_PRICES
    assert dict(prices.per_model) == {
        'claude-haiku-5-5': prices.price_for('claude-haiku-5-5'),
        'claude-sonnet-5-5': prices.price_for('claude-sonnet-5-5'),
        'voyage-4': ModelPrice(Decimal('0.06'), Decimal('0')),
    }
    assert prices.price_for('claude-haiku-5-5').input_usd_per_mtok == Decimal('0.10')
    assert prices.price_for('claude-haiku-5-5').output_usd_per_mtok == Decimal('0.50')
    assert prices.price_for('claude-sonnet-5-5').input_usd_per_mtok == Decimal('2')
    assert prices.price_for('claude-sonnet-5-5').output_usd_per_mtok == Decimal('10')
    # The 5-minute cache write and the cache read, as checked on 2026-12-14 (story 19.1)
    assert prices.price_for('claude-haiku-5-5').cache_write_usd_per_mtok == Decimal('0.125')
    assert prices.price_for('claude-haiku-5-5').cache_read_usd_per_mtok == Decimal('0.01')
    assert prices.price_for('claude-sonnet-5-5').cache_write_usd_per_mtok == Decimal('2.50')
    assert prices.price_for('claude-sonnet-5-5').cache_read_usd_per_mtok == Decimal('0.10')
    assert prices.usd_to_eur == Decimal('1.00')


def _without_embedding_model(monkeypatch):
    for name in ('EMBEDDING_MODEL', 'EMBEDDING_PRICE_USD_PER_MTOK'):
        monkeypatch.delenv(name, raising=False)


def test_the_cap_prices_and_rate_come_from_the_environment(monkeypatch):
    _without_embedding_model(monkeypatch)
    module = _load_settings(
        monkeypatch,
        ANTHROPIC_MONTHLY_BUDGET_EUR='2.5',
        ANTHROPIC_MODEL_CHEAP='claude-small-1',
        ANTHROPIC_MODEL_STRONG='claude-large-1',
        ANTHROPIC_PRICE_CHEAP_INPUT_USD_PER_MTOK='0.2',
        ANTHROPIC_PRICE_CHEAP_OUTPUT_USD_PER_MTOK='1',
        ANTHROPIC_PRICE_STRONG_INPUT_USD_PER_MTOK='3',
        ANTHROPIC_PRICE_STRONG_OUTPUT_USD_PER_MTOK='15',
        ANTHROPIC_USD_TO_EUR='0.97',
        **SETTINGS,
    )
    assert module.ANTHROPIC_MONTHLY_BUDGET_EUR == Decimal('2.5')
    prices = module.MODEL_PRICES
    assert set(prices.per_model) == {'claude-small-1', 'claude-large-1', 'voyage-4'}
    assert prices.price_for('claude-small-1').input_usd_per_mtok == Decimal('0.2')
    assert prices.price_for('claude-small-1').output_usd_per_mtok == Decimal('1')
    assert prices.price_for('claude-large-1').input_usd_per_mtok == Decimal('3')
    assert prices.price_for('claude-large-1').output_usd_per_mtok == Decimal('15')
    assert prices.usd_to_eur == Decimal('0.97')


@pytest.mark.parametrize(
    'name',
    [
        'ANTHROPIC_MONTHLY_BUDGET_EUR',
        'ANTHROPIC_PRICE_CHEAP_INPUT_USD_PER_MTOK',
        'ANTHROPIC_PRICE_CHEAP_OUTPUT_USD_PER_MTOK',
        'ANTHROPIC_PRICE_STRONG_INPUT_USD_PER_MTOK',
        'ANTHROPIC_PRICE_STRONG_OUTPUT_USD_PER_MTOK',
        'ANTHROPIC_USD_TO_EUR',
    ],
)
@pytest.mark.parametrize('value', ['-1', 'ten', '', '10,5', 'NaN', 'Infinity', '1e'])
def test_a_bad_amount_stops_startup_naming_the_variable(monkeypatch, name, value):
    with pytest.raises(ImproperlyConfigured, match=name):
        _load_settings(monkeypatch, **{name: value}, **SETTINGS)


def test_a_cap_of_zero_is_allowed(monkeypatch):
    module = _load_settings(monkeypatch, ANTHROPIC_MONTHLY_BUDGET_EUR='0', **SETTINGS)
    assert module.ANTHROPIC_MONTHLY_BUDGET_EUR == Decimal('0')


@pytest.mark.parametrize(
    'name',
    [
        'ANTHROPIC_PRICE_CHEAP_INPUT_USD_PER_MTOK',
        'ANTHROPIC_PRICE_CHEAP_OUTPUT_USD_PER_MTOK',
        'ANTHROPIC_PRICE_STRONG_INPUT_USD_PER_MTOK',
        'ANTHROPIC_PRICE_STRONG_OUTPUT_USD_PER_MTOK',
    ],
)
def test_a_price_of_zero_stops_startup(monkeypatch, name):
    with pytest.raises(ImproperlyConfigured, match=name):
        _load_settings(monkeypatch, **{name: '0'}, **SETTINGS)


def test_a_rate_of_zero_stops_startup(monkeypatch):
    with pytest.raises(ImproperlyConfigured, match='ANTHROPIC_USD_TO_EUR'):
        _load_settings(monkeypatch, ANTHROPIC_USD_TO_EUR='0', **SETTINGS)


CACHE_PRICE_VARIABLES = tuple(
    f'ANTHROPIC_PRICE_{slot}_CACHE_{side}_USD_PER_MTOK'
    for slot in ('CHEAP', 'STRONG', 'GUARDRAIL')
    for side in ('WRITE', 'READ')
)


def _without_prices(monkeypatch):
    for slot in ('CHEAP', 'STRONG'):
        for side in ('INPUT', 'OUTPUT'):
            monkeypatch.delenv(f'ANTHROPIC_PRICE_{slot}_{side}_USD_PER_MTOK', raising=False)
    for name in CACHE_PRICE_VARIABLES:
        monkeypatch.delenv(name, raising=False)


def test_a_known_model_takes_its_own_default_price_whichever_slot_names_it(monkeypatch):
    _without_prices(monkeypatch)
    module = _load_settings(
        monkeypatch, ANTHROPIC_MODEL_CHEAP='claude-sonnet-5-5', ANTHROPIC_MODEL_STRONG='claude-haiku-5-5', **SETTINGS
    )
    assert module.MODEL_PRICES.price_for('claude-haiku-5-5') == ModelPrice(
        Decimal('0.10'), Decimal('0.50'), Decimal('0.125'), Decimal('0.01')
    )
    assert module.MODEL_PRICES.price_for('claude-sonnet-5-5') == ModelPrice(
        Decimal('2'), Decimal('10'), Decimal('2.50'), Decimal('0.10')
    )


def test_opus_is_known_with_its_cache_rates(monkeypatch):
    _without_prices(monkeypatch)
    module = _load_settings(monkeypatch, ANTHROPIC_MODEL_STRONG='claude-opus-5-5', **SETTINGS)
    assert module.MODEL_PRICES.price_for('claude-opus-5-5') == ModelPrice(
        Decimal('4'), Decimal('20'), Decimal('5'), Decimal('0.20')
    )


def test_the_cache_rates_take_their_environment_overrides(monkeypatch):
    _without_prices(monkeypatch)
    module = _load_settings(
        monkeypatch,
        ANTHROPIC_PRICE_CHEAP_CACHE_WRITE_USD_PER_MTOK='0.2',
        ANTHROPIC_PRICE_CHEAP_CACHE_READ_USD_PER_MTOK='0.02',
        **SETTINGS,
    )
    price = module.MODEL_PRICES.price_for(module.ANTHROPIC_MODEL_CHEAP)
    assert (price.cache_write_usd_per_mtok, price.cache_read_usd_per_mtok) == (Decimal('0.2'), Decimal('0.02'))


@pytest.mark.parametrize('side', ['WRITE', 'READ'])
def test_one_cache_rate_without_the_other_stops_startup(monkeypatch, side):
    _without_prices(monkeypatch)
    with pytest.raises(
        ImproperlyConfigured,
        match='Set both ANTHROPIC_PRICE_CHEAP_CACHE_WRITE_USD_PER_MTOK and '
        'ANTHROPIC_PRICE_CHEAP_CACHE_READ_USD_PER_MTOK, or neither',
    ):
        _load_settings(monkeypatch, **{f'ANTHROPIC_PRICE_CHEAP_CACHE_{side}_USD_PER_MTOK': '0.2'}, **SETTINGS)


def test_a_cache_rate_of_zero_stops_startup(monkeypatch):
    _without_prices(monkeypatch)
    with pytest.raises(ImproperlyConfigured, match='ANTHROPIC_PRICE_STRONG_CACHE_READ_USD_PER_MTOK'):
        _load_settings(
            monkeypatch,
            ANTHROPIC_PRICE_STRONG_CACHE_WRITE_USD_PER_MTOK='2.5',
            ANTHROPIC_PRICE_STRONG_CACHE_READ_USD_PER_MTOK='0',
            **SETTINGS,
        )


def test_another_model_may_be_priced_without_cache_rates(monkeypatch):
    _without_prices(monkeypatch)
    module = _load_settings(
        monkeypatch,
        ANTHROPIC_MODEL_CHEAP='claude-new-1',
        ANTHROPIC_PRICE_CHEAP_INPUT_USD_PER_MTOK='1',
        ANTHROPIC_PRICE_CHEAP_OUTPUT_USD_PER_MTOK='5',
        **SETTINGS,
    )
    assert module.MODEL_PRICES.price_for('claude-new-1') == ModelPrice(Decimal('1'), Decimal('5'))


@pytest.mark.parametrize('slot', ['CHEAP', 'STRONG'])
def test_another_model_without_its_prices_stops_startup_naming_the_variable_and_model(monkeypatch, slot):
    _without_prices(monkeypatch)
    with pytest.raises(ImproperlyConfigured, match=rf"ANTHROPIC_PRICE_{slot}_INPUT_USD_PER_MTOK.*'claude-new-1'"):
        _load_settings(monkeypatch, **{f'ANTHROPIC_MODEL_{slot}': 'claude-new-1'}, **SETTINGS)


def test_another_model_with_only_one_price_stops_startup(monkeypatch):
    _without_prices(monkeypatch)
    with pytest.raises(ImproperlyConfigured, match='ANTHROPIC_PRICE_CHEAP_OUTPUT_USD_PER_MTOK'):
        _load_settings(
            monkeypatch,
            ANTHROPIC_MODEL_CHEAP='claude-new-1',
            ANTHROPIC_PRICE_CHEAP_INPUT_USD_PER_MTOK='1',
            **SETTINGS,
        )


ONE_MODEL_PRICES = {
    'ANTHROPIC_PRICE_CHEAP_INPUT_USD_PER_MTOK': '1',
    'ANTHROPIC_PRICE_CHEAP_OUTPUT_USD_PER_MTOK': '5',
    'ANTHROPIC_PRICE_STRONG_INPUT_USD_PER_MTOK': '1',
    'ANTHROPIC_PRICE_STRONG_OUTPUT_USD_PER_MTOK': '5',
}


def test_one_model_at_two_prices_stops_startup(monkeypatch):
    with pytest.raises(ImproperlyConfigured, match='ANTHROPIC_MODEL_STRONG'):
        _load_settings(
            monkeypatch,
            ANTHROPIC_MODEL_CHEAP='claude-one',
            ANTHROPIC_MODEL_STRONG='claude-one',
            **{**ONE_MODEL_PRICES, 'ANTHROPIC_PRICE_STRONG_OUTPUT_USD_PER_MTOK': '6'},
            **SETTINGS,
        )


def test_one_model_at_one_price_is_allowed(monkeypatch):
    _without_embedding_model(monkeypatch)
    module = _load_settings(
        monkeypatch,
        ANTHROPIC_MODEL_CHEAP='claude-one',
        ANTHROPIC_MODEL_STRONG='claude-one',
        **ONE_MODEL_PRICES,
        **SETTINGS,
    )
    assert dict(module.MODEL_PRICES.per_model) == {
        'claude-one': ModelPrice(Decimal('1'), Decimal('5')),
        'voyage-4': ModelPrice(Decimal('0.06'), Decimal('0')),
    }
