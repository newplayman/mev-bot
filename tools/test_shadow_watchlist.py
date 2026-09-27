#!/usr/bin/env python3
"""
tools/test_shadow_watchlist.py -- zero-network unit tests for
tools/shadow/pool_watchlist.py, using small synthetic registry/liquidity-
state JSON fixtures written to tmp_path (never the real, multi-hundred-MB
production data files, which are not tracked in git anyway).
"""
from __future__ import annotations

import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.radar_full_scanner import USDC_ADDR, USDG_ADDR, WETH_ADDR
from tools.shadow.pool_watchlist import (
    V4_POOL_MANAGER_ADDRESS,
    WATCHLIST_MODE_ALL,
    WATCHLIST_MODE_ARB_PAIRS,
    build_runtime_watchlist,
    build_watchlist,
    count_pricing_reference_pools,
    is_pricing_reference_pool,
    prune_watchlist_to_arb_pairs,
    watchlist_addresses_for_subscription,
    watchlist_v4_pool_ids,
)


def _write_fixtures(tmp_path: Path):
    registry = {
        "pools": {
            "0xv2pool": {"pool": "0xv2pool", "token0": "0x01", "token1": "0x02", "fee": 0,
                         "is_v3": False, "is_v4": False, "status": "RESOLVED"},
            "0xv3pool": {"pool": "0xv3pool", "token0": "0x01", "token1": "0x02", "fee": 3000,
                         "is_v3": True, "is_v4": False, "status": "RESOLVED"},
            "0x" + "ab" * 32: {"pool": "0x" + "ab" * 32, "token0": "0x01", "token1": "0x02", "fee": 3000,
                                "tickSpacing": 60, "hooks": "0x" + "00" * 20,
                                "is_v3": False, "is_v4": True, "status": "RESOLVED"},
            "0xunresolved": {"pool": "0xunresolved", "token0": "0x03", "token1": "0x04", "fee": 0,
                              "is_v3": False, "is_v4": False, "status": "UNRESOLVED"},
            "0xlowliq": {"pool": "0xlowliq", "token0": "0x05", "token1": "0x06", "fee": 0,
                          "is_v3": False, "is_v4": False, "status": "RESOLVED"},
        }
    }
    liquidity_state = {
        "pool_usd_volume": {
            "0xv2pool": 5000.0,
            "0xv3pool": 2000.0,
            "0x" + "ab" * 32: 1500.0,
            "0xlowliq": 10.0,  # below the 1000 floor
            # 0xunresolved deliberately has no volume entry either
        }
    }
    reg_path = tmp_path / "pool_registry.json"
    liq_path = tmp_path / "rh_radar_liquidity_state.json"
    reg_path.write_text(json.dumps(registry), encoding="utf-8")
    liq_path.write_text(json.dumps(liquidity_state), encoding="utf-8")
    return reg_path, liq_path


def test_build_watchlist_filters_resolved_and_liquidity(tmp_path: Path):
    reg_path, liq_path = _write_fixtures(tmp_path)
    watchlist, report = build_watchlist(reg_path, liq_path, min_pool_usd_volume=1000.0)

    assert "0xv2pool" in watchlist
    assert "0xv3pool" in watchlist
    assert "0x" + "ab" * 32 in watchlist
    assert "0xunresolved" not in watchlist  # not RESOLVED
    assert "0xlowliq" not in watchlist      # below min_pool_usd_volume

    assert report["watchlist_size"] == 3
    assert report["watchlist_v2_count"] == 1
    assert report["watchlist_v3_count"] == 1
    assert report["watchlist_v4_count"] == 1
    assert report["min_pool_usd_volume"] == 1000.0


def test_build_watchlist_threshold_is_configurable(tmp_path: Path):
    reg_path, liq_path = _write_fixtures(tmp_path)
    watchlist, report = build_watchlist(reg_path, liq_path, min_pool_usd_volume=1.0)
    assert "0xlowliq" in watchlist  # now clears the (much lower) floor
    assert report["watchlist_size"] == 4


def test_watchlist_addresses_for_subscription_splits_v4(tmp_path: Path):
    reg_path, liq_path = _write_fixtures(tmp_path)
    watchlist, _ = build_watchlist(reg_path, liq_path, min_pool_usd_volume=1000.0)
    addrs, needs_v4 = watchlist_addresses_for_subscription(watchlist)
    assert needs_v4 is True
    assert "0xv2pool" in addrs
    assert "0xv3pool" in addrs
    assert ("0x" + "ab" * 32) not in addrs  # V4 pools are never individually addressable
    assert V4_POOL_MANAGER_ADDRESS.startswith("0x8366a39cc670b4001a1121b8f6a443a643e40951")


def test_watchlist_v4_pool_ids_returns_only_v4_keys(tmp_path: Path):
    reg_path, liq_path = _write_fixtures(tmp_path)
    watchlist, _ = build_watchlist(reg_path, liq_path, min_pool_usd_volume=1000.0)
    v4_ids = watchlist_v4_pool_ids(watchlist)
    assert v4_ids == ["0x" + "ab" * 32]


# ---------------------------------------------------------------------------
# R19-RU: prune_watchlist_to_arb_pairs / build_runtime_watchlist
# ---------------------------------------------------------------------------

OTHER_TOKEN_1 = "0x" + "11" * 20
OTHER_TOKEN_2 = "0x" + "22" * 20
UNPRICEABLE_A = "0x" + "33" * 20
UNPRICEABLE_B = "0x" + "44" * 20


def _write_prune_fixtures(tmp_path: Path):
    """
    Builds a watchlist exercising BOTH prune_watchlist_to_arb_pairs drop
    reasons independently:
      - kept_v2a/kept_v2b: WETH/OTHER_TOKEN_1 pair, 2 pools -- priceable AND
        has >=2 pools -> KEPT.
      - lone_v2: WETH/OTHER_TOKEN_2 pair, only 1 pool -- priceable but
        CANNOT form a 2-pool arb -> DROPPED (pools_dropped_single_pool_pair).
      - unpriceable_a/unpriceable_b: UNPRICEABLE_A/UNPRICEABLE_B pair, 2
        pools -- has >=2 pools but NEITHER leg is USDG/USDC/WETH ->
        DROPPED (pools_dropped_unpriceable_pair).
      - v4_kept_a/v4_kept_b: two V4 pool_ids on the SAME WETH/OTHER_TOKEN_1
        pair as kept_v2a/kept_v2b -- also KEPT (pair already has >=2 pools
        counting the V2 legs too).
    """
    registry = {
        "pools": {
            "0xkeptv2a": {"pool": "0xkeptv2a", "token0": WETH_ADDR, "token1": OTHER_TOKEN_1, "fee": 0,
                          "is_v3": False, "is_v4": False, "status": "RESOLVED"},
            "0xkeptv2b": {"pool": "0xkeptv2b", "token0": WETH_ADDR, "token1": OTHER_TOKEN_1, "fee": 3000,
                          "is_v3": True, "is_v4": False, "status": "RESOLVED"},
            "0xlonev2": {"pool": "0xlonev2", "token0": WETH_ADDR, "token1": OTHER_TOKEN_2, "fee": 0,
                         "is_v3": False, "is_v4": False, "status": "RESOLVED"},
            "0xunpricea": {"pool": "0xunpricea", "token0": UNPRICEABLE_A, "token1": UNPRICEABLE_B, "fee": 0,
                           "is_v3": False, "is_v4": False, "status": "RESOLVED"},
            "0xunpriceb": {"pool": "0xunpriceb", "token0": UNPRICEABLE_A, "token1": UNPRICEABLE_B, "fee": 3000,
                           "is_v3": True, "is_v4": False, "status": "RESOLVED"},
            "0x" + "aa" * 32: {"pool": "0x" + "aa" * 32, "token0": WETH_ADDR, "token1": OTHER_TOKEN_1,
                                "fee": 3000, "tickSpacing": 60, "hooks": "0x" + "00" * 20,
                                "is_v3": False, "is_v4": True, "status": "RESOLVED"},
            "0x" + "bb" * 32: {"pool": "0x" + "bb" * 32, "token0": WETH_ADDR, "token1": OTHER_TOKEN_1,
                                "fee": 3000, "tickSpacing": 60, "hooks": "0x" + "00" * 20,
                                "is_v3": False, "is_v4": True, "status": "RESOLVED"},
        }
    }
    liquidity_state = {
        "pool_usd_volume": {k: 5000.0 for k in registry["pools"]},
    }
    reg_path = tmp_path / "pool_registry.json"
    liq_path = tmp_path / "rh_radar_liquidity_state.json"
    reg_path.write_text(json.dumps(registry), encoding="utf-8")
    liq_path.write_text(json.dumps(liquidity_state), encoding="utf-8")
    return reg_path, liq_path


def test_prune_keeps_priceable_multi_pool_pairs_only(tmp_path: Path):
    reg_path, liq_path = _write_prune_fixtures(tmp_path)
    watchlist, _ = build_watchlist(reg_path, liq_path, min_pool_usd_volume=1000.0)
    assert len(watchlist) == 7

    pruned, report = prune_watchlist_to_arb_pairs(watchlist)

    assert "0xkeptv2a" in pruned
    assert "0xkeptv2b" in pruned
    assert ("0x" + "aa" * 32) in pruned
    assert ("0x" + "bb" * 32) in pruned
    assert "0xlonev2" not in pruned       # single-pool pair
    assert "0xunpricea" not in pruned     # unpriceable pair
    assert "0xunpriceb" not in pruned     # unpriceable pair

    assert report["pools_dropped_single_pool_pair"] == 1
    assert report["pools_dropped_unpriceable_pair"] == 2
    assert report["pairs_total"] == 3
    assert report["pairs_kept"] == 1


def test_build_runtime_watchlist_arb_pairs_mode_reports_before_after(tmp_path: Path):
    reg_path, liq_path = _write_prune_fixtures(tmp_path)
    watchlist, report = build_runtime_watchlist(
        reg_path, liq_path, min_pool_usd_volume=1000.0, watchlist_mode=WATCHLIST_MODE_ARB_PAIRS,
    )
    assert len(watchlist) == 4  # kept_v2a, kept_v2b, and the 2 V4 pools
    assert report["watchlist_mode"] == WATCHLIST_MODE_ARB_PAIRS
    assert report["before_prune"] == {"watchlist_size": 7, "v2v3_addresses": 5, "v4_pool_ids": 2, "pricing_ref_pools": 0}
    assert report["after_prune"] == {"watchlist_size": 4, "v2v3_addresses": 2, "v4_pool_ids": 2, "pricing_ref_pools": 0}
    assert report["prune"]["pools_dropped_single_pool_pair"] == 1
    assert report["prune"]["pools_dropped_unpriceable_pair"] == 2
    assert report["prune"]["pricing_ref_pools_kept"] == 0
    # top-level summary fields reflect the FINAL (pruned) watchlist.
    assert report["watchlist_size"] == 4
    assert report["watchlist_v2_count"] == 1
    assert report["watchlist_v3_count"] == 1
    assert report["watchlist_v4_count"] == 2


def test_build_runtime_watchlist_all_mode_skips_pruning(tmp_path: Path):
    reg_path, liq_path = _write_prune_fixtures(tmp_path)
    watchlist, report = build_runtime_watchlist(
        reg_path, liq_path, min_pool_usd_volume=1000.0, watchlist_mode=WATCHLIST_MODE_ALL,
    )
    assert len(watchlist) == 7  # nothing pruned
    assert report["prune"] is None
    assert report["before_prune"] == report["after_prune"]


def test_build_runtime_watchlist_rejects_unknown_mode(tmp_path: Path):
    reg_path, liq_path = _write_prune_fixtures(tmp_path)
    try:
        build_runtime_watchlist(reg_path, liq_path, watchlist_mode="not-a-real-mode")
        assert False, "expected ValueError"
    except ValueError:
        pass


# ---------------------------------------------------------------------------
# Q1 review of PR #65: a lone WETH/USDG or WETH/USDC pricing-reference pool
# must survive pruning (single_pool_pair would otherwise drop it, silently
# costing SignalPipeline its only zero-RPC eth_price_usd source).
# ---------------------------------------------------------------------------

def test_is_pricing_reference_pool_weth_usdg_and_usdc():
    assert is_pricing_reference_pool({"token0": WETH_ADDR, "token1": USDG_ADDR}) is True
    assert is_pricing_reference_pool({"token0": USDC_ADDR, "token1": WETH_ADDR}) is True
    assert is_pricing_reference_pool({"token0": WETH_ADDR, "token1": "0x" + "99" * 20}) is False
    assert is_pricing_reference_pool({"token0": USDG_ADDR, "token1": USDC_ADDR}) is False


def test_is_pricing_reference_pool_v4_native_eth_maps_to_weth():
    # normalize_token_addr maps the zero address (V4's native-ETH sentinel)
    # to WETH_ADDR -- see tools.radar_full_scanner.normalize_token_addr.
    zero_addr = "0x" + "00" * 20
    assert is_pricing_reference_pool({"token0": zero_addr, "token1": USDG_ADDR}) is True


def _write_lone_pricing_pool_fixture(tmp_path: Path):
    """A watchlist where the ONLY WETH/USDG pool has no counterparty pool at
    all (single_pool_pair) -- the exact Q1-review scenario: pruning must
    NEVER drop this pool, or eth_price_usd can never be set."""
    registry = {
        "pools": {
            "0xweth_usdg_lone": {"pool": "0xweth_usdg_lone", "token0": WETH_ADDR, "token1": USDG_ADDR, "fee": 0,
                                  "is_v3": False, "is_v4": False, "status": "RESOLVED"},
            "0xkeptv2a": {"pool": "0xkeptv2a", "token0": WETH_ADDR, "token1": OTHER_TOKEN_1, "fee": 0,
                          "is_v3": False, "is_v4": False, "status": "RESOLVED"},
            "0xkeptv2b": {"pool": "0xkeptv2b", "token0": WETH_ADDR, "token1": OTHER_TOKEN_1, "fee": 3000,
                          "is_v3": True, "is_v4": False, "status": "RESOLVED"},
        }
    }
    liquidity_state = {"pool_usd_volume": {k: 5000.0 for k in registry["pools"]}}
    reg_path = tmp_path / "pool_registry.json"
    liq_path = tmp_path / "rh_radar_liquidity_state.json"
    reg_path.write_text(json.dumps(registry), encoding="utf-8")
    liq_path.write_text(json.dumps(liquidity_state), encoding="utf-8")
    return reg_path, liq_path


def test_prune_never_drops_a_lone_pricing_reference_pool(tmp_path: Path):
    reg_path, liq_path = _write_lone_pricing_pool_fixture(tmp_path)
    watchlist, _ = build_watchlist(reg_path, liq_path, min_pool_usd_volume=1000.0)
    assert count_pricing_reference_pools(watchlist) == 1

    pruned, report = prune_watchlist_to_arb_pairs(watchlist)

    assert "0xweth_usdg_lone" in pruned  # NEVER dropped, despite being a single_pool_pair
    assert "0xkeptv2a" in pruned
    assert "0xkeptv2b" in pruned
    assert report["pricing_ref_pools_kept"] == 1
    assert report["pools_dropped_single_pool_pair"] == 0


def test_build_runtime_watchlist_reports_pricing_ref_pools(tmp_path: Path):
    reg_path, liq_path = _write_lone_pricing_pool_fixture(tmp_path)
    watchlist, report = build_runtime_watchlist(
        reg_path, liq_path, min_pool_usd_volume=1000.0, watchlist_mode=WATCHLIST_MODE_ARB_PAIRS,
    )
    assert "0xweth_usdg_lone" in watchlist
    assert report["before_prune"]["pricing_ref_pools"] == 1
    assert report["after_prune"]["pricing_ref_pools"] == 1
    assert report["prune"]["pricing_ref_pools_kept"] == 1
