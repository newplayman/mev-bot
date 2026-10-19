#!/usr/bin/env python3
"""
RH Morpho Shadow Observer v3.2 (Read-Only)
==========================================
Speed-up for dedicated self-hosted node (zero RPC budget constraint):
1. No RPC budget limits:
   - Removed cumulative, daily, and single-cycle RPC budget caps for own node.
   - Counters (daily_calls, total_calls, cycle_calls) preserved strictly for checkpoints and logs.
2. Fast concurrent audit:
   - Dropped MIN_RPC_INTERVAL = 0.42 artificial delay (MIN_RPC_INTERVAL = 0.0).
   - Position audits executed via ThreadPoolExecutor (default 8 workers, --concurrency configurable).
   - Uses JSON-RPC 2.0 batch calls (batch size <= 50) for market states and position audits.
   - Cycle sleep reduced from 5s to 1s.
3. FastLane acceleration:
   - Positions with HR < 1.005 re-audited every 2 seconds (FASTLANE_CHECK_INTERVAL = 2.0).
4. Sole guardrail:
   - When node head lag behind wall clock > 50 blocks (~5s), drops concurrency to 1,
     sleeps 5s, writes alert to alerts.jsonl, and re-checks until head catches up,
     then automatically restores target concurrency.
5. Operating modes:
   - --head-timing-only --duration <seconds>
   - --rounds N
   - --concurrency N
   - --capture-test-block <block_number>
   - --daemon
"""

from __future__ import annotations

import argparse
import asyncio
import concurrent.futures
import datetime
import gzip
import hashlib
import json
import math
import os
import signal
import subprocess
import sys
import threading
import time
import urllib.request
from collections import defaultdict
from typing import Any, Dict, List, Optional, Set, Tuple

# Reusing predict.py types and functions
from predict import (
    PERIOD,
    FuturePricePoint,
    MarketSnapshot,
    OracleObservationSnapshot,
    PositionSnapshot,
    debt,
    max_borrow,
    predict_position,
    w_mul_down,
    w_taylor_compounded,
    muldiv_up,
    WAD,
)

# Optional websockets library for WebSocket subscription
try:
    import websockets
    HAS_WEBSOCKETS = True
except ImportError:
    websockets = None
    HAS_WEBSOCKETS = False

# Configuration & Paths
HERE = os.path.dirname(os.path.abspath(__file__))
MARKETS_CONFIG_FILE = os.path.join(HERE, "markets_83.json")
INITIAL_BORROWERS_FILE = os.path.join(HERE, "initial_borrowers.json")
MARKET_BORROWERS_FILE = os.path.join(HERE, "market_borrowers.json")
CHECKPOINT_FILE = os.path.join(HERE, "checkpoint.json")
PREDICTIONS_FILE = os.path.join(HERE, "predictions.jsonl")
RECONCILIATIONS_FILE = os.path.join(HERE, "reconciliations.jsonl")
CLOCK_OFFSETS_FILE = os.path.join(HERE, "clock_offsets.jsonl")
CLOCK_SYNC_HOST_FILE = os.path.join(HERE, "clock_sync_host.jsonl")
HEAD_TIMING_FILE = os.path.join(HERE, "head_timing.jsonl")
FORWARD_EVENTS_FILE = os.path.join(HERE, "forward_events.jsonl")
FORWARD_WINDOWS_DIR = os.path.join(HERE, "forward_windows")
FASTLANE_FILE = os.path.join(HERE, "fastlane.jsonl")
VALIDATION_FILE = os.path.join(HERE, "predictions_validation.jsonl")
ALERTS_FILE = os.path.join(HERE, "alerts.jsonl")
STOP_FILE = os.path.join(HERE, "STOP")
LOG_FILE = os.path.join(HERE, "observer.log")

RPC_HTTP_URL = "http://127.0.0.1:8547"
RPC_WS_URL = "ws://127.0.0.1:8548"
MORPHO = "0x9D53d5E3bd5E8d4Cbfa6DB1ca238AEA02E651010"
TOPIC_BORROW = "0x570954540bed6b1304a87dfe815a5eda4a648f7097a16240dcd85c9b5fd42a43"
TOPIC_LIQUIDATE = "0xa4946ede45d0c6f06a0f5ce92c9ad3b4751452d2fe0e25010783bcab57a67e41"

# Pinned sha256 for predict.py
EXPECTED_PREDICT_SHA256 = "ce75ebcf5cea35465208cfae3c7d106c89af3a025c2cb40b52e45fcb2df40c6e"

# Safety limits & constants (v3.2: No RPC budget limits on own node)
MIN_RPC_INTERVAL = 0.0           # Lifted for own node: zero artificial throttle
MAX_CONTINUOUS_ERRORS = 20       # Circuit breaker threshold
MAX_NODE_LAG_BLOCKS = 50         # Stale head lag limit (~50 blocks on RH)
MAX_NODE_LAG_SECONDS = 5.0       # > 50 blocks (~5s on RH network) triggers concurrency backoff
WATCHDOG_TIMEOUT_SECONDS = 900   # 15 minutes without output growth triggers ALERT
HR_ALERT_THRESHOLD = 1.02        # Health ratio threshold for standard prediction
HR_FASTLANE_THRESHOLD = 1.005    # Health ratio threshold for fastlane monitoring
FASTLANE_CHECK_INTERVAL = 2.0    # 2s fast lane re-audit for HR < 1.005
DEFAULT_CONCURRENCY = 8          # Default concurrency workers for position audits
MAX_BATCH_SIZE = 50              # Max calls per JSON-RPC batch chunk
CYCLE_SLEEP_SEC = 1.0            # 1s sleep between main observation rounds

# Dust filtering thresholds
MIN_DEBT_ASSETS_THRESHOLD = 10_000  # 0.01 USDG minimum debt
MIN_DEBT_USD_THRESHOLD = 0.01       # $0.01 minimum USD value


def log(msg: str, level: str = "INFO"):
    ts = datetime.datetime.now(datetime.timezone.utc).isoformat()
    line = f"[{ts}] [{level}] {msg}"
    print(line, flush=True)
    try:
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass


def write_alert(alert_type: str, message: str, extra: Optional[Dict[str, Any]] = None):
    alert_record = {
        "level": "ALERT",
        "type": alert_type,
        "message": message,
        "timestamp_utc": datetime.datetime.now(datetime.timezone.utc).isoformat()
    }
    if extra:
        alert_record.update(extra)
    log(f"ALERT: [{alert_type}] {message}", "ALERT")
    try:
        with open(ALERTS_FILE, "a", encoding="utf-8") as af:
            af.write(json.dumps(alert_record) + "\n")
    except Exception:
        pass


def get_file_sha256(filepath: str) -> str:
    h = hashlib.sha256()
    with open(filepath, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()


def verify_predict_sha256():
    predict_path = os.path.join(HERE, "predict.py")
    if not os.path.exists(predict_path):
        raise FileNotFoundError(f"predict.py not found at {predict_path}")
    file_sha = get_file_sha256(predict_path)
    if file_sha != EXPECTED_PREDICT_SHA256:
        raise ValueError(f"predict.py SHA256 mismatch! Expected {EXPECTED_PREDICT_SHA256}, got {file_sha}")
    log(f"predict.py SHA256 verified: {file_sha}")


class BudgetExceededError(Exception):
    pass


class CycleBudgetExceededError(Exception):
    pass


class RpcClient:
    """HTTP RPC client for main loop without artificial budget limits on own node."""
    def __init__(
        self,
        url: str = RPC_HTTP_URL,
        min_interval: float = MIN_RPC_INTERVAL,
        max_daily: Optional[int] = None,
        max_total: Optional[int] = None
    ):
        self.url = url
        self.min_interval = min_interval
        self.max_daily = max_daily  # None in v3.2: no budget cap on own node
        self.max_total = max_total
        self.last_call_time = 0.0
        self.total_calls = 0
        self.daily_calls = 0
        self.current_utc_date = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%d")
        self.cycle_calls = 0
        self.continuous_errors = 0
        self.lock = threading.Lock()

    def check_day_reset(self, now_dt: Optional[datetime.datetime] = None) -> bool:
        """Checks if UTC day has rolled over and resets daily calls counter. Returns True if reset occurred."""
        with self.lock:
            if now_dt is None:
                now_dt = datetime.datetime.now(datetime.timezone.utc)
            day_str = now_dt.strftime("%Y%m%d")
            if day_str != self.current_utc_date:
                self.current_utc_date = day_str
                self.daily_calls = 0
                return True
            return False

    def reset_cycle_calls(self):
        with self.lock:
            self.cycle_calls = 0

    def call(self, method: str, params: list, timeout: float = 12.0) -> Any:
        with self.lock:
            # Check UTC date rollover
            now_dt = datetime.datetime.now(datetime.timezone.utc)
            day_str = now_dt.strftime("%Y%m%d")
            if day_str != self.current_utc_date:
                self.current_utc_date = day_str
                self.daily_calls = 0

            # Strict interval enforcement only if min_interval > 0
            if self.min_interval > 0:
                now = time.time()
                elapsed = now - self.last_call_time
                if elapsed < self.min_interval:
                    time.sleep(self.min_interval - elapsed)
                self.last_call_time = time.time()

            self.total_calls += 1
            self.daily_calls += 1
            self.cycle_calls += 1
            call_id = self.total_calls

            body = json.dumps({"jsonrpc": "2.0", "id": call_id, "method": method, "params": params}).encode()
            req = urllib.request.Request(self.url, body, {"Content-Type": "application/json"})

        # HTTP request outside lock
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = json.loads(resp.read().decode())
                if "result" in data:
                    with self.lock:
                        self.continuous_errors = 0
                    return data["result"]
                err = data.get("error", data)
                raise RuntimeError(f"RPC Error: {err}")
        except Exception as e:
            with self.lock:
                self.continuous_errors += 1
            raise e

    def batch_call(self, calls: List[Tuple[str, list]], timeout: float = 12.0) -> List[Any]:
        """Executes JSON-RPC 2.0 batch requests (chunked to MAX_BATCH_SIZE <= 50 per request).
        Returns list of results in original call order.
        """
        if not calls:
            return []

        results: List[Any] = [None] * len(calls)
        chunk_size = MAX_BATCH_SIZE

        for chunk_start in range(0, len(calls), chunk_size):
            chunk = calls[chunk_start:chunk_start + chunk_size]
            payload = []
            id_to_idx = {}

            with self.lock:
                now_dt = datetime.datetime.now(datetime.timezone.utc)
                day_str = now_dt.strftime("%Y%m%d")
                if day_str != self.current_utc_date:
                    self.current_utc_date = day_str
                    self.daily_calls = 0

                for i, (method, params) in enumerate(chunk):
                    self.total_calls += 1
                    self.daily_calls += 1
                    self.cycle_calls += 1
                    call_id = self.total_calls
                    orig_idx = chunk_start + i
                    id_to_idx[call_id] = orig_idx
                    payload.append({
                        "jsonrpc": "2.0",
                        "id": call_id,
                        "method": method,
                        "params": params
                    })

            body = json.dumps(payload).encode()
            req = urllib.request.Request(self.url, body, {"Content-Type": "application/json"})

            try:
                with urllib.request.urlopen(req, timeout=timeout) as resp:
                    resp_data = json.loads(resp.read().decode())
                    if not isinstance(resp_data, list):
                        resp_data = [resp_data]

                    for item in resp_data:
                        cid = item.get("id")
                        if cid in id_to_idx:
                            oidx = id_to_idx[cid]
                            if "result" in item:
                                results[oidx] = item["result"]
                            else:
                                results[oidx] = None
                                log(f"RPC batch item {cid} returned error: {item.get('error')}", "WARN")

                    with self.lock:
                        self.continuous_errors = 0
            except Exception as e:
                with self.lock:
                    self.continuous_errors += 1
                raise e

        return results


class OutputWatchdog(threading.Thread):
    """Monitors output files for growth. Triggers ALERT if no file growth for > 15 mins."""
    def __init__(self, target_files: List[str], timeout_sec: int = WATCHDOG_TIMEOUT_SECONDS):
        super().__init__(daemon=True)
        self.target_files = target_files
        self.timeout_sec = timeout_sec
        self.running = True
        self.last_seen_mtimes: Dict[str, float] = {}
        self.last_growth_ts = time.time()

    def stop(self):
        self.running = False

    def run(self):
        while self.running:
            time.sleep(30)
            now = time.time()
            growth_detected = False
            for fpath in self.target_files:
                if os.path.exists(fpath):
                    try:
                        mtime = os.path.getmtime(fpath)
                        if fpath not in self.last_seen_mtimes or mtime > self.last_seen_mtimes[fpath]:
                            self.last_seen_mtimes[fpath] = mtime
                            growth_detected = True
                    except Exception:
                        pass
            if growth_detected:
                self.last_growth_ts = now
            else:
                idle_sec = now - self.last_growth_ts
                if idle_sec > self.timeout_sec:
                    write_alert(
                        "NO_OUTPUT_FILE_GROWTH",
                        f"Output files have not grown for {int(idle_sec)}s (> {self.timeout_sec}s)",
                        {"idle_seconds": int(idle_sec), "timeout_seconds": self.timeout_sec}
                    )
                    self.last_growth_ts = now - (self.timeout_sec - 180)


def build_liquidate_calldata(
    loan: str, coll: str, oracle: str, irm: str, lltv: int,
    borrower: str, seized_assets: int, repaid_shares: int
) -> str:
    """Builds Morpho.liquidate() calldata strictly for read-only benchmarking and eth_call validation.
    Selector: 0xd8eabcb8. Immediately discarded by callers; zero broadcast capability.
    """
    def enc_addr(a: str) -> str:
        return a.lower().replace("0x", "").rjust(64, "0")

    def enc_u256(v: int) -> str:
        return hex(v)[2:].rjust(64, "0")

    calldata = (
        "0xd8eabcb8"
        + enc_addr(loan)
        + enc_addr(coll)
        + enc_addr(oracle)
        + enc_addr(irm)
        + enc_u256(lltv)
        + enc_addr(borrower)
        + enc_u256(seized_assets)
        + enc_u256(repaid_shares)
        + enc_u256(288)  # offset to bytes data (9 words * 32 = 288)
        + enc_u256(0)    # data length = 0
    )
    return calldata


class ClockSyncTracker:
    """Metric 3 (v2 Legacy): Tracks clock offset. Marked strictly as DEPRECATED_NOT_LATENCY."""
    def __init__(self, max_samples: int = 500):
        self.max_samples = max_samples
        self.recent_offsets: List[float] = []
        self.last_seen_block = -1

    def record_block(self, block_num: int, block_ts: int, arrival_ts: float) -> Optional[Dict[str, Any]]:
        if block_num <= self.last_seen_block:
            return None
        self.last_seen_block = block_num

        offset = arrival_ts - block_ts
        self.recent_offsets.append(offset)
        if len(self.recent_offsets) > self.max_samples:
            self.recent_offsets.pop(0)

        record = {
            "block_number": block_num,
            "block_timestamp": block_ts,
            "local_arrival_ts": round(arrival_ts, 4),
            "offset_seconds": round(offset, 4),
            "status": "DEPRECATED_NOT_LATENCY",
            "timestamp_utc": datetime.datetime.now(datetime.timezone.utc).isoformat()
        }

        try:
            with open(CLOCK_OFFSETS_FILE, "a", encoding="utf-8") as f:
                f.write(json.dumps(record) + "\n")
        except Exception:
            pass

        return record

    def get_stats(self) -> Dict[str, Any]:
        if not self.recent_offsets:
            return {
                "sample_count": 0,
                "median_offset_sec": None,
                "p90_offset_sec": None,
                "max_offset_sec": None,
                "jitter_std_sec": None,
                "mean_offset_sec": None,
                "status": "DEPRECATED_NOT_LATENCY"
            }

        sorted_vals = sorted(self.recent_offsets)
        n = len(sorted_vals)
        median = sorted_vals[n // 2]
        p90_idx = min(int(n * 0.90), n - 1)
        p90 = sorted_vals[p90_idx]
        max_val = sorted_vals[-1]

        mean = sum(sorted_vals) / n
        variance = sum((x - mean) ** 2 for x in sorted_vals) / n
        std = variance ** 0.5

        return {
            "sample_count": n,
            "median_offset_sec": round(median, 4),
            "p90_offset_sec": round(p90, 4),
            "max_offset_sec": round(max_val, 4),
            "jitter_std_sec": round(std, 4),
            "mean_offset_sec": round(mean, 4),
            "status": "DEPRECATED_NOT_LATENCY"
        }


# ==============================================================================
# 1. HeadTimingTracker (Metric 3 Replacement)
# ==============================================================================

class HeadTimingTracker(threading.Thread):
    """Accurately measures First-of-Second block arrival latency relative to block.timestamp.
    Runs in a dedicated thread. Prefers WebSocket newHeads subscription, falls back to 25ms HTTP polling.
    Daily request budget <= 4,000,000 requests.
    Logs to head_timing_YYYYMMDD.jsonl (UTC rotation) and head_timing.jsonl.
    Computes 1-hour rolling quantiles (n, min, p10, p50, p90, max).
    Periodically records host clock sync status (timedatectl, chronyc).
    """
    def __init__(
        self,
        ws_url: str = RPC_WS_URL,
        http_url: str = RPC_HTTP_URL,
        output_dir: str = HERE,
        max_daily_requests: int = 4_000_000
    ):
        super().__init__(daemon=True)
        self.ws_url = ws_url
        self.http_url = http_url
        self.output_dir = output_dir
        self.max_daily_requests = max_daily_requests

        self.running = True
        self.source = "unknown"
        self.last_block_ts = -1
        self.last_block_num = -1
        self.block_counter = 0

        self.request_count = 0
        self.lock = threading.Lock()

        # Rolling 1-hour samples of first-of-second lags: list of (arrival_sec, lag_first_ms)
        self.rolling_samples: List[Tuple[float, float]] = []

        # Host clock synchronization check
        self.last_host_sync_check = 0.0

    def stop(self):
        self.running = False

    def get_source(self) -> str:
        with self.lock:
            return self.source

    def record_host_clock_sync(self):
        """Invokes read-only timedatectl and chronyc tracking to record host clock state."""
        now = time.time()
        self.last_host_sync_check = now

        timedate_out = ""
        ntp_sync = "UNKNOWN"
        try:
            res = subprocess.run(
                ["timedatectl", "show", "-p", "NTPSynchronized", "-p", "TimeUSec"],
                capture_output=True, text=True, timeout=5
            )
            timedate_out = res.stdout.strip()
            for line in timedate_out.splitlines():
                if line.startswith("NTPSynchronized="):
                    ntp_sync = line.split("=", 1)[1].strip()
        except Exception as e:
            timedate_out = f"timedatectl error: {e}"

        chrony_out = ""
        try:
            res = subprocess.run(
                ["chronyc", "tracking"],
                capture_output=True, text=True, timeout=5
            )
            chrony_out = res.stdout.strip()
        except Exception:
            chrony_out = "NOT_AVAILABLE"

        record = {
            "timestamp_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
            "ntp_synchronized": ntp_sync,
            "timedatectl_raw": timedate_out,
            "chronyc_tracking": chrony_out
        }

        try:
            with open(CLOCK_SYNC_HOST_FILE, "a", encoding="utf-8") as f:
                f.write(json.dumps(record) + "\n")
            log(f"[HeadTimingTracker] Host clock sync recorded (NTPSynchronized={ntp_sync})")
        except Exception as e:
            log(f"Error writing clock_sync_host.jsonl: {e}", "WARN")

    def process_header(self, block_num: int, block_ts: int, arrival_ns: int, source: str):
        with self.lock:
            self.source = source
            self.block_counter += 1

            is_first_of_second = (block_ts > self.last_block_ts)
            self.last_block_ts = max(self.last_block_ts, block_ts)
            self.last_block_num = block_num

            arrival_sec = arrival_ns / 1_000_000_000.0
            lag_ms = (arrival_ns - block_ts * 1_000_000_000) / 1_000_000.0

            record = None
            if is_first_of_second:
                self.rolling_samples.append((arrival_sec, lag_ms))
                # Purge older than 1 hour
                cutoff = arrival_sec - 3600.0
                self.rolling_samples = [s for s in self.rolling_samples if s[0] >= cutoff]

                record = {
                    "block": block_num,
                    "ts": block_ts,
                    "arrival_ns": arrival_ns,
                    "lag_first_ms": round(lag_ms, 3),
                    "source": source,
                    "kind": "first_of_second"
                }
                self._write_timing_record(record, arrival_sec)
            elif self.block_counter % 100 == 0:
                # Sample 1 regular block every 100 blocks
                record = {
                    "block": block_num,
                    "ts": block_ts,
                    "arrival_ns": arrival_ns,
                    "lag_first_ms": round(lag_ms, 3),
                    "source": source,
                    "kind": "sample_any"
                }
                self._write_timing_record(record, arrival_sec)

        # Hourly host clock sync check
        if time.time() - self.last_host_sync_check >= 3600:
            self.record_host_clock_sync()

    def _write_timing_record(self, record: Dict[str, Any], arrival_sec: float):
        dt = datetime.datetime.fromtimestamp(arrival_sec, tz=datetime.timezone.utc)
        date_str = dt.strftime("%Y%m%d")
        dated_path = os.path.join(self.output_dir, f"head_timing_{date_str}.jsonl")

        line = json.dumps(record) + "\n"
        try:
            with open(dated_path, "a", encoding="utf-8") as f:
                f.write(line)
        except Exception as e:
            log(f"Error writing head_timing: {e}", "WARN")

    def get_stats(self) -> Dict[str, Any]:
        """Returns 1-hour rolling quantiles: n, min, p10, p50, p90, max."""
        with self.lock:
            now_sec = time.time()
            cutoff = now_sec - 3600.0
            self.rolling_samples = [s for s in self.rolling_samples if s[0] >= cutoff]

            if not self.rolling_samples:
                return {
                    "n": 0,
                    "min": None,
                    "p10": None,
                    "p50": None,
                    "p90": None,
                    "max": None,
                    "source": self.source
                }

            lags = sorted([s[1] for s in self.rolling_samples])
            n = len(lags)
            min_val = lags[0]
            max_val = lags[-1]
            p10 = lags[min(int(n * 0.10), n - 1)]
            p50 = lags[min(int(n * 0.50), n - 1)]
            p90 = lags[min(int(n * 0.90), n - 1)]

            return {
                "n": n,
                "min": round(min_val, 3),
                "p10": round(p10, 3),
                "p50": round(p50, 3),
                "p90": round(p90, 3),
                "max": round(max_val, 3),
                "source": self.source
            }

    def run(self):
        log(f"[HeadTimingTracker] Started. Has websockets library: {HAS_WEBSOCKETS}")
        # Initial host clock sync recording
        self.record_host_clock_sync()

        if HAS_WEBSOCKETS:
            try:
                asyncio.run(self._ws_loop())
                return
            except Exception as e:
                log(f"[HeadTimingTracker] WebSocket runner exited: {e}, falling back to HTTP polling", "WARN")

        # Fallback to HTTP polling if websockets is unavailable or permanently failed
        self._http_poll_loop()

    async def _ws_loop(self):
        backoff = 1.0
        continuous_failures = 0

        while self.running:
            if self.request_count >= self.max_daily_requests:
                write_alert("HEAD_TIMING_BUDGET_REACHED", f"Head timing requests reached daily limit {self.max_daily_requests}")
                break

            try:
                log(f"[HeadTimingTracker] Connecting to WebSocket {self.ws_url}...")
                async with websockets.connect(self.ws_url, ping_interval=20, ping_timeout=10) as ws:
                    sub_req = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "eth_subscribe", "params": ["newHeads"]})
                    await ws.send(sub_req)
                    self.request_count += 1
                    sub_resp = await ws.recv()
                    log(f"[HeadTimingTracker] Subscribed to newHeads via WS: {sub_resp[:80]}")

                    backoff = 1.0
                    continuous_failures = 0

                    async for raw_msg in ws:
                        arrival_ns = time.time_ns()
                        if not self.running:
                            break

                        try:
                            msg = json.loads(raw_msg)
                            header = msg.get("params", {}).get("result", {})
                            if "number" in header and "timestamp" in header:
                                b_num = int(header["number"], 16)
                                b_ts = int(header["timestamp"], 16)
                                self.process_header(b_num, b_ts, arrival_ns, source="ws")
                        except Exception as parse_err:
                            log(f"[HeadTimingTracker] Error parsing header message: {parse_err}", "WARN")

            except Exception as conn_err:
                continuous_failures += 1
                msg = f"WebSocket connection error ({continuous_failures} continuous failures): {conn_err}"
                log(f"[HeadTimingTracker] {msg}", "WARN")
                if continuous_failures >= 3:
                    write_alert("HEAD_TIMING_WS_FAILURE", msg, {"continuous_failures": continuous_failures})

                await asyncio.sleep(min(backoff, 60.0))
                backoff = min(backoff * 2.0, 60.0)

    def _http_poll_loop(self):
        """25ms HTTP polling fallback."""
        log(f"[HeadTimingTracker] Running 25ms HTTP polling loop on {self.http_url}...")
        last_num = -1

        while self.running:
            if self.request_count >= self.max_daily_requests:
                write_alert("HEAD_TIMING_BUDGET_REACHED", f"Head timing requests reached daily limit {self.max_daily_requests}")
                break

            time.sleep(0.025)
            try:
                self.request_count += 1
                body = json.dumps({"jsonrpc": "2.0", "id": 101, "method": "eth_blockNumber", "params": []}).encode()
                req = urllib.request.Request(self.http_url, body, {"Content-Type": "application/json"})
                with urllib.request.urlopen(req, timeout=3.0) as resp:
                    data = json.loads(resp.read().decode())
                current_num = int(data["result"], 16)

                if current_num > last_num:
                    arrival_ns = time.time_ns()
                    last_num = current_num
                    # Fetch header
                    self.request_count += 1
                    b_body = json.dumps({"jsonrpc": "2.0", "id": 102, "method": "eth_getBlockByNumber", "params": [hex(current_num), False]}).encode()
                    b_req = urllib.request.Request(self.http_url, b_body, {"Content-Type": "application/json"})
                    with urllib.request.urlopen(b_req, timeout=3.0) as resp:
                        b_data = json.loads(resp.read().decode())["result"]
                    b_ts = int(b_data["timestamp"], 16)
                    self.process_header(current_num, b_ts, arrival_ns, source="poll")

            except Exception as e:
                time.sleep(0.5)


# ==============================================================================
# 2. ForwardLiquidationCapture
# ==============================================================================

class ForwardLiquidationCapture:
    """Scans Morpho Liquidate events across all markets every 30 seconds.
    Writes forward_events.jsonl.
    When head >= N + 15, captures block boundary window [N-30, N+10] with debug_traceBlockByNumber,
    eth_getBlockByNumber (full transactions), and transaction receipts, compressed into forward_windows/<N>_<tx10>.json.gz.
    Reconciles with predictions.jsonl to verify lead_seconds.
    """
    def __init__(self, rpc_client: RpcClient, output_dir: str = HERE):
        self.rpc = rpc_client
        self.output_dir = output_dir
        self.windows_dir = FORWARD_WINDOWS_DIR
        os.makedirs(self.windows_dir, exist_ok=True)

        self.last_scanned_block = 0
        self.last_scan_ts = 0.0
        self.seen_txs: Set[str] = set()
        self.pending_captures: List[Dict[str, Any]] = []  # List of target events waiting for head >= N + 15
        self.completed_captures: Set[str] = set()

        self._load_existing_events()

    def _load_existing_events(self):
        """Loads seen txs from forward_events.jsonl if present."""
        if os.path.exists(FORWARD_EVENTS_FILE):
            try:
                with open(FORWARD_EVENTS_FILE, "r", encoding="utf-8") as f:
                    for line in f:
                        if line.strip():
                            record = json.loads(line)
                            tx = record.get("tx")
                            if tx:
                                self.seen_txs.add(tx.lower())
                                if "block_N" in record:
                                    self.last_scanned_block = max(self.last_scanned_block, record["block_N"])
                log(f"[ForwardCapture] Loaded {len(self.seen_txs)} existing liquidation events from forward_events.jsonl")
            except Exception as e:
                log(f"Error loading {FORWARD_EVENTS_FILE}: {e}", "WARN")

    def scan_new_blocks(self, current_head: int, active_predictions: Dict[str, Any]):
        """Scans for new Liquidate logs (chunk <= 2000 blocks)."""
        now = time.time()
        if now - self.last_scan_ts < 30.0:
            return
        self.last_scan_ts = now

        if self.last_scanned_block == 0:
            from_block = max(0, current_head - 2000)
        else:
            from_block = self.last_scanned_block + 1

        if from_block > current_head:
            return

        to_block = min(from_block + 1999, current_head)
        log(f"[ForwardCapture] Scanning Liquidate logs in [{from_block}..{to_block}] (head={current_head})...")

        try:
            logs = self.rpc.call("eth_getLogs", [{
                "address": MORPHO,
                "topics": [TOPIC_LIQUIDATE],
                "fromBlock": hex(from_block),
                "toBlock": hex(to_block)
            }])

            for l in logs:
                self._process_single_liquidation_log(l, active_predictions)

            self.last_scanned_block = to_block
        except Exception as e:
            log(f"[ForwardCapture] Error scanning logs: {e}", "WARN")

        # Check pending window captures
        self.process_pending_windows(current_head)

    def _process_single_liquidation_log(self, l: Dict[str, Any], active_predictions: Dict[str, Any]):
        tx_hash = l["transactionHash"].lower()
        if tx_hash in self.seen_txs:
            return
        self.seen_txs.add(tx_hash)

        topics = l.get("topics", [])
        if len(topics) < 4:
            return

        market_id = topics[1].lower()
        caller = ("0x" + topics[2][-40:]).lower()
        borrower = ("0x" + topics[3][-40:]).lower()
        block_n = int(l["blockNumber"], 16)
        log_index = int(l.get("logIndex", "0x0"), 16)

        # Parse data: repaidAssets, repaidShares, seizedAssets, badDebtAssets, badDebtShares
        data_hex = l.get("data", "0x")[2:]
        repaid_assets = int(data_hex[0:64], 16) if len(data_hex) >= 64 else 0
        seized_assets = int(data_hex[128:192], 16) if len(data_hex) >= 192 else 0

        # Query tx receipt and block timestamp
        tx_from = "UNKNOWN"
        tx_to = "UNKNOWN"
        tx_index = 0
        ts_n = 0

        try:
            receipt = self.rpc.call("eth_getTransactionReceipt", [tx_hash])
            if receipt:
                tx_from = receipt.get("from", "UNKNOWN").lower()
                tx_to = receipt.get("to", "UNKNOWN").lower()
                tx_index = int(receipt.get("transactionIndex", "0x0"), 16)
        except Exception as e:
            log(f"Error fetching receipt for tx {tx_hash[:10]}: {e}", "WARN")

        try:
            blk_data = self.rpc.call("eth_getBlockByNumber", [hex(block_n), False])
            ts_n = int(blk_data["timestamp"], 16)
        except Exception:
            ts_n = int(time.time())

        # Match prediction
        pred_key = f"{market_id}_{borrower}"
        prediction = active_predictions.get(pred_key)
        matched = False
        lead_sec = None
        t_star = None

        if prediction:
            matched = True
            t_star = prediction.get("T_star")
            first_seen_ts = prediction.get("first_seen_ts", ts_n)
            lead_sec = ts_n - first_seen_ts

        event_record = {
            "tx": tx_hash,
            "log_index": log_index,
            "block_N": block_n,
            "ts_N": ts_n,
            "market_id": market_id,
            "caller": caller,
            "borrower": borrower,
            "repaidAssets": repaid_assets,
            "seizedAssets": seized_assets,
            "tx_from": tx_from,
            "tx_to": tx_to,
            "tx_index": tx_index,
            "prediction_match": {
                "matched": matched,
                "predicted_T_star": t_star,
                "lead_seconds": lead_sec
            },
            "timestamp_utc": datetime.datetime.now(datetime.timezone.utc).isoformat()
        }

        try:
            with open(FORWARD_EVENTS_FILE, "a", encoding="utf-8") as f:
                f.write(json.dumps(event_record) + "\n")
            log(f"[ForwardCapture] Recorded liquidation event tx={tx_hash[:12]}... Block={block_n} Bor={borrower[:10]}... Lead={lead_sec}s")
        except Exception as e:
            log(f"Error writing forward_events.jsonl: {e}", "ERROR")

        # Queue boundary window capture
        self.pending_captures.append({
            "block_N": block_n,
            "tx_hash": tx_hash,
            "tx_index": tx_index,
            "event_record": event_record
        })

    def process_pending_windows(self, current_head: int):
        """Captures window [N-30, N+10] when head >= N + 15."""
        ready = []
        remaining = []
        for item in self.pending_captures:
            if current_head >= item["block_N"] + 15:
                ready.append(item)
            else:
                remaining.append(item)
        self.pending_captures = remaining

        for item in ready:
            self.capture_boundary_window(item["block_N"], item["tx_hash"], item.get("event_record"))

    def capture_boundary_window(self, block_n: int, tx_hash: str, event_record: Optional[Dict[str, Any]] = None) -> str:
        """Captures blocks [N-30, N+10] including callTraces, full block data, and receipts.
        Saves to forward_windows/<N>_<tx10>.json.gz.
        """
        tx10 = tx_hash[:10]
        out_filename = f"{block_n}_{tx10}.json.gz"
        out_path = os.path.join(self.windows_dir, out_filename)

        if os.path.exists(out_path):
            log(f"[ForwardCapture] Window already exists at {out_path}")
            return out_path

        w_start = max(0, block_n - 30)
        w_end = block_n + 10
        log(f"[ForwardCapture] Capturing window [{w_start}..{w_end}] for target Block {block_n} (tx {tx10})...")

        blocks_data = []
        for b in range(w_start, w_end + 1):
            hex_b = hex(b)

            # 1. Full block
            blk = None
            try:
                blk = self.rpc.call("eth_getBlockByNumber", [hex_b, True])
            except Exception as e:
                log(f"[ForwardCapture] Failed eth_getBlockByNumber({b}): {e}", "WARN")

            # 2. Block receipts
            receipts = None
            try:
                receipts = self.rpc.call("eth_getBlockReceipts", [hex_b])
            except Exception:
                # Fallback to per-transaction receipt if getBlockReceipts is unsupported
                if blk and "transactions" in blk:
                    receipts = []
                    for tx_obj in blk["transactions"]:
                        h = tx_obj.get("hash") if isinstance(tx_obj, dict) else tx_obj
                        if h:
                            try:
                                r = self.rpc.call("eth_getTransactionReceipt", [h])
                                receipts.append(r)
                            except Exception:
                                pass

            # 3. debug_traceBlockByNumber with callTracer
            traces = None
            try:
                traces = self.rpc.call("debug_traceBlockByNumber", [hex_b, {"tracer": "callTracer"}])
            except Exception as e:
                log(f"[ForwardCapture] Failed debug_traceBlockByNumber({b}): {e}", "WARN")

            blocks_data.append({
                "block_number": b,
                "block_data": blk,
                "receipts": receipts,
                "traces": traces
            })

        payload = {
            "target_block_N": block_n,
            "target_tx": tx_hash,
            "target_event": event_record,
            "window_start": w_start,
            "window_end": w_end,
            "total_blocks": len(blocks_data),
            "captured_at_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
            "blocks": blocks_data
        }

        tmp_path = out_path + ".tmp"
        with gzip.open(tmp_path, "wt", encoding="utf-8") as gf:
            json.dump(payload, gf)
        os.replace(tmp_path, out_path)

        gz_size = os.path.getsize(out_path)
        log(f"[ForwardCapture] Successfully saved boundary window to {out_path} ({gz_size} bytes, {len(blocks_data)} blocks)")
        self.completed_captures.add(tx_hash)
        return out_path


# ==============================================================================
# 3. FastLane (Near-Threshold Fast Recheck)
# ==============================================================================

class FastLane:
    """Monitors active, non-dust positions with HR < 1.005 every 2 seconds.
    Emits to fastlane.jsonl strictly on:
    1. FIRST_SEEN_FASTLANE
    2. HR_CROSS_1.0
    3. T_STAR_CHANGED
    """
    def __init__(self, rpc_client: RpcClient, observer: ShadowObserverV3):
        self.rpc = rpc_client
        self.observer = observer
        self.last_check_ts = 0.0
        self.tracked_state: Dict[str, Dict[str, Any]] = {}  # key -> last emitted state

    def check_fastlane_positions(self, current_head: int, current_ts: int):
        now = time.time()
        if now - self.last_check_ts < FASTLANE_CHECK_INTERVAL:
            return
        self.last_check_ts = now

        # Identify candidate positions with HR < 1.005 from observer.active_predictions
        candidates: List[Tuple[str, str, Dict[str, Any]]] = []
        for key, pred_rec in list(self.observer.active_predictions.items()):
            hr = pred_rec.get("health_ratio", 999.0)
            if hr < HR_FASTLANE_THRESHOLD:
                candidates.append((pred_rec["market"], pred_rec["borrower"], pred_rec))

        if not candidates:
            return

        log(f"[FastLane] Fast re-auditing {len(candidates)} near-threshold positions (HR < {HR_FASTLANE_THRESHOLD})...")

        for mid, borrower, prev_rec in candidates:
            mkt_meta = self.observer.market_map.get(mid)
            if not mkt_meta:
                continue

            oracle_addr = mkt_meta["oracle"]
            irm_addr = mkt_meta.get("irm", "0x0000000000000000000000000000000000000000")
            lltv = mkt_meta["lltv"]
            loan_addr = mkt_meta["loan_token"]["address"]
            coll_addr = mkt_meta["collateral_token"]["address"]

            try:
                # 1. Fetch market state
                m_raw = self.rpc.call("eth_call", [{"to": MORPHO, "data": "0x5c60e39a" + mid[2:]}, hex(current_head)])
                if not m_raw or len(m_raw) < 64 * 6 + 2:
                    continue
                m_words = [int(m_raw[2 + k * 64:2 + (k + 1) * 64], 16) for k in range(6)]
                total_supply_assets, total_supply_shares, total_borrow_assets, total_borrow_shares, last_update, fee = m_words

                if total_borrow_shares == 0:
                    continue

                # 2. Fetch oracle price
                p_raw = self.rpc.call("eth_call", [{"to": oracle_addr, "data": "0xa035b1fe"}, hex(current_head)])
                if not p_raw or len(p_raw) < 66:
                    continue
                price_now = int(p_raw, 16)
                if price_now <= 0:
                    continue

                # 3. Fetch borrower position
                pos_calldata = "0x93c52062" + mid[2:] + borrower[2:].rjust(64, "0")
                pos_raw = self.rpc.call("eth_call", [{"to": MORPHO, "data": pos_calldata}, hex(current_head)])
                if not pos_raw or len(pos_raw) < 64 * 3 + 2:
                    continue
                p_words = [int(pos_raw[2 + k * 64:2 + (k + 1) * 64], 16) for k in range(3)]
                supply_shares, borrow_shares, collateral = p_words

                if borrow_shares == 0:
                    key = f"{mid}_{borrower}"
                    if key in self.tracked_state:
                        del self.tracked_state[key]
                    continue

                # Debt and HR
                d_assets = debt(borrow_shares, total_borrow_assets, total_borrow_shares)
                mb_assets = max_borrow(collateral, price_now, lltv)
                hr = (mb_assets / d_assets) if d_assets > 0 else 999.0
                debt_usd = round(d_assets / 1e6, 4)

                # Dust filter check
                seize_estimate = (d_assets * (10 ** 36) // price_now) if price_now > 0 else 0
                if collateral == 0 or d_assets < MIN_DEBT_ASSETS_THRESHOLD or debt_usd < MIN_DEBT_USD_THRESHOLD or seize_estimate == 0:
                    continue

                # Run predict_position
                mkt_snap = MarketSnapshot(
                    market_id=mid,
                    total_supply_assets=total_supply_assets,
                    total_supply_shares=total_supply_shares,
                    total_borrow_assets=total_borrow_assets,
                    total_borrow_shares=total_borrow_shares,
                    last_update=last_update,
                    fee=fee,
                    lltv=lltv,
                    borrow_rate_per_sec=3850000000,
                    loan_token=loan_addr,
                    collateral_token=coll_addr,
                )
                oracle_snap = OracleObservationSnapshot(
                    oracle_address=oracle_addr,
                    last_obs_timestamp=current_ts,
                    price_now=price_now,
                    price_at_S0_minus_1=price_now,
                    price_at_S0=price_now,
                    input_block_number=current_head,
                    input_block_hash="0x0",
                    input_timestamp=current_ts,
                    is_reverted=False,
                    revert_reason=None,
                )
                pos_snap = PositionSnapshot(
                    user=borrower,
                    supply_shares=supply_shares,
                    borrow_shares=borrow_shares,
                    collateral=collateral,
                )

                pred = predict_position(
                    market=mkt_snap,
                    position=pos_snap,
                    oracle=oracle_snap,
                    eval_block_number=current_head,
                    eval_block_hash="0x0",
                    eval_timestamp=current_ts,
                    horizon_seconds=7200,
                )

                key = f"{mid}_{borrower}"
                prev = self.tracked_state.get(key)
                should_emit = False
                event_reason = ""

                predicted_block = (current_head + (pred.T_star - current_ts)) if pred.T_star is not None else None

                if prev is None:
                    should_emit = True
                    event_reason = "FIRST_SEEN_FASTLANE"
                else:
                    prev_hr = prev["health_ratio"]
                    prev_tstar = prev["T_star"]

                    if (prev_hr >= 1.0 and hr < 1.0) or (prev_hr < 1.0 and hr >= 1.0):
                        should_emit = True
                        event_reason = f"HR_CROSS_1.0 ({prev_hr:.4f} -> {hr:.4f})"
                    elif pred.T_star != prev_tstar:
                        should_emit = True
                        event_reason = f"T_STAR_CHANGED ({prev_tstar} -> {pred.T_star})"

                current_state = {
                    "market": mid,
                    "borrower": borrower,
                    "health_ratio": round(hr, 6),
                    "T_star": pred.T_star,
                    "predicted_block": predicted_block,
                    "current_block": current_head,
                    "current_ts": current_ts,
                    "debt_assets": d_assets,
                    "collateral": collateral,
                    "event_reason": event_reason,
                    "timestamp_utc": datetime.datetime.now(datetime.timezone.utc).isoformat()
                }

                self.tracked_state[key] = current_state

                if should_emit:
                    with open(FASTLANE_FILE, "a", encoding="utf-8") as ff:
                        ff.write(json.dumps(current_state) + "\n")
                    log(f"[FASTLANE EMITTED ({event_reason})] Mkt={mid[:10]}... Bor={borrower[:10]}... HR={hr:.4f} T*={pred.T_star}")

            except Exception as e:
                log(f"[FastLane] Error auditing position {borrower[:10]}: {e}", "WARN")


# ==============================================================================
# 4. ShadowObserverV3 Main Observer
# ==============================================================================

class ShadowObserverV3:
    def __init__(self, rpc_client: RpcClient, max_rounds: Optional[int] = None, concurrency: int = DEFAULT_CONCURRENCY):
        self.rpc = rpc_client
        self.max_rounds = max_rounds
        self.running = True

        # Concurrency & guardrail state
        self.target_concurrency = max(1, concurrency)
        self.current_concurrency = self.target_concurrency
        self.max_node_lag_seconds = 0.0
        self.max_node_lag_blocks = 0
        self.audit_lock = threading.Lock()

        self.markets: List[Dict[str, Any]] = []
        self.market_map: Dict[str, Dict[str, Any]] = {}
        self.market_borrowers: Dict[str, Set[str]] = defaultdict(set)

        # Deduplication engine
        self.active_predictions: Dict[str, Dict[str, Any]] = {}
        self.reported_predictions: Dict[str, Dict[str, Any]] = {}

        # Metric 3: HeadTimingTracker (new) & ClockSyncTracker (legacy deprecated)
        self.timing_tracker = HeadTimingTracker(output_dir=HERE)
        self.legacy_clock_tracker = ClockSyncTracker()

        # Forward capture & FastLane
        self.forward_capture = ForwardLiquidationCapture(rpc_client=self.rpc, output_dir=HERE)
        self.fastlane = FastLane(rpc_client=self.rpc, observer=self)

        self.checkpoint: Dict[str, Any] = {}
        self.last_scanned_block = 0
        self.cycles_completed = 0
        self.total_reconciliations = 0
        self.total_predictions_emitted = 0
        self.dust_filtered_count = 0

        # Metric 5 validation tracking
        self.validation_errors: Dict[str, Any] = {
            "early_count": 0,
            "late_count": 0,
            "exact_count": 0,
            "details": []
        }

        # Load configs and checkpoints
        self._load_markets()
        self._load_borrowers()
        self._load_checkpoint()

        # Output watchdog
        watchdog_files = [
            PREDICTIONS_FILE, RECONCILIATIONS_FILE, CLOCK_OFFSETS_FILE,
            CLOCK_SYNC_HOST_FILE, HEAD_TIMING_FILE, FORWARD_EVENTS_FILE,
            FASTLANE_FILE, VALIDATION_FILE, CHECKPOINT_FILE, LOG_FILE
        ]
        self.watchdog = OutputWatchdog(watchdog_files)

    def start_background_threads(self):
        self.timing_tracker.start()
        self.watchdog.start()

    def _load_markets(self):
        if not os.path.exists(MARKETS_CONFIG_FILE):
            raise FileNotFoundError(f"{MARKETS_CONFIG_FILE} not found")
        with open(MARKETS_CONFIG_FILE, "r", encoding="utf-8") as f:
            self.markets = json.load(f)
        for m in self.markets:
            self.market_map[m["market_id"].lower()] = m
        log(f"Loaded {len(self.markets)} markets from {MARKETS_CONFIG_FILE}")

    def _load_borrowers(self):
        if os.path.exists(MARKET_BORROWERS_FILE):
            try:
                with open(MARKET_BORROWERS_FILE, "r", encoding="utf-8") as f:
                    raw = json.load(f)
                    for mid, bors in raw.items():
                        self.market_borrowers[mid.lower()] = set(b.lower() for b in bors)
                log(f"Loaded existing market-borrowers mapping for {len(self.market_borrowers)} markets")
                return
            except Exception as e:
                log(f"Error loading {MARKET_BORROWERS_FILE}: {e}", "WARN")

        initial_list = []
        if os.path.exists(INITIAL_BORROWERS_FILE):
            try:
                with open(INITIAL_BORROWERS_FILE, "r", encoding="utf-8") as f:
                    initial_list = json.load(f)
                log(f"Loaded {len(initial_list)} initial deduplicated borrowers")
            except Exception as e:
                log(f"Error loading {INITIAL_BORROWERS_FILE}: {e}", "WARN")

        wsnet_mid = "0xaa586d26a6fe62d9c0f0948fede6e2130500ac7a655587447e2d4a37e6330589"
        for b in initial_list:
            self.market_borrowers[wsnet_mid].add(b.lower())

        self._save_market_borrowers()

    def _save_market_borrowers(self):
        try:
            dump_data = {mid: sorted(list(bors)) for mid, bors in self.market_borrowers.items()}
            tmp_file = MARKET_BORROWERS_FILE + ".tmp"
            with open(tmp_file, "w", encoding="utf-8") as f:
                json.dump(dump_data, f, indent=2)
            os.replace(tmp_file, MARKET_BORROWERS_FILE)
        except Exception as e:
            log(f"Error saving market borrowers: {e}", "ERROR")

    def _load_checkpoint(self):
        if os.path.exists(CHECKPOINT_FILE):
            try:
                with open(CHECKPOINT_FILE, "r", encoding="utf-8") as f:
                    self.checkpoint = json.load(f)
                self.last_scanned_block = self.checkpoint.get("last_scanned_block", 0)
                self.cycles_completed = self.checkpoint.get("cycles_completed", 0)
                self.total_reconciliations = self.checkpoint.get("total_reconciliations", 0)
                self.total_predictions_emitted = self.checkpoint.get("total_predictions_emitted", 0)
                self.dust_filtered_count = self.checkpoint.get("dust_filtered_count", 0)
                for k, v in self.checkpoint.get("active_predictions", {}).items():
                    self.active_predictions[k] = v
                for k, v in self.checkpoint.get("reported_predictions", {}).items():
                    self.reported_predictions[k] = v
                if "validation_errors" in self.checkpoint:
                    self.validation_errors = self.checkpoint["validation_errors"]
                log(f"Resumed checkpoint: cycle={self.cycles_completed}, last_scanned_block={self.last_scanned_block}, active={len(self.active_predictions)}, reported={len(self.reported_predictions)}")
            except Exception as e:
                log(f"Error loading checkpoint: {e}", "WARN")

    def _save_checkpoint(self, current_block: int):
        self.last_scanned_block = current_block
        self.checkpoint = {
            "observer_version": "v3.2_shadow",
            "last_scanned_block": self.last_scanned_block,
            "cycles_completed": self.cycles_completed,
            "total_reconciliations": self.total_reconciliations,
            "total_predictions_emitted": self.total_predictions_emitted,
            "dust_filtered_count": self.dust_filtered_count,
            "daily_rpc_calls": self.rpc.daily_calls,
            "total_rpc_calls": self.rpc.total_calls,
            "active_predictions_count": len(self.active_predictions),
            "reported_predictions_count": len(self.reported_predictions),
            "active_predictions": self.active_predictions,
            "reported_predictions": self.reported_predictions,
            "head_timing_stats": self.timing_tracker.get_stats(),
            "legacy_clock_sync_stats": self.legacy_clock_tracker.get_stats(),
            "validation_errors": self.validation_errors,
            "concurrency": self.current_concurrency,
            "target_concurrency": self.target_concurrency,
            "max_node_lag_seconds": round(self.max_node_lag_seconds, 3),
            "max_node_lag_blocks": self.max_node_lag_blocks,
            "updated_utc": datetime.datetime.now(datetime.timezone.utc).isoformat()
        }
        try:
            tmp_file = CHECKPOINT_FILE + ".tmp"
            with open(tmp_file, "w", encoding="utf-8") as f:
                json.dump(self.checkpoint, f, indent=2)
            os.replace(tmp_file, CHECKPOINT_FILE)
        except Exception as e:
            log(f"Error saving checkpoint: {e}", "ERROR")

    def check_node_health(self) -> Tuple[int, int]:
        """Verifies node health and node lag with backoff guardrail.
        When head lag behind wall clock > 50 blocks (~5s), drops concurrency to 1,
        sleeps 5s, writes alert to alerts.jsonl, and re-checks until head catches up,
        then automatically restores target concurrency.
        """
        retry_delay = 5.0
        while self.running:
            try:
                arrival_ts = time.time()
                block_hex = self.rpc.call("eth_blockNumber", [])
                head_num = int(block_hex, 16)
                block_data = self.rpc.call("eth_getBlockByNumber", [hex(head_num), False])
                head_ts = int(block_data["timestamp"], 16)

                # Record legacy Metric 3 (Deprecated)
                self.legacy_clock_tracker.record_block(head_num, head_ts, arrival_ts)

                # Node Lag check
                now_ts = arrival_ts
                lag_seconds = max(0.0, now_ts - head_ts)
                lag_blocks = int(round(lag_seconds * 10.0))  # ~10 blocks/sec on RH

                if lag_seconds > self.max_node_lag_seconds:
                    self.max_node_lag_seconds = lag_seconds
                if lag_blocks > self.max_node_lag_blocks:
                    self.max_node_lag_blocks = lag_blocks

                if lag_seconds > MAX_NODE_LAG_SECONDS:  # > 50 blocks (~5s)
                    self.current_concurrency = 1
                    write_alert(
                        "NODE_LAG_BEHIND",
                        f"Node head lag behind clock > 50 blocks: {lag_seconds:.2f}s (~{lag_blocks} blocks) > {MAX_NODE_LAG_SECONDS}s. Backing off concurrency to 1.",
                        {
                            "head_block": head_num,
                            "head_timestamp": head_ts,
                            "lag_seconds": round(lag_seconds, 3),
                            "lag_blocks": lag_blocks,
                            "concurrency": 1
                        }
                    )
                    time.sleep(5.0)
                    continue

                # Recover concurrency if previously backed off
                if self.current_concurrency != self.target_concurrency:
                    log(f"Node head caught up (lag={lag_seconds:.2f}s <= {MAX_NODE_LAG_SECONDS}s). Restoring concurrency to {self.target_concurrency}.", "INFO")
                    self.current_concurrency = self.target_concurrency

                return head_num, head_ts

            except BudgetExceededError:
                raise
            except Exception as e:
                log(f"Node connection check error: {e}", "WARN")
                if self.rpc.continuous_errors >= MAX_CONTINUOUS_ERRORS:
                    write_alert("CONTINUOUS_RPC_FAILURES", f"Continuous RPC failures >= {MAX_CONTINUOUS_ERRORS}")
                    time.sleep(30.0)
                else:
                    time.sleep(retry_delay)

    def scan_recent_events(self, from_block: int, to_block: int):
        """Scans Borrow and Liquidate logs to dynamically register new borrowers and reconcile liquidations."""
        if from_block > to_block:
            return

        CHUNK = 50_000
        cur = from_block
        while cur <= to_block and self.running:
            end = min(cur + CHUNK - 1, to_block)
            log(f"Scanning events in [{cur}..{end}]...")
            try:
                # 1. Borrow events
                b_logs = self.rpc.call("eth_getLogs", [{
                    "address": MORPHO,
                    "topics": [TOPIC_BORROW],
                    "fromBlock": hex(cur),
                    "toBlock": hex(end)
                }])
                new_borrowers_count = 0
                for l in b_logs:
                    topics = l.get("topics", [])
                    if len(topics) > 3:
                        mid = topics[1].lower()
                        borrower = ("0x" + topics[3][-40:]).lower()
                        if borrower not in self.market_borrowers[mid]:
                            self.market_borrowers[mid].add(borrower)
                            new_borrowers_count += 1
                if new_borrowers_count > 0:
                    log(f"Discovered {new_borrowers_count} new borrower positions from Borrow events")
                    self._save_market_borrowers()

                # 2. Liquidate events (for backward-compatible reconciliation)
                liq_logs = self.rpc.call("eth_getLogs", [{
                    "address": MORPHO,
                    "topics": [TOPIC_LIQUIDATE],
                    "fromBlock": hex(cur),
                    "toBlock": hex(end)
                }])
                for l in liq_logs:
                    self._process_liquidation_log(l)

            except Exception as e:
                log(f"Error querying logs in [{cur}..{end}]: {e}", "WARN")

            cur = end + 1

    def _process_liquidation_log(self, log_entry: Dict[str, Any]):
        topics = log_entry.get("topics", [])
        if len(topics) < 4:
            return

        mid = topics[1].lower()
        winner = ("0x" + topics[2][-40:]).lower()
        borrower = ("0x" + topics[3][-40:]).lower()
        actual_block = int(log_entry["blockNumber"], 16)
        tx_hash = log_entry["transactionHash"]
        tx_index = int(log_entry.get("transactionIndex", "0x1"), 16)

        actual_ts = 0
        try:
            blk_data = self.rpc.call("eth_getBlockByNumber", [hex(actual_block), False])
            actual_ts = int(blk_data["timestamp"], 16)
        except Exception:
            actual_ts = int(time.time())

        pred_key = f"{mid}_{borrower}"
        prediction = self.active_predictions.get(pred_key)

        reconciliation_entry = {
            "timestamp_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
            "market": mid,
            "borrower": borrower,
            "actual_block": actual_block,
            "actual_tx": tx_hash,
            "winner_caller": winner,
            "winner_tx_index": tx_index,
            "actual_liquidation_ts": actual_ts,
        }

        if prediction:
            first_seen_block = prediction.get("first_seen_block", actual_block)
            first_seen_ts = prediction.get("first_seen_ts", actual_ts)
            predicted_T_star = prediction.get("T_star")
            predicted_block = prediction.get("predicted_block")

            lead_blocks = actual_block - first_seen_block
            lead_seconds = actual_ts - first_seen_ts
            delta_t_seconds = (actual_ts - predicted_T_star) if predicted_T_star is not None else None

            reconciliation_entry["matched_prediction"] = True
            reconciliation_entry["predicted_T_star"] = predicted_T_star
            reconciliation_entry["predicted_block"] = predicted_block
            reconciliation_entry["first_seen_block"] = first_seen_block
            reconciliation_entry["first_seen_ts"] = first_seen_ts
            reconciliation_entry["lead_blocks"] = lead_blocks
            reconciliation_entry["lead_seconds"] = lead_seconds
            reconciliation_entry["delta_t_seconds"] = delta_t_seconds
            reconciliation_entry["health_ratio_at_pred"] = prediction.get("health_ratio")

            if predicted_block is not None:
                delta_b = actual_block - predicted_block
                reconciliation_entry["delta_b_blocks"] = delta_b
                self._record_metric5_error(borrower, mid, predicted_block, actual_block, delta_b, "ONCHAIN_LIQUIDATION_EVENT")

            log(f"[RECONCILE] Matched liquidation! Mkt={mid[:10]}... Bor={borrower[:10]}... Lead={lead_blocks} blocks, deltaT={delta_t_seconds}s, WinnerTxIndex={tx_index}")
        else:
            reconciliation_entry["matched_prediction"] = False
            reconciliation_entry["note"] = "No active prediction prior to liquidation"

        try:
            with open(RECONCILIATIONS_FILE, "a", encoding="utf-8") as rf:
                rf.write(json.dumps(reconciliation_entry) + "\n")
            self.total_reconciliations += 1
        except Exception as e:
            log(f"Error writing reconciliation: {e}", "ERROR")

    def _record_metric5_error(self, borrower: str, mid: str, predicted_b: int, actual_b: int, delta_b: int, source: str):
        category = "EXACT"
        if delta_b < 0:
            category = "LATE"
            self.validation_errors["late_count"] += 1
        elif delta_b > 0:
            category = "EARLY"
            self.validation_errors["early_count"] += 1
        else:
            self.validation_errors["exact_count"] += 1

        entry = {
            "timestamp_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
            "borrower": borrower,
            "market": mid,
            "predicted_block": predicted_b,
            "actual_first_liquidatable_block": actual_b,
            "delta_b_blocks": delta_b,
            "category": category,
            "source": source
        }
        self.validation_errors["details"].append(entry)
        if len(self.validation_errors["details"]) > 200:
            self.validation_errors["details"].pop(0)

        try:
            with open(VALIDATION_FILE, "a", encoding="utf-8") as vf:
                vf.write(json.dumps(entry) + "\n")
        except Exception:
            pass

    def check_morpho_liquidate_read_only(
        self, loan: str, coll: str, oracle: str, irm: str, lltv: int,
        borrower: str, head_num: int
    ) -> Tuple[bool, str]:
        calldata = build_liquidate_calldata(
            loan=loan, coll=coll, oracle=oracle, irm=irm, lltv=lltv,
            borrower=borrower, seized_assets=0, repaid_shares=1
        )
        try:
            res = self.rpc.call("eth_call", [{"to": MORPHO, "data": calldata}, hex(head_num)])
            return True, "CALL_SUCCESS_NO_REVERT"
        except Exception as e:
            err_msg = str(e)
            if "position is healthy" in err_msg:
                return False, "POSITION_HEALTHY"
            return True, f"UNHEALTHY_REVERT_{err_msg[:60]}"

    def run_cycle(self, cycle_idx: int) -> Dict[str, Any]:
        """Executes one round of full-market observation, prediction, benchmarking, and deduplicated reporting.
        v3.2: Concurrent position audits via ThreadPoolExecutor with JSON-RPC batching.
        """
        self.rpc.reset_cycle_calls()
        head_num, head_ts = self.check_node_health()
        cycle_start_ts = time.time()

        # Incremental event scanning
        if self.last_scanned_block == 0:
            scan_from = max(0, head_num - 20_000)
        else:
            scan_from = self.last_scanned_block + 1

        if scan_from <= head_num:
            self.scan_recent_events(scan_from, head_num)

        # Forward capture check
        self.forward_capture.scan_new_blocks(head_num, self.active_predictions)

        # FastLane check (2s interval in v3.2)
        self.fastlane.check_fastlane_positions(head_num, head_ts)

        log(f"=== Starting Cycle {cycle_idx} at Block {head_num} (ts: {head_ts}) [Concurrency={self.current_concurrency}] ===")

        # Step 1: Query Market States for all markets using JSON-RPC batch (<= 50 calls per batch chunk)
        mkt_calls = [("eth_call", [{"to": MORPHO, "data": "0x5c60e39a" + m["market_id"][2:]}, hex(head_num)]) for m in self.markets]
        mkt_results = self.rpc.batch_call(mkt_calls)

        active_markets: List[Dict[str, Any]] = []
        for m, m_raw in zip(self.markets, mkt_results):
            if not m_raw or len(m_raw) < 64 * 6 + 2:
                continue
            m_words = [int(m_raw[2 + k * 64:2 + (k + 1) * 64], 16) for k in range(6)]
            total_supply_assets, total_supply_shares, total_borrow_assets, total_borrow_shares, last_update, fee = m_words
            if total_borrow_shares == 0:
                continue
            active_markets.append({
                "m": m,
                "mid": m["market_id"].lower(),
                "total_supply_assets": total_supply_assets,
                "total_supply_shares": total_supply_shares,
                "total_borrow_assets": total_borrow_assets,
                "total_borrow_shares": total_borrow_shares,
                "last_update": last_update,
                "fee": fee
            })

        # Step 2: Query Oracle Prices for active markets using JSON-RPC batch
        oracle_calls = [("eth_call", [{"to": item["m"]["oracle"], "data": "0xa035b1fe"}, hex(head_num)]) for item in active_markets]
        oracle_results = self.rpc.batch_call(oracle_calls)

        # Step 3: Build MarketSnapshot & OracleObservationSnapshot for each active market
        ready_markets: Dict[str, Dict[str, Any]] = {}
        for item, p_raw in zip(active_markets, oracle_results):
            m = item["m"]
            mid = item["mid"]
            oracle_addr = m["oracle"]
            irm_addr = m.get("irm", "0x0000000000000000000000000000000000000000")
            lltv = m["lltv"]
            loan_sym = m["loan_token"].get("symbol", "LOAN")
            coll_sym = m["collateral_token"].get("symbol", "COLL")
            loan_addr = m["loan_token"]["address"]
            coll_addr = m["collateral_token"]["address"]

            price_now = 0
            oracle_reverted = False
            revert_reason = None
            if p_raw and len(p_raw) >= 66:
                try:
                    price_now = int(p_raw, 16)
                except Exception as e:
                    oracle_reverted = True
                    revert_reason = str(e)
            else:
                oracle_reverted = True
                revert_reason = "Empty or short oracle response"

            if oracle_reverted or price_now <= 0:
                continue

            last_obs = head_ts
            S0 = head_ts + PERIOD
            price_s0_m1 = price_now
            price_s0 = price_now

            borrow_rate = 3850000000
            mkt_snap = MarketSnapshot(
                market_id=mid,
                total_supply_assets=item["total_supply_assets"],
                total_supply_shares=item["total_supply_shares"],
                total_borrow_assets=item["total_borrow_assets"],
                total_borrow_shares=item["total_borrow_shares"],
                last_update=item["last_update"],
                fee=item["fee"],
                lltv=lltv,
                borrow_rate_per_sec=borrow_rate,
                loan_token=loan_addr,
                collateral_token=coll_addr,
            )
            oracle_snap = OracleObservationSnapshot(
                oracle_address=oracle_addr,
                last_obs_timestamp=last_obs,
                price_now=price_now,
                price_at_S0_minus_1=price_s0_m1,
                price_at_S0=price_s0,
                input_block_number=head_num,
                input_block_hash="0x0",
                input_timestamp=head_ts,
                is_reverted=oracle_reverted,
                revert_reason=revert_reason,
            )

            ready_markets[mid] = {
                "m": m,
                "mid": mid,
                "mkt_snap": mkt_snap,
                "oracle_snap": oracle_snap,
                "price_now": price_now,
                "total_borrow_assets": item["total_borrow_assets"],
                "total_borrow_shares": item["total_borrow_shares"],
                "lltv": lltv,
                "loan_sym": loan_sym,
                "coll_sym": coll_sym,
                "loan_addr": loan_addr,
                "coll_addr": coll_addr,
                "oracle_addr": oracle_addr,
                "irm_addr": irm_addr
            }

        # Step 4: Collect all candidate position audit tasks
        all_tasks: List[Dict[str, Any]] = []
        for mid, m_info in ready_markets.items():
            candidate_borrowers = self.market_borrowers.get(mid, set())
            for borrower in candidate_borrowers:
                task = dict(m_info)
                task["borrower"] = borrower
                all_tasks.append(task)

        # Step 5: Chunk tasks into batches of <= MAX_BATCH_SIZE (50) and execute concurrently
        concurrency = max(1, self.current_concurrency)
        if concurrency <= 1:
            chunk_size = MAX_BATCH_SIZE
        else:
            chunk_size = min(MAX_BATCH_SIZE, max(1, math.ceil(len(all_tasks) / concurrency)))

        task_chunks = [all_tasks[i:i + chunk_size] for i in range(0, len(all_tasks), chunk_size)] if all_tasks else []

        active_positions_found = 0
        dust_filtered_this_cycle = 0
        predictions_emitted_this_cycle = 0

        def _audit_task_chunk(chunk: List[Dict[str, Any]]) -> Dict[str, int]:
            if not chunk or not self.running:
                return {"active": 0, "dust": 0, "emitted": 0}

            calls = [
                ("eth_call", [{"to": MORPHO, "data": "0x93c52062" + t["mid"][2:] + t["borrower"][2:].rjust(64, "0")}, hex(head_num)])
                for t in chunk
            ]
            pos_results = self.rpc.batch_call(calls)

            chunk_active = 0
            chunk_dust = 0
            chunk_emitted = 0

            for t, pos_raw in zip(chunk, pos_results):
                if not self.running:
                    break
                if not pos_raw or len(pos_raw) < 64 * 3 + 2:
                    continue

                p_words = [int(pos_raw[2 + k * 64:2 + (k + 1) * 64], 16) for k in range(3)]
                supply_shares, borrow_shares, collateral = p_words

                if borrow_shares == 0:
                    continue

                d_assets = debt(borrow_shares, t["total_borrow_assets"], t["total_borrow_shares"])
                mb_assets = max_borrow(collateral, t["price_now"], t["lltv"])
                hr = (mb_assets / d_assets) if d_assets > 0 else 999.0
                debt_usd = round(d_assets / 1e6, 4)

                # Dust filtering (4-fold gate)
                seize_estimate = (d_assets * (10 ** 36) // t["price_now"]) if t["price_now"] > 0 else 0
                if collateral == 0 or d_assets < MIN_DEBT_ASSETS_THRESHOLD or debt_usd < MIN_DEBT_USD_THRESHOLD or seize_estimate == 0:
                    chunk_dust += 1
                    continue

                chunk_active += 1

                # Prediction triggering (HR < 1.02)
                if hr < HR_ALERT_THRESHOLD:
                    pos_snap = PositionSnapshot(
                        user=t["borrower"],
                        supply_shares=supply_shares,
                        borrow_shares=borrow_shares,
                        collateral=collateral,
                    )

                    # Timing Metric 4
                    t_pred_start = time.time()
                    pred = predict_position(
                        market=t["mkt_snap"],
                        position=pos_snap,
                        oracle=t["oracle_snap"],
                        eval_block_number=head_num,
                        eval_block_hash="0x0",
                        eval_timestamp=head_ts,
                        horizon_seconds=7200,
                    )
                    t_pred_done = time.time()

                    # Benchmark calldata construction strictly for timing (then discard)
                    t_calldata_start = time.time()
                    sample_calldata = build_liquidate_calldata(
                        loan=t["loan_addr"], coll=t["coll_addr"], oracle=t["oracle_addr"], irm=t["irm_addr"], lltv=t["lltv"],
                        borrower=t["borrower"], seized_assets=0, repaid_shares=borrow_shares
                    )
                    t_calldata_done = time.time()
                    calldata_build_latency_ms = (t_calldata_done - t_calldata_start) * 1000.0
                    del sample_calldata

                    lead_margin_pred = (pred.T_star - head_ts) if pred.T_star is not None else None
                    lead_margin_calldata = (pred.T_star - int(t_calldata_done)) if pred.T_star is not None else None
                    planned_submit_ts = (pred.T_star - 0.2) if pred.T_star is not None else None

                    # Metric 5 validation
                    is_liq_morpho, morpho_reason = self.check_morpho_liquidate_read_only(
                        loan=t["loan_addr"], coll=t["coll_addr"], oracle=t["oracle_addr"], irm=t["irm_addr"], lltv=t["lltv"],
                        borrower=t["borrower"], head_num=head_num
                    )

                    pred_key = f"{t['mid']}_{t['borrower']}"

                    with self.audit_lock:
                        existing_pred = self.active_predictions.get(pred_key)
                        first_seen_utc = existing_pred["first_seen_utc"] if existing_pred else datetime.datetime.now(datetime.timezone.utc).isoformat()
                        first_seen_block = existing_pred["first_seen_block"] if existing_pred else head_num
                        first_seen_ts = existing_pred.get("first_seen_ts", head_ts) if existing_pred else head_ts

                        predicted_block = None
                        if pred.T_star is not None:
                            time_to_liq = pred.T_star - head_ts
                            predicted_block = head_num + time_to_liq

                        confidence_val = pred.uncertainty.get("confidence_level") if (pred and pred.uncertainty) else "unknown"

                        prediction_record = {
                            "borrower": t["borrower"],
                            "market": t["mid"],
                            "loan_symbol": t["loan_sym"],
                            "collateral_symbol": t["coll_sym"],
                            "health_ratio": round(hr, 6),
                            "T_star": pred.T_star,
                            "predicted_block": predicted_block,
                            "first_seen_utc": first_seen_utc,
                            "first_seen_block": first_seen_block,
                            "first_seen_ts": first_seen_ts,
                            "current_block": head_num,
                            "current_ts": head_ts,
                            "trigger_kind": pred.trigger_kind,
                            "time_to_liq_seconds": pred.time_to_liq_seconds,
                            "debt_assets": d_assets,
                            "debt_usd": debt_usd,
                            "collateral": collateral,
                            "confidence": confidence_val,
                            "readiness": {
                                "t_pred_latency_ms": round((t_pred_done - t_pred_start) * 1000, 3),
                                "calldata_build_latency_ms": round(calldata_build_latency_ms, 3),
                                "planned_submission_ts": planned_submit_ts,
                                "lead_margin_seconds": lead_margin_pred,
                                "lead_margin_calldata_seconds": lead_margin_calldata,
                            },
                            "morpho_eth_call_validation": {
                                "is_liquidatable_now": is_liq_morpho,
                                "morpho_result": morpho_reason,
                                "checked_at_block": head_num
                            }
                        }

                        if is_liq_morpho and (not existing_pred or not existing_pred.get("first_liquidatable_detected")):
                            prediction_record["first_liquidatable_detected"] = True
                            prediction_record["first_liquidatable_block"] = head_num
                            if predicted_block is not None:
                                delta_b = head_num - predicted_block
                                self._record_metric5_error(t["borrower"], t["mid"], predicted_block, head_num, delta_b, "MORPHO_ETH_CALL")

                        # Deduplication Logic
                        last_reported = self.reported_predictions.get(pred_key)
                        should_emit = False
                        emit_reason = "FIRST_SEEN"

                        if last_reported is None:
                            should_emit = True
                            emit_reason = "FIRST_SEEN"
                        else:
                            last_kind = last_reported.get("trigger_kind")
                            last_tstar = last_reported.get("T_star")
                            last_pblock = last_reported.get("predicted_block")
                            last_hr = last_reported.get("health_ratio", 999.0)

                            if pred.trigger_kind != last_kind:
                                should_emit = True
                                emit_reason = f"TRIGGER_KIND_CHANGED ({last_kind} -> {pred.trigger_kind})"
                            elif pred.T_star != last_tstar:
                                should_emit = True
                                emit_reason = f"T_STAR_CHANGED ({last_tstar} -> {pred.T_star})"
                            elif predicted_block != last_pblock:
                                should_emit = True
                                emit_reason = f"PREDICTED_BLOCK_CHANGED ({last_pblock} -> {predicted_block})"
                            elif (last_hr >= 1.0 and hr < 1.0) or (last_hr < 1.0 and hr >= 1.0):
                                should_emit = True
                                emit_reason = f"HR_CROSS_THRESHOLD ({last_hr} -> {hr})"

                        self.active_predictions[pred_key] = prediction_record

                        if should_emit:
                            prediction_record["emit_reason"] = emit_reason
                            with open(PREDICTIONS_FILE, "a", encoding="utf-8") as pf:
                                pf.write(json.dumps(prediction_record) + "\n")
                            self.reported_predictions[pred_key] = prediction_record
                            chunk_emitted += 1
                            self.total_predictions_emitted += 1
                            log(f"[PREDICTION EMITTED ({emit_reason})] Mkt={t['coll_sym']} Bor={t['borrower'][:10]}... HR={hr:.4f} T*={pred.T_star} PredBlock={predicted_block} Trigger={pred.trigger_kind}")

            return {"active": chunk_active, "dust": chunk_dust, "emitted": chunk_emitted}

        if task_chunks:
            with concurrent.futures.ThreadPoolExecutor(max_workers=concurrency) as executor:
                futures = [executor.submit(_audit_task_chunk, chunk) for chunk in task_chunks]
                for fut in concurrent.futures.as_completed(futures):
                    try:
                        res = fut.result()
                        active_positions_found += res["active"]
                        dust_filtered_this_cycle += res["dust"]
                        predictions_emitted_this_cycle += res["emitted"]
                    except Exception as e:
                        log(f"Error executing position audit chunk: {e}", "WARN")

        self.dust_filtered_count += dust_filtered_this_cycle
        self.cycles_completed += 1
        self._save_checkpoint(head_num)

        cycle_duration = time.time() - cycle_start_ts

        # Retrieve new HeadTimingTracker stats and legacy stats
        head_stats = self.timing_tracker.get_stats()
        legacy_clock_stats = self.legacy_clock_tracker.get_stats()

        summary = {
            "cycle": cycle_idx,
            "block_number": head_num,
            "timestamp": head_ts,
            "active_positions_checked": active_positions_found,
            "dust_filtered_this_cycle": dust_filtered_this_cycle,
            "total_dust_filtered": self.dust_filtered_count,
            "predictions_emitted_this_cycle": predictions_emitted_this_cycle,
            "total_predictions_emitted": self.total_predictions_emitted,
            "total_active_predictions": len(self.active_predictions),
            "head_timing_stats": head_stats,
            "legacy_clock_stats": legacy_clock_stats,
            "rpc_calls_in_cycle": self.rpc.cycle_calls,
            "daily_rpc_calls": self.rpc.daily_calls,
            "total_rpc_calls": self.rpc.total_calls,
            "concurrency": self.current_concurrency,
            "max_node_lag_seconds": round(self.max_node_lag_seconds, 3),
            "max_node_lag_blocks": self.max_node_lag_blocks,
            "cycle_duration_seconds": round(cycle_duration, 3),
            "timestamp_utc": datetime.datetime.now(datetime.timezone.utc).isoformat()
        }
        log(f"=== Cycle {cycle_idx} Finished in {cycle_duration:.2f}s: {active_positions_found} audited, {dust_filtered_this_cycle} dust filtered, {predictions_emitted_this_cycle} emitted. HeadTiming P50={head_stats['p50']}ms (n={head_stats['n']}, src={head_stats['source']}), Concurrency={self.current_concurrency}, Cycle RPC: {self.rpc.cycle_calls}, Daily RPC: {self.rpc.daily_calls}, Total RPC: {self.rpc.total_calls}, MaxNodeLag: {self.max_node_lag_seconds:.2f}s (~{self.max_node_lag_blocks} blocks) ===")
        return summary

    def run(self):
        log("=== Starting RH Morpho Shadow Observer v3.2 ===")
        log(f"Config: markets={len(self.markets)}, max_rounds={self.max_rounds}, concurrency={self.target_concurrency}, zero_budget_limit=True")
        self.start_background_threads()

        cycle_idx = self.cycles_completed
        while self.running:
            cycle_idx += 1
            try:
                self.run_cycle(cycle_idx)
            except Exception as e:
                log(f"Unhandled error in cycle {cycle_idx}: {e}", "ERROR")
                time.sleep(1.0)

            if self.max_rounds and cycle_idx >= self.max_rounds:
                log(f"Reached requested max rounds ({self.max_rounds}). Observer exiting cleanly.")
                break

            time.sleep(CYCLE_SLEEP_SEC)

    def stop_with_reason(self, reason: str):
        self.running = False
        self.timing_tracker.stop()
        self.watchdog.stop()

        try:
            tmp_stop = STOP_FILE + ".tmp"
            with open(tmp_stop, "w", encoding="utf-8") as sf:
                sf.write(f"STOP_REASON: {reason}\n")
                sf.write(f"TIMESTAMP_UTC: {datetime.datetime.now(datetime.timezone.utc).isoformat()}\n")
                sf.write(f"DAILY_RPC_CALLS: {self.rpc.daily_calls}\n")
                sf.write(f"TOTAL_RPC_CALLS: {self.rpc.total_calls}\n")
                sf.write(f"CYCLES_COMPLETED: {self.cycles_completed}\n")
                sf.write(f"DUST_FILTERED_COUNT: {self.dust_filtered_count}\n")
                sf.write(f"TOTAL_PREDICTIONS_EMITTED: {self.total_predictions_emitted}\n")
            os.replace(tmp_stop, STOP_FILE)
            log(f"STOP file atomically written with reason: {reason}")
        except Exception as e:
            log(f"Failed to write STOP file: {e}", "ERROR")


def handle_signals(observer: ShadowObserverV3):
    def _sig_handler(signum, frame):
        sig_name = signal.Signals(signum).name
        log(f"Received signal {sig_name}, cleanly stopping observer...", "WARN")
        observer.stop_with_reason(f"SIGNAL_{sig_name}")
        sys.exit(0)

    signal.signal(signal.SIGINT, _sig_handler)
    signal.signal(signal.SIGTERM, _sig_handler)


def main():
    parser = argparse.ArgumentParser(description="RH Morpho Shadow Observer v3.2")
    parser.add_argument("--rounds", type=int, default=None, help="Number of rounds to execute (default: continuous)")
    parser.add_argument("--concurrency", type=int, default=DEFAULT_CONCURRENCY, help=f"Concurrency workers for position audits (default: {DEFAULT_CONCURRENCY})")
    parser.add_argument("--daemon", action="store_true", help="Run indefinitely as a background daemon (USER ONLY)")
    parser.add_argument("--head-timing-only", action="store_true", help="Run only HeadTimingTracker to benchmark first-of-second arrivals")
    parser.add_argument("--duration", type=int, default=600, help="Duration in seconds for --head-timing-only mode (default: 600)")
    parser.add_argument("--capture-test-block", type=int, default=None, help="Capture boundary window [N-30, N+10] for target block and exit")
    args = parser.parse_args()

    # Verify predict.py integrity at startup
    verify_predict_sha256()

    # Log self sha256 at startup
    self_path = os.path.abspath(__file__)
    self_sha = get_file_sha256(self_path)
    log(f"rh_shadow_observer_v32.py self SHA256: {self_sha}")

    rpc_client = RpcClient(url=RPC_HTTP_URL, min_interval=MIN_RPC_INTERVAL)

    # Mode A: Capture test block boundary window and exit
    if args.capture_test_block is not None:
        target_b = args.capture_test_block
        log(f"=== Running Boundary Window Capture Test for Block {target_b} ===")
        capture = ForwardLiquidationCapture(rpc_client=rpc_client, output_dir=HERE)
        # Search for any liquidation log in target block, or use dummy/tx hash
        tx_hash = "0x50d05609626bb9c2fa7d2d0e19e8618e156a25f4503599ea0d347b16ea398b08"
        try:
            logs = rpc_client.call("eth_getLogs", [{
                "address": MORPHO,
                "topics": [TOPIC_LIQUIDATE],
                "fromBlock": hex(target_b),
                "toBlock": hex(target_b)
            }])
            if logs:
                tx_hash = logs[0]["transactionHash"]
                log(f"Discovered liquidation log in block {target_b}: tx={tx_hash}")
        except Exception as e:
            log(f"Failed to query log for block {target_b}: {e}", "WARN")

        out_path = capture.capture_boundary_window(target_b, tx_hash)
        file_size = os.path.getsize(out_path)
        with gzip.open(out_path, "rt", encoding="utf-8") as f:
            data = json.load(f)
        blocks_count = data.get("total_blocks", len(data.get("blocks", [])))

        # Find target tx index
        target_tx_index = None
        for b_entry in data.get("blocks", []):
            if b_entry["block_number"] == target_b:
                for r in (b_entry.get("receipts") or []):
                    if r.get("transactionHash", "").lower() == tx_hash.lower():
                        target_tx_index = int(r.get("transactionIndex", "0x0"), 16)
                        break

        print(f"CAPTURE_TEST_RESULT: file={out_path} size_bytes={file_size} blocks={blocks_count} tx_index={target_tx_index}", flush=True)
        log(f"CAPTURE_TEST_RESULT: file={out_path} size_bytes={file_size} blocks={blocks_count} tx_index={target_tx_index}")
        sys.exit(0)

    # Mode B: Head Timing Only benchmark
    if args.head_timing_only:
        log(f"=== Running HeadTimingTracker only for {args.duration}s ===")
        tracker = HeadTimingTracker(output_dir=HERE)
        tracker.start()

        start_time = time.time()
        try:
            while time.time() - start_time < args.duration:
                elapsed = int(time.time() - start_time)
                stats = tracker.get_stats()
                print(f"[{elapsed}s / {args.duration}s] Samples={stats['n']}, min={stats['min']}, p10={stats['p10']}, p50={stats['p50']}, p90={stats['p90']}, max={stats['max']}, src={stats['source']}", flush=True)
                time.sleep(10.0)
        except KeyboardInterrupt:
            log("Interrupted by user, stopping tracker...")
        finally:
            tracker.stop()

        final_stats = tracker.get_stats()
        print("\n=== FINAL HEAD TIMING BENCHMARK STATS ===", flush=True)
        print(json.dumps(final_stats, indent=2), flush=True)
        log(f"Final HeadTimingStats: {json.dumps(final_stats)}")
        sys.exit(0)

    # Mode C: Full Shadow Observer (Rounds or Daemon)
    observer = ShadowObserverV3(rpc_client=rpc_client, max_rounds=args.rounds, concurrency=args.concurrency)
    handle_signals(observer)

    try:
        observer.run()
    except Exception as e:
        log(f"Observer crashed: {e}", "FATAL")
        observer.stop_with_reason(f"CRASH_EXCEPTION: {e}")
        raise


if __name__ == "__main__":
    main()
