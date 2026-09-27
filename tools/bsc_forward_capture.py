#!/usr/bin/env python3
"""
BSC Forward Block & Log Capture (R14-BSCFWD).
Captures real-time newly produced blocks and event logs on Binance Smart Chain
using free infrastructure (bsc-rpc.publicnode.com).

Modes:
1. --probe: One-off capability probe (total requests <= 30, per endpoint <= 0.2 req/s).
   Tests WS newHeads & logs subscription, measures block interval (p50/p90), tests HTTP
   single-block wildcard getLogs. Writes reports/BSC_FORWARD_PROBE.json.
2. --run: Continuous forward capture.
   WS subscriptions (newHeads + logs) as primary source.
   Strict block coverage state machine:
     - COVERED_WS: unbroken WS from before to after block.
     - GAP: ws disconnect, subscription rebuilt, or block number jump.
     - COVERED_HTTP_BACKFILL: short gaps (<= max_backfill_blocks) backfilled via HTTP getLogs.
     - Long gaps (> max_backfill_blocks) or failed backfills remain GAP.
   Hourly rolling gzip JSONL segments sealed upon completion; never reopened.
   Atomic status heartbeat written every heartbeat_interval_sec (default 20s, always
   <= 30s) by an INDEPENDENT daemon thread (R15-HBFIX) to reports/
   BSC_FORWARD_CAPTURE_STATUS.json -- decoupled from the main loop so a slow
   discover/http_poll/backfill round can never itself cause a heartbeat-staleness
   false alarm (see the DEFAULT_HEARTBEAT_INTERVAL_SEC comment below).
   Disk guard safety valve halts segment writing when free disk < min_free_gb.
   Zero signing, zero broadcast, zero transaction sending.
   Only Python standard library + pycryptodome.
"""

import os
import sys
import json
import time
import gzip
import ssl
import socket
import select
import signal
import threading
import shutil
import hashlib
import argparse
import faulthandler
from pathlib import Path
from datetime import datetime, timezone
from typing import Dict, Any, List, Optional, Tuple, Set, Callable

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools.bsc_rpc_client import BscRpcClient, AUDIT_LOG_FILE, DATA_RAW_DIR
from tools.probe_pending import send_ws_frame, read_ws_frame, open_ws_connection
from tools.census_incumbents import ALL_TOPICS as CENSUS_ALL_TOPICS
from tools.bsc_event_topics import (
    EVENT_TABLE,
    EVENT_BY_TOPIC,
    EVENT_BY_NAME,
    compute_keccak_topic,
)
from tools.probe_latency import percentile

REPORTS_DIR = ROOT / "reports"
DEFAULT_DATA_DIR = ROOT / "data" / "bsc_forward"
DEFAULT_STATUS_FILE = REPORTS_DIR / "BSC_FORWARD_CAPTURE_STATUS.json"
DEFAULT_PROBE_FILE = REPORTS_DIR / "BSC_FORWARD_PROBE.json"

DEFAULT_ENDPOINT_ALIAS = "bsc-rpc.publicnode.com"
DEFAULT_HTTP_URL = "https://bsc-rpc.publicnode.com"
DEFAULT_WS_URL = "wss://bsc-rpc.publicnode.com"


DEFAULT_MAX_TOPICS_PER_SUB = 3
DEFAULT_MAX_WS_CONNECTIONS = 4


def chunk_topics(topics: List[str], max_per_sub: int = DEFAULT_MAX_TOPICS_PER_SUB, max_topics_per_sub: Optional[int] = None) -> List[List[str]]:
    """Splits topic list into subscription groups of at most max_per_sub topics each."""
    limit = max_topics_per_sub if max_topics_per_sub is not None else max_per_sub
    cleaned = [str(t).strip() for t in topics if t]
    if not cleaned:
        return []
    if limit is None or limit <= 0:
        return [cleaned]
    return [cleaned[i : i + limit] for i in range(0, len(cleaned), limit)]


def compute_topic_set_sha256(topics_or_groups: Any) -> str:
    """
    Computes deterministic SHA-256 hash of subscribed topics.
    When given subscription groups (List[List[str]]), the subscription grouping structure
    participates in the hash calculation.
    When given a flat list of topics (List[str]), computes hash of sorted lowercase topics
    for legacy R1/R2 compatibility.
    """
    if (
        topics_or_groups
        and isinstance(topics_or_groups, (list, tuple))
        and isinstance(topics_or_groups[0], (list, tuple, set))
    ):
        norm_groups = [
            [str(t).strip().lower() for t in grp if t]
            for grp in topics_or_groups
        ]
        payload = json.dumps(norm_groups, separators=(",", ":"))
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    norm = sorted(set(str(t).strip().lower() for t in (topics_or_groups or []) if t))
    payload = json.dumps(norm, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


# Subscribed topic list directly imported from unified EVENT_TABLE (all 7 events)
SUBSCRIBED_TOPICS: List[str] = [e.topic0 for e in EVENT_TABLE]
DEFAULT_SUBSCRIPTION_GROUPS: List[List[str]] = chunk_topics(
    SUBSCRIBED_TOPICS, DEFAULT_MAX_TOPICS_PER_SUB
)
TOPIC_SET_SHA256: str = compute_topic_set_sha256(DEFAULT_SUBSCRIPTION_GROUPS)
LEGACY_R2_TOPIC_SET_SHA256: str = compute_topic_set_sha256(SUBSCRIBED_TOPICS)
LEGACY_TOPIC_SET_SHA256: str = compute_topic_set_sha256(list(CENSUS_ALL_TOPICS))

# Catalog of event signatures and their keccak hashes for auditability
TOPIC_CATALOG: List[Dict[str, str]] = [
    {
        "name": e.name,
        "signature": e.signature,
        "keccak": e.topic0,
        "signature_source": e.signature_source,
    }
    for e in EVENT_TABLE
]

DEFAULT_WS_EVENTS: List[str] = [
    "PancakeV2_Swap",
    "PancakeV2_Sync",
    "UniswapV3_Swap",
]
DEFAULT_HTTP_EVENTS: List[str] = [
    "PancakeV3_Swap",
    "PancakeV4_Swap",
    "PancakeInfinity_CL_Swap",
    "Venus_LiquidateBorrow",
]

DEFAULT_WS_TOPICS: List[str] = [
    EVENT_BY_NAME[name].topic0 for name in DEFAULT_WS_EVENTS if name in EVENT_BY_NAME
]
DEFAULT_HTTP_TOPICS: List[str] = [
    EVENT_BY_NAME[name].topic0 for name in DEFAULT_HTTP_EVENTS if name in EVENT_BY_NAME
]

DEFAULT_HTTP_POLL_SEC: float = 60.0
DEFAULT_CONFIRMATIONS: int = 3
# R18-O1: bsc-rpc.publicnode.com's eth_getLogs rejects (HTTP 403) any request
# whose "address" filter array has >= 10 entries (see config/bsc_http_whitelist.toml
# CRITICAL OPERATIONAL FINDING, 2026-09-25 verification: 1/2/3/5/7/8/9 -> 200 OK,
# 10/30 -> 403 every time). The former default of 200 silently assumed the tool
# default collapses the whole whitelist into 1 getLogs call per poll, which is
# false for PublicNode and guarantees 403s until an operator passes
# --http-address-batch 8 by hand. Making 8 (a safety margin below the observed
# hard cap of 9) the code default means a fresh deploy is PublicNode-safe out of
# the box; --http-address-batch on the command line still overrides it for any
# endpoint with a looser limit.
DEFAULT_HTTP_ADDRESS_BATCH: int = 8
DEFAULT_DISCOVER_EVERY_SEC: float = 600.0
DEFAULT_MAX_HTTP_BLOCK_SPAN: int = 5000
DEFAULT_WHITELIST_CONFIG: Path = ROOT / "config" / "bsc_http_whitelist.toml"
DEFAULT_WHITELIST_FILE: Path = DEFAULT_DATA_DIR / "http_whitelist.json"

# --- Watchdog defaults (R14-BSCINT) ---
# Round-4 incident (2026-09-24 ~13:38 UTC): head stopped advancing for 73 minutes
# while the WS reconnect counter climbed from 804 to 1,347 (~0.27 reconnects/sec),
# because (a) nothing detected a connection going quietly idle -- read_ws_frame's
# SSL read timeout was treated as "keep looping forever", never comparing elapsed
# time against a staleness threshold, and (b) each connection's local exponential
# backoff variable was reset to its base value the instant `opener()` returned
# successfully, even if the socket died again a moment later, so a
# connect-then-immediately-die cycle never actually backed off.
DEFAULT_STALL_SEC: float = 30.0
DEFAULT_RECONNECT_BASE_BACKOFF_SEC: float = 1.0
DEFAULT_RECONNECT_MAX_BACKOFF_SEC: float = 60.0
DEFAULT_RECONNECT_STABLE_SEC: float = 60.0
DEFAULT_GLOBAL_RATE_LIMIT_PER_SEC: float = 0.2

# --- R14-BSCSTALL: independent supervisor-thread stall watchdog ---
# Incident (2026-09-24 ~19:00-21:16 UTC, PID 2876106, r14/bscwl): latest_head_block
# froze for 2.27h while updated_at kept refreshing and watchdog.stall_events/
# reconnect_events both stayed at 0. Root cause: the per-connection stall check
# (formerly embedded in _conn_worker's read loop, see the age-check this comment
# used to sit above) runs on the SAME thread, in the SAME loop iteration, as the
# blocking `read_ws_frame(ss)` call -- it can only re-evaluate "have we gone
# stale?" when that blocking call returns control to the loop. If a single
# `ss.recv()` inside read_ws_frame (tools/probe_pending.py) ever blocks past its
# intended `read_timeout` for any reason -- an OS/TLS-level edge case, not
# something this process can prevent -- the thread that is supposed to detect
# "we're stuck" is itself stuck, and can never run its own check again. This is
# structurally undetectable from inside that thread, no matter how tight the
# per-iteration check is written. The fix moves detection to an independent
# supervisor thread (see ForwardCollector._stall_supervisor_loop) that reads
# last_header_at / conn_last_data_at on its own monotonic-clock schedule and, on
# staleness, forcibly shuts down the stuck connection's socket from the OUTSIDE
# to unblock the wedged recv() -- exactly the intervention a thread stuck inside
# that same recv() can never perform on itself.
DEFAULT_STALL_SUPERVISOR_TICK_SEC: float = 1.0
DEFAULT_MAX_CONSECUTIVE_HEADER_STALLS: int = 3

# --- R15-HBFIX: heartbeat/status write decoupled from the main loop ---
# Two false-positive watchdog restarts, 2026-09-25 09:42 and 10:19 UTC: block
# headers kept arriving at ~133/min the whole time (only ~13 blocks lost at the
# restart instant itself), but reports/BSC_FORWARD_CAPTURE_STATUS.json's own
# updated_at_utc went > 180s stale. Root cause: run_forward's main loop used to
# call discover_addresses(), poll_http_events() and backfill_short_gaps()
# SYNCHRONOUSLY and only wrote the heartbeat (write_status()) after all three
# returned. With the HTTP whitelist at 236 addresses / 8 per batch = 30 batches
# and the shared GlobalRateLimiter capped at 0.2 req/s, a single poll_http_events
# round alone takes ~150s; stacked with discover/backfill in the same iteration,
# the main loop can block well past the external watchdog's 180s
# stale-heartbeat threshold even though the WS connection workers (separate
# threads, see _conn_worker) are still receiving real headers/logs the entire
# time. The fix: the heartbeat/status write now runs on its own daemon thread
# (see _heartbeat_loop) on a fixed cadence independent of what the main loop is
# doing, and the status file gains explicit main-loop-liveness fields
# (main_loop_last_tick_utc, main_loop_phase, per-phase durations) so a genuinely
# wedged main loop is still visible -- and distinguishable from "just busy
# polling a large whitelist" -- without relying on the heartbeat itself going
# stale. See bsc_capture_watchdog.py's main_loop_stuck check for the consumer
# side of these new fields.
DEFAULT_HEARTBEAT_INTERVAL_SEC: float = 20.0


class GlobalRateLimiter:
    """
    Global token-bucket rate limiter shared by every consumer of a single RPC
    endpoint: each WS connection attempt, each WS `eth_subscribe` message, and
    every HTTP JSON-RPC call. All of them must call acquire() before talking to
    the endpoint, so the *combined* long-run request rate can never exceed
    max_rate_per_sec regardless of how many WS connections are reconnecting or
    how many HTTP pollers are running concurrently -- this is what makes a
    reconnect storm structurally impossible rather than merely "usually rare".

    Mechanics: `capacity` tokens (default 1.0, i.e. no burst beyond a single
    request -- round-4's incident showed even small bursts compound into a
    storm once several connections are cycling) refill continuously at
    max_rate_per_sec tokens/sec. acquire(cost) blocks (sleeping in <=1s
    increments, re-checking under lock each time) until `cost` tokens are
    available, then debits them. Because tokens are consumed monotonically and
    refill at a fixed rate, the number of acquisitions in any sufficiently
    long window W is bounded by roughly capacity + max_rate_per_sec * W, i.e.
    the observed long-run rate converges to max_rate_per_sec as W grows --
    this is the token-bucket algorithm's standard guarantee, not an empirical
    hope.
    """

    def __init__(
        self,
        max_rate_per_sec: float = DEFAULT_GLOBAL_RATE_LIMIT_PER_SEC,
        capacity: float = 1.0,
        clock_fn: Callable[[], float] = time.monotonic,
        sleep_fn: Callable[[float], None] = time.sleep,
    ):
        if max_rate_per_sec <= 0:
            raise ValueError("max_rate_per_sec must be > 0")
        self.max_rate_per_sec = float(max_rate_per_sec)
        self.capacity = float(capacity)
        self.clock_fn = clock_fn
        self.sleep_fn = sleep_fn
        self._tokens = self.capacity
        self._last_refill = clock_fn()
        self._lock = threading.Lock()
        self.total_acquires = 0
        self.total_wait_sec = 0.0
        self._start_time = clock_fn()

    def _refill_locked(self) -> None:
        now = self.clock_fn()
        elapsed = max(0.0, now - self._last_refill)
        self._tokens = min(self.capacity, self._tokens + elapsed * self.max_rate_per_sec)
        self._last_refill = now

    def acquire(self, cost: float = 1.0) -> float:
        """Blocks until `cost` tokens are available, debits them, returns total seconds waited."""
        waited = 0.0
        while True:
            with self._lock:
                self._refill_locked()
                if self._tokens >= cost:
                    self._tokens -= cost
                    self.total_acquires += 1
                    self.total_wait_sec += waited
                    return waited
                deficit = cost - self._tokens
                wait_needed = deficit / self.max_rate_per_sec
            sleep_chunk = min(wait_needed, 1.0)
            self.sleep_fn(sleep_chunk)
            waited += sleep_chunk

    def get_stats(self) -> Dict[str, Any]:
        now = self.clock_fn()
        elapsed = max(1e-9, now - self._start_time)
        with self._lock:
            acquires = self.total_acquires
            wait_sec = self.total_wait_sec
        return {
            "max_rate_per_sec": self.max_rate_per_sec,
            "capacity": self.capacity,
            "total_acquires": acquires,
            "total_wait_sec": round(wait_sec, 3),
            "elapsed_sec": round(elapsed, 3),
            "observed_rate_per_sec": round(acquires / elapsed, 6),
        }


class WhitelistManager:
    """
    Manages BSC HTTP address whitelist for events not pushed by WebSocket.
    Reads static singletons from config/bsc_http_whitelist.toml or config/bsc-radar.toml.
    Maintains dynamic discovery pool persisted to data/bsc_forward/http_whitelist.json.
    """

    def __init__(
        self,
        config_path: Optional[Path] = None,
        whitelist_file: Optional[Path] = None,
        clock_fn: Callable[[], float] = time.time,
    ):
        self.config_path = Path(config_path) if config_path else DEFAULT_WHITELIST_CONFIG
        self.whitelist_file = Path(whitelist_file) if whitelist_file else DEFAULT_WHITELIST_FILE
        self.clock_fn = clock_fn
        self.singleton_addresses: Dict[str, List[str]] = {ev: [] for ev in DEFAULT_HTTP_EVENTS}
        self.static_pools: List[str] = []
        self.dynamic_addresses: Dict[str, Dict[str, Any]] = {}
        self._load_config()
        self._load_dynamic_file()

    def _load_config(self):
        if self.config_path.exists():
            try:
                import tomllib
                with open(self.config_path, "rb") as f:
                    data = tomllib.load(f)
                    singletons = data.get("singleton_addresses", {})
                    for ev, addrs in singletons.items():
                        if isinstance(addrs, list):
                            clean = [str(a).strip().lower() for a in addrs if isinstance(a, str) and str(a).strip()]
                            self.singleton_addresses[ev] = clean
                    pools = data.get("static_pools", [])
                    if isinstance(pools, list):
                        self.static_pools = [str(p).strip().lower() for p in pools if isinstance(p, str) and str(p).strip()]
            except Exception:
                pass

    def _load_dynamic_file(self):
        if self.whitelist_file.exists():
            try:
                with open(self.whitelist_file, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    addrs = data.get("addresses", {})
                    if isinstance(addrs, dict):
                        self.dynamic_addresses = {k.lower(): v for k, v in addrs.items()}
            except Exception:
                pass

    def save_dynamic_file(self):
        self.whitelist_file.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "schema_version": "bsc-http-whitelist/1.0",
            "updated_at_utc": datetime.now(timezone.utc).isoformat(),
            "total_addresses": len(self.get_all_addresses()),
            "addresses": self.dynamic_addresses,
        }
        tmp = self.whitelist_file.with_suffix(".tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2)
        tmp.replace(self.whitelist_file)

    def get_all_addresses(self) -> List[str]:
        addrs = set(self.static_pools)
        for s_addrs in self.singleton_addresses.values():
            addrs.update(s_addrs)
        addrs.update(self.dynamic_addresses.keys())
        return sorted(list(addrs))

    def is_event_whitelist_empty(self, event_name: str) -> bool:
        s_addrs = self.singleton_addresses.get(event_name, [])
        if s_addrs:
            return False
        for v in self.dynamic_addresses.values():
            if event_name in v.get("events", []):
                return False
        return True

    def add_discovered_addresses(self, logs: List[Dict[str, Any]], block_number: int):
        changed = False
        now_utc = datetime.now(timezone.utc).isoformat()
        for l in logs:
            raw_addr = l.get("address")
            if not raw_addr:
                continue
            addr = str(raw_addr).strip().lower()
            topics = l.get("topics", [])
            t0 = str(topics[0]).lower() if topics else None
            ev_entry = EVENT_BY_TOPIC.get(t0) if t0 else None
            ev_name = ev_entry.name if ev_entry else (t0 or "unknown")

            if addr not in self.dynamic_addresses:
                self.dynamic_addresses[addr] = {
                    "address": addr,
                    "first_seen_block": block_number,
                    "count": 1,
                    "first_seen_time_utc": now_utc,
                    "events": [ev_name] if ev_name else [],
                }
                changed = True
            else:
                entry = self.dynamic_addresses[addr]
                entry["count"] = entry.get("count", 0) + 1
                ev_list = entry.setdefault("events", [])
                if ev_name and ev_name not in ev_list:
                    ev_list.append(ev_name)
                changed = True

        if changed:
            self.save_dynamic_file()



class ForwardRpcClient(BscRpcClient):
    """
    HTTP RPC Client enforcing strict rate limits (<= 0.2 req/s per endpoint, i.e. >= 5.0s interval),
    request count caps, and exponential backoff on HTTP 429 or 'limit exceeded' errors.
    All HTTP calls are audited to reports/RPC_REQUEST_AUDIT.jsonl.
    """

    def __init__(
        self,
        audit_file: Optional[Path] = None,
        raw_dir: Optional[Path] = None,
        min_interval_sec: float = 5.0,  # <= 0.2 req/s
        max_requests: Optional[int] = None,
        clock_fn: Callable[[], float] = time.time,
        sleep_fn: Callable[[float], None] = time.sleep,
        global_limiter: Optional["GlobalRateLimiter"] = None,
    ):
        super().__init__(audit_file=audit_file, raw_dir=raw_dir)
        self.min_interval_sec = min_interval_sec
        self.max_requests = max_requests
        self.clock_fn = clock_fn
        self.sleep_fn = sleep_fn
        # Shared token bucket also drawn on by WS connect/subscribe attempts, so the
        # *combined* WS+HTTP request rate to the endpoint is bounded (see
        # GlobalRateLimiter docstring). None is accepted for backward-compatible/
        # standalone use (e.g. existing tests, or callers outside ForwardCollector);
        # in that case only the per-alias min_interval_sec throttle below applies.
        self.global_limiter = global_limiter
        self.endpoint_stats: Dict[str, Dict[str, int]] = {}
        self.consecutive_backoffs: Dict[str, int] = {}
        self.backoff_until: Dict[str, float] = {}

    def get_endpoint_stats(self, alias: str) -> Dict[str, int]:
        if alias not in self.endpoint_stats:
            self.endpoint_stats[alias] = {
                "requests": 0,
                "errors": 0,
                "429_count": 0,
                "limit_exceeded_count": 0,
                "backoff_count": 0,
            }
        return self.endpoint_stats[alias]

    def _wait_for_rate_limit(self, endpoint_alias: str):
        # Shared cross-consumer budget first (see GlobalRateLimiter): this is what
        # actually bounds combined WS + HTTP traffic to the endpoint. The
        # per-alias interval below is a second, independent belt-and-suspenders
        # check that also holds when no global_limiter was supplied.
        if self.global_limiter is not None:
            self.global_limiter.acquire()

        now = self.clock_fn()

        # Cooldown check
        cooldown = self.cooldown_until.get(endpoint_alias, 0.0)
        if now < cooldown:
            wait_sec = cooldown - now
            raise RuntimeError(
                f"Endpoint {endpoint_alias} is in cooldown for another {wait_sec:.1f}s"
            )

        # Exponential backoff check
        backoff_target = self.backoff_until.get(endpoint_alias, 0.0)
        if now < backoff_target:
            sleep_needed = backoff_target - now
            self.sleep_fn(sleep_needed)
            now = self.clock_fn()

        # Rate limit interval (<= 0.2 req/s -> >= 5.0s interval)
        last_time = self.last_request_time.get(endpoint_alias, 0.0)
        elapsed = now - last_time
        if elapsed < self.min_interval_sec:
            sleep_time = self.min_interval_sec - elapsed
            self.sleep_fn(sleep_time)

    def call(
        self,
        endpoint_alias: str,
        url: str,
        method: str,
        params: list,
        req_id: int = 1,
        timeout: float = 10.0,
    ) -> Dict[str, Any]:
        if self.max_requests is not None and self.total_requests >= self.max_requests:
            raise RuntimeError(
                f"Global forward RPC request limit reached ({self.max_requests})"
            )

        stats = self.get_endpoint_stats(endpoint_alias)
        stats["requests"] += 1

        res = super().call(
            endpoint_alias=endpoint_alias,
            url=url,
            method=method,
            params=params,
            req_id=req_id,
            timeout=timeout,
        )
        self.last_request_time[endpoint_alias] = self.clock_fn()

        # Evaluate response for errors, 429s, or limit exceeded
        http_status = res.get("http_status", 0)
        err = res.get("error")
        err_str = str(err).lower() if err else ""

        is_429 = http_status == 429 or "429" in err_str
        is_limit_exceeded = "limit exceeded" in err_str or (
            isinstance(err, dict) and err.get("code") == -32005
        )

        if not res.get("ok") or err or is_429 or is_limit_exceeded:
            stats["errors"] += 1
            if is_429:
                stats["429_count"] += 1
            if is_limit_exceeded:
                stats["limit_exceeded_count"] += 1

            if is_429 or is_limit_exceeded:
                c = self.consecutive_backoffs.get(endpoint_alias, 0) + 1
                self.consecutive_backoffs[endpoint_alias] = c
                backoff_sec = min(60.0, self.min_interval_sec * (2 ** (c - 1)))
                self.backoff_until[endpoint_alias] = self.clock_fn() + backoff_sec
                stats["backoff_count"] += 1
        else:
            self.consecutive_backoffs[endpoint_alias] = 0

        return res


class SegmentManager:
    """
    Manages hourly rolling gzip JSONL segment files and sealing manifest.
    Guarantees:
    1. Segments once sealed (.sealed) cannot be reopened for writing.
    2. Process restart creates new segment and does not overwrite existing segments.
    3. Respects disk space guard; refuses to write if free GB < min_free_gb.
    4. (R18-O1) A file is only ever named "<...>.sealed" once its gzip stream
       is known-complete: on a graceful seal, the trailer is written and
       fsynced to disk BEFORE the atomic os.replace() that gives it the
       ".sealed" name; on recovery from a hard kill (SIGKILL/OOM/uncaught
       crash -- anything that skips run_forward()'s `finally` block and
       segment_mgr.close()), a leftover in-progress segment is validated by
       fully decompressing it before being trusted as sealed. See
       seal_active_segment() and _seal_prior_unsealed_segments() for why this
       was needed: reports/bsclat_run.log (2026-09-25) recorded 5 of 24
       ".sealed" segments raising "Compressed file ended before the
       end-of-stream marker was reached" on read -- i.e. files that were
       *not* gzip-complete had already been renamed to ".sealed" by a prior
       version of _seal_prior_unsealed_segments, which renamed any leftover
       unsealed file unconditionally. Root cause: a hard kill (not a
       graceful SIGTERM -- R15-HBFIX already handles that path via
       run_forward's `finally`) leaves the active segment's gzip stream
       without its final deflate block + CRC32/ISIZE trailer; the old
       recovery code could not tell that apart from a segment that was
       merely never explicitly closed but is otherwise complete, and sealed
       both alike.
    """

    def __init__(
        self,
        data_dir: Path = DEFAULT_DATA_DIR,
        min_free_gb: float = 20.0,
        disk_free_gb_fn: Optional[Callable[[], float]] = None,
        subscribed_topics: Optional[List[str]] = None,
        subscription_groups: Optional[List[List[str]]] = None,
        max_topics_per_sub: int = DEFAULT_MAX_TOPICS_PER_SUB,
        ws_events: Optional[List[str]] = None,
        http_events: Optional[List[str]] = None,
    ):
        self.data_dir = Path(data_dir)
        self.segments_dir = self.data_dir / "segments"
        self.manifest_file = self.data_dir / "manifest.json"
        self.min_free_gb = float(min_free_gb)
        self.disk_free_gb_fn = disk_free_gb_fn or self._default_disk_free_gb
        self.max_topics_per_sub = int(max_topics_per_sub)
        self.ws_events: List[str] = (
            list(ws_events) if ws_events is not None else list(DEFAULT_WS_EVENTS)
        )
        self.http_events: List[str] = (
            list(http_events) if http_events is not None else list(DEFAULT_HTTP_EVENTS)
        )
        self.subscribed_topics: List[str] = (
            list(subscribed_topics) if subscribed_topics is not None else list(SUBSCRIBED_TOPICS)
        )
        if subscription_groups is not None:
            self.subscription_groups: List[List[str]] = [list(g) for g in subscription_groups]
            self.topic_set_sha256: str = compute_topic_set_sha256(self.subscription_groups)
        elif subscribed_topics is not None and list(subscribed_topics) == list(CENSUS_ALL_TOPICS):
            # Legacy R1 single-subscription compatibility
            self.subscription_groups = [list(CENSUS_ALL_TOPICS)]
            self.topic_set_sha256 = LEGACY_TOPIC_SET_SHA256
        else:
            self.subscription_groups = chunk_topics(self.subscribed_topics, self.max_topics_per_sub)
            self.topic_set_sha256 = compute_topic_set_sha256(self.subscription_groups)

        self.segments_dir.mkdir(parents=True, exist_ok=True)

        self.manifest: Dict[str, Any] = self._load_manifest()
        self.sealed_filenames: Set[str] = {
            s["filename"] for s in self.manifest.get("sealed_segments", [])
        }

        self.active_file_path: Optional[Path] = None
        self.active_gzip_handle: Optional[gzip.GzipFile] = None
        # R18-O1: the raw file object underneath active_gzip_handle, kept so
        # seal_active_segment() can fsync it to disk AFTER the gzip trailer is
        # written but BEFORE the file is renamed to ".sealed" -- gzip.GzipFile
        # does not itself fsync, and once GzipFile.close() has run there is no
        # longer a live fd to fsync through it. Opened with gzip.GzipFile(
        # fileobj=...) instead of gzip.open() specifically so this reference
        # survives independently of the GzipFile's own close().
        self.active_raw_handle: Optional[Any] = None
        self.active_hour_key: Optional[str] = None
        self.active_seq: int = int(self.manifest.get("next_segment_seq", 1))
        self.records_in_active_segment: int = 0
        self.bytes_in_active_segment: int = 0
        self.total_bytes_written: int = sum(
            s.get("bytes_written", 0) for s in self.manifest.get("sealed_segments", [])
        )
        self.disk_guard_tripped: bool = False

        # Seal any unsealed segments remaining from prior runs
        self._seal_prior_unsealed_segments()

    def _default_disk_free_gb(self) -> float:
        try:
            stat = shutil.disk_usage(self.data_dir)
            return stat.free / (1024.0**3)
        except Exception:
            return 999.0

    def get_free_disk_gb(self) -> float:
        return self.disk_free_gb_fn()

    def _load_manifest(self) -> Dict[str, Any]:
        if self.manifest_file.exists():
            try:
                with open(self.manifest_file, "r", encoding="utf-8") as f:
                    return json.load(f)
            except Exception:
                pass
        return {
            "schema_version": "bsc-forward-manifest/1.0",
            "created_at_utc": datetime.now(timezone.utc).isoformat(),
            "updated_at_utc": datetime.now(timezone.utc).isoformat(),
            "next_segment_seq": 1,
            "topic_set_sha256": self.topic_set_sha256,
            "subscribed_topics": self.subscribed_topics,
            "subscription_groups": self.subscription_groups,
            "event_classification": {
                "ws_events": self.ws_events,
                "http_events": self.http_events,
                "ws_capture_mode": "websocket_subscription",
                "http_capture_mode": "http_address_whitelist_polling",
            },
            "event_sources": {
                **{ev: "ws" for ev in self.ws_events},
                **{ev: "http_whitelist" for ev in self.http_events},
            },
            "active_segment": None,
            "active_segment_topic_set_sha256": None,
            "active_segment_subscription_groups": None,
            "sealed_segments": [],
        }

    def _save_manifest_atomic(self):
        self.manifest["updated_at_utc"] = datetime.now(timezone.utc).isoformat()
        self.manifest["next_segment_seq"] = self.active_seq
        self.manifest["topic_set_sha256"] = self.topic_set_sha256
        self.manifest["subscribed_topics"] = self.subscribed_topics
        self.manifest["subscription_groups"] = self.subscription_groups
        self.manifest["event_classification"] = {
            "ws_events": self.ws_events,
            "http_events": self.http_events,
            "ws_capture_mode": "websocket_subscription",
            "http_capture_mode": "http_address_whitelist_polling",
        }
        self.manifest["event_sources"] = {
            **{ev: "ws" for ev in self.ws_events},
            **{ev: "http_whitelist" for ev in self.http_events},
        }
        self.manifest["active_segment"] = (
            self.active_file_path.name if self.active_file_path else None
        )
        self.manifest["active_segment_topic_set_sha256"] = (
            self.topic_set_sha256 if self.active_file_path else None
        )
        self.manifest["active_segment_topics"] = (
            self.subscribed_topics if self.active_file_path else None
        )
        self.manifest["active_segment_subscription_groups"] = (
            self.subscription_groups if self.active_file_path else None
        )

        tmp = self.manifest_file.with_suffix(".tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.manifest, f, indent=2)
        tmp.replace(self.manifest_file)

    def _seal_prior_unsealed_segments(self):
        """Scans segments directory and seals any files from prior process runs."""
        prior_manifest_sha = self.manifest.get("topic_set_sha256") or LEGACY_TOPIC_SET_SHA256
        prior_manifest_topics = self.manifest.get("subscribed_topics") or list(CENSUS_ALL_TOPICS)
        prior_manifest_groups = self.manifest.get("subscription_groups") or [prior_manifest_topics]
        prior_active_sha = self.manifest.get("active_segment_topic_set_sha256") or prior_manifest_sha
        prior_active_topics = self.manifest.get("active_segment_topics") or prior_manifest_topics
        prior_active_groups = self.manifest.get("active_segment_subscription_groups") or prior_manifest_groups

        # Backfill existing sealed segments that lack topic_set_sha256 / subscription_groups
        for s in self.manifest.get("sealed_segments", []):
            if "topic_set_sha256" not in s or not s["topic_set_sha256"]:
                s["topic_set_sha256"] = prior_manifest_sha
            if "subscribed_topics" not in s or not s["subscribed_topics"]:
                s["subscribed_topics"] = prior_manifest_topics
            if "subscription_groups" not in s or not s["subscription_groups"]:
                s["subscription_groups"] = [s["subscribed_topics"]]

        highest_seq = int(self.manifest.get("next_segment_seq", 1)) - 1
        for s in self.manifest.get("sealed_segments", []):
            if "seq" in s and isinstance(s["seq"], int):
                highest_seq = max(highest_seq, s["seq"])

        for p in self.segments_dir.glob("*.jsonl.gz*"):
            extracted_seq = None
            if "_seq" in p.name:
                try:
                    part = p.name.split("_seq")[1].split(".")[0]
                    extracted_seq = int(part)
                    highest_seq = max(highest_seq, extracted_seq)
                except Exception:
                    pass

            if p.name.endswith(".sealed") or p.name.endswith(".sealed.truncated"):
                continue

            # R18-O1: this file was left behind by a prior run that never
            # called seal_active_segment() (a hard kill / OOM-kill / uncaught
            # crash -- a graceful SIGTERM already goes through run_forward's
            # `finally` -> segment_mgr.close(), see R15-HBFIX). Its gzip
            # stream may therefore be missing its final deflate block + CRC32/
            # ISIZE trailer. Validate BEFORE trusting it as ".sealed": renaming
            # an incomplete stream to ".sealed" unconditionally (the previous
            # behavior) is exactly how reports/bsclat_run.log's 5/24
            # gzip-truncated ".sealed" segments were produced.
            is_complete = self._validate_gzip_complete(p)
            suffix = ".sealed" if is_complete else ".sealed.truncated"
            sealed_path = p.with_name(p.name + suffix)
            if not sealed_path.exists():
                os.replace(p, sealed_path)
                self._fsync_dir(self.segments_dir)
            sha256 = self._compute_file_sha256(sealed_path)
            size = sealed_path.stat().st_size

            if not is_complete:
                print(
                    f"[SegmentManager] WARNING: recovered segment {p.name} has an "
                    "incomplete gzip stream (no end-of-stream trailer) -- almost "
                    "certainly a hard kill/OOM-kill/crash mid-write. Sealed as "
                    f"{sealed_path.name} and recorded under manifest."
                    "truncated_segments, EXCLUDED from sealed_segments so it is "
                    "never silently trusted as complete data.",
                    file=sys.stderr,
                    flush=True,
                )
                truncated_list = self.manifest.setdefault("truncated_segments", [])
                if sealed_path.name not in {t.get("filename") for t in truncated_list}:
                    truncated_list.append(
                        {
                            "filename": sealed_path.name,
                            "seq": extracted_seq if extracted_seq is not None else (highest_seq + 1),
                            "recovered_at_utc": datetime.now(timezone.utc).isoformat(),
                            "bytes_written": size,
                            "sha256": sha256,
                            "reason": "gzip_stream_incomplete_at_recovery",
                            "topic_set_sha256": prior_active_sha,
                            "subscribed_topics": prior_active_topics,
                            "subscription_groups": prior_active_groups,
                        }
                    )
                continue

            if sealed_path.name not in self.sealed_filenames:
                self.manifest.setdefault("sealed_segments", []).append(
                    {
                        "filename": sealed_path.name,
                        "seq": extracted_seq if extracted_seq is not None else (highest_seq + 1),
                        "sealed_at_utc": datetime.now(timezone.utc).isoformat(),
                        "bytes_written": size,
                        "sha256": sha256,
                        "prior_run_recovery": True,
                        "topic_set_sha256": prior_active_sha,
                        "subscribed_topics": prior_active_topics,
                        "subscription_groups": prior_active_groups,
                    }
                )
                self.sealed_filenames.add(sealed_path.name)

        self.active_seq = highest_seq + 1
        self._save_manifest_atomic()

    def _compute_file_sha256(self, path: Path) -> str:
        h = hashlib.sha256()
        with open(path, "rb") as f:
            while chunk := f.read(65536):
                h.update(chunk)
        return h.hexdigest()

    def _validate_gzip_complete(self, path: Path) -> bool:
        """
        R18-O1: returns True iff `path` is a fully-decodable gzip stream (its
        final deflate block + CRC32/ISIZE trailer are present and correct) --
        i.e. safe to trust as sealed data. Any exception while decompressing
        end-to-end (EOFError -- "Compressed file ended before the end-of-
        stream marker was reached", gzip.BadGzipFile on a CRC mismatch, or any
        other decode error) is treated as "not complete": the only two
        outcomes this feeds into are "seal it" and "do not seal it", so
        anything we cannot cleanly read to EOF must fall on the safe side.

        Cost note (Q1 review): this is an O(file size) full decompress, but it
        only ever runs once per leftover segment, at process startup, inside
        _seal_prior_unsealed_segments() -- never on the write-hot-path.
        Segments roll hourly, and reports/bsclat_run.log's real 24-segment
        sample averaged ~35MB compressed each (850MB/24h); decompressing one
        such segment is a sub-second operation, and startup normally finds at
        most one leftover (unsealed) segment from the prior run, not the
        whole history. This would need revisiting only if segments were ever
        made to roll far less often (e.g. daily instead of hourly) or grew
        far larger than that -- a multi-GB leftover segment would make this
        a startup-latency line item worth measuring, not just assuming away.
        """
        try:
            with gzip.open(path, "rb") as f:
                while f.read(1 << 20):
                    pass
            return True
        except Exception:
            return False

    def _fsync_dir(self, dir_path: Path) -> None:
        """
        R18-O1: best-effort fsync of a directory's own entry, so that an
        os.replace() rename into it (e.g. "...jsonl.gz" -> "...jsonl.gz.sealed")
        is not left recoverable-as-the-old-name by a crash immediately after
        the rename. Failures are swallowed: not every filesystem/platform
        supports fsync on a directory fd, and this is defense in depth on top
        of the (already tested) gzip-completeness validation above, not the
        only thing standing between a crash and data loss.
        """
        try:
            dir_fd = os.open(str(dir_path), os.O_RDONLY)
            try:
                os.fsync(dir_fd)
            finally:
                os.close(dir_fd)
        except Exception:
            pass

    def seal_active_segment(self):
        """
        R18-O1: atomic, fsync'd seal. The gzip trailer is written and fsynced
        to disk BEFORE the file is renamed to its final ".sealed" name via
        os.replace() (atomic on POSIX), and the containing directory is then
        fsynced too -- "write [to the pre-seal name], flush+fsync, os.replace,
        fsync dir". If closing the gzip stream or fsyncing it fails, the
        segment is deliberately left un-renamed (still under its pre-seal
        name) rather than risk producing a ".sealed" file we know may be
        truncated; it will be picked up and validated by
        _seal_prior_unsealed_segments() on the next startup.
        """
        gz = self.active_gzip_handle
        raw = self.active_raw_handle
        self.active_gzip_handle = None
        self.active_raw_handle = None

        sealed_ok = True
        if gz is not None:
            try:
                gz.close()  # finalizes the deflate stream; writes CRC32/ISIZE trailer into `raw`
            except Exception as e:
                sealed_ok = False
                print(
                    f"[SegmentManager] ERROR: gzip close failed for {self.active_file_path}: "
                    f"{type(e).__name__}: {e} -- leaving segment unsealed for next-startup "
                    "gzip-integrity recovery instead of risking a truncated .sealed file",
                    file=sys.stderr,
                    flush=True,
                )
        if raw is not None:
            try:
                raw.flush()
                os.fsync(raw.fileno())
            except Exception as e:
                sealed_ok = False
                print(
                    f"[SegmentManager] ERROR: fsync failed for {self.active_file_path}: "
                    f"{type(e).__name__}: {e}",
                    file=sys.stderr,
                    flush=True,
                )
            finally:
                try:
                    raw.close()
                except Exception:
                    pass

        if not sealed_ok:
            return

        if self.active_file_path and self.active_file_path.exists():
            sealed_path = self.active_file_path.with_name(
                self.active_file_path.name + ".sealed"
            )
            os.replace(self.active_file_path, sealed_path)
            self._fsync_dir(sealed_path.parent)
            sha256 = self._compute_file_sha256(sealed_path)
            size = sealed_path.stat().st_size

            self.manifest.setdefault("sealed_segments", []).append(
                {
                    "filename": sealed_path.name,
                    "hour_key": self.active_hour_key,
                    "seq": self.active_seq,
                    "records_count": self.records_in_active_segment,
                    "bytes_written": size,
                    "sealed_at_utc": datetime.now(timezone.utc).isoformat(),
                    "sha256": sha256,
                    "topic_set_sha256": self.topic_set_sha256,
                    "subscribed_topics": self.subscribed_topics,
                    "subscription_groups": self.subscription_groups,
                    "event_classification": {
                        "ws_events": self.ws_events,
                        "http_events": self.http_events,
                        "ws_capture_mode": "websocket_subscription",
                        "http_capture_mode": "http_address_whitelist_polling",
                    },
                }
            )
            self.sealed_filenames.add(sealed_path.name)
            self.active_seq += 1
            self.active_file_path = None
            self.active_hour_key = None
            self.records_in_active_segment = 0
            self.bytes_in_active_segment = 0
            self._save_manifest_atomic()

    def open_segment_for_write(self, filename: str) -> Path:
        """Enforces that sealed segments can never be reopened for writing."""
        if filename.endswith(".sealed") or filename in self.sealed_filenames:
            raise RuntimeError(
                f"Sealed segment {filename} cannot be reopened for writing"
            )
        target = self.segments_dir / filename
        sealed_target = self.segments_dir / (filename + ".sealed")
        if target.exists() or sealed_target.exists():
            raise RuntimeError(
                f"Target segment {filename} already exists and cannot be overwritten"
            )
        return target

    def _roll_segment(self, hour_key: str):
        if self.active_gzip_handle:
            self.seal_active_segment()

        filename = f"segment_{hour_key}_seq{self.active_seq:04d}.jsonl.gz"
        target_path = self.open_segment_for_write(filename)
        self.active_file_path = target_path
        self.active_hour_key = hour_key
        self.records_in_active_segment = 0
        self.bytes_in_active_segment = 0

        # R18-O1: open the raw file ourselves (fileobj=) instead of letting
        # gzip.open() own it -- see seal_active_segment()/class docstring for
        # why: GzipFile.close() closes a fileobj it owns itself, leaving no
        # live fd left for us to fsync after the trailer is written.
        self.active_raw_handle = open(target_path, "wb")
        self.active_gzip_handle = gzip.GzipFile(fileobj=self.active_raw_handle, mode="wb")
        self._save_manifest_atomic()

    def write_record(
        self, record: Dict[str, Any], timestamp_s: Optional[float] = None
    ) -> bool:
        """
        Writes a single JSONL record to active gzip segment.
        Returns True if written, False if disk guard tripped.
        """
        free_gb = self.get_free_disk_gb()
        if free_gb < self.min_free_gb:
            self.disk_guard_tripped = True
            if self.active_gzip_handle:
                self.seal_active_segment()
            return False

        self.disk_guard_tripped = False
        t = timestamp_s if timestamp_s is not None else time.time()
        hour_key = datetime.fromtimestamp(t, tz=timezone.utc).strftime("%Y%m%d_%H")

        if self.active_hour_key != hour_key or self.active_gzip_handle is None:
            self._roll_segment(hour_key)

        record.setdefault("topic_set_sha256", self.topic_set_sha256)
        record.setdefault("subscription_groups", self.subscription_groups)
        line = json.dumps(record, separators=(",", ":")) + "\n"
        data_bytes = line.encode("utf-8")

        self.active_gzip_handle.write(data_bytes)
        self.active_gzip_handle.flush()

        self.records_in_active_segment += 1
        self.bytes_in_active_segment += len(data_bytes)
        self.total_bytes_written += len(data_bytes)
        return True

    def close(self):
        if self.active_gzip_handle:
            self.seal_active_segment()


class BlockCoverageTracker:
    """
    Block Integrity and Coverage State Machine:
    - COVERED_WS: ALL WS connections (0..N-1) and ALL subscriptions continuously active from before to after the block.
    - GAP: any connection disconnect/reconnect, any subscription failure/disconnect, subscription rebuild, or block number jump.
      Gap reason explicitly identifies the connection index (e.g., conn_0, conn_1, conn_2).
    - COVERED_HTTP_BACKFILL: short gap (<= max_backfill_blocks) successfully backfilled.
    - Large gap or failed backfills remain GAP.
    - REORG: same block height with different hash recorded.
    """

    def __init__(
        self,
        max_backfill_blocks: int = 200,
        total_log_subscriptions: int = 3,
        total_connections: Optional[int] = None,
    ):
        self.max_backfill_blocks = max_backfill_blocks
        self.total_log_subscriptions = max(1, int(total_log_subscriptions))
        self.total_connections = (
            max(1, int(total_connections))
            if total_connections is not None
            else self.total_log_subscriptions
        )

        self.initial_head_block: Optional[int] = None
        self.latest_head_block: Optional[int] = None
        self.latest_head_timestamp: Optional[int] = None

        self.covered_ws_blocks: Set[int] = set()
        self.covered_http_backfill_blocks: Set[int] = set()
        self.gap_blocks: Set[int] = set()
        self.gap_intervals: List[Dict[str, Any]] = []

        self.seen_block_hashes: Dict[int, Set[str]] = {}
        self.reorg_count: int = 0
        self.reorg_events: List[Dict[str, Any]] = []

        self.ws_reconnect_count: int = 0
        self.reconnect_pending_flag: bool = False

        # Multi-connection status tracking (each logs group has its own WS connection)
        self.active_connections: Set[int] = set(range(self.total_connections))
        self.failed_connections: Dict[int, str] = {}
        self.connection_reconnect_pending: Dict[int, bool] = {
            i: False for i in range(self.total_connections)
        }
        self.connection_reconnect_counts: Dict[int, int] = {
            i: 0 for i in range(self.total_connections)
        }

        # Multi-subscription status tracking
        self.active_subscriptions: Set[int] = set(range(self.total_log_subscriptions))
        self.failed_subscriptions: Dict[int, str] = {}

        # HTTP class coverage tracking
        self.http_covered_intervals: List[Dict[str, Any]] = []
        self.http_covered_blocks: Set[int] = set()
        self.last_http_polled_block: Optional[int] = None
        self.whitelist_empty_events: Dict[str, int] = {ev: 0 for ev in DEFAULT_HTTP_EVENTS}
        self.whitelist_recall_history: List[Dict[str, Any]] = []
        self.latest_whitelist_recall: Optional[Dict[str, Any]] = None
        self.recent_http_polls: List[Dict[str, Any]] = []
        self.whitelist_size: int = 0

    def record_http_poll(
        self,
        from_block: int,
        to_block: int,
        logs_count: int,
        is_empty: bool = False,
        timestamp: Optional[float] = None,
        failed_batches: int = 0,
        ok_batches: int = 0,
        error_samples: Optional[List[Dict[str, Any]]] = None,
    ):
        """
        Records one HTTP poll round (one block-span chunk). `failed_batches` /
        `ok_batches` count individual eth_getLogs address-batch calls that
        failed / succeeded within this round -- publicnode returns HTTP 403
        for address arrays >= 10, and before R14-BSCERR that failure was
        silently swallowed (bare `except Exception: pass`) and the round was
        recorded exactly like a genuine "zero logs found" round, which made
        endpoint_metrics show the real error rate while http_coverage.recent_polls
        looked clean. `is_error` is derived here, never passed in: any failed
        batch makes the whole round an error round, and an error round's
        blocks are NOT added to http_covered_blocks -- a round that partially
        or wholly failed did not actually cover those blocks, so counting it
        as coverage would hide the failure behind a reading indistinguishable
        from a genuinely empty range.
        """
        if from_block > to_block:
            return
        span = to_block - from_block + 1
        is_error = failed_batches > 0
        entry = {
            "from_block": from_block,
            "to_block": to_block,
            "span": span,
            "logs_count": logs_count,
            "is_empty": is_empty,
            "is_error": is_error,
            "failed_batches": failed_batches,
            "ok_batches": ok_batches,
            "error_samples": list(error_samples or [])[:3],
            "timestamp": timestamp or time.time(),
        }
        self.http_covered_intervals.append(entry)
        if len(self.http_covered_intervals) > 100:
            self.http_covered_intervals.pop(0)
        self.recent_http_polls.append(entry)
        if len(self.recent_http_polls) > 20:
            self.recent_http_polls.pop(0)
        if not is_error:
            for b in range(from_block, to_block + 1):
                self.http_covered_blocks.add(b)
        self.last_http_polled_block = to_block

    def record_whitelist_empty(self, event_name: str):
        self.whitelist_empty_events[event_name] = (
            self.whitelist_empty_events.get(event_name, 0) + 1
        )

    def record_whitelist_recall(self, recall_data: Dict[str, Any]):
        self.latest_whitelist_recall = recall_data
        self.whitelist_recall_history.append(recall_data)
        if len(self.whitelist_recall_history) > 50:
            self.whitelist_recall_history.pop(0)

    def set_whitelist_size(self, size: int):
        self.whitelist_size = size

    def get_http_coverage_summary(self, current_time: Optional[float] = None) -> Dict[str, Any]:
        now = current_time if current_time is not None else time.time()
        http_lag_sec = None
        if self.latest_head_timestamp is not None and self.last_http_polled_block is not None:
            if self.latest_head_block is not None:
                blocks_lag = max(0, self.latest_head_block - self.last_http_polled_block)
                http_lag_sec = round(blocks_lag * 3.0, 1)
        elif self.last_http_polled_block is not None and self.recent_http_polls:
            last_poll_time = self.recent_http_polls[-1].get("timestamp", now)
            http_lag_sec = round(now - last_poll_time, 1)

        return {
            "coverage_scope_notice": "HTTP 类仅覆盖白名单地址，白名单外的池不在覆盖内",
            "last_polled_block": self.last_http_polled_block,
            "http_lag_sec": http_lag_sec,
            "whitelist_size": self.whitelist_size,
            "whitelist_empty_events": dict(self.whitelist_empty_events),
            "total_http_covered_blocks": len(self.http_covered_blocks),
            "http_covered_intervals": self.http_covered_intervals[-50:],
            "recent_polls": self.recent_http_polls[-10:],
            "latest_whitelist_recall": self.latest_whitelist_recall,
        }

    def on_connection_connected(self, conn_idx: int):
        """Marks a specific WS connection as connected/reconnected."""
        self.active_connections.add(conn_idx)
        self.failed_connections.pop(conn_idx, None)
        if conn_idx < self.total_log_subscriptions:
            self.active_subscriptions.add(conn_idx)
            self.failed_subscriptions.pop(conn_idx, None)

        if self.initial_head_block is not None:
            self.connection_reconnect_counts[conn_idx] = (
                self.connection_reconnect_counts.get(conn_idx, 0) + 1
            )
            self.ws_reconnect_count += 1
            self.connection_reconnect_pending[conn_idx] = True
            self.reconnect_pending_flag = True

    def on_connection_disconnected(self, conn_idx: int, reason: str = "disconnected"):
        """Marks a specific WS connection as disconnected and downgrades interrupted head block with conn_{conn_idx} in reason."""
        self.active_connections.discard(conn_idx)
        self.failed_connections[conn_idx] = reason
        self.connection_reconnect_pending[conn_idx] = True
        self.reconnect_pending_flag = True

        if conn_idx < self.total_log_subscriptions:
            self.active_subscriptions.discard(conn_idx)
            self.failed_subscriptions[conn_idx] = reason

        # If connection dropped after latest_head_block, latest_head_block was not unbroken after it
        if self.latest_head_block is not None:
            if self.latest_head_block in self.covered_ws_blocks:
                self.covered_ws_blocks.remove(self.latest_head_block)
                self.gap_blocks.add(self.latest_head_block)
                self._record_gap(
                    self.latest_head_block,
                    self.latest_head_block,
                    f"conn_{conn_idx}_{reason}_post_head",
                )

    def on_ws_connected(self, conn_idx: Optional[int] = None):
        if conn_idx is not None:
            self.on_connection_connected(conn_idx)
            return
        if self.initial_head_block is not None:
            self.ws_reconnect_count += 1
            self.reconnect_pending_flag = True
            for i in range(self.total_connections):
                self.connection_reconnect_pending[i] = True
                self.connection_reconnect_counts[i] = (
                    self.connection_reconnect_counts.get(i, 0) + 1
                )
        self.active_connections = set(range(self.total_connections))
        self.failed_connections.clear()
        self.active_subscriptions = set(range(self.total_log_subscriptions))
        self.failed_subscriptions.clear()

    def on_subscription_active(self, sub_idx: int):
        self.active_subscriptions.add(sub_idx)
        self.failed_subscriptions.pop(sub_idx, None)
        if sub_idx < self.total_connections:
            self.active_connections.add(sub_idx)
            self.failed_connections.pop(sub_idx, None)

    def on_subscription_disconnected(self, sub_idx: int, reason: str = "disconnected"):
        """Marks a specific subscription/connection as failed/disconnected and records GAP with conn and sub identifier."""
        self.active_subscriptions.discard(sub_idx)
        self.failed_subscriptions[sub_idx] = reason
        if sub_idx < self.total_connections:
            self.active_connections.discard(sub_idx)
            self.failed_connections[sub_idx] = reason
            self.connection_reconnect_pending[sub_idx] = True
        self.reconnect_pending_flag = True

        # If connection/subscription dropped after latest_head_block, latest_head_block was not unbroken after it
        if self.latest_head_block is not None:
            if self.latest_head_block in self.covered_ws_blocks:
                self.covered_ws_blocks.remove(self.latest_head_block)
                self.gap_blocks.add(self.latest_head_block)
                self._record_gap(
                    self.latest_head_block,
                    self.latest_head_block,
                    f"conn_{sub_idx}_subscription_{sub_idx}_{reason}_post_head",
                )

    def on_ws_disconnected(self, reason: str = "ws_disconnect", conn_idx: Optional[int] = None):
        if conn_idx is not None:
            self.on_connection_disconnected(conn_idx, reason)
            return
        self.reconnect_pending_flag = True
        self.active_connections.clear()
        self.active_subscriptions.clear()
        # If connection dropped after latest_head_block, latest_head_block was not unbroken after it
        if self.latest_head_block is not None:
            if self.latest_head_block in self.covered_ws_blocks:
                self.covered_ws_blocks.remove(self.latest_head_block)
                self.gap_blocks.add(self.latest_head_block)
                self._record_gap(
                    self.latest_head_block,
                    self.latest_head_block,
                    f"{reason}_post_head",
                )

    def _build_subscription_gap_reason(self) -> str:
        if self.failed_connections:
            parts = [f"conn_{k}_sub_{k}_{v}" for k, v in sorted(self.failed_connections.items())]
            return f"connection_disconnect:{','.join(parts)}"
        missing_conns = sorted(set(range(self.total_connections)) - self.active_connections)
        if missing_conns:
            parts = [f"conn_{k}_sub_{k}_inactive" for k in missing_conns]
            return f"connection_inactive:{','.join(parts)}"
        reconn_conns = sorted(k for k, p in self.connection_reconnect_pending.items() if p)
        if reconn_conns:
            parts = [f"conn_{k}_reconnected" for k in reconn_conns]
            return f"ws_disconnect_or_subscription_rebuilt:{','.join(parts)}"
        if self.failed_subscriptions:
            parts = [f"conn_{k}_sub_{k}_{v}" for k, v in sorted(self.failed_subscriptions.items())]
            return f"subscription_disconnect:{','.join(parts)}"
        missing = sorted(set(range(self.total_log_subscriptions)) - self.active_subscriptions)
        if missing:
            parts = [f"conn_{k}_sub_{k}_inactive" for k in missing]
            return f"subscription_inactive:{','.join(parts)}"
        return "ws_disconnect_or_subscription_rebuilt"

    def _record_gap(self, start_block: int, end_block: int, reason: str):
        if start_block > end_block:
            return
        span = end_block - start_block + 1
        entry = {
            "start_block": start_block,
            "end_block": end_block,
            "span": span,
            "reason": reason,
            "backfilled": False,
        }
        self.gap_intervals.append(entry)
        if len(self.gap_intervals) > 100:
            self.gap_intervals.pop(0)

    def on_header(
        self,
        block_num: int,
        block_hash: str,
        parent_hash: Optional[str] = None,
        timestamp: Optional[int] = None,
        wall_ns: Optional[int] = None,
    ):
        # REORG check
        prev_hashes = self.seen_block_hashes.get(block_num, set())
        if prev_hashes and (block_hash not in prev_hashes):
            self.reorg_count += 1
            self.reorg_events.append(
                {
                    "block_number": block_num,
                    "previous_hashes": list(prev_hashes),
                    "new_hash": block_hash,
                    "wall_ns": wall_ns or time.time_ns(),
                }
            )
            if len(self.reorg_events) > 50:
                self.reorg_events.pop(0)
        self.seen_block_hashes.setdefault(block_num, set()).add(block_hash)

        all_conns_active = len(self.active_connections) == self.total_connections
        all_subs_active = len(self.active_subscriptions) == self.total_log_subscriptions
        all_healthy = (
            all_conns_active
            and all_subs_active
            and not self.failed_connections
            and not self.failed_subscriptions
        )
        any_reconn_pending = self.reconnect_pending_flag or any(
            self.connection_reconnect_pending.values()
        )

        # Baseline head
        if self.initial_head_block is None:
            self.initial_head_block = block_num
            self.latest_head_block = block_num
            self.latest_head_timestamp = timestamp
            if all_healthy and not any_reconn_pending:
                self.covered_ws_blocks.add(block_num)
            else:
                self.gap_blocks.add(block_num)
                self._record_gap(block_num, block_num, self._build_subscription_gap_reason())
            self.reconnect_pending_flag = False
            for k in self.connection_reconnect_pending:
                self.connection_reconnect_pending[k] = False
            return

        if block_num <= self.latest_head_block:
            # Reorg or duplicate header
            return

        last = self.latest_head_block
        self.latest_head_block = block_num
        self.latest_head_timestamp = timestamp

        if not all_healthy:
            gap_reason = self._build_subscription_gap_reason()
            for b in range(last + 1, block_num + 1):
                self.gap_blocks.add(b)
            self._record_gap(last + 1, block_num, gap_reason)
        elif any_reconn_pending:
            # Disconnect or subscription rebuild occurred between last and block_num
            # Blocks last+1 to block_num are marked GAP
            gap_reason = self._build_subscription_gap_reason()
            for b in range(last + 1, block_num + 1):
                self.gap_blocks.add(b)
            self._record_gap(
                last + 1, block_num, gap_reason
            )
            self.reconnect_pending_flag = False
            for k in self.connection_reconnect_pending:
                self.connection_reconnect_pending[k] = False
        else:
            if block_num > last + 1:
                # Block number jumped on unbroken WS connections
                for b in range(last + 1, block_num):
                    self.gap_blocks.add(b)
                self._record_gap(last + 1, block_num - 1, "block_number_jump")
                self.covered_ws_blocks.add(block_num)
            else:
                # Sequential continuous block across all unbroken connections
                self.covered_ws_blocks.add(block_num)

    def on_backfill_success(self, block_num: int):
        if block_num in self.gap_blocks:
            self.gap_blocks.remove(block_num)
            self.covered_http_backfill_blocks.add(block_num)

        # Update gap intervals
        for g in self.gap_intervals:
            if g["start_block"] <= block_num <= g["end_block"]:
                if all(
                    b in self.covered_http_backfill_blocks
                    for b in range(g["start_block"], g["end_block"] + 1)
                ):
                    g["backfilled"] = True

    def get_eligible_backfill_blocks(self) -> List[int]:
        """Returns sorted list of block numbers in short gaps eligible for HTTP backfill."""
        if self.latest_head_block is None:
            return []
        eligible: Set[int] = set()
        for g in self.gap_intervals:
            if g.get("backfilled"):
                continue
            span = g["span"]
            start_block = g["start_block"]
            distance_to_head = self.latest_head_block - start_block
            if (
                span <= self.max_backfill_blocks
                and distance_to_head <= self.max_backfill_blocks
            ):
                for b in range(start_block, g["end_block"] + 1):
                    if b in self.gap_blocks:
                        eligible.add(b)
        return sorted(eligible)

    def compute_summary(self) -> Dict[str, Any]:
        """Computes coverage metrics adhering strictly to Anti-Falsification Rules 1, 2, 3."""
        if self.initial_head_block is None or self.latest_head_block is None:
            total_span = 0
        else:
            total_span = self.latest_head_block - self.initial_head_block + 1

        ws_count = len(self.covered_ws_blocks)
        backfill_count = len(self.covered_http_backfill_blocks)
        gap_count = len(self.gap_blocks)
        covered_total = ws_count + backfill_count

        if total_span < 5:
            # Rule 3: Mark DEGENERATE when span < 5
            eval_status = "DEGENERATE"
            coverage_ratio = (
                round(covered_total / total_span, 4) if total_span > 0 else 0.0
            )
            summary_text = (
                f"head_block_span={total_span} < min_threshold=5 (diff={total_span - 5}); "
                f"status=DEGENERATE; excluded from affirmative evaluation per Anti-Falsification Rule 3"
            )
        else:
            coverage_ratio = round(covered_total / total_span, 4)
            diff_from_target = round(coverage_ratio - 0.95, 4)
            eval_status = "PASS" if coverage_ratio >= 0.95 else "FAIL"
            summary_text = (
                f"coverage_ratio={coverage_ratio:.4f} vs target=0.9500 (diff={diff_from_target:+.4f}), "
                f"covered_ws={ws_count}, covered_http_backfill={backfill_count}, "
                f"gap_blocks={gap_count}, total_span={total_span}; status={eval_status}"
            )

        return {
            "initial_head_block": self.initial_head_block,
            "latest_head_block": self.latest_head_block,
            "latest_head_timestamp": self.latest_head_timestamp,
            "head_block_span": total_span,
            "covered_ws_blocks": ws_count,
            "covered_http_backfill_blocks": backfill_count,
            "gap_blocks": gap_count,
            "coverage_ratio": coverage_ratio,
            "evaluation_status": eval_status,
            "summary_text": summary_text,
            "reorg_count": self.reorg_count,
            "ws_reconnect_count": self.ws_reconnect_count,
            "gap_intervals": self.gap_intervals[-100:],
        }


def save_status_atomic(status_path: Path, payload: Dict[str, Any]):
    """
    Writes payload to status_path via a temp-file-then-os.replace atomic swap,
    so a reader (this process's own next read, or the external
    bsc_capture_watchdog.py) never observes a partially-written status file.
    The temp filename is qualified by pid+thread-id (R15-HBFIX): now that
    write_status() can be called concurrently from the heartbeat daemon thread
    and from the main thread's own startup/shutdown writes, two writers must
    never share one temp path (os.replace itself is atomic per-call, but two
    writers racing to open/truncate the SAME temp file could still interleave
    their writes before either replace() happens). Callers still serialize
    actual writes via ForwardCollector._status_io_lock; this is defense in
    depth, not a substitute for that lock.
    """
    status_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = status_path.with_name(
        f".{status_path.name}.{os.getpid()}.{threading.get_ident()}.tmp"
    )
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, status_path)


# ---------------------------------------------------------------------------
# Forward Collector Engine
# ---------------------------------------------------------------------------
class ForwardCollector:
    """
    Forward Block & Log Collector Engine.
    Multi-connection architecture (R14-BSCFWD Round 4):
    Each logs subscription group is assigned an independent WebSocket connection (Connections 0..N-1).
    Connection 0 additionally subscribes to newHeads.

    Architectural Decision & Rationale:
    1. Connection 0 handles newHeads: eliminates duplicating block header transmission N-fold across N sockets.
    2. Single Authoritative Block Clock: avoids out-of-order block arrival and header race arbitration.
    3. Global Block Integrity: BlockCoverageTracker verifies that ALL connections [0..N-1] are unbroken
       and continuously active across every block. Any connection dropping causes that block interval to be marked
       GAP with reason identifying the specific connection index (conn_{idx}).
    4. Independent Reconnection & Backoff: Each connection worker thread manages its own exponential backoff
       without blocking or impacting other connections.
    """

    def __init__(
        self,
        endpoint_alias: str = DEFAULT_ENDPOINT_ALIAS,
        http_url: str = DEFAULT_HTTP_URL,
        ws_url: str = DEFAULT_WS_URL,
        data_dir: Path = DEFAULT_DATA_DIR,
        status_file: Path = DEFAULT_STATUS_FILE,
        max_backfill_blocks: int = 200,
        min_free_gb: float = 20.0,
        max_topics_per_sub: int = DEFAULT_MAX_TOPICS_PER_SUB,
        max_ws_connections: int = DEFAULT_MAX_WS_CONNECTIONS,
        http_topics_per_request: Optional[int] = None,
        rpc_client: Optional[ForwardRpcClient] = None,
        segment_manager: Optional[SegmentManager] = None,
        clock_fn: Callable[[], float] = time.time,
        ws_opener: Optional[Callable[[str], Tuple[Any, bytes]]] = None,
        ws_events: Optional[List[str]] = None,
        http_events: Optional[List[str]] = None,
        http_poll_sec: float = DEFAULT_HTTP_POLL_SEC,
        confirmations: int = DEFAULT_CONFIRMATIONS,
        http_address_batch: int = DEFAULT_HTTP_ADDRESS_BATCH,
        discover_every_sec: float = DEFAULT_DISCOVER_EVERY_SEC,
        whitelist_config: Optional[Path] = None,
        whitelist_file: Optional[Path] = None,
        whitelist_mgr: Optional[WhitelistManager] = None,
        stall_sec: float = DEFAULT_STALL_SEC,
        reconnect_base_backoff_sec: float = DEFAULT_RECONNECT_BASE_BACKOFF_SEC,
        reconnect_max_backoff_sec: float = DEFAULT_RECONNECT_MAX_BACKOFF_SEC,
        reconnect_stable_sec: float = DEFAULT_RECONNECT_STABLE_SEC,
        global_rate_limit_per_sec: float = DEFAULT_GLOBAL_RATE_LIMIT_PER_SEC,
        rate_limiter: Optional[GlobalRateLimiter] = None,
        sleep_fn: Callable[[float], None] = time.sleep,
        stall_supervisor_tick_sec: float = DEFAULT_STALL_SUPERVISOR_TICK_SEC,
        max_consecutive_header_stalls: int = DEFAULT_MAX_CONSECUTIVE_HEADER_STALLS,
        heartbeat_interval_sec: float = DEFAULT_HEARTBEAT_INTERVAL_SEC,
    ):
        self.endpoint_alias = endpoint_alias
        self.http_url = http_url
        self.ws_url = ws_url
        self.status_file = Path(status_file)
        self.max_backfill_blocks = max_backfill_blocks
        if segment_manager is not None and min_free_gb == 20.0:
            self.min_free_gb = segment_manager.min_free_gb
        else:
            self.min_free_gb = float(min_free_gb)
        self.max_topics_per_sub = int(max_topics_per_sub)
        self.max_ws_connections = int(max_ws_connections)
        self.http_topics_per_request = (
            int(http_topics_per_request) if http_topics_per_request else None
        )
        self.clock_fn = clock_fn
        self.sleep_fn = sleep_fn
        self.ws_opener = ws_opener

        # --- Watchdog config (see GlobalRateLimiter / DEFAULT_STALL_SEC docs above) ---
        self.stall_sec = float(stall_sec)
        self.reconnect_base_backoff_sec = float(reconnect_base_backoff_sec)
        self.reconnect_max_backoff_sec = float(reconnect_max_backoff_sec)
        self.reconnect_stable_sec = float(reconnect_stable_sec)
        self.rate_limiter = rate_limiter or GlobalRateLimiter(
            max_rate_per_sec=global_rate_limit_per_sec,
            clock_fn=clock_fn,
            sleep_fn=sleep_fn,
        )
        # Only updated when *real* header/log data is processed (never on ping/pong
        # keepalive frames or subscribe acks) -- this is the fix for "heartbeat keeps
        # ticking but data doesn't move": a status file whose updated_at looked fresh
        # while the actual capture had been dead for 73 minutes.
        self.last_header_at: Optional[float] = None
        self.conn_last_data_at: Dict[int, float] = {}
        self.stall_events: List[Dict[str, Any]] = []
        self.reconnect_events: List[Dict[str, Any]] = []
        self._reconnect_timestamps: List[float] = []

        # --- R14-BSCSTALL: independent supervisor thread state ---
        # conn_stall_handled[i] is True once the supervisor (or, if it still wins
        # the race, the connection's own loop) has already recorded/actioned the
        # CURRENT staleness episode for connection i, so a slow-ticking supervisor
        # doesn't fire twice for one incident; it is reset to False the moment
        # connection i (re)connects (see _conn_worker), giving the new connection
        # a fresh stall_sec grace period, matching conn_last_data_at's reset.
        self.stall_supervisor_tick_sec = float(stall_supervisor_tick_sec)
        self.max_consecutive_header_stalls = int(max_consecutive_header_stalls)
        self.conn_stall_handled: Dict[int, bool] = {}
        self._forced_close_reason: Dict[int, str] = {}
        self.consecutive_header_stalls: int = 0
        self.give_up: bool = False
        self.give_up_reason: Optional[str] = None
        self._supervisor_thread: Optional[threading.Thread] = None

        self.ws_events: List[str] = (
            list(ws_events) if ws_events is not None else list(DEFAULT_WS_EVENTS)
        )
        self.http_events: List[str] = (
            list(http_events) if http_events is not None else list(DEFAULT_HTTP_EVENTS)
        )
        self.ws_topics: List[str] = [
            EVENT_BY_NAME[n].topic0 for n in self.ws_events if n in EVENT_BY_NAME
        ]
        self.http_topics: List[str] = [
            EVENT_BY_NAME[n].topic0 for n in self.http_events if n in EVENT_BY_NAME
        ]

        self.subscription_groups: List[List[str]] = chunk_topics(
            self.ws_topics, self.max_topics_per_sub
        )
        self.num_connections = len(self.subscription_groups)
        if self.num_connections > self.max_ws_connections:
            raise ValueError(
                f"Required WS connections ({self.num_connections}) exceeds max_ws_connections ({self.max_ws_connections})"
            )

        self.client = rpc_client or ForwardRpcClient(
            min_interval_sec=5.0, global_limiter=self.rate_limiter
        )
        self.segment_mgr = segment_manager or SegmentManager(
            data_dir=data_dir,
            min_free_gb=self.min_free_gb,
            max_topics_per_sub=self.max_topics_per_sub,
            subscription_groups=self.subscription_groups,
            ws_events=self.ws_events,
            http_events=self.http_events,
        )
        self.tracker = BlockCoverageTracker(
            max_backfill_blocks=max_backfill_blocks,
            total_log_subscriptions=len(self.subscription_groups),
            total_connections=self.num_connections,
        )

        self.http_poll_sec = float(http_poll_sec)
        self.confirmations = int(confirmations)
        self.http_address_batch = int(http_address_batch)
        # Process-local, only-ever-shrinks batch size actually used to split
        # whitelist addresses in poll_http_events. Starts equal to
        # http_address_batch; halved (floor, min 1) on an observed HTTP 403 --
        # see _fetch_http_logs_batch. Never grows back on its own within this
        # process's lifetime.
        self.effective_http_address_batch: int = int(http_address_batch)
        self.batch_adjustment_events: List[Dict[str, Any]] = []
        self.discover_every_sec = float(discover_every_sec)
        self.whitelist_mgr = whitelist_mgr or WhitelistManager(
            config_path=whitelist_config,
            whitelist_file=whitelist_file,
            clock_fn=clock_fn,
        )
        self.tracker.set_whitelist_size(len(self.whitelist_mgr.get_all_addresses()))

        self.last_http_poll_time: float = 0.0
        self.last_discover_time: float = 0.0
        self.last_http_polled_block: Optional[int] = None

        self.lock = threading.Lock()
        self.conn_sockets: Dict[int, Any] = {}
        self.conn_threads: List[threading.Thread] = []
        self.conn_backoffs: Dict[int, float] = {
            i: 1.0 for i in range(self.num_connections)
        }
        self.conn_stall_handled = {i: False for i in range(self.num_connections)}

        self.sub_id_to_idx: Dict[str, int] = {}
        self.idx_to_sub_id: Dict[int, Optional[str]] = {
            i: None for i in range(self.num_connections)
        }
        self.per_sub_counts: Dict[int, int] = {
            i: 0 for i in range(self.num_connections)
        }

        self.last_status_write_time: float = 0.0
        self.running: bool = False

        # --- R15-HBFIX2: watchdog cold-start blind spot ---
        # Smoke-test finding: a second capture process on the same publicnode
        # IP whose WS never received a single header (latest_head_block stays
        # None, last_header_at stays None forever) was reported OK by
        # bsc_capture_watchdog.py's head_stale check, because that check only
        # judged staleness relative to an ALREADY-seen header -- "never seen
        # one at all" fell through as UNKNOWN, not STALE. Recorded once here
        # (process construction time, which is when main() actually
        # instantiates the collector right before run_forward -- close enough
        # to "process start" for a many-minutes-scale staleness judgment) so
        # the status file can always answer "how long has this process been
        # running with zero headers ever received", independent of whether
        # last_header_at itself has ever been set.
        #
        # Deliberately real wall-clock time (datetime.now(timezone.utc)), NOT
        # self.clock_fn(): clock_fn is injectable and in tests is often a
        # MockClock starting from an arbitrary small value (e.g. 1000.0) used
        # purely for elapsed-time math -- formatting that value as a Unix
        # epoch timestamp would print a bogus 1970-ish date. This field is
        # consumed by the external watchdog as an ABSOLUTE UTC instant (it
        # parses it and diffs against real `now`), so it must be captured
        # from the real clock, exactly like updated_at_utc already is,
        # regardless of what clock_fn is used for internal duration math.
        self.process_started_at_utc: datetime = datetime.now(timezone.utc)

        # --- R15-HBFIX: heartbeat decoupled from the main loop ---
        self.heartbeat_interval_sec = float(heartbeat_interval_sec)
        # Guards the actual save_status_atomic() call specifically (not the
        # broader self.lock, which is held only while snapshotting state into
        # status_obj): the heartbeat thread and any direct write_status() call
        # (startup, shutdown, tests) must never have two file writes for the
        # same status_file in flight at once.
        self._status_io_lock = threading.Lock()
        self._heartbeat_thread: Optional[threading.Thread] = None
        self._heartbeat_stop_event = threading.Event()
        # Set only by _handle_sigterm (i.e. only means "a stop signal was
        # actually received"), deliberately distinct from self.running: many
        # existing unit tests call poll_http_events()/backfill_short_gaps()
        # directly with self.running still at its default False (they are not
        # exercising run_forward's loop lifecycle at all), so gating the
        # in-progress-batch early-exit checks below on self.running itself
        # would incorrectly short-circuit those calls to zero work.
        self._stop_requested = threading.Event()

        # --- R15-HBFIX: main-loop liveness/phase tracking ---
        # Updated only by the main loop (run_forward), read (under self.lock)
        # by write_status() so the status file can distinguish "the whole
        # process is dead" (heartbeat thread itself stops -- genuinely fatal)
        # from "the main loop is inside a long discover/http_poll/backfill
        # round" (expected, and now harmless since the heartbeat thread keeps
        # ticking regardless) from "the main loop has been stuck in one phase
        # far longer than any real round should take" (main_loop_stuck --
        # see bsc_capture_watchdog.py).
        self.main_loop_phase: str = "idle"
        self.main_loop_phase_started_at: float = self.clock_fn()
        # Real wall-clock companion to main_loop_phase_started_at (clock_fn-
        # based, used only for elapsed-time subtraction) -- purely
        # diagnostic/human-facing in the status file, kept on the real clock
        # for the same reason process_started_at_utc is (see its comment
        # above): clock_fn can be a MockClock in tests, and formatting THAT
        # value as an absolute epoch timestamp would print a bogus date.
        self.main_loop_phase_started_at_utc: datetime = datetime.now(timezone.utc)
        self.main_loop_last_tick_utc: Optional[str] = None
        self.last_discover_duration_sec: Optional[float] = None
        self.last_http_poll_duration_sec: Optional[float] = None
        self.last_http_poll_batch_count: Optional[int] = None
        self.last_backfill_duration_sec: Optional[float] = None

        # Previous SIGTERM handler, saved/restored around run_forward() so
        # installing ours doesn't leak into other code sharing this process
        # (e.g. multiple collectors/tests in one interpreter).
        self._prev_sigterm_handler = None

    def on_connection_connected(self, conn_idx: int):
        with self.lock:
            self.tracker.on_connection_connected(conn_idx)

    def on_connection_disconnected(self, conn_idx: int, reason: str = "disconnected"):
        with self.lock:
            self.tracker.on_connection_disconnected(conn_idx, reason=reason)

    def _record_stall_event(self, conn_idx: int, age_sec: float, kind: str) -> None:
        """Records a watchdog-detected stall (no new header/message for > stall_sec)
        so it shows up verbatim in the status file's stall_events, per the
        requirement that stalls/reconnects be recorded truthfully rather than
        papered over by a heartbeat that keeps ticking regardless."""
        now = self.clock_fn()
        entry = {
            "detected_at_utc": datetime.now(timezone.utc).isoformat(),
            "conn_idx": conn_idx,
            "kind": kind,  # "no_new_header" (conn 0) or "no_new_message" (other conns)
            "age_sec": round(age_sec, 2),
            "threshold_sec": self.stall_sec,
        }
        with self.lock:
            self.stall_events.append(entry)
            if len(self.stall_events) > 100:
                self.stall_events.pop(0)
        self._log_event(
            f"stall detected conn={conn_idx} kind={kind} age_sec={entry['age_sec']} "
            f"threshold_sec={self.stall_sec}"
        )

    def _record_reconnect(self, conn_idx: int, reason: str, connected_duration_sec: float, next_backoff_sec: float) -> None:
        """Records every reconnect (success or failure) so reconnect_rate_per_min in
        the status file is computed from ground truth, not inferred."""
        now = self.clock_fn()
        with self.lock:
            self._reconnect_timestamps.append(now)
            # Keep only the trailing 10 minutes; reconnect_rate_per_min only needs 60s
            # but a slightly longer window lets a human sanity-check the trend too.
            cutoff = now - 600.0
            self._reconnect_timestamps = [t for t in self._reconnect_timestamps if t >= cutoff]
            entry = {
                "at_utc": datetime.now(timezone.utc).isoformat(),
                "conn_idx": conn_idx,
                "reason": reason,
                "connected_duration_sec": round(connected_duration_sec, 2),
                "backoff_reset": connected_duration_sec >= self.reconnect_stable_sec,
                "next_backoff_sec": round(next_backoff_sec, 2),
            }
            self.reconnect_events.append(entry)
            if len(self.reconnect_events) > 100:
                self.reconnect_events.pop(0)
        self._log_event(
            f"reconnect conn={conn_idx} reason={reason} "
            f"connected_duration_sec={entry['connected_duration_sec']} "
            f"next_backoff_sec={entry['next_backoff_sec']} backoff_reset={entry['backoff_reset']}"
        )

    def get_reconnect_rate_per_min(self) -> float:
        """Reconnects observed in the trailing 60s, scaled to a per-minute rate.
        Trailing-window count rather than a lifetime average, so a storm shows up
        immediately instead of being diluted by however long the process has run."""
        now = self.clock_fn()
        with self.lock:
            count_last_60s = sum(1 for t in self._reconnect_timestamps if now - t <= 60.0)
        return float(count_last_60s)

    def _set_main_loop_phase(self, phase: str) -> None:
        """
        Records which main-loop phase (idle/discover/http_poll/backfill) is
        currently executing, and when it started, under self.lock so
        write_status() (running on the heartbeat thread) always reads a
        consistent (phase, started_at) pair rather than a torn read.
        """
        with self.lock:
            self.main_loop_phase = phase
            self.main_loop_phase_started_at = self.clock_fn()
            self.main_loop_phase_started_at_utc = datetime.now(timezone.utc)

    def _handle_sigterm(self, signum, frame) -> None:
        """
        SIGTERM handler (R15-HBFIX). Before this existed, this process had NO
        signal.signal() registration for SIGTERM at all, so systemd's default
        `systemctl stop` (SIGTERM) used Python's default disposition for that
        signal, which terminates the process IMMEDIATELY -- the run_forward()
        `finally` block (which calls segment_mgr.close() to gzip-flush and
        seal the active segment) never ran, leaving the in-progress .gz
        segment's tail truncated/unreadable. Setting self.running = False here
        makes the main loop's `while self.running:` condition fail on its next
        check, so it falls through to `finally` and closes the segment
        properly instead of being killed out from under itself. This does NOT
        preempt a discover/http_poll/backfill call already in progress (see
        the internal self._stop_requested checks added to poll_http_events
        and backfill_short_gaps' block loops for that -- best-effort, not a
        hard preemption guarantee for a call already blocked inside a single
        network request).
        """
        self._log_event(f"received signal {signum}; requesting graceful stop")
        self._stop_requested.set()
        self.running = False

    def write_status(self):
        now = self.clock_fn()
        with self.lock:
            summary = self.tracker.compute_summary()
            latest_ts = summary["latest_head_timestamp"]
            local_lag_sec = (
                round(now - latest_ts, 1) if latest_ts is not None else None
            )

            free_gb = self.segment_mgr.get_free_disk_gb()
            status_label = (
                "DISK_GUARD_TRIPPED"
                if self.segment_mgr.disk_guard_tripped
                else ("RUNNING" if self.running else "STOPPED")
            )

            # Watchdog fields. Computed inline (not via the self.lock-acquiring helper
            # methods) because write_status already holds self.lock and Lock is not
            # reentrant. last_header_at/conn_last_data_at are advanced ONLY when real
            # header/log data is processed (see process_header/process_log below), so
            # last_header_age_sec genuinely reflects data staleness, not just "the
            # process is still alive and the read loop is still ticking".
            last_header_age_sec = (
                round(now - self.last_header_at, 2)
                if self.last_header_at is not None
                else None
            )
            reconnect_rate_per_min = float(
                sum(1 for t in self._reconnect_timestamps if now - t <= 60.0)
            )
            watchdog_obj = {
                "stall_sec_threshold": self.stall_sec,
                "last_header_age_sec": last_header_age_sec,
                "conn_last_data_age_sec": {
                    str(i): round(now - t, 2)
                    for i, t in self.conn_last_data_at.items()
                },
                "stall_events_total": len(self.stall_events),
                "stall_events_recent": self.stall_events[-20:],
                "reconnect_rate_per_min": reconnect_rate_per_min,
                "reconnect_events_recent": self.reconnect_events[-20:],
                "reconnect_backoff": {
                    "base_sec": self.reconnect_base_backoff_sec,
                    "max_sec": self.reconnect_max_backoff_sec,
                    "stable_sec_to_reset": self.reconnect_stable_sec,
                },
                "global_rate_limiter": self.rate_limiter.get_stats(),
                # R14-BSCSTALL: independent supervisor thread state, so a human (or
                # the external bsc_capture_watchdog.py) can see the give-up counter
                # approaching its limit before the process actually exits non-zero.
                "supervisor": {
                    "tick_sec": self.stall_supervisor_tick_sec,
                    "consecutive_header_stalls": self.consecutive_header_stalls,
                    "max_consecutive_header_stalls": self.max_consecutive_header_stalls,
                    "give_up": self.give_up,
                    "give_up_reason": self.give_up_reason,
                },
                # R15-HBFIX: main-loop liveness, independent of the heartbeat
                # thread that is now writing this very field. main_loop_phase_
                # duration_sec is computed fresh HERE (now - phase_started_at),
                # same discipline as last_header_age_sec above, so it always
                # reflects true elapsed time in the current phase rather than a
                # value that was only accurate at some earlier write.
                "main_loop": {
                    "heartbeat_interval_sec": self.heartbeat_interval_sec,
                    "main_loop_last_tick_utc": self.main_loop_last_tick_utc,
                    "main_loop_phase": self.main_loop_phase,
                    "main_loop_phase_started_at_utc": (
                        self.main_loop_phase_started_at_utc.isoformat()
                        if self.main_loop_phase_started_at_utc is not None
                        else None
                    ),
                    "main_loop_phase_duration_sec": (
                        round(now - self.main_loop_phase_started_at, 2)
                        if self.main_loop_phase_started_at is not None
                        else None
                    ),
                    "last_discover_duration_sec": self.last_discover_duration_sec,
                    "last_http_poll_duration_sec": self.last_http_poll_duration_sec,
                    "last_http_poll_batch_count": self.last_http_poll_batch_count,
                    "last_backfill_duration_sec": self.last_backfill_duration_sec,
                },
            }

            status_obj = {
                "schema_version": "bsc-forward-capture-status/1.0",
                "updated_at_utc": datetime.now(timezone.utc).isoformat(),
                # R15-HBFIX2: always present (set at collector construction
                # time -- see self.process_started_at), independent of
                # whether a header has ever been received, so the external
                # watchdog can judge "never received a header AND has been
                # running a long time" as distinct from "just started".
                "process_started_at_utc": self.process_started_at_utc.isoformat(),
                "status": status_label,
                "endpoint_alias": self.endpoint_alias,
                "http_url": self.http_url,
                "ws_url": self.ws_url,
                "disk_guard_tripped": self.segment_mgr.disk_guard_tripped,
                "min_free_gb_threshold": self.min_free_gb,
                "free_disk_gb": round(free_gb, 2),
                "latest_head_block": summary["latest_head_block"],
                "latest_head_timestamp": summary["latest_head_timestamp"],
                "local_lag_sec": local_lag_sec,
                "head_block_span": summary["head_block_span"],
                "covered_ws_blocks": summary["covered_ws_blocks"],
                "covered_http_backfill_blocks": summary["covered_http_backfill_blocks"],
                "gap_blocks": summary["gap_blocks"],
                "coverage_ratio": summary["coverage_ratio"],
                "coverage_evaluation": summary["evaluation_status"],
                "coverage_summary": summary["summary_text"],
                "reorg_count": summary["reorg_count"],
                "reorg_events": self.tracker.reorg_events[-10:],
                "gap_intervals": summary["gap_intervals"],
                "ws_reconnect_count": summary["ws_reconnect_count"],
                "watchdog": watchdog_obj,
                "max_ws_connections": self.max_ws_connections,
                "total_ws_connections": self.num_connections,
                "active_connections": sorted(list(self.tracker.active_connections)),
                "failed_connections": dict(self.tracker.failed_connections),
                "connection_reconnect_counts": dict(self.tracker.connection_reconnect_counts),
                "bytes_written": self.segment_mgr.total_bytes_written,
                "endpoint_metrics": self.client.get_endpoint_stats(self.endpoint_alias),
                "effective_http_address_batch": self.effective_http_address_batch,
                "http_batch_adjustment_events": self.batch_adjustment_events[-20:],
                "event_classification": {
                    "ws_events": self.ws_events,
                    "http_events": self.http_events,
                    "ws_capture_mode": "websocket_subscription",
                    "http_capture_mode": "http_address_whitelist_polling",
                },
                "http_coverage": self.tracker.get_http_coverage_summary(current_time=now),
                "subscribed_topics": {
                    "topic_set_sha256": self.segment_mgr.topic_set_sha256,
                    "topic_catalog": TOPIC_CATALOG,
                    "topic_hashes": self.ws_topics,
                    "subscription_groups": self.subscription_groups,
                    "per_sub_counts": self.per_sub_counts,
                },
            }
        with self._status_io_lock:
            save_status_atomic(self.status_file, status_obj)
        self.last_status_write_time = now

    def _heartbeat_loop(self) -> None:
        """
        R15-HBFIX independent heartbeat/status-write thread. Runs on its own
        schedule (every heartbeat_interval_sec, default 20s, always <= 30s per
        spec), completely decoupled from whatever the main loop
        (run_forward's while-loop) is currently doing -- this is the fix for
        the 2026-09-25 09:42/10:19 UTC false-positive restarts, where the main
        loop's own synchronous discover/http_poll/backfill sequence could
        block past the external watchdog's 180s stale-heartbeat threshold even
        while WS data was still flowing. Mirrors _stall_supervisor_loop's
        pattern (own daemon thread, `while self.running`, clock_fn/sleep_fn
        injectable for tests) for the same reason: it must keep ticking
        regardless of what any other thread's call stack is doing.
        """
        while self.running:
            try:
                self.write_status()
            except Exception as e:
                # A heartbeat write failing must never kill the heartbeat
                # thread itself (that would silently reintroduce the exact
                # staleness this thread exists to prevent) -- log and keep
                # ticking.
                self._log_event(
                    f"heartbeat write_status() failed: {type(e).__name__}: {e}"
                )
            self._heartbeat_stop_event.wait(self.heartbeat_interval_sec)

    def process_header(self, header_data: Dict[str, Any], source: str = "ws"):
        raw_num = header_data.get("number")
        if raw_num is None:
            return
        block_num = (
            int(raw_num, 16) if isinstance(raw_num, str) else int(raw_num)
        )
        block_hash = str(header_data.get("hash", "")).lower()
        parent_hash = str(header_data.get("parentHash", "")).lower()

        raw_ts = header_data.get("timestamp")
        timestamp = (
            int(raw_ts, 16)
            if isinstance(raw_ts, str)
            else (int(raw_ts) if raw_ts is not None else None)
        )
        wall_ns = time.time_ns()

        with self.lock:
            # Watchdog: advance last_header_at ONLY here, i.e. only when a real header
            # was decoded -- never on ping/pong keepalives or subscribe acks, which are
            # handled elsewhere and never reach process_header/process_log at all.
            self.last_header_at = self.clock_fn()
            self.conn_last_data_at[0] = self.last_header_at
            # A real header is proof of life for the header connection: whatever
            # give-up counter the supervisor has been accumulating no longer
            # applies, since capture has genuinely resumed.
            self.consecutive_header_stalls = 0

            self.tracker.on_header(
                block_num=block_num,
                block_hash=block_hash,
                parent_hash=parent_hash,
                timestamp=timestamp,
                wall_ns=wall_ns,
            )

            record: Dict[str, Any] = dict(header_data)
            for key in (
                "number",
                "hash",
                "parentHash",
                "timestamp",
                "miner",
                "gasUsed",
                "gasLimit",
                "baseFeePerGas",
                "extraData",
            ):
                record.setdefault(key, header_data.get(key))

            record.update({
                "record_type": "header",
                "address": record.get("address", None),
                "topics": record.get("topics", []),
                "data": record.get("data", None),
                "blockNumber": hex(block_num),
                "blockHash": block_hash,
                "parentHash": parent_hash,
                "timestamp": hex(timestamp) if timestamp is not None else None,
                "transactionHash": record.get("transactionHash", None),
                "transactionIndex": record.get("transactionIndex", None),
                "logIndex": record.get("logIndex", None),
                "removed": bool(record.get("removed", False)),
                "wall_ns": wall_ns,
                "source": source,
                "topic_set_sha256": self.segment_mgr.topic_set_sha256,
            })
            self.segment_mgr.write_record(
                record, timestamp_s=(timestamp if timestamp else None)
            )

    def process_log(
        self,
        log_data: Dict[str, Any],
        source: str = "ws",
        sub_idx: Optional[int] = None,
    ):
        wall_ns = time.time_ns()
        raw_num = log_data.get("blockNumber")
        block_num_hex = (
            hex(raw_num)
            if isinstance(raw_num, int)
            else str(raw_num)
            if raw_num
            else None
        )
        raw_tx_idx = log_data.get("transactionIndex")
        raw_log_idx = log_data.get("logIndex")

        with self.lock:
            if sub_idx is not None and sub_idx in self.per_sub_counts:
                self.per_sub_counts[sub_idx] += 1
            # Watchdog: a real log message is data-progress for its connection too,
            # regardless of whether that connection also carries newHeads.
            if sub_idx is not None:
                self.conn_last_data_at[sub_idx] = self.clock_fn()

            record = {
                "record_type": "log",
                "address": log_data.get("address"),
                "topics": log_data.get("topics", []),
                "data": log_data.get("data"),
                "blockNumber": block_num_hex,
                "blockHash": log_data.get("blockHash"),
                "transactionHash": log_data.get("transactionHash"),
                "transactionIndex": (
                    hex(raw_tx_idx)
                    if isinstance(raw_tx_idx, int)
                    else raw_tx_idx
                ),
                "logIndex": (
                    hex(raw_log_idx)
                    if isinstance(raw_log_idx, int)
                    else raw_log_idx
                ),
                "removed": bool(log_data.get("removed", False)),
                "wall_ns": wall_ns,
                "source": source,
                "sub_index": sub_idx,
            }
            self.segment_mgr.write_record(record)

    def dispatch_ws_message(
        self, conn_idx: int, msg: Dict[str, Any], heads_sub_id: Optional[str] = None
    ) -> Optional[str]:
        """Dispatches a received WebSocket frame from connection conn_idx."""
        msg_id = msg.get("id")
        res = msg.get("result")

        if msg_id == 1 and conn_idx == 0:
            if res:
                heads_sub_id = res
        elif msg_id == 2 or (msg_id is not None and msg_id == 2 + conn_idx):
            if res:
                with self.lock:
                    self.idx_to_sub_id[conn_idx] = res
                    self.sub_id_to_idx[res] = conn_idx
                self.tracker.on_subscription_active(conn_idx)
            else:
                self.tracker.on_subscription_disconnected(
                    conn_idx, reason=f"subscribe_error_{msg.get('error')}"
                )

        elif msg.get("method") == "eth_subscription":
            params = msg.get("params", {})
            sub_id = params.get("subscription")
            result = params.get("result", {})
            if conn_idx == 0 and (sub_id == heads_sub_id or ("parentHash" in result and "number" in result)):
                self.process_header(result, source="ws")
            elif "topics" in result and "logIndex" in result:
                self.process_log(result, source="ws", sub_idx=conn_idx)

        return heads_sub_id

    def backfill_short_gaps(self):
        """Backfills short gaps using HTTP single-block wildcard getLogs (<= 0.2 req/s)."""
        if self.segment_mgr.disk_guard_tripped:
            return

        eligible_blocks = self.tracker.get_eligible_backfill_blocks()
        if self.http_topics_per_request and self.http_topics_per_request > 0:
            batches = chunk_topics(SUBSCRIBED_TOPICS, self.http_topics_per_request)
        else:
            batches = [SUBSCRIBED_TOPICS]

        for b in eligible_blocks:
            if self._stop_requested.is_set():
                # R15-HBFIX graceful stop: see the matching check in
                # poll_http_events for why -- let a SIGTERM-triggered stop
                # finish the segment close sooner instead of draining every
                # remaining eligible backfill block first. Checks
                # _stop_requested, not self.running, for the same reason.
                break
            if self.segment_mgr.get_free_disk_gb() < self.min_free_gb:
                self.segment_mgr.disk_guard_tripped = True
                break

            b_hex = hex(b)
            all_ok = True
            block_logs = []

            for batch in batches:
                try:
                    res = self.client.call(
                        endpoint_alias=self.endpoint_alias,
                        url=self.http_url,
                        method="eth_getLogs",
                        params=[
                            {
                                "fromBlock": b_hex,
                                "toBlock": b_hex,
                                "topics": [batch],
                            }
                        ],
                    )
                    if res.get("ok") and isinstance(res.get("result"), list):
                        block_logs.extend(res["result"])
                    else:
                        all_ok = False
                        break
                except Exception:
                    all_ok = False
                    break

            if all_ok:
                for l in block_logs:
                    self.process_log(l, source="http_backfill")
                self.tracker.on_backfill_success(b)

    def _conn_worker(self, conn_idx: int):
        """
        Owns one WS connection's full lifecycle: connect (rate-limited) -> subscribe
        (rate-limited) -> read loop -> disconnect -> backoff -> retry.

        R14-BSCSTALL: stall DETECTION used to be embedded in this loop's own
        per-iteration age check, which is a structural dead end -- see the
        DEFAULT_STALL_SUPERVISOR_TICK_SEC comment above. Detecting "this thread
        is stuck" from logic that runs ON that same thread only works as long as
        the thread keeps getting scheduled, which is exactly what is in doubt
        during a genuine stall. Detection now lives entirely in the independent
        `_stall_supervisor_loop` (a separate thread, its own monotonic-clock
        schedule); this loop's only remaining watchdog responsibility is to
        react correctly to the supervisor's intervention:
          - A supervisor-forced socket shutdown makes the blocking read below
            raise; this loop must treat that like any other disconnect (record,
            back off per `reconnect_stable_sec`/backoff rules, reconnect) rather
            than swallowing it silently.
          - A perfectly normal, expected read timeout (no data within
            `read_timeout`, i.e. `socket.timeout`/`TimeoutError`) must NOT be
            treated as a connection error: it is simply "no frame this tick".
            The previous code caught `ssl.SSLError` for this purpose, but a
            blocking-mode socket/SSL read timeout actually raises
            `socket.timeout` (an alias of `TimeoutError`, see CPython's
            `ssl`/`socket` docs), which is NOT a subclass of `ssl.SSLError` --
            so every idle-longer-than-2s tick used to fall through to the
            generic `except Exception` and force an unnecessary reconnect. That
            bug is fixed here (both are now explicitly benign); it is unrelated
            to, but adjacent to, the stall-detection redesign above.
        Backoff only resets after `reconnect_stable_sec` of connected,
        non-stalled operation -- never merely because `opener()` returned
        successfully. This is what actually bounds the reconnect rate: a
        connect-then-die loop keeps escalating its own backoff instead of
        resetting to 1s every cycle.
        """
        backoff = self.reconnect_base_backoff_sec
        while self.running:
            ss = None
            heads_sub_id: Optional[str] = None
            connect_time: Optional[float] = None
            disconnect_reason = "unknown"
            try:
                # Connect attempt draws from the shared global budget (see
                # GlobalRateLimiter): this, not the per-connection backoff alone, is
                # what makes a combined WS+HTTP reconnect storm structurally
                # impossible rather than merely unlikely.
                self.rate_limiter.acquire()
                opener = self.ws_opener or open_ws_connection
                ss, _ = opener(self.ws_url, timeout=10.0, read_timeout=2.0)
                connect_time = self.clock_fn()
                with self.lock:
                    self.conn_sockets[conn_idx] = ss
                    # Reset the data-staleness baseline to "now" on every (re)connect
                    # so a fresh connection gets a full stall_sec grace period before
                    # its first message is judged late. Also clear this connection's
                    # "already handled" flag so the supervisor gives it a fresh look.
                    self.conn_last_data_at[conn_idx] = connect_time
                    self.conn_stall_handled[conn_idx] = False
                self.on_connection_connected(conn_idx)

                # Connection 0 additionally subscribes to newHeads
                if conn_idx == 0:
                    self.rate_limiter.acquire()
                    sub_heads = json.dumps({
                        "jsonrpc": "2.0",
                        "id": 1,
                        "method": "eth_subscribe",
                        "params": ["newHeads"],
                    }).encode("utf-8")
                    send_ws_frame(ss, sub_heads, opcode=0x1)

                # Each connection subscribes to its assigned logs chunk
                self.rate_limiter.acquire()
                chunk = self.subscription_groups[conn_idx]
                req_id = 2 + conn_idx
                sub_logs = json.dumps({
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "method": "eth_subscribe",
                    "params": ["logs", {"topics": [chunk]}],
                }).encode("utf-8")
                send_ws_frame(ss, sub_logs, opcode=0x1)

                while self.running:
                    try:
                        opcode, payload = read_ws_frame(ss)
                        got_frame = True
                    except (socket.timeout, TimeoutError):
                        # Perfectly normal: no frame arrived within read_timeout.
                        # Not an error, not evidence of anything -- the supervisor
                        # thread is what judges staleness, on its own schedule.
                        got_frame = False
                        opcode, payload = None, None
                    except ssl.SSLError:
                        got_frame = False
                        opcode, payload = None, None
                    except Exception:
                        disconnect_reason = "read_error"
                        break

                    if not got_frame:
                        continue

                    if opcode == 0x9:
                        send_ws_frame(ss, payload, opcode=0xA)
                    elif opcode == 0x8:
                        disconnect_reason = "close_frame"
                        break
                    elif opcode == 0x1:
                        try:
                            msg = json.loads(payload.decode("utf-8", errors="replace"))
                            heads_sub_id = self.dispatch_ws_message(
                                conn_idx, msg, heads_sub_id=heads_sub_id
                            )
                        except Exception:
                            pass
            except Exception as e:
                disconnect_reason = f"connect_or_io_error:{type(e).__name__}"
            finally:
                with self.lock:
                    self.conn_sockets.pop(conn_idx, None)
                    # If the supervisor forced this socket closed to break a stall,
                    # its reason takes precedence over whatever generic exception
                    # label the read/connect path above landed on (typically
                    # "read_error", since a forced shutdown() surfaces to this
                    # thread as an ordinary OSError) -- this is what makes
                    # reconnect_events readable evidence of the supervisor's
                    # intervention rather than an indistinguishable generic error.
                    forced_reason = self._forced_close_reason.pop(conn_idx, None)
                if forced_reason:
                    disconnect_reason = forced_reason
                self.on_connection_disconnected(conn_idx, reason=disconnect_reason)
                if ss:
                    try:
                        ss.close()
                    except Exception:
                        pass

                now = self.clock_fn()
                connected_duration = (now - connect_time) if connect_time is not None else 0.0
                if connected_duration >= self.reconnect_stable_sec:
                    # Only a sustained, productive connection earns a backoff reset.
                    # Merely "connecting" does not -- that was round-4's bug.
                    backoff = self.reconnect_base_backoff_sec
                else:
                    backoff = min(self.reconnect_max_backoff_sec, backoff * 2.0)
                self._record_reconnect(conn_idx, disconnect_reason, connected_duration, backoff)

            if not self.running:
                break
            self.sleep_fn(backoff)

    def _force_close_connection(self, conn_idx: int, reason: str) -> bool:
        """
        Forcibly unblocks connection `conn_idx`'s socket from OUTSIDE its own
        thread -- the intervention a thread stuck inside a blocking `recv()` can
        never perform on itself (see DEFAULT_STALL_SUPERVISOR_TICK_SEC docs).
        `shutdown(SHUT_RDWR)` is used, not just `close()`: shutting down a
        socket's read/write halves reliably makes a concurrent blocking recv()
        on another thread return immediately with an error on POSIX, whereas
        close()'ing a live fd from another thread while it may be in use in a
        syscall is undefined/racy on some platforms. `close()` still follows to
        release the fd. Returns True if a socket was found and closed.
        """
        with self.lock:
            sock = self.conn_sockets.get(conn_idx)
            if sock is not None:
                self._forced_close_reason[conn_idx] = reason
        if sock is None:
            return False
        try:
            sock.shutdown(socket.SHUT_RDWR)
        except Exception:
            pass
        try:
            sock.close()
        except Exception:
            pass
        return True

    def _stall_supervisor_loop(self):
        """
        R14-BSCSTALL independent watchdog. Runs on its own thread, on its own
        monotonic-clock-driven schedule (every `stall_supervisor_tick_sec`),
        completely decoupled from every `_conn_worker` thread's call stack --
        this is the whole point: it must keep ticking and keep the authority to
        act even when a connection thread is wedged inside a blocking read that
        never returns, which is precisely the failure mode `_conn_worker`'s
        former embedded check could not survive (see the round-4-turned-real
        incident in the DEFAULT_STALL_SUPERVISOR_TICK_SEC comment above).

        Each tick, for every connection not already "handled" for its current
        staleness episode, compares `now - last_seen` (header time for
        connection 0, last message time for others) against `stall_sec`. On
        staleness: records a stall event (ground truth for stall_events in the
        status file), forces that connection's socket closed to unblock
        whatever `_conn_worker` iteration is stuck (or, if it wasn't actually
        stuck and just idle, simply makes it reconnect a little early -- both
        outcomes are safe), and, for the header connection specifically, tracks
        consecutive stall episodes with no header success in between. If that
        reaches `max_consecutive_header_stalls`, capture is judged unrecoverable
        by reconnecting alone and the process gives up (`self.give_up = True`,
        `self.running = False`) so systemd's Restart=on-failure (and the
        external bsc_capture_watchdog.py as a second line of defense) can take
        over with a full process restart instead of an indefinitely spinning
        WS reconnect loop.
        """
        while self.running:
            now = self.clock_fn()
            with self.lock:
                num_connections = self.num_connections
                last_header_at = self.last_header_at
                conn_last_data_at = dict(self.conn_last_data_at)
                already_handled = dict(self.conn_stall_handled)

            for conn_idx in range(num_connections):
                if already_handled.get(conn_idx):
                    continue
                if conn_idx == 0:
                    # conn_last_data_at[0] is set to connect_time the instant
                    # connection 0 (re)connects (see _conn_worker) and is
                    # overwritten with last_header_at once a real header
                    # arrives -- so it is exactly the right fallback baseline
                    # for "connected but has NEVER produced a single header",
                    # matching the pre-supervisor embedded check's
                    # `if last_seen is None: last_seen = connect_time`. Without
                    # this fallback, a connection that connects successfully
                    # but never receives one header (a real, distinct failure
                    # mode from "was fine, then went quiet") would never be
                    # judged stale at all.
                    last_seen = (
                        last_header_at
                        if last_header_at is not None
                        else conn_last_data_at.get(0)
                    )
                    stall_kind = "no_new_header"
                else:
                    last_seen = conn_last_data_at.get(conn_idx)
                    stall_kind = "no_new_message"
                if last_seen is None:
                    # Not connected yet (or never has been) -- nothing to judge stale.
                    continue

                age = now - last_seen
                if age <= self.stall_sec:
                    continue

                with self.lock:
                    # Re-check under the lock: a fresh connect (or the connection's
                    # own loop, in the ordinary-timeout case) may have already
                    # cleared this between the snapshot above and now.
                    if self.conn_stall_handled.get(conn_idx):
                        continue
                    self.conn_stall_handled[conn_idx] = True

                self._record_stall_event(conn_idx, age, stall_kind)
                # Same "stall_timeout_<kind>" label the old embedded check used
                # (see round-4/R14-BSCINT history) -- anything grepping
                # reconnect reasons for "stall_timeout" keeps working; only the
                # detector moved, not the vocabulary.
                closed = self._force_close_connection(
                    conn_idx, reason=f"stall_timeout_{stall_kind}"
                )
                self._log_event(
                    f"supervisor forced socket close conn={conn_idx} kind={stall_kind} "
                    f"age_sec={round(age, 2)} stall_sec={self.stall_sec} socket_found={closed}"
                )

                if conn_idx == 0:
                    with self.lock:
                        self.consecutive_header_stalls += 1
                        n = self.consecutive_header_stalls
                        limit = self.max_consecutive_header_stalls
                    self._log_event(
                        f"consecutive_header_stalls={n}/{limit} "
                        f"(resets to 0 on the next real header)"
                    )
                    if n >= limit:
                        self.give_up_reason = (
                            f"{n} consecutive header stalls (>= "
                            f"max_consecutive_header_stalls={limit}) with no header "
                            f"recovered in between -- reconnect-in-place is not "
                            f"working, giving up for an external restart"
                        )
                        self._log_event(f"giving up: {self.give_up_reason}")
                        self.give_up = True
                        self.running = False

            self.sleep_fn(self.stall_supervisor_tick_sec)

    def _log_event(self, msg: str) -> None:
        """
        Writes one short line to stderr, flushed immediately, for key
        lifecycle events (startup params, per-round HTTP failure summaries,
        batch-size adjustments, stalls, reconnects). Plain `print()` to
        stdout is not enough here: when stdout/stderr are redirected to a
        file under nohup, a non-tty stream is fully block-buffered by
        default, so lines can sit unflushed for the process's entire life --
        this, not "the collector never logs anything", is why the nohup log
        file was observed to stay at 0 bytes while the process had genuinely
        been running for minutes. flush=True forces the line out immediately
        regardless of buffering mode.
        """
        ts = datetime.now(timezone.utc).isoformat()
        print(f"[{ts}] [bsc-forward] {msg}", file=sys.stderr, flush=True)

    def _fetch_http_logs_batch(
        self,
        c_from_hex: str,
        c_to_hex: str,
        addresses: List[str],
        block_range: Tuple[int, int],
    ) -> Tuple[List[Dict[str, Any]], int, int, List[Dict[str, Any]]]:
        """
        Fetches eth_getLogs for one address batch, automatically halving the
        batch size and retrying on HTTP 403 (publicnode's documented behavior
        for eth_getLogs address arrays >= 10 -- see R14-BSCERR background).
        Every attempt -- initial and retries alike -- goes through
        self.client.call(), i.e. through ForwardRpcClient, whose
        _wait_for_rate_limit() draws from the same GlobalRateLimiter token
        bucket as every other WS/HTTP request; halving-and-retrying can
        therefore never push the combined request rate above the configured
        <= 0.2 req/s global cap, it can only make more (smaller, rate-limited)
        requests over time. Returns
        (logs, ok_batch_count, failed_batch_count, error_samples).
        """
        if not addresses:
            return [], 0, 0, []

        try:
            res = self.client.call(
                endpoint_alias=self.endpoint_alias,
                url=self.http_url,
                method="eth_getLogs",
                params=[
                    {
                        "fromBlock": c_from_hex,
                        "toBlock": c_to_hex,
                        "address": addresses,
                        "topics": [self.http_topics],
                    }
                ],
            )
        except Exception as e:
            return [], 0, 1, [{"http_status": 0, "message": str(e)}]

        if res.get("ok") and isinstance(res.get("result"), list):
            return list(res["result"]), 1, 0, []

        http_status = res.get("http_status")
        err = res.get("error") or {}
        message = err.get("message") if isinstance(err, dict) else str(err)

        if http_status == 403 and len(addresses) > 1:
            new_size = max(1, len(addresses) // 2)
            old_size = self.effective_http_address_batch
            self.effective_http_address_batch = min(self.effective_http_address_batch, new_size)
            event = {
                "at_utc": datetime.now(timezone.utc).isoformat(),
                "reason": "http_403",
                "block_range": [block_range[0], block_range[1]],
                "old_batch_size": old_size,
                "new_batch_size": self.effective_http_address_batch,
                "failing_batch_size": len(addresses),
            }
            self.batch_adjustment_events.append(event)
            if len(self.batch_adjustment_events) > 50:
                self.batch_adjustment_events.pop(0)
            self._log_event(
                f"http 403 on {len(addresses)}-address batch for blocks "
                f"[{block_range[0]},{block_range[1]}]; halving effective_http_address_batch "
                f"{old_size} -> {self.effective_http_address_batch} and retrying"
            )

            sub_batches = [
                addresses[i : i + new_size] for i in range(0, len(addresses), new_size)
            ]
            all_logs: List[Dict[str, Any]] = []
            ok_total = 0
            # This 403 itself counts as one failed batch, even though the
            # retry below may fully recover the data: a round that needed an
            # emergency batch-size shrink is not "clean" and must stay
            # visible as an error round (is_error=True, excluded from HTTP
            # coverage) rather than looking identical to a round that never
            # hit a 403 at all -- that is the whole point of R14-BSCERR.
            failed_total = 1
            samples: List[Dict[str, Any]] = [{"http_status": http_status, "message": message}]
            for sub in sub_batches:
                logs, ok_c, failed_c, errs = self._fetch_http_logs_batch(
                    c_from_hex, c_to_hex, sub, block_range
                )
                all_logs.extend(logs)
                ok_total += ok_c
                failed_total += failed_c
                samples.extend(errs)
            return all_logs, ok_total, failed_total, samples[:3]

        return [], 0, 1, [{"http_status": http_status, "message": message}]

    def poll_http_events(self) -> List[Dict[str, Any]]:
        """
        Polls HTTP class events for [last_polled + 1, current_head - confirmations].
        Enforces span <= 5000 blocks and address batching <= effective_http_address_batch
        (which starts at http_address_batch and only shrinks, on a 403 -- see
        _fetch_http_logs_batch). Uses shared rate-limited RPC client (<= 0.2 req/s).
        A round (one block-span chunk) whose address batches include ANY failure
        is recorded as an error round (see record_http_poll) rather than being
        silently counted as "zero logs found" -- this is the R14-BSCERR fix.
        Returns list of collected logs.
        """
        if self.segment_mgr.disk_guard_tripped:
            return []

        latest_head = self.tracker.latest_head_block
        if latest_head is None:
            return []

        confirmed_head = latest_head - self.confirmations
        if confirmed_head < 0:
            return []

        if self.last_http_polled_block is None:
            from_block = confirmed_head
            to_block = confirmed_head
        else:
            from_block = self.last_http_polled_block + 1
            to_block = confirmed_head

        if from_block > to_block:
            return []

        whitelist_addrs = self.whitelist_mgr.get_all_addresses()
        self.tracker.set_whitelist_size(len(whitelist_addrs))

        # Check for empty whitelist
        if not whitelist_addrs:
            for ev in self.http_events:
                self.tracker.record_whitelist_empty(ev)
            self.tracker.record_http_poll(
                from_block,
                to_block,
                logs_count=0,
                is_empty=True,
                timestamp=self.clock_fn(),
            )
            self.last_http_polled_block = to_block
            return []

        for ev in self.http_events:
            if self.whitelist_mgr.is_event_whitelist_empty(ev):
                self.tracker.record_whitelist_empty(ev)

        # Split block range into chunks of <= 5000 blocks
        block_chunks = []
        curr = from_block
        while curr <= to_block:
            nxt = min(curr + DEFAULT_MAX_HTTP_BLOCK_SPAN - 1, to_block)
            block_chunks.append((curr, nxt))
            curr = nxt + 1

        all_collected_logs = []
        self.last_http_poll_batch_count = 0
        for c_from, c_to in block_chunks:
            if self._stop_requested.is_set():
                # R15-HBFIX graceful stop: a SIGTERM (see _handle_sigterm) may
                # have fired while we were mid-poll -- stop starting new
                # address batches so run_forward's finally block can close the
                # segment sooner, instead of finishing every remaining
                # chunk/batch of a large whitelist first. Deliberately checks
                # _stop_requested, NOT self.running (see its definition):
                # direct unit-test calls to poll_http_events() must still run
                # to completion with self.running at its default False.
                break
            chunk_logs = []
            c_from_hex = hex(c_from)
            c_to_hex = hex(c_to)

            # Address batches are split by the process's CURRENT effective batch
            # size, re-evaluated per chunk (not cached once for the whole poll)
            # so a mid-poll 403 adjustment already benefits the next chunk in
            # this same call, not just the next poll cycle.
            addr_batches = [
                whitelist_addrs[i : i + self.effective_http_address_batch]
                for i in range(0, len(whitelist_addrs), self.effective_http_address_batch)
            ]

            chunk_ok_batches = 0
            chunk_failed_batches = 0
            chunk_error_samples: List[Dict[str, Any]] = []

            for batch in addr_batches:
                if self._stop_requested.is_set():
                    break
                if self.segment_mgr.get_free_disk_gb() < self.min_free_gb:
                    self.segment_mgr.disk_guard_tripped = True
                    break

                logs, ok_c, failed_c, errs = self._fetch_http_logs_batch(
                    c_from_hex, c_to_hex, batch, (c_from, c_to)
                )
                self.last_http_poll_batch_count += 1
                chunk_ok_batches += ok_c
                chunk_failed_batches += failed_c
                if len(chunk_error_samples) < 3:
                    chunk_error_samples.extend(errs)
                    chunk_error_samples = chunk_error_samples[:3]
                chunk_logs.extend(logs)
                for l in logs:
                    self.process_log(l, source="http_whitelist")

            if chunk_failed_batches > 0:
                self._log_event(
                    f"http poll round blocks [{c_from},{c_to}] had "
                    f"{chunk_failed_batches} failed / {chunk_ok_batches} ok address "
                    f"batches; round not counted as covered. sample_errors={chunk_error_samples}"
                )

            self.tracker.record_http_poll(
                c_from,
                c_to,
                logs_count=len(chunk_logs),
                is_empty=False,
                timestamp=self.clock_fn(),
                failed_batches=chunk_failed_batches,
                ok_batches=chunk_ok_batches,
                error_samples=chunk_error_samples,
            )
            self.last_http_polled_block = c_to
            all_collected_logs.extend(chunk_logs)

        return all_collected_logs

    def discover_addresses(self) -> Optional[Dict[str, Any]]:
        """
        Dynamic discovery: performs single-block wildcard getLogs on latest confirmed block.
        Calculates whitelist_recall (in_whitelist / wildcard_total) with Anti-Falsification Rule 3.
        Adds newly discovered emitting addresses to the dynamic whitelist.
        """
        latest_head = self.tracker.latest_head_block
        if latest_head is None:
            return None

        target_b = latest_head - self.confirmations
        if target_b < 0:
            return None

        target_hex = hex(target_b)
        try:
            res = self.client.call(
                endpoint_alias=self.endpoint_alias,
                url=self.http_url,
                method="eth_getLogs",
                params=[
                    {
                        "fromBlock": target_hex,
                        "toBlock": target_hex,
                        "topics": [self.http_topics],
                    }
                ],
            )
        except Exception:
            return None

        if not res.get("ok") or not isinstance(res.get("result"), list):
            return None

        wildcard_logs = res["result"]
        existing_whitelist = set(self.whitelist_mgr.get_all_addresses())
        in_whitelist_logs = [
            l
            for l in wildcard_logs
            if (l.get("address") or "").lower() in existing_whitelist
        ]

        n_wildcard = len(wildcard_logs)
        n_whitelist = len(in_whitelist_logs)

        # Anti-Falsification Rule 3: Denominator == 0 is DEGENERATE
        if n_wildcard == 0:
            recall_status = "DEGENERATE"
            recall_ratio = None
            diff = None
            summary = (
                f"tested_block={target_b}: wildcard_logs_count=0 (denominator=0); "
                f"status=DEGENERATE per Anti-Falsification Rule 3"
            )
        else:
            recall_status = "NORMAL"
            recall_ratio = round(n_whitelist / n_wildcard, 4)
            diff = round(recall_ratio - 1.0, 4)
            summary = (
                f"tested_block={target_b}: in_whitelist={n_whitelist}, wildcard_total={n_wildcard} "
                f"(recall={recall_ratio:.4f}, diff={diff:+.4f}); status=NORMAL"
            )

        recall_record = {
            "tested_block": target_b,
            "wildcard_logs_count": n_wildcard,
            "whitelist_logs_count": n_whitelist,
            "whitelist_recall": recall_ratio,
            "diff_from_perfect": diff,
            "status": recall_status,
            "summary": summary,
            "tested_at_utc": datetime.now(timezone.utc).isoformat(),
        }
        self.tracker.record_whitelist_recall(recall_record)

        # Add newly discovered addresses
        self.whitelist_mgr.add_discovered_addresses(wildcard_logs, block_number=target_b)
        self.tracker.set_whitelist_size(len(self.whitelist_mgr.get_all_addresses()))

        return recall_record

    def _install_faulthandler_sigusr1(self):
        """
        R14-BSCSTALL diagnostics: on SIGUSR1, dump every thread's Python stack to
        stderr via the stdlib `faulthandler` module. The last stall incident left
        no way to see WHERE the process was actually stuck short of killing and
        restarting it; `kill -USR1 <pid>` now gives a live, in-place snapshot
        (conn worker threads, the supervisor, the main loop) without disrupting
        capture. `faulthandler.register` requires the main thread and a real
        signal (unavailable on Windows / inside some test runners), so failures
        here are logged and swallowed rather than fatal.
        """
        try:
            faulthandler.register(signal.SIGUSR1, file=sys.stderr, all_threads=True, chain=False)
            self._log_event("faulthandler registered on SIGUSR1 (all-thread stack dump)")
        except (ValueError, AttributeError, OSError) as e:
            self._log_event(f"faulthandler registration skipped: {type(e).__name__}: {e}")

    def _install_sigterm_handler(self) -> None:
        """
        R15-HBFIX: install _handle_sigterm for SIGTERM. Before this, the
        process had no signal.signal() registration for SIGTERM at all, so
        systemd's default `systemctl stop` (SIGTERM) hit Python's default
        disposition for that signal -- immediate termination, bypassing
        run_forward's `finally` block entirely and leaving the in-progress gzip
        segment unflushed/unsealed (truncated tail on read). signal.signal()
        only works from the interpreter's main thread; several existing tests
        (and any future caller) legitimately run run_forward() on a background
        thread, so -- like _install_faulthandler_sigusr1 -- failures here are
        logged and swallowed rather than fatal.
        """
        try:
            self._prev_sigterm_handler = signal.signal(signal.SIGTERM, self._handle_sigterm)
            self._log_event("SIGTERM handler installed for graceful segment close")
        except (ValueError, OSError) as e:
            self._prev_sigterm_handler = None
            self._log_event(
                f"SIGTERM handler registration skipped ({type(e).__name__}: {e}) -- "
                "likely running on a non-main thread (e.g. a test); a real SIGTERM "
                "would fall back to the interpreter default in that case"
            )

    def _restore_sigterm_handler(self) -> None:
        if self._prev_sigterm_handler is not None:
            try:
                signal.signal(signal.SIGTERM, self._prev_sigterm_handler)
            except (ValueError, OSError):
                pass
            self._prev_sigterm_handler = None

    def run_forward(self, max_runtime_sec: Optional[float] = None) -> int:
        """
        Main long-running loop spawning independent WS connection workers with
        per-connection backoff, plus the independent stall supervisor thread
        (R14-BSCSTALL) and the independent heartbeat/status thread (R15-HBFIX,
        see _heartbeat_loop). Returns a process exit code: 0 for a normal stop
        (max_runtime_sec reached, or an external signal/self.running=False from
        outside), 1 if the supervisor gave up after too many consecutive header
        stalls (see _stall_supervisor_loop) -- the caller (main()) propagates
        this to sys.exit() so systemd's Restart=on-failure actually fires
        instead of the process exiting 0 and looking like a clean stop.
        """
        self.running = True
        t0 = self.clock_fn()
        self._install_faulthandler_sigusr1()
        self._install_sigterm_handler()

        print(
            f"[*] Starting BSC hybrid forward capture on {self.endpoint_alias}: "
            f"WS={self.ws_events} ({self.num_connections} connection), "
            f"HTTP={self.http_events} (poll_sec={self.http_poll_sec}s)..."
        )
        self._log_event(
            f"startup endpoint={self.endpoint_alias} ws_events={self.ws_events} "
            f"http_events={self.http_events} num_ws_connections={self.num_connections} "
            f"http_poll_sec={self.http_poll_sec} confirmations={self.confirmations} "
            f"http_address_batch={self.http_address_batch} "
            f"effective_http_address_batch={self.effective_http_address_batch} "
            f"global_rate_limit_per_sec={self.rate_limiter.max_rate_per_sec} "
            f"stall_sec={self.stall_sec} reconnect_base_backoff_sec={self.reconnect_base_backoff_sec} "
            f"reconnect_max_backoff_sec={self.reconnect_max_backoff_sec} "
            f"stall_supervisor_tick_sec={self.stall_supervisor_tick_sec} "
            f"max_consecutive_header_stalls={self.max_consecutive_header_stalls} "
            f"heartbeat_interval_sec={self.heartbeat_interval_sec}"
        )
        self.write_status()

        self.conn_threads = []
        for i in range(self.num_connections):
            t = threading.Thread(target=self._conn_worker, args=(i,), daemon=True)
            self.conn_threads.append(t)
            t.start()

        self._supervisor_thread = threading.Thread(
            target=self._stall_supervisor_loop, daemon=True
        )
        self._supervisor_thread.start()

        # R15-HBFIX: heartbeat/status now writes on its own daemon thread, on
        # its own fixed real-time cadence, decoupled from whatever the main
        # loop below is doing -- see _heartbeat_loop and the
        # DEFAULT_HEARTBEAT_INTERVAL_SEC comment for the incident this fixes.
        self._heartbeat_stop_event.clear()
        self._heartbeat_thread = threading.Thread(
            target=self._heartbeat_loop, daemon=True
        )
        self._heartbeat_thread.start()

        self.last_http_poll_time = self.clock_fn()
        self.last_discover_time = self.clock_fn()
        last_backfill_time = self.clock_fn()

        try:
            while self.running:
                if (
                    max_runtime_sec is not None
                    and (self.clock_fn() - t0) >= max_runtime_sec
                ):
                    print(
                        f"[*] Max runtime {max_runtime_sec}s reached. Stopping capture."
                    )
                    break

                now = self.clock_fn()
                self.main_loop_last_tick_utc = datetime.now(timezone.utc).isoformat()

                # Dynamic address discovery
                if now - self.last_discover_time >= self.discover_every_sec:
                    self._set_main_loop_phase("discover")
                    _t_phase = self.clock_fn()
                    self.discover_addresses()
                    self.last_discover_duration_sec = round(self.clock_fn() - _t_phase, 3)
                    self.last_discover_time = now
                    self._set_main_loop_phase("idle")

                # HTTP address whitelist polling
                if now - self.last_http_poll_time >= self.http_poll_sec:
                    self._set_main_loop_phase("http_poll")
                    _t_phase = self.clock_fn()
                    self.poll_http_events()
                    self.last_http_poll_duration_sec = round(self.clock_fn() - _t_phase, 3)
                    self.last_http_poll_time = now
                    self._set_main_loop_phase("idle")

                # Gap backfilling
                if now - last_backfill_time >= 60.0:
                    self._set_main_loop_phase("backfill")
                    _t_phase = self.clock_fn()
                    self.backfill_short_gaps()
                    self.last_backfill_duration_sec = round(self.clock_fn() - _t_phase, 3)
                    last_backfill_time = now
                    self._set_main_loop_phase("idle")

                # NOTE: the periodic status heartbeat that used to live here
                # (a plain `if now - self.last_status_write_time >= 60.0:
                # self.write_status()`) is REMOVED as of R15-HBFIX: it ran
                # only after discover/http_poll/backfill above had already
                # returned, so it could not write a fresh heartbeat WHILE one
                # of those was still in flight -- exactly the false-positive
                # restart mechanism this fix addresses. The independent
                # _heartbeat_thread above now owns all periodic status writes.

                time.sleep(1.0)
        finally:
            self.running = False
            # Stop the heartbeat thread before the final write_status() below
            # so that final, authoritative RUNNING->STOPPED write is not
            # immediately raced/overwritten by one more heartbeat tick.
            self._heartbeat_stop_event.set()
            if self._heartbeat_thread is not None:
                self._heartbeat_thread.join(timeout=2.0)

            with self.lock:
                for ss in list(self.conn_sockets.values()):
                    try:
                        ss.close()
                    except Exception:
                        pass
                self.conn_sockets.clear()

            for t in self.conn_threads:
                t.join(timeout=2.0)
            if self._supervisor_thread is not None:
                self._supervisor_thread.join(timeout=2.0)
            self.segment_mgr.close()
            self.write_status()
            self._restore_sigterm_handler()

        if self.give_up:
            self._log_event(
                f"run_forward exiting with code 1 (give_up_reason={self.give_up_reason!r})"
            )
        return 1 if self.give_up else 0


# ---------------------------------------------------------------------------
# Probe Engine (--probe)
# ---------------------------------------------------------------------------
def _run_single_ws_probe_session(
    mode_name: str,
    subscription_groups: List[List[str]],
    ws_url: str,
    probe_duration_sec: int,
    rpc_client: ForwardRpcClient,
    endpoint_alias: str,
    http_url: str,
    ws_opener: Optional[Callable[[str], Tuple[Any, bytes]]] = None,
) -> Dict[str, Any]:
    """
    Executes a single WS probe observation session under specified mode:
    - 'single_connection_multi_sub': 1 WS connection with newHeads + all logs subscription chunks.
    - 'multi_connection_independent': N independent WS connections (one per logs chunk; connection 0 handles newHeads).
    Performs exactly 1 HTTP eth_getLogs check on 1 observed block.
    """
    ws_heads_rpc_confirmed = False
    ws_heads_sub_id = None
    ws_heads_sha256 = None
    ws_heads_err = None
    ws_heads_push_sub_ids: Set[str] = set()

    logs_subs_state: List[Dict[str, Any]] = []
    for i, grp in enumerate(subscription_groups):
        sub_events = [EVENT_BY_TOPIC[t.lower()].name for t in grp if t.lower() in EVENT_BY_TOPIC]
        logs_subs_state.append({
            "sub_index": i,
            "topics": list(grp),
            "topic_count": len(grp),
            "req_id": 2 + i,
            "subscription_id": None,
            "rpc_confirmed": False,
            "push_received_count": 0,
            "per_topic_counts": {name: 0 for name in sub_events},
            "per_topic_counts_by_topic0": {t.lower(): 0 for t in grp},
            "raw_error": None,
            "response_sha256": None,
        })

    per_topic_counts: Dict[str, int] = {e.name: 0 for e in EVENT_TABLE}
    per_topic_counts_by_topic0: Dict[str, int] = {e.topic0.lower(): 0 for e in EVENT_TABLE}

    headers_received: List[Dict[str, Any]] = []
    logs_received: List[Dict[str, Any]] = []
    ws_logs_by_block: Dict[int, List[Dict[str, Any]]] = {}

    opener = ws_opener or open_ws_connection
    is_multi = (mode_name == "multi_connection_independent")
    sockets_to_close: List[Any] = []

    def handle_frame_payload(p_bytes: bytes, from_conn_idx: int = 0):
        nonlocal ws_heads_rpc_confirmed, ws_heads_sub_id, ws_heads_sha256, ws_heads_err
        try:
            msg = json.loads(p_bytes.decode("utf-8", errors="replace"))
        except Exception:
            return

        if not isinstance(msg, dict):
            return

        frame_sha = hashlib.sha256(p_bytes).hexdigest()
        msg_id = msg.get("id")

        if msg_id == 1 and from_conn_idx == 0:
            if msg.get("result"):
                ws_heads_rpc_confirmed = True
                ws_heads_sub_id = msg.get("result")
                ws_heads_sha256 = frame_sha
            else:
                ws_heads_err = msg.get("error")
                ws_heads_sha256 = frame_sha
            return

        if msg_id is not None:
            for s in logs_subs_state:
                if msg_id == s["req_id"] or (is_multi and s["sub_index"] == from_conn_idx and msg_id in (2, s["req_id"])):
                    if msg.get("result"):
                        s["rpc_confirmed"] = True
                        s["subscription_id"] = msg.get("result")
                        s["response_sha256"] = frame_sha
                    else:
                        s["raw_error"] = msg.get("error")
                        s["response_sha256"] = frame_sha
                    return

        if "result" in msg and "method" not in msg and "params" not in msg and msg_id is None:
            if from_conn_idx == 0 and not ws_heads_rpc_confirmed and ws_heads_sub_id is None:
                ws_heads_rpc_confirmed = True
                ws_heads_sub_id = msg.get("result")
                ws_heads_sha256 = frame_sha
                return
            target_idx = from_conn_idx if is_multi else 0
            if target_idx < len(logs_subs_state):
                s = logs_subs_state[target_idx]
                if not s["rpc_confirmed"] and s["subscription_id"] is None:
                    s["rpc_confirmed"] = True
                    s["subscription_id"] = msg.get("result")
                    s["response_sha256"] = frame_sha
                    return

        if msg.get("method") == "eth_subscription":
            params = msg.get("params", {})
            sub_id = params.get("subscription")
            res = params.get("result", {})
            wall_t = time.time()

            if isinstance(res, dict) and "parentHash" in res and "number" in res:
                num = int(res["number"], 16) if isinstance(res["number"], str) and str(res["number"]).startswith("0x") else int(res["number"])
                ts = int(res["timestamp"], 16) if isinstance(res.get("timestamp"), str) and str(res["timestamp"]).startswith("0x") else int(res.get("timestamp", 0))
                headers_received.append({
                    "block_number": num,
                    "timestamp": ts,
                    "wall_time": wall_t,
                    "bytes": len(p_bytes),
                    "sha256": frame_sha,
                })
                if sub_id:
                    ws_heads_push_sub_ids.add(sub_id)
                    if ws_heads_sub_id is None:
                        ws_heads_sub_id = sub_id
                if ws_heads_sha256 is None:
                    ws_heads_sha256 = frame_sha

            elif isinstance(res, dict) and ("topics" in res or "logIndex" in res):
                logs_received.append({
                    "wall_time": wall_t,
                    "bytes": len(p_bytes),
                    "sha256": frame_sha,
                    "log": res,
                    "conn_idx": from_conn_idx,
                })
                raw_b = res.get("blockNumber")
                if raw_b is not None:
                    bn = int(raw_b, 16) if isinstance(raw_b, str) and str(raw_b).startswith("0x") else int(raw_b)
                    ws_logs_by_block.setdefault(bn, []).append(res)

                topics = res.get("topics") or []
                t0 = str(topics[0]).lower() if (topics and isinstance(topics, list)) else None
                ev_entry = EVENT_BY_TOPIC.get(t0) if t0 else None
                ev_name = ev_entry.name if ev_entry else t0

                if ev_name:
                    per_topic_counts[ev_name] = per_topic_counts.get(ev_name, 0) + 1
                if t0:
                    per_topic_counts_by_topic0[t0] = per_topic_counts_by_topic0.get(t0, 0) + 1

                target_sub = None
                if is_multi and from_conn_idx < len(logs_subs_state):
                    target_sub = logs_subs_state[from_conn_idx]
                else:
                    if sub_id:
                        for s in logs_subs_state:
                            if s["subscription_id"] == sub_id:
                                target_sub = s
                                break
                    if target_sub is None and t0:
                        for s in logs_subs_state:
                            if t0 in [x.lower() for x in s["topics"]]:
                                target_sub = s
                                if target_sub["subscription_id"] is None and sub_id:
                                    target_sub["subscription_id"] = sub_id
                                break
                    if target_sub is None and logs_subs_state:
                        target_sub = logs_subs_state[0]

                if target_sub:
                    target_sub["push_received_count"] += 1
                    if ev_name:
                        target_sub["per_topic_counts"][ev_name] = (
                            target_sub["per_topic_counts"].get(ev_name, 0) + 1
                        )
                    if t0:
                        target_sub["per_topic_counts_by_topic0"][t0] = (
                            target_sub["per_topic_counts_by_topic0"].get(t0, 0) + 1
                        )
                    if target_sub["response_sha256"] is None:
                        target_sub["response_sha256"] = frame_sha

    try:
        if not is_multi:
            # Mode A: Single connection
            ss, _ = opener(ws_url)
            sockets_to_close.append(ss)

            req_heads = json.dumps({
                "jsonrpc": "2.0",
                "id": 1,
                "method": "eth_subscribe",
                "params": ["newHeads"],
            }).encode("utf-8")
            send_ws_frame(ss, req_heads, opcode=0x1)

            for s in logs_subs_state:
                req_logs = json.dumps({
                    "jsonrpc": "2.0",
                    "id": s["req_id"],
                    "method": "eth_subscribe",
                    "params": ["logs", {"topics": [s["topics"]]}],
                }).encode("utf-8")
                send_ws_frame(ss, req_logs, opcode=0x1)

            t_start = time.time()
            while time.time() - t_start < probe_duration_sec:
                try:
                    op, p_bytes = read_ws_frame(ss)
                except ssl.SSLError:
                    continue
                except Exception:
                    break

                if op == 0x9:
                    send_ws_frame(ss, p_bytes, opcode=0xA)
                elif op == 0x8:
                    break
                elif op == 0x1:
                    handle_frame_payload(p_bytes, from_conn_idx=0)
        else:
            # Mode B: Independent connection per group
            conns: List[Tuple[int, Any]] = []
            for i, grp in enumerate(subscription_groups):
                s_sock, _ = opener(ws_url)
                sockets_to_close.append(s_sock)
                conns.append((i, s_sock))

                if i == 0:
                    req_heads = json.dumps({
                        "jsonrpc": "2.0",
                        "id": 1,
                        "method": "eth_subscribe",
                        "params": ["newHeads"],
                    }).encode("utf-8")
                    send_ws_frame(s_sock, req_heads, opcode=0x1)

                req_logs = json.dumps({
                    "jsonrpc": "2.0",
                    "id": 2 + i,
                    "method": "eth_subscribe",
                    "params": ["logs", {"topics": [grp]}],
                }).encode("utf-8")
                send_ws_frame(s_sock, req_logs, opcode=0x1)

            active_conns = list(conns)
            t_start = time.time()
            while time.time() - t_start < probe_duration_sec and active_conns:
                ready_conns = []
                try:
                    sock_list = [sock for (_, sock) in active_conns]
                    r_socks, _, _ = select.select(sock_list, [], [], 0.1)
                    ready_conns = [c for c in active_conns if c[1] in r_socks]
                except Exception:
                    ready_conns = list(active_conns)

                if not ready_conns:
                    ready_conns = list(active_conns)

                for conn_entry in list(ready_conns):
                    if conn_entry not in active_conns:
                        continue
                    c_idx, c_sock = conn_entry
                    try:
                        op, p_bytes = read_ws_frame(c_sock)
                    except (ssl.SSLError, socket.timeout, TimeoutError):
                        continue
                    except Exception:
                        active_conns.remove(conn_entry)
                        continue

                    if op == 0x9:
                        try:
                            send_ws_frame(c_sock, p_bytes, opcode=0xA)
                        except Exception:
                            pass
                    elif op == 0x8:
                        active_conns.remove(conn_entry)
                    elif op == 0x1:
                        handle_frame_payload(p_bytes, from_conn_idx=c_idx)

    except Exception as e:
        ws_heads_err = ws_heads_err or {"message": f"WS connection failure: {e}"}
        for s in logs_subs_state:
            s["raw_error"] = s["raw_error"] or {"message": f"WS connection failure: {e}"}
    finally:
        for sock in sockets_to_close:
            try:
                sock.close()
            except Exception:
                pass

    has_heads_push = len(headers_received) > 0 and (
        (ws_heads_sub_id in ws_heads_push_sub_ids) if (ws_heads_sub_id and ws_heads_push_sub_ids) else len(headers_received) > 0
    )
    if ws_heads_rpc_confirmed and has_heads_push:
        ws_heads_sub_ok = True
        ws_heads_basis = "rpc_ack_and_subscription_push"
    elif ws_heads_rpc_confirmed:
        ws_heads_sub_ok = True
        ws_heads_basis = "rpc_ack_only"
    elif has_heads_push:
        ws_heads_sub_ok = True
        ws_heads_basis = "subscription_push_only"
    else:
        ws_heads_sub_ok = False
        ws_heads_basis = "error" if ws_heads_err else "none"

    if ws_heads_sub_id is None and ws_heads_push_sub_ids:
        ws_heads_sub_id = next(iter(ws_heads_push_sub_ids))

    ws_newheads_res = {
        "supported": ws_heads_sub_ok,
        "supported_basis": ws_heads_basis,
        "subscription_id": ws_heads_sub_id,
        "rpc_confirmed": ws_heads_rpc_confirmed,
        "push_received_count": len(headers_received),
        "raw_error": ws_heads_err,
        "response_sha256": ws_heads_sha256,
    }

    for s in logs_subs_state:
        has_sub_push = s["push_received_count"] > 0
        if s["rpc_confirmed"] and has_sub_push:
            s["supported"] = True
            s["supported_basis"] = "rpc_ack_and_subscription_push"
        elif s["rpc_confirmed"]:
            s["supported"] = True
            s["supported_basis"] = "rpc_ack_only"
        elif has_sub_push:
            s["supported"] = True
            s["supported_basis"] = "subscription_push_only"
        else:
            s["supported"] = False
            s["supported_basis"] = "error" if s["raw_error"] else "none"

    all_logs_subs_ok = all(s["supported"] for s in logs_subs_state) if logs_subs_state else False
    if all(s.get("supported_basis") == "rpc_ack_and_subscription_push" for s in logs_subs_state):
        overall_logs_basis = "rpc_ack_and_subscription_push"
    elif all(s.get("supported_basis") == "subscription_push_only" for s in logs_subs_state):
        overall_logs_basis = "subscription_push_only"
    elif all(s.get("supported_basis") == "rpc_ack_only" for s in logs_subs_state):
        overall_logs_basis = "rpc_ack_only"
    elif all(s["supported"] for s in logs_subs_state):
        overall_logs_basis = "mixed_ack_and_push"
    elif any(s["supported"] for s in logs_subs_state):
        overall_logs_basis = "partial_subscriptions_active"
    else:
        overall_logs_basis = "none"

    primary_sub_id = logs_subs_state[0]["subscription_id"] if logs_subs_state else None
    primary_confirmed = logs_subs_state[0]["rpc_confirmed"] if logs_subs_state else False
    primary_err = logs_subs_state[0]["raw_error"] if logs_subs_state else None
    primary_sha = logs_subs_state[0]["response_sha256"] if logs_subs_state else None

    ws_logs_sub_res = {
        "supported": all_logs_subs_ok,
        "supported_basis": overall_logs_basis,
        "subscription_count": len(logs_subs_state),
        "subscription_id": primary_sub_id,
        "rpc_confirmed": primary_confirmed,
        "push_received_count": len(logs_received),
        "per_topic_counts": per_topic_counts,
        "per_topic_counts_by_topic0": per_topic_counts_by_topic0,
        "raw_error": primary_err,
        "response_sha256": primary_sha,
        "subscriptions": logs_subs_state,
    }

    # Block check for this session
    target_check_block: Optional[int] = None
    if headers_received:
        if len(headers_received) >= 2:
            target_check_block = headers_received[-2]["block_number"]
        else:
            target_check_block = headers_received[0]["block_number"]
    elif ws_logs_by_block:
        target_check_block = next(iter(ws_logs_by_block.keys()))

    ws_vs_http_check: Dict[str, Any] = {}
    if target_check_block is not None:
        target_hex = hex(target_check_block)
        r_http_block = rpc_client.call(
            endpoint_alias,
            http_url,
            "eth_getLogs",
            [{"fromBlock": target_hex, "toBlock": target_hex, "topics": [SUBSCRIBED_TOPICS]}],
        )

        http_check_ok = (
            r_http_block.get("ok", False)
            and r_http_block.get("error") is None
            and isinstance(r_http_block.get("result"), list)
        )
        http_logs = r_http_block.get("result", []) if http_check_ok else []

        http_topic_counts: Dict[str, int] = {e.name: 0 for e in EVENT_TABLE}
        for hl in http_logs:
            topics = hl.get("topics") or []
            if topics and isinstance(topics, list):
                t0 = str(topics[0]).lower()
                ev = EVENT_BY_TOPIC.get(t0)
                if ev:
                    http_topic_counts[ev.name] += 1
                else:
                    http_topic_counts[t0] = http_topic_counts.get(t0, 0) + 1

        ws_block_logs = ws_logs_by_block.get(target_check_block, [])
        ws_topic_counts: Dict[str, int] = {e.name: 0 for e in EVENT_TABLE}
        for wl in ws_block_logs:
            topics = wl.get("topics") or []
            if topics and isinstance(topics, list):
                t0 = str(topics[0]).lower()
                ev = EVENT_BY_TOPIC.get(t0)
                if ev:
                    ws_topic_counts[ev.name] += 1
                else:
                    ws_topic_counts[t0] = ws_topic_counts.get(t0, 0) + 1

        per_topic_comparison: Dict[str, Dict[str, int]] = {}
        max_abs_diff = 0
        for e in EVENT_TABLE:
            w_c = ws_topic_counts.get(e.name, 0)
            h_c = http_topic_counts.get(e.name, 0)
            diff = w_c - h_c
            per_topic_comparison[e.name] = {
                "ws": w_c,
                "http": h_c,
                "diff": diff,
            }
            if abs(diff) > max_abs_diff:
                max_abs_diff = abs(diff)

        ws_total = sum(ws_topic_counts.values())
        http_total = sum(http_topic_counts.values())
        all_diffs_zero = (max_abs_diff == 0) and http_check_ok
        check_status = "PASS" if all_diffs_zero else "FAIL"

        summary_text = (
            f"mode={mode_name} checked_block={target_check_block}: ws_total={ws_total}, http_total={http_total}, "
            f"total_diff={ws_total - http_total}, max_per_topic_abs_diff={max_abs_diff}; status={check_status}"
        )

        ws_vs_http_check = {
            "tested_block": target_check_block,
            "status": check_status,
            "http_call_ok": http_check_ok,
            "all_diffs_zero": all_diffs_zero,
            "max_abs_diff": max_abs_diff,
            "ws_total_logs": ws_total,
            "http_total_logs": http_total,
            "total_diff": ws_total - http_total,
            "per_topic_comparison": per_topic_comparison,
            "summary": summary_text,
            "raw_http_error": r_http_block.get("error"),
        }
    else:
        ws_vs_http_check = {
            "tested_block": None,
            "status": "DEGENERATE",
            "http_call_ok": False,
            "all_diffs_zero": False,
            "max_abs_diff": None,
            "ws_total_logs": 0,
            "http_total_logs": 0,
            "total_diff": None,
            "per_topic_comparison": {},
            "summary": f"mode={mode_name}: No blocks observed during WS probe to perform cross-check; status=DEGENERATE",
            "raw_http_error": None,
        }

    intervals_wall: List[float] = []
    for i in range(1, len(headers_received)):
        dt_wall = headers_received[i]["wall_time"] - headers_received[i - 1]["wall_time"]
        intervals_wall.append(round(dt_wall, 3))

    sample_size = len(intervals_wall)
    if sample_size < 5:
        block_interval_status = "DEGENERATE"
        p50 = percentile(intervals_wall, 50) if sample_size > 0 else None
        p90 = percentile(intervals_wall, 90) if sample_size > 0 else None
        interval_diff = (round(p90 - p50, 3)) if (p50 is not None and p90 is not None) else None
        interval_summary = (
            f"measured_headers={len(headers_received)}, intervals_sample={sample_size} < min_threshold=5; "
            f"status=DEGENERATE; excluded from definitive block time conclusions per Rule 3"
        )
    else:
        block_interval_status = "NORMAL"
        p50 = round(percentile(intervals_wall, 50), 3)
        p90 = round(percentile(intervals_wall, 90), 3)
        interval_diff = round(p90 - p50, 3)
        interval_summary = (
            f"measured intervals n={sample_size}: p50={p50:.3f}s, p90={p90:.3f}s (diff={interval_diff:+.3f}s); "
            f"status=NORMAL"
        )

    avg_logs_per_block = (
        round(len(logs_received) / len(headers_received), 2)
        if len(headers_received) > 0
        else None
    )
    total_bytes = sum(h["bytes"] for h in headers_received) + sum(l["bytes"] for l in logs_received)
    avg_bytes_per_block = (
        round(total_bytes / len(headers_received), 1)
        if len(headers_received) > 0
        else None
    )

    ws_obs_res = {
        "probe_duration_sec": probe_duration_sec,
        "headers_received_count": len(headers_received),
        "logs_received_count": len(logs_received),
        "per_topic_counts": per_topic_counts,
        "per_topic_counts_by_topic0": per_topic_counts_by_topic0,
        "block_interval": {
            "status": block_interval_status,
            "sample_size": sample_size,
            "p50_sec": p50,
            "p90_sec": p90,
            "diff_p90_p50_sec": interval_diff,
            "measured_intervals_wall_sec": intervals_wall,
            "summary": interval_summary,
        },
        "disk_estimation_metrics": {
            "average_logs_per_block": avg_logs_per_block,
            "average_bytes_per_block": avg_bytes_per_block,
            "total_observed_bytes": total_bytes,
        },
    }

    return {
        "mode": mode_name,
        "ws_newheads_subscription": ws_newheads_res,
        "ws_logs_subscriptions": logs_subs_state,
        "ws_logs_subscription": ws_logs_sub_res,
        "ws_observation": ws_obs_res,
        "ws_vs_http_block_check": ws_vs_http_check,
    }


def run_forward_probe(
    endpoint_alias: str = DEFAULT_ENDPOINT_ALIAS,
    http_url: str = DEFAULT_HTTP_URL,
    ws_url: str = DEFAULT_WS_URL,
    probe_duration_sec: int = 60,
    max_topics_per_sub: int = DEFAULT_MAX_TOPICS_PER_SUB,
    max_ws_connections: int = DEFAULT_MAX_WS_CONNECTIONS,
    probe_mode: str = "both",
    output_file: Path = DEFAULT_PROBE_FILE,
    client: Optional[ForwardRpcClient] = None,
    ws_opener: Optional[Callable[[str], Tuple[Any, bytes]]] = None,
) -> Dict[str, Any]:
    """
    Executes capability probe:
    - Enforces <= 30 total HTTP requests, <= 0.2 req/s per endpoint.
    - Compares two modes when probe_mode == 'both' (default):
        (a) single_connection_multi_sub (legacy single WS connection with multi-subs)
        (b) multi_connection_independent (one independent WS connection per logs group)
    - Dynamically computes recommended_mode and per-topic discrepancy comparison.
    - Writes reports/BSC_FORWARD_PROBE.json.
    """
    subscription_groups: List[List[str]] = chunk_topics(
        SUBSCRIBED_TOPICS, max_topics_per_sub
    )
    if len(subscription_groups) > max_ws_connections:
        raise ValueError(
            f"Required WS connections ({len(subscription_groups)}) exceeds max_ws_connections ({max_ws_connections})"
        )

    rpc_client = client or ForwardRpcClient(min_interval_sec=5.0, max_requests=30)
    audit_start_line = rpc_client.get_current_audit_line_count() + 1
    output_path = Path(output_file)
    topic_set_sha256: str = compute_topic_set_sha256(subscription_groups)

    report: Dict[str, Any] = {
        "schema_version": "bsc-forward-probe/2.0",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "endpoint_alias": endpoint_alias,
        "http_url": http_url,
        "ws_url": ws_url,
        "probe_mode": probe_mode,
        "max_ws_connections": max_ws_connections,
        "input_manifest": {
            "rpc_audit_log": "reports/RPC_REQUEST_AUDIT.jsonl",
            "rpc_audit_line_range": [audit_start_line, audit_start_line],
            "total_requests_in_run": 0,
        },
        "subscribed_topics": {
            "topic_set_sha256": topic_set_sha256,
            "topic_catalog": TOPIC_CATALOG,
            "topic_hashes": SUBSCRIBED_TOPICS,
            "subscription_groups": subscription_groups,
        },
        "tests": {},
        "recommended_mode": "",
        "recommendation_reason": "",
        "probe_conclusion": "",
    }

    # 1. HTTP eth_blockNumber to get recent head
    r_block = rpc_client.call(endpoint_alias, http_url, "eth_blockNumber", [])
    head_num = int(r_block["result"], 16) if r_block.get("ok") and r_block.get("result") else None
    report["tests"]["http_head_block"] = {
        "ok": r_block.get("ok", False),
        "head_block": head_num,
        "raw_error": r_block.get("error"),
        "response_sha256": r_block.get("response_sha256"),
    }

    # 2. HTTP single-block wildcard getLogs
    if head_num is not None:
        target_hex = hex(head_num)
        r_logs = rpc_client.call(
            endpoint_alias,
            http_url,
            "eth_getLogs",
            [{"fromBlock": target_hex, "toBlock": target_hex, "topics": [SUBSCRIBED_TOPICS]}],
        )
        logs_ok = r_logs.get("ok", False) and r_logs.get("error") is None and isinstance(r_logs.get("result"), list)
        report["tests"]["http_single_block_wildcard_getlogs"] = {
            "tested_block": head_num,
            "supported": logs_ok,
            "logs_count": len(r_logs.get("result", [])) if logs_ok else 0,
            "raw_error": r_logs.get("error"),
            "response_sha256": r_logs.get("response_sha256"),
        }
    else:
        report["tests"]["http_single_block_wildcard_getlogs"] = {
            "tested_block": None,
            "supported": False,
            "logs_count": 0,
            "raw_error": {"message": "Could not determine head block via HTTP"},
            "response_sha256": None,
        }

    mode_a_result: Optional[Dict[str, Any]] = None
    mode_b_result: Optional[Dict[str, Any]] = None

    if probe_mode in ("both", "single", "single_connection"):
        mode_a_result = _run_single_ws_probe_session(
            mode_name="single_connection_multi_sub",
            subscription_groups=subscription_groups,
            ws_url=ws_url,
            probe_duration_sec=probe_duration_sec,
            rpc_client=rpc_client,
            endpoint_alias=endpoint_alias,
            http_url=http_url,
            ws_opener=ws_opener,
        )
        report["tests"]["mode_a_single_connection"] = mode_a_result

    if probe_mode in ("both", "multi", "multi_connection"):
        mode_b_result = _run_single_ws_probe_session(
            mode_name="multi_connection_independent",
            subscription_groups=subscription_groups,
            ws_url=ws_url,
            probe_duration_sec=probe_duration_sec,
            rpc_client=rpc_client,
            endpoint_alias=endpoint_alias,
            http_url=http_url,
            ws_opener=ws_opener,
        )
        report["tests"]["mode_b_multi_connection"] = mode_b_result

    # Evaluate recommended_mode from empirical diff calculations
    if mode_a_result is not None and mode_b_result is not None:
        chk_a = mode_a_result["ws_vs_http_block_check"]
        chk_b = mode_b_result["ws_vs_http_block_check"]

        max_a = chk_a.get("max_abs_diff")
        max_b = chk_b.get("max_abs_diff")
        zero_a = bool(chk_a.get("all_diffs_zero"))
        zero_b = bool(chk_b.get("all_diffs_zero"))
        stat_a = chk_a.get("status")
        stat_b = chk_b.get("status")
        diff_of_max = (max_a - max_b) if (max_a is not None and max_b is not None) else None

        per_topic_diff_comp: Dict[str, Dict[str, Any]] = {}
        for e in EVENT_TABLE:
            c_a = chk_a.get("per_topic_comparison", {}).get(e.name, {})
            c_b = chk_b.get("per_topic_comparison", {}).get(e.name, {})
            diff_a_val = c_a.get("diff", 0)
            diff_b_val = c_b.get("diff", 0)
            per_topic_diff_comp[e.name] = {
                "mode_a_single_conn": {
                    "ws": c_a.get("ws", 0),
                    "http": c_a.get("http", 0),
                    "diff": diff_a_val,
                },
                "mode_b_multi_conn": {
                    "ws": c_b.get("ws", 0),
                    "http": c_b.get("http", 0),
                    "diff": diff_b_val,
                },
                "abs_diff_improvement": abs(diff_a_val) - abs(diff_b_val),
            }

        if stat_a == "DEGENERATE" and stat_b == "DEGENERATE":
            rec_mode = "DEGENERATE"
            rec_reason = "Both modes lacked observable blocks to perform ws_vs_http_block_check; status=DEGENERATE"
        elif stat_a == "DEGENERATE" and stat_b != "DEGENERATE":
            if zero_b:
                rec_mode = "multi_connection_independent"
                rec_reason = f"mode_b achieved all_diffs_zero=True (max_abs_diff={max_b}) while mode_a status=DEGENERATE"
            else:
                rec_mode = "multi_connection_independent" if (max_b is not None and max_b < 999) else "NEITHER_CAPABLE"
                rec_reason = f"mode_a status=DEGENERATE; mode_b all_diffs_zero=False (max_abs_diff={max_b})"
        elif stat_b == "DEGENERATE" and stat_a != "DEGENERATE":
            if zero_a:
                rec_mode = "single_connection_multi_sub"
                rec_reason = f"mode_a achieved all_diffs_zero=True (max_abs_diff={max_a}) while mode_b status=DEGENERATE"
            else:
                rec_mode = "single_connection_multi_sub" if (max_a is not None and max_a < 999) else "NEITHER_CAPABLE"
                rec_reason = f"mode_b status=DEGENERATE; mode_a all_diffs_zero=False (max_abs_diff={max_a})"
        elif zero_b and not zero_a:
            rec_mode = "multi_connection_independent"
            rec_reason = (
                f"mode_b achieved all_diffs_zero=True (max_abs_diff={max_b}) vs mode_a all_diffs_zero=False "
                f"(max_abs_diff={max_a}, diff={diff_of_max:+d}); multi_connection solves endpoint logs truncation"
            )
        elif zero_a and not zero_b:
            rec_mode = "single_connection_multi_sub"
            rec_reason = (
                f"mode_a achieved all_diffs_zero=True (max_abs_diff={max_a}) vs mode_b all_diffs_zero=False "
                f"(max_abs_diff={max_b}, diff={diff_of_max:+d})"
            )
        elif zero_a and zero_b:
            rec_mode = "single_connection_multi_sub"
            rec_reason = (
                f"both modes achieved all_diffs_zero=True (max_abs_diff_a={max_a}, max_abs_diff_b={max_b}, diff=0); "
                f"single_connection is recommended to conserve ws connections (1 vs {len(subscription_groups)})"
            )
        else:
            if max_b is not None and max_a is not None and max_b < max_a:
                rec_mode = "multi_connection_independent"
                rec_reason = (
                    f"neither mode achieved all_diffs_zero, but mode_b showed lower discrepancy "
                    f"(max_abs_diff_b={max_b} vs max_abs_diff_a={max_a}, diff={diff_of_max:+d})"
                )
            elif max_b is not None and max_a is not None and max_a < max_b:
                rec_mode = "single_connection_multi_sub"
                rec_reason = (
                    f"neither mode achieved all_diffs_zero, but mode_a showed lower discrepancy "
                    f"(max_abs_diff_a={max_a} vs max_abs_diff_b={max_b}, diff={diff_of_max:+d})"
                )
            else:
                rec_mode = "NEITHER_CAPABLE"
                rec_reason = (
                    f"neither mode achieved all_diffs_zero (max_abs_diff_a={max_a}, max_abs_diff_b={max_b})"
                )

        report["tests"]["modes_comparison"] = {
            "mode_a_status": stat_a,
            "mode_a_max_abs_diff": max_a,
            "mode_a_all_diffs_zero": zero_a,
            "mode_b_status": stat_b,
            "mode_b_max_abs_diff": max_b,
            "mode_b_all_diffs_zero": zero_b,
            "diff_of_max_abs_diff": diff_of_max,
            "per_topic_diff_comparison": per_topic_diff_comp,
            "recommended_mode": rec_mode,
            "recommendation_reason": rec_reason,
        }
        report["recommended_mode"] = rec_mode
        report["recommendation_reason"] = rec_reason

        # Selected mode for top-level backward compatibility
        if rec_mode == "multi_connection_independent" or (stat_b != "DEGENERATE" and stat_a == "DEGENERATE"):
            selected_res = mode_b_result
        else:
            selected_res = mode_a_result
    elif mode_b_result is not None:
        chk_b = mode_b_result["ws_vs_http_block_check"]
        zero_b = bool(chk_b.get("all_diffs_zero"))
        max_b = chk_b.get("max_abs_diff")
        rec_mode = "multi_connection_independent" if zero_b else "NEITHER_CAPABLE"
        rec_reason = f"only mode_b evaluated: all_diffs_zero={zero_b} (max_abs_diff={max_b})"
        report["recommended_mode"] = rec_mode
        report["recommendation_reason"] = rec_reason
        selected_res = mode_b_result
    else:
        assert mode_a_result is not None
        chk_a = mode_a_result["ws_vs_http_block_check"]
        zero_a = bool(chk_a.get("all_diffs_zero"))
        max_a = chk_a.get("max_abs_diff")
        rec_mode = "single_connection_multi_sub" if zero_a else "NEITHER_CAPABLE"
        rec_reason = f"only mode_a evaluated: all_diffs_zero={zero_a} (max_abs_diff={max_a})"
        report["recommended_mode"] = rec_mode
        report["recommendation_reason"] = rec_reason
        selected_res = mode_a_result

    report["tests"]["ws_newheads_subscription"] = selected_res["ws_newheads_subscription"]
    report["tests"]["ws_logs_subscriptions"] = selected_res["ws_logs_subscriptions"]
    report["tests"]["ws_logs_subscription"] = selected_res["ws_logs_subscription"]
    report["tests"]["ws_observation"] = selected_res["ws_observation"]
    report["tests"]["ws_vs_http_block_check"] = selected_res["ws_vs_http_block_check"]

    audit_end_line = rpc_client.get_current_audit_line_count()
    report["input_manifest"]["rpc_audit_line_range"] = [audit_start_line, audit_end_line]
    report["input_manifest"]["total_requests_in_run"] = rpc_client.total_requests

    http_logs_supported = report["tests"]["http_single_block_wildcard_getlogs"]["supported"]
    block_check_pass = selected_res["ws_vs_http_block_check"].get("all_diffs_zero", False)
    all_gates_pass = (
        selected_res["ws_newheads_subscription"]["supported"]
        and selected_res["ws_logs_subscription"]["supported"]
        and http_logs_supported
        and block_check_pass
    )
    req_cap_pass = rpc_client.total_requests <= 30

    overall_status = "CAPABLE_FOR_FORWARD_CAPTURE" if (all_gates_pass and req_cap_pass) else "INSUFFICIENT_CAPABILITY"
    report["overall_status"] = overall_status

    report["probe_conclusion"] = (
        f"Probe on {endpoint_alias}: "
        f"recommended_mode={report['recommended_mode']}, "
        f"selected_mode={selected_res['mode']}, "
        f"ws_newheads_supported={selected_res['ws_newheads_subscription']['supported']}, "
        f"ws_logs_supported={selected_res['ws_logs_subscription']['supported']}, "
        f"http_single_block_wildcard_getlogs_supported={http_logs_supported}, "
        f"ws_vs_http_block_check_pass={block_check_pass} (max_abs_diff={selected_res['ws_vs_http_block_check'].get('max_abs_diff')}), "
        f"total_http_requests={rpc_client.total_requests} (req_cap_pass={req_cap_pass}); "
        f"overall_status={overall_status}. "
        f"Negative results are empirical realities without whitewashing."
    )

    output_path.parent.mkdir(parents=True, exist_ok=True)
    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2)

    return report


# ---------------------------------------------------------------------------
# CLI Argument Parser & Entry Point
# ---------------------------------------------------------------------------
def parse_args():
    parser = argparse.ArgumentParser(
        description="BSC Forward Block & Log Capture (R14-BSCFWD)",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Safety Notes:
  - Zero transaction signing or broadcasting. Mined blocks only (no pending tx subscription).
  - Alchemy endpoints are disabled by default. If --allow-alchemy is passed, it raises NotImplementedError.
  - Strict rate limit <= 0.2 req/s per endpoint enforced on all HTTP requests.
  - Disk guard stops segment writing when free space < --min-free-gb (default 20 GB).
        """,
    )
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument(
        "--probe",
        action="store_true",
        help="Run one-off capability probe and save reports/BSC_FORWARD_PROBE.json",
    )
    group.add_argument(
        "--run",
        action="store_true",
        help="Run long-running continuous forward capture",
    )

    parser.add_argument(
        "--probe-duration",
        type=int,
        default=60,
        help="Observation duration in seconds for --probe (default: 60)",
    )
    parser.add_argument(
        "--max-topics-per-sub",
        type=int,
        default=DEFAULT_MAX_TOPICS_PER_SUB,
        help="Maximum topics per WS logs subscription (default: 3)",
    )
    parser.add_argument(
        "--max-ws-connections",
        type=int,
        default=DEFAULT_MAX_WS_CONNECTIONS,
        help="Maximum allowable WS connections (default: 4, exceeds -> error exit)",
    )
    parser.add_argument(
        "--probe-mode",
        choices=["both", "single", "multi"],
        default="both",
        help="Probe mode comparison (default: both [compares single vs multi connection])",
    )
    parser.add_argument(
        "--http-topics-per-request",
        type=int,
        default=None,
        help="Maximum topics per HTTP getLogs backfill call (default: all topics in single call)",
    )
    parser.add_argument(
        "--ws-events",
        type=str,
        default=",".join(DEFAULT_WS_EVENTS),
        help=f"Comma-separated list of event names to capture via WS (default: {','.join(DEFAULT_WS_EVENTS)})",
    )
    parser.add_argument(
        "--http-events",
        type=str,
        default=",".join(DEFAULT_HTTP_EVENTS),
        help=f"Comma-separated list of event names to capture via HTTP whitelist polling (default: {','.join(DEFAULT_HTTP_EVENTS)})",
    )
    parser.add_argument(
        "--http-poll-sec",
        type=float,
        default=DEFAULT_HTTP_POLL_SEC,
        help="Polling interval in seconds for HTTP whitelist getLogs (default: 60)",
    )
    parser.add_argument(
        "--confirmations",
        type=int,
        default=DEFAULT_CONFIRMATIONS,
        help="Block confirmations offset for HTTP polling (default: 3)",
    )
    parser.add_argument(
        "--http-address-batch",
        type=int,
        default=DEFAULT_HTTP_ADDRESS_BATCH,
        help=(
            "Maximum addresses per HTTP getLogs call "
            f"(default: {DEFAULT_HTTP_ADDRESS_BATCH}, the PublicNode-safe batch size; "
            "raise it explicitly for an endpoint with a looser address-array limit)"
        ),
    )
    parser.add_argument(
        "--discover-every-sec",
        type=float,
        default=DEFAULT_DISCOVER_EVERY_SEC,
        help="Interval in seconds for dynamic address discovery (default: 600)",
    )
    parser.add_argument(
        "--whitelist-config",
        type=Path,
        default=DEFAULT_WHITELIST_CONFIG,
        help=f"Path to whitelist TOML config (default: {DEFAULT_WHITELIST_CONFIG})",
    )
    parser.add_argument(
        "--whitelist-file",
        type=Path,
        default=DEFAULT_WHITELIST_FILE,
        help=f"Path to dynamic whitelist JSON file (default: {DEFAULT_WHITELIST_FILE})",
    )
    parser.add_argument(
        "--max-backfill-blocks",
        type=int,
        default=200,
        help="Maximum gap size to backfill via HTTP getLogs (default: 200)",
    )
    parser.add_argument(
        "--min-free-gb",
        type=float,
        default=20.0,
        help="Minimum free disk in GB before tripping DISK_GUARD_TRIPPED (default: 20.0)",
    )
    parser.add_argument(
        "--max-runtime-sec",
        type=float,
        default=None,
        help="Optional maximum runtime in seconds for --run",
    )
    parser.add_argument(
        "--allow-alchemy",
        action="store_true",
        default=False,
        help="Enable Alchemy endpoint path (NotImplemented in this phase; publicnode is default)",
    )
    parser.add_argument(
        "--data-dir",
        type=Path,
        default=DEFAULT_DATA_DIR,
        help=f"Directory for segments and manifest (default: {DEFAULT_DATA_DIR})",
    )
    parser.add_argument(
        "--status-file",
        type=Path,
        default=DEFAULT_STATUS_FILE,
        help=f"Status JSON output path (default: {DEFAULT_STATUS_FILE})",
    )
    parser.add_argument(
        "--probe-output",
        type=Path,
        default=DEFAULT_PROBE_FILE,
        help=f"Probe JSON output path (default: {DEFAULT_PROBE_FILE})",
    )
    parser.add_argument(
        "--stall-sec",
        type=float,
        default=DEFAULT_STALL_SEC,
        help=(
            "Watchdog: seconds without a new header (conn 0) / new message (other "
            f"conns) before a WS connection is judged stalled, closed, and reconnected "
            f"(default: {DEFAULT_STALL_SEC})"
        ),
    )
    parser.add_argument(
        "--reconnect-base-backoff-sec",
        type=float,
        default=DEFAULT_RECONNECT_BASE_BACKOFF_SEC,
        help=f"Initial WS reconnect backoff in seconds (default: {DEFAULT_RECONNECT_BASE_BACKOFF_SEC})",
    )
    parser.add_argument(
        "--reconnect-max-backoff-sec",
        type=float,
        default=DEFAULT_RECONNECT_MAX_BACKOFF_SEC,
        help=f"Maximum WS reconnect backoff in seconds (default: {DEFAULT_RECONNECT_MAX_BACKOFF_SEC})",
    )
    parser.add_argument(
        "--reconnect-stable-sec",
        type=float,
        default=DEFAULT_RECONNECT_STABLE_SEC,
        help=(
            "Watchdog: seconds a WS connection must stay connected and stall-free "
            f"before its backoff resets to the base value (default: {DEFAULT_RECONNECT_STABLE_SEC})"
        ),
    )
    parser.add_argument(
        "--global-rate-limit-per-sec",
        type=float,
        default=DEFAULT_GLOBAL_RATE_LIMIT_PER_SEC,
        help=(
            "Watchdog: shared token-bucket cap on combined WS connect/subscribe + "
            f"HTTP request rate to the endpoint, in requests/sec (default: {DEFAULT_GLOBAL_RATE_LIMIT_PER_SEC})"
        ),
    )
    parser.add_argument(
        "--stall-supervisor-tick-sec",
        type=float,
        default=DEFAULT_STALL_SUPERVISOR_TICK_SEC,
        help=(
            "R14-BSCSTALL: how often the independent supervisor thread checks "
            f"every connection's staleness against --stall-sec (default: {DEFAULT_STALL_SUPERVISOR_TICK_SEC})"
        ),
    )
    parser.add_argument(
        "--max-consecutive-header-stalls",
        type=int,
        default=DEFAULT_MAX_CONSECUTIVE_HEADER_STALLS,
        help=(
            "R14-BSCSTALL: consecutive supervisor-detected header stalls (with no "
            "real header recovered in between) after which the process exits with "
            "a non-zero code instead of continuing to reconnect in place, so "
            f"systemd Restart=on-failure can take over (default: {DEFAULT_MAX_CONSECUTIVE_HEADER_STALLS})"
        ),
    )
    parser.add_argument(
        "--heartbeat-interval-sec",
        type=float,
        default=DEFAULT_HEARTBEAT_INTERVAL_SEC,
        help=(
            "R15-HBFIX: how often the independent heartbeat/status thread writes "
            "reports/BSC_FORWARD_CAPTURE_STATUS.json, decoupled from the main "
            "loop's own discover/http_poll/backfill cadence (default: "
            f"{DEFAULT_HEARTBEAT_INTERVAL_SEC}; keep <= 30s so bsc_capture_watchdog.py's "
            "default --stale-heartbeat-sec=180 retains a wide safety margin)"
        ),
    )
    return parser.parse_args()


def main():
    args = parse_args()

    if args.allow_alchemy:
        raise NotImplementedError(
            "Alchemy endpoints are disabled in this phase per R14 requirements. "
            "Forward capture exclusively uses the free endpoint bsc-rpc.publicnode.com."
        )

    try:
        if args.probe:
            print(f"[*] Running capability probe on {DEFAULT_ENDPOINT_ALIAS} (mode={args.probe_mode})...")
            report = run_forward_probe(
                endpoint_alias=DEFAULT_ENDPOINT_ALIAS,
                http_url=DEFAULT_HTTP_URL,
                ws_url=DEFAULT_WS_URL,
                probe_duration_sec=args.probe_duration,
                max_topics_per_sub=args.max_topics_per_sub,
                max_ws_connections=args.max_ws_connections,
                probe_mode=args.probe_mode,
                output_file=args.probe_output,
            )
            print(f"[+] Probe completed. Result saved to {args.probe_output}")
            print(f"    Recommended Mode: {report.get('recommended_mode')}")
            print(f"    Conclusion: {report.get('probe_conclusion')}")
            return 0

        if args.run:
            ws_events = [e.strip() for e in args.ws_events.split(",") if e.strip()]
            http_events = [e.strip() for e in args.http_events.split(",") if e.strip()]
            collector = ForwardCollector(
                endpoint_alias=DEFAULT_ENDPOINT_ALIAS,
                http_url=DEFAULT_HTTP_URL,
                ws_url=DEFAULT_WS_URL,
                data_dir=args.data_dir,
                status_file=args.status_file,
                max_backfill_blocks=args.max_backfill_blocks,
                min_free_gb=args.min_free_gb,
                max_topics_per_sub=args.max_topics_per_sub,
                max_ws_connections=args.max_ws_connections,
                http_topics_per_request=args.http_topics_per_request,
                ws_events=ws_events,
                http_events=http_events,
                http_poll_sec=args.http_poll_sec,
                confirmations=args.confirmations,
                http_address_batch=args.http_address_batch,
                discover_every_sec=args.discover_every_sec,
                whitelist_config=args.whitelist_config,
                whitelist_file=args.whitelist_file,
                stall_sec=args.stall_sec,
                reconnect_base_backoff_sec=args.reconnect_base_backoff_sec,
                reconnect_max_backoff_sec=args.reconnect_max_backoff_sec,
                reconnect_stable_sec=args.reconnect_stable_sec,
                global_rate_limit_per_sec=args.global_rate_limit_per_sec,
                stall_supervisor_tick_sec=args.stall_supervisor_tick_sec,
                max_consecutive_header_stalls=args.max_consecutive_header_stalls,
                heartbeat_interval_sec=args.heartbeat_interval_sec,
            )
            # run_forward's return code is 1 iff the supervisor gave up after
            # max_consecutive_header_stalls (R14-BSCSTALL) -- propagate it so
            # systemd's Restart=on-failure actually triggers instead of seeing a
            # clean exit 0 that looks identical to an intentional stop.
            return collector.run_forward(max_runtime_sec=args.max_runtime_sec)
    except ValueError as e:
        print(f"[ERROR] Configuration error: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
