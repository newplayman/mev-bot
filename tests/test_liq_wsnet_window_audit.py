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
    market = "0xaa586d26a6fe62d9c0f0948fede6e2130500ac7a655587447e2d4a37e6330589"
    borrowers = [f"0x{i:040x}" for i in (1, 2, 3)]
    events_prefix = line({"old": "event must be excluded"})
    events = [events_prefix]
    prediction_prefix = line({"old": "prediction must be excluded"})
    predictions = [prediction_prefix]
    timer = []
    for index, borrower in enumerate(borrowers):
        pred_ts = start + 100 + index
        event_ts = start + 200 + index
        t_star = event_ts + 5
        predictions.append(line({"t": pred_ts, "ts": event_ts - 1, "block": 10 + index,
                                 "market": market,
                                 "top": [{"u": borrower, "T": t_star}]}))
        events.append(line({"market": market, "borrower": borrower, "block": 1000 + index,
                            "ts": event_ts, "txIndex": index, "tx": f"0x{index + 1:064x}",
                            "logIndex": index}))
        if with_intents:
            event_id = f"{market}:{borrower}:{t_star}"
            due_ns = t_star * 1_000_000_000
            timer.append(line({"event_id": event_id, "attempt": 1, "phase": "intent",
                               "signed_tx_hash": f"0x{index + 1:064x}", "dispatch": "DISABLED",
                               "signed_at_ns": (start + 150 + index) * 1_000_000_000,
                               "attempted_at_ns": (start + 150 + index) * 1_000_000_000}))
            timer.append(line({"event_id": event_id, "attempt": 1, "phase": "would_dispatch",
                               "dispatch": "DISABLED", "scheduled_due_ns": due_ns,
                               "would_dispatch_ns": due_ns + 100_000_000,
                               "signed_tx_hash": f"0x{index + 1:064x}"}))
    timer += [line({"event_id": "heartbeat", "phase": "cycle"})]
    beats = "".join(line({"at_ns": (start + i) * 1_000_000_000, "broadcasts": 0})
                    for i in range(1, 21_602, 60))
    beats += line({"at_ns": (start + 21_601) * 1_000_000_000, "broadcasts": 0})
    run_start = line({"started_utc": "2026-10-09T00:00:00Z", "acceptance_window_seconds": 21_600,
                      "event_offset_bytes": len(events_prefix.encode()),
                      "prediction_offset_bytes": len(prediction_prefix.encode()),
                      "clock_offset_calibration_status": "REVIEWED", "max_lateness_ms": 250})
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


def test_window_rejects_prediction_arriving_after_event_even_if_block_timestamp_is_earlier():
    events, predictions, timer, heartbeat, baseline = sample_inputs()
    rows = predictions.value.splitlines()
    data = json.loads(rows[1])
    data["t"] = int(datetime(2026, 10, 9, tzinfo=timezone.utc).timestamp()) + 300
    predictions.value = rows[0] + "\n" + json.dumps(data) + "\n" + rows[2] + "\n" + rows[3] + "\n"
    with pytest.raises(ValueError, match="need 3"):
        accept_observation(events, predictions, 3, timer, baseline, heartbeat)


def test_window_requires_matching_due_dispatch_not_only_signed_intent():
    events, predictions, timer, heartbeat, baseline = sample_inputs()
    kept = [json.loads(row) for row in timer.value.splitlines()
            if json.loads(row).get("phase") != "would_dispatch"]
    timer.value = "".join(line(row) for row in kept)
    with pytest.raises(ValueError, match="signed timer intent"):
        accept_observation(events, predictions, 3, timer, baseline, heartbeat)


def test_window_rejects_same_block_prediction_and_signed_after_would_dispatch():
    events, predictions, timer, heartbeat, baseline = sample_inputs()
    prediction_rows = [json.loads(row) for row in predictions.value.splitlines()]
    event_rows = [json.loads(row) for row in events.value.splitlines()]
    # A prediction from the event block cannot prove prior availability.
    prediction_rows[1]["block"] = event_rows[1]["block"]
    predictions.value = "".join(line(row) for row in prediction_rows)
    with pytest.raises(ValueError, match="need 3"):
        accept_observation(events, predictions, 3, timer, baseline, heartbeat)

    events, predictions, timer, heartbeat, baseline = sample_inputs()
    timer_rows = [json.loads(row) for row in timer.value.splitlines()]
    first_id = timer_rows[0]["event_id"]
    dispatch = next(row for row in timer_rows if row.get("phase") == "would_dispatch"
                    and row["event_id"] == first_id)
    intent = next(row for row in timer_rows if row.get("phase") == "intent"
                  and row["event_id"] == first_id)
    intent["signed_at_ns"] = dispatch["would_dispatch_ns"] + 1
    timer.value = "".join(line(row) for row in timer_rows)
    with pytest.raises(ValueError, match="need 3"):
        accept_observation(events, predictions, 3, timer, baseline, heartbeat)


def test_window_does_not_count_pons_events_toward_wsnet_threshold():
    events, predictions, timer, heartbeat, baseline = sample_inputs()
    rows = [json.loads(row) for row in events.value.splitlines()]
    rows.append({"market": "0x" + "bb" * 32, "borrower": "0x" + "44" * 20,
                 "block": 2000, "ts": int(datetime(2026, 10, 9, tzinfo=timezone.utc).timestamp()) + 500,
                 "txIndex": 9, "tx": "0x" + "99" * 32, "logIndex": 8})
    events.value = "".join(line(row) for row in rows)
    result = accept_observation(events, predictions, 3, timer, baseline, heartbeat)
    assert result["actual_events_in_window"] == 3
