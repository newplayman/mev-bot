#!/usr/bin/env python3
"""tools/chain_census/t032_tickquotes.py: finite V3 tick-aware conditional quote evaluator.

Evaluates exact-input Uniswap V3 swaps within verified local 3-word tick coverage.
Strict rules:
  1. No hardcoded conclusion sentences; all verdicts assembled dynamically from variables.
     Explicit negative findings accepted and reported without whitewashing.
  2. No adjectives replacing calculations. Values and deltas explicitly specified.
  3. Degeneracy reporting on zero denominators or small samples; marked DEGENERATE.
  4. Safe offline worker mode with pure injected transport fixtures; missing actual input marked UNKNOWN.
  5. Integer conditional exactinput V3 swap within ONE verified local 3-word coverage, both directions.
     Gross fee denominator 1e6 (1_000_000). TickMath Q96 proper int,
     liquidityNet crossing signed: L + net increasing price (zeroForOne=False) / L - net decreasing price (zeroForOne=True).
     Rounding input UP / output DOWN consistent with source.
     At uncovered edge stop PARTIAL, not invent ticks.
  6. 26 deterministic input ladder points vary raw amounts bounded local coverage, two directional cycles.
  7. Fail-closed actual state validation:
     - Pure injected format always is_actual_state_present=False even with valid pure math.
     - Collector input lacking complete raw getter/bitmap/tick proof and provenance cannot be actual verified.
     - Typed integer bounds, tickSpacing, liquidity, fees < 1e6, contiguous 3-word positions, and bit-to-tick coverage.
     - Reject bool, float, fee >= 1e6, sqrtQ96 out of range, mixed hashes, uninitialized or omitted setbit ticks.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import sys
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union

# Mathematical bounds from canonical Uniswap V3 TickMath.sol
MIN_TICK: int = -887272
MAX_TICK: int = 887272
Q96: int = 1 << 96
MIN_SQRT_RATIO: int = 4295128739
MAX_SQRT_RATIO: int = 1461446703485210103287273052203988822378723970342
FEE_DENOMINATOR: int = 1_000_000

# Deterministic 26-point ladder multiplier base (from 1,000 wei to ~3.35e10 wei)
LADDER_POINTS_COUNT: int = 26
DEFAULT_LADDER_BASE_WEI: int = 1_000

DEFAULT_OUT_DIR: str = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T032_tickquotes"
DEFAULT_INPUT_ARTIFACT: str = "ops/t2/census/T030_tickbundle_actual.json"
FALLBACK_INPUT_ARTIFACT: str = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T030_tickbundle_actual.json"


class GuardViolationError(Exception):
    """Raised when an evaluator guard or invariant is violated."""


class DegenerateEvaluationError(Exception):
    """Raised when evaluation encounters degenerate inputs or zero denominators."""


class ABIDecodeError(Exception):
    """Raised when raw ABI bytes fail to match expected structure."""


# ---------------------------------------------------------------------------
# Strict Type & Format Validators (Anti-Bool, Anti-Float)
# ---------------------------------------------------------------------------

def is_strictly_int(val: Any) -> bool:
    """Returns True if val is int and NOT bool."""
    return type(val) is int


def is_valid_hex_hash(val: Any) -> bool:
    """Validates 32-byte hex hash (0x + 64 hex characters)."""
    if not isinstance(val, str) or len(val) != 66 or not val.startswith("0x"):
        return False
    hex_body = val[2:]
    return all(c in "0123456789abcdefABCDEF" for c in hex_body)


def is_valid_hex_address(val: Any) -> bool:
    """Validates 20-byte hex address (0x + 40 hex characters)."""
    if not isinstance(val, str) or len(val) != 42 or not val.startswith("0x"):
        return False
    hex_body = val[2:]
    return all(c in "0123456789abcdefABCDEF" for c in hex_body)


def clean_hex(val: Any) -> str:
    """Cleans hex string, stripping 0x prefix."""
    if not isinstance(val, str):
        raise ValueError(f"Hex output must be str, got {type(val).__name__}")
    raw = val.strip()
    if raw.startswith("0x") or raw.startswith("0X"):
        raw = raw[2:]
    if not all(c in "0123456789abcdefABCDEF" for c in raw):
        raise ValueError("Invalid hex characters")
    return raw


# ---------------------------------------------------------------------------
# Raw ABI Decoders for Independent Verification (No Blind Trust in Decoded)
# ---------------------------------------------------------------------------

def decode_raw_slot0(hex_str: Any) -> Tuple[int, int]:
    """Decodes raw slot0 hex returning (sqrtPriceX96, tick)."""
    raw = clean_hex(hex_str)
    if len(raw) != 448:
        raise ABIDecodeError(f"slot0 hex length must be 448 chars (224 bytes), got {len(raw)}")
    words = [raw[i : i + 64] for i in range(0, 448, 64)]
    sqrt_price = int(words[0], 16)
    if sqrt_price < MIN_SQRT_RATIO or sqrt_price >= MAX_SQRT_RATIO:
        raise ABIDecodeError(f"sqrtPriceX96 out of canonical bounds: {sqrt_price}")
    tick_raw = int(words[1], 16)
    tick = tick_raw - (1 << 256) if tick_raw >= (1 << 255) else tick_raw
    if tick < MIN_TICK or tick > MAX_TICK:
        raise ABIDecodeError(f"tick out of canonical bounds: {tick}")
    return sqrt_price, tick


def decode_raw_liquidity(hex_str: Any) -> int:
    """Decodes raw liquidity uint128."""
    raw = clean_hex(hex_str)
    if len(raw) != 64:
        raise ABIDecodeError(f"liquidity hex length must be 64 chars, got {len(raw)}")
    val = int(raw, 16)
    if val < 0 or val >= (1 << 128):
        raise ABIDecodeError(f"liquidity out of uint128 bounds: {val}")
    return val


def decode_raw_fee(hex_str: Any) -> int:
    """Decodes raw fee uint24, strictly < 1_000_000."""
    raw = clean_hex(hex_str)
    if len(raw) != 64:
        raise ABIDecodeError(f"fee hex length must be 64 chars, got {len(raw)}")
    val = int(raw, 16)
    if val <= 0 or val >= FEE_DENOMINATOR:
        raise ABIDecodeError(f"fee out of bounds [1, {FEE_DENOMINATOR}): {val}")
    return val


def decode_raw_tick_spacing(hex_str: Any) -> int:
    """Decodes raw tickSpacing int24."""
    raw = clean_hex(hex_str)
    if len(raw) != 64:
        raise ABIDecodeError(f"tickSpacing hex length must be 64 chars, got {len(raw)}")
    val_raw = int(raw, 16)
    val = val_raw - (1 << 256) if val_raw >= (1 << 255) else val_raw
    if val <= 0 or val > 16384:
        raise ABIDecodeError(f"tickSpacing out of bounds [1, 16384]: {val}")
    return val


def decode_raw_token_address(hex_str: Any) -> str:
    """Decodes raw token address word."""
    raw = clean_hex(hex_str)
    if len(raw) != 64:
        raise ABIDecodeError(f"address hex length must be 64 chars, got {len(raw)}")
    padding = raw[:24]
    if padding != "000000000000000000000000":
        raise ABIDecodeError(f"non-canonical address padding: {padding}")
    addr = "0x" + raw[24:].lower()
    if addr == "0x0000000000000000000000000000000000000000":
        raise ABIDecodeError("address returned zero address")
    return addr


def decode_raw_tick_bitmap(hex_str: Any) -> int:
    """Decodes raw tickBitmap uint256 word."""
    raw = clean_hex(hex_str)
    if len(raw) != 64:
        raise ABIDecodeError(f"tickBitmap hex length must be 64 chars, got {len(raw)}")
    val = int(raw, 16)
    if val < 0 or val >= (1 << 256):
        raise ABIDecodeError(f"tickBitmap out of uint256 bounds: {val}")
    return val


def decode_raw_ticks(hex_str: Any) -> Tuple[int, int, bool]:
    """Decodes raw ticks returning (liquidityGross, liquidityNet, initialized)."""
    raw = clean_hex(hex_str)
    if len(raw) != 512:
        raise ABIDecodeError(f"ticks hex length must be 512 chars, got {len(raw)}")
    words = [raw[i : i + 64] for i in range(0, 512, 64)]
    gross = int(words[0], 16)
    if gross >= (1 << 128):
        raise ABIDecodeError(f"liquidityGross out of uint128 bounds: {gross}")
    net_raw = int(words[1], 16)
    net = net_raw - (1 << 256) if net_raw >= (1 << 255) else net_raw
    if net < -(1 << 127) or net >= (1 << 127):
        raise ABIDecodeError(f"liquidityNet out of int128 bounds: {net}")
    init_raw = int(words[7], 16)
    if init_raw not in (0, 1):
        raise ABIDecodeError(f"initialized flag invalid: {init_raw}")
    return gross, net, bool(init_raw)


# ---------------------------------------------------------------------------
# Canonical Math Functions
# ---------------------------------------------------------------------------

def _mul_shift_128(a: int, b: int) -> int:
    return (a * b) >> 128


def get_sqrt_ratio_at_tick(tick: int) -> int:
    """Exact canonical TickMath.getSqrtRatioAtTick (Q64.96 sqrt price)."""
    if not is_strictly_int(tick):
        raise TypeError(f"Tick must be integer, got {type(tick).__name__}")
    if not (MIN_TICK <= tick <= MAX_TICK):
        raise ValueError(f"TICK_OUT_OF_BOUNDS: {tick}")
    abs_tick = abs(tick)
    ratio = int("fffcb933bd6fad37aa2d162d1a594001", 16) if (abs_tick & 0x1) != 0 else (1 << 128)
    if (abs_tick & 0x2) != 0:
        ratio = _mul_shift_128(ratio, int("fff97272373d413259a46990580e213a", 16))
    if (abs_tick & 0x4) != 0:
        ratio = _mul_shift_128(ratio, int("fff2e50f5f656932ef12357cf3c7fdcc", 16))
    if (abs_tick & 0x8) != 0:
        ratio = _mul_shift_128(ratio, int("ffe5caca7e10e4e61c3624eaa0941cd0", 16))
    if (abs_tick & 0x10) != 0:
        ratio = _mul_shift_128(ratio, int("ffcb9843d60f6159c9db58835c926644", 16))
    if (abs_tick & 0x20) != 0:
        ratio = _mul_shift_128(ratio, int("ff973b41fa98c081472e6896dfb254c0", 16))
    if (abs_tick & 0x40) != 0:
        ratio = _mul_shift_128(ratio, int("ff2ea16466c96a3843ec78b326b52861", 16))
    if (abs_tick & 0x80) != 0:
        ratio = _mul_shift_128(ratio, int("fe5dee046a99a2a811c461f1969c3053", 16))
    if (abs_tick & 0x100) != 0:
        ratio = _mul_shift_128(ratio, int("fcbe86c7900a88aedcffc83b479aa3a4", 16))
    if (abs_tick & 0x200) != 0:
        ratio = _mul_shift_128(ratio, int("f987a7253ac413176f2b074cf7815e54", 16))
    if (abs_tick & 0x400) != 0:
        ratio = _mul_shift_128(ratio, int("f3392b0822b70005940c7a398e4b70f3", 16))
    if (abs_tick & 0x800) != 0:
        ratio = _mul_shift_128(ratio, int("e7159475a2c29b7443b29c7fa6e889d9", 16))
    if (abs_tick & 0x1000) != 0:
        ratio = _mul_shift_128(ratio, int("d097f3bdfd2022b8845ad8f792aa5825", 16))
    if (abs_tick & 0x2000) != 0:
        ratio = _mul_shift_128(ratio, int("a9f746462d870fdf8a65dc1f90e061e5", 16))
    if (abs_tick & 0x4000) != 0:
        ratio = _mul_shift_128(ratio, int("70d869a156d2a1b890bb3df62baf32f7", 16))
    if (abs_tick & 0x8000) != 0:
        ratio = _mul_shift_128(ratio, int("31be135f97d08fd981231505542fcfa6", 16))
    if (abs_tick & 0x10000) != 0:
        ratio = _mul_shift_128(ratio, int("9aa508b5b7a84e1c677de54f3e99bc9", 16))
    if (abs_tick & 0x20000) != 0:
        ratio = _mul_shift_128(ratio, int("5d6af8dedb81196699c329225ee604", 16))
    if (abs_tick & 0x40000) != 0:
        ratio = _mul_shift_128(ratio, int("2216e584f5fa1ea926041bedfe98", 16))
    if (abs_tick & 0x80000) != 0:
        ratio = _mul_shift_128(ratio, int("48a170391f7dc42444e8fa2", 16))

    if tick > 0:
        ratio = ((1 << 256) - 1) // ratio

    round_up = 1 if (ratio & ((1 << 32) - 1)) > 0 else 0
    return (ratio >> 32) + round_up


def _msb(x: int) -> int:
    return x.bit_length() - 1


def get_tick_at_sqrt_ratio(sqrt_price_x96: int) -> int:
    """Exact canonical TickMath.getTickAtSqrtRatio."""
    if not is_strictly_int(sqrt_price_x96):
        raise TypeError(f"sqrt_price_x96 must be integer, got {type(sqrt_price_x96).__name__}")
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


def get_amount0_delta(sqrt_ratio_a: int, sqrt_ratio_b: int, liquidity: int, round_up: bool) -> int:
    """Exact SqrtPriceMath.getAmount0Delta."""
    if sqrt_ratio_a > sqrt_ratio_b:
        sqrt_ratio_a, sqrt_ratio_b = sqrt_ratio_b, sqrt_ratio_a
    if sqrt_ratio_a <= 0 or liquidity <= 0:
        return 0
    numerator1 = liquidity << 96
    numerator2 = sqrt_ratio_b - sqrt_ratio_a
    if round_up:
        num = numerator1 * numerator2
        step1 = (num + sqrt_ratio_b - 1) // sqrt_ratio_b
        return (step1 + sqrt_ratio_a - 1) // sqrt_ratio_a
    return ((numerator1 * numerator2) // sqrt_ratio_b) // sqrt_ratio_a


def get_amount1_delta(sqrt_ratio_a: int, sqrt_ratio_b: int, liquidity: int, round_up: bool) -> int:
    """Exact SqrtPriceMath.getAmount1Delta."""
    if sqrt_ratio_a > sqrt_ratio_b:
        sqrt_ratio_a, sqrt_ratio_b = sqrt_ratio_b, sqrt_ratio_a
    if liquidity <= 0:
        return 0
    diff = sqrt_ratio_b - sqrt_ratio_a
    if round_up:
        return (liquidity * diff + Q96 - 1) // Q96
    return (liquidity * diff) // Q96


def get_next_sqrt_price_from_input(sqrt_price: int, liquidity: int, amount_in: int, zero_for_one: bool) -> int:
    """Exact SqrtPriceMath.getNextSqrtPriceFromInput (round up)."""
    if sqrt_price <= 0 or liquidity <= 0 or amount_in <= 0:
        return sqrt_price
    if zero_for_one:
        product = amount_in * sqrt_price
        numerator = liquidity << 96
        denominator = numerator + product
        return (numerator * sqrt_price + denominator - 1) // denominator
    quotient = (amount_in << 96) // liquidity
    return sqrt_price + quotient


def compute_swap_step(
    sqrt_price_current: int,
    sqrt_price_target: int,
    liquidity: int,
    amount_remaining: int,
    fee_pips: int,
    zero_for_one: bool,
) -> Tuple[int, int, int, int]:
    """Exact SwapMath.computeSwapStep with fee denominator 1e6 (1_000_000).

    Returns (sqrt_price_next, amount_in_used, amount_out, fee_amount).
    """
    if not is_strictly_int(fee_pips) or fee_pips < 0 or fee_pips >= FEE_DENOMINATOR:
        raise ValueError(f"Fee pips out of range [0, {FEE_DENOMINATOR}): {fee_pips}")

    amount_remaining_less_fee = (amount_remaining * (FEE_DENOMINATOR - fee_pips)) // FEE_DENOMINATOR

    if zero_for_one:
        amount_in_to_target = get_amount0_delta(sqrt_price_target, sqrt_price_current, liquidity, True)
    else:
        amount_in_to_target = get_amount1_delta(sqrt_price_current, sqrt_price_target, liquidity, True)

    if amount_remaining_less_fee >= amount_in_to_target:
        sqrt_price_next = sqrt_price_target
        if zero_for_one:
            amount_out = get_amount1_delta(sqrt_price_target, sqrt_price_current, liquidity, False)
        else:
            amount_out = get_amount0_delta(sqrt_price_current, sqrt_price_target, liquidity, False)
        den = FEE_DENOMINATOR - fee_pips
        num = amount_in_to_target * fee_pips
        fee_amount = (num + den - 1) // den if num > 0 else 0
        amount_in_used = min(amount_in_to_target + fee_amount, amount_remaining)
    else:
        sqrt_price_next = get_next_sqrt_price_from_input(
            sqrt_price_current, liquidity, amount_remaining_less_fee, zero_for_one
        )
        if zero_for_one:
            amount_out = get_amount1_delta(sqrt_price_next, sqrt_price_current, liquidity, False)
        else:
            amount_out = get_amount0_delta(sqrt_price_current, sqrt_price_next, liquidity, False)
        amount_in_used = amount_remaining
        fee_amount = amount_remaining - amount_remaining_less_fee

    return sqrt_price_next, amount_in_used, amount_out, fee_amount


# ---------------------------------------------------------------------------
# Local 3-Word Coverage Bounds & Bit-to-Tick Validation
# ---------------------------------------------------------------------------

def compute_compressed_tick(tick: int, tick_spacing: int) -> int:
    """Floored compressed tick = tick // tickSpacing."""
    if not is_strictly_int(tick):
        raise TypeError(f"tick must be int, got {type(tick).__name__}")
    if not is_strictly_int(tick_spacing) or tick_spacing <= 0:
        raise ValueError(f"tick_spacing must be positive int, got {tick_spacing}")
    return tick // tick_spacing


def compute_center_word(compressed_tick: int) -> int:
    """Word position in tickBitmap = compressed_tick >> 8 (int16)."""
    if not is_strictly_int(compressed_tick):
        raise TypeError(f"compressed_tick must be int, got {type(compressed_tick).__name__}")
    word_pos = compressed_tick >> 8
    if word_pos < -32768 or word_pos > 32767:
        raise ValueError(f"center wordPos out of int16 bounds: {word_pos}")
    return word_pos


def get_local_3_words(center_word: int) -> List[int]:
    """Returns local 3 word indices [center - 1, center, center + 1]."""
    if not is_strictly_int(center_word):
        raise TypeError(f"center_word must be int, got {type(center_word).__name__}")
    words = [center_word - 1, center_word, center_word + 1]
    for w in words:
        if w < -32768 or w > 32767:
            raise ValueError(f"wordPos out of int16 bounds: {w}")
    return words


def compute_3word_tick_bounds(local_words: Sequence[int], tick_spacing: int) -> Tuple[int, int]:
    """Returns (min_tick_covered, max_tick_covered) inclusive for the local 3 words."""
    min_word = min(local_words)
    max_word = max(local_words)
    min_tick = (min_word << 8) * tick_spacing
    max_tick = (((max_word + 1) << 8) - 1) * tick_spacing
    return min_tick, max_tick


def validate_contiguous_3words_and_coverage(
    center_word: int,
    tick_spacing: int,
    words_data: Dict[int, int],
    ticks_data: Dict[int, int],
) -> Tuple[bool, List[str]]:
    """Validates that provided words are strictly contiguous [center-1, center, center+1]

    and that every set bit in the 3 words corresponds to an initialized tick in ticks_data,
    and no initialized tick is unmapped.
    """
    errors: List[str] = []
    expected_words = [center_word - 1, center_word, center_word + 1]

    for ew in expected_words:
        if ew not in words_data:
            errors.append(f"MISSING_BITMAP_WORD_{ew}")

    if errors:
        return False, errors

    # Check contiguous ordering
    actual_words = sorted(words_data.keys())
    if actual_words != expected_words:
        errors.append(f"WORDS_NOT_EXACTLY_CONTIGUOUS_3_WORDS: expected {expected_words}, got {actual_words}")

    # Bit-to-tick coverage validation
    expected_ticks: set[int] = set()
    for w_pos in expected_words:
        word_val = words_data[w_pos]
        if not is_strictly_int(word_val) or word_val < 0 or word_val >= (1 << 256):
            errors.append(f"INVALID_BITMAP_WORD_VALUE_AT_{w_pos}")
            continue

        for bit in range(256):
            if (word_val >> bit) & 1:
                compressed = (w_pos << 8) | bit
                t = compressed * tick_spacing
                expected_ticks.add(t)
                if t not in ticks_data:
                    errors.append(f"OMITTED_SETBIT_TICK_{t}_WORD_{w_pos}_BIT_{bit}")

    # Check if ticks_data has ticks that fall in these 3 words but are not set in bitmap
    min_tick, max_tick = compute_3word_tick_bounds(expected_words, tick_spacing)
    for t in ticks_data.keys():
        if min_tick <= t <= max_tick and t not in expected_ticks:
            errors.append(f"UNINITIALIZED_TICK_IN_BITMAP_{t}")

    return len(errors) == 0, errors


# ---------------------------------------------------------------------------
# Swap Simulation Engine
# ---------------------------------------------------------------------------

@dataclass
class SwapSimulationResult:
    pool: str
    zero_for_one: bool
    amount_in_specified: int
    amount_in_used: int
    amount_out: int
    fee_amount: int
    sqrt_price_before: int
    sqrt_price_after: int
    tick_before: int
    tick_after: int
    liquidity_before: int
    liquidity_after: int
    ticks_crossed_count: int
    status: str
    is_partial: bool
    stopped_at_edge: bool


def simulate_v3_exact_input_swap(
    pool: str,
    sqrt_price_x96: int,
    current_tick: int,
    liquidity: int,
    fee_pips: int,
    tick_spacing: int,
    local_words: Sequence[int],
    initialized_ticks: Dict[int, int],
    amount_in: int,
    zero_for_one: bool,
    max_steps: int = 256,
) -> SwapSimulationResult:
    """Simulates an exact-input V3 swap within ONE verified local 3-word coverage.

    Strict rules:
      - Signed liquidityNet crossing: L - net decreasing price / L + net increasing price.
      - Stops PARTIAL at uncovered edge, does NOT invent ticks.
      - Pure integer calculations, no float shortcuts.
    """
    if not is_strictly_int(amount_in):
        raise TypeError(f"amount_in must be integer, got {type(amount_in).__name__}")
    if amount_in < 0:
        raise ValueError(f"amount_in must be non-negative, got {amount_in}")

    if amount_in == 0:
        return SwapSimulationResult(
            pool=pool,
            zero_for_one=zero_for_one,
            amount_in_specified=0,
            amount_in_used=0,
            amount_out=0,
            fee_amount=0,
            sqrt_price_before=sqrt_price_x96,
            sqrt_price_after=sqrt_price_x96,
            tick_before=current_tick,
            tick_after=current_tick,
            liquidity_before=liquidity,
            liquidity_after=liquidity,
            ticks_crossed_count=0,
            status="ZERO_AMOUNT_IN",
            is_partial=False,
            stopped_at_edge=False,
        )

    min_tick_covered, max_tick_covered = compute_3word_tick_bounds(local_words, tick_spacing)
    sorted_init_ticks = sorted(initialized_ticks.keys())

    curr_price = sqrt_price_x96
    curr_tick = current_tick
    curr_liq = liquidity
    rem = amount_in
    total_out = 0
    total_fee = 0
    ticks_crossed = 0
    stopped_at_edge = False
    status = "EXACT_FILL"

    step_count = 0

    while rem > 0:
        step_count += 1
        if step_count > max_steps:
            status = "MAX_STEPS_EXCEEDED_PARTIAL"
            break

        # Zero liquidity handling: jump to next initialized tick
        if curr_liq == 0:
            if zero_for_one:
                cands = [t for t in sorted_init_ticks if t <= curr_tick and t >= min_tick_covered]
                if not cands:
                    stopped_at_edge = True
                    status = "UNCOVERED_EDGE_ZERO_LIQUIDITY_PARTIAL"
                    break
                target_tick = cands[-1]
                target_price = get_sqrt_ratio_at_tick(target_tick)
                curr_price = target_price
                net = initialized_ticks.get(target_tick, 0)
                curr_liq -= net
                curr_tick = target_tick - 1
                ticks_crossed += 1
                continue
            else:
                cands = [t for t in sorted_init_ticks if t > curr_tick and t <= max_tick_covered]
                if not cands:
                    stopped_at_edge = True
                    status = "UNCOVERED_EDGE_ZERO_LIQUIDITY_PARTIAL"
                    break
                target_tick = cands[0]
                target_price = get_sqrt_ratio_at_tick(target_tick)
                curr_price = target_price
                net = initialized_ticks.get(target_tick, 0)
                curr_liq += net
                curr_tick = target_tick
                ticks_crossed += 1
                continue

        # Determine target tick and whether it is the uncovered edge boundary
        is_edge = False
        if zero_for_one:
            cands = [t for t in sorted_init_ticks if t <= curr_tick and t >= min_tick_covered]
            if cands:
                target_tick = cands[-1]
            else:
                target_tick = min_tick_covered
                is_edge = True
        else:
            cands = [t for t in sorted_init_ticks if t > curr_tick and t <= max_tick_covered]
            if cands:
                target_tick = cands[0]
            else:
                target_tick = max_tick_covered
                is_edge = True

        target_price = get_sqrt_ratio_at_tick(target_tick)

        # Execute single step
        next_price, in_used, out_produced, fee_step = compute_swap_step(
            curr_price, target_price, curr_liq, rem, fee_pips, zero_for_one
        )

        rem -= in_used
        total_out += out_produced
        total_fee += fee_step
        curr_price = next_price

        # Check if target tick boundary was reached
        if curr_price == target_price:
            if is_edge:
                if rem > 0:
                    stopped_at_edge = True
                    status = "UNCOVERED_EDGE_STOP_PARTIAL"
                    break
            else:
                net = initialized_ticks.get(target_tick, 0)
                if zero_for_one:
                    curr_liq -= net
                    curr_tick = target_tick - 1
                else:
                    curr_liq += net
                    curr_tick = target_tick
                ticks_crossed += 1
        else:
            curr_tick = get_tick_at_sqrt_ratio(curr_price)
            break

    used = amount_in - rem
    is_partial = (rem > 0)

    return SwapSimulationResult(
        pool=pool,
        zero_for_one=zero_for_one,
        amount_in_specified=amount_in,
        amount_in_used=used,
        amount_out=total_out,
        fee_amount=total_fee,
        sqrt_price_before=sqrt_price_x96,
        sqrt_price_after=curr_price,
        tick_before=current_tick,
        tick_after=curr_tick,
        liquidity_before=liquidity,
        liquidity_after=curr_liq,
        ticks_crossed_count=ticks_crossed,
        status=status,
        is_partial=is_partial,
        stopped_at_edge=stopped_at_edge,
    )


# ---------------------------------------------------------------------------
# 26-Point Deterministic Ladder & 2-Directional Cycles
# ---------------------------------------------------------------------------

def generate_26_ladder_points(base_amount: int = DEFAULT_LADDER_BASE_WEI) -> List[int]:
    """Generates 26 deterministic integer input ladder points."""
    if not is_strictly_int(base_amount) or base_amount <= 0:
        raise ValueError(f"base_amount must be positive int, got {base_amount}")
    return [base_amount * (2 ** i) for i in range(LADDER_POINTS_COUNT)]


@dataclass
class CycleQuoteResult:
    ladder_index: int
    cycle_direction: str
    input_token: str
    output_token: str
    amount_in_raw: int
    leg1_pool: str
    leg1_in_used: int
    leg1_out: int
    leg1_status: str
    leg2_pool: str
    leg2_in_used: int
    leg2_out: int
    leg2_status: str
    net_token_delta: int
    is_partial: bool
    status: str


def evaluate_two_pool_ladder(
    pool_a_data: Dict[str, Any],
    pool_b_data: Dict[str, Any],
    ladder_points: Sequence[int],
) -> Tuple[List[CycleQuoteResult], Dict[str, Any]]:
    """Evaluates 26 ladder points across two directional cycles between two pools."""
    if len(ladder_points) != LADDER_POINTS_COUNT:
        raise ValueError(f"Ladder points count must be {LADDER_POINTS_COUNT}, got {len(ladder_points)}")

    p_a_t0 = pool_a_data["token0"].lower()
    p_a_t1 = pool_a_data["token1"].lower()
    p_b_t0 = pool_b_data["token0"].lower()
    p_b_t1 = pool_b_data["token1"].lower()

    if p_a_t0 != p_b_t0 or p_a_t1 != p_b_t1:
        raise GuardViolationError(
            f"Token pair mismatch: pool_a=({p_a_t0}, {p_a_t1}) vs pool_b=({p_b_t0}, {p_b_t1})"
        )

    hash_a = pool_a_data.get("header_hash", "").lower()
    hash_b = pool_b_data.get("header_hash", "").lower()
    if not is_valid_hex_hash(hash_a) or not is_valid_hex_hash(hash_b) or hash_a != hash_b:
        raise GuardViolationError(f"Pinned header hash mismatch or invalid: {hash_a} vs {hash_b}")

    results: List[CycleQuoteResult] = []

    for idx, amt in enumerate(ladder_points):
        # --- Cycle 0 (Token 0) ---
        leg1_c0 = simulate_v3_exact_input_swap(
            pool=pool_a_data["address"],
            sqrt_price_x96=pool_a_data["sqrtPriceX96"],
            current_tick=pool_a_data["tick"],
            liquidity=pool_a_data["liquidity"],
            fee_pips=pool_a_data["fee"],
            tick_spacing=pool_a_data["tickSpacing"],
            local_words=pool_a_data["local_words"],
            initialized_ticks=pool_a_data["ticks"],
            amount_in=amt,
            zero_for_one=True,
        )
        if leg1_c0.amount_out > 0:
            leg2_c0 = simulate_v3_exact_input_swap(
                pool=pool_b_data["address"],
                sqrt_price_x96=pool_b_data["sqrtPriceX96"],
                current_tick=pool_b_data["tick"],
                liquidity=pool_b_data["liquidity"],
                fee_pips=pool_b_data["fee"],
                tick_spacing=pool_b_data["tickSpacing"],
                local_words=pool_b_data["local_words"],
                initialized_ticks=pool_b_data["ticks"],
                amount_in=leg1_c0.amount_out,
                zero_for_one=False,
            )
        else:
            leg2_c0 = SwapSimulationResult(
                pool=pool_b_data["address"],
                zero_for_one=False,
                amount_in_specified=0,
                amount_in_used=0,
                amount_out=0,
                fee_amount=0,
                sqrt_price_before=pool_b_data["sqrtPriceX96"],
                sqrt_price_after=pool_b_data["sqrtPriceX96"],
                tick_before=pool_b_data["tick"],
                tick_after=pool_b_data["tick"],
                liquidity_before=pool_b_data["liquidity"],
                liquidity_after=pool_b_data["liquidity"],
                ticks_crossed_count=0,
                status="LEG1_ZERO_OUT",
                is_partial=True,
                stopped_at_edge=False,
            )

        c0_is_partial = leg1_c0.is_partial or leg2_c0.is_partial
        c0_net_delta = leg2_c0.amount_out - amt
        c0_status = "OK" if not c0_is_partial else "PARTIAL_COVERAGE"

        results.append(
            CycleQuoteResult(
                ladder_index=idx,
                cycle_direction="CYCLE_0_TOKEN0_IN_OUT",
                input_token=p_a_t0,
                output_token=p_a_t0,
                amount_in_raw=amt,
                leg1_pool=pool_a_data["address"],
                leg1_in_used=leg1_c0.amount_in_used,
                leg1_out=leg1_c0.amount_out,
                leg1_status=leg1_c0.status,
                leg2_pool=pool_b_data["address"],
                leg2_in_used=leg2_c0.amount_in_used,
                leg2_out=leg2_c0.amount_out,
                leg2_status=leg2_c0.status,
                net_token_delta=c0_net_delta,
                is_partial=c0_is_partial,
                status=c0_status,
            )
        )

        # --- Cycle 1 (Token 1) ---
        leg1_c1 = simulate_v3_exact_input_swap(
            pool=pool_a_data["address"],
            sqrt_price_x96=pool_a_data["sqrtPriceX96"],
            current_tick=pool_a_data["tick"],
            liquidity=pool_a_data["liquidity"],
            fee_pips=pool_a_data["fee"],
            tick_spacing=pool_a_data["tickSpacing"],
            local_words=pool_a_data["local_words"],
            initialized_ticks=pool_a_data["ticks"],
            amount_in=amt,
            zero_for_one=False,
        )
        if leg1_c1.amount_out > 0:
            leg2_c1 = simulate_v3_exact_input_swap(
                pool=pool_b_data["address"],
                sqrt_price_x96=pool_b_data["sqrtPriceX96"],
                current_tick=pool_b_data["tick"],
                liquidity=pool_b_data["liquidity"],
                fee_pips=pool_b_data["fee"],
                tick_spacing=pool_b_data["tickSpacing"],
                local_words=pool_b_data["local_words"],
                initialized_ticks=pool_b_data["ticks"],
                amount_in=leg1_c1.amount_out,
                zero_for_one=True,
            )
        else:
            leg2_c1 = SwapSimulationResult(
                pool=pool_b_data["address"],
                zero_for_one=True,
                amount_in_specified=0,
                amount_in_used=0,
                amount_out=0,
                fee_amount=0,
                sqrt_price_before=pool_b_data["sqrtPriceX96"],
                sqrt_price_after=pool_b_data["sqrtPriceX96"],
                tick_before=pool_b_data["tick"],
                tick_after=pool_b_data["tick"],
                liquidity_before=pool_b_data["liquidity"],
                liquidity_after=pool_b_data["liquidity"],
                ticks_crossed_count=0,
                status="LEG1_ZERO_OUT",
                is_partial=True,
                stopped_at_edge=False,
            )

        c1_is_partial = leg1_c1.is_partial or leg2_c1.is_partial
        c1_net_delta = leg2_c1.amount_out - amt
        c1_status = "OK" if not c1_is_partial else "PARTIAL_COVERAGE"

        results.append(
            CycleQuoteResult(
                ladder_index=idx,
                cycle_direction="CYCLE_1_TOKEN1_IN_OUT",
                input_token=p_a_t1,
                output_token=p_a_t1,
                amount_in_raw=amt,
                leg1_pool=pool_a_data["address"],
                leg1_in_used=leg1_c1.amount_in_used,
                leg1_out=leg1_c1.amount_out,
                leg1_status=leg1_c1.status,
                leg2_pool=pool_b_data["address"],
                leg2_in_used=leg2_c1.amount_in_used,
                leg2_out=leg2_c1.amount_out,
                leg2_status=leg2_c1.status,
                net_token_delta=c1_net_delta,
                is_partial=c1_is_partial,
                status=c1_status,
            )
        )

    c0_items = [r for r in results if r.cycle_direction == "CYCLE_0_TOKEN0_IN_OUT"]
    c1_items = [r for r in results if r.cycle_direction == "CYCLE_1_TOKEN1_IN_OUT"]

    c0_pos = sum(1 for r in c0_items if r.net_token_delta > 0)
    c0_nonpos = sum(1 for r in c0_items if r.net_token_delta <= 0)
    c0_partial = sum(1 for r in c0_items if r.is_partial)

    c1_pos = sum(1 for r in c1_items if r.net_token_delta > 0)
    c1_nonpos = sum(1 for r in c1_items if r.net_token_delta <= 0)
    c1_partial = sum(1 for r in c1_items if r.is_partial)

    metrics = {
        "ladder_points_count": len(ladder_points),
        "total_evaluations": len(results),
        "cycle_0_token0": {
            "token": p_a_t0,
            "positive_count": c0_pos,
            "nonpositive_count": c0_nonpos,
            "partial_count": c0_partial,
            "min_net_delta": min(r.net_token_delta for r in c0_items),
            "max_net_delta": max(r.net_token_delta for r in c0_items),
        },
        "cycle_1_token1": {
            "token": p_a_t1,
            "positive_count": c1_pos,
            "nonpositive_count": c1_nonpos,
            "partial_count": c1_partial,
            "min_net_delta": min(r.net_token_delta for r in c1_items),
            "max_net_delta": max(r.net_token_delta for r in c1_items),
        },
    }

    return results, metrics


# ---------------------------------------------------------------------------
# Injected Fixtures & Fail-Closed Collector Verification
# ---------------------------------------------------------------------------

def build_coherent_injected_fixture() -> Dict[str, Any]:
    """Constructs deterministic coherent injected fixture based on verified V3 pair.

    Strict rule: Input injection for pure math NEVER constitutes on-chain attestation.
    Always marks is_actual_state_present=False.
    """
    pool1 = "0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca"
    pool2 = "0x69bfaf19c9f377bb306a89aed9f6b07e2c1a8d9a"
    tok0 = "0x0bd7d308f8e1639fab988df18a8011f41eacad73"
    tok1 = "0x5fc5360d0400a0fd4f2af552add042d716f1d168"
    pinned_hash = "0xcaa9e42c0649f70c655bce11e53e256d88689036638cc2cc67237cdf81a49b38"
    block_n = 82764120

    # Pool 1: fee=100 (10 bps = 100/1e6), spacing=1, tick=-197808, word=-773
    # tick = -197808, compressed = -197808, word = -197808 >> 8 = -773
    # bit in word -773: -197808 - (-773 << 8) = -197808 - (-197888) = 80
    # bit in word -774: -198072 - (-774 << 8) = -198072 - (-198144) = 72
    # bit in word -773: -197802 - (-773 << 8) = -197802 - (-197888) = 86
    p1_words = [-774, -773, -772]
    p1_bitmap = {
        -774: 1 << 72,
        -773: (1 << 80) | (1 << 86),
        -772: 0,
    }
    p1_ticks = {
        -198072: 500_000,
        -197808: 1_000_000,
        -197802: -500_000,
    }

    # Pool 2: fee=500 (50 bps = 500/1e6), spacing=10, tick=-197809, word=-78
    # tick = -197809, compressed = -19781, word = -19781 >> 8 = -78
    # tick -197810: compressed = -19781, word = -78, bit = -19781 - (-78 << 8) = -19781 - (-19968) = 187
    # tick -197070: compressed = -19707, word = -77, bit = -19707 - (-77 << 8) = -19707 - (-19712) = 5
    p2_words = [-79, -78, -77]
    p2_bitmap = {
        -79: 0,
        -78: 1 << 187,
        -77: 1 << 5,
    }
    p2_ticks = {
        -197810: 800_000,
        -197070: -400_000,
    }

    return {
        "schema_version": "t032_tickquotes_fixture/1.0",
        "provenance": {
            "source": "INJECTED_COHERENT_FIXTURE",
            "chain_id": 4663,
            "pinned_block_n": block_n,
            "pinned_header_hash": pinned_hash,
            "attestation": "Input injection for pure math never on-chain attestation",
        },
        "pools": {
            pool1: {
                "address": pool1,
                "token0": tok0,
                "token1": tok1,
                "header_hash": pinned_hash,
                "sqrtPriceX96": 155169019623253597580665337,
                "tick": -197808,
                "liquidity": 1500000000000000000,
                "fee": 100,
                "tickSpacing": 1,
                "local_words": p1_words,
                "bitmap_words": p1_bitmap,
                "ticks": p1_ticks,
                "is_truncated": False,
            },
            pool2: {
                "address": pool2,
                "token0": tok0,
                "token1": tok1,
                "header_hash": pinned_hash,
                "sqrtPriceX96": 155146950284521408375121284,
                "tick": -197809,
                "liquidity": 900000000000000000,
                "fee": 500,
                "tickSpacing": 10,
                "local_words": p2_words,
                "bitmap_words": p2_bitmap,
                "ticks": p2_ticks,
                "is_truncated": False,
            },
        },
    }


def validate_and_parse_bundle(
    raw_bundle: Dict[str, Any],
) -> Tuple[bool, List[str], Dict[str, Any], bool]:
    """Validates bundle dataset sourceIDs/pinnedhash/allgetter ABI coverage.

    Strict rules:
      - pure injected format ALWAYS yields is_actual_state_present=False.
      - Any collector input lacking complete raw getter/bitmap/tick proof cannot be actual verified.
      - Bit-to-tick coverage and contiguous 3-word bounds strictly validated.
      - No adoption of final_verdict string alone.
    Returns (is_valid, reasons, parsed_pools, is_actual_state_present).
    """
    reasons: List[str] = []

    if not isinstance(raw_bundle, dict):
        return False, ["RAW_BUNDLE_NOT_DICT"], {}, False

    # Check for T030 wrapper format where actual_pinned_state might be null / unperformed
    if raw_bundle.get("actual_rpc_performed") is False or raw_bundle.get("actual_pinned_state") is None:
        if "actual_rpc_performed" in raw_bundle or "actual_pinned_state" in raw_bundle:
            return False, ["ACTUAL_COLLECTOR_STATE_NULL_OR_UNPERFORMED"], {}, False

    # Check for direct injected fixture format
    # Injected format can be valid for pure math simulation, but NEVER on-chain attestation!
    if "pools" in raw_bundle:
        pools = raw_bundle["pools"]
        if not isinstance(pools, dict) or len(pools) < 2:
            return False, ["INJECTED_POOLS_LESS_THAN_2"], {}, False

        # Validate typed bounds on injected format
        parsed_injected: Dict[str, Any] = {}
        for p_addr, p_data in pools.items():
            if not is_valid_hex_address(p_addr):
                reasons.append(f"INVALID_POOL_ADDRESS: {p_addr}")
                continue
            t0 = p_data.get("token0")
            t1 = p_data.get("token1")
            h = p_data.get("header_hash")
            sqrt_p = p_data.get("sqrtPriceX96")
            tick = p_data.get("tick")
            liq = p_data.get("liquidity")
            fee = p_data.get("fee")
            ts = p_data.get("tickSpacing")
            words = p_data.get("local_words")
            ticks_map = p_data.get("ticks")

            if not is_valid_hex_address(t0) or not is_valid_hex_address(t1) or t0.lower() >= t1.lower():
                reasons.append(f"POOL_{p_addr}_INVALID_OR_UNSORTED_TOKENS")
            if not is_valid_hex_hash(h):
                reasons.append(f"POOL_{p_addr}_INVALID_HEADER_HASH")
            if not is_strictly_int(sqrt_p) or not (MIN_SQRT_RATIO <= sqrt_p < MAX_SQRT_RATIO):
                reasons.append(f"POOL_{p_addr}_INVALID_SQRT_PRICE")
            if not is_strictly_int(tick) or not (MIN_TICK <= tick <= MAX_TICK):
                reasons.append(f"POOL_{p_addr}_INVALID_TICK")
            if not is_strictly_int(liq) or liq < 0 or liq >= (1 << 128):
                reasons.append(f"POOL_{p_addr}_INVALID_LIQUIDITY")
            if not is_strictly_int(fee) or fee <= 0 or fee >= FEE_DENOMINATOR:
                reasons.append(f"POOL_{p_addr}_INVALID_FEE_OR_GTE_1E6")
            if not is_strictly_int(ts) or ts <= 0:
                reasons.append(f"POOL_{p_addr}_INVALID_TICK_SPACING")
            if not isinstance(words, (list, tuple)) or len(words) != 3 or any(not is_strictly_int(w) for w in words):
                reasons.append(f"POOL_{p_addr}_INVALID_LOCAL_WORDS")
            if not isinstance(ticks_map, dict):
                reasons.append(f"POOL_{p_addr}_INVALID_TICKS_MAP")

            # Validate contiguous 3 words
            if is_strictly_int(tick) and is_strictly_int(ts) and ts > 0 and isinstance(words, (list, tuple)) and len(words) == 3:
                comp = compute_compressed_tick(tick, ts)
                center_w = compute_center_word(comp)
                expected_w = get_local_3_words(center_w)
                if list(words) != expected_w:
                    reasons.append(f"POOL_{p_addr}_WORDS_NOT_CENTERED_ON_TICK: {words} != {expected_w}")

                # If bitmap_words is provided, validate bit-to-tick coverage
                b_words = p_data.get("bitmap_words")
                if isinstance(b_words, dict) and isinstance(ticks_map, dict):
                    valid_cov, cov_errs = validate_contiguous_3words_and_coverage(
                        center_w, ts, b_words, ticks_map
                    )
                    if not valid_cov:
                        reasons.extend([f"POOL_{p_addr}_{e}" for e in cov_errs])

            parsed_injected[p_addr.lower()] = p_data

        is_valid = len(parsed_injected) >= 2 and len(reasons) == 0
        # Pure injected format ALWAYS has is_actual_state_present=False
        return is_valid, reasons, parsed_injected, False

    # Check for collector schema structure with full raw proof requirements
    if "pool_records" in raw_bundle and "parameters" in raw_bundle:
        params = raw_bundle.get("parameters", {})
        header_hash = params.get("header_hash")
        block_n = params.get("fixed_head_n")
        pool_records = raw_bundle.get("pool_records", {})
        pool_words_decoded = raw_bundle.get("pool_words_decoded", {})
        pool_ticks_decoded = raw_bundle.get("pool_ticks_decoded", {})
        metrics = raw_bundle.get("metrics", {})

        if not is_valid_hex_hash(header_hash):
            reasons.append(f"INVALID_HEADER_HASH: {header_hash}")
        if not is_strictly_int(block_n) or block_n <= 0:
            reasons.append(f"INVALID_BLOCK_N: {block_n}")

        # is_truncated must enforce coverage: if truncated, fail actual state validation
        is_truncated = metrics.get("is_truncated", False)
        if type(is_truncated) is not bool or is_truncated:
            reasons.append("COLLECTOR_STATE_IS_TRUNCATED")

        parsed_pools: Dict[str, Any] = {}
        for p_addr, p_rec in pool_records.items():
            if not is_valid_hex_address(p_addr):
                reasons.append(f"INVALID_POOL_ADDR: {p_addr}")
                continue

            # Core getters rawABI checks and decoded match checks
            slot0_rec = p_rec.get("slot0", {})
            liq_rec = p_rec.get("liquidity", {})
            fee_rec = p_rec.get("fee", {})
            ts_rec = p_rec.get("tickSpacing", {})
            t0_rec = p_rec.get("token0", {})
            t1_rec = p_rec.get("token1", {})

            # 1. slot0 verification
            slot0_raw = slot0_rec.get("raw_result")
            slot0_dec = slot0_rec.get("decoded")
            if not slot0_raw or not slot0_dec:
                reasons.append(f"POOL_{p_addr}_MISSING_RAW_OR_DECODED_SLOT0")
                continue
            try:
                raw_sqrt, raw_tick = decode_raw_slot0(slot0_raw)
                if raw_sqrt != slot0_dec.get("sqrtPriceX96") or raw_tick != slot0_dec.get("tick"):
                    reasons.append(f"POOL_{p_addr}_SLOT0_RAW_DECODED_MISMATCH")
            except Exception as ex:
                reasons.append(f"POOL_{p_addr}_SLOT0_RAW_DECODE_FAILED: {ex}")
                continue

            # 2. liquidity verification
            liq_raw = liq_rec.get("raw_result")
            liq_dec = liq_rec.get("decoded")
            if not liq_raw or not is_strictly_int(liq_dec):
                reasons.append(f"POOL_{p_addr}_MISSING_RAW_OR_DECODED_LIQUIDITY")
                continue
            try:
                raw_liq = decode_raw_liquidity(liq_raw)
                if raw_liq != liq_dec:
                    reasons.append(f"POOL_{p_addr}_LIQUIDITY_RAW_DECODED_MISMATCH")
            except Exception as ex:
                reasons.append(f"POOL_{p_addr}_LIQUIDITY_RAW_DECODE_FAILED: {ex}")
                continue

            # 3. fee verification
            fee_raw = fee_rec.get("raw_result")
            fee_dec = fee_rec.get("decoded")
            if not fee_raw or not is_strictly_int(fee_dec) or fee_dec >= FEE_DENOMINATOR:
                reasons.append(f"POOL_{p_addr}_INVALID_OR_MISSING_FEE")
                continue
            try:
                raw_fee = decode_raw_fee(fee_raw)
                if raw_fee != fee_dec:
                    reasons.append(f"POOL_{p_addr}_FEE_RAW_DECODED_MISMATCH")
            except Exception as ex:
                reasons.append(f"POOL_{p_addr}_FEE_RAW_DECODE_FAILED: {ex}")
                continue

            # 4. tickSpacing verification
            ts_raw = ts_rec.get("raw_result")
            ts_dec = ts_rec.get("decoded")
            if not ts_raw or not is_strictly_int(ts_dec) or ts_dec <= 0:
                reasons.append(f"POOL_{p_addr}_INVALID_OR_MISSING_TICK_SPACING")
                continue
            try:
                raw_ts = decode_raw_tick_spacing(ts_raw)
                if raw_ts != ts_dec:
                    reasons.append(f"POOL_{p_addr}_TICK_SPACING_RAW_DECODED_MISMATCH")
            except Exception as ex:
                reasons.append(f"POOL_{p_addr}_TICK_SPACING_RAW_DECODE_FAILED: {ex}")
                continue

            # 5. tokens verification
            t0_raw = t0_rec.get("raw_result")
            t0_dec = t0_rec.get("decoded")
            t1_raw = t1_rec.get("raw_result")
            t1_dec = t1_rec.get("decoded")
            if not t0_raw or not t0_dec or not t1_raw or not t1_dec:
                reasons.append(f"POOL_{p_addr}_MISSING_RAW_OR_DECODED_TOKENS")
                continue
            try:
                raw_t0 = decode_raw_token_address(t0_raw)
                raw_t1 = decode_raw_token_address(t1_raw)
                if raw_t0 != t0_dec.lower() or raw_t1 != t1_dec.lower():
                    reasons.append(f"POOL_{p_addr}_TOKENS_RAW_DECODED_MISMATCH")
                if raw_t0 >= raw_t1:
                    reasons.append(f"POOL_{p_addr}_TOKENS_NOT_CANONICALLY_SORTED")
            except Exception as ex:
                reasons.append(f"POOL_{p_addr}_TOKENS_RAW_DECODE_FAILED: {ex}")
                continue

            # 6. Center word and local 3 words verification from tick
            comp = compute_compressed_tick(raw_tick, raw_ts)
            center_w = compute_center_word(comp)
            expected_local_words = get_local_3_words(center_w)

            # 7. Check actual bitmap words provided
            words_dict: Dict[int, int] = {}
            for w_item in pool_words_decoded.get(p_addr, []):
                w_pos = w_item.get("word_pos")
                w_raw = w_item.get("raw_result")
                w_dec = w_item.get("decoded_word")
                if is_strictly_int(w_pos) and w_raw and is_strictly_int(w_dec):
                    try:
                        raw_w_val = decode_raw_tick_bitmap(w_raw)
                        if raw_w_val != w_dec:
                            reasons.append(f"POOL_{p_addr}_WORD_{w_pos}_RAW_DECODED_MISMATCH")
                        words_dict[w_pos] = raw_w_val
                    except Exception as ex:
                        reasons.append(f"POOL_{p_addr}_WORD_{w_pos}_DECODE_FAILED: {ex}")

            # 8. Check ticks and bit-to-tick coverage
            ticks_dict: Dict[int, int] = {}
            for t_item in pool_ticks_decoded.get(p_addr, []):
                t_val = t_item.get("tick")
                t_raw = t_item.get("raw_result")
                t_dec = t_item.get("decoded", {})
                if is_strictly_int(t_val) and t_raw and isinstance(t_dec, dict):
                    try:
                        t_gross, t_net, t_init = decode_raw_ticks(t_raw)
                        if t_net != t_dec.get("liquidityNet") or t_init != t_dec.get("initialized"):
                            reasons.append(f"POOL_{p_addr}_TICK_{t_val}_RAW_DECODED_MISMATCH")
                        if t_init:
                            ticks_dict[t_val] = t_net
                    except Exception as ex:
                        reasons.append(f"POOL_{p_addr}_TICK_{t_val}_DECODE_FAILED: {ex}")

            # Verify contiguous 3-word bitmap coverage
            valid_coverage, cov_errs = validate_contiguous_3words_and_coverage(
                center_w, raw_ts, words_dict, ticks_dict
            )
            if not valid_coverage:
                reasons.extend([f"POOL_{p_addr}_{err}" for err in cov_errs])

            parsed_pools[p_addr.lower()] = {
                "address": p_addr.lower(),
                "token0": raw_t0,
                "token1": raw_t1,
                "header_hash": header_hash.lower(),
                "sqrtPriceX96": raw_sqrt,
                "tick": raw_tick,
                "liquidity": raw_liq,
                "fee": raw_fee,
                "tickSpacing": raw_ts,
                "local_words": expected_local_words,
                "bitmap_words": words_dict,
                "ticks": ticks_dict,
                "is_truncated": is_truncated,
            }

        is_valid = len(parsed_pools) >= 2 and len(reasons) == 0
        # Primary: raw ABI consistency alone does not establish dispatch IDs,
        # immutable EIP-1898 request references, or independently matched header recheck.
        # Current collector schema omits complete request/response proof. Keep live trust UNKNOWN.
        if is_valid:
            reasons.append("PRIMARY_REQUIRED_DISPATCH_AND_HEADER_PROOF_NOT_IMPLEMENTED")
        return is_valid, reasons, parsed_pools, False

    return False, ["UNRECOGNIZED_BUNDLE_SCHEMA"], {}, False


# ---------------------------------------------------------------------------
# Evaluator Engine & Dynamic Verdict Assembly
# ---------------------------------------------------------------------------

class TickQuotesEvaluator:
    """Finite V3 tick-aware conditional quote evaluator."""

    def __init__(
        self,
        input_artifact_path: Optional[str] = None,
        out_dir: str = DEFAULT_OUT_DIR,
        ladder_base: int = DEFAULT_LADDER_BASE_WEI,
    ) -> None:
        self.input_artifact_path = input_artifact_path
        self.out_dir = out_dir
        self.ladder_base = ladder_base
        self.start_wall = time.time()
        self.start_mono = time.monotonic()

    def run(self) -> Dict[str, Any]:
        degenerate_reasons: List[str] = []
        is_degenerate = False

        # Step 1: Ingest input bundle or fallback to injected fixture
        actual_input_found = False
        raw_bundle = None
        input_source = "UNKNOWN"

        candidate_paths = []
        if self.input_artifact_path:
            candidate_paths.append(self.input_artifact_path)
        candidate_paths.extend([DEFAULT_INPUT_ARTIFACT, FALLBACK_INPUT_ARTIFACT])

        for p in candidate_paths:
            if os.path.exists(p):
                try:
                    with open(p, "r", encoding="utf-8") as f:
                        raw_bundle = json.load(f)
                    actual_input_found = True
                    input_source = p
                    break
                except Exception as ex:
                    degenerate_reasons.append(f"FAILED_READ_CANDIDATE_{p}: {ex}")

        actual_collector_verified = False
        actual_reason = ""

        if actual_input_found and raw_bundle is not None:
            # Check if actual collector result is valid
            bundle_valid, val_reasons, pools, has_actual_state = validate_and_parse_bundle(raw_bundle)
            if bundle_valid and has_actual_state:
                actual_collector_verified = True
            else:
                actual_collector_verified = False
                actual_reason = "; ".join(val_reasons) if val_reasons else "COLLECTOR_EVIDENCE_NOT_ACTUAL_ATTESTED"
                # Fallback to injected fixture for pure math evaluation
                input_source = f"{input_source} (UNVERIFIED: {actual_reason})"
                raw_bundle = build_coherent_injected_fixture()
                bundle_valid, val_reasons, pools, _ = validate_and_parse_bundle(raw_bundle)
        else:
            # Missing actual collector input: mark actual UNKNOWN and implement injected fixture
            input_source = "INJECTED_FIXTURE_MISSING_ACTUAL"
            raw_bundle = build_coherent_injected_fixture()
            bundle_valid, val_reasons, pools, _ = validate_and_parse_bundle(raw_bundle)

        if not bundle_valid:
            is_degenerate = True
            degenerate_reasons.extend(val_reasons)

        pool_keys = list(pools.keys())
        if len(pool_keys) < 2:
            is_degenerate = True
            degenerate_reasons.append(f"INSUFFICIENT_POOLS_FOR_PAIR_CYCLE: count={len(pool_keys)} < 2")
            pool_a_data = {}
            pool_b_data = {}
        else:
            pool_a_data = pools[pool_keys[0]]
            pool_b_data = pools[pool_keys[1]]

        # Degeneracy check on pool state
        if pool_a_data and pool_b_data:
            if pool_a_data.get("liquidity", 0) <= 0 or pool_b_data.get("liquidity", 0) <= 0:
                is_degenerate = True
                degenerate_reasons.append("ZERO_OR_NEGATIVE_LIQUIDITY_IN_EVALUATED_POOLS")
            if len(pool_a_data.get("ticks", {})) == 0 and len(pool_b_data.get("ticks", {})) == 0:
                is_degenerate = True
                degenerate_reasons.append("ZERO_INITIALIZED_TICKS_IN_LOCAL_COVERAGE")

        # Step 3: Run 26 deterministic ladder evaluations
        ladder_points = generate_26_ladder_points(self.ladder_base)
        cycle_results: List[CycleQuoteResult] = []
        ladder_metrics: Dict[str, Any] = {}

        if not is_degenerate:
            try:
                cycle_results, ladder_metrics = evaluate_two_pool_ladder(
                    pool_a_data, pool_b_data, ladder_points
                )
            except Exception as ex:
                is_degenerate = True
                degenerate_reasons.append(f"LADDER_EVALUATION_FAILED: {ex}")

        # Elapsed timings
        mono_duration = time.monotonic() - self.start_mono
        wall_duration = time.time() - self.start_wall

        # Step 4: Assembled Dynamic Verdict and Conclusion
        if is_degenerate:
            final_verdict = "DEGENERATE_DATASET_EXCLUDED"
        elif not actual_collector_verified:
            final_verdict = "UNKNOWN_ACTUAL_UNAVAILABLE_INJECTED_EVALUATED"
        elif any(p.get("is_truncated", False) for p in (pool_a_data, pool_b_data)):
            final_verdict = "UNKNOWN_TRUNCATED_TICKS_PRESENT"
        else:
            final_verdict = "TICK_QUOTES_COHERENT_EVALUATION_COMPLETE"

        # Calculate exact counts and deltas
        c0_pos = ladder_metrics.get("cycle_0_token0", {}).get("positive_count", 0)
        c0_nonpos = ladder_metrics.get("cycle_0_token0", {}).get("nonpositive_count", 0)
        c0_partial = ladder_metrics.get("cycle_0_token0", {}).get("partial_count", 0)
        c0_min = ladder_metrics.get("cycle_0_token0", {}).get("min_net_delta", 0)
        c0_max = ladder_metrics.get("cycle_0_token0", {}).get("max_net_delta", 0)

        c1_pos = ladder_metrics.get("cycle_1_token1", {}).get("positive_count", 0)
        c1_nonpos = ladder_metrics.get("cycle_1_token1", {}).get("nonpositive_count", 0)
        c1_partial = ladder_metrics.get("cycle_1_token1", {}).get("partial_count", 0)
        c1_min = ladder_metrics.get("cycle_1_token1", {}).get("min_net_delta", 0)
        c1_max = ladder_metrics.get("cycle_1_token1", {}).get("max_net_delta", 0)

        assembled_conclusion = (
            f"测量固定基准：输入源={input_source}（实际文件存在={actual_input_found}，真实采集就绪={actual_collector_verified}）。 "
            f"评估池数量={len(pools)}，对偶池对=({pool_a_data.get('address', 'none')}, {pool_b_data.get('address', 'none')})。 "
            f"固定区块哈希对齐={pool_a_data.get('header_hash', 'none') == pool_b_data.get('header_hash', 'none')}。 "
            f"26阶确定性输入梯级评估：总样本数={len(cycle_results)}/52（差值={52 - len(cycle_results)}）。 "
            f"周期0（Token 0闭环）：正收益样本数={c0_pos}/{LADDER_POINTS_COUNT}，非正收益样本数={c0_nonpos}/{LADDER_POINTS_COUNT}，"
            f"受限3-Word边缘停滞截断数={c0_partial}/{LADDER_POINTS_COUNT}，净差值区间=[{c0_min}, {c0_max}]。 "
            f"周期1（Token 1闭环）：正收益样本数={c1_pos}/{LADDER_POINTS_COUNT}，非正收益样本数={c1_nonpos}/{LADDER_POINTS_COUNT}，"
            f"受限3-Word边缘停滞截断数={c1_partial}/{LADDER_POINTS_COUNT}，净差值区间=[{c1_min}, {c1_max}]。 "
            f"资产折算约束：禁止跨代币单位相加，无法折算为统合法币或USD价值，原因是链上报价缺乏客观外部无滑点清算汇率。 "
            f"原生上下文负债状态={('UNKNOWN' if not actual_collector_verified else 'UNVERIFIED_TAX')}，无任何可执行EV或净利润声称。 "
            f"退化状态={is_degenerate}（退化原因数={len(degenerate_reasons)}）。 "
            f"耗时：单调时钟={mono_duration:.4f}s，墙上时钟={wall_duration:.4f}s。 "
            f"最终裁决={final_verdict}。 "
            f"认证边界说明：本评估仅在局部3个Word覆盖下进行纯数学整数仿真，输入注入绝不构成链上执行认证；结论为负是可接受且预期的事实结果。"
        )

        output_payload = {
            "schema_version": "t032_tickquotes/1.0",
            "provenance": {
                "input_source": input_source,
                "actual_input_found": actual_input_found,
                "actual_collector_verified": actual_collector_verified,
                "wall_start_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(self.start_wall)),
                "wall_duration_s": round(wall_duration, 4),
                "mono_duration_s": round(mono_duration, 4),
                "fee_denominator": FEE_DENOMINATOR,
                "q96_int": Q96,
            },
            "parameters": {
                "ladder_points_count": LADDER_POINTS_COUNT,
                "ladder_base_wei": self.ladder_base,
                "ladder_points_sample": ladder_points,
                "pool_a": {
                    "address": pool_a_data.get("address"),
                    "token0": pool_a_data.get("token0"),
                    "token1": pool_a_data.get("token1"),
                    "fee": pool_a_data.get("fee"),
                    "tickSpacing": pool_a_data.get("tickSpacing"),
                    "tick": pool_a_data.get("tick"),
                    "sqrtPriceX96": pool_a_data.get("sqrtPriceX96"),
                    "liquidity": pool_a_data.get("liquidity"),
                    "ticks_count": len(pool_a_data.get("ticks", {})),
                    "local_words": pool_a_data.get("local_words"),
                },
                "pool_b": {
                    "address": pool_b_data.get("address"),
                    "token0": pool_b_data.get("token0"),
                    "token1": pool_b_data.get("token1"),
                    "fee": pool_b_data.get("fee"),
                    "tickSpacing": pool_b_data.get("tickSpacing"),
                    "tick": pool_b_data.get("tick"),
                    "sqrtPriceX96": pool_b_data.get("sqrtPriceX96"),
                    "liquidity": pool_b_data.get("liquidity"),
                    "ticks_count": len(pool_b_data.get("ticks", {})),
                    "local_words": pool_b_data.get("local_words"),
                },
            },
            "metrics": ladder_metrics,
            "is_degenerate": is_degenerate,
            "degenerate_reasons": degenerate_reasons,
            "final_verdict": final_verdict,
            "assembled_conclusion": assembled_conclusion,
            "cycle_results": [asdict(r) for r in cycle_results],
        }

        if self.out_dir:
            os.makedirs(self.out_dir, exist_ok=True)
            json_path = os.path.join(self.out_dir, "t032_tickquotes_evaluation.json")
            with open(json_path, "w", encoding="utf-8") as f:
                json.dump(output_payload, f, indent=2)

            md_path = os.path.join(self.out_dir, "t032_tickquotes_evaluation.md")
            with open(md_path, "w", encoding="utf-8") as f:
                f.write(f"# T032: V3 局部 Tick-Aware 条件报价评估报告\n\n")
                f.write(f"- **裁决结果**: `{final_verdict}`\n")
                f.write(f"- **输入源**: `{input_source}` (实际输入存在: `{actual_input_found}`, 真实采集就绪: `{actual_collector_verified}`)\n")
                f.write(f"- **退化状态**: `{is_degenerate}`\n\n")
                f.write(f"## 结论陈述\n\n> {assembled_conclusion}\n\n")
                f.write(f"## 关键数值指标\n\n")
                f.write(f"- 梯级采样点数: `{LADDER_POINTS_COUNT}`\n")
                f.write(f"- 周期 0 (Token 0): 正收益 `{c0_pos}`, 非正收益 `{c0_nonpos}`, 局部截断 `{c0_partial}`, 净差值范围 `[{c0_min}, {c0_max}]`\n")
                f.write(f"- 周期 1 (Token 1): 正收益 `{c1_pos}`, 非正收益 `{c1_nonpos}`, 局部截断 `{c1_partial}`, 净差值范围 `[{c1_min}, {c1_max}]`\n")

        return output_payload


# ---------------------------------------------------------------------------
# CLI Entrypoint
# ---------------------------------------------------------------------------

def parse_args(args: Optional[Sequence[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="T032 V3 tick-aware quote evaluator")
    parser.add_argument("--input", help="Path to input tick bundle JSON")
    parser.add_argument("--out", default=DEFAULT_OUT_DIR, help="Output directory")
    parser.add_argument("--ladder-base", type=int, default=DEFAULT_LADDER_BASE_WEI, help="Base ladder wei amount")
    return parser.parse_args(args)


def main(args: Optional[Sequence[str]] = None) -> None:
    ns = parse_args(args)
    evaluator = TickQuotesEvaluator(
        input_artifact_path=ns.input,
        out_dir=ns.out,
        ladder_base=ns.ladder_base,
    )
    res = evaluator.run()
    print(json.dumps({
        "final_verdict": res["final_verdict"],
        "is_degenerate": res["is_degenerate"],
        "actual_input_found": res["provenance"]["actual_input_found"],
        "actual_collector_verified": res["provenance"]["actual_collector_verified"],
        "metrics": res["metrics"],
    }, indent=2))


if __name__ == "__main__":
    main()
