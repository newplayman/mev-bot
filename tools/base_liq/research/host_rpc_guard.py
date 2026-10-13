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
5. 严格 failclosed：任何坏状态、坏字段、坏锁、写失败均抛出 GateTrip，绝不放行（0 socket）。
"""
from __future__ import annotations

import contextlib
import errno
import fcntl
import json
import math
import os
import re
import signal
import tempfile
import threading
import time
import urllib.parse
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator, Optional

DEFAULT_CACHE_DIR = Path.home() / ".cache" / "c2-rpc-guard"
DEFAULT_NATIVE_RATE_PATH = Path(tempfile.gettempdir()) / "c112_host_rate_limiter.json"
PERMANENT_BAN_EPOCH = 4102444800  # 2100-01-01T00:00:00Z
HARD_HOURLY_CAP = 2400

APPROVED_ALIASES = {
    "base-rpc.publicnode.com": "publicnode",
    "base.drpc.org": "drpc",
    "blue-api.morpho.org": "graphql",
}


def _validate_non_negative_float(val: Any, name: str) -> float:
    """Strictly validate that a value is a finite, non-negative float.

    Fails closed on NaN, Inf, negative, bool, or non-numeric types.
    """
    if val is None or isinstance(val, bool) or not isinstance(val, (int, float)):
        raise GateTrip(f"invalid {name}: expected non-negative number, got {type(val).__name__} ({val!r})")
    fval = float(val)
    if math.isnan(fval) or math.isinf(fval):
        raise GateTrip(f"invalid {name}: numeric value cannot be NaN or Inf ({val})")
    if fval < 0.0:
        raise GateTrip(f"invalid {name}: numeric value cannot be negative ({val})")
    return fval


def _validate_finite_float(val: Any, name: str) -> float:
    """Strictly validate that a value is a finite float (NaN/Inf forbidden).

    Fails closed on NaN, Inf, bool, or non-numeric types.
    """
    if val is None or isinstance(val, bool) or not isinstance(val, (int, float)):
        raise GateTrip(f"invalid {name}: expected number, got {type(val).__name__} ({val!r})")
    fval = float(val)
    if math.isnan(fval) or math.isinf(fval):
        raise GateTrip(f"invalid {name}: numeric value cannot be NaN or Inf ({val})")
    return fval


def canonical_rpc_alias(endpoint: str) -> str:
    """Normalize endpoint URL or hostname to canonical alias matching observer/S1.

    Throws GateTrip if endpoint is unknown.
    """
    if "://" in endpoint:
        host = urllib.parse.urlparse(endpoint).hostname or endpoint
    else:
        host = endpoint.split(":")[0]
    host = host.lower().strip()
    if host in APPROVED_ALIASES:
        return APPROVED_ALIASES[host]
    if "publicnode" in host:
        return "publicnode"
    if "drpc" in host:
        return "drpc"
    if "blue-api" in host or "morpho" in host:
        return "graphql"
    raise GateTrip(f"RPC endpoint '{endpoint}' ({host}) is not in the approved public endpoint map")


def is_canonical_rpc_endpoint(endpoint: str) -> bool:
    """Return True if endpoint can be resolved to a canonical approved public alias."""
    try:
        canonical_rpc_alias(endpoint)
        return True
    except GateTrip:
        return False


def get_native_rate_path() -> Path:
    override = os.environ.get("C112_NATIVE_RATE_STATE_PATH")
    if override:
        return Path(override)
    return DEFAULT_NATIVE_RATE_PATH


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


class GateTimeout(GateTrip):
    """Raised when queue waiting or lock acquisition deadline is exceeded (bounded wait)."""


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
        host = url_or_host.split(":")[0]
    host = host.lower().strip()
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
                valid_ts = []
                for ts in data["timestamps"]:
                    val = _validate_non_negative_float(ts, "hourly request timestamp")
                    if val > cutoff:
                        valid_ts.append(val)
                return valid_ts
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
    ts_val = _validate_non_negative_float(ts, "reservation timestamp")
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
    cutoff = ts_val - 3600.0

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
                for t in data["timestamps"]:
                    t_val = _validate_non_negative_float(t, "persisted timestamp")
                    if t_val > cutoff:
                        timestamps.append(t_val)
            except GateTrip:
                raise
            except Exception as exc:
                raise GateTrip(f"hourly requests state corrupted: {exc}") from exc

        if len(timestamps) >= effective_cap:
            raise GateTrip(f"hourly request cap {effective_cap} reached; no further requests this hour")

        timestamps.append(ts_val)
        tmp_file = d / f"hourly_requests.json.tmp.{os.getpid()}"
        try:
            with open(tmp_file, "w", encoding="utf-8") as f:
                f.write(json.dumps({"timestamps": timestamps, "updated_at": ts_val}) + "\n")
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


def check_banned(host: str, guard_dir: Optional[Path] = None, now_epoch: Optional[float] = None) -> None:
    """Check if host is currently banned. Raises HostBanned if banned and not expired.

    Strict failclosed: corrupt ban file (non-JSON, non-dict, missing fields, NaN/Inf/negative) raises GateTrip.
    """
    d = guard_dir or get_guard_dir()
    ban_file = d / f"{host}.ban"
    if not ban_file.exists():
        return
    try:
        content = ban_file.read_text(encoding="utf-8").strip()
        if not content:
            raise GateTrip(f"ban file for '{host}' is empty / truncated")
        data = json.loads(content)
        if not isinstance(data, dict):
            raise GateTrip(f"ban file for '{host}' is not a JSON object")
        if "until_epoch" not in data:
            raise GateTrip(f"ban file for '{host}' missing until_epoch")
        until_epoch = _validate_non_negative_float(data["until_epoch"], f"ban until_epoch for {host}")
        reason = str(data.get("reason", "unknown"))
        now = now_epoch if now_epoch is not None else time.time()
        if now < until_epoch:
            raise HostBanned(host, until_epoch, reason)
    except (HostBanned, GateTrip):
        raise
    except Exception as exc:
        raise GateTrip(f"corrupt ban state for host '{host}': {exc}") from exc


def is_banned(
    host_or_url: str,
    guard_dir: Optional[Path] = None,
    now_epoch: Optional[float] = None,
) -> bool:
    """Check if host is currently banned without raising HostBanned.

    Failclosed: corrupted ban file raises GateTrip or returns True.
    """
    host = extract_host(host_or_url)
    d = guard_dir or get_guard_dir()
    ban_file = d / f"{host}.ban"
    if not ban_file.exists():
        return False
    try:
        check_banned(host, guard_dir=d, now_epoch=now_epoch)
        return False
    except HostBanned:
        return True
    except GateTrip:
        return True


def record_ban(
    host: str,
    duration_s: float = 600.0,
    reason: str = "HTTP 429 / rate limit reached",
    guard_dir: Optional[Path] = None,
    until_epoch: Optional[float] = None,
) -> None:
    """Record a ban for the given host and append an event to events.jsonl.

    Failclosed: IO / serialization failures raise GateTrip.
    """
    d = guard_dir or get_guard_dir()
    d.mkdir(parents=True, exist_ok=True)
    now = time.time()
    now_utc = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    if until_epoch is None:
        target_until = now + duration_s
    else:
        target_until = until_epoch
    target_until = _validate_non_negative_float(target_until, "ban target_until")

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
    except Exception as exc:
        raise GateTrip(f"failed to write ban file for {host}: {exc}") from exc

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
    except Exception as exc:
        raise GateTrip(f"failed to append ban event for {host}: {exc}") from exc


def pause_shared_rpc_endpoint(
    alias_or_url: str,
    state_path: Optional[Path] = None,
    pause_seconds: int = 600,
) -> None:
    """Pause an endpoint alias in the native c112 host rate limiter state.

    Failclosed: corrupt state or write failures raise GateTrip.
    """
    try:
        alias = canonical_rpc_alias(alias_or_url)
    except GateTrip:
        alias = extract_host(alias_or_url)
    path = state_path or get_native_rate_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    lock_path = path.with_suffix(".lock")

    try:
        lock_fd = lock_path.open("a+", encoding="utf-8")
    except Exception as exc:
        raise GateTrip(f"failed to open native limiter lock: {exc}") from exc

    try:
        fcntl.flock(lock_fd.fileno(), fcntl.LOCK_EX)
    except Exception as exc:
        lock_fd.close()
        raise GateTrip(f"failed to acquire native limiter lock: {exc}") from exc

    try:
        state: dict[str, Any] = {}
        if path.exists():
            try:
                raw_text = path.read_text(encoding="utf-8").strip()
                if not raw_text:
                    raise GateTrip("shared host rate state is invalid: empty file")
                loaded = json.loads(raw_text)
                if not isinstance(loaded, dict):
                    raise GateTrip("shared host rate state is invalid: not a dict")
                state = loaded
            except GateTrip:
                raise
            except Exception as exc:
                raise GateTrip(f"shared host rate state is invalid: {exc}") from exc

        pauses = state.setdefault("endpoint_pauses", {})
        if not isinstance(pauses, dict):
            raise GateTrip("shared host rate state is invalid: endpoint_pauses is not a dict")

        for k, v in pauses.items():
            _validate_non_negative_float(v, f"existing endpoint_pauses[{k}]")

        current_val = float(pauses.get(alias, 0.0))
        target_val = time.time() + float(pause_seconds)
        pauses[alias] = max(current_val, target_val)

        tmp = path.with_suffix(f".tmp.{os.getpid()}")
        try:
            with tmp.open("w", encoding="utf-8") as out:
                json.dump(state, out, sort_keys=True)
                out.flush()
                os.fsync(out.fileno())
            os.replace(tmp, path)
        except Exception as exc:
            raise GateTrip(f"failed to write shared host rate state: {exc}") from exc
    finally:
        try:
            fcntl.flock(lock_fd.fileno(), fcntl.LOCK_UN)
        except Exception:
            pass
        lock_fd.close()


def _acquire_flock_bounded(
    fd: int,
    deadline_monotonic: Optional[float] = None,
    sleep_fn: Any = time.sleep,
) -> bool:
    """Acquire flock bounded by deadline_monotonic.

    Guarantees:
    1. If process already has an active ITIMER_REAL (value > 0 or interval > 0) or custom SIGALRM handler,
       DO NOT touch/clobber the timer or handler; use bounded non-blocking flock polling instead.
    2. If in subthread or signals unavailable, fallback to bounded non-blocking polling.
    3. If main thread and NO prior timer/handler, use kernel-blocking flock with ITIMER_REAL to guarantee
       fair queuing against tight legacy peer loops.
    4. Never swallow external cancellation / user exceptions.
    5. Unexpected OS errors (bad fd, etc.) failclosed with GateTrip.
    """
    if deadline_monotonic is None:
        fcntl.flock(fd, fcntl.LOCK_EX)
        return True

    timeout = deadline_monotonic - time.monotonic()
    if timeout <= 0.0:
        return False

    can_use_signal = False
    is_main = (threading.current_thread() is threading.main_thread())
    if is_main and hasattr(signal, "setitimer") and hasattr(signal, "getitimer") and hasattr(signal, "SIGALRM"):
        try:
            cur_timer = signal.getitimer(signal.ITIMER_REAL)
            cur_handler = signal.getsignal(signal.SIGALRM)
            if (cur_timer[0] == 0.0 and cur_timer[1] == 0.0) and (cur_handler in (signal.SIG_DFL, None)):
                can_use_signal = True
        except Exception:
            can_use_signal = False

    if can_use_signal:
        class _FlockAlarmTimeout(Exception):
            pass

        def _alarm_handler(signum, frame):
            raise _FlockAlarmTimeout()

        old_handler = signal.signal(signal.SIGALRM, _alarm_handler)
        timeout = deadline_monotonic - time.monotonic()
        if timeout <= 0.0:
            signal.signal(signal.SIGALRM, old_handler)
            return False

        try:
            signal.setitimer(signal.ITIMER_REAL, timeout)
            try:
                fcntl.flock(fd, fcntl.LOCK_EX)
                return True
            except _FlockAlarmTimeout:
                return False
            except (BlockingIOError, InterruptedError, OSError) as exc:
                err = getattr(exc, "errno", None)
                if isinstance(exc, InterruptedError) or err == errno.EINTR:
                    return False
                raise GateTrip(f"unexpected flock error: {exc}") from exc
        finally:
            signal.setitimer(signal.ITIMER_REAL, 0.0)
            signal.signal(signal.SIGALRM, old_handler)

    # Fallback bounded non-blocking loop (when prior timer exists, subthread, or signals unavailable)
    while True:
        if time.monotonic() >= deadline_monotonic:
            return False
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except (BlockingIOError, OSError) as exc:
            err = getattr(exc, "errno", None)
            if isinstance(exc, BlockingIOError) or err in (errno.EAGAIN, errno.EWOULDBLOCK, errno.EINTR):
                rem = deadline_monotonic - time.monotonic()
                if rem <= 0.0:
                    return False
                sleep_fn(min(0.001, max(0.0, rem)))
            else:
                raise GateTrip(f"unexpected flock error: {exc}") from exc


def dispatch_shared_rpc(
    alias_or_url: str,
    state_path: Optional[Path] = None,
    min_interval_s: Optional[float] = None,
    min_endpoint_interval: float = 1.05,
    min_host_interval: float = 1.0,
    sleep: Any = time.sleep,
    clock: Any = time.time,
    timeout_s: Optional[float] = 5.0,
    deadline_monotonic: Optional[float] = None,
) -> None:
    """Acquire dispatch turn in native c112 host rate limiter state with bounded queue waiting.

    Enforces observer-compatible rates:
    - min_endpoint_interval: default 1.05s (<= 1.0 rps)
    - min_host_interval: default 1.0s (<= 1.0 rps aggregate host limit)

    Wait and fairness guarantees:
    - Hold native flock for short interval sleeps (<= min_endpoint_interval, default 1.05s) to prevent
      starvation by continuous peer polling.
    - If endpoint is paused (600s), reject immediately (0 socket) without sleeping or blocking other endpoints.
    - Queue waiting and lock acquisition are bounded by deadline_monotonic / timeout_s.
      Exceeding deadline raises GateTimeout (0 socket, classifyable UNKNOWN/exhausted).

    Failclosed:
    - Any corruption, NaN/Inf/negative, malformed JSON, or unwriteable lock raises GateTrip.
    - Paused endpoint raises HostBanned immediately (0 socket).
    """
    try:
        alias = canonical_rpc_alias(alias_or_url)
    except GateTrip:
        alias = extract_host(alias_or_url)
    path = state_path or get_native_rate_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    lock_path = path.with_suffix(".lock")

    if timeout_s is not None:
        _validate_non_negative_float(timeout_s, "timeout_s")
    if deadline_monotonic is not None:
        _validate_finite_float(deadline_monotonic, "deadline_monotonic")

    ep_interval = float(min_interval_s) if min_interval_s is not None else min_endpoint_interval
    host_interval = float(min_host_interval)
    max_hold_sleep = ep_interval

    effective_deadline_mono: Optional[float] = None
    if deadline_monotonic is not None:
        effective_deadline_mono = float(deadline_monotonic)
        if timeout_s is not None:
            effective_deadline_mono = min(effective_deadline_mono, time.monotonic() + float(timeout_s))
    elif timeout_s is not None:
        effective_deadline_mono = time.monotonic() + float(timeout_s)

    while True:
        if effective_deadline_mono is not None and time.monotonic() >= effective_deadline_mono:
            raise GateTimeout(f"timeout waiting for native dispatch turn on {alias} (exceeded deadline)")

        try:
            lock_fd = lock_path.open("a+", encoding="utf-8")
        except Exception as exc:
            raise GateTrip(f"failed to open native limiter lock: {exc}") from exc

        try:
            acquired = _acquire_flock_bounded(lock_fd.fileno(), deadline_monotonic=effective_deadline_mono, sleep_fn=sleep)
            if not acquired:
                raise GateTimeout(f"timeout acquiring native lock for {alias} (exceeded deadline)")
            if effective_deadline_mono is not None and time.monotonic() >= effective_deadline_mono:
                raise GateTimeout(f"deadline exceeded after acquiring native lock for {alias}")
        except Exception:
            lock_fd.close()
            raise

        delay = 0.0
        try:
            state: dict[str, Any] = {}
            if path.exists():
                try:
                    raw_text = path.read_text(encoding="utf-8").strip()
                    if not raw_text:
                        raise GateTrip("shared host rate state is invalid: empty file")
                    loaded = json.loads(raw_text)
                    if not isinstance(loaded, dict):
                        raise GateTrip("shared host rate state is invalid: not a dict")
                    state = loaded
                except GateTrip:
                    raise
                except Exception as exc:
                    raise GateTrip(f"shared host rate state is invalid: {exc}") from exc

            for key in ("endpoint_pauses", "last_endpoint_dispatch"):
                if key in state and not isinstance(state[key], dict):
                    raise GateTrip(f"shared host rate state is invalid: {key} is not a dict")

            # Validate numeric values inside state
            if "endpoint_pauses" in state:
                for k, v in state["endpoint_pauses"].items():
                    _validate_non_negative_float(v, f"endpoint_pauses[{k}]")

            if "last_endpoint_dispatch" in state:
                for k, v in state["last_endpoint_dispatch"].items():
                    _validate_non_negative_float(v, f"last_endpoint_dispatch[{k}]")

            if "last_host_dispatch" in state:
                _validate_non_negative_float(state["last_host_dispatch"], "last_host_dispatch")

            now = clock()
            paused = float(state.get("endpoint_pauses", {}).get(alias, 0.0)) - now
            if paused > 0:
                raise HostBanned(alias, now + paused, f"shared host gate endpoint paused for {paused:.1f}s")

            last_host = float(state.get("last_host_dispatch", 0.0))
            last_endpoint = float(state.get("last_endpoint_dispatch", {}).get(alias, 0.0))

            delay_host = max(0.0, host_interval - (now - last_host))
            delay_ep = max(0.0, ep_interval - (now - last_endpoint))
            delay = max(delay_host, delay_ep)

            # Hold lock and sleep if delay is a reasonable short interval (<= max_hold_sleep)
            if 0 < delay <= max_hold_sleep:
                if effective_deadline_mono is not None:
                    rem_mono = effective_deadline_mono - time.monotonic()
                    if delay > rem_mono:
                        raise GateTimeout(f"required delay {delay:.2f}s exceeds remaining deadline {rem_mono:.2f}s for {alias}")
                sleep(delay)
                if effective_deadline_mono is not None and time.monotonic() >= effective_deadline_mono:
                    raise GateTimeout(f"deadline exceeded after hold-lock sleep for {alias}")
                delay = 0.0

            if delay <= 0:
                if effective_deadline_mono is not None and time.monotonic() >= effective_deadline_mono:
                    raise GateTimeout(f"deadline exceeded before committing native turn for {alias}")
                now_commit = clock()
                state.setdefault("last_endpoint_dispatch", {})[alias] = now_commit
                state["last_host_dispatch"] = now_commit
                tmp = path.with_suffix(f".tmp.{os.getpid()}")
                try:
                    with tmp.open("w", encoding="utf-8") as out:
                        json.dump(state, out, sort_keys=True)
                        out.flush()
                        os.fsync(out.fileno())
                    os.replace(tmp, path)
                except Exception as exc:
                    raise GateTrip(f"failed to update shared rate state: {exc}") from exc
                return
        finally:
            try:
                fcntl.flock(lock_fd.fileno(), fcntl.LOCK_UN)
            except Exception:
                pass
            lock_fd.close()

        if delay > 0:
            if effective_deadline_mono is not None:
                rem_mono = effective_deadline_mono - time.monotonic()
                if delay > rem_mono:
                    raise GateTimeout(f"required delay {delay:.2f}s exceeds remaining deadline {rem_mono:.2f}s for {alias}")
            sleep(delay)
            if effective_deadline_mono is not None and time.monotonic() >= effective_deadline_mono:
                raise GateTimeout(f"deadline exceeded after outside sleep for {alias}")


def report_rate_limit(
    url_or_host: str,
    reason: str = "HTTP 429 / rate limit reached",
    guard_dir: Optional[Path] = None,
    duration_s: float = 600.0,
    native_state_path: Optional[Path] = None,
) -> None:
    """Explicitly report a rate limit (HTTP 429 or JSON-RPC -32011) across both host guard and native limiter.

    Failclosed: any failure in writing state raises GateTrip.
    """
    host = extract_host(url_or_host)
    record_ban(host=host, duration_s=duration_s, reason=reason, guard_dir=guard_dir)
    should_pause_native = (
        native_state_path is not None
        or os.environ.get("C112_NATIVE_RATE_STATE_PATH") is not None
        or is_canonical_rpc_endpoint(url_or_host)
    )
    if should_pause_native:
        pause_shared_rpc_endpoint(url_or_host, state_path=native_state_path, pause_seconds=int(duration_s))


@contextlib.contextmanager
def acquire(
    url_or_host: str,
    min_interval: float = 1.0,
    guard_dir: Optional[Path] = None,
    clock: Any = time.time,
    sleep: Any = time.sleep,
    native_state_path: Optional[Path] = None,
    timeout_s: Optional[float] = 5.0,
    deadline_monotonic: Optional[float] = None,
) -> Iterator[str]:
    """Context manager acquiring the host-level cross-process lock and enforcing rate limiting.

    Deterministic lock order:
    1. Acquire C2 host lock (<host>.lock) first with bounded deadline (timeout_s / deadline_monotonic).
       Any S0 process waiting for C2 lock is serialized here BEFORE touching native state timestamp.
    2. Check ban status (<host>.ban) under C2 lock.
    3. If endpoint is canonical or native_state_path provided, acquire native shared dispatch turn
       within the remaining deadline. Otherwise enforce host-level spacing via <host>.last.
    4. Record exact pre-socket timestamp in <host>.last (failclosed on write failure).
    5. Yield host for socket transmission.
    6. Release C2 host lock in finally block.
    """
    host = extract_host(url_or_host)
    d = guard_dir or get_guard_dir()
    d.mkdir(parents=True, exist_ok=True)
    lock_file_path = d / f"{host}.lock"
    last_file_path = d / f"{host}.last"

    if timeout_s is not None:
        _validate_non_negative_float(timeout_s, "timeout_s")
    if deadline_monotonic is not None:
        _validate_finite_float(deadline_monotonic, "deadline_monotonic")

    deadline_mono: Optional[float] = None
    if deadline_monotonic is not None:
        deadline_mono = float(deadline_monotonic)
        if timeout_s is not None:
            deadline_mono = min(deadline_mono, time.monotonic() + float(timeout_s))
    elif timeout_s is not None:
        deadline_mono = time.monotonic() + float(timeout_s)

    if deadline_mono is not None and time.monotonic() >= deadline_mono:
        raise GateTimeout(f"timeout before acquiring host lock for {host} (exceeded deadline)")

    # Step 1: Acquire C2 host-level lock first with bounded timeout
    try:
        lock_fd = open(lock_file_path, "a")
    except Exception as exc:
        raise GateTrip(f"failed to open host lock file: {exc}") from exc

    try:
        acquired = _acquire_flock_bounded(lock_fd.fileno(), deadline_monotonic=deadline_mono, sleep_fn=sleep)
        if not acquired:
            raise GateTimeout(f"timeout acquiring host lock for {host} (exceeded deadline)")
        if deadline_mono is not None and time.monotonic() >= deadline_mono:
            raise GateTimeout(f"deadline exceeded after acquiring host lock for {host}")
    except Exception:
        lock_fd.close()
        raise

    try:
        # Step 2: Verify ban status under lock
        check_banned(host, guard_dir=d, now_epoch=clock())
        if deadline_mono is not None and time.monotonic() >= deadline_mono:
            raise GateTimeout(f"deadline exceeded after checking ban status for {host}")

        # Step 3: Enter native shared rate state dispatch if canonical endpoint or native_state_path provided
        should_use_native = (
            native_state_path is not None
            or os.environ.get("C112_NATIVE_RATE_STATE_PATH") is not None
            or is_canonical_rpc_endpoint(url_or_host)
        )
        if should_use_native:
            dispatch_shared_rpc(
                alias_or_url=url_or_host,
                state_path=native_state_path,
                min_interval_s=min_interval,
                sleep=sleep,
                clock=clock,
                timeout_s=None,
                deadline_monotonic=deadline_mono,
            )
        else:
            last_ts = 0.0
            if last_file_path.exists():
                try:
                    content = last_file_path.read_text(encoding="utf-8").strip()
                    if content:
                        last_ts = _validate_non_negative_float(float(content), f"{host}.last")
                except GateTrip:
                    raise
                except Exception as exc:
                    raise GateTrip(f"corrupt last timestamp for host '{host}': {exc}") from exc

            now = clock()
            elapsed = now - last_ts
            if 0 <= elapsed < min_interval:
                wait_time = min_interval - elapsed
                if deadline_mono is not None:
                    rem_mono = deadline_mono - time.monotonic()
                    if wait_time > rem_mono:
                        raise GateTimeout(f"required wait {wait_time:.2f}s exceeds remaining deadline {rem_mono:.2f}s for {host}")
                sleep(wait_time)
                if deadline_mono is not None and time.monotonic() >= deadline_mono:
                    raise GateTimeout(f"deadline exceeded after host wait for {host}")

        # Step 4: Record physical pre-socket timestamp in <host>.last (failclosed on failure)
        if deadline_mono is not None and time.monotonic() >= deadline_mono:
            raise GateTimeout(f"deadline exceeded before recording host last timestamp for {host}")
        now_commit = clock()
        try:
            last_file_path.write_text(f"{now_commit:.6f}\n", encoding="utf-8")
        except Exception as exc:
            raise GateTrip(f"failed to record host last timestamp: {exc}") from exc

        # Step 5: Socket transmission
        if deadline_mono is not None and time.monotonic() >= deadline_mono:
            raise GateTimeout(f"deadline exceeded before yielding host for {host}")
        yield host
    finally:
        try:
            fcntl.flock(lock_fd.fileno(), fcntl.LOCK_UN)
        except Exception:
            pass
        lock_fd.close()
