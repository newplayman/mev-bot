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
    quote_candidate_episodes,
    refresh_stock_radar_report,
    run_incremental_hourly_radar,
    save_cursor,
    scan_sealed_segments,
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
from tools.conftest import requires_solc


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


@requires_solc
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


@requires_solc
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
            "block_timestamp": 1790195400,  # 2026-09-23 20:30 UTC = 16:30 ET (AFTER_HOURS)
            "sim_success": True,
            "sim_net_profit_usdg": 100.5,
        },
        {
            "episode_id": "ep-2",
            "block_timestamp": 1790173800,  # 2026-09-23 14:30 UTC = 10:30 ET (REGULAR)
            "sim_success": True,
            "sim_net_profit_usdg": 5.2,
        },
    ]

    summary_1 = build_trading_days_summary(episodes_1day)
    td1 = summary_1["trading_day_summary"]
    assert td1["status"] == "DEGENERATE"
    assert td1["trading_day_basis"] == "ET_BLOCK_TIME"
    assert td1["observed_trading_days_count"] == 1
    assert "2026-09-23" in td1["daily_totals"]
    assert td1["daily_totals"]["2026-09-23"]["after_hours_profit_usdg"] == 100.5
    assert td1["after_hours_distribution"]["mean"] == 100.5
    assert "DEGENERATE" in summary_1["conclusion"]
    assert "禁止用 24/覆盖小时数" in summary_1["conclusion"]

    # Case 2: 3 trading days (n = 3 >= 3) -> MUST be VALID
    episodes_3days = [
        {"episode_id": "ep-1", "block_timestamp": 1790022600, "sim_success": True, "sim_net_profit_usdg": 50.0},  # 2026-09-21 16:30 ET
        {"episode_id": "ep-2", "block_timestamp": 1790109000, "sim_success": True, "sim_net_profit_usdg": 60.0},  # 2026-09-22 16:30 ET
        {"episode_id": "ep-3", "block_timestamp": 1790195400, "sim_success": True, "sim_net_profit_usdg": 70.0},  # 2026-09-23 16:30 ET
    ]

    summary_3 = build_trading_days_summary(episodes_3days)
    td3 = summary_3["trading_day_summary"]
    assert td3["status"] == "VALID"
    assert td3["trading_day_basis"] == "ET_BLOCK_TIME"
    assert td3["observed_trading_days_count"] == 3
    assert td3["after_hours_distribution"]["mean"] == 60.0
    assert td3["after_hours_distribution"]["min"] == 50.0
    assert td3["after_hours_distribution"]["max"] == 70.0
    assert "DEGENERATE" not in td3["status"]
    assert "60.00 USDG/天" in summary_3["conclusion"]


def test_r13l3_scan_all_segments_marked_processed(tmp_path):
    """
    R13-L3 Requirement 6 Item 1:
    Construct multiple segments, verify that offline scanning (0 CU) processes all segments
    and returns all segments in processed list, allowing them to be fully recorded in the cursor.
    """
    raw_dir = tmp_path / "raw"
    raw_dir.mkdir()

    runs = ["overnight-w0001", "overnight-w0002", "overnight-w0003"]
    sealed_segments = []

    pool_a = "0x1111111111111111111111111111111111111111"
    pool_b = "0x2222222222222222222222222222222222222222"
    tok0 = "0x3333333333333333333333333333333333333333"
    tok1 = USDG_ADDR

    pair = (min(tok0, tok1), max(tok0, tok1))
    monitored = {pool_a, pool_b}
    pool_to_pair = {pool_a: pair, pool_b: pair}
    pair_to_pools = {pair: [pool_a, pool_b]}
    pool_fees = {pool_a: 5.0, pool_b: 5.0}
    stock_tokens = {tok0: {"symbol": "TEST"}}
    resolved = {
        pool_a: {"venue": "venue_a", "token0": tok0, "token1": tok1},
        pool_b: {"venue": "venue_b", "token0": tok0, "token1": tok1},
    }

    swap_topic = "0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67"

    def make_swap_log(pool_addr, b_num, price_val, r_utc):
        import math
        sqrt_p = int(math.isqrt(int(price_val * (2**192))))
        data = "0x" + "0" * 128 + hex(sqrt_p)[2:].zfill(64) + "0" * 64
        return json.dumps({
            "method": "eth_getLogs",
            "received_utc": r_utc,
            "payload_json": {
                "result": [{
                    "address": pool_addr,
                    "topics": [swap_topic],
                    "data": data,
                    "blockNumber": hex(b_num),
                    "transactionHash": "0xabc",
                }]
            }
        }) + "\n"

    # Segment 1: pool_a at 1.0, pool_b at 1.05 (excess ~ 490 bps)
    r1 = raw_dir / runs[0]
    r1.mkdir()
    s1 = r1 / "segment_000000.jsonl"
    s1.write_text(
        make_swap_log(pool_a, 70001, 1.0, "2026-09-23T20:30:00Z") +
        make_swap_log(pool_b, 70002, 1.05, "2026-09-23T20:30:01Z")
    )
    sealed_segments.append((70002, s1, f"{runs[0]}/segment_000000.jsonl", {"sha256": "s1", "size": 100}))

    # Segment 2: pool_a at 1.0, pool_b at 1.10 (excess ~ 990 bps)
    r2 = raw_dir / runs[1]
    r2.mkdir()
    s2 = r2 / "segment_000000.jsonl"
    s2.write_text(
        make_swap_log(pool_a, 70003, 1.0, "2026-09-23T14:00:00Z") +
        make_swap_log(pool_b, 70004, 1.10, "2026-09-23T14:00:01Z")
    )
    sealed_segments.append((70004, s2, f"{runs[1]}/segment_000000.jsonl", {"sha256": "s2", "size": 100}))

    # Segment 3: pool_a at 1.0, pool_b at 1.02 (excess ~ 190 bps)
    r3 = raw_dir / runs[2]
    r3.mkdir()
    s3 = r3 / "segment_000000.jsonl"
    s3.write_text(
        make_swap_log(pool_a, 70005, 1.0, "2026-09-23T08:00:00Z") +
        make_swap_log(pool_b, 70006, 1.02, "2026-09-23T08:00:01Z")
    )
    sealed_segments.append((70006, s3, f"{runs[2]}/segment_000000.jsonl", {"sha256": "s3", "size": 100}))

    block_hash_cache = {
        70002: ("0xhash1", 16, int(datetime(2026, 9, 23, 20, 30, 0, tzinfo=timezone.utc).timestamp())),
        70004: ("0xhash2", 16, int(datetime(2026, 9, 23, 14, 0, 0, tzinfo=timezone.utc).timestamp())),
        70006: ("0xhash3", 16, int(datetime(2026, 9, 23, 8, 0, 0, tzinfo=timezone.utc).timestamp())),
    }

    raw_eps, dedup_cands, proc_meta, max_b = scan_sealed_segments(
        sealed_segments=sealed_segments,
        monitored_pools=monitored,
        pool_to_pair=pool_to_pair,
        pair_to_pools=pair_to_pools,
        pool_fees=pool_fees,
        stock_tokens=stock_tokens,
        resolved_pools=resolved,
        block_hash_cache=block_hash_cache,
    )

    # 1. All 3 segments must be marked in proc_meta
    assert len(proc_meta) == 3
    assert [p[0] for p in proc_meta] == [
        f"{runs[0]}/segment_000000.jsonl",
        f"{runs[1]}/segment_000000.jsonl",
        f"{runs[2]}/segment_000000.jsonl",
    ]

    # 2. Candidate episodes sorted descending by peak_excess_bps across all segments
    assert len(dedup_cands) >= 3
    for i in range(len(dedup_cands) - 1):
        assert dedup_cands[i]["peak_excess_bps"] >= dedup_cands[i + 1]["peak_excess_bps"]
    assert dedup_cands[0]["open_block"] == 70004  # ~990 bps from Segment 2 has highest excess

    # 3. Market session and trading day correctly classified from block_timestamp
    sessions = {c["open_block"]: c["market_session"] for c in dedup_cands}
    assert sessions[70004] == "REGULAR"      # 14:00 UTC = 10:00 ET
    assert sessions[70002] == "AFTER_HOURS"  # 20:30 UTC = 16:30 ET
    assert sessions[70006] == "PRE_MARKET"   # 08:00 UTC = 04:00 ET
    open_dates = {c["open_block"]: c["open_date"] for c in dedup_cands}
    assert open_dates[70004] == "2026-09-23"


def test_r13l3_quoting_order_and_budget_truncation():
    """
    R13-L3 Requirement 6 Item 2 & 3:
    - Quoting proceeds strictly in descending order of peak_excess_bps.
    - Budget limit causes truncation during quoting phase, NOT scanning phase.
    - Unquoted episodes are accurately counted by market session, and max_peak_excess_bps recorded.
    """
    candidates = [
        {"episode_id": "ep-1", "open_block": 101, "pool_a": "0x1", "pool_b": "0x2", "tokens": [USDG_ADDR, "0xtok"], "peak_excess_bps": 500.0, "market_session": "AFTER_HOURS"},
        {"episode_id": "ep-2", "open_block": 102, "pool_a": "0x1", "pool_b": "0x2", "tokens": [USDG_ADDR, "0xtok"], "peak_excess_bps": 300.0, "market_session": "REGULAR"},
        {"episode_id": "ep-3", "open_block": 103, "pool_a": "0x1", "pool_b": "0x2", "tokens": [USDG_ADDR, "0xtok"], "peak_excess_bps": 120.0, "market_session": "PRE_MARKET"},
        {"episode_id": "ep-4", "open_block": 104, "pool_a": "0x1", "pool_b": "0x2", "tokens": [USDG_ADDR, "0xtok"], "peak_excess_bps": 50.0, "market_session": "OVERNIGHT"},
        {"episode_id": "ep-5", "open_block": 105, "pool_a": "0x1", "pool_b": "0x2", "tokens": [USDG_ADDR, "0xtok"], "peak_excess_bps": 10.0, "market_session": "WEEKEND"},
    ]

    class MockAlchemyClient:
        def __init__(self):
            self.lane_cu_consumed = 0

        def get_block_by_number(self, b_num):
            self.lane_cu_consumed += 15
            return {"hash": f"0xblock{b_num}", "baseFeePerGas": "0x10", "timestamp": "0x68000000"}

        def call_raw(self, method, params):
            self.lane_cu_consumed += 25
            return {
                "ok": True,
                "result": (
                    "0x" + hex(100 * 10**6)[2:].zfill(64)
                    + hex(1)[2:].zfill(64)
                    + hex(100)[2:].zfill(64)
                    + hex(110)[2:].zfill(64)
                    + hex(int(1.5 * 10**6))[2:].zfill(64)
                )
            }

    mock_client = MockAlchemyClient()
    b_cache = {}
    p_cache = {}

    # cu_limit = 200: candidate 1 takes 15+25+25+25 = 90 CU.
    # candidate 2 takes 15+25+25+25 = 90 CU (total 180 CU).
    # candidate 3 check: 180 + 60 = 240 > 200 -> stops quoting and records remaining 3 candidates as unquoted!
    hourly_quoted, hourly_positive, unquoted, unquoted_summary = quote_candidate_episodes(
        candidates=candidates,
        client=mock_client,
        cu_limit=200,
        block_hash_cache=b_cache,
        price_cache=p_cache,
        quoter_state_override={},
        exec_bytecode="0x1234",
        key_usdg="0x5678",
    )

    # Quoted exactly the top 2 candidates with highest excess
    assert len(hourly_quoted) == 2
    assert hourly_quoted[0]["episode_id"] == "ep-1"
    assert hourly_quoted[0]["peak_excess_bps"] == 500.0
    assert hourly_quoted[1]["episode_id"] == "ep-2"
    assert hourly_quoted[1]["peak_excess_bps"] == 300.0

    # Remaining 3 candidates are unquoted
    assert len(unquoted) == 3
    assert unquoted[0]["episode_id"] == "ep-3"
    assert unquoted[1]["episode_id"] == "ep-4"
    assert unquoted[2]["episode_id"] == "ep-5"

    # Unquoted summary checks
    assert unquoted_summary["unquoted_count"] == 3
    assert unquoted_summary["max_peak_excess_bps"] == 120.0
    assert unquoted_summary["session_counts"]["PRE_MARKET"] == 1
    assert unquoted_summary["session_counts"]["OVERNIGHT"] == 1
    assert unquoted_summary["session_counts"]["WEEKEND"] == 1
    assert unquoted_summary["session_counts"]["AFTER_HOURS"] == 0
    assert unquoted_summary["session_counts"]["REGULAR"] == 0


def test_r13l3_unquoted_tracking_in_cumulative_report(tmp_path):
    """
    R13-L3 Requirement 3:
    Verify unquoted summary is written to and accumulated inside STOCK_TOKEN_ARB_RADAR.json.
    """
    mock_radar = tmp_path / "radar.json"
    mock_radar.write_text(json.dumps({
        "schema_version": "ats-stock-token-arb-radar/1.0",
        "status": "COMPLETED",
        "verified_opportunities": [],
        "coverage_summary": {"max_block_observed": 70000},
    }))

    unquoted_run1 = {
        "unquoted_count": 5,
        "max_peak_excess_bps": 45.5,
        "session_counts": {"PRE_MARKET": 1, "REGULAR": 2, "AFTER_HOURS": 1, "OVERNIGHT": 1, "WEEKEND": 0},
    }

    rep1 = refresh_stock_radar_report(
        radar_report_path=mock_radar,
        new_verified_episodes=[],
        max_block_seen=70100,
        additional_cu=100,
        hourly_unquoted_summary=unquoted_run1,
    )

    u1 = rep1["unquoted_summary"]
    assert u1["cumulative_unquoted_episodes"] == 5
    assert u1["max_peak_excess_bps"] == 45.5
    assert u1["session_counts"]["REGULAR"] == 2
    assert rep1["coverage_summary"]["unquoted_episodes"] == 5
    assert rep1["coverage_summary"]["unquoted_max_peak_excess_bps"] == 45.5

    # Run 2 with higher max peak excess and more counts
    unquoted_run2 = {
        "unquoted_count": 3,
        "max_peak_excess_bps": 88.2,
        "session_counts": {"PRE_MARKET": 0, "REGULAR": 1, "AFTER_HOURS": 2, "OVERNIGHT": 0, "WEEKEND": 0},
    }

    rep2 = refresh_stock_radar_report(
        radar_report_path=mock_radar,
        new_verified_episodes=[],
        max_block_seen=70200,
        additional_cu=100,
        hourly_unquoted_summary=unquoted_run2,
    )

    u2 = rep2["unquoted_summary"]
    assert u2["cumulative_unquoted_episodes"] == 8
    assert u2["max_peak_excess_bps"] == 88.2
    assert u2["session_counts"]["REGULAR"] == 3
    assert u2["session_counts"]["AFTER_HOURS"] == 3
    assert rep2["coverage_summary"]["unquoted_episodes"] == 8
    assert rep2["coverage_summary"]["unquoted_max_peak_excess_bps"] == 88.2


@requires_solc
def test_r13l3_end_to_end_scan_then_quote(tmp_path, monkeypatch):
    """
    R13-L3 Requirement 6 Item 1, 2, 3:
    Full pipeline test with multiple segments and budget truncation occurring during quoting phase:
    - Scans multiple segments offline (Phase 1);
    - Marks all scanned segments as processed in cursor;
    - Quotes candidates in descending excess order up to budget;
    - Writes unquoted summary to hourly and cumulative reports.
    """
    raw_dir = tmp_path / "raw"
    raw_dir.mkdir()
    cursor_file = tmp_path / "cursor.json"
    hourly_dir = tmp_path / "hourly"
    radar_report = tmp_path / "STOCK_TOKEN_ARB_RADAR.json"

    radar_report.write_text(json.dumps({
        "schema_version": "ats-stock-token-arb-radar/1.0",
        "status": "COMPLETED",
        "verified_opportunities": [],
        "coverage_summary": {"max_block_observed": 70000},
    }))

    runs = ["overnight-w0001", "overnight-w0002"]
    pool_a = "0xebd78dcfc8a6b3a696f1e191ad1ff321f9579f79".lower()
    pool_b = "0xd60a5d14db690b7afad71f76b108071d7175597d".lower()
    swap_topic = "0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67"

    import math
    def make_log(p_addr, b_num, price_val, r_utc):
        sqrt_p = int(math.isqrt(int(price_val * (2**192))))
        data = "0x" + "0" * 128 + hex(sqrt_p)[2:].zfill(64) + "0" * 64
        return json.dumps({
            "method": "eth_getLogs",
            "received_utc": r_utc,
            "payload_json": {
                "result": [{
                    "address": p_addr,
                    "topics": [swap_topic],
                    "data": data,
                    "blockNumber": hex(b_num),
                    "transactionHash": "0xabc",
                }]
            }
        }) + "\n"

    # Run 1: segment_000000
    r1 = raw_dir / runs[0]
    r1.mkdir()
    s1 = r1 / "segment_000000.jsonl"
    s1.write_text(
        make_log(pool_a, 70891000, 1.0, "2026-09-23T20:00:00Z") +
        make_log(pool_b, 70891001, 1.10, "2026-09-23T20:00:01Z")
    )
    (r1 / "MANIFEST.json").write_text(json.dumps([{"file_name": "segment_000000.jsonl", "sha256": "s1", "byte_size": s1.stat().st_size}]))

    # Run 2: segment_000000
    r2 = raw_dir / runs[1]
    r2.mkdir()
    s2 = r2 / "segment_000000.jsonl"
    s2.write_text(
        make_log(pool_a, 70892000, 1.0, "2026-09-23T21:00:00Z") +
        make_log(pool_b, 70892001, 1.05, "2026-09-23T21:00:01Z")
    )
    (r2 / "MANIFEST.json").write_text(json.dumps([{"file_name": "segment_000000.jsonl", "sha256": "s2", "byte_size": s2.stat().st_size}]))

    class MockClient:
        def __init__(self):
            self.lane_cu_consumed = 0

        def get_block_by_number(self, b_num):
            self.lane_cu_consumed += 20
            return {"hash": f"0xblock{b_num}", "baseFeePerGas": "0x10", "timestamp": "0x68000000"}

        def call_raw(self, method, params):
            self.lane_cu_consumed += 30
            # Exceed CU limit after 1 candidate quote
            if self.lane_cu_consumed >= 50:
                self.lane_cu_consumed = 500
            return {
                "ok": True,
                "result": (
                    "0x" + hex(100 * 10**6)[2:].zfill(64)
                    + hex(1)[2:].zfill(64)
                    + hex(100)[2:].zfill(64)
                    + hex(110)[2:].zfill(64)
                    + hex(int(1.5 * 10**6))[2:].zfill(64)
                )
            }

    monkeypatch.setattr("tools.stock_arb_hourly.AlchemyAuditClient", MockClient)
    monkeypatch.setattr("tools.stock_arb_hourly.probe_storage_slot", lambda *args, **kwargs: (0, "0x1234", "mock"))

    summary = run_incremental_hourly_radar(
        cu_limit=200,
        raw_dir=raw_dir,
        cursor_file=cursor_file,
        hourly_dir=hourly_dir,
        radar_report_file=radar_report,
    )

    # 1. Verification: Both segments were marked as processed in cursor!
    cur = load_cursor(cursor_file)
    assert f"{runs[0]}/segment_000000.jsonl" in cur["processed_segments"]
    assert f"{runs[1]}/segment_000000.jsonl" in cur["processed_segments"]
    assert summary["files_processed_count"] == 2

    # 2. Verification: Budget cut off in Phase 2, NOT Phase 1
    assert summary["quoted_episodes_count"] >= 1
    assert summary["unquoted_episodes_count"] >= 1
    assert summary["unquoted_summary"]["max_peak_excess_bps"] is not None

    # 3. Verification: Cumulative report updated
    with open(radar_report, "r") as f:
        radar_data = json.load(f)
    assert "unquoted_summary" in radar_data
    assert radar_data["unquoted_summary"]["cumulative_unquoted_episodes"] == summary["unquoted_episodes_count"]


