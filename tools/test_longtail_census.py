#!/usr/bin/env python3
# TEST_FIXTURE_ONLY
"""
tools/test_longtail_census.py: Hermetic Unit Tests for longtail_census.py
Tests:
- Segment priority (STOCK_TOKEN > V4_HOOKS > V4_DYNAMIC_FEE > V4_PLAIN > MAINSTREAM > NICHE_V3_FORK > OTHER_V2 > LONGTAIL_OTHER)
- Dynamic fee flag (0x800000) recognition
- Gap intersection censoring
- close < open bad data rejection
- |peak_excess_bps| >= 1e6 rejection
- n_samples < 20 -> DEGENERATE marking and exclusion from cross-segment ranking
- Weighted net profit sum calculation (strictly no 24h extrapolation)
- Conclusion dynamically flips based on data
- Stock token loading priority (registry data file -> --stock-radar -> NOT_EVALUATED, zero hardcoded fallback)
"""

import json
import tempfile
from pathlib import Path
from typing import Any, Dict, List

import pytest

from tools.longtail_census import (
    ALL_SEGMENTS,
    classify_segment,
    compute_percentile,
    generate_markdown_report,
    load_stock_tokens,
    run_census,
)


def test_percentile_calculation():
    data = [10.0, 20.0, 30.0, 40.0, 50.0]
    assert compute_percentile(data, 50) == 30.0
    assert compute_percentile(data, 0) == 10.0
    assert compute_percentile(data, 100) == 50.0
    assert compute_percentile([], 50) is None
    assert compute_percentile([42.0], 50) == 42.0


def test_segment_priority_stock_vs_v4_hooks():
    """An episode matching both STOCK_TOKEN and V4_HOOKS must classify as STOCK_TOKEN."""
    stock_tokens = {"0x1111111111111111111111111111111111111111"}
    registry = {
        "pools": {
            "0xpool1": {
                "venue": "uniswap_v4",
                "is_v4": True,
                "hooks": "0x0000000000000000000000000000000000000140",
            },
            "0xpool2": {"venue": "uniswap_v3", "is_v4": False},
        }
    }
    episode = {
        "tokens": ["0x1111111111111111111111111111111111111111", "0x2222222222222222222222222222222222222222"],
        "pool_a": "0xpool1",
        "pool_b": "0xpool2",
        "is_v4": True,
        "venue_a": "uniswap_v4",
        "venue_b": "uniswap_v3",
    }
    # Priority: STOCK_TOKEN beats V4_HOOKS
    seg = classify_segment(episode, registry, stock_tokens)
    assert seg == "STOCK_TOKEN"


def test_v4_hierarchy_and_dynamic_fee_recognition():
    """Tests V4_HOOKS vs V4_DYNAMIC_FEE vs V4_PLAIN."""
    stock_tokens = set()

    # 1. V4_HOOKS with dynamic fee -> V4_HOOKS takes priority over V4_DYNAMIC_FEE
    registry_hooks_and_dyn = {
        "pools": {
            "0xpool_h_d": {
                "venue": "uniswap_v4",
                "is_v4": True,
                "hooks": "0x140",
                "fee": 0x800000,
            }
        }
    }
    ep1 = {"tokens": ["0xaaa", "0xbbb"], "pool_a": "0xpool_h_d", "pool_b": "0xnone", "is_v4": True}
    assert classify_segment(ep1, registry_hooks_and_dyn, stock_tokens) == "V4_HOOKS"

    # 2. V4_DYNAMIC_FEE with hooks == 0
    registry_dyn_only = {
        "pools": {
            "0xpool_dyn": {
                "venue": "uniswap_v4",
                "is_v4": True,
                "hooks": "0x0000000000000000000000000000000000000000",
                "fee": "0x800064",  # hex string with dynamic flag
            }
        }
    }
    ep2 = {"tokens": ["0xaaa", "0xbbb"], "pool_a": "0xpool_dyn", "pool_b": "0xnone", "is_v4": True}
    assert classify_segment(ep2, registry_dyn_only, stock_tokens) == "V4_DYNAMIC_FEE"

    # 3. V4_DYNAMIC_FEE with integer fee
    registry_dyn_int = {
        "pools": {
            "0xpool_dyn_int": {
                "venue": "uniswap_v4",
                "is_v4": True,
                "hooks": 0,
                "fee": 0x800000,
            }
        }
    }
    ep3 = {"tokens": ["0xaaa", "0xbbb"], "pool_a": "0xpool_dyn_int", "pool_b": "0xnone", "is_v4": True}
    assert classify_segment(ep3, registry_dyn_int, stock_tokens) == "V4_DYNAMIC_FEE"

    # 4. V4_PLAIN (normal fee, zero hooks)
    registry_plain = {
        "pools": {
            "0xpool_plain": {
                "venue": "uniswap_v4",
                "is_v4": True,
                "hooks": "0x0",
                "fee": 3000,  # 0xbb8, no dynamic flag
            }
        }
    }
    ep4 = {"tokens": ["0xaaa", "0xbbb"], "pool_a": "0xpool_plain", "pool_b": "0xnone", "is_v4": True}
    assert classify_segment(ep4, registry_plain, stock_tokens) == "V4_PLAIN"


def test_mainstream_niche_fork_and_v2_priority():
    stock_tokens = set()
    weth = "0x0bd7d308f8e1639fab988df18a8011f41eacad73"
    usdg = "0x5fc5360d0400a0fd4f2af552add042d716f1d168"

    # MAINSTREAM: WETH/USDG (no V4, no stock)
    ep_main = {
        "tokens": [weth, usdg],
        "pair": "WETH/USDG",
        "venue_a": "uniswap_v3",
        "venue_b": "pancakeswap_v3",
    }
    assert classify_segment(ep_main, {}, stock_tokens) == "MAINSTREAM"

    # NICHE_V3_FORK: other_v3_factory
    ep_niche = {
        "tokens": [weth, "0xother_token"],
        "venue_a": "other_v3_factory_0xba04837d",
        "venue_b": "ramses_v3",
    }
    assert classify_segment(ep_niche, {}, stock_tokens) == "NICHE_V3_FORK"

    # OTHER_V2: venue contains v2
    ep_v2 = {
        "tokens": [weth, "0xother_token"],
        "venue_a": "other_v2_factory_0x002ec978",
        "venue_b": "uniswap_v3",
    }
    assert classify_segment(ep_v2, {}, stock_tokens) == "OTHER_V2"

    # LONGTAIL_OTHER: rest
    ep_lt = {
        "tokens": ["0xtok1", "0xtok2"],
        "venue_a": "pancakeswap_v3",
        "venue_b": "ramses_v3",
    }
    assert classify_segment(ep_lt, {}, stock_tokens) == "LONGTAIL_OTHER"


def _create_mock_files(tmp_path: Path, episodes: List[Dict[str, Any]], gaps: List[Dict[str, Any]]) -> Dict[str, Path]:
    radar = {
        "sampled_episodes": episodes,
        "exec_verified_summary": {
            "token_risk_verdicts": {
                "0xstock1": "TRANSFER_RESTRICTED",
                "0xclean1": "CLEAN",
            }
        },
    }
    registry = {
        "pools": {
            "0xpool_v4": {"venue": "uniswap_v4", "is_v4": True, "hooks": "0x0", "fee": 3000},
            "0xpool_main": {"venue": "uniswap_v3", "is_v4": False},
        }
    }
    integrity = {"gaps": gaps}
    stock_radar = {"stock_tokens": ["0xstock1"]}

    p_radar = tmp_path / "radar.json"
    p_reg = tmp_path / "reg.json"
    p_integ = tmp_path / "integ.json"
    p_sr = tmp_path / "sr.json"

    p_radar.write_text(json.dumps(radar), encoding="utf-8")
    p_reg.write_text(json.dumps(registry), encoding="utf-8")
    p_integ.write_text(json.dumps(integrity), encoding="utf-8")
    p_sr.write_text(json.dumps(stock_radar), encoding="utf-8")

    return {"radar": p_radar, "registry": p_reg, "integrity": p_integ, "stock_radar": p_sr}


def test_gap_censoring_and_close_lt_open_rejection(tmp_path):
    """
    Test:
    1. [open, close] intersecting gap is censored (gap_censored_count incremented).
    2. close < open is bad data (bad_close_lt_open_count incremented).
    3. Both are excluded from valid durations.
    """
    gaps = [{"start_block": 1000, "end_block": 1100}]

    episodes = [
        # Valid duration = 50
        {"episode_id": "ep1", "open_block": 500, "close_block": 550, "peak_excess_bps": 10.0, "status": "QUOTED", "tokens": ["0xt1", "0xt2"], "venue_a": "pancakeswap_v3", "venue_b": "ramses_v3"},
        # Censored: overlaps [1000, 1100]
        {"episode_id": "ep2", "open_block": 950, "close_block": 1050, "peak_excess_bps": 10.0, "status": "QUOTED", "tokens": ["0xt1", "0xt2"], "venue_a": "pancakeswap_v3", "venue_b": "ramses_v3"},
        # Bad: close < open
        {"episode_id": "ep3", "open_block": 500, "close_block": 400, "peak_excess_bps": 10.0, "status": "QUOTED", "tokens": ["0xt1", "0xt2"], "venue_a": "pancakeswap_v3", "venue_b": "ramses_v3"},
    ]

    paths = _create_mock_files(tmp_path, episodes, gaps)
    res = run_census(str(paths["radar"]), str(paths["registry"]), str(paths["integrity"]), str(paths["stock_radar"]))

    lt_stats = res["segments"]["LONGTAIL_OTHER"]["duration_stats"]
    assert lt_stats["valid_count"] == 1
    assert lt_stats["p50"] == 50.0
    assert lt_stats["gap_censored_count"] == 1
    assert lt_stats["bad_close_lt_open_count"] == 1


def test_peak_excess_bps_1e6_rejection(tmp_path):
    """Test |peak_excess_bps| >= 1e6 is excluded and bad_excess_count incremented."""
    episodes = [
        {"episode_id": "ep1", "open_block": 10, "close_block": 20, "peak_excess_bps": 50.0, "status": "QUOTED", "tokens": ["0xt1", "0xt2"], "venue_a": "pancakeswap_v3", "venue_b": "ramses_v3"},
        {"episode_id": "ep2", "open_block": 10, "close_block": 20, "peak_excess_bps": 100.0, "status": "QUOTED", "tokens": ["0xt1", "0xt2"], "venue_a": "pancakeswap_v3", "venue_b": "ramses_v3"},
        # Bad bps >= 1e6
        {"episode_id": "ep3", "open_block": 10, "close_block": 20, "peak_excess_bps": 1_000_000.0, "status": "QUOTED", "tokens": ["0xt1", "0xt2"], "venue_a": "pancakeswap_v3", "venue_b": "ramses_v3"},
        {"episode_id": "ep4", "open_block": 10, "close_block": 20, "peak_excess_bps": -2_500_000.0, "status": "QUOTED", "tokens": ["0xt1", "0xt2"], "venue_a": "pancakeswap_v3", "venue_b": "ramses_v3"},
    ]

    paths = _create_mock_files(tmp_path, episodes, [])
    res = run_census(str(paths["radar"]), str(paths["registry"]), str(paths["integrity"]), str(paths["stock_radar"]))

    bps_stats = res["segments"]["LONGTAIL_OTHER"]["peak_excess_bps_stats"]
    assert bps_stats["valid_count"] == 2
    assert bps_stats["bad_excess_count"] == 2
    assert bps_stats["p50"] == 75.0


def test_degenerate_marking_under_20_samples(tmp_path):
    """Test segments with n_samples < 20 are DEGENERATE and excluded from rankings."""
    episodes = []
    # 25 episodes in MAINSTREAM (>= 20 -> VALID)
    weth = "0x0bd7d308f8e1639fab988df18a8011f41eacad73"
    usdg = "0x5fc5360d0400a0fd4f2af552add042d716f1d168"
    for i in range(25):
        episodes.append({
            "episode_id": f"main_{i}",
            "open_block": 100,
            "close_block": 110,
            "peak_excess_bps": 5.0,
            "status": "QUOTED",
            "tokens": [weth, usdg],
            "pair": "WETH/USDG",
            "venue_a": "uniswap_v3",
            "venue_b": "uniswap_v3",
        })

    # 15 episodes in LONGTAIL_OTHER (< 20 -> DEGENERATE)
    for i in range(15):
        episodes.append({
            "episode_id": f"lt_{i}",
            "open_block": 100,
            "close_block": 200,
            "peak_excess_bps": 500.0,
            "status": "QUOTED",
            "tokens": [f"0xa_{i}", f"0xb_{i}"],
            "venue_a": "pancakeswap_v3",
            "venue_b": "ramses_v3",
        })

    paths = _create_mock_files(tmp_path, episodes, [])
    res = run_census(str(paths["radar"]), str(paths["registry"]), str(paths["integrity"]), str(paths["stock_radar"]))

    assert res["segments"]["MAINSTREAM"]["status"] == "VALID"
    assert res["segments"]["LONGTAIL_OTHER"]["status"] == "DEGENERATE"
    assert "n_samples=15 < 20" in res["segments"]["LONGTAIL_OTHER"]["degenerate_reason"]

    # LONGTAIL_OTHER must be excluded from valid_segments and cross_segment_rankings
    assert "MAINSTREAM" in res["valid_segments"]
    assert "LONGTAIL_OTHER" not in res["valid_segments"]
    assert "LONGTAIL_OTHER" in res["degenerate_segments"]
    assert "LONGTAIL_OTHER" not in res["cross_segment_rankings"]["by_duration_p50_desc"]


def test_weighted_net_profit_sum_no_daily_extrapolation(tmp_path):
    """Test Σ net * factor for positive net profit, strictly within coverage window."""
    weth = "0x0bd7d308f8e1639fab988df18a8011f41eacad73"
    usdg = "0x5fc5360d0400a0fd4f2af552add042d716f1d168"

    episodes = [
        # Pos net 10.0, factor 2.0 -> contrib 20.0
        {"episode_id": "ep1", "open_block": 10, "close_block": 20, "peak_excess_bps": 5.0, "status": "QUOTED", "tokens": [weth, usdg], "pair": "WETH/USDG", "net_profit_usdg": 10.0, "stratum_extrapolation_factor": 2.0},
        # Pos net 30.0, factor 1.5 -> contrib 45.0
        {"episode_id": "ep2", "open_block": 10, "close_block": 20, "peak_excess_bps": 5.0, "status": "QUOTED", "tokens": [weth, usdg], "pair": "WETH/USDG", "net_profit_usdg": 30.0, "stratum_extrapolation_factor": 1.5},
        # Neg net -5.0 -> excluded from positive sum
        {"episode_id": "ep3", "open_block": 10, "close_block": 20, "peak_excess_bps": 5.0, "status": "QUOTED", "tokens": [weth, usdg], "pair": "WETH/USDG", "net_profit_usdg": -5.0, "stratum_extrapolation_factor": 10.0},
        # None net (revert) -> excluded
        {"episode_id": "ep4", "open_block": 10, "close_block": 20, "peak_excess_bps": 5.0, "status": "QUOTER_REVERT", "tokens": [weth, usdg], "pair": "WETH/USDG", "net_profit_usdg": None, "stratum_extrapolation_factor": 5.0},
    ]

    paths = _create_mock_files(tmp_path, episodes, [])
    res = run_census(str(paths["radar"]), str(paths["registry"]), str(paths["integrity"]), str(paths["stock_radar"]))

    net_stats = res["segments"]["MAINSTREAM"]["net_profit_stats"]
    assert net_stats["net_positive_samples_count"] == 2
    assert net_stats["sample_net_positive_profit_sum_usdg"] == 40.0
    assert net_stats["weighted_net_positive_profit_sum_usdg"] == 65.0  # 10*2 + 30*1.5 = 65.0


def test_conclusion_flips_with_data(tmp_path):
    """
    Test anti-tampering rule 1:
    The conclusion must not have hardcoded sentences; it must flip based strictly on data.
    """
    weth = "0x0bd7d308f8e1639fab988df18a8011f41eacad73"
    usdg = "0x5fc5360d0400a0fd4f2af552add042d716f1d168"

    # Dataset A: MAINSTREAM duration = 50, NICHE_V3_FORK duration = 10
    eps_a = []
    for i in range(20):
        eps_a.append({
            "episode_id": f"main_{i}",
            "open_block": 100,
            "close_block": 150,  # dur = 50
            "peak_excess_bps": 10.0,
            "status": "QUOTED",
            "tokens": [weth, usdg],
            "pair": "WETH/USDG",
            "net_profit_usdg": 50.0,
            "stratum_extrapolation_factor": 1.0,
        })
        eps_a.append({
            "episode_id": f"niche_{i}",
            "open_block": 100,
            "close_block": 110,  # dur = 10
            "peak_excess_bps": 10.0,
            "status": "QUOTED",
            "tokens": [weth, f"0xtok_{i}"],
            "venue_a": "other_v3_factory_0x111",
            "venue_b": "ramses_v3",
            "net_profit_usdg": 10.0,
            "stratum_extrapolation_factor": 1.0,
        })

    dir_a = tmp_path / "run_a"
    dir_a.mkdir()
    paths_a = _create_mock_files(dir_a, eps_a, [])
    res_a = run_census(str(paths_a["radar"]), str(paths_a["registry"]), str(paths_a["integrity"]), str(paths_a["stock_radar"]))

    # Dataset B: Reverse durations (NICHE_V3_FORK duration = 200, MAINSTREAM duration = 20)
    eps_b = []
    for i in range(20):
        eps_b.append({
            "episode_id": f"main_{i}",
            "open_block": 100,
            "close_block": 120,  # dur = 20
            "peak_excess_bps": 10.0,
            "status": "QUOTED",
            "tokens": [weth, usdg],
            "pair": "WETH/USDG",
            "net_profit_usdg": 10.0,
            "stratum_extrapolation_factor": 1.0,
        })
        eps_b.append({
            "episode_id": f"niche_{i}",
            "open_block": 100,
            "close_block": 300,  # dur = 200
            "peak_excess_bps": 10.0,
            "status": "QUOTED",
            "tokens": [weth, f"0xtok_{i}"],
            "venue_a": "other_v3_factory_0x111",
            "venue_b": "ramses_v3",
            "net_profit_usdg": 50.0,
            "stratum_extrapolation_factor": 1.0,
        })

    dir_b = tmp_path / "run_b"
    dir_b.mkdir()
    paths_b = _create_mock_files(dir_b, eps_b, [])
    res_b = run_census(str(paths_b["radar"]), str(paths_b["registry"]), str(paths_b["integrity"]), str(paths_b["stock_radar"]))

    # In A: MAINSTREAM > NICHE_V3_FORK
    assert "MAINSTREAM (50.0 块) > NICHE_V3_FORK (10.0 块)" in res_a["conclusion"]
    assert "MAINSTREAM (1000.00 USDG) > NICHE_V3_FORK (200.00 USDG)" in res_a["conclusion"]

    # In B: NICHE_V3_FORK > MAINSTREAM (completely flipped!)
    assert "NICHE_V3_FORK (200.0 块) > MAINSTREAM (20.0 块)" in res_b["conclusion"]
    assert "NICHE_V3_FORK (1000.00 USDG) > MAINSTREAM (200.00 USDG)" in res_b["conclusion"]


def test_stock_token_priority_registry_data(tmp_path: Path):
    """Priority 1: Loads tokens from stock_tokens_detail.json."""
    mock_detail = tmp_path / "stock_tokens_detail.json"
    mock_addr = "0x1111111111111111111111111111111111111111"
    mock_detail.write_text(json.dumps({mock_addr: {"symbol": "TEST"}}), encoding="utf-8")

    tokens, source = load_stock_tokens(
        stock_radar_path=None,
        stock_detail_file=mock_detail,
        search_repo_data=False,
    )
    assert mock_addr in tokens
    assert source is not None and "stock_tokens_detail.json" in source


def test_stock_token_priority_radar_fallback(tmp_path: Path):
    """Priority 2: Falls back to --stock-radar when registry data is absent."""
    mock_radar = tmp_path / "stock_radar.json"
    mock_addr = "0x2222222222222222222222222222222222222222"
    mock_radar.write_text(json.dumps({"stock_tokens": [mock_addr]}), encoding="utf-8")

    tokens, source = load_stock_tokens(
        stock_radar_path=str(mock_radar),
        stock_detail_file=None,
        search_repo_data=False,
    )
    assert mock_addr in tokens
    assert source is not None and "--stock-radar" in source


def test_stock_token_not_evaluated_when_both_missing(tmp_path: Path):
    """Priority 3: Marks STOCK_TOKEN as NOT_EVALUATED when neither source is available; zero hardcoded fallback."""
    empty_radar = tmp_path / "empty_stock_radar.json"
    empty_radar.write_text(json.dumps({"other_info": "none"}), encoding="utf-8")

    episodes = [
        {
            "episode_id": "ep1",
            "open_block": 100,
            "close_block": 110,
            "peak_excess_bps": 5.0,
            "status": "QUOTED",
            "tokens": ["0x0bd7d308f8e1639fab988df18a8011f41eacad73", "0x5fc5360d0400a0fd4f2af552add042d716f1d168"],
            "pair": "WETH/USDG",
            "net_profit_usdg": 10.0,
            "stratum_extrapolation_factor": 1.0,
        }
    ]
    paths = _create_mock_files(tmp_path, episodes, [])
    res = run_census(
        radar_path=str(paths["radar"]),
        registry_path=str(paths["registry"]),
        integrity_path=str(paths["integrity"]),
        stock_radar_path=str(empty_radar),
        stock_detail_file=None,
        search_repo_data=False,
    )

    st_res = res["segments"]["STOCK_TOKEN"]
    assert st_res["status"] == "NOT_EVALUATED"
    assert st_res["not_evaluated_reason"] is not None
    assert "STOCK_TOKEN" in res["not_evaluated_segments"]
    assert "STOCK_TOKEN" not in res["valid_segments"]
    assert "STOCK_TOKEN" not in res["cross_segment_rankings"]["by_duration_p50_desc"]
    assert "NOT_EVALUATED" in res["conclusion"]



def test_cli_runs_as_script_from_repo_root(tmp_path):
    """The census must run as `python3 tools/longtail_census.py`, not only under pytest's sys.path."""
    import subprocess
    import sys as _sys
    from pathlib import Path as _Path

    repo = _Path(__file__).resolve().parent.parent
    radar = tmp_path / "radar.json"
    radar.write_text(json.dumps({"sampled_episodes": []}))
    registry = tmp_path / "registry.json"
    registry.write_text(json.dumps({"pools": {}}))
    integrity = tmp_path / "integrity.json"
    integrity.write_text(json.dumps({"gaps": [], "covered_intervals": []}))
    stock = tmp_path / "stock.json"
    stock.write_text(json.dumps({}))
    out = tmp_path / "out.json"
    proc = subprocess.run(
        [_sys.executable, str(repo / "tools" / "longtail_census.py"),
         "--radar", str(radar), "--registry", str(registry),
         "--integrity", str(integrity), "--stock-radar", str(stock),
         "--out", str(out)],
        cwd=str(tmp_path), capture_output=True, text=True,
    )
    assert proc.returncode == 0, proc.stderr
    assert out.exists()
