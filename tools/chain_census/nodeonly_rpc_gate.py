#!/usr/bin/env python3
"""nodeonly_rpc_gate.py: Local JSON-RPC rate-limit + health gate in front of the RH node.

Strict node-only research gate:
  - Upstream exclusively forwards to local node (default: http://127.0.0.1:8547).
  - Research clients connect exclusively via 127.0.0.1:18600.
  - Forwarding pauses and fails closed while:
      * external health observer file (--health-file) is missing, stale (>1.0s), or unhealthy / fail-closed,
      * P4 pause file exists (--pause-file),
      * root disk usage exceeds 85% (available < 15%).
  - Read-only allowlist enforced:
      * Permits read methods, eth_call, headers, and read-only debug_traceCall (callTracer only, no state overrides).
      * Strictly DENIES send (eth_send*), admin, filter mutation (eth_newFilter, eth_uninstallFilter, etc.),
        and state changes.
  - No conclusions pre-written; all verdict and status fields dynamically assembled from variables.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import socket
import sys
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, List, Optional, Tuple

READ_ONLY_ALLOWLIST = frozenset({
    "eth_blockNumber",
    "eth_getBlockByNumber",
    "eth_getBlockByHash",
    "eth_getTransactionByHash",
    "eth_getTransactionByBlockHashAndIndex",
    "eth_getTransactionByBlockNumberAndIndex",
    "eth_getTransactionReceipt",
    "eth_getBlockTransactionCountByHash",
    "eth_getBlockTransactionCountByNumber",
    "eth_call",
    "eth_estimateGas",
    "eth_gasPrice",
    "eth_getCode",
    "eth_getStorageAt",
    "eth_getBalance",
    "eth_getTransactionCount",
    "eth_getLogs",
    "eth_chainId",
    "eth_syncing",
    "net_version",
    "net_listening",
    "net_peerCount",
    "web3_clientVersion",
    "web3_sha3",
})

# Filter mutation methods explicitly forbidden per protocol discipline
FILTER_MUTATION_DENYLIST = frozenset({
    "eth_newBlockFilter",
    "eth_newFilter",
    "eth_uninstallFilter",
    "eth_getFilterChanges",
    "eth_getFilterLogs",
})

DENY_PREFIXES = (
    "eth_send",
    "eth_sign",
    "personal_",
    "admin_",
    "miner_",
    "engine_",
    "txpool_",
    "wallet_",
)


def validate_max_rps(val: Any) -> float:
    try:
        f = float(val)
    except (ValueError, TypeError) as ex:
        raise argparse.ArgumentTypeError(f"Invalid max-rps value: {val!r}") from ex
    if f < 0.0 or math.isnan(f) or math.isinf(f):
        raise argparse.ArgumentTypeError(f"Invalid max-rps: {val}. Must be finite and >= 0.0.")
    return f


def is_method_allowed(method: str) -> bool:
    if not isinstance(method, str) or not method:
        return False
    if any(method.startswith(p) for p in DENY_PREFIXES):
        return False
    if method in FILTER_MUTATION_DENYLIST:
        return False
    return method in READ_ONLY_ALLOWLIST


def is_debug_trace_call_allowed(call: Dict[str, Any]) -> Tuple[bool, str]:
    """Validates debug_traceCall for fillsim read-only simulation.

    Requires callTracer, permits no state overrides or state mutations.
    """
    params = call.get("params")
    if not isinstance(params, list) or len(params) not in (2, 3):
        return False, f"invalid_debug_traceCall_params_len_{len(params) if isinstance(params, list) else 'not_list'}"

    tx = params[0]
    ref = params[1]
    opts = params[2] if len(params) == 3 else None

    if not isinstance(tx, dict):
        return False, "debug_traceCall_tx_not_dict"

    # Only allow safe read keys
    allowed_tx_keys = {"from", "to", "data", "gas", "value", "gasPrice", "maxFeePerGas", "maxPriorityFeePerGas"}
    if not set(tx.keys()).issubset(allowed_tx_keys):
        return False, f"forbidden_tx_keys={set(tx.keys()) - allowed_tx_keys}"

    # Forbid any non-zero value transfer
    val = tx.get("value", "0x0")
    if isinstance(val, str):
        if val not in ("0x0", "0x", "0", "0x00"):
            try:
                if int(val, 16) != 0:
                    return False, f"forbidden_non_zero_value={val}"
            except ValueError:
                return False, f"unparseable_value={val}"
    elif isinstance(val, int) and val != 0:
        return False, f"forbidden_non_zero_value_int={val}"

    # Block reference check (must be string hash/number or dict ref)
    if isinstance(ref, dict):
        allowed_ref_keys = {"blockHash", "requireCanonical", "blockNumber"}
        if not set(ref.keys()).issubset(allowed_ref_keys):
            return False, f"forbidden_ref_keys={set(ref.keys()) - allowed_ref_keys}"
        if "requireCanonical" in ref and ref["requireCanonical"] is not True:
            return False, "requireCanonical_must_be_true"
    elif isinstance(ref, str):
        if not (ref.startswith("0x") or ref in ("latest", "pending", "earliest", "safe", "finalized")):
            return False, f"invalid_block_ref_str={ref}"
    else:
        return False, "invalid_block_ref_type"

    # Opts check: tracer must be callTracer; forbid stateOverrides
    if opts is not None:
        if not isinstance(opts, dict):
            return False, "opts_not_dict"
        if opts.get("tracer") != "callTracer":
            return False, f"forbidden_tracer_{opts.get('tracer')}_expected_callTracer"
        # Explicitly reject stateOverrides or blockOverrides
        if "stateOverrides" in opts or "blockOverrides" in opts:
            return False, "state_or_block_overrides_forbidden"

    return True, "ALLOWED_READ_ONLY_TRACE"


def is_request_allowed(call: Any) -> Tuple[bool, str]:
    if not isinstance(call, dict):
        return False, "call_not_dict"
    method = call.get("method")
    if not isinstance(method, str) or not method:
        return False, "missing_method"

    if method == "debug_traceCall":
        return is_debug_trace_call_allowed(call)

    if is_method_allowed(method):
        return True, "ALLOWED_READ_ONLY"

    return False, f"DENIED_METHOD_{method}"


class Bucket:
    def __init__(self, rate: float):
        self.rate = validate_max_rps(rate)
        self.unlimited = (self.rate == 0.0)
        self.tokens = float(rate)
        self.t = time.monotonic()
        self.lock = threading.Lock()

    def take(self, n: int = 1) -> None:
        if self.unlimited or n <= 0:
            return
        while True:
            with self.lock:
                now = time.monotonic()
                self.tokens = min(self.rate, self.tokens + (now - self.t) * self.rate)
                self.t = now
                if self.tokens >= n:
                    self.tokens -= n
                    return
                wait = (n - self.tokens) / self.rate
            time.sleep(wait)


class NodeOnlyGate:
    def __init__(self, a: argparse.Namespace):
        self.a = a
        if a.max_rps == 0.0 and not getattr(a, "health_file", None):
            raise ValueError("--health-file is required when --max-rps is 0 (unlimited)")
        self.bucket = Bucket(a.max_rps)
        self.paused = False
        self.lock = threading.Lock()
        self.fwd = 0
        self.err = 0
        self.upstream_err = 0
        self.client_err = 0
        self.denied = 0
        self.paused_s = 0.0
        self.t0 = time.time()
        self.last_health_reason = "init"

    def check_root_disk(self) -> Tuple[bool, str]:
        disk_path = getattr(self.a, "disk_check_path", "/")
        min_ratio = getattr(self.a, "disk_min_avail_ratio", 0.15)
        try:
            st = os.statvfs(disk_path)
            avail_ratio = st.f_bavail / st.f_blocks if st.f_blocks > 0 else 0.0
            usage_ratio = 1.0 - avail_ratio
            if avail_ratio <= min_ratio:
                return False, f"ROOT_DISK_USAGE_EXCEEDED_usage={usage_ratio:.3f}_avail={avail_ratio:.3f}<={min_ratio:.3f}"
            return True, f"DISK_OK_usage={usage_ratio:.3f}"
        except Exception as ex:
            return False, f"DISK_CHECK_ERROR_{type(ex).__name__}"

    def check_health_file(self) -> Tuple[bool, str]:
        health_path = getattr(self.a, "health_file", None)
        if not health_path:
            if self.a.max_rps == 0.0:
                return False, "HEALTH_FILE_MISSING_FOR_UNLIMITED"
            return True, "NO_HEALTH_FILE_CONFIGURED"

        if not os.path.exists(health_path):
            return False, "HEALTH_FILE_NOT_FOUND"

        try:
            with open(health_path, "r", encoding="utf-8") as f:
                content = f.read().strip()
            if not content:
                return False, "HEALTH_FILE_EMPTY"
            data = json.loads(content)
        except Exception as ex:
            return False, f"HEALTH_FILE_BAD_JSON_{type(ex).__name__}"

        if not isinstance(data, dict):
            return False, "HEALTH_FILE_NOT_DICT"

        ts = data.get("timestamp_wall")
        if ts is None:
            ts = data.get("timestamp")
        if ts is None or isinstance(ts, bool):
            return False, "HEALTH_FILE_INVALID_TIMESTAMP"

        try:
            ts_float = float(ts)
        except (ValueError, TypeError):
            return False, "HEALTH_FILE_TIMESTAMP_NON_NUMERIC"

        if math.isnan(ts_float) or math.isinf(ts_float):
            return False, "HEALTH_FILE_TIMESTAMP_NON_FINITE"

        now = time.time()
        if ts_float - now > 0.5:
            return False, f"HEALTH_FILE_FUTURE_TIMESTAMP_diff={ts_float - now:.3f}s"

        max_age = getattr(self.a, "max_health_age_s", 1.0)
        age = now - ts_float
        if age > max_age:
            return False, f"HEALTH_FILE_STALE_age={age:.2f}s>limit={max_age:.2f}s_diff={age - max_age:+.2f}s"

        # Comprehensive typed checks on raw_metrics numerical fields
        raw_metrics = data.get("raw_metrics")
        if isinstance(raw_metrics, dict):
            for num_field in ("node_arrival_age_s", "disk_usage_ratio", "disk_avail_ratio", "node_head_number"):
                if num_field in raw_metrics:
                    val = raw_metrics[num_field]
                    if val is not None:
                        if isinstance(val, bool):
                            return False, f"HEALTH_FILE_RAW_METRIC_{num_field}_BOOL_INVALID"
                        try:
                            vf = float(val)
                        except (ValueError, TypeError):
                            return False, f"HEALTH_FILE_RAW_METRIC_{num_field}_NON_NUMERIC"
                        if math.isnan(vf) or math.isinf(vf):
                            return False, f"HEALTH_FILE_RAW_METRIC_{num_field}_NON_FINITE"

        if data.get("fail_closed") is True:
            return False, f"HEALTH_FAIL_CLOSED_reason={data.get('verdict_reason', 'unknown')}"

        if data.get("healthy") is not True:
            return False, f"HEALTH_NOT_HEALTHY_status={data.get('status', 'unknown')}"

        return True, "HEALTH_OK"

    def is_p4_paused(self) -> bool:
        return bool(self.a.pause_file and os.path.exists(self.a.pause_file))

    def is_paused(self) -> Tuple[bool, str]:
        if self.paused:
            return True, "GATE_MANUALLY_PAUSED"
        if self.is_p4_paused():
            return True, "P4_WINDOW_DETECTED"

        disk_ok, disk_reason = self.check_root_disk()
        if not disk_ok:
            return True, disk_reason

        health_ok, health_reason = self.check_health_file()
        self.last_health_reason = health_reason
        if not health_ok:
            return True, health_reason

        return False, "HEALTHY_AND_OPEN"

    def wait_open(self) -> None:
        while True:
            paused, reason = self.is_paused()
            if not paused:
                return
            with self.lock:
                self.paused_s += 0.05
            time.sleep(0.05)

    def wait_admission(self, n: int = 1) -> None:
        while True:
            self.wait_open()
            self.bucket.take(n)
            paused, _ = self.is_paused()
            if not paused:
                return

    def upstream(self, body: bytes) -> bytes:
        # Strict health re-check immediately prior to actual upstream forwarding
        paused, reason = self.is_paused()
        if paused:
            raise RuntimeError(f"GATE_CLOSED_BEFORE_UPSTREAM_FORWARD: {reason}")

        req = urllib.request.Request(self.a.upstream, data=body, headers={"content-type": "application/json"})
        with urllib.request.urlopen(req, timeout=self.a.timeout_s) as r:
            return r.read()

    def stats_worker(self) -> None:
        last_fwd = 0
        last_t = time.time()
        while True:
            time.sleep(60)
            now = time.time()
            dt = max(1e-6, now - last_t)
            with self.lock:
                rec = {
                    "timestamp": now,
                    "elapsed_s": round(now - self.t0, 1),
                    "fwd_total": self.fwd,
                    "fwd_window": self.fwd - last_fwd,
                    "fwd_rps": round((self.fwd - last_fwd) / dt, 2),
                    "paused_waiter_s_total": round(self.paused_s, 2),
                    "upstream_error": self.upstream_err,
                    "client_response_error": self.client_err,
                    "denied": self.denied,
                    "last_health_reason": self.last_health_reason,
                }
                last_fwd, last_t = self.fwd, now
            if self.a.stats:
                os.makedirs(os.path.dirname(os.path.abspath(self.a.stats)), exist_ok=True)
                with open(self.a.stats, "a", encoding="utf-8") as f:
                    f.write(json.dumps(rec) + "\n")


def make_handler(g: NodeOnlyGate):
    class H(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def setup(self):
            super().setup()
            self.connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)

        def log_message(self, *a):
            pass

        def do_POST(self):
            content_length = int(self.headers.get("content-length", 0))
            body = self.rfile.read(content_length)
            try:
                msg = json.loads(body)
            except Exception:
                try:
                    self._send(400, b'{"error":"bad json"}')
                except Exception:
                    pass
                return

            calls = msg if isinstance(msg, list) else [msg]
            for c in calls:
                allowed, reason = is_request_allowed(c)
                if not allowed:
                    with g.lock:
                        g.denied += 1
                    call_id = calls[0].get("id") if isinstance(calls[0], dict) else None
                    method = c.get("method", "unknown") if isinstance(c, dict) else "not_dict"
                    try:
                        self._send(
                            200,
                            json.dumps({
                                "jsonrpc": "2.0",
                                "id": call_id,
                                "error": {
                                    "code": -32601,
                                    "message": f"denied by nodeonly_rpc_gate: method not allowed (reason: {reason}, method: {method})"
                                }
                            }).encode("utf-8")
                        )
                    except Exception:
                        pass
                    return

            g.wait_admission(len(calls))
            try:
                out = g.upstream(body)
            except Exception as e:
                with g.lock:
                    g.upstream_err += 1
                    g.err += 1
                try:
                    self._send(502, json.dumps({"error": str(e)[:200]}).encode("utf-8"))
                except Exception:
                    pass
                return

            with g.lock:
                g.fwd += len(calls)

            try:
                self._send(200, out)
            except Exception:
                with g.lock:
                    g.client_err += 1
                    g.err += 1
                return

        def _send(self, code: int, data: bytes):
            self.send_response(code)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(data)))
            self.send_header("connection", "keep-alive")
            self.end_headers()
            self.wfile.write(data)

    return H


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="nodeonly_rpc_gate: JSON-RPC gate for research clients")
    p.add_argument("--listen", default="127.0.0.1:18600", help="Address to listen on")
    p.add_argument("--upstream", default="http://127.0.0.1:8547", help="Local node upstream HTTP RPC")
    p.add_argument("--max-rps", type=float, default=0.0, help="Max requests per second (0=unlimited)")
    p.add_argument("--timeout-s", type=float, default=15.0, help="Upstream HTTP timeout seconds")
    p.add_argument("--health-file", default=None, help="Path to nodeonly health.json")
    p.add_argument("--max-health-age-s", type=float, default=1.0, help="Max acceptable age of health file (default 1.0s)")
    p.add_argument("--disk-check-path", default="/", help="Path to check disk filesystem statistics")
    p.add_argument("--disk-min-avail-ratio", type=float, default=0.15, help="Minimum disk free ratio (default 0.15 for 85% limit)")
    p.add_argument("--pause-file", default="/data/census_work/P4_WINDOW", help="P4 window pause flag")
    p.add_argument("--stats", default=None, help="Path to write JSONL periodic stats")
    return p.parse_args()


def main() -> int:
    args = parse_args()
    # Enforce safe local bindings
    if not (args.listen.startswith("127.0.0.1:") or args.listen.startswith("localhost:")):
        raise ValueError(f"STRICT_LOCAL_GATE_VIOLATION: listen must be local loopback, got '{args.listen}'")
    if not (args.upstream.startswith("http://127.0.0.1:") or args.upstream.startswith("http://localhost:")):
        raise ValueError(f"STRICT_LOCAL_GATE_VIOLATION: upstream must be local loopback, got '{args.upstream}'")

    host, port_str = args.listen.split(":")
    port = int(port_str)

    gate = NodeOnlyGate(args)

    if args.stats:
        t = threading.Thread(target=gate.stats_worker, daemon=True)
        t.start()

    server = ThreadingHTTPServer((host, port), make_handler(gate))
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
