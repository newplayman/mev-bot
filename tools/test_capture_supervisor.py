#!/usr/bin/env python3
"""
Unit tests for ATS Capture Supervisor (tools/capture_supervisor.py)
Validates cursor continuation, run-id incrementation, rate limiting, dry-run safety, and disk watermarks.
"""

import os
import sys
import json
import pytest
from pathlib import Path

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
    run_supervisor,
)


def test_cursor_reading_from_summary(tmp_path):
    """Verifies reading next_block from CAPTURE_SUMMARY.json."""
    reports_dir = tmp_path / "reports" / "audit8" / "overnight"
    w14_dir = reports_dir / "overnight-w0014"
    w14_dir.mkdir(parents=True)

    summary_file = w14_dir / "CAPTURE_SUMMARY.json"
    with open(summary_file, "w", encoding="utf-8") as f:
        json.dump({"run_id": "overnight-w0014", "next_block": 70576883, "status": "PARTIAL_CAPTURE"}, f)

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

    # reports has w0014
    (reports_dir / "overnight-w0014").mkdir()
    # raw_dir already has w0015
    (raw_dir / "overnight-w0015").mkdir()

    # Next run must be w0016 to prevent overwrite
    next_run = get_next_run_id(reports_dir, raw_dir)
    assert next_run == "overnight-w0016"


def test_rate_limit_interval_safety(tmp_path):
    """Verifies that capture config enforces minimum_interval_ms >= 5000 (0.20 req/s)."""
    cfg_dir = tmp_path / "config"
    cfg_dir.mkdir()
    base_cfg = cfg_dir / "rh-observation.live.toml"

    # Base config has old 4000ms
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

    # Parse resulting config and assert minimum_interval_ms is >= 5000
    with open(out_cfg, "rb") as f:
        data = tomllib.load(f)
    rates = data.get("rates", [])
    rh_rate = next((r for r in rates if r.get("id") == "rh-rpc-rate"), None)
    assert rh_rate is not None
    assert rh_rate["minimum_interval_ms"] >= 5000

    # Test rejecting unsafe sub-5000 intervals
    with pytest.raises(ValueError):
        ensure_capture_config(tmp_path, base_config_path=base_cfg, min_interval_ms=3000)


def test_dry_run_execution(tmp_path):
    """Verifies that --dry-run prints plan without creating log or running subprocess."""
    # Setup minimal mock workspace
    cfg_dir = tmp_path / "config"
    cfg_dir.mkdir()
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

    exit_code = run_supervisor(workspace_root=tmp_path, dry_run=True)
    assert exit_code == 0

    # Confirm supervisor log was NOT created during dry-run
    sup_log = tmp_path / "logs" / "capture_supervisor.jsonl"
    assert not sup_log.exists()


def test_disk_watermark_halt(tmp_path):
    """Verifies that supervisor halts when available disk space is under watermark."""
    cfg_dir = tmp_path / "config"
    cfg_dir.mkdir()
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

    # Set impossible watermark (999,999 GB free required)
    exit_code = run_supervisor(
        workspace_root=tmp_path,
        dry_run=False,
        min_disk_free_gb=999999.0
    )
    assert exit_code == 1

    # Verify log entry records DISK_WATERMARK_EXCEEDED
    sup_log = tmp_path / "logs" / "capture_supervisor.jsonl"
    assert sup_log.exists()
    lines = sup_log.read_text().strip().splitlines()
    assert len(lines) == 1
    rec = json.loads(lines[0])
    assert rec["stop_reason"] == "DISK_WATERMARK_EXCEEDED"
    assert rec["status"] == "HALTED"
