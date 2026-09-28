#!/usr/bin/env python3
"""
tools/test_shadow_shutdown.py -- R20: graceful shutdown (SIGTERM/SIGINT/
SIGHUP), second-signal force-exit, shutdown-timeout, and tax-cache
visibility/--require-tax-cache tests for tools/shadow/runner.py, plus
tools/shadow/preflight_tax_cache.py's coverage math.

Live-incident background (2026-09-28 Ohio S1, code 4ced66b): a plain SIGTERM
killed the runner process immediately (no signal handler installed) --
run_summary.json was never written, and 406 pending closing watches were
never finalized. Separately, ALL 860 orders that session had
tax_status=UNKNOWN because the resolved tax cache file was missing, with
zero startup visibility.

Every heavy dependency (watchlist build, provider config, HTTP client,
SeqFeedClient) is monkeypatched, same pattern as
tools/test_shadow_runner_pricing_ref_gate.py and
tools/test_shadow_stats_snapshot.py -- but UNLIKE those files, the signal
tests here let a REAL asyncio event loop run (asyncio.run is NOT faked),
because the whole point is exercising real signal delivery interrupting a
real await. WsFeedRunner.run_forever is replaced with a coroutine that just
sleeps until cancelled (simulating a live WS connection with no real
network).
"""
from __future__ import annotations

import json
import os
import signal
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import asyncio

import pytest

import tools.rh_tax_probe_cache as tax_cache_mod
from tools.shadow import runner as runner_mod
from tools.shadow.pipeline import ClosingWatch
from tools.shadow.preflight_tax_cache import (
    _tok_base_from_pair,
    _venue_leg,
    registry_coverage,
    replay_coverage,
    run_preflight,
)
from tools.radar_full_scanner import USDC_ADDR, USDG_ADDR, WETH_ADDR


class _FakeWriter:
    def __init__(self, path):
        self.base_path = path
        self.lines_written = 0

    def write(self, order):
        self.lines_written += 1

    def close(self):
        pass


class _FakeHttpClient:
    def __init__(self):
        self.request_count = 0

    def call_raw(self, method: str, params: list) -> Dict[str, Any]:
        self.request_count += 1
        return {"ok": True, "result": "0x1"}


class _SleepyWsFeedRunner:
    """Simulates a live WS connection with no real network: run_forever just
    sleeps until cancelled (a real signal-triggered task.cancel() raises
    asyncio.CancelledError inside the sleep, same as a real websockets.recv()
    being interrupted)."""

    def __init__(self, **kwargs):
        self.kwargs = kwargs
        self.message_counts = {}

    async def run_forever(self, max_runtime_seconds=None):
        try:
            await asyncio.sleep(max_runtime_seconds if max_runtime_seconds is not None else 3600.0)
        except asyncio.CancelledError:
            raise

    def health(self):
        return SimpleNamespace(logs_ws_state="WS_LIVE", seconds_since_last_logs_message=0.0)


def _watchlist_report():
    return {
        "watchlist_size": 0, "watchlist_v2_count": 0, "watchlist_v3_count": 0, "watchlist_v4_count": 0,
        "watchlist_mode": "arb-pairs", "prune": None,
        "before_prune": {"watchlist_size": 0, "v2v3_addresses": 0, "v4_pool_ids": 0, "pricing_ref_pools": 1},
        "after_prune": {"watchlist_size": 0, "v2v3_addresses": 0, "v4_pool_ids": 0, "pricing_ref_pools": 1},
    }


def _patch_runner_for_real_loop(monkeypatch, tmp_path: Path, extra_argv=None, capture: dict = None):
    monkeypatch.setattr(runner_mod, "build_runtime_watchlist", lambda *a, **kw: ({}, _watchlist_report()))
    monkeypatch.setattr(runner_mod, "watchlist_addresses_for_subscription", lambda wl: ([], False))
    monkeypatch.setattr(runner_mod, "watchlist_v4_pool_ids", lambda wl: [])
    monkeypatch.setattr(runner_mod, "load_provider_config", lambda *a, **kw: SimpleNamespace(ws_url="wss://fake"))
    monkeypatch.setattr(runner_mod, "JsonRpcHttpClient", lambda *a, **kw: _FakeHttpClient())
    monkeypatch.setattr(runner_mod, "AtomicRotatingJsonlWriter", lambda path: _FakeWriter(path))
    monkeypatch.setattr(runner_mod, "SeqFeedClient", lambda *a, **kw: None)
    monkeypatch.setattr(runner_mod, "WsFeedRunner", _SleepyWsFeedRunner)
    monkeypatch.setattr(runner_mod, "load_v2_fee_table", lambda *a, **kw: {})
    monkeypatch.setattr(runner_mod.tax_cache_mod, "load_cache", lambda *a, **kw: tax_cache_mod._empty_cache())

    if capture is not None:
        real_pipeline_cls = runner_mod.SignalPipeline

        def _wrapped(*a, **kw):
            p = real_pipeline_cls(*a, **kw)
            watch = ClosingWatch(
                order_key=("test-order",), pool_cheap="0xcheap", pool_expensive="0xexpensive",
                hurdle_bps=0.0, target_block=1, detected_at_utc=0.0, quote_completed_at_utc=0.0,
                planned_submit_at_utc=0.0, submit_latency_ms_assumed=0.0, est_net_profit_usd=0.0,
                run_id="test", run_mode="live",
            )
            p.closing_watches[watch.order_key] = watch
            capture["pipeline"] = p
            return p

        monkeypatch.setattr(runner_mod, "SignalPipeline", _wrapped)

    out_file = tmp_path / "shadow_orders.jsonl"
    argv = [
        "runner.py",
        "--registry-file", str(tmp_path / "registry.json"),
        "--liquidity-state-file", str(tmp_path / "liq.json"),
        "--out", str(out_file),
        "--max-runtime-seconds", "3600",
        "--cu-budget", "100",
        "--block-clock", "none",
        "--stats-snapshot-interval-seconds", "0",
    ] + (extra_argv or [])
    monkeypatch.setattr(sys, "argv", argv)
    return out_file


def _save_and_restore_signal_handlers():
    """Test isolation: main() installs process-wide SIGTERM/SIGINT/SIGHUP
    handlers that otherwise leak into later tests (and, worse, into
    pytest's own Ctrl-C handling) -- save/restore around every test that
    actually calls runner_mod.main() with a real event loop."""
    saved = {}
    for name in ("SIGTERM", "SIGINT", "SIGHUP"):
        sig = getattr(signal, name, None)
        if sig is not None:
            saved[sig] = signal.getsignal(sig)
    return saved


def _restore_signal_handlers(saved):
    for sig, handler in saved.items():
        try:
            signal.signal(sig, handler)
        except Exception:
            pass


def test_sigterm_triggers_graceful_shutdown_and_records_reason(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    capture: Dict[str, Any] = {}
    out_file = _patch_runner_for_real_loop(monkeypatch, tmp_path, capture=capture)

    saved_handlers = _save_and_restore_signal_handlers()

    def _send_sigterm_soon():
        time.sleep(0.3)
        os.kill(os.getpid(), signal.SIGTERM)

    t = threading.Thread(target=_send_sigterm_soon, daemon=True)
    t.start()
    try:
        runner_mod.main()  # must return normally, not raise/hang
    finally:
        _restore_signal_handlers(saved_handlers)
    t.join(timeout=5)

    run_summary_path = out_file.parent / "run_summary.json"
    assert run_summary_path.exists()
    summary = json.loads(run_summary_path.read_text(encoding="utf-8"))
    assert summary["shutdown_reason"] == "signal:SIGTERM"

    # The synthetic pending ClosingWatch injected via SignalPipeline wrapper
    # must have been finalized (popped) by finalize_all_remaining() -- the
    # SAME shutdown path a normal --max-runtime-seconds exit uses.
    assert capture["pipeline"].closing_watches == {}
    assert capture["pipeline"].stats.still_open_no_close_within_horizon == 1


def test_sigint_triggers_graceful_shutdown_and_records_reason(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    out_file = _patch_runner_for_real_loop(monkeypatch, tmp_path)
    saved_handlers = _save_and_restore_signal_handlers()

    def _send_sigint_soon():
        time.sleep(0.3)
        os.kill(os.getpid(), signal.SIGINT)

    t = threading.Thread(target=_send_sigint_soon, daemon=True)
    t.start()
    try:
        runner_mod.main()
    finally:
        _restore_signal_handlers(saved_handlers)
    t.join(timeout=5)

    summary = json.loads((out_file.parent / "run_summary.json").read_text(encoding="utf-8"))
    assert summary["shutdown_reason"] == "signal:SIGINT"


def test_no_signal_records_max_runtime_reason(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Baseline: with NO signal sent, a run that stops because
    --max-runtime-seconds elapsed records shutdown_reason="max_runtime" --
    proves the new field does not change default behavior."""
    out_file = _patch_runner_for_real_loop(monkeypatch, tmp_path, extra_argv=["--max-runtime-seconds", "0.2"])
    saved_handlers = _save_and_restore_signal_handlers()
    try:
        runner_mod.main()
    finally:
        _restore_signal_handlers(saved_handlers)

    summary = json.loads((out_file.parent / "run_summary.json").read_text(encoding="utf-8"))
    assert summary["shutdown_reason"] == "max_runtime"


def test_second_signal_forces_immediate_exit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """A second SIGTERM/SIGINT/SIGHUP while shutdown is already underway
    must force-exit immediately (os._exit) rather than waiting -- verified
    here by running the whole thing in a subprocess (os._exit inside THIS
    test process would kill the test runner itself)."""
    import subprocess

    script = f"""
import os, signal, sys, threading, time
sys.path.insert(0, {str(ROOT)!r})
from types import SimpleNamespace
import asyncio
from tools.shadow import runner as runner_mod
import tools.rh_tax_probe_cache as tax_cache_mod

class _FakeWriter:
    def __init__(self, path):
        self.base_path = path
    def write(self, order):
        pass
    def close(self):
        pass

class _FakeHttpClient:
    def __init__(self):
        self.request_count = 0
    def call_raw(self, method, params):
        return {{"ok": True, "result": "0x1"}}

class _StubbornWsFeedRunner:
    def __init__(self, **kw):
        self.message_counts = {{}}
    async def run_forever(self, max_runtime_seconds=None):
        # Never actually stops on cancel -- forces the operator to send a
        # second signal to get out, exactly the scenario this test proves.
        while True:
            try:
                await asyncio.sleep(3600.0)
            except asyncio.CancelledError:
                await asyncio.sleep(3600.0)
    def health(self):
        return SimpleNamespace(logs_ws_state="WS_LIVE", seconds_since_last_logs_message=0.0)

runner_mod.build_runtime_watchlist = lambda *a, **kw: ({{}}, {{
    "watchlist_size": 0, "watchlist_v2_count": 0, "watchlist_v3_count": 0, "watchlist_v4_count": 0,
    "watchlist_mode": "arb-pairs", "prune": None,
    "before_prune": {{"pricing_ref_pools": 1}}, "after_prune": {{"pricing_ref_pools": 1}},
}})
runner_mod.watchlist_addresses_for_subscription = lambda wl: ([], False)
runner_mod.watchlist_v4_pool_ids = lambda wl: []
runner_mod.load_provider_config = lambda *a, **kw: SimpleNamespace(ws_url="wss://fake")
runner_mod.JsonRpcHttpClient = lambda *a, **kw: _FakeHttpClient()
runner_mod.AtomicRotatingJsonlWriter = lambda path: _FakeWriter(path)
runner_mod.SeqFeedClient = lambda *a, **kw: None
runner_mod.WsFeedRunner = _StubbornWsFeedRunner
runner_mod.load_v2_fee_table = lambda *a, **kw: {{}}
runner_mod.tax_cache_mod.load_cache = lambda *a, **kw: tax_cache_mod._empty_cache()

sys.argv = [
    "runner.py",
    "--registry-file", {str(tmp_path / "registry.json")!r},
    "--liquidity-state-file", {str(tmp_path / "liq.json")!r},
    "--out", {str(tmp_path / "shadow_orders.jsonl")!r},
    "--max-runtime-seconds", "3600",
    "--cu-budget", "100",
    "--block-clock", "none",
    "--stats-snapshot-interval-seconds", "0",
    "--shutdown-timeout-seconds", "60",
]

def _send_signals():
    time.sleep(0.3)
    os.kill(os.getpid(), signal.SIGTERM)
    time.sleep(0.3)
    os.kill(os.getpid(), signal.SIGTERM)

threading.Thread(target=_send_signals, daemon=True).start()
runner_mod.main()
print("UNREACHABLE: main() returned normally instead of being force-exited")
sys.exit(0)
"""
    proc = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, timeout=20)
    assert proc.returncode == 1, f"stdout={proc.stdout!r} stderr={proc.stderr!r}"
    assert "forcing immediate exit" in proc.stderr


def test_shutdown_timeout_writes_best_effort_summary_and_forces_exit(tmp_path: Path):
    """A shutdown sequence that hangs past --shutdown-timeout-seconds must
    still produce a best-effort run_summary.json and exit non-zero, rather
    than hang forever. Runs in a subprocess (the watchdog calls os._exit)."""
    import subprocess

    script = f"""
import os, signal, sys, threading, time
sys.path.insert(0, {str(ROOT)!r})
from types import SimpleNamespace
import asyncio
from tools.shadow import runner as runner_mod
import tools.rh_tax_probe_cache as tax_cache_mod

class _FakeWriter:
    def __init__(self, path):
        self.base_path = path
    def write(self, order):
        pass
    def close(self):
        pass

class _FakeHttpClient:
    def __init__(self):
        self.request_count = 0
    def call_raw(self, method, params):
        return {{"ok": True, "result": "0x1"}}

class _SleepyWsFeedRunner:
    def __init__(self, **kw):
        self.message_counts = {{}}
    async def run_forever(self, max_runtime_seconds=None):
        try:
            await asyncio.sleep(max_runtime_seconds if max_runtime_seconds is not None else 3600.0)
        except asyncio.CancelledError:
            raise
    def health(self):
        return SimpleNamespace(logs_ws_state="WS_LIVE", seconds_since_last_logs_message=0.0)

runner_mod.build_runtime_watchlist = lambda *a, **kw: ({{}}, {{
    "watchlist_size": 0, "watchlist_v2_count": 0, "watchlist_v3_count": 0, "watchlist_v4_count": 0,
    "watchlist_mode": "arb-pairs", "prune": None,
    "before_prune": {{"pricing_ref_pools": 1}}, "after_prune": {{"pricing_ref_pools": 1}},
}})
runner_mod.watchlist_addresses_for_subscription = lambda wl: ([], False)
runner_mod.watchlist_v4_pool_ids = lambda wl: []
runner_mod.load_provider_config = lambda *a, **kw: SimpleNamespace(ws_url="wss://fake")
runner_mod.JsonRpcHttpClient = lambda *a, **kw: _FakeHttpClient()
runner_mod.AtomicRotatingJsonlWriter = lambda path: _FakeWriter(path)
runner_mod.SeqFeedClient = lambda *a, **kw: None
runner_mod.WsFeedRunner = _SleepyWsFeedRunner
runner_mod.load_v2_fee_table = lambda *a, **kw: {{}}
runner_mod.tax_cache_mod.load_cache = lambda *a, **kw: tax_cache_mod._empty_cache()

# Make finalize_all_remaining hang forever -- simulates a stuck shutdown
# sequence so the watchdog is what actually produces the summary/exit.
def _hanging_finalize(self, reason):
    time.sleep(3600.0)
runner_mod.SignalPipeline.finalize_all_remaining = _hanging_finalize


sys.argv = [
    "runner.py",
    "--registry-file", {str(tmp_path / "registry.json")!r},
    "--liquidity-state-file", {str(tmp_path / "liq.json")!r},
    "--out", {str(tmp_path / "shadow_orders.jsonl")!r},
    "--max-runtime-seconds", "0.2",
    "--cu-budget", "100",
    "--block-clock", "none",
    "--stats-snapshot-interval-seconds", "0",
    "--shutdown-timeout-seconds", "1",
]
runner_mod.main()
print("UNREACHABLE")
sys.exit(0)
"""
    proc = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, timeout=20)
    assert proc.returncode == 1, f"stdout={proc.stdout!r} stderr={proc.stderr!r}"
    assert "shutdown exceeded" in proc.stderr

    run_summary_path = tmp_path / "run_summary.json"
    assert run_summary_path.exists()
    summary = json.loads(run_summary_path.read_text(encoding="utf-8"))
    assert summary["shutdown_timeout_exceeded"] is True
    assert summary["shutdown_reason"] == "max_runtime"


def test_shutdown_watchdog_boundary_race_never_corrupts_run_summary(tmp_path: Path):
    """Adversarial-review regression test: if the normal shutdown path
    finishes at/around the SAME instant --shutdown-timeout-seconds fires
    (a finalize_all_remaining() that is merely SLOW, not hung -- unlike the
    test above, which makes it hang forever and never reach the write at
    all), the watchdog thread and the main thread must not both write
    run_summary.json concurrently, and the watchdog's os._exit must not
    fire after the normal path has already completed cleanly. Runs the
    real subprocess several times with finalize_all_remaining sleeping for
    approximately the timeout duration (deliberately landing near the race
    window on either side) and asserts run_summary.json is always valid,
    complete JSON -- never torn/interleaved from two concurrent writers."""
    import subprocess

    for sleep_s in (0.85, 0.95, 1.0, 1.05, 1.15):
        run_dir = tmp_path / f"run_{str(sleep_s).replace('.', '_')}"
        run_dir.mkdir()
        script = f"""
import os, signal, sys, threading, time
sys.path.insert(0, {str(ROOT)!r})
from types import SimpleNamespace
import asyncio
from tools.shadow import runner as runner_mod
import tools.rh_tax_probe_cache as tax_cache_mod

class _FakeWriter:
    def __init__(self, path):
        self.base_path = path
    def write(self, order):
        pass
    def close(self):
        pass

class _FakeHttpClient:
    def __init__(self):
        self.request_count = 0
    def call_raw(self, method, params):
        return {{"ok": True, "result": "0x1"}}

class _SleepyWsFeedRunner:
    def __init__(self, **kw):
        self.message_counts = {{}}
    async def run_forever(self, max_runtime_seconds=None):
        try:
            await asyncio.sleep(max_runtime_seconds if max_runtime_seconds is not None else 3600.0)
        except asyncio.CancelledError:
            raise
    def health(self):
        return SimpleNamespace(logs_ws_state="WS_LIVE", seconds_since_last_logs_message=0.0)

runner_mod.build_runtime_watchlist = lambda *a, **kw: ({{}}, {{
    "watchlist_size": 0, "watchlist_v2_count": 0, "watchlist_v3_count": 0, "watchlist_v4_count": 0,
    "watchlist_mode": "arb-pairs", "prune": None,
    "before_prune": {{"pricing_ref_pools": 1}}, "after_prune": {{"pricing_ref_pools": 1}},
}})
runner_mod.watchlist_addresses_for_subscription = lambda wl: ([], False)
runner_mod.watchlist_v4_pool_ids = lambda wl: []
runner_mod.load_provider_config = lambda *a, **kw: SimpleNamespace(ws_url="wss://fake")
runner_mod.JsonRpcHttpClient = lambda *a, **kw: _FakeHttpClient()
runner_mod.AtomicRotatingJsonlWriter = lambda path: _FakeWriter(path)
runner_mod.SeqFeedClient = lambda *a, **kw: None
runner_mod.WsFeedRunner = _SleepyWsFeedRunner
runner_mod.load_v2_fee_table = lambda *a, **kw: {{}}
runner_mod.tax_cache_mod.load_cache = lambda *a, **kw: tax_cache_mod._empty_cache()

# Lands right around --shutdown-timeout-seconds=1.0 -- the untested
# boundary case (the PR's own test makes finalize hang FOREVER, which
# never exercises the race at all).
def _borderline_finalize(self, reason):
    time.sleep({sleep_s})
runner_mod.SignalPipeline.finalize_all_remaining = _borderline_finalize

sys.argv = [
    "runner.py",
    "--registry-file", {str(run_dir / "registry.json")!r},
    "--liquidity-state-file", {str(run_dir / "liq.json")!r},
    "--out", {str(run_dir / "shadow_orders.jsonl")!r},
    "--max-runtime-seconds", "0.2",
    "--cu-budget", "100",
    "--block-clock", "none",
    "--stats-snapshot-interval-seconds", "0",
    "--shutdown-timeout-seconds", "1",
]
runner_mod.main()
print("UNREACHABLE")
sys.exit(0)
"""
        proc = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, timeout=20)
        run_summary_path = run_dir / "run_summary.json"
        assert run_summary_path.exists(), (
            f"sleep_s={sleep_s}: run_summary.json missing; stdout={proc.stdout!r} stderr={proc.stderr!r}"
        )
        raw = run_summary_path.read_text(encoding="utf-8")
        try:
            summary = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise AssertionError(
                f"sleep_s={sleep_s}: run_summary.json is NOT valid JSON (torn/concurrent write): "
                f"{exc}; raw={raw!r}; stdout={proc.stdout!r} stderr={proc.stderr!r}"
            )
        # Exactly one writer must have produced this file -- either the
        # normal path (shutdown_timeout_exceeded absent/False) or the
        # watchdog (shutdown_timeout_exceeded True), never a mix.
        assert summary.get("shutdown_reason") == "max_runtime"
        assert proc.returncode in (0, 1), f"sleep_s={sleep_s}: unexpected returncode; stderr={proc.stderr!r}"


# ---------------------------------------------------------------------------
# Tax cache visibility / --require-tax-cache
# ---------------------------------------------------------------------------

def test_tax_cache_missing_logs_error_and_sets_stats_flag(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys):
    missing_cache_file = tmp_path / "no_such_cache.json"
    capture: Dict[str, Any] = {}
    out_file = _patch_runner_for_real_loop(
        monkeypatch, tmp_path,
        extra_argv=["--tax-cache-file", str(missing_cache_file), "--max-runtime-seconds", "0.2"],
        capture=capture,
    )
    # Undo the blanket load_cache stub from _patch_runner_for_real_loop --
    # this test needs the REAL load_cache()/inspect_cache() behavior against
    # a genuinely missing file.
    monkeypatch.undo()
    monkeypatch.setattr(runner_mod, "build_runtime_watchlist", lambda *a, **kw: ({}, _watchlist_report()))
    monkeypatch.setattr(runner_mod, "watchlist_addresses_for_subscription", lambda wl: ([], False))
    monkeypatch.setattr(runner_mod, "watchlist_v4_pool_ids", lambda wl: [])
    monkeypatch.setattr(runner_mod, "load_provider_config", lambda *a, **kw: SimpleNamespace(ws_url="wss://fake"))
    monkeypatch.setattr(runner_mod, "JsonRpcHttpClient", lambda *a, **kw: _FakeHttpClient())
    monkeypatch.setattr(runner_mod, "AtomicRotatingJsonlWriter", lambda path: _FakeWriter(path))
    monkeypatch.setattr(runner_mod, "SeqFeedClient", lambda *a, **kw: None)
    monkeypatch.setattr(runner_mod, "WsFeedRunner", _SleepyWsFeedRunner)
    monkeypatch.setattr(runner_mod, "load_v2_fee_table", lambda *a, **kw: {})
    monkeypatch.setattr(sys, "argv", [
        "runner.py",
        "--registry-file", str(tmp_path / "registry.json"),
        "--liquidity-state-file", str(tmp_path / "liq.json"),
        "--out", str(out_file),
        "--max-runtime-seconds", "0.2",
        "--cu-budget", "100",
        "--block-clock", "none",
        "--stats-snapshot-interval-seconds", "0",
        "--tax-cache-file", str(missing_cache_file),
    ])

    saved_handlers = _save_and_restore_signal_handlers()
    try:
        runner_mod.main()
    finally:
        _restore_signal_handlers(saved_handlers)

    captured = capsys.readouterr()
    assert "TAX_CACHE_MISSING_OR_EMPTY" in captured.err

    summary = json.loads((out_file.parent / "run_summary.json").read_text(encoding="utf-8"))
    assert summary["stats"]["tax_cache_missing_or_empty"] is True


def test_require_tax_cache_exits_nonzero_before_subscribing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    missing_cache_file = tmp_path / "no_such_cache.json"
    monkeypatch.setattr(runner_mod, "build_runtime_watchlist", lambda *a, **kw: ({}, _watchlist_report()))
    monkeypatch.setattr(runner_mod, "watchlist_addresses_for_subscription", lambda wl: ([], False))
    monkeypatch.setattr(runner_mod, "watchlist_v4_pool_ids", lambda wl: [])
    monkeypatch.setattr(runner_mod, "load_v2_fee_table", lambda *a, **kw: {})
    # load_provider_config deliberately NOT stubbed -- if --require-tax-cache
    # fails to fire, main() would go on to call it (a real network config
    # loader) and fail for an unrelated reason, which would make a broken
    # gate look like a pass.
    monkeypatch.setattr(sys, "argv", [
        "runner.py",
        "--registry-file", str(tmp_path / "registry.json"),
        "--liquidity-state-file", str(tmp_path / "liq.json"),
        "--out", str(tmp_path / "shadow_orders.jsonl"),
        "--max-runtime-seconds", "1",
        "--cu-budget", "100",
        "--tax-cache-file", str(missing_cache_file),
        "--require-tax-cache",
    ])

    with pytest.raises(SystemExit) as exc_info:
        runner_mod.main()
    assert exc_info.value.code == 1


def test_require_tax_cache_off_by_default_does_not_exit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Default behavior unchanged: a missing cache without --require-tax-cache
    must NOT exit (it only logs the ERROR line and sets the stats flag)."""
    missing_cache_file = tmp_path / "no_such_cache.json"
    out_file = _patch_runner_for_real_loop(
        monkeypatch, tmp_path,
        extra_argv=["--tax-cache-file", str(missing_cache_file), "--max-runtime-seconds", "0.2"],
    )
    saved_handlers = _save_and_restore_signal_handlers()
    try:
        runner_mod.main()  # must not raise SystemExit
    finally:
        _restore_signal_handlers(saved_handlers)
    assert (out_file.parent / "run_summary.json").exists()


# ---------------------------------------------------------------------------
# preflight_tax_cache.py
# ---------------------------------------------------------------------------

def _cache_with(entries: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    cache = tax_cache_mod._empty_cache()
    cache["tax_results"] = entries
    return cache


def test_preflight_exits_2_on_missing_cache(tmp_path: Path):
    report, exit_code = run_preflight(tax_cache_file=tmp_path / "nope.json")
    assert exit_code == 2
    assert report["error"] == "TAX_CACHE_MISSING_OR_EMPTY"


def test_preflight_exits_2_on_empty_cache(tmp_path: Path):
    cache_file = tmp_path / "cache.json"
    tax_cache_mod.save_cache_atomic(tax_cache_mod._empty_cache(), cache_file)
    report, exit_code = run_preflight(tax_cache_file=cache_file)
    assert exit_code == 2
    assert report["error"] == "TAX_CACHE_MISSING_OR_EMPTY"


def test_preflight_registry_coverage_math(tmp_path: Path):
    from datetime import datetime, timezone

    now = datetime(2026, 9, 28, 12, 0, 0, tzinfo=timezone.utc)
    fresh = now.isoformat()
    registry = {
        "pools": {
            "0xPoolA": {"status": "RESOLVED", "token0": "0xTokenA", "token1": "0xTokenB", "is_v3": False, "is_v4": False},
            "0xPoolB": {"status": "RESOLVED", "token0": "0xTokenC", "token1": "0xTokenD", "is_v3": False, "is_v4": False},
            "0xPoolUnresolved": {"status": "PENDING", "token0": "0xTokenE", "token1": "0xTokenF"},
        },
    }
    cache = _cache_with({
        tax_cache_mod.tax_result_key("0xTokenA", "V2_PAIR", "0xPoolA"): {
            "status": "OK", "deficit_bps": 5.0, "rule_version": 1, "probed_at_utc": fresh,
        },
        tax_cache_mod.tax_result_key("0xTokenB", "V2_PAIR", "0xPoolA"): {
            "status": "OK", "deficit_bps": 0.0, "rule_version": 1, "probed_at_utc": fresh,
        },
        # PoolB's tokens: never probed -- both misses.
    })
    result = registry_coverage(cache, registry, now_utc=now)
    assert result["resolved_pools"] == 2  # unresolved pool excluded
    assert result["total_lookups"] == 4  # 2 tokens x 2 resolved pools
    assert result["known_lookups"] == 2
    assert result["coverage_ratio"] == 0.5


def test_preflight_registry_coverage_expired_entry_counts_as_miss(tmp_path: Path):
    from datetime import datetime, timedelta, timezone

    now = datetime(2026, 9, 28, 12, 0, 0, tzinfo=timezone.utc)
    stale = (now - timedelta(hours=25)).isoformat()  # older than the 24h TTL
    registry = {"pools": {"0xPoolA": {"status": "RESOLVED", "token0": "0xTokenA", "token1": "0xTokenB", "is_v3": False, "is_v4": False}}}
    cache = _cache_with({
        tax_cache_mod.tax_result_key("0xTokenA", "V2_PAIR", "0xPoolA"): {
            "status": "OK", "deficit_bps": 5.0, "rule_version": 1, "probed_at_utc": stale,
        },
    })
    result = registry_coverage(cache, registry, now_utc=now)
    assert result["known_lookups"] == 0  # TTL-expired -- treated as a miss, exactly like get_cached_tax_result


def test_preflight_registry_coverage_rule_version_mismatch_counts_as_miss(tmp_path: Path):
    from datetime import datetime, timezone

    now = datetime(2026, 9, 28, 12, 0, 0, tzinfo=timezone.utc)
    registry = {"pools": {"0xPoolA": {"status": "RESOLVED", "token0": "0xTokenA", "token1": "0xTokenB", "is_v3": False, "is_v4": False}}}
    cache = _cache_with({
        tax_cache_mod.tax_result_key("0xTokenA", "V2_PAIR", "0xPoolA"): {
            "status": "OK", "deficit_bps": 5.0, "rule_version": 999, "probed_at_utc": now.isoformat(),
        },
    })
    result = registry_coverage(cache, registry, now_utc=now)
    assert result["known_lookups"] == 0


def test_tok_base_from_pair_matches_quote_signal_rule():
    assert _tok_base_from_pair("0xBASE", USDG_ADDR) == "0xBASE"
    assert _tok_base_from_pair(USDG_ADDR, "0xBASE") == "0xBASE"
    assert _tok_base_from_pair("0xBASE", USDC_ADDR) == "0xBASE"
    assert _tok_base_from_pair("0xBASE", WETH_ADDR) == "0xBASE"
    assert _tok_base_from_pair("0xFOO", "0xBAR") is None  # neither leg priceable


def test_venue_leg_matches_recipient_kind_and_addr_for_leg():
    from tools.shadow.pool_watchlist import V4_POOL_MANAGER_ADDRESS
    from tools.shadow.quote import TAXV34_PROBE_RULE_VERSION, V2_TAX_PROBE_RULE_VERSION, _recipient_kind_and_addr_for_leg

    assert _venue_leg("v2", "0xpool") == ("V2_PAIR", "0xpool", V2_TAX_PROBE_RULE_VERSION)
    assert _venue_leg("v3", "0xpool") == _recipient_kind_and_addr_for_leg({"is_v3": True}, "0xpool")
    assert _venue_leg("v4", "0xpool") == ("V4_POOLMANAGER", V4_POOL_MANAGER_ADDRESS, TAXV34_PROBE_RULE_VERSION)


def test_preflight_replay_coverage_math():
    from datetime import datetime, timezone

    now = datetime(2026, 9, 28, 12, 0, 0, tzinfo=timezone.utc)
    fresh = now.isoformat()
    orders = [
        {  # both legs known
            "pair_token0": "0xBASE1", "pair_token1": USDG_ADDR,
            "pool_cheap": "0xpoolcheap1", "pool_expensive": "0xpoolexp1",
            "venue_cheap": "v2", "venue_expensive": "v2",
        },
        {  # one leg missing -> UNKNOWN
            "pair_token0": "0xBASE2", "pair_token1": USDG_ADDR,
            "pool_cheap": "0xpoolcheap2", "pool_expensive": "0xpoolexp2",
            "venue_cheap": "v2", "venue_expensive": "v2",
        },
        {  # unpriced pair -- skipped entirely, not counted as a miss
            "pair_token0": "0xFOO", "pair_token1": "0xBAR",
            "pool_cheap": "0xpoolcheap3", "pool_expensive": "0xpoolexp3",
            "venue_cheap": "v2", "venue_expensive": "v2",
        },
    ]
    cache = _cache_with({
        tax_cache_mod.tax_result_key("0xBASE1", "V2_PAIR", "0xpoolcheap1"): {
            "status": "OK", "deficit_bps": 1.0, "rule_version": 1, "probed_at_utc": fresh,
        },
        tax_cache_mod.tax_result_key("0xBASE1", "V2_PAIR", "0xpoolexp1"): {
            "status": "OK", "deficit_bps": 2.0, "rule_version": 1, "probed_at_utc": fresh,
        },
        tax_cache_mod.tax_result_key("0xBASE2", "V2_PAIR", "0xpoolcheap2"): {
            "status": "OK", "deficit_bps": 1.0, "rule_version": 1, "probed_at_utc": fresh,
        },
        # 0xBASE2's expensive leg is intentionally never probed.
    })
    result = replay_coverage(cache, orders, now_utc=now)
    assert result["orders_considered"] == 2
    assert result["orders_would_be_known"] == 1
    assert result["orders_skipped_unpriced_pair"] == 1
    assert result["coverage_ratio"] == 0.5
