import pytest

from services.analytics.stats import TTLCache, compare_rates, percentile, rate_block, wilson_interval


def test_wilson_known_values():
    low, high = wilson_interval(3, 8)
    assert (round(low, 4), round(high, 4)) == (0.1368, 0.6943)
    low, high = wilson_interval(0, 10)
    assert low == 0 and round(high, 4) == 0.2775
    low, high = wilson_interval(10, 10)
    assert round(low, 4) == 0.7225 and high == 1
    low, high = wilson_interval(50, 100)
    assert (round(low, 4), round(high, 4)) == (0.4038, 0.5962)


def test_zero_denominator_has_no_rate():
    assert wilson_interval(0, 0) is None
    block = rate_block(0, 0)
    assert block == {"numerator": 0, "denominator": 0, "rate": None, "ci_low": None, "ci_high": None, "low_sample": True}


def test_low_sample_threshold():
    assert rate_block(1, 19)["low_sample"] and not rate_block(1, 20)["low_sample"]
    assert not rate_block(1, 5, low_n=5)["low_sample"] and rate_block(1, 4, low_n=5)["low_sample"]


def test_compare_needs_enough_data_and_separated_intervals():
    assert compare_rates(rate_block(15, 19), rate_block(0, 19)) == "unclear"  # too small
    assert compare_rates(rate_block(30, 40), rate_block(2, 40)) == "a_better"
    assert compare_rates(rate_block(2, 40), rate_block(30, 40)) == "b_better"
    assert compare_rates(rate_block(6, 40), rate_block(4, 40)) == "unclear"  # overlapping
    assert compare_rates(rate_block(0, 0), rate_block(5, 40)) == "unclear"


def test_percentile():
    assert percentile([], 95) is None
    assert percentile([5], 95) == 5
    assert percentile([1, 2, 3, 4], 50) == 2.5
    assert percentile(list(range(1, 101)), 95) == pytest.approx(95.05)


def test_cache_expires_and_clears_per_user():
    cache = TTLCache(seconds=60)
    cache.set(("u1", "x"), 1)
    cache.set(("u2", "x"), 2)
    assert cache.get(("u1", "x")) == 1
    cache.clear_user("u1")
    assert cache.get(("u1", "x")) is None and cache.get(("u2", "x")) == 2
    expired = TTLCache(seconds=-1)
    expired.set(("u", "x"), 1)
    assert expired.get(("u", "x")) is None
