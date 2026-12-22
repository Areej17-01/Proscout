"""Statistics for the evaluation framework, in plain Python (no numpy or scipy).

Bootstrap intervals use a fixed seed (42) and 2000 resamples so the same
results always give the same interval.
"""

from __future__ import annotations

import math
import random
from collections.abc import Sequence
from typing import Any

from services.analytics.stats import percentile, wilson_interval  # noqa: F401  (re-exported)

SEED = 42
RESAMPLES = 2000
ALPHA = 0.05


def _round(value: float | None, digits: int = 4) -> float | None:
    return None if value is None else round(value, digits)


def ranks(values: Sequence[float]) -> list[float]:
    """1-based ranks; tied values share the average of the ranks they span."""
    order = sorted(range(len(values)), key=lambda i: values[i])
    out = [0.0] * len(values)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and values[order[j + 1]] == values[order[i]]:
            j += 1
        average = (i + j) / 2 + 1
        for k in range(i, j + 1):
            out[order[k]] = average
        i = j + 1
    return out


def pearson(x: Sequence[float], y: Sequence[float]) -> float | None:
    n = len(x)
    if n < 2 or n != len(y):
        return None
    mx, my = sum(x) / n, sum(y) / n
    sxy = sum((a - mx) * (b - my) for a, b in zip(x, y))
    sxx = sum((a - mx) ** 2 for a in x)
    syy = sum((b - my) ** 2 for b in y)
    if sxx == 0 or syy == 0:
        return None  # a constant list has no correlation
    return sxy / math.sqrt(sxx * syy)


def spearman(x: Sequence[float], y: Sequence[float]) -> float | None:
    """Spearman's rho: Pearson correlation of the average ranks. None for n < 2 or a constant list."""
    if len(x) != len(y) or len(x) < 2:
        return None
    return pearson(ranks(x), ranks(y))


def _quantiles(samples: list[float]) -> tuple[float | None, float | None]:
    if not samples:
        return None, None
    return percentile(samples, 100 * ALPHA / 2), percentile(samples, 100 * (1 - ALPHA / 2))


def bootstrap_mean_ci(values: Sequence[float], resamples: int = RESAMPLES, seed: int = SEED) -> tuple:
    """(mean, low, high) with a percentile bootstrap 95% interval. (None, None, None) for no values."""
    data = [float(v) for v in values if v is not None]
    if not data:
        return None, None, None
    mean = sum(data) / len(data)
    if len(data) == 1:
        return mean, mean, mean
    rng = random.Random(seed)
    n = len(data)
    means = [sum(data[rng.randrange(n)] for _ in range(n)) / n for _ in range(resamples)]
    low, high = _quantiles(means)
    return mean, low, high


def paired_bootstrap(diffs: Sequence[float], resamples: int = RESAMPLES, seed: int = SEED) -> tuple:
    """(mean difference, low, high) for paired differences (run minus baseline)."""
    return bootstrap_mean_ci(diffs, resamples, seed)


def spearman_ci(x: Sequence[float], y: Sequence[float], resamples: int = RESAMPLES, seed: int = SEED) -> tuple:
    """Bootstrap 95% interval for Spearman's rho, resampling pairs. (None, None) when n < 3."""
    n = len(x)
    if n < 3 or n != len(y):
        return None, None
    rng = random.Random(seed)
    values = []
    for _ in range(resamples):
        idx = [rng.randrange(n) for _ in range(n)]
        rho = spearman([x[i] for i in idx], [y[i] for i in idx])
        if rho is not None:  # a resample of identical pairs has no rho
            values.append(rho)
    return _quantiles(values)


def verdict(low: float | None, high: float | None) -> str:
    """"improved" only when the interval is above zero, "regressed" only when it is below."""
    if low is None or high is None:
        return "no_significant_change"
    if low > 0:
        return "improved"
    if high < 0:
        return "regressed"
    return "no_significant_change"


def confusion_matrix(labels: Sequence[str], preds: Sequence[str], classes: Sequence[str]) -> dict[str, dict[str, int]]:
    """{true_class: {predicted_class: count}}. Labels or predictions outside classes are ignored."""
    matrix = {t: {p: 0 for p in classes} for t in classes}
    for truth, pred in zip(labels, preds):
        if truth in matrix and pred in matrix[truth]:
            matrix[truth][pred] += 1
    return matrix


def prf(labels: Sequence[str], preds: Sequence[str], classes: Sequence[str]) -> dict[str, Any]:
    """Per-class precision, recall, F1 and support, plus macro-F1 (over classes with support) and accuracy.

    A precision or recall with a zero denominator is None and counts as 0 inside F1.
    """
    per_class: dict[str, dict[str, Any]] = {}
    for cls in classes:
        tp = sum(1 for t, p in zip(labels, preds) if t == cls and p == cls)
        fp = sum(1 for t, p in zip(labels, preds) if t != cls and p == cls)
        fn = sum(1 for t, p in zip(labels, preds) if t == cls and p != cls)
        precision = tp / (tp + fp) if tp + fp else None
        recall = tp / (tp + fn) if tp + fn else None
        p, r = precision or 0.0, recall or 0.0
        f1 = 2 * p * r / (p + r) if p + r else 0.0
        per_class[cls] = {
            "precision": _round(precision),
            "recall": _round(recall),
            "f1": _round(f1),
            "support": tp + fn,
        }
    supported = [v["f1"] for v in per_class.values() if v["support"] > 0]
    n = len(labels)
    correct = sum(1 for t, p in zip(labels, preds) if t == p)
    return {
        "per_class": per_class,
        "macro_f1": _round(sum(supported) / len(supported)) if supported else None,
        "accuracy": _round(correct / n) if n else None,
        "n": n,
    }


def mae(x: Sequence[float], y: Sequence[float]) -> float | None:
    if not x or len(x) != len(y):
        return None
    return sum(abs(a - b) for a, b in zip(x, y)) / len(x)


def interval_block(values: Sequence[float], digits: int = 3) -> dict[str, Any]:
    """{mean, ci_low, ci_high, n} for a list of numbers."""
    data = [v for v in values if v is not None]
    mean, low, high = bootstrap_mean_ci(data)
    return {"mean": _round(mean, digits), "ci_low": _round(low, digits), "ci_high": _round(high, digits), "n": len(data)}


def diff_block(diffs: Sequence[float], digits: int = 3) -> dict[str, Any]:
    """{mean_diff, ci_low, ci_high, n, verdict} for paired differences."""
    mean, low, high = paired_bootstrap(list(diffs))
    return {
        "mean_diff": _round(mean, digits),
        "ci_low": _round(low, digits),
        "ci_high": _round(high, digits),
        "n": len(diffs),
        "verdict": verdict(low, high),
    }
