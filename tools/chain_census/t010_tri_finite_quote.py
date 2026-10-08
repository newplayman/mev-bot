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

# Strictly import verified canonical AMM math
try:
    from tools.shadow.amm_math.swapmath import compute_swap_step, get_amount0_delta, get_amount1_delta
    from tools.shadow.amm_math.tickmath import (
        MAX_SQRT_RATIO,
        MAX_TICK,
        MIN_SQRT_RATIO,
        MIN_TICK,
        get_sqrt_ratio_at_tick,
    )
except ImportError as e:
    raise ImportError(f"CANONICAL_AMM_MATH_DEPENDENCY_MISSING: {e}")

Q96 = 1 << 96
CHAIN_ID_EXPECTED = 4663
CHAIN_ID_HEX_EXPECTED = "0x1237"
NATIVE_ETH = "0x0000000000000000000000000000000000000000"
WETH_RH = "0x0bd7d308f8e1639fab988df18a8011f41eacad73"

GETTER_SELECTORS = {
    "slot0": "0x3850c7bd",
    "liquidity": "0x1a686502",
    "fee": "0xddca3f43",
    "tickSpacing": "0xd0c93a7c",
    "token0": "0x0dfe1681",
    "token1": "0xd21220a7",
}
SELECTOR_TO_GETTER = {v: k for k, v in GETTER_SELECTORS.items()}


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
    observation_index: int
    observation_cardinality: int
    observation_cardinality_next: int
    fee_protocol: int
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
    output_base_amount: Optional[int]
    raw_remaining_tokens: Optional[int]
    gross_profitable: bool
    status: str
    rejection_reason: Optional[str]
    legs: List[LegQuoteDetail] = field(default_factory=list)


@dataclass
class RouteQuoteSummary:
    direction: str
    token_path: List[str]
    pool_path: List[str]
    first_leg_input_bound: int
    evaluated_sizes: List[RouteQuoteSizeResult] = field(default_factory=list)
    verdict: str = "PENDING"
    rejection_reason: Optional[str] = None
    is_degenerate: bool = False
    degeneracy_reason: Optional[str] = None


# ---------------------------------------------------------------------------
# Strict ABI Decoders (Reject invalid padding, enforce exact widths and bounds)
# ---------------------------------------------------------------------------

def decode_address_word(raw_hex: str) -> str:
    """
    Decode address strictly from 32-byte EVM word (64 hex characters without 0x).
    Enforces exact 32-byte width and strict zero-padding of high 12 bytes.
    """
    clean = raw_hex.lower()
    if clean.startswith("0x"):
        clean = clean[2:]
    if len(clean) != 64:
        raise ValueError(f"MALFORMED_ADDRESS_WORD_LENGTH: expected 64 hex chars, got {len(clean)}")
    high12 = clean[:24]
    if high12 != "0" * 24:
        raise ValueError(f"INVALID_ADDRESS_PADDING: high 12 bytes not zero ({high12})")
    addr = "0x" + clean[24:]
    return addr


def decode_signed_int24(raw_hex: str) -> int:
    """
    Decode signed 24-bit integer strictly from 32-byte EVM word.
    Enforces exact 256-bit two's complement sign-extension padding:
    - If non-negative (bit 23 == 0): bits 23..255 must be strictly 0.
    - If negative (bit 23 == 1): bits 23..255 must be strictly 1.
    Reject malformed padding immediately without falling back to low-24 truncation.
    """
    clean = raw_hex.lower()
    if clean.startswith("0x"):
        clean = clean[2:]
    if len(clean) != 64:
        raise ValueError(f"MALFORMED_INT24_WORD_LENGTH: expected 64 hex chars, got {len(clean)}")
    val_256 = int(clean, 16)
    sign_bit = (val_256 >> 23) & 1
    if sign_bit == 0:
        if (val_256 >> 23) != 0:
            raise ValueError(f"INVALID_INT24_PADDING: positive int24 has non-zero high bits (val={hex(val_256)})")
        signed_val = val_256
    else:
        # High 233 bits must all be 1
        expected_high = (1 << 233) - 1
        actual_high = val_256 >> 23
        if actual_high != expected_high:
            raise ValueError(f"INVALID_INT24_PADDING: negative int24 high bits not all 1 (val={hex(val_256)})")
        signed_val = val_256 - (1 << 256)

    if not (-8388608 <= signed_val <= 8388607):
        raise ValueError(f"INT24_OUT_OF_BOUNDS: {signed_val}")
    return signed_val


def decode_uint(raw_hex: str, bit_width: int, min_val: int = 0, max_val: Optional[int] = None) -> int:
    """Decode uint of given bit width strictly from 32-byte EVM word."""
    clean = raw_hex.lower()
    if clean.startswith("0x"):
        clean = clean[2:]
    if len(clean) != 64:
        raise ValueError(f"MALFORMED_UINT_WORD_LENGTH: expected 64 hex chars, got {len(clean)}")
    val_256 = int(clean, 16)
    if (val_256 >> bit_width) != 0:
        raise ValueError(f"INVALID_UINT{bit_width}_PADDING: high bits non-zero (val={hex(val_256)})")
    if val_256 < min_val:
        raise ValueError(f"UINT{bit_width}_UNDERFLOW: {val_256} < {min_val}")
    if max_val is not None and val_256 > max_val:
        raise ValueError(f"UINT{bit_width}_OVERFLOW: {val_256} > {max_val}")
    return val_256


def decode_slot0_response(raw_hex: str) -> Tuple[int, int, int, int, int, int, bool]:
    """
    Decode Uniswap V3 slot0 response strictly from exactly 224 bytes (448 hex characters).
    Tuple: (sqrtPriceX96, tick, obsIdx, obsCard, obsCardNext, feeProtocol, unlocked)
    Enforces:
    - sqrtPriceX96: uint160 (0 < val < 2^160)
    - tick: int24 (canonical sign-extension, MIN_TICK <= tick <= MAX_TICK)
    - observationIndex: uint16 (0 <= val < 2^16)
    - observationCardinality: uint16 (1 <= val < 2^16)
    - observationCardinalityNext: uint16 (1 <= val < 2^16)
    - feeProtocol: uint8 (0 <= val <= 255; reject non-standard fork values > 255)
    - unlocked: bool (word must be exactly 0 or 1; high 255 bits 0)
    """
    clean = raw_hex.lower()
    if clean.startswith("0x"):
        clean = clean[2:]
    if len(clean) != 448:
        raise ValueError(f"MALFORMED_SLOT0_LENGTH: expected 448 hex chars (224 bytes), got {len(clean)}")

    w0 = clean[0:64]
    w1 = clean[64:128]
    w2 = clean[128:192]
    w3 = clean[192:256]
    w4 = clean[256:320]
    w5 = clean[320:384]
    w6 = clean[384:448]

    sqrt_price_x96 = decode_uint(w0, 160, min_val=1)
    tick = decode_signed_int24(w1)
    if not (MIN_TICK <= tick <= MAX_TICK):
        raise ValueError(f"SLOT0_TICK_OUT_OF_BOUNDS: {tick}")

    obs_idx = decode_uint(w2, 16)
    obs_card = decode_uint(w3, 16, min_val=1)
    obs_card_next = decode_uint(w4, 16, min_val=1)

    fee_proto_word = int(w5, 16)
    if (fee_proto_word >> 8) != 0 or fee_proto_word > 255:
        raise ValueError(
            f"REJECT_NONSTANDARD_FORK_FEE_PROTOCOL: feeProtocol={fee_proto_word} exceeds uint8 standard ABI limit (max 255)"
        )
    fee_protocol = fee_proto_word

    unlocked_word = int(w6, 16)
    if unlocked_word not in (0, 1):
        raise ValueError(f"INVALID_BOOL_VALUE: slot0 unlocked word must be 0 or 1, got {hex(unlocked_word)}")
    unlocked = (unlocked_word == 1)

    return sqrt_price_x96, tick, obs_idx, obs_card, obs_card_next, fee_protocol, unlocked


def decode_single_getter_word(getter_name: str, raw_hex: str) -> Any:
    """Decode a single-word getter response strictly enforcing 32-byte width."""
    clean = raw_hex.lower()
    if clean.startswith("0x"):
        clean = clean[2:]
    if len(clean) != 64:
        raise ValueError(f"MALFORMED_GETTER_LENGTH: getter {getter_name} expected 64 hex chars, got {len(clean)}")

    if getter_name == "liquidity":
        return decode_uint(clean, 128)
    elif getter_name == "fee":
        # Uniswap V3 fees are uint24 in pips, 0 < fee < 1_000_000
        return decode_uint(clean, 24, min_val=1, max_val=999_999)
    elif getter_name == "tickSpacing":
        spacing = decode_signed_int24(clean)
        if spacing <= 0 or spacing > 16384:
            raise ValueError(f"INVALID_TICK_SPACING: {spacing} outside valid positive range [1, 16384]")
        return spacing
    elif getter_name in ("token0", "token1"):
        return decode_address_word(clean)
    else:
        raise ValueError(f"UNKNOWN_GETTER: {getter_name}")


# ---------------------------------------------------------------------------
# Strict RPC Parser & Validator
# ---------------------------------------------------------------------------

def parse_and_validate_capture_24(data: Dict[str, Any]) -> Tuple[Dict[str, DecodedPoolState], Dict[str, Any]]:
    """
    Strictly parse and validate 24-item capture JSON.
    24 calls:
    - req[0]: eth_chainId == 0x1237
    - req[1]: eth_getBlockByNumber ['latest', False] -> canonical head hash (32 bytes)
    - req[2..22]: 3 pools x (1 eth_getCode + 6 eth_call getters):
      * slot0 (0x3850c7bd)
      * liquidity (0x1a686502)
      * fee (0xddca3f43)
      * tickSpacing (0xd0c93a7c)
      * token0 (0x0dfe1681)
      * token1 (0xd21220a7)
      Strictly verify: method == eth_call, target == pool, selector matches, requireCanonical is True, blockHash == canonical_hash.
    - req[23]: eth_getBlockByHash [canonical_hash, False] -> post_header matching head hash and number.
    - Strict unique sequential IDs and response.id == request.id.
    """
    meta_info: Dict[str, Any] = {
        "calls_parsed": 0,
        "format": "CAPTURE_24",
        "canonical_block_hash": None,
        "head_block_number": None,
        "chain_id": None,
        "errors": [],
        "pool_call_coverage": {},
    }

    requests = data.get("requests")
    if not isinstance(requests, list) or len(requests) != 24:
        meta_info["errors"].append(f"CAPTURE_COUNT_NOT_24: got {len(requests) if isinstance(requests, list) else 'NONE'}")
        return {}, meta_info

    # 1. Verify IDs uniqueness and matching response IDs
    seen_ids = set()
    for idx, item in enumerate(requests):
        req = item.get("request", {})
        res = item.get("response", {})
        req_id = req.get("id")
        res_id = res.get("id")
        if req_id is None:
            meta_info["errors"].append(f"ITEM_{idx}_MISSING_REQ_ID")
        elif req_id in seen_ids:
            meta_info["errors"].append(f"DUPLICATE_REQ_ID_{req_id}")
        else:
            seen_ids.add(req_id)
        if res_id != req_id:
            meta_info["errors"].append(f"ITEM_{idx}_ID_MISMATCH: req={req_id} res={res_id}")
        if "error" in res and res["error"] is not None:
            meta_info["errors"].append(f"ITEM_{idx}_RPC_ERROR: {res['error']}")

    # 2. Call 0: chainId
    r0 = requests[0]
    r0_req = r0.get("request", {})
    r0_res = r0.get("response", {})
    if r0_req.get("method") != "eth_chainId":
        meta_info["errors"].append(f"REQ0_METHOD_NOT_ETH_CHAINID: {r0_req.get('method')}")
    chain_hex = str(r0_res.get("result", "")).lower()
    meta_info["chain_id"] = chain_hex
    if chain_hex != CHAIN_ID_HEX_EXPECTED:
        meta_info["errors"].append(f"CHAIN_ID_MISMATCH: expected {CHAIN_ID_HEX_EXPECTED} (4663), got {chain_hex}")

    # 3. Call 1: head block
    r1 = requests[1]
    r1_req = r1.get("request", {})
    r1_res = r1.get("response", {})
    if r1_req.get("method") != "eth_getBlockByNumber":
        meta_info["errors"].append(f"REQ1_METHOD_NOT_ETH_GETBLOCKBYNUMBER: {r1_req.get('method')}")
    r1_params = r1_req.get("params", [])
    if len(r1_params) < 2 or r1_params[0] != "latest" or r1_params[1] is not False:
        meta_info["errors"].append(f"REQ1_PARAMS_NOT_LATEST_FALSE: {r1_params}")

    head_res = r1_res.get("result", {})
    if not isinstance(head_res, dict):
        meta_info["errors"].append("REQ1_RESULT_NOT_DICT")
        canonical_hash = None
        head_num = None
    else:
        canonical_hash = str(head_res.get("hash", "")).lower()
        head_num = head_res.get("number")
        if len(canonical_hash) != 66 or not canonical_hash.startswith("0x"):
            meta_info["errors"].append(f"INVALID_CANONICAL_HASH_LENGTH: {canonical_hash}")
        meta_info["canonical_block_hash"] = canonical_hash
        meta_info["head_block_number"] = head_num

    # 4. Call 23: post header
    r23 = requests[23]
    r23_req = r23.get("request", {})
    r23_res = r23.get("response", {})
    if r23_req.get("method") != "eth_getBlockByHash":
        meta_info["errors"].append(f"REQ23_METHOD_NOT_ETH_GETBLOCKBYHASH: {r23_req.get('method')}")
    r23_params = r23_req.get("params", [])
    if len(r23_params) < 2 or str(r23_params[0]).lower() != canonical_hash or r23_params[1] is not False:
        meta_info["errors"].append(f"REQ23_PARAMS_MISMATCH: {r23_params}")
    post_res = r23_res.get("result", {})
    if not isinstance(post_res, dict):
        meta_info["errors"].append("REQ23_RESULT_NOT_DICT")
    else:
        post_hash = str(post_res.get("hash", "")).lower()
        post_num = post_res.get("number")
        if post_hash != canonical_hash:
            meta_info["errors"].append(f"POST_HEADER_HASH_MISMATCH: {post_hash} != {canonical_hash}")
        if post_num != head_num:
            meta_info["errors"].append(f"POST_HEADER_NUMBER_MISMATCH: {post_num} != {head_num}")

    # Check top-level samehash_post_header if present
    if "samehash_post_header" in data:
        top_post = data["samehash_post_header"]
        if isinstance(top_post, dict):
            top_post_hash = str(top_post.get("hash", "")).lower()
            if top_post_hash != canonical_hash:
                meta_info["errors"].append(f"TOP_POST_HEADER_HASH_MISMATCH: {top_post_hash} != {canonical_hash}")

    # 5. Calls 2..22: 3 pools (7 calls each: getCode + 6 getters)
    decoded_pools: Dict[str, DecodedPoolState] = {}
    pool_indices = [(2, "pool_0"), (9, "pool_1"), (16, "pool_2")]

    for start_idx, p_label in pool_indices:
        # Code call
        code_item = requests[start_idx]
        c_req = code_item.get("request", {})
        c_res = code_item.get("response", {})
        if c_req.get("method") != "eth_getCode":
            meta_info["errors"].append(f"{p_label}_CODE_METHOD_NOT_GETCODE: {c_req.get('method')}")
        c_params = c_req.get("params", [])
        if len(c_params) < 2:
            meta_info["errors"].append(f"{p_label}_CODE_PARAMS_TRUNCATED")
            continue
        p_addr = str(c_params[0]).lower()
        tag = c_params[1]
        if not isinstance(tag, dict) or str(tag.get("blockHash", "")).lower() != canonical_hash:
            meta_info["errors"].append(f"{p_label}_CODE_TAG_HASH_MISMATCH: {tag}")
        if tag.get("requireCanonical") is not True:
            meta_info["errors"].append(f"{p_label}_CODE_REQUIRE_CANONICAL_NOT_TRUE: {tag}")

        code_val = str(c_res.get("result", ""))
        if len(code_val) <= 2:
            meta_info["errors"].append(f"{p_label}_CODE_EMPTY_OR_ZERO")

        getter_names = ["slot0", "liquidity", "fee", "tickSpacing", "token0", "token1"]
        pool_getters_raw: Dict[str, str] = {}

        for offset, gname in enumerate(getter_names):
            call_idx = start_idx + 1 + offset
            g_item = requests[call_idx]
            g_req = g_item.get("request", {})
            g_res = g_item.get("response", {})

            if g_req.get("method") != "eth_call":
                meta_info["errors"].append(f"{p_label}_{gname}_METHOD_NOT_ETH_CALL")
            g_params = g_req.get("params", [])
            if len(g_params) < 2:
                meta_info["errors"].append(f"{p_label}_{gname}_PARAMS_TRUNCATED")
                continue
            call_obj = g_params[0]
            g_tag = g_params[1]

            if not isinstance(call_obj, dict) or str(call_obj.get("to", "")).lower() != p_addr:
                meta_info["errors"].append(f"{p_label}_{gname}_TARGET_MISMATCH: expected {p_addr}, got {call_obj.get('to')}")
            expected_sel = GETTER_SELECTORS[gname]
            actual_sel = str(call_obj.get("data", "")).lower()
            if actual_sel != expected_sel:
                meta_info["errors"].append(f"{p_label}_{gname}_SELECTOR_MISMATCH: expected {expected_sel}, got {actual_sel}")

            if not isinstance(g_tag, dict) or str(g_tag.get("blockHash", "")).lower() != canonical_hash:
                meta_info["errors"].append(f"{p_label}_{gname}_TAG_HASH_MISMATCH: {g_tag}")
            if g_tag.get("requireCanonical") is not True:
                meta_info["errors"].append(f"{p_label}_{gname}_REQUIRE_CANONICAL_NOT_TRUE: {g_tag}")

            raw_res = g_res.get("result")
            if not isinstance(raw_res, str):
                meta_info["errors"].append(f"{p_label}_{gname}_RESULT_NOT_STR")
                continue
            pool_getters_raw[gname] = raw_res

        meta_info["pool_call_coverage"][p_addr] = list(pool_getters_raw.keys())
        if len(pool_getters_raw) != 6:
            meta_info["errors"].append(f"{p_label}_MISSING_GETTERS: got {len(pool_getters_raw)}")
            continue

        # Strictly decode pool state
        try:
            sqrt_p, tick, o_idx, o_card, o_card_next, f_proto, unl = decode_slot0_response(pool_getters_raw["slot0"])
            liq = decode_single_getter_word("liquidity", pool_getters_raw["liquidity"])
            fee = decode_single_getter_word("fee", pool_getters_raw["fee"])
            ts = decode_single_getter_word("tickSpacing", pool_getters_raw["tickSpacing"])
            t0 = decode_single_getter_word("token0", pool_getters_raw["token0"])
            t1 = decode_single_getter_word("token1", pool_getters_raw["token1"])
        except Exception as e:
            meta_info["errors"].append(f"DECODE_ERROR_{p_addr}: {str(e)}")
            continue

        if t0 == t1:
            meta_info["errors"].append(f"IDENTICAL_TOKENS_{p_addr}: {t0}")
            continue

        decoded_pools[p_addr] = DecodedPoolState(
            pool_address=p_addr,
            token0=t0,
            token1=t1,
            fee=fee,
            tick_spacing=ts,
            sqrt_price_x96=sqrt_p,
            tick=tick,
            observation_index=o_idx,
            observation_cardinality=o_card,
            observation_cardinality_next=o_card_next,
            fee_protocol=f_proto,
            liquidity=liq,
            unlocked=unl,
            block_hash=canonical_hash or "UNKNOWN_HASH",
        )

    meta_info["calls_parsed"] = len(requests)
    return decoded_pools, meta_info


def parse_actual_rpc_data_generic(data: Dict[str, Any] | List[Any]) -> Tuple[Dict[str, DecodedPoolState], Dict[str, Any]]:
    """
    Dispatcher:
    - If capture format with 24 requests, use parse_and_validate_capture_24.
    - If list or dict of calls (e.g. synthetic fixture), validate strictly with requireCanonical and same hash.
    """
    if isinstance(data, dict) and "requests" in data and isinstance(data["requests"], list) and len(data["requests"]) == 24:
        return parse_and_validate_capture_24(data)

    # Generic list parser (for synthetic fixtures and unit test fixtures)
    meta_info: Dict[str, Any] = {
        "calls_parsed": 0,
        "format": "GENERIC_CALLS",
        "block_hashes_seen": set(),
        "errors": [],
        "pool_call_coverage": {},
    }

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
            rpc_items = [data]

    pool_raw: Dict[str, Dict[str, Any]] = {}
    canonical_block_hash: Optional[str] = None
    seen_ids = set()

    for item in rpc_items:
        meta_info["calls_parsed"] += 1
        req = item.get("request") or item
        res = item.get("response") or item

        # ID uniqueness and match
        item_id = item.get("id") or req.get("id")
        res_id = res.get("id")
        if item_id is not None:
            if item_id in seen_ids:
                meta_info["errors"].append(f"DUPLICATE_CALL_ID_{item_id}")
            seen_ids.add(item_id)
            if res_id is not None and res_id != item_id:
                meta_info["errors"].append(f"CALL_ID_MISMATCH_{item_id}_{res_id}")

        if "error" in res and res["error"] is not None:
            meta_info["errors"].append(f"RPC_ERROR_IN_CALL: {res['error']}")
            continue

        raw_result = res.get("result")
        if raw_result is None or not isinstance(raw_result, str):
            meta_info["errors"].append(f"MISSING_RESULT_FOR_CALL: id={item.get('id')}")
            continue

        # Extract pool & getter
        pool = None
        getter = None
        item_meta = item.get("meta") or {}
        if "pool" in item_meta:
            pool = item_meta["pool"].lower()
        elif "to" in req.get("params", [{}])[0]:
            pool = req["params"][0]["to"].lower()

        if "getter" in item_meta:
            getter = item_meta["getter"]
        else:
            data_field = req.get("params", [{}])[0].get("data", "")
            sel = data_field[:10].lower()
            getter = SELECTOR_TO_GETTER.get(sel)

        # Hash and requireCanonical check
        params = req.get("params", [])
        call_hash = None
        if len(params) > 1 and isinstance(params[1], dict):
            call_hash = params[1].get("blockHash")
            req_canonical = params[1].get("requireCanonical")
            if req_canonical is not True:
                meta_info["errors"].append(f"REQUIRE_CANONICAL_NOT_TRUE: id={item.get('id')}")
        elif "blockHash" in res:
            call_hash = res.get("blockHash")

        if call_hash and not str(call_hash).startswith("{"):
            norm_hash = str(call_hash).lower()
            if len(norm_hash) != 66:
                meta_info["errors"].append(f"INVALID_BLOCK_HASH_LENGTH: {norm_hash}")
            meta_info["block_hashes_seen"].add(norm_hash)
            if canonical_block_hash is None:
                canonical_block_hash = norm_hash
            elif canonical_block_hash != norm_hash:
                meta_info["errors"].append(f"CROSS_HASH_MISMATCH: {canonical_block_hash} != {norm_hash}")
        else:
            meta_info["errors"].append(f"MISSING_BLOCK_HASH: id={item.get('id')}")

        if not pool or not getter:
            meta_info["errors"].append(f"UNRECOGNIZED_CALL: id={item.get('id')}")
            continue

        if pool not in pool_raw:
            pool_raw[pool] = {}
        pool_raw[pool][getter] = raw_result

    meta_info["block_hashes_seen"] = list(meta_info["block_hashes_seen"])
    if len(meta_info["block_hashes_seen"]) > 1:
        meta_info["errors"].append(f"REJECT_CROSS_HASH: seen {len(meta_info['block_hashes_seen'])} distinct block hashes")

    decoded_pools: Dict[str, DecodedPoolState] = {}
    required_getters = ["slot0", "liquidity", "fee", "tickSpacing", "token0", "token1"]

    for pool_addr, getters in pool_raw.items():
        meta_info["pool_call_coverage"][pool_addr] = list(getters.keys())
        missing = [g for g in required_getters if g not in getters]
        if missing:
            meta_info["errors"].append(f"POOL_MISSING_GETTERS: pool={pool_addr} missing={missing}")
            continue

        try:
            sqrt_p, tick, o_idx, o_card, o_card_next, f_proto, unl = decode_slot0_response(getters["slot0"])
            liq = decode_single_getter_word("liquidity", getters["liquidity"])
            fee = decode_single_getter_word("fee", getters["fee"])
            ts = decode_single_getter_word("tickSpacing", getters["tickSpacing"])
            t0 = decode_single_getter_word("token0", getters["token0"])
            t1 = decode_single_getter_word("token1", getters["token1"])
        except Exception as e:
            meta_info["errors"].append(f"DECODE_ERROR_{pool_addr}: {str(e)}")
            continue

        if t0 == t1:
            meta_info["errors"].append(f"IDENTICAL_TOKENS_{pool_addr}: {t0}")
            continue

        decoded_pools[pool_addr] = DecodedPoolState(
            pool_address=pool_addr,
            token0=t0,
            token1=t1,
            fee=fee,
            tick_spacing=ts,
            sqrt_price_x96=sqrt_p,
            tick=tick,
            observation_index=o_idx,
            observation_cardinality=o_card,
            observation_cardinality_next=o_card_next,
            fee_protocol=f_proto,
            liquidity=liq,
            unlocked=unl,
            block_hash=canonical_block_hash or "UNKNOWN_HASH",
        )

    return decoded_pools, meta_info


# ---------------------------------------------------------------------------
# Dynamic 3-Pool Topology & Cycle Builder
# ---------------------------------------------------------------------------

def validate_topology_and_build_cycles(
    pools: Dict[str, DecodedPoolState],
    base_token_hint: Optional[str] = None,
) -> Tuple[bool, List[Dict[str, Any]], List[str]]:
    """
    Validate that:
    1. Exactly 3 pools exist and all pool addresses are distinct.
    2. Across the 3 pools, exactly 3 unique tokens exist.
    3. The 3 pools form a closed triangle connecting the 3 tokens.
    4. Selects base token dynamically (honoring base_token_hint, or preferring WETH, or min address).
    5. Construct both Forward (A->B->C->A) and Reverse (A->C->B->A) routes.
    """
    reasons: List[str] = []
    pool_addrs = list(pools.keys())
    if len(pool_addrs) != 3:
        reasons.append(f"POOL_COUNT_NOT_3: expected 3 distinct pools, got {len(pool_addrs)}")
        return False, [], reasons

    if len(set(pool_addrs)) != 3:
        reasons.append("REJECT_SHARED_POOL: pool addresses are not distinct")
        return False, [], reasons

    tokens_seen = set()
    for p in pools.values():
        tokens_seen.add(p.token0.lower())
        tokens_seen.add(p.token1.lower())

    if len(tokens_seen) != 3:
        reasons.append(f"TOKEN_COUNT_NOT_3: expected 3 unique tokens, got {len(tokens_seen)} ({sorted(list(tokens_seen))})")
        return False, [], reasons

    # Build adjacency: token -> neighbor_token -> pool_addr
    adj: Dict[str, Dict[str, str]] = {t: {} for t in tokens_seen}
    for p in pools.values():
        t0 = p.token0.lower()
        t1 = p.token1.lower()
        adj[t0][t1] = p.pool_address.lower()
        adj[t1][t0] = p.pool_address.lower()

    # Verify every token has exactly 2 neighbors
    for t, neighbors in adj.items():
        if len(neighbors) != 2:
            reasons.append(f"GRAPH_NOT_TRIANGULAR: token {t} has {len(neighbors)} neighbors (expected 2)")
            return False, [], reasons

    # Choose base token
    tokens_sorted = sorted(list(tokens_seen))
    if base_token_hint and base_token_hint.lower() in tokens_seen:
        base_tok = base_token_hint.lower()
    elif WETH_RH.lower() in tokens_seen:
        base_tok = WETH_RH.lower()
    else:
        base_tok = tokens_sorted[0]

    neighbors_of_base = sorted(list(adj[base_tok].keys()))
    tok_b = neighbors_of_base[0]
    tok_c = neighbors_of_base[1]

    # Verify connecting edge between tok_b and tok_c
    if tok_c not in adj[tok_b]:
        reasons.append(f"UNCLOSED_GRAPH: no pool connecting {tok_b} and {tok_c}")
        return False, [], reasons

    forward_route = {
        "direction": "FORWARD",
        "tokens": [base_tok, tok_b, tok_c, base_tok],
        "pools": [adj[base_tok][tok_b], adj[tok_b][tok_c], adj[tok_c][base_tok]],
    }
    reverse_route = {
        "direction": "REVERSE",
        "tokens": [base_tok, tok_c, tok_b, base_tok],
        "pools": [adj[base_tok][tok_c], adj[tok_c][tok_b], adj[tok_b][base_tok]],
    }

    return True, [forward_route, reverse_route], []


# ---------------------------------------------------------------------------
# Boundary Audit & Single-Leg / Three-Leg Finite Quote
# ---------------------------------------------------------------------------

def calculate_leg_boundary_input_limit(
    pool: DecodedPoolState,
    token_in: str,
    token_out: str,
) -> Tuple[int, int, bool, Optional[str]]:
    """
    Calculate maximum provable input for ONE leg strictly within the single current tick spacing.
    Enforces:
    - sqrt_price_x96 must be within canonical tick bounds: [sqrt(tick), sqrt(tick + 1)].
    - directional boundary tick must be within spacing range.
    - if sqrt_price_x96 already at or beyond boundary (just-crossed tick anomaly), conservatively reject with bound 0.
    Returns: (max_input_limit, target_boundary_tick, zero_for_one, rejection_reason)
    """
    token_in_norm = token_in.lower()
    token0_norm = pool.token0.lower()
    token1_norm = pool.token1.lower()

    if token_in_norm == token0_norm:
        zero_for_one = True
    elif token_in_norm == token1_norm:
        zero_for_one = False
    else:
        return 0, pool.tick, False, f"TOKEN_NOT_IN_POOL: {token_in} not in {pool.pool_address}"

    tick = pool.tick
    spacing = pool.tick_spacing
    liquidity = pool.liquidity
    fee_pips = pool.fee
    current_sqrt = pool.sqrt_price_x96

    if not pool.unlocked:
        return 0, tick, zero_for_one, "POOL_LOCKED"

    if liquidity <= 0 or current_sqrt <= 0:
        return 0, tick, zero_for_one, f"LIQUIDITY_OR_SQRT_NON_POSITIVE (L={liquidity}, sqrt={current_sqrt})"

    # Verify sqrt is within canonical tick bounds
    sqrt_at_tick = get_sqrt_ratio_at_tick(tick)
    sqrt_at_next = get_sqrt_ratio_at_tick(tick + 1)
    if not (sqrt_at_tick <= current_sqrt <= sqrt_at_next):
        return 0, tick, zero_for_one, (
            f"SQRT_OUTSIDE_CANONICAL_TICK_BOUNDS: sqrt={current_sqrt} not in [{sqrt_at_tick}, {sqrt_at_next}] at tick={tick}"
        )

    # Conservative single spacing boundary
    tick_lower = (tick // spacing) * spacing
    tick_upper = tick_lower + spacing

    if zero_for_one:
        # Price decreases downwards toward tick_lower
        target_tick = tick_lower
        target_sqrt = get_sqrt_ratio_at_tick(target_tick)
        # Boundary condition: if current_sqrt <= target_sqrt, already at/past boundary -> conservatively reject
        if current_sqrt <= target_sqrt:
            return 0, target_tick, zero_for_one, (
                f"BOUNDARY_TICK_AT_LIMIT: current_sqrt {current_sqrt} <= lower target_sqrt {target_sqrt} (cross-tick boundary state)"
            )
        amount_in_net = get_amount0_delta(target_sqrt, current_sqrt, liquidity, round_up=True)
    else:
        # Price increases upwards toward tick_upper
        target_tick = tick_upper
        target_sqrt = get_sqrt_ratio_at_tick(target_tick)
        # Boundary condition: if current_sqrt >= target_sqrt, already at/past boundary -> conservatively reject
        if current_sqrt >= target_sqrt:
            return 0, target_tick, zero_for_one, (
                f"BOUNDARY_TICK_AT_LIMIT: current_sqrt {current_sqrt} >= upper target_sqrt {target_sqrt} (cross-tick boundary state)"
            )
        amount_in_net = get_amount1_delta(current_sqrt, target_sqrt, liquidity, round_up=True)

    den = 1_000_000 - fee_pips
    fee_amt = (amount_in_net * fee_pips + den - 1) // den
    gross_limit = amount_in_net + fee_amt
    # Subtract 1 to ensure strictly staying within single tick spacing without hitting boundary
    safe_bound = max(0, gross_limit - 1)
    return safe_bound, target_tick, zero_for_one, None


def quote_single_leg(
    pool: DecodedPoolState,
    token_in: str,
    token_out: str,
    amount_in: int,
) -> Tuple[LegQuoteDetail, bool]:
    """
    Execute exact integer Uniswap V3 swap step within current tick spacing.
    Ensures real integer fees and amounts (non-negative, no overflow).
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
    target_tick = tick_lower if zero_for_one else tick_upper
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

    # Check initial boundary containment
    if zero_for_one and current_sqrt <= target_sqrt:
        # Already at lower bound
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
            boundary_crossed=True,
        ), True
    elif (not zero_for_one) and current_sqrt >= target_sqrt:
        # Already at upper bound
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
            boundary_crossed=True,
        ), True

    next_sqrt, in_used, out_amt, fee_amt = compute_swap_step(
        current_sqrt, target_sqrt, liquidity, amount_in, fee_pips, zero_for_one
    )

    # Validate integer non-negativity
    assert isinstance(in_used, int) and in_used >= 0, f"INVALID_AMOUNT_IN: {in_used}"
    assert isinstance(out_amt, int) and out_amt >= 0, f"INVALID_AMOUNT_OUT: {out_amt}"
    assert isinstance(fee_amt, int) and fee_amt >= 0, f"INVALID_FEE_AMOUNT: {fee_amt}"

    # If amount_in_used < amount_in or next_sqrt == target_sqrt, the swap reached or crossed boundary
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
    """Quote a 3-leg triangular route for up to 5 discrete finite sizes within the conservative bound."""
    direction = route["direction"]
    tokens = route["tokens"]
    pools = route["pools"]

    # Calculate leg 1 bound
    leg1_pool = pool_map[pools[0]]
    leg1_bound, target_b_tick, zfo, b_err = calculate_leg_boundary_input_limit(leg1_pool, tokens[0], tokens[1])

    summary = RouteQuoteSummary(
        direction=direction,
        token_path=tokens,
        pool_path=pools,
        first_leg_input_bound=leg1_bound,
    )

    if b_err is not None or leg1_bound <= 0:
        summary.is_degenerate = True
        summary.degeneracy_reason = f"MAX_PROVABLE_INPUT_BOUND_ZERO: {b_err or 'bound == 0'}"
        summary.verdict = f"DEGENERATE_BOUND_ZERO: {direction}; REASON={b_err or 'BOUND=0'}"
        summary.rejection_reason = b_err or "BOUNDARY_INPUT_BOUND_ZERO"
        return summary

    if custom_sizes is not None and len(custom_sizes) > 0:
        sizes = [s for s in custom_sizes if s > 0]
    else:
        if leg1_bound <= 5:
            sizes = list(range(1, leg1_bound + 1))
        else:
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

        final_out = curr_in if not crossed_any else None
        raw_remaining = final_out - in_size if not crossed_any else None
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

    success_count = sum(1 for s in size_results if s.status == "SUCCESS")
    prof_count = sum(1 for s in size_results if s.gross_profitable)
    neg_count = sum(1 for s in size_results if s.raw_remaining_tokens is not None and s.raw_remaining_tokens < 0)

    summary.verdict = (
        f"DIRECTION={direction}; EVALUATED={len(size_results)}; "
        f"SUCCESSFUL_WITHIN_BOUND={success_count}; PROFITABLE_SIZES={prof_count}; "
        f"NEGATIVE_REMAINING_SIZES={neg_count}; BOUND={leg1_bound}"
    )

    return summary


# ---------------------------------------------------------------------------
# Pipeline Orchestrator
# ---------------------------------------------------------------------------

def run_finite_quote_pipeline(
    actual_state_file: Optional[str] = None,
    synthetic_fixture_data: Optional[Dict[str, Any] | List[Any]] = None,
    diagnostic_plan_file: Optional[str] = None,
    base_token_hint: Optional[str] = None,
    out_dir: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Main finite quote pipeline orchestrator.
    If actual_state_file is not supplied or does not exist, and no synthetic fixture is given,
    strictly report NOT_RUN / None, DO NOT pretend 0 spread.
    """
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
        result_payload["status"] = "NOT_RUN"
        result_payload["actual_state_file_found"] = False
        result_payload["verdict"] = (
            f"ACTUAL_STATE_NOT_RUN: source file {actual_state_file} not found; "
            f"primary collection pending; NO_ASSUMED_ZERO_SPREAD"
        )
        return result_payload

    # Step 1: Parse RPC data
    decoded_pools, meta_info = parse_actual_rpc_data_generic(raw_input_data)
    result_payload["meta_parse_info"] = meta_info
    if meta_info["errors"]:
        result_payload["errors"].extend(meta_info["errors"])

    # If any non-standard fork error was found (e.g. feeProtocol > 255), explicitly reject
    has_fork_error = any("REJECT_NONSTANDARD_FORK" in err for err in meta_info["errors"])
    if has_fork_error:
        result_payload["status"] = "ERROR_NONSTANDARD_FORK"
        result_payload["verdict"] = (
            f"STATUS=ERROR_NONSTANDARD_FORK; FORK_REJECTED=feeProtocol exceeds uint8 limit; "
            f"ERRORS_COUNT={len(meta_info['errors'])}"
        )
        return result_payload

    if len(decoded_pools) != 3 or len(meta_info["errors"]) > 0:
        result_payload["status"] = "UNKNOWN_INCOMPLETE_OR_INVALID_POOLS"
        result_payload["verdict"] = (
            f"STATUS=UNKNOWN_INCOMPLETE_OR_INVALID_POOLS; DECODED_POOLS_COUNT={len(decoded_pools)}; "
            f"ERRORS_COUNT={len(meta_info['errors'])}"
        )
        return result_payload

    # Step 2: Validate topology dynamically from decoded pools
    valid_topo, cycle_routes, topo_errors = validate_topology_and_build_cycles(
        decoded_pools, base_token_hint=base_token_hint
    )
    if not valid_topo:
        result_payload["status"] = "UNKNOWN_TOPOLOGY_INVALID"
        result_payload["errors"].extend(topo_errors)
        result_payload["verdict"] = f"STATUS=UNKNOWN_TOPOLOGY_INVALID; REASONS={'; '.join(topo_errors)}"
        return result_payload

    # Step 3: Run three-leg quotes for both directions
    route_summaries = []
    for r in cycle_routes:
        summary = quote_three_leg_route(r, decoded_pools)
        route_summaries.append(summary)

    result_payload["routes"] = [asdict(s) for s in route_summaries]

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
        sum(1 for sz in s.evaluated_sizes if sz.raw_remaining_tokens is not None and sz.raw_remaining_tokens < 0)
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


# ---------------------------------------------------------------------------
# Synthetic Fixture Generation & Output Writing
# ---------------------------------------------------------------------------

def encode_slot0_hex(
    sqrt_price_x96: int,
    tick: int,
    obs_idx: int = 0,
    obs_card: int = 1,
    obs_card_next: int = 1,
    fee_protocol: int = 0,
    unlocked: bool = True,
) -> str:
    """Encode canonical 224-byte slot0 response."""
    w0 = f"{sqrt_price_x96:064x}"
    u_tick = tick if tick >= 0 else (1 << 256) + tick
    w1 = f"{u_tick:064x}"
    w2 = f"{obs_idx:064x}"
    w3 = f"{obs_card:064x}"
    w4 = f"{obs_card_next:064x}"
    w5 = f"{fee_protocol:064x}"
    w6 = f"{1 if unlocked else 0:064x}"
    return "0x" + w0 + w1 + w2 + w3 + w4 + w5 + w6


def make_standard_synthetic_fixture(tokens: List[str], pools: List[str]) -> List[Dict[str, Any]]:
    """Generate standard synthetic fixture for 3 pools matching the diagnostic plan."""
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
        slot0_hex = encode_slot0_hex(p["sqrt_price_x96"], p["tick"], unlocked=p["unlocked"])
        calls.append({
            "id": call_id,
            "jsonrpc": "2.0",
            "request": {"params": [{"to": pool_addr, "data": "0x3850c7bd"}, {"blockHash": block_hash, "requireCanonical": True}]},
            "response": {"id": call_id, "result": slot0_hex, "blockHash": block_hash},
            "meta": {"pool": pool_addr, "getter": "slot0"},
        })
        call_id += 1
        calls.append({
            "id": call_id,
            "jsonrpc": "2.0",
            "request": {"params": [{"to": pool_addr, "data": "0x1a686502"}, {"blockHash": block_hash, "requireCanonical": True}]},
            "response": {"id": call_id, "result": "0x" + f"{p['liquidity']:064x}", "blockHash": block_hash},
            "meta": {"pool": pool_addr, "getter": "liquidity"},
        })
        call_id += 1
        calls.append({
            "id": call_id,
            "jsonrpc": "2.0",
            "request": {"params": [{"to": pool_addr, "data": "0xddca3f43"}, {"blockHash": block_hash, "requireCanonical": True}]},
            "response": {"id": call_id, "result": "0x" + f"{p['fee']:064x}", "blockHash": block_hash},
            "meta": {"pool": pool_addr, "getter": "fee"},
        })
        call_id += 1
        calls.append({
            "id": call_id,
            "jsonrpc": "2.0",
            "request": {"params": [{"to": pool_addr, "data": "0xd0c93a7c"}, {"blockHash": block_hash, "requireCanonical": True}]},
            "response": {"id": call_id, "result": "0x" + f"{p['tick_spacing']:064x}", "blockHash": block_hash},
            "meta": {"pool": pool_addr, "getter": "tickSpacing"},
        })
        call_id += 1
        calls.append({
            "id": call_id,
            "jsonrpc": "2.0",
            "request": {"params": [{"to": pool_addr, "data": "0x0dfe1681"}, {"blockHash": block_hash, "requireCanonical": True}]},
            "response": {"id": call_id, "result": "0x" + p["token0"].replace("0x", "").zfill(64), "blockHash": block_hash},
            "meta": {"pool": pool_addr, "getter": "token0"},
        })
        call_id += 1
        calls.append({
            "id": call_id,
            "jsonrpc": "2.0",
            "request": {"params": [{"to": pool_addr, "data": "0xd21220a7"}, {"blockHash": block_hash, "requireCanonical": True}]},
            "response": {"id": call_id, "result": "0x" + p["token1"].replace("0x", "").zfill(64), "blockHash": block_hash},
            "meta": {"pool": pool_addr, "getter": "token1"},
        })
        call_id += 1
    return calls


def write_outputs(payload: Dict[str, Any], out_dir: str, synthetic_payload: Optional[Dict[str, Any]] = None) -> None:
    """Write outputs to out_dir, strictly separating actual and synthetic payloads."""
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
        "errors_count": len(payload.get("errors", [])),
    }
    with open(status_path, "w", encoding="utf-8") as f:
        json.dump(status_data, f, indent=2)

    if synthetic_payload is not None:
        with open(synth_path, "w", encoding="utf-8") as f:
            json.dump(synthetic_payload, f, indent=2)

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
        f"- **Errors Count**: `{len(payload.get('errors', []))}`",
        f"- **Tax/Gas Disclaimer**: `{payload['tax_gas_disclaimer']}`",
        f"- **Execution Disclaimer**: `{payload['executor_fillable_disclaimer']}`",
        "",
    ]

    if payload["errors"]:
        lines.append("### Errors Encounted During Parsing/Verification")
        for err in payload["errors"]:
            lines.append(f"- `{err}`")
        lines.append("")

    if not payload.get("routes"):
        lines.append("> [!NOTE]")
        lines.append(f"> 状态记录为 `{payload['status']}`。若原件缺失输出 NOT_RUN；若非标准 Fork 明确拒绝认证标准 ABI。不假定 0 价差。")
        lines.append("")
    else:
        lines.append("### Evaluated Actual Routes Breakdown")
        for r in payload["routes"]:
            lines.append(f"#### Route Direction: {r['direction']}")
            lines.append(f"- **Token Path**: `{' -> '.join(r['token_path'])}`")
            lines.append(f"- **Pool Path**: `{' -> '.join(r['pool_path'])}`")
            lines.append(f"- **First Leg Input Bound (not a whole-route bound)**: `{r['first_leg_input_bound']}`")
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
            lines.append(f"- **First Leg Input Bound (not a whole-route bound)**: `{r['first_leg_input_bound']}`")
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
    parser.add_argument(
        "--diagnostic-plan",
        type=str,
        default="/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T010_tripackets/primary_corrected_21rpc_fixedhash_diagnostic_plan.json",
        help="Path to diagnostic plan JSON",
    )
    parser.add_argument("--synthetic-fixture", type=str, default=None, help="Path to synthetic fixture JSON")
    parser.add_argument(
        "--out-dir",
        type=str,
        default="/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T010_trifinitequote",
        help="Path to output directory",
    )
    parser.add_argument("--base-token", type=str, default=None, help="Optional base token address")
    args = parser.parse_args()

    actual_file = args.actual_state_file
    if actual_file is None:
        # Default priority: standard actual state first, then old fork actual state
        cand_standard = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T010_primary_current_tri_standard_state_actual.json"
        cand_out_std = os.path.join(args.out_dir, "T010_primary_current_tri_standard_state_actual.json")
        cand_out_old = os.path.join(args.out_dir, "T010_primary_current_tri_state_actual.json")
        if os.path.exists(cand_out_std):
            actual_file = cand_out_std
        elif os.path.exists(cand_standard):
            actual_file = cand_standard
        elif os.path.exists(cand_out_old):
            actual_file = cand_out_old

    synth_data = None
    if args.synthetic_fixture and os.path.exists(args.synthetic_fixture):
        with open(args.synthetic_fixture, "r", encoding="utf-8") as f:
            synth_data = json.load(f)

    payload = run_finite_quote_pipeline(
        actual_state_file=actual_file,
        synthetic_fixture_data=synth_data,
        diagnostic_plan_file=args.diagnostic_plan,
        base_token_hint=args.base_token,
        out_dir=args.out_dir,
    )

    # Always generate and record synthetic baseline table alongside for independent comparison
    synth_tokens = [
        "0x5fc5360d0400a0fd4f2af552add042d716f1d168",
        "0x9b23573b156b52565012f5ce02cdf60afbaa70be",
        "0xcef9027c7d6985b85f0ba431125073529a947a68",
    ]
    synth_pools = [
        "0x6bbaaa39eaa3dd49a8d2721798b120f2f25cdff0",
        "0x9b977d504d94cf1efbee30531392545fa55349ab",
        "0xcec34dbf52dbea7b78204c0cb2e7277335b8a5f3",
    ]
    standard_synth_calls = make_standard_synthetic_fixture(synth_tokens, synth_pools)
    synthetic_payload = run_finite_quote_pipeline(
        actual_state_file=None,
        synthetic_fixture_data=standard_synth_calls,
        diagnostic_plan_file=args.diagnostic_plan,
        base_token_hint=args.base_token,
        out_dir=args.out_dir,
    )

    write_outputs(payload, args.out_dir, synthetic_payload=synthetic_payload)
    print(
        json.dumps(
            {
                "status": payload["status"],
                "verdict": payload["verdict"],
                "actual_state_file_found": payload["actual_state_file_found"],
                "data_mode": payload["data_mode"],
                "errors_count": len(payload.get("errors", [])),
                "has_synthetic_table": True,
            },
            indent=2,
        )
    )

    return 0


if __name__ == "__main__":
    sys.exit(main())
