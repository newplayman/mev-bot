#!/usr/bin/env python3
"""
tools/test_rh_radar_rollup.py -- Unit and integration tests for tools/rh_radar_rollup.py.

Tests:
  - De-duplication runs including gap handling (gap <= 1 collapses, gap > 1 splits).
  - STALE flag boundary (K-1 vs K consecutive reports with |Δpeak_excess_bps| < eps).
  - HOOK_RISK / UNKNOWN_HOOKS / CLEAN tagging on V4 and non-V4 pools.
  - Corrupt or invalid reports listed in corrupt_or_invalid_files (never silently skipped).
  - Headline and risk bucketing (unflagged vs flagged).
  - Concentration and per-day table calculations.
  - End-to-end CLI execution with JSON and Markdown outputs.
"""
# TEST_FIXTURE_ONLY
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.rh_radar_rollup import (
    GRID_MAX_USDG,
    build_radar_rollup,
    classify_opportunity_size_grid,
    classify_pair_hooks,
    classify_v4_hook,
    deduplicate_radar_episodes,
    evaluate_stale_persistent,
    load_hourly_reports,
    load_pool_registry,
    render_markdown,
)


def _make_report(
    timestamp_utc: str,
    quoted_episodes: List[Dict[str, Any]],
    schema_version: str = "ats-rh-radar-hourly/1.2",
) -> Dict[str, Any]:
    return {
        "schema_version": schema_version,
        "timestamp_utc": timestamp_utc,
        "dry_run": False,
        "scanned_segments_count": 1,
        "quoted_count": len(quoted_episodes),
        "episode_details": {
            "quoted": quoted_episodes,
            "unquoted": [],
            "implausible_excess": [],
            "liquidity_filtered": [],
        },
    }


def _make_quote(
    pool_a: str = "0xpoola",
    pool_b: str = "0xpoolb",
    venue_a: str = "uniswap_v3",
    venue_b: str = "uniswap_v3",
    peak_excess_bps: float = 145.0,
    net_profit_usdg: float = 10.0,
    is_net_positive: bool = True,
    direction: int = 0,
    quote_block_number: int = 1000,
) -> Dict[str, Any]:
    return {
        "pool_a": pool_a,
        "pool_b": pool_b,
        "venue_a": venue_a,
        "venue_b": venue_b,
        "peak_excess_bps": peak_excess_bps,
        "net_profit_usdg": net_profit_usdg,
        "is_net_positive": is_net_positive,
        "direction": direction,
        "quote_block_number": quote_block_number,
        "evidence_level": "QUOTED",
    }


# ============================================================================
# 1. De-duplication and Gap Handling Tests
# ============================================================================

def test_dedup_consecutive_reports_collapses_to_one():
    # Reports at indices 0, 1, 2 with quotes for the same pair.
    # Gap = 1 between adjacent indices. Should collapse to 1 opportunity
    # valued at MAX(10.0, 25.0, 15.0) = 25.0.
    r0 = _make_report("2026-09-24T10:00:00Z", [_make_quote(net_profit_usdg=10.0)])
    r1 = _make_report("2026-09-24T11:00:00Z", [_make_quote(net_profit_usdg=25.0)])
    r2 = _make_report("2026-09-24T12:00:00Z", [_make_quote(net_profit_usdg=15.0)])

    res = deduplicate_radar_episodes([r0, r1, r2], registry_pools=None)
    opps = res["all_unique_opportunities"]
    assert len(opps) == 1
    assert opps[0]["net_profit_usdg"] == 25.0
    assert opps[0]["report_indices_count"] == 3
    assert opps[0]["quotes_count"] == 3
    assert opps[0]["first_report_index"] == 0
    assert opps[0]["last_report_index"] == 2


def test_dedup_gap_handling_multiple_quotes_same_report_and_gaps():
    # Test gap handling:
    # - In report index 0: two quotes for the same pair (profit 5.0 and 8.0) -> gap 0 <= 1
    # - In report index 1: one quote (profit 12.0) -> gap 1 <= 1 (part of Run 1)
    # - In report index 2: NO quote for this pair
    # - In report index 3: one quote (profit 20.0) -> gap 3 - 1 = 2 > 1 (breaks Run 1, starts Run 2)
    # - In report index 4: one quote (profit 18.0) -> gap 4 - 3 = 1 <= 1 (part of Run 2)
    r0 = _make_report("2026-09-24T10:00:00Z", [
        _make_quote(net_profit_usdg=5.0),
        _make_quote(net_profit_usdg=8.0),
    ])
    r1 = _make_report("2026-09-24T11:00:00Z", [_make_quote(net_profit_usdg=12.0)])
    r2 = _make_report("2026-09-24T12:00:00Z", [])  # no quote for this pair
    r3 = _make_report("2026-09-24T13:00:00Z", [_make_quote(net_profit_usdg=20.0)])
    r4 = _make_report("2026-09-24T14:00:00Z", [_make_quote(net_profit_usdg=18.0)])

    res = deduplicate_radar_episodes([r0, r1, r2, r3, r4], registry_pools=None)
    opps = res["all_unique_opportunities"]
    assert len(opps) == 2, f"Expected 2 opportunities, got {len(opps)}"

    # Sort by first_report_index for deterministic checking
    opps_by_start = sorted(opps, key=lambda x: x["first_report_index"])

    # Run 1: reports 0, 1 -> max profit 12.0, 3 total quotes, 2 distinct reports
    assert opps_by_start[0]["first_report_index"] == 0
    assert opps_by_start[0]["last_report_index"] == 1
    assert opps_by_start[0]["report_indices_count"] == 2
    assert opps_by_start[0]["quotes_count"] == 3
    assert opps_by_start[0]["net_profit_usdg"] == 12.0

    # Run 2: reports 3, 4 -> max profit 20.0, 2 total quotes, 2 distinct reports
    assert opps_by_start[1]["first_report_index"] == 3
    assert opps_by_start[1]["last_report_index"] == 4
    assert opps_by_start[1]["report_indices_count"] == 2
    assert opps_by_start[1]["quotes_count"] == 2
    assert opps_by_start[1]["net_profit_usdg"] == 20.0


def test_dedup_directed_pairs_kept_separate():
    # (A, B) vs (B, A) should be treated as two independent opportunities.
    r0 = _make_report("2026-09-24T10:00:00Z", [
        _make_quote(pool_a="0xaaa", pool_b="0xbbb", net_profit_usdg=10.0),
        _make_quote(pool_a="0xbbb", pool_b="0xaaa", net_profit_usdg=15.0),
    ])
    res = deduplicate_radar_episodes([r0], registry_pools=None)
    opps = res["all_unique_opportunities"]
    assert len(opps) == 2
    pairs = {(o["pool_a"], o["pool_b"]) for o in opps}
    assert pairs == {("0xaaa", "0xbbb"), ("0xbbb", "0xaaa")}


# ============================================================================
# 2. STALE_PERSISTENT Flag Boundary Tests (K-1 vs K)
# ============================================================================

def test_stale_flag_boundary_k_minus_1_vs_k():
    # Boundary test for K=3, eps=1.0:
    # 2 reports (K-1) with identical peak_excess_bps: NOT stale
    is_stale, streak = evaluate_stale_persistent([145.0, 145.0], stale_k=3, stale_eps_bps=1.0)
    assert is_stale is False
    assert streak == 2

    # 3 reports (K) with |diff| < 1.0 (e.g. 145.0, 145.5, 145.2): STALE
    is_stale, streak = evaluate_stale_persistent([145.0, 145.5, 145.2], stale_k=3, stale_eps_bps=1.0)
    assert is_stale is True
    assert streak == 3

    # 3 reports where one transition has |diff| >= 1.0 (e.g. 145.0, 145.2, 147.0): NOT stale
    is_stale, streak = evaluate_stale_persistent([145.0, 145.2, 147.0], stale_k=3, stale_eps_bps=1.0)
    assert is_stale is False
    assert streak == 2


def test_stale_flag_within_longer_run():
    # 5 reports where reports 1, 2, 3 form a streak of 3 with |diff| < 1.0
    series = [100.0, 145.0, 145.2, 145.4, 200.0]
    is_stale, streak = evaluate_stale_persistent(series, stale_k=3, stale_eps_bps=1.0)
    assert is_stale is True
    assert streak == 3


# ============================================================================
# 3. HOOK_RISK / UNKNOWN_HOOKS / CLEAN Tagging Tests
# ============================================================================

def test_v4_hook_tagging_with_registry():
    registry_data = {
        "pools": {
            # V4 pool with hooks != 0
            "0xhooked_v4": {
                "venue": "uniswap_v4",
                "hooks": "0x0000000000000000000000000000000000000140",
            },
            # V4 pool with zero hooks
            "0xclean_v4": {
                "venue": "uniswap_v4",
                "hooks": "0x0000000000000000000000000000000000000000",
            },
            # V4 pool with missing hooks field
            "0xunknown_v4": {
                "venue": "uniswap_v4",
            },
            # V3 pool
            "0xv3_pool": {
                "venue": "uniswap_v3",
                "is_v3": True,
            },
        }
    }
    registry = {k.lower(): v for k, v in registry_data["pools"].items()}

    # Non-V4 is CLEAN
    assert classify_v4_hook("0xv3_pool", "uniswap_v3", registry) == "CLEAN"

    # V4 with hooks != 0 is HOOK_RISK
    assert classify_v4_hook("0xhooked_v4", "uniswap_v4", registry) == "HOOK_RISK"

    # V4 with hooks == 0 is CLEAN
    assert classify_v4_hook("0xclean_v4", "uniswap_v4", registry) == "CLEAN"

    # V4 with missing hooks field is UNKNOWN_HOOKS
    assert classify_v4_hook("0xunknown_v4", "uniswap_v4", registry) == "UNKNOWN_HOOKS"

    # V4 pool not in registry is UNKNOWN_HOOKS
    assert classify_v4_hook("0xunregistered_v4", "uniswap_v4", registry) == "UNKNOWN_HOOKS"

    # V4 pool when registry is None is UNKNOWN_HOOKS
    assert classify_v4_hook("0xhooked_v4", "uniswap_v4", None) == "UNKNOWN_HOOKS"


def test_classify_pair_hooks():
    registry = {
        "0xhooked": {"venue": "uniswap_v4", "hooks": "0x0000000000000000000000000000000000000140"},
        "0xclean": {"venue": "uniswap_v4", "hooks": "0x0000000000000000000000000000000000000000"},
        "0xunknown": {"venue": "uniswap_v4"},
        "0xv3": {"venue": "uniswap_v3", "is_v3": True},
    }

    # Clean + Clean -> None
    flag, st_a, st_b = classify_pair_hooks("0xclean", "0xv3", "uniswap_v4", "uniswap_v3", registry)
    assert flag is None
    assert st_a == "CLEAN" and st_b == "CLEAN"

    # Hooked + Clean -> HOOK_RISK
    flag, st_a, st_b = classify_pair_hooks("0xhooked", "0xv3", "uniswap_v4", "uniswap_v3", registry)
    assert flag == "HOOK_RISK"
    assert st_a == "HOOK_RISK" and st_b == "CLEAN"

    # Unknown + Clean -> UNKNOWN_HOOKS
    flag, st_a, st_b = classify_pair_hooks("0xunknown", "0xv3", "uniswap_v4", "uniswap_v3", registry)
    assert flag == "UNKNOWN_HOOKS"
    assert st_a == "UNKNOWN_HOOKS" and st_b == "CLEAN"

    # Hooked + Unknown -> HOOK_RISK (hook risk takes priority)
    flag, st_a, st_b = classify_pair_hooks("0xhooked", "0xunknown", "uniswap_v4", "uniswap_v4", registry)
    assert flag == "HOOK_RISK"
    assert st_a == "HOOK_RISK" and st_b == "UNKNOWN_HOOKS"


# ============================================================================
# 4. Corrupt and Missing Report Files Handling Tests
# ============================================================================

def test_corrupt_reports_listed_never_silently_skipped(tmp_path: Path):
    reports_dir = tmp_path / "hourly"
    reports_dir.mkdir()

    # 1 valid report
    valid_data = _make_report("2026-09-24T10:00:00Z", [_make_quote(net_profit_usdg=10.0)])
    (reports_dir / "rh_radar_hourly_valid.json").write_text(json.dumps(valid_data), encoding="utf-8")

    # 1 corrupt syntax file
    (reports_dir / "rh_radar_hourly_corrupt.json").write_text("{invalid json", encoding="utf-8")

    # 1 file with missing episode_details
    bad_schema = {"schema_version": "ats-rh-radar-hourly/1.2", "timestamp_utc": "2026-09-24T11:00:00Z"}
    (reports_dir / "rh_radar_hourly_bad_schema.json").write_text(json.dumps(bad_schema), encoding="utf-8")

    valid_reps, corrupt_files = load_hourly_reports(reports_dir)
    assert len(valid_reps) == 1
    assert len(corrupt_files) == 2

    corrupt_paths = [c["path"] for c in corrupt_files]
    assert any("rh_radar_hourly_corrupt.json" in p for p in corrupt_paths)
    assert any("rh_radar_hourly_bad_schema.json" in p for p in corrupt_paths)

    # Rollup should execute and include corrupt_files
    rollup = build_radar_rollup(reports_dir)
    assert rollup["status"] == "OK"
    assert len(rollup["corrupt_or_invalid_files"]) == 2
    assert rollup["raw_totals"]["valid_reports_count"] == 1


def test_empty_reports_dir_is_degenerate(tmp_path: Path):
    empty_dir = tmp_path / "empty"
    empty_dir.mkdir()
    rollup = build_radar_rollup(empty_dir)
    assert rollup["status"] == "DEGENERATE"
    assert rollup["unique_opportunities_total"]["count"] == 0
    assert rollup["headline_unflagged"]["count"] == 0


# ============================================================================
# 5. Bucketing, Concentration, Per-Day, and Markdown Tests
# ============================================================================

def test_rollup_bucketing_and_concentration(tmp_path: Path):
    reports_dir = tmp_path / "hourly"
    reports_dir.mkdir()

    reg_file = tmp_path / "registry.json"
    registry_content = {
        "pools": {
            "0xhook": {"venue": "uniswap_v4", "hooks": "0x0000000000000000000000000000000000000140"},
            "0xclean": {"venue": "uniswap_v3", "is_v3": True},
        }
    }
    reg_file.write_text(json.dumps(registry_content), encoding="utf-8")

    # Day 1: 3 hours
    # Opportunity 1: Clean pair, 3 hours, volatile bps -> Headline
    # Opportunity 2: Hooked pair, 3 hours, constant bps -> HOOK_RISK + STALE_PERSISTENT
    for hour, bps in enumerate([100.0, 110.0, 120.0]):
        ts = f"2026-09-24T{10+hour:02d}:00:00Z"
        q1 = _make_quote(pool_a="0xclean1", pool_b="0xclean2", venue_a="uniswap_v3", venue_b="uniswap_v3",
                         peak_excess_bps=bps, net_profit_usdg=10.0 + hour)
        q2 = _make_quote(pool_a="0xhook", pool_b="0xclean", venue_a="uniswap_v4", venue_b="uniswap_v3",
                         peak_excess_bps=145.0, net_profit_usdg=50.0)
        rep = _make_report(ts, [q1, q2])
        (reports_dir / f"rep_{hour}.json").write_text(json.dumps(rep), encoding="utf-8")

    rollup = build_radar_rollup(reports_dir, registry_path=reg_file, stale_k=3, stale_eps_bps=1.0)
    assert rollup["status"] == "OK"
    assert rollup["raw_totals"]["raw_net_positive_quotes_count"] == 6

    # 2 de-duplicated opportunities:
    # Opp 1: net profit = max(10, 11, 12) = 12.0, clean
    # Opp 2: net profit = 50.0, flags = ['HOOK_RISK', 'STALE_PERSISTENT']
    assert rollup["unique_opportunities_total"]["count"] == 2
    assert rollup["unique_opportunities_total"]["sum_usdg"] == 62.0

    # Headline should contain only Opp 1
    assert rollup["headline_unflagged"]["count"] == 1
    assert rollup["headline_unflagged"]["sum_usdg"] == 12.0

    # Hook risk bucket should contain Opp 2
    assert rollup["flagged_buckets"]["hook_risk"]["count"] == 1
    assert rollup["flagged_buckets"]["hook_risk"]["sum_usdg"] == 50.0

    # Stale bucket should contain Opp 2
    assert rollup["flagged_buckets"]["stale_persistent"]["count"] == 1

    # Concentration check
    assert rollup["concentration"]["top1_share"] == round(50.0 / 62.0, 4)
    assert len(rollup["concentration"]["top10_pairs"]) == 2

    # Per-day table check
    assert len(rollup["per_day"]) == 1
    day_row = rollup["per_day"][0]
    assert day_row["day_utc"] == "2026-09-24"
    assert day_row["unique_opp_count"] == 2
    assert day_row["headline_count"] == 1

    # Markdown rendering
    md = render_markdown(rollup)
    assert "# RH Radar 小时报告汇总与风险排查" in md
    assert "Headline（无任何风险标记的干净独立机会）：1 笔" in md
    assert "0xhook" in md or "HOOK_RISK" in md


# ============================================================================
# 6. End-to-End CLI Execution
# ============================================================================

def test_cli_e2e_execution(tmp_path: Path):
    reports_dir = tmp_path / "hourly"
    reports_dir.mkdir()
    rep = _make_report("2026-09-24T10:00:00Z", [_make_quote(net_profit_usdg=10.0)])
    (reports_dir / "rep_0.json").write_text(json.dumps(rep), encoding="utf-8")

    out_json = tmp_path / "rollup.json"
    out_md = tmp_path / "rollup.md"

    cmd = [
        sys.executable,
        str(ROOT / "tools" / "rh_radar_rollup.py"),
        "--reports-dir", str(reports_dir),
        "--out-json", str(out_json),
        "--out-md", str(out_md),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr
    assert out_json.is_file()
    assert out_md.is_file()

    saved_json = json.loads(out_json.read_text(encoding="utf-8"))
    assert saved_json["schema_version"] == "ats-rh-radar-rollup/1.0"
    assert saved_json["headline_unflagged"]["count"] == 1


# ============================================================================
# 7. Grid Saturation & Older-Schema SIZE_UNKNOWN Tests (R20)
# ============================================================================

def test_classify_opportunity_size_grid_boundaries():
    assert GRID_MAX_USDG == 10000.0

    # Grid max: 10,000 USDG
    assert classify_opportunity_size_grid(10000) == "GRID_SATURATED"
    assert classify_opportunity_size_grid(10000.0) == "GRID_SATURATED"
    assert classify_opportunity_size_grid("10000") == "GRID_SATURATED"

    # Within 1e-6 relative tolerance (10,000 * 1e-6 = 0.01)
    assert classify_opportunity_size_grid(10000.009) == "GRID_SATURATED"
    assert classify_opportunity_size_grid(9999.991) == "GRID_SATURATED"

    # Outside tolerance
    assert classify_opportunity_size_grid(10000.02) == "CLEAN"
    assert classify_opportunity_size_grid(9999.98) == "CLEAN"

    # Other grid points
    assert classify_opportunity_size_grid(25.0) == "CLEAN"
    assert classify_opportunity_size_grid(300.0) == "CLEAN"
    assert classify_opportunity_size_grid(3000.0) == "CLEAN"

    # Older-schema / missing / invalid
    assert classify_opportunity_size_grid(None) == "SIZE_UNKNOWN"
    assert classify_opportunity_size_grid(0.0) == "SIZE_UNKNOWN"
    assert classify_opportunity_size_grid(-50.0) == "SIZE_UNKNOWN"
    assert classify_opportunity_size_grid("invalid") == "SIZE_UNKNOWN"


def test_rollup_grid_saturated_excluded_from_headline(tmp_path: Path):
    """Grid saturated opportunity (optimal_size_usdg = 10,000 USDG) must be
    tagged GRID_SATURATED and EXCLUDED from headline_unflagged."""
    reports_dir = tmp_path / "hourly"
    reports_dir.mkdir()

    # Opportunity 1: Clean non-saturated (3,000 USDG size, profit 15.0)
    q1 = _make_quote(
        pool_a="0xclean_a", pool_b="0xclean_b", net_profit_usdg=15.0,
    )
    q1["optimal_size_usdg"] = 3000.0

    # Opportunity 2: Grid saturated (10,000 USDG size, profit 200.0)
    q2 = _make_quote(
        pool_a="0xsat_a", pool_b="0xsat_b", net_profit_usdg=200.0,
    )
    q2["optimal_size_usdg"] = 10000.0

    rep = _make_report("2026-09-24T10:00:00Z", [q1, q2])
    (reports_dir / "rep_0.json").write_text(json.dumps(rep), encoding="utf-8")

    rollup = build_radar_rollup(reports_dir)
    assert rollup["status"] == "OK"
    assert rollup["unique_opportunities_total"]["count"] == 2

    # Headline EXCLUDES the grid-saturated opportunity
    assert rollup["headline_unflagged"]["count"] == 1
    assert rollup["headline_unflagged"]["sum_usdg"] == 15.0

    # Separate bucket counts and sums
    fb = rollup["flagged_buckets"]
    assert fb["grid_saturated"]["count"] == 1
    assert fb["grid_saturated"]["sum_usdg"] == 200.0
    assert fb["grid_saturated_only"]["count"] == 1
    assert fb["grid_saturated_only"]["sum_usdg"] == 200.0

    # Unique opportunity has flags and size attributes
    opps = rollup["top20_unique_opportunities"]
    sat_opp = next(o for o in opps if o["pool_a"] == "0xsat_a")
    assert "GRID_SATURATED" in sat_opp["flags"]
    assert sat_opp["is_grid_saturated"] is True
    assert sat_opp["size_flag"] == "GRID_SATURATED"
    assert sat_opp["optimal_size_usdg"] == 10000.0

    clean_opp = next(o for o in opps if o["pool_a"] == "0xclean_a")
    assert not clean_opp["flags"]
    assert clean_opp["is_grid_saturated"] is False
    assert clean_opp["size_flag"] == "CLEAN"


def test_rollup_size_unknown_older_schema_not_excluded_from_headline(tmp_path: Path):
    """Older-schema entries lacking optimal_size_usdg must be marked SIZE_UNKNOWN,
    reported in separate bucket, not silently dropped, and NOT excluded from headline."""
    reports_dir = tmp_path / "hourly"
    reports_dir.mkdir()

    # Opportunity 1: Older schema lacking optimal_size_usdg entirely (profit 10.0)
    q1 = _make_quote(
        pool_a="0xolder_a", pool_b="0xolder_b", net_profit_usdg=10.0,
    )
    assert "optimal_size_usdg" not in q1

    # Opportunity 2: Another older schema lacking optimal_size_usdg with hook risk (profit 50.0)
    q2 = _make_quote(
        pool_a="0xhook_a", pool_b="0xolder_b", venue_a="uniswap_v4", net_profit_usdg=50.0,
    )

    reg_file = tmp_path / "registry.json"
    reg_file.write_text(json.dumps({
        "pools": {"0xhook_a": {"venue": "uniswap_v4", "hooks": "0x" + "1" * 40}}
    }), encoding="utf-8")

    rep = _make_report("2026-09-24T10:00:00Z", [q1, q2])
    (reports_dir / "rep_0.json").write_text(json.dumps(rep), encoding="utf-8")

    rollup = build_radar_rollup(reports_dir, registry_path=reg_file)
    assert rollup["status"] == "OK"
    assert rollup["unique_opportunities_total"]["count"] == 2

    # Older-schema entry lacking optimal_size_usdg is NOT excluded from headline (if clean of hooks/stale)
    assert rollup["headline_unflagged"]["count"] == 1
    assert rollup["headline_unflagged"]["sum_usdg"] == 10.0

    # Both older-schema entries are tracked in size_unknown bucket
    fb = rollup["flagged_buckets"]
    assert fb["size_unknown"]["count"] == 2
    assert fb["size_unknown"]["sum_usdg"] == 60.0

    # Rule is stated in the output
    assert "size_unknown_rule" in rollup
    assert "not excluded from headline" in rollup["size_unknown_rule"]

    md = render_markdown(rollup)
    assert "SIZE_UNKNOWN 规则" in md
    assert "GRID_SATURATED 判据" in md
    assert "含 GRID_SATURATED" in md
    assert "含 SIZE_UNKNOWN" in md

