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

import copy
from datetime import datetime, timezone
import json
import logging
import math
import os
import queue
import random
import bisect
import re
import sys
import threading
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable, Deque, Dict, List, Optional, Set, Tuple

logger = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.alchemy_audit_client import CU_WEIGHTS  # noqa: E402
from tools.live.arbplan import (  # noqa: E402
    build_arb_plan, encode_execute_arb_calldata, leg_spec_from_pool_meta,
    build_guards_for_plan, encode_execute_arb_guarded,
)

from tools.live.governor import Governor  # noqa: E402
from tools.radar_full_scanner import USDC_ADDR, USDG_ADDR, WETH_ADDR, normalize_token_addr  # noqa: E402
from tools.shadow.amm_math.v2_math import resolve_v2_fee  # noqa: E402
from tools.shadow.amm_state import PoolState, PoolStateStore  # noqa: E402
from tools.shadow.calldata import build_exec_sim_arb_v4_calldata  # noqa: E402
from tools.shadow.detect import judge_pair  # noqa: E402
from tools.shadow.local_quote import local_quote_signal  # noqa: E402
from tools.shadow.hook_policy import EMPTY, HookPolicy  # noqa: E402
from tools.shadow.local_state import LocalStateStore, canonical_pool_key, v4_hooks_nonzero, _eth_call_raw  # noqa: E402
from tools.shadow.provider import (  # noqa: E402
    PRIORITY_BOOTSTRAP, PRIORITY_SIDE, RATE_LIMITED_LOCAL, PriorityClient, call_with_priority, is_local_rate_limited,
)
from tools.shadow.slipstream_fee import (  # noqa: E402
    PENDING_MAX_AGE_S as SLIPSTREAM_PENDING_MAX_AGE_S,
    PENDING_MAX_BLOCKS as SLIPSTREAM_PENDING_MAX_BLOCKS,
    DEFAULT_SLIPSTREAM_FACTORIES,
    SEL_GET_FEE,
    SlipstreamPoolTracker,
    compute_slipstream_fee,
)
from tools.shadow.quote import (  # noqa: E402
    DEFAULT_MEDIAN_GAS_USED, QuoteResult, lookup_cached_tax_status, quote_signal,
)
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

# R18-C4 (M1): the ONLY in-repo committed source of a REAL, execution-derived
# median gas figure for this arb shape -- reports/audit8/INCUMBENT_REALIZED.json
# (STRICT_CYCLIC_NET_DELTA_ACCOUNTING over 625 real, receipt-verified cyclic
# arbitrages, see that file's own `summary`/`samples`) records
# summary.median_gas_used=474834, which is the SAME number
# tools.shadow.quote.DEFAULT_MEDIAN_GAS_USED already carries as its own
# "Lane-E empirical default" -- i.e. the existing hardcoded default already
# IS the real measured figure this task asked to source from execution
# evidence; this loader makes that provenance explicit (gas_source records
# exactly which file/field it came from) instead of leaving it as an
# unattributed literal, and reports/audit8/ itself is never modified by this
# module (read-only).
DEFAULT_GAS_EVIDENCE_FILE = ROOT / "reports" / "audit8" / "INCUMBENT_REALIZED.json"
# Nit (PR #60 review): single constant for the "no real evidence file"
# fallback gas_source string -- was a repeated f-string literal at both the
# fallback return below and _finalize_quote_result's own `gas_source=`
# default.
DEFAULT_GAS_SOURCE_FALLBACK = f"DEFAULT_MEDIAN_GAS_USED:{DEFAULT_MEDIAN_GAS_USED}"

# R18-C4 (PR #60 review): the tax-cost methodology tag recorded on every
# order (see _finalize_quote_result's tax_cost_usd computation for the full
# explanation of exactly which transfers this sums and why it is
# deliberately pessimistic). A module-level constant (not an inline
# literal) so a future second tax model, if one is ever added, has an
# obvious place to be named alongside this one.
TAX_MODEL_CONSERVATIVE_BOTH_LEGS = "CONSERVATIVE_BOTH_LEGS"

# R19-GOV: shadow mode never executes anything, so a LOSE/TIE closing verdict
# has no real on-chain gas spend to feed the wired Governor's
# record_outcome() with (see _record_governor_simulated_outcome below). A
# real submitted arbitrage tx that reverts or loses the block race still
# burns SOME gas (calldata + whatever of the revert path executes before
# reverting) -- never the full successful-execution estimate (that is a
# WIN's number), and never zero (broadcast + a partial revert path is not
# free). This fraction is an explicit ESTIMATE for the governor's own
# simulated accounting, not a claimed measurement of any real transaction --
# it exists so the governor's shadow-mode trace does not silently understate
# (a 0.0 fraction) or overstate (a 1.0 fraction) what a live run's failed
# attempts would actually have cost.
GOVERNOR_FAILED_ATTEMPT_GAS_FRACTION = 0.3

# R19-PLAN: how far past a ShadowOrder's own planned_submit_at_utc the
# recorded ArbPlan.deadline is set to. This is a SHADOW-ONLY calldata
# capture (nothing here is ever signed or submitted -- see
# tools.live.arbplan's module docstring), so any reasonable fixed buffer is
# fine; 120s comfortably covers the assumed --submit-latency-ms plus normal
# RPC/mempool jitter without the deadline field itself needing to be exact.
ARBPLAN_DEADLINE_BUFFER_SECONDS = 120.0


def _hex_to_int(val: Any) -> Optional[int]:
    """Safely converts hex string or int to int, or returns None."""
    if val is None:
        return None
    if isinstance(val, int):
        return val
    try:
        return int(val, 16) if isinstance(val, str) else int(val)
    except (ValueError, TypeError):
        return None


def load_default_gas_estimate(evidence_file: Path = DEFAULT_GAS_EVIDENCE_FILE) -> Tuple[int, str]:
    """
    Returns (median_gas_used, gas_source). Tries the committed, real-
    execution-evidence file first; falls back to
    tools.shadow.quote.DEFAULT_MEDIAN_GAS_USED (clearly labeled as such, NOT
    silently presented as measured) if that file is missing/unreadable or
    its median_gas_used field is absent/non-positive. Never invents a
    number: the fallback is the pre-existing constant this codebase already
    used everywhere, unchanged.
    """
    try:
        with open(evidence_file, "r", encoding="utf-8") as f:
            data = json.load(f)
        median = data.get("summary", {}).get("median_gas_used")
        if median is not None and int(median) > 0:
            return int(median), f"{evidence_file.relative_to(ROOT)}:summary.median_gas_used={int(median)}"
    except Exception:
        pass
    return DEFAULT_MEDIAN_GAS_USED, DEFAULT_GAS_SOURCE_FALLBACK

# R16-LOCALQUOTE: valid --quote-mode values. "rpc" (default) is BYTE-FOR-BYTE
# the pre-R16-LOCALQUOTE behavior -- every eth_call quote path, cost, and
# ShadowOrder field is unchanged unless a caller explicitly opts into "local"
# or "local+verify" (see tools/shadow/runner.py / replay.py --quote-mode).
QUOTE_MODES = ("rpc", "local", "local+verify", "local2")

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


_JSONRPC_MESSAGE_RE = re.compile(r"""['"]message['"]:\s*(?:'([^']*)'|"([^"]*)")""")
QUOTE_FAIL_MESSAGE_MAX_CHARS = 80
QUOTE_FAIL_MESSAGE_MAX_KEYS = 50


def extract_quote_fail_message(reason: str) -> Optional[str]:
    """R20-S3FIX: the human-readable error message (first
    QUOTE_FAIL_MESSAGE_MAX_CHARS chars) behind an "ETH_CALL_FAILED:" quote
    reason, or None for any other reason. classify_quote_fail_reason() keeps
    only the JSON-RPC CODE, so S2b's 14,520 ETH_CALL_FAILED:JSONRPC_-32000
    failures could not be told apart (historical-state-missing vs. execution
    timeout vs. ...); this preserves the message for a bounded counter
    (PipelineStats.quote_fail_messages) WITHOUT changing the bucket string.
    Uses the JSON-RPC error object's own "message" when present, else the
    raw text after the prefix."""
    if not reason.startswith("ETH_CALL_FAILED:"):
        return None
    body = reason[len("ETH_CALL_FAILED:"):].strip()
    m = _JSONRPC_MESSAGE_RE.search(body)
    msg = next((g for g in m.groups() if g is not None), body) if m else body
    return msg[:QUOTE_FAIL_MESSAGE_MAX_CHARS]


def count_quote_fail_message(counts: Dict[str, int], reason: str) -> None:
    """R20-S3FIX: bumps `counts` (PipelineStats.quote_fail_messages) for
    `reason`'s error message; at most QUOTE_FAIL_MESSAGE_MAX_KEYS distinct
    keys, every further new message is folded into "__other__"."""
    msg = extract_quote_fail_message(reason)
    if msg is None:
        return
    if msg not in counts and len(counts) >= QUOTE_FAIL_MESSAGE_MAX_KEYS:
        msg = "__other__"
    counts[msg] = counts.get(msg, 0) + 1


def _quote_dropped_locally(quote: Any) -> bool:
    """R20-RPS: True iff `quote` failed because the local RPC rate limiter dropped its
    eth_call (never sent -> no CU/RU accounting)."""
    return getattr(quote, "reason", None) == f"ETH_CALL_FAILED: {RATE_LIMITED_LOCAL}"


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
        if body == RATE_LIMITED_LOCAL:
            # R20-RPS: dropped by the LOCAL rpc rate limiter (request never sent).
            return f"ETH_CALL_FAILED:{RATE_LIMITED_LOCAL}"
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


def _hooks_field_nonzero(meta: Dict[str, Any]) -> bool:
    """
    Returns True iff a V4 pool meta's registry 'hooks' field parses to a
    well-formed, non-zero hex value, regardless of whether it is allowlisted.
    Used for ETH price source filtering (C7) to always exclude hooked pools.
    """
    hooks = meta.get("hooks")
    if not isinstance(hooks, str) or not hooks.strip():
        return False
    try:
        val = int(hooks.strip().lower(), 16)
    except ValueError:
        return False
    return val != 0


def _hooks_field_is_hook_risk(meta: Dict[str, Any]) -> bool:
    """
    Returns True iff a V4 pool meta's registry 'hooks' field parses to a
    well-formed, non-zero hex value and the pool has not been allowlisted (hook_tier)
    -- i.e. iff tools.rh_radar_rollup's classify_v4_hook would tag this leg HOOK_RISK
    (not CLEAN, not UNKNOWN_HOOKS).

    Deliberately does NOT use tools.shadow.local_state.v4_hooks_nonzero: that
    classifier fails open (treats a missing/blank/non-hex 'hooks' value as
    hooked whenever it isn't in its own narrow zero-value string set, e.g.
    a malformed or whitespace-only field), which silently disagrees with
    classify_v4_hook's conservative UNKNOWN_HOOKS-for-anything-unparseable
    behavior -- exactly the live/offline hook-risk drift PR #80 (a4a1028)
    fixed for --exclude-hooked-v4's own hooks-field parser
    (pool_watchlist._v4_hooks_field_status). This is a field-for-field
    mirror of THAT parser (isinstance/strip/int(s, 16)), kept local rather
    than importing tools.rh_radar_rollup.classify_v4_hook or reaching into
    pool_watchlist's private helper, so a pool this function calls
    hook-risk is always the SAME pool the offline HOOK_RISK/HOOK_UNKNOWN
    gate tagging (tools/shadow/gate_check.py, tools/shadow/daily_report.py)
    would call HOOK_RISK -- a missing/blank/non-hex hooks value is
    UNKNOWN_HOOKS there, not HOOK_RISK, so it must not count as 'v4h' here
    either.
    """
    if meta.get("hook_tier") or meta.get("hook_model"):
        return False
    return _hooks_field_nonzero(meta)


def pool_venue_label(meta: Optional[Dict[str, Any]]) -> str:
    """
    Returns the venue label for a pool's metadata: 'v2', 'v3', 'v4', or 'v4h'
    (if V4 with a hooks field that classify_v4_hook would call HOOK_RISK --
    see _hooks_field_is_hook_risk), or 'unknown' if metadata is absent.
    """
    if not meta:
        return "unknown"
    venue_str = str(meta.get("venue") or meta.get("venue_cheap") or meta.get("venue_expensive") or "").strip().lower()
    if meta.get("is_v4") or "v4" in venue_str:
        if _hooks_field_is_hook_risk(meta):
            return "v4h"
        return "v4"
    if meta.get("is_v3") or "v3" in venue_str:
        return "v3"
    if "v2" in venue_str:
        return "v2"
    if venue_str == "unknown":
        return "unknown"
    return "v2"


def pool_type_bucket_for_pair(
    meta_a: Optional[Dict[str, Any]],
    meta_b: Optional[Dict[str, Any]],
) -> str:
    """
    Computes the pool-type pair bucket label (e.g. 'v2/v3', 'v3/v4', 'v2/v4h'),
    sorting the two legs' venue labels exactly as tools/shadow/sensitivity.py
    pool_type_bucket sorts venues, with 'v4h' tagging a V4 leg whose hooks
    field classify_v4_hook would call HOOK_RISK (see
    _hooks_field_is_hook_risk).
    """
    venues = sorted([pool_venue_label(meta_a), pool_venue_label(meta_b)])
    return "/".join(venues)


def utc_hour_key(ts: Optional[float] = None) -> str:
    """Returns the UTC hour string in 'YYYY-MM-DDTHH' format."""
    t = time.time() if ts is None else ts
    return datetime.fromtimestamp(t, tz=timezone.utc).strftime("%Y-%m-%dT%H")


def pair_is_priceable(pair: Tuple[str, str]) -> bool:
    """Mirrors tools.shadow.quote.quote_signal's own tok_quote resolution
    (USDG/USDC/WETH-or-nothing) EXACTLY, so a signal this returns False for
    is GUARANTEED to fail quote_signal with UNPRICED_TOKEN_PAIR and zero
    eth_call cost -- filtering it here before quotes_attempted is
    incremented (see _try_signal) stops it from inflating the eth_call
    failure rate with failures that were never attempted against the chain
    at all."""
    return USDG_ADDR in pair or USDC_ADDR in pair or WETH_ADDR in pair


_KNOWN_TOKEN_DECIMALS = {WETH_ADDR: 18, USDG_ADDR: 6, USDC_ADDR: 6}


def eth_price_usd_from_pool_state(state: PoolState) -> Optional[float]:
    """
    R18-C4 (M1): PoolState.price is a RAW ratio -- "raw pair[1] units per
    raw pair[0] unit" (see amm_state.parse_pool_price_from_log's own
    docstring), i.e. NOT decimal-adjusted; this is fine for judge_pair's
    cross-pool gap_bps comparison (same pair, same decimals on both sides,
    so the scaling factor cancels out) but is NOT directly usable as a
    human/USD price. Converts it properly using each side's REAL, known
    ERC20 decimals (WETH=18, USDG/USDC=6 -- the same convention
    tools.shadow.quote.quote_signal's own `decimals` variable already uses)
    -- returns None for any pair this pipeline does not already know both
    sides' decimals for, rather than guessing.
    """
    pair0, pair1 = state.pair
    dec0 = _KNOWN_TOKEN_DECIMALS.get(pair0)
    dec1 = _KNOWN_TOKEN_DECIMALS.get(pair1)
    if dec0 is None or dec1 is None or state.price <= 0:
        return None
    human_price = state.price * (10 ** (dec0 - dec1))  # human units of pair[1] per 1 unit of pair[0]
    if pair0 == WETH_ADDR:
        return human_price  # already "stable per 1 WETH"
    if pair1 == WETH_ADDR:
        return (1.0 / human_price) if human_price > 0 else None  # human_price is "WETH per 1 stable unit"
    return None


def pool_state_snapshot(state: PoolState) -> Dict[str, Any]:
    """R18-C5: everything an OFFLINE, zero-RPC re-judgment of this signal's
    quote would need to know about ONE pool's state at the instant the
    signal fired -- sqrtPriceX96/tick/liquidity (V3/V4) or reserve0/reserve1
    (V2), plus the block/tx/logIndex that produced it. Snapshotted (never a
    live reference into PoolStateStore, which keeps mutating) at signal-
    detection time, before quote_signal/local_quote_signal ever runs."""
    # getattr(..., None) throughout: some existing unit tests construct a
    # lightweight fake/partial state object (not a full amm_state.PoolState)
    # for their own narrow purpose -- this snapshot must never crash on one
    # of those, it just carries whatever fields the object actually has.
    return {
        "pool": getattr(state, "pool", None), "venue": getattr(state, "venue", None),
        "block_number": getattr(state, "block_number", None),
        "tx_hash": getattr(state, "tx_hash", None), "log_index": getattr(state, "log_index", None),
        "price": getattr(state, "price", None),
        "reserve0": getattr(state, "reserve0", None), "reserve1": getattr(state, "reserve1", None),
        "sqrt_price_x96": getattr(state, "sqrt_price_x96", None), "liquidity": getattr(state, "liquidity", None),
        "tick": getattr(state, "tick", None),
        "updated_wall_utc": getattr(state, "updated_wall_utc", None),
        # R19-LQ: see amm_state.PoolState.logs_in_block's docstring -- used
        # by pipeline.py's local+verify block to flag
        # verify_state_basis_mismatch_possible on a signal whose pool(s) saw
        # more than one log within the signal's own block.
        "logs_in_block": getattr(state, "logs_in_block", None),
    }


def _verify_diff_stats(local_val: int, verify_val: int) -> Tuple[int, Optional[float]]:
    """R19-LQ: abs/rel deviation of ONE eth_call-verified figure (leg1_out,
    leg2_out, or gross_profit_quote_units) from local's own value for the
    SAME size -- used by pipeline.py's local+verify block. rel_diff is None
    only in the degenerate case local_val==0 and verify_val!=0 (a relative
    deviation off a zero base is undefined, not infinite-but-real)."""
    abs_diff = abs(local_val - verify_val)
    if local_val != 0:
        rel_diff: Optional[float] = abs_diff / abs(local_val)
    else:
        rel_diff = 0.0 if abs_diff == 0 else None
    return abs_diff, rel_diff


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


@dataclass
class FeeResolution:
    """R18-C4 (M1): replaces the pre-existing bare-float fee_bps_for(), which
    hardcoded EVERY V2 pool's fee at 30bps regardless of its real,
    per-factory fee -- a systematically optimistic bug for the (documented,
    non-trivial) share of V2 forks that do NOT charge 30bps: an inflated
    fee inflates hurdle_bps, which can silently suppress a real signal, and
    a deflated one does the opposite (a fabricated-optimistic false
    signal)."""
    ok: bool
    fee_bps: float
    fee_status: str  # "VERIFIED" | "UNVERIFIED" | "UNRESOLVED"
    source: str


def fee_bps_for(meta: Dict[str, Any], v2_fee_table: Optional[Dict[str, Any]] = None) -> FeeResolution:
    if meta.get("is_v4") or meta.get("is_v3"):
        fee = meta.get("fee", 0)
        # V3/V4's `fee` field is the pool's OWN on-chain fee tier (pips),
        # read straight from the registry -- an exact, known value, not an
        # assumption the way V2's factory-fee guess is. Always "VERIFIED".
        return FeeResolution(
            ok=True, fee_bps=fee / 100.0, fee_status="VERIFIED",
            source="pool_registry.json.fee (on-chain fee tier, pips)",
        )
    res = resolve_v2_fee(meta, fee_table=v2_fee_table)
    if not res.ok:
        return FeeResolution(ok=False, fee_bps=0.0, fee_status="UNRESOLVED", source=res.reason)
    fee_bps = res.fee_numerator / res.fee_denominator * 10000.0
    return FeeResolution(
        ok=True, fee_bps=fee_bps, fee_status=("VERIFIED" if res.verified else "UNVERIFIED"), source=res.source,
    )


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
    # "live" | "replay" -- purely provenance metadata recorded on every
    # ShadowOrder.run_mode, describing WHICH FEED drove this run (a live
    # real-time WS connection vs. an offline historical replay). It does NOT
    # mean real trading is enabled: that is governed exclusively by
    # tools/live/governor.py's Governor (LIVE_TRADING env AND the CLI's
    # --governor-live-trading-config-flag must BOTH be true -- see
    # SignalPipeline.__init__'s own min_net_profit_usd assertion, which is
    # keyed on that Governor gate, not on this field).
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
    # R20-LPAUDIT: local prescreen mode ("off" | "audit"). Default "off".
    local_prescreen: str = "off"
    local_audit_path: Optional[Path] = None
    local_audit_max_rows: int = 200000
    # audit-only: max local estimates per wall-clock second (excess is counted
    # and skipped, never queued) -- bounds the caller-thread CPU spent on it.
    local_audit_max_per_sec: int = 200
    # audit-only: a window older than this is re-bootstrapped in the
    # background (non-blocking; the old window keeps serving until the new one
    # lands). --quote-mode local keeps using local_state_refresh_interval_seconds.
    local_state_refresh_seconds: float = 1800.0
    local_bootstrap_request_cap: int = 60000
    local_bootstrap_workers: int = 2
    # audit-only: a pool whose bootstrap/refresh failed is not retried for this long.
    # R20-LBATCH: default 300 -> 60, plus 0-20% random jitter (see local_bootstrap_cooldown_jitter).
    local_bootstrap_cooldown_seconds: float = 60.0
    local_bootstrap_cooldown_jitter: float = 0.2
    # audit-only: the pinned snapshot block is taken from the feed head when a worker
    # DEQUEUES the job; a job aborts (pin_expired) as soon as feed_head - pinned exceeds this
    # many blocks (the free RPC tier only serves the most recent ~100-150 blocks).
    # R20-LBATCH: 80 -> 200 (batch bootstrap needs <= 3 requests; the old per-field path took ~13 s;
    # review MAJOR-1: 600 would exceed the free tier's ~100-150 served recent blocks).
    local_bootstrap_max_pin_age_blocks: int = 200
    # R20-LBATCH: "batch" (Multicall3 / extsload(bytes32[]), <= 3 requests per pool) | "legacy" (one
    # eth_call per field). The runner CLI defaults to "batch"; this dataclass default stays "legacy"
    # so every pre-existing caller/test that scripts per-field eth_call fakes is unchanged.
    local_bootstrap_mode: str = "legacy"
    # R20-LBATCH: max sub-calls (V3) / slots (V4) per batched request; larger sets are split.
    local_bootstrap_multicall_max_subcalls: int = 256
    # audit-only: bounded bootstrap queue; excess requests are counted and dropped.
    local_bootstrap_queue_max: int = 64
    # audit-only: CPU-time budget (ms of estimate CPU per wall-clock second); 0 disables.
    local_audit_max_cpu_ms_per_sec: float = 100.0
    # R20-LQFIX (audit-only, default False = both directions are always estimated, audit
    # semantics unchanged): skip a direction whose fee-adjusted mid-price round trip loses
    # more than 50 bps (at least one direction is always evaluated).
    local_prescreen_prune_directions: bool = False
    # audit-only: +/- fraction of random jitter on each window's refresh age.
    local_state_refresh_jitter: float = 0.2
    # R20-LPON: on-mode prescreen parameters
    prescreen_m_abs_usd: float = 0.02
    prescreen_m_bps: float = 5.0
    prescreen_hooked_v4: str = "pass"  # "pass" | "drop"
    prescreen_holdout_pct: float = 2.0
    prescreen_drop_sample_pct: float = 10.0
    prescreen_seed: Optional[int] = None
    # R20-LQ2: tools.shadow.unsupported_variants.UnsupportedV3Variants (static list, audit/on only);
    # None = no V3 variant is ever classified UNSUPPORTED_V3_VARIANT.
    unsupported_v3_variants: Optional[Any] = None
    # R20-LPON-FIX (on only): a local window older than this many seconds makes the signal untrusted_pass
    # (UNTRUSTED:WINDOW_STALE). 0 = no limit.
    prescreen_max_window_age_s: float = 0.0

    # R20-LOCAL2: local direct order emission configuration
    local2_verify_sample_pct: float = 2.0
    local2_verify_path: Optional[Path] = None
    local2_microbatch: str = "on"  # "on" | "off"
    local2_microbatch_ms: float = 3.0  # window duration in ms (0-20, default 3.0; 0 means immediate)
    local2_budget_defaults_applied: bool = False  # True: caller already resolved local2 budget defaults
    local_half_width_words: Optional[int] = None
    local2_partial_grid_policy: str = "interior"  # R20-L2COV: "strict" | "interior"
    local2_word_boundary_steps: str = "off"  # R20-TICKWORD: "off" | "on"

    # R20-S8 (all default off = byte-for-byte the pre-S8 behaviour, orders/stats/summary unchanged):
    # skip_hooked_signals: a signal with a hooked-V4 leg (pool-type bucket contains "v4h") is skipped right after
    #   judge_pair and BEFORE signals_detected is counted (counted in signals_skipped_hooked[_by_type] instead). No
    #   queue entry, no order, no dropped_signals line. The hooked pool stays in the watchlist (pricing / local state).
    skip_hooked_signals: bool = False
    # eth_price_exclude_hooked: the ETH/USD price reference pool is chosen only among WETH/stable pools whose hooks
    #   field is zero/unknown (a hooked V4 pool may be the freshest one and would otherwise win -- S4r: 29 orders).
    #   Changes eth_price_usd (so est_net) whenever a hooked pool was the freshest reference, hence opt-in.
    eth_price_exclude_hooked: bool = False
    # observability_s8: write the S8 observability fields (order is_hooked_cheap/is_hooked_expensive/
    #   rate_limit_wait_ms, stats quotes_attempted_by_type, run_summary top-level min_net_profit_usd). Implied by
    #   skip_hooked_signals (the S5 configuration).
    observability_s8: bool = False
    hook_policy: Optional[Any] = None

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
    # R20-QSCHED: quote scheduling policy for the async queue. "fifo" (the
    # default) is the pre-existing queue.Queue behaviour, unchanged in every
    # order/counter. "priority" swaps in _PriorityQuoteQueue: duplicate
    # signals for the same (pool_cheap, pool_expensive, block) are coalesced
    # (keep the larger excess_bps), the pending set is served highest
    # excess_bps first, and a full queue evicts its lowest-priority entry
    # instead of rejecting the newcomer. Quoting itself (eth_call), RU
    # accounting and is_valid_sample are untouched. Only meaningful with
    # async_quoting=True.
    quote_scheduler: str = "fifo"
    # R20-ENGPREP: immediate wakeup of event loop when quote worker enqueues result ("off" | "on")
    quote_result_wakeup: str = "off"
    # R20-QSCHED: any signal dropped as stale / queue_full / coalesced whose
    # gap_bps >= dropped_big_signal_bps is counted (by reason) and, when
    # dropped_big_signals_path is set, sampled into that JSONL (at most one
    # line per (pair, trigger block), at most dropped_big_signals_max_lines
    # lines in total). Purely local; both scheduler modes.
    dropped_big_signal_bps: float = 50.0
    dropped_big_signals_path: Optional[Path] = None
    dropped_big_signals_max_lines: int = 20000
    # R20-LOOPSTALL: the two remaining SYNCHRONOUS HTTP calls the pipeline
    # makes on the caller's thread -- the closing tx-sender lookup
    # (eth_getTransactionByHash, up to 15 s timeout, inside _finalize_closing)
    # and the market-refs eth_gasPrice refresh (every 60 s) -- block the
    # single asyncio loop that also runs the sequencer-feed reader, which
    # starves feed_head (FEED_STALLED_LAG) and can even exceed the WS ping
    # timeout (reconnect -> getLogs backfill -> more blocking). With this on
    # they run on `side_http_threads` background threads; the result is
    # applied to pipeline state ONLY on the caller's thread by
    # pump_side_http_results() (same pattern/timing as pump_quote_results()).
    # Same requests, same _record_ru accounting as the synchronous path.
    # Default False (byte-for-byte synchronous behavior for replay and every
    # pre-existing test); tools/shadow/runner.py (live) opts in.
    async_side_http: bool = False
    side_http_threads: int = 2
    # Upper bound on how long drain_side_http() (called at the end of
    # finalize_all_remaining) waits for in-flight side lookups at shutdown
    # before writing the still-pending closing records as
    # LOOKUP_INCOMPLETE_AT_SHUTDOWN (never silently dropped).
    side_http_drain_timeout_seconds: float = 20.0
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
    # R19-RU: per-method RU weights override -- None (the default) means
    # "use tools/shadow/ru_meter.py's module-level defaults", which are
    # themselves loaded from config/chainstack_ru_weights.toml (the
    # operator's own accounting convention -- see that file's docstring).
    # runner.py sets these from --ru-weights-file when given; every existing
    # caller/test that never sets them keeps getting the module defaults.
    ru_weights: Optional[Dict[str, int]] = None
    ru_weights_default: Optional[int] = None

    # R18-C4 (M1): gas units used for gas_cost_usd, and where that number
    # came from -- see load_default_gas_estimate(). None (the default) means
    # "resolve it once at SignalPipeline construction time" rather than
    # forcing every caller (including every existing unit test) to know
    # about this; runner.py/replay.py both resolve it explicitly up front
    # instead so their own startup log line can print it.
    median_gas_used: Optional[int] = None
    gas_source: Optional[str] = None
    # R18-C4: base_fee_wei/eth_price_usd are refreshed on this cadence (see
    # SignalPipeline._maybe_refresh_market_refs) instead of staying fixed
    # for the whole run -- base_fee_wei via one eth_gasPrice call (counted
    # in the RU meter), eth_price_usd from the freshest already-live
    # WETH/stable-pool price this pipeline is already tracking for free (no
    # extra RPC at all). Set <= 0 to disable (keeps whatever
    # base_fee_wei/eth_price_usd were passed in at construction, unchanged,
    # for the whole run -- the pre-R18-C4 behavior, and what every existing
    # unit test that never calls maybe_refresh_market_refs continues to get).
    market_refs_refresh_interval_seconds: float = 60.0
    # R19-RU (Q1 review of PR #65): if eth_price_usd is STILL None this many
    # seconds after this pipeline was constructed, _maybe_check_eth_price_warmup_timeout
    # logs an ERROR once and sets stats.eth_price_never_set -- a session that
    # can never price anything should be LOUD about it, not just silently
    # accumulate MISSING_ETH_PRICE quote failures for its whole run. <= 0
    # disables the check entirely.
    eth_price_warmup_timeout_seconds: float = 120.0
    # R18-C5: every distinct (block_number, source) arrival this process
    # observes is appended here as its own JSONL line -- see
    # BlockLocalTimeTable's docstring. None (default, used by every existing
    # unit test) disables the file entirely; the live runner always sets a
    # real path.
    block_arrivals_jsonl_path: Optional[Path] = None

    # R19-PLAN: also compute the LIVE ArbExecutorV1.executeArb calldata (see
    # tools.live.arbplan) for every ShadowOrder this pipeline writes, purely
    # off-chain and zero-RPC. Default True -- it is pure/offline and a
    # per-order build failure (ArbPlanError, an unresolvable V4 pool key,
    # etc) only sets that one order's `arbplan_error` field, it never drops
    # the order or raises out of _finalize_quote_result. --no-emit-arbplan
    # (tools/shadow/runner.py) turns it off entirely if ever needed.
    emit_arbplan: bool = True

    # R20: periodic stats snapshots appended to stats_snapshots.jsonl.
    # None disables writing (unit tests default to this); live runner sets a real path.
    stats_snapshot_path: Optional[Path] = None
    stats_snapshot_interval_seconds: float = 300.0

    # R20: set True when --tax-cache-file is missing or has zero tax_results entries
    tax_cache_missing_or_empty: bool = False

    # R20-V2INT: executor contract version ("v1" | "v2")
    executor_version: str = "v1"
    algebra_pools: Optional[Container[str]] = None
    late_log_invalidation: str = "off"
    # R20-RAMSES-FEE: venues for dynamic on-chain fee reading & refresh interval
    v3_onchain_fee_venues: frozenset[str] = field(default_factory=frozenset)
    v3_onchain_fee_refresh_s: float = 300.0
    v3_onchain_fee_max_age_s: float = 600.0
    v3_onchain_fee_margin_pips: int = 0
    effective_fee_hurdle: str = "off"
    min_effective_excess_bps: float = 0.0
    # R20-HOOK-MODELS: modeled Class-D hooks and registry
    v4_hook_models: frozenset[str] = field(default_factory=frozenset)
    hook_model_registry: Optional[Any] = None
    v4_hook_model_refresh_s: float = 300.0
    # R20-SLIPSTREAM-FEE: factories for dynamic Slipstream fee modeling
    slipstream_dynfee_factories: frozenset[str] = field(default_factory=frozenset)
    slipstream_dynfee_fallback_getfee: bool = False

    # R20-PERSIST: pair persistence filtering
    pair_persistence_file: Optional[Path] = None
    min_pair_persist_p50_blocks: int = 0
    max_pair_close_le1_frac: float = 1.0
    pair_persist_unknown: str = "allow"
    pair_persistence_table: Optional[Dict[str, Dict[str, Any]]] = None
    pair_persistence_sha256: Optional[str] = None
    pair_persistence_max_age_hours: float = 0.0
    pair_persistence_meta: Dict[str, Any] = field(default_factory=dict)


# R20-LOOPSTALL: see PipelineStats.quote_queue_depth_samples.
QUOTE_QUEUE_DEPTH_SAMPLES_MAX = 4096


class _BootstrapCapReached(Exception):
    """R20-LPAUDIT: raised INSTEAD of issuing a request once the cumulative
    --local-bootstrap-request-cap is reached."""


class _BootstrapPinExpired(Exception):
    """R20-LPAUDIT: raised INSTEAD of issuing a request once feed_head - pinned_block exceeds
    --local-bootstrap-max-pin-age-blocks (the pinned block is about to leave the RPC tier's
    served window)."""


HOT_POOL_WINDOW_SECONDS = 60.0


def _percentile_sorted(sorted_vals: List[int], pct: float) -> Optional[int]:
    """R20-LBATCH: nearest-rank percentile of an already-sorted list (None when empty)."""
    if not sorted_vals:
        return None
    k = max(0, min(len(sorted_vals) - 1, int(-(-pct * len(sorted_vals) // 100)) - 1))
    return sorted_vals[k]


class _HotPoolQueue:
    """R20-LBATCH: bounded-by-the-caller bootstrap job queue that hands out the HOTTEST pool first.
    Items are (pool_key, meta, pinned_hint) tuples (or None = worker stop sentinel). get() picks the
    job whose pool triggered the most signals in the last HOT_POOL_WINDOW_SECONDS (score evaluated
    at dequeue time), FIFO among equals. A stop sentinel is only handed out when no real job is
    left (same drain-then-stop order as the plain FIFO queue it replaces). Size is bounded by
    --local-bootstrap-queue-max, enforced by the producer via qsize()."""

    def __init__(self, hot_score: Callable[[str], int]) -> None:
        self._hot_score = hot_score
        self._items: List[Tuple[int, Any]] = []
        self._seq = 0
        self._cv = threading.Condition()

    def put(self, item: Any) -> None:
        with self._cv:
            self._seq += 1
            self._items.append((self._seq, item))
            self._cv.notify()

    def qsize(self) -> int:
        with self._cv:
            return sum(1 for _, it in self._items if it is not None)

    def empty(self) -> bool:
        return self.qsize() == 0

    def get(self) -> Any:
        with self._cv:
            while True:
                real = [(i, e) for i, e in enumerate(self._items) if e[1] is not None]
                if real:
                    best_i, _ = max(real, key=lambda ie: (self._hot_score(ie[1][1][0]), -ie[1][0]))
                    return self._items.pop(best_i)[1]
                if self._items:
                    return self._items.pop(0)[1]
                self._cv.wait()


class _BootstrapClient:
    """R20-LPAUDIT: thin per-job proxy over the pipeline's JSON-RPC client used
    by the background bootstrap workers. Every call_raw (a) reserves one slot
    of the GLOBAL request cap under the pipeline lock BEFORE the request is
    made -- so in-flight requests of every worker count and the cap can never
    be overshot -- and (b) counts the request on this job, so the real RU is
    accounted even when the bootstrap later raises or fails midway."""

    def __init__(self, inner: Any, pipeline: "SignalPipeline", pinned: Optional[int] = None) -> None:
        self._inner = inner
        self._pipeline = pipeline
        self._pinned = pinned
        self.calls = 0

    def call_raw(self, method: str, params: Any) -> Any:
        p = self._pipeline
        if self._pinned is not None:
            head = p._current_feed_head()
            if head is not None and head - self._pinned > p.config.local_bootstrap_max_pin_age_blocks:
                raise _BootstrapPinExpired()
        cap = p.config.local_bootstrap_request_cap
        with p._bootstrap_lock:
            if cap is not None:
                if getattr(p, "_local2_mode", False):
                    cur_hr = utc_hour_key()
                    if getattr(p, "_bootstrap_hour_key", None) != cur_hr:
                        p._bootstrap_hour_key = cur_hr
                        p._bootstrap_issued_current_hour = 0
                    if getattr(p, "_bootstrap_issued_current_hour", 0) >= cap:
                        raise _BootstrapCapReached()
                elif getattr(p, "_bootstrap_issued", 0) >= cap:
                    raise _BootstrapCapReached()
            p._bootstrap_issued = getattr(p, "_bootstrap_issued", 0) + 1
            if getattr(p, "_local2_mode", False):
                cur_hr = utc_hour_key()
                if getattr(p, "_bootstrap_hour_key", None) != cur_hr:
                    p._bootstrap_hour_key = cur_hr
                    p._bootstrap_issued_current_hour = 0
                p._bootstrap_issued_current_hour = getattr(p, "_bootstrap_issued_current_hour", 0) + 1
            self.calls += 1
        # R20-RPS: bootstrap priority -- limited to its own small RPS share and yields to quotes.
        res = call_with_priority(self._inner, method, params, PRIORITY_BOOTSTRAP)
        if is_local_rate_limited(res):
            # R20-RPS: never sent -> give the cap slot back and do not count it (no RU).
            with p._bootstrap_lock:
                p._bootstrap_issued -= 1
                if getattr(p, "_local2_mode", False):
                    p._bootstrap_issued_current_hour = getattr(p, "_bootstrap_issued_current_hour", 0) - 1
                self.calls -= 1
        return res


@dataclass
class LocalPrescreenStats:
    """R20-LPAUDIT: --local-prescreen audit counters. Deliberately NOT part of
    PipelineStats (see SignalPipeline.__init__): emitted as
    summary["local_prescreen"] in audit mode only."""
    # estimates
    estimates_done: int = 0
    estimates_ok: int = 0
    estimate_cpu_ms_total: float = 0.0
    estimate_cpu_ms_max: float = 0.0
    estimates_skipped_rate_limit: int = 0
    estimates_skipped_cpu_budget: int = 0
    estimate_reasons: Dict[str, int] = field(default_factory=dict)
    # audit rows
    rows_enqueued: int = 0
    rows_without_estimate: int = 0
    # background bootstrap / refresh
    bootstrap_requests: int = 0  # real eth_call count (all workers, incl. failed jobs)
    bootstrap_jobs_queued: int = 0
    bootstrap_jobs_ok: int = 0
    bootstrap_jobs_failed: int = 0
    bootstrap_jobs_timeout_or_exception: int = 0
    bootstrap_refresh_queued: int = 0  # subset of jobs_queued: window already existed (age-based refresh)
    bootstrap_skipped_cap: int = 0
    bootstrap_skipped_cu_budget: int = 0
    bootstrap_skipped_cooldown: int = 0
    bootstrap_skipped_no_pinned_block: int = 0
    bootstrap_skipped_queue_full: int = 0
    bootstrap_jobs_pin_expired: int = 0
    # R20-LQ2: pools skipped before any bootstrap request because they are listed UNSUPPORTED_V3_VARIANT
    bootstrap_skipped_unsupported_v3_variant: int = 0
    # R20-LQ2: V3 fee() reads at bootstrap install: answered / failed (registry fee kept) / answer != registry fee
    v3_fee_reads_ok: int = 0
    v3_fee_read_failures: int = 0
    v3_fee_overrides: int = 0
    # R20-LBATCH: batched-request accounting (V3 aggregate3 sub-calls / V4 extsload slots)
    multicall_subcalls: int = 0
    multicall_subcall_failures: int = 0
    multicall_rpc_failures: int = 0
    window_state_overrides: int = 0  # state sqrtPrice/tick/liquidity replaced by the snapshot's at install
    window_liquidity_only_overrides: int = 0  # snapshot had no price/tick: only liquidity replaced
    bootstrap_inflight_max: int = 0
    # Mint/Burn/ModifyLiquidity
    liquidity_logs_received: int = 0
    liquidity_logs_applied: int = 0
    liquidity_logs_buffered: int = 0
    liquidity_logs_buffer_overflow: int = 0
    liquidity_logs_replayed: int = 0
    # R20-LPON: on-mode prescreen counters
    prescreen_pass_positive: int = 0
    prescreen_pass_untrusted: int = 0
    untrusted_pass_budget: int = 0
    prescreen_pass_holdout: int = 0
    prescreen_dropped: int = 0
    prescreen_dropped_by_reason: Dict[str, int] = field(default_factory=dict)
    prescreen_holdout_samples: int = 0
    prescreen_drop_samples: int = 0
    # R20-LPON-FIX: pass counters above are bumped only once the job is really queued (sync: right before the
    # quote); a pass-decided signal then lost to coalescing / queue-full is moved out of them into this counter
    # (a rejected newcomer is only counted here).
    prescreen_pass_then_dropped: int = 0
    # R20-LPON-FIX2: pass-decided and queued, then dropped as STALE (worker dequeue / queue aging) before any quote;
    # moved out of the pass counters like prescreen_pass_then_dropped.
    prescreen_pass_then_stale: int = 0
    # R20-LPON-FIX: estimate / decide raised (caught; the signal is passed, never dropped)
    prescreen_estimate_errors: int = 0
    # R20-LPON-FIX: untrusted_pass sub-reasons (subsets of prescreen_pass_untrusted)
    untrusted_pass_partial_grid: int = 0
    untrusted_pass_nonfinite: int = 0
    untrusted_pass_window_stale: int = 0
    untrusted_pass_estimate_exception: int = 0


@dataclass
class PipelineStats:
    logs_applied: int = 0
    logs_skipped_unknown_pool: int = 0
    logs_skipped_undecodable: int = 0
    v3_fee_events_applied: int = 0
    signals_skipped_onchain_fee_untrusted: int = 0
    signals_skipped_hook_model_untrusted: int = 0
    hook_pools_enabled: int = 0
    hook_model_untrusted_reasons: Dict[str, int] = field(default_factory=dict)
    signals_detected: int = 0
    quotes_attempted: int = 0
    quotes_skipped_cu_budget: int = 0
    quotes_ok: int = 0
    quotes_failed: int = 0
    shadow_orders_written: int = 0
    on_order_errors: int = 0
    cu_used: int = 0
    first_block: Optional[int] = None
    last_block: Optional[int] = None
    governor_allowed: int = 0
    governor_rejected: int = 0
    governor_would_allow_if_live: int = 0
    governor_stopped: int = 0
    # R19-GOV: simulated-outcome trace -- see
    # SignalPipeline._record_governor_simulated_outcome. Counts only orders
    # that were reserved (would_allow_if_live at evaluate() time) AND whose
    # closing verdict resolved (WIN/LOSE/TIE/STILL_OPEN).
    governor_sim_outcomes_recorded: int = 0
    governor_sim_wins: int = 0
    governor_sim_losses: int = 0
    # Q1 review of PR #64: a STILL_OPEN verdict (any reason_code) for a
    # reserved order now records "expired_unknown" instead of leaving the
    # reservation outstanding forever -- see the module-level
    # GOVERNOR_FAILED_ATTEMPT_GAS_FRACTION comment's sibling in
    # tools/live/governor.py's module docstring for why that leak mattered.
    governor_expired_unknown: int = 0
    # R16-SHADOW-OHIO in-process reconciliation counters
    closing_watches_registered: int = 0
    closing_watches_resolved_win: int = 0
    closing_watches_resolved_lose: int = 0
    closing_watches_resolved_tie: int = 0
    closing_watches_still_open: int = 0
    closing_tx_sender_lookups_ok: int = 0
    closing_tx_sender_lookups_failed: int = 0
    # R20-LOOPSTALL: async_side_http only -- lookups/refreshes still in flight when
    # shutdown's drain timed out. The affected closing records ARE written
    # (closing_tx_from_status="LOOKUP_INCOMPLETE_AT_SHUTDOWN"), never dropped.
    closing_tx_sender_incomplete_at_shutdown: int = 0
    side_http_gasprice_incomplete_at_shutdown: int = 0
    # R16-LOCALQUOTE
    quotes_local_ok: int = 0
    quotes_local_fallback_to_rpc: int = 0
    quotes_local_verify_attempted: int = 0
    quotes_local_verify_match: int = 0
    quotes_local_verify_mismatch: int = 0
    # R19-LQ: quotes_local_verify_{attempted,match} broken down by pool-type
    # pair (e.g. "v2/v2", "v3/v4" -- always "venue_cheap/venue_expensive",
    # never sorted, so a run can distinguish "cheap leg is v3" from
    # "expensive leg is v3" if that ever matters) -- a single pooled match
    # rate can hide a venue this task's V3/V4 tick-decode fix didn't fully
    # fix (e.g. V4 hooks!=0 legs, which never reach local+verify at all --
    # see local_quote.py's V4_HOOKS_NONZERO_UNTRUSTED_LOCAL fallback).
    quotes_local_verify_attempted_by_pool_type: Dict[str, int] = field(default_factory=dict)
    quotes_local_verify_match_by_pool_type: Dict[str, int] = field(default_factory=dict)
    # R19-LQ: count of local+verify orders where local's own PoolState (for
    # either leg) had more than one log applied within the signal's block --
    # see ShadowOrder.verify_state_basis_mismatch_possible's docstring for
    # why that makes a mismatch on that specific order inconclusive rather
    # than a proven local-math bug.
    quotes_local_verify_state_basis_mismatch_possible: int = 0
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
    # R20-S3FIX: raw (unclamped) lag = feed_head - signal_block < 0 at a
    # recorded lag measurement of a quoted signal (signal-time or
    # quote-time). lag_clamped_negative: raw == -1 (log arrived before its
    # newHeads frame -- normal ordering, treated as 0). lag_feed_stalled:
    # raw <= -2 (feed read loop stalled, head stale; those orders are NOT
    # valid samples, see daily_report FEED_STALLED_LAG).
    lag_clamped_negative: int = 0
    lag_feed_stalled: int = 0
    signals_dropped_queue_full: int = 0
    # R20-QSCHED (priority scheduler only; stay 0 under fifo): signals merged
    # into an already-pending same-(pool_cheap, pool_expensive, block) task
    # (the loser of the excess_bps comparison), and queued tasks evicted to
    # make room for a higher-priority newcomer (each eviction is ALSO counted
    # in signals_dropped_queue_full, same as any queue-full drop).
    signals_coalesced: int = 0
    queue_evicted_low_priority: int = 0
    # R20-QSCHED: which scheduler produced this run's numbers ("fifo" |
    # "priority"); set from PipelineConfig.quote_scheduler in
    # SignalPipeline.__init__. Reports stratify on it and never pool modes.
    quote_scheduler: str = "fifo"
    # R20-QSCHED (both scheduler modes): dropped signals with
    # gap_bps >= PipelineConfig.dropped_big_signal_bps, by drop reason
    # ("stale" | "queue_full" | "coalesced"), one count per dropped signal;
    # dropped_big_signals_written = lines actually sampled into the JSONL.
    # 口径: the stats count SIGNALS (every qualifying drop counts once); the
    # JSONL is deduplicated per (pair, trigger block) and keeps only the FIRST
    # dropped signal of each group, so lines <= counts. "coalesced" signals
    # are NOT information loss: a same-key winner is quoted in their place.
    dropped_big_signals_by_reason: Dict[str, int] = field(default_factory=dict)
    dropped_big_signals_written: int = 0
    # R20-LOOPSTALL: was an unbounded list (grew for the whole run and was
    # deep-copied by asdict() on every 300 s stats snapshot). Now a ring of the
    # most recent QUOTE_QUEUE_DEPTH_SAMPLES_MAX samples; stats_summary() still
    # emits it as a plain JSON list under the same key, so p50/p99 consumers
    # (runner.py's end-of-run print, run_summary.json) are unchanged -- they
    # simply describe the most recent window rather than the whole run.
    quote_queue_depth_samples: Deque[int] = field(
        default_factory=lambda: deque(maxlen=QUOTE_QUEUE_DEPTH_SAMPLES_MAX)
    )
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
    # R20-S3FIX: S2b showed 14,520 x ETH_CALL_FAILED:JSONRPC_-32000 with the
    # original error message discarded by classify_quote_fail_reason (it keeps
    # only the code). Counts the first 80 chars of the error message of every
    # ETH_CALL_FAILED quote failure, max 50 distinct keys (overflow ->
    # "__other__"); quote_fail_reasons' bucket strings are unchanged.
    quote_fail_messages: Dict[str, int] = field(default_factory=dict)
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
    # R18-C4 (M1): a pool pair where EITHER side's V2 fee could not be
    # resolved at all (factory not in config/v2_fee_table.toml AND no usable
    # pool_registry.json `fee` field) -- skipped BEFORE judge_pair even
    # runs, since a hurdle computed from a made-up fee would be exactly the
    # systematic-optimism bug this fix closes. Never counted under
    # signals_detected (judge_pair was never even called).
    signals_skipped_fee_unresolved: int = 0
    # R18-C4: written-order tallies by tax/fee status, so a daily report can
    # compute "valid sample" (dispatch's own definition requires both
    # tax_status and fee_status known/UNVERIFIED-bucketed) without re-
    # scanning every ShadowOrder itself.
    orders_tax_status_known: int = 0
    orders_tax_status_unknown: int = 0
    orders_fee_status_verified: int = 0
    orders_fee_status_unverified: int = 0
    # R18-C4: how many times base_fee_wei/eth_price_usd were actually
    # refreshed (vs. skipped because no fresh WETH/stable pool price was
    # available yet, or the eth_gasPrice call itself failed).
    market_refs_refreshed: int = 0
    market_refs_refresh_failed: int = 0
    market_refs_nonpositive_gas_price: int = 0
    # R19-RU: a signal detected while EITHER config.eth_price_usd or
    # config.base_fee_wei was still None (the startup/reconnect warm-up
    # window, before the first successful market-refs refresh -- see
    # PipelineConfig.market_refs_refresh_interval_seconds) is, by
    # construction, guaranteed to either fail quoting with
    # MISSING_ETH_PRICE (quote.py/sizing.py) or be dropped before a
    # ShadowOrder is ever written (see _finalize_quote_result's
    # base_fee_wei-is-None early return) -- counted here SEPARATELY so a
    # daily report never silently mixes a "the market refs simply were not
    # known yet" sample into the valid-sample denominator. See
    # ShadowOrder.warmup / detect.MispriceSignal.warmup for the per-
    # signal/order flag this stat is derived from.
    signals_warmup: int = 0
    # R19-RU (Q1 review of PR #65): set (once, logged as an ERROR) by
    # SignalPipeline._maybe_check_eth_price_warmup_timeout when eth_price_usd
    # is still None PipelineConfig.eth_price_warmup_timeout_seconds after
    # this pipeline was constructed -- distinct from signals_warmup (which
    # counts individual signals caught in the window before pricing became
    # known): this flags a session that may never price anything at all.
    eth_price_never_set: bool = False
    # R20: periodic stats snapshots write failure counter
    stats_snapshot_write_errors: int = 0
    # R20: transfer-tax cache visibility flag -- True if cache file missing or empty
    tax_cache_missing_or_empty: bool = False
    # R20 drop counters & selection bias tracking
    signals_detected_by_type: Dict[str, int] = field(default_factory=dict)
    signals_dropped_stale_by_type: Dict[str, int] = field(default_factory=dict)
    signals_dropped_queue_full_by_type: Dict[str, int] = field(default_factory=dict)
    orders_written_by_type: Dict[str, int] = field(default_factory=dict)
    signals_dropped_stale_by_hour: Dict[str, int] = field(default_factory=dict)
    signals_dropped_queue_full_by_hour: Dict[str, int] = field(default_factory=dict)
    # R20-LPON: prescreen drop counters (emitted under --local-prescreen on)
    signals_dropped_local_prescreen: int = 0
    signals_dropped_local_prescreen_by_type: Dict[str, int] = field(default_factory=dict)
    signals_dropped_local_prescreen_by_reason: Dict[str, int] = field(default_factory=dict)
    signals_dropped_local_prescreen_by_hour: Dict[str, int] = field(default_factory=dict)
    # R20-PERSIST: signals dropped by pair persistence filter
    signals_dropped_pair_persistence: int = 0
    signals_dropped_pair_persistence_low: int = 0
    signals_dropped_pair_persistence_unknown: int = 0
    signals_dropped_pair_persistence_by_reason: Dict[str, int] = field(default_factory=dict)
    signals_dropped_pair_persistence_by_type: Dict[str, int] = field(default_factory=dict)
    signals_dropped_pair_persistence_by_hour: Dict[str, int] = field(default_factory=dict)
    pair_persistence_lookups: int = 0
    pair_persistence_hits: int = 0
    pair_persistence_unknown_allowed: int = 0
    pair_persistence_unknown_dropped: int = 0
    pair_persistence_insufficient_allowed: int = 0
    persistence_key_mismatch_suspected: bool = False
    # R20-S8: emitted ONLY when the matching switch is on (see stats_summary(); popped otherwise so the default
    # summary/snapshot shape is byte-identical).
    #   --skip-hooked-signals: signals skipped after judge_pair because a leg is hooked V4 (never in
    #   signals_detected); by pool-type bucket, e.g. {"v3/v4h": n, "v4/v4h": m}.
    signals_skipped_hooked: int = 0
    signals_skipped_hooked_by_type: Dict[str, int] = field(default_factory=dict)
    #   S8 observability: eth_call quotes actually sent (locally rate-limit-dropped ones excluded, same rule as the RU
    #   meter), by pool-type bucket. quotes_attempted itself is unchanged (it only counts the sync path).
    quotes_attempted_by_type: Dict[str, int] = field(default_factory=dict)
    #   quotes that came back ok and priced but whose est_net < min_net_profit_usd: no order is written for them.
    quotes_below_min_net_profit: int = 0
    signals_hooked_allowlisted_by_tier: Dict[str, int] = field(default_factory=dict)

    # R20-LOCAL2: local direct order emission stats
    local2_no_estimate_by_reason: Dict[str, int] = field(default_factory=dict)
    local2_untrusted_by_reason: Dict[str, int] = field(default_factory=dict)
    local2_orders_emitted: int = 0
    local2_below_min_net_profit: int = 0
    local2_verify_attempted: int = 0
    local2_verify_match: int = 0
    local2_verify_mismatch: int = 0
    local2_verify_stale: int = 0
    local2_verify_rpc_failed: int = 0
    bootstrap_pump_exceptions: int = 0
    local2_microbatch_delays_ms: List[float] = field(default_factory=list)
    eager_bootstrap_completed_at: Optional[float] = None
    eager_bootstrap_duration_s: Optional[float] = None
    eager_bootstrap_pools_total: int = 0
    eager_bootstrap_pools_completed: int = 0
    local2_partial_grid_interior_trusted: int = 0
    fee_hurdle_mismatch: int = 0
    fee_hurdle_fallback_registry: int = 0
    orders_dropped_min_effective_excess: int = 0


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

    def __init__(self, prune_keep_recent: int = 20000, out_path: Optional[Path] = None) -> None:
        self._table: Dict[int, float] = {}
        self._sorted_blocks: List[int] = []  # kept in sync lazily, see _resync
        self._dirty = False
        self._prune_keep_recent = prune_keep_recent
        # R18-C5: per-SOURCE arrival times, kept SEPARATELY from the combined
        # first-observation-wins self._table above (which only answers "the
        # earliest local arrival time this process saw for this block, from
        # ANY source" -- exactly what estimate_submit_block wants, but not
        # enough for offline re-judgment, which needs BOTH the logs
        # subscription's own arrival and the free block-clock's own arrival
        # for the SAME block, since they can and do differ). Each dict is
        # itself first-observation-wins per source. Pruned in lockstep with
        # self._table (same cutoff block number) so this cannot grow
        # unbounded on a long run either.
        self._per_source: Dict[str, Dict[int, float]] = {"logs": {}, "block_clock": {}}
        self._out_fh = None
        if out_path is not None:
            out_path.parent.mkdir(parents=True, exist_ok=True)
            self._out_fh = open(out_path, "a", encoding="utf-8")

    def record(self, block_number: int, wall_utc: float, source: str = "logs") -> bool:
        """Returns True if this call actually inserted a new entry into the
        COMBINED table (first observation for this block_number from ANY
        source), False if it was a no-op because an entry already existed --
        callers (SignalPipeline) use this to attribute WHICH source (logs
        vs. the block-clock feed) actually produced each entry, see R18-C2's
        block_time_table_source_counts. Independently of that, if THIS
        source has not yet recorded an arrival for this block, it is
        recorded in the per-source table and (if out_path was given at
        construction) appended to the block-arrivals JSONL as its own line
        -- so an offline sensitivity pass can see both clocks' arrival times
        for the same block without any RPC."""
        is_new_combined = block_number not in self._table
        if is_new_combined:
            self._table[block_number] = wall_utc
            self._dirty = True
            if len(self._table) > self._prune_keep_recent * 2:
                self._prune()

        per_source_table = self._per_source.setdefault(source, {})
        if block_number not in per_source_table:
            per_source_table[block_number] = wall_utc
            if self._out_fh is not None:
                line = json.dumps(
                    {"block_number": block_number, "source": source, "arrival_utc": wall_utc},
                    sort_keys=True,
                ) + "\n"
                self._out_fh.write(line)
                self._out_fh.flush()

        return is_new_combined

    def source_arrival(self, block_number: int, source: str) -> Optional[float]:
        """R18-C5: this process's own first-observed arrival time for
        `block_number` from EXACTLY `source` ("logs" or "block_clock"), or
        None if that source never delivered this block. Used to populate a
        ShadowOrder's/closing-record's own re-judgeable arrival-time fields
        without re-deriving anything from the combined (source-blended)
        table above."""
        return self._per_source.get(source, {}).get(block_number)

    def close(self) -> None:
        if self._out_fh is not None:
            self._out_fh.close()
            self._out_fh = None

    def _prune(self) -> None:
        if not self._table:
            return
        cutoff = sorted(self._table.keys())[-self._prune_keep_recent]
        for b in [b for b in self._table if b < cutoff]:
            del self._table[b]
        for per_source_table in self._per_source.values():
            for b in [b for b in per_source_table if b < cutoff]:
                del per_source_table[b]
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
    # R20-FIX (closing_transaction_index): locked alongside
    # locked_closing_log_index for the same reason (see that field's
    # docstring above) -- see PoolState.tx_index / amm_state.py.
    locked_closing_tx_index: Optional[int] = None
    locked_at_utc: Optional[float] = None
    pending_anchor: bool = False
    # R19-GOV: set only when a Governor is wired AND evaluate() said
    # would_allow_if_live (i.e. a live run would actually have gone on to
    # attempt this order and reserve()'d its gas) -- see
    # SignalPipeline._finalize_quote_result and
    # tools/live/governor.py's module docstring for the reserve/
    # record_outcome lifecycle this feeds.
    governor_order_id: Optional[str] = None
    governor_reserved: bool = False
    gas_estimate_units: int = 0
    gas_price_wei: int = 0
    gas_cost_usd: float = 0.0


_QUOTE_WORKER_SHUTDOWN = object()
# R20-QSCHED: valid PipelineConfig.quote_scheduler values (default "fifo").
QUOTE_SCHEDULERS = ("fifo", "priority")
_DROPPED_BIG_FLUSH_LINES = 100
_DROPPED_BIG_FLUSH_SECONDS = 2.0
_SIDE_HTTP_SHUTDOWN = object()  # R20-LOOPSTALL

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
    # R18-C4 (fee resolution)/R18-C5 (re-judgeable fields): everything
    # already resolved/snapshotted on the CALLER's thread at signal-
    # detection time (fee table lookups and pool-state snapshots are pure
    # dict reads, not RPC calls) -- never recomputed on the worker thread,
    # so a worker thread touches nothing but self.client/self.config (see
    # _quote_worker_loop's own docstring). fee_bps_cheap/expensive are the
    # resolved integer bps actually passed to quote_signal.
    fee_bps_cheap: int = 0
    fee_bps_expensive: int = 0
    record_extra: Dict[str, Any] = field(default_factory=dict)
    # Set on the WORKER thread, immediately before its own quote_signal call
    # -- the one field here that genuinely cannot be known until dequeue.
    quote_started_at_utc: Optional[float] = None
    # R20-S3FIX: unclamped signal-time lag (lag_blocks_at_signal is clamped at 0).
    lag_at_signal_raw: Optional[int] = None
    # R20-QSCHED: this task's OWN queue timestamps (wall-clock UTC). Enqueue is
    # stamped on the caller's thread immediately before the task is offered to
    # the queue; dequeue on the worker thread immediately after it is taken.
    # quote_queue_wait_ms on the order = (dequeued - enqueued) * 1000. Pure
    # observation: nothing gates on them. Both scheduler modes.
    enqueued_at_utc: Optional[float] = None
    dequeued_at_utc: Optional[float] = None
    # R20-QSCHED: how many same-key signals were merged into THIS task by the
    # priority scheduler (0 under fifo). Only touched inside
    # _PriorityQuoteQueue.offer under its lock, i.e. before a worker can own it.
    coalesced_count: int = 0
    # R20-S8: this job's own wait in the RPC rate limiter (ms), measured on the WORKER thread around its
    # quote_signal call (only when observability is on; None = unknown / no limiter). Read by the caller thread
    # in pump_quote_results after the queue hand-off.
    rate_limit_wait_ms: Optional[float] = None
    # R20-LPAUDIT: local prescreen estimate carried to pump_quote_results for audit logging
    local_prescreen_data: Optional[Dict[str, Any]] = None
    # R20-LPON-FIX (on mode): the pass decision (decision, reason) of this job and whether it is already in the
    # prescreen_pass_* counters (caller thread only).
    prescreen_pass: Optional[Tuple[str, str]] = None
    prescreen_counted: bool = False
    # R20-LOCAL2: verify job metadata
    is_local2_verify: bool = False
    local_net_usd: Optional[float] = None
    order_id: Optional[str] = None


class _PriorityQuoteQueue:
    """R20-QSCHED: thread-safe coalescing priority queue backing
    quote_scheduler="priority". Duck-types the tiny slice of queue.Queue the
    pipeline uses (get/put(shutdown sentinel)/qsize/empty).

    Threading model: ALL state lives behind one threading.Condition.
    offer() runs on the pipeline's caller thread; get() blocks on worker
    threads. Neither touches pipeline state -- offer() RETURNS the dropped
    task (if any) and the caller does every stats/jsonl mutation.

    Semantics:
      - key = (pool_cheap, pool_expensive, trigger block). A new task whose
        key is already pending is coalesced: strictly higher excess_bps
        replaces the pending task (the old one is the victim), otherwise the
        newcomer is the victim (ties keep the older task).
      - get() serves the highest excess_bps first; ties: oldest first.
      - full: already-stale queued tasks (block < stale_below_block) are
        purged first; if still full, the lowest-priority task (ties: newest)
        is the victim -- the newcomer itself when it ranks no higher than
        that task, otherwise the evicted queued task.
      - shutdown sentinels are unbounded and handed out only after every
        real task has been taken (same drain guarantee as the fifo queue).
    """

    def __init__(self, maxsize: int) -> None:
        self._maxsize = maxsize
        self._cond = threading.Condition()
        # key -> (priority_tuple, job); priority_tuple = (excess_bps, -seq),
        # so ascending sort puts the best task LAST (pop()) and the worst
        # FIRST (index 0). -seq makes "older first" win ties and "newest
        # first" lose them.
        self._entries: Dict[Any, Tuple[Tuple[float, int], Any]] = {}
        self._order: List[Tuple[float, int, Any]] = []
        self._seq = 0
        self._shutdown_tokens = 0

    def __len__(self) -> int:
        return self.qsize()

    def qsize(self) -> int:
        with self._cond:
            return len(self._entries)

    def empty(self) -> bool:
        return self.qsize() == 0

    def _remove_locked(self, key: Any) -> Any:
        prio, job = self._entries.pop(key)
        idx = bisect.bisect_left(self._order, (prio[0], prio[1], key))
        del self._order[idx]
        return job

    def _insert_locked(self, key: Any, excess: float, job: Any) -> None:
        self._seq += 1
        prio = (excess, -self._seq)
        self._entries[key] = (prio, job)
        bisect.insort(self._order, (prio[0], prio[1], key))

    def offer(
        self, key: Any, excess: float, job: Any, stale_below_block: Optional[int] = None,
    ) -> Tuple[bool, List[Tuple[Any, str]]]:
        """Returns (queued, victims); victims = [(dropped_job, reason)].
        reasons: "coalesced" (the losing duplicate; queued says whether the
        newcomer is the one now pending), "stale" (queued task whose trigger
        block < stale_below_block, purged BEFORE any priority eviction when the
        queue is full -- these are aged-out tasks, not capacity losses),
        "queue_full" (the newcomer, rejected as lowest priority) or "evicted"
        (a previously queued task displaced by the newcomer).
        Coalescing bookkeeping: the surviving task's coalesced_count counts
        every same-key signal merged into it (inherited when a newcomer
        replaces a pending task)."""
        victims: List[Tuple[Any, str]] = []
        with self._cond:
            existing = self._entries.get(key)
            if existing is not None:
                old_prio, old_job = existing
                if excess > old_prio[0]:
                    self._remove_locked(key)
                    job.coalesced_count = old_job.coalesced_count + 1
                    self._insert_locked(key, excess, job)
                    self._cond.notify()
                    return True, [(old_job, "coalesced")]
                old_job.coalesced_count += 1
                return False, [(job, "coalesced")]
            if self._maxsize > 0 and len(self._entries) >= self._maxsize:
                if stale_below_block is not None:
                    stale_keys = [k for k, (_p, j) in self._entries.items()
                                  if j.signal.block_number < stale_below_block]
                    for k in stale_keys:
                        victims.append((self._remove_locked(k), "stale"))
            if self._maxsize > 0 and len(self._entries) >= self._maxsize:
                worst_excess, worst_negseq, worst_key = self._order[0]
                # newcomer's would-be priority is (excess, -(seq+1)): ranks
                # higher than the current worst only if excess strictly
                # exceeds it (equal excess -> newcomer is newest -> loses).
                if excess <= worst_excess:
                    victims.append((job, "queue_full"))
                    return False, victims
                victims.append((self._remove_locked(worst_key), "evicted"))
            self._insert_locked(key, excess, job)
            self._cond.notify()
            return True, victims

    def put(self, item: Any) -> None:
        """Only the shutdown sentinel may be put (never blocks, never counts
        against maxsize)."""
        if item is not _QUOTE_WORKER_SHUTDOWN:
            raise ValueError("_PriorityQuoteQueue.put accepts only the shutdown sentinel; use offer()")
        with self._cond:
            self._shutdown_tokens += 1
            self._cond.notify()

    def get(self) -> Any:
        with self._cond:
            while not self._order and self._shutdown_tokens == 0:
                self._cond.wait()
            if self._order:
                _excess, _negseq, key = self._order[-1]
                return self._remove_locked(key)
            self._shutdown_tokens -= 1
            return _QUOTE_WORKER_SHUTDOWN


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
        on_order: Optional[Callable[[ShadowOrder, Dict[str, Any]], None]] = None,
    ) -> None:
        if config.quote_mode not in QUOTE_MODES:
            raise ValueError(f"invalid quote_mode {config.quote_mode!r}, must be one of {QUOTE_MODES}")
        if config.quote_scheduler not in QUOTE_SCHEDULERS:
            raise ValueError(f"invalid quote_scheduler {config.quote_scheduler!r}, must be one of {QUOTE_SCHEDULERS}")
        if config.quote_block_ref_mode not in QUOTE_BLOCK_REF_MODES:
            raise ValueError(
                f"invalid quote_block_ref_mode {config.quote_block_ref_mode!r}, "
                f"must be one of {QUOTE_BLOCK_REF_MODES}"
            )
        # R19-PLAN Q1 review (PR #63): a negative min_net_profit_usd deliberately
        # admits net-LOSS signals through to _finalize_quote_result -- this is
        # routine and intentional in shadow/replay (many existing tests pass
        # run_mode="live" with min_net_profit_usd=-1e18 purely to accept any
        # size; "live" here only means "real-time WS feed", NOT "real trading
        # enabled" -- see PipelineConfig.run_mode's own docstring). Those
        # net-negative orders still get an ArbPlan built (tools.live.arbplan):
        # compute_min_profit then raises ArbPlanError("NON_POSITIVE_EST_PROFIT: ...")
        # rather than fabricating a positive minProfit, and the order is
        # written with that recorded in arbplan_error (see
        # tools/test_shadow_arbplan_wiring.py). What must NEVER happen is a
        # negative threshold on a pipeline whose Governor could actually let a
        # trade through live (both LIVE_TRADING env AND
        # live_trading_config_flag true, per tools/live/governor.py's two-key
        # gate) -- asserted here, at construction, rather than only surfacing
        # as a stream of arbplan_error entries once orders start flowing.
        if (
            governor is not None
            and governor.config.live_trading_env_flag
            and governor.config.live_trading_config_flag
            and config.min_net_profit_usd < 0
        ):
            raise ValueError(
                f"PipelineConfig.min_net_profit_usd must be >= 0 when the Governor's "
                f"live-trading gate is fully armed (live_trading_env_flag and "
                f"live_trading_config_flag both True), got {config.min_net_profit_usd}"
            )
        self.watchlist = watchlist
        self._watchlist_by_canonical: Dict[str, Dict[str, Any]] = {
            canonical_pool_key(k): v for k, v in watchlist.items()
        }
        self._latest_fee_adjustment: Dict[str, Tuple[int, Tuple[int, int], int]] = {}
        self.pair_index = build_pair_index(watchlist)
        self.store = PoolStateStore(watchlist)
        self.client = client
        self.writer = writer
        self.config = config
        self.stats = PipelineStats()
        self.stats.quote_scheduler = config.quote_scheduler  # R20-QSCHED
        self.stats.tax_cache_missing_or_empty = bool(config.tax_cache_missing_or_empty)
        if config.executor_version == "v2":
            if config.algebra_pools is not None:
                self.algebra_pools = config.algebra_pools
            else:
                from tools.live.arbplan import load_algebra_pools
                self.algebra_pools = load_algebra_pools()
        else:
            self.algebra_pools = config.algebra_pools
        from tools.shadow.late_log import LateLogTracker
        self.late_log_tracker = LateLogTracker(enabled=(config.late_log_invalidation == "on"))

        # R20-PERSIST: pair persistence table initialization
        self._pair_persistence_table: Dict[str, Dict[str, Any]] = {}
        self.pair_persistence_sha256: Optional[str] = None
        self.pair_persistence_meta: Dict[str, Any] = {}
        if config.pair_persistence_table is not None:
            self._pair_persistence_table = dict(config.pair_persistence_table)
            self.pair_persistence_sha256 = config.pair_persistence_sha256
            self.pair_persistence_meta = dict(getattr(config.pair_persistence_table, "meta", getattr(config, "pair_persistence_meta", {})))
        elif config.pair_persistence_file is not None:
            from tools.persistence_table import load_persistence_table
            self._pair_persistence_table, self.pair_persistence_sha256 = load_persistence_table(
                config.pair_persistence_file
            )
            self.pair_persistence_meta = dict(getattr(self._pair_persistence_table, "meta", {}))

        # R16-LOCALQUOTE: only constructed when actually needed -- "rpc" mode
        # (the default) with --local-prescreen off never touches this, so its
        # behavior/cost is unchanged.
        #
        # R20-LPAUDIT / R20-LPON: local prescreen modes ("off" | "audit" | "on")
        self._audit_mode = config.local_prescreen == "audit"
        self._on_mode = config.local_prescreen == "on"
        self._local2_mode = config.quote_mode == "local2"
        self.store.inherit_v2_swap_reserves = bool(self._local2_mode or self._audit_mode or self._on_mode)
        if config.local_half_width_words is not None:
            config.local_state_half_width_words = config.local_half_width_words
            if not self._local2_mode:
                logger.warning(
                    "--local-half-width-words is specified outside local2 mode; "
                    "applied to local state store (quote_mode=%s)",
                    config.quote_mode,
                )
        if config.quote_mode == "rpc" and config.local2_word_boundary_steps == "on":
            logger.warning(
                "--local2-word-boundary-steps on: 该开关只影响 local2 报价与 local prescreen 估算"
            )
        if self._local2_mode and not config.local2_budget_defaults_applied:
            if config.local_half_width_words is None and config.local_state_half_width_words == 8:
                config.local_state_half_width_words = 16
            if config.local_audit_max_per_sec == 200:
                config.local_audit_max_per_sec = 2000
            if config.local_audit_max_cpu_ms_per_sec == 100.0:
                config.local_audit_max_cpu_ms_per_sec = 400.0

        # R20-S8: observability fields (order is_hooked_*/rate_limit_wait_ms, quotes_attempted_by_type, ...) are only
        # emitted when asked for, or implied by --skip-hooked-signals (the S5 configuration).
        self._obs_s8 = bool(config.observability_s8 or config.skip_hooked_signals)
        self._hook_allowlist_enabled = bool(
            config.hook_policy and config.hook_policy is not EMPTY and config.hook_policy.hooks
        )
        # R20-HOOK-MODELS
        from tools.shadow.v4_hook_models import V4HookModelRegistry
        self._hook_models_enabled = bool(config.v4_hook_models or config.hook_model_registry)
        if config.hook_model_registry is not None:
            self._hook_model_registry = config.hook_model_registry
        elif config.v4_hook_models:
            self._hook_model_registry = V4HookModelRegistry(config.v4_hook_models)
        else:
            self._hook_model_registry = None

        if self._hook_model_registry is not None:
            pools_enabled = 0
            for p_key, meta in self.watchlist.items():
                if meta.get("is_v4"):
                    key_obj = meta.get("key") if isinstance(meta.get("key"), dict) else {}
                    hooks = str(meta.get("hooks") or key_obj.get("hooks") or meta.get("hook_model") or "").strip().lower()
                    if hooks and self._hook_model_registry.is_hook_enabled(hooks):
                        meta["hook_model"] = hooks
                        meta["hook_model_instance"] = self._hook_model_registry.get_model(hooks)
                        pools_enabled += 1
            self.stats.hook_pools_enabled = pools_enabled
        self._prescreen_rng = random.Random(config.prescreen_seed)
        self.local_state_store: Optional[LocalStateStore] = (
            LocalStateStore(
                refresh_interval_seconds=(
                    config.local_state_refresh_seconds if (self._audit_mode or self._on_mode or self._local2_mode)
                    else config.local_state_refresh_interval_seconds
                ),
                half_width_words=config.local_state_half_width_words,
                slipstream_params_refresh_s=config.v3_onchain_fee_refresh_s,
            )
            if (config.quote_mode != "rpc" or self._audit_mode or self._on_mode) else None
        )
        if self.local_state_store is not None and (self._audit_mode or self._on_mode or self._local2_mode):
            self.local_state_store.strict_pinned = True
        self._jitter_rng = random.Random()  # injectable for tests

        # R20-LPAUDIT / R20-LPON: prescreen counters live OUTSIDE PipelineStats so that
        # every stats/summary/snapshot of a non-audit run is byte-identical to
        # before; they are emitted (summary["local_prescreen"]) in audit and on
        # modes.
        self.prescreen_stats = LocalPrescreenStats()
        # Background window bootstrap (audit and on modes). --quote-mode local
        # keeps its original synchronous, cu_budget-gated _ensure_local_window.
        self._bootstrap_queue: Optional[_HotPoolQueue] = None
        self._bootstrap_results: Optional[queue.Queue] = None
        self._bootstrap_workers: List[threading.Thread] = []
        self._bootstrap_in_flight: Set[str] = set()
        self._bootstrap_inflight_est_cu: Dict[str, int] = {}
        self._bootstrap_pending_logs: Dict[str, List[Dict[str, Any]]] = {}
        self._bootstrap_pending_log_total = 0
        self._bootstrap_fail_until: Dict[str, float] = {}  # pool key -> monotonic deadline
        self._bootstrap_issued = 0  # requests actually issued (all workers), under _bootstrap_lock
        self._bootstrap_hour_key: str = ""
        self._bootstrap_issued_current_hour = 0
        self._bootstrap_lock = threading.Lock()
        # R20-LBATCH: per-pool signal hit times (last 60 s) for hot-pool-first bootstrap ordering, and
        # the real request count of the last N finished bootstrap jobs (p50/p99 in the summary).
        self._pool_hits: Dict[str, Deque[float]] = {}
        self._pool_hits_lock = threading.Lock()
        self._bootstrap_job_calls: Deque[int] = deque(maxlen=4096)
        self._audit_clock: Callable[[], float] = time.monotonic  # injectable for tests
        self._audit_bucket_sec = -1
        self._audit_bucket_count = 0
        self._audit_bucket_cpu_ms = 0.0
        self._audit_bucket_sec_cpu = -1
        if self.local_state_store is not None and (self._audit_mode or self._on_mode or self._local2_mode):
            self._bootstrap_queue = _HotPoolQueue(self._pool_hot_score)
            self._bootstrap_results = queue.Queue()
            for i in range(max(1, int(config.local_bootstrap_workers))):
                t = threading.Thread(
                    target=self._bootstrap_worker_loop, name=f"shadow-bootstrap-worker-{i}", daemon=True,
                )
                t.start()
                self._bootstrap_workers.append(t)

        # R20-LOCAL2: eager bootstrap pools for local2 mode
        self._eager_bootstrap_pools: Set[str] = set()
        self._eager_todo: List[Dict[str, Any]] = []
        self._eager_completed_pools: Set[str] = set()
        self._eager_retry: List[Dict[str, Any]] = []
        self._eager_retries: Dict[str, int] = {}
        self._eager_retry_next_at = 0.0
        self._eager_bootstrap_start_time: Optional[float] = None
        self._pool_signal_counts: Dict[str, int] = {}
        self._pool_last_signal_time: Dict[str, float] = {}
        self._local2_last_quoted: Dict[Any, Any] = {}
        self._microbatch_handle = None
        # R20-RAMSES-FEE: pool keys that showed mismatch between registry and onchain fee()
        self._v3_fee_mismatch_pools: Set[str] = set()

        self._local_audit_writer: Optional[Any] = None
        self._final_audit_writer_stats: Optional[Dict[str, Any]] = None
        if (self._audit_mode or self._on_mode) and config.local_audit_path is not None:
            from tools.shadow.local_audit import LocalAuditWriter
            self._local_audit_writer = LocalAuditWriter(
                out_path=config.local_audit_path,
                max_rows=config.local_audit_max_rows,
            )
            self._local_audit_writer.start()
        # Optional callback(signal: detect.MispriceSignal) -> None, invoked for
        # EVERY detected mispricing signal, independent of whether it goes on
        # to be quoted or clears the net-profit threshold. Used by
        # tools/shadow/replay.py to record the detection layer's full output
        # for comparison against the resident radar's own candidate ranking
        # (both use the identical gap_bps/hurdle_bps/excess_bps judge), since
        # only a CU-budget-limited fraction of signals ever reach quote_signal.
        self.on_signal = on_signal
        self.governor = governor
        self.on_order = on_order

        # R18-C4 (M1): resolved ONCE here (not per-order) if the caller left
        # config.median_gas_used/gas_source unset -- see
        # load_default_gas_estimate(). Every existing unit test that builds
        # a PipelineConfig without these two fields gets exactly the
        # pre-existing DEFAULT_MEDIAN_GAS_USED behavior, just now with an
        # explicit, honest gas_source string recorded on every order instead
        # of an unattributed constant.
        if config.median_gas_used is None or config.gas_source is None:
            resolved_gas, resolved_source = load_default_gas_estimate()
            if config.median_gas_used is None:
                config.median_gas_used = resolved_gas
            if config.gas_source is None:
                config.gas_source = resolved_source

        # R18-C4: base_fee_wei/eth_price_usd refresh bookkeeping. eth_price
        # is read for free from whichever watchlist pool(s) pair WETH against
        # a USDG/USDC stable leg -- this pipeline already tracks their price
        # live via the `logs` subscription it is already paying for, so this
        # costs zero additional RPC. base_fee needs one real eth_gasPrice
        # call per refresh (counted in the RU meter).
        self._weth_stable_pools: List[str] = [
            key for key, meta in watchlist.items()
            if WETH_ADDR in (normalize_token_addr(meta.get("token0", "")), normalize_token_addr(meta.get("token1", "")))
            and (USDG_ADDR in (normalize_token_addr(meta.get("token0", "")), normalize_token_addr(meta.get("token1", "")))
                 or USDC_ADDR in (normalize_token_addr(meta.get("token0", "")), normalize_token_addr(meta.get("token1", ""))))
        ]
        # R20-S8 (--eth-price-exclude-hooked): never read the ETH/USD price from a hooked V4 pool (hooks != 0). If
        # EVERY WETH/stable pool on the watchlist is hooked the list is kept as-is (a hooked reference is still better
        # than no price at all: every net-profit calculation would fail with MISSING_ETH_PRICE) and a warning is logged.
        if config.eth_price_exclude_hooked:
            _non_hooked_refs = [
                key for key in self._weth_stable_pools
                if not (watchlist[key].get("is_v4") and _hooks_field_nonzero(watchlist[key]))
            ]
            if _non_hooked_refs or not self._weth_stable_pools:
                self._weth_stable_pools = _non_hooked_refs
            else:
                logger.warning(
                    "R20-S8: --eth-price-exclude-hooked: every WETH/stable pricing-reference pool is hooked V4; "
                    "keeping them (no non-hooked ETH price source on the watchlist)")
        # Seeded to "now" (not None) so the FIRST refresh only fires after a
        # full interval has elapsed -- a short-lived run (including nearly
        # every existing unit test, which runs in milliseconds) sees ZERO
        # eth_gasPrice calls, exactly the pre-R18-C4 call-count behavior,
        # rather than an immediate refresh at construction time.
        self._last_market_refs_refresh_monotonic: Optional[float] = time.monotonic()
        self._market_refs_backoff_s: float = 2.0
        self._market_refs_next_interval_s: Optional[float] = None
        # R20-LQ2: audit/on/local2 -- the first market-refs refresh happens right at startup (not after a full
        # interval) while base_fee_wei / eth_price_usd is still unknown, so the first 60 s are not all
        # MISSING_BASE_FEE. Off mode (non-local2) keeps the seeded-to-now behaviour; an explicitly supplied
        # --base-fee-gwei / --eth-price-usd is also left to the normal 60 s cadence.
        if ((config.local_prescreen in ("audit", "on") or config.quote_mode == "local2")
                and (config.base_fee_wei is None or config.eth_price_usd is None)):
            self._last_market_refs_refresh_monotonic = None
        # R20-LQ2 (audit/on only, caller thread only): pool key -> the last few applied Swap/Sync positions
        # (block, logIndex), to tell at audit-row time whether a pool saw a swap AFTER the signal's own log in
        # the signal's block (the on-chain quote reads END-of-block state, the local estimate stops at the log).
        self._swap_positions: Dict[str, Deque[Tuple[int, int]]] = {}
        # R19-RU (Q1 review of PR #65): construction-time anchor for
        # _maybe_check_eth_price_warmup_timeout -- see that method and
        # PipelineConfig.eth_price_warmup_timeout_seconds.
        self._start_monotonic: float = time.monotonic()
        self.last_market_refs: Dict[str, Any] = {
            "base_fee_wei": config.base_fee_wei, "eth_price_usd": config.eth_price_usd,
            "refreshed_at_utc": None, "eth_price_source_pool": None, "base_fee_source": None,
        }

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
        self.block_time_table = BlockLocalTimeTable(out_path=config.block_arrivals_jsonl_path)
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

        # R20-QSCHED: bounded sample of big signals we dropped ourselves (see
        # PipelineConfig.dropped_big_signal_bps). The file is created LAZILY on
        # the first line (a run that drops no big signal leaves no empty file),
        # and flushed in batches (every _DROPPED_BIG_FLUSH_LINES lines or
        # _DROPPED_BIG_FLUSH_SECONDS, plus stats_summary()/close()) instead of
        # per line. _dropped_big_seen holds the (pair, block) keys already
        # written; it can never outgrow dropped_big_signals_max_lines.
        self._dropped_big_fh = None
        self._dropped_big_seen: set = set()
        self._dropped_big_unflushed = 0
        self._dropped_big_last_flush = time.monotonic()

        # R18-C3: RU metering + hourly budget. See tools/shadow/ru_meter.py.
        self.ru_meter = RuMeter(
            out_path=config.ru_meter_out_path, flush_interval_seconds=config.ru_meter_flush_interval_seconds,
            weights=config.ru_weights, default_weight=config.ru_weights_default,
        )

        # R20: periodic stats snapshots state
        self._last_stats_snapshot_monotonic: Optional[float] = self._start_monotonic
        self._stats_snapshot_fh: Optional[Any] = None
        self._stats_snapshot_write_error_logged: bool = False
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
        if config.async_quoting or (self._local2_mode and config.local2_verify_sample_pct > 0):
            if config.quote_scheduler == "priority":
                self._quote_queue = _PriorityQuoteQueue(maxsize=config.quote_queue_maxsize)
            else:
                self._quote_queue = queue.Queue(maxsize=config.quote_queue_maxsize)
            self._quote_results = queue.Queue()
            for i in range(max(1, config.quote_worker_threads)):
                t = threading.Thread(
                    target=self._quote_worker_loop, name=f"shadow-quote-worker-{i}", daemon=True
                )
                t.start()
                self._quote_workers.append(t)

        self._local2_verify_path = config.local2_verify_path
        self._local2_verify_writer: Optional[AtomicRotatingJsonlWriter] = None
        self._local2_microbatch_pending: Dict[int, Dict[Tuple[str, str], Dict[str, Any]]] = {}
        self._microbatch_scheduled: bool = False

        # R20-LOOPSTALL: off-loop side HTTP (see PipelineConfig.async_side_http).
        # Worker threads touch ONLY self.client (+ guard_rpc_method); every
        # piece of pipeline state below is read/written on the caller's thread.
        self._side_jobs: Optional["queue.Queue"] = None
        self._side_results: Optional["queue.Queue"] = None
        self._side_workers: List[threading.Thread] = []
        self._side_seq = 0
        # job_id -> closing record built by _finalize_closing whose write is
        # waiting for its tx-sender lookup result (written exactly once: on
        # result, or as LOOKUP_INCOMPLETE_AT_SHUTDOWN by flush_incomplete_side_http).
        self._pending_tx_sender: Dict[int, Dict[str, Any]] = {}
        self._gas_job_in_flight = False
        # name -> zero-arg callable returning a JSON-able value, merged into
        # stats_summary() (e.g. runner.py registers "event_loop_lag").
        self._summary_providers: Dict[str, Callable[[], Any]] = {}
        if config.async_side_http:
            self._side_jobs = queue.Queue()
            self._side_results = queue.Queue()
            for i in range(max(1, config.side_http_threads)):
                t = threading.Thread(target=self._side_http_worker_loop, name=f"shadow-side-http-{i}", daemon=True)
                t.start()
                self._side_workers.append(t)

        if self._local2_mode:
            for _p_pair, _pools in self.pair_index.items():
                for _p in _pools:
                    _m = self.watchlist.get(_p)
                    if _m and (_m.get("is_v3") or _m.get("is_v4")):
                        self._eager_bootstrap_pools.add(_p.lower())
            self.stats.eager_bootstrap_pools_total = len(self._eager_bootstrap_pools)
            self._eager_bootstrap_start_time = time.time()
            self._eager_todo = [self.watchlist[p] for p in sorted(self._eager_bootstrap_pools) if p in self.watchlist]
        # R20-ENGPREP: immediate wakeup of event loop when quote worker enqueues result
        self._event_loop: Optional[Any] = None
        self._wakeup_lock = threading.Lock()
        self._wakeup_pending = False
        self._quote_result_pickup_ms_samples: Deque[float] = deque(maxlen=4096)
        self._quote_result_pickup_n: int = 0
        self._quote_result_pickup_max: Optional[float] = None
        self._wakeup_scheduled_count: int = 0
        self._wakeup_coalesced_count: int = 0
        self._wakeup_degraded_count: int = 0
        # R20-SLIPSTREAM-FEE: per-pool tracker for Aerodrome Slipstream dynamic fee modeling
        self._slipstream_factories: frozenset[str] = frozenset(
            f.lower() for f in (config.slipstream_dynfee_factories or ()) if f
        )
        self._slipstream_trackers: Dict[str, SlipstreamPoolTracker] = {}
        self._slipstream_untrusted_reasons: Dict[str, int] = {}
        self._fee_computed_vs_registry_mismatch: int = 0
        self._slipstream_mismatch_pools: Set[str] = set()
        self._onchain_block_timestamps: Dict[int, int] = {}
        # fix2 M1: pools with swaps queued while waiting for their block's on-chain timestamp
        self._slipstream_pending_pools: Set[str] = set()
        self._slipstream_clock: Callable[[], float] = time.monotonic  # tests may replace
        self._slipstream_pending_max_blocks: int = SLIPSTREAM_PENDING_MAX_BLOCKS
        self._slipstream_pending_max_age_s: float = SLIPSTREAM_PENDING_MAX_AGE_S
        # fix2 M2: factories whose module parameters failed (re)verification -> untrusted until a
        # later bootstrap of a pool of that factory verifies them again
        self._slipstream_params_bad: Set[str] = set()
        # fix3 N2: buffer swap logs before the first window / tracker is installed
        self._slipstream_preinstall_swaps: Dict[str, List[Tuple[int, Optional[int]]]] = {}
        # fix4 N5-r4: overflow state and counters when preinstall buffer exceeds cap (256)
        self._slipstream_preinstall_overflow_pools: Set[str] = set()
        self._slipstream_preinstall_max_seen_block: Dict[str, int] = {}
        self.slipstream_preinstall_buffer_overflow_count: int = 0
        self._slipstream_warned_base_fee: bool = False

    def set_event_loop(self, loop: Optional[Any]) -> None:
        """R20-ENGPREP: wires the asyncio event loop for threadsafe immediate quote-result wakeup."""
        with self._wakeup_lock:
            self._wakeup_pending = False
        self._event_loop = loop

    @property
    def hook_model_registry(self) -> Optional[Any]:
        return self._hook_model_registry

    def refresh_hook_models(self, now_ns: Optional[int] = None) -> Dict[str, int]:
        """R20-HOOK-MODELS: off-loop refresh of all modeled Class-D hook pools in the watchlist."""
        if not self._hook_models_enabled or self._hook_model_registry is None:
            return {}
        priority_client = PriorityClient(self.client, PRIORITY_SIDE)
        try:
            failures = self._hook_model_registry.refresh(
                self.watchlist,
                priority_client,
                now_ns=now_ns,
            )
            if failures:
                for pid, cnt in failures.items():
                    self.stats.hook_model_untrusted_reasons["HOOK_REFRESH_FAILED"] = (
                        self.stats.hook_model_untrusted_reasons.get("HOOK_REFRESH_FAILED", 0) + cnt
                    )
            return failures
        except Exception:
            self.stats.hook_model_untrusted_reasons["HOOK_REFRESH_EXCEPTION"] = (
                self.stats.hook_model_untrusted_reasons.get("HOOK_REFRESH_EXCEPTION", 0) + 1
            )
            return {}

    def _is_slipstream_pool(self, pool_meta: Optional[Dict[str, Any]]) -> bool:
        """R20-SLIPSTREAM-FEE: True if pool is a V3 pool created by a configured Slipstream factory."""
        if not self._slipstream_factories or pool_meta is None or not pool_meta.get("is_v3"):
            return False
        fac = str(pool_meta.get("factory", "")).strip().lower()
        return bool(fac and fac in self._slipstream_factories)

    def _record_slipstream_untrusted_reason(self, reason: str) -> None:
        self._slipstream_untrusted_reasons[reason] = (
            self._slipstream_untrusted_reasons.get(reason, 0) + 1
        )

    def _get_block_timestamp(
        self, block_number: Optional[int], received_monotonic_ns: Optional[int] = None
    ) -> Optional[int]:
        if block_number is not None:
            return self._onchain_block_timestamps.get(block_number)
        return None

    def _slipstream_flush_pending(self, pool_key: str) -> None:
        """fix2 M1: fold queued swaps of one pool into its timeline once their block timestamps are known;
        give up (mark_gap, SLIPSTREAM_NO_TIMESTAMP) after the bounded wait."""
        tracker = self._slipstream_trackers.get(pool_key)
        if tracker is None:
            self._slipstream_pending_pools.discard(pool_key)
            return
        timed_out = tracker.flush_pending(
            self._get_block_timestamp,
            self._slipstream_clock(),
            self._current_feed_head(),
            max_blocks=self._slipstream_pending_max_blocks,
            max_age_s=self._slipstream_pending_max_age_s,
        )
        if timed_out:
            self._record_slipstream_untrusted_reason("SLIPSTREAM_NO_TIMESTAMP")
        if not tracker.pending:
            self._slipstream_pending_pools.discard(pool_key)

    def _call_slipstream_getfee_fallback(self, module_addr: str, pool_addr: str) -> Optional[int]:
        if self.config.cu_budget is not None and self.stats.cu_used >= self.config.cu_budget:
            return None
        data = SEL_GET_FEE + canonical_pool_key(pool_addr)[2:].rjust(64, "0")
        try:
            res, _err = _eth_call_raw(self.client, module_addr, data, "latest")
            self.stats.cu_used += CU_WEIGHTS.get("eth_call", 26)
            self._record_ru("eth_call", n=1)
            if res and len(res) >= 66:
                return int(res[:66], 16)
        except Exception:
            return None
        return None

    def _is_v3_onchain_fee_pool(self, pool_meta: Optional[Dict[str, Any]]) -> bool:
        """R20-RAMSES-FEE: True if pool is a V3 pool belonging to a configured on-chain fee venue."""
        if pool_meta is None or not pool_meta.get("is_v3"):
            return False
        if not self.config.v3_onchain_fee_venues:
            return False
        venue = str(pool_meta.get("venue", "")).strip().lower()
        return bool(venue and venue in self.config.v3_onchain_fee_venues)

    def _get_watchlist_meta(self, key: Optional[str]) -> Optional[Dict[str, Any]]:
        """R20-RAMSES-FEE: case-insensitive watchlist lookup via canonical pool key."""
        if not key:
            return None
        if key in self.watchlist:
            return self.watchlist[key]
        k_canon = canonical_pool_key(key)
        return self._watchlist_by_canonical.get(k_canon)

    def _try_apply_fee_adjustment_event(self, log: Dict[str, Any]) -> bool:
        """R20-RAMSES-FEE: event-driven fee update for Ramses V3 FeeAdjustment logs.
        Updates window.onchain_fee_pips, source, and freshness timestamp in (block, logIndex) order."""
        if not self.config.v3_onchain_fee_venues:
            return False
        from tools.shadow.local_state import LocalStateStore
        dec = LocalStateStore.decode_v3_fee_adjustment_log(log)
        if dec is None:
            return False
        pool = dec["pool"]
        meta = self._get_watchlist_meta(pool)
        if not self._is_v3_onchain_fee_pool(meta):
            return True  # recognized event on unlisted pool: absorb and skip price path
        evt_id = (dec["block_number"], dec["log_index"])
        now_ns = time.monotonic_ns()
        new_fee = dec["new_fee"]
        if new_fee <= 0:
            self.stats.logs_skipped_undecodable += 1
            return True

        if self.local_state_store is not None:
            win = self.local_state_store.windows.get(pool)
            if win is not None and win.initialized:
                # N1: FeeAdjustment 事件块号 <= window.pinned_block 时忽略，不改费率、不刷新新鲜度戳
                if win.pinned_block is not None and evt_id[0] <= win.pinned_block:
                    return True
                if win.last_fee_event_id is not None and evt_id <= win.last_fee_event_id:
                    return True

        # Track latest fee adjustment for replay or future window installation
        prev_adj = self._latest_fee_adjustment.get(pool)
        if prev_adj is not None and evt_id <= prev_adj[1]:
            # Out of order: older than already known adjustment
            return True
        self._latest_fee_adjustment[pool] = (new_fee, evt_id, now_ns)

        if self.local_state_store is not None:
            win = self.local_state_store.windows.get(pool)
            if win is not None and win.initialized:
                win.onchain_fee_pips = new_fee
                win.fee_source = "fee_event"
                win.fee_last_confirmed_monotonic_ns = now_ns
                win.last_fee_event_id = evt_id
        self.stats.v3_fee_events_applied += 1
        return True

    def _schedule_quote_result_wakeup(self) -> None:
        """R20-ENGPREP: called by quote worker thread after putting a result into self._quote_results.
        Wakes up the event loop thread to run pump_quote_results() immediately. Coalesces pending wakeups."""
        if self.config.quote_result_wakeup != "on":
            return
        loop = self._event_loop
        if loop is None:
            self._wakeup_degraded_count += 1
            return
        try:
            if loop.is_closed():
                self._wakeup_degraded_count += 1
                return
            with self._wakeup_lock:
                if self._wakeup_pending:
                    self._wakeup_coalesced_count += 1
                    return
                self._wakeup_pending = True
            try:
                loop.call_soon_threadsafe(self._on_wakeup_pump)
                self._wakeup_scheduled_count += 1
            except RuntimeError:
                with self._wakeup_lock:
                    self._wakeup_pending = False
                self._wakeup_degraded_count += 1
        except Exception:
            with self._wakeup_lock:
                self._wakeup_pending = False
            self._wakeup_degraded_count += 1

    def _on_wakeup_pump(self) -> None:
        """R20-ENGPREP: executed on the event loop thread to immediately drain quote results."""
        with self._wakeup_lock:
            self._wakeup_pending = False
        try:
            self.pump_quote_results()
            self.pump_side_http_results()
            self.ru_meter.maybe_flush()
            self._maybe_write_stats_snapshot()
        except Exception:
            logger.exception("Error in quote result wakeup pump")

    def _record_pickup_sample(self, latency_ms: float) -> None:
        self._quote_result_pickup_ms_samples.append(latency_ms)
        self._quote_result_pickup_n += 1
        if self._quote_result_pickup_max is None or latency_ms > self._quote_result_pickup_max:
            self._quote_result_pickup_max = latency_ms

    def quote_result_pickup_summary(self) -> Dict[str, Any]:
        """R20-ENGPREP: p50/p90/p99/max/n of quote result pickup latency (enqueued -> pumped)."""
        samples = self._quote_result_pickup_ms_samples
        n_ring = len(samples)
        total_n = self._quote_result_pickup_n
        if n_ring == 0:
            return {"p50": None, "p90": None, "p99": None, "max": None, "n": 0}
        s = sorted(samples)
        def _pct(p: float) -> float:
            k = max(0, min(n_ring - 1, int(-(-p * n_ring // 100)) - 1))
            return round(float(s[k]), 4)
        return {
            "p50": _pct(50.0),
            "p90": _pct(90.0),
            "p99": _pct(99.0),
            "max": round(float(self._quote_result_pickup_max), 4) if self._quote_result_pickup_max is not None else round(float(s[-1]), 4),
            "n": total_n,
        }

    def set_summary_provider(self, name: str, fn: Callable[[], Any]) -> None:
        """R20-LOOPSTALL: attaches an extra top-level key to stats_summary()
        (therefore to stats snapshots and run_summary.json). A provider that
        raises is skipped, never propagated (diagnostics side-channel)."""
        self._summary_providers[name] = fn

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
        # R20-LOOPSTALL: closing records whose tx-sender lookup is still in
        # flight are written before this returns (or explicitly marked incomplete).
        self.drain_side_http()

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
        if self.config.quote_mode == "local2":
            try:
                self.flush_microbatch()
            except Exception:
                pass
            if self._quote_workers:
                try:
                    self.shutdown_quote_workers()
                except Exception:
                    pass
        # R20-LOOPSTALL: safety net for a caller that never drained -- pending
        # closing records are written (marked incomplete) before the file closes.
        self.flush_incomplete_side_http()
        self._stop_side_http_workers()
        # R20-LPAUDIT: stop bootstrap workers and close local audit writer
        self._stop_bootstrap_workers()
        if self._local_audit_writer is not None:
            self._local_audit_writer.close()  # best-effort flush of everything queued
            self._final_audit_writer_stats = self._local_audit_writer.stats()
            self._local_audit_writer = None
        if self._closing_fh is not None:
            self._closing_fh.close()
        if self._signals_fh is not None:
            self._signals_fh.close()
        if self._dropped_big_fh is not None:
            self._flush_dropped_big()
            self._dropped_big_fh.close()
            self._dropped_big_fh = None
        if self._stats_snapshot_fh is not None:
            try:
                self._stats_snapshot_fh.close()
            except Exception:
                pass
            self._stats_snapshot_fh = None
        self.ru_meter.close()
        self.block_time_table.close()

    @property
    def pair_persistence_enabled(self) -> bool:
        if self.config.pair_persistence_table is None and self.config.pair_persistence_file is None:
            return False
        return bool(
            self.config.min_pair_persist_p50_blocks > 0
            or self.config.max_pair_close_le1_frac < 1.0
            or self.config.pair_persist_unknown == "drop"
        )

    def stats_summary(self) -> Dict[str, Any]:
        """
        R18-C5: everything tools/shadow/daily_report.py needs about THIS
        run that is not already recoverable by re-reading the run's own
        JSONL files (quote_fail_reasons, ru_degradations,
        signals_skipped_*, market-refs provenance, ...) -- callers
        (runner.py/replay.py) write this to <run dir>/run_summary.json at
        shutdown so a daily report never has to re-run anything to get it.
        """
        self._flush_dropped_big()
        stats_dict = asdict(self.stats)
        # R20-LOOPSTALL: bounded ring -> plain list, same key/shape as before.
        stats_dict["quote_queue_depth_samples"] = list(self.stats.quote_queue_depth_samples)
        if not self.pair_persistence_enabled:
            # R20-PERSIST: preserve byte-for-byte pre-change PipelineStats shape when filter is off
            stats_dict.pop("signals_dropped_pair_persistence", None)
            stats_dict.pop("signals_dropped_pair_persistence_low", None)
            stats_dict.pop("signals_dropped_pair_persistence_unknown", None)
            stats_dict.pop("signals_dropped_pair_persistence_by_reason", None)
            stats_dict.pop("signals_dropped_pair_persistence_by_type", None)
            stats_dict.pop("signals_dropped_pair_persistence_by_hour", None)
            stats_dict.pop("pair_persistence_lookups", None)
            stats_dict.pop("pair_persistence_hits", None)
            stats_dict.pop("pair_persistence_unknown_allowed", None)
            stats_dict.pop("pair_persistence_unknown_dropped", None)
            stats_dict.pop("pair_persistence_insufficient_allowed", None)
            stats_dict.pop("persistence_key_mismatch_suspected", None)
        if self.config.local_prescreen in ("off", "audit"):
            # R20-LPON: preserve byte-for-byte pre-change PipelineStats shape for off and audit modes
            stats_dict.pop("signals_dropped_local_prescreen", None)
            stats_dict.pop("signals_dropped_local_prescreen_by_type", None)
            stats_dict.pop("signals_dropped_local_prescreen_by_reason", None)
            stats_dict.pop("signals_dropped_local_prescreen_by_hour", None)
        if self.config.quote_mode != "local2":
            for _k in (
                "local2_no_estimate_by_reason",
                "local2_untrusted_by_reason",
                "local2_orders_emitted",
                "local2_below_min_net_profit",
                "local2_microbatch_delays_ms",
                "local2_verify_attempted",
                "local2_verify_match",
                "local2_verify_mismatch",
                "local2_verify_stale",
                "local2_verify_rpc_failed",
                "bootstrap_pump_exceptions",
                "eager_bootstrap_completed_at",
                "eager_bootstrap_duration_s",
                "eager_bootstrap_pools_total",
                "eager_bootstrap_pools_completed",
                "local2_partial_grid_interior_trusted",
                "bootstrap_skipped_unsupported_v3_variant",
            ):
                stats_dict.pop(_k, None)
        else:
            stats_dict.pop("local2_microbatch_delays_ms", None)
            stats_dict["bootstrap_skipped_unsupported_v3_variant"] = getattr(
                self.prescreen_stats, "bootstrap_skipped_unsupported_v3_variant", 0
            )
        # R20-S8: keep the pre-S8 PipelineStats shape unless the corresponding switch is on.
        if not self.config.skip_hooked_signals:
            stats_dict.pop("signals_skipped_hooked", None)
            stats_dict.pop("signals_skipped_hooked_by_type", None)
        if not self._obs_s8:
            stats_dict.pop("quotes_attempted_by_type", None)
            stats_dict.pop("quotes_below_min_net_profit", None)
        if not self._hook_allowlist_enabled:
            stats_dict.pop("signals_hooked_allowlisted_by_tier", None)
        if not self.config.v3_onchain_fee_venues and not self._slipstream_factories:
            stats_dict.pop("signals_skipped_onchain_fee_untrusted", None)
            stats_dict.pop("v3_fee_events_applied", None)
        if not self._hook_models_enabled:
            stats_dict.pop("hook_pools_enabled", None)
            stats_dict.pop("hook_model_untrusted_reasons", None)
            stats_dict.pop("signals_skipped_hook_model_untrusted", None)
        if self.on_order is None:
            stats_dict.pop("on_order_errors", None)
        stats_dict.pop("market_refs_nonpositive_gas_price", None)
        if self.config.effective_fee_hurdle == "off":
            stats_dict.pop("fee_hurdle_mismatch", None)
            stats_dict.pop("fee_hurdle_fallback_registry", None)
        if self.config.min_effective_excess_bps <= 0:
            stats_dict.pop("orders_dropped_min_effective_excess", None)
        summary = {
            "schema_version": "r18-run-summary/1.0",
            "stats": stats_dict,
            # R20-QSCHED: also in stats["quote_scheduler"]; top-level copy is
            # what reports read to stratify / refuse to pool modes.
            "quote_scheduler": self.config.quote_scheduler,
            "block_time_table_entries": len(self.block_time_table),
            "block_time_table_source_counts": dict(self.block_time_table_source_counts),
            "last_market_refs": dict(self.last_market_refs),
            "gas_source": self.config.gas_source,
            "median_gas_used": self.config.median_gas_used,
            "run_mode": self.config.run_mode,
            "run_id": self.config.run_id,
            "open_closing_watches_at_write_time": len(self.closing_watches),
            "tax_cache_missing_or_empty": self.stats.tax_cache_missing_or_empty,
        }
        if self._obs_s8 or self.config.min_net_profit_usd > 0:
            # R20-S8: the pre-registered trading threshold; gate_check / daily_report / sensitivity /
            # analyze_local_audit read it back as their default. Absent (not written) under the default
            # configuration so the default summary is byte-identical.
            summary["min_net_profit_usd"] = self.config.min_net_profit_usd
        if self._audit_mode or self._on_mode:
            try:
                summary["local_prescreen"] = self._local_prescreen_summary()
            except Exception:  # diagnostics only
                pass
        if self.config.quote_mode == "local2":
            delays = list(self.stats.local2_microbatch_delays_ms)
            mb_p50 = 0.0
            mb_p90 = 0.0
            mb_p99 = 0.0
            n_delays = len(delays)
            if n_delays > 0:
                s_delays = sorted(delays)
                def _pct(p: float) -> float:
                    k = max(0, min(n_delays - 1, int(-(-p * n_delays // 100)) - 1))
                    return round(float(s_delays[k]), 4)
                mb_p50 = _pct(50.0)
                mb_p90 = _pct(90.0)
                mb_p99 = _pct(99.0)
            summary["local2"] = {
                "orders_emitted": self.stats.local2_orders_emitted,
                "no_estimate_by_reason": dict(self.stats.local2_no_estimate_by_reason),
                "untrusted_by_reason": dict(self.stats.local2_untrusted_by_reason),
                "verify_attempted": self.stats.local2_verify_attempted,
                "verify_match": self.stats.local2_verify_match,
                "verify_mismatch": self.stats.local2_verify_mismatch,
                "microbatch_delay_ms_p50": mb_p50,
                "microbatch_delay_ms_p90": mb_p90,
                "microbatch_delay_ms_p99": mb_p99,
                "microbatch_delay_ms_n": n_delays,
                "bootstrap_eager_attempted": self.stats.eager_bootstrap_pools_total,
                "bootstrap_eager_succeeded": self.stats.eager_bootstrap_pools_completed,
                "bootstrap_eager_duration_ms": (
                    None if self.stats.eager_bootstrap_duration_s is None
                    else round(self.stats.eager_bootstrap_duration_s * 1000.0, 3)
                ),
                "bootstrap_requests_issued_current_hour": getattr(self, "_bootstrap_issued_current_hour", 0),
                "bootstrap_request_hourly_cap": self.config.local_bootstrap_request_cap,
                "bootstrap_skipped_unsupported_v3_variant": getattr(self.prescreen_stats, "bootstrap_skipped_unsupported_v3_variant", 0),
                "partial_grid_interior_trusted": self.stats.local2_partial_grid_interior_trusted,
            }
        if self.config.v3_onchain_fee_venues:
            mismatch_count = len(self._v3_fee_mismatch_pools)
            events_applied = self.stats.v3_fee_events_applied
            summary["v3_onchain_fee_venues"] = sorted(self.config.v3_onchain_fee_venues)
            summary["v3_onchain_fee_refresh_s"] = self.config.v3_onchain_fee_refresh_s
            summary["v3_onchain_fee_max_age_s"] = self.config.v3_onchain_fee_max_age_s
            if self.config.v3_onchain_fee_margin_pips > 0:
                summary["v3_onchain_fee_margin_pips"] = self.config.v3_onchain_fee_margin_pips
            summary["v3_fee_registry_mismatch"] = mismatch_count
            summary["v3_fee_events_applied"] = events_applied
            if "local2" in summary:
                summary["local2"]["v3_fee_registry_mismatch"] = mismatch_count
                summary["local2"]["v3_fee_events_applied"] = events_applied
        if self.config.effective_fee_hurdle == "on":
            summary["effective_fee_hurdle"] = "on"
            summary["fee_hurdle_mismatch"] = self.stats.fee_hurdle_mismatch
            summary["fee_hurdle_fallback_registry"] = self.stats.fee_hurdle_fallback_registry
        if self.config.min_effective_excess_bps > 0:
            summary["min_effective_excess_bps"] = self.config.min_effective_excess_bps
            summary["orders_dropped_min_effective_excess"] = self.stats.orders_dropped_min_effective_excess
        if self._hook_models_enabled:
            summary["hook_pools_enabled"] = self.stats.hook_pools_enabled
            summary["hook_model_untrusted_reasons"] = dict(self.stats.hook_model_untrusted_reasons)
            summary["v4_hook_model_refresh_s"] = self.config.v4_hook_model_refresh_s
        if self._slipstream_factories:
            summary["slipstream_pools_tracked"] = len(self._slipstream_trackers)
            summary["fee_untrusted_reasons"] = dict(self._slipstream_untrusted_reasons)
            summary["fee_computed_vs_registry_mismatch"] = self._fee_computed_vs_registry_mismatch
            summary["slipstream_base_fee_read_failures"] = (
                self.local_state_store.slipstream_base_fee_read_failures
                if self.local_state_store is not None
                else 0
            )
            summary["slipstream_params_mismatch_count"] = (
                self.local_state_store.slipstream_params_mismatch_count
                if self.local_state_store is not None
                else 0
            )
            summary["slipstream_params_read_failures"] = (
                self.local_state_store.slipstream_params_read_failures
                if self.local_state_store is not None
                else 0
            )
            summary["slipstream_preinstall_buffer_overflow_count"] = self.slipstream_preinstall_buffer_overflow_count
        for name, fn in self._summary_providers.items():
            if name == "quote_result_pickup_ms" and self.config.quote_result_wakeup != "on":
                continue
            try:
                summary[name] = fn()
            except Exception:  # diagnostics only -- never break a snapshot/summary
                pass
        if self.config.quote_result_wakeup == "on":
            if "quote_result_pickup_ms" not in summary:
                summary["quote_result_pickup_ms"] = self.quote_result_pickup_summary()
            summary["quote_result_wakeup"] = {
                "scheduled": self._wakeup_scheduled_count,
                "coalesced": self._wakeup_coalesced_count,
                "degraded": self._wakeup_degraded_count,
            }
        return summary

    def _write_stats_snapshot_line(self, record: Dict[str, Any]) -> bool:
        if self.config.stats_snapshot_path is None:
            return False
        try:
            line = json.dumps(record, sort_keys=True, default=str) + "\n"
            if self._stats_snapshot_fh is None:
                self.config.stats_snapshot_path.parent.mkdir(parents=True, exist_ok=True)
                self._stats_snapshot_fh = open(self.config.stats_snapshot_path, "a", encoding="utf-8")
            self._stats_snapshot_fh.write(line)
            self._stats_snapshot_fh.flush()
            return True
        except Exception as e:
            self.stats.stats_snapshot_write_errors += 1
            if not self._stats_snapshot_write_error_logged:
                self._stats_snapshot_write_error_logged = True
                logger.error("Failed to write stats snapshot to %s: %s", self.config.stats_snapshot_path, e)
            try:
                if self._stats_snapshot_fh is not None:
                    self._stats_snapshot_fh.close()
            except Exception:
                pass
            self._stats_snapshot_fh = None
            return False

    def write_stats_snapshot(self, now_monotonic: Optional[float] = None) -> Optional[Dict[str, Any]]:
        """R20: writes ONE in-memory stats snapshot line to stats_snapshot_path
        (stats_snapshots.jsonl) in append mode. Zero extra RPC. Returns the
        written dict, or None if disabled or on error (write error is logged
        once and counted in stats.stats_snapshot_write_errors, never raises)."""
        if self.config.stats_snapshot_path is None or self.config.stats_snapshot_interval_seconds <= 0:
            return None
        now_m = time.monotonic() if now_monotonic is None else now_monotonic
        self._last_stats_snapshot_monotonic = now_m
        # R20 hot-path-safety fix: building the record (stats_summary() --
        # asdict() over PipelineStats, dict()/len() over a few more
        # collections -- plus the wall-clock timestamp math) must be exactly
        # as exception-safe as the write itself. Before this fix only
        # _write_stats_snapshot_line()'s body was wrapped, so a failure here
        # (e.g. a pathological wall_ts overflowing datetime.fromtimestamp)
        # would propagate straight out of on_new_head/handle_log and could
        # take down the live event loop -- never acceptable for a
        # diagnostics side-channel. Never raises; counts+logs like the write
        # path instead.
        try:
            elapsed = max(0.0, now_m - self._start_monotonic)
            if now_monotonic is not None:
                wall_ts = (int(now_m * 1e9) + self._monotonic_to_wall_offset_ns) / 1e9
            else:
                wall_ts = time.time()
            record = {
                "ts_utc": datetime.fromtimestamp(wall_ts, tz=timezone.utc).isoformat(),
                "elapsed_s": round(elapsed, 3),
                **self.stats_summary(),
            }
        except Exception as e:
            self.stats.stats_snapshot_write_errors += 1
            if not self._stats_snapshot_write_error_logged:
                self._stats_snapshot_write_error_logged = True
                logger.error("Failed to build stats snapshot record: %s", e)
            return None
        ok = self._write_stats_snapshot_line(record)
        return record if ok else None

    def _maybe_write_stats_snapshot(self, now_monotonic: Optional[float] = None) -> bool:
        if self.config.stats_snapshot_path is None or self.config.stats_snapshot_interval_seconds <= 0:
            return False
        now = time.monotonic() if now_monotonic is None else now_monotonic
        # R20 fix: `now - last < interval` is float-precision-fragile once
        # time.monotonic()'s baseline is large (e.g. a long-uptime CI
        # runner/host: `(t + 300.0) - t` is not always exactly 300.0 at
        # ~1e6+ magnitudes -- observed for real in CI, not just theoretical:
        # a value as small as start_m=4194164.11 makes the elapsed diff
        # 299.99999999953434, one ULP-scale rounding error short of the
        # threshold, silently skipping/delaying a snapshot by a whole
        # interval. A 1e-6s tolerance (same convention as
        # snapshot_delta.py's window-boundary epsilon) absorbs that without
        # meaningfully changing the write cadence.
        if (
            self._last_stats_snapshot_monotonic is not None
            and now - self._last_stats_snapshot_monotonic < self.config.stats_snapshot_interval_seconds - 1e-6
        ):
            return False
        return self.write_stats_snapshot(now_monotonic=now) is not None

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

    def current_feed_head(self) -> Optional[int]:
        """Thread-safe read of the freshest known feed head (or log clock).
        In CPython, reading an int/None reference attribute is atomic."""
        return self._current_feed_head()

    def on_new_head(
        self,
        block_number: int,
        received_monotonic_ns: int,
        header_timestamp: Optional[int] = None,
    ) -> None:
        if header_timestamp is not None and self._slipstream_factories:
            self._onchain_block_timestamps[block_number] = int(header_timestamp)
            if len(self._onchain_block_timestamps) > 40000:
                cutoff = sorted(self._onchain_block_timestamps.keys())[-20000]
                self._onchain_block_timestamps = {
                    b: ts for b, ts in self._onchain_block_timestamps.items() if b >= cutoff
                }
        wall_utc = self._wall_utc_from_monotonic_ns(received_monotonic_ns)
        if self.block_time_table.record(block_number, wall_utc, source="block_clock"):
            self.block_time_table_source_counts["block_clock"] += 1
        _prev_head = self.feed_head
        if self.feed_head is None or block_number > self.feed_head:
            self.feed_head = block_number
        if self._slipstream_pending_pools:
            for _pk in list(self._slipstream_pending_pools):
                self._slipstream_flush_pending(_pk)
        if self._local2_mode:
            if self._local2_microbatch_pending and (_prev_head is None or block_number > _prev_head):
                self.flush_pending(before_block=block_number)
            try:
                self._pump_eager_bootstrap_queue()
            except Exception:
                logger.exception("Error feeding the eager bootstrap queue")
                self.stats.bootstrap_pump_exceptions += 1
        # R18-C1 (H1): a fresh block-time anchor may be exactly what a
        # LOCKED (pending_anchor) watch was waiting on to finally judge its
        # already-fixed closing_block -- retry those BEFORE the (log-clock
        # based) horizon sweep, so a watch that just became judgeable is
        # resolved on its merits rather than timed out in the same tick.
        self._retry_pending_anchor_watches()
        self._sweep_still_open()
        if self._quote_queue is not None:
            self.pump_quote_results()
        self.pump_bootstrap_results()
        self.pump_side_http_results()  # R20-LOOPSTALL
        self.ru_meter.maybe_flush()
        self._maybe_refresh_market_refs()
        self._maybe_check_eth_price_warmup_timeout()
        self._maybe_write_stats_snapshot()

    def _note_block(self, block_number: int, received_monotonic_ns: Optional[int] = None) -> None:
        wall_utc = self._wall_utc_from_monotonic_ns(received_monotonic_ns)
        if self.block_time_table.record(block_number, wall_utc, source="logs"):
            self.block_time_table_source_counts["logs"] += 1
        if self.log_clock is None or block_number > self.log_clock:
            self.log_clock = block_number
        self._retry_pending_anchor_watches()

    def _maybe_refresh_market_refs(self, now_monotonic: Optional[float] = None) -> None:
        """
        R18-C4 (M1): refreshes config.base_fee_wei/eth_price_usd every
        market_refs_refresh_interval_seconds (default 60s) instead of
        leaving them fixed at whatever --base-fee-gwei/--eth-price-usd was
        passed at process start for the ENTIRE run -- the audit's own
        complaint (M1: "gas、base fee、ETH 价格整轮不变"). Disabled (a no-op)
        when the interval is <= 0.

        eth_price_usd: read for FREE from the freshest already-live
        WETH/stable-pool PoolState this pipeline is already updating via the
        `logs` subscription it already pays for -- zero extra RPC. Picks the
        pool with the most recently observed update (updated_wall_utc) among
        every WETH<->USDG/USDC pool on the watchlist, so a stale/never-
        updated pool never silently wins.

        base_fee_wei: one real eth_call-free eth_gasPrice call (counted in
        the RU meter under its own method name). A failure leaves the prior
        value in place (never fabricates a number) and is counted in
        market_refs_refresh_failed.
        """
        if self.config.market_refs_refresh_interval_seconds <= 0:
            return
        now = time.monotonic() if now_monotonic is None else now_monotonic
        interval = (
            self._market_refs_next_interval_s
            if self._market_refs_next_interval_s is not None
            else self.config.market_refs_refresh_interval_seconds
        )
        if (
            self._last_market_refs_refresh_monotonic is not None
            and now - self._last_market_refs_refresh_monotonic < interval
        ):
            return
        self._last_market_refs_refresh_monotonic = now

        best_pool, best_ts = None, -1.0
        for pool_key in self._weth_stable_pools:
            state = self.store.states.get(pool_key)
            if state is not None and state.price > 0 and state.updated_wall_utc > best_ts:
                best_pool, best_ts = pool_key, state.updated_wall_utc
        if best_pool is not None:
            state = self.store.states[best_pool]
            eth_price = eth_price_usd_from_pool_state(state)
            if eth_price is not None and eth_price > 0:
                self.config.eth_price_usd = eth_price
                self.last_market_refs["eth_price_usd"] = eth_price
                self.last_market_refs["eth_price_source_pool"] = best_pool

        if self._side_jobs is not None:
            # R20-LOOPSTALL: the eth_gasPrice call runs off-loop; the result
            # (base_fee_wei/last_market_refs/stats/RU) is applied on THIS
            # thread by pump_side_http_results(). A refresh already in flight
            # is never doubled up.
            if not self._gas_job_in_flight:
                self._gas_job_in_flight = True
                self._side_jobs.put(("GAS_PRICE", 0, "eth_gasPrice", []))
            return
        try:
            guard_rpc_method("eth_gasPrice")
            res = call_with_priority(self.client, "eth_gasPrice", [], PRIORITY_SIDE)  # R20-RPS
            if not is_local_rate_limited(res):
                self._record_ru("eth_gasPrice")
            self._apply_gas_price_response(res, now=now)
        except Exception:  # a failed refresh must never crash the pipeline
            self._on_market_refs_refresh_failed(now)
        self.last_market_refs["refreshed_at_utc"] = time.time()

    def _on_market_refs_refresh_success(self) -> None:
        self._market_refs_next_interval_s = None
        self._market_refs_backoff_s = 2.0

    def _on_market_refs_refresh_failed(self, now: Optional[float] = None) -> None:
        self.stats.market_refs_refresh_failed += 1
        if now is not None:
            self._last_market_refs_refresh_monotonic = now
        elif self._last_market_refs_refresh_monotonic is None:
            self._last_market_refs_refresh_monotonic = time.monotonic()
        if self.config.quote_mode == "local2" or self.config.local_prescreen in ("audit", "on"):
            backoff = getattr(self, "_market_refs_backoff_s", 2.0)
            self._market_refs_next_interval_s = backoff
            self._market_refs_backoff_s = min(float(self.config.market_refs_refresh_interval_seconds), backoff * 2.0)
        else:
            self._market_refs_next_interval_s = None

    def _apply_gas_price_response(self, res: Dict[str, Any], now: Optional[float] = None) -> None:
        raw_result = res.get("result") if res.get("ok") else None
        if raw_result is not None and raw_result != "":
            try:
                base_fee_wei = int(raw_result, 16) if isinstance(raw_result, str) else int(raw_result)
            except (ValueError, TypeError):
                self._on_market_refs_refresh_failed(now)
                return
            if base_fee_wei <= 0:
                self.stats.market_refs_nonpositive_gas_price += 1
                self._on_market_refs_refresh_failed(now)
                return
            self.config.base_fee_wei = base_fee_wei
            self.last_market_refs["base_fee_wei"] = base_fee_wei
            self.last_market_refs["base_fee_source"] = "eth_gasPrice"
            self.stats.market_refs_refreshed += 1
            self._on_market_refs_refresh_success()
        else:
            self._on_market_refs_refresh_failed(now)

    def _maybe_check_eth_price_warmup_timeout(self, now_monotonic: Optional[float] = None) -> None:
        """R19-RU (Q1 review of PR #65): a session whose watchlist has no
        WETH/USDG or WETH/USDC pricing-reference pool (and no --eth-price-usd
        override) can NEVER set eth_price_usd -- runner.py now refuses to
        even start in that case (see its own startup check), but this is a
        second, cheap safety net for every OTHER way eth_price_usd could stay
        None past startup (e.g. the reference pool exists but has produced no
        log yet, or --eth-price-usd was never passed and refresh keeps
        missing). Checked on every handle_log/on_new_head tick (same
        cadence as _maybe_refresh_market_refs); logs ONCE (stats.eth_price_never_set
        is sticky) rather than spamming on every subsequent tick. Never
        fabricates a price -- purely a visibility flag, consumed by
        run_summary.json (stats_summary() -> asdict(self.stats))."""
        if self.stats.eth_price_never_set:
            return
        timeout = self.config.eth_price_warmup_timeout_seconds
        if timeout is None or timeout <= 0:
            return
        if self.config.eth_price_usd is not None:
            return
        now = time.monotonic() if now_monotonic is None else now_monotonic
        if now - self._start_monotonic < timeout:
            return
        self.stats.eth_price_never_set = True
        logger.error(
            "R19-RU: eth_price_usd has not been established %.0fs after startup "
            "(--eth-price-warmup-timeout-seconds=%.0fs) -- every net-profit/tax-USD "
            "calculation this session makes will silently fail (MISSING_ETH_PRICE) until "
            "it is. Check --eth-price-usd, or whether the watchlist's WETH/USDG or "
            "WETH/USDC pricing-reference pool(s) have produced a log yet.",
            now - self._start_monotonic, timeout,
        )

    # ---- closing-watch registration + resolution ----

    def _register_closing_watch(
        self, order_key: Tuple, order: ShadowOrder,
        governor_order_id: Optional[str] = None, governor_reserved: bool = False,
    ) -> None:
        self.closing_watches[order_key] = ClosingWatch(
            order_key=order_key, pool_cheap=order.pool_cheap, pool_expensive=order.pool_expensive,
            hurdle_bps=order.hurdle_bps, target_block=order.target_block,
            detected_at_utc=order.detected_at_utc, quote_completed_at_utc=order.quote_completed_at_utc,
            planned_submit_at_utc=order.planned_submit_at_utc,
            submit_latency_ms_assumed=order.submit_latency_ms_assumed,
            est_net_profit_usd=order.est_net_profit_usd, run_id=order.run_id, run_mode=order.run_mode,
            # R19-GOV
            governor_order_id=governor_order_id, governor_reserved=governor_reserved,
            gas_estimate_units=order.gas_estimate_units, gas_price_wei=order.gas_price_wei,
            gas_cost_usd=order.gas_cost_usd,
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
            res = call_with_priority(self.client, "eth_getTransactionByHash", [tx_hash], PRIORITY_SIDE)  # R20-RPS
            if not is_local_rate_limited(res):
                self._record_ru("eth_getTransactionByHash")
            return self._parse_tx_sender_response(res)
        except Exception as e:  # never let a best-effort lookup crash the pipeline
            self.stats.closing_tx_sender_lookups_failed += 1
            return None, f"LOOKUP_EXCEPTION: {type(e).__name__}", None

    def _parse_tx_sender_response(self, res: Dict[str, Any]) -> Tuple[Optional[str], str, Optional[str]]:
        """R20-LOOPSTALL: the response-handling half of _lookup_tx_sender
        (unchanged logic), shared with the off-loop path. Caller's thread only."""
        if res.get("ok") and res.get("result"):
            result = res["result"]
            frm = result.get("from")
            tx_type = result.get("type")
            if frm:
                self.stats.closing_tx_sender_lookups_ok += 1
                return frm, "OK", tx_type
        self.stats.closing_tx_sender_lookups_failed += 1
        return None, f"LOOKUP_FAILED: {res.get('error')}", None

    def _finalize_closing(
        self, watch: ClosingWatch, verdict: str, reason: str,
        closing_block: Optional[int] = None, closing_tx_hash: Optional[str] = None,
        closing_tx_index: Optional[int] = None, closing_log_index: Optional[int] = None,
        estimated_submit_block: Optional[int] = None, reason_code: Optional[str] = None,
    ) -> None:
        tx_from, tx_from_status, tx_type = (None, "N/A", None)
        defer_tx_sender = False
        if closing_tx_hash:
            if self._side_jobs is not None and self.config.fetch_closing_tx_sender:
                # R20-LOOPSTALL: lookup runs off-loop; this record's write is
                # deferred until the result is pumped (see _submit_tx_sender_lookup).
                # Everything else below (stats, governor, watch removal) is unchanged.
                defer_tx_sender = True
                tx_from_status = "PENDING"
            else:
                tx_from, tx_from_status, tx_type = self._lookup_tx_sender(closing_tx_hash)

        # R18-C5: the closing block's own re-judgeable arrival time(s) --
        # looked up (never re-derived) from BlockLocalTimeTable's per-source
        # tables, DISTINCT from closing_local_received_utc below (which is
        # merely "when this process got around to calling _finalize_closing",
        # a value that can lag arbitrarily far under backlog and is NOT a
        # substitute for the block's actual observed arrival time).
        closing_block_arrival_logs_utc = (
            self.block_time_table.source_arrival(closing_block, "logs") if closing_block is not None else None
        )
        closing_block_arrival_feed_utc = (
            self.block_time_table.source_arrival(closing_block, "block_clock") if closing_block is not None else None
        )
        record = {
            "schema_version": "r18-shadow-closing-verdict/1.3",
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
            # R18-C5
            "closing_block_arrival_logs_utc": closing_block_arrival_logs_utc,
            "closing_block_arrival_feed_utc": closing_block_arrival_feed_utc,
            "estimated_submit_block": estimated_submit_block,
            "verdict": verdict, "reason": reason,
            # R18-C1 (H1/H4): stable STILL_OPEN bucket for verdict=="STILL_OPEN"
            # (None for a resolved WIN/LOSE/TIE) -- exactly one of
            # NO_CLOSE_WITHIN_HORIZON / PENDING_ANCHOR_AT_SHUTDOWN /
            # PAIR_NOT_WATCHED, so a daily report can sum these without
            # parsing the free-text `reason` string.
            "reason_code": reason_code,
        }
        if defer_tx_sender:
            self._submit_tx_sender_lookup(record, closing_tx_hash)
        else:
            self._write_closing_record(record)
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
        if self.governor is not None and watch.governor_reserved and watch.governor_order_id:
            self._record_governor_simulated_outcome(watch, verdict)
        del self.closing_watches[watch.order_key]

    def _write_closing_record(self, record: Dict[str, Any]) -> None:
        if self._closing_fh is not None:
            line = json.dumps(record, sort_keys=True) + "\n"
            self._closing_fh.write(line)
            self._closing_fh.flush()
            os.fsync(self._closing_fh.fileno())

    # ---- R20-LOOPSTALL: off-loop side HTTP (tx-sender lookup, eth_gasPrice) ----

    def _side_http_worker_loop(self) -> None:
        """Background thread: runs ONE JSON-RPC call per job and hands the raw
        outcome back via self._side_results. Touches ONLY self.client (a
        stateless-per-call client, see provider.py) and guard_rpc_method --
        never self.stats/self.config/self.ru_meter/closing state; all of that
        happens in pump_side_http_results() on the caller's thread."""
        while True:
            job = self._side_jobs.get()
            if job is _SIDE_HTTP_SHUTDOWN:
                return
            kind, job_id, method, params = job
            try:
                guard_rpc_method(method)
                res = call_with_priority(self.client, method, params, PRIORITY_SIDE)  # R20-RPS
                self._side_results.put((kind, job_id, res, None))
            except Exception as e:  # never crash silently / take the process down
                self._side_results.put((kind, job_id, None, e))

    def _submit_tx_sender_lookup(self, record: Dict[str, Any], tx_hash: str) -> None:
        self._side_seq += 1
        job_id = self._side_seq
        self._pending_tx_sender[job_id] = record
        self._side_jobs.put(("TX_SENDER", job_id, "eth_getTransactionByHash", [tx_hash]))

    def pump_side_http_results(self) -> int:
        """Drains every finished side-HTTP result NON-BLOCKINGLY and applies it
        (stats, RU accounting, base_fee, closing-record write) on the CALLER's
        thread. Returns the number of results applied. No-op when
        async_side_http is off."""
        if self._side_results is None:
            return 0
        applied = 0
        while True:
            try:
                kind, job_id, res, exc = self._side_results.get_nowait()
            except queue.Empty:
                break
            applied += 1
            if kind == "TX_SENDER":
                self._apply_tx_sender_result(job_id, res, exc)
            else:
                self._apply_gas_price_result(res, exc)
        return applied

    def _apply_tx_sender_result(self, job_id: int, res: Optional[Dict[str, Any]], exc: Optional[BaseException]) -> None:
        record = self._pending_tx_sender.pop(job_id, None)
        if record is None:
            return  # already written as LOOKUP_INCOMPLETE_AT_SHUTDOWN -- never write a record twice
        try:
            if exc is not None:
                raise exc  # guard/call failure: no RU recorded, same as the synchronous path
            if not is_local_rate_limited(res):  # R20-RPS: a locally dropped request was never sent
                self._record_ru("eth_getTransactionByHash")
            tx_from, status, tx_type = self._parse_tx_sender_response(res)
        except Exception as e:
            self.stats.closing_tx_sender_lookups_failed += 1
            tx_from, status, tx_type = None, f"LOOKUP_EXCEPTION: {type(e).__name__}", None
        record["closing_tx_from"] = tx_from
        record["closing_tx_from_status"] = status
        record["closing_tx_type"] = tx_type
        self._write_closing_record(record)

    def _apply_gas_price_result(self, res: Optional[Dict[str, Any]], exc: Optional[BaseException]) -> None:
        if not self._gas_job_in_flight:
            return  # already abandoned at shutdown
        self._gas_job_in_flight = False
        try:
            if exc is not None:
                raise exc
            if not is_local_rate_limited(res):  # R20-RPS: a locally dropped request was never sent
                self._record_ru("eth_gasPrice")
            self._apply_gas_price_response(res)
        except Exception:  # a failed refresh must never crash the pipeline
            self._on_market_refs_refresh_failed()
        self.last_market_refs["refreshed_at_utc"] = time.time()

    def drain_side_http(self, timeout: Optional[float] = None) -> None:
        """Shutdown: waits (bounded by `timeout`, default
        config.side_http_drain_timeout_seconds) for in-flight side lookups,
        applying results as they arrive; anything still outstanding afterwards
        is written/flagged by flush_incomplete_side_http(). No-op when off."""
        if self._side_jobs is None:
            return
        if timeout is None:
            timeout = self.config.side_http_drain_timeout_seconds
        deadline = time.monotonic() + max(0.0, timeout)
        while True:
            self.pump_side_http_results()
            if not self._pending_tx_sender and not self._gas_job_in_flight:
                return
            if time.monotonic() >= deadline:
                break
            time.sleep(0.01)
        self.flush_incomplete_side_http()

    def flush_incomplete_side_http(self) -> None:
        """Writes every still-pending closing record with
        closing_tx_from_status="LOOKUP_INCOMPLETE_AT_SHUTDOWN" (exactly once;
        a late result for it is then ignored) and abandons an in-flight gas
        refresh. Also the last resort for the shutdown watchdog. Safe to call
        repeatedly."""
        if self._side_jobs is None:
            return
        self.pump_side_http_results()
        for job_id in list(self._pending_tx_sender.keys()):
            # R20-LOOPSTALL: pop(.., None) -- the shutdown watchdog thread and the
            # main thread's drain can race; a job popped by the other side is skipped
            # (never KeyError, which would abort this flush and lose the remaining records).
            record = self._pending_tx_sender.pop(job_id, None)
            if record is None:
                continue
            record["closing_tx_from_status"] = "LOOKUP_INCOMPLETE_AT_SHUTDOWN"
            self.stats.closing_tx_sender_incomplete_at_shutdown += 1
            self._write_closing_record(record)
        if self._gas_job_in_flight:
            self._gas_job_in_flight = False
            self.stats.side_http_gasprice_incomplete_at_shutdown += 1

    def _stop_side_http_workers(self) -> None:
        if self._side_jobs is None:
            return
        for _ in self._side_workers:
            self._side_jobs.put(_SIDE_HTTP_SHUTDOWN)
        self._side_workers = []

    def _record_governor_simulated_outcome(self, watch: ClosingWatch, verdict: str) -> None:
        """R19-GOV: shadow mode never executes anything, so there is no real
        on-chain outcome to feed the wired Governor's record_outcome() with --
        this derives a SIMULATED one from the same closing verdict
        (WIN/LOSE/TIE/STILL_OPEN) _finalize_closing already judged, purely so
        a shadow run produces a realistic "what the governor would have done
        this session" trace (would-stop events, daily gas/loss used -- see
        runner.py's end-of-run summary print). This never signs or
        broadcasts anything; it only calls the same Governor.record_outcome()
        a real live runner would call with real numbers, on the SAME
        Governor instance already wired into this pipeline (there is no
        separate "shadow Governor" object -- everything this pipeline does
        with a Governor is inherently simulated in shadow/replay run_mode).

        WIN: result="success", realized_pnl_usd=the order's own estimated
            net profit (the best number shadow mode has -- there was no real
            fill), gas_spent_wei=the order's full estimated gas (a WIN means
            it would have gone through).
        LOSE (a real closing event happened first -- this order's tx would
            never have landed): result="not_included", a conservative
            failed-attempt cost is charged (see
            GOVERNOR_FAILED_ATTEMPT_GAS_FRACTION).
        TIE (same-block ordering is undecidable from logs): the audit's
            explicit conservative choice -- counted as a failure, same as
            LOSE, never as a win. result="revert" (distinct from LOSE's
            "not_included" in the governor's own audit trail, same cost
            accounting).
        STILL_OPEN (any reason_code -- NO_CLOSE_WITHIN_HORIZON, DATA_GAP,
            PENDING_ANCHOR_AT_SHUTDOWN, PAIR_NOT_WATCHED): Q1 review of PR
            #64 -- record_outcome(result="expired_unknown") is called
            immediately rather than leaving the reservation outstanding
            forever. Leaving it outstanding was a genuine reservation leak
            (confirmed by a 20-order repro that falsely rejected orders from
            #4 onward on phantom reservations, with zero real gas ever
            recorded) -- daily_gas_wei_reserved is NOT reset by a day
            rollover (see tools/live/governor.py's module docstring), so an
            unresolved STILL_OPEN watch would otherwise inflate it
            indefinitely, well past this session. "expired_unknown" releases
            the reservation and charges the FULL originally-reserved gas
            estimate (the worst case) to daily_gas_wei_used, with no pnl
            change and no effect on consecutive_failures -- an outcome that
            will genuinely never be known is neither a measured win nor a
            measured failure. This same path also covers a watch finalized
            STILL_OPEN at pipeline shutdown (finalize_all_remaining routes
            through this same _finalize_closing call), so no reservation is
            ever silently abandoned when a run ends with orders still open.
        """
        if verdict == "WIN":
            self.governor.record_outcome(
                order_id=watch.governor_order_id, result="success",
                realized_pnl_usd=watch.est_net_profit_usd,
                gas_spent_wei=watch.gas_estimate_units * watch.gas_price_wei,
            )
            self.stats.governor_sim_outcomes_recorded += 1
            self.stats.governor_sim_wins += 1
        elif verdict in ("LOSE", "TIE"):
            failed_gas_wei = int(watch.gas_estimate_units * watch.gas_price_wei * GOVERNOR_FAILED_ATTEMPT_GAS_FRACTION)
            failed_cost_usd = watch.gas_cost_usd * GOVERNOR_FAILED_ATTEMPT_GAS_FRACTION
            self.governor.record_outcome(
                order_id=watch.governor_order_id,
                result="not_included" if verdict == "LOSE" else "revert",
                realized_pnl_usd=-failed_cost_usd,
                gas_spent_wei=failed_gas_wei,
            )
            self.stats.governor_sim_outcomes_recorded += 1
            self.stats.governor_sim_losses += 1
        else:
            # STILL_OPEN (any reason_code) -- see docstring above.
            self.governor.record_outcome(
                order_id=watch.governor_order_id, result="expired_unknown",
                realized_pnl_usd=0.0, gas_spent_wei=0,  # ignored by Governor for expired_unknown
            )
            self.stats.governor_sim_outcomes_recorded += 1
            self.stats.governor_expired_unknown += 1
        # STILL_OPEN: intentionally no-op -- see docstring above.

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
                watch.locked_closing_tx_index = closing_state.tx_index
                watch.locked_at_utc = time.time()
                verdict, reason, est_block = self._judge_closing_verdict(watch, closing_block)
                if verdict == "STILL_OPEN":
                    watch.pending_anchor = True  # locked; wait for an anchor, never recompute closing_block again
                    continue
                self._finalize_closing(
                    watch, verdict, reason, closing_block=closing_block,
                    closing_tx_hash=closing_state.tx_hash, closing_tx_index=closing_state.tx_index,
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
                closing_tx_hash=watch.locked_closing_tx_hash, closing_tx_index=watch.locked_closing_tx_index,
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

    def _try_apply_liquidity_event(self, log: Dict[str, Any], replay: bool = False, received_monotonic_ns: Optional[int] = None) -> bool:
        """R16-LOCALQUOTE / R20-LPAUDIT: Mint/Burn(V3)/ModifyLiquidity(V4) logs
        carry no price information (amm_state.classify_log_venue doesn't
        recognize their topic0 at all), so in "rpc" mode (no local_state_store)
        they are simply uncounted, exactly as before. Returns True if this log
        WAS one of these event kinds (whether or not its pool had a
        bootstrapped window yet), so the caller skips the price path for it.

        R20-LPAUDIT: keys are canonical (0x-prefixed lowercase; V4 = pool_id);
        while an audit-mode background bootstrap of the pool is in flight the
        log is buffered and replayed when the window lands; block/logIndex
        gating and active-liquidity patching live in
        LocalStateStore._apply_liquidity_delta (see its docstring)."""
        if self.local_state_store is None:
            return False
        dec = LocalStateStore.decode_v3_mint_or_burn_log(log)
        dec4 = None if dec is not None else LocalStateStore.decode_v4_modify_liquidity_log(log)
        if dec is None and dec4 is None:
            return False
        pool = canonical_pool_key(dec["pool"] if dec is not None else dec4["pool_id"])
        ps = self.prescreen_stats
        if not replay:
            ps.liquidity_logs_received += 1
            if pool in self._bootstrap_in_flight:
                if (len(self._bootstrap_pending_logs.get(pool, ())) < 2000
                        and self._bootstrap_pending_log_total < 50000):
                    self._bootstrap_pending_logs.setdefault(pool, []).append(log)
                    self._bootstrap_pending_log_total += 1
                    ps.liquidity_logs_buffered += 1
                else:
                    ps.liquidity_logs_buffer_overflow += 1
                return True
        log_block = _hex_to_int(log.get("blockNumber"))
        log_index = _hex_to_int(log.get("logIndex"))
        state = self.store.states.get(pool)
        if dec is not None:
            fn = self.local_state_store.apply_v3_mint if dec["kind"] == "v3_mint" else self.local_state_store.apply_v3_burn
            applied = fn(pool, dec["tick_lower"], dec["tick_upper"], dec["amount"],
                         block_number=log_block, state=state, log_index=log_index)
        else:
            applied = self.local_state_store.apply_v4_modify_liquidity(
                pool, dec4["tick_lower"], dec4["tick_upper"], dec4["liquidity_delta"],
                block_number=log_block, state=state, log_index=log_index,
            )
        if applied:
            self.stats.mint_burn_modify_liquidity_logs_applied += 1
            ps.liquidity_logs_applied += 1
            if self.late_log_tracker.enabled and not log.get("removed", False) and log.get("blockNumber") is not None:
                from tools.shadow.late_log import extract_log_pool_key
                _log_pk = extract_log_pool_key(log)
                _log_blk = _hex_to_int(log.get("blockNumber")) or 0
                _log_idx = _hex_to_int(log.get("logIndex"))
                self.late_log_tracker.on_log(
                    _log_pk, _log_blk, _log_idx if _log_idx is not None else -1, received_mono_ns=received_monotonic_ns
                )
        return True

    def handle_log(self, log: Dict[str, Any], received_monotonic_ns: int) -> List[ShadowOrder]:
        self._last_log_activity_wall_utc = time.time()
        self.pump_bootstrap_results()  # R20-LPAUDIT (no-op unless audit mode)
        if self._try_apply_fee_adjustment_event(log):
            self._maybe_write_stats_snapshot()
            return []
        if self._try_apply_liquidity_event(log, received_monotonic_ns=received_monotonic_ns):
            self._maybe_write_stats_snapshot()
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
            self._maybe_write_stats_snapshot()
            return []

        # F3: feed tracker only after store deduplication, checking for removed and valid blockNumber
        if self.late_log_tracker.enabled and not log.get("removed", False) and log.get("blockNumber") is not None:
            from tools.shadow.late_log import extract_log_pool_key
            _log_pk = extract_log_pool_key(log)
            _log_blk = _hex_to_int(log.get("blockNumber")) or 0
            _log_idx = _hex_to_int(log.get("logIndex"))
            self.late_log_tracker.on_log(
                _log_pk, _log_blk, _log_idx if _log_idx is not None else -1, received_mono_ns=received_monotonic_ns
            )

        self.stats.logs_applied += 1
        # R20-HOOK-MODELS: F updates dynamically on Swap event's fee field
        if self._hook_models_enabled and self._hook_model_registry:
            meta = self.watchlist.get(updated.pool)
            if meta and meta.get("hook_model_instance"):
                model = meta["hook_model_instance"]
                from tools.shadow.v4_hook_models import Hook64e9Model
                if isinstance(model, Hook64e9Model):
                    data = log.get("data")
                    raw_data = (data[2:] if data.startswith("0x") else data) if isinstance(data, str) else ""
                    fee = None
                    if len(raw_data) >= 384:
                        amount0 = int.from_bytes(bytes.fromhex(raw_data[0:64]), "big", signed=True)
                        amount1 = int.from_bytes(bytes.fromhex(raw_data[64:128]), "big", signed=True)
                        if amount0 < 0:
                            fee = updated.v4_swap_fee_zfo
                        elif amount0 > 0 and amount1 < 0:
                            fee = updated.v4_swap_fee_ofz
                        if fee is None:
                            fee_val = int(raw_data[320:384], 16)
                            if 0 <= fee_val < 1_000_000:
                                fee = fee_val
                    elif updated.v4_swap_fee_zfo is not None or updated.v4_swap_fee_ofz is not None:
                        fee = updated.v4_swap_fee_zfo if updated.v4_swap_fee_zfo is not None else updated.v4_swap_fee_ofz

                    if fee is not None:
                        model.update_fee(updated.pool, fee)
        if self._audit_mode or self._on_mode or self._local2_mode:
            self._note_swap_position(updated.pool, updated.block_number, updated.log_index)  # R20-LQ2
        if self.stats.first_block is None or updated.block_number < self.stats.first_block:
            self.stats.first_block = updated.block_number
        if self.stats.last_block is None or updated.block_number > self.stats.last_block:
            self.stats.last_block = updated.block_number
        self._note_block(updated.block_number, received_monotonic_ns)
        if self._slipstream_factories and updated.venue == "v3":
            meta = self._get_watchlist_meta(updated.pool)
            if self._is_slipstream_pool(meta):
                pk = canonical_pool_key(updated.pool)
                tracker = self._slipstream_trackers.get(pk)
                if tracker is not None:
                    if tracker.max_seen_block is None or updated.block_number > tracker.max_seen_block:
                        tracker.max_seen_block = updated.block_number
                    b_ts = self._get_block_timestamp(updated.block_number)
                    if updated.tick is None:
                        tracker.pending.clear()
                        self._slipstream_pending_pools.discard(pk)
                        tracker.mark_gap()
                        self._record_slipstream_untrusted_reason("SLIPSTREAM_NO_TIMESTAMP")
                    elif b_ts is not None and not tracker.pending:
                        tracker.on_swap(b_ts, updated.tick, block_number=updated.block_number)
                    else:
                        # fix2 M1: timestamp of this block not known yet (log beat its feed frame) or an
                        # earlier swap is still queued (keep order): wait a bounded time, do not wipe.
                        tracker.defer_swap(updated.block_number, updated.tick, self._slipstream_clock())
                        self._slipstream_pending_pools.add(pk)
                        self._slipstream_flush_pending(pk)
                else:
                    # fix3 N2 / fix4 N5-r4: buffer swap logs before the first window / tracker is installed
                    blk = updated.block_number
                    if blk is not None:
                        cur_max = self._slipstream_preinstall_max_seen_block.get(pk)
                        if cur_max is None or blk > cur_max:
                            self._slipstream_preinstall_max_seen_block[pk] = blk
                    buf = self._slipstream_preinstall_swaps.setdefault(pk, [])
                    if len(buf) < 256:
                        buf.append((updated.block_number, updated.tick))
                    else:
                        if pk not in self._slipstream_preinstall_overflow_pools:
                            self._slipstream_preinstall_overflow_pools.add(pk)
                            self.slipstream_preinstall_buffer_overflow_count += 1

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
            order = self._try_signal(updated, other_state, log, received_monotonic_ns)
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
        self.pump_side_http_results()  # R20-LOOPSTALL
        self.ru_meter.maybe_flush()
        self._maybe_refresh_market_refs()
        self._maybe_check_eth_price_warmup_timeout()
        self._maybe_write_stats_snapshot()
        return orders

    # ---- R20-LQ2: same-block later-swap tracking (audit/on only; caller thread only) ----

    SWAP_POSITION_HISTORY = 16  # per pool: how many recent applied (block, logIndex) positions are kept

    def _note_swap_position(self, pool: str, block: Optional[int], log_index: Optional[int]) -> None:
        """R20-LPON-FIX2: never raises (error counted in prescreen_estimate_errors; the position is simply not recorded,
        later_same_block_swap then answers from what it has)."""
        try:
            self._note_swap_position_impl(pool, block, log_index)
        except Exception:  # noqa: BLE001
            self.prescreen_stats.prescreen_estimate_errors += 1

    def _note_swap_position_impl(self, pool: str, block: Optional[int], log_index: Optional[int]) -> None:
        """Record the (block, logIndex) of a Swap/Sync log that was APPLIED to `pool`'s state."""
        if block is None or log_index is None:
            return
        dq = self._swap_positions.get(pool)
        if dq is None:
            dq = self._swap_positions[pool] = deque(maxlen=self.SWAP_POSITION_HISTORY)
        dq.append((int(block), int(log_index)))

    def later_same_block_swap(self, pool: str, signal_block: Optional[int],
                              signal_log_index: Optional[int]) -> Optional[bool]:
        """True when `pool` was seen swapping in `signal_block` at a logIndex > the signal's own logIndex;
        False when it was not; None when it cannot be told (no signal position, or the bounded history
        no longer reaches back to `signal_block`)."""
        if signal_block is None or signal_log_index is None:
            return None
        dq = self._swap_positions.get(pool)
        if not dq:
            return False
        for blk, idx in dq:
            if blk == signal_block and idx > signal_log_index:
                return True
        if len(dq) == dq.maxlen and dq[0][0] > signal_block:
            return None  # history is full and starts after the signal block: older entries are gone
        return False

    def _ensure_local_window(self, pool_meta: Dict[str, Any], current_block: Optional[int]) -> None:
        """R20-LPAUDIT: in audit mode this only ENQUEUES a background bootstrap
        (_request_window_async); every other mode runs the original
        synchronous path below.

        R16-LOCALQUOTE: LAZY, on-demand bootstrap -- only called for a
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
        if self._bootstrap_queue is not None:
            self._request_window_async(pool_meta, current_block)
            return
        if self.local_state_store is None:
            return
        is_v3, is_v4 = bool(pool_meta.get("is_v3")), bool(pool_meta.get("is_v4"))
        if not is_v3 and not is_v4:
            return  # V2 has no tick window to bootstrap
        pool_key = pool_meta.get("pool", "")
        if not self.local_state_store.needs_refresh(pool_key, current_block):
            return
        calls_before = self.local_state_store.bootstrap_calls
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
                PriorityClient(self.client, PRIORITY_BOOTSTRAP), pool_key, V4_POOL_MANAGER_ADDRESS, tick_spacing, fee_pips,
                block_ref="latest", current_block=current_block,
            )
        else:
            # V3 rows in data/pool_registry.json never carry tickSpacing (see
            # tools/shadow/local_state.py's init_v3_window docstring) -- pass
            # None so it is fetched on-chain via the pool's own tickSpacing().
            slip_fac = pool_meta.get("factory", "").lower() if self._is_slipstream_pool(pool_meta) else None
            self.local_state_store.init_v3_window(
                PriorityClient(self.client, PRIORITY_BOOTSTRAP), pool_key, None, fee_pips, block_ref="latest", current_block=current_block,
                slipstream_factory=slip_fac,
            )
        # R20-LPAUDIT: account the ACTUAL request count (was a fixed 2*hw+4 = 20,
        # under-counting the N per-tick ticks() reads); the cu_budget PRE-check
        # above and the synchronous "latest" bootstrap are unchanged.
        actual_calls = self.local_state_store.bootstrap_calls - calls_before
        self.stats.cu_used += CU_WEIGHTS.get("eth_call", 26) * actual_calls
        self._record_ru("eth_call", n=actual_calls)

    # ---- R20-LPAUDIT: background window bootstrap / refresh (audit mode only) ----

    def _record_pool_signal_hit(self, key: str) -> None:
        """R20-LBATCH (caller thread): one signal touched this pool (called for every bootstrap
        request, whatever its outcome) -- feeds the hot-pool-first queue ordering."""
        now = float(self._audit_clock())
        with self._pool_hits_lock:
            dq = self._pool_hits.get(key)
            if dq is None:
                dq = self._pool_hits[key] = deque()
            dq.append(now)
            cut = now - HOT_POOL_WINDOW_SECONDS
            while dq and dq[0] < cut:
                dq.popleft()

    def _pool_hot_score(self, key: str) -> int:
        """R20-LBATCH: signals that touched `key` in the last 60 s (thread-safe; any thread)."""
        now = float(self._audit_clock())
        with self._pool_hits_lock:
            dq = self._pool_hits.get(key)
            if not dq:
                return 0
            cut = now - HOT_POOL_WINDOW_SECONDS
            while dq and dq[0] < cut:
                dq.popleft()
            return len(dq)

    def _request_window_async(self, pool_meta: Dict[str, Any], current_block: Optional[int], force: bool = False) -> str:
        """Caller thread. Enqueue a pinned-block bootstrap (no window yet / failed
        window) or an age-based refresh (window older than
        local_state_refresh_seconds) of ONE pool. Never blocks, never issues an
        RPC itself. Returns a short status string (tests/diagnostics)."""
        store = self.local_state_store
        if store is None or self._bootstrap_queue is None:
            return "disabled"
        ps = self.prescreen_stats
        is_v3, is_v4 = bool(pool_meta.get("is_v3")), bool(pool_meta.get("is_v4"))
        if not is_v3 and not is_v4:
            return "not_tick_pool"
        if is_v4 and v4_hooks_nonzero(pool_meta):
            return "hooked_v4"
        key = canonical_pool_key(pool_meta.get("pool", ""))
        if not key:
            return "no_key"
        # R20-LQ2: a listed non-standard V3 variant has no slot0(): never spend a bootstrap request on it.
        variants = self.config.unsupported_v3_variants
        if variants is not None and variants.match(pool_meta) is not None:
            ps.bootstrap_skipped_unsupported_v3_variant += 1
            return "unsupported_v3_variant"
        self._record_pool_signal_hit(key)  # R20-LBATCH
        if key in self._bootstrap_in_flight:
            return "in_flight"
        refresh_s = self.config.v3_onchain_fee_refresh_s if self._is_v3_onchain_fee_pool(pool_meta) else None
        if not force and not store.needs_refresh(key, current_block, refresh_interval_seconds=refresh_s):
            return "fresh"
        if pool_meta.get("fee") is None or (is_v4 and pool_meta.get("tickSpacing") is None):
            return "no_fee_or_tickspacing"
        if self._bootstrap_fail_until.get(key, 0.0) > time.monotonic():
            ps.bootstrap_skipped_cooldown += 1
            return "cooldown"
        cap = self.config.local_bootstrap_request_cap
        with self._bootstrap_lock:
            if self._local2_mode:
                cur_hr = utc_hour_key()
                if self._bootstrap_hour_key != cur_hr:
                    self._bootstrap_hour_key = cur_hr
                    self._bootstrap_issued_current_hour = 0
                issued = self._bootstrap_issued_current_hour
            else:
                issued = self._bootstrap_issued
        if cap is not None and issued >= cap:
            ps.bootstrap_skipped_cap += 1
            return "cap"
        if self._bootstrap_queue.qsize() >= max(0, int(self.config.local_bootstrap_queue_max)):
            ps.bootstrap_skipped_queue_full += 1
            return "queue_full"
        # R20-LBATCH (review MINOR-1): batch mode issues <= 3 requests per pool (legacy keeps its estimate).
        est_requests = 3 if self.config.local_bootstrap_mode == "batch" else (2 * self.config.local_state_half_width_words + 4)
        est_cu = CU_WEIGHTS.get("eth_call", 26) * est_requests
        if self.config.cu_budget is not None and not self._local2_mode:
            pending_est = sum(self._bootstrap_inflight_est_cu.values())
            if self.stats.cu_used + pending_est + est_cu > self.config.cu_budget:
                ps.bootstrap_skipped_cu_budget += 1
                return "cu_budget"
        head = self._current_feed_head()
        pinned = head if head else current_block
        if not isinstance(pinned, int) or pinned <= 0:
            ps.bootstrap_skipped_no_pinned_block += 1
            return "no_pinned_block"
        old = store.windows.get(key)
        if old is not None and old.applied_event_max_block >= pinned:
            # A Mint/Burn newer than the would-be snapshot block was already
            # applied to the old window; a snapshot at `pinned` would lose it.
            ps.bootstrap_skipped_no_pinned_block += 1
            return "head_behind_applied_events"
        self._bootstrap_in_flight.add(key)
        self._bootstrap_inflight_est_cu[key] = est_cu
        ps.bootstrap_jobs_queued += 1
        if old is not None and old.initialized:
            ps.bootstrap_refresh_queued += 1
        ps.bootstrap_inflight_max = max(ps.bootstrap_inflight_max, len(self._bootstrap_in_flight))
        self._bootstrap_queue.put((key, dict(pool_meta), pinned))
        return "queued"

    def _bootstrap_worker_loop(self) -> None:
        """Background worker. Touches ONLY self.client (through a counting,
        cap-enforcing proxy), a worker-local scratch LocalStateStore, and the
        thread-safe result queue -- NEVER self.local_state_store.windows /
        self.stats: the window object is handed back and the caller thread
        (pump_bootstrap_results) assigns it. Every request is pinned to
        hex(pinned_block)."""
        from tools.shadow.pool_watchlist import V4_POOL_MANAGER_ADDRESS
        while True:
            item = self._bootstrap_queue.get()
            if item is None:
                return
            key, meta, pinned_hint = item
            # The pinned block is chosen NOW (job taken off the queue), not at enqueue time:
            # a job that waited in the queue must not use a block that has aged out.
            head_now = self._current_feed_head()
            pinned = head_now if (isinstance(head_now, int) and head_now > 0) else pinned_hint
            proxy = _BootstrapClient(self.client, self, pinned=pinned)
            win = None
            err: Optional[str] = None
            scratch = None
            try:
                cap = self.config.local_bootstrap_request_cap
                with self._bootstrap_lock:
                    if self._local2_mode:
                        cur_hr = utc_hour_key()
                        if self._bootstrap_hour_key != cur_hr:
                            self._bootstrap_hour_key = cur_hr
                            self._bootstrap_issued_current_hour = 0
                        capped = cap is not None and self._bootstrap_issued_current_hour >= cap
                    else:
                        capped = cap is not None and self._bootstrap_issued >= cap
                if capped:  # dequeue-time cap check (the per-request check is in the proxy)
                    err = "REQUEST_CAP_REACHED"
                else:
                    scratch = LocalStateStore(
                        half_width_words=self.config.local_state_half_width_words,
                        bootstrap_mode=self.config.local_bootstrap_mode,
                        multicall_max_subcalls=self.config.local_bootstrap_multicall_max_subcalls,
                        read_v3_fee=True,  # R20-LQ2: fee() sub-call in V3 batch step 1 (audit/on workers only)
                    )
                    block_ref = hex(pinned)
                    fee_pips = int(meta.get("fee", 0))
                    if meta.get("is_v4"):
                        win = scratch.init_v4_window(
                            proxy, key, V4_POOL_MANAGER_ADDRESS, int(meta["tickSpacing"]), fee_pips,
                            block_ref=block_ref, current_block=pinned,
                        )
                    else:
                        if self.config.v3_onchain_fee_venues:
                            is_onchain_venue = self._is_v3_onchain_fee_pool(meta)
                            read_fee = True if is_onchain_venue else None
                            fee_required = is_onchain_venue
                        else:
                            read_fee = None
                            fee_required = False
                        slip_fac = meta.get("factory", "").lower() if self._is_slipstream_pool(meta) else None
                        win = scratch.init_v3_window(
                            proxy, key, None, fee_pips, block_ref=block_ref, current_block=pinned,
                            read_fee=read_fee, fee_required=fee_required,
                            slipstream_factory=slip_fac,
                        )
            except _BootstrapCapReached:
                err = "REQUEST_CAP_REACHED"
                win = None
            except _BootstrapPinExpired:
                err = "PIN_EXPIRED"
                win = None
            except Exception as e:  # noqa: BLE001 -- a worker must never die; requests already issued still count
                err = f"{type(e).__name__}:{e}"
                win = None
            try:
                # R20-LBATCH: 6th element = batched-request accounting of this job (scratch store)
                mc = None
                if scratch is not None:
                    mc = (scratch.multicall_subcalls, scratch.multicall_subcall_failures,
                          scratch.multicall_rpc_failures)
                self._bootstrap_results.put((key, win, proxy.calls, pinned, err, mc))
            except Exception:  # noqa: BLE001
                pass

    def pump_bootstrap_results(self) -> None:
        """Caller thread. Drain finished bootstrap jobs: account the REAL
        request count (even for failed/raised jobs), install the window (the
        only place local_state_store.windows is written in audit mode), set
        the failure cooldown, and replay the Mint/Burn logs buffered while the
        pool was in flight."""
        if self._bootstrap_results is None or self.local_state_store is None:
            return
        store = self.local_state_store
        ps = self.prescreen_stats
        while True:
            try:
                item = self._bootstrap_results.get_nowait()
            except queue.Empty:
                break
            key, win, calls, pinned, err = item[:5]
            mc = item[5] if len(item) > 5 else None  # R20-LBATCH (older 5-tuples still accepted)
            if mc:
                ps.multicall_subcalls += mc[0]
                ps.multicall_subcall_failures += mc[1]
                ps.multicall_rpc_failures += mc[2]
            self._bootstrap_job_calls.append(int(calls))
            self._bootstrap_in_flight.discard(key)
            self._bootstrap_inflight_est_cu.pop(key, None)
            if calls > 0:
                self.stats.cu_used += CU_WEIGHTS.get("eth_call", 26) * calls
                self._record_ru("eth_call", n=calls)
                ps.bootstrap_requests += calls
            old = store.windows.get(key)
            if win is not None and win.initialized:
                if key in self._eager_bootstrap_pools:
                    self._eager_completed_pools.add(key)
                    self.stats.eager_bootstrap_pools_completed = len(self._eager_completed_pools)
                jit = max(0.0, float(self.config.local_state_refresh_jitter))
                win.refresh_jitter = 1.0 + self._jitter_rng.uniform(-jit, jit) if jit > 0 else 1.0
                store.windows[key] = win
                ps.bootstrap_jobs_ok += 1
                self._bootstrap_fail_until.pop(key, None)
                if win.onchain_fee_attempted:  # R20-LQ2 (V3 batch bootstrap with fee() read)
                    if win.onchain_fee_pips is None:
                        ps.v3_fee_read_failures += 1  # registry fee stays in force
                    else:
                        ps.v3_fee_reads_ok += 1
                        if win.onchain_fee_pips != win.fee_pips:
                            ps.v3_fee_overrides += 1
                target_meta = self._get_watchlist_meta(key)
                if self._is_v3_onchain_fee_pool(target_meta):
                    win.onchain_fee_margin_pips = self.config.v3_onchain_fee_margin_pips
                    if win.onchain_fee_pips is not None:
                        win.fee_last_confirmed_monotonic_ns = time.monotonic_ns()
                        win.fee_source = "onchain_fee()"
                    latest_adj = self._latest_fee_adjustment.get(key)
                    if latest_adj is not None:
                        adj_fee, adj_evt_id, adj_time = latest_adj
                        if win.pinned_block is None or adj_evt_id[0] >= win.pinned_block:
                            win.onchain_fee_pips = adj_fee
                            win.fee_source = "fee_event"
                            win.fee_last_confirmed_monotonic_ns = adj_time
                            win.last_fee_event_id = adj_evt_id
                    if win.onchain_fee_pips is not None:
                        reg_fee = int(target_meta.get("fee", win.fee_pips) if target_meta else win.fee_pips)
                        if win.onchain_fee_pips != reg_fee:
                            self._v3_fee_mismatch_pools.add(key)
                if self._is_slipstream_pool(target_meta):
                    tracker = self._slipstream_trackers.get(key)
                    if tracker is None:
                        tracker = SlipstreamPoolTracker(
                            pool=key,
                            factory=str(target_meta.get("factory", "")).lower(),
                        )
                        self._slipstream_trackers[key] = tracker
                    if win.slipstream_cfg is not None:
                        tracker.cfg = win.slipstream_cfg
                        tracker.module = win.slipstream_module
                        tracker.tick_spacing_fee = getattr(win, "slipstream_tick_spacing_fee", 0)
                        tracker.default_cap = getattr(win, "slipstream_default_cap", 10000)
                        tracker.default_scale = getattr(win, "slipstream_default_scale", 10_000_000)
                        boot_ts = self._get_block_timestamp(win.pinned_block)
                        if boot_ts is not None and win.tick is not None and not tracker.timeline.pts:
                            tracker.set_anchor(boot_ts, win.tick, block_number=win.pinned_block)
                        elif boot_ts is not None and win.tick is not None:
                            # fix2 M5: a gap left an idle pool unusable -- re-seed from the fresh slot0 tick
                            tracker.reanchor_if_gap(boot_ts, win.tick, block_number=win.pinned_block)
                        if win.slipstream_module:
                            # fix2 M2: this job (re)verified the module parameters on-chain
                            self._slipstream_params_bad.discard(tracker.factory)
                        pre_swaps = self._slipstream_preinstall_swaps.pop(key, [])
                        if key in self._slipstream_preinstall_overflow_pools:
                            self._slipstream_preinstall_overflow_pools.discard(key)
                            max_b = self._slipstream_preinstall_max_seen_block.pop(key, None)
                            if max_b is not None:
                                if tracker.max_seen_block is None or max_b > tracker.max_seen_block:
                                    tracker.max_seen_block = max_b
                            if pre_swaps:
                                max_p = max(b for b, _ in pre_swaps)
                                if tracker.max_seen_block is None or max_p > tracker.max_seen_block:
                                    tracker.max_seen_block = max_p
                            tracker.pending.clear()
                            self._slipstream_pending_pools.discard(key)
                            tracker.mark_gap(reason="SLIPSTREAM_PREINSTALL_BUFFER_OVERFLOW")
                            self._record_slipstream_untrusted_reason("SLIPSTREAM_PREINSTALL_BUFFER_OVERFLOW")
                            pre_swaps = []
                        for blk, tk in pre_swaps:
                            if tracker.max_seen_block is None or blk > tracker.max_seen_block:
                                tracker.max_seen_block = blk
                            if win.pinned_block is not None and blk <= win.pinned_block:
                                continue
                            b_ts = self._get_block_timestamp(blk)
                            if tk is None:
                                tracker.pending.clear()
                                self._slipstream_pending_pools.discard(key)
                                tracker.mark_gap()
                                self._record_slipstream_untrusted_reason("SLIPSTREAM_NO_TIMESTAMP")
                            elif b_ts is not None and len(tracker.pending) == 0:
                                tracker.on_swap(b_ts, tk, block_number=blk)
                            else:
                                tracker.defer_swap(blk, tk, self._slipstream_clock())
                                self._slipstream_pending_pools.add(key)
                                self._slipstream_flush_pending(key)
                # Local quoting reads sqrtPriceX96/tick/liquidity from the pool STATE
                # (PoolStateStore), not from the window. A state no newer than the snapshot
                # block is OLDER than the snapshot, whose slot0 + liquidity all come from the
                # same pinned block: take them together so price/tick/liquidity stay
                # consistent, then replay the events after `pinned` (below). The state is
                # re-stamped (pinned, no logIndex = block minimum) so the next Swap log
                # passes PoolStateStore's (block, logIndex) guard and overwrites it.
                # PoolState.price (used by detect) is NOT touched: the next Swap log sets it.
                st = self.store.states.get(key)
                if st is not None and win.pinned_block and st.block_number <= win.pinned_block:
                    if win.sqrt_price_x96 is not None and win.tick is not None:
                        st.sqrt_price_x96 = win.sqrt_price_x96
                        st.tick = win.tick
                        if win.liquidity is not None:
                            st.liquidity = win.liquidity
                        st.block_number = win.pinned_block
                        st.log_index = None
                        ps.window_state_overrides += 1
                    elif win.liquidity is not None:
                        st.liquidity = win.liquidity
                        ps.window_liquidity_only_overrides += 1
            else:
                ps.bootstrap_jobs_failed += 1
                if win is not None and "SLIPSTREAM_PARAMS_MISMATCH" in (win.init_reason or ""):
                    store.slipstream_params_mismatch_count += 1
                    # fix2 M2: parameters unverifiable/mismatched -> the whole factory is untrusted, even
                    # for pools whose (older, previously good) window a failed refresh would keep
                    _fmeta = self._get_watchlist_meta(key)
                    _fac = str((_fmeta or {}).get("factory", "")).strip().lower()
                    if _fac and self._is_slipstream_pool(_fmeta):
                        self._slipstream_params_bad.add(_fac)
                if win is not None and "SLIPSTREAM_BASE_FEE_UNAVAILABLE" in (win.init_reason or ""):
                    store.slipstream_base_fee_read_failures += 1
                    if not self._slipstream_warned_base_fee:
                        self._slipstream_warned_base_fee = True
                        logger.warning(
                            "Slipstream base fee unavailable for pool %s (reason: %s)",
                            key, win.init_reason,
                        )
                if key in self._eager_bootstrap_pools and key in self.watchlist:
                    _n = self._eager_retries.get(key, 0)
                    if _n < 3 and self.watchlist[key] not in self._eager_retry:
                        self._eager_retries[key] = _n + 1
                        self._eager_retry.append(self.watchlist[key])
                        self._eager_retry_next_at = 0.0
                if err == "PIN_EXPIRED":
                    ps.bootstrap_jobs_pin_expired += 1
                elif err is not None:
                    ps.bootstrap_jobs_timeout_or_exception += 1
                # R20-LBATCH: 0-20% random jitter so a burst of failures does not retry in lockstep
                cd_jit = max(0.0, float(self.config.local_bootstrap_cooldown_jitter))
                self._bootstrap_fail_until[key] = time.monotonic() + float(
                    self.config.local_bootstrap_cooldown_seconds) * (1.0 + self._jitter_rng.uniform(0.0, cd_jit))
                # A failed REFRESH keeps the old good window; a failed first
                # bootstrap records the uninitialized window (its init_reason
                # shows up in the audit rows).
                if win is not None and (old is None or not old.initialized):
                    store.windows[key] = win
            pending = self._bootstrap_pending_logs.pop(key, [])
            self._bootstrap_pending_log_total -= len(pending)
            for plog in pending:
                ps.liquidity_logs_replayed += 1
                self._try_apply_liquidity_event(plog, replay=True)

        try:
            self._pump_eager_bootstrap_queue()
        except Exception:
            logger.exception("Error feeding the eager bootstrap queue")
            self.stats.bootstrap_pump_exceptions += 1
        try:
            if self._local2_mode and self._eager_bootstrap_pools and self.stats.eager_bootstrap_completed_at is None:
                completed = self.stats.eager_bootstrap_pools_completed
                total = self.stats.eager_bootstrap_pools_total
                queue_empty = self._bootstrap_queue is None or self._bootstrap_queue.empty()
                if completed >= total or (not self._eager_todo and not self._bootstrap_in_flight and queue_empty):
                    self.stats.eager_bootstrap_completed_at = time.time()
                    if self._eager_bootstrap_start_time is not None:
                        self.stats.eager_bootstrap_duration_s = round(
                            self.stats.eager_bootstrap_completed_at - self._eager_bootstrap_start_time, 3
                        )
        except Exception:
            logger.exception("Error in pump_bootstrap_results diagnostics")
            self.stats.bootstrap_pump_exceptions += 1

    def _pump_eager_bootstrap_queue(self) -> None:
        if not self._local2_mode or (not self._eager_todo and not self._eager_retry) or self._bootstrap_queue is None:
            return
        head = self._current_feed_head()
        if head is None:
            return
        batch_limit = max(1, int(self.config.local_bootstrap_queue_max) // 2)
        if self._eager_todo and self._bootstrap_queue.qsize() < batch_limit:
            self._eager_todo.sort(
                key=lambda m: (
                    self._pool_signal_counts.get(canonical_pool_key(m.get("pool", "")), 0),
                    self._pool_last_signal_time.get(canonical_pool_key(m.get("pool", "")), 0.0),
                ),
                reverse=True,
            )
            while self._eager_todo and self._bootstrap_queue.qsize() < batch_limit:
                pmeta = self._eager_todo.pop(0)
                self._request_window_async(pmeta, current_block=head)
        now = time.monotonic()
        if not (self._eager_retry and now >= self._eager_retry_next_at):
            return
        budget = len(self._eager_retry)
        while budget > 0 and self._eager_retry and self._bootstrap_queue.qsize() < batch_limit:
            budget -= 1
            pmeta = self._eager_retry.pop(0)
            if self._request_window_async(pmeta, current_block=head) == "cooldown":
                self._eager_retry.append(pmeta)
        due = [self._bootstrap_fail_until.get(canonical_pool_key(m.get("pool", "")), 0.0) for m in self._eager_retry]
        self._eager_retry_next_at = min(due) if due else 0.0      # nothing to look at before the earliest deadline

    def _stop_bootstrap_workers(self) -> None:
        if self._bootstrap_queue is not None:
            for _ in self._bootstrap_workers:
                self._bootstrap_queue.put(None)
        for t in self._bootstrap_workers:
            if t.is_alive():
                t.join(timeout=2.0)
        self._bootstrap_workers = []
        # account whatever finished in the meantime
        self.pump_bootstrap_results()

    def _try_signal(
        self, state_a: PoolState, state_b: PoolState, log: Dict[str, Any],
        received_monotonic_ns: Optional[int] = None,
    ) -> Optional[ShadowOrder]:
        meta_a = self.watchlist[state_a.pool]
        meta_b = self.watchlist[state_b.pool]

        # R18-C4 (M1): resolve BOTH pools' real fee BEFORE judge_pair --
        # never the pre-existing hardcoded-30bps-for-every-V2-pool behavior
        # (see FeeResolution's docstring). A pool whose fee cannot be
        # resolved at all (neither config/v2_fee_table.toml nor
        # pool_registry.json's own `fee` field has an answer) makes the
        # WHOLE pair unjudgeable -- a hurdle computed from a guessed fee
        # would be exactly the systematic-optimism bug this closes, so this
        # is skipped BEFORE judge_pair ever runs (never counted under
        # signals_detected).
        fee_res_a = fee_bps_for(meta_a, self.config.v2_fee_table)
        fee_res_b = fee_bps_for(meta_b, self.config.v2_fee_table)
        if not fee_res_a.ok or not fee_res_b.ok:
            self.stats.signals_skipped_fee_unresolved += 1
            return None

        fee_a_bps = fee_res_a.fee_bps
        fee_b_bps = fee_res_b.fee_bps
        if self.config.v3_onchain_fee_venues:
            for state, meta, is_a in ((state_a, meta_a, True), (state_b, meta_b, False)):
                if self._is_v3_onchain_fee_pool(meta):
                    key = canonical_pool_key(meta.get("pool") or meta.get("address"))
                    win = self.local_state_store.windows.get(key) if self.local_state_store else None
                    untrusted = False
                    is_stale = False
                    reason = None
                    if win is None or not win.initialized:
                        untrusted = True
                    elif win.onchain_fee_pips is None:
                        untrusted = True
                        reason = "V3_ONCHAIN_FEE_READ_FAILED"
                    elif self.config.v3_onchain_fee_max_age_s > 0:
                        now_ns = time.monotonic_ns()
                        last_conf = win.fee_last_confirmed_monotonic_ns
                        if last_conf is None or (now_ns - last_conf) > int(self.config.v3_onchain_fee_max_age_s * 1e9):
                            untrusted = True
                            is_stale = True
                            reason = "V3_ONCHAIN_FEE_STALE"

                    if untrusted:
                        self.stats.signals_skipped_onchain_fee_untrusted += 1
                        if reason and self._local2_mode:
                            self.stats.local2_untrusted_by_reason[reason] = (
                                self.stats.local2_untrusted_by_reason.get(reason, 0) + 1
                            )
                        blk_num = log.get("blockNumber")
                        b = int(blk_num, 16) if isinstance(blk_num, str) else (blk_num if isinstance(blk_num, int) else None)
                        self._request_window_async(meta, b, force=is_stale)
                        return None

                    if is_a:
                        fee_a_bps = win.onchain_fee_pips / 100.0
                    else:
                        fee_b_bps = win.onchain_fee_pips / 100.0
                    if self.config.v3_onchain_fee_margin_pips:
                        if is_a:
                            fee_a_bps += self.config.v3_onchain_fee_margin_pips / 100.0
                        else:
                            fee_b_bps += self.config.v3_onchain_fee_margin_pips / 100.0

        # R20-HOOK-MODELS: effective cost override for modeled V4 hook pools
        if self._hook_models_enabled and self._hook_model_registry:
            for state, meta, is_a in ((state_a, meta_a, True), (state_b, meta_b, False)):
                hook_model = meta.get("hook_model_instance")
                if hook_model is not None:
                    pid = meta.get("pool") or meta.get("id") or meta.get("pool_id")
                    if not hook_model.is_trusted(pid):
                        reason = hook_model.get_untrusted_reason(pid) or "HOOK_MODEL_UNTRUSTED"
                        self.stats.signals_skipped_hook_model_untrusted += 1
                        self.stats.hook_model_untrusted_reasons[reason] = (
                            self.stats.hook_model_untrusted_reasons.get(reason, 0) + 1
                        )
                        return None
                    eff_fee = hook_model.effective_fee_bps(pid, zero_for_one=True, pool_state=state)
                    if is_a:
                        fee_a_bps = eff_fee
                    else:
                        fee_b_bps = eff_fee
        if self._slipstream_factories:
            for state, meta, is_a in ((state_a, meta_a, True), (state_b, meta_b, False)):
                if self._is_slipstream_pool(meta):
                    key = canonical_pool_key(meta.get("pool") or meta.get("address"))
                    tracker = self._slipstream_trackers.get(key)
                    win = self.local_state_store.windows.get(key) if self.local_state_store else None
                    blk_num = log.get("blockNumber")
                    b = int(blk_num, 16) if isinstance(blk_num, str) else (blk_num if isinstance(blk_num, int) else None)
                    now_ts = self._get_block_timestamp(b)

                    fee = None
                    reason = None
                    if tracker is None or win is None or not win.initialized:
                        reason = "SLIPSTREAM_NOT_INITIALIZED"
                        if tracker is not None:
                            tracker.last_untrusted_reason = reason
                    elif str(meta.get("factory", "")).strip().lower() in self._slipstream_params_bad:
                        reason = "SLIPSTREAM_PARAMS_UNVERIFIED"
                        tracker.last_untrusted_reason = reason
                    else:
                        fee, reason = tracker.get_effective_fee(now_ts, state.tick)

                    if fee is None and self.config.slipstream_dynfee_fallback_getfee and tracker and tracker.module:
                        fee = self._call_slipstream_getfee_fallback(tracker.module, meta.get("pool") or meta.get("address"))
                        if fee is None:
                            reason = "SLIPSTREAM_FALLBACK_GETFEE_FAILED"
                        else:
                            reason = None

                    if fee is None:
                        self.stats.signals_skipped_onchain_fee_untrusted += 1
                        if reason:
                            self._record_slipstream_untrusted_reason(reason)
                            if self._local2_mode:
                                self.stats.local2_untrusted_by_reason[reason] = (
                                    self.stats.local2_untrusted_by_reason.get(reason, 0) + 1
                                )
                        self._request_window_async(meta, b)
                        return None

                    if win is not None:
                        win.onchain_fee_pips = fee
                        win.fee_source = "slipstream_dyn"
                        win.fee_last_confirmed_monotonic_ns = time.monotonic_ns()
                    reg_fee = int(meta.get("fee", 0) or 0)
                    if fee != reg_fee:
                        if key not in self._slipstream_mismatch_pools:
                            self._slipstream_mismatch_pools.add(key)
                            self._fee_computed_vs_registry_mismatch += 1

                    if is_a:
                        fee_a_bps = fee / 100.0
                    else:
                        fee_b_bps = fee / 100.0

        # R20-EFFECTIVE-FEE: detection layer uses effective swapFee for V4 (protocolFee + lpFee) and V3
        if self.config.effective_fee_hurdle == "on":
            from tools.shadow.local_quote import v4_effective_fee_pips
            for state, meta, is_a in ((state_a, meta_a, True), (state_b, meta_b, False)):
                if meta.get("is_v4") and not meta.get("hook_model_instance"):
                    key = canonical_pool_key(meta.get("pool") or meta.get("address"))
                    win = self.local_state_store.windows.get(key) if self.local_state_store else None
                    eff_fee_pips, _ = v4_effective_fee_pips(meta, state, win, zero_for_one=True)
                    if eff_fee_pips is not None:
                        if is_a:
                            fee_a_bps = eff_fee_pips / 100.0
                        else:
                            fee_b_bps = eff_fee_pips / 100.0
                elif meta.get("is_v3") and not self._is_v3_onchain_fee_pool(meta) and not self._is_slipstream_pool(meta):
                    key = canonical_pool_key(meta.get("pool") or meta.get("address"))
                    win = self.local_state_store.windows.get(key) if self.local_state_store else None
                    if win is not None and getattr(win, "onchain_fee_pips", None) is not None:
                        fee_pips = win.onchain_fee_pips + self.config.v3_onchain_fee_margin_pips
                        if is_a:
                            fee_a_bps = fee_pips / 100.0
                        else:
                            fee_b_bps = fee_pips / 100.0

        kwargs: Dict[str, Any] = dict(
            state_a=state_a, state_b=state_b,
            fee_a_bps=fee_a_bps, fee_b_bps=fee_b_bps,
            usd_volume_a=meta_a["usd_volume"], usd_volume_b=meta_b["usd_volume"],
            min_pool_usd_volume=self.config.min_pool_usd_volume,
        )
        if self.config.max_excess_bps is not None:
            kwargs["max_excess_bps"] = self.config.max_excess_bps
        signal = judge_pair(**kwargs)
        if signal is None:
            return None
        st_bucket = self._signal_pool_type_bucket(signal, meta_cheap=meta_a, meta_expensive=meta_b)
        # R20-S8 (--skip-hooked-signals, default off): a signal with a hooked-V4 leg is neither counted as detected,
        # queued, quoted nor written anywhere (no order, no dropped_signals line); only counted here, by pool-type
        # bucket. The hooked pool itself stays on the watchlist (its state still updates: pricing reference etc.).
        # Caller thread only, like every other stats mutation.
        if self.config.skip_hooked_signals and "v4h" in st_bucket.split("/"):
            self.stats.signals_skipped_hooked += 1
            self.stats.signals_skipped_hooked_by_type[st_bucket] = (
                self.stats.signals_skipped_hooked_by_type.get(st_bucket, 0) + 1
            )
            return None
        self.stats.signals_detected += 1
        self.stats.signals_detected_by_type[st_bucket] = self.stats.signals_detected_by_type.get(st_bucket, 0) + 1
        if self._hook_allowlist_enabled:
            for m in (meta_a, meta_b):
                tier = m.get("hook_tier")
                if tier:
                    self.stats.signals_hooked_allowlisted_by_tier[tier] = (
                        self.stats.signals_hooked_allowlisted_by_tier.get(tier, 0) + 1
                    )
        if self._local2_mode:
            now_mono = time.monotonic()
            c_p = canonical_pool_key(signal.pool_cheap)
            e_p = canonical_pool_key(signal.pool_expensive)
            self._pool_signal_counts[c_p] = self._pool_signal_counts.get(c_p, 0) + 1
            self._pool_last_signal_time[c_p] = now_mono
            self._pool_signal_counts[e_p] = self._pool_signal_counts.get(e_p, 0) + 1
            self._pool_last_signal_time[e_p] = now_mono
        # R19-RU: mark (and count) a signal detected while market refs were
        # still unknown -- see PipelineStats.signals_warmup's docstring. Set
        # BEFORE the on_signal callback / unpriced-pair check below so every
        # downstream consumer (on_signal, signals.jsonl, the eventual
        # ShadowOrder) sees the flag from the moment of detection, even if
        # eth_price_usd/base_fee_wei happen to get refreshed later while
        # this exact signal is still in flight (async quoting).
        signal.warmup = self.config.eth_price_usd is None or self.config.base_fee_wei is None
        if signal.warmup:
            self.stats.signals_warmup += 1
        # Q1 review (PR #60): the RU-budget degradation ladder's CURRENT
        # level at the exact moment this signal was detected -- 0 means no
        # degradation was active; >0 means at least one degradation step
        # (see _maybe_apply_ru_degradation/_apply_degrade_level) was already
        # in effect, which can itself have changed whether this signal even
        # cleared the excess-threshold gate below. Recorded on the order (and
        # on a dropped-stale signal's own jsonl line) so a degraded period's
        # samples can be identified and bucketed SEPARATELY rather than
        # silently pooled with a healthy-budget period's samples.
        ru_degrade_level_at_detection = self._ru_degrade_level
        if self.on_signal is not None:
            self.on_signal(signal)

        if not pair_is_priceable(signal.pair):
            self.stats.signals_skipped_unpriced += 1
            return None

        # R20-PERSIST: filter by historical pair persistence before quoting / planning
        if self.pair_persistence_enabled:
            persist_drop_reason = self._check_pair_persistence(signal)
            if persist_drop_reason is not None:
                self._count_pair_persistence_drop(
                    signal, meta_cheap=meta_a, meta_expensive=meta_b, reason=persist_drop_reason
                )
                return None

        # signal.pool_cheap/pool_expensive is whichever of state_a.pool/
        # state_b.pool judge_pair decided was cheaper -- map the ALREADY-
        # resolved fee (never re-resolved) onto whichever side it turned
        # out to be.
        fee_res_by_pool = {state_a.pool: fee_res_a, state_b.pool: fee_res_b}
        fee_res_cheap = fee_res_by_pool[signal.pool_cheap]
        fee_res_expensive = fee_res_by_pool[signal.pool_expensive]
        fee_status = (
            "VERIFIED" if fee_res_cheap.fee_status == "VERIFIED" and fee_res_expensive.fee_status == "VERIFIED"
            else "UNVERIFIED"
        )
        state_by_pool = {state_a.pool: state_a, state_b.pool: state_b}
        pool_state_cheap_pre_quote = pool_state_snapshot(state_by_pool[signal.pool_cheap])
        pool_state_expensive_pre_quote = pool_state_snapshot(state_by_pool[signal.pool_expensive])
        # R18-C5: re-judgeable arrival times for the SIGNAL's own triggering
        # log/block -- BOTH clocks, looked up (never re-derived) from
        # BlockLocalTimeTable's per-source tables.
        signal_log_index = log.get("logIndex")
        if isinstance(signal_log_index, str):
            try:
                signal_log_index = int(signal_log_index, 16) if signal_log_index.startswith("0x") else int(signal_log_index)
            except ValueError:
                signal_log_index = None
        signal_log_arrival_logs_utc = self.block_time_table.source_arrival(signal.block_number, "logs")
        signal_log_arrival_feed_utc = self.block_time_table.source_arrival(signal.block_number, "block_clock")

        # R18-C3: RU-budget degradation step 2 (see _maybe_apply_ru_degradation)
        # raises this from a mathematical no-op (1.0x -- gap_bps > hurdle_bps
        # is already guaranteed by judge_pair) to 1.5x, i.e. require
        # gap_bps >= 1.5 * hurdle_bps, trading away marginal-excess signals
        # for lower eth_call volume once the hourly RU budget is exhausted.
        if signal.gap_bps < signal.hurdle_bps * self._min_excess_multiplier:
            self.stats.signals_skipped_excess_threshold_degraded += 1
            return None

        if not self._local2_mode:
            est_cu = CU_WEIGHTS.get("eth_call", 26)
            if self.config.cu_budget is not None and self.stats.cu_used + est_cu > self.config.cu_budget:
                self.stats.quotes_skipped_cu_budget += 1
                return None

        lag_at_signal_raw = self._compute_lag_raw(signal.block_number)
        lag_blocks_at_signal = None if lag_at_signal_raw is None else max(0, lag_at_signal_raw)
        detected_at = time.time()
        detect_monotonic_ns = time.monotonic_ns()
        block_hash = log.get("blockHash") or ""
        meta_cheap = self.watchlist[signal.pool_cheap]
        meta_expensive = self.watchlist[signal.pool_expensive]
        fee_bps_cheap_int = int(fee_res_cheap.fee_bps)
        fee_bps_expensive_int = int(fee_res_expensive.fee_bps)
        fee_source_cheap = fee_res_cheap.source
        fee_source_expensive = fee_res_expensive.source
        fee_status_cheap = fee_res_cheap.fee_status
        fee_status_expensive = fee_res_expensive.fee_status

        # R20-HOOK-MODELS: record modeled effective fee and hook_model source
        if self._hook_models_enabled and self._hook_model_registry:
            if meta_cheap.get("hook_model_instance"):
                hm = meta_cheap["hook_model_instance"]
                pid_c = meta_cheap.get("pool") or meta_cheap.get("id") or meta_cheap.get("pool_id")
                if hm.is_trusted(pid_c):
                    st_c = self.store.states.get(signal.pool_cheap) if self.store else None
                    eff = hm.effective_fee_bps(pid_c, zero_for_one=True, pool_state=st_c, pool_meta=meta_cheap)
                    fee_bps_cheap_int = int(round(eff))
                    fee_source_cheap = "hook_model"
                    fee_status_cheap = "VERIFIED"
            if meta_expensive.get("hook_model_instance"):
                hm = meta_expensive["hook_model_instance"]
                pid_e = meta_expensive.get("pool") or meta_expensive.get("id") or meta_expensive.get("pool_id")
                if hm.is_trusted(pid_e):
                    st_e = self.store.states.get(signal.pool_expensive) if self.store else None
                    eff = hm.effective_fee_bps(pid_e, zero_for_one=True, pool_state=st_e, pool_meta=meta_expensive)
                    fee_bps_expensive_int = int(round(eff))
                    fee_source_expensive = "hook_model"
                    fee_status_expensive = "VERIFIED"
            if fee_status_cheap == "VERIFIED" and fee_status_expensive == "VERIFIED":
                fee_status = "VERIFIED"

        # R18-C5: everything needed for a zero-RPC offline re-judgment of
        # THIS signal that is already known before quoting even starts --
        # bundled once here and carried unchanged through every quoting
        # path (local, sync rpc, async rpc) into the final ShadowOrder.
        record_extra: Dict[str, Any] = dict(
            fee_status=fee_status,
            fee_status_cheap=fee_status_cheap, fee_status_expensive=fee_status_expensive,
            fee_source_cheap=fee_source_cheap, fee_source_expensive=fee_source_expensive,
            # Nit (PR #60 review): computed ONCE here, reused by
            # _finalize_quote_result for BOTH build_exec_sim_arb_v4_calldata
            # and the final ShadowOrder -- previously recomputed a second
            # time via a second fee_bps_for() call there.
            fee_bps_cheap=fee_bps_cheap_int, fee_bps_expensive=fee_bps_expensive_int,
            pool_state_cheap_pre_quote=pool_state_cheap_pre_quote,
            pool_state_expensive_pre_quote=pool_state_expensive_pre_quote,
            signal_log_index=signal_log_index,
            signal_log_arrival_logs_utc=signal_log_arrival_logs_utc,
            signal_log_arrival_feed_utc=signal_log_arrival_feed_utc,
            ru_degrade_level_at_detection=ru_degrade_level_at_detection,
            received_monotonic_ns=received_monotonic_ns,
            detect_monotonic_ns=detect_monotonic_ns,
        )

        local_quote_latency_ms: Optional[float] = None
        quote = None

        quote_started_at: Optional[float] = None
        if self.config.quote_mode == "local2":
            if self.config.local2_microbatch in (True, "on"):
                pair_key = (min(signal.pool_cheap, signal.pool_expensive), max(signal.pool_cheap, signal.pool_expensive))
                blk = signal.block_number
                if blk not in self._local2_microbatch_pending:
                    self._local2_microbatch_pending[blk] = {}
                snap = {
                    signal.pool_cheap: copy.copy(self.store.states.get(signal.pool_cheap)),
                    signal.pool_expensive: copy.copy(self.store.states.get(signal.pool_expensive)),
                }
                self._local2_microbatch_pending[blk][pair_key] = {
                    "signal": signal,
                    "meta_cheap": meta_cheap,
                    "meta_expensive": meta_expensive,
                    "log": log,
                    "received_monotonic_ns": received_monotonic_ns,
                    "detected_at": detected_at,
                    "record_extra": record_extra,
                    "lag_blocks_at_signal": lag_blocks_at_signal,
                    "lag_at_signal_raw": lag_at_signal_raw,
                    "ru_degrade_level_at_detection": ru_degrade_level_at_detection,
                    "pool_states_snapshot": snap,
                }
                if not self._schedule_microbatch_flush():
                    _orders = self.flush_microbatch()
                    return _orders[0] if _orders else None
                return None
            return self._execute_local2_estimate_and_order(
                signal=signal,
                meta_cheap=meta_cheap,
                meta_expensive=meta_expensive,
                log=log,
                received_monotonic_ns=received_monotonic_ns,
                detected_at=detected_at,
                record_extra=record_extra,
                lag_blocks_at_signal=lag_blocks_at_signal,
                lag_at_signal_raw=lag_at_signal_raw,
                ru_degrade_level_at_detection=ru_degrade_level_at_detection,
            )

        if self.config.quote_mode in ("local", "local+verify"):
            quote_started_at = time.time()
            local_result = local_quote_signal(
                signal=signal, pool_meta_cheap=meta_cheap, pool_meta_expensive=meta_expensive,
                pool_states=self.store.states, local_windows=(self.local_state_store.windows if self.local_state_store else {}),
                eth_price_usd=self.config.eth_price_usd, flashloan_cap_wei_by_asset=self.config.flashloan_caps_wei,
                v2_fee_table=self.config.v2_fee_table,
                word_boundary_steps=(self.config.local2_word_boundary_steps == "on"),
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
                    #
                    # R19-LQ: pinned to fixed_amount_in=quote.size_quote_units
                    # -- the EXACT size local_quote_signal's golden-section
                    # search chose -- and to the SAME block ref
                    # (block_hash/signal.block_number via
                    # self.config.quote_block_ref_mode, exactly like the
                    # non-verify eth_call path below). Before this fix, this
                    # eth_call re-offered the radar's whole AMOUNT_GRID_USDG
                    # tier list and compared leg1_out/leg2_out against
                    # whatever size the on-chain quoter's own best-of-grid
                    # selection happened to land on -- a near-guaranteed
                    # mismatch against local's independently golden-section-
                    # optimized size (see local_quote.py's and quote.py's
                    # docstrings for the full writeup).
                    self.stats.quotes_local_verify_attempted += 1
                    self.stats.cu_used += est_cu
                    self._record_ru("eth_call")
                    verify_quote = quote_signal(
                        client=self.client, signal=signal, pool_meta_cheap=meta_cheap, pool_meta_expensive=meta_expensive,
                        fee_bps_cheap=fee_bps_cheap_int, fee_bps_expensive=fee_bps_expensive_int,
                        eth_price_usd=self.config.eth_price_usd, block_hash=block_hash,
                        block_number=signal.block_number, block_ref_mode=self.config.quote_block_ref_mode,
                        flashloan_cap_wei_by_asset=self.config.flashloan_caps_wei,
                        fixed_amount_in=quote.size_quote_units,
                    )
                    verify_match = bool(
                        verify_quote.ok
                        and verify_quote.leg1_out == quote.leg1_out
                        and verify_quote.leg2_out == quote.leg2_out
                    )
                    if verify_match:
                        self.stats.quotes_local_verify_match += 1
                    else:
                        self.stats.quotes_local_verify_mismatch += 1

                    # Aggregate match rate by (venue_cheap, venue_expensive)
                    # pool-type pair -- a single pooled rate can hide a
                    # venue combination this task's fix didn't fully cover
                    # (e.g. hooks!=0 V4 legs never even reach here -- see
                    # local_quote.py's V4_HOOKS_NONZERO_UNTRUSTED_LOCAL
                    # fallback, unchanged by this task).
                    pool_type = (
                        ("v4" if meta_cheap.get("is_v4") else "v3" if meta_cheap.get("is_v3") else "v2")
                        + "/"
                        + ("v4" if meta_expensive.get("is_v4") else "v3" if meta_expensive.get("is_v3") else "v2")
                    )
                    stats_attempted = self.stats.quotes_local_verify_attempted_by_pool_type
                    stats_attempted[pool_type] = stats_attempted.get(pool_type, 0) + 1
                    if verify_match:
                        stats_match = self.stats.quotes_local_verify_match_by_pool_type
                        stats_match[pool_type] = stats_match.get(pool_type, 0) + 1

                    # R19-LQ (audit note 3): local reads INTRA-block
                    # (post-log, as of the triggering log) state; this
                    # verify eth_call reads state as of
                    # self.config.quote_block_ref_mode (end-of-block, by
                    # block number/hash). Identical for a signal whose
                    # pool(s) saw exactly one log in this block; for a
                    # MULTI-swap block the two bases CAN legitimately differ
                    # even when both sides' math is correct -- flagged here
                    # rather than silently folded into "mismatch == bug".
                    #
                    # Q1 review (PR #61): logs_in_block can UNDER-count --
                    # amm_state.PoolStateStore's (block, logIndex) monotonic
                    # guard drops a log whose (block, logIndex) sorts at or
                    # below the state already recorded (e.g. a lower-
                    # logIndex log for this pool arriving late, after a
                    # higher-logIndex one from the same block already
                    # applied -- a reordered WS delivery or a reconnect
                    # backfill race). A dropped log never increments
                    # logs_in_block, so this flag can be a FALSE NEGATIVE
                    # (state_basis_mismatch_possible=False when a second
                    # same-block log genuinely existed on-chain but this
                    # process never counted it) -- never a false positive.
                    state_basis_mismatch_possible = bool(
                        (pool_state_cheap_pre_quote.get("logs_in_block") or 0) > 1
                        or (pool_state_expensive_pre_quote.get("logs_in_block") or 0) > 1
                    )
                    if state_basis_mismatch_possible:
                        self.stats.quotes_local_verify_state_basis_mismatch_possible += 1

                    if verify_quote.ok:
                        leg1_abs_diff, leg1_rel_diff = _verify_diff_stats(quote.leg1_out, verify_quote.leg1_out)
                        leg2_abs_diff, leg2_rel_diff = _verify_diff_stats(quote.leg2_out, verify_quote.leg2_out)
                        # "gross", never "net" -- gross_profit_quote_units is
                        # leg2_out - amount_in, NOT the USD est_net_profit_usd
                        # figure (after gas/tax) this order also carries.
                        gross_abs_diff, gross_rel_diff = _verify_diff_stats(
                            quote.gross_profit_quote_units, verify_quote.gross_profit_quote_units,
                        )
                    else:
                        leg1_abs_diff = leg1_rel_diff = leg2_abs_diff = leg2_rel_diff = None
                        gross_abs_diff = gross_rel_diff = None

                    record_extra.update(
                        verify_attempted=True,
                        verify_ok=verify_quote.ok,
                        verify_reason="" if verify_quote.ok else verify_quote.reason,
                        verify_match=verify_match,
                        verify_leg1_abs_diff=leg1_abs_diff, verify_leg1_rel_diff=leg1_rel_diff,
                        verify_leg2_abs_diff=leg2_abs_diff, verify_leg2_rel_diff=leg2_rel_diff,
                        verify_gross_abs_diff=gross_abs_diff, verify_gross_rel_diff=gross_rel_diff,
                        verify_state_basis_mismatch_possible=state_basis_mismatch_possible,
                    )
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
                self._count_stale_drop(
                    signal, meta_cheap, meta_expensive, lag_blocks_at_signal, lag_at_quote_gate,
                    ru_degrade_level_at_detection,
                )
                return None

            local_prescreen_data: Optional[Dict[str, Any]] = None
            prescreen_pass: Optional[Tuple[str, str]] = None
            if self._on_mode:
                # R20-LPON: prescreen locally before enqueueing or quoting
                ps = self.prescreen_stats
                local_prescreen_data = self._prescreen_estimate(signal, meta_cheap, meta_expensive)  # never raises
                try:
                    is_hooked = bool(
                        (meta_cheap.get("is_v4") and v4_hooks_nonzero(meta_cheap))
                        or (meta_expensive.get("is_v4") and v4_hooks_nonzero(meta_expensive))
                    )
                    from tools.shadow.local_quote import prescreen_decide
                    decision, is_holdout, max_local_net, margin, dec_reason = prescreen_decide(
                        res=local_prescreen_data,
                        is_hooked=is_hooked,
                        hooked_policy=self.config.prescreen_hooked_v4,
                        min_net_profit_usd=self.config.min_net_profit_usd,
                        m_abs_usd=self.config.prescreen_m_abs_usd,
                        m_bps=self.config.prescreen_m_bps,
                        holdout_pct=self.config.prescreen_holdout_pct,
                        rng=self._prescreen_rng,
                        max_window_age_s=self.config.prescreen_max_window_age_s,
                    )
                except Exception:  # noqa: BLE001 -- R20-LPON-FIX: a prescreen bug must never drop a signal or reach handle_log
                    logger.exception("local prescreen decide failed -- signal passed (fail-open)")
                    ps.prescreen_estimate_errors += 1
                    decision, is_holdout, max_local_net = "untrusted_pass", False, None
                    margin, dec_reason = float(self.config.prescreen_m_abs_usd), "UNTRUSTED:ESTIMATE_EXCEPTION"
                    local_prescreen_data = {"ok": False, "reason": "ESTIMATE_EXCEPTION"}
                if local_prescreen_data is None:
                    # R20-LPON: skipped by CPU budget or rate limit -> untrusted_pass, counted in untrusted_pass_budget
                    ps.untrusted_pass_budget += 1
                if decision == "drop":
                    self._count_prescreen_drop(
                        signal, meta_cheap, meta_expensive, local_prescreen_data, dec_reason,
                        lag_blocks_at_signal, lag_at_quote_gate, ru_degrade_level_at_detection,
                        signal_log_index=signal_log_index,
                    )
                    return None

                # R20-LPON-FIX: the pass counters are bumped after the signal is really queued (see
                # _count_prescreen_pass / _prescreen_job_queued), not here.
                prescreen_pass = (decision, dec_reason)

                if local_prescreen_data is None:
                    local_prescreen_data = {}
                local_prescreen_data["decision"] = decision
                local_prescreen_data["decision_reason"] = dec_reason  # R20-LPON-FIX (on rows only)
                local_prescreen_data["holdout"] = is_holdout
                local_prescreen_data["prescreen_margin_usd"] = margin
                record_extra["local_prescreen_decision"] = decision
                record_extra["holdout"] = is_holdout

            if self.config.async_quoting and self._quote_queue is not None:
                job = _QuoteJob(
                    signal=signal, meta_cheap=meta_cheap, meta_expensive=meta_expensive,
                    block_hash=block_hash, detected_at=detected_at, est_cu=est_cu,
                    lag_blocks_at_signal=lag_blocks_at_signal, lag_at_signal_raw=lag_at_signal_raw,
                    fee_bps_cheap=fee_bps_cheap_int, fee_bps_expensive=fee_bps_expensive_int,
                    record_extra=record_extra,
                )
                job.enqueued_at_utc = time.time()  # R20-QSCHED: this task's own enqueue stamp
                job.prescreen_pass = prescreen_pass  # R20-LPON-FIX (None outside on mode)
                if self.config.quote_scheduler == "priority":
                    if self._enqueue_priority(job):
                        self._prescreen_job_queued(job)  # R20-LPON-FIX
                        if self._audit_mode:
                            # R20-LPAUDIT: estimate ONLY for a signal that really got queued
                            # (after the stale gate and the queue-full / coalesce decision).
                            # Safe to attach after the hand-off: only THIS (caller) thread
                            # ever reads job.local_prescreen_data (pump_quote_results).
                            job.local_prescreen_data = self._prescreen_estimate(signal, meta_cheap, meta_expensive)
                        elif self._on_mode:
                            job.local_prescreen_data = local_prescreen_data
                    return None
                try:
                    self._quote_queue.put_nowait(job)
                    self.stats.quote_queue_depth_samples.append(self._quote_queue.qsize())
                except queue.Full:
                    self._count_queue_full_drop(job)
                    self._prescreen_pass_dropped(job)  # R20-LPON-FIX
                else:
                    self._prescreen_job_queued(job)  # R20-LPON-FIX
                    if self._audit_mode:
                        job.local_prescreen_data = self._prescreen_estimate(signal, meta_cheap, meta_expensive)
                    elif self._on_mode:
                        job.local_prescreen_data = local_prescreen_data
                return None  # result (if any) surfaces later via pump_quote_results()

            if self._audit_mode:
                # R20-LPAUDIT: sync-quoting path -- the signal passed the stale gate and is
                # about to be quoted inline, so it is "enqueued" by definition.
                local_prescreen_data = self._prescreen_estimate(signal, meta_cheap, meta_expensive)
            if prescreen_pass is not None:
                self._count_prescreen_pass(*prescreen_pass)  # R20-LPON-FIX: sync path = queued by definition
            self.stats.quotes_attempted += 1
            quote_started_at = time.time()
            if self._obs_s8:
                self._rl_wait_reset()  # R20-S8: observation only
            quote = quote_signal(
                client=self.client, signal=signal,
                pool_meta_cheap=meta_cheap, pool_meta_expensive=meta_expensive,
                fee_bps_cheap=fee_bps_cheap_int, fee_bps_expensive=fee_bps_expensive_int,
                eth_price_usd=self.config.eth_price_usd, block_hash=block_hash,
                block_number=signal.block_number, block_ref_mode=self.config.quote_block_ref_mode,
                flashloan_cap_wei_by_asset=self.config.flashloan_caps_wei,
            )
            if self._obs_s8:
                record_extra["rate_limit_wait_ms"] = self._rl_wait_read()
            if not _quote_dropped_locally(quote):  # R20-RPS: dropped locally = never sent
                self.stats.cu_used += est_cu
                self._record_ru("eth_call")
                if self._obs_s8:
                    self._count_quote_attempt_by_type(signal, meta_cheap, meta_expensive)
            lag_at_quote_raw = self._compute_lag_raw(signal.block_number)
            lag_blocks_at_quote = None if lag_at_quote_raw is None else max(0, lag_at_quote_raw)
            if self._local_audit_writer is not None:
                self._write_local_audit_row(
                    signal=signal, meta_cheap=meta_cheap, meta_expensive=meta_expensive,
                    record_extra=record_extra, local_prescreen_data=local_prescreen_data, quote=quote,
                )
            return self._finalize_quote_result(
                signal=signal, meta_cheap=meta_cheap, meta_expensive=meta_expensive, detected_at=detected_at,
                quote=quote, local_quote_latency_ms=local_quote_latency_ms,
                lag_blocks_at_signal=lag_blocks_at_signal, lag_blocks_at_quote=lag_blocks_at_quote,
                quote_started_at_utc=quote_started_at, record_extra=record_extra,
                lag_at_signal_raw=lag_at_signal_raw, lag_at_quote_raw=lag_at_quote_raw,
            )

        # A local-mode quote (ok or verified) never touched an async queue.
        lag_at_quote_raw = self._compute_lag_raw(signal.block_number)
        lag_blocks_at_quote = None if lag_at_quote_raw is None else max(0, lag_at_quote_raw)
        return self._finalize_quote_result(
            signal=signal, meta_cheap=meta_cheap, meta_expensive=meta_expensive, detected_at=detected_at,
            quote=quote, local_quote_latency_ms=local_quote_latency_ms,
            lag_blocks_at_signal=lag_blocks_at_signal, lag_blocks_at_quote=lag_blocks_at_quote,
            quote_started_at_utc=quote_started_at, record_extra=record_extra,
            lag_at_signal_raw=lag_at_signal_raw, lag_at_quote_raw=lag_at_quote_raw,
        )

    def _s8_order_fields(
        self, meta_cheap: Dict[str, Any], meta_expensive: Dict[str, Any], record_extra: Dict[str, Any],
    ) -> Dict[str, Any]:
        """R20-S8: the extra ShadowOrder fields; empty (=> ShadowOrder defaults, which to_json_line drops) unless S8
        observability is on. rate_limit_wait_ms is None when it could not be measured (local quoting, no limiter)."""
        if not self._obs_s8:
            return {}
        return {
            "is_hooked_cheap": pool_venue_label(meta_cheap) == "v4h",
            "is_hooked_expensive": pool_venue_label(meta_expensive) == "v4h",
            "rate_limit_wait_ms": record_extra.get("rate_limit_wait_ms"),
        }

    def _count_quote_attempt_by_type(self, signal: Any, meta_cheap: Dict[str, Any], meta_expensive: Dict[str, Any]) -> None:
        """R20-S8 (caller thread only): one eth_call quote actually sent for this signal, by pool-type bucket."""
        b = self._signal_pool_type_bucket(signal, meta_cheap=meta_cheap, meta_expensive=meta_expensive)
        self.stats.quotes_attempted_by_type[b] = self.stats.quotes_attempted_by_type.get(b, 0) + 1

    def _compute_lag_raw(self, block_number: int) -> Optional[int]:
        """R20-S3FIX: the original, UNCLAMPED lag = feed_head - block_number
        (None when no head is known yet). Negative when the feed head is
        behind the block a log just reported: -1 is the normal "the log
        arrived before its newHeads frame" ordering; <= -2 means the feed's
        read loop was stalled (S2b saw -1..-73 while it was blocked inside
        handle_log), i.e. the head is stale and freshness is UNKNOWN."""
        head = self._current_feed_head()
        return (head - block_number) if head is not None else None

    def _compute_lag(self, block_number: int) -> Optional[int]:
        """R20-S3FIX: the lag used for GATING (stale drop) and stored as
        lag_blocks_at_signal/_at_quote: the raw lag truncated at 0 (a
        negative raw lag never makes a signal look 'fresher than fresh').
        The raw value is kept separately -- see _compute_lag_raw and
        ShadowOrder.lag_at_signal_raw/lag_at_quote_raw."""
        raw = self._compute_lag_raw(block_number)
        return None if raw is None else max(0, raw)

    def _count_lag_raw(self, raw: Optional[int]) -> None:
        """R20-S3FIX: stats for raw lag measurements that went into a quoted
        signal (one call per recorded measurement: signal-time and
        quote-time, so one order can add up to two). Caller thread only
        (called from _finalize_quote_result). raw == -1 ->
        lag_clamped_negative; raw <= -2 -> lag_feed_stalled."""
        if raw is None or raw >= 0:
            return
        if raw == -1:
            self.stats.lag_clamped_negative += 1
        else:
            self.stats.lag_feed_stalled += 1

    def _signal_pool_type_bucket(
        self, signal: Any, meta_cheap: Optional[Dict[str, Any]] = None, meta_expensive: Optional[Dict[str, Any]] = None,
    ) -> str:
        mc = meta_cheap if meta_cheap is not None else self.watchlist.get(getattr(signal, "pool_cheap", ""))
        me = meta_expensive if meta_expensive is not None else self.watchlist.get(getattr(signal, "pool_expensive", ""))
        return pool_type_bucket_for_pair(mc, me)

    def _write_signal_jsonl(self, signal: Any, status: str, **extra: Any) -> None:
        if self._signals_fh is None:
            return
        rec = {
            "status": status, "pool_cheap": signal.pool_cheap, "pool_expensive": signal.pool_expensive,
            "block_number": signal.block_number, "gap_bps": signal.gap_bps, "hurdle_bps": signal.hurdle_bps,
            "excess_bps": signal.excess_bps, "recorded_at_utc": time.time(),
            # R19-RU: see PipelineStats.signals_warmup's docstring.
            "warmup": bool(getattr(signal, "warmup", False)),
            **extra,
        }
        self._signals_fh.write(json.dumps(rec, sort_keys=True, default=str) + "\n")
        self._signals_fh.flush()

    def _note_dropped_signal(self, signal: Any, reason: str) -> None:
        """R20-QSCHED: caller-thread only. Counts (by reason) and samples a
        dropped signal whose gap_bps >= config.dropped_big_signal_bps --
        "were the big ones dropped by us?" Pure local bookkeeping: no RPC,
        no effect on quoting/orders. 口径: stats count SIGNALS (each
        qualifying drop once, by reason); the JSONL is deduplicated per (pair,
        trigger block), keeping only the FIRST dropped signal of each group,
        capped at dropped_big_signals_max_lines lines. "coalesced" signals are
        not information loss -- a same-key winner is quoted in their place --
        and are reported separately from stale/queue_full."""
        try:
            gap = float(signal.gap_bps)
        except (TypeError, ValueError, AttributeError):
            return
        if gap < self.config.dropped_big_signal_bps:
            return
        by_reason = self.stats.dropped_big_signals_by_reason
        by_reason[reason] = by_reason.get(reason, 0) + 1
        if self.config.dropped_big_signals_path is None:
            return
        if self.stats.dropped_big_signals_written >= self.config.dropped_big_signals_max_lines:
            return
        key = (tuple(signal.pair), signal.block_number)
        if key in self._dropped_big_seen:
            return
        self._dropped_big_seen.add(key)
        rec = {
            "reason": reason, "pair": list(signal.pair), "block_number": signal.block_number,
            "pool_cheap": signal.pool_cheap, "pool_expensive": signal.pool_expensive,
            "gap_bps": signal.gap_bps, "hurdle_bps": signal.hurdle_bps, "excess_bps": signal.excess_bps,
            "warmup": bool(getattr(signal, "warmup", False)), "recorded_at_utc": time.time(),
        }
        if self._dropped_big_fh is None:
            path = self.config.dropped_big_signals_path
            path.parent.mkdir(parents=True, exist_ok=True)
            self._dropped_big_fh = open(path, "a", encoding="utf-8")
        self._dropped_big_fh.write(json.dumps(rec, sort_keys=True, default=str) + "\n")
        self.stats.dropped_big_signals_written += 1
        self._dropped_big_unflushed += 1
        if (self._dropped_big_unflushed >= _DROPPED_BIG_FLUSH_LINES
                or time.monotonic() - self._dropped_big_last_flush >= _DROPPED_BIG_FLUSH_SECONDS):
            self._flush_dropped_big()

    def _flush_dropped_big(self) -> None:
        if self._dropped_big_fh is not None and self._dropped_big_unflushed:
            self._dropped_big_fh.flush()
        self._dropped_big_unflushed = 0
        self._dropped_big_last_flush = time.monotonic()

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

    def _count_queue_full_drop(self, job: "_QuoteJob", evicted: bool = False) -> None:
        """Caller thread. The one place a queue-full drop is counted (same
        counters/log line the fifo path always used); `evicted` (priority
        scheduler displacing an already-queued task) additionally bumps
        queue_evicted_low_priority."""
        signal, meta_cheap, meta_expensive = job.signal, job.meta_cheap, job.meta_expensive
        self.stats.signals_dropped_queue_full += 1
        if evicted:
            self.stats.queue_evicted_low_priority += 1
        b_qf = self._signal_pool_type_bucket(signal, meta_cheap=meta_cheap, meta_expensive=meta_expensive)
        self.stats.signals_dropped_queue_full_by_type[b_qf] = self.stats.signals_dropped_queue_full_by_type.get(b_qf, 0) + 1
        hr_qf = utc_hour_key()
        self.stats.signals_dropped_queue_full_by_hour[hr_qf] = self.stats.signals_dropped_queue_full_by_hour.get(hr_qf, 0) + 1
        logger.warning("shadow quote queue full (maxsize=%s) -- signal dropped, not quoted",
                       self.config.quote_queue_maxsize)
        self._note_dropped_signal(signal, "queue_full")

    def _count_stale_drop(
        self, signal: Any, meta_cheap: Dict[str, Any], meta_expensive: Dict[str, Any],
        lag_blocks_at_signal: Optional[int], lag_blocks_at_quote: Optional[int], ru_degrade_level: int,
    ) -> None:
        """Caller thread. The one place a stale drop is counted (quote gate,
        dequeue via pump_quote_results, and priority-queue aging): same
        counters, same DROPPED_STALE signals.jsonl record, same reason."""
        self.stats.signals_dropped_stale += 1
        b_stale = self._signal_pool_type_bucket(signal, meta_cheap=meta_cheap, meta_expensive=meta_expensive)
        self.stats.signals_dropped_stale_by_type[b_stale] = self.stats.signals_dropped_stale_by_type.get(b_stale, 0) + 1
        hr_stale = utc_hour_key()
        self.stats.signals_dropped_stale_by_hour[hr_stale] = self.stats.signals_dropped_stale_by_hour.get(hr_stale, 0) + 1
        self._write_signal_jsonl(
            signal, status="DROPPED_STALE",
            lag_blocks_at_signal=lag_blocks_at_signal, lag_blocks_at_quote=lag_blocks_at_quote,
            ru_degrade_level_at_detection=ru_degrade_level,
        )
        self._note_dropped_signal(signal, "stale")

    def _count_prescreen_pass(self, decision: str, dec_reason: str, sign: int = 1) -> None:
        """R20-LPON-FIX (caller thread): bump (sign=+1) / unbump (-1) the prescreen_pass_* counters of one pass-decided
        signal."""
        ps = self.prescreen_stats
        if decision == "pass":
            ps.prescreen_pass_positive += sign
        elif decision == "untrusted_pass":
            ps.prescreen_pass_untrusted += sign
            if dec_reason.endswith("PARTIAL_GRID"):
                ps.untrusted_pass_partial_grid += sign
            elif dec_reason.endswith("NONFINITE_NET"):
                ps.untrusted_pass_nonfinite += sign
            elif dec_reason.endswith("WINDOW_STALE"):
                ps.untrusted_pass_window_stale += sign
            elif dec_reason.endswith("ESTIMATE_EXCEPTION"):
                ps.untrusted_pass_estimate_exception += sign
        elif decision == "holdout":
            ps.prescreen_pass_holdout += sign
            ps.prescreen_holdout_samples += sign

    def _prescreen_job_queued(self, job: "_QuoteJob") -> None:
        """R20-LPON-FIX (caller thread): the job is really in the quote queue -> count its pass decision."""
        if job.prescreen_pass is not None and not job.prescreen_counted:
            self._count_prescreen_pass(*job.prescreen_pass)
            job.prescreen_counted = True

    def _prescreen_pass_stale(self, job: "_QuoteJob") -> None:
        """R20-LPON-FIX2 (caller thread): a queued pass-decided job was dropped as stale (never quoted)."""
        if job.prescreen_pass is None:
            return
        if job.prescreen_counted:
            self._count_prescreen_pass(*job.prescreen_pass, sign=-1)
            job.prescreen_counted = False
        self.prescreen_stats.prescreen_pass_then_stale += 1
        job.prescreen_pass = None

    def _prescreen_pass_dropped(self, job: "_QuoteJob") -> None:
        """R20-LPON-FIX (caller thread): a pass-decided job was lost to coalescing / queue-full / eviction: take it out
        of the pass counters (if it was already counted) and count it in prescreen_pass_then_dropped."""
        if job.prescreen_pass is None:
            return
        if job.prescreen_counted:
            self._count_prescreen_pass(*job.prescreen_pass, sign=-1)
            job.prescreen_counted = False
        self.prescreen_stats.prescreen_pass_then_dropped += 1
        job.prescreen_pass = None  # a job is accounted once

    def _count_prescreen_drop(self, *args: Any, **kwargs: Any) -> None:
        """R20-LPON-FIX2: never raises. The drop itself stands (the caller returns right after); a bookkeeping failure
        only loses part of the counters / the sampled row and is counted in prescreen_estimate_errors."""
        try:
            self._count_prescreen_drop_impl(*args, **kwargs)
        except Exception:  # noqa: BLE001
            logger.exception("prescreen drop bookkeeping failed -- counters may be incomplete")
            self.prescreen_stats.prescreen_estimate_errors += 1

    def _count_prescreen_drop_impl(
        self, signal: Any, meta_cheap: Dict[str, Any], meta_expensive: Dict[str, Any],
        local_prescreen_data: Optional[Dict[str, Any]], drop_reason: str,
        lag_blocks_at_signal: Optional[int], lag_blocks_at_quote: Optional[int], ru_degrade_level: int,
        signal_log_index: Optional[int] = None,
    ) -> None:
        """R20-LPON: caller thread. Signal dropped by local prescreen."""
        self.stats.signals_dropped_local_prescreen += 1
        ps = self.prescreen_stats
        ps.prescreen_dropped += 1
        from tools.shadow.local_quote import prescreen_drop_bucket
        drop_bucket = prescreen_drop_bucket(drop_reason)
        self.stats.signals_dropped_local_prescreen_by_reason[drop_bucket] = (
            self.stats.signals_dropped_local_prescreen_by_reason.get(drop_bucket, 0) + 1
        )
        ps.prescreen_dropped_by_reason[drop_bucket] = ps.prescreen_dropped_by_reason.get(drop_bucket, 0) + 1

        b_drop = self._signal_pool_type_bucket(signal, meta_cheap=meta_cheap, meta_expensive=meta_expensive)
        self.stats.signals_dropped_local_prescreen_by_type[b_drop] = (
            self.stats.signals_dropped_local_prescreen_by_type.get(b_drop, 0) + 1
        )
        hr_drop = utc_hour_key()
        self.stats.signals_dropped_local_prescreen_by_hour[hr_drop] = (
            self.stats.signals_dropped_local_prescreen_by_hour.get(hr_drop, 0) + 1
        )

        self._write_signal_jsonl(
            signal, status="DROPPED_LOCAL_PRESCREEN", reason=drop_reason,
            lag_blocks_at_signal=lag_blocks_at_signal, lag_blocks_at_quote=lag_blocks_at_quote,
            ru_degrade_level_at_detection=ru_degrade_level,
            local_net_usd=(local_prescreen_data.get("best_net_usd") if local_prescreen_data else None),
        )
        self._note_dropped_signal(signal, "local_prescreen")

        # Drop sampling to local_audit.jsonl
        drop_pct = float(self.config.prescreen_drop_sample_pct)
        if self._local_audit_writer is not None and drop_pct > 0:
            if self._prescreen_rng.random() * 100.0 < drop_pct:
                ps.prescreen_drop_samples += 1
                self._write_local_audit_drop_row(
                    signal=signal, meta_cheap=meta_cheap, meta_expensive=meta_expensive,
                    local_prescreen_data=local_prescreen_data, drop_reason=drop_reason,
                    signal_log_index=signal_log_index,
                )

    def _check_pair_persistence(self, signal: Any) -> Optional[str]:
        """R20-PERSIST: check if pair meets historical persistence thresholds."""
        c_p = getattr(signal, "pool_cheap", "")
        e_p = getattr(signal, "pool_expensive", "")
        from tools.persistence_table import make_pair_key
        pair_key = make_pair_key(c_p, e_p)

        self.stats.pair_persistence_lookups += 1
        entry = self._pair_persistence_table.get(pair_key)
        if entry is not None:
            self.stats.pair_persistence_hits += 1

        if (
            self.stats.pair_persistence_lookups >= 200
            and self.stats.pair_persistence_hits == 0
            and not self.stats.persistence_key_mismatch_suspected
        ):
            self.stats.persistence_key_mismatch_suspected = True
            msg = f"[persistence] WARNING: 0 hits after {self.stats.pair_persistence_lookups} lookups. Suspect pair key mismatch!"
            logger.warning(msg)
            print(msg, file=sys.stderr)

        is_insufficient = bool(entry.get("insufficient")) if entry is not None else False
        is_unknown = (
            entry is None
            or is_insufficient
            or (self.config.min_pair_persist_p50_blocks > 0 and entry.get("duration_p50") is None)
            or (self.config.max_pair_close_le1_frac < 1.0 and entry.get("close_le1_frac") is None and entry.get("p_duration_le1") is None)
        )

        if is_unknown:
            if self.config.pair_persist_unknown == "drop":
                self.stats.pair_persistence_unknown_dropped += 1
                return "PAIR_PERSISTENCE_UNKNOWN"
            if is_insufficient:
                self.stats.pair_persistence_insufficient_allowed += 1
            else:
                self.stats.pair_persistence_unknown_allowed += 1
            return None

        if self.config.min_pair_persist_p50_blocks > 0:
            p50 = entry.get("duration_p50")
            if p50 is not None and p50 < self.config.min_pair_persist_p50_blocks:
                return "PAIR_PERSISTENCE_LOW"

        if self.config.max_pair_close_le1_frac < 1.0:
            le1_frac = entry.get("close_le1_frac")
            if le1_frac is None:
                le1_frac = entry.get("p_duration_le1")
            if le1_frac is not None and le1_frac > self.config.max_pair_close_le1_frac:
                return "PAIR_PERSISTENCE_LOW"

        return None

    def _count_pair_persistence_drop(
        self, signal: Any, meta_cheap: Dict[str, Any], meta_expensive: Dict[str, Any], reason: str
    ) -> None:
        """R20-PERSIST: record a signal dropped by pair persistence filter."""
        self.stats.signals_dropped_pair_persistence += 1
        if reason == "PAIR_PERSISTENCE_LOW":
            self.stats.signals_dropped_pair_persistence_low += 1
        elif reason == "PAIR_PERSISTENCE_UNKNOWN":
            self.stats.signals_dropped_pair_persistence_unknown += 1
        self.stats.signals_dropped_pair_persistence_by_reason[reason] = (
            self.stats.signals_dropped_pair_persistence_by_reason.get(reason, 0) + 1
        )
        b_drop = self._signal_pool_type_bucket(signal, meta_cheap=meta_cheap, meta_expensive=meta_expensive)
        self.stats.signals_dropped_pair_persistence_by_type[b_drop] = (
            self.stats.signals_dropped_pair_persistence_by_type.get(b_drop, 0) + 1
        )
        hr_drop = utc_hour_key()
        self.stats.signals_dropped_pair_persistence_by_hour[hr_drop] = (
            self.stats.signals_dropped_pair_persistence_by_hour.get(hr_drop, 0) + 1
        )
        self._write_signal_jsonl(
            signal,
            status=reason,
            reason=reason,
        )
        self._note_dropped_signal(signal, reason.lower())

    def _enqueue_priority(self, job: "_QuoteJob") -> bool:
        """R20-QSCHED (caller thread): offer `job` to the coalescing priority
        queue and account for whichever task(s) that dropped. The
        stale-at-enqueue gate already ran in _try_signal just before this.
        When the queue is full, tasks that have ALREADY aged past
        max_quote_lag_blocks are purged first and counted as stale (they would
        be dropped at dequeue anyway), not as queue_full."""
        signal = job.signal
        key = (signal.pool_cheap, signal.pool_expensive, signal.block_number)
        head = self._current_feed_head()
        stale_below = None if head is None else head - self.config.max_quote_lag_blocks
        queued, victims = self._quote_queue.offer(key, float(signal.excess_bps), job, stale_below_block=stale_below)
        if queued:
            self.stats.quote_queue_depth_samples.append(self._quote_queue.qsize())
        for victim, reason in victims:
            if reason in ("coalesced", "queue_full", "evicted"):
                self._prescreen_pass_dropped(victim)  # R20-LPON-FIX (no-op outside on mode)
            elif reason == "stale":
                self._prescreen_pass_stale(victim)  # R20-LPON-FIX2 (queue aging purge)
            if reason == "coalesced":
                self.stats.signals_coalesced += 1
                self._note_dropped_signal(victim.signal, "coalesced")
            elif reason == "stale":
                lag = max(0, head - victim.signal.block_number) if head is not None else None
                self._count_stale_drop(
                    victim.signal, victim.meta_cheap, victim.meta_expensive, victim.lag_blocks_at_signal, lag,
                    victim.record_extra.get("ru_degrade_level_at_detection", 0),
                )
            elif reason == "queue_full":
                self._count_queue_full_drop(victim)
            elif reason == "evicted":
                self._count_queue_full_drop(victim, evicted=True)
        return queued

    def _schedule_microbatch_flush(self) -> bool:
        if self._microbatch_scheduled:
            return True
        try:
            import asyncio
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return False
        delay_s = max(0.0, float(self.config.local2_microbatch_ms)) / 1000.0
        if delay_s <= 0.0:
            return False
        self._microbatch_handle = loop.call_later(delay_s, self.flush_microbatch)
        self._microbatch_scheduled = True
        return True

    def flush_pending(self, before_block: Optional[int] = None) -> List[ShadowOrder]:
        """Shutdown hook (runner calls it BEFORE finalize_all_remaining / writer.close()); on_new_head passes
        before_block=<new head> so only OLDER blocks are flushed. Never raises."""
        if before_block is not None and any(b >= before_block for b in self._local2_microbatch_pending):
            if self.config.quote_mode != "local2":
                return []
            try:
                return self._flush_blocks(before_block)
            except Exception:  # noqa: BLE001
                logger.exception("flush_pending failed")
                return []
        if self.config.quote_mode != "local2":
            return []
        try:
            return self.flush_microbatch()
        except Exception:  # noqa: BLE001
            logger.exception("flush_pending failed")
            return []

    def flush_microbatch(self) -> List[ShadowOrder]:
        self._microbatch_scheduled = False
        _h = getattr(self, "_microbatch_handle", None)
        self._microbatch_handle = None
        if _h is not None:
            try:
                _h.cancel()
            except Exception:
                pass
        pending = self._local2_microbatch_pending
        self._local2_microbatch_pending = {}
        return self._run_pending(pending)

    def _flush_blocks(self, before_block: int) -> List[ShadowOrder]:
        """Flush only the items of blocks OLDER than `before_block`; newer items keep their window/timer."""
        pending = {b: v for b, v in self._local2_microbatch_pending.items() if b < before_block}
        self._local2_microbatch_pending = {b: v for b, v in self._local2_microbatch_pending.items() if b >= before_block}
        return self._run_pending(pending)

    def _run_pending(
        self,
        pending: Dict[int, Dict[Tuple[str, str], Dict[str, Any]]],
        accumulated_orders: Optional[List[ShadowOrder]] = None,
    ) -> List[ShadowOrder]:
        orders: List[ShadowOrder] = accumulated_orders if accumulated_orders is not None else []
        now_ns = time.monotonic_ns()
        t0 = time.monotonic()
        sorted_blks = sorted(pending.keys())
        for idx, blk in enumerate(sorted_blks):
            if idx > 0 and (time.monotonic() - t0) >= 0.020:
                try:
                    import asyncio
                    loop = asyncio.get_running_loop()
                    if loop.is_running():
                        rem_pending = {b: pending[b] for b in sorted_blks[idx:]}
                        loop.call_soon(self._run_pending, rem_pending, orders)
                        return orders
                except RuntimeError:
                    pass
            block_orders: List[ShadowOrder] = []
            for pair_key, item in pending[blk].items():
                rec_ns = item.get("received_monotonic_ns")
                if rec_ns is not None:
                    delay_ms = max(0.0, (now_ns - rec_ns) / 1e6)
                    self.stats.local2_microbatch_delays_ms.append(delay_ms)
                    if len(self.stats.local2_microbatch_delays_ms) > 10_000:
                        del self.stats.local2_microbatch_delays_ms[:5_000]
                try:
                    order = self._execute_local2_estimate_and_order(
                        signal=item["signal"],
                        meta_cheap=item["meta_cheap"],
                        meta_expensive=item["meta_expensive"],
                        log=item["log"],
                        received_monotonic_ns=item["received_monotonic_ns"],
                        detected_at=item["detected_at"],
                        record_extra=item["record_extra"],
                        lag_blocks_at_signal=item.get("lag_blocks_at_signal"),
                        lag_at_signal_raw=item.get("lag_at_signal_raw"),
                        ru_degrade_level_at_detection=item.get("ru_degrade_level_at_detection", 0),
                        pool_states_snapshot=item.get("pool_states_snapshot"),
                        defer_on_order=True,
                    )
                except Exception:  # noqa: BLE001 -- never lose the rest of the batch
                    logger.exception("local2 order tail failed")
                    self.stats.local2_no_estimate_by_reason["ORDER_EXCEPTION"] = (
                        self.stats.local2_no_estimate_by_reason.get("ORDER_EXCEPTION", 0) + 1
                    )
                    continue
                if order is not None:
                    block_orders.append(order)

            # 同块按 est_net_profit 从小到大排列，使利润最大的那张最后发出（engine 的 1 槽邮箱只保留最后一张）
            block_orders.sort(key=lambda o: (o.est_net_profit_usd if o.est_net_profit_usd is not None else -1e18))
            for bo in block_orders:
                timing = getattr(bo, "_deferred_timing", None)
                if self.on_order is not None and timing is not None:
                    try:
                        self.on_order(bo, timing)
                    except Exception:
                        self.stats.on_order_errors += 1
                orders.append(bo)
        return orders

    def _force_window_refresh(self, pool_meta: Dict[str, Any]) -> None:
        store = self.local_state_store
        if store is None:
            return
        w = store.windows.get(canonical_pool_key(pool_meta.get("pool", "")))
        if w is not None and w.initialized:
            w.refresh_jitter = 0.0               # needs_refresh() -> True
        self._request_window_async(pool_meta, None if self.feed_head is None else self.feed_head)

    def _execute_local2_estimate_and_order(
        self,
        signal: Any,
        meta_cheap: Dict[str, Any],
        meta_expensive: Dict[str, Any],
        log: Dict[str, Any],
        received_monotonic_ns: Optional[int],
        detected_at: float,
        record_extra: Dict[str, Any],
        lag_blocks_at_signal: Optional[int] = None,
        lag_at_signal_raw: Optional[int] = None,
        ru_degrade_level_at_detection: int = 0,
        pool_states_snapshot: Optional[Dict[str, Any]] = None,
        defer_on_order: bool = False,
    ) -> Optional[ShadowOrder]:
        lag_at_quote_gate = self._compute_lag(signal.block_number)
        if lag_at_quote_gate is not None and lag_at_quote_gate > self.config.max_quote_lag_blocks:
            self._count_stale_drop(
                signal, meta_cheap, meta_expensive, lag_blocks_at_signal, lag_at_quote_gate,
                ru_degrade_level_at_detection,
            )
            return None

        # Rate-limiting / CPU-budgeting
        now_s = int(self._audit_clock())
        if now_s != self._audit_bucket_sec:
            self._audit_bucket_sec = now_s
            self._audit_bucket_count = 0
        if now_s != self._audit_bucket_sec_cpu:
            self._audit_bucket_sec_cpu = now_s
            self._audit_bucket_cpu_ms = 0.0

        if self._audit_bucket_count >= max(0, int(self.config.local_audit_max_per_sec)):
            self.prescreen_stats.estimates_skipped_rate_limit += 1
            self.stats.local2_no_estimate_by_reason["SKIPPED_BUDGET_OR_RATE_LIMIT"] = (
                self.stats.local2_no_estimate_by_reason.get("SKIPPED_BUDGET_OR_RATE_LIMIT", 0) + 1
            )
            return None
        budget = float(self.config.local_audit_max_cpu_ms_per_sec)
        if budget > 0 and self._audit_bucket_cpu_ms >= budget:
            self.prescreen_stats.estimates_skipped_cpu_budget += 1
            self.stats.local2_no_estimate_by_reason["SKIPPED_BUDGET_OR_RATE_LIMIT"] = (
                self.stats.local2_no_estimate_by_reason.get("SKIPPED_BUDGET_OR_RATE_LIMIT", 0) + 1
            )
            return None
        self._audit_bucket_count += 1

        states = self.store.states
        if pool_states_snapshot is not None and any(
            getattr(states.get(p), "block_number", 0) > signal.block_number
            for p in (signal.pool_cheap, signal.pool_expensive)
        ):
            states = {**self.store.states, **pool_states_snapshot}

        st_c = states.get(signal.pool_cheap)
        st_e = states.get(signal.pool_expensive)
        b_c = getattr(st_c, "block_number", signal.block_number)
        b_e = getattr(st_e, "block_number", signal.block_number)
        used_state_block = max(b_c, b_e, signal.block_number)

        _ws = self.local_state_store.windows if self.local_state_store is not None else {}
        _mb = tuple(
            getattr(_ws.get(canonical_pool_key(p)), "revision", -1) for p in (signal.pool_cheap, signal.pool_expensive)
        )
        _fp = tuple(
            None if s is None else (s.reserve0, s.reserve1, s.sqrt_price_x96, s.liquidity, s.tick, s.block_number)
            for s in (st_c, st_e)
        ) + (_mb,)
        _dk = (min(signal.pool_cheap, signal.pool_expensive), max(signal.pool_cheap, signal.pool_expensive),
               signal.block_number)
        if self._local2_last_quoted.get(_dk) == _fp:
            self.stats.local2_no_estimate_by_reason["DEDUP_UNCHANGED_STATE"] = (
                self.stats.local2_no_estimate_by_reason.get("DEDUP_UNCHANGED_STATE", 0) + 1
            )
            return None

        win_c_lookup = _ws.get(canonical_pool_key(signal.pool_cheap))
        win_e_lookup = _ws.get(canonical_pool_key(signal.pool_expensive))
        for side, meta, win in (("cheap", meta_cheap, win_c_lookup), ("expensive", meta_expensive, win_e_lookup)):
            if self._is_v3_onchain_fee_pool(meta):
                if win is not None and win.initialized:
                    if win.onchain_fee_pips is None:
                        self.stats.local2_untrusted_by_reason["V3_ONCHAIN_FEE_READ_FAILED"] = (
                            self.stats.local2_untrusted_by_reason.get("V3_ONCHAIN_FEE_READ_FAILED", 0) + 1
                        )
                        self._request_window_async(meta_cheap, signal.block_number)
                        self._request_window_async(meta_expensive, signal.block_number)
                        return None
                    if self.config.v3_onchain_fee_max_age_s > 0:
                        now_ns = time.monotonic_ns()
                        last_conf = win.fee_last_confirmed_monotonic_ns
                        if last_conf is None or (now_ns - last_conf) > int(self.config.v3_onchain_fee_max_age_s * 1e9):
                            self.stats.local2_untrusted_by_reason["V3_ONCHAIN_FEE_STALE"] = (
                                self.stats.local2_untrusted_by_reason.get("V3_ONCHAIN_FEE_STALE", 0) + 1
                            )
                            self._request_window_async(meta_cheap, signal.block_number, force=(meta_cheap == meta))
                            self._request_window_async(meta_expensive, signal.block_number, force=(meta_expensive == meta))
                            return None

        t0_cpu = time.perf_counter_ns()
        from tools.shadow.local_quote import local_prescreen_estimate
        try:
            res = local_prescreen_estimate(
                signal=signal,
                pool_meta_cheap=meta_cheap,
                pool_meta_expensive=meta_expensive,
                pool_states=states,
                local_windows=(self.local_state_store.windows if self.local_state_store else {}),
                eth_price_usd=self.config.eth_price_usd,
                flashloan_cap_wei_by_asset=self.config.flashloan_caps_wei,
                v2_fee_table=self.config.v2_fee_table,
                tax_probe_cache=self.config.tax_probe_cache,
                base_fee_wei=self.config.base_fee_wei,
                median_gas_used=self.config.median_gas_used or DEFAULT_MEDIAN_GAS_USED,
                min_net_profit_usd=self.config.min_net_profit_usd,
                prune_directions=self.config.local_prescreen_prune_directions,
                unsupported_v3_variants=self.config.unsupported_v3_variants,
                word_boundary_steps=(self.config.local2_word_boundary_steps == "on"),
            )
        except Exception:
            logger.exception("local2 estimate failed")
            self.stats.local2_no_estimate_by_reason["ESTIMATE_EXCEPTION"] = (
                self.stats.local2_no_estimate_by_reason.get("ESTIMATE_EXCEPTION", 0) + 1
            )
            return None
        t_cpu_ms = (time.perf_counter_ns() - t0_cpu) / 1e6
        self._audit_bucket_cpu_ms += t_cpu_ms

        if not res.ok and "STATE_RANGE_INCOMPLETE" in (res.reason or ""):
            self._force_window_refresh(meta_cheap)
            self._force_window_refresh(meta_expensive)
        self._request_window_async(meta_cheap, signal.block_number)
        self._request_window_async(meta_expensive, signal.block_number)

        if not res.ok:
            reason = res.reason
            is_uninit = "NOT_INITIALIZED" in reason or "NO_LOCAL_TICK_WINDOW" in reason
            if is_uninit:
                c_pool = signal.pool_cheap.lower()
                e_pool = signal.pool_expensive.lower()
                if (c_pool in self._eager_bootstrap_pools or e_pool in self._eager_bootstrap_pools) and self.stats.eager_bootstrap_completed_at is None:
                    reason = "not_bootstrapped"
            self.stats.local2_no_estimate_by_reason[reason] = self.stats.local2_no_estimate_by_reason.get(reason, 0) + 1
            return None

        # Trustworthiness checks
        win_c_lookup = self.local_state_store.windows.get(canonical_pool_key(signal.pool_cheap)) if self.local_state_store else None
        win_e_lookup = self.local_state_store.windows.get(canonical_pool_key(signal.pool_expensive)) if self.local_state_store else None
        for side, meta, win in (("cheap", meta_cheap, win_c_lookup), ("expensive", meta_expensive, win_e_lookup)):
            if self._is_v3_onchain_fee_pool(meta):
                if win is None or not win.initialized or win.onchain_fee_pips is None:
                    self.stats.local2_untrusted_by_reason["V3_ONCHAIN_FEE_READ_FAILED"] = (
                        self.stats.local2_untrusted_by_reason.get("V3_ONCHAIN_FEE_READ_FAILED", 0) + 1
                    )
                    return None
            if self._is_slipstream_pool(meta):
                if win is None or not win.initialized or win.onchain_fee_pips is None:
                    reason = "SLIPSTREAM_UNTRUSTED"
                    self._record_slipstream_untrusted_reason(reason)
                    self.stats.local2_untrusted_by_reason[reason] = (
                        self.stats.local2_untrusted_by_reason.get(reason, 0) + 1
                    )
                    return None

        is_partial_grid_interior_trusted = False
        if res.partial_grid_reason is not None:
            is_trusted = False
            if getattr(self.config, "local2_partial_grid_policy", "interior") == "interior":
                from tools.shadow.local_quote import is_partial_grid_interior
                is_trusted = is_partial_grid_interior(res)
            if not is_trusted:
                self.stats.local2_untrusted_by_reason["PARTIAL_GRID"] = self.stats.local2_untrusted_by_reason.get("PARTIAL_GRID", 0) + 1
                return None
            is_partial_grid_interior_trusted = True
            self.stats.local2_partial_grid_interior_trusted += 1
        if self.config.prescreen_max_window_age_s > 0:
            ages = [a for a in (res.window_age_s_cheap, res.window_age_s_expensive) if a is not None]
            if ages and max(ages) > self.config.prescreen_max_window_age_s:
                self.stats.local2_untrusted_by_reason["WINDOW_STALE"] = self.stats.local2_untrusted_by_reason.get("WINDOW_STALE", 0) + 1
                self._force_window_refresh(meta_cheap)
                self._force_window_refresh(meta_expensive)
                return None
        if res.best_net_usd is None or not math.isfinite(res.best_net_usd):
            self.stats.local2_untrusted_by_reason["NONFINITE_NET"] = self.stats.local2_untrusted_by_reason.get("NONFINITE_NET", 0) + 1
            return None

        # Profit threshold check
        if res.best_net_usd < self.config.min_net_profit_usd:
            self.stats.local2_below_min_net_profit += 1
            return None

        # Construct QuoteResult
        quote = res.best_quote
        if quote is None:
            eval_pt = res.grid_evals.get((res.best_dir, res.best_size))
            leg1_out = eval_pt[1] if eval_pt else 0
            leg2_out = eval_pt[2] if eval_pt else 0
            from tools.radar_full_scanner import USDC_ADDR, USDG_ADDR, WETH_ADDR
            tok_quote = USDG_ADDR if USDG_ADDR in signal.pair else USDC_ADDR if USDC_ADDR in signal.pair else WETH_ADDR
            tok_base = signal.pair[0] if signal.pair[1] == tok_quote else signal.pair[1]
            quote = QuoteResult(
                ok=True,
                reason="OK",
                size_quote_units=res.best_size,
                direction=res.best_dir,
                leg1_out=leg1_out,
                leg2_out=leg2_out,
                gross_profit_quote_units=res.best_gross,
                tok_quote=tok_quote,
                tok_base=tok_base,
                tok_quote_decimals=6 if tok_quote != WETH_ADDR else 18,
            )

        w_ages = []
        if res.window_last_refresh_block_cheap is not None:
            w_ages.append(max(0, signal.block_number - res.window_last_refresh_block_cheap))
        if res.window_last_refresh_block_expensive is not None:
            w_ages.append(max(0, signal.block_number - res.window_last_refresh_block_expensive))
        local_window_age_blocks = max(w_ages) if w_ages else 0

        rec_extra = dict(record_extra)
        rec_extra["quote_source"] = "local2"
        rec_extra["local_window_age_blocks"] = local_window_age_blocks
        rec_extra["local_estimate_cpu_ms"] = t_cpu_ms
        rec_extra["trigger_block"] = signal.block_number
        rec_extra["state_block_cheap"] = b_c
        rec_extra["state_block_expensive"] = b_e
        if is_partial_grid_interior_trusted:
            rec_extra["local2_partial_grid_interior"] = True
        if used_state_block > signal.block_number:
            rec_extra["quote_block_number_used"] = used_state_block

        # R20-RAMSES-FEE: mark fee_source_* as onchain_fee() / fee_event when dynamic on-chain fee was used
        if self._is_v3_onchain_fee_pool(meta_cheap) and win_c_lookup is not None and win_c_lookup.onchain_fee_pips is not None:
            rec_extra["fee_source_cheap"] = getattr(win_c_lookup, "fee_source", "onchain_fee()")
            rec_extra["fee_bps_cheap"] = int(win_c_lookup.onchain_fee_pips / 100.0)
        if self._is_v3_onchain_fee_pool(meta_expensive) and win_e_lookup is not None and win_e_lookup.onchain_fee_pips is not None:
            rec_extra["fee_source_expensive"] = getattr(win_e_lookup, "fee_source", "onchain_fee()")
            rec_extra["fee_bps_expensive"] = int(win_e_lookup.onchain_fee_pips / 100.0)

        # R20-SLIPSTREAM-FEE: mark fee_source_* as slipstream_dyn when dynamic fee was used
        if self._is_slipstream_pool(meta_cheap) and win_c_lookup is not None and win_c_lookup.onchain_fee_pips is not None:
            rec_extra["fee_source_cheap"] = "slipstream_dyn"
            rec_extra["fee_bps_cheap"] = int(win_c_lookup.onchain_fee_pips / 100.0)
        if self._is_slipstream_pool(meta_expensive) and win_e_lookup is not None and win_e_lookup.onchain_fee_pips is not None:
            rec_extra["fee_source_expensive"] = "slipstream_dyn"
            rec_extra["fee_bps_expensive"] = int(win_e_lookup.onchain_fee_pips / 100.0)

        order = self._finalize_quote_result(
            signal=signal,
            meta_cheap=meta_cheap,
            meta_expensive=meta_expensive,
            detected_at=detected_at,
            quote=quote,
            local_quote_latency_ms=res.latency_ms,
            lag_blocks_at_signal=lag_blocks_at_signal,
            lag_blocks_at_quote=lag_at_quote_gate,
            quote_started_at_utc=detected_at,
            record_extra=rec_extra,
            lag_at_signal_raw=lag_at_signal_raw,
            lag_at_quote_raw=self._compute_lag_raw(signal.block_number),
            defer_on_order=defer_on_order,
        )
        if order is not None:
            self._local2_last_quoted[_dk] = _fp
            if len(self._local2_last_quoted) > 4096:
                for _k in [k for k in self._local2_last_quoted if k[2] < signal.block_number - 8]:
                    self._local2_last_quoted.pop(_k, None)
            self.stats.local2_orders_emitted += 1
            if self.config.local2_verify_sample_pct > 0 and self._quote_queue is not None:
                est_cu = CU_WEIGHTS.get("eth_call", 26)
                if self.config.cu_budget is None or self.stats.cu_used + est_cu <= self.config.cu_budget:
                    if self._prescreen_rng.random() * 100.0 < self.config.local2_verify_sample_pct:
                        block_hash = log.get("blockHash") or ""
                        verify_job = _QuoteJob(
                            signal=signal,
                            meta_cheap=meta_cheap,
                            meta_expensive=meta_expensive,
                            block_hash=block_hash,
                            detected_at=detected_at,
                            est_cu=est_cu,
                            lag_blocks_at_signal=lag_blocks_at_signal,
                            lag_at_signal_raw=lag_at_signal_raw,
                            fee_bps_cheap=rec_extra.get("fee_bps_cheap", 0),
                            fee_bps_expensive=rec_extra.get("fee_bps_expensive", 0),
                            record_extra=dict(rec_extra),
                        )
                        verify_job.is_local2_verify = True
                        verify_job.local_net_usd = order.est_net_profit_usd
                        order_id = getattr(order, "order_id", None) or (
                            f"{signal.block_number}:{rec_extra.get('signal_log_index')}:{signal.pool_cheap[-8:]}:{signal.pool_expensive[-8:]}")
                        verify_job.order_id = order_id
                        try:
                            if hasattr(self._quote_queue, "offer"):
                                self._quote_queue.offer(("local2_verify", order_id), -1.0, verify_job)
                            else:
                                self._quote_queue.put_nowait(verify_job)
                        except queue.Full:
                            pass
        return order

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
            job.dequeued_at_utc = time.time()  # R20-QSCHED: this task's own dequeue stamp
            feed_head_now = self._current_feed_head()
            # R20-S3FIX: raw lag carried back to the caller thread (which counts it);
            # the gating/stored lag is the raw value truncated at 0.
            lag_raw_dequeue = (feed_head_now - job.signal.block_number) if feed_head_now is not None else None
            lag_at_dequeue = None if lag_raw_dequeue is None else max(0, lag_raw_dequeue)
            if lag_at_dequeue is not None and lag_at_dequeue > self.config.max_quote_lag_blocks:
                enqueued_m = time.monotonic()
                self._quote_results.put(("STALE", job, lag_at_dequeue, enqueued_m))
                self._schedule_quote_result_wakeup()
                continue
            job.quote_started_at_utc = time.time()
            if self._obs_s8:
                self._rl_wait_reset()  # R20-S8: observation only
            try:
                quote = quote_signal(
                    client=self.client, signal=job.signal,
                    pool_meta_cheap=job.meta_cheap, pool_meta_expensive=job.meta_expensive,
                    fee_bps_cheap=job.fee_bps_cheap, fee_bps_expensive=job.fee_bps_expensive,
                    eth_price_usd=self.config.eth_price_usd, block_hash=job.block_hash,
                    block_number=job.signal.block_number, block_ref_mode=self.config.quote_block_ref_mode,
                    flashloan_cap_wei_by_asset=self.config.flashloan_caps_wei,
                )
            except Exception as e:  # a worker thread must never crash silently or take the process down
                quote = QuoteResult(ok=False, reason=f"ETH_CALL_FAILED:QUOTE_WORKER_EXCEPTION_{type(e).__name__}")
            if self._obs_s8:
                job.rate_limit_wait_ms = self._rl_wait_read()  # R20-S8: set before the hand-off below
            enqueued_m = time.monotonic()
            self._quote_results.put(("QUOTED", job, quote, lag_at_dequeue, lag_raw_dequeue, enqueued_m))
            self._schedule_quote_result_wakeup()

    def _rl_wait_reset(self) -> None:
        """R20-S8: zero this thread's accumulated rate-limiter wait (no-op for clients without a limiter)."""
        fn = getattr(self.client, "reset_thread_rate_limit_wait", None)
        if callable(fn):
            try:
                fn()
            except Exception:  # noqa: BLE001 -- observation only
                pass

    def _rl_wait_read(self) -> Optional[float]:
        """R20-S8: this thread's accumulated rate-limiter wait in ms since the last reset; None when the client has
        no limiter / cannot tell."""
        fn = getattr(self.client, "thread_rate_limit_wait_ms", None)
        if not callable(fn):
            return None
        try:
            v = fn()
        except Exception:  # noqa: BLE001 -- observation only
            return None
        return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None

    def _prescreen_estimate(
        self, signal: Any, meta_cheap: Dict[str, Any], meta_expensive: Dict[str, Any],
    ) -> Optional[Dict[str, Any]]:
        """R20-LPON-FIX: never raises. An exception inside the estimate (or its bootstrap enqueue) is counted
        (prescreen_estimate_errors) and answered with a not-ok result `ESTIMATE_EXCEPTION`: on mode then passes the
        signal (UNTRUSTED:ESTIMATE_EXCEPTION), audit mode records one row with that local_reason and carries on."""
        try:
            return self._prescreen_estimate_impl(signal, meta_cheap, meta_expensive)
        except Exception:  # noqa: BLE001
            logger.exception("local prescreen estimate failed -- signal passed (fail-open)")
            self.prescreen_stats.prescreen_estimate_errors += 1
            return {"ok": False, "reason": "ESTIMATE_EXCEPTION", "latency_ms": 0.0}

    def _prescreen_estimate_impl(
        self, signal: Any, meta_cheap: Dict[str, Any], meta_expensive: Dict[str, Any],
    ) -> Optional[Dict[str, Any]]:
        """R20-LPAUDIT (caller thread, audit mode only): the local two-direction
        estimate for ONE signal that is really being quoted. Rate-limited to
        config.local_audit_max_per_sec per wall-clock second (the excess is
        counted and skipped -- no estimate, no audit row); its own CPU time is
        accumulated in prescreen_stats. Also asks for (non-blocking) window
        bootstrap/age-refresh of the signal's V3/V4 pools. Returns the result
        dict, or None when skipped."""
        ps = self.prescreen_stats
        now_s = int(self._audit_clock())
        if now_s != self._audit_bucket_sec:
            self._audit_bucket_sec = now_s
            self._audit_bucket_count = 0
        if now_s != self._audit_bucket_sec_cpu:
            self._audit_bucket_sec_cpu = now_s
            self._audit_bucket_cpu_ms = 0.0
        if self._audit_bucket_count >= max(0, int(self.config.local_audit_max_per_sec)):
            ps.estimates_skipped_rate_limit += 1
            return None
        budget = float(self.config.local_audit_max_cpu_ms_per_sec)
        if budget > 0 and self._audit_bucket_cpu_ms >= budget:
            ps.estimates_skipped_cpu_budget += 1
            return None
        self._audit_bucket_count += 1
        t0 = time.perf_counter_ns()
        from tools.shadow.local_quote import local_prescreen_estimate
        res = local_prescreen_estimate(
            signal=signal, pool_meta_cheap=meta_cheap, pool_meta_expensive=meta_expensive,
            pool_states=self.store.states,
            local_windows=(self.local_state_store.windows if self.local_state_store else {}),
            eth_price_usd=self.config.eth_price_usd, flashloan_cap_wei_by_asset=self.config.flashloan_caps_wei,
            v2_fee_table=self.config.v2_fee_table, tax_probe_cache=self.config.tax_probe_cache,
            base_fee_wei=self.config.base_fee_wei, median_gas_used=self.config.median_gas_used,
            min_net_profit_usd=self.config.min_net_profit_usd,
            prune_directions=self.config.local_prescreen_prune_directions,
            unsupported_v3_variants=self.config.unsupported_v3_variants,  # R20-LQ2
            word_boundary_steps=(self.config.local2_word_boundary_steps == "on"),
        )
        data = res.to_dict()
        # Bootstrap (first use / failed) AND age-based refresh, both enqueue-only.
        if not res.ok and "STATE_RANGE_INCOMPLETE" in (res.reason or ""):
            self._force_window_refresh(meta_cheap)
            self._force_window_refresh(meta_expensive)
        self._ensure_local_window(meta_cheap, signal.block_number)
        self._ensure_local_window(meta_expensive, signal.block_number)
        cpu_ms = (time.perf_counter_ns() - t0) / 1e6
        ps.estimates_done += 1
        ps.estimate_cpu_ms_total += cpu_ms
        self._audit_bucket_cpu_ms += cpu_ms
        ps.estimate_cpu_ms_max = max(ps.estimate_cpu_ms_max, cpu_ms)
        if res.ok:
            ps.estimates_ok += 1
        else:
            bucket = ":".join(res.reason.split(":")[:2])[:80]
            ps.estimate_reasons[bucket] = ps.estimate_reasons.get(bucket, 0) + 1
        data["estimate_cpu_ms"] = cpu_ms
        return data

    def _local_prescreen_summary(self) -> Dict[str, Any]:
        """Audit-mode-only block of stats_summary()/stats snapshots."""
        ps = self.prescreen_stats
        d = asdict(ps)
        d["estimate_cpu_ms_mean"] = (ps.estimate_cpu_ms_total / ps.estimates_done) if ps.estimates_done else 0.0
        w = self._local_audit_writer
        d["audit_writer"] = w.stats() if w is not None else dict(self._final_audit_writer_stats or {})
        d["audit_rows_dropped"] = d["audit_writer"].get("rows_dropped", 0)
        d["audit_write_errors"] = d["audit_writer"].get("write_errors", 0)
        st = self.local_state_store
        if st is not None:
            d["store"] = {
                "windows": len(st.windows),
                "windows_initialized": sum(1 for x in st.windows.values() if x.initialized),
                "mint_burn_applied": st.mint_burn_applied,
                "mint_burn_skipped_stale_block": st.mint_burn_skipped_stale_block,
                "mint_burn_skipped_duplicate": st.mint_burn_skipped_duplicate,
                "mint_burn_skipped_unpinned": st.mint_burn_skipped_unpinned,
                "mint_burn_skipped_no_block": st.mint_burn_skipped_no_block,
                "mint_burn_liquidity_already_in_state": st.mint_burn_liquidity_already_in_state,
            }
        with self._bootstrap_lock:
            d["bootstrap_requests_issued"] = self._bootstrap_issued
        # R20-LBATCH
        d["bootstrap_mode"] = self.config.local_bootstrap_mode
        jc = sorted(self._bootstrap_job_calls)
        d["bootstrap_job_requests_p50"] = _percentile_sorted(jc, 50.0)
        d["bootstrap_job_requests_p99"] = _percentile_sorted(jc, 99.0)
        d["bootstrap_jobs_measured"] = len(jc)
        d["multicall_subcalls_total"] = ps.multicall_subcalls
        d["multicall_subcall_failures_total"] = ps.multicall_subcall_failures
        d["config"] = {
            "local_prescreen": self.config.local_prescreen,
            "max_per_sec": self.config.local_audit_max_per_sec,
            "max_rows": self.config.local_audit_max_rows,
            "state_refresh_seconds": self.config.local_state_refresh_seconds,
            "bootstrap_request_cap": self.config.local_bootstrap_request_cap,
            "bootstrap_workers": self.config.local_bootstrap_workers,
            "bootstrap_cooldown_seconds": self.config.local_bootstrap_cooldown_seconds,
            "bootstrap_max_pin_age_blocks": self.config.local_bootstrap_max_pin_age_blocks,
            "bootstrap_queue_max": self.config.local_bootstrap_queue_max,
            "bootstrap_mode": self.config.local_bootstrap_mode,
            "bootstrap_multicall_max_subcalls": self.config.local_bootstrap_multicall_max_subcalls,
            "bootstrap_cooldown_jitter": self.config.local_bootstrap_cooldown_jitter,
            "max_cpu_ms_per_sec": self.config.local_audit_max_cpu_ms_per_sec,
            "refresh_jitter": self.config.local_state_refresh_jitter,
            "half_width_words": self.config.local_state_half_width_words,
            "prescreen_m_abs_usd": self.config.prescreen_m_abs_usd,
            "prescreen_m_bps": self.config.prescreen_m_bps,
            "prescreen_hooked_v4": self.config.prescreen_hooked_v4,
            "prescreen_holdout_pct": self.config.prescreen_holdout_pct,
            "prescreen_drop_sample_pct": self.config.prescreen_drop_sample_pct,
            "prescreen_seed": self.config.prescreen_seed,
            # R20-LPON-FIX2: analyze_local_audit reads these (same-block later-swap flags / clean G2 are only
            # trustworthy under async quoting)
            "async_quoting": self.config.async_quoting,
            "quote_scheduler": self.config.quote_scheduler,
            "prescreen_max_window_age_s": self.config.prescreen_max_window_age_s,
            # R20-S8: the pre-registered trading threshold (also run_summary top level when S8 is on)
            "min_net_profit_usd": self.config.min_net_profit_usd,
            # R20-LQ2
            "unsupported_v3_variants": (
                None if self.config.unsupported_v3_variants is None else {
                    "factories": len(self.config.unsupported_v3_variants.factories),
                    "pools": len(self.config.unsupported_v3_variants.pools),
                }),
        }
        d["swap_position_pools_tracked"] = len(self._swap_positions)  # R20-LQ2
        d["mode"] = self.config.local_prescreen
        d["signals_dropped_local_prescreen"] = self.stats.signals_dropped_local_prescreen
        d["signals_dropped_local_prescreen_by_type"] = dict(self.stats.signals_dropped_local_prescreen_by_type)
        d["signals_dropped_local_prescreen_by_reason"] = dict(self.stats.signals_dropped_local_prescreen_by_reason)
        d["signals_dropped_local_prescreen_by_hour"] = dict(self.stats.signals_dropped_local_prescreen_by_hour)
        return d

    def _write_local_audit_row(self, *args: Any, **kwargs: Any) -> None:
        """R20-LPON-FIX: an audit-row bug must never reach handle_log / pump_quote_results (the row is lost and
        counted in prescreen_estimate_errors; the order flow is untouched)."""
        try:
            self._write_local_audit_row_impl(*args, **kwargs)
        except Exception:  # noqa: BLE001
            logger.exception("local audit row failed -- row lost")
            self.prescreen_stats.prescreen_estimate_errors += 1

    def _write_local_audit_row_impl(
        self,
        job: Optional[_QuoteJob] = None,
        quote: Any = None,
        signal: Any = None,
        meta_cheap: Optional[Dict[str, Any]] = None,
        meta_expensive: Optional[Dict[str, Any]] = None,
        record_extra: Optional[Dict[str, Any]] = None,
        local_prescreen_data: Optional[Dict[str, Any]] = None,
    ) -> None:
        """R20-LPAUDIT: one comparison row per really-quoted signal, via the
        background writer. The local side is compared at the SAME (direction,
        size) point the on-chain quoter chose; when that point is not
        available locally the reason is recorded and the delta is left empty
        -- never substituted by some other local point."""
        if self._local_audit_writer is None:
            return
        sig = job.signal if job is not None else signal
        mc = job.meta_cheap if job is not None else meta_cheap
        me = job.meta_expensive if job is not None else meta_expensive
        re = job.record_extra if job is not None else (record_extra or {})
        ldata = job.local_prescreen_data if job is not None else local_prescreen_data
        if sig is None or mc is None or me is None:
            return
        if ldata is None:
            self.prescreen_stats.rows_without_estimate += 1
            return

        from tools.shadow.quote import lookup_cached_tax_status
        from tools.shadow.sizing import quote_units_to_usd
        eth_px = self.config.eth_price_usd
        signal_key = f"{sig.pool_cheap}:{sig.pool_expensive}:{sig.block_number}:{re.get('signal_log_index', '')}"
        venue_c = "v4" if mc.get("is_v4") else "v3" if mc.get("is_v3") else "v2"
        venue_e = "v4" if me.get("is_v4") else "v3" if me.get("is_v3") else "v2"
        is_hooked = bool(
            (mc.get("is_v4") and v4_hooks_nonzero(mc)) or (me.get("is_v4") and v4_hooks_nonzero(me))
        )

        onchain_ok = bool(quote.ok) if quote is not None else False
        onchain_reason = "OK" if onchain_ok else (quote.reason if quote is not None else "NO_QUOTE")
        g = (lambda a: getattr(quote, a, None) if onchain_ok else None)
        onchain_dir, onchain_size = g("direction"), g("size_quote_units")
        onchain_leg1, onchain_leg2, onchain_gross = g("leg1_out"), g("leg2_out"), g("gross_profit_quote_units")
        decimals = getattr(quote, "tok_quote_decimals", 18) if quote is not None else 18
        tok_quote = getattr(quote, "tok_quote", "") if quote is not None else ""
        onchain_gross_usd = onchain_size_usd = onchain_net_usd = None
        onchain_net_reason = "ONCHAIN_NOT_OK"
        if onchain_ok and onchain_gross is not None:
            onchain_gross_usd = quote_units_to_usd(onchain_gross, decimals, tok_quote, eth_px)
            onchain_size_usd = quote_units_to_usd(onchain_size, decimals, tok_quote, eth_px)
            if self.config.base_fee_wei is None:
                onchain_net_reason = "MISSING_BASE_FEE"
            else:
                tax_res = lookup_cached_tax_status(
                    persistent_cache=self.config.tax_probe_cache, tok_base=getattr(quote, "tok_base", ""),
                    pool_meta_cheap=mc, pool_meta_expensive=me,
                    pool_addr_cheap=sig.pool_cheap, pool_addr_expensive=sig.pool_expensive,
                )
                tax_deficit = tax_res.total_deficit_bps if tax_res.status == "KNOWN" else 0.0
                tax_cost = onchain_size_usd * (tax_deficit / 10000.0) if onchain_size_usd is not None else 0.0
                net_res = compute_net_profit_usd(
                    quote=quote, eth_price_usd=eth_px, base_fee_wei=self.config.base_fee_wei,
                    flashloan_cap_wei_by_asset=self.config.flashloan_caps_wei,
                    tax_cost_usd=tax_cost, median_gas_used=self.config.median_gas_used or DEFAULT_MEDIAN_GAS_USED,
                )
                onchain_net_usd = net_res.net_profit_usd if net_res.ok else None
                onchain_net_reason = "OK" if net_res.ok else net_res.reason

        # Local value at the on-chain (direction, size) point.
        pt_reason = "OK"
        pt_gross = pt_leg1 = pt_leg2 = None
        if not onchain_ok:
            pt_reason = "ONCHAIN_NOT_OK"
        elif not ldata.get("ok"):
            pt_reason = "LOCAL_NOT_OK"
        elif onchain_dir not in (1, 2) or not onchain_size:
            pt_reason = "ONCHAIN_POINT_MISSING"
        else:
            ev = (ldata.get("grid_evals") or {}).get((onchain_dir, onchain_size))
            if ev is None:
                pt_reason = "ONCHAIN_POINT_NOT_IN_LOCAL_GRID"
            elif ev[0] is None:
                pt_reason = f"LOCAL_POINT_FAILED:{ev[3]}"
            else:
                pt_gross, pt_leg1, pt_leg2 = ev[0], ev[1], ev[2]
        delta_gross_usd = delta_gross_bps = None
        if pt_reason == "OK" and onchain_gross is not None:
            loc_usd = quote_units_to_usd(pt_gross, decimals, tok_quote, eth_px)
            if loc_usd is not None and onchain_gross_usd is not None:
                delta_gross_usd = abs(onchain_gross_usd - loc_usd)
                if onchain_size_usd and onchain_size_usd > 0:
                    delta_gross_bps = delta_gross_usd / onchain_size_usd * 10000.0

        # R20-LQ2: per-leg detail at the on-chain (dir, size) point (else at the local best point; `leg_info_point`
        # says which): ticks crossed and the fee_pips the local math really used (None = unavailable / V2 ticks).
        grid_leg_info = ldata.get("grid_leg_info") or {}
        leg_info_point: Optional[str] = None
        leg_info: Dict[str, Any] = {}
        if pt_reason == "OK" and (onchain_dir, onchain_size) in grid_leg_info:
            leg_info, leg_info_point = grid_leg_info[(onchain_dir, onchain_size)], "onchain"
        elif ldata.get("best_dir") is not None and (ldata.get("best_dir"), ldata.get("best_size")) in grid_leg_info:
            leg_info = grid_leg_info[(ldata.get("best_dir"), ldata.get("best_size"))]
            leg_info_point = "local_best"
        sig_li = re.get("signal_log_index")
        if not isinstance(sig_li, int):
            sig_li = None

        local_size_usd = ldata.get("best_size_usd")
        row = {
            "signal_key": signal_key,
            "pool_cheap": sig.pool_cheap, "pool_expensive": sig.pool_expensive,
            "pool_type": f"{venue_c}/{venue_e}", "venue_cheap": venue_c, "venue_expensive": venue_e,
            "is_hooked": is_hooked,
            # R20-LQ2: the signal's own (block, logIndex) and whether, by the time this row is written, either leg's pool
            # was seen swapping LATER in that same block (None = cannot tell). On-chain quotes read END-of-block
            # state, the local estimate stops at the signal log: such rows carry non-model error (SQ5 section 1).
            "signal_block": sig.block_number, "signal_log_index": sig_li,
            "later_same_block_swap_cheap": self.later_same_block_swap(sig.pool_cheap, sig.block_number, sig_li),
            "later_same_block_swap_expensive": self.later_same_block_swap(sig.pool_expensive, sig.block_number, sig_li),
            "ticks_crossed_leg1": leg_info.get("ticks_crossed_leg1"),
            "ticks_crossed_leg2": leg_info.get("ticks_crossed_leg2"),
            "fee_pips_leg1": leg_info.get("fee_pips_leg1"), "fee_pips_leg2": leg_info.get("fee_pips_leg2"),
            "leg_info_point": leg_info_point,
            "window_n_ticks_cheap": ldata.get("window_n_ticks_cheap"),
            "window_n_ticks_expensive": ldata.get("window_n_ticks_expensive"),
            # R20-LPON-FIX2: the on-mode decision input analyze replays (None = grid fully judged / not applicable)
            "local_partial_grid_reason": ldata.get("partial_grid_reason"),
            "local_ok": bool(ldata.get("ok")), "local_reason": ldata.get("reason", ""),
            "local_latency_ms": ldata.get("latency_ms", 0.0),
            "estimate_cpu_ms": ldata.get("estimate_cpu_ms"),
            "local_block_cheap": ldata.get("block_cheap"), "local_block_expensive": ldata.get("block_expensive"),
            "onchain_block": sig.block_number,
            "tax_status": ldata.get("tax_status", "UNKNOWN"),
            # window provenance at estimate time
            "window_last_refresh_block_cheap": ldata.get("window_last_refresh_block_cheap"),
            "window_last_refresh_block_expensive": ldata.get("window_last_refresh_block_expensive"),
            "window_age_s_cheap": ldata.get("window_age_s_cheap"),
            "window_age_s_expensive": ldata.get("window_age_s_expensive"),
            "window_pinned_cheap": ldata.get("window_pinned_cheap"),
            "window_pinned_expensive": ldata.get("window_pinned_expensive"),
            # size_usd: the LOCAL best size (what a local decision's margin is scaled by);
            # falls back to the on-chain size when the local estimate produced none.
            "size_usd": local_size_usd if local_size_usd is not None else onchain_size_usd,
            "local_best_size_usd": local_size_usd, "onchain_size_usd": onchain_size_usd,
        }
        for k in ("dir1_size", "dir1_size_usd", "dir1_amount_out", "dir1_gross", "dir1_gross_usd", "dir1_net_usd",
                  "dir2_size", "dir2_size_usd", "dir2_amount_out", "dir2_gross", "dir2_gross_usd", "dir2_net_usd",
                  "best_dir", "best_size", "best_gross", "best_gross_usd", "best_net_usd"):
            row[f"local_{k}"] = ldata.get(k)
        row.update({
            "onchain_ok": onchain_ok, "onchain_reason": onchain_reason,
            "onchain_direction": onchain_dir, "onchain_size": onchain_size,
            "onchain_leg1_out": onchain_leg1, "onchain_leg2_out": onchain_leg2,
            "onchain_amount_out": onchain_leg2, "onchain_gross": onchain_gross,
            "onchain_gross_usd": onchain_gross_usd, "onchain_net_usd": onchain_net_usd,
            "onchain_net_reason": onchain_net_reason,
            # local value at the on-chain (dir, size) point
            "local_at_onchain_point_ok": pt_reason == "OK", "local_at_onchain_point_reason": pt_reason,
            "local_at_onchain_leg1_out": pt_leg1, "local_at_onchain_leg2_out": pt_leg2,
            "local_at_onchain_gross": pt_gross,
            "delta_gross_usd": delta_gross_usd, "delta_gross_bps": delta_gross_bps,
        })
        if self._on_mode or "decision" in ldata:
            row["decision"] = ldata.get("decision", "pass")
            row["holdout"] = bool(ldata.get("holdout", False))
            if self._on_mode:
                row["decision_reason"] = ldata.get("decision_reason")  # R20-LPON-FIX (on rows only)
            row["drop_sample_pct"] = self.config.prescreen_drop_sample_pct
        if self._local_audit_writer.write_row(row):
            self.prescreen_stats.rows_enqueued += 1

    def _write_local_audit_drop_row(self, *args: Any, **kwargs: Any) -> None:
        """R20-LPON-FIX2: never raises (the sampled drop row is lost and counted in prescreen_estimate_errors)."""
        try:
            self._write_local_audit_drop_row_impl(*args, **kwargs)
        except Exception:  # noqa: BLE001
            logger.exception("local audit drop row failed -- row lost")
            self.prescreen_stats.prescreen_estimate_errors += 1

    def _write_local_audit_drop_row_impl(
        self,
        signal: Any,
        meta_cheap: Dict[str, Any],
        meta_expensive: Dict[str, Any],
        local_prescreen_data: Optional[Dict[str, Any]],
        drop_reason: str,
        signal_log_index: Optional[int] = None,
    ) -> None:
        """R20-LPON: sample a dropped signal into local_audit.jsonl with decision=drop."""
        if self._local_audit_writer is None:
            return
        ldata = local_prescreen_data or {}
        signal_key = f"{signal.pool_cheap}:{signal.pool_expensive}:{signal.block_number}:"
        venue_c = "v4" if meta_cheap.get("is_v4") else "v3" if meta_cheap.get("is_v3") else "v2"
        venue_e = "v4" if meta_expensive.get("is_v4") else "v3" if meta_expensive.get("is_v3") else "v2"
        is_hooked = bool(
            (meta_cheap.get("is_v4") and v4_hooks_nonzero(meta_cheap))
            or (meta_expensive.get("is_v4") and v4_hooks_nonzero(meta_expensive))
        )
        local_size_usd = ldata.get("best_size_usd")
        row = {
            "signal_key": signal_key,
            "pool_cheap": signal.pool_cheap, "pool_expensive": signal.pool_expensive,
            "pool_type": f"{venue_c}/{venue_e}", "venue_cheap": venue_c, "venue_expensive": venue_e,
            "is_hooked": is_hooked,
            # R20-LQ2: a dropped signal is never quoted on-chain, so there is nothing to compare: later-swap flags None
            "signal_block": signal.block_number,
            "signal_log_index": signal_log_index if isinstance(signal_log_index, int) else None,
            "later_same_block_swap_cheap": None, "later_same_block_swap_expensive": None,
            "ticks_crossed_leg1": None, "ticks_crossed_leg2": None,
            "fee_pips_leg1": None, "fee_pips_leg2": None, "leg_info_point": None,
            "window_n_ticks_cheap": ldata.get("window_n_ticks_cheap"),
            "window_n_ticks_expensive": ldata.get("window_n_ticks_expensive"),
            # R20-LPON-FIX2: the on-mode decision input analyze replays (None = grid fully judged / not applicable)
            "local_partial_grid_reason": ldata.get("partial_grid_reason"),
            "local_ok": bool(ldata.get("ok")), "local_reason": ldata.get("reason", ""),
            "local_latency_ms": ldata.get("latency_ms", 0.0),
            "estimate_cpu_ms": ldata.get("estimate_cpu_ms"),
            "local_block_cheap": ldata.get("block_cheap"), "local_block_expensive": ldata.get("block_expensive"),
            "onchain_block": signal.block_number,
            "tax_status": ldata.get("tax_status", "UNKNOWN"),
            "window_last_refresh_block_cheap": ldata.get("window_last_refresh_block_cheap"),
            "window_last_refresh_block_expensive": ldata.get("window_last_refresh_block_expensive"),
            "window_age_s_cheap": ldata.get("window_age_s_cheap"),
            "window_age_s_expensive": ldata.get("window_age_s_expensive"),
            "window_pinned_cheap": ldata.get("window_pinned_cheap"),
            "window_pinned_expensive": ldata.get("window_pinned_expensive"),
            "size_usd": local_size_usd,
            "local_best_size_usd": local_size_usd, "onchain_size_usd": None,
        }
        for k in ("dir1_size", "dir1_size_usd", "dir1_amount_out", "dir1_gross", "dir1_gross_usd", "dir1_net_usd",
                  "dir2_size", "dir2_size_usd", "dir2_amount_out", "dir2_gross", "dir2_gross_usd", "dir2_net_usd",
                  "best_dir", "best_size", "best_gross", "best_gross_usd", "best_net_usd"):
            row[f"local_{k}"] = ldata.get(k)
        row.update({
            "onchain_ok": False, "onchain_reason": "DROPPED_LOCAL_PRESCREEN",
            "onchain_direction": None, "onchain_size": None,
            "onchain_leg1_out": None, "onchain_leg2_out": None,
            "onchain_amount_out": None, "onchain_gross": None,
            "onchain_gross_usd": None, "onchain_net_usd": None,
            "onchain_net_reason": drop_reason,
            "local_at_onchain_point_ok": False, "local_at_onchain_point_reason": "NOT_QUOTED",
            "local_at_onchain_leg1_out": None, "local_at_onchain_leg2_out": None,
            "local_at_onchain_gross": None,
            "delta_gross_usd": None, "delta_gross_bps": None,
            "decision": "drop",
            "holdout": False,
            "drop_sample_pct": self.config.prescreen_drop_sample_pct,
            "drop_reason": drop_reason,
        })
        if self._local_audit_writer.write_row(row):
            self.prescreen_stats.rows_enqueued += 1

    def pump_quote_results(self) -> List[ShadowOrder]:
        """R18-C2 (H2): drains every quote-worker result that has arrived
        since the last call, NON-BLOCKINGLY, and performs ALL of the
        resulting pipeline-state mutation (stats, ShadowOrder creation/
        writing, governor evaluation, closing-watch registration) here, on
        the CALLER's thread -- never on a worker thread. Safe to call from
        anywhere handle_log()/on_new_head() already run (both are
        single-threaded from this pipeline's point of view)."""
        orders: List[ShadowOrder] = []
        self.pump_bootstrap_results()
        if self._quote_results is None:
            return orders
        while True:
            try:
                item = self._quote_results.get_nowait()
            except queue.Empty:
                break
            now_m = time.monotonic()
            enqueued_m = None
            if item[0] == "STALE":
                if len(item) >= 4:
                    _, job, lag_at_dequeue, enqueued_m = item[:4]
                else:
                    _, job, lag_at_dequeue = item[:3]
                if enqueued_m is not None:
                    self._record_pickup_sample(max(0.0, (now_m - enqueued_m) * 1000.0))
                if getattr(job, "is_local2_verify", False):
                    self.stats.local2_verify_stale += 1
                    continue
                self._prescreen_pass_stale(job)  # R20-LPON-FIX2 (no-op outside on mode)
                self._count_stale_drop(
                    job.signal, job.meta_cheap, job.meta_expensive, job.lag_blocks_at_signal, lag_at_dequeue,
                    job.record_extra.get("ru_degrade_level_at_detection", 0),
                )
                continue
            if len(item) >= 6:
                _, job, quote, lag_at_dequeue, lag_raw_dequeue, enqueued_m = item[:6]
            else:
                _, job, quote, lag_at_dequeue, lag_raw_dequeue = item[:5]
            if enqueued_m is not None:
                self._record_pickup_sample(max(0.0, (now_m - enqueued_m) * 1000.0))
            if getattr(job, "is_local2_verify", False):
                self.stats.local2_verify_attempted += 1
                if not _quote_dropped_locally(quote):
                    self.stats.cu_used += job.est_cu
                    self._record_ru("eth_call")
                if not quote.ok or _quote_dropped_locally(quote):
                    self.stats.local2_verify_rpc_failed += 1
                rpc_net = None
                rpc_ok = quote.ok
                rpc_reason = quote.reason if not quote.ok else "OK"
                if quote.ok:
                    tax_res = lookup_cached_tax_status(
                        persistent_cache=self.config.tax_probe_cache, tok_base=quote.tok_base,
                        pool_meta_cheap=job.meta_cheap, pool_meta_expensive=job.meta_expensive,
                        pool_addr_cheap=job.signal.pool_cheap, pool_addr_expensive=job.signal.pool_expensive,
                    )
                    tax_cost_usd = 0.0
                    if tax_res.status == "KNOWN":
                        from tools.shadow.sizing import quote_units_to_usd
                        size_usd = quote_units_to_usd(quote.size_quote_units, quote.tok_quote_decimals, quote.tok_quote, self.config.eth_price_usd)
                        if size_usd is not None:
                            tax_cost_usd = size_usd * (tax_res.total_deficit_bps / 10000.0)
                    net = compute_net_profit_usd(
                        quote=quote, eth_price_usd=self.config.eth_price_usd, base_fee_wei=self.config.base_fee_wei,
                        flashloan_cap_wei_by_asset=self.config.flashloan_caps_wei,
                        tax_cost_usd=tax_cost_usd, median_gas_used=self.config.median_gas_used or DEFAULT_MEDIAN_GAS_USED,
                    )
                    if net.ok:
                        rpc_net = net.net_profit_usd
                    else:
                        rpc_reason = net.reason

                local_net = job.local_net_usd
                diff_usd = (local_net - rpc_net) if (local_net is not None and rpc_net is not None) else None
                sig_log_idx = job.record_extra.get("signal_log_index")
                later_swap = bool(
                    self.later_same_block_swap(job.signal.pool_cheap, job.signal.block_number, sig_log_idx)
                    or self.later_same_block_swap(job.signal.pool_expensive, job.signal.block_number, sig_log_idx)
                )
                if quote.ok and not _quote_dropped_locally(quote):
                    is_match = diff_usd is not None and abs(diff_usd) < 0.05
                    if is_match:
                        self.stats.local2_verify_match += 1
                    else:
                        self.stats.local2_verify_mismatch += 1
                vrow = {
                    "order_id": job.order_id,
                    "block_number": job.signal.block_number,
                    "signal_log_index": sig_log_idx,
                    "pool_cheap": job.signal.pool_cheap,
                    "pool_expensive": job.signal.pool_expensive,
                    "local_net_usd": local_net,
                    "rpc_net_usd": rpc_net,
                    "diff_usd": diff_usd,
                    "later_same_block_swap": later_swap,
                    "rpc_quote_ok": rpc_ok,
                    "rpc_quote_reason": rpc_reason,
                    "verified_at_utc": time.time(),
                }
                vpath = self._local2_verify_path or (self.writer.base_path.parent / "local2_verify.jsonl")
                try:
                    vpath.parent.mkdir(parents=True, exist_ok=True)
                    with open(vpath, "a", encoding="utf-8") as vfh:
                        vfh.write(json.dumps(vrow, sort_keys=True) + "\n")
                except Exception:
                    logger.exception("failed to write local2_verify.jsonl")
                continue
            if job.enqueued_at_utc is not None and job.dequeued_at_utc is not None:
                # R20-QSCHED: observation-only; both scheduler modes.
                job.record_extra["quote_queue_wait_ms"] = max(0.0, (job.dequeued_at_utc - job.enqueued_at_utc) * 1000.0)
            job.record_extra["coalesced_count"] = job.coalesced_count
            if not _quote_dropped_locally(quote):  # R20-RPS: dropped locally = never sent
                self.stats.cu_used += job.est_cu
                self._record_ru("eth_call")
                if self._obs_s8:
                    self._count_quote_attempt_by_type(job.signal, job.meta_cheap, job.meta_expensive)
            if self._obs_s8:
                job.record_extra["rate_limit_wait_ms"] = job.rate_limit_wait_ms
            if self._local_audit_writer is not None:
                self._write_local_audit_row(job=job, quote=quote)
            order = self._finalize_quote_result(
                signal=job.signal, meta_cheap=job.meta_cheap, meta_expensive=job.meta_expensive,
                detected_at=job.detected_at, quote=quote, local_quote_latency_ms=None,
                lag_blocks_at_signal=job.lag_blocks_at_signal, lag_blocks_at_quote=lag_at_dequeue,
                quote_started_at_utc=job.quote_started_at_utc, record_extra=job.record_extra,
                lag_at_signal_raw=job.lag_at_signal_raw, lag_at_quote_raw=lag_raw_dequeue,
            )
            if order is not None:
                orders.append(order)
        return orders

    def _finalize_quote_result(
        self, signal: Any, meta_cheap: Dict[str, Any], meta_expensive: Dict[str, Any], detected_at: float,
        quote: Any, local_quote_latency_ms: Optional[float],
        lag_blocks_at_signal: Optional[int], lag_blocks_at_quote: Optional[int],
        quote_started_at_utc: Optional[float] = None, record_extra: Optional[Dict[str, Any]] = None,
        lag_at_signal_raw: Optional[int] = None, lag_at_quote_raw: Optional[int] = None,
        defer_on_order: bool = False,
    ) -> Optional[ShadowOrder]:
        """The shared post-quote tail for BOTH the synchronous path
        (_try_signal calling quote_signal/local_quote_signal inline) and the
        async path (pump_quote_results, after a worker thread's eth_call
        result comes back) -- net-profit sizing, ShadowOrder construction,
        writing, governor evaluation, and closing-watch registration, in one
        place so the two paths cannot silently drift apart."""
        record_extra = record_extra or {}
        self._count_lag_raw(lag_at_signal_raw)
        self._count_lag_raw(lag_at_quote_raw)
        if not quote.ok:
            self.stats.quotes_failed += 1
            count_quote_fail_message(self.stats.quote_fail_messages, quote.reason)
            bucket = classify_quote_fail_reason(quote.reason)
            self.stats.quote_fail_reasons[bucket] = self.stats.quote_fail_reasons.get(bucket, 0) + 1
            return None
        self.stats.quotes_ok += 1

        if self.config.base_fee_wei is None:
            return None  # cannot price gas in USD without a base-fee input; skip rather than fabricate

        # R18-C4 (M1): ZERO-RPC cache-only tax lookup -- see
        # quote.lookup_cached_tax_status's docstring. A miss on either leg
        # (tax_status=="UNKNOWN") deliberately passes tax_cost_usd=0.0 into
        # compute_net_profit_usd (an UNKNOWN cost is not the same claim as a
        # KNOWN zero cost) -- the order is still written below, just tagged
        # so a daily report / sensitivity pass can exclude it from any
        # "net-positive" tally, per dispatch C4's explicit rule.
        tax_status_result = lookup_cached_tax_status(
            persistent_cache=self.config.tax_probe_cache, tok_base=quote.tok_base,
            pool_meta_cheap=meta_cheap, pool_meta_expensive=meta_expensive,
            pool_addr_cheap=signal.pool_cheap, pool_addr_expensive=signal.pool_expensive,
        )
        tax_cost_usd = 0.0
        if tax_status_result.status == "KNOWN":
            # CONSERVATIVE_BOTH_LEGS (tax_model, recorded on every order
            # below) -- an intentionally pessimistic proxy, not an exact
            # execution-trace simulation. What actually moves on-chain: the
            # real trade transfers tok_base via TWO distinct real transfers
            # -- pool_cheap -> executor (leg1's output, tok_base LEAVING the
            # cheap pool) and executor -> pool_expensive (leg2's input,
            # tok_base ENTERING the expensive pool). The persistent tax-
            # probe cache (see quote.lookup_cached_tax_status /
            # tools.radar_full_scanner's probe_v2/v3/v4_token_transfer_to_*)
            # only ever measures "a transfer TO this specific recipient" --
            # it has a real measurement for "transfer TO pool_expensive"
            # (exactly leg2's real direction), but for pool_cheap it only
            # has "transfer TO pool_cheap", not the real leg1 direction
            # ("transfer FROM pool_cheap"). A fee-on-transfer token's tax
            # logic is virtually always a property of the transfer() call
            # itself (a flat cut applied on the call, occasionally with a
            # per-address allowlist -- which is exactly why this cache keys
            # per-recipient in the first place, to catch such an exemption),
            # so the cached "TO pool_cheap" deficit is used as the best
            # available proxy for leg1's real (unmeasured, opposite-
            # direction) deficit. Summing BOTH legs' measured deficit_bps,
            # rather than only the one leg (pool_expensive) whose direction
            # was actually measured, is a deliberate over-count in the SAFE
            # direction: it can only make this order's net profit look
            # WORSE than reality, never better -- the correct failure mode
            # for a number that feeds a GO/NO-GO decision. Applied against
            # the quoted trade's own USD notional, the same way gross profit
            # already is converted -- see sizing.quote_units_to_usd.
            from tools.shadow.sizing import quote_units_to_usd
            size_usd = quote_units_to_usd(quote.size_quote_units, quote.tok_quote_decimals, quote.tok_quote, self.config.eth_price_usd)
            if size_usd is not None:
                tax_cost_usd = size_usd * (tax_status_result.total_deficit_bps / 10000.0)

        net = compute_net_profit_usd(
            quote=quote, eth_price_usd=self.config.eth_price_usd, base_fee_wei=self.config.base_fee_wei,
            flashloan_cap_wei_by_asset=self.config.flashloan_caps_wei,
            tax_cost_usd=tax_cost_usd, median_gas_used=self.config.median_gas_used or DEFAULT_MEDIAN_GAS_USED,
        )
        if not net.ok or net.net_profit_usd < self.config.min_net_profit_usd:
            # R20-S8: a priced quote below the pre-registered threshold (min_net_profit_usd) writes NO order -- it is
            # not a "planned execution". Counted (S8 observability only) so reports can show how many were cut.
            if net.ok and self._obs_s8:
                self.stats.quotes_below_min_net_profit += 1
            return None

        # Nit (PR #60 review): reuse the fee_bps _try_signal already
        # resolved once (record_extra) instead of a second fee_bps_for()
        # call -- falls back to recomputing only if a caller/test built
        # record_extra without it (e.g. an older monkeypatched fixture).
        fee_bps_cheap_int = record_extra.get("fee_bps_cheap")
        if fee_bps_cheap_int is None:
            fee_bps_cheap_int = int(round(fee_bps_for(meta_cheap, self.config.v2_fee_table).fee_bps))
        fee_bps_expensive_int = record_extra.get("fee_bps_expensive")
        if fee_bps_expensive_int is None:
            fee_bps_expensive_int = int(round(fee_bps_for(meta_expensive, self.config.v2_fee_table).fee_bps))
        quote_completed_at = time.time()
        quote_completed_monotonic_ns = time.monotonic_ns()
        planned_submit_at = quote_completed_at + self.config.submit_latency_ms / 1000.0
        calldata = build_exec_sim_arb_v4_calldata(
            pool_cheap_key=signal.pool_cheap, pool_cheap_meta=meta_cheap,
            fee_bps_cheap=fee_bps_cheap_int,
            pool_expensive_key=signal.pool_expensive, pool_expensive_meta=meta_expensive,
            fee_bps_expensive=fee_bps_expensive_int,
            tok_quote=quote.tok_quote, tok_base=quote.tok_base,
            direction=quote.direction, amount_in=quote.size_quote_units,
        )

        # R19-PLAN: also build the LIVE ArbExecutorV1.executeArb calldata for
        # this exact order (pure/offline, zero RPC -- see tools.live.arbplan).
        # `est_net_profit_raw` (minProfit's basis, raw tokenQuote units) is
        # derived from the already-computed net.net_profit_usd via the same
        # quote-units<->USD ratio sizing.py used to convert
        # quote.gross_profit_quote_units into net.gross_profit_usd above --
        # i.e. it reuses that USD/raw scale rather than re-deriving one, and
        # is 0 whenever that ratio is unavailable (ratio<=0, e.g.
        # gross_profit_quote_units==0). Q1 review (PR #63): a non-positive
        # est_net_profit_raw (<= 0, including this 0-ratio fallback) is NOT
        # floored to a fake positive minProfit -- tools.live.arbplan.compute_min_profit
        # raises ArbPlanError("NON_POSITIVE_EST_PROFIT: ...") for it instead,
        # same as any other build failure here (an unresolvable V4 pool key,
        # an implausible target_l2_block, etc): caught below and recorded on
        # the order as `arbplan_error`, which NEVER drops the order itself or
        # this function's return -- shadow keeps full visibility into
        # would-be-losing signals, it just never claims a fabricated minProfit
        # for one.
        arb_executor_v1_calldata = ""
        arb_plan_json: Dict[str, Any] = {}
        arbplan_error = ""
        if self.config.emit_arbplan:
            try:
                leg_a_spec = leg_spec_from_pool_meta(signal.pool_cheap, meta_cheap, fee_bps_cheap_int)
                leg_b_spec = leg_spec_from_pool_meta(signal.pool_expensive, meta_expensive, fee_bps_expensive_int)
                raw_to_usd_ratio = (
                    net.gross_profit_usd / quote.gross_profit_quote_units
                    if quote.gross_profit_quote_units else 0.0
                )
                est_net_profit_raw = (
                    int(round(net.net_profit_usd / raw_to_usd_ratio)) if raw_to_usd_ratio > 0 else 0
                )
                arb_plan = build_arb_plan(
                    leg_a=leg_a_spec, leg_b=leg_b_spec,
                    token_quote=quote.tok_quote, token_base=quote.tok_base,
                    direction=quote.direction, amount_in=quote.size_quote_units,
                    est_net_profit_raw=est_net_profit_raw,
                    target_l2_block=signal.block_number,
                    deadline=int(planned_submit_at) + int(ARBPLAN_DEADLINE_BUFFER_SECONDS),
                )
                arb_executor_v1_calldata = encode_execute_arb_calldata(arb_plan)
                arb_plan_json = arb_plan.as_dict()
            except Exception as exc:  # noqa: BLE001 -- pure/offline only (incl. ArbPlanError); never abort order emission
                arbplan_error = f"{type(exc).__name__}: {exc}"

        guard_observed: Optional[List[Dict[str, Any]]] = None
        arb_executor_v2_calldata = ""
        guard_status = ""
        if self.config.executor_version == "v2":
            collected_observed: List[Dict[str, Any]] = []
            legs_status = []
            obs_ok = True
            for pool_key, meta in (
                (signal.pool_cheap, meta_cheap),
                (signal.pool_expensive, meta_expensive),
            ):
                st = self.store.states.get(pool_key.lower()) if hasattr(self, "store") and self.store else None
                if st is None:
                    obs_ok = False
                    legs_status.append(f"MISSING_STATE:{pool_key}")
                    continue

                is_v4 = bool(meta.get("is_v4"))
                is_v3 = bool(meta.get("is_v3"))
                is_v2 = not is_v4 and not is_v3

                if is_v2:
                    if st.reserve0 is None or st.reserve1 is None:
                        obs_ok = False
                        legs_status.append(f"MISSING_RESERVES:{pool_key}")
                    else:
                        collected_observed.append({
                            "pool": pool_key,
                            "kind": 1,
                            "reserve0": int(st.reserve0),
                            "reserve1": int(st.reserve1),
                            "block": int(st.block_number),
                            "log_index": st.log_index,
                        })
                elif is_v3:
                    is_algebra = False
                    if self.config.unsupported_v3_variants is not None:
                        is_algebra = self.config.unsupported_v3_variants.has_pool(pool_key)
                    if is_algebra:
                        obs_ok = False
                        legs_status.append(f"ALGEBRA_POOL:{pool_key}")
                    elif st.sqrt_price_x96 is None:
                        obs_ok = False
                        legs_status.append(f"MISSING_PRICE:{pool_key}")
                    else:
                        collected_observed.append({
                            "pool": pool_key,
                            "kind": 2,
                            "value": int(st.sqrt_price_x96),
                            "block": int(st.block_number),
                            "log_index": st.log_index,
                        })
                elif is_v4:
                    if st.sqrt_price_x96 is None:
                        obs_ok = False
                        legs_status.append(f"MISSING_PRICE:{pool_key}")
                    else:
                        collected_observed.append({
                            "pool": pool_key,
                            "kind": 3,
                            "value": int(st.sqrt_price_x96),
                            "block": int(st.block_number),
                            "log_index": st.log_index,
                        })

            if obs_ok and arb_plan_json and not arbplan_error:
                try:
                    guards = build_guards_for_plan(arb_plan, collected_observed, algebra_pools=self.algebra_pools)
                    if guards is None:
                        guard_status = "GUARDS_BUILD_RETURNED_NONE"
                        arb_executor_v2_calldata = ""
                        guard_observed = None
                    else:
                        arb_executor_v2_calldata = encode_execute_arb_guarded(arb_plan, guards)
                        guard_status = "OK"
                        guard_observed = collected_observed
                except Exception as exc:  # noqa: BLE001
                    guard_status = f"{type(exc).__name__}: {exc}"
                    arb_executor_v2_calldata = ""
                    guard_observed = None
            else:
                guard_status = "; ".join(legs_status) if legs_status else (arbplan_error or "MISSING_OBSERVATION")
                arb_executor_v2_calldata = ""
                guard_observed = None

        hurdle_bps_val = signal.hurdle_bps
        excess_bps_val = signal.excess_bps
        if self.config.effective_fee_hurdle == "on":
            q_f1 = getattr(quote, "fee_pips_leg1", None)
            q_f2 = getattr(quote, "fee_pips_leg2", None)
            if q_f1 is not None and q_f2 is not None:
                effective_hurdle_bps = (float(q_f1) + float(q_f2)) / 100.0
            else:
                self.stats.fee_hurdle_fallback_registry += 1
                effective_hurdle_bps = signal.hurdle_bps
            if abs(signal.hurdle_bps - effective_hurdle_bps) > 1e-4:
                self.stats.fee_hurdle_mismatch += 1
            hurdle_bps_val = effective_hurdle_bps
            excess_bps_val = signal.gap_bps - effective_hurdle_bps

        if self.config.min_effective_excess_bps > 0 and excess_bps_val < self.config.min_effective_excess_bps:
            self.stats.orders_dropped_min_effective_excess += 1
            return None

        order = ShadowOrder(
            detected_at_utc=detected_at, detected_at_block=signal.block_number,
            quote_completed_at_utc=quote_completed_at, planned_submit_at_utc=planned_submit_at,
            submit_latency_ms_assumed=self.config.submit_latency_ms, target_block=signal.block_number,
            pair_token0=signal.pair[0], pair_token1=signal.pair[1],
            pool_cheap=signal.pool_cheap, pool_expensive=signal.pool_expensive,
            venue_cheap=("v4" if meta_cheap.get("is_v4") else "v3" if meta_cheap.get("is_v3") else "v2"),
            venue_expensive=("v4" if meta_expensive.get("is_v4") else "v3" if meta_expensive.get("is_v3") else "v2"),
            direction=quote.direction, gap_bps=signal.gap_bps, hurdle_bps=hurdle_bps_val,
            excess_bps=excess_bps_val, size_in_wei=quote.size_quote_units,
            size_asset=net.size_asset, flashloan_asset=net.size_asset,
            flashloan_amount_wei=quote.size_quote_units, flashloan_cap_wei=net.flashloan_cap_wei,
            gross_profit_usd=net.gross_profit_usd, gas_cost_usd=net.gas_cost_usd,
            gas_estimate_units=self.config.median_gas_used or DEFAULT_MEDIAN_GAS_USED,
            gas_price_wei=self.config.base_fee_wei,
            tax_cost_usd=net.tax_cost_usd, est_net_profit_usd=net.net_profit_usd,
            exec_sim_arb_v4_calldata=calldata,
            arb_executor_v1_calldata=arb_executor_v1_calldata,
            arb_plan=arb_plan_json,
            arbplan_error=arbplan_error,
            guard_observed=guard_observed,
            arb_executor_v2_calldata=arb_executor_v2_calldata,
            guard_status=guard_status,
            run_mode=self.config.run_mode, run_id=self.config.run_id,

            # R19-RU: carried from the signal (set at detection time in
            # _try_signal) -- see PipelineStats.signals_warmup's docstring.
            warmup=bool(getattr(signal, "warmup", False)),
            quote_model_cheap=quote.model_cheap, quote_model_expensive=quote.model_expensive,
            notes="" if net.within_flashloan_cap else "WARNING: size exceeded flashloan cap check",
            quote_mode=self.config.quote_mode,
            local_quote_latency_ms=local_quote_latency_ms,
            quote_source=record_extra.get("quote_source"),
            local_window_age_blocks=record_extra.get("local_window_age_blocks"),
            local_estimate_cpu_ms=record_extra.get("local_estimate_cpu_ms"),
            trigger_block=record_extra.get("trigger_block"),
            state_block_cheap=record_extra.get("state_block_cheap"),
            state_block_expensive=record_extra.get("state_block_expensive"),
            lag_blocks_at_signal=lag_blocks_at_signal,
            lag_blocks_at_quote=lag_blocks_at_quote,
            lag_at_signal_raw=lag_at_signal_raw,
            lag_at_quote_raw=lag_at_quote_raw,
            # R18-C4 (M1)
            tax_status=tax_status_result.status,
            tax_deficit_bps_cheap=tax_status_result.deficit_bps_cheap,
            tax_deficit_bps_expensive=tax_status_result.deficit_bps_expensive,
            tax_model=TAX_MODEL_CONSERVATIVE_BOTH_LEGS,
            fee_status=record_extra.get("fee_status", "UNVERIFIED"),
            fee_status_cheap=record_extra.get("fee_status_cheap", ""),
            fee_status_expensive=record_extra.get("fee_status_expensive", ""),
            fee_source_cheap=record_extra.get("fee_source_cheap", ""),
            fee_source_expensive=record_extra.get("fee_source_expensive", ""),
            gas_source=self.config.gas_source or DEFAULT_GAS_SOURCE_FALLBACK,
            base_fee_wei_source=self.last_market_refs.get("base_fee_source"),
            eth_price_usd_used=self.config.eth_price_usd,
            eth_price_usd_source=self.last_market_refs.get("eth_price_source_pool"),
            market_refs_refreshed_at_utc=self.last_market_refs.get("refreshed_at_utc"),
            # getattr-guarded: some existing unit tests monkeypatch
            # compute_net_profit_usd with a lightweight fake NetProfitResult
            # (a SimpleNamespace) that predates these two R18-C4 fields.
            l1_fee_modeled=getattr(net, "l1_fee_modeled", False), l1_fee_usd=getattr(net, "l1_fee_usd", 0.0),
            # R18-C5 (re-judgeable record fields)
            signal_log_index=record_extra.get("signal_log_index"),
            signal_log_arrival_logs_utc=record_extra.get("signal_log_arrival_logs_utc"),
            signal_log_arrival_feed_utc=record_extra.get("signal_log_arrival_feed_utc"),
            quote_block_number_used=record_extra.get("quote_block_number_used", signal.block_number),
            quote_block_ref_mode=self.config.quote_block_ref_mode,
            quote_started_at_utc=quote_started_at_utc,
            pool_state_cheap_pre_quote=record_extra.get("pool_state_cheap_pre_quote", {}),
            pool_state_expensive_pre_quote=record_extra.get("pool_state_expensive_pre_quote", {}),
            quote_raw_leg1_out=getattr(quote, "leg1_out", 0), quote_raw_leg2_out=getattr(quote, "leg2_out", 0),
            quote_raw_gross_profit_quote_units=getattr(quote, "gross_profit_quote_units", 0),
            quote_calldata=getattr(quote, "quote_calldata", ""),
            # Q1 review (PR #60)
            ru_degrade_level_at_detection=record_extra.get("ru_degrade_level_at_detection", 0),
            # R19-LQ (local+verify apples-to-apples audit)
            verify_attempted=record_extra.get("verify_attempted", False),
            verify_ok=record_extra.get("verify_ok"),
            verify_reason=record_extra.get("verify_reason", ""),
            verify_match=record_extra.get("verify_match"),
            verify_leg1_abs_diff=record_extra.get("verify_leg1_abs_diff"),
            verify_leg1_rel_diff=record_extra.get("verify_leg1_rel_diff"),
            verify_leg2_abs_diff=record_extra.get("verify_leg2_abs_diff"),
            verify_leg2_rel_diff=record_extra.get("verify_leg2_rel_diff"),
            verify_gross_abs_diff=record_extra.get("verify_gross_abs_diff"),
            verify_gross_rel_diff=record_extra.get("verify_gross_rel_diff"),
            verify_state_basis_mismatch_possible=record_extra.get("verify_state_basis_mismatch_possible", False),
            # R20-QSCHED: observation only (None on the synchronous path).
            quote_queue_wait_ms=record_extra.get("quote_queue_wait_ms"),
            quote_scheduler=self.config.quote_scheduler,
            coalesced_count=record_extra.get("coalesced_count", 0),
            local_prescreen_decision=record_extra.get("local_prescreen_decision", ""),
            # R20-S8 observability (None = not emitted, see ShadowOrder.to_json_line)
            **self._s8_order_fields(meta_cheap, meta_expensive, record_extra),
        )
        if record_extra and record_extra.get("local2_partial_grid_interior"):
            order.local2_partial_grid_interior = True
        if self.late_log_tracker.enabled:
            from tools.shadow.late_log import order_id_for, pool_key_for_leg
            cheap_pk = pool_key_for_leg(order.pool_cheap, meta_cheap)
            expensive_pk = pool_key_for_leg(order.pool_expensive, meta_expensive)
            _oid = order_id_for(json.loads(order.to_json_line()))
            _q_blk = order.quote_block_number_used or signal.block_number
            _orig_sig_idx = order.signal_log_index
            if _q_blk > signal.block_number:
                order.signal_log_index = -1
            self.late_log_tracker.register_order(
                _oid, _q_blk, order.signal_log_index, {cheap_pk, expensive_pk}, created_mono_ns=time.monotonic_ns()
            )
            order.signal_log_index = _orig_sig_idx
        if self.on_order is not None:
            order_built_ns = time.monotonic_ns()
            timing = {
                "t_log_arrival_ns": record_extra.get("received_monotonic_ns"),
                "t_detect": record_extra.get("detect_monotonic_ns") or int(detected_at * 1e9),
                "t_quote_done": quote_completed_monotonic_ns,
                "t_order_built": order_built_ns,
                "detected_at_utc": detected_at,
                "quote_completed_at_utc": quote_completed_at,
            }
            order._deferred_timing = timing
            if not defer_on_order:
                try:
                    self.on_order(order, timing)
                except Exception:
                    self.stats.on_order_errors += 1
        # R19-GOV (audit finding M3): evaluated BEFORE the order is written
        # (previously this ran after -- purely cosmetic, since nothing ever
        # consumed the decision) so the decision can be recorded ON the
        # order itself. The order is still written to the shadow stream
        # UNCONDITIONALLY either way -- shadow mode wants the "what would
        # the governor have done" data, not a filtered stream -- only
        # governor_decision/governor_reasons/governor_stop below change.
        governor_order_id: Optional[str] = None
        governor_reserved = False
        if self.governor is not None:
            governor_order_id = f"{self.config.run_id}:{signal.block_number}:{detected_at:.6f}"
            decision = self.governor.evaluate(order, governor_order_id)
            order.governor_decision = "ALLOWED" if decision.allowed else "REJECTED"
            order.governor_would_allow_if_live = decision.would_allow_if_live
            order.governor_stop = decision.stop
            order.governor_reasons = dict(decision.reasons)
            if decision.allowed:
                self.stats.governor_allowed += 1
            else:
                self.stats.governor_rejected += 1
            if decision.would_allow_if_live:
                self.stats.governor_would_allow_if_live += 1
            if decision.stop:
                self.stats.governor_stopped += 1
            # R19-GOV lifecycle step 2 (see tools/live/governor.py's module
            # docstring): reserve this order's estimated gas the instant a
            # live run would actually have gone on to attempt it. Gated on
            # would_allow_if_live (the RISK checks alone), never on
            # `allowed` -- `allowed` also requires the LIVE_TRADING env/
            # config flags, which are always effectively False in shadow/
            # replay mode, so gating on `allowed` would mean a shadow run
            # NEVER reserves or records a single simulated outcome.
            if decision.would_allow_if_live:
                gas_wei_estimate = order.gas_estimate_units * order.gas_price_wei
                self.governor.reserve(governor_order_id, gas_wei_estimate, target_block=order.target_block)
                governor_reserved = True

        self.writer.write(order)
        self.stats.shadow_orders_written += 1
        ord_bucket = self._signal_pool_type_bucket(signal, meta_cheap=meta_cheap, meta_expensive=meta_expensive)
        self.stats.orders_written_by_type[ord_bucket] = self.stats.orders_written_by_type.get(ord_bucket, 0) + 1
        if order.tax_status == "KNOWN":
            self.stats.orders_tax_status_known += 1
        else:
            self.stats.orders_tax_status_unknown += 1
        if order.fee_status == "VERIFIED":
            self.stats.orders_fee_status_verified += 1
        else:
            self.stats.orders_fee_status_unverified += 1

        order_key = (order.detected_at_utc, order.target_block, order.pool_cheap, order.pool_expensive, order.direction)
        self._register_closing_watch(
            order_key, order, governor_order_id=governor_order_id, governor_reserved=governor_reserved,
        )

        return order
