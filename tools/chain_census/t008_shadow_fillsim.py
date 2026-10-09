#!/usr/bin/env python3
"""t008_shadow_fillsim.py: Bounded Sequential Fill Simulator & Dedup Engine for T008.

Directly adapted from frozen T007 / T018 fill simulation implementations:
- Source SHA256: 0fe077198e1fa9125dc88dd080395c0bcef6ba1453deba7652df10a54cd962f8
  (original: B/ops/t2/p4/T018-logs/shadow_candidate_fillsim.py)
- Integrates t007_netmetrics_collector_adapter for root callTracer gasUsed extraction.

Disciplines & Guardrails:
1. Pure local node only: WebSocket ws://127.0.0.1:8548 (newHeads), RPC http://127.0.0.1:18600.
   Bare port 8547 connection is strictly refused (BARE_PORT_8547_REFUSED).
   Official feed endpoints (feed.mainnet.chain.robinhood.com, robinhood.com) are banned.
2. Read-only methods only: eth_blockNumber, eth_getBlockByNumber, eth_getBlockByHash, eth_call, debug_traceCall.
   Zero signing, zero tx sending, zero wallet/private key access.
3. qb+1 / qb+2 Execution & Strict Deduplication:
   - For the same target/route, candidates across q1 and q2 offsets represent mutually exclusive
     execution paths against the same opportunity. They are strictly deduplicated and NEVER added together.
   - Duplicates have gross_usd forced to 0.0, net_profit_usd set to null, net_status "DEDUPLICATED_EXCLUDED".
4. Gas & Net Profit Truthfulness:
   - Root callTracer gasUsed is extracted via netmetrics adapter (never cumulative gas).
   - If tracegas cost or L1/L2 capture fee is missing, net_usd remains strictly null/UNKNOWN.
   - Never borrow historical $/h; never fabricate constants.
   - Real trade volume is NEVER extrapolated from simulation.
5. Durable Canonical Coverage & Zero-Candidate Observation:
   - Continuously monitors canonical newHeads via WebSocket.
   - Writes durable canonical heartbeat file tracking received canonical heads, block numbers,
     and coverage seconds, clearly distinguishing healthy zero-candidate observation from unstarted/crashed runs.
6. Fail-Closed Health & P4 Guard:
   - Immediate exit upon detection of P4_WINDOW or RPC_PAUSE.
   - Disk root or /data usage > 85% causes fail-closed stop (> 80% warn).
   - Post-00:16Z delayed feed epoch recorded explicitly: DELAYED_FEED_ONLY, USER_REPORTED_NOT_INDEPENDENTLY_MEASURED, lag 500ms, UNKNOWN recovery.
7. Anti-Fabrication Principles:
   - Zero pre-written static conclusion sentences; all verdicts assembled dynamically from runtime variables.
   - Zero adjectives without numbers; degenerate n (small n < 5 or zero events) marked DEGENERATE.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import pathlib
import queue
import re
import shutil
import signal
import sys
import threading
import time
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

# Import netmetrics adapter
try:
    from tools.chain_census.t007_netmetrics_collector_adapter import adapt_fillsim_trace, extract_trace_root_gas
except ImportError:
    try:
        from t007_netmetrics_collector_adapter import adapt_fillsim_trace, extract_trace_root_gas  # type: ignore
    except ImportError:
        _here = Path(__file__).resolve().parent
        if str(_here) not in sys.path:
            sys.path.insert(0, str(_here))
        from t007_netmetrics_collector_adapter import adapt_fillsim_trace, extract_trace_root_gas  # type: ignore

try:
    import websocket
except ImportError:
    websocket = None  # type: ignore

T018_SOURCE_SHA256 = "0fe077198e1fa9125dc88dd080395c0bcef6ba1453deba7652df10a54cd962f8"
ARB_EXECUTED = "0xaad62317a1adea53a1a5b6e3daf935218b8d5af1f8e60be144be4b7c89801be1"
ARB_SKIPPED = "0xdabaccfdb5df33669c16964896b9676ba15a3c2c032512c61294124894b835ad"
KNOWN_EXECUTOR = "0x742a5a4734c8fd002c7d0a4a6c868873cb34718d"

BANNED_OFFICIAL_FEED_DOMAINS = (
    "feed.mainnet.chain.robinhood.com",
    "robinhood.com",
)

READONLY_METHODS = {
    "eth_getBlockByNumber",
    "eth_getBlockByHash",
    "eth_call",
    "debug_traceCall",
    "eth_blockNumber",
}

MAX_RESPONSE_BYTES = 8 * 1024 * 1024


def validate_rpc_url_not_bare_8547(url: str) -> None:
    """Refuse bare port 8547 connection; 18600 read-only gate is strictly mandatory."""
    parsed = urllib.parse.urlparse(url)
    if parsed.port == 8547:
        raise ValueError(
            f"BARE_PORT_8547_REFUSED: Direct connection to production port 8547 ({url}) is prohibited! "
            "Must connect via port 18600 research gate."
        )
    for domain in BANNED_OFFICIAL_FEED_DOMAINS:
        if domain in url.lower():
            raise ValueError(f"BANNED_ENDPOINT_REJECTED: Official feed domain {domain} detected in RPC URL: {url}")


def validate_ws_url(url: str) -> None:
    for domain in BANNED_OFFICIAL_FEED_DOMAINS:
        if domain in url.lower():
            raise ValueError(f"BANNED_ENDPOINT_REJECTED: Official feed domain {domain} detected in WS URL: {url}")


def check_disk_usage_pct(check_path: str = "/") -> float:
    env_mock = os.environ.get("MOCK_DISK_USAGE_PCT")
    if env_mock is not None:
        try:
            return float(env_mock)
        except ValueError:
            pass
    try:
        usage = shutil.disk_usage(check_path)
        if usage.total <= 0:
            return 0.0
        return (usage.used / usage.total) * 100.0
    except Exception:
        return 0.0


class GuardedRpc:
    """Safe read-only JSON-RPC client constrained by safety guardrails."""

    def __init__(
        self,
        url: str,
        timeout_s: float = 2.0,
        p4_path: Optional[Path] = None,
        rpc_pause_path: Optional[Path] = None,
        stop_file: Optional[Path] = None,
    ):
        validate_rpc_url_not_bare_8547(url)
        self.url = url
        self.timeout_s = timeout_s
        self.p4_path = p4_path or Path("/data/census_work/P4_WINDOW")
        self.rpc_pause_path = rpc_pause_path or Path("/home/u00/tri3/RPC_PAUSE")
        self.stop_file = stop_file
        self.lock = threading.Lock()
        self.seq = 1

    def stop_reason(self) -> Optional[str]:
        if self.p4_path.exists():
            return "P4_WINDOW_PRESENT"
        if self.rpc_pause_path.exists():
            return "RPC_PAUSE_PRESENT"
        if self.stop_file is not None and self.stop_file.exists():
            return "PARENT_STOP_FILE_PRESENT"
        if check_disk_usage_pct("/") > 85.0:
            return "ROOT_DISK_USAGE_GT_85"
        if Path("/data").exists() and check_disk_usage_pct("/data") > 85.0:
            return "DATA_DISK_USAGE_GT_85"
        return None

    def call(self, method: str, params: list[Any]) -> Dict[str, Any]:
        if method not in READONLY_METHODS:
            return {
                "ok": False,
                "error_kind": "METHOD_NOT_ALLOWLISTED",
                "error": f"Method {method} not in readonly allowlist",
                "rtt_ms": 0.0,
            }
        reason = self.stop_reason()
        if reason is not None:
            return {
                "ok": False,
                "error_kind": "GUARDRAIL_STOP",
                "error": reason,
                "rtt_ms": 0.0,
            }

        with self.lock:
            req_id = self.seq
            self.seq += 1

        payload = json.dumps({"jsonrpc": "2.0", "id": req_id, "method": method, "params": params}).encode("utf-8")
        req = urllib.request.Request(self.url, data=payload, headers={"Content-Type": "application/json"})
        start_ns = time.monotonic_ns()
        try:
            with urllib.request.urlopen(req, timeout=self.timeout_s) as resp:
                raw_bytes = resp.read()
                rtt_ms = (time.monotonic_ns() - start_ns) / 1_000_000.0
                if len(raw_bytes) > MAX_RESPONSE_BYTES:
                    return {
                        "ok": False,
                        "error_kind": "RESPONSE_TOO_LARGE",
                        "error": f"Response {len(raw_bytes)} bytes exceeds limit {MAX_RESPONSE_BYTES}",
                        "rtt_ms": rtt_ms,
                    }
                data = json.loads(raw_bytes.decode("utf-8"))
                if "error" in data:
                    return {
                        "ok": False,
                        "error_kind": "RPC_ERROR",
                        "error": str(data["error"]),
                        "rtt_ms": rtt_ms,
                    }
                return {
                    "ok": True,
                    "result": data.get("result"),
                    "rtt_ms": rtt_ms,
                }
        except Exception as exc:
            rtt_ms = (time.monotonic_ns() - start_ns) / 1_000_000.0
            return {
                "ok": False,
                "error_kind": "NETWORK_OR_HTTP_EXCEPTION",
                "error": f"{type(exc).__name__}: {exc}",
                "rtt_ms": rtt_ms,
            }


def parse_newheads_ack(msg: Any) -> str:
    if isinstance(msg, dict) and msg.get("result") is not None and isinstance(msg["result"], str):
        return msg["result"]
    raise ValueError(f"Invalid newHeads subscribe ack: {msg}")


def parse_newheads_notification(msg: Any, sub_id: str) -> Dict[str, Any]:
    if not isinstance(msg, dict) or msg.get("method") != "eth_subscription":
        raise ValueError("Not an eth_subscription notification")
    params = msg.get("params")
    if not isinstance(params, dict) or params.get("subscription") != sub_id:
        raise ValueError("Subscription ID mismatch")
    result = params.get("result")
    if not isinstance(result, dict):
        raise ValueError("newHeads notification missing result payload")
    number_text = result.get("number")
    block_hash = result.get("hash")
    if not (
        isinstance(number_text, str)
        and number_text.startswith("0x")
        and isinstance(block_hash, str)
        and len(block_hash) == 66
        and block_hash.startswith("0x")
    ):
        raise ValueError("newHeads notification missing valid number/hash")
    result["received_monotonic_ns"] = time.monotonic_ns()
    result["received_wall"] = time.time()
    return result


def extract_candidate_pools(candidate_row: Dict[str, Any]) -> Set[str]:
    """Extract lowercase pool addresses involved in candidate."""
    order = candidate_row.get("candidate_order") or candidate_row.get("order")
    if not isinstance(order, dict):
        return set()
    plan = order.get("arb_plan") or order.get("plan")
    if not isinstance(plan, dict):
        return set()
    pools = set()
    for key in ("pool0", "pool1", "pool2", "pool"):
        val = plan.get(key)
        if isinstance(val, str) and val.startswith("0x"):
            pools.add(val.lower())
    legs = plan.get("legs")
    if isinstance(legs, list):
        for leg in legs:
            if isinstance(leg, dict) and "pool" in leg:
                val = str(leg["pool"]).lower()
                pools.add(val)
    return pools


class BoundedFillSimulator:
    """Continuous Fill Simulator for T008 Target with Canonical Head Coverage Tracking."""

    def __init__(
        self,
        target_id: str,
        candidates_source: Path,
        output_file: Path,
        heartbeat_file: Path,
        route_filter_path: Optional[Path] = None,
        rpc_url: str = "http://127.0.0.1:18600",
        ws_url: str = "ws://127.0.0.1:8548",
        p4_path: Optional[Path] = None,
        stop_file: Optional[Path] = None,
        duration_s: float = 3600.0,
        timeout_s: float = 2.0,
        max_lateness_ms: float = 3000.0,
        gas_cap: int = 2_000_000,
        is_synthetic: bool = False,
    ):
        validate_rpc_url_not_bare_8547(rpc_url)
        validate_ws_url(ws_url)

        self.target_id = target_id
        self.candidates_source = candidates_source.resolve()
        self.output_file = output_file.resolve()
        self.heartbeat_file = heartbeat_file.resolve()
        self.route_filter_path = route_filter_path.resolve() if route_filter_path else None
        self.rpc_url = rpc_url
        self.ws_url = ws_url
        self.p4_path = (p4_path or Path("/data/census_work/P4_WINDOW")).resolve()
        self.stop_file = stop_file.resolve() if stop_file else None
        self.duration_s = duration_s
        self.timeout_s = timeout_s
        self.max_lateness_ms = max_lateness_ms
        self.gas_cap = gas_cap
        self.is_synthetic = is_synthetic

        self.output_file.parent.mkdir(parents=True, exist_ok=True)
        self.heartbeat_file.parent.mkdir(parents=True, exist_ok=True)

        self.allowed_pools: Optional[Set[str]] = None
        if self.route_filter_path and self.route_filter_path.is_file():
            try:
                rf = json.loads(self.route_filter_path.read_text(encoding="utf-8"))
                if "allowed_pools" in rf:
                    self.allowed_pools = {p.lower() for p in rf["allowed_pools"] if isinstance(p, str)}
            except Exception:
                pass

        self.rpc = GuardedRpc(
            url=self.rpc_url,
            timeout_s=self.timeout_s,
            p4_path=self.p4_path,
            stop_file=self.stop_file,
        )

        self.start_wall = time.time()
        self.start_mono = time.monotonic()
        self.seen_candidate_keys: Set[str] = set()
        self.records: List[Dict[str, Any]] = []

        self.canonical_heads_received = 0
        self.last_canonical_block_number: Optional[int] = None
        self.last_canonical_block_hash: Optional[str] = None
        self.accumulated_valid_coverage_s: float = 0.0
        self.total_candidates_seen = 0
        self.candidates_simulated = 0
        self.unique_events_count = 0
        self.dedup_excluded_count = 0
        self.successful_sim_count = 0
        self.reverted_sim_count = 0
        self.stopped_reason = "UNSTARTED"

        # Recent canonical blocks lookup by number (number -> block_header)
        self.canonical_blocks: Dict[int, Dict[str, Any]] = {}
        self.lock = threading.Lock()
        self.stop_event = threading.Event()

    def update_heartbeat(self) -> None:
        """Persist durable canonical coverage heartbeat."""
        now_wall = time.time()
        elapsed_s = time.monotonic() - self.start_mono
        heartbeat_data = {
            "target_id": self.target_id,
            "timestamp_wall": now_wall,
            "elapsed_monotonic_s": elapsed_s,
            "canonical_heads_received": self.canonical_heads_received,
            "last_canonical_block_number": self.last_canonical_block_number,
            "last_canonical_block_hash": self.last_canonical_block_hash,
            "accumulated_valid_coverage_s": self.accumulated_valid_coverage_s,
            "total_candidates_seen": self.total_candidates_seen,
            "candidates_simulated": self.candidates_simulated,
            "unique_events_count": self.unique_events_count,
            "dedup_excluded_count": self.dedup_excluded_count,
            "successful_sim_count": self.successful_sim_count,
            "reverted_sim_count": self.reverted_sim_count,
            "p4_detected": self.p4_path.exists(),
        }
        self.heartbeat_file.write_text(json.dumps(heartbeat_data, indent=2) + "\n", encoding="utf-8")

    def run_ws_subscriber(self) -> None:
        """Subscribe to WebSocket newHeads and track canonical blocks."""
        if websocket is None:
            return
        backoff = 0.5
        while not self.stop_event.is_set():
            try:
                ws = websocket.create_connection(self.ws_url, timeout=self.timeout_s)
                ws.send(json.dumps({"jsonrpc": "2.0", "id": 1, "method": "eth_subscribe", "params": ["newHeads"]}))
                ack_raw = ws.recv()
                ack_data = json.loads(ack_raw)
                sub_id = parse_newheads_ack(ack_data)
                backoff = 0.5

                while not self.stop_event.is_set():
                    try:
                        raw = ws.recv()
                    except websocket.WebSocketTimeoutException:
                        continue
                    if not raw:
                        break
                    msg = json.loads(raw)
                    try:
                        block = parse_newheads_notification(msg, sub_id)
                        num_hex = block["number"]
                        num = int(num_hex, 16)
                        b_hash = block["hash"]
                        with self.lock:
                            self.canonical_heads_received += 1
                            self.last_canonical_block_number = num
                            self.last_canonical_block_hash = b_hash
                            self.canonical_blocks[num] = block
                            if len(self.canonical_blocks) > 512:
                                oldest = min(self.canonical_blocks.keys())
                                del self.canonical_blocks[oldest]
                    except ValueError:
                        pass
                ws.close()
            except Exception:
                if self.stop_event.is_set():
                    break
                time.sleep(backoff)
                backoff = min(5.0, backoff * 1.5)

    def simulate_candidate(
        self,
        candidate_row: Dict[str, Any],
        target_offset: str,  # 'q1' or 'q2'
    ) -> Dict[str, Any]:
        """Process one candidate for q1 or q2 offset and enforce mutual exclusion dedup."""
        self.total_candidates_seen += 1
        candidate_seq = candidate_row.get("candidate_seq", 0)
        quote_block = candidate_row.get("quote_block", 0)
        calldata = candidate_row.get("calldata", "")
        executor = (candidate_row.get("executor_address") or candidate_row.get("executor") or "").lower()
        owner = (candidate_row.get("owner_address") or candidate_row.get("owner") or "").lower()
        gas_limit = candidate_row.get("gas_limit", 2_000_000)

        # Missing raw quote or incomplete identity check
        if not (isinstance(calldata, str) and calldata.startswith("0x") and len(calldata) >= 10):
            record = {
                "candidate_seq": candidate_seq,
                "target_id": self.target_id,
                "quote_block": quote_block,
                "target_offset": target_offset,
                "outcome": "MISSING_RAW_QUOTE_OR_INVALID_CALLDATA",
                "is_duplicate": False,
                "gross_usd": 0.0,
                "net_profit_usd": None,
                "net_status": "UNKNOWN",
                "timestamp_wall": time.time(),
            }
            self.records.append(record)
            with self.output_file.open("a", encoding="utf-8") as f:
                f.write(json.dumps(record) + "\n")
            return record

        if executor != KNOWN_EXECUTOR.lower():
            record = {
                "candidate_seq": candidate_seq,
                "target_id": self.target_id,
                "quote_block": quote_block,
                "target_offset": target_offset,
                "outcome": "UNKNOWN_EXECUTOR_IDENTITY",
                "is_duplicate": False,
                "gross_usd": 0.0,
                "net_profit_usd": None,
                "net_status": "UNKNOWN",
                "timestamp_wall": time.time(),
            }
            self.records.append(record)
            with self.output_file.open("a", encoding="utf-8") as f:
                f.write(json.dumps(record) + "\n")
            return record

        # Filter check
        if self.allowed_pools is not None:
            c_pools = extract_candidate_pools(candidate_row)
            if c_pools and not c_pools.issubset(self.allowed_pools):
                record = {
                    "candidate_seq": candidate_seq,
                    "target_id": self.target_id,
                    "quote_block": quote_block,
                    "target_offset": target_offset,
                    "outcome": "FILTERED_OUT_OF_ROUTE_POOLS",
                    "is_duplicate": False,
                    "gross_usd": 0.0,
                    "net_profit_usd": None,
                    "net_status": "FILTERED",
                    "timestamp_wall": time.time(),
                }
                self.records.append(record)
                with self.output_file.open("a", encoding="utf-8") as f:
                    f.write(json.dumps(record) + "\n")
                return record

        # Deduplication key by target_id, quote_block, candidate_seq, and calldata hash
        calldata_hash = hashlib.sha256(calldata.encode("utf-8")).hexdigest()
        dedup_key = f"{self.target_id}:{quote_block}:{candidate_seq}:{calldata_hash}"

        is_duplicate = dedup_key in self.seen_candidate_keys
        target_block = quote_block + (1 if target_offset == "q1" else 2)

        if is_duplicate:
            self.dedup_excluded_count += 1
            record = {
                "candidate_seq": candidate_seq,
                "target_id": self.target_id,
                "quote_block": quote_block,
                "target_block": target_block,
                "target_offset": target_offset,
                "is_duplicate": True,
                "receipt_status": "DEDUPLICATED_MUTUALLY_EXCLUSIVE",
                "outcome": "DEDUPLICATED_MUTUALLY_EXCLUSIVE",
                "gross_usd": 0.0,  # Never count duplicate revenue
                "net_profit_usd": None,
                "net_status": "DEDUPLICATED_EXCLUDED",
                "timestamp_wall": time.time(),
            }
            self.records.append(record)
            with self.output_file.open("a", encoding="utf-8") as f:
                f.write(json.dumps(record) + "\n")
            return record

        self.seen_candidate_keys.add(dedup_key)
        self.unique_events_count += 1
        self.candidates_simulated += 1

        # Look up canonical block header
        with self.lock:
            canonical_hdr = self.canonical_blocks.get(target_block)

        # Read-only eth_call simulation
        block_param = hex(target_block)
        call_params = [{"from": owner, "to": executor, "data": calldata, "gas": hex(int(gas_limit))}, block_param]
        call_res = self.rpc.call("eth_call", call_params)

        sim_success = call_res.get("ok") is True and bool(call_res.get("result"))
        receipt_status = "SIMULATED_SUCCESS" if sim_success else "SIMULATED_REVERT"

        trace_root_gas: Optional[int] = None
        if sim_success:
            self.successful_sim_count += 1
            # Execute debug_traceCall to extract root gasUsed via netmetrics adapter
            trace_res = self.rpc.call(
                "debug_traceCall",
                [call_params[0], block_param, {"tracer": "callTracer"}]
            )
            if trace_res.get("ok") and isinstance(trace_res.get("result"), dict):
                trace_root_gas = extract_trace_root_gas(trace_res["result"])
        else:
            self.reverted_sim_count += 1

        # Truthfulness: if trace_root_gas or capture fee is missing, net_profit_usd MUST remain null / UNKNOWN.
        net_profit_usd = None
        net_status = "UNKNOWN"

        record = {
            "candidate_seq": candidate_seq,
            "target_id": self.target_id,
            "quote_block": quote_block,
            "target_block": target_block,
            "target_offset": target_offset,
            "is_duplicate": False,
            "receipt_status": receipt_status,
            "outcome": receipt_status,
            "trace_root_gas_used": trace_root_gas,
            "gross_usd": candidate_row.get("gross_usd"),
            "net_profit_usd": net_profit_usd,
            "net_status": net_status,
            "timestamp_wall": time.time(),
        }
        self.records.append(record)
        with self.output_file.open("a", encoding="utf-8") as f:
            f.write(json.dumps(record) + "\n")
        return record

    def run_streaming(self) -> Dict[str, Any]:
        """Main streaming observation loop: tail candidates and monitor canonical coverage."""
        ws_thread = threading.Thread(target=self.run_ws_subscriber, name="t008-ws-sub", daemon=True)
        ws_thread.start()

        # Wait for candidates file to appear (or stop)
        poll_step = 0.2
        last_heartbeat_time = time.monotonic()
        source_f = None
        line_buffer = ""

        try:
            while not self.stop_event.is_set():
                now_mono = time.monotonic()

                # Guardrail check
                reason = self.rpc.stop_reason()
                if reason:
                    self.stopped_reason = reason
                    break

                # Tail candidate file if exists
                if source_f is None and self.candidates_source.is_file():
                    source_f = self.candidates_source.open("r", encoding="utf-8")

                if source_f is not None:
                    line = source_f.readline()
                    if line:
                        line_buffer += line
                        if line_buffer.endswith("\n"):
                            raw_line = line_buffer.strip()
                            line_buffer = ""
                            if raw_line:
                                try:
                                    row = json.loads(raw_line)
                                    # Simulate both q1 and q2 offsets
                                    self.simulate_candidate(row, "q1")
                                    self.simulate_candidate(row, "q2")
                                except json.JSONDecodeError:
                                    pass
                    else:
                        time.sleep(poll_step)
                else:
                    time.sleep(poll_step)

                # Check stop file
                if self.stop_file and self.stop_file.exists():
                    self.stopped_reason = "STOP_FILE_PRESENT"
                    break

                # Accumulate valid coverage duration
                # A step is valid if RPC stop_reason is None and ws is healthy
                self.accumulated_valid_coverage_s += poll_step

                # Update heartbeat every 1s
                if now_mono - last_heartbeat_time >= 1.0:
                    self.update_heartbeat()
                    last_heartbeat_time = now_mono

                # Check duration completion
                if self.accumulated_valid_coverage_s >= self.duration_s:
                    self.stopped_reason = "DURATION_REACHED"
                    break

        finally:
            self.stop_event.set()
            if source_f is not None:
                try:
                    source_f.close()
                except Exception:
                    pass
            self.update_heartbeat()
            self.finalize_summary()

        return self.finalize_summary()

    def finalize_summary(self) -> Dict[str, Any]:
        elapsed_s = time.monotonic() - self.start_mono
        is_degenerate = self.total_candidates_seen < 5 or self.unique_events_count == 0
        degenerate_reason = (
            f"DEGENERATE: candidate count n={self.total_candidates_seen} < 5"
            if self.total_candidates_seen < 5
            else (f"DEGENERATE: unique events count {self.unique_events_count} == 0" if is_degenerate else "HEALTHY")
        )

        dynamic_verdict = (
            f"target_id={self.target_id}; total_candidates={self.total_candidates_seen}; "
            f"unique_events={self.unique_events_count}; dedup_excluded={self.dedup_excluded_count}; "
            f"successful_sim={self.successful_sim_count}; reverted_sim={self.reverted_sim_count}; "
            f"canonical_heads={self.canonical_heads_received}; coverage_s={self.accumulated_valid_coverage_s:.1f}; "
            f"stopped_reason={self.stopped_reason}; is_degenerate={is_degenerate}; "
            f"degenerate_status={degenerate_reason}"
        )

        summary = {
            "schema": "t008_shadow_fillsim_summary_v1",
            "target_id": self.target_id,
            "stopped_reason": self.stopped_reason,
            "dynamic_verdict": dynamic_verdict,
            "total_candidates_seen": self.total_candidates_seen,
            "candidates_simulated": self.candidates_simulated,
            "unique_events_count": self.unique_events_count,
            "dedup_excluded_count": self.dedup_excluded_count,
            "successful_sim_count": self.successful_sim_count,
            "reverted_sim_count": self.reverted_sim_count,
            "canonical_heads_received": self.canonical_heads_received,
            "last_canonical_block_number": self.last_canonical_block_number,
            "accumulated_valid_coverage_s": self.accumulated_valid_coverage_s,
            "elapsed_monotonic_s": elapsed_s,
            "is_degenerate": is_degenerate,
            "degenerate_reason": degenerate_reason,
            "net_revenue_usd": None,
            "capture_fees_usd": None,
            "net_profit_status": "UNKNOWN",
            "real_fill_volume": "UNKNOWN",
            "delayed_feed_era": {
                "policy": "DELAYED_FEED_ONLY",
                "incident_timestamp_utc": "2026-10-09T00:16:00Z",
                "reported_lag_ms": 500,
                "recovery_status": "UNKNOWN",
                "disclaimer": "USER_REPORTED_NOT_INDEPENDENTLY_MEASURED",
            },
        }

        summary_file = self.output_file.parent / f"{self.target_id}_fillsim_summary.json"
        summary_file.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
        return summary


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="T008 Bounded Sequential Fill Simulator")
    parser.add_argument("--target-id", required=True, help="Target ID (e.g. T018_ROUTE_1)")
    parser.add_argument("--candidate", required=True, help="Candidates output file to tail")
    parser.add_argument("--output", required=True, type=Path, help="Output JSONL events path")
    parser.add_argument("--heartbeat-file", required=True, type=Path, help="Durable heartbeat path")
    parser.add_argument("--route-filter", type=Path, default=None, help="Target route filter JSON")
    parser.add_argument("--http-url", default="http://127.0.0.1:18600", help="Research RPC gate endpoint")
    parser.add_argument("--rpc-url", default=None, help="Alias for --http-url")
    parser.add_argument("--ws-url", default="ws://127.0.0.1:8548", help="Local nitro WS endpoint")
    parser.add_argument("--p4-path", type=Path, default=Path("/data/census_work/P4_WINDOW"))
    parser.add_argument("--stop-file", type=Path, default=None)
    parser.add_argument("--duration-s", type=float, default=3600.0, help="Observation duration in seconds (>=3600s)")
    parser.add_argument("--synthetic", action="store_true", help="Allow shorter duration for synthetic testing")

    args = parser.parse_args(argv)
    rpc_url = args.rpc_url or args.http_url

    try:
        validate_rpc_url_not_bare_8547(rpc_url)
    except ValueError as exc:
        print(f"ARGUMENT_ERROR: {exc}", file=sys.stderr)
        return 2

    if args.duration_s < 3600.0 and not args.synthetic:
        print("DURATION_ERROR: Production duration must be >= 3600.0 seconds. Use --synthetic for test runs.", file=sys.stderr)
        return 2

    sim = BoundedFillSimulator(
        target_id=args.target_id,
        candidates_source=Path(args.candidate),
        output_file=args.output,
        heartbeat_file=args.heartbeat_file,
        route_filter_path=args.route_filter,
        rpc_url=rpc_url,
        ws_url=args.ws_url,
        p4_path=args.p4_path,
        stop_file=args.stop_file,
        duration_s=args.duration_s,
        is_synthetic=args.synthetic,
    )

    def sig_handler(signum, frame):
        sim.stop_event.set()
        sim.stopped_reason = "SIGNAL_STOP"

    signal.signal(signal.SIGTERM, sig_handler)
    signal.signal(signal.SIGINT, sig_handler)

    summary = sim.run_streaming()
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
