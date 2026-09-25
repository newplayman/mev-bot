#!/usr/bin/env python3
"""
tools/shadow/rolling_reconcile.py -- R16-SHADOW-OHIO: CONTINUOUS reconciler,
built to replace a one-shot post-hoc reconcile.py driver after empirical
testing (2026-09-25, against this deployment's live Chainstack endpoint)
found eth_getLogs only serves block ranges within roughly the last ~100-140
blocks of the current chain head (~10-14s of wall time on RH chain's ~0.1s
block time) -- a query for a range further behind head than that returns
HTTP 403 regardless of the range's own width (confirmed: a 10-block range at
head-150 fails the same way a 100-block range at head-4195 does; the SAME
range near head succeeds). A true post-hoc reconcile run after the full 2h
window closes would therefore find EVERY order's target_block already aged
out and misreport 100% UNRESOLVED -- not a real capture-rate measurement,
just an artifact of when the query ran. This script instead polls forward
from each pool-pair's earliest still-open order, always querying at or near
the current head, so no order's target_block is ever more than one sweep
interval behind head when its range is queried.

Never signs, never broadcasts -- read-only eth_getLogs/eth_blockNumber only,
via the same tools/shadow/provider.py Chainstack HTTP client every other
piece of this run uses.

Zero pre-baked conclusion strings -- every WIN/LOSE/TIE/UNRESOLVED verdict is
tools.shadow.reconcile.judge_order's own output; every summary field is
computed by tools.shadow.reconcile.summarize at print/write time.
"""
from __future__ import annotations

import argparse
import json
import os
import signal
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.shadow.amm_state import (  # noqa: E402
    PoolStateStore,
    V2_SWAP_TOPIC,
    V2_SYNC_TOPIC,
    V3_SWAP_TOPICS,
    V4_SWAP_TOPIC,
)
from tools.shadow.pool_watchlist import build_watchlist, V4_POOL_MANAGER_ADDRESS  # noqa: E402
from tools.shadow.provider import JsonRpcHttpClient, load_provider_config  # noqa: E402
from tools.shadow.reconcile import find_closing_event, judge_order, summarize, Verdict  # noqa: E402
from tools.shadow.shadow_order import read_shadow_orders  # noqa: E402

RECONCILE_TOPICS = [V2_SYNC_TOPIC, V2_SWAP_TOPIC, *V3_SWAP_TOPICS, V4_SWAP_TOPIC]

# See module docstring: empirically observed ceiling was between 100 (ok) and
# 150 (403) blocks behind head. SAFE_LOOKBACK_BLOCKS is used as this script's
# own conservative "still queryable" cutoff -- comfortably under the observed
# 100-block success point, since the sweep interval itself also eats into the
# margin between when a block is queried and when it's still "recent enough".
SAFE_LOOKBACK_BLOCKS = 80
MAX_GETLOGS_BLOCK_RANGE = 100
GETLOGS_DELAY_SECONDS = 0.25
OBSERVATION_HORIZON_BLOCKS_DEFAULT = 2000  # ~200s of RH chain time before giving up on an order that never closes


def _hex_to_int(x: Any) -> Optional[int]:
    if x is None:
        return None
    if isinstance(x, int):
        return x
    try:
        return int(x, 16) if isinstance(x, str) and x.startswith("0x") else int(x)
    except (TypeError, ValueError):
        return None


def _order_key(order: Dict[str, Any]) -> Tuple:
    return (order.get("detected_at_utc"), order.get("target_block"), order.get("pool_cheap"),
            order.get("pool_expensive"), order.get("direction"))


class BlockTimeEstimatorFromAnchors:
    def __init__(self) -> None:
        self._anchors: List[Tuple[int, int]] = []

    def add(self, block_number: int, unix_ts: int) -> None:
        self._anchors.append((block_number, unix_ts))

    def __call__(self, unix_ts: float) -> Optional[int]:
        if len(self._anchors) < 2:
            return None
        anchors = sorted(set(self._anchors), key=lambda a: a[0])
        t_lo, t_hi = anchors[0][1], anchors[-1][1]
        if unix_ts < t_lo or unix_ts > t_hi:
            return None
        for i in range(len(anchors) - 1):
            b0, t0 = anchors[i]
            b1, t1 = anchors[i + 1]
            if t0 <= unix_ts <= t1:
                if t1 == t0:
                    return b0
                frac = (unix_ts - t0) / (t1 - t0)
                return int(round(b0 + frac * (b1 - b0)))
        return None


class PairTracker:
    """Per (pool_a, pool_b) running state: how far we've fetched, the pool
    price-event history collected so far, and a shared block-time estimator."""

    def __init__(self, pool_a: str, pool_b: str, pool_meta: Dict[str, Dict[str, Any]]) -> None:
        self.pool_a = pool_a
        self.pool_b = pool_b
        self.store = PoolStateStore({k: pool_meta[k] for k in (pool_a, pool_b) if k in pool_meta})
        self.estimator = BlockTimeEstimatorFromAnchors()
        self.price_events: List[Tuple[int, Optional[int], Optional[str], str, float]] = []
        self.last_fetched_to_block: Optional[int] = None
        # The actual from_block used on this pair's FIRST advance() call, i.e.
        # the earliest block this pair's history can possibly cover. Set once,
        # never moved. Used to detect "order.target_block predates any data we
        # were ever able to fetch for this pair" (DATA_GAP_AT_TRACKING_START)
        # as a distinct, explicit root cause from "we had the data and found
        # nothing" or "found a closing event but couldn't place our submit time".
        self.earliest_data_fetched_from: Optional[int] = None
        self.first_seen_head: Optional[int] = None

        addrs = []
        needs_v4 = False
        for key in (pool_a, pool_b):
            meta = pool_meta.get(key)
            if meta and meta.get("is_v4"):
                needs_v4 = True
            else:
                addrs.append(key)
        if needs_v4:
            addrs.append(V4_POOL_MANAGER_ADDRESS)
        self.addrs = addrs

    def advance(self, client: JsonRpcHttpClient, from_block: int, to_block: int, call_log: List[Dict[str, Any]], head: int) -> None:
        """Fetch [from_block, to_block] (chunked) and append to this pair's history."""
        if self.earliest_data_fetched_from is None:
            self.earliest_data_fetched_from = from_block
            self.first_seen_head = head
        chunk_start = from_block
        while chunk_start <= to_block:
            chunk_end = min(chunk_start + MAX_GETLOGS_BLOCK_RANGE - 1, to_block)
            params = [{
                "fromBlock": hex(chunk_start), "toBlock": hex(chunk_end),
                "address": self.addrs, "topics": [RECONCILE_TOPICS],
            }]
            res = client.call_raw("eth_getLogs", params)
            call_stats = {"ok": res.get("ok"), "from_block": chunk_start, "to_block": chunk_end, "pair": (self.pool_a, self.pool_b)}
            if not res.get("ok"):
                call_stats["error"] = res.get("error")
                call_log.append(call_stats)
                chunk_start = chunk_end + 1
                time.sleep(GETLOGS_DELAY_SECONDS)
                continue
            logs = res.get("result") or []
            call_stats["log_count"] = len(logs)
            call_log.append(call_stats)
            for log in logs:
                state = self.store.update_from_log(log, received_monotonic_ns=time.monotonic_ns())
                bn = _hex_to_int(log.get("blockNumber"))
                ts = _hex_to_int(log.get("blockTimestamp"))
                if bn is not None and ts is not None:
                    self.estimator.add(bn, ts)
                if state is None:
                    continue
                self.price_events.append((state.block_number, state.log_index, state.tx_hash, state.pool, state.price))
            chunk_start = chunk_end + 1
            if chunk_start <= to_block:
                time.sleep(GETLOGS_DELAY_SECONDS)
        self.price_events.sort(key=lambda e: (e[0], e[1] if e[1] is not None else -1))
        self.last_fetched_to_block = to_block


def classify_root_cause(order: Dict[str, Any], tr: Optional["PairTracker"], head: int) -> str:
    """
    Explicit diagnostic classification for WHY an order ended up UNRESOLVED
    (or, defensively, even for a judged verdict) -- distinct from
    reconcile.judge_order's own `reason` string, which only describes the
    immediate judging step, not whether the underlying data was even
    complete. Computed independently so this never touches
    tools/shadow/reconcile.py's judged output. Pulled out to module level
    (rather than nested in main()) specifically so it's unit-testable --
    see tools/test_shadow_rolling_reconcile.py.

    R16-SHADOW-OHIO review (2026-09-25) found the rolling reconciler was
    reporting UNRESOLVED without ever surfacing this distinction: 12/12
    orders detected before the reconciler itself started tracking were
    UNRESOLVED because their target_block was already outside Chainstack's
    ~100-140-block eth_getLogs lookback window by the time their pool-pair
    was first fetched -- not because a real closing event was searched for
    and not found. This function makes that classification explicit and
    machine-checkable.
    """
    if tr is None or tr.earliest_data_fetched_from is None:
        return "NO_DATA_FETCHED: this pair was never advance()'d before this order was finalized"
    gap = order["target_block"] - tr.earliest_data_fetched_from
    if gap < 0:
        lag_blocks = tr.first_seen_head - order["target_block"] if tr.first_seen_head is not None else None
        return (
            f"DATA_GAP_AT_TRACKING_START: order.target_block={order['target_block']} was already "
            f"{lag_blocks} blocks behind chain head ({tr.first_seen_head}) when this pool-pair was FIRST "
            f"tracked (earliest fetchable data starts at block {tr.earliest_data_fetched_from}); Chainstack's "
            f"free-tier eth_getLogs only serves data within ~100-140 blocks of head (empirically confirmed "
            f"2026-09-25), so the true historical window this order needed was never queryable -- any "
            f"WIN/LOSE/TIE/UNRESOLVED verdict below reflects LATER, likely-unrelated price data for this "
            f"pair, not this order's own mispricing closing (or failing to close)."
        )
    return "DATA_COMPLETE: this order's target_block was within the pair's fetched data from the start"


def main() -> None:
    p = argparse.ArgumentParser(description="R16-SHADOW-OHIO rolling (in-window) reconciler -- read-only, never signs/broadcasts")
    p.add_argument("--shadow-orders", type=Path, required=True)
    p.add_argument("--registry-file", type=Path, required=True)
    p.add_argument("--liquidity-state-file", type=Path, required=True)
    p.add_argument("--min-pool-usd-volume", type=float, default=1000.0)
    p.add_argument("--sweep-interval-seconds", type=float, default=6.0)
    p.add_argument("--observation-horizon-blocks", type=int, default=OBSERVATION_HORIZON_BLOCKS_DEFAULT)
    p.add_argument("--stop-after-seconds", type=float, required=True,
                    help="Total wall-clock seconds this reconciler should keep sweeping (should cover the live "
                         "runner's own --max-runtime-seconds plus a grace period for the last orders to resolve "
                         "or age out).")
    p.add_argument("--out", type=Path, required=True, help="Incremental summary JSON, rewritten after every sweep")
    p.add_argument("--runner-start-epoch", type=float, required=True,
                    help="Unix epoch seconds when the LIVE SHADOW RUNNER (tools/shadow/runner.py) itself started. "
                         "actual_run_hours is computed as (now - this) / 3600 on every sweep, so it always reflects "
                         "the runner's real elapsed wall time -- NOT this reconciler's own --stop-after-seconds "
                         "budget (which includes a grace period past the runner's own planned stop, and was being "
                         "misreported as actual_run_hours before this flag existed -- see R16-SHADOW-OHIO review).")
    args = p.parse_args()

    watchlist, _ = build_watchlist(args.registry_file, args.liquidity_state_file, args.min_pool_usd_volume)
    provider_config = load_provider_config()
    client = JsonRpcHttpClient(provider_config)

    trackers: Dict[Tuple[str, str], PairTracker] = {}
    finalized: Dict[Tuple, Any] = {}  # order_key -> ReconciledOrder
    root_causes: Dict[Tuple, str] = {}  # order_key -> diagnostic string, set alongside finalized[key]
    pending_orders: Dict[Tuple, Dict[str, Any]] = {}  # order_key -> order dict
    seen_keys: set = set()
    call_log: List[Dict[str, Any]] = []

    start_wall = time.time()
    sweep_n = 0
    stop = False

    def _write_summary() -> None:
        actual_run_hours = (time.time() - args.runner_start_epoch) / 3600.0
        reconciled_list = list(finalized.values())
        summary = summarize(reconciled_list, actual_run_hours=actual_run_hours)
        data_gap_count = sum(1 for rc in root_causes.values() if rc.startswith("DATA_GAP_AT_TRACKING_START"))
        no_data_count = sum(1 for rc in root_causes.values() if rc.startswith("NO_DATA_FETCHED"))
        data_complete_count = sum(1 for rc in root_causes.values() if rc.startswith("DATA_COMPLETE"))
        out = {
            "generated_at_utc": time.time(),
            "sweep_n": sweep_n,
            "elapsed_wall_seconds": time.time() - start_wall,
            "total_orders_seen": len(seen_keys),
            "finalized_count": len(finalized),
            "pending_count": len(pending_orders),
            "win_count": summary.win_count, "lose_count": summary.lose_count,
            "tie_count": summary.tie_count, "unresolved_count": summary.unresolved_count,
            "judged_count": summary.judged_count, "capture_rate": summary.capture_rate,
            "capturable_net_profit_usd": summary.capturable_net_profit_usd,
            "actual_run_hours": summary.actual_run_hours,
            "actual_run_hours_basis": "time.time() - runner_start_epoch (the LIVE RUNNER's real elapsed wall time, "
                                       "not this reconciler's own --stop-after-seconds budget)",
            "capturable_net_profit_usd_per_day": summary.capturable_net_profit_usd_per_day,
            "degenerate": summary.degenerate, "degenerate_reasons": summary.degenerate_reasons,
            "root_cause_breakdown": {
                "DATA_GAP_AT_TRACKING_START (target_block predates any data this pair could ever fetch)": data_gap_count,
                "NO_DATA_FETCHED (finalized before any advance() call reached this pair)": no_data_count,
                "DATA_COMPLETE (order's target_block was covered by data from the start)": data_complete_count,
            },
            "reconcile_chainstack_requests_used": client.request_count,
            "distinct_pool_pairs": len(trackers),
            "orders": [
                {
                    "run_id": rec.order.get("run_id"), "target_block": rec.order.get("target_block"),
                    "pool_cheap": rec.order.get("pool_cheap"), "pool_expensive": rec.order.get("pool_expensive"),
                    "est_net_profit_usd": rec.order.get("est_net_profit_usd"),
                    "verdict": rec.verdict.value, "reason": rec.reason,
                    "root_cause": root_causes.get(key, "root_cause not recorded"),
                    "closing_block": rec.closing_event.block_number if rec.closing_event else None,
                    "closing_tx_hash": rec.closing_event.tx_hash if rec.closing_event else None,
                }
                for key, rec in finalized.items()
            ],
            "call_log_tail": call_log[-50:],
            "call_log_len": len(call_log),
        }
        args.out.write_text(json.dumps(out, indent=2, sort_keys=True), encoding="utf-8")

    def _handle_sigterm(signum, frame):
        nonlocal stop
        stop = True

    signal.signal(signal.SIGTERM, _handle_sigterm)
    signal.signal(signal.SIGINT, _handle_sigterm)

    while not stop and (time.time() - start_wall) < args.stop_after_seconds:
        sweep_n += 1
        head_res = client.call_raw("eth_blockNumber", [])
        if not head_res.get("ok"):
            print(f"[!] sweep {sweep_n}: eth_blockNumber failed: {head_res.get('error')}", file=sys.stderr)
            time.sleep(args.sweep_interval_seconds)
            continue
        head = int(head_res["result"], 16)

        # 1) ingest any new shadow orders written since last sweep
        for o in read_shadow_orders(args.shadow_orders):
            key = _order_key(o)
            if key in seen_keys:
                continue
            seen_keys.add(key)
            pending_orders[key] = o
            pair_key = tuple(sorted((o["pool_cheap"], o["pool_expensive"])))
            if pair_key not in trackers:
                trackers[pair_key] = PairTracker(pair_key[0], pair_key[1], watchlist)

        # 2) advance every active pair's fetch window to just behind head
        active_pairs = {tuple(sorted((o["pool_cheap"], o["pool_expensive"]))) for o in pending_orders.values()}
        for pair_key in active_pairs:
            tr = trackers[pair_key]
            group_min_target = min(o["target_block"] for o in pending_orders.values()
                                    if tuple(sorted((o["pool_cheap"], o["pool_expensive"]))) == pair_key)
            fetch_from = tr.last_fetched_to_block + 1 if tr.last_fetched_to_block is not None else group_min_target
            fetch_from = max(fetch_from, head - SAFE_LOOKBACK_BLOCKS)  # never ask for data older than the safe window
            fetch_to = head
            if fetch_from <= fetch_to:
                tr.advance(client, fetch_from, fetch_to, call_log, head)

        # 3) try to resolve every pending order against its pair's accumulated history
        for key in list(pending_orders.keys()):
            order = pending_orders[key]
            pair_key = tuple(sorted((order["pool_cheap"], order["pool_expensive"])))
            tr = trackers[pair_key]
            events_for_order = [e for e in tr.price_events if e[0] >= order["target_block"]]
            closing = find_closing_event(order, events_for_order)
            if closing is not None:
                rec = judge_order(order, closing, block_time_estimator=tr.estimator)
                finalized[key] = rec
                root_causes[key] = classify_root_cause(order, tr, head)
                del pending_orders[key]
                continue
            aged_out = (head - order["target_block"]) > args.observation_horizon_blocks
            if aged_out:
                rec = judge_order(order, None, block_time_estimator=tr.estimator)
                finalized[key] = rec
                root_causes[key] = classify_root_cause(order, tr, head)
                del pending_orders[key]

        _write_summary()
        print(f"[*] sweep {sweep_n}: head={head} pending={len(pending_orders)} finalized={len(finalized)} "
              f"requests_used={client.request_count}")
        time.sleep(args.sweep_interval_seconds)

    # final pass: anything still pending when we stop gets judged against
    # whatever history was collected (honest UNRESOLVED, not discarded)
    final_head_res = client.call_raw("eth_blockNumber", [])
    final_head = int(final_head_res["result"], 16) if final_head_res.get("ok") else None
    for key, order in list(pending_orders.items()):
        pair_key = tuple(sorted((order["pool_cheap"], order["pool_expensive"])))
        tr = trackers.get(pair_key)
        closing = None
        if tr is not None:
            events_for_order = [e for e in tr.price_events if e[0] >= order["target_block"]]
            closing = find_closing_event(order, events_for_order)
        rec = judge_order(order, closing, block_time_estimator=tr.estimator if tr else None)
        finalized[key] = rec
        root_causes[key] = classify_root_cause(order, tr, final_head if final_head is not None else order["target_block"])
        del pending_orders[key]

    _write_summary()
    print(f"[*] DONE: sweeps={sweep_n} total_orders_seen={len(seen_keys)} finalized={len(finalized)} "
          f"requests_used={client.request_count}")


if __name__ == "__main__":
    main()
