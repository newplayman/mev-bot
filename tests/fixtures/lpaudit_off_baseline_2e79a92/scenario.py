"""R20-LPAUDIT off-mode regression scenario.

Deterministic, zero-network. Imports only names that exist BOTH at the
baseline commit 2e79a92 (before R20-LPAUDIT) and after it, so the same file
generates snapshot.json from `git archive 2e79a92` (gen_snapshot.sh) and is
re-run against the new code by tools/test_local_prescreen_audit.py, which must
reproduce it exactly with --local-prescreen off (default): every order, EVERY
stats counter (the whole PipelineStats), the number/arguments of quote_signal
calls, the number of raw RPC calls on the client, and the subscription topic
lists for --quote-mode rpc / local.

Wall-clock-derived data is normalized away (keys ending _utc, arbplan calldata
embedding the planned-submit deadline, worker-thread-raced lag_*_at_quote in
the async scenario).
"""
from __future__ import annotations

import json
import threading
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
_DROP_KEYS = {"arb_executor_v1_calldata", "arb_plan"}
_ASYNC_RACY = {"lag_blocks_at_quote", "lag_at_quote_raw", "quote_queue_depth_samples", "quote_queue_wait_ms"}


def _log(pool: str, block: int, r0: int, r1: int, tx: str) -> dict:
    data = "0x" + r0.to_bytes(32, "big").hex() + r1.to_bytes(32, "big").hex()
    return {"address": pool, "topics": [SYNC_TOPIC], "data": data, "blockNumber": hex(block),
            "transactionHash": tx, "logIndex": "0x0", "blockHash": "0x" + "ab" * 32}


class _Client:
    """Counts every raw RPC call (the scenario must issue none: quote_signal is stubbed)."""
    def __init__(self) -> None:
        self.calls: List[Any] = []

    def call_raw(self, method, params):  # pragma: no cover
        self.calls.append(method)
        return {"ok": False, "error": "no network in this scenario"}


def _norm(obj: Any, extra_drop=frozenset()) -> Any:
    if isinstance(obj, dict):
        # *_by_hour counters are keyed by the wall-clock UTC hour: keep only the (sorted) values.
        return {k: (sorted(v.values()) if k.endswith("_by_hour") and isinstance(v, dict) else _norm(v, extra_drop))
                for k, v in obj.items()
                if not (k.endswith("_utc") or k in _DROP_KEYS or k in extra_drop)}
    if isinstance(obj, list):
        return [_norm(v, extra_drop) for v in obj]
    return obj


def _fire(p: SignalPipeline, block: int, i: int) -> None:
    p.handle_log(_log(POOL_CHEAP, block, 10_000 * 10**18, 20_000_000 * 10**6, "0xa"), 0)
    p.handle_log(_log(POOL_EXP, block, 10_000 * 10**18, (21_000_000 + 300_000 * i) * 10**6, "0xb"), 0)


def _one(d: Path, cfg_kwargs: Dict[str, Any], blocks, drop_extra, stale_tail: bool, extra_cfg=None) -> Dict[str, Any]:
    calls: List[Any] = []

    def _quote(**kw) -> QuoteResult:
        calls.append([kw["signal"].pool_cheap[-4:], kw["signal"].pool_expensive[-4:], kw["signal"].block_number])
        return QuoteResult(
            ok=True, reason="OK", size_quote_units=10**18, direction=0, leg1_out=10**18, leg2_out=10**18,
            gross_profit_quote_units=10**16, tok_quote=USDG_ADDR, tok_base=WETH_ADDR, tok_quote_decimals=6,
        )

    orig = pm.quote_signal
    pm.quote_signal = _quote
    threads_before = {t.name for t in threading.enumerate()}
    try:
        d.mkdir(parents=True, exist_ok=True)
        w = AtomicRotatingJsonlWriter(d / "o.jsonl")
        client = _Client()
        cfg = PipelineConfig(eth_price_usd=2700.0, base_fee_wei=1, run_mode="live", run_id="t",
                             min_net_profit_usd=-1e18, signals_jsonl_path=d / "dropped_signals.jsonl",
                             **cfg_kwargs, **(extra_cfg or {}))
        p = SignalPipeline(watchlist=WATCHLIST, client=client, writer=w, config=cfg)
        for i, b in enumerate(blocks):
            if not cfg_kwargs.get("async_quoting"):
                p.on_new_head(b, 0)
            _fire(p, b, i)
        if stale_tail:
            p.on_new_head(2000, 0)
            _fire(p, 1011, 5)
        if cfg_kwargs.get("async_quoting"):
            p.shutdown_quote_workers()
        w.close()
        stats = p.stats_summary()
        stats_only = _norm(stats["stats"], drop_extra)
        summary_keys = sorted(k for k in stats if k != "stats")
        new_threads = sorted({t.name for t in threading.enumerate()} - threads_before)
        has_store = p.local_state_store is not None
        p.close()
        dropped = []
        dp = d / "dropped_signals.jsonl"
        if dp.exists():
            dropped = [_norm(json.loads(x)) for x in dp.read_text(encoding="utf-8").splitlines()]
        return {
            "orders": [_norm(o, drop_extra) for o in read_shadow_orders(d / "o.jsonl")],
            "stats": stats_only, "summary_keys": summary_keys,
            "quote_signal_calls": sorted(calls) if cfg_kwargs.get("async_quoting") else calls,
            "raw_rpc_calls": len(client.calls),
            "has_local_state_store": has_store,
            "extra_thread_names": [n for n in new_threads if "bootstrap" in n or "audit" in n],
            "dropped_signals": dropped,
        }
    finally:
        pm.quote_signal = orig


def run(out_dir: Path, extra_cfg=None) -> Dict[str, Any]:
    out_dir = Path(out_dir)
    result: Dict[str, Any] = {}
    result["sync"] = _one(out_dir / "sync", dict(max_quote_lag_blocks=3), (1000, 1001, 1002, 1010), frozenset(), True, extra_cfg)
    result["async_fifo"] = _one(
        out_dir / "async", dict(async_quoting=True, quote_worker_threads=1, quote_queue_maxsize=64,
                                max_quote_lag_blocks=1000),
        (1000, 1001, 1002, 1003), _ASYNC_RACY, False, extra_cfg)
    from tools.shadow.runner import (  # noqa: E402
        LOCALQUOTE_EXTRA_TOPICS_V2V3, LOCALQUOTE_EXTRA_TOPICS_V4, SUBSCRIBE_TOPICS_V2V3, SUBSCRIBE_TOPICS_V4,
    )
    # Baseline runner: topics = SUBSCRIBE + (EXTRA if quote_mode != "rpc" else []).
    result["subscription_topics"] = {
        "rpc": {"v2v3": list(SUBSCRIBE_TOPICS_V2V3), "v4": list(SUBSCRIBE_TOPICS_V4), "extra": 0},
        "local": {"v2v3": list(SUBSCRIBE_TOPICS_V2V3) + list(LOCALQUOTE_EXTRA_TOPICS_V2V3),
                  "v4": list(SUBSCRIBE_TOPICS_V4) + list(LOCALQUOTE_EXTRA_TOPICS_V4),
                  "extra": len(LOCALQUOTE_EXTRA_TOPICS_V2V3) + len(LOCALQUOTE_EXTRA_TOPICS_V4)},
    }
    return result
