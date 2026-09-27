#!/usr/bin/env python3
"""
tools/test_shadow_ru_degradation.py -- R18-C3 (+ Q1 review fix): zero-network
unit tests for tools/shadow/pipeline.py's RU-budget degradation ladder
(SignalPipeline._maybe_apply_ru_degradation): once the hourly RU budget is
exhausted, degrade in a FIXED priority order -- (1) disable closing-tx
sender lookups, (2) raise the effective mispricing threshold to
gap_bps >= 1.5x hurdle_bps -- and never touch the `logs` subscription
(out of scope for pipeline.py entirely; enforced structurally, not tested
here). The level is RECOMPUTED on every RU-consuming event with hysteresis
(degrade at exhaustion, recover one step once tokens climb back above 80% of
the hourly budget) -- an adversarial Q1 review found the original
implementation was a one-way monotonic latch that never recovered even after
the token bucket fully refilled (see
test_degradation_recovers_one_step_once_budget_refills_above_80pct below,
which replaces the old test_degradation_is_monotonic_does_not_undo_when_
budget_recovers that pinned the since-fixed monotonic behavior).
"""
from __future__ import annotations

import json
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
    pipeline = _make_pipeline(tmp_path, ru_budget_per_hour=0.5)  # R19-RU: tiny (sub-1-RU) budget -- a single eth_call now costs 1 RU under the operator weights, safely exhausting it regardless of tiny refill drift
    assert pipeline.config.fetch_closing_tx_sender is True
    pipeline._record_ru("eth_call")  # 1 RU > 0.5/hour budget -- exhausts immediately
    assert pipeline.stats.ru_degradations.get("DISABLE_CLOSING_TX_SENDER_LOOKUPS") == 1
    assert pipeline.config.fetch_closing_tx_sender is False
    assert pipeline._min_excess_multiplier == 1.0  # step 2 not yet reached


def test_second_degradation_step_raises_min_excess_multiplier(tmp_path):
    pipeline = _make_pipeline(tmp_path, ru_budget_per_hour=0.5)
    pipeline._record_ru("eth_call")  # step 1 activates
    assert pipeline.config.fetch_closing_tx_sender is False
    pipeline._record_ru("eth_call")  # still exhausted -- step 2 activates
    assert pipeline.stats.ru_degradations.get("RAISE_MIN_EXCESS_MULTIPLIER_1_5X") == 1
    assert pipeline._min_excess_multiplier == 1.5
    # A third RU-consuming event has nowhere further to degrade to.
    pipeline._record_ru("eth_call")
    assert len(pipeline.stats.ru_degradations) == 2


def test_degradation_recovers_one_step_once_budget_refills_above_80pct(tmp_path):
    """Q1 review fix: replaces the old monotonic-latch test. Recovery is
    checked (and applied) one step at a time, per call to
    _maybe_apply_ru_degradation -- exactly like degradation itself."""
    pipeline = _make_pipeline(tmp_path, ru_budget_per_hour=0.5)
    pipeline._record_ru("eth_call")  # degrade step 1
    pipeline._record_ru("eth_call")  # degrade step 2
    assert pipeline._min_excess_multiplier == 1.5
    assert pipeline.config.fetch_closing_tx_sender is False

    # Below the 80% recovery threshold -- must NOT recover yet.
    pipeline.ru_budget.tokens = 0.79 * pipeline.ru_budget.budget_per_hour
    pipeline._maybe_apply_ru_degradation()
    assert pipeline._min_excess_multiplier == 1.5
    assert pipeline.config.fetch_closing_tx_sender is False

    # Above 80% -- recovers ONE step (step 2 reverts; step 1 stays active).
    pipeline.ru_budget.tokens = 0.9 * pipeline.ru_budget.budget_per_hour
    pipeline._maybe_apply_ru_degradation()
    assert pipeline._min_excess_multiplier == 1.0
    assert pipeline.config.fetch_closing_tx_sender is False  # step 1 still active

    # Still above 80% on the NEXT check -- recovers the last step too.
    pipeline._maybe_apply_ru_degradation()
    assert pipeline.config.fetch_closing_tx_sender is True
    assert pipeline._ru_degrade_level == 0

    # Fully recovered -- one more check must be a true no-op.
    ru_degradations_before = dict(pipeline.stats.ru_degradations)
    pipeline._maybe_apply_ru_degradation()
    assert pipeline.stats.ru_degradations == ru_degradations_before


def test_degradation_can_re_degrade_after_recovering_bursty_load(tmp_path):
    """Confirms the ladder reflects CURRENT budget health, not a one-way
    ratchet in either direction -- a second RU burst after a full recovery
    degrades again."""
    pipeline = _make_pipeline(tmp_path, ru_budget_per_hour=0.5)
    pipeline._record_ru("eth_call")
    pipeline._record_ru("eth_call")
    assert pipeline._ru_degrade_level == 2

    pipeline.ru_budget.tokens = pipeline.ru_budget.budget_per_hour  # fully refilled
    pipeline._maybe_apply_ru_degradation()
    pipeline._maybe_apply_ru_degradation()
    assert pipeline._ru_degrade_level == 0
    assert pipeline.config.fetch_closing_tx_sender is True

    # A fresh burst degrades again from a clean slate.
    pipeline.ru_budget.tokens = -50.0
    pipeline._maybe_apply_ru_degradation()
    assert pipeline._ru_degrade_level == 1
    assert pipeline.config.fetch_closing_tx_sender is False


def test_degradation_change_writes_ru_meter_event_line(tmp_path):
    """Each degrade/recover transition appends an immediate (ts, level,
    tokens, direction, step) event line to ru_meter.jsonl -- distinct from
    the periodic 60s window-summary lines -- so a daily report can compute
    what fraction of session time ran degraded."""
    writer = AtomicRotatingJsonlWriter(tmp_path / "orders.jsonl")
    ru_meter_path = tmp_path / "ru_meter.jsonl"
    config = PipelineConfig(
        min_pool_usd_volume=1000.0, eth_price_usd=2000.0, base_fee_wei=1,
        cu_budget=None, run_mode="live", run_id="test",
        ru_budget_per_hour=0.5, ru_meter_out_path=ru_meter_path,
    )
    pipeline = SignalPipeline(watchlist=WATCHLIST, client=object(), writer=writer, config=config)
    pipeline._record_ru("eth_call")  # degrade step 1 -- one event line
    pipeline.ru_budget.tokens = pipeline.ru_budget.budget_per_hour
    pipeline._maybe_apply_ru_degradation()  # recover step 1 -- another event line
    pipeline.close()

    lines = [json.loads(l) for l in ru_meter_path.read_text(encoding="utf-8").splitlines() if l.strip()]
    events = [l for l in lines if l.get("event") == "ru_degradation_change"]
    assert len(events) == 2
    assert events[0]["direction"] == "degrade"
    assert events[0]["level"] == 1
    assert events[1]["direction"] == "recover"
    assert events[1]["level"] == 0
    for ev in events:
        assert "tokens" in ev and "ts_utc" in ev and "step" in ev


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
