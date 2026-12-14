"""The one place that turns a model call's usage into a cost in euros (AD-15).

Prices and the dollar-to-euro rate come from configuration, built in `config/settings` (AD-11).
"""

import re
from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal
from types import MappingProxyType

from assistant.core.ports import Usage

MILLION = Decimal(1_000_000)

# A dated snapshot of a model alias, as the API names it in a response: `claude-haiku-5-5-20261001`
_SNAPSHOT_SUFFIX = re.compile(r'-\d{8}')


class UnknownModelError(LookupError):
    """No price is configured for a model."""


class MissingCacheRateError(UnknownModelError):
    """A call wrote to or read from the provider's cache, and its model has no configured rate for that (AD-15): it is
    priced like an unknown model, at the ceiling."""


@dataclass(frozen=True)
class ModelPrice:
    """A model's list price in US dollars per million tokens. The cache rates (phase 6, FR114) price the tokens written
    to and read from the provider's prompt cache; None when the model has no known or configured rate for them."""

    input_usd_per_mtok: Decimal
    output_usd_per_mtok: Decimal
    cache_write_usd_per_mtok: Decimal | None = None
    cache_read_usd_per_mtok: Decimal | None = None


@dataclass(frozen=True)
class Prices:
    """The price of each model, keyed by model id, and a fixed dollar-to-euro rate that errs high."""

    per_model: Mapping[str, ModelPrice]
    usd_to_eur: Decimal

    def __post_init__(self):
        object.__setattr__(self, 'per_model', MappingProxyType(dict(self.per_model)))

    def price_for(self, model_id: str) -> ModelPrice:
        """The price of `model_id`, or of the alias it is a dated snapshot of."""
        if model_id in self.per_model:
            return self.per_model[model_id]
        for alias, price in self.per_model.items():
            if model_id.startswith(alias) and _SNAPSHOT_SUFFIX.fullmatch(model_id[len(alias) :]):
                return price
        raise UnknownModelError(f'No price is configured for model {model_id!r}')

    def ceiling(self) -> ModelPrice:
        """The highest configured value of each rate, possibly of different models. Each cache rate is at least the
        highest input rate, so a cache token of a model without that rate never counts below its input price."""
        if not self.per_model:
            raise UnknownModelError('No model has a configured price')
        prices = self.per_model.values()
        highest_input = max(price.input_usd_per_mtok for price in prices)

        def highest(rates):
            return max([*(rate for rate in rates if rate is not None), highest_input])

        return ModelPrice(
            input_usd_per_mtok=highest_input,
            output_usd_per_mtok=max(price.output_usd_per_mtok for price in prices),
            cache_write_usd_per_mtok=highest(price.cache_write_usd_per_mtok for price in prices),
            cache_read_usd_per_mtok=highest(price.cache_read_usd_per_mtok for price in prices),
        )


def cost_eur(usage: Usage, prices: Prices) -> Decimal:
    """The cost of one model call in euros, unrounded. Raises `UnknownModelError` when its model has no price, and
    `MissingCacheRateError` when it has cache tokens its model has no rate for."""
    return _eur(usage, prices.price_for(usage.model_id), prices.usd_to_eur)


def ceiling_cost_eur(usage: Usage, prices: Prices) -> Decimal:
    """What a call whose cost is unknown counts for: its whole `Usage`, cache tokens included, at the highest prices
    configured, so the spend errs high (story 2.2, AD-15). Its model id is not read. Unrounded, like `cost_eur`."""
    return _eur(usage, prices.ceiling(), prices.usd_to_eur)


def priced_eur(usage: Usage, prices: Prices) -> Decimal:
    """A call's cost as the cap counts it: its model's price, or the ceiling when that is unknown (an unpriced model, or
    cache tokens without a rate), never as free."""
    try:
        return cost_eur(usage, prices)
    except UnknownModelError:
        return ceiling_cost_eur(usage, prices)


def _eur(usage: Usage, price: ModelPrice, usd_to_eur: Decimal) -> Decimal:
    usd = usage.input_tokens * price.input_usd_per_mtok + usage.output_tokens * price.output_usd_per_mtok
    for tokens, rate, kind in (
        (usage.cache_write_tokens, price.cache_write_usd_per_mtok, 'cache-write'),
        (usage.cache_read_tokens, price.cache_read_usd_per_mtok, 'cache-read'),
    ):
        if not tokens:
            continue
        if rate is None:
            raise MissingCacheRateError(f'No {kind} price is configured for model {usage.model_id!r}')
        usd += tokens * rate
    return usd / MILLION * usd_to_eur
