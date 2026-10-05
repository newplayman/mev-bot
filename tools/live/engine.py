#!/usr/bin/env python3
"""
tools/live/engine.py -- R20-ENGINE v0.1: the in-process executor. It REUSES LiveRunner (two review rounds of guard rails); it re-implements nothing.

    shadow session (tools/shadow/runner.run_session)  --on_order-->  1-slot mailbox  -->  executor thread  -->  LiveRunner.process_order()

* startup first: `runner.startup()` fails -> the reason is printed and the process exits (exit 3) WITHOUT starting the shadow session.
* `on_order(order, timing)` runs on the shadow's event-loop thread and does exactly three things: serialise the ShadowOrder with the
  very function the shadow writer uses (ShadowOrder.to_json_line -> the dict IS the JSONL line), stamp `_engine_timing`, drop it into a
  1-slot mailbox (a newer order overwrites an older one, counted `superseded`). No RPC, no file, no waiting.
* ONE executor thread owns the LiveRunner: it takes the order from the mailbox and calls `runner.process_order()`, which waits for the
  receipt (<= --receipt-timeout-s) itself: orders arriving meanwhile are overwritten in the mailbox -> at most ONE tx in flight.
* shutdown (`hooks.on_shutdown_begin`, called by the shadow's SIGTERM handler): stop accepting, let an order that is inside
  process_order() (receipt wait included) return on its own (<= 35 s), then `runner.finish()`. The engine never installs
  LiveSubmitter's signal handlers (the shadow runner owns signal handling) and never stops the runner before the executor is done.
* The three engine-only LiveRunner options (default OFF in live_runner, forced ON here) are: head_provider (the shadow's feed head instead
  of a head RPC; RPC fallback), balance_cache and nonce_local (the two guard-rail changes the user approved on 2026-10-02).
  --live-fast-path is forced ON (and recorded in the summary). Every other guard rail is LiveRunner's own code, unchanged.
"""
from __future__ import annotations

import argparse
import dataclasses
import json
import os
import signal
import sys
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.live import fast_read  # noqa: E402
from tools.live import live_submitter as ls  # noqa: E402
from tools.live.durability import DURABILITY_MODES, MODE_STRICT  # noqa: E402
from tools.live.live_runner import (  # noqa: E402
    BALANCE_REFRESH_MAX_PER_HOUR, EXIT_CONFIG, EXIT_FAULT, EXIT_OK, EXIT_STARTUP, ConfigError, LiveRunner, StartupCheckFailed, _pct, add_live_runner_args,
    config_from_args, order_id_for, quote_block_of, scrub_text,
)
from tools.shadow.runner import SessionHooks, build_parser as build_shadow_parser, run_session, validate_persistence_args, validate_prescreen_args  # noqa: E402
from tools.shadow.shadow_order import ShadowOrder  # noqa: E402

ENGINE_VERSION = "0.1"
SHUTDOWN_WAIT_S = 35.0  # an order inside process_order() (receipt wait <= --receipt-timeout-s, default 30) gets this long to return ...
SHUTDOWN_RECEIPT_MARGIN_S = 5.0  # ... or --receipt-timeout-s + this, if that is longer (after the receipt: balance refresh + nonce read)
SHUTDOWN_GRACE_S = 5.0  # after the runner was told to stop (the receipt wait then ends at its next poll)
IDLE_TICK_S = 0.2  # the executor wakes this often with nothing to do (kill file / --max-runtime-s / the periodic summary)
SUMMARY_EVERY_S = 5.0
SEGMENTS = ("log_arrival_to_order_built", "order_built_to_dequeued", "dequeued_to_send_raw", "log_arrival_to_send_raw")  # all in ms
MIN_N, MIN_N_P99 = 20, 100  # fewer samples than this: the distribution is flagged DEGENERATE / p99 is not reported


def dist_ms(values: List[float]) -> Dict[str, Any]:
    """p50 / p90 / p99 / max / n of a list of ms values (nearest rank); flagged, never silently thin: n=0 -> DEGENERATE (no numbers),
    n < MIN_N -> DEGENERATE, p99 only from MIN_N_P99 samples on, a negative value (clock-domain bug) -> SUSPECT_NEGATIVE."""
    n = len(values)
    if n == 0:
        return {"n": 0, "status": "DEGENERATE", "reason": "n=0", "p50": None, "p90": None, "p99": None, "max": None}
    neg = sum(1 for v in values if v < 0)
    rd = lambda v: None if v is None else round(v, 3)  # noqa: E731
    status, reason = "OK", None
    if neg:
        status, reason = "SUSPECT_NEGATIVE", f"{neg} of {n} values < 0"
    elif n < MIN_N:
        status, reason = "DEGENERATE", f"n={n} < {MIN_N}"
    return {"n": n, "status": status, "reason": reason, "negative": neg, "p50": rd(_pct(values, 50)), "p90": rd(_pct(values, 90)),
            "p99": rd(_pct(values, 99)) if n >= MIN_N_P99 else None, "max": rd(max(values))}


def _extract_order_quote_block(order: Dict[str, Any]) -> Optional[int]:
    """Quote block N from order dict: checks quote_block_of() first, then quote_block, signal_block_number, arb_plan.target_block."""
    qb = quote_block_of(order)
    if qb is not None:
        return qb
    for key in ("quote_block", "signal_block_number"):
        v = order.get(key)
        if isinstance(v, int) and not isinstance(v, bool) and v > 0:
            return v
    plan = order.get("arb_plan") or {}
    v = plan.get("target_block")
    if isinstance(v, int) and not isinstance(v, bool) and v > 0:
        return v
    return None


class OneSlotMailbox:
    """1 slot: put() never blocks and never fails -- a newer order overwrites an unprocessed older one (`superseded`). An RLock, because
    close() is reached from the shadow's signal handler, which runs on the very thread that may be inside put()."""

    def __init__(self, on_evicted: Optional[Callable[[Dict[str, Any]], None]] = None) -> None:
        self._cond = threading.Condition(threading.RLock())
        self._slot: Optional[Dict[str, Any]] = None
        self._closed = False
        self.received = 0
        self.superseded = 0
        self.on_evicted = on_evicted

    def put(self, item: Dict[str, Any]) -> None:
        with self._cond:
            if self._closed:
                if self.on_evicted is not None:
                    self.on_evicted(item)
                return
            self.received += 1
            if self._slot is not None:
                self.superseded += 1
                if self.on_evicted is not None:
                    self.on_evicted(self._slot)
            self._slot = item
            self._cond.notify()

    def get(self, timeout: float) -> Optional[Dict[str, Any]]:
        with self._cond:
            if self._slot is None and not self._closed:
                self._cond.wait(timeout)
            item, self._slot = self._slot, None
            return item

    def close(self) -> None:
        with self._cond:
            self._closed = True
            if self._slot is not None and self.on_evicted is not None:
                self.on_evicted(self._slot)
            self._slot = None
            self._cond.notify_all()


class Engine:
    def __init__(self, args: argparse.Namespace, *, clock: Any = None, read_transport: Any = None, send_transport: Any = None,
                 fast_transport: Any = None, balance_transport: Any = None, official_startup_transport: Any = None) -> None:
        self.args = args
        # NODE PROVIDER (default off): with --node-read-http the shadow's log WS is the node's; while that feed is not healthy (WS down /
        # reconnecting / backfilling / an unresolved gap) NO order is processed (fail closed -- never send on a silent data gap).
        self._node_mode = getattr(args, "node_read_http", None) is not None
        self.node_feed_unhealthy_drops = 0
        self.max_dequeue_quote_lag_blocks: Optional[int] = getattr(args, "max_dequeue_quote_lag_blocks", None)
        self.dropped_stale_at_dequeue = 0
        def _on_mailbox_evicted(evicted_item: Dict[str, Any]) -> None:
            if hasattr(self, "late_log_tracker") and self.late_log_tracker and self.late_log_tracker.enabled:
                self.late_log_tracker.mark_completed(order_id_for(evicted_item), invalidated=False)

        self.mailbox = OneSlotMailbox(on_evicted=_on_mailbox_evicted)
        self._accepting = False  # on_order() only queues while the executor thread is alive
        self._stop = threading.Event()
        self._pipeline: Any = None
        self._loop: Any = None  # the shadow session's event loop (None: no session -- tests / standalone)
        self.session_stop_requests = 0
        self._thread: Optional[threading.Thread] = None
        self._cur: Optional[Dict[str, Any]] = None  # the order the executor is working on: {"oid", "t_send_raw"}
        self._lock = threading.Lock()
        self._seg: Dict[str, List[float]] = {k: [] for k in SEGMENTS}
        self.not_accepting_drops = 0
        self.dispatched = 0
        self.executor_crash: Optional[str] = None
        self._finished = False
        self._summary_mark = (0.0, -1)  # (monotonic of the last periodic summary, orders_seen then)
        gil_interval = getattr(args, "gil_switch_interval_s", None)
        if gil_interval is not None:
            if not (0.0001 <= gil_interval <= 0.005):
                raise ConfigError(f"--gil-switch-interval-s must be between 0.0001 and 0.005 (got {gil_interval})")
            sys.setswitchinterval(gil_interval)
            self._gil_switch_interval_s = gil_interval
        else:
            self._gil_switch_interval_s = None

        from tools.shadow.late_log import LateLogTracker
        from tools.live.late_log_hook import LateLogInvalidation
        self.late_log_tracker = LateLogTracker(enabled=(getattr(args, "late_log_invalidation", "off") == "on"))
        pre_send_hook = None
        if self.late_log_tracker.enabled:
            def pre_send_hook(order_id: str, signed: Any) -> None:
                if self.late_log_tracker and self.late_log_tracker.enabled:
                    inval = self.late_log_tracker.check_invalidation(order_id)
                    if inval:
                        sub = getattr(self.runner.submitter, "_sub", None) if (self.runner and self.runner.submitter) else None
                        if sub is not None:
                            sub._release_charge(order_id)
                        raise LateLogInvalidation(inval)

        self.runner = LiveRunner(
            self._runner_config(args),
            read_transport=read_transport,
            send_transport=send_transport,
            clock=clock,
            fast_transport=fast_transport,
            balance_transport=balance_transport,
            pre_send_hook=pre_send_hook,
            official_startup_transport=official_startup_transport,
        )
        self.runner.set_late_log_tracker(self.late_log_tracker)
        self._trace: Optional[Any] = None
        if getattr(args, "latency_trace", "off") == "on":
            from tools.live import latency_trace
            self._trace = latency_trace.install(self)

    # ---- construction ----
    def _runner_config(self, args: argparse.Namespace) -> Any:
        if args.mode not in ("refuse", "live"):  # (the live parser's default is `simulate`: say so instead of failing on the forced options)
            raise ConfigError(f"the engine runs --mode refuse or --mode live (got --mode {args.mode}); it forces the balance cache / local nonce on")
        if getattr(args, "out_dir", None) is None:
            args.out_dir = Path(args.out).parent  # the shadow's output directory (shadow --out is a file inside it)
        cfg = config_from_args(args)
        return dataclasses.replace(
            cfg, orders_path=None, order_source="external", live_fast_path=True, head_provider=self._feed_head, balance_cache=True,
            nonce_local=True, on_before_send_raw=self._on_before_send_raw, balance_refresh_max_per_hour=args.balance_refresh_max_per_hour)

    def _feed_head(self) -> Optional[int]:
        """LiveRunner's head_provider: the shadow pipeline's freshest feed head (the real L2 block number); None until the pipeline exists."""
        p = self._pipeline
        return None if p is None else p.current_feed_head()

    def _on_before_send_raw(self, order_id: str, signed: Any) -> None:
        """LiveSubmitter's probe, executor thread, the last moment before _send_raw(): stamps t_send_raw for the order in progress."""
        cur = self._cur
        if cur is not None and cur["oid"] == order_id:
            cur["t_send_raw"] = time.monotonic_ns()

    # ---- shadow hooks ----
    def on_order(self, order: ShadowOrder, timing: Dict[str, Any]) -> None:
        """Event-loop thread. Serialise like the shadow writer (the dict IS the JSONL line), stamp the timing, put it in the slot."""
        if not self._accepting:
            self.not_accepting_drops += 1
            if self.late_log_tracker and self.late_log_tracker.enabled:
                d_drop = json.loads(order.to_json_line())
                self.late_log_tracker.mark_completed(order_id_for(d_drop), invalidated=False)
            return
        d = json.loads(order.to_json_line())  # AtomicRotatingJsonlWriter.write() writes exactly order.to_json_line()
        d["_engine_timing"] = dict(timing)
        self.mailbox.put(d)

    def on_started(self, pipeline: Any, loop: Any) -> None:
        self._pipeline = pipeline
        self._loop = loop
        if pipeline is not None and hasattr(pipeline, "on_new_head"):
            orig_on_new_head = pipeline.on_new_head

            def _hooked_on_new_head(block_number: int, received_monotonic_ns: int, *args: Any, **kwargs: Any) -> None:
                if getattr(self, "runner", None) is not None:
                    try:
                        self.runner.notify_head(block_number)
                    except Exception:
                        pass
                try:
                    orig_on_new_head(block_number, received_monotonic_ns, *args, **kwargs)
                finally:
                    if getattr(self, "runner", None) is not None:
                        try:
                            self.runner.notify_head(block_number)
                        except Exception:
                            pass

            pipeline.on_new_head = _hooked_on_new_head
        if hasattr(pipeline, "late_log_tracker") and pipeline.late_log_tracker is not None:
            pipeline.late_log_tracker = self.late_log_tracker
        if pipeline is not None:
            reg = getattr(pipeline, "hook_model_registry", None) or getattr(pipeline, "_hook_model_registry", None)
            if reg is None and getattr(pipeline, "config", None) is not None:
                reg = getattr(pipeline.config, "hook_model_registry", None)
            if reg is not None and getattr(self, "runner", None) is not None:
                self.runner.set_hook_model_registry(reg)
        self.start_executor()

    def set_hook_model_registry(self, registry: Any) -> None:
        if getattr(self, "runner", None) is not None:
            self.runner.set_hook_model_registry(registry)

    def start_executor(self) -> None:
        if self._thread is None and not self._stop.is_set():
            self._accepting = True
            self._thread = threading.Thread(target=self._executor_loop, name="engine-executor", daemon=True)
            self._thread.start()

    def on_shutdown_begin(self) -> None:
        """Stop accepting; let the order inside process_order() (receipt wait included) return by itself; THEN stop the runner and finish.
        Called from the shadow's signal handler (or its finally): it blocks the event loop for at most SHUTDOWN_WAIT_S + SHUTDOWN_GRACE_S."""
        self._accepting = False
        self._stop.set()
        self.mailbox.close()
        t = self._thread
        if t is not None:
            t.join(self._shutdown_wait_s())
            if t.is_alive():  # a wait that long is stuck: tell the runner (its receipt wait ends at the next poll), once more
                self.runner.request_stop("shutdown_wait_timeout")
                t.join(SHUTDOWN_GRACE_S)
        self.runner.request_stop("shutdown")
        if not self._finished:
            self._finished = True
            self.runner.finish()
            try:
                self.summary()  # engine_summary.json now (the shadow's extra_summary call writes it again, with its own final numbers)
            except Exception as exc:  # noqa: BLE001 -- observability only; runner_summary.json is already written by finish()
                self.runner._event("summary_write_failed", error=f"{type(exc).__name__}: {exc}"[:200])
        if hasattr(self.runner, "durability"):
            self.runner.durability.flush()
            if hasattr(self.runner, "_apply_durability_error"):
                self.runner._apply_durability_error()
        if self._trace is not None:
            try:
                self._trace.close()
            except Exception:
                pass

    def _shutdown_wait_s(self) -> float:
        return max(SHUTDOWN_WAIT_S, self.runner.cfg.receipt_timeout_s + SHUTDOWN_RECEIPT_MARGIN_S)

    # ---- the executor thread (the only thread that touches the runner while it runs) ----
    def _executor_loop(self) -> None:
        r = self.runner
        try:
            while not self._stop.is_set() and not r.stopped:
                d = self.mailbox.get(IDLE_TICK_S)
                if r.check_stop_conditions():
                    break
                if d is None:
                    self._periodic_summary()
                    continue
                self._dispatch(d)
            if r.stopped and not self._stop.is_set():  # the runner ended the session by itself (--max-orders, Governor stop, halt, kill file, fault ...)
                if r.stop_reason == "governor_stop" and r.exit_code == EXIT_OK:
                    r.exit_code = EXIT_FAULT  # a Governor stop is never a clean exit of the engine (live_runner has no non-zero scenario for it: 4)
                try:
                    sys.stderr.write(r._scrub(scrub_text(f"[engine] executor stopped: runner stop reason {r.stop_reason!r}, exit code {r.exit_code}\n")))
                    sys.stderr.flush()
                except OSError:
                    pass
        except BaseException as exc:  # noqa: BLE001 -- the thread must never die silently while the engine looks alive
            self.executor_crash = f"{type(exc).__name__}: {exc}"[:300]
            try:
                r._fault(f"executor_crash:{type(exc).__name__}")
            except Exception:  # noqa: BLE001
                pass
        finally:
            self._accepting = False
            if r.stopped and not self._stop.is_set():  # (an engine shutdown is already under way: never a second signal)
                self._request_session_stop()

    def _request_session_stop(self) -> bool:
        """The runner has stopped by itself: end the whole process the way an operator's SIGTERM would -- the shadow's own handler runs on the
        main thread (on_shutdown_begin -> graceful shutdown -> run_session returns -> main() exits with the runner's exit code). Only when a shadow
        session is running (on_started got its loop) and its handler is installed; otherwise nothing (a SIGTERM with the default action would
        kill the process outright). Sent ONCE (a second SIGTERM makes the shadow exit non-gracefully)."""
        if self._loop is None or self.session_stop_requests:
            return False
        h = signal.getsignal(signal.SIGTERM)
        if not callable(h):  # SIG_DFL / SIG_IGN / None: not the shadow's handler
            return False
        self.session_stop_requests += 1
        try:
            signal.pthread_kill(threading.main_thread().ident, signal.SIGTERM)  # to the MAIN thread: it wakes from its blocking epoll
        except (AttributeError, OSError, ValueError):
            return False
        return True

    def _node_feed_ok(self) -> bool:
        """NODE PROVIDER fail-closed gate: True only when the shadow pipeline exists, its feed-health check answers, the node's logs WS is live and
        no data gap is open or unresolved. Anything else (no pipeline, no answer, an exception) is NOT ok."""
        p = self._pipeline
        fn = getattr(p, "_feed_health", None) if p is not None else None
        if not callable(fn):
            return False
        try:
            h = fn()
        except Exception:  # noqa: BLE001
            return False
        return h is not None and bool(getattr(h, "healthy", False)) and not bool(getattr(h, "has_unresolved_data_gap", True))

    def _dispatch(self, d: Dict[str, Any]) -> None:
        r = self.runner
        if self._node_mode and not self._node_feed_ok():
            self.node_feed_unhealthy_drops += 1
            if self.late_log_tracker and self.late_log_tracker.enabled:
                self.late_log_tracker.mark_completed(order_id_for(d), invalidated=False)
            r._event("node_feed_unhealthy_drop", order_id=order_id_for(d), drops=self.node_feed_unhealthy_drops)
            return
        t_deq = time.monotonic_ns()
        timing = d.pop("_engine_timing", None) or {}
        cur = self._cur = {"oid": order_id_for(d), "t_send_raw": None}
        self.dispatched += 1
        if self._trace is not None:
            try:
                self._trace.mark_on_order(cur["oid"], timing, d)
                self._trace.mark_dequeued(cur["oid"], d)
            except Exception:
                self._trace.write_errors += 1
        try:
            if self.max_dequeue_quote_lag_blocks is not None:
                head = self._feed_head()
                quote_block = _extract_order_quote_block(d)
                head_is_valid = isinstance(head, int) and not isinstance(head, bool) and head > 0
                if not head_is_valid or quote_block is None or head - quote_block <= -2:
                    self.dropped_stale_at_dequeue += 1
                    if self.late_log_tracker and self.late_log_tracker.enabled:
                        self.late_log_tracker.mark_completed(cur["oid"], invalidated=False)
                    t_built = timing.get("t_order_built")
                    queued_ms = round((t_deq - t_built) / 1e6, 3) if isinstance(t_built, int) and not isinstance(t_built, bool) else None
                    lag_blocks = (head - quote_block) if (head_is_valid and quote_block is not None) else None
                    r._journal(cur["oid"], "dropped_stale_at_dequeue", quote_block=quote_block, head=head, lag_blocks=lag_blocks, queued_ms=queued_ms, reason="head_unknown")
                    return
                lag_blocks = head - quote_block
                if lag_blocks > self.max_dequeue_quote_lag_blocks:
                    self.dropped_stale_at_dequeue += 1
                    if self.late_log_tracker and self.late_log_tracker.enabled:
                        self.late_log_tracker.mark_completed(cur["oid"], invalidated=False)
                    t_built = timing.get("t_order_built")
                    queued_ms = round((t_deq - t_built) / 1e6, 3) if isinstance(t_built, int) and not isinstance(t_built, bool) else None
                    r._journal(cur["oid"], "dropped_stale_at_dequeue", quote_block=quote_block, head=head, lag_blocks=lag_blocks, queued_ms=queued_ms)
                    return
            r.process_order(d, observed_mono=r.clock.monotonic(), backlog=0)
        except Exception as exc:  # noqa: BLE001 -- exactly run()'s handler: fail closed, stop taking orders
            r._event("internal_error", error=f"{type(exc).__name__}: {exc}"[:300])
            if hasattr(r, "durability"):
                r.durability.flush()
            r._fault(f"internal_error:{type(exc).__name__}")
        finally:
            self._cur = None
            self._record(timing, t_deq, cur["t_send_raw"])
            if self._trace is not None:
                try:
                    self._trace.mark_process_return(cur["oid"])
                except Exception:
                    self._trace.write_errors += 1

    def _record(self, timing: Dict[str, Any], t_deq: int, t_send: Optional[int]) -> None:
        isint = lambda v: isinstance(v, int) and not isinstance(v, bool)  # noqa: E731
        t_log, t_built = timing.get("t_log_arrival_ns"), timing.get("t_order_built")
        with self._lock:
            if isint(t_log) and isint(t_built):
                self._seg["log_arrival_to_order_built"].append((t_built - t_log) / 1e6)
            if isint(t_built):
                self._seg["order_built_to_dequeued"].append((t_deq - t_built) / 1e6)
            if t_send is not None:
                self._seg["dequeued_to_send_raw"].append((t_send - t_deq) / 1e6)
                if isint(t_log):
                    self._seg["log_arrival_to_send_raw"].append((t_send - t_log) / 1e6)

    def _periodic_summary(self) -> None:
        """Idle only (never between an order and its send): refresh runner_summary.json / engine_summary.json now and then."""
        now, seen = time.monotonic(), self.runner.m.orders_seen
        if now - self._summary_mark[0] < SUMMARY_EVERY_S or seen == self._summary_mark[1]:
            return
        self._summary_mark = (now, seen)
        try:
            self.runner.write_summary()
            self.summary()
        except Exception as exc:  # noqa: BLE001 -- observability only
            self.runner._event("summary_write_failed", error=f"{type(exc).__name__}: {exc}"[:200])
            if hasattr(self.runner, "durability"):
                self.runner.durability.flush()

    # ---- summary ----
    def summary(self) -> Dict[str, Any]:
        """runner_summary (flat) + an "engine" section; also written to <out-dir>/engine_summary.json. The shadow stores it in run_summary.json."""
        with self._lock:
            timing = {k: dist_ms(list(v)) for k, v in self._seg.items()}
        t = self._thread
        s = self.runner.summary()
        engine_dict = {
            "version": ENGINE_VERSION, "live_fast_path": True,
            "v2_guard_replaces_gate": self.runner.cfg.v2_guard_replaces_gate,
            "submitter_head_source": self.runner.cfg.submitter_head_source,
            "gas_price_cache": self.runner.cfg.gas_price_cache,
            "presend_durability": getattr(self.runner.cfg, "presend_durability", "strict"),
            "mailbox": {"received": self.mailbox.received, "superseded": self.mailbox.superseded, "dispatched": self.dispatched,
                        "dropped_not_accepting": self.not_accepting_drops},
            "executor": {"alive": bool(t is not None and t.is_alive()), "crash": self.executor_crash,
                     "session_stop_requests": self.session_stop_requests},
            "timing_ms": timing,
            **({"node_provider": {"read_http": self.args.node_read_http, "read_ws": getattr(self.args, "node_read_ws", None),
                                  "ru_limit_mode": getattr(self.args, "ru_limit_mode", "chainstack"),
                                  "feed_unhealthy_drops": self.node_feed_unhealthy_drops}} if self._node_mode else {}),
            **(
                {
                    "hook_allowlist": {
                        "path": str(self.args.v4_hook_allowlist),
                        "orders": s.get("hook_allowlist_orders", 0),
                        "gate_kept": s.get("hook_gate_kept", 0),
                    }
                }
                if getattr(self.args, "v4_hook_allowlist", None) is not None
                else {}
            ),
            **(
                {
                    "v3_onchain_fee": {
                        "venues": sorted(v.strip().lower() for v in str(self.args.v3_onchain_fee_venues).split(",") if v.strip()),
                        "refresh_s": float(self.args.v3_onchain_fee_refresh_s),
                        "max_age_s": float(getattr(self.args, "v3_onchain_fee_max_age_s", 600.0)),
                    }
                }
                if getattr(self.args, "v3_onchain_fee_venues", None)
                else {}
            ),
            **(
                {
                    "slipstream_dynfee": {
                        "factories": sorted(v.strip().lower() for v in str(self.args.slipstream_dynfee_factories).split(",") if v.strip()),
                        "fallback_getfee": getattr(self.args, "slipstream_dynfee_fallback_getfee", "off"),
                    }
                }
                if getattr(self.args, "slipstream_dynfee_factories", None)
                else {}
            ),
        }
        if self.runner.cfg.send_keepalive == "on" or self.runner.cfg.send_uncertain_receipt_check_s > 0:
            engine_dict["send_keepalive"] = self.runner.cfg.send_keepalive
            engine_dict["send_uncertain_receipt_check_s"] = self.runner.cfg.send_uncertain_receipt_check_s
        if self.runner.cfg.v2_guard_band != "exact":
            engine_dict["v2_guard_band"] = self.runner.cfg.v2_guard_band
            engine_dict["v2_guard_adverse_frac"] = self.runner.cfg.v2_guard_adverse_frac
            engine_dict["v2_guard_favorable_bps"] = self.runner.cfg.v2_guard_favorable_bps
            engine_dict["v2_guard_band_max_excess_bps"] = self.runner.cfg.v2_guard_band_max_excess_bps
        if getattr(self.runner.cfg, "v2_guard_residual_cap", "off") in ("on",):
            engine_dict["v2_guard_residual_cap"] = self.runner.cfg.v2_guard_residual_cap
        if getattr(self.runner.cfg, "v2_guard_residual_gas", "double") in ("once",):
            engine_dict["v2_guard_residual_gas"] = self.runner.cfg.v2_guard_residual_gas
        if isinstance(getattr(self.runner.cfg, "min_effective_excess_bps", 0.0), (int, float)) and not isinstance(getattr(self.runner.cfg, "min_effective_excess_bps", 0.0), bool) and self.runner.cfg.min_effective_excess_bps > 0:
            engine_dict["min_effective_excess_bps"] = self.runner.cfg.min_effective_excess_bps
        if getattr(self.runner.cfg, "effective_fee_hurdle", "off") in ("on",):
            engine_dict["effective_fee_hurdle"] = self.runner.cfg.effective_fee_hurdle
        if getattr(self.args, "late_log_invalidation", "off") == "on":
            inv_count = self.late_log_tracker.late_log_invalidated if hasattr(self, "late_log_tracker") else 0
            same_blk_count = self.late_log_tracker.late_log_seen_same_block if hasattr(self, "late_log_tracker") else 0
            engine_dict["late_log_invalidated"] = inv_count
            engine_dict["late_log_seen_same_block"] = same_blk_count
            s["late_log_invalidated"] = inv_count
            s["late_log_seen_same_block"] = same_blk_count
        if getattr(self.args, "ws_v4_subscription", "split") != "split":
            engine_dict["ws_v4_subscription"] = self.args.ws_v4_subscription
            s["ws_v4_subscription"] = self.args.ws_v4_subscription
        if self.max_dequeue_quote_lag_blocks is not None:
            engine_dict["max_dequeue_quote_lag_blocks"] = self.max_dequeue_quote_lag_blocks
            engine_dict["dropped_stale_at_dequeue"] = self.dropped_stale_at_dequeue
            s["dropped_stale_at_dequeue"] = self.dropped_stale_at_dequeue
        s["engine"] = engine_dict
        if self._gil_switch_interval_s is not None:
            s["engine"]["gil_switch_interval_s"] = self._gil_switch_interval_s
        if self._trace is not None:
            try:
                self._trace.flush(timeout=0.5)
            except Exception:
                pass
            s["latency_trace"] = {
                "enabled": True,
                "orders_traced": self._trace.orders_traced,
                "write_errors": self._trace.write_errors,
                "latency_trace_write_errors": self._trace.write_errors,
                "latency_trace_dropped": getattr(self._trace, "dropped_orders", 0),
                "trace_file": str(self._trace.trace_file),
            }
        text = self.runner._scrub(json.dumps(s, indent=2, sort_keys=True, default=str))
        path = self.runner.out_dir / "engine_summary.json"
        ls._write_private_file(str(path) + ".tmp", text, exclusive=False)
        os.replace(str(path) + ".tmp", path)
        return json.loads(text)  # the scrubbed copy (the shadow stores it in run_summary.json too)


# ---------------------------------------------------------------------------
# CLI: the shadow runner's parser + the micro-live runner's parameter group (ONE definition, live_runner.add_live_runner_args)
# ---------------------------------------------------------------------------
def build_engine_parser() -> argparse.ArgumentParser:
    p = build_shadow_parser()
    p.description = "R20-ENGINE: the shadow runner with an in-process LiveRunner executor (--mode refuse | live)"
    # --governor-live-trading-config-flag (the Governor CLI) and --executor-version (v1 | v2: the shadow builds the v2 guard calldata, the runner gates /
    # signs it) are declared by the shadow parser already, with the same dest / choices / default: ONE value, read by both sides
    add_live_runner_args(p, include_sources=False, require_out_dir=False, skip=("--governor-live-trading-config-flag", "--executor-version", "--v4-hook-models", "--effective-fee-hurdle", "--min-effective-excess-bps"))
    getattr(p, "add_argument")(
        "--durability-mode", choices=list(DURABILITY_MODES), default=MODE_STRICT,
        help="strict (default): fsync every auxiliary log immediately; deferred_aux: defer aux fsyncs until after send_raw",
    )
    p.add_argument("--balance-refresh-max-per-hour", type=int, default=BALANCE_REFRESH_MAX_PER_HOUR,
                   help="engine only: hard cap on the EOA balance cache's reads (background polling + after receipts) in any rolling hour; over it the "
                        "cache ages out (> 30 s = unknown) and the Governor fails closed. The reads go to the PUBLIC read RPC (--read-rpc-url), never the fast endpoint")
    p.add_argument("--gil-switch-interval-s", type=float, default=None,
                   help="engine only: set GIL switch interval in seconds via sys.setswitchinterval() (0.0001 <= v <= 0.005)")
    getattr(p, "add_argument")(
        "--max-dequeue-quote-lag-blocks", type=int, default=None,
        help="engine only: max allowed lag in blocks between current block-clock head and order quote block at dequeue time. "
             "When set, orders with lag > N or when block clock is unknown/stale are dropped before process_order (default None=off; recommended 1)",
    )
    return p


def main(argv: Optional[List[str]] = None) -> int:
    p = build_engine_parser()
    args = p.parse_args(argv)
    validate_prescreen_args(p, args)
    validate_persistence_args(p, args)
    fastpath_backend = getattr(args, "fastpath", "python")
    from tools.shadow.fastpath import enable_fastpath
    try:
        enable_fastpath(fastpath_backend)
    except Exception as exc:
        print(scrub_text(f"[engine] config error: fastpath initialization failed ({fastpath_backend}): {exc}"), file=sys.stderr)
        return EXIT_CONFIG
    # BEFORE anything is created (a live --first-run writes its marker when the runner is built): the shadow session's own inputs must exist
    missing = [str(f) for f in (args.registry_file, args.liquidity_state_file, args.secrets_file, args.pair_persistence_file) if f is not None and not Path(f).is_file()]
    if missing:
        print(f"[engine] config error: shadow input file(s) not found: {', '.join(missing)}", file=sys.stderr)
        return EXIT_CONFIG
    try:
        engine = Engine(args)
    except ConfigError as exc:
        print(scrub_text(f"[engine] config error: {exc}"), file=sys.stderr)
        return EXIT_CONFIG
    r = engine.runner
    reason = None
    try:
        r.startup()
    except StartupCheckFailed as exc:
        reason = str(exc)
    except fast_read.FastRateLimited:
        reason = "fast read endpoint rate limited (HTTP 429 back-off exhausted)"
    except Exception as exc:  # noqa: BLE001 -- nothing escapes as a raw traceback: it could carry the fast URL
        r.finish()
        print(r._scrub(scrub_text(f"[engine] fatal {type(exc).__name__} at startup: {exc}")), file=sys.stderr)
        return EXIT_FAULT
    if reason is not None:  # the shadow session is NOT started
        r.abort_startup(reason)
        print(r._scrub(scrub_text(f"[engine] startup check failed: {reason}")), file=sys.stderr)
        return EXIT_STARTUP
    hooks = SessionHooks(on_order=engine.on_order, on_started=engine.on_started, on_shutdown_begin=engine.on_shutdown_begin,
                         extra_summary=engine.summary)
    try:
        code = run_session(args, hooks)
    except Exception as exc:  # noqa: BLE001
        print(r._scrub(scrub_text(f"[engine] fatal {type(exc).__name__}: {exc}")), file=sys.stderr)
        code = EXIT_FAULT
    finally:
        engine.on_shutdown_begin()  # idempotent safety net, also for SystemExit (run_session calls the hook itself)
    if code == EXIT_OK and r.exit_code != EXIT_OK:
        code = r.exit_code
    print(r._scrub(scrub_text(f"[engine] exit {code}: runner stop reason {r.stop_reason}; summary at {r.out_dir / 'engine_summary.json'}")))
    return code


if __name__ == "__main__":
    sys.exit(main())
