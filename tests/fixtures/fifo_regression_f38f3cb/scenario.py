"""R20-QSCHED fifo regression scenario.

Deterministic, zero-network scenario run through SignalPipeline. It imports
only names that exist BOTH at the baseline commit f38f3cb and after
R20-QSCHED, so the same file generates snapshot.json from a `git archive` of
f38f3cb (see gen_snapshot.sh) and is re-run against the new code by
tools/test_shadow_quote_scheduler.py, which must reproduce snapshot.json
exactly (only quote_queue_wait_ms / quote_scheduler / coalesced_count may
appear as NEW order fields).

Wall-clock-derived data is normalized away (every *_utc key, plus the arbplan
calldata that embeds the planned-submit deadline). In the async scenario the
two lag_*_at_quote fields are also dropped: they are read on a worker thread
at dequeue time and legitimately race with the caller feeding blocks.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List

import tools.shadow.pipeline as pm
from tools.radar_full_scanner import USDG_ADDR, WETH_ADDR
from tools.shadow.pipeline import PipelineConfig, SignalPipeline
from tools.shadow.quote import QuoteResult
from tools.shadow.shadow_order import AtomicRotatingJsonlWriter, read_shadow_orders

POOL_CHEAP = "0x" + "c1" * 20
POOL_EXP = "0x" + "e2" * 20
SYNC_TOPIC = "0x1c411e9a96e071241c2f21f7726b17ae89e3cab4c78be50e062b03a9fffbbad1"
WATCHLIST = {
    p: {"pool": p, "token0": WETH_ADDR, "token1": USDG_ADDR, "fee": 30, "is_v3": False, "is_v4": False,
        "usd_volume": 1_000_000.0}
    for p in (POOL_CHEAP, POOL_EXP)
}
COUNTERS_SYNC = (
    "signals_detected", "signals_dropped_stale", "signals_dropped_queue_full", "quotes_attempted", "quotes_ok",
    "quotes_failed", "shadow_orders_written", "cu_used", "signals_dropped_stale_by_type",
    "signals_dropped_queue_full_by_type", "orders_written_by_type", "signals_detected_by_type",
    "lag_clamped_negative", "lag_feed_stalled",
)
COUNTERS_ASYNC = tuple(c for c in COUNTERS_SYNC if not c.startswith("lag_"))
_DROP_KEYS = {"arb_executor_v1_calldata", "arb_plan"}
_ASYNC_RACY = {"lag_blocks_at_quote", "lag_at_quote_raw"}


def _log(pool: str, block: int, r0: int, r1: int, tx: str) -> dict:
    data = "0x" + r0.to_bytes(32, "big").hex() + r1.to_bytes(32, "big").hex()
    return {"address": pool, "topics": [SYNC_TOPIC], "data": data, "blockNumber": hex(block),
            "transactionHash": tx, "logIndex": "0x0", "blockHash": "0x" + "ab" * 32}


def _quote(**kw) -> QuoteResult:
    return QuoteResult(
        ok=True, reason="OK", size_quote_units=10**18, direction=0, leg1_out=10**18, leg2_out=10**18,
        gross_profit_quote_units=10**16, tok_quote=USDG_ADDR, tok_base=WETH_ADDR, tok_quote_decimals=6,
    )


class _NoClient:
    def call_raw(self, *a, **k):  # pragma: no cover
        raise AssertionError("no network in this scenario")


def _norm(obj: Any, extra_drop=frozenset()) -> Any:
    if isinstance(obj, dict):
        return {k: _norm(v, extra_drop) for k, v in obj.items()
                if not (k.endswith("_utc") or k in _DROP_KEYS or k in extra_drop)}
    if isinstance(obj, list):
        return [_norm(v, extra_drop) for v in obj]
    return obj


def _fire(p: SignalPipeline, block: int, i: int) -> None:
    p.handle_log(_log(POOL_CHEAP, block, 10_000 * 10**18, 20_000_000 * 10**6, "0xa"), 0)
    p.handle_log(_log(POOL_EXP, block, 10_000 * 10**18, (21_000_000 + 300_000 * i) * 10**6, "0xb"), 0)


def run(out_dir: Path) -> Dict[str, Any]:
    """Returns {"sync": {...}, "async_fifo": {...}}; each has normalized
    orders, counters and (sync only) the dropped-stale signals.jsonl records."""
    orig = pm.quote_signal
    pm.quote_signal = _quote
    try:
        result: Dict[str, Any] = {}

        # --- synchronous (default) path, incl. a stale drop ---
        d = Path(out_dir) / "sync"
        d.mkdir(parents=True, exist_ok=True)
        w = AtomicRotatingJsonlWriter(d / "o.jsonl")
        cfg = PipelineConfig(eth_price_usd=2700.0, base_fee_wei=1, run_mode="live", run_id="t",
                             min_net_profit_usd=-1e18, max_quote_lag_blocks=3,
                             signals_jsonl_path=d / "dropped_signals.jsonl")
        p = SignalPipeline(watchlist=WATCHLIST, client=_NoClient(), writer=w, config=cfg)
        for i, b in enumerate((1000, 1001, 1002, 1010)):
            p.on_new_head(b, 0)
            _fire(p, b, i)
        p.on_new_head(2000, 0)
        _fire(p, 1011, 5)  # head far ahead -> stale at the quote gate
        w.close()
        stats = p.stats_summary()["stats"]
        p.close()
        result["sync"] = {
            "orders": [_norm(o) for o in read_shadow_orders(d / "o.jsonl")],
            "counters": {k: stats[k] for k in COUNTERS_SYNC},
            "dropped_signals": [_norm(json.loads(x)) for x in
                                (d / "dropped_signals.jsonl").read_text(encoding="utf-8").splitlines()],
        }

        # --- async fifo path: 1 worker, FIFO drain order is deterministic ---
        d = Path(out_dir) / "async"
        d.mkdir(parents=True, exist_ok=True)
        w = AtomicRotatingJsonlWriter(d / "o.jsonl")
        cfg = PipelineConfig(eth_price_usd=2700.0, base_fee_wei=1, run_mode="live", run_id="t",
                             min_net_profit_usd=-1e18, async_quoting=True, quote_worker_threads=1,
                             quote_queue_maxsize=64, max_quote_lag_blocks=1000)
        p = SignalPipeline(watchlist=WATCHLIST, client=_NoClient(), writer=w, config=cfg)
        for i, b in enumerate((1000, 1001, 1002, 1003)):
            _fire(p, b, i)
        p.shutdown_quote_workers()
        w.close()
        stats = p.stats_summary()["stats"]
        p.close()
        result["async_fifo"] = {
            "orders": [_norm(o, _ASYNC_RACY) for o in read_shadow_orders(d / "o.jsonl")],
            "counters": {k: stats[k] for k in COUNTERS_ASYNC},
        }
        return result
    finally:
        pm.quote_signal = orig
