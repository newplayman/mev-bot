#!/usr/bin/env python3
"""
BSC Forward Capture Offline Analyzer (R14-BSCANA).
Offline log & block analyzer (Zero RPC).
Generates reports/BSC_FORWARD_ANALYSIS.json adhering to R14 specifications:
1. Coverage: block number range, header count, logs per block distribution (p50/p90/max),
   event counts by topic, top-50 active pools. References reports/BSC_FORWARD_CAPTURE_STATUS.json
   if present; marks all daily rates DEGENERATE if coverage is insufficient.
2. Pool State Reconstruction:
   - V2 from Sync reserve0/reserve1.
   - V3/PancakeV3 from Swap sqrtPriceX96/liquidity/tick.
   - Pool token0/token1/fee/factory/decimals from data/bsc_pool_meta.json.
   - Missing metadata pools counted and strictly excluded from price reconstruction.
3. Midprice Dislocation (Evidence Grade Q0, evidence_grade='Q0_MIDPRICE_DISLOCATION',
   not_an_opportunity=true):
   - Compares midprices across pools for identical token pairs at block boundaries.
   - Tracks episodes where dislocation exceeds fee threshold (fee_a + fee_b).
4. Incumbent Behavior (Logged inference with stated limitations):
   - Cyclic arbitrage: same tx, >= 2 swaps, closed-loop token flow.
   - Sandwich: same block, same pool, frontrun -> victim -> backrun.
   - Venus liquidation: LiquidateBorrow count and liquidator address distribution.
   - Top-20 actors with explicit role (sender/recipient/liquidator).
5. Anti-Falsification:
   - All conclusion statements assembled from variables.
   - Sample blocks < min_blocks (default 10000) marks overall status=DEGENERATE.
"""

import os
import sys
import json
import gzip
import hashlib
import argparse
import resource
from pathlib import Path
from datetime import datetime, timezone
from typing import Dict, Any, List, Optional, Tuple, Set
from collections import defaultdict, Counter, OrderedDict

try:
    import tomllib
except ImportError:
    import tomli as tomllib  # type: ignore

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools.census_incumbents import ALL_TOPICS as CENSUS_ALL_TOPICS
from tools.bsc_event_topics import (
    EVENT_TABLE,
    EVENT_BY_TOPIC,
    EVENT_BY_NAME,
    get_event_topic,
    parse_event_log,
)
from tools.probe_latency import percentile

DEFAULT_DATA_DIR = ROOT / "data" / "bsc_forward"
DEFAULT_STATUS_FILE = ROOT / "reports" / "BSC_FORWARD_CAPTURE_STATUS.json"
DEFAULT_META_FILE = ROOT / "data" / "bsc_pool_meta.json"
DEFAULT_META_FILE_V2 = ROOT / "data" / "bsc_pool_meta_v2.json"
DEFAULT_OUTPUT_FILE = ROOT / "reports" / "BSC_FORWARD_ANALYSIS.json"
DEFAULT_QUOTE_TOKENS_FILE = ROOT / "config" / "bsc_quote_tokens.toml"
DEFAULT_MIN_BLOCKS = 10000
DEFAULT_CHUNK_SIZE_SEGMENTS = 5
# rev73 review fix: was hardcoded to 0 (never exposed on the CLI), which made the
# carryover-merge below for cyclic-tx settlement a permanent no-op (chunk_max_block
# - 0 == chunk_max_block, so `bn_val <= settle_threshold` is true for every tx in the
# chunk by construction, i.e. nothing was ever actually carried into the next chunk).
# 2000 blocks (~15 min at BSC's ~0.45s/block) matches bsc_realized_arb.py's
# DEFAULT_CARRYOVER_BLOCKS, sized off the same measured WS-vs-HTTP-whitelist-venue
# log-arrival delay on this dataset (p90 ~352s / max ~478s, see that module's Pass 0
# docstring) -- comfortably above the observed max delay.
DEFAULT_CARRYOVER_BLOCKS = 2000


def get_current_rss_mb() -> float:
    """Returns process peak RSS in megabytes (MB) across Darwin/Linux platforms."""
    rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    if sys.platform == "darwin":
        return rss / (1024.0 * 1024.0)
    return rss / 1024.0


def chunk_topics(topics: List[str], max_per_sub: int = 3, max_topics_per_sub: Optional[int] = None) -> List[List[str]]:
    limit = max_topics_per_sub if max_topics_per_sub is not None else max_per_sub
    cleaned = [str(t).strip() for t in topics if t]
    if not cleaned:
        return []
    if limit is None or limit <= 0:
        return [cleaned]
    return [cleaned[i : i + limit] for i in range(0, len(cleaned), limit)]


def compute_topic_set_sha256(topics_or_groups: Any) -> str:
    """Computes deterministic SHA-256 hash of topics or subscription groups."""
    if (
        topics_or_groups
        and isinstance(topics_or_groups, (list, tuple))
        and isinstance(topics_or_groups[0], (list, tuple, set))
    ):
        norm_groups = [
            [str(t).strip().lower() for t in grp if t]
            for grp in topics_or_groups
        ]
        payload = json.dumps(norm_groups, separators=(",", ":"))
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    norm = sorted(set(str(t).strip().lower() for t in (topics_or_groups or []) if t))
    payload = json.dumps(norm, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


# R3: 3 subscriptions of max 3 topics each (3/3/1)
R3_SUBSCRIBED_TOPICS = [e.topic0 for e in EVENT_TABLE]
R3_SUBSCRIPTION_GROUPS = chunk_topics(R3_SUBSCRIBED_TOPICS, 3)
R3_TOPIC_SET_SHA256 = compute_topic_set_sha256(R3_SUBSCRIPTION_GROUPS)

# R2: Single subscription with all 7 topics (>3 topics; positions 4..7 dropped by endpoint)
R2_SUBSCRIBED_TOPICS = [e.topic0 for e in EVENT_TABLE]
R2_SUBSCRIPTION_GROUPS = [list(R2_SUBSCRIBED_TOPICS)]
R2_TOPIC_SET_SHA256 = compute_topic_set_sha256(R2_SUBSCRIBED_TOPICS)

# R1: Single subscription with 4 census topics (position 4 dropped by endpoint)
R1_SUBSCRIBED_TOPICS = list(CENSUS_ALL_TOPICS)
R1_SUBSCRIPTION_GROUPS = [list(R1_SUBSCRIBED_TOPICS)]
R1_TOPIC_SET_SHA256 = compute_topic_set_sha256(R1_SUBSCRIBED_TOPICS)

KNOWN_TOPIC_SETS: Dict[str, Tuple[List[List[str]], Set[str]]] = {
    R3_TOPIC_SET_SHA256: (R3_SUBSCRIPTION_GROUPS, set(t.lower() for t in R3_SUBSCRIBED_TOPICS)),
    R2_TOPIC_SET_SHA256: (R2_SUBSCRIPTION_GROUPS, set(t.lower() for t in R2_SUBSCRIBED_TOPICS)),
    R1_TOPIC_SET_SHA256: (R1_SUBSCRIPTION_GROUPS, set(t.lower() for t in R1_SUBSCRIBED_TOPICS)),
}


def load_quote_tokens_config(config_path: Optional[Path]) -> Optional[Dict[str, Any]]:
    """Loads config/bsc_quote_tokens.toml.

    If the file is missing or None, returns None (triggering UNPRICED mode per rule).
    """
    if config_path is None:
        return None
    p = Path(config_path)
    if not p.exists():
        return None
    try:
        with open(p, "rb") as f:
            return tomllib.load(f)
    except Exception:
        return None


def resolve_quote_tokens(
    quote_config: Optional[Dict[str, Any]],
    pool_meta: Dict[str, Dict[str, Any]],
) -> Optional[Dict[str, Dict[str, Any]]]:
    """Resolves quote token addresses strictly from config/bsc_quote_tokens.toml's
    configured `address` fields.

    Returns None if quote_config is None (triggering UNPRICED mode per rule).
    FORBIDDEN to hardcode contract addresses in code.

    `pool_meta` is accepted only for call-signature compatibility with existing
    callers (tools/bsc_realized_arb.py etc.) and is NOT used to infer a quote
    token's address from a pool's on-chain symbol() string (R14-BSCMETA2: BSC
    has scam/imitation tokens whose symbol() returns "WBNB"/"USDT"/etc. on an
    unrelated contract; matching by symbol alone would silently treat such a
    contract as the real anchor token). An address is trusted only when the
    main reviewer has explicitly written it into the config table.
    """
    if quote_config is None:
        return None

    resolved: Dict[str, Dict[str, Any]] = {}
    qt_section = quote_config.get("quote_tokens", {})

    for sym_key, entry in qt_section.items():
        if isinstance(entry, dict):
            addr = entry.get("address", "")
            if isinstance(addr, str) and addr.startswith("0x") and len(addr) >= 42:
                clean_addr = addr.lower()
                resolved[clean_addr] = {
                    "symbol": sym_key.upper(),
                    "decimals": entry.get("decimals", 18),
                    "is_anchor_usd": entry.get("is_anchor_usd", False),
                    "price_usd": entry.get("price_usd"),
                    "price_source": entry.get("price_source"),
                }

    return resolved


def load_pool_meta(meta_path: Path) -> Dict[str, Dict[str, Any]]:
    """Loads pool metadata mapping pool_address -> metadata."""
    if not meta_path.exists():
        return {}
    try:
        with open(meta_path, "r", encoding="utf-8") as f:
            data = json.load(f)
            if isinstance(data, dict):
                return {k.lower(): v for k, v in data.items()}
    except Exception:
        pass
    return {}


def load_capture_status(status_path: Path) -> Optional[Dict[str, Any]]:
    """Loads capture status JSON if present."""
    if not status_path.exists():
        return None
    try:
        with open(status_path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def collect_segment_files(
    data_dir: Path,
    explicit_segments: Optional[List[str]] = None,
    include_open: bool = False,
) -> List[Path]:
    """Collects segment files to process. By default, only sealed segments are included."""
    if explicit_segments:
        return [Path(p) for p in explicit_segments if Path(p).exists()]

    segments_dir = data_dir / "segments"
    manifest_file = data_dir / "manifest.json"

    files_to_read: Set[Path] = set()

    # 1. From manifest sealed list
    if manifest_file.exists():
        try:
            with open(manifest_file, "r", encoding="utf-8") as f:
                manifest = json.load(f)
                for item in manifest.get("sealed_segments", []):
                    fn = item.get("filename")
                    if fn:
                        p = segments_dir / fn
                        if p.exists():
                            files_to_read.add(p)
        except Exception:
            pass

    # 2. Files ending with .sealed
    if segments_dir.exists():
        for p in segments_dir.glob("*.sealed"):
            files_to_read.add(p)

        # 3. If --include-open, include all .jsonl.gz and .jsonl files
        if include_open:
            for p in segments_dir.glob("*.jsonl.gz"):
                files_to_read.add(p)
            for p in segments_dir.glob("*.jsonl"):
                files_to_read.add(p)

    return sorted(list(files_to_read))


def parse_segment_line(line: str) -> Optional[Tuple[str, Dict[str, Any]]]:
    """
    Parses a single JSONL record.
    Discriminates record type using both 'kind'/'record_type' and 'topics' presence.
    Returns ('header', data) or ('log', data) or None.
    """
    line_str = line.strip()
    if not line_str:
        return None
    try:
        row = json.loads(line_str)
    except Exception:
        return None

    if not isinstance(row, dict):
        return None

    kind = row.get("kind") or row.get("record_type")
    if kind == "header":
        return ("header", row)
    elif kind == "log":
        return ("log", row)

    # Secondary discrimination: check topics field
    if "topics" in row and row["topics"] is not None and isinstance(row["topics"], list):
        return ("log", row)

    # Tertiary discrimination: header fields
    if "number" in row or "parentHash" in row or "baseFeePerGas" in row:
        return ("header", row)

    return None


def calculate_v2_midprice(
    reserve0: int, reserve1: int, dec0: int, dec1: int, pool_token0: str, pair_token0: str
) -> Optional[float]:
    """
    Calculates midprice of pair_token1 per 1 unit of pair_token0 in human units.
    """
    if reserve0 <= 0 or reserve1 <= 0:
        return None

    human_res0 = reserve0 / (10**dec0)
    human_res1 = reserve1 / (10**dec1)

    # Price of pool's token1 in terms of pool's token0
    price_t1_in_t0 = human_res1 / human_res0

    if pool_token0.lower() == pair_token0.lower():
        # Canonical token0 is pool token0, token1 is pool token1
        return price_t1_in_t0
    else:
        # Inverted
        return 1.0 / price_t1_in_t0 if price_t1_in_t0 > 0 else None


def calculate_v3_midprice(
    sqrt_price_x96: int, dec0: int, dec1: int, pool_token0: str, pair_token0: str
) -> Optional[float]:
    """
    Calculates V3 midprice from sqrtPriceX96:
    raw_price = (sqrtPriceX96 / 2^96)^2
    human_price = raw_price * 10^(dec0 - dec1)
    """
    if sqrt_price_x96 <= 0:
        return None

    raw_price = (sqrt_price_x96 / (1 << 96)) ** 2
    decimal_adjustment = 10 ** (dec0 - dec1)
    price_t1_in_t0 = raw_price * decimal_adjustment

    if pool_token0.lower() == pair_token0.lower():
        return price_t1_in_t0
    else:
        return 1.0 / price_t1_in_t0 if price_t1_in_t0 > 0 else None


DEFAULT_POOL_FEE_RAW = 2500  # PancakeV2 0.25%, in 1e-6 units


def pool_fee_bps(meta: Dict[str, Any]) -> float:
    """
    Converts the pool_meta 'fee' field to basis points.

    The 'fee' field is in 1e-6 units (hundredths of a bip) for every venue written by
    bsc_pool_meta_fetch.py / bsc_pool_meta_v2_fetch.py (V2 default 2500, V3 fee(),
    Uniswap V4 / Pancake Infinity PoolKey.fee), so bps = fee / 100:
    100 -> 1, 500 -> 5, 2500 -> 25, 10000 -> 100.
    Missing/None/0 falls back to DEFAULT_POOL_FEE_RAW (25 bps).
    """
    fee_raw = meta.get("fee", DEFAULT_POOL_FEE_RAW) or DEFAULT_POOL_FEE_RAW
    return fee_raw / 100.0


def analyze_forward_data(
    segment_files: List[Path],
    pool_meta: Dict[str, Dict[str, Any]],
    capture_status: Optional[Dict[str, Any]] = None,
    min_blocks: int = DEFAULT_MIN_BLOCKS,
    manifest_data: Optional[Dict[str, Any]] = None,
    data_dir: Optional[Path] = None,
    quote_tokens_file: Optional[Path] = DEFAULT_QUOTE_TOKENS_FILE,
    chunk_size: Optional[int] = DEFAULT_CHUNK_SIZE_SEGMENTS,
    max_rss_mb: Optional[float] = None,
    carryover_blocks: int = DEFAULT_CARRYOVER_BLOCKS,
) -> Dict[str, Any]:
    """Performs full forward dataset analysis with memory-bounded streaming/chunking."""

    # Resolve quote tokens configuration
    quote_config = load_quote_tokens_config(quote_tokens_file)
    quote_tokens_map = resolve_quote_tokens(quote_config, pool_meta)

    wbnb_addr = None
    usd_stable_addrs: Set[str] = set()
    if quote_tokens_map:
        for addr, q_info in quote_tokens_map.items():
            if q_info.get("symbol") == "WBNB":
                wbnb_addr = addr
            elif q_info.get("is_anchor_usd"):
                usd_stable_addrs.add(addr)

    wbnb_usd_prices: List[float] = []
    block_to_sha: Dict[int, str] = {}

    # Load manifest if not provided
    if manifest_data is None:
        manifest_path = None
        candidates = []
        if data_dir:
            candidates.append(Path(data_dir) / "manifest.json")
        if segment_files:
            candidates.append(segment_files[0].parent / "manifest.json")
            candidates.append(segment_files[0].parent.parent / "manifest.json")
        candidates.append(DEFAULT_DATA_DIR / "manifest.json")
        for cand in candidates:
            if cand.exists():
                manifest_path = cand
                break
        if manifest_path and manifest_path.exists():
            try:
                with open(manifest_path, "r", encoding="utf-8") as f:
                    manifest_data = json.load(f)
            except Exception:
                manifest_data = None

    manifest_segment_info: Dict[str, Tuple[str, Set[str], List[List[str]]]] = {}
    default_manifest_sha = None
    default_manifest_groups = None
    if manifest_data:
        default_manifest_sha = manifest_data.get("topic_set_sha256") or R1_TOPIC_SET_SHA256
        if manifest_data.get("subscription_groups"):
            default_manifest_groups = manifest_data["subscription_groups"]
        elif default_manifest_sha in KNOWN_TOPIC_SETS:
            default_manifest_groups = KNOWN_TOPIC_SETS[default_manifest_sha][0]
        elif manifest_data.get("subscribed_topics"):
            default_manifest_groups = [manifest_data["subscribed_topics"]]
        else:
            default_manifest_groups = R1_SUBSCRIPTION_GROUPS

        for s in manifest_data.get("sealed_segments", []):
            fn = s.get("filename")
            if not fn:
                continue
            s_sha = s.get("topic_set_sha256") or default_manifest_sha
            if s.get("subscription_groups"):
                s_groups = s["subscription_groups"]
                s_topics = set(str(t).lower() for g in s_groups for t in g)
            elif s_sha in KNOWN_TOPIC_SETS:
                s_groups, s_topics = KNOWN_TOPIC_SETS[s_sha]
            elif s.get("subscribed_topics"):
                s_groups = [s["subscribed_topics"]]
                s_topics = set(str(t).lower() for t in s["subscribed_topics"])
            else:
                s_groups = default_manifest_groups
                s_topics = set(str(t).lower() for g in s_groups for t in g)

            manifest_segment_info[fn] = (s_sha, s_topics, s_groups)
            if fn.endswith(".sealed"):
                manifest_segment_info[fn[:-7]] = (s_sha, s_topics, s_groups)

    # Cross-chunk accumulated state
    seen_header_blocks: Set[int] = set()
    logs_per_block_counter: Counter = Counter()
    total_logs_read = 0
    pool_log_counts: Counter = Counter()
    topic_counts: Counter = Counter()
    missing_meta_pools_seen: Set[str] = set()
    event_sources_observed: Dict[str, Set[str]] = defaultdict(set)
    segment_sources_observed: Dict[str, Set[str]] = defaultdict(set)

    topic_groups_data: Dict[str, Dict[str, Any]] = defaultdict(
        lambda: {
            "segments": set(),
            "blocks": set(),
            "headers_count": 0,
            "total_logs": 0,
            "subscribed_topics": set(),
            "subscription_groups": None,
            "event_counts": Counter(),
        }
    )

    # Cross-chunk state for pool reconstruction and midprice dislocations
    active_pool_states: Dict[str, Dict[str, Any]] = {}
    active_episodes: Dict[Tuple[str, str, str], Dict[str, Any]] = {}
    completed_episodes: List[Dict[str, Any]] = []

    # Map pool -> canonical pair
    pool_canonical_pair: Dict[str, Tuple[str, str]] = {}
    for addr, meta in pool_meta.items():
        t0 = meta.get("token0")
        t1 = meta.get("token1")
        if t0 and t1:
            can_pair = (min(t0.lower(), t1.lower()), max(t0.lower(), t1.lower()))
            pool_canonical_pair[addr.lower()] = can_pair

    # Cross-chunk state for incumbent behavior
    sandwich_events: List[Dict[str, Any]] = []
    sandwich_actors: Counter = Counter()
    liquidation_events: List[Dict[str, Any]] = []
    liq_actors: Counter = Counter()
    # rev73 review fix: cyclic_raw_candidates is keyed by tx_hash (not a plain list)
    # so a residual cross-chunk-split tx_hash -- one whose logs are so late that even
    # the (now-functional) carryover_blocks margin above doesn't merge them into the
    # same settlement -- overwrites its own prior partial-leg entry instead of adding
    # a SECOND, separately-counted candidate for the same real transaction. Any
    # tx_hash settled more than once is additionally recorded in
    # cross_chunk_split_tx_hashes and excluded entirely below (mirrors
    # bsc_realized_arb.py's settled_tx_record policy: never guess which partial
    # view was "more complete", exclude both).
    cyclic_raw_candidates: "OrderedDict[str, Dict[str, Any]]" = OrderedDict()
    cyclic_tx_settle_count: Counter = Counter()
    carryover_swap_logs_by_tx: Dict[str, List[Dict[str, Any]]] = {}

    def _settle_cyclic_tx(tx_hash: str, tx_logs: List[Dict[str, Any]]) -> None:
        """Parses one tx's swap-event legs and records/updates its cyclic-candidate
        entry. Called once per (chunk, tx_hash) settlement; a tx_hash settled more
        than once across chunks is a cross-chunk-split residual -- see comment above."""
        cyclic_tx_settle_count[tx_hash] += 1
        parsed_swaps = []
        for l in tx_logs:
            p_ev = parse_event_log(l)
            if p_ev and ("amount0" in p_ev or "amount0_in" in p_ev):
                parsed_swaps.append(p_ev)
        if not parsed_swaps:
            return

        tx_sha = tx_logs[0].get("_topic_set_sha256")
        if not tx_sha and tx_logs[0].get("blockNumber") is not None:
            b_val = tx_logs[0].get("blockNumber")
            bn_val = int(b_val, 16) if isinstance(b_val, str) and b_val.startswith("0x") else int(b_val) if b_val else 0
            tx_sha = block_to_sha.get(bn_val)
        if not tx_sha:
            tx_sha = default_manifest_sha or R3_TOPIC_SET_SHA256

        parsed_swaps.sort(
            key=lambda s: (
                int(s.get("tx_index", 0) or 0),
                int(s.get("log_index", 0) or 0),
            )
        )

        legs = []
        for swap in parsed_swaps:
            p_addr = swap.get("pool", "").lower()
            meta = pool_meta.get(p_addr)
            if not meta or not meta.get("token0") or not meta.get("token1"):
                continue
            t0 = meta["token0"].lower()
            t1 = meta["token1"].lower()

            # V2 Swap
            if "amount0_in" in swap or "amount1_in" in swap:
                a0_in = swap.get("amount0_in", 0) or 0
                a1_in = swap.get("amount1_in", 0) or 0
                a0_out = swap.get("amount0_out", 0) or 0
                a1_out = swap.get("amount1_out", 0) or 0

                if a0_in > 0 and a1_out > 0:
                    legs.append({
                        "pool": p_addr,
                        "version": "V2",
                        "token_in": t0,
                        "amount_in": a0_in,
                        "token_out": t1,
                        "amount_out": a1_out,
                        "swap": swap,
                    })
                elif a1_in > 0 and a0_out > 0:
                    legs.append({
                        "pool": p_addr,
                        "version": "V2",
                        "token_in": t1,
                        "amount_in": a1_in,
                        "token_out": t0,
                        "amount_out": a0_out,
                        "swap": swap,
                    })
            # V3 / PancakeV3 / V4 Swap (signed amounts)
            elif "amount0" in swap or "amount1" in swap:
                a0 = swap.get("amount0", 0) or 0
                a1 = swap.get("amount1", 0) or 0

                if a0 > 0 and a1 < 0:
                    legs.append({
                        "pool": p_addr,
                        "version": swap.get("version", "V3"),
                        "token_in": t0,
                        "amount_in": a0,
                        "token_out": t1,
                        "amount_out": abs(a1),
                        "swap": swap,
                    })
                elif a0 < 0 and a1 > 0:
                    legs.append({
                        "pool": p_addr,
                        "version": swap.get("version", "V3"),
                        "token_in": t1,
                        "amount_in": a1,
                        "token_out": t0,
                        "amount_out": abs(a0),
                        "swap": swap,
                    })

        is_cyclic = (len(legs) >= 2 and legs[0]["token_in"] == legs[-1]["token_out"])
        cyclic_raw_candidates[tx_hash] = {
            "tx_hash": tx_hash,
            "tx_sha": tx_sha,
            "legs": legs,
            "is_cyclic": is_cyclic,
        }

    aborted_due_to_max_rss = False
    abort_rss_mb = 0.0

    # Determine chunk partitions
    effective_chunk_size = (
        chunk_size if (chunk_size is not None and chunk_size > 0) else (len(segment_files) if segment_files else 1)
    )
    num_chunk_starts = (
        list(range(0, len(segment_files), effective_chunk_size)) if segment_files else []
    )

    for chunk_pos, chunk_start in enumerate(num_chunk_starts):
        is_last_chunk = (chunk_pos == len(num_chunk_starts) - 1)
        chunk_files = segment_files[chunk_start : chunk_start + effective_chunk_size]

        chunk_logs_by_block: Dict[int, List[Dict[str, Any]]] = defaultdict(list)
        chunk_swap_logs_by_tx: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
        chunk_header_blocks: Set[int] = set()

        for sf in chunk_files:
            seg_sha = None
            seg_topics = None
            seg_groups = None
            if sf.name in manifest_segment_info:
                seg_sha, seg_topics, seg_groups = manifest_segment_info[sf.name]
            elif (sf.name + ".sealed") in manifest_segment_info:
                seg_sha, seg_topics, seg_groups = manifest_segment_info[sf.name + ".sealed"]
            elif manifest_data is not None:
                seg_sha = default_manifest_sha
                seg_groups = default_manifest_groups
                seg_topics = set(str(t).lower() for g in seg_groups for t in g)
            else:
                seg_sha = R3_TOPIC_SET_SHA256
                seg_groups = R3_SUBSCRIPTION_GROUPS
                seg_topics = set(t.lower() for t in R3_SUBSCRIBED_TOPICS)

            opener = gzip.open if str(sf).endswith(".gz") or (str(sf).endswith(".sealed") and ".jsonl.gz" in sf.name) else open
            try:
                with opener(sf, "rt", encoding="utf-8", errors="replace") as f:
                    for line in f:
                        parsed = parse_segment_line(line)
                        if not parsed:
                            continue
                        rec_type, row = parsed
                        line_sha = row.get("topic_set_sha256") or seg_sha
                        line_groups = row.get("subscription_groups")
                        if not line_groups:
                            if line_sha in KNOWN_TOPIC_SETS:
                                line_groups = KNOWN_TOPIC_SETS[line_sha][0]
                            else:
                                line_groups = seg_groups

                        line_topics = set(str(t).lower() for g in (line_groups or []) for t in g) if line_groups else set(seg_topics)

                        grp = topic_groups_data[line_sha]
                        grp["segments"].add(sf.name)
                        grp["subscribed_topics"].update(line_topics)
                        if line_groups and grp["subscription_groups"] is None:
                            grp["subscription_groups"] = line_groups

                        if rec_type == "header":
                            b_raw = row.get("number") or row.get("blockNumber")
                            if b_raw is not None:
                                bn = int(b_raw, 16) if isinstance(b_raw, str) and b_raw.startswith("0x") else int(b_raw)
                                seen_header_blocks.add(bn)
                                chunk_header_blocks.add(bn)
                                grp["headers_count"] += 1
                                grp["blocks"].add(bn)
                                block_to_sha[bn] = line_sha
                        elif rec_type == "log":
                            total_logs_read += 1
                            b_raw = row.get("blockNumber")
                            bn = int(b_raw, 16) if isinstance(b_raw, str) and b_raw.startswith("0x") else int(b_raw) if b_raw else 0
                            grp["total_logs"] += 1
                            grp["blocks"].add(bn)
                            block_to_sha[bn] = line_sha
                            row["_topic_set_sha256"] = line_sha
                            addr = (row.get("address") or "").lower()
                            if addr:
                                pool_log_counts[addr] += 1
                            topics = row.get("topics") or []
                            if topics:
                                t0 = str(topics[0]).lower()
                                ev_entry = EVENT_BY_TOPIC.get(t0)
                                ev_name = ev_entry.name if ev_entry else f"unknown_topic_{t0[:10]}"
                                topic_counts[ev_name] += 1
                                grp["event_counts"][ev_name] += 1
                                rec_source = row.get("source")
                                if rec_source:
                                    event_sources_observed[ev_name].add(rec_source)
                                    segment_sources_observed[sf.name].add(rec_source)
                            logs_per_block_counter[bn] += 1
                            chunk_logs_by_block[bn].append(row)
                            tx_h = (row.get("transactionHash") or "").lower()
                            if tx_h:
                                chunk_swap_logs_by_tx[tx_h].append(row)
            except Exception:
                continue

        # Process blocks in this chunk sequentially
        chunk_all_blocks = sorted(chunk_header_blocks | set(chunk_logs_by_block.keys()))
        for bn in chunk_all_blocks:
            b_logs = chunk_logs_by_block.get(bn, [])
            # Sort logs by (txIndex, logIndex)
            b_logs.sort(
                key=lambda l: (
                    int(l.get("transactionIndex", 0), 16)
                    if isinstance(l.get("transactionIndex"), str) and l.get("transactionIndex").startswith("0x")
                    else int(l.get("transactionIndex") or 0),
                    int(l.get("logIndex", 0), 16)
                    if isinstance(l.get("logIndex"), str) and l.get("logIndex").startswith("0x")
                    else int(l.get("logIndex") or 0),
                )
            )

            for l in b_logs:
                parsed_ev = parse_event_log(l)
                if not parsed_ev:
                    continue

                pool_addr = parsed_ev.get("pool", "").lower()
                if not pool_addr:
                    continue

                # Check metadata
                if pool_addr not in pool_meta or not pool_meta[pool_addr].get("token0"):
                    missing_meta_pools_seen.add(pool_addr)
                    continue

                meta = pool_meta[pool_addr]
                ev_name = parsed_ev.get("event_name")

                if ev_name == "PancakeV2_Sync":
                    active_pool_states[pool_addr] = {
                        "version": "V2",
                        "reserve0": parsed_ev["reserve0"],
                        "reserve1": parsed_ev["reserve1"],
                        "last_updated_block": bn,
                    }
                elif ev_name in ("UniswapV3_Swap", "PancakeV3_Swap", "PancakeV4_Swap", "PancakeInfinity_CL_Swap"):
                    active_pool_states[pool_addr] = {
                        "version": meta.get("version", "V3"),
                        "sqrtPriceX96": parsed_ev["sqrtPriceX96"],
                        "liquidity": parsed_ev.get("liquidity", 0),
                        "tick": parsed_ev.get("tick", 0),
                        "last_updated_block": bn,
                    }

            # End of block: Compute prices for all active pools
            pair_to_pool_prices: Dict[Tuple[str, str], List[Tuple[str, float, float]]] = defaultdict(list)
            for p_addr, state in active_pool_states.items():
                can_pair = pool_canonical_pair.get(p_addr)
                if not can_pair:
                    continue
                meta = pool_meta.get(p_addr, {})
                t0 = meta.get("token0", "").lower()
                d0 = meta.get("token0_decimals", 18) or 18
                d1 = meta.get("token1_decimals", 18) or 18
                fee_bps = pool_fee_bps(meta)

                price = None
                if state["version"] == "V2":
                    r0 = state.get("reserve0", 0)
                    r1 = state.get("reserve1", 0)
                    price = calculate_v2_midprice(r0, r1, d0, d1, t0, can_pair[0])
                else:
                    sqrt_p = state.get("sqrtPriceX96", 0)
                    price = calculate_v3_midprice(sqrt_p, d0, d1, t0, can_pair[0])

                if price is not None and price > 0:
                    pair_to_pool_prices[can_pair].append((p_addr, price, fee_bps))
                    if wbnb_addr:
                        if can_pair[0] == wbnb_addr and can_pair[1] in usd_stable_addrs:
                            wbnb_usd_prices.append(price)
                        elif can_pair[1] == wbnb_addr and can_pair[0] in usd_stable_addrs:
                            wbnb_usd_prices.append(1.0 / price)

            # Check dislocations between pools for the same pair
            seen_dislocation_keys: Set[Tuple[str, str, str]] = set()

            for can_pair, pool_list in pair_to_pool_prices.items():
                if len(pool_list) < 2:
                    continue
                for i in range(len(pool_list)):
                    for j in range(i + 1, len(pool_list)):
                        p_a, price_a, fee_a = pool_list[i]
                        p_b, price_b, fee_b = pool_list[j]

                        min_p = min(price_a, price_b)
                        if min_p <= 0:
                            continue
                        delta_bps = (abs(price_a - price_b) / min_p) * 10000.0
                        threshold_bps = fee_a + fee_b

                        pair_key = (
                            f"{can_pair[0]}/{can_pair[1]}",
                            min(p_a, p_b),
                            max(p_a, p_b),
                        )

                        if delta_bps > threshold_bps:
                            seen_dislocation_keys.add(pair_key)
                            if pair_key in active_episodes:
                                ep = active_episodes[pair_key]
                                ep["end_block"] = bn
                                ep["duration_blocks"] = bn - ep["start_block"] + 1
                                if delta_bps > ep["peak_bps"]:
                                    ep["peak_bps"] = round(delta_bps, 2)
                            else:
                                active_episodes[pair_key] = {
                                    "token_pair": pair_key[0],
                                    "pool_a": pair_key[1],
                                    "pool_b": pair_key[2],
                                    "start_block": bn,
                                    "end_block": bn,
                                    "duration_blocks": 1,
                                    "peak_bps": round(delta_bps, 2),
                                    "threshold_bps": round(threshold_bps, 2),
                                    "evidence_grade": "Q0_MIDPRICE_DISLOCATION",
                                    "not_an_opportunity": True,
                                }

            # Close episodes that were not seen in this block
            keys_to_remove = []
            for ep_key, ep in active_episodes.items():
                if ep_key not in seen_dislocation_keys:
                    ep["closed_at_block"] = bn
                    completed_episodes.append(ep)
                    keys_to_remove.append(ep_key)
            for k in keys_to_remove:
                del active_episodes[k]

            # 3.2 Sandwich Detection (same block, same pool)
            pool_swaps: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
            for l in b_logs:
                p_ev = parse_event_log(l)
                if p_ev and ("amount0" in p_ev or "amount0_in" in p_ev):
                    pool_swaps[p_ev["pool"]].append(p_ev)

            for pool_addr, swaps in pool_swaps.items():
                if len(swaps) >= 3:
                    swaps.sort(key=lambda s: (s.get("tx_index", 0), s.get("log_index", 0)))
                    for i in range(len(swaps) - 2):
                        s_front = swaps[i]
                        s_mid = swaps[i + 1]
                        s_back = swaps[i + 2]

                        front_tx = s_front.get("tx_hash")
                        mid_tx = s_mid.get("tx_hash")
                        back_tx = s_back.get("tx_hash")

                        # Distinct transactions: frontrun != mid, backrun != mid, frontrun != backrun
                        if front_tx != back_tx and front_tx != mid_tx and back_tx != mid_tx:
                            # Attacker identity matches
                            att_front = s_front.get("to") or s_front.get("sender")
                            att_back = s_back.get("to") or s_back.get("sender")
                            victim_att = s_mid.get("to") or s_mid.get("sender")

                            if att_front and att_back and (att_front.lower() == att_back.lower()) and (att_front.lower() != (victim_att or "").lower()):
                                # Opposite directions: frontrun bought token1 -> backrun sold token1
                                front_dir = None
                                back_dir = None
                                if "amount0_in" in s_front:  # V2
                                    front_dir = "0_to_1" if s_front["amount0_in"] > 0 else "1_to_0"
                                elif "amount0" in s_front:
                                    front_dir = "0_to_1" if s_front["amount0"] > 0 else "1_to_0"

                                if "amount0_in" in s_back:
                                    back_dir = "0_to_1" if s_back["amount0_in"] > 0 else "1_to_0"
                                elif "amount0" in s_back:
                                    back_dir = "0_to_1" if s_back["amount0"] > 0 else "1_to_0"

                                if front_dir and back_dir and front_dir != back_dir:
                                    role = "recipient" if s_front.get("to") else "sender"
                                    attacker_addr = att_front.lower()
                                    sandwich_actors[(attacker_addr, role)] += 1
                                    sandwich_events.append({
                                        "block_number": bn,
                                        "pool": pool_addr,
                                        "frontrun_tx": front_tx,
                                        "victim_tx": mid_tx,
                                        "backrun_tx": back_tx,
                                        "attacker": attacker_addr,
                                        "attacker_role": role,
                                    })

            # 3.3 Venus Liquidations
            for l in b_logs:
                p_ev = parse_event_log(l)
                if p_ev and p_ev.get("event_name") == "Venus_LiquidateBorrow":
                    liq_addr = (p_ev.get("liquidator") or "unknown").lower()
                    role = "liquidator (from event topics[1])"
                    liq_actors[(liq_addr, role)] += 1
                    liquidation_events.append(p_ev)

            # Clear memory for this block
            chunk_logs_by_block[bn] = []

        del chunk_logs_by_block

        # Merge carryover swap logs from previous chunk
        if carryover_swap_logs_by_tx:
            for h, prior in carryover_swap_logs_by_tx.items():
                chunk_swap_logs_by_tx[h] = prior + chunk_swap_logs_by_tx.get(h, [])
            carryover_swap_logs_by_tx = {}

        if is_last_chunk:
            tx_to_settle = chunk_swap_logs_by_tx
        else:
            chunk_max_block = max(chunk_all_blocks) if chunk_all_blocks else 0
            settle_threshold = chunk_max_block - carryover_blocks
            tx_to_settle = {}
            for h, tx_logs in chunk_swap_logs_by_tx.items():
                b_val = tx_logs[0].get("blockNumber")
                bn_val = int(b_val, 16) if isinstance(b_val, str) and b_val.startswith("0x") else int(b_val) if b_val else 0
                if bn_val <= settle_threshold:
                    tx_to_settle[h] = tx_logs
                else:
                    carryover_swap_logs_by_tx[h] = tx_logs

        # Process swap transactions to extract cyclic candidate info
        for tx_hash, tx_logs in tx_to_settle.items():
            _settle_cyclic_tx(tx_hash, tx_logs)

        del chunk_swap_logs_by_tx, tx_to_settle

        # Check --max-rss-mb guard between chunks
        if max_rss_mb is not None and max_rss_mb > 0:
            cur_rss = get_current_rss_mb()
            if cur_rss > max_rss_mb:
                aborted_due_to_max_rss = True
                abort_rss_mb = cur_rss
                print(f"[!] Peak RSS {cur_rss:.2f} MB exceeded --max-rss-mb={max_rss_mb:.2f} MB limit. Aborting cleanly with partial results.")
                break

    # If aborted with leftover carryover, settle them now
    if carryover_swap_logs_by_tx:
        for tx_hash, tx_logs in carryover_swap_logs_by_tx.items():
            _settle_cyclic_tx(tx_hash, tx_logs)
        carryover_swap_logs_by_tx = {}

    # rev73 review fix: a tx_hash settled more than once (cross_chunk_tx_settle_count > 1)
    # was seen with only a partial leg list each time (the carryover-merge above only
    # bridges ONE chunk boundary; a delay exceeding carryover_blocks, or a residual after
    # a --max-rss-mb abort, can still split a tx across a settlement boundary). Neither
    # partial view's is_cyclic/legs can be trusted, so -- exactly like
    # bsc_realized_arb.py's cross_chunk_split_tx_hashes handling -- every such tx_hash is
    # excluded entirely rather than silently kept under whichever partial view settled
    # last (which would otherwise both mis-classify a real cyclic-arb tx as non-cyclic,
    # from an incomplete leg chain, AND drop it from the coverage denominator silently).
    cross_chunk_split_tx_hashes = {h for h, c in cyclic_tx_settle_count.items() if c > 1}
    for h in cross_chunk_split_tx_hashes:
        cyclic_raw_candidates.pop(h, None)
    cyclic_raw_candidates = list(cyclic_raw_candidates.values())

    # Window metrics
    all_blocks_seen = sorted(seen_header_blocks | set(logs_per_block_counter.keys()))
    start_block = all_blocks_seen[0] if all_blocks_seen else 0
    end_block = all_blocks_seen[-1] if all_blocks_seen else 0
    block_span = (end_block - start_block + 1) if all_blocks_seen else 0
    header_count = len(seen_header_blocks)

    # Close remaining open episodes at window end
    for ep in active_episodes.values():
        ep["closed_at_block"] = end_block
        completed_episodes.append(ep)
    active_episodes.clear()

    # Logs per block distribution
    logs_per_block_list = [logs_per_block_counter[b] for b in all_blocks_seen] if all_blocks_seen else []
    p50_logs = percentile(logs_per_block_list, 50) if logs_per_block_list else 0.0
    p90_logs = percentile(logs_per_block_list, 90) if logs_per_block_list else 0.0
    max_logs = max(logs_per_block_list) if logs_per_block_list else 0
    min_logs = min(logs_per_block_list) if logs_per_block_list else 0
    mean_logs = round(sum(logs_per_block_list) / len(logs_per_block_list), 2) if logs_per_block_list else 0.0

    # Top-50 active pools
    top_50_pools = [
        {"pool_address": addr, "log_count": count}
        for addr, count in pool_log_counts.most_common(50)
    ]

    # Evaluate capture status file
    capture_status_found = capture_status is not None
    coverage_ratio = capture_status.get("coverage_ratio", 1.0) if capture_status else 1.0
    coverage_eval = capture_status.get("coverage_evaluation", "PASS") if capture_status else "PASS"
    coverage_is_sufficient = (
        capture_status_found
        and coverage_ratio >= 0.95
        and coverage_eval == "PASS"
    )

    # Rule 3 / Degenerate flag for sample size
    is_sample_degenerate = block_span < min_blocks
    overall_status = "DEGENERATE" if (is_sample_degenerate or not coverage_is_sufficient or aborted_due_to_max_rss) else "PASS"

    diff_blocks = block_span - min_blocks
    if is_sample_degenerate:
        sample_summary = f"block_span={block_span} < min_blocks={min_blocks} (diff={diff_blocks}); sample_status=DEGENERATE"
    else:
        sample_summary = f"block_span={block_span} >= min_blocks={min_blocks} (diff={diff_blocks:+d}); sample_status=PASS"

    if not capture_status_found:
        coverage_summary = "capture_status_file_found=False; coverage_status=DEGENERATE"
    elif coverage_eval != "PASS":
        coverage_summary = f"coverage_ratio={coverage_ratio:.4f}; coverage_evaluation={coverage_eval} != PASS; coverage_status=DEGENERATE"
    elif coverage_ratio < 0.95:
        diff_cov = coverage_ratio - 0.95
        coverage_summary = f"capture coverage_ratio={coverage_ratio:.4f} < target=0.9500 (diff={diff_cov:+.4f}); coverage_status=DEGENERATE"
    else:
        diff_cov = coverage_ratio - 0.95
        coverage_summary = f"capture coverage_ratio={coverage_ratio:.4f} >= target=0.9500 (diff={diff_cov:+.4f}); coverage_status=PASS"

    overall_summary = (
        f"{sample_summary}; {coverage_summary}; headers_observed={header_count}; overall_status={overall_status}"
    )
    if aborted_due_to_max_rss:
        overall_summary += f"; ABORTED_MAX_RSS: Peak RSS {abort_rss_mb:.2f} MB exceeded --max-rss-mb={max_rss_mb:.2f} MB limit"
    if overall_status == "DEGENERATE":
        overall_summary += "; affirmative MEV conclusions excluded per Anti-Falsification Rule 3"

    # Dislocation summary statistics
    ep_durations = [ep["duration_blocks"] for ep in completed_episodes]
    ep_peaks = [ep["peak_bps"] for ep in completed_episodes]

    # Topic Set Grouping & Coverage Analysis
    topic_set_groups: Dict[str, Dict[str, Any]] = {}
    for sha, grp in topic_groups_data.items():
        blocks = sorted(grp["blocks"])
        grp_start = blocks[0] if blocks else None
        grp_end = blocks[-1] if blocks else None
        grp_span = (grp_end - grp_start + 1) if blocks else 0

        groups = grp.get("subscription_groups")
        if not groups:
            if sha in KNOWN_TOPIC_SETS:
                groups = KNOWN_TOPIC_SETS[sha][0]
            elif grp.get("subscribed_topics"):
                groups = [sorted(list(grp["subscribed_topics"]))]
            else:
                groups = R3_SUBSCRIPTION_GROUPS

        effective_topics: Set[str] = set()
        ineffective_topics: Set[str] = set()
        for sub_grp in groups:
            for idx, t in enumerate(sub_grp):
                t_clean = str(t).strip().lower()
                if idx < 3:
                    effective_topics.add(t_clean)
                else:
                    # Endpoint silently dropped topics beyond the 3rd topic in a single subscription!
                    ineffective_topics.add(t_clean)

        all_grp_topics = effective_topics | ineffective_topics

        subscribed_events = [e.name for e in EVENT_TABLE if e.topic0.lower() in all_grp_topics]
        effective_subscribed_events = [e.name for e in EVENT_TABLE if e.topic0.lower() in effective_topics]
        ineffective_subscribed_events = [e.name for e in EVENT_TABLE if e.topic0.lower() in ineffective_topics]
        unsubscribed_events = [e.name for e in EVENT_TABLE if e.topic0.lower() not in all_grp_topics]

        event_counts_dict: Dict[str, Any] = {}
        for e in EVENT_TABLE:
            t0 = e.topic0.lower()
            if t0 in effective_topics:
                event_counts_dict[e.name] = int(grp["event_counts"].get(e.name, 0))
            elif t0 in ineffective_topics:
                event_counts_dict[e.name] = "NOT_SUBSCRIBED_EFFECTIVE"
            else:
                event_counts_dict[e.name] = "NOT_SUBSCRIBED"

        swap_events_in_table = [e for e in EVENT_TABLE if "Swap" in e.name]
        grp_effective_swaps = [e.name for e in swap_events_in_table if e.topic0.lower() in effective_topics]
        grp_missing_swaps = [e.name for e in swap_events_in_table if e.topic0.lower() not in effective_topics]
        is_swap_complete = (len(grp_missing_swaps) == 0)

        topic_set_groups[sha] = {
            "topic_set_sha256": sha,
            "subscription_groups": groups,
            "segments": sorted(list(grp["segments"])),
            "start_block": grp_start,
            "end_block": grp_end,
            "block_range": [grp_start, grp_end] if grp_start is not None else [],
            "block_span": grp_span,
            "headers_count": grp["headers_count"],
            "total_logs": grp["total_logs"],
            "subscribed_topics": sorted(list(all_grp_topics)),
            "effective_topics": sorted(list(effective_topics)),
            "ineffective_topics": sorted(list(ineffective_topics)),
            "subscribed_events": subscribed_events,
            "effective_subscribed_events": effective_subscribed_events,
            "ineffective_subscribed_events": ineffective_subscribed_events,
            "unsubscribed_events": unsubscribed_events,
            "event_counts": event_counts_dict,
            "is_swap_complete": is_swap_complete,
            "missing_swap_events": grp_missing_swaps,
            "summary": (
                f"topic_set_sha256={sha[:8]}: block_range=[{grp_start}..{grp_end}] (span={grp_span}); "
                f"effective_events={len(effective_subscribed_events)}/{len(EVENT_TABLE)}; "
                f"ineffective={ineffective_subscribed_events if ineffective_subscribed_events else 'NONE'}; "
                f"unsubscribed={unsubscribed_events if unsubscribed_events else 'NONE'}"
            ),
        }

    manifest_event_sources = {}
    if manifest_data:
        manifest_event_sources = manifest_data.get("event_sources", {})
        if not manifest_event_sources and "event_classification" in manifest_data:
            ev_class = manifest_data["event_classification"]
            for ev_n in ev_class.get("http_events", []):
                manifest_event_sources[ev_n] = "http_whitelist"
            for ev_n in ev_class.get("ws_events", []):
                manifest_event_sources[ev_n] = "ws"

    final_event_sources: Dict[str, str] = {}
    for ev in EVENT_TABLE:
        observed = event_sources_observed.get(ev.name, set())
        if "http_whitelist" in observed or manifest_event_sources.get(ev.name) == "http_whitelist":
            final_event_sources[ev.name] = "http_whitelist"
        else:
            final_event_sources[ev.name] = "ws"

    for grp_sum in topic_set_groups.values():
        grp_sum["event_sources"] = final_event_sources

    # Per-event subscription windows
    per_event_subscription_windows: Dict[str, Any] = {}
    for ev in EVENT_TABLE:
        windows = []
        t0 = ev.topic0.lower()
        ev_source = final_event_sources.get(ev.name, "ws")
        for sha, grp_sum in topic_set_groups.items():
            if t0 in grp_sum["effective_topics"]:
                win_status = "SUBSCRIBED"
                win_count = grp_sum["event_counts"][ev.name]
            elif t0 in grp_sum["ineffective_topics"]:
                win_status = "NOT_SUBSCRIBED_EFFECTIVE"
                win_count = "NOT_SUBSCRIBED_EFFECTIVE"
            else:
                win_status = "NOT_SUBSCRIBED"
                win_count = "NOT_SUBSCRIBED"

            windows.append({
                "topic_set_sha256": sha,
                "start_block": grp_sum["start_block"],
                "end_block": grp_sum["end_block"],
                "block_span": grp_sum["block_span"],
                "status": win_status,
                "count": win_count,
                "source": ev_source,
            })
        per_event_subscription_windows[ev.name] = {
            "signature": ev.signature,
            "topic0": ev.topic0,
            "source": ev_source,
            "windows": windows,
        }

    # 3. Incumbent Behavior Analysis
    cyclic_arb_events: List[Dict[str, Any]] = []
    cyclic_actors: Counter = Counter()
    cyclic_actor_profit_usd: Dict[str, float] = defaultdict(float)

    # Window WBNB midprice if tracked
    wbnb_usd_midprice = (
        round(percentile(wbnb_usd_prices, 50), 4)
        if wbnb_usd_prices
        else None
    )

    has_incomplete_swap_intervals = any(
        not grp.get("is_swap_complete", True) for grp in topic_set_groups.values()
    ) if topic_set_groups else False

    missing_swap_events_set: Set[str] = set()
    for grp in topic_set_groups.values():
        for ev_name in grp.get("missing_swap_events", []):
            missing_swap_events_set.add(ev_name)

    truncated_candidates_count = 0

    for cand in cyclic_raw_candidates:
        tx_hash = cand["tx_hash"]
        tx_sha = cand["tx_sha"]
        legs = cand["legs"]
        is_cyclic = cand["is_cyclic"]

        tx_grp = topic_set_groups.get(tx_sha)
        tx_interval_swap_complete = tx_grp.get("is_swap_complete", True) if tx_grp else True
        tx_missing_swaps = tx_grp.get("missing_swap_events", []) if tx_grp else []

        if is_cyclic:
            first_leg = legs[0]
            last_leg = legs[-1]
            first_token = first_leg["token_in"]
            first_swap = first_leg["swap"]

            invoker = (first_swap.get("sender") or first_swap.get("to") or "unknown").lower()
            role = "sender" if first_swap.get("sender") else "recipient"

            profit_raw = last_leg["amount_out"] - first_leg["amount_in"]

            meta_first = pool_meta.get(first_leg["pool"], {})
            if first_token == meta_first.get("token0", "").lower():
                token_dec = meta_first.get("token0_decimals")
                token_sym = meta_first.get("token0_symbol") or ""
            else:
                token_dec = meta_first.get("token1_decimals")
                token_sym = meta_first.get("token1_symbol") or ""

            if token_dec is None:
                if quote_tokens_map and first_token in quote_tokens_map:
                    token_dec = quote_tokens_map[first_token].get("decimals", 18)
                else:
                    token_dec = 18

            profit_token = profit_raw / (10 ** token_dec)

            profit_usd = None
            pricing_status = "UNPRICED"
            pricing_reason = None

            if not tx_interval_swap_complete:
                pricing_status = "UNPRICED"
                pricing_reason = "事件未采集，闭环可能被截断"
                truncated_candidates_count += 1
                sub_status = "NOT_SUBSCRIBED_OR_EFFECTIVE"
            else:
                sub_status = "SUBSCRIBED"
                if quote_tokens_map is None:
                    pricing_status = "UNPRICED"
                    pricing_reason = "QUOTE_TOKENS_CONFIG_MISSING"
                elif first_token in quote_tokens_map:
                    q_info = quote_tokens_map[first_token]
                    sym_upper = q_info.get("symbol", "").upper()
                    if not token_sym:
                        token_sym = sym_upper

                    if q_info.get("is_anchor_usd"):
                        price_usd = float(q_info.get("price_usd", 1.0) or 1.0)
                        profit_usd = round(profit_token * price_usd, 6)
                        pricing_status = "PRICED"
                    elif sym_upper == "WBNB":
                        if wbnb_usd_midprice is not None and wbnb_usd_midprice > 0:
                            profit_usd = round(profit_token * wbnb_usd_midprice, 6)
                            pricing_status = "PRICED"
                        else:
                            pricing_status = "UNPRICED"
                            pricing_reason = "WINDOW_WBNB_MIDPRICE_UNAVAILABLE"
                    else:
                        pricing_status = "UNPRICED"
                        pricing_reason = f"ANCHOR_NOT_USD_PEGGED_{sym_upper}"
                else:
                    pricing_status = "UNPRICED"
                    pricing_reason = "TOKEN_NOT_IN_QUOTE_CONFIG"

                cyclic_actors[(invoker, role)] += 1
                if profit_usd is not None:
                    cyclic_actor_profit_usd[invoker] += profit_usd

            cyclic_arb_events.append({
                "tx_hash": tx_hash,
                "block_number": first_swap.get("block_number"),
                "swap_count": len(legs),
                "token": first_token,
                "token_symbol": token_sym,
                "profit_raw": profit_raw,
                "profit_token": profit_token,
                "profit_usd": profit_usd,
                "pricing_status": pricing_status,
                "pricing_reason": pricing_reason,
                "gas_accounting": "GROSS_BEFORE_GAS",
                "actor": invoker,
                "actor_role": role,
                "subscription_status": sub_status,
                "truncation_note": "事件未采集，闭环可能被截断" if not tx_interval_swap_complete else None,
                "missing_events": tx_missing_swaps if not tx_interval_swap_complete else [],
                "legs": [
                    {
                        "pool": leg["pool"],
                        "version": leg["version"],
                        "token_in": leg["token_in"],
                        "amount_in": leg["amount_in"],
                        "token_out": leg["token_out"],
                        "amount_out": leg["amount_out"],
                    }
                    for leg in legs
                ],
            })
        else:
            if not tx_interval_swap_complete:
                truncated_candidates_count += 1

    # Calculate frequencies and daily rates per Anti-Falsification Rule 3
    blocks_denominator = block_span if block_span > 0 else 1
    # Approx 28800 blocks per day on BSC (~3s / block)
    daily_factor = 28800.0 / blocks_denominator

    valid_cyclic_events = [ev for ev in cyclic_arb_events if ev.get("subscription_status") == "SUBSCRIBED"]
    n_cyclic = len(valid_cyclic_events)
    n_sandwich = len(sandwich_events)
    n_liq = len(liquidation_events)

    total_truncated = truncated_candidates_count if truncated_candidates_count > 0 else (len(missing_swap_events_set) if has_incomplete_swap_intervals else 0)
    truncated_note = "事件未采集，闭环可能被截断" if (has_incomplete_swap_intervals or total_truncated > 0) else None

    daily_status = "DEGENERATE" if (not coverage_is_sufficient or is_sample_degenerate or aborted_due_to_max_rss) else "VALID"

    cyclic_daily = None if daily_status == "DEGENERATE" else round(n_cyclic * daily_factor, 1)
    sandwich_daily = None if daily_status == "DEGENERATE" else round(n_sandwich * daily_factor, 1)
    liq_daily = None if daily_status == "DEGENERATE" else round(n_liq * daily_factor, 1)

    top_20_cyclic = []
    for (a, r), c in cyclic_actors.most_common(20):
        share = round(c / n_cyclic, 4) if n_cyclic > 0 else 0.0
        p_usd = round(cyclic_actor_profit_usd.get(a, 0.0), 4) if a in cyclic_actor_profit_usd else None
        top_20_cyclic.append({
            "address": a,
            "role": r,
            "count": c,
            "share": share,
            "profit_usd_total": p_usd,
        })

    # Profit distribution by token
    token_profits: Dict[str, List[float]] = defaultdict(list)
    for ev in valid_cyclic_events:
        sym_key = ev.get("token_symbol") or ev.get("token") or "unknown"
        token_profits[sym_key].append(ev.get("profit_token", 0.0))

    profit_distribution_token = {}
    for sym_key, p_list in token_profits.items():
        profit_distribution_token[sym_key] = {
            "count": len(p_list),
            "total_profit": round(sum(p_list), 6),
            "p50": round(percentile(p_list, 50), 6) if p_list else None,
            "p90": round(percentile(p_list, 90), 6) if p_list else None,
            "max": round(max(p_list), 6) if p_list else None,
            "min": round(min(p_list), 6) if p_list else None,
            "mean": round(sum(p_list) / len(p_list), 6) if p_list else None,
        }

    # Profit distribution in USD
    priced_usd_list = [ev["profit_usd"] for ev in valid_cyclic_events if ev.get("profit_usd") is not None]
    unpriced_count = n_cyclic - len(priced_usd_list)

    if priced_usd_list:
        profit_distribution_usd = {
            "status": "PRICED",
            "priced_count": len(priced_usd_list),
            "unpriced_count": unpriced_count,
            "total_profit_usd": round(sum(priced_usd_list), 4),
            "p50_usd": round(percentile(priced_usd_list, 50), 4),
            "p90_usd": round(percentile(priced_usd_list, 90), 4),
            "max_usd": round(max(priced_usd_list), 4),
            "min_usd": round(min(priced_usd_list), 4),
            "mean_usd": round(sum(priced_usd_list) / len(priced_usd_list), 4),
            "truncated_count": total_truncated,
            "truncated_note": truncated_note,
        }
    else:
        if n_cyclic == 0:
            if has_incomplete_swap_intervals:
                reason_msg = "无法折算，原因是无有效闭环套利样本 (n=0)；部分区间事件未采集，闭环可能被截断"
            else:
                reason_msg = "无法折算，原因是无闭环套利样本 (n=0)"
        else:
            reason_msg = "无法折算，原因是锚定代币配置表缺失或同窗口内未观测到主池中间价"

        profit_distribution_usd = {
            "status": "UNPRICED",
            "priced_count": 0,
            "unpriced_count": unpriced_count,
            "total_profit_usd": None,
            "p50_usd": None,
            "p90_usd": None,
            "max_usd": None,
            "min_usd": None,
            "mean_usd": None,
            "reason": reason_msg,
            "truncated_count": total_truncated,
            "truncated_note": truncated_note,
        }
    top_20_sandwich = [
        {"address": a, "role": r, "count": c}
        for (a, r), c in sandwich_actors.most_common(20)
    ]
    top_20_liq = [
        {"address": a, "role": r, "count": c}
        for (a, r), c in liq_actors.most_common(20)
    ]

    # Final overall event counts: mark NOT_SUBSCRIBED or NOT_SUBSCRIBED_EFFECTIVE if unsubscribed across all segments
    final_event_counts_by_topic: Dict[str, Any] = {}
    for e in EVENT_TABLE:
        t0 = e.topic0.lower()
        effective_anywhere = any(
            t0 in grp["effective_topics"] for grp in topic_set_groups.values()
        ) if topic_set_groups else False
        ineffective_anywhere = any(
            t0 in grp["ineffective_topics"] for grp in topic_set_groups.values()
        ) if topic_set_groups else False

        if effective_anywhere:
            final_event_counts_by_topic[e.name] = int(topic_counts.get(e.name, 0))
        elif ineffective_anywhere:
            final_event_counts_by_topic[e.name] = "NOT_SUBSCRIBED_EFFECTIVE"
        else:
            final_event_counts_by_topic[e.name] = "NOT_SUBSCRIBED"

    for k, v in topic_counts.items():
        if k not in final_event_counts_by_topic:
            final_event_counts_by_topic[k] = v

    report = {
        "schema_version": "bsc-forward-analysis/1.0",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "overall_status": overall_status,
        "summary_statement": overall_summary,
        "coverage": {
            "start_block": start_block,
            "end_block": end_block,
            "block_span": block_span,
            "distinct_blocks_observed": len(all_blocks_seen),
            "headers_count": header_count,
            "total_logs": total_logs_read,
            "event_sources": final_event_sources,
            "logs_per_block_distribution": {
                "p50": p50_logs,
                "p90": p90_logs,
                "max": max_logs,
                "min": min_logs,
                "mean": mean_logs,
            },
            "event_counts_by_topic": final_event_counts_by_topic,
            "topic_set_groups": topic_set_groups,
            "topic_set_group_list": list(topic_set_groups.values()),
            "per_event_subscription_windows": per_event_subscription_windows,
            "top_50_active_pools": top_50_pools,
            "chunk_size_segments": effective_chunk_size,
            "carryover_blocks": carryover_blocks,
            "cross_chunk_split_tx_count": len(cross_chunk_split_tx_hashes),
        },
        "topic_set_coverage": topic_set_groups,
        "capture_coverage_status": {
            "status_file_found": capture_status_found,
            "coverage_ratio": coverage_ratio,
            "coverage_evaluation": coverage_eval,
            "daily_rate_status": daily_status,
            "degenerate_reason": (
                "Coverage ratio < 0.95 or sample size below min_blocks threshold"
                if daily_status == "DEGENERATE"
                else None
            ),
        },
        "pool_state_reconstruction": {
            "pools_reconstructed_count": len(active_pool_states),
            "missing_metadata_pools_count": len(missing_meta_pools_seen),
            "missing_metadata_pools_list": [
                {
                    "address": p,
                    "log_count": pool_log_counts.get(p, 0),
                }
                for p in sorted(
                    missing_meta_pools_seen,
                    key=lambda x: (-pool_log_counts.get(x, 0), x),
                )
            ],
        },
        "midprice_dislocation": {
            "evidence_grade": "Q0_MIDPRICE_DISLOCATION",
            "not_an_opportunity": True,
            "total_episodes_observed": len(completed_episodes),
            "duration_blocks_distribution": {
                "p50": percentile(ep_durations, 50) if ep_durations else None,
                "p90": percentile(ep_durations, 90) if ep_durations else None,
                "max": max(ep_durations) if ep_durations else None,
            },
            "peak_bps_distribution": {
                "p50": percentile(ep_peaks, 50) if ep_peaks else None,
                "p90": percentile(ep_peaks, 90) if ep_peaks else None,
                "max": max(ep_peaks) if ep_peaks else None,
            },
            "episodes": completed_episodes[:100],
        },
        "incumbent_behavior": {
            "methodology_limitations": (
                "推断局限说明：仅基于公开事件日志特征推断。闭环套利可能包含聚合器普通路由、用户多跳兑换或重平衡；"
                "三明治候选可能包含偶发的逆向交易或不同用户共用路由合约；Venus清算人地址为日志中liquidator参数，"
                "可能为清算路由合约而非实际EOA。Gas费不可得（无交易回执），所有利润标注为 GROSS_BEFORE_GAS。"
            ),
            "cyclic_arbitrage": {
                "status": daily_status,
                "candidate_count": n_cyclic,
                "mean_per_block": round(n_cyclic / blocks_denominator, 6),
                "daily_count": cyclic_daily,
                "gas_accounting": "GROSS_BEFORE_GAS",
                "gas_note": "Receipts not captured in log-only stream; transaction gas cost is not deducted from gross profit",
                "profit_distribution_token": profit_distribution_token,
                "profit_distribution_usd": profit_distribution_usd,
                "truncated_count": total_truncated,
                "truncated_note": truncated_note,
                "events_uncollected_truncated_count": total_truncated,
                "events_uncollected_truncated_note": truncated_note,
                "subscription_compatibility": {
                    "all_swap_events_subscribed": not has_incomplete_swap_intervals,
                    "truncated_count": total_truncated,
                    "truncated_note": truncated_note,
                    "missing_swap_events": sorted(list(missing_swap_events_set)),
                },
                "top_20_actors": top_20_cyclic,
                "events": cyclic_arb_events[:100],
            },
            "sandwich": {
                "status": daily_status,
                "candidate_count": n_sandwich,
                "mean_per_block": round(n_sandwich / blocks_denominator, 6),
                "daily_count": sandwich_daily,
                "top_20_actors": top_20_sandwich,
            },
            "liquidation": {
                "status": daily_status,
                "event_count": n_liq,
                "mean_per_block": round(n_liq / blocks_denominator, 6),
                "daily_count": liq_daily,
                "top_20_actors": top_20_liq,
            },
        },
    }

    if aborted_due_to_max_rss:
        report["partial_results"] = True
        report["partial_results_marker"] = True
        report["aborted_reason"] = f"Peak RSS {abort_rss_mb:.2f} MB exceeded --max-rss-mb={max_rss_mb:.2f} MB limit"

    return report


def main():
    parser = argparse.ArgumentParser(
        description="BSC Forward Log Offline Analyzer (Zero RPC)."
    )
    parser.add_argument(
        "--data-dir",
        default=str(DEFAULT_DATA_DIR),
        help="Path to data/bsc_forward directory",
    )
    parser.add_argument(
        "--status-file",
        default=str(DEFAULT_STATUS_FILE),
        help="Path to reports/BSC_FORWARD_CAPTURE_STATUS.json",
    )
    parser.add_argument(
        "--pool-meta",
        default=str(DEFAULT_META_FILE),
        help=(
            "Path to pool metadata JSON (default: data/bsc_pool_meta.json, or data/bsc_pool_meta_v2.json if present). "
            "Note: the fuller pool meta is bsc_pool_meta_v2.json (8860 pools) vs the old 3158-pool file; "
            "results differ 6–8x in closed_loop_count due to expanded venue/V3/V4 coverage."
        ),
    )
    parser.add_argument(
        "--quote-tokens",
        default=str(DEFAULT_QUOTE_TOKENS_FILE),
        help="Path to config/bsc_quote_tokens.toml",
    )
    parser.add_argument(
        "--output",
        default=str(DEFAULT_OUTPUT_FILE),
        help="Output report JSON path",
    )
    parser.add_argument(
        "--min-blocks",
        type=int,
        default=DEFAULT_MIN_BLOCKS,
        help="Minimum block span before marking status=DEGENERATE (default: 10000)",
    )
    parser.add_argument(
        "--chunk-size",
        type=int,
        default=DEFAULT_CHUNK_SIZE_SEGMENTS,
        help="Segment files processed per streaming chunk (default: 5)",
    )
    parser.add_argument(
        "--max-rss-mb",
        type=float,
        default=None,
        help="Maximum resident set size in MB; aborts cleanly with partial results if exceeded (default: disabled)",
    )
    parser.add_argument(
        "--carryover-blocks",
        type=int,
        default=DEFAULT_CARRYOVER_BLOCKS,
        help="Blocks a tx's partial swap logs wait for late HTTP-polled legs before settling (default: 2000)",
    )
    parser.add_argument(
        "--include-open",
        action="store_true",
        help="Include unsealed active segments in analysis",
    )
    parser.add_argument(
        "--segments",
        nargs="*",
        help="Explicit segment files to process",
    )

    args = parser.parse_args()

    data_dir = Path(args.data_dir)
    status_file = Path(args.status_file)
    meta_file = Path(args.pool_meta)
    if meta_file == DEFAULT_META_FILE and not meta_file.exists() and DEFAULT_META_FILE_V2.exists():
        meta_file = DEFAULT_META_FILE_V2
    quote_tokens_file = Path(args.quote_tokens) if args.quote_tokens else None
    output_file = Path(args.output)

    segment_files = collect_segment_files(
        data_dir=data_dir,
        explicit_segments=args.segments,
        include_open=args.include_open,
    )
    print(f"[*] Found {len(segment_files)} segment file(s) for analysis.")

    pool_meta = load_pool_meta(meta_file)
    print(f"[*] Loaded pool metadata from {meta_file}: {len(pool_meta)} pool(s)")
    capture_status = load_capture_status(status_file)

    report = analyze_forward_data(
        segment_files=segment_files,
        pool_meta=pool_meta,
        capture_status=capture_status,
        min_blocks=args.min_blocks,
        data_dir=data_dir,
        quote_tokens_file=quote_tokens_file,
        chunk_size=args.chunk_size,
        max_rss_mb=args.max_rss_mb,
        carryover_blocks=args.carryover_blocks,
    )

    output_file.parent.mkdir(parents=True, exist_ok=True)
    with open(output_file, "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2)

    print(f"[+] BSC Forward Analysis Complete. Saved to {output_file}")
    print(f"    - Overall status: {report['overall_status']}")
    print(f"    - Summary: {report['summary_statement']}")


if __name__ == "__main__":
    main()

