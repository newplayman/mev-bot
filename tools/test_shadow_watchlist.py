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

from tools.shadow.pool_watchlist import build_watchlist, watchlist_addresses_for_subscription, V4_POOL_MANAGER_ADDRESS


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
