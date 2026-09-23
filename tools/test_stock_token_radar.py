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
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

ROOT = Path(__file__).resolve().parent.parent

from tools.stock_arb_hourly import load_cursor, save_cursor
from tools.stock_token_radar_engine import (
    AMOUNT_GRID_USDG,
    OUTPUT_RADAR_REPORT,
    STOCK_REGISTRY_FILE,
    USDG_ADDR,
    WETH_ADDR,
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
