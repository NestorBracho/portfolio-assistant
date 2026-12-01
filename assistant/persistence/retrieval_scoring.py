"""Scores a search on the retrieval set: recall@k and mean reciprocal rank (FR24, ADR 8; story 5.3).

Pure functions over ranks, with no database and no provider, so `evaluate_retrieval` and phase 3's runner compute the
numbers the same way (AD-25). A case's rank is the 1-based position of the best-ranked of its expected chunks in the
search's results, or None when none of them was found. Unanswerable cases (nothing expected) are left out by the
caller: they have no rank.
"""

from dataclasses import dataclass

KS = (3, 5, 8)


@dataclass(frozen=True)
class Metrics:
    """Recall@k and MRR@k over `cases` answerable cases."""

    k: int
    recall: float
    mrr: float
    cases: int


def first_rank(expected, result_ids):
    """The 1-based rank of the first of `result_ids` that is in `expected`, or None."""
    wanted = set(expected)
    return next((rank for rank, result_id in enumerate(result_ids, start=1) if result_id in wanted), None)


def reciprocal_rank(rank, k):
    """1/rank when the rank is within k, else 0."""
    return 1 / rank if rank is not None and rank <= k else 0.0


def metrics_at(ranks, k) -> Metrics:
    """Recall@k (the share of cases with a rank within k) and MRR@k over the ranks of the answerable cases."""
    ranks = list(ranks)
    if not ranks:
        raise ValueError('there is no answerable case to score')
    hits = sum(1 for rank in ranks if rank is not None and rank <= k)
    return Metrics(
        k=k,
        recall=hits / len(ranks),
        mrr=sum(reciprocal_rank(rank, k) for rank in ranks) / len(ranks),
        cases=len(ranks),
    )


def score(ranks, ks=KS) -> tuple[Metrics, ...]:
    """`metrics_at` for every k of `ks`, in order."""
    ranks = list(ranks)
    return tuple(metrics_at(ranks, k) for k in ks)
