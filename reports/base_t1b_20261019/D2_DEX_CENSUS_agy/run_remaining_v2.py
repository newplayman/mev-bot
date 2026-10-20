#!/usr/bin/env python3
"""v2 driver: runs ONLY the 3 remaining census windows (20261015_14 / _18 / _22) with d2_census_v2.

- imports d2_census_v2 (stage 2 keeps only stage-1 candidate receipts, gzip; v2 disk budget 300 MB; RPC discipline:
  free tier-0 pool only, <=1 req/s/endpoint, 429/5xx backoff 30s->10min, 403/Cloudflare/quota => endpoint dropped,
  every request logged to windows_v2/rpc_log.jsonl, total budget 40,000 requests)
- output: windows_v2/<window id>/ (never touches windows/ nor launch_redo/)
- resume: windows that already have a valid result.json under windows_v2/ are skipped
"""
import argparse
import datetime as dt
import json
import sys
import time
import traceback
from pathlib import Path

import d2_census_v2 as m

REMAINING = ["20261015_14", "20261015_18", "20261015_22"]


def is_window_complete(win_dir: Path) -> bool:
    res_file = win_dir / "result.json"
    if not res_file.exists():
        return False
    try:
        data = json.loads(res_file.read_text(encoding="utf-8"))
        return "headline" in data and "distinct_bot_contracts" in data
    except Exception:
        return False


def dir_bytes(p: Path) -> int:
    return sum(f.stat().st_size for f in p.rglob("*") if f.is_file())


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--rpc-file", default="rpc_pools_tier0.json")
    ap.add_argument("--windows-file", default="windows.json")
    ap.add_argument("--out-dir", default="windows_v2")
    ap.add_argument("--workers", type=int, default=3)
    args = ap.parse_args()

    out_base = Path(args.out_dir).resolve()
    out_base.mkdir(parents=True, exist_ok=True)
    rpc_file = str(Path(args.rpc_file).resolve())
    rpc_log_file = out_base / "rpc_log.jsonl"
    meta = {w["id"]: w for w in json.loads(Path(args.windows_file).read_text(encoding="utf-8"))}

    status = {}
    for wid in REMAINING:
        w = meta[wid]
        win_dir = out_base / wid
        win_dir.mkdir(parents=True, exist_ok=True)
        if is_window_complete(win_dir):
            print(f"[{dt.datetime.now().isoformat()}] [SKIP] {wid} already complete", flush=True)
            status[wid] = "DONE(skipped)"
            continue
        print(f"[{dt.datetime.now().isoformat()}] [START] {wid} blocks {w['from_block']}..{w['to_block']} tag={w['tag']}", flush=True)
        t0 = time.time()
        try:
            res = m.run_census(chain_id=8453, rpc_file=rpc_file, from_block=w["from_block"], to_block=w["to_block"],
                               out_dir=str(win_dir), workers=args.workers, rpc_log_file=str(rpc_log_file))
            h = res["headline"]
            print(f"[{dt.datetime.now().isoformat()}] [DONE] {wid} {time.time() - t0:.0f}s | candidates={res['candidates']} "
                  f"cyclic={res['cyclic']} (clean n={h['n']}) gross=${h['gross_usd']:,.2f} net=${h['net_usd']:,.2f} | "
                  f"req(this run)={res['rpc_usage']['requests_this_window_run']} v2bytes={res['v2_disk']['v2_total_bytes_after_this_window_run']}", flush=True)
            status[wid] = "DONE"
        except m.BudgetError as e:
            print(f"[{dt.datetime.now().isoformat()}] [BUDGET-STOP] {wid}: {e}", flush=True)
            status[wid] = f"PARTIAL(budget): {e}"
            break
        except Exception as e:  # keep going with the next window, report PARTIAL at the end
            traceback.print_exc()
            print(f"[{dt.datetime.now().isoformat()}] [FAIL] {wid}: {type(e).__name__}: {e}", flush=True)
            status[wid] = f"PARTIAL({type(e).__name__}): {e}"

    final = {
        "finished_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        "windows": status,
        "windows_v2_dir_bytes": dir_bytes(out_base),
        "rpc_log_lines": sum(1 for _ in rpc_log_file.open("r", encoding="utf-8")) if rpc_log_file.exists() else 0,
    }
    (out_base / "run_status.json").write_text(json.dumps(final, indent=2), encoding="utf-8")
    print(json.dumps(final, indent=2), flush=True)


if __name__ == "__main__":
    main()
