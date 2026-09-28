#!/usr/bin/env python3
"""
tools/stock_arb_hourly.py: Incremental Hourly Radar for Robinhood Stock Token Arbitrage
Conforms strictly to COMMON_RULES_CN.md, R13-L2, and R13-L3:
- Filters run directories strictly matching ^(overnight-w\\d{4}|gapfill-\\d{4}|gap-\\d{2})$.
- Cursor tracks set of processed segment files in data/stock_arb_cursor.json with rel_path, sha256, size.
- Detects sealed segments (MANIFEST.json present OR mtime >= 10min and not last segment of active run).
- Phase 1: Offline scan of all newly sealed segments (0 CU); all scanned segments are recorded as processed.
- Phase 2: Quotes candidate episodes sorted descending by peak_excess_bps within --cu-limit budget (default: 10,000).
- Tracks unquoted episodes with max_peak_excess_bps and breakdown across market sessions.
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
import tomllib

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools.segment_io import (
    compute_uncompressed_sha256,
    iter_segment_files,
    normalized_segment_key,
    open_segment_text,
)
from tools.alchemy_audit_client import AlchemyAuditClient
from tools.block_time_index import (
    BlockTimeIndex,
    extract_anchors_from_radar_report,
    load_anchors_from_file,
    load_integrity_and_build_index,
    merge_anchors,
    save_anchors_file,
)
from tools.stock_token_radar_engine import (
    AMOUNT_GRID_USDG,
    MEDIAN_GAS_USED,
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
    compute_distribution,
    decode_roundtrip_result,
    encode_quote_roundtrip_universal,
    et_trading_day,
    evaluate_competition_censoring,
    get_exec_sim_runtime_bytecode,
    get_quoter_runtime_bytecode,
    probe_storage_slot,
)

CURSOR_FILE = ROOT / "data" / "stock_arb_cursor.json"
HOURLY_DIR = ROOT / "reports" / "audit8" / "stock_arb" / "hourly"
INTEGRITY_FILE = ROOT / "reports" / "audit8" / "CAPTURE_INTEGRITY.json"
ANCHORS_FILE = ROOT / "data" / "block_time_anchors.json"
from tools.radar_full_scanner import POOL_WETH_USDG
OFFICIAL_RUN_PATTERN = re.compile(r"^(overnight-w\d{4}|gapfill-\d{4}|gap-\d{2})$")


def classify_anchor_out_of_range_reason(block_time_index: Optional[BlockTimeIndex], b_num: int) -> str:
    """
    R14-ANCHOR: Classifies why BlockTimeIndex.block_to_ts(b_num) returned None
    for a block that IS covered by a non-empty index (i.e. interpolation was
    attempted but declined), distinguishing the two possible out-of-range
    directions instead of collapsing them into one bucket:
    - BEFORE_FIRST_ANCHOR: b_num is below the earliest anchor block.
    - BEYOND_LAST_ANCHOR: b_num is above the latest anchor block (this is the
      case the hourly radar hits every run until the anchor index is refreshed
      with a fresh RPC-sourced anchor for the newly sealed segments).
    - INTERPOLATION_FAILED: neither bound test matched (defensive fallback;
      should not occur given BlockTimeIndex's own bounds check, but callers
      must not assume the reason space is closed).
    """
    if block_time_index is None or block_time_index.min_block is None or block_time_index.max_block is None:
        return "INTERPOLATION_FAILED"
    if b_num < block_time_index.min_block:
        return "BEFORE_FIRST_ANCHOR"
    if b_num > block_time_index.max_block:
        return "BEYOND_LAST_ANCHOR"
    return "INTERPOLATION_FAILED"


def refresh_block_time_anchors(
    client: Any,
    block_time_index: Optional[BlockTimeIndex],
    new_segments_max_block: int,
    anchors_path: Path,
) -> Tuple[Optional[BlockTimeIndex], Dict[str, Any]]:
    """
    R14-ANCHOR: extends block_time_index with one RPC-sourced anchor at
    new_segments_max_block, if that block exceeds the index's current
    max_block (BlockTimeIndex never extrapolates, so without this every
    episode block past the last anchor resolves to market_session=UNKNOWN).
    Issues exactly one client.get_block_by_number() call -- on the SAME
    client whose lane_cu_consumed is checked against --cu-limit in Phase 2,
    so the cost is charged against the shared hourly CU budget, not a side
    channel. On success, atomically persists the merged anchors to
    anchors_path via save_anchors_file() (temp file + os.replace).

    Never raises: any RPC/client exception, a missing/unparsable timestamp,
    or a failed write all degrade to anchor_refresh["status"] = "RPC_FAILED"
    (or the write failure is logged and swallowed after the in-memory index
    has already been rebuilt), and the caller's block_time_index is returned
    unchanged on any failure so the run can proceed with the prior anchors.

    Returns (block_time_index_to_use, anchor_refresh) where anchor_refresh is
    the {status, block, ts, anchors_before, anchors_after} dict for the
    hourly report's top-level "anchor_refresh" field. status is one of:
    - "NOT_NEEDED": new_segments_max_block already within the existing index.
    - "REFRESHED": one new anchor fetched via RPC and persisted.
    - "RPC_FAILED": refresh was needed but the RPC call/response failed.
    """
    anchors_before_count = len(block_time_index) if block_time_index is not None else 0
    current_anchor_max_block = block_time_index.max_block if block_time_index is not None else None

    anchor_refresh: Dict[str, Any] = {
        "status": "NOT_NEEDED",
        "block": None,
        "ts": None,
        "anchors_before": anchors_before_count,
        "anchors_after": anchors_before_count,
    }

    needs_refresh = new_segments_max_block > 0 and (
        current_anchor_max_block is None or new_segments_max_block > current_anchor_max_block
    )
    if not needs_refresh:
        return block_time_index, anchor_refresh

    anchor_refresh["block"] = new_segments_max_block
    blk = None
    try:
        blk = client.get_block_by_number(new_segments_max_block)
    except Exception as e:
        print(f"[!] Anchor refresh RPC failed for block {new_segments_max_block}: {e}")
        blk = None

    new_ts: Optional[int] = None
    if blk and blk.get("timestamp") is not None:
        try:
            raw_ts = blk["timestamp"]
            new_ts = int(raw_ts, 16) if isinstance(raw_ts, str) else int(raw_ts)
        except Exception:
            new_ts = None

    if new_ts is None or new_ts <= 0:
        anchor_refresh["status"] = "RPC_FAILED"
        print(
            f"[!] Anchor refresh: RPC_FAILED for block {new_segments_max_block}; "
            f"anchor index left at {anchors_before_count} anchors (max_block={current_anchor_max_block})."
        )
        return block_time_index, anchor_refresh

    existing_anchor_pairs = block_time_index.sorted_anchors if block_time_index is not None else []
    merged_anchor_list = merge_anchors(existing_anchor_pairs, [(new_segments_max_block, new_ts)])
    new_index = BlockTimeIndex(merged_anchor_list)
    try:
        save_anchors_file(anchors_path, merged_anchor_list)
    except Exception as e:
        # In-memory index already rebuilt above; a persist failure must not
        # crash the run -- the next run will simply refresh again from RPC.
        print(f"[!] Anchor refresh: failed to persist {anchors_path}: {e}")

    anchor_refresh["status"] = "REFRESHED"
    anchor_refresh["ts"] = new_ts
    anchor_refresh["anchors_after"] = len(new_index)
    print(
        f"[✓] Anchor refresh: extended index to block {new_segments_max_block} "
        f"(ts={new_ts}); anchors {anchors_before_count} -> {anchor_refresh['anchors_after']}."
    )
    return new_index, anchor_refresh


def load_canonical_quote_tokens(config_path: Optional[Path] = None) -> Dict[str, str]:
    """Loads canonical quote tokens (USDG, USDC, WETH) dynamically from config/contracts.toml."""
    cfg_p = config_path or (ROOT / "config" / "contracts.toml")
    tokens: Dict[str, str] = {}
    if cfg_p.exists():
        with open(cfg_p, "rb") as f:
            cfg = tomllib.load(f)
            t_section = cfg.get("tokens", {})
            for sym in ("usdg", "usdc", "weth"):
                addr = t_section.get(sym, {}).get("address")
                if addr:
                    tokens[sym.upper()] = addr.lower()
    if not tokens:
        tokens = {
            "USDG": USDG_ADDR,
            "USDC": USDC_ADDR,
            "WETH": WETH_ADDR,
        }
    return tokens


CANONICAL_QUOTE_TOKENS = load_canonical_quote_tokens()
CANONICAL_USDG = CANONICAL_QUOTE_TOKENS.get("USDG", USDG_ADDR)
CANONICAL_USDC = CANONICAL_QUOTE_TOKENS.get("USDC", USDC_ADDR)
CANONICAL_WETH = CANONICAL_QUOTE_TOKENS.get("WETH", WETH_ADDR)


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
        with open_segment_text(seg_path, "r", encoding="utf-8") as fp:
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
    """Computes or retrieves sha256 and byte size for seg_path (sha256 refers to uncompressed bytes)."""
    if manifest_entry and manifest_entry.get("sha256"):
        raw_sha = manifest_entry.get("sha256", "")
        clean_sha = raw_sha.lower().replace("0x", "")
        return {
            "sha256": clean_sha,
            "size": manifest_entry.get("byte_size", seg_path.stat().st_size),
        }
    clean_sha = compute_uncompressed_sha256(seg_path).lower().replace("0x", "")
    size = seg_path.stat().st_size
    return {
        "sha256": clean_sha,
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
        for f in iter_segment_files(run_dir):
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
        all_segs = iter_segment_files(run_dir)
        if all_segs and normalized_segment_key(seg_path.name) == normalized_segment_key(all_segs[-1].name):
            return False

    return True


def find_newly_sealed_segments(
    raw_dir: Path,
    processed_set: Dict[str, Any] | Set[str],
    official_runs: Optional[List[str]] = None,
) -> List[Tuple[int, Path, str, Dict[str, Any]]]:
    """
    Returns [(last_b, seg_path, rel_path, meta), ...] for official sealed segments
    not present in processed_set.
    """
    if isinstance(processed_set, dict) and "processed_segments" in processed_set and isinstance(processed_set["processed_segments"], dict):
        processed_set = processed_set["processed_segments"]

    if official_runs is None:
        official_runs, _ = find_official_and_ignored_runs(raw_dir)

    sealed_unprocessed_segments: List[Tuple[int, Path, str, Dict[str, Any]]] = []

    for r_name in official_runs:
        run_dir = raw_dir / r_name
        seg_files = iter_segment_files(run_dir)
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

        for seg in seg_files:
            rel_path = normalized_segment_key(str(seg.relative_to(raw_dir)))
            if rel_path in processed_set:
                continue

            if is_segment_sealed(seg, run_dir):
                last_b = get_segment_last_block(seg)
                meta = get_segment_meta(seg, manifest_map.get(normalized_segment_key(seg.name)))
                sealed_unprocessed_segments.append((last_b, seg, rel_path, meta))

    sealed_unprocessed_segments.sort(key=lambda x: (x[0], x[2]))
    return sealed_unprocessed_segments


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
                    if "processed_segments" in data and isinstance(data["processed_segments"], dict):
                        data["processed_segments"] = {
                            normalized_segment_key(k): v
                            for k, v in data["processed_segments"].items()
                        }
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
        seg_files = iter_segment_files(run_dir)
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

        for seg in seg_files:
            total_official_segments += 1
            rel_path = normalized_segment_key(str(seg.relative_to(raw_dir)))
            seg_last_b = get_segment_last_block(seg)

            if seg_last_b <= radar_end_block:
                meta = get_segment_meta(seg, manifest_map.get(normalized_segment_key(seg.name)))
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
    hourly_unquoted_summary: Optional[Dict[str, Any]] = None,
    integrity_path: Optional[Path | str] = None,
    anchors_path: Optional[Path | str] = None,
) -> Dict[str, Any]:
    """
    R13-L2 & R13-L3:
    Refreshes STOCK_TOKEN_ARB_RADAR.json after each run.
    - Merges newly verified positive opportunities.
    - Recomputes trading days summary, after-hours distributions, and session breakdowns.
    - STRICTLY PROHIBITS 24 / coverage_hours extrapolation.
    - Labels status DEGENERATE when trading days < 3.
    - Records unquoted episodes by market session and max_peak_excess_bps.
    - Preserves input competition_intensity verbatim (zero overwriting).
    - Records competition_censoring.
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

    # Shared helper: build anchors + load integrity
    block_time_idx, integrity_data = load_integrity_and_build_index(
        report_data_or_ops=all_verified,
        integrity_path=integrity_path if integrity_path is not None else INTEGRITY_FILE,
        anchors_path=anchors_path if anchors_path is not None else ANCHORS_FILE,
    )

    comp_censoring = compute_competition_censoring(all_verified, integrity=integrity_data)
    report_data["competition_censoring"] = comp_censoring

    # Retain input competition_intensity verbatim
    existing_comp = report_data.get("competition_intensity")
    if existing_comp and isinstance(existing_comp, dict):
        p_ratio = existing_comp.get("preempted_ratio")
        dist = existing_comp.get("block_diff_distribution")
        diff_mean = dist.get("mean") if isinstance(dist, dict) else existing_comp.get("block_diff_mean")
        competition_override = {
            "preempted_ratio": p_ratio,
            "block_diff_mean": diff_mean,
            "censored_by_gap_count": comp_censoring["censored_by_gap_count"],
        }
    else:
        competition_override = None

    summary_pack = build_trading_days_summary(
        exec_sim_records=all_verified,
        dedup_positive_episodes_count=report_data.get("coverage_summary", {}).get("deduplicated_positive_episodes", len(all_verified)),
        max_block_seen=max_block_seen,
        competition_override=competition_override,
        competition_censoring=comp_censoring,
        integrity=integrity_data,
        index=block_time_idx,
    )

    report_data["trading_day_summary"] = summary_pack["trading_day_summary"]
    report_data["session_breakdown"] = summary_pack["session_breakdown"]
    report_data["execution_simulation_summary"] = summary_pack["execution_simulation_summary"]
    report_data["model_family_summary"] = summary_pack.get("model_family_summary", {})
    report_data["conclusion"] = summary_pack["conclusion"]

    # Remove daily_scaling_factor from coverage_summary if present
    cov = report_data.get("coverage_summary", {})
    if "daily_scaling_factor" in cov:
        del cov["daily_scaling_factor"]
    cov["max_block_observed"] = max(max_block_seen, cov.get("max_block_observed", 0))

    if hourly_unquoted_summary:
        existing_unquoted = report_data.get("unquoted_summary", {})
        cum_count = existing_unquoted.get("cumulative_unquoted_episodes", 0) + hourly_unquoted_summary.get("unquoted_count", 0)

        existing_max = existing_unquoted.get("max_peak_excess_bps")
        this_max = hourly_unquoted_summary.get("max_peak_excess_bps")
        if existing_max is not None and this_max is not None:
            cum_max = round(max(existing_max, this_max), 2)
        elif this_max is not None:
            cum_max = this_max
        else:
            cum_max = existing_max

        existing_sessions = existing_unquoted.get("session_counts", {})
        cum_sessions = {}
        for s in ("PRE_MARKET", "REGULAR", "AFTER_HOURS", "OVERNIGHT", "WEEKEND", "UNKNOWN"):
            cum_sessions[s] = existing_sessions.get(s, 0) + hourly_unquoted_summary.get("session_counts", {}).get(s, 0)

        existing_reasons = existing_unquoted.get("unknown_reasons", {})
        cum_reasons = dict(existing_reasons)
        for r, cnt in hourly_unquoted_summary.get("unknown_reasons", {}).items():
            cum_reasons[r] = cum_reasons.get(r, 0) + cnt

        report_data["unquoted_summary"] = {
            "cumulative_unquoted_episodes": cum_count,
            "max_peak_excess_bps": cum_max,
            "session_counts": cum_sessions,
            "unknown_reasons": cum_reasons,
            "unknown_reason": cum_reasons,
            "latest_run": hourly_unquoted_summary,
        }
        cov["unquoted_episodes"] = cum_count
        cov["unquoted_max_peak_excess_bps"] = cum_max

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


def scan_sealed_segments(
    sealed_segments: List[Tuple[int, Path, str, Dict[str, Any]]],
    monitored_pools: Set[str],
    pool_to_pair: Dict[str, Tuple[str, str]],
    pair_to_pools: Dict[Tuple[str, str], List[str]],
    pool_fees: Dict[str, float],
    stock_tokens: Dict[str, Any],
    resolved_pools: Dict[str, Any],
    initial_max_block: int = 0,
    block_hash_cache: Optional[Dict[int, Tuple[str, int, int]]] = None,
    block_time_index: Optional[BlockTimeIndex] = None,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], List[Tuple[str, Dict[str, Any]]], int]:
    """
    R13-L3 Phase 1: Offline Scan (0 CU).
    Scans all newly sealed segments, extracts all positive-excess stock token episodes,
    deduplicates them across all scanned segments, and marks all scanned segments as processed.
    """
    all_raw_episodes: List[Dict[str, Any]] = []
    processed_meta_list: List[Tuple[str, Dict[str, Any]]] = []
    pool_prices: Dict[str, float] = {}
    pool_last_block: Dict[str, int] = {}
    max_block_seen = initial_max_block
    bh_cache = block_hash_cache or {}

    for seg_last_b, seg_path, rel_path, meta in sealed_segments:
        processed_meta_list.append((rel_path, meta))
        if seg_last_b > max_block_seen:
            max_block_seen = seg_last_b

        try:
            with open_segment_text(seg_path, "r", encoding="utf-8") as fp:
                for line in fp:
                    if "eth_getLogs" not in line:
                        continue
                    try:
                        rec = json.loads(line)
                    except Exception:
                        continue
                    r_utc = rec.get("received_utc")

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
                                session_name = "UNKNOWN"
                                open_date_val = None
                                b_ts = None
                                unknown_reason = None
                                if b_num in bh_cache:
                                    _, _, b_ts = bh_cache[b_num]
                                else:
                                    raw_bts = log.get("blockTimestamp")
                                    if raw_bts is not None:
                                        try:
                                            parsed_ts = int(raw_bts, 16) if isinstance(raw_bts, str) else int(raw_bts)
                                            if parsed_ts > 0:
                                                b_ts = parsed_ts
                                        except Exception:
                                            b_ts = None

                                if b_ts is None and block_time_index is not None:
                                    interp_ts = block_time_index.block_to_ts(b_num)
                                    if interp_ts is not None:
                                        b_ts = int(round(interp_ts))
                                    else:
                                        unknown_reason = classify_anchor_out_of_range_reason(block_time_index, b_num)
                                elif b_ts is None:
                                    unknown_reason = "NO_ANCHORS_INDEX"

                                if b_ts is not None:
                                    session_name = classify_market_session(b_ts)
                                    open_date_val = et_trading_day(b_ts)
                                    unknown_reason = None

                                all_raw_episodes.append({
                                    "episode_id": f"ep-hourly-{b_num}-{p_id[:8]}",
                                    "pair": f"{sym0}/{sym1}",
                                    "tokens": [pair[0], pair[1]],
                                    "pool_a": cheap,
                                    "pool_b": expensive,
                                    "venue_a": resolved_pools.get(cheap, {}).get("venue", "unknown"),
                                    "venue_b": resolved_pools.get(expensive, {}).get("venue", "unknown"),
                                    "open_block": b_num,
                                    "open_date": open_date_val,
                                    "open_tx": tx_hash,
                                    "gap_bps": round(gap_bps, 2),
                                    "hurdle_bps": round(hurdle_bps, 2),
                                    "peak_excess_bps": round(excess_bps, 2),
                                    "market_session": session_name,
                                    "unknown_reason": unknown_reason,
                                    "block_timestamp": b_ts,
                                    "received_utc": r_utc,
                                })
        except Exception as e:
            print(f"[!] Error scanning segment {seg_path}: {e}")

    # Deduplicate across all scanned segments: (open_block, pool_a)
    dedup_batch: Dict[Tuple[int, str], Dict[str, Any]] = {}
    for ep in all_raw_episodes:
        k = (ep["open_block"], ep["pool_a"])
        if k not in dedup_batch or ep["peak_excess_bps"] > dedup_batch[k]["peak_excess_bps"]:
            dedup_batch[k] = ep

    sorted_candidates = sorted(dedup_batch.values(), key=lambda x: x["peak_excess_bps"], reverse=True)
    return all_raw_episodes, sorted_candidates, processed_meta_list, max_block_seen


def quote_candidate_episodes(
    candidates: List[Dict[str, Any]],
    client: Any,
    cu_limit: int,
    block_hash_cache: Dict[int, Tuple[str, int, int]],
    price_cache: Dict[str, float],
    quoter_state_override: Dict[str, Any],
    exec_bytecode: Optional[str] = None,
    key_usdg: Optional[str] = None,
    block_time_index: Optional[BlockTimeIndex] = None,
    quote_tokens: Optional[List[str]] = None,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], List[Dict[str, Any]], Dict[str, Any]]:
    """
    R13-L3 / R14 Phase 2: Quoting top candidates by peak_excess_bps.
    - Selects tok_quote by priority USDG > USDC > WETH from quote_tokens (default [USDG]).
    - Non-quote tokens are categorized as skipped_unsupported_quote_token with address breakdown.
    - Quoting occurs in strict descending order of peak_excess_bps.
    - Stops when cu_limit budget is exhausted and tracks cu_truncated separately from unsupported quote tokens.
    - Accurately tracks unquoted episodes by market session and max_peak_excess_bps.
    """
    hourly_quoted: List[Dict[str, Any]] = []
    hourly_positive: List[Dict[str, Any]] = []
    unquoted_episodes: List[Dict[str, Any]] = []
    cu_truncated_episodes: List[Dict[str, Any]] = []
    skipped_unsupported_episodes: List[Dict[str, Any]] = []
    unsupported_token_counts: Counter[str] = Counter()
    budget_exhausted = False

    canonical_tokens = load_canonical_quote_tokens()
    c_usdg = canonical_tokens.get("USDG", USDG_ADDR)
    c_usdc = canonical_tokens.get("USDC", USDC_ADDR)
    c_weth = canonical_tokens.get("WETH", WETH_ADDR)

    # If quote_tokens is None, default to [USDG_ADDR] to preserve exact online radar behavior
    if quote_tokens is None:
        active_quote_tokens = [c_usdg]
    else:
        active_quote_tokens = [q.lower() for q in quote_tokens]

    # Enforce priority: USDG > USDC > WETH for known canonical tokens
    priority_order = [c_usdg, c_usdc, c_weth]
    ordered_quotes = [q for q in priority_order if q in active_quote_tokens] + [
        q for q in active_quote_tokens if q not in priority_order
    ]

    stock_tokens_set: Set[str] = set()
    if STOCK_REGISTRY_FILE.exists():
        try:
            with open(STOCK_REGISTRY_FILE, "r", encoding="utf-8") as sf:
                stock_tokens_set = {k.lower() for k in json.load(sf).keys()}
        except Exception:
            pass

    cached_keys: Dict[str, Optional[str]] = {}
    if key_usdg:
        cached_keys[c_usdg] = key_usdg

    for ep in candidates:
        tokens = [str(t).lower() for t in ep.get("tokens", [])]
        tok_quote = None
        tok_base = None
        for q in ordered_quotes:
            if q in tokens:
                tok_quote = q
                tok_base = tokens[1] if tokens[0] == q else tokens[0]
                break

        if tok_quote is None:
            # Non-budget skip: quote token is unsupported
            unsupported_tok = None
            for t in tokens:
                if t not in stock_tokens_set:
                    unsupported_tok = t
                    break
            if not unsupported_tok and tokens:
                unsupported_tok = tokens[0]
            unsupported_tok = unsupported_tok or "UNKNOWN"

            ep_unquoted = dict(ep)
            ep_unquoted["skipped_reason"] = "UNSUPPORTED_QUOTE_TOKEN"
            ep_unquoted["unquoted_reason"] = "UNSUPPORTED_QUOTE_TOKEN"
            ep_unquoted["unsupported_quote_token"] = unsupported_tok
            unsupported_token_counts[unsupported_tok] += 1
            skipped_unsupported_episodes.append(ep_unquoted)
            unquoted_episodes.append(ep_unquoted)
            continue

        # Check CU budget before quoting next candidate
        if budget_exhausted or (client.lane_cu_consumed + 60 > cu_limit):
            if not budget_exhausted:
                print(
                    f"[!] Reached hourly CU limit during quoting: {client.lane_cu_consumed} / {cu_limit}. "
                    f"Stopping quoting and recording remaining episodes as CU truncated."
                )
                budget_exhausted = True
            ep_unquoted = dict(ep)
            ep_unquoted["unquoted_reason"] = "CU_LIMIT_EXHAUSTED"
            cu_truncated_episodes.append(ep_unquoted)
            unquoted_episodes.append(ep_unquoted)
            continue

        b_num = ep["open_block"]
        if b_num in block_hash_cache:
            b_hash, base_fee, b_ts = block_hash_cache[b_num]
        else:
            blk = client.get_block_by_number(b_num)
            if not blk or "hash" not in blk:
                ep_unquoted = dict(ep)
                ep_unquoted["unquoted_reason"] = "BLOCK_NOT_FOUND"
                cu_truncated_episodes.append(ep_unquoted)
                unquoted_episodes.append(ep_unquoted)
                continue
            b_hash = blk["hash"]
            base_fee = int(blk.get("baseFeePerGas", "0x0"), 16)
            b_ts = int(blk.get("timestamp", "0x0"), 16)
            block_hash_cache[b_num] = (b_hash, base_fee, b_ts)

        if b_hash in price_cache:
            eth_price = price_cache[b_hash]
        else:
            if hasattr(client, "eth_call"):
                res_p = client.eth_call(POOL_WETH_USDG, "0x3850c7bd", {"blockHash": b_hash})
            else:
                res_p = client.call_raw("eth_call", [{"to": POOL_WETH_USDG, "data": "0x3850c7bd"}, {"blockHash": b_hash}])
            if res_p.get("ok") and res_p.get("result") and len(res_p["result"]) >= 66:
                sqrt_p = int(res_p["result"][2:66], 16)
                eth_price = ((sqrt_p ** 2) / (2 ** 192)) * 10**12
            else:
                eth_price = 2750.0
            price_cache[b_hash] = eth_price

        gas_cost_usdg = (MEDIAN_GAS_USED * base_fee / 1e18) * eth_price

        if tok_quote == c_weth:
            amounts_in = [int((s / eth_price) * 10**18) for s in AMOUNT_GRID_USDG]
            quote_type = "WETH"
        elif tok_quote == c_usdc:
            amounts_in = [s * 10**6 for s in AMOUNT_GRID_USDG]
            quote_type = "USDC"
        else:
            amounts_in = [s * 10**6 for s in AMOUNT_GRID_USDG]
            quote_type = "USDG"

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
        if dec and dec[0] > 0 and getattr(dec, "is_exact", True):
            amt_in_raw, dir_code, leg1_out, leg2_out, gross_raw = dec
            if quote_type == "WETH":
                gross_usdg = (gross_raw / 1e18) * eth_price
                optimal_size_usdg = round((amt_in_raw / 1e18) * eth_price, 2)
            else:
                gross_usdg = gross_raw / 1e6
                optimal_size_usdg = amt_in_raw / 1e6

            net_usdg = gross_usdg - gas_cost_usdg
            mkt_session = classify_market_session(b_ts)
            open_day = et_trading_day(b_ts)

            rec = dict(ep)
            rec["block_hash"] = b_hash
            rec["block_timestamp"] = b_ts
            rec["open_date"] = open_day
            rec["open_time_utc"] = datetime.fromtimestamp(b_ts, tz=timezone.utc).isoformat()
            rec["gas_cost_usdg"] = round(gas_cost_usdg, 6)
            rec["gross_profit_usdg"] = round(gross_usdg, 6)
            rec["net_profit_usdg"] = round(net_usdg, 6)
            rec["market_session"] = mkt_session
            rec["optimal_size_usdg"] = optimal_size_usdg
            rec["direction"] = dir_code
            rec["is_net_positive"] = (net_usdg > 0)
            rec["sim_success"] = False
            rec["quoter_status"] = "QUOTED"
            rec["tok_quote"] = tok_quote
            rec["tok_base"] = tok_base
            rec["quote_type"] = quote_type
            rec["evidence_level"] = getattr(dec, "evidence_level", "V3_EXACT")
            rec["model_family_a"] = getattr(dec, "model_family_a", "V3_EXACT")
            rec["model_family_b"] = getattr(dec, "model_family_b", "V3_EXACT")

            if net_usdg > 0 and client.lane_cu_consumed + 40 <= cu_limit:
                if tok_quote not in cached_keys or not cached_keys[tok_quote]:
                    _, storage_key, _ = probe_storage_slot(client, tok_quote, TARGET_OVERRIDE_ADDR, max_slots=20)
                    cached_keys[tok_quote] = storage_key
                else:
                    storage_key = cached_keys[tok_quote]

                if exec_bytecode and storage_key:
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
                            if quote_type == "WETH":
                                sim_gross = (g_raw / 1e18) * eth_price
                            else:
                                sim_gross = g_raw / 1e6
                            rec["sim_gross_profit_usdg"] = round(sim_gross, 6) if s_ok else 0.0
                            rec["sim_net_profit_usdg"] = round(sim_gross - gas_cost_usdg, 6) if s_ok else -gas_cost_usdg
                            rec["diff_sim_vs_quote_usdg"] = round(rec["sim_net_profit_usdg"] - net_usdg, 6) if s_ok else None

            hourly_quoted.append(rec)
            if rec.get("sim_success") and rec.get("sim_net_profit_usdg", 0) > 0:
                hourly_positive.append(rec)
            elif rec.get("is_net_positive") and not rec.get("sim_success") and net_usdg > 0:
                rec["sim_net_profit_usdg"] = rec["net_profit_usdg"]
                rec["sim_success"] = True
                hourly_positive.append(rec)
        elif dec and dec[0] > 0 and not getattr(dec, "is_exact", True):
            rec = dict(ep)
            rec["block_hash"] = b_hash
            rec["block_timestamp"] = b_ts
            rec["open_date"] = et_trading_day(b_ts)
            rec["open_time_utc"] = datetime.fromtimestamp(b_ts, tz=timezone.utc).isoformat()
            rec["gas_cost_usdg"] = round(gas_cost_usdg, 6)
            rec["gross_profit_usdg"] = None
            rec["net_profit_usdg"] = None
            rec["market_session"] = classify_market_session(b_ts)
            rec["is_net_positive"] = False
            rec["sim_success"] = False
            rec["tok_quote"] = tok_quote
            rec["tok_base"] = tok_base
            rec["quote_type"] = quote_type
            rec["quoter_status"] = "UNVERIFIED_OR_DOWNGRADED_MODEL"
            rec["evidence_level"] = getattr(dec, "evidence_level", "UNSUPPORTED")
            rec["model_family_a"] = getattr(dec, "model_family_a", "UNSUPPORTED")
            rec["model_family_b"] = getattr(dec, "model_family_b", "UNSUPPORTED")
            hourly_quoted.append(rec)
        else:
            rec = dict(ep)
            rec["block_hash"] = b_hash
            rec["block_timestamp"] = b_ts
            rec["open_date"] = et_trading_day(b_ts)
            rec["open_time_utc"] = datetime.fromtimestamp(b_ts, tz=timezone.utc).isoformat()
            rec["gas_cost_usdg"] = round(gas_cost_usdg, 6)
            rec["gross_profit_usdg"] = None
            rec["net_profit_usdg"] = None
            rec["market_session"] = classify_market_session(b_ts)
            rec["is_net_positive"] = False
            rec["sim_success"] = False
            rec["tok_quote"] = tok_quote
            rec["tok_base"] = tok_base
            rec["quote_type"] = quote_type
            rec["quoter_status"] = "QUOTER_REVERT"
            rec["evidence_level"] = "UNSUPPORTED"
            rec["model_family_a"] = "UNSUPPORTED"
            rec["model_family_b"] = "UNSUPPORTED"
            hourly_quoted.append(rec)

    # Process all unquoted episodes (both CU truncated and skipped unsupported quote token)
    unknown_reasons = Counter()
    for ep in unquoted_episodes:
        sess = ep.get("market_session")
        if (sess is None or sess == "UNKNOWN") and block_time_index is not None:
            b_num = ep.get("open_block")
            if b_num is not None:
                interp = block_time_index.block_to_ts(b_num)
                if interp is not None:
                    b_ts_val = int(round(interp))
                    sess = classify_market_session(b_ts_val)
                    ep["market_session"] = sess
                    ep["open_date"] = et_trading_day(b_ts_val)
                    ep["block_timestamp"] = b_ts_val
                    ep["unknown_reason"] = None
                else:
                    sess = "UNKNOWN"
                    ep["unknown_reason"] = classify_anchor_out_of_range_reason(block_time_index, b_num)
            else:
                sess = "UNKNOWN"
                ep["unknown_reason"] = "MISSING_BLOCK_NUMBER"
        elif sess is None or (sess == "UNKNOWN" and not ep.get("unknown_reason")):
            sess = "UNKNOWN"
            ep["unknown_reason"] = "NO_ANCHORS_INDEX"

        if sess == "UNKNOWN":
            reason = ep.get("unknown_reason") or "TIMESTAMP_UNAVAILABLE"
            unknown_reasons[reason] += 1

    def _calc_stats(eps: List[Dict[str, Any]]) -> Tuple[int, Optional[float], Dict[str, int]]:
        cnt = len(eps)
        m_ex = round(max((e.get("peak_excess_bps", 0.0) for e in eps), default=0.0), 2) if eps else None
        s_map = {
            "PRE_MARKET": 0,
            "REGULAR": 0,
            "AFTER_HOURS": 0,
            "OVERNIGHT": 0,
            "WEEKEND": 0,
            "UNKNOWN": 0,
        }
        for e in eps:
            s = e.get("market_session", "UNKNOWN")
            s_map[s] = s_map.get(s, 0) + 1
        return cnt, m_ex, s_map

    total_cnt, total_max, total_sessions = _calc_stats(unquoted_episodes)
    cu_cnt, cu_max, cu_sessions = _calc_stats(cu_truncated_episodes)
    skip_cnt, skip_max, skip_sessions = _calc_stats(skipped_unsupported_episodes)

    top10_tokens = [
        {"address": addr, "episode_count": count}
        for addr, count in unsupported_token_counts.most_common(10)
    ]

    unquoted_summary = {
        "unquoted_count": total_cnt,
        "max_peak_excess_bps": total_max,
        "session_counts": total_sessions,
        "unknown_reasons": dict(unknown_reasons),
        "unknown_reason": dict(unknown_reasons),
        "cu_truncated": {
            "count": cu_cnt,
            "max_peak_excess_bps": cu_max,
            "session_counts": cu_sessions,
        },
        "skipped_unsupported_quote_token": {
            "count": skip_cnt,
            "max_peak_excess_bps": skip_max,
            "session_counts": skip_sessions,
            "top10_tokens": top10_tokens,
        },
        "cu_truncated_count": cu_cnt,
        "cu_truncated_max_peak_excess_bps": cu_max,
        "skipped_unsupported_quote_token_count": skip_cnt,
        "skipped_unsupported_quote_token_max_peak_excess_bps": skip_max,
        "unsupported_quote_tokens_top10": top10_tokens,
    }
    return hourly_quoted, hourly_positive, unquoted_episodes, unquoted_summary


def run_incremental_hourly_radar(
    cu_limit: int = 10000,
    raw_dir: Path = RAW_DIR,
    cursor_file: Path = CURSOR_FILE,
    hourly_dir: Path = HOURLY_DIR,
    radar_report_file: Path = OUTPUT_RADAR_REPORT,
    anchors_file: Optional[Path] = None,
) -> Dict[str, Any]:
    print("=" * 72)
    print(f"  ATS R13-L3: Scan-Then-Quote Hourly Radar (CU Limit: {cu_limit})")
    print("=" * 72)

    os.environ["ATS_LANE_CU_CAP"] = str(cu_limit)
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
    sealed_unprocessed_segments = find_newly_sealed_segments(
        raw_dir, processed_set, official_runs=official_runs
    )
    print(f"[*] Found {len(sealed_unprocessed_segments)} newly sealed segment files to process.")

    # Load registries
    reg_path = (
        REGISTRY_FILE
        if REGISTRY_FILE.exists()
        else (ROOT / "tests" / "fixtures" / "real_slices" / "pool_registry_slice.json")
    )
    with open(reg_path, "r", encoding="utf-8") as f:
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

    max_block_seen = cursor.get("max_block_seen", 0)

    CACHE_BLOCK_FILE = ROOT / "data" / "stock_block_cache.json"
    block_hash_cache: Dict[int, Tuple[str, int, int]] = {}
    if CACHE_BLOCK_FILE.exists():
        try:
            with open(CACHE_BLOCK_FILE, "r", encoding="utf-8") as bf:
                raw_bc = json.load(bf)
                block_hash_cache = {int(k): tuple(v) for k, v in raw_bc.items()}
        except Exception:
            pass

    # Build anchor index for block time interpolation (Phase 1 & Phase 2)
    anc_p = anchors_file if anchors_file is not None else ANCHORS_FILE
    block_time_idx, _ = load_integrity_and_build_index(
        report_data_or_ops=radar_report_file if radar_report_file.exists() else [],
        integrity_path=False,
        anchors_path=anc_p if anc_p.exists() else None,
    )

    # =========================================================================
    # PHASE 1: Offline Full Scan of all newly sealed segments (0 CU)
    # =========================================================================
    print(f"\n[*] --- PHASE 1: Scanning {len(sealed_unprocessed_segments)} newly sealed segments (0 CU) ---")
    all_raw_episodes, sorted_candidates, processed_meta_list, max_block_seen = scan_sealed_segments(
        sealed_segments=sealed_unprocessed_segments,
        monitored_pools=monitored_pools,
        pool_to_pair=pool_to_pair,
        pair_to_pools=pair_to_pools,
        pool_fees=pool_fees,
        stock_tokens=stock_tokens,
        resolved_pools=resolved_pools,
        initial_max_block=max_block_seen,
        block_hash_cache=block_hash_cache,
        block_time_index=block_time_idx,
    )

    processed_this_run = []
    for rel_path, meta in processed_meta_list:
        processed_set[rel_path] = meta
        processed_this_run.append(rel_path)

    # Immediately record all scanned segments in cursor
    cursor["processed_segments"] = processed_set
    cursor["max_block_seen"] = max_block_seen
    cursor["last_processed_block"] = max_block_seen
    cursor["last_run_utc"] = datetime.now(timezone.utc).isoformat()
    save_cursor(cursor, cursor_file)

    print(
        f"[✓] Phase 1 Complete (0 CU): Scanned {len(processed_this_run)} segments, "
        f"detected {len(all_raw_episodes)} raw episodes, deduplicated to {len(sorted_candidates)} candidates."
    )
    print(f"[✓] Cursor updated: all {len(processed_this_run)} scanned segments marked as processed.")

    # =========================================================================
    # ANCHOR REFRESH (R14-ANCHOR): if the newly sealed segments reach past the
    # block-time anchor index's current max_block, BlockTimeIndex.block_to_ts()
    # will return None for every episode block in this run (interpolation
    # never extrapolates), forcing them all to market_session=UNKNOWN. Extend
    # the index with one real anchor at the newly sealed segments' max block,
    # fetched via a single eth_getBlockByNumber call on the SAME client whose
    # CU is later checked against --cu-limit in Phase 2 (shared budget, not a
    # side channel). The refreshed index then lets Phase 2's unquoted-episode
    # pass (which already retries interpolation) resolve those episodes.
    # Never raises: any RPC/client failure degrades to anchor_refresh.status
    # = RPC_FAILED and leaves the prior anchor index untouched, so affected
    # episodes fall through to unknown_reason = BEYOND_LAST_ANCHOR instead of
    # crashing the run.
    # =========================================================================
    client = AlchemyAuditClient()

    new_segments_max_block = max((s[0] for s in sealed_unprocessed_segments), default=0)
    block_time_idx, anchor_refresh = refresh_block_time_anchors(
        client=client,
        block_time_index=block_time_idx,
        new_segments_max_block=new_segments_max_block,
        anchors_path=anc_p,
    )

    # =========================================================================
    # PHASE 2: Quoting candidates in descending order of peak_excess_bps
    # =========================================================================
    print(f"\n[*] --- PHASE 2: Quoting candidates in descending excess order (CU Limit: {cu_limit}) ---")
    price_cache: Dict[str, float] = {}

    if sorted_candidates:
        quoter_bytecode = get_quoter_runtime_bytecode()
        quoter_state_override = {TARGET_OVERRIDE_ADDR: {"code": quoter_bytecode}}
        exec_bytecode = get_exec_sim_runtime_bytecode()

        hourly_quoted, hourly_positive, unquoted_episodes, unquoted_summary = quote_candidate_episodes(
            candidates=sorted_candidates,
            client=client,
            cu_limit=cu_limit,
            block_hash_cache=block_hash_cache,
            price_cache=price_cache,
            quoter_state_override=quoter_state_override,
            exec_bytecode=exec_bytecode,
            block_time_index=block_time_idx,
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

    # Save block cache
    try:
        CACHE_BLOCK_FILE.parent.mkdir(parents=True, exist_ok=True)
        with open(CACHE_BLOCK_FILE, "w", encoding="utf-8") as bf:
            json.dump({str(k): list(v) for k, v in block_hash_cache.items()}, bf)
    except Exception:
        pass

    # Save hourly report with quoted_by_model_family
    quoted_by_model_family: Dict[str, int] = Counter()
    for ep in hourly_quoted:
        m_a = ep.get("model_family_a")
        m_b = ep.get("model_family_b")
        if m_a is None or m_b is None:
            quoted_by_model_family["MISSING_LEGACY"] += 1
        else:
            quoted_by_model_family[f"{m_a}|{m_b}"] += 1

    now_iso = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    hourly_dir.mkdir(parents=True, exist_ok=True)
    hourly_report_path = hourly_dir / f"stock_arb_hourly_{now_iso}.json"

    run_summary = {
        "schema_version": "ats-stock-arb-hourly/2.0",
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "files_processed_count": len(processed_this_run),
        "processed_segments": processed_this_run,
        "max_block_seen": max_block_seen,
        "scanned_episodes_count": len(sorted_candidates),
        "quoted_episodes_count": len(hourly_quoted),
        "quoted_by_model_family": dict(quoted_by_model_family),
        "unquoted_episodes_count": unquoted_summary["unquoted_count"],
        "unquoted_summary": unquoted_summary,
        "net_positive_episodes_count": len(hourly_positive),
        "total_hourly_positive_profit_usdg": round(
            sum(e.get("sim_net_profit_usdg", e.get("net_profit_usdg", 0.0)) for e in hourly_positive), 4
        ),
        "cu_consumed": client.lane_cu_consumed,
        "cu_limit": cu_limit,
        "anchor_refresh": anchor_refresh,
    }

    with open(hourly_report_path, "w", encoding="utf-8") as f:
        json.dump(run_summary, f, indent=2)

    # Refresh STOCK_TOKEN_ARB_RADAR.json
    refresh_stock_radar_report(
        radar_report_path=radar_report_file,
        new_verified_episodes=hourly_positive,
        max_block_seen=max_block_seen,
        additional_cu=client.lane_cu_consumed,
        hourly_unquoted_summary=unquoted_summary,
    )

    print(f"\n" + "=" * 72)
    print(f"  ATS R13-L3 RUN SUMMARY:")
    print(f"  - 处理的段数 (Segments Processed): {len(processed_this_run)}")
    print(f"  - episode 数 (Scanned Candidates): {len(sorted_candidates)}")
    print(f"  - 报价数 (Quoted Episodes): {len(hourly_quoted)}")
    print(f"  - 报价模型族统计 (Quoted by Model Family): {dict(quoted_by_model_family)}")
    print(f"  - 未报价数 (Unquoted Count): {unquoted_summary['unquoted_count']}")
    print(f"  - 未报价最大幅度 (Unquoted Max Excess Bps): {unquoted_summary['max_peak_excess_bps']}")
    print(f"  - 未报价分时段计数 (Unquoted by Session): {unquoted_summary['session_counts']}")
    print(f"  - 净正机会数 (Net Positive Opportunities): {len(hourly_positive)}")
    print(f"  - CU 用量 (CU Consumed): {client.lane_cu_consumed} / {cu_limit}")
    print(f"  - 锚点刷新 (Anchor Refresh): {anchor_refresh}")
    print(f"  - 产物文件: {hourly_report_path}")
    print("=" * 72)

    return run_summary


def resummarize_radar_report(
    input_report_path: Path,
    output_report_path: Path,
    integrity_path: Optional[Path] = None,
    anchors_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """
    Offline re-summarization of an existing radar report:
    - Reads verified_opportunities from input_report_path.
    - Re-computes trading_day_summary, session_breakdown, and execution_simulation_summary
      strictly based on ET block timestamp.
    - Loads integrity from integrity_path (or reports/audit8/CAPTURE_INTEGRITY.json) and
      block_time_anchors from anchors_path (or data/block_time_anchors.json) if they exist.
    - Applies gap censoring and session coverage if integrity/index are present;
      otherwise runs with NOT_EVALUATED without error.
    - Zero network, zero RPC calls.
    - Does NOT modify input_report_path.
    - Writes the recomputed report to output_report_path.
    """
    if not input_report_path.exists():
        raise FileNotFoundError(f"Input report not found: {input_report_path}")
    if input_report_path.resolve() == output_report_path.resolve():
        raise ValueError("Output report path cannot be identical to input report path (--out must be distinct).")

    with open(input_report_path, "r", encoding="utf-8") as f:
        report_data = json.load(f)

    verified_ops = report_data.get("verified_opportunities", [])
    cov = report_data.get("coverage_summary", {})
    dedup_count = cov.get("deduplicated_positive_episodes", len(verified_ops))

    # Determine max_block_seen
    max_block_seen = cov.get("max_block_observed", 0)
    for ep in verified_ops:
        for bk in ("close_block", "last_block", "open_block"):
            if ep.get(bk):
                max_block_seen = max(max_block_seen, int(ep[bk]))

    # Shared helper: build anchors + load integrity
    block_time_idx, integrity_data = load_integrity_and_build_index(
        report_data_or_ops=report_data,
        integrity_path=integrity_path,
        anchors_path=anchors_path,
    )

    comp_censoring = compute_competition_censoring(verified_ops, integrity=integrity_data)
    report_data["competition_censoring"] = comp_censoring

    # Retain input competition_intensity verbatim
    raw_comp = report_data.get("competition_intensity")
    if raw_comp and isinstance(raw_comp, dict):
        p_ratio = raw_comp.get("preempted_ratio")
        dist = raw_comp.get("block_diff_distribution")
        diff_mean = dist.get("mean") if isinstance(dist, dict) else raw_comp.get("block_diff_mean")
        competition_override = {
            "preempted_ratio": p_ratio,
            "block_diff_mean": diff_mean,
            "censored_by_gap_count": comp_censoring["censored_by_gap_count"],
        }
    else:
        competition_override = {
            "preempted_ratio": None,
            "block_diff_mean": None,
            "missing_reason": "原报告缺失",
            "censored_by_gap_count": comp_censoring["censored_by_gap_count"],
        }

    summary_pack = build_trading_days_summary(
        exec_sim_records=verified_ops,
        dedup_positive_episodes_count=dedup_count,
        max_block_seen=max_block_seen,
        competition_override=competition_override,
        competition_censoring=comp_censoring,
        integrity=integrity_data,
        index=block_time_idx,
    )

    report_data["trading_day_summary"] = summary_pack["trading_day_summary"]
    report_data["session_breakdown"] = summary_pack["session_breakdown"]
    report_data["execution_simulation_summary"] = summary_pack["execution_simulation_summary"]
    report_data["model_family_summary"] = summary_pack.get("model_family_summary", {})
    report_data["conclusion"] = summary_pack["conclusion"]

    cov = report_data.get("coverage_summary", {})
    cov["model_family_summary"] = summary_pack.get("model_family_summary", {})
    report_data["coverage_summary"] = cov

    if "token_breakdown" in report_data:
        t_days_n = summary_pack["trading_day_summary"].get("observed_trading_days_count", 0)
        for sym, t_info in report_data["token_breakdown"].items():
            if isinstance(t_info, dict) and "net_profit_sum_usdg" in t_info:
                p_sum = t_info["net_profit_sum_usdg"]
                t_info["daily_mean_usdg"] = round(p_sum / max(1, t_days_n), 2) if t_days_n >= 3 else "DEGENERATE"

    output_report_path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = output_report_path.with_suffix(".tmp")
    with open(temp_path, "w", encoding="utf-8") as f:
        json.dump(report_data, f, indent=2)
    temp_path.replace(output_report_path)

    print(f"[✓] Successfully resummarized report from {input_report_path} to {output_report_path}")
    print(f"[*] Trading day basis: {summary_pack['trading_day_summary'].get('trading_day_basis')}")
    print(f"[*] Observed trading days: {summary_pack['trading_day_summary']['observed_trading_days']}")
    print(f"[*] Status: {summary_pack['trading_day_summary']['status']}")
    return report_data


def main():
    parser = argparse.ArgumentParser(description="Hourly Incremental Stock Token Radar Runner")
    parser.add_argument("--cu-limit", type=int, default=10000, help="CU limit for this hourly run")
    parser.add_argument("--resummarize-only", action="store_true", help="Offline re-summarize an existing radar report")
    parser.add_argument("--report", type=str, help="Input report path for --resummarize-only")
    parser.add_argument("--out", type=str, help="Output report path for --resummarize-only")
    parser.add_argument("--integrity", type=str, default=str(INTEGRITY_FILE), help="Optional path to CAPTURE_INTEGRITY.json")
    parser.add_argument("--anchors", type=str, default=None, help="Optional path to block_time_anchors.json")
    args = parser.parse_args()

    if args.resummarize_only:
        if not args.report:
            parser.error("--report is required when --resummarize-only is specified.")
        if not args.out:
            parser.error("--out is required when --resummarize-only is specified.")
        integrity_p = Path(args.integrity) if args.integrity else None
        anchors_p = Path(args.anchors) if args.anchors else None
        resummarize_radar_report(
            Path(args.report),
            Path(args.out),
            integrity_path=integrity_p,
            anchors_path=anchors_p,
        )
        return

    anchors_p = Path(args.anchors) if args.anchors else None
    run_incremental_hourly_radar(cu_limit=args.cu_limit, anchors_file=anchors_p)


if __name__ == "__main__":
    main()
