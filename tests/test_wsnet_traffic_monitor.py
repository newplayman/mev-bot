import json
import math
import os
import subprocess
import sys
import pytest
from bot.liq_wsnet.traffic_monitor import (
    DEFAULT_WINDOW_SECONDS,
    TARGET_MARKET_ID,
    extract_real_liquidations_6h,
    extract_wsnet_metrics,
    is_valid_finite_number,
    read_file_stabilized,
    take_traffic_snapshot,
)

VALID_TX_1 = "0x" + "a" * 64
VALID_TX_2 = "0x" + "b" * 64
NOT_A_HASH = "not-a-hash"
APPROX_PREFIX_MARKET = "0xaa586d2600000000000000000000000000000000000000000000000000000000"
CALLER = "0x" + "c" * 40
BORROWER_1 = "0x" + "d" * 40
BORROWER_2 = "0x" + "e" * 40


def t8_event(now_ts, *, borrower=BORROWER_1, tx=VALID_TX_1, tx_index=5, **extra):
    """Mirror the fields emitted by tools/onchain_research/t8_shadow.py events()."""
    row = {
        "block": 84180000,
        "ts": now_ts - 100,
        "tx": tx,
        "txIndex": tx_index,
        "market": TARGET_MARKET_ID,
        "caller": CALLER,
        "borrower": borrower,
        "repaid": 1_000_000,
        "seized": 2_000_000,
        "bad": 3_000_000,
    }
    row.update(extra)
    return row


def test_counterexample_approx_prefix_prediction_and_bad_hash(tmp_path):
    """Counterexample 1:

    Approx prefix (0xaa586d26...) + kind=prediction + tx=not-a-hash was previously miscounted as 1.
    Must be strictly rejected (observed_count == 0).
    """
    events_path = str(tmp_path / "events.jsonl")
    now_ts = 1791550000
    w_start = now_ts - DEFAULT_WINDOW_SECONDS

    # Bad record that previously slipped through prefix-only match and missing tx validation
    bad_record = {
        "market": APPROX_PREFIX_MARKET,
        "kind": "prediction",
        "tx": NOT_A_HASH,
        "ts": w_start + 1000,
        "ratio_now": 1.05,
        "debt_usd": 1200.0,
    }
    with open(events_path, "w") as f:
        f.write(json.dumps(bad_record) + "\n")

    res = extract_real_liquidations_6h(
        events_path=events_path,
        now_ts=now_ts,
    )
    assert res["observed_count"] == 0
    assert len(res["events_in_window"]) == 0
    # Must also report UNKNOWN for onchain actual because source has no valid target coverage
    assert res["actual_liquidations_6h"] == "UNKNOWN"


def test_counterexample_duplicate_tx_and_log_index(tmp_path):
    """Counterexample 2:

    Duplicate (tx, log_index) was previously counted twice.
    Must be deduplicated on (txhash, log_index) -> observed_count == 1.
    """
    events_path = str(tmp_path / "events.jsonl")
    now_ts = 1791550000
    w_start = now_ts - DEFAULT_WINDOW_SECONDS

    record_1 = t8_event(now_ts, tx_index=5, logIndex=12, ts=w_start + 1000)
    # Exact duplicate record
    record_duplicate = dict(record_1)

    # Different event in same block
    record_2 = t8_event(now_ts, tx=VALID_TX_2, tx_index=6, logIndex=13, ts=w_start + 1050, repaid=2_000_000)

    with open(events_path, "w") as f:
        f.write(json.dumps(record_1) + "\n")
        f.write(json.dumps(record_duplicate) + "\n")  # duplicate
        f.write(json.dumps(record_2) + "\n")

    res = extract_real_liquidations_6h(
        events_path=events_path,
        now_ts=now_ts,
    )
    # 3 lines written, but record_1 and its duplicate have the same true log identity.
    assert res["observed_count"] == 2
    assert res["deduped_total_target_events"] == 2


def test_t8_same_transaction_distinct_borrowers_and_fingerprint_ambiguity(tmp_path):
    """T8 has transactionIndex, not logIndex: borrower fingerprints preserve distinct logs."""
    path = str(tmp_path / "events.jsonl")
    now_ts = 1791550000
    first = t8_event(now_ts, borrower=BORROWER_1)
    second = t8_event(now_ts, borrower=BORROWER_2)
    with open(path, "w") as f:
        f.write(json.dumps(first) + "\n")
        f.write(json.dumps(second) + "\n")
        f.write(json.dumps(first) + "\n")
    res = extract_real_liquidations_6h(path, now_ts=now_ts)
    assert res["observed_count"] == 2
    assert res["event_identity_ambiguous"] is True
    assert res["actual_liquidations_6h"] == "UNKNOWN"
    assert any("ambiguous identity" in gap for gap in res["gaps"])


def test_old_row_plus_in_window_row_never_proves_full_coverage(tmp_path):
    path = str(tmp_path / "events.jsonl")
    now_ts = 1791550000
    old = t8_event(now_ts, ts=now_ts - DEFAULT_WINDOW_SECONDS - 60)
    recent = t8_event(now_ts, tx=VALID_TX_2, ts=now_ts - 10)
    path_obj = __import__("pathlib").Path(path)
    path_obj.write_text(json.dumps(old) + "\n" + json.dumps(recent) + "\n")
    res = extract_real_liquidations_6h(path, now_ts=now_ts)
    assert res["observed_count"] == 1
    assert res["actual_liquidations_6h"] == "UNKNOWN"
    assert res["coverage_status"] == "UNKNOWN_NO_SCAN_PROOF"


def test_counterexample_aux_missing_market_rejected(tmp_path):
    """Counterexample 3:

    Aux file containing only {ts, description} with NO market was previously miscounted as 1.
    Aux missing market MUST be rejected!
    """
    events_path = str(tmp_path / "empty_events.jsonl")
    aux_path = str(tmp_path / "aux_events.json")
    now_ts = 1791550000
    w_start = now_ts - DEFAULT_WINDOW_SECONDS

    # Create empty primary events
    open(events_path, "w").close()

    # Create aux file with missing market
    aux_data = [
        {
            "ts": w_start + 500,
            "description": "Historical liquidation on unspecified market",
            "tx": VALID_TX_1,
        },
        {
            "ts": w_start + 600,
            "market": None,
            "tx": VALID_TX_2,
        },
    ]
    with open(aux_path, "w") as f:
        json.dump(aux_data, f)

    res = extract_real_liquidations_6h(
        events_path=events_path,
        aux_events_path=aux_path,
        now_ts=now_ts,
    )
    assert res["observed_count"] == 0
    assert len(res["events_in_window"]) == 0
    assert res["actual_liquidations_6h"] == "UNKNOWN"
    assert len(res["gaps"]) > 0


def test_missing_and_empty_source_separation(tmp_path):
    """Counterexample 4 & Rule 2:

    Missing or empty source MUST NOT produce actual_liquidations_6h=0 and gaps=[].
    Separation of observed_count (0) and actual_liquidations_6h ("UNKNOWN").
    """
    # 1. Non-existent file
    non_existent = str(tmp_path / "does_not_exist.jsonl")
    res1 = extract_real_liquidations_6h(events_path=non_existent, now_ts=1791550000)
    assert res1["observed_count"] == 0
    assert res1["actual_liquidations_6h"] == "UNKNOWN"
    assert res1["coverage_status"] == "SOURCE_MISSING"
    assert len(res1["gaps"]) > 0

    # 2. Empty file (size 0)
    empty_file = str(tmp_path / "empty.jsonl")
    open(empty_file, "w").close()
    res2 = extract_real_liquidations_6h(events_path=empty_file, now_ts=1791550000)
    assert res2["observed_count"] == 0
    assert res2["actual_liquidations_6h"] == "UNKNOWN"
    assert res2["coverage_status"] == "SOURCE_EMPTY"
    assert len(res2["gaps"]) > 0


def test_numeric_validation_bool_nan_inf_rejected(tmp_path):
    """Rule 3:

    Numeric validation must strictly reject bool (True/False), NaN, Inf, and out-of-range values.
    """
    assert not is_valid_finite_number(True)
    assert not is_valid_finite_number(False)
    assert not is_valid_finite_number(float("nan"))
    assert not is_valid_finite_number(float("inf"))
    assert not is_valid_finite_number(float("-inf"))
    assert is_valid_finite_number(0.724)
    assert is_valid_finite_number(0)

    p_file = str(tmp_path / "bad_numeric_pred.jsonl")
    # Case with bool values disguised as numbers
    lines = [
        {
            "market": TARGET_MARKET_ID,
            "rate_apr": True,  # in Python, isinstance(True, int) is True!
            "util": False,
            "t": 1791550000,
            "kind": "ws",
        }
    ]
    with open(p_file, "w") as f:
        for it in lines:
            f.write(json.dumps(it) + "\n")

    metrics = extract_wsnet_metrics(p_file, now_ts=1791550010)
    assert metrics["borrow_apr"] == "UNKNOWN"
    assert metrics["borrow_apr_pct"] == "UNKNOWN"
    assert metrics["utilization"] == "UNKNOWN"
    assert metrics["utilization_pct"] == "UNKNOWN"
    assert any("rate_apr" in g for g in metrics["gaps"])
    assert any("util" in g for g in metrics["gaps"])


def test_timestamp_validation_future_cannot_clamp_to_zero(tmp_path):
    """Rule 3:

    Future timestamp must NOT be clamped to age=0.
    Must be detected and rejected / marked as UNKNOWN.
    """
    p_file = str(tmp_path / "future_ts.jsonl")
    now_ts = 1791550000
    future_ts = now_ts + 3600  # 1 hour into the future!

    with open(p_file, "w") as f:
        f.write(
            json.dumps({
                "market": TARGET_MARKET_ID,
                "rate_apr": 0.72,
                "util": 0.90,
                "t": future_ts,
                "kind": "ws",
            })
            + "\n"
        )

    metrics = extract_wsnet_metrics(p_file, now_ts=now_ts)
    assert metrics["source_observed_utc"] == "UNKNOWN"
    assert metrics["source_age_seconds"] == "UNKNOWN"
    assert any("future timestamp" in g for g in metrics["gaps"])


def test_stale_metric_keeps_asof_values_but_not_current_values(tmp_path):
    p_file = str(tmp_path / "stale_pred.jsonl")
    with open(p_file, "w") as f:
        f.write(json.dumps({"market": TARGET_MARKET_ID, "rate_apr": 0.73, "util": 0.92, "t": 1791540000, "kind": "ws"}) + "\n")
    metrics = extract_wsnet_metrics(p_file, now_ts=1791550000)
    assert metrics["metrics_status"] == "STALE"
    assert metrics["borrow_apr"] == metrics["utilization"] == "UNKNOWN"
    assert metrics["borrow_apr_asof"] == 0.73
    assert metrics["utilization_asof"] == 0.92


def test_strict_market_hash_exact_equality(tmp_path):
    """Rule 1:

    Strict exact 66-character equality on TARGET_MARKET_ID.
    Prefix matching is strictly forbidden.
    """
    p_file = str(tmp_path / "prefix_spoof_pred.jsonl")
    lines = [
        # Similar prefix but spoofed / different full hash
        {
            "market": APPROX_PREFIX_MARKET,
            "rate_apr": 0.1111,
            "util": 0.2222,
            "t": 1791550000,
            "kind": "ws",
        },
        # PONS market
        {
            "market": "0xaba3ac501ce4c6b80c08ed0dba19e1ac0de495f17af3ed692a38e92d176a6c9e",
            "rate_apr": 0.05,
            "util": 0.50,
            "t": 1791550001,
            "kind": "pons",
        },
        # True wsNET market
        {
            "market": TARGET_MARKET_ID,
            "rate_apr": 0.724,
            "util": 0.9229,
            "t": 1791550002,
            "kind": "ws",
        },
    ]
    with open(p_file, "w") as f:
        for it in lines:
            f.write(json.dumps(it) + "\n")

    metrics = extract_wsnet_metrics(p_file, now_ts=1791550010)
    assert metrics["matched_market"] == TARGET_MARKET_ID
    assert metrics["borrow_apr"] == 0.724
    assert metrics["borrow_apr_pct"] == "72.40%"
    assert metrics["utilization"] == 0.9229
    assert metrics["utilization_pct"] == "92.29%"


def test_stabilized_read_and_sha_binding(tmp_path):
    """Rule 3:

    Stabilized read correctly binds SHA256 and size to the exact bytes read.
    """
    test_file = str(tmp_path / "stable_test.txt")
    data = b"hello wsnet traffic monitor\n"
    with open(test_file, "wb") as f:
        f.write(data)

    content, sha, size, is_stable = read_file_stabilized(test_file)
    assert is_stable is True
    assert size == len(data)
    assert content == data
    assert sha is not None


def test_full_snapshot_status_and_gaps(tmp_path):
    """Rule 4 & 5:

    Take snapshot with empty events file -> status must be PARTIAL_EVENTS_UNKNOWN,
    observed_count=0, actual_liquidations_6h="UNKNOWN", and gaps must NOT be empty.
    """
    p_path = str(tmp_path / "pred.jsonl")
    e_path = str(tmp_path / "evt.jsonl")
    hb_path = str(tmp_path / "hb.json")

    with open(p_path, "w") as f:
        f.write(
            json.dumps({
                "market": TARGET_MARKET_ID,
                "rate_apr": 0.724,
                "util": 0.9229,
                "t": 1791550000,
                "kind": "ws",
            })
            + "\n"
        )
    # Empty events file
    open(e_path, "w").close()

    with open(hb_path, "w") as f:
        json.dump({"pid": 24301, "t": 1791550000, "loops": 182}, f)

    snap = take_traffic_snapshot(
        predictions_path=p_path,
        events_path=e_path,
        heartbeat_path=hb_path,
        now_ts=1791550010,
    )

    assert snap["status"] == "PARTIAL_EVENTS_UNKNOWN"
    assert snap["metrics"]["borrow_apr"] == 0.724
    assert snap["metrics"]["borrow_apr_pct"] == "72.40%"
    assert snap["metrics"]["utilization"] == 0.9229
    assert snap["metrics"]["utilization_pct"] == "92.29%"
    assert snap["metrics"]["observed_count"] == 0
    assert snap["metrics"]["actual_liquidations_6h"] == "UNKNOWN"
    assert len(snap["data_gaps"]) > 0
    assert "source_paths" in snap
    assert snap["source_paths"]["predictions_jsonl"]["sha256"] is not None
    assert "heartbeat_liveness_statement" in snap


def test_cli_watch_interval_one_produces_two_bounded_snapshots(tmp_path):
    pred = tmp_path / "pred.jsonl"
    events = tmp_path / "events.jsonl"
    out = tmp_path / "watch.jsonl"
    now_ts = int(__import__("time").time())
    pred.write_text(json.dumps({"market": TARGET_MARKET_ID, "rate_apr": 0.73, "util": 0.92, "t": now_ts, "kind": "ws"}) + "\n")
    events.write_text("")
    cmd = [
        sys.executable, "-m", "bot.liq_wsnet.traffic_monitor",
        "--predictions", str(pred), "--events", str(events), "--heartbeat", "",
        "--aux-events", "", "--output", str(out), "--watch", "--interval", "1", "--max-iterations", "2",
    ]
    run = subprocess.run(cmd, text=True, capture_output=True, timeout=8)
    assert run.returncode == 0, run.stderr
    assert run.stdout.count("[Snapshot #") == 2
    snapshots = [json.loads(line) for line in out.read_text().splitlines()]
    assert len(snapshots) == 2
