#!/usr/bin/env python3
"""
tools/test_coverage_aware_days.py: Hermetic tests for R14-COV (Coverage-aware days & gap censoring).
Strictly complies with SPEC.md:
- Fixtures are small, explicitly constructed intervals and anchors.
- No fabricated "realistic" numbers or conclusions written into tests.
- Zero network, Zero RPC.

Requirements tested:
a) BlockTimeIndex interpolation and out-of-bounds None.
b) DST switch AFTER_HOURS window conversion (EDT vs EST).
c) Fully covered day with 0 opportunities counts as eligible trading day with 0 profit.
d) Day with AFTER_HOURS window in a gap enters insufficient_coverage_days and excluded from n.
e) Gap-crossing episode is censored from block_diff distribution, uncensored preserved.
f) scan_sealed_segments uses log.blockTimestamp on block timestamp cache miss.
g) Missing integrity/index outputs NOT_EVALUATED and matches status quo.
h) block_time_index CLI on tmp_path: input sha256 unchanged, only --out and --cursor written.
"""

from __future__ import annotations

from datetime import datetime, time as dt_time, timedelta, timezone
import hashlib
import json
from pathlib import Path
import subprocess
import sys
from typing import Any, Dict, List, Tuple
from zoneinfo import ZoneInfo

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools.block_time_index import (
    BlockTimeIndex,
    build_anchors,
    compute_fit_check,
    extract_anchors_from_radar_report,
    load_anchors_from_file,
    load_integrity_and_build_index,
    merge_anchors,
)
from tools.stock_arb_hourly import (
    refresh_stock_radar_report,
    resummarize_radar_report,
    scan_sealed_segments,
)
from tools.stock_token_radar_engine import (
    build_trading_days_summary,
    compute_competition_censoring,
    evaluate_competition_censoring,
    is_episode_crossing_gap,
    session_coverage,
)


def compute_file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()


# -------------------------------------------------------------------------
# Test a: BlockTimeIndex interpolation & out-of-bounds None
# -------------------------------------------------------------------------
def test_case_a_block_time_index_interpolation_and_bounds():
    """a) BlockTimeIndex 插值与区间外返回 None."""
    anchors = [(1000, 100.0), (2000, 200.0), (3000, 300.0)]
    index = BlockTimeIndex(anchors)

    # Exact matches
    assert index.block_to_ts(1000) == 100.0
    assert index.block_to_ts(2000) == 200.0
    assert index.block_to_ts(3000) == 300.0

    # Linear interpolation inside range
    assert index.block_to_ts(1500) == 150.0
    assert index.block_to_ts(2500) == 250.0

    # Out of range -> returns None (no extrapolation)
    assert index.block_to_ts(999) is None
    assert index.block_to_ts(3001) is None

    # Reverse ts_to_block
    assert index.ts_to_block(100.0) == 1000
    assert index.ts_to_block(200.0) == 2000
    assert index.ts_to_block(300.0) == 3000
    assert index.ts_to_block(150.0) == 1500
    assert index.ts_to_block(250.0) == 2500

    # Reverse out of range -> returns None
    assert index.ts_to_block(99.0) is None
    assert index.ts_to_block(301.0) is None


# -------------------------------------------------------------------------
# Test b: DST switch AFTER_HOURS window conversion (EDT vs EST)
# -------------------------------------------------------------------------
def test_case_b_dst_switch_after_hours_window():
    """b) 夏令时切换日的 AFTER_HOURS 窗口换算正确（EDT/EST 各一例）."""
    et_tz = ZoneInfo("America/New_York")

    # 1. EDT (Summer time, UTC-4): 2026-06-15 (Monday)
    # 16:00 ET = 20:00 UTC; 20:00 ET = 24:00 UTC (00:00 UTC next day)
    edt_dt_start = datetime(2026, 6, 15, 16, 0, 0, tzinfo=et_tz)
    edt_dt_end = datetime(2026, 6, 15, 20, 0, 0, tzinfo=et_tz)
    assert edt_dt_start.astimezone(timezone.utc).hour == 20
    assert edt_dt_end.astimezone(timezone.utc).hour == 0

    edt_ts_start = edt_dt_start.timestamp()
    edt_ts_end = edt_dt_end.timestamp()
    assert edt_ts_end - edt_ts_start == 14400.0  # exactly 4 hours

    # 2. EST (Standard time, UTC-5): 2026-01-15 (Thursday)
    # 16:00 ET = 21:00 UTC; 20:00 ET = 01:00 UTC next day
    est_dt_start = datetime(2026, 1, 15, 16, 0, 0, tzinfo=et_tz)
    est_dt_end = datetime(2026, 1, 15, 20, 0, 0, tzinfo=et_tz)
    assert est_dt_start.astimezone(timezone.utc).hour == 21
    assert est_dt_end.astimezone(timezone.utc).hour == 1

    est_ts_start = est_dt_start.timestamp()
    est_ts_end = est_dt_end.timestamp()
    assert est_ts_end - est_ts_start == 14400.0  # exactly 4 hours

    # Construct index covering both periods: 1 block per second
    anchors = [
        (100000, est_ts_start),
        (114400, est_ts_end),
        (200000, edt_ts_start),
        (214400, edt_ts_end),
    ]
    idx = BlockTimeIndex(anchors)

    integrity = {
        "covered_intervals": [
            {"start_block": 100000, "end_block": 114400},
            {"start_block": 200000, "end_block": 214400},
        ]
    }

    cov_est = session_coverage("2026-01-15", "AFTER_HOURS", integrity, idx)
    assert cov_est["window_start_block"] == 100000
    assert cov_est["window_end_block"] == 114400
    assert cov_est["coverage_ratio"] == 1.0
    assert "21:00:00" in cov_est["window_start_utc"]

    cov_edt = session_coverage("2026-06-15", "AFTER_HOURS", integrity, idx)
    assert cov_edt["window_start_block"] == 200000
    assert cov_edt["window_end_block"] == 214400
    assert cov_edt["coverage_ratio"] == 1.0
    assert "20:00:00" in cov_edt["window_start_utc"]


# -------------------------------------------------------------------------
# Test c: Fully covered day without opportunities is eligible with 0 profit
# -------------------------------------------------------------------------
def test_case_c_covered_day_without_opportunities_is_eligible():
    """c) 覆盖完整但无机会的交易日被计为有效日且盘后利润 0."""
    et_tz = ZoneInfo("America/New_York")
    # Mon 2026-09-21 and Tue 2026-09-22
    dt_mon_start = datetime(2026, 9, 21, 16, 0, 0, tzinfo=et_tz)
    dt_mon_end = datetime(2026, 9, 21, 20, 0, 0, tzinfo=et_tz)
    dt_tue_start = datetime(2026, 9, 22, 16, 0, 0, tzinfo=et_tz)
    dt_tue_end = datetime(2026, 9, 22, 20, 0, 0, tzinfo=et_tz)

    anchors = [
        (1000, dt_mon_start.timestamp()),
        (2000, dt_mon_end.timestamp()),
        (3000, dt_tue_start.timestamp()),
        (4000, dt_tue_end.timestamp()),
    ]
    idx = BlockTimeIndex(anchors)

    integrity = {
        "earliest_block": 1000,
        "latest_durable_block": 4000,
        "covered_intervals": [
            {"start_block": 1000, "end_block": 2000},
            {"start_block": 3000, "end_block": 4000},
        ],
        "gaps": [],
    }

    # Only Monday has an opportunity; Tuesday has ZERO opportunities
    ops = [
        {
            "episode_id": "ep-mon",
            "block_timestamp": int(dt_mon_start.timestamp() + 1800),  # Monday AFTER_HOURS
            "open_block": 1500,
            "close_block": 1510,
            "sim_success": True,
            "sim_net_profit_usdg": 50.0,
        }
    ]

    summary = build_trading_days_summary(ops, integrity=integrity, index=idx)
    td = summary["trading_day_summary"]

    assert td["coverage_basis"] == "CAPTURE_INTEGRITY_BLOCKS"
    assert "2026-09-21" in td["eligible_trading_days"]
    assert "2026-09-22" in td["eligible_trading_days"]
    assert td["eligible_trading_days_count"] == 2

    # Tuesday has 0 USDG profit recorded as valid data
    assert td["daily_totals"]["2026-09-22"]["after_hours_profit_usdg"] == 0.0
    assert td["daily_totals"]["2026-09-21"]["after_hours_profit_usdg"] == 50.0

    # Distribution includes 0.0
    dist = td["after_hours_distribution"]
    assert dist["min"] == 0.0
    assert dist["max"] == 50.0
    assert dist["mean"] == 25.0


# -------------------------------------------------------------------------
# Test d: Day falling in gap enters insufficient_coverage_days, excluded from n
# -------------------------------------------------------------------------
def test_case_d_gap_day_enters_insufficient_coverage():
    """d) 盘后窗口落在 gap 里的交易日进入 insufficient_coverage_days、不计入 n."""
    et_tz = ZoneInfo("America/New_York")
    dt_mon_start = datetime(2026, 9, 21, 16, 0, 0, tzinfo=et_tz)
    dt_mon_end = datetime(2026, 9, 21, 20, 0, 0, tzinfo=et_tz)
    dt_tue_start = datetime(2026, 9, 22, 16, 0, 0, tzinfo=et_tz)
    dt_tue_end = datetime(2026, 9, 22, 20, 0, 0, tzinfo=et_tz)

    anchors = [
        (1000, dt_mon_start.timestamp()),
        (2000, dt_mon_end.timestamp()),
        (3000, dt_tue_start.timestamp()),
        (4000, dt_tue_end.timestamp()),
    ]
    idx = BlockTimeIndex(anchors)

    # Monday covered, Tuesday is in a GAP
    integrity = {
        "earliest_block": 1000,
        "latest_durable_block": 4000,
        "covered_intervals": [
            {"start_block": 1000, "end_block": 2000},
        ],
        "gaps": [
            {"gap_index": 1, "start_block": 2001, "end_block": 4500},
        ],
    }

    summary = build_trading_days_summary([], integrity=integrity, index=idx)
    td = summary["trading_day_summary"]

    assert td["eligible_trading_days"] == ["2026-09-21"]
    assert td["eligible_trading_days_count"] == 1
    assert td["status"] == "DEGENERATE"  # n=1 < 3

    insufficient_days = [d["trading_day"] for d in td["insufficient_coverage_days"]]
    assert "2026-09-22" in insufficient_days

    tue_entry = next(d for d in td["insufficient_coverage_days"] if d["trading_day"] == "2026-09-22")
    assert tue_entry["coverage_ratio"] == 0.0


# -------------------------------------------------------------------------
# Test e: Gap crossing episode is censored from competition intensity
# -------------------------------------------------------------------------
def test_case_e_gap_crossing_episode_censored():
    """e) 跨 gap 的 episode 被删失、不进入 block_diff 分布，未跨 gap 的保留."""
    integrity = {
        "gaps": [
            {"gap_index": 1, "start_block": 5000, "end_block": 6000},
        ]
    }

    # ep1: open 4000, close 4020 (diff=20) -> inside covered block, no gap intersection
    # ep2: open 4800, close 6500 (diff=1700) -> crosses gap [5000, 6000]
    records = [
        {
            "episode_id": "ep-clean-01",
            "open_block": 4000,
            "close_block": 4020,
            "sim_success": True,
            "sim_net_profit_usdg": 10.0,
            "preempted": False,
        },
        {
            "episode_id": "ep-gap-crossing-02",
            "open_block": 4800,
            "close_block": 6500,
            "sim_success": True,
            "sim_net_profit_usdg": 15.0,
            "preempted": True,
        },
    ]

    res = evaluate_competition_censoring(records, integrity=integrity)
    assert res["censoring"] == "APPLIED"
    assert res["censored_by_gap_count"] == 1
    assert "ep-gap-crossing-02" in res["censored_episode_ids"]

    # Only ep1 entered block_diffs
    assert res["block_diffs"] == [20]
    assert res["block_diff_distribution"]["mean"] == 20.0
    assert res["preempted_count"] == 0
    assert res["analyzed_positive_opportunities"] == 1


# -------------------------------------------------------------------------
# Test f: scan_sealed_segments uses log.blockTimestamp on cache miss
# -------------------------------------------------------------------------
def test_case_f_scan_sealed_segments_uses_log_timestamp(tmp_path: Path):
    """f) scan_sealed_segments 在缓存未命中时使用 log.blockTimestamp."""
    pool_a = "0x" + "11" * 20
    pool_b = "0x" + "22" * 20
    pair = ("token0", "token1")
    swap_topic = "0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67"

    # Unix timestamp for 2026-09-23 17:00 ET (AFTER_HOURS)
    # 17:00 ET = 21:00 UTC = 1790197200
    ts_after_hours = 1790197200
    ts_hex = hex(ts_after_hours)

    sqrt_p_a = hex(int(1.0 * (2**96)))[2:].zfill(64)
    data_a = "0x" + "0" * 128 + sqrt_p_a

    sqrt_p_b = hex(int(1.10 * (2**96)))[2:].zfill(64)
    data_b = "0x" + "0" * 128 + sqrt_p_b

    seg_file = tmp_path / "segment_000000.jsonl"
    line1 = json.dumps({
        "method": "eth_getLogs",
        "payload_json": {
            "result": [{
                "address": pool_a,
                "topics": [swap_topic],
                "data": data_a,
                "blockNumber": hex(70000001),
                "blockTimestamp": ts_hex,
                "transactionHash": "0xabc1",
            }]
        }
    })
    line2 = json.dumps({
        "method": "eth_getLogs",
        "payload_json": {
            "result": [{
                "address": pool_b,
                "topics": [swap_topic],
                "data": data_b,
                "blockNumber": hex(70000002),
                "blockTimestamp": ts_hex,
                "transactionHash": "0xabc2",
            }]
        }
    })
    seg_file.write_text(line1 + "\n" + line2 + "\n")

    sealed_segments = [(70000002, seg_file, "rel/segment_000000.jsonl", {"byte_size": seg_file.stat().st_size})]
    monitored = {pool_a, pool_b}
    pool_to_p = {pool_a: pair, pool_b: pair}
    pair_to_p = {pair: [pool_a, pool_b]}
    fees = {pool_a: 5.0, pool_b: 5.0}

    # Pass empty block_hash_cache to force cache miss
    raw_eps, candidates, _, _ = scan_sealed_segments(
        sealed_segments=sealed_segments,
        monitored_pools=monitored,
        pool_to_pair=pool_to_p,
        pair_to_pools=pair_to_p,
        pool_fees=fees,
        stock_tokens={},
        resolved_pools={},
        initial_max_block=0,
        block_hash_cache={},
    )

    assert len(candidates) >= 1
    cand = candidates[0]
    # Successfully parsed from log.blockTimestamp
    assert cand["market_session"] == "AFTER_HOURS"
    assert cand["open_date"] == "2026-09-23"


# -------------------------------------------------------------------------
# Test g: Missing integrity/index outputs NOT_EVALUATED and matches status quo
# -------------------------------------------------------------------------
def test_case_g_not_evaluated_when_integrity_or_index_missing():
    """g) 不提供 integrity/index 时输出 NOT_EVALUATED 且与旧行为一致."""
    ts_sep23 = int(datetime(2026, 9, 23, 21, 0, 0, tzinfo=timezone.utc).timestamp())  # 17:00 ET
    records = [
        {
            "episode_id": "ep-01",
            "block_timestamp": ts_sep23,
            "sim_success": True,
            "sim_net_profit_usdg": 10.0,
        }
    ]

    summary = build_trading_days_summary(records, integrity=None, index=None)
    td = summary["trading_day_summary"]

    assert td["coverage_basis"] == "NOT_EVALUATED"
    assert td["trading_day_basis"] == "ET_BLOCK_TIME"
    assert td["observed_trading_days"] == ["2026-09-23"]
    assert td["status"] == "DEGENERATE"  # n=1 < 3


# -------------------------------------------------------------------------
# Test h: block_time_index CLI on tmp_path: input sha256 unchanged, only out/cursor written
# -------------------------------------------------------------------------
def test_case_h_block_time_index_cli_immutability(tmp_path: Path):
    """h) block_time_index CLI 在 tmp_path 上对小样本运行，输入文件 sha256 不变，只写 --out/--cursor."""
    raw_dir = tmp_path / "raw"
    run_dir = raw_dir / "overnight-w0001"
    run_dir.mkdir(parents=True)

    seg_file = run_dir / "segment_000000.jsonl"
    lines = []
    base_ts = 1790000000
    for i in range(10):
        lines.append(json.dumps({
            "blockNumber": hex(70000000 + i * 100),
            "blockTimestamp": hex(base_ts + i * 10),
        }))
    seg_file.write_text("\n".join(lines) + "\n")

    manifest_file = run_dir / "MANIFEST.json"
    manifest_file.write_text(json.dumps([{"file_name": "segment_000000.jsonl", "sealed": True}]))

    initial_seg_sha = compute_file_sha256(seg_file)
    initial_man_sha = compute_file_sha256(manifest_file)

    out_file = tmp_path / "out" / "anchors.json"
    cursor_file = tmp_path / "out" / "anchors.cursor.json"

    cmd = [
        sys.executable,
        str(ROOT / "tools" / "block_time_index.py"),
        "--raw-dir",
        str(raw_dir),
        "--out",
        str(out_file),
        "--cursor",
        str(cursor_file),
        "--step-blocks",
        "50",
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    assert proc.returncode == 0, f"CLI failed: {proc.stderr}"

    # Verify input files unchanged
    assert compute_file_sha256(seg_file) == initial_seg_sha
    assert compute_file_sha256(manifest_file) == initial_man_sha

    # Verify outputs
    assert out_file.is_file()
    assert cursor_file.is_file()

    with open(out_file, "r", encoding="utf-8") as f:
        out_data = json.load(f)

    assert out_data["total_anchors_count"] > 0
    assert "fit_check" in out_data
    assert out_data["fit_check"]["fit_status"] in ("VALID", "DEGENERATE")


# -------------------------------------------------------------------------
# Test i: Anchor merging, deduplication, and sorting (Round 2)
# -------------------------------------------------------------------------
def test_anchor_merging_and_deduplication(tmp_path: Path):
    """6a) 锚点合并去重：多源合并去重并严格按块号升序排列."""
    radar_report = {
        "verified_opportunities": [
            {"open_block": 1000, "block_timestamp": 100},
            {"open_block": 2000, "block_timestamp": 200},
            {"open_block": 2000, "block_timestamp": 200},  # duplicate
        ]
    }
    anchors_file_data = [(1500, 150), (2000, 200)]  # overlap with radar
    log_anchors = [(500, 50), (1000, 100)]  # overlap with radar

    radar_anchors = extract_anchors_from_radar_report(radar_report)
    assert len(radar_anchors) == 2
    assert radar_anchors == [(1000, 100), (2000, 200)]

    merged = merge_anchors(radar_anchors, anchors_file_data, log_anchors)
    expected = [(500, 50), (1000, 100), (1500, 150), (2000, 200)]
    assert merged == expected

    # Test via CLI --radar-report
    radar_file = tmp_path / "radar.json"
    radar_file.write_text(json.dumps(radar_report))
    out_file = tmp_path / "out_anchors.json"

    cmd = [
        sys.executable,
        str(ROOT / "tools" / "block_time_index.py"),
        "--radar-report",
        str(radar_file),
        "--out",
        str(out_file),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    assert proc.returncode == 0, f"CLI failed: {proc.stderr}"
    assert out_file.is_file()
    with open(out_file, "r", encoding="utf-8") as f:
        out_json = json.load(f)
    assert out_json["total_anchors_count"] == 2
    assert [tuple(a) for a in out_json["anchors"]] == [(1000, 100), (2000, 200)]


# -------------------------------------------------------------------------
# Test j: blockTimestamp=0 and invalid timestamps ignored (Round 2)
# -------------------------------------------------------------------------
def test_block_timestamp_zero_ignored(tmp_path: Path):
    """6b) blockTimestamp=0 被忽略."""
    radar_data = {
        "verified_opportunities": [
            {"open_block": 1000, "block_timestamp": 0},        # 0 ignored
            {"open_block": 1001, "block_timestamp": "0x0"},    # hex 0 ignored
            {"open_block": 1002, "block_timestamp": -1},       # negative ignored
            {"open_block": 1003, "block_timestamp": None},     # None ignored
            {"open_block": 2000, "block_timestamp": 200},      # valid positive
        ]
    }
    extracted = extract_anchors_from_radar_report(radar_data)
    assert extracted == [(2000, 200)]

    # In log segment files
    seg_file = tmp_path / "seg_zero.jsonl"
    lines = [
        json.dumps({"blockNumber": "0x100", "blockTimestamp": "0x0"}),
        json.dumps({"blockNumber": "0x101", "blockTimestamp": "0"}),
        json.dumps({"blockNumber": "0x102", "blockTimestamp": hex(0)}),
        json.dumps({"blockNumber": "0x103", "blockTimestamp": hex(1790000000)}),
    ]
    seg_file.write_text("\n".join(lines) + "\n")
    seg_anchors = build_anchors([seg_file])
    assert seg_anchors == [(int("0x103", 16), 1790000000)]

    # In merge_anchors
    merged = merge_anchors([(500, 0), (600, -10), (700, 70)])
    assert merged == [(700, 70)]


# -------------------------------------------------------------------------
# Test k: fit_check threshold parameterization and min_anchors (Round 2)
# -------------------------------------------------------------------------
def test_fit_check_threshold_parameterization():
    """6c) fit 门槛参数生效；锚点数 < 10 标 DEGENERATE；输出包含门槛值."""
    # 1. Test max_error_threshold_seconds parameterization with n >= 10
    # Construct 11 anchors where point index 5 has an error of ~15.0 seconds
    anchors_11 = []
    base_b = 10000
    base_ts = 1000.0
    for i in range(11):
        b = base_b + i * 100
        ts = base_ts + i * 10.0
        if i == 5:
            ts += 15.0  # LOOCV error will be 15.0s
        anchors_11.append((b, ts))

    # With default threshold = 60.0s -> VALID
    res_60 = compute_fit_check(anchors_11, k=1, max_error_threshold_seconds=60.0, min_anchors_threshold=10)
    assert res_60["fit_status"] == "VALID"
    assert res_60["max_error_threshold_seconds"] == 60.0
    assert res_60["min_anchors_threshold"] == 10
    assert res_60["max_error_seconds"] == 15.0
    assert res_60["fit_degenerate_reason"] is None

    # With strict threshold = 10.0s -> DEGENERATE
    res_10 = compute_fit_check(anchors_11, k=1, max_error_threshold_seconds=10.0, min_anchors_threshold=10)
    assert res_10["fit_status"] == "DEGENERATE"
    assert res_10["max_error_threshold_seconds"] == 10.0
    assert "10.0s" in res_10["fit_degenerate_reason"]

    # 2. Test min_anchors_threshold: n = 5 < 10 -> DEGENERATE even if error is 0.0
    anchors_5 = [(1000 + i * 100, 100.0 + i * 10.0) for i in range(5)]
    res_small = compute_fit_check(anchors_5, k=1, max_error_threshold_seconds=60.0, min_anchors_threshold=10)
    assert res_small["fit_status"] == "DEGENERATE"
    assert res_small["min_anchors_threshold"] == 10
    assert "n=5 < 10" in res_small["fit_degenerate_reason"]

    # If min_anchors_threshold is lowered to 3 -> VALID
    res_small_allowed = compute_fit_check(anchors_5, k=1, max_error_threshold_seconds=60.0, min_anchors_threshold=3)
    assert res_small_allowed["fit_status"] == "VALID"


# -------------------------------------------------------------------------
# Test l: Competition censoring without integrity matches legacy formula (Round 2)
# -------------------------------------------------------------------------
def test_competition_censoring_without_integrity_matches_legacy_formula():
    """4 & 6d) 无 integrity 时 evaluate_competition_censoring 的 block_diffs 与 preempted_count 与旧公式逐条相同."""
    # Synthetic records with various edge cases
    test_records = [
        {"open_block": 100, "close_block": 101, "closer_realized_profit_usdg": 0.0},     # diff=1 <= 2 (preempted)
        {"open_block": 200, "close_block": 202, "closer_realized_profit_usdg": 0.0},     # diff=2 <= 2 (preempted)
        {"open_block": 300, "close_block": 310, "closer_realized_profit_usdg": 5.25},    # diff=10 > 2, profit > 0 (preempted)
        {"open_block": 400, "close_block": 450, "closer_realized_profit_usdg": 0.0},     # diff=50 > 2, profit = 0 (not preempted)
        {"open_block": 500, "close_block": 520, "closer_realized_profit_usdg": -2.0},    # diff=20 > 2, profit < 0 (not preempted)
        {"open_block": 600, "close_block": None},                                         # incomplete (skipped)
        {"open_block": None, "close_block": 700},                                         # incomplete (skipped)
    ]

    # Legacy formula from refresh_stock_radar_report:
    legacy_diffs = []
    legacy_preempted = 0
    for ep in test_records:
        if ep.get("close_block") and ep.get("open_block"):
            diff = max(0, ep["close_block"] - ep["open_block"])
            legacy_diffs.append(diff)
            if diff <= 2 or ep.get("closer_realized_profit_usdg", 0) > 0:
                legacy_preempted += 1

    # evaluate_competition_censoring without integrity
    eval_res = evaluate_competition_censoring(test_records, integrity=None)
    assert eval_res["censoring"] == "NOT_EVALUATED"
    assert eval_res["block_diffs"] == legacy_diffs
    assert eval_res["preempted_count"] == legacy_preempted
    assert eval_res["analyzed_positive_opportunities"] == len(legacy_diffs)
    assert eval_res["censored_by_gap_count"] == 0
    assert eval_res["censored_episode_ids"] == []

    # Also test on real STOCK_TOKEN_ARB_RADAR.json if present
    radar_path = ROOT.parent / "STOCK_TOKEN_ARB_RADAR.json"
    if radar_path.is_file():
        with open(radar_path, "r", encoding="utf-8") as rf:
            real_data = json.load(rf)
        real_vops = real_data.get("verified_opportunities", [])

        real_legacy_diffs = []
        real_legacy_preempted = 0
        for ep in real_vops:
            if ep.get("close_block") and ep.get("open_block"):
                diff = max(0, ep["close_block"] - ep["open_block"])
                real_legacy_diffs.append(diff)
                if diff <= 2 or ep.get("closer_realized_profit_usdg", 0) > 0:
                    real_legacy_preempted += 1

        real_eval_res = evaluate_competition_censoring(real_vops, integrity=None)
        assert real_eval_res["block_diffs"] == real_legacy_diffs
        assert real_eval_res["preempted_count"] == real_legacy_preempted
        assert real_eval_res["analyzed_positive_opportunities"] == len(real_legacy_diffs)
        # Real dataset has 23 opportunities with close_block, 12 preempted
        assert len(real_eval_res["block_diffs"]) == 23
        assert real_eval_res["preempted_count"] == 12


# -------------------------------------------------------------------------
# Test m: resummarize outputs competition_intensity == input (Round 3 Requirement 3a)
# -------------------------------------------------------------------------
def test_resummarize_preserves_competition_intensity_identical_to_input(tmp_path: Path):
    """3a) resummarize 输出 competition_intensity == 输入."""
    in_file = tmp_path / "in_report.json"
    out_file = tmp_path / "out_report.json"

    custom_comp = {
        "analyzed_positive_opportunities": 24,
        "preempted_count": 18,
        "preempted_ratio": 0.75,
        "preempted_percentage": "75.00%",
        "block_diff_distribution": {
            "min": 1,
            "p50": 1.5,
            "p90": 26016.2,
            "max": 806980,
            "mean": 36901.416667,
        },
        "top_10_closers": [{"closer_address": "0xabc", "closed_count": 5}],
    }
    input_report = {
        "schema_version": "ats-stock-token-arb-radar/1.0",
        "verified_opportunities": [
            {
                "episode_id": "ep-100",
                "open_block": 1000,
                "close_block": 1010,
                "block_timestamp": 1790197200,
                "sim_success": True,
                "sim_net_profit_usdg": 15.0,
            }
        ],
        "competition_intensity": custom_comp,
    }
    in_file.write_text(json.dumps(input_report, indent=2))

    res = resummarize_radar_report(in_file, out_file, integrity_path=tmp_path / "missing_integrity.json")

    assert out_file.is_file()
    with open(out_file, "r", encoding="utf-8") as f:
        out_data = json.load(f)

    # competition_intensity strictly preserved verbatim
    assert out_data["competition_intensity"] == custom_comp
    assert out_data["competition_intensity"] == input_report["competition_intensity"]
    # New competition_censoring field present
    assert "competition_censoring" in out_data
    assert out_data["competition_censoring"]["censoring"] == "NOT_EVALUATED"


# -------------------------------------------------------------------------
# Test n: Constructed data eligible days correct with integrity + report anchors (Round 3 Requirement 3b)
# -------------------------------------------------------------------------
def test_constructed_data_eligible_days_with_integrity_and_report_anchors(tmp_path: Path):
    """3b) 提供 integrity + 报告内锚点时，构造数据下有效日数正确."""
    et_tz = ZoneInfo("America/New_York")
    # Mon 2026-09-21 and Tue 2026-09-22
    dt_mon_start = datetime(2026, 9, 21, 16, 0, 0, tzinfo=et_tz)
    dt_mon_end = datetime(2026, 9, 21, 20, 0, 0, tzinfo=et_tz)
    dt_tue_start = datetime(2026, 9, 22, 16, 0, 0, tzinfo=et_tz)
    dt_tue_end = datetime(2026, 9, 22, 20, 0, 0, tzinfo=et_tz)

    mon_start_ts = int(dt_mon_start.timestamp())
    mon_end_ts = int(dt_mon_end.timestamp())
    tue_start_ts = int(dt_tue_start.timestamp())
    tue_end_ts = int(dt_tue_end.timestamp())

    # Build report with verified opportunities providing anchors
    in_file = tmp_path / "in_report_cov.json"
    out_file = tmp_path / "out_report_cov.json"
    integrity_file = tmp_path / "integrity.json"

    integrity_data = {
        "earliest_block": 100000,
        "latest_durable_block": 214400,
        "covered_intervals": [
            # Monday AFTER_HOURS 100% covered
            {"start_block": 100000, "end_block": 114400},
            # Tuesday AFTER_HOURS only 50% covered (7200 / 14400)
            {"start_block": 200000, "end_block": 207200},
        ],
        "gaps": [
            {"gap_index": 1, "start_block": 207201, "end_block": 220000},
        ],
    }
    integrity_file.write_text(json.dumps(integrity_data, indent=2))

    report_data = {
        "schema_version": "ats-stock-token-arb-radar/1.0",
        "verified_opportunities": [
            {"episode_id": "ep-mon-start", "open_block": 100000, "close_block": 100010, "block_timestamp": mon_start_ts, "sim_success": True, "sim_net_profit_usdg": 10.0},
            {"episode_id": "ep-mon-end", "open_block": 114400, "close_block": 114405, "block_timestamp": mon_end_ts, "sim_success": True, "sim_net_profit_usdg": 20.0},
            {"episode_id": "ep-tue-start", "open_block": 200000, "close_block": 200010, "block_timestamp": tue_start_ts, "sim_success": True, "sim_net_profit_usdg": 5.0},
            {"episode_id": "ep-tue-end", "open_block": 214400, "close_block": 214410, "block_timestamp": tue_end_ts, "sim_success": True, "sim_net_profit_usdg": 5.0},
        ],
        "competition_intensity": {"analyzed_positive_opportunities": 4, "preempted_ratio": 0.5, "block_diff_distribution": {"mean": 8.0}},
    }
    in_file.write_text(json.dumps(report_data, indent=2))

    out_data = resummarize_radar_report(in_file, out_file, integrity_path=integrity_file)
    tds = out_data["trading_day_summary"]

    assert tds["coverage_basis"] == "CAPTURE_INTEGRITY_BLOCKS"
    assert tds["eligible_trading_days"] == ["2026-09-21"]
    assert tds["eligible_trading_days_count"] == 1
    assert tds["per_day_after_hours_coverage"]["2026-09-21"] == 1.0
    assert tds["per_day_after_hours_coverage"]["2026-09-22"] == pytest.approx(0.5, abs=1e-3)
    insufficient_days = [d["trading_day"] for d in tds["insufficient_coverage_days"]]
    assert "2026-09-22" in insufficient_days
    assert out_data["competition_censoring"]["censoring"] == "CAPTURE_INTEGRITY_BLOCKS"


# -------------------------------------------------------------------------
# Test o: Missing integrity runs as NOT_EVALUATED without error (Round 3 Requirement 3c)
# -------------------------------------------------------------------------
def test_missing_integrity_runs_as_not_evaluated_without_error(tmp_path: Path):
    """3c) 缺 integrity 文件时 coverage_basis=="NOT_EVALUATED" 且不报错."""
    in_file = tmp_path / "in_report_missing_int.json"
    out_file = tmp_path / "out_report_missing_int.json"
    missing_file = tmp_path / "nonexistent" / "CAPTURE_INTEGRITY.json"

    report_data = {
        "schema_version": "ats-stock-token-arb-radar/1.0",
        "verified_opportunities": [
            {"open_block": 1000, "close_block": 1010, "block_timestamp": 1790197200, "sim_success": True, "sim_net_profit_usdg": 10.0}
        ],
        "competition_intensity": {"analyzed": 1, "preempted_ratio": 1.0},
    }
    in_file.write_text(json.dumps(report_data))

    out_data = resummarize_radar_report(in_file, out_file, integrity_path=missing_file)
    tds = out_data["trading_day_summary"]

    assert tds["coverage_basis"] == "NOT_EVALUATED"
    assert out_data["competition_censoring"]["censoring"] == "NOT_EVALUATED"
    assert out_data["competition_censoring"]["censored_by_gap_count"] == 0


# -------------------------------------------------------------------------
# Test p: hourly refresh does not rewrite competition_intensity (Round 3 Requirement 3d)
# -------------------------------------------------------------------------
def test_hourly_refresh_does_not_rewrite_competition_intensity(tmp_path: Path):
    """3d) hourly refresh 路径不改写 competition_intensity."""
    radar_file = tmp_path / "radar_report.json"
    orig_comp = {
        "analyzed_positive_opportunities": 24,
        "preempted_count": 18,
        "preempted_ratio": 0.75,
        "preempted_percentage": "75.00%",
        "block_diff_distribution": {
            "min": 1,
            "p50": 1.5,
            "p90": 26016.2,
            "max": 806980,
            "mean": 36901.416667,
        },
        "preserved_field": "do_not_touch",
    }
    initial_report = {
        "schema_version": "ats-stock-token-arb-radar/1.0",
        "status": "COMPLETED",
        "verified_opportunities": [],
        "competition_intensity": orig_comp,
    }
    radar_file.write_text(json.dumps(initial_report, indent=2))

    new_episodes = [
        {
            "open_block": 50000,
            "close_block": 50010,
            "block_timestamp": 1790197200,
            "sim_success": True,
            "sim_net_profit_usdg": 30.0,
            "pool_a": "0x1111",
            "pool_b": "0x2222",
        }
    ]

    refreshed = refresh_stock_radar_report(
        radar_report_path=radar_file,
        new_verified_episodes=new_episodes,
        max_block_seen=60000,
        integrity_path=tmp_path / "missing_integrity.json",
    )

    assert refreshed["competition_intensity"] == orig_comp
    assert refreshed["competition_intensity"]["preserved_field"] == "do_not_touch"
    assert "competition_censoring" in refreshed
