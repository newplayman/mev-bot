#!/usr/bin/env python3
"""
Unit tests for R13-O: Latency Capture Curve and Competitor Profiler
Hermetic test suite utilizing fixtures in tests/fixtures/latency_curve/
Strictly zero synthetic data, invariant-driven assertions, zero writes to reports/audit8/
"""

import hashlib
import json
import subprocess
from pathlib import Path
import pytest

from tools.latency_capture_curve import (
    compute_empirical_block_interval,
    load_verified_sample_set,
    calculate_latency_curve,
    generate_latency_curve_svg,
    analyze_competitor_profiles,
    run_latency_capture_analysis,
    ROOT,
)

FIXTURE_DIR = ROOT / "tests" / "fixtures" / "latency_curve"
FIXTURE_STOCK_RADAR = FIXTURE_DIR / "stock_radar_slice.json"
FIXTURE_CLEAN_RADAR = FIXTURE_DIR / "radar_full_coverage_slice.json"
FIXTURE_STOCK_CACHE = FIXTURE_DIR / "stock_block_cache_slice.json"
FIXTURE_CLOSING_CACHE = FIXTURE_DIR / "closing_txs_cache.json"
FIXTURE_RECEIPTS_DIR = FIXTURE_DIR / "receipts"


def _get_tracked_audit8_hashes() -> dict[str, str]:
    """Computes SHA-256 for all git-tracked files under reports/audit8/."""
    try:
        proc = subprocess.run(
            ["git", "ls-files", "reports/audit8"],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            check=True,
        )
        files = [line.strip() for line in proc.stdout.splitlines() if line.strip()]
    except Exception:
        files = [
            str(p.relative_to(ROOT))
            for p in (ROOT / "reports" / "audit8").rglob("*")
            if p.is_file()
        ]

    hashes = {}
    for rel_path in files:
        # Exclude active background daemon target F1_HEAD_LAG_MONITOR.json if updated by external pid
        if rel_path == "reports/audit8/F1_HEAD_LAG_MONITOR.json":
            continue
        full_p = ROOT / rel_path
        if full_p.is_file():
            hashes[rel_path] = hashlib.sha256(full_p.read_bytes()).hexdigest()
    return hashes


def test_compute_empirical_block_interval():
    # Load timestamps from fixture to compute exact expected interval
    with open(FIXTURE_STOCK_CACHE, "r", encoding="utf-8") as f:
        cache_data = json.load(f)
    block_nums = sorted([int(k) for k in cache_data.keys()])
    b_min, b_max = block_nums[0], block_nums[-1]
    t_min, t_max = cache_data[str(b_min)][2], cache_data[str(b_max)][2]
    expected_interval = (t_max - t_min) / (b_max - b_min)

    interval_s, n_pts, span_b, span_s = compute_empirical_block_interval(
        stock_cache_path=FIXTURE_STOCK_CACHE
    )
    assert n_pts >= 2, f"Expected at least 2 timestamp points, got {n_pts}"
    assert span_b == (b_max - b_min), f"Span blocks mismatch: expected {b_max - b_min}, got {span_b}"
    assert span_s == (t_max - t_min), f"Span seconds mismatch: expected {t_max - t_min}, got {span_s}"
    assert abs(interval_s - expected_interval) < 1e-8, "Interval mismatch with fixture ground truth"
    assert 0.08 <= interval_s <= 0.15, f"Interval {interval_s} outside physical expected bounds"


def test_load_verified_sample_set():
    with open(FIXTURE_STOCK_RADAR, "r", encoding="utf-8") as f:
        s_data = json.load(f)
    with open(FIXTURE_CLEAN_RADAR, "r", encoding="utf-8") as f:
        c_data = json.load(f)

    expected_stock_count = len(s_data.get("verified_opportunities", []))
    expected_clean_count = len([
        op for op in c_data.get("exec_verified_summary", {}).get("verified_opportunities", [])
        if op.get("token_risk_group") == "CLEAN"
    ])
    expected_total = expected_stock_count + expected_clean_count

    stock_ops, clean_ops, all_ops, trading_days_n = load_verified_sample_set(
        stock_radar_path=FIXTURE_STOCK_RADAR,
        full_coverage_path=FIXTURE_CLEAN_RADAR,
    )

    assert len(stock_ops) == expected_stock_count, f"Expected {expected_stock_count} stock ops, got {len(stock_ops)}"
    assert len(clean_ops) == expected_clean_count, f"Expected {expected_clean_count} clean ops, got {len(clean_ops)}"
    assert len(all_ops) == expected_total, f"Expected {expected_total} total ops, got {len(all_ops)}"
    assert trading_days_n < 3, f"Expected trading days n < 3, got {trading_days_n}"

    for op in all_ops:
        assert "open_block" in op
        assert "net_profit_usdg" in op
        assert op["net_profit_usdg"] > 0, f"Opportunity {op.get('episode_id')} net profit not positive"


def test_latency_curve_monotonicity_and_invariants():
    stock_ops, clean_ops, all_ops, trading_days_n = load_verified_sample_set(
        stock_radar_path=FIXTURE_STOCK_RADAR,
        full_coverage_path=FIXTURE_CLEAN_RADAR,
    )
    interval_s, _, _, _ = compute_empirical_block_interval(stock_cache_path=FIXTURE_STOCK_CACHE)

    res = calculate_latency_curve(
        stock_ops=stock_ops,
        clean_ops=clean_ops,
        block_interval_sec=interval_s,
        trading_days_n=trading_days_n,
    )

    expected_closed = len([op for op in all_ops if op.get("is_closed")])
    expected_unclosed = len([op for op in all_ops if not op.get("is_closed")])

    assert res["total_closed_opportunities_count"] == expected_closed
    assert res["total_unclosed_opportunities_count"] == expected_unclosed
    assert len(res["curve_points"]) == 7

    # Invariant: Monotonicity
    prev_count = 999999
    prev_profit = float("inf")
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
        assert "DEGENERATE" in td["reason"] or "n=" in td["reason"]

        # Dynamic formula verification from underlying fixture ops
        l_sec = pt["reaction_latency_ms"] / 1000.0
        expected_cap_ops = [
            op for op in all_ops
            if op.get("is_closed") and (op["duration_blocks"] * interval_s) > l_sec
        ]
        assert curr_count == len(expected_cap_ops)
        assert abs(curr_profit - round(sum(op["net_profit_usdg"] for op in expected_cap_ops), 4)) < 1e-4


def test_competitor_profiles_and_routes():
    _, _, all_ops, _ = load_verified_sample_set(
        stock_radar_path=FIXTURE_STOCK_RADAR,
        full_coverage_path=FIXTURE_CLEAN_RADAR,
    )

    # 1. Test analysis with closing_cache_path
    comp = analyze_competitor_profiles(
        all_ops=all_ops,
        closing_cache_path=FIXTURE_CLOSING_CACHE,
    )
    top = comp.get("top_5_closers", [])
    assert len(top) > 0, "Expected at least 1 top closer from fixture"
    assert len(top) <= 5

    for profile in top:
        assert profile["closed_opportunities_count"] > 0
        assert profile["target_contract"].startswith("0x")
        assert len(profile["target_contract"]) == 42
        assert profile["gas_metrics"]["min_gas_used"] <= profile["gas_metrics"]["max_gas_used"]
        assert profile["block_diff_distribution"]["min_blocks"] <= profile["block_diff_distribution"]["max_blocks"]

    routes = comp.get("verified_sample_routes", [])
    assert len(routes) == 3, f"Expected 3 verified routes, got {len(routes)}"
    for r in routes:
        assert r["is_dedicated_arbitrage_contract"] is True
        assert len(r["transaction_hash"]) == 66
        assert r["touched_entities_count"] >= 1
        assert r["gas_used"] > 0
        assert r["block_number"] > 0

    # 2. Test analysis with receipt_dir
    comp_dir = analyze_competitor_profiles(
        all_ops=all_ops,
        receipt_dir=FIXTURE_RECEIPTS_DIR,
    )
    assert "top_5_closers" in comp_dir


def test_svg_generation(tmp_path):
    stock_ops, clean_ops, all_ops, trading_days_n = load_verified_sample_set(
        stock_radar_path=FIXTURE_STOCK_RADAR,
        full_coverage_path=FIXTURE_CLEAN_RADAR,
    )
    interval_s, _, _, _ = compute_empirical_block_interval(stock_cache_path=FIXTURE_STOCK_CACHE)
    curve_data = calculate_latency_curve(stock_ops, clean_ops, interval_s, trading_days_n)

    svg_file = tmp_path / "test_curve.svg"
    svg_content = generate_latency_curve_svg(curve_data["curve_points"], svg_file)

    assert svg_file.exists()
    assert svg_content.startswith("<svg")
    assert "</svg>" in svg_content
    assert "Chengdu Feed" in svg_content
    assert "us-east-2" in svg_content
    assert "Capturable Net Profit" in svg_content


def test_end_to_end_analysis(tmp_path):
    out_json = tmp_path / "LATENCY_CAPTURE_CURVE.json"
    out_svg = tmp_path / "LATENCY_CAPTURE_CURVE.svg"

    report = run_latency_capture_analysis(
        stock_radar_path=FIXTURE_STOCK_RADAR,
        full_coverage_path=FIXTURE_CLEAN_RADAR,
        stock_cache_path=FIXTURE_STOCK_CACHE,
        closing_cache_path=FIXTURE_CLOSING_CACHE,
        output_json_path=out_json,
        output_svg_path=out_svg,
    )

    assert report["status"] == "COMPLETED"
    assert out_json.exists(), "Output JSON not written to tmp_path"
    assert out_svg.exists(), "Output SVG not written to tmp_path"

    conclusions = report["conclusions"]
    assert "answer_chengdu_deployment" in conclusions
    assert "answer_us_east_2_deployment" in conclusions
    assert "answer_incremental_value" in conclusions


def test_reports_audit8_unmodified_guardian(tmp_path):
    """
    Guardian test: Verifies that running end-to-end analysis and tests
    leaves all tracked files under reports/audit8/ strictly unmodified.
    """
    before_hashes = _get_tracked_audit8_hashes()

    # Run analysis using tmp_path
    out_json = tmp_path / "LATENCY_CAPTURE_CURVE.json"
    out_svg = tmp_path / "LATENCY_CAPTURE_CURVE.svg"
    run_latency_capture_analysis(
        stock_radar_path=FIXTURE_STOCK_RADAR,
        full_coverage_path=FIXTURE_CLEAN_RADAR,
        stock_cache_path=FIXTURE_STOCK_CACHE,
        closing_cache_path=FIXTURE_CLOSING_CACHE,
        output_json_path=out_json,
        output_svg_path=out_svg,
    )

    after_hashes = _get_tracked_audit8_hashes()

    # Compare hashes
    assert before_hashes == after_hashes, (
        f"Guardian assertion failed: reports/audit8/ files were modified!\n"
        f"Diff: {set(before_hashes.items()) ^ set(after_hashes.items())}"
    )

    # In particular, ensure LATENCY_CAPTURE_CURVE.json and .svg are unchanged
    json_path = "reports/audit8/LATENCY_CAPTURE_CURVE.json"
    svg_path = "reports/audit8/LATENCY_CAPTURE_CURVE.svg"
    assert before_hashes.get(json_path) == after_hashes.get(json_path)
    assert before_hashes.get(svg_path) == after_hashes.get(svg_path)
