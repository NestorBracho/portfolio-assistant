"""AD-15: `cost_eur` is the only cost function, priced per model from configuration."""

from decimal import Decimal

import pytest
from django.conf import settings

from assistant.core.ports import Usage
from assistant.core.pricing import ModelPrice, Prices, UnknownModelError, cost_eur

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


def test_settings_price_the_cheap_model_and_err_high_on_the_rate():
    prices = settings.MODEL_PRICES
    assert prices.price_for(settings.ANTHROPIC_MODEL_CHEAP)
    assert prices.price_for('claude-haiku-5-5') == ModelPrice(Decimal('0.10'), Decimal('0.50'))
    assert prices.price_for('claude-sonnet-5-5') == ModelPrice(Decimal('2'), Decimal('10'))
    assert prices.usd_to_eur == Decimal('1.00')
