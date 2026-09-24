#!/usr/bin/env python3
"""
Probe BSC Latency, Head Lag, and Block Intervals.
Generates reports/BSC_LATENCY.json.
Conforms to R13-C:
- RTT distribution per endpoint (eth_blockNumber, n >= 100, p50, p95, p99).
- Head lag distribution across endpoints.
- Block interval distribution calculated from >= 1,000 consecutive block headers.
- Audit logging of all requests to reports/RPC_REQUEST_AUDIT.jsonl.
- Includes input_manifest and audit_log_line_range.
"""

import os
import sys
import json
import time
from pathlib import Path
from datetime import datetime, timezone
from typing import Dict, Any, List, Optional

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools.bsc_rpc_client import BscRpcClient
from tools.probe_endpoints import ENDPOINTS

REPORTS_DIR = ROOT / "reports"


def percentile(data: List[float], p: float) -> float:
    if not data:
        return 0.0
    sorted_d = sorted(data)
    idx = int(round((len(sorted_d) - 1) * (p / 100.0)))
    return sorted_d[idx]


def probe_latency(n_samples: int = 100) -> Dict[str, Any]:
    client = BscRpcClient()
    start_line = client.get_current_audit_line_count() + 1

    rtt_by_endpoint: Dict[str, List[float]] = {ep["alias"]: [] for ep in ENDPOINTS}
    head_by_round: List[Dict[str, int]] = []

    print(f"[*] Starting RTT and Head Probe (n={n_samples} samples per endpoint)...")
    for r in range(n_samples):
        round_heads: Dict[str, int] = {}
        for ep in ENDPOINTS:
            alias = ep["alias"]
            url = ep["http_url"]
            res = client.call(alias, url, "eth_blockNumber", [])
            if res["ok"] and res.get("result"):
                bn = int(res["result"], 16)
                round_heads[alias] = bn
                rtt_by_endpoint[alias].append(res["duration_ms"])
            else:
                rtt_by_endpoint[alias].append(res["duration_ms"])

        if round_heads:
            head_by_round.append(round_heads)

        if (r + 1) % 20 == 0 or (r + 1) == n_samples:
            print(f"    - Completed {r + 1}/{n_samples} sample rounds...")

    # Calculate RTT stats per endpoint
    rtt_summary: Dict[str, Any] = {}
    for alias, latencies in rtt_by_endpoint.items():
        if latencies:
            rtt_summary[alias] = {
                "sample_count": len(latencies),
                "p50_ms": round(percentile(latencies, 50), 2),
                "p95_ms": round(percentile(latencies, 95), 2),
                "p99_ms": round(percentile(latencies, 99), 2),
                "mean_ms": round(sum(latencies) / len(latencies), 2),
                "min_ms": round(min(latencies), 2),
                "max_ms": round(max(latencies), 2),
            }
        else:
            rtt_summary[alias] = {
                "sample_count": 0,
                "error": "No valid samples obtained",
            }

    # Calculate Head Differences across endpoints per round
    head_deltas: List[int] = []
    for rh in head_by_round:
        if len(rh) >= 2:
            max_head = max(rh.values())
            min_head = min(rh.values())
            head_deltas.append(max_head - min_head)

    head_delta_summary = {
        "rounds_analyzed": len(head_by_round),
        "p50_head_spread_blocks": percentile(head_deltas, 50) if head_deltas else 0,
        "p95_head_spread_blocks": percentile(head_deltas, 95) if head_deltas else 0,
        "max_head_spread_blocks": max(head_deltas) if head_deltas else 0,
        "mean_head_spread_blocks": round(sum(head_deltas) / len(head_deltas), 2) if head_deltas else 0,
    }

    # Fetch >= 1000 consecutive block headers to measure block intervals
    print("[*] Fetching 1,000 consecutive block headers to calculate block interval distribution...")
    sample_endpoint = ENDPOINTS[0]["alias"]
    sample_url = ENDPOINTS[0]["http_url"]

    # Get latest block
    res_head = client.call(sample_endpoint, sample_url, "eth_blockNumber", [])
    current_head = int(res_head["result"], 16)

    # We will fetch 1,000 blocks: [current_head - 1050, current_head - 50]
    start_block = current_head - 1050
    total_blocks_to_fetch = 1001

    batch_size = 50
    timestamps: List[int] = []
    block_numbers: List[int] = []

    for chunk_start in range(start_block, start_block + total_blocks_to_fetch, batch_size):
        chunk_end = min(chunk_start + batch_size, start_block + total_blocks_to_fetch)
        batch_items = [
            {
                "jsonrpc": "2.0",
                "id": i,
                "method": "eth_getBlockByNumber",
                "params": [hex(b), False],
            }
            for i, b in enumerate(range(chunk_start, chunk_end))
        ]
        b_res = client.call_batch(sample_endpoint, sample_url, batch_items)
        if b_res["ok"] and isinstance(b_res.get("result"), list):
            for item in b_res["result"]:
                blk = item.get("result")
                if blk and blk.get("timestamp"):
                    ts = int(blk["timestamp"], 16)
                    bn = int(blk["number"], 16)
                    timestamps.append(ts)
                    block_numbers.append(bn)
        else:
            print(f"    [!] Batch fetch failed for chunk {chunk_start}..{chunk_end}")

    # Compute intervals
    intervals_sec: List[float] = []
    for i in range(1, len(timestamps)):
        dt = timestamps[i] - timestamps[i - 1]
        intervals_sec.append(float(dt))

    interval_summary = {
        "blocks_analyzed": len(timestamps),
        "block_range": {
            "start_block": min(block_numbers) if block_numbers else None,
            "end_block": max(block_numbers) if block_numbers else None,
        },
        "timestamp_unit": "seconds (BSC block headers record unix epoch timestamp in seconds)",
        "p50_interval_sec": percentile(intervals_sec, 50) if intervals_sec else None,
        "p95_interval_sec": percentile(intervals_sec, 95) if intervals_sec else None,
        "p99_interval_sec": percentile(intervals_sec, 99) if intervals_sec else None,
        "mean_interval_sec": round(sum(intervals_sec) / len(intervals_sec), 3) if intervals_sec else None,
        "min_interval_sec": min(intervals_sec) if intervals_sec else None,
        "max_interval_sec": max(intervals_sec) if intervals_sec else None,
    }

    end_line = client.get_current_audit_line_count()

    report = {
        "schema_version": "bsc-latency/1.0",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "input_manifest": {
            "inputs": [],
            "rpc_audit_log": "reports/RPC_REQUEST_AUDIT.jsonl",
            "rpc_audit_line_range": [start_line, end_line],
            "total_requests_in_run": end_line - start_line + 1 if end_line >= start_line else 0,
        },
        "rtt_distribution_by_endpoint": rtt_summary,
        "cross_endpoint_head_difference": head_delta_summary,
        "block_interval_distribution": interval_summary,
    }

    out_file = REPORTS_DIR / "BSC_LATENCY.json"
    with open(out_file, "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2)

    print(f"\n[+] Latency Probe Complete. Saved to {out_file}")
    return report


if __name__ == "__main__":
    probe_latency()
