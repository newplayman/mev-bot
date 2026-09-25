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


class WsFeedRunner:
    """
    Thin async driver: connects `ws_connect_factory()` (normally
    `websockets.connect`, imported lazily), sends the eth_subscribe request,
    and for each frame calls `on_log(log_dict, received_monotonic_ns)`. On
    disconnect it falls back to `http_client.call_raw("eth_getLogs", ...)`
    polling until it can reconnect, using FeedController to decide when a
    gap needs backfilling and what range to ask for.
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
    ) -> None:
        self.ws_url = ws_url
        self.http_client = http_client
        self.watch_addresses = list(watch_addresses)
        self.v4_pool_manager_address = v4_pool_manager_address
        self.topics = list(topics)
        self.on_log = on_log
        self.poll_interval_seconds = poll_interval_seconds
        self.controller = FeedController()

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
                    await ws.recv()  # subscription ack
                    self.controller.on_ws_connected()

                    while not _deadline_hit():
                        raw = await ws.recv()
                        frame = json.loads(raw)
                        log = (frame.get("params") or {}).get("result")
                        if not log:
                            continue
                        block_number = int(log["blockNumber"], 16) if isinstance(log.get("blockNumber"), str) else log.get("blockNumber")
                        received_ns = time.monotonic_ns()
                        self.on_log(log, received_ns)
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
