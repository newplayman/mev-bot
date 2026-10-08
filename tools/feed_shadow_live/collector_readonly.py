#!/usr/bin/env python3
# Vendored for feed_shadow_live from ops/t2/feed/T006-logs/collector-node.py.
# Original SHA-256: 040e796b7fc29e599ec5d8d0726aba53702af74286489e9a7dd6c7ea54dc7d2c
# Generated delta: removed the trailing T006-only P4 exemption, restored base main(), disabled RPC sampler, exposed feed host in start record.
"""
tools/feed_stage0_capture.py -- Stage 0 Unattended Node-Side Live Capture Script.

Runs on node via SSH stdin using standard library Python 3 only.
NO filesystem writes on node, NO node subprocesses, NO transactions/signing/secrets.
Outputs pure JSONL stream to stdout for local consumption and gzip compression.

Core capabilities:
1. Load formal inputs from /home/ubuntu/rhlive/inputs/ (or CLI options) and compute
   the intersection of pool_whitelist and watchlist without modifying files.
2. Construct precise log filters for V2/V3 (Swap/Sync incl Algebra) and V4
   (PoolManager address + topic0 Swap + topic1 chunked poolId).
3. Connect to official sequencer feed over TLS WebSocket with permessage-deflate.
4. Connect to local node WebSocket (8548) for newHeads and filtered logs.
5. Record mono_ns and wall_ns timestamps immediately upon network frame arrival,
   before decompression/JSON parsing. Preserve complete raw message payloads.
6. Guard P4_WINDOW (/data/census_work/P4_WINDOW) before every request and every <=0.25s;
   immediately shut down sockets if marker appears.
7. Keep startup subscriptions in a bounded burst (at most eight) so newHeads is read immediately; other runtime RPC work remains separately gated.
8. Wait for all channels ready before starting duration countdown (>=7200s qualified overlap).
9. Sample >=220 deterministic distributed fullblocks from 8547 HTTP in an independent thread.
10. Bounded writer queue; fail fast on stdout close to avoid orphaned daemons.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import http.client
import json
import os
import queue
import resource
import select
import socket
import ssl
import struct
import sys
import threading
import time
from datetime import datetime, timezone
import urllib.error
import urllib.request
import zlib
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

# ---------------------------------------------------------------------------
# Constants & Topics
# ---------------------------------------------------------------------------

V4_POOL_MANAGER_ADDRESS = "0x8366a39cc670b4001a1121b8f6a443a643e40951".lower()

# Event topics strictly matching engine/hotpath event.rs and shadow runner
TOPIC_V2_SYNC = "0x1c411e9a96e071241c2f21f7726b17ae89e3cab4c78be50e062b03a9fffbbad1".lower()
TOPIC_V2_SWAP = "0xd78ad95fa46c994b6551d0da85fc275fe613ce37657fb8d5e3d130840159d822".lower()
TOPIC_V3_SWAP = "0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67".lower()
TOPIC_V3_SWAP_ALGEBRA = "0x19b47279256b2a23a1665c810c8d55a1758940ee09377d4f8d26497a3577dc83".lower()
TOPIC_V4_SWAP = "0x40e9cecb9f5f1f1c5b9c97dec2917b7ee92e57ba5563708daca94dd84ad7112f".lower()

V2V3_SWAP_SYNC_TOPICS = [TOPIC_V2_SYNC, TOPIC_V2_SWAP, TOPIC_V3_SWAP, TOPIC_V3_SWAP_ALGEBRA]
MAX_V4_POOLIDS_PER_FILTER = 500
MAX_STARTUP_SUBSCRIPTIONS = 8


def build_node_subscriptions(intersection_meta: Dict[str, Any]) -> List[Tuple[int, str, List[Any]]]:
    """Build a bounded initial WS subscription burst, with newHeads first."""
    subscriptions: List[Tuple[int, str, List[Any]]] = [(1, "newHeads", ["newHeads"])]
    next_id = 2
    v2v3_addrs = intersection_meta.get("v2v3_addresses", [])
    if v2v3_addrs:
        subscriptions.append((next_id, "v2v3_logs", [
            "logs", {"address": v2v3_addrs, "topics": [V2V3_SWAP_SYNC_TOPICS]},
        ]))
        next_id += 1
    v4_pool_ids = intersection_meta.get("v4_pool_ids", [])
    for i in range(0, len(v4_pool_ids), MAX_V4_POOLIDS_PER_FILTER):
        chunk = v4_pool_ids[i : i + MAX_V4_POOLIDS_PER_FILTER]
        subscriptions.append((next_id, f"v4_logs_chunk_{i // MAX_V4_POOLIDS_PER_FILTER}", [
            "logs", {"address": [V4_POOL_MANAGER_ADDRESS], "topics": [[TOPIC_V4_SWAP], chunk]},
        ]))
        next_id += 1
    if len(subscriptions) > MAX_STARTUP_SUBSCRIPTIONS:
        raise ValueError(
            f"startup subscription count {len(subscriptions)} exceeds bounded burst {MAX_STARTUP_SUBSCRIPTIONS}"
        )
    return subscriptions


# ---------------------------------------------------------------------------
# Rate Limiter & P4 Guard
# ---------------------------------------------------------------------------

class SharedRateLimiter:
    """Thread-safe rate limiter enforcing <= target_rps (default 1.0 rps, max 5.0 rps)."""

    def __init__(self, max_rps: float = 1.0) -> None:
        self.min_interval = 1.0 / max(0.1, min(5.0, max_rps))
        self._lock = threading.Lock()
        self._last_call = 0.0

    def acquire(self) -> None:
        with self._lock:
            now = time.monotonic()
            elapsed = now - self._last_call
            if elapsed < self.min_interval:
                time.sleep(self.min_interval - elapsed)
            self._last_call = time.monotonic()


def check_p4_window(guard_path: str) -> bool:
    """Returns True if P4_WINDOW marker exists."""
    return bool(guard_path and os.path.exists(guard_path))


# ---------------------------------------------------------------------------
# Proc Stat & Resource Metrics Sampling
# ---------------------------------------------------------------------------

def parse_proc_stat(text: str) -> Optional[Dict[str, Any]]:
    """Safely parse /proc/{pid}/stat text, handling comm with spaces/parentheses.

    Format per proc(5):
    pid (comm) state ppid pgrp session tty_nr tpgid flags minflt cminflt majflt cmajflt
    utime stime cutime cstime priority nice num_threads itrealvalue starttime vsize rss ...
    """
    if not isinstance(text, str):
        return None
    open_paren = text.find("(")
    close_paren = text.rfind(")")
    if open_paren < 0 or close_paren < open_paren:
        return None
    try:
        pid = int(text[:open_paren].strip())
    except ValueError:
        return None
    comm = text[open_paren + 1:close_paren]
    rest = text[close_paren + 1:].strip().split()
    if len(rest) < 13:
        return None
    try:
        state = rest[0]
        ppid = int(rest[1])
        utime_ticks = int(rest[11])
        stime_ticks = int(rest[12])
        clk_tck = os.sysconf("SC_CLK_TCK") if hasattr(os, "sysconf") else 100
        utime_s = utime_ticks / clk_tck
        stime_s = stime_ticks / clk_tck
        cpu_total_s = utime_s + stime_s
        return {
            "pid": pid,
            "comm": comm,
            "state": state,
            "ppid": ppid,
            "cpu_user_s": utime_s,
            "cpu_system_s": stime_s,
            "cpu_total_s": cpu_total_s,
        }
    except (ValueError, IndexError):
        return None


def read_proc_stat(pid: int) -> Optional[Dict[str, Any]]:
    """Safely reads /proc/{pid}/stat without reading cmdline or environ."""
    path = f"/proc/{pid}/stat"
    if not os.path.exists(path):
        return None
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            content = f.read()
        return parse_proc_stat(content)
    except Exception:
        return None


def parse_proc_statm(text: str, pagesize: int = 4096) -> Optional[Dict[str, Any]]:
    """Safely parse /proc/{pid}/statm text into byte counts."""
    if not isinstance(text, str):
        return None
    parts = text.strip().split()
    if len(parts) < 2:
        return None
    try:
        virt_pages = int(parts[0])
        resident_pages = int(parts[1])
        return {
            "virt_bytes": virt_pages * pagesize,
            "resident_bytes": resident_pages * pagesize,
        }
    except ValueError:
        return None


def read_proc_statm(pid: int) -> Optional[Dict[str, Any]]:
    """Safely reads /proc/{pid}/statm."""
    path = f"/proc/{pid}/statm"
    if not os.path.exists(path):
        return None
    try:
        with open(path, "r", encoding="utf-8") as f:
            content = f.read()
        pagesize = os.sysconf("SC_PAGE_SIZE") if hasattr(os, "sysconf") else 4096
        return parse_proc_statm(content, pagesize=pagesize)
    except Exception:
        return None


def read_nitro_process(pid: Optional[int]) -> Dict[str, Any]:
    """Read only stat/statm for an explicitly selected PID, verifying comm is nitro."""
    unknown = {"status": "UNKNOWN", "pid": pid, "comm": None, "cpu_user_s": None,
               "cpu_system_s": None, "cpu_total_s": None, "resident_bytes": None,
               "maxrss_bytes": None, "cpu_status": "UNKNOWN", "rss_status": "UNKNOWN"}
    if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0:
        unknown["reason"] = "nitro_pid_not_unique_or_not_supplied"
        return unknown
    stat = read_proc_stat(pid)
    if stat is None:
        unknown["reason"] = "proc_stat_unavailable"
        return unknown
    if stat.get("comm") != "nitro":
        unknown["comm"] = stat.get("comm")
        unknown["reason"] = "pid_comm_changed"
        return unknown
    statm = read_proc_statm(pid)
    return {
        "status": "OBSERVED" if statm is not None else "PARTIAL",
        "pid": pid, "comm": "nitro", "cpu_status": "OBSERVED",
        "rss_status": "OBSERVED" if statm is not None else "UNKNOWN",
        "reason": None if statm is not None else "proc_statm_unavailable",
        "cpu_user_s": stat["cpu_user_s"], "cpu_system_s": stat["cpu_system_s"],
        "cpu_total_s": stat["cpu_total_s"],
        "resident_bytes": statm["resident_bytes"] if statm is not None else None,
        "maxrss_bytes": None,
    }


def sample_process_resources(
    *,
    last_sample_mono: Optional[float] = None,
    last_self_cpu_total_s: Optional[float] = None,
    last_parent_cpu_total_s: Optional[float] = None,
    nitro_pid: Optional[int] = None,
    last_nitro_cpu_total_s: Optional[float] = None,
    now_mono: Optional[float] = None,
) -> Dict[str, Any]:
    """Sample collector self and parent mirror (Rust) resources safely.

    RUSAGE_CHILDREN only reflects terminated child processes. The Rust mirror
    is the parent process (os.getppid()). We read /proc/{os.getppid()}/stat+statm
    to monitor the live Rust mirror without reading environment or command line.
    """
    if now_mono is None:
        now_mono = time.monotonic()
    dt_s = (now_mono - last_sample_mono) if last_sample_mono is not None else None

    # Self resource via getrusage + proc
    self_pid = os.getpid()
    try:
        r_self = resource.getrusage(resource.RUSAGE_SELF)
        self_maxrss_bytes = r_self.ru_maxrss if sys.platform == "darwin" else r_self.ru_maxrss * 1024
        self_user_s = r_self.ru_utime
        self_system_s = r_self.ru_stime
        self_cpu_total_s = self_user_s + self_system_s
    except Exception:
        self_maxrss_bytes = None
        self_user_s = None
        self_system_s = None
        self_cpu_total_s = None

    self_stat = read_proc_stat(self_pid)
    self_statm = read_proc_statm(self_pid)
    self_comm = self_stat["comm"] if self_stat else None
    self_resident_bytes = self_statm["resident_bytes"] if self_statm else None

    self_window_cpu_percent = None
    if dt_s is not None and dt_s > 0 and self_cpu_total_s is not None and last_self_cpu_total_s is not None:
        delta = max(0.0, self_cpu_total_s - last_self_cpu_total_s)
        self_window_cpu_percent = (delta / dt_s) * 100.0

    # Parent mirror resource via /proc/{os.getppid()}
    parent_pid = os.getppid()
    parent_stat = read_proc_stat(parent_pid)
    parent_statm = read_proc_statm(parent_pid)

    parent_comm = parent_stat["comm"] if parent_stat else None
    parent_user_s = parent_stat["cpu_user_s"] if parent_stat else None
    parent_system_s = parent_stat["cpu_system_s"] if parent_stat else None
    parent_cpu_total_s = parent_stat["cpu_total_s"] if parent_stat else None
    parent_resident_bytes = parent_statm["resident_bytes"] if parent_statm else None

    parent_window_cpu_percent = None
    if dt_s is not None and dt_s > 0 and parent_cpu_total_s is not None and last_parent_cpu_total_s is not None:
        delta = max(0.0, parent_cpu_total_s - last_parent_cpu_total_s)
        parent_window_cpu_percent = (delta / dt_s) * 100.0

    nitro = read_nitro_process(nitro_pid)
    nitro_window_cpu_percent = None
    nitro_window_status = "UNKNOWN"
    nitro_window_reason = "missing_prior_sample_or_monotonic_window"
    if (dt_s is not None and dt_s > 0 and nitro["cpu_total_s"] is not None
            and last_nitro_cpu_total_s is not None):
        delta = nitro["cpu_total_s"] - last_nitro_cpu_total_s
        if delta < 0:
            nitro_window_reason = "cpu_counter_decreased"
        else:
            nitro_window_cpu_percent = (delta / dt_s) * 100.0
            nitro_window_status = "OBSERVED"
            nitro_window_reason = None
    nitro["window_cpu_percent"] = nitro_window_cpu_percent
    nitro["window_cpu_status"] = nitro_window_status
    nitro["window_cpu_reason"] = nitro_window_reason
    nitro["sampling_window_s"] = dt_s

    return {
        "collector_self": {
            "pid": self_pid,
            "comm": self_comm,
            "cpu_user_s": self_user_s,
            "cpu_system_s": self_system_s,
            "cpu_total_s": self_cpu_total_s,
            "window_cpu_percent": self_window_cpu_percent,
            "resident_bytes": self_resident_bytes,
            "maxrss_bytes": self_maxrss_bytes,
        },
        "parent_mirror": {
            "pid": parent_pid,
            "comm": parent_comm,
            "cpu_user_s": parent_user_s,
            "cpu_system_s": parent_system_s,
            "cpu_total_s": parent_cpu_total_s,
            "window_cpu_percent": parent_window_cpu_percent,
            "resident_bytes": parent_resident_bytes,
            "maxrss_bytes": None,
        },
        "nitro_process": nitro,
        "sampling_window_s": dt_s,
    }


# ---------------------------------------------------------------------------
# Input Parsing & Whitelist Intersection
# ---------------------------------------------------------------------------

def compute_sha256(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def load_input_keys(path: str) -> Tuple[Set[str], str]:
    """
    Loads keys from JSON file or line-separated file, returning (keys_set, sha256).
    Normalizes keys to lowercase and validates 0x hex format.
    """
    if not os.path.exists(path):
        raise FileNotFoundError(f"Input file not found: {path}")

    with open(path, "rb") as f:
        raw_bytes = f.read()

    file_sha256 = compute_sha256(raw_bytes)
    text = raw_bytes.decode("utf-8").strip()

    keys: Set[str] = set()
    if text.startswith("["):
        data = json.loads(text)
        if isinstance(data, list):
            for item in data:
                if isinstance(item, str):
                    s = item.strip().lower()
                    if s.startswith("0x") and len(s) in (42, 66) and not s[2:].replace("0", "") == "":
                        keys.add(s)
    elif text.startswith("{"):
        data = json.loads(text)
        if isinstance(data, dict):
            # Might be dict with keys or 'pools' field
            target_dict = data.get("pools", data)
            if isinstance(target_dict, dict):
                for k in target_dict.keys():
                    if isinstance(k, str):
                        s = k.strip().lower()
                        if s.startswith("0x") and len(s) in (42, 66) and not s[2:].replace("0", "") == "":
                            keys.add(s)
    else:
        for line in text.splitlines():
            clean = line.split("#")[0].strip().lower()
            if clean.startswith("0x") and len(clean) in (42, 66) and not clean[2:].replace("0", "") == "":
                keys.add(clean)

    if not keys:
        raise ValueError(f"No valid keys loaded from {path}")

    return keys, file_sha256


def derive_whitelist_intersection(
    pool_whitelist_file: str,
    watchlist_file: str,
) -> Dict[str, Any]:
    """Derives intersection of pool_whitelist and watchlist, separating V2/V3 and V4 pools."""
    pw_keys, pw_sha256 = load_input_keys(pool_whitelist_file)
    wl_keys, wl_sha256 = load_input_keys(watchlist_file)

    intersection = pw_keys & wl_keys
    if not intersection:
        raise ValueError("Intersection of pool_whitelist and watchlist is empty (fail-closed)")

    v2v3_addrs = sorted([k for k in pw_keys if len(k) == 42])
    v4_pool_ids = sorted([k for k in pw_keys if len(k) == 66])

    return {
        "pool_whitelist_sha256": pw_sha256,
        "watchlist_sha256": wl_sha256,
        "total_whitelist": len(pw_keys),
        "total_watchlist": len(wl_keys),
        "intersection_total": len(intersection),
        "capture_scope": "full_whitelist",
        "unknown_watchlist_metadata": len(pw_keys - wl_keys),
        "v2v3_count": len(v2v3_addrs),
        "v4_count": len(v4_pool_ids),
        "v2v3_addresses": v2v3_addrs,
        "v4_pool_ids": v4_pool_ids,
    }


def start_input_metadata(intersection_meta: Dict[str, Any]) -> Dict[str, Any]:
    """Return immutable whitelist identity plus full pool-type denominators."""
    return {
        "pool_whitelist_sha256": intersection_meta["pool_whitelist_sha256"],
        "watchlist_sha256": intersection_meta["watchlist_sha256"],
        "intersection_total": intersection_meta["intersection_total"],
        "capture_scope": intersection_meta["capture_scope"],
        "whitelist_total": intersection_meta["total_whitelist"],
        "unknown_watchlist_metadata": intersection_meta["unknown_watchlist_metadata"],
        "v2v3_count": intersection_meta["v2v3_count"],
        "v4_count": intersection_meta["v4_count"],
        "v2v3_addresses": intersection_meta["v2v3_addresses"],
        "v4_pool_ids": intersection_meta["v4_pool_ids"],
    }


# ---------------------------------------------------------------------------
# Standard Library WebSocket Client (with PMD support)
# ---------------------------------------------------------------------------

class RawWSClient:
    """
    Standard library WebSocket client supporting permessage-deflate (PMD).
    Captures mono_ns and wall_ns upon raw frame arrival before decompression.
    """

    def __init__(
        self,
        host: str,
        port: int,
        tls: bool = False,
        path: str = "/",
        enable_pmd: bool = False,
        timeout: float = 10.0,
    ) -> None:
        self.host = host
        self.port = port
        self.tls = tls
        self.path = path
        self.enable_pmd = enable_pmd

        raw_sock = socket.create_connection((host, port), timeout=timeout)
        if tls:
            ctx = ssl.create_default_context()
            self.sock: socket.socket = ctx.wrap_socket(raw_sock, server_hostname=host)
        else:
            self.sock = raw_sock

        key = base64.b64encode(os.urandom(16)).decode()
        headers = [
            f"GET {path} HTTP/1.1",
            f"Host: {host if port in (80, 443) else f'{host}:{port}'}",
            "Upgrade: websocket",
            "Connection: Upgrade",
            f"Sec-WebSocket-Key: {key}",
            "Sec-WebSocket-Version: 13",
            "Arbitrum-Feed-Client-Version: 2",
        ]
        if enable_pmd:
            headers.append(
                "Sec-WebSocket-Extensions: permessage-deflate; client_no_context_takeover; server_no_context_takeover"
            )

        handshake = "\r\n".join(headers) + "\r\n\r\n"
        self.sock.sendall(handshake.encode())

        resp = b""
        while b"\r\n\r\n" not in resp:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise ConnectionError("Connection closed during WebSocket handshake")
            resp += chunk

        header_bytes, self.b = resp.split(b"\r\n\r\n", 1)
        status_line = header_bytes.split(b"\r\n")[0]
        if b"101" not in status_line:
            raise ConnectionError(f"WebSocket upgrade rejected: {status_line.decode('latin1', errors='replace')}")

        accept_expected = base64.b64encode(
            hashlib.sha1((key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode()).digest()
        )
        if accept_expected.lower() not in header_bytes.lower():
            raise ConnectionError("Invalid Sec-WebSocket-Accept header")

        self.parts: List[bytes] = []
        self.z = zlib.decompressobj(-15) if enable_pmd else None
        self.reset_z = b"server_no_context_takeover" in header_bytes if enable_pmd else False
        self.compressed = False
        self.closed = False

    def send(self, payload: Any, op: int = 1) -> None:
        """Sends a WebSocket frame masked from client side."""
        data = payload if isinstance(payload, bytes) else json.dumps(payload).encode("utf-8")
        n = len(data)
        mask = os.urandom(4)
        h = bytes([128 | op, 128 | (n if n < 126 else 126 if n < 65536 else 127)])
        if n >= 126:
            h += struct.pack("!H" if n < 65536 else "!Q", n)
        self.sock.sendall(h + mask + bytes(x ^ mask[i % 4] for i, x in enumerate(data)))

    def pull_frames(self) -> List[Tuple[int, int, bytes]]:
        """
        Parses complete frames from buffered bytes.
        Returns list of tuples: (mono_ns, wall_ns, assembled_bytes).
        """
        messages: List[Tuple[int, int, bytes]] = []
        while len(self.b) >= 2:
            first, second = self.b[:2]
            n = second & 127
            pos = 2
            if n == 126:
                if len(self.b) < 4:
                    break
                n = struct.unpack("!H", self.b[2:4])[0]
                pos = 4
            elif n == 127:
                if len(self.b) < 10:
                    break
                n = struct.unpack("!Q", self.b[2:10])[0]
                pos = 10

            masked = second & 128
            if masked:
                pos += 4
            if n > 32 * 1024 * 1024:
                raise ValueError("oversized WebSocket frame")
            if len(self.b) < pos + n:
                break

            data = self.b[pos : pos + n]
            mask = self.b[pos - 4 : pos] if masked else None
            self.b = self.b[pos + n :]

            # Capture exact arrival timestamp prior to decompression or json parse
            arrival_mono = time.monotonic_ns()
            arrival_wall = time.time_ns()

            if masked and mask:
                data = bytes(v ^ mask[i % 4] for i, v in enumerate(data))

            op = first & 15
            fin = bool(first & 128)

            if op in (1, 2):
                self.compressed = bool(first & 64)

            if op == 9:  # PING
                self.send(data, op=10)  # PONG
                continue
            if op == 8:  # CLOSE
                self.closed = True
                raise EOFError("WebSocket server sent close frame")

            if op in (0, 1, 2):
                self.parts.append(data)
                if fin:
                    whole = b"".join(self.parts)
                    self.parts = []
                    if self.compressed and self.z:
                        whole = self.z.decompress(whole + b"\x00\x00\xff\xff")
                        if self.reset_z:
                            self.z = zlib.decompressobj(-15)
                    messages.append((arrival_mono, arrival_wall, whole))

        return messages

    def close(self) -> None:
        self.closed = True
        try:
            self.sock.close()
        except Exception:
            pass


# ---------------------------------------------------------------------------
# Collector Engine
# ---------------------------------------------------------------------------

class FeedStage0Collector:
    def __init__(self, args: argparse.Namespace) -> None:
        self.args = args
        self.duration_target = float(args.duration)
        self.guard_path = args.p4_window_path
        self.sample_target = int(args.sample_target)
        self.sample_skip_heads = int(args.sample_skip_heads)
        self.sample_interval = max(0.2, self.duration_target / 240.0)
        nitro_pid_text = os.environ.get("FEED_SHADOW_OBSERVE_NITRO_PID", "")
        self.nitro_pid = int(nitro_pid_text) if nitro_pid_text.isascii() and nitro_pid_text.isdigit() and int(nitro_pid_text) > 0 else None

        self.limiter = SharedRateLimiter(max_rps=float(args.max_rps))
        self.writer_queue: queue.Queue[Optional[Tuple[bytes, bool]]] = queue.Queue(maxsize=32768)
        self.writer_byte_limit = 32 * 1024 * 1024
        self.writer_pending_bytes = 0
        self._writer_budget_lock = threading.Lock()
        self.writer_failed = threading.Event()
        self.writer_finished = threading.Event()
        self.writer_end_written = threading.Event()
        self.writer_drain_deadline: Optional[float] = None
        self.sample_queue: queue.Queue[Tuple[int, str]] = queue.Queue(maxsize=1000)

        self.shutdown_event = threading.Event()
        self.feed_ready = threading.Event()
        self.node_ws_ready = threading.Event()
        self.channels_ready = threading.Event()

        self.feed_client: Optional[RawWSClient] = None
        self.node_client: Optional[RawWSClient] = None

        self.start_mono: float = 0.0
        self.start_wall: int = 0
        self.target_end_mono: float = 0.0

        self.counts: Dict[str, int] = {
            "feed": 0,
            "head": 0,
            "logs": 0,
            "rpc_block": 0,
        }
        self.total_bytes_written = 0
        self.head_sequence = 0
        self.latest_head_lag_s: Optional[float] = None
        self.latest_head_number: Optional[int] = None
        self.latest_head_timestamp: Optional[int] = None
        self.last_sample_mono = 0.0
        self.last_res_sample_mono: Optional[float] = None
        self.last_self_cpu_total: Optional[float] = None
        self.last_parent_cpu_total: Optional[float] = None
        self.last_nitro_cpu_total: Optional[float] = None
        self.active_sockets: List[socket.socket] = []
        self._sockets_lock = threading.Lock()

    def register_socket(self, s: socket.socket) -> None:
        with self._sockets_lock:
            self.active_sockets = [x for x in self.active_sockets if x.fileno() >= 0]
            self.active_sockets.append(s)

    def request_gate(self) -> None:
        self.limiter.acquire()
        if self.shutdown_event.is_set() or check_p4_window(self.guard_path):
            raise RuntimeError("request cancelled by stop/P4_WINDOW")

    def close_all_sockets(self) -> None:
        with self._sockets_lock:
            for s in self.active_sockets:
                try:
                    s.shutdown(socket.SHUT_RDWR)
                    s.close()
                except Exception:
                    pass
            self.active_sockets.clear()

    def emit(self, record: Dict[str, Any]) -> None:
        """Nonblocking bounded byte budget includes the in-flight stdout record."""
        if self.shutdown_event.is_set() and record.get("kind") not in ("end", "guard_trip", "error"):
            return
        line = (json.dumps(record, separators=(",", ":")) + "\n").encode("utf-8")
        with self._writer_budget_lock:
            overflow = self.writer_pending_bytes + len(line) > self.writer_byte_limit
            if not overflow:
                self.writer_pending_bytes += len(line)
                try:
                    self.writer_queue.put_nowait((line, record.get("kind") == "end"))
                except queue.Full:
                    self.writer_pending_bytes -= len(line)
                    overflow = True
        if overflow:
            self.writer_failed.set()
            self.shutdown_event.set()
            self.close_all_sockets()
            sys.stderr.write("[FATAL] Writer byte budget overflow; aborting to prevent OOM\n")
            sys.stderr.flush()
            raise SystemExit(3)

    def finish_writer(self, writer_t: threading.Thread, timeout: float = 60.0) -> bool:
        self.writer_drain_deadline = time.monotonic() + timeout
        try:
            self.writer_queue.put(None, timeout=timeout)
        except queue.Full:
            self.writer_failed.set()
        remaining = max(0.0, self.writer_drain_deadline - time.monotonic())
        writer_t.join(timeout=remaining + 0.5)
        return self.writer_finished.is_set() and not self.writer_failed.is_set()

    # -----------------------------------------------------------------------
    # Background Workers
    # -----------------------------------------------------------------------

    def guard_monitor_worker(self) -> None:
        """Checks P4_WINDOW guard every <=0.25s while capturing."""
        while not self.shutdown_event.is_set():
            if check_p4_window(self.guard_path):
                now_mono = time.monotonic_ns()
                now_wall = time.time_ns()
                self.shutdown_event.set()
                self.close_all_sockets()
                self.emit({
                    "kind": "guard_trip",
                    "reason": "P4_WINDOW_DETECTED",
                    "path": self.guard_path,
                    "mono_ns": now_mono,
                    "wall_ns": now_wall,
                })
                self.shutdown_event.set()
                self.close_all_sockets()
                break
            time.sleep(0.20)

    def writer_worker(self) -> None:
        """Nonblocking stdout writes allow a bounded drain despite backpressure."""
        try:
            fd = sys.stdout.fileno()
            os.set_blocking(fd, False)
            while True:
                if self.writer_drain_deadline is not None and time.monotonic() >= self.writer_drain_deadline:
                    raise TimeoutError("stdout drain deadline exceeded")
                try:
                    item = self.writer_queue.get(timeout=0.2)
                except queue.Empty:
                    continue
                if item is None:
                    break
                line, is_end = item
                offset = 0
                while offset < len(line):
                    if self.writer_drain_deadline is not None and time.monotonic() >= self.writer_drain_deadline:
                        raise TimeoutError("stdout drain deadline exceeded")
                    _, writable, _ = select.select([], [fd], [], 0.2)
                    if not writable:
                        continue
                    try:
                        written = os.write(fd, memoryview(line)[offset:])
                    except (BlockingIOError, InterruptedError):
                        continue
                    if written <= 0:
                        raise BrokenPipeError("stdout write returned zero")
                    offset += written
                self.total_bytes_written += len(line)
                with self._writer_budget_lock:
                    self.writer_pending_bytes -= len(line)
                if is_end:
                    self.writer_end_written.set()
        except (OSError, ValueError) as exc:
            self.writer_failed.set()
            self.shutdown_event.set()
            self.close_all_sockets()
            sys.stderr.write(f"[FATAL] stdout writer failed: {type(exc).__name__}\n")
            sys.stderr.flush()
        finally:
            self.writer_finished.set()

    def feed_reader_worker(self) -> None:
        """Maintains TLS WebSocket reader for official sequencer feed."""
        try:
            if check_p4_window(self.guard_path):
                raise RuntimeError("P4_WINDOW detected before feed connect")

            self.feed_client = RawWSClient(
                host=self.args.feed_host,
                port=int(self.args.feed_port),
                tls=bool(self.args.feed_tls),
                path=self.args.feed_path,
                enable_pmd=True,
            )
            self.register_socket(self.feed_client.sock)

            while not self.shutdown_event.is_set():
                if check_p4_window(self.guard_path):
                    self.shutdown_event.set()
                    break

                sock = self.feed_client.sock
                pending = getattr(sock, "pending", lambda: 0)()
                if pending == 0:
                    r, _, _ = select.select([sock], [], [], 0.25)
                    if not r:
                        continue

                chunk = sock.recv(65536)
                if not chunk:
                    raise EOFError("Official feed WebSocket connection closed")
                self.feed_client.b += chunk

                for mono_ns, wall_ns, raw_bytes in self.feed_client.pull_frames():
                    text = raw_bytes.decode("utf-8")
                    parsed_json: Optional[Any] = None
                    seq: Optional[int] = None
                    try:
                        parsed_json = json.loads(text)
                        # Extract first sequenceNumber if present
                        if isinstance(parsed_json, dict):
                            msgs = parsed_json.get("messages")
                            if isinstance(msgs, list) and msgs and isinstance(msgs[0], dict):
                                seq = msgs[0].get("sequenceNumber")
                    except Exception:
                        parsed_json = text

                    self.emit({
                        "kind": "feed",
                        "mono_ns": mono_ns,
                        "wall_ns": wall_ns,
                        "seq": seq,
                        "raw": text,
                    })
                    self.counts["feed"] += 1

                    if not self.feed_ready.is_set():
                        self.feed_ready.set()

        except Exception as e:
            if not self.shutdown_event.is_set():
                self.emit({"kind": "error", "channel": "official_feed", "error": str(e), "mono_ns": time.monotonic_ns()})
                self.shutdown_event.set()
        finally:
            if self.feed_client:
                self.feed_client.close()

    def sample_rpc_worker(self) -> None:
        """Idle placeholder: T007 observer does not poll 8547 full blocks."""
        while not self.shutdown_event.wait(0.25):
            pass

    def node_ws_worker(self, intersection_meta: Dict[str, Any]) -> None:
        """Maintains local node WS (8548) for newHeads and whitelist-filtered logs."""
        try:
            if check_p4_window(self.guard_path):
                raise RuntimeError("P4_WINDOW detected before node WS connect")

            node_parts = self.args.node_ws_url.split(":")
            host = node_parts[0]
            port = int(node_parts[1]) if len(node_parts) > 1 else 8548

            self.node_client = RawWSClient(
                host=host,
                port=port,
                tls=False,
                path="/",
                enable_pmd=False,
            )
            self.register_socket(self.node_client.sock)

            # Send a bounded burst (newHeads first), then immediately enter the
            # read loop so queued headers retain their collector arrival time.
            subscriptions = build_node_subscriptions(intersection_meta)
            pending_acks: Dict[int, str] = {}
            for sub_id, stream_kind, params in subscriptions:
                if check_p4_window(self.guard_path):
                    raise RuntimeError("P4_WINDOW detected during startup subscriptions")
                pending_acks[sub_id] = stream_kind
                self.node_client.send({
                    "jsonrpc": "2.0",
                    "id": sub_id,
                    "method": "eth_subscribe",
                    "params": params,
                })

            subscription_map: Dict[str, str] = {}  # subscription_id -> stream_kind

            while not self.shutdown_event.is_set():
                if check_p4_window(self.guard_path):
                    self.shutdown_event.set()
                    break

                sock = self.node_client.sock
                r, _, _ = select.select([sock], [], [], 0.25)
                if not r:
                    continue

                chunk = sock.recv(65536)
                if not chunk:
                    raise EOFError("Local node WebSocket connection closed")
                self.node_client.b += chunk

                for mono_ns, wall_ns, raw_bytes in self.node_client.pull_frames():
                    text = raw_bytes.decode("utf-8")
                    try:
                        msg = json.loads(text)
                    except Exception:
                        continue

                    # Handle subscription ACKs
                    req_id = msg.get("id")
                    if req_id is not None and req_id in pending_acks:
                        sub_kind = pending_acks.pop(req_id)
                        sub_result = msg.get("result")
                        if not sub_result or msg.get("error"):
                            raise RuntimeError("subscription rejected: " + json.dumps(msg))
                        if sub_result:
                            subscription_map[sub_result] = sub_kind
                            self.emit({
                                "kind": "subscription_ack",
                                "id": req_id,
                                "stream": sub_kind,
                                "subscription": sub_result,
                                "mono_ns": mono_ns,
                                "wall_ns": wall_ns,
                            })
                        if not pending_acks and not self.node_ws_ready.is_set():
                            self.node_ws_ready.set()
                        continue

                    # Handle subscription events
                    params = msg.get("params") or {}
                    sub_val = params.get("subscription")
                    stream = subscription_map.get(sub_val, "unknown")
                    result = params.get("result") or {}

                    if stream == "newHeads":
                        b_num_str = result.get("number")
                        b_hash = result.get("hash")
                        b_ts_raw = result.get("timestamp")
                        b_num = int(b_num_str, 16) if isinstance(b_num_str, str) else b_num_str
                        b_ts = int(b_ts_raw, 16) if isinstance(b_ts_raw, str) and b_ts_raw.startswith("0x") else (b_ts_raw if isinstance(b_ts_raw, int) else None)
                        head_lag_s = None
                        if b_ts is not None:
                            now_wall_s = wall_ns // 1_000_000_000
                            head_lag_s = max(0.0, float(now_wall_s - b_ts))
                            self.latest_head_lag_s = head_lag_s
                            self.latest_head_timestamp = b_ts
                        self.latest_head_number = b_num

                        self.emit({
                            "kind": "head",
                            "mono_ns": mono_ns,
                            "wall_ns": wall_ns,
                            "block": b_num_str,
                            "block_number": b_num,
                            "block_hash": b_hash,
                            "head_timestamp": b_ts,
                            "head_lag_s": head_lag_s,
                            "raw": text,
                        })
                        self.counts["head"] += 1
                        self.head_sequence += 1

                        # Fullblock sampling schedule
                        if (
                            self.channels_ready.is_set()
                            and self.head_sequence > self.sample_skip_heads
                            and b_num is not None
                            and b_hash
                        ):
                            now_mono = time.monotonic()
                            if now_mono - self.last_sample_mono >= self.sample_interval:
                                self.last_sample_mono = now_mono
                                try:
                                    self.sample_queue.put_nowait((b_num, b_hash))
                                except queue.Full:
                                    pass

                    elif "logs" in stream:
                        self.emit({
                            "kind": "logs",
                            "mono_ns": mono_ns,
                            "wall_ns": wall_ns,
                            "stream": stream,
                            "block": result.get("blockNumber"),
                            "tx": result.get("transactionHash"),
                            "address": result.get("address"),
                            "topics": result.get("topics"),
                            "raw": text,
                        })
                        self.counts["logs"] += 1

        except Exception as e:
            if not self.shutdown_event.is_set():
                self.emit({"kind": "error", "channel": "node_ws", "error": str(e), "mono_ns": time.monotonic_ns()})
                self.shutdown_event.set()
        finally:
            if self.node_client:
                self.node_client.close()

    # -----------------------------------------------------------------------
    # Main Orchestrator Loop
    # -----------------------------------------------------------------------

    def run(self) -> int:
        start_pid = os.getpid()
        init_mono = time.monotonic_ns()
        init_wall = time.time_ns()

        # Parent review: writer must exist even for fail-closed startup records.
        writer_t = threading.Thread(target=self.writer_worker, daemon=True)
        writer_t.start()

        # Step 1: Guard check before startup
        if check_p4_window(self.guard_path):
            self.emit({
                "kind": "guard_trip",
                "reason": "P4_WINDOW_PRESENT_AT_START",
                "path": self.guard_path,
                "mono_ns": init_mono,
                "wall_ns": init_wall,
            })
            self.finish_writer(writer_t)
            return 2

        # Step 2: Derive whitelist intersection
        try:
            intersection_meta = derive_whitelist_intersection(
                pool_whitelist_file=self.args.pool_whitelist_file,
                watchlist_file=self.args.watchlist_file,
            )
        except Exception as e:
            self.emit({
                "kind": "error",
                "phase": "init_inputs",
                "error": str(e),
                "mono_ns": init_mono,
                "wall_ns": init_wall,
            })
            self.finish_writer(writer_t)
            return 1

        # Emit initial start metadata
        self.emit({
            "kind": "start",
            "pid": start_pid,
            "mono_ns": init_mono,
            "wall_ns": init_wall,
            "duration_target_s": self.duration_target,
            "feed_host": self.args.feed_host,
            "clock_implementation": time.get_clock_info("monotonic").implementation,
            "arrival_definition": "complete WS frame extracted before PMD/json; same node clock",
            "inputs": start_input_metadata(intersection_meta),
        })

        # Writer was started before the startup gates.

        # Start P4 guard monitor thread
        guard_t = threading.Thread(target=self.guard_monitor_worker, daemon=True)
        guard_t.start()

        # Start RPC worker thread
        rpc_t = threading.Thread(target=self.sample_rpc_worker, daemon=True)
        rpc_t.start()

        # Start reader threads
        feed_t = threading.Thread(target=self.feed_reader_worker, daemon=True)
        feed_t.start()

        node_t = threading.Thread(target=self.node_ws_worker, args=(intersection_meta,), daemon=True)
        node_t.start()

        # Step 3: Wait until all channels acknowledged ready
        ready_timeout = 60.0
        wait_start = time.monotonic()
        while not (self.feed_ready.is_set() and self.node_ws_ready.is_set()):
            if self.shutdown_event.is_set():
                break
            if time.monotonic() - wait_start > ready_timeout:
                self.emit({
                    "kind": "error",
                    "channel": "ready_gate",
                    "error": "Timeout waiting for channels to become ready",
                    "mono_ns": time.monotonic_ns(),
                })
                self.shutdown_event.set()
                break
            time.sleep(0.1)

        if not self.shutdown_event.is_set():
            # Qualified duration begins NOW
            stop_before = os.environ.get("FEED_SHADOW_STOP_BEFORE_UTC", "").strip()
            retry_tag = os.environ.get("FEED_SHADOW_RETRY_AUTHORIZATION_TAG", "").strip() or None
            planned_duration = self.duration_target
            if stop_before:
                try:
                    stop_dt = datetime.fromisoformat(stop_before.replace("Z", "+00:00"))
                    if stop_dt.tzinfo is None:
                        raise ValueError("timezone required")
                    planned_duration = stop_dt.timestamp() - time.time()
                except (ValueError, OverflowError):
                    self.emit({"kind":"error","channel":"capture_plan","error":"invalid FEED_SHADOW_STOP_BEFORE_UTC","mono_ns":time.monotonic_ns()})
                    self.shutdown_event.set()
                    planned_duration = 0
            if stop_before and planned_duration < 1500:
                self.emit({"kind":"error","channel":"capture_plan","error":"remaining window below 1500s minimum","remaining_s":planned_duration,"mono_ns":time.monotonic_ns()})
                self.shutdown_event.set()
            if not self.shutdown_event.is_set():
                self.duration_target = planned_duration
                self.channels_ready.set()
            self.start_mono = time.monotonic()
            self.start_wall = time.time_ns()
            self.target_end_mono = self.start_mono + self.duration_target
            if not self.shutdown_event.is_set():
                ready_ns = time.monotonic_ns()
                self.emit({"kind":"capture_plan","retry_authorization_tag":retry_tag,"minimum_valid_duration_s":1500 if stop_before else None,"stop_before_utc":stop_before or None,"duration_s":self.duration_target,"channels_ready_mono_ns":ready_ns,"target_end_mono_ns":int(self.target_end_mono*1e9)})
                self.emit({
                    "kind": "channels_ready",
                    "mono_ns": ready_ns,
                    "wall_ns": self.start_wall,
                    "duration_s": self.duration_target,
                    "target_end_mono_s": self.target_end_mono,
                    "target_end_mono_ns": int(self.target_end_mono * 1e9),
                })

            # Main capture loop
            last_progress = time.monotonic()
            while not self.shutdown_event.is_set():
                now_m = time.monotonic()
                if now_m >= self.target_end_mono:
                    break

                if now_m - last_progress >= 15.0:
                    res = sample_process_resources(
                        last_sample_mono=self.last_res_sample_mono,
                        last_self_cpu_total_s=self.last_self_cpu_total,
                        last_parent_cpu_total_s=self.last_parent_cpu_total,
                        nitro_pid=self.nitro_pid,
                        last_nitro_cpu_total_s=self.last_nitro_cpu_total,
                        now_mono=now_m,
                    )
                    self.last_res_sample_mono = now_m
                    self.last_self_cpu_total = res["collector_self"]["cpu_total_s"]
                    self.last_parent_cpu_total = res["parent_mirror"]["cpu_total_s"]
                    self.last_nitro_cpu_total = res["nitro_process"]["cpu_total_s"]

                    self.emit({
                        "kind": "progress",
                        "elapsed_s": now_m - self.start_mono,
                        "mono_ns": time.monotonic_ns(),
                        "wall_ns": time.time_ns(),
                        "counts": dict(self.counts),
                        "bytes_written": self.total_bytes_written,
                        "resource_metrics": res,
                        # Flattened backwards-compatible keys
                        "mem_rss_bytes": res["collector_self"]["maxrss_bytes"],
                        "proc_resident_bytes": res["collector_self"]["resident_bytes"],
                        "cpu_user_s": res["collector_self"]["cpu_user_s"],
                        "cpu_system_s": res["collector_self"]["cpu_system_s"],
                        "parent_comm": res["parent_mirror"]["comm"],
                        "parent_resident_bytes": res["parent_mirror"]["resident_bytes"],
                        "parent_cpu_total_s": res["parent_mirror"]["cpu_total_s"],
                        "parent_window_cpu_percent": res["parent_mirror"]["window_cpu_percent"],
                        "head_lag_s": self.latest_head_lag_s,
                        "latest_head_number": self.latest_head_number,
                        "writer_queue_depth": self.writer_queue.qsize(),
                        "writer_pending_bytes": self.writer_pending_bytes,
                        "writer_byte_limit": self.writer_byte_limit,
                    })
                    last_progress = now_m

                time.sleep(0.25)

        # Teardown
        final_elapsed = (time.monotonic() - self.start_mono) if self.channels_ready.is_set() else 0.0
        final_status = "COMPLETED" if (self.channels_ready.is_set() and time.monotonic() >= self.target_end_mono) else "TERMINATED"
        if check_p4_window(self.guard_path):
            final_status = "GUARD_TRIP_P4_WINDOW"

        self.shutdown_event.set()
        self.close_all_sockets()
        for reader in (feed_t, node_t, rpc_t, guard_t):
            reader.join(timeout=6.0)

        final_resource = sample_process_resources(
            last_sample_mono=self.last_res_sample_mono,
            last_self_cpu_total_s=self.last_self_cpu_total,
            last_parent_cpu_total_s=self.last_parent_cpu_total,
            nitro_pid=self.nitro_pid,
            last_nitro_cpu_total_s=self.last_nitro_cpu_total,
            now_mono=time.monotonic(),
        )

        self.emit({
            "kind": "end",
            "status": final_status,
            "mono_ns": time.monotonic_ns(),
            "wall_ns": time.time_ns(),
            "elapsed_s": final_elapsed,
            "counts": dict(self.counts),
            "total_bytes_written": self.total_bytes_written,
            "resource_metrics": final_resource,
        })

        self.shutdown_event.set()
        self.close_all_sockets()

        drained = self.finish_writer(writer_t)
        complete = final_status == "COMPLETED" and drained and self.writer_end_written.is_set()
        return 0 if complete else 2


# ---------------------------------------------------------------------------
# CLI Entrypoint
# ---------------------------------------------------------------------------

def parse_args(argv: Optional[List[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Stage 0 unattended node capture")
    parser.add_argument("--duration", type=float, default=7210.0, help="Capture duration in seconds (after ready gate)")
    parser.add_argument("--inputs-dir", type=str, default="/home/ubuntu/rhlive/inputs", help="Inputs directory")
    parser.add_argument("--pool-whitelist-file", type=str, default="", help="Path to pool_whitelist.json")
    parser.add_argument("--watchlist-file", type=str, default="", help="Path to watchlist.json")
    parser.add_argument("--node-ws-url", type=str, default="127.0.0.1:8548", help="Local node WS host:port")
    parser.add_argument("--node-http-url", type=str, default="http://127.0.0.1:8547", help="Local node HTTP url")
    parser.add_argument("--feed-host", type=str, default="feed.mainnet.chain.robinhood.com", help="Feed host")
    parser.add_argument("--feed-port", type=int, default=443, help="Feed port")
    parser.add_argument("--feed-path", type=str, default="/", help="Feed path")
    parser.add_argument("--feed-tls", action="store_true", default=True, help="Use TLS for feed")
    parser.add_argument("--p4-window-path", type=str, default="/data/census_work/P4_WINDOW", help="P4_WINDOW guard path")
    parser.add_argument("--sample-target", type=int, default=220, help="Target newHead samples")
    parser.add_argument("--sample-skip-heads", type=int, default=5, help="Number of initial heads to skip")
    parser.add_argument("--max-rps", type=float, default=1.0, help="Max requests per second for RPC/subscribe")
    args = parser.parse_args(argv)

    if not args.pool_whitelist_file:
        args.pool_whitelist_file = os.path.join(args.inputs_dir, "pool_whitelist.json")
    if not args.watchlist_file:
        args.watchlist_file = os.path.join(args.inputs_dir, "watchlist.json")

    return args


def main(argv: Optional[List[str]] = None) -> int:
    args = parse_args(argv)
    collector = FeedStage0Collector(args)
    return collector.run()




if __name__ == '__main__':
    sys.exit(main())
