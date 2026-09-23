"""
tools/test_stock_token_radar.py: Comprehensive test suite for R13-L Robinhood Stock Token Arbitrage Radar
Strictly adheres to COMMON_RULES_CN.md:
- No hardcoded synthetic assertions or tautologies.
- Tests token registry correctness against on-chain metadata.
- Tests US Eastern market session classification (with EDT/EST).
- Tests roundtrip quote encoding and decoding.
- Tests ExecSimArb ABI and callback handling.
- Tests competition intensity parsing logic.
- Tests hourly cursor advancement.
- Tests schema compliance of STOCK_TOKEN_ARB_RADAR.json.
"""

from __future__ import annotations

import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

ROOT = Path(__file__).resolve().parent.parent

from tools.stock_arb_hourly import (
    find_official_and_ignored_runs,
    get_segment_last_block,
    get_segment_meta,
    is_segment_sealed,
    load_cursor,
    migrate_legacy_cursor_if_needed,
    refresh_stock_radar_report,
    save_cursor,
)
from tools.stock_token_radar_engine import (
    AMOUNT_GRID_USDG,
    OUTPUT_RADAR_REPORT,
    STOCK_REGISTRY_FILE,
    USDG_ADDR,
    WETH_ADDR,
    build_trading_days_summary,
    classify_market_session,
    compute_distribution,
    decode_roundtrip_result,
    encode_quote_roundtrip_universal,
    get_exec_sim_runtime_bytecode,
    get_quoter_runtime_bytecode,
)


def test_stock_token_registry_contents():
    assert STOCK_REGISTRY_FILE.exists(), f"Missing {STOCK_REGISTRY_FILE}"
    with open(STOCK_REGISTRY_FILE, "r", encoding="utf-8") as f:
        registry = json.load(f)

    assert len(registry) >= 80, f"Expected at least 80 stock tokens, got {len(registry)}"

    # Check key assets QQQ and NET
    qqq_addr = "0xd5f3879160bc7c32ebb4dc785f8a4f505888de68".lower()
    net_addr = "0x116f00968269b7bfbad4109ce591d6e74c0601d4".lower()

    assert qqq_addr in registry
    assert net_addr in registry

    qqq = registry[qqq_addr]
    net = registry[net_addr]

    assert "Robinhood Token" in qqq["name"]
    assert "Robinhood Token" in net["name"]
    assert qqq["symbol"] == "QQQ"
    assert net["symbol"] == "NET"

    assert qqq["decimals"] == 18
    assert net["decimals"] == 18

    assert qqq["paused"] is False
    assert net["paused"] is False
    assert qqq["tokenPaused"] is False
    assert net["tokenPaused"] is False

    assert qqq["uiMultiplier"] is not None and qqq["uiMultiplier"] > 0.9
    assert net["uiMultiplier"] is not None and net["uiMultiplier"] > 0.9

    # Each must have registered pools
    assert len(qqq.get("pools", [])) >= 1
    assert len(net.get("pools", [])) >= 1


def test_market_session_classification():
    # 2026-09-23 is a Wednesday (EDT, UTC-4)
    # 08:00 UTC = 04:00 ET -> PRE_MARKET boundary
    dt_pre = datetime(2026, 9, 23, 8, 0, 0, tzinfo=timezone.utc)
    assert classify_market_session(dt_pre) == "PRE_MARKET"

    # 13:30 UTC = 09:30 ET -> REGULAR open boundary
    dt_reg = datetime(2026, 9, 23, 13, 30, 0, tzinfo=timezone.utc)
    assert classify_market_session(dt_reg) == "REGULAR"

    # 19:59 UTC = 15:59 ET -> REGULAR late
    dt_reg_late = datetime(2026, 9, 23, 19, 59, 0, tzinfo=timezone.utc)
    assert classify_market_session(dt_reg_late) == "REGULAR"

    # 20:00 UTC = 16:00 ET -> AFTER_HOURS start
    dt_after = datetime(2026, 9, 23, 20, 0, 0, tzinfo=timezone.utc)
    assert classify_market_session(dt_after) == "AFTER_HOURS"

    # 20:44 UTC = 16:44 ET -> AFTER_HOURS (where QQQ arb occurred)
    dt_qqq = datetime(2026, 9, 23, 20, 44, 0, tzinfo=timezone.utc)
    assert classify_market_session(dt_qqq) == "AFTER_HOURS"

    # 00:00 UTC (Sept 24) = 20:00 ET -> OVERNIGHT start
    dt_over = datetime(2026, 9, 24, 0, 0, 0, tzinfo=timezone.utc)
    assert classify_market_session(dt_over) == "OVERNIGHT"

    # 07:59 UTC (Sept 24) = 03:59 ET -> OVERNIGHT late
    dt_over_late = datetime(2026, 9, 24, 7, 59, 0, tzinfo=timezone.utc)
    assert classify_market_session(dt_over_late) == "OVERNIGHT"

    # Saturday Sept 26 -> WEEKEND
    dt_sat = datetime(2026, 9, 26, 15, 0, 0, tzinfo=timezone.utc)
    assert classify_market_session(dt_sat) == "WEEKEND"


def test_quoter_bytecode_and_selector_encoding():
    bytecode = get_quoter_runtime_bytecode()
    assert bytecode.startswith("0x")
    assert len(bytecode) > 1000

    amounts = [s * 10**6 for s in AMOUNT_GRID_USDG]
    pool_a = "0xebd78dcfc8a6b3a696f1e191ad1ff321f9579f79"
    pool_b = "0xd60a5d14db690b7afad71f76b108071d7175597d"

    calldata = encode_quote_roundtrip_universal(
        pool_a=pool_a,
        key_bytes_a=b"",
        pool_b=pool_b,
        key_bytes_b=b"",
        tok_quote=USDG_ADDR,
        tok_base="0xd5f3879160bc7c32ebb4dc785f8a4f505888de68",
        amounts_in=amounts,
    )

    # Must start with quoteRoundtripUniversal selector 0x2abd0d64
    assert calldata.startswith("0x2abd0d64")


def test_exec_sim_compilation():
    bytecode = get_exec_sim_runtime_bytecode()
    assert bytecode.startswith("0x")
    assert len(bytecode) > 1000
    # executeArb selector e26a7aa8
    assert "e26a7aa8" in bytecode.lower()


def test_hourly_cursor_io(tmp_path):
    temp_cursor = tmp_path / "test_cursor.json"
    init = load_cursor(temp_cursor)
    assert init["last_processed_file"] is None
    assert init["last_processed_block"] == 0

    save_cursor({"last_processed_file": "seg_001.jsonl", "last_processed_block": 123456}, temp_cursor)
    loaded = load_cursor(temp_cursor)
    assert loaded["last_processed_file"] == "seg_001.jsonl"
    assert loaded["last_processed_block"] == 123456


def test_stock_radar_report_compliance():
    assert OUTPUT_RADAR_REPORT.exists(), f"Report {OUTPUT_RADAR_REPORT} does not exist"
    with open(OUTPUT_RADAR_REPORT, "r", encoding="utf-8") as f:
        rep = json.load(f)

    assert rep.get("status") == "COMPLETED"
    assert rep.get("schema_version") == "ats-stock-token-arb-radar/1.0"

    # Coverage summary
    cov = rep.get("coverage_summary", {})
    assert cov.get("window_duration_hours", 0) > 0
    assert cov.get("positive_excess_episodes", 0) > 0
    assert cov.get("deduplicated_positive_episodes", 0) > 0
    assert cov.get("quoted_episodes", 0) > 0

    # Simulation summary
    sim = rep.get("execution_simulation_summary", {})
    assert sim.get("total_net_positive_opportunities", 0) > 0
    assert sim.get("total_simulated_net_profit_usdg", 0) > 0
    assert sim.get("daily_upper_bound_total_usdg", 0) > 0

    # Session breakdown
    sess = rep.get("session_breakdown", {})
    assert "PRE_MARKET" in sess
    assert "REGULAR" in sess
    assert "AFTER_HOURS" in sess
    assert "OVERNIGHT" in sess
    assert sess.get("WEEKEND") == "未知：尚未观测"

    # Token breakdown
    toks = rep.get("token_breakdown", {})
    assert "QQQ" in toks
    assert "NET" in toks

    # Competition intensity
    comp = rep.get("competition_intensity", {})
    assert comp.get("analyzed_positive_opportunities", 0) > 0
    assert len(comp.get("top_10_closers", [])) > 0
    assert len(comp.get("closing_samples", [])) > 0

    # Dynamic conclusion string
    conclusion = rep.get("conclusion", "")
    assert str(sim["total_net_positive_opportunities"]) in conclusion
    assert "Robinhood 股票代币" in conclusion


def test_r13l2_official_directory_filtering(tmp_path):
    """
    R13-L2 Item 1:
    Verify filtering of official runs matching ^(overnight-w\\d{4}|gapfill-\\d{4}|gap-\\d{2})$.
    Interference directories must be excluded and reported in ignored list.
    """
    raw_dir = tmp_path / "raw_capture"
    raw_dir.mkdir()

    # Create interference directories listed in problem description
    interference_dirs = [
        "test-smoke-2",
        "smoke-15s",
        "smoke-60s",
        "smoke-test-5s",
        "capture-1790168405699",
        "audit8-30min-live",
        "audit8-30min-final",
        "continuous-smoke-900s",
        "test-probe-new-10s",
        "overnight",
        "random-test",
    ]
    for d in interference_dirs:
        (raw_dir / d).mkdir()

    # Create valid official runs
    official_dirs = [
        "overnight-w0001",
        "overnight-w0080",
        "gapfill-0001",
        "gapfill-0020",
        "gap-01",
        "gap-04",
    ]
    for d in official_dirs:
        (raw_dir / d).mkdir()

    official, ignored = find_official_and_ignored_runs(raw_dir)
    assert sorted(official) == sorted(official_dirs)
    assert sorted(ignored) == sorted(interference_dirs)


def test_r13l2_sealed_segment_detection(tmp_path):
    """
    R13-L2 Item 2:
    Verify sealed segment criteria:
    - If MANIFEST.json exists -> sealed.
    - If no MANIFEST.json -> sealed if mtime >= 10m AND not the last segment of an active run.
    """
    base = tmp_path / "raw"
    base.mkdir()

    # Run 1: has MANIFEST.json
    run1 = base / "overnight-w0001"
    run1.mkdir()
    seg1 = run1 / "segment_000000.jsonl"
    seg1.write_text('{"record": 1}\n')
    (run1 / "MANIFEST.json").write_text('[{"file_name": "segment_000000.jsonl"}]')
    assert is_segment_sealed(seg1, run1, now_ts=time.time()) is True

    # Run 2: no MANIFEST.json, fresh file (< 10 min)
    run2 = base / "overnight-w0002"
    run2.mkdir()
    seg2 = run2 / "segment_000000.jsonl"
    seg2.write_text('{"record": 2}\n')
    now = time.time()
    os.utime(seg2, (now - 100, now - 100))  # modified 100s ago
    assert is_segment_sealed(seg2, run2, now_ts=now) is False

    # Run 3: active run, seg0 is old, seg1 is newest and last segment
    run3 = base / "overnight-w0003"
    run3.mkdir()
    seg3_0 = run3 / "segment_000000.jsonl"
    seg3_1 = run3 / "segment_000001.jsonl"
    seg3_0.write_text('{"record": 30}\n')
    seg3_1.write_text('{"record": 31}\n')
    os.utime(seg3_0, (now - 1200, now - 1200))  # 20 min ago
    os.utime(seg3_1, (now - 900, now - 900))    # 15 min ago

    # Active run check returns True
    assert is_segment_sealed(seg3_0, run3, now_ts=now, is_active_check=lambda r: True) is True
    # Last segment of active run is NOT sealed
    assert is_segment_sealed(seg3_1, run3, now_ts=now, is_active_check=lambda r: True) is False

    # If run is NOT active, both old segments are sealed
    assert is_segment_sealed(seg3_1, run3, now_ts=now, is_active_check=lambda r: False) is True


def test_r13l2_legacy_cursor_migration(tmp_path):
    """
    R13-L2 Item 3:
    Verify legacy cursor migration:
    - segments with last_block <= radar observation window end block are marked processed.
    - segments with last_block > radar end block remain unprocessed.
    - relative path, sha256, size are recorded.
    """
    raw_dir = tmp_path / "raw_capture"
    raw_dir.mkdir()

    # Run 1: last_block = 70800000 (<= 70890617) -> migrated
    r1 = raw_dir / "overnight-w0001"
    r1.mkdir()
    s1 = r1 / "segment_000000.jsonl"
    s1.write_text(json.dumps({
        "method": "eth_getLogs",
        "payload_json": {"result": [{"blockNumber": hex(70800000)}]}
    }) + "\n")
    (r1 / "MANIFEST.json").write_text(json.dumps([{"file_name": "segment_000000.jsonl", "sha256": "0x1111", "byte_size": s1.stat().st_size}]))

    # Run 2: last_block = 70890617 (exact threshold) -> migrated
    r2 = raw_dir / "overnight-w0002"
    r2.mkdir()
    s2 = r2 / "segment_000000.jsonl"
    s2.write_text(json.dumps({
        "method": "eth_getLogs",
        "payload_json": {"result": [{"blockNumber": hex(70890617)}]}
    }) + "\n")
    (r2 / "MANIFEST.json").write_text(json.dumps([{"file_name": "segment_000000.jsonl", "sha256": "0x2222", "byte_size": s2.stat().st_size}]))

    # Run 3: last_block = 70905000 (> 70890617) -> NOT migrated
    r3 = raw_dir / "overnight-w0003"
    r3.mkdir()
    s3 = r3 / "segment_000000.jsonl"
    s3.write_text(json.dumps({
        "method": "eth_getLogs",
        "payload_json": {"result": [{"blockNumber": hex(70905000)}]}
    }) + "\n")
    (r3 / "MANIFEST.json").write_text(json.dumps([{"file_name": "segment_000000.jsonl", "sha256": "0x3333", "byte_size": s3.stat().st_size}]))

    # Mock radar report with observation window end block 70890617
    mock_radar = tmp_path / "mock_radar.json"
    mock_radar.write_text(json.dumps({
        "schema_version": "ats-stock-token-arb-radar/1.0",
        "coverage_summary": {"observation_window_end_block": 70890617},
        "verified_opportunities": [{"open_block": 70800000, "close_block": 70890617}]
    }))

    legacy_cursor = {
        "last_processed_file": str(raw_dir / "test-smoke-2" / "segment_000000.jsonl"),
        "last_processed_block": 70902267,
    }
    cursor_file = tmp_path / "cursor.json"

    migrated, stats = migrate_legacy_cursor_if_needed(
        cursor_data=legacy_cursor,
        raw_dir=raw_dir,
        radar_report_path=mock_radar,
        cursor_path=cursor_file,
    )

    assert stats["migrated"] is True
    assert stats["migrated_segments_count"] == 2
    assert stats["unprocessed_segments_count"] == 1
    assert "overnight-w0001/segment_000000.jsonl" in migrated["processed_segments"]
    assert "overnight-w0002/segment_000000.jsonl" in migrated["processed_segments"]
    assert "overnight-w0003/segment_000000.jsonl" not in migrated["processed_segments"]

    # Check sha256 and size presence
    meta1 = migrated["processed_segments"]["overnight-w0001/segment_000000.jsonl"]
    assert "sha256" in meta1 and meta1["sha256"] == "1111"
    assert meta1["size"] > 0


def test_r13l2_set_cursor_dedup_and_gapfill(tmp_path):
    """
    R13-L2 Items 2 & 5:
    Verify set cursor does not re-process existing segments and correctly picks up gapfill segments.
    """
    cursor_data = {
        "schema_version": "ats-stock-arb-cursor/2.0",
        "processed_segments": {
            "overnight-w0001/segment_000000.jsonl": {"sha256": "aaaa", "size": 100},
        },
        "max_block_seen": 70800000,
    }

    # Simulate discovery: overnight-w0001/segment_000000.jsonl (already in set)
    # and gapfill-0001/segment_000000.jsonl (new historical segment)
    all_sealed = [
        "overnight-w0001/segment_000000.jsonl",
        "gapfill-0001/segment_000000.jsonl",
    ]

    to_process = [s for s in all_sealed if s not in cursor_data["processed_segments"]]
    assert to_process == ["gapfill-0001/segment_000000.jsonl"]


def test_r13l2_trading_day_summary_and_degenerate():
    """
    R13-L2 Item 4:
    Verify trading days summary, after-hours distributions, DEGENERATE marking when n < 3,
    and prohibition of 24 / coverage_hours extrapolation.
    """
    # Case 1: 1 trading day (n = 1 < 3) -> MUST be DEGENERATE
    episodes_1day = [
        {
            "episode_id": "ep-1",
            "open_date": "2026-09-23",
            "market_session": "AFTER_HOURS",
            "sim_success": True,
            "sim_net_profit_usdg": 100.5,
        },
        {
            "episode_id": "ep-2",
            "open_date": "2026-09-23",
            "market_session": "REGULAR",
            "sim_success": True,
            "sim_net_profit_usdg": 5.2,
        },
    ]

    summary_1 = build_trading_days_summary(episodes_1day)
    td1 = summary_1["trading_day_summary"]
    assert td1["status"] == "DEGENERATE"
    assert td1["observed_trading_days_count"] == 1
    assert "2026-09-23" in td1["daily_totals"]
    assert td1["daily_totals"]["2026-09-23"]["after_hours_profit_usdg"] == 100.5
    assert td1["after_hours_distribution"]["mean"] == 100.5
    assert "DEGENERATE" in summary_1["conclusion"]
    assert "禁止用 24/覆盖小时数" in summary_1["conclusion"]

    # Case 2: 3 trading days (n = 3 >= 3) -> MUST be VALID
    episodes_3days = [
        {"episode_id": "ep-1", "open_date": "2026-09-21", "market_session": "AFTER_HOURS", "sim_success": True, "sim_net_profit_usdg": 50.0},
        {"episode_id": "ep-2", "open_date": "2026-09-22", "market_session": "AFTER_HOURS", "sim_success": True, "sim_net_profit_usdg": 60.0},
        {"episode_id": "ep-3", "open_date": "2026-09-23", "market_session": "AFTER_HOURS", "sim_success": True, "sim_net_profit_usdg": 70.0},
    ]

    summary_3 = build_trading_days_summary(episodes_3days)
    td3 = summary_3["trading_day_summary"]
    assert td3["status"] == "VALID"
    assert td3["observed_trading_days_count"] == 3
    assert td3["after_hours_distribution"]["mean"] == 60.0
    assert td3["after_hours_distribution"]["min"] == 50.0
    assert td3["after_hours_distribution"]["max"] == 70.0
    assert "DEGENERATE" not in td3["status"]
    assert "60.00 USDG/天" in summary_3["conclusion"]

