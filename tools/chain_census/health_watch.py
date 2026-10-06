#!/usr/bin/env python3
"""
tools/chain_census/health_watch.py: read-only nitro node health monitor.

Every --interval-s writes one jsonl row: wall clock, eth_syncing, head, lag_s (wall clock minus head
block timestamp) and /proc/loadavg (null when not on Linux).  When lag_s > --max-lag-s for
--consecutive consecutive ticks the --stop-file is created and the process exits with code 4.
Any healthy tick resets the consecutive counter.  A tick whose RPC fails counts as unhealthy.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def read_loadavg(path: str = "/proc/loadavg") -> Optional[List[float]]:
    try:
        with open(path, "r", encoding="utf-8") as f:
            return [float(x) for x in f.read().split()[:3]]
    except (OSError, ValueError):
        return None


def sample(client: Any, now: float) -> Dict[str, Any]:
    row: Dict[str, Any] = {"wall_ts": now, "syncing": None, "head": None, "head_ts": None, "lag_s": None,
                           "loadavg": read_loadavg(), "error": None}
    try:
        row["syncing"] = client.call("eth_syncing", []).get("result")
        head = int(client.call("eth_blockNumber", [])["result"], 16)
        blk = client.call("eth_getBlockByNumber", [hex(head), False])["result"]
        row["head"] = head
        row["head_ts"] = int(blk["timestamp"], 16)
        row["lag_s"] = now - row["head_ts"]
    except Exception as e:  # unreachable node counts as unhealthy
        row["error"] = str(e)
    return row


def is_breach(row: Dict[str, Any], max_lag_s: float) -> bool:
    return row["lag_s"] is None or row["lag_s"] > max_lag_s


def run(client: Any, interval_s: float, max_lag_s: float, consecutive: int, stop_file: Path,
        out_path: Path, max_ticks: Optional[int] = None,
        sleep: Callable[[float], None] = time.sleep, clock: Callable[[], float] = time.time) -> int:
    streak = 0
    ticks = 0
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    while max_ticks is None or ticks < max_ticks:
        row = sample(client, clock())
        streak = streak + 1 if is_breach(row, max_lag_s) else 0
        row["breach_streak"] = streak
        with open(out_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(row) + "\n")
        ticks += 1
        if streak >= consecutive:
            Path(stop_file).parent.mkdir(parents=True, exist_ok=True)
            Path(stop_file).touch()
            return 4
        if max_ticks is None or ticks < max_ticks:
            sleep(interval_s)
    return 0


def parse_args(argv=None):
    p = argparse.ArgumentParser(description="Read-only nitro health watcher")
    p.add_argument("--rpc", type=str, default="http://172.31.19.150:8547")
    p.add_argument("--interval-s", type=float, default=60.0)
    p.add_argument("--max-lag-s", type=float, default=5.0)
    p.add_argument("--consecutive", type=int, default=3)
    p.add_argument("--stop-file", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True, help="health jsonl output")
    return p.parse_args(argv)


def main(argv=None) -> int:
    args = parse_args(argv)
    from tools.chain_census.collect import HttpRpcClient, RateLimiter
    client = HttpRpcClient(args.rpc, RateLimiter(5.0))
    return run(client, args.interval_s, args.max_lag_s, args.consecutive, args.stop_file, args.out)


if __name__ == "__main__":
    sys.exit(main())
