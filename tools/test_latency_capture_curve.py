#!/usr/bin/env python3
"""
Unit tests for R13-O: Latency Capture Curve and Competitor Profiler
"""

import json
from pathlib import Path
import pytest

from tools.latency_capture_curve import (
    compute_empirical_block_interval,
    load_verified_sample_set,
    calculate_latency_curve,
    generate_latency_curve_svg,
    analyze_competitor_profiles,
    run_latency_capture_analysis,
    OUTPUT_CURVE_JSON,
    OUTPUT_CURVE_SVG,
)


def test_compute_empirical_block_interval():
    interval_s, n_pts, span_b, span_s = compute_empirical_block_interval()
    assert n_pts >= 2, f"Expected at least 2 timestamp points, got {n_pts}"
    assert span_b > 100000, f"Expected span > 100k blocks, got {span_b}"
    assert span_s > 10000, f"Expected span > 10k seconds, got {span_s}"
    # RH chain expected block interval is ~0.10s (0.09s to 0.12s)
    assert 0.09 <= interval_s <= 0.12, f"Block interval {interval_s} out of expected range"


def test_load_verified_sample_set():
    stock_ops, clean_ops, all_ops, trading_days_n = load_verified_sample_set()
    assert len(stock_ops) == 33, f"Expected 33 stock ops, got {len(stock_ops)}"
    assert len(clean_ops) == 5, f"Expected 5 clean ops, got {len(clean_ops)}"
    assert len(all_ops) == 38, f"Expected 38 total ops, got {len(all_ops)}"
    assert trading_days_n < 3, f"Expected trading days n < 3, got {trading_days_n}"

    for op in all_ops:
        assert "open_block" in op
        assert "net_profit_usdg" in op
        assert op["net_profit_usdg"] > 0, f"Opportunity {op['episode_id']} not positive"


def test_latency_curve_monotonicity_and_values():
    stock_ops, clean_ops, all_ops, trading_days_n = load_verified_sample_set()
    interval_s, _, _, _ = compute_empirical_block_interval()

    res = calculate_latency_curve(
        stock_ops=stock_ops,
        clean_ops=clean_ops,
        block_interval_sec=interval_s,
        trading_days_n=trading_days_n,
    )

    assert res["total_closed_opportunities_count"] == 28
    assert res["total_unclosed_opportunities_count"] == 10
    assert len(res["curve_points"]) == 7

    # Monotonicity check
    prev_count = 9999
    prev_profit = 999999.0
    for pt in res["curve_points"]:
        curr_count = pt["capturable_opportunities_count"]
        curr_profit = pt["capturable_net_profit_usdg"]
        assert curr_count <= prev_count, f"Count increased at L={pt['reaction_latency_ms']}"
        assert curr_profit <= prev_profit, f"Profit increased at L={pt['reaction_latency_ms']}"
        prev_count = curr_count
        prev_profit = curr_profit

        # Extrapolation rule check: n < 3 -> DEGENERATE
        td = pt["trading_day_scaled"]
        assert td["status"] == "DEGENERATE"
        assert td["scaled_daily_usdg"] is None

    # Specific milestone checks
    pt_100 = res["curve_points"][0]
    assert pt_100["reaction_latency_ms"] == 100
    assert pt_100["capturable_opportunities_count"] == 28
    assert abs(pt_100["capturable_net_profit_usdg"] - 466.0920) < 0.01

    pt_250 = res["curve_points"][1]
    assert pt_250["reaction_latency_ms"] == 250
    assert pt_250["capturable_opportunities_count"] == 14
    assert abs(pt_250["capturable_net_profit_usdg"] - 107.5513) < 0.01


def test_competitor_profiles_and_routes():
    _, _, all_ops, _ = load_verified_sample_set()
    comp = analyze_competitor_profiles(all_ops)

    top5 = comp.get("top_5_closers", [])
    assert len(top5) == 5, f"Expected 5 top closers, got {len(top5)}"

    # Top closer check
    top1 = top5[0]
    assert top1["closed_opportunities_count"] == 6
    assert top1["gas_metrics"]["mean_gas_used"] > 500000

    routes = comp.get("verified_sample_routes", [])
    assert len(routes) == 3, f"Expected 3 verified routes, got {len(routes)}"
    for r in routes:
        assert r["is_dedicated_arbitrage_contract"] is True
        assert r["touched_entities_count"] >= 3
        assert len(r["transaction_hash"]) == 66


def test_svg_generation(tmp_path):
    stock_ops, clean_ops, all_ops, trading_days_n = load_verified_sample_set()
    interval_s, _, _, _ = compute_empirical_block_interval()
    curve_data = calculate_latency_curve(stock_ops, clean_ops, interval_s, trading_days_n)

    svg_file = tmp_path / "test_curve.svg"
    svg_content = generate_latency_curve_svg(curve_data["curve_points"], svg_file)

    assert svg_file.exists()
    assert svg_content.startswith("<svg")
    assert "</svg>" in svg_content
    assert "Chengdu Feed" in svg_content
    assert "us-east-2" in svg_content
    assert "Capturable Net Profit" in svg_content


def test_end_to_end_analysis():
    report = run_latency_capture_analysis()
    assert report["status"] == "COMPLETED"
    assert OUTPUT_CURVE_JSON.exists()
    assert OUTPUT_CURVE_SVG.exists()

    conclusions = report["conclusions"]
    assert "answer_chengdu_deployment" in conclusions
    assert "answer_us_east_2_deployment" in conclusions
    assert "answer_incremental_value" in conclusions
