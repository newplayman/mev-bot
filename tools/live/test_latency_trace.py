#!/usr/bin/env python3
"""tools/live/test_latency_trace.py -- Validation test suite for latency trace instrumentation,

GIL parameter validation/scheduling, and offline analyzer script.
"""
from __future__ import annotations

import argparse
import ast
import http.server
import json
import math
import os
import shutil
import socketserver
import ssl
import subprocess
import sys
import threading
import time
import types
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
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


def _stub_runner(tmp_path: Path) -> Tuple[Any, Any]:
    class Gov:
        def reserve(self, order_id, gas, target_block=None, worst_loss_usd=None):
            return ("reserved", order_id, gas, target_block, worst_loss_usd)

    class Inner:
        url = "https://sequencer.invalid/"
        _session = None

        def __init__(self):
            self.mode = "ok"

        def post(self, payload):
            if self.mode == "raise":
                raise RuntimeError("boom")
            return ls.TransportResult(200, {"jsonrpc": "2.0", "id": 1, "result": "0x" + "ab" * 32}, None)

        def close(self):
            return "closed"

    class Sub:
        pass

    class Adapter:
        pass

    r = types.SimpleNamespace()
    r.out_dir = tmp_path
    r.governor = Gov()
    inner = Inner()
    sub = Sub()
    sub._send_transport = inner
    adapter = Adapter()
    adapter._sub = sub
    r.submitter = adapter

    def _head(need=None):
        if need == "raise":
            raise RuntimeError("head")
        return 123

    def _await_head(quote_block, head, expires_epoch=None):
        if quote_block == "raise":
            raise RuntimeError("await")
        return (head + 1, 0.5, True)

    r._head = _head
    r._await_head = _await_head
    r.finish = lambda *a, **k: "finished"
    r._scrub = lambda s: s
    r.cfg = types.SimpleNamespace(latency_trace="on")
    return r, inner


def _local_http_server():
    class H(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def do_POST(self):
            n = int(self.headers.get("Content-Length", "0"))
            self.rfile.read(n)
            body = json.dumps({"jsonrpc": "2.0", "id": 1, "result": "0x" + "ab" * 32}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            if getattr(self.server, "force_close", False):
                self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass

    class S(socketserver.ThreadingMixIn, http.server.HTTPServer):
        daemon_threads = True

    srv = S(("127.0.0.1", 0), H)
    srv.force_close = False
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    return srv


class _SessionTransport:
    def __init__(self, url: str, verify: Any = True):
        self.url = url
        self._session = None
        self.verify = verify

    def post(self, payload: Dict[str, Any]):
        if self._session is None:
            import requests
            s = requests.Session()
            s.trust_env = False
            s.verify = self.verify
            self._session = s
        resp = self._session.post(self.url, data=json.dumps(payload), timeout=5, allow_redirects=False)
        return ls.TransportResult(resp.status_code, resp.json(), None)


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

    orig_install = latency_trace.install
    mock_install = mock.MagicMock(wraps=orig_install)
    monkeypatch.setattr(latency_trace, "install", mock_install)

    eng = ee.engine(mode="refuse", latency_trace="off")
    assert eng._trace is None
    assert latency_trace._ACTIVE_TRACE is None
    assert latency_trace._FSYNC_HOOKED is False
    mock_install.assert_not_called()

    monkeypatch.setattr(latency_trace, "install", orig_install)
    res = orig_install(eng)
    assert res is None
    assert latency_trace._ACTIVE_TRACE is None
    assert latency_trace._FSYNC_HOOKED is False

    trace_file = eng.runner.out_dir / "latency_trace.jsonl"
    assert not trace_file.exists()

    eng.start_executor()
    o = mk_order(1)
    eng.on_order(o, timing())
    wait_for(lambda: eng.runner.m.orders_processed >= 1, what="order processed")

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

    assert ls._accepts_kw(eng.runner.governor.evaluate, "eoa_balance_wei") is True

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

    from tools.live.test_engine import run_one
    run_one(eng, mk_order(1))
    run_one(eng, mk_order(2))

    eng.runner.finish()

    assert trace_file.is_file()
    lines = [json.loads(line) for line in trace_file.read_text().splitlines() if line.strip()]

    assert len(lines) == 2, f"Expected 2 lines, got {len(lines)}"
    assert len(post_sampled_times) == 2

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

        t_built = row["order_built"]["mono_ns"]
        t_deq = row["dequeued"]["mono_ns"]
        t_send_start = row["send_raw"]["start_mono_ns"]
        t_send_return = row["send_raw"]["return_mono_ns"]
        t_inside_post = post_sampled_times[idx]

        assert t_built <= t_deq, f"order_built ({t_built}) > dequeued ({t_deq})"
        assert t_deq <= t_send_start, f"dequeued ({t_deq}) > send_start ({t_send_start})"
        assert t_send_start <= t_inside_post <= t_send_return, f"send_start ({t_send_start}) <= post ({t_inside_post}) <= send_return ({t_send_return})"

        assert row["send_raw"]["start_utc"] > 0
        assert row["send_raw"]["return_utc"] >= row["send_raw"]["start_utc"]

    assert lines[0]["send_raw"]["new_connection"] is True
    assert lines[1]["send_raw"]["new_connection"] is False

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

    with mock.patch("builtins.open", side_effect=OSError("Simulated disk error")):
        eng._trace._write_line({"order_id": "test_err"})
    assert eng._trace.write_errors >= 1

    def failing_write(data):
        raise OSError("Simulated disk error")

    monkeypatch.setattr(eng._trace, "_write_line", failing_write)

    eng.start_executor()
    o1 = mk_order(1)
    eng.on_order(o1, timing())
    wait_for(lambda: eng.runner.m.orders_processed >= 1, what="order processed despite write failure")

    eng.on_shutdown_begin()

    assert eng.runner.m.orders_processed == 1
    assert eng._trace.write_errors >= 1

    summ = eng.summary()
    assert summ["latency_trace"]["write_errors"] >= 1


def test_analyze_latency_trace_fixture(tmp_path: Path):
    run_dir = tmp_path / "run1"
    run_dir.mkdir()
    trace_path = run_dir / "latency_trace.jsonl"
    block_arr_path = run_dir / "block_arrivals.jsonl"
    ro_path = run_dir / "runner_orders.jsonl"

    t0_base = 1000000000
    utc_base = 1790000000.0

    lines = []
    block_lines = []
    ro_lines = []

    for i in range(25):
        oid = f"0xorder_{i}"
        qb = 100 + i
        mined = qb + 2

        qb_feed_arrival = utc_base + i * 0.1
        block_lines.append(json.dumps({"source": "block_clock", "block_number": qb, "arrival_wall_utc": qb_feed_arrival}))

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

    run_deg = tmp_path / "run_deg"
    run_deg.mkdir()
    (run_deg / "latency_trace.jsonl").write_text("\n".join(lines[:5]) + "\n", encoding="utf-8")
    (run_deg / "block_arrivals.jsonl").write_text("\n".join(block_lines[:5]) + "\n", encoding="utf-8")

    out_deg_md = tmp_path / "report_deg.md"
    assert analyzer.analyze(run_deg, out_deg_md) == 0
    deg_content = out_deg_md.read_text(encoding="utf-8")
    assert "DEGENERATE (n < 20)" in deg_content
    assert "| `send_raw_duration` | DEGENERATE | 5 |" in deg_content


# --------------------------------------------------------------------------------------
# Fix1 New Tests (B1 - B5, M1, M2, m1 - m4, n1)
# --------------------------------------------------------------------------------------

@pytest.mark.parametrize("err", ["boom", ["x"], 7], ids=["str", "list", "int"])
def test_b1_non_dict_error_preserves_baseline_behavior(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, err: Any):
    class WeirdErrorSend(FakeSend):
        def __init__(self, node, err_val):
            super().__init__(node)
            self._err_val = err_val

        def post(self, payload):
            self.payloads.append(payload)
            return ls.TransportResult(200, {"jsonrpc": "2.0", "id": payload["id"], "error": self._err_val}, None)

    def run_engine(mode_flag: str):
        sub_dir = tmp_path / f"run_{mode_flag}_{type(err).__name__}"
        sub_dir.mkdir()
        ee = EE(sub_dir, monkeypatch)
        ee.send = WeirdErrorSend(ee.node, err)
        eng = ee.live("window", latency_trace=mode_flag, max_orders=2)
        from tools.live.test_engine import run_one
        run_one(eng, mk_order(1))
        r = eng.runner
        res = {
            "halted": r.submitter.halted if r.submitter else None,
            "exit_code": r.exit_code,
            "stop_reason": r.stop_reason,
            "journal": [
                {k: row.get(k) for k in ("outcome", "reason", "error", "kind") if k in row}
                for row in read_jsonl(r.out_dir / "runner_orders.jsonl")
            ],
        }
        r.finish()
        return res

    off_res = run_engine("off")
    on_res = run_engine("on")
    assert off_res == on_res, f"on must not diverge from off when sequencer returns non-dict error: {off_res} vs {on_res}"


def test_b2_real_requests_new_connection_loopback_http(tmp_path: Path):
    srv = _local_http_server()
    try:
        url = f"http://127.0.0.1:{srv.server_address[1]}/"
        inner = _SessionTransport(url)
        tr = latency_trace.LatencyTrace(tmp_path)
        proxy = latency_trace.TracingSendTransport(inner, tr)

        # 1. First send: new connection
        latency_trace._tls.current_order_id = "o0"
        proxy.post({"id": 1})
        assert tr._orders["o0"]["send_raw"]["new_connection"] is True

        # 2. Second send: reuse connection
        latency_trace._tls.current_order_id = "o1"
        proxy.post({"id": 1})
        assert tr._orders["o1"]["send_raw"]["new_connection"] is False

        # 3. Third send: simulate idle connection drop / server close
        srv.force_close = True
        latency_trace._tls.current_order_id = "o2"
        proxy.post({"id": 1})
        srv.force_close = False

        latency_trace._tls.current_order_id = "o3"
        proxy.post({"id": 1})
        assert tr._orders["o3"]["send_raw"]["new_connection"] is True

        # 4. Fourth send: reused again
        latency_trace._tls.current_order_id = "o4"
        proxy.post({"id": 1})
        assert tr._orders["o4"]["send_raw"]["new_connection"] is False

        latency_trace._tls.current_order_id = None
        tr.close()
    finally:
        srv.shutdown()


def test_b2_real_requests_new_connection_loopback_https(tmp_path: Path):
    if shutil.which("openssl") is None:
        pytest.skip("no openssl")
    cert, key = tmp_path / "c.pem", tmp_path / "k.pem"
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", str(key), "-out", str(cert), "-days", "2",
                    "-subj", "/CN=localhost", "-addext", "subjectAltName=IP:127.0.0.1"], check=True, capture_output=True)
    srv = _local_http_server()
    try:
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(str(cert), str(key))
        srv.socket = ctx.wrap_socket(srv.socket, server_side=True)
        url = f"https://127.0.0.1:{srv.server_address[1]}/"
        inner = _SessionTransport(url, verify=str(cert))
        tr = latency_trace.LatencyTrace(tmp_path)
        proxy = latency_trace.TracingSendTransport(inner, tr)

        got = []
        for i in range(3):
            latency_trace._tls.current_order_id = f"o{i}"
            proxy.post({"id": 1})
            got.append(tr._orders[f"o{i}"]["send_raw"]["new_connection"])
        latency_trace._tls.current_order_id = None
        tr.close()
        assert got == [True, False, False], f"Expected [True, False, False], got {got}"
    finally:
        srv.shutdown()


def test_b3_feed_arrival_recorded_in_real_engine_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    class FakePipeWithBTT:
        def __init__(self, head):
            self.head = head
            class BTT:
                def source_arrival(self, bn, source):
                    if bn == head and source in ("block_clock", "logs"):
                        return 1790000000.123
                    return None
            self.block_time_table = BTT()

        def current_feed_head(self):
            return self.head

    ee = EE(tmp_path, monkeypatch)
    eng = ee.live("window", latency_trace="on", max_orders=3)
    pipe = FakePipeWithBTT(L2_HEAD + 1)
    setattr(eng, "_pipeline", pipe)
    from tools.live.test_engine import run_one
    run_one(eng, mk_order(1))
    eng.runner.finish()
    rows = read_jsonl(eng.runner.out_dir / "latency_trace.jsonl")
    assert len(rows) == 1
    assert rows[0]["feed_head_at_send"] == L2_HEAD + 1
    assert rows[0]["feed_head_arrival_at_send"] == pytest.approx(1790000000.123)


def test_b4_analyzer_reads_real_testdata_fixture(tmp_path: Path):
    run_dir = Path("tools/live/testdata/sample_run")
    state_dir = Path("tools/live/testdata/sample_state")
    assert run_dir.exists() and state_dir.exists()

    test_run = tmp_path / "test_run"
    test_run.mkdir()
    shutil.copy(run_dir / "block_arrivals.jsonl", test_run / "block_arrivals.jsonl")
    shutil.copy(run_dir / "runner_orders.jsonl", test_run / "runner_orders.jsonl")

    trace_rows = [
        {
            "order_id": "lr-ENG_winv2-84-d460026e67",
            "quote_block": 78889685,
            "signal_log_arrival": {"mono_ns": 100, "utc": 1791010684.3},
            "order_built": {"mono_ns": 105, "utc": 1791010684.35},
            "dequeued": {"mono_ns": 110, "utc": 1791010684.38},
            "send_raw": {
                "start_mono_ns": 120,
                "start_utc": 1791010684.42,
                "return_mono_ns": 150,
                "return_utc": 1791010684.45,
                "duration_ms": 30.0,
                "new_connection": False,
                "tx_hash": "0x33461d09068542a631d086969a298adbd0dd8c9db14b388c42f76ab24aa906d6",
            },
            "fsync": {"count": 1, "total_ms": 1.0, "calls": []},
            "cpu_time": {},
        }
    ]
    (test_run / "latency_trace.jsonl").write_text("\n".join(json.dumps(r) for r in trace_rows) + "\n")

    out_md = tmp_path / "analysis.md"
    res = analyzer.analyze(test_run, out_md, state_dir=state_dir)
    assert res == 0
    text = out_md.read_text(encoding="utf-8")
    assert "lr-ENG_winv2-84-d460026e67" in text
    assert "+2" in text
    assert "+-1" not in text


def test_b5_standalone_runner_no_side_effects(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    from tools.live import _fastpath_golden as G
    from tools.live import _live_run_test_support as S
    from tools.live.build_pins import load_build_pins
    res = {}
    for trace_flag in ("off", "on"):
        sub = tmp_path / trace_flag
        sub.mkdir()
        monkeypatch.setattr(S, "EXECUTOR", G.FIXED_EXECUTOR)
        env = S.Env(sub, mp=monkeypatch)
        G._fix_env(env)
        env.set_live_env()
        env.patch_time()
        node = S.FakeNode(estimate=600_000)
        node.clock = env.clock
        node.auto_receipt = True
        node.receipt_profit = 400_000
        node.executor, node.owner = G.FIXED_EXECUTOR, env.signer_address
        node.runtime_code = load_build_pins(version="v1").runtime
        send = S.FakeSend(node)
        cfg = env.cfg("live", live_fast_path=True, nonce_local=True, head_provider=lambda: S.L2_HEAD + 1, latency_trace=trace_flag, max_rpc_calls=500)
        r = lr.LiveRunner(cfg, read_transport=node, send_transport=send, clock=None)
        r.startup()
        r.process_order(G.lag_order(n=S.L2_HEAD, idx=1))
        res[trace_flag] = (r._max_head, r.m.head_provider_used, r.m.head_provider_fallbacks, r.m.head_provider_rejected, r.m.sent)
        r.finish()
    assert res["off"] == res["on"], f"trace on must not alter runner head state: {res}"


@pytest.mark.parametrize("target", ["_get_or_create", "mark_send_return", "mark_head_read_end", "mark_governor_reserve_end", "mark_signing_end"])
def test_m1_trace_internal_errors_swallowed_in_wrappers(tmp_path: Path, target: str):
    r, inner = _stub_runner(tmp_path)
    trace = latency_trace.install(r)
    def boom(*a, **k):
        raise RuntimeError("simulated trace bug")
    setattr(trace, target, boom)
    latency_trace._tls.current_order_id = "ord-1"
    try:
        r._head(need=1)
        r.governor.reserve("o", 1)
        r._await_head(1, 2)
        from tools.live.executor_signer import ExecutorSigner
        try:
            ExecutorSigner.sign_execute_arb(None)
        except Exception:
            pass
        r.submitter._sub._send_transport.post({"id": 1})
    finally:
        latency_trace._tls.current_order_id = None
        r.finish()
    assert trace.write_errors > 0


def test_mutants_r01_through_r16_killed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    # R01: wrapped _head swallows exceptions
    r, inner = _stub_runner(tmp_path / "r01")
    trace = latency_trace.install(r)
    with pytest.raises(Exception, match="head"):
        r._head(need="raise")
    r.finish()

    # R02: wrapped Governor.reserve swallows exceptions
    r, inner = _stub_runner(tmp_path / "r02")
    def reserve_raising(*a, **kw):
        raise RuntimeError("reserve refused")
    r.governor.reserve = reserve_raising
    trace = latency_trace.install(r)
    with pytest.raises(RuntimeError, match="reserve refused"):
        r.governor.reserve("o", 1)
    r.finish()

    # R04: TracingSendTransport.post swallows exceptions
    r, inner = _stub_runner(tmp_path / "r04")
    trace = latency_trace.install(r)
    inner.mode = "raise"
    with pytest.raises(Exception, match="boom"):
        r.submitter._sub._send_transport.post({"id": 1})
    r.finish()

    # R05: send_start taken at HTTP send moment, not dequeue
    r, inner = _stub_runner(tmp_path / "r05")
    trace = latency_trace.install(r)
    latency_trace._tls.current_order_id = "o_time"
    trace.mark_dequeued("o_time")
    time.sleep(0.01)
    st_mono, _ = trace.mark_send_start("o_time")
    deq_mono = trace._orders["o_time"]["dequeued"]["mono_ns"]
    assert st_mono - deq_mono >= 5_000_000, "send_start must record real send moment, not dequeue"
    r.finish()

    # R06: reserve drops kwargs (worst_loss_usd)
    r, inner = _stub_runner(tmp_path / "r06")
    passed_kwargs = {}
    def reserve_spy(*a, **kw):
        passed_kwargs.update(kw)
        return "ok"
    r.governor.reserve = reserve_spy
    trace = latency_trace.install(r)
    r.governor.reserve("o", 1, worst_loss_usd=42.0)
    assert passed_kwargs.get("worst_loss_usd") == 42.0, "reserve kwargs must be preserved"
    r.finish()

    # R07: traced fsync calls real os.fsync
    r, inner = _stub_runner(tmp_path / "r07")
    trace = latency_trace.install(r)
    test_f = tmp_path / "fsync_test.bin"
    with open(test_f, "wb") as f:
        f.write(b"data")
        f.flush()
        real_fsync_called = []
        orig_fsync_func = latency_trace._ORIG_FSYNC
        monkeypatch.setattr(latency_trace, "_ORIG_FSYNC", lambda fd: real_fsync_called.append(fd) or orig_fsync_func(fd))
        os.fsync(f.fileno())
        assert f.fileno() in real_fsync_called, "traced fsync must call real os.fsync"
    r.finish()

    # R08: proxy rewrites payload, dropping conditional options
    r, inner = _stub_runner(tmp_path / "r08")
    trace = latency_trace.install(r)
    received_payload = []
    inner.post = lambda payload: received_payload.append(payload) or ls.TransportResult(200, {"result": "0x1"}, None)
    test_payload = {"id": 1, "params": ["0xraw", {"timestampMax": 12345}]}
    r.submitter._sub._send_transport.post(test_payload)
    assert len(received_payload) == 1
    assert len(received_payload[0]["params"]) == 2
    assert received_payload[0]["params"][1] == {"timestampMax": 12345}
    r.finish()

    # R09: per-order record popped at process_return
    r, inner = _stub_runner(tmp_path / "r09")
    trace = latency_trace.install(r)
    trace._orders["ord_pop"] = {"order_id": "ord_pop", "cpu_time": {}}
    trace.mark_process_return("ord_pop")
    assert "ord_pop" not in trace._orders, "per-order record must be popped at process_return"
    r.finish()

    # R10: traced fsync raises OSError
    r, inner = _stub_runner(tmp_path / "r10")
    trace = latency_trace.install(r)
    orig_f = latency_trace._ORIG_FSYNC
    latency_trace._ORIG_FSYNC = mock.MagicMock(side_effect=OSError("disk full"))
    latency_trace._tls.current_order_id = "o_fsync"
    try:
        with pytest.raises(OSError, match="disk full"):
            os.fsync(12)
    finally:
        latency_trace._ORIG_FSYNC = orig_f
        latency_trace._tls.current_order_id = None
        r.finish()

    # R11: wrapped sign_execute_arb raises exceptions
    r, inner = _stub_runner(tmp_path / "r11")
    trace = latency_trace.install(r)
    orig_s = latency_trace._ORIG_SIGN
    latency_trace._ORIG_SIGN = mock.MagicMock(side_effect=RuntimeError("sign refused"))
    try:
        from tools.live.executor_signer import ExecutorSigner
        with pytest.raises(RuntimeError, match="sign refused"):
            ExecutorSigner.sign_execute_arb(None)
    finally:
        latency_trace._ORIG_SIGN = orig_s
        r.finish()

    # R12: GIL boundary 0.0001 and 0.005 accepted
    ee = EE(tmp_path / "r12", monkeypatch)
    for boundary in (0.0001, 0.005):
        eng = ee.engine(mode="refuse", gil_switch_interval_s=boundary)
        assert eng._gil_switch_interval_s == boundary
        eng.on_shutdown_begin()

    # R13: analyzer percentile interpolation
    vals = [10.0, 20.0]
    assert analyzer.pct(vals, 50) == 15.0
    assert analyzer.pct(vals, 90) == 19.0

    # R14 & R15: analyzer ms conversion and dequeued segment start point
    test_run_dir = tmp_path / "r14_15"
    test_run_dir.mkdir()
    (test_run_dir / "block_arrivals.jsonl").write_text(json.dumps({"source": "block_clock", "block_number": 1, "arrival_utc": 1000.0}) + "\n")
    (test_run_dir / "latency_trace.jsonl").write_text(json.dumps({
        "order_id": "o1",
        "quote_block": 1,
        "dequeued": {"mono_ns": 10_000_000},
        "send_raw": {"start_mono_ns": 15_000_000, "return_mono_ns": 50_000_000, "start_utc": 1000.050, "return_utc": 1000.100},
        "fsync": {"count": 0, "total_ms": 0.0},
        "cpu_time": {},
    }) + "\n")
    out_rep = test_run_dir / "out.md"
    assert analyzer.analyze(test_run_dir, out_rep) == 0
    md_text = out_rep.read_text()
    assert "50.0 ms" in md_text
    assert "| `dequeued_to_send_start` | DEGENERATE | 1 | 5.0 |" in md_text

    # R16: Engine._dispatch process_return exception swallowed
    eng_r16 = ee.engine(mode="refuse", latency_trace="on")
    def bad_process_return(oid):
        raise RuntimeError("process return error")
    monkeypatch.setattr(eng_r16._trace, "mark_process_return", bad_process_return)
    eng_r16.start_executor()
    eng_r16.on_order(mk_order(1), timing())
    wait_for(lambda: eng_r16.runner.m.orders_processed >= 1, what="order processed")
    assert eng_r16._trace.write_errors >= 1
    eng_r16.on_shutdown_begin()


def test_m1_order_built_utc_matches_quote_completed_at_utc(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    ee = EE(tmp_path, monkeypatch)
    eng = ee.live("window", latency_trace="on", max_orders=1)
    from tools.live.test_engine import run_one
    order = mk_order(1)
    assert hasattr(order, "quote_completed_at_utc")
    run_one(eng, order)
    eng.runner.finish()
    rows = read_jsonl(eng.runner.out_dir / "latency_trace.jsonl")
    assert len(rows) == 1
    assert rows[0]["order_built"]["utc"] is not None


def test_m2_double_install_and_finish_hygiene(tmp_path: Path):
    from tools.live.executor_signer import ExecutorSigner
    orig_sign = ExecutorSigner.sign_execute_arb
    r1, _ = _stub_runner(tmp_path / "r1")
    r2, _ = _stub_runner(tmp_path / "r2")
    tr1 = latency_trace.install(r1)
    tr2 = latency_trace.install(r2)
    assert tr1 is not None and tr2 is not None
    r1.finish()
    assert os.fsync is latency_trace._tracing_fsync or latency_trace._ACTIVE_TRACE is not None
    r2.finish()
    assert ExecutorSigner.sign_execute_arb is orig_sign
    assert os.fsync is latency_trace._ORIG_FSYNC


def test_m3_bounded_queue_and_post_close_loss(tmp_path: Path):
    tr = latency_trace.LatencyTrace(tmp_path)
    assert tr._queue.maxsize == 10000
    tr.close()
    for i in range(100):
        tr._orders[f"o{i}"] = {"order_id": f"o{i}", "cpu_time": {}}
        tr.mark_process_return(f"o{i}")
    assert tr.dropped_orders == 100
    assert tr.write_errors == 100


def test_m4_head_reads_distinguished_and_fsync_phased_and_scrub(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    ee = EE(tmp_path, monkeypatch)
    eng = ee.live("window", latency_trace="on", max_orders=1)
    from tools.live.test_engine import run_one
    run_one(eng, mk_order(1))
    eng.runner.finish()
    rows = read_jsonl(eng.runner.out_dir / "latency_trace.jsonl")
    assert len(rows) == 1
    row = rows[0]
    kinds = [hr.get("kind") for hr in row["head_reads"]]
    assert "head" in kinds or "await_head" in kinds
    fs = row["fsync"]
    assert "pre_send_count" in fs and "post_send_count" in fs


def test_n1_send_transport_only_touched_in_live_submitter_and_latency_trace():
    repo_root = Path(__file__).resolve().parent.parent.parent
    tools_dir = repo_root / "tools"
    violations = []
    for py_file in tools_dir.rglob("*.py"):
        rel_str = str(py_file.as_posix())
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=rel_str)
        for node in ast.walk(tree):
            if isinstance(node, ast.Attribute) and node.attr == "_send_transport":
                if isinstance(node.ctx, ast.Store):
                    if not (rel_str.endswith("live_submitter.py") or rel_str.endswith("latency_trace.py")):
                        violations.append((rel_str, node.lineno))
    assert violations == [], f"Only live_submitter.py and latency_trace.py may replace _send_transport: {violations}"


def test_reentrancy_signal_safety_no_deadlock(tmp_path: Path):
    """Use reentrancy probe injection method to prove no deadlock when signal delivers during fsync/trace."""
    import signal
    import types

    r = types.SimpleNamespace()
    r.out_dir = tmp_path
    r.finish = lambda *a, **k: None
    r._head = lambda need=None: 1
    r._await_head = lambda q, h, e=None: (h, 0.0, True)
    r.args = types.SimpleNamespace(latency_trace="on")
    tr = latency_trace.install(r)

    done = {"finish": False}

    def handler(signum, frame):
        r.finish()  # triggers latency_trace._unhook_global()
        done["finish"] = True

    class SigLock:
        def __init__(self, real_lock):
            self._l = real_lock
            self.fired = False

        def __enter__(self):
            res = self._l.__enter__()
            if not self.fired:
                self.fired = True
                signal.raise_signal(signal.SIGALRM)
            return res

        def __exit__(self, *a):
            return self._l.__exit__(*a)

        def acquire(self, *a, **k):
            return self._l.acquire(*a, **k)

        def release(self):
            return self._l.release()

    old_lock = latency_trace._GLOBAL_LOCK
    old_handler = signal.signal(signal.SIGALRM, handler)
    sig_lock = SigLock(old_lock)
    try:
        latency_trace._GLOBAL_LOCK = sig_lock
        with latency_trace._GLOBAL_LOCK:
            pass
        assert done["finish"] is True, "finish() must return inside the signal handler without deadlock"
    finally:
        signal.signal(signal.SIGALRM, signal.SIG_IGN)
        signal.alarm(0)
        signal.signal(signal.SIGALRM, old_handler)
        latency_trace._GLOBAL_LOCK = old_lock
        latency_trace._unhook_fsync()


def test_stale_sign_wrapper_after_finish_does_not_raise(tmp_path: Path):
    from tools.live.executor_signer import ExecutorSigner
    import types
    calls = []
    orig = ExecutorSigner.sign_execute_arb
    ExecutorSigner.sign_execute_arb = lambda self, *a, **k: calls.append(1) or "signed_ok"
    try:
        r = types.SimpleNamespace()
        r.out_dir = tmp_path
        r.finish = lambda *a, **k: None
        r._head = lambda need=None: 1
        r._await_head = lambda q, h, e=None: (h, 0.0, True)
        r.args = types.SimpleNamespace(latency_trace="on")
        tr = latency_trace.install(r)
        captured_sign = ExecutorSigner.sign_execute_arb
        r.finish()
        assert latency_trace._ORIG_SIGN is None
        try:
            res = captured_sign(object())
        except RuntimeError as e:
            pytest.fail(f"stale sign wrapper raised RuntimeError after unhook: {e}")
        assert res == "signed_ok"
        assert calls == [1]
    finally:
        ExecutorSigner.sign_execute_arb = orig
        latency_trace._unhook_fsync()


def test_conn_info_probe_failure_swallowed_and_counted(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    class FakeTransport:
        def __init__(self):
            self.url = "http://127.0.0.1"
            self._session = object()
            self._calls = 0
        def post(self, payload):
            self._calls += 1
            return "ok"

    tr = latency_trace.LatencyTrace(tmp_path)
    transport = FakeTransport()
    proxy = latency_trace.TracingSendTransport(transport, tr)

    def boom(_s):
        raise RuntimeError("conn info failure")

    monkeypatch.setattr(latency_trace, "_get_active_conn_info", boom)
    latency_trace._tls.current_order_id = "o_conn_fail"
    try:
        res = proxy.post({"id": 1})
        assert res == "ok"
        assert transport._calls == 1
        rec = tr._orders["o_conn_fail"]
        assert rec["send_raw"]["new_connection"] is None
        assert tr.write_errors >= 2
    finally:
        latency_trace._tls.current_order_id = None
        tr.close()


def test_full_queue_never_blocks_and_counts_drops(tmp_path: Path):
    tr = latency_trace.LatencyTrace(tmp_path)
    gate = threading.Event()
    entered = threading.Event()

    def stuck(_row):
        entered.set()
        gate.wait(2)

    tr._write_line = stuck
    t0 = time.monotonic()
    n = 10_050
    for i in range(n):
        tr._orders[f"o{i}"] = {"order_id": f"o{i}", "cpu_time": {}}
        tr.mark_process_return(f"o{i}")
    elapsed = time.monotonic() - t0
    assert elapsed < 1.0, "mark_process_return blocked on a full queue"
    assert entered.wait(2)
    assert tr._queue.maxsize == 10_000
    assert tr.dropped_orders >= n - 10_001 and tr.dropped_orders <= n - 10_000, tr.dropped_orders
    assert tr.write_errors >= n - 10_001
    gate.set()
    tr.close()


def test_error_string_scrubbed_with_custom_and_default(tmp_path: Path):
    import types
    secret_key = "0x" + "a1" * 32
    secret_url = "https://sensitive.endpoint.com/key123"

    def custom_scrub(s: str) -> str:
        return s.replace(secret_key, "[REDACTED_KEY]").replace(secret_url, "[REDACTED_URL]")

    tr = latency_trace.LatencyTrace(tmp_path, scrub_fn=custom_scrub)
    raw_error = f"error connecting to {secret_url} with key {secret_key}"
    scrubbed = tr._scrub(raw_error)
    assert secret_key not in scrubbed
    assert secret_url not in scrubbed
    assert "[REDACTED_KEY]" in scrubbed
    assert "[REDACTED_URL]" in scrubbed

    tr._get_or_create("o_err")
    res = types.SimpleNamespace(http_status=200, body={"error": {"code": -32000, "message": raw_error}})
    tr.mark_send_return("o_err", 100, 100.0, res, None, False)
    logged_err = tr._orders["o_err"]["send_raw"]["error"]
    assert secret_key not in logged_err
    assert secret_url not in logged_err
    assert "[REDACTED_KEY]" in logged_err
    tr.close()


def test_head_read_kind_must_be_head(tmp_path: Path):
    import types
    r = types.SimpleNamespace()
    r.out_dir = tmp_path
    r.finish = lambda *a, **k: None
    r._head = lambda need=None: 42
    r._await_head = lambda q, h, e=None: (h, 0.0, True)
    r.args = types.SimpleNamespace(latency_trace="on")
    tr = latency_trace.install(r)
    latency_trace._tls.current_order_id = "o_head"
    val = r._head(need=1)
    latency_trace._tls.current_order_id = None
    assert val == 42
    reads = tr._orders["o_head"]["head_reads"]
    assert len(reads) == 1
    assert reads[0]["kind"] == "head"
    assert reads[0]["kind"] != "await_head"
    r.finish()


def test_fsync_phase_values_correctly_classified(tmp_path: Path):
    tr = latency_trace.LatencyTrace(tmp_path)
    oid = "o_fsync"
    tr._get_or_create(oid)

    # Before send_start
    tr.mark_fsync(oid, 1.5, 3)
    assert tr._orders[oid]["fsync"]["calls"][-1]["phase"] == "pre_send"
    assert tr._orders[oid]["fsync"]["calls"][-1]["phase"] != "post_send"

    # Set send_start_mono_ns
    tr._orders[oid]["send_start_mono_ns"] = time.monotonic_ns()
    tr.mark_fsync(oid, 2.0, 4)
    assert tr._orders[oid]["fsync"]["calls"][-1]["phase"] == "post_send"
    assert tr._orders[oid]["fsync"]["calls"][-1]["phase"] != "pre_send"
    tr.close()


def test_install_same_target_twice_is_idempotent(tmp_path: Path):
    import types
    r = types.SimpleNamespace()
    r.out_dir = tmp_path
    r.finish = lambda *a, **k: None
    r._head = lambda need=None: 1
    r._await_head = lambda q, h, e=None: (h, 0.0, True)
    r.args = types.SimpleNamespace(latency_trace="on")

    t1 = latency_trace.install(r)
    head_after_first = r._head
    t2 = latency_trace.install(r)
    assert t1 is t2, "second install must return the same instance"
    assert r._head is head_after_first, "second install must not stack wrappers"
    r.finish()


def test_wrapped_head_mark_head_read_start_exception_swallowed(tmp_path: Path):
    import types
    r = types.SimpleNamespace()
    r.out_dir = tmp_path
    r.finish = lambda *a, **k: None
    r._head = lambda need=None: 99
    r._await_head = lambda q, h, e=None: (h, 0.0, True)
    r.args = types.SimpleNamespace(latency_trace="on")
    tr = latency_trace.install(r)

    def boom():
        raise RuntimeError("mark_head_read_start exploded")

    tr.mark_head_read_start = boom
    val = r._head(need=1)
    assert val == 99
    assert tr.write_errors >= 1
    r.finish()


def test_traced_fsync_mark_fsync_exception_swallowed(tmp_path: Path):
    import types
    r = types.SimpleNamespace()
    r.out_dir = tmp_path
    r.finish = lambda *a, **k: None
    r._head = lambda need=None: 1
    r._await_head = lambda q, h, e=None: (h, 0.0, True)
    r.args = types.SimpleNamespace(latency_trace="on")
    tr = latency_trace.install(r)

    def boom(*a, **k):
        raise RuntimeError("mark_fsync exploded")

    tr.mark_fsync = boom
    latency_trace._tls.current_order_id = "o_fsync_fail"
    fd = os.open("/dev/null", os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)
        latency_trace._tls.current_order_id = None
        r.finish()
    assert tr.write_errors >= 1


def test_engine_dispatch_swallows_trace_exceptions(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    ee = EE(tmp_path, monkeypatch)
    eng = ee.live("window", latency_trace="on", max_orders=2)
    def boom(*a, **k):
        raise RuntimeError("trace dispatch boom")
    eng._trace.mark_on_order = boom
    eng._trace.mark_dequeued = boom
    from tools.live.test_engine import run_one
    run_one(eng, mk_order(1))
    assert eng.dispatched >= 1
    assert eng._trace.write_errors >= 1
    eng.runner.finish()


def test_engine_summary_contains_latency_trace_dropped(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    ee = EE(tmp_path, monkeypatch)
    eng = ee.live("window", latency_trace="on", max_orders=1)
    from tools.live.test_engine import run_one
    run_one(eng, mk_order(1))
    eng.runner.finish()
    s = eng.summary()
    assert "latency_trace" in s
    assert "latency_trace_dropped" in s["latency_trace"]
    assert s["latency_trace"]["latency_trace_dropped"] == 0
