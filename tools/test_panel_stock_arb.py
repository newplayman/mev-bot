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

import pytest

from tools.generate_panel_data import build_00_overview, build_15_stock_arb, build_16_longtail_census, PANEL_DIR
from tools.serve_panel import PANEL_MANIFEST

ROOT = Path(__file__).resolve().parent.parent
FIXTURE_STOCK_RADAR = ROOT / "tools" / "fixtures_panel_stock_arb.json"


@pytest.fixture(autouse=True)
def hermetic_stock_radar_panel(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """
    R14-HERM: Isolate panel tests from live reports/audit8/STOCK_TOKEN_ARB_RADAR.json
    and git-ignored reports/audit8/CAPTURE_INTEGRITY.json using tmp_path + monkeypatch.
    """
    tmp_stock_radar = tmp_path / "STOCK_TOKEN_ARB_RADAR.json"
    tmp_stock_radar.write_text(FIXTURE_STOCK_RADAR.read_text(encoding="utf-8"), encoding="utf-8")

    import tools.generate_panel_data as gpd
    orig_missing = gpd.is_file_quarantined_or_missing

    def mock_missing(name: str):
        if name == "STOCK_TOKEN_ARB_RADAR.json":
            return False, tmp_stock_radar, "OK"
        if name == "CAPTURE_INTEGRITY.json":
            return True, None, "CAPTURE_INTEGRITY.json 隔离缺失"
        return orig_missing(name)

    monkeypatch.setattr("tools.generate_panel_data.is_file_quarantined_or_missing", mock_missing)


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


# ---------------------------------------------------------------------------
# R14-PANEL-R4 Tests: FCFS Race Model and Longtail Census
# ---------------------------------------------------------------------------

def test_fcfs_race_when_file_missing():
    """FCFS model missing: fcfs_race has missing_reason and empty rows."""
    with patch("tools.generate_panel_data.is_file_quarantined_or_missing", side_effect=lambda name: (True, None, "missing") if name == "FCFS_RACE_MODEL.json" else (False, Path(f"reports/audit8/{name}"), "")):
        stock_arb = build_15_stock_arb()
    assert "fcfs_race" in stock_arb
    fcfs = stock_arb["fcfs_race"]
    assert fcfs is not None
    assert fcfs["title"] == "先到先得竞速：我方能赢多少（按块离散化）"
    assert "块号差为 k 时真实反应时间取" in fcfs["subtitle"]
    assert fcfs["missing_reason"] == "—（未知：竞速模型报告缺失）"
    assert fcfs["evidence_badge"] == "UNKNOWN"
    assert fcfs["rows"] == []
    assert fcfs["degenerate"] is None


def test_fcfs_race_when_file_present():
    """FCFS model present: verify full mapped structure without recalculation."""
    sample_path = Path(__file__).resolve().parent.parent.parent / "r4data" / "FCFS_RACE_MODEL.json"
    if sample_path.exists():
        sample_data = json.loads(sample_path.read_text(encoding="utf-8"))
    else:
        sample_data = {
            "parameters": {
                "empirical_block_interval_sec": 0.10065232,
                "scenarios": {
                    "chengdu_public_rpc_p0": {"infrastructure": "Chengdu LAN + Public HTTP RPC", "min_ms": 816.1, "median_ms": 1123.0, "max_ms": 2134.5, "assumed_markers": []},
                    "chengdu_feed_p1": {"infrastructure": "Chengdu LAN + Sequencer Feed Client", "min_ms": 210.0, "median_ms": 221.5, "max_ms": 250.0, "assumed_markers": []},
                    "us_east_2_colocated_p2": {"infrastructure": "AWS us-east-2 Co-located Node/Executor", "min_ms": 12.0, "median_ms": 14.5, "max_ms": 17.0, "assumed_markers": ["FEED_INTERNAL_LATENCY", "CO_LOCATED_SUBMISSION_RTT"], "status": "ASSUMED"},
                },
            },
            "sample_summary": {
                "closed_uncensored_count": 22,
                "closed_uncensored_net_profit_usdg": 444.6191,
                "censored_count": 15,
                "censored_net_profit_usdg": 4.0911,
                "unclosed_count": 30,
                "unclosed_net_profit_usdg": 27.9734,
                "uncensored_pool_net_profit_usdg": 472.5925,
            },
            "per_scenario": {
                "chengdu_public_rpc_p0": {
                    "infrastructure": "Chengdu LAN + Public HTTP RPC",
                    "lower": {"latency_ms": 816.1, "win_count": 9, "win_net_profit_usdg": 87.6987, "lose_count": 13, "tie_uncertain_count": 0, "win_share_of_profit_pct": "18.56%"},
                    "median": {"latency_ms": 1123.0, "win_count": 6, "win_net_profit_usdg": 33.0734, "lose_count": 14, "tie_uncertain_count": 2, "win_share_of_profit_pct": "7.00%"},
                    "upper": {"latency_ms": 2134.5, "win_count": 3, "win_net_profit_usdg": 1.2578, "lose_count": 19, "tie_uncertain_count": 0, "win_share_of_profit_pct": "0.27%"},
                },
                "chengdu_feed_p1": {
                    "infrastructure": "Chengdu LAN + Sequencer Feed Client",
                    "lower": {"latency_ms": 210.0, "win_count": 10, "win_net_profit_usdg": 87.782, "lose_count": 11, "tie_uncertain_count": 1, "win_share_of_profit_pct": "18.57%"},
                    "median": {"latency_ms": 221.5, "win_count": 10, "win_net_profit_usdg": 87.782, "lose_count": 11, "tie_uncertain_count": 1, "win_share_of_profit_pct": "18.57%"},
                    "upper": {"latency_ms": 250.0, "win_count": 10, "win_net_profit_usdg": 87.782, "lose_count": 11, "tie_uncertain_count": 1, "win_share_of_profit_pct": "18.57%"},
                },
                "us_east_2_colocated_p2": {
                    "infrastructure": "AWS us-east-2 Co-located Node/Executor",
                    "lower": {"latency_ms": 12.0, "win_count": 11, "win_net_profit_usdg": 121.2939, "lose_count": 0, "tie_uncertain_count": 11, "win_share_of_profit_pct": "25.67%"},
                    "median": {"latency_ms": 14.5, "win_count": 11, "win_net_profit_usdg": 121.2939, "lose_count": 0, "tie_uncertain_count": 11, "win_share_of_profit_pct": "25.67%"},
                    "upper": {"latency_ms": 17.0, "win_count": 11, "win_net_profit_usdg": 121.2939, "lose_count": 0, "tie_uncertain_count": 11, "win_share_of_profit_pct": "25.67%"},
                    "assumed_markers": ["FEED_INTERNAL_LATENCY", "CO_LOCATED_SUBMISSION_RTT"],
                    "status": "ASSUMED",
                },
            },
            "degenerate": {
                "is_degenerate": True,
                "reasons": ["有效美东交易日数 n=1 < 门槛 3（差值 2，观测交易日仅覆盖 ['2026-09-23']）"],
            },
        }

    import tools.generate_panel_data as gpd
    orig_load = gpd.load_json_safe
    orig_missing = gpd.is_file_quarantined_or_missing

    def mock_missing(name):
        if name == "FCFS_RACE_MODEL.json":
            return False, Path("/tmp/mock/FCFS_RACE_MODEL.json"), "OK"
        return orig_missing(name)

    def mock_load(path):
        if path and "FCFS_RACE_MODEL.json" in str(path):
            return sample_data
        return orig_load(path)

    with patch("tools.generate_panel_data.is_file_quarantined_or_missing", side_effect=mock_missing), \
         patch("tools.generate_panel_data.load_json_safe", side_effect=mock_load):
        stock_arb = build_15_stock_arb()
        fcfs = stock_arb.get("fcfs_race")
        assert fcfs is not None
        assert fcfs["missing_reason"] is None
        assert fcfs["evidence_badge"] == "DEGENERATE"

        # Verify degenerate mapping
        deg = fcfs.get("degenerate")
        assert deg is not None
        assert deg["is_degenerate"] is True
        assert len(deg["reasons"]) > 0
        assert "有效美东交易日数" in deg["reasons"][0]

        # Verify sample summary mapping
        ss = fcfs.get("sample_summary")
        assert ss is not None
        assert ss["closed_uncensored_count"] == 22
        assert ss["censored_count"] == 15
        assert ss["unclosed_count"] == 30
        assert ss["uncensored_pool_net_profit_usdg"] == 472.5925

        # Verify rows: 3 scenarios x 3 tiers = 9 rows
        rows = fcfs.get("rows")
        assert isinstance(rows, list)
        assert len(rows) == 9

        # Verify scenario fields
        for r in rows:
            for required_k in [
                "scenario_id", "scenario_name", "tier", "tier_name",
                "latency_ms", "win_count", "win_net_profit_usdg",
                "lose_count", "tie_uncertain_count", "win_share_of_profit_pct",
                "is_assumed"
            ]:
                assert required_k in r, f"Missing {required_k} in row"

        # Verify ASSUMED marker preserved for colocated scenario
        p2_rows = [r for r in rows if r["scenario_id"] == "us_east_2_colocated_p2"]
        assert len(p2_rows) == 3
        assert all(r["is_assumed"] is True for r in p2_rows)
        assert all(len(r["assumed_markers"]) > 0 for r in p2_rows)


def test_longtail_census_when_file_missing():
    """Longtail census missing: page 16 has missing_reason and empty segments."""
    with patch("tools.generate_panel_data.is_file_quarantined_or_missing", return_value=(True, None, "missing")):
        res = build_16_longtail_census()
    assert res["page_id"] == "16_longtail_census"
    assert res["title"] == "长尾机会普查"
    assert res["schema_version"] == "ats-panel-longtail-census/1.0"
    assert res["missing_reason"] == "—（未知：长尾普查尚未产出）"
    assert res["evidence_badge"] == "UNKNOWN"
    assert res["sample_count_n"] == 0
    assert res["note"] == "加权净利和为覆盖窗口内估计、未外推成日值"
    assert res["segments"] == []


def test_longtail_census_when_file_present_and_row_count():
    """Minimal census JSON: table row count equals number of segments and note preserved."""
    minimal_census = {
        "schema_version": "ats-longtail-census/1.0",
        "note": "加权净利和为覆盖窗口内估计、未外推成日值",
        "segments": {
            "STOCK_TOKEN": {
                "n_samples": 50,
                "weighted_N": 120.0,
                "survival_blocks": {"p50": 10, "p90": 30, "le_2_blocks_close_ratio": 0.25},
                "peak_excess_bps": {"p50": 15.0},
                "quoting": {"quoted_ratio": 0.8},
                "net_profit": {"positive_count": 12, "sample_sum_usdg": 100.5, "weighted_sum_usdg": 250.0},
                "is_degenerate": False
            },
            "V4_HOOKS": {
                "n_samples": 15,
                "weighted_N": 40.0,
                "survival_blocks": {"p50": 20, "p90": 45, "le_2_blocks_close_ratio": 0.10},
                "peak_excess_bps": {"p50": 300.0},
                "quoting": {"quoted_ratio": 0.5},
                "net_profit": {"positive_count": 2, "sample_sum_usdg": 10.0, "weighted_sum_usdg": 25.0},
                "is_degenerate": True
            },
            "V4_DYNAMIC_FEE": {
                "n_samples": 25,
                "weighted_N": 60.0,
                "survival_blocks": {"p50": 15, "p90": 35, "le_2_blocks_close_ratio": 0.15},
                "peak_excess_bps": {"p50": 150.0},
                "quoting": {"quoted_ratio": 0.6},
                "net_profit": {"positive_count": 5, "sample_sum_usdg": 20.0, "weighted_sum_usdg": 50.0},
                "is_degenerate": False
            },
            "V4_PLAIN": {
                "n_samples": 30,
                "weighted_N": 80.0,
                "survival_blocks": {"p50": 18, "p90": 40, "le_2_blocks_close_ratio": 0.12},
                "peak_excess_bps": {"p50": 100.0},
                "quoting": {"quoted_ratio": 0.7},
                "net_profit": {"positive_count": 8, "sample_sum_usdg": 40.0, "weighted_sum_usdg": 100.0},
                "is_degenerate": False
            },
            "MAINSTREAM": {
                "n_samples": 100,
                "weighted_N": 500.0,
                "survival_blocks": {"p50": 8, "p90": 20, "le_2_blocks_close_ratio": 0.40},
                "peak_excess_bps": {"p50": 2.1},
                "quoting": {"quoted_ratio": 0.95},
                "net_profit": {"positive_count": 30, "sample_sum_usdg": 500.0, "weighted_sum_usdg": 2500.0},
                "is_degenerate": False
            },
            "NICHE_V3_FORK": {
                "n_samples": 40,
                "weighted_N": 90.0,
                "survival_blocks": {"p50": 42, "p90": 120, "le_2_blocks_close_ratio": 0.05},
                "peak_excess_bps": {"p50": 6.3},
                "quoting": {"quoted_ratio": 0.75},
                "net_profit": {"positive_count": 10, "sample_sum_usdg": 50.0, "weighted_sum_usdg": 110.0},
                "is_degenerate": False
            },
            "OTHER_V2": {
                "n_samples": 80,
                "weighted_N": 200.0,
                "survival_blocks": {"p50": 50, "p90": 150, "le_2_blocks_close_ratio": 0.08},
                "peak_excess_bps": {"p50": 50.0},
                "quoting": {"quoted_ratio": 0.65},
                "net_profit": {"positive_count": 15, "sample_sum_usdg": 80.0, "weighted_sum_usdg": 200.0},
                "is_degenerate": False
            },
            "LONGTAIL_OTHER": {
                "n_samples": 144,
                "weighted_N": 350.0,
                "survival_blocks": {"p50": 589, "p90": 1200, "le_2_blocks_close_ratio": 0.02},
                "peak_excess_bps": {"p50": 475.0},
                "quoting": {"quoted_ratio": 0.4375},
                "net_profit": {"positive_count": 6, "sample_sum_usdg": 35.0, "weighted_sum_usdg": 85.0},
                "is_degenerate": False
            },
        }
    }

    import tools.generate_panel_data as gpd
    orig_load = gpd.load_json_safe
    orig_missing = gpd.is_file_quarantined_or_missing

    def mock_missing(name):
        if name == "LONGTAIL_CENSUS.json":
            return False, Path("/tmp/mock/LONGTAIL_CENSUS.json"), "OK"
        return orig_missing(name)

    def mock_load(path):
        if path and "LONGTAIL_CENSUS.json" in str(path):
            return minimal_census
        return orig_load(path)

    with patch("tools.generate_panel_data.is_file_quarantined_or_missing", side_effect=mock_missing), \
         patch("tools.generate_panel_data.load_json_safe", side_effect=mock_load):
        res = build_16_longtail_census()
        assert res["missing_reason"] is None
        assert res["evidence_badge"] == "MEASURED"
        assert res["note"] == "加权净利和为覆盖窗口内估计、未外推成日值"

        segments = res["segments"]
        assert len(segments) == len(minimal_census["segments"])
        assert len(segments) == 8

        # Verify Chinese names and degenerate handling
        v4_hooks = next(s for s in segments if s["segment"] == "V4_HOOKS")
        assert v4_hooks["segment_name"] == "V4 带 Hook 池"
        assert v4_hooks["is_degenerate"] is True

        mainstream = next(s for s in segments if s["segment"] == "MAINSTREAM")
        assert mainstream["segment_name"] == "主流 WETH/USDG"
        assert mainstream["is_degenerate"] is False


def test_serve_panel_manifest_has_16_longtail_census():
    page_ids = [p["page_id"] for p in PANEL_MANIFEST]
    assert "16_longtail_census" in page_ids
    entry = next(p for p in PANEL_MANIFEST if p["page_id"] == "16_longtail_census")
    assert entry["title"] == "⑯ 长尾普查"


def test_r4b_longtail_census_real_output_structure_and_no_fallback():
    """
    R4b: Verify build_16_longtail_census strictly reads from real census JSON output structure:
    - 存续块数 p50/p90 <- duration_stats.p50/p90
    - <=2 块关闭占比 <- duration_stats.lte_2_blocks_ratio
    - 删失与坏数据计数 <- duration_stats.gap_censored_count / bad_close_lt_open_count
    - 峰值超额价差中位 <- peak_excess_bps_stats.p50
    - 报价率 <- quote_rate
    - 报价状态分布 <- quote_status_distribution
    - 净利为正笔数 <- net_profit_stats.net_positive_samples_count
    - 样本净利和 <- net_profit_stats.sample_net_positive_profit_sum_usdg
    - 加权净利和 <- net_profit_stats.weighted_net_positive_profit_sum_usdg
    - 是否样本不足 <- is_degenerate (with degenerate_reason)
    - conclusion verbatim display and cross_segment_rankings
    - No guessing fallback names; missing field displays missing reason.
    """
    real_stock_segment = {
        "segment_name": "STOCK_TOKEN",
        "status": "VALID",
        "is_degenerate": False,
        "degenerate_reason": None,
        "n_samples": 50,
        "weighted_N": 9674.333,
        "duration_stats": {
            "valid_count": 50,
            "bad_close_lt_open_count": 0,
            "gap_censored_count": 0,
            "p50": 11.0,
            "p90": 5518.6,
            "lte_2_blocks_count": 18,
            "lte_2_blocks_ratio": 0.36
        },
        "peak_excess_bps_stats": {
            "valid_count": 50,
            "bad_excess_count": 0,
            "p50": 292.785
        },
        "quote_status_distribution": {
            "QUOTED": 37,
            "QUOTER_REVERT": 4,
            "UNPRICED_TOKEN_PAIR": 9,
            "OTHER": 0
        },
        "quote_rate": 0.74,
        "net_profit_stats": {
            "net_positive_samples_count": 12,
            "sample_net_positive_profit_sum_usdg": 450.379338,
            "weighted_net_positive_profit_sum_usdg": 450.379338,
            "weighted_net_profit_sum_usdg": 450.379338
        },
        "token_risk_verdicts_summary": {}
    }

    real_mainstream_segment = {
        "segment_name": "MAINSTREAM",
        "status": "VALID",
        "is_degenerate": False,
        "degenerate_reason": None,
        "n_samples": 100,
        "weighted_N": 50000.0,
        "duration_stats": {
            "valid_count": 100,
            "bad_close_lt_open_count": 0,
            "gap_censored_count": 0,
            "p50": 8.0,
            "p90": 20.0,
            "lte_2_blocks_count": 40,
            "lte_2_blocks_ratio": 0.40
        },
        "peak_excess_bps_stats": {
            "valid_count": 100,
            "bad_excess_count": 0,
            "p50": 2.1
        },
        "quote_status_distribution": {
            "QUOTED": 95,
            "QUOTER_REVERT": 5,
            "UNPRICED_TOKEN_PAIR": 0,
            "OTHER": 0
        },
        "quote_rate": 0.95,
        "net_profit_stats": {
            "net_positive_samples_count": 30,
            "sample_net_positive_profit_sum_usdg": 500.0,
            "weighted_net_positive_profit_sum_usdg": 2500.0,
            "weighted_net_profit_sum_usdg": 2500.0
        },
        "token_risk_verdicts_summary": {}
    }

    census_data = {
        "schema_version": "ats-longtail-census/1.0",
        "total_sampled_episodes": 150,
        "valid_segments_count": 2,
        "degenerate_segments_count": 0,
        "valid_segments": ["STOCK_TOKEN", "MAINSTREAM"],
        "degenerate_segments": [],
        "segments": {
            "STOCK_TOKEN": real_stock_segment,
            "MAINSTREAM": real_mainstream_segment,
        },
        "cross_segment_rankings": {
            "by_duration_p50": ["STOCK_TOKEN", "MAINSTREAM"],
        },
        "conclusion": "按存续块数中位数从高到低：STOCK_TOKEN(11.0 块) > MAINSTREAM(8.0 块)",
    }

    import tools.generate_panel_data as gpd
    orig_load = gpd.load_json_safe
    orig_missing = gpd.is_file_quarantined_or_missing

    def mock_missing(name):
        if name == "LONGTAIL_CENSUS.json":
            return False, Path("/tmp/mock/LONGTAIL_CENSUS.json"), "OK"
        return orig_missing(name)

    def mock_load(path):
        if path and "LONGTAIL_CENSUS.json" in str(path):
            return census_data
        return orig_load(path)

    # 1. Assert values strictly extracted from real output structure
    with patch("tools.generate_panel_data.is_file_quarantined_or_missing", side_effect=mock_missing), \
         patch("tools.generate_panel_data.load_json_safe", side_effect=mock_load):
        page16 = build_16_longtail_census()
        assert page16["missing_reason"] is None
        assert page16["evidence_badge"] == "MEASURED"
        assert len(page16["segments"]) == 2
        assert page16["conclusion"] == "按存续块数中位数从高到低：STOCK_TOKEN(11.0 块) > MAINSTREAM(8.0 块)"
        assert page16["cross_segment_rankings"] == {"by_duration_p50": ["STOCK_TOKEN", "MAINSTREAM"]}

        stock = next(s for s in page16["segments"] if s["segment"] == "STOCK_TOKEN")
        assert stock["duration_p50"] == 11.0
        assert stock["lte_2_blocks_ratio"] == 0.36
        assert stock["quote_rate"] == 0.74
        assert stock["net_positive_samples_count"] == 12
        assert stock["sample_net_positive_profit_sum_usdg"] == 450.379338
        assert stock["gap_censored_count"] == 0
        assert stock["bad_close_lt_open_count"] == 0
        assert stock["peak_excess_bps_p50"] == 292.785
        assert stock["weighted_net_positive_profit_sum_usdg"] == 450.379338
        assert stock["is_degenerate"] is False

    # 2. Assert when duration_stats is removed, duration_p50 shows missing rather than other values
    census_data_no_dur = json.loads(json.dumps(census_data))
    del census_data_no_dur["segments"]["STOCK_TOKEN"]["duration_stats"]

    def mock_load_no_dur(path):
        if path and "LONGTAIL_CENSUS.json" in str(path):
            return census_data_no_dur
        return orig_load(path)

    with patch("tools.generate_panel_data.is_file_quarantined_or_missing", side_effect=mock_missing), \
         patch("tools.generate_panel_data.load_json_safe", side_effect=mock_load_no_dur):
        page16_no_dur = build_16_longtail_census()
        stock_no_dur = next(s for s in page16_no_dur["segments"] if s["segment"] == "STOCK_TOKEN")
        assert "未知：字段缺失 duration_stats" in str(stock_no_dur["duration_p50"])
        assert stock_no_dur["duration_p50"] != 11.0
        assert stock_no_dur["duration_p50"] != "—"

    # 3. Grep assertion: generate_panel_data.py no longer contains "survival_blocks" and "le_2_blocks_pct"
    gpd_src = (Path(__file__).resolve().parent / "generate_panel_data.py").read_text(encoding="utf-8")
    assert "survival_blocks" not in gpd_src
    assert "le_2_blocks_pct" not in gpd_src



