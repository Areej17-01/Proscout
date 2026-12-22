"""Small, honest statistics: rates always come with their sample size and a Wilson interval."""

from __future__ import annotations

import math
import time
from typing import Any

HEADLINE_LOW_N = 20
GROUP_LOW_N = 5
WINNER_MIN_N = 20
CACHE_SECONDS = 60


def wilson_interval(k: int, n: int, z: float = 1.96) -> tuple[float, float] | None:
    """95% Wilson score interval for k successes in n trials. None when n is 0."""
    if n <= 0:
        return None
    p = k / n
    denominator = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denominator
    margin = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denominator
    return max(0.0, centre - margin), min(1.0, centre + margin)


def rate_block(k: int, n: int, low_n: int = HEADLINE_LOW_N) -> dict[str, Any]:
    """{numerator, denominator, rate, ci_low, ci_high, low_sample}; rate and interval are None when n is 0."""
    interval = wilson_interval(k, n)
    return {
        "numerator": k,
        "denominator": n,
        "rate": round(k / n, 4) if n else None,
        "ci_low": round(interval[0], 4) if interval else None,
        "ci_high": round(interval[1], 4) if interval else None,
        "low_sample": n < low_n,
    }


def compare_rates(a: dict[str, Any], b: dict[str, Any]) -> str:
    """"a_better" or "b_better" only with WINNER_MIN_N in each group and intervals that do not overlap."""
    if min(a["denominator"], b["denominator"]) < WINNER_MIN_N or a["rate"] is None or b["rate"] is None:
        return "unclear"
    if a["ci_low"] > b["ci_high"]:
        return "a_better"
    if b["ci_low"] > a["ci_high"]:
        return "b_better"
    return "unclear"


def percentile(values: list[float], p: float) -> float | None:
    """Linear interpolation between closest ranks; p in 0..100. None for no values."""
    data = sorted(v for v in values if v is not None)
    if not data:
        return None
    rank = (len(data) - 1) * min(max(p, 0), 100) / 100
    low, high = math.floor(rank), math.ceil(rank)
    return data[low] + (data[high] - data[low]) * (rank - low)


def mean(values: list[float]) -> float | None:
    data = [v for v in values if v is not None]
    return sum(data) / len(data) if data else None


def change(current: float | None, previous: float | None) -> dict[str, Any]:
    """Change versus the previous period. pct is None when the previous value is 0 or missing."""
    if current is None or previous is None:
        return {"previous": previous, "delta": None, "pct": None}
    return {
        "previous": previous,
        "delta": round(current - previous, 4),
        "pct": round((current - previous) / previous, 4) if previous else None,
    }


class TTLCache:
    """In-process cache. Keys start with the user id so one user's entries can be dropped together."""

    def __init__(self, seconds: int = CACHE_SECONDS) -> None:
        self.seconds = seconds
        self._items: dict[tuple, tuple[float, Any]] = {}

    def get(self, key: tuple) -> Any | None:
        item = self._items.get(key)
        if item is None or item[0] < time.monotonic():
            self._items.pop(key, None)
            return None
        return item[1]

    def set(self, key: tuple, value: Any) -> None:
        if len(self._items) > 2000:  # stale entries are only removed on read; keep it bounded
            now = time.monotonic()
            self._items = {k: v for k, v in self._items.items() if v[0] >= now}
        self._items[key] = (time.monotonic() + self.seconds, value)

    def clear_user(self, user_id: Any) -> None:
        self._items = {k: v for k, v in self._items.items() if k[0] != str(user_id)}


cache = TTLCache()
