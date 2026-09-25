#!/usr/bin/env python3
"""
tools/test_shadow_replay.py -- zero-network unit tests for
tools/shadow/replay.py's discover_eth_price_usd_from_capture(), specifically
its WETH(18 decimals)/USDG(6 decimals) unit conversion -- caught as a live
bug during the R16-SHADOW0 replay validation run (a naive use of the raw,
non-decimal-adjusted pool price gave eth_price_usd=2.75e-9 instead of ~2750;
these tests pin the fix).
"""
from __future__ import annotations

import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.radar_full_scanner import USDG_ADDR, WETH_ADDR
from tools.shadow.amm_state import V2_SYNC_TOPIC
from tools.shadow.replay import discover_eth_price_usd_from_capture

POOL = "0x00000000000000000000000000000000000fee1"


def _watchlist():
    return {POOL: {"token0": min(WETH_ADDR, USDG_ADDR), "token1": max(WETH_ADDR, USDG_ADDR), "usd_volume": 5000.0,
                    "is_v3": False, "is_v4": False}}


def _write_capture(tmp_path: Path, reserve_weth_human: float, reserve_usdg_human: float) -> Path:
    token0 = min(WETH_ADDR, USDG_ADDR)
    is_weth_token0 = token0 == WETH_ADDR
    if is_weth_token0:
        r0 = int(reserve_weth_human * 10**18)
        r1 = int(reserve_usdg_human * 10**6)
    else:
        r0 = int(reserve_usdg_human * 10**6)
        r1 = int(reserve_weth_human * 10**18)
    data = "0x" + r0.to_bytes(32, "big").hex() + r1.to_bytes(32, "big").hex()
    log = {
        "address": POOL, "topics": [V2_SYNC_TOPIC], "data": data,
        "blockNumber": "0x64", "transactionHash": "0x" + "11" * 32, "logIndex": "0x0",
    }
    rec = {
        "payload_type": "eth_getLogs", "parse_status": "SUCCESS", "received_utc": "2026-09-23T00:00:00Z",
        "received_monotonic_ns": 1, "payload_json": {"result": [log]},
    }
    raw_dir = tmp_path / "capture"
    raw_dir.mkdir()
    (raw_dir / "segment_000000.jsonl").write_text(json.dumps(rec) + "\n", encoding="utf-8")
    return raw_dir


def test_discover_eth_price_converts_decimals_correctly(tmp_path: Path):
    # 1 WETH pool-side reserve worth 2750 USDG-side reserve -> price should read ~2750 USD/ETH,
    # not the raw (non-decimal-adjusted) ratio.
    raw_dir = _write_capture(tmp_path, reserve_weth_human=1000.0, reserve_usdg_human=2_750_000.0)
    price = discover_eth_price_usd_from_capture(raw_dir, _watchlist())
    assert price is not None
    assert abs(price - 2750.0) < 1e-6


def test_discover_eth_price_none_when_no_weth_usdg_pool_on_watchlist(tmp_path: Path):
    raw_dir = _write_capture(tmp_path, 1000.0, 2_750_000.0)
    other_watchlist = {"0xother": {"token0": "0x01", "token1": "0x02", "usd_volume": 1.0, "is_v3": False, "is_v4": False}}
    assert discover_eth_price_usd_from_capture(raw_dir, other_watchlist) is None


def test_discover_eth_price_none_when_pool_never_logs(tmp_path: Path):
    raw_dir = tmp_path / "empty_capture"
    raw_dir.mkdir()
    (raw_dir / "segment_000000.jsonl").write_text("", encoding="utf-8")
    assert discover_eth_price_usd_from_capture(raw_dir, _watchlist()) is None
