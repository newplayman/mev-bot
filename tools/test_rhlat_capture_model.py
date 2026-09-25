"""Zero-network regression tests for tools/rhlat_capture_model.py (R15-RHLAT).

All tests use synthetic in-memory fixtures only; no network, no file I/O
against production artifacts, no RPC calls.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from rhlat_capture_model import (  # noqa: E402
    BLOCK_INTERVAL_SEC,
    dedup_episodes,
    compute_reaction_window,
    evaluate_scenario,
    bootstrap_win_profit_ci,
    build_incumbent_profile,
)


def _ep(episode_id, open_block, pool_a, pool_b, duration_blocks, net_profit, close_tx=None, open_date="2026-09-23"):
    return {
        "episode_id": episode_id,
        "open_block": open_block,
        "pool_a": pool_a,
        "pool_b": pool_b,
        "duration_blocks": duration_blocks,
        "net_profit_usdg": net_profit,
        "close_tx": close_tx or f"0xclose-{episode_id}",
        "open_date": open_date,
        "close_block": open_block + duration_blocks,
    }


def test_dedup_removes_same_block_same_pool_pair_keeps_smallest_id():
    eps = [
        _ep("ep-2", 100, "0xpoolA", "0xpoolB", 5, 10.0),
        _ep("ep-1", 100, "0xpoolA", "0xpoolB", 5, 12.0),
        _ep("ep-3", 100, "0xpoolA", "0xpoolC", 5, 5.0),  # different pool pair, same block -> NOT a dup
    ]
    kept, stats = dedup_episodes(eps)
    assert stats["n_episodes_before"] == 3
    assert stats["n_episodes_after"] == 2
    assert stats["n_duplicate_records_removed"] == 1
    kept_ids = {e["episode_id"] for e in kept}
    assert kept_ids == {"ep-1", "ep-3"}


def test_dedup_distinct_pool_pairs_same_block_not_deduped():
    eps = [
        _ep("ep-a", 71251621, "0xpoolA", "0xpoolX", 3, 10.0),
        _ep("ep-b", 71251621, "0xpoolA", "0xpoolY", 3, 20.0),
        _ep("ep-c", 71251621, "0xpoolA", "0xpoolZ", 3, 30.0),
    ]
    kept, stats = dedup_episodes(eps)
    assert stats["n_episodes_after"] == 3
    assert stats["n_duplicate_records_removed"] == 0
    example = stats["task_cited_example_block_71251621"]
    assert example["deduped_under_this_rule"] is False


def test_compute_reaction_window_matches_r14_pm1_block_convention():
    e = _ep("ep-x", 1000, "0xa", "0xb", duration_blocks=5, net_profit=1.0)
    win = compute_reaction_window(e)
    assert win["r_blocks"] == 5
    assert win["same_block_close"] is False
    assert abs(win["r_seconds_lower"] - 4 * BLOCK_INTERVAL_SEC) < 1e-9
    assert abs(win["r_seconds_upper"] - 6 * BLOCK_INTERVAL_SEC) < 1e-9


def test_compute_reaction_window_same_block():
    e = _ep("ep-y", 1000, "0xa", "0xb", duration_blocks=0, net_profit=1.0)
    win = compute_reaction_window(e)
    assert win["same_block_close"] is True
    assert win["r_seconds_lower"] == 0.0
    assert abs(win["r_seconds_upper"] - BLOCK_INTERVAL_SEC) < 1e-9


def _episode_with_window(net_profit, r_blocks):
    e = _ep("ep", 1, "0xa", "0xb", duration_blocks=r_blocks, net_profit=net_profit)
    e.update(compute_reaction_window(e))
    return e


def test_evaluate_scenario_win_lose_boundary_is_strict_lower_bound():
    # r_blocks=10 -> r_low=9*BI, r_up=11*BI. L slightly below r_low must WIN.
    fast_win = _episode_with_window(net_profit=100.0, r_blocks=10)
    slow_lose = _episode_with_window(net_profit=50.0, r_blocks=1)  # r_low=0, so any L>=0 is not < r_low -> not WIN unless L<0

    l_sec = 8.5 * BLOCK_INTERVAL_SEC  # < r_low of fast_win (9*BI)
    res = evaluate_scenario([fast_win, slow_lose], l_sec, denom_profit=150.0)
    assert res["win_count"] == 1
    assert res["win_net_profit_usdg"] == 100.0
    assert res["win_share_of_profit_pct"] == f"{(100.0/150.0)*100:.2f}%"


def test_evaluate_scenario_degenerate_zero_denominator():
    ep = _episode_with_window(net_profit=0.0, r_blocks=5)
    res = evaluate_scenario([ep], 0.001, denom_profit=0.0)
    assert res["win_share_of_profit"] is None
    assert res["win_share_of_profit_pct"] == "DEGENERATE_ZERO_DENOMINATOR"


def test_bootstrap_ci_empty_sample_is_degenerate_not_crash():
    out = bootstrap_win_profit_ci([], l_sec=0.5, n_boot=100, seed=1)
    assert out["status"] == "DEGENERATE_EMPTY_SAMPLE"


def test_bootstrap_ci_deterministic_with_fixed_seed():
    eps = [_episode_with_window(net_profit=float(i), r_blocks=10) for i in range(1, 21)]
    a = bootstrap_win_profit_ci(eps, l_sec=1 * BLOCK_INTERVAL_SEC, n_boot=200, seed=42)
    b = bootstrap_win_profit_ci(eps, l_sec=1 * BLOCK_INTERVAL_SEC, n_boot=200, seed=42)
    assert a["win_net_profit_usdg_ci"] == b["win_net_profit_usdg_ci"]
    assert a["status"] == "OK"
    assert a["n_episodes"] == 20


def test_build_incumbent_profile_aggregates_by_closer_address():
    e1 = _episode_with_window(net_profit=10.0, r_blocks=1)
    e1["closer_address"] = "0xaaa"
    e2 = _episode_with_window(net_profit=20.0, r_blocks=3)
    e2["closer_address"] = "0xaaa"
    e3 = _episode_with_window(net_profit=5.0, r_blocks=2)
    e3["closer_address"] = "UNKNOWN_CLOSER"

    profiles = build_incumbent_profile([e1, e2, e3])
    by_addr = {p["closer_address"]: p for p in profiles}
    assert by_addr["0xaaa"]["closed_count"] == 2
    assert by_addr["0xaaa"]["net_profit_usdg_sum"] == 30.0
    assert by_addr["UNKNOWN_CLOSER"]["closed_count"] == 1
