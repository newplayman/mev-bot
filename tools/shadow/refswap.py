#!/usr/bin/env python3
"""
refswap.py -- INDEPENDENT reference implementation of the Uniswap V3 / V4 swap loop (exact-input), written for the
R20-TICKWORD adversarial review. Deliberately shares NOTHING with tools/shadow (no amm_math import, no agy test refs).
Semantics follow UniswapV3Pool.swap + TickBitmap.nextInitializedTickWithinOneWord + SwapMath.computeSwapStep +
SqrtPriceMath + TickMath.getSqrtRatioAtTick, transcribed from the Solidity (0.8 / v3-core 1.0).
"""
from __future__ import annotations

Q96 = 1 << 96
MASK256 = (1 << 256) - 1
MAX_U160 = (1 << 160) - 1
MIN_TICK, MAX_TICK = -887272, 887272
MIN_SQRT_RATIO = 4295128739
MAX_SQRT_RATIO = 1461446703485210103287273052203988822378723970342


def mul_div(a, b, d):
    assert d > 0
    return (a * b) // d


def mul_div_ru(a, b, d):
    assert d > 0
    return (a * b + d - 1) // d


def div_ru(a, b):
    return (a + b - 1) // b


# ---- TickMath.getSqrtRatioAtTick (magic-constant ladder) -------------------------------------------------------------
_LADDER = [
    (0x2, 0xfff97272373d413259a46990580e213a), (0x4, 0xfff2e50f5f656932ef12357cf3c7fdcc),
    (0x8, 0xffe5caca7e10e4e61c3624eaa0941cd0), (0x10, 0xffcb9843d60f6159c9db58835c926644),
    (0x20, 0xff973b41fa98c081472e6896dfb254c0), (0x40, 0xff2ea16466c96a3843ec78b326b52861),
    (0x80, 0xfe5dee046a99a2a811c461f1969c3053), (0x100, 0xfcbe86c7900a88aedcffc83b479aa3a4),
    (0x200, 0xf987a7253ac413176f2b074cf7815e54), (0x400, 0xf3392b0822b70005940c7a398e4b70f3),
    (0x800, 0xe7159475a2c29b7443b29c7fa6e889d9), (0x1000, 0xd097f3bdfd2022b8845ad8f792aa5825),
    (0x2000, 0xa9f746462d870fdf8a65dc1f90e061e5), (0x4000, 0x70d869a156d2a1b890bb3df62baf32f7),
    (0x8000, 0x31be135f97d08fd981231505542fcfa6), (0x10000, 0x9aa508b5b7a84e1c677de54f3e99bc9),
    (0x20000, 0x5d6af8dedb81196699c329225ee604), (0x40000, 0x2216e584f5fa1ea926041bedfe98),
    (0x80000, 0x48a170391f7dc42444e8fa2),
]


def sqrt_ratio_at_tick(tick: int) -> int:
    assert MIN_TICK <= tick <= MAX_TICK, tick
    abs_tick = -tick if tick < 0 else tick
    ratio = 0xfffcb933bd6fad37aa2d162d1a594001 if (abs_tick & 0x1) else 0x100000000000000000000000000000000
    for bit, c in _LADDER:
        if abs_tick & bit:
            ratio = (ratio * c) >> 128
    if tick > 0:
        ratio = MASK256 // ratio
    return (ratio >> 32) + (0 if (ratio % (1 << 32)) == 0 else 1)


# ---- SqrtPriceMath / SwapMath ----------------------------------------------------------------------------------------
def get_amount0_delta(a, b, liq, round_up):
    if a > b:
        a, b = b, a
    num1 = liq << 96
    num2 = b - a
    if round_up:
        return div_ru(mul_div_ru(num1, num2, b), a)
    return mul_div(num1, num2, b) // a


def get_amount1_delta(a, b, liq, round_up):
    if a > b:
        a, b = b, a
    return mul_div_ru(liq, b - a, Q96) if round_up else mul_div(liq, b - a, Q96)


def next_sqrt_from_amount0_rounding_up(sqrt_px96, liq, amount, add):
    if amount == 0:
        return sqrt_px96
    num1 = liq << 96
    if add:
        product = amount * sqrt_px96
        if product <= MASK256:
            denom = num1 + product
            if denom <= MASK256:
                return mul_div_ru(num1, sqrt_px96, denom)
        return div_ru(num1, num1 // sqrt_px96 + amount)
    raise NotImplementedError


def next_sqrt_from_amount1_rounding_down(sqrt_px96, liq, amount, add):
    assert add
    quotient = ((amount << 96) // liq) if amount <= MAX_U160 else mul_div(amount, Q96, liq)
    return sqrt_px96 + quotient


def compute_swap_step(cur, target, liq, amount_remaining, fee_pips):
    zfo = cur >= target
    amount_remaining_less_fee = mul_div(amount_remaining, 1_000_000 - fee_pips, 1_000_000)
    if zfo:
        amount_in = get_amount0_delta(target, cur, liq, True)
    else:
        amount_in = get_amount1_delta(cur, target, liq, True)
    if amount_remaining_less_fee >= amount_in:
        nxt = target
    elif zfo:
        nxt = next_sqrt_from_amount0_rounding_up(cur, liq, amount_remaining_less_fee, True)
    else:
        nxt = next_sqrt_from_amount1_rounding_down(cur, liq, amount_remaining_less_fee, True)
    mx = target == nxt
    if zfo:
        amount_in = amount_in if mx else get_amount0_delta(nxt, cur, liq, True)
        amount_out = get_amount1_delta(nxt, cur, liq, False)
    else:
        amount_in = amount_in if mx else get_amount1_delta(cur, nxt, liq, True)
        amount_out = get_amount0_delta(cur, nxt, liq, False)
    if nxt != target:
        fee_amount = amount_remaining - amount_in
    else:
        fee_amount = mul_div_ru(amount_in, fee_pips, 1_000_000 - fee_pips)
    return nxt, amount_in, amount_out, fee_amount


# ---- TickBitmap.nextInitializedTickWithinOneWord (Solidity-faithful, truncating division) -----------------------------
def _sol_div(a, b):  # Solidity int division truncates toward zero
    q = abs(a) // abs(b)
    return q if (a >= 0) == (b >= 0) else -q


def _sol_mod(a, b):  # Solidity % takes the sign of the dividend
    return a - _sol_div(a, b) * b


def _position(compressed):
    return compressed >> 8, compressed & 0xFF  # int16(compressed >> 8), uint8(compressed % 256)


def _msb(x):
    return x.bit_length() - 1


def _lsb(x):
    return (x & -x).bit_length() - 1


def next_initialized_tick_within_one_word(bitmap, tick, spacing, lte):
    compressed = _sol_div(tick, spacing)
    if tick < 0 and _sol_mod(tick, spacing) != 0:
        compressed -= 1
    if lte:
        word_pos, bit_pos = _position(compressed)
        mask = (1 << bit_pos) - 1 + (1 << bit_pos)
        masked = bitmap.get(word_pos, 0) & mask
        initialized = masked != 0
        nxt = (compressed - (bit_pos - _msb(masked))) * spacing if initialized else (compressed - bit_pos) * spacing
    else:
        word_pos, bit_pos = _position(compressed + 1)
        mask = ~((1 << bit_pos) - 1) & MASK256
        masked = bitmap.get(word_pos, 0) & mask
        initialized = masked != 0
        nxt = (compressed + 1 + (_lsb(masked) - bit_pos)) * spacing if initialized else (compressed + 1 + (255 - bit_pos)) * spacing
    return nxt, initialized


def build_bitmap(ticks, spacing):
    bm = {}
    for t in ticks:
        assert t % spacing == 0
        c = t // spacing
        w, b = c >> 8, c & 255
        bm[w] = bm.get(w, 0) | (1 << b)
    return bm


class RefResult:
    def __init__(self, ok, amount_out=0, sqrt_after=0, crossed=0, steps=0, uninit_steps=0, reason="OK", remaining=0):
        self.ok, self.amount_out, self.sqrt_after, self.crossed = ok, amount_out, sqrt_after, crossed
        self.steps, self.uninit_steps, self.reason, self.remaining = steps, uninit_steps, reason, remaining


def ref_swap(sqrt_p, tick, liq, ticks_net, spacing, fee_pips, zfo, amount_in, win_min=None, win_max=None):
    """Exact-input swap, price limit = MIN/MAX_SQRT_RATIO +-1 (quoter default). `win_min/win_max` (optional): if the walk
    needs a tick outside [win_min, win_max] the result is ok=False reason='OUT_OF_WINDOW' (what a local window can't know)."""
    bitmap = build_bitmap(ticks_net.keys(), spacing)
    limit = MIN_SQRT_RATIO + 1 if zfo else MAX_SQRT_RATIO - 1
    rem, out, crossed, steps, uninit = amount_in, 0, 0, 0, 0
    while rem != 0 and sqrt_p != limit:
        steps += 1
        if steps > 100000:
            raise RuntimeError("runaway")
        start = sqrt_p
        if win_min is not None and (tick < win_min or tick > win_max):
            return RefResult(False, reason="OUT_OF_WINDOW", steps=steps)
        tick_next, initialized = next_initialized_tick_within_one_word(bitmap, tick, spacing, zfo)
        if tick_next < MIN_TICK:
            tick_next = MIN_TICK
        elif tick_next > MAX_TICK:
            tick_next = MAX_TICK
        if win_min is not None and (tick_next < win_min or tick_next > win_max):
            return RefResult(False, reason="OUT_OF_WINDOW", steps=steps)
        sqrt_next = sqrt_ratio_at_tick(tick_next)
        target = max(sqrt_next, limit) if zfo else min(sqrt_next, limit)
        sqrt_p, amt_in, amt_out, fee_amt = compute_swap_step(sqrt_p, target, liq, rem, fee_pips)
        rem -= amt_in + fee_amt
        out += amt_out
        if sqrt_p == sqrt_next:
            if initialized:
                net = ticks_net.get(tick_next, 0)
                if zfo:
                    net = -net
                liq += net
                crossed += 1
            else:
                uninit += 1
            tick = tick_next - 1 if zfo else tick_next
        elif sqrt_p != start:
            assert rem == 0
            # tick would be re-derived via getTickAtSqrtRatio; irrelevant: loop ends (rem == 0)
    return RefResult(True, out, sqrt_p, crossed, steps, uninit, remaining=rem)
