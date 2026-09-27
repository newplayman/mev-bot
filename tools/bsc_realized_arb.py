#!/usr/bin/env python3
"""
R14-BSCREAL: BSC Realized Arbitrage Reconstruction (Zero RPC).

Builds tx-level closed-loop arbitrage reconstruction from sealed BSC forward
capture segments (Swap-event logs only; zero RPC calls). Reuses parsing,
manifest and pool-metadata infrastructure from tools/bsc_forward_analyze.py
and tools/bsc_event_topics.py.

Methodology (must be read together with the JSON output's `limitations` block):
  - Only Swap-family log events are observed (PancakeV2_Swap, UniswapV3_Swap,
    PancakeV3_Swap, PancakeV4_Swap, PancakeInfinity_CL_Swap). No Transfer logs,
    no transaction receipts, no gas data are captured -> profit figures are
    GROSS_BEFORE_GAS and do not net out transfer/sell taxes.
  - Within one tx_hash, Swap logs are ordered by (tx_index, log_index) and
    chained into legs by token_in/token_out. A tx is:
      * CLOSED_LOOP candidate  - every leg resolves to a known pool+token pair,
        consecutive legs chain (leg[i].token_out == leg[i+1].token_in), and the
        first leg's token_in equals the last leg's token_out (>=2 legs).
      * NOT_CLOSED_LOOP        - fully resolved and chained, but start token !=
        end token (an ordinary multi-hop swap to a different token). Excluded
        from all totals; not an error.
      * PATH_INCOMPLETE        - at least one Swap log in the tx could not be
        resolved to a token pair (PancakeV4/Infinity CL: no per-pool_id token
        metadata exists in data/bsc_pool_meta.json; or the pool address is
        simply absent from pool metadata), OR the resolved legs do not chain
        (a gap consistent with a hop through an unwhitelisted/uncaptured
        venue, e.g. one of the >200 PancakeV3 pools NOT in the 114-pool HTTP
        whitelist). These are counted separately and EXCLUDED from profit
        totals per instruction.
  - PancakeV4 and PancakeInfinity CL are polled through a single PoolManager
    singleton contract covering ALL of that venue's pools, but pool_meta.json
    (sourced from the V2/V3 factory census) has zero entries keyed by pool_id,
    so every V4/Infinity leg is currently unresolvable and forces its tx into
    PATH_INCOMPLETE. This is reported explicitly, not silently absorbed.
  - WBNB legs are converted to USD via the observed execution price
    (amount_out/amount_in, decimal-adjusted) of individual WBNB<->{USDT,USDC,
    BUSD} swaps inside the same analysis window ("同段内主池成交价"), using the
    pool that contributed the most such trades as the documented source pool.
    If no such trade exists in-window, WBNB-denominated profit is left
    UNPRICED with an explicit reason -- never assumed or backfilled.

R15-BSCSTRICT: STRICT / LOOSE / REJECTED tiering.
  Prior rounds only checked that the FIRST token in equals the LAST token out
  (CLOSED_LOOP). That never checks WHO the funds moved through in between --
  a tx can look "closed" in token terms while some leg's Swap counterparty is
  an address that is neither this tx's own actor nor one of the pools this
  same tx already used, i.e. capital left the actor/pool loop somewhere in
  the middle (a payout, a fee skim, a side transfer) even though the start
  and end token happen to match. RH's incmkt STRICT gate (tools/
  incumbent_market_size.py:check_counterparty_and_loss_plausibility) closes
  this gap using ERC20 Transfer logs from full transaction receipts. This
  capture stream has NEITHER Transfer logs NOR tx.from/tx.to (only
  Swap-family event logs -- see above) so that exact check is not
  reproducible zero-RPC. classify_strict_counterparty() below is the
  strongest available zero-RPC approximation: every PancakeV2/V3/UniswapV3
  Swap event already carries its own decoded `sender` and `to`/`recipient`
  fields (from the event's own indexed topics -- no extra RPC call), and
  those are used as the sole counterparty signal. This is weaker evidence
  than RH's Transfer-log-based check (it cannot see transfers that happen
  outside a Swap event, e.g. a plain ERC20 transfer call), which is why
  every classification below is tagged with an explicit `evidence_level` of
  "SWAP_SENDER_RECIPIENT_ONLY" (or "..._INDETERMINATE" when a field is
  missing) rather than claimed equivalent to RH's receipt-based STRICT.

  Given a resolved, chained, start==end-token closed-loop candidate:
    actor := first leg's `sender` (the entity that initiated the sequence).
    allowed := {actor} union {every pool address used as a leg in this tx}.
    * STRICT   - every leg's sender AND to/recipient is in `allowed`, AND the
      last leg's to/recipient equals `actor` exactly (the loop closes back to
      the same actor that started it, not to some other allowed-but-different
      party). Also requires start_token's symbol not to collide with a
      configured quote-token symbol under a different address (impersonation
      guard, see IMPERSONATED_QUOTE_TOKEN below).
    * REJECTED (reason=COUNTERPARTY_EXTERNAL_SWAP_PARTY) - at least one leg's
      sender or to/recipient is a decoded address outside `allowed`: capital
      is proven, from the data actually captured, to have touched a party
      that is neither the actor nor a pool this same loop used.
    * REJECTED (reason=IMPERSONATED_QUOTE_TOKEN) - start_token's on-chain
      symbol string (from pool_meta) matches a configured quote-token symbol
      (WBNB/USDT/USDC/BUSD/FDUSD/...) case-insensitively, but its address
      does NOT match that symbol's configured address in
      config/bsc_quote_tokens.toml -- a scam/impersonating token pretending
      to be a stable/anchor asset by ticker alone.
    * LOOSE     - closed-loop resolves and no external counterparty is
      proven, but STRICT cannot be positively confirmed either: a sender/to
      field on some leg failed to decode (evidence_level=..._INDETERMINATE),
      or every leg stays within `allowed` yet the last leg's `to` is some
      *other* member of `allowed` (e.g. a different pool) rather than the
      actor itself, so the loop's final payout destination is not proven to
      close back to the initiator.
  REJECTED transactions that were already excluded pre-STRICT (NOT_CLOSED_LOOP,
  PATH_INCOMPLETE, SINGLE_SWAP) keep their original reasons and are folded
  into the same `rejection_reason_counts` breakdown for one unified count.
"""

import argparse
import bisect
import gzip
import json
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools.bsc_forward_analyze import (  # noqa: E402
    DEFAULT_DATA_DIR,
    DEFAULT_META_FILE,
    DEFAULT_META_FILE_V2,
    DEFAULT_QUOTE_TOKENS_FILE,
    collect_segment_files,
    get_current_rss_mb,
    load_pool_meta,
    load_quote_tokens_config,
    parse_segment_line,
    resolve_quote_tokens,
)
from tools.bsc_event_topics import get_event_topic, parse_event_log  # noqa: E402
from tools.probe_latency import percentile  # noqa: E402

DEFAULT_OUTPUT_FILE = ROOT / "reports" / "BSC_REALIZED_ARB.json"
DEFAULT_HTTP_WHITELIST_FILE = ROOT / "config" / "bsc_http_whitelist.toml"
DEFAULT_MIN_COVERAGE_HOURS = 3.0
DEFAULT_MIN_CLOSED_LOOPS = 30

# R15-BSCSTRICT: a gap between two consecutive captured block timestamps
# larger than this is treated as a capture-coverage gap (segment/service
# downtime), not normal block-to-block spacing (BSC block time is ~0.75-3s).
# Chosen well above any observed normal inter-block delta and well below the
# multi-hour gaps this task documents (09-24 ~13:38-17:3x UTC, 19:08-21:13
# UTC), so it cannot misclassify ordinary jitter as a gap nor absorb a real
# outage into "covered".
DEFAULT_COVERAGE_GAP_THRESHOLD_SEC = 300.0
DEFAULT_MIN_STRICT_SAMPLES = 10

# R15-BSCSTRICT round 4: zero-RPC price backfill for non-quote tokens. A pool
# pairing a token directly with WBNB/USDT/USDC (config-address-only) only
# qualifies as a pricing source if its CUMULATIVE quote-side notional across
# the whole capture window is >= this many USD -- guards against a near-empty
# / manipulated pool setting the "price" off one dust trade.
DEFAULT_BACKFILL_MIN_POOL_NOTIONAL_USD = 1000.0

# R15-BSCSTRICT round 2: amount-continuity tolerance band for
# leg[i+1].amount_in / leg[i].amount_out. Floor is loose (0.95) to avoid
# misclassifying a legitimate transfer-tax/deflationary token as a fabricated
# loop; ceiling is 1+1e-9 (float-equality slack only -- amount_out[i] can
# never legitimately be less than what amount_in[i+1] consumes).
DEFAULT_CONTINUITY_RATIO_MIN = 0.95
DEFAULT_CONTINUITY_RATIO_MAX = 1.0 + 1e-9

SWAP_EVENT_NAMES: Set[str] = {
    "PancakeV2_Swap",
    "UniswapV3_Swap",
    "PancakeV3_Swap",
    "PancakeV4_Swap",
    "PancakeInfinity_CL_Swap",
}
POOL_ID_KEYED_VENUE_EVENTS: Set[str] = {"PancakeV4_Swap", "PancakeInfinity_CL_Swap"}
# R14-BSCMETA2: these events carry no on-chain pool ADDRESS metadata (a single
# PoolManager singleton emits Swap for every pool of that venue); resolution
# instead requires a pool_meta entry keyed by the full 32-byte pool_id hex
# string (as produced by tools/bsc_pool_meta_v2_fetch.py's PoolKey probe). A
# pool_id absent from pool_meta still falls back to V4_OR_INFINITY_POOL_ID_UNRESOLVED.

VENUE_SHORT_NAME = {
    "PancakeV2_Swap": "V2",
    "UniswapV3_Swap": "UniV3",
    "PancakeV3_Swap": "PancakeV3",
    "PancakeV4_Swap": "V4",
    "PancakeInfinity_CL_Swap": "InfinityCL",
}

# Memory optimization (17-segment batches were observed to OOM a 15GB host at
# ~14GB RSS): logs_by_tx is ONLY ever consumed for Swap-family events (both
# the main tx-reconstruction loop and the sandwich-candidate pass immediately
# discard anything else via `parse_event_log(...).get("event_name") in
# SWAP_EVENT_NAMES`), yet read_segments() used to retain every captured log
# regardless of topic -- including Sync (which fires once per V2 swap,
# roughly doubling V2-pool log volume for zero later use). Filtering by
# topics[0] at read time (cheap: a set lookup, no ABI decode) instead of
# after loading everything into logs_by_tx cuts memory with IDENTICAL
# downstream behavior, since those logs were always filtered out anyway.
SWAP_EVENT_TOPIC0_SET: Set[str] = {get_event_topic(name).lower() for name in VENUE_SHORT_NAME}


def _hex_or_int(v: Any) -> int:
    if v is None:
        return 0
    if isinstance(v, int):
        return v
    if isinstance(v, str) and v.startswith("0x"):
        return int(v, 16)
    try:
        return int(v)
    except Exception:
        return 0


def load_http_whitelist(path: Optional[Path]) -> Dict[str, Any]:
    """Loads config/bsc_http_whitelist.toml for limitation reporting only.

    Not used to reclassify individual events (an unwhitelisted V3 pool never
    produces a captured log at all, so it cannot be matched by address here);
    used only to report the documented coverage ceiling (pool count).
    """
    if path is None:
        return {}
    p = Path(path)
    if not p.exists():
        return {}
    try:
        import tomllib
    except ImportError:
        import tomli as tomllib  # type: ignore
    try:
        with open(p, "rb") as f:
            return tomllib.load(f)
    except Exception:
        return {}


def build_leg(parsed_ev: Dict[str, Any], pool_meta: Dict[str, Dict[str, Any]]) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    """Resolves one parsed Swap event into a directional leg, or returns a reason it could not be resolved."""
    ev_name = parsed_ev.get("event_name")
    pool_addr = (parsed_ev.get("pool") or "").lower()

    if ev_name in POOL_ID_KEYED_VENUE_EVENTS:
        pool_id = (parsed_ev.get("pool_id") or "").lower()
        meta = pool_meta.get(pool_id) if pool_id else None
        if not meta or not meta.get("token0") or not meta.get("token1"):
            return None, "V4_OR_INFINITY_POOL_ID_UNRESOLVED"

        t0 = meta["token0"].lower()
        t1 = meta["token1"].lower()
        venue = VENUE_SHORT_NAME.get(ev_name, ev_name)
        a0 = parsed_ev.get("amount0", 0) or 0
        a1 = parsed_ev.get("amount1", 0) or 0
        # R15-BSCSTRICT round 3 (主审 receipt-verified root cause fix): the V4/
        # PoolManager and PancakeInfinity CL Swap event's signed amount0/amount1
        # are TRADER-perspective (positive = the trader RECEIVES that token),
        # the opposite convention from a V2/V3 pool's own Swap event (positive
        # = the POOL receives it). Proven on tx 0x687823e5...: its first
        # Infinity CL Swap has amount0=+74,277,115,100,567,469,411 and the
        # SAME transaction's USDT Transfer log for that same amount moves
        # 0x238a3588...->0xcfc344af... (INTO the actor) -- i.e. amount0>0 means
        # the actor received token0, not that the pool received it. The old
        # code here reused the V3 pool-perspective branch verbatim (a0>0 ->
        # token_in=t0), inverting every V4/Infinity leg's direction. Correct
        # trader-perspective mapping: a0<0 (actor SENT token0, pool received
        # it) -> token_in=t0; a1>0 (actor RECEIVED token1) -> token_out=t1 (and
        # symmetrically for the opposite sign pair). RH's own
        # tools/incumbent_reaccount.py already treats "amount0>0 = received" as
        # the correct V4 convention -- this now matches that precedent.
        if a0 < 0 and a1 > 0:
            token_in, amount_in, token_out, amount_out = t0, abs(a0), t1, a1
        elif a0 > 0 and a1 < 0:
            token_in, amount_in, token_out, amount_out = t1, abs(a1), t0, a0
        else:
            return None, "ZERO_OR_AMBIGUOUS_AMOUNT"

        return (
            {
                "pool": pool_id,
                "venue": venue,
                "event_name": ev_name,
                "token_in": token_in,
                "amount_in": amount_in,
                "token_out": token_out,
                "amount_out": amount_out,
                "sender": parsed_ev.get("sender"),
                "to": parsed_ev.get("to") or parsed_ev.get("recipient"),
            },
            None,
        )

    meta = pool_meta.get(pool_addr)
    if not meta or not meta.get("token0") or not meta.get("token1"):
        return None, "POOL_METADATA_MISSING"

    t0 = meta["token0"].lower()
    t1 = meta["token1"].lower()
    venue = VENUE_SHORT_NAME.get(ev_name, ev_name)

    if ev_name == "PancakeV2_Swap":
        a0_in = parsed_ev.get("amount0_in", 0) or 0
        a1_in = parsed_ev.get("amount1_in", 0) or 0
        a0_out = parsed_ev.get("amount0_out", 0) or 0
        a1_out = parsed_ev.get("amount1_out", 0) or 0
        if a0_in > 0 and a1_out > 0:
            token_in, amount_in, token_out, amount_out = t0, a0_in, t1, a1_out
        elif a1_in > 0 and a0_out > 0:
            token_in, amount_in, token_out, amount_out = t1, a1_in, t0, a0_out
        else:
            return None, "ZERO_OR_AMBIGUOUS_AMOUNT"
    elif ev_name in ("UniswapV3_Swap", "PancakeV3_Swap"):
        a0 = parsed_ev.get("amount0", 0) or 0
        a1 = parsed_ev.get("amount1", 0) or 0
        if a0 > 0 and a1 < 0:
            token_in, amount_in, token_out, amount_out = t0, a0, t1, abs(a1)
        elif a0 < 0 and a1 > 0:
            token_in, amount_in, token_out, amount_out = t1, a1, t0, abs(a0)
        else:
            return None, "ZERO_OR_AMBIGUOUS_AMOUNT"
    else:
        return None, "UNKNOWN_EVENT"

    return (
        {
            "pool": pool_addr,
            "venue": venue,
            "event_name": ev_name,
            "token_in": token_in,
            "amount_in": amount_in,
            "token_out": token_out,
            "amount_out": amount_out,
            "sender": parsed_ev.get("sender"),
            "to": parsed_ev.get("to") or parsed_ev.get("recipient"),
        },
        None,
    )


def compute_coverage_intervals(
    headers_by_block: Dict[int, Dict[str, Any]],
    gap_threshold_sec: float = DEFAULT_COVERAGE_GAP_THRESHOLD_SEC,
) -> Tuple[List[Dict[str, Any]], float, List[Dict[str, Any]]]:
    """R15-BSCSTRICT: splits captured block timestamps into contiguous coverage
    intervals, treating any gap larger than `gap_threshold_sec` between two
    consecutive captured blocks as a capture outage (excluded from the hours
    denominator), instead of the naive (end_ts - start_ts) span that silently
    counts outage time as "covered". Returns (intervals, total_covered_hours,
    gaps); each interval/gap gives block numbers and UTC ISO timestamps so the
    figure is independently checkable against reports/BSC_FORWARD_CAPTURE_STATUS.json.
    """
    items = sorted(
        (
            (_hex_or_int(h.get("timestamp")), bn)
            for bn, h in headers_by_block.items()
            if h.get("timestamp") is not None
        ),
        key=lambda x: x[0],
    )
    if not items:
        return [], 0.0, []

    intervals: List[Dict[str, Any]] = []
    gaps: List[Dict[str, Any]] = []
    seg_start_ts, seg_start_block = items[0]
    prev_ts, prev_block = items[0]

    def _iso(ts: int) -> str:
        return datetime.fromtimestamp(ts, tz=timezone.utc).isoformat()

    for ts, bn in items[1:]:
        delta = ts - prev_ts
        if delta > gap_threshold_sec:
            intervals.append(
                {
                    "start_block": seg_start_block,
                    "end_block": prev_block,
                    "start_ts_utc": _iso(seg_start_ts),
                    "end_ts_utc": _iso(prev_ts),
                    "hours": round((prev_ts - seg_start_ts) / 3600.0, 4),
                }
            )
            gaps.append(
                {
                    "gap_start_utc": _iso(prev_ts),
                    "gap_end_utc": _iso(ts),
                    "gap_seconds": delta,
                    "gap_start_block": prev_block,
                    "gap_end_block": bn,
                }
            )
            seg_start_ts, seg_start_block = ts, bn
        prev_ts, prev_block = ts, bn

    intervals.append(
        {
            "start_block": seg_start_block,
            "end_block": prev_block,
            "start_ts_utc": _iso(seg_start_ts),
            "end_ts_utc": _iso(prev_ts),
            "hours": round((prev_ts - seg_start_ts) / 3600.0, 4),
        }
    )
    total_hours = round(sum(iv["hours"] for iv in intervals), 4)
    return intervals, total_hours, gaps


def classify_strict_counterparty(
    resolved_legs: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """R15-BSCSTRICT zero-RPC approximation of RH incmkt's STRICT counterparty
    gate. See the module docstring's "R15-BSCSTRICT" section for the full
    rationale and evidence_level caveat. `resolved_legs` must already be a
    chained, start_token==end_token closed-loop candidate (>=2 legs).
    """
    pools_in_loop = {leg["pool"] for leg in resolved_legs}
    actor = (resolved_legs[0].get("sender") or "").lower() or None
    evidence_level = "SWAP_SENDER_RECIPIENT_ONLY"

    if not actor:
        return {
            "strict_verdict": "LOOSE",
            "strict_reject_reason": None,
            "strict_reason": "first leg's sender field is missing/undecodable; no actor identity to check counterparties against.",
            "evidence_level": evidence_level + "_INDETERMINATE",
            "counterparty_evidence": [],
            "actor": None,
        }

    allowed = {actor} | pools_in_loop
    missing_fields = False
    external_counterparties: List[Dict[str, str]] = []
    for leg in resolved_legs:
        sender = (leg.get("sender") or "").lower()
        to = (leg.get("to") or "").lower()
        if not sender or not to:
            missing_fields = True
            continue
        if sender not in allowed:
            external_counterparties.append({"role": "sender", "address": sender, "pool": leg["pool"]})
        if to not in allowed:
            external_counterparties.append({"role": "to", "address": to, "pool": leg["pool"]})

    if external_counterparties:
        names = ", ".join(sorted({c["address"] for c in external_counterparties}))
        return {
            "strict_verdict": "REJECTED",
            "strict_reject_reason": "COUNTERPARTY_EXTERNAL_SWAP_PARTY",
            "strict_reason": f"{len(external_counterparties)} leg-side(s) touch a party outside {{actor, pools-in-this-loop}}: {names}.",
            "evidence_level": evidence_level,
            "counterparty_evidence": external_counterparties,
            "actor": actor,
        }

    if missing_fields:
        return {
            "strict_verdict": "LOOSE",
            "strict_reject_reason": None,
            "strict_reason": "one or more legs have an undecoded sender/to field; counterparty containment cannot be positively confirmed or denied.",
            "evidence_level": evidence_level + "_INDETERMINATE",
            "counterparty_evidence": [],
            "actor": actor,
        }

    last_to = (resolved_legs[-1].get("to") or "").lower()
    if last_to != actor:
        return {
            "strict_verdict": "LOOSE",
            "strict_reject_reason": None,
            "strict_reason": f"all legs stay within {{actor, pools-in-loop}}, but the final leg's to/recipient ({last_to}) != actor ({actor}); the payout is not proven to close back to the initiator.",
            "evidence_level": evidence_level,
            "counterparty_evidence": [],
            "actor": actor,
        }

    return {
        "strict_verdict": "STRICT",
        "strict_reject_reason": None,
        "strict_reason": f"every leg's sender/to stays within {{actor={actor}, pools-in-loop}}; final leg's to/recipient closes back to actor.",
        "evidence_level": evidence_level,
        "counterparty_evidence": [],
        "actor": actor,
    }


DEFAULT_CHUNK_SIZE_SEGMENTS = 5
# R15-BSCSTRICT round 8: HTTP-polled venues (PancakeV3/V4/Infinity) are
# polled every ~300s and can land a tx's logs up to ~478s (observed max)
# after that tx's WS-sourced logs. carryover_blocks is sized in BLOCKS, not
# seconds, because settlement is keyed off the chunk's own max-seen block
# number: at BSC's ~0.45s/block, 2000 blocks ~= 15 minutes, >2x the
# observed max delay.
DEFAULT_CARRYOVER_BLOCKS = 2000


def _read_headers_and_price_samples(
    segment_files: List[Path],
    pool_meta: Dict[str, Dict[str, Any]],
    wbnb_addr: Optional[str],
    usd_stable_addrs: Set[str],
    quote_tokens_map: Optional[Dict[str, Any]],
) -> Tuple[
    Dict[int, Dict[str, Any]],
    Dict[str, List[float]],
    Dict[str, str],
    Dict[str, List[Tuple[int, str, float, str]]],
    Dict[str, float],
    Dict[str, str],
]:
    """A full-window pass over every segment that extracts headers AND collects WBNB
    and token-quote price samples without storing raw log dicts. This allows computing
    wbnb_median_price and token_price_index upfront so closed loops can be priced and
    finalized immediately per chunk, keeping peak RSS bounded."""
    headers_by_block: Dict[int, Dict[str, Any]] = {}
    wbnb_prices_by_pool: Dict[str, List[float]] = defaultdict(list)
    wbnb_pool_stable_symbol: Dict[str, str] = {}
    token_quote_samples: Dict[str, List[Tuple[int, str, float, str]]] = defaultdict(list)
    pool_quote_notional_raw: Dict[str, float] = defaultdict(float)
    pool_quote_kind: Dict[str, str] = {}

    for sf in segment_files:
        try:
            with gzip.open(sf, "rt", encoding="utf-8", errors="replace") as f:
                for line in f:
                    parsed = parse_segment_line(line)
                    if not parsed:
                        continue
                    rec_type, row = parsed
                    if rec_type == "header":
                        bn = _hex_or_int(row.get("number") or row.get("blockNumber"))
                        headers_by_block[bn] = {"number": row.get("number"), "timestamp": row.get("timestamp")}
                    elif rec_type == "log":
                        topics = row.get("topics") or []
                        if not topics or topics[0].lower() not in SWAP_EVENT_TOPIC0_SET:
                            continue
                        p_ev = parse_event_log(row)
                        if not p_ev or p_ev.get("event_name") not in SWAP_EVENT_NAMES:
                            continue
                        leg, _ = build_leg(p_ev, pool_meta)
                        if leg is None:
                            continue
                        t_in, t_out = leg["token_in"], leg["token_out"]
                        pool_addr = leg["pool"]
                        meta = pool_meta.get(pool_addr, {})
                        # 1. WBNB/stable execution price
                        if wbnb_addr:
                            if t_in == wbnb_addr and t_out in usd_stable_addrs:
                                dec_in = meta.get("token0_decimals") if meta.get("token0", "").lower() == t_in else meta.get("token1_decimals")
                                dec_out = meta.get("token0_decimals") if meta.get("token0", "").lower() == t_out else meta.get("token1_decimals")
                                dec_in = dec_in if dec_in is not None else 18
                                dec_out = dec_out if dec_out is not None else 18
                                human_in = leg["amount_in"] / (10 ** dec_in)
                                human_out = leg["amount_out"] / (10 ** dec_out)
                                if human_in > 0:
                                    price = human_out / human_in
                                    wbnb_prices_by_pool[pool_addr].append(price)
                                    sym = next((q["symbol"] for a, q in (quote_tokens_map or {}).items() if a == t_out), "UNKNOWN")
                                    wbnb_pool_stable_symbol[pool_addr] = sym
                            elif t_out == wbnb_addr and t_in in usd_stable_addrs:
                                dec_in = meta.get("token0_decimals") if meta.get("token0", "").lower() == t_in else meta.get("token1_decimals")
                                dec_out = meta.get("token0_decimals") if meta.get("token0", "").lower() == t_out else meta.get("token1_decimals")
                                dec_in = dec_in if dec_in is not None else 18
                                dec_out = dec_out if dec_out is not None else 18
                                human_in = leg["amount_in"] / (10 ** dec_in)
                                human_out = leg["amount_out"] / (10 ** dec_out)
                                if human_out > 0:
                                    price = human_in / human_out
                                    wbnb_prices_by_pool[pool_addr].append(price)
                                    sym = next((q["symbol"] for a, q in (quote_tokens_map or {}).items() if a == t_in), "UNKNOWN")
                                    wbnb_pool_stable_symbol[pool_addr] = sym
                        # 2. Token / quote samples
                        in_is_quote = t_in in usd_stable_addrs or (wbnb_addr and t_in == wbnb_addr)
                        out_is_quote = t_out in usd_stable_addrs or (wbnb_addr and t_out == wbnb_addr)
                        if in_is_quote != out_is_quote:
                            b_num = p_ev.get("block_number")
                            if b_num is not None:
                                def _dec(tok: str) -> int:
                                    if meta.get("token0", "").lower() == tok:
                                        d = meta.get("token0_decimals")
                                    elif meta.get("token1", "").lower() == tok:
                                        d = meta.get("token1_decimals")
                                    else:
                                        d = None
                                    return d if d is not None else 18
                                if in_is_quote:
                                    quote_tok, quote_raw, token_tok, token_raw = t_in, leg["amount_in"], t_out, leg["amount_out"]
                                else:
                                    quote_tok, quote_raw, token_tok, token_raw = t_out, leg["amount_out"], t_in, leg["amount_in"]
                                quote_human = quote_raw / (10 ** _dec(quote_tok))
                                token_human = token_raw / (10 ** _dec(token_tok))
                                if token_human > 0 and quote_human > 0:
                                    quote_kind = "STABLE" if quote_tok in usd_stable_addrs else "WBNB"
                                    token_quote_samples[token_tok].append((b_num, pool_addr, quote_human / token_human, quote_kind))
                                    pool_quote_notional_raw[pool_addr] += quote_human
                                    pool_quote_kind[pool_addr] = quote_kind
        except Exception:  # noqa: BLE001 - tolerate truncation; the chunked log pass reports it per-segment separately
            pass
    return (
        headers_by_block,
        wbnb_prices_by_pool,
        wbnb_pool_stable_symbol,
        token_quote_samples,
        pool_quote_notional_raw,
        pool_quote_kind,
    )


def _read_headers_only(segment_files: List[Path]) -> Dict[int, Dict[str, Any]]:
    """Legacy helper: extracts ONLY header records, never allocating a log dict."""
    headers_by_block, _, _, _, _, _ = _read_headers_and_price_samples(
        segment_files, pool_meta={}, wbnb_addr=None, usd_stable_addrs=set(), quote_tokens_map=None
    )
    return headers_by_block


def _count_sandwiches(logs_by_block_chunk: Dict[int, List[Dict[str, Any]]]) -> int:
    """Same block, same pool, front/back same address, opposite direction,
    three distinct tx hashes. A block is always fully contained within one
    chunk (chunks are whole segment files, never split a block), so calling
    this once per chunk and summing is exact -- not an approximation."""
    sandwich_candidates = 0
    for bn, evs in logs_by_block_chunk.items():
        pool_swaps: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
        for p_ev in evs:
            pool_swaps[p_ev["pool"]].append(p_ev)
        for pool_addr, swaps in pool_swaps.items():
            if len(swaps) < 3:
                continue
            swaps.sort(key=lambda s: (s.get("tx_index", 0), s.get("log_index", 0)))
            for i in range(len(swaps) - 2):
                s_front, s_mid, s_back = swaps[i], swaps[i + 1], swaps[i + 2]
                front_tx, mid_tx, back_tx = s_front.get("tx_hash"), s_mid.get("tx_hash"), s_back.get("tx_hash")
                if not (front_tx != back_tx and front_tx != mid_tx and back_tx != mid_tx):
                    continue
                att_front = s_front.get("to") or s_front.get("sender")
                att_back = s_back.get("to") or s_back.get("sender")
                victim_att = s_mid.get("to") or s_mid.get("sender")
                if not (att_front and att_back and att_front.lower() == att_back.lower() and att_front.lower() != (victim_att or "").lower()):
                    continue

                def _dir(ev: Dict[str, Any]) -> Optional[str]:
                    if "amount0_in" in ev:
                        return "0_to_1" if ev["amount0_in"] > 0 else "1_to_0"
                    if "amount0" in ev:
                        return "0_to_1" if ev["amount0"] > 0 else "1_to_0"
                    return None

                front_dir, back_dir = _dir(s_front), _dir(s_back)
                if front_dir and back_dir and front_dir != back_dir:
                    sandwich_candidates += 1
    return sandwich_candidates


def read_segments(
    segment_files: List[Path],
) -> Tuple[Dict[int, Dict[str, Any]], Dict[str, List[Dict[str, Any]]], List[Dict[str, Any]]]:
    """Reads segment files; tolerates truncated/corrupted gzip streams by keeping
    whatever lines were successfully decoded before the failure (partial recovery,
    same behavior as tools/bsc_forward_analyze.py's segment loop)."""
    headers_by_block: Dict[int, Dict[str, Any]] = {}
    logs_by_tx: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    segment_reports: List[Dict[str, Any]] = []

    for sf in segment_files:
        lines_read = 0
        logs_read = 0
        headers_read = 0
        error_str: Optional[str] = None
        try:
            with gzip.open(sf, "rt", encoding="utf-8", errors="replace") as f:
                for line in f:
                    lines_read += 1
                    parsed = parse_segment_line(line)
                    if not parsed:
                        continue
                    rec_type, row = parsed
                    if rec_type == "header":
                        bn = _hex_or_int(row.get("number") or row.get("blockNumber"))
                        # R15-BSCSTRICT round 6 (memory): a real block header
                        # carries ~1-1.5KB of fields (extraData, logsBloom,
                        # nonce, parentHash, receiptsRoot, sha3Uncles, ...)
                        # that nothing downstream ever reads -- only
                        # number/timestamp are used anywhere in this module.
                        # Keeping only those two cuts headers_by_block's
                        # footprint by >95% with byte-identical downstream
                        # behavior (this dict is never serialized back out).
                        headers_by_block[bn] = {"number": row.get("number"), "timestamp": row.get("timestamp")}
                        headers_read += 1
                    elif rec_type == "log":
                        logs_read += 1
                        topics = row.get("topics") or []
                        if not topics or topics[0].lower() not in SWAP_EVENT_TOPIC0_SET:
                            continue
                        tx_h = (row.get("transactionHash") or "").lower()
                        if tx_h:
                            # R15-BSCSTRICT round 6 (memory): a captured log
                            # record carries ~600+ extra bytes per entry that
                            # nothing downstream reads (subscription_groups,
                            # topic_set_sha256, wall_ns, source, sub_index --
                            # see tools/bsc_event_topics.py:_extract_common_meta
                            # for the exhaustive list of fields actually
                            # consumed). Across millions of Swap-family logs
                            # this dominates the process's peak RSS; storing
                            # only the fields build_leg()/parse_event_log()
                            # ever read is behavior-identical and much lighter.
                            logs_by_tx[tx_h].append({
                                "address": row.get("address"),
                                "topics": row.get("topics"),
                                "data": row.get("data"),
                                "blockNumber": row.get("blockNumber"),
                                "blockHash": row.get("blockHash"),
                                "transactionHash": row.get("transactionHash"),
                                "transactionIndex": row.get("transactionIndex"),
                                "logIndex": row.get("logIndex"),
                                "removed": row.get("removed"),
                            })
        except Exception as e:  # noqa: BLE001 - deliberately broad: salvage partial reads
            error_str = f"{type(e).__name__}: {e}"

        segment_reports.append(
            {
                "filename": sf.name,
                "lines_read": lines_read,
                "logs_read": logs_read,
                "headers_read": headers_read,
                "read_error": error_str,
                "truncated": error_str is not None,
            }
        )

    return headers_by_block, logs_by_tx, segment_reports


def compute_realized_arb(
    segment_files: List[Path],
    pool_meta: Dict[str, Dict[str, Any]],
    quote_tokens_file: Optional[Path] = DEFAULT_QUOTE_TOKENS_FILE,
    http_whitelist_file: Optional[Path] = DEFAULT_HTTP_WHITELIST_FILE,
    min_coverage_hours: float = DEFAULT_MIN_COVERAGE_HOURS,
    min_closed_loops: int = DEFAULT_MIN_CLOSED_LOOPS,
    coverage_gap_threshold_sec: float = DEFAULT_COVERAGE_GAP_THRESHOLD_SEC,
    min_strict_samples: int = DEFAULT_MIN_STRICT_SAMPLES,
    continuity_ratio_min: float = DEFAULT_CONTINUITY_RATIO_MIN,
    continuity_ratio_max: float = DEFAULT_CONTINUITY_RATIO_MAX,
    backfill_min_pool_notional_usd: float = DEFAULT_BACKFILL_MIN_POOL_NOTIONAL_USD,
    events_sample_limit: int = 200,
    chunk_size: int = DEFAULT_CHUNK_SIZE_SEGMENTS,
    carryover_blocks: int = DEFAULT_CARRYOVER_BLOCKS,
    max_rss_mb: Optional[float] = None,
) -> Dict[str, Any]:
    quote_config = load_quote_tokens_config(quote_tokens_file)
    quote_tokens_map = resolve_quote_tokens(quote_config, pool_meta)
    whitelist_data = load_http_whitelist(http_whitelist_file)
    v3_whitelist_count = len(whitelist_data.get("singleton_addresses", {}).get("PancakeV3_Swap", []))
    v4_infinity_resolved_poolid_count = sum(
        1
        for k, v in pool_meta.items()
        if isinstance(k, str) and len(k) == 66 and k.startswith("0x")
        and isinstance(v, dict) and v.get("token0") and v.get("token1")
    )

    wbnb_addr = None
    usd_stable_addrs: Set[str] = set()
    if quote_config:
        for sym_key, entry in (quote_config.get("quote_tokens", {}) or {}).items():
            if not isinstance(entry, dict):
                continue
            addr = entry.get("address", "")
            if not (isinstance(addr, str) and addr.startswith("0x") and len(addr) >= 42):
                continue
            clean_addr = addr.lower()
            if (entry.get("symbol") or sym_key).upper() == "WBNB":
                wbnb_addr = clean_addr
            elif entry.get("is_anchor_usd"):
                usd_stable_addrs.add(clean_addr)

    canonical_symbol_to_addr: Dict[str, str] = {}
    if quote_config:
        for sym_key, entry in (quote_config.get("quote_tokens", {}) or {}).items():
            if not isinstance(entry, dict):
                continue
            addr = entry.get("address", "")
            if isinstance(addr, str) and addr.startswith("0x") and len(addr) >= 42:
                sym = (entry.get("symbol") or sym_key).upper()
                canonical_symbol_to_addr[sym] = addr.lower()

    # Pass 0: read headers AND collect WBNB/quote trade price samples across the whole window.
    # This pass stores no raw log objects, only scalar price samples and lightweight headers.
    (
        headers_by_block,
        wbnb_prices_by_pool,
        wbnb_pool_stable_symbol,
        token_quote_samples,
        pool_quote_notional_raw,
        pool_quote_kind,
    ) = _read_headers_and_price_samples(
        segment_files,
        pool_meta=pool_meta,
        wbnb_addr=wbnb_addr,
        usd_stable_addrs=usd_stable_addrs,
        quote_tokens_map=quote_tokens_map,
    )

    all_blocks = sorted(headers_by_block.keys())
    start_block = all_blocks[0] if all_blocks else None
    end_block = all_blocks[-1] if all_blocks else None
    block_span = (end_block - start_block + 1) if all_blocks else 0

    timestamps = [_hex_or_int(h.get("timestamp")) for h in headers_by_block.values() if h.get("timestamp") is not None]
    start_ts = min(timestamps) if timestamps else None
    end_ts = max(timestamps) if timestamps else None
    covered_hours_naive_span = round((end_ts - start_ts) / 3600.0, 4) if (start_ts is not None and end_ts is not None and end_ts > start_ts) else 0.0

    coverage_intervals, covered_hours, coverage_gaps = compute_coverage_intervals(
        headers_by_block, gap_threshold_sec=coverage_gap_threshold_sec
    )

    # WBNB/USD conversion: pick the pool with the most trade samples as source.
    wbnb_pricing: Dict[str, Any] = {"status": "UNPRICED", "reason": None}
    wbnb_median_price: Optional[float] = None
    wbnb_source_pool: Optional[str] = None
    if wbnb_prices_by_pool:
        wbnb_source_pool = max(wbnb_prices_by_pool.items(), key=lambda kv: len(kv[1]))[0]
        prices = wbnb_prices_by_pool[wbnb_source_pool]
        wbnb_median_price = round(percentile(prices, 50), 6)
        wbnb_pricing = {
            "status": "PRICED",
            "source_pool": wbnb_source_pool,
            "source_pool_quote_symbol": wbnb_pool_stable_symbol.get(wbnb_source_pool),
            "sample_count": len(prices),
            "median_price_usd": wbnb_median_price,
            "p10_price_usd": round(percentile(prices, 10), 6) if len(prices) > 1 else round(prices[0], 6),
            "p90_price_usd": round(percentile(prices, 90), 6) if len(prices) > 1 else round(prices[0], 6),
            "all_candidate_pools": {p: len(v) for p, v in wbnb_prices_by_pool.items()},
        }
    elif not wbnb_addr:
        wbnb_pricing["reason"] = "WBNB_ADDRESS_NOT_CONFIGURED (config/bsc_quote_tokens.toml)"
    else:
        wbnb_pricing["reason"] = "NO_WBNB_STABLE_TRADE_OBSERVED_IN_WINDOW"

    # Finalize the zero-RPC price-backfill index upfront.
    pool_quote_notional_usd: Dict[str, float] = {}
    for pool_addr, raw_notional in pool_quote_notional_raw.items():
        kind = pool_quote_kind.get(pool_addr)
        if kind == "STABLE":
            pool_quote_notional_usd[pool_addr] = raw_notional
        elif kind == "WBNB" and wbnb_median_price:
            pool_quote_notional_usd[pool_addr] = raw_notional * wbnb_median_price
        else:
            pool_quote_notional_usd[pool_addr] = 0.0

    backfill_qualifying_pools = {
        p for p, usd in pool_quote_notional_usd.items() if usd >= backfill_min_pool_notional_usd
    }

    token_price_index: Dict[str, List[Tuple[int, float, str]]] = defaultdict(list)
    for token_tok, samples in token_quote_samples.items():
        for block_number, pool_addr, price_in_quote_units, quote_kind in samples:
            if pool_addr not in backfill_qualifying_pools:
                continue
            if quote_kind == "STABLE":
                price_usd = price_in_quote_units
            elif wbnb_median_price:
                price_usd = price_in_quote_units * wbnb_median_price
            else:
                continue
            token_price_index[token_tok].append((block_number, price_usd, pool_addr))
    # KNOWN, ACCEPTED DIVERGENCE (rev73 review, documented rather than "fixed" --
    # see below for why): _backfill_price()'s bisect_right() lookup picks exactly
    # one sample per (token, target_block) tie via this stable sort, so WHICH
    # same-block sample wins depends on token_price_index[token]'s insertion
    # order. The pre-chunking implementation collected these samples inline
    # during the per-tx-hash Pass 2 loop (grouped by tx, each tx's own legs
    # sorted by (transactionIndex, logIndex)); this Pass 0 collects them via a
    # single line-by-line scan of the raw segment files instead (required so
    # this pass never buffers per-tx state across the whole window -- the very
    # unbounded-memory pattern this rewrite fixes), which orders same-block
    # samples differently whenever a block's logs interleave multiple tx's
    # legs. Verified on real 2026-09-24 data: identical for chunk_size=999 and
    # chunk_size=2 (so this is NOT a chunking-boundary effect -- Pass 0 is a
    # single whole-window pass regardless of --chunk-size), same
    # closed_loop_count/strict_count/every classification count as the
    # pre-chunking implementation, with only a handful of STRICT/REJECTED
    # gross_profit_usd_before_gas / hourly USD sums differing by
    # ~1e-5-1e-3 out of ~100 (~1e-7-1e-5 relative) and a few events_sample[i]
    # backfill pricing_source entries naming a different (also-qualifying)
    # source pool. An earlier version of this fix tried a deterministic
    # secondary sort key (block, pool_addr): it did not reduce the divergence
    # from the pre-chunking implementation (confirmed: it moved
    # strict.gross_profit_usd_before_gas from a 3e-5 to a 1.3e-3 absolute
    # delta) since insertion order here was already fully deterministic and
    # chunk-size-independent -- there was no actual non-determinism to fix,
    # only a different, equally-arbitrary tie-break versus old code's
    # incidental tx-grouped one. True bit-for-bit equivalence would require
    # this pass to buffer per-tx state across the whole window, which is
    # exactly the memory blow-up --chunk-size/--max-rss-mb exist to prevent;
    # left as a known limitation rather than papered over.
    for token_tok in token_price_index:
        token_price_index[token_tok].sort(key=lambda x: x[0])

    def _backfill_price(token: str, target_block: Optional[int]) -> Tuple[Optional[float], Optional[Dict[str, Any]]]:
        if target_block is None:
            return None, None
        samples = token_price_index.get(token)
        if not samples:
            return None, None
        blocks = [s[0] for s in samples]
        idx = bisect.bisect_right(blocks, target_block) - 1
        if idx < 0:
            return None, None
        block_found, price_usd, pool_addr = samples[idx]
        return price_usd, {
            "pool": pool_addr,
            "price_block": block_found,
            "block_distance": target_block - block_found,
            "pool_window_notional_usd": round(pool_quote_notional_usd.get(pool_addr, 0.0), 2),
        }

    def _price_amount(
        token: str, amount_token: float, block_number: Optional[int] = None
    ) -> Tuple[Optional[float], str, Optional[str], Optional[Dict[str, Any]]]:
        if token in usd_stable_addrs:
            q_info = (quote_tokens_map or {}).get(token, {})
            price_usd = float(q_info.get("price_usd", 1.0) or 1.0)
            return round(amount_token * price_usd, 6), "PRICED", None, None
        if wbnb_addr and token == wbnb_addr:
            if wbnb_median_price is not None and wbnb_median_price > 0:
                return round(amount_token * wbnb_median_price, 6), "PRICED", None, None
            return None, "UNPRICED", wbnb_pricing.get("reason") or "WBNB_PRICE_UNAVAILABLE", None
        if quote_tokens_map and token in quote_tokens_map:
            sym_upper = (quote_tokens_map[token].get("symbol") or "").upper()
            return None, "UNPRICED", f"ANCHOR_NOT_USD_PEGGED_{sym_upper}", None
        backfill_price, backfill_source = _backfill_price(token, block_number)
        if backfill_price is not None:
            return round(amount_token * backfill_price, 6), "PRICED", None, backfill_source
        return None, "UNPRICED", "TOKEN_NOT_IN_QUOTE_CONFIG_NO_QUALIFYING_BACKFILL_POOL", None

    # Running state & aggregates across chunks (bounding memory to in-flight carryover state only).
    closed_loop_candidate_count = 0
    closed_loop_events_sample: List[Dict[str, Any]] = []
    priced_usd: List[float] = []
    net_priced_usd: List[float] = []
    path_incomplete_count = 0
    incomplete_reason_counts: Counter = Counter()
    path_incomplete_events_sample: List[Dict[str, Any]] = []
    not_closed_loop_count = 0
    single_swap_count = 0
    loop_integrity_reason_counts: Counter = Counter()
    amount_discontinuity_ratio_lt_0999_count = 0
    loop_integrity_rejected_events_sample: List[Dict[str, Any]] = []
    sandwich_candidates = 0
    rejection_reason_counts: Counter = Counter()
    venue_combo_counts: Counter = Counter()
    initiator_counter: Counter = Counter()
    initiator_profit_usd: Dict[str, float] = defaultdict(float)
    strict_initiator_counter: Counter = Counter()
    strict_first_pool_counter: Counter = Counter()
    strict_hourly: Dict[str, Dict[str, Any]] = {}
    tier_counts: Dict[str, int] = {"STRICT": 0, "LOOSE": 0, "REJECTED": 0}
    tier_net_priced_count: Dict[str, int] = {"STRICT": 0, "LOOSE": 0, "REJECTED": 0}
    tier_net_profit_sum: Dict[str, float] = {"STRICT": 0.0, "LOOSE": 0.0, "REJECTED": 0.0}
    tier_legacy_priced_count: Dict[str, int] = {"STRICT": 0, "LOOSE": 0, "REJECTED": 0}
    tier_legacy_profit_sum: Dict[str, float] = {"STRICT": 0.0, "LOOSE": 0.0, "REJECTED": 0.0}

    # Tracking for cross-chunk splits and residual rollback:
    settled_tx_record: Dict[str, Tuple[str, Any]] = {}
    cross_chunk_split_tx_hashes: Set[str] = set()

    segment_reports: List[Dict[str, Any]] = []
    carryover_logs_by_tx: Dict[str, List[Dict[str, Any]]] = {}
    num_chunk_starts = list(range(0, len(segment_files), chunk_size))

    aborted_due_to_max_rss = False
    abort_rss_mb = 0.0

    for chunk_pos, chunk_start in enumerate(num_chunk_starts):
        is_last_chunk = chunk_pos == len(num_chunk_starts) - 1
        chunk_files = segment_files[chunk_start : chunk_start + chunk_size]
        _chunk_headers, chunk_logs_by_tx, chunk_reports = read_segments(chunk_files)
        segment_reports.extend(chunk_reports)

        if carryover_logs_by_tx:
            merged_logs: Dict[str, List[Dict[str, Any]]] = {}
            for h, prior_logs in carryover_logs_by_tx.items():
                merged_logs[h] = prior_logs + chunk_logs_by_tx.pop(h, [])
            merged_logs.update(chunk_logs_by_tx)
            chunk_logs_by_tx = merged_logs
            carryover_logs_by_tx = {}

        if is_last_chunk:
            logs_to_settle = chunk_logs_by_tx
        else:
            tx_block: Dict[str, int] = {
                h: _hex_or_int(logs[0].get("blockNumber")) for h, logs in chunk_logs_by_tx.items()
            }
            max_block_this_chunk = max(tx_block.values()) if tx_block else 0
            settle_threshold = max_block_this_chunk - carryover_blocks
            logs_to_settle = {}
            for h, logs in chunk_logs_by_tx.items():
                if tx_block[h] <= settle_threshold:
                    logs_to_settle[h] = logs
                else:
                    carryover_logs_by_tx[h] = logs

        chunk_logs_by_block: Dict[int, List[Dict[str, Any]]] = defaultdict(list)

        for tx_hash, tx_logs in logs_to_settle.items():
            # Check for cross-chunk split
            if tx_hash in cross_chunk_split_tx_hashes:
                continue
            if tx_hash in settled_tx_record:
                # Already settled in a prior chunk! Mark as cross-chunk split and rollback previous verdict
                cross_chunk_split_tx_hashes.add(tx_hash)
                prev_cat, prev_meta = settled_tx_record[tx_hash]
                if prev_cat == "SINGLE_SWAP":
                    single_swap_count -= 1
                    rejection_reason_counts["SINGLE_SWAP"] -= 1
                elif prev_cat == "NOT_CLOSED_LOOP":
                    not_closed_loop_count -= 1
                    rejection_reason_counts["NOT_CLOSED_LOOP"] -= 1
                elif prev_cat == "PATH_INCOMPLETE":
                    path_incomplete_count -= 1
                    for r in prev_meta["reasons"]:
                        incomplete_reason_counts[r] -= 1
                        rejection_reason_counts[f"PATH_INCOMPLETE:{r}"] -= 1
                    path_incomplete_events_sample = [e for e in path_incomplete_events_sample if e["tx_hash"] != tx_hash]
                elif prev_cat == "LOOP_INTEGRITY":
                    for r in prev_meta["reasons"]:
                        loop_integrity_reason_counts[r] -= 1
                        rejection_reason_counts[r] -= 1
                    if prev_meta.get("lt_0999"):
                        amount_discontinuity_ratio_lt_0999_count -= 1
                    loop_integrity_rejected_events_sample = [e for e in loop_integrity_rejected_events_sample if e["tx_hash"] != tx_hash]
                elif prev_cat == "CLOSED_LOOP":
                    closed_loop_candidate_count -= 1
                    verdict = prev_meta["verdict"]
                    tier_counts[verdict] -= 1
                    if prev_meta.get("profit_usd") is not None:
                        pu = prev_meta["profit_usd"]
                        try:
                            priced_usd.remove(pu)
                        except ValueError:
                            pass
                        tier_legacy_priced_count[verdict] -= 1
                        tier_legacy_profit_sum[verdict] -= pu
                        initiator_profit_usd[prev_meta["initiator"]] -= pu
                    if prev_meta.get("net_profit_usd") is not None:
                        npu = prev_meta["net_profit_usd"]
                        try:
                            net_priced_usd.remove(npu)
                        except ValueError:
                            pass
                        tier_net_priced_count[verdict] -= 1
                        tier_net_profit_sum[verdict] -= npu
                    if verdict == "REJECTED" and prev_meta.get("reject_reason"):
                        rejection_reason_counts[prev_meta["reject_reason"]] -= 1
                    if verdict == "STRICT":
                        strict_initiator_counter[prev_meta["initiator"]] -= 1
                        if prev_meta.get("first_pool"):
                            strict_first_pool_counter[prev_meta["first_pool"]] -= 1
                        hour_key = prev_meta.get("hour_key")
                        if hour_key in strict_hourly:
                            strict_hourly[hour_key]["strict_count"] -= 1
                            if prev_meta.get("net_profit_usd") is None:
                                strict_hourly[hour_key]["unpriced_count"] -= 1
                            elif prev_meta["net_profit_usd"] > 0:
                                strict_hourly[hour_key]["positive_count"] -= 1
                                strict_hourly[hour_key]["positive_profit_usd_sum"] = round(
                                    strict_hourly[hour_key]["positive_profit_usd_sum"] - prev_meta["net_profit_usd"], 6
                                )
                    venue_combo_counts[prev_meta["venue_path"]] -= 1
                    initiator_counter[prev_meta["initiator"]] -= 1
                    closed_loop_events_sample = [e for e in closed_loop_events_sample if e["tx_hash"] != tx_hash]
                continue

            tx_logs_sorted = sorted(
                tx_logs,
                key=lambda l: (_hex_or_int(l.get("transactionIndex")), _hex_or_int(l.get("logIndex"))),
            )
            steps: List[Tuple[Optional[Dict[str, Any]], Optional[str], Dict[str, Any]]] = []
            for l in tx_logs_sorted:
                p_ev = parse_event_log(l)
                if not p_ev or p_ev.get("event_name") not in SWAP_EVENT_NAMES:
                    continue
                leg, reason = build_leg(p_ev, pool_meta)
                steps.append((leg, reason, p_ev))
                chunk_logs_by_block[p_ev.get("block_number", 0)].append(p_ev)

            if not steps:
                continue

            block_number = steps[0][2].get("block_number")
            unresolved_reasons = sorted({reason for leg, reason, _ in steps if reason is not None})
            resolved_legs = [leg for leg, reason, _ in steps if leg is not None]

            if unresolved_reasons:
                path_incomplete_count += 1
                for r in unresolved_reasons:
                    incomplete_reason_counts[r] += 1
                    rejection_reason_counts[f"PATH_INCOMPLETE:{r}"] += 1
                if len(path_incomplete_events_sample) < 200:
                    path_incomplete_events_sample.append(
                        {
                            "tx_hash": tx_hash,
                            "block_number": block_number,
                            "total_swap_logs": len(steps),
                            "resolved_leg_count": len(resolved_legs),
                            "reasons": unresolved_reasons,
                        }
                    )
                settled_tx_record[tx_hash] = ("PATH_INCOMPLETE", {"reasons": unresolved_reasons})
                continue

            if len(resolved_legs) < 2:
                single_swap_count += 1
                rejection_reason_counts["SINGLE_SWAP"] += 1
                settled_tx_record[tx_hash] = ("SINGLE_SWAP", None)
                continue

            chain_ok = all(
                resolved_legs[i]["token_out"] == resolved_legs[i + 1]["token_in"]
                for i in range(len(resolved_legs) - 1)
            )
            if not chain_ok:
                path_incomplete_count += 1
                chain_reasons = ["CHAIN_DISCONTINUITY_LIKELY_UNCAPTURED_VENUE"]
                incomplete_reason_counts["CHAIN_DISCONTINUITY_LIKELY_UNCAPTURED_VENUE"] += 1
                rejection_reason_counts["PATH_INCOMPLETE:CHAIN_DISCONTINUITY_LIKELY_UNCAPTURED_VENUE"] += 1
                if len(path_incomplete_events_sample) < 200:
                    path_incomplete_events_sample.append(
                        {
                            "tx_hash": tx_hash,
                            "block_number": block_number,
                            "total_swap_logs": len(steps),
                            "resolved_leg_count": len(resolved_legs),
                            "reasons": chain_reasons,
                        }
                    )
                settled_tx_record[tx_hash] = ("PATH_INCOMPLETE", {"reasons": chain_reasons})
                continue

            if resolved_legs[0]["token_in"] != resolved_legs[-1]["token_out"]:
                not_closed_loop_count += 1
                rejection_reason_counts["NOT_CLOSED_LOOP"] += 1
                settled_tx_record[tx_hash] = ("NOT_CLOSED_LOOP", None)
                continue

            amount_ratios: List[Optional[float]] = []
            for i in range(len(resolved_legs) - 1):
                prev_out = resolved_legs[i]["amount_out"]
                if prev_out:
                    amount_ratios.append(resolved_legs[i + 1]["amount_in"] / prev_out)
                else:
                    amount_ratios.append(None)
            amount_discontinuity = any(
                (r is None or r < continuity_ratio_min or r > continuity_ratio_max) for r in amount_ratios
            )
            same_pool_roundtrip = len({leg["pool"] for leg in resolved_legs}) == 1

            if amount_discontinuity or same_pool_roundtrip:
                integrity_reasons = []
                if same_pool_roundtrip:
                    integrity_reasons.append("SAME_POOL_ROUNDTRIP")
                if amount_discontinuity:
                    integrity_reasons.append("AMOUNT_DISCONTINUITY")
                is_lt_0999 = amount_discontinuity and any(r is not None and r < 0.999 for r in amount_ratios)
                for reason in integrity_reasons:
                    loop_integrity_reason_counts[reason] += 1
                    rejection_reason_counts[reason] += 1
                if is_lt_0999:
                    amount_discontinuity_ratio_lt_0999_count += 1
                if len(loop_integrity_rejected_events_sample) < 200:
                    loop_integrity_rejected_events_sample.append(
                        {
                            "tx_hash": tx_hash,
                            "block_number": block_number,
                            "leg_count": len(resolved_legs),
                            "pools": [leg["pool"] for leg in resolved_legs],
                            "reasons": integrity_reasons,
                            "ratios": [round(r, 6) if r is not None else None for r in amount_ratios],
                        }
                    )
                settled_tx_record[tx_hash] = ("LOOP_INTEGRITY", {"reasons": integrity_reasons, "lt_0999": is_lt_0999})
                continue

            # CLOSED LOOP
            first_leg = resolved_legs[0]
            last_leg = resolved_legs[-1]
            start_token = first_leg["token_in"]
            profit_raw = last_leg["amount_out"] - first_leg["amount_in"]

            meta_first = pool_meta.get(first_leg["pool"], {})
            if start_token == meta_first.get("token0", "").lower():
                token_dec = meta_first.get("token0_decimals", 18) or 18
                token_sym = meta_first.get("token0_symbol") or ""
            else:
                token_dec = meta_first.get("token1_decimals", 18) or 18
                token_sym = meta_first.get("token1_symbol") or ""

            profit_token = profit_raw / (10 ** token_dec)
            initiator = (first_leg.get("to") or first_leg.get("sender") or "unknown").lower()
            initiator_role = "to/recipient" if first_leg.get("to") else ("sender" if first_leg.get("sender") else "unknown")
            venue_path = "->".join(leg["venue"] for leg in resolved_legs)

            net_positions_raw: Dict[str, int] = defaultdict(int)
            net_positions_meta: Dict[str, Tuple[int, str]] = {}
            for leg in resolved_legs:
                net_positions_raw[leg["token_in"]] -= leg["amount_in"]
                net_positions_raw[leg["token_out"]] += leg["amount_out"]
                leg_pool_meta = pool_meta.get(leg["pool"], {})
                for tok in (leg["token_in"], leg["token_out"]):
                    if tok in net_positions_meta:
                        continue
                    if tok == (leg_pool_meta.get("token0") or "").lower():
                        net_positions_meta[tok] = (leg_pool_meta.get("token0_decimals", 18) or 18, leg_pool_meta.get("token0_symbol") or "")
                    elif tok == (leg_pool_meta.get("token1") or "").lower():
                        net_positions_meta[tok] = (leg_pool_meta.get("token1_decimals", 18) or 18, leg_pool_meta.get("token1_symbol") or "")
                    else:
                        net_positions_meta[tok] = (18, "")
            net_positions = {
                tok: {
                    "raw": raw,
                    "decimals": net_positions_meta.get(tok, (18, ""))[0],
                    "symbol": net_positions_meta.get(tok, (18, ""))[1],
                    "amount_token": raw / (10 ** net_positions_meta.get(tok, (18, ""))[0]),
                }
                for tok, raw in net_positions_raw.items()
                if raw != 0
            }

            strict = classify_strict_counterparty(resolved_legs)
            canonical_addr_for_symbol = canonical_symbol_to_addr.get((token_sym or "").upper())
            if canonical_addr_for_symbol is not None and canonical_addr_for_symbol != start_token:
                strict = {
                    "strict_verdict": "REJECTED",
                    "strict_reject_reason": "IMPERSONATED_QUOTE_TOKEN",
                    "strict_reason": (
                        f"start_token symbol '{token_sym}' collides with configured quote-token symbol "
                        f"but address {start_token} != configured {canonical_addr_for_symbol}; scam/impersonating token, not the real anchor."
                    ),
                    "evidence_level": "POOL_META_SYMBOL_VS_CONFIGURED_ADDRESS",
                    "counterparty_evidence": strict.get("counterparty_evidence", []),
                    "actor": strict.get("actor"),
                }

            # Price closed-loop event immediately
            profit_usd, pricing_status, pricing_reason, profit_pricing_source = _price_amount(
                start_token, profit_token, block_number
            )
            net_token_breakdown = []
            net_unpriced_tokens = []
            all_priced = True
            net_sum = 0.0
            for tok, pos in net_positions.items():
                usd, status, reason, source = _price_amount(tok, pos["amount_token"], block_number)
                net_token_breakdown.append({
                    "token": tok, "symbol": pos["symbol"], "amount_token": round(pos["amount_token"], 10),
                    "usd": usd, "pricing_status": status, "pricing_reason": reason, "pricing_source": source,
                })
                if status == "PRICED":
                    net_sum += usd
                else:
                    all_priced = False
                    net_unpriced_tokens.append({"token": tok, "symbol": pos["symbol"], "reason": reason})

            if net_token_breakdown and all_priced:
                net_profit_usd = round(net_sum, 6)
                net_pricing_status = "PRICED"
                net_pricing_reason = None
            elif not net_token_breakdown:
                net_profit_usd = 0.0
                net_pricing_status = "PRICED"
                net_pricing_reason = None
            else:
                net_profit_usd = None
                net_pricing_status = "UNPRICED"
                names = ", ".join(sorted({u["symbol"] or u["token"] for u in net_unpriced_tokens}))
                net_pricing_reason = f"无法折算，原因是以下币种缺少定价: {names}"

            ev = {
                "tx_hash": tx_hash,
                "block_number": block_number,
                "leg_count": len(resolved_legs),
                "venue_path": venue_path,
                "start_token": start_token,
                "start_token_symbol": token_sym,
                "profit_raw": profit_raw,
                "profit_token": profit_token,
                "profit_usd": profit_usd,
                "pricing_status": pricing_status,
                "pricing_reason": pricing_reason,
                "pricing_source": profit_pricing_source,
                "gas_accounting": "GROSS_BEFORE_GAS",
                "net_profit_usd": net_profit_usd,
                "net_pricing_status": net_pricing_status,
                "net_pricing_reason": net_pricing_reason,
                "net_token_breakdown": net_token_breakdown,
                "net_unpriced_tokens": net_unpriced_tokens,
                "initiator_approx": initiator,
                "initiator_approx_role": initiator_role,
                "initiator_approx_note": "tx.to not captured (logs-only stream); approximated from first leg's to/sender",
                "pools": [leg["pool"] for leg in resolved_legs],
                "strict_verdict": strict["strict_verdict"],
                "strict_reject_reason": strict["strict_reject_reason"],
                "strict_reason": strict["strict_reason"],
                "evidence_level": strict["evidence_level"],
                "counterparty_evidence": strict["counterparty_evidence"],
                "strict_actor": strict.get("actor"),
                "net_positions": net_positions,
            }

            # Update running state
            closed_loop_candidate_count += 1
            if profit_usd is not None:
                priced_usd.append(profit_usd)
            if net_profit_usd is not None:
                net_priced_usd.append(net_profit_usd)

            verdict = strict["strict_verdict"]
            tier_counts[verdict] += 1
            if net_profit_usd is not None:
                tier_net_priced_count[verdict] += 1
                tier_net_profit_sum[verdict] += net_profit_usd
            if profit_usd is not None:
                tier_legacy_priced_count[verdict] += 1
                tier_legacy_profit_sum[verdict] += profit_usd

            if verdict == "REJECTED":
                rejection_reason_counts[strict["strict_reject_reason"]] += 1

            hdr = headers_by_block.get(block_number) if block_number is not None else None
            ts = _hex_or_int(hdr.get("timestamp")) if hdr else None
            hour_key = (
                datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%dT%H:00:00Z")
                if ts is not None
                else "UNKNOWN_BLOCK_TIMESTAMP"
            )

            if verdict == "STRICT":
                strict_initiator_counter[initiator] += 1
                if resolved_legs:
                    strict_first_pool_counter[first_leg["pool"]] += 1
                bucket = strict_hourly.setdefault(
                    hour_key,
                    {"hour_utc": hour_key, "strict_count": 0, "positive_count": 0, "positive_profit_usd_sum": 0.0, "unpriced_count": 0},
                )
                bucket["strict_count"] += 1
                if net_profit_usd is None:
                    bucket["unpriced_count"] += 1
                elif net_profit_usd > 0:
                    bucket["positive_count"] += 1
                    bucket["positive_profit_usd_sum"] = round(bucket["positive_profit_usd_sum"] + net_profit_usd, 6)

            venue_combo_counts[venue_path] += 1
            initiator_counter[initiator] += 1
            if profit_usd is not None:
                initiator_profit_usd[initiator] += profit_usd

            if len(closed_loop_events_sample) < events_sample_limit:
                closed_loop_events_sample.append(ev)

            meta = {
                "verdict": verdict,
                "reject_reason": strict.get("strict_reject_reason"),
                "profit_usd": profit_usd,
                "net_profit_usd": net_profit_usd,
                "initiator": initiator,
                "first_pool": first_leg["pool"] if resolved_legs else None,
                "venue_path": venue_path,
                "hour_key": hour_key,
            }
            settled_tx_record[tx_hash] = ("CLOSED_LOOP", meta)

        sandwich_candidates += _count_sandwiches(chunk_logs_by_block)
        del chunk_logs_by_tx, logs_to_settle, chunk_logs_by_block, _chunk_headers

        if max_rss_mb is not None:
            current_rss = get_current_rss_mb()
            if current_rss > max_rss_mb:
                aborted_due_to_max_rss = True
                abort_rss_mb = current_rss
                print(
                    f"[!] Memory limit exceeded: current RSS {current_rss:.2f} MB > limit {max_rss_mb:.2f} MB. "
                    "Aborting cleanly with partial results."
                )
                break

    # Build tier stats
    def _tier_stats(verdict: str) -> Dict[str, Any]:
        count = tier_counts[verdict]
        priced_count = tier_net_priced_count[verdict]
        legacy_count = tier_legacy_priced_count[verdict]
        return {
            "tier": verdict,
            "count": count,
            "priced_count": priced_count,
            "unpriced_count": count - priced_count,
            "gross_profit_usd_before_gas": round(tier_net_profit_sum[verdict], 6) if priced_count else None,
            "gross_profit_usd_before_gas_start_token_only_legacy": round(tier_legacy_profit_sum[verdict], 6) if legacy_count else None,
            "legacy_priced_count": legacy_count,
            "gas_accounting": "GROSS_BEFORE_GAS",
            "profit_accounting": "NET_ACTOR_POSITION (sum of Sigma(out)-Sigma(in) per token across all legs, each token priced independently; see net_profit_usd)",
        }

    strict_stats = _tier_stats("STRICT")
    loose_stats = _tier_stats("LOOSE")
    rejected_from_closed_stats = _tier_stats("REJECTED")

    rejection_reason_counts["NOT_CLOSED_LOOP"] = not_closed_loop_count
    rejection_reason_counts["SINGLE_SWAP"] = single_swap_count

    loop_integrity = {
        "methodology": (
            "Applied to every start_token==end_token closed-loop candidate BEFORE strict "
            "counterparty classification. AMOUNT_DISCONTINUITY: some leg[i+1].amount_in / "
            f"leg[i].amount_out ratio falls outside [{continuity_ratio_min}, {continuity_ratio_max}] "
            "-- the next leg does not actually consume what the previous leg produced (a gap "
            "consistent with an uncaptured venue in between, or an unrelated second trade that "
            "happens to share start/end token). SAME_POOL_ROUNDTRIP: every leg in the loop uses "
            "the exact same pool address (a buy-then-sell inside one pool, e.g. a honeypot/rug "
            "probe) -- NOTE this narrower definition does not catch a pool repeated only partway "
            "through a >=3-leg loop; that residual gap is not covered by this check."
        ),
        "continuity_ratio_min": continuity_ratio_min,
        "continuity_ratio_max": continuity_ratio_max,
        "same_pool_roundtrip_count": loop_integrity_reason_counts.get("SAME_POOL_ROUNDTRIP", 0),
        "amount_discontinuity_count": loop_integrity_reason_counts.get("AMOUNT_DISCONTINUITY", 0),
        "amount_discontinuity_ratio_lt_0999_count": amount_discontinuity_ratio_lt_0999_count,
        "rejected_events_sample": loop_integrity_rejected_events_sample[:200],
    }

    # Concentration within STRICT
    def _top1_share_from_counter(counter: Counter, n: int) -> Dict[str, Any]:
        if n == 0:
            return {"n": 0, "top1_key": None, "top1_count": 0, "top1_share": None, "status": "DEGENERATE (n=0)"}
        top_key, top_count = counter.most_common(1)[0]
        status = "DEGENERATE" if n < min_strict_samples else "OK"
        return {
            "n": n,
            "top1_key": top_key,
            "top1_count": top_count,
            "top1_share": round(top_count / n, 4),
            "status": status,
        }

    strict_concentration = {
        "by_initiator_approx": _top1_share_from_counter(strict_initiator_counter, strict_stats["count"]),
        "by_first_pool": _top1_share_from_counter(strict_first_pool_counter, strict_stats["count"]),
    }

    # KNOWN-DEFECT FIX (rev73 review): a residual cross-chunk-split tx (settled once,
    # then re-seen with the same tx_hash in a later, non-adjacent chunk beyond the
    # carryover_blocks margin) rolls its earlier CLOSED_LOOP classification back out
    # of every running Counter/dict it had touched (rejection_reason_counts,
    # venue_combo_counts, initiator_counter, strict_hourly's bucket). A rollback
    # decrements a key to exactly 0 rather than deleting it, so -- unlike the
    # pre-chunking implementation, which only ever built these structures by
    # iterating the FINAL, already-filtered event lists (so a zero-count key could
    # never exist) -- a stray zero-count key/bucket could otherwise leak into
    # dict()/most_common() output below. Drop any hour bucket whose strict_count
    # rolled back to <= 0 before it reaches strict_hourly_distribution.
    strict_hourly_distribution = sorted(
        (b for b in strict_hourly.values() if b["strict_count"] > 0), key=lambda b: b["hour_utc"]
    )

    strict_tier_degenerate_reasons: List[str] = []
    if strict_stats["count"] < min_strict_samples:
        strict_tier_degenerate_reasons.append(
            f"strict_count={strict_stats['count']} < min_strict_samples={min_strict_samples} (diff={strict_stats['count'] - min_strict_samples})"
        )
    strict_tier_status = "DEGENERATE" if strict_tier_degenerate_reasons else "OK"

    strict_tiers = {
        "methodology": (
            "STRICT requires every Swap leg's decoded sender/to to stay within "
            "{actor=first-leg-sender, pools-used-in-this-loop} and the final leg's "
            "to/recipient to equal actor; LOOSE is closed-loop but indeterminate "
            "(missing field) or not proven to close back to actor; REJECTED is "
            "closed-loop with a proven external counterparty or an impersonated "
            "quote-token start_token. evidence_level on every event states which "
            "signal backed that verdict -- this is a Swap-event sender/recipient "
            "approximation, NOT RH incmkt's ERC20-Transfer-receipt-based STRICT "
            "(Transfer logs and tx.from/tx.to are not captured by this stream). "
            "Round 3: tier gross_profit_usd_before_gas is now NET-ACTOR-POSITION "
            "accounting (Sigma(out)-Sigma(in) per token across every leg, each "
            "priced independently, see each event's net_profit_usd/"
            "net_token_breakdown) -- the round-1/2 start_token-only figure is kept "
            "as gross_profit_usd_before_gas_start_token_only_legacy for comparison "
            "but is no longer the primary number, since it missed profit settled "
            "in a middle token of the loop."
        ),
        "strict": strict_stats,
        "loose": loose_stats,
        "rejected_from_closed_loop_candidates": rejected_from_closed_stats,
        "rejection_reason_counts": {k: v for k, v in rejection_reason_counts.items() if v > 0},
        "strict_concentration": strict_concentration,
        "strict_hourly_positive_profit_distribution_usd": strict_hourly_distribution,
        "strict_tier_status": strict_tier_status,
        "strict_tier_degenerate_reasons": strict_tier_degenerate_reasons,
        "min_strict_samples": min_strict_samples,
    }

    if priced_usd:
        profit_distribution_usd = {
            "status": "PRICED",
            "priced_count": len(priced_usd),
            "unpriced_count": closed_loop_candidate_count - len(priced_usd),
            "total_profit_usd": round(sum(priced_usd), 6),
            "p50_usd": round(percentile(priced_usd, 50), 6),
            "p90_usd": round(percentile(priced_usd, 90), 6),
            "max_usd": round(max(priced_usd), 6),
            "min_usd": round(min(priced_usd), 6),
            "mean_usd": round(sum(priced_usd) / len(priced_usd), 6),
        }
    else:
        reason_msg = (
            f"无法折算，原因是无有效闭环套利样本 (n={closed_loop_candidate_count})"
            if closed_loop_candidate_count == 0
            else "无法折算，原因是锚定代币配置表缺失或同窗口内未观测到WBNB/USDT等主池成交价"
        )
        profit_distribution_usd = {
            "status": "UNPRICED",
            "priced_count": 0,
            "unpriced_count": closed_loop_candidate_count,
            "total_profit_usd": None,
            "p50_usd": None,
            "p90_usd": None,
            "max_usd": None,
            "min_usd": None,
            "mean_usd": None,
            "reason": reason_msg,
        }

    # See the strict_hourly_distribution comment above: a rolled-back cross-chunk-split
    # tx can leave a stale count<=0 key in venue_combo_counts/initiator_counter, which
    # the pre-chunking implementation could never produce (it built these Counters
    # fresh from the final filtered event list). Filter those out here so a
    # zero/negative-count entry never appears where old code would have shown none.
    venue_combo_breakdown = [
        {"venue_path": vp, "count": c, "share": round(c / closed_loop_candidate_count, 4) if closed_loop_candidate_count else 0.0}
        for vp, c in venue_combo_counts.most_common()
        if c > 0
    ]

    top_10_initiators = [
        {
            "address_approx": addr,
            "count": c,
            "share": round(c / closed_loop_candidate_count, 4) if closed_loop_candidate_count else 0.0,
            "profit_usd_total": round(initiator_profit_usd.get(addr, 0.0), 4) if addr in initiator_profit_usd else None,
        }
        for addr, c in initiator_counter.most_common(10)
        if c > 0
    ]

    degenerate_reasons: List[str] = []
    if covered_hours < min_coverage_hours:
        degenerate_reasons.append(
            f"covered_hours={covered_hours} < min_coverage_hours={min_coverage_hours} (diff={round(covered_hours - min_coverage_hours, 4)})"
        )
    if closed_loop_candidate_count < min_closed_loops:
        degenerate_reasons.append(
            f"closed_loop_count={closed_loop_candidate_count} < min_closed_loops={min_closed_loops} (diff={closed_loop_candidate_count - min_closed_loops})"
        )
    if aborted_due_to_max_rss:
        degenerate_reasons.append(
            f"ABORTED_MAX_RSS_EXCEEDED (rss={abort_rss_mb:.2f}MB > limit={max_rss_mb:.2f}MB)"
        )
    overall_status = "DEGENERATE" if degenerate_reasons else "PASS"

    summary_statement = (
        f"block_range=[{start_block}..{end_block}] (span={block_span}); covered_hours={covered_hours} "
        f"(continuous intervals, gap_threshold_sec={coverage_gap_threshold_sec}, naive_span_hours={covered_hours_naive_span}); "
        f"closed_loop_count={closed_loop_candidate_count}; path_incomplete_count={path_incomplete_count}; "
        f"not_closed_loop_count={not_closed_loop_count}; single_swap_count={single_swap_count}; "
        f"cross_chunk_split_tx_count={len(cross_chunk_split_tx_hashes)}; "
        f"same_pool_roundtrip_count={loop_integrity['same_pool_roundtrip_count']}; "
        f"amount_discontinuity_count={loop_integrity['amount_discontinuity_count']}; "
        f"strict_count={strict_stats['count']}; loose_count={loose_stats['count']}; "
        f"rejected_from_closed_loop_count={rejected_from_closed_stats['count']}; "
        f"strict_tier_status={strict_tier_status}; "
        f"overall_status={overall_status}; degenerate_reasons={degenerate_reasons if degenerate_reasons else 'NONE'}"
    )

    truncated_segments = [s for s in segment_reports if s["truncated"]]

    report = {
        "schema_version": "bsc-realized-arb/1.0",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "overall_status": overall_status,
        "degenerate_reasons": degenerate_reasons,
        "summary_statement": summary_statement,
        "coverage": {
            "start_block": start_block,
            "end_block": end_block,
            "block_span": block_span,
            "start_ts_utc": datetime.fromtimestamp(start_ts, tz=timezone.utc).isoformat() if start_ts else None,
            "end_ts_utc": datetime.fromtimestamp(end_ts, tz=timezone.utc).isoformat() if end_ts else None,
            "covered_hours": covered_hours,
            "covered_hours_naive_span": covered_hours_naive_span,
            "coverage_gap_threshold_sec": coverage_gap_threshold_sec,
            "coverage_intervals": coverage_intervals,
            "coverage_gaps": coverage_gaps,
            "segment_files": [s.name for s in segment_files],
            "segment_read_reports": segment_reports,
            "truncated_segment_count": len(truncated_segments),
            "truncated_segments": truncated_segments,
            "chunk_size_segments": chunk_size,
            "carryover_blocks": carryover_blocks,
            "cross_chunk_split_tx_count": len(cross_chunk_split_tx_hashes),
            "cross_chunk_split_tx_hashes_sample": sorted(cross_chunk_split_tx_hashes)[:50],
        },
        "strict_tiers": strict_tiers,
        "loop_integrity": loop_integrity,
        "closed_loop_arbitrage": {
            "candidate_count": closed_loop_candidate_count,
            "gas_accounting": "GROSS_BEFORE_GAS",
            "profit_distribution_usd": profit_distribution_usd,
            "venue_combo_breakdown": venue_combo_breakdown,
            "top_10_initiators_approx": top_10_initiators,
            "events_sample": closed_loop_events_sample[:events_sample_limit],
        },
        "path_incomplete": {
            "count": path_incomplete_count,
            "reason_breakdown": {k: v for k, v in incomplete_reason_counts.items() if v > 0},
            "events_sample": path_incomplete_events_sample[:200],
        },
        "not_closed_loop_count": not_closed_loop_count,
        "single_swap_count": single_swap_count,
        "sandwich_candidates": {
            "count": sandwich_candidates,
            "methodology": "same block + same pool, front/back same to/sender address, opposite swap direction, 3 distinct tx_hash (front != mid != back)",
        },
        "wbnb_usd_pricing": wbnb_pricing,
        "limitations": {
            "no_transfer_logs": "Only Swap-family event logs are captured; no ERC20 Transfer logs, so transfer/sell taxes are not observable and not deducted.",
            "no_gas_data": "No transaction receipts are captured; gas cost is not deducted. All profit figures are GROSS_BEFORE_GAS.",
            "pancake_v3_http_whitelist_pool_count": v3_whitelist_count,
            "pancake_v3_coverage_note": (
                f"HTTP whitelist polls exactly {v3_whitelist_count} PancakeV3 pools; a leg through any other PancakeV3 pool "
                "produces no log at all and can only be inferred indirectly as a CHAIN_DISCONTINUITY in path_incomplete."
            ),
            "v4_infinity_cl_coverage_note": (
                f"PancakeV4 and PancakeInfinity CL are polled via one PoolManager singleton per venue covering all of that "
                f"venue's pools; pool_meta currently has {v4_infinity_resolved_poolid_count} pool_id->token0/token1 "
                + (
                    "entries for either venue, so every V4/Infinity leg is unresolved and forces its tx into "
                    "path_incomplete (reason V4_OR_INFINITY_POOL_ID_UNRESOLVED)."
                    if v4_infinity_resolved_poolid_count == 0
                    else "entries (from tools/bsc_pool_meta_v2_fetch.py's on-chain PoolKey probe); a leg whose pool_id is "
                    "not among them still falls into path_incomplete (reason V4_OR_INFINITY_POOL_ID_UNRESOLVED)."
                )
            ),
            "initiator_approximation": "tx.to is not available from a logs-only capture stream; top_10_initiators_approx uses the first leg's to/sender as a stated approximation, not the true transaction sender/contract.",
            "strict_tier_evidence_level": (
                "STRICT/LOOSE/REJECTED (see strict_tiers) are computed from each Swap event's own decoded "
                "sender/to fields (evidence_level=SWAP_SENDER_RECIPIENT_ONLY), NOT from ERC20 Transfer logs or "
                "transaction receipts (neither is captured -- see no_transfer_logs/no_gas_data above). This is "
                "weaker than RH incmkt's Transfer-receipt-based STRICT gate: a plain ERC20 transfer call that "
                "moves funds out of the loop without emitting a Swap event is invisible to this check and cannot "
                "be caught by it."
            ),
        },
    }

    if aborted_due_to_max_rss:
        report["partial_results"] = True
        report["partial_results_marker"] = True
        report["aborted_reason"] = f"Peak RSS {abort_rss_mb:.2f} MB exceeded --max-rss-mb={max_rss_mb:.2f} MB limit"

    return report


def main() -> None:
    parser = argparse.ArgumentParser(description="R14-BSCREAL: BSC realized closed-loop arbitrage reconstruction (Zero RPC).")
    parser.add_argument("--data-dir", default=str(DEFAULT_DATA_DIR))
    parser.add_argument(
        "--pool-meta",
        default=str(DEFAULT_META_FILE),
        help=(
            "Path to pool metadata JSON (default: data/bsc_pool_meta.json). "
            "NOTE: the fuller pool meta is bsc_pool_meta_v2.json (8860 pools) vs the old 3158-pool file; "
            "results differ 6–8x in closed_loop_count."
        ),
    )
    parser.add_argument("--quote-tokens", default=str(DEFAULT_QUOTE_TOKENS_FILE))
    parser.add_argument("--http-whitelist", default=str(DEFAULT_HTTP_WHITELIST_FILE))
    parser.add_argument("--output", default=str(DEFAULT_OUTPUT_FILE))
    parser.add_argument("--min-coverage-hours", type=float, default=DEFAULT_MIN_COVERAGE_HOURS)
    parser.add_argument("--min-closed-loops", type=int, default=DEFAULT_MIN_CLOSED_LOOPS)
    parser.add_argument("--coverage-gap-threshold-sec", type=float, default=DEFAULT_COVERAGE_GAP_THRESHOLD_SEC)
    parser.add_argument("--min-strict-samples", type=int, default=DEFAULT_MIN_STRICT_SAMPLES)
    parser.add_argument("--continuity-ratio-min", type=float, default=DEFAULT_CONTINUITY_RATIO_MIN)
    parser.add_argument("--continuity-ratio-max", type=float, default=DEFAULT_CONTINUITY_RATIO_MAX)
    parser.add_argument("--backfill-min-pool-notional-usd", type=float, default=DEFAULT_BACKFILL_MIN_POOL_NOTIONAL_USD)
    parser.add_argument("--chunk-size", type=int, default=DEFAULT_CHUNK_SIZE_SEGMENTS, help="Segment files processed per memory-bounded chunk")
    parser.add_argument("--carryover-blocks", type=int, default=DEFAULT_CARRYOVER_BLOCKS, help="Blocks a tx's partial logs wait for late HTTP-polled legs before settling")
    parser.add_argument(
        "--max-rss-mb",
        type=float,
        default=None,
        help="Maximum resident set size in MB; aborts cleanly with partial results if exceeded (default: disabled)",
    )
    parser.add_argument("--segments", nargs="*", help="Explicit sealed segment files to process")
    args = parser.parse_args()

    data_dir = Path(args.data_dir)
    segment_files = collect_segment_files(data_dir=data_dir, explicit_segments=args.segments, include_open=False)
    print(f"[*] Found {len(segment_files)} sealed segment file(s) for analysis.")

    meta_file = Path(args.pool_meta)
    if meta_file == DEFAULT_META_FILE and not meta_file.exists() and DEFAULT_META_FILE_V2.exists():
        meta_file = DEFAULT_META_FILE_V2
    pool_meta = load_pool_meta(meta_file)
    print(f"[*] Loaded pool metadata from {meta_file}: {len(pool_meta)} pool(s)")

    report = compute_realized_arb(
        segment_files=segment_files,
        pool_meta=pool_meta,
        quote_tokens_file=Path(args.quote_tokens) if args.quote_tokens else None,
        http_whitelist_file=Path(args.http_whitelist) if args.http_whitelist else None,
        min_coverage_hours=args.min_coverage_hours,
        min_closed_loops=args.min_closed_loops,
        coverage_gap_threshold_sec=args.coverage_gap_threshold_sec,
        min_strict_samples=args.min_strict_samples,
        continuity_ratio_min=args.continuity_ratio_min,
        continuity_ratio_max=args.continuity_ratio_max,
        backfill_min_pool_notional_usd=args.backfill_min_pool_notional_usd,
        chunk_size=args.chunk_size,
        carryover_blocks=args.carryover_blocks,
        max_rss_mb=args.max_rss_mb,
    )

    output_file = Path(args.output)
    output_file.parent.mkdir(parents=True, exist_ok=True)
    with open(output_file, "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2)

    print(f"[+] BSC Realized Arb reconstruction complete. Saved to {output_file}")
    print(f"    - Overall status: {report['overall_status']}")
    print(f"    - Summary: {report['summary_statement']}")


if __name__ == "__main__":
    main()
