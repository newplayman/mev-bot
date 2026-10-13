#!/usr/bin/env python3
"""Host-level RPC guard providing cross-process rate limiting, locking, and ban management.

硬规则："绝不烧 IP"。
跨进程保障：
1. ~/.cache/c2-rpc-guard/<host>.lock (fcntl.flock)，每个目标主机一个跨进程互斥锁，持锁期间发一次请求。
2. ~/.cache/c2-rpc-guard/<host>.last 保证同主机跨进程请求时间戳间隔 >= 1.0s（可按主机配置）。
3. ~/.cache/c2-rpc-guard/<host>.ban 封禁文件（JSON: until_epoch, reason, utc）。
   存在且未过期时抛出 HostBanned，阻断网络请求。支持永久封禁 (until_epoch=4102444800)。
4. 遇 HTTP 429 或 JSON-RPC "rate limit"/"request limit reached" (-32011) 时，自动写入 ban=now+600s，
   并在 ~/.cache/c2-rpc-guard/events.jsonl 记录一行。
"""
from __future__ import annotations

import contextlib
import fcntl
import json
import os
import re
import time
import urllib.parse
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator, Optional

DEFAULT_CACHE_DIR = Path.home() / ".cache" / "c2-rpc-guard"
PERMANENT_BAN_EPOCH = 4102444800  # 2100-01-01T00:00:00Z
HARD_HOURLY_CAP = 2400


def get_effective_hourly_cap(env_override: Optional[int | str] = None) -> int:
    """Return hourly cap, strictly bounded by HARD_HOURLY_CAP (2400)."""
    raw = os.environ.get("C112_GATE_HOURLY_CAP") if env_override is None else env_override
    if raw is not None:
        try:
            val = int(raw)
            return min(val, HARD_HOURLY_CAP)
        except (ValueError, TypeError):
            pass
    return HARD_HOURLY_CAP


class GateTrip(RuntimeError):
    """Permanent stop or safety trip required by RPC gate."""


class HostBanned(Exception):
    """Raised when a request is attempted against a banned host."""

    def __init__(self, host: str, until_epoch: float, reason: str):
        self.host = host
        self.until_epoch = until_epoch
        self.reason = reason
        super().__init__(f"Host '{host}' is banned until epoch {until_epoch}: {reason}")


def get_guard_dir() -> Path:
    override = os.environ.get("C2_RPC_GUARD_DIR")
    if override:
        p = Path(override)
    else:
        p = DEFAULT_CACHE_DIR
    p.mkdir(parents=True, exist_ok=True)
    return p


def extract_host(url_or_host: str) -> str:
    """Extract and normalize hostname from URL or host string."""
    if "://" in url_or_host:
        parsed = urllib.parse.urlparse(url_or_host)
        host = parsed.hostname or url_or_host
    else:
        # Might be just host or host:port
        host = url_or_host.split(":")[0]
    host = host.lower().strip()
    # Sanitize hostname for filesystem safety
    safe_host = re.sub(r"[^a-z0-9.-]", "_", host)
    return safe_host


def is_rate_limit_error(error_obj: Any) -> bool:
    """Check if an error object/exception/JSON-RPC error payload represents a rate limit."""
    if isinstance(error_obj, int) and error_obj == 429:
        return True
    if hasattr(error_obj, "code") and getattr(error_obj, "code") == 429:
        return True
    if isinstance(error_obj, dict):
        code = error_obj.get("code")
        if code in (-32011, 429):
            return True
        msg = str(error_obj.get("message", "")).lower()
        if any(term in msg for term in ("rate limit", "request limit reached", "too many requests", "throttl")):
            return True
        return False
    msg = str(error_obj).lower()
    if any(term in msg for term in ("429", "rate limit", "request limit reached", "too many requests", "throttl", "-32011")):
        return True
    return False


def is_525_error(error_obj: Any) -> bool:
    """Check if error represents HTTP 525 SSL Handshake Failed."""
    if isinstance(error_obj, int) and error_obj == 525:
        return True
    if hasattr(error_obj, "code") and getattr(error_obj, "code") == 525:
        return True
    msg = str(error_obj).lower()
    return "525" in msg or "handshake" in msg


def get_persisted_hourly_requests(guard_dir: Optional[Path] = None, cutoff_epoch: Optional[float] = None) -> list[float]:
    """Retrieve timestamps of requests in the rolling hour across restarts.
    Raises GateTrip if state file is present but corrupted.
    """
    d = guard_dir or get_guard_dir()
    state_file = d / "hourly_requests.json"
    lock_file = d / "hourly_requests.lock"
    cutoff = cutoff_epoch if cutoff_epoch is not None else time.time() - 3600.0
    if not state_file.exists():
        return []
    try:
        with open(lock_file, "a") as lf:
            fcntl.flock(lf.fileno(), fcntl.LOCK_SH)
            try:
                content = state_file.read_text(encoding="utf-8").strip()
                if not content:
                    raise GateTrip("hourly requests state file is empty / truncated")
                data = json.loads(content)
                if not isinstance(data, dict) or "timestamps" not in data or not isinstance(data["timestamps"], list):
                    raise GateTrip("hourly requests state file schema invalid")
                return [float(ts) for ts in data["timestamps"] if float(ts) > cutoff]
            finally:
                fcntl.flock(lf.fileno(), fcntl.LOCK_UN)
    except GateTrip:
        raise
    except Exception as exc:
        raise GateTrip(f"hourly requests state corrupted: {exc}") from exc


def reserve_hourly_request(
    ts: float,
    guard_dir: Optional[Path] = None,
    max_cap: Optional[int] = None,
) -> int:
    """Atomically check cap, reserve, and persist an RPC request timestamp in rolling hour.

    Strict failclosed: corrupt state / JSON / IO error / lock failure raises GateTrip.
    Cap is strictly bounded by HARD_HOURLY_CAP (2400).
    """
    d = guard_dir or get_guard_dir()
    d.mkdir(parents=True, exist_ok=True)
    state_file = d / "hourly_requests.json"
    lock_file = d / "hourly_requests.lock"
    env_cap_raw = os.environ.get("C112_GATE_HOURLY_CAP")
    env_cap = HARD_HOURLY_CAP
    if env_cap_raw is not None:
        try:
            env_cap = min(int(env_cap_raw), HARD_HOURLY_CAP)
        except (ValueError, TypeError):
            env_cap = HARD_HOURLY_CAP
    requested_cap = max_cap if max_cap is not None else env_cap
    effective_cap = min(requested_cap, env_cap, HARD_HOURLY_CAP)
    cutoff = ts - 3600.0

    try:
        lock_fd = open(lock_file, "a")
    except Exception as exc:
        raise GateTrip(f"failed to open hourly requests lock file: {exc}") from exc

    try:
        fcntl.flock(lock_fd.fileno(), fcntl.LOCK_EX)
    except Exception as exc:
        lock_fd.close()
        raise GateTrip(f"failed to acquire hourly requests lock: {exc}") from exc

    try:
        timestamps: list[float] = []
        if state_file.exists():
            try:
                raw_text = state_file.read_text(encoding="utf-8").strip()
                if not raw_text:
                    raise GateTrip("hourly requests state file is empty / truncated")
                data = json.loads(raw_text)
                if not isinstance(data, dict) or "timestamps" not in data or not isinstance(data["timestamps"], list):
                    raise GateTrip("hourly requests state file schema invalid: missing timestamps")
                timestamps = [float(t) for t in data["timestamps"] if float(t) > cutoff]
            except GateTrip:
                raise
            except Exception as exc:
                raise GateTrip(f"hourly requests state corrupted: {exc}") from exc

        if len(timestamps) >= effective_cap:
            raise GateTrip(f"hourly request cap {effective_cap} reached; no further requests this hour")

        timestamps.append(ts)
        tmp_file = d / f"hourly_requests.json.tmp.{os.getpid()}"
        try:
            with open(tmp_file, "w", encoding="utf-8") as f:
                f.write(json.dumps({"timestamps": timestamps, "updated_at": ts}) + "\n")
                f.flush()
                os.fsync(f.fileno())
            tmp_file.replace(state_file)
            try:
                dfd = os.open(str(d), os.O_RDONLY)
                try:
                    os.fsync(dfd)
                finally:
                    os.close(dfd)
            except Exception:
                pass
        except Exception as exc:
            raise GateTrip(f"failed to persist hourly requests state: {exc}") from exc

        return len(timestamps)
    finally:
        try:
            fcntl.flock(lock_fd.fileno(), fcntl.LOCK_UN)
        except Exception:
            pass
        lock_fd.close()


def record_hourly_request(ts: float, guard_dir: Optional[Path] = None) -> int:
    """Record an RPC request timestamp in persisted hourly state (alias to reserve_hourly_request)."""
    return reserve_hourly_request(ts, guard_dir=guard_dir)


def is_banned(
    host_or_url: str,
    guard_dir: Optional[Path] = None,
    now_epoch: Optional[float] = None,
) -> bool:
    """Check if host is currently banned without raising an exception."""
    host = extract_host(host_or_url)
    d = guard_dir or get_guard_dir()
    ban_file = d / f"{host}.ban"
    if not ban_file.exists():
        return False
    try:
        content = ban_file.read_text(encoding="utf-8").strip()
        if not content:
            return False
        data = json.loads(content)
        until_epoch = float(data.get("until_epoch", 0))
        now = now_epoch if now_epoch is not None else time.time()
        return now < until_epoch
    except Exception:
        return False



def check_banned(host: str, guard_dir: Optional[Path] = None, now_epoch: Optional[float] = None) -> None:
    """Check if host is currently banned. Raises HostBanned if banned and not expired."""
    d = guard_dir or get_guard_dir()
    ban_file = d / f"{host}.ban"
    if not ban_file.exists():
        return
    try:
        content = ban_file.read_text(encoding="utf-8")
        data = json.loads(content)
        until_epoch = float(data.get("until_epoch", 0))
        reason = str(data.get("reason", "unknown"))
        now = now_epoch if now_epoch is not None else time.time()
        if now < until_epoch:
            raise HostBanned(host, until_epoch, reason)
    except (json.JSONDecodeError, OSError):
        pass


def record_ban(
    host: str,
    duration_s: float = 600.0,
    reason: str = "HTTP 429 / rate limit reached",
    guard_dir: Optional[Path] = None,
    until_epoch: Optional[float] = None,
) -> None:
    """Record a ban for the given host and append an event to events.jsonl."""
    d = guard_dir or get_guard_dir()
    now = time.time()
    now_utc = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    if until_epoch is None:
        target_until = now + duration_s
    else:
        target_until = until_epoch

    ban_data = {
        "until_epoch": target_until,
        "reason": reason,
        "utc": now_utc,
    }
    ban_file = d / f"{host}.ban"
    tmp_ban = d / f"{host}.ban.tmp.{os.getpid()}"
    try:
        tmp_ban.write_text(json.dumps(ban_data) + "\n", encoding="utf-8")
        tmp_ban.replace(ban_file)
    except Exception:
        ban_file.write_text(json.dumps(ban_data) + "\n", encoding="utf-8")

    event_data = {
        "host": host,
        "event": "ban",
        "until_epoch": target_until,
        "reason": reason,
        "utc": now_utc,
    }
    events_file = d / "events.jsonl"
    events_lock = d / "events.lock"
    try:
        with open(events_lock, "a") as lf:
            fcntl.flock(lf.fileno(), fcntl.LOCK_EX)
            try:
                with open(events_file, "a", encoding="utf-8") as ef:
                    ef.write(json.dumps(event_data) + "\n")
            finally:
                fcntl.flock(lf.fileno(), fcntl.LOCK_UN)
    except Exception:
        pass


def report_rate_limit(
    url_or_host: str,
    reason: str = "HTTP 429 / rate limit reached",
    guard_dir: Optional[Path] = None,
    duration_s: float = 600.0,
) -> None:
    """Explicitly report a rate limit (HTTP 429 or JSON-RPC -32011) for url_or_host."""
    host = extract_host(url_or_host)
    record_ban(host=host, duration_s=duration_s, reason=reason, guard_dir=guard_dir)


@contextlib.contextmanager
def acquire(
    url_or_host: str,
    min_interval: float = 1.0,
    guard_dir: Optional[Path] = None,
    clock: Any = time.time,
    sleep: Any = time.sleep,
) -> Iterator[str]:
    """Context manager acquiring the host-level cross-process lock and enforcing rate limiting.

    Usage:
        with host_rpc_guard.acquire(url):
            resp = ...
    """
    host = extract_host(url_or_host)
    d = guard_dir or get_guard_dir()

    # 1. Check ban before locking
    check_banned(host, guard_dir=d, now_epoch=clock())

    lock_file_path = d / f"{host}.lock"
    last_file_path = d / f"{host}.last"

    # 2. Acquire cross-process lock
    with open(lock_file_path, "a") as lock_file:
        fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
        try:
            # Check ban again once locked in case another process banned it
            check_banned(host, guard_dir=d, now_epoch=clock())

            # 3. Check and enforce min_interval
            last_ts = 0.0
            if last_file_path.exists():
                try:
                    content = last_file_path.read_text(encoding="utf-8").strip()
                    if content:
                        last_ts = float(content)
                except Exception:
                    last_ts = 0.0

            now = clock()
            elapsed = now - last_ts
            if 0 <= elapsed < min_interval:
                wait_time = min_interval - elapsed
                sleep(wait_time)
                now = clock()

            # Record this request time in <host>.last
            try:
                last_file_path.write_text(f"{clock():.6f}\n", encoding="utf-8")
            except Exception:
                pass

            yield host
        finally:
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)
