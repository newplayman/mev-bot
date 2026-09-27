#!/usr/bin/env python3
"""
tools/test_shadow_arbplan_wiring.py -- R19-PLAN integration test: drives
tools/shadow/pipeline.SignalPipeline end-to-end (quote_mode="local", zero RPC
-- same fixture shape as tools/test_shadow_pipeline_localquote.py) and
confirms every ShadowOrder it writes also carries the LIVE ArbExecutorV1
executeArb calldata (`arb_executor_v1_calldata` + `arb_plan`), matching what
tools.live.arbplan would build directly from that order's own fields --
i.e. shadow really does cover the real execution path end-to-end, not just
at the unit level tested in tools/test_arbplan_golden.py.
"""
from __future__ import annotations

from pathlib import Path

from tools.live.arbplan import EXECUTE_ARB_SELECTOR
from tools.radar_full_scanner import USDG_ADDR, WETH_ADDR
from tools.shadow.pipeline import PipelineConfig, SignalPipeline
from tools.shadow.shadow_order import AtomicRotatingJsonlWriter

POOL_CHEAP = "0x" + "c1" * 20
POOL_EXP = "0x" + "e2" * 20
TOK0 = WETH_ADDR
TOK1 = USDG_ADDR

V2_SYNC_TOPIC = "0x1c411e9a96e071241c2f21f7726b17ae89e3cab4c78be50e062b03a9fffbbad1"

WATCHLIST = {
    POOL_CHEAP: {"pool": POOL_CHEAP, "token0": TOK0, "token1": TOK1, "fee": 30, "factory": "0xf1",
                 "is_v3": False, "is_v4": False, "usd_volume": 1_000_000.0},
    POOL_EXP: {"pool": POOL_EXP, "token0": TOK0, "token1": TOK1, "fee": 30, "factory": "0xf1",
               "is_v3": False, "is_v4": False, "usd_volume": 1_000_000.0},
}

V2_FEE_TABLE = {"0xf1": {"fee_numerator": 30, "fee_denominator": 10_000, "source": "test", "verified": True}}

# A realistic RH (Arbitrum Orbit, chain_id 4663) L2 block height -- well
# above tools.live.arbplan.L2_BLOCK_SANITY_MIN (50,000,000). Using a small
# fixture-style block number like 100 here would make build_arb_plan
# correctly REJECT it (see tools/test_arbplan_golden.py's own L1/L2 sanity
# tests) and this test would only be exercising the arbplan_error path, not
# the happy path this test is meant to cover.
REALISTIC_L2_BLOCK = 72_524_222


def _sync_log(pool: str, block_number: int, reserve0: int, reserve1: int, tx_hash: str) -> dict:
    data = "0x" + reserve0.to_bytes(32, "big").hex() + reserve1.to_bytes(32, "big").hex()
    return {"address": pool, "topics": [V2_SYNC_TOPIC], "data": data,
            "blockNumber": hex(block_number), "transactionHash": tx_hash, "logIndex": "0x0",
            "blockHash": "0x" + "ab" * 32}


class ExplodingClient:
    """Same zero-RPC proof as tools/test_shadow_pipeline_localquote.py: any
    call_raw() invocation (including one arbplan's build might accidentally
    trigger) fails the test immediately."""

    def call_raw(self, method, params):  # pragma: no cover -- only hit on a bug
        raise AssertionError(f"unexpected RPC call while building arbplan calldata: {method}({params})")


def _run_pipeline(tmp_path: Path, base_fee_wei: int = 1, **config_kwargs) -> list:
    # base_fee_wei defaults to 1 (a negligible gas cost) so this fixture's
    # trade nets a genuinely POSITIVE profit -- at the more realistic
    # base_fee_wei=1_000_000_000 (1 gwei) used elsewhere in this repo's
    # tests, this exact fixture's gas cost (~$1.28, see
    # test_negative_net_profit_order_gets_arbplan_error_not_a_fabricated_min_profit
    # below) exceeds its gross profit and the order is a real net LOSS --
    # which is exactly the case tools.live.arbplan.compute_min_profit must
    # now refuse to paper over with a fabricated minProfit (Q1 review, PR #63).
    config = PipelineConfig(
        eth_price_usd=2700.0, base_fee_wei=base_fee_wei, run_mode="live", run_id="test",
        quote_mode="local", v2_fee_table=V2_FEE_TABLE, min_net_profit_usd=-1e18,
        **config_kwargs,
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


def test_shadow_order_carries_live_arbexecutorv1_calldata_by_default(tmp_path: Path):
    orders = _run_pipeline(tmp_path)
    assert len(orders) == 1, f"expected exactly one shadow order, got {len(orders)}"
    order = orders[0]

    assert order.arbplan_error == ""
    assert order.arb_executor_v1_calldata.startswith(EXECUTE_ARB_SELECTOR)
    # Well-formed ABI calldata: selector (4 bytes) + N*32-byte words, no
    # partial trailing word.
    body_hex = order.arb_executor_v1_calldata[len(EXECUTE_ARB_SELECTOR):]
    assert len(body_hex) % 64 == 0
    assert len(body_hex) > 0

    plan = order.arb_plan
    assert plan  # non-empty dict
    assert plan["direction"] == order.direction
    assert plan["amountIn"] == order.size_in_wei
    assert plan["maxBlockNumber"] == order.target_block + 2  # default slack
    assert plan["minProfit"] >= 1
    assert plan["legA"].startswith("0x")
    assert plan["legB"].startswith("0x")

    # This ShadowOrder's ExecSimArbV4 calldata (already-existing field) and
    # its new ArbExecutorV1 calldata are DIFFERENT selectors/shapes (two
    # distinct contracts) but both non-empty for the same underlying trade.
    assert order.exec_sim_arb_v4_calldata != ""
    assert order.arb_executor_v1_calldata != order.exec_sim_arb_v4_calldata


def test_emit_arbplan_flag_disables_the_new_fields(tmp_path: Path):
    orders = _run_pipeline(tmp_path, emit_arbplan=False)
    assert len(orders) == 1
    order = orders[0]
    assert order.arb_executor_v1_calldata == ""
    assert order.arb_plan == {}
    assert order.arbplan_error == ""
    # The pre-existing ExecSimArbV4 calldata path is completely unaffected by
    # the flag -- --no-emit-arbplan turns off ONLY the new fields.
    assert order.exec_sim_arb_v4_calldata != ""


def test_arbplan_l2_block_used_is_the_signals_own_block_number(tmp_path: Path):
    orders = _run_pipeline(tmp_path)
    order = orders[0]
    assert order.arb_plan["maxBlockNumber"] == order.target_block + 2
    assert order.target_block == REALISTIC_L2_BLOCK  # the fixture's own block_number


def test_negative_net_profit_order_gets_arbplan_error_not_a_fabricated_min_profit(tmp_path: Path):
    """Q1 review (PR #63): the SAME fixture trade, but at a realistic
    base_fee_wei=1e9 (1 gwei) instead of this file's default 1 wei, costs
    more gas (~$1.28) than its gross profit -- a genuine net LOSS. The
    ShadowOrder must still be written (this pipeline's min_net_profit_usd is
    deliberately -1e18 here, matching tools/test_shadow_pipeline_localquote.py's
    own "accept any size" fixtures), but its ArbPlan build must fail closed
    with arbplan_error, NEVER a fabricated positive minProfit."""
    orders = _run_pipeline(tmp_path, base_fee_wei=1_000_000_000)
    assert len(orders) == 1
    order = orders[0]

    assert order.est_net_profit_usd < 0
    assert "NON_POSITIVE_EST_PROFIT" in order.arbplan_error
    assert order.arb_executor_v1_calldata == ""
    assert order.arb_plan == {}
    # The pre-existing ExecSimArbV4 calldata path is entirely unaffected --
    # only the NEW arbplan fields fail closed for a net-negative order.
    assert order.exec_sim_arb_v4_calldata != ""
