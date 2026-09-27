#!/usr/bin/env python3
"""
tools/test_shadow_stats_snapshot.py -- R20 unit tests for periodic stats snapshots
and snapshot_delta helper.

Validates:
1. Snapshot line appended at configured interval (injected clock / fake time).
2. Disabled when stats_snapshot_interval_seconds == 0.
3. Write-error path logs once and increments stats.stats_snapshot_write_errors without raising.
4. Final snapshot written on shutdown before run_summary.json.
5. snapshot_delta: missing or empty file -> exit code 2.
6. snapshot_delta: window math (normal window vs truncated window).
7. snapshot_delta: anomaly threshold boundary.
8. snapshot_delta: anti-fabrication rules (flippable conclusion, explicit degradation).
"""
from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace
from typing import Any, Dict, List, Optional

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.shadow.pipeline import PipelineConfig, SignalPipeline
from tools.shadow.runner import main as runner_main
from tools.shadow.shadow_order import AtomicRotatingJsonlWriter
from tools.shadow.snapshot_delta import compute_snapshot_delta, resolve_snapshot_file


class _FakeHttpClient:
    def __init__(self):
        self.request_count = 0

    def call_raw(self, method: str, params: list) -> Dict[str, Any]:
        self.request_count += 1
        return {"ok": True, "result": "0x1"}


def _build_dummy_pipeline(
    tmp_path: Path,
    interval_seconds: float = 300.0,
    snapshot_path: Optional[Path] = None,
) -> SignalPipeline:
    orders_path = tmp_path / "orders.jsonl"
    writer = AtomicRotatingJsonlWriter(orders_path)
    actual_snapshot_path = snapshot_path if snapshot_path is not None else (tmp_path / "stats_snapshots.jsonl")
    config = PipelineConfig(
        stats_snapshot_path=actual_snapshot_path,
        stats_snapshot_interval_seconds=interval_seconds,
        eth_price_usd=3000.0,
        base_fee_wei=1_000_000_000,
        run_mode="live",
        run_id="test",
    )
    return SignalPipeline(
        watchlist={},
        client=_FakeHttpClient(),
        writer=writer,
        config=config,
    )


def test_stats_snapshot_appended_at_interval(tmp_path: Path):
    pipeline = _build_dummy_pipeline(tmp_path, interval_seconds=300.0)
    snap_path = tmp_path / "stats_snapshots.jsonl"
    start_m = pipeline._start_monotonic

    # t0: just started, interval not elapsed
    res = pipeline._maybe_write_stats_snapshot(now_monotonic=start_m)
    assert res is False
    assert not snap_path.exists()

    # t1: halfway through interval (150s)
    res = pipeline._maybe_write_stats_snapshot(now_monotonic=start_m + 150.0)
    assert res is False
    assert not snap_path.exists()

    # t2: 300s elapsed -> writes line 1
    res = pipeline._maybe_write_stats_snapshot(now_monotonic=start_m + 300.0)
    assert res is True
    assert snap_path.exists()

    lines = [json.loads(line) for line in snap_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert len(lines) == 1
    rec1 = lines[0]
    assert rec1["elapsed_s"] == 300.0
    assert "ts_utc" in rec1
    # Verify ISO timestamp format parseable
    dt1 = datetime.fromisoformat(rec1["ts_utc"])
    assert dt1.tzinfo is not None
    assert rec1["schema_version"] == "r18-run-summary/1.0"
    assert "stats" in rec1
    assert "quotes_attempted" in rec1["stats"]

    # t3: 450s elapsed -> not enough for second interval
    res = pipeline._maybe_write_stats_snapshot(now_monotonic=start_m + 450.0)
    assert res is False
    assert len(snap_path.read_text(encoding="utf-8").splitlines()) == 1

    # t4: 600s elapsed -> writes line 2
    pipeline.stats.quotes_attempted += 42
    res = pipeline._maybe_write_stats_snapshot(now_monotonic=start_m + 600.0)
    assert res is True
    lines = [json.loads(line) for line in snap_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert len(lines) == 2
    assert lines[1]["elapsed_s"] == 600.0
    assert lines[1]["stats"]["quotes_attempted"] == 42

    pipeline.close()


def test_stats_snapshot_interval_boundary_survives_large_monotonic_base(tmp_path: Path):
    """R20 fix: `now - last < interval` is float-precision-fragile once
    time.monotonic()'s baseline is large (e.g. a long-uptime CI runner or
    host). This exact scenario (start_m=4194164.1105139875, +300.0s) was
    observed to fail in CI: `(start_m + 300.0) - start_m` evaluates to
    299.99999999953434, a few ULPs short of 300.0, so the old strict `<`
    comparison silently skipped the write. Pins the fix with the exact
    value that broke it, independent of whatever uptime the local/CI
    machine running this test happens to have."""
    pipeline = _build_dummy_pipeline(tmp_path, interval_seconds=300.0)
    snap_path = tmp_path / "stats_snapshots.jsonl"

    large_start_m = 4194164.1105139875
    pipeline._start_monotonic = large_start_m
    pipeline._last_stats_snapshot_monotonic = large_start_m

    res = pipeline._maybe_write_stats_snapshot(now_monotonic=large_start_m + 300.0)
    assert res is True
    assert snap_path.exists()

    pipeline.close()


def test_stats_snapshot_driven_by_on_new_head_and_handle_log(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    pipeline = _build_dummy_pipeline(tmp_path, interval_seconds=300.0)
    snap_path = tmp_path / "stats_snapshots.jsonl"
    start_m = pipeline._start_monotonic

    # Simulate on_new_head at t = start_m + 301.0
    current_time = start_m + 301.0
    monkeypatch.setattr("tools.shadow.pipeline.time.monotonic", lambda: current_time)

    # Calling on_new_head advances clock and triggers _maybe_write_stats_snapshot
    pipeline.on_new_head(block_number=100, received_monotonic_ns=int(current_time * 1e9))
    assert snap_path.exists()
    lines = [json.loads(line) for line in snap_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert len(lines) == 1

    # Advance time by another 300s -> t = start_m + 602.0, trigger via handle_log
    current_time = start_m + 602.0
    # Send a dummy undecodable log to tick handle_log
    pipeline.handle_log({"topics": [], "address": "0x1234"}, received_monotonic_ns=int(current_time * 1e9))
    lines = [json.loads(line) for line in snap_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert len(lines) == 2

    pipeline.close()


def test_stats_snapshot_disabled_at_zero(tmp_path: Path):
    pipeline = _build_dummy_pipeline(tmp_path, interval_seconds=0.0)
    snap_path = tmp_path / "stats_snapshots.jsonl"
    start_m = pipeline._start_monotonic

    # Neither periodic nor explicit call should write anything
    assert pipeline._maybe_write_stats_snapshot(now_monotonic=start_m + 1000.0) is False
    assert pipeline.write_stats_snapshot(now_monotonic=start_m + 1000.0) is None
    assert not snap_path.exists()

    pipeline.close()


def test_stats_snapshot_write_error_handled_cleanly(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    pipeline = _build_dummy_pipeline(tmp_path, interval_seconds=300.0)

    # Simulate write failure by making open fail or file handle write fail
    class FailingFile:
        def write(self, s: str):
            raise OSError("Disk write failed: simulated I/O error")

        def flush(self):
            pass

        def close(self):
            pass

    pipeline._stats_snapshot_fh = FailingFile()
    assert pipeline.stats.stats_snapshot_write_errors == 0
    assert pipeline._stats_snapshot_write_error_logged is False

    # Calling write_stats_snapshot must NOT raise
    res = pipeline.write_stats_snapshot()
    assert res is None
    assert pipeline.stats.stats_snapshot_write_errors == 1
    assert pipeline._stats_snapshot_write_error_logged is True

    # Second call should also fail gracefully without raising, increment error count, and keep logged flag True
    pipeline._stats_snapshot_fh = FailingFile()
    res = pipeline.write_stats_snapshot()
    assert res is None
    assert pipeline.stats.stats_snapshot_write_errors == 2

    pipeline.close()


def test_stats_snapshot_record_build_error_handled_cleanly(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """R20 fix: stats_summary()/timestamp math run OUTSIDE
    _write_stats_snapshot_line()'s try/except (they build the record that
    gets passed in), so they need their own exception guard. Simulates
    stats_summary() raising (e.g. a pathological value deep in
    PipelineStats) and asserts write_stats_snapshot still never raises,
    still counts+logs exactly like a write-path failure, and never touches
    the snapshot file."""
    pipeline = _build_dummy_pipeline(tmp_path, interval_seconds=300.0)
    snap_path = tmp_path / "stats_snapshots.jsonl"

    def _boom():
        raise RuntimeError("simulated stats_summary() failure")

    monkeypatch.setattr(pipeline, "stats_summary", _boom)

    assert pipeline.stats.stats_snapshot_write_errors == 0
    res = pipeline.write_stats_snapshot()
    assert res is None
    assert pipeline.stats.stats_snapshot_write_errors == 1
    assert pipeline._stats_snapshot_write_error_logged is True
    assert not snap_path.exists()

    # A second failure must not raise either, and keeps incrementing.
    res = pipeline.write_stats_snapshot()
    assert res is None
    assert pipeline.stats.stats_snapshot_write_errors == 2

    pipeline.close()


def _patch_runner_common(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, interval: float = 300.0):
    from tools.shadow import runner as runner_mod

    # Patch build_runtime_watchlist
    monkeypatch.setattr(
        runner_mod, "build_runtime_watchlist",
        lambda *a, **kw: ({}, {
            "watchlist_size": 0, "watchlist_v2_count": 0, "watchlist_v3_count": 0, "watchlist_v4_count": 0,
            "watchlist_mode": "arb-pairs", "prune": None,
            "after_prune": {"pricing_ref_pools": 1},
        }),
    )
    # Patch provider config
    monkeypatch.setattr(
        runner_mod, "load_provider_config",
        lambda *a, **kw: SimpleNamespace(ws_url="ws://127.0.0.1:8546", http_url="http://127.0.0.1:8545"),
    )
    # Patch HTTP client
    monkeypatch.setattr(runner_mod, "JsonRpcHttpClient", lambda *a, **kw: _FakeHttpClient())
    # Patch WsFeedRunner
    class _FakeWsFeed:
        def __init__(self, **kw):
            self.message_counts = {}
        async def run_forever(self, **kw):
            return None
        def health(self):
            return SimpleNamespace(logs_ws_state="WS_LIVE", seconds_since_last_logs_message=0.0)
    monkeypatch.setattr(runner_mod, "WsFeedRunner", _FakeWsFeed)
    def _fake_asyncio_run(coro):
        coro.close()
        return None

    monkeypatch.setattr(runner_mod.asyncio, "run", _fake_asyncio_run)

    out_file = tmp_path / "shadow_orders.jsonl"
    argv = [
        "runner.py",
        "--registry-file", str(tmp_path / "registry.json"),
        "--liquidity-state-file", str(tmp_path / "liq.json"),
        "--out", str(out_file),
        "--max-runtime-seconds", "1",
        "--cu-budget", "100",
        "--block-clock", "none",
        "--stats-snapshot-interval-seconds", str(interval),
    ]
    monkeypatch.setattr(sys, "argv", argv)


def test_stats_snapshot_final_on_shutdown(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    _patch_runner_common(monkeypatch, tmp_path, interval=300.0)
    runner_main()

    snap_path = tmp_path / "stats_snapshots.jsonl"
    run_summary_path = tmp_path / "run_summary.json"

    assert snap_path.exists()
    assert run_summary_path.exists()

    snap_lines = [json.loads(line) for line in snap_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert len(snap_lines) >= 1
    final_snap = snap_lines[-1]
    assert "ts_utc" in final_snap
    assert "stats" in final_snap

    summary_data = json.loads(run_summary_path.read_text(encoding="utf-8"))
    assert summary_data["schema_version"] == "r18-run-summary/1.0"
    assert "stats" in summary_data


def test_stats_snapshot_shutdown_disabled_at_zero(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    _patch_runner_common(monkeypatch, tmp_path, interval=0.0)
    runner_main()

    snap_path = tmp_path / "stats_snapshots.jsonl"
    run_summary_path = tmp_path / "run_summary.json"

    assert not snap_path.exists()
    assert run_summary_path.exists()


def test_snapshot_delta_missing_and_empty_file(tmp_path: Path):
    missing_dir = tmp_path / "nonexistent"

    # Missing file
    cmd_missing = [sys.executable, "-m", "tools.shadow.snapshot_delta", "--run-dir", str(missing_dir)]
    proc = subprocess.run(cmd_missing, capture_output=True, text=True)
    assert proc.returncode == 2
    assert "does not exist" in proc.stderr
    assert proc.stdout == ""  # Never print fake zero

    # Empty file
    empty_dir = tmp_path / "empty_dir"
    empty_dir.mkdir(parents=True, exist_ok=True)
    (empty_dir / "stats_snapshots.jsonl").write_text("", encoding="utf-8")
    cmd_empty = [sys.executable, "-m", "tools.shadow.snapshot_delta", "--run-dir", str(empty_dir)]
    proc = subprocess.run(cmd_empty, capture_output=True, text=True)
    assert proc.returncode == 2
    assert "empty" in proc.stderr
    assert proc.stdout == ""


def test_snapshot_delta_window_math_normal():
    # Synthetic snapshots: 5 snapshots spaced by 1800s (0.5h) across 7200s (2h)
    base_time = 1700000000.0
    snapshots = [
        {
            "ts_utc": datetime.fromtimestamp(base_time + i * 1800, tz=timezone.utc).isoformat(),
            "elapsed_s": i * 1800,
            "stats": {
                "quotes_attempted": 100 * (i + 1),
                "quote_fail_reasons": {
                    "MISSING_ETH_PRICE": i * 10,
                },
                "eth_price_never_set": False,
            },
        }
        for i in range(5)
    ]
    # latest is i=4 (ts = base + 7200s, quotes_attempted=500, MISSING_ETH_PRICE=40)
    # window = 3600s -> target is base + 7200 - 3600 = base + 3600 (i=2)
    # i=2 has quotes_attempted=300, MISSING_ETH_PRICE=20
    delta = compute_snapshot_delta(snapshots, window_seconds=3600.0, anomaly_threshold=50.0)

    assert delta["window_truncated"] is False
    assert delta["insufficient_snapshots"] is False
    assert delta["snapshot_count"] == 5
    assert delta["missing_eth_price_cumulative"] == 40
    assert delta["missing_eth_price_window_increase"] == 20  # 40 - 20
    assert delta["MISSING_ETH_PRICE_window_increase"] == 20
    assert delta["quotes_attempted_cumulative"] == 500
    assert delta["quotes_attempted_delta"] == 200  # 500 - 300
    assert delta["price_source_anomaly"] is False
    assert delta["eth_price_never_set"] is False
    assert "OK" in delta["conclusion"]


def test_snapshot_delta_window_truncated():
    # Only 3 snapshots spanning 600s total (requested window 3600s)
    base_time = 1700000000.0
    snapshots = [
        {
            "ts_utc": datetime.fromtimestamp(base_time + i * 300, tz=timezone.utc).isoformat(),
            "elapsed_s": i * 300,
            "stats": {
                "quotes_attempted": 50 * (i + 1),
                "quote_fail_reasons": {"MISSING_ETH_PRICE": i * 5},
                "eth_price_never_set": False,
            },
        }
        for i in range(3)
    ]
    delta = compute_snapshot_delta(snapshots, window_seconds=3600.0, anomaly_threshold=50.0)

    assert delta["window_truncated"] is True
    assert delta["window_seconds_requested"] == 3600.0
    assert delta["window_seconds_actual"] == 600.0
    assert delta["missing_eth_price_cumulative"] == 10
    assert delta["missing_eth_price_window_increase"] == 10  # 10 - 0 (baseline is first snapshot)
    assert delta["quotes_attempted_delta"] == 100  # 150 - 50
    assert delta["degraded_criteria"] is True
    assert any("window truncated" in note for note in delta["degradation_notes"])


def test_snapshot_delta_anomaly_threshold():
    base_time = 1700000000.0
    # Baseline at t0 has MISSING_ETH_PRICE = 0
    # Latest at t1 has MISSING_ETH_PRICE = 50 -> increase is 50 -> threshold 50: False (> 50 required)
    snap_t0 = {
        "ts_utc": datetime.fromtimestamp(base_time, tz=timezone.utc).isoformat(),
        "stats": {"quotes_attempted": 100, "quote_fail_reasons": {"MISSING_ETH_PRICE": 0}},
    }
    snap_t1 = {
        "ts_utc": datetime.fromtimestamp(base_time + 3600, tz=timezone.utc).isoformat(),
        "stats": {"quotes_attempted": 200, "quote_fail_reasons": {"MISSING_ETH_PRICE": 50}},
    }
    delta50 = compute_snapshot_delta([snap_t0, snap_t1], window_seconds=3600.0, anomaly_threshold=50.0)
    assert delta50["price_source_anomaly"] is False
    assert "OK" in delta50["conclusion"]

    # Now increase = 51 -> threshold 50: True
    snap_t1_anomaly = {
        "ts_utc": datetime.fromtimestamp(base_time + 3600, tz=timezone.utc).isoformat(),
        "stats": {"quotes_attempted": 200, "quote_fail_reasons": {"MISSING_ETH_PRICE": 51}},
    }
    delta51 = compute_snapshot_delta([snap_t0, snap_t1_anomaly], window_seconds=3600.0, anomaly_threshold=50.0)
    assert delta51["price_source_anomaly"] is True
    assert "ANOMALY" in delta51["conclusion"]


def test_snapshot_delta_anti_fabrication_rules():
    # 1. Conclusion flippable: when anomaly changes, string flips between OK and ANOMALY
    # 2. When eth_price_never_set is True, it appears in conclusion
    # 3. When single snapshot (insufficient), degradation is flagged explicitly
    base_time = 1700000000.0
    single_snap = [{
        "ts_utc": datetime.fromtimestamp(base_time, tz=timezone.utc).isoformat(),
        "stats": {"quotes_attempted": 10, "quote_fail_reasons": {"MISSING_ETH_PRICE": 2}, "eth_price_never_set": True},
    }]
    delta = compute_snapshot_delta(single_snap, window_seconds=3600.0, anomaly_threshold=50.0)
    assert delta["insufficient_snapshots"] is True
    assert delta["window_truncated"] is True
    assert delta["eth_price_never_set"] is True
    assert delta["missing_eth_price_window_increase"] == 0
    assert "CRITERIA_DEGRADED" in delta["conclusion"]
    assert "eth_price_never_set=True" in delta["conclusion"]


def test_snapshot_delta_counter_reset_mid_window():
    """stats_snapshots.jsonl is opened in append mode: if the runner crashes
    and is restarted against the SAME --out directory, the new process's
    PipelineStats counters restart at (near) 0 but keep appending into the
    same file. A naive latest-minus-baseline subtraction across that
    restart produces a negative, falsely-"OK" delta that HIDES real
    failures accrued after the restart. This asserts snapshot_delta detects
    the reset, reports it, and still surfaces the real (reset-safe,
    non-negative) post-restart increase rather than a misleading negative
    one -- proving the old naive subtraction (60 - 100 = -40, "OK") would
    have masked a genuine anomaly (60 new MISSING_ETH_PRICE failures after
    the restart, which IS over the threshold=50)."""
    base_time = 1700000000.0
    snapshots = [
        {  # t0: before crash -- baseline for a 3600s window ending at t2
            "ts_utc": datetime.fromtimestamp(base_time, tz=timezone.utc).isoformat(),
            "stats": {"quotes_attempted": 1000, "quote_fail_reasons": {"MISSING_ETH_PRICE": 100}},
        },
        {  # t1: process restarted -- counters reset to small values
            "ts_utc": datetime.fromtimestamp(base_time + 1800, tz=timezone.utc).isoformat(),
            "stats": {"quotes_attempted": 50, "quote_fail_reasons": {"MISSING_ETH_PRICE": 5}},
        },
        {  # t2: latest, post-restart activity accumulated
            "ts_utc": datetime.fromtimestamp(base_time + 3600, tz=timezone.utc).isoformat(),
            "stats": {"quotes_attempted": 800, "quote_fail_reasons": {"MISSING_ETH_PRICE": 60}},
        },
    ]
    delta = compute_snapshot_delta(snapshots, window_seconds=3600.0, anomaly_threshold=50.0)

    assert delta["window_truncated"] is False
    assert delta["counter_reset_detected"] is True
    assert delta["degraded_criteria"] is True
    assert any("counter reset" in note for note in delta["degradation_notes"])
    # Reset-safe: 5 (from the reset point) + (60 - 5) = 60, NOT 60 - 100 = -40.
    assert delta["missing_eth_price_window_increase"] == 60
    assert delta["quotes_attempted_delta"] == 800  # 50 + (800 - 50) = 800, not 800 - 1000 = -200
    assert delta["price_source_anomaly"] is True  # 60 > 50 -- would have been falsely False at -40
    assert "ANOMALY" in delta["conclusion"]
    assert "counter reset" in delta["conclusion"]


def test_snapshot_delta_cli_execution(tmp_path: Path):
    base_time = 1700000000.0
    snapshots = [
        {
            "ts_utc": datetime.fromtimestamp(base_time + i * 3600, tz=timezone.utc).isoformat(),
            "elapsed_s": i * 3600,
            "stats": {
                "quotes_attempted": 100 * (i + 1),
                "quote_fail_reasons": {"MISSING_ETH_PRICE": i * 60},
                "eth_price_never_set": False,
            },
        }
        for i in range(2)
    ]
    jsonl_path = tmp_path / "stats_snapshots.jsonl"
    with open(jsonl_path, "w", encoding="utf-8") as f:
        for s in snapshots:
            f.write(json.dumps(s) + "\n")

    cmd = [
        sys.executable, "-m", "tools.shadow.snapshot_delta",
        "--run-dir", str(tmp_path),
        "--window-seconds", "3600",
        "--anomaly-threshold", "50",
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    assert proc.returncode == 0
    out = json.loads(proc.stdout)
    assert out["price_source_anomaly"] is True
    assert out["missing_eth_price_window_increase"] == 60
    assert out["quotes_attempted_delta"] == 100
