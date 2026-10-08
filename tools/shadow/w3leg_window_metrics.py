#!/usr/bin/env python3
"""Analyze W-3LEG G2 stream records without inferring missing evidence."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import sys
from collections import Counter
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

CANDIDATE_KEYS = {"candidate_id", "route_id", "qb_quote_status", "qb1_mutually_exclusive_status"}
HEAD_TYPES = {"CANONICAL_HEAD", "HEAD", "head"}
LOG_TYPES = {"FILTERED_LOG", "LOG", "log"}
METADATA_TYPES = {"INPUT_BINDING", "BINDING", "METADATA"}
READY_TYPES = {"READY", "STREAM_READY", "WINDOW_READY"}
HEARTBEAT_TYPES = {"HEARTBEAT", "STREAM_HEARTBEAT"}
END_TYPES = {"END", "CLOSEOUT", "CLOSEOUT_EOF", "STREAM_END"}
GAP_TYPES = {"DISCONNECT", "DISCONNECTED", "GAP", "REORG", "P4_GAP"}
G2_HELPER_ADDRESS = "0x0000000000000000000000000000000000004663"
G2_WETH_ADDRESS = "0x0bd7d308f8e1639fab988df18a8011f41eacad73"
G2_WETH_SLOT51_KEY = "0x49b8509a260f0928e384fcf182b881525dafbf8a09d547eaea145b050f5d29e7"


@dataclass
class Summary:
    status: str = "INPUTS_MISSING"
    analyzer_version: str = "w3leg-window-metrics/2.0"
    generated_utc: str = ""
    input_files: list[str] = field(default_factory=list)
    input_records: int = 0
    record_types: dict[str, int] = field(default_factory=dict)
    unknown_record_count: int = 0
    candidate_rows: int = 0
    unique_route_qb: int = 0
    duplicate_rows: int = 0
    duplicate_conflict_count: int = 0
    raw_pool_touch_count: int = 0
    qualified_count: int = 0
    in_window_candidate_count: int = 0
    outside_common_window_count: int = 0
    unknown_candidate_clock_count: int = 0
    unknown_candidate_window_count: int = 0
    unknown_candidate_timing_count: int = 0
    forward_qualified_count: int = 0
    late_or_unknown_timing_count: int = 0
    gross_positive_qb1_count: int = 0
    qb1_math_profitable_rate: float | None = None
    qb1_math_rate_denominator: int = 0
    contract_fill_rate: float | str = "UNKNOWN"
    contract_fill_reason: str = "No 3-hop execution evidence in the input stream."
    contract_execution_count: int = 0
    contract_fill_count: int = 0
    contract_fill_denominator: int = 0
    gross_profit_raw_by_token: dict[str, int] = field(default_factory=dict)
    gross_token_units_per_hour: dict[str, float] | None = None
    token_decimals_evidence: dict[str, dict[str, Any]] = field(default_factory=dict)
    usd_gross: float | None = None
    usd_status: str = "UNKNOWN"
    raw_diagnostic_span_seconds: float | None = None
    raw_pool_touches_per_diagnostic_hour: float | None = None
    common_window_verified: bool = False
    common_window_duration_seconds: float | None = None
    common_window_reason: str = "UNKNOWN"
    common_window_intervals_ns: list[list[int]] = field(default_factory=list)
    diagnostic_prefix_verified: bool = False
    diagnostic_prefix_duration_seconds: float | None = None
    common_clock_identity: dict[str, str] | None = None
    stream_windows: dict[str, dict[str, Any]] = field(default_factory=dict)
    reorg_count: int = 0
    disconnect_count: int = 0
    terminal_missing_count: int = 0
    terminal_missing_ratio: float | None = None
    candidate_per_hour: float | None = None
    qualified_per_hour: float | None = None
    gross_positive_per_hour: float | None = None
    degeneracy: dict[str, Any] = field(default_factory=dict)
    candidate_outcomes: list[dict[str, Any]] = field(default_factory=list)
    diagnostic_pump: dict[str, Any] = field(default_factory=dict)
    verdict_sentences: list[str] = field(default_factory=list)


def _record_type(rec: dict[str, Any]) -> str:
    return str(rec.get("type", rec.get("record_type", rec.get("event", "UNKNOWN"))))


def _stream_id(rec: dict[str, Any], source: str) -> str:
    return str(rec.get("stream_id") or rec.get("stream") or source)


def _mono_ns(rec: dict[str, Any]) -> int | None:
    """Return monotonic ns only; never mix wall clock, epoch seconds, or other clocks."""
    candidates = [rec.get("monotonic_ns"), rec.get("mono_ns"), rec.get("received_at_ns"), rec.get("timestamp_monotonic_ns")]
    timing = rec.get("timing_info")
    if isinstance(timing, dict):
        candidates.extend((timing.get("event_receipt_monotonic_ns"), timing.get("next_head_received_monotonic_ns")))
    for value in candidates:
        if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
            return value
    return None


def _clock_identity(rec: dict[str, Any]) -> dict[str, str] | None:
    """Identity required to compare monotonic timestamps across streams and hosts."""
    timing = rec.get("timing_info")
    source = rec.get("clock_identity")
    if not isinstance(source, dict) and isinstance(timing, dict):
        source = timing.get("clock_identity")
    if not isinstance(source, dict):
        return None
    normalized = {
        "source": source.get("source", source.get("clock_source")),
        "host_id": source.get("host_id", source.get("clock_host_id", source.get("node_id"))),
        "epoch_id": source.get("epoch_id", source.get("clock_epoch_id")),
    }
    if any(not isinstance(v, str) or not v.strip() for v in normalized.values()):
        return None
    return {key: value.strip() for key, value in normalized.items()}


def _g2_phase_block(rec: dict[str, Any]) -> int | None:
    value = rec.get("phase_block_number", rec.get("block_number"))
    try:
        return int(value, 16) if isinstance(value, str) else int(value)
    except (TypeError, ValueError):
        return None


def _g2_phase_hash(rec: dict[str, Any]) -> str:
    value = rec.get("phase_block_hash", rec.get("block_hash"))
    return str(value or "").lower()


def _candidate_key(rec: dict[str, Any]) -> tuple[str, str] | None:
    route = rec.get("route_id") or rec.get("route")
    block_hash = rec.get("canonical_block_hash") or rec.get("qb_block_hash")
    block = rec.get("block_number", rec.get("qb_block"))
    if isinstance(route, list):
        route = "->".join(str(x).lower() for x in route)
    if not route or (block_hash is None and block is None):
        return None
    qb = str(block_hash or block).lower()
    return str(route).lower(), qb


def _candidate_fingerprint(rec: dict[str, Any]) -> tuple[Any, ...]:
    return tuple(rec.get(k) for k in (
        "qb_is_eligible", "qb_quote_status", "qb1_mutually_exclusive_status",
        "qb1_quote_status", "qb1_gross_profit", "qb1_reorg_detected", "qb1_chain_broken",
    ))


def _status_terminal(rec: dict[str, Any]) -> str:
    value = rec.get("qb1_mutually_exclusive_status") or rec.get("terminal_status") or rec.get("qb1_quote_status")
    if value:
        return str(value).upper()
    if rec.get("qb1_reorg_detected"):
        return "REORG"
    if rec.get("qb1_chain_broken"):
        return "CHAIN_BROKEN"
    return "UNKNOWN_TERMINAL"


def _eligible(rec: dict[str, Any]) -> bool:
    if "qb_is_eligible" in rec:
        return rec.get("qb_is_eligible") is True
    eligibility = rec.get("eligibility")
    if isinstance(eligibility, dict):
        return eligibility.get("is_eligible") is True
    return False


def _timing_values(rec: dict[str, Any]) -> tuple[int | None, int | None, int | None]:
    timing = rec.get("timing_info")
    if not isinstance(timing, dict):
        return None, None, None
    quote_done = rec.get("quote_completed_timestamp_ns") or timing.get("quote_completed_timestamp_ns") or timing.get("qb_quote_completed_monotonic_ns")
    qb1_head = timing.get("next_head_received_monotonic_ns")
    event_receipt = timing.get("event_receipt_monotonic_ns")
    values = (event_receipt, quote_done, qb1_head)
    normalized = tuple(v if isinstance(v, int) and not isinstance(v, bool) and v >= 0 else None for v in values)
    return normalized  # type: ignore[return-value]


def _timing_status(rec: dict[str, Any]) -> str:
    """Forward qualification needs comparable monotonic timestamps from one producer clock."""
    event_receipt, quote_done, qb1_head = _timing_values(rec)
    # q_b quote is forward only if it completed before q_b+1 was received.
    if not isinstance(quote_done, int) or not isinstance(qb1_head, int):
        return "UNKNOWN_TIMING"
    if event_receipt is None or quote_done is None or qb1_head is None or not (event_receipt <= quote_done <= qb1_head):
        return "UNKNOWN_TIMING"
    return "FORWARD" if quote_done < qb1_head else "LATE_DROP"


def _window_membership(rec: dict[str, Any], intervals: list[tuple[int, int]], expected_identity: dict[str, str] | None) -> str:
    if not intervals or expected_identity is None:
        return "UNKNOWN_COMMON_WINDOW"
    if _clock_identity(rec) != expected_identity:
        return "UNKNOWN_CLOCK_IDENTITY"
    receipt, quote_done, _ = _timing_values(rec)
    if receipt is None or quote_done is None:
        return "UNKNOWN_TIMING"
    if any(start <= receipt < end and start <= quote_done < end for start, end in intervals):
        return "IN_COMMON_WINDOW"
    return "OUTSIDE_COMMON_WINDOW"


def _stream_window(records: list[dict[str, Any]], stream: str) -> dict[str, Any]:
    ready = [(_mono_ns(r), r) for r in records if _record_type(r) in READY_TYPES]
    ends = [(_mono_ns(r), r) for r in records if _record_type(r) in END_TYPES]
    beats = [(_mono_ns(r), r) for r in records if _record_type(r) in HEARTBEAT_TYPES]
    gaps = [(_mono_ns(r), r) for r in records if _record_type(r) in GAP_TYPES]
    controls = [r for r in records if _record_type(r) in READY_TYPES | HEARTBEAT_TYPES | END_TYPES | GAP_TYPES]
    identities = [_clock_identity(r) for r in controls]
    identity_missing = any(identity is None for identity in identities)
    identity_values = {tuple(sorted(identity.items())) for identity in identities if identity is not None}
    identity_mismatch = len(identity_values) > 1
    clock_identity = dict(next(iter(identity_values))) if len(identity_values) == 1 and not identity_missing else None
    ready_ns = sorted(t for t, _ in ready if t is not None)
    end_ns = sorted(t for t, _ in ends if t is not None)
    beat_ns = sorted(t for t, _ in beats if t is not None)
    segments = []
    for i, start in enumerate(ready_ns):
        next_ready = ready_ns[i + 1] if i + 1 < len(ready_ns) else None
        explicit = [t for t in end_ns if t >= start and (next_ready is None or t < next_ready)]
        heartbeat = [t for t in beat_ns if t >= start and (next_ready is None or t < next_ready)]
        end = min(explicit) if explicit else max(heartbeat, default=None)
        if end is not None and end >= start:
            segments.append((start, end, "END" if explicit else "LAST_HEARTBEAT"))
    reason = "VERIFIED_READY_TO_END_OR_HEARTBEAT" if segments else "MISSING_READY_OR_END_HEARTBEAT"
    gap_intervals = []
    unknown_gap_boundaries = []
    unknown_gap = False
    for t, rec in gaps:
        if t is not None:
            resume = rec.get("resume_monotonic_ns")
            if isinstance(resume, int) and resume >= t:
                gap_intervals.append((t, resume))
            elif isinstance(rec.get("gap_duration_ns"), int) and rec["gap_duration_ns"] >= 0:
                gap_intervals.append((t, t + rec["gap_duration_ns"]))
            else:
                unknown_gap = True
                unknown_gap_boundaries.append(t)
    if unknown_gap_boundaries:
        first_unknown_gap = min(unknown_gap_boundaries)
        segments = [(start, min(end, first_unknown_gap), kind) for start, end, kind in segments
                    if min(end, first_unknown_gap) > start]
    duration = sum(max(0, end - start) for start, end, _ in segments) / 1e9
    gap_ns = 0
    for start, end in gap_intervals:
        gap_ns += sum(max(0, min(end, seg_end) - max(start, seg_start)) for seg_start, seg_end, _ in segments)
    duration = max(0.0, duration - gap_ns / 1e9)
    heartbeat_points = sorted(t for t, _ in beats if t is not None)
    prefix_boundary = min(unknown_gap_boundaries) if unknown_gap_boundaries else None
    heartbeat_prefix = [t for t in heartbeat_points if prefix_boundary is None or t < prefix_boundary]
    prefix_gap_terminal = True
    if prefix_boundary is not None:
        prefix_gap_terminal = not any(
            (ts := _mono_ns(rec)) is not None and ts > prefix_boundary
            and _record_type(rec) not in END_TYPES | GAP_TYPES
            and _record_type(rec) in READY_TYPES | HEARTBEAT_TYPES | HEAD_TYPES | LOG_TYPES
            for rec in records
        )
    heartbeat_prefix_complete = True
    if prefix_boundary is not None and prefix_gap_terminal:
        heartbeat_prefix_complete = bool(heartbeat_prefix) and all(
            right - left <= 2_000_000_000
            for left, right in zip([min(ready_ns, default=0), *heartbeat_prefix],
                                   [*heartbeat_prefix, prefix_boundary])
        )
    elif prefix_boundary is not None:
        heartbeat_prefix_complete = False
    if identity_missing:
        reason = "MISSING_CLOCK_IDENTITY"
        duration = None
    elif identity_mismatch:
        reason = "CLOCK_IDENTITY_MISMATCH"
        duration = None
    elif unknown_gap:
        reason = "UNKNOWN_GAP_BOUNDARY"
        duration = None
    return {"ready_ns": min((x[0] for x in segments), default=None),
            "end_ns": max((x[1] for x in segments), default=None), "segments": segments,
            "duration_seconds": duration, "gap_seconds": gap_ns / 1e9, "reason": reason,
            "gap_events": len(gaps), "heartbeat_count": len(beats), "clock_identity": clock_identity,
            "unknown_gap_boundaries_ns": sorted(unknown_gap_boundaries),
            "unknown_gap_terminal": prefix_gap_terminal,
            "heartbeat_prefix_complete": heartbeat_prefix_complete,
            "prefix_heartbeat_max_interval_ns": max(
                (right - left for left, right in zip([min(ready_ns, default=0), *heartbeat_prefix],
                                                     [*heartbeat_prefix, prefix_boundary or max(heartbeat_prefix, default=0)])),
                default=None,
            )}


def _diagnostic_case_inside_window(
    rec: dict[str, Any], intervals: list[list[int]], expected_identity: dict[str, str] | None,
) -> bool:
    if expected_identity is None or _clock_identity(rec) != expected_identity:
        return False
    start, end = rec.get("started_mono_ns"), rec.get("completed_mono_ns")
    if (not isinstance(start, int) or isinstance(start, bool)
            or not isinstance(end, int) or isinstance(end, bool) or end < start):
        return False
    return any(lo <= start <= end < hi for lo, hi in intervals)


def _percentile(values: list[float], percentile: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    rank = (len(ordered) - 1) * percentile
    lower = math.floor(rank)
    upper = math.ceil(rank)
    if lower == upper:
        return ordered[lower]
    fraction = rank - lower
    return ordered[lower] + (ordered[upper] - ordered[lower]) * fraction


def _diagnostic_pump_summary(
    rows: list[tuple[str, dict[str, Any]]], *,
    common_window_verified: bool,
    common_window_duration_seconds: float | None,
    diagnostic_prefix_verified: bool,
    diagnostic_prefix_duration_seconds: float | None,
    common_window_intervals_ns: list[list[int]],
    common_clock_identity: dict[str, str] | None,
    trusted_helper_runtime_sha256s: set[str],
) -> dict[str, Any]:
    """Summarize same-WS G2 helper cases without treating them as contract fills."""
    case_events = [rec for _, rec in rows if _record_type(rec) == "G2_DIAGNOSTIC_CASE"]
    rpc_events = [rec for _, rec in rows if _record_type(rec) == "G2_DIAGNOSTIC_RPC"]
    closeouts = [rec for _, rec in rows if _record_type(rec) == "G2_DIAGNOSTIC_CLOSEOUT"]
    aborts = [rec for _, rec in rows if _record_type(rec) == "G2_DIAGNOSTIC_ABORT"]
    drops = [rec for _, rec in rows if _record_type(rec) == "G2_DIAGNOSTIC_DROP"]
    health_invalidations = [rec for _, rec in rows if _record_type(rec) == "G2_DIAGNOSTIC_HEALTH_INVALIDATE"]
    health_configs = [rec for _, rec in rows if _record_type(rec) == "HEALTH_GUARDRAIL_CONFIG"]
    health_transitions = [rec for _, rec in rows if _record_type(rec) == "HEALTH_GUARDRAIL_TRANSITION"]
    health_invalid_case_ids = {
        str(case_id)
        for rec in health_invalidations
        for case_id in (rec.get("invalidated_case_ids") or rec.get("affected_case_ids") or rec.get("case_ids") or [])
        if isinstance(case_id, str)
    }
    expected_health_policy = {
        "max_head_lag_s": 2.0,
        "continuous_mismatch_threshold_s": 30.0,
        "single_block_action": "DROP_BLOCK_AND_RECORD",
        "continuous_mismatch_action": "TERMINATE_SESSION",
        "socket_silence_checked": True,
    }
    health_config_by_segment: dict[str, list[dict[str, Any]]] = {}
    for config in health_configs:
        health_config_by_segment.setdefault(str(config.get("segment_id") or config.get("stream_id") or ""), []).append(config)
    health_policy_by_segment: dict[str, bool] = {}
    for sid, configs in health_config_by_segment.items():
        health_policy_by_segment[sid] = len(configs) == 1 and all(
            configs[0].get(key) == value for key, value in expected_health_policy.items()
        )
    health_transition_counts = Counter(str(rec.get("status") or "UNKNOWN") for rec in health_transitions)
    health_transition_boundary_case_ids: set[str] = set()
    health_transition_invalid_segments: set[str] = set()
    transitions_by_segment: dict[str, list[dict[str, Any]]] = {}
    for transition in health_transitions:
        sid = str(transition.get("segment_id") or transition.get("stream_id") or "")
        transitions_by_segment.setdefault(sid, []).append(transition)
        try:
            valid_transition = (
                transition.get("status") in {"HEALTHY", "UNHEALTHY"}
                and float(transition.get("max_head_lag_s")) == 2.0
                and float(transition.get("continuous_mismatch_threshold_s")) == 30.0
                and isinstance(transition.get("mono_ns"), int)
                and not isinstance(transition.get("mono_ns"), bool)
                and isinstance(transition.get("health_epoch"), int)
                and not isinstance(transition.get("health_epoch"), bool)
            )
        except (TypeError, ValueError):
            valid_transition = False
        if not valid_transition:
            health_transition_invalid_segments.add(sid)
            continue
        if transition.get("status") == "UNHEALTHY":
            boundary_ns = transition["mono_ns"]
            for case in case_events:
                case_sid = str(case.get("segment_id") or case.get("stream_id") or "")
                started, completed = case.get("started_mono_ns"), case.get("completed_mono_ns")
                case_id = case.get("case_id")
                if (case_sid == sid and isinstance(case_id, str)
                        and isinstance(started, int) and not isinstance(started, bool)
                        and isinstance(completed, int) and not isinstance(completed, bool)
                        and _clock_identity(case) is not None
                        and _clock_identity(transition) == _clock_identity(case)
                        and started <= boundary_ns <= completed):
                    health_transition_boundary_case_ids.add(case_id)
    for sid, transitions in transitions_by_segment.items():
        ordered = sorted(transitions, key=lambda rec: rec.get("mono_ns") if isinstance(rec.get("mono_ns"), int) else -1)
        epochs = [rec.get("health_epoch") for rec in ordered]
        times = [rec.get("mono_ns") for rec in ordered]
        if any(not isinstance(epoch, int) or isinstance(epoch, bool) for epoch in epochs) or any(
            not isinstance(mono, int) or isinstance(mono, bool) for mono in times
        ) or any(after <= before for before, after in zip(epochs, epochs[1:])) or any(
            after <= before for before, after in zip(times, times[1:])
        ):
            health_transition_invalid_segments.add(sid)
    health_invalid_case_ids.update(health_transition_boundary_case_ids)
    for sid in health_transition_invalid_segments:
        health_policy_by_segment[sid] = False
    phase_status: dict[str, Counter[str]] = {"qb": Counter(), "qb_plus_1": Counter()}
    for rec in case_events:
        phase = rec.get("phase")
        if phase in phase_status:
            phase_status[phase][str(rec.get("status") or "UNKNOWN_STATUS")] += 1
    aborted_rows = []
    aborted_expected_phase_count = 0
    for abort in aborts:
        active = abort.get("active_window") or {}
        expected_ids = active.get("expected_case_ids")
        if isinstance(expected_ids, list):
            aborted_expected_phase_count += 2 * len(expected_ids)
        for missing in abort.get("missing_cases", []):
            phase = missing.get("phase")
            status = str(missing.get("status") or "NULL_ABORTED")
            if phase in phase_status:
                phase_status[phase][status] += 1
            aborted_rows.append({**missing, "segment_id": abort.get("segment_id"),
                                 "block_number": (abort.get("active_window") or {}).get("block_number"),
                                 "block_hash": (abort.get("active_window") or {}).get("block_hash"),
                                 "clock_identity": abort.get("clock_identity")})

    log_rows = [rec for _, rec in rows if _record_type(rec) in LOG_TYPES]
    head_rows = [rec for _, rec in rows if _record_type(rec) in HEAD_TYPES]
    canonical_heads: set[tuple[int, str]] = set()
    canonical_heads_clocked: set[tuple[int, str, tuple[tuple[str, str], ...]]] = set()
    for head in head_rows:
        number = head.get("number", head.get("block_number"))
        block_hash = head.get("hash", head.get("block_hash"))
        try:
            n = int(number, 16) if isinstance(number, str) else int(number)
        except (TypeError, ValueError):
            continue
        if isinstance(block_hash, str):
            canonical_heads.add((n, block_hash.lower()))
            identity = _clock_identity(head)
            if identity is not None:
                canonical_heads_clocked.add((n, block_hash.lower(), tuple(sorted(identity.items()))))
    touch_receipts: set[tuple[int, str, int]] = set()
    touch_receipts_clocked: set[tuple[int, str, int, tuple[tuple[str, str], ...]]] = set()
    for log in log_rows:
        number = log.get("block_number")
        try:
            n = int(number, 16) if isinstance(number, str) else int(number)
        except (TypeError, ValueError):
            continue
        block_hash, mono = log.get("block_hash", log.get("blockHash")), _mono_ns(log)
        if isinstance(block_hash, str) and mono is not None and log.get("removed") is not True:
            touch_receipts.add((n, block_hash.lower(), mono))
            identity = _clock_identity(log)
            if identity is not None:
                touch_receipts_clocked.add((n, block_hash.lower(), mono, tuple(sorted(identity.items()))))

    expected_case_count = 0
    closeout_status = Counter()
    closeout_drop_counts: Counter[str] = Counter()
    health_invalid_closeout_count = 0
    late_case_count = 0
    touch_keys: set[tuple[str, int, str]] = set()
    route_case_keys: set[tuple[str, int, str, str, str]] = set()
    linked_closeouts = 0
    valid_closeouts = 0
    closeout_details = []
    qb1_grosses: list[int] = []
    qb1_gross_positive = 0
    qb1_success = 0
    qb_forward_success = 0
    gross_by_direction_amount: dict[str, list[int]] = {}
    best_positive_gross_by_touch: dict[tuple[str, int, str], int] = {}
    case_rpc_rtt_ms: list[float] = []
    qb_done_to_terminal_ms: list[float] = []
    phase_case_wall_ms: dict[str, list[float]] = {"qb": [], "qb_plus_1": []}
    trigger_to_qb_case_completion_ms: list[float] = []
    trigger_to_qb_batch_completion_ms: list[float] = []
    terminal_remaining_after_qb_batch_ms: list[float] = []
    trigger_source_counts: Counter[str] = Counter()
    trigger_timestamp_mismatch_count = 0
    gross_sample_keys: set[tuple[str, int, str, str, str]] = set()
    qb_timing_keys: set[tuple[str, int, str, str, str]] = set()
    event_by_key: dict[tuple[str, int, str, str, str, str], list[dict[str, Any]]] = {}
    rpc_by_case: dict[tuple[str, str, str], list[dict[str, Any]]] = {}
    rpc_timing_seen: set[tuple[str, int, str, str, str, str]] = set()
    for rec in rpc_events:
        if isinstance(rec.get("case_id"), str):
            key = (str(rec.get("segment_id") or ""), rec["case_id"], str(rec.get("phase") or ""))
            rpc_by_case.setdefault(key, []).append(rec)
    rpc_numeric_audit: dict[tuple[str, int, str, str, str, str], dict[str, Any]] = {}
    code_rpc_audit: list[dict[str, Any]] = []
    code_integrity_by_case: dict[tuple[str, str, str], list[dict[str, Any]]] = {}
    for rpc in rpc_events:
        if rpc.get("method") != "eth_getCode":
            continue
        segment_id = str(rpc.get("segment_id") or "")
        case_id = str(rpc.get("case_id") or "")
        phase = str(rpc.get("phase") or "")
        raw = rpc.get("response_raw")
        record: dict[str, Any] = {
            "segment_id": segment_id, "case_id": case_id, "phase": phase,
            "phase_block_number": _g2_phase_block(rpc),
            "phase_block_hash": _g2_phase_hash(rpc),
            "pool_address": None, "raw_code_sha256": None, "raw_code_bytes": None,
            "producer_response_sha256_matches": False,
            "producer_response_bytes_matches": False,
            "params_block_matches_phase": False,
            "valid": False,
        }
        try:
            if not isinstance(raw, str) or not raw.startswith("0x") or len(raw) % 2:
                raise ValueError("eth_getCode response_raw is not an even-length hex string")
            code_bytes = bytes.fromhex(raw[2:])
            params = rpc.get("params")
            pool_address = params[0] if isinstance(params, list) and params else None
            record["pool_address"] = pool_address.lower() if isinstance(pool_address, str) else None
            record["raw_code_sha256"] = hashlib.sha256(code_bytes).hexdigest()
            record["raw_code_bytes"] = len(code_bytes)
            serialized = json.dumps(raw, sort_keys=True, separators=(",", ":")).encode("utf-8")
            record["producer_response_sha256_matches"] = (
                rpc.get("response_sha256") == hashlib.sha256(serialized).hexdigest()
            )
            record["producer_response_bytes_matches"] = rpc.get("response_bytes") == len(serialized)
            if isinstance(params, list) and len(params) >= 2:
                param_block = params[1]
                param_number = int(param_block, 16) if isinstance(param_block, str) and param_block.startswith("0x") else int(param_block)
                record["params_block_matches_phase"] = param_number == record["phase_block_number"]
            record["stable_case_id_present"] = bool(case_id)
            record["valid"] = (
                bool(case_id) and record["phase"] in {"qb", "qb_plus_1"}
                and isinstance(record["phase_block_number"], int)
                and bool(record["phase_block_hash"])
                and isinstance(record["pool_address"], str)
                and re.fullmatch(r"0x[0-9a-f]{40}", record["pool_address"]) is not None
                and len(code_bytes) > 0
                and record["params_block_matches_phase"]
                and record["producer_response_sha256_matches"]
                and record["producer_response_bytes_matches"]
            )
        except (TypeError, ValueError, OverflowError):
            record["decode_error"] = "invalid_raw_code_or_block_reference"
        code_rpc_audit.append(record)
        code_integrity_by_case.setdefault((segment_id, case_id, phase), []).append(record)
    for rec in case_events:
        block = _g2_phase_block(rec)
        try:
            amount = str(rec["amount_in_weth"])
        except (KeyError, TypeError, ValueError):
            amount = ""
        if block is None or not amount:
            continue
        block_hash = _g2_phase_hash(rec)
        key = (str(rec.get("segment_id") or ""), block, block_hash,
               str(rec.get("route_id") or ""), amount, str(rec.get("phase") or ""))
        event_by_key.setdefault(key, []).append(rec)
        phase = str(rec.get("phase") or "")
        # The runtime tags phase RPCs with the actual phase block: qb uses q_b;
        # qb+1 uses the exact terminal block. Closeout nested case IDs remain q_b IDs.
        case_id = str(rec.get("case_id") or f"{rec.get('segment_id', '')}:{block}:{rec.get('route_id', '')}:{amount}")
        case_ids = {case_id, f"{rec.get('segment_id', '')}:{block}:{rec.get('route_id', '')}:{amount}"}
        if phase == "qb_plus_1":
            case_ids.add(f"{rec.get('segment_id', '')}:{block - 1}:{rec.get('route_id', '')}:{amount}")
        rpc_candidates = [
            rpc for candidate_id in case_ids
            for rpc in rpc_by_case.get((str(rec.get("segment_id") or ""), candidate_id, phase), [])
        ]
        rpc_seen = set()
        rpc_matches = []
        for rpc in rpc_candidates:
            rpc_key = rpc.get("request_id") or (rpc.get("method"), rpc.get("request_mono_ns"), rpc.get("error_mono_ns"))
            if rpc_key not in rpc_seen:
                rpc_seen.add(rpc_key)
                rpc_matches.append(rpc)
        eth_call_matches = [rpc for rpc in rpc_matches if rpc.get("method") == "eth_call"]
        if (key not in rpc_timing_seen and len(rpc_matches) == 6
                and _diagnostic_case_inside_window(rec, common_window_intervals_ns, common_clock_identity)):
            rtts_ns = []
            for rpc_item in rpc_matches:
                request_ns = rpc_item.get("request_mono_ns")
                response_ns = rpc_item.get("response_mono_ns", rpc_item.get("error_mono_ns"))
                if (_clock_identity(rpc_item) != _clock_identity(rec)
                        or not isinstance(request_ns, int) or isinstance(request_ns, bool)
                        or not isinstance(response_ns, int) or isinstance(response_ns, bool)
                        or response_ns < request_ns
                        or request_ns < rec.get("started_mono_ns", 0)
                        or response_ns > rec.get("completed_mono_ns", 0)):
                    rtts_ns = []
                    break
                rtts_ns.append(response_ns - request_ns)
            if len(rtts_ns) == 6:
                case_rpc_rtt_ms.append(sum(rtts_ns) / 1_000_000)
                rpc_timing_seen.add(key)
        audit = {"case_id": case_id, "phase": phase, "raw_eth_call_records": len(eth_call_matches),
                 "raw_gross_delta_wei": None, "producer_gross_delta_wei": rec.get("gross_delta_wei"),
                 "numeric_match": False, "calldata_amount_match": False, "calldata_route_match": False,
                 "calldata_block_match": False,
                 "selector_match": False, "gross_matches_balance_delta": False, "rpc_clock_matches": False,
                 "rpc_timing_inside_case": False, "helper_runtime_sha256": None,
                 "phase_block_reference_matches": False, "stable_case_id_rpc_match": False,
                 "raw_code_rpc_count": 0, "raw_code_rpc_complete": False,
                 "helper_runtime_trusted": False, "synthetic_input_amount_match": False,
                 "initial_weth_matches_synthetic_amount": False,
                 "response_valid": False}
        phase_rpc_rows = [rpc for rpc in rpc_matches if rpc.get("case_id") == case_id and rpc.get("phase") == phase]
        audit["stable_case_id_rpc_match"] = len(rpc_matches) == 6 and len(phase_rpc_rows) == 6
        phase_refs_match = audit["stable_case_id_rpc_match"] and all(
            _g2_phase_block(rpc) == block and _g2_phase_hash(rpc) == block_hash
            for rpc in phase_rpc_rows
        )
        audit["phase_block_reference_matches"] = phase_refs_match
        case_code_rows = code_integrity_by_case.get((str(rec.get("segment_id") or ""), case_id, phase), [])
        audit["raw_code_rpc_count"] = len(case_code_rows)
        audit["raw_code_rpc_complete"] = len(case_code_rows) == 3 and all(
            item.get("valid") and item.get("phase_block_number") == block
            and item.get("phase_block_hash") == block_hash for item in case_code_rows
        ) and len({item.get("pool_address") for item in case_code_rows}) == 3
        if len(eth_call_matches) == 1:
            rpc = eth_call_matches[0]
            params = rpc.get("params")
            response = rpc.get("response_raw")
            try:
                call_obj = params[0]
                calldata = call_obj["data"]
                if not isinstance(calldata, str) or not calldata.startswith("0x") or len(calldata) != 10 + 64 * 2:
                    raise ValueError("invalid eth_call calldata")
                amount_arg = int(calldata[10:74], 16)
                reverse_arg = int(calldata[74:138], 16)
                audit["calldata_amount_match"] = amount_arg == int(rec["amount_in_weth"])
                block_arg = params[1]
                block_arg_number = int(block_arg, 16) if isinstance(block_arg, str) else int(block_arg)
                audit["calldata_block_match"] = block_arg_number == block
                expected_reverse = {"forward": 0, "reverse": 1}.get(str(rec.get("route_id")))
                audit["calldata_route_match"] = expected_reverse is not None and reverse_arg == expected_reverse
                audit["selector_match"] = calldata[:10].lower() == "0x0a3395f5"
                overrides = params[2]
                if not isinstance(overrides, dict):
                    raise ValueError("state override missing")
                helper_override = overrides.get(G2_HELPER_ADDRESS) or overrides.get(G2_HELPER_ADDRESS.lower())
                weth_override = overrides.get(G2_WETH_ADDRESS) or overrides.get(G2_WETH_ADDRESS.lower())
                if set(str(k).lower() for k in overrides) != {G2_HELPER_ADDRESS.lower(), G2_WETH_ADDRESS.lower()}:
                    raise ValueError("state override addresses differ from diagnostic helper and WETH")
                helper_code = helper_override.get("code") if isinstance(helper_override, dict) else None
                if not isinstance(helper_code, str) or not helper_code.startswith("0x"):
                    raise ValueError("helper runtime code override missing")
                helper_runtime_hash = hashlib.sha256(bytes.fromhex(helper_code[2:])).hexdigest()
                audit["helper_runtime_sha256"] = helper_runtime_hash
                audit["helper_runtime_trusted"] = helper_runtime_hash in trusted_helper_runtime_sha256s
                weth_state = (weth_override or {}).get("stateDiff")
                amount_override = weth_state.get(G2_WETH_SLOT51_KEY) if isinstance(weth_state, dict) else None
                audit["synthetic_input_amount_match"] = (
                    amount_override == "0x" + format(int(rec["amount_in_weth"]), "064x")
                    and call_obj.get("to", "").lower() == G2_HELPER_ADDRESS.lower()
                )
                if not isinstance(response, str) or not response.startswith("0x"):
                    raise ValueError("missing raw eth_call result")
                payload = bytes.fromhex(response[2:])
                if len(payload) != 15 * 32:
                    raise ValueError(f"expected 15 ABI words, got {len(payload) // 32} words")
                words = [int.from_bytes(payload[i:i + 32], "big") for i in range(0, len(payload), 32)]
                gross = words[-1] - (1 << 256) if words[-1] >= (1 << 255) else words[-1]
                audit["gross_matches_balance_delta"] = gross == words[13] - words[12]
                audit["initial_weth_matches_synthetic_amount"] = words[12] == int(rec["amount_in_weth"])
                audit["rpc_clock_matches"] = _clock_identity(rpc) == _clock_identity(rec) and _clock_identity(rec) is not None
                request_ns, response_ns = rpc.get("request_mono_ns"), rpc.get("response_mono_ns")
                audit["rpc_timing_inside_case"] = (
                    isinstance(request_ns, int) and not isinstance(request_ns, bool)
                    and isinstance(response_ns, int) and not isinstance(response_ns, bool)
                    and rec.get("started_mono_ns") <= request_ns <= response_ns <= rec.get("completed_mono_ns")
                )
                audit["response_valid"] = (
                    audit["selector_match"] and audit["calldata_amount_match"]
                    and audit["calldata_route_match"] and audit["calldata_block_match"]
                    and audit["gross_matches_balance_delta"]
                    and audit["rpc_clock_matches"] and audit["rpc_timing_inside_case"]
                    and audit["phase_block_reference_matches"] and audit["stable_case_id_rpc_match"]
                    and audit["raw_code_rpc_complete"]
                    and audit["helper_runtime_trusted"] and audit["synthetic_input_amount_match"]
                    and audit["initial_weth_matches_synthetic_amount"]
                )
                audit["raw_gross_delta_wei"] = gross
                try:
                    audit["numeric_match"] = (
                        audit["response_valid"] and int(rec["gross_delta_wei"]) == gross
                    )
                except (TypeError, ValueError):
                    audit["numeric_match"] = False
                audit["response_word_count"] = len(words)
                audit["output_final_weth_wei"] = words[13]
                audit["output_initial_weth_wei"] = words[12]
            except (IndexError, KeyError, TypeError, ValueError) as exc:
                audit["decode_error"] = str(exc)
        elif eth_call_matches:
            audit["decode_error"] = "duplicate raw eth_call records for one case phase"
        else:
            audit["decode_error"] = "raw eth_call record missing"
        rpc_numeric_audit[key] = audit

    for key, records in event_by_key.items():
        if len(records) != 1 or key[-1] not in phase_case_wall_ms:
            continue
        rec = records[0]
        started, completed = rec.get("started_mono_ns"), rec.get("completed_mono_ns")
        if (_clock_identity(rec) == common_clock_identity and common_clock_identity is not None
                and isinstance(started, int) and not isinstance(started, bool)
                and isinstance(completed, int) and not isinstance(completed, bool)
                and completed >= started and _g2_phase_block(rec) == key[1]
                and _g2_phase_hash(rec) == key[2]):
            phase_case_wall_ms[key[-1]].append((completed - started) / 1_000_000)

    for closeout in closeouts:
        segment_id = str(closeout.get("segment_id") or "")
        try:
            block = int(closeout["block_number"])
            block_hash = str(closeout["block_hash"]).lower()
        except (KeyError, TypeError, ValueError):
            block, block_hash = -1, ""
        touch_key = (segment_id, block, block_hash)
        touch_keys.add(touch_key)
        late_value = closeout.get("late_count", 0)
        if isinstance(late_value, int) and not isinstance(late_value, bool) and late_value >= 0:
            late_case_count += late_value
        if isinstance(closeout.get("drop_counts"), dict):
            for reason, count in closeout["drop_counts"].items():
                if isinstance(count, int) and not isinstance(count, bool) and count >= 0:
                    closeout_drop_counts[str(reason)] += count
        expected = closeout.get("cases_expected")
        expected = expected if isinstance(expected, int) and not isinstance(expected, bool) else None
        if expected is not None and expected >= 0:
            expected_case_count += expected
        closeout_status[str(closeout.get("status") or closeout.get("reason") or "CLOSEOUT")] += 1
        terminal = closeout.get("next_head_terminal")
        terminal_observed = closeout.get("terminal_observed") is True and isinstance(terminal, dict)
        terminal_linked = False
        if terminal_observed:
            try:
                terminal_linked = (
                    int(terminal["number"]) == block + 1
                    and str(terminal["parent_hash"]).lower() == block_hash
                    and isinstance(terminal.get("hash"), str)
                    and terminal.get("mono_ns") is not None
                )
            except (KeyError, TypeError, ValueError):
                terminal_linked = False
        if terminal_linked:
            linked_closeouts += 1
        touch_mono = closeout.get("touch_mono_ns")
        common_clock_tuple = tuple(sorted(common_clock_identity.items())) if common_clock_identity is not None else None
        touch_observed = (
            isinstance(touch_mono, int) and not isinstance(touch_mono, bool)
            and (block, block_hash, touch_mono) in touch_receipts
            and (block, block_hash) in canonical_heads
            and common_clock_tuple is not None
            and (block, block_hash, touch_mono, common_clock_tuple) in touch_receipts_clocked
            and (block, block_hash, common_clock_tuple) in canonical_heads_clocked
        )
        close_clock_ok = _clock_identity(closeout) == common_clock_identity and common_clock_identity is not None
        close_touch_in_window = (
            touch_observed and close_clock_ok
            and any(lo <= touch_mono < hi for lo, hi in common_window_intervals_ns)
        )
        canonical_cases = closeout.get("cases") if isinstance(closeout.get("cases"), list) else []
        case_phase_map: dict[tuple[str, str], dict[str, Any]] = {}
        event_reconciled = True
        closeout_health_valid = (
            closeout.get("health_valid") is True
            and health_policy_by_segment.get(segment_id, False)
        )
        for nested in canonical_cases:
            if not isinstance(nested, dict):
                event_reconciled = False
                continue
            case_id = str(nested.get("case_id") or "")
            if nested.get("health_valid") is False or case_id in health_invalid_case_ids:
                closeout_health_valid = False
            phase = str(nested.get("phase") or "")
            # Candidate IDs are emitted as segment:block:route:amount; parse from the right.
            parts = case_id.rsplit(":", 3)
            route = parts[-2] if len(parts) >= 4 else ""
            try:
                amount = str(int(parts[-1])) if len(parts) >= 4 else ""
            except ValueError:
                amount = parts[-1] if len(parts) >= 4 else ""
            event_block, event_hash = block, block_hash
            if phase == "qb_plus_1" and isinstance(terminal, dict):
                try:
                    event_block = int(terminal["number"])
                    event_hash = str(terminal["hash"]).lower()
                except (KeyError, TypeError, ValueError):
                    event_block, event_hash = -1, ""
            event_key = (segment_id, event_block, event_hash, route, amount, phase)
            matches = event_by_key.get(event_key, [])
            if len(matches) != 1:
                event_reconciled = False
            elif (matches[0].get("case_id") != case_id
                  or matches[0].get("phase") != phase
                  or _g2_phase_block(matches[0]) != event_block
                  or _g2_phase_hash(matches[0]) != event_hash):
                event_reconciled = False
            elif matches[0].get("health_valid") is False:
                closeout_health_valid = False
            elif (matches[0].get("health_valid") is not True
                  or matches[0].get("health_epoch_start") != matches[0].get("health_epoch_end")):
                closeout_health_valid = False
            elif (matches[0].get("status") != nested.get("status")
                  or str(matches[0].get("gross_delta_wei")) != str(nested.get("gross_delta_wei"))
                  or matches[0].get("completed_mono_ns") != nested.get("completed_mono_ns")):
                event_reconciled = False
            elif (nested.get("status") == "UNSIGNED_ETH_CALL_OK"
                  and not rpc_numeric_audit.get(event_key, {}).get("numeric_match")):
                event_reconciled = False
            case_phase_map[(route, amount, phase)] = nested
            if route and amount and phase in {"qb", "qb_plus_1"}:
                route_case_keys.add((segment_id, block, block_hash, route, amount))

        expected_canonical = expected if expected is not None else 8
        case_set_complete = (
            closeout.get("cases_observed") == expected_canonical
            and len(canonical_cases) == expected_canonical
            and expected_canonical == 8
            and event_reconciled
            and closeout_health_valid
        )
        if not closeout_health_valid:
            health_invalid_closeout_count += 1
        linked_phase_cases = 0
        closeout_qb_success = 0
        closeout_qb1_success = 0
        closeout_gross_values: list[int] = []
        closeout_gross_by_key: list[tuple[str, str, int]] = []
        closeout_qb_terminal_offsets: list[tuple[str, str, float]] = []
        phase_timing_valid = True
        terminal_mono = terminal.get("mono_ns") if isinstance(terminal, dict) else None
        for (route, amount, phase), nested in case_phase_map.items():
            if phase == "qb":
                qb_time = nested.get("completed_mono_ns")
                event_key = (segment_id, block, block_hash, route, amount, phase)
                numeric_ok = rpc_numeric_audit.get(event_key, {}).get("numeric_match") is True
                qb_events = event_by_key.get(event_key, [])
                qb_in_window = (
                    len(qb_events) == 1
                    and _diagnostic_case_inside_window(qb_events[0], common_window_intervals_ns, common_clock_identity)
                )
                if (nested.get("status") == "UNSIGNED_ETH_CALL_OK" and closeout_health_valid
                        and (not qb_events or qb_events[0].get("health_valid") is not False)
                        and nested.get("late") is not True
                        and terminal_linked and isinstance(qb_time, int)
                        and isinstance(terminal_mono, int) and qb_time < terminal_mono
                        and numeric_ok and qb_in_window):
                    closeout_qb_success += 1
                    qb_forward_success += 1
                if (nested.get("status") == "UNSIGNED_ETH_CALL_OK" and numeric_ok
                        and closeout_health_valid and (not qb_events or qb_events[0].get("health_valid") is not False)
                        and terminal_linked and isinstance(qb_time, int)
                        and isinstance(terminal_mono, int) and qb_in_window):
                    closeout_qb_terminal_offsets.append(
                        (route, amount, (terminal_mono - qb_time) / 1_000_000)
                    )
            elif phase == "qb_plus_1":
                try:
                    terminal_block = int(terminal["number"])
                    terminal_hash = str(terminal["hash"]).lower()
                except (KeyError, TypeError, ValueError):
                    terminal_block, terminal_hash = -1, ""
                event_key = (segment_id, terminal_block, terminal_hash, route, amount, phase)
                matches = event_by_key.get(event_key, [])
                if (terminal_linked and len(matches) == 1
                        and _g2_phase_block(matches[0]) == terminal_block
                        and _g2_phase_hash(matches[0]) == terminal_hash
                        and isinstance(terminal_mono, int)
                        and isinstance(matches[0].get("started_mono_ns"), int)
                        and matches[0]["started_mono_ns"] >= terminal_mono):
                    linked_phase_cases += 1
                    case_event = matches[0]
                    case_in_window = _diagnostic_case_inside_window(
                        case_event, common_window_intervals_ns, common_clock_identity
                    )
                    numeric_ok = rpc_numeric_audit.get(event_key, {}).get("numeric_match") is True
                    if not case_in_window:
                        phase_timing_valid = False
                    if (closeout_health_valid and case_event.get("health_valid") is not False
                            and case_event.get("status") == "UNSIGNED_ETH_CALL_OK"
                            and case_in_window and numeric_ok):
                        closeout_qb1_success += 1
                        measured_delta = rpc_numeric_audit[event_key].get("raw_gross_delta_wei")
                        qb1_success += 1
                        if measured_delta > 0:
                            qb1_gross_positive += 1
                        closeout_gross_values.append(measured_delta)
                        closeout_gross_by_key.append((route, amount, measured_delta))
            if phase == "qb":
                event_key = (segment_id, block, block_hash, route, amount, phase)
                matches = event_by_key.get(event_key, [])
                if len(matches) == 1 and not _diagnostic_case_inside_window(matches[0], common_window_intervals_ns, common_clock_identity):
                    phase_timing_valid = False
        qb_triggered_cases: list[tuple[str, int, int]] = []
        for (route, amount, phase), nested in case_phase_map.items():
            if phase != "qb":
                continue
            if not (touch_observed and close_touch_in_window and terminal_linked):
                continue
            event_key = (segment_id, block, block_hash, route, amount, phase)
            matches = event_by_key.get(event_key, [])
            if len(matches) != 1:
                continue
            case_event = matches[0]
            case_id = str(case_event.get("case_id") or "")
            if case_id != str(nested.get("case_id") or ""):
                continue
            completed = case_event.get("completed_mono_ns")
            started = case_event.get("started_mono_ns")
            log_receive = case_event.get("log_receive_mono_ns")
            touch_value = closeout.get("touch_mono_ns")
            if isinstance(log_receive, int) and not isinstance(log_receive, bool):
                if isinstance(touch_value, int) and not isinstance(touch_value, bool) and log_receive != touch_value:
                    trigger_timestamp_mismatch_count += 1
                    continue
                trigger_ns = log_receive
                trigger_source = "case_log_receive_mono_ns"
            elif isinstance(touch_value, int) and not isinstance(touch_value, bool):
                trigger_ns = touch_value
                trigger_source = "closeout_touch_mono_ns"
            else:
                continue
            if (_clock_identity(case_event) != common_clock_identity or common_clock_identity is None
                    or _clock_identity(closeout) != common_clock_identity
                    or not isinstance(case_id, str) or not case_id
                    or not isinstance(started, int) or isinstance(started, bool)
                    or not isinstance(completed, int) or isinstance(completed, bool)
                    or trigger_ns > started or completed < started):
                continue
            trigger_to_qb_case_completion_ms.append((completed - trigger_ns) / 1_000_000)
            trigger_source_counts[trigger_source] += 1
            qb_triggered_cases.append((case_id, trigger_ns, completed))
        unique_qb_triggered = {case_id: (trigger_ns, completed) for case_id, trigger_ns, completed in qb_triggered_cases}
        if (touch_observed and close_touch_in_window and terminal_linked
                and isinstance(terminal_mono, int) and len(qb_triggered_cases) == 4
                and len(unique_qb_triggered) == 4):
            trigger_values = {trigger_ns for trigger_ns, _ in unique_qb_triggered.values()}
            if len(trigger_values) == 1:
                group_trigger = next(iter(trigger_values))
                last_qb_completion = max(completed for _, completed in unique_qb_triggered.values())
                if group_trigger <= last_qb_completion:
                    trigger_to_qb_batch_completion_ms.append((last_qb_completion - group_trigger) / 1_000_000)
                    terminal_remaining_after_qb_batch_ms.append((terminal_mono - last_qb_completion) / 1_000_000)
        late_count = int(closeout.get("late_count", 0) or 0)
        if late_count > 0:
            phase_timing_valid = False
        if (case_set_complete and terminal_linked and close_touch_in_window
                and linked_phase_cases == 4 and closeout_qb_success == 4
                and closeout_qb1_success == 4 and phase_timing_valid
                and len(closeout_gross_values) == 4
                and closeout.get("formal_candidate_qualified") is False):
            valid_closeouts += 1
        else:
            closeout_gross_values = []
        if terminal_linked and close_touch_in_window and event_reconciled:
            touch_identity = (segment_id, block, block_hash)
            unique_touch_grosses = {}
            for route, amount, gross in closeout_gross_by_key:
                sample_key = (segment_id, block, block_hash, route, amount)
                if sample_key in gross_sample_keys:
                    continue
                gross_sample_keys.add(sample_key)
                unique_touch_grosses[(route, amount)] = gross
                qb1_grosses.append(gross)
                key = f"{route}:{amount}"
                gross_by_direction_amount.setdefault(key, []).append(gross)
            if len(unique_touch_grosses) == 4:
                best_positive_gross_by_touch[touch_identity] = max(0, *unique_touch_grosses.values())
            for route, amount, remaining_ms in closeout_qb_terminal_offsets:
                timing_key = (segment_id, block, block_hash, route, amount)
                if timing_key not in qb_timing_keys:
                    qb_timing_keys.add(timing_key)
                    qb_done_to_terminal_ms.append(remaining_ms)
        closeout_details.append({
            "segment_id": segment_id, "block_number": block, "block_hash": block_hash,
            "cases_expected": expected, "cases_observed": closeout.get("cases_observed"),
            "terminal_observed": terminal_observed, "terminal_parent_link_valid": terminal_linked,
            "touch_receipt_and_canonical_head_valid": touch_observed,
            "closeout_cases_reconciled_to_event_rows": event_reconciled,
            "complete_four_by_two_case_set": case_set_complete,
            "late_count": late_count, "qb_forward_success_count": closeout_qb_success,
            "qb_plus_1_linked_phase_count": linked_phase_cases,
            "qb_plus_1_helper_success_count": closeout_qb1_success,
            "valid_closed_diagnostic_case_set": len(closeout_gross_values) == 4,
            "phase_cases": [
                {key: nested.get(key) for key in (
                    "case_id", "phase", "status", "gross_delta_wei", "completed_mono_ns",
                    "rpc_count", "late", "terminal_observed", "error", "formal_candidate_qualified",
                )}
                for nested in canonical_cases if isinstance(nested, dict)
            ],
        })

    for abort in aborts:
        active = abort.get("active_window") or {}
        try:
            abort_segment = str(abort.get("segment_id") or "")
            abort_block = int(active["block_number"])
            abort_hash = str(active["block_hash"]).lower()
            touch_keys.add((abort_segment, abort_block, abort_hash))
            for case_id in active.get("expected_case_ids", []):
                if not isinstance(case_id, str):
                    continue
                parts = case_id.rsplit(":", 3)
                if len(parts) == 4:
                    route = parts[-2]
                    amount = parts[-1]
                    if route and amount.isdigit():
                        route_case_keys.add((abort_segment, abort_block, abort_hash, route, str(int(amount))))
        except (KeyError, TypeError, ValueError):
            pass

    qb1_gross_sum = sum(qb1_grosses) if qb1_grosses else None
    duration_valid = (
        diagnostic_prefix_verified and diagnostic_prefix_duration_seconds is not None
        and diagnostic_prefix_duration_seconds > 0
    )
    route_case_counts: Counter[str] = Counter()
    for segment_id, block, block_hash, route, amount in route_case_keys:
        group = f"{route}:{amount}"
        route_case_counts[group] += 1
    direction_amount_metrics = {}
    for key in sorted(set(route_case_counts) | set(gross_by_direction_amount)):
        grosses = gross_by_direction_amount.get(key, [])
        positive_count = sum(1 for gross in grosses if gross > 0)
        attempts = route_case_counts.get(key, 0)
        direction_amount_metrics[key] = {
            "unique_route_case_count": attempts,
            "observed_independent_case_per_hour": attempts * 3600 / diagnostic_prefix_duration_seconds if duration_valid else None,
            "signed_gross_delta_wei_samples": grosses,
            "signed_gross_sample_count": len(grosses),
            "positive_gross_count": positive_count,
            "positive_gross_count_per_hour": positive_count * 3600 / diagnostic_prefix_duration_seconds if duration_valid else None,
            "rate_window_basis": "verified_common_window_or_heartbeat_complete_observed_prefix" if duration_valid else "UNKNOWN",
            "positive_gross_rate_denominator": len(grosses) if grosses else None,
            "positive_gross_rate": positive_count / len(grosses) if grosses else None,
            "positive_gross_rate_status": "COMPUTED_DIAGNOSTIC_CASES" if grosses else "DEGENERATE_NO_NUMERIC_GROSS_SAMPLE",
        }
    counterfactual_gross_status = (
        "RAW_COUNTERFACTUAL_SUM_NOT_EXECUTABLE" if qb1_gross_sum is not None else "UNKNOWN"
    )
    best_touch_upper_bound = sum(best_positive_gross_by_touch.values()) if best_positive_gross_by_touch else None
    rpc_latency_summary = {
        "method": "sum_of_exactly_six_same_clock_rpc_request_to_response_or_error_durations_per_case",
        "case_sample_count": len(case_rpc_rtt_ms),
        "p50_ms": _percentile(case_rpc_rtt_ms, 0.50),
        "p99_ms": _percentile(case_rpc_rtt_ms, 0.99),
    }
    qb_timing_summary = {
        "method": "exact_parent_linked_successful_qb_case_completion_to_same_ws_qb_plus_1_terminal",
        "case_sample_count": len(qb_done_to_terminal_ms),
        "positive_remaining_case_count": sum(1 for value in qb_done_to_terminal_ms if value > 0),
        "positive_remaining_fraction": (
            sum(1 for value in qb_done_to_terminal_ms if value > 0) / len(qb_done_to_terminal_ms)
            if qb_done_to_terminal_ms else None
        ),
        "remaining_ms_samples": qb_done_to_terminal_ms,
        "p50_remaining_ms": _percentile(qb_done_to_terminal_ms, 0.50),
        "p99_remaining_ms": _percentile(qb_done_to_terminal_ms, 0.99),
        "interpretation": "retrospective end-state log route diagnostic; not a feed-lead or production timing claim",
    }
    phase_wall_duration_summary = {
        phase: {
            "case_sample_count": len(samples),
            "p50_ms": _percentile(samples, 0.50),
            "p99_ms": _percentile(samples, 0.99),
            "duration_ms_samples": samples,
            "method": "same-clock G2_DIAGNOSTIC_CASE completed_mono_ns minus started_mono_ns; separate from RPC RTT",
        }
        for phase, samples in phase_case_wall_ms.items()
    }
    trigger_to_qb_case_summary = {
        "case_sample_count": len(trigger_to_qb_case_completion_ms),
        "p50_ms": _percentile(trigger_to_qb_case_completion_ms, 0.50),
        "p99_ms": _percentile(trigger_to_qb_case_completion_ms, 0.99),
        "elapsed_ms_samples": trigger_to_qb_case_completion_ms,
        "trigger_source_counts": dict(sorted(trigger_source_counts.items())),
        "touch_log_timestamp_mismatch_count": trigger_timestamp_mismatch_count,
        "method": "case log_receive_mono_ns (or exact closeout touch_mono_ns fallback) to each actual qB CASE completion; includes queue/order/wait cost and is not RPC RTT",
    }
    trigger_to_qb_batch_summary = {
        "touch_group_sample_count": len(trigger_to_qb_batch_completion_ms),
        "p50_ms": _percentile(trigger_to_qb_batch_completion_ms, 0.50),
        "p99_ms": _percentile(trigger_to_qb_batch_completion_ms, 0.99),
        "elapsed_ms_samples": trigger_to_qb_batch_completion_ms,
        "same_terminal_remaining_sample_count": len(terminal_remaining_after_qb_batch_ms),
        "terminal_remaining_ms_samples": terminal_remaining_after_qb_batch_ms,
        "terminal_remaining_p50_ms": _percentile(terminal_remaining_after_qb_batch_ms, 0.50),
        "terminal_remaining_p99_ms": _percentile(terminal_remaining_after_qb_batch_ms, 0.99),
        "terminal_after_last_qb_positive_count": sum(1 for value in terminal_remaining_after_qb_batch_ms if value > 0),
        "terminal_after_last_qb_nonpositive_count": sum(1 for value in terminal_remaining_after_qb_batch_ms if value <= 0),
        "method": "complete four stable qB cases on one exact touch: last qB completion minus shared touch/log-receive trigger; signed same-parent terminal mono minus last qB completion preserves deadline overrun",
    }
    return {
        "schema": "g2-diagnostic-pump-metrics/1",
        "closeout_count": len(closeouts),
        "unique_touch_count": len(touch_keys),
        "unique_route_case_count": len(route_case_keys),
        "expected_phase_case_count": expected_case_count + aborted_expected_phase_count,
        "observed_phase_event_count": len(case_events) + len(aborted_rows),
        "raw_eth_call_numeric_audit": list(rpc_numeric_audit.values()),
        "successful_case_numeric_mismatch_count": sum(
            1 for key, recs in event_by_key.items() for rec in recs
            if rec.get("status") == "UNSIGNED_ETH_CALL_OK"
            and rpc_numeric_audit.get(key, {}).get("numeric_match") is not True
        ),
        "phase_status_counts": {phase: dict(sorted(counts.items())) for phase, counts in phase_status.items()},
        "drop_reason_counts": dict(sorted(Counter(str(r.get("reason") or "UNKNOWN") for r in drops).items())),
        "closeout_drop_reason_counts": dict(sorted(closeout_drop_counts.items())),
        "late_case_count": late_case_count,
        "closeout_status_counts": dict(sorted(closeout_status.items())),
        "health_invalid_closeout_count": health_invalid_closeout_count,
        "health_guardrail_audit": {
            "expected_policy": expected_health_policy,
            "config_count": len(health_configs),
            "valid_segment_count": sum(1 for valid in health_policy_by_segment.values() if valid),
            "invalid_segment_ids": sorted(sid for sid, valid in health_policy_by_segment.items() if not valid),
            "transition_status_counts": dict(sorted(health_transition_counts.items())),
            "invalid_transition_segment_ids": sorted(health_transition_invalid_segments),
            "transition_boundary_invalidated_case_count": len(health_transition_boundary_case_ids),
            "health_invalidation_case_count": len(health_invalid_case_ids),
        },
        "raw_eth_get_code_audit": code_rpc_audit,
        "raw_eth_get_code_integrity_failure_count": sum(1 for item in code_rpc_audit if not item.get("valid")),
        "abort_missing_case_count": len(aborted_rows),
        "abort_missing_cases": aborted_rows,
        "linked_parent_closeout_count": linked_closeouts,
        "valid_closed_diagnostic_case_set_count": valid_closeouts,
        "qb_forward_helper_success_count": qb_forward_success,
        "qb_plus_1_helper_success_count": qb1_success,
        "qb_plus_1_helper_gross_positive_count": qb1_gross_positive,
        "direction_amount_metrics": direction_amount_metrics,
        "raw_counterfactual_sum_not_executable_wei": qb1_gross_sum,
        "raw_counterfactual_sum_status": counterfactual_gross_status,
        "best_positive_gross_per_touch_upper_bound_wei": best_touch_upper_bound,
        "best_positive_gross_per_touch_upper_bound_status": (
            "COUNTERFACTUAL_MAX_ZERO_OR_CASE_GROSS_NOT_EXECUTABLE" if best_touch_upper_bound is not None else "UNKNOWN"
        ),
        "rpc_case_latency": rpc_latency_summary,
        "phase_case_wall_duration": phase_wall_duration_summary,
        "qB_trigger_to_case_completion": trigger_to_qb_case_summary,
        "qB_trigger_to_four_case_batch_completion": trigger_to_qb_batch_summary,
        "qb_done_to_exact_terminal": qb_timing_summary,
        "common_window_verified": common_window_verified,
        "common_window_duration_seconds": common_window_duration_seconds,
        "diagnostic_prefix_verified": diagnostic_prefix_verified,
        "diagnostic_prefix_duration_seconds": diagnostic_prefix_duration_seconds,
        "gross_per_hour_status": "NO_AGGREGATE_GROSS_PER_HOUR_REPORTED",
        "gross_per_hour_reason": "Mutually exclusive direction/amount helper cases cannot be summed into executable gross per hour.",
        "formal_candidate_qualified_count": None,
        "production_contract_fill_rate": "UNKNOWN",
        "usd_gross": None,
        "usd_status": "UNKNOWN_NO_FRESH_IN_WINDOW_PRICE_SOURCE",
        "closeout_details": closeout_details,
    }


def analyze_records(
    source_records: Iterable[tuple[str, dict[str, Any]]], *,
    required_streams: list[str] | None = None,
    trusted_executor_sha256s: set[str] | None = None,
    trusted_token_metadata_sha256s: set[str] | None = None,
    trusted_price_source_sha256s: set[str] | None = None,
    trusted_g2_helper_runtime_sha256s: set[str] | None = None,
) -> Summary:
    now = datetime.now(timezone.utc).isoformat()
    trusted_executor_sha256s = {x.lower() for x in (trusted_executor_sha256s or set())}
    trusted_token_metadata_sha256s = {x.lower() for x in (trusted_token_metadata_sha256s or set())}
    trusted_price_source_sha256s = {x.lower() for x in (trusted_price_source_sha256s or set())}
    trusted_g2_helper_runtime_sha256s = {x.lower() for x in (trusted_g2_helper_runtime_sha256s or set())}
    rows = list(source_records)
    summary = Summary(generated_utc=now, input_records=len(rows))
    types = Counter(_record_type(rec) for _, rec in rows)
    summary.record_types = dict(sorted(types.items()))
    known_types = (HEAD_TYPES | LOG_TYPES | METADATA_TYPES | READY_TYPES | HEARTBEAT_TYPES
                   | END_TYPES | GAP_TYPES | {"PRICE_POINT", "G2_DIAGNOSTIC_CASE", "G2_DIAGNOSTIC_RPC",
                                             "G2_DIAGNOSTIC_CLOSEOUT", "G2_DIAGNOSTIC_ABORT",
                                             "G2_DIAGNOSTIC_DROP", "G2_DIAGNOSTIC_HEALTH_INVALIDATE",
                                             "HEALTH_GUARDRAIL_CONFIG", "HEALTH_GUARDRAIL_TRANSITION"})
    summary.unknown_record_count = sum(
        n for name, n in types.items()
        if name not in known_types
        and not (CANDIDATE_KEYS & set(next((r for _, r in rows if _record_type(r) == name), {})))
    )

    by_stream: dict[str, list[dict[str, Any]]] = {}
    candidates: list[tuple[str, dict[str, Any]]] = []
    touch_ids: set[str] = set()
    reorgs = disconnects = 0
    times: dict[str, list[int]] = {}
    for source, rec in rows:
        typ = _record_type(rec)
        sid = _stream_id(rec, source)
        by_stream.setdefault(sid, []).append(rec)
        ts = _mono_ns(rec)
        if ts is not None:
            times.setdefault(sid, []).append(ts)
        if (typ != "G2_DIAGNOSTIC_CASE"
                and (typ in CANDIDATE_KEYS or CANDIDATE_KEYS <= set(rec) or bool(CANDIDATE_KEYS & set(rec)))):
            # schema sniffing must be substantive, not a default for unknown/control records
            if (rec.get("route_id") or rec.get("route")) and (rec.get("canonical_block_hash") or rec.get("qb_block_hash") or rec.get("block_number") is not None):
                candidates.append((sid, rec))
        if typ in LOG_TYPES and rec.get("address"):
            touch_ids.add(f"{rec.get('blockHash', rec.get('block_hash', '?'))}:{str(rec['address']).lower()}")
        st = str(rec.get("terminal_status", "")).upper()
        if rec.get("qb1_reorg_detected") or st == "REORG" or "REORG" in _status_terminal(rec):
            reorgs += 1
        if st in {"DISCONNECTED", "DISCONNECT"} or typ in {"DISCONNECTED", "DISCONNECT"}:
            disconnects += 1
    summary.raw_pool_touch_count = len(touch_ids)
    summary.candidate_rows = len(candidates)
    summary.reorg_count = reorgs
    summary.disconnect_count = disconnects

    stream_ids = required_streams or sorted(by_stream)
    stream_windows = {sid: _stream_window(by_stream.get(sid, []), sid) for sid in stream_ids}
    summary.stream_windows = stream_windows
    intervals_available = bool(stream_ids) and all(w["segments"] for w in stream_windows.values())
    verified = intervals_available and all(w["duration_seconds"] is not None for w in stream_windows.values())
    clock_identities = {
        tuple(sorted(w["clock_identity"].items()))
        for w in stream_windows.values() if w["clock_identity"] is not None
    }
    clock_match = intervals_available and len(clock_identities) == 1 and all(
        w["clock_identity"] is not None for w in stream_windows.values()
    )
    if intervals_available and not clock_match:
        verified = False
        summary.common_window_reason = "CLOCK_IDENTITY_MISMATCH_ACROSS_STREAMS"
    elif clock_match:
        summary.common_clock_identity = dict(next(iter(clock_identities)))
    if intervals_available and clock_match:
        intersections = []
        first = list(stream_windows.values())[0]["segments"]
        for base_start, base_end, _ in first:
            pieces = [(base_start, base_end)]
            for window in list(stream_windows.values())[1:]:
                next_pieces = []
                for a, b in pieces:
                    for c, d, _ in window["segments"]:
                        lo, hi = max(a, c), min(b, d)
                        if hi > lo:
                            next_pieces.append((lo, hi))
                pieces = next_pieces
            intersections.extend(pieces)
        intersections.sort()
        merged = []
        for start, end in intersections:
            if merged and start <= merged[-1][1]:
                merged[-1] = (merged[-1][0], max(merged[-1][1], end))
            else:
                merged.append((start, end))
        common = sum(end - start for start, end in merged) / 1e9
        # Remove gap time reported by any required stream, clipped to the actual intersection.
        common_gap_intersections = []
        for sid in stream_windows:
            for rec in by_stream.get(sid, []):
                if _record_type(rec) in GAP_TYPES:
                    t, resume = _mono_ns(rec), rec.get("resume_monotonic_ns")
                    if t is not None and isinstance(resume, int):
                        common_gap_intersections.extend(
                            (max(t, start), min(resume, end)) for start, end in merged
                            if min(resume, end) > max(t, start)
                        )
        common_gap_intersections.sort()
        merged_gaps = []
        for start, end in common_gap_intersections:
            if merged_gaps and start <= merged_gaps[-1][1]:
                merged_gaps[-1] = (merged_gaps[-1][0], max(merged_gaps[-1][1], end))
            else:
                merged_gaps.append((start, end))
        common_gap_ns = sum(end - start for start, end in merged_gaps)
        common = max(0.0, common - common_gap_ns / 1e9)
        effective_intervals = []
        for start, end in merged:
            remaining = [(start, end)]
            for gap_start, gap_end in merged_gaps:
                next_remaining = []
                for left, right in remaining:
                    if gap_end <= left or gap_start >= right:
                        next_remaining.append((left, right))
                    else:
                        if left < gap_start:
                            next_remaining.append((left, gap_start))
                        if gap_end < right:
                            next_remaining.append((gap_end, right))
                remaining = next_remaining
            effective_intervals.extend(remaining)
        summary.common_window_intervals_ns = [[start, end] for start, end in effective_intervals]
        unknown_gap_present = any(w["unknown_gap_boundaries_ns"] for w in stream_windows.values())
        heartbeat_prefix_complete = all(
            w["heartbeat_prefix_complete"] for w in stream_windows.values()
            if w["unknown_gap_boundaries_ns"]
        )
        summary.diagnostic_prefix_verified = bool(merged) and heartbeat_prefix_complete
        summary.diagnostic_prefix_duration_seconds = common if summary.diagnostic_prefix_verified else None
        summary.common_window_verified = bool(merged) and not unknown_gap_present and verified
        summary.common_window_duration_seconds = common if summary.common_window_verified else None
        summary.common_window_reason = (
            "UNKNOWN_GAP_BOUNDARY" if unknown_gap_present else
            "STREAM_SEGMENT_INTERSECTION_WITH_GAPS_SUBTRACTED" if merged else "EMPTY_STREAM_INTERSECTION"
        )
    else:
        if summary.common_window_reason != "CLOCK_IDENTITY_MISMATCH_ACROSS_STREAMS":
            reasons = {w["reason"] for w in stream_windows.values()}
            summary.common_window_reason = (
                "CLOCK_IDENTITY_MISMATCH_ACROSS_STREAMS" if any("CLOCK_IDENTITY_MISMATCH" in r for r in reasons)
                else "MISSING_CLOCK_IDENTITY" if any(r == "MISSING_CLOCK_IDENTITY" for r in reasons)
                else "UNKNOWN_GAP_BOUNDARY" if any(r == "UNKNOWN_GAP_BOUNDARY" for r in reasons)
                else "UNKNOWN_MISSING_READY_END_OR_REQUIRED_STREAM"
            )
    summary.diagnostic_pump = _diagnostic_pump_summary(
        rows,
        common_window_verified=summary.common_window_verified,
        common_window_duration_seconds=summary.common_window_duration_seconds,
        diagnostic_prefix_verified=summary.diagnostic_prefix_verified,
        diagnostic_prefix_duration_seconds=summary.diagnostic_prefix_duration_seconds,
        common_window_intervals_ns=summary.common_window_intervals_ns,
        common_clock_identity=summary.common_clock_identity,
        trusted_helper_runtime_sha256s=trusted_g2_helper_runtime_sha256s,
    )
    # Diagnostic span is usable only as a diagnostic when one stream has observed monotonic data.
    spans = [(max(v) - min(v)) / 1e9 for v in times.values() if len(v) >= 2]
    summary.raw_diagnostic_span_seconds = max(spans) if spans else None
    if summary.raw_diagnostic_span_seconds and summary.raw_diagnostic_span_seconds > 0:
        summary.raw_pool_touches_per_diagnostic_hour = summary.raw_pool_touch_count * 3600.0 / summary.raw_diagnostic_span_seconds

    # Route + canonical q_b identity dedup. Different final states on a duplicate key are conflicts.
    unique: dict[tuple[str, str], dict[str, Any]] = {}
    conflicting_keys: set[tuple[str, str]] = set()
    for _, rec in candidates:
        key = _candidate_key(rec)
        if key is None:
            continue
        if key in unique:
            summary.duplicate_rows += 1
            if _candidate_fingerprint(unique[key]) != _candidate_fingerprint(rec):
                summary.duplicate_conflict_count += 1
                conflicting_keys.add(key)
            continue
        unique[key] = rec
    summary.unique_route_qb = len(unique)

    terminal_missing = terminal_sample_count = qualified = forward = late_unknown = gross_positive = math_denom = 0
    in_window_count = outside_window = unknown_clock = unknown_window = unknown_timing = 0
    in_window_keys: set[tuple[str, str]] = set()
    gross: dict[str, int] = {}
    outcomes = []
    for (route, qb), rec in unique.items():
        if (route, qb) in conflicting_keys:
            terminal_missing += 1
            terminal_sample_count += 1
            outcomes.append({"route_id": route, "qb_identity": qb,
                             "status": "CONFLICTING_DUPLICATE_TERMINAL",
                             "eligible": None, "timing": "UNKNOWN_CONFLICT"})
            continue
        membership = _window_membership(
            rec,
            [tuple(interval) for interval in summary.common_window_intervals_ns],
            summary.common_clock_identity,
        )
        if membership == "OUTSIDE_COMMON_WINDOW":
            outside_window += 1
            outcomes.append({"route_id": route, "qb_identity": qb,
                             "status": "OUTSIDE_COMMON_WINDOW", "eligible": None,
                             "timing": _timing_status(rec), "window_membership": membership})
            continue
        if membership != "IN_COMMON_WINDOW":
            if membership == "UNKNOWN_CLOCK_IDENTITY":
                unknown_clock += 1
            elif membership == "UNKNOWN_COMMON_WINDOW":
                unknown_window += 1
            else:
                unknown_timing += 1
            outcomes.append({"route_id": route, "qb_identity": qb,
                             "status": membership, "eligible": None,
                             "timing": "UNKNOWN_CLOCK_OR_WINDOW", "window_membership": membership})
            continue
        in_window_count += 1
        terminal_sample_count += 1
        in_window_keys.add((route, qb))
        eligible = _eligible(rec)
        term = _status_terminal(rec)
        timing = _timing_status(rec)
        # qb1 terminal status is the mutually exclusive final state; pre-qb1 rows remain unclosed.
        closed = term not in {"UNKNOWN_TERMINAL", "QB1_PENDING_CANONICAL_HEAD", "NOT_RUN", ""}
        if not closed:
            terminal_missing += 1
        if eligible:
            qualified += 1
        if eligible and timing == "FORWARD" and closed and not (rec.get("qb1_reorg_detected") or rec.get("qb1_chain_broken")):
            forward += 1
        elif eligible and timing != "FORWARD":
            late_unknown += 1
        profitable = term == "QB1_PROFITABLE" and rec.get("qb1_gross_profit") is not None
        if eligible and closed and timing == "FORWARD" and term in {"QB1_PROFITABLE", "QB1_UNPROFITABLE"}:
            math_denom += 1
        if profitable and eligible and closed and timing == "FORWARD":
            gross_positive += 1
            token = rec.get("quote_token")
            tokens = rec.get("tokens")
            if not token and isinstance(tokens, list) and tokens:
                token = tokens[0]
            if token:
                try:
                    gross[str(token).lower()] = gross.get(str(token).lower(), 0) + int(rec["qb1_gross_profit"])
                except (ValueError, TypeError):
                    pass
        outcomes.append({"route_id": route, "qb_identity": qb, "status": term,
                         "eligible": eligible, "timing": timing, "window_membership": membership,
                         "qb1_gross_profit_raw": rec.get("qb1_gross_profit"),
                         "quote_token": rec.get("quote_token") or ((rec.get("tokens") or [None])[0])})
    summary.candidate_outcomes = outcomes
    summary.terminal_missing_count = terminal_missing
    summary.qualified_count = qualified
    summary.in_window_candidate_count = in_window_count
    summary.outside_common_window_count = outside_window
    summary.unknown_candidate_clock_count = unknown_clock
    summary.unknown_candidate_window_count = unknown_window
    summary.unknown_candidate_timing_count = unknown_timing
    summary.forward_qualified_count = forward
    summary.late_or_unknown_timing_count = late_unknown
    summary.gross_positive_qb1_count = gross_positive
    summary.qb1_math_rate_denominator = math_denom
    summary.qb1_math_profitable_rate = gross_positive / math_denom if math_denom else None
    summary.gross_profit_raw_by_token = gross
    contract_rows = []
    for key, rec in unique.items():
        if key not in in_window_keys:
            continue
        evidence = rec.get("execution_evidence")
        if (isinstance(evidence, dict) and evidence.get("trusted") is True
                and evidence.get("kind") in {"UNSIGNED_3HOP_ETH_CALL", "THREE_HOP_BYTECODE_EXECUTOR"}
                and evidence.get("executed") is True
                and str(evidence.get("executor_sha256", "")).lower() in trusted_executor_sha256s):
            contract_rows.append(evidence)
    summary.contract_execution_count = len(contract_rows)
    summary.contract_fill_denominator = len(contract_rows)
    summary.contract_fill_count = sum(row.get("filled") is True for row in contract_rows)
    if contract_rows:
        summary.contract_fill_rate = summary.contract_fill_count / len(contract_rows)
        summary.contract_fill_reason = "Computed only from records carrying trusted executed 3-hop eth_call/bytecode evidence."
    else:
        summary.contract_fill_rate = "UNKNOWN"
        summary.contract_fill_reason = "No trusted 3-hop eth_call/bytecode execution evidence; producer simulated_fill_rate_status is NOT_RUN or absent."
    summary.terminal_missing_ratio = terminal_missing / terminal_sample_count if terminal_sample_count else None
    decimals_by_token: dict[str, set[tuple[int, str]]] = {}
    for key, rec in unique.items():
        if key not in in_window_keys:
            continue
        token = rec.get("quote_token")
        tokens = rec.get("tokens")
        if not token and isinstance(tokens, list) and tokens:
            token = tokens[0]
        decimals = rec.get("quote_token_decimals")
        source_sha = rec.get("quote_token_metadata_source_sha256")
        if (token and isinstance(decimals, int) and not isinstance(decimals, bool)
                and 0 <= decimals <= 255 and isinstance(source_sha, str) and len(source_sha) == 64
                and source_sha.lower() in trusted_token_metadata_sha256s):
            decimals_by_token.setdefault(str(token).lower(), set()).add((decimals, source_sha))
    summary.token_decimals_evidence = {
        token: {"decimals": next(iter(values))[0], "source_sha256": next(iter(values))[1]}
        for token, values in decimals_by_token.items() if len(values) == 1
    }
    prices: dict[str, tuple[float, int, dict[str, str] | None]] = {}
    for _, rec in rows:
        if _record_type(rec) != "PRICE_POINT":
            continue
        token = rec.get("token")
        price = rec.get("usd_per_token")
        ts = _mono_ns(rec)
        source_sha = rec.get("price_source_sha256")
        if (token and isinstance(price, (int, float)) and ts is not None
                and isinstance(source_sha, str) and len(source_sha) == 64
                and source_sha.lower() in trusted_price_source_sha256s):
            prices[str(token).lower()] = (float(price), ts, _clock_identity(rec))
    if summary.common_window_verified and summary.common_window_duration_seconds and gross and all(
        token in summary.token_decimals_evidence and token in prices for token in gross
    ):
        if all(prices[token][2] == summary.common_clock_identity
               and any(start <= prices[token][1] < end for start, end in summary.common_window_intervals_ns)
               for token in gross):
            summary.usd_gross = sum(
                raw / (10 ** summary.token_decimals_evidence[token]["decimals"]) * prices[token][0]
                for token, raw in gross.items()
            )
            summary.usd_status = "COMPUTED_FROM_IN_WINDOW_PRICE_POINTS"
    duration = summary.common_window_duration_seconds if summary.common_window_verified else None
    if duration and duration > 0:
        hours = duration / 3600
        summary.candidate_per_hour = in_window_count / hours
        summary.qualified_per_hour = forward / hours
        summary.gross_positive_per_hour = gross_positive / hours
        summary.gross_token_units_per_hour = {k: v / hours for k, v in gross.items()}
    summary.degeneracy = {
        "common_window_verified": summary.common_window_verified,
        "common_duration_zero_or_unknown": duration is None or duration <= 0,
        "deduplicated_candidate_count": len(unique),
        "in_window_candidate_count": in_window_count,
        "outside_common_window_count": outside_window,
        "unknown_candidate_clock_count": unknown_clock,
        "unknown_candidate_window_count": unknown_window,
        "unknown_candidate_timing_count": unknown_timing,
        "qualified_count": qualified,
        "qb1_math_rate_denominator": math_denom,
        "qb1_math_rate_degenerate": math_denom == 0,
        "duplicate_conflict_count": summary.duplicate_conflict_count,
    }
    if summary.input_records == 0:
        summary.status = "INPUTS_MISSING"
    elif not summary.common_window_verified or not duration or not unique or not math_denom:
        summary.status = "DEGENERATE"
    else:
        summary.status = "COMPLETED"
    # Dynamic statements are based on computed states and carry the denominators.
    summary.verdict_sentences = [
        f"窗口状态由记录计算为 {summary.status}；公共有效时长={duration if duration is not None else 'UNKNOWN'} 秒，原因={summary.common_window_reason}。",
        f"去重后 route+q_b 候选 n={len(unique)}，重复行={summary.duplicate_rows}，冲突重复={summary.duplicate_conflict_count}；原始池触碰去重数={summary.raw_pool_touch_count}。",
        f"资格候选 n={qualified}，前向合格 n={forward}，迟到或时序未知 n={late_unknown}，未闭合终态 n={terminal_missing}/{len(unique)}。",
        f"原始池触碰诊断 n={summary.raw_pool_touch_count}，单调时钟观测跨度={summary.raw_diagnostic_span_seconds if summary.raw_diagnostic_span_seconds is not None else 'UNKNOWN'} 秒，诊断频次/h={summary.raw_pool_touches_per_diagnostic_hour if summary.raw_pool_touches_per_diagnostic_hour is not None else 'UNKNOWN'}；该值不代表正式候选机会率。",
        f"qb+1 数学毛利正数 n={gross_positive}/{math_denom if math_denom else 'DEGENERATE'}；合约成交率={summary.contract_fill_rate}。",
        f"毛利只按 qb+1 单一终态汇总为原生 raw units {json.dumps(gross, sort_keys=True)}；未提供本窗口 token decimals 证明和定价来源，USD={summary.usd_status}。",
        f"G2 diagnostic pump 正gross独立case/h={summary.diagnostic_pump.get('direction_amount_metrics', {})}；互斥case总和仅为不可执行反事实；生产成交率={summary.diagnostic_pump.get('production_contract_fill_rate', 'UNKNOWN')}。",
    ]
    return summary


def read_jsonl(paths: list[str]) -> tuple[list[tuple[str, dict[str, Any]]], list[str], list[str]]:
    rows: list[tuple[str, dict[str, Any]]] = []
    present, missing = [], []
    for name in paths:
        path = Path(name)
        if not path.is_file():
            missing.append(str(path))
            continue
        present.append(str(path.resolve()))
        with path.open(encoding="utf-8") as fp:
            for line_no, line in enumerate(fp, 1):
                if not line.strip():
                    continue
                try:
                    obj = json.loads(line)
                except json.JSONDecodeError as exc:
                    rows.append((str(path), {"type": "INVALID_JSON", "line": line_no, "error": str(exc)}))
                    continue
                if isinstance(obj, dict):
                    rows.append((str(path), obj))
                else:
                    rows.append((str(path), {"type": "INVALID_RECORD", "value_type": type(obj).__name__}))
    return rows, present, missing


def report_markdown(s: Summary) -> str:
    lines = ["# W-3LEG Window Metrics", "", f"- Status: `{s.status}`", f"- Inputs: {len(s.input_files)}; records: {s.input_records}",
             f"- Verified common window: `{s.common_window_verified}`; duration: `{s.common_window_duration_seconds}` s ({s.common_window_reason})",
             f"- Deduplicated route+q_b: {s.unique_route_qb}; duplicate rows: {s.duplicate_rows}; conflicts: {s.duplicate_conflict_count}",
             f"- Raw touched pools (deduplicated): {s.raw_pool_touch_count}", f"- Qualified: {s.qualified_count}; forward qualified: {s.forward_qualified_count}",
             f"- Raw pool touches per observed diagnostic hour: `{s.raw_pool_touches_per_diagnostic_hour}` (diagnostic only; not a candidate opportunity rate)",
             f"- Gross positive qb+1: {s.gross_positive_qb1_count}/{s.qb1_math_rate_denominator}; rate: `{s.qb1_math_profitable_rate}`",
             f"- Contract fill: `{s.contract_fill_rate}` — {s.contract_fill_reason}",
             f"- G2 diagnostic pump: `{s.diagnostic_pump.get('closeout_count', 0)}` closeouts; parent-linked valid diagnostic case sets: `{s.diagnostic_pump.get('valid_closed_diagnostic_case_set_count', 0)}`; independent direction×amount case/h and positive-gross count/h: `{s.diagnostic_pump.get('direction_amount_metrics', {})}`; mutually exclusive gross sum is counterfactual only, not executable gross/h; production fill remains UNKNOWN",
             f"- Gross raw units: `{json.dumps(s.gross_profit_raw_by_token, sort_keys=True)}`; USD: `{s.usd_status}`", "",
             "## Verdict", *[f"- {x}" for x in s.verdict_sentences], "", "## Candidate outcomes"]
    lines.extend([f"- `{json.dumps(row, sort_keys=True)}`" for row in s.candidate_outcomes])
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", "-i", action="append", default=[])
    parser.add_argument("--required-stream", action="append", default=None, help="Stream ids whose READY..END intersection is required")
    parser.add_argument("--trusted-executor-sha256", action="append", default=[], help="Externally approved 3-hop executor SHA256; self-asserted record trust is insufficient")
    parser.add_argument("--trusted-token-metadata-sha256", action="append", default=[], help="Externally approved token metadata raw SHA256")
    parser.add_argument("--trusted-price-source-sha256", action="append", default=[], help="Externally approved price source raw SHA256")
    parser.add_argument("--trusted-g2-helper-runtime-sha256", action="append", default=[], help="Externally approved ExactRingSim runtime SHA256 for G2 helper metrics")
    parser.add_argument("--output-json", required=True)
    parser.add_argument("--output-markdown", required=True)
    args = parser.parse_args(argv)
    rows, present, missing = read_jsonl(args.input)
    summary = analyze_records(rows, required_streams=args.required_stream,
                              trusted_executor_sha256s=set(args.trusted_executor_sha256),
                              trusted_token_metadata_sha256s=set(args.trusted_token_metadata_sha256),
                              trusted_price_source_sha256s=set(args.trusted_price_source_sha256),
                              trusted_g2_helper_runtime_sha256s=set(args.trusted_g2_helper_runtime_sha256))
    summary.input_files = present
    if missing:
        summary.status = "INPUTS_MISSING"
        summary.common_window_verified = False
        summary.common_window_reason = "MISSING_INPUT_FILES:" + ",".join(missing)
        summary.verdict_sentences.append(f"输入文件缺失 {len(missing)} 项；指标状态设为 INPUTS_MISSING。")
    Path(args.output_json).write_text(json.dumps(asdict(summary), indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    Path(args.output_markdown).write_text(report_markdown(summary), encoding="utf-8")
    print(f"status={summary.status} records={summary.input_records} candidates={summary.unique_route_qb} common_window={summary.common_window_verified}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
