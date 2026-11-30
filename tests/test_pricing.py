"""AD-15: `cost_eur` is the only cost function, priced per model from configuration."""

from decimal import Decimal

import pytest
from django.conf import settings

from assistant.core.ports import Usage
from assistant.core.pricing import ModelPrice, Prices, UnknownModelError, ceiling_cost_eur, cost_eur

PRICES = Prices(
    per_model={'claude-haiku-5-5': ModelPrice(input_usd_per_mtok=Decimal('0.10'), output_usd_per_mtok=Decimal('0.50'))},
    usd_to_eur=Decimal('0.95'),
)


def _usage(model_id='claude-haiku-5-5', input_tokens=1_000_000, output_tokens=1_000_000):
    return Usage(model_id=model_id, input_tokens=input_tokens, output_tokens=output_tokens, stop_reason='end_turn')


def test_cost_is_input_and_output_tokens_at_their_prices_converted_to_euros():
    assert cost_eur(_usage(), PRICES) == Decimal('0.57')  # (0.10 + 0.50) * 0.95


def test_cost_is_exact_for_a_small_call():
    cost = cost_eur(_usage(input_tokens=2_000, output_tokens=300), PRICES)
    assert cost == (Decimal(2_000) * Decimal('0.10') + Decimal(300) * Decimal('0.50')) / 1_000_000 * Decimal('0.95')
    assert isinstance(cost, Decimal)


def test_no_tokens_cost_nothing():
    assert cost_eur(_usage(input_tokens=0, output_tokens=0), PRICES) == 0


def test_a_dated_snapshot_is_priced_as_its_alias():
    assert cost_eur(_usage(model_id='claude-haiku-5-5-20261001'), PRICES) == cost_eur(_usage(), PRICES)


@pytest.mark.parametrize('model_id', ['claude-unknown', 'claude-haiku-5-5-preview', 'claude-haiku-5', ''])
def test_an_unknown_model_raises(model_id):
    with pytest.raises(UnknownModelError) as raised:
        cost_eur(_usage(model_id=model_id), PRICES)
    assert isinstance(raised.value, LookupError)


def test_prices_cannot_be_changed_after_they_are_built():
    with pytest.raises(TypeError):
        PRICES.per_model['claude-free'] = ModelPrice(Decimal(0), Decimal(0))


def test_settings_price_both_configured_models_with_a_positive_rate():
    # The default values are pinned in isolation in test_budget.py; the live settings may come from a .env
    prices = settings.MODEL_PRICES
    for model_id in (settings.ANTHROPIC_MODEL_CHEAP, settings.ANTHROPIC_MODEL_STRONG):
        price = prices.price_for(model_id)
        assert price.input_usd_per_mtok > 0 and price.output_usd_per_mtok > 0
    assert prices.usd_to_eur > 0


TWO_MODELS = Prices(
    per_model={
        'claude-cheap': ModelPrice(input_usd_per_mtok=Decimal('3'), output_usd_per_mtok=Decimal('1')),
        'claude-strong': ModelPrice(input_usd_per_mtok=Decimal('2'), output_usd_per_mtok=Decimal('10')),
    },
    usd_to_eur=Decimal('0.95'),
)


def test_the_ceiling_takes_the_highest_input_and_output_prices_even_of_two_models():
    assert TWO_MODELS.ceiling() == ModelPrice(input_usd_per_mtok=Decimal('3'), output_usd_per_mtok=Decimal('10'))


def test_unpriced_tokens_cost_the_ceiling_converted_to_euros():
    assert ceiling_cost_eur(1_000_000, 1_000_000, TWO_MODELS) == Decimal('12.35')  # (3 + 10) * 0.95


def test_the_ceiling_cost_shares_the_arithmetic_of_cost_eur():
    ceiling = Prices(per_model={'claude-ceiling': TWO_MODELS.ceiling()}, usd_to_eur=TWO_MODELS.usd_to_eur)
    usage = _usage(model_id='claude-ceiling', input_tokens=2_000, output_tokens=300)
    assert ceiling_cost_eur(2_000, 300, TWO_MODELS) == cost_eur(usage, ceiling)


def test_no_configured_model_has_no_ceiling():
    with pytest.raises(UnknownModelError):
        Prices(per_model={}, usd_to_eur=Decimal(1)).ceiling()
