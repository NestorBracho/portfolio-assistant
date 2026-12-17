"""What a live run has spent, and whether its next call can still fit `EVAL_RUN_BUDGET_EUR` (FR32, AD-15, AD-27;
story 9.2).

`RunBudget` prices every `Usage` it is given with `core/pricing.priced_eur` and the evaluation prices, a model
without a price, or cache tokens without a rate, at the highest configured prices, never as free, and keeps calls,
tokens and cost apart for answering, judging, embedding and guarding (the input classifier), and the judging apart
by judge, the model as the settings name it (`by_judge`, story 22.1). Before a call,
`run_evals` asks `allows(estimate)`: the run stops when what it has spent plus the estimate of the next call would pass
the budget.

An estimate errs high: input tokens are counted as at most one per character of the text sent, output tokens at the
call's cap, and every attempt the client may make is paid. `estimate_eur` prices that for one model, the part of the
prompt marked for the provider's cache as written on every attempt, which costs more than plain input and more than a
read (AD-49). Pure Python: no Django, no network.
"""

from dataclasses import dataclass
from decimal import Decimal

from assistant.core.ports import Usage
from assistant.core.pricing import Prices, priced_eur

ANSWERING = 'answering'
JUDGING = 'judging'
EMBEDDING = 'embedding'
# The input classifier's calls (story 17.3, AD-45)
GUARDING = 'guarding'
KINDS = (ANSWERING, JUDGING, EMBEDDING, GUARDING)


class BudgetExceeded(Exception):
    """The next call could pass the run's budget; the message names the call, the spend and the estimate."""


def estimate_eur(
    prices: Prices, model: str, input_tokens: int, output_tokens: int, calls: int = 1, *, cached_tokens: int = 0
) -> Decimal:
    """What `calls` calls to `model` of at most `input_tokens` in and `output_tokens` out can cost, with at most
    `cached_tokens` more in the prefix marked for the cache, priced as a cache write."""
    usage = Usage(
        model_id=model,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        stop_reason='estimate',
        cache_write_tokens=cached_tokens,
    )
    return calls * priced_eur(usage, prices)


@dataclass
class Spend:
    """The calls of one kind: how many, their tokens and their cost in euros. `input_tokens` is the uncached input
    only, as in `Usage`."""

    calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cache_write_tokens: int = 0
    cache_read_tokens: int = 0
    cost_eur: Decimal = Decimal(0)


class RunBudget:
    """A run's spend by kind against its `limit_eur`."""

    def __init__(self, limit_eur: Decimal, prices: Prices):
        self.limit_eur = Decimal(limit_eur)
        self._prices = prices
        self.by_kind = {kind: Spend() for kind in KINDS}
        # The judging spend split by judge (FR128, AD-27), keyed by the judge's configured model, in first-use order
        self.by_judge: dict[str, Spend] = {}

    @property
    def spent_eur(self) -> Decimal:
        return sum((spend.cost_eur for spend in self.by_kind.values()), Decimal(0))

    def add(self, kind: str, usages, *, judge: str | None = None) -> Decimal:
        """Counts `usages` under `kind`, and under `judge` too when given (judging only), and returns their cost."""
        if judge is not None and kind != JUDGING:
            raise ValueError('only judging is counted by judge')
        spends = [self.by_kind[kind]]
        if judge is not None:
            spends.append(self.by_judge.setdefault(judge, Spend()))
        total = Decimal(0)
        for usage in usages:
            cost = priced_eur(usage, self._prices)
            for spend in spends:
                spend.calls += 1
                spend.input_tokens += usage.input_tokens
                spend.output_tokens += usage.output_tokens
                spend.cache_write_tokens += usage.cache_write_tokens
                spend.cache_read_tokens += usage.cache_read_tokens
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
