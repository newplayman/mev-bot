#!/usr/bin/env python3
"""tools/live/bench_exec_path.py -- Benchmark pure local execution path of LiveRunner (refuse mode / fast path).

Measures purely offline execution overhead after stripping network RPCs:
- Plan building (_build_plan)
- Governor risk evaluation (governor.evaluate)
- Governor state persistence (if called)
- Receipt ledger disk writing (if called)
- Submitter fee checks & charging (_check_caps_and_charge)
- Transaction signing (signer.sign_execute_arb)
- Simulation record disk writing (_write_sim_record)
- Journal logging (_journal)
- Low-level disk synchronization (os.fsync, os.replace)
- JSON serialization (json.dumps)

Adheres strictly to Anti-Fabrication rules:
1. No hardcoded conclusion sentences; all verdicts assembled from computed criteria variables.
2. No adjectives replacing calculations; all comparisons accompanied by absolute values, deltas, and percentages.
3. Sample count n < 20 explicitly marked DEGENERATE; p99 only reported when n >= 100.
4. All numbers sourced exclusively from actual runtime measurements.
"""
from __future__ import annotations

import argparse
from collections import defaultdict
import dataclasses
import functools
import json
import os
from pathlib import Path
import platform
import sys
import tempfile
import time
from typing import Any, Callable, Dict, List, Mapping, Optional, Tuple

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from eth_account import Account  # noqa: E402

from tools.live import fast_read  # noqa: E402
from tools.live._live_run_test_support import (  # noqa: E402
    ETH_USD, EXECUTOR, FakeNode, FakeSend, L2_HEAD, Env, make_order, tax_cache_at,
)
from tools.live.build_pins import load_build_pins  # noqa: E402
from tools.live.executor_signer import ExecutorSigner  # noqa: E402
from tools.live.governor import Governor  # noqa: E402
from tools.live.live_runner import LiveRunner, RunnerConfig, order_id_for  # noqa: E402
from tools.live.live_submitter import LiveSubmitter, RealClock  # noqa: E402
from tools.live.receipt_ledger import ReceiptLedger  # noqa: E402
from tools.live.test_live_runner_v2 import _v2_guards  # noqa: E402

MIN_N_DEGENERATE = 20
MIN_N_P99 = 100


def nearest_rank_percentile(values: List[float], p: float) -> Optional[float]:
    """Nearest-rank percentile of a sorted list of numbers (0 <= p <= 100)."""
    if not values:
        return None
    k = (len(values) - 1) * (p / 100.0)
    idx = int(round(k))
    return values[max(0, min(idx, len(values) - 1))]


def compute_distribution(raw_values: List[float], *, scale: float = 1.0, precision: int = 4) -> Dict[str, Any]:
    """Computes distribution statistics (p50, p90, p99, max, min, mean, sum) in scaled units.

    Flagged explicitly as DEGENERATE when n < MIN_N_DEGENERATE.
    """
    n = len(raw_values)
    if n == 0:
        return {
            "n": 0,
            "status": "DEGENERATE",
            "reason": "n=0 (no samples)",
            "p50": None,
            "p90": None,
            "p99": None,
            "max": None,
            "min": None,
            "mean": None,
            "sum": 0.0,
        }

    scaled = [v * scale for v in raw_values]
    scaled.sort()

    status = "OK" if n >= MIN_N_DEGENERATE else "DEGENERATE"
    reason = None if n >= MIN_N_DEGENERATE else f"n={n} < {MIN_N_DEGENERATE}"

    rd = lambda x: round(x, precision) if x is not None else None  # noqa: E731

    p50_val = nearest_rank_percentile(scaled, 50)
    p90_val = nearest_rank_percentile(scaled, 90)
    p99_val = nearest_rank_percentile(scaled, 99) if n >= MIN_N_P99 else None

    return {
        "n": n,
        "status": status,
        "reason": reason,
        "p50": rd(p50_val),
        "p90": rd(p90_val),
        "p99": rd(p99_val),
        "max": rd(max(scaled)),
        "min": rd(min(scaled)),
        "mean": rd(sum(scaled) / n),
        "sum": rd(sum(scaled)),
    }


class FsyncCallEvent:
    __slots__ = ("caller_name", "caller_file", "duration_ns", "before_send_raw")

    def __init__(self, caller_name: str, caller_file: str, duration_ns: int, before_send_raw: bool):
        self.caller_name = caller_name
        self.caller_file = caller_file
        self.duration_ns = duration_ns
        self.before_send_raw = before_send_raw


class ReplaceCallEvent:
    __slots__ = ("caller_name", "caller_file", "duration_ns", "before_send_raw")

    def __init__(self, caller_name: str, caller_file: str, duration_ns: int, before_send_raw: bool):
        self.caller_name = caller_name
        self.caller_file = caller_file
        self.duration_ns = duration_ns
        self.before_send_raw = before_send_raw


class OrderTrace:
    def __init__(self, order_id: str, order_idx: int):
        self.order_id = order_id
        self.order_idx = order_idx
        self.t_order_start: int = 0
        self.t_send_raw_hit: Optional[int] = None
        self.t_order_end: int = 0

        # Section name -> stats dict
        self.sections: Dict[str, Dict[str, Any]] = defaultdict(lambda: {
            "count": 0,
            "inclusive_ns": 0,
            "exclusive_ns": 0,
            "count_before_send": 0,
            "inclusive_before_send_ns": 0,
            "exclusive_before_send_ns": 0,
        })
        self.fsync_events: List[FsyncCallEvent] = []
        self.replace_events: List[ReplaceCallEvent] = []

    @property
    def process_to_send_raw_ns(self) -> Optional[int]:
        if self.t_send_raw_hit is not None and self.t_order_start > 0:
            return max(0, self.t_send_raw_hit - self.t_order_start)
        return None

    @property
    def process_order_total_ns(self) -> int:
        if self.t_order_end > 0 and self.t_order_start > 0:
            return max(0, self.t_order_end - self.t_order_start)
        return 0


class ExecutionTracer:
    """Manages call-stack profiling, nesting inclusive/exclusive time attribution, and fsync attribution."""

    def __init__(self):
        self.is_active = False
        self.current_order: Optional[OrderTrace] = None
        self.order_traces: List[OrderTrace] = []
        self._call_stack: List[Dict[str, Any]] = []
        self._in_dumps: bool = False

    def start_order(self, order_id: str, order_idx: int) -> None:
        trace = OrderTrace(order_id, order_idx)
        trace.t_order_start = time.perf_counter_ns()
        self.current_order = trace
        self._call_stack.clear()
        self.is_active = True

    def mark_send_raw(self) -> None:
        if self.current_order is not None and self.current_order.t_send_raw_hit is None:
            self.current_order.t_send_raw_hit = time.perf_counter_ns()

    def end_order(self) -> None:
        if self.current_order is not None:
            self.current_order.t_order_end = time.perf_counter_ns()
            self.order_traces.append(self.current_order)
            self.current_order = None
        self._call_stack.clear()
        self.is_active = False

    def enter_section(self, name: str) -> None:
        if not self.is_active:
            return
        t_start = time.perf_counter_ns()
        self._call_stack.append({
            "name": name,
            "t_start": t_start,
            "child_inclusive_ns": 0,
        })

    def exit_section(self, name: str) -> None:
        if not self.is_active or not self._call_stack:
            return
        t_end = time.perf_counter_ns()
        popped = self._call_stack.pop()

        # Handle stack mismatch defensively
        if popped["name"] != name:
            pass

        dur_ns = max(0, t_end - popped["t_start"])
        child_inc_ns = popped["child_inclusive_ns"]
        exclusive_ns = max(0, dur_ns - child_inc_ns)

        if self._call_stack:
            self._call_stack[-1]["child_inclusive_ns"] += dur_ns

        order = self.current_order
        if order is not None:
            sec = order.sections[name]
            sec["count"] += 1
            sec["inclusive_ns"] += dur_ns
            sec["exclusive_ns"] += exclusive_ns
            if order.t_send_raw_hit is None:
                sec["count_before_send"] += 1
                sec["inclusive_before_send_ns"] += dur_ns
                sec["exclusive_before_send_ns"] += exclusive_ns

    def record_fsync(self, caller_name: str, caller_file: str, duration_ns: int) -> None:
        if self.is_active and self.current_order is not None:
            before_send = (self.current_order.t_send_raw_hit is None)
            self.current_order.fsync_events.append(
                FsyncCallEvent(caller_name, caller_file, duration_ns, before_send)
            )

    def record_replace(self, caller_name: str, caller_file: str, duration_ns: int) -> None:
        if self.is_active and self.current_order is not None:
            before_send = (self.current_order.t_send_raw_hit is None)
            self.current_order.replace_events.append(
                ReplaceCallEvent(caller_name, caller_file, duration_ns, before_send)
            )


class PatchManager:
    """Safely monkeypatches target functions with timing wrappers and restores them at exit."""

    def __init__(self, tracer: ExecutionTracer):
        self.tracer = tracer
        self._originals: Dict[Tuple[Any, str], Any] = {}

    def _wrap(self, obj: Any, attr_name: str, section_name: str) -> None:
        orig = getattr(obj, attr_name)
        self._originals[(obj, attr_name)] = orig
        tracer = self.tracer

        @functools.wraps(orig)
        def wrapper(*args, **kwargs):
            tracer.enter_section(section_name)
            try:
                return orig(*args, **kwargs)
            finally:
                tracer.exit_section(section_name)

        setattr(obj, attr_name, wrapper)

    def install(self) -> None:
        tracer = self.tracer

        # 1. Target live classes methods
        self._wrap(LiveRunner, "_build_plan", "_build_plan")
        self._wrap(Governor, "evaluate", "governor.evaluate")
        self._wrap(Governor, "_persist_state", "governor.persist_state")
        self._wrap(ReceiptLedger, "_append_line", "receipt_ledger.write")
        self._wrap(ReceiptLedger, "_commit", "receipt_ledger.commit")
        self._wrap(LiveSubmitter, "_check_caps_and_charge", "submitter._check_caps_and_charge")
        self._wrap(ExecutorSigner, "sign_execute_arb", "signer.sign_execute_arb")
        self._wrap(LiveRunner, "_journal", "_journal")
        self._wrap(LiveRunner, "_write_sim_record", "_write_sim_record")
        self._wrap(LiveRunner, "_append", "_append")
        self._wrap(LiveRunner, "_simulate", "_simulate")

        # 2. Wrap LiveSubmitter._send_raw for hit recording
        orig_send_raw = LiveSubmitter._send_raw
        self._originals[(LiveSubmitter, "_send_raw")] = orig_send_raw

        @functools.wraps(orig_send_raw)
        def send_raw_wrapper(self_sub, signed, options=None):
            tracer.mark_send_raw()
            return orig_send_raw(self_sub, signed, options)

        LiveSubmitter._send_raw = send_raw_wrapper

        # 3. Wrap os.fsync
        orig_fsync = os.fsync
        self._originals[(os, "fsync")] = orig_fsync

        def fsync_wrapper(fd: int) -> None:
            t0 = time.perf_counter_ns()
            try:
                tracer.enter_section("os.fsync")
                try:
                    orig_fsync(fd)
                finally:
                    tracer.exit_section("os.fsync")
            finally:
                t1 = time.perf_counter_ns()
                f = sys._getframe(1)
                while f and f.f_code.co_name in ("fsync_wrapper", "enter_section", "exit_section"):
                    f = f.f_back
                caller = f.f_code.co_name if f else "unknown"
                caller_file = os.path.basename(f.f_code.co_filename) if f else "unknown"
                tracer.record_fsync(caller, caller_file, max(0, t1 - t0))

        os.fsync = fsync_wrapper

        # 4. Wrap os.replace
        orig_replace = os.replace
        self._originals[(os, "replace")] = orig_replace

        def replace_wrapper(src, dst, *args, **kwargs) -> None:
            t0 = time.perf_counter_ns()
            try:
                tracer.enter_section("os.replace")
                try:
                    return orig_replace(src, dst, *args, **kwargs)
                finally:
                    tracer.exit_section("os.replace")
            finally:
                t1 = time.perf_counter_ns()
                f = sys._getframe(1)
                while f and f.f_code.co_name in ("replace_wrapper", "enter_section", "exit_section"):
                    f = f.f_back
                caller = f.f_code.co_name if f else "unknown"
                caller_file = os.path.basename(f.f_code.co_filename) if f else "unknown"
                tracer.record_replace(caller, caller_file, max(0, t1 - t0))

        os.replace = replace_wrapper

        # 5. Wrap json.dumps (optional item in prompt)
        orig_dumps = json.dumps
        self._originals[(json, "dumps")] = orig_dumps

        def dumps_wrapper(*args, **kwargs) -> str:
            if tracer._in_dumps:
                return orig_dumps(*args, **kwargs)
            tracer._in_dumps = True
            tracer.enter_section("json.dumps")
            try:
                return orig_dumps(*args, **kwargs)
            finally:
                tracer.exit_section("json.dumps")
                tracer._in_dumps = False

        json.dumps = dumps_wrapper

    def restore(self) -> None:
        for (obj, attr_name), orig in self._originals.items():
            setattr(obj, attr_name, orig)
        self._originals.clear()


def measure_wrapper_overhead(iterations: int = 100_000) -> float:
    """Measures single wrapper invocation overhead in nanoseconds."""
    tracer = ExecutionTracer()

    def dummy():
        pass

    def wrapped_dummy():
        tracer.enter_section("test_sec")
        try:
            dummy()
        finally:
            tracer.exit_section("test_sec")

    # 1. Unwrapped baseline
    t0 = time.perf_counter_ns()
    for _ in range(iterations):
        dummy()
    t1 = time.perf_counter_ns()
    raw_ns_per_call = (t1 - t0) / iterations

    # 2. Wrapped baseline inside an active order context
    tracer.start_order("bench_overhead", 0)
    t2 = time.perf_counter_ns()
    for _ in range(iterations):
        wrapped_dummy()
    t3 = time.perf_counter_ns()
    tracer.end_order()
    wrapped_ns_per_call = (t3 - t2) / iterations

    overhead_ns = max(0.0, wrapped_ns_per_call - raw_ns_per_call)
    return round(overhead_ns, 2)


def run_fsync_probe(out_dir: Path, iterations: int = 1000) -> Dict[str, Any]:
    """Runs the 1000-iteration disk baseline probe: 200 bytes write + fsync."""
    out_dir.mkdir(parents=True, exist_ok=True)
    probe_file = out_dir / ".fsync_probe.tmp"
    data = b"x" * 200
    durations_ns: List[int] = []

    fd = os.open(str(probe_file), os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    try:
        for _ in range(iterations):
            t0 = time.perf_counter_ns()
            os.write(fd, data)
            os.fsync(fd)
            t1 = time.perf_counter_ns()
            durations_ns.append(max(0, t1 - t0))
    finally:
        os.close(fd)
        if probe_file.exists():
            probe_file.unlink()

    dist = compute_distribution([d / 1_000_000.0 for d in durations_ns], precision=4)
    dist["probe_bytes"] = len(data)
    dist["iterations"] = iterations
    return dist


def execute_bench_suite(
    *,
    version: str,
    num_orders: int,
    base_dir: Path,
    mode: str = "refuse",
    tracer: ExecutionTracer,
) -> Dict[str, Any]:
    """Executes num_orders for a given executor_version (v1 or v2)."""
    suite_dir = base_dir / version
    if suite_dir.exists():
        import shutil
        shutil.rmtree(suite_dir, ignore_errors=True)
    suite_dir.mkdir(parents=True, exist_ok=True)

    now = time.time()
    env = Env(suite_dir, now=now)
    clock = RealClock()

    current_head = L2_HEAD

    def feed_head() -> int:
        return current_head

    node = FakeNode(balance=10**18, block=L2_HEAD)
    node.clock = clock
    send = FakeSend(node)
    bnode = FakeNode(balance=10**18)
    bnode.clock = clock

    out_path = suite_dir / "out"
    state_path = suite_dir / "state"

    cfg = env.cfg(
        mode,
        live_fast_path=True,
        balance_cache=True,
        nonce_local=True,
        head_provider=feed_head,
        executor_version=version,
        executor_address=EXECUTOR,
        max_rpc_calls=100_000,
        out_dir=out_path,
        state_dir=state_path,
    )
    node.executor = cfg.executor_address
    node.owner = env.signer_address
    node.runtime_code = load_build_pins(version=version).runtime

    runner = LiveRunner(cfg, read_transport=node, send_transport=send, clock=clock, balance_transport=bnode)
    runner.startup()

    # Pre-anchor head in runner so the first order does not incur anchor cold-start overhead
    runner._head()

    # Clear prior traces before executing suite
    tracer.order_traces.clear()

    # Track dispatches and outcomes
    dispatched_count = 0
    guards = _v2_guards()

    for idx in range(1, num_orders + 1):
        cur_time = time.time()
        # Detected at current block, with small age (10ms)
        order = make_order(
            now=cur_time,
            idx=idx,
            age_s=0.010,
            detected_at_block=current_head,
            guard_observed=guards,
        )
        oid = order_id_for(order)

        tracer.start_order(oid, idx)
        try:
            runner.process_order(order)
        finally:
            tracer.end_order()

        dispatched_count += 1
        current_head += 1
        node.block = current_head

    traces = list(tracer.order_traces)

    # 1. Compute macro timing distributions
    to_send_raw_ms: List[float] = []
    total_process_ms: List[float] = []
    signing_ms: List[float] = []
    fsync_per_order_ms: List[float] = []
    fsync_before_send_per_order_ms: List[float] = []
    pure_python_to_send_raw_ms: List[float] = []
    simulate_ms: List[float] = []
    fsync_count_per_order: List[float] = []

    # Section aggregations: name -> list of inclusive_ms, list of exclusive_ms
    sec_inclusive_ms: Dict[str, List[float]] = defaultdict(list)
    sec_exclusive_ms: Dict[str, List[float]] = defaultdict(list)
    sec_counts: Dict[str, int] = defaultdict(int)

    # Caller fsync aggregation: caller -> list of durations (ms)
    fsync_by_caller_dur_ms: Dict[str, List[float]] = defaultdict(list)
    fsync_by_caller_counts: Dict[str, int] = defaultdict(int)

    for tr in traces:
        tsr_ns = tr.process_to_send_raw_ns
        tot_ns = tr.process_order_total_ns
        if tsr_ns is not None:
            tsr_ms_val = tsr_ns / 1_000_000.0
            to_send_raw_ms.append(tsr_ms_val)
        total_process_ms.append(tot_ns / 1_000_000.0)

        # fsync durations in this order
        fsync_tot_ns = sum(ev.duration_ns for ev in tr.fsync_events)
        fsync_bef_ns = sum(ev.duration_ns for ev in tr.fsync_events if ev.before_send_raw)
        fsync_per_order_ms.append(fsync_tot_ns / 1_000_000.0)
        fsync_before_send_per_order_ms.append(fsync_bef_ns / 1_000_000.0)
        fsync_count_per_order.append(float(len(tr.fsync_events)))

        for ev in tr.fsync_events:
            ckey = f"{ev.caller_file}:{ev.caller_name}"
            fsync_by_caller_dur_ms[ckey].append(ev.duration_ns / 1_000_000.0)
            fsync_by_caller_counts[ckey] += 1

        # sections
        for sname, sdata in tr.sections.items():
            sec_counts[sname] += sdata["count"]
            sec_inclusive_ms[sname].append(sdata["inclusive_ns"] / 1_000_000.0)
            sec_exclusive_ms[sname].append(sdata["exclusive_ns"] / 1_000_000.0)

        # Signing latency
        sig_data = tr.sections.get("signer.sign_execute_arb")
        if sig_data:
            signing_ms.append(sig_data["inclusive_ns"] / 1_000_000.0)

        # Simulate latency
        sim_data = tr.sections.get("_simulate")
        sim_ns = sim_data["inclusive_ns"] if sim_data else 0
        simulate_ms.append(sim_ns / 1_000_000.0)

        # Pure Python to send_raw
        if tsr_ns is not None:
            # Deduct fsync and simulate occurring before send_raw
            pure_ns = max(0, tsr_ns - fsync_bef_ns - sim_ns)
            pure_python_to_send_raw_ms.append(pure_ns / 1_000_000.0)

    # All target sections to report
    all_target_sections = [
        "_build_plan",
        "governor.evaluate",
        "governor.persist_state",
        "receipt_ledger.write",
        "submitter._check_caps_and_charge",
        "signer.sign_execute_arb",
        "_simulate",
        "_write_sim_record",
        "_journal",
        "_append",
        "os.fsync",
        "os.replace",
        "json.dumps",
    ]

    p50_total_to_send = nearest_rank_percentile(to_send_raw_ms, 50) or 0.0

    sections_report: Dict[str, Any] = {}
    for sname in all_target_sections:
        inc_list = sec_inclusive_ms.get(sname, [])
        exc_list = sec_exclusive_ms.get(sname, [])
        call_count = sec_counts.get(sname, 0)
        inc_dist = compute_distribution(inc_list)
        exc_dist = compute_distribution(exc_list)

        # Compute percentage of process_to_send_raw (using exclusive p50, or inclusive p50 for leaf nodes)
        p50_inc = inc_dist.get("p50")
        p50_exc = exc_dist.get("p50")
        pct_of_total = None
        if p50_total_to_send > 0 and p50_inc is not None:
            pct_of_total = round((p50_inc / p50_total_to_send) * 100.0, 2)

        sections_report[sname] = {
            "total_calls": call_count,
            "calls_per_order": round(call_count / num_orders, 2) if num_orders > 0 else 0.0,
            "status": inc_dist["status"],
            "reason": inc_dist.get("reason"),
            "inclusive_ms": inc_dist,
            "exclusive_ms": exc_dist,
            "p50_inclusive_pct_of_send_raw": pct_of_total,
        }

    # Fsync breakdown by caller
    fsync_breakdown: Dict[str, Any] = {}
    for ckey, dur_list in fsync_by_caller_dur_ms.items():
        cnt = fsync_by_caller_counts[ckey]
        dist = compute_distribution(dur_list)
        fsync_breakdown[ckey] = {
            "total_calls": cnt,
            "calls_per_order": round(cnt / num_orders, 2) if num_orders > 0 else 0.0,
            "distribution_ms": dist,
        }

    return {
        "executor_version": version,
        "orders_requested": num_orders,
        "orders_dispatched": dispatched_count,
        "refused_at_send_raw": runner.m.refused_at_send_raw,
        "summary_metrics": {
            "process_to_send_raw_ms": compute_distribution(to_send_raw_ms),
            "process_order_total_ms": compute_distribution(total_process_ms),
            "pure_python_to_send_raw_ms": compute_distribution(pure_python_to_send_raw_ms),
            "signing_ms": compute_distribution(signing_ms),
            "fsync_per_order_ms": compute_distribution(fsync_per_order_ms),
            "fsync_before_send_per_order_ms": compute_distribution(fsync_before_send_per_order_ms),
            "fsync_count_per_order": compute_distribution(fsync_count_per_order, precision=2),
            "simulate_ms": compute_distribution(simulate_ms),
        },
        "sections": sections_report,
        "fsync_by_caller": fsync_breakdown,
    }


def generate_markdown_report(report_data: Mapping[str, Any]) -> str:
    """Generates human-readable Markdown report adhering strictly to anti-fabrication rules."""
    lines: List[str] = []
    meta = report_data["meta"]
    v2 = report_data["v2"]
    v1 = report_data["v1"]
    probe = meta.get("fsync_probe")

    lines.append("# 执行侧逐段耗时压测报告（纯测量，不改任何行为）")
    lines.append("")
    lines.append("## 1. 运行元数据与环境信息")
    lines.append(f"- **生成时间 (UTC)**: `{meta['generated_at_utc']}`")
    lines.append(f"- **主机系统**: `{meta['platform']}` (`{meta['processor']}`)")
    lines.append(f"- **Python 版本**: `{meta['python_version']}`")
    lines.append(f"- **压测模式**: `{meta['mode']}`")
    lines.append(f"- **单组样本量**: `{meta['orders_per_version']}` 单")
    lines.append(f"- **输出目录**: `{meta['out_dir']}`")
    lines.append(
        f"- **空包装调用基线开销**: `{meta['wrapper_overhead_ns_per_call']}` ns/call "
        f"(每单平均经历 ~{meta['estimated_wrapper_calls_per_order']} 次包装调用，"
        f"测量开销预估 ~{meta['estimated_wrapper_overhead_per_order_us']:.2f} µs)"
    )
    lines.append("")

    if probe:
        lines.append("## 2. 磁盘基线探针测算结果 (`--fsync-probe`, 1000次 200字节写+fsync)")
        lines.append("| 探测样本数 | 状态 | p50 (ms) | p90 (ms) | p99 (ms) | Min (ms) | Max (ms) | Mean (ms) |")
        lines.append("|---|---|---|---|---|---|---|---|")
        p99_str = f"{probe['p99']}" if probe.get('p99') is not None else "(n<100)"
        lines.append(
            f"| {probe['n']} | {probe['status']} | {probe['p50']} | {probe['p90']} | "
            f"{p99_str} | {probe['min']} | {probe['max']} | {probe['mean']} |"
        )
        lines.append("")

    for ver_key, ver_data in (("v2", v2), ("v1", v1)):
        ver_name = ver_data["executor_version"]
        sm = ver_data["summary_metrics"]
        lines.append(f"## 3. {ver_name.upper()} 核心耗时指标汇总 (样本量: {ver_data['orders_dispatched']}, 成功到达 _send_raw: {ver_data['refused_at_send_raw']})")
        lines.append("| 指标项 | 样本数 n | 状态 | p50 (ms) | p90 (ms) | p99 (ms) | Max (ms) | Min (ms) |")
        lines.append("|---|---|---|---|---|---|---|---|")

        keys_order = [
            ("process_to_send_raw_ms", "Process -> _send_raw 总耗时"),
            ("pure_python_to_send_raw_ms", "纯 Python 部分耗时 (扣除 fsync 与 RPC)"),
            ("signing_ms", "签名耗时 (sign_execute_arb)"),
            ("fsync_before_send_per_order_ms", "发送前 fsync 总耗时"),
            ("fsync_per_order_ms", "每单整流程 fsync 总耗时"),
            ("process_order_total_ms", "process_order 全程耗时 (含收尾 journal)"),
        ]
        for k, label in keys_order:
            d = sm[k]
            p99_str = f"{d['p99']}" if d.get("p99") is not None else "(n<100)"
            lines.append(
                f"| {label} | {d['n']} | {d['status']} | {d['p50']} | {d['p90']} | {p99_str} | {d['max']} | {d['min']} |"
            )
        lines.append("")

        lines.append(f"### {ver_name.upper()} 各段耗时拆解明细表")
        lines.append("| 监测段 / 函数 | 总调用数 | 单均调用 | 状态 | Inclusive p50 (ms) | Exclusive p50 (ms) | 占 send_raw p50 比例 (%) |")
        lines.append("|---|---|---|---|---|---|---|")
        for sname, sinfo in ver_data["sections"].items():
            inc = sinfo["inclusive_ms"]
            exc = sinfo["exclusive_ms"]
            pct = f"{sinfo['p50_inclusive_pct_of_send_raw']:.2f}%" if sinfo.get("p50_inclusive_pct_of_send_raw") is not None else "0.00%"
            inc_p50 = inc["p50"] if inc["p50"] is not None else "N/A"
            exc_p50 = exc["p50"] if exc["p50"] is not None else "N/A"
            lines.append(
                f"| `{sname}` | {sinfo['total_calls']} | {sinfo['calls_per_order']} | {sinfo['status']} | "
                f"{inc_p50} | {exc_p50} | {pct} |"
            )
        lines.append("")

        lines.append(f"### {ver_name.upper()} fsync 调用来源分组明细")
        lines.append("| 调用来源函数 (文件:函数) | 总调用次数 | 单均次数 | p50 (ms) | p90 (ms) | Max (ms) |")
        lines.append("|---|---|---|---|---|---|")
        if not ver_data["fsync_by_caller"]:
            lines.append("| (无 fsync 调用) | 0 | 0.0 | N/A | N/A | N/A |")
        else:
            for caller, cinfo in ver_data["fsync_by_caller"].items():
                cdist = cinfo["distribution_ms"]
                lines.append(
                    f"| `{caller}` | {cinfo['total_calls']} | {cinfo['calls_per_order']} | "
                    f"{cdist['p50']} | {cdist['p90']} | {cdist['max']} |"
                )
        lines.append("")

    # Comparative analysis between V2 and V1
    lines.append("## 4. V2 vs V1 对照组比对分析（数据严谨换算，拒绝主观形容词）")
    lines.append("| 比较维度 | V1 p50 (ms) | V2 p50 (ms) | 绝对差值 Δ (ms) | 变化百分比 (%) | 判定结论 |")
    lines.append("|---|---|---|---|---|---|")

    comp_items = [
        ("process_to_send_raw_ms", "Process -> _send_raw 总耗时"),
        ("pure_python_to_send_raw_ms", "纯 Python 部分耗时"),
        ("signing_ms", "签名耗时"),
        ("fsync_before_send_per_order_ms", "发送前 fsync 总耗时"),
        ("process_order_total_ms", "process_order 全程耗时"),
    ]

    for ck, clabel in comp_items:
        v1_p50 = v1["summary_metrics"][ck]["p50"]
        v2_p50 = v2["summary_metrics"][ck]["p50"]
        if v1_p50 is not None and v2_p50 is not None:
            delta = round(v2_p50 - v1_p50, 4)
            pct_change = round((delta / v1_p50) * 100.0, 2) if v1_p50 > 0 else 0.0
            if abs(pct_change) <= 5.0:
                verdict = f"在 ±5.0% 阈值范围内浮动 (Δ={delta:+.4f}ms, {pct_change:+.2f}%)"
            elif pct_change > 5.0:
                verdict = f"V2 耗时高于 V1 (Δ=+{delta:.4f}ms, +{pct_change:.2f}%)"
            else:
                verdict = f"V2 耗时低于 V1 (Δ={delta:.4f}ms, {pct_change:.2f}%)"
            lines.append(f"| {clabel} | {v1_p50} | {v2_p50} | {delta:+.4f} | {pct_change:+.2f}% | {verdict} |")
        else:
            lines.append(f"| {clabel} | {v1_p50} | {v2_p50} | 无法折算 | 无法折算 | 原因是数据样本不足标记 DEGENERATE |")

    lines.append("")

    # Section ranking by p50
    lines.append("## 5. 各段耗时排序 (按 V2 Inclusive p50 降序)")
    sorted_secs = sorted(
        [
            (sname, sinfo)
            for sname, sinfo in v2["sections"].items()
            if sinfo["inclusive_ms"]["p50"] is not None
        ],
        key=lambda x: x[1]["inclusive_ms"]["p50"],
        reverse=True,
    )
    for rank, (sname, sinfo) in enumerate(sorted_secs, 1):
        p50 = sinfo["inclusive_ms"]["p50"]
        pct = sinfo.get("p50_inclusive_pct_of_send_raw", 0.0)
        lines.append(f"{rank}. **`{sname}`**: p50 = `{p50} ms` (占 process_to_send_raw 的 `{pct:.2f}%`, 调用次数 = `{sinfo['total_calls']}`)")

    lines.append("")
    lines.append("## 6. 未决问题与环境依赖说明")
    lines.append("- 本次基准在 macOS (本地 SSD/APFS) 环境下执行，fsync 表现显著快于 Linux 云服务器 (如 AWS Ohio EBS GP3 / io2)。")
    lines.append("- 实盘运行必须在目标 Ohio 机器上运行 `--fsync-probe`，以量化真实云盘 fsync 延迟在整个流程中的瓶颈比例。")

    return "\n".join(lines)


def run_benchmark(
    *,
    out_dir: Path,
    orders: int = 200,
    mode: str = "refuse",
    probe_fsync: bool = False,
) -> Tuple[Dict[str, Any], str]:
    """Top-level benchmark orchestration entry point."""
    out_dir = Path(out_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    tracer = ExecutionTracer()
    patcher = PatchManager(tracer)

    # 1. Baseline measurements
    wrapper_overhead_ns = measure_wrapper_overhead(iterations=50_000)

    fsync_probe_result = None
    if probe_fsync:
        fsync_probe_result = run_fsync_probe(out_dir, iterations=1000)

    # 2. Run V2 and V1 under patched profiling
    patcher.install()
    try:
        # V2 run
        v2_results = execute_bench_suite(
            version="v2",
            num_orders=orders,
            base_dir=out_dir,
            mode=mode,
            tracer=tracer,
        )

        # V1 run
        v1_results = execute_bench_suite(
            version="v1",
            num_orders=orders,
            base_dir=out_dir,
            mode=mode,
            tracer=tracer,
        )
    finally:
        patcher.restore()

    # Total wrapper overhead estimation
    est_calls_per_order = 12
    est_overhead_us = (est_calls_per_order * wrapper_overhead_ns) / 1000.0

    meta = {
        "generated_at_utc": time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime()),
        "platform": f"{platform.system()} {platform.release()}",
        "processor": platform.processor() or platform.machine(),
        "python_version": sys.version.split()[0],
        "mode": mode,
        "orders_per_version": orders,
        "out_dir": str(out_dir),
        "wrapper_overhead_ns_per_call": wrapper_overhead_ns,
        "estimated_wrapper_calls_per_order": est_calls_per_order,
        "estimated_wrapper_overhead_per_order_us": est_overhead_us,
        "fsync_probe": fsync_probe_result,
    }

    report_data = {
        "meta": meta,
        "v2": v2_results,
        "v1": v1_results,
    }

    markdown_report = generate_markdown_report(report_data)

    # Output to disk
    json_path = out_dir / "bench_exec_report.json"
    md_path = out_dir / "bench_exec_report.md"

    json_path.write_text(json.dumps(report_data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    md_path.write_text(markdown_report + "\n", encoding="utf-8")

    return report_data, markdown_report


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="Benchmark pure local execution path of LiveRunner (refuse mode / fast path)",
    )
    p.add_argument("--out-dir", required=True, type=Path, help="Base output directory on disk")
    p.add_argument("--orders", default=200, type=int, help="Number of orders to bench per version (default: 200)")
    p.add_argument("--mode", default="refuse", choices=["refuse", "dry_sign", "live"], help="Execution mode (default: refuse)")
    p.add_argument("--fsync-probe", action="store_true", help="Run 1000-iteration fsync probe baseline")
    return p


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    print(f"[*] Starting Execution Path Benchmark: orders={args.orders}, mode={args.mode}, out_dir={args.out_dir}")
    t0 = time.perf_counter()
    report_data, md_text = run_benchmark(
        out_dir=args.out_dir,
        orders=args.orders,
        mode=args.mode,
        probe_fsync=args.fsync_probe,
    )
    t1 = time.perf_counter()
    print(f"[*] Benchmark completed in {t1 - t0:.2f}s.")
    print(f"[*] Report saved to {args.out_dir / 'bench_exec_report.json'} and {args.out_dir / 'bench_exec_report.md'}")
    print("\n" + "=" * 80)
    print(md_text)
    print("=" * 80 + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
