#!/usr/bin/env python3
"""
tools/shadow/amm_math/tickmath.py -- R16-LOCALQUOTE: exact integer port of
Uniswap V3 core's TickMath.sol (getSqrtRatioAtTick / getTickAtSqrtRatio).

get_sqrt_ratio_at_tick is IDENTICAL to the implementation already verified
working in tools/wp3_precision_quotes.py::get_sqrt_ratio_at_tick (Audit 10
Phase 3 T4) -- restated here byte-for-byte, not re-derived, so this module
inherits that prior verification rather than risking a second, independently
-introduced bug in the same well-known bit-shift ladder.

get_tick_at_sqrt_ratio is a NEW port (TickMath.sol did not have a Python
twin anywhere in this repo before R16-LOCALQUOTE) of the canonical
bit-length + log2(1.0001) Newton-style approximation Uniswap V3 core uses,
translated from EVM assembly (unsigned 256-bit words, arithmetic right shift
on the signed log_2 accumulator) into Python big-integer arithmetic. Because
Python integers are arbitrary-precision (no 256-bit wraparound), every shift
here is either provably in-range by construction (msb search) or an
intentional arithmetic (floor, matching EVM SAR) right shift on a value TickMath.sol
itself documents as fitting in the ranges used -- no `& MASK_256` truncation
is needed anywhere in this port for inputs in the valid
[MIN_SQRT_RATIO, MAX_SQRT_RATIO) domain this function requires (checked by
an explicit domain assertion at entry, matching TickMath.sol's `require`).

Correctness evidence: tools/test_shadow_amm_math.py checks (a) the official
TickMath.sol boundary constants MIN_SQRT_RATIO / MAX_SQRT_RATIO (documented,
unchanging constants in TickMath.sol's own source comments -- not this
task's invention), (b) get_sqrt_ratio_at_tick(0) == Q96 (the trivial,
self-evident tick-zero case: 1:1 price has sqrt ratio == 2**96 by
definition of Q64.96 fixed point), and (c) a get_tick_at_sqrt_ratio(
get_sqrt_ratio_at_tick(t)) round-trip property test across a dense tick
sweep AND the two boundary ticks -- a bug in either direction that still
happened to round-trip on every sampled tick is not ruled out by this test
alone, which is why deliverable 3 (byte-for-byte replay against real
on-chain quotes/executions) is the authoritative correctness check, not
this module's own unit tests.
"""
from __future__ import annotations

import functools

MIN_TICK = -887272
MAX_TICK = 887272
Q96 = 1 << 96

# Documented, unchanging constants from Uniswap V3 core's TickMath.sol
# source comments (not measured/derived by this task -- restated verbatim).
MIN_SQRT_RATIO = 4295128739
MAX_SQRT_RATIO = 1461446703485210103287273052203988822378723970342


def _mul_shift_128(a: int, b: int) -> int:
    return (a * b) >> 128


# R20-LQFIX: pure function of an int tick -> memoized (the 20 int("hex",16) constant
# parses per call were ~35% of the local estimate's CPU time; the value is unchanged).
@functools.lru_cache(maxsize=1 << 16)
def get_sqrt_ratio_at_tick(tick: int) -> int:
    """Exact canonical TickMath.getSqrtRatioAtTick (Q64.96 sqrt price)."""
    from tools.shadow.fastpath import is_rust_fastpath_enabled
    if is_rust_fastpath_enabled():
        import rh_fastpath
        return rh_fastpath.get_sqrt_ratio_at_tick(tick)
    if not (MIN_TICK <= tick <= MAX_TICK):
        raise ValueError(f"TICK_OUT_OF_BOUNDS: {tick}")
    abs_tick = abs(tick)
    ratio = int("fffcb933bd6fad37aa2d162d1a594001", 16) if (abs_tick & 0x1) != 0 else (1 << 128)
    if (abs_tick & 0x2) != 0: ratio = _mul_shift_128(ratio, int("fff97272373d413259a46990580e213a", 16))
    if (abs_tick & 0x4) != 0: ratio = _mul_shift_128(ratio, int("fff2e50f5f656932ef12357cf3c7fdcc", 16))
    if (abs_tick & 0x8) != 0: ratio = _mul_shift_128(ratio, int("ffe5caca7e10e4e61c3624eaa0941cd0", 16))
    if (abs_tick & 0x10) != 0: ratio = _mul_shift_128(ratio, int("ffcb9843d60f6159c9db58835c926644", 16))
    if (abs_tick & 0x20) != 0: ratio = _mul_shift_128(ratio, int("ff973b41fa98c081472e6896dfb254c0", 16))
    if (abs_tick & 0x40) != 0: ratio = _mul_shift_128(ratio, int("ff2ea16466c96a3843ec78b326b52861", 16))
    if (abs_tick & 0x80) != 0: ratio = _mul_shift_128(ratio, int("fe5dee046a99a2a811c461f1969c3053", 16))
    if (abs_tick & 0x100) != 0: ratio = _mul_shift_128(ratio, int("fcbe86c7900a88aedcffc83b479aa3a4", 16))
    if (abs_tick & 0x200) != 0: ratio = _mul_shift_128(ratio, int("f987a7253ac413176f2b074cf7815e54", 16))
    if (abs_tick & 0x400) != 0: ratio = _mul_shift_128(ratio, int("f3392b0822b70005940c7a398e4b70f3", 16))
    if (abs_tick & 0x800) != 0: ratio = _mul_shift_128(ratio, int("e7159475a2c29b7443b29c7fa6e889d9", 16))
    if (abs_tick & 0x1000) != 0: ratio = _mul_shift_128(ratio, int("d097f3bdfd2022b8845ad8f792aa5825", 16))
    if (abs_tick & 0x2000) != 0: ratio = _mul_shift_128(ratio, int("a9f746462d870fdf8a65dc1f90e061e5", 16))
    if (abs_tick & 0x4000) != 0: ratio = _mul_shift_128(ratio, int("70d869a156d2a1b890bb3df62baf32f7", 16))
    if (abs_tick & 0x8000) != 0: ratio = _mul_shift_128(ratio, int("31be135f97d08fd981231505542fcfa6", 16))
    if (abs_tick & 0x10000) != 0: ratio = _mul_shift_128(ratio, int("9aa508b5b7a84e1c677de54f3e99bc9", 16))
    if (abs_tick & 0x20000) != 0: ratio = _mul_shift_128(ratio, int("5d6af8dedb81196699c329225ee604", 16))
    if (abs_tick & 0x40000) != 0: ratio = _mul_shift_128(ratio, int("2216e584f5fa1ea926041bedfe98", 16))
    if (abs_tick & 0x80000) != 0: ratio = _mul_shift_128(ratio, int("48a170391f7dc42444e8fa2", 16))

    if tick > 0:
        ratio = ((1 << 256) - 1) // ratio

    round_up = 1 if (ratio & ((1 << 32) - 1)) > 0 else 0
    return (ratio >> 32) + round_up


def _msb(x: int) -> int:
    """Most-significant-bit index of a positive integer (bit_length - 1)."""
    return x.bit_length() - 1


def get_tick_at_sqrt_ratio(sqrt_price_x96: int) -> int:
    """
    Exact port of TickMath.getTickAtSqrtRatio: the greatest tick such that
    get_sqrt_ratio_at_tick(tick) <= sqrt_price_x96, for
    sqrt_price_x96 in [MIN_SQRT_RATIO, MAX_SQRT_RATIO).
    """
    from tools.shadow.fastpath import is_rust_fastpath_enabled
    if is_rust_fastpath_enabled():
        import rh_fastpath
        return rh_fastpath.get_tick_at_sqrt_ratio(sqrt_price_x96)
    if not (MIN_SQRT_RATIO <= sqrt_price_x96 < MAX_SQRT_RATIO):
        raise ValueError(f"SQRT_RATIO_OUT_OF_BOUNDS: {sqrt_price_x96}")

    ratio = sqrt_price_x96 << 32
    msb = _msb(ratio)

    if msb >= 128:
        r = ratio >> (msb - 127)
    else:
        r = ratio << (127 - msb)

    log_2 = (msb - 128) << 64

    for shift in (63, 62, 61, 60, 59, 58, 57, 56, 55, 54, 53, 52, 51, 50):
        r = (r * r) >> 127
        f = r >> 128
        log_2 |= f << shift
        r = r >> f

    log_sqrt10001 = log_2 * 255738958999603826347141

    tick_low = (log_sqrt10001 - 3402992956809132418596140100660247210) >> 128
    tick_hi = (log_sqrt10001 + 291339464771989622907027621153398088495) >> 128

    if tick_low == tick_hi:
        return tick_low
    if get_sqrt_ratio_at_tick(tick_hi) <= sqrt_price_x96:
        return tick_hi
    return tick_low
