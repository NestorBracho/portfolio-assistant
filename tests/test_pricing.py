"""AD-15: `cost_eur` is the only cost function, priced per model from configuration."""

from decimal import Decimal

import pytest
from django.conf import settings

from assistant.core.ports import Usage
from assistant.core.pricing import (
    MissingCacheRateError,
    ModelPrice,
    Prices,
    UnknownModelError,
    ceiling_cost_eur,
    cost_eur,
    priced_eur,
)

PRICES = Prices(
    per_model={'claude-haiku-5-5': ModelPrice(input_usd_per_mtok=Decimal('0.10'), output_usd_per_mtok=Decimal('0.50'))},
    usd_to_eur=Decimal('0.95'),
)


def _usage(model_id='claude-haiku-5-5', input_tokens=1_000_000, output_tokens=1_000_000, write=0, read=0):
    return Usage(
        model_id=model_id,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        stop_reason='end_turn',
        cache_write_tokens=write,
        cache_read_tokens=read,
    )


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
    # No model configures a cache rate: both take the highest input price, so no cache token is free
    assert TWO_MODELS.ceiling() == ModelPrice(Decimal('3'), Decimal('10'), Decimal('3'), Decimal('3'))


def test_unpriced_tokens_cost_the_ceiling_converted_to_euros():
    assert ceiling_cost_eur(_usage(model_id='claude-unknown'), TWO_MODELS) == Decimal('12.35')  # (3 + 10) * 0.95


def test_the_ceiling_cost_shares_the_arithmetic_of_cost_eur():
    ceiling = Prices(per_model={'claude-ceiling': TWO_MODELS.ceiling()}, usd_to_eur=TWO_MODELS.usd_to_eur)
    usage = _usage(model_id='claude-ceiling', input_tokens=2_000, output_tokens=300, write=500, read=7_000)
    assert ceiling_cost_eur(usage, TWO_MODELS) == cost_eur(usage, ceiling)


def test_no_configured_model_has_no_ceiling():
    with pytest.raises(UnknownModelError):
        Prices(per_model={}, usd_to_eur=Decimal(1)).ceiling()


# --- Story 19.1: the provider's cache tokens (FR114, AD-15) ---

HAIKU = ModelPrice(Decimal('0.10'), Decimal('0.50'), Decimal('0.125'), Decimal('0.01'))
NO_CACHE_RATE = ModelPrice(Decimal('1'), Decimal('5'))
CACHED = Prices(
    per_model={'claude-haiku-5-5': HAIKU, 'claude-plain': NO_CACHE_RATE},
    usd_to_eur=Decimal('0.95'),
)


def test_a_usage_without_cache_fields_has_no_cache_tokens():
    usage = Usage(model_id='claude-haiku-5-5', input_tokens=1, output_tokens=2, stop_reason='end_turn')
    assert (usage.cache_write_tokens, usage.cache_read_tokens) == (0, 0)


def test_cache_tokens_are_priced_at_their_own_rates():
    usage = _usage(write=1_000_000, read=1_000_000)
    assert cost_eur(usage, CACHED) == (
        Decimal('0.10') + Decimal('0.50') + Decimal('0.125') + Decimal('0.01')
    ) * Decimal('0.95')


def test_a_usage_without_cache_tokens_costs_as_before():
    assert cost_eur(_usage(), CACHED) == Decimal('0.57')  # (0.10 + 0.50) * 0.95


@pytest.mark.parametrize(('write', 'read'), [(1_000, 0), (0, 1_000), (1_000, 1_000)])
def test_cache_tokens_without_a_rate_raise_as_an_unknown_model(write, read):
    with pytest.raises(MissingCacheRateError) as raised:
        cost_eur(_usage(model_id='claude-plain', write=write, read=read), CACHED)
    assert isinstance(raised.value, UnknownModelError)


def test_cache_tokens_without_a_rate_price_the_whole_usage_at_the_ceiling():
    usage = _usage(model_id='claude-plain', input_tokens=1_000_000, output_tokens=1_000_000, read=1_000_000)
    # The ceiling: input 1, output 5, cache read 1 (Haiku's 0.01 is below the highest input rate)
    assert priced_eur(usage, CACHED) == (Decimal('1') + Decimal('5') + Decimal('1')) * Decimal('0.95')
    assert priced_eur(usage, CACHED) == ceiling_cost_eur(usage, CACHED)


def test_no_cache_tokens_and_no_cache_rate_take_the_models_own_price():
    usage = _usage(model_id='claude-plain')
    assert priced_eur(usage, CACHED) == cost_eur(usage, CACHED) == Decimal('5.70')  # (1 + 5) * 0.95


def test_each_ceiling_cache_rate_is_at_least_the_highest_input_rate():
    assert CACHED.ceiling() == ModelPrice(Decimal('1'), Decimal('5'), Decimal('1'), Decimal('1'))


def test_a_cache_rate_above_every_input_rate_is_the_ceilings():
    prices = Prices(
        per_model={'a': ModelPrice(Decimal('1'), Decimal('5'), Decimal('1.25'), Decimal('0.1'))}, usd_to_eur=Decimal(1)
    )
    assert prices.ceiling() == ModelPrice(Decimal('1'), Decimal('5'), Decimal('1.25'), Decimal('1'))


def test_an_unknown_models_cache_tokens_count_at_the_ceiling():
    usage = _usage(model_id='claude-unknown', input_tokens=0, output_tokens=0, write=1_000_000, read=1_000_000)
    assert priced_eur(usage, CACHED) == (Decimal('1') + Decimal('1')) * Decimal('0.95')


def test_a_known_models_price_is_its_own():
    assert priced_eur(_usage(write=10, read=20), CACHED) == cost_eur(_usage(write=10, read=20), CACHED)
