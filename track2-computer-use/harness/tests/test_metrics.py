import math

import pytest

from t2harness.mapgrader.metrics import (
    adjusted_rand_index,
    jaccard,
    map_score,
    mean_defined,
    purity,
)
from t2harness.util import wilson_interval


def test_purity_hand_made():
    true = ["a", "a", "b", "b", "c"]
    pred = [1, 1, 2, 2, 2]
    # clusters: {a,a} pure -> 2 ; {b,b,c} majority b -> 2 ; total 4/5
    assert purity(true, pred) == pytest.approx(0.8)
    assert purity(true, true) == 1.0
    assert purity([], []) == 1.0


def test_ari_identical_and_permuted_labels():
    true = ["a", "a", "b", "b", "c", "c"]
    assert adjusted_rand_index(true, true) == pytest.approx(1.0)
    assert adjusted_rand_index(true, [9, 9, 8, 8, 7, 7]) == pytest.approx(1.0)


def test_ari_known_value():
    # scikit-learn doc example: [0,0,1,1] vs [0,0,1,2] -> 0.5714285714285715
    assert adjusted_rand_index([0, 0, 1, 1], [0, 0, 1, 2]) == pytest.approx(0.5714285714285715)


def test_ari_degenerate_cases():
    assert adjusted_rand_index([1, 2, 3], [7, 8, 9]) == 1.0  # all singletons on both sides
    assert adjusted_rand_index([1, 1, 1], [2, 2, 2]) == 1.0  # one cluster on both sides
    assert adjusted_rand_index([1, 1, 1], [1, 2, 3]) == 0.0  # trivial vs singletons
    assert adjusted_rand_index([], []) == 1.0


def test_ari_random_like_labels_near_zero():
    true = ["a"] * 10 + ["b"] * 10
    pred = [i % 2 for i in range(20)]  # every predicted cluster is half a / half b
    assert abs(adjusted_rand_index(true, pred)) < 0.15


def test_ari_length_mismatch():
    with pytest.raises(ValueError):
        adjusted_rand_index([1], [1, 2])


def test_jaccard():
    assert jaccard(set(), set()) == 1.0
    assert jaccard({1, 2}, {2, 3}) == pytest.approx(1 / 3)
    assert jaccard({1}, set()) == 0.0


def test_map_score_formula():
    assert map_score(1, 1, 1, [1, 1, 1]) == 1.0
    assert map_score(0.9, 0.8, 0.5, [1.0, 0.5, None]) == pytest.approx(
        0.35 * 0.9 + 0.25 * 0.8 + 0.25 * 0.5 + 0.15 * 0.75
    )
    assert map_score(None, None, None, [None]) == 0.0
    assert mean_defined([None, None]) is None


def test_wilson_interval():
    low, high = wilson_interval(9, 10)
    assert 0.59 < low < 0.60 and 0.98 < high < 0.99
    assert wilson_interval(0, 0) == (0.0, 0.0)
    low, high = wilson_interval(10, 10)
    assert math.isclose(high, 1.0) and low > 0.7
