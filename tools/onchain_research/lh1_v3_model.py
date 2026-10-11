#!/usr/bin/env python3
"""Decimal single-range V3 arithmetic; inputs are raw token units and sqrt prices."""
from decimal import Decimal, InvalidOperation

DEGENERATE_RELATIVE_EPS = Decimal("1e-24")


class Degenerate(ValueError):
    pass


def D(value) -> Decimal:
    try:
        out = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise ValueError("invalid decimal input") from exc
    if not out.is_finite():
        raise ValueError("non-finite decimal input")
    return out


def band_sqrt_prices(price, width_fraction):
    p, width = D(price), D(width_fraction)
    if p <= 0 or width < 0 or width >= 1:
        raise ValueError("price must be positive and width between zero and one")
    if width <= DEGENERATE_RELATIVE_EPS:
        raise Degenerate("band width is below relative epsilon")
    return (p * (1 - width)).sqrt(), p.sqrt()


def _check_range(lower, upper):
    if lower <= 0 or upper < lower:
        raise ValueError("invalid range")
    if upper == lower or (upper - lower) / max(lower, upper) <= DEGENERATE_RELATIVE_EPS:
        raise Degenerate("range denominator is below relative epsilon")


def liquidity_from_single_side(amount_raw, side, sqrt_lower, sqrt_upper, current_sqrt):
    amount, lower, upper, current = map(D, (amount_raw, sqrt_lower, sqrt_upper, current_sqrt))
    if amount <= 0:
        raise ValueError("capital must be positive")
    if current <= 0:
        raise ValueError("invalid range")
    _check_range(lower, upper)
    if side == "token0":
        if current > lower:
            raise ValueError("token0-only inventory is not supported at/above range lower bound")
        denominator = upper - lower
        if denominator == 0:
            raise Degenerate("zero sqrt-price range")
        return amount * lower * upper / (denominator)
    if side == "token1":
        if current < upper:
            raise ValueError("token1-only inventory is not supported at/below range upper bound")
        denominator = upper - lower
        if denominator == 0:
            raise Degenerate("zero sqrt-price range")
        return amount / denominator
    raise ValueError("side must be token0 or token1")


def amounts_at_price(liquidity, sqrt_lower, sqrt_upper, current_sqrt):
    L, lower, upper, current = map(D, (liquidity, sqrt_lower, sqrt_upper, current_sqrt))
    if L < 0 or current <= 0:
        raise ValueError("invalid liquidity or range")
    _check_range(lower, upper)
    if current <= lower:
        amount0 = L * (upper - lower) / (lower * upper)
        amount1 = Decimal(0)
    elif current < upper:
        amount0 = L * (upper - current) / (current * upper)
        amount1 = L * (current - lower)
    else:
        amount0 = Decimal(0)
        amount1 = L * (upper - lower)
    return amount0, amount1


def swap_segment(amount_in_gross, liquidity_total, sqrt_start, sqrt_end, fee_ppm, *, zero_for_one):
    """Return curve input, gross input, fee and output for one constant-L segment.

    This does not infer tick crossings or a historical fill. Callers must provide a
    causally supported segment and total liquidity; hook pools are unsupported.
    """
    gross, L, start, end, fee = map(D, (amount_in_gross, liquidity_total, sqrt_start, sqrt_end, fee_ppm))
    if gross < 0 or L <= 0 or start <= 0 or end <= 0 or fee < 0 or fee >= 1_000_000:
        raise ValueError("invalid swap inputs")
    if abs(end - start) / max(start, end) <= DEGENERATE_RELATIVE_EPS:
        raise Degenerate("swap segment price denominator is below relative epsilon")
    if zero_for_one and not end < start:
        raise ValueError("token0-for-token1 price path must decrease")
    if not zero_for_one and not end > start:
        raise ValueError("token1-for-token0 price path must increase")
    if zero_for_one:
        curve_input = L * (start - end) / (start * end)
        output = L * (start - end)
    else:
        curve_input = L * (end - start)
        output = L * (end - start) / (start * end)
    fee_amount = gross * fee / Decimal(1_000_000)
    if gross - fee_amount < curve_input:
        raise ValueError("gross input does not reach supplied segment endpoint")
    return {"curve_input_raw": curve_input, "gross_input_raw": gross,
            "fee_raw": fee_amount, "output_raw": output}
