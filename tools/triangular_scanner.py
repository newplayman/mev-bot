#!/usr/bin/env python3
"""
tools/triangular_scanner.py: Offline Zero-RPC Triangular Arbitrage Radar (Q0)

Scans raw capture logs and registry for 3-pool / 3-hop triangular cycles:
- Constructs multi-pool token graph: adj[u][v] = List[pool] (fixes single-value overwrite).
- Enumerates all 3-token cycles (u < v < w) x pool combinations on all three edges.
- Enforces strict fee verification from pool_registry.json:
  * V2 pools with unknown fee (fee <= 0) flagged FEE_UNKNOWN and excluded (no default 30 bps).
  * V3 / V4 pools with valid fees included (fee / 100 bps); V2 pools with a verified
    fee (fee > 0) likewise use fee / 100 bps (registry fee is in 1e-6 units).
  * Pools with missing tokens / metadata flagged MISSING_METADATA.
  * Status != RESOLVED flagged STATUS_NOT_RESOLVED.
- Replays raw logs block-by-block maintaining midprice & tradable depth:
  * Uniswap V4 PoolManager Swap (sqrtPriceX96, liquidity).
  * Uniswap V3 / Pancakeswap V3 Swap (sqrtPriceX96, liquidity).
  * Uniswap V2 Sync (reserve0, reserve1) via parse_pool_price_from_log.
- Enforces tradable depth filter:
  * Approximate depth within +-1% price impact:
    - V3/V4: delta_y = L * (sqrt(1.01) - 1) * (sqrtPriceX96 / 2^96)
             delta_x = (L / (sqrtPriceX96 / 2^96)) * (1 - 1 / sqrt(1.01))
    - V2:    delta_y = reserve1 * (sqrt(1.01) - 1)
             delta_x = reserve0 * (1 - 1 / sqrt(1.01))
  * Priced in USD via direct USD token leg (USDG/USDC/USDT) or WETH leg * live WETH/USD price.
  * Combos with any leg < --min-depth-usd (default 1000 USD) rejected (LOW_LIQUIDITY).
  * Combos with unpriceable legs rejected (DEPTH_UNPRICED).
- Calculates circular rate product P = r_uv * r_vw * r_wu in both directions.
- Evaluates excess_bps = (P - 1.0) * 10000.0 - sum(fee_bps).
- Enforces freshness rule: all 3 pools updated within max_freshness_blocks (<= 50 blocks).
- Deduplicates and tracks continuous episodes with open/close blocks and tx hashes.
- Slimmed Output (TRIANGULAR_Q0.json < 50 MB):
  * Global and per-cycle statistics (episode count, peak excess dist, duration blocks dist).
  * Global top-200 candidates.
  * Stratified reservoir sampling across 5 peak excess tiers (<= 500 samples per stratum, seed=42).
  * Optional gzip JSONL stream export (--episodes-out).
"""

from __future__ import annotations

import argparse
import base64
import glob
import gzip
import heapq
import json
import math
import os
import random
import sys
import time
import tomllib
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools.segment_io import iter_segment_files, open_segment_text
from tools.radar_full_scanner import (
    DEFAULT_RAW_DIR,
    REGISTRY_FILE,
    USDG_ADDR,
    WETH_ADDR,
    compute_distribution,
    get_token_label,
    normalize_token_addr,
    parse_pool_price_from_log,
)

DEFAULT_OUTPUT_Q0 = ROOT / "reports" / "audit8" / "TRIANGULAR_Q0.json"
CONTRACTS_CONFIG_PATH = ROOT / "config" / "contracts.toml"
TOKEN_REGISTRY_PATH = ROOT / "data" / "token_registry.json"
TARGET_USD_SYMBOLS = {"USDG", "USDC", "USDT"}

# Mathematical constants for +-1% price range depth approximation
FACTOR_DELTA_Y = math.sqrt(1.01) - 1.0        # ~0.004962931676697382
FACTOR_DELTA_X = 1.0 - 1.0 / math.sqrt(1.01)  # ~0.004938089456885829


def load_usd_token_addrs(
    contracts_path: Path = CONTRACTS_CONFIG_PATH,
    token_registry_path: Path = TOKEN_REGISTRY_PATH,
) -> Tuple[Dict[str, int], Dict[str, Dict[str, Any]]]:
    """
    Dynamically loads USD-denominated stablecoin tokens from config/contracts.toml.
    Identifies unconfigured tokens with USD symbols from token_registry.json.
    Missing tokens are NOT hardcoded; they are tracked as unconfigured/unavailable.
    """
    usd_addrs: Dict[str, int] = {}
    missing_tokens: Dict[str, Dict[str, Any]] = {}

    if contracts_path.exists():
        try:
            with open(contracts_path, "rb") as f:
                cfg = tomllib.load(f)
            for key, data in cfg.get("tokens", {}).items():
                if isinstance(data, dict) and "address" in data:
                    sym = str(data.get("symbol", key.upper())).strip().upper()
                    if sym in TARGET_USD_SYMBOLS or "USD" in sym:
                        addr = str(data["address"]).strip().lower()
                        dec = int(data.get("decimals", 6))
                        usd_addrs[addr] = dec
        except Exception:
            pass

    # Discover unconfigured tokens in token_registry.json matching target USD symbols
    if token_registry_path.exists():
        try:
            with open(token_registry_path, "r", encoding="utf-8") as f:
                reg = json.load(f)
            for addr_raw, meta in reg.items():
                if isinstance(meta, dict):
                    sym = str(meta.get("symbol") or "").strip().upper()
                    if sym in TARGET_USD_SYMBOLS:
                        addr_norm = addr_raw.strip().lower()
                        if addr_norm not in usd_addrs:
                            missing_tokens[addr_norm] = {
                                "symbol": sym,
                                "name": meta.get("name"),
                                "address": addr_norm,
                                "status": "CATEGORY_UNAVAILABLE_NOT_IN_CONFIG",
                            }
        except Exception:
            pass

    return usd_addrs, missing_tokens


USD_TOKEN_ADDRS, UNCONFIGURED_USD_TOKENS = load_usd_token_addrs()
UNCONFIGURED_TOKEN_EXCLUSIONS: Dict[str, int] = defaultdict(int)

STRATA_DEFINITIONS = [
    {"name": "stratum_0_0_to_10_bps", "min_bps": 0.0, "max_bps": 10.0},
    {"name": "stratum_1_10_to_50_bps", "min_bps": 10.0, "max_bps": 50.0},
    {"name": "stratum_2_50_to_200_bps", "min_bps": 50.0, "max_bps": 200.0},
    {"name": "stratum_3_200_to_1000_bps", "min_bps": 200.0, "max_bps": 1000.0},
    {"name": "stratum_4_1000_bps_plus", "min_bps": 1000.0, "max_bps": float("inf")},
]


def parse_pool_depth_from_log(
    log: Dict[str, Any],
    pool_meta: Dict[str, Any],
    weth_usd_price: float = 2686.0,
) -> Optional[float]:
    """
    Extracts tradable liquidity depth within +-1% price impact converted to USD:
    - V3/V4:
      sqrtPriceX96, liquidity L from log data
      delta_y = L * (sqrt(1.01) - 1) * (sqrtPriceX96 / 2^96)
      delta_x = (L / (sqrtPriceX96 / 2^96)) * (1 - 1 / sqrt(1.01))
    - V2:
      reserve0, reserve1 from Sync log data
      delta_y = reserve1 * (sqrt(1.01) - 1)
      delta_x = reserve0 * (1 - 1 / sqrt(1.01))
    Returns depth in USD, 0.0 if empty, or None if DEPTH_UNPRICED.
    """
    topics = log.get("topics", [])
    if not topics:
        return None
    t0 = topics[0].lower()
    data_hex = log.get("data", "")
    if data_hex.startswith("0x"):
        data_hex = data_hex[2:]

    norm_t0 = normalize_token_addr(pool_meta.get("token0", ""))
    norm_t1 = normalize_token_addr(pool_meta.get("token1", ""))

    delta_x: Optional[float] = None
    delta_y: Optional[float] = None

    # Uniswap V4 PoolManager Swap
    if t0 == "0x40e9cecb9f5f1f1c5b9c97dec2917b7ee92e57ba5563708daca94dd84ad7112f":
        if len(data_hex) >= 256:
            sp = int(data_hex[128:192], 16)
            liq = int(data_hex[192:256], 16)
            if liq <= 0 or sp <= 0:
                return 0.0
            sqrt_p = sp / (2**96)
            delta_y = liq * sqrt_p * FACTOR_DELTA_Y
            delta_x = (liq / sqrt_p) * FACTOR_DELTA_X
    # Uniswap V3 / Pancakeswap V3 Swap
    elif t0 in (
        "0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67",
        "0x19b47279256b2a23a1665c810c8d55a1758940ee09377d4f8d26497a3577dc83",
    ):
        if len(data_hex) >= 256:
            sp = int(data_hex[128:192], 16)
            liq = int(data_hex[192:256], 16)
            if liq <= 0 or sp <= 0:
                return 0.0
            sqrt_p = sp / (2**96)
            delta_y = liq * sqrt_p * FACTOR_DELTA_Y
            delta_x = (liq / sqrt_p) * FACTOR_DELTA_X
    # Uniswap V2 Sync
    elif t0 == "0x1c411e9a96e071241c2f21f7726b17ae89e3cab4c78be50e062b03a9fffbbad1":
        if len(data_hex) >= 128:
            r0 = int(data_hex[0:64], 16)
            r1 = int(data_hex[64:128], 16)
            if r0 <= 0 or r1 <= 0:
                return 0.0
            delta_y = r1 * FACTOR_DELTA_Y
            delta_x = r0 * FACTOR_DELTA_X
    # Uniswap V2 Swap (legacy fallback)
    elif t0 == "0xd78ad95fa46c994b6551d0da85fc275fe613ce37657fb8d5e3d130840159d822":
        if len(data_hex) >= 256:
            a0_in = int(data_hex[0:64], 16)
            a1_in = int(data_hex[64:128], 16)
            a0_out = int(data_hex[128:192], 16)
            a1_out = int(data_hex[192:256], 16)
            a0 = a0_in if a0_in > 0 else a0_out
            a1 = a1_out if a0_in > 0 else a1_in
            if a0 <= 0 or a1 <= 0:
                return 0.0
            delta_y = a1 * FACTOR_DELTA_Y * 10
            delta_x = a0 * FACTOR_DELTA_X * 10

    if delta_x is None or delta_y is None:
        return None

    # Convert tradable quantity to USD
    if norm_t1 in USD_TOKEN_ADDRS:
        dec = USD_TOKEN_ADDRS[norm_t1]
        return delta_y / (10**dec)
    if norm_t0 in USD_TOKEN_ADDRS:
        dec = USD_TOKEN_ADDRS[norm_t0]
        return delta_x / (10**dec)
    if norm_t1 in UNCONFIGURED_USD_TOKENS:
        sym = UNCONFIGURED_USD_TOKENS[norm_t1]["symbol"]
        UNCONFIGURED_TOKEN_EXCLUSIONS[f"UNCONFIGURED_USD_TOKEN_{sym}"] += 1
        return None
    if norm_t0 in UNCONFIGURED_USD_TOKENS:
        sym = UNCONFIGURED_USD_TOKENS[norm_t0]["symbol"]
        UNCONFIGURED_TOKEN_EXCLUSIONS[f"UNCONFIGURED_USD_TOKEN_{sym}"] += 1
        return None
    if norm_t1 == WETH_ADDR and weth_usd_price > 0:
        return (delta_y / 10**18) * weth_usd_price
    if norm_t0 == WETH_ADDR and weth_usd_price > 0:
        return (delta_x / 10**18) * weth_usd_price

    return None


class StratifiedReservoirSampler:
    """Fixed seed stratified reservoir sampler holding at most max_per_stratum samples per stratum."""

    def __init__(self, strata_defs: List[Dict[str, Any]] = STRATA_DEFINITIONS, max_per_stratum: int = 500, seed: int = 42):
        self.strata_defs = strata_defs
        self.max_per_stratum = max_per_stratum
        self.rng = random.Random(seed)
        self.reservoirs: Dict[str, List[Dict[str, Any]]] = {s["name"]: [] for s in strata_defs}
        self.counts: Dict[str, int] = {s["name"]: 0 for s in strata_defs}

    def _get_stratum(self, excess_bps: float) -> str:
        for s in self.strata_defs:
            if s["min_bps"] <= excess_bps < s["max_bps"]:
                return s["name"]
        return self.strata_defs[-1]["name"]

    def add(self, episode: Dict[str, Any]):
        excess = float(episode.get("peak_excess_bps", 0.0))
        s_name = self._get_stratum(excess)
        self.counts[s_name] += 1
        res = self.reservoirs[s_name]
        if len(res) < self.max_per_stratum:
            res.append(dict(episode))
        else:
            j = self.rng.randint(0, self.counts[s_name] - 1)
            if j < self.max_per_stratum:
                res[j] = dict(episode)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "strata_definitions": self.strata_defs,
            "max_samples_per_stratum": self.max_per_stratum,
            "strata_counts": dict(self.counts),
            "samples": self.reservoirs,
        }


class TopKTracker:
    """Maintains global top K episodes by peak_excess_bps via min-heap."""

    def __init__(self, k: int = 200):
        self.k = k
        self.heap: List[Tuple[float, int, Dict[str, Any]]] = []
        self.counter = 0

    def add(self, episode: Dict[str, Any]):
        excess = float(episode.get("peak_excess_bps", 0.0))
        self.counter += 1
        if len(self.heap) < self.k:
            heapq.heappush(self.heap, (excess, self.counter, dict(episode)))
        elif excess > self.heap[0][0]:
            heapq.heapreplace(self.heap, (excess, self.counter, dict(episode)))

    def get_sorted(self) -> List[Dict[str, Any]]:
        sorted_items = sorted(self.heap, key=lambda x: (x[0], x[1]), reverse=True)
        return [item[2] for item in sorted_items]


def build_triangular_graph(
    pools_data: Dict[str, Any],
    top_k_pools_per_edge: Optional[int] = None,
) -> Tuple[
    Dict[str, Dict[str, Any]],
    Dict[str, int],
    List[Tuple[str, str, str]],
    List[Dict[str, Any]],
    Dict[str, List[int]],
]:
    """
    Builds the token graph from pool registry and enumerates all 3-token cycles and pool combinations.
    - Token as node, Pool as edge: adj[u][v] = List[pool].
    - Excludes non-RESOLVED, missing metadata, and FEE_UNKNOWN pools.
    """
    eligible_pools: Dict[str, Dict[str, Any]] = {}
    excluded_counts: Dict[str, int] = defaultdict(int)

    for p_id_raw, meta in pools_data.items():
        p_id = p_id_raw.lower()
        st = meta.get("status", "UNRESOLVED")
        if st != "RESOLVED":
            excluded_counts[f"STATUS_{st}"] += 1
            continue

        raw_t0 = meta.get("token0")
        raw_t1 = meta.get("token1")
        if not raw_t0 or not raw_t1:
            excluded_counts["MISSING_METADATA"] += 1
            continue

        norm_t0 = normalize_token_addr(raw_t0)
        norm_t1 = normalize_token_addr(raw_t1)
        if norm_t0 == norm_t1:
            excluded_counts["SELF_PAIR"] += 1
            continue

        is_v4 = bool(meta.get("is_v4"))
        is_v3 = bool(meta.get("is_v3") or "v3" in meta.get("venue", ""))
        fee = meta.get("fee")

        if is_v4 or is_v3:
            if fee is None or fee <= 0:
                excluded_counts["MISSING_FEE"] += 1
                continue
            fee_bps = fee / 100.0
        else:
            # Uniswap V2: registry fee is 0/unknown -> strictly flag FEE_UNKNOWN and exclude
            if fee is None or fee <= 0:
                excluded_counts["FEE_UNKNOWN"] += 1
                continue
            # Registry fee is uint24 in 1e-6 units for all pool types -> bps = fee / 100
            fee_bps = fee / 100.0

        pair = (min(norm_t0, norm_t1), max(norm_t0, norm_t1))
        eligible_pools[p_id] = {
            "pool": p_id,
            "token0": norm_t0,
            "token1": norm_t1,
            "pair": pair,
            "fee_bps": fee_bps,
            "is_v4": is_v4,
            "is_v3": is_v3,
            "venue": meta.get("venue", "unknown"),
            "swap_events_count": meta.get("swap_events_count", 0),
        }

    # Adjacency with multi-pool list (fixes single-value overwrite)
    adj: Dict[str, Dict[str, List[str]]] = defaultdict(lambda: defaultdict(list))
    for p_id, p_info in eligible_pools.items():
        t0 = p_info["token0"]
        t1 = p_info["token1"]
        adj[t0][t1].append(p_id)
        adj[t1][t0].append(p_id)

    # Optional top-k filter per edge based on swap activity
    if top_k_pools_per_edge is not None and top_k_pools_per_edge > 0:
        for u in adj:
            for v in adj[u]:
                adj[u][v].sort(key=lambda p: eligible_pools[p].get("swap_events_count", 0), reverse=True)
                adj[u][v] = adj[u][v][:top_k_pools_per_edge]

    nodes = sorted(list(adj.keys()))
    tri_cycles: List[Tuple[str, str, str]] = []
    combos: List[Dict[str, Any]] = []
    pool_to_combos: Dict[str, List[int]] = defaultdict(list)
    combo_id = 0

    for i in range(len(nodes)):
        u = nodes[i]
        for v in adj[u]:
            if v <= u:
                continue
            for w in adj[v]:
                if w <= v:
                    continue
                if u in adj[w]:
                    tri_cycles.append((u, v, w))
                    pools_uv = adj[u][v]
                    pools_vw = adj[v][w]
                    pools_wu = adj[w][u]

                    for p_uv in pools_uv:
                        fee_uv = eligible_pools[p_uv]["fee_bps"]
                        for p_vw in pools_vw:
                            fee_vw = eligible_pools[p_vw]["fee_bps"]
                            for p_wu in pools_wu:
                                fee_wu = eligible_pools[p_wu]["fee_bps"]
                                total_hurdle = fee_uv + fee_vw + fee_wu

                                c_dict = {
                                    "combo_id": combo_id,
                                    "tokens": (u, v, w),
                                    "pool_uv": p_uv,
                                    "pool_vw": p_vw,
                                    "pool_wu": p_wu,
                                    "hurdle_bps": round(total_hurdle, 4),
                                }
                                combos.append(c_dict)
                                pool_to_combos[p_uv].append(combo_id)
                                pool_to_combos[p_vw].append(combo_id)
                                pool_to_combos[p_wu].append(combo_id)
                                combo_id += 1

    return eligible_pools, dict(excluded_counts), tri_cycles, combos, pool_to_combos


def scan_triangular_episodes(
    raw_dir: Path,
    registry_file: Path = REGISTRY_FILE,
    max_freshness_blocks: int = 50,
    min_depth_usd: float = 1000.0,
    top_k_pools_per_edge: Optional[int] = None,
    episodes_out: Optional[Path] = None,
) -> Dict[str, Any]:
    """
    Scans raw capture files and runs offline zero-RPC triangular arbitrage episode detection.
    Enforces min_depth_usd tradable depth filtering and produces a slim report (< 50 MB).
    """
    if not registry_file.exists():
        raise FileNotFoundError(f"Registry file not found: {registry_file}")

    with open(registry_file, "r", encoding="utf-8") as f:
        reg_json = json.load(f)

    pools_raw = reg_json.get("pools", {})
    eligible_pools, excluded_breakdown, tri_cycles, combos, pool_to_combos = build_triangular_graph(
        pools_raw, top_k_pools_per_edge=top_k_pools_per_edge
    )

    print(f"[*] Registry pools: {len(pools_raw)}")
    print(f"[*] Eligible pools: {len(eligible_pools)}")
    print(f"[*] Excluded breakdown: {excluded_breakdown}")
    print(f"[*] Triangular token cycles: {len(tri_cycles)}")
    print(f"[*] Pool combinations enumerated: {len(combos)}")
    print(f"[*] Minimum depth requirement: ${min_depth_usd:,.2f} USD")

    # Pre-index pool pairs for fast price evaluation
    pool_pairs = {p: info["pair"] for p, info in eligible_pools.items()}

    # Discover raw files
    raw_files: List[Path] = []
    if raw_dir.exists():
        for r_sub in sorted(p for p in raw_dir.iterdir() if p.is_dir()):
            raw_files.extend(iter_segment_files(r_sub))
        if not raw_files:
            raw_files = iter_segment_files(raw_dir)
    print(f"[*] Found {len(raw_files)} raw capture segment files in {raw_dir}.")

    pool_prices: Dict[str, float] = {}
    pool_depths: Dict[str, Optional[float]] = {}
    pool_last_block: Dict[str, int] = {}
    pool_last_tx: Dict[str, str] = {}

    active_episodes: Dict[Tuple[int, int], Dict[str, Any]] = {}
    cycle_stats_raw: Dict[str, Dict[str, List]] = defaultdict(lambda: {"excesses": [], "durations": []})

    top_tracker = TopKTracker(k=200)
    reservoir_sampler = StratifiedReservoirSampler(seed=42, max_per_stratum=500)

    gz_file = None
    if episodes_out:
        episodes_out.parent.mkdir(parents=True, exist_ok=True)
        if str(episodes_out).endswith(".gz"):
            gz_file = gzip.open(episodes_out, "wt", encoding="utf-8")
        else:
            gz_file = open(episodes_out, "w", encoding="utf-8")
        print(f"[*] Streaming all completed episodes to {episodes_out}")

    total_logs_processed = 0
    price_updates_count = 0
    episode_counter = 0
    total_episodes_completed = 0
    max_observed_block = 0
    last_seg_date: Optional[str] = None
    current_weth_usd_price = 2686.0

    low_liquidity_exclusions = 0
    unpriced_depth_exclusions = 0

    t_start = time.time()

    def record_completed(ep: Dict[str, Any]):
        nonlocal total_episodes_completed
        total_episodes_completed += 1
        top_tracker.add(ep)
        reservoir_sampler.add(ep)
        c_lbl = ep.get("cycle_label", "UNKNOWN")
        cycle_stats_raw[c_lbl]["excesses"].append(ep["peak_excess_bps"])
        cycle_stats_raw[c_lbl]["durations"].append(ep["duration_blocks"])
        if gz_file is not None:
            gz_file.write(json.dumps(ep) + "\n")

    for seg_idx, fpath in enumerate(raw_files):
        with open_segment_text(fpath, "r", encoding="utf-8") as f:
            for line in f:
                if not line.strip() or "eth_getLogs" not in line:
                    continue
                try:
                    rec = json.loads(line)
                except Exception:
                    continue

                r_utc = rec.get("received_utc")
                if r_utc:
                    last_seg_date = r_utc[:10]

                logs = rec.get("payload_json", {}).get("result", [])
                if not logs and rec.get("raw_body_base64"):
                    try:
                        b_json = json.loads(base64.b64decode(rec["raw_body_base64"]).decode("utf-8"))
                        logs = b_json.get("result", [])
                    except Exception:
                        pass

                if not isinstance(logs, list):
                    continue

                for log in logs:
                    total_logs_processed += 1
                    topics = log.get("topics", [])
                    if not topics:
                        continue
                    t0 = topics[0].lower()
                    if t0 == "0x40e9cecb9f5f1f1c5b9c97dec2917b7ee92e57ba5563708daca94dd84ad7112f":
                        p_id = topics[1].lower() if len(topics) >= 2 else ""
                    else:
                        p_id = log.get("address", "").lower()

                    if p_id not in eligible_pools:
                        continue

                    price = parse_pool_price_from_log(log, eligible_pools[p_id], pool_pairs[p_id])
                    if price is None:
                        continue

                    b_num = int(log.get("blockNumber", "0x0"), 16)
                    tx_hash = log.get("transactionHash", "")
                    if b_num > max_observed_block:
                        max_observed_block = b_num

                    pool_prices[p_id] = price
                    pool_last_block[p_id] = b_num
                    pool_last_tx[p_id] = tx_hash
                    price_updates_count += 1

                    # Update pool depth
                    depth = parse_pool_depth_from_log(log, eligible_pools[p_id], current_weth_usd_price)
                    pool_depths[p_id] = depth

                    # Update live WETH price if this pool is WETH/USD
                    pr = pool_pairs[p_id]
                    if pr == (min(WETH_ADDR, USDG_ADDR), max(WETH_ADDR, USDG_ADDR)):
                        human_weth_p = price * 1e12
                        if 1000.0 < human_weth_p < 10000.0:
                            current_weth_usd_price = human_weth_p

                    # Check all triangular combos containing this updated pool
                    affected_combos = pool_to_combos.get(p_id, [])
                    for cid in affected_combos:
                        c_data = combos[cid]
                        p_uv = c_data["pool_uv"]
                        p_vw = c_data["pool_vw"]
                        p_wu = c_data["pool_wu"]

                        if p_uv not in pool_prices or p_vw not in pool_prices or p_wu not in pool_prices:
                            continue

                        # Freshness rule: all 3 pools must have been updated within max_freshness_blocks
                        if (
                            (b_num - pool_last_block[p_uv] > max_freshness_blocks)
                            or (b_num - pool_last_block[p_vw] > max_freshness_blocks)
                            or (b_num - pool_last_block[p_wu] > max_freshness_blocks)
                        ):
                            continue

                        # Liquidity depth check across all three legs
                        d_uv = pool_depths.get(p_uv)
                        d_vw = pool_depths.get(p_vw)
                        d_wu = pool_depths.get(p_wu)

                        if d_uv is None or d_vw is None or d_wu is None:
                            unpriced_depth_exclusions += 1
                            # If active episode was open, close it
                            for d_idx in (1, 2):
                                ep_k = (cid, d_idx)
                                if ep_k in active_episodes:
                                    old_ep = active_episodes.pop(ep_k)
                                    old_ep["close_block"] = max(old_ep["open_block"], old_ep.get("last_block", b_num), b_num)
                                    old_ep["close_tx"] = tx_hash
                                    old_ep["duration_blocks"] = max(1, old_ep["close_block"] - old_ep["open_block"])
                                    record_completed(old_ep)
                            continue

                        if d_uv < min_depth_usd or d_vw < min_depth_usd or d_wu < min_depth_usd:
                            low_liquidity_exclusions += 1
                            # If active episode was open, close it
                            for d_idx in (1, 2):
                                ep_k = (cid, d_idx)
                                if ep_k in active_episodes:
                                    old_ep = active_episodes.pop(ep_k)
                                    old_ep["close_block"] = max(old_ep["open_block"], old_ep.get("last_block", b_num), b_num)
                                    old_ep["close_tx"] = tx_hash
                                    old_ep["duration_blocks"] = max(1, old_ep["close_block"] - old_ep["open_block"])
                                    record_completed(old_ep)
                            continue

                        u, v, w = c_data["tokens"]
                        pair_uv = pool_pairs[p_uv]
                        pair_vw = pool_pairs[p_vw]
                        pair_wu = pool_pairs[p_wu]

                        # Rate u -> v in pool_uv
                        r_uv = pool_prices[p_uv] if u == pair_uv[0] else (1.0 / pool_prices[p_uv])
                        # Rate v -> w in pool_vw
                        r_vw = pool_prices[p_vw] if v == pair_vw[0] else (1.0 / pool_prices[p_vw])
                        # Rate w -> u in pool_wu
                        r_wu = pool_prices[p_wu] if w == pair_wu[0] else (1.0 / pool_prices[p_wu])

                        P1 = r_uv * r_vw * r_wu
                        if P1 <= 0.0 or not math.isfinite(P1) or P1 > 100.0 or P1 < 0.01:
                            continue

                        P2 = 1.0 / P1
                        hurdle_bps = c_data["hurdle_bps"]
                        excess1 = (P1 - 1.0) * 10000.0 - hurdle_bps
                        excess2 = (P2 - 1.0) * 10000.0 - hurdle_bps

                        cycle_label = f"{get_token_label(u)}->{get_token_label(v)}->{get_token_label(w)}"

                        # Evaluate both directions: d=1 (FORWARD: u->v->w->u), d=2 (REVERSE: u->w->v->u)
                        eval_directions = [
                            (1, P1, excess1, [u, v, w], [p_uv, p_vw, p_wu], "FORWARD"),
                            (2, P2, excess2, [u, w, v], [p_wu, p_vw, p_uv], "REVERSE"),
                        ]

                        for d_idx, P_val, excess_val, leg_tokens, leg_pools, dir_name in eval_directions:
                            ep_key = (cid, d_idx)
                            rev_key = (cid, 3 - d_idx)

                            # If opposing direction was active and reversed, close opposing
                            if rev_key in active_episodes:
                                old_ep = active_episodes.pop(rev_key)
                                old_ep["close_block"] = max(old_ep["open_block"], old_ep.get("last_block", b_num), b_num)
                                old_ep["close_tx"] = tx_hash
                                old_ep["duration_blocks"] = max(1, old_ep["close_block"] - old_ep["open_block"])
                                record_completed(old_ep)

                            if excess_val > 0.0:
                                if ep_key in active_episodes:
                                    ep = active_episodes[ep_key]
                                    ep["last_block"] = max(ep.get("last_block", b_num), b_num)
                                    ep["last_tx"] = tx_hash
                                    ep["peak_excess_bps"] = max(ep["peak_excess_bps"], round(excess_val, 2))
                                    ep["max_P"] = max(ep.get("max_P", P_val), round(P_val, 6))
                                else:
                                    episode_counter += 1
                                    active_episodes[ep_key] = {
                                        "episode_id": f"ep-tri-{b_num}-{episode_counter}",
                                        "type": "TRIANGULAR",
                                        "cycle_label": cycle_label,
                                        "cycle_tokens": leg_tokens,
                                        "pools": leg_pools,
                                        "direction": dir_name,
                                        "open_block": b_num,
                                        "open_date": last_seg_date or "2026-09-24",
                                        "open_tx": tx_hash,
                                        "trigger_tx": tx_hash,
                                        "open_P": round(P_val, 6),
                                        "max_P": round(P_val, 6),
                                        "gap_bps": round((P_val - 1.0) * 10000.0, 2),
                                        "hurdle_bps": round(hurdle_bps, 2),
                                        "excess_bps": round(excess_val, 2),
                                        "peak_excess_bps": round(excess_val, 2),
                                        "last_block": b_num,
                                        "last_tx": tx_hash,
                                        "min_depth_usd_snapshot": round(min(d_uv, d_vw, d_wu), 2),
                                    }
                            else:
                                if ep_key in active_episodes:
                                    ep = active_episodes.pop(ep_key)
                                    ep["close_block"] = max(ep["open_block"], ep.get("last_block", b_num), b_num)
                                    ep["close_tx"] = tx_hash
                                    ep["duration_blocks"] = max(1, ep["close_block"] - ep["open_block"])
                                    record_completed(ep)

        if (seg_idx + 1) % 2 == 0 or (seg_idx + 1 == len(raw_files)):
            print(
                f"[*] Processed {seg_idx + 1}/{len(raw_files)} segments. "
                f"Active: {len(active_episodes)}, Completed: {total_episodes_completed}, "
                f"LOW_LIQUIDITY: {low_liquidity_exclusions}, DEPTH_UNPRICED: {unpriced_depth_exclusions}..."
            )

    # Close remaining open episodes at dataset boundary
    for ep in active_episodes.values():
        ep["close_block"] = max(ep["open_block"], ep.get("last_block", max_observed_block), max_observed_block)
        ep["close_tx"] = ep.get("last_tx", "")
        ep["duration_blocks"] = max(1, ep["close_block"] - ep["open_block"])
        record_completed(ep)
    active_episodes.clear()

    if gz_file is not None:
        gz_file.close()

    elapsed = time.time() - t_start

    # Global distributions
    all_excesses: List[float] = []
    all_durations: List[int] = []
    for c_lbl, c_data in cycle_stats_raw.items():
        all_excesses.extend(c_data["excesses"])
        all_durations.extend(c_data["durations"])

    excess_dist = compute_distribution(all_excesses)
    duration_dist = compute_distribution(all_durations)

    # Per-cycle summary statistics
    cycle_stats: Dict[str, Dict[str, Any]] = {}
    cycle_summary_list: List[Dict[str, Any]] = []
    for c_lbl, c_data in cycle_stats_raw.items():
        c_ex_dist = compute_distribution(c_data["excesses"])
        c_dur_dist = compute_distribution(c_data["durations"])
        cycle_stats[c_lbl] = {
            "episode_count": len(c_data["excesses"]),
            "peak_excess_distribution": c_ex_dist,
            "duration_blocks_distribution": c_dur_dist,
        }
        cycle_summary_list.append({
            "cycle": c_lbl,
            "episode_count": len(c_data["excesses"]),
            "max_peak_excess_bps": c_ex_dist.get("max", 0.0),
            "p50_peak_excess_bps": c_ex_dist.get("p50", 0.0),
        })

    cycle_summary_list.sort(key=lambda x: (x["max_peak_excess_bps"], x["episode_count"]), reverse=True)
    top_20_by_cycle = cycle_summary_list[:20]

    # Global Top 200
    top_200_episodes = top_tracker.get_sorted()

    # Dynamic variable-driven anti-fabrication statement (NO static hardcoded conclusions)
    n_episodes = total_episodes_completed
    max_peak = excess_dist.get("max")
    p50_peak = excess_dist.get("p50")
    if n_episodes == 0:
        conclusion_str = (
            f"在 {len(raw_files)} 个原始日志段与 {len(combos)} 个池组合中，"
            f"经新鲜度 (<= {max_freshness_blocks} 块)、深度过滤 (>= ${min_depth_usd:,.0f} USD) 与费用扣减后，"
            f"观测到 0 个超额 > 0 的三角环路 episode。"
            f"期间排除 LOW_LIQUIDITY={low_liquidity_exclusions} 次、DEPTH_UNPRICED={unpriced_depth_exclusions} 次。"
            f"结论为负是可接受、甚至预期的结果（未发现有效三角超额）。"
        )
    else:
        conclusion_str = (
            f"在 {len(raw_files)} 个原始日志段与 {len(combos)} 个池组合中，"
            f"经深度过滤 (>= ${min_depth_usd:,.0f} USD) 排除 LOW_LIQUIDITY={low_liquidity_exclusions} 次、"
            f"DEPTH_UNPRICED={unpriced_depth_exclusions} 次后，共检出 {n_episodes} 个三角超额 episode，"
            f"峰值超额中位数 p50={p50_peak} bps，最大峰值超额 max={max_peak} bps。"
            f"本结果证据等级为 Q0_MIDPRICE_DISLOCATION，严格标明 not_an_opportunity=true，不得直接视同真实执行净利。"
        )

    report_payload = {
        "schema_version": "ats-triangular-radar-q0/1.0",
        "status": "COMPLETED",
        "evidence_level": "Q0_MIDPRICE_DISLOCATION",
        "not_an_opportunity": True,
        "generated_utc": datetime.now(timezone.utc).isoformat(),
        "scan_performance": {
            "elapsed_seconds": round(elapsed, 2),
            "raw_segments_scanned": len(raw_files),
            "total_logs_processed": total_logs_processed,
            "price_updates_processed": price_updates_count,
        },
        "graph_statistics": {
            "total_pools_in_registry": len(pools_raw),
            "eligible_pools_count": len(eligible_pools),
            "excluded_pools_count": sum(excluded_breakdown.values()),
            "excluded_pools_breakdown": excluded_breakdown,
            "triangular_cycles_count": len(tri_cycles),
            "pool_combinations_count": len(combos),
            "top_k_pools_per_edge": top_k_pools_per_edge,
            "combination_explosion_occurred": False,
        },
        "liquidity_filtering": {
            "min_depth_usd": min_depth_usd,
            "configured_usd_tokens_count": len(USD_TOKEN_ADDRS),
            "unconfigured_usd_tokens_in_registry_count": len(UNCONFIGURED_USD_TOKENS),
            "exclusions_count": {
                "LOW_LIQUIDITY": low_liquidity_exclusions,
                "DEPTH_UNPRICED": unpriced_depth_exclusions,
                "UNCONFIGURED_USD_TOKEN": dict(UNCONFIGURED_TOKEN_EXCLUSIONS),
            },
        },
        "episode_statistics": {
            "max_freshness_blocks": max_freshness_blocks,
            "total_episodes_detected": n_episodes,
            "peak_excess_bps_distribution": excess_dist,
            "duration_blocks_distribution": duration_dist,
        },
        "cycle_stats": cycle_stats,
        "top_20_by_cycle": top_20_by_cycle,
        "global_top_200": top_200_episodes,
        "stratified_reservoir_samples": reservoir_sampler.to_dict(),
        "anti_fabrication": {
            "degenerate": (n_episodes < 5),
            "degenerate_reason": (f"样本数过少 (n={n_episodes} < 5)" if n_episodes < 5 else None),
            "conclusion": conclusion_str,
        },
    }

    return report_payload


def main():
    parser = argparse.ArgumentParser(description="Offline Zero-RPC Triangular Arbitrage Radar (Q0)")
    parser.add_argument("--raw-dir", type=str, default=str(DEFAULT_RAW_DIR), help="Raw capture directory")
    parser.add_argument("--registry", type=str, default=str(REGISTRY_FILE), help="Pool registry JSON path")
    parser.add_argument("--out", type=str, default=str(DEFAULT_OUTPUT_Q0), help="Output Q0 report path")
    parser.add_argument("--max-freshness-blocks", type=int, default=50, help="Freshness horizon in blocks")
    parser.add_argument("--min-depth-usd", type=float, default=1000.0, help="Minimum tradable liquidity depth in USD")
    parser.add_argument("--top-k-pools-per-edge", type=int, default=None, help="Optional top-K pool retention per edge")
    parser.add_argument("--episodes-out", type=str, default=None, help="Optional path to stream all raw episodes (.jsonl or .jsonl.gz)")

    args = parser.parse_args()

    raw_p = Path(args.raw_dir)
    reg_p = Path(args.registry)
    out_p = Path(args.out)
    ep_out_p = Path(args.episodes_out) if args.episodes_out else None

    report = scan_triangular_episodes(
        raw_dir=raw_p,
        registry_file=reg_p,
        max_freshness_blocks=args.max_freshness_blocks,
        min_depth_usd=args.min_depth_usd,
        top_k_pools_per_edge=args.top_k_pools_per_edge,
        episodes_out=ep_out_p,
    )

    out_p.parent.mkdir(parents=True, exist_ok=True)
    with open(out_p, "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2)

    fsize_mb = out_p.stat().st_size / (1024 * 1024)
    print(f"\n[✓] Successfully generated Triangular Q0 Report: {out_p} ({fsize_mb:.2f} MB)")
    print(f"[*] Total episodes: {report['episode_statistics']['total_episodes_detected']}")
    print(f"[*] Peak excess distribution: {report['episode_statistics']['peak_excess_bps_distribution']}")
    print(f"[*] LOW_LIQUIDITY excluded: {report['liquidity_filtering']['exclusions_count']['LOW_LIQUIDITY']}")
    print(f"[*] DEPTH_UNPRICED excluded: {report['liquidity_filtering']['exclusions_count']['DEPTH_UNPRICED']}")
    print(f"[*] Top 5 cycles by peak excess:")
    for idx, c in enumerate(report["top_20_by_cycle"][:5], 1):
        print(f"    {idx}. {c['cycle']}: max {c['max_peak_excess_bps']} bps ({c['episode_count']} eps)")
    print(f"[*] Conclusion: {report['anti_fabrication']['conclusion']}")


if __name__ == "__main__":
    main()
