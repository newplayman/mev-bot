#!/usr/bin/env python3
"""Driver script to run all 12 census windows sequentially on Base Tier 0 RPC.
Supports:
- Resume from checkpoint (skips windows that already have valid result.json)
- Unified rpc_log.jsonl logging
- Automatic summary aggregation into d2_windows_summary.json
- Disk and request limits enforcement
"""
import argparse
import datetime as dt
import json
import os
import sys
import time
from pathlib import Path

import d2_census as m


def is_window_complete(win_dir: Path) -> bool:
    res_file = win_dir / "result.json"
    if not res_file.exists():
        return False
    try:
        data = json.loads(res_file.read_text(encoding="utf-8"))
        return "headline" in data and "distinct_bot_contracts" in data
    except Exception:
        return False


def run_window(win_info: dict, rpc_file: str, base_out_dir: Path, rpc_log_file: Path, workers: int = 3):
    win_id = win_info["id"]
    win_dir = base_out_dir / "windows" / win_id
    win_dir.mkdir(parents=True, exist_ok=True)

    if is_window_complete(win_dir):
        print(f"[{dt.datetime.now().isoformat()}] [SKIP] Window {win_id} already complete.", flush=True)
        return json.loads((win_dir / "result.json").read_text(encoding="utf-8"))

    print(f"[{dt.datetime.now().isoformat()}] [START] Running Window {win_id} ({win_info['from_block']}..{win_info['to_block']}) tag={win_info['tag']}", flush=True)
    t0 = time.time()
    res = m.run_census(
        chain_id=8453,
        rpc_file=rpc_file,
        from_block=win_info["from_block"],
        to_block=win_info["to_block"],
        out_dir=str(win_dir),
        workers=workers,
        rpc_log_file=str(rpc_log_file)
    )
    dur = time.time() - t0
    h = res["headline"]
    print(f"[{dt.datetime.now().isoformat()}] [DONE] Window {win_id} finished in {dur:.1f}s | Cyclic={res['cyclic']} (n={h['n']}) | Gross=${h['gross_usd']:,.2f} | Net=${h['net_usd']:,.2f}", flush=True)
    return res


def aggregate_summary(base_out_dir: Path, windows_meta: list[dict]):
    results = []
    for w in windows_meta:
        win_dir = base_out_dir / "windows" / w["id"]
        res_file = win_dir / "result.json"
        if res_file.exists():
            try:
                res = json.loads(res_file.read_text(encoding="utf-8"))
                res["window_meta"] = w
                results.append(res)
            except Exception as e:
                print(f"Error loading {res_file}: {e}", file=sys.stderr)

    burst_results = [r for r in results if r["window_meta"]["tag"] == "burst"]
    calm_results = [r for r in results if r["window_meta"]["tag"] == "calm"]

    def calc_group_stats(group_res: list[dict]):
        if not group_res:
            return {}
        n_windows = len(group_res)
        gross_sum = sum(r["headline"]["gross_usd"] for r in group_res)
        gas_sum = sum(r["headline"]["gas_usd"] for r in group_res)
        net_sum = sum(r["headline"]["net_usd"] for r in group_res)
        cyclic_txs = sum(r["cyclic"] for r in group_res)
        candidates = sum(r["candidates"] for r in group_res)

        nets = [r["headline"]["net_usd"] for r in group_res]
        grosses = [r["headline"]["gross_usd"] for r in group_res]
        net_median = sorted(nets)[len(nets) // 2]
        gross_median = sorted(grosses)[len(grosses) // 2]

        # Priority fee & total fee medians across all txs in group
        prio_p50s = [r["priority_fee_ratio"]["p50_median"] for r in group_res if r["priority_fee_ratio"]["p50_median"] is not None]
        tot_p50s = [r["total_fee_ratio"]["p50_median"] for r in group_res if r["total_fee_ratio"]["p50_median"] is not None]
        same_block_ratios = [r["same_block_trigger"]["same_block_ratio"] for r in group_res if r["same_block_trigger"]["same_block_ratio"] is not None]

        # Upper-bound daily extrapolation: sum of 6 windows * 4
        # (If less than 6 windows, scaled proportionally to 24 hours)
        daily_net_upper_bound = (net_sum / n_windows) * 24.0 if n_windows > 0 else 0.0
        daily_gross_upper_bound = (gross_sum / n_windows) * 24.0 if n_windows > 0 else 0.0

        return {
            "window_count": n_windows,
            "total_candidates": candidates,
            "total_cyclic_txs": cyclic_txs,
            "sum_gross_usd": round(gross_sum, 2),
            "sum_gas_usd": round(gas_sum, 2),
            "sum_net_usd": round(net_sum, 2),
            "median_window_gross_usd": round(gross_median, 2),
            "median_window_net_usd": round(net_median, 2),
            "daily_net_upper_bound_usd": round(daily_net_upper_bound, 2),
            "daily_gross_upper_bound_usd": round(daily_gross_upper_bound, 2),
            "priority_fee_ratio_median": round(sum(prio_p50s) / len(prio_p50s), 4) if prio_p50s else None,
            "total_fee_ratio_median": round(sum(tot_p50s) / len(tot_p50s), 4) if tot_p50s else None,
            "same_block_ratio_mean": round(sum(same_block_ratios) / len(same_block_ratios), 4) if same_block_ratios else None
        }

    summary = {
        "generated_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        "total_windows": len(results),
        "burst_day": {
            "date": "2026-10-15",
            "stats": calc_group_stats(burst_results)
        },
        "calm_day": {
            "date": "2026-10-18",
            "stats": calc_group_stats(calm_results)
        },
        "windows": results
    }

    sum_path = base_out_dir / "d2_windows_summary.json"
    sum_path.write_text(json.dumps(summary, indent=2, default=str), encoding="utf-8")
    print(f"Summary written to {sum_path}")
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rpc-file", default="rpc_pools_tier0.json")
    parser.add_argument("--windows-file", default="windows.json")
    parser.add_argument("--out-dir", default=".")
    parser.add_argument("--workers", type=int, default=3)
    parser.add_argument("--single-window", help="Only run a single window ID (e.g. 20261015_02)")
    args = parser.parse_args()

    base_out = Path(args.out_dir).resolve()
    rpc_file = str(Path(args.rpc_file).resolve())
    win_file = Path(args.windows_file).resolve()
    rpc_log_file = base_out / "rpc_log.jsonl"

    windows_meta = json.loads(win_file.read_text(encoding="utf-8"))
    if args.single_window:
        windows_meta = [w for w in windows_meta if w["id"] == args.single_window]
        if not windows_meta:
            raise SystemExit(f"Window {args.single_window} not found in {win_file}")
    else:
        # Strict order: calm day (2026-10-18) 6 windows first, then burst day (2026-10-15) remaining 5 windows
        calm_wins = [w for w in windows_meta if w.get("day") == "2026-10-18"]
        burst_wins = [w for w in windows_meta if w.get("day") == "2026-10-15"]
        calm_wins.sort(key=lambda w: w["hour"])
        burst_wins.sort(key=lambda w: w["hour"])
        windows_meta = calm_wins + burst_wins

    print(f"Starting driver with {len(windows_meta)} windows. Base out dir: {base_out}")
    for w in windows_meta:
        run_window(w, rpc_file, base_out, rpc_log_file, workers=args.workers)
        all_meta = json.loads(win_file.read_text(encoding="utf-8"))
        aggregate_summary(base_out, all_meta)


if __name__ == "__main__":
    main()
