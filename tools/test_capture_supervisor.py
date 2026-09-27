#!/usr/bin/env python3
"""
Unit tests for ATS Capture Supervisor (tools/capture_supervisor.py)
Validates cursor continuation, run-id incrementation, rate limiting, dry-run safety,
disk watermarks, inter-round pacing, exponential backoff, and halting behaviors.
"""

import os
import sys
import json
import pytest
from pathlib import Path
from unittest.mock import MagicMock

# Add project root to sys.path
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

if sys.version_info >= (3, 11):
    import tomllib
else:
    import tomli as tomllib

from tools.capture_supervisor import (
    get_previous_cursor,
    get_next_run_id,
    ensure_capture_config,
    check_disk_watermark,
    calculate_backoff_seconds,
    calculate_inter_round_wait,
    build_capture_command,
    run_supervisor,
    EXIT_DISK_WATERMARK_EXCEEDED,
)

# Authentic slice from reports/audit8/overnight/overnight-w0014/CAPTURE_SUMMARY.json
W0014_SUMMARY_SLICE = {
    "bytes_captured": 127559223,
    "coverage_status": "PARTIAL_COVERAGE",
    "end_block": 70576997,
    "http_429_count": 0,
    "last_durable_block": 70576882,
    "last_observed_head": 70576997,
    "live_pnl": None,
    "market_ready": False,
    "message": "PARTIAL_CAPTURE: 73 records captured across 14 segment(s)",
    "next_block": 70576883,
    "pending_backlog_blocks": 115,
    "records_captured": 73,
    "requested_start_block": 70564531,
    "rpc_requests_count": 73,
    "run_id": "overnight-w0014",
    "segments_created": 14,
    "start_block": 70564531,
    "status": "PARTIAL_CAPTURE",
    "stop_reason": "STOP_REASON_DURATION_REACHED",
}


def setup_mock_workspace(tmp_path: Path, with_w14_cursor: bool = True) -> Path:
    cfg_dir = tmp_path / "config"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    (cfg_dir / "topics.toml").write_text("[swaps]\n")
    (cfg_dir / "rh-observation.live.toml").write_text(
        'schema_version = "ats-runtime/1.1"\n'
        'profile = "READONLY_CAPTURE"\n'
        'chain_id = 4663\n'
        'database = "data/observation/ats.sqlite"\n'
        'listen = "127.0.0.1:8787"\n'
        '[[rates]]\n'
        'id = "rh-rpc-rate"\n'
        'minimum_interval_ms = 5000\n'
    )

    if with_w14_cursor:
        w14_dir = tmp_path / "reports" / "audit8" / "overnight" / "overnight-w0014"
        w14_dir.mkdir(parents=True, exist_ok=True)
        summary_file = w14_dir / "CAPTURE_SUMMARY.json"
        with open(summary_file, "w", encoding="utf-8") as f:
            json.dump(W0014_SUMMARY_SLICE, f)

    return tmp_path


def test_cursor_reading_from_summary(tmp_path):
    """Verifies reading next_block from CAPTURE_SUMMARY.json."""
    reports_dir = tmp_path / "reports" / "audit8" / "overnight"
    w14_dir = reports_dir / "overnight-w0014"
    w14_dir.mkdir(parents=True)

    summary_file = w14_dir / "CAPTURE_SUMMARY.json"
    with open(summary_file, "w", encoding="utf-8") as f:
        json.dump(W0014_SUMMARY_SLICE, f)

    prev_run, next_b = get_previous_cursor(reports_dir)
    assert prev_run == "overnight-w0014"
    assert next_b == 70576883


def test_cursor_fallback_to_budget(tmp_path):
    """Verifies reading next_block from BUDGET_USAGE.json when summary is absent."""
    reports_dir = tmp_path / "reports" / "audit8" / "overnight"
    w10_dir = reports_dir / "overnight-w0010"
    w10_dir.mkdir(parents=True)

    budget_file = w10_dir / "BUDGET_USAGE.json"
    with open(budget_file, "w", encoding="utf-8") as f:
        json.dump({"next_block": 70500123, "budget_exhausted": False}, f)

    prev_run, next_b = get_previous_cursor(reports_dir)
    assert prev_run == "overnight-w0010"
    assert next_b == 70500123


def test_run_id_auto_increment_and_non_overwrite(tmp_path):
    """Verifies run-id auto-increments and avoids collisions across reports and raw_capture."""
    reports_dir = tmp_path / "reports" / "audit8" / "overnight"
    raw_dir = tmp_path / "data" / "raw_capture"
    reports_dir.mkdir(parents=True)
    raw_dir.mkdir(parents=True)

    (reports_dir / "overnight-w0014").mkdir()
    (raw_dir / "overnight-w0015").mkdir()

    next_run = get_next_run_id(reports_dir, raw_dir)
    assert next_run == "overnight-w0016"


def test_rate_limit_interval_safety(tmp_path):
    """Verifies that capture config enforces minimum_interval_ms >= 5000 (0.20 req/s)."""
    cfg_dir = tmp_path / "config"
    cfg_dir.mkdir()
    base_cfg = cfg_dir / "rh-observation.live.toml"

    base_cfg.write_text(
        'schema_version = "ats-runtime/1.1"\n'
        'profile = "READONLY_CAPTURE"\n'
        'chain_id = 4663\n'
        'database = "data/observation/ats.sqlite"\n'
        'listen = "127.0.0.1:8787"\n'
        '[[rates]]\n'
        'id = "rh-rpc-rate"\n'
        'minimum_interval_ms = 4000\n'
    )

    out_cfg, effective_interval = ensure_capture_config(tmp_path, base_config_path=base_cfg, min_interval_ms=5000)
    assert effective_interval == 5000

    with open(out_cfg, "rb") as f:
        data = tomllib.load(f)
    rates = data.get("rates", [])
    rh_rate = next((r for r in rates if r.get("id") == "rh-rpc-rate"), None)
    assert rh_rate is not None
    assert rh_rate["minimum_interval_ms"] >= 5000

    with pytest.raises(ValueError):
        ensure_capture_config(tmp_path, base_config_path=base_cfg, min_interval_ms=3000)


def test_dry_run_execution(tmp_path):
    """Verifies that --dry-run prints plan without creating log or running subprocess."""
    setup_mock_workspace(tmp_path, with_w14_cursor=True)

    exit_code = run_supervisor(workspace_root=tmp_path, dry_run=True)
    assert exit_code == 0

    sup_log = tmp_path / "logs" / "capture_supervisor.jsonl"
    assert not sup_log.exists()


def test_dry_run_cursor_missing(tmp_path):
    """Verifies that --dry-run gracefully reports missing cursor without subprocess execution."""
    setup_mock_workspace(tmp_path, with_w14_cursor=False)

    exit_code = run_supervisor(workspace_root=tmp_path, dry_run=True)
    assert exit_code == 0


def test_disk_watermark_halt(tmp_path):
    """R18-O1: supervisor halts with a distinct non-zero exit code (not 0) when
    available disk space is under watermark, so systemd's OnFailure=ats-notify@%n
    actually fires once the unit's restart budget is exhausted -- unlike
    HALTED_CONSECUTIVE_FAILURES / HALTED_CURSOR_LOST, which stay exit 0 by
    design (see module docstring)."""
    setup_mock_workspace(tmp_path, with_w14_cursor=True)

    exit_code = run_supervisor(
        workspace_root=tmp_path,
        dry_run=False,
        min_disk_free_gb=999999.0
    )
    assert exit_code == EXIT_DISK_WATERMARK_EXCEEDED
    assert exit_code != 0

    sup_log = tmp_path / "logs" / "capture_supervisor.jsonl"
    assert sup_log.exists()
    lines = sup_log.read_text().strip().splitlines()
    assert len(lines) == 1
    rec = json.loads(lines[0])
    assert rec["stop_reason"] == "DISK_WATERMARK_EXCEEDED"
    assert rec["status"] == "HALTED"
    assert rec["exit_code"] == EXIT_DISK_WATERMARK_EXCEEDED


def test_build_capture_command_validation(tmp_path):
    """Verifies that build_capture_command enforces valid start_block and rejects missing/invalid blocks."""
    ats_bin = tmp_path / "ats"
    cfg = tmp_path / "cfg.toml"
    out_dir = tmp_path / "out"
    topics = tmp_path / "topics.toml"

    # Valid start block
    cmd = build_capture_command(ats_bin, cfg, out_dir, topics, "overnight-w0015", 70576883)
    assert "--start-block" in cmd
    assert cmd[cmd.index("--start-block") + 1] == "70576883"

    # Invalid start blocks
    with pytest.raises(ValueError):
        build_capture_command(ats_bin, cfg, out_dir, topics, "overnight-w0015", None)
    with pytest.raises(ValueError):
        build_capture_command(ats_bin, cfg, out_dir, topics, "overnight-w0015", 0)
    with pytest.raises(ValueError):
        build_capture_command(ats_bin, cfg, out_dir, topics, "overnight-w0015", -5)


def test_inter_round_pacing_wait(tmp_path, monkeypatch):
    """
    Verifies that after each successful run, supervisor waits max(min_interval_ms/1000, 10)
    before launching the next run. Uses authentic w0014 summary slice.
    """
    setup_mock_workspace(tmp_path, with_w14_cursor=True)
    sleep_calls = []
    monkeypatch.setattr("time.sleep", lambda s: sleep_calls.append(s))

    def mock_popen(cmd, **kwargs):
        run_id = cmd[cmd.index("--run-id") + 1]
        out_dir = Path(cmd[cmd.index("--out-dir") + 1])
        run_dir = out_dir / run_id
        run_dir.mkdir(parents=True, exist_ok=True)

        summary = dict(W0014_SUMMARY_SLICE)
        summary["run_id"] = run_id
        summary["next_block"] = 70577000
        (run_dir / "CAPTURE_SUMMARY.json").write_text(json.dumps(summary))

        proc = MagicMock()
        proc.stdout = iter(["[mock] capture complete"])
        proc.wait = MagicMock()
        proc.returncode = 0
        return proc

    monkeypatch.setattr("subprocess.Popen", mock_popen)

    # Test with min_interval_ms = 5000 -> wait max(5, 10) = 10.0s
    exit_code = run_supervisor(
        workspace_root=tmp_path,
        max_runs=2,
        min_interval_ms=5000,
        min_disk_free_gb=0.1,
    )
    assert exit_code == 0
    assert len(sleep_calls) == 1
    assert sleep_calls[0] == 10.0

    # Test calculation helper directly
    assert calculate_inter_round_wait(5000) == 10.0
    assert calculate_inter_round_wait(8000) == 10.0
    assert calculate_inter_round_wait(15000) == 15.0


def test_backoff_on_subprocess_nonzero_exit(tmp_path, monkeypatch):
    """
    Verifies that non-zero exit code triggers exponential backoff (60s on 1st failure).
    """
    setup_mock_workspace(tmp_path, with_w14_cursor=True)
    sleep_calls = []
    monkeypatch.setattr("time.sleep", lambda s: sleep_calls.append(s))

    def mock_popen_fail(cmd, **kwargs):
        proc = MagicMock()
        proc.stdout = iter(["[mock] error occurred"])
        proc.wait = MagicMock()
        proc.returncode = 1
        return proc

    monkeypatch.setattr("subprocess.Popen", mock_popen_fail)

    exit_code = run_supervisor(
        workspace_root=tmp_path,
        max_runs=2,
        min_disk_free_gb=0.1,
    )
    assert exit_code == 0
    assert len(sleep_calls) >= 1
    assert sleep_calls[0] == 60.0

    sup_log = tmp_path / "logs" / "capture_supervisor.jsonl"
    lines = sup_log.read_text().strip().splitlines()
    assert len(lines) >= 1
    rec = json.loads(lines[0])
    assert rec["status"] == "FAILED"
    assert rec["exit_code"] == 1


def test_backoff_on_missing_summary(tmp_path, monkeypatch):
    """
    Verifies that missing summary file triggers exponential backoff (60s on 1st failure).
    """
    setup_mock_workspace(tmp_path, with_w14_cursor=True)
    sleep_calls = []
    monkeypatch.setattr("time.sleep", lambda s: sleep_calls.append(s))

    def mock_popen_no_summary(cmd, **kwargs):
        proc = MagicMock()
        proc.stdout = iter(["[mock] exit 0 but no summary written"])
        proc.wait = MagicMock()
        proc.returncode = 0
        return proc

    monkeypatch.setattr("subprocess.Popen", mock_popen_no_summary)

    exit_code = run_supervisor(
        workspace_root=tmp_path,
        max_runs=2,
        min_disk_free_gb=0.1,
    )
    assert exit_code == 0
    assert len(sleep_calls) >= 1
    assert sleep_calls[0] == 60.0

    sup_log = tmp_path / "logs" / "capture_supervisor.jsonl"
    lines = sup_log.read_text().strip().splitlines()
    rec = json.loads(lines[0])
    assert rec["status"] == "FAILED"
    assert rec["stop_reason"] == "SUMMARY_MISSING"


def test_backoff_progression_calculation():
    """Verifies exponential backoff calculation: 60, 120, 240, 480, capped at 900."""
    assert calculate_backoff_seconds(1) == 60.0
    assert calculate_backoff_seconds(2) == 120.0
    assert calculate_backoff_seconds(3) == 240.0
    assert calculate_backoff_seconds(4) == 480.0
    assert calculate_backoff_seconds(5) == 900.0
    assert calculate_backoff_seconds(6) == 900.0


def test_halt_on_consecutive_failures(tmp_path, monkeypatch):
    """
    Verifies that after 5 consecutive failures, supervisor logs HALTED_CONSECUTIVE_FAILURES
    and exits with return code 0.
    """
    setup_mock_workspace(tmp_path, with_w14_cursor=True)
    sleep_calls = []
    monkeypatch.setattr("time.sleep", lambda s: sleep_calls.append(s))

    def mock_popen_fail(cmd, **kwargs):
        proc = MagicMock()
        proc.stdout = iter(["[mock] fail"])
        proc.wait = MagicMock()
        proc.returncode = 1
        return proc

    monkeypatch.setattr("subprocess.Popen", mock_popen_fail)

    exit_code = run_supervisor(
        workspace_root=tmp_path,
        max_runs=10,
        min_disk_free_gb=0.1,
    )
    assert exit_code == 0
    # Failures 1..4 slept [60, 120, 240, 480]; 5th failure halts immediately
    assert sleep_calls == [60.0, 120.0, 240.0, 480.0]

    sup_log = tmp_path / "logs" / "capture_supervisor.jsonl"
    lines = sup_log.read_text().strip().splitlines()
    # 5 failed attempts + 1 HALTED entry
    assert len(lines) == 6
    final_rec = json.loads(lines[-1])
    assert final_rec["status"] == "HALTED"
    assert final_rec["stop_reason"] == "HALTED_CONSECUTIVE_FAILURES"
    assert final_rec["exit_code"] == 0


def test_halt_on_initial_cursor_lost(tmp_path, monkeypatch):
    """
    Verifies that if no trusted next_block can be determined initially, supervisor
    refuses to start unanchored, logs HALTED_CURSOR_LOST, and exits with code 0.
    """
    setup_mock_workspace(tmp_path, with_w14_cursor=False)

    popen_called = []
    monkeypatch.setattr("subprocess.Popen", lambda *a, **k: popen_called.append(True))

    exit_code = run_supervisor(
        workspace_root=tmp_path,
        dry_run=False,
        min_disk_free_gb=0.1,
    )
    assert exit_code == 0
    assert len(popen_called) == 0

    sup_log = tmp_path / "logs" / "capture_supervisor.jsonl"
    assert sup_log.exists()
    lines = sup_log.read_text().strip().splitlines()
    assert len(lines) == 1
    rec = json.loads(lines[0])
    assert rec["status"] == "HALTED"
    assert rec["stop_reason"] == "HALTED_CURSOR_LOST"
    assert rec["exit_code"] == 0


def test_halt_on_cursor_lost_after_run(tmp_path, monkeypatch):
    """
    Verifies that if a completed run's summary lacks a valid next_block, supervisor
    logs HALTED_CURSOR_LOST (with previous run_id) and exits with code 0.
    """
    setup_mock_workspace(tmp_path, with_w14_cursor=True)

    def mock_popen(cmd, **kwargs):
        run_id = cmd[cmd.index("--run-id") + 1]
        out_dir = Path(cmd[cmd.index("--out-dir") + 1])
        run_dir = out_dir / run_id
        run_dir.mkdir(parents=True, exist_ok=True)

        summary = dict(W0014_SUMMARY_SLICE)
        summary["run_id"] = run_id
        summary["next_block"] = None  # Lost cursor!
        (run_dir / "CAPTURE_SUMMARY.json").write_text(json.dumps(summary))

        proc = MagicMock()
        proc.stdout = iter(["[mock] capture finished with null next_block"])
        proc.wait = MagicMock()
        proc.returncode = 0
        return proc

    monkeypatch.setattr("subprocess.Popen", mock_popen)

    exit_code = run_supervisor(
        workspace_root=tmp_path,
        max_runs=3,
        min_disk_free_gb=0.1,
    )
    assert exit_code == 0

    sup_log = tmp_path / "logs" / "capture_supervisor.jsonl"
    lines = sup_log.read_text().strip().splitlines()
    assert len(lines) == 2
    halt_rec = json.loads(lines[-1])
    assert halt_rec["status"] == "HALTED"
    assert halt_rec["stop_reason"] == "HALTED_CURSOR_LOST"
    assert halt_rec["prev_run_id"] == "overnight-w0015"
    assert halt_rec["exit_code"] == 0
