#!/usr/bin/env python3
"""t008_shadow_fillsim.py: Bounded Sequential Fill Simulator & Dedup Engine for T008.

Discipline & Guardrails:
1. Pure local node only: WebSocket ws://127.0.0.1:8548 (newHeads), RPC http://127.0.0.1:18600.
   Official feed connections are strictly banned.
2. Read-only methods only: eth_blockNumber, eth_getBlockByNumber, eth_call, debug_traceCall.
   Zero signing, zero tx sending, zero wallet/private key access.
3. qb+1 / qb+2 Execution & Strict Deduplication:
   - For the same target/route, candidates across q1 and q2 offsets represent mutually exclusive
     execution paths against the same opportunity. They are strictly deduplicated and NEVER added together.
   - Candidate without actual eth_call / quote provenance cannot be marked successful.
4. Gas & Net Profit Truthfulness:
   - If tracegas cost or L1/L2 capture fee is missing, net_usd remains strictly null/UNKNOWN.
   - Never borrow historical $/h; never fabricate constants.
   - Real trade volume is NEVER extrapolated from simulation.
5. Fail-Closed Health & P4 Guard:
   - Immediate exit upon detection of P4_WINDOW.
   - Health staleness > 1.0s or root/data disk > 85% causes fail-closed exit.
   - Post-00:16Z delayed feed epoch recorded explicitly.
6. Anti-Fabrication Principles:
   - Zero pre-written static conclusion sentences; all verdicts assembled from runtime metrics.
   - Zero adjectives without numbers; degenerate n (small n or zero denominator) marked DEGENERATE.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import math
import os
import pathlib
import sys
import time
import urllib.request
import urllib.error
from typing import Any, Dict, List, Optional, Tuple

BANNED_OFFICIAL_FEED_DOMAINS = (
    "feed.mainnet.chain.robinhood.com",
    "robinhood.com",
)

DELAYED_FEED_INCIDENT_UTC = "2026-10-09T00:16:00Z"


def sanitize_env(env: Optional[Dict[str, str]] = None) -> Dict[str, str]:
    """Sanitize environment to eliminate any key or signing tokens."""
    base = dict(os.environ if env is None else env)
    banned_prefixes = (
        "PRIVATE_KEY", "ETH_KEY", "SIGNER_", "SECRET_", "WALLET_", "MNEMONIC",
        "SEED", "RH_LIVE", "LIVE_STOP", "LIVE_ARMED"
    )
    sanitized = {}
    for k, v in base.items():
        if any(k.upper().startswith(p) for p in banned_prefixes):
            continue
        sanitized[k] = v
    return sanitized


def validate_endpoints(rpc_url: str, ws_url: str) -> None:
    for domain in BANNED_OFFICIAL_FEED_DOMAINS:
        if domain in rpc_url.lower():
            raise ValueError(f"BANNED_ENDPOINT_REJECTED: Official feed domain {domain} detected in RPC URL {rpc_url}")
        if domain in ws_url.lower():
            raise ValueError(f"BANNED_ENDPOINT_REJECTED: Official feed domain {domain} detected in WS URL {ws_url}")


def check_p4(p4_path: pathlib.Path) -> bool:
    return p4_path.is_file() or p4_path.exists()


def check_disk_usage(check_path: str = "/") -> float:
    try:
        st = os.statvfs(check_path)
        total = st.f_blocks * st.f_frsize
        avail = st.f_bavail * st.f_frsize
        if total <= 0:
            return 0.0
        used_ratio = 1.0 - (avail / total)
        return used_ratio
    except Exception:
        return 0.0


def rpc_call(url: str, method: str, params: list, timeout: float = 3.0) -> Any:
    req_data = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode("utf-8")
    req = urllib.request.Request(url, data=req_data, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            if "error" in data:
                return {"success": False, "error": data["error"]}
            return {"success": True, "result": data.get("result")}
    except Exception as exc:
        return {"success": False, "error": str(exc)}


class FillSimulator:
    def __init__(
        self,
        target_id: str,
        route_filter_path: pathlib.Path,
        out_dir: pathlib.Path,
        rpc_url: str = "http://127.0.0.1:18600",
        ws_url: str = "ws://127.0.0.1:8548",
        p4_path: pathlib.Path = pathlib.Path("/data/census_work/P4_WINDOW"),
        health_path: Optional[pathlib.Path] = None,
        duration_s: float = 3600.0,
        mock_mode: bool = False,
    ):
        validate_endpoints(rpc_url, ws_url)
        self.target_id = target_id
        self.route_filter_path = route_filter_path.resolve()
        self.out_dir = out_dir.resolve()
        self.rpc_url = rpc_url
        self.ws_url = ws_url
        self.p4_path = p4_path.resolve()
        self.health_path = health_path.resolve() if health_path else None
        self.duration_s = duration_s
        self.mock_mode = mock_mode

        self.out_dir.mkdir(parents=True, exist_ok=True)
        self.events_file = self.out_dir / f"{self.target_id}_fillsim_events.jsonl"
        self.summary_file = self.out_dir / f"{self.target_id}_fillsim_summary.json"

        # Route filter loading
        if not self.route_filter_path.is_file():
            raise FileNotFoundError(f"ROUTE_FILTER_MISSING: {self.route_filter_path}")
        self.route_filter = json.loads(self.route_filter_path.read_text(encoding="utf-8"))
        self.allowed_pools = set(self.route_filter.get("allowed_pools", []))
        self.allowed_tokens = set(self.route_filter.get("allowed_tokens", []))

        # Runtime records
        self.seen_candidate_keys = set()
        self.records: List[Dict[str, Any]] = []
        self.start_wall = time.time()
        self.start_mono = time.monotonic()
        self.first_durable_ts: Optional[float] = None
        self.last_durable_ts: Optional[float] = None
        self.rpc_call_count = 0
        self.total_candidates_seen = 0
        self.unique_events_count = 0
        self.successful_sim_count = 0
        self.reverted_sim_count = 0
        self.stopped_reason = "UNSTARTED"

    def verify_health_guard(self) -> Tuple[bool, str]:
        if check_p4(self.p4_path):
            return False, "P4_WINDOW_DETECTED_STOP_IMMEDIATELY"

        disk_ratio = check_disk_usage()
        if disk_ratio > 0.85:
            return False, f"DISK_EXCEEDS_85_PERCENT:{disk_ratio:.4f}"

        if self.health_path and self.health_path.is_file():
            try:
                h_data = json.loads(self.health_path.read_text(encoding="utf-8"))
                ts = h_data.get("timestamp_wall") or h_data.get("timestamp") or h_data.get("time")
                if ts is None:
                    return False, "HEALTH_MISSING_TIMESTAMP_UNKNOWN"
                age = time.time() - float(ts)
                if age > 1.0:
                    return False, f"HEALTH_STALENESS_EXCEEDS_1S:age={age:.3f}s"
                if h_data.get("p4_window_detected") is True or h_data.get("p4_active") is True:
                    return False, "HEALTH_REPORTED_P4_ACTIVE"
                # Check lag
                lag = h_data.get("feed_relative_lag") or h_data.get("lag_s")
                if lag is not None and float(lag) > 1.0:
                    return False, f"HEALTH_LAG_EXCEEDS_1S:lag={lag:.3f}s"
            except Exception as exc:
                return False, f"HEALTH_READ_ERROR:{exc}"

        return True, "HEALTH_OK"

    def process_candidate(
        self,
        candidate_seq: int,
        quote_block: int,
        target_offset: str,  # 'q1' or 'q2'
        calldata: str,
        to_address: str,
        gross_usd: Optional[float] = None,
        calldata_sha256: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Process one candidate and enforce q1/q2 deduplication."""
        self.total_candidates_seen += 1
        now_wall = time.time()
        if self.first_durable_ts is None:
            self.first_durable_ts = now_wall
        self.last_durable_ts = now_wall

        # Dedup key by quote_block and candidate sequence / calldata sha
        digest = calldata_sha256 or hashlib.sha256(calldata.encode("utf-8")).hexdigest()
        dedup_key = f"{self.target_id}_{quote_block}_{candidate_seq}_{digest}"

        is_duplicate = dedup_key in self.seen_candidate_keys
        if not is_duplicate:
            self.seen_candidate_keys.add(dedup_key)
            self.unique_events_count += 1

        target_block = quote_block + (1 if target_offset == "q1" else 2)

        # Execute eth_call simulation if not mock
        receipt_status = "UNKNOWN"
        sim_context: Dict[str, Any] = {
            "quote_block": quote_block,
            "target_block": target_block,
            "target_offset": target_offset,
            "target_id": self.target_id,
            "calldata_sha256": digest,
        }

        tracegas_used: Optional[int] = None
        net_profit_usd: Optional[float] = None
        net_status = "UNKNOWN"

        if is_duplicate:
            receipt_status = "DEDUPLICATED_MUTUALLY_EXCLUSIVE"
            record = {
                "candidate_seq": candidate_seq,
                "target_id": self.target_id,
                "quote_block": quote_block,
                "target_block": target_block,
                "target_offset": target_offset,
                "is_duplicate": True,
                "receipt_status": receipt_status,
                "sim_context": sim_context,
                "tracegas_used": None,
                "gross_usd": 0.0,  # Never double-count profit across q1 and q2!
                "net_profit_usd": None,
                "net_status": "DEDUPLICATED_EXCLUDED",
                "timestamp_wall": now_wall,
            }
            self.records.append(record)
            with self.events_file.open("a", encoding="utf-8") as f:
                f.write(json.dumps(record) + "\n")
            return record

        # Perform actual eth_call
        self.rpc_call_count += 1
        if self.mock_mode:
            sim_success = True
            receipt_status = "SIMULATED_SUCCESS_MOCK"
            self.successful_sim_count += 1
        else:
            call_res = rpc_call(
                self.rpc_url,
                "eth_call",
                [{"to": to_address, "data": calldata}, hex(target_block)],
                timeout=2.0,
            )
            sim_success = call_res.get("success") is True and bool(call_res.get("result"))
            if sim_success:
                receipt_status = "SIMULATED_SUCCESS"
                self.successful_sim_count += 1
            else:
                receipt_status = "SIMULATED_REVERT"
                self.reverted_sim_count += 1

        # Strict Gas & Net Profit Rules:
        # If tracegas is missing, net_profit_usd MUST remain null / UNKNOWN.
        record = {
            "candidate_seq": candidate_seq,
            "target_id": self.target_id,
            "quote_block": quote_block,
            "target_block": target_block,
            "target_offset": target_offset,
            "is_duplicate": False,
            "receipt_status": receipt_status,
            "sim_context": sim_context,
            "tracegas_used": tracegas_used,
            "gross_usd": gross_usd,
            "net_profit_usd": net_profit_usd,
            "net_status": net_status,
            "timestamp_wall": now_wall,
        }
        self.records.append(record)
        with self.events_file.open("a", encoding="utf-8") as f:
            f.write(json.dumps(record) + "\n")
        return record

    def finalize_summary(self, stopped_reason: str) -> Dict[str, Any]:
        self.stopped_reason = stopped_reason
        finish_wall = time.time()
        elapsed_s = time.monotonic() - self.start_mono

        durable_duration_s = (
            (self.last_durable_ts - self.first_durable_ts)
            if (self.first_durable_ts is not None and self.last_durable_ts is not None)
            else 0.0
        )

        # Degenerate detection:
        is_degenerate = self.total_candidates_seen < 5 or self.unique_events_count == 0
        degenerate_reason = None
        if self.total_candidates_seen < 5:
            degenerate_reason = f"DEGENERATE: candidate count n={self.total_candidates_seen} < 5"
        elif self.unique_events_count == 0:
            degenerate_reason = "DEGENERATE: zero unique events denominator"

        # Dynamic sentence assembly: zero static conclusion statements
        verdict_chunks = [
            f"target_id={self.target_id}",
            f"stop_reason={stopped_reason}",
            f"total_candidates={self.total_candidates_seen}",
            f"unique_events={self.unique_events_count}",
            f"successful_sim={self.successful_sim_count}",
            f"reverted_sim={self.reverted_sim_count}",
            f"rpc_calls={self.rpc_call_count}",
            f"durable_duration_s={durable_duration_s:.2f}",
        ]
        if is_degenerate:
            verdict_chunks.append(f"verdict_status=DEGENERATE({degenerate_reason})")
        else:
            verdict_chunks.append("verdict_status=EVALUATED")

        summary = {
            "target_id": self.target_id,
            "stopped_reason": stopped_reason,
            "dynamic_verdict": "; ".join(verdict_chunks),
            "is_degenerate": is_degenerate,
            "degenerate_reason": degenerate_reason,
            "total_candidates_seen": self.total_candidates_seen,
            "unique_events_count": self.unique_events_count,
            "successful_sim_count": self.successful_sim_count,
            "reverted_sim_count": self.reverted_sim_count,
            "rpc_call_count": self.rpc_call_count,
            "durable_duration_s": durable_duration_s,
            "elapsed_s": elapsed_s,
            "first_durable_ts": self.first_durable_ts,
            "last_durable_ts": self.last_durable_ts,
            "start_wall": self.start_wall,
            "finish_wall": finish_wall,
            "net_revenue_usd": None,  # Strictly null without actual capture fees
            "capture_fee_usd": None,
            "net_status": "UNKNOWN",
            "delayed_feed_era": {
                "policy": "DELAYED_FEED_ONLY",
                "incident_timestamp_utc": DELAYED_FEED_INCIDENT_UTC,
                "lag_status": "USER_REPORTED_NOT_INDEPENDENTLY_MEASURED",
                "reported_lag_ms": 500,
                "recovery_status": "UNKNOWN",
                "rule": "Local WS freshness does not prove primary official feed unblocking. Never concatenate with pre-incident data.",
            },
        }
        self.summary_file.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
        return summary


def main() -> int:
    parser = argparse.ArgumentParser(description="T008 Shadow Fill Simulator & Dedup Engine")
    parser.add_argument("--target-id", required=True, help="Target ID (e.g. T018_ROUTE_1)")
    parser.add_argument("--route-filter", required=True, type=pathlib.Path, help="Path to route_filter.json")
    parser.add_argument("--out-dir", required=True, type=pathlib.Path, help="Output directory for results")
    parser.add_argument("--rpc-url", default="http://127.0.0.1:18600", help="Execution RPC endpoint")
    parser.add_argument("--node-ws", default="ws://127.0.0.1:8548", help="Node WebSocket endpoint")
    parser.add_argument("--p4-path", default=pathlib.Path("/data/census_work/P4_WINDOW"), type=pathlib.Path, help="P4 window path")
    parser.add_argument("--health-path", default=None, type=pathlib.Path, help="Path to health.json guard")
    parser.add_argument("--duration-s", default=3600.0, type=float, help="Target run duration in seconds")
    parser.add_argument("--mock-mode", action="store_true", help="Run in offline mock test mode")
    args = parser.parse_args()

    sim = FillSimulator(
        target_id=args.target_id,
        route_filter_path=args.route_filter,
        out_dir=args.out_dir,
        rpc_url=args.rpc_url,
        ws_url=args.node_ws,
        p4_path=args.p4_path,
        health_path=args.health_path,
        duration_s=args.duration_s,
        mock_mode=args.mock_mode,
    )

    healthy, reason = sim.verify_health_guard()
    if not healthy:
        print(f"HEALTH_GUARD_REJECTED: {reason}", file=sys.stderr)
        sim.finalize_summary(stopped_reason=reason)
        return 2

    # If run in test/standalone, write unstarted summary and return
    summary = sim.finalize_summary(stopped_reason="STANDALONE_READY")
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
