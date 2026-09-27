#!/usr/bin/env python3
"""
tools/test_shadow_ru_degradation.py -- R18-C3: zero-network unit tests for
tools/shadow/pipeline.py's RU-budget degradation ladder
(SignalPipeline._maybe_apply_ru_degradation): once the hourly RU budget is
exhausted, degrade in a FIXED priority order -- (1) disable closing-tx
sender lookups, (2) raise the effective mispricing threshold to
gap_bps >= 1.5x hurdle_bps -- and never touch the `logs` subscription
(out of scope for pipeline.py entirely; enforced structurally, not tested
here).
"""
from __future__ import annotations

from pathlib import Path

from tools.shadow.pipeline import PipelineConfig, SignalPipeline
from tools.shadow.shadow_order import AtomicRotatingJsonlWriter

POOL_CHEAP = "0xcheap00000000000000000000000000000000"
POOL_EXP = "0xexp0000000000000000000000000000000000"

WATCHLIST = {
    POOL_CHEAP: {"token0": "0x1", "token1": "0x2", "fee": 30, "is_v3": False, "is_v4": False, "usd_volume": 100000.0},
    POOL_EXP: {"token0": "0x1", "token1": "0x2", "fee": 30, "is_v3": False, "is_v4": False, "usd_volume": 100000.0},
}

V2_SYNC_TOPIC = "0x1c411e9a96e071241c2f21f7726b17ae89e3cab4c78be50e062b03a9fffbbad1"


def _sync_log(pool: str, block_number: int, reserve0: int, reserve1: int, log_index: int = 0, tx_hash: str = "0xtx") -> dict:
    data = "0x" + reserve0.to_bytes(32, "big").hex() + reserve1.to_bytes(32, "big").hex()
    return {"address": pool, "topics": [V2_SYNC_TOPIC], "data": data,
            "blockNumber": hex(block_number), "transactionHash": tx_hash, "logIndex": hex(log_index)}


def _make_pipeline(tmp_path: Path, ru_budget_per_hour) -> SignalPipeline:
    writer = AtomicRotatingJsonlWriter(tmp_path / "orders.jsonl")
    config = PipelineConfig(
        min_pool_usd_volume=1000.0, eth_price_usd=2000.0, base_fee_wei=1,
        cu_budget=None, run_mode="live", run_id="test",
        ru_budget_per_hour=ru_budget_per_hour,
    )
    return SignalPipeline(watchlist=WATCHLIST, client=object(), writer=writer, config=config)


def test_no_degradation_while_budget_not_exhausted(tmp_path):
    pipeline = _make_pipeline(tmp_path, ru_budget_per_hour=80_000)
    pipeline._record_ru("eth_call")  # tiny spend, nowhere near 80k
    assert pipeline.stats.ru_degradations == {}
    assert pipeline.config.fetch_closing_tx_sender is True
    assert pipeline._min_excess_multiplier == 1.0


def test_first_degradation_step_disables_closing_tx_sender_lookups(tmp_path):
    pipeline = _make_pipeline(tmp_path, ru_budget_per_hour=10)  # tiny budget, easy to exhaust
    assert pipeline.config.fetch_closing_tx_sender is True
    pipeline._record_ru("eth_call")  # 20 RU > 10/hour budget -- exhausts immediately
    assert pipeline.stats.ru_degradations.get("DISABLE_CLOSING_TX_SENDER_LOOKUPS") == 1
    assert pipeline.config.fetch_closing_tx_sender is False
    assert pipeline._min_excess_multiplier == 1.0  # step 2 not yet reached


def test_second_degradation_step_raises_min_excess_multiplier(tmp_path):
    pipeline = _make_pipeline(tmp_path, ru_budget_per_hour=10)
    pipeline._record_ru("eth_call")  # step 1 activates
    assert pipeline.config.fetch_closing_tx_sender is False
    pipeline._record_ru("eth_call")  # still exhausted -- step 2 activates
    assert pipeline.stats.ru_degradations.get("RAISE_MIN_EXCESS_MULTIPLIER_1_5X") == 1
    assert pipeline._min_excess_multiplier == 1.5
    # A third RU-consuming event has nowhere further to degrade to.
    pipeline._record_ru("eth_call")
    assert len(pipeline.stats.ru_degradations) == 2


def test_degradation_is_monotonic_does_not_undo_when_budget_recovers(tmp_path, monkeypatch):
    pipeline = _make_pipeline(tmp_path, ru_budget_per_hour=10)
    pipeline._record_ru("eth_call")
    pipeline._record_ru("eth_call")
    assert pipeline._min_excess_multiplier == 1.5
    # Simulate the budget having refilled well above exhaustion.
    pipeline.ru_budget.tokens = pipeline.ru_budget.budget_per_hour
    assert not pipeline.ru_budget.exhausted()
    pipeline._maybe_apply_ru_degradation()  # must be a no-op -- already fully degraded, never un-degrades
    assert pipeline.config.fetch_closing_tx_sender is False
    assert pipeline._min_excess_multiplier == 1.5


def test_ru_budget_none_disables_degradation_entirely(tmp_path):
    pipeline = _make_pipeline(tmp_path, ru_budget_per_hour=None)
    assert pipeline.ru_budget is None
    for _ in range(100):
        pipeline._record_ru("eth_call")
    assert pipeline.stats.ru_degradations == {}
    assert pipeline.config.fetch_closing_tx_sender is True


def test_raised_excess_multiplier_actually_filters_marginal_signals(tmp_path, monkeypatch):
    """Confirms the degraded threshold has a REAL effect on _try_signal, not
    just on the multiplier field: at 1.0x (default) a signal with
    gap_bps just over hurdle_bps qualifies; forcing 1.5x rejects it. Uses a
    real priceable (WETH/USDG) pair -- WATCHLIST's own "0x1"/"0x2" tokens
    fail pair_is_priceable first, which would mask this check entirely."""
    import tools.shadow.pipeline as pipeline_mod
    from tools.shadow.quote import QuoteResult
    from tools.radar_full_scanner import USDG_ADDR, WETH_ADDR

    monkeypatch.setattr(pipeline_mod, "quote_signal", lambda **kw: QuoteResult(ok=False, reason="not exercised"))

    pool_cheap, pool_exp = "0x" + "c1" * 20, "0x" + "e2" * 20
    priceable_watchlist = {
        pool_cheap: {"token0": WETH_ADDR, "token1": USDG_ADDR, "fee": 30, "is_v3": False, "is_v4": False, "usd_volume": 100000.0},
        pool_exp: {"token0": WETH_ADDR, "token1": USDG_ADDR, "fee": 30, "is_v3": False, "is_v4": False, "usd_volume": 100000.0},
    }

    def _make(ru_budget_per_hour):
        writer = AtomicRotatingJsonlWriter(tmp_path / f"orders_{ru_budget_per_hour}.jsonl")
        config = PipelineConfig(
            min_pool_usd_volume=1000.0, eth_price_usd=2000.0, base_fee_wei=1,
            cu_budget=None, run_mode="live", run_id="test", ru_budget_per_hour=ru_budget_per_hour,
        )
        return SignalPipeline(watchlist=priceable_watchlist, client=object(), writer=writer, config=config)

    # pool_cheap/pool_exp fee=30bps each -> hurdle_bps=60. A ~65bps gap
    # clears the DEFAULT (1.0x, i.e. gap>hurdle) filter but not 1.5x*60=90.
    pipeline = _make(80_000)
    pipeline.handle_log(_sync_log(pool_cheap, 100, reserve0=10**24, reserve1=10**24), 0)
    pipeline.handle_log(_sync_log(pool_exp, 100, reserve0=10**24, reserve1=10**24 * 10065 // 10000), 0)
    assert pipeline.stats.signals_detected == 1
    assert pipeline.stats.signals_skipped_unpriced == 0
    assert pipeline.stats.signals_skipped_excess_threshold_degraded == 0

    pipeline2 = _make(80_000)
    pipeline2._min_excess_multiplier = 1.5  # simulate already-degraded state
    pipeline2.handle_log(_sync_log(pool_cheap, 100, reserve0=10**24, reserve1=10**24), 0)
    pipeline2.handle_log(_sync_log(pool_exp, 100, reserve0=10**24, reserve1=10**24 * 10065 // 10000), 0)
    assert pipeline2.stats.signals_detected == 1  # judge_pair still finds it (excess>0)
    assert pipeline2.stats.signals_skipped_excess_threshold_degraded == 1  # but pipeline declines to quote it
