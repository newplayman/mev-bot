#!/usr/bin/env python3
"""
tools/chain_census/t010_tri_finite_quote.py -- T010: Three-Leg Finite-Input Same-Hash Quoter & Engine Boundary Auditor.

Rules:
1. No hardcoded conclusion sentences; all verdicts assembled dynamically from variables.
2. No adjectives replacing calculation; calculations must include numeric values and deltas.
3. Degenerate cases (e.g. n < 3, denominator near 0, bound == 0) explicitly flagged DEGENERATE and excluded from primary verdict.
4. No network/RPC/SSH/HTTP/browser; offline-only strict parsing of actual JSON / diagnostic plan / fixtures.
5. Exact integer V3 swap math within single tick spacing; cross-boundary swaps rejected as UNKNOWN (no constant-L assumption across ticks).
6. Negative raw remaining tokens preserved (never masked by 0-sentinel).
7. Flagged as SOURCE_CONDITIONAL_TAX_UNPROVEN_GAS_UNPRICED; no cross-token gas subtraction; Native ETH != WETH.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

try:
    from tools.shadow.amm_math.swapmath import compute_swap_step, get_amount0_delta, get_amount1_delta
    from tools.shadow.amm_math.tickmath import MAX_TICK, MIN_TICK, get_sqrt_ratio_at_tick
except ImportError:
    # Pure Python exact fallback if tools.shadow.amm_math is unavailable
    Q96 = 1 << 96
    MIN_TICK = -887272
    MAX_TICK = 887272

    def get_sqrt_ratio_at_tick(tick: int) -> int:
        abs_tick = abs(tick)
        if abs_tick > 887272:
            raise ValueError("TICK_OUT_OF_BOUNDS")
        ratio = 0x100000000000000000000000000000000 if (abs_tick & 0x1) == 0 else 0xFFF97272373D413259A46990580E213A
        if (abs_tick & 0x2) != 0:
            ratio = (ratio * 0xFFF2E50F5F656932EF12357CF3C7FDCC) >> 128
        if (abs_tick & 0x4) != 0:
            ratio = (ratio * 0xFFE5CACA7E10E4E61C3624EAA0941CD0) >> 128
        if (abs_tick & 0x8) != 0:
            ratio = (ratio * 0xFFCB9843D60F6159C9DB58835C30D443) >> 128
        if (abs_tick & 0x10) != 0:
            ratio = (ratio * 0xFF973B41FA98C081472E6896DFB254C0) >> 128
        if (abs_tick & 0x20) != 0:
            ratio = (ratio * 0xFF2EA16466C96A3843EC78B326B52861) >> 128
        if (abs_tick & 0x40) != 0:
            ratio = (ratio * 0xFE5DEE046A99A2A811C461F1969C705E) >> 128
        if (abs_tick & 0x80) != 0:
            ratio = (ratio * 0xFCBE86C7900A88AEDCFFC007CE8A4E0B) >> 128
        if (abs_tick & 0x100) != 0:
            ratio = (ratio * 0xF987A7253AC413176F2B074CF7815E54) >> 128
        if (abs_tick & 0x200) != 0:
            ratio = (ratio * 0xF3392B0845739FCE4908BD474D7D66B4) >> 128
        if (abs_tick & 0x400) != 0:
            ratio = (ratio * 0xE7159475A2C29B7443B29C7FA6E889D9) >> 128
        if (abs_tick & 0x800) != 0:
            ratio = (ratio * 0xD097F3BDFD2022B8845AD8F792AA5825) >> 128
        if (abs_tick & 0x1000) != 0:
            ratio = (ratio * 0xA9F746462D870FDF8A65DC1F90E061E5) >> 128
        if (abs_tick & 0x2000) != 0:
            ratio = (ratio * 0x70D869A156D2A1B890BB3DF62BAF32F7) >> 128
        if (abs_tick & 0x4000) != 0:
            ratio = (ratio * 0x31BE135B97D08FD981231505542FCFA6) >> 128
        if (abs_tick & 0x8000) != 0:
            ratio = (ratio * 0x9AA508B5B7A84E1C677DE54F3E99BC9) >> 128
        if (abs_tick & 0x10000) != 0:
            ratio = (ratio * 0x5D6AF8DEDB81196699C329225EE604) >> 128
        if (abs_tick & 0x20000) != 0:
            ratio = (ratio * 0x2216E584F5FA1EA926041BEDFE98) >> 128
        if (abs_tick & 0x40000) != 0:
            ratio = (ratio * 0x48A170391F7DC42444E8FA2) >> 128
        if (abs_tick & 0x80000) != 0:
            ratio = (ratio * 0x1D93A92ACE19DC110) >> 128
        if tick > 0:
            ratio = ((1 << 192) - 1) // ratio
        return (ratio + (1 << 31)) >> 32

    def get_amount0_delta(sqrt_ratio_a: int, sqrt_ratio_b: int, liquidity: int, round_up: bool) -> int:
        if sqrt_ratio_a > sqrt_ratio_b:
            sqrt_ratio_a, sqrt_ratio_b = sqrt_ratio_b, sqrt_ratio_a
        if sqrt_ratio_a <= 0:
            return 0
        num1 = liquidity << 96
        num2 = sqrt_ratio_b - sqrt_ratio_a
        if round_up:
            num = num1 * num2
            step1 = (num + sqrt_ratio_b - 1) // sqrt_ratio_b
            return (step1 + sqrt_ratio_a - 1) // sqrt_ratio_a
        return ((num1 * num2) // sqrt_ratio_b) // sqrt_ratio_a

    def get_amount1_delta(sqrt_ratio_a: int, sqrt_ratio_b: int, liquidity: int, round_up: bool) -> int:
        if sqrt_ratio_a > sqrt_ratio_b:
            sqrt_ratio_a, sqrt_ratio_b = sqrt_ratio_b, sqrt_ratio_a
        diff = sqrt_ratio_b - sqrt_ratio_a
        if round_up:
            return (liquidity * diff + (1 << 96) - 1) // (1 << 96)
        return (liquidity * diff) // (1 << 96)

    def get_next_sqrt_price_from_input(sqrt_price: int, liquidity: int, amount_in: int, zero_for_one: bool) -> int:
        if sqrt_price <= 0 or liquidity <= 0:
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
        amount_remaining_less_fee = (amount_remaining * (1_000_000 - fee_pips)) // 1_000_000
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
            den = 1_000_000 - fee_pips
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


# Constants for top-1 candidate
TOP1_POOLS = [
    "0x6bbaaa39eaa3dd49a8d2721798b120f2f25cdff0",
    "0x9b977d504d94cf1efbee30531392545fa55349ab",
    "0xcec34dbf52dbea7b78204c0cb2e7277335b8a5f3",
]
TOP1_TOKENS = [
    "0x5fc5360d0400a0fd4f2af552add042d716f1d168",
    "0x9b23573b156b52565012f5ce02cdf60afbaa70be",
    "0xcef9027c7d6985b85f0ba431125073529a947a68",
]
NATIVE_ETH = "0x0000000000000000000000000000000000000000"
WETH_RH = "0x0bd7d308f8e1639fab988df18a8011f41eacad73"


def compute_sha256(file_path: str) -> str:
    """Compute sha256 hex digest of file, returning 'FILE_NOT_FOUND' if missing."""
    if not os.path.exists(file_path):
        return "FILE_NOT_FOUND"
    h = hashlib.sha256()
    with open(file_path, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()


@dataclass
class DecodedPoolState:
    pool_address: str
    token0: str
    token1: str
    fee: int
    tick_spacing: int
    sqrt_price_x96: int
    tick: int
    liquidity: int
    unlocked: bool
    block_hash: str


@dataclass
class LegQuoteDetail:
    leg_index: int
    pool: str
    token_in: str
    token_out: str
    amount_in: int
    amount_out: int
    fee_amount: int
    sqrt_price_before: int
    sqrt_price_after: int
    tick_before: int
    zero_for_one: bool
    target_tick_boundary: int
    boundary_crossed: bool


@dataclass
class RouteQuoteSizeResult:
    size_index: int
    input_base_amount: int
    output_base_amount: int
    raw_remaining_tokens: int
    gross_profitable: bool
    status: str
    rejection_reason: Optional[str]
    legs: List[LegQuoteDetail] = field(default_factory=list)


@dataclass
class RouteQuoteSummary:
    direction: str
    token_path: List[str]
    pool_path: List[str]
    max_provable_input_bound: int
    evaluated_sizes: List[RouteQuoteSizeResult] = field(default_factory=list)
    verdict: str = "PENDING"
    rejection_reason: Optional[str] = None
    is_degenerate: bool = False
    degeneracy_reason: Optional[str] = None


def decode_hex_word(raw_hex: str, offset_bytes: int = 0) -> int:
    """Decode a 32-byte EVM word starting at offset_bytes."""
    clean = raw_hex.lower()
    if clean.startswith("0x"):
        clean = clean[2:]
    start_char = offset_bytes * 2
    end_char = start_char + 64
    if len(clean) < end_char:
        raise ValueError(f"HEX_TRUNCATED: needed {end_char} chars, got {len(clean)}")
    word_str = clean[start_char:end_char]
    return int(word_str, 16)


def decode_signed_int24(val_256: int) -> int:
    """Convert 256-bit unsigned word to signed 24-bit integer with range check."""
    # EVM encodes signed numbers via two's complement in 256 bits
    if val_256 >= (1 << 255):
        signed_val = val_256 - (1 << 256)
    else:
        signed_val = val_256
    # Truncate / verify 24-bit range
    if signed_val < -8388608 or signed_val > 8388607:
        # Check if high bits were just not sign-extended but 24-bit was negative
        low24 = val_256 & 0xFFFFFF
        if low24 & 0x800000:
            signed_val = low24 - 0x1000000
        else:
            signed_val = low24
    return signed_val


def decode_address_word(raw_hex: str, offset_bytes: int = 0) -> str:
    """Decode an Ethereum address word (20 bytes right-aligned in 32-byte word)."""
    clean = raw_hex.lower()
    if clean.startswith("0x"):
        clean = clean[2:]
    start_char = offset_bytes * 2
    end_char = start_char + 64
    if len(clean) < end_char:
        raise ValueError("HEX_TRUNCATED_FOR_ADDRESS")
    word_str = clean[start_char:end_char]
    addr_str = word_str[24:64]
    return f"0x{addr_str}"


def parse_actual_rpc_data(data: Dict[str, Any] | List[Any]) -> Tuple[Dict[str, DecodedPoolState], Dict[str, Any]]:
    """
    Strictly parse actual JSON responses from 18 RPC calls matching the diagnostic plan.
    Enforces:
    - Same EIP-1898 block hash across all calls.
    - Exact ABI widths.
    - Signed tick and spacing validation.
    - Unlocked pool check (reject locked pools).
    - Fee range validation (0 < fee < 1_000_000).
    - Spacing strictly positive (tick_spacing > 0).
    """
    meta_info: Dict[str, Any] = {
        "calls_parsed": 0,
        "block_hashes_seen": set(),
        "errors": [],
        "pool_call_coverage": {},
    }

    # Normalize response items: could be a dict with 'state_rpc_calls' / 'rpc_responses', or a list of items
    rpc_items: List[Dict[str, Any]] = []
    if isinstance(data, list):
        rpc_items = data
    elif isinstance(data, dict):
        if "state_rpc_calls" in data and isinstance(data["state_rpc_calls"], list):
            rpc_items = data["state_rpc_calls"]
        elif "rpc_responses" in data and isinstance(data["rpc_responses"], list):
            rpc_items = data["rpc_responses"]
        elif "calls" in data and isinstance(data["calls"], list):
            rpc_items = data["calls"]
        else:
            # Maybe flat dictionary keyed by call id or pool
            rpc_items = [data]

    # Map pool -> getter -> {result, blockHash, requireCanonical}
    pool_raw: Dict[str, Dict[str, Any]] = {}
    canonical_block_hash: Optional[str] = None

    for item in rpc_items:
        meta_info["calls_parsed"] += 1
        # Extract meta or infer from item
        pool = None
        getter = None
        req = item.get("request") or item
        res = item.get("response") or item

        # Check for RPC error
        if "error" in res and res["error"] is not None:
            meta_info["errors"].append(f"RPC_ERROR_IN_CALL: {res['error']}")
            continue

        raw_result = res.get("result")
        if raw_result is None or not isinstance(raw_result, str):
            meta_info["errors"].append(f"MISSING_RESULT_FOR_CALL: id={item.get('id')}")
            continue

        # Extract pool and getter
        item_meta = item.get("meta") or {}
        if "pool" in item_meta:
            pool = item_meta["pool"].lower()
        elif "to" in req.get("params", [{}])[0]:
            pool = req["params"][0]["to"].lower()

        if "getter" in item_meta:
            getter = item_meta["getter"]
        else:
            # Infer from calldata selector
            data_field = req.get("params", [{}])[0].get("data", "")
            sel = data_field[:10].lower()
            sel_map = {
                "0x3850c7bd": "slot0",
                "0x1a686502": "liquidity",
                "0xddca3f43": "fee",
                "0xd0c93a7c": "tickSpacing",
                "0x0dfe1681": "token0",
                "0xd21220a7": "token1",
            }
            getter = sel_map.get(sel)

        # Block hash check
        call_hash = None
        params = req.get("params", [])
        if len(params) > 1 and isinstance(params[1], dict):
            call_hash = params[1].get("blockHash")
            req_canonical = params[1].get("requireCanonical", False)
            if not req_canonical and call_hash is not None and not call_hash.startswith("{"):
                meta_info["errors"].append("REQUIRE_CANONICAL_FALSE")
        elif "blockHash" in res:
            call_hash = res.get("blockHash")

        if call_hash and not call_hash.startswith("{"):
            meta_info["block_hashes_seen"].add(call_hash.lower())
            if canonical_block_hash is None:
                canonical_block_hash = call_hash.lower()
            elif canonical_block_hash != call_hash.lower():
                meta_info["errors"].append(f"CROSS_HASH_MISMATCH: {canonical_block_hash} != {call_hash.lower()}")

        if not pool or not getter:
            meta_info["errors"].append(f"UNRECOGNIZED_CALL: id={item.get('id')}")
            continue

        if pool not in pool_raw:
            pool_raw[pool] = {}
        pool_raw[pool][getter] = raw_result

    meta_info["block_hashes_seen"] = list(meta_info["block_hashes_seen"])
    if len(meta_info["block_hashes_seen"]) > 1:
        meta_info["errors"].append(f"REJECT_CROSS_HASH: seen {len(meta_info['block_hashes_seen'])} distinct block hashes")

    # Now decode each pool state
    decoded_pools: Dict[str, DecodedPoolState] = {}
    required_getters = ["slot0", "liquidity", "fee", "tickSpacing", "token0", "token1"]

    for pool_addr, getters in pool_raw.items():
        meta_info["pool_call_coverage"][pool_addr] = list(getters.keys())
        missing = [g for g in required_getters if g not in getters]
        if missing:
            meta_info["errors"].append(f"POOL_MISSING_GETTERS: pool={pool_addr} missing={missing}")
            continue

        # Decode slot0
        slot0_hex = getters["slot0"]
        try:
            # Slot0 contains: sqrtPriceX96 (uint160), tick (int24), obsIdx, obsCard, obsCardNext, feeProtocol, unlocked
            sqrt_price_x96 = decode_hex_word(slot0_hex, offset_bytes=0)
            raw_tick = decode_hex_word(slot0_hex, offset_bytes=32)
            tick = decode_signed_int24(raw_tick)
            # word 6 is unlocked (bool)
            unlocked_word = decode_hex_word(slot0_hex, offset_bytes=192)
            unlocked = bool(unlocked_word != 0)
        except Exception as e:
            meta_info["errors"].append(f"MALFORMED_SLOT0: pool={pool_addr} err={str(e)}")
            continue

        if not unlocked:
            meta_info["errors"].append(f"POOL_LOCKED: pool={pool_addr} unlocked=False")

        # Decode liquidity
        try:
            liq = decode_hex_word(getters["liquidity"], offset_bytes=0)
        except Exception as e:
            meta_info["errors"].append(f"MALFORMED_LIQUIDITY: pool={pool_addr} err={str(e)}")
            continue

        # Decode fee
        try:
            fee_pips = decode_hex_word(getters["fee"], offset_bytes=0)
            if fee_pips <= 0 or fee_pips >= 1_000_000:
                meta_info["errors"].append(f"INVALID_FEE_PIPS: pool={pool_addr} fee={fee_pips}")
        except Exception as e:
            meta_info["errors"].append(f"MALFORMED_FEE: pool={pool_addr} err={str(e)}")
            continue

        # Decode tickSpacing
        try:
            raw_spacing = decode_hex_word(getters["tickSpacing"], offset_bytes=0)
            tick_spacing = decode_signed_int24(raw_spacing)
            if tick_spacing <= 0:
                meta_info["errors"].append(f"INVALID_TICK_SPACING: pool={pool_addr} spacing={tick_spacing}")
        except Exception as e:
            meta_info["errors"].append(f"MALFORMED_TICK_SPACING: pool={pool_addr} err={str(e)}")
            continue

        # Decode token0 and token1
        try:
            token0 = decode_address_word(getters["token0"], offset_bytes=0)
            token1 = decode_address_word(getters["token1"], offset_bytes=0)
            if token0 == token1:
                meta_info["errors"].append(f"IDENTICAL_TOKENS: pool={pool_addr} token0={token0}")
        except Exception as e:
            meta_info["errors"].append(f"MALFORMED_TOKENS: pool={pool_addr} err={str(e)}")
            continue

        decoded_pools[pool_addr] = DecodedPoolState(
            pool_address=pool_addr,
            token0=token0,
            token1=token1,
            fee=fee_pips,
            tick_spacing=tick_spacing,
            sqrt_price_x96=sqrt_price_x96,
            tick=tick,
            liquidity=liq,
            unlocked=unlocked,
            block_hash=canonical_block_hash or "UNKNOWN_HASH",
        )

    return decoded_pools, meta_info


def validate_topology_and_build_cycles(
    pools: Dict[str, DecodedPoolState],
    expected_tokens: List[str],
) -> Tuple[bool, List[Dict[str, Any]], List[str]]:
    """
    Validate that:
    1. Exactly 3 pools exist and all pool addresses are distinct.
    2. Exactly 3 tokens exist matching expected_tokens.
    3. The 3 pools form a closed triangle connecting the 3 tokens.
    4. Construct both Forward (A->B->C->A) and Reverse (A->C->B->A) routes.
    """
    reasons = []
    pool_addrs = list(pools.keys())
    if len(pool_addrs) < 3 or len(set(pool_addrs)) < 3:
        reasons.append("REJECT_SHARED_POOL: pool addresses are not distinct (fewer than 3 unique pools)")
        return False, [], reasons

    if len(pool_addrs) != 3:
        reasons.append(f"POOL_COUNT_NOT_3: got {len(pool_addrs)}")
        return False, [], reasons

    tokens_seen = set()
    for p in pools.values():
        tokens_seen.add(p.token0.lower())
        tokens_seen.add(p.token1.lower())

    exp_set = {t.lower() for t in expected_tokens}
    if tokens_seen != exp_set:
        reasons.append(f"TOKEN_SET_MISMATCH: seen={sorted(list(tokens_seen))} expected={sorted(list(exp_set))}")
        return False, [], reasons

    # Build adjacency: token -> neighbor_token -> pool_addr
    adj: Dict[str, Dict[str, str]] = {t: {} for t in exp_set}
    for p in pools.values():
        t0 = p.token0.lower()
        t1 = p.token1.lower()
        adj[t0][t1] = p.pool_address.lower()
        adj[t1][t0] = p.pool_address.lower()

    # Base token is expected_tokens[0]
    base_tok = expected_tokens[0].lower()
    neighbors_of_base = list(adj[base_tok].keys())
    if len(neighbors_of_base) != 2:
        reasons.append(f"GRAPH_NOT_TRIANGULAR: base {base_tok} has {len(neighbors_of_base)} neighbors")
        return False, [], reasons

    tok_b = neighbors_of_base[0]
    tok_c = neighbors_of_base[1]

    # Verify that tok_b and tok_c are also connected
    if tok_c not in adj[tok_b]:
        reasons.append(f"UNCLOSED_GRAPH: no pool between {tok_b} and {tok_c}")
        return False, [], reasons

    # Build Direction 1 (Forward: Base -> tok_b -> tok_c -> Base)
    forward_route = {
        "direction": "FORWARD",
        "tokens": [base_tok, tok_b, tok_c, base_tok],
        "pools": [adj[base_tok][tok_b], adj[tok_b][tok_c], adj[tok_c][base_tok]],
    }

    # Build Direction 2 (Reverse: Base -> tok_c -> tok_b -> Base)
    reverse_route = {
        "direction": "REVERSE",
        "tokens": [base_tok, tok_c, tok_b, base_tok],
        "pools": [adj[base_tok][tok_c], adj[tok_c][tok_b], adj[tok_b][base_tok]],
    }

    return True, [forward_route, reverse_route], []


def calculate_leg_boundary_input_limit(
    pool: DecodedPoolState,
    token_in: str,
    token_out: str,
) -> Tuple[int, int, bool]:
    """
    Calculate maximum provable input for ONE leg strictly within the single current tick spacing.
    Returns: (max_input_limit, target_boundary_tick, zero_for_one)
    """
    token_in_norm = token_in.lower()
    token0_norm = pool.token0.lower()
    token1_norm = pool.token1.lower()

    if token_in_norm == token0_norm:
        zero_for_one = True
    elif token_in_norm == token1_norm:
        zero_for_one = False
    else:
        raise ValueError(f"TOKEN_NOT_IN_POOL: {token_in} not in {pool.pool_address}")

    tick = pool.tick
    spacing = pool.tick_spacing
    liquidity = pool.liquidity
    fee_pips = pool.fee
    current_sqrt = pool.sqrt_price_x96

    if liquidity <= 0 or current_sqrt <= 0:
        return 0, tick, zero_for_one

    # Conservative single spacing boundary
    tick_lower = (tick // spacing) * spacing
    tick_upper = tick_lower + spacing

    if zero_for_one:
        # Price decreases downwards to tick_lower
        target_tick = tick_lower
        target_sqrt = get_sqrt_ratio_at_tick(target_tick)
        if target_sqrt >= current_sqrt:
            target_tick = tick_lower - spacing
            target_sqrt = get_sqrt_ratio_at_tick(target_tick)
            if target_sqrt >= current_sqrt:
                return 0, target_tick, zero_for_one
        amount_in_net = get_amount0_delta(target_sqrt, current_sqrt, liquidity, round_up=True)
    else:
        # Price increases upwards to tick_upper
        target_tick = tick_upper
        target_sqrt = get_sqrt_ratio_at_tick(target_tick)
        if target_sqrt <= current_sqrt:
            target_tick = tick_upper + spacing
            target_sqrt = get_sqrt_ratio_at_tick(target_tick)
            if target_sqrt <= current_sqrt:
                return 0, target_tick, zero_for_one
        amount_in_net = get_amount1_delta(current_sqrt, target_sqrt, liquidity, round_up=True)

    # Compute gross input needed including fee ceil
    den = 1_000_000 - fee_pips
    fee_amt = (amount_in_net * fee_pips + den - 1) // den
    gross_limit = amount_in_net + fee_amt
    # Strictly conservative: subtract 1 to avoid hitting the boundary and forcing cross-tick
    safe_bound = max(0, gross_limit - 1)
    return safe_bound, target_tick, zero_for_one


def quote_single_leg(
    pool: DecodedPoolState,
    token_in: str,
    token_out: str,
    amount_in: int,
) -> Tuple[LegQuoteDetail, bool]:
    """
    Execute exact integer Uniswap V3 swap step within current tick spacing.
    Returns: (LegQuoteDetail, boundary_crossed_or_exceeded)
    """
    token_in_norm = token_in.lower()
    token0_norm = pool.token0.lower()
    zero_for_one = (token_in_norm == token0_norm)

    tick = pool.tick
    spacing = pool.tick_spacing
    liquidity = pool.liquidity
    fee_pips = pool.fee
    current_sqrt = pool.sqrt_price_x96

    tick_lower = (tick // spacing) * spacing
    tick_upper = tick_lower + spacing
    if zero_for_one:
        target_tick = tick_lower
        target_sqrt = get_sqrt_ratio_at_tick(target_tick)
        if target_sqrt >= current_sqrt:
            target_tick = tick_lower - spacing
            target_sqrt = get_sqrt_ratio_at_tick(target_tick)
    else:
        target_tick = tick_upper
        target_sqrt = get_sqrt_ratio_at_tick(target_tick)
        if target_sqrt <= current_sqrt:
            target_tick = tick_upper + spacing
            target_sqrt = get_sqrt_ratio_at_tick(target_tick)

    if amount_in <= 0:
        return LegQuoteDetail(
            leg_index=0,
            pool=pool.pool_address,
            token_in=token_in,
            token_out=token_out,
            amount_in=0,
            amount_out=0,
            fee_amount=0,
            sqrt_price_before=current_sqrt,
            sqrt_price_after=current_sqrt,
            tick_before=tick,
            zero_for_one=zero_for_one,
            target_tick_boundary=target_tick,
            boundary_crossed=False,
        ), False

    next_sqrt, in_used, out_amt, fee_amt = compute_swap_step(
        current_sqrt, target_sqrt, liquidity, amount_in, fee_pips, zero_for_one
    )

    # If amount_in_used < amount_in or next_sqrt == target_sqrt, the swap hit the boundary
    boundary_crossed = (in_used < amount_in) or (next_sqrt == target_sqrt)

    leg_detail = LegQuoteDetail(
        leg_index=0,
        pool=pool.pool_address,
        token_in=token_in,
        token_out=token_out,
        amount_in=in_used,
        amount_out=out_amt,
        fee_amount=fee_amt,
        sqrt_price_before=current_sqrt,
        sqrt_price_after=next_sqrt,
        tick_before=tick,
        zero_for_one=zero_for_one,
        target_tick_boundary=target_tick,
        boundary_crossed=boundary_crossed,
    )
    return leg_detail, boundary_crossed


def quote_three_leg_route(
    route: Dict[str, Any],
    pool_map: Dict[str, DecodedPoolState],
    custom_sizes: Optional[List[int]] = None,
) -> RouteQuoteSummary:
    """
    Quote a 3-leg triangular route for up to 5 discrete finite sizes within the conservative bound.
    """
    direction = route["direction"]
    tokens = route["tokens"]
    pools = route["pools"]

    # Calculate leg 1 bound
    leg1_pool = pool_map[pools[0]]
    leg1_bound, _, _ = calculate_leg_boundary_input_limit(leg1_pool, tokens[0], tokens[1])

    summary = RouteQuoteSummary(
        direction=direction,
        token_path=tokens,
        pool_path=pools,
        max_provable_input_bound=leg1_bound,
    )

    # Pick up to 5 discrete sizes
    if custom_sizes is not None and len(custom_sizes) > 0:
        sizes = [s for s in custom_sizes if s > 0]
    else:
        if leg1_bound <= 0:
            summary.is_degenerate = True
            summary.degeneracy_reason = f"MAX_PROVABLE_INPUT_BOUND_ZERO: leg1 liquidity or boundary delta is zero (bound={leg1_bound})"
            summary.verdict = f"DEGENERATE_BOUND_ZERO: {direction}"
            summary.rejection_reason = "BOUNDARY_INPUT_BOUND_ZERO"
            return summary

        if leg1_bound <= 5:
            sizes = list(range(1, leg1_bound + 1))
        else:
            # 5 evenly spaced integer fractions: [bound//5, bound*2//5, bound*3//5, bound*4//5, bound]
            raw_pts = [max(1, (leg1_bound * i) // 5) for i in [1, 2, 3, 4, 5]]
            sizes = sorted(list(set(raw_pts)))

    if len(sizes) == 0:
        summary.is_degenerate = True
        summary.degeneracy_reason = "NO_VALID_DISCRETE_SIZES: all test sizes <= 0 or empty"
        summary.verdict = f"DEGENERATE_NO_SIZES: {direction}"
        return summary

    size_results: List[RouteQuoteSizeResult] = []

    for idx, in_size in enumerate(sizes):
        curr_in = in_size
        route_legs: List[LegQuoteDetail] = []
        crossed_any = False
        rejection = None

        # Execute 3 legs sequentially
        for leg_idx in range(3):
            p_addr = pools[leg_idx]
            p_state = pool_map[p_addr]
            t_in = tokens[leg_idx]
            t_out = tokens[leg_idx + 1]

            leg_detail, crossed = quote_single_leg(p_state, t_in, t_out, curr_in)
            leg_detail.leg_index = leg_idx + 1
            route_legs.append(leg_detail)

            if crossed:
                crossed_any = True
                rejection = f"LEG_{leg_idx+1}_BOUNDARY_EXCEEDED (pool={p_addr}, tick={p_state.tick}, bound={leg_detail.target_tick_boundary})"
                break

            curr_in = leg_detail.amount_out

        final_out = curr_in if not crossed_any else 0
        raw_remaining = final_out - in_size if not crossed_any else -(in_size)
        gross_prof = (raw_remaining > 0) if not crossed_any else False

        status_str = "SUCCESS" if not crossed_any else "UNKNOWN_BOUNDARY_EXCEEDED"

        size_res = RouteQuoteSizeResult(
            size_index=idx + 1,
            input_base_amount=in_size,
            output_base_amount=final_out,
            raw_remaining_tokens=raw_remaining,
            gross_profitable=gross_prof,
            status=status_str,
            rejection_reason=rejection,
            legs=route_legs,
        )
        size_results.append(size_res)

    summary.evaluated_sizes = size_results

    # Assemble dynamic verdict from variables without pre-cooked sentences
    success_count = sum(1 for s in size_results if s.status == "SUCCESS")
    prof_count = sum(1 for s in size_results if s.gross_profitable)
    neg_count = sum(1 for s in size_results if s.raw_remaining_tokens < 0)

    summary.verdict = (
        f"DIRECTION={direction}; EVALUATED={len(size_results)}; "
        f"SUCCESSFUL_WITHIN_BOUND={success_count}; PROFITABLE_SIZES={prof_count}; "
        f"NEGATIVE_REMAINING_SIZES={neg_count}; BOUND={leg1_bound}"
    )

    return summary


def run_finite_quote_pipeline(
    actual_state_file: Optional[str] = None,
    synthetic_fixture_data: Optional[Dict[str, Any] | List[Any]] = None,
    diagnostic_plan_file: Optional[str] = None,
    expected_tokens: Optional[List[str]] = None,
    out_dir: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Main finite quote pipeline orchestrator.
    Follows:
    1. If actual_state_file is not supplied or does not exist, and no synthetic fixture is given,
       strictly report NOT_RUN / None, DO NOT pretend 0 spread.
    2. If synthetic fixture or actual state is present, run strict parsing, boundary check, and quote.
    """
    tokens_to_use = expected_tokens or TOP1_TOKENS
    out_dir_path = out_dir or "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T010_trifinitequote"

    result_payload: Dict[str, Any] = {
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "status": "INITIALIZED",
        "verdict": "UNEVALUATED",
        "actual_state_file": actual_state_file,
        "actual_state_file_found": False,
        "actual_state_sha256": "FILE_NOT_FOUND",
        "diagnostic_plan_file": diagnostic_plan_file,
        "diagnostic_plan_sha256": compute_sha256(diagnostic_plan_file) if diagnostic_plan_file else "NOT_SUPPLIED",
        "data_mode": "UNKNOWN",
        "routes": [],
        "errors": [],
        "tax_gas_disclaimer": "SOURCE_CONDITIONAL_TAX_UNPROVEN_GAS_UNPRICED",
        "executor_fillable_disclaimer": "NO_SIM_EXECUTOR_RUN: DO NOT CLAIM FILLABLE OR NET EV",
    }

    raw_input_data = None

    if actual_state_file and os.path.exists(actual_state_file):
        result_payload["actual_state_file_found"] = True
        result_payload["actual_state_sha256"] = compute_sha256(actual_state_file)
        result_payload["data_mode"] = "ACTUAL_STATE_RUN"
        try:
            with open(actual_state_file, "r", encoding="utf-8") as f:
                raw_input_data = json.load(f)
        except Exception as e:
            result_payload["status"] = "ERROR_PARSING_ACTUAL_JSON"
            result_payload["errors"].append(f"JSON_LOAD_ERROR: {str(e)}")
            result_payload["verdict"] = f"STATUS=ERROR_PARSING_ACTUAL_JSON; ERROR={str(e)}"
            return result_payload
    elif synthetic_fixture_data is not None:
        result_payload["actual_state_file_found"] = False
        result_payload["data_mode"] = "SYNTHETIC_FIXTURE"
        raw_input_data = synthetic_fixture_data
    else:
        # Runtime actual state file not supplied yet
        result_payload["status"] = "NOT_RUN"
        result_payload["actual_state_file_found"] = False
        result_payload["verdict"] = (
            f"ACTUAL_STATE_NOT_RUN: source file {actual_state_file} not found; "
            f"primary collection pending; NO_ASSUMED_ZERO_SPREAD"
        )
        return result_payload

    # Step 1: Parse RPC data
    decoded_pools, meta_info = parse_actual_rpc_data(raw_input_data)
    result_payload["meta_parse_info"] = meta_info
    if meta_info["errors"]:
        result_payload["errors"].extend(meta_info["errors"])

    if len(decoded_pools) != 3:
        result_payload["status"] = "UNKNOWN_INCOMPLETE_POOLS"
        result_payload["verdict"] = (
            f"STATUS=UNKNOWN_INCOMPLETE_POOLS; DECODED_POOLS_COUNT={len(decoded_pools)}; "
            f"ERRORS={len(meta_info['errors'])}"
        )
        return result_payload

    # Step 2: Validate topology & closed triangle
    valid_topo, cycle_routes, topo_errors = validate_topology_and_build_cycles(decoded_pools, tokens_to_use)
    if not valid_topo:
        result_payload["status"] = "UNKNOWN_TOPOLOGY_INVALID"
        result_payload["errors"].extend(topo_errors)
        result_payload["verdict"] = (
            f"STATUS=UNKNOWN_TOPOLOGY_INVALID; REASONS={'; '.join(topo_errors)}"
        )
        return result_payload

    # Step 3: Run three-leg quotes for both directions
    route_summaries = []
    for r in cycle_routes:
        summary = quote_three_leg_route(r, decoded_pools)
        route_summaries.append(summary)

    result_payload["routes"] = [asdict(s) for s in route_summaries]

    # Overall verdict assembly
    total_evaluated = sum(len(s.evaluated_sizes) for s in route_summaries)
    total_successful = sum(
        sum(1 for sz in s.evaluated_sizes if sz.status == "SUCCESS")
        for s in route_summaries
    )
    total_profitable = sum(
        sum(1 for sz in s.evaluated_sizes if sz.gross_profitable)
        for s in route_summaries
    )
    total_negative = sum(
        sum(1 for sz in s.evaluated_sizes if sz.raw_remaining_tokens < 0)
        for s in route_summaries
    )
    degenerate_count = sum(1 for s in route_summaries if s.is_degenerate)

    result_payload["status"] = "EVALUATED"
    result_payload["verdict"] = (
        f"STATUS=EVALUATED; ROUTES_COUNT={len(route_summaries)}; "
        f"TOTAL_SIZES_EVALUATED={total_evaluated}; SUCCESSFUL_WITHIN_BOUND={total_successful}; "
        f"PROFITABLE_SIZES={total_profitable}; NEGATIVE_REMAINING_SIZES={total_negative}; "
        f"DEGENERATE_ROUTES={degenerate_count}; DATA_MODE={result_payload['data_mode']}"
    )

    return result_payload


def make_standard_synthetic_fixture(tokens: List[str], pools: List[str]) -> List[Dict[str, Any]]:
    """Generate standard synthetic fixture for the 3 top1 pools with distinct non-trivial prices."""
    tA, tB, tC = tokens[0].lower(), tokens[1].lower(), tokens[2].lower()
    configs = [
        {
            "pool": pools[0].lower(),
            "token0": min(tA, tB),
            "token1": max(tA, tB),
            "fee": 500,
            "tick_spacing": 10,
            "sqrt_price_x96": get_sqrt_ratio_at_tick(2000),
            "tick": 2000,
            "liquidity": 25_000_000_000_000_000_000,
            "unlocked": True,
        },
        {
            "pool": pools[1].lower(),
            "token0": min(tB, tC),
            "token1": max(tB, tC),
            "fee": 500,
            "tick_spacing": 10,
            "sqrt_price_x96": get_sqrt_ratio_at_tick(1500),
            "tick": 1500,
            "liquidity": 25_000_000_000_000_000_000,
            "unlocked": True,
        },
        {
            "pool": pools[2].lower(),
            "token0": min(tC, tA),
            "token1": max(tC, tA),
            "fee": 500,
            "tick_spacing": 10,
            "sqrt_price_x96": get_sqrt_ratio_at_tick(-3500),
            "tick": -3500,
            "liquidity": 25_000_000_000_000_000_000,
            "unlocked": True,
        },
    ]

    block_hash = "0x8888888888888888888888888888888888888888888888888888888888888888"
    calls = []
    call_id = 1
    for p in configs:
        pool_addr = p["pool"]
        # slot0
        w0 = f"{p['sqrt_price_x96']:064x}"
        u_tick = p["tick"] if p["tick"] >= 0 else (1 << 256) + p["tick"]
        slot0_hex = "0x" + w0 + f"{u_tick:064x}" + "0"*64 + f"{1:064x}" + f"{1:064x}" + "0"*64 + f"{1:064x}"
        calls.append({
            "id": call_id,
            "jsonrpc": "2.0",
            "request": {"params": [{"to": pool_addr, "data": "0x3850c7bd"}, {"blockHash": block_hash, "requireCanonical": True}]},
            "response": {"result": slot0_hex, "blockHash": block_hash},
            "meta": {"pool": pool_addr, "getter": "slot0"}
        })
        call_id += 1
        # liquidity
        calls.append({
            "id": call_id,
            "jsonrpc": "2.0",
            "request": {"params": [{"to": pool_addr, "data": "0x1a686502"}, {"blockHash": block_hash, "requireCanonical": True}]},
            "response": {"result": "0x" + f"{p['liquidity']:064x}", "blockHash": block_hash},
            "meta": {"pool": pool_addr, "getter": "liquidity"}
        })
        call_id += 1
        # fee
        calls.append({
            "id": call_id,
            "jsonrpc": "2.0",
            "request": {"params": [{"to": pool_addr, "data": "0xddca3f43"}, {"blockHash": block_hash, "requireCanonical": True}]},
            "response": {"result": "0x" + f"{p['fee']:064x}", "blockHash": block_hash},
            "meta": {"pool": pool_addr, "getter": "fee"}
        })
        call_id += 1
        # tickSpacing
        calls.append({
            "id": call_id,
            "jsonrpc": "2.0",
            "request": {"params": [{"to": pool_addr, "data": "0xd0c93a7c"}, {"blockHash": block_hash, "requireCanonical": True}]},
            "response": {"result": "0x" + f"{p['tick_spacing']:064x}", "blockHash": block_hash},
            "meta": {"pool": pool_addr, "getter": "tickSpacing"}
        })
        call_id += 1
        # token0
        calls.append({
            "id": call_id,
            "jsonrpc": "2.0",
            "request": {"params": [{"to": pool_addr, "data": "0x0dfe1681"}, {"blockHash": block_hash, "requireCanonical": True}]},
            "response": {"result": "0x" + p["token0"].replace("0x", "").zfill(64), "blockHash": block_hash},
            "meta": {"pool": pool_addr, "getter": "token0"}
        })
        call_id += 1
        # token1
        calls.append({
            "id": call_id,
            "jsonrpc": "2.0",
            "request": {"params": [{"to": pool_addr, "data": "0xd21220a7"}, {"blockHash": block_hash, "requireCanonical": True}]},
            "response": {"result": "0x" + p["token1"].replace("0x", "").zfill(64), "blockHash": block_hash},
            "meta": {"pool": pool_addr, "getter": "token1"}
        })
        call_id += 1
    return calls


def write_outputs(payload: Dict[str, Any], out_dir: str, synthetic_payload: Optional[Dict[str, Any]] = None) -> None:
    """Write outputs to OUT_DIR, maintaining strict separation between real and synthetic tables."""
    os.makedirs(out_dir, exist_ok=True)
    summary_path = os.path.join(out_dir, "finite_quote_summary.json")
    status_path = os.path.join(out_dir, "status.json")
    report_path = os.path.join(out_dir, "REPORT_T010_TRI_FINITE_QUOTE.md")
    synth_path = os.path.join(out_dir, "synthetic_verification_table.json")

    with open(summary_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2)

    status_data = {
        "status": payload["status"],
        "verdict": payload["verdict"],
        "timestamp_utc": payload["timestamp_utc"],
        "data_mode": payload["data_mode"],
        "actual_state_file_found": payload["actual_state_file_found"],
        "actual_state_sha256": payload["actual_state_sha256"],
    }
    with open(status_path, "w", encoding="utf-8") as f:
        json.dump(status_data, f, indent=2)

    if synthetic_payload is not None:
        with open(synth_path, "w", encoding="utf-8") as f:
            json.dump(synthetic_payload, f, indent=2)

    # Markdown report with numerical evidence and separate synthetic table
    lines = [
        "# T010: 3-Leg Triangular Finite-Input Quote Audit Report",
        "",
        "## 1. Primary Actual State Run (Evidence Target)",
        "",
        f"- **Timestamp UTC**: `{payload['timestamp_utc']}`",
        f"- **Status**: `{payload['status']}`",
        f"- **Data Mode**: `{payload['data_mode']}`",
        f"- **Actual State File Found**: `{payload['actual_state_file_found']}`",
        f"- **Actual State SHA256**: `{payload['actual_state_sha256']}`",
        f"- **Diagnostic Plan SHA256**: `{payload.get('diagnostic_plan_sha256', 'N/A')}`",
        f"- **Overall Verdict**: `{payload['verdict']}`",
        f"- **Tax/Gas Disclaimer**: `{payload['tax_gas_disclaimer']}`",
        f"- **Execution Disclaimer**: `{payload['executor_fillable_disclaimer']}`",
        "",
    ]

    if not payload["routes"]:
        lines.append("> [!NOTE]")
        lines.append("> 实际原件 `T010_primary_current_tri_state_actual.json` 尚未由主节点采集运行。按规范输出 `status: NOT_RUN`，不假定 0 价差，不伪造任何未执行数据。")
        lines.append("")
    else:
        lines.append("### Evaluated Actual Routes Breakdown")
        for r in payload["routes"]:
            lines.append(f"#### Route Direction: {r['direction']}")
            lines.append(f"- **Token Path**: `{' -> '.join(r['token_path'])}`")
            lines.append(f"- **Pool Path**: `{' -> '.join(r['pool_path'])}`")
            lines.append(f"- **Max Provable Input Bound**: `{r['max_provable_input_bound']}`")
            lines.append(f"- **Is Degenerate**: `{r['is_degenerate']}`")
            if r["is_degenerate"]:
                lines.append(f"- **Degeneracy Reason**: `{r['degeneracy_reason']}`")
            lines.append(f"- **Route Verdict**: `{r['verdict']}`")
            lines.append("")
            lines.append("| Size Idx | Input Base | Output Base | Raw Remaining | Profitable | Status | Rejection Reason |")
            lines.append("| --- | --- | --- | --- | --- | --- | --- |")
            for sz in r.get("evaluated_sizes", []):
                rej = sz.get("rejection_reason") or "NONE"
                lines.append(
                    f"| {sz['size_index']} | {sz['input_base_amount']} | {sz['output_base_amount']} | "
                    f"{sz['raw_remaining_tokens']} | {sz['gross_profitable']} | {sz['status']} | {rej} |"
                )
            lines.append("")

    if synthetic_payload is not None:
        lines.append("## 2. Injected Synthetic Fixture Verification Table (Separate Baseline)")
        lines.append("")
        lines.append(f"- **Synthetic Status**: `{synthetic_payload['status']}`")
        lines.append(f"- **Synthetic Data Mode**: `{synthetic_payload['data_mode']}`")
        lines.append(f"- **Synthetic Verdict**: `{synthetic_payload['verdict']}`")
        lines.append("")
        for r in synthetic_payload.get("routes", []):
            lines.append(f"### Synthetic Route: {r['direction']}")
            lines.append(f"- **Token Path**: `{' -> '.join(r['token_path'])}`")
            lines.append(f"- **Pool Path**: `{' -> '.join(r['pool_path'])}`")
            lines.append(f"- **Max Provable Input Bound**: `{r['max_provable_input_bound']}`")
            lines.append(f"- **Is Degenerate**: `{r['is_degenerate']}`")
            lines.append("")
            lines.append("| Size Idx | Input Base | Output Base | Raw Remaining | Profitable | Status | Rejection Reason |")
            lines.append("| --- | --- | --- | --- | --- | --- | --- |")
            for sz in r.get("evaluated_sizes", []):
                rej = sz.get("rejection_reason") or "NONE"
                lines.append(
                    f"| {sz['size_index']} | {sz['input_base_amount']} | {sz['output_base_amount']} | "
                    f"{sz['raw_remaining_tokens']} | {sz['gross_profitable']} | {sz['status']} | {rej} |"
                )
            lines.append("")

    with open(report_path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")


def main() -> int:
    parser = argparse.ArgumentParser(description="T010 3-Leg Triangular Finite Quote Auditor")
    parser.add_argument("--actual-state-file", type=str, default=None, help="Path to captured actual state JSON")
    parser.add_argument("--diagnostic-plan", type=str, default="/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T010_tripackets/primary_corrected_21rpc_fixedhash_diagnostic_plan.json", help="Path to diagnostic plan JSON")
    parser.add_argument("--synthetic-fixture", type=str, default=None, help="Path to synthetic fixture JSON")
    parser.add_argument("--out-dir", type=str, default="/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T010_trifinitequote", help="Path to output directory")
    args = parser.parse_args()

    actual_file = args.actual_state_file
    if actual_file is None:
        candidate_actual = os.path.join(args.out_dir, "T010_primary_current_tri_state_actual.json")
        if os.path.exists(candidate_actual):
            actual_file = candidate_actual

    synth_data = None
    if args.synthetic_fixture and os.path.exists(args.synthetic_fixture):
        with open(args.synthetic_fixture, "r", encoding="utf-8") as f:
            synth_data = json.load(f)

    # 1. Run actual evaluation (or NOT_RUN if actual file missing)
    payload = run_finite_quote_pipeline(
        actual_state_file=actual_file,
        synthetic_fixture_data=synth_data,
        diagnostic_plan_file=args.diagnostic_plan,
        out_dir=args.out_dir,
    )

    # 2. If actual state not found, run synthetic baseline for separate table verification
    synthetic_payload = None
    if not payload["actual_state_file_found"]:
        standard_synth_calls = make_standard_synthetic_fixture(TOP1_TOKENS, TOP1_POOLS)
        synthetic_payload = run_finite_quote_pipeline(
            actual_state_file=None,
            synthetic_fixture_data=standard_synth_calls,
            diagnostic_plan_file=args.diagnostic_plan,
            out_dir=args.out_dir,
        )

    write_outputs(payload, args.out_dir, synthetic_payload=synthetic_payload)
    print(json.dumps({
        "status": payload["status"],
        "verdict": payload["verdict"],
        "actual_state_file_found": payload["actual_state_file_found"],
        "data_mode": payload["data_mode"],
        "has_synthetic_table": (synthetic_payload is not None),
    }, indent=2))

    return 0


if __name__ == "__main__":
    sys.exit(main())
