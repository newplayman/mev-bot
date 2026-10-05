#!/usr/bin/env python3
"""tools/live/latency_trace.py -- Per-order timing and latency instrumentation.

Installed ONLY when --latency-trace on is specified.
When off (default):
  * No wrappers are installed.
  * No background writer thread is started.
  * No files are written.
  * Execution is byte-for-byte identical to baseline.
"""
from __future__ import annotations

import functools
import inspect
import json
import os
import queue
import re
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

_tls = threading.local()
_ORIG_FSYNC = os.fsync
_ORIG_SIGN: Optional[Callable[..., Any]] = None
_ACTIVE_TRACES: List["LatencyTrace"] = []
_FSYNC_HOOKED: bool = False
_ACTIVE_TRACE: Optional["LatencyTrace"] = None
_GLOBAL_LOCK = threading.RLock()
_CAPTURED_SIGN: Optional[Callable[..., Any]] = None


def _scrub_string(s: Optional[str]) -> Optional[str]:
    if not s or not isinstance(s, str):
        return s
    # Scrub common sensitive patterns (private keys, urls, credentials)
    s = re.sub(r"0x[a-fA-F0-9]{64}", "0x[SCRUBBED_KEY]", s)
    s = re.sub(r"https?://[^\s\"']+", "[SCRUBBED_URL]", s)
    return s


def _get_active_conn_info(session: Any) -> Tuple[int, Set[int]]:
    if session is None:
        return 0, set()
    total_conns = 0
    active_socks: Set[int] = set()
    adapters = getattr(session, "adapters", None)
    if isinstance(adapters, dict):
        for adapter in adapters.values():
            pm = getattr(adapter, "poolmanager", None)
            if pm is not None:
                pools = getattr(pm, "pools", None)
                if pools is not None:
                    container = getattr(pools, "_container", None)
                    lock = getattr(pools, "lock", None)
                    if lock is not None and container is not None:
                        with lock:
                            pool_list = list(container.values())
                    elif isinstance(pools, dict):
                        pool_list = list(pools.values())
                    else:
                        pool_list = []
                    for pool in pool_list:
                        total_conns += getattr(pool, "num_connections", 0)
                        q = getattr(getattr(pool, "pool", None), "queue", None)
                        if q:
                            for c in list(q):
                                if c is not None and getattr(c, "sock", None) is not None:
                                    try:
                                        if getattr(c, "is_connected", False):
                                            active_socks.add(id(c.sock))
                                    except Exception:
                                        pass
    return total_conns, active_socks


def _hook_global(trace: "LatencyTrace") -> None:
    global _ORIG_SIGN, _ORIG_FSYNC, _FSYNC_HOOKED, _ACTIVE_TRACE, _CAPTURED_SIGN
    with _GLOBAL_LOCK:
        if not _ACTIVE_TRACES:
            _ORIG_FSYNC = os.fsync
            os.fsync = _tracing_fsync
            from tools.live.executor_signer import ExecutorSigner
            orig_sign = ExecutorSigner.sign_execute_arb
            _ORIG_SIGN = orig_sign
            _CAPTURED_SIGN = orig_sign

            def tracing_sign_wrapper(self: Any, *a: Any, **kw: Any) -> Any:
                return _tracing_sign(self, *a, _orig_fallback=orig_sign, **kw)

            wrapped_sign = functools.wraps(orig_sign)(tracing_sign_wrapper)
            ExecutorSigner.sign_execute_arb = wrapped_sign
        if trace not in _ACTIVE_TRACES:
            _ACTIVE_TRACES.append(trace)
        _FSYNC_HOOKED = True
        _ACTIVE_TRACE = trace


def _unhook_global(trace: "LatencyTrace") -> None:
    global _ORIG_SIGN, _FSYNC_HOOKED, _ACTIVE_TRACE
    with _GLOBAL_LOCK:
        if trace in _ACTIVE_TRACES:
            _ACTIVE_TRACES.remove(trace)
        if not _ACTIVE_TRACES:
            if os.fsync is _tracing_fsync:
                os.fsync = _ORIG_FSYNC
            if _ORIG_SIGN is not None:
                try:
                    from tools.live.executor_signer import ExecutorSigner
                    ExecutorSigner.sign_execute_arb = _ORIG_SIGN
                except Exception:
                    pass
                _ORIG_SIGN = None
            _FSYNC_HOOKED = False
            _ACTIVE_TRACE = None
        else:
            _ACTIVE_TRACE = _ACTIVE_TRACES[-1]


def _unhook_fsync() -> None:
    """Convenience helper for tests and fixtures to clean up global patches."""
    global _ORIG_SIGN, _FSYNC_HOOKED, _ACTIVE_TRACE, _CAPTURED_SIGN
    with _GLOBAL_LOCK:
        _ACTIVE_TRACES.clear()
        if os.fsync is _tracing_fsync:
            os.fsync = _ORIG_FSYNC
        if _ORIG_SIGN is not None:
            try:
                from tools.live.executor_signer import ExecutorSigner
                ExecutorSigner.sign_execute_arb = _ORIG_SIGN
            except Exception:
                pass
            _ORIG_SIGN = None
        _FSYNC_HOOKED = False
        _ACTIVE_TRACE = None
        _CAPTURED_SIGN = None


def _tracing_fsync(fd: int) -> None:
    current_oid = getattr(_tls, "current_order_id", None)
    trace = _ACTIVE_TRACE
    if current_oid is not None and trace is not None:
        t0 = time.monotonic_ns()
        try:
            _ORIG_FSYNC(fd)
        finally:
            t1 = time.monotonic_ns()
            try:
                trace.mark_fsync(current_oid, (t1 - t0) / 1e6, fd)
            except Exception:
                try:
                    trace.write_errors += 1
                except Exception:
                    pass
    else:
        _ORIG_FSYNC(fd)


def _tracing_sign(self: Any, *a: Any, _orig_fallback: Optional[Callable[..., Any]] = None, **kw: Any) -> Any:
    current_oid = getattr(_tls, "current_order_id", None)
    trace = _ACTIVE_TRACE
    t0 = time.monotonic_ns()
    if trace is not None:
        try:
            t0 = trace.mark_signing_start(current_oid)
        except Exception:
            try:
                trace.write_errors += 1
            except Exception:
                pass
    try:
        if _ORIG_SIGN is not None:
            return _ORIG_SIGN(self, *a, **kw)
        fallback = _orig_fallback or _CAPTURED_SIGN
        if fallback is not None:
            return fallback(self, *a, **kw)
        return None
    finally:
        if trace is not None:
            try:
                trace.mark_signing_end(t0, current_oid)
            except Exception:
                try:
                    trace.write_errors += 1
                except Exception:
                    pass


class TracingSendTransport:
    """Transparent proxy for the submitter's send transport."""

    def __init__(self, inner: Any, trace: "LatencyTrace") -> None:
        self._inner = inner
        self._trace = trace
        self._calls = 0

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)

    def post(self, payload: Any) -> Any:
        current_oid = getattr(_tls, "current_order_id", None)
        is_new_conn = False

        session = getattr(self._inner, "_session", None)
        url = getattr(self._inner, "url", "")
        if session is not None and hasattr(session, "get_adapter"):
            try:
                _ = session.get_adapter(url)
            except Exception:
                pass
        conns_before, socks_before = 0, set()
        conn_info_ok = True
        try:
            conns_before, socks_before = _get_active_conn_info(session)
        except Exception:
            conn_info_ok = False
            try:
                self._trace.write_errors += 1
            except Exception:
                pass
        self._calls += 1

        send_start_mono = time.monotonic_ns()
        send_start_utc = time.time()
        try:
            send_start_mono, send_start_utc = self._trace.mark_send_start(current_oid)
        except Exception:
            try:
                self._trace.write_errors += 1
            except Exception:
                pass

        res = None
        exc = None
        try:
            res = self._inner.post(payload)
            return res
        except Exception as e:
            exc = e
            raise
        finally:
            session_after = getattr(self._inner, "_session", None)
            conns_after, socks_after = 0, set()
            try:
                conns_after, socks_after = _get_active_conn_info(session_after)
            except Exception:
                conn_info_ok = False
                try:
                    self._trace.write_errors += 1
                except Exception:
                    pass
            if not conn_info_ok:
                is_new_conn = None
            elif hasattr(self._inner, "_session"):
                if session is None or len(socks_before) == 0:
                    is_new_conn = True
                elif conns_after > conns_before:
                    is_new_conn = True
                elif socks_after and not (socks_after & socks_before):
                    is_new_conn = True
                else:
                    is_new_conn = False
            else:
                is_new_conn = (self._calls == 1)

            try:
                self._trace.mark_send_return(current_oid, send_start_mono, send_start_utc, res, exc, is_new_conn)
            except Exception:
                try:
                    self._trace.write_errors += 1
                except Exception:
                    pass


class LatencyTrace:
    def __init__(self, out_dir: Path, *, feed_head_fn: Optional[Callable[[], Optional[int]]] = None,
                 feed_head_arrival_fn: Optional[Callable[[int], Optional[float]]] = None,
                 scrub_fn: Optional[Callable[[str], str]] = None) -> None:
        self.out_dir = Path(out_dir)
        self.trace_file = self.out_dir / "latency_trace.jsonl"
        self.write_errors = 0
        self.dropped_orders = 0
        self.orders_traced = 0
        self._feed_head_fn = feed_head_fn
        self._feed_head_arrival_fn = feed_head_arrival_fn
        self._scrub_fn = scrub_fn or _scrub_string

        self._lock = threading.Lock()
        self._orders: Dict[str, Dict[str, Any]] = {}
        self._queue: queue.Queue = queue.Queue(maxsize=10000)
        self._stop_event = threading.Event()
        self._writer_thread: Optional[threading.Thread] = None
        self._file_opened = False

        self._start_writer()

    def _scrub(self, s: Optional[str]) -> Optional[str]:
        if s is None:
            return None
        try:
            return self._scrub_fn(s)
        except Exception:
            return _scrub_string(s)

    def _start_writer(self) -> None:
        if self._writer_thread is None:
            self._writer_thread = threading.Thread(target=self._writer_loop, name="latency-trace-writer", daemon=True)
            self._writer_thread.start()

    def flush(self, timeout: float = 1.0) -> None:
        t0 = time.monotonic()
        while not self._queue.empty() and (time.monotonic() - t0 < timeout):
            time.sleep(0.002)

    def close(self, timeout: float = 5.0) -> None:
        self._stop_event.set()
        try:
            self._queue.put_nowait(None)
        except queue.Full:
            pass
        t = self._writer_thread
        if t is not None and t.is_alive():
            t.join(timeout)

    def _writer_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                item = self._queue.get()
                if item is None:
                    break
                self._write_line(item)
            except Exception:
                self.write_errors += 1

        # Drain remaining items
        while not self._queue.empty():
            try:
                item = self._queue.get_nowait()
                if item is not None:
                    self._write_line(item)
            except Exception:
                self.write_errors += 1

    def _write_line(self, data: Dict[str, Any]) -> None:
        try:
            line = json.dumps(data, default=str) + "\n"
            # Ensure private file permissions (0600)
            if not self._file_opened and not self.trace_file.exists():
                flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC
                fd = os.open(str(self.trace_file), flags, 0o600)
                with open(fd, "w", encoding="utf-8") as f:
                    f.write(line)
                    f.flush()
                self._file_opened = True
            else:
                with open(self.trace_file, "a", encoding="utf-8") as f:
                    f.write(line)
                    f.flush()
                self._file_opened = True
            self.orders_traced += 1
        except Exception:
            self.write_errors += 1

    def _get_or_create(self, order_id: str) -> Dict[str, Any]:
        with self._lock:
            if order_id not in self._orders:
                self._orders[order_id] = {
                    "order_id": order_id,
                    "quote_block": None,
                    "signal_log_arrival": None,
                    "order_built": None,
                    "dequeued": None,
                    "head_reads": [],
                    "governor_reserves": [],
                    "signing": None,
                    "fsync": {"count": 0, "pre_send_count": 0, "post_send_count": 0, "pre_send_ms": 0.0, "post_send_ms": 0.0, "total_ms": 0.0, "calls": []},
                    "send_raw": None,
                    "cpu_time": {},
                    "feed_head_at_send": None,
                    "feed_head_arrival_at_send": None,
                    "gas_price_age_s": None,
                }
            return self._orders[order_id]

    def mark_gas_price(self, age_s: float, order_id: Optional[str] = None) -> None:
        oid = order_id or getattr(_tls, "current_order_id", None)
        if oid is None:
            return
        rec = self._get_or_create(oid)
        with self._lock:
            rec["gas_price_age_s"] = float(age_s)

    def set_active_order(self, order_id: Optional[str]) -> None:
        _tls.current_order_id = order_id

    def _extract_quote_block(self, order_dict: Dict[str, Any]) -> Optional[int]:
        for k in ("quote_block_number_used", "detected_at_block", "signal_block_number"):
            v = order_dict.get(k)
            if isinstance(v, int) and not isinstance(v, bool) and v > 0:
                return v
        plan = order_dict.get("arb_plan") or {}
        v = plan.get("target_block")
        if isinstance(v, int) and not isinstance(v, bool) and v > 0:
            return v
        return None

    def mark_on_order(self, order_id: str, timing: Dict[str, Any], order_dict: Dict[str, Any]) -> None:
        rec = self._get_or_create(order_id)
        with self._lock:
            # quote_block
            qb = self._extract_quote_block(order_dict)
            if qb is not None:
                rec["quote_block"] = qb

            # signal_log_arrival
            t_log = timing.get("t_log_arrival_ns")
            t_log_utc = order_dict.get("signal_log_arrival_logs_utc") or order_dict.get("detected_at_utc")
            if t_log is not None:
                rec["signal_log_arrival"] = {"mono_ns": t_log, "utc": t_log_utc}
                rec["signal_log_arrival_mono_ns"] = t_log
                rec["signal_log_arrival_utc"] = t_log_utc

            # order_built
            t_built = timing.get("t_order_built")
            t_built_utc = order_dict.get("quote_completed_at_utc")
            if t_built_utc is None:
                t_built_utc = order_dict.get("quote_completed_at")
            if t_built is not None:
                rec["order_built"] = {"mono_ns": t_built, "utc": t_built_utc}
                rec["order_built_mono_ns"] = t_built
                rec["order_built_utc"] = t_built_utc

    def mark_dequeued(self, order_id: str, order_dict: Optional[Dict[str, Any]] = None) -> None:
        self.set_active_order(order_id)
        now_mono = time.monotonic_ns()
        now_utc = time.time()
        cpu_deq = time.thread_time()

        rec = self._get_or_create(order_id)
        with self._lock:
            if order_dict and rec["quote_block"] is None:
                qb = self._extract_quote_block(order_dict)
                if qb is not None:
                    rec["quote_block"] = qb
            rec["dequeued"] = {"mono_ns": now_mono, "utc": now_utc}
            rec["dequeued_mono_ns"] = now_mono
            rec["dequeued_utc"] = now_utc
            rec["cpu_time"]["thread_time_deq_s"] = cpu_deq

    def mark_head_read_start(self, order_id: Optional[str] = None) -> int:
        return time.monotonic_ns()

    def mark_head_read_end(self, start_mono: int, head_val: Any, order_id: Optional[str] = None, kind: str = "head") -> None:
        end_mono = time.monotonic_ns()
        dur_ms = round((end_mono - start_mono) / 1e6, 3)
        oid = order_id or getattr(_tls, "current_order_id", None)
        if oid is None:
            return
        rec = self._get_or_create(oid)
        with self._lock:
            rec["head_reads"].append({
                "kind": kind,
                "start_mono_ns": start_mono,
                "end_mono_ns": end_mono,
                "duration_ms": dur_ms,
                "head": head_val if isinstance(head_val, int) else None,
            })

    def mark_governor_reserve_start(self, order_id: Optional[str] = None) -> int:
        return time.monotonic_ns()

    def mark_governor_reserve_end(self, start_mono: int, order_id: Optional[str] = None) -> None:
        end_mono = time.monotonic_ns()
        dur_ms = round((end_mono - start_mono) / 1e6, 3)
        oid = order_id or getattr(_tls, "current_order_id", None)
        if oid is None:
            return
        rec = self._get_or_create(oid)
        with self._lock:
            rec["governor_reserves"].append({
                "start_mono_ns": start_mono,
                "end_mono_ns": end_mono,
                "duration_ms": dur_ms,
            })

    def mark_signing_start(self, order_id: Optional[str] = None) -> int:
        return time.monotonic_ns()

    def mark_signing_end(self, start_mono: int, order_id: Optional[str] = None) -> None:
        end_mono = time.monotonic_ns()
        dur_ms = round((end_mono - start_mono) / 1e6, 3)
        oid = order_id or getattr(_tls, "current_order_id", None)
        if oid is None:
            return
        rec = self._get_or_create(oid)
        with self._lock:
            rec["signing"] = {
                "start_mono_ns": start_mono,
                "end_mono_ns": end_mono,
                "duration_ms": dur_ms,
            }
            rec["signing_start_mono_ns"] = start_mono
            rec["signing_end_mono_ns"] = end_mono
            rec["signing_duration_ms"] = dur_ms

    def mark_fsync(self, order_id: Optional[str], elapsed_ms: float, fd: int) -> None:
        oid = order_id or getattr(_tls, "current_order_id", None)
        if oid is None:
            return
        rec = self._get_or_create(oid)
        with self._lock:
            phase = "post_send" if rec.get("send_start_mono_ns") is not None else "pre_send"
            f = rec["fsync"]
            f["count"] += 1
            if phase == "pre_send":
                f["pre_send_count"] += 1
                f["pre_send_ms"] = round(f.get("pre_send_ms", 0.0) + elapsed_ms, 3)
            else:
                f["post_send_count"] += 1
                f["post_send_ms"] = round(f.get("post_send_ms", 0.0) + elapsed_ms, 3)
            f["total_ms"] = round(f["total_ms"] + elapsed_ms, 3)
            f["calls"].append({"elapsed_ms": round(elapsed_ms, 3), "fd": fd, "phase": phase})
            rec["fsync_count"] = f["count"]
            rec["fsync_total_ms"] = f["total_ms"]
            rec["fsync_pre_send_count"] = f["pre_send_count"]
            rec["fsync_pre_send_ms"] = f.get("pre_send_ms", 0.0)

    def mark_send_start(self, order_id: Optional[str] = None) -> Tuple[int, float]:
        start_mono = time.monotonic_ns()
        start_utc = time.time()
        oid = order_id or getattr(_tls, "current_order_id", None)
        if oid is not None:
            rec = self._get_or_create(oid)
            with self._lock:
                rec["send_start_mono_ns"] = start_mono
                rec["send_start_utc"] = start_utc
                rec["cpu_time"]["thread_time_send_s"] = time.thread_time()

                # Feed head at send
                if self._feed_head_fn is not None:
                    try:
                        fh = self._feed_head_fn()
                        rec["feed_head_at_send"] = fh
                        if fh is not None and self._feed_head_arrival_fn is not None:
                            rec["feed_head_arrival_at_send"] = self._feed_head_arrival_fn(fh)
                    except Exception:
                        pass
        return start_mono, start_utc

    def mark_send_return(self, order_id: Optional[str], start_mono: int, start_utc: float,
                         res: Any, exc: Optional[Exception], is_new_conn: bool) -> None:
        return_mono = time.monotonic_ns()
        return_utc = time.time()
        dur_ms = round((return_mono - start_mono) / 1e6, 3)
        oid = order_id or getattr(_tls, "current_order_id", None)
        if oid is None:
            return

        tx_hash = None
        http_status = None
        error = None
        if res is not None:
            http_status = getattr(res, "http_status", None)
            body = getattr(res, "body", None)
            if isinstance(body, dict):
                tx_hash = body.get("result")
                err_val = body.get("error")
                if isinstance(err_val, dict):
                    msg = err_val.get("message")
                    error = self._scrub(str(msg if msg is not None else err_val))
                elif err_val is not None:
                    error = self._scrub(str(err_val))
        if exc is not None:
            error = self._scrub(f"{type(exc).__name__}: {exc}")

        rec = self._get_or_create(oid)
        with self._lock:
            rec["send_raw"] = {
                "start_mono_ns": start_mono,
                "start_utc": start_utc,
                "return_mono_ns": return_mono,
                "return_utc": return_utc,
                "duration_ms": dur_ms,
                "new_connection": is_new_conn,
                "tx_hash": tx_hash,
                "http_status": http_status,
                "error": error,
            }
            rec["send_start_mono_ns"] = start_mono
            rec["send_start_utc"] = start_utc
            rec["send_return_mono_ns"] = return_mono
            rec["send_return_utc"] = return_utc
            rec["send_duration_ms"] = dur_ms
            rec["new_connection"] = is_new_conn
            rec["tx_hash"] = tx_hash

    def mark_process_return(self, order_id: str) -> None:
        cpu_end = time.thread_time()
        with self._lock:
            rec = self._orders.pop(order_id, None)
            if rec is not None:
                rec["cpu_time"]["thread_time_end_s"] = cpu_end
                cpu_deq = rec["cpu_time"].get("thread_time_deq_s")
                if cpu_deq is not None:
                    rec["cpu_time"]["total_cpu_time_ms"] = round((cpu_end - cpu_deq) * 1000.0, 3)
                rec["thread_time_s"] = cpu_end
                if self._stop_event.is_set():
                    self.dropped_orders += 1
                    self.write_errors += 1
                else:
                    try:
                        self._queue.put_nowait(rec)
                    except queue.Full:
                        self.dropped_orders += 1
                        self.write_errors += 1
        self.set_active_order(None)


def install(target: Any) -> Optional[LatencyTrace]:
    """Installs latency trace on an Engine or LiveRunner instance.

    Returns the LatencyTrace instance if enabled, or None if off.
    """
    args = getattr(target, "args", None)
    cfg = getattr(target, "cfg", None) or getattr(getattr(target, "runner", None), "cfg", None)

    flag = None
    if args is not None:
        flag = getattr(args, "latency_trace", None)
    if flag is None and cfg is not None:
        flag = getattr(cfg, "latency_trace", None)

    if flag != "on":
        return None

    # Idempotence: if already installed on target, return it
    existing = getattr(target, "_trace", None)
    if existing is not None:
        return existing

    # Determine out_dir
    runner = getattr(target, "runner", None) or target
    out_dir = getattr(runner, "out_dir", None)
    if out_dir is None and args is not None:
        out_dir = getattr(args, "out_dir", None)
    if out_dir is None:
        out_dir = Path(".")

    # Pipeline feed functions: B3 lazy lookup, B5 no provider_head side-effects
    feed_head_fn = None
    if hasattr(target, "_feed_head"):
        feed_head_fn = target._feed_head

    def _feed_head_arrival_fn(b: int) -> Optional[float]:
        pipeline = getattr(target, "_pipeline", None)
        if pipeline is not None and hasattr(pipeline, "block_time_table"):
            btt = pipeline.block_time_table
            if hasattr(btt, "source_arrival"):
                return btt.source_arrival(b, "block_clock") or btt.source_arrival(b, "logs")
        return None

    scrub_fn = getattr(runner, "_scrub", None)
    trace = LatencyTrace(out_dir, feed_head_fn=feed_head_fn, feed_head_arrival_fn=_feed_head_arrival_fn, scrub_fn=scrub_fn)

    # 1. Global hooks for fsync and ExecutorSigner
    _hook_global(trace)

    # 2. Wrap runner._head
    orig_head = runner._head
    @functools.wraps(orig_head)
    def wrapped_head(*a: Any, **kw: Any) -> Any:
        t0 = time.monotonic_ns()
        try:
            t0 = trace.mark_head_read_start()
        except Exception:
            try:
                trace.write_errors += 1
            except Exception:
                pass
        val = None
        try:
            val = orig_head(*a, **kw)
            return val
        finally:
            try:
                trace.mark_head_read_end(t0, val, kind="head")
            except Exception:
                try:
                    trace.write_errors += 1
                except Exception:
                    pass
    runner._head = wrapped_head

    # 3. Wrap runner._await_head
    orig_await_head = runner._await_head
    @functools.wraps(orig_await_head)
    def wrapped_await_head(*a: Any, **kw: Any) -> Any:
        t0 = time.monotonic_ns()
        try:
            t0 = trace.mark_head_read_start()
        except Exception:
            try:
                trace.write_errors += 1
            except Exception:
                pass
        res = None
        try:
            res = orig_await_head(*a, **kw)
            return res
        finally:
            head_val = res[0] if isinstance(res, tuple) and len(res) > 0 else None
            try:
                trace.mark_head_read_end(t0, head_val, kind="await_head")
            except Exception:
                try:
                    trace.write_errors += 1
                except Exception:
                    pass
    runner._await_head = wrapped_await_head

    # 4. Wrap governor.reserve if present
    if hasattr(runner, "governor") and runner.governor is not None and hasattr(runner.governor, "reserve"):
        orig_reserve = runner.governor.reserve
        @functools.wraps(orig_reserve)
        def wrapped_reserve(*a: Any, **kw: Any) -> Any:
            t0 = time.monotonic_ns()
            try:
                t0 = trace.mark_governor_reserve_start()
            except Exception:
                try:
                    trace.write_errors += 1
                except Exception:
                    pass
            try:
                return orig_reserve(*a, **kw)
            finally:
                try:
                    trace.mark_governor_reserve_end(t0)
                except Exception:
                    try:
                        trace.write_errors += 1
                    except Exception:
                        pass
        runner.governor.reserve = wrapped_reserve

    # 5. Wrap send_transport
    if hasattr(runner, "submitter") and runner.submitter is not None:
        sub = getattr(runner.submitter, "_sub", runner.submitter)
        if hasattr(sub, "_send_transport") and sub._send_transport is not None:
            sub._send_transport = TracingSendTransport(sub._send_transport, trace)

    # 6. Wrap shutdown/finish
    orig_finish = runner.finish
    @functools.wraps(orig_finish)
    def wrapped_finish(*a: Any, **kw: Any) -> Any:
        try:
            return orig_finish(*a, **kw)
        finally:
            try:
                trace.close()
            except Exception:
                pass
            _unhook_global(trace)
    runner.finish = wrapped_finish

    target._trace = trace
    if runner is not target:
        runner._trace = trace

    return trace
