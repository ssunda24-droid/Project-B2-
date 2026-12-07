"""Clustering and scoring metrics for the map grader.

All functions are pure and dependency-free so they can be unit-tested on hand-made data.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Hashable, Sequence
from math import comb

WEIGHTS = {
    "state_recall": 0.35,
    "element_recall": 0.25,
    "transition_recall": 0.25,
    "precision": 0.15,
}


def jaccard(a: set, b: set) -> float:
    if not a and not b:
        return 1.0
    union = len(a | b)
    return len(a & b) / union if union else 0.0


def purity(labels_true: Sequence[Hashable], labels_pred: Sequence[Hashable]) -> float:
    """Cluster purity: each predicted cluster is credited with its majority true label."""
    if len(labels_true) != len(labels_pred):
        raise ValueError("label sequences must have equal length")
    n = len(labels_true)
    if n == 0:
        return 1.0
    per_cluster: dict[Hashable, Counter] = defaultdict(Counter)
    for t, p in zip(labels_true, labels_pred, strict=True):
        per_cluster[p][t] += 1
    return sum(max(c.values()) for c in per_cluster.values()) / n


def adjusted_rand_index(labels_true: Sequence[Hashable], labels_pred: Sequence[Hashable]) -> float:
    """Hubert–Arabie adjusted Rand index.

    Degenerate cases (a single cluster on both sides, or every point a singleton on both sides)
    are perfect agreements and return 1.0, matching scikit-learn's convention.
    """
    if len(labels_true) != len(labels_pred):
        raise ValueError("label sequences must have equal length")
    n = len(labels_true)
    if n == 0:
        return 1.0
    contingency: dict[tuple[Hashable, Hashable], int] = Counter(
        zip(labels_true, labels_pred, strict=True)
    )
    a = Counter(labels_true)
    b = Counter(labels_pred)
    sum_comb_nij = sum(comb(v, 2) for v in contingency.values())
    sum_comb_a = sum(comb(v, 2) for v in a.values())
    sum_comb_b = sum(comb(v, 2) for v in b.values())
    total_pairs = comb(n, 2)
    if total_pairs == 0:
        return 1.0
    expected = sum_comb_a * sum_comb_b / total_pairs
    max_index = (sum_comb_a + sum_comb_b) / 2
    denom = max_index - expected
    if denom == 0:
        # both partitions trivial (all-in-one or all singletons): identical -> 1.0
        return 1.0 if _same_partition(labels_true, labels_pred) else 0.0
    return (sum_comb_nij - expected) / denom


def _same_partition(x: Sequence[Hashable], y: Sequence[Hashable]) -> bool:
    groups_x: dict[Hashable, set[int]] = defaultdict(set)
    groups_y: dict[Hashable, set[int]] = defaultdict(set)
    for i, (p, q) in enumerate(zip(x, y, strict=True)):
        groups_x[p].add(i)
        groups_y[q].add(i)
    return {frozenset(s) for s in groups_x.values()} == {frozenset(s) for s in groups_y.values()}


def safe_ratio_or_none(num: float, den: float) -> float | None:
    """num/den, or None when the denominator is zero (an undefined metric)."""
    return None if den == 0 else num / den


def mean_defined(values: Sequence[float | None]) -> float | None:
    vals = [v for v in values if v is not None]
    return sum(vals) / len(vals) if vals else None


def map_score(
    state_recall: float | None,
    element_recall: float | None,
    transition_recall: float | None,
    precisions: Sequence[float | None],
) -> float:
    """0.35·state_recall + 0.25·element_recall + 0.25·transition_recall + 0.15·mean(precisions).

    Undefined recalls count as 0; undefined precisions are left out of the mean (all undefined
    -> 0 contribution).
    """
    sr = state_recall or 0.0
    er = element_recall or 0.0
    tr = transition_recall or 0.0
    mp = mean_defined(precisions) or 0.0
    return round(
        WEIGHTS["state_recall"] * sr
        + WEIGHTS["element_recall"] * er
        + WEIGHTS["transition_recall"] * tr
        + WEIGHTS["precision"] * mp,
        6,
    )
