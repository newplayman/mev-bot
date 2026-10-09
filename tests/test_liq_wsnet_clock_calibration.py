import json
import os
from pathlib import Path
import sys
import time

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from bot.liq_wsnet.clock_calibration import (ClockCalibrationObserver, calibrate_observations,
    parse_chrony_tracking, read_calibration)


def healthy_ntp():
    return {"status": "SYNCED", "captured_at_ns": 1_000_000_000,
            "stratum": 3, "leap_status": "Normal", "ntp_adjustment_ms": 0.0,
            "root_dispersion_ms": 5.0, "tracking_sha256": "a" * 64}


def test_chrony_tracking_is_parsed_read_only_with_signed_adjustment():
    text = """Stratum : 3
System time : 0.000200 seconds slow of NTP time
Root dispersion : 0.000010 seconds
Leap status : Normal
"""
    result = parse_chrony_tracking(text, 123)
    assert result["status"] == "SYNCED"
    assert result["ntp_adjustment_ms"] == pytest.approx(0.2)
    assert result["root_dispersion_ms"] == pytest.approx(0.01)
    fast = parse_chrony_tracking(text.replace("slow", "fast"), 124)
    assert fast["ntp_adjustment_ms"] == pytest.approx(-0.2)


def test_missing_ntp_or_phase_coverage_remains_unknown():
    rows = []
    base = 1_800_000_000
    for index in range(35):
        wall = base + index * 600
        midpoint = int(wall * 1e9)
        rows.append({"block_number": index * 6000, "block_hash": "0x" + f"{index + 1:064x}", "block_timestamp": wall,
            "request_started_ns": midpoint - 5_000_000, "response_received_ns": midpoint + 5_000_000,
            "ntp": {**healthy_ntp(), "ntp_adjustment_ms": 0}})
    result = calibrate_observations(rows, min_span_seconds=60)
    assert result["status"] == "UNKNOWN"
    assert "phase" in result["reason"]
    for row in rows:
        row["ntp"]["status"] = "UNKNOWN"
    result = calibrate_observations(rows, min_span_seconds=60)
    assert result["status"] == "UNKNOWN" and result.get("clock_offset_ms") is None


def test_calibration_learns_bounded_offset_without_claiming_subsecond_resolution():
    rows = []
    base = 1_800_000_000
    for index in range(37):
        wall = base + index * 600.13
        midpoint = round(wall * 1e9)
        rows.append({"block_number": 100_000 + round(index * 6001.3),
            "block_hash": "0x" + f"{index + 1:064x}", "block_timestamp": int(wall - 0.4),
            "request_started_ns": midpoint - 5_000_000,
            "response_received_ns": midpoint + 5_000_000,
            "ntp": healthy_ntp()})
    result = calibrate_observations(rows, max_uncertainty_ms=1000,
                                    min_samples=30, min_span_seconds=21_540)
    assert result["status"] == "LEARNED"
    assert result["timestamp_resolution_ms"] == 1000
    assert result["uncertainty_ms"] <= 1000
    assert result["estimated_block_interval_ms"] == pytest.approx(100, abs=2)


def test_observer_persists_actual_snapshot_timing_and_rejects_stale_offset():
    root = Path(os.environ.get("TMPDIR", "/Volumes/My Passport/Local-Migrations/codex-t2/tmp")) / f"clock-observer-test-{time.time_ns()}"
    root.mkdir(parents=True, exist_ok=True)
    observations = root / "clock-observations.jsonl"
    calibration = root / "clock-calibration.json"
    observer = ClockCalibrationObserver(observations, calibration, initial_offset_bytes=0,
        ntp_reader=healthy_ntp)
    result = observer.observe({"block_number": 10, "block_hash": "0x" + "11" * 32, "block_timestamp": 100,
        "request_started_ns": 100_000_000_000, "response_received_ns": 110_000_000_000})
    row = json.loads(observations.read_text().splitlines()[0])
    assert row["request_started_ns"] == 100_000_000_000
    assert row["response_received_ns"] == 110_000_000_000
    assert row["ntp"]["status"] == "SYNCED"
    assert result["status"] == "UNKNOWN"
    assert read_calibration(calibration, observations, expected_offset_bytes=1)["status"] == "UNKNOWN"
    assert read_calibration(calibration, observations, expected_offset_bytes=0)["status"] == "UNKNOWN"


def test_timer_recomputes_calibration_from_observation_bytes_and_rejects_hand_filled_pass():
    root = Path(os.environ.get("TMPDIR", "/Volumes/My Passport/Local-Migrations/codex-t2/tmp")) / f"clock-cal-validation-{time.time_ns()}"
    root.mkdir(parents=True, exist_ok=True)
    observations_path, calibration_path = root / "observations.jsonl", root / "calibration.json"
    base = int(time.time()) - 77
    rows = []
    for index in range(37):
        wall = base + index * 2.13
        midpoint = round(wall * 1e9)
        rows.append({"block_number": 1000 + round(index * 21.3),
            "block_hash": "0x" + f"{index + 1:064x}", "block_timestamp": int(wall - 0.4),
            "request_started_ns": midpoint - 5_000_000, "response_received_ns": midpoint + 5_000_000,
            "ntp": healthy_ntp()})
    raw = "".join(json.dumps(row, sort_keys=True) + "\n" for row in rows).encode()
    observations_path.write_bytes(raw)
    summary = calibrate_observations(rows, min_samples=30, min_span_seconds=60)
    summary.update({"computed_at_ns": time.time_ns(), "observations_offset_bytes": 0,
                    "observations_end_bytes": len(raw),
                    "latest_valid_observation_ns": max(row["response_received_ns"] for row in rows),
                    "observations_sha256": __import__("hashlib").sha256(raw).hexdigest()})
    calibration_path.write_text(json.dumps(summary))
    assert summary["status"] == "LEARNED"
    assert read_calibration(calibration_path, observations_path, expected_offset_bytes=0)["status"] == "LEARNED"
    calibration_path.write_text(json.dumps({**summary, "clock_offset_ms": 0.0, "status": "LEARNED"}))
    assert read_calibration(calibration_path, observations_path, expected_offset_bytes=0)["status"] == "UNKNOWN"


def test_fresh_unknown_ntp_row_does_not_refresh_last_valid_sample():
    root = Path(os.environ.get("TMPDIR", "/Volumes/My Passport/Local-Migrations/codex-t2/tmp")) / f"clock-invalid-fresh-{time.time_ns()}"
    root.mkdir(parents=True, exist_ok=True)
    observations_path, calibration_path = root / "observations.jsonl", root / "calibration.json"
    base = int(time.time()) - 200
    rows = []
    for index in range(37):
        wall = base + index * 2.13
        midpoint = round(wall * 1e9)
        rows.append({"block_number": 1000 + round(index * 21.3),
            "block_hash": "0x" + f"{index + 1:064x}", "block_timestamp": int(wall - 0.4),
            "request_started_ns": midpoint - 5_000_000, "response_received_ns": midpoint + 5_000_000,
            "ntp": healthy_ntp()})
    old_valid_ns = rows[-1]["response_received_ns"]
    now_ns = time.time_ns()
    invalid = {**rows[-1], "block_number": rows[-1]["block_number"] + 21,
        "block_hash": "0x" + "ee" * 32, "block_timestamp": int(now_ns / 1e9),
        "request_started_ns": now_ns - 5_000_000, "response_received_ns": now_ns,
        "ntp": {**healthy_ntp(), "status": "UNKNOWN"}}
    rows.append(invalid)
    result = calibrate_observations(rows, min_samples=30, min_span_seconds=60)
    assert result["status"] == "LEARNED"
    assert result["latest_valid_observation_ns"] == old_valid_ns
    raw = "".join(json.dumps(row, sort_keys=True) + "\n" for row in rows).encode()
    observations_path.write_bytes(raw)
    result.update({"computed_at_ns": time.time_ns(), "observations_offset_bytes": 0,
        "observations_end_bytes": len(raw), "observations_sha256": __import__("hashlib").sha256(raw).hexdigest()})
    calibration_path.write_text(json.dumps(result))
    assert read_calibration(calibration_path, observations_path, expected_offset_bytes=0)["status"] == "UNKNOWN"
