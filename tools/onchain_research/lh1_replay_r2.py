#!/usr/bin/env python3
"""LH1 Replay R2: Replay 28 liquidations on USDG/NET sell legs and simulate concentrated liquidity."""
import argparse
import csv
from decimal import Decimal
import json
from pathlib import Path
import statistics

V4_MAIN_POOL = "0x0d662a58507a46cd6a22632228306dc0d9c26f5fce90c37ced3b8358db33deb3"
V2_MAIN_POOL = "0x59f95461e68e0c77605299791e1449f175165b54"

NET_ADDR = "0xca9c78dd337a67f6e0077f65f5e9218719d30edf"
USDG_ADDR = "0x5fc5360d0400a0fd4f2af552add042d716f1d168"
WSNET_ADDR = "0x63c12667638f2ae6fc6ae09b43d98ec84a8586ea"

BANDS = (Decimal("0.01"), Decimal("0.02"), Decimal("0.05"))
CAPITALS_USD = (Decimal("1000"), Decimal("5000"), Decimal("20000"))
DIRECTIONS = ("USDG", "NET")


def decode_slot0(hex_str):
    if not hex_str or not isinstance(hex_str, str) or len(hex_str) != 66:
        return None, None
    val = int(hex_str, 16)
    sqrt_p = val & ((1 << 160) - 1)
    tick = (val >> 160) & ((1 << 24) - 1)
    if tick & (1 << 23):
        tick -= (1 << 24)
    return sqrt_p, tick


def simulate_v4_fill(capital_usd, band_x, P_t60_d, P_post_d, L_pool_d, v4_sold_net_raw_d, side="USDG"):
    if side == "NET":
        return {
            "eligible": False,
            "sample_status": "DEGENERATE",
            "reason": "token1 (NET) only is degenerate at lower price boundary of [P*(1-x), P]",
            "net_pnl_usd": "UNKNOWN",
            "fee_usd": "UNKNOWN",
            "fill_net_human": "UNKNOWN",
            "final_value_usd": "UNKNOWN",
            "roi": "UNKNOWN"
        }

    # Range in USDG per NET is [P*(1-x), P]
    # token0 is USDG, token1 is NET
    P_low_usdg = P_t60_d * (1 - band_x)
    P_high_usdg = P_t60_d
    sqrt_l = (Decimal(1000) / P_high_usdg).sqrt()
    sqrt_u = (Decimal(1000) / P_low_usdg).sqrt()

    initial_usdg_raw = capital_usd * Decimal(10**6)
    L_our = initial_usdg_raw * sqrt_l * sqrt_u / (sqrt_u - sqrt_l)
    share = L_our / (L_pool_d + L_our)

    our_sold_net_raw = v4_sold_net_raw_d * share
    max_absorbed_net_raw = L_our * (sqrt_u - sqrt_l)
    actual_absorbed_net_raw = min(our_sold_net_raw, max_absorbed_net_raw)

    sqrt_end = sqrt_l + actual_absorbed_net_raw / L_our
    usdg_paid_raw = L_our * (sqrt_end - sqrt_l) / (sqrt_end * sqrt_l)
    fee_net_raw = actual_absorbed_net_raw * Decimal("0.009")

    remaining_usdg_raw = initial_usdg_raw - usdg_paid_raw
    total_net_raw = actual_absorbed_net_raw + fee_net_raw

    val_remaining_usdg = remaining_usdg_raw / Decimal(10**6)
    val_net = (total_net_raw / Decimal(10**9)) * P_post_d
    final_value_usd = val_remaining_usdg + val_net
    net_pnl_usd = final_value_usd - capital_usd
    fee_usd = (fee_net_raw / Decimal(10**9)) * P_post_d

    return {
        "eligible": True,
        "sample_status": "MODELED",
        "reason": "V4 concentrated fill executed within single-range approximation",
        "net_pnl_usd": str(net_pnl_usd),
        "fee_usd": str(fee_usd),
        "fill_net_human": str(actual_absorbed_net_raw / Decimal(10**9)),
        "final_value_usd": str(final_value_usd),
        "roi": str(net_pnl_usd / capital_usd)
    }


def replay_r2(summary_path, state_path, tick_path, out_dir):
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    summary = json.loads(Path(summary_path).read_text())
    state_rows = [json.loads(line) for line in Path(state_path).read_text().splitlines()]
    tick_rows = [json.loads(line) for line in Path(tick_path).read_text().splitlines()] if tick_path and Path(tick_path).is_file() else []

    state_by_tx = {r["tx"].lower(): r for r in state_rows}

    txs = [tx for tx in summary.get("transactions", [])
           if tx.get("verified_trace") and tx.get("receipt_flows_verified")
           and tx.get("receipt_status_success") and tx.get("full_tx_identity_match")]

    sell_legs = []
    for tx in txs:
        tx_hash = tx["tx"].lower()
        b = tx.get("source_block")
        v4_events = tx.get("v4_swap_events_fresh_receipt", []) or []
        v2_events = tx.get("v2_swap_events_fresh_receipt", []) or []

        # Sell leg: swapper sells NET into pool -> amount1 < 0, amount0 > 0
        v4_net_sold_raw = sum(abs(ev.get("amount1")) for ev in v4_events
                              if ev.get("pool_id") == V4_MAIN_POOL and ev.get("amount1", 0) < 0 and ev.get("amount0", 0) > 0)
        v2_net_sold_raw = sum(ev.get("amount1In", 0) for ev in v2_events
                              if ev.get("pool") == V2_MAIN_POOL and ev.get("amount1In", 0) > 0)

        total_sold_net_raw = v4_net_sold_raw + v2_net_sold_raw
        v4_ratio = (Decimal(v4_net_sold_raw) / Decimal(total_sold_net_raw)) if total_sold_net_raw > 0 else Decimal(0)
        v2_ratio = (Decimal(v2_net_sold_raw) / Decimal(total_sold_net_raw)) if total_sold_net_raw > 0 else Decimal(0)

        st = state_by_tx.get(tx_hash)
        vals = (st or {}).get("state_values", {})
        s0_t60_hex = vals.get(f"tminus60_approx_b528:v4_slot0:{V4_MAIN_POOL}")
        s0_pre_hex = vals.get(f"liquidation_preblock:v4_slot0:{V4_MAIN_POOL}")
        s0_post_hex = vals.get(f"post_liquidation_10min_approx_b6000:v4_slot0:{V4_MAIN_POOL}")
        l_t60_raw = int(vals.get(f"tminus60_approx_b528:v4_liquidity:{V4_MAIN_POOL}", "0"), 16)

        # Family node archive rule: b >= 80,000,000
        archive_covered = (b >= 80000000)

        P_t60, P_pre, P_post = "UNKNOWN", "UNKNOWN", "UNKNOWN"
        if archive_covered and s0_t60_hex:
            sp_t60, _ = decode_slot0(s0_t60_hex)
            p_raw = (Decimal(sp_t60) / Decimal(2**96)) ** 2
            P_t60 = str(Decimal(1000) / p_raw)
        if archive_covered and s0_pre_hex:
            sp_pre, _ = decode_slot0(s0_pre_hex)
            p_raw = (Decimal(sp_pre) / Decimal(2**96)) ** 2
            P_pre = str(Decimal(1000) / p_raw)
        if archive_covered and s0_post_hex:
            sp_post, _ = decode_slot0(s0_post_hex)
            p_raw = (Decimal(sp_post) / Decimal(2**96)) ** 2
            P_post = str(Decimal(1000) / p_raw)

        pools = []
        if v4_net_sold_raw > 0:
            pools.append("V4:" + V4_MAIN_POOL)
        if v2_net_sold_raw > 0:
            pools.append("V2:" + V2_MAIN_POOL)
        pool_str = ";".join(pools) if pools else "NONE"

        sell_legs.append({
            "tx": tx_hash,
            "block": b,
            "sold_net_raw": total_sold_net_raw,
            "sold_net_human": str(Decimal(total_sold_net_raw) / Decimal(10**9)),
            "v4_sold_net_raw": v4_net_sold_raw,
            "v4_sold_net_human": str(Decimal(v4_net_sold_raw) / Decimal(10**9)),
            "v2_sold_net_raw": v2_net_sold_raw,
            "v2_sold_net_human": str(Decimal(v2_net_sold_raw) / Decimal(10**9)),
            "v4_route_ratio": str(v4_ratio),
            "v2_route_ratio": str(v2_ratio),
            "pool": pool_str,
            "slot0_tminus60_p_usdg": P_t60,
            "slot0_preblock_p_usdg": P_pre,
            "slot0_post10min_p_usdg": P_post,
            "liquidity_tminus60": l_t60_raw if (archive_covered and s0_t60_hex) else "UNKNOWN",
            "archive_covered": archive_covered,
        })

    # Output sell_legs.csv
    sell_legs_path = out_dir / "sell_legs.csv"
    with sell_legs_path.open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(sell_legs[0].keys()))
        writer.writeheader()
        writer.writerows(sell_legs)

    scenarios = []
    group_rows = {}
    for leg in sell_legs:
        tx_hash = leg["tx"]
        b = leg["block"]
        archive_covered = leg["archive_covered"]
        v4_sold_raw = Decimal(leg["v4_sold_net_raw"])

        for band in BANDS:
            for cap in CAPITALS_USD:
                for side in DIRECTIONS:
                    group_key = (str(band), str(cap), side)

                    if not archive_covered:
                        row = {
                            "tx": tx_hash, "block": b, "band_fraction": str(band), "capital_usd": str(cap), "side": side,
                            "eligible": False, "sample_status": "UNKNOWN",
                            "reason": "archive block < 80,000,000 unavailable on family archive node",
                            "net_pnl_usd": "UNKNOWN", "fee_usd": "UNKNOWN", "fill_net_human": "UNKNOWN",
                            "final_value_usd": "UNKNOWN", "roi": "UNKNOWN"
                        }
                    elif leg["slot0_tminus60_p_usdg"] == "UNKNOWN" or leg["slot0_post10min_p_usdg"] == "UNKNOWN":
                        row = {
                            "tx": tx_hash, "block": b, "band_fraction": str(band), "capital_usd": str(cap), "side": side,
                            "eligible": False, "sample_status": "UNKNOWN",
                            "reason": "V4 pool state or 10min slot0 price missing/not collected",
                            "net_pnl_usd": "UNKNOWN", "fee_usd": "UNKNOWN", "fill_net_human": "UNKNOWN",
                            "final_value_usd": "UNKNOWN", "roi": "UNKNOWN"
                        }
                    elif v4_sold_raw == 0:
                        reason = "only V2 swap or zero V4 routing (V2 leakage, 0 fill)" if side == "USDG" else "token1 (NET) only degenerate"
                        if side == "USDG":
                            row = {
                                "tx": tx_hash, "block": b, "band_fraction": str(band), "capital_usd": str(cap), "side": side,
                                "eligible": True, "sample_status": "MODELED", "reason": reason,
                                "net_pnl_usd": "0", "fee_usd": "0", "fill_net_human": "0", "final_value_usd": str(cap), "roi": "0"
                            }
                        else:
                            row = {
                                "tx": tx_hash, "block": b, "band_fraction": str(band), "capital_usd": str(cap), "side": side,
                                "eligible": False, "sample_status": "DEGENERATE", "reason": reason,
                                "net_pnl_usd": "UNKNOWN", "fee_usd": "UNKNOWN", "fill_net_human": "UNKNOWN",
                                "final_value_usd": "UNKNOWN", "roi": "UNKNOWN"
                            }
                    else:
                        P_t60_d = Decimal(leg["slot0_tminus60_p_usdg"])
                        P_post_d = Decimal(leg["slot0_post10min_p_usdg"])
                        L_pool_d = Decimal(leg["liquidity_tminus60"])
                        sim = simulate_v4_fill(cap, band, P_t60_d, P_post_d, L_pool_d, v4_sold_raw, side)
                        row = {"tx": tx_hash, "block": b, "band_fraction": str(band), "capital_usd": str(cap), "side": side, **sim}

                    scenarios.append(row)
                    group_rows.setdefault(group_key, []).append(row)

    scenarios_path = out_dir / "scenarios.csv"
    with scenarios_path.open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(scenarios[0].keys()))
        writer.writeheader()
        writer.writerows(scenarios)

    group_summaries = {}
    for group_key, rows in sorted(group_rows.items()):
        band_str, cap_str, side = group_key
        eligible = [r for r in rows if r["eligible"] and r["net_pnl_usd"] != "UNKNOWN"]
        n_eligible = len(eligible)

        if n_eligible < 5:
            verdict = "DEGENERATE"
            group_summaries["|".join(group_key)] = {
                "band_fraction": band_str, "capital_usd": cap_str, "side": side, "verdict": verdict,
                "eligible_n": n_eligible, "total_n": len(rows), "median_net_usd": None, "sum_net_usd": None,
                "win_rate": None, "median_roi": None, "daily_net_usd": None
            }
        else:
            pnls = [Decimal(r["net_pnl_usd"]) for r in eligible]
            rois = [Decimal(r["roi"]) for r in eligible]
            med_pnl = statistics.median(pnls)
            sum_pnl = sum(pnls)
            win_rate = Decimal(sum(p > 0 for p in pnls)) / Decimal(len(pnls))
            med_roi = statistics.median(rois)
            verdict = "POSITIVE" if med_pnl > Decimal("1e-9") else ("NEGATIVE" if med_pnl < -Decimal("1e-9") else "ZERO_WITHIN_EPSILON")

            daily_frequency = Decimal("28") / (Decimal("532493") / Decimal("86400"))
            daily_net = med_pnl * daily_frequency

            group_summaries["|".join(group_key)] = {
                "band_fraction": band_str, "capital_usd": cap_str, "side": side, "verdict": verdict,
                "eligible_n": n_eligible, "total_n": len(rows), "median_net_usd": str(med_pnl),
                "sum_net_usd": str(sum_pnl), "win_rate": str(win_rate), "median_roi": str(med_roi),
                "daily_frequency": str(daily_frequency), "daily_net_usd": str(daily_net)
            }

    summary_data = {
        "total_tx_count": len(txs),
        "sell_leg_count": len(sell_legs),
        "v4_main_pool": V4_MAIN_POOL,
        "v2_main_pool": V2_MAIN_POOL,
        "archive_covered_txs": sum(1 for leg in sell_legs if leg["archive_covered"]),
        "archive_uncovered_txs": sum(1 for leg in sell_legs if not leg["archive_covered"]),
        "total_v4_net_sold_human": str(sum(Decimal(leg["v4_sold_net_human"]) for leg in sell_legs)),
        "total_v2_net_sold_human": str(sum(Decimal(leg["v2_sold_net_human"]) for leg in sell_legs)),
        "total_sold_net_human": str(sum(Decimal(leg["sold_net_human"]) for leg in sell_legs)),
        "v4_volume_share": str(sum(Decimal(leg["v4_sold_net_human"]) for leg in sell_legs) / sum(Decimal(leg["sold_net_human"]) for leg in sell_legs)),
        "v2_volume_share": str(sum(Decimal(leg["v2_sold_net_human"]) for leg in sell_legs) / sum(Decimal(leg["sold_net_human"]) for leg in sell_legs)),
        "liquidations_timespan_seconds": 532493,
        "liquidations_timespan_days": str(Decimal("532493") / Decimal("86400")),
        "frequency_per_day": str(Decimal("28") / (Decimal("532493") / Decimal("86400"))),
        "frequency_30d_projection": str((Decimal("28") / (Decimal("532493") / Decimal("86400"))) * Decimal("30")),
        "group_summaries": group_summaries,
    }

    summary_path_out = out_dir / "summary.json"
    with summary_path_out.open("w") as f:
        json.dump(summary_data, f, indent=2)

    return summary_data


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--summary", required=True)
    parser.add_argument("--state", required=True)
    parser.add_argument("--ticks", default=None)
    parser.add_argument("--out", required=True)
    args = parser.parse_args()
    replay_r2(args.summary, args.state, args.ticks, args.out)
