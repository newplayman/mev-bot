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

R18-C3 (H3, 2026-09-27): three fixes, all aimed at the same problem --
RU wasted on backfills the feed never actually needed, or that silently
never happened:

  1. REMOVED the per-frame synchronous getLogs backfill that used to fire
     whenever two consecutive FILTERED (address+topic) log frames' block
     numbers were non-contiguous. That is NOT evidence of a missed event --
     these are per-topic filtered logs, and most blocks touch no watched
     pool at all (per the R18 dispatch's own background, ~78-91% of blocks
     DO touch one, meaning a meaningful fraction do not) -- so it was firing
     an eth_getLogs call, and inflating the appearance of a "backlog", for
     perfectly ordinary sparse traffic. Live per-frame block tracking now
     goes through note_live_block() (no gap bookkeeping at all); the WS
     connection is trusted not to silently drop messages while it stays up.
     A real gap -- a WS disconnect/reconnect, where events genuinely COULD
     have been missed -- is still backfilled, via the existing
     on_ws_disconnected() reconnect path below, which is the ONLY caller of
     FeedController.on_block_confirmed() (its own gap-detection logic) now.
  2. A getLogs backfill call that FAILS (ok=False) no longer advances the
     tracked "last confirmed block" -- the previous code called
     on_block_confirmed(latest) unconditionally, which silently treated a
     FAILED backfill as though it had succeeded, permanently losing that
     range. The same range is now retried on the next reconnect/backoff
     iteration instead.
  3. The bare `except Exception:` around the WS receive loop now logs and
     counts the exception BY TYPE (self.exceptions_by_type) instead of
     silently swallowing it -- it still triggers the same reconnect/backoff
     behavior as before, just visibly.
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from tools.shadow.loop_lag import yield_to_loop
from tools.shadow.pool_watchlist import V4_POOL_MANAGER_ADDRESS
from tools.shadow.provider import PRIORITY_SIDE, call_with_priority
from tools.shadow.safety import guard_rpc_method

logger = logging.getLogger(__name__)

# Dispatcher hardening (post Q1 re-verify): websockets 17.1 defaults to
# ping_interval=20s/ping_timeout=20s, so a SILENT WS death (the socket dies
# without a clean close -- no exception raised, no on_ws_disconnected() call)
# is only detected up to ping_interval + ping_timeout =~ 40s later, when the
# library gives up waiting for a pong and finally raises. Passed explicitly
# to websockets.connect() below (not left as an unstated library default)
# specifically so tools/shadow/pipeline.py's PipelineConfig.log_stall_seconds
# -- the sweep's log-clock-stall fallback threshold, see
# SignalPipeline._effective_sweep_clock -- can be set with a known, tight
# upper bound on "how long a genuinely-dead-but-undetected WS connection can
# look identical to a merely-quiet pool pair": that upper bound is
# PING_INTERVAL_SECONDS + PING_TIMEOUT_SECONDS, and log_stall_seconds must
# exceed it with a safety margin (runner.py's --log-stall-seconds default is
# derived from these two constants, not chosen independently -- see its own
# docstring). While a real connection is down (RECONNECTING/backfilling),
# tools/shadow/pipeline.py's FeedHealth gate (see FeedController.health())
# already suppresses the sweep fallback regardless of this margin; this
# tightens the OTHER edge -- the up-to-ping-interval-plus-timeout window
# where the connection is dead but WsFeedRunner does not know it yet, so
# on_ws_disconnected() has not been called and FeedHealth still reports
# WS_LIVE.
PING_INTERVAL_SECONDS = 10
PING_TIMEOUT_SECONDS = 10


class FeedStatus(Enum):
    WS_LIVE = "WS_LIVE"
    GAP_FILLING = "GAP_FILLING"
    RECONNECTING = "RECONNECTING"


@dataclass(frozen=True)
class FeedHealth:
    """Q1 re-verify fix: the small, explicit interface ws_feed.py exposes to
    tools/shadow/pipeline.py (via FeedController.health() /
    WsFeedRunner.health()) so the pipeline's own horizon-sweep log-clock-
    stall fallback (see PipelineConfig.log_stall_seconds) can tell "no logs
    ingestion activity because the pool pair is genuinely quiet" apart from
    "no logs ingestion activity because Chainstack's WS is disconnected/
    reconnecting/backfilling" -- the second case is exactly the kind of
    backlog the fallback must NOT treat feed_head as a safe proxy for (a
    Q1 re-verify adversarial finding: feed_head is driven by an INDEPENDENT
    public seq_feed clock, per --block-clock feed's whole point, so it keeps
    advancing normally even while Chainstack's own logs ingestion is stalled
    -- a hidden global boolean would not have captured this distinction, so
    it is passed explicitly, once per sweep check).

    healthy: True only when the logs WS subscription is live, subscribed,
        and there is no open AND no unresolved (failed-backfill) gap.
    has_unresolved_data_gap: True from the moment a reconnect-path getLogs
        backfill FAILS until a LATER backfill for that same gap actually
        succeeds -- persists across an intervening successful WS reconnect
        (reconnecting alone does not heal a gap a backfill failed to fill).
    """
    healthy: bool
    has_unresolved_data_gap: bool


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
        # Q1 re-verify fix: set True the instant a reconnect-path getLogs
        # backfill FAILS; cleared only by a LATER backfill for that gap
        # actually succeeding (see WsFeedRunner.run_forever's except-block)
        # -- deliberately NOT cleared by on_ws_connected/reconnecting again,
        # since reconnecting does not by itself heal a gap a backfill failed
        # to fill.
        self.has_unresolved_data_gap = False

    def on_ws_connected(self) -> None:
        self.status = FeedStatus.WS_LIVE
        self.reconnect_attempts = 0

    def health(self) -> "FeedHealth":
        """See FeedHealth's own docstring. The ONLY signal pipeline.py's
        sweep-stall fallback is allowed to trust as "logs ingestion is not
        backlogged" -- status alone (WS_LIVE) is not enough, since a failed
        backfill can leave a real, unresolved gap behind even after a
        subsequent reconnect succeeds."""
        return FeedHealth(
            healthy=(
                self.status == FeedStatus.WS_LIVE
                and not self.gaps.has_open_gap
                and not self.has_unresolved_data_gap
            ),
            has_unresolved_data_gap=self.has_unresolved_data_gap,
        )

    def on_ws_disconnected(self, now_monotonic: Optional[float] = None) -> None:
        self.status = FeedStatus.RECONNECTING
        self.reconnect_attempts += 1
        self.last_disconnect_monotonic = time.monotonic() if now_monotonic is None else now_monotonic

    def note_live_block(self, block_number: int) -> None:
        """R18-C3 (H3): called for every log frame's own blockNumber while
        the WS connection is live. Deliberately does NOT run GapTracker's
        gap-detection logic (mark_block_seen) -- a non-contiguous jump
        between two FILTERED (address+topic) log frames is NOT evidence of
        a missed event (most blocks touch no watched pool at all), so
        treating every such jump as a gap needing an eth_getLogs backfill
        wasted RU on calls that were essentially never actually necessary.
        Only remembers the current tip (monotonically), so a LATER genuine
        gap check -- around a WS disconnect/reconnect, see on_block_confirmed
        below -- has an accurate starting point to backfill from."""
        if self.gaps.last_confirmed_block is None or block_number > self.gaps.last_confirmed_block:
            self.gaps.last_confirmed_block = block_number

    def on_block_confirmed(self, block_number: int) -> None:
        """R18-C3 (H3): ONLY meaningful around a WS disconnect/reconnect
        cycle now (see WsFeedRunner.run_forever's except-block, the sole
        caller) -- a genuine gap, since real events could have been missed
        while the connection was down. No longer called for routine
        per-frame processing (see note_live_block) and no longer
        auto-transitions to GAP_FILLING on its own -- the reconnect path
        drives backfilling explicitly and reports success/failure itself
        (see _fallback_get_logs_step's (applied, ok) return)."""
        had_gap_before = self.gaps.has_open_gap
        self.gaps.mark_block_seen(block_number)
        if had_gap_before and not self.gaps.has_open_gap:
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


# R19-RU: Chainstack does not publish a per-filter topics-list length limit
# (as of this task); this default is this project's own conservative,
# CONFIGURABLE cap (see tools/shadow/runner.py's --max-topics-per-filter),
# not a verified vendor number -- chunking below this size is always safe
# (it only ever means "one more subscription/getLogs call"), so erring low
# is the safe direction if the real limit turns out to be smaller.
DEFAULT_MAX_TOPICS_PER_FILTER = 500


def build_v2v3_log_filter(addresses: Sequence[str], topics0: Sequence[str]) -> Dict[str, Any]:
    """R19-RU: the V2/V3-only half of the split subscription -- filtered by
    each pool's own contract address, topics[0] = the Sync/Swap/Mint/Burn
    event set already in use (tools/shadow/runner.py's SUBSCRIBE_TOPICS_V2V3
    /LOCALQUOTE_EXTRA_TOPICS). No topics[1] -- unlike V4, a V2/V3 pool IS its
    own address, so the address filter alone already scopes it."""
    return {"address": list(addresses), "topics": [list(topics0)]}


def build_v4_poolid_filters(
    pool_ids: Sequence[str],
    pool_manager_address: str,
    topics0: Sequence[str],
    max_topics_per_filter: int = DEFAULT_MAX_TOPICS_PER_FILTER,
) -> List[Dict[str, Any]]:
    """
    R19-RU: the V4-only half of the split subscription -- address is ALWAYS
    just [pool_manager_address] (V4 has one singleton contract, never a
    per-pool address), topics[0] = the V4 event set in use (Swap, and
    ModifyLiquidity when quote_mode wires it -- see
    tools/shadow/runner.py), topics[1] = the watched pool_id list (verified
    against tools.radar_full_scanner.decode_v4_swap_log and
    tools.shadow.local_state's ModifyLiquidity decode: PoolId is indexed
    topic1 on BOTH events). THIS topics[1] restriction is the entire R19-RU
    RU saving over the pre-existing "subscribe the whole PoolManager, filter
    logs_skipped_unknown_pool client-side" behavior (R19-RU field evidence:
    40% of a 90s Ohio capture's ws_log_push volume was exactly this
    wholesale-subscription waste).

    Returns a LIST of filter dicts, never a single dict, because a very
    large pool_id list is chunked into multiple filters of at most
    `max_topics_per_filter` pool_ids each (each filter becomes its own
    eth_subscribe/getLogs call -- see WsFeedRunner's extra_filters) --
    Chainstack's own actual per-filter topics-list limit is not published
    (see DEFAULT_MAX_TOPICS_PER_FILTER's own comment), so this is a
    configurable safety margin, not a verified vendor number. Returns []
    (no filter at all, not a filter with an empty topics[1] -- whose match
    semantics across providers are not something this task verifies) when
    `pool_ids` is empty, i.e. the watchlist currently has no V4 pools at
    all -- callers must skip subscribing/backfilling this filter entirely
    in that case (see WsFeedRunner.extra_filters / runner.py's wiring)."""
    ids = [str(pid).lower() for pid in pool_ids]
    if not ids:
        return []
    filters: List[Dict[str, Any]] = []
    for i in range(0, len(ids), max_topics_per_filter):
        chunk = ids[i : i + max_topics_per_filter]
        filters.append({"address": [pool_manager_address], "topics": [list(topics0), chunk]})
    return filters


class SubscribeAckError(Exception):
    """R20-S3FIX: an eth_subscribe ack wait hit its time or buffer bound
    (WsFeedRunner._await_subscribe_ack). Caught by run_forever's generic
    receive-loop handler like any other connection failure -> reconnect."""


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
        ru_meter: Optional[Any] = None,
        extra_filters: Optional[Sequence[Dict[str, Any]]] = None,
        pipeline: Optional[Any] = None,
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
        # R19-RU: additional {"address": [...], "topics": [[...], ...]} log
        # filters, each subscribed via its OWN eth_subscribe call over this
        # SAME WS connection (JSON-RPC pubsub multiplexes multiple
        # subscriptions on one socket -- frames are routed back by matching
        # params.subscription against each call's own ack'd id, same
        # mechanism the pre-existing logs/newHeads split already used). Used
        # by tools/shadow/runner.py to add the V4 poolId-scoped filter(s)
        # from build_v4_poolid_filters ALONGSIDE the base
        # watch_addresses/topics filter (now V2/V3-only in that wiring) --
        # every filter here, and the base one, is treated identically by
        # on_log (it does not matter which filter produced a given log) and
        # is ALSO applied on the reconnect-path getLogs backfill (see
        # _all_filters/_fallback_get_logs_step), so a backfill after a
        # disconnect can never silently skip a filter the live subscription
        # was watching. Empty by default -- every pre-existing caller/test
        # (single base filter only) is unaffected.
        self.extra_filters: List[Dict[str, Any]] = list(extra_filters) if extra_filters else []
        # R18-C3: optional tools.shadow.ru_meter.RuMeter -- records ws_log_push
        # / ws_new_head_push / eth_getLogs / eth_blockNumber calls this
        # runner makes, so a run's ru_meter.jsonl reflects the WS layer's own
        # RU spend too, not just the pipeline's eth_call/eth_getTransactionByHash.
        self.ru_meter = ru_meter
        # R20-ENGPREP: optional pipeline reference for injecting asyncio event loop
        self.pipeline = pipeline
        # R18-C3 (H3): the previously-swallowed `except Exception:` around
        # the receive loop is now logged and counted by exception TYPE.
        self.exceptions_by_type: Dict[str, int] = {}
        # R17-SHADOW-FEEDCLOCK: per-subscription WS PUSH counters, so a run's
        # final summary can report actual Chainstack RU usage (1 RU per WS
        # push on the free plan) -- previously unmeasured. Counts only
        # `eth_subscription` frames actually routed to a callback (matches
        # RU-billed pushes); frames with result=None are not counted (not a
        # billed content push).
        self.logs_message_count = 0
        self.new_head_message_count = 0
        # R18-C3: reconnect-path getLogs backfill outcomes (see run_forever's
        # except-block) -- a FAILED backfill must never be treated as if the
        # gap had been filled (H3 point 2).
        self.reconnect_backfills_ok = 0
        self.reconnect_backfills_failed = 0
        # R20-S3FIX: WS subscribe-ack diagnostics. The S2b live shadow session
        # had 598 V4 pools subscribed yet ZERO V4 frames were ever routed: the
        # subscribe loop took "the next frame" as each ack, so a push from an
        # already-live earlier subscription (20+/s) could be mistaken for a
        # later filter's ack, the real ack was then dropped by the main loop,
        # and that subscription's id never reached known_logs_sub_ids -- its
        # frames were silently discarded by the unknown-sub_id branch. Acks are
        # now matched by JSON-RPC request id (see _await_subscribe_ack) and
        # these counters make any recurrence VISIBLE in run_summary.json.
        #  - ws_pushes_by_sub: every eth_subscription frame with a non-null
        #    result, keyed by a STABLE role label ("logs[0]" = base filter,
        #    "logs[i]" = i-th extra filter, "newHeads", "unknown:<id>"), never
        #    the raw sub id (ids change on every reconnect). Distinct keys are
        #    capped at MAX_WS_PUSH_LABELS, overflow goes to "__other__".
        #  - unknown_sub_id_frames_dropped: frames discarded because their
        #    subscription id matched none of this connection's logs/newHeads acks.
        #  - subscribe_ack_errors: eth_subscribe acks that carried a JSON-RPC
        #    error (or no usable result), by role label; samples keeps the first
        #    few raw error objects for the post-mortem.
        #  - ack_wait_pushes_buffered/replayed: pushes that arrived while still
        #    waiting for a later subscription's ack (the race above) and were
        #    replayed through the normal routing path afterwards.
        self.ws_pushes_by_sub: Dict[str, int] = {}
        self.unknown_sub_id_frames_dropped = 0
        self.subscribe_ack_errors: Dict[str, int] = {}
        self.subscribe_ack_error_samples: List[str] = []
        self.ack_wait_pushes_buffered = 0
        self.ack_wait_pushes_replayed = 0
        self.logs_sub_ids_expected = 0
        self.logs_sub_ids_acked = 0
        # R20-FEEDOBS: pushes by pool (bounded at MAX_POOL_PUSH_KEYS distinct keys)
        self.ws_pushes_by_pool: Dict[str, int] = {}

    MAX_WS_PUSH_LABELS = 50
    MAX_ACK_ERROR_SAMPLES = 5
    # R20-FEEDOBS: bounds on pool push tracking and summary report
    MAX_POOL_PUSH_KEYS = 5000
    MAX_POOL_PUSH_TOP_REPORT = 500
    # R20-S3FIX: bounds on one subscribe-ack wait (see _await_subscribe_ack).
    ACK_WAIT_TIMEOUT_SECONDS = 10.0
    MAX_PENDING_PUSHES = 5000
    # R20-LOOPSTALL: the getLogs backfill's per-log on_log path yields to the
    # event loop once every this many logs (see _fallback_get_logs_step_async).
    BACKFILL_YIELD_EVERY = 50

    def _count_push(self, label: str) -> None:
        if label not in self.ws_pushes_by_sub and len(self.ws_pushes_by_sub) >= self.MAX_WS_PUSH_LABELS:
            label = "__other__"
        self.ws_pushes_by_sub[label] = self.ws_pushes_by_sub.get(label, 0) + 1

    def _extract_pool_key(self, log: Dict[str, Any]) -> str:
        """R20-FEEDOBS: extracts pool identifier from a log dict.
        For V4 PoolManager, format is f"{manager_addr}:{pool_id}".
        For V2/V3, format is pool address (lowercase)."""
        raw_addr = log.get("address")
        if not isinstance(raw_addr, str):
            return "unknown"
        addr = raw_addr.lower()
        is_v4 = (addr == V4_POOL_MANAGER_ADDRESS.lower())
        if self.v4_pool_manager_address is not None and addr == self.v4_pool_manager_address.lower():
            is_v4 = True
        if is_v4:
            topics = log.get("topics")
            if isinstance(topics, list) and len(topics) > 1 and isinstance(topics[1], str):
                return f"{addr}:{topics[1].lower()}"
        return addr

    def _count_pool_push(self, log: Dict[str, Any]) -> None:
        """R20-FEEDOBS: increments push count for the pool identified by log.
        Bounded at MAX_POOL_PUSH_KEYS (5000) distinct keys, overflowing to __other__."""
        key = self._extract_pool_key(log)
        if key not in self.ws_pushes_by_pool and len(self.ws_pushes_by_pool) >= self.MAX_POOL_PUSH_KEYS:
            key = "__other__"
        self.ws_pushes_by_pool[key] = self.ws_pushes_by_pool.get(key, 0) + 1

    def pool_pushes_summary(self) -> Dict[str, Any]:
        """R20-FEEDOBS: returns summary of pushes by pool for run_summary.json.
        Truncated to top 500 pools descending, with total pushes and unique keys."""
        total_pushes = sum(self.ws_pushes_by_pool.values())
        total_keys = len(self.ws_pushes_by_pool)
        sorted_pairs = sorted(self.ws_pushes_by_pool.items(), key=lambda kv: kv[1], reverse=True)
        top_pools = dict(sorted_pairs[: self.MAX_POOL_PUSH_TOP_REPORT])
        return {
            "total_pushes": total_pushes,
            "total_keys": total_keys,
            "top_pools": top_pools,
        }

    def diagnostics(self) -> Dict[str, Any]:
        """R20-S3FIX: JSON-serialisable subscribe/routing diagnostics for
        run_summary.json (runner.py adds it under the "ws_feed" key)."""
        return {
            "logs_sub_ids_expected": self.logs_sub_ids_expected,
            "logs_sub_ids_acked": self.logs_sub_ids_acked,
            "ws_pushes_by_sub": dict(self.ws_pushes_by_sub),
            "unknown_sub_id_frames_dropped": self.unknown_sub_id_frames_dropped,
            "subscribe_ack_errors": dict(self.subscribe_ack_errors),
            "subscribe_ack_error_samples": list(self.subscribe_ack_error_samples),
            "ack_wait_pushes_buffered": self.ack_wait_pushes_buffered,
            "ack_wait_pushes_replayed": self.ack_wait_pushes_replayed,
        }

    @property
    def message_counts(self) -> Dict[str, int]:
        return {"logs": self.logs_message_count, "newHeads": self.new_head_message_count}

    def health(self) -> "FeedHealth":
        """Q1 re-verify fix: the small, explicit interface runner.py wires
        into tools/shadow/pipeline.py's SignalPipeline.set_feed_health_check
        -- delegates entirely to self.controller.health()."""
        return self.controller.health()

    def _all_filters(self) -> List[Dict[str, Any]]:
        """R19-RU: the base (watch_addresses + v4_pool_manager_address,
        topics) filter PLUS every extra_filters entry -- the full set of
        {"address", "topics"} filters this runner subscribes to AND
        backfills via getLogs. With extra_filters empty (every pre-existing
        caller), this is exactly the single base filter, unchanged from
        before this task."""
        base = build_eth_subscribe_params(self.watch_addresses, self.v4_pool_manager_address, self.topics)[1]
        return [base] + list(self.extra_filters)

    def _fallback_get_logs_step(self, from_block: int, to_block: int) -> Tuple[int, bool]:
        """One eth_getLogs backfill PASS, covering EVERY filter in
        _all_filters() (one eth_getLogs call per filter -- a single
        eth_getLogs call cannot express "OR" across two different address
        lists with different topics[1] restrictions, which is exactly the
        V2/V3-vs-V4-poolIds split R19-RU introduces). Returns
        (logs_applied, ok) -- `ok` is False if ANY filter's call fails
        (HTTP/JSON-RPC error); the caller (run_forever's reconnect path)
        must NOT advance its tracked 'last confirmed block' when ok is
        False (R18-C3/H3 point 2: a failed backfill must never be silently
        marked as having filled the gap) -- a partial success (some filters
        applied before one failed) still reports ok=False so the WHOLE
        range is retried next time, never just the failed filter's share of
        it, keeping this method's contract simple (one outcome for the
        whole backfill attempt).

        Synchronous variant (never yields to an event loop); run_forever's
        reconnect path uses _fallback_get_logs_step_async, which is
        behaviorally identical apart from yielding."""
        guard_rpc_method("eth_getLogs")
        applied = 0
        for filt in self._all_filters():
            ok, logs = self._get_logs_one_filter(filt, from_block, to_block)
            if not ok:
                return applied, False
            for log in logs:
                self.on_log(log, time.monotonic_ns())
                applied += 1
        return applied, True

    def _get_logs_one_filter(self, filt: Dict[str, Any], from_block: int, to_block: int) -> Tuple[bool, List[Any]]:
        params = [
            {
                "fromBlock": hex(from_block),
                "toBlock": hex(to_block),
                "address": filt["address"],
                "topics": filt["topics"],
            }
        ]
        # R20-RPS: runs on the event-loop thread (reconnect backfill) -> priority "side", NEVER waits
        # (no token = overdraft + count, not a blocking sleep).
        res = call_with_priority(self.http_client, "eth_getLogs", params, PRIORITY_SIDE, block=False)
        if self.ru_meter is not None:
            self.ru_meter.record("eth_getLogs")
        if not res.get("ok"):
            return False, []
        return True, list(res.get("result") or [])

    async def _fallback_get_logs_step_async(self, from_block: int, to_block: int) -> Tuple[int, bool]:
        """R20-LOOPSTALL: same contract/RPC calls/RU accounting as
        _fallback_get_logs_step, but yields to the event loop every
        BACKFILL_YIELD_EVERY logs applied through on_log -- a large backfill
        used to run its whole per-log on_log burst with no yield point,
        starving the sequencer-feed coroutine sharing this loop."""
        guard_rpc_method("eth_getLogs")
        applied = 0
        for filt in self._all_filters():
            ok, logs = self._get_logs_one_filter(filt, from_block, to_block)
            if not ok:
                return applied, False
            for log in logs:
                self.on_log(log, time.monotonic_ns())
                applied += 1
                if applied % self.BACKFILL_YIELD_EVERY == 0:
                    await yield_to_loop()
        return applied, True

    async def run_forever(self, max_runtime_seconds: Optional[float] = None) -> None:
        """
        Lazily imports `websockets` -- kept out of module scope so importing
        tools.shadow.ws_feed for its pure GapTracker/FeedController pieces
        never requires the dependency to be installed.
        """
        import websockets  # noqa: local import by design, see class docstring

        if self.pipeline is not None and hasattr(self.pipeline, "set_event_loop"):
            try:
                self.pipeline.set_event_loop(asyncio.get_running_loop())
            except Exception:
                pass

        start = time.monotonic()

        def _deadline_hit() -> bool:
            return max_runtime_seconds is not None and (time.monotonic() - start) >= max_runtime_seconds

        while not _deadline_hit():
            try:
                async with websockets.connect(
                    self.ws_url, ping_interval=PING_INTERVAL_SECONDS, ping_timeout=PING_TIMEOUT_SECONDS,
                ) as ws:
                    # R19-RU: one eth_subscribe("logs", filter) call PER
                    # filter in _all_filters() (base + extra_filters),
                    # multiplexed on this same WS connection -- frames from
                    # ANY of them are routed to on_log identically (see
                    # known_logs_sub_ids below); it never matters to on_log
                    # which filter produced a given log.
                    next_req_id = 1
                    logs_sub_ids: List[Any] = []
                    # R20-S3FIX: pushes that arrive while we are still waiting
                    # for a later subscription's ack are buffered here (never
                    # dropped, never mistaken for an ack) and replayed below.
                    pending_pushes: List[Dict[str, Any]] = []
                    sub_labels: Dict[Any, str] = {}
                    for idx, filt in enumerate(self._all_filters()):
                        guard_rpc_method("eth_subscribe")
                        await ws.send(json.dumps({
                            "jsonrpc": "2.0", "id": next_req_id, "method": "eth_subscribe",
                            "params": ["logs", filt],
                        }))
                        sid = await self._await_subscribe_ack(ws, next_req_id, f"logs[{idx}]", pending_pushes)
                        logs_sub_ids.append(sid)
                        if sid is not None:
                            sub_labels[sid] = f"logs[{idx}]"
                        next_req_id += 1
                    # A malformed/atypical provider ack (result missing/None)
                    # falls back to "assume every non-newHeads frame is a
                    # logs frame" -- same fallback the pre-R19-RU single-
                    # filter code already had.
                    known_logs_sub_ids = {sid for sid in logs_sub_ids if sid is not None}
                    self.logs_sub_ids_expected = len(logs_sub_ids)
                    self.logs_sub_ids_acked = len(known_logs_sub_ids)
                    if self.logs_sub_ids_acked != self.logs_sub_ids_expected:
                        logger.warning(
                            "shadow ws_feed: logs subscription ids acked=%d != expected=%d -- some filters "
                            "(likely the V4 poolId ones) are NOT delivering frames; see run_summary "
                            "ws_feed.subscribe_ack_errors", self.logs_sub_ids_acked, self.logs_sub_ids_expected,
                        )
                    else:
                        logger.info(
                            "shadow ws_feed: logs subscription ids acked=%d expected=%d",
                            self.logs_sub_ids_acked, self.logs_sub_ids_expected,
                        )

                    new_head_sub_id = None
                    if self.on_new_head is not None:
                        guard_rpc_method("eth_subscribe")
                        await ws.send(json.dumps({
                            "jsonrpc": "2.0", "id": next_req_id, "method": "eth_subscribe", "params": ["newHeads"],
                        }))
                        new_head_sub_id = await self._await_subscribe_ack(ws, next_req_id, "newHeads", pending_pushes)
                        if new_head_sub_id is not None:
                            sub_labels[new_head_sub_id] = "newHeads"
                        next_req_id += 1

                    # R20-S3FIX: replay the pushes buffered during the ack waits
                    # through the exact same routing path as live frames.
                    for buffered in pending_pushes:
                        self.ack_wait_pushes_replayed += 1
                        self._route_push_frame(buffered, known_logs_sub_ids, new_head_sub_id, sub_labels)
                        # R20-LOOPSTALL: a replayed buffer (up to MAX_PENDING_PUSHES
                        # frames) is a same-loop burst like any other -- yield per frame.
                        await yield_to_loop()
                    pending_pushes = []

                    self.controller.on_ws_connected()

                    while not _deadline_hit():
                        raw = await ws.recv()
                        frame = json.loads(raw)
                        self._route_push_frame(frame, known_logs_sub_ids, new_head_sub_id, sub_labels)
                        # R20-LOOPSTALL: ws.recv() does NOT yield to the event loop
                        # when its buffer already holds a frame, and on_log
                        # (pipeline.handle_log) is synchronous CPU work -- so a burst of
                        # buffered frames used to run back-to-back with no yield point,
                        # starving the sequencer-feed coroutine on this same loop
                        # (feed_head fell behind -> FEED_STALLED_LAG). Yield once per frame.
                        await yield_to_loop()
            except Exception as e:
                self.exceptions_by_type[type(e).__name__] = self.exceptions_by_type.get(type(e).__name__, 0) + 1
                logger.warning(
                    "shadow ws_feed: WS receive loop raised %s: %s -- reconnecting", type(e).__name__, e
                )
                self.controller.on_ws_disconnected()
                backoff = self.controller.reconnect_backoff_seconds()
                # R18-C3 (H3): backfill ONLY here -- around a genuine WS
                # disconnect/reconnect, where events could actually have been
                # missed while the connection was down (point 1 of the H3
                # fix). A FAILED getLogs call must NOT advance
                # last_confirmed_block (point 2) -- the same range is simply
                # retried on the next backoff/reconnect iteration.
                if self.controller.gaps.last_confirmed_block is not None:
                    latest = self._fetch_latest_block_number()
                    if latest is not None and latest > self.controller.gaps.last_confirmed_block:
                        from_block = self.controller.gaps.last_confirmed_block + 1
                        _applied, ok = await self._fallback_get_logs_step_async(from_block, latest)
                        if ok:
                            self.controller.gaps.last_confirmed_block = latest
                            self.controller.has_unresolved_data_gap = False
                            self.reconnect_backfills_ok += 1
                        else:
                            self.controller.has_unresolved_data_gap = True
                            self.reconnect_backfills_failed += 1
                            logger.warning(
                                "shadow ws_feed: reconnect getLogs backfill [%s, %s] FAILED -- "
                                "gap NOT marked filled, will retry (has_unresolved_data_gap=True "
                                "until a later backfill for this gap succeeds)", from_block, latest,
                            )
                await asyncio.sleep(backoff)

    def _record_ack_error(self, label: str, detail: str) -> None:
        self.subscribe_ack_errors[label] = self.subscribe_ack_errors.get(label, 0) + 1
        if len(self.subscribe_ack_error_samples) < self.MAX_ACK_ERROR_SAMPLES:
            self.subscribe_ack_error_samples.append(f"{label}: {detail}"[:300])

    async def _await_subscribe_ack(
        self, ws: Any, req_id: int, label: str, pending_pushes: List[Dict[str, Any]],
    ) -> Any:
        """R20-S3FIX: waits for the JSON-RPC response to eth_subscribe request
        `req_id` and returns its subscription id (None if the ack carried an
        error / no usable result -- counted in subscribe_ack_errors and logged,
        never silent). While waiting, `method == "eth_subscription"` pushes from
        subscriptions that are already live are appended to `pending_pushes`
        for replay; any other frame with a non-matching id is ignored. The id is
        compared as str (a provider may echo a string id). A response frame with
        NO id at all is accepted as the ack (the legacy behavior, kept for
        atypical providers).

        The wait is BOUNDED: at most ACK_WAIT_TIMEOUT_SECONDS in total, and at
        most MAX_PENDING_PUSHES buffered pushes. Either limit being hit is
        counted in subscribe_ack_errors, logged at WARNING, and raised as
        SubscribeAckError -- run_forever's existing except-block then takes the
        normal reconnect path (never an endless wait / unbounded buffer)."""
        deadline = time.monotonic() + self.ACK_WAIT_TIMEOUT_SECONDS
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise self._ack_failure(label, req_id, f"ack timeout after {self.ACK_WAIT_TIMEOUT_SECONDS}s")
            try:
                raw = await asyncio.wait_for(ws.recv(), timeout=remaining)
            except asyncio.TimeoutError:
                raise self._ack_failure(label, req_id, f"ack timeout after {self.ACK_WAIT_TIMEOUT_SECONDS}s") from None
            frame = json.loads(raw)
            if not isinstance(frame, dict):
                continue
            if frame.get("method") == "eth_subscription":
                if len(pending_pushes) >= self.MAX_PENDING_PUSHES:
                    raise self._ack_failure(
                        label, req_id, f"pending push buffer exceeded {self.MAX_PENDING_PUSHES} while waiting for ack",
                    )
                self.ack_wait_pushes_buffered += 1
                pending_pushes.append(frame)
                continue
            if frame.get("id") is not None and str(frame.get("id")) != str(req_id):
                continue
            break
        sid = frame.get("result")
        if frame.get("error") is not None or sid is None:
            err = frame.get("error")
            self._record_ack_error(label, json.dumps(err, default=str))
            logger.warning(
                "shadow ws_feed: eth_subscribe ack for %s (request id %s) had no subscription id "
                "(error=%r) -- this subscription will deliver NO frames", label, req_id, err,
            )
            return None
        return sid

    def _ack_failure(self, label: str, req_id: int, detail: str) -> "SubscribeAckError":
        self._record_ack_error(label, detail)
        logger.warning(
            "shadow ws_feed: eth_subscribe ack for %s (request id %s) failed: %s -- dropping the connection "
            "and reconnecting", label, req_id, detail,
        )
        return SubscribeAckError(f"{label} (request id {req_id}): {detail}")

    def _route_push_frame(
        self, frame: Dict[str, Any], known_logs_sub_ids: Any, new_head_sub_id: Any, sub_labels: Dict[Any, str],
    ) -> None:
        """One eth_subscription frame -> on_log / on_new_head (extracted
        verbatim from run_forever's receive loop in R20-S3FIX so the frames
        buffered during subscribe-ack waits take the identical path)."""
        params = frame.get("params") or {}
        sub_id = params.get("subscription")
        result = params.get("result")
        if result is None:
            return

        if new_head_sub_id is not None and sub_id == new_head_sub_id:
            # newHeads result is a block header dict, not a log.
            self._count_push("newHeads")
            self.new_head_message_count += 1
            if self.ru_meter is not None:
                self.ru_meter.record("ws_new_head_push")
            head_block = _hex_to_int(result.get("number"))
            if head_block is not None:
                self.on_new_head(head_block, time.monotonic_ns())
            return

        # Anything else is treated as a logs-subscription frame
        # (matches by sub_id against ANY of this connection's
        # logs subscriptions; falls back to "assume logs" when
        # every ack's own result came back None, which only a
        # malformed/atypical provider ack would cause).
        if known_logs_sub_ids and sub_id is not None and sub_id not in known_logs_sub_ids:
            # R20-S3FIX: no longer silent.
            self._count_push(f"unknown:{sub_id}")
            self.unknown_sub_id_frames_dropped += 1
            return
        self._count_push(sub_labels.get(sub_id, "logs[?]"))
        self.logs_message_count += 1
        if self.ru_meter is not None:
            self.ru_meter.record("ws_log_push")
        log = result
        if isinstance(log, dict):
            self._count_pool_push(log)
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
            # R18-C3 (H3): no more per-frame gap detection or
            # synchronous getLogs backfill here -- a
            # non-contiguous jump between two FILTERED log
            # frames is normal (most blocks touch no watched
            # pool), not evidence of a missed event. Only
            # remembers the tip for the reconnect path below.
            self.controller.note_live_block(block_number)

    def _fetch_latest_block_number(self) -> Optional[int]:
        guard_rpc_method("eth_blockNumber")
        # R20-RPS: event-loop thread -> priority "side", never waits.
        res = call_with_priority(self.http_client, "eth_blockNumber", [], PRIORITY_SIDE, block=False)
        if self.ru_meter is not None:
            self.ru_meter.record("eth_blockNumber")
        if not res.get("ok"):
            return None
        try:
            return int(res["result"], 16)
        except (TypeError, ValueError, KeyError):
            return None
