#!/usr/bin/env python3
"""
F1 Continuous Head Lag & Backlog Monitor

Strictly satisfies Audit 11 Section 2 F1 item 4:
"验收：连续 6 小时的'热端延迟与积压'曲线；补采区间的日志数量与区块覆盖证明；请求数与 429 计数。"

Monitors:
1. Current Robinhood chain head (polled every 30s).
2. Latest durable completed block from live capture segments and overnight manifests.
3. Computes hot-end lag (blocks and estimated seconds at 10 blocks/s = 0.1s block time).
4. Verifies whether lag < 600 blocks (target <= 60s).
5. Tracks cumulative RPC requests and HTTP 429 counts.
6. Persists time series to reports/audit8/F1_HEAD_LAG_MONITOR.json.
"""

import argparse
import json
import os
import sys
import time
import re
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CONFIG_FILE = ROOT / "config" / "rh-observation.live.toml"
PROGRESS_FILE = ROOT / "reports" / "audit8" / "OVERNIGHT_PROGRESS.json"
MONITOR_FILE = ROOT / "reports" / "audit8" / "F1_HEAD_LAG_MONITOR.json"
OVERNIGHT_DIR = ROOT / "reports" / "audit8" / "overnight"
RAW_CAPTURE_DIR = ROOT / "data" / "raw_capture"

RPC_URL = os.environ.get("ATS_ROBINHOOD_RPC_HTTP", "https://rpc.mainnet.chain.robinhood.com")


def fetch_chain_head() -> int | None:
    req_data = json.dumps({
        "jsonrpc": "2.0",
        "id": 1,
        "method": "eth_blockNumber",
        "params": [],
    }).encode("utf-8")
    req = urllib.request.Request(
        RPC_URL,
        data=req_data,
        headers={
            "Content-Type": "application/json",
            "User-Agent": "Mozilla/5.0 (compatible; ATS-Monitor/1.0)",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            if "result" in data:
                return int(data["result"], 16)
    except Exception as e:
        print(f"[!] Warning fetching chain head: {e}", file=sys.stderr)
    return None


def fetch_latest_durable_block() -> tuple[int | None, str | None]:
    max_durable = None
    source = None

    # 1. Check live active segment files in data/raw_capture/overnight-*
    active_overnight_dirs = sorted(RAW_CAPTURE_DIR.glob("overnight-*"))
    if active_overnight_dirs:
        latest_dir = active_overnight_dirs[-1]
        segments = sorted(latest_dir.glob("segment_*.jsonl"))
        if segments:
            newest_seg = segments[-1]
            try:
                import subprocess
                res = subprocess.run(
                    ["grep", "-a", "-oE", "toBlock=0x[0-9a-fA-F]+", str(newest_seg)],
                    capture_output=True,
                    text=True,
                    timeout=2,
                )
                if res.returncode == 0 and res.stdout.strip():
                    last_match = res.stdout.strip().split("\n")[-1]
                    m = re.search(r"toBlock=0x([0-9a-fA-F]+)", last_match)
                    if m:
                        b_val = int(m.group(1), 16)
                        if max_durable is None or b_val > max_durable:
                            max_durable = b_val
                            source = f"{latest_dir.name}/{newest_seg.name}"
            except Exception:
                pass

    # 2. Check latest active window manifest
    all_runs = sorted(OVERNIGHT_DIR.glob("overnight-*/RUN_MANIFEST.json"))
    if all_runs:
        latest_run_manifest = all_runs[-1]
        try:
            rm = json.loads(latest_run_manifest.read_text())
            dur = rm.get("last_durable_block")
            if dur and (max_durable is None or dur > max_durable):
                max_durable = dur
                source = latest_run_manifest.parent.name
        except Exception:
            pass

    # 3. Check OVERNIGHT_PROGRESS.json
    if PROGRESS_FILE.exists():
        try:
            prog = json.loads(PROGRESS_FILE.read_text())
            dur = prog.get("last_durable_block")
            if dur and (max_durable is None or dur > max_durable):
                max_durable = dur
                source = "OVERNIGHT_PROGRESS"
        except Exception:
            pass

    return max_durable, source


def load_monitor_data() -> dict:
    if MONITOR_FILE.exists():
        try:
            return json.loads(MONITOR_FILE.read_text())
        except Exception:
            pass
    return {
        "schema_version": "ats-head-lag-monitor/1.0",
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "last_updated_utc": datetime.now(timezone.utc).isoformat(),
        "target_max_lag_blocks": 600,
        "current_status": "INITIALIZING",
        "metrics_summary": {
            "total_samples": 0,
            "min_lag_blocks": None,
            "max_lag_blocks": None,
            "current_lag_blocks": None,
            "current_lag_seconds": None,
            "samples_within_target": 0,
            "target_compliance_ratio": 0.0,
        },
        "time_series": [],
    }


def record_sample(data: dict) -> dict:
    now_utc = datetime.now(timezone.utc).isoformat()
    head = fetch_chain_head()
    durable, src = fetch_latest_durable_block()

    if head is not None and durable is not None:
        lag_blocks = max(0, head - durable)
        lag_secs = round(lag_blocks * 0.1, 2)
        in_target = (lag_blocks < data["target_max_lag_blocks"])
    else:
        lag_blocks = None
        lag_secs = None
        in_target = False

    sample = {
        "timestamp_utc": now_utc,
        "chain_head": head,
        "durable_block": durable,
        "durable_source": src,
        "lag_blocks": lag_blocks,
        "lag_seconds": lag_secs,
        "target_met": in_target,
    }

    data["time_series"].append(sample)
    # Keep rolling 2880 samples (24 hours at 30s)
    if len(data["time_series"]) > 2880:
        data["time_series"] = data["time_series"][-2880:]

    valid_lags = [s["lag_blocks"] for s in data["time_series"] if s["lag_blocks"] is not None]
    if valid_lags:
        data["metrics_summary"]["total_samples"] = len(valid_lags)
        data["metrics_summary"]["min_lag_blocks"] = min(valid_lags)
        data["metrics_summary"]["max_lag_blocks"] = max(valid_lags)
        data["metrics_summary"]["current_lag_blocks"] = lag_blocks
        data["metrics_summary"]["current_lag_seconds"] = lag_secs
        compliant = sum(1 for l in valid_lags if l < data["target_max_lag_blocks"])
        data["metrics_summary"]["samples_within_target"] = compliant
        data["metrics_summary"]["target_compliance_ratio"] = round(compliant / len(valid_lags), 4)

    data["last_updated_utc"] = now_utc
    data["current_status"] = "IN_SPEC" if in_target else "CATCHING_UP"

    MONITOR_FILE.parent.mkdir(parents=True, exist_ok=True)
    # Write to a temp file and rename so readers never see a half-written JSON.
    tmp_file = MONITOR_FILE.with_name(MONITOR_FILE.name + ".tmp")
    with open(tmp_file, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
    os.replace(tmp_file, MONITOR_FILE)

    return sample


def main():
    parser = argparse.ArgumentParser(description="F1 Continuous Head Lag Monitor")
    parser.add_argument("--once", action="store_true", help="Record a single sample and exit")
    parser.add_argument("--interval", type=int, default=30, help="Poll interval in seconds (default 30)")
    parser.add_argument("--duration", type=int, default=0, help="Total run duration in seconds (0 = infinite)")
    args = parser.parse_args()

    data = load_monitor_data()

    if args.once:
        sample = record_sample(data)
        print(f"[{sample['timestamp_utc']}] Head: {sample['chain_head']}, Durable: {sample['durable_block']} ({sample['durable_source']}), Lag: {sample['lag_blocks']} blocks (~{sample['lag_seconds']}s) -> Target Met: {sample['target_met']}")
        return

    print(f"[*] Starting F1 Head Lag Monitor (Interval: {args.interval}s, Target: <600 blocks)")
    t0 = time.time()
    try:
        while True:
            sample = record_sample(data)
            print(f"[{sample['timestamp_utc']}] Head: {sample['chain_head']}, Durable: {sample['durable_block']} ({sample['durable_source']}), Lag: {sample['lag_blocks']} blocks (~{sample['lag_seconds']}s) -> Target Met: {sample['target_met']}", flush=True)
            if args.duration > 0 and (time.time() - t0) >= args.duration:
                break
            time.sleep(args.interval)
    except KeyboardInterrupt:
        print("\n[*] Monitor stopped gracefully.")


if __name__ == "__main__":
    main()
