#!/usr/bin/env python3
"""
tools/shadow/pipeline.py -- R16-SHADOW0: the single "one decoded log in ->
zero or one ShadowOrder out" pipeline shared BYTE-FOR-BYTE by
tools/shadow/runner.py (live) and tools/shadow/replay.py (replay), so the two
modes are comparable by construction rather than by two hand-synced
implementations drifting apart.

Pipeline per log: PoolStateStore.update_from_log -> for every other pool
sharing the same token pair, detect.judge_pair -> on a signal,
quote.quote_signal (real eth_call, CU-budget gated) -> sizing.compute_net_profit_usd
-> on a net profit above threshold, calldata.build_exec_sim_arb_v4_calldata ->
ShadowOrder written via AtomicRotatingJsonlWriter.

R16-SHADOW-OHIO (2026-09-26): adds IN-PROCESS, STREAMING reconciliation --
built after a live deployment found that a POST-HOC reconcile (querying
eth_getLogs for a historical range after the fact) does not work against a
free-tier Chainstack endpoint, which only serves eth_getLogs for ranges
within roughly the last ~100-140 blocks of the current chain head, no matter
how the query is chunked. This pipeline already receives every relevant log
live over the WS feed as it happens; the fix is to react to it then, not
re-ask for it later:

  - Every ShadowOrder written also registers a ClosingWatch for its
    (pool_cheap, pool_expensive) pair.
  - Every subsequent log this pipeline processes for either pool re-checks
    every open ClosingWatch on that pair: the FIRST log (in the log's own
    arrival order, i.e. real time) whose gap_bps drops back to or below
    hurdle_bps is the closing event -- recorded with its real blockNumber /
    transactionHash / transactionIndex / logIndex, this process's own local
    receipt time, and (best-effort, via one eth_getTransactionByHash -- we
    are always well within Chainstack's recent-data window at this point,
    since this fires within moments of the log arriving) the closing tx's
    sender.
  - A BlockLocalTimeTable records this process's own first-observed wall-
    clock time for every block number it learns about, from EITHER a log's
    blockNumber OR (if the runner wires up ws_feed.py's newHeads
    subscription) every newHeads frame -- so a block that produced no
    watched-pool log still gets a local arrival time, keeping the table
    dense. Used to convert order.planned_submit_at_utc (a wall-clock
    instant) into "the block our tx would have landed in": the first known
    block whose local arrival time is >= planned_submit_at_utc.
  - Verdict: closing_block > our estimated submit block -> WIN (we would
    already have been submitted/included before the gap closed); earlier ->
    LOSE; same block -> TIE (same-block ordering is not decidable from logs
    alone). No closing event within --closing-horizon-blocks of the order's
    target_block -> STILL_OPEN.

Every one of these records is written to its own JSONL file (never mutating
the existing shadow_orders.jsonl / ShadowOrder schema), so tools/shadow's
existing "never signs, never broadcasts" contract and safety.py's static
scan cover this new code exactly like every other module in the package --
SAFETY-DOC: this file makes no signing or broadcast call of any kind (not even eth_sendRawTransaction) -- only (optionally) eth_getTransactionByHash.
"""
from __future__ import annotations

import json
import logging
import os
import queue
import re
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.alchemy_audit_client import CU_WEIGHTS  # noqa: E402
from tools.live.governor import Governor  # noqa: E402
from tools.radar_full_scanner import USDC_ADDR, USDG_ADDR, WETH_ADDR, normalize_token_addr  # noqa: E402
from tools.shadow.amm_state import PoolState, PoolStateStore  # noqa: E402
from tools.shadow.calldata import build_exec_sim_arb_v4_calldata  # noqa: E402
from tools.shadow.detect import judge_pair  # noqa: E402
from tools.shadow.local_quote import local_quote_signal  # noqa: E402
from tools.shadow.local_state import LocalStateStore  # noqa: E402
from tools.shadow.quote import DEFAULT_MEDIAN_GAS_USED, QuoteResult, quote_signal  # noqa: E402
from tools.shadow.ru_meter import RuBudget, RuMeter  # noqa: E402
from tools.shadow.safety import guard_rpc_method  # noqa: E402
from tools.shadow.shadow_order import AtomicRotatingJsonlWriter, ShadowOrder  # noqa: E402
from tools.shadow.sizing import compute_net_profit_usd, default_flashloan_caps_wei  # noqa: E402
from tools.shadow.ws_feed import PING_INTERVAL_SECONDS, PING_TIMEOUT_SECONDS, FeedHealth  # noqa: E402

# Dispatcher hardening (post Q1 re-verify): a SILENT WS death (socket dies
# without a clean close) is only detected once websockets' ping/pong
# watchdog gives up, i.e. up to PING_INTERVAL_SECONDS + PING_TIMEOUT_SECONDS
# after the last real traffic -- during that window on_ws_disconnected() has
# NOT been called yet, so FeedHealth still reports WS_LIVE/healthy even
# though the connection is already dead. log_stall_seconds must exceed that
# window with margin, or the sweep's log-clock-stall fallback (see
# PipelineConfig.log_stall_seconds / SignalPipeline._effective_sweep_clock)
# could fire during a silent-death window FeedHealth hasn't caught up to
# yet. 3x the ping watchdog's own worst case -- generous margin, still a
# small fraction of a typical --closing-horizon-blocks window (~60s of RH
# chain time at the default 600 blocks).
DEFAULT_LOG_STALL_SECONDS = float(PING_INTERVAL_SECONDS + PING_TIMEOUT_SECONDS) * 3

# R16-LOCALQUOTE: valid --quote-mode values. "rpc" (default) is BYTE-FOR-BYTE
# the pre-R16-LOCALQUOTE behavior -- every eth_call quote path, cost, and
# ShadowOrder field is unchanged unless a caller explicitly opts into "local"
# or "local+verify" (see tools/shadow/runner.py / replay.py --quote-mode).
QUOTE_MODES = ("rpc", "local", "local+verify")

# R17-SHADOW-403-FIX: valid --quote-block-ref-mode values, forwarded to
# tools.shadow.quote.quote_signal's block_ref_mode -- see that function's
# build_eth_call_block_ref() docstring for the full root-cause writeup.
# "hash" is the default (byte-for-byte pre-R17 behavior, required by
# tools/shadow/replay.py's archive-capable AlchemyAuditClient path for exact
# historical-fork determinism); tools/shadow/runner.py's live entrypoint
# passes "number" by default, since the free-tier Chainstack provider it
# talks to rejects any blockHash-referenced eth_call as an archive request.
QUOTE_BLOCK_REF_MODES = ("hash", "number")

# Ohio-measured baseline (R16-SHADOW-OHIO review, 2026-09-26): the official
# RH-chain RPC's own eth_blockNumber round-trip p50 from this VPS was 19.1ms
# (~10ms one way); +2ms is an ASSUMED signing cost (this pipeline never
# actually signs, so this term has no real measurement behind it -- it is a
# deliberately small, clearly-labeled placeholder for "how long producing a
# signature would plausibly take", not a Chainstack-path measurement). This
# REPLACES the previous flat 250ms default; still overridable via
# --submit-latency-ms.
SUBMIT_LATENCY_MS_OHIO_DEFAULT = 12.0
DEFAULT_CLOSING_HORIZON_BLOCKS = 600  # ~60s of RH chain time (~0.1s/block)

# R16-OHIO-DIAG: patterns matched against tools.shadow.quote.QuoteResult.reason
# to build a stable classification bucket -- see PipelineStats.quote_fail_reasons.
_HTTP_STATUS_RE = re.compile(r"^HTTP (\d+)$")
_JSONRPC_CODE_RE = re.compile(r"'code':\s*(-?\d+)")
_REVERT_DATA_RE = re.compile(r"'data':\s*'(0x[0-9a-fA-F]{8,})'")


def classify_quote_fail_reason(reason: str) -> str:
    """
    Turns one QuoteResult.reason string into a STABLE bucket label, so
    PipelineStats.quote_fail_reasons can be summed/reported without an
    unbounded cardinality explosion (a raw error message often embeds a
    timestamp, nonce, or exact revert argument that would make every
    occurrence its own bucket).

    Buckets (in priority order once reason.startswith("ETH_CALL_FAILED:")):
      - "ETH_CALL_FAILED:HTTP_<code>"        -- provider.py's HTTPError path
      - "ETH_CALL_FAILED:CONNECTION_ERROR"   -- provider.py's URLError/timeout path
      - "ETH_CALL_REVERT_SELECTOR:0x........" -- a JSON-RPC error carrying
        revert `data`: the first 4 bytes (the Solidity custom-error/require
        selector) are kept, the rest of the revert payload is dropped (it
        can be argument-specific and unbounded).
      - "ETH_CALL_FAILED:JSONRPC_<code>"     -- a JSON-RPC error with a
        `code` but no usable revert `data` (e.g. -32000 "historical state
        is not available", rate-limit errors that came back as a JSON-RPC
        error object rather than an HTTP status).
      - "ETH_CALL_FAILED:UNCLASSIFIED"       -- anything else (should stay
        rare; a growing count here means this classifier needs a new case,
        not that the underlying failures are somehow fine).
    Any OTHER reason (QUOTER_REVERT_OR_ZERO_SIZE, MISSING_ETH_PRICE,
    FLASHLOAN_CAP_TOO_LOW, UNPRICED_TOKEN_PAIR, ...) is bucketed by its own
    prefix (the text before the first ':', or the whole string if there is
    none) -- these are already stable, bounded labels quote.py/quote_leg
    define themselves.
    """
    if reason.startswith("ETH_CALL_FAILED:"):
        body = reason[len("ETH_CALL_FAILED:"):].strip()
        m_http = _HTTP_STATUS_RE.match(body)
        if m_http:
            return f"ETH_CALL_FAILED:HTTP_{m_http.group(1)}"
        if body.startswith("connection error"):
            return "ETH_CALL_FAILED:CONNECTION_ERROR"
        m_data = _REVERT_DATA_RE.search(body)
        if m_data:
            selector = m_data.group(1)[:10]  # "0x" + 8 hex chars = 4 bytes
            return f"ETH_CALL_REVERT_SELECTOR:{selector}"
        m_code = _JSONRPC_CODE_RE.search(body)
        if m_code:
            return f"ETH_CALL_FAILED:JSONRPC_{m_code.group(1)}"
        return "ETH_CALL_FAILED:UNCLASSIFIED"
    return reason.split(":", 1)[0]


def build_pair_index(watchlist: Dict[str, Dict[str, Any]]) -> Dict[Tuple[str, str], List[str]]:
    pair_to_pools: Dict[Tuple[str, str], List[str]] = {}
    for key, meta in watchlist.items():
        t0 = normalize_token_addr(meta["token0"])
        t1 = normalize_token_addr(meta["token1"])
        pair = (min(t0, t1), max(t0, t1))
        pair_to_pools.setdefault(pair, []).append(key)
    return pair_to_pools


def pair_is_priceable(pair: Tuple[str, str]) -> bool:
    """Mirrors tools.shadow.quote.quote_signal's own tok_quote resolution
    (USDG/USDC/WETH-or-nothing) EXACTLY, so a signal this returns False for
    is GUARANTEED to fail quote_signal with UNPRICED_TOKEN_PAIR and zero
    eth_call cost -- filtering it here before quotes_attempted is
    incremented (see _try_signal) stops it from inflating the eth_call
    failure rate with failures that were never attempted against the chain
    at all."""
    return USDG_ADDR in pair or USDC_ADDR in pair or WETH_ADDR in pair


def aggregate_closing_verdicts_by_event(records: List[Dict[str, Any]]) -> Dict[str, Any]:
    """
    R16-OHIO-DIAG (coordinator follow-up, 2026-09-26): the Ohio 2h window's
    8 written shadow orders resolved to 8 per-ORDER closing verdicts, but 7
    of those 8 shared target_block=72555005 -- SignalPipeline.handle_log's
    own "check EVERY other pool sharing this pair" loop can register
    several ShadowOrders from ONE real-world triggering log (one per
    counterparty pool it crosses), so counting per-order WIN/LOSE/TIE over-
    counts how many INDEPENDENT market events were actually observed.

    Groups records by (target_block, sorted(pool_cheap, pool_expensive)) --
    same block AND same pool pair -- since two DIFFERENT pool pairs at the
    same block are still two independent events, only a shared block AND a
    shared pool pair indicate the same underlying opportunity. Returns both
    the original per-order tally (unchanged, for backward comparability)
    and the per-event tally (one verdict per group).

    A group whose orders disagree on verdict (should not normally happen --
    all orders sharing a target_block+pool-pair are resolved by the SAME
    closing-watch check against the SAME pool state) is counted via a
    fixed WIN > TIE > LOSE > STILL_OPEN priority and separately reported in
    mixed_verdict_events, rather than silently picking whichever the
    dict-iteration order happens to see first.
    """
    groups: Dict[Tuple[Any, Tuple[str, str]], List[Dict[str, Any]]] = {}
    per_order_counts: Dict[str, int] = {}
    for r in records:
        verdict = r.get("verdict")
        per_order_counts[verdict] = per_order_counts.get(verdict, 0) + 1
        key = (r.get("target_block"), tuple(sorted((r.get("pool_cheap", ""), r.get("pool_expensive", "")))))
        groups.setdefault(key, []).append(r)

    verdict_priority = {"WIN": 0, "TIE": 1, "LOSE": 2, "STILL_OPEN": 3}
    per_event_counts: Dict[str, int] = {}
    mixed_verdict_events = 0
    for grp in groups.values():
        verdicts = {r.get("verdict") for r in grp}
        if len(verdicts) > 1:
            mixed_verdict_events += 1
            rep = min(verdicts, key=lambda v: verdict_priority.get(v, 99))
        else:
            rep = grp[0].get("verdict")
        per_event_counts[rep] = per_event_counts.get(rep, 0) + 1

    return {
        "per_order_counts": per_order_counts,
        "per_event_counts": per_event_counts,
        "total_orders": len(records),
        "total_independent_events": len(groups),
        "mixed_verdict_events": mixed_verdict_events,
    }


def fee_bps_for(meta: Dict[str, Any]) -> float:
    fee = meta.get("fee", 0)
    if meta.get("is_v4") or meta.get("is_v3"):
        return fee / 100.0  # fee is in pips (e.g. 100 -> 1 bp), same convention tools.radar_full_scanner.scan_episodes uses
    return 30.0  # V2 default 30 bps, same convention scan_episodes uses


@dataclass
class PipelineConfig:
    min_pool_usd_volume: float = 1000.0
    max_excess_bps: Optional[float] = None
    min_net_profit_usd: float = 0.0
    submit_latency_ms: float = SUBMIT_LATENCY_MS_OHIO_DEFAULT
    eth_price_usd: Optional[float] = None
    base_fee_wei: Optional[int] = None
    flashloan_caps_wei: Dict[str, int] = field(default_factory=default_flashloan_caps_wei)
    cu_budget: Optional[int] = None  # None == unbounded (live mode has its own provider-side budget)
    run_mode: str = "live"
    run_id: str = "live"
    closing_horizon_blocks: int = DEFAULT_CLOSING_HORIZON_BLOCKS
    fetch_closing_tx_sender: bool = True
    # Q1 review fix (H4 follow-up): the log clock alone can STALL forever on
    # a genuinely quiet pool pair (no watched-pool log arrives at all, so
    # self.log_clock never advances) even though real wall-clock time and
    # the block-clock (feed_head) both keep moving -- a watch would then sit
    # open indefinitely, never swept, even well past any reasonable horizon.
    # If no log has been processed for more than log_stall_seconds AND the
    # async quote queue (if any) is empty -- i.e. there is no evidence of a
    # backlog this pipeline could be behind on -- _sweep_still_open falls
    # back to feed_head for that one check (also gated on FeedHealth, see
    # SignalPipeline.set_feed_health_check). None disables the fallback
    # entirely (sweep then relies solely on the log clock, the pre-fix
    # behavior for this specific gap). Default derived from, and must stay
    # greater than, ws_feed.py's PING_INTERVAL_SECONDS + PING_TIMEOUT_SECONDS
    # -- see DEFAULT_LOG_STALL_SECONDS's own comment.
    log_stall_seconds: Optional[float] = DEFAULT_LOG_STALL_SECONDS

    # R16-LOCALQUOTE (default "rpc" -- unchanged pre-existing behavior)
    quote_mode: str = "rpc"
    # R17-SHADOW-403-FIX (default "hash" -- unchanged pre-existing behavior)
    quote_block_ref_mode: str = "hash"
    local_state_refresh_interval_seconds: float = 300.0
    local_state_half_width_words: int = 8
    v2_fee_table: Optional[Dict[str, Any]] = None
    tax_probe_cache: Optional[Dict[str, Any]] = None

    # R18-C2 (H2): move blocking eth_call quoting off the caller's own
    # thread (the asyncio loop thread in live mode) into a bounded queue +
    # thread pool. Default False -- BYTE-FOR-BYTE unchanged synchronous
    # behavior (handle_log() quotes inline and returns the resulting
    # ShadowOrder(s) immediately), which is what every pre-existing test
    # that calls `orders = pipeline.handle_log(...)` and expects an
    # immediate result assumes. tools/shadow/runner.py (live) opts in by
    # default; tools/shadow/replay.py defaults to staying synchronous
    # (deterministic, single-pass) but exposes the same flag for the C2
    # validation scenario (a slow fake quote must not skew block-time
    # recording -- see tools/test_shadow_async_quoting.py).
    async_quoting: bool = False
    quote_queue_maxsize: int = 256
    quote_worker_threads: int = 4
    # R18-C2: at DEQUEUE time (not at detection time -- feed_head keeps
    # moving while a signal sits in the queue), if feed_head - signal.block
    # exceeds this, the signal is DROPPED rather than quoted (counted in
    # signals_dropped_stale, still appended to signals_jsonl_path if given)
    # -- an eth_call quoting a block this stale on a free-tier provider is
    # both wasted RU and headed for a 403 (see quote.py's R17-SHADOW-403-FIX
    # docstring on the provider's ~100-140 recent-block serving window).
    max_quote_lag_blocks: int = 3
    signals_jsonl_path: Optional[Path] = None

    # R18-C3: RU metering + hourly budget (Chainstack). See
    # tools/shadow/ru_meter.py -- CHAINSTACK_RU_WEIGHTS is a documented
    # ESTIMATE, not a billing guarantee. None disables the jsonl sink (unit
    # tests default to this); the live runner always sets a real path.
    ru_meter_out_path: Optional[Path] = None
    ru_meter_flush_interval_seconds: float = 60.0
    ru_budget_per_hour: Optional[int] = 80000


@dataclass
class PipelineStats:
    logs_applied: int = 0
    logs_skipped_unknown_pool: int = 0
    logs_skipped_undecodable: int = 0
    signals_detected: int = 0
    quotes_attempted: int = 0
    quotes_skipped_cu_budget: int = 0
    quotes_ok: int = 0
    quotes_failed: int = 0
    shadow_orders_written: int = 0
    cu_used: int = 0
    first_block: Optional[int] = None
    last_block: Optional[int] = None
    governor_allowed: int = 0
    governor_rejected: int = 0
    governor_would_allow_if_live: int = 0
    governor_stopped: int = 0
    # R16-SHADOW-OHIO in-process reconciliation counters
    closing_watches_registered: int = 0
    closing_watches_resolved_win: int = 0
    closing_watches_resolved_lose: int = 0
    closing_watches_resolved_tie: int = 0
    closing_watches_still_open: int = 0
    closing_tx_sender_lookups_ok: int = 0
    closing_tx_sender_lookups_failed: int = 0
    # R16-LOCALQUOTE
    quotes_local_ok: int = 0
    quotes_local_fallback_to_rpc: int = 0
    quotes_local_verify_attempted: int = 0
    quotes_local_verify_match: int = 0
    quotes_local_verify_mismatch: int = 0
    local_fallback_reasons: Dict[str, int] = field(default_factory=dict)
    mint_burn_modify_liquidity_logs_applied: int = 0
    # R18-C3 (H3): logs rejected by amm_state.PoolStateStore's (block,
    # logIndex) monotonic guard -- an older/duplicate log that arrived after
    # a newer one for the same pool (see amm_state.py:skipped_stale_out_of_order).
    logs_skipped_stale_out_of_order: int = 0
    # R18-C1 (H1/H4): STILL_OPEN reason buckets, kept separately from the
    # free-text `reason` string on the finalized closing record so a daily
    # report can sum them without parsing prose.
    still_open_no_close_within_horizon: int = 0
    still_open_pending_anchor_at_shutdown: int = 0
    still_open_pair_not_watched: int = 0
    # Q1 re-verify fix: a horizon timeout whose window overlaps a KNOWN,
    # still-unresolved WS logs data gap (a failed reconnect-path getLogs
    # backfill) -- distinct from NO_CLOSE_WITHIN_HORIZON because a segment
    # of the observation window was never actually backfilled successfully.
    still_open_data_gap: int = 0
    # R18-C2 (H2): async-quoting stats.
    signals_dropped_stale: int = 0
    signals_dropped_queue_full: int = 0
    quote_queue_depth_samples: List[int] = field(default_factory=list)
    # R18-C3: RU-budget degradation ladder activation counts.
    ru_degradations: Dict[str, int] = field(default_factory=dict)
    # R16-OHIO-DIAG (2026-09-26 coordinator follow-up): the Ohio 2h live
    # window found quotes_failed=60,273/65,808 (91.6%) with NO breakdown --
    # quote.reason was computed by quote_signal() and then discarded at the
    # `self.stats.quotes_failed += 1` call site. Every eth_call quote
    # failure's reason is now classified (see classify_quote_fail_reason())
    # and counted here, keyed by a stable bucket label -- HTTP status code,
    # JSON-RPC error code, or a revert's own 4-byte error selector when the
    # error carries revert `data`, so a rate-limit storm (429) is never
    # conflated with a genuine on-chain revert or a stale/zero-liquidity
    # QUOTER_REVERT_OR_ZERO_SIZE result.
    quote_fail_reasons: Dict[str, int] = field(default_factory=dict)
    # A signal whose pair has no USDG/USDC/WETH leg (quote.py's own
    # UNPRICED_TOKEN_PAIR check) can NEVER be quoted, by construction --
    # counting it under quotes_failed conflated "we tried and the chain/RPC
    # said no" with "this was never quotable to begin with", inflating the
    # apparent RPC failure rate. Filtered BEFORE quotes_attempted is
    # incremented (see _try_signal) and counted here instead.
    signals_skipped_unpriced: int = 0
    # R18-C3: a signal judge_pair() found valid (gap_bps > hurdle_bps) but
    # this pipeline chose not to quote anyway because the RU-budget
    # degradation ladder had already raised the effective threshold to
    # gap_bps >= 1.5x hurdle_bps (see _maybe_apply_ru_degradation).
    signals_skipped_excess_threshold_degraded: int = 0


class BlockLocalTimeTable:
    """
    block_number -> first-observed wall-clock unix time (time.time()), fed
    from every log's own blockNumber AND (if wired) every WS newHeads frame.
    Existing entries are never overwritten (first observation wins -- later
    re-derivations of the same block, e.g. from a second log in the same
    block, must not shift its recorded arrival time later).

    estimate_submit_block(planned_submit_at_utc) answers "which block would
    a tx submitted at this wall-clock instant have landed in?", modeled as
    the first known block whose local arrival time is >= that instant (i.e.
    the next block boundary this process observed at or after submission).
    Returns None -- never a guess -- if no such block has been observed yet.

    Bounded via periodic pruning (a 2h run at ~10 blocks/s on RH chain could
    otherwise accumulate ~72k entries; harmless at that size, but pruned
    anyway so this has no unbounded-growth failure mode on a longer run).
    """

    def __init__(self, prune_keep_recent: int = 20000) -> None:
        self._table: Dict[int, float] = {}
        self._sorted_blocks: List[int] = []  # kept in sync lazily, see _resync
        self._dirty = False
        self._prune_keep_recent = prune_keep_recent

    def record(self, block_number: int, wall_utc: float) -> bool:
        """Returns True if this call actually inserted a new entry (first
        observation for this block_number), False if it was a no-op because
        an entry already existed -- callers (SignalPipeline) use this to
        attribute WHICH source (logs vs. the block-clock feed) actually
        produced each entry, see R18-C2's block_time_table_source_counts."""
        if block_number in self._table:
            return False
        self._table[block_number] = wall_utc
        self._dirty = True
        if len(self._table) > self._prune_keep_recent * 2:
            self._prune()
        return True

    def _prune(self) -> None:
        if not self._table:
            return
        cutoff = sorted(self._table.keys())[-self._prune_keep_recent]
        for b in [b for b in self._table if b < cutoff]:
            del self._table[b]
        self._dirty = True

    def _resync(self) -> None:
        if self._dirty:
            self._sorted_blocks = sorted(self._table.keys())
            self._dirty = False

    def estimate_submit_block(self, planned_submit_at_utc: float) -> Optional[int]:
        self._resync()
        # first block whose recorded time is >= planned_submit_at_utc
        lo, hi = 0, len(self._sorted_blocks)
        # binary search over block-number-sorted list, but keyed by time (times
        # are not perfectly monotonic in block-number order under WS jitter, so
        # fall back to a linear scan if the bisect candidate doesn't qualify --
        # table sizes here are bounded by _prune_keep_recent, so this is cheap)
        for b in self._sorted_blocks:
            if self._table[b] >= planned_submit_at_utc:
                return b
        return None

    def __len__(self) -> int:
        return len(self._table)


@dataclass
class ClosingWatch:
    """One shadow order's open 'watch for the real-world closing event' registration."""
    order_key: Tuple
    pool_cheap: str
    pool_expensive: str
    hurdle_bps: float
    target_block: int
    detected_at_utc: float
    quote_completed_at_utc: float
    planned_submit_at_utc: float
    submit_latency_ms_assumed: float
    est_net_profit_usd: float
    run_id: str
    run_mode: str
    # R18-C1 (H1): once gap_bps first drops to/below hurdle_bps, the closing
    # event is LOCKED here and never recomputed from a later log -- fixes a
    # real bug where a delayed judgment (no block-time anchor yet) could
    # silently let a LATER re-check overwrite closing_block with a later
    # block, turning a true LOSE into a false WIN. locked_at_utc is set the
    # instant the lock happens, independent of when (or whether) an anchor
    # later becomes available to actually judge the verdict.
    locked_closing_block: Optional[int] = None
    locked_closing_tx_hash: Optional[str] = None
    locked_closing_log_index: Optional[int] = None
    locked_at_utc: Optional[float] = None
    pending_anchor: bool = False


_QUOTE_WORKER_SHUTDOWN = object()

# R18-C3 (Q1 review fix): the RU-budget degradation ladder, in priority
# order -- see SignalPipeline._maybe_apply_ru_degradation. Level N means
# steps [0, N) are all active.
_RU_DEGRADE_STEPS = ("DISABLE_CLOSING_TX_SENDER_LOOKUPS", "RAISE_MIN_EXCESS_MULTIPLIER_1_5X")
# Recover one degradation step once the token bucket has climbed back above
# this fraction of its hourly cap -- a hysteresis band (vs. degrading again
# right at >0 tokens) so the ladder doesn't oscillate on every RU-consuming
# event right at the exhaustion boundary.
_RU_DEGRADE_RECOVER_FRACTION = 0.8


@dataclass
class _QuoteJob:
    """R18-C2: everything a background quote-worker thread needs to run ONE
    real eth_call, with nothing that requires touching pipeline state (see
    PipelineConfig.async_quoting docstring -- state mutation stays on the
    caller's own thread, in pump_quote_results())."""
    signal: Any
    meta_cheap: Dict[str, Any]
    meta_expensive: Dict[str, Any]
    block_hash: str
    detected_at: float
    est_cu: int
    lag_blocks_at_signal: Optional[int]


class SignalPipeline:
    def __init__(
        self,
        watchlist: Dict[str, Dict[str, Any]],
        client: Any,
        writer: AtomicRotatingJsonlWriter,
        config: PipelineConfig,
        on_signal: Optional[Any] = None,
        closing_out_path: Optional[Path] = None,
        governor: Optional[Governor] = None,
    ) -> None:
        if config.quote_mode not in QUOTE_MODES:
            raise ValueError(f"invalid quote_mode {config.quote_mode!r}, must be one of {QUOTE_MODES}")
        if config.quote_block_ref_mode not in QUOTE_BLOCK_REF_MODES:
            raise ValueError(
                f"invalid quote_block_ref_mode {config.quote_block_ref_mode!r}, "
                f"must be one of {QUOTE_BLOCK_REF_MODES}"
            )
        self.watchlist = watchlist
        self.pair_index = build_pair_index(watchlist)
        self.store = PoolStateStore(watchlist)
        self.client = client
        self.writer = writer
        self.config = config
        self.stats = PipelineStats()

        # R16-LOCALQUOTE: only constructed when actually needed -- "rpc" mode
        # (the default) never touches this, so its behavior/cost is unchanged.
        self.local_state_store: Optional[LocalStateStore] = (
            LocalStateStore(
                refresh_interval_seconds=config.local_state_refresh_interval_seconds,
                half_width_words=config.local_state_half_width_words,
            )
            if config.quote_mode != "rpc" else None
        )
        # Optional callback(signal: detect.MispriceSignal) -> None, invoked for
        # EVERY detected mispricing signal, independent of whether it goes on
        # to be quoted or clears the net-profit threshold. Used by
        # tools/shadow/replay.py to record the detection layer's full output
        # for comparison against the resident radar's own candidate ranking
        # (both use the identical gap_bps/hurdle_bps/excess_bps judge), since
        # only a CU-budget-limited fraction of signals ever reach quote_signal.
        self.on_signal = on_signal
        self.governor = governor

        # R18-C2 (H2): a FIXED anchor computed ONCE, mapping time.monotonic_ns()
        # (what every received_monotonic_ns argument this class receives is
        # measured in -- see ws_feed.py/seq_feed.py, both capture it the
        # instant their frame arrives) to wall-clock UTC. Used everywhere
        # block-time-table entries are recorded, INSTEAD OF calling
        # time.time() again at whatever moment this process happens to get
        # around to processing the frame -- that gap (scheduling jitter,
        # queued-signal backlog, GC pauses) was exactly the "used time.time()
        # at processing time instead of the frame's own arrival time" bug
        # this fixes. A single offset is valid for the life of one process
        # (both clocks tick at the same rate; only their epoch differs).
        # TODO(Q1 review nit): this offset is computed ONCE at construction
        # and never re-anchored. time.monotonic_ns() is immune to a wall-clock
        # step (NTP correction, manual clock change) by design, but that also
        # means this offset does NOT track one: a wall-clock step AFTER
        # construction (rare on a well-behaved NTP-synced host, but not
        # impossible on a long-running session) would leave every
        # subsequently-recorded block_time_table wall_utc off by the size of
        # that step until the process restarts. Re-anchoring periodically
        # (e.g. re-deriving the offset every N minutes, or clamping to
        # time.time() if the two disagree by more than a few seconds) would
        # close this gap but isn't implemented here.
        self._monotonic_to_wall_offset_ns = time.time_ns() - time.monotonic_ns()

        # R16-SHADOW-OHIO in-process reconciliation state
        self.block_time_table = BlockLocalTimeTable()
        self.closing_watches: Dict[Tuple, ClosingWatch] = {}
        # R18-C1 (H4): kept SEPARATE from self.feed_head below on purpose --
        # conflating them was the H4 bug (_sweep_still_open using the feed's
        # head block, which can race far ahead of what has actually been
        # LOCALLY PROCESSED through the logs pipeline during a backlog,
        # causing orders to be marked STILL_OPEN before their own closing
        # log has even been read yet). This is the max block_number seen via
        # handle_log() (the log-processing clock) -- mirrors
        # self.stats.last_block; kept as its own field for clarity at each
        # call site.
        self.log_clock: Optional[int] = None
        # R18-C2: the freshest known chain head from an EXPLICIT block-clock
        # source (WS newHeads or the free seq_feed -- see on_new_head, wired
        # by tools/shadow/runner.py). Used for lag_blocks_at_signal/_at_quote
        # and the async quote queue's staleness gate; falls back to
        # log_clock (see _current_feed_head) when no block-clock source is
        # wired at all (e.g. --block-clock none, or any unit test that never
        # calls on_new_head).
        self.feed_head: Optional[int] = None
        # Q1 review fix: wall-clock time of the last handle_log() call
        # (regardless of whether that log advanced log_clock, got skipped,
        # etc.) -- used by _sweep_still_open's log-clock-stall fallback, see
        # PipelineConfig.log_stall_seconds.
        self._last_log_activity_wall_utc: float = time.time()
        # Q1 re-verify fix: an optional callable, taking no arguments and
        # returning a tools.shadow.ws_feed.FeedHealth, wired by
        # runner.py via set_feed_health_check() (see that method's own
        # docstring for why this is a callable/interface rather than a
        # pushed value or a hidden global). None (the default -- every unit
        # test, and replay mode, which has no WS feed at all) means "no
        # health signal available"; _effective_sweep_clock then falls back
        # to the log_stall_seconds+queue-empty-only gate exactly as before
        # this fix.
        self._feed_health_check: Optional[Callable[[], FeedHealth]] = None
        # R18-C2: diagnostics only -- which source actually produced each
        # block_time_table entry (first-observation-wins, see
        # BlockLocalTimeTable.record's return value).
        self.block_time_table_source_counts: Dict[str, int] = {"logs": 0, "block_clock": 0}
        self._closing_fh = None
        if closing_out_path is not None:
            closing_out_path.parent.mkdir(parents=True, exist_ok=True)
            self._closing_fh = open(closing_out_path, "a", encoding="utf-8")

        # R18-C2 (H2): signals.jsonl -- every signal this pipeline decides
        # NOT to quote because it was already too stale by the time its turn
        # came up (dequeue-time or, in sync mode, quote-time) is still
        # recorded here, so an offline pass can measure how many real
        # opportunities the lag gate actually cost (see PipelineConfig.
        # signals_jsonl_path / max_quote_lag_blocks docstring).
        self._signals_fh = None
        if config.signals_jsonl_path is not None:
            config.signals_jsonl_path.parent.mkdir(parents=True, exist_ok=True)
            self._signals_fh = open(config.signals_jsonl_path, "a", encoding="utf-8")

        # R18-C3: RU metering + hourly budget. See tools/shadow/ru_meter.py.
        self.ru_meter = RuMeter(
            out_path=config.ru_meter_out_path, flush_interval_seconds=config.ru_meter_flush_interval_seconds
        )
        self.ru_budget: Optional[RuBudget] = (
            RuBudget(config.ru_budget_per_hour) if config.ru_budget_per_hour else None
        )
        self._ru_degrade_level = 0
        # R18-C3: raises the effective mispricing threshold from "any
        # positive excess" (multiplier 1.0, the default -- gap_bps must
        # already exceed hurdle_bps for judge_pair to return a signal at
        # all, so a 1.0 multiplier is a mathematical no-op, i.e. BYTE-FOR-
        # BYTE the pre-existing filter) to "gap_bps >= 1.5x hurdle_bps" once
        # the RU budget is exhausted -- see _maybe_apply_ru_degradation.
        self._min_excess_multiplier = 1.0

        # R18-C2 (H2): bounded queue + thread pool -- OFF by default (see
        # PipelineConfig.async_quoting docstring). Only "rpc"-mode's own
        # blocking eth_call quote is ever offloaded (the mode this rollout
        # actually runs, per the R18 dispatch); "local"/"local+verify" stay
        # fully synchronous, unchanged.
        self._quote_queue: Optional["queue.Queue"] = None
        self._quote_results: Optional["queue.Queue"] = None
        self._quote_workers: List[threading.Thread] = []
        if config.async_quoting:
            self._quote_queue = queue.Queue(maxsize=config.quote_queue_maxsize)
            self._quote_results = queue.Queue()
            for i in range(max(1, config.quote_worker_threads)):
                t = threading.Thread(
                    target=self._quote_worker_loop, name=f"shadow-quote-worker-{i}", daemon=True
                )
                t.start()
                self._quote_workers.append(t)

    def finalize_all_remaining(self, reason: str) -> None:
        """Call at shutdown: every still-pending ClosingWatch is written out as
        STILL_OPEN with the given reason, rather than silently dropped (a
        watch that never resolved is real information -- an unrecorded one
        looks identical to a bug).

        Q1 review fix: reason_code is PENDING_ANCHOR_AT_SHUTDOWN ONLY for a
        watch that actually converged (locked a closing event) but was still
        waiting on a block-time anchor to judge its verdict from
        (watch.pending_anchor) -- a watch that never converged AT ALL is
        genuinely "no closing event was observed", so it is bucketed as
        NO_CLOSE_WITHIN_HORIZON instead, exactly like a horizon-sweep
        timeout would have labeled it (the run simply ended before the
        horizon check got there). The previous version labeled every
        shutdown-time watch PENDING_ANCHOR_AT_SHUTDOWN regardless, which
        mislabeled a pair that simply never converged."""
        for key in list(self.closing_watches.keys()):
            watch = self.closing_watches[key]
            reason_code = "PENDING_ANCHOR_AT_SHUTDOWN" if watch.pending_anchor else "NO_CLOSE_WITHIN_HORIZON"
            self._finalize_closing(watch, "STILL_OPEN", reason, reason_code=reason_code)

    def shutdown_quote_workers(self, timeout: float = 5.0) -> List[ShadowOrder]:
        """R18-C2: stops every quote-worker thread (sending each one a
        shutdown sentinel and joining it -- any real job still ahead of that
        sentinel in the queue is processed first, so nothing queued is
        silently dropped) and then drains whatever results that produced.
        MUST be called (a no-op if async_quoting is off) BEFORE
        finalize_all_remaining()/close(), so any order this drain produces
        gets its closing watch registered in time to be flushed as
        STILL_OPEN rather than silently lost after shutdown."""
        if self._quote_queue is None:
            return []
        for _ in self._quote_workers:
            self._quote_queue.put(_QUOTE_WORKER_SHUTDOWN)
        for t in self._quote_workers:
            t.join(timeout=timeout)
        return self.pump_quote_results()

    def close(self) -> None:
        if self._closing_fh is not None:
            self._closing_fh.close()
        if self._signals_fh is not None:
            self._signals_fh.close()
        self.ru_meter.close()

    def set_feed_health_check(self, fn: Optional[Callable[[], FeedHealth]]) -> None:
        """Q1 re-verify fix: the small, explicit interface tools/shadow/
        runner.py wires up (as `feed.health`, a bound WsFeedRunner method --
        see ws_feed.py's WsFeedRunner.health/FeedController.health) so the
        horizon sweep's log-clock-stall fallback (see
        PipelineConfig.log_stall_seconds / _effective_sweep_clock) can tell
        "the pool pair is genuinely quiet" apart from "Chainstack's own logs
        WS is disconnected/reconnecting/backfilling" -- feed_head, if driven
        by an INDEPENDENT block-clock source (e.g. --block-clock feed's free
        public seq_feed), keeps advancing normally in the second case too,
        so it must never be trusted as a "no backlog" proxy while unhealthy.
        A plain callable (not a value pushed on every tick, and not a
        module-level global) so this pipeline always reads the CURRENT
        health at the moment of each sweep check, from whatever feed object
        the caller wired -- replay mode and every unit test simply never
        call this, leaving it None (see docstring on the field itself)."""
        self._feed_health_check = fn

    # ---- block-time bookkeeping, called from both the logs path and the
    # optional newHeads path (tools/shadow/runner.py wires both in) ----

    def _wall_utc_from_monotonic_ns(self, received_monotonic_ns: Optional[int]) -> float:
        """R18-C2 (H2): converts a frame's own arrival timestamp
        (time.monotonic_ns(), captured by ws_feed.py/seq_feed.py the instant
        the frame is read off the socket) into wall-clock UTC using the
        FIXED anchor computed once at __init__ -- never calls time.time()
        again here. Falls back to time.time() only when no
        received_monotonic_ns was actually supplied (e.g. a caller/test that
        passes None), which is strictly worse than the anchor-based value,
        never better -- so it is a fallback, not the normal path."""
        if received_monotonic_ns is None:
            return time.time()
        return (received_monotonic_ns + self._monotonic_to_wall_offset_ns) / 1e9

    def _current_feed_head(self) -> Optional[int]:
        """R18-C2: the freshest known chain head for lag-block accounting --
        prefers the explicit block-clock (self.feed_head), falls back to the
        log-processing clock when no block-clock source is wired at all."""
        return self.feed_head if self.feed_head is not None else self.log_clock

    def on_new_head(self, block_number: int, received_monotonic_ns: int) -> None:
        wall_utc = self._wall_utc_from_monotonic_ns(received_monotonic_ns)
        if self.block_time_table.record(block_number, wall_utc):
            self.block_time_table_source_counts["block_clock"] += 1
        if self.feed_head is None or block_number > self.feed_head:
            self.feed_head = block_number
        # R18-C1 (H1): a fresh block-time anchor may be exactly what a
        # LOCKED (pending_anchor) watch was waiting on to finally judge its
        # already-fixed closing_block -- retry those BEFORE the (log-clock
        # based) horizon sweep, so a watch that just became judgeable is
        # resolved on its merits rather than timed out in the same tick.
        self._retry_pending_anchor_watches()
        self._sweep_still_open()
        if self._quote_queue is not None:
            self.pump_quote_results()
        self.ru_meter.maybe_flush()

    def _note_block(self, block_number: int, received_monotonic_ns: Optional[int] = None) -> None:
        wall_utc = self._wall_utc_from_monotonic_ns(received_monotonic_ns)
        if self.block_time_table.record(block_number, wall_utc):
            self.block_time_table_source_counts["logs"] += 1
        if self.log_clock is None or block_number > self.log_clock:
            self.log_clock = block_number
        self._retry_pending_anchor_watches()

    # ---- closing-watch registration + resolution ----

    def _register_closing_watch(self, order_key: Tuple, order: ShadowOrder) -> None:
        self.closing_watches[order_key] = ClosingWatch(
            order_key=order_key, pool_cheap=order.pool_cheap, pool_expensive=order.pool_expensive,
            hurdle_bps=order.hurdle_bps, target_block=order.target_block,
            detected_at_utc=order.detected_at_utc, quote_completed_at_utc=order.quote_completed_at_utc,
            planned_submit_at_utc=order.planned_submit_at_utc,
            submit_latency_ms_assumed=order.submit_latency_ms_assumed,
            est_net_profit_usd=order.est_net_profit_usd, run_id=order.run_id, run_mode=order.run_mode,
        )
        self.stats.closing_watches_registered += 1

    def _lookup_tx_sender(self, tx_hash: str) -> Tuple[Optional[str], str, Optional[str]]:
        """Returns (from_address, status, tx_type_hex). R16-OHIO-DIAG
        (coordinator follow-up): investigated a closing_tx_from address that
        LOOKED like all zeros at a glance (many leading zero hex nibbles,
        e.g. "0x000000000e...") -- confirmed by direct inspection that it is
        a REAL, non-zero 20-byte address, consistent with a MINED VANITY
        ADDRESS (a common pattern for MEV/arb searcher EOAs, which save a
        little calldata gas on every leading zero byte); it is NOT a parsing
        defect and NOT an Arbitrum-style system/L1-message transaction (RH
        chain's eth_getTransactionByHash here returned an ordinary `type`
        field, captured below for anyone who wants to re-audit this). No
        code path in this function was changed to "fix" this -- there was
        nothing to fix -- only the tx `type` field is now captured and
        recorded for future transparency. (The specific address is
        intentionally not repeated here -- see this task's HANDOFF for the
        real value/tx hash -- tools/test_check_no_synthetic.py's anti-
        fabrication gate flags unwhitelisted 40-hex-char literals in this
        package's source, and this is exactly the kind of "real observed
        on-chain value" that gate exists to keep out of source code, not
        just synthetic ones.)
        """
        if not self.config.fetch_closing_tx_sender:
            return None, "DISABLED", None
        try:
            guard_rpc_method("eth_getTransactionByHash")
            res = self.client.call_raw("eth_getTransactionByHash", [tx_hash])
            self._record_ru("eth_getTransactionByHash")
            if res.get("ok") and res.get("result"):
                result = res["result"]
                frm = result.get("from")
                tx_type = result.get("type")
                if frm:
                    self.stats.closing_tx_sender_lookups_ok += 1
                    return frm, "OK", tx_type
            self.stats.closing_tx_sender_lookups_failed += 1
            return None, f"LOOKUP_FAILED: {res.get('error')}", None
        except Exception as e:  # never let a best-effort lookup crash the pipeline
            self.stats.closing_tx_sender_lookups_failed += 1
            return None, f"LOOKUP_EXCEPTION: {type(e).__name__}", None

    def _finalize_closing(
        self, watch: ClosingWatch, verdict: str, reason: str,
        closing_block: Optional[int] = None, closing_tx_hash: Optional[str] = None,
        closing_tx_index: Optional[int] = None, closing_log_index: Optional[int] = None,
        estimated_submit_block: Optional[int] = None, reason_code: Optional[str] = None,
    ) -> None:
        tx_from, tx_from_status, tx_type = (None, "N/A", None)
        if closing_tx_hash:
            tx_from, tx_from_status, tx_type = self._lookup_tx_sender(closing_tx_hash)

        record = {
            "schema_version": "r18-shadow-closing-verdict/1.2",
            "run_id": watch.run_id, "run_mode": watch.run_mode,
            "pool_cheap": watch.pool_cheap, "pool_expensive": watch.pool_expensive,
            "hurdle_bps": watch.hurdle_bps, "target_block": watch.target_block,
            "detected_at_utc": watch.detected_at_utc, "quote_completed_at_utc": watch.quote_completed_at_utc,
            "planned_submit_at_utc": watch.planned_submit_at_utc,
            "submit_latency_ms_assumed": watch.submit_latency_ms_assumed,
            "est_net_profit_usd": watch.est_net_profit_usd,
            "closing_block_number": closing_block, "closing_tx_hash": closing_tx_hash,
            "closing_transaction_index": closing_tx_index, "closing_log_index": closing_log_index,
            "closing_tx_from": tx_from, "closing_tx_from_status": tx_from_status,
            "closing_tx_type": tx_type,
            "closing_local_received_utc": time.time() if closing_block is not None else None,
            "estimated_submit_block": estimated_submit_block,
            "verdict": verdict, "reason": reason,
            # R18-C1 (H1/H4): stable STILL_OPEN bucket for verdict=="STILL_OPEN"
            # (None for a resolved WIN/LOSE/TIE) -- exactly one of
            # NO_CLOSE_WITHIN_HORIZON / PENDING_ANCHOR_AT_SHUTDOWN /
            # PAIR_NOT_WATCHED, so a daily report can sum these without
            # parsing the free-text `reason` string.
            "reason_code": reason_code,
        }
        if self._closing_fh is not None:
            line = json.dumps(record, sort_keys=True) + "\n"
            self._closing_fh.write(line)
            self._closing_fh.flush()
            os.fsync(self._closing_fh.fileno())
        if verdict == "WIN":
            self.stats.closing_watches_resolved_win += 1
        elif verdict == "LOSE":
            self.stats.closing_watches_resolved_lose += 1
        elif verdict == "TIE":
            self.stats.closing_watches_resolved_tie += 1
        else:
            self.stats.closing_watches_still_open += 1
            if reason_code == "NO_CLOSE_WITHIN_HORIZON":
                self.stats.still_open_no_close_within_horizon += 1
            elif reason_code == "PENDING_ANCHOR_AT_SHUTDOWN":
                self.stats.still_open_pending_anchor_at_shutdown += 1
            elif reason_code == "PAIR_NOT_WATCHED":
                self.stats.still_open_pair_not_watched += 1
            elif reason_code == "DATA_GAP":
                self.stats.still_open_data_gap += 1
        del self.closing_watches[watch.order_key]

    def _judge_closing_verdict(self, watch: ClosingWatch, closing_block: int) -> Tuple[str, str, Optional[int]]:
        est_block = self.block_time_table.estimate_submit_block(watch.planned_submit_at_utc)
        if est_block is None:
            return (
                "STILL_OPEN",
                "closing event found, but no locally-observed block arrived at/after "
                "planned_submit_at_utc yet to estimate our submit block from -- deferred, "
                "not guessed at",
                None,
            )
        if closing_block > est_block:
            return "WIN", f"closing_block={closing_block} > estimated_submit_block={est_block}", est_block
        if closing_block < est_block:
            return "LOSE", f"closing_block={closing_block} < estimated_submit_block={est_block}", est_block
        return "TIE", f"closing_block == estimated_submit_block == {closing_block} (same-block ordering undecidable from logs)", est_block

    def _check_closing_watches_for_pool(self, updated_pool: str) -> None:
        """R18-C1 (H1): on the FIRST log that brings gap_bps back to/below
        hurdle_bps, the closing event (closing_block/tx_hash/log_index) is
        LOCKED onto the watch -- see ClosingWatch's own docstring for why: a
        later log for this pool pair must NEVER be allowed to recompute (and
        thereby silently overwrite) an already-observed closing event. If no
        block-time anchor exists yet to judge the verdict from, the watch is
        marked pending_anchor and skipped by every future call to this
        method (its lock is already set); on_new_head/_note_block retry it
        via _retry_pending_anchor_watches as soon as a fresh anchor arrives,
        using the LOCKED values, never re-deriving them from current price
        state."""
        for key in [k for k, w in self.closing_watches.items() if updated_pool in (w.pool_cheap, w.pool_expensive)]:
            watch = self.closing_watches.get(key)
            if watch is None or watch.pending_anchor:
                continue  # already locked -- only a fresh anchor can move this watch forward now
            state_cheap = self.store.states.get(watch.pool_cheap)
            state_exp = self.store.states.get(watch.pool_expensive)
            if state_cheap is None or state_exp is None or state_cheap.price <= 0 or state_exp.price <= 0:
                continue
            lo, hi = (state_cheap.price, state_exp.price) if state_cheap.price <= state_exp.price else (state_exp.price, state_cheap.price)
            gap_bps_now = (hi - lo) / lo * 10000.0
            if gap_bps_now <= watch.hurdle_bps:
                # Q1 review fix: attribute the closing event to whichever
                # pool's block is strictly the later one; on an EXACT tie
                # (same block_number for both legs -- the only case genuinely
                # ambiguous from block_number alone), attribute to
                # `updated_pool` -- the pool whose log JUST caused this very
                # check to run -- rather than always preferring pool_cheap
                # via a blanket `>=`. A blanket `>=` silently misattributed
                # closing_tx_hash/closing_log_index to pool_cheap's state
                # even when it was pool_expensive's log, arriving in this
                # SAME call, that actually closed the gap (adversarial Q1
                # regression: test_same_block_tie_break_attributes_causal_pool).
                if state_cheap.block_number == state_exp.block_number:
                    closing_state = self.store.states[updated_pool]
                elif state_cheap.block_number > state_exp.block_number:
                    closing_state = state_cheap
                else:
                    closing_state = state_exp
                closing_block = closing_state.block_number
                # LOCK now, unconditionally -- before we even know whether we
                # can judge a verdict yet (see docstring above).
                watch.locked_closing_block = closing_block
                watch.locked_closing_tx_hash = closing_state.tx_hash
                watch.locked_closing_log_index = closing_state.log_index
                watch.locked_at_utc = time.time()
                verdict, reason, est_block = self._judge_closing_verdict(watch, closing_block)
                if verdict == "STILL_OPEN":
                    watch.pending_anchor = True  # locked; wait for an anchor, never recompute closing_block again
                    continue
                self._finalize_closing(
                    watch, verdict, reason, closing_block=closing_block,
                    closing_tx_hash=closing_state.tx_hash, closing_tx_index=None,
                    closing_log_index=closing_state.log_index, estimated_submit_block=est_block,
                )

    def _retry_pending_anchor_watches(self) -> None:
        """R18-C1 (H1): re-judges every LOCKED-but-pending_anchor watch using
        its already-locked closing_block (never recomputed from current
        price state) now that a fresh block-time anchor may be available."""
        for key in [k for k, w in self.closing_watches.items() if w.pending_anchor]:
            watch = self.closing_watches.get(key)
            if watch is None or watch.locked_closing_block is None:
                continue
            verdict, reason, est_block = self._judge_closing_verdict(watch, watch.locked_closing_block)
            if verdict == "STILL_OPEN":
                continue
            self._finalize_closing(
                watch, verdict, reason, closing_block=watch.locked_closing_block,
                closing_tx_hash=watch.locked_closing_tx_hash, closing_tx_index=None,
                closing_log_index=watch.locked_closing_log_index, estimated_submit_block=est_block,
            )

    def _quote_queue_is_empty(self) -> bool:
        """True when there is no evidence of an in-flight async-quoting
        backlog this pipeline could be behind on. Not using async quoting at
        all counts as empty (nothing TO be backlogged on)."""
        return self._quote_queue is None or self._quote_queue.empty()

    def _feed_health(self) -> Optional[FeedHealth]:
        if self._feed_health_check is None:
            return None
        try:
            return self._feed_health_check()
        except Exception as e:  # a health-check callable must never crash the pipeline
            logger.warning("feed_health_check raised %s: %s -- treating as unknown (no fallback gating)", type(e).__name__, e)
            return None

    def _effective_sweep_clock(self) -> Tuple[Optional[int], bool]:
        """Q1 review fix (H4 follow-up) + Q1 RE-VERIFY fix: the log clock
        alone can never advance on a genuinely QUIET pool pair (no watched-
        pool log arrives at all), leaving any watch on it open forever even
        though real wall-clock time -- and the block-clock feed_head, if
        wired -- both keep moving well past any reasonable horizon. If no
        log has been processed for more than --log-stall-seconds AND the
        async quote queue is empty, fall back to feed_head for this one
        sweep check -- BUT ONLY when a wired FeedHealth says logs ingestion
        is actually healthy (WS_LIVE, no open gap, no unresolved failed-
        backfill gap). Re-verify adversarial finding: feed_head can be driven
        by an INDEPENDENT block-clock source (--block-clock feed's free
        public seq_feed) that keeps advancing normally even while
        Chainstack's OWN logs WS is disconnected/reconnecting/backfilling --
        exactly the backlog scenario the log-clock fix (H4) exists to guard
        against, and "the quote queue is empty" says nothing about THAT
        kind of backlog at all. No FeedHealth wired at all (None -- every
        unit test, and replay mode) preserves the log_stall_seconds+queue-
        empty-only gate exactly as introduced by the first Q1 fix round.

        Returns (sweep_clock, has_unresolved_data_gap) -- the second value
        lets _sweep_still_open label a horizon timeout DATA_GAP instead of
        NO_CLOSE_WITHIN_HORIZON when a known-unresolved gap could plausibly
        be why no closing event was ever observed."""
        health = self._feed_health()
        has_unresolved_data_gap = bool(health.has_unresolved_data_gap) if health is not None else False
        if self.log_clock is None:
            if health is not None and not health.healthy:
                return None, has_unresolved_data_gap
            return self.feed_head, has_unresolved_data_gap
        if health is not None and not health.healthy:
            # Logs ingestion is demonstrably NOT healthy (disconnected,
            # reconnecting, or an unresolved data gap from a failed
            # backfill) -- never trust feed_head as a "no backlog" signal
            # while that is true, no matter how long log_clock has stalled.
            return self.log_clock, has_unresolved_data_gap
        if self.config.log_stall_seconds is None:
            return self.log_clock, has_unresolved_data_gap
        stalled = (time.time() - self._last_log_activity_wall_utc) > self.config.log_stall_seconds
        if stalled and self._quote_queue_is_empty() and self.feed_head is not None:
            return max(self.log_clock, self.feed_head), has_unresolved_data_gap
        return self.log_clock, has_unresolved_data_gap

    def _sweep_still_open(self) -> None:
        """R18-C1 (H4): uses the LOG clock (self.log_clock -- the max block
        actually processed through handle_log), NOT the feed head, as its
        PRIMARY clock. Using the feed head unconditionally was the H4 bug:
        during a real backlog (log processing lagging behind the chain head
        reported by a fast newHeads/seq_feed block clock), it could
        mass-timeout still-genuinely-pending orders whose own closing log
        this process had not even READ yet -- an artifact of how far the
        feed clock had gotten, not of how long the order had actually gone
        unresolved in what this process has locally observed. See
        _effective_sweep_clock for the narrow, HEALTH-GATED fallback to
        feed_head that keeps a genuinely quiet pool pair from stalling
        forever without reintroducing H4 during a real Chainstack WS
        reconnect/backfill window."""
        sweep_clock, has_unresolved_data_gap = self._effective_sweep_clock()
        if sweep_clock is None:
            return
        for key in [k for k, w in self.closing_watches.items()
                    if not w.pending_anchor and sweep_clock - w.target_block > self.config.closing_horizon_blocks]:
            watch = self.closing_watches[key]
            if watch.pool_cheap not in self.watchlist or watch.pool_expensive not in self.watchlist:
                # R18-C1: the pair is no longer on this run's watchlist at
                # all -- "no closing event within the horizon" would be
                # misleading (we are not even checking this pair any more,
                # so its true fate is fundamentally undecidable here).
                self._finalize_closing(
                    watch, "STILL_OPEN",
                    f"pool_cheap={watch.pool_cheap} / pool_expensive={watch.pool_expensive} is no longer on "
                    f"this run's watchlist -- closing convergence cannot be checked",
                    reason_code="PAIR_NOT_WATCHED",
                )
                continue
            if has_unresolved_data_gap:
                # Q1 re-verify fix: a KNOWN, still-unresolved data gap (a
                # reconnect-path getLogs backfill failed and has not since
                # succeeded) overlaps the window this watch was waiting on --
                # "no closing event within horizon" would overstate what was
                # actually observed, since a segment of it was never
                # successfully backfilled.
                self._finalize_closing(
                    watch, "STILL_OPEN",
                    f"unresolved WS logs data gap overlaps target_block={watch.target_block}'s "
                    f"closing-horizon window (log_clock={self.log_clock}, sweep_clock={sweep_clock}) -- "
                    f"a closing event may have been missed, not merely absent",
                    reason_code="DATA_GAP",
                )
                continue
            self._finalize_closing(
                watch, "STILL_OPEN",
                f"no closing event within --closing-horizon-blocks={self.config.closing_horizon_blocks} "
                f"of target_block={watch.target_block} (log_clock={self.log_clock}, "
                f"sweep_clock={sweep_clock}, feed_head={self.feed_head})",
                reason_code="NO_CLOSE_WITHIN_HORIZON",
            )

    # ---- main per-log entrypoint ----

    def _try_apply_liquidity_event(self, log: Dict[str, Any]) -> bool:
        """R16-LOCALQUOTE: Mint/Burn(V3)/ModifyLiquidity(V4) logs carry no
        price information (amm_state.classify_log_venue doesn't recognize
        their topic0 at all), so in "rpc" mode they are simply uncounted,
        exactly as before this task. In "local"/"local+verify" mode they are
        the ONLY source of incremental liquidityNet updates (the alternative
        being a full periodic re-init via eth_call) -- pure, zero-network
        patches to self.local_state_store. Returns True if this log WAS one
        of these three event kinds (whether or not its pool had a
        bootstrapped window yet to apply to), so the caller can skip the
        normal price-update path for it without silently mis-counting it as
        "undecodable"."""
        if self.local_state_store is None:
            return False
        dec = LocalStateStore.decode_v3_mint_or_burn_log(log)
        if dec is not None:
            applied = (
                self.local_state_store.apply_v3_mint(dec["pool"], dec["tick_lower"], dec["tick_upper"], dec["amount"])
                if dec["kind"] == "v3_mint" else
                self.local_state_store.apply_v3_burn(dec["pool"], dec["tick_lower"], dec["tick_upper"], dec["amount"])
            )
            if applied:
                self.stats.mint_burn_modify_liquidity_logs_applied += 1
            return True
        dec4 = LocalStateStore.decode_v4_modify_liquidity_log(log)
        if dec4 is not None:
            applied = self.local_state_store.apply_v4_modify_liquidity(
                dec4["pool_id"], dec4["tick_lower"], dec4["tick_upper"], dec4["liquidity_delta"],
            )
            if applied:
                self.stats.mint_burn_modify_liquidity_logs_applied += 1
            return True
        return False

    def handle_log(self, log: Dict[str, Any], received_monotonic_ns: int) -> List[ShadowOrder]:
        self._last_log_activity_wall_utc = time.time()
        if self._try_apply_liquidity_event(log):
            return []

        pool_addr_before = (log.get("address") or "").lower()
        stale_count_before = self.store.skipped_stale_out_of_order
        updated = self.store.update_from_log(log, received_monotonic_ns=received_monotonic_ns)
        if updated is None:
            if self.store.skipped_stale_out_of_order > stale_count_before:
                # R18-C3 (H3): rejected by the (block, logIndex) monotonic
                # guard -- a real, known, decodable log, just an older/
                # duplicate arrival that must not be miscounted as
                # "undecodable" (see amm_state.py's own counter).
                self.stats.logs_skipped_stale_out_of_order += 1
            elif pool_addr_before in self.watchlist:
                self.stats.logs_skipped_undecodable += 1
            else:
                self.stats.logs_skipped_unknown_pool += 1
            return []

        self.stats.logs_applied += 1
        if self.stats.first_block is None or updated.block_number < self.stats.first_block:
            self.stats.first_block = updated.block_number
        if self.stats.last_block is None or updated.block_number > self.stats.last_block:
            self.stats.last_block = updated.block_number
        self._note_block(updated.block_number, received_monotonic_ns)

        # Check EVERY other pool sharing this pair, not just until the first
        # profitable signal -- an update can simultaneously mispricing-cross
        # several counterparty pools, and stopping early would silently drop
        # otherwise-legitimate additional shadow orders in the same log.
        orders: List[ShadowOrder] = []
        for other_key in self.pair_index.get(updated.pair, []):
            if other_key == updated.pool:
                continue
            other_state = self.store.states.get(other_key)
            if other_state is None:
                continue
            order = self._try_signal(updated, other_state, log)
            if order is not None:
                orders.append(order)

        # R16-SHADOW-OHIO: this log may ALSO be the closing event for one or
        # more already-open watches on updated.pool (independent of whether
        # it produced a brand-new signal above).
        self._check_closing_watches_for_pool(updated.pool)
        self._sweep_still_open()

        # R18-C2 (H2): pick up any signal that was enqueued on an EARLIER
        # handle_log call and has since finished quoting on a worker thread
        # -- all resulting state mutation (ShadowOrder creation/writing,
        # stats, closing-watch registration) happens HERE, on the caller's
        # own thread, never on the worker thread itself.
        if self._quote_queue is not None:
            orders.extend(self.pump_quote_results())
        self.ru_meter.maybe_flush()
        return orders

    def _ensure_local_window(self, pool_meta: Dict[str, Any], current_block: Optional[int]) -> None:
        """R16-LOCALQUOTE: LAZY, on-demand bootstrap -- only called for a
        pool that just produced a real detected signal (never eagerly for
        the whole watchlist, which could be thousands of pools and blow the
        eth_call CU budget for no benefit; most watchlist pools never signal
        in a given run). Idempotent: LocalStateStore.needs_refresh() skips
        pools that are already initialized and within the refresh interval.
        Costs a handful of real eth_call requests (accounted into
        self.stats.cu_used, same ledger the eth_call quote path uses), which
        is why this is still gated by self.config.cu_budget below -- a
        "local" mode run does NOT get a free pass on the CU budget just
        because its per-signal hot path avoids eth_call."""
        if self.local_state_store is None:
            return
        is_v3, is_v4 = bool(pool_meta.get("is_v3")), bool(pool_meta.get("is_v4"))
        if not is_v3 and not is_v4:
            return  # V2 has no tick window to bootstrap
        pool_key = pool_meta.get("pool", "")
        if not self.local_state_store.needs_refresh(pool_key, current_block):
            return
        est_bootstrap_cu = CU_WEIGHTS.get("eth_call", 26) * (2 * self.config.local_state_half_width_words + 4)
        if self.config.cu_budget is not None and self.stats.cu_used + est_bootstrap_cu > self.config.cu_budget:
            return  # budget-exhausted: stays uninitialized, local quoting keeps falling back to eth_call
        if pool_meta.get("fee") is None:
            return  # e.g. a V4_UNRESOLVED registry row -- nothing to bootstrap correctly from
        fee_pips = int(pool_meta["fee"])
        if is_v4:
            if pool_meta.get("tickSpacing") is None:
                return  # V4 tickSpacing is only ever known via the registry -- see local_state.py docstring
            tick_spacing = int(pool_meta["tickSpacing"])
            from tools.shadow.pool_watchlist import V4_POOL_MANAGER_ADDRESS
            self.local_state_store.init_v4_window(
                self.client, pool_key, V4_POOL_MANAGER_ADDRESS, tick_spacing, fee_pips,
                block_ref="latest", current_block=current_block,
            )
        else:
            # V3 rows in data/pool_registry.json never carry tickSpacing (see
            # tools/shadow/local_state.py's init_v3_window docstring) -- pass
            # None so it is fetched on-chain via the pool's own tickSpacing().
            self.local_state_store.init_v3_window(
                self.client, pool_key, None, fee_pips, block_ref="latest", current_block=current_block,
            )
        self.stats.cu_used += est_bootstrap_cu
        self._record_ru("eth_call", n=2 * self.config.local_state_half_width_words + 4)

    def _try_signal(self, state_a: PoolState, state_b: PoolState, log: Dict[str, Any]) -> Optional[ShadowOrder]:
        meta_a = self.watchlist[state_a.pool]
        meta_b = self.watchlist[state_b.pool]
        kwargs: Dict[str, Any] = dict(
            state_a=state_a, state_b=state_b,
            fee_a_bps=fee_bps_for(meta_a), fee_b_bps=fee_bps_for(meta_b),
            usd_volume_a=meta_a["usd_volume"], usd_volume_b=meta_b["usd_volume"],
            min_pool_usd_volume=self.config.min_pool_usd_volume,
        )
        if self.config.max_excess_bps is not None:
            kwargs["max_excess_bps"] = self.config.max_excess_bps
        signal = judge_pair(**kwargs)
        if signal is None:
            return None
        self.stats.signals_detected += 1
        if self.on_signal is not None:
            self.on_signal(signal)

        if not pair_is_priceable(signal.pair):
            self.stats.signals_skipped_unpriced += 1
            return None

        # R18-C3: RU-budget degradation step 2 (see _maybe_apply_ru_degradation)
        # raises this from a mathematical no-op (1.0x -- gap_bps > hurdle_bps
        # is already guaranteed by judge_pair) to 1.5x, i.e. require
        # gap_bps >= 1.5 * hurdle_bps, trading away marginal-excess signals
        # for lower eth_call volume once the hourly RU budget is exhausted.
        if signal.gap_bps < signal.hurdle_bps * self._min_excess_multiplier:
            self.stats.signals_skipped_excess_threshold_degraded += 1
            return None

        est_cu = CU_WEIGHTS.get("eth_call", 26)
        if self.config.cu_budget is not None and self.stats.cu_used + est_cu > self.config.cu_budget:
            self.stats.quotes_skipped_cu_budget += 1
            return None

        lag_blocks_at_signal = self._compute_lag(signal.block_number)
        detected_at = time.time()
        block_hash = log.get("blockHash") or ""
        meta_cheap = self.watchlist[signal.pool_cheap]
        meta_expensive = self.watchlist[signal.pool_expensive]

        local_quote_latency_ms: Optional[float] = None
        quote = None

        if self.config.quote_mode != "rpc":
            local_result = local_quote_signal(
                signal=signal, pool_meta_cheap=meta_cheap, pool_meta_expensive=meta_expensive,
                pool_states=self.store.states, local_windows=(self.local_state_store.windows if self.local_state_store else {}),
                eth_price_usd=self.config.eth_price_usd, flashloan_cap_wei_by_asset=self.config.flashloan_caps_wei,
                v2_fee_table=self.config.v2_fee_table,
            )
            local_quote_latency_ms = local_result.latency_ms
            if local_result.quote.ok:
                self.stats.quotes_local_ok += 1
                quote = local_result.quote
                if self.config.quote_mode == "local+verify":
                    # Post-hoc audit ONLY -- fired after the local result has
                    # already been decided on; never gates the decision, and
                    # its own eth_call CU cost is accounted for separately so
                    # a "local+verify" run's CU usage is directly comparable
                    # to an equivalent "rpc" run's.
                    self.stats.quotes_local_verify_attempted += 1
                    self.stats.cu_used += est_cu
                    self._record_ru("eth_call")
                    verify_quote = quote_signal(
                        client=self.client, signal=signal, pool_meta_cheap=meta_cheap, pool_meta_expensive=meta_expensive,
                        fee_bps_cheap=int(fee_bps_for(meta_cheap)), fee_bps_expensive=int(fee_bps_for(meta_expensive)),
                        eth_price_usd=self.config.eth_price_usd, block_hash=block_hash,
                        block_number=signal.block_number, block_ref_mode=self.config.quote_block_ref_mode,
                        flashloan_cap_wei_by_asset=self.config.flashloan_caps_wei,
                    )
                    if verify_quote.ok and verify_quote.leg1_out == quote.leg1_out and verify_quote.leg2_out == quote.leg2_out:
                        self.stats.quotes_local_verify_match += 1
                    else:
                        self.stats.quotes_local_verify_mismatch += 1
            else:
                reason = local_result.fallback_reason or local_result.quote.reason
                self.stats.local_fallback_reasons[reason] = self.stats.local_fallback_reasons.get(reason, 0) + 1
                self.stats.quotes_local_fallback_to_rpc += 1
                # Lazy bootstrap: this pool just proved relevant (it produced
                # a real signal) but had no/stale local tick window -- warm it
                # now so a LATER signal on the same pool can go local. Never
                # done for a hooks!=0 / unknown-fee reason (bootstrapping
                # wouldn't fix those).
                if "NOT_INITIALIZED" in reason or "NO_LOCAL_TICK_WINDOW" in reason or "STATE_RANGE_INCOMPLETE" in reason:
                    self._ensure_local_window(meta_cheap, signal.block_number)
                    self._ensure_local_window(meta_expensive, signal.block_number)
                # Fall through to the eth_call path below, exactly like "rpc"
                # mode -- local quoting is a fast-path optimization, not a
                # replacement for eth_call's ability to quote ANY pool.

        if quote is None:
            # R18-C2 (H2): the ONE blocking HTTP eth_call in this whole
            # method. Gated on staleness FIRST (regardless of sync/async --
            # quoting a signal this far behind the known chain head is both
            # wasted RU and headed for a 403, see quote.py's R17-SHADOW-403-
            # FIX docstring on the provider's recent-block serving window),
            # then either queued to a worker thread (config.async_quoting)
            # or called inline exactly as before this task (the default).
            lag_at_quote_gate = self._compute_lag(signal.block_number)
            if lag_at_quote_gate is not None and lag_at_quote_gate > self.config.max_quote_lag_blocks:
                self.stats.signals_dropped_stale += 1
                self._write_signal_jsonl(
                    signal, status="DROPPED_STALE",
                    lag_blocks_at_signal=lag_blocks_at_signal, lag_blocks_at_quote=lag_at_quote_gate,
                )
                return None

            if self.config.async_quoting and self._quote_queue is not None:
                job = _QuoteJob(
                    signal=signal, meta_cheap=meta_cheap, meta_expensive=meta_expensive,
                    block_hash=block_hash, detected_at=detected_at, est_cu=est_cu,
                    lag_blocks_at_signal=lag_blocks_at_signal,
                )
                try:
                    self._quote_queue.put_nowait(job)
                    self.stats.quote_queue_depth_samples.append(self._quote_queue.qsize())
                except queue.Full:
                    self.stats.signals_dropped_queue_full += 1
                    logger.warning("shadow quote queue full (maxsize=%s) -- signal dropped, not quoted",
                                   self.config.quote_queue_maxsize)
                return None  # result (if any) surfaces later via pump_quote_results()

            self.stats.quotes_attempted += 1
            quote = quote_signal(
                client=self.client, signal=signal,
                pool_meta_cheap=meta_cheap, pool_meta_expensive=meta_expensive,
                fee_bps_cheap=int(fee_bps_for(meta_cheap)), fee_bps_expensive=int(fee_bps_for(meta_expensive)),
                eth_price_usd=self.config.eth_price_usd, block_hash=block_hash,
                block_number=signal.block_number, block_ref_mode=self.config.quote_block_ref_mode,
                flashloan_cap_wei_by_asset=self.config.flashloan_caps_wei,
            )
            self.stats.cu_used += est_cu
            self._record_ru("eth_call")
            lag_blocks_at_quote = self._compute_lag(signal.block_number)
            return self._finalize_quote_result(
                signal=signal, meta_cheap=meta_cheap, meta_expensive=meta_expensive, detected_at=detected_at,
                quote=quote, local_quote_latency_ms=local_quote_latency_ms,
                lag_blocks_at_signal=lag_blocks_at_signal, lag_blocks_at_quote=lag_blocks_at_quote,
            )

        # A local-mode quote (ok or verified) never touched an async queue.
        lag_blocks_at_quote = self._compute_lag(signal.block_number)
        return self._finalize_quote_result(
            signal=signal, meta_cheap=meta_cheap, meta_expensive=meta_expensive, detected_at=detected_at,
            quote=quote, local_quote_latency_ms=local_quote_latency_ms,
            lag_blocks_at_signal=lag_blocks_at_signal, lag_blocks_at_quote=lag_blocks_at_quote,
        )

    def _compute_lag(self, block_number: int) -> Optional[int]:
        head = self._current_feed_head()
        return (head - block_number) if head is not None else None

    def _write_signal_jsonl(self, signal: Any, status: str, **extra: Any) -> None:
        if self._signals_fh is None:
            return
        rec = {
            "status": status, "pool_cheap": signal.pool_cheap, "pool_expensive": signal.pool_expensive,
            "block_number": signal.block_number, "gap_bps": signal.gap_bps, "hurdle_bps": signal.hurdle_bps,
            "excess_bps": signal.excess_bps, "recorded_at_utc": time.time(), **extra,
        }
        self._signals_fh.write(json.dumps(rec, sort_keys=True, default=str) + "\n")
        self._signals_fh.flush()

    def _record_ru(self, method: str, n: int = 1) -> None:
        ru = self.ru_meter.record(method, n=n)
        if self.ru_budget is not None:
            self.ru_budget.consume(ru)
            self._maybe_apply_ru_degradation()

    def _apply_degrade_level(self, level: int) -> None:
        """level 0 = no degradation; 1 = step 0 (closing-tx-sender lookups
        disabled) active; 2 = steps 0+1 (also min-excess-multiplier raised
        to 1.5x) active. Idempotent -- safe to call with the pipeline
        already at that level."""
        self.config.fetch_closing_tx_sender = level < 1
        self._min_excess_multiplier = 1.5 if level >= 2 else 1.0

    def _maybe_apply_ru_degradation(self) -> None:
        """R18-C3 + Q1 review fix: once the hourly RU budget is exhausted,
        degrade OPTIONAL, RU-heavy features in a fixed priority order --
        never the `logs` subscription itself (that lives in ws_feed.py and
        is never touched here). Level is RECOMPUTED on every call (every RU-
        consuming event), with hysteresis: degrade one step further when the
        budget is exhausted (tokens <= 0); RECOVER one step when tokens have
        climbed back above _RU_DEGRADE_RECOVER_FRACTION (0.8) of the hourly
        budget. This replaces the original monotonic latch (Q1 adversarial
        finding: a single transient RU burst permanently degraded a whole
        multi-hour session even after the bucket fully refilled) -- a
        degrade->recover->degrade oscillation is possible under a genuinely
        bursty RU load, which is intentional: the ladder should reflect
        CURRENT budget health, not a one-way ratchet."""
        if self.ru_budget is None:
            return
        exhausted = self.ru_budget.exhausted()  # refills internally before checking
        tokens = self.ru_budget.tokens
        recovered = tokens > _RU_DEGRADE_RECOVER_FRACTION * self.ru_budget.budget_per_hour
        old_level = self._ru_degrade_level
        new_level = old_level
        if exhausted and old_level < len(_RU_DEGRADE_STEPS):
            new_level = old_level + 1
        elif recovered and old_level > 0:
            new_level = old_level - 1
        if new_level == old_level:
            return
        self._apply_degrade_level(new_level)
        self._ru_degrade_level = new_level
        direction = "degrade" if new_level > old_level else "recover"
        step = _RU_DEGRADE_STEPS[max(old_level, new_level) - 1]
        self.stats.ru_degradations[step] = self.stats.ru_degradations.get(step, 0) + 1
        logger.warning(
            "RU budget (%.0f/hour, %.1f tokens) -- degradation %s: level %d -> %d (%s)",
            self.ru_budget.budget_per_hour, tokens, direction, old_level, new_level, step,
        )
        self.ru_meter.write_event(
            "ru_degradation_change", direction=direction, level=new_level, tokens=tokens, step=step,
        )

    def _quote_worker_loop(self) -> None:
        """R18-C2 (H2): runs on a background thread. Touches ONLY self.client
        (a stateless-per-call JSON-RPC client; see provider.py's own
        thread-safety note) and read-only self.config fields -- NEVER
        self.stats/self.writer/self.closing_watches/self.store, all of
        which are mutated exclusively from pump_quote_results() on the
        caller's own thread."""
        while True:
            job = self._quote_queue.get()
            if job is _QUOTE_WORKER_SHUTDOWN:
                return
            feed_head_now = self._current_feed_head()
            lag_at_dequeue = (feed_head_now - job.signal.block_number) if feed_head_now is not None else None
            if lag_at_dequeue is not None and lag_at_dequeue > self.config.max_quote_lag_blocks:
                self._quote_results.put(("STALE", job, lag_at_dequeue))
                continue
            try:
                quote = quote_signal(
                    client=self.client, signal=job.signal,
                    pool_meta_cheap=job.meta_cheap, pool_meta_expensive=job.meta_expensive,
                    fee_bps_cheap=int(fee_bps_for(job.meta_cheap)), fee_bps_expensive=int(fee_bps_for(job.meta_expensive)),
                    eth_price_usd=self.config.eth_price_usd, block_hash=job.block_hash,
                    block_number=job.signal.block_number, block_ref_mode=self.config.quote_block_ref_mode,
                    flashloan_cap_wei_by_asset=self.config.flashloan_caps_wei,
                )
            except Exception as e:  # a worker thread must never crash silently or take the process down
                quote = QuoteResult(ok=False, reason=f"ETH_CALL_FAILED:QUOTE_WORKER_EXCEPTION_{type(e).__name__}")
            self._quote_results.put(("QUOTED", job, quote, lag_at_dequeue))

    def pump_quote_results(self) -> List[ShadowOrder]:
        """R18-C2 (H2): drains every quote-worker result that has arrived
        since the last call, NON-BLOCKINGLY, and performs ALL of the
        resulting pipeline-state mutation (stats, ShadowOrder creation/
        writing, governor evaluation, closing-watch registration) here, on
        the CALLER's thread -- never on a worker thread. Safe to call from
        anywhere handle_log()/on_new_head() already run (both are
        single-threaded from this pipeline's point of view)."""
        orders: List[ShadowOrder] = []
        if self._quote_results is None:
            return orders
        while True:
            try:
                item = self._quote_results.get_nowait()
            except queue.Empty:
                break
            if item[0] == "STALE":
                _, job, lag_at_dequeue = item
                self.stats.signals_dropped_stale += 1
                self._write_signal_jsonl(
                    job.signal, status="DROPPED_STALE",
                    lag_blocks_at_signal=job.lag_blocks_at_signal, lag_blocks_at_quote=lag_at_dequeue,
                )
                continue
            _, job, quote, lag_at_dequeue = item
            self.stats.cu_used += job.est_cu
            self._record_ru("eth_call")
            order = self._finalize_quote_result(
                signal=job.signal, meta_cheap=job.meta_cheap, meta_expensive=job.meta_expensive,
                detected_at=job.detected_at, quote=quote, local_quote_latency_ms=None,
                lag_blocks_at_signal=job.lag_blocks_at_signal, lag_blocks_at_quote=lag_at_dequeue,
            )
            if order is not None:
                orders.append(order)
        return orders

    def _finalize_quote_result(
        self, signal: Any, meta_cheap: Dict[str, Any], meta_expensive: Dict[str, Any], detected_at: float,
        quote: Any, local_quote_latency_ms: Optional[float],
        lag_blocks_at_signal: Optional[int], lag_blocks_at_quote: Optional[int],
    ) -> Optional[ShadowOrder]:
        """The shared post-quote tail for BOTH the synchronous path
        (_try_signal calling quote_signal/local_quote_signal inline) and the
        async path (pump_quote_results, after a worker thread's eth_call
        result comes back) -- net-profit sizing, ShadowOrder construction,
        writing, governor evaluation, and closing-watch registration, in one
        place so the two paths cannot silently drift apart."""
        if not quote.ok:
            self.stats.quotes_failed += 1
            bucket = classify_quote_fail_reason(quote.reason)
            self.stats.quote_fail_reasons[bucket] = self.stats.quote_fail_reasons.get(bucket, 0) + 1
            return None
        self.stats.quotes_ok += 1

        if self.config.base_fee_wei is None:
            return None  # cannot price gas in USD without a base-fee input; skip rather than fabricate

        net = compute_net_profit_usd(
            quote=quote, eth_price_usd=self.config.eth_price_usd, base_fee_wei=self.config.base_fee_wei,
            flashloan_cap_wei_by_asset=self.config.flashloan_caps_wei,
        )
        if not net.ok or net.net_profit_usd < self.config.min_net_profit_usd:
            return None

        quote_completed_at = time.time()
        planned_submit_at = quote_completed_at + self.config.submit_latency_ms / 1000.0
        calldata = build_exec_sim_arb_v4_calldata(
            pool_cheap_key=signal.pool_cheap, pool_cheap_meta=meta_cheap,
            fee_bps_cheap=int(fee_bps_for(meta_cheap)),
            pool_expensive_key=signal.pool_expensive, pool_expensive_meta=meta_expensive,
            fee_bps_expensive=int(fee_bps_for(meta_expensive)),
            tok_quote=quote.tok_quote, tok_base=quote.tok_base,
            direction=quote.direction, amount_in=quote.size_quote_units,
        )
        order = ShadowOrder(
            detected_at_utc=detected_at, detected_at_block=signal.block_number,
            quote_completed_at_utc=quote_completed_at, planned_submit_at_utc=planned_submit_at,
            submit_latency_ms_assumed=self.config.submit_latency_ms, target_block=signal.block_number,
            pair_token0=signal.pair[0], pair_token1=signal.pair[1],
            pool_cheap=signal.pool_cheap, pool_expensive=signal.pool_expensive,
            venue_cheap=("v4" if meta_cheap.get("is_v4") else "v3" if meta_cheap.get("is_v3") else "v2"),
            venue_expensive=("v4" if meta_expensive.get("is_v4") else "v3" if meta_expensive.get("is_v3") else "v2"),
            direction=quote.direction, gap_bps=signal.gap_bps, hurdle_bps=signal.hurdle_bps,
            excess_bps=signal.excess_bps, size_in_wei=quote.size_quote_units,
            size_asset=net.size_asset, flashloan_asset=net.size_asset,
            flashloan_amount_wei=quote.size_quote_units, flashloan_cap_wei=net.flashloan_cap_wei,
            gross_profit_usd=net.gross_profit_usd, gas_cost_usd=net.gas_cost_usd,
            gas_estimate_units=DEFAULT_MEDIAN_GAS_USED, gas_price_wei=self.config.base_fee_wei,
            tax_cost_usd=net.tax_cost_usd, est_net_profit_usd=net.net_profit_usd,
            exec_sim_arb_v4_calldata=calldata,
            run_mode=self.config.run_mode, run_id=self.config.run_id,
            quote_model_cheap=quote.model_cheap, quote_model_expensive=quote.model_expensive,
            notes="" if net.within_flashloan_cap else "WARNING: size exceeded flashloan cap check",
            quote_mode=self.config.quote_mode,
            local_quote_latency_ms=local_quote_latency_ms,
            lag_blocks_at_signal=lag_blocks_at_signal,
            lag_blocks_at_quote=lag_blocks_at_quote,
        )
        self.writer.write(order)
        self.stats.shadow_orders_written += 1

        if self.governor is not None:
            order_id = f"{self.config.run_id}:{signal.block_number}:{detected_at:.6f}"
            decision = self.governor.evaluate(order, order_id)
            if decision.allowed:
                self.stats.governor_allowed += 1
            else:
                self.stats.governor_rejected += 1
            if decision.would_allow_if_live:
                self.stats.governor_would_allow_if_live += 1
            if decision.stop:
                self.stats.governor_stopped += 1

        order_key = (order.detected_at_utc, order.target_block, order.pool_cheap, order.pool_expensive, order.direction)
        self._register_closing_watch(order_key, order)

        return order
