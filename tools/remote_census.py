#!/usr/bin/env python3
"""
tools/remote_census.py: "Remote Area" Arbitrage Opportunity Durability Census (R20-RCENSUS fix2)

Pure offline, zero RPC, zero network.  Reads raw capture segments (.jsonl / .jsonl.gz) and, for every
cross-pool price-spread episode (plus triangles), measures how many blocks it survives, whether it is
still alive at the end of block open+3, who closed it, and a zero-RPC profit approximation.

Design rules (fix2, answering REVIEW_CN.txt / REVIEW_ROUND2_CN.txt):

* Data model.  A raw record is one eth_getLogs response for the request window recorded in
  ``params_summary`` ([fromBlock, toBlock]).  Block numbers inside logs are SPARSE (blocks without a
  Swap emit no log), so block-number jumps are NOT gaps.  A gap exists only where the union of the
  recorded request windows (coverage) is not contiguous.  Coverage of a record that carries no usable
  window is inferred as [first log block, last log block] (sound: one response is one contiguous range
  query) and disclosed.
* Ordering.  Segments are read ordered by first block, but parallel / overlapping runs are merged with a
  bounded reorder buffer (``reorder_window_blocks``): logs are deduplicated by (blockHash|block,
  logIndex, tx, address), buffered per block, and blocks are processed in ascending order once they are
  older than ``max_seen_block - window``.  A log that arrives for an already processed block (beyond the
  window) is counted as ``late``; a getLogs response whose own logs go backwards in block number is a
  hard fail-closed error.
* Prices are block-END prices (all logs of a block are ingested before any spread is evaluated).  V2
  prices come only from Sync reserves; V2 pools seen only through Swap events are PRICE_UNRELIABLE and
  excluded (disclosed with counts).
* After a coverage gap all prices are forgotten (a price older than a gap is not a current price) and
  active episodes are truncated (censored, reason coverage_gap).  At stream end they are right-censored.
  Censored episodes already observed alive through open+3 count as KNOWN-alive; censored episodes with
  an undecided +3 status are excluded from the +3 denominator.  Episodes whose opening block is the first
  observation of a leg are flagged left_censored.
* close_tx = the tx inside the closing block whose log made the spread fall back to <= hurdle and stay
  there until block end (logs replayed in logIndex order, independent of registry order); open_tx is
  attributed the same way (the tx after which the spread stays above the hurdle until block end).
* Dynamic-fee V4 pools have no trustworthy hurdle: they never open regular episodes; they feed the
  separate V4_DYNAMIC_FEE_RAWGAP statistic (hurdle UNKNOWN, no profit).
* Bad data fails closed: >= max_corrupt_logs (10) bad logs/records or > 0.1% aborts the run.
* All report conclusions are generated from summary values; no unconditional assertions.
"""

from __future__ import annotations

import argparse
import bisect
import gzip
import heapq
import json
import math
import os
import re
import resource
import subprocess
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Set, Tuple
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.segment_io import iter_segment_files, open_segment_text
from tools.capture_integrity import extract_log_interval
from tools.block_time_index import BlockTimeIndex, load_anchors_from_file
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

V4_SWAP_TOPIC = "0x40e9cecb9f5f1f1c5b9c97dec2917b7ee92e57ba5563708daca94dd84ad7112f"
V3_SWAP_TOPICS = (
    "0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67",
    "0x19b47279256b2a23a1665c810c8d55a1758940ee09377d4f8d26497a3577dc83",
)
V2_SWAP_TOPIC = "0xd78ad95fa46c994b6551d0da85fc275fe613ce37657fb8d5e3d130840159d822"
V2_SYNC_TOPIC = "0x1c411e9a96e071241c2f21f7726b17ae89e3cab4c78be50e062b03a9fffbbad1"

# Mainstream Pair Constants
MAINSTREAM_WETH = WETH_ADDR.lower()
MAINSTREAM_USDG = USDG_ADDR.lower()
MAINSTREAM_USDC = USDC_ADDR.lower()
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

RAWGAP_SEGMENT = "V4_DYNAMIC_FEE_RAWGAP"

ALL_SEGMENTS: List[str] = [
    "STOCK_TOKEN_MARKET_HOURS",
    "STOCK_TOKEN_OFF_HOURS",
    "TAX_TOKEN",
    "TAX_UNKNOWN",
    "TRIANGLE",
    "V4_DYNAMIC_FEE",  # never observable as a regular segment (hurdle untrusted), see RAWGAP_SEGMENT
    RAWGAP_SEGMENT,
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
FACTOR_DELTA_Y = math.sqrt(1.01) - 1.0        # ~0.0049876 (token1 side, price +1%)
FACTOR_DELTA_X = 1.0 - 1.0 / math.sqrt(1.01)  # ~0.0049381 (token0 side, price +1%)

_HEX_RE = re.compile(r"^[0-9a-fA-F]*$")


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------

def parse_fee_int(value: Any) -> Optional[int]:
    """Parses a registry fee (int or '0x..' / decimal string). Returns None if not parseable."""
    if value is None or isinstance(value, bool):
        return None
    try:
        if isinstance(value, str):
            v = value.strip()
            return int(v, 16) if v.lower().startswith("0x") else int(float(v))
        if isinstance(value, float):
            return int(value)
        return int(value)
    except Exception:
        return None


def get_peak_rss_mb() -> float:
    """Peak resident memory of this process in MB (ru_maxrss); used for the fail-closed limit."""
    rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    if sys.platform == "darwin":
        return rss / (1024.0 * 1024.0)
    return rss / 1024.0


def get_current_rss_mb() -> float:
    """Current (not peak) resident memory in MB: /proc/self/statm on Linux, `ps` elsewhere."""
    try:
        with open("/proc/self/statm", "r", encoding="utf-8") as f:
            pages = int(f.read().split()[1])
        return pages * os.sysconf("SC_PAGE_SIZE") / (1024.0 * 1024.0)
    except Exception:
        pass
    try:
        out = subprocess.run(
            ["ps", "-o", "rss=", "-p", str(os.getpid())], capture_output=True, text=True, timeout=5
        ).stdout.strip()
        return float(out) / 1024.0
    except Exception:
        return get_peak_rss_mb()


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
    Exchange holidays are NOT modelled.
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


def percentile_from_counter(counts: Dict[int, int], q: float) -> Optional[float]:
    """Linear percentile over a {value: multiplicity} histogram (bounded memory)."""
    n = sum(counts.values())
    if n <= 0:
        return None
    keys = sorted(counts)
    if n == 1:
        return float(keys[0])
    idx = (q / 100.0) * (n - 1)
    i = int(math.floor(idx))
    f = idx - i

    def value_at(pos: int) -> float:
        acc = 0
        for k in keys:
            acc += counts[k]
            if pos < acc:
                return float(k)
        return float(keys[-1])

    if i >= n - 1:
        return float(keys[-1])
    lo = value_at(i)
    hi = value_at(i + 1)
    return float(lo + f * (hi - lo))


class CoverageSet:
    """Merged set of covered integer block intervals (adjacent intervals merge, like capture_integrity)."""

    def __init__(self) -> None:
        self.starts: List[int] = []
        self.ends: List[int] = []

    def add(self, s: int, e: int) -> None:
        if e < s:
            return
        i = bisect.bisect_left(self.ends, s - 1)
        j = i
        ns, ne = s, e
        while j < len(self.starts) and self.starts[j] <= e + 1:
            ns = min(ns, self.starts[j])
            ne = max(ne, self.ends[j])
            j += 1
        self.starts[i:j] = [ns]
        self.ends[i:j] = [ne]

    def holes(self, lo: int, hi: int) -> List[Tuple[int, int]]:
        """Uncovered integer blocks inside [lo, hi] as ascending (start, end) pairs."""
        out: List[Tuple[int, int]] = []
        p = lo
        i = bisect.bisect_left(self.ends, p)
        while p <= hi:
            if i >= len(self.starts) or self.starts[i] > p:
                end = hi if i >= len(self.starts) else min(hi, self.starts[i] - 1)
                out.append((p, end))
                p = end + 1
            else:
                p = self.ends[i] + 1
                i += 1
        return out

    def prune_through(self, x: int) -> None:
        """Forgets coverage <= x."""
        i = bisect.bisect_right(self.ends, x)
        del self.starts[:i]
        del self.ends[:i]
        if self.starts and self.starts[0] <= x:
            self.starts[0] = x + 1

    @property
    def first_start(self) -> Optional[int]:
        return self.starts[0] if self.starts else None


# ---------------------------------------------------------------------------
# Tax cache
# ---------------------------------------------------------------------------

def load_tax_status_from_file(cache_file: Optional[Path]) -> Dict[str, Set[str]]:
    """
    Loads the transfer-tax probe cache (rh_tax_probe_cache layout: "tax_results": {"<token>|<kind>|<recipient>":
    {"status", "deficit_bps", ...}}; legacy top-level token-address keys are also read).

    Returns {"tax": ..., "unknown": ..., "clean": ...}:
      tax     tokens with any measured deficit_bps > 1.0 (or legacy buy/sell tax > 0)
      unknown tokens whose only entries are failed / unmeasured (status TAX_PROBE_FAILED or deficit not numeric)
      clean   tokens with measured deficit <= 1.0 bps and no taxed entry
    A token that is absent from the cache is simply not probed (neither set).

    Fail-closed: a given-but-missing file, invalid JSON, a non-dict top level or a malformed
    "tax_results" raises (ValueError / FileNotFoundError).  cache_file=None -> all empty (not provided).
    """
    empty: Dict[str, Set[str]] = {"tax": set(), "unknown": set(), "clean": set()}
    if cache_file is None:
        return empty
    cache_file = Path(cache_file)
    if not cache_file.exists():
        raise FileNotFoundError(f"tax cache file not found: {cache_file} (fail-closed)")
    try:
        with open(cache_file, "r", encoding="utf-8") as f:
            data = json.load(f)
    except Exception as exc:
        raise ValueError(f"tax cache file corrupted: {cache_file}: {exc} (fail-closed)") from exc
    if not isinstance(data, dict):
        raise ValueError(f"tax cache top level must be an object: {cache_file} (fail-closed)")

    taxed: Set[str] = set()
    measured_clean: Set[str] = set()
    failed: Set[str] = set()

    tax_results = data.get("tax_results", {})
    if not isinstance(tax_results, dict):
        raise ValueError(f"tax cache 'tax_results' must be an object: {cache_file} (fail-closed)")
    for key, val in tax_results.items():
        if not isinstance(key, str) or not isinstance(val, dict):
            raise ValueError(f"tax cache entry malformed: {key!r} (fail-closed)")
        token = key.split("|")[0].lower()
        if not (token.startswith("0x") and len(token) == 42):
            continue
        status = str(val.get("status", "")).upper()
        deficit = val.get("deficit_bps")
        try:
            deficit_f = float(deficit) if deficit is not None else None
        except Exception:
            deficit_f = None
        if status == "TAX_PROBE_FAILED" or deficit_f is None or not math.isfinite(deficit_f):
            failed.add(token)
        elif deficit_f > 1.0:
            taxed.add(token)
        else:
            measured_clean.add(token)

    for k, val in data.items():
        if isinstance(k, str) and k.startswith("0x") and len(k) == 42:
            k_clean = k.lower()
            if isinstance(val, dict):
                try:
                    buy_tax = float(val.get("buy_tax_bps") or val.get("buy_tax") or 0)
                    sell_tax = float(val.get("sell_tax_bps") or val.get("sell_tax") or 0)
                    deficit = float(val.get("deficit_bps") or val.get("tax_bps") or 0)
                except Exception as exc:
                    raise ValueError(f"tax cache legacy entry malformed: {k} (fail-closed)") from exc
                if buy_tax > 0 or sell_tax > 0 or deficit > 1.0:
                    taxed.add(k_clean)
                else:
                    measured_clean.add(k_clean)
            elif isinstance(val, (int, float)) and not isinstance(val, bool):
                (taxed if val > 0 else measured_clean).add(k_clean)

    unknown = failed - taxed - measured_clean
    clean = measured_clean - taxed
    return {"tax": taxed, "unknown": unknown, "clean": clean}


def load_tax_tokens_from_file(cache_file: Optional[Path]) -> Set[str]:
    """Tokens with confirmed positive transfer tax (see load_tax_status_from_file; fail-closed on corruption)."""
    return load_tax_status_from_file(cache_file)["tax"]


# ---------------------------------------------------------------------------
# Segmentation
# ---------------------------------------------------------------------------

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
        f_val = parse_fee_int(pool_meta.get("fee"))
        if f_val is not None and (f_val & 0x800000) != 0:
            return (LEG_RANK["V4_DYNAMIC_FEE"], "V4_DYNAMIC_FEE")

        hooks = pool_meta.get("hooks")
        if hooks is not None:
            h_val = parse_fee_int(hooks)
            if h_val is not None and h_val != 0:
                return (LEG_RANK["V4_HOOKS"], "V4_HOOKS")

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
    tax_unknown_tokens: Optional[Set[str]] = None,
) -> str:
    """
    Classifies an episode into exactly one segment (priority order):
    1. STOCK_TOKEN_MARKET_HOURS / STOCK_TOKEN_OFF_HOURS (open time: block time if known, else received_utc)
    2. TAX_TOKEN (confirmed positive transfer tax)
    3. TAX_UNKNOWN (tax probe failed / unmeasured)
    4. TRIANGLE
    5. Cross-pool leg comparison (least mainstream leg rank)
    A hurdle-UNKNOWN episode is mapped to V4_DYNAMIC_FEE_RAWGAP by the scanner, not here.
    """
    tokens = [normalize_token_addr(t) for t in episode.get("tokens", [])]
    tokens_set = set(tokens)

    if any(t in stock_tokens for t in tokens):
        open_utc = parse_iso_utc(episode.get("open_block_time") or episode.get("open_utc"))
        if open_utc and is_stock_market_hours(open_utc):
            return "STOCK_TOKEN_MARKET_HOURS"
        return "STOCK_TOKEN_OFF_HOURS"

    if any(t in tax_tokens for t in tokens):
        return "TAX_TOKEN"

    if tax_unknown_tokens and any(t in tax_unknown_tokens for t in tokens):
        return "TAX_UNKNOWN"

    ep_type = str(episode.get("type", "")).upper()
    if ep_type in ("TRIANGLE", "TRIANGULAR") or len(tokens) >= 3 or "pool_c" in episode:
        return "TRIANGLE"

    pa = normalize_token_addr(episode.get("pool_a", ""))
    pb = normalize_token_addr(episode.get("pool_b", ""))
    meta_a = pool_meta_map.get(pa, {})
    meta_b = pool_meta_map.get(pb, {})

    rank_a, seg_a = classify_single_leg(meta_a, tokens_set)
    rank_b, seg_b = classify_single_leg(meta_b, tokens_set)

    if rank_a >= rank_b:
        return seg_a
    return seg_b


# ---------------------------------------------------------------------------
# Profit approximation (zero RPC, explicitly an approximation)
# ---------------------------------------------------------------------------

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

    dy = (gamma_high * float(res_y_high) * dx_opt) / (float(res_x_high) + gamma_high * dx_opt)
    dx_prime = (gamma_low * float(res_x_low) * dy) / (float(res_y_low) + gamma_low * dy)
    profit = dx_prime - dx_opt

    return dx_opt, profit if profit > 0 else 0.0


def _token_decimals(tok: str, metas: List[Dict[str, Any]]) -> Optional[int]:
    if tok in (MAINSTREAM_USDG, MAINSTREAM_USDC):
        return 6
    if tok == MAINSTREAM_WETH:
        return 18
    for meta in metas:
        if normalize_token_addr(meta.get("token0", "")) == tok and "decimals0" in meta:
            return int(meta["decimals0"])
        if normalize_token_addr(meta.get("token1", "")) == tok and "decimals1" in meta:
            return int(meta["decimals1"])
    return None


def _token_usd(tok: str, weth_usd_price: Optional[float]) -> Optional[float]:
    if tok in (MAINSTREAM_USDG, MAINSTREAM_USDC):
        return 1.0
    if tok == MAINSTREAM_WETH:
        return weth_usd_price
    return None


def _cl_leg(
    meta: Dict[str, Any], state: Dict[str, Any], pair: Tuple[str, str]
) -> Optional[Tuple[float, float]]:
    """
    Returns (sqrtP, L) of a leg in PAIR orientation (price = pair[1] per pair[0], raw units), treating
    V3/V4 in-range liquidity and V2 reserves (L = sqrt(xy), sqrtP = sqrt(y/x)) uniformly.
    """
    t0 = normalize_token_addr(meta.get("token0", ""))
    same = t0 == pair[0]
    liq = state.get("liquidity")
    sqrt_x96 = state.get("sqrtPriceX96")
    if liq and sqrt_x96 and sqrt_x96 > 0:
        s = sqrt_x96 / float(2 ** 96)
        return ((s if same else 1.0 / s), float(liq))
    r0 = state.get("reserve0")
    r1 = state.get("reserve1")
    if r0 and r1 and r0 > 0 and r1 > 0:
        x, y = (float(r0), float(r1)) if same else (float(r1), float(r0))
        return (math.sqrt(y / x), math.sqrt(x * y))
    return None


def _token1_raw_to_usd(
    amount_t1: float,
    sqrt_p: float,
    pair: Tuple[str, str],
    metas: List[Dict[str, Any]],
    weth_usd_price: Optional[float],
) -> Optional[float]:
    """Converts an amount of pair[1] (raw units) to USD via pair[1] or, failing that, pair[0]."""
    p1 = _token_usd(pair[1], weth_usd_price)
    d1 = _token_decimals(pair[1], metas)
    if p1 is not None and d1 is not None:
        return amount_t1 / (10 ** d1) * p1
    p0 = _token_usd(pair[0], weth_usd_price)
    d0 = _token_decimals(pair[0], metas)
    price_raw = sqrt_p * sqrt_p
    if p0 is not None and d0 is not None and price_raw > 0:
        return (amount_t1 / price_raw) / (10 ** d0) * p0
    return None


def estimate_trade_and_profit(
    episode: Dict[str, Any],
    pool_meta_map: Dict[str, Dict[str, Any]],
    snapshot_states: Dict[str, Dict[str, Any]],
    weth_usd_price: Optional[float] = None,
    gas_usd: float = 0.003,
    excess_bps: Optional[float] = None,
) -> Tuple[Optional[float], Optional[float], Optional[float]]:
    """
    Coarse scale and profit estimation for a two-pool episode (offline APPROXIMATION, not a quote).
    `snapshot_states` must be the block-end states at the open (or +3) snapshot, never post-close states.
    `excess_bps` (default episode["excess_bps"]) is the spread net of the hurdle at that snapshot.
    - V2 vs V2: exact closed-form optimum with fees (reserves from Sync).
    - Otherwise (V3/V4/mixed): constant-liquidity in-range model, two legs.  Closing an excess of eps
      moves N = eps * sqrtP * L_eff / 2 of pair[1] notional with profit eps*N/2 (L_eff = La*Lb/(La+Lb)),
      capped by the +-1% depth of the thinner leg (profit = eps*N - N^2*(1/La+1/Lb)/sqrtP).
    - Decimals: USDG=6, USDC=6, WETH=18, else meta decimals0/1; unknown -> None.  Never fills 0.
    Returns (est_trade_size_usd, est_profit_approx_usd, est_net_profit_approx_usd).
    """
    pa = normalize_token_addr(episode.get("pool_a", ""))
    pb = normalize_token_addr(episode.get("pool_b", ""))
    tokens = [normalize_token_addr(t) for t in episode.get("tokens", [])]
    if len(tokens) != 2:
        return None, None, None

    t0, t1 = tokens[0], tokens[1]
    pair = (t0, t1)
    meta_a = pool_meta_map.get(pa, {})
    meta_b = pool_meta_map.get(pb, {})
    state_a = snapshot_states.get(pa) or {}
    state_b = snapshot_states.get(pb) or {}
    if excess_bps is None:
        excess_bps = episode.get("excess_bps")
    if excess_bps is None:
        return None, None, None
    metas = [meta_a, meta_b]

    is_cl_a = bool(meta_a.get("is_v4") or meta_a.get("is_v3"))
    is_cl_b = bool(meta_b.get("is_v4") or meta_b.get("is_v3"))

    # Case 1: both legs are V2 -> exact closed form
    if not is_cl_a and not is_cl_b:
        r0_a, r1_a = state_a.get("reserve0"), state_a.get("reserve1")
        r0_b, r1_b = state_b.get("reserve0"), state_b.get("reserve1")
        if r0_a and r1_a and r0_b and r1_b:
            same_a = normalize_token_addr(meta_a.get("token0", "")) == t0
            x_a, y_a = (r0_a, r1_a) if same_a else (r1_a, r0_a)
            same_b = normalize_token_addr(meta_b.get("token0", "")) == t0
            x_b, y_b = (r0_b, r1_b) if same_b else (r1_b, r0_b)
            fee_a = float(meta_a.get("fee") or 30.0)
            fee_b = float(meta_b.get("fee") or 30.0)

            # High pool = higher y/x (X sells dearer there)
            if y_a / x_a >= y_b / x_b:
                x_high, y_high, fee_high = x_a, y_a, fee_a
                x_low, y_low, fee_low = x_b, y_b, fee_b
            else:
                x_high, y_high, fee_high = x_b, y_b, fee_b
                x_low, y_low, fee_low = x_a, y_a, fee_a

            dx_opt, gross_profit = solve_v2_optimal_profit(x_high, y_high, x_low, y_low, fee_high, fee_low)
            if dx_opt is None or gross_profit is None:
                return None, None, None
            if dx_opt <= 0 or gross_profit <= 0:
                return 0.0, 0.0, round(-gas_usd, 4)  # priced, no profitable size at the snapshot

            p0_usd = _token_usd(t0, weth_usd_price)
            dec_0 = _token_decimals(t0, metas)
            if p0_usd is not None and dec_0 is not None:
                trade_usd = (dx_opt / (10 ** dec_0)) * p0_usd
                profit_usd = (gross_profit / (10 ** dec_0)) * p0_usd
                return round(trade_usd, 4), round(profit_usd, 4), round(profit_usd - gas_usd, 4)
            p1_usd = _token_usd(t1, weth_usd_price)
            dec_1 = _token_decimals(t1, metas)
            if p1_usd is not None and dec_1 is not None and x_high > 0:
                ratio = y_high / x_high
                profit_usd = ((gross_profit * ratio) / (10 ** dec_1)) * p1_usd
                trade_usd = ((dx_opt * ratio) / (10 ** dec_1)) * p1_usd
                return round(trade_usd, 4), round(profit_usd, 4), round(profit_usd - gas_usd, 4)
        return None, None, None

    # Case 2: V3 / V4 / mixed legs -> constant-liquidity in-range model
    leg_a = _cl_leg(meta_a, state_a, pair)
    leg_b = _cl_leg(meta_b, state_b, pair)
    if leg_a is None or leg_b is None:
        return None, None, None
    s_a, l_a = leg_a
    s_b, l_b = leg_b
    if l_a <= 0 or l_b <= 0 or s_a <= 0 or s_b <= 0:
        return None, None, None

    eps = float(excess_bps) / 10000.0
    if eps <= 0:
        return 0.0, 0.0, round(-gas_usd, 4)
    l_eff = l_a * l_b / (l_a + l_b)
    s = s_a
    n_star = eps * s * l_eff / 2.0
    n_cap = min(l_a * s_a, l_b * s_b) * FACTOR_DELTA_Y  # +1% price move of the thinner leg (pair[1] units)
    if n_star <= n_cap:
        n = n_star
        profit = eps * n / 2.0
    else:
        n = n_cap
        profit = eps * n - (n * n / s) * (1.0 / l_a + 1.0 / l_b)

    trade_usd = _token1_raw_to_usd(n, s, pair, metas, weth_usd_price)
    profit_usd = _token1_raw_to_usd(max(profit, 0.0), s, pair, metas, weth_usd_price)
    if trade_usd is None or profit_usd is None:
        return None, None, None
    return round(trade_usd, 4), round(profit_usd, 4), round(profit_usd - gas_usd, 4)


def estimate_triangle_upper_bound(
    episode: Dict[str, Any],
    pool_meta_map: Dict[str, Dict[str, Any]],
    snapshot_states: Dict[str, Dict[str, Any]],
    weth_usd_price: Optional[float] = None,
    gas_usd: float = 0.003,
    excess_bps: Optional[float] = None,
) -> Tuple[Optional[float], Optional[float], Optional[float]]:
    """
    LOOSE UPPER BOUND for a three-leg loop: trade size <= the thinnest leg's +-1% depth (USD, each leg priced
    through its own token pair), profit <= size * excess.  None if any leg is unpriceable or has no state.
    """
    if excess_bps is None:
        excess_bps = episode.get("excess_bps")
    if excess_bps is None:
        return None, None, None
    depths: List[float] = []
    for key in ("pool_a", "pool_b", "pool_c"):
        pid = normalize_token_addr(episode.get(key, ""))
        meta = pool_meta_map.get(pid, {})
        state = snapshot_states.get(pid) or {}
        t0 = normalize_token_addr(meta.get("token0", ""))
        t1 = normalize_token_addr(meta.get("token1", ""))
        if not t0 or not t1:
            return None, None, None
        pair = (min(t0, t1), max(t0, t1))
        leg = _cl_leg(meta, state, pair)
        if leg is None:
            return None, None, None
        s, l = leg
        usd = _token1_raw_to_usd(l * s * FACTOR_DELTA_Y, s, pair, [meta], weth_usd_price)
        if usd is None:
            return None, None, None
        depths.append(usd)
    size = min(depths)
    eps = float(excess_bps) / 10000.0
    gross = max(size * eps, 0.0)
    return round(size, 4), round(gross, 4), round(gross - gas_usd, 4)


# ---------------------------------------------------------------------------
# Closer identification
# ---------------------------------------------------------------------------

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
    """
    logs = tx_swap_logs.get(close_tx, [])
    cand_addrs: List[str] = []

    for log in logs:
        topics = log.get("topics", [])
        if not topics:
            continue
        t0 = topics[0].lower()

        if t0 == V4_SWAP_TOPIC and len(topics) >= 3:
            sender = "0x" + topics[2][-40:].lower()
            if sender in competitor_set:
                return sender, True
            if int(sender, 16) != 0:
                cand_addrs.append(sender)

        elif t0 in V3_SWAP_TOPICS and len(topics) >= 3:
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

        elif t0 == V2_SWAP_TOPIC and len(topics) >= 3:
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


def signed_pair_excess_bps(price_cheap: Optional[float], price_exp: Optional[float], threshold_bps: float) -> Optional[float]:
    """Signed excess (bps) of the ORIGINAL orientation: (p_expensive - p_cheap)/p_cheap - threshold."""
    if price_cheap is None or price_exp is None:
        return None
    if price_cheap <= 0 or price_exp <= 0 or not (math.isfinite(price_cheap) and math.isfinite(price_exp)):
        return None
    return (price_exp - price_cheap) / price_cheap * 10000.0 - threshold_bps


# ---------------------------------------------------------------------------
# Scanner
# ---------------------------------------------------------------------------

def _rate(price: float, pair: Tuple[str, str], tok_from: str, tok_to: str) -> Optional[float]:
    if price <= 0:
        return None
    if tok_from == pair[0] and tok_to == pair[1]:
        return price
    if tok_from == pair[1] and tok_to == pair[0]:
        return 1.0 / price
    return None


class RemoteCensusScanner:
    """
    Offline stream processing engine for arbitrage opportunity durability census.
    Evaluates prices at block-end state; handles coverage gaps, censoring and failure boundaries.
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
        reorder_window_blocks: int = 1000,
        max_corrupt_logs: int = 10,
        max_corrupt_ratio: float = 0.001,
        rawgap_floor_bps: float = 10.0,
        block_time_anchors_file: Optional[Path] = None,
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
        self.window = max(1, int(reorder_window_blocks))
        self.max_corrupt_logs = int(max_corrupt_logs)
        self.max_corrupt_ratio = float(max_corrupt_ratio)
        self.rawgap_floor_bps = float(rawgap_floor_bps)
        self.block_time_index: Optional[BlockTimeIndex] = None
        if block_time_anchors_file is not None:
            anchors = load_anchors_from_file(block_time_anchors_file)
            if anchors:
                self.block_time_index = BlockTimeIndex(anchors)

        self._load_registries()

        # Price state (forgotten across coverage gaps)
        self.pool_prices: Dict[str, float] = {}
        self.pool_last_block: Dict[str, int] = {}
        self.pool_first_obs: Dict[str, int] = {}
        self.pool_states: Dict[str, Dict[str, Any]] = {}
        self.pool_price_unreliable: Set[str] = set()
        self.current_weth_usd_price: Optional[float] = None

        # Sticky observation sets (disclosure only; never reset)
        self.v2_sync_seen: Set[str] = set()
        self.v2_swap_seen: Set[str] = set()
        self.dyn_v4_observed: Set[str] = set()

        # Episode tracking
        self.active_episodes: Dict[Tuple, Dict[str, Any]] = {}
        self.active_index: Dict[Tuple, Set[Tuple]] = defaultdict(set)
        self.episode_counter = 0
        self._ep_writer: Optional[Any] = None

        # Ordering / coverage / dedup (all bounded by the block window)
        self.pending: Dict[int, Dict[str, Any]] = {}
        self.pending_heap: List[int] = []
        self.dedup: Dict[int, Set[Tuple]] = {}
        self.coverage = CoverageSet()
        self.final_through: Optional[int] = None
        self.max_seen_block: Optional[int] = None
        self.span_start_block: Optional[int] = None
        self.gap_blocks_total = 0
        self.data_gaps: List[Dict[str, Any]] = []
        self._seq = 0

        # Integrity & timing
        self.min_observed_utc: Optional[str] = None
        self.max_observed_utc: Optional[str] = None
        self.total_segments_scanned = 0
        self.total_records_processed = 0
        self.total_logs_processed = 0
        self.corrupt_logs_count = 0
        self.corrupt_records_count = 0
        self.records_without_result = 0
        self.records_without_coverage = 0
        self.coverage_inferred_records = 0
        self.interval_mismatch_records = 0
        self.removed_logs_ignored = 0
        self.duplicate_logs_ignored = 0
        self.late_logs_dropped = 0
        self.conflicting_blockhash_logs = 0

        # Segment statistics accumulators
        self.seg: Dict[str, Dict[str, Any]] = {}

    # ------------------------------------------------------------------ registry
    def _load_registries(self) -> None:
        if not self.registry_file.exists():
            raise FileNotFoundError(f"Registry file not found: {self.registry_file}")

        with open(self.registry_file, "r", encoding="utf-8") as f:
            reg_data = json.load(f)

        raw_pools = reg_data.get("pools", reg_data) if isinstance(reg_data, dict) else None
        if not isinstance(raw_pools, dict):
            raise ValueError("registry file must be an object (optionally with a 'pools' object)")

        self.pool_meta_map: Dict[str, Dict[str, Any]] = {}
        self.pair_to_pools: Dict[Tuple[str, str], List[str]] = defaultdict(list)
        self.pool_to_pair: Dict[str, Tuple[str, str]] = {}
        self.pool_fees: Dict[str, float] = {}
        self.dyn_v4_pools: Set[str] = set()
        self.pool_unreliable_reasons: Dict[str, List[str]] = {}
        self.v2_pools: Set[str] = set()
        self.registry_stats: Dict[str, int] = Counter()

        for p, m in raw_pools.items():
            self.registry_stats["entries_total"] += 1
            if not isinstance(m, dict):
                self.registry_stats["malformed"] += 1
                continue
            if m.get("status") not in ("RESOLVED", None):
                self.registry_stats["unresolved_skipped"] += 1
                continue
            t0_raw, t1_raw = m.get("token0"), m.get("token1")
            if not (isinstance(t0_raw, str) and isinstance(t1_raw, str) and t0_raw and t1_raw):
                self.registry_stats["malformed"] += 1
                continue
            venue = str(m.get("venue", "")).lower()
            is_v4 = bool(m.get("is_v4") or "v4" in venue)
            is_v3 = bool(m.get("is_v3") or "v3" in venue) and not is_v4
            fee_raw = parse_fee_int(m.get("fee")) if m.get("fee") is not None else None
            if (is_v3 or is_v4) and fee_raw is None:
                self.registry_stats["malformed"] += 1
                continue
            if not (is_v3 or is_v4) and m.get("fee") is not None and fee_raw is None:
                self.registry_stats["malformed"] += 1
                continue

            p_clean = normalize_token_addr(str(p))
            t0 = normalize_token_addr(t0_raw)
            t1 = normalize_token_addr(t1_raw)
            self.pool_meta_map[p_clean] = m
            pair = (min(t0, t1), max(t0, t1))
            self.pair_to_pools[pair].append(p_clean)
            self.pool_to_pair[p_clean] = pair

            reasons: List[str] = []
            if is_v4:
                self.registry_stats["v4_total"] += 1
                if (fee_raw & 0x800000) != 0:
                    # Dynamic fee: registry fee is NOT a hurdle; lower bound 0 (RAWGAP uses it with a floor).
                    self.dyn_v4_pools.add(p_clean)
                    self.pool_fees[p_clean] = 0.0
                    self.registry_stats["v4_dynamic_fee"] += 1
                else:
                    self.pool_fees[p_clean] = (fee_raw & 0x7FFFFF) / 100.0
                h_val = parse_fee_int(m.get("hooks")) if m.get("hooks") is not None else None
                if h_val:
                    reasons.append("V4_HOOKS_MAY_ALTER_FEE")
                    self.registry_stats["v4_hooks"] += 1
            elif is_v3:
                self.registry_stats["v3_total"] += 1
                self.pool_fees[p_clean] = fee_raw / 100.0
                factory = str(m.get("factory", "")).lower()
                if factory in DYNFEE_V3_FACTORIES or "ramses" in venue:
                    reasons.append("DYNFEE_V3_FORK")
                elif factory in ALGEBRA_OR_NONSTD_V3_FACTORIES or "algebra" in venue:
                    reasons.append("ALGEBRA_DYNAMIC_FEE")
            else:
                self.registry_stats["v2_total"] += 1
                self.v2_pools.add(p_clean)
                self.pool_fees[p_clean] = float(m.get("fee") or 30.0)
            if reasons:
                self.pool_unreliable_reasons[p_clean] = reasons

        del reg_data, raw_pools

        # Stock tokens
        stock_file = self.stock_registry_file or STOCK_REGISTRY_FILE
        self.stock_tokens: Set[str] = load_stock_tokens_from_registry_file(stock_file, TOKEN_REGISTRY_FILE)

        # Tax tokens (fail-closed on corrupt / missing explicit cache)
        self.tax_cache_provided = self.tax_cache_file is not None
        status = load_tax_status_from_file(self.tax_cache_file)
        self.tax_tokens: Set[str] = status["tax"]
        self.tax_unknown_tokens: Set[str] = status["unknown"]
        self.tax_clean_tokens: Set[str] = status["clean"]
        self._tax_known: Set[str] = self.tax_tokens | self.tax_unknown_tokens | self.tax_clean_tokens

        # Triangular graph (one pool per token pair, like the radar); dynamic-fee V4 legs have no hurdle
        adj: Dict[str, Dict[str, str]] = defaultdict(dict)
        for p, pr in self.pool_to_pair.items():
            adj[pr[0]][pr[1]] = p
            adj[pr[1]][pr[0]] = p

        self.triangles: List[Tuple[str, str, str, str, str, str]] = []
        self.pool_to_triangles: Dict[str, List[int]] = defaultdict(list)
        self.triangles_total = 0
        self.triangles_excluded_dynfee = 0
        for u in sorted(adj.keys()):
            adj_u = adj[u]
            for v in adj_u:
                if v <= u:
                    continue
                adj_v = adj[v]
                for w in (adj_v.keys() & adj_u.keys()):
                    if w <= v:
                        continue
                    self.triangles_total += 1
                    legs = (adj[u][v], adj[v][w], adj[w][u])
                    if any(x in self.dyn_v4_pools for x in legs):
                        self.triangles_excluded_dynfee += 1
                        continue
                    idx = len(self.triangles)
                    self.triangles.append((u, v, w, legs[0], legs[1], legs[2]))
                    for leg in legs:
                        self.pool_to_triangles[leg].append(idx)

    # ------------------------------------------------------------------ misc
    def check_memory(self) -> None:
        """Enforces fail-closed RSS memory limit (peak RSS, conservative)."""
        if self.max_rss_mb is not None:
            rss = get_peak_rss_mb()
            if rss > self.max_rss_mb:
                raise MemoryError(
                    f"Memory limit exceeded: {rss:.2f} MB > {self.max_rss_mb} MB (fail-closed)"
                )

    def _discover_segments(self) -> List[Path]:
        """
        Discovers raw segment files (.jsonl and .jsonl.gz) ordered by first block number
        (ties by path). Overlap between runs is resolved by the reorder buffer, not by this order.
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
                            if logs:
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

    def _segstat(self, name: str) -> Dict[str, Any]:
        st = self.seg.get(name)
        if st is None:
            st = {
                "n": 0, "uncensored": 0, "censored": 0, "right_censored": 0, "gap_censored": 0, "left_censored": 0,
                "dur_unc": Counter(), "dur_all_lb": Counter(),
                "alive_den": 0, "alive_true": 0,
                "alive_priced": 0, "alive_unpriceable": 0, "alive_profitable": 0, "profit_sum": 0.0,
                "open_priced": 0, "open_unpriceable": 0,
                "closers": Counter(), "closed": 0,
                "hurdle_unreliable": 0,
                "time_sources": Counter(), "tax_unprobed": 0,
                "top_pools": Counter(), "top_tokens": Counter(),
                "rawgap_underlying": Counter(),
            }
            self.seg[name] = st
        return st

    # ------------------------------------------------------------------ ingest
    def _validate_log(self, log: Any) -> Optional[Tuple[int, int]]:
        """Returns (block, logIndex) for a structurally valid log, else None (counted as corrupt by caller)."""
        if not isinstance(log, dict):
            return None
        try:
            bn_raw = log.get("blockNumber")
            if isinstance(bn_raw, str):
                b_num = int(bn_raw, 16)
            elif isinstance(bn_raw, int) and not isinstance(bn_raw, bool):
                b_num = bn_raw
            else:
                return None
            if b_num < 0:
                return None
            li_raw = log.get("logIndex", 0)
            if isinstance(li_raw, str):
                log_idx = int(li_raw, 16)
            elif isinstance(li_raw, int) and not isinstance(li_raw, bool):
                log_idx = li_raw
            else:
                return None
        except Exception:
            return None
        topics = log.get("topics", [])
        if not isinstance(topics, list) or not all(isinstance(t, str) for t in topics):
            return None
        if not isinstance(log.get("address", ""), str):
            return None
        data = log.get("data", "")
        if not isinstance(data, str):
            return None
        d = data[2:] if data.startswith("0x") else data
        if not _HEX_RE.match(d):
            return None
        tx = log.get("transactionHash", "")
        if tx is not None and not isinstance(tx, str):
            return None
        return b_num, log_idx

    def _check_bad_events(self) -> None:
        bad = (
            self.corrupt_logs_count
            + self.corrupt_records_count
            + self.late_logs_dropped
            + self.conflicting_blockhash_logs
        )
        if bad <= 0:
            return
        denom = max(1, self.total_logs_processed + self.corrupt_records_count)
        ratio = bad / denom
        if bad >= self.max_corrupt_logs or ratio > self.max_corrupt_ratio:
            raise RuntimeError(
                f"Bad data exceeded limit: {bad} bad events (corrupt logs {self.corrupt_logs_count}, corrupt records "
                f"{self.corrupt_records_count}, late logs {self.late_logs_dropped}, conflicting blockHash "
                f"{self.conflicting_blockhash_logs}) of {denom} ({ratio * 100.0:.3f}%); limits: {self.max_corrupt_logs} "
                f"events or {self.max_corrupt_ratio * 100.0:.2f}%. Fail-closed "
                f"(late logs: increase --reorder-window-blocks)."
            )

    def _accept_log(self, b_num: int, log_idx: int, log: Dict[str, Any], r_utc_str: Optional[str]) -> None:
        tx = log.get("transactionHash") or ""
        bh_raw = log.get("blockHash")
        bh = bh_raw.lower() if isinstance(bh_raw, str) and bh_raw else None
        key = (bh or b_num, log_idx, tx, str(log.get("address", "")).lower())

        if self.final_through is not None and b_num <= self.final_through:
            bucket = self.dedup.get(b_num)
            if bucket is not None and key in bucket:
                self.duplicate_logs_ignored += 1
            else:
                self.late_logs_dropped += 1
            return

        bucket = self.dedup.get(b_num)
        if bucket is None:
            bucket = set()
            self.dedup[b_num] = bucket
        if key in bucket:
            self.duplicate_logs_ignored += 1
            return
        bucket.add(key)

        pb = self.pending.get(b_num)
        if pb is None:
            pb = {"logs": [], "utc": r_utc_str, "hash": None, "ts": 0}
            self.pending[b_num] = pb
            heapq.heappush(self.pending_heap, b_num)
        if bh is not None:
            if pb["hash"] is None:
                pb["hash"] = bh
            elif pb["hash"] != bh:
                self.conflicting_blockhash_logs += 1
                return
        ts_raw = log.get("blockTimestamp")
        if pb["ts"] <= 0 and ts_raw is not None:
            try:
                ts_v = int(ts_raw, 16) if isinstance(ts_raw, str) else int(ts_raw)
                if ts_v > 0:
                    pb["ts"] = ts_v
            except Exception:
                pass
        self._seq += 1
        pb["logs"].append((log_idx, self._seq, log))

    def _ingest_record(self, rec: Dict[str, Any], r_utc_str: Optional[str]) -> None:
        pj = rec.get("payload_json")
        result = pj.get("result") if isinstance(pj, dict) else None
        if not isinstance(result, list):
            self.records_without_result += 1
            return
        self.total_records_processed += 1

        parsed: List[Tuple[int, int, Dict[str, Any]]] = []
        prev_b: Optional[int] = None
        for log in result:
            self.total_logs_processed += 1
            if isinstance(log, dict) and log.get("removed") is True:
                self.removed_logs_ignored += 1
                continue
            v = self._validate_log(log)
            if v is None:
                self.corrupt_logs_count += 1
                continue
            b_num, log_idx = v
            if prev_b is not None and b_num < prev_b:
                raise RuntimeError(
                    f"Block number went backwards inside one getLogs response: {b_num} < {prev_b} (fail-closed)"
                )
            prev_b = b_num
            parsed.append((b_num, log_idx, log))

        # Coverage of this record (request window, else the span of the logs it returned)
        iv = extract_log_interval(rec)
        cov: Optional[Tuple[int, int]] = None
        if parsed:
            lo_l, hi_l = parsed[0][0], parsed[-1][0]
            if iv is not None and iv[0] <= lo_l and hi_l <= iv[1]:
                cov = iv
            else:
                cov = (lo_l, hi_l)
                if iv is not None:
                    self.interval_mismatch_records += 1
                else:
                    self.coverage_inferred_records += 1
        elif iv is not None:
            cov = iv
        else:
            self.records_without_coverage += 1

        if cov is not None:
            s, e = cov
            if self.final_through is not None:
                s = max(s, self.final_through + 1)
            if e >= s:
                self.coverage.add(s, e)
            self.max_seen_block = e if self.max_seen_block is None else max(self.max_seen_block, e)
            if self.span_start_block is None or cov[0] < self.span_start_block:
                self.span_start_block = cov[0]
        if parsed:
            self.max_seen_block = max(self.max_seen_block or 0, parsed[-1][0])

        for b_num, log_idx, log in parsed:
            self._accept_log(b_num, log_idx, log, r_utc_str)

        self._check_bad_events()
        if self.max_seen_block is not None:
            self._finalize_through(self.max_seen_block - self.window)

    # ------------------------------------------------------------------ ordered finalisation
    def _finalize_through(self, target: int) -> None:
        """Processes every block <= target in ascending order, handling coverage holes in between."""
        if self.final_through is not None and target <= self.final_through:
            return
        if self.final_through is None:
            first = self.coverage.first_start
            if first is None or target < first:
                return  # nothing old enough yet; do not freeze the start of the processed range
            lo = first
        else:
            lo = self.final_through + 1
        for h1, h2 in self.coverage.holes(lo, target):
            self._process_pending_through(h1 - 1)
            self._on_gap(h1 - 1, h2 + 1)
        self._process_pending_through(target)
        self.final_through = target
        self.coverage.prune_through(target)
        cutoff = target - self.window
        if cutoff > 0 and self.dedup:
            for b in [b for b in self.dedup if b < cutoff]:
                del self.dedup[b]

    def _process_pending_through(self, x: int) -> None:
        while self.pending_heap and self.pending_heap[0] <= x:
            b = heapq.heappop(self.pending_heap)
            pb = self.pending.pop(b, None)
            if pb is None:
                continue
            logs = [t[2] for t in sorted(pb["logs"], key=lambda t: (t[0], t[1]))]
            self._finalize_block(b, logs, pb["utc"], pb["ts"])

    def _on_gap(self, last_covered: int, next_covered: int) -> None:
        gap_blocks = next_covered - last_covered - 1
        self.gap_blocks_total += gap_blocks
        self.data_gaps.append({
            "start_block": last_covered,
            "end_block": next_covered,
            "gap_blocks": gap_blocks,
        })
        self._truncate_all(last_covered, "coverage_gap")
        self._reset_price_state()

    def _reset_price_state(self) -> None:
        self.pool_prices.clear()
        self.pool_last_block.clear()
        self.pool_first_obs.clear()
        self.pool_states.clear()
        self.pool_price_unreliable.clear()
        self.current_weth_usd_price = None

    def _truncate_all(self, observed_until: int, reason: str) -> None:
        """Censors every active episode: alive through `observed_until` (a covered block), end unknown."""
        for ep_key, ep in list(self.active_episodes.items()):
            ep["censored"] = True
            ep["censor_reason"] = reason
            ep["right_censored"] = reason == "eof"
            ep["observed_until_block"] = observed_until
            ep["close_block"] = None
            ep["close_tx"] = None
            self._deactivate(ep_key)
            self._record_episode(ep)

    # ------------------------------------------------------------------ episode bookkeeping
    def _activate(self, ep_key: Tuple, index_key: Tuple, ep: Dict[str, Any]) -> None:
        self.active_episodes[ep_key] = ep
        self.active_index[index_key].add(ep_key)
        ep["_index_key"] = index_key

    def _deactivate(self, ep_key: Tuple) -> Dict[str, Any]:
        ep = self.active_episodes.pop(ep_key)
        idx = ep.pop("_index_key")
        s = self.active_index.get(idx)
        if s is not None:
            s.discard(ep_key)
            if not s:
                del self.active_index[idx]
        return ep

    def _snapshot(self, pools: List[str]) -> Dict[str, Dict[str, Any]]:
        return {p: dict(self.pool_states.get(p, {})) for p in pools}

    def _open_time(self, b_num: int, block_ts: int, utc: Optional[str]) -> Tuple[Optional[str], str]:
        if block_ts and block_ts > 0:
            return datetime.fromtimestamp(block_ts, tz=timezone.utc).isoformat(), "block_timestamp"
        if self.block_time_index is not None:
            ts = self.block_time_index.block_to_ts(b_num)
            if ts is not None:
                return datetime.fromtimestamp(ts, tz=timezone.utc).isoformat(), "anchors"
        return None, "received_utc"

    def _attribute_transition(
        self,
        pools: List[str],
        excess_fn: Callable[[Dict[str, float]], Optional[float]],
        price_events: List[Tuple[str, str, float]],
        prev_price: Dict[str, Optional[float]],
        positive: bool,
    ) -> str:
        """
        tx whose log moved the spread across the hurdle for good within this block: replay the block's
        price-changing logs (logIndex order) over the legs and return the earliest event after which every later
        state is also closed (positive=False: excess <= 0) / open (positive=True: excess > 0) until block end.
        Independent of registry order.  "" if no event touched the legs.
        """
        local: Dict[str, float] = {}
        for p in pools:
            pp = prev_price.get(p) if p in prev_price else self.pool_prices.get(p)
            if pp is not None:
                local[p] = pp
        seq: List[Tuple[str, Optional[float]]] = []
        pool_set = set(pools)
        for p, tx, price in price_events:
            if p in pool_set:
                local[p] = price
                seq.append((tx, excess_fn(local) if len(local) == len(pools) else None))
        if not seq:
            return ""

        def in_state(v: Optional[float]) -> bool:
            return v is not None and ((v > 0) if positive else (v <= 0))

        k = len(seq) - 1
        while k > 0 and in_state(seq[k - 1][1]):
            k -= 1
        return seq[k][0]

    def _close_episode(
        self,
        ep_key: Tuple,
        b_num: int,
        close_tx: str,
        utc: Optional[str],
        tx_pools: Dict[str, Set[str]],
        tx_logs: Dict[str, List[Dict[str, Any]]],
    ) -> None:
        ep = self._deactivate(ep_key)
        ep["censored"] = False
        ep["right_censored"] = False
        ep["close_block"] = b_num
        ep["close_tx"] = close_tx
        ep["close_utc"] = utc or ""
        touched = tx_pools.get(close_tx, set())
        ep["touched_pools_in_tx"] = len(touched) if touched else 1
        ep["is_arbitrage_close"] = bool(ep["touched_pools_in_tx"] >= 2)
        closer_addr, is_comp = extract_closer_info_from_tx(
            close_tx, tx_logs, self.competitor_set, ep.get("pool_a", "")
        )
        ep["closer_address"] = closer_addr
        ep["is_competitor_close"] = is_comp
        self._record_episode(ep)

    def _record_episode(self, ep: Dict[str, Any]) -> None:
        """Enriches a finished (closed or censored) episode, streams it out and updates accumulators."""
        censored = bool(ep.get("censored"))
        open_b = ep["open_block"]
        if censored:
            obs = ep["observed_until_block"]
            ep["duration_blocks"] = obs - open_b + 1
            ep["duration_is_lower_bound"] = True
            alive: Optional[bool] = True if obs >= open_b + 3 else None
            ep["is_arbitrage_close"] = None
            ep["closer_address"] = None
            ep["is_competitor_close"] = None
            ep["touched_pools_in_tx"] = None
        else:
            close_b = ep["close_block"]
            ep["duration_blocks"] = close_b - open_b
            ep["duration_is_lower_bound"] = False
            alive = bool(close_b > open_b + 3)  # still open at the end of block open+3
        ep["alive_at_plus_3"] = alive
        ep["alive_end_of_plus3"] = alive
        ep["known_alive_censored"] = bool(censored and alive is True)

        # Segment
        is_rawgap = ep.get("hurdle_status") == "UNKNOWN"
        underlying = classify_episode(
            ep, self.pool_meta_map, self.stock_tokens, self.tax_tokens, self.tax_unknown_tokens
        )
        if is_rawgap:
            ep["rawgap_underlying_segment"] = underlying
            segment = RAWGAP_SEGMENT
        else:
            segment = underlying
        ep["segment"] = segment

        # Hurdle reliability
        reasons: List[str] = []
        for key in ("pool_a", "pool_b", "pool_c"):
            for r in self.pool_unreliable_reasons.get(ep.get(key, ""), []):
                if r not in reasons:
                    reasons.append(r)
        ep["hurdle_unreliable"] = bool(reasons) or is_rawgap
        ep["hurdle_unreliable_reasons"] = reasons

        # Profit approximation: at open snapshot (all episodes) and at +3 snapshot (known-alive only)
        if is_rawgap:
            ep["est_basis"] = "HURDLE_UNKNOWN_NOT_ESTIMATED"
            est_open = (None, None, None)
            est_p3 = (None, None, None)
        elif ep["type"] == "TRIANGLE":
            ep["est_basis"] = "TRIANGLE_LOOSE_UPPER_BOUND"
            est_open = estimate_triangle_upper_bound(
                ep, self.pool_meta_map, ep.get("state_open") or {}, ep.get("weth_usd_open"), self.gas_usd,
                ep.get("excess_bps"),
            ) if ep.get("state_open") else (None, None, None)
            est_p3 = (None, None, None)
            if alive is True and ep.get("state_plus3"):
                est_p3 = estimate_triangle_upper_bound(
                    ep, self.pool_meta_map, ep["state_plus3"], ep.get("weth_usd_plus3"), self.gas_usd,
                    ep.get("excess_bps_at_plus_3"),
                )
        else:
            ep["est_basis"] = "TWO_POOL_APPROX"
            est_open = estimate_trade_and_profit(
                ep, self.pool_meta_map, ep.get("state_open") or {}, ep.get("weth_usd_open"), self.gas_usd,
                ep.get("excess_bps"),
            ) if ep.get("state_open") else (None, None, None)
            est_p3 = (None, None, None)
            if alive is True and ep.get("state_plus3") and ep.get("excess_bps_at_plus_3") is not None:
                est_p3 = estimate_trade_and_profit(
                    ep, self.pool_meta_map, ep["state_plus3"], ep.get("weth_usd_plus3"), self.gas_usd,
                    ep.get("excess_bps_at_plus_3"),
                )
        ep["est_trade_size_usd"], ep["est_profit_approx_usd"], ep["est_net_profit_approx_usd"] = est_open
        (ep["est_trade_size_usd_plus3"], ep["est_profit_approx_usd_plus3"],
         ep["est_net_profit_approx_usd_plus3"]) = est_p3

        # Stream write
        ep.pop("_index_key", None)
        if self._ep_writer is not None:
            self._ep_writer.write((json.dumps(ep, ensure_ascii=False) + "\n").encode("utf-8"))

        # Accumulate
        st = self._segstat(segment)
        st["n"] += 1
        if ep.get("left_censored"):
            st["left_censored"] += 1
        if censored:
            st["censored"] += 1
            if ep.get("right_censored"):
                st["right_censored"] += 1
            else:
                st["gap_censored"] += 1
        else:
            st["uncensored"] += 1
            st["dur_unc"][ep["duration_blocks"]] += 1
            st["closed"] += 1
            if ep["is_competitor_close"]:
                st["closers"]["competitor"] += 1
            elif ep["is_arbitrage_close"]:
                st["closers"]["other_arbitrage"] += 1
            else:
                st["closers"]["normal_swap"] += 1
        st["dur_all_lb"][ep["duration_blocks"]] += 1

        if alive is not None:
            st["alive_den"] += 1
            if alive:
                st["alive_true"] += 1
        if ep["hurdle_unreliable"] and not is_rawgap:
            st["hurdle_unreliable"] += 1

        if not is_rawgap:
            if est_open[2] is not None:
                st["open_priced"] += 1
            else:
                st["open_unpriceable"] += 1
            if alive is True:
                if est_p3[2] is not None:
                    st["alive_priced"] += 1
                    if est_p3[2] > 0:
                        st["alive_profitable"] += 1
                        st["profit_sum"] += est_p3[2]
                else:
                    st["alive_unpriceable"] += 1

        if is_rawgap:
            st["rawgap_underlying"][underlying] += 1
        st["time_sources"][ep.get("open_time_source", "received_utc")] += 1
        if any(
            normalize_token_addr(t) not in self._tax_known
            and normalize_token_addr(t) not in (MAINSTREAM_WETH, MAINSTREAM_USDG, MAINSTREAM_USDC)
            for t in ep.get("tokens", [])
        ):
            st["tax_unprobed"] += 1
        st["top_pools"][ep.get("pool_a", "")] += 1
        st["top_pools"][ep.get("pool_b", "")] += 1
        if ep.get("pool_c"):
            st["top_pools"][ep["pool_c"]] += 1
        for tok in ep.get("tokens", []):
            st["top_tokens"][tok] += 1

    # ------------------------------------------------------------------ block processing
    def _finalize_block(
        self,
        b_num: int,
        block_logs: List[Dict[str, Any]],
        block_r_utc: Optional[str],
        block_ts: int = 0,
    ) -> None:
        """
        Evaluates pool states and spreads at the END of block b_num.  All logs of the block (logIndex
        ordered) are ingested first; prices/reserves are therefore block-end state.
        """
        updated: Set[str] = set()
        affected_pairs: Set[Tuple[str, str]] = set()
        price_events: List[Tuple[str, str, float]] = []
        prev_price: Dict[str, Optional[float]] = {}
        tx_pools: Dict[str, Set[str]] = defaultdict(set)
        tx_logs: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
        v2_touched: Set[str] = set()

        # Step 1: ingest all logs of the block
        for log in block_logs:
            topics = log.get("topics", [])
            t0 = topics[0].lower() if topics else ""
            if t0 == V4_SWAP_TOPIC:
                p_id = topics[1].lower() if len(topics) >= 2 else ""
            else:
                p_id = str(log.get("address", "")).lower()
            meta = self.pool_meta_map.get(p_id)
            if meta is None:
                continue

            tx_hash = log.get("transactionHash") or ""
            pair = self.pool_to_pair[p_id]
            tx_pools[tx_hash].add(p_id)
            tx_logs[tx_hash].append(log)

            data_hex = log.get("data", "")
            if data_hex.startswith("0x"):
                data_hex = data_hex[2:]

            state = self.pool_states.setdefault(p_id, {})
            is_v4 = bool(meta.get("is_v4") or "v4" in str(meta.get("venue", "")).lower())
            is_v3 = bool(meta.get("is_v3") or "v3" in str(meta.get("venue", "")).lower()) and not is_v4

            if is_v4 and t0 == V4_SWAP_TOPIC:
                if p_id in self.dyn_v4_pools:
                    self.dyn_v4_observed.add(p_id)
                v4_dec = decode_v4_swap_log(log)
                if v4_dec:
                    state["sqrtPriceX96"] = v4_dec["sqrtPriceX96"]
                    state["liquidity"] = v4_dec["liquidity"]
                    if v4_dec.get("fee") is not None:
                        state["event_fee_bps"] = v4_dec["fee"] / 100.0
            elif is_v3 and t0 in V3_SWAP_TOPICS:
                if len(data_hex) >= 256:
                    state["sqrtPriceX96"] = int(data_hex[128:192], 16)
                    state["liquidity"] = int(data_hex[192:256], 16)
            elif not is_v3 and not is_v4:
                v2_touched.add(p_id)
                if t0 == V2_SYNC_TOPIC:
                    if len(data_hex) >= 128:
                        state["reserve0"] = int(data_hex[0:64], 16)
                        state["reserve1"] = int(data_hex[64:128], 16)
                        self.v2_sync_seen.add(p_id)
                elif t0 == V2_SWAP_TOPIC:
                    self.v2_swap_seen.add(p_id)

            # Block-end price (V2: reserves from Sync only; Swap execution prices are never used)
            price = parse_pool_price_from_log(log, meta, pair, allow_v2_swap=False)
            if price is not None:
                if p_id not in prev_price:
                    prev_price[p_id] = self.pool_prices.get(p_id)
                self.pool_prices[p_id] = price
                self.pool_last_block[p_id] = b_num
                if p_id not in self.pool_first_obs:
                    self.pool_first_obs[p_id] = b_num
                price_events.append((p_id, tx_hash, price))
                updated.add(p_id)
                affected_pairs.add(pair)

        # V2 pools without reserves at block end are PRICE_UNRELIABLE (order independent)
        for p_id in v2_touched:
            st_p = self.pool_states.get(p_id, {})
            if "reserve0" in st_p and "reserve1" in st_p:
                self.pool_price_unreliable.discard(p_id)
            else:
                self.pool_price_unreliable.add(p_id)

        # Live WETH/USD anchor from the mainstream pair's block-end price
        weth_usdg_pair = (min(MAINSTREAM_WETH, MAINSTREAM_USDG), max(MAINSTREAM_WETH, MAINSTREAM_USDG))
        if weth_usdg_pair in affected_pairs:
            for p_cand in self.pair_to_pools.get(weth_usdg_pair, []):
                pr = self.pool_prices.get(p_cand)
                if pr and pr > 0:
                    usd = pr * 1e12 if weth_usdg_pair[0] == MAINSTREAM_WETH else 1e12 / pr
                    if 100.0 < usd < 100000.0:
                        self.current_weth_usd_price = usd
                        break

        # Step 2a: track active cross-pool episodes of affected pairs
        for pair in sorted(affected_pairs):
            for ep_key in sorted(self.active_index.get(("X", pair), ()), key=str):
                ep = self.active_episodes[ep_key]
                pa, pb = ep["pool_a"], ep["pool_b"]
                thr = ep["tracking_threshold_bps"]
                excess = signed_pair_excess_bps(self.pool_prices.get(pa), self.pool_prices.get(pb), thr)
                if excess is None:
                    continue
                if pa in self.pool_price_unreliable or pb in self.pool_price_unreliable:
                    continue
                if excess > 0:
                    self._track_alive(ep, b_num, excess, ep_gap=(self.pool_prices[pb] - self.pool_prices[pa]) / self.pool_prices[pa] * 10000.0,
                                      pools=[pa, pb], last_tx=self._last_tx(price_events, (pa, pb)))
                else:
                    self._track_alive(ep, b_num, excess, ep_gap=None, pools=[pa, pb], last_tx=None, closing=True)
                    close_tx = self._attribute_transition(
                        [pa, pb],
                        lambda pr, pa=pa, pb=pb, thr=thr: signed_pair_excess_bps(pr.get(pa), pr.get(pb), thr),
                        price_events, prev_price, False,
                    )
                    self._close_episode(ep_key, b_num, close_tx, block_r_utc, tx_pools, tx_logs)

        # Step 2b: discover new cross-pool episodes (at least one leg updated in this block)
        for pair in sorted(affected_pairs):
            pools_in_pair = self.pair_to_pools[pair]
            if len(pools_in_pair) <= 1:
                continue
            pair_str = f"{get_token_label(pair[0])}/{get_token_label(pair[1])}"
            done: Set[Tuple[str, str]] = set()
            for p1 in pools_in_pair:
                if p1 not in updated or p1 not in self.pool_prices or p1 in self.pool_price_unreliable:
                    continue
                for p2 in pools_in_pair:
                    if p2 == p1 or p2 not in self.pool_prices or p2 in self.pool_price_unreliable:
                        continue
                    pk = (p1, p2) if p1 < p2 else (p2, p1)
                    if pk in done:
                        continue
                    done.add(pk)
                    rawgap = p1 in self.dyn_v4_pools or p2 in self.dyn_v4_pools
                    fee1 = self.pool_fees[p1] + (self.rawgap_floor_bps if rawgap else 0.0)
                    spread = compute_spread_between_pools(
                        p1, p2, self.pool_prices[p1], self.pool_prices[p2], fee1, self.pool_fees[p2]
                    )
                    if not spread or spread["is_equal"] or not spread["is_opportunity"]:
                        continue
                    cheap, expensive = spread["cheap"], spread["expensive"]
                    ep_key = ("X", pair_str, cheap, expensive)
                    if ep_key in self.active_episodes:
                        continue
                    left_censored = (
                        self.pool_first_obs.get(p1) == b_num or self.pool_first_obs.get(p2) == b_num
                    )
                    self._open_cross_episode(
                        ep_key, pair, pair_str, cheap, expensive, spread, rawgap, left_censored, b_num,
                        block_r_utc, block_ts, price_events, prev_price,
                    )

        # Step 2c: triangles touching an updated pool
        tri_done: Set[int] = set()
        for p_id in sorted(updated):
            for tri_idx in self.pool_to_triangles.get(p_id, []):
                if tri_idx in tri_done:
                    continue
                tri_done.add(tri_idx)
                self._evaluate_triangle(tri_idx, b_num, block_r_utc, block_ts, price_events, prev_price, tx_pools, tx_logs)

    @staticmethod
    def _last_tx(price_events: List[Tuple[str, str, float]], pools: Tuple[str, ...]) -> str:
        for p, tx, _ in reversed(price_events):
            if p in pools:
                return tx
        return ""

    def _track_alive(
        self,
        ep: Dict[str, Any],
        b_num: int,
        excess: float,
        ep_gap: Optional[float],
        pools: List[str],
        last_tx: Optional[str],
        closing: bool = False,
    ) -> None:
        """Updates last/peak values and the +3 snapshot (last evaluation at a block <= open+3)."""
        if not closing:
            ep["last_block"] = b_num
            if last_tx:
                ep["last_tx"] = last_tx
            if ep_gap is not None and ep.get("max_gap_bps") is not None:
                ep["max_gap_bps"] = max(ep["max_gap_bps"], round(ep_gap, 2))
            ep["peak_excess_bps"] = max(ep["peak_excess_bps"], round(excess, 2))
        if b_num <= ep["open_block"] + 3:
            ep["excess_bps_at_plus_3"] = round(excess, 2)
            ep["excess_at_plus3_block"] = b_num
            ep["state_plus3"] = self._snapshot(pools)
            ep["weth_usd_plus3"] = self.current_weth_usd_price

    def _open_cross_episode(
        self,
        ep_key: Tuple,
        pair: Tuple[str, str],
        pair_str: str,
        cheap: str,
        expensive: str,
        spread: Dict[str, Any],
        rawgap: bool,
        left_censored: bool,
        b_num: int,
        block_r_utc: Optional[str],
        block_ts: int,
        price_events: List[Tuple[str, str, float]],
        prev_price: Dict[str, Optional[float]],
    ) -> None:
        self.episode_counter += 1
        meta_cheap = self.pool_meta_map.get(cheap, {})
        meta_exp = self.pool_meta_map.get(expensive, {})
        gap = spread["gap_bps"]
        excess = spread["excess_bps"]
        threshold = self.pool_fees[cheap] + self.pool_fees[expensive] + (self.rawgap_floor_bps if rawgap else 0.0)
        open_tx = self._attribute_transition(
            [cheap, expensive],
            lambda pr: signed_pair_excess_bps(pr.get(cheap), pr.get(expensive), threshold),
            price_events, prev_price, True,
        ) or self._last_tx(price_events, (cheap, expensive))
        ep: Dict[str, Any] = {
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
            "is_v4": bool(meta_cheap.get("is_v4") or meta_exp.get("is_v4")),
            "open_block": b_num,
            "open_utc": block_r_utc or "",
            "open_tx": open_tx,
            "left_censored": left_censored,
            "gap_bps": round(gap, 2),
            "open_gap_bps": round(gap, 2),
            "max_gap_bps": round(gap, 2),
            "tracking_threshold_bps": threshold,
            "excess_bps": round(excess, 2),
            "peak_excess_bps": round(excess, 2),
            "last_block": b_num,
            "last_tx": open_tx,
            "state_open": self._snapshot([cheap, expensive]),
            "weth_usd_open": self.current_weth_usd_price,
        }
        if rawgap:
            ep["hurdle_bps"] = None
            ep["hurdle_status"] = "UNKNOWN"
            ep["rawgap_floor_bps"] = self.rawgap_floor_bps
            ep["observed_event_fee_bps_a"] = self.pool_states.get(cheap, {}).get("event_fee_bps")
            ep["observed_event_fee_bps_b"] = self.pool_states.get(expensive, {}).get("event_fee_bps")
        else:
            ep["hurdle_bps"] = round(spread["hurdle_bps"], 2)
            ep["hurdle_status"] = "REGISTRY"
        ep["excess_bps_at_plus_3"] = ep["excess_bps"]
        ep["excess_at_plus3_block"] = b_num
        ep["state_plus3"] = self._snapshot([cheap, expensive])
        ep["weth_usd_plus3"] = self.current_weth_usd_price
        self._annotate_open_time(ep, pair, b_num, block_ts, block_r_utc)
        self._activate(ep_key, ("X", pair), ep)

    def _annotate_open_time(self, ep: Dict[str, Any], pair: Tuple[str, ...], b_num: int, block_ts: int, utc: Optional[str]) -> None:
        iso, src = self._open_time(b_num, block_ts, utc)
        ep["open_time_source"] = src
        ep["open_block_time"] = iso

    def _evaluate_triangle(
        self,
        tri_idx: int,
        b_num: int,
        block_r_utc: Optional[str],
        block_ts: int,
        price_events: List[Tuple[str, str, float]],
        prev_price: Dict[str, Optional[float]],
        tx_pools: Dict[str, Set[str]],
        tx_logs: Dict[str, List[Dict[str, Any]]],
    ) -> None:
        u, v, w, p_uv, p_vw, p_wu = self.triangles[tri_idx]
        legs = [p_uv, p_vw, p_wu]
        for p in legs:
            if p not in self.pool_prices or p in self.pool_price_unreliable:
                return
        tri_hurdle = self.pool_fees[p_uv] + self.pool_fees[p_vw] + self.pool_fees[p_wu]
        route_fwd = [(p_uv, u, v), (p_vw, v, w), (p_wu, w, u)]
        route_rev = [(p_wu, u, w), (p_vw, w, v), (p_uv, v, u)]

        def excess_for(route: List[Tuple[str, str, str]], prices: Dict[str, float]) -> Optional[float]:
            prod = 1.0
            for pool, t_from, t_to in route:
                pr = prices.get(pool)
                if pr is None:
                    return None
                r = _rate(pr, self.pool_to_pair[pool], t_from, t_to)
                if r is None:
                    return None
                prod *= r
            if prod <= 0 or not math.isfinite(prod):
                return None
            return (prod - 1.0) * 10000.0 - tri_hurdle

        for d_name, route in (("FWD", route_fwd), ("REV", route_rev)):
            excess = excess_for(route, self.pool_prices)
            if excess is None:
                continue
            ep_key = ("T", tri_idx, d_name)
            active = self.active_episodes.get(ep_key)
            if excess > 0:
                if active is not None:
                    self._track_alive(active, b_num, excess, None, legs, self._last_tx(price_events, tuple(legs)))
                else:
                    self.episode_counter += 1
                    tri_open_tx = self._attribute_transition(
                        legs, lambda pr, route=route: excess_for(route, pr), price_events, prev_price, True
                    ) or self._last_tx(price_events, tuple(legs))
                    ep = {
                        "episode_id": f"ep-tri-{b_num}-{self.episode_counter}",
                        "type": "TRIANGLE",
                        "pair": f"{get_token_label(u)}/{get_token_label(v)}/{get_token_label(w)}",
                        "direction": d_name,
                        "tokens": [u, v, w],
                        "pool_a": p_uv,
                        "pool_b": p_vw,
                        "pool_c": p_wu,
                        "open_block": b_num,
                        "open_utc": block_r_utc or "",
                        "open_tx": tri_open_tx,
                        "left_censored": any(self.pool_first_obs.get(p) == b_num for p in legs),
                        "gap_bps": round((excess + tri_hurdle), 2),
                        "hurdle_bps": round(tri_hurdle, 2),
                        "hurdle_status": "REGISTRY",
                        "tracking_threshold_bps": tri_hurdle,
                        "excess_bps": round(excess, 2),
                        "peak_excess_bps": round(excess, 2),
                        "last_block": b_num,
                        "last_tx": tri_open_tx,
                        "state_open": self._snapshot(legs),
                        "weth_usd_open": self.current_weth_usd_price,
                        "excess_bps_at_plus_3": round(excess, 2),
                        "excess_at_plus3_block": b_num,
                        "state_plus3": self._snapshot(legs),
                        "weth_usd_plus3": self.current_weth_usd_price,
                    }
                    self._annotate_open_time(ep, (u, v, w), b_num, block_ts, block_r_utc)
                    self._activate(ep_key, ("T", tri_idx), ep)
            elif active is not None:
                self._track_alive(active, b_num, excess, None, legs, None, closing=True)
                close_tx = self._attribute_transition(
                    legs, lambda pr, route=route: excess_for(route, pr), price_events, prev_price, False
                )
                self._close_episode(ep_key, b_num, close_tx, block_r_utc, tx_pools, tx_logs)

    # ------------------------------------------------------------------ main loop
    def run_census(self) -> Dict[str, Any]:
        """Main execution loop streaming all raw segments and writing outputs."""
        self.out_dir.mkdir(parents=True, exist_ok=True)
        episodes_file = self.out_dir / "episodes.jsonl.gz"
        summary_file = self.out_dir / "summary.json"
        report_file = self.out_dir / "REPORT_CN.md"

        files = self._discover_segments()
        print(f"[*] Discovered {len(files)} raw segment files.")

        with gzip.open(episodes_file, "wb") as ep_writer:
            self._ep_writer = ep_writer
            try:
                for s_path in files:
                    self.total_segments_scanned += 1
                    self.check_memory()
                    with open_segment_text(s_path, "r", encoding="utf-8") as f:
                        for line in f:
                            if not line.strip() or "eth_getLogs" not in line:
                                continue
                            try:
                                rec = json.loads(line)
                            except Exception:
                                self.corrupt_records_count += 1
                                self._check_bad_events()
                                continue
                            if not isinstance(rec, dict):
                                self.corrupt_records_count += 1
                                self._check_bad_events()
                                continue

                            r_utc_str = rec.get("received_utc")
                            r_utc_dt = parse_iso_utc(r_utc_str) if r_utc_str else None
                            if r_utc_dt is not None:
                                if self.start_utc_dt and r_utc_dt < self.start_utc_dt:
                                    continue
                                if self.end_utc_dt and r_utc_dt > self.end_utc_dt:
                                    continue
                                if not self.min_observed_utc or r_utc_str < self.min_observed_utc:
                                    self.min_observed_utc = r_utc_str
                                if not self.max_observed_utc or r_utc_str > self.max_observed_utc:
                                    self.max_observed_utc = r_utc_str

                            self._ingest_record(rec, r_utc_str)
                            if self.total_records_processed % 2000 == 0:
                                self.check_memory()

                # Stream end: process everything still buffered, then right-censor what is still open
                if self.max_seen_block is not None:
                    self._finalize_through(self.max_seen_block)
                    if self.final_through is not None:
                        self._truncate_all(self.final_through, "eof")
                self._check_bad_events()
            finally:
                self._ep_writer = None

        summary_data = self._generate_summary()
        with open(summary_file, "w", encoding="utf-8") as f:
            json.dump(summary_data, f, indent=2, ensure_ascii=False)

        markdown_report = self._generate_markdown_report(summary_data)
        with open(report_file, "w", encoding="utf-8") as f:
            f.write(markdown_report)

        print(f"[ok] Remote Census completed successfully. Reports written to {self.out_dir}")
        return summary_data

    # ------------------------------------------------------------------ summary
    def _observability(self, seg_name: str, exclusions: Dict[str, Any]) -> Tuple[bool, str]:
        if seg_name == "V4_DYNAMIC_FEE":
            return False, "动态费 V4 池 hurdle 不可信、不开常规 episode（仅见 V4_DYNAMIC_FEE_RAWGAP 原始价差统计）"
        if seg_name == "OTHER_V2":
            if exclusions["v2_pools_with_sync_observed"] == 0:
                return False, "真实采集中 V2 池只有 Swap 无 Sync，价格不可得，全部排除"
        if seg_name in ("STOCK_TOKEN_MARKET_HOURS", "STOCK_TOKEN_OFF_HOURS") and not self.stock_tokens:
            return False, "未加载到股票代币注册表"
        if seg_name in ("TAX_TOKEN", "TAX_UNKNOWN"):
            if not self.tax_cache_provided:
                return False, "未提供 --tax-cache-file，无法划分税币"
            if seg_name == "TAX_TOKEN" and not self.tax_tokens:
                return False, "税缓存中没有已确认的税币"
            if seg_name == "TAX_UNKNOWN" and not self.tax_unknown_tokens:
                return False, "税缓存中没有探测失败/未测定的代币"
        if seg_name == "TRIANGLE" and not self.triangles:
            if self.triangles_total == 0:
                return False, "注册表中不存在三角环"
            return False, "所有三角环都含动态费 V4 腿（hurdle 不可信）而被排除"
        return True, ""

    def _build_exclusions(self) -> Dict[str, Any]:
        v2_total = len(self.v2_pools)
        v2_sync = len(self.v2_sync_seen & self.v2_pools)
        v2_swap_only = len((self.v2_swap_seen - self.v2_sync_seen) & self.v2_pools)
        reg = self.registry_stats
        return {
            "registry_entries_total": reg.get("entries_total", 0),
            "registry_pools_loaded": len(self.pool_meta_map),
            "registry_unresolved_skipped": reg.get("unresolved_skipped", 0),
            "registry_parse_failures": reg.get("malformed", 0),
            "v2_pools_in_registry": v2_total,
            "v2_pools_with_sync_observed": v2_sync,
            "v2_pools_swap_only_excluded": v2_swap_only,
            "v2_pools_unobserved": v2_total - v2_sync - v2_swap_only,
            "v4_dynamic_fee_pools_in_registry": reg.get("v4_dynamic_fee", 0),
            "v4_dynamic_fee_pools_observed": len(self.dyn_v4_observed),
            "v4_hooks_pools_in_registry": reg.get("v4_hooks", 0),
            "triangles_total": self.triangles_total,
            "triangles_excluded_dynamic_fee": self.triangles_excluded_dynfee,
            "tax_cache_provided": self.tax_cache_provided,
            "tax_tokens": len(self.tax_tokens),
            "tax_unknown_tokens": len(self.tax_unknown_tokens),
            "tax_clean_tokens": len(self.tax_clean_tokens),
            "stock_tokens_loaded": len(self.stock_tokens),
            "log_parse_failures": self.corrupt_logs_count,
            "record_parse_failures": self.corrupt_records_count,
        }

    def _generate_summary(self) -> Dict[str, Any]:
        """Assembles structured summary dictionary."""
        coverage_hours = 0.0
        if self.min_observed_utc and self.max_observed_utc:
            t_min = parse_iso_utc(self.min_observed_utc)
            t_max = parse_iso_utc(self.max_observed_utc)
            if t_min and t_max:
                coverage_hours = max(0.001, (t_max - t_min).total_seconds() / 3600.0)

        exclusions = self._build_exclusions()
        all_unc: Counter = Counter()
        for name in ALL_SEGMENTS:
            if name != RAWGAP_SEGMENT:
                all_unc.update(self._segstat(name)["dur_unc"])
        global_p50 = percentile_from_counter(all_unc, 50)
        global_p90 = percentile_from_counter(all_unc, 90)

        segments_summary: Dict[str, Any] = {}
        for seg_name in ALL_SEGMENTS:
            st = self._segstat(seg_name)
            n = st["n"]
            observable, obs_note = self._observability(seg_name, exclusions)
            is_degen = bool(n < 20)
            daily_freq = round((n / coverage_hours * 24.0), 2) if coverage_hours >= 24.0 else round(float(n), 2)
            alive_den = st["alive_den"]
            alive_ratio = round(st["alive_true"] / alive_den * 100.0, 2) if alive_den > 0 else None
            closed = st["closed"]
            segments_summary[seg_name] = {
                "segment_name": seg_name,
                "observable": observable,
                "observability_note": obs_note,
                "episode_count": n,
                "uncensored_count": st["uncensored"],
                "censored_count": st["censored"],
                "right_censored_count": st["right_censored"],
                "gap_censored_count": st["gap_censored"],
                "left_censored_count": st["left_censored"],
                "is_degenerate": is_degen,
                "is_hurdle_unknown": seg_name == RAWGAP_SEGMENT,
                "daily_frequency": daily_freq,
                "duration_p50": percentile_from_counter(st["dur_unc"], 50),
                "duration_p90": percentile_from_counter(st["dur_unc"], 90),
                "duration_p50_incl_censored_lower_bound": percentile_from_counter(st["dur_all_lb"], 50),
                "duration_p90_incl_censored_lower_bound": percentile_from_counter(st["dur_all_lb"], 90),
                "alive_known_count": alive_den,
                "alive_at_plus_3_count": st["alive_true"],
                "alive_at_plus_3_ratio_pct": alive_ratio,
                "alive_priced_count": st["alive_priced"],
                "alive_unpriceable_count": st["alive_unpriceable"],
                "alive_and_profitable_count": st["alive_profitable"],
                "open_priced_count": st["open_priced"],
                "open_unpriceable_count": st["open_unpriceable"],
                "total_net_profit_approx_usd": round(st["profit_sum"], 4) if st["alive_priced"] > 0 else None,
                "closed_count": closed,
                "closer_distribution": {
                    "competitor": st["closers"].get("competitor", 0),
                    "other_arbitrage": st["closers"].get("other_arbitrage", 0),
                    "normal_swap": st["closers"].get("normal_swap", 0),
                },
                "hurdle_unreliable_count": st["hurdle_unreliable"],
                "open_time_source_counts": dict(st["time_sources"]),
                "tax_unprobed_episode_count": st["tax_unprobed"],
                "rawgap_underlying_segments": dict(st["rawgap_underlying"]),
                "top_10_pools": st["top_pools"].most_common(10),
                "top_10_tokens": st["top_tokens"].most_common(10),
            }

        regular = [s for k, s in segments_summary.items() if k != RAWGAP_SEGMENT]
        total_episodes = sum(s["episode_count"] for s in regular)
        total_priced_alive = sum(s["alive_priced_count"] for s in regular)
        total_profit = round(sum((s["total_net_profit_approx_usd"] or 0.0) for s in regular), 4) if total_priced_alive > 0 else None

        covered_blocks = None
        if self.span_start_block is not None and self.final_through is not None:
            covered_blocks = max(0, self.final_through - self.span_start_block + 1 - self.gap_blocks_total)

        return {
            "schema_version": "remote-census/2.0",
            "run_window": {
                "start_utc": self.min_observed_utc,
                "end_utc": self.max_observed_utc,
                "coverage_hours": round(coverage_hours, 2),
                "is_full_day": coverage_hours >= 24.0,
                "block_span": [self.span_start_block, self.final_through],
                "covered_blocks": covered_blocks,
                "extrapolation_note": "净利合计为观测覆盖窗口内的近似值，禁止按 24h 线性外推",
            },
            "integrity": {
                "total_segments_scanned": self.total_segments_scanned,
                "total_records_processed": self.total_records_processed,
                "total_logs_processed": self.total_logs_processed,
                "corrupt_logs_count": self.corrupt_logs_count,
                "corrupt_records_count": self.corrupt_records_count,
                "corrupt_logs_ratio_pct": round(
                    (self.corrupt_logs_count + self.corrupt_records_count) / max(1, self.total_logs_processed) * 100.0, 4
                ),
                "records_without_result": self.records_without_result,
                "records_without_coverage": self.records_without_coverage,
                "coverage_inferred_records": self.coverage_inferred_records,
                "interval_mismatch_records": self.interval_mismatch_records,
                "duplicate_logs_ignored": self.duplicate_logs_ignored,
                "removed_logs_ignored": self.removed_logs_ignored,
                "late_logs_dropped": self.late_logs_dropped,
                "conflicting_blockhash_logs": self.conflicting_blockhash_logs,
                "reorder_window_blocks": self.window,
                "data_gaps_count": len(self.data_gaps),
                "gap_blocks_total": self.gap_blocks_total,
                "data_gaps": self.data_gaps[:20],
            },
            "exclusions": exclusions,
            "overall_stats": {
                "total_episodes": total_episodes,
                "total_censored": sum(s["censored_count"] for s in regular),
                "total_right_censored": sum(s["right_censored_count"] for s in regular),
                "total_left_censored": sum(s["left_censored_count"] for s in regular),
                "rawgap_episodes": segments_summary[RAWGAP_SEGMENT]["episode_count"],
                "duration_p50": global_p50,
                "duration_p90": global_p90,
                "alive_at_plus_3_total": sum(s["alive_at_plus_3_count"] for s in regular),
                "alive_and_profitable_total": sum(s["alive_and_profitable_count"] for s in regular),
                "alive_priced_total": total_priced_alive,
                "alive_unpriceable_total": sum(s["alive_unpriceable_count"] for s in regular),
                "total_net_profit_approx_usd": total_profit,
            },
            "segments": segments_summary,
        }

    # ------------------------------------------------------------------ report
    def _generate_markdown_report(self, summary_data: Dict[str, Any]) -> str:
        """
        Assembles the variable-driven Chinese Markdown report (REPORT_CN.md).  Every conclusion sentence is
        produced from summary values and their conditions; n<20 / unobservable / hurdle-UNKNOWN segments never
        enter rankings or conclusions.
        """
        rw = summary_data["run_window"]
        integ = summary_data["integrity"]
        ex = summary_data["exclusions"]
        ov = summary_data["overall_stats"]
        segs = summary_data["segments"]
        is_full_day = rw.get("is_full_day", False)
        freq_header = "日均频次" if is_full_day else "频次(/窗口)"
        unit_suffix = "/天" if is_full_day else "/窗口"
        rawgap = segs[RAWGAP_SEGMENT]

        stock_src: Counter = Counter()
        for sname in ("STOCK_TOKEN_MARKET_HOURS", "STOCK_TOKEN_OFF_HOURS"):
            stock_src.update(segs[sname]["open_time_source_counts"])
        if sum(stock_src.values()) == 0:
            stock_time_line = "- **STOCK 时段来源**：窗口内无股票代币 episode。"
        else:
            stock_time_line = (
                "- **STOCK 时段来源**：股票代币 episode 的开仓时间来源 "
                + "、".join(f"{k} {v} 笔" for k, v in sorted(stock_src.items()))
                + ("（含 received_utc 近似：回补采集时它是拉取时间而非出块时间，该部分市场/非市场时段划分不可靠）" if stock_src.get("received_utc") else "（均为出块时间）")
            )

        lines: List[str] = [
            "# Robinhood Chain「偏远地区」机会持续性普查报告 (Remote Census)",
            "",
            "> **核心问题**：在主流池拼速度输给 +1 落块对手（0x2b83...）的前提下，哪类池子的价差能活得足够久（落块 +3 仍存活），让扣除 gas 后仍有净利？",
            "",
            "## 0. 被排除 / 不可观测披露（先读这一节）",
            f"- **V2 池**：注册表 {ex['v2_pools_in_registry']} 个；观测到 Sync（价格可得）{ex['v2_pools_with_sync_observed']} 个；"
            f"只有 Swap 无 Sync 因价格不可得而排除 {ex['v2_pools_swap_only_excluded']} 个；窗口内无事件 {ex['v2_pools_unobserved']} 个。"
            "V2 Swap 成交均价不是池价，不用于价差。",
            f"- **动态费 V4 池**：注册表 {ex['v4_dynamic_fee_pools_in_registry']} 个（窗口内有事件 {ex['v4_dynamic_fee_pools_observed']} 个）；"
            f"hurdle 不可信，不开常规 episode，也不计利润，只在 `V4_DYNAMIC_FEE_RAWGAP` 单列原始价差；"
            f"含动态费 V4 腿的三角环 {ex['triangles_excluded_dynamic_fee']}/{ex['triangles_total']} 个被排除。",
            f"- **税币划分**：" + (
                f"税缓存已提供：确认税币 {ex['tax_tokens']} 个、探测失败/未测定 TAX_UNKNOWN {ex['tax_unknown_tokens']} 个、"
                f"已测无税 {ex['tax_clean_tokens']} 个；缓存未覆盖的代币既不算税币也不算 TAX_UNKNOWN（见各段“含未探测税代币”）。"
                if ex["tax_cache_provided"] else "未提供税缓存，TAX_TOKEN / TAX_UNKNOWN 不可观测。"
            ),
            f"- **解析失败**：注册表条目解析失败 {ex['registry_parse_failures']} 个（另有未解析状态跳过 {ex['registry_unresolved_skipped']} 个）；"
            f"坏 log {ex['log_parse_failures']} 条、坏记录 {ex['record_parse_failures']} 条、"
            f"迟到被丢 log {integ['late_logs_dropped']} 条、blockHash 冲突 log {integ['conflicting_blockhash_logs']} 条（任一达 10 条或占比 >0.1% 即中止）。",
        ]
        unobservable = [s for s in segs.values() if not s["observable"]]
        if unobservable:
            lines.append("- **不可观测分段（结果为空 ≠ 无机会）**：" + "；".join(
                f"`{s['segment_name']}`（{s['observability_note']}）" for s in unobservable
            ) + "。")
        else:
            lines.append("- **不可观测分段**：无。")

        lines.extend([
            "",
            "## 1. 运行与数据完整性",
            f"- **覆盖窗口**：`{rw['start_utc']}` 至 `{rw['end_utc']}`（按 received_utc，约 `{rw['coverage_hours']:.2f}` 小时；回补采集时 received_utc 是拉取时间而非出块时间）；"
            f"块区间 `{rw['block_span'][0]}` – `{rw['block_span'][1]}`，已覆盖块数 `{rw['covered_blocks']}`",
            f"- **扫描**：{integ['total_segments_scanned']} 个 segment 文件、{integ['total_records_processed']} 条 RPC 记录、{integ['total_logs_processed']} 条事件日志"
            f"（重复 {integ['duplicate_logs_ignored']}、removed {integ['removed_logs_ignored']}、无 result {integ['records_without_result']}）",
            f"- **缺口判定**：只按 getLogs 请求覆盖区间 ([fromBlock,toBlock]) 的不连续处判缺口（块号稀疏不算缺口）；"
            f"检测到 {integ['data_gaps_count']} 处缺口、合计 {integ['gap_blocks_total']} 块；"
            f"无请求区间而按返回 log 跨度推断覆盖的记录 {integ['coverage_inferred_records']} 条、区间与 log 不符 {integ['interval_mismatch_records']} 条",
            f"- **截尾**：缺口/流末截尾 episode `{ov['total_censored']}` 笔（其中流末右截尾 `{ov['total_right_censored']}`），"
            f"开仓即首次观测的左截尾 `{ov['total_left_censored']}` 笔；已观察存活到 open+3 的截尾记为“已知存活”，未决者不进 +3 分母",
            f"- **外推约束**：**{rw['extrapolation_note']}**",
            stock_time_line,
            "",
            "## 2. 细分市场机会持续性汇总对比",
            "",
            f"| 分段 (Segment) | 样本数 (n) | +3 已知分母 | 状态 | {freq_header} | 持续块数 (p50/p90，仅未截尾) | +3 块存活率 | +3 且净利>0 (已估价/已知存活) | 净利合计近似 ($) | 对手关闭占比 |",
            "| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |",
        ])

        regular_segs = [s for s in segs.values() if s["segment_name"] != RAWGAP_SEGMENT and s["observable"]]
        valid_segs = [s for s in regular_segs if not s["is_degenerate"]]
        degen_segs = [s for s in regular_segs if s["is_degenerate"]]
        ranked_valid = sorted(
            valid_segs,
            key=lambda s: (s["alive_and_profitable_count"], s["alive_at_plus_3_count"], s["episode_count"]),
            reverse=True,
        )
        sorted_degen = sorted(degen_segs, key=lambda s: s["episode_count"], reverse=True)

        def fmt_row(s: Dict[str, Any], status: str) -> str:
            n = s["episode_count"]
            freq = f"{s['daily_frequency']:.1f}{unit_suffix}" if s["daily_frequency"] > 0 else "0"
            p50 = f"{s['duration_p50']:.1f}" if s["duration_p50"] is not None else "-"
            p90 = f"{s['duration_p90']:.1f}" if s["duration_p90"] is not None else "-"
            alive = f"{s['alive_at_plus_3_ratio_pct']:.1f}% ({s['alive_at_plus_3_count']}/{s['alive_known_count']})" \
                if s["alive_at_plus_3_ratio_pct"] is not None else "-"
            if s["is_hurdle_unknown"]:
                prof_n, profit_sum = "不计(hurdle UNKNOWN)", "-"
            else:
                prof_n = (f"{s['alive_and_profitable_count']} ({s['alive_priced_count']}/{s['alive_at_plus_3_count']})"
                          if not s["is_degenerate"] else "-")
                profit_sum = f"${s['total_net_profit_approx_usd']:.4f}" if s["total_net_profit_approx_usd"] is not None else "-"
            closed = s["closed_count"]
            comp = f"{s['closer_distribution']['competitor'] / closed * 100.0:.1f}% ({s['closer_distribution']['competitor']}/{closed})" if closed > 0 else "-"
            return (f"| `{s['segment_name']}` | {n} | {s['alive_known_count']} | `{status}` | {freq} | {p50} / {p90} | "
                    f"{alive} | {prof_n} | {profit_sum} | {comp} |")

        for s in ranked_valid:
            lines.append(fmt_row(s, "NORMAL"))
        for s in sorted_degen:
            lines.append(fmt_row(s, "DEGENERATE"))
        lines.append(fmt_row(rawgap, "RAWGAP-HURDLE-UNKNOWN"))
        for s in unobservable:
            lines.append(f"| `{s['segment_name']}` | - | - | `UNOBSERVABLE` | - | - | - | - | - | - |")

        # Section 3
        lines.extend(["", "## 3. 关键发现与归因分析（全部由数据条件生成）", "", "### 3.1 机会存续分布与分段特征"])
        if ov["total_episodes"] == 0:
            lines.append("- **全市场总计**：观测窗口内未检测到满足条件的跨池或三角价差 episode（不含 RAWGAP）。")
        else:
            lines.append(
                f"- **全市场总计**：{ov['total_episodes']} 个 episode（不含 RAWGAP），未截尾 episode 持续块数 p50=`{ov['duration_p50']}`、p90=`{ov['duration_p90']}` 块；"
                f"+3 已知存活 {ov['alive_at_plus_3_total']} 笔。"
            )
            if ov["total_censored"] > 0:
                lines.append(
                    f"- **截尾偏差**：{ov['total_censored']}/{ov['total_episodes']} 个 episode 被截尾；p50/p90 只统计未截尾者，对长寿命 episode 偏短；"
                    "含截尾下界的分位数见 summary.json 的 `duration_p*_incl_censored_lower_bound`。"
                )

        if not valid_segs:
            lines.append("- **细分市场有效样本**：所有可观测分段样本量均未达有效门槛（n < 20，DEGENERATE），不进行定性外推与排名。")
        else:
            lines.append("- **有效细分市场分析（n >= 20）**：")
            for vs in ranked_valid:
                den = vs["alive_known_count"]
                if den == 0:
                    alive_txt = "+3 状态已知的样本为 0（全部截尾且未观测到 open+3），存活率不可判"
                elif vs["alive_at_plus_3_count"] == 0:
                    alive_txt = f"+3 块末存活 0/{den}（无一满足落块 +3 条件）"
                else:
                    alive_txt = f"+3 块末存活 {vs['alive_at_plus_3_count']}/{den}（{vs['alive_at_plus_3_ratio_pct']}%）"
                if vs["alive_at_plus_3_count"] == 0:
                    prof_txt = "无已知存活 episode，利润不适用"
                elif vs["alive_priced_count"] == 0:
                    prof_txt = f"{vs['alive_at_plus_3_count']} 笔存活 episode 均无法折算 USD（价格锚点/小数位缺失），利润 UNKNOWN"
                elif vs["alive_and_profitable_count"] == 0:
                    prof_txt = f"已估价 {vs['alive_priced_count']} 笔存活 episode 中估算 +3 净利>0 者 0 笔"
                else:
                    prof_txt = (f"已估价 {vs['alive_priced_count']} 笔中 {vs['alive_and_profitable_count']} 笔估算 +3 净利>0，"
                                f"净利合计近似 ${vs['total_net_profit_approx_usd']:.4f}")
                closed = vs["closed_count"]
                comp_txt = (f"对手关闭 {vs['closer_distribution']['competitor']}/{closed}" if closed > 0 else "无已关闭 episode，关闭者不适用")
                flags: List[str] = []
                if vs["hurdle_unreliable_count"] > 0:
                    flags.append(f"{vs['hurdle_unreliable_count']} 笔 hurdle 不可信（动态费/Algebra/V4 hook 可能改费）")
                if vs["left_censored_count"] > 0:
                    flags.append(f"{vs['left_censored_count']} 笔为左截尾（开仓即首次观测）")
                src = vs["open_time_source_counts"]
                if vs["segment_name"].startswith("STOCK_TOKEN") and src:
                    flags.append("开仓时间来源 " + "/".join(f"{k}:{v}" for k, v in sorted(src.items())) +
                                 ("；含 received_utc 近似，时段划分不可靠" if src.get("received_utc") else ""))
                flag_txt = ("；注意：" + "；".join(flags)) if flags else ""
                lines.append(
                    f"  * `{vs['segment_name']}`（n={vs['episode_count']}，未截尾 {vs['uncensored_count']}）：持续块数 p50={vs['duration_p50']}/p90={vs['duration_p90']}，"
                    f"{alive_txt}；{prof_txt}；{comp_txt}{flag_txt}。"
                )

        lines.extend([
            "",
            "### 3.2 动态费 V4：只有原始价差，hurdle 与利润均 UNKNOWN",
        ])
        if rawgap["episode_count"] == 0:
            if ex["v4_dynamic_fee_pools_observed"] == 0:
                lines.append("- 窗口内没有动态费 V4 池的事件，`V4_DYNAMIC_FEE_RAWGAP` 无样本（不可据此判断“无机会”）。")
            else:
                lines.append(
                    f"- 窗口内观测到 {ex['v4_dynamic_fee_pools_observed']} 个动态费 V4 池，但没有原始价差超过（可信腿费率 + {self.rawgap_floor_bps:g} bps 下限）的 episode。"
                )
        else:
            den = rawgap["alive_known_count"]
            alive_txt = (f"+3 块末仍存活 {rawgap['alive_at_plus_3_count']}/{den}" if den > 0 else "+3 状态已知样本为 0")
            lines.append(
                f"- RAWGAP episode {rawgap['episode_count']} 个（原始价差 > 可信腿费率 + {self.rawgap_floor_bps:g} bps 下限，动态费本身未扣）；"
                f"未截尾持续块数 p50={rawgap['duration_p50']}/p90={rawgap['duration_p90']}，{alive_txt}。"
                "动态费实际费率未知，故不计利润、不参与排名；这些 episode 只说明价差持续时间，不说明可盈利。"
            )

        lines.extend(["", "### 3.3 扣除 Gas 后的近似汇总（仅有效、可观测分段）"])
        if not valid_segs:
            lines.append("- 无样本量达到 n>=20 的有效分段，不进行全市场有效机会汇总。")
        else:
            tot_alive_prof = sum(s["alive_and_profitable_count"] for s in valid_segs)
            tot_priced = sum(s["alive_priced_count"] for s in valid_segs)
            tot_alive = sum(s["alive_at_plus_3_count"] for s in valid_segs)
            tot_unp = sum(s["alive_unpriceable_count"] for s in valid_segs)
            profits = [s["total_net_profit_approx_usd"] for s in valid_segs if s["total_net_profit_approx_usd"] is not None]
            lines.append(
                f"- 假定每笔 Gas 为 `${self.gas_usd:.4f}`：有效分段 +3 已知存活 {tot_alive} 笔，其中已估价 {tot_priced} 笔、无法估价 {tot_unp} 笔；"
                f"已估价者中估算 +3 净利>0 共 {tot_alive_prof} 笔"
                + (f"，净利合计近似 ${sum(profits):.4f}（覆盖窗口内近似值，严禁外推到全天）。" if profits else "，无已估价样本，净利合计 UNKNOWN。")
            )

        lines.extend(["", "## 4. 结论（由上述数据条件逐条生成）"])
        k = 1
        if not valid_segs:
            lines.append(f"{k}. 所扫描窗口内没有样本数达到 n>=20 的可观测分段，样本不足，不可据此进行方向决策；可载入更多 raw capture run 后重新统计。")
            k += 1
        else:
            cands = [s for s in ranked_valid if s["alive_and_profitable_count"] > 0]
            if cands:
                lines.append(
                    f"{k}. 有效分段中出现“+3 块末仍存活且估算净利>0”的有：" + "；".join(
                        f"`{s['segment_name']}`（{s['alive_and_profitable_count']} 笔，近似合计 ${s['total_net_profit_approx_usd']:.4f}，"
                        f"+3 存活率 {s['alive_at_plus_3_ratio_pct']}%）" for s in cands
                    ) + "；该净利为零 RPC 近似，须以精确报价复核后才可作为候选。"
                )
            else:
                lines.append(
                    f"{k}. 有效分段（共 {len(valid_segs)} 个）中没有任何 episode 同时满足“+3 块末仍存活”与“估算净利>0”；"
                    f"其中 +3 已知存活合计 {sum(s['alive_at_plus_3_count'] for s in valid_segs)} 笔、已估价 {sum(s['alive_priced_count'] for s in valid_segs)} 笔。"
                )
            k += 1
            unpriced = [s for s in valid_segs if s["alive_at_plus_3_count"] > 0 and s["alive_priced_count"] == 0]
            if unpriced:
                lines.append(f"{k}. 以下有效分段存在 +3 存活 episode 但全部无法折算 USD，利润结论 UNKNOWN：" + "、".join(f"`{s['segment_name']}`" for s in unpriced) + "。")
                k += 1
            high_comp = [s for s in valid_segs if s["closed_count"] > 0 and s["closer_distribution"]["competitor"] / s["closed_count"] >= 0.5]
            if high_comp:
                lines.append(f"{k}. 对手关闭占比 >= 50% 的有效分段：" + "、".join(
                    f"`{s['segment_name']}`（{s['closer_distribution']['competitor']}/{s['closed_count']}）" for s in high_comp) + "。")
                k += 1
        thin = [s for s in sorted_degen if s["episode_count"] > 0]
        empty = [s for s in sorted_degen if s["episode_count"] == 0]
        if thin:
            lines.append(f"{k}. 样本不足（1 <= n < 20, DEGENERATE）的分段不下结论：" + "、".join(f"`{s['segment_name']}`(n={s['episode_count']})" for s in thin) + "。")
            k += 1
        if empty:
            lines.append(f"{k}. 本窗口内未出现 episode 的可观测分段（n=0，只说明窗口内未出现，不外推）：" + "、".join(f"`{s['segment_name']}`" for s in empty) + "。")
            k += 1
        if unobservable:
            lines.append(f"{k}. 不可观测分段（见第 0 节）的结论空缺，不得解读为无机会：" + "、".join(f"`{s['segment_name']}`" for s in unobservable) + "。")
            k += 1
        if ov["total_episodes"] > 0 and ov["total_censored"] * 2 > ov["total_episodes"]:
            lines.append(f"{k}. 截尾占比超过一半（{ov['total_censored']}/{ov['total_episodes']}），持续时长与存活率估计的置信度低。")
            k += 1

        lines.extend([
            "",
            "## 5. 方法局限（披露）",
            "- 利润为零 RPC 近似：V2/V2 为含费闭式解；V3/V4/混合为不跨 tick 的恒定流动性模型（受 ±1% 深度限制）；TRIANGLE 仅为宽松上界；均不是报价。",
            "- 价格只来自池事件的块末状态；V2 无 Sync、动态费 V4 的 hurdle 见第 0 节；registry 的 V3 fork/Algebra/V4 hook 费率可能与实际不符（见各段 hurdle 不可信计数）。",
            "- 覆盖只按块区间计：假定每个 getLogs 请求都带完整的地址/topic 过滤；若不同 run 用不同过滤集，区间并集不等于全部事件被覆盖（params_summary 不记录过滤集）。",
            "- 一个 getLogs 响应若被节点静默截断（无报错）无法识别；乱序迟到超过 reorder 窗口的 log 会计数并触发中止判据。",
            "- STOCK 时段优先用 log 的 blockTimestamp、其次 block_time_anchors，最后才是 received_utc（后者在回补采集时不是出块时间）。",
            "",
            "---",
            "*Report generated by tools/remote_census.py (Offline Zero-RPC)*",
        ])

        return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description="Robinhood Chain Remote Census (R20-RCENSUS fix2)")
    parser.add_argument("--raw-root", type=Path, required=True, help="Path to raw capture data directory or segment")
    parser.add_argument("--start-utc", type=str, default=None, help="Filter start UTC timestamp (ISO 8601)")
    parser.add_argument("--end-utc", type=str, default=None, help="Filter end UTC timestamp (ISO 8601)")
    parser.add_argument("--registry-file", type=Path, required=True, help="Pool registry JSON file")
    parser.add_argument("--tax-cache-file", type=Path, default=None, help="Token tax cache JSON file (fail-closed if corrupt)")
    parser.add_argument("--stock-registry", type=Path, default=None, help="Stock token registry JSON file")
    parser.add_argument("--block-time-anchors", type=Path, default=None,
                        help="block_time_anchors.json (default: data/block_time_anchors.json if present)")
    parser.add_argument("--competitor", action="append", default=None, help="Competitor address to identify (can repeat)")
    parser.add_argument("--out-dir", type=Path, required=True, help="Output directory for reports and jsonl")
    parser.add_argument("--max-rss-mb", type=float, default=None, help="Maximum allowed RSS in MB (fail-closed)")
    parser.add_argument("--gas-usd", type=float, default=0.003, help="Gas cost per arbitrage transaction in USD")
    parser.add_argument("--reorder-window-blocks", type=int, default=1000,
                        help="Lateness tolerated when merging overlapping runs (blocks); bounds buffer/dedup memory")
    parser.add_argument("--max-corrupt-logs", type=int, default=10, help="Abort when this many bad logs/records are seen")
    parser.add_argument("--rawgap-floor-bps", type=float, default=10.0,
                        help="Floor (bps, on top of trusted leg fees) for V4_DYNAMIC_FEE_RAWGAP episodes")

    args = parser.parse_args()

    anchors = args.block_time_anchors
    if anchors is None:
        default_anchors = ROOT / "data" / "block_time_anchors.json"
        anchors = default_anchors if default_anchors.is_file() else None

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
        reorder_window_blocks=args.reorder_window_blocks,
        max_corrupt_logs=args.max_corrupt_logs,
        rawgap_floor_bps=args.rawgap_floor_bps,
        block_time_anchors_file=anchors,
    )

    scanner.run_census()


if __name__ == "__main__":
    main()
