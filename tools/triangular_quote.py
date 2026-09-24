#!/usr/bin/env python3
"""
tools/triangular_quote.py: Precision Quoting for Triangular Arbitrage (Q1)

Performs stratified sampling on TRIANGULAR_Q0 candidates by peak_excess_bps.
Executes precision eth_call simulations against TriangularQuoter deployed via
state override on open_block block_hash:
- Uses AlchemyAuditClient with strict call budget (--max-calls, default 200).
- Stratified sampling with --sample (default 200).
- Encodes quoteTriangular(address[3],bytes[3],address[3],uint256[]) calls.
- Decodes outputs and computes Q1 net profit (gross profit - gas_cost_usdg).
- Classifies status consistently with two-pool radar:
  QUOTED, QUOTER_REVERT, UNSUPPORTED_*, UNPRICED_TOKEN_PAIR, BUDGET_EXHAUSTED.
- Emits reports/audit8/TRIANGULAR_Q1.json.
"""

from __future__ import annotations

import argparse
import gzip
import json
import math
import os
import random
import subprocess
import sys
import time
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools.alchemy_audit_client import AlchemyAuditClient
from tools.radar_full_scanner import (
    AMOUNT_GRID_USDG,
    POOL_WETH_USDG,
    REGISTRY_FILE,
    STATE_OVERRIDE_ADDR,
    USDC_ADDR,
    USDG_ADDR,
    WETH_ADDR,
    compute_distribution,
    decode_revert_error_selector,
    encode_v4_pool_key_bytes,
    normalize_token_addr,
)
from tools.solc_resolver import resolve_solc
from tools.triangular_scanner import (
    STRATA_DEFINITIONS,
    StratifiedReservoirSampler,
    TopKTracker,
)

DEFAULT_Q0_PATH = ROOT / "reports" / "audit8" / "TRIANGULAR_Q0.json"
DEFAULT_Q1_PATH = ROOT / "reports" / "audit8" / "TRIANGULAR_Q1.json"
TRIANGULAR_QUOTER_SOL = ROOT / "contracts" / "TriangularQuoter.sol"

_TRI_BYTECODE_CACHE: Optional[str] = None


def ceil32(n: int) -> int:
    return ((n + 31) // 32) * 32


def get_triangular_quoter_bytecode(sol_file: Optional[Path] = None) -> str:
    """Compiles TriangularQuoter.sol with solc --optimize --bin-runtime."""
    global _TRI_BYTECODE_CACHE
    if _TRI_BYTECODE_CACHE is not None:
        return _TRI_BYTECODE_CACHE

    target_sol = sol_file or TRIANGULAR_QUOTER_SOL
    if not target_sol.exists():
        raise FileNotFoundError(f"Contract file not found at {target_sol}")

    solc_bin = resolve_solc()
    out = subprocess.check_output(
        [solc_bin, "--optimize", "--bin-runtime", str(target_sol)],
        stderr=subprocess.PIPE,
    ).decode("utf-8")

    marker = "TriangularQuoter =======\nBinary of the runtime part:\n"
    if marker not in out:
        raise ValueError(f"Could not locate TriangularQuoter runtime binary in solc output:\n{out[:500]}")

    bin_hex = "0x" + out.split(marker)[1].split("\n")[0].strip()
    _TRI_BYTECODE_CACHE = bin_hex
    return _TRI_BYTECODE_CACHE


def sanitize_pool_address(pool: str, pool_key: bytes = b"") -> str:
    """
    Sanitizes pool address for EVM calldata address types:
    - If poolKey >= 160 (Uniswap V4) or pool string length > 40 hex chars (poolId bytes32):
      Returns 20-byte dummy zero address (left-padded with 24 zeros = 64 hex chars).
      This prevents Solidity 0.8+ ABI decoder from reverting on non-zero higher 12 bytes.
    - Otherwise, returns 20-byte address left-padded with 24 zeros.
    """
    clean = pool.lower().replace("0x", "")
    if len(pool_key) >= 160 or len(clean) > 40:
        return "0" * 64
    return clean[-40:].zfill(64)


def sanitize_token_address(token: str) -> str:
    """Sanitizes 20-byte token address, left-padded with 24 zeros to 32 bytes."""
    clean = token.lower().replace("0x", "")
    return clean[-40:].zfill(64)


def encode_quote_triangular(
    pools: List[str],
    keys: List[bytes],
    tokens: List[str],
    amounts_in: List[int],
) -> str:
    """
    Encodes quoteTriangular(address[3],bytes[3],address[3],uint256[])
    Selector: 0x9710c1c0
    Head layout: 8 words (3 pools, 1 offset_keys, 3 tokens, 1 offset_amounts) = 256 bytes (0x100).
    Note: For V4 pools (poolId 32 bytes), passes 20-byte dummy address(0) to avoid dirty bits.
    """
    if len(pools) != 3 or len(keys) != 3 or len(tokens) != 3:
        raise ValueError("quoteTriangular requires exactly 3 pools, 3 keys, and 3 tokens")

    selector = "0x9710c1c0"
    head_size = 8 * 32  # 256
    offset_keys = head_size

    # poolKeys layout (3 dynamic elements):
    # 3 offset words pointing to each bytes element from start of poolKeys block
    k_head_size = 3 * 32
    k_off0 = k_head_size
    k_off1 = k_off0 + 32 + ceil32(len(keys[0]))
    k_off2 = k_off1 + 32 + ceil32(len(keys[1]))
    k_total_size = k_off2 + 32 + ceil32(len(keys[2]))

    offset_amounts = offset_keys + k_total_size

    head: List[str] = []
    for i, p in enumerate(pools):
        head.append(sanitize_pool_address(p, keys[i]))
    head.append(hex(offset_keys)[2:].zfill(64))
    for t in tokens:
        head.append(sanitize_token_address(t))
    head.append(hex(offset_amounts)[2:].zfill(64))

    # poolKeys block
    k_block: List[str] = [
        hex(k_off0)[2:].zfill(64),
        hex(k_off1)[2:].zfill(64),
        hex(k_off2)[2:].zfill(64),
    ]
    for k in keys:
        k_block.append(hex(len(k))[2:].zfill(64))
        pad = ceil32(len(k))
        k_block.append(k.hex().ljust(pad * 2, "0"))

    # amountsIn block
    amt_block: List[str] = [hex(len(amounts_in))[2:].zfill(64)]
    for a in amounts_in:
        amt_block.append(hex(a)[2:].zfill(64))

    return selector + "".join(head) + "".join(k_block) + "".join(amt_block)


def decode_quote_triangular_calldata(calldata_hex: str) -> Dict[str, Any]:
    """
    ABI-decodes quoteTriangular calldata into its components:
    (pools, poolKeys, tokens, amountsIn).
    Used for roundtrip ABI validation.
    """
    clean = calldata_hex.strip()
    if clean.startswith("0x"):
        clean = clean[2:]
    if len(clean) < 8 + 8 * 64:
        raise ValueError("Calldata too short for quoteTriangular")

    sel = clean[:8]
    data = bytes.fromhex(clean[8:])

    pools = [
        "0x" + data[0:32][-20:].hex(),
        "0x" + data[32:64][-20:].hex(),
        "0x" + data[64:96][-20:].hex(),
    ]
    off_keys = int.from_bytes(data[96:128], "big")
    tokens = [
        "0x" + data[128:160][-20:].hex(),
        "0x" + data[160:192][-20:].hex(),
        "0x" + data[192:224][-20:].hex(),
    ]
    off_amts = int.from_bytes(data[224:256], "big")

    k_data = data[off_keys:]
    k_offs = [
        int.from_bytes(k_data[0:32], "big"),
        int.from_bytes(k_data[32:64], "big"),
        int.from_bytes(k_data[64:96], "big"),
    ]
    keys: List[bytes] = []
    for ko in k_offs:
        k_len = int.from_bytes(k_data[ko : ko + 32], "big")
        keys.append(k_data[ko + 32 : ko + 32 + k_len])

    a_data = data[off_amts:]
    num_amts = int.from_bytes(a_data[0:32], "big")
    amounts_in = [
        int.from_bytes(a_data[32 + i * 32 : 32 + (i + 1) * 32], "big")
        for i in range(num_amts)
    ]

    return {
        "selector": "0x" + sel,
        "pools": pools,
        "pool_keys": keys,
        "tokens": tokens,
        "amounts_in": amounts_in,
    }


def encode_quote_leg(
    pool: str,
    pool_key: bytes,
    token_in: str,
    amount_in: int,
) -> str:
    """
    Encodes quoteLeg(address,bytes,address,uint256)
    Selector: 0x35932396
    Head: 4 words = 128 bytes (0x80)
    """
    selector = "0x35932396"
    clean_p = sanitize_pool_address(pool, pool_key)
    offset_key = 4 * 32  # 128 = 0x80
    clean_tok = sanitize_token_address(token_in)
    amt_hex = hex(amount_in)[2:].zfill(64)

    head = clean_p + hex(offset_key)[2:].zfill(64) + clean_tok + amt_hex

    pad = ceil32(len(pool_key))
    k_len = hex(len(pool_key))[2:].zfill(64)
    k_data = pool_key.hex().ljust(pad * 2, "0")

    return selector + head + k_len + k_data


def decode_quote_leg_calldata(calldata_hex: str) -> Dict[str, Any]:
    """
    ABI-decodes quoteLeg calldata: (pool, poolKey, tokenIn, amountIn).
    """
    clean = calldata_hex.strip()
    if clean.startswith("0x"):
        clean = clean[2:]
    if len(clean) < 8 + 4 * 64:
        raise ValueError("Calldata too short for quoteLeg")

    sel = clean[:8]
    data = bytes.fromhex(clean[8:])

    pool = "0x" + data[0:32][-20:].hex()
    off_key = int.from_bytes(data[32:64], "big")
    token_in = "0x" + data[64:96][-20:].hex()
    amount_in = int.from_bytes(data[96:128], "big")

    k_len = int.from_bytes(data[off_key : off_key + 32], "big")
    pool_key = data[off_key + 32 : off_key + 32 + k_len]

    return {
        "selector": "0x" + sel,
        "pool": pool,
        "pool_key": pool_key,
        "token_in": token_in,
        "amount_in": amount_in,
    }


def decode_quote_leg_result(result_hex: str) -> Optional[Dict[str, Any]]:
    """
    Decodes quoteLeg return data: (uint256 amountOut, uint8 modelFamily)
    """
    clean = (result_hex or "").strip()
    if clean.startswith("0x"):
        clean = clean[2:]
    if len(clean) < 2 * 64:
        return None
    raw_b = bytes.fromhex(clean)
    amt_out = int.from_bytes(raw_b[0:32], "big")
    model_family = int.from_bytes(raw_b[32:64], "big")
    return {
        "amount_out": amt_out,
        "model_family": model_family,
    }


def decode_triangular_revert(revert_hex: str) -> Dict[str, Any]:
    """
    Decodes revert data from TriangularQuoter or UniversalOpportunityQuoter.
    Handles:
    - LegQuoteFailed(uint8 legIndex, address pool, bytes reason) (0x067010ff)
    - ZeroLegOutput(uint8 legIndex, address pool) (0x723eae2e)
    - NoValidQuotes() (0x096ea66a)
    - Error(string) (0x08c379a0)
    - Panic(uint256) (0x4e487b71)
    - Uniswap V4 and V3 standard errors
    - Empty revert / 0x
    """
    clean = (revert_hex or "").strip().lower()
    if clean.startswith("0x"):
        clean = clean[2:]
    if not clean:
        return {"error_type": "EMPTY_REVERT_OR_ZERO_DELTA", "summary": "EMPTY_REVERT_OR_ZERO_DELTA"}

    if len(clean) < 8:
        return {"error_type": "MALFORMED_REVERT", "summary": f"MALFORMED_REVERT({clean})"}

    sel = "0x" + clean[:8]

    if sel == "0x067010ff":  # LegQuoteFailed(uint8,address,bytes)
        try:
            data = bytes.fromhex(clean[8:])
            leg = int.from_bytes(data[0:32], "big")
            pool = "0x" + data[32:64][-20:].hex()
            off_reason = int.from_bytes(data[64:96], "big")
            r_len = int.from_bytes(data[off_reason : off_reason + 32], "big")
            r_bytes = data[off_reason + 32 : off_reason + 32 + r_len]
            inner_dec = decode_triangular_revert(r_bytes.hex()) if r_bytes else {"error_type": "EMPTY_INNER_REVERT", "summary": "EMPTY_INNER_REVERT"}
            return {
                "error_type": "LegQuoteFailed",
                "leg_index": leg,
                "pool": pool,
                "inner_reason_hex": "0x" + r_bytes.hex(),
                "inner_decoded": inner_dec,
                "summary": f"LegQuoteFailed(leg={leg}, pool={pool}, inner={inner_dec.get('summary')})",
            }
        except Exception as e:
            return {"error_type": "LegQuoteFailed_MALFORMED", "summary": f"LegQuoteFailed_MALFORMED({e})"}

    if sel == "0x723eae2e":  # ZeroLegOutput(uint8,address)
        try:
            data = bytes.fromhex(clean[8:])
            leg = int.from_bytes(data[0:32], "big")
            pool = "0x" + data[32:64][-20:].hex()
            return {
                "error_type": "ZeroLegOutput",
                "leg_index": leg,
                "pool": pool,
                "summary": f"ZeroLegOutput(leg={leg}, pool={pool})",
            }
        except Exception as e:
            return {"error_type": "ZeroLegOutput_MALFORMED", "summary": f"ZeroLegOutput_MALFORMED({e})"}

    if sel == "0x096ea66a":  # NoValidQuotes()
        return {"error_type": "NoValidQuotes", "summary": "NoValidQuotes()"}

    if sel == "0x08c379a0":  # Error(string)
        try:
            data = bytes.fromhex(clean[8:])
            off = int.from_bytes(data[0:32], "big")
            s_len = int.from_bytes(data[off : off + 32], "big")
            s_bytes = data[off + 32 : off + 32 + s_len]
            msg = s_bytes.decode("utf-8", errors="replace")
            return {"error_type": "Error(string)", "message": msg, "summary": f"Error({msg})"}
        except Exception as e:
            return {"error_type": "Error_MALFORMED", "summary": f"Error_MALFORMED({e})"}

    if sel == "0x4e487b71":  # Panic(uint256)
        try:
            data = bytes.fromhex(clean[8:])
            code = int.from_bytes(data[0:32], "big")
            return {"error_type": "Panic(uint256)", "code": code, "summary": f"Panic(0x{code:02x})"}
        except Exception as e:
            return {"error_type": "Panic_MALFORMED", "summary": f"Panic_MALFORMED({e})"}

    known_sel_map = {
        "0x00b95574": "V4QuoteDelta(int128,int128)",
        "0x8a924467": "PriceLimitAlreadyExceeded(uint160,uint160)",
        "0x356680b7": "PoolNotInitialized()",
        "0x3b1c6762": "TickSpacingTooLarge(int24)",
        "0x6e2df401": "CurrenciesOutOfOrderOrEqual(address,address)",
        "0xb252496a": "HookReverted(address,bytes)",
        "0xb03b7156": "FeeTooLarge(uint24)",
        "0x3f5b08ef": "InvalidTickSpacing(int24)",
    }
    if sel in known_sel_map:
        return {"error_type": known_sel_map[sel], "summary": known_sel_map[sel]}

    return {"error_type": f"UNKNOWN_{sel}", "summary": f"UNKNOWN_{sel}"}


def decode_triangular_result(result_hex: str) -> Optional[Dict[str, Any]]:
    """
    Decodes TriangularQuoter return values:
    (uint256[] amountsOut, uint256 bestAmountIn, uint256 bestAmountOut, int256 bestGrossProfit)
    """
    clean = (result_hex or "").strip()
    if clean.startswith("0x"):
        clean = clean[2:]
    if len(clean) < 4 * 64:
        return None

    raw_b = bytes.fromhex(clean)
    off_outs = int.from_bytes(raw_b[0:32], "big")
    best_amt_in = int.from_bytes(raw_b[32:64], "big")
    best_amt_out = int.from_bytes(raw_b[64:96], "big")
    best_gross = int.from_bytes(raw_b[96:128], "big", signed=True)

    amounts_out: List[int] = []
    if off_outs + 32 <= len(raw_b):
        num_outs = int.from_bytes(raw_b[off_outs : off_outs + 32], "big")
        for i in range(num_outs):
            start = off_outs + 32 + i * 32
            if start + 32 <= len(raw_b):
                amounts_out.append(int.from_bytes(raw_b[start : start + 32], "big"))

    return {
        "amounts_out": amounts_out,
        "best_amount_in": best_amt_in,
        "best_amount_out": best_amt_out,
        "best_gross_profit": best_gross,
    }


def stratified_sample_triangular(
    episodes: List[Dict[str, Any]],
    target_sample_size: int = 200,
    random_seed: int = 42,
) -> List[Dict[str, Any]]:
    """
    Performs stratified sampling on episodes prioritizing all strata:
    - Buckets episodes into standard strata (STRATA_DEFINITIONS: stratum_4 down to stratum_0).
    - Sorts each stratum by peak_excess_bps descending.
    - Interleaves candidates round-robin across strata (S4, S3, S2, S1, S0, S4, ...).
    - Ensures budget is NOT monopolized by head stratum, allowing calls to be distributed
      evenly across all available strata before budget exhaustion.
    """
    if not episodes:
        return []

    def _get_stratum_name(excess: float) -> str:
        for s in STRATA_DEFINITIONS:
            if s["min_bps"] <= excess < s["max_bps"]:
                return s["name"]
        return STRATA_DEFINITIONS[-1]["name"]

    buckets: Dict[str, List[Dict[str, Any]]] = {s["name"]: [] for s in STRATA_DEFINITIONS}
    for ep in episodes:
        s_name = _get_stratum_name(float(ep.get("peak_excess_bps", 0.0)))
        buckets[s_name].append(dict(ep))

    # Sort each stratum descending by peak_excess_bps
    for s_name in buckets:
        buckets[s_name].sort(key=lambda x: x.get("peak_excess_bps", 0.0), reverse=True)

    # Round-robin interleaved sampling from highest excess stratum down to lowest
    active_strata = [s["name"] for s in reversed(STRATA_DEFINITIONS) if buckets[s["name"]]]
    sampled: List[Dict[str, Any]] = []
    idx = 0
    while len(sampled) < target_sample_size and any(idx < len(buckets[k]) for k in active_strata):
        for k in active_strata:
            if idx < len(buckets[k]):
                sampled.append(buckets[k][idx])
                if len(sampled) >= target_sample_size:
                    break
        idx += 1

    return sampled


def execute_triangular_quotes(
    client: AlchemyAuditClient,
    episodes: List[Dict[str, Any]],
    resolved_pools: Dict[str, Any],
    max_calls: int = 200,
    sample_size: int = 200,
    median_gas_used: int = 550000,
    quoter_bytecode: Optional[str] = None,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """
    Executes precision on-chain triangular quotes via state override.
    Enforces strict max_calls budget cutoff across all eth_call invocations.
    """
    sampled = stratified_sample_triangular(episodes, target_sample_size=sample_size)
    bin_hex = quoter_bytecode or get_triangular_quoter_bytecode()
    state_override = {STATE_OVERRIDE_ADDR: {"code": bin_hex}}

    block_hash_cache: Dict[int, Tuple[str, int]] = {}
    price_cache: Dict[str, float] = {}

    quoted_results: List[Dict[str, Any]] = []
    status_counts: Dict[str, int] = defaultdict(int)
    net_profits: List[float] = []
    net_positive_count = 0
    total_calls_made = 0

    for idx, cand in enumerate(sampled):
        cand_res = dict(cand)

        # Budget exhaustion check
        if total_calls_made >= max_calls:
            cand_res["status"] = "BUDGET_EXHAUSTED"
            cand_res["gross_profit_usdg"] = None
            cand_res["net_profit_usdg"] = None
            cand_res["is_net_positive"] = False
            status_counts["BUDGET_EXHAUSTED"] += 1
            quoted_results.append(cand_res)
            continue

        b_num = cand.get("open_block", 0)
        c_pools = cand.get("pools", [])
        c_tokens = cand.get("cycle_tokens", [])

        if len(c_pools) != 3 or len(c_tokens) != 3:
            cand_res["status"] = "UNSUPPORTED_FORMAT"
            cand_res["reason"] = f"Expected 3 pools and 3 tokens, got {len(c_pools)} and {len(c_tokens)}"
            status_counts["UNSUPPORTED_FORMAT"] += 1
            quoted_results.append(cand_res)
            continue

        # Check pool resolution and pool keys
        pool_metas = [resolved_pools.get(p.lower()) for p in c_pools]
        if any(m is None for m in pool_metas):
            cand_res["status"] = "UNSUPPORTED_POOL"
            cand_res["reason"] = "One or more pools in cycle not resolved in registry"
            status_counts["UNSUPPORTED_POOL"] += 1
            quoted_results.append(cand_res)
            continue

        pool_keys: List[bytes] = []
        unsupported_key = False
        for m in pool_metas:
            if m.get("is_v4"):
                pk = encode_v4_pool_key_bytes(m)
                if not pk or len(pk) < 160:
                    unsupported_key = True
                    break
                pool_keys.append(pk)
            elif m.get("is_v3") or "v3" in m.get("venue", ""):
                pool_keys.append(b"")
            else:
                # V2 with feeBps
                fb = int(m.get("fee_bps", 30))
                pool_keys.append(fb.to_bytes(32, "big"))

        if unsupported_key:
            cand_res["status"] = "UNSUPPORTED_POOL_KEY"
            cand_res["reason"] = "Failed to encode pool key for pool in cycle"
            status_counts["UNSUPPORTED_POOL_KEY"] += 1
            quoted_results.append(cand_res)
            continue

        # Resolve blockHash and baseFee
        if b_num in block_hash_cache:
            b_hash, base_fee = block_hash_cache[b_num]
        else:
            if total_calls_made >= max_calls:
                cand_res["status"] = "BUDGET_EXHAUSTED"
                status_counts["BUDGET_EXHAUSTED"] += 1
                quoted_results.append(cand_res)
                continue

            blk_info = client.get_block_by_number(b_num)
            total_calls_made += 1
            if not blk_info or "hash" not in blk_info:
                cand_res["status"] = "BLOCK_UNAVAILABLE"
                status_counts["BLOCK_UNAVAILABLE"] += 1
                quoted_results.append(cand_res)
                continue
            b_hash = blk_info["hash"]
            base_fee = int(blk_info.get("baseFeePerGas", "0x0"), 16)
            block_hash_cache[b_num] = (b_hash, base_fee)

        # Resolve ETH price
        if b_hash in price_cache:
            eth_price = price_cache[b_hash]
        else:
            if total_calls_made >= max_calls:
                eth_price = 2750.0
            else:
                slot0_call = client.eth_call(POOL_WETH_USDG, "0x3850c7bd", {"blockHash": b_hash})
                total_calls_made += 1
                if slot0_call.get("ok") and slot0_call.get("result") and len(slot0_call["result"]) >= 66:
                    sqrt_p = int(slot0_call["result"][2:66], 16)
                    if sqrt_p > 0:
                        eth_price = ((sqrt_p**2) / (2**192)) * 10**12
                    else:
                        eth_price = 2750.0
                else:
                    eth_price = 2750.0
            if eth_price <= 0:
                eth_price = 2750.0
            price_cache[b_hash] = eth_price

        # Gas cost in USDG
        gas_cost_usdg = (median_gas_used * base_fee / 1e18) * eth_price
        cand_res["block_hash"] = b_hash
        cand_res["gas_cost_usdg"] = round(gas_cost_usdg, 6)

        # Determine quote token from start token tokens[0]
        norm_start_tok = normalize_token_addr(c_tokens[0])
        if norm_start_tok == USDG_ADDR:
            amounts_in = [s * 10**6 for s in AMOUNT_GRID_USDG]
            quote_denom = "USDG"
        elif norm_start_tok == USDC_ADDR:
            amounts_in = [s * 10**6 for s in AMOUNT_GRID_USDG]
            quote_denom = "USDC"
        elif norm_start_tok == WETH_ADDR:
            amounts_in = [int((s / eth_price) * 10**18) for s in AMOUNT_GRID_USDG]
            quote_denom = "WETH"
        else:
            cand_res["status"] = "UNPRICED_TOKEN_PAIR"
            cand_res["reason"] = f"Loop start token {norm_start_tok} is not USDG, USDC, or WETH"
            status_counts["UNPRICED_TOKEN_PAIR"] += 1
            quoted_results.append(cand_res)
            continue

        calldata = encode_quote_triangular(
            pools=c_pools,
            keys=pool_keys,
            tokens=c_tokens,
            amounts_in=amounts_in,
        )

        if total_calls_made >= max_calls:
            cand_res["status"] = "BUDGET_EXHAUSTED"
            status_counts["BUDGET_EXHAUSTED"] += 1
            quoted_results.append(cand_res)
            continue

        res = client.call_raw(
            "eth_call",
            [{"to": STATE_OVERRIDE_ADDR, "data": calldata, "gas": "0x1c9c380"}, {"blockHash": b_hash}, state_override],
        )
        total_calls_made += 1

        dec = decode_triangular_result(res.get("result", "")) if res.get("ok") else None

        if not dec or dec["best_amount_in"] == 0:
            cand_res["status"] = "QUOTER_REVERT"
            cand_res["gross_profit_usdg"] = None
            cand_res["net_profit_usdg"] = None
            cand_res["is_net_positive"] = False

            revert_raw = ""
            if isinstance(res.get("error"), dict):
                revert_raw = res["error"].get("data") or res["error"].get("message") or ""
            elif isinstance(res.get("error"), str):
                revert_raw = res["error"]
            if not revert_raw and res.get("result") and isinstance(res.get("result"), str) and res["result"] != "0x":
                revert_raw = res["result"]

            cand_res["quoter_revert_data"] = revert_raw
            dec_err = decode_triangular_revert(revert_raw)
            cand_res["quoter_error"] = dec_err.get("summary") or dec_err.get("error_type") or "EMPTY_REVERT_DATA"
            cand_res["quoter_error_detail"] = dec_err
            status_counts["QUOTER_REVERT"] += 1
        else:
            cand_res["quoter_revert_data"] = None
            cand_res["quoter_error"] = None
            status_counts["QUOTED"] += 1

            amt_in_raw = dec["best_amount_in"]
            gross_raw = dec["best_gross_profit"]
            if quote_denom in ("USDG", "USDC"):
                optimal_size_usdg = amt_in_raw / 1e6
                gross_usdg = gross_raw / 1e6
            else:
                optimal_size_usdg = round((amt_in_raw / 1e18) * eth_price, 2)
                gross_usdg = (gross_raw / 1e18) * eth_price

            net_usdg = gross_usdg - gas_cost_usdg
            net_profits.append(net_usdg)

            cand_res["status"] = "QUOTED"
            cand_res["optimal_size_usdg"] = round(optimal_size_usdg, 2)
            cand_res["amounts_out_raw"] = dec["amounts_out"]
            cand_res["best_amount_out_raw"] = dec["best_amount_out"]
            cand_res["gross_profit_usdg"] = round(gross_usdg, 6)
            cand_res["net_profit_usdg"] = round(net_usdg, 6)
            cand_res["is_net_positive"] = (net_usdg > 0)
            if net_usdg > 0:
                net_positive_count += 1

        quoted_results.append(cand_res)

    summary_stats = {
        "total_sampled": len(sampled),
        "total_calls_made": total_calls_made,
        "max_calls_budget": max_calls,
        "status_distribution": dict(status_counts),
        "quoted_count": status_counts.get("QUOTED", 0),
        "revert_count": status_counts.get("QUOTER_REVERT", 0),
        "unsupported_count": sum(v for k, v in status_counts.items() if k.startswith("UNSUPPORTED")),
        "net_positive_count": net_positive_count,
        "net_positive_ratio": round(net_positive_count / max(1, len(sampled)), 4),
        "net_profit_distribution": compute_distribution(net_profits),
    }

    return quoted_results, summary_stats


def debug_episode_flow(
    client: AlchemyAuditClient,
    episode_id: str,
    episodes: List[Dict[str, Any]],
    resolved_pools: Dict[str, Any],
    quoter_bytecode: Optional[str] = None,
    out_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """
    Step-by-step diagnostic execution for --debug-episode mode:
    Total calls <= 20 (typically 4 to 6 calls).
    Executes in sequence:
      (a) quoteLeg(leg 1, min_amount)
      (b) quoteLeg(leg 2, output of a)
      (c) quoteLeg(leg 3, output of b)
      (d) quoteTriangular(full loop)
    Prints calldata (first 200 chars), raw result/revert, decoded result for each step.
    Writes full diagnostic log to JSON.
    """
    cand = next((e for e in episodes if e.get("episode_id") == episode_id), None)
    if not cand:
        raise ValueError(f"Episode {episode_id} not found in candidate episodes")

    print(f"\n==================================================")
    print(f"[*] DIAGNOSTIC DEBUG MODE FOR EPISODE: {episode_id}")
    print(f"==================================================")
    print(f"  Direction: {cand.get('direction', 'UNKNOWN')}")
    print(f"  Block: {cand.get('open_block')}")
    print(f"  Pools: {cand.get('pools')}")
    print(f"  Tokens: {cand.get('cycle_tokens')}")

    bin_hex = quoter_bytecode or get_triangular_quoter_bytecode()
    state_override = {STATE_OVERRIDE_ADDR: {"code": bin_hex}}

    b_num = cand.get("open_block", 0)
    b_hash = cand.get("block_hash")
    if not b_hash:
        blk = client.get_block_by_number(b_num)
        b_hash = blk.get("hash") if blk else "0x0"

    # Price resolution for start amount
    eth_price = 2750.0
    slot0_call = client.eth_call(POOL_WETH_USDG, "0x3850c7bd", {"blockHash": b_hash})
    if slot0_call.get("ok") and slot0_call.get("result") and len(slot0_call["result"]) >= 66:
        sqrt_p = int(slot0_call["result"][2:66], 16)
        if sqrt_p > 0:
            eth_price = ((sqrt_p ** 2) / (2 ** 192)) * 10**12
    if eth_price <= 0:
        eth_price = 2750.0

    c_pools = cand.get("pools", [])
    c_tokens = cand.get("cycle_tokens", [])

    pool_keys: List[bytes] = []
    for p in c_pools:
        meta = resolved_pools.get(p.lower(), {})
        if meta.get("is_v4"):
            pk = encode_v4_pool_key_bytes(meta)
            pool_keys.append(pk)
        elif meta.get("is_v3") or "v3" in meta.get("venue", ""):
            pool_keys.append(b"")
        else:
            fb = int(meta.get("fee_bps", 30))
            pool_keys.append(fb.to_bytes(32, "big"))

    def _nominal_token_amount(tok_addr: str) -> int:
        norm = normalize_token_addr(tok_addr)
        if norm in (USDG_ADDR, USDC_ADDR):
            return 25 * 10**6
        elif norm == WETH_ADDR:
            return max(1, int((25.0 / eth_price) * 10**18))
        return 10**18

    min_amount_in = _nominal_token_amount(c_tokens[0])
    norm_start_tok = normalize_token_addr(c_tokens[0])
    if norm_start_tok in (USDG_ADDR, USDC_ADDR):
        amounts_in = [s * 10**6 for s in AMOUNT_GRID_USDG]
    else:
        amounts_in = [int((s / eth_price) * 10**18) for s in AMOUNT_GRID_USDG]

    steps_log: List[Dict[str, Any]] = []

    def _extract_raw(res: Dict[str, Any]) -> str:
        if isinstance(res.get("error"), dict):
            return res["error"].get("data") or res["error"].get("message") or ""
        if isinstance(res.get("error"), str):
            return res["error"]
        if res.get("result") and isinstance(res["result"], str):
            return res["result"]
        return ""

    # (a) quoteLeg Leg 1
    calldata_a = encode_quote_leg(c_pools[0], pool_keys[0], c_tokens[0], min_amount_in)
    res_a = client.call_raw(
        "eth_call",
        [{"to": STATE_OVERRIDE_ADDR, "data": calldata_a, "gas": "0x1c9c380"}, {"blockHash": b_hash}, state_override],
    )
    raw_a = _extract_raw(res_a)
    dec_a = decode_quote_leg_result(res_a.get("result", "")) if res_a.get("ok") else decode_triangular_revert(raw_a)
    out_a = dec_a.get("amount_out", 0) if isinstance(dec_a, dict) and "amount_out" in dec_a else 0

    print(f"\n[Step a: quoteLeg Leg 1 (tokens[0]->tokens[1])]")
    print(f"  Pool: {c_pools[0]}")
    print(f"  TokenIn: {c_tokens[0]} | AmountIn: {min_amount_in}")
    print(f"  Calldata (first 200): {calldata_a[:200]}")
    print(f"  Raw Result/Revert: {raw_a}")
    print(f"  Decoded: {dec_a}")

    steps_log.append({
        "step": "a_quoteLeg_leg1",
        "pool": c_pools[0],
        "token_in": c_tokens[0],
        "amount_in": min_amount_in,
        "calldata_prefix_200": calldata_a[:200],
        "calldata_len": len(calldata_a),
        "raw_response": raw_a,
        "decoded": dec_a,
        "output_amount": out_a,
    })

    # (b) quoteLeg Leg 2 (using a's output, or fallback)
    in_b = out_a if out_a > 0 else _nominal_token_amount(c_tokens[1])
    calldata_b = encode_quote_leg(c_pools[1], pool_keys[1], c_tokens[1], in_b)
    res_b = client.call_raw(
        "eth_call",
        [{"to": STATE_OVERRIDE_ADDR, "data": calldata_b, "gas": "0x1c9c380"}, {"blockHash": b_hash}, state_override],
    )
    raw_b = _extract_raw(res_b)
    dec_b = decode_quote_leg_result(res_b.get("result", "")) if res_b.get("ok") else decode_triangular_revert(raw_b)
    out_b = dec_b.get("amount_out", 0) if isinstance(dec_b, dict) and "amount_out" in dec_b else 0

    print(f"\n[Step b: quoteLeg Leg 2 (tokens[1]->tokens[2])]")
    print(f"  Pool: {c_pools[1]}")
    print(f"  TokenIn: {c_tokens[1]} | AmountIn: {in_b}")
    print(f"  Calldata (first 200): {calldata_b[:200]}")
    print(f"  Raw Result/Revert: {raw_b}")
    print(f"  Decoded: {dec_b}")

    steps_log.append({
        "step": "b_quoteLeg_leg2",
        "pool": c_pools[1],
        "token_in": c_tokens[1],
        "amount_in": in_b,
        "calldata_prefix_200": calldata_b[:200],
        "calldata_len": len(calldata_b),
        "raw_response": raw_b,
        "decoded": dec_b,
        "output_amount": out_b,
    })

    # (c) quoteLeg Leg 3 (using b's output, or fallback)
    in_c = out_b if out_b > 0 else _nominal_token_amount(c_tokens[2])
    calldata_c = encode_quote_leg(c_pools[2], pool_keys[2], c_tokens[2], in_c)
    res_c = client.call_raw(
        "eth_call",
        [{"to": STATE_OVERRIDE_ADDR, "data": calldata_c, "gas": "0x1c9c380"}, {"blockHash": b_hash}, state_override],
    )
    raw_c = _extract_raw(res_c)
    dec_c = decode_quote_leg_result(res_c.get("result", "")) if res_c.get("ok") else decode_triangular_revert(raw_c)
    out_c = dec_c.get("amount_out", 0) if isinstance(dec_c, dict) and "amount_out" in dec_c else 0

    print(f"\n[Step c: quoteLeg Leg 3 (tokens[2]->tokens[0])]")
    print(f"  Pool: {c_pools[2]}")
    print(f"  TokenIn: {c_tokens[2]} | AmountIn: {in_c}")
    print(f"  Calldata (first 200): {calldata_c[:200]}")
    print(f"  Raw Result/Revert: {raw_c}")
    print(f"  Decoded: {dec_c}")

    steps_log.append({
        "step": "c_quoteLeg_leg3",
        "pool": c_pools[2],
        "token_in": c_tokens[2],
        "amount_in": in_c,
        "calldata_prefix_200": calldata_c[:200],
        "calldata_len": len(calldata_c),
        "raw_response": raw_c,
        "decoded": dec_c,
        "output_amount": out_c,
    })

    # (d) quoteTriangular full loop
    calldata_d = encode_quote_triangular(c_pools, pool_keys, c_tokens, amounts_in)
    res_d = client.call_raw(
        "eth_call",
        [{"to": STATE_OVERRIDE_ADDR, "data": calldata_d, "gas": "0x1c9c380"}, {"blockHash": b_hash}, state_override],
    )
    raw_d = _extract_raw(res_d)
    dec_d = decode_triangular_result(res_d.get("result", "")) if res_d.get("ok") else decode_triangular_revert(raw_d)

    print(f"\n[Step d: quoteTriangular Full Loop]")
    print(f"  Calldata (first 200): {calldata_d[:200]}")
    print(f"  Raw Result/Revert: {raw_d}")
    print(f"  Decoded: {dec_d}")

    steps_log.append({
        "step": "d_quoteTriangular_full_loop",
        "calldata_prefix_200": calldata_d[:200],
        "calldata_len": len(calldata_d),
        "raw_response": raw_d,
        "decoded": dec_d,
    })

    debug_report = {
        "schema_version": "ats-triangular-debug/1.0",
        "episode_id": episode_id,
        "open_block": b_num,
        "block_hash": b_hash,
        "eth_price_usd": round(eth_price, 2),
        "candidate": cand,
        "steps": steps_log,
        "anti_fabrication": {
            "degenerate": False,
            "conclusion": (
                f"Episode {episode_id} 逐腿诊断完成："
                f"Leg1={steps_log[0]['decoded'].get('summary', 'SUCCESS') if isinstance(steps_log[0]['decoded'], dict) and 'summary' in steps_log[0]['decoded'] else 'QUOTED'}, "
                f"Leg2={steps_log[1]['decoded'].get('summary', 'SUCCESS') if isinstance(steps_log[1]['decoded'], dict) and 'summary' in steps_log[1]['decoded'] else 'QUOTED'}, "
                f"Leg3={steps_log[2]['decoded'].get('summary', 'SUCCESS') if isinstance(steps_log[2]['decoded'], dict) and 'summary' in steps_log[2]['decoded'] else 'QUOTED'}, "
                f"FullLoop={steps_log[3]['decoded'].get('summary', 'SUCCESS') if isinstance(steps_log[3]['decoded'], dict) and 'summary' in steps_log[3]['decoded'] else 'QUOTED'}。"
            ),
        },
    }

    target_out = out_path or (ROOT / "reports" / "audit8" / f"DEBUG_{episode_id}.json")
    target_out.parent.mkdir(parents=True, exist_ok=True)
    with open(target_out, "w", encoding="utf-8") as f:
        json.dump(debug_report, f, indent=2)

    print(f"\n[✓] Diagnostic debug output written to: {target_out}")
    return debug_report


def load_episodes_streaming(
    q0_path: Path,
    episodes_file: Optional[Path] = None,
    seed: int = 42,
) -> List[Dict[str, Any]]:
    """
    Loads candidate episodes without loading multi-gigabyte files into memory:
    - If episodes_file is provided or q0_path ends with .jsonl / .jsonl.gz:
      Streams line-by-line using StratifiedReservoirSampler + TopKTracker (never json.load on the full file).
    - If q0_path is a JSON file:
      * Validates file size is within reasonable bounds (< 100 MB).
      * Reads 'stratified_reservoir_samples' and 'global_top_200'.
      * Fallback to 'episodes' if present.
    Returns deduplicated candidate episodes.
    """
    stream_path = episodes_file if episodes_file else (q0_path if str(q0_path).endswith((".jsonl", ".jsonl.gz")) else None)

    if stream_path and Path(stream_path).exists():
        sampler = StratifiedReservoirSampler(seed=seed, max_per_stratum=500)
        top_tracker = TopKTracker(k=200)

        open_fn = gzip.open if str(stream_path).endswith(".gz") else open
        with open_fn(stream_path, "rt", encoding="utf-8") as f:
            for line in f:
                if not line.strip():
                    continue
                try:
                    ep = json.loads(line)
                except Exception:
                    continue
                sampler.add(ep)
                top_tracker.add(ep)

        merged: Dict[str, Dict[str, Any]] = {}
        for ep in top_tracker.get_sorted():
            merged[ep["episode_id"]] = ep
        for s_list in sampler.reservoirs.values():
            for ep in s_list:
                merged[ep["episode_id"]] = ep
        return list(merged.values())

    if not q0_path.exists():
        raise FileNotFoundError(f"Q0 report not found: {q0_path}")

    # Guard against accidental multi-gigabyte json.load
    fsize = q0_path.stat().st_size
    if fsize > 100 * 1024 * 1024:
        raise ValueError(
            f"Q0 file is too large for json.load ({fsize / (1024*1024):.1f} MB > 100 MB). "
            f"Use a slimmed TRIANGULAR_Q0.json or pass --episodes-file with gzip JSONL."
        )

    with open(q0_path, "r", encoding="utf-8") as f:
        q0_data = json.load(f)

    merged: Dict[str, Dict[str, Any]] = {}
    # 1. From stratified reservoir samples
    s_res = q0_data.get("stratified_reservoir_samples", {}).get("samples", {})
    for s_list in s_res.values():
        for ep in s_list:
            merged[ep["episode_id"]] = ep

    # 2. From global top 200
    for ep in q0_data.get("global_top_200", []):
        merged[ep["episode_id"]] = ep

    # 3. Fallback to raw episodes if present
    if not merged and "episodes" in q0_data:
        for ep in q0_data["episodes"]:
            merged[ep["episode_id"]] = ep

    return list(merged.values())


def main():
    parser = argparse.ArgumentParser(description="Precision Triangular Arbitrage Quoter (Q1)")
    parser.add_argument("--q0-report", type=str, default=str(DEFAULT_Q0_PATH), help="Path to TRIANGULAR_Q0.json")
    parser.add_argument("--episodes-file", type=str, default=None, help="Optional gzip JSONL or JSONL episodes path to stream")
    parser.add_argument("--registry", type=str, default=str(REGISTRY_FILE), help="Pool registry JSON path")
    parser.add_argument("--out", type=str, default=str(DEFAULT_Q1_PATH), help="Path to TRIANGULAR_Q1.json output")
    parser.add_argument("--sample", type=int, default=200, help="Stratified sample count")
    parser.add_argument("--max-calls", type=int, default=200, help="Maximum allowed RPC call budget")
    parser.add_argument("--quoter-sol", type=str, default=str(TRIANGULAR_QUOTER_SOL), help="TriangularQuoter.sol path")
    parser.add_argument("--debug-episode", type=str, default=None, help="Diagnostic debug episode ID (runs 3 legs + full loop)")

    args = parser.parse_args()

    q0_p = Path(args.q0_report)
    ep_file_p = Path(args.episodes_file) if args.episodes_file else None
    reg_p = Path(args.registry)
    out_p = Path(args.out)

    if not reg_p.exists():
        raise FileNotFoundError(f"Pool registry not found: {reg_p}")

    episodes: List[Dict[str, Any]] = []
    if ep_file_p or q0_p.exists():
        episodes = load_episodes_streaming(q0_p, ep_file_p)
        print(f"[*] Loaded {len(episodes)} candidate episodes.")
    else:
        raise FileNotFoundError(f"Q0 report not found: {q0_p}")

    with open(reg_p, "r", encoding="utf-8") as f:
        reg_data = json.load(f)

    resolved_pools = {p.lower(): m for p, m in reg_data.get("pools", {}).items() if m.get("status") == "RESOLVED"}

    client = AlchemyAuditClient()
    bytecode = get_triangular_quoter_bytecode(Path(args.quoter_sol))

    if args.debug_episode:
        debug_out = out_p if args.out != str(DEFAULT_Q1_PATH) else (ROOT / "reports" / "audit8" / f"DEBUG_{args.debug_episode}.json")
        debug_episode_flow(
            client=client,
            episode_id=args.debug_episode,
            episodes=episodes,
            resolved_pools=resolved_pools,
            quoter_bytecode=bytecode,
            out_path=debug_out,
        )
        return

    quoted_res, stats = execute_triangular_quotes(
        client=client,
        episodes=episodes,
        resolved_pools=resolved_pools,
        max_calls=args.max_calls,
        sample_size=args.sample,
        quoter_bytecode=bytecode,
    )

    q1_report = {
        "schema_version": "ats-triangular-radar-q1/1.0",
        "status": "COMPLETED",
        "evidence_level": "Q1_CALL_EXECUTION_SIM",
        "generated_utc": datetime.now(timezone.utc).isoformat(),
        "summary": stats,
        "quoted_episodes": quoted_res,
        "anti_fabrication": {
            "degenerate": (stats["total_sampled"] < 5),
            "degenerate_reason": ("Sample count too small" if stats["total_sampled"] < 5 else None),
            "conclusion": (
                f"在抽样的 {stats['total_sampled']} 个三角环路候选（预算上限 {args.max_calls} 次调用，实际调用 {stats['total_calls_made']} 次）中，"
                f"成功报价 QUOTED={stats['quoted_count']} 笔，QUOTER_REVERT={stats['revert_count']} 笔，"
                f"扣除 gas 后净利为正笔数={stats['net_positive_count']} 笔。"
            ),
        },
    }

    out_p.parent.mkdir(parents=True, exist_ok=True)
    with open(out_p, "w", encoding="utf-8") as f:
        json.dump(q1_report, f, indent=2)

    print(f"\n[✓] Successfully generated Triangular Q1 Report: {out_p}")
    print(f"[*] Quoted summary: {stats}")


if __name__ == "__main__":
    main()
