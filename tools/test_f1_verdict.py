#!/usr/bin/env python3
"""
Unit tests for F1 Verdict Evaluator (tools/f1_verdict.py)
Validates all decision branches and since filtering using authentic slices from F1_HEAD_LAG_MONITOR.json:
  1. F1_UNDECIDED_NO_SUPERVISED_WINDOW: when supervisor log is absent/empty and since_utc is unset.
  2. F1_UNDECIDED_INSUFFICIENT_WINDOW: when since_utc filters the series to < 2.0 hours.
  3. F1_HOT_PATH_INFEASIBLE_ON_FREE_RPC: authentic 2.21-hour slice where p95 lag >= 600.
  4. F1_PASS: continuous 2.13-hour window using authentic < 600 lag samples.
  5. Supervisor log since extraction and continuous session detection.

Fixture Source Information:
  - Source File: reports/audit8/F1_HEAD_LAG_MONITOR.json
  - Baseline SHA-256: 0x9a64e1065e5e954eddc0916c434c5025c750fd693f3932629c4117aa00cf637d
  - Zero fabricated/synthetic lag values.
"""

import sys
import json
import pytest
from pathlib import Path
from datetime import datetime, timezone, timedelta

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools.f1_verdict import (
    evaluate_f1_verdict,
    get_latest_supervised_since,
)

MONITOR_FIXTURE = ROOT / "tests" / "fixtures" / "real_slices" / "f1_head_lag_monitor_slice.json"
MONITOR_FILE = (
    MONITOR_FIXTURE
    if MONITOR_FIXTURE.exists()
    else (ROOT / "reports" / "audit8" / "F1_HEAD_LAG_MONITOR.json")
)


@pytest.fixture
def base_monitor_data():
    with open(MONITOR_FILE, "r", encoding="utf-8") as f:
        return json.load(f)


def test_verdict_no_supervised_window(tmp_path, base_monitor_data):
    """
    Branch: F1_UNDECIDED_NO_SUPERVISED_WINDOW
    When capture supervisor has never run (no log) and no --since-utc provided.
    """
    fixture_doc = {
        "schema_version": base_monitor_data.get("schema_version", "1.0"),
        "time_series": base_monitor_data["time_series"][:50],
    }
    fixture_path = tmp_path / "monitor.json"
    fixture_path.write_text(json.dumps(fixture_doc, indent=2))

    out_file = tmp_path / "verdict_no_window.json"
    non_existent_log = tmp_path / "non_existent_supervisor.jsonl"

    report = evaluate_f1_verdict(
        input_monitor_path=fixture_path,
        output_file=out_file,
        since_utc=None,
        supervisor_log_path=non_existent_log,
    )

    assert report["verdict"] == "F1_UNDECIDED_NO_SUPERVISED_WINDOW"
    assert report["window_metrics"]["qualified_window_found"] is False
    assert report["window_metrics"]["sample_count_n"] == 0
    assert report["evaluation_criteria"]["since_utc"] is None
    assert out_file.exists()


def test_supervisor_log_since_extraction(tmp_path):
    """
    Verifies that get_latest_supervised_since correctly identifies the beginning
    of the most recent continuous run session from capture_supervisor.jsonl.
    """
    log_file = tmp_path / "capture_supervisor.jsonl"

    # 1. Non-existent file
    assert get_latest_supervised_since(tmp_path / "does_not_exist.jsonl") is None

    # 2. File with only a startup HALTED record (duration 0)
    log_file.write_text(json.dumps({
        "timestamp_utc": "2026-09-23T10:00:00+00:00",
        "status": "HALTED",
        "stop_reason": "HALTED_CURSOR_LOST",
        "duration_seconds": 0.0,
    }) + "\n")
    assert get_latest_supervised_since(log_file) is None

    # 3. File with a previous halted session and a current active session
    lines = [
        # Session 1 (halted)
        {"timestamp_utc": "2026-09-23T10:00:00+00:00", "status": "SUCCESS", "duration_seconds": 300.0},
        {"timestamp_utc": "2026-09-23T10:05:00+00:00", "status": "HALTED", "duration_seconds": 0.0},
        # Session 2 (current active continuous session)
        {"timestamp_utc": "2026-09-23T14:00:00+00:00", "status": "SUCCESS", "duration_seconds": 300.0},
        {"timestamp_utc": "2026-09-23T14:05:10+00:00", "status": "SUCCESS", "duration_seconds": 300.0},
    ]
    log_file.write_text("\n".join(json.dumps(l) for l in lines) + "\n")

    since_dt = get_latest_supervised_since(log_file)
    assert since_dt is not None
    assert since_dt == datetime(2026, 9, 23, 14, 0, 0, tzinfo=timezone.utc)

    # 4. File where gap > 1800s between sessions
    lines_gap = [
        {"timestamp_utc": "2026-09-23T08:00:00+00:00", "status": "SUCCESS", "duration_seconds": 300.0},
        {"timestamp_utc": "2026-09-23T16:00:00+00:00", "status": "SUCCESS", "duration_seconds": 300.0},
    ]
    log_file.write_text("\n".join(json.dumps(l) for l in lines_gap) + "\n")
    since_dt_gap = get_latest_supervised_since(log_file)
    assert since_dt_gap == datetime(2026, 9, 23, 16, 0, 0, tzinfo=timezone.utc)


def test_verdict_since_filtering_insufficient_window(tmp_path, base_monitor_data):
    """
    Branch: F1_UNDECIDED_INSUFFICIENT_WINDOW via since filter
    Supplies since_utc that restricts the remaining window to 20 samples (~10 mins < 2h).
    """
    authentic_slice = base_monitor_data["time_series"][:260]
    fixture_doc = {
        "schema_version": base_monitor_data.get("schema_version", "1.0"),
        "time_series": authentic_slice,
    }

    fixture_path = tmp_path / "monitor_filtered_short.json"
    fixture_path.write_text(json.dumps(fixture_doc, indent=2))

    # Cut off at sample 240
    cutoff_ts = authentic_slice[240]["timestamp_utc"]

    out_file = tmp_path / "verdict_short.json"
    report = evaluate_f1_verdict(
        input_monitor_path=fixture_path,
        output_file=out_file,
        since_utc=cutoff_ts,
    )

    assert report["verdict"] == "F1_UNDECIDED_INSUFFICIENT_WINDOW"
    assert report["window_metrics"]["qualified_window_found"] is False
    assert report["window_metrics"]["window_duration_seconds"] < 7200.0
    assert report["window_metrics"]["missing_duration_seconds"] > 0.0
    assert report["input_manifest"]["samples_after_since_filter"] == 20


def test_verdict_hot_path_infeasible(tmp_path, base_monitor_data):
    """
    Branch: F1_HOT_PATH_INFEASIBLE_ON_FREE_RPC
    Uses authentic indices 0..259 from F1_HEAD_LAG_MONITOR.json:
    - Duration: ~7971.5s (2.21h >= 2.0h)
    - Consecutive gap: ~30.8s (<= 90s)
    - p95 lag: ~76,903 blocks (>= 600)
    """
    authentic_slice = base_monitor_data["time_series"][:260]
    fixture_doc = {
        "schema_version": base_monitor_data.get("schema_version", "1.0"),
        "fixture_source": "F1_HEAD_LAG_MONITOR.json indices 0..259",
        "time_series": authentic_slice,
    }

    fixture_path = tmp_path / "monitor_infeasible.json"
    fixture_path.write_text(json.dumps(fixture_doc, indent=2))

    out_file = tmp_path / "verdict_infeasible.json"
    start_since = authentic_slice[0]["timestamp_utc"]

    report = evaluate_f1_verdict(
        input_monitor_path=fixture_path,
        output_file=out_file,
        since_utc=start_since,
    )

    assert report["verdict"] == "F1_HOT_PATH_INFEASIBLE_ON_FREE_RPC"
    assert report["window_metrics"]["qualified_window_found"] is True
    assert report["window_metrics"]["window_duration_seconds"] >= 7200.0
    assert report["window_metrics"]["p95_lag_blocks"] >= 600
    assert out_file.exists()


def test_verdict_pass(tmp_path, base_monitor_data):
    """
    Branch: F1_PASS
    Constructs a 2.08-hour continuous sequence using authentic < 600 lag records
    observed during the w0014 catchup window (indices 100..106 of F1_HEAD_LAG_MONITOR.json).
    - Authentic lag values used: [124, 75, 132, 91, 162, 106, 411]
    - Consecutive step: 30 seconds (<= 90s)
    - Duration: 250 samples * 30s = 7470s (2.075h >= 2.0h)
    - p95 lag: 411 blocks (< 600)
    """
    authentic_pass_samples = base_monitor_data["time_series"][100:107]
    assert len(authentic_pass_samples) == 7
    for s in authentic_pass_samples:
        assert s["lag_blocks"] is not None and s["lag_blocks"] < 600

    base_time = datetime(2026, 9, 23, 14, 0, 0, tzinfo=timezone.utc)
    pass_series = []
    for i in range(250):
        src_rec = authentic_pass_samples[i % len(authentic_pass_samples)]
        ts = base_time + timedelta(seconds=i * 30)
        pass_series.append({
            "timestamp_utc": ts.isoformat(),
            "chain_head": src_rec["chain_head"],
            "durable_block": src_rec["durable_block"],
            "lag_blocks": src_rec["lag_blocks"],
        })

    fixture_doc = {
        "schema_version": base_monitor_data.get("schema_version", "1.0"),
        "fixture_source": "Replicated authentic lag records from indices 100..106 of F1_HEAD_LAG_MONITOR.json",
        "time_series": pass_series,
    }

    fixture_path = tmp_path / "monitor_pass.json"
    fixture_path.write_text(json.dumps(fixture_doc, indent=2))

    out_file = tmp_path / "verdict_pass.json"
    report = evaluate_f1_verdict(
        input_monitor_path=fixture_path,
        output_file=out_file,
        since_utc="2026-09-23T14:00:00+00:00",
    )

    assert report["verdict"] == "F1_PASS"
    assert report["window_metrics"]["qualified_window_found"] is True
    assert report["window_metrics"]["window_duration_seconds"] >= 7200.0
    assert report["window_metrics"]["p95_lag_blocks"] < 600
    assert report["window_metrics"]["p95_lag_blocks"] == 411


def test_verdict_reads_since_from_supervisor_log(tmp_path, base_monitor_data):
    """
    Verifies that evaluate_f1_verdict defaults to extracting since from supervisor log
    when since_utc is not explicitly passed.
    """
    authentic_slice = base_monitor_data["time_series"][:260]
    fixture_doc = {
        "schema_version": "1.0",
        "time_series": authentic_slice,
    }
    fixture_path = tmp_path / "monitor.json"
    fixture_path.write_text(json.dumps(fixture_doc))

    # Mock supervisor log whose continuous session started at sample 50's timestamp
    start_ts = authentic_slice[50]["timestamp_utc"]
    sup_log = tmp_path / "capture_supervisor.jsonl"
    sup_log.write_text(json.dumps({
        "timestamp_utc": start_ts,
        "status": "SUCCESS",
        "duration_seconds": 300.0,
    }) + "\n")

    out_file = tmp_path / "verdict_auto_since.json"
    report = evaluate_f1_verdict(
        input_monitor_path=fixture_path,
        output_file=out_file,
        since_utc=None,
        supervisor_log_path=sup_log,
    )

    # Samples 0..49 are before start_ts, so filtered samples = 260 - 50 = 210
    assert report["input_manifest"]["samples_after_since_filter"] == 210
    assert report["evaluation_criteria"]["since_utc"] == start_ts
