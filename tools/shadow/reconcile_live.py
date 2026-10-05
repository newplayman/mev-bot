#!/usr/bin/env python3
"""
tools/shadow/reconcile_live.py -- R16-SHADOW-OHIO: live-chain driver for
tools/shadow/reconcile.py's pure judging functions.

reconcile.py deliberately has no CLI / no network I/O of its own (source-
agnostic by design -- see its module docstring). This script is the "live
eth_getLogs source" half: for every shadow order in a run's output JSONL, it
fetches the two named pools' Swap/Sync logs from the order's target_block
forward to the current chain head via the SAME Chainstack HTTP client
tools/shadow/provider.py uses (never a second/independent RPC source, and
this script's own eth_getLogs/eth_getBlockByNumber calls are counted and
reported so they add to the run's Chainstack request-volume accounting),
decodes them with the exact same tools.shadow.amm_state.PoolStateStore the
live runner itself uses, and feeds the resulting price series into
reconcile.find_closing_event / reconcile.judge_order / reconcile.summarize
unmodified.

Never signs, never broadcasts -- read-only eth_getLogs/eth_getBlockByNumber
only (see tools/shadow/safety.py's guard_rpc_method, which every call here
still passes through via JsonRpcHttpClient).

Zero pre-baked conclusion strings: every summary field this script prints or
writes is a number or a reconcile.py-computed enum/reason string, assembled
at print time from the judged counts -- per the task's anti-fabrication
rule, a near-zero or negative capture rate is written out as-is.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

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

# R16-SHADOW-OHIO: empirically confirmed against this deployment's Chainstack
# endpoint (2026-09-25) -- eth_getLogs refuses any [fromBlock, toBlock] span
# wider than ~110-120 blocks with either a JSON-RPC -32602 "Block range limit
# exceeded" error or a bare HTTP 403 (both observed; see
# https://docs.chainstack.com/docs/limits#evm-range-limits). 100 is used as a
# safety margin under the observed ~110-block success ceiling. Every
# eth_getLogs call this script makes is chunked to at most this many blocks.
MAX_GETLOGS_BLOCK_RANGE = 100

# R16-SHADOW-OHIO: ALSO empirically confirmed (2026-09-25) -- a tight burst of
# chunked eth_getLogs calls with no spacing (6 calls in well under 1s) got
# HTTP 403 on every single call even though each call individually satisfied
# MAX_GETLOGS_BLOCK_RANGE; the identical single call succeeded once retried in
# isolation seconds later. This is a burst/concurrency limit distinct from
# the block-range limit above, not a range-size problem. A fixed inter-chunk
# delay keeps this script's own burst rate well under Chainstack's stated 25
# rps even while the live runner's own eth_call traffic is concurrent.
GETLOGS_CHUNK_DELAY_SECONDS = 0.25


def _hex_to_int(x: Any) -> Optional[int]:
    if x is None:
        return None
    if isinstance(x, int):
        return x
    try:
        return int(x, 16) if isinstance(x, str) and x.startswith("0x") else int(x)
    except (TypeError, ValueError):
        return None


class BlockTimeEstimatorFromAnchors:
    """
    Minimal live block<->time estimator built ONLY from (block_number,
    blockTimestamp) pairs actually observed in this reconciliation run's own
    fetched logs -- no offline anchor file, no second RPC call per block.
    Piecewise-linear interpolation; returns None (never a guess) for a
    unix_ts outside the observed anchors' time range, per reconcile.py's
    judge_order contract ("None -> UNRESOLVED for timing, never guessed").
    """

    def __init__(self) -> None:
        self._anchors: List[Tuple[int, int]] = []  # sorted (block_number, unix_ts)
        self._sorted = True

    def add(self, block_number: int, unix_ts: int) -> None:
        self._anchors.append((block_number, unix_ts))
        self._sorted = False

    def _ensure_sorted(self) -> None:
        if not self._sorted:
            self._anchors = sorted(set(self._anchors), key=lambda a: a[0])
            self._sorted = True

    def __call__(self, unix_ts: float) -> Optional[int]:
        self._ensure_sorted()
        anchors = self._anchors
        if len(anchors) < 2:
            return None
        t_lo, t_hi = anchors[0][1], anchors[-1][1]
        if unix_ts < t_lo or unix_ts > t_hi:
            return None
        # linear scan is fine: anchors per pool-pair reconciliation batch are
        # bounded by the number of logs fetched for that pair, not the whole run
        for i in range(len(anchors) - 1):
            b0, t0 = anchors[i]
            b1, t1 = anchors[i + 1]
            if t0 <= unix_ts <= t1:
                if t1 == t0:
                    return b0
                frac = (unix_ts - t0) / (t1 - t0)
                return int(round(b0 + frac * (b1 - b0)))
        return None


def fetch_price_events_for_pair(
    client: JsonRpcHttpClient,
    pool_meta: Dict[str, Dict[str, Any]],
    pool_a: str,
    pool_b: str,
    from_block: int,
    to_block: int,
) -> Tuple[List[Tuple[int, Optional[int], Optional[str], str, float]], BlockTimeEstimatorFromAnchors, List[Dict[str, Any]]]:
    """
    eth_getLogs covering [from_block, to_block] for exactly the two pools an
    order names (plus the V4 PoolManager singleton if either leg is V4,
    filtered back down to this pair's pool_id client-side by PoolStateStore
    -- same discrimination the live runner itself does). Chunked into
    MAX_GETLOGS_BLOCK_RANGE-block calls (Chainstack rejects wider spans --
    see MAX_GETLOGS_BLOCK_RANGE's comment). Returns (price_events,
    block_time_estimator, call_stats_list) -- one call_stats dict per chunk.
    """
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

    store = PoolStateStore({k: pool_meta[k] for k in (pool_a, pool_b) if k in pool_meta})
    estimator = BlockTimeEstimatorFromAnchors()
    price_events: List[Tuple[int, Optional[int], Optional[str], str, float]] = []
    call_stats_list: List[Dict[str, Any]] = []

    chunk_start = from_block
    while chunk_start <= to_block:
        chunk_end = min(chunk_start + MAX_GETLOGS_BLOCK_RANGE - 1, to_block)
        params = [{
            "fromBlock": hex(chunk_start),
            "toBlock": hex(chunk_end),
            "address": addrs,
            "topics": [RECONCILE_TOPICS],
        }]
        res = client.call_raw("eth_getLogs", params)
        if not res.get("ok") and "403" in str(res.get("error", "")):
            # One retry after a longer pause -- empirically this is a burst/
            # concurrency rejection, not a permanent failure (see
            # GETLOGS_CHUNK_DELAY_SECONDS's comment); a single retry after
            # backing off resolved it in manual testing.
            time.sleep(GETLOGS_CHUNK_DELAY_SECONDS * 4)
            res = client.call_raw("eth_getLogs", params)
        call_stats = {"ok": res.get("ok"), "from_block": chunk_start, "to_block": chunk_end, "addrs": len(addrs)}
        if not res.get("ok"):
            call_stats["error"] = res.get("error")
            call_stats_list.append(call_stats)
            chunk_start = chunk_end + 1
            time.sleep(GETLOGS_CHUNK_DELAY_SECONDS)
            continue

        logs = res.get("result") or []
        call_stats["log_count"] = len(logs)
        call_stats_list.append(call_stats)

        for log in logs:
            state = store.update_from_log(log, received_monotonic_ns=time.monotonic_ns())
            block_number = _hex_to_int(log.get("blockNumber"))
            ts = _hex_to_int(log.get("blockTimestamp"))  # present on RH chain's eth_getLogs per tools/block_time_index.py
            if block_number is not None and ts is not None:
                estimator.add(block_number, ts)
            if state is None:
                continue
            price_events.append((state.block_number, state.log_index, state.tx_hash, state.pool, state.price))

        chunk_start = chunk_end + 1
        if chunk_start <= to_block:
            time.sleep(GETLOGS_CHUNK_DELAY_SECONDS)

    price_events.sort(key=lambda e: (e[0], e[1] if e[1] is not None else -1))
    return price_events, estimator, call_stats_list


def main() -> None:
    p = argparse.ArgumentParser(description="R16-SHADOW-OHIO live reconciliation driver (read-only, never signs/broadcasts)")
    p.add_argument("--shadow-orders", type=Path, required=True, help="Path to a run's shadow_orders.jsonl (or its rotated-sibling glob base)")
    p.add_argument("--registry-file", type=Path, required=True)
    p.add_argument("--liquidity-state-file", type=Path, required=True)
    p.add_argument("--min-pool-usd-volume", type=float, default=1000.0, help="Must match the value the live run used, to rebuild the same pool_meta")
    p.add_argument("--to-block", type=int, default=None, help="Reconciliation window end block; default = current chain head at reconcile time")
    p.add_argument("--lookahead-blocks", type=int, default=3000,
                    help="Per pool-pair, look at most this many blocks past the group's earliest target_block "
                         "(capped at --to-block) for a closing event -- bounds eth_getLogs chunk count per pair "
                         "(RH chain ~0.1s/block, so 3000 blocks ~= 300s of chain time; an order that hasn't closed "
                         "within that horizon is reported UNRESOLVED, not guessed at further out).")
    p.add_argument("--actual-run-hours", type=float, required=True, help="Actual wall-clock hours the live run covered (for capturable_net_profit_usd_per_day; DEGENERATE if <=0)")
    p.add_argument("--out", type=Path, required=True, help="Output path for the reconciliation summary + per-order detail JSON")
    args = p.parse_args()

    watchlist, _watchlist_report = build_watchlist(args.registry_file, args.liquidity_state_file, args.min_pool_usd_volume)
    orders = [o for o in read_shadow_orders(args.shadow_orders)]

    provider_config = load_provider_config()
    client = JsonRpcHttpClient(provider_config)

    if args.to_block is None:
        head_res = client.call_raw("eth_blockNumber", [])
        if not head_res.get("ok"):
            print(f"[!] FATAL: eth_blockNumber failed: {head_res.get('error')}", file=sys.stderr)
            sys.exit(1)
        to_block = int(head_res["result"], 16)
    else:
        to_block = args.to_block

    # Group orders by unordered pool pair so each pair is fetched ONCE
    # (one eth_getLogs call, min(target_block) over the group -> to_block)
    # rather than once per order -- keeps reconciliation request volume
    # proportional to distinct pool pairs, not shadow-order count.
    groups: Dict[Tuple[str, str], List[Dict[str, Any]]] = {}
    for o in orders:
        key = tuple(sorted((o["pool_cheap"], o["pool_expensive"])))
        groups.setdefault(key, []).append(o)

    reconciled = []
    per_order_detail = []
    call_log = []
    total_requests_before = client.request_count

    for (pool_a, pool_b), group_orders in groups.items():
        from_block = min(o["target_block"] for o in group_orders)
        group_to_block = min(to_block, from_block + args.lookahead_blocks)
        price_events, estimator, call_stats_list = fetch_price_events_for_pair(
            client, watchlist, pool_a, pool_b, from_block, group_to_block
        )
        call_log.extend(call_stats_list)

        for order in group_orders:
            events_for_order = [e for e in price_events if e[0] >= order["target_block"]]
            closing = find_closing_event(order, events_for_order)
            rec = judge_order(order, closing, block_time_estimator=estimator)
            reconciled.append(rec)
            per_order_detail.append({
                "run_id": order.get("run_id"),
                "detected_at_utc": order.get("detected_at_utc"),
                "target_block": order.get("target_block"),
                "pool_cheap": order.get("pool_cheap"),
                "pool_expensive": order.get("pool_expensive"),
                "est_net_profit_usd": order.get("est_net_profit_usd"),
                "verdict": rec.verdict.value,
                "reason": rec.reason,
                "closing_block": rec.closing_event.block_number if rec.closing_event else None,
                "closing_tx_hash": rec.closing_event.tx_hash if rec.closing_event else None,
                "our_estimated_submit_block": rec.our_estimated_submit_block,
            })

    summary = summarize(reconciled, actual_run_hours=args.actual_run_hours)
    reconcile_requests_used = client.request_count - total_requests_before

    out = {
        "generated_at_utc": time.time(),
        "shadow_orders_path": str(args.shadow_orders),
        "total_orders": summary.total_orders,
        "win_count": summary.win_count,
        "lose_count": summary.lose_count,
        "tie_count": summary.tie_count,
        "unresolved_count": summary.unresolved_count,
        "judged_count": summary.judged_count,
        "capture_rate": summary.capture_rate,
        "capturable_net_profit_usd": summary.capturable_net_profit_usd,
        "actual_run_hours": summary.actual_run_hours,
        "capturable_net_profit_usd_per_day": summary.capturable_net_profit_usd_per_day,
        "degenerate": summary.degenerate,
        "degenerate_reasons": summary.degenerate_reasons,
        "reconcile_chainstack_requests_used": reconcile_requests_used,
        "distinct_pool_pairs_fetched": len(groups),
        "to_block": to_block,
        "call_log": call_log,
        "orders": per_order_detail,
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(out, indent=2, sort_keys=True), encoding="utf-8")

    print(f"[*] reconciled {summary.total_orders} orders: WIN={summary.win_count} LOSE={summary.lose_count} "
          f"TIE={summary.tie_count} UNRESOLVED={summary.unresolved_count}")
    print(f"[*] capture_rate={summary.capture_rate} degenerate={summary.degenerate} reasons={summary.degenerate_reasons}")
    print(f"[*] reconcile_chainstack_requests_used={reconcile_requests_used} distinct_pool_pairs={len(groups)}")
    print(f"[*] wrote {args.out}")


if __name__ == "__main__":
    main()
