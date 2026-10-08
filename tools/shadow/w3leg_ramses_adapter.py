#!/usr/bin/env python3
"""
tools/shadow/w3leg_ramses_adapter.py -- T010W-G7 Ramses V3 Offline Quote & ABI Adapter

Core Features & Disciplines:
1. Strict Ramses V3 ABI decoding:
   - slot0 output 6 is uint24 feeProtocol (measured on-chain: 50000, i.e. 5.0% of fee),
     NOT standard Uniswap V3 uint8 (which caps at 255 and rejects/truncates 50000).
   - feeProtocol is protocol cut from swap fee, verified from source to NOT alter swap output math.
   - swap fee is sourced from fee() getter (denominator 1,000,000).
2. Triangular route topology verification and cycle direction derivation (FORWARD & REVERSE).
3. Exact integer swap math (compute_swap_step) within single tick spacing boundary.
4. Strict fail-closed boundary enforcement: crossing boundary without next tick bitmap/net
   strictly returns UNKNOWN_BOUNDARY_EXCEEDED and amount_out=None, never negative guess or fallback.
5. Deterministic verification against census authentic same-hash 3-pool states.
6. Disciplines:
   - No pre-hardcoded conclusion sentences; all verdicts assembled dynamically from variables.
   - No adjectives replacing calculation; exact numbers and diffs required.
   - Degenerate predicates self-discovered and flagged DEGENERATE (excluded from master verdict).
"""
from __future__ import annotations

import argparse
import hashlib
import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from tools.shadow.amm_math.swapmath import compute_swap_step
from tools.shadow.amm_math.tickmath import (
    MAX_TICK,
    MIN_TICK,
    get_sqrt_ratio_at_tick,
)

FEE_DENOM = 1_000_000
RAMSES_PROTOCOL_FEE_DENOM = 1_000_000


@dataclass
class RamsesDecodedSlot0:
    sqrt_price_x96: int
    tick: int
    observation_index: int
    observation_cardinality: int
    observation_cardinality_next: int
    fee_protocol: int  # uint24, 0 <= val <= 1_000_000
    unlocked: bool
    raw_hex: str


@dataclass
class RamsesPoolState:
    pool_address: str
    token0: str
    token1: str
    fee: int  # pips out of 1,000,000
    tick_spacing: int
    liquidity: int
    slot0: RamsesDecodedSlot0


@dataclass
class SingleLegSwapResult:
    leg_index: int
    pool_address: str
    token_in: str
    token_out: str
    zero_for_one: bool
    amount_in: int
    amount_out: Optional[int]
    fee_amount: Optional[int]
    sqrt_price_before: int
    sqrt_price_after: Optional[int]
    tick_before: int
    tick_boundary: int
    boundary_crossed: bool
    status: str  # COMPLETED | UNKNOWN_BOUNDARY_EXCEEDED | DEGENERATE
    rejection_reason: Optional[str] = None


@dataclass
class TriRouteQuoteResult:
    direction: str  # FORWARD | REVERSE
    start_token: str
    pool_path: List[str]
    token_path: List[str]
    input_amount: int
    final_output_amount: Optional[int]
    raw_gross: Optional[int]
    legs: List[SingleLegSwapResult]
    status: str  # COMPLETED | UNKNOWN_BOUNDARY_EXCEEDED | DEGENERATE
    rejection_reason: Optional[str] = None
    degeneracy_flag: Optional[str] = None


# ---------------------------------------------------------------------------
# ABI Encoders / Decoders
# ---------------------------------------------------------------------------

def decode_address_word(raw_hex: str) -> str:
    clean = raw_hex.lower()
    if clean.startswith("0x"):
        clean = clean[2:]
    if len(clean) != 64:
        raise ValueError(f"MALFORMED_ADDRESS_WORD_LENGTH: expected 64 hex chars, got {len(clean)}")
    high12 = clean[:24]
    if high12 != "0" * 24:
        raise ValueError(f"INVALID_ADDRESS_PADDING: high 12 bytes not zero ({high12})")
    return "0x" + clean[24:]


def encode_address_word(addr: str) -> str:
    clean = addr.lower()
    if clean.startswith("0x"):
        clean = clean[2:]
    if len(clean) != 40:
        raise ValueError(f"MALFORMED_ADDRESS_LENGTH: expected 40 hex chars, got {len(clean)}")
    return "0" * 24 + clean


def decode_signed_int24(raw_hex: str) -> int:
    clean = raw_hex.lower()
    if clean.startswith("0x"):
        clean = clean[2:]
    if len(clean) != 64:
        raise ValueError(f"MALFORMED_INT24_WORD_LENGTH: expected 64 hex chars, got {len(clean)}")
    val_256 = int(clean, 16)
    sign_bit = (val_256 >> 23) & 1
    if sign_bit == 0:
        if (val_256 >> 23) != 0:
            raise ValueError(f"INVALID_INT24_PADDING: positive int24 high bits non-zero ({hex(val_256)})")
        signed_val = val_256
    else:
        expected_high = (1 << 233) - 1
        actual_high = val_256 >> 23
        if actual_high != expected_high:
            raise ValueError(f"INVALID_INT24_PADDING: negative int24 high bits not all 1 ({hex(val_256)})")
        signed_val = val_256 - (1 << 256)
    if not (-8388608 <= signed_val <= 8388607):
        raise ValueError(f"INT24_OUT_OF_BOUNDS: {signed_val}")
    return signed_val


def encode_signed_int24(val: int) -> str:
    if not (-8388608 <= val <= 8388607):
        raise ValueError(f"INT24_OUT_OF_BOUNDS: {val}")
    if val >= 0:
        return f"{val:064x}"
    val_256 = (1 << 256) + val
    return f"{val_256:064x}"


def decode_uint(raw_hex: str, bit_width: int, min_val: int = 0, max_val: Optional[int] = None) -> int:
    clean = raw_hex.lower()
    if clean.startswith("0x"):
        clean = clean[2:]
    if len(clean) != 64:
        raise ValueError(f"MALFORMED_UINT_WORD_LENGTH: expected 64 hex chars, got {len(clean)}")
    val_256 = int(clean, 16)
    if (val_256 >> bit_width) != 0:
        raise ValueError(f"INVALID_UINT{bit_width}_PADDING: high bits non-zero ({hex(val_256)})")
    if val_256 < min_val:
        raise ValueError(f"UINT{bit_width}_UNDERFLOW: {val_256} < {min_val}")
    if max_val is not None and val_256 > max_val:
        raise ValueError(f"UINT{bit_width}_OVERFLOW: {val_256} > {max_val}")
    return val_256


def encode_uint(val: int, bit_width: int) -> str:
    if val < 0 or val >= (1 << bit_width):
        raise ValueError(f"UINT{bit_width}_OUT_OF_RANGE: {val}")
    return f"{val:064x}"


def decode_ramses_slot0(raw_hex: str) -> RamsesDecodedSlot0:
    """
    Decodes Ramses V3 slot0 response strictly from exactly 224 bytes (448 hex characters).
    Ramses Published ABI slot0 schema:
    1. sqrtPriceX96: uint160
    2. tick: int24
    3. observationIndex: uint16
    4. observationCardinality: uint16
    5. observationCardinalityNext: uint16
    6. feeProtocol: uint24 (0 <= val <= 1_000_000)
    7. unlocked: bool (0 or 1)
    """
    clean = raw_hex.lower()
    if clean.startswith("0x"):
        clean = clean[2:]
    if len(clean) != 448:
        raise ValueError(f"MALFORMED_RAMSES_SLOT0_LENGTH: expected 448 hex chars, got {len(clean)}")

    w0 = clean[0:64]
    w1 = clean[64:128]
    w2 = clean[128:192]
    w3 = clean[192:256]
    w4 = clean[256:320]
    w5 = clean[320:384]
    w6 = clean[384:448]

    sqrt_price = decode_uint(w0, 160, min_val=1)
    tick = decode_signed_int24(w1)
    if not (MIN_TICK <= tick <= MAX_TICK):
        raise ValueError(f"RAMSES_SLOT0_TICK_OUT_OF_BOUNDS: {tick}")

    obs_idx = decode_uint(w2, 16)
    obs_card = decode_uint(w3, 16, min_val=1)
    obs_card_next = decode_uint(w4, 16, min_val=1)

    # Ramses feeProtocol is uint24, denominator is 1_000_000
    fee_proto = decode_uint(w5, 24, min_val=0, max_val=RAMSES_PROTOCOL_FEE_DENOM)

    unlocked_val = int(w6, 16)
    if unlocked_val not in (0, 1):
        raise ValueError(f"RAMSES_SLOT0_INVALID_BOOL: {unlocked_val}")
    unlocked = (unlocked_val == 1)

    return RamsesDecodedSlot0(
        sqrt_price_x96=sqrt_price,
        tick=tick,
        observation_index=obs_idx,
        observation_cardinality=obs_card,
        observation_cardinality_next=obs_card_next,
        fee_protocol=fee_proto,
        unlocked=unlocked,
        raw_hex="0x" + clean,
    )


def encode_ramses_slot0(slot0: RamsesDecodedSlot0) -> str:
    """Canonical re-encoding of Ramses slot0 to 224-byte hex string (with 0x)."""
    parts = [
        encode_uint(slot0.sqrt_price_x96, 160),
        encode_signed_int24(slot0.tick),
        encode_uint(slot0.observation_index, 16),
        encode_uint(slot0.observation_cardinality, 16),
        encode_uint(slot0.observation_cardinality_next, 16),
        encode_uint(slot0.fee_protocol, 24),
        encode_uint(1 if slot0.unlocked else 0, 8),
    ]
    return "0x" + "".join(parts)


def decode_standard_v3_slot0_fail_on_ramses(raw_hex: str) -> Dict[str, Any]:
    """
    Standard Uniswap V3 slot0 decoder (feeProtocol uint8).
    Strictly verifies that Ramses feeProtocol (e.g. 50000) exceeds uint8 limit (255)
    and must be rejected by standard V3 decoders.
    """
    clean = raw_hex.lower()
    if clean.startswith("0x"):
        clean = clean[2:]
    if len(clean) != 448:
        raise ValueError(f"MALFORMED_STD_SLOT0_LENGTH: expected 448, got {len(clean)}")
    w5 = clean[320:384]
    val_w5 = int(w5, 16)
    if (val_w5 >> 8) != 0 or val_w5 > 255:
        raise ValueError(f"REJECT_NONSTANDARD_FORK_FEE_PROTOCOL: feeProtocol={val_w5} exceeds uint8 limit 255")
    return {"feeProtocol": val_w5}


# ---------------------------------------------------------------------------
# Route Topology & Swap Simulation
# ---------------------------------------------------------------------------

def derive_tri_route(
    pools: List[RamsesPoolState],
    start_token: str,
    direction: str,  # FORWARD or REVERSE
) -> Tuple[List[RamsesPoolState], List[str]]:
    """
    Derives the exact 3-pool order and token path starting and ending at start_token.
    Direction FORWARD chooses the first connected pool by address sorting;
    Direction REVERSE chooses the alternate connected pool first.
    Rejects broken or disconnected topologies with ValueError.
    """
    start = start_token.lower()
    pool_map = {p.pool_address.lower(): p for p in pools}
    if len(pool_map) != 3:
        raise ValueError(f"TOPOLOGY_ERROR: expected exactly 3 unique pools, got {len(pool_map)}")

    connected_start = [p for p in pools if p.token0.lower() == start or p.token1.lower() == start]
    if len(connected_start) != 2:
        raise ValueError(
            f"TOPOLOGY_ERROR: start token {start} must connect to exactly 2 pools in a triangle, got {len(connected_start)}"
        )

    connected_start = sorted(connected_start, key=lambda x: x.pool_address.lower())

    if direction == "FORWARD":
        first_pool = connected_start[0]
    elif direction == "REVERSE":
        first_pool = connected_start[1]
    else:
        raise ValueError(f"INVALID_DIRECTION: {direction}")

    first_next_token = (
        first_pool.token1 if first_pool.token0.lower() == start else first_pool.token0
    )

    remaining_pools = [p for p in pools if p.pool_address.lower() != first_pool.pool_address.lower()]
    second_candidates = [
        p for p in remaining_pools
        if (p.token0.lower() == first_next_token.lower() or p.token1.lower() == first_next_token.lower())
        and p.token0.lower() != start and p.token1.lower() != start
    ]
    if len(second_candidates) != 1:
        raise ValueError(f"TOPOLOGY_ERROR: failed to find unique intermediate second pool from {first_next_token}")

    second_pool = second_candidates[0]
    second_next_token = (
        second_pool.token1 if second_pool.token0.lower() == first_next_token.lower() else second_pool.token0
    )

    third_candidates = [
        p for p in remaining_pools
        if p.pool_address.lower() != second_pool.pool_address.lower()
    ]
    if len(third_candidates) != 1:
        raise ValueError("TOPOLOGY_ERROR: missing third pool")

    third_pool = third_candidates[0]
    third_tokens = {third_pool.token0.lower(), third_pool.token1.lower()}
    if third_tokens != {second_next_token.lower(), start}:
        raise ValueError(
            f"TOPOLOGY_DISCONNECTED: third pool {third_pool.pool_address} tokens {third_tokens} do not connect {second_next_token} to {start}"
        )

    ordered_pools = [first_pool, second_pool, third_pool]
    token_path = [start, first_next_token.lower(), second_next_token.lower(), start]
    return ordered_pools, token_path


def simulate_single_leg(
    pool: RamsesPoolState,
    token_in: str,
    amount_in: int,
    leg_index: int,
) -> SingleLegSwapResult:
    """
    Simulates a single leg swap within single tick spacing boundary.
    Any boundary crossing returns boundary_crossed=True, status=UNKNOWN_BOUNDARY_EXCEEDED,
    and amount_out=None.
    """
    t_in = token_in.lower()
    if t_in == pool.token0.lower():
        zero_for_one = True
        token_out = pool.token1.lower()
    elif t_in == pool.token1.lower():
        zero_for_one = False
        token_out = pool.token0.lower()
    else:
        raise ValueError(f"LEG_{leg_index}_TOKEN_MISMATCH: {token_in} not in pool {pool.pool_address}")

    tick = pool.slot0.tick
    spacing = pool.tick_spacing
    liquidity = pool.liquidity
    fee_pips = pool.fee
    current_sqrt = pool.slot0.sqrt_price_x96

    tick_lower = (tick // spacing) * spacing
    tick_upper = tick_lower + spacing

    if zero_for_one:
        target_sqrt = get_sqrt_ratio_at_tick(tick_lower)
        boundary_tick = tick_lower
    else:
        target_sqrt = get_sqrt_ratio_at_tick(tick_upper)
        boundary_tick = tick_upper

    if liquidity == 0 or current_sqrt <= 0 or not pool.slot0.unlocked:
        return SingleLegSwapResult(
            leg_index=leg_index,
            pool_address=pool.pool_address,
            token_in=t_in,
            token_out=token_out,
            zero_for_one=zero_for_one,
            amount_in=amount_in,
            amount_out=None,
            fee_amount=None,
            sqrt_price_before=current_sqrt,
            sqrt_price_after=None,
            tick_before=tick,
            tick_boundary=boundary_tick,
            boundary_crossed=False,
            status="DEGENERATE",
            rejection_reason="POOL_DEGENERATE_STATE",
        )

    next_sqrt, in_used, out_amt, fee_amt = compute_swap_step(
        current_sqrt, target_sqrt, liquidity, amount_in, fee_pips, zero_for_one=zero_for_one
    )
    crossed = (in_used < amount_in) or (next_sqrt == target_sqrt)

    if crossed:
        return SingleLegSwapResult(
            leg_index=leg_index,
            pool_address=pool.pool_address,
            token_in=t_in,
            token_out=token_out,
            zero_for_one=zero_for_one,
            amount_in=amount_in,
            amount_out=None,
            fee_amount=fee_amt,
            sqrt_price_before=current_sqrt,
            sqrt_price_after=next_sqrt,
            tick_before=tick,
            tick_boundary=boundary_tick,
            boundary_crossed=True,
            status="UNKNOWN_BOUNDARY_EXCEEDED",
            rejection_reason=f"LEG_{leg_index}_BOUNDARY_EXCEEDED: pool={pool.pool_address}, tick={tick}, bound={boundary_tick}",
        )

    return SingleLegSwapResult(
        leg_index=leg_index,
        pool_address=pool.pool_address,
        token_in=t_in,
        token_out=token_out,
        zero_for_one=zero_for_one,
        amount_in=amount_in,
        amount_out=out_amt,
        fee_amount=fee_amt,
        sqrt_price_before=current_sqrt,
        sqrt_price_after=next_sqrt,
        tick_before=tick,
        tick_boundary=boundary_tick,
        boundary_crossed=False,
        status="COMPLETED",
        rejection_reason=None,
    )


def quote_tri_route(
    pools: List[RamsesPoolState],
    start_token: str,
    direction: str,
    input_amount: int,
) -> TriRouteQuoteResult:
    """
    Executes a 3-leg triangular cycle quote.
    Propagates UNKNOWN_BOUNDARY_EXCEEDED and amount_out=None if any leg crosses single interval.
    Calculates exact integer gross profit delta (final_output - input_amount) if completed.
    """
    if input_amount <= 0:
        return TriRouteQuoteResult(
            direction=direction,
            start_token=start_token.lower(),
            pool_path=[],
            token_path=[],
            input_amount=input_amount,
            final_output_amount=None,
            raw_gross=None,
            legs=[],
            status="DEGENERATE",
            rejection_reason="ZERO_OR_NEGATIVE_INPUT",
            degeneracy_flag="DEGENERATE_INPUT_SIZE",
        )

    ordered_pools, token_path = derive_tri_route(pools, start_token, direction)
    pool_path = [p.pool_address.lower() for p in ordered_pools]

    cur_amount = input_amount
    legs_results: List[SingleLegSwapResult] = []

    for i in range(3):
        p = ordered_pools[i]
        t_in = token_path[i]
        t_expected_out = token_path[i + 1]

        leg_res = simulate_single_leg(p, t_in, cur_amount, leg_index=i + 1)
        legs_results.append(leg_res)

        if leg_res.status != "COMPLETED":
            return TriRouteQuoteResult(
                direction=direction,
                start_token=start_token.lower(),
                pool_path=pool_path,
                token_path=token_path,
                input_amount=input_amount,
                final_output_amount=None,
                raw_gross=None,
                legs=legs_results,
                status=leg_res.status,
                rejection_reason=leg_res.rejection_reason,
                degeneracy_flag="DEGENERATE" if leg_res.status == "DEGENERATE" else None,
            )

        cur_amount = leg_res.amount_out

    final_output = cur_amount
    raw_gross = final_output - input_amount

    return TriRouteQuoteResult(
        direction=direction,
        start_token=start_token.lower(),
        pool_path=pool_path,
        token_path=token_path,
        input_amount=input_amount,
        final_output_amount=final_output,
        raw_gross=raw_gross,
        legs=legs_results,
        status="COMPLETED",
        rejection_reason=None,
        degeneracy_flag=None,
    )


# ---------------------------------------------------------------------------
# State Loader from Census JSON
# ---------------------------------------------------------------------------

def load_ramses_pools_from_state_json(state_json_path: Path) -> List[RamsesPoolState]:
    """
    Loads and decodes 3 Ramses pools from authentic RPC responses in state JSON.
    """
    data = json.loads(state_json_path.read_text())
    requests = data.get("requests", [])

    by_pool: Dict[str, Dict[str, str]] = {}
    for req in requests:
        lbl = req.get("label", "")
        res = req.get("response", {}).get("result")
        if ":" in lbl and isinstance(res, str):
            gname, paddr = lbl.split(":", 1)
            paddr = paddr.lower()
            if paddr not in by_pool:
                by_pool[paddr] = {}
            by_pool[paddr][gname] = res

    pools: List[RamsesPoolState] = []
    for paddr, getters in sorted(by_pool.items()):
        if "slot0" not in getters or "liquidity" not in getters:
            continue
        slot0 = decode_ramses_slot0(getters["slot0"])
        liq = decode_uint(getters["liquidity"], 128)
        fee = decode_uint(getters["fee"], 24, min_val=1, max_val=999_999)
        ts = decode_signed_int24(getters["tickSpacing"])
        t0 = decode_address_word(getters["token0"])
        t1 = decode_address_word(getters["token1"])

        pools.append(RamsesPoolState(
            pool_address=paddr,
            token0=t0,
            token1=t1,
            fee=fee,
            tick_spacing=ts,
            liquidity=liq,
            slot0=slot0,
        ))

    return pools


def assemble_verdict_string(
    status: str,
    total: int,
    successful: int,
    profitable: int,
    unprofitable: int,
    neutral: int,
    unknown_boundary: int,
    degenerate: int,
) -> str:
    """
    Strict assembly of master verdict string without hardcoding.
    """
    return (
        f"STATUS={status}; TOTAL_SIZES={total}; SUCCESSFUL_WITHIN_BOUND={successful}; "
        f"PROFITABLE={profitable}; UNPROFITABLE={unprofitable}; NEUTRAL={neutral}; "
        f"UNKNOWN_BOUNDARY={unknown_boundary}; DEGENERATE={degenerate}"
    )
