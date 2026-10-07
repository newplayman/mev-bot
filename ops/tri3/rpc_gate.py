#!/usr/bin/env python3
"""rpc_gate.py: local JSON-RPC rate-limit + health gate in front of the RH node (tri3 research, U26D).

Every upstream JSON-RPC call (a batch counts len(batch)) takes tokens from a bucket of --max-rps (default 0, unlimited).
Forwarding pauses while:
  * gate's own health probe (eth_getBlockByNumber latest every --probe-s) lag > --max-lag-s on 2 consecutive probes,
  * external health observer file (--health-file) is missing, stale, or reporting unhealthy / fail-closed,
  * or the P4 pause file exists (--pause-file).
Health probes do NOT call upstream when pause-file exists.
Admission recheck occurs immediately after bucket wait before forwarding to close stale admission.
Enforces read-only method allowlist including eth_gasPrice; rejects send/sign/wallet/admin/debug methods.

Accounting and Metrics:
  * paused_s_total: cumulative waiter-seconds (per-waiter 0.1s increments in wait_open).
    When multiple requests wait concurrently, this accumulates concurrency * pause duration,
    and is NOT wall-clock pause duration (wall pause). Aliased as paused_waiter_s_total.
  * upstream_error: count of upstream network / HTTP errors.
  * client_response_error: count of client disconnect / BrokenPipe errors during response writing.
    BrokenPipe during response delivery does NOT retry upstream and does NOT increment upstream_error.
  * errors: backward-compatible metric tracking total errors (upstream_error + client_response_error).

Stats line every 60 s to --stats (JSONL).
"""
import argparse
import json
import math
import os
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, Optional, Tuple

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
    "eth_getFilterLogs",
    "eth_getFilterChanges",
    "eth_newBlockFilter",
    "eth_newFilter",
    "eth_uninstallFilter",
    "eth_chainId",
    "eth_syncing",
    "net_version",
    "net_listening",
    "net_peerCount",
    "web3_clientVersion",
    "web3_sha3",
})

DENY_PREFIXES = (
    "eth_send",
    "eth_sign",
    "personal_",
    "admin_",
    "debug_",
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
    return method in READ_ONLY_ALLOWLIST


class Bucket:
    def __init__(self, rate: float):
        self.rate = validate_max_rps(rate)
        self.unlimited = (self.rate == 0.0)
        self.tokens = float(rate)
        self.t = time.monotonic()
        self.lock = threading.Lock()

    def take(self, n: int = 1) -> None:
        if self.unlimited:
            return
        if n <= 0:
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


class Gate:
    def __init__(self, a: argparse.Namespace):
        self.a = a
        if a.max_rps == 0.0 and not getattr(a, "health_file", None):
            raise ValueError("--health-file is required when --max-rps is 0 (unlimited)")
        self.bucket = Bucket(a.max_rps)
        self.paused = False
        self.bad = 0
        self.lock = threading.Lock()
        self.fwd = 0
        self.err = 0  # compat metric: total errors (upstream + client response)
        self.upstream_err = 0  # upstream failure count
        self.client_err = 0  # client response / disconnect failure count
        self.denied = 0
        self.paused_s = 0.0  # cumulative waiter-seconds (per-waiter 0.1s increments in wait_open)
        self.t0 = time.time()
        self.last_lag: Optional[float] = None
        self.last_health_reason = "init"

    @property
    def upstream_error(self) -> int:
        return self.upstream_err

    @upstream_error.setter
    def upstream_error(self, val: int) -> None:
        self.upstream_err = val

    @property
    def client_response_error(self) -> int:
        return self.client_err

    @client_response_error.setter
    def client_response_error(self, val: int) -> None:
        self.client_err = val

    @property
    def client_error(self) -> int:
        return self.client_err

    @client_error.setter
    def client_error(self, val: int) -> None:
        self.client_err = val

    @property
    def errors(self) -> int:
        return self.err

    @errors.setter
    def errors(self, val: int) -> None:
        self.err = val

    @property
    def paused_waiter_s_total(self) -> float:
        return self.paused_s

    def upstream(self, body: bytes) -> bytes:
        req = urllib.request.Request(self.a.upstream, data=body, headers={"content-type": "application/json"})
        with urllib.request.urlopen(req, timeout=self.a.timeout_s) as r:
            return r.read()

    def check_health_file(self) -> Tuple[bool, str]:
        health_path = getattr(self.a, "health_file", None)
        if not health_path:
            if self.a.max_rps == 0.0:
                return False, "health_file_missing_for_unlimited"
            return True, "no_health_file_configured"
        if not os.path.exists(health_path):
            return False, "health_file_not_found"
        try:
            with open(health_path, "r", encoding="utf-8") as f:
                content = f.read().strip()
            if not content:
                return False, "health_file_empty"
            data = json.loads(content)
        except Exception as ex:
            return False, f"health_file_bad_json_{type(ex).__name__}"

        if not isinstance(data, dict):
            return False, f"health_file_not_dict_type_{type(data).__name__}"

        ts = data.get("timestamp_wall")
        if ts is None:
            ts = data.get("timestamp")
        if ts is None:
            return False, "health_file_missing_timestamp"
        if isinstance(ts, bool):
            return False, "health_file_timestamp_is_boolean"

        try:
            ts_float = float(ts)
        except (ValueError, TypeError):
            return False, f"health_file_timestamp_not_numeric_{type(ts).__name__}"

        if math.isnan(ts_float) or math.isinf(ts_float):
            return False, f"health_file_timestamp_non_finite_{ts_float}"

        now = time.time()
        if ts_float - now > 0.5:
            return False, f"health_file_future_timestamp_ahead={ts_float - now:.3f}s>0.5s"

        max_age = getattr(self.a, "max_health_age_s", 5.0)
        age = now - ts_float
        if age > max_age:
            return False, f"health_file_stale_age={age:.2f}s>limit={max_age:.2f}s"

        if data.get("fail_closed") is True:
            return False, f"health_fail_closed_reason={data.get('verdict_reason', 'unknown')}"
        if data.get("healthy") is not True:
            return False, f"health_status_not_healthy={data.get('status', 'unknown')}"

        return True, "health_ok"

    def is_p4_paused(self) -> bool:
        return bool(self.a.pause_file and os.path.exists(self.a.pause_file))

    def is_paused(self) -> bool:
        if self.paused:
            return True
        if self.is_p4_paused():
            return True
        health_ok, reason = self.check_health_file()
        self.last_health_reason = reason
        if not health_ok:
            return True
        return False

    def wait_open(self) -> None:
        """Waits while gate is paused.
        Increments paused_s by 0.1s per waiter per 0.1s sleep.
        This metric accumulates waiter-seconds across concurrent waiting handlers,
        and is NOT wall-clock pause duration (wall pause).
        """
        while self.is_paused():
            time.sleep(0.1)
            with self.lock:
                self.paused_s += 0.1

    def wait_admission(self, n: int = 1) -> None:
        """Acquires admission tokens and rechecks pause/health before forwarding."""
        while True:
            self.wait_open()
            self.bucket.take(n)
            # Recheck health and pause immediately before forwarding to close stale admission race
            if self.is_paused():
                continue
            break

    def probe_loop(self) -> None:
        body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "eth_getBlockByNumber", "params": ["latest", False]}).encode()
        while True:
            if self.is_p4_paused():
                # Safety requirement: health probes do NOT call upstream when pause-file exists
                time.sleep(self.a.probe_s)
                continue
            try:
                self.bucket.take(1)
                ts = int(json.loads(self.upstream(body))["result"]["timestamp"], 16)
                lag = time.time() - ts
            except Exception:
                lag = 1e9
            self.last_lag = lag
            if lag > self.a.max_lag_s:
                self.bad += 1
                if self.bad >= 2:
                    self.paused = True
            else:
                self.bad, self.paused = 0, False
            time.sleep(self.a.probe_s)

    def stats_loop(self) -> None:
        last_fwd, last_t = 0, time.time()
        while True:
            time.sleep(60)
            now = time.time()
            dt = max(1e-6, now - last_t)
            dt_avg = max(1e-6, now - self.t0)
            health_ok, health_reason = self.check_health_file()
            with self.lock:
                rec = {
                    "ts": round(now, 1),
                    "fwd_total": self.fwd,
                    "rps_60s": round((self.fwd - last_fwd) / dt, 2),
                    "rps_avg": round(self.fwd / dt_avg, 2),
                    "paused_s_total": round(self.paused_s, 1),
                    "paused_waiter_s_total": round(self.paused_s, 1),
                    "paused_now": self.is_paused(),
                    "p4_paused": self.is_p4_paused(),
                    "unlimited_config": (self.a.max_rps == 0.0),
                    "max_rps": self.a.max_rps,
                    "health_ok": health_ok,
                    "health_reason": health_reason,
                    "errors": self.err,
                    "upstream_error": self.upstream_err,
                    "client_response_error": self.client_err,
                    "denied": self.denied,
                    "last_lag_s": None if self.last_lag is None else round(self.last_lag, 2),
                }
                last_fwd, last_t = self.fwd, now
            if self.a.stats:
                os.makedirs(os.path.dirname(os.path.abspath(self.a.stats)), exist_ok=True)
                with open(self.a.stats, "a", encoding="utf-8") as f:
                    f.write(json.dumps(rec) + "\n")


def make_handler(g: Gate):
    class H(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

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
                method = c.get("method", "") if isinstance(c, dict) else ""
                if not is_method_allowed(method):
                    with g.lock:
                        g.denied += 1
                    call_id = calls[0].get("id") if isinstance(calls[0], dict) else None
                    try:
                        self._send(
                            200,
                            json.dumps({
                                "jsonrpc": "2.0",
                                "id": call_id,
                                "error": {
                                    "code": -32601,
                                    "message": f"denied by rpc_gate: method not allowed (read-only allowlist, denied: {method})"
                                }
                            }).encode()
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
                    self._send(502, json.dumps({"error": str(e)[:200]}).encode())
                except Exception:
                    # Upstream already failed; client disconnect during 502 must NOT double count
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
                # Never retry upstream after reply BrokenPipe
                return

        def _send(self, code, data):
            self.send_response(code)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    return H


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="rpc_gate: local JSON-RPC rate-limit + health gate")
    p.add_argument("--listen", default="127.0.0.1:18600")
    p.add_argument("--upstream", default="http://18.191.158.48:8547")
    p.add_argument("--max-rps", type=validate_max_rps, default=0.0,
                   help="Maximum requests per second. Default 0.0 (unlimited, Bucket.take immediate).")
    p.add_argument("--max-lag-s", type=float, default=2.0)
    p.add_argument("--probe-s", type=float, default=5.0)
    p.add_argument("--timeout-s", type=float, default=10.0)
    p.add_argument("--pause-file", default=os.path.expanduser("~/tri3/RPC_PAUSE"))
    p.add_argument("--health-file", default=None,
                   help="External health observer JSON file. Required when --max-rps is 0 (unlimited).")
    p.add_argument("--max-health-age-s", type=float, default=5.0,
                   help="Maximum permitted age for health file before fail-closed pause.")
    p.add_argument("--stats", default=os.path.expanduser("~/tri3/rpc_gate_stats.jsonl"))
    return p


def main():
    p = build_parser()
    a = p.parse_args()
    if a.max_rps == 0.0 and not a.health_file:
        p.error("--health-file is required when --max-rps is 0 (unlimited)")
    g = Gate(a)
    threading.Thread(target=g.probe_loop, daemon=True).start()
    threading.Thread(target=g.stats_loop, daemon=True).start()
    host, port = a.listen.split(":")
    print(f"rpc_gate listening {a.listen} -> {a.upstream} max_rps={a.max_rps} max_lag_s={a.max_lag_s}", flush=True)
    ThreadingHTTPServer((host, int(port)), make_handler(g)).serve_forever()


if __name__ == "__main__":
    main()
