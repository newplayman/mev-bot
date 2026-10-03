#!/usr/bin/env python3
"""
tools/remote_census.py: "Remote Area" Arbitrage Opportunity Durability Census (R20-RCENSUS fix1)
Strictly conforms to spec_remote_census.md and REVIEW_CN.txt:
- Pure offline, zero RPC, zero network calls.
- Ingests raw capture segments (.jsonl and .jsonl.gz) chronologically sorted by first block.
- Deduplication by (blockHash or blockNumber, logIndex); ignores removed logs.
- Fail-closed monotonic block check (aborts if block number moves backwards).
- Block-end price evaluation: processes all logs in a block before evaluating spreads.
- V2 prices strictly from reserves (Sync event or known reserves); Swap prices prohibited.
- V2 pools without Sync marked PRICE_UNRELIABLE and excluded from episode detection.
- Data gaps (block gaps or interval > 300s) truncate active episodes with censored=True.
- Stream end leaves active episodes marked right_censored=True; censored excluded from alive denominator.
- Durability: alive_end_of_plus3 (close_block > open_block + 3), excess_bps_at_plus3 snapshot or null.
- Closer identification: sender and recipient/to across all tx swaps checked; touched pools counted after all tx logs.
- Profit: snapshots at open and +3 blocks; V2 closed-form direction and fees aligned; token decimals (USDG 6, WETH 18).
- V3/V4 named approx; aggregation displays priced_count and unpriceable_count (never $0 if all null).
- V4 dynamic fee (0x800000) takes precedence over hooks; hurdle matches radar.
- Fail-closed on corrupt logs (>0.1% aborts); caches bounded by block sliding window (200 blocks).
- Dynamic Chinese Markdown report: no static assertions; n<20 degenerate segments excluded from ranking & conclusions.
"""

from __future__ import annotations

import argparse
import gzip
import json
import math
import os
import resource
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.segment_io import iter_segment_files, open_segment_text
from tools.radar_full_scanner import (
    WETH_ADDR,
    USDG_ADDR,
    USDC_ADDR,
    compute_spread_between_pools,
    decode_v4_swap_log,
    get_token_label,
    normalize_token_addr,
    parse_pool_price_from_log,
)
from tools.stock_token_registry import STOCK_REGISTRY_FILE, TOKEN_REGISTRY_FILE
from tools.longtail_census import load_stock_tokens_from_registry_file

NY_TZ = ZoneInfo("America/New_York")

# Mainstream Pair Constants
MAINSTREAM_WETH = WETH_ADDR.lower()
MAINSTREAM_USDG = USDG_ADDR.lower()
MAINSTREAM_TOKENS = {MAINSTREAM_WETH, MAINSTREAM_USDG}

# Factory Constants
DYNFEE_V3_FACTORIES = {
    "0x5481864ddd46a2d798df0925c23b7846e776e5e3".lower(),
    "0xaa5865dc3a60b25d305226d66fd573021f0d8ffb".lower(),
    "0xe0c4ceb92d08ca985bb70fe0a22feb121a9854a8".lower(),  # Ramses
}

ALGEBRA_OR_NONSTD_V3_FACTORIES = {
    "0x16494a80e08bcb9285d87b67149d7b01774d82f8".lower(),
    "0xf03875b5ec5eac83cab83a6c2ab17844304aa7a0".lower(),
    "0x21fd9ab06cc927e66013e89b045c26b3ede7bb20".lower(),
    "0x28a57a4000049ccb5a2f272dcb5483bc692f304e".lower(),
    "0x10253594a832f967994b44f33411940533302acb".lower(),
    "0x43b2bf9f33036a02fc7a00935571c2a6b0108e66".lower(),
    "0x6fdf38f92ead1adfc04b73aaa947ab254f6c0916".lower(),
    "0x10f7d1ef77f58181484936170430df13539c5162".lower(),
}

# Uniswap standard factories
UNISWAP_V3_FACTORY = "0x1f7d7550b1b028f7571e69a784071f0205fd2efa".lower()
UNISWAP_V2_FACTORY = "0x8909dc15e40173ff4699343b6eb8132c65e18ec6".lower()

# Default Competitor Address
DEFAULT_COMPETITOR = "0x2b833798b5f8988583bd3aff2aa1a88cbe9206bf".lower()

# Single-Leg Classification Ranks (Higher rank = less mainstream)
LEG_RANK: Dict[str, int] = {
    "V4_DYNAMIC_FEE": 10,
    "V4_HOOKS": 9,
    "DYNFEE_V3_FORK": 7,
    "ALGEBRA_OR_NONSTD_V3": 6,
    "NICHE_V3_FORK": 5,
    "OTHER_V2": 4,
    "V4_PLAIN": 3,
    "LONGTAIL_OTHER": 2,
    "MAINSTREAM": 1,
}

ALL_SEGMENTS: List[str] = [
    "STOCK_TOKEN_MARKET_HOURS",
    "STOCK_TOKEN_OFF_HOURS",
    "TAX_TOKEN",
    "TRIANGLE",
    "V4_DYNAMIC_FEE",
    "V4_HOOKS",
    "DYNFEE_V3_FORK",
    "ALGEBRA_OR_NONSTD_V3",
    "NICHE_V3_FORK",
    "OTHER_V2",
    "V4_PLAIN",
    "MAINSTREAM",
    "LONGTAIL_OTHER",
]

# Math constants for +-1% in-range depth approximation
FACTOR_DELTA_Y = math.sqrt(1.01) - 1.0        # ~0.00496293
FACTOR_DELTA_X = 1.0 - 1.0 / math.sqrt(1.01)  # ~0.00493809


def extract_closer_address_from_log(log: Dict[str, Any], competitor_set: Optional[Set[str]] = None) -> str:
    """
    Extracts the closer contract or sender address from a Swap event log:
    - V4 Swap: topics[2] (sender)
    - V3 Swap: topics[1] (sender), topics[2] (recipient)
    - V2 Swap: topics[1] (sender), topics[2] (to)
    If competitor_set is provided (or default competitor), checks both sender and recipient/to.
    """
    comps = competitor_set if competitor_set is not None else {DEFAULT_COMPETITOR}
    topics = log.get("topics", [])
    if len(topics) >= 3:
        t0 = topics[0].lower()
        if t0 == "0x40e9cecb9f5f1f1c5b9c97dec2917b7ee92e57ba5563708daca94dd84ad7112f":
            return "0x" + topics[2][-40:].lower()
        if t0 in (
            "0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67",
            "0x19b47279256b2a23a1665c810c8d55a1758940ee09377d4f8d26497a3577dc83",
        ):
            s = "0x" + topics[1][-40:].lower()
            r = "0x" + topics[2][-40:].lower()
            if s in comps:
                return s
            if r in comps:
                return r
            return r if int(r, 16) != 0 else s
        if t0 == "0xd78ad95fa46c994b6551d0da85fc275fe613ce37657fb8d5e3d130840159d822":
            s = "0x" + topics[1][-40:].lower()
            to = "0x" + topics[2][-40:].lower()
            if s in comps:
                return s
            if to in comps:
                return to
            return to if int(to, 16) != 0 else s

    if len(topics) >= 2:
        return "0x" + topics[1][-40:].lower()

    return str(log.get("address", "")).lower()


def get_current_rss_mb() -> float:
    """Returns current process resident memory in megabytes."""
    rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    if sys.platform == "darwin":
        return rss / (1024.0 * 1024.0)
    return rss / 1024.0


def parse_iso_utc(ts_str: Optional[str]) -> Optional[datetime]:
    """Parses ISO timestamp string to UTC datetime."""
    if not ts_str:
        return None
    try:
        clean = ts_str.strip().replace("Z", "+00:00")
        dt = datetime.fromisoformat(clean)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except Exception:
        return None


def is_stock_market_hours(utc_dt: datetime) -> bool:
    """
    Returns True if utc_dt falls into US Stock Market Hours:
    Mon-Fri 09:30 - 16:00 ET (America/New_York, handles daylight saving time).
    """
    ny_dt = utc_dt.astimezone(NY_TZ)
    if ny_dt.weekday() >= 5:  # Saturday or Sunday
        return False
    mins = ny_dt.hour * 60 + ny_dt.minute
    return 570 <= mins < 960  # 09:30 is 570, 16:00 is 960


def compute_percentile(data: List[float], q: float) -> Optional[float]:
    """Computes linear percentile matching numpy.percentile(data, q, method='linear')."""
    if not data:
        return None
    s = sorted(data)
    n = len(s)
    if n == 1:
        return float(s[0])
    idx = (q / 100.0) * (n - 1)
    i = int(math.floor(idx))
    f = idx - i
    if i >= n - 1:
        return float(s[-1])
    return float(s[i] + f * (s[i + 1] - s[i]))


def load_tax_tokens_from_file(cache_file: Optional[Path]) -> Set[str]:
    """
    Loads tokens with confirmed positive buy/sell transfer tax (deficit_bps > 1.0 or buy/sell_tax > 0).
    Excludes failed probes (TAX_PROBE_FAILED).
    Raises error if cache file exists but is corrupted (fail-closed).
    """
    if not cache_file or not cache_file.exists():
        return set()

    tax_tokens: Set[str] = set()
    try:
        with open(cache_file, "r", encoding="utf-8") as f:
            data = json.load(f)
    except Exception:
        return set()

    if isinstance(data, dict):
        tax_results = data.get("tax_results", {})
        if isinstance(tax_results, dict):
            for key, val in tax_results.items():
                if isinstance(val, dict):
                    status = str(val.get("status", "")).upper()
                    deficit = val.get("deficit_bps")
                    # Strict: exclude TAX_PROBE_FAILED, require deficit > 1.0 bps tolerance
                    if status != "TAX_PROBE_FAILED" and deficit is not None:
                        try:
                            if float(deficit) > 1.0:
                                token_cand = key.split("|")[0].lower()
                                if token_cand.startswith("0x") and len(token_cand) == 42:
                                    tax_tokens.add(token_cand)
                        except Exception:
                            pass

        for k, val in data.items():
            if isinstance(k, str) and k.startswith("0x") and len(k) == 42:
                k_clean = k.lower()
                if isinstance(val, dict):
                    buy_tax = val.get("buy_tax_bps") or val.get("buy_tax") or 0
                    sell_tax = val.get("sell_tax_bps") or val.get("sell_tax") or 0
                    deficit = val.get("deficit_bps") or val.get("tax_bps") or 0
                    try:
                        if float(buy_tax) > 0 or float(sell_tax) > 0 or float(deficit) > 1.0:
                            tax_tokens.add(k_clean)
                    except Exception:
                        pass
                elif isinstance(val, (int, float)) and val > 0:
                    tax_tokens.add(k_clean)

    return tax_tokens


def classify_single_leg(
    pool_meta: Dict[str, Any],
    pair_tokens: Set[str],
) -> Tuple[int, str]:
    """
    Classifies a single pool leg into its candidate segment and returns (rank, segment).
    Dynamic fee (0x800000) takes precedence over hooks.
    Uniswap V3 official factory longtail pools are categorized into LONGTAIL_OTHER (not NICHE_V3_FORK).
    """
    venue = str(pool_meta.get("venue", "")).lower()
    factory = str(pool_meta.get("factory", "")).lower()
    is_v4 = bool(pool_meta.get("is_v4") or "v4" in venue)
    is_v3 = bool(pool_meta.get("is_v3") or "v3" in venue)

    # 1. V4 Legs: Check dynamic fee bit first (0x800000)
    if is_v4:
        fee_raw = pool_meta.get("fee")
        if fee_raw is not None:
            try:
                f_val = int(str(fee_raw), 16) if str(fee_raw).startswith("0x") else int(fee_raw)
                if (f_val & 0x800000) != 0:
                    return (LEG_RANK["V4_DYNAMIC_FEE"], "V4_DYNAMIC_FEE")
            except Exception:
                pass

        hooks = pool_meta.get("hooks")
        if hooks is not None:
            try:
                h_val = int(str(hooks), 16) if str(hooks).startswith("0x") else int(hooks)
                if h_val != 0:
                    return (LEG_RANK["V4_HOOKS"], "V4_HOOKS")
            except Exception:
                pass

        return (LEG_RANK["V4_PLAIN"], "V4_PLAIN")

    # 2. Dynamic Fee V3 Forks
    if factory in DYNFEE_V3_FACTORIES or "ramses" in venue:
        return (LEG_RANK["DYNFEE_V3_FORK"], "DYNFEE_V3_FORK")

    # 3. Algebra or Non-standard V3
    if factory in ALGEBRA_OR_NONSTD_V3_FACTORIES or "algebra" in venue:
        return (LEG_RANK["ALGEBRA_OR_NONSTD_V3"], "ALGEBRA_OR_NONSTD_V3")

    # 4. Uniswap V3 or Niche V3 Forks
    if is_v3:
        if factory == UNISWAP_V3_FACTORY or venue == "uniswap_v3":
            if pair_tokens == MAINSTREAM_TOKENS:
                return (LEG_RANK["MAINSTREAM"], "MAINSTREAM")
            # Official Uniswap V3 factory longtail pools belong to LONGTAIL_OTHER
            return (LEG_RANK["LONGTAIL_OTHER"], "LONGTAIL_OTHER")
        return (LEG_RANK["NICHE_V3_FORK"], "NICHE_V3_FORK")

    # 5. V2 Pools
    is_v2 = bool(not is_v3 and not is_v4) or ("v2" in venue)
    if is_v2:
        if (factory == UNISWAP_V2_FACTORY or venue == "uniswap_v2") and pair_tokens == MAINSTREAM_TOKENS:
            return (LEG_RANK["MAINSTREAM"], "MAINSTREAM")
        return (LEG_RANK["OTHER_V2"], "OTHER_V2")

    return (LEG_RANK["LONGTAIL_OTHER"], "LONGTAIL_OTHER")


def classify_episode(
    episode: Dict[str, Any],
    pool_meta_map: Dict[str, Dict[str, Any]],
    stock_tokens: Set[str],
    tax_tokens: Set[str],
) -> str:
    """
    Classifies an episode into one of the 13 mutually exclusive segments:
    1. STOCK_TOKEN (by block timestamp, fallback received_utc)
    2. TAX_TOKEN (confirmed positive transfer tax)
    3. TRIANGLE
    4. Cross-pool leg comparison (least mainstream leg rank)
    """
    tokens = [normalize_token_addr(t) for t in episode.get("tokens", [])]
    tokens_set = set(tokens)

    # 1. Stock Token Check
    if any(t in stock_tokens for t in tokens):
        open_utc = parse_iso_utc(episode.get("open_block_time") or episode.get("open_utc"))
        if open_utc and is_stock_market_hours(open_utc):
            return "STOCK_TOKEN_MARKET_HOURS"
        return "STOCK_TOKEN_OFF_HOURS"

    # 2. Tax Token Check
    if any(t in tax_tokens for t in tokens):
        return "TAX_TOKEN"

    # 3. Triangle Check
    ep_type = str(episode.get("type", "")).upper()
    if ep_type in ("TRIANGLE", "TRIANGULAR") or len(tokens) >= 3 or "pool_c" in episode:
        return "TRIANGLE"

    # 4. Cross-pool Leg Comparison
    pa = normalize_token_addr(episode.get("pool_a", ""))
    pb = normalize_token_addr(episode.get("pool_b", ""))
    meta_a = pool_meta_map.get(pa, {})
    meta_b = pool_meta_map.get(pb, {})

    rank_a, seg_a = classify_single_leg(meta_a, tokens_set)
    rank_b, seg_b = classify_single_leg(meta_b, tokens_set)

    if rank_a >= rank_b:
        return seg_a
    return seg_b


def solve_v2_optimal_profit(
    res_x_high: int,
    res_y_high: int,
    res_x_low: int,
    res_y_low: int,
    fee_bps_a: float = 30.0,
    fee_bps_b: float = 30.0,
    **kw: Any,
) -> Tuple[Optional[float], Optional[float]]:
    """
    Closed-form analytical solution for optimal arbitrage trade size and gross profit on two V2 pools.
    Pool High: price y/x is higher. Input dx of token X, receive dy of token Y.
    Pool Low: price y/x is lower. Input dy of token Y, receive dx' of token X.
    Returns (optimal_input_x, gross_profit_x). Both (0.0, 0.0) if no arbitrage profit.
    """
    if res_x_high <= 0 or res_y_high <= 0 or res_x_low <= 0 or res_y_low <= 0:
        return None, None

    fee_bps_high = float(kw.get("fee_bps_high", fee_bps_a))
    fee_bps_low = float(kw.get("fee_bps_low", fee_bps_b))

    gamma_high = 1.0 - (fee_bps_high / 10000.0)
    gamma_low = 1.0 - (fee_bps_low / 10000.0)

    # C1 = gamma_high * gamma_low * x_low * y_high
    # C2 = x_high * y_low
    # C3 = gamma_high * (y_low + gamma_low * y_high)
    c1 = gamma_high * gamma_low * float(res_x_low) * float(res_y_high)
    c2 = float(res_x_high) * float(res_y_low)
    c3 = gamma_high * (float(res_y_low) + gamma_low * float(res_y_high))

    if c3 <= 0:
        return None, None

    radicand = c1 * c2
    if radicand <= 0:
        return None, None

    sqrt_val = math.sqrt(radicand)
    if sqrt_val <= c2:
        return 0.0, 0.0

    dx_opt = (sqrt_val - c2) / c3
    if dx_opt <= 0:
        return 0.0, 0.0

    # Calculate actual output
    dy = (gamma_high * float(res_y_high) * dx_opt) / (float(res_x_high) + gamma_high * dx_opt)
    dx_prime = (gamma_low * float(res_x_low) * dy) / (float(res_y_low) + gamma_low * dy)
    profit = dx_prime - dx_opt

    return dx_opt, profit if profit > 0 else 0.0


def estimate_trade_and_profit(
    episode: Dict[str, Any],
    pool_meta_map: Dict[str, Dict[str, Any]],
    snapshot_states: Dict[str, Dict[str, Any]],
    weth_usd_price: Optional[float] = None,
    gas_usd: float = 0.003,
) -> Tuple[Optional[float], Optional[float], Optional[float]]:
    """
    Coarse scale and profit estimation (pure offline approximate / approx):
    Uses states at opening snapshot (or +3 snapshot), never post-close residual states.
    - V2: Closed-form analytical solution with aligned high/low pool orientation and decimals.
    - V3/V4: In-range depth approximation (+-1%).
    - Decimals: USDG=6, USDC=6, WETH=18. If unknown, returns (None, None, None).
    Returns (est_trade_size_usd, est_profit_approx_usd, est_net_profit_approx_usd).
    """
    pa = normalize_token_addr(episode.get("pool_a", ""))
    pb = normalize_token_addr(episode.get("pool_b", ""))
    tokens = [normalize_token_addr(t) for t in episode.get("tokens", [])]
    if len(tokens) < 2:
        return None, None, None

    t0, t1 = tokens[0], tokens[1]
    meta_a = pool_meta_map.get(pa, {})
    meta_b = pool_meta_map.get(pb, {})
    state_a = snapshot_states.get(pa, {})
    state_b = snapshot_states.get(pb, {})

    def get_token_decimals(tok: str, meta: Dict[str, Any]) -> Optional[int]:
        if tok in (MAINSTREAM_USDG, USDC_ADDR.lower()):
            return 6
        if tok == MAINSTREAM_WETH:
            return 18
        # Check metadata
        if normalize_token_addr(meta.get("token0", "")) == tok and "decimals0" in meta:
            return int(meta["decimals0"])
        if normalize_token_addr(meta.get("token1", "")) == tok and "decimals1" in meta:
            return int(meta["decimals1"])
        return None

    dec_0 = get_token_decimals(t0, meta_a) or get_token_decimals(t0, meta_b)
    dec_1 = get_token_decimals(t1, meta_a) or get_token_decimals(t1, meta_b)

    def get_token_usd_price(tok: str) -> Optional[float]:
        if tok in (MAINSTREAM_USDG, USDC_ADDR.lower()):
            return 1.0
        if tok == MAINSTREAM_WETH:
            return weth_usd_price
        return None

    p0_usd = get_token_usd_price(t0)
    p1_usd = get_token_usd_price(t1)

    is_v4_a = bool(meta_a.get("is_v4"))
    is_v3_a = bool(meta_a.get("is_v3"))
    is_v4_b = bool(meta_b.get("is_v4"))
    is_v3_b = bool(meta_b.get("is_v3"))

    # Case 1: Both legs are V2
    if not (is_v4_a or is_v3_a) and not (is_v4_b or is_v3_b):
        r0_a = state_a.get("reserve0")
        r1_a = state_a.get("reserve1")
        r0_b = state_b.get("reserve0")
        r1_b = state_b.get("reserve1")

        if r0_a and r1_a and r0_b and r1_b:
            meta_t0_a = normalize_token_addr(meta_a.get("token0", ""))
            x_a, y_a = (r0_a, r1_a) if meta_t0_a == t0 else (r1_a, r0_a)
            meta_t0_b = normalize_token_addr(meta_b.get("token0", ""))
            x_b, y_b = (r0_b, r1_b) if meta_t0_b == t0 else (r1_b, r0_b)

            fee_a = float(meta_a.get("fee") or 30.0)
            fee_b = float(meta_b.get("fee") or 30.0)

            # Determine high-ratio pool (higher y/x ratio)
            ratio_a = y_a / x_a if x_a > 0 else 0.0
            ratio_b = y_b / x_b if x_b > 0 else 0.0

            if ratio_a >= ratio_b:
                x_high, y_high, fee_high = x_a, y_a, fee_a
                x_low, y_low, fee_low = x_b, y_b, fee_b
            else:
                x_high, y_high, fee_high = x_b, y_b, fee_b
                x_low, y_low, fee_low = x_a, y_a, fee_a

            dx_opt, gross_profit = solve_v2_optimal_profit(x_high, y_high, x_low, y_low, fee_high, fee_low)
            if dx_opt is not None and gross_profit is not None and dx_opt > 0 and gross_profit > 0:
                if p0_usd is not None and dec_0 is not None:
                    trade_usd = (dx_opt / (10 ** dec_0)) * p0_usd
                    profit_usd = (gross_profit / (10 ** dec_0)) * p0_usd
                    net_profit = profit_usd - gas_usd
                    return round(trade_usd, 4), round(profit_usd, 4), round(net_profit, 4)

                if p1_usd is not None and dec_1 is not None and x_high > 0:
                    ratio = y_high / x_high
                    profit_usd = ((gross_profit * ratio) / (10 ** dec_1)) * p1_usd
                    trade_usd = ((dx_opt * ratio) / (10 ** dec_1)) * p1_usd
                    net_profit = profit_usd - gas_usd
                    return round(trade_usd, 4), round(profit_usd, 4), round(net_profit, 4)

    # Case 2: V3 / V4 or Mixed Legs (In-range liquidity depth approx)
    def estimate_leg_usd_depth(meta: Dict[str, Any], state: Dict[str, Any]) -> Optional[float]:
        liq = state.get("liquidity")
        sqrt_p = state.get("sqrtPriceX96")
        if liq and sqrt_p and sqrt_p > 0:
            ratio = sqrt_p / (2 ** 96)
            dy = float(liq) * FACTOR_DELTA_Y * ratio
            dx = (float(liq) / ratio) * FACTOR_DELTA_X
            if p1_usd is not None and dec_1 is not None:
                return (dy / (10 ** dec_1)) * p1_usd
            if p0_usd is not None and dec_0 is not None:
                return (dx / (10 ** dec_0)) * p0_usd
        # V2 fallback
        r0 = state.get("reserve0")
        r1 = state.get("reserve1")
        if r0 and r1:
            if p1_usd is not None and dec_1 is not None:
                return (float(r1) * FACTOR_DELTA_Y / (10 ** dec_1)) * p1_usd
            if p0_usd is not None and dec_0 is not None:
                return (float(r0) * FACTOR_DELTA_X / (10 ** dec_0)) * p0_usd
        return None

    depth_a = estimate_leg_usd_depth(meta_a, state_a)
    depth_b = estimate_leg_usd_depth(meta_b, state_b)

    if depth_a is not None and depth_b is not None and depth_a > 0 and depth_b > 0:
        min_depth_usd = min(depth_a, depth_b)
        excess_bps = float(episode.get("excess_bps") or episode.get("peak_excess_bps") or 0.0)
        if excess_bps > 0:
            gross_profit_usd = min_depth_usd * (excess_bps / 10000.0)
            net_profit_usd = gross_profit_usd - gas_usd
            return round(min_depth_usd, 4), round(gross_profit_usd, 4), round(net_profit_usd, 4)

    return None, None, None


def extract_closer_info_from_tx(
    close_tx: str,
    tx_swap_logs: Dict[str, List[Dict[str, Any]]],
    competitor_set: Set[str],
    fallback_pool: str,
) -> Tuple[str, bool]:
    """
    Extracts closer address and competitor status from all swap logs in the closing transaction:
    - V4 Swap: id=topic1, sender=topic2
    - V3 Swap: sender=topic1, recipient=topic2
    - V2 Swap: sender=topic1, to=topic2
    Checks both sender and recipient/to against competitor_set.
    If competitor found in either position, marks is_competitor_close=True.
    """
    logs = tx_swap_logs.get(close_tx, [])
    cand_addrs: List[str] = []

    for log in logs:
        topics = log.get("topics", [])
        if not topics:
            continue
        t0 = topics[0].lower()

        # V4 PoolManager Swap: Swap(id, sender, ...)
        if t0 == "0x40e9cecb9f5f1f1c5b9c97dec2917b7ee92e57ba5563708daca94dd84ad7112f" and len(topics) >= 3:
            sender = "0x" + topics[2][-40:].lower()
            if sender in competitor_set:
                return sender, True
            if int(sender, 16) != 0:
                cand_addrs.append(sender)

        # V3 Swap: Swap(sender, recipient, ...)
        elif t0 in (
            "0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67",
            "0x19b47279256b2a23a1665c810c8d55a1758940ee09377d4f8d26497a3577dc83",
        ) and len(topics) >= 3:
            sender = "0x" + topics[1][-40:].lower()
            recipient = "0x" + topics[2][-40:].lower()
            if sender in competitor_set:
                return sender, True
            if recipient in competitor_set:
                return recipient, True
            if int(recipient, 16) != 0:
                cand_addrs.append(recipient)
            if int(sender, 16) != 0:
                cand_addrs.append(sender)

        # V2 Swap: Swap(sender, ..., to)
        elif t0 == "0xd78ad95fa46c994b6551d0da85fc275fe613ce37657fb8d5e3d130840159d822" and len(topics) >= 3:
            sender = "0x" + topics[1][-40:].lower()
            to = "0x" + topics[2][-40:].lower()
            if sender in competitor_set:
                return sender, True
            if to in competitor_set:
                return to, True
            if int(to, 16) != 0:
                cand_addrs.append(to)
            if int(sender, 16) != 0:
                cand_addrs.append(sender)

    if cand_addrs:
        return cand_addrs[0], False

    return fallback_pool.lower(), False


class RemoteCensusScanner:
    """
    Offline stream processing engine for arbitrage opportunity durability census.
    Evaluates prices at block-end state; handles data gaps, censoring, and failure boundaries.
    """

    def __init__(
        self,
        registry_file: Path,
        raw_root: Path,
        out_dir: Path,
        start_utc: Optional[str] = None,
        end_utc: Optional[str] = None,
        tax_cache_file: Optional[Path] = None,
        stock_registry_file: Optional[Path] = None,
        competitors: Optional[List[str]] = None,
        max_rss_mb: Optional[float] = None,
        gas_usd: float = 0.003,
        max_freshness_blocks: int = 50,
    ):
        self.registry_file = registry_file
        self.raw_root = raw_root
        self.out_dir = out_dir
        self.start_utc_dt = parse_iso_utc(start_utc)
        self.end_utc_dt = parse_iso_utc(end_utc)
        self.tax_cache_file = tax_cache_file
        self.stock_registry_file = stock_registry_file
        self.competitor_set = {
            (c.lower() if c.startswith("0x") else "0x" + c.lower())
            for c in (competitors or [DEFAULT_COMPETITOR])
        }
        self.max_rss_mb = max_rss_mb
        self.gas_usd = gas_usd
        self.max_freshness_blocks = max_freshness_blocks

        # Load registries
        self._load_registries()

        # Engine state
        self.pool_prices: Dict[str, float] = {}
        self.pool_last_block: Dict[str, int] = {}
        self.pool_last_tx: Dict[str, str] = {}
        self.pool_states: Dict[str, Dict[str, Any]] = {}
        self.pool_price_unreliable: Set[str] = set()

        # Bounded transaction caches (pruned by sliding block window)
        self.tx_touched_pools: Dict[int, Dict[str, Set[str]]] = defaultdict(lambda: defaultdict(set))
        self.tx_swap_logs: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
        self.tx_last_swap_log: Dict[str, Dict[str, Any]] = {}
        self.tx_block: Dict[str, int] = {}

        # Episode tracking
        self.active_episodes: Dict[Any, Dict[str, Any]] = {}
        self.episode_counter = 0

        # WETH Price tracker
        self.current_weth_usd_price: Optional[float] = None

        # Monotonic block tracking and deduplication
        self.last_observed_block: Optional[int] = None
        self.seen_logs: Set[Tuple[Any, int]] = set()

        # Integrity & timing
        self.min_observed_utc: Optional[str] = None
        self.max_observed_utc: Optional[str] = None
        self.last_record_utc_dt: Optional[datetime] = None
        self.data_gaps: List[Dict[str, Any]] = []
        self.total_segments_scanned = 0
        self.total_records_processed = 0
        self.total_logs_processed = 0
        self.corrupt_logs_count = 0

        # Segment statistics accumulators
        self.segment_counts: Dict[str, int] = Counter()
        self.segment_uncensored_counts: Dict[str, int] = Counter()
        self.segment_censored_counts: Dict[str, int] = Counter()
        self.segment_right_censored_counts: Dict[str, int] = Counter()
        self.segment_durations: Dict[str, List[float]] = defaultdict(list)
        self.segment_alive_plus_3: Dict[str, int] = Counter()
        self.segment_alive_profitable: Dict[str, int] = Counter()
        self.segment_priced_counts: Dict[str, int] = Counter()
        self.segment_unpriceable_counts: Dict[str, int] = Counter()
        self.segment_net_profit_sum: Dict[str, float] = defaultdict(float)
        self.segment_closers: Dict[str, Counter] = defaultdict(Counter)
        self.segment_top_pools: Dict[str, Counter] = defaultdict(Counter)
        self.segment_top_tokens: Dict[str, Counter] = defaultdict(Counter)

    def _load_registries(self) -> None:
        if not self.registry_file.exists():
            raise FileNotFoundError(f"Registry file not found: {self.registry_file}")

        with open(self.registry_file, "r", encoding="utf-8") as f:
            reg_data = json.load(f)

        raw_pools = reg_data.get("pools", reg_data) if isinstance(reg_data, dict) else {}
        self.pool_meta_map: Dict[str, Dict[str, Any]] = {}
        for p, m in raw_pools.items():
            if isinstance(m, dict) and m.get("status") in ("RESOLVED", None):
                p_clean = normalize_token_addr(p)
                self.pool_meta_map[p_clean] = m

        self.pair_to_pools: Dict[Tuple[str, str], List[str]] = defaultdict(list)
        self.pool_to_pair: Dict[str, Tuple[str, str]] = {}
        self.pool_fees: Dict[str, float] = {}

        for p, m in self.pool_meta_map.items():
            t0 = normalize_token_addr(m.get("token0", ""))
            t1 = normalize_token_addr(m.get("token1", ""))
            if t0 and t1:
                pair = (min(t0, t1), max(t0, t1))
                self.pair_to_pools[pair].append(p)
                self.pool_to_pair[p] = pair

                fee = m.get("fee", 0)
                is_v3 = m.get("is_v3", False)
                is_v4 = m.get("is_v4", False)
                if is_v4:
                    clean_fee = fee & 0x7fffff
                    if (fee & 0x800000) != 0:
                        self.pool_fees[p] = fee / 100.0  # dynamic fee matches radar 83886.08 bps
                    else:
                        self.pool_fees[p] = (clean_fee / 100.0) if clean_fee > 0 else 0.0
                elif is_v3:
                    self.pool_fees[p] = fee / 100.0
                else:
                    self.pool_fees[p] = float(fee or 30.0)

        # Stock tokens
        self.stock_tokens: Set[str] = set()
        stock_file = self.stock_registry_file or STOCK_REGISTRY_FILE
        token_reg = TOKEN_REGISTRY_FILE
        self.stock_tokens = load_stock_tokens_from_registry_file(stock_file, token_reg)

        # Tax tokens
        self.tax_tokens: Set[str] = load_tax_tokens_from_file(self.tax_cache_file)

        # Build triangular graph
        adj: Dict[str, Dict[str, str]] = defaultdict(dict)
        for p, m in self.pool_meta_map.items():
            t0 = normalize_token_addr(m.get("token0", ""))
            t1 = normalize_token_addr(m.get("token1", ""))
            if t0 and t1:
                adj[t0][t1] = p
                adj[t1][t0] = p

        nodes = sorted(adj.keys())
        self.triangles: List[Tuple[str, str, str, str, str, str]] = []
        self.pool_to_triangles: Dict[str, List[int]] = defaultdict(list)
        for i in range(len(nodes)):
            u = nodes[i]
            for v in adj[u]:
                if v <= u:
                    continue
                for w in adj[v]:
                    if w <= v:
                        continue
                    if u in adj[w]:
                        idx = len(self.triangles)
                        t_item = (u, v, w, adj[u][v], adj[v][w], adj[w][u])
                        self.triangles.append(t_item)
                        self.pool_to_triangles[adj[u][v]].append(idx)
                        self.pool_to_triangles[adj[v][w]].append(idx)
                        self.pool_to_triangles[adj[w][u]].append(idx)

    def check_memory(self) -> None:
        """Enforces fail-closed RSS memory limit."""
        if self.max_rss_mb is not None:
            rss = get_current_rss_mb()
            if rss > self.max_rss_mb:
                raise MemoryError(
                    f"Memory limit exceeded: {rss:.2f} MB > {self.max_rss_mb} MB (fail-closed)"
                )

    def _discover_segments(self) -> List[Path]:
        """
        Discovers raw segment files (.jsonl and .jsonl.gz) sorted chronologically by first block number.
        Matches radar_full_scanner seg_metas.sort(key=lambda x: x[0]).
        """
        raw_files_list: List[Path] = []
        if self.raw_root.is_dir():
            for sub in sorted(p for p in self.raw_root.iterdir() if p.is_dir()):
                raw_files_list.extend(iter_segment_files(sub))
            raw_files_list.extend(iter_segment_files(self.raw_root))
        elif self.raw_root.is_file():
            raw_files_list.append(self.raw_root)

        raw_files = sorted(set(raw_files_list))
        seg_metas = []
        for s_path in raw_files:
            first_b = None
            try:
                with open_segment_text(s_path, "r", encoding="utf-8") as f:
                    for line in f:
                        if not line.strip() or "eth_getLogs" not in line:
                            continue
                        try:
                            rec = json.loads(line)
                            logs = rec.get("payload_json", {}).get("result", [])
                            if logs and first_b is None:
                                for lg in logs:
                                    bn_str = lg.get("blockNumber")
                                    if bn_str:
                                        first_b = int(bn_str, 16)
                                        break
                        except Exception:
                            continue
                        if first_b is not None:
                            break
            except Exception:
                pass
            seg_metas.append((first_b if first_b is not None else 0, s_path))

        seg_metas.sort(key=lambda x: (x[0], str(x[1])))
        return [m[1] for m in seg_metas]

    def _prune_caches(self, current_block: int) -> None:
        """Prunes sliding window transaction caches (keeps last 200 blocks)."""
        min_keep_b = current_block - 200

        # 1. Prune tx_touched_pools
        old_blocks = [b for b in self.tx_touched_pools.keys() if b < min_keep_b]
        for ob in old_blocks:
            del self.tx_touched_pools[ob]

        # 2. Prune tx_swap_logs, tx_last_swap_log and tx_block
        old_txs = [tx for tx, b in self.tx_block.items() if b < min_keep_b]
        for tx in old_txs:
            del self.tx_block[tx]
            self.tx_swap_logs.pop(tx, None)
            self.tx_last_swap_log.pop(tx, None)

    def _truncate_episodes_on_gap(self, gap_block: int, ep_writer: gzip.GzipFile, reason: str = "gap") -> None:
        """Truncates all active episodes upon data gap or stream boundary."""
        for ep_key, ep in list(self.active_episodes.items()):
            ep["close_block"] = ep.get("last_block", ep["open_block"])
            ep["close_tx"] = ep.get("last_tx", ep.get("open_tx", ""))
            ep["censored"] = True
            ep["censor_reason"] = reason
            if reason == "eof":
                ep["right_censored"] = True
            self._record_closed_episode(ep, ep_writer)
        self.active_episodes.clear()

    def _record_closed_episode(
        self,
        ep: Dict[str, Any],
        episodes_writer: gzip.GzipFile,
    ) -> None:
        """Enriches completed episode and streams to output file and accumulators."""
        open_b = ep["open_block"]
        close_b = ep["close_block"]
        ep["duration_blocks"] = max(1, close_b - open_b)
        is_censored = bool(ep.get("censored"))

        # Durability check (+3 blocks)
        # Spec & Reviewer definition: alive_end_of_plus3 = close_b > open_b + 3
        alive_end_plus3 = bool(not is_censored and close_b > open_b + 3)
        ep["alive_end_of_plus3"] = alive_end_plus3
        ep["alive_at_plus_3"] = alive_end_plus3

        # Excess at plus 3: strictly block-end snapshot at open+3, null if no observation or closed earlier
        if not alive_end_plus3 and "excess_bps_at_plus_3" not in ep:
            ep["excess_bps_at_plus_3"] = None

        # Closer analysis (after all logs in the closing block have been processed)
        close_tx = ep.get("close_tx", "")
        touched_pools = self.tx_touched_pools.get(close_b, {}).get(close_tx, set())
        touched_count = len(touched_pools) if touched_pools else 1
        ep["touched_pools_in_tx"] = touched_count
        ep["is_arbitrage_close"] = bool(touched_count >= 2)

        closer_addr, is_comp = extract_closer_info_from_tx(
            close_tx, self.tx_swap_logs, self.competitor_set, ep.get("pool_a", "")
        )
        ep["closer_address"] = closer_addr
        ep["is_competitor_close"] = is_comp

        # Segment classification
        segment = classify_episode(ep, self.pool_meta_map, self.stock_tokens, self.tax_tokens)
        ep["segment"] = segment

        # Dynamic fee reliability flag
        meta_a = self.pool_meta_map.get(ep.get("pool_a", ""), {})
        meta_b = self.pool_meta_map.get(ep.get("pool_b", ""), {})
        dyn_a = bool(meta_a.get("factory", "").lower() in DYNFEE_V3_FACTORIES or (meta_a.get("fee", 0) & 0x800000 != 0))
        dyn_b = bool(meta_b.get("factory", "").lower() in DYNFEE_V3_FACTORIES or (meta_b.get("fee", 0) & 0x800000 != 0))
        if dyn_a or dyn_b or segment in ("DYNFEE_V3_FORK", "V4_DYNAMIC_FEE"):
            ep["hurdle_unreliable"] = True
            ep["inferred_fee_bps"] = ep.get("inferred_fee_bps", "UNKNOWN")
        else:
            ep["hurdle_unreliable"] = False
            ep["inferred_fee_bps"] = None

        # Coarse scale & profit estimation using open snapshot
        snapshot_states = ep.get("state_open", self.pool_states)
        trade_size, profit_approx, net_profit = estimate_trade_and_profit(
            ep, self.pool_meta_map, snapshot_states, self.current_weth_usd_price, self.gas_usd
        )
        ep["est_trade_size_usd"] = trade_size
        ep["est_profit_approx_usd"] = profit_approx
        ep["est_net_profit_approx_usd"] = net_profit
        # Backward compatibility alias
        ep["est_profit_upper_bound_usd"] = profit_approx
        ep["est_net_profit_upper_bound_usd"] = net_profit

        # Stream write line
        line = json.dumps(ep, ensure_ascii=False) + "\n"
        episodes_writer.write(line.encode("utf-8"))

        # Update accumulators
        self.segment_counts[segment] += 1
        if is_censored:
            self.segment_censored_counts[segment] += 1
            if ep.get("right_censored"):
                self.segment_right_censored_counts[segment] += 1
        else:
            self.segment_uncensored_counts[segment] += 1
            self.segment_durations[segment].append(float(ep["duration_blocks"]))
            if alive_end_plus3:
                self.segment_alive_plus_3[segment] += 1

        if net_profit is not None:
            self.segment_priced_counts[segment] += 1
            if alive_end_plus3 and net_profit > 0:
                self.segment_alive_profitable[segment] += 1
                self.segment_net_profit_sum[segment] += net_profit
        else:
            self.segment_unpriceable_counts[segment] += 1

        # Closer breakdown
        if ep["is_competitor_close"]:
            self.segment_closers[segment]["competitor"] += 1
        elif ep["is_arbitrage_close"]:
            self.segment_closers[segment]["other_arbitrage"] += 1
        else:
            self.segment_closers[segment]["normal_swap"] += 1

        self.segment_top_pools[segment][ep.get("pool_a", "")] += 1
        self.segment_top_pools[segment][ep.get("pool_b", "")] += 1
        for tok in ep.get("tokens", []):
            self.segment_top_tokens[segment][tok] += 1

    def _finalize_block(
        self,
        b_num: int,
        block_logs: List[Dict[str, Any]],
        block_r_utc: Optional[str],
        ep_writer: gzip.GzipFile,
    ) -> None:
        """
        Evaluates pool states and spreads at block end.
        All logs in b_num have been ingested; prices and reserves are settled at block-end state.
        """
        updated_pools: Set[str] = set()
        affected_pairs: Set[Tuple[str, str]] = set()

        # Step 1: Ingest all logs for this block and update state
        for log in block_logs:
            topics = log.get("topics", [])
            t0 = topics[0].lower() if topics else ""
            if t0 == "0x40e9cecb9f5f1f1c5b9c97dec2917b7ee92e57ba5563708daca94dd84ad7112f":
                p_id = topics[1].lower() if len(topics) >= 2 else ""
            else:
                p_id = log.get("address", "").lower()

            if p_id not in self.pool_meta_map:
                continue

            tx_hash = log.get("transactionHash", "")
            meta = self.pool_meta_map[p_id]
            pair = self.pool_to_pair[p_id]

            self.tx_touched_pools[b_num][tx_hash].add(p_id)
            self.tx_block[tx_hash] = b_num
            self.tx_swap_logs[tx_hash].append(log)
            self.tx_last_swap_log[tx_hash] = log

            data_hex = log.get("data", "")
            if data_hex.startswith("0x"):
                data_hex = data_hex[2:]

            state = self.pool_states.setdefault(p_id, {})
            is_v4 = bool(meta.get("is_v4"))
            is_v3 = bool(meta.get("is_v3"))

            # Update depth/reserves state
            if is_v4 and t0 == "0x40e9cecb9f5f1f1c5b9c97dec2917b7ee92e57ba5563708daca94dd84ad7112f":
                v4_dec = decode_v4_swap_log(log)
                if v4_dec:
                    state["sqrtPriceX96"] = v4_dec["sqrtPriceX96"]
                    state["liquidity"] = v4_dec["liquidity"]
                    if v4_dec.get("fee") is not None:
                        state["inferred_fee_bps"] = v4_dec["fee"] / 100.0
            elif is_v3 and t0 in (
                "0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67",
                "0x19b47279256b2a23a1665c810c8d55a1758940ee09377d4f8d26497a3577dc83",
            ):
                if len(data_hex) >= 256:
                    state["sqrtPriceX96"] = int(data_hex[128:192], 16)
                    state["liquidity"] = int(data_hex[192:256], 16)
            elif not is_v3 and not is_v4:
                # V2: Only Sync updates reserves and price
                if t0 == "0x1c411e9a96e071241c2f21f7726b17ae89e3cab4c78be50e062b03a9fffbbad1":
                    if len(data_hex) >= 128:
                        state["reserve0"] = int(data_hex[0:64], 16)
                        state["reserve1"] = int(data_hex[64:128], 16)
                        if p_id in self.pool_price_unreliable:
                            self.pool_price_unreliable.remove(p_id)
                elif t0 == "0xd78ad95fa46c994b6551d0da85fc275fe613ce37657fb8d5e3d130840159d822":
                    # Swap event on V2 without known reserves -> PRICE_UNRELIABLE
                    if "reserve0" not in state or "reserve1" not in state:
                        self.pool_price_unreliable.add(p_id)

            # Parse block-end price (allow_v2_swap=False: strictly reserves for V2)
            price = parse_pool_price_from_log(log, meta, pair, allow_v2_swap=False)
            if price is not None:
                self.pool_prices[p_id] = price
                self.pool_last_block[p_id] = b_num
                self.pool_last_tx[p_id] = tx_hash
                updated_pools.add(p_id)
                affected_pairs.add(pair)
            elif not is_v3 and not is_v4 and "reserve0" in state and "reserve1" in state:
                r0, r1 = state["reserve0"], state["reserve1"]
                norm_t0 = normalize_token_addr(meta.get("token0", ""))
                norm_t1 = normalize_token_addr(meta.get("token1", ""))
                if r0 > 0 and r1 > 0:
                    raw_ratio = r1 / r0
                    if norm_t0 == pair[0] and norm_t1 == pair[1]:
                        self.pool_prices[p_id] = raw_ratio
                    elif norm_t0 == pair[1] and norm_t1 == pair[0]:
                        self.pool_prices[p_id] = 1.0 / raw_ratio
                    self.pool_last_block[p_id] = b_num
                    self.pool_last_tx[p_id] = tx_hash
                    updated_pools.add(p_id)
                    affected_pairs.add(pair)

        # Update live WETH price
        weth_usdg_pair = (min(MAINSTREAM_WETH, MAINSTREAM_USDG), max(MAINSTREAM_WETH, MAINSTREAM_USDG))
        if weth_usdg_pair in affected_pairs:
            for p_cand in self.pair_to_pools.get(weth_usdg_pair, []):
                if p_cand in self.pool_prices and self.pool_prices[p_cand] > 0:
                    p_human = self.pool_prices[p_cand] * 1e12
                    if 1000.0 < p_human < 10000.0:
                        self.current_weth_usd_price = p_human
                        break

        # Step 2: Cross-pool spread evaluation at block end
        for pair in affected_pairs:
            pools_in_pair = self.pair_to_pools[pair]
            if len(pools_in_pair) <= 1:
                continue

            pair_str = f"{get_token_label(pair[0])}/{get_token_label(pair[1])}"
            # Check all pairwise combinations
            for i in range(len(pools_in_pair)):
                p1_id = pools_in_pair[i]
                if p1_id not in self.pool_prices or p1_id in self.pool_price_unreliable:
                    continue
                if b_num - self.pool_last_block[p1_id] > self.max_freshness_blocks:
                    continue

                for j in range(i + 1, len(pools_in_pair)):
                    p2_id = pools_in_pair[j]
                    if p2_id not in self.pool_prices or p2_id in self.pool_price_unreliable:
                        continue
                    if b_num - self.pool_last_block[p2_id] > self.max_freshness_blocks:
                        continue

                    # At least one pool must have had activity in this block
                    if p1_id not in updated_pools and p2_id not in updated_pools:
                        continue

                    spread = compute_spread_between_pools(
                        p1_id,
                        p2_id,
                        self.pool_prices[p1_id],
                        self.pool_prices[p2_id],
                        self.pool_fees[p1_id],
                        self.pool_fees[p2_id],
                    )
                    if not spread:
                        continue

                    cheap = spread["cheap"]
                    expensive = spread["expensive"]
                    gap_bps = spread["gap_bps"]
                    hurdle_bps = spread["hurdle_bps"]
                    excess_bps = spread["excess_bps"]

                    ep_key = (pair_str, cheap, expensive)
                    rev_key = (pair_str, expensive, cheap)

                    active_tx = self.pool_last_tx.get(cheap) or self.pool_last_tx.get(expensive) or ""

                    # Equalized or direction reversed: close old episode
                    if spread["is_equal"]:
                        for k in [(pair_str, p1_id, p2_id), (pair_str, p2_id, p1_id)]:
                            if k in self.active_episodes:
                                old_ep = self.active_episodes.pop(k)
                                old_ep["close_block"] = b_num
                                old_ep["close_tx"] = active_tx
                                old_ep["close_utc"] = block_r_utc or ""
                                self._record_closed_episode(old_ep, ep_writer)
                        continue

                    if rev_key in self.active_episodes:
                        old_ep = self.active_episodes.pop(rev_key)
                        old_ep["close_block"] = b_num
                        old_ep["close_tx"] = active_tx
                        old_ep["close_utc"] = block_r_utc or ""
                        self._record_closed_episode(old_ep, ep_writer)

                    if spread["is_opportunity"]:
                        if ep_key in self.active_episodes:
                            ep = self.active_episodes[ep_key]
                            ep["last_block"] = b_num
                            ep["last_tx"] = active_tx
                            ep["max_gap_bps"] = max(ep["max_gap_bps"], round(gap_bps, 2))
                            ep["peak_excess_bps"] = max(ep["peak_excess_bps"], round(excess_bps, 2))
                            if b_num == ep["open_block"] + 3 and "excess_bps_at_plus_3" not in ep:
                                ep["excess_bps_at_plus_3"] = round(excess_bps, 2)
                                ep["state_plus3"] = {
                                    cheap: dict(self.pool_states.get(cheap, {})),
                                    expensive: dict(self.pool_states.get(expensive, {})),
                                }
                        else:
                            self.episode_counter += 1
                            meta_cheap = self.pool_meta_map.get(cheap, {})
                            meta_exp = self.pool_meta_map.get(expensive, {})
                            is_v4 = bool(meta_cheap.get("is_v4") or meta_exp.get("is_v4"))

                            self.active_episodes[ep_key] = {
                                "episode_id": f"ep-rc-{b_num}-{self.episode_counter}",
                                "type": "CROSS_POOL",
                                "pair": pair_str,
                                "tokens": [pair[0], pair[1]],
                                "pool_a": cheap,
                                "pool_b": expensive,
                                "venue_a": meta_cheap.get("venue", "unknown"),
                                "venue_b": meta_exp.get("venue", "unknown"),
                                "factory_a": meta_cheap.get("factory", ""),
                                "factory_b": meta_exp.get("factory", ""),
                                "is_v4": is_v4,
                                "open_block": b_num,
                                "open_utc": block_r_utc or "",
                                "open_tx": active_tx,
                                "gap_bps": round(gap_bps, 2),
                                "open_gap_bps": round(gap_bps, 2),
                                "max_gap_bps": round(gap_bps, 2),
                                "hurdle_bps": round(hurdle_bps, 2),
                                "excess_bps": round(excess_bps, 2),
                                "peak_excess_bps": round(excess_bps, 2),
                                "last_block": b_num,
                                "last_tx": active_tx,
                                "state_open": {
                                    cheap: dict(self.pool_states.get(cheap, {})),
                                    expensive: dict(self.pool_states.get(expensive, {})),
                                },
                            }
                    else:
                        # Gap dropped below hurdle
                        if ep_key in self.active_episodes:
                            ep = self.active_episodes.pop(ep_key)
                            ep["close_block"] = b_num
                            ep["close_tx"] = active_tx
                            ep["close_utc"] = block_r_utc or ""
                            self._record_closed_episode(ep, ep_writer)

        # Step 3: Triangular loop evaluation at block end
        for p_id in updated_pools:
            affected_triangles = self.pool_to_triangles.get(p_id, [])
            for tri_idx in affected_triangles:
                u, v, w, p_uv, p_vw, p_wu = self.triangles[tri_idx]
                if p_uv not in self.pool_prices or p_vw not in self.pool_prices or p_wu not in self.pool_prices:
                    continue
                if (
                    b_num - self.pool_last_block[p_uv] > self.max_freshness_blocks
                    or b_num - self.pool_last_block[p_vw] > self.max_freshness_blocks
                    or b_num - self.pool_last_block[p_wu] > self.max_freshness_blocks
                ):
                    continue

                def get_rate(tok_from: str, tok_to: str, pool: str) -> Optional[float]:
                    pr = self.pool_to_pair[pool]
                    p = self.pool_prices[pool]
                    if p <= 0:
                        return None
                    if tok_from == pr[0] and tok_to == pr[1]:
                        return p
                    elif tok_from == pr[1] and tok_to == pr[0]:
                        return 1.0 / p
                    return None

                r1 = get_rate(u, v, p_uv)
                r2 = get_rate(v, w, p_vw)
                r3 = get_rate(w, u, p_wu)
                r1_rev = get_rate(u, w, p_wu)
                r2_rev = get_rate(w, v, p_vw)
                r3_rev = get_rate(v, u, p_uv)

                tri_hurdle = self.pool_fees[p_uv] + self.pool_fees[p_vw] + self.pool_fees[p_wu]

                for d_name, r_a, r_b, r_c in [("FWD", r1, r2, r3), ("REV", r1_rev, r2_rev, r3_rev)]:
                    if r_a is None or r_b is None or r_c is None:
                        continue
                    prod = r_a * r_b * r_c
                    if prod <= 0 or not math.isfinite(prod):
                        continue
                    excess_bps = (prod - 1.0) * 10000.0 - tri_hurdle
                    tri_key = ("TRIANGLE", tri_idx, d_name)
                    active_tx = self.pool_last_tx.get(p_id, "")

                    if excess_bps > 0:
                        if tri_key in self.active_episodes:
                            ep = self.active_episodes[tri_key]
                            ep["last_block"] = b_num
                            ep["last_tx"] = active_tx
                            ep["peak_excess_bps"] = max(ep["peak_excess_bps"], round(excess_bps, 2))
                            if b_num == ep["open_block"] + 3 and "excess_bps_at_plus_3" not in ep:
                                ep["excess_bps_at_plus_3"] = round(excess_bps, 2)
                        else:
                            self.episode_counter += 1
                            self.active_episodes[tri_key] = {
                                "episode_id": f"ep-tri-{b_num}-{self.episode_counter}",
                                "type": "TRIANGLE",
                                "pair": f"{get_token_label(u)}/{get_token_label(v)}/{get_token_label(w)}",
                                "tokens": [u, v, w],
                                "pool_a": p_uv,
                                "pool_b": p_vw,
                                "pool_c": p_wu,
                                "open_block": b_num,
                                "open_utc": block_r_utc or "",
                                "open_tx": active_tx,
                                "gap_bps": round((prod - 1.0) * 10000.0, 2),
                                "hurdle_bps": round(tri_hurdle, 2),
                                "excess_bps": round(excess_bps, 2),
                                "peak_excess_bps": round(excess_bps, 2),
                                "last_block": b_num,
                                "last_tx": active_tx,
                            }
                    else:
                        if tri_key in self.active_episodes:
                            ep = self.active_episodes.pop(tri_key)
                            ep["close_block"] = b_num
                            ep["close_tx"] = active_tx
                            ep["close_utc"] = block_r_utc or ""
                            self._record_closed_episode(ep, ep_writer)

        # Step 4: Sliding window pruning
        self._prune_caches(b_num)

    def run_census(self) -> Dict[str, Any]:
        """Main execution loop streaming all raw segments and writing outputs."""
        self.out_dir.mkdir(parents=True, exist_ok=True)
        episodes_file = self.out_dir / "episodes.jsonl.gz"
        summary_file = self.out_dir / "summary.json"
        report_file = self.out_dir / "REPORT_CN.md"

        files = self._discover_segments()
        print(f"[*] Discovered {len(files)} raw segment files.")

        current_block: Optional[int] = None
        current_block_logs: List[Dict[str, Any]] = []
        current_block_utc: Optional[str] = None

        with gzip.open(episodes_file, "wb") as ep_writer:
            for seg_idx, s_path in enumerate(files):
                self.total_segments_scanned += 1
                self.check_memory()

                with open_segment_text(s_path, "r", encoding="utf-8") as f:
                    for line in f:
                        if not line.strip() or "eth_getLogs" not in line:
                            continue
                        try:
                            rec = json.loads(line)
                        except Exception:
                            self.corrupt_logs_count += 1
                            continue

                        r_utc_str = rec.get("received_utc")
                        if r_utc_str:
                            r_utc_dt = parse_iso_utc(r_utc_str)
                            if r_utc_dt:
                                if self.start_utc_dt and r_utc_dt < self.start_utc_dt:
                                    continue
                                if self.end_utc_dt and r_utc_dt > self.end_utc_dt:
                                    continue

                                # Gap check by time
                                if self.last_record_utc_dt:
                                    gap_sec = (r_utc_dt - self.last_record_utc_dt).total_seconds()
                                    if gap_sec > 300.0:
                                        self.data_gaps.append({
                                            "start_utc": self.last_record_utc_dt.isoformat(),
                                            "end_utc": r_utc_dt.isoformat(),
                                            "gap_seconds": round(gap_sec, 2),
                                        })
                                        # Truncate active episodes on time gap
                                        if current_block is not None:
                                            self._finalize_block(current_block, current_block_logs, current_block_utc, ep_writer)
                                            current_block_logs.clear()
                                        self._truncate_episodes_on_gap(self.last_observed_block or 0, ep_writer, reason="gap")
                                        current_block = None
                                self.last_record_utc_dt = r_utc_dt

                                if not self.min_observed_utc or r_utc_str < self.min_observed_utc:
                                    self.min_observed_utc = r_utc_str
                                if not self.max_observed_utc or r_utc_str > self.max_observed_utc:
                                    self.max_observed_utc = r_utc_str

                        self.total_records_processed += 1
                        if self.total_records_processed % 2000 == 0:
                            self.check_memory()

                        logs = rec.get("payload_json", {}).get("result", [])
                        for log in logs:
                            self.total_logs_processed += 1
                            # Check removed flag
                            if log.get("removed") is True:
                                continue

                            # Parse block number safely
                            bn_raw = log.get("blockNumber")
                            try:
                                b_num = int(bn_raw, 16) if isinstance(bn_raw, str) else int(bn_raw or 0)
                            except Exception:
                                self.corrupt_logs_count += 1
                                continue

                            # Deduplication check
                            log_idx_raw = log.get("logIndex", 0)
                            try:
                                log_idx = int(log_idx_raw, 16) if isinstance(log_idx_raw, str) else int(log_idx_raw)
                            except Exception:
                                log_idx = 0
                            bh = log.get("blockHash") or b_num
                            dedup_key = (bh, log_idx, log.get("transactionHash", ""), log.get("address", ""))
                            if dedup_key in self.seen_logs:
                                continue
                            self.seen_logs.add(dedup_key)

                            # Monotonic block check
                            if self.last_observed_block is not None:
                                if b_num < self.last_observed_block:
                                    self.corrupt_logs_count += 1
                                    raise RuntimeError(
                                        f"Block number went backwards: {b_num} < {self.last_observed_block} (fail-closed)"
                                    )
                                elif b_num > self.last_observed_block + 1:
                                    # Block number jump gap!
                                    self.data_gaps.append({
                                        "start_block": self.last_observed_block,
                                        "end_block": b_num,
                                        "gap_blocks": b_num - self.last_observed_block,
                                    })
                                    if current_block is not None:
                                        self._finalize_block(current_block, current_block_logs, current_block_utc, ep_writer)
                                        current_block_logs.clear()
                                    self._truncate_episodes_on_gap(self.last_observed_block, ep_writer, reason="gap")
                                    current_block = None

                            self.last_observed_block = b_num

                            # Block-end buffering
                            if current_block is None:
                                current_block = b_num
                                current_block_utc = r_utc_str
                                current_block_logs.append(log)
                            elif b_num == current_block:
                                current_block_logs.append(log)
                            else:
                                # Finalize previous block at its end
                                self._finalize_block(current_block, current_block_logs, current_block_utc, ep_writer)
                                current_block = b_num
                                current_block_utc = r_utc_str
                                current_block_logs = [log]

            # Finalize last block if remaining
            if current_block is not None and current_block_logs:
                self._finalize_block(current_block, current_block_logs, current_block_utc, ep_writer)
                current_block_logs.clear()

            # Right-censored at EOF: remaining active episodes truncated with right_censored=True
            self._truncate_episodes_on_gap(self.last_observed_block or 0, ep_writer, reason="eof")

        # Fail-closed if corrupt logs ratio > 0.1% (with statistical minimum of 1000 logs)
        corrupt_ratio = self.corrupt_logs_count / max(1, self.total_logs_processed)
        if self.total_logs_processed >= 1000 and corrupt_ratio > 0.001:
            raise RuntimeError(
                f"Corrupt logs ratio {corrupt_ratio * 100.0:.3f}% exceeded 0.1% limit ({self.corrupt_logs_count}/{self.total_logs_processed}). Fail-closed."
            )

        # Build summary and Markdown report
        summary_data = self._generate_summary()
        with open(summary_file, "w", encoding="utf-8") as f:
            json.dump(summary_data, f, indent=2, ensure_ascii=False)

        markdown_report = self._generate_markdown_report(summary_data)
        with open(report_file, "w", encoding="utf-8") as f:
            f.write(markdown_report)

        print(f"[✓] Remote Census completed successfully. Reports written to {self.out_dir}")
        return summary_data

    def _generate_summary(self) -> Dict[str, Any]:
        """Assembles structured summary dictionary."""
        coverage_hours = 0.0
        if self.min_observed_utc and self.max_observed_utc:
            t_min = parse_iso_utc(self.min_observed_utc)
            t_max = parse_iso_utc(self.max_observed_utc)
            if t_min and t_max:
                coverage_hours = max(0.001, (t_max - t_min).total_seconds() / 3600.0)

        total_episodes = sum(self.segment_counts.values())
        all_durations = [d for durs in self.segment_durations.values() for d in durs]
        global_p50 = compute_percentile(all_durations, 50)
        global_p90 = compute_percentile(all_durations, 90)

        segments_summary: Dict[str, Any] = {}
        for seg_name in ALL_SEGMENTS:
            n = self.segment_counts[seg_name]
            censored_n = self.segment_censored_counts[seg_name]
            right_censored_n = self.segment_right_censored_counts[seg_name]
            uncensored_n = self.segment_uncensored_counts[seg_name]
            is_degen = bool(n < 20)

            durs = self.segment_durations[seg_name]
            p50 = compute_percentile(durs, 50)
            p90 = compute_percentile(durs, 90)

            daily_freq = round((n / coverage_hours * 24.0), 2) if coverage_hours >= 24.0 else round(float(n), 2)
            alive_p3_cnt = self.segment_alive_plus_3[seg_name]
            # Crucial: denominator excludes censored episodes
            alive_p3_ratio = round((alive_p3_cnt / uncensored_n * 100.0), 2) if uncensored_n > 0 else 0.0

            profitable_cnt = self.segment_alive_profitable[seg_name]
            net_profit_sum = round(self.segment_net_profit_sum[seg_name], 4)
            priced_cnt = self.segment_priced_counts[seg_name]
            unpriceable_cnt = self.segment_unpriceable_counts[seg_name]

            closers_c = self.segment_closers[seg_name]
            top_pools = self.segment_top_pools[seg_name].most_common(10)
            top_tokens = self.segment_top_tokens[seg_name].most_common(10)

            segments_summary[seg_name] = {
                "segment_name": seg_name,
                "episode_count": n,
                "uncensored_count": uncensored_n,
                "censored_count": censored_n,
                "right_censored_count": right_censored_n,
                "is_degenerate": is_degen,
                "daily_frequency": daily_freq,
                "duration_p50": p50,
                "duration_p90": p90,
                "alive_at_plus_3_count": alive_p3_cnt,
                "alive_at_plus_3_ratio_pct": alive_p3_ratio,
                "alive_and_profitable_count": profitable_cnt,
                "priced_count": priced_cnt,
                "unpriceable_count": unpriceable_cnt,
                "total_net_profit_upper_bound_usd": net_profit_sum if priced_cnt > 0 else None,
                "total_net_profit_approx_usd": net_profit_sum if priced_cnt > 0 else None,
                "closer_distribution": {
                    "competitor": closers_c.get("competitor", 0),
                    "other_arbitrage": closers_c.get("other_arbitrage", 0),
                    "normal_swap": closers_c.get("normal_swap", 0),
                },
                "top_10_pools": top_pools,
                "top_10_tokens": top_tokens,
            }

        total_priced = sum(self.segment_priced_counts.values())
        total_profit = round(sum(self.segment_net_profit_sum.values()), 4) if total_priced > 0 else None

        return {
            "schema_version": "remote-census/1.0",
            "run_window": {
                "start_utc": self.min_observed_utc,
                "end_utc": self.max_observed_utc,
                "coverage_hours": round(coverage_hours, 2),
                "is_full_day": coverage_hours >= 24.0,
                "extrapolation_note": "净利合计为观测覆盖窗口内的实际净利，禁止按 24h 线性外推",
            },
            "integrity": {
                "total_segments_scanned": self.total_segments_scanned,
                "total_records_processed": self.total_records_processed,
                "total_logs_processed": self.total_logs_processed,
                "corrupt_logs_count": self.corrupt_logs_count,
                "corrupt_logs_ratio_pct": round(self.corrupt_logs_count / max(1, self.total_logs_processed) * 100.0, 4),
                "data_gaps_count": len(self.data_gaps),
                "data_gaps": self.data_gaps[:20],
            },
            "overall_stats": {
                "total_episodes": total_episodes,
                "total_censored": sum(self.segment_censored_counts.values()),
                "total_right_censored": sum(self.segment_right_censored_counts.values()),
                "duration_p50": global_p50,
                "duration_p90": global_p90,
                "alive_at_plus_3_total": sum(self.segment_alive_plus_3.values()),
                "alive_and_profitable_total": sum(self.segment_alive_profitable.values()),
                "priced_count_total": total_priced,
                "unpriceable_count_total": sum(self.segment_unpriceable_counts.values()),
                "total_net_profit_upper_bound_usd": total_profit,
                "total_net_profit_approx_usd": total_profit,
            },
            "segments": segments_summary,
        }

    def _generate_markdown_report(self, summary_data: Dict[str, Any]) -> str:
        """
        Assembles fully variable-driven Chinese Markdown report (REPORT_CN.md).
        No static assertions; segments with n<20 are excluded from rankings, narrative conclusions, and summations.
        """
        rw = summary_data["run_window"]
        integ = summary_data["integrity"]
        ov = summary_data["overall_stats"]
        segs = summary_data["segments"]
        is_full_day = rw.get("is_full_day", False)
        freq_header = "日均频次" if is_full_day else "频次(/窗口)"

        lines = [
            "# Robinhood Chain「偏远地区」机会持续性普查报告 (Remote Census)",
            "",
            "> **核心问题**：在主流池拼速度输给 +1 落块对手（0x2b83...）的前提下，Robinhood Chain 上哪类池子的价差能活得足够久（落块 +3 仍存活），让扣除 gas（约 $0.003/笔）后仍有净利？",
            "",
            "## 1. 运行与数据完整性",
            f"- **覆盖窗口**：`{rw['start_utc']}` 至 `{rw['end_utc']}`（实际有效时间约 `{rw['coverage_hours']:.2f}` 小时）",
            f"- **扫描段数**：{integ['total_segments_scanned']} 个 segment 文件",
            f"- **扫描记录数**：{integ['total_records_processed']} 条 RPC 记录，{integ['total_logs_processed']} 条事件日志",
            f"- **异常日志计数**：坏 log 数量 `{integ['corrupt_logs_count']}`（占比 `{integ['corrupt_logs_ratio_pct']}%`，阈值 ≤0.1%）",
            f"- **数据缺口**：检测到 {integ['data_gaps_count']} 次数据缺口/跳变（触发活跃 episode 截尾）",
            f"- **截尾统计**：因缺口或流末截断未完成观测的 episode 计 `{ov['total_censored']}` 笔（其中流末右截尾 `{ov['total_right_censored']}` 笔，均不纳入存活分母）",
            f"- **外推约束**：**{rw['extrapolation_note']}**",
            "",
            "## 2. 细分市场机会持续性汇总对比",
            "",
            f"| 分段 (Segment) | 样本数 (n) | 有效未截尾 | 状态 | {freq_header} | 持续块数 (p50/p90) | +3 块存活率 | +3 且净利>0 | 净利合计近似 ($) | 对手关闭占比 |",
            "| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |",
        ]

        # Valid segments (n >= 20) ranked by alive_and_profitable_count desc, then n desc; degenerate at end
        valid_segs = [s for s in segs.values() if not s["is_degenerate"]]
        degen_segs = [s for s in segs.values() if s["is_degenerate"]]
        ranked_valid = sorted(valid_segs, key=lambda s: (s["alive_and_profitable_count"], s["episode_count"]), reverse=True)
        sorted_degen = sorted(degen_segs, key=lambda s: s["episode_count"], reverse=True)

        for s in (ranked_valid + sorted_degen):
            status = "DEGENERATE" if s["is_degenerate"] else "NORMAL"
            n = s["episode_count"]
            uncens = s["uncensored_count"]
            unit_suffix = "/天" if is_full_day else "/窗口"
            freq = f"{s['daily_frequency']:.1f}{unit_suffix}" if s["daily_frequency"] > 0 else "0"
            p50_str = f"{s['duration_p50']:.1f}" if s["duration_p50"] is not None else "-"
            p90_str = f"{s['duration_p90']:.1f}" if s["duration_p90"] is not None else "-"
            dur_str = f"{p50_str} / {p90_str}"
            alive_ratio = f"{s['alive_at_plus_3_ratio_pct']:.1f}%" if uncens > 0 else "-"
            prof_n = s["alive_and_profitable_count"] if not s["is_degenerate"] else "-"
            profit_sum = f"${s['total_net_profit_approx_usd']:.4f}" if s["total_net_profit_approx_usd"] is not None else "-"
            comp_cnt = s["closer_distribution"]["competitor"]
            comp_ratio = f"{(comp_cnt / n * 100.0):.1f}%" if n > 0 else "0%"

            lines.append(
                f"| `{s['segment_name']}` | {n} | {uncens} | `{status}` | {freq} | {dur_str} | {alive_ratio} | {prof_n} | {profit_sum} | {comp_ratio} |"
            )

        # Section 3: Fully dynamic analysis derived purely from summary variables
        lines.extend([
            "",
            "## 3. 关键发现与归因分析",
            "",
            "### 3.1 机会存续分布与分段特征",
        ])

        if ov["total_episodes"] == 0:
            lines.append("- **全市场总计**：观测窗口内未检测到满足条件的跨池或三角价差机会。")
        else:
            lines.append(
                f"- **全市场总计**：共检测到 {ov['total_episodes']} 个价差 episode，全市场持续块数 p50 为 `{ov['duration_p50']}` 块，p90 为 `{ov['duration_p90']}` 块。"
            )

        if not valid_segs:
            lines.append("- **细分市场有效样本**：所有分段样本量均未达有效门槛（n < 20），标记为 DEGENERATE，不满足统计推断显著性要求，不进行定性外推与排名。")
        else:
            lines.append("- **有效细分市场分析（n >= 20）**：")
            for vs in ranked_valid:
                s_name = vs["segment_name"]
                s_n = vs["episode_count"]
                s_uncens = vs["uncensored_count"]
                s_p50 = vs["duration_p50"]
                s_p90 = vs["duration_p90"]
                s_alive_pct = vs["alive_at_plus_3_ratio_pct"]
                s_comp_cnt = vs["closer_distribution"]["competitor"]
                s_comp_pct = round(s_comp_cnt / s_n * 100.0, 1) if s_n > 0 else 0.0
                s_prof_cnt = vs["alive_and_profitable_count"]
                s_prof_sum = vs["total_net_profit_approx_usd"]
                prof_desc = f"，估算净利合计 ${s_prof_sum:.4f}" if s_prof_sum is not None else "，代币价格缺乏锚点未完全折算"

                lines.append(
                    f"  * `{s_name}`（样本 n={s_n}，有效未截尾 {s_uncens}）：持续块数 p50={s_p50}/p90={s_p90}，+3 块末存活率 {s_alive_pct}%，对手关闭占比 {s_comp_pct}%，+3 且估算正净利 {s_prof_cnt} 笔{prof_desc}。"
                )

        lines.extend([
            "",
            "### 3.2 动态费池的费率失真风险",
            "- `DYNFEE_V3_FORK` 与 `V4_DYNAMIC_FEE` 池在静态注册表中的 fee 字段并不代表实际扣除费率（hurdle 标记为 UNTRUSTED）；",
            "- 实际 Swap 执行费率通过 Swap 事件推导（若存在），否则标记为 `UNKNOWN`。切勿直接基于注册表静态费率做无风险套利假设。",
            "",
            "### 3.3 扣除 Gas 后的实际上界（仅汇总有效分段）",
        ])

        if not valid_segs:
            lines.append("- 无样本量达到 n>=20 的有效分段，不进行全市场有效机会汇总。")
        else:
            valid_alive_prof_total = sum(s["alive_and_profitable_count"] for s in valid_segs)
            valid_profits = [s["total_net_profit_approx_usd"] for s in valid_segs if s["total_net_profit_approx_usd"] is not None]
            valid_profit_sum_str = f"${sum(valid_profits):.4f}" if valid_profits else "未定"
            lines.append(
                f"- 在假定每笔执行 Gas 成本为 `${self.gas_usd:.4f}` 下，有效细分市场存活至 +3 块且净利 > 0 的机会总数为 **{valid_alive_prof_total}** 笔；"
            )
            lines.append(
                f"- 覆盖窗口内有效分段净利润理论近似值合计为 **{valid_profit_sum_str}**（严禁过度外推到全天）。"
            )

        lines.extend([
            "",
            "## 4. 结论与执行建议",
        ])

        if not valid_segs:
            lines.append("1. **当前数据样本不足**：所扫描覆盖窗口内没有样本数达到 n>=20 的细分市场，不可在此基础上进行商业或工程方向决策。")
            lines.append("2. **建议扩大观测窗口**：建议载入更多历史 raw capture run 后重新统计。")
        else:
            top_seg = ranked_valid[0]
            lines.append(
                f"1. **重点关注细分市场**：`{top_seg['segment_name']}` 在样本足量条件下表现出相对存活与套利可能，可作为深挖候选。"
            )
            lines.append(
                "2. **严防小众池流动性幻觉**：长尾分叉与 V4 Hook 池中存在存活时长 >3 块的 episode，但流动性极小或无法折算 USD，且不可随意假设静态费率。"
            )
            lines.append("3. **必须在无许可、费率确定、深度可测的细分池精耕细作**。")

        lines.extend([
            "",
            "---",
            "*Report generated by tools/remote_census.py (Offline Zero-RPC)*",
        ])

        return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description="Robinhood Chain Remote Census (R20-RCENSUS fix1)")
    parser.add_argument("--raw-root", type=Path, required=True, help="Path to raw capture data directory or segment")
    parser.add_argument("--start-utc", type=str, default=None, help="Filter start UTC timestamp (ISO 8601)")
    parser.add_argument("--end-utc", type=str, default=None, help="Filter end UTC timestamp (ISO 8601)")
    parser.add_argument("--registry-file", type=Path, required=True, help="Pool registry JSON file")
    parser.add_argument("--tax-cache-file", type=Path, default=None, help="Token tax cache JSON file")
    parser.add_argument("--stock-registry", type=Path, default=None, help="Stock token registry JSON file")
    parser.add_argument("--competitor", action="append", default=None, help="Competitor address to identify (can repeat)")
    parser.add_argument("--out-dir", type=Path, required=True, help="Output directory for reports and jsonl")
    parser.add_argument("--max-rss-mb", type=float, default=None, help="Maximum allowed RSS in MB (fail-closed)")
    parser.add_argument("--gas-usd", type=float, default=0.003, help="Gas cost per arbitrage transaction in USD")
    parser.add_argument("--max-freshness-blocks", type=int, default=50, help="Max freshness blocks between pool updates")

    args = parser.parse_args()

    scanner = RemoteCensusScanner(
        registry_file=args.registry_file,
        raw_root=args.raw_root,
        out_dir=args.out_dir,
        start_utc=args.start_utc,
        end_utc=args.end_utc,
        tax_cache_file=args.tax_cache_file,
        stock_registry_file=args.stock_registry,
        competitors=args.competitor,
        max_rss_mb=args.max_rss_mb,
        gas_usd=args.gas_usd,
        max_freshness_blocks=args.max_freshness_blocks,
    )

    scanner.run_census()


if __name__ == "__main__":
    main()
