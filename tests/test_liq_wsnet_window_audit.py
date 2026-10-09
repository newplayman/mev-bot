import json
from datetime import datetime, timezone

import pytest

from bot.liq_wsnet.audit import accept_observation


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
    market = "0x" + "a1" * 32
    borrowers = [f"0x{i:040x}" for i in (1, 2, 3)]
    events_prefix = line({"old": "event must be excluded"})
    events = [events_prefix]
    prediction_prefix = line({"old": "prediction must be excluded"})
    predictions = [prediction_prefix]
    timer = []
    for index, borrower in enumerate(borrowers):
        pred_ts = start + 100 + index
        event_ts = start + 200 + index
        predictions.append(line({"ts": pred_ts, "market": market,
                                 "top": [{"u": borrower, "T": event_ts + 5}]}))
        events.append(line({"market": market, "borrower": borrower, "block": 1000 + index,
                            "ts": event_ts, "txIndex": index}))
        if with_intents:
            timer.append(line({"event_id": f"{market}:{borrower}:oracle_step_S0",
                               "phase": "intent", "signed_tx_hash": f"0x{index + 1:064x}",
                               "dispatch": "DISABLED", "attempted_at_ns": (start + 150 + index) * 1_000_000_000}))
            timer.append(line({"event_id": f"{market}:{borrower}:oracle_step_S0",
                               "phase": "simulation", "simulation_result": "EXECUTION_NO_REVERT_OUTCOME_UNKNOWN",
                               "dispatch": "DISABLED"}))
    timer += [line({"event_id": "heartbeat", "phase": "cycle"})]
    beats = line({"at_ns": (start + 1) * 1_000_000_000, "broadcasts": 0})
    beats += line({"at_ns": (start + 21_601) * 1_000_000_000, "broadcasts": 0})
    run_start = line({"started_utc": "2026-10-09T00:00:00Z", "acceptance_window_seconds": 21_600,
                      "event_offset_bytes": len(events_prefix.encode()),
                      "prediction_offset_bytes": len(prediction_prefix.encode()),
                      "clock_offset_calibration_status": "REVIEWED"})
    return (MemoryInput("".join(events)), MemoryInput("".join(predictions)),
            MemoryInput("".join(timer)), MemoryInput(beats), MemoryInput(run_start))


def test_window_acceptance_uses_post_offset_events_prior_predictions_and_zero_send_intent():
    events, predictions, timer, heartbeat, baseline = sample_inputs()
    result = accept_observation(events, predictions, 3, timer, baseline, heartbeat)
    assert result["status"] == "ACCEPTED"
    assert result["actual_events_in_window"] == 3
    assert result["matched_predictions"] == 3
    assert all(row["signed_timer_intents"] == 1 for row in result["timeline"])


def test_window_rejects_missing_signed_intent_and_does_not_accept_empty_void_as_success():
    events, predictions, timer, heartbeat, baseline = sample_inputs(with_intents=False)
    with pytest.raises(ValueError, match="signed timer intent"):
        accept_observation(events, predictions, 3, timer, baseline, heartbeat)


def test_window_requires_full_six_hours_and_zero_broadcasts():
    events, predictions, timer, heartbeat, baseline = sample_inputs()
    bad_beats = MemoryInput(line({"at_ns": 1, "broadcasts": 0}) + line({"at_ns": 2, "broadcasts": 1}))
    with pytest.raises(ValueError, match="full C2 window"):
        accept_observation(events, predictions, 3, timer, baseline, bad_beats)


def test_window_rejects_unlearned_chain_clock_offset():
    events, predictions, timer, heartbeat, baseline = sample_inputs()
    baseline.value = baseline.value.replace("REVIEWED", "CALIBRATION_PENDING")
    with pytest.raises(ValueError, match="clock offset is UNKNOWN"):
        accept_observation(events, predictions, 3, timer, baseline, heartbeat)
