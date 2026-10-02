"""Integration tests for shadow pipeline with ArbExecutorV2 (--executor-version v2)."""
from __future__ import annotations

import json
from pathlib import Path

from tools.live.arbplan import EXECUTE_ARB_GUARDED_SELECTOR, EXECUTE_ARB_SELECTOR
from tools.live.arbplan_decode import decode_execute_arb_guarded_calldata
from tools.radar_full_scanner import USDG_ADDR, WETH_ADDR
from tools.shadow.pipeline import PipelineConfig, SignalPipeline
from tools.shadow.shadow_order import AtomicRotatingJsonlWriter
from tools.test_shadow_arbplan_wiring import (
    POOL_CHEAP,
    POOL_EXP,
    REALISTIC_L2_BLOCK,
    V2_FEE_TABLE,
    WATCHLIST,
    ExplodingClient,
    _sync_log,
)


def _run_pipeline(tmp_path: Path, executor_version: str = "v1") -> list:
    config = PipelineConfig(
        eth_price_usd=2700.0,
        base_fee_wei=1,
        run_mode="live",
        run_id="test",
        quote_mode="local",
        v2_fee_table=V2_FEE_TABLE,
        min_net_profit_usd=-1e18,
        executor_version=executor_version,
    )
    writer = AtomicRotatingJsonlWriter(tmp_path / "orders.jsonl")
    pipeline = SignalPipeline(watchlist=WATCHLIST, client=ExplodingClient(), writer=writer, config=config)
    pipeline.handle_log(
        _sync_log(POOL_CHEAP, REALISTIC_L2_BLOCK, reserve0=10_000 * 10**18, reserve1=20_000_000 * 10**6, tx_hash="0xa"), 1
    )
    orders = pipeline.handle_log(
        _sync_log(POOL_EXP, REALISTIC_L2_BLOCK, reserve0=10_000 * 10**18, reserve1=21_000_000 * 10**6, tx_hash="0xb"), 2
    )
    writer.close()
    return orders


def test_shadow_pipeline_v2_carries_guard_observed_and_v2_calldata(tmp_path: Path):
    orders = _run_pipeline(tmp_path, executor_version="v2")
    assert len(orders) == 1
    order = orders[0]

    assert order.arbplan_error == ""
    assert order.guard_status == "OK"
    assert order.arb_executor_v2_calldata.startswith(EXECUTE_ARB_GUARDED_SELECTOR)

    # Decode and verify calldata
    decoded = decode_execute_arb_guarded_calldata(order.arb_executor_v2_calldata)
    # V2/V2 pool loop has 4 guards (2 per pool: reserve0 and reserve1)
    assert len(decoded["guards"]) == 4

    # Verify guard_observed field
    assert len(order.guard_observed) == 2
    obs0 = order.guard_observed[0]
    assert obs0["kind"] == 1  # PoolGuard kind 1 = V2
    assert "reserve0" in obs0 and "reserve1" in obs0
    assert obs0["block"] == REALISTIC_L2_BLOCK


    # Verify wire json serialization carries v2 fields
    json_line = order.to_json_line()
    data = json.loads(json_line)
    assert "guard_observed" in data
    assert "arb_executor_v2_calldata" in data
    assert "guard_status" in data


def test_shadow_pipeline_v1_omits_v2_fields_on_wire(tmp_path: Path):
    orders = _run_pipeline(tmp_path, executor_version="v1")
    assert len(orders) == 1
    order = orders[0]

    assert order.arb_executor_v1_calldata.startswith(EXECUTE_ARB_SELECTOR)
    # In v1 mode, to_json_line strips guard_observed, arb_executor_v2_calldata, guard_status
    json_line = order.to_json_line()
    data = json.loads(json_line)
    assert "guard_observed" not in data
    assert "arb_executor_v2_calldata" not in data
    assert "guard_status" not in data
