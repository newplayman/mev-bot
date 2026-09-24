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
"""

import argparse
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
    DEFAULT_QUOTE_TOKENS_FILE,
    collect_segment_files,
    load_pool_meta,
    load_quote_tokens_config,
    parse_segment_line,
    resolve_quote_tokens,
)
from tools.bsc_event_topics import parse_event_log  # noqa: E402
from tools.probe_latency import percentile  # noqa: E402

DEFAULT_OUTPUT_FILE = ROOT / "reports" / "BSC_REALIZED_ARB.json"
DEFAULT_HTTP_WHITELIST_FILE = ROOT / "config" / "bsc_http_whitelist.toml"
DEFAULT_MIN_COVERAGE_HOURS = 3.0
DEFAULT_MIN_CLOSED_LOOPS = 30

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
        if a0 > 0 and a1 < 0:
            token_in, amount_in, token_out, amount_out = t0, a0, t1, abs(a1)
        elif a0 < 0 and a1 > 0:
            token_in, amount_in, token_out, amount_out = t1, a1, t0, abs(a0)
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
                        headers_by_block[bn] = row
                        headers_read += 1
                    elif rec_type == "log":
                        logs_read += 1
                        tx_h = (row.get("transactionHash") or "").lower()
                        if tx_h:
                            logs_by_tx[tx_h].append(row)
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
) -> Dict[str, Any]:
    quote_config = load_quote_tokens_config(quote_tokens_file)
    quote_tokens_map = resolve_quote_tokens(quote_config, pool_meta)
    whitelist_data = load_http_whitelist(http_whitelist_file)
    v3_whitelist_count = len(whitelist_data.get("singleton_addresses", {}).get("PancakeV3_Swap", []))
    # R14-BSCMETA2: count pool_id-keyed (32-byte hex, i.e. len==66) entries with
    # usable token0/token1 so the coverage note below is derived from the actual
    # pool_meta contents passed in, never a stale hardcoded claim.
    v4_infinity_resolved_poolid_count = sum(
        1
        for k, v in pool_meta.items()
        if isinstance(k, str) and len(k) == 66 and k.startswith("0x")
        and isinstance(v, dict) and v.get("token0") and v.get("token1")
    )

    # IMPORTANT: do NOT derive wbnb_addr/usd_stable_addrs by scanning
    # quote_tokens_map (resolve_quote_tokens()'s output). That map also infers
    # extra addresses from pool_meta entries whose token symbol string merely
    # *equals* "WBNB"/"USDT"/"USDC"/"BUSD" -- and BSC has many scam tokens
    # ticker-named exactly that. Scanning the merged map for `symbol=="WBNB"`
    # can silently overwrite wbnb_addr with a fake contract, which was
    # verified against this dataset (see tools/test_bsc_realized_arb.py and
    # BSC_REALIZED_ARB.json's wbnb_usd_pricing going UNPRICED despite real
    # WBNB/USDT volume being present). Instead, take WBNB/anchor-USD identity
    # only from the explicitly configured, human-verified addresses in
    # config/bsc_quote_tokens.toml's [quote_tokens.*] tables.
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

    headers_by_block, logs_by_tx, segment_reports = read_segments(segment_files)

    all_blocks = sorted(headers_by_block.keys())
    start_block = all_blocks[0] if all_blocks else None
    end_block = all_blocks[-1] if all_blocks else None
    block_span = (end_block - start_block + 1) if all_blocks else 0

    timestamps = [_hex_or_int(h.get("timestamp")) for h in headers_by_block.values() if h.get("timestamp") is not None]
    start_ts = min(timestamps) if timestamps else None
    end_ts = max(timestamps) if timestamps else None
    covered_hours = round((end_ts - start_ts) / 3600.0, 4) if (start_ts is not None and end_ts is not None and end_ts > start_ts) else 0.0

    # -------------------------------------------------------------------
    # Pass 1: WBNB/stable execution-price samples (from every resolvable leg,
    # regardless of whether its tx ends up closed-loop / incomplete / other).
    # -------------------------------------------------------------------
    wbnb_prices_by_pool: Dict[str, List[float]] = defaultdict(list)
    wbnb_pool_stable_symbol: Dict[str, str] = {}

    def maybe_record_wbnb_price(leg: Dict[str, Any]) -> None:
        if not wbnb_addr:
            return
        t_in, t_out = leg["token_in"], leg["token_out"]
        pool_addr = leg["pool"]
        meta = pool_meta.get(pool_addr, {})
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
            meta = pool_meta.get(pool_addr, {})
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

    # -------------------------------------------------------------------
    # Pass 2: per-tx path reconstruction.
    # -------------------------------------------------------------------
    closed_loop_events: List[Dict[str, Any]] = []
    path_incomplete_events: List[Dict[str, Any]] = []
    not_closed_loop_count = 0
    single_swap_count = 0

    for tx_hash, tx_logs in logs_by_tx.items():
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
            if leg is not None:
                maybe_record_wbnb_price(leg)

        if not steps:
            continue

        block_number = steps[0][2].get("block_number")
        unresolved_reasons = sorted({reason for leg, reason, _ in steps if reason is not None})
        resolved_legs = [leg for leg, reason, _ in steps if leg is not None]

        if unresolved_reasons:
            path_incomplete_events.append(
                {
                    "tx_hash": tx_hash,
                    "block_number": block_number,
                    "total_swap_logs": len(steps),
                    "resolved_leg_count": len(resolved_legs),
                    "reasons": unresolved_reasons,
                }
            )
            continue

        if len(resolved_legs) < 2:
            single_swap_count += 1
            continue

        chain_ok = all(
            resolved_legs[i]["token_out"] == resolved_legs[i + 1]["token_in"]
            for i in range(len(resolved_legs) - 1)
        )
        if not chain_ok:
            path_incomplete_events.append(
                {
                    "tx_hash": tx_hash,
                    "block_number": block_number,
                    "total_swap_logs": len(steps),
                    "resolved_leg_count": len(resolved_legs),
                    "reasons": ["CHAIN_DISCONTINUITY_LIKELY_UNCAPTURED_VENUE"],
                }
            )
            continue

        if resolved_legs[0]["token_in"] != resolved_legs[-1]["token_out"]:
            not_closed_loop_count += 1
            continue

        # CLOSED LOOP.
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

        closed_loop_events.append(
            {
                "tx_hash": tx_hash,
                "block_number": block_number,
                "leg_count": len(resolved_legs),
                "venue_path": venue_path,
                "start_token": start_token,
                "start_token_symbol": token_sym,
                "profit_raw": profit_raw,
                "profit_token": profit_token,
                "initiator_approx": initiator,
                "initiator_approx_role": initiator_role,
                "initiator_approx_note": "tx.to not captured (logs-only stream); approximated from first leg's to/sender",
                "pools": [leg["pool"] for leg in resolved_legs],
            }
        )

    # -------------------------------------------------------------------
    # WBNB/USD conversion: pick the pool with the most trade samples as source.
    # -------------------------------------------------------------------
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

    # -------------------------------------------------------------------
    # Price each closed-loop event's profit into USD where possible.
    # -------------------------------------------------------------------
    priced_usd: List[float] = []
    for ev in closed_loop_events:
        start_token = ev["start_token"]
        profit_token = ev["profit_token"]
        profit_usd = None
        pricing_status = "UNPRICED"
        pricing_reason = None
        # Classify start_token against the CANONICAL (configured-address-only)
        # wbnb_addr/usd_stable_addrs sets, not quote_tokens_map's symbol field
        # (which can label an unrelated scam token "WBNB"/"USDT" -- see the
        # comment above where wbnb_addr/usd_stable_addrs are built).
        if start_token in usd_stable_addrs:
            q_info = (quote_tokens_map or {}).get(start_token, {})
            price_usd = float(q_info.get("price_usd", 1.0) or 1.0)
            profit_usd = round(profit_token * price_usd, 6)
            pricing_status = "PRICED"
        elif wbnb_addr and start_token == wbnb_addr:
            if wbnb_median_price is not None and wbnb_median_price > 0:
                profit_usd = round(profit_token * wbnb_median_price, 6)
                pricing_status = "PRICED"
            else:
                pricing_reason = wbnb_pricing.get("reason") or "WBNB_PRICE_UNAVAILABLE"
        elif quote_tokens_map and start_token in quote_tokens_map:
            sym_upper = (quote_tokens_map[start_token].get("symbol") or "").upper()
            pricing_reason = f"ANCHOR_NOT_USD_PEGGED_{sym_upper}"
        else:
            pricing_reason = "TOKEN_NOT_IN_QUOTE_CONFIG"

        ev["profit_usd"] = profit_usd
        ev["pricing_status"] = pricing_status
        ev["pricing_reason"] = pricing_reason
        ev["gas_accounting"] = "GROSS_BEFORE_GAS"
        if profit_usd is not None:
            priced_usd.append(profit_usd)

    n_closed = len(closed_loop_events)
    n_incomplete = len(path_incomplete_events)

    if priced_usd:
        profit_distribution_usd = {
            "status": "PRICED",
            "priced_count": len(priced_usd),
            "unpriced_count": n_closed - len(priced_usd),
            "total_profit_usd": round(sum(priced_usd), 6),
            "p50_usd": round(percentile(priced_usd, 50), 6),
            "p90_usd": round(percentile(priced_usd, 90), 6),
            "max_usd": round(max(priced_usd), 6),
            "min_usd": round(min(priced_usd), 6),
            "mean_usd": round(sum(priced_usd) / len(priced_usd), 6),
        }
    else:
        reason_msg = (
            f"无法折算，原因是无有效闭环套利样本 (n={n_closed})"
            if n_closed == 0
            else "无法折算，原因是锚定代币配置表缺失或同窗口内未观测到WBNB/USDT等主池成交价"
        )
        profit_distribution_usd = {
            "status": "UNPRICED",
            "priced_count": 0,
            "unpriced_count": n_closed,
            "total_profit_usd": None,
            "p50_usd": None,
            "p90_usd": None,
            "max_usd": None,
            "min_usd": None,
            "mean_usd": None,
            "reason": reason_msg,
        }

    # Venue-combination breakdown.
    venue_combo_counts = Counter(ev["venue_path"] for ev in closed_loop_events)
    venue_combo_breakdown = [
        {"venue_path": vp, "count": c, "share": round(c / n_closed, 4) if n_closed else 0.0}
        for vp, c in venue_combo_counts.most_common()
    ]

    # PATH_INCOMPLETE reason breakdown.
    incomplete_reason_counts: Counter = Counter()
    for ev in path_incomplete_events:
        for r in ev["reasons"]:
            incomplete_reason_counts[r] += 1

    # Top-10 by initiator (approximate).
    initiator_counter: Counter = Counter()
    initiator_profit_usd: Dict[str, float] = defaultdict(float)
    for ev in closed_loop_events:
        initiator_counter[ev["initiator_approx"]] += 1
        if ev.get("profit_usd") is not None:
            initiator_profit_usd[ev["initiator_approx"]] += ev["profit_usd"]

    top_10_initiators = [
        {
            "address_approx": addr,
            "count": c,
            "share": round(c / n_closed, 4) if n_closed else 0.0,
            "profit_usd_total": round(initiator_profit_usd.get(addr, 0.0), 4) if addr in initiator_profit_usd else None,
        }
        for addr, c in initiator_counter.most_common(10)
    ]

    # -------------------------------------------------------------------
    # Sandwich candidates: same block, same pool, front/back same address,
    # opposite direction, three distinct tx hashes.
    # -------------------------------------------------------------------
    logs_by_block: Dict[int, List[Dict[str, Any]]] = defaultdict(list)
    for tx_logs in logs_by_tx.values():
        for l in tx_logs:
            p_ev = parse_event_log(l)
            if p_ev and p_ev.get("event_name") in SWAP_EVENT_NAMES:
                bn = p_ev.get("block_number", 0)
                logs_by_block[bn].append(p_ev)

    sandwich_candidates = 0
    for bn, evs in logs_by_block.items():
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

    # -------------------------------------------------------------------
    # DEGENERATE gating (Anti-Falsification Rule 3).
    # -------------------------------------------------------------------
    degenerate_reasons: List[str] = []
    if covered_hours < min_coverage_hours:
        degenerate_reasons.append(
            f"covered_hours={covered_hours} < min_coverage_hours={min_coverage_hours} (diff={round(covered_hours - min_coverage_hours, 4)})"
        )
    if n_closed < min_closed_loops:
        degenerate_reasons.append(
            f"closed_loop_count={n_closed} < min_closed_loops={min_closed_loops} (diff={n_closed - min_closed_loops})"
        )
    overall_status = "DEGENERATE" if degenerate_reasons else "PASS"
    summary_statement = (
        f"block_range=[{start_block}..{end_block}] (span={block_span}); covered_hours={covered_hours}; "
        f"closed_loop_count={n_closed}; path_incomplete_count={n_incomplete}; "
        f"not_closed_loop_count={not_closed_loop_count}; single_swap_count={single_swap_count}; "
        f"overall_status={overall_status}; degenerate_reasons={degenerate_reasons if degenerate_reasons else 'NONE'}"
    )

    truncated_segments = [s for s in segment_reports if s["truncated"]]

    return {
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
            "segment_files": [s.name for s in segment_files],
            "segment_read_reports": segment_reports,
            "truncated_segment_count": len(truncated_segments),
            "truncated_segments": truncated_segments,
        },
        "closed_loop_arbitrage": {
            "candidate_count": n_closed,
            "gas_accounting": "GROSS_BEFORE_GAS",
            "profit_distribution_usd": profit_distribution_usd,
            "venue_combo_breakdown": venue_combo_breakdown,
            "top_10_initiators_approx": top_10_initiators,
            "events_sample": closed_loop_events[:200],
        },
        "path_incomplete": {
            "count": n_incomplete,
            "reason_breakdown": dict(incomplete_reason_counts),
            "events_sample": path_incomplete_events[:200],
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
        },
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="R14-BSCREAL: BSC realized closed-loop arbitrage reconstruction (Zero RPC).")
    parser.add_argument("--data-dir", default=str(DEFAULT_DATA_DIR))
    parser.add_argument("--pool-meta", default=str(DEFAULT_META_FILE))
    parser.add_argument("--quote-tokens", default=str(DEFAULT_QUOTE_TOKENS_FILE))
    parser.add_argument("--http-whitelist", default=str(DEFAULT_HTTP_WHITELIST_FILE))
    parser.add_argument("--output", default=str(DEFAULT_OUTPUT_FILE))
    parser.add_argument("--min-coverage-hours", type=float, default=DEFAULT_MIN_COVERAGE_HOURS)
    parser.add_argument("--min-closed-loops", type=int, default=DEFAULT_MIN_CLOSED_LOOPS)
    parser.add_argument("--segments", nargs="*", help="Explicit sealed segment files to process")
    args = parser.parse_args()

    data_dir = Path(args.data_dir)
    segment_files = collect_segment_files(data_dir=data_dir, explicit_segments=args.segments, include_open=False)
    print(f"[*] Found {len(segment_files)} sealed segment file(s) for analysis.")

    pool_meta = load_pool_meta(Path(args.pool_meta))
    report = compute_realized_arb(
        segment_files=segment_files,
        pool_meta=pool_meta,
        quote_tokens_file=Path(args.quote_tokens) if args.quote_tokens else None,
        http_whitelist_file=Path(args.http_whitelist) if args.http_whitelist else None,
        min_coverage_hours=args.min_coverage_hours,
        min_closed_loops=args.min_closed_loops,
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
