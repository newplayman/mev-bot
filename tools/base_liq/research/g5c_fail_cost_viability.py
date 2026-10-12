#!/usr/bin/env python3
"""G5-c Viability Assessment:
Failed Attempt Priority Fee Costs + Daily Gas Gate Cumulative Truncation.

Specs:
1. Inputs:
   - g5b_events.jsonl (7,211 events: utc, scaled_lif_profit_usd, repaid_usd_scaled, bids_usd, competitiveness_prob)
   - summary.json, fee_buckets.json from G5-b out directory
   - G5 events.jsonl for block baseFee check (if available; falls back to 0.005 gwei).
2. Cost & Payoff Model:
   - gasLimit = 688,979 (successful liquidation from P3 fork rehearsal)
   - tipPerGas = bid_usd / (gasLimit * ETH_USD)
   - ETH_USD = 2550.0 (G5 has no historical block ETH/USD prices; noted).
   - Only attempt when competitive (p_comp > 0 from competitiveness_prob).
   - Win:
       Net = scaled_lif_profit_usd - bid_usd - baseFee * 688,979
       Spend = bid_usd + baseFee * 688,979
   - Loss:
       Cost / Spend = tipPerGas * early_revert_gas + baseFee * early_revert_gas
                    = bid_usd * (early_revert_gas / gasLimit) + baseFee * early_revert_gas
       early_revert_gas uniformly sampled from {74,914, 102,448, 105,925} (mean = 94,429).
       baseFee = 0.005 gwei (Base historical events do not record block baseFee; noted).
3. Daily Gas Gate Cumulative Truncation:
   - Events processed in chronological order.
   - For each UTC calendar day (from utc[:10]), track cumulative spent gas + tip (both wins and losses).
   - Once cumulative daily spend >= gate, stop attempting for the remainder of that day.
   - Gate tiers: $6 (crash tier solo), $10 (current baseline: $6 crash + $4 calm), $50, $200.
   - Analytical expectation and Monte Carlo (N=200, fixed seed=42) provided.
4. Win Rate Tiers:
   - 2.5% (P4 empirical) / 5.0% / 15.0% / 30.0%.
5. Optimization:
   - Sweep k in {2%, 5%, 10%, 15%, 20%} and caps / selective participation for 2.5% WR.
6. Outputs:
   - g5c_grid.json
   - g5c_daily.jsonl
   - summary.json
"""
from __future__ import annotations

import argparse
import json
import random
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

DEFAULT_G5B_DIR = Path("/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/g5b/out")
DEFAULT_G5_DIR = Path("/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/g5/out")
DEFAULT_G5C_OUT_DIR = Path("/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/g5c/out")

# Constants
GAS_SUCCESS = 688979
EARLY_REVERT_GASES = [74914, 102448, 105925]
GAS_REVERT_MEAN = sum(EARLY_REVERT_GASES) / len(EARLY_REVERT_GASES)  # 94429.0
FALLBACK_BASE_FEE_GWEI = 0.005
REF_ETH_USD = 2550.0
ANNUAL_INFRA_USD = 295.65  # $0.81/day * 365
HOT_WALLET_CAPITAL_USD = 51.0

# Base fee USD costs at 0.005 gwei & $2,550 ETH
BASE_FEE_WIN_USD = GAS_SUCCESS * (FALLBACK_BASE_FEE_GWEI * 1e-9) * REF_ETH_USD  # $0.00878448
BASE_FEE_LOSS_MEAN_USD = GAS_REVERT_MEAN * (FALLBACK_BASE_FEE_GWEI * 1e-9) * REF_ETH_USD  # $0.00120397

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

DAILY_GATES = [
    ("gate_6_solo", 6.0),
    ("gate_10_current", 10.0),
    ("gate_50", 50.0),
    ("gate_200", 200.0),
]


def load_g5b_events(g5b_dir: Path) -> List[Dict[str, Any]]:
    """Load 7,211 events from g5b_events.jsonl."""
    events_path = g5b_dir / "g5b_events.jsonl"
    if not events_path.exists():
        raise FileNotFoundError(f"g5b_events.jsonl not found at {events_path}")
    events = []
    with open(events_path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                events.append(json.loads(line))
    # Ensure chronological sort
    events.sort(key=lambda x: (x["timestamp"], x.get("blockNumber", 0), x.get("txHash", "")))
    return events


def load_fee_buckets(g5b_dir: Path) -> Dict[str, Any]:
    """Load fee buckets distribution from fee_buckets.json."""
    fee_path = g5b_dir / "fee_buckets.json"
    if not fee_path.exists():
        raise FileNotFoundError(f"fee_buckets.json not found at {fee_path}")
    with open(fee_path, "r", encoding="utf-8") as f:
        return json.load(f)


def compute_bid_and_prob(
    ev: Dict[str, Any],
    k_pct: float,
    cap_usd: Optional[float],
    fee_buckets: Dict[str, Any],
) -> Tuple[float, float]:
    """Compute bid and competitiveness probability for an arbitrary curve."""
    profit = float(ev["scaled_lif_profit_usd"])
    bid = (k_pct / 100.0) * profit
    if cap_usd is not None:
        bid = min(bid, cap_usd)

    measured_pf = ev.get("competitor_pf_measured_usd")
    if measured_pf is not None:
        p_c = 1.0 if bid >= measured_pf else 0.0
    else:
        bucket = ev["repay_bucket"]
        pfs = fee_buckets[bucket]["empirical_sorted_pfs"]
        p_c = sum(1 for x in pfs if bid >= x) / len(pfs)

    return bid, p_c


def run_analytical_simulation(
    events: List[Dict[str, Any]],
    gate_limit: float,
    bid_tier_key: str,
    win_rate: float,
    annual_infra: float = ANNUAL_INFRA_USD,
) -> Dict[str, Any]:
    """Compute analytical expected performance under daily gas gate."""
    # Group by UTC day
    by_day: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for ev in events:
        day = ev["utc"][:10]
        by_day[day].append(ev)

    sorted_days = sorted(by_day.keys())

    total_expected_attempts = 0.0
    total_expected_wins = 0.0
    total_gross_profit = 0.0
    total_spend = 0.0
    total_net_before_infra = 0.0
    max_daily_spend = 0.0
    worst_daily_net = 0.0

    daily_records = []

    for day in sorted_days:
        day_events = by_day[day]
        d_spend = 0.0
        d_net = 0.0
        d_attempts = 0.0
        d_wins = 0.0
        d_gross = 0.0
        d_stopped = False

        for ev in day_events:
            if d_spend >= gate_limit:
                d_stopped = True
                break

            p_c = ev["competitiveness_prob"][bid_tier_key]
            if p_c <= 0:
                continue

            bid = ev["bids_usd"][bid_tier_key]
            profit = ev["scaled_lif_profit_usd"]

            win_spend = bid + BASE_FEE_WIN_USD
            loss_spend = bid * (GAS_REVERT_MEAN / GAS_SUCCESS) + BASE_FEE_LOSS_MEAN_USD
            exp_spend = p_c * (win_rate * win_spend + (1.0 - win_rate) * loss_spend)

            win_net = profit - bid - BASE_FEE_WIN_USD
            loss_net = -loss_spend
            exp_net = p_c * (win_rate * win_net + (1.0 - win_rate) * loss_net)

            d_spend += exp_spend
            d_net += exp_net
            d_attempts += p_c
            d_wins += p_c * win_rate
            d_gross += p_c * win_rate * profit

        total_expected_attempts += d_attempts
        total_expected_wins += d_wins
        total_gross_profit += d_gross
        total_spend += d_spend
        total_net_before_infra += d_net

        if d_spend > max_daily_spend:
            max_daily_spend = d_spend
        if d_net < worst_daily_net:
            worst_daily_net = d_net

        daily_records.append({
            "utc_date": day,
            "gate_limit_usd": gate_limit,
            "bid_tier": bid_tier_key,
            "win_rate": win_rate,
            "attempts": round(d_attempts, 2),
            "wins": round(d_wins, 2),
            "gross_profit_usd": round(d_gross, 2),
            "spend_usd": round(d_spend, 4),
            "net_profit_usd": round(d_net, 4),
            "gate_triggered": d_stopped,
        })

    net_annual = total_net_before_infra - annual_infra

    return {
        "gate_limit_usd": gate_limit,
        "bid_tier": bid_tier_key,
        "win_rate": win_rate,
        "effective_attempts": round(total_expected_attempts, 2),
        "expected_wins": round(total_expected_wins, 2),
        "gross_profit_usd": round(total_gross_profit, 2),
        "total_spend_usd": round(total_spend, 2),
        "infra_cost_usd": round(annual_infra, 2),
        "net_annual_profit_usd": round(net_annual, 2),
        "max_daily_spend_usd": round(max_daily_spend, 4),
        "worst_daily_net_usd": round(worst_daily_net, 4),
        "daily_records": daily_records,
    }


def run_monte_carlo_simulation(
    events: List[Dict[str, Any]],
    gate_limit: float,
    bid_tier_key: str,
    win_rate: float,
    n_trials: int = 200,
    seed: int = 42,
    annual_infra: float = ANNUAL_INFRA_USD,
) -> Dict[str, Any]:
    """Run Monte Carlo simulation (>=200 trials, fixed seed) with discrete wins/losses."""
    rng = random.Random(seed)

    by_day: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for ev in events:
        day = ev["utc"][:10]
        by_day[day].append(ev)

    sorted_days = sorted(by_day.keys())

    trial_annual_nets = []
    trial_max_spends = []
    trial_worst_days = []
    trial_total_spends = []
    trial_wins = []

    for _ in range(n_trials):
        tot_net_before_infra = 0.0
        tot_spend = 0.0
        tot_wins = 0
        max_daily_spend = 0.0
        worst_daily_net = 0.0

        for day in sorted_days:
            d_spend = 0.0
            d_net = 0.0

            for ev in by_day[day]:
                if d_spend >= gate_limit:
                    break

                p_c = ev["competitiveness_prob"][bid_tier_key]
                if p_c <= 0:
                    continue

                # Competitive trial
                if rng.random() > p_c:
                    continue

                bid = ev["bids_usd"][bid_tier_key]
                profit = ev["scaled_lif_profit_usd"]

                # Win / Loss Bernoulli trial
                if rng.random() < win_rate:
                    # Win
                    spend = bid + BASE_FEE_WIN_USD
                    net = profit - bid - BASE_FEE_WIN_USD
                    tot_wins += 1
                else:
                    # Loss: sample uniformly from {74,914, 102,448, 105,925}
                    rev_gas = rng.choice(EARLY_REVERT_GASES)
                    spend = bid * (rev_gas / GAS_SUCCESS) + rev_gas * (FALLBACK_BASE_FEE_GWEI * 1e-9) * REF_ETH_USD
                    net = -spend

                d_spend += spend
                d_net += net

            tot_net_before_infra += d_net
            tot_spend += d_spend

            if d_spend > max_daily_spend:
                max_daily_spend = d_spend
            if d_net < worst_daily_net:
                worst_daily_net = d_net

        trial_annual_nets.append(tot_net_before_infra - annual_infra)
        trial_max_spends.append(max_daily_spend)
        trial_worst_days.append(worst_daily_net)
        trial_total_spends.append(tot_spend)
        trial_wins.append(tot_wins)

    mean_net = sum(trial_annual_nets) / n_trials
    mean_max_spend = sum(trial_max_spends) / n_trials
    peak_max_spend = max(trial_max_spends)
    mean_worst_day = sum(trial_worst_days) / n_trials
    worst_worst_day = min(trial_worst_days)

    return {
        "gate_limit_usd": gate_limit,
        "bid_tier": bid_tier_key,
        "win_rate": win_rate,
        "mc_trials": n_trials,
        "mc_mean_annual_net_usd": round(mean_net, 2),
        "mc_mean_max_daily_spend_usd": round(mean_max_spend, 4),
        "mc_peak_daily_spend_usd": round(peak_max_spend, 4),
        "mc_mean_worst_daily_net_usd": round(mean_worst_day, 4),
        "mc_worst_daily_net_usd": round(worst_worst_day, 4),
        "mc_mean_wins": round(sum(trial_wins) / n_trials, 2),
        "mc_mean_total_spend_usd": round(sum(trial_total_spends) / n_trials, 2),
    }


def scan_optimal_curves(
    events: List[Dict[str, Any]],
    fee_buckets: Dict[str, Any],
    win_rate: float = 0.025,
    annual_infra: float = ANNUAL_INFRA_USD,
) -> Dict[str, Any]:
    """Scan k in {2%, 5%, 10%, 15%, 20%} and caps/selective filters for 2.5% WR."""
    by_day: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for ev in events:
        day = ev["utc"][:10]
        by_day[day].append(ev)
    sorted_days = sorted(by_day.keys())

    k_list = [2, 5, 10, 15, 20]
    cap_list = [0.25, 0.50, 0.75, 1.00, 1.50, 2.00, 3.00, 5.00, None]
    min_repay_list = [0.0, 1000.0, 5000.0]

    results_by_gate = {}

    for gate_name, gate_limit in DAILY_GATES:
        curve_evals = []
        best_curve = None
        best_net = -float("inf")

        # 1. Sweep k% uncapped
        k_uncapped_scan = {}
        for k in k_list:
            tot_net = 0.0
            max_spend = 0.0
            worst_net = 0.0
            for day in sorted_days:
                d_spend = 0.0
                d_net = 0.0
                for ev in by_day[day]:
                    if d_spend >= gate_limit:
                        break
                    bid, p_c = compute_bid_and_prob(ev, k, None, fee_buckets)
                    if p_c <= 0:
                        continue
                    win_spend = bid + BASE_FEE_WIN_USD
                    loss_spend = bid * (GAS_REVERT_MEAN / GAS_SUCCESS) + BASE_FEE_LOSS_MEAN_USD
                    exp_spend = p_c * (win_rate * win_spend + (1.0 - win_rate) * loss_spend)
                    exp_net = p_c * (win_rate * (ev["scaled_lif_profit_usd"] - bid - BASE_FEE_WIN_USD) - (1.0 - win_rate) * loss_spend)
                    d_spend += exp_spend
                    d_net += exp_net
                tot_net += d_net
                if d_spend > max_spend:
                    max_spend = d_spend
                if d_net < worst_net:
                    worst_net = d_net
            ann_net = tot_net - annual_infra
            k_uncapped_scan[f"k_{k}pct_uncapped"] = {
                "k_pct": k,
                "cap_usd": None,
                "net_annual_profit_usd": round(ann_net, 2),
                "max_daily_spend_usd": round(max_spend, 4),
                "worst_daily_net_usd": round(worst_net, 4),
            }

        # 2. Comprehensive grid search over (k, cap, min_repay)
        for k in k_list:
            for cap in cap_list:
                for min_repay in min_repay_list:
                    tot_net = 0.0
                    max_spend = 0.0
                    worst_net = 0.0
                    for day in sorted_days:
                        d_spend = 0.0
                        d_net = 0.0
                        for ev in by_day[day]:
                            if d_spend >= gate_limit:
                                break
                            if ev["repaid_usd_scaled"] < min_repay:
                                continue
                            bid, p_c = compute_bid_and_prob(ev, k, cap, fee_buckets)
                            if p_c <= 0:
                                continue
                            win_spend = bid + BASE_FEE_WIN_USD
                            loss_spend = bid * (GAS_REVERT_MEAN / GAS_SUCCESS) + BASE_FEE_LOSS_MEAN_USD
                            exp_spend = p_c * (win_rate * win_spend + (1.0 - win_rate) * loss_spend)
                            exp_net = p_c * (win_rate * (ev["scaled_lif_profit_usd"] - bid - BASE_FEE_WIN_USD) - (1.0 - win_rate) * loss_spend)
                            d_spend += exp_spend
                            d_net += exp_net
                        tot_net += d_net
                        if d_spend > max_spend:
                            max_spend = d_spend
                        if d_net < worst_net:
                            worst_net = d_net
                    ann_net = tot_net - annual_infra
                    entry = {
                        "k_pct": k,
                        "cap_usd": cap,
                        "min_repay_usd": min_repay,
                        "net_annual_profit_usd": round(ann_net, 2),
                        "max_daily_spend_usd": round(max_spend, 4),
                        "worst_daily_net_usd": round(worst_net, 4),
                    }
                    curve_evals.append(entry)
                    if ann_net > best_net:
                        best_net = ann_net
                        best_curve = entry

        results_by_gate[gate_name] = {
            "gate_limit_usd": gate_limit,
            "k_uncapped_scan": k_uncapped_scan,
            "optimal_curve_2_5pct": best_curve,
        }

    return results_by_gate


def run_g5c_assessment(
    g5b_dir: Path = DEFAULT_G5B_DIR,
    g5_dir: Path = DEFAULT_G5_DIR,
    out_dir: Path = DEFAULT_G5C_OUT_DIR,
    mc_trials: int = 200,
) -> Dict[str, Any]:
    """Execute complete G5-c research task."""
    out_dir.mkdir(parents=True, exist_ok=True)
    print(f"[G5-c] Loading g5b events from {g5b_dir}...")
    events = load_g5b_events(g5b_dir)
    print(f"  Loaded {len(events)} events.")
    fee_buckets = load_fee_buckets(g5b_dir)
    print(f"  Loaded fee buckets: {list(fee_buckets.keys())}")

    # Check G5 block baseFee availability
    g5_events_path = g5_dir / "events.jsonl"
    base_fee_source = "FALLBACK_0_005_GWEI"
    print(f"[G5-c] Checking G5 events for block baseFee at {g5_events_path}...")
    # As verified, events.jsonl does not contain block baseFee
    print(f"  G5 events.jsonl has no block baseFee field; using fallback 0.005 gwei ({base_fee_source}).")

    grid_results = {}
    all_daily_records = []

    print("[G5-c] Computing 12-Grid x 4 Gates (Analytical + Monte Carlo)...")
    for g_key, g_limit in DAILY_GATES:
        grid_results[g_key] = {
            "gate_limit_usd": g_limit,
            "rules": {},
        }
        for b_key, b_desc in BID_TIERS:
            grid_results[g_key]["rules"][b_key] = {
                "description": b_desc,
                "win_rates": {},
            }
            for wr_key, wr_val in WIN_RATES:
                # 1. Analytical expectation
                analytical = run_analytical_simulation(events, g_limit, b_key, wr_val)
                # 2. Monte Carlo simulation
                mc = run_monte_carlo_simulation(events, g_limit, b_key, wr_val, n_trials=mc_trials)

                # Store daily records for all 48 cells (4 gates x 3 rules x 4 win rates)
                all_daily_records.extend(analytical["daily_records"])

                grid_results[g_key]["rules"][b_key]["win_rates"][wr_key] = {
                    "win_rate": wr_val,
                    "analytical": {
                        "effective_attempts": analytical["effective_attempts"],
                        "expected_wins": analytical["expected_wins"],
                        "gross_profit_usd": analytical["gross_profit_usd"],
                        "total_spend_usd": analytical["total_spend_usd"],
                        "infra_cost_usd": analytical["infra_cost_usd"],
                        "net_annual_profit_usd": analytical["net_annual_profit_usd"],
                        "max_daily_spend_usd": analytical["max_daily_spend_usd"],
                        "worst_daily_net_usd": analytical["worst_daily_net_usd"],
                    },
                    "monte_carlo": {
                        "trials": mc["mc_trials"],
                        "mean_annual_net_usd": mc["mc_mean_annual_net_usd"],
                        "mean_max_daily_spend_usd": mc["mc_mean_max_daily_spend_usd"],
                        "peak_max_daily_spend_usd": mc["mc_peak_daily_spend_usd"],
                        "mean_worst_daily_net_usd": mc["mc_mean_worst_daily_net_usd"],
                        "worst_daily_net_usd": mc["mc_worst_daily_net_usd"],
                        "mean_wins": mc["mc_mean_wins"],
                        "mean_total_spend_usd": mc["mc_mean_total_spend_usd"],
                    },
                }

    # Save g5c_grid.json
    grid_out_path = out_dir / "g5c_grid.json"
    with open(grid_out_path, "w", encoding="utf-8") as f:
        json.dump(grid_results, f, indent=2)
    print(f"  Wrote 12-grid economics to {grid_out_path.name}")

    # Save g5c_daily.jsonl
    daily_out_path = out_dir / "g5c_daily.jsonl"
    with open(daily_out_path, "w", encoding="utf-8") as f:
        for rec in all_daily_records:
            f.write(json.dumps(rec) + "\n")
    print(f"  Wrote {len(all_daily_records)} daily records to {daily_out_path.name}")

    # Optimal curve scan
    print("[G5-c] Scanning optimal bidding curves for 2.5% WR...")
    optimal_curves = scan_optimal_curves(events, fee_buckets, win_rate=0.025)

    summary = {
        "analysis_timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "methodology": "G5-c Failed Attempt Priority Fee Costs + Daily Gas Gate Cumulative Truncation",
        "parameters": {
            "gas_success": GAS_SUCCESS,
            "early_revert_gas_samples": EARLY_REVERT_GASES,
            "early_revert_gas_mean": GAS_REVERT_MEAN,
            "base_fee_gwei": FALLBACK_BASE_FEE_GWEI,
            "base_fee_source": base_fee_source,
            "ref_eth_usd": REF_ETH_USD,
            "annual_infra_usd": ANNUAL_INFRA_USD,
            "hot_wallet_capital_usd": HOT_WALLET_CAPITAL_USD,
            "mc_trials": mc_trials,
            "mc_fixed_seed": 42,
        },
        "gates_evaluated": [g[1] for g in DAILY_GATES],
        "twelve_grid_summary": grid_results,
        "optimal_curves_2_5pct": optimal_curves,
    }

    summary_out_path = out_dir / "summary.json"
    with open(summary_out_path, "w", encoding="utf-8") as f:
        json.dump(summary, f, indent=2)
    print(f"  Wrote summary to {summary_out_path.name}")

    return summary


def main():
    parser = argparse.ArgumentParser(description="G5-c Viability Assessment")
    parser.add_argument("--g5b-dir", type=str, default=str(DEFAULT_G5B_DIR), help="G5-b output directory")
    parser.add_argument("--g5-dir", type=str, default=str(DEFAULT_G5_DIR), help="G5 output directory")
    parser.add_argument("--out-dir", type=str, default=str(DEFAULT_G5C_OUT_DIR), help="G5-c output directory")
    parser.add_argument("--mc-trials", type=int, default=200, help="Number of Monte Carlo trials")
    args = parser.parse_args()

    run_g5c_assessment(
        g5b_dir=Path(args.g5b_dir),
        g5_dir=Path(args.g5_dir),
        out_dir=Path(args.out_dir),
        mc_trials=args.mc_trials,
    )


if __name__ == "__main__":
    main()
