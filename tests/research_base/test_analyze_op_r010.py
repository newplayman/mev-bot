from research.base.analyze_op_r010 import UINT192_MAX, quantile, tpda_quote


def test_p90_quantile_uses_requested_percentile():
    assert quantile(list(range(101)), 90) == 90


def test_tpda_quote_floor_minimum_and_zero_elapsed_boundaries():
    assert tpda_quote(last_at=10, last_price=101, period=7, now=13) == 235
    assert tpda_quote(last_at=10, last_price=100, period=1, now=13) == 100
    assert tpda_quote(last_at=10, last_price=100, period=1, now=10) == UINT192_MAX
