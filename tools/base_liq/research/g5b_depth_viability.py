#!/usr/bin/env python3
"""G5-b Viability Assessment:
Cancel fixed repay cap, recalculate S1 annual net viability with dynamic exit depth curves.

Specs:
1. Dynamic Exit Depth Curves D_m:
   - Sizing scales: $1k, $5k, $20k, $50k, $200k.
   - D_m = max scale with slippage <= 1% (linear interpolation).
   - Current block snapshot proxy for historical events.
2. Event Scaling & Filtering:
   - repay = min(repaid_usd_raw, D_m / 3).
   - Profit = orig_lif_gross_usd * (repay / repaid_usd_raw) [LIF basis strictly].
   - minProfit = max(5 * gas, $10) filter.
   - Large event (> $10k) truncation & exclusion accounting.
3. Competitor Priority Fee by Repay Bucket:
   - Buckets: <1k, 1-5k, 5-20k, 20-100k, >100k using 400 sample receipts.
   - Empirical distribution per bucket.
4. Three Bidding Tiers:
   - Tier 1: min(10% profit, $1.50)
   - Tier 2: 10% profit uncapped
   - Tier 3: 20% profit uncapped
   - Competitive: bid >= measured receipt PF (if available), or bucket empirical win probability.
5. Four Win-rate Tiers:
   - 2.5% (P4 empirical) / 5% / 15% / 30%.
6. Annual Net Profit:
   - Net = Sum(won profit) - Priority Fee Paid (only on win) - Attempt Gas - Infra ($295.65/yr).
   - 3 bidding tiers x 4 win rates = 12-grid table.
   - Outputs: depth_curves.json, fee_buckets.json, g5b_events.jsonl, summary.json.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import statistics
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

DEFAULT_G5_DIR = Path("/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/g5/out")
DEFAULT_G5B_OUT_DIR = Path("/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/g5b/out")

# Constants
GAS_SUCCESS = 688979
GAS_EARLY_REVERT = 105925
TYPICAL_BASE_FEE_GWEI = 0.02
BASE_FEE_WEI = 20_000_000
REF_ETH_USD = 2550.0
ANNUAL_INFRA_USD = 295.65  # $0.81/day * 365
CAPITAL_HOT_WALLET_USD = 51.0

TOTAL_GAS_PER_ATTEMPT = GAS_SUCCESS + 2 * GAS_EARLY_REVERT  # 900,829 gas
GAS_COST_USD_PER_ATTEMPT = (TOTAL_GAS_PER_ATTEMPT * (TYPICAL_BASE_FEE_GWEI * 1e-9)) * REF_ETH_USD
MIN_PROFIT_FILTER_USD = max(5 * (GAS_SUCCESS * (TYPICAL_BASE_FEE_GWEI * 1e-9) * REF_ETH_USD), 10.0)

REPAY_BUCKET_NAMES = ["<1k", "1-5k", "5-20k", "20-100k", ">100k"]
WIN_RATES = [
    ("p4_measured_2_5pct", 0.025),
    ("pessimistic_5pct", 0.050),
    ("neutral_15pct", 0.150),
    ("optimistic_30pct", 0.300),
]
BID_TIERS = [
    ("tier1_min10pct_1_50", "min(10% profit, $1.50)"),
    ("tier2_10pct_uncapped", "10% profit uncapped"),
    ("tier3_20pct_uncapped", "20% profit uncapped"),
]


def get_repay_bucket(repay_usd: float) -> str:
    """Classify repay amount into one of 5 standard buckets."""
    if repay_usd < 1000.0:
        return "<1k"
    elif repay_usd < 5000.0:
        return "1-5k"
    elif repay_usd < 20000.0:
        return "5-20k"
    elif repay_usd < 100000.0:
        return "20-100k"
    else:
        return ">100k"


def compute_linear_depth(scale_slippage: List[Tuple[float, Optional[float]]]) -> float:
    """Compute D_m = max scale where slippage <= 1% using linear interpolation.
    
    scale_slippage is list of (scale_usd, slippage_ratio) sorted by scale_usd.
    slippage_ratio is in [0, 1+], e.g. 0.005 is 0.5%, 0.01 is 1%.
    None or > 1.0 indicates revert / no route.
    """
    threshold = 0.01  # 1%
    if not scale_slippage:
        return 0.0

    s0, slip0 = scale_slippage[0]
    if slip0 is None or slip0 > threshold:
        if slip0 is None or slip0 <= 0:
            return 0.0
        return float(s0 * (threshold / slip0))

    prev_s = 0.0
    prev_slip = 0.0

    for s, slip in scale_slippage:
        curr_slip = 1.0 if slip is None else slip
        if curr_slip <= threshold:
            prev_s = s
            prev_slip = curr_slip
        else:
            ratio = (threshold - prev_slip) / (curr_slip - prev_slip)
            return float(prev_s + ratio * (s - prev_s))

    return float(scale_slippage[-1][0])


def compute_bid(profit_lif_usd: float, tier_idx: int) -> float:
    """Compute our bid priority fee in USD under 3 rule tiers."""
    if profit_lif_usd <= 0:
        return 0.0
    if tier_idx == 1:
        return min(0.10 * profit_lif_usd, 1.50)
    elif tier_idx == 2:
        return 0.10 * profit_lif_usd
    elif tier_idx == 3:
        return 0.20 * profit_lif_usd
    else:
        raise ValueError(f"Unknown bid tier index: {tier_idx}")


def build_competitor_fee_buckets(
    sample_receipts: Dict[str, Any],
    events_by_hash: Dict[str, Any],
    base_fee_wei: int = BASE_FEE_WEI,
    eth_usd: float = REF_ETH_USD,
) -> Tuple[Dict[str, Any], Dict[str, List[float]]]:
    """Calculate competitor priority fees and aggregate into buckets."""
    bucket_raw: Dict[str, List[Dict[str, Any]]] = {b: [] for b in REPAY_BUCKET_NAMES}
    bucket_pfs: Dict[str, List[float]] = {b: [] for b in REPAY_BUCKET_NAMES}

    for h, rec in sample_receipts.items():
        if not rec:
            continue
        ev = events_by_hash.get(h.lower())
        if not ev:
            continue
        egp = rec.get("effectiveGasPrice", 0)
        gu = rec.get("gasUsed", 0)
        pf_wei = max(0, egp - base_fee_wei) * gu
        pf_usd = (pf_wei / 1e18) * eth_usd

        repaid_raw = float(ev.get("repaid_usd_raw", 0.0))
        bucket = get_repay_bucket(repaid_raw)

        bucket_raw[bucket].append({
            "txHash": h,
            "repaid_usd_raw": repaid_raw,
            "pf_usd": pf_usd,
            "gasUsed": gu,
            "effectiveGasPrice": egp,
        })
        bucket_pfs[bucket].append(pf_usd)

    bucket_stats = {}
    for b in REPAY_BUCKET_NAMES:
        pfs = sorted(bucket_pfs[b])
        n = len(pfs)
        if n == 0:
            bucket_stats[b] = {"sample_count": 0, "error": "empty"}
            continue
        mean_val = statistics.mean(pfs)
        med_val = statistics.median(pfs)
        p25_val = pfs[int(n * 0.25)]
        p75_val = pfs[int(n * 0.75)]
        p90_val = pfs[int(min(n - 1, int(n * 0.90)))]
        le_1_50_cnt = sum(1 for x in pfs if x <= 1.50)
        bucket_stats[b] = {
            "sample_count": n,
            "mean_pf_usd": round(mean_val, 4),
            "median_pf_usd": round(med_val, 4),
            "p25_pf_usd": round(p25_val, 4),
            "p75_pf_usd": round(p75_val, 4),
            "p90_pf_usd": round(p90_val, 4),
            "min_pf_usd": round(min(pfs), 4),
            "max_pf_usd": round(max(pfs), 4),
            "le_1_50_count": le_1_50_cnt,
            "le_1_50_ratio": round(le_1_50_cnt / n, 4),
            "empirical_sorted_pfs": [round(x, 4) for x in pfs],
        }

    return bucket_stats, bucket_pfs


def compute_competitiveness_probability(
    bid_usd: float,
    event_measured_pf: Optional[float],
    bucket_pfs: List[float],
) -> float:
    """Determine competitiveness probability: 1.0/0.0 if measured, else empirical bucket probability."""
    if event_measured_pf is not None:
        return 1.0 if bid_usd >= event_measured_pf else 0.0
    if not bucket_pfs:
        return 0.0
    # Empirical probability: proportion of competitors in bucket with PF <= our bid
    return sum(1 for pf in bucket_pfs if bid_usd >= pf) / len(bucket_pfs)


def filter_and_scale_events_g5b(
    participable_events: List[Dict[str, Any]],
    market_depths: Dict[str, Dict[str, Any]],
    sample_receipts: Dict[str, Any],
    bucket_pfs: Dict[str, List[float]],
    min_profit_usd: float = MIN_PROFIT_FILTER_USD,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """Apply dynamic exit depth scaling and filter events."""
    out_events = []
    stats = {
        "total_input_events": len(participable_events),
        "passed_min_profit": 0,
        "rejected_below_min_profit": 0,
        "market_not_in_depth": 0,
        "large_events_total_gt_10k": 0,
        "large_events_truncated_by_depth": 0,
        "large_events_excluded_by_depth": 0,
    }

    # Normalize receipts keys
    norm_receipts = {}
    for h, rec in sample_receipts.items():
        if rec:
            egp = rec.get("effectiveGasPrice", 0)
            gu = rec.get("gasUsed", 0)
            pf_wei = max(0, egp - BASE_FEE_WEI) * gu
            norm_receipts[h.lower()] = (pf_wei / 1e18) * REF_ETH_USD

    for ev in participable_events:
        mid = ev["marketId"].lower()
        repaid_raw = float(ev["repaid_usd_raw"])
        orig_lif_gross = float(ev["orig_lif_gross_usd"])

        # Look up market depth D_m
        m_depth_info = market_depths.get(mid)
        if not m_depth_info:
            stats["market_not_in_depth"] += 1
            d_m = 0.0
        else:
            d_m = float(m_depth_info.get("depth_usd", 0.0))

        # Max allowed repay = D_m / 3
        max_repay = d_m / 3.0
        is_truncated = repaid_raw > max_repay
        scaled_repay = min(repaid_raw, max_repay)
        scale_factor = (scaled_repay / repaid_raw) if repaid_raw > 0 else 0.0

        # Profit on LIF basis
        scaled_lif_profit = orig_lif_gross * scale_factor

        is_large = repaid_raw > 10000.0
        if is_large:
            stats["large_events_total_gt_10k"] += 1
            if is_truncated:
                stats["large_events_truncated_by_depth"] += 1

        # minProfit filter
        if scaled_lif_profit < min_profit_usd:
            stats["rejected_below_min_profit"] += 1
            if is_large:
                stats["large_events_excluded_by_depth"] += 1
            continue

        stats["passed_min_profit"] += 1

        # Check receipt
        tx_h = ev["txHash"].lower()
        measured_pf = norm_receipts.get(tx_h)
        bucket = get_repay_bucket(scaled_repay)
        pfs_in_bucket = bucket_pfs.get(bucket, [])

        # Bids & competitiveness for 3 tiers
        bids = {}
        comp_probs = {}
        for t_idx, (t_name, _) in enumerate(BID_TIERS, 1):
            bid_val = compute_bid(scaled_lif_profit, t_idx)
            c_prob = compute_competitiveness_probability(bid_val, measured_pf, pfs_in_bucket)
            bids[t_name] = round(bid_val, 4)
            comp_probs[t_name] = round(c_prob, 6)

        item = {
            "txHash": ev["txHash"],
            "blockNumber": ev["blockNumber"],
            "timestamp": ev["timestamp"],
            "utc": ev.get("utc"),
            "marketId": ev["marketId"],
            "collateral_symbol": ev.get("collateral_symbol"),
            "loan_symbol": ev.get("loan_symbol"),
            "repaid_usd_raw": round(repaid_raw, 4),
            "exit_depth_usd": round(d_m, 2),
            "repay_cap_usd": round(max_repay, 2),
            "repaid_usd_scaled": round(scaled_repay, 4),
            "repay_scaled": is_truncated,
            "scale_factor": round(scale_factor, 6),
            "orig_lif_gross_usd": round(orig_lif_gross, 4),
            "scaled_lif_profit_usd": round(scaled_lif_profit, 4),
            "repay_bucket": bucket,
            "competitor_pf_measured_usd": round(measured_pf, 4) if measured_pf is not None else None,
            "bids_usd": bids,
            "competitiveness_prob": comp_probs,
        }
        out_events.append(item)

    # Compute truncation / exclusion proportions
    tot_large = stats["large_events_total_gt_10k"]
    stats["large_events_truncation_ratio"] = round(stats["large_events_truncated_by_depth"] / tot_large, 4) if tot_large else 0.0
    stats["large_events_exclusion_ratio"] = round(stats["large_events_excluded_by_depth"] / tot_large, 4) if tot_large else 0.0

    return out_events, stats


def compute_12grid_economics(
    events: List[Dict[str, Any]],
    gas_cost_per_attempt: float = GAS_COST_USD_PER_ATTEMPT,
    annual_infra_usd: float = ANNUAL_INFRA_USD,
) -> Dict[str, Any]:
    """Calculate 3 Bidding Tiers x 4 Win Rates = 12-Grid Annual Net Profit Table."""
    grid_results = {}

    for t_idx, (t_name, t_desc) in enumerate(BID_TIERS, 1):
        tier_sub = {}
        for wr_name, wr_rate in WIN_RATES:
            # Expected values summed across all eligible events
            # For each event:
            # p_comp = probability our bid beats competitor
            # Expected wins = sum(p_comp * wr_rate)
            # Expected won profit = sum(p_comp * scaled_lif_profit * wr_rate)
            # Expected priority fee paid (only on win) = sum(p_comp * bid * wr_rate)
            # Expected attempts = sum(p_comp) [we attempt whenever competitive]
            # Expected gas cost = attempts * gas_cost_per_attempt
            # Net Annual = won profit - priority fee paid - attempt gas - infra

            sum_p_comp = 0.0
            sum_won_gross = 0.0
            sum_pf_paid = 0.0

            for ev in events:
                p_c = ev["competitiveness_prob"][t_name]
                profit = ev["scaled_lif_profit_usd"]
                bid = ev["bids_usd"][t_name]

                sum_p_comp += p_c
                sum_won_gross += p_c * profit * wr_rate
                sum_pf_paid += p_c * bid * wr_rate

            total_attempts = sum_p_comp
            won_events = sum_p_comp * wr_rate
            total_gas_cost = total_attempts * gas_cost_per_attempt
            net_annual = sum_won_gross - sum_pf_paid - total_gas_cost - annual_infra_usd
            capital_roi = (net_annual / CAPITAL_HOT_WALLET_USD) * 100.0 if CAPITAL_HOT_WALLET_USD else 0.0

            tier_sub[wr_name] = {
                "bidding_tier": t_desc,
                "win_rate": wr_rate,
                "effective_competitive_events": round(total_attempts, 2),
                "expected_won_events": round(won_events, 2),
                "expected_gross_profit_usd": round(sum_won_gross, 2),
                "priority_fee_paid_usd": round(sum_pf_paid, 2),
                "attempt_gas_cost_usd": round(total_gas_cost, 2),
                "infra_cost_usd": round(annual_infra_usd, 2),
                "net_annual_profit_usd": round(net_annual, 2),
                "capital_roi_pct": round(capital_roi, 1),
            }
        grid_results[t_name] = tier_sub

    return grid_results


def run_g5b_assessment(
    g5_dir: Path = DEFAULT_G5_DIR,
    out_dir: Path = DEFAULT_G5B_OUT_DIR,
    depth_curves_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """Run full G5-b viability assessment using G5 data and depth curves."""
    out_dir.mkdir(parents=True, exist_ok=True)
    if depth_curves_path is None:
        depth_curves_path = out_dir / "depth_curves.json"

    print(f"[G5-b] Loading input datasets...")
    # 1. Load depth curves
    if not depth_curves_path.exists():
        raise FileNotFoundError(f"depth_curves.json not found at {depth_curves_path}")
    with open(depth_curves_path, "r", encoding="utf-8") as f:
        depth_curves_data = json.load(f)
    market_depths = {k.lower(): v for k, v in depth_curves_data["market_depths"].items()}
    print(f"  Loaded exit depths for {len(market_depths)} markets.")

    # 2. Load G5 participable events
    participable_path = g5_dir / "participable.jsonl"
    participable_events = []
    events_by_hash = {}
    with open(participable_path, "r", encoding="utf-8") as f:
        for line in f:
            if line.strip():
                item = json.loads(line)
                participable_events.append(item)
                events_by_hash[item["txHash"].lower()] = item
    print(f"  Loaded {len(participable_events)} participable events from G5.")

    # 3. Load sample receipts (400)
    receipts_path = g5_dir / "sample_receipts.json"
    with open(receipts_path, "r", encoding="utf-8") as f:
        sample_receipts = json.load(f)
    print(f"  Loaded {len(sample_receipts)} sample receipts.")

    # 4. Competitor priority fee bucket distribution
    print("[G5-b] Aggregating competitor priority fees into 5 buckets...")
    bucket_stats, bucket_pfs = build_competitor_fee_buckets(sample_receipts, events_by_hash)
    fee_buckets_path = out_dir / "fee_buckets.json"
    with open(fee_buckets_path, "w", encoding="utf-8") as f:
        json.dump(bucket_stats, f, indent=2)
    print(f"  Wrote fee buckets to {fee_buckets_path.name}")

    # 5. Filter and scale events with dynamic depth
    print("[G5-b] Filtering and scaling events with D_m / 3 cap...")
    g5b_events, filter_stats = filter_and_scale_events_g5b(
        participable_events, market_depths, sample_receipts, bucket_pfs
    )
    events_out_path = out_dir / "g5b_events.jsonl"
    with open(events_out_path, "w", encoding="utf-8") as f:
        for ev in g5b_events:
            f.write(json.dumps(ev) + "\n")
    print(f"  Wrote {len(g5b_events)} eligible events to {events_out_path.name}")

    # 6. Compute 12-grid economics
    print("[G5-b] Computing 3x4 = 12-grid annual net profit economics...")
    economics = compute_12grid_economics(g5b_events)

    summary = {
        "analysis_timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "methodology": "G5-b Dynamic Exit Depth (D_m / 3 cap, LIF basis, 3 Bidding Tiers x 4 Win Rates)",
        "filter_stats": filter_stats,
        "fee_bucket_stats": {b: {k: v for k, v in stats.items() if k != "empirical_sorted_pfs"} for b, stats in bucket_stats.items()},
        "twelve_grid_economics": economics,
        "parameters": {
            "gas_success": GAS_SUCCESS,
            "gas_early_revert": GAS_EARLY_REVERT,
            "base_fee_gwei": TYPICAL_BASE_FEE_GWEI,
            "ref_eth_usd": REF_ETH_USD,
            "annual_infra_usd": ANNUAL_INFRA_USD,
            "capital_hot_wallet_usd": CAPITAL_HOT_WALLET_USD,
        },
    }

    summary_out_path = out_dir / "summary.json"
    with open(summary_out_path, "w", encoding="utf-8") as f:
        json.dump(summary, f, indent=2)
    print(f"  Wrote summary to {summary_out_path.name}")

    return summary


def main():
    parser = argparse.ArgumentParser(description="G5-b Viability Assessment")
    parser.add_argument("--g5-dir", type=str, default=str(DEFAULT_G5_DIR), help="G5 output directory")
    parser.add_argument("--out-dir", type=str, default=str(DEFAULT_G5B_OUT_DIR), help="G5-b output directory")
    parser.add_argument("--depth-curves", type=str, default=None, help="Path to depth_curves.json")
    args = parser.parse_args()

    g5_dir = Path(args.g5_dir)
    out_dir = Path(args.out_dir)
    depth_curves = Path(args.depth_curves) if args.depth_curves else None

    run_g5b_assessment(g5_dir, out_dir, depth_curves)


if __name__ == "__main__":
    main()
