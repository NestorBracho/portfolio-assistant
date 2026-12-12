"""What a live run has spent, and whether its next call can still fit `EVAL_RUN_BUDGET_EUR` (FR32, AD-15, AD-27;
story 9.2).

`RunBudget` prices every `Usage` it is given with `core/pricing.cost_eur` and the evaluation prices, a model without
a price at the highest configured prices (`ceiling_cost_eur`), never as free, and keeps calls, tokens and cost apart
for answering, judging, embedding and guarding (the input classifier). Before a call, `run_evals` asks
`allows(estimate)`: the run stops when what it has spent plus the estimate of the next call would pass the budget.

An estimate errs high: input tokens are counted as at most one per character of the text sent, output tokens at the
call's cap, and every attempt the client may make is paid. `estimate_eur` prices that for one model. Pure Python: no
Django, no network.
"""

from dataclasses import dataclass
from decimal import Decimal

from assistant.core.ports import Usage
from assistant.core.pricing import Prices, UnknownModelError, ceiling_cost_eur, cost_eur

ANSWERING = 'answering'
JUDGING = 'judging'
EMBEDDING = 'embedding'
# The input classifier's calls (story 17.3, AD-45)
GUARDING = 'guarding'
KINDS = (ANSWERING, JUDGING, EMBEDDING, GUARDING)


class BudgetExceeded(Exception):
    """The next call could pass the run's budget; the message names the call, the spend and the estimate."""


def price_eur(usage: Usage, prices: Prices) -> Decimal:
    """The cost of one call: its model's price, or the highest configured prices for a model without one."""
    try:
        return cost_eur(usage, prices)
    except UnknownModelError:
        return ceiling_cost_eur(usage.input_tokens, usage.output_tokens, prices)


def estimate_eur(prices: Prices, model: str, input_tokens: int, output_tokens: int, calls: int = 1) -> Decimal:
    """What `calls` calls to `model` of at most `input_tokens` in and `output_tokens` out can cost."""
    usage = Usage(model_id=model, input_tokens=input_tokens, output_tokens=output_tokens, stop_reason='estimate')
    return calls * price_eur(usage, prices)


@dataclass
class Spend:
    """The calls of one kind: how many, their tokens and their cost in euros."""

    calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cost_eur: Decimal = Decimal(0)


class RunBudget:
    """A run's spend by kind against its `limit_eur`."""

    def __init__(self, limit_eur: Decimal, prices: Prices):
        self.limit_eur = Decimal(limit_eur)
        self._prices = prices
        self.by_kind = {kind: Spend() for kind in KINDS}

    @property
    def spent_eur(self) -> Decimal:
        return sum((spend.cost_eur for spend in self.by_kind.values()), Decimal(0))

    def add(self, kind: str, usages) -> Decimal:
        """Counts `usages` under `kind` and returns their cost."""
        spend = self.by_kind[kind]
        total = Decimal(0)
        for usage in usages:
            cost = price_eur(usage, self._prices)
            spend.calls += 1
            spend.input_tokens += usage.input_tokens
            spend.output_tokens += usage.output_tokens
            spend.cost_eur += cost
            total += cost
        return total

    def allows(self, estimate_eur: Decimal) -> bool:
        """Whether a call estimated at `estimate_eur` fits what is left."""
        return self.spent_eur + estimate_eur <= self.limit_eur

    def require(self, estimate_eur: Decimal, what: str) -> None:
        """Raises `BudgetExceeded` naming `what` when the estimate does not fit."""
        if not self.allows(estimate_eur):
            raise BudgetExceeded(
                f'stopped before {what}: {self.spent_eur:.4f} EUR spent plus {estimate_eur:.4f} EUR estimated would '
                f'pass the run budget of {self.limit_eur:.4f} EUR (EVAL_RUN_BUDGET_EUR)'
            )
