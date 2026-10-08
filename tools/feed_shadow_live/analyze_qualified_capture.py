#!/usr/bin/env python3
"""Offline causal prediction-vs-8548 log audit for a completed capture.

Only library-shaped qualified block records are candidates. A plain JSON
``qualified: true`` claim is deliberately ignored. Matching is whole-payload:
block, tx, emitter/pool key, topic0, within-tx event ordinal, all topics and data.
This is an offline evidence join, not a cryptographic attestation of the writer.
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import math
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Iterator

MAX_LINE_BYTES = 16 * 1024 * 1024
MAX_DECOMPRESSED_BYTES = 2 * 1024 * 1024 * 1024
MIN_READY_WINDOW_NS = 1_800 * 1_000_000_000
T009_RETRY_TAG = "T009_FINALGUARD_SINGLE_RETRY_20261008"
T009_RETRY_MINIMUM_SECONDS = 1_500
T009_STOP_BEFORE_UTC = "2026-10-08T14:19:00Z"
BLOCK_OUTPUT_SCHEMA = "feed_sequential_shadow.output.v1"

TOPIC_TO_POOL_TYPE = {
    "0x1c411e9a96e071241c2f21f7726b17ae89e3cab4c78be50e062b03a9fffbbad1": "V2",
    "0xd78ad95fa46c994b6551d0da85fc275fe613ce37657fb8d5e3d130840159d822": "V2",
    "0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67": "V3",
    "0x19b47279256b2a23a1665c810c8d55a1758940ee09377d4f8d26497a3577dc83": "ALGEBRA",
    "0x40e9cecb9f5f1f1c5b9c97dec2917b7ee92e57ba5563708daca94dd84ad7112f": "V4",
}
V4_MANAGER = "0x8366a39cc670b4001a1121b8f6a443a643e40951"
REQUIRED_GATES = (
    "parent_anchor", "prefix_complete", "environment_complete", "chain_id_matches",
    "l1_context_complete", "arbos_semantics_supported",
)


class CaptureError(ValueError):
    pass


def _mono(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


def _hex_identity(value: Any, name: str, width: int | None = None) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{name} missing")
    value = value.lower()
    if not value.startswith("0x") or len(value) < 4 or (width is not None and len(value) != 2 + width * 2):
        raise ValueError(f"{name} malformed")
    try:
        bytes.fromhex(value[2:])
    except ValueError as exc:
        raise ValueError(f"{name} malformed hex") from exc
    return value


def _collector(doc: dict[str, Any]) -> dict[str, Any]:
    row = doc.get("collector") if doc.get("kind") == "observed" else None
    return row if isinstance(row, dict) else doc


def _raw_object(value: Any, name: str) -> dict[str, Any]:
    if isinstance(value, str):
        value = json.loads(value)
    if not isinstance(value, dict):
        raise ValueError(f"{name} is not an object")
    return value


def _parse_actual_log(record: dict[str, Any], mono: int | None) -> dict[str, Any] | None:
    raw = _raw_object(record.get("raw"), "8548 log raw")
    log = raw.get("params", {}).get("result")
    if not isinstance(log, dict) and isinstance(raw.get("topics"), list):
        log = raw
    if not isinstance(log, dict) or log.get("removed") is True:
        return None
    topics = log.get("topics")
    if not isinstance(topics, list) or not topics or any(not isinstance(x, str) for x in topics):
        raise ValueError("actual log has incomplete topics")
    topic0 = _hex_identity(topics[0], "topic0", 32)
    pool_type = TOPIC_TO_POOL_TYPE.get(topic0)
    if pool_type is None:
        return None
    address = _hex_identity(log.get("address"), "log.address", 20)
    pool_key = address
    if pool_type == "V4":
        if address != V4_MANAGER or len(topics) < 2:
            raise ValueError("V4 log lacks canonical PoolManager/topic1 poolId identity")
        pool_key = _hex_identity(topics[1], "V4 poolId", 32)
    block_number = log.get("blockNumber", record.get("block"))
    if isinstance(block_number, str) and block_number.startswith("0x"):
        block_number = int(block_number, 16)
    if not isinstance(block_number, int) or isinstance(block_number, bool):
        raise ValueError("actual log missing block number")
    tx_hash = _hex_identity(log.get("transactionHash"), "transactionHash", 32)
    log_index = log.get("logIndex")
    if not isinstance(log_index, str) or not log_index.startswith("0x"):
        raise ValueError("actual log missing logIndex")
    data = log.get("data")
    if not isinstance(data, str) or not data.startswith("0x"):
        raise ValueError("actual log missing full data payload")
    bytes.fromhex(data[2:])
    return {
        "block_number": block_number,
        "block_hash": _hex_identity(log.get("blockHash"), "blockHash", 32),
        "tx_hash": tx_hash,
        "tx_index": _optional_int(log.get("transactionIndex"), 16),
        "log_index": int(log_index, 16),
        "pool_type": pool_type,
        "pool_key": pool_key,
        "address": address,
        "topics": [x.lower() for x in topics],
        "data": data.lower(),
        "mono_ns": mono,
    }


def _optional_int(value: Any, base: int | None = None) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.startswith("0x"):
        try:
            return int(value, 16)
        except ValueError:
            return None
    return None


def _prediction_qualification(doc: dict[str, Any], *, allow_legacy_t008: bool = False) -> tuple[dict[str, Any] | None, str | None]:
    if doc.get("kind") != "simulation_result":
        return None, "unexpected_prediction_record_kind"
    result = doc.get("result")
    if not isinstance(result, dict) or result.get("schema") != BLOCK_OUTPUT_SCHEMA:
        return None, "missing_rust_block_output_schema"

    # Strict T009 mode gating: support mode and execution_mode, reject conflicts, require HOT
    doc_mode = doc.get("mode")
    doc_exec_mode = doc.get("execution_mode")
    res_mode = result.get("mode") if isinstance(result, dict) else None
    res_exec_mode = result.get("execution_mode") if isinstance(result, dict) else None

    modes_seen = [str(m).strip().upper() for m in (doc_mode, res_mode) if m is not None and not isinstance(m, bool) and str(m).strip()]
    exec_modes_seen = [str(m).strip().upper() for m in (doc_exec_mode, res_exec_mode) if m is not None and not isinstance(m, bool) and str(m).strip()]

    all_mode_tokens = set(modes_seen + exec_modes_seen)
    if len(all_mode_tokens) > 1:
        return None, "mode_and_execution_mode_conflict"

    if not all_mode_tokens:
        if not allow_legacy_t008:
            return None, "missing_execution_mode_field"
        effective_mode = "HOT"
    else:
        effective_mode = next(iter(all_mode_tokens))

    if effective_mode != "HOT":
        if effective_mode in ("COLD", "BACKGROUND") or doc.get("worker") == "background":
            return None, "cold_or_background_worker_record"
        return None, "unknown_execution_mode"

    if doc.get("worker") == "background":
        return None, "cold_or_background_worker_record"

    # Strict T009 hot_path_rpc_calls gating: must be true int 0, reject bool, None, missing, non-zero
    hot_rpc_found = False
    hot_rpc_val: Any = None
    for src in (doc, result, result.get("qualification") if isinstance(result, dict) else None):
        if isinstance(src, dict) and "hot_path_rpc_calls" in src:
            hot_rpc_val = src["hot_path_rpc_calls"]
            hot_rpc_found = True
            break

    if not hot_rpc_found or hot_rpc_val is None:
        if not allow_legacy_t008:
            return None, "missing_hot_path_rpc_calls"
    else:
        if isinstance(hot_rpc_val, bool):
            return None, "hot_path_rpc_calls_invalid_bool"
        if not isinstance(hot_rpc_val, int):
            return None, "hot_path_rpc_calls_invalid_type"
        if hot_rpc_val != 0:
            return None, "hot_path_rpc_calls_nonzero"
    if (
        doc.get("status") != "QUALIFIED_BLOCK_PREDICTION"
        or doc.get("qualified") is not True
        or doc.get("prediction_counted") is not True
        or _optional_int(doc.get("block_output_attempts")) is None
        or _optional_int(doc.get("block_output_attempts")) < 1
    ):
        return None, "automatic_worker_did_not_count_a_qualified_prediction"
    if result.get("status") != "NITRO_REVM_SEQUENTIAL_COMPLETE":
        return None, "rust_block_output_status_not_complete"
    q = result.get("qualification")
    if not isinstance(q, dict):
        return None, "missing_rust_block_qualification"
    if q.get("qualified") is not True:
        return None, "rust_block_qualification_not_true"
    gates = q.get("gates")
    if not isinstance(gates, dict) or any(gates.get(name) is not True for name in REQUIRED_GATES):
        return None, "required_library_gate_missing_or_false"
    done = _mono(doc.get("prediction_done_mono_ns"))
    received = _mono(doc.get("feed_received_mono_ns"))
    if done is None or received is None:
        return None, "missing_same_host_monotonic_timestamps"
    if done < received:
        return None, "prediction_done_precedes_feed_receive"
    number = _optional_int(result.get("block_number"))
    if number is None:
        return None, "missing_predicted_block_number"
    tx_results = result.get("tx_results")
    decoded_tx_count = _optional_int(result.get("decoded_tx_count"))
    if not isinstance(tx_results, list) or not tx_results or decoded_tx_count != len(tx_results):
        return None, "missing_tx_results"
    if result.get("decoded_hashes_match_expected") is not True:
        return None, "feed_prefix_hashes_not_verified"
    rows: list[dict[str, Any]] = []
    for tx in tx_results:
        if not isinstance(tx, dict) or tx.get("status") not in ("SUCCESS", "REVERT", "HALT") or tx.get("error") is not None:
            return None, "block_contains_missing_or_failed_tx_result"
        try:
            tx_hash = _hex_identity(tx.get("tx_hash"), "predicted tx_hash", 32)
        except ValueError:
            return None, "predicted_tx_hash_missing_or_malformed"
        logs = tx.get("logs")
        if not isinstance(logs, list):
            return None, "predicted_tx_logs_missing"
        for ordinal, log in enumerate(logs):
            parsed = _parse_predicted_log(log, tx_hash, number, ordinal)
            if parsed is not None:
                rows.append(parsed)
    return {
        "block_number": number,
        "feed_received_mono_ns": received,
        "prediction_done_ns": done,
        "prediction_transport_ready_ns": _mono(result.get("prediction_transport_ready_mono_ns")),
        "prediction_result_received_ns": _mono(result.get("prediction_result_received_mono_ns")),
        "prediction_latency_ms": (done - received) / 1_000_000,
        "logs": rows,
    }, None


def _parse_predicted_log(log: Any, tx_hash: str, block_number: int, ordinal: int) -> dict[str, Any] | None:
    if not isinstance(log, dict):
        raise ValueError("predicted log row is not an object")
    topics = log.get("topics")
    if not isinstance(topics, list) or not topics or any(not isinstance(x, str) for x in topics):
        raise ValueError("predicted log missing full topics")
    topic0 = _hex_identity(topics[0], "predicted topic0", 32)
    pool_type = TOPIC_TO_POOL_TYPE.get(topic0)
    if pool_type is None:
        return None
    address = _hex_identity(log.get("address"), "predicted log address", 20)
    pool_key = address
    if pool_type == "V4":
        if address != V4_MANAGER or len(topics) < 2:
            raise ValueError("predicted V4 log lacks PoolManager/topic1 poolId")
        pool_key = _hex_identity(topics[1], "predicted V4 poolId", 32)
    data = log.get("data")
    if not isinstance(data, str) or not data.startswith("0x"):
        raise ValueError("predicted log missing full data")
    bytes.fromhex(data[2:])
    return {
        "block_number": block_number,
        "tx_hash": tx_hash,
        "ordinal": ordinal,
        "pool_type": pool_type,
        "pool_key": pool_key,
        "address": address,
        "topics": [x.lower() for x in topics],
        "data": data.lower(),
    }


class QualifiedCaptureAnalyzer:
    def __init__(self, *, allow_legacy_t008: bool = False, capture_start_mono_ns: int | None = None) -> None:
        self.allow_legacy_t008 = allow_legacy_t008
        self.capture_start_arg_ns = _mono(capture_start_mono_ns)
        self.capture_plan: dict[str, Any] | None = None
        self.retry_authorization_valid = False
        self.capture_metadata_errors: list[str] = []
        if capture_start_mono_ns is not None and self.capture_start_arg_ns is None:
            self.capture_metadata_errors.append("capture_start_cli_must_be_nonnegative_integer")
        self.ready_ns: int | None = None
        self.end_ns: int | None = None
        self.end_status: str | None = None
        self.summary_clean = False
        self.successful_exit = False
        self.clock_verified = False
        self.whitelist_v2v3: set[str] | None = None
        self.whitelist_v4: set[str] | None = None
        self.whitelist_complete = False
        self.candidate_feed_source: dict[int, int] = {}
        self.predictions: dict[int, dict[str, Any]] = {}
        self.conflicting_predictions: set[int] = set()
        self.unqualified_blocks: dict[int, dict[str, Any]] = {}
        self.rejected_predictions: Counter[str] = Counter()
        self.raw_actual_logs: list[dict[str, Any]] = []
        self.actual_logs: list[dict[str, Any]] = []
        self.duplicate_actuals = 0
        self.errors: list[dict[str, Any]] = []
        self.discarded_blocks: dict[int, list[dict[str, Any]]] = defaultdict(list)
        self.mismatch_intervals: list[dict[str, Any]] = []
        self.open_mismatches: dict[int, dict[str, Any]] = {}
        self.mismatch_events_valid = True
        self.rows = 0

    def consume(self, line_no: int, doc: dict[str, Any]) -> None:
        self.rows += 1
        if doc.get("kind") == "summary":
            result = doc.get("result")
            self.summary_clean = doc.get("input_closed") is True and isinstance(result, dict) and result.get("early_pipe_close") is False
        elif doc.get("kind") == "collector_exit":
            self.successful_exit = doc.get("successful") is True
        elif doc.get("kind") == "causal_input_candidate":
            mapping = doc.get("mapping")
            child = doc.get("child_header_known_fields")
            feed_source = _mono(doc.get("feed_source_mono_ns"))
            if (
                isinstance(mapping, dict)
                and mapping.get("locked_before_feed") is True
                and feed_source is not None
            ):
                child_number = _optional_int(child.get("number")) if isinstance(child, dict) else None
                if child_number is None and isinstance(doc.get("parent_anchor"), dict):
                    p_num = _optional_int(doc["parent_anchor"].get("number"))
                    if p_num is not None:
                        child_number = p_num + 1
                if child_number is not None:
                    if child_number not in self.candidate_feed_source:
                        self.candidate_feed_source[child_number] = feed_source
                    else:
                        self.candidate_feed_source[child_number] = min(self.candidate_feed_source[child_number], feed_source)
        if doc.get("kind") == "simulation_result":
            candidate, rejected = _prediction_qualification(doc, allow_legacy_t008=self.allow_legacy_t008)
            if candidate is None:
                self.rejected_predictions[rejected or "unknown"] += 1
                result = doc.get("result")
                if isinstance(result, dict) and result.get("schema") == BLOCK_OUTPUT_SCHEMA:
                    number = _optional_int(result.get("block_number"))
                    if number is not None:
                        qualification = result.get("qualification")
                        reasons = qualification.get("reasons", []) if isinstance(qualification, dict) else []
                        if not isinstance(reasons, list):
                            reasons = []
                        self.unqualified_blocks[number] = {
                            "status": result.get("status"),
                            "reason": rejected,
                            "qualification_reasons": [x for x in reasons if isinstance(x, str)],
                        }
            else:
                if self.whitelist_complete:
                    candidate["logs"] = [
                        row for row in candidate["logs"]
                        if row["pool_key"] in (
                            self.whitelist_v4 if row["pool_type"] == "V4" else self.whitelist_v2v3
                        )
                    ]
                number = candidate["block_number"]
                if number in self.conflicting_predictions:
                    return
                old = self.predictions.get(number)
                if old is not None and old != candidate:
                    self.rejected_predictions["conflicting_prediction_same_block"] += 1
                    self.predictions.pop(number, None)
                    self.conflicting_predictions.add(number)
                elif old is None:
                    self.predictions[number] = candidate

        record = _collector(doc)
        kind = record.get("kind")
        if kind == "start":
            self.clock_verified = record.get("clock_implementation") == "clock_gettime(CLOCK_MONOTONIC)"
            inputs = record.get("inputs")
            if isinstance(inputs, dict):
                try:
                    v2v3_raw = inputs.get("v2v3_addresses")
                    v4_raw = inputs.get("v4_pool_ids")
                    if not isinstance(v2v3_raw, list) or not isinstance(v4_raw, list):
                        raise ValueError("collector whitelist arrays missing")
                    v2v3_values = [_hex_identity(x, "whitelist V2/V3 address", 20) for x in v2v3_raw]
                    v4_values = [_hex_identity(x, "whitelist V4 pool id", 32) for x in v4_raw]
                    v2v3, v4 = set(v2v3_values), set(v4_values)
                    counts_match = (
                        len(v2v3) == len(v2v3_values) == _optional_int(inputs.get("v2v3_count"))
                        and len(v4) == len(v4_values) == _optional_int(inputs.get("v4_count"))
                        and len(v2v3) + len(v4) == _optional_int(inputs.get("whitelist_total"))
                    )
                    hashes_valid = all(
                        isinstance(inputs.get(name), str)
                        and len(inputs[name]) == 64
                        and all(c in "0123456789abcdefABCDEF" for c in inputs[name])
                        for name in ("pool_whitelist_sha256", "watchlist_sha256")
                    )
                    self.whitelist_complete = (
                        inputs.get("capture_scope") == "full_whitelist"
                        and counts_match
                        and hashes_valid
                    )
                    if self.whitelist_complete:
                        self.whitelist_v2v3, self.whitelist_v4 = v2v3, v4
                except (TypeError, ValueError):
                    self.whitelist_complete = False
        elif kind == "channels_ready":
            self.ready_ns = _mono(record.get("mono_ns"))
        elif kind == "capture_plan":
            self.capture_plan = dict(record)
            if record.get("retry_authorization_tag") == T009_RETRY_TAG and record.get("minimum_valid_duration_s") == T009_RETRY_MINIMUM_SECONDS:
                self.retry_authorization_valid = True
            else:
                self.capture_metadata_errors.append("capture_plan_missing_this_round_retry_authorization")
        elif kind == "block_discarded":
            number = _optional_int(record.get("number"))
            if number is None:
                self.capture_metadata_errors.append("block_discarded_missing_block_number")
            else:
                self.discarded_blocks[number].append({
                    "feed_seq": _optional_int(record.get("feed_seq")),
                    "hash": record.get("hash"),
                    "mono_ns": _mono(record.get("mono_ns")),
                    "reason": record.get("reason"),
                })
        elif kind == "mismatch_started":
            started = _mono(record.get("started_mono_ns"))
            if started is None or started in self.open_mismatches:
                self.mismatch_events_valid = False
                self.capture_metadata_errors.append("invalid_or_duplicate_mismatch_started")
            else:
                self.open_mismatches[started] = {"start_ns": started, "end_ns": None, "reason": record.get("reason")}
        elif kind == "mismatch_recovered":
            started = _mono(record.get("started_mono_ns"))
            recovered = _mono(record.get("recovered_mono_ns"))
            interval = self.open_mismatches.pop(started, None) if started is not None else None
            if interval is None or recovered is None or recovered < started:
                self.mismatch_events_valid = False
                self.capture_metadata_errors.append("mismatch_recovered_without_valid_start")
            else:
                interval["end_ns"] = recovered
                interval["duration_ns"] = recovered - started
                self.mismatch_intervals.append(interval)
        elif kind == "end":
            self.end_ns = _mono(record.get("mono_ns"))
            self.end_status = record.get("status") if isinstance(record.get("status"), str) else None
        elif kind == "logs":
            mono = _mono(record.get("mono_ns"))
            try:
                parsed = _parse_actual_log(record, mono)
                if parsed is not None:
                    self.raw_actual_logs.append(parsed)
                    if self.ready_ns is not None and mono is not None and mono < self.ready_ns:
                        return
                    if self.end_ns is not None and mono is not None and mono > self.end_ns:
                        return
                    self.actual_logs.append(parsed)
            except Exception as exc:
                self.errors.append({"line": line_no, "error": f"{type(exc).__name__}: {exc}"})

    def result(self, *, gzip_eof_validated: bool, source_sha256: str, source_size_bytes: int) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        explicit_start_matches = self.capture_start_arg_ns is not None and self.ready_ns == self.capture_start_arg_ns
        planned_end_ns = _mono(self.capture_plan.get("target_end_mono_ns")) if self.capture_plan else None
        plan_start_ns = _mono(self.capture_plan.get("channels_ready_mono_ns")) if self.capture_plan else None
        if self.retry_authorization_valid and (plan_start_ns != self.ready_ns or planned_end_ns is None or self.capture_plan.get("stop_before_utc") != T009_STOP_BEFORE_UTC):
            self.capture_metadata_errors.append("capture_plan_window_fields_missing_or_inconsistent")
        retry_window_enabled = self.retry_authorization_valid and explicit_start_matches and plan_start_ns == self.ready_ns and planned_end_ns is not None and self.capture_plan.get("stop_before_utc") == T009_STOP_BEFORE_UTC
        if self.capture_start_arg_ns is not None and not explicit_start_matches:
            self.capture_metadata_errors.append("capture_start_cli_does_not_match_channels_ready")
        if retry_window_enabled:
            planned_end_ns = planned_end_ns or self.end_ns
            raw_window_ns = planned_end_ns - self.capture_start_arg_ns if planned_end_ns is not None else None
            clip_start = self.capture_start_arg_ns
        else:
            raw_window_ns = self.end_ns - self.ready_ns if self.ready_ns is not None and self.end_ns is not None else None
            clip_start = self.ready_ns
            planned_end_ns = self.end_ns
        clipped_intervals: list[dict[str, Any]] = []
        if clip_start is not None and planned_end_ns is not None and planned_end_ns >= clip_start:
            intervals = list(self.mismatch_intervals)
            intervals.extend({**v, "end_ns": planned_end_ns, "open_at_capture_end": True} for v in self.open_mismatches.values())
            for interval in intervals:
                left = max(clip_start, interval["start_ns"])
                right = min(planned_end_ns, interval["end_ns"] if interval["end_ns"] is not None else planned_end_ns)
                if right > left:
                    clipped_intervals.append({"start_mono_ns": left, "end_mono_ns": right, "duration_ns": right-left, "reason": interval.get("reason"), "open_at_capture_end": interval.get("open_at_capture_end", False)})
        badspan_ns = sum(x["duration_ns"] for x in clipped_intervals)
        effective_window_ns = max(0, raw_window_ns - badspan_ns) if raw_window_ns is not None else None
        minimum_ns = (T009_RETRY_MINIMUM_SECONDS if retry_window_enabled else MIN_READY_WINDOW_NS / 1e9) * 1_000_000_000
        completed = (
            gzip_eof_validated and self.end_status == "COMPLETED" and self.summary_clean
            and self.successful_exit and self.ready_ns is not None and self.end_ns is not None
            and effective_window_ns is not None and effective_window_ns >= minimum_ns
            and self.mismatch_events_valid and (not self.capture_metadata_errors)
        )
        # Deduplicate real node log callbacks by canonical log identity. Conflicting
        # copies are retained as an error, never selected for favorable matching.
        full_actual_by_id: dict[tuple[Any, ...], dict[str, Any]] = {}
        full_conflicts: set[tuple[Any, ...]] = set()
        source_logs = self.raw_actual_logs if self.raw_actual_logs else self.actual_logs
        for row in source_logs:
            identity = (row["block_hash"], row["tx_hash"], row["log_index"])
            prior = full_actual_by_id.get(identity)
            if prior is None:
                full_actual_by_id[identity] = row
            else:
                prior_payload = {k: v for k, v in prior.items() if k != "mono_ns"}
                row_payload = {k: v for k, v in row.items() if k != "mono_ns"}
                if prior_payload != row_payload:
                    full_conflicts.add(identity)
                elif row["mono_ns"] is not None and (prior["mono_ns"] is None or row["mono_ns"] < prior["mono_ns"]):
                    # Repeated identical callback: retain first same-host arrival.
                    full_actual_by_id[identity] = row
        full_actual = [r for k, r in full_actual_by_id.items() if k not in full_conflicts]
        full_conflict_rows = [dict(full_actual_by_id[k], conflicted=True) for k in full_conflicts if k in full_actual_by_id]
        all_capture_actual = (full_actual + full_conflict_rows) if completed and self.clock_verified else []

        def in_ready_window(row: dict[str, Any]) -> bool:
            m = row.get("mono_ns")
            if m is None:
                return True
            if self.ready_ns is not None and m < self.ready_ns:
                return False
            if self.end_ns is not None and m > self.end_ns:
                return False
            return True

        capture_actual = [r for r in all_capture_actual if in_ready_window(r)]

        mismatch_affected_blocks = {
            number for number, prediction in self.predictions.items()
            if any(interval["start_mono_ns"] <= prediction["feed_received_mono_ns"] < interval["end_mono_ns"] for interval in clipped_intervals)
        }
        excluded_prediction_blocks = set(self.discarded_blocks) | mismatch_affected_blocks
        qualified_blocks = (set(self.predictions) - excluded_prediction_blocks) if completed and self.clock_verified else set()
        # Conditional exact hit rate uses every actual pool log in blocks whose
        # entire prefix qualified. Unqualified blocks remain coverage-only.
        actual_in_scope = [r for r in capture_actual if r["block_number"] in qualified_blocks]
        coverage_by_kind: Counter[str] = Counter()
        coverage_by_pool: dict[str, Counter[str]] = defaultdict(Counter)
        for row in capture_actual:
            number = row["block_number"]
            if number in qualified_blocks:
                kind = "qualified"
            elif number not in self.unqualified_blocks:
                kind = "no_block_result"
            else:
                detail = self.unqualified_blocks[number]
                reason_blob = " ".join([str(detail.get("status") or ""), str(detail.get("reason") or ""), *detail.get("qualification_reasons", [])]).lower()
                if any(x in reason_blob for x in ("missing_state", "hot_miss", "missing_account", "missing_slot", "state_not_ready", "parent_state_miss", "state_absent")):
                    kind = "missing_state"
                elif "queue" in reason_blob or "retryable" in reason_blob:
                    kind = "queue_or_retryable_skip"
                elif "unsupported" in reason_blob:
                    kind = "unsupported_or_unmodeled"
                else:
                    kind = "other_unqualified_result"
            coverage_by_kind[kind] += 1
            coverage_by_pool[row["pool_type"]][kind] += 1
        pred_rows = [r for n, pred in self.predictions.items() if n in qualified_blocks for r in pred["logs"]]
        actual_index = _event_index([r for r in actual_in_scope if not r.get("conflicted")])
        pred_index = _event_index(pred_rows)
        actual_used: set[tuple[Any, ...]] = set()
        predicted_used: set[tuple[Any, ...]] = set()
        matched: list[dict[str, Any]] = []
        mismatches: list[dict[str, Any]] = []
        for key, pred in pred_index.items():
            actual_row = actual_index.get(key)
            if actual_row is None:
                mismatches.append({"key": key, "status": "PREDICTED_NOT_IN_8548", "pool_type": pred["pool_type"]})
                continue
            predicted_used.add(key)
            actual_used.add(key)
            payload_equal = pred["topics"] == actual_row["topics"] and pred["data"] == actual_row["data"]
            if payload_equal:
                block_num = pred["block_number"]
                pred_done = self.predictions[block_num]["prediction_done_ns"]
                feed_received = self.predictions[block_num]["feed_received_mono_ns"]
                actual_mono = actual_row["mono_ns"]
                feed_source_mono = self.candidate_feed_source.get(block_num)
                net_ms = (actual_mono - pred_done) / 1_000_000 if actual_mono is not None else None
                transport_ready = self.predictions[block_num]["prediction_transport_ready_ns"]
                result_received = self.predictions[block_num]["prediction_result_received_ns"]
                net_transport_ready_ms = (actual_mono - transport_ready) / 1_000_000 if actual_mono is not None and transport_ready is not None else None
                net_result_consumed_ms = (actual_mono - result_received) / 1_000_000 if actual_mono is not None and result_received is not None else None
                feedlead_ms = (actual_mono - feed_received) / 1_000_000 if (actual_mono is not None and feed_received is not None) else None
                source_feedlead_ms = (actual_mono - feed_source_mono) / 1_000_000 if (actual_mono is not None and feed_source_mono is not None) else None
                matched.append({
                    "key": key,
                    "block_number": block_num,
                    "pool_type": pred["pool_type"],
                    "payload_exact": True,
                    "net_ms": net_ms,
                    "prediction_done_mono_ns": pred_done,
                    "prediction_transport_ready_mono_ns": transport_ready,
                    "prediction_result_received_mono_ns": result_received,
                    "actual_log_arrival_mono_ns": actual_mono,
                    "net_transport_ready_ms": net_transport_ready_ms,
                    "net_result_consumed_ms": net_result_consumed_ms,
                    "feedlead_ms": feedlead_ms,
                    "source_feedlead_ms": source_feedlead_ms,
                })
            else:
                mismatches.append({"key": key, "status": "PAYLOAD_MISMATCH", "pool_type": pred["pool_type"], "predicted_topics": pred["topics"], "actual_topics": actual_row["topics"], "predicted_data": pred["data"], "actual_data": actual_row["data"]})
        for key, row in actual_index.items():
            if key not in predicted_used:
                mismatches.append({"key": key, "status": "ACTUAL_NOT_PREDICTED", "pool_type": row["pool_type"]})
        for row in actual_in_scope:
            if row.get("conflicted"):
                mismatches.append({"key": (row["block_number"], row["tx_hash"], row["pool_key"], row["topics"][0], row["log_index"]), "status": "CONFLICTING_ACTUAL_LOG_IDENTITY", "pool_type": row["pool_type"]})

        # Full-window slow cluster analysis across all ready-window actual blocks.
        # Uses causal_input_candidate raw source CLOCK_MONOTONIC ns, not Rust handling mono.
        # Unknown feed blocks cannot be assumed to be fast.
        ready_actual_blocks = set(r["block_number"] for r in capture_actual)
        slow_cluster_blocks: set[int] = set()
        fast_cluster_blocks: set[int] = set()
        unknown_feed_blocks: set[int] = set()

        for number in ready_actual_blocks:
            feed_source_mono = self.candidate_feed_source.get(number)
            if feed_source_mono is None:
                unknown_feed_blocks.add(number)
                continue
            block_actuals = [r for r in capture_actual if r["block_number"] == number and not r.get("conflicted")]
            is_slow = False
            for a_row in block_actuals:
                mono = a_row.get("mono_ns")
                if mono is not None and (mono - feed_source_mono) >= 100_000_000:
                    is_slow = True
                    break
            if is_slow:
                slow_cluster_blocks.add(number)
            else:
                fast_cluster_blocks.add(number)

        total_slow_cluster_blocks = len(slow_cluster_blocks)
        covered_slow_blocks = slow_cluster_blocks & qualified_blocks
        missed_slow_blocks = slow_cluster_blocks - qualified_blocks
        block_coverage_rate = len(covered_slow_blocks) / total_slow_cluster_blocks if total_slow_cluster_blocks > 0 else None

        slow_actual_logs = [r for r in capture_actual if r["block_number"] in slow_cluster_blocks and not r.get("conflicted")]
        slow_actual_logs_total = len(slow_actual_logs)
        slow_actual_logs_in_qualified = len([r for r in slow_actual_logs if r["block_number"] in qualified_blocks])
        slow_exact_matches = len([m for m in matched if m["block_number"] in slow_cluster_blocks])
        slow_event_coverage_rate = slow_exact_matches / slow_actual_logs_total if slow_actual_logs_total > 0 else None

        sc_all_matched = [m for m in matched if m.get("block_number") in covered_slow_blocks and m.get("net_ms") is not None]
        sc_all_nets = [m["net_ms"] for m in sc_all_matched]
        sc_all_stats = _stats(sc_all_nets)

        sc_ge100_matched = [m for m in sc_all_matched if m.get("source_feedlead_ms") is not None and m["source_feedlead_ms"] >= 100.0]
        sc_ge100_nets = [m["net_ms"] for m in sc_ge100_matched]
        sc_ge100_stats = _stats(sc_ge100_nets)
        sc_all_transport_stats = _stats([m["net_transport_ready_ms"] for m in sc_all_matched if m.get("net_transport_ready_ms") is not None])
        sc_all_consumed_stats = _stats([m["net_result_consumed_ms"] for m in sc_all_matched if m.get("net_result_consumed_ms") is not None])
        sc_ge100_transport_stats = _stats([m["net_transport_ready_ms"] for m in sc_ge100_matched if m.get("net_transport_ready_ms") is not None])
        sc_ge100_consumed_stats = _stats([m["net_result_consumed_ms"] for m in sc_ge100_matched if m.get("net_result_consumed_ms") is not None])

        slow_cluster_analysis = {
            "status": "UNKNOWN" if total_slow_cluster_blocks == 0 else ("DEGENERATE" if total_slow_cluster_blocks < 30 else "DESCRIPTIVE"),
            "definition": "block containing at least one whitelisted actual log with (actual_log_mono_ns - raw_feed_source_mono_ns) >= 100_000_000 (100ms)",
            "classification": {
                "ready_window_actual_blocks_total": len(ready_actual_blocks),
                "slow_cluster_blocks_total": total_slow_cluster_blocks,
                "fast_cluster_blocks_total": len(fast_cluster_blocks),
                "unknown_feed_blocks_total": len(unknown_feed_blocks),
                "unknown_feed_rule": "blocks without causal_input_candidate raw feed source are classified as unknown_feed, never fast",
            },
            "slow_cluster_coverage": {
                "total_slow_cluster_blocks": total_slow_cluster_blocks,
                "covered_slow_cluster_blocks": len(covered_slow_blocks),
                "missed_slow_cluster_blocks": len(missed_slow_blocks),
                "block_coverage_rate": block_coverage_rate,
                "slow_cluster_actual_logs_total": slow_actual_logs_total,
                "slow_cluster_actual_logs_in_qualified_blocks": slow_actual_logs_in_qualified,
                "slow_cluster_exact_matches": slow_exact_matches,
                "event_coverage_rate": slow_event_coverage_rate,
            },
            "qualified_slow_cluster_net": {
                "all_events_in_slow_clusters": sc_all_stats,
                "ge_100ms_events_only": sc_ge100_stats,
            },
            "qualified_slow_cluster_alternative_net": {
                "all_events_in_slow_clusters": {
                    "net_transport_ready": sc_all_transport_stats,
                    "net_result_consumed": sc_all_consumed_stats,
                },
                "ge_100ms_events_only": {
                    "net_transport_ready": sc_ge100_transport_stats,
                    "net_result_consumed": sc_ge100_consumed_stats,
                },
            },
            "slow_cluster_block_count": total_slow_cluster_blocks,
            "covered_slow_cluster_block_count": len(covered_slow_blocks),
            "missed_slow_cluster_block_count": len(missed_slow_blocks),
            "all_events_in_slow_clusters": sc_all_stats,
            "ge_100ms_events_only": sc_ge100_stats,
        }

        pool_types = sorted(set([r["pool_type"] for r in actual_in_scope] + [r["pool_type"] for r in pred_rows]))
        per_pool: dict[str, Any] = {}
        net_values: list[float] = []
        for pool in pool_types:
            a = [r for r in actual_in_scope if r["pool_type"] == pool]
            p = [r for r in pred_rows if r["pool_type"] == pool]
            m = [r for r in matched if r["pool_type"] == pool]
            nets = [r["net_ms"] for r in m if r["net_ms"] is not None]
            net_values.extend(nets)
            per_pool[pool] = {
                "actual_denominator": len(a),
                "prediction_denominator": len(p) if self.whitelist_complete else None,
                "exact_payload_matches": len(m),
                "conditional_exact_hitrate": len(m) / len(a) if a and qualified_blocks else None,
                "prediction_precision": len(m) / len(p) if p and qualified_blocks and self.whitelist_complete else None,
                "false_positive_predictions": sum(x["status"] in ("PREDICTED_NOT_IN_8548", "PAYLOAD_MISMATCH") for x in mismatches if x["pool_type"] == pool) if self.whitelist_complete else None,
                "unpredicted_actuals": sum(x["status"] in ("ACTUAL_NOT_PREDICTED", "CONFLICTING_ACTUAL_LOG_IDENTITY") for x in mismatches if x["pool_type"] == pool),
                "status": "UNKNOWN_NO_QUALIFIED_BLOCKS" if not qualified_blocks else ("DEGENERATE" if len(a) < 30 else "DESCRIPTIVE"),
            }
        net_stats = _stats(net_values)
        transport_net_stats = _stats([m["net_transport_ready_ms"] for m in matched if m.get("net_transport_ready_ms") is not None])
        consumed_net_stats = _stats([m["net_result_consumed_ms"] for m in matched if m.get("net_result_consumed_ms") is not None])
        prediction_latency = [p["prediction_latency_ms"] for n, p in self.predictions.items() if n in qualified_blocks]
        latency_stats = _stats(prediction_latency)
        out = {
            "schema": "feed_shadow_live.qualified_capture_analysis.v1",
            "status": "COMPLETE" if completed and self.clock_verified else "INELIGIBLE_CAPTURE",
            "capture_requirements": {
                "gzip_eof_validated": gzip_eof_validated,
                "channels_ready_mono_ns": self.ready_ns,
                "capture_end_mono_ns": self.end_ns,
                "capture_start_cli_mono_ns": self.capture_start_arg_ns,
                "retry_authorization_tag": self.capture_plan.get("retry_authorization_tag") if self.capture_plan else None,
                "retry_authorization_valid": retry_window_enabled,
                "planned_end_mono_ns": planned_end_ns,
                "raw_window_seconds": raw_window_ns / 1e9 if raw_window_ns is not None else None,
                "effective_window_seconds": effective_window_ns / 1e9 if effective_window_ns is not None else None,
                "mismatch_badspan_seconds": badspan_ns / 1e9,
                "mismatch_intervals": clipped_intervals,
                "minimum_seconds": minimum_ns / 1e9,
                "window_metadata_errors": sorted(set(self.capture_metadata_errors)),
                "mismatch_events_valid": self.mismatch_events_valid,
                "discarded_blocks": {str(number): rows for number, rows in sorted(self.discarded_blocks.items())},
                "mismatch_affected_prediction_blocks": sorted(mismatch_affected_blocks),
                "end_status": self.end_status,
                "clean_summary": self.summary_clean,
                "successful_collector_exit": self.successful_exit,
                "same_host_monotonic_clock_verified": self.clock_verified,
            },
            "source": {"sha256": source_sha256, "size_bytes": source_size_bytes},
            "prediction_pool_scope": {
                "complete": self.whitelist_complete,
                "v2v3_address_count": len(self.whitelist_v2v3) if self.whitelist_complete else None,
                "v4_pool_id_count": len(self.whitelist_v4) if self.whitelist_complete else None,
                "reason": None if self.whitelist_complete else "collector start.inputs lacks a complete, internally consistent pool whitelist; prediction precision and false-positive counts are UNKNOWN",
            },
            "qualified_prediction_blocks": len(qualified_blocks),
            "qualified_prediction_log_count": len(pred_rows) if self.whitelist_complete else None,
            "observed_prediction_topic_event_count": len(pred_rows),
            "qualified_block_conditional": {
                "qualified_block_count": len(qualified_blocks),
                "actual_log_denominator": len(actual_in_scope),
                "prediction_log_denominator": len(pred_rows) if self.whitelist_complete else None,
                "exact_payload_matches": len(matched),
                "conditional_exact_hitrate": len(matched) / len(actual_in_scope) if actual_in_scope and qualified_blocks else None,
                "prediction_precision": len(matched) / len(pred_rows) if pred_rows and qualified_blocks and self.whitelist_complete else None,
                "pool_type_metrics": per_pool,
                "status": "DEGENERATE" if not qualified_blocks else ("DEGENERATE" if len(actual_in_scope) < 30 else "DESCRIPTIVE"),
            },
            "capture_coverage": {
                "full_capture_actual_log_denominator": len(all_capture_actual),
                "ready_window_actual_log_denominator": len(capture_actual),
                "actual_log_denominator": len(capture_actual),
                "qualified_block_actual_logs": len(actual_in_scope),
                "unqualified_or_uncovered_actual_logs": len(capture_actual) - len(actual_in_scope),
                "actual_logs_by_block_result_class": dict(coverage_by_kind),
                "by_pool_type": {pool: dict(counts) for pool, counts in coverage_by_pool.items()},
                "conflicting_log_identity_denominator": sum(1 for r in capture_actual if r.get("conflicted")),
                "exact_payload_matches_in_qualified_blocks": len(matched),
                "matched_share_of_ready_window_actual_logs": len(matched) / len(capture_actual) if capture_actual else None,
                "matched_share_of_all_capture_actual_logs": len(matched) / len(all_capture_actual) if all_capture_actual else None,
                "status": "DEGENERATE" if not qualified_blocks else ("DEGENERATE" if not capture_actual else "DESCRIPTIVE"),
                "interpretation": "dual-denominator coverage: full-capture and ready-window shares",
            },
            "net_ms_actual_arrival_minus_prediction_done": net_stats if qualified_blocks else {"n": 0, "status": "UNKNOWN", "p50_ms": None, "p95_ms": None, "negative_n": None, "positive_ratio": None, "reason": "no complete eligible capture with library-qualified blocks"},
            "net_ms_actual_arrival_minus_prediction_transport_ready": transport_net_stats if qualified_blocks else {"n": 0, "status": "UNKNOWN", "p50_ms": None, "p95_ms": None, "negative_n": None, "positive_ratio": None, "reason": "no complete eligible capture with library-qualified blocks"},
            "net_ms_actual_arrival_minus_prediction_result_consumed": consumed_net_stats if qualified_blocks else {"n": 0, "status": "UNKNOWN", "p50_ms": None, "p95_ms": None, "negative_n": None, "positive_ratio": None, "reason": "no complete eligible capture with library-qualified blocks"},
            "slow_cluster_analysis": slow_cluster_analysis,
            "feed_received_to_prediction_done_ms": latency_stats if qualified_blocks else {"n": 0, "status": "UNKNOWN", "p50_ms": None, "reason": "no complete eligible capture with library-qualified blocks"},
            "rejected_prediction_records": dict(self.rejected_predictions),
            "conflicting_actual_log_identities": len(full_conflicts),
            "decode_errors": self.errors,
            "limitations": [
                "qualification provenance is a structured library-output contract, not a cryptographic signature",
                "only exact event identity plus complete topics/data counts as a hit; missing actual or predicted events remain in their respective full denominators",
                "candidate child block hash is ignored because a feed-time header hash is not independently canonical-bound; joins use block number and signed transaction hash",
                "NET uses same-capture monotonic times: actual 8548 log arrival minus library prediction_done_ns; negative values are retained",
                "prediction precision and false-positive counts require complete collector start.inputs V2/V3 address and V4 pool-id whitelist; actual event denominator is retained when that metadata is incomplete",
                "pool state payload equivalence is only the exact full log payload; no independent post-state RPC reconstruction is implied",
            ],
        }
        return out, matched + mismatches


def _event_index(rows: list[dict[str, Any]]) -> dict[tuple[Any, ...], dict[str, Any]]:
    groups: dict[tuple[Any, ...], list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        groups[(row["block_number"], row["tx_hash"], row["pool_key"], row["topics"][0])].append(row)
    index: dict[tuple[Any, ...], dict[str, Any]] = {}
    for base, group in groups.items():
        ordered = sorted(group, key=lambda x: x.get("log_index", x.get("ordinal", 0)))
        for ordinal, row in enumerate(ordered):
            index[base + (ordinal,)] = row
    return index


def _stats(values: list[float]) -> dict[str, Any]:
    if not values:
        return {
            "n": 0,
            "status": "UNKNOWN",
            "min_ms": None,
            "p50_ms": None,
            "p95_ms": None,
            "max_ms": None,
            "negative_n": 0,
            "zero_n": 0,
            "positive_n": 0,
            "positive_ratio": None,
            "reason": "n=0",
        }
    values = sorted(values)

    def pct(p: float) -> float:
        pos = (len(values) - 1) * p
        lo, hi = math.floor(pos), math.ceil(pos)
        return values[lo] + (values[hi] - values[lo]) * (pos - lo)

    n = len(values)
    pos_n = sum(v > 0 for v in values)
    neg_n = sum(v < 0 for v in values)
    zero_n = sum(v == 0 for v in values)
    return {
        "n": n,
        "status": "DEGENERATE" if n < 30 else "DESCRIPTIVE",
        "min_ms": values[0],
        "p50_ms": pct(0.5),
        "p95_ms": pct(0.95),
        "max_ms": values[-1],
        "negative_n": neg_n,
        "zero_n": zero_n,
        "positive_n": pos_n,
        "positive_ratio": pos_n / n if n > 0 else None,
    }


def _read_gzip(path: Path) -> Iterator[tuple[int, dict[str, Any]]]:
    total = 0
    try:
        with gzip.open(path, "rb") as stream:
            line_no = 0
            while raw := stream.readline(MAX_LINE_BYTES + 1):
                line_no += 1
                total += len(raw)
                if len(raw) > MAX_LINE_BYTES:
                    raise CaptureError(f"line {line_no} exceeds {MAX_LINE_BYTES} bytes")
                if total > MAX_DECOMPRESSED_BYTES:
                    raise CaptureError("decompressed capture exceeds 2 GiB safety limit")
                try:
                    row = json.loads(raw)
                except Exception as exc:
                    raise CaptureError(f"invalid JSON line {line_no}: {exc}") from exc
                if not isinstance(row, dict):
                    raise CaptureError(f"line {line_no} is not a JSON object")
                yield line_no, row
    except (EOFError, OSError) as exc:
        raise CaptureError(f"gzip did not validate to EOF: {type(exc).__name__}: {exc}") from exc


def analyze(path: Path, out_dir: Path, *, allow_legacy_t008: bool = False, capture_start_mono_ns: int | None = None) -> dict[str, Any]:
    if path.suffix != ".gz":
        raise CaptureError("only completed gzip captures are accepted")
    before_size = path.stat().st_size
    before_sha = _sha256(path)
    analyzer = QualifiedCaptureAnalyzer(allow_legacy_t008=allow_legacy_t008, capture_start_mono_ns=capture_start_mono_ns)
    for line_no, row in _read_gzip(path):
        analyzer.consume(line_no, row)
    after_sha = _sha256(path)
    if before_sha != after_sha or before_size != path.stat().st_size:
        raise CaptureError("capture changed during analysis")
    result, rows = analyzer.result(gzip_eof_validated=True, source_sha256=before_sha, source_size_bytes=before_size)
    result["source_path"] = str(path.resolve())
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "qualified-analysis.json").write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    with (out_dir / "qualified-event-joins.jsonl").open("w", encoding="utf-8") as stream:
        for row in rows:
            stream.write(json.dumps(row, sort_keys=True) + "\n")
    print(json.dumps(result, sort_keys=True))
    return result


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", required=True, type=Path)
    parser.add_argument("--out-dir", required=True, type=Path)
    parser.add_argument("--capture-start-mono-ns", type=int, help="Explicit CLOCK_MONOTONIC capture start; required with this round's T009 authorization metadata to use its 1500 s minimum")
    parser.add_argument("--allow-legacy-t008", action="store_true", help="Allow legacy T008 records lacking explicit mode field")
    args = parser.parse_args(argv)
    try:
        analyze(args.input, args.out_dir, allow_legacy_t008=args.allow_legacy_t008, capture_start_mono_ns=args.capture_start_mono_ns)
    except (CaptureError, OSError, ValueError) as exc:
        print(json.dumps({"status": "INPUT_REJECTED", "reason": str(exc)}), file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
