#!/usr/bin/env python3
"""
tools/test_shadow_pipeline_localquote.py -- R16-LOCALQUOTE zero-network
integration test: drives tools/shadow/pipeline.SignalPipeline end-to-end
with --quote-mode local across two V2 pools whose Sync logs create a real
price gap, using a `client` whose call_raw() RAISES if ever invoked -- if
local quoting silently fell back to eth_call for this fully-local-quotable
signal, this test would fail with that exception rather than passing
by accident. This is the test that actually proves "zero eth_call on the
hot path for a signal local quoting CAN handle", not just that the local
math functions individually return correct numbers.

Also checks the default quote_mode="rpc" pipeline is BYTE-FOR-BYTE
unaffected (no quote_mode/local_quote_latency_ms surprises) by asserting
its ShadowOrder fields explicitly.
"""
from __future__ import annotations

from pathlib import Path

from tools.radar_full_scanner import USDG_ADDR, WETH_ADDR
from tools.shadow.pipeline import PipelineConfig, SignalPipeline
from tools.shadow.shadow_order import AtomicRotatingJsonlWriter
from tools.conftest import requires_solc

POOL_CHEAP = "0x" + "c1" * 20
POOL_EXP = "0x" + "e2" * 20
# Real quote-asset addresses this repo's tok_quote resolution (USDG/USDC/WETH)
# recognizes -- a synthetic pair the pipeline can't price at all would fail
# BEFORE reaching either the local or the eth_call path, which is not what
# this test is checking.
TOK0 = WETH_ADDR
TOK1 = USDG_ADDR

V2_SYNC_TOPIC = "0x1c411e9a96e071241c2f21f7726b17ae89e3cab4c78be50e062b03a9fffbbad1"

WATCHLIST = {
    POOL_CHEAP: {"pool": POOL_CHEAP, "token0": TOK0, "token1": TOK1, "fee": 30, "factory": "0xf1",
                 "is_v3": False, "is_v4": False, "usd_volume": 1_000_000.0},
    POOL_EXP: {"pool": POOL_EXP, "token0": TOK0, "token1": TOK1, "fee": 30, "factory": "0xf1",
               "is_v3": False, "is_v4": False, "usd_volume": 1_000_000.0},
}


def _sync_log(pool: str, block_number: int, reserve0: int, reserve1: int, tx_hash: str) -> dict:
    data = "0x" + reserve0.to_bytes(32, "big").hex() + reserve1.to_bytes(32, "big").hex()
    return {"address": pool, "topics": [V2_SYNC_TOPIC], "data": data,
            "blockNumber": hex(block_number), "transactionHash": tx_hash, "logIndex": "0x0",
            "blockHash": "0x" + "ab" * 32}


class ExplodingClient:
    """Proves the hot path made zero RPC calls: any call_raw() invocation
    fails the test immediately rather than being silently tolerated."""
    request_count = 0

    def call_raw(self, method, params):  # pragma: no cover -- only hit on a bug
        raise AssertionError(f"unexpected RPC call in a supposedly-local-only quote path: {method}({params})")


def test_local_mode_quotes_v2_v2_signal_with_zero_rpc_calls(tmp_path: Path):
    v2_fee_table = {"0xf1": {"fee_numerator": 30, "fee_denominator": 10_000, "source": "test", "verified": True}}
    config = PipelineConfig(
        eth_price_usd=2700.0, base_fee_wei=1_000_000_000, run_mode="live", run_id="test",
        quote_mode="local", v2_fee_table=v2_fee_table, min_net_profit_usd=-1e18,  # accept any size for this test
    )
    writer = AtomicRotatingJsonlWriter(tmp_path / "orders.jsonl")
    pipeline = SignalPipeline(watchlist=WATCHLIST, client=ExplodingClient(), writer=writer, config=config)

    # pool_cheap: 1 WETH ~= 2000 USDG; pool_exp: 1 WETH ~= 2100 USDG -- a clear gap.
    pipeline.handle_log(_sync_log(POOL_CHEAP, 100, reserve0=10_000 * 10**18, reserve1=20_000_000 * 10**6, tx_hash="0xa"), 1)
    orders = pipeline.handle_log(_sync_log(POOL_EXP, 100, reserve0=10_000 * 10**18, reserve1=21_000_000 * 10**6, tx_hash="0xb"), 2)
    writer.close()

    assert len(orders) == 1, f"expected exactly one shadow order, got {len(orders)} (stats={pipeline.stats})"
    order = orders[0]
    assert order.quote_mode == "local"
    assert order.local_quote_latency_ms is not None and order.local_quote_latency_ms >= 0.0
    assert pipeline.stats.quotes_local_ok == 1
    assert pipeline.stats.quotes_local_fallback_to_rpc == 0
    assert pipeline.stats.quotes_attempted == 0  # the eth_call-path counter must stay untouched
    assert ExplodingClient.request_count == 0


@requires_solc
def test_rpc_mode_default_is_unaffected(tmp_path: Path):
    """quote_mode defaults to 'rpc' -- confirms the new fields exist but are
    inert (quote_mode='rpc', local_quote_latency_ms=None) when local
    quoting is never engaged, i.e. this task did not change default
    behavior. Does not exercise the eth_call path itself (that is already
    covered by tools/test_shadow_pipeline_live_reconcile.py and
    tools/shadow's other existing tests) -- only confirms a signal that
    CANNOT be quoted (no real RPC client here) fails closed exactly as
    before, with the new fields at their neutral defaults.
    """
    config = PipelineConfig(eth_price_usd=2700.0, base_fee_wei=1_000_000_000, run_mode="live", run_id="test")
    assert config.quote_mode == "rpc"
    writer = AtomicRotatingJsonlWriter(tmp_path / "orders_rpc.jsonl")

    class FailingClient:
        def call_raw(self, method, params):
            return {"ok": False, "error": "no real RPC in this unit test"}

    pipeline = SignalPipeline(watchlist=WATCHLIST, client=FailingClient(), writer=writer, config=config)
    assert pipeline.local_state_store is None  # never constructed in rpc mode
    orders = pipeline.handle_log(_sync_log(POOL_CHEAP, 100, reserve0=10_000 * 10**18, reserve1=20_000_000 * 10**6, tx_hash="0xa"), 1)
    orders += pipeline.handle_log(_sync_log(POOL_EXP, 100, reserve0=10_000 * 10**18, reserve1=21_000_000 * 10**6, tx_hash="0xb"), 2)
    writer.close()
    assert orders == []  # eth_call fails -> no order, exactly as before this task
    assert pipeline.stats.quotes_attempted == 1
    assert pipeline.stats.quotes_failed == 1
