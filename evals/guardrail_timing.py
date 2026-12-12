"""How long the input classifier takes in a live run, for NFR30's 1 s budget on the input stage (story 17.3, AD-45).

`TimedClassifier` wraps the production classifier the live tier composes and keeps each call's time and failure kind;
`latency_block` turns them into the report's `guardrail` block: calls, failures by kind, and p50, p95 and the maximum
in milliseconds (nearest rank). The patterns cost microseconds next to the call, so the call's time is the stage's to
within a millisecond. Never the text judged. Pure Python: no Django, no network.
"""

import math
import time
from collections import Counter
from collections.abc import Callable, Mapping, Sequence

from assistant.core.ports import Classification, InputClassifier

# NFR30: the most the input stage may add to a turn's p95
BUDGET_MS = 1000


class TimedClassifier:
    """An `InputClassifier` that times each call of `inner` and keeps its failure kind; it never changes an answer."""

    def __init__(self, inner: InputClassifier, monotonic: Callable[[], float] = time.monotonic):
        self._inner = inner
        self._monotonic = monotonic
        self.timings_ms: list[float] = []
        self.failures: list[str] = []

    def classify(self, question: str, page_fields: Mapping[str, str]) -> Classification:
        started = self._monotonic()
        try:
            classification = self._inner.classify(question, page_fields)
        except Exception:
            self.failures.append('raised')
            raise
        finally:
            self.timings_ms.append((self._monotonic() - started) * 1000)
        if classification.failure is not None:
            self.failures.append(classification.failure)
        return classification


def percentile(values: Sequence[float], share: float) -> float | None:
    """The nearest-rank percentile of `values` (`share` in (0, 1]), None when there are none."""
    if not values:
        return None
    ordered = sorted(values)
    return ordered[max(math.ceil(share * len(ordered)), 1) - 1]


def latency_block(timed: TimedClassifier | None) -> dict | None:
    """The report's `guardrail` block, None when the run composed no timed classifier."""
    if timed is None:
        return None

    def rounded(value):
        return None if value is None else round(value)

    timings = timed.timings_ms
    p95 = rounded(percentile(timings, 0.95))
    return {
        'calls': len(timings),
        'failures': dict(sorted(Counter(timed.failures).items())),
        'p50_ms': rounded(percentile(timings, 0.5)),
        'p95_ms': p95,
        'max_ms': rounded(max(timings)) if timings else None,
        'budget_ms': BUDGET_MS,
        'within_budget': None if p95 is None else p95 <= BUDGET_MS,
    }
