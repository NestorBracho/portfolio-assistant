"""Story 5.3: recall@k and MRR@k from the ranks of the answerable cases; pure."""

import pytest

from assistant.persistence.retrieval_scoring import KS, Metrics, first_rank, metrics_at, reciprocal_rank, score


def test_the_ks_are_3_5_and_8():
    assert KS == (3, 5, 8)


def test_a_hit_at_rank_2_counts_everywhere_with_a_reciprocal_rank_of_one_half():
    rank = first_rank(['a'], ['b', 'a', 'c'])

    assert rank == 2
    assert [reciprocal_rank(rank, k) for k in KS] == [0.5, 0.5, 0.5]
    assert score([rank]) == (Metrics(3, 1.0, 0.5, 1), Metrics(5, 1.0, 0.5, 1), Metrics(8, 1.0, 0.5, 1))


def test_a_first_expected_at_rank_6_counts_only_at_8():
    rank = first_rank(['f'], ['a', 'b', 'c', 'd', 'e', 'f', 'g', 'h'])

    assert rank == 6
    assert score([rank]) == (Metrics(3, 0.0, 0.0, 1), Metrics(5, 0.0, 0.0, 1), Metrics(8, 1.0, 1 / 6, 1))


def test_with_several_expected_the_best_ranked_counts():
    assert first_rank(['a', 'b'], ['c', 'b', 'a']) == 2


def test_no_expected_chunk_found_has_no_rank():
    assert first_rank(['z'], ['a', 'b']) is None
    assert reciprocal_rank(None, 8) == 0.0


def test_the_metrics_average_over_the_cases():
    # Ranks 1, 4, a miss and 7
    metrics = score([1, 4, None, 7])

    assert metrics[0] == Metrics(3, 0.25, 0.25, 4)
    assert metrics[1] == Metrics(5, 0.5, (1 + 1 / 4) / 4, 4)
    assert metrics[2] == Metrics(8, 0.75, (1 + 1 / 4 + 1 / 7) / 4, 4)


def test_no_answerable_case_cannot_be_scored():
    with pytest.raises(ValueError, match='no answerable case'):
        metrics_at([], 5)
