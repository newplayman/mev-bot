"""
tools/test_shadow_governor_simulated_outcomes.py -- R19-GOV: unit tests for
tools/shadow/pipeline.py's SignalPipeline._record_governor_simulated_outcome,
the WIN/LOSE/TIE/STILL_OPEN -> Governor.record_outcome bridge that lets a
shadow/replay run produce a realistic "what the governor would have done
this session" trace, without ever signing or broadcasting anything.

Mirrors tools/test_shadow_pipeline_live_reconcile.py's approach: registers a
ClosingWatch directly via the pipeline's own _register_closing_watch (rather
than going through the full detect -> quote_signal -> sizing path, which is
already covered elsewhere) and drives real Sync logs through the pipeline's
actual handle_log() entrypoint to produce each verdict.
"""
from __future__ import annotations

import time
from pathlib import Path

from tools.live.governor import Governor, GovernorConfig, USDG_ADDR
from tools.shadow.pipeline import PipelineConfig, SignalPipeline
from tools.shadow.shadow_order import AtomicRotatingJsonlWriter, ShadowOrder

POOL_CHEAP = "0xcheap00000000000000000000000000000000"
POOL_EXP = "0xexp0000000000000000000000000000000000"

WATCHLIST = {
    POOL_CHEAP: {"token0": "0x1", "token1": "0x2", "fee": 30, "is_v3": False, "is_v4": False, "usd_volume": 100000.0},
    POOL_EXP: {"token0": "0x1", "token1": "0x2", "fee": 30, "is_v3": False, "is_v4": False, "usd_volume": 100000.0},
}

V2_SYNC_TOPIC = "0x1c411e9a96e071241c2f21f7726b17ae89e3cab4c78be50e062b03a9fffbbad1"


def _sync_log(pool: str, block_number: int, reserve0: int, reserve1: int, log_index: int = 0, tx_hash: str = "0xtx") -> dict:
    data = "0x" + reserve0.to_bytes(32, "big").hex() + reserve1.to_bytes(32, "big").hex()
    return {
        "address": pool, "topics": [V2_SYNC_TOPIC], "data": data,
        "blockNumber": hex(block_number), "transactionHash": tx_hash, "logIndex": hex(log_index),
    }


class FakeHttpClient:
    def call_raw(self, method, params):
        return {"ok": True, "result": None}


def _make_governor(tmp_path: Path) -> Governor:
    config = GovernorConfig(
        live_trading_env_flag=False,
        live_trading_config_flag=False,
        max_borrow_wei_per_trade_by_asset={USDG_ADDR: 10**18},
        max_gas_wei_per_trade=10**17,
        max_gas_wei_per_day=10**18,
        max_loss_usd_per_day=1_000.0,
        max_consecutive_failures=10,
        total_stop_loss_usd=10_000.0,
        stop_loss_baseline_usd=100_000.0,
        kill_switch_file=tmp_path / "kill.switch",
        audit_log_path=tmp_path / "audit.jsonl",
        state_file=tmp_path / "state.json",
    )
    return Governor(config)


def _make_pipeline(tmp_path: Path, governor=None, closing_horizon_blocks=600) -> SignalPipeline:
    writer = AtomicRotatingJsonlWriter(tmp_path / "orders.jsonl")
    closing_path = tmp_path / "orders.live_reconcile.jsonl"
    config = PipelineConfig(
        min_pool_usd_volume=1000.0, eth_price_usd=2000.0, base_fee_wei=1,
        cu_budget=None, run_mode="shadow", run_id="test", closing_horizon_blocks=closing_horizon_blocks,
    )
    return SignalPipeline(watchlist=dict(WATCHLIST), client=FakeHttpClient(), writer=writer,
                           config=config, closing_out_path=closing_path, governor=governor)


def _seed_states(pipeline, block=100):
    pipeline.handle_log(_sync_log(POOL_CHEAP, block, reserve0=10**24, reserve1=10**24), 0)
    pipeline.handle_log(_sync_log(POOL_EXP, block, reserve0=10**24, reserve1=10**24), 0)


def _register_order_with_governor(
    pipeline: SignalPipeline, governor: Governor, order_id: str,
    target_block=100, hurdle_bps=60.0, submit_latency_ms=12.0,
    gas_estimate_units=200_000, gas_price_wei=30_000_000_000, gas_cost_usd=18.0,
    est_net_profit_usd=25.0, reserved: bool = True,
) -> ShadowOrder:
    """Mirrors what SignalPipeline._finalize_quote_result now does (evaluate
    -> reserve -> register the closing watch with governor_order_id/
    governor_reserved) but at the ClosingWatch-registration layer directly,
    the same shortcut tools/test_shadow_pipeline_live_reconcile.py's own
    _register_order takes to stay out of the detect/quote/sizing path
    (already covered elsewhere)."""
    quote_completed_at_utc = time.time()
    order = ShadowOrder(
        detected_at_utc=quote_completed_at_utc, detected_at_block=target_block,
        quote_completed_at_utc=quote_completed_at_utc,
        planned_submit_at_utc=quote_completed_at_utc + submit_latency_ms / 1000.0,
        submit_latency_ms_assumed=submit_latency_ms, target_block=target_block,
        pool_cheap=POOL_CHEAP, pool_expensive=POOL_EXP, hurdle_bps=hurdle_bps,
        est_net_profit_usd=est_net_profit_usd, run_id="test", run_mode="shadow",
        gas_estimate_units=gas_estimate_units, gas_price_wei=gas_price_wei, gas_cost_usd=gas_cost_usd,
        flashloan_asset="USDG", flashloan_amount_wei=1000 * 10**6,
    )
    if reserved:
        governor.reserve(order_id, gas_estimate_units * gas_price_wei)
    key = (order.detected_at_utc, order.target_block, order.pool_cheap, order.pool_expensive, order.direction)
    pipeline._register_closing_watch(key, order, governor_order_id=order_id, governor_reserved=reserved)
    return order


def test_win_verdict_records_simulated_success_with_est_net_profit(tmp_path: Path) -> None:
    governor = _make_governor(tmp_path)
    pipeline = _make_pipeline(tmp_path, governor=governor)
    _seed_states(pipeline, block=100)
    order = _register_order_with_governor(pipeline, governor, "ord_win", target_block=100, est_net_profit_usd=42.0)

    submit_at = order.planned_submit_at_utc
    pipeline.block_time_table.record(101, submit_at - 0.5)
    pipeline.block_time_table.record(102, submit_at + 0.5)
    pipeline.handle_log(_sync_log(POOL_EXP, 101, reserve0=10**24, reserve1=10**24 * 101 // 100), 0)
    pipeline.handle_log(_sync_log(POOL_EXP, 103, reserve0=10**24, reserve1=10**24, tx_hash="0xclosing"), 0)

    assert pipeline.stats.governor_sim_wins == 1
    assert pipeline.stats.governor_sim_losses == 0
    assert pipeline.stats.governor_sim_outcomes_recorded == 1
    # A WIN's realized_pnl_usd is the order's own estimated net profit --
    # cumulative_loss_from_baseline_usd DECREASES by that amount (a profit).
    assert governor.state.cumulative_loss_from_baseline_usd == -42.0
    assert governor.state.consecutive_failures == 0
    expected_gas_wei = order.gas_estimate_units * order.gas_price_wei
    assert governor.state.daily_gas_wei_used == expected_gas_wei
    # The reservation was released.
    assert governor.state.daily_gas_wei_reserved == 0
    assert governor.state.pending_orders == {}


def test_lose_verdict_records_simulated_failed_attempt(tmp_path: Path) -> None:
    governor = _make_governor(tmp_path)
    pipeline = _make_pipeline(tmp_path, governor=governor)
    _seed_states(pipeline, block=100)
    order = _register_order_with_governor(
        pipeline, governor, "ord_lose", target_block=100, gas_cost_usd=18.0,
    )

    submit_at = order.planned_submit_at_utc
    pipeline.block_time_table.record(104, submit_at - 0.5)
    pipeline.block_time_table.record(105, submit_at + 0.5)
    pipeline.handle_log(_sync_log(POOL_EXP, 100, reserve0=10**24, reserve1=10**24 * 101 // 100), 0)
    # closing happens earlier, at block 101 -- someone else got there first -> LOSE
    pipeline.handle_log(_sync_log(POOL_EXP, 101, reserve0=10**24, reserve1=10**24), 0)

    assert pipeline.stats.governor_sim_wins == 0
    assert pipeline.stats.governor_sim_losses == 1
    assert pipeline.stats.governor_sim_outcomes_recorded == 1
    # A LOSE (not_included) is a pure loss, never a profit, and never the
    # full gas_cost_usd -- only the conservative failed-attempt fraction.
    from tools.shadow.pipeline import GOVERNOR_FAILED_ATTEMPT_GAS_FRACTION
    expected_loss = 18.0 * GOVERNOR_FAILED_ATTEMPT_GAS_FRACTION
    assert governor.state.daily_loss_usd == expected_loss
    assert governor.state.cumulative_loss_from_baseline_usd == expected_loss
    # A failure (not a success) increments consecutive_failures.
    assert governor.state.consecutive_failures == 1
    assert governor.state.daily_gas_wei_reserved == 0


def test_tie_verdict_counted_as_conservative_failure_never_a_win(tmp_path: Path) -> None:
    governor = _make_governor(tmp_path)
    pipeline = _make_pipeline(tmp_path, governor=governor)
    _seed_states(pipeline, block=100)
    order = _register_order_with_governor(pipeline, governor, "ord_tie", target_block=100)

    submit_at = order.planned_submit_at_utc
    pipeline.block_time_table.record(100, submit_at - 1.0)
    pipeline.block_time_table.record(103, submit_at + 0.5)
    pipeline.handle_log(_sync_log(POOL_EXP, 101, reserve0=10**24, reserve1=10**24 * 101 // 100), 0)
    pipeline.handle_log(_sync_log(POOL_EXP, 103, reserve0=10**24, reserve1=10**24), 0)  # same block -> TIE

    assert pipeline.stats.governor_sim_wins == 0
    assert pipeline.stats.governor_sim_losses == 1
    assert governor.state.consecutive_failures == 1
    assert governor.state.daily_loss_usd > 0.0


def test_still_open_records_expired_unknown_and_releases_reservation(tmp_path: Path) -> None:
    """Q1 review of PR #64: a STILL_OPEN verdict must call
    record_outcome(result="expired_unknown") immediately, releasing the
    reservation and charging its full gas estimate as a worst-case
    daily_gas_wei_used spend -- leaving it outstanding forever was a genuine
    reservation leak (a 20-order repro rejected orders from #4 onward on
    phantom reservations with zero real gas ever recorded; see
    tools/test_live_governor.py's
    test_reservation_leak_regression_20_unresolved_orders_never_falsely_reject).
    No pnl change and no effect on consecutive_failures -- an outcome that
    will never be known is neither a win nor a measured failure."""
    governor = _make_governor(tmp_path)
    pipeline = _make_pipeline(tmp_path, governor=governor, closing_horizon_blocks=2)
    _seed_states(pipeline, block=100)
    order = _register_order_with_governor(pipeline, governor, "ord_open", target_block=100)
    expected_gas_wei = order.gas_estimate_units * order.gas_price_wei

    # Advance the LOG clock (the max block actually processed via
    # handle_log) directly, past target_block(100) + horizon(2) -- exactly
    # tools/test_shadow_pipeline_live_reconcile.py's own
    # test_still_open_when_no_closing_within_horizon pattern -- so this
    # watch times out with NO closing event ever appearing for this pair ->
    # STILL_OPEN / NO_CLOSE_WITHIN_HORIZON.
    pipeline._note_block(200, 0)
    pipeline._sweep_still_open()

    assert pipeline.stats.governor_sim_outcomes_recorded == 1
    assert pipeline.stats.governor_sim_wins == 0
    assert pipeline.stats.governor_sim_losses == 0
    assert pipeline.stats.governor_expired_unknown == 1
    # Reservation released, worst-case gas charged as used, no pnl/failure effect.
    assert governor.state.daily_gas_wei_reserved == 0
    assert governor.state.pending_orders == {}
    assert governor.state.daily_gas_wei_used == expected_gas_wei
    assert governor.state.daily_loss_usd == 0.0
    assert governor.state.cumulative_loss_from_baseline_usd == 0.0
    assert governor.state.consecutive_failures == 0
    assert governor.state.expired_unknown_count == 1


def test_pipeline_shutdown_finalizes_remaining_reservations_as_expired_unknown(tmp_path: Path) -> None:
    """finalize_all_remaining (called at pipeline shutdown) marks any watch
    still open as STILL_OPEN -- routed through the SAME _finalize_closing
    call, so a reservation still outstanding at shutdown is force-finalized
    as expired_unknown too, never silently abandoned."""
    governor = _make_governor(tmp_path)
    pipeline = _make_pipeline(tmp_path, governor=governor)
    _seed_states(pipeline, block=100)
    order = _register_order_with_governor(pipeline, governor, "ord_shutdown", target_block=100)
    expected_gas_wei = order.gas_estimate_units * order.gas_price_wei

    assert len(pipeline.closing_watches) == 1
    pipeline.finalize_all_remaining(reason="test shutdown")

    assert len(pipeline.closing_watches) == 0
    assert pipeline.stats.governor_expired_unknown == 1
    assert governor.state.daily_gas_wei_reserved == 0
    assert governor.state.pending_orders == {}
    assert governor.state.daily_gas_wei_used == expected_gas_wei


def test_not_reserved_order_never_triggers_governor_call_on_win(tmp_path: Path) -> None:
    """An order the governor would have rejected outright at evaluate() time
    (would_allow_if_live False, so the caller never reserved it) must not
    produce a simulated outcome even on an eventual WIN verdict -- it was
    never something a live run would have attempted."""
    governor = _make_governor(tmp_path)
    pipeline = _make_pipeline(tmp_path, governor=governor)
    _seed_states(pipeline, block=100)
    order = _register_order_with_governor(pipeline, governor, "ord_not_reserved", target_block=100, reserved=False)

    submit_at = order.planned_submit_at_utc
    pipeline.block_time_table.record(101, submit_at - 0.5)
    pipeline.block_time_table.record(102, submit_at + 0.5)
    pipeline.handle_log(_sync_log(POOL_EXP, 101, reserve0=10**24, reserve1=10**24 * 101 // 100), 0)
    pipeline.handle_log(_sync_log(POOL_EXP, 103, reserve0=10**24, reserve1=10**24, tx_hash="0xclosing"), 0)

    assert pipeline.stats.governor_sim_outcomes_recorded == 0
    assert governor.state.daily_gas_wei_used == 0
    assert governor.state.cumulative_loss_from_baseline_usd == 0.0


def test_governor_none_path_never_touches_sim_stats(tmp_path: Path) -> None:
    """governor=None (the default) leaves the new governor_sim_* stats at 0
    and takes the exact same code path as before R19-GOV -- no simulated-
    outcome bookkeeping is even attempted."""
    pipeline = _make_pipeline(tmp_path, governor=None)
    _seed_states(pipeline, block=100)

    quote_completed_at_utc = time.time()
    order = ShadowOrder(
        detected_at_utc=quote_completed_at_utc, detected_at_block=100,
        quote_completed_at_utc=quote_completed_at_utc,
        planned_submit_at_utc=quote_completed_at_utc + 0.012,
        submit_latency_ms_assumed=12.0, target_block=100,
        pool_cheap=POOL_CHEAP, pool_expensive=POOL_EXP, hurdle_bps=60.0,
        est_net_profit_usd=25.0, run_id="test", run_mode="shadow",
    )
    key = (order.detected_at_utc, order.target_block, order.pool_cheap, order.pool_expensive, order.direction)
    pipeline._register_closing_watch(key, order)  # no governor_order_id/governor_reserved

    pipeline.block_time_table.record(101, order.planned_submit_at_utc - 0.5)
    pipeline.block_time_table.record(102, order.planned_submit_at_utc + 0.5)
    pipeline.handle_log(_sync_log(POOL_EXP, 101, reserve0=10**24, reserve1=10**24 * 101 // 100), 0)
    pipeline.handle_log(_sync_log(POOL_EXP, 103, reserve0=10**24, reserve1=10**24, tx_hash="0xclosing"), 0)

    assert pipeline.stats.governor_sim_outcomes_recorded == 0
    assert pipeline.stats.governor_sim_wins == 0
    assert pipeline.stats.governor_sim_losses == 0
