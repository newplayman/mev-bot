"""
tools/test_shadow_pipeline_live_reconcile.py -- R16-SHADOW-OHIO: zero-network
unit tests for tools/shadow/pipeline.py's in-process closing-watch
reconciliation (BlockLocalTimeTable, ClosingWatch registration/resolution,
WIN/LOSE/TIE/STILL_OPEN verdicts). Added after a live deployment found that
post-hoc reconciliation (re-querying eth_getLogs for history) does not work
against a free-tier Chainstack endpoint; this in-process approach reacts to
the live WS feed the pipeline already receives instead of re-asking for it.

Registers ClosingWatch objects directly via the pipeline's own
_register_closing_watch (rather than going through the full detect ->
quote_signal -> sizing path, which needs a real ABI-decodable eth_call
response and is already covered by tools/test_shadow_detect.py /
tools/test_shadow_sizing.py / tools/test_shadow_quote.py-equivalent
coverage) -- this file is specifically about what happens to an
ALREADY-REGISTERED watch as further real Sync logs drive
PoolStateStore.update_from_log through the pipeline's actual handle_log()
entrypoint, exercising the real _check_closing_watches_for_pool /
_judge_closing_verdict / _finalize_closing / finalize_all_remaining code.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

import pytest

from tools.shadow.pipeline import BlockLocalTimeTable, PipelineConfig, SignalPipeline
from tools.shadow.shadow_order import AtomicRotatingJsonlWriter, ShadowOrder


# ---------- BlockLocalTimeTable ----------

def test_block_local_time_table_first_observation_wins():
    t = BlockLocalTimeTable()
    t.record(100, 1000.0)
    t.record(100, 2000.0)  # must NOT overwrite
    assert t.estimate_submit_block(1000.0) == 100


def test_block_local_time_table_estimate_returns_first_block_at_or_after():
    t = BlockLocalTimeTable()
    t.record(100, 1000.0)
    t.record(101, 1000.1)
    t.record(102, 1000.2)
    assert t.estimate_submit_block(1000.05) == 101
    assert t.estimate_submit_block(1000.2) == 102


def test_block_local_time_table_returns_none_when_nothing_qualifies():
    t = BlockLocalTimeTable()
    t.record(100, 1000.0)
    assert t.estimate_submit_block(2000.0) is None  # nothing arrived that late yet


def test_block_local_time_table_prunes_old_entries():
    t = BlockLocalTimeTable(prune_keep_recent=10)
    for b in range(50):
        t.record(b, float(b))
    assert len(t) <= 20  # pruning triggers at 2x keep_recent; bounded, not unbounded


# ---------- SignalPipeline closing-watch mechanics ----------

POOL_CHEAP = "0xcheap00000000000000000000000000000000"
POOL_EXP = "0xexp0000000000000000000000000000000000"

WATCHLIST = {
    POOL_CHEAP: {"token0": "0x1", "token1": "0x2", "fee": 30, "is_v3": False, "is_v4": False, "usd_volume": 100000.0},
    POOL_EXP: {"token0": "0x1", "token1": "0x2", "fee": 30, "is_v3": False, "is_v4": False, "usd_volume": 100000.0},
}

V2_SYNC_TOPIC = "0x1c411e9a96e071241c2f21f7726b17ae89e3cab4c78be50e062b03a9fffbbad1"


def _sync_log(pool: str, block_number: int, reserve0: int, reserve1: int, log_index: int = 0, tx_hash: str = "0xtx",
              tx_index: int | None = None) -> dict:
    data = "0x" + reserve0.to_bytes(32, "big").hex() + reserve1.to_bytes(32, "big").hex()
    log = {
        "address": pool, "topics": [V2_SYNC_TOPIC], "data": data,
        "blockNumber": hex(block_number), "transactionHash": tx_hash, "logIndex": hex(log_index),
    }
    if tx_index is not None:
        log["transactionIndex"] = hex(tx_index)
    return log


class FakeHttpClient:
    """Only used for the tx-sender best-effort lookup in these tests -- no
    quote_signal/eth_call path is exercised (see module docstring)."""

    def __init__(self, tx_from_result=None, ok=True):
        self.calls = []
        self._tx_from_result = tx_from_result
        self._ok = ok
        self.request_count = 0

    def call_raw(self, method, params):
        self.request_count += 1
        self.calls.append((method, params))
        if method == "eth_getTransactionByHash":
            if not self._ok:
                return {"ok": False, "error": "boom"}
            return {"ok": True, "result": {"from": self._tx_from_result}}
        return {"ok": True, "result": None}


def _make_pipeline(tmp_path: Path, client=None, closing_horizon_blocks=600):
    writer = AtomicRotatingJsonlWriter(tmp_path / "orders.jsonl")
    closing_path = tmp_path / "orders.live_reconcile.jsonl"
    config = PipelineConfig(
        min_pool_usd_volume=1000.0, eth_price_usd=2000.0, base_fee_wei=1,
        cu_budget=None, run_mode="live", run_id="test", closing_horizon_blocks=closing_horizon_blocks,
    )
    # A fresh copy every time -- WATCHLIST is a shared module-level dict, and
    # at least one test (test_pair_not_watched_reason_code_when_pool_removed_
    # from_watchlist) mutates pipeline.watchlist directly; sharing the same
    # dict object across tests would otherwise leak that mutation into every
    # test that runs afterward in the same session.
    pipeline = SignalPipeline(watchlist=dict(WATCHLIST), client=client or FakeHttpClient(), writer=writer,
                               config=config, closing_out_path=closing_path)
    return pipeline, closing_path


def _read_closing_records(path: Path):
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def _seed_states(pipeline, block=100):
    """Drives real PoolStateStore updates for both pools via the pipeline's
    actual handle_log() entrypoint (V2 Sync logs), so self.store.states has
    both pools present -- exactly the precondition _check_closing_watches_for_pool
    needs. Deliberately at IDENTICAL prices (no signal), since detect/quote
    are out of scope here (see module docstring)."""
    pipeline.handle_log(_sync_log(POOL_CHEAP, block, reserve0=10**24, reserve1=10**24), 0)
    pipeline.handle_log(_sync_log(POOL_EXP, block, reserve0=10**24, reserve1=10**24), 0)


def _register_order(pipeline, target_block=100, hurdle_bps=60.0, submit_latency_ms=12.0,
                     quote_completed_at_utc=None) -> ShadowOrder:
    quote_completed_at_utc = quote_completed_at_utc if quote_completed_at_utc is not None else time.time()
    order = ShadowOrder(
        detected_at_utc=quote_completed_at_utc, detected_at_block=target_block,
        quote_completed_at_utc=quote_completed_at_utc,
        planned_submit_at_utc=quote_completed_at_utc + submit_latency_ms / 1000.0,
        submit_latency_ms_assumed=submit_latency_ms, target_block=target_block,
        pool_cheap=POOL_CHEAP, pool_expensive=POOL_EXP, hurdle_bps=hurdle_bps,
        est_net_profit_usd=5.0, run_id="test", run_mode="live",
    )
    key = (order.detected_at_utc, order.target_block, order.pool_cheap, order.pool_expensive, order.direction)
    pipeline._register_closing_watch(key, order)
    return order


def test_closing_watch_registered_and_resolved_win(tmp_path):
    pipeline, closing_path = _make_pipeline(tmp_path)
    _seed_states(pipeline, block=100)
    order = _register_order(pipeline, target_block=100, hurdle_bps=60.0)
    assert len(pipeline.closing_watches) == 1

    submit_at = order.planned_submit_at_utc
    pipeline.block_time_table.record(101, submit_at - 0.5)
    pipeline.block_time_table.record(102, submit_at + 0.5)  # our tx would land here

    # gap opens to 100bps (> hurdle 60bps) then a later log closes it back to 0bps at block 103
    pipeline.handle_log(_sync_log(POOL_EXP, 101, reserve0=10**24, reserve1=10**24 * 101 // 100), 0)
    pipeline.handle_log(_sync_log(POOL_EXP, 103, reserve0=10**24, reserve1=10**24, tx_hash="0xclosing"), 0)

    records = _read_closing_records(closing_path)
    assert len(records) == 1
    assert records[0]["verdict"] == "WIN"  # closing_block 103 > estimated_submit_block 102
    assert records[0]["closing_block_number"] == 103
    assert records[0]["closing_tx_hash"] == "0xclosing"
    assert len(pipeline.closing_watches) == 0


def test_verdict_lose_when_closing_before_estimated_submit_block(tmp_path):
    pipeline, closing_path = _make_pipeline(tmp_path)
    _seed_states(pipeline, block=100)
    order = _register_order(pipeline, target_block=100, hurdle_bps=60.0)

    submit_at = order.planned_submit_at_utc
    # our tx would only land at block 105 (first known block at/after submit time)
    pipeline.block_time_table.record(104, submit_at - 0.5)
    pipeline.block_time_table.record(105, submit_at + 0.5)

    pipeline.handle_log(_sync_log(POOL_EXP, 100, reserve0=10**24, reserve1=10**24 * 101 // 100), 0)
    # closing happens earlier, at block 101 -- someone else got there first
    pipeline.handle_log(_sync_log(POOL_EXP, 101, reserve0=10**24, reserve1=10**24), 0)

    records = _read_closing_records(closing_path)
    assert records[0]["verdict"] == "LOSE"
    assert records[0]["closing_block_number"] == 101


def test_verdict_tie_when_same_block(tmp_path):
    pipeline, closing_path = _make_pipeline(tmp_path)
    _seed_states(pipeline, block=100)
    order = _register_order(pipeline, target_block=100, hurdle_bps=60.0)

    submit_at = order.planned_submit_at_utc
    pipeline.block_time_table.record(100, submit_at - 1.0)
    pipeline.block_time_table.record(103, submit_at + 0.5)  # our estimated submit block

    pipeline.handle_log(_sync_log(POOL_EXP, 101, reserve0=10**24, reserve1=10**24 * 101 // 100), 0)
    pipeline.handle_log(_sync_log(POOL_EXP, 103, reserve0=10**24, reserve1=10**24), 0)

    records = _read_closing_records(closing_path)
    assert records[0]["verdict"] == "TIE"


def test_closing_transaction_index_populated_from_closing_log(tmp_path):
    """R20-FIX: closing_transaction_index was previously a hardcoded None at
    both _finalize_closing call sites (tools/shadow/pipeline.py), even
    though the closing log's own transactionIndex was available in-process
    the whole time on PoolState (never captured there either) -- see
    amm_state.PoolState.tx_index. 100% of the 2026-09-28 S1 run's 867
    closing records had this field null as a result. This test drives a
    real closing log carrying "transactionIndex" through the pipeline's
    actual handle_log() entrypoint and asserts it lands on the written
    closing record, never guessed at or defaulted to None when present."""
    pipeline, closing_path = _make_pipeline(tmp_path)
    _seed_states(pipeline, block=100)
    order = _register_order(pipeline, target_block=100, hurdle_bps=60.0)

    submit_at = order.planned_submit_at_utc
    pipeline.block_time_table.record(101, submit_at - 0.5)
    pipeline.block_time_table.record(102, submit_at + 0.5)

    pipeline.handle_log(_sync_log(POOL_EXP, 101, reserve0=10**24, reserve1=10**24 * 101 // 100), 0)
    pipeline.handle_log(
        _sync_log(POOL_EXP, 103, reserve0=10**24, reserve1=10**24, tx_hash="0xclosing", tx_index=7), 0,
    )

    records = _read_closing_records(closing_path)
    assert len(records) == 1
    assert records[0]["closing_tx_hash"] == "0xclosing"
    assert records[0]["closing_transaction_index"] == 7


def test_feed_head_alone_does_not_sweep_still_open_h4_fix(tmp_path):
    """R18-C1 (H4): _sweep_still_open must use the LOG clock (max block
    actually processed via handle_log), never the feed head -- the OLD
    behavior (sweeping on last_known_block, fed by on_new_head too) is
    exactly the H4 bug: a fast block-clock feed racing far ahead of actual
    log processing during a backlog would mass-timeout orders whose own
    closing log this process had not even read yet. Advancing ONLY the feed
    head (via on_new_head, with zero logs ever processed for this pair)
    must NOT sweep this watch, no matter how far past the horizon the feed
    head goes."""
    pipeline, closing_path = _make_pipeline(tmp_path, closing_horizon_blocks=5)
    _seed_states(pipeline, block=100)
    _register_order(pipeline, target_block=100, hurdle_bps=60.0)
    assert len(pipeline.closing_watches) == 1

    pipeline.on_new_head(200, 0)  # feed head advances far past target_block+horizon

    assert _read_closing_records(closing_path) == []
    assert len(pipeline.closing_watches) == 1  # still open -- log clock never moved


def test_still_open_when_no_closing_within_horizon(tmp_path):
    """The log clock (not the feed head) driving the horizon sweep: a log
    for a DIFFERENT, unrelated pool that nonetheless advances
    stats.last_block/log_clock past target_block+horizon is what correctly
    times this watch out."""
    pipeline, closing_path = _make_pipeline(tmp_path, closing_horizon_blocks=5)
    _seed_states(pipeline, block=100)
    _register_order(pipeline, target_block=100, hurdle_bps=60.0)
    assert len(pipeline.closing_watches) == 1

    # Advance the LOG clock (the max block actually processed via
    # handle_log) directly, past target_block(100) + horizon(5) -- WITHOUT
    # touching POOL_CHEAP/POOL_EXP's own state (already at parity from
    # _seed_states; touching either would trigger a real convergence check
    # via _check_closing_watches_for_pool, which is not what this test is
    # isolating).
    pipeline._note_block(200, 0)
    pipeline._sweep_still_open()  # handle_log always pairs these two calls; done explicitly here for isolation

    records = _read_closing_records(closing_path)
    assert len(records) == 1
    assert records[0]["verdict"] == "STILL_OPEN"
    assert records[0]["reason_code"] == "NO_CLOSE_WITHIN_HORIZON"
    assert "closing-horizon-blocks" in records[0]["reason"]
    assert len(pipeline.closing_watches) == 0


def test_finalize_all_remaining_marks_still_open_at_shutdown(tmp_path):
    pipeline, closing_path = _make_pipeline(tmp_path)
    _seed_states(pipeline, block=100)
    _register_order(pipeline, target_block=100, hurdle_bps=60.0)
    assert len(pipeline.closing_watches) == 1

    pipeline.finalize_all_remaining(reason="runner stopped")

    records = _read_closing_records(closing_path)
    assert len(records) == 1
    assert records[0]["verdict"] == "STILL_OPEN"
    assert records[0]["reason"] == "runner stopped"
    # Q1 review fix: this watch never converged at all (pending_anchor is
    # False -- it was never even locked), so it must be NO_CLOSE_WITHIN_
    # HORIZON, not PENDING_ANCHOR_AT_SHUTDOWN (that label is reserved for a
    # watch that DID converge but was still waiting on a block-time anchor).
    assert records[0]["reason_code"] == "NO_CLOSE_WITHIN_HORIZON"
    assert len(pipeline.closing_watches) == 0


def test_finalize_all_remaining_labels_converged_pending_anchor_watch_correctly(tmp_path):
    """The other half of the Q1 review fix: a watch that DID converge (gap
    closed) but was still pending_anchor (no block-time anchor yet) when
    shutdown hits IS correctly labeled PENDING_ANCHOR_AT_SHUTDOWN."""
    pipeline, closing_path = _make_pipeline(tmp_path)
    _seed_states(pipeline, block=100)
    _register_order(pipeline, target_block=100, hurdle_bps=60.0)

    # Converges at block 101 with NO block-time anchor recorded at all --
    # locks the watch as pending_anchor (see test_closing_deferred_when_no_
    # time_anchor_yet above).
    pipeline.handle_log(_sync_log(POOL_EXP, 101, reserve0=10**24, reserve1=10**24, tx_hash="0xclosing"), 0)
    watch = next(iter(pipeline.closing_watches.values()))
    assert watch.pending_anchor is True

    pipeline.finalize_all_remaining(reason="runner stopped")
    records = _read_closing_records(closing_path)
    assert len(records) == 1
    assert records[0]["reason_code"] == "PENDING_ANCHOR_AT_SHUTDOWN"


def test_closing_tx_sender_best_effort_lookup_ok(tmp_path):
    client = FakeHttpClient(tx_from_result="0xsender123")
    pipeline, closing_path = _make_pipeline(tmp_path, client=client)
    _seed_states(pipeline, block=100)
    order = _register_order(pipeline, target_block=100, hurdle_bps=60.0)
    pipeline.block_time_table.record(101, order.planned_submit_at_utc - 0.5)
    pipeline.block_time_table.record(102, order.planned_submit_at_utc + 0.5)

    pipeline.handle_log(_sync_log(POOL_EXP, 101, reserve0=10**24, reserve1=10**24 * 101 // 100), 0)
    pipeline.handle_log(_sync_log(POOL_EXP, 103, reserve0=10**24, reserve1=10**24, tx_hash="0xclosing"), 0)

    records = _read_closing_records(closing_path)
    assert records[0]["closing_tx_from"] == "0xsender123"
    assert records[0]["closing_tx_from_status"] == "OK"
    assert pipeline.stats.closing_tx_sender_lookups_ok == 1


def test_closing_tx_sender_lookup_failure_is_non_fatal_and_marked(tmp_path):
    client = FakeHttpClient(ok=False)
    pipeline, closing_path = _make_pipeline(tmp_path, client=client)
    _seed_states(pipeline, block=100)
    order = _register_order(pipeline, target_block=100, hurdle_bps=60.0)
    pipeline.block_time_table.record(101, order.planned_submit_at_utc - 0.5)
    pipeline.block_time_table.record(102, order.planned_submit_at_utc + 0.5)

    pipeline.handle_log(_sync_log(POOL_EXP, 101, reserve0=10**24, reserve1=10**24 * 101 // 100), 0)
    pipeline.handle_log(_sync_log(POOL_EXP, 103, reserve0=10**24, reserve1=10**24, tx_hash="0xclosing"), 0)

    records = _read_closing_records(closing_path)
    assert records[0]["closing_tx_from"] is None
    assert "LOOKUP_FAILED" in records[0]["closing_tx_from_status"]
    assert pipeline.stats.closing_tx_sender_lookups_failed == 1


def test_closing_deferred_when_no_time_anchor_yet(tmp_path):
    """If a closing log arrives before ANY block-time anchor at/after the
    order's own planned_submit_at_utc exists, the watch must stay open
    (deferred) rather than being finalized on a guessed block."""
    pipeline, closing_path = _make_pipeline(tmp_path)
    _seed_states(pipeline, block=100)
    _register_order(pipeline, target_block=100, hurdle_bps=60.0)

    # NOTE: no block_time_table entries recorded at all (besides the seed logs'
    # own block 100, which predates any plausible planned_submit_at_utc here).
    pipeline.handle_log(_sync_log(POOL_EXP, 101, reserve0=10**24, reserve1=10**24 * 101 // 100), 0)
    pipeline.handle_log(_sync_log(POOL_EXP, 102, reserve0=10**24, reserve1=10**24, tx_hash="0xclosing"), 0)

    # must still be pending -- not finalized on a guess
    assert len(pipeline.closing_watches) == 1
    assert _read_closing_records(closing_path) == []


# ---- R18-C1 (H1): the dispatch's own named regression --------------------
#
# "block 100 converged, our estimated submit block is 101 -> must be LOSE,
# never WIN". Before this fix, a closing event observed while NO block-time
# anchor yet existed to judge it (see test_closing_deferred_when_no_time_
# anchor_yet above) stayed OPEN and unlocked; a LATER, unrelated log for the
# same pool pair (also at/below the hurdle -- not a NEW closing, just
# another observation of the SAME still-converged state) would cause
# _check_closing_watches_for_pool to RECOMPUTE closing_block from current
# price state, silently overwriting it with that later log's own block
# number. If an anchor then made block 101 our estimated submit block, the
# (wrongly) later closing_block would read as WIN (closing after our tx)
# instead of the true LOSE (the real closing at block 100 happened BEFORE
# our block-101 submission).

def test_h1_regression_delayed_judgment_must_not_rewrite_closing_block_to_win(tmp_path):
    pipeline, closing_path = _make_pipeline(tmp_path)
    _seed_states(pipeline, block=100)  # POOL_CHEAP/POOL_EXP already at parity (gap=0) at block 100
    order = _register_order(pipeline, target_block=100, hurdle_bps=60.0, submit_latency_ms=12.0)

    # The REAL closing event: converges (stays at parity) at block 100,
    # observed before any block-time anchor at/after planned_submit_at_utc
    # exists -> LOCKED (closing_block=100) but deferred as PENDING_ANCHOR.
    pipeline.handle_log(
        _sync_log(POOL_EXP, 100, reserve0=10**24, reserve1=10**24, log_index=1, tx_hash="0xclosing100"), 0,
    )
    assert len(pipeline.closing_watches) == 1
    watch = next(iter(pipeline.closing_watches.values()))
    assert watch.pending_anchor is True
    assert watch.locked_closing_block == 100
    locked_tx_at_block_100 = watch.locked_closing_tx_hash
    assert locked_tx_at_block_100 is not None

    # A LATER, unrelated re-observation of the SAME already-converged pair
    # (e.g. a heartbeat/duplicate Sync at block 105, gap still 0) must NOT
    # move the lock -- this is exactly the H1 bug this fix closes.
    pipeline.handle_log(
        _sync_log(POOL_EXP, 105, reserve0=10**24, reserve1=10**24, log_index=0, tx_hash="0xlater105"), 0,
    )
    assert watch.locked_closing_block == 100  # UNCHANGED -- not rewritten to 105
    assert watch.locked_closing_tx_hash == locked_tx_at_block_100  # UNCHANGED -- not rewritten to "0xlater105"
    assert len(pipeline.closing_watches) == 1  # still pending -- no anchor yet

    # Now an anchor arrives: our tx would have landed at block 101.
    pipeline.block_time_table.record(101, order.planned_submit_at_utc + 0.001)
    pipeline._retry_pending_anchor_watches()

    records = _read_closing_records(closing_path)
    assert len(records) == 1
    assert records[0]["closing_block_number"] == 100  # the LOCKED value, not 105
    assert records[0]["estimated_submit_block"] == 101
    assert records[0]["verdict"] == "LOSE"  # closing_block(100) < estimated_submit_block(101)
    assert len(pipeline.closing_watches) == 0


# ---- R18-C1: lag_blocks_at_signal/at_quote coverage across 0/2/50/700 -----

def test_lag_blocks_recorded_on_shadow_order_at_various_magnitudes(tmp_path, monkeypatch):
    """R18-C1: every ShadowOrder records lag_blocks_at_signal/_at_quote =
    feed_head - signal.block_number (falling back to the log clock when no
    block-clock source is wired). Covers 0/2/50/700 blocks of lag.
    tools.shadow.pipeline.quote_signal is monkeypatched to a fast, always-ok
    stub -- this environment has no solc, and the real quote_signal() needs
    it just to build calldata regardless of what the RPC client returns
    (see tools/test_shadow_pipeline_localquote.py's own solc-dependent
    failure); this test is about lag accounting, not quoting mechanics."""
    import tools.shadow.pipeline as pipeline_mod
    from tools.shadow.quote import QuoteResult
    from tools.shadow.shadow_order import read_shadow_orders
    from tools.radar_full_scanner import USDG_ADDR, WETH_ADDR

    def fake_quote_signal(**kwargs):
        return QuoteResult(
            ok=True, reason="OK", size_quote_units=10**18, direction=0,
            leg1_out=10**18, leg2_out=10**18, gross_profit_quote_units=10**16,
            tok_quote=USDG_ADDR, tok_base=WETH_ADDR, tok_quote_decimals=6,
        )

    monkeypatch.setattr(pipeline_mod, "quote_signal", fake_quote_signal)

    pool_cheap, pool_exp = "0x" + "c1" * 20, "0x" + "e2" * 20
    watchlist = {
        pool_cheap: {"pool": pool_cheap, "token0": WETH_ADDR, "token1": USDG_ADDR, "fee": 30,
                     "is_v3": False, "is_v4": False, "usd_volume": 1_000_000.0},
        pool_exp: {"pool": pool_exp, "token0": WETH_ADDR, "token1": USDG_ADDR, "fee": 30,
                   "is_v3": False, "is_v4": False, "usd_volume": 1_000_000.0},
    }

    class UnusedClient:
        def call_raw(self, method, params):  # pragma: no cover -- quote_signal is stubbed above
            raise AssertionError("should never be reached -- quote_signal is monkeypatched")

    for lag in (0, 2, 50, 700):
        out_path = tmp_path / f"orders_lag{lag}.jsonl"
        writer = AtomicRotatingJsonlWriter(out_path)
        config = pipeline_mod.PipelineConfig(
            eth_price_usd=2700.0, base_fee_wei=1, run_mode="live", run_id="test", min_net_profit_usd=-1e18,
        )
        pipeline = pipeline_mod.SignalPipeline(watchlist=watchlist, client=UnusedClient(), writer=writer, config=config)
        target_block = 1000
        pipeline.on_new_head(target_block + lag, 0)  # feed_head set BEFORE the signal's own log
        pipeline.handle_log(
            _sync_log(pool_cheap, target_block, reserve0=10_000 * 10**18, reserve1=20_000_000 * 10**6, tx_hash="0xa"),
            0,
        )
        orders = pipeline.handle_log(
            _sync_log(pool_exp, target_block, reserve0=10_000 * 10**18, reserve1=21_000_000 * 10**6, tx_hash="0xb"),
            0,
        )
        writer.close()
        pipeline.close()

        if lag > config.max_quote_lag_blocks:
            assert pipeline.stats.signals_dropped_stale >= 1, f"lag={lag} should have been dropped as stale"
            assert pipeline.stats.quotes_attempted == 0
            assert orders == []
        else:
            assert pipeline.stats.signals_dropped_stale == 0
            assert pipeline.stats.quotes_attempted == 1
            assert len(orders) == 1
            written = read_shadow_orders(out_path)
            assert len(written) == 1
            assert written[0]["lag_blocks_at_signal"] == lag
            assert written[0]["lag_blocks_at_quote"] == lag


# ---- Q1 review fixes: same-block tie-break attribution + log-clock stall --

def test_same_block_tie_break_attributes_the_causal_pool(tmp_path):
    """Ported from the reviewer's adversarial scratch test
    (test_same_block_tie_break_attributes_wrong_pool), with the assertion
    flipped to the now-CORRECT value: on an exact same-block tie, the
    closing event must be attributed to whichever pool's log actually
    caused THIS convergence check to run (updated_pool), not always to
    pool_cheap via a blanket `>=` comparison."""
    pipeline, closing_path = _make_pipeline(tmp_path, closing_horizon_blocks=600)
    _seed_states(pipeline, block=100)
    order = _register_order(pipeline, target_block=100, hurdle_bps=60.0)
    submit_at = order.planned_submit_at_utc
    pipeline.block_time_table.record(101, submit_at - 0.5)
    pipeline.block_time_table.record(102, submit_at + 0.5)

    # open the gap
    pipeline.handle_log(_sync_log(POOL_EXP, 101, reserve0=10**24, reserve1=10**24 * 101 // 100), 0)

    # SAME block 103: pool_cheap's log (log_index=1, earlier) arrives first
    # and does NOT close the gap (pool_exp is still stale at its block-101
    # diverged price); pool_exp's log (log_index=5) arrives second, in the
    # SAME block, and IS what actually closes it.
    pipeline.handle_log(_sync_log(POOL_CHEAP, 103, reserve0=10**24, reserve1=10**24, log_index=1, tx_hash="0xcheap_noncausal"), 0)
    pipeline.handle_log(_sync_log(POOL_EXP, 103, reserve0=10**24, reserve1=10**24, log_index=5, tx_hash="0xexp_causal"), 0)

    records = _read_closing_records(closing_path)
    assert len(records) == 1
    rec = records[0]
    assert rec["closing_block_number"] == 103
    # FIXED: attributed to pool_exp's log (the causal one), not pool_cheap's.
    assert rec["closing_tx_hash"] == "0xexp_causal"
    assert rec["closing_log_index"] == 5


def test_log_clock_stall_falls_back_to_feed_head(tmp_path):
    """Ported from the reviewer's adversarial scratch test
    (test_log_clock_stall_prevents_horizon_sweep), with the assertion
    flipped to the now-CORRECT behavior: once no log has been processed for
    more than --log-stall-seconds AND the async quote queue is empty, the
    sweep falls back to feed_head so a watch on a genuinely quiet pool pair
    is not stuck open forever."""
    pipeline, closing_path = _make_pipeline(tmp_path, closing_horizon_blocks=5)
    _seed_states(pipeline, block=100)
    _register_order(pipeline, target_block=100, hurdle_bps=60.0)
    assert len(pipeline.closing_watches) == 1

    # Simulate log_stall_seconds having elapsed with NO log activity for any
    # watched pool (directly, rather than sleeping for real in a unit test).
    pipeline._last_log_activity_wall_utc = time.time() - 100.0
    pipeline.on_new_head(5000, 0)  # feed_head advances far past target_block(100)+horizon(5)

    records = _read_closing_records(closing_path)
    assert len(records) == 1
    assert records[0]["verdict"] == "STILL_OPEN"
    assert records[0]["reason_code"] == "NO_CLOSE_WITHIN_HORIZON"
    assert len(pipeline.closing_watches) == 0


def test_log_clock_stall_fallback_disabled_by_config(tmp_path):
    """--log-stall-seconds=None restores the pre-fix behavior exactly (log
    clock only, never falls back to feed_head)."""
    pipeline, closing_path = _make_pipeline(tmp_path, closing_horizon_blocks=5)
    pipeline.config.log_stall_seconds = None
    _seed_states(pipeline, block=100)
    _register_order(pipeline, target_block=100, hurdle_bps=60.0)

    pipeline._last_log_activity_wall_utc = time.time() - 100.0
    pipeline.on_new_head(5000, 0)

    assert _read_closing_records(closing_path) == []
    assert len(pipeline.closing_watches) == 1


def test_pair_not_watched_reason_code_when_pool_removed_from_watchlist(tmp_path):
    """Q1 review: exercises the PAIR_NOT_WATCHED branch directly (a watch
    whose pool is no longer on this run's watchlist by the time the horizon
    sweep gets to it -- fundamentally undecidable, distinct from a genuine
    NO_CLOSE_WITHIN_HORIZON timeout)."""
    pipeline, closing_path = _make_pipeline(tmp_path, closing_horizon_blocks=5)
    _seed_states(pipeline, block=100)
    _register_order(pipeline, target_block=100, hurdle_bps=60.0)
    assert len(pipeline.closing_watches) == 1

    del pipeline.watchlist[POOL_EXP]  # the pair is no longer watched

    pipeline._note_block(200, 0)
    pipeline._sweep_still_open()

    records = _read_closing_records(closing_path)
    assert len(records) == 1
    assert records[0]["verdict"] == "STILL_OPEN"
    assert records[0]["reason_code"] == "PAIR_NOT_WATCHED"
    assert pipeline.stats.still_open_pair_not_watched == 1
    assert len(pipeline.closing_watches) == 0


def test_log_clock_stall_fallback_suppressed_when_quote_queue_has_backlog(tmp_path):
    """The fallback must NOT fire while there is evidence of an async-quote
    backlog this pipeline could instead be behind on -- stubs
    _quote_queue_is_empty() directly to isolate this one guard condition."""
    pipeline, closing_path = _make_pipeline(tmp_path, closing_horizon_blocks=5)
    _seed_states(pipeline, block=100)
    _register_order(pipeline, target_block=100, hurdle_bps=60.0)

    pipeline._last_log_activity_wall_utc = time.time() - 100.0
    pipeline._quote_queue_is_empty = lambda: False  # simulate a non-empty backlog
    pipeline.on_new_head(5000, 0)

    assert _read_closing_records(closing_path) == []
    assert len(pipeline.closing_watches) == 1


# ---- Q1 RE-VERIFY fix: the stall fallback must not reintroduce H4 during a
# real Chainstack WS reconnect/backfill window, even though feed_head (from
# an INDEPENDENT --block-clock feed public seq_feed) keeps advancing --------

from tools.shadow.ws_feed import FeedHealth  # noqa: E402


def test_q1_reverify_fix3_stall_fallback_suppressed_during_unhealthy_feed(tmp_path):
    """Ported from the reviewer's re-verify reproducer
    (test_fix3_stall_fallback_reintroduces_h4_during_independent_feed_head_advance,
    /home/user/r18/review59/test_reverify_q1.py): simulates a 31s Chainstack
    WS stall (log_clock stuck) while an INDEPENDENT seq_feed block-clock
    keeps advancing normally to a head 700 blocks ahead -- entirely
    plausible during a real reconnect/backfill window, per
    --block-clock feed's whole design (see runner.py's own R17-SHADOW-
    FEEDCLOCK docstring). With a wired, UNHEALTHY FeedHealth, the sweep must
    NOT fall back to feed_head -- the watch must stay open."""
    pipeline, closing_path = _make_pipeline(tmp_path, closing_horizon_blocks=600)
    _seed_states(pipeline, block=100)
    _register_order(pipeline, target_block=100, hurdle_bps=60.0)
    assert len(pipeline.closing_watches) == 1

    pipeline.set_feed_health_check(lambda: FeedHealth(healthy=False, has_unresolved_data_gap=False))
    pipeline._last_log_activity_wall_utc = time.time() - 31.0  # Chainstack logs WS stalled for 31s
    pipeline.on_new_head(800, 0)  # independent seq_feed clock advances normally regardless

    assert _read_closing_records(closing_path) == [], (
        "the stall fallback must not trust feed_head as a 'no backlog' proxy "
        "while a wired FeedHealth reports the logs WS is not healthy -- this "
        "would reintroduce H4-style false-STILL_OPEN during a genuine "
        "Chainstack reconnect/backfill window"
    )
    assert len(pipeline.closing_watches) == 1


def test_q1_reverify_fix3_stall_fallback_still_works_when_feed_reports_healthy(tmp_path):
    """The other half: with a wired, HEALTHY FeedHealth, the fallback must
    still fire during a genuinely quiet period (the original Q1 fix's own
    scenario) -- confirms the health gate only SUPPRESSES the fallback when
    actually unhealthy, it does not disable the feature outright."""
    pipeline, closing_path = _make_pipeline(tmp_path, closing_horizon_blocks=5)
    _seed_states(pipeline, block=100)
    _register_order(pipeline, target_block=100, hurdle_bps=60.0)

    pipeline.set_feed_health_check(lambda: FeedHealth(healthy=True, has_unresolved_data_gap=False))
    pipeline._last_log_activity_wall_utc = time.time() - 100.0
    pipeline.on_new_head(5000, 0)

    records = _read_closing_records(closing_path)
    assert len(records) == 1
    assert records[0]["verdict"] == "STILL_OPEN"
    assert records[0]["reason_code"] == "NO_CLOSE_WITHIN_HORIZON"
    assert len(pipeline.closing_watches) == 0


def test_q1_reverify_unresolved_data_gap_labeled_distinctly(tmp_path):
    """A horizon timeout whose window overlaps a KNOWN, still-unresolved WS
    logs data gap (a failed reconnect-path getLogs backfill) is labeled
    DATA_GAP, not NO_CLOSE_WITHIN_HORIZON -- even once logs ingestion is
    reported healthy again (has_unresolved_data_gap can be True independent
    of `healthy` only transiently around the moment of recovery, but this
    test exercises the label directly via a stalled+healthy combination that
    still reports an unresolved gap)."""
    pipeline, closing_path = _make_pipeline(tmp_path, closing_horizon_blocks=5)
    _seed_states(pipeline, block=100)
    _register_order(pipeline, target_block=100, hurdle_bps=60.0)

    pipeline.set_feed_health_check(lambda: FeedHealth(healthy=True, has_unresolved_data_gap=True))
    pipeline._last_log_activity_wall_utc = time.time() - 100.0
    pipeline.on_new_head(5000, 0)

    records = _read_closing_records(closing_path)
    assert len(records) == 1
    assert records[0]["verdict"] == "STILL_OPEN"
    assert records[0]["reason_code"] == "DATA_GAP"
    assert pipeline.stats.still_open_data_gap == 1


def test_q1_reverify_health_check_exception_treated_as_unknown_not_fatal(tmp_path):
    """A crashing feed_health_check callable must never crash the pipeline
    -- treated as 'unknown' (no fallback gating either way, i.e. falls back
    to the log_stall_seconds+queue-empty-only behavior)."""
    pipeline, closing_path = _make_pipeline(tmp_path, closing_horizon_blocks=5)
    _seed_states(pipeline, block=100)
    _register_order(pipeline, target_block=100, hurdle_bps=60.0)

    def _boom():
        raise RuntimeError("simulated feed_health_check failure")

    pipeline.set_feed_health_check(_boom)
    pipeline._last_log_activity_wall_utc = time.time() - 100.0
    pipeline.on_new_head(5000, 0)  # must not raise

    records = _read_closing_records(closing_path)
    assert len(records) == 1
    assert records[0]["reason_code"] == "NO_CLOSE_WITHIN_HORIZON"


def test_default_log_stall_seconds_exceeds_ws_ping_watchdog_with_margin():
    """Dispatcher hardening (post Q1 re-verify): a SILENT WS death (socket
    dies without a clean close) is only detected once websockets' own
    ping/pong watchdog gives up -- up to PING_INTERVAL_SECONDS +
    PING_TIMEOUT_SECONDS after the last real traffic -- during which
    FeedHealth still reports healthy (on_ws_disconnected() has not fired
    yet). PipelineConfig.log_stall_seconds's default MUST stay strictly
    greater than that sum, with margin, or the sweep's log-clock-stall
    fallback could fire during a silent-death window FeedHealth hasn't
    caught up to yet."""
    from tools.shadow.pipeline import DEFAULT_LOG_STALL_SECONDS
    from tools.shadow.ws_feed import PING_INTERVAL_SECONDS, PING_TIMEOUT_SECONDS

    ping_watchdog_seconds = PING_INTERVAL_SECONDS + PING_TIMEOUT_SECONDS
    assert DEFAULT_LOG_STALL_SECONDS > ping_watchdog_seconds, (
        f"log_stall_seconds default ({DEFAULT_LOG_STALL_SECONDS}) must exceed the WS ping/pong "
        f"watchdog's own worst case ({ping_watchdog_seconds}s = PING_INTERVAL_SECONDS "
        f"({PING_INTERVAL_SECONDS}) + PING_TIMEOUT_SECONDS ({PING_TIMEOUT_SECONDS}))"
    )
    # A real margin, not just "greater than by any amount".
    assert DEFAULT_LOG_STALL_SECONDS >= 2 * ping_watchdog_seconds

    config = PipelineConfig(min_pool_usd_volume=1000.0, eth_price_usd=2000.0, base_fee_wei=1)
    assert config.log_stall_seconds == DEFAULT_LOG_STALL_SECONDS
