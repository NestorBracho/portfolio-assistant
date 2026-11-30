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


@dataclass(frozen=True)
class ModelPrice:
    """A model's list price in US dollars per million tokens."""

    input_usd_per_mtok: Decimal
    output_usd_per_mtok: Decimal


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


def cost_eur(usage: Usage, prices: Prices) -> Decimal:
    """The cost of one model call in euros, unrounded."""
    price = prices.price_for(usage.model_id)
    usd = (usage.input_tokens * price.input_usd_per_mtok + usage.output_tokens * price.output_usd_per_mtok) / MILLION
    return usd * prices.usd_to_eur
