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

    # Verify updated Card 4 (exact_quotes) per R3 & R3b
    assert "exact_quotes" in cards
    eq = cards["exact_quotes"]
    assert eq["source"] == "reports/audit8/RADAR_FULL_COVERAGE.json"
    assert eq["net_positive_ratio"] == 0.0325
    assert eq["net_positive_samples_count"] == 26
    assert eq["total_episodes_sampled"] == 800
    assert eq["daily_upper_bound_usdg"] == 39.92
    assert eq["v4_quoted_count"] == 0
    assert eq["v4_sampled_count"] == 254
    assert eq["v4_coverage_label"] == "已报价 0 / 涉及 V4 的样本 254"
    assert eq["old_comparison"] is not None
    assert eq["old_comparison"]["total_episodes_sampled"] == 200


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

    # R3: verify no daily_upper_bound_usdg extrapolation field in tokens, daily_mean_usdg present
    for t in tokens:
        assert "daily_upper_bound_usdg" not in t, "Forbidden daily_upper_bound_usdg found in token"
        assert "daily_mean_usdg" in t, "Missing daily_mean_usdg in token"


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


def test_stock_arb_latency_capture_card():
    stock_arb = build_15_stock_arb()
    assert "deployment_latency_summary" in stock_arb
    dls = stock_arb["deployment_latency_summary"]
    assert dls["title"] == "部署延迟与可捕获份额（未计竞速）"
    assert dls["subtitle"] == "按机会存续时间 > 延迟 计算，未计入与在位者的竞速"
    assert dls["evidence_badge"] == "MEASURED"
    assert len(dls["rows"]) == 3
    p2 = next(r for r in dls["rows"] if r["plan_id"] == "us_east_2_colocated_p2")
    assert p2["is_assumed"] is True
    assert p2["capturable_opportunities"] == 28
    assert p2["capturable_share_pct"] == "100.00%"


def test_r3b_card4_clean_daily_upper_bound_and_no_neyman():
    import tools.generate_panel_data as gpd

    orig_load = gpd.load_json_safe

    # 1. Input with both neyman.daily_upper_bound_usdg=1015.08 and clean_group.daily_upper_bound_clean_usdg=39.92
    def mock_load_both(path):
        if path and path.name == "RADAR_FULL_COVERAGE.json":
            return {
                "precision_quoting_results": {
                    "net_positive_ratio": 0.0325,
                    "net_positive_count": 26,
                    "total_sampled": 800,
                },
                "neyman_stratified_extrapolation_summary": {
                    "daily_upper_bound_usdg": 1015.08,
                },
                "exec_verified_summary": {
                    "clean_group": {
                        "daily_upper_bound_clean_usdg": 39.92,
                    }
                },
            }
        return orig_load(path)

    with patch("tools.generate_panel_data.load_json_safe", side_effect=mock_load_both):
        ov_both = build_00_overview()
        eq_both = ov_both["cards"]["exact_quotes"]
        assert eq_both["daily_upper_bound_usdg"] == 39.92
        assert eq_both["daily_upper_bound_missing_reason"] is None

    # 2. Input with clean_group missing while neyman.daily_upper_bound_usdg=1015.08 is present
    def mock_load_missing_clean(path):
        if path and path.name == "RADAR_FULL_COVERAGE.json":
            return {
                "precision_quoting_results": {
                    "net_positive_ratio": 0.0325,
                    "net_positive_count": 26,
                    "total_sampled": 800,
                },
                "neyman_stratified_extrapolation_summary": {
                    "daily_upper_bound_usdg": 1015.08,
                },
                "exec_verified_summary": {},
            }
        return orig_load(path)

    with patch("tools.generate_panel_data.load_json_safe", side_effect=mock_load_missing_clean):
        ov_missing = build_00_overview()
        eq_missing = ov_missing["cards"]["exact_quotes"]
        assert eq_missing["daily_upper_bound_usdg"] is None
        assert eq_missing["daily_upper_bound_usdg"] != 1015.08
        assert eq_missing["daily_upper_bound_missing_reason"] == "—（未知：干净样本组日上界缺失）"

    # 3. Grep assertion: generate_panel_data.py no longer contains neyman.get("daily_upper_bound_usdg")
    gpd_src = (Path(__file__).resolve().parent / "generate_panel_data.py").read_text(encoding="utf-8")
    assert 'neyman.get("daily_upper_bound_usdg")' not in gpd_src
    assert "neyman_stratified_extrapolation_summary" not in gpd_src

    # 4. Verify ui/app.js Card 4 label and note
    app_js_src = (Path(__file__).resolve().parent.parent / "ui" / "app.js").read_text(encoding="utf-8")
    assert "干净样本组日上界（WETH/USDG 等）" in app_js_src
    assert "分层外推值已作废，不展示" in app_js_src


