#!/usr/bin/env python3
"""Analyze W-3LEG G2 stream records without inferring missing evidence."""
from __future__ import annotations

import argparse
import json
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
    duration = sum(max(0, end - start) for start, end, _ in segments) / 1e9
    gap_ns = 0
    for start, end in gap_intervals:
        gap_ns += sum(max(0, min(end, seg_end) - max(start, seg_start)) for seg_start, seg_end, _ in segments)
    duration = max(0.0, duration - gap_ns / 1e9)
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
            "gap_events": len(gaps), "heartbeat_count": len(beats), "clock_identity": clock_identity}


def analyze_records(
    source_records: Iterable[tuple[str, dict[str, Any]]], *,
    required_streams: list[str] | None = None,
    trusted_executor_sha256s: set[str] | None = None,
    trusted_token_metadata_sha256s: set[str] | None = None,
    trusted_price_source_sha256s: set[str] | None = None,
) -> Summary:
    now = datetime.now(timezone.utc).isoformat()
    trusted_executor_sha256s = {x.lower() for x in (trusted_executor_sha256s or set())}
    trusted_token_metadata_sha256s = {x.lower() for x in (trusted_token_metadata_sha256s or set())}
    trusted_price_source_sha256s = {x.lower() for x in (trusted_price_source_sha256s or set())}
    rows = list(source_records)
    summary = Summary(generated_utc=now, input_records=len(rows))
    types = Counter(_record_type(rec) for _, rec in rows)
    summary.record_types = dict(sorted(types.items()))
    summary.unknown_record_count = sum(n for name, n in types.items() if name not in HEAD_TYPES | LOG_TYPES | METADATA_TYPES | READY_TYPES | HEARTBEAT_TYPES | END_TYPES | GAP_TYPES | {"PRICE_POINT"} and not (CANDIDATE_KEYS & set(next((r for _, r in rows if _record_type(r) == name), {}))))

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
        if typ in CANDIDATE_KEYS or CANDIDATE_KEYS <= set(rec) or bool(CANDIDATE_KEYS & set(rec)):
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
    verified = bool(stream_ids) and all(w["segments"] and w["duration_seconds"] is not None for w in stream_windows.values())
    clock_identities = {
        tuple(sorted(w["clock_identity"].items()))
        for w in stream_windows.values() if w["clock_identity"] is not None
    }
    if verified and len(clock_identities) != 1:
        verified = False
        summary.common_window_reason = "CLOCK_IDENTITY_MISMATCH_ACROSS_STREAMS"
    elif verified:
        summary.common_clock_identity = dict(next(iter(clock_identities)))
    if verified:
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
        summary.common_window_verified = bool(merged)
        summary.common_window_duration_seconds = common if merged else None
        summary.common_window_reason = "STREAM_SEGMENT_INTERSECTION_WITH_GAPS_SUBTRACTED" if merged else "EMPTY_STREAM_INTERSECTION"
    else:
        if summary.common_window_reason != "CLOCK_IDENTITY_MISMATCH_ACROSS_STREAMS":
            reasons = {w["reason"] for w in stream_windows.values()}
            summary.common_window_reason = (
                "CLOCK_IDENTITY_MISMATCH_ACROSS_STREAMS" if any("CLOCK_IDENTITY_MISMATCH" in r for r in reasons)
                else "MISSING_CLOCK_IDENTITY" if any(r == "MISSING_CLOCK_IDENTITY" for r in reasons)
                else "UNKNOWN_MISSING_READY_END_OR_REQUIRED_STREAM"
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
    parser.add_argument("--output-json", required=True)
    parser.add_argument("--output-markdown", required=True)
    args = parser.parse_args(argv)
    rows, present, missing = read_jsonl(args.input)
    summary = analyze_records(rows, required_streams=args.required_stream,
                              trusted_executor_sha256s=set(args.trusted_executor_sha256),
                              trusted_token_metadata_sha256s=set(args.trusted_token_metadata_sha256),
                              trusted_price_source_sha256s=set(args.trusted_price_source_sha256))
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
