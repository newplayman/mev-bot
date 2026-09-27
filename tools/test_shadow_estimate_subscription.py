#!/usr/bin/env python3
"""
tools/test_shadow_estimate_subscription.py -- R19-RU: zero-network unit
tests for tools/shadow/estimate_subscription.py (offline subscription-size
estimator: #addresses, #V4 poolIds, #subscriptions, before/after
--watchlist-mode pruning counts).
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.radar_full_scanner import WETH_ADDR
from tools.shadow.estimate_subscription import build_estimate, render_text

OTHER_TOKEN = "0x" + "11" * 20
LONE_TOKEN = "0x" + "22" * 20


def _write_fixtures(tmp_path: Path, n_v4_pools: int = 2):
    pools = {
        "0xkeptv2a": {"pool": "0xkeptv2a", "token0": WETH_ADDR, "token1": OTHER_TOKEN, "fee": 0,
                      "is_v3": False, "is_v4": False, "status": "RESOLVED"},
        "0xkeptv2b": {"pool": "0xkeptv2b", "token0": WETH_ADDR, "token1": OTHER_TOKEN, "fee": 3000,
                      "is_v3": True, "is_v4": False, "status": "RESOLVED"},
        "0xlone": {"pool": "0xlone", "token0": WETH_ADDR, "token1": LONE_TOKEN, "fee": 0,
                   "is_v3": False, "is_v4": False, "status": "RESOLVED"},
    }
    for i in range(n_v4_pools):
        pool_id = f"0x{i:064x}"
        pools[pool_id] = {"pool": pool_id, "token0": WETH_ADDR, "token1": OTHER_TOKEN, "fee": 3000,
                          "tickSpacing": 60, "hooks": "0x" + "00" * 20, "is_v3": False, "is_v4": True,
                          "status": "RESOLVED"}
    registry = {"pools": pools}
    liquidity_state = {"pool_usd_volume": {k: 5000.0 for k in pools}}
    reg_path = tmp_path / "registry.json"
    liq_path = tmp_path / "liq.json"
    reg_path.write_text(json.dumps(registry), encoding="utf-8")
    liq_path.write_text(json.dumps(liquidity_state), encoding="utf-8")
    return reg_path, liq_path


def test_build_estimate_arb_pairs_mode_counts(tmp_path: Path):
    reg_path, liq_path = _write_fixtures(tmp_path, n_v4_pools=2)
    estimate = build_estimate(reg_path, liq_path, min_pool_usd_volume=1000.0,
                               watchlist_mode="arb-pairs", max_topics_per_filter=500)

    assert estimate["before_prune"] == {"watchlist_size": 5, "v2v3_addresses": 3, "v4_pool_ids": 2, "pricing_ref_pools": 0}
    assert estimate["after_prune"] == {"watchlist_size": 4, "v2v3_addresses": 2, "v4_pool_ids": 2, "pricing_ref_pools": 0}
    assert estimate["v2v3_addresses"] == 2
    assert estimate["v4_pool_ids"] == 2
    assert estimate["subscriptions"] == {"v2v3": 1, "v4": 1, "total": 2}


def test_build_estimate_all_mode_skips_pruning(tmp_path: Path):
    reg_path, liq_path = _write_fixtures(tmp_path, n_v4_pools=2)
    estimate = build_estimate(reg_path, liq_path, min_pool_usd_volume=1000.0,
                               watchlist_mode="all", max_topics_per_filter=500)
    assert estimate["prune"] is None
    assert estimate["before_prune"] == estimate["after_prune"]


def test_build_estimate_chunks_v4_pool_ids_across_multiple_subscriptions(tmp_path: Path):
    reg_path, liq_path = _write_fixtures(tmp_path, n_v4_pools=1200)
    estimate = build_estimate(reg_path, liq_path, min_pool_usd_volume=1000.0,
                               watchlist_mode="arb-pairs", max_topics_per_filter=500)
    assert estimate["v4_pool_ids"] == 1200
    assert estimate["subscriptions"]["v4"] == 3  # ceil(1200 / 500)
    assert estimate["subscriptions"]["total"] == 4


def test_build_estimate_zero_v4_pools_opens_zero_v4_subscriptions(tmp_path: Path):
    reg_path, liq_path = _write_fixtures(tmp_path, n_v4_pools=0)
    estimate = build_estimate(reg_path, liq_path, min_pool_usd_volume=1000.0,
                               watchlist_mode="arb-pairs", max_topics_per_filter=500)
    assert estimate["v4_pool_ids"] == 0
    assert estimate["subscriptions"]["v4"] == 0
    assert estimate["subscriptions"]["v2v3"] == 1


def test_render_text_includes_key_numbers(tmp_path: Path):
    reg_path, liq_path = _write_fixtures(tmp_path, n_v4_pools=2)
    estimate = build_estimate(reg_path, liq_path, min_pool_usd_volume=1000.0,
                               watchlist_mode="arb-pairs", max_topics_per_filter=500)
    text = render_text(estimate)
    assert "v2v3_addresses:  2" in text
    assert "v4_pool_ids:     2" in text
    assert "total: 2" in text


def test_cli_zero_network_end_to_end(tmp_path: Path):
    """Actually invokes the module's __main__ as a subprocess (no monkeypatch
    involved) to confirm the CLI itself works end to end -- zero network,
    reads only the two local files it is given."""
    reg_path, liq_path = _write_fixtures(tmp_path, n_v4_pools=2)
    result = subprocess.run(
        [sys.executable, "-m", "tools.shadow.estimate_subscription",
         "--registry-file", str(reg_path), "--liquidity-state-file", str(liq_path),
         "--min-pool-usd-volume", "1000.0", "--json"],
        cwd=str(ROOT), capture_output=True, text=True, timeout=30,
    )
    assert result.returncode == 0, result.stderr
    parsed = json.loads(result.stdout)
    assert parsed["v4_pool_ids"] == 2
    assert parsed["subscriptions"]["total"] == 2
