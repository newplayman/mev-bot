"""
Tests for R13-M panel stock token arbitrage and mainline radar integration.
Verifies:
1. 00_overview cards: mainline_conclusion and f1_verdict.
2. 15_stock_arb schema and five mandatory metadata attributes.
3. Trading day bar chart data with DEGENERATE marker and n.
4. Session breakdown with episode counts and net positive counts.
5. Top 10 tokens and top 10 closers with block_diff distribution.
6. Recent 20 verified opportunities with block, ET time, token, net profit, closer, and explorer URLs.
7. Unquoted statistics and last radar run timestamp.
8. Missing file honest fallback reporting.
"""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

from tools.generate_panel_data import build_00_overview, build_15_stock_arb, PANEL_DIR
from tools.serve_panel import PANEL_MANIFEST


def test_overview_cards_mainline_and_f1():
    overview = build_00_overview()
    assert overview["page_id"] == "00_overview"
    assert "cards" in overview
    cards = overview["cards"]

    # Verify mainline_conclusion card
    assert "mainline_conclusion" in cards
    mc = cards["mainline_conclusion"]
    assert mc["title"] == "主线结论"
    assert mc["clean_daily_upper_bound_usdg"] is not None
    assert mc["pure_weth_daily_upper_bound_usdg"] is not None
    assert mc["clean_count"] == 5
    assert mc["stock_tokens_total_profit_usdg"] is not None
    assert mc["stock_tokens_daily_upper_bound_usdg"] is not None
    assert mc["stock_tokens_daily_status"] == "DEGENERATE"
    assert mc["reclassification_note"] == "股票代币=CENTRALLY_CONTROLLED（暂停风险），单独统计"
    assert mc["evidence_badge"] == "MEASURED"

    # Verify f1_verdict card
    assert "f1_verdict" in cards
    f1 = cards["f1_verdict"]
    assert f1["title"] == "F1 判定"
    assert f1["verdict"] == "F1_PASS"
    assert f1["p95_lag_blocks"] == 318
    assert f1["sample_count_n"] == 236
    assert f1["evidence_badge"] == "MEASURED"


def test_stock_arb_metadata_and_attributes():
    stock_arb = build_15_stock_arb()
    assert stock_arb["page_id"] == "15_stock_arb"
    assert stock_arb["title"] == "股票代币套利"
    assert stock_arb["schema_version"] == "ats-panel-stock-arb/1.0"

    # Mandatory 5 metadata attributes
    assert "data_window" in stock_arb
    assert "sample_count_n" in stock_arb
    assert stock_arb["sample_count_n"] > 0
    assert "generated_at" in stock_arb
    assert "input_manifest" in stock_arb
    assert stock_arb["evidence_badge"] == "MEASURED"


def test_stock_arb_trading_day_summary_degenerate():
    stock_arb = build_15_stock_arb()
    td = stock_arb.get("trading_day_summary")
    assert td is not None
    assert td.get("status") == "DEGENERATE"
    assert td.get("observed_trading_days_count") in (1, 2)
    assert "after_hours_daily_totals" in td
    totals = td["after_hours_daily_totals"]
    assert len(totals) >= 1
    assert totals[0]["trading_day"] == "2026-09-23"


def test_stock_arb_session_breakdown():
    stock_arb = build_15_stock_arb()
    sb = stock_arb.get("session_breakdown")
    assert isinstance(sb, list)
    sessions = {s["session"]: s for s in sb}
    assert "REGULAR" in sessions
    assert "AFTER_HOURS" in sessions
    assert "OVERNIGHT" in sessions
    assert sessions["AFTER_HOURS"]["total_episodes"] == 27
    assert sessions["AFTER_HOURS"]["net_positive_count"] == 27


def test_stock_arb_top_tokens_and_closers():
    stock_arb = build_15_stock_arb()
    tokens = stock_arb.get("top_10_tokens")
    assert isinstance(tokens, list)
    assert len(tokens) <= 10
    assert len(tokens) > 0
    assert tokens[0]["symbol"] in ("QQQ", "NET")

    closers = stock_arb.get("top_10_closers")
    assert isinstance(closers, list)
    assert len(closers) <= 10
    assert len(closers) > 0
    for c in closers:
        assert c["closer_address"].startswith("0x")
        assert c["closed_count"] > 0
        assert c["explorer_url"].startswith("https://explorer.robinhood.com/address/")

    bdd = stock_arb.get("block_diff_distribution")
    assert bdd is not None
    assert "min" in bdd and "p50" in bdd and "p90" in bdd and "max" in bdd and "mean" in bdd


def test_stock_arb_recent_20_opportunities():
    stock_arb = build_15_stock_arb()
    recent = stock_arb.get("recent_20_opportunities")
    assert isinstance(recent, list)
    assert len(recent) == 20

    # Sorted descending by open_block
    blocks = [r["open_block"] for r in recent]
    assert blocks == sorted(blocks, reverse=True)

    for r in recent:
        assert isinstance(r["open_block"], int)
        assert "ET" in r["time_et"]
        assert r["token"]
        assert r["net_profit_usdg"] is not None
        assert r["closer"]
        assert r["block_url"].startswith("https://explorer.robinhood.com/block/")
        if r["open_tx_url"]:
            assert r["open_tx_url"].startswith("https://explorer.robinhood.com/tx/")


def test_stock_arb_unquoted_and_last_run():
    stock_arb = build_15_stock_arb()
    uq = stock_arb.get("unquoted_summary")
    assert uq is not None
    assert uq["cumulative_unquoted_episodes"] >= 200

    last_run = stock_arb.get("last_radar_run")
    assert last_run is not None
    assert last_run["last_refreshed_at_utc"] is not None
    assert "ET" in last_run["last_refreshed_at_et"]


def test_serve_panel_manifest_has_15_stock_arb():
    page_ids = [p["page_id"] for p in PANEL_MANIFEST]
    assert "15_stock_arb" in page_ids
    entry = next(p for p in PANEL_MANIFEST if p["page_id"] == "15_stock_arb")
    assert entry["title"] == "⑮ 股票代币套利"


def test_missing_stock_arb_honest_unknown():
    with patch("tools.generate_panel_data.is_file_quarantined_or_missing", return_value=(True, None, "测试模拟缺失")):
        res = build_15_stock_arb()
        assert res["evidence_badge"] == "UNKNOWN"
        assert res["sample_count_n"] == 0
        assert "未知：测试模拟缺失" in res["missing_reason"]
