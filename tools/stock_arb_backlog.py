#!/usr/bin/env python3
"""
tools/stock_arb_backlog.py: Backlog Quoting Tool for Unquoted Stock Token Arbitrage Episodes

Conforms strictly to COMMON_RULES_CN.md and R14 requirements:
- Rescans processed sealed segments (reusing Phase 1 scan from tools/stock_arb_hourly.py via import).
- Deduplicates and subtracts already quoted episodes (verified_opportunities and hourly products).
- Canonical deduplication key: (open_block, pool_a.lower(), pool_b.lower()) [with pool_a fallback].
- Quotes candidates in descending order of peak_excess_bps within --cu-limit budget (default 80,000, hard cap 150,000).
- Emits records with identical fields to hourly radar (model_family_a/b, market_session, et_trading_day, gas, net_profit).
- When --merge is enabled, creates .bak backup and merges new positive opportunities without overwriting existing records.
- Outputs detailed summary: total backlog, quoted count, net positive count, profit aggregations, remaining unquoted with max excess, coverage-aware status (DEGENERATE when trading days < 3, no extrapolation).
- Anti-fabrication rules: zero hardcoded conclusions, calculations over adjectives, dynamic DEGENERATE detection.
"""

from __future__ import annotations

import argparse
import glob
import json
import os
import shutil
import sys
import time
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools.alchemy_audit_client import AlchemyAuditClient
from tools.block_time_index import (
    BlockTimeIndex,
    load_integrity_and_build_index,
    merge_anchors,
)
from tools.stock_arb_hourly import (
    ANCHORS_FILE,
    CURSOR_FILE,
    HOURLY_DIR,
    INTEGRITY_FILE,
    find_official_and_ignored_runs,
    get_segment_last_block,
    get_segment_meta,
    is_segment_sealed,
    load_canonical_quote_tokens,
    load_cursor,
    quote_candidate_episodes,
    refresh_stock_radar_report,
    scan_sealed_segments,
)
from tools.segment_io import iter_segment_files, normalized_segment_key
from tools.stock_token_radar_engine import (
    OUTPUT_RADAR_REPORT,
    RAW_DIR,
    REGISTRY_FILE,
    STOCK_REGISTRY_FILE,
    TARGET_OVERRIDE_ADDR,
    USDC_ADDR,
    USDG_ADDR,
    WETH_ADDR,
    build_trading_days_summary,
    classify_market_session,
    compute_competition_censoring,
    et_trading_day,
    get_exec_sim_runtime_bytecode,
    get_quoter_runtime_bytecode,
    probe_storage_slot,
)

HARD_CU_CAP = 150000
DEFAULT_CU_LIMIT = 80000


def get_episode_dedup_key(ep: Dict[str, Any]) -> Tuple[int, str, str]:
    """
    Canonical deduplication key for stock token arbitrage episodes:
    (int(open_block), pool_a.lower(), pool_b.lower()).
    Compatible with tools/stock_arb_hourly.py:375 refresh_stock_radar_report.
    """
    return (
        int(ep.get("open_block", 0)),
        str(ep.get("pool_a", "")).lower(),
        str(ep.get("pool_b", "")).lower(),
    )


def load_registries(
    registry_file: Optional[Path] = None,
    stock_registry_file: Optional[Path] = None,
) -> Tuple[Dict[str, Any], Dict[str, Any], Dict[Tuple[str, str], List[str]], Dict[str, Tuple[str, str]], Dict[str, float], Set[str]]:
    """Loads pool registry and stock token registry, resolving monitored pools."""
    reg_p = registry_file if (registry_file and registry_file.exists()) else REGISTRY_FILE
    if not reg_p.exists():
        fallback_slice = ROOT / "tests" / "fixtures" / "real_slices" / "pool_registry_slice.json"
        if fallback_slice.exists():
            reg_p = fallback_slice

    stock_p = stock_registry_file if (stock_registry_file and stock_registry_file.exists()) else STOCK_REGISTRY_FILE

    resolved_pools: Dict[str, Any] = {}
    if reg_p.exists():
        with open(reg_p, "r", encoding="utf-8") as f:
            raw_reg = json.load(f)
            resolved_pools = {
                p.lower(): m for p, m in raw_reg.get("pools", {}).items() if m.get("status") == "RESOLVED"
            }

    stock_tokens: Dict[str, Any] = {}
    if stock_p.exists():
        with open(stock_p, "r", encoding="utf-8") as f:
            stock_tokens = {k.lower(): v for k, v in json.load(f).items()}

    pair_to_pools: Dict[Tuple[str, str], List[str]] = defaultdict(list)
    pool_to_pair: Dict[str, Tuple[str, str]] = {}
    pool_fees: Dict[str, float] = {}

    for p, m in resolved_pools.items():
        t0 = m.get("token0", "").lower()
        t1 = m.get("token1", "").lower()
        pair = (min(t0, t1), max(t0, t1))
        pair_to_pools[pair].append(p)
        pool_to_pair[p] = pair
        fee = m.get("fee", 0)
        is_v4 = m.get("is_v4", False)
        is_v3 = m.get("is_v3", False)
        pool_fees[p] = (fee / 100.0) if (is_v4 or is_v3) else 30.0

    stock_pairs = {
        pair: plist
        for pair, plist in pair_to_pools.items()
        if (pair[0] in stock_tokens or pair[1] in stock_tokens) and len(plist) > 1
    }
    monitored_pools = set(p for plist in stock_pairs.values() for p in plist)

    return resolved_pools, stock_tokens, pair_to_pools, pool_to_pair, pool_fees, monitored_pools


def classify_candidate_skip_reason(
    ep: Dict[str, Any],
    quote_tokens: Optional[List[str]] = None,
) -> Optional[str]:
    """
    Checks whether a candidate episode is eligible for quoting in Phase 2.
    Returns None if quotable, or a string skip reason if not quotable.
    """
    tokens = [str(t).lower() for t in ep.get("tokens", [])]
    if len(tokens) < 2:
        return "INVALID_TOKENS"
    if quote_tokens is None:
        can_tokens = load_canonical_quote_tokens()
        quote_tokens = [
            can_tokens.get("USDG", USDG_ADDR),
            can_tokens.get("USDC", USDC_ADDR),
            can_tokens.get("WETH", WETH_ADDR),
        ]
    norm_quotes = [q.lower() for q in quote_tokens]
    if not any(q in tokens for q in norm_quotes):
        return "UNSUPPORTED_QUOTE_TOKEN"
    if not ep.get("pool_a") or not ep.get("pool_b"):
        return "INVALID_POOLS"
    if int(ep.get("open_block", 0)) <= 0:
        return "INVALID_BLOCK_NUMBER"
    return None


def load_already_quoted_keys(
    radar_report_path: Optional[Path] = None,
    hourly_dir: Optional[Path] = None,
    resume_from_path: Optional[Path] = None,
) -> Tuple[Set[Tuple[int, str, str]], Set[Tuple[int, str]]]:
    """
    Extracts already quoted episode keys from:
    1. radar_report_path (verified_opportunities and quoted_episodes if present)
    2. hourly_dir (hourly product json files if containing quoted items)
    3. resume_from_path (previous backlog output json if provided)
    Returns (quoted_keys_3, quoted_keys_2).
    """
    quoted_keys_3: Set[Tuple[int, str, str]] = set()
    quoted_keys_2: Set[Tuple[int, str]] = set()

    def _collect_from_dict(data: Dict[str, Any], list_keys: Tuple[str, ...]) -> None:
        for list_key in list_keys:
            for item in data.get(list_key, []):
                if isinstance(item, dict):
                    b_num = int(item.get("open_block", 0))
                    pa = str(item.get("pool_a", "")).lower()
                    pb = str(item.get("pool_b", "")).lower()
                    if b_num > 0 and pa:
                        quoted_keys_3.add((b_num, pa, pb))
                        quoted_keys_2.add((b_num, pa))

    radar_p = radar_report_path or OUTPUT_RADAR_REPORT
    if radar_p and Path(radar_p).exists():
        try:
            with open(radar_p, "r", encoding="utf-8") as f:
                rdata = json.load(f)
                _collect_from_dict(
                    rdata,
                    ("verified_opportunities", "quoted_episodes", "quoted_records", "positive_episodes"),
                )
        except Exception as e:
            print(f"[!] Warning reading radar report {radar_p}: {e}")

    h_dir = hourly_dir or HOURLY_DIR
    if h_dir and Path(h_dir).exists():
        for h_file in Path(h_dir).glob("*.json"):
            try:
                with open(h_file, "r", encoding="utf-8") as f:
                    hdata = json.load(f)
                    _collect_from_dict(
                        hdata,
                        ("verified_opportunities", "quoted_episodes", "hourly_quoted", "quoted_records", "positive_episodes"),
                    )
            except Exception as e:
                print(f"[!] Warning reading hourly file {h_file}: {e}")

    if resume_from_path and Path(resume_from_path).exists():
        try:
            with open(resume_from_path, "r", encoding="utf-8") as f:
                rf_data = json.load(f)
                _collect_from_dict(
                    rf_data,
                    ("quoted_episodes", "positive_episodes", "verified_opportunities", "quoted_records"),
                )
        except Exception as e:
            print(f"[!] Warning reading resume_from file {resume_from_path}: {e}")

    return quoted_keys_3, quoted_keys_2


def find_sealed_segments_for_backlog(
    raw_dir: Path,
    cursor_file: Optional[Path] = None,
    block_from: Optional[int] = None,
    block_to: Optional[int] = None,
) -> List[Tuple[int, Path, str, Dict[str, Any]]]:
    """
    Finds sealed segment files to scan:
    - If cursor has processed_segments and files exist under raw_dir, use processed_segments.
    - Otherwise, scans sealed segments matching official runs in raw_dir (or all sealed segments in raw_dir).
    Filters segments by block range if provided.
    """
    sealed_segments: List[Tuple[int, Path, str, Dict[str, Any]]] = []
    c_path = cursor_file or CURSOR_FILE
    cursor_data = load_cursor(c_path) if c_path.exists() else {}
    processed_set: Dict[str, Dict[str, Any]] = cursor_data.get("processed_segments", {})

    found_from_cursor = False
    if processed_set and raw_dir.exists():
        for rel_p, meta in processed_set.items():
            seg_path = raw_dir / rel_p
            if seg_path.exists():
                last_b = get_segment_last_block(seg_path)
                if block_from is not None and last_b < block_from:
                    continue
                sealed_segments.append((last_b, seg_path, rel_p, meta))
                found_from_cursor = True

    if not found_from_cursor and raw_dir.exists():
        official_runs, _ = find_official_and_ignored_runs(raw_dir)
        if official_runs:
            for r_name in official_runs:
                run_dir = raw_dir / r_name
                manifest_map: Dict[str, Any] = {}
                manifest_file = run_dir / "MANIFEST.json"
                if manifest_file.exists():
                    try:
                        with open(manifest_file, "r", encoding="utf-8") as mf:
                            entries = json.load(mf)
                            for item in entries:
                                fn = item.get("file_name") or (item.get("segment_id", "") + ".jsonl")
                                manifest_map[normalized_segment_key(fn)] = item
                    except Exception:
                        pass
                for seg in iter_segment_files(run_dir):
                    if is_segment_sealed(seg, run_dir):
                        last_b = get_segment_last_block(seg)
                        if block_from is not None and last_b < block_from:
                            continue
                        rel_p = normalized_segment_key(str(seg.relative_to(raw_dir)))
                        meta = get_segment_meta(seg, manifest_map.get(normalized_segment_key(seg.name)))
                        sealed_segments.append((last_b, seg, rel_p, meta))
        else:
            for seg in iter_segment_files(raw_dir):
                last_b = get_segment_last_block(seg)
                if block_from is not None and last_b < block_from:
                    continue
                rel_p = normalized_segment_key(str(seg.relative_to(raw_dir)))
                meta = get_segment_meta(seg)
                sealed_segments.append((last_b, seg, rel_p, meta))

    sealed_segments.sort(key=lambda x: (x[0], x[2]))
    return sealed_segments


def run_stock_arb_backlog(
    raw_dir: Path,
    out_file: Path,
    block_from: Optional[int] = None,
    block_to: Optional[int] = None,
    cu_limit: int = DEFAULT_CU_LIMIT,
    merge: bool = False,
    resume_from: Optional[Path | str] = None,
    radar_report_file: Optional[Path] = None,
    hourly_dir: Optional[Path] = None,
    cursor_file: Optional[Path] = None,
    registry_file: Optional[Path] = None,
    stock_registry_file: Optional[Path] = None,
    anchors_file: Optional[Path] = None,
    integrity_file: Optional[Path] = None,
    client: Optional[Any] = None,
    block_time_index: Optional[BlockTimeIndex] = None,
) -> Dict[str, Any]:
    """
    Main backlog execution engine:
    1. Rescans sealed segments (0 CU Phase 1).
    2. Subtracts already-quoted set (from radar report, hourly runs, and resume_from) to obtain backlog candidate set.
    3. Separates candidates into quotable vs skipped_not_attempted (non-USDG pairs, invalid tokens/pools).
    4. Quotes candidates in strict descending order of peak_excess_bps within cu_limit.
    5. Records identical fields to hourly radar.
    6. Summarizes metrics and evaluates coverage-aware status.
    7. When merge=True, writes .bak backup and merges positive ops without overwriting.
    """
    if cu_limit > HARD_CU_CAP:
        raise ValueError(f"cu_limit {cu_limit} exceeds hard cap of {HARD_CU_CAP}")

    os.environ["ATS_LANE_CU_CAP"] = str(min(cu_limit, HARD_CU_CAP))

    # 1. Load registries
    resolved_pools, stock_tokens, pair_to_pools, pool_to_pair, pool_fees, monitored_pools = load_registries(
        registry_file=registry_file,
        stock_registry_file=stock_registry_file,
    )

    # 2. Build block time index
    radar_rep_p = radar_report_file or OUTPUT_RADAR_REPORT
    anc_p = anchors_file if (anchors_file and Path(anchors_file).exists()) else ANCHORS_FILE
    int_p = integrity_file if (integrity_file and Path(integrity_file).exists()) else INTEGRITY_FILE

    # Load radar report data if available to extract anchors when anchors_file is missing
    radar_data = None
    if radar_rep_p and Path(radar_rep_p).exists():
        try:
            with open(radar_rep_p, "r", encoding="utf-8") as rf:
                radar_data = json.load(rf)
        except Exception as e:
            print(f"[!] Warning reading radar report {radar_rep_p}: {e}")
            radar_data = None

    resume_anchors: List[Tuple[int, int]] = []
    if resume_from and Path(resume_from).exists():
        try:
            with open(resume_from, "r", encoding="utf-8") as rf:
                rf_data = json.load(rf)
                for item in rf_data.get("quoted_episodes", []):
                    if isinstance(item, dict):
                        ob = item.get("open_block")
                        ts = item.get("block_timestamp")
                        if ob and ts and int(ob) > 0 and int(ts) > 0:
                            resume_anchors.append((int(ob), int(ts)))
        except Exception:
            pass

    if block_time_index is not None:
        block_time_idx = block_time_index
        integrity_data = None
    else:
        block_time_idx, integrity_data = load_integrity_and_build_index(
            report_data_or_ops=radar_data if radar_data is not None else [],
            integrity_path=int_p if (int_p and Path(int_p).exists()) else False,
            anchors_path=anc_p if (anc_p and Path(anc_p).exists()) else None,
        )
        if resume_anchors:
            if block_time_idx is not None:
                all_anchors = merge_anchors(block_time_idx.sorted_anchors, resume_anchors)
                block_time_idx = BlockTimeIndex(all_anchors)
            else:
                block_time_idx = BlockTimeIndex(resume_anchors)

    # 3. Find sealed segments to scan
    segments_to_scan = find_sealed_segments_for_backlog(
        raw_dir=raw_dir,
        cursor_file=cursor_file,
        block_from=block_from,
        block_to=block_to,
    )
    print(f"[*] Found {len(segments_to_scan)} sealed segments to scan for backlog.")

    # 4. Phase 1: 0 CU Scan
    all_raw, sorted_candidates, _, max_block_seen = scan_sealed_segments(
        sealed_segments=segments_to_scan,
        monitored_pools=monitored_pools,
        pool_to_pair=pool_to_pair,
        pair_to_pools=pair_to_pools,
        pool_fees=pool_fees,
        stock_tokens=stock_tokens,
        resolved_pools=resolved_pools,
        initial_max_block=0,
        block_hash_cache={},
        block_time_index=block_time_idx,
    )

    # Filter by block range if provided
    if block_from is not None or block_to is not None:
        filtered_candidates = []
        for c in sorted_candidates:
            b_num = c.get("open_block", 0)
            if block_from is not None and b_num < block_from:
                continue
            if block_to is not None and b_num > block_to:
                continue
            filtered_candidates.append(c)
    else:
        filtered_candidates = sorted_candidates

    # 5. Subtract already quoted set (including from previous resume_from run)
    quoted_keys_3, quoted_keys_2 = load_already_quoted_keys(
        radar_report_path=radar_rep_p,
        hourly_dir=hourly_dir or HOURLY_DIR,
        resume_from_path=Path(resume_from) if resume_from else None,
    )
    print(f"[*] Loaded {len(quoted_keys_3)} already-quoted keys from radar report, hourly runs, and resume_from.")

    backlog_candidates: List[Dict[str, Any]] = []
    for ep in filtered_candidates:
        k3 = get_episode_dedup_key(ep)
        k2 = (int(ep.get("open_block", 0)), str(ep.get("pool_a", "")).lower())
        if k3 in quoted_keys_3 or k2 in quoted_keys_2:
            continue
        backlog_candidates.append(ep)

    total_backlog_count = len(backlog_candidates)
    print(f"[✓] Backlog calculation: {len(filtered_candidates)} scanned candidates − {len(filtered_candidates) - total_backlog_count} already quoted = {total_backlog_count} backlog episodes.")

    # 6. Separate candidates into quotable vs skipped_not_attempted
    canonical_tokens = load_canonical_quote_tokens()
    c_usdg = canonical_tokens.get("USDG", USDG_ADDR)
    c_usdc = canonical_tokens.get("USDC", USDC_ADDR)
    c_weth = canonical_tokens.get("WETH", WETH_ADDR)
    active_quote_tokens = [c_usdg, c_usdc, c_weth]

    quotable_candidates: List[Dict[str, Any]] = []
    skipped_candidates: List[Dict[str, Any]] = []
    for ep in backlog_candidates:
        skip_reason = classify_candidate_skip_reason(ep, quote_tokens=active_quote_tokens)
        if skip_reason is None:
            quotable_candidates.append(ep)
        else:
            ep_skipped = dict(ep)
            ep_skipped["skipped_reason"] = skip_reason
            # Identify unsupported quote token if skipped due to quote token
            if skip_reason == "UNSUPPORTED_QUOTE_TOKEN":
                toks = [str(t).lower() for t in ep_skipped.get("tokens", [])]
                unsupported_tok = None
                for t in toks:
                    if t not in stock_tokens:
                        unsupported_tok = t
                        break
                if not unsupported_tok and toks:
                    unsupported_tok = toks[0]
                unsupported_tok = unsupported_tok or "UNKNOWN"
                ep_skipped["unsupported_quote_token"] = unsupported_tok
            # Resolve session/date for skipped candidates using block_time_idx if available
            sess = ep_skipped.get("market_session")
            if (sess is None or sess == "UNKNOWN") and block_time_idx is not None:
                b_num = ep_skipped.get("open_block")
                if b_num is not None:
                    interp = block_time_idx.block_to_ts(b_num)
                    if interp is not None:
                        b_ts_val = int(round(interp))
                        ep_skipped["market_session"] = classify_market_session(b_ts_val)
                        ep_skipped["open_date"] = et_trading_day(b_ts_val)
                        ep_skipped["block_timestamp"] = b_ts_val
                        ep_skipped["unknown_reason"] = None
            skipped_candidates.append(ep_skipped)

    # Sort strictly descending by peak_excess_bps to guarantee global descending quoting order
    quotable_candidates.sort(key=lambda x: x.get("peak_excess_bps", 0.0), reverse=True)
    skipped_candidates.sort(key=lambda x: x.get("peak_excess_bps", 0.0), reverse=True)
    skipped_reasons_counter = Counter(ep.get("skipped_reason", "UNKNOWN") for ep in skipped_candidates)

    unsupported_tokens_counter = Counter(
        ep.get("unsupported_quote_token", "UNKNOWN")
        for ep in skipped_candidates
        if ep.get("skipped_reason") == "UNSUPPORTED_QUOTE_TOKEN"
    )
    top10_unsupported_quote_tokens = [
        {"address": addr, "episode_count": count}
        for addr, count in unsupported_tokens_counter.most_common(10)
    ]

    print(
        f"[*] Candidate partitioning: {len(quotable_candidates)} quotable candidates (strictly descending excess), "
        f"{len(skipped_candidates)} skipped not attempted (reasons: {dict(skipped_reasons_counter)})."
    )

    # 7. Phase 2: Precision Quoting
    if client is None:
        client = AlchemyAuditClient()

    block_hash_cache: Dict[int, Tuple[str, int, int]] = {}
    price_cache: Dict[str, float] = {}

    if quotable_candidates:
        quoter_bytecode = get_quoter_runtime_bytecode()
        quoter_state_override = {TARGET_OVERRIDE_ADDR: {"code": quoter_bytecode}}
        exec_bytecode = get_exec_sim_runtime_bytecode()

        hourly_quoted, hourly_positive, unquoted_episodes, unquoted_summary = quote_candidate_episodes(
            candidates=quotable_candidates,
            client=client,
            cu_limit=cu_limit,
            block_hash_cache=block_hash_cache,
            price_cache=price_cache,
            quoter_state_override=quoter_state_override,
            exec_bytecode=exec_bytecode,
            block_time_index=block_time_idx,
            quote_tokens=active_quote_tokens,
        )
    else:
        hourly_quoted = []
        hourly_positive = []
        unquoted_episodes = []
        unquoted_summary = {
            "unquoted_count": 0,
            "max_peak_excess_bps": None,
            "session_counts": {
                "PRE_MARKET": 0,
                "REGULAR": 0,
                "AFTER_HOURS": 0,
                "OVERNIGHT": 0,
                "WEEKEND": 0,
                "UNKNOWN": 0,
            },
            "unknown_reasons": {},
            "unknown_reason": {},
        }

    # Harmonize episode fields with hourly radar schema
    for ep in hourly_quoted:
        if "et_trading_day" not in ep:
            ep["et_trading_day"] = ep.get("open_date")
        if "gas" not in ep:
            ep["gas"] = ep.get("gas_cost_usdg")
        if "net_profit" not in ep:
            ep["net_profit"] = ep.get("sim_net_profit_usdg", ep.get("net_profit_usdg"))

    for ep in hourly_positive:
        if "et_trading_day" not in ep:
            ep["et_trading_day"] = ep.get("open_date")
        if "gas" not in ep:
            ep["gas"] = ep.get("gas_cost_usdg")
        if "net_profit" not in ep:
            ep["net_profit"] = ep.get("sim_net_profit_usdg", ep.get("net_profit_usdg"))

    for ep in unquoted_episodes:
        if "et_trading_day" not in ep:
            ep["et_trading_day"] = ep.get("open_date")
        if "gas" not in ep:
            ep["gas"] = ep.get("gas_cost_usdg")
        if "net_profit" not in ep:
            ep["net_profit"] = ep.get("sim_net_profit_usdg", ep.get("net_profit_usdg"))

    # 8. Aggregations by trading day and session
    by_trading_day: Dict[str, float] = defaultdict(float)
    by_market_session: Dict[str, float] = defaultdict(float)
    by_day_and_session: Dict[str, Dict[str, float]] = defaultdict(lambda: defaultdict(float))
    total_pos_profit = 0.0

    for ep in hourly_positive:
        p_val = float(ep.get("sim_net_profit_usdg", ep.get("net_profit_usdg", ep.get("net_profit", 0.0))))
        d_val = ep.get("et_trading_day") or ep.get("open_date") or "UNKNOWN_DAY"
        s_val = ep.get("market_session") or "UNKNOWN"
        by_trading_day[d_val] += p_val
        by_market_session[s_val] += p_val
        by_day_and_session[d_val][s_val] += p_val
        total_pos_profit += p_val

    rounded_by_day = {k: round(v, 4) for k, v in sorted(by_trading_day.items())}
    rounded_by_session = {k: round(v, 4) for k, v in sorted(by_market_session.items())}
    rounded_by_day_and_session = {
        d: {s: round(v, 4) for s, v in sorted(s_map.items())}
        for d, s_map in sorted(by_day_and_session.items())
    }
    total_pos_profit = round(total_pos_profit, 4)

    # 9. Trading day summary & coverage-aware status
    comp_censoring = compute_competition_censoring(hourly_positive, integrity=integrity_data)
    summary_pack = build_trading_days_summary(
        exec_sim_records=hourly_positive,
        dedup_positive_episodes_count=len(hourly_positive),
        max_block_seen=max_block_seen,
        competition_override=None,
        competition_censoring=comp_censoring,
        integrity=integrity_data,
        index=block_time_idx,
    )
    t_summary = summary_pack.get("trading_day_summary", {})
    coverage_status = t_summary.get("status", "DEGENERATE")
    obs_days_count = t_summary.get("observed_trading_days_count", len(by_trading_day))

    # Quoted by model family
    quoted_by_model_family = Counter()
    for ep in hourly_quoted:
        m_a = ep.get("model_family_a")
        m_b = ep.get("model_family_b")
        if m_a is None or m_b is None:
            quoted_by_model_family["MISSING_LEGACY"] += 1
        else:
            quoted_by_model_family[f"{m_a}|{m_b}"] += 1

    # Dynamic conclusion string without hardcoded adjectives
    cu_used = getattr(client, "lane_cu_consumed", 0)
    if obs_days_count < 3:
        dyn_conclusion = (
            f"美东有效交易日 {obs_days_count} 日（不足 3 日门槛），"
            f"整体状态判定为 DEGENERATE，不做日化外推。"
            f"已补报价 {len(hourly_quoted)} 笔，净正 {len(hourly_positive)} 笔，"
            f"净利润合计 {total_pos_profit} USDG。"
        )
    else:
        dyn_conclusion = (
            f"美东有效交易日共 {obs_days_count} 日（达到 3 日门槛），"
            f"整体状态判定为 {coverage_status}。"
            f"已补报价 {len(hourly_quoted)} 笔，净正 {len(hourly_positive)} 笔，"
            f"净利润合计 {total_pos_profit} USDG。"
        )

    cu_cnt = unquoted_summary.get("cu_truncated_count", len(unquoted_episodes))
    cu_max = unquoted_summary.get("cu_truncated_max_peak_excess_bps", unquoted_summary.get("max_peak_excess_bps"))
    skip_unsupported_cnt = skipped_reasons_counter.get("UNSUPPORTED_QUOTE_TOKEN", 0)
    skip_unsupported_eps = [
        e.get("peak_excess_bps", 0.0)
        for e in skipped_candidates
        if e.get("skipped_reason") == "UNSUPPORTED_QUOTE_TOKEN"
    ]
    skip_unsupported_max = round(max(skip_unsupported_eps), 2) if skip_unsupported_eps else None

    if unquoted_episodes:
        dyn_conclusion += (
            f" CU 截断触发：预算消耗 {cu_used} / {cu_limit} CU，"
            f"因 CU 截断未报价 {cu_cnt} 笔，未报价最大超额 {cu_max} bps。"
        )
    if skipped_candidates:
        dyn_conclusion += (
            f" 另有 {len(skipped_candidates)} 笔候选因非预算原因跳过（原因分布：{dict(skipped_reasons_counter)}），"
            f"其中不支持报价币 {skip_unsupported_cnt} 笔，最大超额 {skip_unsupported_max} bps。"
        )

    # 10. Assemble report payload
    report_payload = {
        "schema_version": "ats-stock-arb-backlog/1.0",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "parameters": {
            "raw_dir": str(raw_dir),
            "block_from": block_from,
            "block_to": block_to,
            "cu_limit": cu_limit,
            "merge": merge,
            "resume_from": str(resume_from) if resume_from else None,
        },
        "summary": {
            "total_backlog_episodes": total_backlog_count,
            "quotable_candidates_count": len(quotable_candidates),
            "quoted_count": len(hourly_quoted),
            "net_positive_count": len(hourly_positive),
            "unquoted_count": unquoted_summary.get("unquoted_count", len(unquoted_episodes)),
            "unquoted_max_peak_excess_bps": unquoted_summary.get("max_peak_excess_bps"),
            "cu_truncated_count": cu_cnt,
            "cu_truncated_max_peak_excess_bps": cu_max,
            "skipped_not_attempted_count": len(skipped_candidates),
            "skipped_not_attempted_reasons": dict(skipped_reasons_counter),
            "skipped_unsupported_quote_token_count": skip_unsupported_cnt,
            "skipped_unsupported_quote_token_max_peak_excess_bps": skip_unsupported_max,
            "unsupported_quote_tokens_top10": top10_unsupported_quote_tokens,
            "total_positive_profit_usdg": total_pos_profit,
            "cu_consumed": cu_used,
            "cu_limit": cu_limit,
            "trading_day_summary_status": coverage_status,
            "observed_trading_days_count": obs_days_count,
            "conclusion": dyn_conclusion,
        },
        "net_profit_aggregations": {
            "by_trading_day": rounded_by_day,
            "by_market_session": rounded_by_session,
            "by_day_and_session": rounded_by_day_and_session,
        },
        "trading_day_summary": t_summary,
        "session_breakdown": summary_pack.get("session_breakdown", {}),
        "quoted_by_model_family": dict(quoted_by_model_family),
        "unquoted_summary": unquoted_summary,
        "skipped_not_attempted": {
            "count": len(skipped_candidates),
            "reasons": dict(skipped_reasons_counter),
            "episodes": skipped_candidates,
        },
        "unsupported_quote_tokens_top10": top10_unsupported_quote_tokens,
        "quoted_episodes": hourly_quoted,
        "positive_episodes": hourly_positive,
        "unquoted_episodes": unquoted_episodes,
    }

    # 11. Write to --out
    out_p = Path(out_file)
    out_p.parent.mkdir(parents=True, exist_ok=True)
    temp_out = out_p.with_suffix(".tmp")
    with open(temp_out, "w", encoding="utf-8") as f:
        json.dump(report_payload, f, indent=2)
    temp_out.replace(out_p)
    print(f"[✓] Wrote backlog output to {out_p}")

    # 12. Handle --merge
    if merge and radar_rep_p:
        radar_p = Path(radar_rep_p)
        if radar_p.exists():
            # Backup original file
            bak_p = Path(str(radar_p) + ".bak")
            shutil.copy2(radar_p, bak_p)
            print(f"[✓] Created backup: {bak_p}")

            with open(radar_p, "r", encoding="utf-8") as rf:
                existing_radar_data = json.load(rf)
            existing_ops = existing_radar_data.get("verified_opportunities", [])
            existing_keys = {get_episode_dedup_key(e) for e in existing_ops}

            # Filter out any opportunities that match existing records
            new_ops_to_merge = [
                ep for ep in hourly_positive
                if get_episode_dedup_key(ep) not in existing_keys
            ]
            print(f"[*] Merging {len(new_ops_to_merge)} new opportunities into {radar_p} (skipped {len(hourly_positive) - len(new_ops_to_merge)} duplicate records).")

            refresh_stock_radar_report(
                radar_report_path=radar_p,
                new_verified_episodes=new_ops_to_merge,
                max_block_seen=max_block_seen,
                additional_cu=cu_used,
                hourly_unquoted_summary=unquoted_summary,
                integrity_path=integrity_file,
                anchors_path=anchors_file,
            )
            print(f"[✓] Successfully merged into {radar_p}")
        else:
            print(f"[!] Radar report {radar_p} does not exist; skipping merge.")

    # 13. Console summary printout
    print("\n" + "=" * 72)
    print("  STOCK TOKEN ARBITRAGE BACKLOG RUN SUMMARY:")
    print(f"  - 积压总数 (Total Backlog Episodes): {total_backlog_count}")
    print(f"  - 可报价候选数 (Quotable Backlog Episodes): {len(quotable_candidates)}")
    print(f"  - 已补报价数 (Quoted Count): {len(hourly_quoted)}")
    print(f"  - 净正数 (Net Positive Count): {len(hourly_positive)}")
    print(f"  - 净正合计 (Total Net Profit USDG): {total_pos_profit}")
    print(f"  - 按交易日净正合计: {rounded_by_day}")
    print(f"  - 按时段净正合计: {rounded_by_session}")
    print(f"  - 因 CU 截断未报价数 (CU Truncated Unquoted): {cu_cnt}")
    print(f"  - CU 截断未报价最大超额 (CU Truncated Max Excess Bps): {cu_max}")
    print(f"  - 不支持报价币跳过数 (Unsupported Quote Token Skipped): {skip_unsupported_cnt}")
    print(f"  - 不支持报价币最大超额 (Unsupported Quote Token Max Excess Bps): {skip_unsupported_max}")
    print(f"  - 前 10 个不支持报价币代币 (Top 10 Unsupported Quote Tokens): {top10_unsupported_quote_tokens}")
    print(f"  - 非预算原因跳过数 (Skipped Not Attempted): {len(skipped_candidates)} (原因: {dict(skipped_reasons_counter)})")
    print(f"  - 覆盖感知状态 (Trading Day Status): {coverage_status} (有效日: {obs_days_count}, 门槛: 3)")
    print(f"  - CU 消耗: {cu_used} / {cu_limit}")
    print(f"  - 结论: {dyn_conclusion}")
    print("=" * 72 + "\n")

    return report_payload


def main():
    parser = argparse.ArgumentParser(
        description="Backlog Quoting Tool for Unquoted Stock Token Arbitrage Episodes"
    )
    parser.add_argument(
        "--raw-dir",
        type=str,
        default=str(RAW_DIR),
        help=f"Directory containing raw segment runs (default: {RAW_DIR})",
    )
    parser.add_argument(
        "--block-from",
        type=int,
        default=None,
        help="Optional minimum block number filter (inclusive)",
    )
    parser.add_argument(
        "--block-to",
        type=int,
        default=None,
        help="Optional maximum block number filter (inclusive)",
    )
    parser.add_argument(
        "--cu-limit",
        type=int,
        default=DEFAULT_CU_LIMIT,
        help=f"CU budget limit for quoting (default: {DEFAULT_CU_LIMIT}, hard cap: {HARD_CU_CAP})",
    )
    parser.add_argument(
        "--out",
        type=str,
        required=True,
        help="Output report JSON file path (required)",
    )
    parser.add_argument(
        "--merge",
        action="store_true",
        default=False,
        help="Merge new positive opportunities into STOCK_TOKEN_ARB_RADAR.json after writing .bak backup",
    )
    parser.add_argument(
        "--resume-from",
        type=str,
        default=None,
        help="Path to previous backlog output JSON to resume from (skips already-quoted episodes)",
    )
    parser.add_argument(
        "--radar-report",
        type=str,
        default=str(OUTPUT_RADAR_REPORT),
        help=f"Path to STOCK_TOKEN_ARB_RADAR.json (default: {OUTPUT_RADAR_REPORT})",
    )
    parser.add_argument(
        "--hourly-dir",
        type=str,
        default=str(HOURLY_DIR),
        help=f"Path to hourly reports directory (default: {HOURLY_DIR})",
    )
    parser.add_argument(
        "--cursor",
        type=str,
        default=str(CURSOR_FILE),
        help=f"Path to cursor file (default: {CURSOR_FILE})",
    )
    parser.add_argument(
        "--registry",
        type=str,
        default=str(REGISTRY_FILE),
        help=f"Path to pool_registry.json (default: {REGISTRY_FILE})",
    )
    parser.add_argument(
        "--stock-registry",
        type=str,
        default=str(STOCK_REGISTRY_FILE),
        help=f"Path to stock_tokens_detail.json (default: {STOCK_REGISTRY_FILE})",
    )
    parser.add_argument(
        "--anchors",
        type=str,
        default=str(ANCHORS_FILE),
        help=f"Path to block_time_anchors.json (default: {ANCHORS_FILE})",
    )
    parser.add_argument(
        "--integrity",
        type=str,
        default=str(INTEGRITY_FILE),
        help=f"Path to CAPTURE_INTEGRITY.json (default: {INTEGRITY_FILE})",
    )

    args = parser.parse_args()

    if args.cu_limit > HARD_CU_CAP:
        parser.error(f"--cu-limit cannot exceed hard cap of {HARD_CU_CAP} (received {args.cu_limit})")

    run_stock_arb_backlog(
        raw_dir=Path(args.raw_dir),
        out_file=Path(args.out),
        block_from=args.block_from,
        block_to=args.block_to,
        cu_limit=args.cu_limit,
        merge=args.merge,
        resume_from=Path(args.resume_from) if args.resume_from else None,
        radar_report_file=Path(args.radar_report) if args.radar_report else None,
        hourly_dir=Path(args.hourly_dir) if args.hourly_dir else None,
        cursor_file=Path(args.cursor) if args.cursor else None,
        registry_file=Path(args.registry) if args.registry else None,
        stock_registry_file=Path(args.stock_registry) if args.stock_registry else None,
        anchors_file=Path(args.anchors) if args.anchors else None,
        integrity_file=Path(args.integrity) if args.integrity else None,
    )


if __name__ == "__main__":
    main()
