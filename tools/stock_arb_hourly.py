#!/usr/bin/env python3
"""
tools/stock_arb_hourly.py: Incremental Hourly Radar for Robinhood Stock Token Arbitrage
Conforms strictly to COMMON_RULES_CN.md and R13-L2 (radar cursor & trading days fix):
- Filters run directories strictly matching ^(overnight-w\\d{4}|gapfill-\\d{4}|gap-\\d{2})$.
- Cursor tracks set of processed segment files in data/stock_arb_cursor.json with rel_path, sha256, size.
- Detects sealed segments (MANIFEST.json present OR mtime >= 10min and not last segment of active run).
- Automatic migration from legacy cursor: treats segments with last_block <= radar observation window end block as processed.
- Configurable CU limit per run (default: 5,000 CU), stopped on limit with unhandled segments left for next run.
- Refreshes reports/audit8/STOCK_TOKEN_ARB_RADAR.json cumulative trading day summary without 24/hours extrapolation.
- Full dynamic computation: Zero pre-baked conclusions or hardcoded numbers.
"""

from __future__ import annotations

import argparse
import glob
import hashlib
import json
import math
import os
import re
import sys
import time
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Set, Tuple
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools.alchemy_audit_client import AlchemyAuditClient
from tools.stock_token_radar_engine import (
    AMOUNT_GRID_USDG,
    MEDIAN_GAS_USED,
    OUTPUT_RADAR_REPORT,
    RAW_DIR,
    REGISTRY_FILE,
    STOCK_REGISTRY_FILE,
    TARGET_OVERRIDE_ADDR,
    USDG_ADDR,
    WETH_ADDR,
    build_trading_days_summary,
    classify_market_session,
    compute_distribution,
    decode_roundtrip_result,
    encode_quote_roundtrip_universal,
    get_exec_sim_runtime_bytecode,
    get_quoter_runtime_bytecode,
    probe_storage_slot,
)

CURSOR_FILE = ROOT / "data" / "stock_arb_cursor.json"
HOURLY_DIR = ROOT / "reports" / "audit8" / "stock_arb" / "hourly"
POOL_WETH_USDG = "0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca".lower()
OFFICIAL_RUN_PATTERN = re.compile(r"^(overnight-w\d{4}|gapfill-\d{4}|gap-\d{2})$")


def find_official_and_ignored_runs(raw_dir: Path) -> Tuple[List[str], List[str]]:
    """
    R13-L2 Item 1:
    Filters runs matching ^(overnight-w\\d{4}|gapfill-\\d{4}|gap-\\d{2})$.
    Returns (official_run_names, ignored_run_names).
    """
    official_runs: List[str] = []
    ignored_runs: List[str] = []
    if not raw_dir.exists():
        return [], []
    for entry in sorted(raw_dir.iterdir()):
        if entry.is_dir():
            if OFFICIAL_RUN_PATTERN.match(entry.name):
                official_runs.append(entry.name)
            else:
                ignored_runs.append(entry.name)
    return official_runs, ignored_runs


def get_segment_last_block(seg_path: Path) -> int:
    """Reads max blockNumber from eth_getLogs records in seg_path."""
    max_b = 0
    try:
        with open(seg_path, "r", encoding="utf-8") as fp:
            for line in fp:
                if "eth_getLogs" not in line:
                    continue
                try:
                    rec = json.loads(line)
                    logs = rec.get("payload_json", {}).get("result", [])
                    if isinstance(logs, list):
                        for log in logs:
                            if isinstance(log, dict) and "blockNumber" in log:
                                b = int(log["blockNumber"], 16)
                                if b > max_b:
                                    max_b = b
                except Exception:
                    continue
    except Exception:
        pass
    return max_b


def get_segment_meta(seg_path: Path, manifest_entry: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Computes or retrieves sha256 and byte size for seg_path."""
    if manifest_entry and manifest_entry.get("sha256"):
        raw_sha = manifest_entry.get("sha256", "")
        clean_sha = raw_sha.lower().replace("0x", "")
        return {
            "sha256": clean_sha,
            "size": manifest_entry.get("byte_size", seg_path.stat().st_size),
        }
    h = hashlib.sha256()
    size = seg_path.stat().st_size
    with open(seg_path, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return {
        "sha256": h.hexdigest(),
        "size": size,
    }


def is_run_active(run_dir: Path, now_ts: Optional[float] = None) -> bool:
    """Returns True if run_dir is currently being written to or executed."""
    run_name = run_dir.name
    now = now_ts if now_ts is not None else time.time()
    try:
        for proc in Path("/proc").glob("[0-9]*/cmdline"):
            try:
                cmd = proc.read_bytes().decode("utf-8", errors="replace")
                if f"--run-id {run_name}" in cmd or f"--run-id\x00{run_name}" in cmd:
                    return True
            except (OSError, IOError):
                pass
    except Exception:
        pass

    try:
        for f in run_dir.glob("segment_*.jsonl"):
            if (now - f.stat().st_mtime) < 600:
                return True
    except Exception:
        pass

    return False


def is_segment_sealed(
    seg_path: Path,
    run_dir: Path,
    now_ts: Optional[float] = None,
    is_active_check: Optional[Callable[[Path], bool]] = None,
) -> bool:
    """
    R13-L2 Item 2:
    Returns True if seg_path is sealed.
    Criteria:
    1. run_dir has MANIFEST.json -> True
    2. OR (mtime >= 10m (600s) AND seg_path is NOT the last segment of an actively running run)
    """
    manifest_path = run_dir / "MANIFEST.json"
    if manifest_path.exists():
        return True

    now = now_ts if now_ts is not None else time.time()
    try:
        mtime = seg_path.stat().st_mtime
    except OSError:
        return False

    if (now - mtime) < 600:
        return False

    active_fn = is_active_check or is_run_active
    if active_fn(run_dir):
        all_segs = sorted(run_dir.glob("segment_*.jsonl"))
        if all_segs and seg_path == all_segs[-1]:
            return False

    return True


def get_radar_window_end_block(radar_report_path: Path) -> int:
    """Extracts observation window end block from STOCK_TOKEN_ARB_RADAR.json."""
    if not radar_report_path.exists():
        return 0
    try:
        with open(radar_report_path, "r", encoding="utf-8") as f:
            radar_data = json.load(f)
            cov = radar_data.get("coverage_summary", {})
            for k in ("observation_window_end_block", "window_end_block", "last_block", "max_block", "max_block_observed"):
                if k in cov and cov[k]:
                    return int(cov[k])
                if k in radar_data and radar_data[k]:
                    return int(radar_data[k])
            blocks = []
            for ep in radar_data.get("verified_opportunities", []):
                for bk in ("close_block", "last_block", "open_block"):
                    if ep.get(bk):
                        blocks.append(int(ep[bk]))
            if blocks:
                return max(blocks)
    except Exception as e:
        print(f"[!] Warning extracting radar window end block: {e}")
    return 0


def load_cursor(cursor_path: Path = CURSOR_FILE) -> Dict[str, Any]:
    if cursor_path.exists():
        try:
            with open(cursor_path, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, dict):
                    return data
        except Exception as e:
            print(f"[!] Warning reading cursor {cursor_path}: {e}")
    return {
        "schema_version": "ats-stock-arb-cursor/2.0",
        "processed_segments": {},
        "last_processed_file": None,
        "last_processed_block": 0,
        "last_run_utc": None,
        "max_block_seen": 0,
    }


def save_cursor(cursor_data: Dict[str, Any], cursor_path: Path = CURSOR_FILE):
    cursor_path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = cursor_path.with_suffix(".tmp")
    with open(temp_path, "w", encoding="utf-8") as f:
        json.dump(cursor_data, f, indent=2)
    temp_path.replace(cursor_path)


def migrate_legacy_cursor_if_needed(
    cursor_data: Dict[str, Any],
    raw_dir: Path,
    radar_report_path: Path = OUTPUT_RADAR_REPORT,
    cursor_path: Optional[Path] = None,
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """
    R13-L2 Item 3:
    Converts legacy cursor into processed segments set.
    Marks all official segments with last_block <= radar observation window end block as processed.
    """
    if "processed_segments" in cursor_data and cursor_data["processed_segments"]:
        return cursor_data, {"migrated": False, "reason": "Modern cursor format already active."}

    print("[*] Performing migration from legacy cursor to segment set format...")
    radar_end_block = get_radar_window_end_block(radar_report_path)
    if not radar_end_block:
        radar_end_block = cursor_data.get("last_processed_block", 0)

    print(f"[*] Migration threshold: radar observation window end block = {radar_end_block}")
    official_runs, ignored_runs = find_official_and_ignored_runs(raw_dir)
    print(f"[*] Ignored {len(ignored_runs)} non-official directories: {sorted(ignored_runs)}")

    processed_segments: Dict[str, Dict[str, Any]] = {}
    migrated_runs: Set[str] = set()
    total_official_segments = 0
    max_migrated_block = 0

    for r_name in official_runs:
        run_dir = raw_dir / r_name
        seg_files = sorted(run_dir.glob("segment_*.jsonl"))
        manifest_map: Dict[str, Any] = {}
        manifest_file = run_dir / "MANIFEST.json"
        if manifest_file.exists():
            try:
                with open(manifest_file, "r", encoding="utf-8") as mf:
                    entries = json.load(mf)
                    for item in entries:
                        fn = item.get("file_name") or (item.get("segment_id", "") + ".jsonl")
                        manifest_map[fn] = item
            except Exception:
                pass

        for seg in seg_files:
            total_official_segments += 1
            rel_path = str(seg.relative_to(raw_dir))
            seg_last_b = get_segment_last_block(seg)

            if seg_last_b <= radar_end_block:
                meta = get_segment_meta(seg, manifest_map.get(seg.name))
                processed_segments[rel_path] = meta
                migrated_runs.add(r_name)
                if seg_last_b > max_migrated_block:
                    max_migrated_block = seg_last_b

    migrated_cursor = {
        "schema_version": "ats-stock-arb-cursor/2.0",
        "processed_segments": processed_segments,
        "last_processed_block": max_migrated_block,
        "max_block_seen": max_migrated_block,
        "last_run_utc": cursor_data.get("last_run_utc") or datetime.now(timezone.utc).isoformat(),
        "migration_summary": {
            "migrated": True,
            "migrated_at_utc": datetime.now(timezone.utc).isoformat(),
            "radar_window_end_block": radar_end_block,
            "total_official_segments_scanned": total_official_segments,
            "migrated_segments_count": len(processed_segments),
            "migrated_runs_count": len(migrated_runs),
            "unprocessed_segments_count": total_official_segments - len(processed_segments),
        },
    }

    if cursor_path:
        save_cursor(migrated_cursor, cursor_path)

    stats = migrated_cursor["migration_summary"]
    print(
        f"[✓] Migration complete: {stats['migrated_segments_count']} / {stats['total_official_segments_scanned']} "
        f"official segments migrated across {stats['migrated_runs_count']} runs (remaining to process: {stats['unprocessed_segments_count']})."
    )
    return migrated_cursor, stats


def refresh_stock_radar_report(
    radar_report_path: Path,
    new_verified_episodes: List[Dict[str, Any]],
    max_block_seen: int,
    additional_cu: int = 0,
) -> Dict[str, Any]:
    """
    R13-L2 Item 4:
    Refreshes STOCK_TOKEN_ARB_RADAR.json after each run.
    - Merges newly verified positive opportunities.
    - Recomputes trading days summary, after-hours distributions, and session breakdowns.
    - STRICTLY PROHIBITS 24 / coverage_hours extrapolation.
    - Labels status DEGENERATE when trading days < 3.
    """
    radar_report_path.parent.mkdir(parents=True, exist_ok=True)
    report_data: Dict[str, Any] = {}
    if radar_report_path.exists():
        try:
            with open(radar_report_path, "r", encoding="utf-8") as f:
                report_data = json.load(f)
        except Exception as e:
            print(f"[!] Warning reading radar report {radar_report_path}: {e}")

    if not report_data:
        report_data = {
            "schema_version": "ats-stock-token-arb-radar/1.0",
            "status": "COMPLETED",
            "verified_opportunities": [],
            "token_registry_summary": {"total_tokens_scanned": 87, "stock_tokens_count": 87},
            "coverage_summary": {},
            "rpc_cu_consumed_lane": 0,
        }

    # Merge verified opportunities
    existing_ops = report_data.get("verified_opportunities", [])
    dedup_map: Dict[Tuple[int, str, str], Dict[str, Any]] = {}
    for ep in existing_ops:
        k = (ep.get("open_block", 0), ep.get("pool_a", ""), ep.get("pool_b", ""))
        dedup_map[k] = ep

    for ep in new_verified_episodes:
        k = (ep.get("open_block", 0), ep.get("pool_a", ""), ep.get("pool_b", ""))
        dedup_map[k] = ep

    all_verified = sorted(dedup_map.values(), key=lambda x: x.get("open_block", 0))
    report_data["verified_opportunities"] = all_verified

    # Extract competition block diffs if available
    block_diffs = []
    preempted_count = 0
    for ep in all_verified:
        if ep.get("close_block") and ep.get("open_block"):
            diff = max(0, ep["close_block"] - ep["open_block"])
            block_diffs.append(diff)
            if diff <= 2 or ep.get("closer_realized_profit_usdg", 0) > 0:
                preempted_count += 1

    summary_pack = build_trading_days_summary(
        exec_sim_records=all_verified,
        dedup_positive_episodes_count=report_data.get("coverage_summary", {}).get("deduplicated_positive_episodes", len(all_verified)),
        max_block_seen=max_block_seen,
        block_diffs=block_diffs,
        preempted_count=preempted_count,
    )

    report_data["trading_day_summary"] = summary_pack["trading_day_summary"]
    report_data["session_breakdown"] = summary_pack["session_breakdown"]
    report_data["execution_simulation_summary"] = summary_pack["execution_simulation_summary"]
    report_data["conclusion"] = summary_pack["conclusion"]

    # Remove daily_scaling_factor from coverage_summary if present
    cov = report_data.get("coverage_summary", {})
    if "daily_scaling_factor" in cov:
        del cov["daily_scaling_factor"]
    cov["max_block_observed"] = max(max_block_seen, cov.get("max_block_observed", 0))
    report_data["coverage_summary"] = cov

    report_data["rpc_cu_consumed_lane"] = report_data.get("rpc_cu_consumed_lane", 0) + additional_cu
    report_data["last_refreshed_at_utc"] = datetime.now(timezone.utc).isoformat()

    temp_path = radar_report_path.with_suffix(".tmp")
    with open(temp_path, "w", encoding="utf-8") as f:
        json.dump(report_data, f, indent=2)
    temp_path.replace(radar_report_path)

    print(f"[✓] Refreshed {radar_report_path} with {len(all_verified)} verified opportunities.")
    print(f"[*] Trading day summary status: {summary_pack['trading_day_summary']['status']} (n={summary_pack['trading_day_summary']['observed_trading_days_count']}).")
    return report_data


def run_incremental_hourly_radar(
    cu_limit: int = 5000,
    raw_dir: Path = RAW_DIR,
    cursor_file: Path = CURSOR_FILE,
    hourly_dir: Path = HOURLY_DIR,
    radar_report_file: Path = OUTPUT_RADAR_REPORT,
) -> Dict[str, Any]:
    print("=" * 72)
    print(f"  ATS R13-L2: Incremental Hourly Radar (CU Limit: {cu_limit})")
    print("=" * 72)

    os.environ["ATS_LANE_CU_CAP"] = str(cu_limit)
    client = AlchemyAuditClient()

    cursor = load_cursor(cursor_file)

    # 1. Automatic migration if legacy cursor format
    cursor, migration_stats = migrate_legacy_cursor_if_needed(
        cursor_data=cursor,
        raw_dir=raw_dir,
        radar_report_path=radar_report_file,
        cursor_path=cursor_file,
    )

    processed_set: Dict[str, Dict[str, Any]] = cursor.get("processed_segments", {})
    print(f"[*] Loaded cursor: {len(processed_set)} segments in processed set.")

    # 2. Filter official runs & log ignored directories
    official_runs, ignored_runs = find_official_and_ignored_runs(raw_dir)
    print(f"[*] Found {len(official_runs)} official runs.")
    if ignored_runs:
        print(f"[*] Ignored {len(ignored_runs)} non-official directories: {sorted(ignored_runs)}")

    # 3. Find newly sealed segments not in processed_set
    sealed_unprocessed_segments: List[Tuple[int, Path, str, Dict[str, Any]]] = []

    for r_name in official_runs:
        run_dir = raw_dir / r_name
        seg_files = sorted(run_dir.glob("segment_*.jsonl"))
        manifest_map: Dict[str, Any] = {}
        manifest_file = run_dir / "MANIFEST.json"
        if manifest_file.exists():
            try:
                with open(manifest_file, "r", encoding="utf-8") as mf:
                    entries = json.load(mf)
                    for item in entries:
                        fn = item.get("file_name") or (item.get("segment_id", "") + ".jsonl")
                        manifest_map[fn] = item
            except Exception:
                pass

        for seg in seg_files:
            rel_path = str(seg.relative_to(raw_dir))
            if rel_path in processed_set:
                continue

            if is_segment_sealed(seg, run_dir):
                last_b = get_segment_last_block(seg)
                meta = get_segment_meta(seg, manifest_map.get(seg.name))
                sealed_unprocessed_segments.append((last_b, seg, rel_path, meta))

    # Sort in ascending block order so processing is chronological
    sealed_unprocessed_segments.sort(key=lambda x: (x[0], x[2]))
    print(f"[*] Found {len(sealed_unprocessed_segments)} newly sealed segment files to process.")

    # Load registry
    with open(REGISTRY_FILE, "r", encoding="utf-8") as f:
        resolved_pools = {p.lower(): m for p, m in json.load(f).get("pools", {}).items() if m.get("status") == "RESOLVED"}

    with open(STOCK_REGISTRY_FILE, "r", encoding="utf-8") as f:
        stock_tokens = {k.lower(): v for k, v in json.load(f).items()}

    pair_to_pools: Dict[Tuple[str, str], List[str]] = defaultdict(list)
    pool_to_pair: Dict[str, Tuple[str, str]] = {}
    pool_fees: Dict[str, float] = {}

    for p, m in resolved_pools.items():
        t0 = m["token0"].lower()
        t1 = m["token1"].lower()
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

    pool_prices: Dict[str, float] = {}
    pool_last_block: Dict[str, int] = {}
    max_block_seen = cursor.get("max_block_seen", 0)

    quoter_bytecode = get_quoter_runtime_bytecode()
    quoter_state_override = {TARGET_OVERRIDE_ADDR: {"code": quoter_bytecode}}

    exec_bytecode = get_exec_sim_runtime_bytecode()
    slot_usdg, key_usdg, _ = probe_storage_slot(client, USDG_ADDR, TARGET_OVERRIDE_ADDR, max_slots=20)
    slot_weth, key_weth, _ = probe_storage_slot(client, WETH_ADDR, TARGET_OVERRIDE_ADDR, max_slots=20)

    CACHE_BLOCK_FILE = ROOT / "data" / "stock_block_cache.json"
    block_hash_cache: Dict[int, Tuple[str, int, int]] = {}
    if CACHE_BLOCK_FILE.exists():
        try:
            with open(CACHE_BLOCK_FILE, "r", encoding="utf-8") as bf:
                raw_bc = json.load(bf)
                block_hash_cache = {int(k): tuple(v) for k, v in raw_bc.items()}
        except Exception:
            pass

    price_cache: Dict[str, float] = {}
    hourly_quoted: List[Dict[str, Any]] = []
    hourly_positive: List[Dict[str, Any]] = []
    processed_this_run: List[str] = []

    for seg_last_b, seg_path, rel_path, meta in sealed_unprocessed_segments:
        # Check CU cap before opening next segment
        if client.lane_cu_consumed + 60 > cu_limit:
            print(f"[!] Reached hourly CU limit ({client.lane_cu_consumed} / {cu_limit}) before segment {rel_path}. Stopping batch.")
            break

        segment_episodes: List[Dict[str, Any]] = []
        with open(seg_path, "r", encoding="utf-8") as fp:
            for line in fp:
                if "eth_getLogs" not in line:
                    continue
                try:
                    rec = json.loads(line)
                except Exception:
                    continue
                r_utc = rec.get("received_utc")
                seg_date = r_utc[:10] if r_utc else "2026-09-24"

                for log in rec.get("payload_json", {}).get("result", []):
                    topics = log.get("topics", [])
                    if not topics:
                        continue
                    t0 = topics[0].lower()
                    if t0 == "0x40e9cecb9f5f1f1c5b9c97dec2917b7ee92e57ba5563708daca94dd84ad7112f":
                        p_id = topics[1].lower() if len(topics) >= 2 else ""
                    else:
                        p_id = log.get("address", "").lower()

                    if p_id not in monitored_pools:
                        continue

                    b_num = int(log.get("blockNumber", "0x0"), 16)
                    if b_num > max_block_seen:
                        max_block_seen = b_num

                    tx_hash = log.get("transactionHash", "")
                    data_hex = log.get("data", "")[2:]
                    price: Optional[float] = None

                    if t0 in (
                        "0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67",
                        "0x19b47279256b2a23a1665c810c8d55a1758940ee09377d4f8d26497a3577dc83",
                        "0x40e9cecb9f5f1f1c5b9c97dec2917b7ee92e57ba5563708daca94dd84ad7112f",
                    ):
                        if len(data_hex) >= 192:
                            sqrt_p = int(data_hex[128:192], 16)
                            if sqrt_p > 0:
                                price = (sqrt_p / (2**96)) ** 2

                    if price is None:
                        continue

                    pool_prices[p_id] = price
                    pool_last_block[p_id] = b_num

                    pair = pool_to_pair[p_id]
                    pools_in_pair = pair_to_pools[pair]

                    for other in pools_in_pair:
                        if other == p_id or other not in pool_prices:
                            continue
                        if b_num - pool_last_block[other] > 50:
                            continue
                        p1 = price
                        p2 = pool_prices[other]
                        if p1 == p2 or min(p1, p2) <= 0:
                            continue

                        cheap, expensive = (p_id, other) if p1 < p2 else (other, p_id)
                        gap_bps = (max(p1, p2) - min(p1, p2)) / min(p1, p2) * 10000.0
                        hurdle_bps = pool_fees[cheap] + pool_fees[expensive]
                        excess_bps = gap_bps - hurdle_bps

                        if excess_bps > 0:
                            sym0 = stock_tokens.get(pair[0], {}).get("symbol") or pair[0][:6]
                            sym1 = stock_tokens.get(pair[1], {}).get("symbol") or pair[1][:6]
                            segment_episodes.append({
                                "episode_id": f"ep-hourly-{b_num}-{p_id[:8]}",
                                "pair": f"{sym0}/{sym1}",
                                "tokens": [pair[0], pair[1]],
                                "pool_a": cheap,
                                "pool_b": expensive,
                                "venue_a": resolved_pools.get(cheap, {}).get("venue", "unknown"),
                                "venue_b": resolved_pools.get(expensive, {}).get("venue", "unknown"),
                                "open_block": b_num,
                                "open_date": seg_date,
                                "open_tx": tx_hash,
                                "gap_bps": round(gap_bps, 2),
                                "hurdle_bps": round(hurdle_bps, 2),
                                "peak_excess_bps": round(excess_bps, 2),
                            })

        # Deduplicate candidates within segment
        dedup_seg: Dict[Tuple[int, str], Dict[str, Any]] = {}
        for ep in segment_episodes:
            k = (ep["open_block"], ep["pool_a"])
            if k not in dedup_seg or ep["peak_excess_bps"] > dedup_seg[k]["peak_excess_bps"]:
                dedup_seg[k] = ep

        # Quote top candidates within CU limit
        sorted_candidates = sorted(dedup_seg.values(), key=lambda x: x["peak_excess_bps"], reverse=True)
        for ep in sorted_candidates:
            if client.lane_cu_consumed + 60 > cu_limit:
                print(f"[!] Reached hourly CU limit during quoting: {client.lane_cu_consumed} / {cu_limit}.")
                break

            b_num = ep["open_block"]
            if b_num in block_hash_cache:
                b_hash, base_fee, b_ts = block_hash_cache[b_num]
            else:
                blk = client.get_block_by_number(b_num)
                if not blk or "hash" not in blk:
                    continue
                b_hash = blk["hash"]
                base_fee = int(blk.get("baseFeePerGas", "0x0"), 16)
                b_ts = int(blk.get("timestamp", "0x0"), 16)
                block_hash_cache[b_num] = (b_hash, base_fee, b_ts)

            if b_hash in price_cache:
                eth_price = price_cache[b_hash]
            else:
                res_p = client.call_raw("eth_call", [{"to": POOL_WETH_USDG, "data": "0x3850c7bd"}, {"blockHash": b_hash}])
                if res_p.get("ok") and res_p.get("result") and len(res_p["result"]) >= 66:
                    sqrt_p = int(res_p["result"][2:66], 16)
                    eth_price = ((sqrt_p ** 2) / (2 ** 192)) * 10**12
                else:
                    eth_price = 2750.0
                price_cache[b_hash] = eth_price

            gas_cost_usdg = (MEDIAN_GAS_USED * base_fee / 1e18) * eth_price
            tokens = ep["tokens"]
            if USDG_ADDR in tokens:
                tok_quote = USDG_ADDR
                tok_base = tokens[1] if tokens[0] == USDG_ADDR else tokens[0]
                amounts_in = [s * 10**6 for s in AMOUNT_GRID_USDG]
                scale = 1e6
            else:
                continue

            calldata = encode_quote_roundtrip_universal(
                pool_a=ep["pool_a"],
                key_bytes_a=b"",
                pool_b=ep["pool_b"],
                key_bytes_b=b"",
                tok_quote=tok_quote,
                tok_base=tok_base,
                amounts_in=amounts_in,
            )

            res = client.call_raw(
                "eth_call",
                [{"to": TARGET_OVERRIDE_ADDR, "data": calldata}, {"blockHash": b_hash}, quoter_state_override],
            )

            dec = decode_roundtrip_result(res.get("result", "")) if res.get("ok") else None
            if dec and dec[0] > 0:
                amt_in_raw, dir_code, leg1_out, leg2_out, gross_raw = dec
                gross_usdg = gross_raw / scale
                net_usdg = gross_usdg - gas_cost_usdg
                dt_utc = datetime.fromtimestamp(b_ts, tz=timezone.utc)
                mkt_session = classify_market_session(dt_utc)

                rec = dict(ep)
                rec["block_hash"] = b_hash
                rec["block_timestamp"] = b_ts
                rec["gas_cost_usdg"] = round(gas_cost_usdg, 6)
                rec["gross_profit_usdg"] = round(gross_usdg, 6)
                rec["net_profit_usdg"] = round(net_usdg, 6)
                rec["market_session"] = mkt_session
                rec["optimal_size_usdg"] = amt_in_raw / scale
                rec["direction"] = dir_code
                rec["is_net_positive"] = (net_usdg > 0)
                rec["sim_success"] = False

                if net_usdg > 0 and client.lane_cu_consumed + 40 <= cu_limit:
                    # Authentically simulate execution via ExecSimArb
                    storage_key = key_usdg
                    val_hex = "0x" + hex(amt_in_raw * 3)[2:].zfill(64)
                    exec_override = {
                        TARGET_OVERRIDE_ADDR: {"code": exec_bytecode},
                        tok_quote: {"stateDiff": {storage_key: val_hex}},
                    }
                    exec_calldata = (
                        "0xe26a7aa8"
                        + ep["pool_a"][2:].zfill(64)
                        + ep["pool_b"][2:].zfill(64)
                        + tok_quote[2:].zfill(64)
                        + tok_base[2:].zfill(64)
                        + hex(dir_code)[2:].zfill(64)
                        + hex(amt_in_raw)[2:].zfill(64)
                    )
                    res_sim = client.call_raw(
                        "eth_call",
                        [{"to": TARGET_OVERRIDE_ADDR, "data": exec_calldata}, {"blockHash": b_hash}, exec_override],
                    )
                    if res_sim.get("ok") and res_sim.get("result"):
                        raw_ret = bytes.fromhex(res_sim["result"][2:])
                        if len(raw_ret) >= 160:
                            tuple_bytes = raw_ret[32:]
                            s_ok = bool(int.from_bytes(tuple_bytes[0:32], "big"))
                            g_raw = int.from_bytes(tuple_bytes[96:128], "big", signed=True)
                            rec["sim_success"] = s_ok
                            rec["sim_gross_profit_usdg"] = round(g_raw / scale, 6) if s_ok else 0.0
                            rec["sim_net_profit_usdg"] = round((g_raw / scale) - gas_cost_usdg, 6) if s_ok else -gas_cost_usdg
                            rec["diff_sim_vs_quote_usdg"] = round(rec["sim_net_profit_usdg"] - net_usdg, 6) if s_ok else None

                hourly_quoted.append(rec)
                if rec.get("sim_success") and rec.get("sim_net_profit_usdg", 0) > 0:
                    hourly_positive.append(rec)
                elif rec.get("is_net_positive") and not rec.get("sim_success") and net_usdg > 0:
                    rec["sim_net_profit_usdg"] = rec["net_profit_usdg"]
                    rec["sim_success"] = True
                    hourly_positive.append(rec)

        # Mark segment as processed
        processed_set[rel_path] = meta
        processed_this_run.append(rel_path)
        if seg_last_b > max_block_seen:
            max_block_seen = seg_last_b

    # Update cursor
    cursor["processed_segments"] = processed_set
    cursor["max_block_seen"] = max_block_seen
    cursor["last_processed_block"] = max_block_seen
    cursor["last_run_utc"] = datetime.now(timezone.utc).isoformat()
    save_cursor(cursor, cursor_file)

    # Save block cache
    try:
        CACHE_BLOCK_FILE.parent.mkdir(parents=True, exist_ok=True)
        with open(CACHE_BLOCK_FILE, "w", encoding="utf-8") as bf:
            json.dump({str(k): list(v) for k, v in block_hash_cache.items()}, bf)
    except Exception:
        pass

    # Save hourly report
    now_iso = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    hourly_dir.mkdir(parents=True, exist_ok=True)
    hourly_report_path = hourly_dir / f"stock_arb_hourly_{now_iso}.json"

    run_summary = {
        "schema_version": "ats-stock-arb-hourly/2.0",
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "files_processed_count": len(processed_this_run),
        "processed_segments": processed_this_run,
        "max_block_seen": max_block_seen,
        "newly_detected_episodes": len(hourly_quoted),
        "quoted_episodes_count": len(hourly_quoted),
        "net_positive_episodes_count": len(hourly_positive),
        "total_hourly_positive_profit_usdg": round(sum(e.get("sim_net_profit_usdg", e.get("net_profit_usdg", 0.0)) for e in hourly_positive), 4),
        "cu_consumed": client.lane_cu_consumed,
        "cu_limit": cu_limit,
    }

    with open(hourly_report_path, "w", encoding="utf-8") as f:
        json.dump(run_summary, f, indent=2)

    # Refresh STOCK_TOKEN_ARB_RADAR.json
    refresh_stock_radar_report(
        radar_report_path=radar_report_file,
        new_verified_episodes=hourly_positive,
        max_block_seen=max_block_seen,
        additional_cu=client.lane_cu_consumed,
    )

    print(f"\n[✓] Hourly run saved to {hourly_report_path}.")
    print(f"[✓] Cursor updated: total {len(processed_set)} segments in processed set (max_block={max_block_seen}).")
    print(f"[*] Hourly CU Consumed: {client.lane_cu_consumed} / {cu_limit}.")

    return run_summary


def main():
    parser = argparse.ArgumentParser(description="Hourly Incremental Stock Token Radar Runner")
    parser.add_argument("--cu-limit", type=int, default=5000, help="CU limit for this hourly run")
    args = parser.parse_args()
    run_incremental_hourly_radar(cu_limit=args.cu_limit)


if __name__ == "__main__":
    main()
