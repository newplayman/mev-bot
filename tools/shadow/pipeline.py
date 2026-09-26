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
import os
import re
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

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
from tools.shadow.local_state import LocalStateStore, v4_hooks_nonzero  # noqa: E402
from tools.shadow.quote import DEFAULT_MEDIAN_GAS_USED, quote_signal  # noqa: E402
from tools.shadow.safety import guard_rpc_method  # noqa: E402
from tools.shadow.shadow_order import AtomicRotatingJsonlWriter, ShadowOrder  # noqa: E402
from tools.shadow.verify_local_quote import quote_at_exact_size  # noqa: E402
from tools.shadow.sizing import compute_net_profit_usd, default_flashloan_caps_wei  # noqa: E402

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

    # R16-LOCALQUOTE (default "rpc" -- unchanged pre-existing behavior)
    quote_mode: str = "rpc"
    # R17-SHADOW-403-FIX (default "hash" -- unchanged pre-existing behavior)
    quote_block_ref_mode: str = "hash"
    local_state_refresh_interval_seconds: float = 300.0
    local_state_half_width_words: int = 8
    # R17-LOCALQUOTE-BOOTSTRAP: see LocalStateStore.__init__'s docstring --
    # caps the per-pool ticks()/extsload cost of bootstrapping a window
    # whose tickBitmap scan alone shows more initialized ticks than this.
    local_state_max_initialized_ticks_per_window: int = 150
    # R17-LOCALQUOTE-CORRECTNESS (P3): max age (in blocks, vs. the window's
    # own last_refresh_block) a bootstrap-time window snapshot may be and
    # still be trusted as the price/tick/liquidity source for a local quote
    # when the live per-swap PoolState hasn't been populated for this pool
    # yet -- see local_quote.py::_quote_one_leg. None disables the gate
    # (pre-P3 behavior). Default chosen conservatively: RH chain's own
    # observed block rate is ~10 blocks/s (R17_SHADOW_403_RCA), so 50 blocks
    # is ~5s -- generous relative to the eager-bootstrap-to-first-signal gap
    # this is meant to bound, while still well inside Chainstack free-plan's
    # ~100-150-block recent-block eth_call window (so a legitimately-stale
    # window fails closed to eth_call long before the RPC itself would
    # start rejecting that block anyway).
    local_state_max_snapshot_age_blocks: Optional[int] = 50
    v2_fee_table: Optional[Dict[str, Any]] = None
    tax_probe_cache: Optional[Dict[str, Any]] = None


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
    # R17-LOCALQUOTE-CORRECTNESS (P2): the local+verify audit's OWN eth_call
    # is still cu_budget-gated (see _try_signal) -- counted separately from
    # quotes_skipped_cu_budget (which is the rpc/fallback quote path's own
    # gate) so the two budget-exhaustion sites are distinguishable in stats.
    quotes_local_verify_skipped_cu_budget: int = 0
    local_fallback_reasons: Dict[str, int] = field(default_factory=dict)
    mint_burn_modify_liquidity_logs_applied: int = 0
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

    def record(self, block_number: int, wall_utc: float) -> None:
        if block_number in self._table:
            return
        self._table[block_number] = wall_utc
        self._dirty = True
        if len(self._table) > self._prune_keep_recent * 2:
            self._prune()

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
                max_initialized_ticks_per_window=config.local_state_max_initialized_ticks_per_window,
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

        # R16-SHADOW-OHIO in-process reconciliation state
        self.block_time_table = BlockLocalTimeTable()
        self.closing_watches: Dict[Tuple, ClosingWatch] = {}
        self.last_known_block: Optional[int] = None
        self._closing_fh = None
        if closing_out_path is not None:
            closing_out_path.parent.mkdir(parents=True, exist_ok=True)
            self._closing_fh = open(closing_out_path, "a", encoding="utf-8")

    def finalize_all_remaining(self, reason: str) -> None:
        """Call at shutdown: every still-pending ClosingWatch is written out as
        STILL_OPEN with the given reason, rather than silently dropped (a
        watch that never resolved is real information -- an unrecorded one
        looks identical to a bug)."""
        for key in list(self.closing_watches.keys()):
            watch = self.closing_watches[key]
            self._finalize_closing(watch, "STILL_OPEN", reason)

    def close(self) -> None:
        if self._closing_fh is not None:
            self._closing_fh.close()

    # ---- block-time bookkeeping, called from both the logs path and the
    # optional newHeads path (tools/shadow/runner.py wires both in) ----

    def on_new_head(self, block_number: int, received_monotonic_ns: int) -> None:
        self.block_time_table.record(block_number, time.time())
        if self.last_known_block is None or block_number > self.last_known_block:
            self.last_known_block = block_number
        self._sweep_still_open()

    def _note_block(self, block_number: int) -> None:
        self.block_time_table.record(block_number, time.time())
        if self.last_known_block is None or block_number > self.last_known_block:
            self.last_known_block = block_number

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
        estimated_submit_block: Optional[int] = None,
    ) -> None:
        tx_from, tx_from_status, tx_type = (None, "N/A", None)
        if closing_tx_hash:
            tx_from, tx_from_status, tx_type = self._lookup_tx_sender(closing_tx_hash)

        record = {
            "schema_version": "r16-shadow-ohio-live-reconcile/1.1",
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
        for key in [k for k, w in self.closing_watches.items() if updated_pool in (w.pool_cheap, w.pool_expensive)]:
            watch = self.closing_watches.get(key)
            if watch is None:
                continue
            state_cheap = self.store.states.get(watch.pool_cheap)
            state_exp = self.store.states.get(watch.pool_expensive)
            if state_cheap is None or state_exp is None or state_cheap.price <= 0 or state_exp.price <= 0:
                continue
            lo, hi = (state_cheap.price, state_exp.price) if state_cheap.price <= state_exp.price else (state_exp.price, state_cheap.price)
            gap_bps_now = (hi - lo) / lo * 10000.0
            if gap_bps_now <= watch.hurdle_bps:
                closing_block = max(state_cheap.block_number, state_exp.block_number)
                closing_state = state_cheap if state_cheap.block_number >= state_exp.block_number else state_exp
                verdict, reason, est_block = self._judge_closing_verdict(watch, closing_block)
                if verdict == "STILL_OPEN":
                    continue  # defer: keep the watch open, re-check on a later block once we have a time anchor
                self._finalize_closing(
                    watch, verdict, reason, closing_block=closing_block,
                    closing_tx_hash=closing_state.tx_hash, closing_tx_index=None,
                    closing_log_index=closing_state.log_index, estimated_submit_block=est_block,
                )

    def _sweep_still_open(self) -> None:
        if self.last_known_block is None:
            return
        for key in [k for k, w in self.closing_watches.items()
                    if self.last_known_block - w.target_block > self.config.closing_horizon_blocks]:
            watch = self.closing_watches[key]
            self._finalize_closing(
                watch, "STILL_OPEN",
                f"no closing event within --closing-horizon-blocks={self.config.closing_horizon_blocks} "
                f"of target_block={watch.target_block} (last_known_block={self.last_known_block})",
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
        if self._try_apply_liquidity_event(log):
            return []

        pool_addr_before = (log.get("address") or "").lower()
        updated = self.store.update_from_log(log, received_monotonic_ns=received_monotonic_ns)
        if updated is None:
            if pool_addr_before in self.watchlist:
                self.stats.logs_skipped_undecodable += 1
            else:
                self.stats.logs_skipped_unknown_pool += 1
            return []

        self.stats.logs_applied += 1
        if self.stats.first_block is None or updated.block_number < self.stats.first_block:
            self.stats.first_block = updated.block_number
        if self.stats.last_block is None or updated.block_number > self.stats.last_block:
            self.stats.last_block = updated.block_number
        self._note_block(updated.block_number)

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

    def eager_bootstrap_local_state(
        self, top_n: Optional[int] = None, rps_limit: float = 15.0,
        current_block: Optional[int] = None, sleep_fn: Any = time.sleep,
    ) -> Dict[str, int]:
        """
        R17-LOCALQUOTE-BOOTSTRAP: proactively bootstrap the local tick window
        for the highest-usd_volume non-hooked V3/V4 watchlist pools BEFORE
        their first signal, instead of relying solely on the reactive lazy
        path in _try_signal (which only warms a pool's window AFTER its
        first signal has already fallen back to eth_call once -- see that
        method's comment). Combined with local_quote.py's window-snapshot
        price fallback (see that module's _quote_one_leg), a pool bootstrapped
        here can go local on its very first signal instead of needing a
        second one.

        Called once at startup (see tools/shadow/runner.py), NOT on the
        per-log hot path. Rate-limited to <= rps_limit eth_call requests/sec
        (default 15, well under Chainstack free-plan's 25 RPS cap, leaving
        headroom for the live per-signal quote/verify path running
        concurrently) via a simple monotonic-clock throttle -- sleep_fn is
        injectable so tests can assert on call spacing without a real sleep.
        Stops once self.config.cu_budget is exhausted (same ledger
        _ensure_local_window uses) or top_n pools have been attempted,
        whichever comes first; top_n=None attempts every eligible pool
        (bounded only by the CU budget).

        Returns a small counters dict for the caller to log -- this function
        does no logging/printing itself.
        """
        counters = {
            "attempted": 0, "initialized": 0, "skipped_not_due": 0,
            "skipped_v2_or_hooked": 0, "skipped_missing_fee_or_spacing": 0,
            "skipped_cu_budget": 0,
        }
        if self.local_state_store is None:
            return counters

        candidates = [
            meta for meta in self.watchlist.values()
            if (meta.get("is_v3") or meta.get("is_v4")) and not v4_hooks_nonzero(meta)
        ]
        counters["skipped_v2_or_hooked"] = len(self.watchlist) - len(candidates)
        candidates.sort(key=lambda m: float(m.get("usd_volume") or 0.0), reverse=True)
        if top_n is not None:
            candidates = candidates[:top_n]

        min_interval_s = (1.0 / rps_limit) if rps_limit and rps_limit > 0 else 0.0
        last_call_monotonic: Optional[float] = None

        for meta in candidates:
            pool_key = meta.get("pool", "")
            if not self.local_state_store.needs_refresh(pool_key, current_block):
                counters["skipped_not_due"] += 1
                continue
            if meta.get("fee") is None or (meta.get("is_v4") and meta.get("tickSpacing") is None):
                counters["skipped_missing_fee_or_spacing"] += 1
                continue

            est_bootstrap_cu = CU_WEIGHTS.get("eth_call", 26) * (2 * self.config.local_state_half_width_words + 4)
            if self.config.cu_budget is not None and self.stats.cu_used + est_bootstrap_cu > self.config.cu_budget:
                counters["skipped_cu_budget"] += 1
                break  # budget exhausted: stop the eager scan entirely, same reasoning as the lazy path

            if last_call_monotonic is not None and min_interval_s > 0:
                elapsed = time.monotonic() - last_call_monotonic
                if elapsed < min_interval_s:
                    sleep_fn(min_interval_s - elapsed)
            last_call_monotonic = time.monotonic()

            fee_pips = int(meta["fee"])
            pool_key_lower = pool_key.lower()
            if meta.get("is_v4"):
                from tools.shadow.pool_watchlist import V4_POOL_MANAGER_ADDRESS
                win = self.local_state_store.init_v4_window(
                    self.client, pool_key_lower, V4_POOL_MANAGER_ADDRESS, int(meta["tickSpacing"]), fee_pips,
                    block_ref="latest", current_block=current_block,
                )
            else:
                win = self.local_state_store.init_v3_window(
                    self.client, pool_key_lower, None, fee_pips, block_ref="latest", current_block=current_block,
                )
            self.stats.cu_used += est_bootstrap_cu
            counters["attempted"] += 1
            if win.initialized:
                counters["initialized"] += 1
        return counters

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

        # R17-LOCALQUOTE-CORRECTNESS (P2): est_cu is the cost of a REAL
        # eth_call. Local quoting (quote_mode != "rpc") is pure in-memory
        # computation with ZERO network I/O -- it must never be blocked by
        # cu_budget, which exists only to bound actual RPC spend. The
        # pre-fix code checked cu_budget HERE, before even looking at
        # quote_mode, so a zero-cost local quote was skipped purely because
        # an EARLIER eth_call (bootstrap, or a prior rpc-mode quote on a
        # different signal) had already exhausted the budget -- a live run
        # showed quotes_skipped_cu_budget=5584 while cu_used=39988/40000,
        # the overwhelming majority of which would otherwise have been
        # free local quotes (see R17_LOCALQUOTE_CORRECTNESS_CN.md P2). The
        # budget is now checked individually at each of the two places that
        # actually spend it below: the local+verify audit's own eth_call,
        # and the rpc/fallback quote_signal eth_call.
        est_cu = CU_WEIGHTS.get("eth_call", 26)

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
                v2_fee_table=self.config.v2_fee_table, current_block=signal.block_number,
                max_window_snapshot_age_blocks=self.config.local_state_max_snapshot_age_blocks,
            )
            local_quote_latency_ms = local_result.latency_ms
            if local_result.quote.ok:
                self.stats.quotes_local_ok += 1
                quote = local_result.quote
                if self.config.quote_mode == "local+verify":
                    # Post-hoc audit ONLY -- fired after the local result has
                    # already been decided on; never gates the decision. Its
                    # own eth_call CU cost IS a real RPC cost, so (unlike the
                    # local decision above) it is still gated by cu_budget --
                    # "decouple budget from local quoting" does not mean
                    # "never enforce budget on the audit's own eth_call".
                    if self.config.cu_budget is not None and self.stats.cu_used + est_cu > self.config.cu_budget:
                        self.stats.quotes_local_verify_skipped_cu_budget += 1
                    else:
                        self.stats.quotes_local_verify_attempted += 1
                        self.stats.cu_used += est_cu
                        # R17-LOCALQUOTE-CORRECTNESS (P1 root cause): verify
                        # MUST price the SAME amount_in local already chose
                        # (quote.size_quote_units) -- see
                        # verify_local_quote.py::quote_at_exact_size's
                        # module-level comment for why quote_signal() (a
                        # fixed discrete AMOUNT_GRID_USDG, quoter picks its
                        # own best tier) cannot be reused here: it verifies
                        # a DIFFERENT trade size, which alone explained a
                        # live run's 8/8 (100%) mismatch. tok_quote/tok_base/
                        # decimals are taken from `quote` (local's own
                        # result), never re-derived, so the two paths cannot
                        # disagree on token order/zeroForOne either.
                        verify_quote = quote_at_exact_size(
                            client=self.client, signal=signal, pool_meta_cheap=meta_cheap, pool_meta_expensive=meta_expensive,
                            fee_bps_cheap=int(fee_bps_for(meta_cheap)), fee_bps_expensive=int(fee_bps_for(meta_expensive)),
                            tok_quote=quote.tok_quote, tok_base=quote.tok_base, decimals=quote.tok_quote_decimals,
                            amount_in=quote.size_quote_units, block_hash=block_hash,
                            block_number=signal.block_number, block_ref_mode=self.config.quote_block_ref_mode,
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
                # R17-LOCALQUOTE-BOOTSTRAP: "MISSING_V3V4_STATE" added as a
                # defensive net alongside the pre-existing three reasons --
                # with local_quote.py's window-snapshot fallback (see that
                # module's _quote_one_leg), a bootstrapped window's own
                # sqrt_price_x96/tick/liquidity are never None, so this
                # reason should now be effectively unreachable in practice;
                # kept here in case a future edit reintroduces a path where
                # window.initialized=True but its snapshot fields are absent.
                if ("NOT_INITIALIZED" in reason or "NO_LOCAL_TICK_WINDOW" in reason
                        or "STATE_RANGE_INCOMPLETE" in reason or "MISSING_V3V4_STATE" in reason):
                    self._ensure_local_window(meta_cheap, signal.block_number)
                    self._ensure_local_window(meta_expensive, signal.block_number)
                # Fall through to the eth_call path below, exactly like "rpc"
                # mode -- local quoting is a fast-path optimization, not a
                # replacement for eth_call's ability to quote ANY pool.

        if quote is None:
            # R17-LOCALQUOTE-CORRECTNESS (P2): this IS a real eth_call
            # (either genuine "rpc" mode, or "local"/"local+verify" mode
            # falling back after local quoting failed) -- gated by
            # cu_budget exactly as before this task, just moved here from
            # the top of the function so it no longer also blocks the
            # zero-cost local decision above.
            if self.config.cu_budget is not None and self.stats.cu_used + est_cu > self.config.cu_budget:
                self.stats.quotes_skipped_cu_budget += 1
                return None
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
