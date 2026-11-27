#!/usr/bin/env python3
"""L1 JSON-RPC Round-Robin Proxy for Nitro Node.

Spreads requests across multiple Alchemy upstreams, fails over on rate limits,
and enforces a per-key daily compute-unit (CU) cap.
Standard library only.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import http.client
import http.server
import json
import logging
import os
import re
import socket
import sys
import threading
import time
from typing import Any
import urllib.error
import urllib.request

logger = logging.getLogger("l1_rr_proxy")

CU_TABLE: dict[str, int] = {
    "eth_getLogs": 75,
    "eth_call": 26,
    "eth_getBlockByNumber": 16,
    "eth_getBlockByHash": 16,
    "eth_getTransactionReceipt": 15,
    "eth_blockNumber": 10,
    "eth_chainId": 0,
    "net_version": 0,
    "eth_getBalance": 19,
    "eth_getCode": 26,
    "eth_getStorageAt": 17,
    "eth_feeHistory": 10,
    "eth_gasPrice": 19,
    "eth_getTransactionByHash": 17,
}
DEFAULT_CU: int = 20

RATE_LIMIT_KEYWORDS: tuple[str, ...] = ("rate limit", "exceeded", "capacity", "too many")


def get_utc_day() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def parse_keys_file(filepath: str) -> list[str]:
    """Parse keys file looking for ATS_ALCHEMY_KEY\\d+ lines sorted by index."""
    pattern = re.compile(r"^\s*(ATS_ALCHEMY_KEY(\d+))\s*=\s*(.*?)\s*$")
    entries: list[tuple[int, str]] = []
    with open(filepath, "r", encoding="utf-8") as f:
        for line in f:
            stripped = line.strip()
            if not stripped or stripped.startswith("#"):
                continue
            m = pattern.match(stripped)
            if m:
                idx = int(m.group(2))
                val = m.group(3).strip()
                if (val.startswith('"') and val.endswith('"')) or (
                    val.startswith("'") and val.endswith("'")
                ):
                    val = val[1:-1].strip()
                if val:
                    entries.append((idx, val))
    entries.sort(key=lambda x: x[0])
    if not entries:
        raise ValueError(
            f"No keys matching ^ATS_ALCHEMY_KEY\\d+$ found in keys file {filepath}"
        )
    return [v for _, v in entries]


class TokenBucket:
    """Thread-safe token bucket rate limiter where requests wait for a token."""

    def __init__(self, rate: float):
        self.rate = float(rate)
        self.capacity = max(1.0, float(rate))
        self.tokens = 1.0
        self.last_time = time.monotonic()
        self.lock = threading.Lock()

    def acquire(self) -> None:
        if self.rate <= 0:
            return
        while True:
            with self.lock:
                now = time.monotonic()
                elapsed = now - self.last_time
                self.last_time = now
                self.tokens = min(self.capacity, self.tokens + elapsed * self.rate)
                if self.tokens >= 1.0:
                    self.tokens -= 1.0
                    return
                needed = 1.0 - self.tokens
                wait_time = needed / self.rate
            time.sleep(wait_time)


class Upstream:
    def __init__(self, label: str, key: str, url: str, initial_cu: int = 0, is_public: bool = False):
        self.label = label
        self.key = key
        self.url = url
        self.is_public = is_public
        self.cu_today = initial_cu
        self.current_day = get_utc_day()
        self.cooldown_until_mono = 0.0
        self.cooldown_until_epoch = 0.0
        self.requests = 0
        self.ok = 0
        self.retryable_errors = 0
        self.rate_limited = 0
        self.transport_errors = 0
        self.lock = threading.Lock()

    def check_rollover(self, today_utc: str) -> None:
        if self.current_day != today_utc:
            self.current_day = today_utc
            self.cu_today = 0

    def is_capped(self, daily_cap: int, today_utc: str) -> bool:
        if self.is_public or daily_cap <= 0:
            return False
        with self.lock:
            self.check_rollover(today_utc)
            return self.cu_today >= daily_cap

    def is_in_cooldown(self, now_mono: float) -> bool:
        with self.lock:
            return now_mono < self.cooldown_until_mono

    def trigger_cooldown(self, duration_s: float = 2.0) -> None:
        now_mono = time.monotonic()
        now_epoch = time.time()
        with self.lock:
            self.cooldown_until_mono = max(self.cooldown_until_mono, now_mono + duration_s)
            self.cooldown_until_epoch = max(self.cooldown_until_epoch, now_epoch + duration_s)

    def record_attempt(self, cu: int, today_utc: str) -> int:
        with self.lock:
            self.check_rollover(today_utc)
            self.requests += 1
            self.cu_today += cu
            return self.cu_today

    def record_ok(self) -> None:
        with self.lock:
            self.ok += 1

    def record_rate_limit(self) -> None:
        with self.lock:
            self.retryable_errors += 1
            self.rate_limited += 1
        self.trigger_cooldown(2.0)

    def record_retryable(self) -> None:
        with self.lock:
            self.retryable_errors += 1

    def record_transport_error(self) -> None:
        with self.lock:
            self.retryable_errors += 1
            self.transport_errors += 1

    def get_stats(self, daily_cap: int, today_utc: str, now_mono: float) -> dict[str, Any]:
        with self.lock:
            self.check_rollover(today_utc)
            capped = False if (self.is_public or daily_cap <= 0) else (self.cu_today >= daily_cap)
            cooldown_val = (
                self.cooldown_until_epoch if now_mono < self.cooldown_until_mono else 0.0
            )
            return {
                "requests": self.requests,
                "ok": self.ok,
                "retryable_errors": self.retryable_errors,
                "rate_limited": self.rate_limited,
                "transport_errors": self.transport_errors,
                "cu_today": self.cu_today,
                "capped": capped,
                "cooldown_until": cooldown_val,
            }


class StateManager:
    """Persists CU accounting to disk atomically without leaking secrets."""

    def __init__(self, state_file: str | None):
        self.state_file = state_file
        self.lock = threading.Lock()
        self.state: dict[str, dict[str, int]] = {}
        if self.state_file:
            self._load()

    def _load(self) -> None:
        if not self.state_file or not os.path.exists(self.state_file):
            return
        try:
            with open(self.state_file, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                for k, v in data.items():
                    if isinstance(v, dict):
                        self.state[k] = {
                            str(d): int(cu) for d, cu in v.items() if isinstance(cu, (int, float))
                        }
        except Exception as e:
            logger.warning("Failed to load state file: %s", type(e).__name__)

    def get_cu(self, label: str, today_utc: str) -> int:
        with self.lock:
            return self.state.get(label, {}).get(today_utc, 0)

    def update_cu(self, label: str, today_utc: str, cu: int) -> None:
        if not self.state_file:
            return
        with self.lock:
            if label not in self.state:
                self.state[label] = {}
            self.state[label][today_utc] = cu
            self._save_unlocked()

    def _save_unlocked(self) -> None:
        if not self.state_file:
            return
        dirname = os.path.dirname(os.path.abspath(self.state_file))
        if dirname and not os.path.exists(dirname):
            os.makedirs(dirname, exist_ok=True)
        tmp_file = f"{self.state_file}.tmp.{os.getpid()}"
        try:
            with open(tmp_file, "w", encoding="utf-8") as f:
                json.dump(self.state, f, indent=2)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp_file, self.state_file)
        except Exception as e:
            logger.warning("Failed to save state file: %s", type(e).__name__)
            try:
                if os.path.exists(tmp_file):
                    os.unlink(tmp_file)
            except OSError:
                pass


def calculate_cu(raw_body: bytes) -> tuple[int, Any]:
    """Calculate CU cost for single or batch JSON-RPC request."""
    try:
        data = json.loads(raw_body.decode("utf-8"))
    except Exception:
        return DEFAULT_CU, None

    if isinstance(data, list):
        total_cu = 0
        for item in data:
            if isinstance(item, dict):
                m = item.get("method")
                total_cu += CU_TABLE.get(m, DEFAULT_CU)
            else:
                total_cu += DEFAULT_CU
        return total_cu, data
    elif isinstance(data, dict):
        m = data.get("method")
        return CU_TABLE.get(m, DEFAULT_CU), data
    return DEFAULT_CU, data


def check_jsonrpc_error(err_obj: Any) -> bool:
    if not isinstance(err_obj, dict):
        return False
    code = err_obj.get("code")
    if code in (429, -32005):
        return True
    msg = str(err_obj.get("message", "")).lower()
    for kw in RATE_LIMIT_KEYWORDS:
        if kw in msg:
            return True
    return False


def inspect_response(status_code: int, body_bytes: bytes) -> tuple[bool, bool, Any]:
    """Inspect response to determine if it is retryable and if it is rate-limited.

    Returns (is_retryable, is_rate_limit, parsed_json).
    """
    if status_code == 429:
        return True, True, None
    if 500 <= status_code <= 599:
        return True, False, None

    try:
        data = json.loads(body_bytes.decode("utf-8"))
    except Exception:
        return False, False, None

    if isinstance(data, dict):
        err = data.get("error")
        if check_jsonrpc_error(err):
            return True, True, data
        return False, False, data
    elif isinstance(data, list):
        is_rl = False
        for item in data:
            if isinstance(item, dict) and check_jsonrpc_error(item.get("error")):
                is_rl = True
                break
        if is_rl:
            return True, True, data
        return False, False, data

    return False, False, data


def make_exhausted_response(parsed_req: Any) -> bytes:
    err_dict = {
        "code": -32005,
        "message": "l1_rr_proxy: all upstreams rate-limited or over daily cap",
    }
    if isinstance(parsed_req, list):
        res = []
        for item in parsed_req:
            req_id = item.get("id") if isinstance(item, dict) else None
            res.append({"jsonrpc": "2.0", "id": req_id, "error": err_dict})
        return json.dumps(res).encode("utf-8")
    else:
        req_id = parsed_req.get("id") if isinstance(parsed_req, dict) else None
        res = {"jsonrpc": "2.0", "id": req_id, "error": err_dict}
        return json.dumps(res).encode("utf-8")


class ProxyCoordinator:
    def __init__(
        self,
        upstreams: list[Upstream],
        max_rps: float,
        daily_cu_cap: int,
        max_attempts: int,
        timeout_s: float,
        state_manager: StateManager,
    ):
        self.upstreams = upstreams
        self.max_rps = max_rps
        self.daily_cu_cap = daily_cu_cap
        self.max_attempts = max_attempts
        self.timeout_s = timeout_s
        self.state_manager = state_manager
        self.token_bucket = TokenBucket(max_rps)
        self.rr_lock = threading.Lock()
        self.rr_index = 0
        self.keys = [u.key for u in upstreams if u.key]

    def scrub(self, text: str) -> str:
        if not isinstance(text, str):
            text = str(text)
        for key in self.keys:
            if key:
                text = text.replace(key, "[REDACTED]")
        return text

    def select_next_upstream(self, today_utc: str) -> tuple[Upstream | None, bool]:
        """Select next eligible upstream in round-robin order.

        Returns (upstream, all_capped).
        """
        with self.rr_lock:
            n = len(self.upstreams)
            all_capped = True
            for u in self.upstreams:
                if not u.is_capped(self.daily_cu_cap, today_utc):
                    all_capped = False
                    break
            if all_capped:
                return None, True

            now_mono = time.monotonic()
            for i in range(n):
                idx = (self.rr_index + i) % n
                cand = self.upstreams[idx]
                if cand.is_capped(self.daily_cu_cap, today_utc):
                    continue
                if cand.is_in_cooldown(now_mono):
                    continue
                self.rr_index = (idx + 1) % n
                return cand, False

            # All non-capped upstreams are currently in cooldown
            return None, False

    def get_stats(self) -> dict[str, Any]:
        today_utc = get_utc_day()
        now_mono = time.monotonic()
        upstreams_stats: dict[str, Any] = {}
        totals = {
            "requests": 0,
            "ok": 0,
            "retryable_errors": 0,
            "rate_limited": 0,
            "transport_errors": 0,
            "cu_today": 0,
        }
        for u in self.upstreams:
            s = u.get_stats(self.daily_cu_cap, today_utc, now_mono)
            upstreams_stats[u.label] = s
            for k in totals:
                totals[k] += s[k]

        return {
            "upstreams": upstreams_stats,
            "utc_day": today_utc,
            "max_rps": self.max_rps,
            "totals": totals,
        }

    def format_compact_stats(self) -> str:
        stats = self.get_stats()
        tot = stats["totals"]
        u_parts = [
            f"{u}(cu={s['cu_today']},ok={s['ok']},err={s['retryable_errors']})"
            for u, s in stats["upstreams"].items()
        ]
        return (
            f"[stats] day={stats['utc_day']} reqs={tot['requests']} "
            f"ok={tot['ok']} retry_err={tot['retryable_errors']} "
            f"rl={tot['rate_limited']} transport_err={tot['transport_errors']} "
            f"cu={tot['cu_today']} | {' '.join(u_parts)}"
        )


class ProxyRequestHandler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"
    coordinator: ProxyCoordinator

    def log_message(self, format: str, *args: Any) -> None:
        # Suppress default noisy access logs to preserve secret hygiene and clean output
        pass

    def do_GET(self) -> None:
        path = self.path.split("?")[0]
        if path in ("/", "/health"):
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", "2")
            self.end_headers()
            self.wfile.write(b"ok")
            return
        elif path == "/stats":
            stats_data = self.coordinator.get_stats()
            body = json.dumps(stats_data).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        else:
            self.send_response(404)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", "9")
            self.end_headers()
            self.wfile.write(b"Not Found")
            return

    def do_POST(self) -> None:
        # Rate limit incoming request via global token bucket
        self.coordinator.token_bucket.acquire()

        try:
            content_length = int(self.headers.get("Content-Length", 0))
        except (ValueError, TypeError):
            content_length = 0

        raw_body = self.rfile.read(content_length)
        cu_cost, parsed_req = calculate_cu(raw_body)
        today_utc = get_utc_day()

        attempts = 0

        while attempts < self.coordinator.max_attempts:
            attempts += 1
            upstream, all_capped = self.coordinator.select_next_upstream(today_utc)
            if all_capped:
                # All upstreams are capped
                break
            if upstream is None:
                # All eligible upstreams are currently in cooldown, wait backoff
                time.sleep(0.2 * attempts)
                continue

            # Charge CU on every attempt sent
            new_cu = upstream.record_attempt(cu_cost, today_utc)
            self.coordinator.state_manager.update_cu(upstream.label, today_utc, new_cu)

            # Send request to upstream
            req = urllib.request.Request(
                upstream.url,
                data=raw_body,
                headers={
                    "Content-Type": "application/json",
                    "User-Agent": "l1_rr_proxy/1.0",
                },
                method="POST",
            )

            status_code: int = 500
            resp_body: bytes = b""
            content_type: str = "application/json"
            transport_err = False

            try:
                with urllib.request.urlopen(req, timeout=self.coordinator.timeout_s) as resp:
                    status_code = resp.status
                    resp_body = resp.read()
                    content_type = resp.headers.get("Content-Type", "application/json")
            except urllib.error.HTTPError as e:
                status_code = e.code
                try:
                    resp_body = e.read()
                except Exception:
                    resp_body = b""
                content_type = e.headers.get("Content-Type", "application/json")
            except (
                urllib.error.URLError,
                TimeoutError,
                socket.timeout,
                ConnectionError,
                http.client.HTTPException,
                OSError,
            ) as e:
                transport_err = True
                scrubbed_msg = self.coordinator.scrub(str(e))
                logger.debug(
                    "Transport error on upstream %s: %s", upstream.label, scrubbed_msg
                )

            if transport_err:
                upstream.record_transport_error()
                time.sleep(0.2 * attempts)
                continue

            is_retryable, is_rl, _ = inspect_response(status_code, resp_body)

            if is_retryable:
                if is_rl:
                    upstream.record_rate_limit()
                else:
                    upstream.record_retryable()
                time.sleep(0.2 * attempts)
                continue

            # Non-retryable response (success or non-retryable error like -32600)
            upstream.record_ok()
            self.send_response(status_code)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(resp_body)))
            self.end_headers()
            self.wfile.write(resp_body)
            return

        # Attempts exhausted or all capped
        exhausted_body = make_exhausted_response(parsed_req)
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(exhausted_body)))
        self.end_headers()
        self.wfile.write(exhausted_body)


def build_coordinator(
    keys: list[str],
    url_template: str,
    max_rps: float,
    daily_cu_cap: int,
    max_attempts: int,
    timeout_s: float,
    state_file: str | None,
    public_urls: list[str] | None = None,
) -> ProxyCoordinator:
    state_manager = StateManager(state_file)
    today_utc = get_utc_day()
    upstreams: list[Upstream] = []
    for i, key in enumerate(keys):
        label = f"u{i + 1}"
        url = url_template.format(key=key)
        initial_cu = state_manager.get_cu(label, today_utc)
        upstreams.append(Upstream(label, key, url, initial_cu=initial_cu, is_public=False))
    if public_urls:
        for j, p_url in enumerate(public_urls):
            p_label = f"pub{j + 1}"
            initial_cu = state_manager.get_cu(p_label, today_utc)
            upstreams.append(Upstream(p_label, "", p_url, initial_cu=initial_cu, is_public=True))
    return ProxyCoordinator(
        upstreams=upstreams,
        max_rps=max_rps,
        daily_cu_cap=daily_cu_cap,
        max_attempts=max_attempts,
        timeout_s=timeout_s,
        state_manager=state_manager,
    )


class ThreadingProxyServer(http.server.ThreadingHTTPServer):
    daemon_threads = True

    def serve_forever(self, poll_interval: float = 0.05) -> None:
        super().serve_forever(poll_interval=poll_interval)


def stats_printer_loop(
    coordinator: ProxyCoordinator, stop_event: threading.Event, interval: float = 60.0
) -> None:
    while not stop_event.wait(interval):
        line = coordinator.format_compact_stats()
        sys.stdout.write(line + "\n")
        sys.stdout.flush()


def main() -> None:
    parser = argparse.ArgumentParser(
        description="L1 JSON-RPC round-robin proxy for Nitro node"
    )
    parser.add_argument(
        "--listen",
        default="127.0.0.1:8645",
        help="Listen address host:port (default 127.0.0.1:8645)",
    )
    parser.add_argument(
        "--keys-file",
        required=True,
        help="Path to dotenv file containing ATS_ALCHEMY_KEY\\d+ keys",
    )
    parser.add_argument(
        "--url-template",
        default="https://eth-mainnet.g.alchemy.com/v2/{key}",
        help="Upstream URL template containing {key}",
    )
    parser.add_argument(
        "--public-urls",
        default="",
        help="Comma-separated list of public L1 JSON-RPC URLs for failover/load-balancing",
    )
    parser.add_argument(
        "--max-rps",
        type=float,
        default=15.0,
        help="Global requests per second token bucket limit (default 15)",
    )
    parser.add_argument(
        "--daily-cu-cap-per-key",
        type=int,
        default=600000,
        help="Per-key daily compute unit limit (default 600000, 0 for unlimited)",
    )
    parser.add_argument(
        "--state-file",
        default=None,
        help="Path to state JSON file to persist per-key daily CU across restarts",
    )
    parser.add_argument(
        "--max-attempts",
        type=int,
        default=6,
        help="Maximum upstream attempts per request (default 6)",
    )
    parser.add_argument(
        "--timeout-s",
        type=float,
        default=20.0,
        help="Upstream request timeout in seconds (default 20)",
    )

    args = parser.parse_args()

    host, port_str = args.listen.rsplit(":", 1)
    port = int(port_str)

    keys = parse_keys_file(args.keys_file)
    public_urls = [u.strip() for u in args.public_urls.split(",") if u.strip()]
    coordinator = build_coordinator(
        keys=keys,
        url_template=args.url_template,
        max_rps=args.max_rps,
        daily_cu_cap=args.daily_cu_cap_per_key,
        max_attempts=args.max_attempts,
        timeout_s=args.timeout_s,
        state_file=args.state_file,
        public_urls=public_urls,
    )

    class CustomHandler(ProxyRequestHandler):
        pass

    CustomHandler.coordinator = coordinator

    server = ThreadingProxyServer((host, port), CustomHandler)
    stop_event = threading.Event()
    stats_thread = threading.Thread(
        target=stats_printer_loop, args=(coordinator, stop_event, 60.0), daemon=True
    )
    stats_thread.start()

    sys.stdout.write(
        f"Proxy listening on {host}:{port} with {len(keys)} Alchemy upstreams and {len(public_urls)} public upstreams\n"
    )
    sys.stdout.flush()

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        stop_event.set()
        server.shutdown()
        server.server_close()


if __name__ == "__main__":
    main()
