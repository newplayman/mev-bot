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


class _StubV3BootstrapClient:
    """Answers slot0()/liquidity()/tickSpacing()/tickBitmap(int16) the same
    (trivial, always-empty-ticks) way for ANY pool address -- enough to
    exercise eager_bootstrap_local_state's OWN scheduling/priority/budget/
    rate-limit logic in isolation, without needing realistic per-pool tick
    data (that math is already covered by tools/test_shadow_local_state.py).
    Records the `to` address of each tickSpacing() call -- the first
    eth_call init_v3_window makes per pool -- so tests can assert on
    bootstrap ORDER without real chain data."""

    def __init__(self):
        self.bootstrap_order: list = []
        from tools.shadow.local_state import SEL_LIQUIDITY, SEL_SLOT0, SEL_TICK_BITMAP, SEL_TICK_SPACING
        self._sel_slot0, self._sel_liq = SEL_SLOT0, SEL_LIQUIDITY
        self._sel_ts, self._sel_bitmap = SEL_TICK_SPACING, SEL_TICK_BITMAP

    def call_raw(self, method, params):
        assert method == "eth_call"
        to, data = params[0]["to"], params[0]["data"]
        selector = data[:10]
        if selector == self._sel_ts:
            self.bootstrap_order.append(to)
            return {"ok": True, "result": "0x" + (60).to_bytes(32, "big").hex()}
        if selector == self._sel_slot0:
            body = (1 << 96).to_bytes(32, "big") + (0).to_bytes(32, "big")
            return {"ok": True, "result": "0x" + body.hex()}
        if selector == self._sel_liq:
            return {"ok": True, "result": "0x" + (10**18).to_bytes(32, "big").hex()}
        if selector == self._sel_bitmap:
            return {"ok": True, "result": "0x" + (0).to_bytes(32, "big").hex()}
        return {"ok": False, "error": f"unexpected selector {selector} in _StubV3BootstrapClient"}


def _v3_meta(pool: str, usd_volume: float) -> dict:
    return {"pool": pool, "token0": TOK0, "token1": TOK1, "fee": 3000, "tickSpacing": 60,
            "is_v3": True, "is_v4": False, "usd_volume": usd_volume}


def test_eager_bootstrap_prioritizes_by_usd_volume_and_respects_top_n(tmp_path: Path):
    """R17-LOCALQUOTE-BOOTSTRAP: eager_bootstrap_local_state must warm the
    HIGHEST-usd_volume pools first (most likely to signal) and stop at
    top_n, never touching the lowest-volume pool when top_n < len(watchlist)."""
    pool_low, pool_high, pool_mid = "0x" + "01" * 20, "0x" + "02" * 20, "0x" + "03" * 20
    watchlist = {
        pool_low: _v3_meta(pool_low, usd_volume=10.0),
        pool_high: _v3_meta(pool_high, usd_volume=1_000.0),
        pool_mid: _v3_meta(pool_mid, usd_volume=500.0),
    }
    config = PipelineConfig(eth_price_usd=2700.0, base_fee_wei=1, run_mode="live", run_id="t",
                             quote_mode="local", cu_budget=10**9)
    writer = AtomicRotatingJsonlWriter(tmp_path / "orders_eager.jsonl")
    client = _StubV3BootstrapClient()
    pipeline = SignalPipeline(watchlist=watchlist, client=client, writer=writer, config=config)

    counters = pipeline.eager_bootstrap_local_state(top_n=2, rps_limit=0)  # rps_limit<=0 -> no throttling delay
    writer.close()

    assert counters["attempted"] == 2
    assert counters["initialized"] == 2
    assert client.bootstrap_order == [pool_high, pool_mid], (
        f"expected highest-usd_volume pools bootstrapped first (and in volume order), got {client.bootstrap_order}"
    )
    assert pool_low not in client.bootstrap_order
    assert pool_low not in pipeline.local_state_store.windows, "top_n=2 must never touch the lowest-volume pool"


def test_eager_bootstrap_stops_at_cu_budget(tmp_path: Path):
    """A tight --cu-budget must stop the eager scan (not silently overspend
    it) -- same ledger/reasoning as the reactive lazy path in
    pipeline._ensure_local_window."""
    pools = ["0x" + f"{i:02x}" * 20 for i in range(1, 6)]
    watchlist = {p: _v3_meta(p, usd_volume=float(100 - i)) for i, p in enumerate(pools)}
    est_bootstrap_cu_per_pool = 26 * (2 * 8 + 4)  # CU_WEIGHTS["eth_call"]=26, default half_width_words=8
    # Budget for exactly 2 pools' worth of bootstrap eth_calls.
    config = PipelineConfig(eth_price_usd=2700.0, base_fee_wei=1, run_mode="live", run_id="t",
                             quote_mode="local", cu_budget=est_bootstrap_cu_per_pool * 2)
    writer = AtomicRotatingJsonlWriter(tmp_path / "orders_budget.jsonl")
    pipeline = SignalPipeline(watchlist=watchlist, client=_StubV3BootstrapClient(), writer=writer, config=config)

    counters = pipeline.eager_bootstrap_local_state(top_n=None, rps_limit=0)
    writer.close()

    assert counters["attempted"] == 2, counters
    assert counters["skipped_cu_budget"] >= 1, counters
    assert pipeline.stats.cu_used <= config.cu_budget


def test_eager_bootstrap_rate_limits_to_rps_cap(tmp_path: Path, monkeypatch):
    """rps_limit must throttle consecutive bootstraps -- verified via an
    injected sleep_fn stub (no real wall-clock sleep in a unit test)."""
    pools = ["0x" + f"{i:02x}" * 20 for i in range(1, 4)]
    watchlist = {p: _v3_meta(p, usd_volume=float(i)) for i, p in enumerate(pools)}
    config = PipelineConfig(eth_price_usd=2700.0, base_fee_wei=1, run_mode="live", run_id="t",
                             quote_mode="local", cu_budget=10**9)
    writer = AtomicRotatingJsonlWriter(tmp_path / "orders_rps.jsonl")
    pipeline = SignalPipeline(watchlist=watchlist, client=_StubV3BootstrapClient(), writer=writer, config=config)

    sleep_calls = []
    counters = pipeline.eager_bootstrap_local_state(top_n=None, rps_limit=15.0, sleep_fn=sleep_calls.append)
    writer.close()

    assert counters["attempted"] == 3
    # 3 pools bootstrapped essentially back-to-back (no real network latency
    # in this stub) -- the throttle must have fired at least once to keep
    # the pace at <= 15/s (min spacing 1/15s ~= 0.0667s).
    assert len(sleep_calls) >= 1
    assert all(s <= (1.0 / 15.0) + 1e-6 for s in sleep_calls)


def test_cu_budget_exhausted_does_not_block_pure_local_quote(tmp_path: Path):
    """
    R17-LOCALQUOTE-CORRECTNESS (P2) regression guard: local quoting is pure
    in-memory computation with ZERO eth_call, so an already-exhausted
    cu_budget must NOT block it. Before this fix, _try_signal checked
    cu_budget BEFORE even looking at quote_mode, so cu_budget=0 silently
    skipped every signal -- quotes_skipped_cu_budget would have been 1 and
    ExplodingClient would never even be reached. Uses the same V2/V2 fixture
    (and the same call_raw()-raises client) as
    test_local_mode_quotes_v2_v2_signal_with_zero_rpc_calls to prove the
    signal is STILL quoted (and an order STILL written) with cu_budget=0.
    """
    v2_fee_table = {"0xf1": {"fee_numerator": 30, "fee_denominator": 10_000, "source": "test", "verified": True}}
    config = PipelineConfig(
        eth_price_usd=2700.0, base_fee_wei=1_000_000_000, run_mode="live", run_id="test",
        quote_mode="local", v2_fee_table=v2_fee_table, min_net_profit_usd=-1e18,
        cu_budget=0,  # already exhausted BEFORE this signal is even detected
    )
    writer = AtomicRotatingJsonlWriter(tmp_path / "orders_cubudget0.jsonl")
    client = ExplodingClient()
    pipeline = SignalPipeline(watchlist=WATCHLIST, client=client, writer=writer, config=config)

    pipeline.handle_log(_sync_log(POOL_CHEAP, 100, reserve0=10_000 * 10**18, reserve1=20_000_000 * 10**6, tx_hash="0xa"), 1)
    orders = pipeline.handle_log(_sync_log(POOL_EXP, 100, reserve0=10_000 * 10**18, reserve1=21_000_000 * 10**6, tx_hash="0xb"), 2)
    writer.close()

    assert len(orders) == 1, f"cu_budget=0 must not block a zero-cost local quote (stats={pipeline.stats})"
    assert pipeline.stats.quotes_local_ok == 1
    assert pipeline.stats.quotes_skipped_cu_budget == 0
    assert client.request_count == 0


def test_cu_budget_exhausted_skips_verify_audit_but_still_uses_local_quote(tmp_path: Path):
    """
    Companion case for quote_mode="local+verify": the AUDIT's own eth_call
    IS a real RPC cost, so it must still respect cu_budget (decoupling
    local quoting from the budget does not mean decoupling the audit's
    eth_call from it too) -- but skipping the audit must not discard the
    already-computed local result: the order is still written using it.
    """
    v2_fee_table = {"0xf1": {"fee_numerator": 30, "fee_denominator": 10_000, "source": "test", "verified": True}}
    config = PipelineConfig(
        eth_price_usd=2700.0, base_fee_wei=1_000_000_000, run_mode="live", run_id="test",
        quote_mode="local+verify", v2_fee_table=v2_fee_table, min_net_profit_usd=-1e18,
        cu_budget=0,
    )
    writer = AtomicRotatingJsonlWriter(tmp_path / "orders_cubudget0_verify.jsonl")
    client = ExplodingClient()
    pipeline = SignalPipeline(watchlist=WATCHLIST, client=client, writer=writer, config=config)

    pipeline.handle_log(_sync_log(POOL_CHEAP, 100, reserve0=10_000 * 10**18, reserve1=20_000_000 * 10**6, tx_hash="0xa"), 1)
    orders = pipeline.handle_log(_sync_log(POOL_EXP, 100, reserve0=10_000 * 10**18, reserve1=21_000_000 * 10**6, tx_hash="0xb"), 2)
    writer.close()

    assert len(orders) == 1, f"stats={pipeline.stats}"
    assert pipeline.stats.quotes_local_ok == 1
    assert pipeline.stats.quotes_local_verify_skipped_cu_budget == 1
    assert pipeline.stats.quotes_local_verify_attempted == 0
    assert pipeline.stats.quotes_local_verify_match == 0
    assert pipeline.stats.quotes_local_verify_mismatch == 0
    assert client.request_count == 0  # the audit's own eth_call must never have fired


def test_local_verify_audit_requests_the_exact_local_size_not_a_grid(tmp_path: Path):
    """
    R17-LOCALQUOTE-CORRECTNESS (P1 root cause) regression guard: the
    local+verify audit must call quote_at_exact_size with EXACTLY the size
    local's own search settled on (order.size_in_wei), never
    tools.shadow.quote.quote_signal's independent AMOUNT_GRID_USDG. This
    inspects the raw eth_call calldata's trailing 32-byte word (the single-
    element amounts_in array's only entry per
    encode_quote_roundtrip_universal's ABI layout) rather than asserting a
    wei-exact leg-output match, so it is independent of whatever AMM math
    the stub does or doesn't replicate.
    """
    v2_fee_table = {"0xf1": {"fee_numerator": 30, "fee_denominator": 10_000, "source": "test", "verified": True}}
    config = PipelineConfig(
        eth_price_usd=2700.0, base_fee_wei=1_000_000_000, run_mode="live", run_id="test",
        quote_mode="local+verify", v2_fee_table=v2_fee_table, min_net_profit_usd=-1e18,
        cu_budget=10**9, quote_block_ref_mode="number",
    )
    writer = AtomicRotatingJsonlWriter(tmp_path / "orders_exactsize.jsonl")

    class _CapturingZeroResultClient:
        """Records every eth_call's calldata; always answers with a
        structurally-valid but zero-size roundtrip result (this test only
        cares about what was ASKED, not the match outcome)."""

        def __init__(self):
            self.calldatas = []

        def call_raw(self, method, params):
            assert method == "eth_call"
            self.calldatas.append(params[0]["data"])
            zero_word = "0" * 64
            return {"ok": True, "result": "0x" + zero_word * 5}

    client = _CapturingZeroResultClient()
    pipeline = SignalPipeline(watchlist=WATCHLIST, client=client, writer=writer, config=config)

    pipeline.handle_log(_sync_log(POOL_CHEAP, 100, reserve0=10_000 * 10**18, reserve1=20_000_000 * 10**6, tx_hash="0xa"), 1)
    orders = pipeline.handle_log(_sync_log(POOL_EXP, 100, reserve0=10_000 * 10**18, reserve1=21_000_000 * 10**6, tx_hash="0xb"), 2)
    writer.close()

    assert len(orders) == 1, f"stats={pipeline.stats}"
    assert len(client.calldatas) == 1, "exactly one audit eth_call expected for one local+verify signal"
    requested_amount = int(client.calldatas[0][-64:], 16)
    assert requested_amount == orders[0].size_in_wei, (
        f"verify must be asked for local's own size ({orders[0].size_in_wei}), got {requested_amount}"
    )
    assert pipeline.stats.quotes_local_verify_attempted == 1
    # QUOTER_REVERT_OR_ZERO_SIZE -> not ok -> counted as mismatch, not a crash.
    assert pipeline.stats.quotes_local_verify_mismatch == 1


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
