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
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

_tls = threading.local()
_ORIG_FSYNC = os.fsync
_FSYNC_HOOKED = False
_ACTIVE_TRACE: Optional["LatencyTrace"] = None
_GLOBAL_LOCK = threading.Lock()


def _hook_fsync(trace: "LatencyTrace") -> None:
    global _FSYNC_HOOKED, _ACTIVE_TRACE
    with _GLOBAL_LOCK:
        _ACTIVE_TRACE = trace
        if not _FSYNC_HOOKED:
            os.fsync = _tracing_fsync
            _FSYNC_HOOKED = True


def _unhook_fsync() -> None:
    global _FSYNC_HOOKED, _ACTIVE_TRACE
    with _GLOBAL_LOCK:
        if _FSYNC_HOOKED:
            os.fsync = _ORIG_FSYNC
            _FSYNC_HOOKED = False
        _ACTIVE_TRACE = None


def _tracing_fsync(fd: int) -> None:
    current_oid = getattr(_tls, "current_order_id", None)
    trace = _ACTIVE_TRACE
    if current_oid is not None and trace is not None:
        t0 = time.monotonic_ns()
        try:
            _ORIG_FSYNC(fd)
        finally:
            t1 = time.monotonic_ns()
            trace.mark_fsync(current_oid, (t1 - t0) / 1e6, fd)
    else:
        _ORIG_FSYNC(fd)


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
        if hasattr(self._inner, "_session"):
            if session is None:
                is_new_conn = True
            else:
                try:
                    url = getattr(self._inner, "url", "")
                    adapter = session.get_adapter(url)
                    pool = adapter.poolmanager.connection_from_url(url)
                    if pool.num_connections == 0:
                        is_new_conn = True
                except Exception:
                    is_new_conn = (self._calls == 0)
        else:
            is_new_conn = (self._calls == 0)
        self._calls += 1

        send_start_mono, send_start_utc = self._trace.mark_send_start(current_oid)
        res = None
        exc = None
        try:
            res = self._inner.post(payload)
            return res
        except Exception as e:
            exc = e
            raise
        finally:
            self._trace.mark_send_return(current_oid, send_start_mono, send_start_utc, res, exc, is_new_conn)


class LatencyTrace:
    def __init__(self, out_dir: Path, *, feed_head_fn: Optional[Callable[[], Optional[int]]] = None,
                 feed_head_arrival_fn: Optional[Callable[[int], Optional[float]]] = None) -> None:
        self.out_dir = Path(out_dir)
        self.trace_file = self.out_dir / "latency_trace.jsonl"
        self.write_errors = 0
        self.orders_traced = 0
        self._feed_head_fn = feed_head_fn
        self._feed_head_arrival_fn = feed_head_arrival_fn

        self._lock = threading.Lock()
        self._orders: Dict[str, Dict[str, Any]] = {}
        self._queue: queue.SimpleQueue = queue.SimpleQueue()
        self._stop_event = threading.Event()
        self._writer_thread: Optional[threading.Thread] = None
        self._file_opened = False

        self._start_writer()

    def _start_writer(self) -> None:
        if self._writer_thread is None:
            self._writer_thread = threading.Thread(target=self._writer_loop, name="latency-trace-writer", daemon=True)
            self._writer_thread.start()

    def close(self, timeout: float = 5.0) -> None:
        self._stop_event.set()
        self._queue.put(None)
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
                    "fsync": {"count": 0, "total_ms": 0.0, "calls": []},
                    "send_raw": None,
                    "cpu_time": {},
                    "feed_head_at_send": None,
                    "feed_head_arrival_at_send": None,
                }
            return self._orders[order_id]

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

    def mark_head_read_end(self, start_mono: int, head_val: Any, order_id: Optional[str] = None) -> None:
        end_mono = time.monotonic_ns()
        dur_ms = round((end_mono - start_mono) / 1e6, 3)
        oid = order_id or getattr(_tls, "current_order_id", None)
        if oid is None:
            return
        rec = self._get_or_create(oid)
        with self._lock:
            rec["head_reads"].append({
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
            f = rec["fsync"]
            f["count"] += 1
            f["total_ms"] = round(f["total_ms"] + elapsed_ms, 3)
            f["calls"].append({"elapsed_ms": round(elapsed_ms, 3), "fd": fd})
            rec["fsync_count"] = f["count"]
            rec["fsync_total_ms"] = f["total_ms"]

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
            body = getattr(res, "body", None) or {}
            tx_hash = body.get("result")
            err_dict = body.get("error")
            if err_dict:
                error = err_dict.get("message")
        if exc is not None:
            error = f"{type(exc).__name__}: {exc}"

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
                self._queue.put(rec)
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

    # Determine out_dir
    runner = getattr(target, "runner", None) or target
    out_dir = getattr(runner, "out_dir", None)
    if out_dir is None and args is not None:
        out_dir = getattr(args, "out_dir", None)
    if out_dir is None:
        out_dir = Path(".")

    # Pipeline feed functions if available
    pipeline = getattr(target, "_pipeline", None)
    feed_head_fn = None
    feed_head_arrival_fn = None
    if hasattr(target, "_feed_head"):
        feed_head_fn = target._feed_head
    elif hasattr(runner, "_provider_head"):
        feed_head_fn = runner._provider_head

    if pipeline is not None and hasattr(pipeline, "block_time_table"):
        btt = pipeline.block_time_table
        feed_head_arrival_fn = lambda b: btt.source_arrival(b, "block_clock") or btt.source_arrival(b, "feed")

    trace = LatencyTrace(out_dir, feed_head_fn=feed_head_fn, feed_head_arrival_fn=feed_head_arrival_fn)

    # 1. Hook fsync
    _hook_fsync(trace)

    # 2. Wrap runner._head
    orig_head = runner._head
    @functools.wraps(orig_head)
    def wrapped_head(*a: Any, **kw: Any) -> Any:
        t0 = trace.mark_head_read_start()
        val = None
        try:
            val = orig_head(*a, **kw)
            return val
        finally:
            trace.mark_head_read_end(t0, val)
    runner._head = wrapped_head

    # 3. Wrap runner._await_head
    orig_await_head = runner._await_head
    @functools.wraps(orig_await_head)
    def wrapped_await_head(*a: Any, **kw: Any) -> Any:
        t0 = trace.mark_head_read_start()
        res = None
        try:
            res = orig_await_head(*a, **kw)
            return res
        finally:
            head_val = res[0] if isinstance(res, tuple) and len(res) > 0 else None
            trace.mark_head_read_end(t0, head_val)
    runner._await_head = wrapped_await_head

    # 4. Wrap governor.reserve if present
    if hasattr(runner, "governor") and runner.governor is not None and hasattr(runner.governor, "reserve"):
        orig_reserve = runner.governor.reserve
        @functools.wraps(orig_reserve)
        def wrapped_reserve(*a: Any, **kw: Any) -> Any:
            t0 = trace.mark_governor_reserve_start()
            try:
                return orig_reserve(*a, **kw)
            finally:
                trace.mark_governor_reserve_end(t0)
        runner.governor.reserve = wrapped_reserve

    # 5. Wrap ExecutorSigner.sign_execute_arb on class level (instance is immutable)
    from tools.live.executor_signer import ExecutorSigner
    orig_sign = ExecutorSigner.sign_execute_arb
    @functools.wraps(orig_sign)
    def wrapped_sign(self: Any, *a: Any, **kw: Any) -> Any:
        t0 = trace.mark_signing_start()
        try:
            return orig_sign(self, *a, **kw)
        finally:
            trace.mark_signing_end(t0)
    ExecutorSigner.sign_execute_arb = wrapped_sign

    # 6. Wrap send_transport
    if hasattr(runner, "submitter") and runner.submitter is not None:
        sub = getattr(runner.submitter, "_sub", runner.submitter)
        if hasattr(sub, "_send_transport") and sub._send_transport is not None:
            sub._send_transport = TracingSendTransport(sub._send_transport, trace)

    # 7. Wrap shutdown/finish
    orig_finish = runner.finish
    @functools.wraps(orig_finish)
    def wrapped_finish(*a: Any, **kw: Any) -> Any:
        try:
            return orig_finish(*a, **kw)
        finally:
            trace.close()
            _unhook_fsync()
            ExecutorSigner.sign_execute_arb = orig_sign
    runner.finish = wrapped_finish

    target._trace = trace
    if runner is not target:
        runner._trace = trace

    return trace
