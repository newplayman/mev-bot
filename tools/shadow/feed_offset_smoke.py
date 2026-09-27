#!/usr/bin/env python3
"""
tools/shadow/feed_offset_smoke.py -- R18-C6 (audit M4) standalone offset
smoke tool.

Runs BOTH real-time sources needed to calibrate SEQUENCE_TO_BLOCK_OFFSET
per-transaction for N minutes, feeds them into OffsetChecker, and reports
whether the R18 dispatch's C6 acceptance bar holds (alignment rate >= 99%,
no mismatch-rate alert):

  - tools/shadow/seq_feed.py's SeqFeedClient, with on_tx_hashes set, so
    every message's l2Msg is decoded into its real tx hash(es) and fed to
    OffsetChecker.record_feed(). FREE, no RU cost, no cap needed.
  - tools/shadow/ws_feed.py's WsFeedRunner, REUSED UNMODIFIED (this tool
    does not edit ws_feed.py, pipeline.py, or runner.py -- those are owned
    by a concurrent R18 task), subscribed to `logs` only (never
    `newHeads`), filtered to the V4 PoolManager singleton plus the top
    pools from data/pool_registry.json (via the SAME
    tools/shadow/pool_watchlist.build_watchlist() +
    watchlist_addresses_for_subscription() the live runner uses), so every
    pushed log's (blockNumber, transactionHash) feeds
    OffsetChecker.record_log().

RU budget: the `logs` subscription is the only Chainstack traffic this tool
generates (no eth_call, no eth_getLogs unless the WS connection itself
drops, which is WsFeedRunner's own pre-existing fallback behavior, unchanged
here). --max-log-pushes (default 6000) hard-caps the number of accepted
`logs` pushes -- at Chainstack's free-tier billing (1 RU per WS push), that
is a firm ceiling of --max-log-pushes RU for the whole run, independent of
how long --minutes runs. Once the cap is hit, only the logs side is stopped
early; the feed side (free) keeps running to the time limit so as many of
its already-decoded tx hashes as possible still get a chance to match
whatever logs already arrived.

Output: <out>/feed_offset_check.jsonl (OffsetChecker's durable per-tx
record, written incrementally) and <out>/feed_offset_smoke_summary.json
(matched/mismatched/unmatched counts, alignment_rate, mismatch_rate,
observed_offset histogram, and RU pushes used).

Exit code: 0 if alignment_rate >= 99% and OffsetChecker.alert is False,
else 2 (matches the dispatch's "对齐成功率 >= 99%... 否则上报主脑" bar) -- so
this can be wired into a shell/CI check directly.

Never signs or broadcasts: scanned by the same
tools/shadow/safety.assert_no_signing_source() sweep as the rest of
tools/shadow/ (see tools/test_shadow_safety.py, which runs it against this
exact directory), and additionally calls it explicitly at startup here
too, matching tools/shadow/runner.py's own convention.

Ohio smoke command (10-minute run, per the R18 dispatch's C6 acceptance
criterion -- "Ohio 冒烟 10 分钟"):

    RH_SHADOW_RPC_HTTP_URL=... RH_SHADOW_RPC_WS_URL=... \\
    python3 -m tools.shadow.feed_offset_smoke \\
        --registry-file ~/mev-bot/data/pool_registry.json \\
        --liquidity-state-file ~/mev-bot/data/rh_radar_liquidity_state.json \\
        --out ~/shadow_runs/feed_offset_smoke_$(date -u +%Y%m%dT%H%MZ) \\
        --minutes 10 --max-log-pushes 6000

(or pass --secrets-file pointing at a dotenv file with those two vars
instead of exporting them -- see tools/shadow/provider.py; the URL/key is
never printed either way.)
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.shadow import safety  # noqa: E402
from tools.shadow.amm_state import V2_SWAP_TOPIC, V2_SYNC_TOPIC, V3_SWAP_TOPICS, V4_SWAP_TOPIC  # noqa: E402
from tools.shadow.pool_watchlist import (  # noqa: E402
    V4_POOL_MANAGER_ADDRESS,
    build_watchlist,
    watchlist_addresses_for_subscription,
)
from tools.shadow.provider import JsonRpcHttpClient, load_provider_config  # noqa: E402
from tools.shadow.seq_feed import OffsetChecker, SeqFeedClient  # noqa: E402
from tools.shadow.ws_feed import WsFeedRunner  # noqa: E402

# Same subscription topic set tools/shadow/runner.py uses in its default
# ("rpc" quote-mode) configuration -- this tool only needs Swap/Sync
# activity (real, high-volume tx traffic to match against), not the
# Mint/Burn/ModifyLiquidity topics local-quote mode additionally needs.
SUBSCRIBE_TOPICS = [V2_SYNC_TOPIC, V2_SWAP_TOPIC, *V3_SWAP_TOPICS, V4_SWAP_TOPIC]

DEFAULT_MINUTES = 10.0
DEFAULT_MAX_LOG_PUSHES = 6000
DEFAULT_MIN_POOL_USD_VOLUME = 1000.0
ALIGNMENT_RATE_THRESHOLD = 0.99


def _hex_to_int(x: Any) -> Optional[int]:
    """Local copy (not imported from ws_feed.py, which this tool never
    edits and whose `_hex_to_int` is an internal helper) of the same
    trivial 0x-hex-or-int coercion used throughout tools/shadow/."""
    if x is None:
        return None
    if isinstance(x, int):
        return x
    try:
        return int(x, 16) if isinstance(x, str) and x.startswith("0x") else int(x)
    except (TypeError, ValueError):
        return None


class LogsPushCounter:
    """Plain, standalone counter for --max-log-pushes -- deliberately kept
    OUTSIDE WsFeedRunner (never edited by this tool). Incremented once per
    accepted `on_log` call, i.e. once per real WS logs push actually routed
    to a callback -- the same unit WsFeedRunner.message_counts['logs']
    already counts, kept here too only so the cap can be checked without
    reaching into that object's internals from a hot callback."""

    def __init__(self, max_pushes: int) -> None:
        self.max_pushes = max_pushes
        self.count = 0

    def bump(self) -> None:
        self.count += 1

    @property
    def cap_reached(self) -> bool:
        return self.count >= self.max_pushes


class LogExtractStats:
    """Counts logs pushes that couldn't be turned into a (block_number,
    tx_hash) pair for OffsetChecker -- a malformed/atypical provider push,
    not itself evidence about SEQUENCE_TO_BLOCK_OFFSET."""

    def __init__(self) -> None:
        self.accepted = 0
        self.unusable = 0


def make_on_log(offset_checker: OffsetChecker, push_counter: LogsPushCounter, extract_stats: LogExtractStats):
    """Builds the on_log callback wired into WsFeedRunner. Kept as a factory
    (rather than a closure inline in run_smoke) so tests can exercise it in
    isolation against hand-built log dicts."""

    def on_log(log: Dict[str, Any], received_monotonic_ns: int) -> None:
        push_counter.bump()
        block_number = _hex_to_int(log.get("blockNumber"))
        tx_hash = log.get("transactionHash")
        if block_number is None or not isinstance(tx_hash, str):
            extract_stats.unusable += 1
            return
        extract_stats.accepted += 1
        offset_checker.record_log(block_number=block_number, tx_hash=tx_hash)

    return on_log


async def run_smoke(
    *,
    seq_client: SeqFeedClient,
    logs_runner: WsFeedRunner,
    push_counter: LogsPushCounter,
    max_runtime_seconds: float,
    poll_interval_seconds: float = 0.2,
) -> None:
    """
    Pure orchestration, deliberately decoupled from CLI/provider-config
    construction (see main() below) so tests can pass in fully-fake
    seq_client/logs_runner objects (anything with an async
    `run_forever(max_runtime_seconds=...)` method) -- no network, ever, in
    this function or in its tests.

    Runs both `run_forever()` coroutines concurrently until
    max_runtime_seconds elapses (both sides are independently time-bounded
    by that same argument, exactly as tools/shadow/runner.py already runs
    SeqFeedClient/WsFeedRunner side by side) OR push_counter.cap_reached
    becomes true, in which case ONLY the logs side is cancelled early (the
    free feed side keeps running to the time limit).
    """
    seq_task = asyncio.ensure_future(seq_client.run_forever(max_runtime_seconds=max_runtime_seconds))
    logs_task = asyncio.ensure_future(logs_runner.run_forever(max_runtime_seconds=max_runtime_seconds))

    async def _watch_log_push_cap() -> None:
        while not logs_task.done():
            if push_counter.cap_reached:
                logs_task.cancel()
                return
            await asyncio.sleep(poll_interval_seconds)

    watcher_task = asyncio.ensure_future(_watch_log_push_cap())

    await asyncio.gather(seq_task, logs_task, watcher_task, return_exceptions=True)


def build_summary(
    *,
    offset_checker: OffsetChecker,
    seq_client: SeqFeedClient,
    logs_runner: WsFeedRunner,
    extract_stats: LogExtractStats,
    push_counter: LogsPushCounter,
    minutes: float,
    max_log_pushes: int,
) -> Dict[str, Any]:
    checker_summary = offset_checker.summary()
    alignment_rate = checker_summary["alignment_rate"]
    return {
        "minutes_requested": minutes,
        "max_log_pushes": max_log_pushes,
        "offset_check": checker_summary,
        "alignment_rate_pct": round(alignment_rate * 100.0, 4),
        "alignment_ok": alignment_rate >= ALIGNMENT_RATE_THRESHOLD and not checker_summary["alert"],
        "seq_feed_stats": seq_client.stats.as_dict(),
        "logs_message_counts": logs_runner.message_counts,
        "logs_push_cap_reached": push_counter.cap_reached,
        "log_extract_stats": {"accepted": extract_stats.accepted, "unusable": extract_stats.unusable},
    }


def main() -> int:
    # Same hard safety gate tools/shadow/runner.py runs at startup.
    safety.assert_no_signing_source(Path(__file__).resolve().parent)

    p = argparse.ArgumentParser(
        description=(
            "R18-C6 standalone seq_feed <-> logs block-offset smoke tool "
            "(never signs, never broadcasts; does not import/modify runner.py or pipeline.py)"
        )
    )
    p.add_argument("--registry-file", type=Path, required=True)
    p.add_argument("--liquidity-state-file", type=Path, required=True)
    p.add_argument("--secrets-file", type=Path, default=None)
    p.add_argument("--out", type=Path, required=True, help="Output directory for this run's records + summary.")
    p.add_argument("--minutes", type=float, default=DEFAULT_MINUTES)
    p.add_argument("--max-log-pushes", type=int, default=DEFAULT_MAX_LOG_PUSHES,
                    help="Hard cap on accepted `logs` WS pushes -- bounds Chainstack RU "
                         "(1 RU per push on the free plan) independent of --minutes.")
    p.add_argument("--min-pool-usd-volume", type=float, default=DEFAULT_MIN_POOL_USD_VOLUME)
    args = p.parse_args()

    watchlist, watchlist_report = build_watchlist(args.registry_file, args.liquidity_state_file, args.min_pool_usd_volume)
    print(f"[*] watchlist: {watchlist_report}")
    addrs, needs_v4 = watchlist_addresses_for_subscription(watchlist)

    provider_config = load_provider_config(args.secrets_file)
    if provider_config.ws_url is None:
        raise RuntimeError("feed_offset_smoke requires a WS URL (RH_SHADOW_RPC_WS_URL); HTTP-only is not supported.")
    http_client = JsonRpcHttpClient(provider_config)

    args.out.mkdir(parents=True, exist_ok=True)
    offset_checker = OffsetChecker(jsonl_path=args.out / "feed_offset_check.jsonl")

    seq_client = SeqFeedClient(on_block=lambda block_number, received_ns: None, on_tx_hashes=offset_checker.record_feed)

    push_counter = LogsPushCounter(max_pushes=args.max_log_pushes)
    extract_stats = LogExtractStats()
    on_log = make_on_log(offset_checker, push_counter, extract_stats)

    logs_runner = WsFeedRunner(
        ws_url=provider_config.ws_url,
        http_client=http_client,
        watch_addresses=addrs,
        v4_pool_manager_address=V4_POOL_MANAGER_ADDRESS if needs_v4 else None,
        topics=SUBSCRIBE_TOPICS,
        on_log=on_log,
    )

    print(
        f"[*] starting feed_offset_smoke: minutes={args.minutes} max_log_pushes={args.max_log_pushes} "
        f"watchlist_size={len(watchlist)} needs_v4={needs_v4} out={args.out} "
        f"(RPC endpoint URL is never printed -- see tools/shadow/provider.py)"
    )

    started = time.monotonic()
    asyncio.run(
        run_smoke(
            seq_client=seq_client,
            logs_runner=logs_runner,
            push_counter=push_counter,
            max_runtime_seconds=args.minutes * 60.0,
        )
    )
    elapsed = time.monotonic() - started

    summary = build_summary(
        offset_checker=offset_checker,
        seq_client=seq_client,
        logs_runner=logs_runner,
        extract_stats=extract_stats,
        push_counter=push_counter,
        minutes=args.minutes,
        max_log_pushes=args.max_log_pushes,
    )
    summary["elapsed_seconds"] = elapsed

    summary_path = args.out / "feed_offset_smoke_summary.json"
    summary_path.write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"[*] wrote {summary_path}")
    print(json.dumps(summary, indent=2, sort_keys=True))

    if summary["offset_check"]["total_checked"] == 0:
        print("[!] WARNING: zero matched tx hashes this run -- alignment_ok is meaningless with no samples.", file=sys.stderr)

    return 0 if summary["alignment_ok"] else 2


if __name__ == "__main__":
    sys.exit(main())
