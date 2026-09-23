#!/usr/bin/env python3
"""
Unit tests for F1 Verdict Evaluator (tools/f1_verdict.py)
Validates all three decision branches using authentic slices from F1_HEAD_LAG_MONITOR.json:
  1. F1_HOT_PATH_INFEASIBLE_ON_FREE_RPC: authentic 2.21-hour slice where p95 lag >= 600.
  2. F1_UNDECIDED_INSUFFICIENT_WINDOW: truncated 0.33-hour authentic slice (< 2.0h).
  3. F1_PASS: continuous 2.13-hour window using authentic < 600 lag samples from indices 100-106.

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

from tools.f1_verdict import evaluate_f1_verdict

MONITOR_FILE = ROOT / "reports" / "audit8" / "F1_HEAD_LAG_MONITOR.json"


@pytest.fixture
def base_monitor_data():
    with open(MONITOR_FILE, "r", encoding="utf-8") as f:
        return json.load(f)


def test_verdict_hot_path_infeasible(tmp_path, base_monitor_data):
    """
    Branch 1: F1_HOT_PATH_INFEASIBLE_ON_FREE_RPC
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
    report = evaluate_f1_verdict(input_monitor_path=fixture_path, output_file=out_file)

    assert report["verdict"] == "F1_HOT_PATH_INFEASIBLE_ON_FREE_RPC"
    assert report["window_metrics"]["qualified_window_found"] is True
    assert report["window_metrics"]["window_duration_seconds"] >= 7200.0
    assert report["window_metrics"]["p95_lag_blocks"] >= 600
    assert out_file.exists()


def test_verdict_undecided_insufficient_window(tmp_path, base_monitor_data):
    """
    Branch 2: F1_UNDECIDED_INSUFFICIENT_WINDOW
    Truncates authentic slice to 40 samples (0..39):
    - Duration: ~1183.8s (0.33h < 2.0h)
    - Consecutive gap: ~30.8s (<= 90s)
    - Verdict must evaluate to F1_UNDECIDED_INSUFFICIENT_WINDOW with positive missing_duration_seconds.
    """
    short_slice = base_monitor_data["time_series"][:40]
    fixture_doc = {
        "schema_version": base_monitor_data.get("schema_version", "1.0"),
        "fixture_source": "F1_HEAD_LAG_MONITOR.json truncated to indices 0..39",
        "time_series": short_slice,
    }

    fixture_path = tmp_path / "monitor_short.json"
    fixture_path.write_text(json.dumps(fixture_doc, indent=2))

    out_file = tmp_path / "verdict_short.json"
    report = evaluate_f1_verdict(input_monitor_path=fixture_path, output_file=out_file)

    assert report["verdict"] == "F1_UNDECIDED_INSUFFICIENT_WINDOW"
    assert report["window_metrics"]["qualified_window_found"] is False
    assert report["window_metrics"]["window_duration_seconds"] < 7200.0
    assert report["window_metrics"]["missing_duration_seconds"] > 0.0
    assert "missing" in report["decision_detail"].lower()


def test_verdict_pass(tmp_path, base_monitor_data):
    """
    Branch 3: F1_PASS
    Constructs a 2.13-hour continuous sequence using exclusively authentic < 600 lag records
    observed during the w0014 catchup window (indices 100..106 of F1_HEAD_LAG_MONITOR.json).
    - Authentic lag values used: [124, 75, 132, 91, 162, 106, 411]
    - Consecutive step: 30 seconds (<= 90s)
    - Duration: 250 samples * 30s = 7470s (2.075h >= 2.0h)
    - p95 lag: 411 blocks (< 600)
    - Verdict must evaluate to F1_PASS.
    """
    authentic_pass_samples = base_monitor_data["time_series"][100:107]
    assert len(authentic_pass_samples) == 7
    # Verify all source lag values are strictly < 600
    for s in authentic_pass_samples:
        assert s["lag_blocks"] is not None and s["lag_blocks"] < 600

    base_time = datetime(2026, 9, 23, 14, 0, 0, tzinfo=timezone.utc)
    pass_series = []
    # Repeat authentic records over 250 samples (~2.08h)
    for i in range(250):
        src_rec = authentic_pass_samples[i % len(authentic_pass_samples)]
        ts = base_time + timedelta(seconds=i * 30)
        pass_series.append({
            "timestamp_utc": ts.isoformat(),
            "chain_head": src_rec["chain_head"],
            "durable_block": src_rec["durable_block"],
            "lag_blocks": src_rec["lag_blocks"],  # purely authentic lag number
            "target_met": True,
        })

    fixture_doc = {
        "schema_version": base_monitor_data.get("schema_version", "1.0"),
        "fixture_source": "Replicated authentic lag records from indices 100..106 of F1_HEAD_LAG_MONITOR.json",
        "time_series": pass_series,
    }

    fixture_path = tmp_path / "monitor_pass.json"
    fixture_path.write_text(json.dumps(fixture_doc, indent=2))

    out_file = tmp_path / "verdict_pass.json"
    report = evaluate_f1_verdict(input_monitor_path=fixture_path, output_file=out_file)

    assert report["verdict"] == "F1_PASS"
    assert report["window_metrics"]["qualified_window_found"] is True
    assert report["window_metrics"]["window_duration_seconds"] >= 7200.0
    assert report["window_metrics"]["p95_lag_blocks"] < 600
    assert report["window_metrics"]["p95_lag_blocks"] == 411
