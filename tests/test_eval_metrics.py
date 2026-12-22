"""Evaluation metrics against hand-computed values (Feature 21)."""

import math

from evaluation.metrics import (
    bootstrap_mean_ci,
    confusion_matrix,
    diff_block,
    mae,
    paired_bootstrap,
    prf,
    ranks,
    spearman,
    spearman_ci,
    verdict,
)


def test_ranks_average_ties():
    assert ranks([10, 20, 20, 30]) == [1, 2.5, 2.5, 4]
    assert ranks([3, 3, 3]) == [2, 2, 2]
    assert ranks([]) == []


def test_spearman_hand_computed_with_ties():
    # y ranks = [1, 2, 3.5, 5, 3.5]; sxy = 8, sxx = 10, syy = 9.5 -> 8 / sqrt(95)
    rho = spearman([1, 2, 3, 4, 5], [5, 6, 7, 8, 7])
    assert math.isclose(rho, 8 / math.sqrt(95), rel_tol=1e-9)
    assert math.isclose(rho, 0.8208, abs_tol=1e-4)


def test_spearman_edges():
    assert spearman([1, 2, 3], [10, 20, 30]) == 1
    assert spearman([1, 2, 3], [3, 2, 1]) == -1
    assert spearman([], []) is None
    assert spearman([1], [1]) is None
    assert spearman([1, 2, 3], [4, 4, 4]) is None  # constant: no correlation
    assert spearman([1, 2], [1]) is None


def test_bootstrap_mean_ci():
    assert bootstrap_mean_ci([]) == (None, None, None)
    assert bootstrap_mean_ci([4.0]) == (4.0, 4.0, 4.0)
    assert bootstrap_mean_ci([5, 5, 5, 5]) == (5, 5, 5)
    mean, low, high = bootstrap_mean_ci([1, 2, 3, 4, 5])
    assert mean == 3
    assert 1 <= low < 3 < high <= 5
    assert bootstrap_mean_ci([1, 2, 3, 4, 5]) == (mean, low, high)  # seeded: reproducible


def test_paired_bootstrap_and_verdict():
    mean, low, high = paired_bootstrap([1, 1, 1, 1, 1, 1])
    assert (mean, low, high) == (1, 1, 1)
    assert verdict(low, high) == "improved"
    _, low, high = paired_bootstrap([-2, -1, -1, -2, -1.5])
    assert verdict(low, high) == "regressed"
    _, low, high = paired_bootstrap([1, -1, 0.5, -0.5, 0])
    assert verdict(low, high) == "no_significant_change"
    assert verdict(None, None) == "no_significant_change"
    assert verdict(0, 1) == "no_significant_change"  # touching zero is not significant
    assert diff_block([])["verdict"] == "no_significant_change"
    assert diff_block([])["n"] == 0


def test_confusion_and_prf():
    labels = ["a", "a", "b", "b", "c"]
    preds = ["a", "b", "b", "b", "a"]
    matrix = confusion_matrix(labels, preds, ["a", "b", "c"])
    assert matrix == {"a": {"a": 1, "b": 1, "c": 0}, "b": {"a": 0, "b": 2, "c": 0}, "c": {"a": 1, "b": 0, "c": 0}}
    out = prf(labels, preds, ["a", "b", "c"])
    assert out["per_class"]["a"] == {"precision": 0.5, "recall": 0.5, "f1": 0.5, "support": 2}
    assert out["per_class"]["b"] == {"precision": 0.6667, "recall": 1.0, "f1": 0.8, "support": 2}
    assert out["per_class"]["c"] == {"precision": None, "recall": 0.0, "f1": 0.0, "support": 1}
    assert out["macro_f1"] == round((0.5 + 0.8 + 0) / 3, 4)
    assert out["accuracy"] == 0.6


def test_prf_and_mae_empty():
    out = prf([], [], ["a", "b"])
    assert out["accuracy"] is None and out["macro_f1"] is None and out["n"] == 0
    assert mae([], []) is None
    assert mae([1, 2, 3], [2, 2, 5]) == 1


def test_spearman_ci():
    assert spearman_ci([1, 2], [1, 2]) == (None, None)
    low, high = spearman_ci([1, 2, 3, 4, 5, 6, 7, 8], [1, 3, 2, 4, 6, 5, 8, 7])
    assert -1 <= low <= high <= 1
    assert high > 0.5
