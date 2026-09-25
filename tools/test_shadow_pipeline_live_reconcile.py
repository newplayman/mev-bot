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


def _sync_log(pool: str, block_number: int, reserve0: int, reserve1: int, log_index: int = 0, tx_hash: str = "0xtx") -> dict:
    data = "0x" + reserve0.to_bytes(32, "big").hex() + reserve1.to_bytes(32, "big").hex()
    return {
        "address": pool, "topics": [V2_SYNC_TOPIC], "data": data,
        "blockNumber": hex(block_number), "transactionHash": tx_hash, "logIndex": hex(log_index),
    }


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
    pipeline = SignalPipeline(watchlist=WATCHLIST, client=client or FakeHttpClient(), writer=writer,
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


def test_still_open_when_no_closing_within_horizon(tmp_path):
    pipeline, closing_path = _make_pipeline(tmp_path, closing_horizon_blocks=5)
    _seed_states(pipeline, block=100)
    _register_order(pipeline, target_block=100, hurdle_bps=60.0)
    assert len(pipeline.closing_watches) == 1

    # advance the known block far past target_block(100) + horizon(5) with NO
    # closing log for this pair (on_new_head advances last_known_block exactly
    # like a dense newHeads feed would, independent of any watched-pool log)
    pipeline.on_new_head(200, 0)

    records = _read_closing_records(closing_path)
    assert len(records) == 1
    assert records[0]["verdict"] == "STILL_OPEN"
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
    assert len(pipeline.closing_watches) == 0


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
