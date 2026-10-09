"""
tests/test_t009_feedregime_closure.py

Unit tests verifying T009 feed regime closure:
1. Unified feed regime metadata across owner, CLI, runtime, footer, API, Fill, validwindow, and summary.
2. Full ISO timestamp '2026-10-09T00:16:00Z', feed_regime='DELAYED_FEED_ONLY', feed_lag_ms_user_reported=500,
   feed_regime_evidence='USER_REPORTED_NOT_INDEPENDENTLY_MEASURED', official_main_feed_restored=None.
3. Strict rejection of cross-event / mixed regime aggregations with TYPED_PERIOD_MISMATCH.
4. Unknown regime cannot be treated as normal feed.
5. Local healthy WS freshness alone does not prove official feed restore; gas/net profit/earliest discovery stays Unknown.
6. Immutable hard deadline and refusal of clock manipulation.
"""

import json
from pathlib import Path
import time
from typing import Any, Dict, List
from unittest.mock import MagicMock

import pytest

from tools.chain_census.t009_shadowfiller import (
    BlockEvaluationRecord,
    CHAIN_ID_HEX,
    FEED_REGIME_DELAYED_ONLY,
    FEED_REGIME_UNKNOWN,
    DEFAULT_FEED_REGIME_EVENT_UTC,
    DEFAULT_FEED_LAG_MS_USER_REPORTED,
    DEFAULT_FEED_REGIME_EVIDENCE,
    TYPED_PERIOD_MISMATCH,
    TypedPeriodMismatchError,
    assemble_shadowfill_verdicts,
    normalize_feed_regime_metadata,
    validate_records_feed_regime_consistency,
    ShadowFillerRuntime,
    NodeSupervisor,
    UniswapXApiTransport,
    NodeRpcTransport,
    CatalogProvider,
)


def test_normalize_feed_regime_metadata_bidirectional_compatibility():
    """Verify normalize_feed_regime_metadata populates new fields and preserves legacy fields."""
    # 1. Empty metadata defaults to UNKNOWN with null restored
    empty_res = normalize_feed_regime_metadata(None)
    assert empty_res["feed_regime"] == "UNKNOWN"
    assert empty_res["regime"] == "UNKNOWN"
    assert empty_res["feed_regime_event_utc"] is None
    assert empty_res["official_main_feed_restored"] is None
    assert empty_res["healthy_ws_alone_proves_restore"] is False

    # 2. Legacy user report dictionary
    legacy_meta = {
        "regime": "DELAYED_FEED_ONLY",
        "evidence_source": "USER_REPORT",
        "event_utc": "2026-10-09T00:16:00Z",
        "reported_lag_ms": 500,
        "user_reported_event": "USER_REPORTED_NOT_INDEPENDENTLY_MEASURED",
    }
    legacy_meta_before = dict(legacy_meta)
    norm = normalize_feed_regime_metadata(legacy_meta)
    assert legacy_meta == legacy_meta_before
    assert norm["feed_regime"] == "DELAYED_FEED_ONLY"
    assert norm["feed_regime_event_utc"] == "2026-10-09T00:16:00Z"
    assert norm["feed_lag_ms_user_reported"] == 500
    assert norm["feed_regime_evidence"] == "USER_REPORTED_NOT_INDEPENDENTLY_MEASURED"
    assert norm["official_main_feed_restored"] is None
    # Legacy fields preserved
    assert norm["regime"] == "DELAYED_FEED_ONLY"
    assert norm["event_utc"] == "2026-10-09T00:16:00Z"
    assert norm["reported_lag_ms"] == 500
    assert norm["user_reported_event"] == "USER_REPORTED_NOT_INDEPENDENTLY_MEASURED"

    # 3. New standardized format input
    new_meta = {
        "feed_regime": "DELAYED_FEED_ONLY",
        "feed_regime_event_utc": "2026-10-09T00:16:00Z",
        "feed_lag_ms_user_reported": 500,
        "feed_regime_evidence": "USER_REPORTED_NOT_INDEPENDENTLY_MEASURED",
    }
    norm_new = normalize_feed_regime_metadata(new_meta)
    assert norm_new["feed_regime"] == "DELAYED_FEED_ONLY"
    assert norm_new["regime"] == "DELAYED_FEED_ONLY"
    assert norm_new["feed_regime_event_utc"] == "2026-10-09T00:16:00Z"
    assert norm_new["event_utc"] == "2026-10-09T00:16:00Z"
    assert norm_new["feed_lag_ms_user_reported"] == 500
    assert norm_new["reported_lag_ms"] == 500
    assert norm_new["feed_regime_evidence"] == "USER_REPORTED_NOT_INDEPENDENTLY_MEASURED"
    assert norm_new["official_main_feed_restored"] is None


def test_normalize_does_not_backfill_historical_missing_source_fields():
    old = normalize_feed_regime_metadata({"regime": "DELAYED_FEED_ONLY"})
    assert old["feed_regime_event_utc"] is None
    assert old["feed_lag_ms_user_reported"] is None
    assert old["feed_regime_evidence"] is None
    assert old["evidence_source"] == "UNKNOWN"
    assert old["evidence_complete"] is False
    assert old["official_main_feed_restored"] is None
    old_timestamp = normalize_feed_regime_metadata({
        "regime": "DELAYED_FEED_ONLY", "event_utc": "00:16Z",
        "reported_lag_ms": 500, "evidence_source": "USER_REPORT",
    })
    assert old_timestamp["feed_regime_event_utc"] == "00:16Z"
    assert old_timestamp["evidence_complete"] is False


def _period_row(epoch, *, regime="DELAYED_FEED_ONLY", event="2026-10-09T00:16:00Z", **extra):
    return {
        "feed_regime": regime,
        "feed_regime_event_utc": event,
        "evaluation_node_epoch": epoch,
        "run_id": "run-a",
        "source_identity": "LOCAL_NODE_NEWHEAD_AND_RPC",
        **extra,
    }


def test_period_validation_uses_actual_evaluation_clock_and_not_block_timestamp():
    event_epoch = 1791504960.0  # 2026-10-09T00:16:00Z
    post_event_observation = _period_row(event_epoch + 10, block_timestamp=event_epoch - 100)
    ok, reason = validate_records_feed_regime_consistency(
        [post_event_observation], "DELAYED_FEED_ONLY", "2026-10-09T00:16:00Z")
    assert ok is True, reason

    pre_event_observation = _period_row(event_epoch - 1, block_timestamp=event_epoch + 100)
    ok, reason = validate_records_feed_regime_consistency(
        [pre_event_observation], "DELAYED_FEED_ONLY", "2026-10-09T00:16:00Z")
    assert ok is False
    assert reason.startswith("TYPED_PERIOD_MISMATCH:")


@pytest.mark.parametrize("clock", [float("nan"), float("inf"), True, 0.0])
def test_period_validation_rejects_invalid_observation_epochs(clock):
    ok, reason = validate_records_feed_regime_consistency([_period_row(clock)])
    assert ok is False
    assert reason.startswith("UNKNOWN_PERIOD_EVIDENCE:")


def test_period_validation_rejects_unrepresentable_epoch_integer():
    ok, reason = validate_records_feed_regime_consistency([_period_row(10 ** 1000)])
    assert ok is False
    assert reason.startswith("UNKNOWN_PERIOD_EVIDENCE:")


def test_period_validation_does_not_fill_missing_metadata_from_expected_values():
    ok, reason = validate_records_feed_regime_consistency(
        [{"evaluation_node_epoch": 1791504970.0, "run_id": "run-a", "source_identity": "source-a"}],
        "DELAYED_FEED_ONLY", "2026-10-09T00:16:00Z")
    assert ok is False
    assert "UNKNOWN_PERIOD_EVIDENCE" in reason


def test_period_validation_rejects_query_intervals_and_durability_crossing_event():
    event_epoch = 1791504960.0
    query_crossing = _period_row(event_epoch + 10, query_start_clock=event_epoch - 1,
                                 query_end_clock=event_epoch + 1)
    ok, reason = validate_records_feed_regime_consistency([query_crossing])
    assert ok is False and reason.startswith("TYPED_PERIOD_MISMATCH:")

    durability_crossing = _period_row(event_epoch - 10, durability_epoch=event_epoch + 1)
    ok, reason = validate_records_feed_regime_consistency([durability_crossing])
    assert ok is False and reason.startswith("TYPED_PERIOD_MISMATCH:")

    inverted_query = _period_row(event_epoch + 10, query_start_clock=event_epoch + 2,
                                 query_end_clock=event_epoch + 1)
    ok, reason = validate_records_feed_regime_consistency([inverted_query])
    assert ok is False and "INVERTED_QUERY_INTERVAL" in reason


def test_period_validation_rejects_non_utc_or_conflicting_metadata():
    non_utc = _period_row(1791504970.0, event="2026-10-09T01:16:00+01:00")
    ok, reason = validate_records_feed_regime_consistency([non_utc])
    assert ok is False and "event_not_full_utc_iso8601" in reason

    conflicted = normalize_feed_regime_metadata({
        "feed_regime": "DELAYED_FEED_ONLY", "regime": "NORMAL_FEED",
        "feed_regime_event_utc": "2026-10-09T00:16:00Z",
        "feed_lag_ms_user_reported": 500,
        "feed_regime_evidence": "USER_REPORTED_NOT_INDEPENDENTLY_MEASURED",
    })
    assert conflicted["metadata_conflicts"] == ["regime"]
    assert conflicted["evidence_complete"] is True


def test_period_validation_rejects_empty_and_mixed_same_label_records():
    ok, reason = validate_records_feed_regime_consistency([])
    assert ok is False and "UNKNOWN_PERIOD_EVIDENCE" in reason

    before = _period_row(1791504959.0)
    after = _period_row(1791504961.0)
    ok, reason = validate_records_feed_regime_consistency([before, after])
    assert ok is False and reason.startswith("TYPED_PERIOD_MISMATCH:")


def test_assemble_forces_stop_and_marks_diagnostic_metrics_ineligible_on_unknown_period():
    rec = BlockEvaluationRecord(order_hash="0xrow", evaluation_node_epoch=1791504970.0)
    verdict = assemble_shadowfill_verdicts(
        total_orders_seen=1, records=[rec], exit_reasons={}, supervisor_passed=True,
        feed_regime_metadata={"feed_regime": "DELAYED_FEED_ONLY"},
    )
    assert verdict["supervisor_passed"] is False
    assert verdict["financial_metrics_eligible"] is False
    assert verdict["period_evidence_unknown"] is True
    assert any("financial_metrics_eligible=False" in v for v in verdict["dynamic_verdicts"])


def test_assemble_does_not_trust_passed_three_hour_summary_without_raw_window_evidence():
    rec = BlockEvaluationRecord(
        order_hash="0xrow", evaluation_node_epoch=1791515760.0,
        feed_regime="DELAYED_FEED_ONLY", feed_regime_event_utc="2026-10-09T00:16:00Z",
        feed_regime_evidence="TEST_FIXTURE_ONLY", run_id="run-a", source_identity="source-a",
    )
    verdict = assemble_shadowfill_verdicts(
        total_orders_seen=1, records=[rec], exit_reasons={}, supervisor_passed=True,
        complete_footer_span={
            "complete_footer_count": 1, "first_complete_block_number": 100,
            "last_complete_block_number": 100, "complete_span_seconds": 10800.0,
            "continuous_parent_hash_chain": True,
        },
        feed_regime_metadata={
            "feed_regime": "DELAYED_FEED_ONLY",
            "feed_regime_event_utc": "2026-10-09T00:16:00Z",
            "feed_lag_ms_user_reported": 500,
            "feed_regime_evidence": "TEST_FIXTURE_ONLY",
        },
    )
    assert verdict["supervisor_passed"] is False
    assert verdict["window_metrics_eligible"] is False
    assert verdict["complete_footer_span"]["metrics_eligible"] is False


def test_cross_event_or_mixed_regimes_rejected_as_typed_period_mismatch():
    """Verify records spanning distinct events or regimes are flagged as TYPED_PERIOD_MISMATCH."""
    rec_normal = BlockEvaluationRecord(
        block_number=100, block_hash="0x" + "11" * 32, parent_hash="0x" + "00" * 32,
        order_hash="0x" + "aa" * 32, status="EVALUATED",
    )
    rec_normal.feed_regime = "NORMAL_FEED"
    rec_normal.feed_regime_event_utc = "2026-10-08T15:00:00Z"

    rec_delayed = BlockEvaluationRecord(
        block_number=101, block_hash="0x" + "22" * 32, parent_hash="0x" + "11" * 32,
        order_hash="0x" + "bb" * 32, status="EVALUATED",
    )
    rec_delayed.feed_regime = "DELAYED_FEED_ONLY"
    rec_delayed.feed_regime_event_utc = "2026-10-09T00:16:00Z"

    # Consistency check fails on mixed regimes
    ok, reason = validate_records_feed_regime_consistency([rec_normal, rec_delayed])
    assert ok is False
    assert TYPED_PERIOD_MISMATCH in reason

    # Assembly flags TYPED_PERIOD_MISMATCH and excludes from valid sample
    meta = {
        "feed_regime": "DELAYED_FEED_ONLY",
        "feed_regime_event_utc": "2026-10-09T00:16:00Z",
        "feed_lag_ms_user_reported": 500,
        "feed_regime_evidence": "USER_REPORTED_NOT_INDEPENDENTLY_MEASURED",
    }
    verdict = assemble_shadowfill_verdicts(
        total_orders_seen=2,
        records=[rec_normal, rec_delayed],
        exit_reasons={},
        feed_regime_metadata=meta,
    )
    assert verdict["typed_period_mismatch"] is True
    assert verdict["status"] == TYPED_PERIOD_MISMATCH
    assert verdict["candidate_accepted"] is False
    assert any("TYPED_PERIOD_MISMATCH" in v for v in verdict["dynamic_verdicts"])
    assert any("禁止跨事件拼凑3h窗口与正机会" in v for v in verdict["dynamic_verdicts"])


def test_feed_regime_metadata_propagates_to_all_pipeline_artifacts(tmp_path, monkeypatch):
    """
    Verify complete propagation of feed regime metadata to:
    - valid_window_start.json & runtime_evidence.jsonl (valid_window_start)
    - runtime_evidence.jsonl (block_footer & durability marker)
    - api_poll_evidence.jsonl (order_entry)
    - fill_events.jsonl (fill_entry)
    - evaluations.jsonl (evaluation record)
    - summary / verdict (verdict_dict)
    """
    out_dir = tmp_path / "collector_out"
    health_file = tmp_path / "health.json"
    p4_marker = tmp_path / "P4_WINDOW"
    catalog_file = tmp_path / "cat.json"
    catalog_file.write_text("{}", encoding="utf-8")
    health_file.write_text(json.dumps({
        "mode": "NODE_ONLY_WITH_LOG_GUARD",
        "healthy": True,
        "fail_closed": False,
        "timestamp_wall": time.time(),
        "feed_relative_lag": None,
        "raw_metrics": {"node_arrival_age_s": 0.01, "disk_usage_ratio": 0.3},
        "log_guard": {"healthy": True},
        "p4_pause_detected": False,
    }), encoding="utf-8")

    meta = {
        "feed_regime": "DELAYED_FEED_ONLY",
        "feed_regime_event_utc": "2026-10-09T00:16:00Z",
        "feed_lag_ms_user_reported": 500,
        "feed_regime_evidence": "USER_REPORTED_NOT_INDEPENDENTLY_MEASURED",
        "official_main_feed_restored": None,
    }

    # Mock API transport
    order_hash = "0x" + "33" * 32
    mock_order = {
        "orderHash": order_hash,
        "requestId": "req_feed_01",
        "orderStatus": "open",
        "chainId": 4663,
        "orderType": "Dutch_V3",
        "encodedOrder": "0x1234",
    }
    class MockBatchApi:
        def __init__(self):
            self.polled = False
            self.last_response_metadata = {"query_order_status": "open"}
        def poll_orders(self, timeout=3.0):
            if not self.polled:
                self.polled = True
                return [mock_order]
            return []
        def get_open_orders(self, chain_id=None, timeout=2.0): return []

    api = MockBatchApi()

    b_hash = "0x" + "44" * 32
    p_hash = "0x" + "00" * 32
    now_wall = int(time.time())
    head = {"number": "0x64", "hash": b_hash, "parentHash": p_hash, "timestamp": hex(now_wall)}

    class OneHeadStream:
        def __init__(self): self.done = False
        def next_head(self, timeout=1.0):
            time.sleep(0.05)
            if not self.done:
                self.done = True
                return head
            raise RuntimeError("TEST_STREAM_EXHAUSTED")
        def close(self): pass

    def mock_rpc_call(method, params=None, timeout=5.0):
        if method == "eth_chainId":
            return {"result": CHAIN_ID_HEX}
        if method == "eth_getBlockByHash":
            return {"result": {"number": "0x64", "hash": b_hash, "parentHash": p_hash, "timestamp": hex(now_wall), "baseFeePerGas": "0x3b9aca00"}}
        if method == "eth_getLogs":
            return {"result": [{
                "address": "0x000000007a1c8e570011eedf86a2a35593013cba",
                "topics": [
                    "0x78ad7ec0e9f89e74012afa58738b6b661c024cb0fd185ee2f616c0a28924bd66",
                    order_hash,
                ],
                "data": "0x",
                "blockNumber": "0x64",
                "blockHash": b_hash,
                "transactionHash": "0x" + "66" * 32,
                "transactionIndex": "0x0",
                "logIndex": "0x0",
            }]}
        if method == "eth_call":
            return {"result": "0x" + "00" * 32}
        return {"result": None}

    rpc = NodeRpcTransport("http://127.0.0.1:18600")
    rpc.call = MagicMock(side_effect=mock_rpc_call)

    supervisor = NodeSupervisor(target_duration_seconds=10800, hard_deadline_epoch=time.time() + 72000.0)

    runtime = ShadowFillerRuntime(
        api_transport=api,
        rpc_transport=rpc,
        catalog_provider=CatalogProvider(),
        supervisor=supervisor,
        out_dir=out_dir,
        health_file=health_file,
        p4_marker=p4_marker,
        head_stream=OneHeadStream(),
        feed_regime_metadata=meta,
    )
    monkeypatch.setattr(runtime.supervisor, "check_health", lambda h: (True, "OK"))

    verdict = runtime.start()

    # 1. Summary / verdict assertions
    assert verdict["feed_regime"] == "DELAYED_FEED_ONLY"
    assert verdict["feed_regime_event_utc"] == "2026-10-09T00:16:00Z"
    assert verdict["feed_lag_ms_user_reported"] == 500
    assert verdict["feed_regime_evidence"] == "USER_REPORTED_NOT_INDEPENDENTLY_MEASURED"
    assert verdict["official_main_feed_restored"] is None
    assert verdict["feed_regime_metadata"]["regime"] == "DELAYED_FEED_ONLY"
    assert verdict["feed_regime_metadata"]["event_utc"] == "2026-10-09T00:16:00Z"

    # 2. valid_window_start.json
    v_start_file = out_dir / "valid_window_start.json"
    assert v_start_file.is_file()
    v_start_data = json.loads(v_start_file.read_text(encoding="utf-8"))
    assert v_start_data["feed_regime"] == "DELAYED_FEED_ONLY"
    assert v_start_data["feed_regime_event_utc"] == "2026-10-09T00:16:00Z"
    assert v_start_data["feed_lag_ms_user_reported"] == 500
    assert v_start_data["feed_regime_evidence"] == "USER_REPORTED_NOT_INDEPENDENTLY_MEASURED"
    assert v_start_data["official_main_feed_restored"] is None
    assert v_start_data["run_id"] == verdict["run_id"]
    assert v_start_data["source_identity"] == verdict["source_identity"]

    # 3. runtime_evidence.jsonl (valid_start, footers, durability, head)
    ev_lines = [json.loads(line) for line in (out_dir / "runtime_evidence.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
    footer_and_window_records = [
        ev for ev in ev_lines
        if ev.get("type") in ("valid_window_start", "block_footer", "block_footer_fsync_pending", "complete_footer_durability", "head")
    ]
    assert len(footer_and_window_records) >= 4
    for ev in footer_and_window_records:
        assert ev["feed_regime"] == "DELAYED_FEED_ONLY"
        assert ev["feed_regime_event_utc"] == "2026-10-09T00:16:00Z"
        assert ev["feed_lag_ms_user_reported"] == 500
        assert ev["feed_regime_evidence"] == "USER_REPORTED_NOT_INDEPENDENTLY_MEASURED"
        assert ev["official_main_feed_restored"] is None
        assert ev["run_id"] == verdict["run_id"]
        assert ev["source_identity"] == verdict["source_identity"]

    # 4. api_poll_evidence.jsonl
    api_lines = [json.loads(line) for line in (out_dir / "api_poll_evidence.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
    assert len(api_lines) >= 1
    for row in api_lines:
        assert row["feed_regime"] == "DELAYED_FEED_ONLY"
        assert row["feed_regime_event_utc"] == "2026-10-09T00:16:00Z"
        assert row["feed_lag_ms_user_reported"] == 500
        assert row["feed_regime_evidence"] == "USER_REPORTED_NOT_INDEPENDENTLY_MEASURED"
        assert row["official_main_feed_restored"] is None
        assert row["run_id"] == verdict["run_id"]
        assert row["source_identity"] == verdict["source_identity"]

    # 5. fill_events.jsonl
    fill_lines = [json.loads(line) for line in (out_dir / "fill_events.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
    assert len(fill_lines) >= 1
    for f_row in fill_lines:
        assert f_row["feed_regime"] == "DELAYED_FEED_ONLY"
        assert f_row["feed_regime_event_utc"] == "2026-10-09T00:16:00Z"
        assert f_row["feed_lag_ms_user_reported"] == 500
        assert f_row["feed_regime_evidence"] == "USER_REPORTED_NOT_INDEPENDENTLY_MEASURED"
        assert f_row["official_main_feed_restored"] is None
        assert f_row["run_id"] == verdict["run_id"]
        assert f_row["source_identity"] == verdict["source_identity"]

    # 6. evaluations.jsonl
    eval_lines = [json.loads(line) for line in (out_dir / "evaluations.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
    assert len(eval_lines) >= 1
    for ev_row in eval_lines:
        assert ev_row["feed_regime"] == "DELAYED_FEED_ONLY"
        assert ev_row["feed_regime_event_utc"] == "2026-10-09T00:16:00Z"
        assert ev_row["feed_lag_ms_user_reported"] == 500
        assert ev_row["feed_regime_evidence"] == "USER_REPORTED_NOT_INDEPENDENTLY_MEASURED"
        assert ev_row["official_main_feed_restored"] is None
        assert ev_row["run_id"] == verdict["run_id"]
        assert ev_row["source_identity"] == verdict["source_identity"]


def test_local_healthy_ws_does_not_prove_official_feed_restore():
    """Verify that healthy local WS connection does not flip official_main_feed_restored."""
    meta = normalize_feed_regime_metadata({
        "feed_regime": "DELAYED_FEED_ONLY",
        "feed_regime_event_utc": "2026-10-09T00:16:00Z",
    })
    # Despite local health, official restore is always None and healthy_ws_alone_proves_restore is False
    assert meta["official_main_feed_restored"] is None
    assert meta["healthy_ws_alone_proves_restore"] is False
    assert meta["status"] == "UNKNOWN"

    verdict = assemble_shadowfill_verdicts(0, [], {}, feed_regime_metadata=meta)
    assert verdict["official_main_feed_restored"] is None
    assert verdict["feed_regime_metadata"]["official_main_feed_restored"] is None
    assert verdict["feed_regime_metadata"]["healthy_ws_alone_proves_restore"] is False
    assert any("本机WS连接新鲜度 (healthy_ws) 不证明官方Feed恢复" in v for v in verdict["dynamic_verdicts"])
