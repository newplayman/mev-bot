"""
tools/test_et_trading_day.py: Hermetic test suite for R14-ET US Eastern Block-Time Trading Day Bucketing
Strictly adheres to SPEC.md and COMMON_RULES_CN.md:
- Tests et_trading_day public function with zoneinfo.
- Tests US Eastern market session classification from block timestamp.
- Tests case a: 2026-09-23 20:44 UTC -> 2026-09-23, AFTER_HOURS.
- Tests case b: 2026-09-24 01:57 UTC -> 2026-09-23, OVERNIGHT.
- Tests case c: 2026-09-24 13:30 UTC -> 2026-09-24, REGULAR.
- Tests case d: DST boundaries (EDT vs EST) ensuring zoneinfo dynamic offset.
- Tests case e: Saturday ET block -> WEEKEND.
- Tests case f: open_date / market_session conflict resolved in favor of block_timestamp.
- Tests case g: missing/None block_timestamp routed to undated counters, not bucketed.
- Tests case h: offline resummarize entry point on tmp_path, verifies ET_BLOCK_TIME and input immutability.
- Tests case i: resummarize competition intensity override (75.0%, 12.5) and missing handling ("未重算").
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools.stock_arb_hourly import resummarize_radar_report
from tools.stock_token_radar_engine import (
    build_trading_days_summary,
    classify_market_session,
    et_trading_day,
)


def compute_sha256(file_path: Path) -> str:
    h = hashlib.sha256()
    with open(file_path, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()


def test_case_a_after_hours_boundary():
    """a) 2026-09-23 20:44 UTC (=16:44 ET, 盘后) -> 交易日 2026-09-23, AFTER_HOURS."""
    dt_utc = datetime(2026, 9, 23, 20, 44, 0, tzinfo=timezone.utc)
    ts = int(dt_utc.timestamp())

    assert et_trading_day(ts) == "2026-09-23"
    assert classify_market_session(ts) == "AFTER_HOURS"
    assert classify_market_session(dt_utc) == "AFTER_HOURS"


def test_case_b_overnight_not_next_day():
    """b) 2026-09-24 01:57 UTC (=09-23 21:57 ET) -> 交易日 2026-09-23, OVERNIGHT (不能是 2026-09-24)."""
    dt_utc = datetime(2026, 9, 24, 1, 57, 0, tzinfo=timezone.utc)
    ts = int(dt_utc.timestamp())

    trade_day = et_trading_day(ts)
    assert trade_day == "2026-09-23", f"Expected 2026-09-23, got {trade_day}"
    assert trade_day != "2026-09-24", "Must not be 2026-09-24"
    assert classify_market_session(ts) == "OVERNIGHT"
    assert classify_market_session(dt_utc) == "OVERNIGHT"


def test_case_c_regular_open():
    """c) 2026-09-24 13:30 UTC (=09:30 ET) -> 2026-09-24, REGULAR."""
    dt_utc = datetime(2026, 9, 24, 13, 30, 0, tzinfo=timezone.utc)
    ts = int(dt_utc.timestamp())

    assert et_trading_day(ts) == "2026-09-24"
    assert classify_market_session(ts) == "REGULAR"
    assert classify_market_session(dt_utc) == "REGULAR"


def test_case_d_dst_boundaries_zoneinfo():
    """
    d) 夏令时/冬令时边界各一例 (2026-11-01 前后), 验证用的是 zoneinfo 而不是固定 -4 小时.
    """
    ny = ZoneInfo("America/New_York")

    # Summer (EDT, UTC-4): 2026-08-14 (Friday) 13:30 UTC -> 09:30 EDT (REGULAR)
    dt_summer = datetime(2026, 8, 14, 13, 30, 0, tzinfo=timezone.utc)
    ts_summer = int(dt_summer.timestamp())
    assert dt_summer.astimezone(ny).strftime("%z") == "-0400"
    assert et_trading_day(ts_summer) == "2026-08-14"
    assert classify_market_session(ts_summer) == "REGULAR"

    # Winter (EST, UTC-5): 2026-12-15 14:30 UTC -> 09:30 EST (REGULAR)
    # If fixed -4 was used, 14:30 UTC - 4 = 10:30, but zoneinfo gives 09:30.
    dt_winter = datetime(2026, 12, 15, 14, 30, 0, tzinfo=timezone.utc)
    ts_winter = int(dt_winter.timestamp())
    assert dt_winter.astimezone(ny).strftime("%z") == "-0500"
    assert et_trading_day(ts_winter) == "2026-12-15"
    assert classify_market_session(ts_winter) == "REGULAR"

    # Winter midnight boundary: 2026-12-15 04:30 UTC
    # In EST (UTC-5), 04:30 - 5 = 23:30 on 2026-12-14 (OVERNIGHT).
    # If fixed -4 was incorrectly used, 04:30 - 4 = 00:30 on 2026-12-15.
    dt_winter_pre = datetime(2026, 12, 15, 4, 30, 0, tzinfo=timezone.utc)
    ts_winter_pre = int(dt_winter_pre.timestamp())
    assert et_trading_day(ts_winter_pre) == "2026-12-14", "Winter UTC-5 crossing midnight must yield 2026-12-14"
    assert classify_market_session(ts_winter_pre) == "OVERNIGHT"


def test_case_e_weekend_session():
    """e) 周六 ET 的块 -> WEEKEND."""
    # Saturday 2026-09-26 15:00 UTC = 11:00 ET Saturday
    dt_sat = datetime(2026, 9, 26, 15, 0, 0, tzinfo=timezone.utc)
    ts_sat = int(dt_sat.timestamp())

    assert et_trading_day(ts_sat) == "2026-09-26"
    assert classify_market_session(ts_sat) == "WEEKEND"
    assert classify_market_session(dt_sat) == "WEEKEND"

    # Sunday 2026-09-27 18:00 UTC = 14:00 ET Sunday
    dt_sun = datetime(2026, 9, 27, 18, 0, 0, tzinfo=timezone.utc)
    ts_sun = int(dt_sun.timestamp())
    assert classify_market_session(ts_sun) == "WEEKEND"


def test_case_f_conflict_resolution_block_timestamp_governs():
    """
    f) open_date 与 block_timestamp 冲突 (open_date="2026-09-24", block 时间是 09-23 ET)
    -> 以区块时间为准.
    """
    # 2026-09-24 01:57 UTC = 2026-09-23 21:57 ET (OVERNIGHT)
    ts_0923_et = int(datetime(2026, 9, 24, 1, 57, 0, tzinfo=timezone.utc).timestamp())

    conflicting_record = {
        "episode_id": "ep-conflict-01",
        "block_timestamp": ts_0923_et,
        "open_date": "2026-09-24",      # Incorrect legacy field
        "market_session": "REGULAR",    # Incorrect legacy field
        "sim_success": True,
        "sim_net_profit_usdg": 42.0,
    }

    summary_pack = build_trading_days_summary([conflicting_record])
    td_sum = summary_pack["trading_day_summary"]
    sb = summary_pack["session_breakdown"]

    assert td_sum["trading_day_basis"] == "ET_BLOCK_TIME"
    assert td_sum["observed_trading_days"] == ["2026-09-23"]
    assert "2026-09-23" in td_sum["daily_totals"]
    assert "2026-09-24" not in td_sum["daily_totals"], "Conflict must NOT result in 2026-09-24 bucket"
    assert td_sum["daily_totals"]["2026-09-23"]["opportunity_count"] == 1
    assert td_sum["daily_totals"]["2026-09-23"]["total_net_profit_usdg"] == 42.0

    # Session breakdown must also be derived from block_timestamp (OVERNIGHT, not stored REGULAR)
    assert sb["OVERNIGHT"]["total_episodes"] == 1
    assert sb["OVERNIGHT"]["profit_sum_usdg"] == 42.0
    assert sb["REGULAR"]["total_episodes"] == 0


def test_case_g_undated_record_tracked_separately():
    """
    g) 无 block_timestamp -> 进 undated 计数, 不进任何交易日桶.
    """
    undated_record_none = {
        "episode_id": "ep-undated-01",
        "block_timestamp": None,
        "open_date": "2026-09-23",
        "market_session": "AFTER_HOURS",
        "sim_success": True,
        "sim_net_profit_usdg": 15.5,
    }
    undated_record_missing = {
        "episode_id": "ep-undated-02",
        "sim_success": True,
        "sim_net_profit_usdg": 8.5,
    }
    valid_record = {
        "episode_id": "ep-valid-01",
        "block_timestamp": int(datetime(2026, 9, 23, 20, 0, 0, tzinfo=timezone.utc).timestamp()),
        "sim_success": True,
        "sim_net_profit_usdg": 100.0,
    }

    summary_pack = build_trading_days_summary([undated_record_none, undated_record_missing, valid_record])
    td_sum = summary_pack["trading_day_summary"]

    assert td_sum["trading_day_basis"] == "ET_BLOCK_TIME"
    assert td_sum["undated_opportunity_count"] == 2
    assert td_sum["undated_profit_usdg"] == 24.0
    assert td_sum["observed_trading_days"] == ["2026-09-23"]
    assert td_sum["daily_totals"]["2026-09-23"]["opportunity_count"] == 1
    assert td_sum["daily_totals"]["2026-09-23"]["total_net_profit_usdg"] == 100.0


def test_case_h_offline_resummarize_cli_and_immutability(tmp_path: Path):
    """
    h) 离线重算入口在 tmp_path 上运行一次,
       断言输出文件存在且 trading_day_basis == "ET_BLOCK_TIME",
       且输入文件未被修改 (比较前后 sha256).
    """
    # 1. Build authentic sample input report
    ts_sep22 = int(datetime(2026, 9, 22, 15, 30, 0, tzinfo=timezone.utc).timestamp())  # 11:30 ET on Sep 22
    ts_sep23_night = int(datetime(2026, 9, 24, 1, 0, 0, tzinfo=timezone.utc).timestamp())  # 21:00 ET on Sep 23

    input_data = {
        "schema_version": "ats-stock-token-arb-radar/1.0",
        "status": "COMPLETED",
        "coverage_summary": {
            "deduplicated_positive_episodes": 2,
            "max_block_observed": 70935000,
        },
        "verified_opportunities": [
            {
                "episode_id": "ep-test-01",
                "open_block": 70000000,
                "close_block": 70000002,
                "block_timestamp": ts_sep22,
                "open_date": "2026-09-24",  # Stored wrong legacy date
                "market_session": "REGULAR",
                "sim_success": True,
                "sim_net_profit_usdg": 10.0,
            },
            {
                "episode_id": "ep-test-02",
                "open_block": 70930000,
                "close_block": 70930005,
                "block_timestamp": ts_sep23_night,
                "open_date": "2026-09-24",  # Stored wrong legacy date (received on 24th UTC)
                "market_session": "OVERNIGHT",
                "sim_success": True,
                "sim_net_profit_usdg": 25.0,
            },
        ],
        "trading_day_summary": {
            "status": "LEGACY",
            "observed_trading_days": ["2026-09-24"],
        },
    }

    input_file = tmp_path / "original_radar.json"
    output_file_hourly = tmp_path / "resummarized_hourly.json"
    output_file_standalone = tmp_path / "resummarized_standalone.json"

    with open(input_file, "w", encoding="utf-8") as f:
        json.dump(input_data, f, indent=2)

    initial_sha = compute_sha256(input_file)

    # 2. Run tools/stock_arb_hourly.py --resummarize-only --report ... --out ... --integrity ...
    cmd_hourly = [
        sys.executable,
        str(ROOT / "tools" / "stock_arb_hourly.py"),
        "--resummarize-only",
        "--report",
        str(input_file),
        "--out",
        str(output_file_hourly),
        "--integrity",
        str(tmp_path / "integrity_isolated.json"),
    ]
    res_h = subprocess.run(cmd_hourly, capture_output=True, text=True)
    assert res_h.returncode == 0, f"resummarize via stock_arb_hourly failed: {res_h.stderr}"
    assert output_file_hourly.exists(), "Output file from stock_arb_hourly must exist"

    # Verify input file was NOT modified
    after_sha_1 = compute_sha256(input_file)
    assert initial_sha == after_sha_1, "Input file sha256 changed after stock_arb_hourly resummarize!"

    # Verify output contents
    with open(output_file_hourly, "r", encoding="utf-8") as f:
        out_h = json.load(f)

    td_h = out_h["trading_day_summary"]
    assert td_h["trading_day_basis"] == "ET_BLOCK_TIME"
    assert td_h["observed_trading_days"] == ["2026-09-22", "2026-09-23"]
    assert "2026-09-24" not in td_h["daily_totals"]
    assert td_h["daily_totals"]["2026-09-22"]["total_net_profit_usdg"] == 10.0
    assert td_h["daily_totals"]["2026-09-23"]["total_net_profit_usdg"] == 25.0

    # 3. Run standalone tools/stock_arb_resummarize.py --report ... --out ... --integrity ...
    cmd_standalone = [
        sys.executable,
        str(ROOT / "tools" / "stock_arb_resummarize.py"),
        "--report",
        str(input_file),
        "--out",
        str(output_file_standalone),
        "--integrity",
        str(tmp_path / "integrity_isolated.json"),
    ]
    res_s = subprocess.run(cmd_standalone, capture_output=True, text=True)
    assert res_s.returncode == 0, f"resummarize via stock_arb_resummarize failed: {res_s.stderr}"
    assert output_file_standalone.exists(), "Output file from stock_arb_resummarize must exist"

    # Verify input file was NOT modified
    after_sha_2 = compute_sha256(input_file)
    assert initial_sha == after_sha_2, "Input file sha256 changed after stock_arb_resummarize!"

    # Verify standalone output matches
    with open(output_file_standalone, "r", encoding="utf-8") as f:
        out_s = json.load(f)
    assert out_s["trading_day_summary"]["trading_day_basis"] == "ET_BLOCK_TIME"
    assert out_s["trading_day_summary"]["observed_trading_days"] == ["2026-09-22", "2026-09-23"]


def test_case_i_resummarize_competition_intensity_override_and_preservation(tmp_path: Path):
    """
    i) R14-ET Round 3:
    1. 构造含 competition_intensity {preempted_count:18, analyzed_positive_opportunities:24, preempted_ratio:0.75, block_diff_distribution:{mean: 12.5,...}} 的 tmp 报告，
       跑 resummarize，断言输出 conclusion 含 "75.0%" 且含 "12.5"，
       且输出 competition_intensity == 输入 competition_intensity；
    2. 再构造缺 competition_intensity 的报告，断言结论含 "未重算"。
    """
    ts_sep22 = int(datetime(2026, 9, 22, 15, 30, 0, tzinfo=timezone.utc).timestamp())
    comp_input = {
        "analyzed_positive_opportunities": 24,
        "preempted_count": 18,
        "preempted_ratio": 0.75,
        "preempted_percentage": "75.00%",
        "block_diff_distribution": {
            "min": 1,
            "p50": 10,
            "p90": 20,
            "max": 50,
            "mean": 12.5,
        },
        "top_10_closers": [{"closer_address": "0x1234567890abcdef", "closed_count": 18}],
    }

    report_with_comp = {
        "schema_version": "ats-stock-token-arb-radar/1.0",
        "status": "COMPLETED",
        "coverage_summary": {
            "deduplicated_positive_episodes": 24,
            "max_block_observed": 70935000,
        },
        "competition_intensity": comp_input,
        "verified_opportunities": [
            {
                "episode_id": "ep-comp-01",
                "open_block": 70000000,
                "close_block": 70000005,  # Note: close_block - open_block = 5, but override 12.5 must govern
                "block_timestamp": ts_sep22,
                "sim_success": True,
                "sim_net_profit_usdg": 10.0,
            }
        ],
    }

    in_file_with_comp = tmp_path / "report_with_comp.json"
    out_file_with_comp = tmp_path / "out_with_comp.json"

    with open(in_file_with_comp, "w", encoding="utf-8") as f:
        json.dump(report_with_comp, f, indent=2)

    res_with_comp = resummarize_radar_report(
        in_file_with_comp, out_file_with_comp, integrity_path=tmp_path / "integrity_isolated.json"
    )

    assert "75.0%" in res_with_comp["conclusion"], f"Conclusion must contain '75.0%', got: {res_with_comp['conclusion']}"
    assert "12.5" in res_with_comp["conclusion"], f"Conclusion must contain '12.5', got: {res_with_comp['conclusion']}"
    assert res_with_comp["competition_intensity"] == comp_input, "Output competition_intensity must strictly equal input"

    with open(out_file_with_comp, "r", encoding="utf-8") as f:
        persisted_with_comp = json.load(f)
    assert persisted_with_comp["competition_intensity"] == comp_input
    assert "75.0%" in persisted_with_comp["conclusion"]
    assert "12.5" in persisted_with_comp["conclusion"]

    # 2. 构造缺 competition_intensity 的报告
    report_no_comp = {
        "schema_version": "ats-stock-token-arb-radar/1.0",
        "status": "COMPLETED",
        "coverage_summary": {
            "deduplicated_positive_episodes": 5,
            "max_block_observed": 70935000,
        },
        "verified_opportunities": [
            {
                "episode_id": "ep-nocomp-01",
                "open_block": 70000000,
                "close_block": 70000005,
                "block_timestamp": ts_sep22,
                "sim_success": True,
                "sim_net_profit_usdg": 10.0,
            }
        ],
    }

    in_file_no_comp = tmp_path / "report_no_comp.json"
    out_file_no_comp = tmp_path / "out_no_comp.json"

    with open(in_file_no_comp, "w", encoding="utf-8") as f:
        json.dump(report_no_comp, f, indent=2)

    res_no_comp = resummarize_radar_report(
        in_file_no_comp, out_file_no_comp, integrity_path=tmp_path / "integrity_isolated.json"
    )

    assert "未重算" in res_no_comp["conclusion"], f"Conclusion must contain '未重算' when competition_intensity missing, got: {res_no_comp['conclusion']}"
    assert "competition_intensity" not in res_no_comp, "Output must not invent competition_intensity when input lacks it"

    with open(out_file_no_comp, "r", encoding="utf-8") as f:
        persisted_no_comp = json.load(f)
    assert "未重算" in persisted_no_comp["conclusion"]


def test_case_j_build_trading_days_summary_competition_override():
    """Unit test for build_trading_days_summary competition_override logic."""
    rec = {
        "episode_id": "ep-01",
        "block_timestamp": int(datetime(2026, 9, 23, 20, 0, 0, tzinfo=timezone.utc).timestamp()),
        "sim_success": True,
        "sim_net_profit_usdg": 10.0,
    }
    # When competition_override provided
    summary = build_trading_days_summary(
        [rec],
        competition_override={"preempted_ratio": 0.75, "block_diff_mean": 12.5},
    )
    assert "75.0%" in summary["conclusion"]
    assert "12.5" in summary["conclusion"]

    # When competition_override is missing
    summary_missing = build_trading_days_summary(
        [rec],
        competition_override={"preempted_ratio": None, "block_diff_mean": None, "missing_reason": "原报告缺失"},
    )
    assert "未重算" in summary_missing["conclusion"]

    # When competition_override is None (default behavior)
    summary_default = build_trading_days_summary(
        [rec],
        block_diffs=[10, 20],
        preempted_count=1,
    )
    assert "50.0%" in summary_default["conclusion"]

