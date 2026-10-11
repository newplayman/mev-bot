#!/usr/bin/env python3
"""tools/lc_launch_scan.py - Robinhood New Stock Token Launch Window Scanner & Analyzer.

Performs read-only topic-filtered scanning on chain for Robinhood stock tokens,
verifies on-chain pool bindings, constructs price time series, and analyzes cross-pool spreads & arb transactions.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import os
import sys
import time
import urllib.request
from typing import Any, Dict, List, Optional, Tuple


# Standard keccak hashes and event signatures
def pad32(address: str) -> str:
    """Pad a 20-byte hex address (0x...) into a 32-byte hex topic string."""
    addr = address.lower().replace("0x", "")
    if len(addr) > 40:
        raise ValueError(f"Invalid address: {address}")
    return "0x" + "0" * (64 - len(addr)) + addr


def unpad32(topic: str) -> str:
    """Extract 20-byte address from 32-byte hex topic string."""
    t = topic.lower().replace("0x", "")
    if len(t) < 40:
        return "0x" + t.zfill(40)
    return "0x" + t[-40:]


def sqrt_price_x96_to_price(sqrt_price_x96: int, decimals_token0: int = 18, decimals_token1: int = 6) -> float:
    """Convert Uniswap V3/V4 sqrtPriceX96 to price of token0 in terms of token1.

    price = (sqrtPriceX96 / 2^96)^2 * 10^(decimals_token0 - decimals_token1)
    """
    if sqrt_price_x96 <= 0:
        raise ValueError("sqrt_price_x96 must be positive")
    ratio = sqrt_price_x96 / (2 ** 96)
    raw_price = ratio * ratio
    decimal_adjustment = 10 ** (decimals_token0 - decimals_token1)
    return raw_price * decimal_adjustment


def v2_reserves_to_price(reserve0: int, reserve1: int, decimals_token0: int = 18, decimals_token1: int = 6) -> float:
    """Convert Uniswap V2 reserve0 and reserve1 to price of token0 in terms of token1.

    price = (reserve1 / 10^decimals_token1) / (reserve0 / 10^decimals_token0)
    """
    if reserve0 <= 0 or reserve1 <= 0:
        raise ValueError("reserves must be positive")
    price = (reserve1 / (10 ** decimals_token1)) / (reserve0 / (10 ** decimals_token0))
    return price


def compute_max_contiguous_duration(
    timestamps: List[int],
    spreads: List[float],
    threshold: float,
    max_gap_s: int = 300
) -> Tuple[int, int]:
    """Compute (max_contiguous_duration_s, total_cumulative_duration_s) where spread > threshold.

    - timestamps: sorted ascending block timestamps
    - spreads: corresponding spread values
    - threshold: e.g. 0.0050 (50 bps) or 0.0100 (100 bps)
    - max_gap_s: maximum allowed gap between consecutive observations (default 300s).
      Gaps exceeding max_gap_s are UNKNOWN gaps and MUST NOT be bridged.
    """
    if len(timestamps) < 2 or len(timestamps) != len(spreads):
        return 0, 0

    max_contiguous_s = 0
    total_cumulative_s = 0

    current_contiguous_s = 0

    for i in range(len(timestamps) - 1):
        dt = timestamps[i + 1] - timestamps[i]
        if dt < 0:
            continue
        spread = spreads[i]

        # Check if this interval qualifies
        if spread > threshold:
            if dt <= max_gap_s:
                current_contiguous_s += dt
                total_cumulative_s += dt
                if current_contiguous_s > max_contiguous_s:
                    max_contiguous_s = current_contiguous_s
            else:
                # Gap exceeded: unknown gap, break continuity
                current_contiguous_s = 0
        else:
            # Spread fell below threshold
            current_contiguous_s = 0

    return max_contiguous_s, total_cumulative_s


def identify_arbitrage_txs(
    tx_logs: List[Dict[str, Any]]
) -> List[Dict[str, Any]]:
    """Identify cross-pool arbitrage transactions.

    A transaction is an arbitrage transaction if it executes Swaps on at least 2 distinct pools.
    """
    # Group swaps by tx_hash
    tx_swaps: Dict[str, Dict[str, Any]] = {}

    for log in tx_logs:
        tx_hash = log.get("transactionHash")
        pool = log.get("address", "").lower()
        sender = log.get("from", "").lower()
        to_addr = log.get("to", "").lower()
        if not tx_hash or not pool:
            continue

        if tx_hash not in tx_swaps:
            tx_swaps[tx_hash] = {
                "tx_hash": tx_hash,
                "from": sender,
                "to": to_addr,
                "pools": set(),
                "logs": []
            }
        tx_swaps[tx_hash]["pools"].add(pool)
        tx_swaps[tx_hash]["logs"].append(log)

    arbs = []
    for tx_hash, info in tx_swaps.items():
        if len(info["pools"]) >= 2:
            arbs.append({
                "transactionHash": tx_hash,
                "from": info["from"],
                "to": info["to"],
                "pool_count": len(info["pools"]),
                "pools": list(info["pools"])
            })

    return arbs


def verify_pool_binding(
    pool_address: str,
    emitter_address: str,
    token0_expected: str,
    token1_expected: str,
    call_rpc_fn
) -> str:
    """Verify onchain self-consistency: factory()==emitter and tokens match.

    Returns: 'BOUND_ONCHAIN' or 'UNBOUND'
    """
    try:
        # factory() selector: 0xc45a0155
        factory_raw = call_rpc_fn(pool_address, "0xc45a0155")
        # token0() selector: 0x0dfe1681
        token0_raw = call_rpc_fn(pool_address, "0x0dfe1681")
        # token1() selector: 0xd21220a7
        token1_raw = call_rpc_fn(pool_address, "0xd21220a7")

        if not factory_raw or not token0_raw or not token1_raw:
            return "UNBOUND"

        factory_onchain = "0x" + factory_raw[-40:].lower()
        token0_onchain = "0x" + token0_raw[-40:].lower()
        token1_onchain = "0x" + token1_raw[-40:].lower()

        emitter = emitter_address.lower()
        exp_0 = token0_expected.lower()
        exp_1 = token1_expected.lower()

        if factory_onchain != emitter:
            return "UNBOUND"

        pair_onchain = {token0_onchain, token1_onchain}
        pair_expected = {exp_0, exp_1}
        if pair_onchain != pair_expected:
            return "UNBOUND"

        return "BOUND_ONCHAIN"
    except Exception:
        return "UNBOUND"


def sha256_file(filepath: str) -> str:
    """Compute sha256 hash of a file."""
    h = hashlib.sha256()
    with open(filepath, "rb") as f:
        while chunk := f.read(1048576):
            h.update(chunk)
    return h.hexdigest()
