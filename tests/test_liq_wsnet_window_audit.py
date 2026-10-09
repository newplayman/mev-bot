import hashlib
import json
from datetime import datetime, timezone

import pytest

from bot.liq_wsnet.audit import accept_observation
from bot.liq_wsnet.clock_calibration import calibrate_observations


class MemoryInput:
    def __init__(self, value):
        self.value = value
    def read_text(self, encoding="utf-8"):
        return self.value
    def read_bytes(self):
        return self.value.encode("utf-8")
    def __str__(self):
        return "memory-input"


def line(value):
    return json.dumps(value, sort_keys=True) + "\n"


def sample_inputs(with_intents=True):
    start = int(datetime(2026, 10, 9, tzinfo=timezone.utc).timestamp())
    market = "0xaa586d26a6fe62d9c0f0948fede6e2130500ac7a655587447e2d4a37e6330589"
    borrowers = [f"0x{i:040x}" for i in (1, 2, 3)]
    events_prefix = line({"old": "event must be excluded"})
    events = [events_prefix]
    prediction_prefix = line({"old": "prediction must be excluded"})
    predictions = [prediction_prefix]
    timer = []
    observations = []
    sample_times = [float(start)]
    for index in range(61):
        sample_times.append(sample_times[-1] + 5.37 + (index % 5) * 0.01)
    sample_times.extend(start + index * 600.13 for index in range(1, 37))
    for index, wall in enumerate(sample_times):
        midpoint_ns = round(wall * 1_000_000_000)
        observations.append({"observed_at_ns": midpoint_ns,
            "block_number": 100_000 + round((wall - start) * 10),
            "block_hash": "0x" + f"{index + 1:064x}",
            "block_timestamp": int(wall - 0.4),
            "request_started_ns": midpoint_ns - 5_000_000,
            "response_received_ns": midpoint_ns + 5_000_000,
            "ntp": {"status": "SYNCED", "stratum": 3, "leap_status": "Normal",
                    "ntp_adjustment_ms": 0, "root_dispersion_ms": 5}})
    for index, borrower in enumerate(borrowers):
        pred_ts, event_ts = start + 100 + index, start + 200 + index
        t_star = event_ts + 5
        predictions.append(line({"t": pred_ts, "ts": event_ts - 1, "block": 10 + index,
                                 "market": market, "top": [{"u": borrower, "T": t_star}]}))
        tx_hash = f"0x{index + 1:064x}"
        events.append(line({"market": market, "borrower": borrower, "block": 1000 + index,
                            "ts": event_ts, "txIndex": index, "tx": tx_hash}))
        if with_intents:
            event_id = f"{market}:{borrower}:{t_star}"
            due_ns = t_star * 1_000_000_000
            signed_at_ns = (start + 180 + index) * 1_000_000_000
            proof_rows = [row for row in observations
                          if row["response_received_ns"] <= signed_at_ns]
            proof_raw = "".join(line(row) for row in proof_rows).encode()
            proof_calibration = calibrate_observations(proof_rows)
            proof = {"status": proof_calibration["status"],
                     "method": proof_calibration["method"],
                     "clock_offset_ms": proof_calibration["clock_offset_ms"],
                     "uncertainty_ms": proof_calibration["uncertainty_ms"],
                     "offset_interval_ms": proof_calibration["offset_interval_ms"],
                     "sample_count": proof_calibration["sample_count"],
                     "computed_at_ns": signed_at_ns - 1_000_000_000,
                     "latest_valid_observation_ns": proof_calibration["latest_valid_observation_ns"],
                     "observations_sha256": hashlib.sha256(proof_raw).hexdigest(),
                     "observations_offset_bytes": 0,
                     "observations_end_bytes": len(proof_raw)}
            timer.extend([
                line({"event_id": event_id, "attempt": 1, "phase": "intent",
                      "signed_tx_hash": tx_hash, "dispatch": "DISABLED",
                      "signed_at_ns": signed_at_ns,
                      "prediction_t": pred_ts,
                      "reader_received_at_ns": (start + 110 + index) * 1_000_000_000,
                      "clock_calibration_status": "LEARNED",
                      "clock_offset_ms": proof["clock_offset_ms"],
                      "clock_offset_uncertainty_ms": proof["uncertainty_ms"],
                      "clock_calibration_proof": proof}),
                line({"event_id": event_id, "attempt": 1, "phase": "would_dispatch",
                      "dispatch": "DISABLED", "scheduled_due_ns": due_ns,
                      "would_dispatch_ns": due_ns + 100_000_000,
                      "signed_tx_hash": tx_hash})])
    timer.append(line({"event_id": "heartbeat", "phase": "cycle"}))
    beats = "".join(line({"at_ns": (start + i) * 1_000_000_000, "broadcasts": 0})
                    for i in range(1, 21_602, 60))
    beats += line({"at_ns": (start + 21_601) * 1_000_000_000, "broadcasts": 0})
    observations_text = "".join(line(row) for row in observations)
    summary = calibrate_observations(observations, max_uncertainty_ms=1000,
                                     min_samples=30, min_span_seconds=21_540)
    summary.update({"computed_at_ns": (start + 21_605) * 1_000_000_000,
                    "observations_offset_bytes": 0,
                    "observations_end_bytes": len(observations_text.encode()),
                    "observations_sha256": hashlib.sha256(observations_text.encode()).hexdigest()})
    baseline = line({"started_utc": "2026-10-09T00:00:00Z", "acceptance_window_seconds": 21_600,
                     "event_offset_bytes": len(events_prefix.encode()),
                     "prediction_offset_bytes": len(prediction_prefix.encode()),
                     "clock_observations_offset_bytes": 0, "max_lateness_ms": 250})
    return {"events": MemoryInput("".join(events)), "predictions": MemoryInput("".join(predictions)),
            "timer": MemoryInput("".join(timer)), "heartbeat": MemoryInput(beats),
            "baseline": MemoryInput(baseline),
            "observations": MemoryInput(observations_text),
            "calibration": MemoryInput(json.dumps(summary, sort_keys=True))}


def run_accept(data):
    return accept_observation(data["events"], data["predictions"], 3,
        data["timer"], data["baseline"], data["heartbeat"],
        data["observations"], data["calibration"])


def test_window_acceptance_uses_observer_calibration_and_ohio_reader_receipt():
    data = sample_inputs()
    result = run_accept(data)
    assert result["status"] == "ACCEPTED"
    assert result["actual_events_in_window"] == 3
    assert result["matched_predictions"] == 3
    assert result["clock_offset_calibration_status"] == "LEARNED"
    assert result["clock_offset_uncertainty_ms"] <= 1000
    assert all(row["would_dispatches"] == 1 for row in result["timeline"])


def test_window_rejects_missing_signed_intent_and_does_not_accept_empty_void_as_success():
    with pytest.raises(ValueError, match="need 3"):
        run_accept(sample_inputs(with_intents=False))


def test_window_requires_full_six_hours_heartbeat_and_zero_broadcasts():
    data = sample_inputs()
    data["heartbeat"] = MemoryInput(line({"at_ns": 1, "broadcasts": 0})
        + line({"at_ns": 2, "broadcasts": 1}))
    with pytest.raises(ValueError, match="full C2 window"):
        run_accept(data)


def test_window_rejects_unlearned_or_forged_clock_status():
    data = sample_inputs()
    summary = json.loads(data["calibration"].value)
    summary["status"] = "UNKNOWN"
    data["calibration"].value = json.dumps(summary)
    with pytest.raises(ValueError, match="clock calibration is UNKNOWN"):
        run_accept(data)


def test_window_uses_max_source_time_and_ohio_reader_receipt_for_causality():
    data = sample_inputs()
    rows = data["timer"].value.splitlines()
    intent = json.loads(rows[0])
    intent["reader_received_at_ns"] = (int(datetime(2026, 10, 9, tzinfo=timezone.utc).timestamp()) + 300) * 1_000_000_000
    rows[0] = line(intent).rstrip("\n")
    data["timer"].value = "\n".join(rows) + "\n"
    with pytest.raises(ValueError, match="need 3"):
        run_accept(data)


def test_window_rejects_same_block_prediction():
    data = sample_inputs()
    rows = [json.loads(row) for row in data["predictions"].value.splitlines()]
    event_rows = [json.loads(row) for row in data["events"].value.splitlines()]
    rows[1]["block"] = event_rows[1]["block"]
    data["predictions"].value = "".join(line(row) for row in rows)
    with pytest.raises(ValueError, match="need 3"):
        run_accept(data)


def test_window_binds_would_dispatch_to_the_same_signed_hash_and_attempt():
    data = sample_inputs()
    rows = [json.loads(row) for row in data["timer"].value.splitlines()]
    rows[1]["signed_tx_hash"] = "0x" + "ff" * 32
    data["timer"].value = "".join(line(row) for row in rows)
    with pytest.raises(ValueError, match="need 3"):
        run_accept(data)


def test_window_requires_valid_tx_hash_and_counts_distinct_transactions():
    data = sample_inputs()
    rows = [json.loads(row) for row in data["events"].value.splitlines()]
    rows[2]["tx"] = "missing"
    data["events"].value = "".join(line(row) for row in rows)
    with pytest.raises(ValueError, match="need 3"):
        run_accept(data)


def test_window_does_not_count_pons_events_toward_wsnet_threshold():
    data = sample_inputs()
    rows = [json.loads(row) for row in data["events"].value.splitlines()]
    rows.append({"market": "0x" + "bb" * 32, "borrower": "0x" + "44" * 20,
                 "block": 2000, "ts": int(datetime(2026, 10, 9, tzinfo=timezone.utc).timestamp()) + 500,
                 "txIndex": 9, "tx": "0x" + "99" * 32})
    data["events"].value = "".join(line(row) for row in rows)
    assert run_accept(data)["actual_events_in_window"] == 3


def test_window_requires_continuous_heartbeats():
    data = sample_inputs()
    start = int(datetime(2026, 10, 9, tzinfo=timezone.utc).timestamp())
    data["heartbeat"] = MemoryInput(line({"at_ns": start * 1_000_000_000, "broadcasts": 0})
        + line({"at_ns": (start + 21_600) * 1_000_000_000, "broadcasts": 0}))
    with pytest.raises(ValueError, match="gap exceeds 60"):
        run_accept(data)


def test_window_rejects_intent_with_forged_or_missing_signature_time_clockproof():
    data = sample_inputs()
    rows = data["timer"].value.splitlines()
    intent = json.loads(rows[0])
    intent["clock_calibration_proof"]["observations_sha256"] = "0" * 64
    rows[0] = line(intent).rstrip("\n")
    data["timer"].value = "\n".join(rows) + "\n"
    with pytest.raises(ValueError, match="need 3"):
        run_accept(data)


def test_window_rejects_stale_clockproof_at_the_intent_signature_time():
    data = sample_inputs()
    rows = data["timer"].value.splitlines()
    intent = json.loads(rows[0])
    intent["clock_calibration_proof"]["computed_at_ns"] = intent["signed_at_ns"] - 21_000_000_000
    rows[0] = line(intent).rstrip("\n")
    data["timer"].value = "\n".join(rows) + "\n"
    with pytest.raises(ValueError, match="need 3"):
        run_accept(data)


def test_window_rejects_old_raw_prefix_with_forged_fresh_latest_time():
    data = sample_inputs()
    rows = data["timer"].value.splitlines()
    intent = json.loads(rows[0])
    proof = intent["clock_calibration_proof"]
    proof["latest_valid_observation_ns"] = intent["signed_at_ns"] - 1_000_000_000
    proof["computed_at_ns"] = intent["signed_at_ns"] - 500_000_000
    rows[0] = line(intent).rstrip("\n")
    data["timer"].value = "\n".join(rows) + "\n"
    with pytest.raises(ValueError, match="need 3"):
        run_accept(data)


def test_window_rejects_fresh_invalid_ntp_row_when_last_valid_clock_sample_is_stale():
    data = sample_inputs()
    raw = data["observations"].value.encode()
    timer_rows = [json.loads(row) for row in data["timer"].value.splitlines()]
    intent = timer_rows[0]
    proof = intent["clock_calibration_proof"]
    start, end = proof["observations_offset_bytes"], proof["observations_end_bytes"]
    prefix, suffix = raw[start:end], raw[end:]
    proof_rows = [json.loads(row) for row in prefix.decode().splitlines()]
    latest = proof_rows[-1]["response_received_ns"]
    signed_at = intent["signed_at_ns"] + 20_000_000_000
    intent["signed_at_ns"] = signed_at
    invalid_ns = signed_at - 1_000_000_000
    stale_row = dict(proof_rows[-1])
    stale_row.update({"block_number": proof_rows[-1]["block_number"] + 100,
        "block_hash": "0x" + "fe" * 32, "block_timestamp": invalid_ns // 1_000_000_000,
        "request_started_ns": invalid_ns - 5_000_000,
        "response_received_ns": invalid_ns,
        "ntp": {**stale_row["ntp"], "status": "UNKNOWN"}})
    inserted = line(stale_row).encode()
    new_prefix = prefix + inserted
    all_raw = prefix + inserted + suffix
    proof_rows.append(stale_row)
    proof_calibration = calibrate_observations(proof_rows)
    assert proof_calibration["status"] == "LEARNED"
    assert proof_calibration["latest_valid_observation_ns"] == latest
    proof.update({"observations_end_bytes": start + len(new_prefix),
        "observations_sha256": hashlib.sha256(new_prefix).hexdigest(),
        "latest_valid_observation_ns": latest,
        "computed_at_ns": signed_at - 500_000_000})
    timer_rows[0] = intent
    data["timer"].value = "".join(line(row) for row in timer_rows)
    data["observations"].value = all_raw.decode()
    all_rows = [json.loads(row) for row in all_raw.decode().splitlines()]
    summary = calibrate_observations(all_rows, min_samples=30, min_span_seconds=21_540)
    summary.update({"computed_at_ns": signed_at, "observations_offset_bytes": 0,
        "observations_end_bytes": len(all_raw),
        "observations_sha256": hashlib.sha256(all_raw).hexdigest()})
    data["calibration"].value = json.dumps(summary, sort_keys=True)
    with pytest.raises(ValueError, match="need 3"):
        run_accept(data)
