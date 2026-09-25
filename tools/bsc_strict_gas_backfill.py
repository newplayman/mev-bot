#!/usr/bin/env python3
"""
R15-BSCSTRICT round 5: real gas deduction + real tx.from/tx.to backfill for
the STRICT/LOOSE tiers (one-off enrichment tool, NOT part of the zero-RPC
pipeline -- gas cost and the true transaction sender/contract are simply not
observable from a Swap-event-only capture stream, so this step deliberately
uses the audited BSC Alchemy client, budgeted and CU-audited).

For every STRICT/LOOSE closed-loop tx, pulls the real receipt via
eth_getBlockReceipts (batched by block -- ALL receipts in that block in one
call, so a block hosting several qualifying tx costs the same as one hosting
a single tx). Blocks are processed in DESCENDING qualifying-tx-count order to
maximize tx coverage per CU spent under the hard --run-cu-cap (default
150,000 CU; the client's own RunBudgetExceeded stops the run the moment the
NEXT call would exceed the cap -- coverage is then reported honestly, not
silently truncated). A transient network error (observed once in production:
http.client.IncompleteRead from a large block's response body) is retried up
to 3x then that single block is skipped, never crashes the whole run; a
checkpoint is written to --output every 250 blocks so a fatal crash does not
discard CU already spent.

For each covered tx:
  - gas_usd = gasUsed * effectiveGasPrice (wei) / 1e18 (BNB) * wbnb_median_price
    (the analyzer's own already-computed WBNB/USD median for this window).
  - net_profit_after_gas_usd = net_profit_usd - gas_usd (only when
    net_profit_usd is itself PRICED; gas_usd is still reported even when it
    isn't, since gas is independently observable).
  - real tx.from / tx.to replace initiator_approx. actor_role compares the
    zero-RPC strict_actor (from Swap-event sender/to) against tx.from/tx.to:
    "tx.to" if it matches the contract called, "tx.from" if it matches the
    EOA sender, "NEITHER" if it matches neither (reported as observed, not
    forced).

Usage:
  python3 tools/bsc_strict_gas_backfill.py \
      --pool-meta ~/r14_artifacts/bscmeta2/bsc_pool_meta_v2.json \
      --data-dir ~/Documents/ChatGPT/work/ATS_R14BSCINT_wt/data/bsc_forward \
      --quote-tokens config/bsc_quote_tokens.toml \
      --http-whitelist config/bsc_http_whitelist.toml \
      --output ~/r14_artifacts/bscstrict/BSC_REALIZED_STRICT_R15d.json \
      --run-cu-cap 150000
"""

import argparse
import json
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools.bsc_alchemy_client import BSCAlchemyClient, RunBudgetExceeded  # noqa: E402
from tools.bsc_forward_analyze import collect_segment_files, load_pool_meta  # noqa: E402
from tools.bsc_realized_arb import compute_realized_arb  # noqa: E402


def _hex_or_int(v: Any) -> int:
    if v is None:
        return 0
    if isinstance(v, int):
        return v
    if isinstance(v, str) and v.startswith("0x"):
        return int(v, 16)
    return int(v)


def compute_gas_cost(gas_used: int, effective_gas_price_wei: int, wbnb_median_price: Optional[float]) -> Dict[str, Optional[float]]:
    """Pure, zero-network gas-cost conversion: gasUsed * effectiveGasPrice
    (wei) -> BNB -> USD via the analyzer's own already-computed WBNB/USD
    median price for the window. Returns gas_usd=None (not 0.0) when no
    median price is available -- gas is genuinely un-convertible, not free."""
    gas_bnb = (gas_used * effective_gas_price_wei) / 1e18
    gas_usd = round(gas_bnb * wbnb_median_price, 6) if wbnb_median_price else None
    return {"gas_bnb": gas_bnb, "gas_usd": gas_usd}


def determine_actor_role(strict_actor: Optional[str], tx_from: str, tx_to: str) -> str:
    """Pure, zero-network classification of the zero-RPC strict_actor (from
    Swap-event sender/to fields) against the REAL tx.from/tx.to pulled from a
    receipt. "tx.to" when the actor is the contract that was called (the
    common case for an arb bot with its own contract); "tx.from" when the
    actor is the EOA itself (no intermediary contract); "NEITHER" when it
    matches neither -- reported as observed, never forced to one side."""
    sa = (strict_actor or "").lower()
    if not sa:
        return "UNKNOWN_NO_STRICT_ACTOR"
    if sa == (tx_to or "").lower():
        return "tx.to"
    if sa == (tx_from or "").lower():
        return "tx.from"
    return "NEITHER"


def _enrich_and_aggregate(
    report: Dict[str, Any],
    target_events: List[Dict[str, Any]],
    tx_gas_data: Dict[str, Dict[str, Any]],
    min_strict_samples: int,
    run_cu_cap: int,
    cu_used: int,
    stopped_reason: Optional[str],
    covered_blocks: int,
    covered_tx: int,
    total_target_tx: int,
    total_target_blocks: int,
) -> Dict[str, Any]:
    """Enriches STRICT/LOOSE events with gas + real actor (in place) and
    builds the gas_and_actor_backfill report section. Pure w.r.t. network --
    only consumes tx_gas_data already fetched by the caller."""
    for ev in target_events:
        gd = tx_gas_data.get(ev["tx_hash"])
        if gd is None:
            ev["gas_usd"] = None
            ev["gas_coverage"] = "NOT_COVERED_BUDGET_EXHAUSTED"
            ev["net_profit_after_gas_usd"] = None
            ev["tx_from"] = None
            ev["tx_to"] = None
            ev["actor_role_real"] = None
            continue
        ev["gas_usd"] = gd["gas_usd"]
        ev["gas_coverage"] = "COVERED"
        ev["gas_used"] = gd["gas_used"]
        ev["effective_gas_price_wei"] = gd["effective_gas_price_wei"]
        ev["tx_status"] = gd["tx_status"]
        if ev.get("net_profit_usd") is not None and gd["gas_usd"] is not None:
            ev["net_profit_after_gas_usd"] = round(ev["net_profit_usd"] - gd["gas_usd"], 6)
        else:
            ev["net_profit_after_gas_usd"] = None
        ev["tx_from"] = gd["tx_from"]
        ev["tx_to"] = gd["tx_to"]
        ev["actor_role_real"] = determine_actor_role(ev.get("strict_actor"), gd["tx_from"], gd["tx_to"])
        # Replace initiator_approx with the real tx.to (the arbitrage contract
        # actually invoked), per instruction -- the old field was only ever a
        # documented approximation from the first leg's Swap sender/to.
        ev["initiator_approx"] = gd["tx_to"]
        ev["initiator_approx_note"] = "REPLACED with real tx.to (round 5, eth_getBlockReceipts)"

    def _tier_gas_stats(verdict: str) -> Dict[str, Any]:
        evs = [e for e in target_events if e["strict_verdict"] == verdict]
        covered = [e for e in evs if e["gas_coverage"] == "COVERED"]
        before_gas_priced = [e["net_profit_usd"] for e in covered if e.get("net_profit_usd") is not None]
        after_gas_priced = [e["net_profit_after_gas_usd"] for e in covered if e.get("net_profit_after_gas_usd") is not None]
        positive_after_gas = [v for v in after_gas_priced if v > 0]
        return {
            "tier": verdict,
            "count": len(evs),
            "gas_covered_count": len(covered),
            "gas_coverage_ratio": round(len(covered) / len(evs), 4) if evs else None,
            "gross_profit_usd_before_gas": round(sum(before_gas_priced), 6) if before_gas_priced else None,
            "before_gas_priced_count": len(before_gas_priced),
            "net_profit_after_gas_usd_total": round(sum(after_gas_priced), 6) if after_gas_priced else None,
            "after_gas_priced_count": len(after_gas_priced),
            "positive_after_gas_count": len(positive_after_gas),
            "positive_after_gas_sum_usd": round(sum(positive_after_gas), 6) if positive_after_gas else None,
        }

    strict_gas_stats = _tier_gas_stats("STRICT")
    loose_gas_stats = _tier_gas_stats("LOOSE")

    strict_covered = [e for e in target_events if e["strict_verdict"] == "STRICT" and e["gas_coverage"] == "COVERED"]
    n_strict_covered = len(strict_covered)
    to_counts: Counter = Counter(e["tx_to"] for e in strict_covered)
    top5 = to_counts.most_common(5)
    real_actor_concentration = {
        "n": n_strict_covered,
        "status": "DEGENERATE" if n_strict_covered < min_strict_samples else "OK",
        "top1_address": top5[0][0] if top5 else None,
        "top1_count": top5[0][1] if top5 else 0,
        "top1_share": round(top5[0][1] / n_strict_covered, 4) if top5 and n_strict_covered else None,
        "top5": [{"address": a, "count": c, "share": round(c / n_strict_covered, 4) if n_strict_covered else None} for a, c in top5],
    }

    hourly: Dict[str, Dict[str, Any]] = {}
    coverage_intervals = report["coverage"]["coverage_intervals"]

    def _hour_for_ts(ts: int) -> str:
        return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%dT%H:00:00Z")

    def _approx_ts_for_block(bn: int) -> Optional[int]:
        """Block->timestamp isn't directly exposed by compute_realized_arb's
        return value; approximated by linear interpolation within the
        covering coverage_interval. Coarse but adequate for an hourly bucket
        label, and documented as such."""
        for iv in coverage_intervals:
            if iv["start_block"] <= bn <= iv["end_block"]:
                start_ts = int(datetime.fromisoformat(iv["start_ts_utc"]).timestamp())
                end_ts = int(datetime.fromisoformat(iv["end_ts_utc"]).timestamp())
                span_blocks = max(iv["end_block"] - iv["start_block"], 1)
                frac = (bn - iv["start_block"]) / span_blocks
                return int(start_ts + frac * (end_ts - start_ts))
        return None

    for ev in strict_covered:
        ts = _approx_ts_for_block(ev["block_number"])
        hour_key = _hour_for_ts(ts) if ts is not None else "UNKNOWN"
        bucket = hourly.setdefault(hour_key, {"hour_utc": hour_key, "strict_gas_covered_count": 0, "net_profit_after_gas_usd_sum": 0.0, "priced_count": 0})
        bucket["strict_gas_covered_count"] += 1
        v = ev.get("net_profit_after_gas_usd")
        if v is not None:
            bucket["priced_count"] += 1
            bucket["net_profit_after_gas_usd_sum"] = round(bucket["net_profit_after_gas_usd_sum"] + v, 6)
    hourly_distribution = sorted(hourly.values(), key=lambda b: b["hour_utc"])

    unpriced_reason_counts: Counter = Counter()
    for e in target_events:
        if e.get("net_profit_usd") is None:
            for u in e.get("net_unpriced_tokens", []):
                unpriced_reason_counts[u.get("reason") or "UNKNOWN"] += 1

    degenerate_reasons = []
    if strict_gas_stats["gas_covered_count"] < min_strict_samples:
        degenerate_reasons.append(
            f"STRICT gas_covered_count={strict_gas_stats['gas_covered_count']} < min_strict_samples={min_strict_samples}"
        )

    block_coverage_ratio = round(covered_blocks / total_target_blocks, 4) if total_target_blocks else 1.0
    combined_covered_tx = sum(1 for e in target_events if e["gas_coverage"] == "COVERED")
    tx_coverage_ratio = round(combined_covered_tx / total_target_tx, 4) if total_target_tx else 1.0

    return {
        "methodology": (
            "Real gas (gasUsed * effectiveGasPrice) and real tx.from/tx.to pulled via "
            "eth_getBlockReceipts (Alchemy, BSC-dedicated key, audited/CU-capped), batched "
            "by block and processed in descending qualifying-tx-count order to maximize "
            "coverage per CU under --run-cu-cap. gas_usd converts via the analyzer's own "
            "already-computed WBNB/USD median for this window. net_profit_after_gas_usd is "
            "the primary bottom-line figure; STRICT/LOOSE events NOT covered by the CU "
            "budget report gas_coverage=NOT_COVERED_BUDGET_EXHAUSTED and are excluded from "
            "the after-gas sums (not assumed zero-gas)."
        ),
        "run_cu_cap": run_cu_cap,
        "cu_used": cu_used,
        "stopped_reason": stopped_reason,
        "target_tx_total": total_target_tx,
        "target_blocks_total_this_run": total_target_blocks,
        "covered_blocks_this_run": covered_blocks,
        "covered_tx_this_run": covered_tx,
        "combined_covered_tx": combined_covered_tx,
        "block_coverage_ratio_this_run": block_coverage_ratio,
        "tx_coverage_ratio": tx_coverage_ratio,
        "strict": strict_gas_stats,
        "loose": loose_gas_stats,
        "real_actor_concentration_strict_tx_to": real_actor_concentration,
        "strict_hourly_net_profit_after_gas_usd": hourly_distribution,
        "still_unpriced": {
            "strict_count": sum(1 for e in target_events if e["strict_verdict"] == "STRICT" and e.get("net_profit_usd") is None),
            "loose_count": sum(1 for e in target_events if e["strict_verdict"] == "LOOSE" and e.get("net_profit_usd") is None),
            "reason_counts": dict(unpriced_reason_counts),
        },
        "degenerate_reasons": degenerate_reasons,
        "status": "DEGENERATE" if degenerate_reasons else "OK",
    }


def load_quote_addrs(quote_tokens_file: Path) -> Set[str]:
    """Address-only (never symbol) set of configured quote/anchor tokens
    (WBNB + all is_anchor_usd stables), exactly as bsc_realized_arb.py's own
    wbnb_addr/usd_stable_addrs are built from config/bsc_quote_tokens.toml."""
    import tomllib
    with open(quote_tokens_file, "rb") as f:
        cfg = tomllib.load(f)
    addrs: Set[str] = set()
    for entry in (cfg.get("quote_tokens", {}) or {}).values():
        addr = entry.get("address", "")
        if isinstance(addr, str) and addr.startswith("0x") and len(addr) >= 42:
            addrs.add(addr.lower())
    return addrs


def dominant_middle_token(ev: Dict[str, Any], quote_addrs: Set[str]) -> Tuple[Optional[str], Optional[str]]:
    """R15-BSCSTRICT round 8 (主审 finding: grouping by start_token has weak
    discrimination since most closed loops trivially start/end on WBNB/USDT
    -- nearly every contract would look "concentrated" on the same token by
    definition). Groups by the loop's actual non-quote-token MIDDLE hop
    instead (e.g. 0x6bc38558... in the 0xf72f6b24... finding), which is
    exactly what a hook-drain pool would target. Picks the non-quote token
    in net_positions with the largest absolute human amount (the
    economically dominant middle leg); returns (token, symbol). If every
    net-position token is itself a quote token (a real but rare case -- the
    whole loop's residual sits directly in WBNB/a stable, no non-quote hop),
    returns (None, None) rather than silently falling back to start_token."""
    best_token = None
    best_symbol = None
    best_abs = -1.0
    for tok, pos in (ev.get("net_positions") or {}).items():
        if tok in quote_addrs:
            continue
        amt = abs(pos.get("amount_token", 0.0))
        if amt > best_abs:
            best_abs = amt
            best_token = tok
            best_symbol = pos.get("symbol")
    return best_token, best_symbol


def losing_contract_analysis(
    target_events: List[Dict[str, Any]],
    pool_meta: Dict[str, Any],
    quote_addrs: Set[str],
    threshold: float,
) -> Dict[str, Any]:
    """R15-BSCSTRICT round 6 (round 8 revision, see dominant_middle_token()):
    transparent per-contract (real tx.to) layer. 主审 finding on R15d: 8 of
    the 12 <-10 USD STRICT losses all shared the SAME contract
    (0xf72f6b24...) and the SAME middle token (0x6bc38558...) via
    back-to-back InfinityCL legs, with one leg's Swap-event amount having no
    matching Transfer log -- a real on-chain loss (suspected malicious/
    fee-skimming hook pool), not a measurement error. Flags any contract
    fitting that SAME pattern (net loss + its losing tx overwhelmingly
    concentrated on one NON-QUOTE middle token) as
    LOSING_CONTRACT_SUSPECTED_HOOK_DRAIN for transparency -- NEVER deletes
    or excludes those tx from the underlying data; both with- and
    without-flagged summaries are reported side by side so the reader
    chooses.
    """
    strict_covered_priced = [
        e for e in target_events
        if e["strict_verdict"] == "STRICT" and e["gas_coverage"] == "COVERED" and e.get("net_profit_after_gas_usd") is not None
    ]
    by_contract: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for e in strict_covered_priced:
        by_contract[e["tx_to"]].append(e)

    contracts: List[Dict[str, Any]] = []
    flagged_tx_hashes: set = set()
    for contract, evs in by_contract.items():
        total = round(sum(e["net_profit_after_gas_usd"] for e in evs), 6)
        losing = [e for e in evs if e["net_profit_after_gas_usd"] < 0]
        dominant_token = None
        dominant_symbol = None
        dominant_share = None
        no_middle_token_count = 0
        if losing:
            middle_by_tx = {}
            for e in losing:
                mt, ms = dominant_middle_token(e, quote_addrs)
                middle_by_tx[e["tx_hash"]] = (mt, ms)
                if mt is None:
                    no_middle_token_count += 1
            # Concentration is computed only over losing tx that DO have a
            # non-quote middle token (denominator excludes the "no middle
            # token" tx, which is a distinct, separately-reported case, not
            # silently folded into the concentration ratio either way).
            tokens_with_middle = [mt for mt, _ in middle_by_tx.values() if mt is not None]
            if tokens_with_middle:
                token_counts = Counter(tokens_with_middle)
                dominant_token, dominant_count = token_counts.most_common(1)[0]
                dominant_symbol = next(ms for mt, ms in middle_by_tx.values() if mt == dominant_token)
                dominant_share = round(dominant_count / len(tokens_with_middle), 4)
        flagged = bool(losing) and total < 0 and dominant_share is not None and dominant_share >= threshold

        involved_pool_ids: List[str] = []
        if flagged:
            for e in losing:
                mt, _ = dominant_middle_token(e, quote_addrs)
                if mt != dominant_token:
                    continue
                for pool in e.get("pools", []):
                    if isinstance(pool, str) and len(pool) == 66 and pool not in involved_pool_ids:
                        involved_pool_ids.append(pool)
            flagged_tx_hashes.update(e["tx_hash"] for e in evs)

        hooks_info = []
        for pool_id in involved_pool_ids:
            meta = pool_meta.get(pool_id, {})
            hooks_info.append({
                "pool_id": pool_id,
                "hooks_address": meta.get("hooks"),  # round 6: NOT present anywhere in bsc_pool_meta_v3.json (verified by field-name scan) -- always None/reported honestly, not fabricated.
                "hooks_field_available_in_pool_meta": "hooks" in meta,
            })

        contracts.append({
            "tx_to": contract,
            "count": len(evs),
            "net_profit_after_gas_usd_total": total,
            "losing_tx_count": len(losing),
            "losing_tx_with_no_non_quote_middle_token_count": no_middle_token_count,
            "dominant_loss_middle_token": dominant_token,
            "dominant_loss_middle_token_symbol": dominant_symbol,
            "dominant_loss_middle_token_share_of_losses": dominant_share,
            "flagged_losing_contract_suspected_hook_drain": flagged,
            "involved_infinity_pool_ids": involved_pool_ids,
            "infinity_pool_hooks": hooks_info,
        })

    contracts.sort(key=lambda c: c["net_profit_after_gas_usd_total"])

    net_including_flagged = round(sum(e["net_profit_after_gas_usd"] for e in strict_covered_priced), 6)
    net_excluding_flagged = round(
        sum(e["net_profit_after_gas_usd"] for e in strict_covered_priced if e["tx_hash"] not in flagged_tx_hashes), 6
    )

    for e in target_events:
        e["flagged_losing_contract"] = e["tx_hash"] in flagged_tx_hashes

    return {
        "methodology": (
            "For every real tx.to (contract) among gas-covered, priced STRICT-tier tx: if the "
            "contract's own total net_profit_after_gas_usd is negative AND at least "
            f"{threshold:.0%} of ITS OWN losing tx (excluding any with no non-quote middle token) "
            "share the same NON-QUOTE middle token (the loop's actual intermediate hop, e.g. "
            "0x6bc38558... in the round-6 finding -- NOT start_token, which is almost always "
            "WBNB/USDT by construction and gives near-zero discrimination), it is flagged "
            "LOSING_CONTRACT_SUSPECTED_HOOK_DRAIN. Flagged tx are NEVER removed from any count or "
            "list -- only this section's with/without-flagged totals differ; every other section "
            "in this report still includes them."
        ),
        "threshold": threshold,
        "contract_count": len(contracts),
        "flagged_contract_count": sum(1 for c in contracts if c["flagged_losing_contract_suspected_hook_drain"]),
        "flagged_tx_count": len(flagged_tx_hashes),
        "net_profit_after_gas_usd_including_flagged": net_including_flagged,
        "net_profit_after_gas_usd_excluding_flagged": net_excluding_flagged,
        "contracts": contracts,
    }


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--pool-meta", required=True)
    p.add_argument("--data-dir", required=True)
    p.add_argument("--quote-tokens", required=True)
    p.add_argument("--http-whitelist", required=True)
    p.add_argument("--output", required=True)
    p.add_argument("--run-cu-cap", type=int, default=150_000)
    p.add_argument("--min-coverage-hours", type=float, default=0.0)
    p.add_argument("--min-closed-loops", type=int, default=0)
    p.add_argument("--min-strict-samples", type=int, default=10)
    p.add_argument(
        "--receipt-cache-from", default=None,
        help="Path to a prior BSC_REALIZED_STRICT_R15*.json (round 5+) whose gas_and_actor_backfill "
             "already-fetched receipt data (gasUsed/effectiveGasPrice/tx_from/tx_to/tx_status, keyed "
             "by tx_hash) is reused for any tx_hash still present in this run -- no CU re-spent on "
             "already-covered tx, only NEW STRICT/LOOSE tx get a fresh eth_getBlockReceipts call.",
    )
    p.add_argument(
        "--losing-contract-threshold", type=float, default=0.8,
        help="A contract (real tx.to) is flagged LOSING_CONTRACT_SUSPECTED_HOOK_DRAIN when it has a "
             "net loss (priced, after-gas) AND at least this fraction of its OWN losing tx share the "
             "same start_token (the 'middle' token of the loop).",
    )
    args = p.parse_args()

    pool_meta = load_pool_meta(Path(args.pool_meta))
    segment_files = collect_segment_files(data_dir=Path(args.data_dir), explicit_segments=None, include_open=False)
    report = compute_realized_arb(
        segment_files=segment_files,
        pool_meta=pool_meta,
        quote_tokens_file=Path(args.quote_tokens),
        http_whitelist_file=Path(args.http_whitelist),
        min_coverage_hours=args.min_coverage_hours,
        min_closed_loops=args.min_closed_loops,
        min_strict_samples=args.min_strict_samples,
        events_sample_limit=10_000_000,  # need the FULL list for this enrichment pass
    )
    print(f"[*] base analyzer run complete: {report['summary_statement']}", file=sys.stderr)

    all_events = report["closed_loop_arbitrage"]["events_sample"]
    target_events = [e for e in all_events if e["strict_verdict"] in ("STRICT", "LOOSE")]
    total_target_tx = len(target_events)

    wbnb_median_price = report.get("wbnb_usd_pricing", {}).get("median_price_usd")

    # -------------------------------------------------------------------
    # Receipt cache reuse (round 6): a prior round-5+ report already paid the
    # CU for any tx_hash it covered. Raw chain facts (gasUsed,
    # effectiveGasPrice, tx.from/tx.to, tx.status) are immutable and reused
    # verbatim; gas_usd is RECOMPUTED with THIS run's own wbnb_median_price
    # (which can differ slightly as more data is captured) rather than
    # trusted from the cache file.
    # -------------------------------------------------------------------
    tx_gas_data: Dict[str, Dict[str, Any]] = {}
    if args.receipt_cache_from:
        cache_path = Path(args.receipt_cache_from)
        cache_report = json.loads(cache_path.read_text(encoding="utf-8"))
        for ev in cache_report.get("closed_loop_arbitrage", {}).get("events_sample", []):
            if ev.get("strict_verdict") in ("STRICT", "LOOSE") and ev.get("gas_coverage") == "COVERED":
                tx_gas_data[ev["tx_hash"]] = {
                    "gas_used": ev.get("gas_used"),
                    "effective_gas_price_wei": ev.get("effective_gas_price_wei"),
                    "tx_from": ev.get("tx_from"),
                    "tx_to": ev.get("tx_to"),
                    "tx_status": ev.get("tx_status"),
                }
        for gd in tx_gas_data.values():
            cost = compute_gas_cost(gd["gas_used"] or 0, gd["effective_gas_price_wei"] or 0, wbnb_median_price)
            gd["gas_bnb"] = cost["gas_bnb"]
            gd["gas_usd"] = cost["gas_usd"]
        print(
            f"[*] receipt cache loaded from {cache_path}: {len(tx_gas_data)} tx_hash reusable "
            f"(CU-free)",
            file=sys.stderr,
        )

    # Only tx NOT already covered by the cache need a fresh eth_getBlockReceipts.
    events_by_block: Dict[int, List[Dict[str, Any]]] = defaultdict(list)
    for ev in target_events:
        if ev["tx_hash"] not in tx_gas_data:
            events_by_block[ev["block_number"]].append(ev)
    reused_tx_count = total_target_tx - sum(len(v) for v in events_by_block.values())

    # Process blocks with the MOST qualifying tx first -- maximizes tx
    # covered per CU spent under a hard cap (documented prioritization, not
    # arbitrary: eth_getBlockReceipts costs the same whether the block has 1
    # or 20 qualifying tx).
    blocks_by_priority = sorted(events_by_block.keys(), key=lambda b: -len(events_by_block[b]))
    total_target_blocks = len(blocks_by_priority)

    client = BSCAlchemyClient(run_cu_cap=args.run_cu_cap)
    guard = client.check_monthly_guard(planned_additional_cu=args.run_cu_cap)
    print(f"[*] monthly guard OK: {json.dumps(guard)}", file=sys.stderr)
    print(
        f"[*] {reused_tx_count} tx reused from cache; {total_target_tx - reused_tx_count} NEW tx "
        f"across {total_target_blocks} blocks need eth_getBlockReceipts",
        file=sys.stderr,
    )

    output_file = Path(args.output)
    output_file.parent.mkdir(parents=True, exist_ok=True)

    covered_blocks = 0
    covered_tx = 0
    stopped_reason: Optional[str] = None
    skipped_blocks_transient_error = 0

    for i, bn in enumerate(blocks_by_priority):
        resp = None
        last_err: Optional[Exception] = None
        for _attempt in range(3):
            try:
                resp = client.call_raw("eth_getBlockReceipts", [hex(bn)])
                last_err = None
                break
            except RunBudgetExceeded as e:
                stopped_reason = f"RUN_CU_CAP_EXCEEDED: {e}"
                resp = None
                break
            except Exception as e:  # noqa: BLE001 - transient network error (e.g. IncompleteRead); retry, then skip this block
                last_err = e
                continue
        if stopped_reason is not None:
            break
        if resp is None:
            skipped_blocks_transient_error += 1
            print(f"[!] block {bn}: gave up after retries ({type(last_err).__name__}: {last_err})", file=sys.stderr)
            continue
        result = resp.get("result")
        if not result:
            continue
        by_tx_hash = {r.get("transactionHash", "").lower(): r for r in result}
        covered_blocks += 1
        for ev in events_by_block[bn]:
            r = by_tx_hash.get(ev["tx_hash"].lower())
            if not r:
                continue
            gas_used = _hex_or_int(r.get("gasUsed"))
            eff_gas_price = _hex_or_int(r.get("effectiveGasPrice") or r.get("gasPrice"))
            gas_cost = compute_gas_cost(gas_used, eff_gas_price, wbnb_median_price)
            tx_gas_data[ev["tx_hash"]] = {
                "gas_used": gas_used,
                "effective_gas_price_wei": eff_gas_price,
                "gas_bnb": gas_cost["gas_bnb"],
                "gas_usd": gas_cost["gas_usd"],
                "tx_from": (r.get("from") or "").lower(),
                "tx_to": (r.get("to") or "").lower(),
                "tx_status": r.get("status"),
            }
            covered_tx += 1

        if (i + 1) % 250 == 0:
            # Checkpoint: a transient crash after this point must not discard
            # the CU already spent -- operate on a COPY of target_events so a
            # checkpoint write can't leave the in-memory events half-enriched
            # for the next iteration's own (re-)enrichment.
            import copy
            checkpoint_events = copy.deepcopy(target_events)
            checkpoint_section = _enrich_and_aggregate(
                report, checkpoint_events, tx_gas_data, args.min_strict_samples,
                args.run_cu_cap, client.run_cu_used, "CHECKPOINT_IN_PROGRESS",
                covered_blocks, covered_tx, total_target_tx, total_target_blocks,
            )
            checkpoint_report = dict(report)
            checkpoint_report["closed_loop_arbitrage"] = dict(report["closed_loop_arbitrage"])
            checkpoint_report["closed_loop_arbitrage"]["events_sample"] = report["closed_loop_arbitrage"]["events_sample"][:200]
            checkpoint_report["gas_and_actor_backfill"] = checkpoint_section
            with open(output_file, "w", encoding="utf-8") as f:
                json.dump(checkpoint_report, f, indent=2)
            print(
                f"[*] checkpoint: {covered_blocks} blocks / {covered_tx} tx covered so far, "
                f"CU used={client.run_cu_used}",
                file=sys.stderr,
            )

    if stopped_reason is None and covered_blocks < total_target_blocks:
        # Loop ran to completion (never hit the CU cap) but some blocks
        # returned an empty/null result or were skipped after retries --
        # report this honestly rather than implying the cap was the limiting
        # factor.
        stopped_reason = (
            f"COMPLETED_WITH_GAPS (skipped_blocks_transient_error={skipped_blocks_transient_error}, "
            "remaining were empty/null eth_getBlockReceipts results)"
        )

    print(
        f"[*] gas backfill this-run coverage: {covered_blocks}/{total_target_blocks} blocks, "
        f"{covered_tx} tx newly fetched (+{reused_tx_count} reused from cache = "
        f"{covered_tx + reused_tx_count}/{total_target_tx} total); CU used={client.run_cu_used}/{args.run_cu_cap}; "
        f"skipped_transient={skipped_blocks_transient_error}; stopped_reason={stopped_reason}",
        file=sys.stderr,
    )

    gas_section = _enrich_and_aggregate(
        report, target_events, tx_gas_data, args.min_strict_samples,
        args.run_cu_cap, client.run_cu_used, stopped_reason,
        covered_blocks, covered_tx, total_target_tx, total_target_blocks,
    )
    gas_section["reused_tx_count_from_cache"] = reused_tx_count
    gas_section["receipt_cache_source"] = args.receipt_cache_from
    report["gas_and_actor_backfill"] = gas_section

    quote_addrs = load_quote_addrs(Path(args.quote_tokens))
    losing_section = losing_contract_analysis(
        target_events, pool_meta, quote_addrs, args.losing_contract_threshold
    )
    report["losing_contract_analysis"] = losing_section

    # -------------------------------------------------------------------
    # R15-BSCSTRICT round 6: final R15e summary -- daily rate (continuous
    # coverage hours only, per instruction), positive-profit concentration
    # by real tx.to, single-tx top10, all cross-referenced with/without the
    # flagged losing-contract set.
    # -------------------------------------------------------------------
    covered_hours = report["coverage"]["covered_hours"]
    strict_priced = [
        e for e in target_events
        if e["strict_verdict"] == "STRICT" and e["gas_coverage"] == "COVERED" and e.get("net_profit_after_gas_usd") is not None
    ]
    strict_priced_excl_flagged = [e for e in strict_priced if not e["flagged_losing_contract"]]

    def _daily_rate(evs: List[Dict[str, Any]]) -> Optional[float]:
        if not covered_hours:
            return None
        total = sum(e["net_profit_after_gas_usd"] for e in evs)
        return round(total / covered_hours * 24.0, 6)

    positive_evs = [e for e in strict_priced if e["net_profit_after_gas_usd"] > 0]
    positive_total = sum(e["net_profit_after_gas_usd"] for e in positive_evs)
    pos_by_contract: Dict[str, float] = defaultdict(float)
    for e in positive_evs:
        pos_by_contract[e["tx_to"]] += e["net_profit_after_gas_usd"]
    pos_ranked = sorted(pos_by_contract.items(), key=lambda kv: -kv[1])
    top5_positive = [
        {"tx_to": a, "positive_profit_usd": round(v, 6), "share_of_positive_total": round(v / positive_total, 4) if positive_total else None}
        for a, v in pos_ranked[:5]
    ]

    top10_best = sorted(strict_priced, key=lambda e: -e["net_profit_after_gas_usd"])[:10]
    top10_worst = sorted(strict_priced, key=lambda e: e["net_profit_after_gas_usd"])[:10]

    def _tx_summary(e: Dict[str, Any]) -> Dict[str, Any]:
        return {
            "tx_hash": e["tx_hash"], "tx_to": e["tx_to"], "start_token": e["start_token"],
            "start_token_symbol": e.get("start_token_symbol"),
            "net_profit_usd": e.get("net_profit_usd"), "gas_usd": e.get("gas_usd"),
            "net_profit_after_gas_usd": e["net_profit_after_gas_usd"],
            "flagged_losing_contract": e["flagged_losing_contract"],
        }

    n_strict_priced = len(strict_priced)
    report["final_summary"] = {
        "covered_hours": covered_hours,
        "strict_priced_count": n_strict_priced,
        "strict_priced_count_excl_flagged": len(strict_priced_excl_flagged),
        "status": "DEGENERATE" if n_strict_priced < args.min_strict_samples else "OK",
        "net_profit_after_gas_usd_including_flagged": round(sum(e["net_profit_after_gas_usd"] for e in strict_priced), 6) if strict_priced else None,
        "net_profit_after_gas_usd_excluding_flagged": round(sum(e["net_profit_after_gas_usd"] for e in strict_priced_excl_flagged), 6) if strict_priced_excl_flagged else None,
        "positive_count": len(positive_evs),
        "positive_sum_usd": round(positive_total, 6) if positive_evs else None,
        "daily_net_profit_after_gas_usd_including_flagged": _daily_rate(strict_priced),
        "daily_net_profit_after_gas_usd_excluding_flagged": _daily_rate(strict_priced_excl_flagged),
        "daily_rate_note": f"total / covered_hours({covered_hours}) * 24 -- continuous-coverage hours only, gap hours excluded from the denominator.",
        "positive_profit_concentration_by_real_tx_to": {
            "n_positive_tx": len(positive_evs),
            "top1": top5_positive[0] if top5_positive else None,
            "top5": top5_positive,
        },
        "top10_best_tx": [_tx_summary(e) for e in top10_best],
        "top10_worst_tx": [_tx_summary(e) for e in top10_worst],
    }

    with open(output_file, "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2)
    print(f"[+] wrote {output_file}")
    print(f"    STRICT: {json.dumps(gas_section['strict'])}")
    print(f"    LOOSE: {json.dumps(gas_section['loose'])}")


if __name__ == "__main__":
    main()
