#!/usr/bin/env python3
"""
tools/shadow/ws_feed.py -- R16-SHADOW0: WS log subscription with automatic
eth_getLogs fallback and gap backfill.

Split into two layers on purpose:

  - GapTracker + FeedController: pure, synchronous bookkeeping with NO
    network I/O of any kind. Given "a block was confirmed seen" or "the WS
    connection dropped" events, they decide what state the feed should be in
    (WS_LIVE / GAP_FILLING / RECONNECTING) and what getLogs block range (if
    any) needs to be fetched to close a gap. Fully unit-testable
    (tools/test_shadow_ws_fallback.py) without touching a socket.

  - WsFeedRunner: the actual asyncio driver. It imports the `websockets`
    package lazily (only inside connect(), never at module import time) so
    that importing this module -- and therefore every zero-network test that
    imports tools.shadow.* -- never requires a WS library to be installed.
    It delegates every state decision to FeedController; its own job is only
    to move bytes: parse the WS frame, call getLogs when told to, translate
    both into the same log dict shape amm_state.PoolStateStore.update_from_log
    expects.

R16-SHADOW-OHIO (2026-09-26): added an OPTIONAL second `newHeads`
subscription (on_new_head callback), alongside the existing `logs`
subscription, over the SAME WS connection (JSON-RPC pubsub multiplexes
multiple eth_subscribe calls on one socket; frames are routed back to the
right callback by matching `params.subscription` against each call's own
subscription id, captured from its ack). This exists so a caller building a
local block-number -> local-arrival-time table (see
tools/shadow/pipeline.py's BlockLocalTimeTable, used for in-process shadow-
order reconciliation) gets a DENSE table -- a block that produced no log for
any watched pool would otherwise never register a local arrival time at all,
since previously the only source of "we saw block N" was a log's own
blockNumber field. on_new_head defaults to None, in which case behavior is
byte-for-byte the same single-subscription flow as before (existing callers,
including every current test, are unaffected).
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from tools.shadow.safety import guard_rpc_method


class FeedStatus(Enum):
    WS_LIVE = "WS_LIVE"
    GAP_FILLING = "GAP_FILLING"
    RECONNECTING = "RECONNECTING"


@dataclass
class GapRange:
    from_block: int
    to_block: int


class GapTracker:
    """
    Tracks which blocks have been confirmed observed (at least one relevant
    log processed, OR explicitly marked seen via mark_block_seen for a block
    that legitimately produced zero relevant logs) and computes the minimal
    getLogs range(s) needed to backfill a break in that sequence.

    Contiguity is tracked at block granularity, not at log granularity: RH
    produces a block every 0.1s and ~78-91% of blocks touch a watched pool
    per the task background, so "no log arrived for block N" is expected and
    is NOT itself a gap -- a gap is specifically "the feed transitioned from
    knowing about block N to knowing about block M > N+1 without ever having
    been told about blocks (N, M)", which only WsFeedRunner (on a WS
    reconnect landing past where it left off) or replay.py (on a missing
    capture segment) can detect and report via mark_block_seen()/report_gap().
    """

    def __init__(self) -> None:
        self.last_confirmed_block: Optional[int] = None
        self.open_gaps: List[GapRange] = []
        self.backfilled_ranges: List[GapRange] = []

    def mark_block_seen(self, block_number: int) -> None:
        if self.last_confirmed_block is not None and block_number > self.last_confirmed_block + 1:
            self.open_gaps.append(GapRange(self.last_confirmed_block + 1, block_number - 1))
        if self.last_confirmed_block is None or block_number > self.last_confirmed_block:
            self.last_confirmed_block = block_number

    def pending_gap_ranges(self) -> List[GapRange]:
        return list(self.open_gaps)

    def mark_gap_backfilled(self, gap: GapRange) -> None:
        if gap in self.open_gaps:
            self.open_gaps.remove(gap)
            self.backfilled_ranges.append(gap)

    @property
    def has_open_gap(self) -> bool:
        return len(self.open_gaps) > 0


class FeedController:
    """
    Pure state machine driving WsFeedRunner's behavior. No I/O: every
    transition is a plain method call, so a test can drive it directly.
    """

    def __init__(self) -> None:
        self.status = FeedStatus.RECONNECTING
        self.gaps = GapTracker()
        self.reconnect_attempts = 0
        self.last_disconnect_monotonic: Optional[float] = None

    def on_ws_connected(self) -> None:
        self.status = FeedStatus.WS_LIVE
        self.reconnect_attempts = 0

    def on_ws_disconnected(self, now_monotonic: Optional[float] = None) -> None:
        self.status = FeedStatus.RECONNECTING
        self.reconnect_attempts += 1
        self.last_disconnect_monotonic = time.monotonic() if now_monotonic is None else now_monotonic

    def on_block_confirmed(self, block_number: int) -> None:
        """Called for every block a log (or an explicit heartbeat) confirms was observed."""
        had_gap_before = self.gaps.has_open_gap
        self.gaps.mark_block_seen(block_number)
        if self.gaps.has_open_gap and self.status == FeedStatus.WS_LIVE:
            # A WS message just jumped ahead of last_confirmed_block -- the feed
            # noticed its own gap and must backfill before it can be trusted again.
            self.status = FeedStatus.GAP_FILLING
        elif had_gap_before and not self.gaps.has_open_gap:
            self.status = FeedStatus.WS_LIVE

    def gap_ranges_to_fill(self) -> List[GapRange]:
        return self.gaps.pending_gap_ranges()

    def on_gap_backfilled(self, gap: GapRange) -> None:
        self.gaps.mark_gap_backfilled(gap)
        if not self.gaps.has_open_gap and self.status == FeedStatus.GAP_FILLING:
            self.status = FeedStatus.WS_LIVE

    def reconnect_backoff_seconds(self, base: float = 1.0, cap: float = 30.0) -> float:
        return min(cap, base * (2 ** max(0, self.reconnect_attempts - 1)))


def build_eth_subscribe_params(
    watch_addresses: Sequence[str], v4_pool_manager_address: Optional[str], topics: Sequence[str]
) -> list:
    addresses = list(watch_addresses)
    if v4_pool_manager_address and v4_pool_manager_address not in addresses:
        addresses.append(v4_pool_manager_address)
    return ["logs", {"address": addresses, "topics": [list(topics)]}]


def build_get_logs_params(
    from_block: int, to_block: int, watch_addresses: Sequence[str],
    v4_pool_manager_address: Optional[str], topics: Sequence[str],
) -> list:
    addresses = list(watch_addresses)
    if v4_pool_manager_address and v4_pool_manager_address not in addresses:
        addresses.append(v4_pool_manager_address)
    return [
        {
            "fromBlock": hex(from_block),
            "toBlock": hex(to_block),
            "address": addresses,
            "topics": [list(topics)],
        }
    ]


def _hex_to_int(x: Any) -> Optional[int]:
    if x is None:
        return None
    if isinstance(x, int):
        return x
    try:
        return int(x, 16) if isinstance(x, str) and x.startswith("0x") else int(x)
    except (TypeError, ValueError):
        return None


class WsFeedRunner:
    """
    Thin async driver: connects `ws_connect_factory()` (normally
    `websockets.connect`, imported lazily), sends the eth_subscribe request(s),
    and for each frame calls `on_log(log_dict, received_monotonic_ns)` (logs
    subscription) or `on_new_head(block_number, received_monotonic_ns)` (the
    optional newHeads subscription). On disconnect it falls back to
    `http_client.call_raw("eth_getLogs", ...)` polling until it can
    reconnect, using FeedController to decide when a gap needs backfilling
    and what range to ask for.
    """

    def __init__(
        self,
        ws_url: str,
        http_client: Any,
        watch_addresses: Sequence[str],
        v4_pool_manager_address: Optional[str],
        topics: Sequence[str],
        on_log: Callable[[Dict[str, Any], int], None],
        poll_interval_seconds: float = 0.5,
        on_new_head: Optional[Callable[[int, int], None]] = None,
    ) -> None:
        self.ws_url = ws_url
        self.http_client = http_client
        self.watch_addresses = list(watch_addresses)
        self.v4_pool_manager_address = v4_pool_manager_address
        self.topics = list(topics)
        self.on_log = on_log
        self.on_new_head = on_new_head
        self.poll_interval_seconds = poll_interval_seconds
        self.controller = FeedController()
        # R17-SHADOW-FEEDCLOCK: per-subscription WS PUSH counters, so a run's
        # final summary can report actual Chainstack RU usage (1 RU per WS
        # push on the free plan) -- previously unmeasured. Counts only
        # `eth_subscription` frames actually routed to a callback (matches
        # RU-billed pushes); frames with result=None are not counted (not a
        # billed content push).
        self.logs_message_count = 0
        self.new_head_message_count = 0

    @property
    def message_counts(self) -> Dict[str, int]:
        return {"logs": self.logs_message_count, "newHeads": self.new_head_message_count}

    def _fallback_get_logs_step(self, from_block: int, to_block: int) -> int:
        """One eth_getLogs backfill call. Returns the number of logs applied."""
        guard_rpc_method("eth_getLogs")
        params = build_get_logs_params(
            from_block, to_block, self.watch_addresses, self.v4_pool_manager_address, self.topics
        )
        res = self.http_client.call_raw("eth_getLogs", params)
        if not res.get("ok"):
            return 0
        logs = res.get("result") or []
        applied = 0
        for log in logs:
            self.on_log(log, time.monotonic_ns())
            applied += 1
        return applied

    async def run_forever(self, max_runtime_seconds: Optional[float] = None) -> None:
        """
        Lazily imports `websockets` -- kept out of module scope so importing
        tools.shadow.ws_feed for its pure GapTracker/FeedController pieces
        never requires the dependency to be installed.
        """
        import websockets  # noqa: local import by design, see class docstring

        start = time.monotonic()

        def _deadline_hit() -> bool:
            return max_runtime_seconds is not None and (time.monotonic() - start) >= max_runtime_seconds

        while not _deadline_hit():
            try:
                async with websockets.connect(self.ws_url) as ws:
                    sub_params = build_eth_subscribe_params(
                        self.watch_addresses, self.v4_pool_manager_address, self.topics
                    )
                    guard_rpc_method("eth_subscribe")
                    await ws.send(json.dumps({"jsonrpc": "2.0", "id": 1, "method": "eth_subscribe", "params": sub_params}))
                    logs_ack = json.loads(await ws.recv())
                    logs_sub_id = logs_ack.get("result")

                    new_head_sub_id = None
                    if self.on_new_head is not None:
                        guard_rpc_method("eth_subscribe")
                        await ws.send(json.dumps({"jsonrpc": "2.0", "id": 2, "method": "eth_subscribe", "params": ["newHeads"]}))
                        head_ack = json.loads(await ws.recv())
                        new_head_sub_id = head_ack.get("result")

                    self.controller.on_ws_connected()

                    while not _deadline_hit():
                        raw = await ws.recv()
                        frame = json.loads(raw)
                        params = frame.get("params") or {}
                        sub_id = params.get("subscription")
                        result = params.get("result")
                        if result is None:
                            continue

                        if new_head_sub_id is not None and sub_id == new_head_sub_id:
                            # newHeads result is a block header dict, not a log.
                            self.new_head_message_count += 1
                            head_block = _hex_to_int(result.get("number"))
                            if head_block is not None:
                                self.on_new_head(head_block, time.monotonic_ns())
                            continue

                        # Anything else is treated as a logs-subscription frame
                        # (matches by sub_id when known; falls back to "assume
                        # logs" when logs_sub_id itself came back None, which
                        # only a malformed/atypical provider ack would cause).
                        if logs_sub_id is not None and sub_id is not None and sub_id != logs_sub_id:
                            continue
                        self.logs_message_count += 1
                        log = result
                        block_number = _hex_to_int(log.get("blockNumber"))
                        received_ns = time.monotonic_ns()
                        self.on_log(log, received_ns)
                        if self.on_new_head is not None and block_number is not None:
                            # Even with a newHeads subscription, a log's own
                            # blockNumber is itself evidence that block
                            # arrived -- feed it in too so the local-time
                            # table is never SPARSER than it was before this
                            # feature existed (a log can arrive core-first,
                            # ahead of any given newHeads frame reaching us).
                            self.on_new_head(block_number, received_ns)
                        if block_number is not None:
                            self.controller.on_block_confirmed(block_number)
                            for gap in list(self.controller.gap_ranges_to_fill()):
                                self._fallback_get_logs_step(gap.from_block, gap.to_block)
                                self.controller.on_gap_backfilled(gap)
            except Exception:
                self.controller.on_ws_disconnected()
                backoff = self.controller.reconnect_backoff_seconds()
                # Poll via getLogs while waiting to reconnect, so blocks are
                # never silently missed during a prolonged WS outage.
                if self.controller.gaps.last_confirmed_block is not None:
                    latest = self._fetch_latest_block_number()
                    if latest is not None and latest > self.controller.gaps.last_confirmed_block:
                        self._fallback_get_logs_step(self.controller.gaps.last_confirmed_block + 1, latest)
                        self.controller.on_block_confirmed(latest)
                import asyncio

                await asyncio.sleep(backoff)

    def _fetch_latest_block_number(self) -> Optional[int]:
        guard_rpc_method("eth_blockNumber")
        res = self.http_client.call_raw("eth_blockNumber", [])
        if not res.get("ok"):
            return None
        try:
            return int(res["result"], 16)
        except (TypeError, ValueError, KeyError):
            return None
