#!/usr/bin/env python3
"""
R16-PROPAMM step 3 analysis: turns PROPAMM_MONITOR_RAW.jsonl into per-(pair,size)
statistics, with explicit DEGENERATE flags per the task's anti-fabrication rules.

No hard-coded conclusion sentences: every summary field below is a number computed
from the raw ticks, and the caller (this task's final report) must build any prose
conclusion by reading these numbers, not by asserting an outcome independent of them.

Definitions:
  buy_price_usdg_per_stock  = amount_in_usdg / amount_out_stock   (cost via propAMM to acquire 1 stock unit)
  sell_price_usdg_per_stock = amount_out_usdg / amount_in_stock   (proceeds via propAMM for selling 1 stock unit)
  propamm_mid = (buy_price + sell_price) / 2
  propamm_spread_bps = (buy_price - sell_price) / propamm_mid * 10000   (propAMM's own bid-ask spread)
  passive_price = from slot0 (spot, fee-EXCLUSIVE)
  deviation_bps = (passive_price - propamm_mid) / propamm_mid * 10000

  Direction A ("buy propAMM, sell passive"):
    net_bps_A = (passive_price*(1-fee) - buy_price) / propamm_mid * 10000
  Direction B ("buy passive, sell propAMM"):
    net_bps_B = (sell_price - passive_price/(1-fee)) / propamm_mid * 10000
  best_net_bps = max(net_bps_A, net_bps_B)
  theoretical_profit_usdg = best_net_bps / 10000 * size_usdg   (per independent occurrence; NOT accumulated across ticks)

Caveat baked into the output (not asserted as prose): this uses passive-pool SPOT
price (slot0) with a linear fee deduction, not a full swap simulation, per the task
spec's explicit allowance of slot0/getReserves for the passive leg. It therefore
does not capture V3 tick-crossing slippage at the 1,000/5,000 USDG sizes; deviation
from a full-simulation number is unmeasured and disclosed as a known approximation,
not corrected for.
"""
import sys
import json
import statistics
from pathlib import Path
from decimal import Decimal

ARTIFACT_DIR = Path.home() / "r14_artifacts" / "propamm"

DEGENERATE_MIN_N = 5


def compute_cell(pair_sym, size, ticks):
    """ticks: list of (buy_price, sell_price, passive_price, fee_frac) all Decimal, one per valid tick."""
    rows = []
    for buy_price, sell_price, passive_price, fee_frac in ticks:
        if buy_price is None or sell_price is None or passive_price is None:
            continue
        if buy_price <= 0 or sell_price <= 0 or passive_price <= 0:
            continue
        mid = (buy_price + sell_price) / 2
        spread_bps = (buy_price - sell_price) / mid * 10000
        deviation_bps = (passive_price - mid) / mid * 10000
        net_a = (passive_price * (1 - fee_frac) - buy_price) / mid * 10000
        net_b = (sell_price - passive_price / (1 - fee_frac)) / mid * 10000
        best = max(net_a, net_b)
        best_dir = "propamm_buy_passive_sell" if net_a >= net_b else "passive_buy_propamm_sell"
        profit_usdg = (best / Decimal(10000)) * Decimal(size)
        rows.append({
            "propamm_mid": float(mid),
            "propamm_spread_bps": float(spread_bps),
            "deviation_bps": float(deviation_bps),
            "net_bps_after_cost": float(best),
            "direction": best_dir,
            "theoretical_profit_usdg": float(profit_usdg),
        })

    n = len(rows)
    cell = {"symbol": pair_sym, "size_usdg": size, "n_valid_ticks": n}
    if n < DEGENERATE_MIN_N:
        cell["DEGENERATE"] = True
        cell["degenerate_reason"] = f"n_valid_ticks={n} < {DEGENERATE_MIN_N}; excluded from overall verdict tally"
        return cell

    cell["DEGENERATE"] = False
    dev = [r["deviation_bps"] for r in rows]
    spr = [r["propamm_spread_bps"] for r in rows]
    net = [r["net_bps_after_cost"] for r in rows]
    profit = [r["theoretical_profit_usdg"] for r in rows]
    n_pos = sum(1 for x in net if x > 0)

    def pct(xs, p):
        xs_sorted = sorted(xs)
        k = (len(xs_sorted) - 1) * p
        f = int(k)
        c = min(f + 1, len(xs_sorted) - 1)
        if f == c:
            return xs_sorted[f]
        return xs_sorted[f] + (xs_sorted[c] - xs_sorted[f]) * (k - f)

    cell.update({
        "propamm_spread_bps_mean": statistics.mean(spr),
        "propamm_spread_bps_median": statistics.median(spr),
        "deviation_bps_mean": statistics.mean(dev),
        "deviation_bps_median": statistics.median(dev),
        "deviation_bps_p10": pct(dev, 0.10),
        "deviation_bps_p90": pct(dev, 0.90),
        "deviation_bps_abs_mean": statistics.mean(abs(x) for x in dev),
        "n_positive_after_cost": n_pos,
        "positive_rate": n_pos / n,
        "net_bps_after_cost_mean": statistics.mean(net),
        "net_bps_after_cost_median": statistics.median(net),
        "net_bps_after_cost_max": max(net),
        "net_bps_after_cost_min": min(net),
        "sum_theoretical_profit_usdg_over_all_ticks": sum(profit),
        "mean_theoretical_profit_usdg_when_positive": (
            statistics.mean([p for p, x in zip(profit, net) if x > 0]) if n_pos > 0 else None
        ),
    })
    return cell


def main():
    raw_path = Path(sys.argv[1]) if len(sys.argv) > 1 else (ARTIFACT_DIR / "PROPAMM_MONITOR_RAW.jsonl")
    lines = raw_path.read_text().strip().splitlines()
    ticks = [json.loads(l) for l in lines if l.strip()]

    # index quotes by (symbol, size) -> list of (buy_price, sell_price, passive_price, fee_frac)
    per_cell = {}
    n_ticks_total = len(ticks)
    n_ticks_complete = 0
    first_ts = ticks[0]["ts_utc"] if ticks else None
    last_ts = ticks[-1]["ts_utc"] if ticks else None
    first_block = ticks[0]["block_at_tick_start"] if ticks else None
    last_block = ticks[-1]["block_at_tick_start"] if ticks else None

    for t in ticks:
        tick_pairs_complete = 0
        for sym, p in t.get("pairs", {}).items():
            passive_price_raw = p.get("passive_price_usdg_per_stock")
            fee_bps_x100 = p.get("passive_fee_bps_x100")
            if passive_price_raw is None or fee_bps_x100 is None:
                continue
            passive_price = Decimal(passive_price_raw)
            fee_frac = Decimal(fee_bps_x100) / Decimal(1_000_000)  # fee_bps_x100 is fee*1e6 (e.g. 3000 = 0.3%)

            by_size = {}
            for q in p["quotes"]:
                by_size.setdefault(q["size_usdg"], {})[q["direction"]] = q

            pair_complete_all_sizes = True
            for size, d in by_size.items():
                buy_q = d.get("usdg_to_stock")
                sell_q = d.get("stock_to_usdg")
                if not buy_q or not sell_q or buy_q.get("error") or sell_q.get("error"):
                    pair_complete_all_sizes = False
                    continue
                if not buy_q.get("amount_out_raw") or not sell_q.get("amount_out_raw"):
                    pair_complete_all_sizes = False
                    continue
                buy_price = Decimal(buy_q["amount_in_raw"]) / Decimal(10**6) / (Decimal(buy_q["amount_out_raw"]) / Decimal(10**18))
                sell_price = Decimal(sell_q["amount_out_raw"]) / Decimal(10**6) / (Decimal(sell_q["amount_in_raw"]) / Decimal(10**18))
                per_cell.setdefault((sym, size), []).append((buy_price, sell_price, passive_price, fee_frac))
            if pair_complete_all_sizes:
                tick_pairs_complete += 1
        if tick_pairs_complete > 0:
            n_ticks_complete += 1

    results = {}
    for (sym, size), rows in sorted(per_cell.items()):
        results.setdefault(sym, {})[str(size)] = compute_cell(sym, size, rows)

    out = {
        "schema_version": "r16-propamm-analysis/1.0",
        "raw_input_file": str(raw_path),
        "n_ticks_total": n_ticks_total,
        "n_ticks_with_at_least_one_complete_pair": n_ticks_complete,
        "first_tick_ts_utc": first_ts,
        "last_tick_ts_utc": last_ts,
        "first_block": first_block,
        "last_block": last_block,
        "elapsed_span_blocks": (last_block - first_block) if (first_block and last_block) else None,
        "cells": results,
    }

    # Overall verdict inputs -- pure aggregation, no adjectives, no pre-written sentence.
    all_cells = [c for sym_d in results.values() for c in sym_d.values()]
    non_degenerate = [c for c in all_cells if not c["DEGENERATE"]]
    out["overall"] = {
        "n_cells_total": len(all_cells),
        "n_cells_degenerate": len(all_cells) - len(non_degenerate),
        "n_cells_non_degenerate": len(non_degenerate),
        "n_cells_with_any_positive_after_cost": sum(1 for c in non_degenerate if c["n_positive_after_cost"] > 0),
        "sum_n_valid_ticks_non_degenerate": sum(c["n_valid_ticks"] for c in non_degenerate),
        "sum_n_positive_after_cost_non_degenerate": sum(c["n_positive_after_cost"] for c in non_degenerate),
        "overall_positive_rate_non_degenerate": (
            sum(c["n_positive_after_cost"] for c in non_degenerate) / sum(c["n_valid_ticks"] for c in non_degenerate)
            if sum(c["n_valid_ticks"] for c in non_degenerate) > 0 else None
        ),
        "sum_theoretical_profit_usdg_all_non_degenerate_cells": sum(
            c["sum_theoretical_profit_usdg_over_all_ticks"] for c in non_degenerate
        ),
    }

    out_path = ARTIFACT_DIR / "PROPAMM_ANALYSIS.json"
    out_path.write_text(json.dumps(out, indent=2, default=str))
    print(f"WROTE {out_path}")
    print(json.dumps(out["overall"], indent=2, default=str))


if __name__ == "__main__":
    main()
