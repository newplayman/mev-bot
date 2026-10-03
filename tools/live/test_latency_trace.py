#!/usr/bin/env python3
"""tools/live/test_latency_trace.py -- Validation test suite for latency trace instrumentation,

GIL parameter validation/scheduling, and offline analyzer script.
"""
from __future__ import annotations

import argparse
import json
import math
import sys
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional
from unittest import mock

import pytest

import tools.live.analyze_latency_trace as analyzer
import tools.live.engine as E
import tools.live.latency_trace as latency_trace
import tools.live.live_runner as lr
import tools.live.live_submitter as ls
from tools.live._live_run_test_support import (
    ETH_USD, EXECUTOR, L2_HEAD, NOW, POOL_A, POOL_B, Env, FakeNode, FakeSend, make_order,
)
from tools.live.test_engine import EE, mk_order, read_jsonl, timing, wait_for


@pytest.fixture(autouse=True)
def cleanup_hooks():
    yield
    latency_trace._unhook_fsync()


def test_gil_parameter_validation_and_sys_call(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    ee = EE(tmp_path, monkeypatch)

    # 1. Default None: sys.setswitchinterval not called
    mock_setswitch = mock.MagicMock()
    monkeypatch.setattr(sys, "setswitchinterval", mock_setswitch)
    args_def = ee.parse(mode="refuse")
    assert args_def.gil_switch_interval_s is None
    eng_def = ee.engine(mode="refuse")
    assert getattr(eng_def, "_gil_switch_interval_s", None) is None
    mock_setswitch.assert_not_called()
    summ_def = eng_def.summary()
    assert "gil_switch_interval_s" not in summ_def["engine"]
    eng_def.on_shutdown_begin()

    # 2. Valid range: 0.0005 calls sys.setswitchinterval(0.0005)
    mock_setswitch.reset_mock()
    eng_val = ee.engine(mode="refuse", gil_switch_interval_s=0.0005)
    mock_setswitch.assert_called_once_with(0.0005)
    assert eng_val._gil_switch_interval_s == 0.0005
    summ_val = eng_val.summary()
    assert summ_val["engine"]["gil_switch_interval_s"] == 0.0005
    eng_val.on_shutdown_begin()

    # 3. Invalid range (< 0.0001): ConfigError
    with pytest.raises(lr.ConfigError, match="--gil-switch-interval-s must be between 0.0001 and 0.005"):
        ee.engine(mode="refuse", gil_switch_interval_s=0.00005)

    # 4. Invalid range (> 0.005): ConfigError
    with pytest.raises(lr.ConfigError, match="--gil-switch-interval-s must be between 0.0001 and 0.005"):
        ee.engine(mode="refuse", gil_switch_interval_s=0.01)


def test_latency_trace_off_does_not_create_file_or_call_wrappers(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    ee = EE(tmp_path, monkeypatch)

    # 1. Mock install to assert Engine.__init__ never calls install when off (kills M02)
    orig_install = latency_trace.install
    mock_install = mock.MagicMock(wraps=orig_install)
    monkeypatch.setattr(latency_trace, "install", mock_install)

    eng = ee.engine(mode="refuse", latency_trace="off")
    assert eng._trace is None
    assert latency_trace._ACTIVE_TRACE is None
    assert latency_trace._FSYNC_HOOKED is False
    mock_install.assert_not_called()

    # 2. Directly calling install with off flag must return None and do nothing (kills M01)
    monkeypatch.setattr(latency_trace, "install", orig_install)
    res = orig_install(eng)
    assert res is None
    assert latency_trace._ACTIVE_TRACE is None
    assert latency_trace._FSYNC_HOOKED is False

    trace_file = eng.runner.out_dir / "latency_trace.jsonl"
    assert not trace_file.exists()

    # Process an order
    eng.start_executor()
    o = mk_order(1)
    eng.on_order(o, timing())
    wait_for(lambda: eng.runner.m.orders_processed >= 1, what="order processed")

    # Still no trace file created
    assert not trace_file.exists()

    summ = eng.summary()
    assert "latency_trace" not in summ

    eng.on_shutdown_begin()
    assert not trace_file.exists()


def test_latency_trace_on_writes_fields_and_monotonic_order(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    ee = EE(tmp_path, monkeypatch)
    eng = ee.live("window", latency_trace="on")
    assert eng._trace is not None
    assert latency_trace._FSYNC_HOOKED is True

    # Check inspect signature preservation on wrapped method
    assert ls._accepts_kw(eng.runner.governor.evaluate, "eoa_balance_wei") is True

    # Hook inner transport post to verify mark_send_start was called before post (kills M04)
    sub = getattr(eng.runner.submitter, "_sub", eng.runner.submitter)
    inner_transport = sub._send_transport._inner
    orig_post = inner_transport.post
    post_sampled_times: List[int] = []

    def wrapped_post(payload: Any) -> Any:
        t_inside = time.monotonic_ns()
        curr_oid = getattr(latency_trace._tls, "current_order_id", None)
        assert curr_oid is not None
        rec = eng._trace._get_or_create(curr_oid)
        assert rec.get("send_start_mono_ns") is not None, "send_start must be recorded BEFORE post() runs"
        post_sampled_times.append(t_inside)
        return orig_post(payload)

    monkeypatch.setattr(inner_transport, "post", wrapped_post)

    trace_file = eng.runner.out_dir / "latency_trace.jsonl"

    # Send 2 orders
    from tools.live.test_engine import run_one
    run_one(eng, mk_order(1))
    run_one(eng, mk_order(2))

    eng.runner.finish()

    assert trace_file.is_file()
    lines = [json.loads(line) for line in trace_file.read_text().splitlines() if line.strip()]

    # Exactly 2 lines (one line per order)
    assert len(lines) == 2, f"Expected 2 lines, got {len(lines)}"
    assert len(post_sampled_times) == 2

    # Validate each line
    for idx, row in enumerate(lines):
        assert "order_id" in row and row["order_id"]
        assert "quote_block" in row and isinstance(row["quote_block"], int)
        assert "signal_log_arrival" in row and row["signal_log_arrival"]["mono_ns"] > 0
        assert "order_built" in row and row["order_built"]["mono_ns"] > 0
        assert "dequeued" in row and row["dequeued"]["mono_ns"] > 0
        assert "head_reads" in row and isinstance(row["head_reads"], list)
        assert "governor_reserves" in row and isinstance(row["governor_reserves"], list)
        assert "signing" in row and row["signing"] is not None
        assert "fsync" in row and row["fsync"]["count"] >= 0
        assert "send_raw" in row and row["send_raw"] is not None
        assert "cpu_time" in row and "thread_time_deq_s" in row["cpu_time"]

        # Monotonic ordering assertion: order_built <= dequeued <= send_start <= send_return
        t_built = row["order_built"]["mono_ns"]
        t_deq = row["dequeued"]["mono_ns"]
        t_send_start = row["send_raw"]["start_mono_ns"]
        t_send_return = row["send_raw"]["return_mono_ns"]
        t_inside_post = post_sampled_times[idx]

        assert t_built <= t_deq, f"order_built ({t_built}) > dequeued ({t_deq})"
        assert t_deq <= t_send_start, f"dequeued ({t_deq}) > send_start ({t_send_start})"
        assert t_send_start <= t_inside_post <= t_send_return, f"send_start ({t_send_start}) <= post ({t_inside_post}) <= send_return ({t_send_return})"

        # Wall clock timestamps present
        assert row["send_raw"]["start_utc"] > 0
        assert row["send_raw"]["return_utc"] >= row["send_raw"]["start_utc"]

    # new_connection on fake transport: order 1 is True, order 2 is False
    assert lines[0]["send_raw"]["new_connection"] is True
    assert lines[1]["send_raw"]["new_connection"] is False

    # Summary section validation
    summ = eng.summary()
    assert "latency_trace" in summ
    assert summ["latency_trace"]["enabled"] is True
    assert summ["latency_trace"]["orders_traced"] == 2
    assert summ["latency_trace"]["write_errors"] == 0
    assert summ["latency_trace"]["trace_file"] == str(trace_file)


def test_latency_trace_write_error_handling(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    ee = EE(tmp_path, monkeypatch)
    eng = ee.engine(mode="refuse", latency_trace="on")
    assert eng._trace is not None

    # 1. Directly verify _write_line swallows exception and increments write_errors instead of raising (kills M03)
    with mock.patch("builtins.open", side_effect=OSError("Simulated disk error")):
        eng._trace._write_line({"order_id": "test_err"})
    assert eng._trace.write_errors >= 1

    # 2. Verify order processing survives disk write errors during live execution
    def failing_write(data):
        raise OSError("Simulated disk error")

    monkeypatch.setattr(eng._trace, "_write_line", failing_write)

    eng.start_executor()
    o1 = mk_order(1)
    eng.on_order(o1, timing())
    wait_for(lambda: eng.runner.m.orders_processed >= 1, what="order processed despite write failure")

    eng.on_shutdown_begin()

    # The order still processed and transaction flow was unaffected
    assert eng.runner.m.orders_processed == 1
    # write_errors counter incremented
    assert eng._trace.write_errors >= 1

    summ = eng.summary()
    assert summ["latency_trace"]["write_errors"] >= 1


def test_analyze_latency_trace_fixture(tmp_path: Path):
    run_dir = tmp_path / "run1"
    run_dir.mkdir()
    trace_path = run_dir / "latency_trace.jsonl"
    block_arr_path = run_dir / "block_arrivals.jsonl"
    ro_path = run_dir / "runner_orders.jsonl"

    # 1. Generate 25 records to test n >= 20 (OK status)
    t0_base = 1000000000
    utc_base = 1790000000.0

    lines = []
    block_lines = []
    ro_lines = []

    for i in range(25):
        oid = f"0xorder_{i}"
        qb = 100 + i
        mined = qb + 2

        # Block arrival for qb
        qb_feed_arrival = utc_base + i * 0.1
        block_lines.append(json.dumps({"source": "block_clock", "block_number": qb, "arrival_wall_utc": qb_feed_arrival}))

        # Order trace
        built = t0_base + 5_000_000 + i * 1_000_000
        deq = built + 10_000_000
        send_start = deq + 30_000_000
        send_return = send_start + 100_000_000

        send_start_utc = qb_feed_arrival + 0.075 + (i * 0.001)

        row = {
            "order_id": oid,
            "quote_block": qb,
            "signal_log_arrival": {"mono_ns": t0_base, "utc": utc_base},
            "order_built": {"mono_ns": built, "utc": utc_base + 0.005},
            "dequeued": {"mono_ns": deq, "utc": utc_base + 0.015},
            "head_reads": [{"start_mono_ns": deq + 1, "end_mono_ns": deq + 10, "duration_ms": 9.0}],
            "governor_reserves": [{"start_mono_ns": deq + 11, "end_mono_ns": deq + 15, "duration_ms": 4.0}],
            "signing": {"start_mono_ns": deq + 16, "end_mono_ns": deq + 18, "duration_ms": 2.0},
            "fsync": {"count": 8, "total_ms": 24.0, "calls": []},
            "send_raw": {
                "start_mono_ns": send_start,
                "start_utc": send_start_utc,
                "return_mono_ns": send_return,
                "return_utc": send_start_utc + 0.100,
                "duration_ms": 100.0,
                "new_connection": (i == 0),
                "tx_hash": f"0xtx_{i}",
                "http_status": 200,
            },
            "cpu_time": {"thread_time_deq_s": 0.01, "thread_time_end_s": 0.02, "total_cpu_time_ms": 10.0},
            "feed_head_at_send": qb,
        }
        lines.append(json.dumps(row))
        ro_lines.append(json.dumps({"order_id": oid, "outcome": "settled", "block_number": mined, "tx_hash": f"0xtx_{i}"}))

    trace_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    block_arr_path.write_text("\n".join(block_lines) + "\n", encoding="utf-8")
    ro_path.write_text("\n".join(ro_lines) + "\n", encoding="utf-8")

    out_md = tmp_path / "report_25.md"
    assert analyzer.analyze(run_dir, out_md) == 0
    assert out_md.is_file()
    content = out_md.read_text(encoding="utf-8")
    assert "OK (n >= 20)" in content
    assert "| `send_raw_duration` | OK | 25 | 100.0 |" in content
    assert "| +2 | 25 |" in content

    # 2. Test n < 20 (DEGENERATE status)
    run_deg = tmp_path / "run_deg"
    run_deg.mkdir()
    (run_deg / "latency_trace.jsonl").write_text("\n".join(lines[:5]) + "\n", encoding="utf-8")
    (run_deg / "block_arrivals.jsonl").write_text("\n".join(block_lines[:5]) + "\n", encoding="utf-8")

    out_deg_md = tmp_path / "report_deg.md"
    assert analyzer.analyze(run_deg, out_deg_md) == 0
    deg_content = out_deg_md.read_text(encoding="utf-8")
    assert "DEGENERATE (n < 20)" in deg_content
    assert "| `send_raw_duration` | DEGENERATE | 5 |" in deg_content
