from decimal import Decimal
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools" / "onchain_research"))
from lh1_v3_model import Degenerate, amounts_at_price, band_sqrt_prices, liquidity_from_single_side, swap_segment


def test_band_one_sided_token1_position_round_trips_at_upper_price():
    lower, upper = band_sqrt_prices("1", "0.01")
    assert upper == Decimal(1)
    liquidity = liquidity_from_single_side("100", "token1", lower, upper, upper)
    amount0, amount1 = amounts_at_price(liquidity, lower, upper, upper)
    assert amount0 == 0
    assert abs(amount1 - Decimal(100)) < Decimal("1e-25")


def test_single_sided_token0_at_upper_price_is_invalid():
    lower, upper = band_sqrt_prices("1", "0.01")
    try:
        liquidity_from_single_side("100", "token0", lower, upper, upper)
    except ValueError as exc:
        assert "not supported" in str(exc)
    else:
        raise AssertionError("invalid orientation accepted")


def test_zero_width_is_rejected_as_degenerate():
    try:
        band_sqrt_prices("1", "0")
    except Degenerate:
        pass
    else:
        raise AssertionError("zero width accepted")
    try:
        liquidity_from_single_side("1", "token0", "1", "1", "1")
    except Degenerate:
        pass
    else:
        raise AssertionError("zero range accepted")


def test_near_zero_range_denominator_is_degenerate():
    try:
        amounts_at_price("10", "1", "1.0000000000000000000000001", "1")
    except Degenerate:
        pass
    else:
        raise AssertionError("near-zero range denominator accepted")


def test_constant_liquidity_swap_segment_separates_fee_and_output():
    result = swap_segment("101", "1000", "1", "0.99", "3000", zero_for_one=True)
    assert result["fee_raw"] == Decimal("0.303")
    assert result["curve_input_raw"] == Decimal(1000) * Decimal("0.01") / Decimal("0.99")
    assert result["output_raw"] == Decimal(10)


def test_segment_rejects_unreached_path_and_bad_direction():
    try:
        swap_segment("1", "1000", "1", "0.5", "0", zero_for_one=True)
    except ValueError as exc:
        assert "does not reach" in str(exc)
    else:
        raise AssertionError("underfunded segment accepted")
    try:
        swap_segment("100", "1000", "1", "0.99", "0", zero_for_one=False)
    except ValueError as exc:
        assert "must increase" in str(exc)
    else:
        raise AssertionError("wrong direction accepted")
