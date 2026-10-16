#!/usr/bin/env python3
"""Offline, append-only T513 six-hour report builder. No network or RPC."""

import argparse
import datetime as dt
import hashlib
import json
import math
import os
import socket
import sys
from pathlib import Path


def _deny_socket(*_args, **_kwargs):
    raise PermissionError("T513 offline mode blocks all sockets")


socket.socket = _deny_socket
socket.create_connection = _deny_socket
socket.socketpair = _deny_socket
socket.fromfd = _deny_socket

START_TEXT = "2026-10-16T09:59:07.235804+00:00"
CUTOFF_TEXT = "2026-10-16T15:59:07.235804+00:00"
START = dt.datetime.fromisoformat(START_TEXT)
CUTOFF = dt.datetime.fromisoformat(CUTOFF_TEXT)
WINDOW_SECONDS = 21600.0
MAX_LINE_BYTES = 32 * 1024 * 1024
MAX_INPUT_BYTES = 4 * 1024 * 1024 * 1024
FINANCIAL_FIELDS = (
    "gross_profit_wei",
    "gas_cost_wei",
    "safety_margin_wei",
    "estimated_net_profit_wei",
)


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def write_exclusive(path, data, binary=False):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
    mode = "wb" if binary else "w"
    kwargs = {} if binary else {"encoding": "utf-8", "newline": ""}
    with os.fdopen(fd, mode, **kwargs) as f:
        f.write(data)


def write_json_exclusive(path, data):
    write_exclusive(path, json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n")


def parse_dt(value):
    if not isinstance(value, str) or not value:
        return None
    try:
        value = value[:-1] + "+00:00" if value.endswith("Z") else value
        parsed = dt.datetime.fromisoformat(value)
        if parsed.tzinfo is None:
            return None
        return parsed.astimezone(dt.timezone.utc)
    except (ValueError, TypeError, OverflowError):
        return None


def optional_int(value):
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(value)
    except (ValueError, TypeError, OverflowError):
        return None


def optional_float(value):
    if value is None or isinstance(value, bool):
        return None
    try:
        result = float(value)
        return result if math.isfinite(result) else None
    except (ValueError, TypeError, OverflowError):
        return None


def read_jsonl(path, scope, unknowns, byte_limit=MAX_INPUT_BYTES):
    """Yield bounded JSONL rows; malformed/oversize lines become hashed UNKNOWNs."""
    if not Path(path).is_file():
        unknowns.append({"scope": scope, "source_line": None, "reason": "SOURCE_FILE_MISSING"})
        return
    total = 0
    with open(path, "rb") as f:
        line_no = 0
        while True:
            raw = f.readline(MAX_LINE_BYTES + 1)
            if not raw:
                break
            line_no += 1
            total += len(raw)
            if total > byte_limit:
                unknowns.append({"scope": scope, "source_line": line_no, "reason": "INPUT_BYTE_LIMIT_EXCEEDED"})
                return
            if len(raw) > MAX_LINE_BYTES and not raw.endswith(b"\n"):
                h = hashlib.sha256(raw)
                while True:
                    rest = f.readline(MAX_LINE_BYTES + 1)
                    if not rest:
                        break
                    total += len(rest)
                    h.update(rest)
                    if rest.endswith(b"\n"):
                        break
                unknowns.append({"scope": scope, "source_line": line_no, "reason": "OVERSIZE_JSONL_ROW", "raw_sha256": h.hexdigest()})
                continue
            try:
                row = json.loads(raw)
            except (json.JSONDecodeError, UnicodeDecodeError):
                unknowns.append({"scope": scope, "source_line": line_no, "reason": "MALFORMED_JSON", "raw_sha256": hashlib.sha256(raw).hexdigest()})
                continue
            if not isinstance(row, dict):
                unknowns.append({"scope": scope, "source_line": line_no, "reason": "NON_OBJECT_JSON_ROW", "raw_sha256": hashlib.sha256(raw).hexdigest()})
                continue
            yield line_no, row


def snapshot_latest(path, cutoff_dt):
    unknowns = []
    latest = None
    previous_max_utc = None
    post_cutoff_latest = None
    pre = post = bad = total = 0
    for line_no, state in read_jsonl(path, "snapshot", unknowns):
        total += 1
        wall = parse_dt(state.get("utc") or state.get("wallutc"))
        receipt = optional_float(state.get("elapsed_s", state.get("collector_receipt_elapsed")))
        if wall is None:
            bad += 1
            unknowns.append({
                "scope": "snapshot", "source_line": line_no,
                "reason": "REMOTE_UTC_MISSING_OR_INVALID",
                "collector_receipt_elapsed_s": receipt,
            })
            continue
        if previous_max_utc is not None and wall < previous_max_utc:
            bad += 1
            unknowns.append({
                "scope": "snapshot", "source_line": line_no,
                "reason": "REMOTE_UTC_ORDER_REVERSED",
                "previous_max_utc": previous_max_utc.isoformat(),
                "reversed_utc": wall.isoformat(),
                "collector_receipt_elapsed_s": receipt,
            })
            continue
        if previous_max_utc is None or wall > previous_max_utc:
            previous_max_utc = wall
        if wall < START:
            pre += 1
            continue
        if wall > cutoff_dt:
            post += 1
            if post_cutoff_latest is None or wall > post_cutoff_latest:
                post_cutoff_latest = wall
            continue
        if latest is None or wall >= latest[0]:
            latest = (wall, receipt, state, line_no)
    return latest, {
        "total_rows": total,
        "pre_start_dropped": pre,
        "post_cutoff_dropped": post,
        "bad_or_conflicting": bad,
        "unknowns": unknowns,
        "latest_remote_utc": previous_max_utc.isoformat() if previous_max_utc else None,
        "latest_post_cutoff_utc": post_cutoff_latest.isoformat() if post_cutoff_latest else None,
        "latest_collector_receipt_elapsed_s": latest[1] if latest else None,
        "sampling_interval": "UNKNOWN",
        "counter_boundary_semantics": "LOWER_BOUND; counters are collected after remote UTC stamping",
    }


def tax_screen(event, tax_map):
    discovery = event.get("discovery") or {}
    legs = discovery.get("legs")
    if not isinstance(legs, list) or not legs:
        return None, "UNKNOWN_NO_LEGS", []
    tokens = set()
    for leg in legs:
        if not isinstance(leg, dict):
            return None, "UNKNOWN_BAD_LEG", sorted(tokens)
        for key in ("token_in", "token_out"):
            value = leg.get(key)
            if not isinstance(value, str) or not value:
                return None, "UNKNOWN_TOKEN_MISSING", sorted(tokens)
            tokens.add(value.lower())
    if not tokens:
        return None, "UNKNOWN_NO_TOKENS", []
    unknown = False
    for token in tokens:
        info = tax_map.get(token)
        if not info:
            unknown = True
            continue
        good = (
            info.get("token_status") == "ZERO_TAX_OBSERVED"
            and optional_int(info.get("exact_tax_bps")) == 0
            and optional_int(info.get("in_tax_bps")) == 0
            and optional_int(info.get("out_tax_bps")) == 0
        )
        if not good:
            return False, "TAX_SCREEN_NEGATIVE", sorted(tokens)
    if unknown:
        return None, "UNKNOWN_NOT_IN_ALLOWLIST", sorted(tokens)
    return True, "TAX_SCREEN_POSITIVE_ONLY", sorted(tokens)


def load_tax_map(path):
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    result = {}
    for tok in data.get("tokens", []):
        if not isinstance(tok, dict):
            continue
        address = tok.get("token_address_lower") or tok.get("token_address")
        if isinstance(address, str) and address:
            result[address.lower()] = tok
    return result


def candidate_identity(record, event):
    event_id = record.get("event_id") or event.get("event_id") or event.get("t_wall") or record.get("observed_utc")
    block_hash = event.get("block_hash")
    ws = event.get("would_send") or event.get("stage_a") or {}
    calldata = ws.get("calldata_sha256")
    if not all(isinstance(x, str) and x for x in (event_id, block_hash, calldata)):
        return None
    return (str(event_id), block_hash.lower(), calldata.lower())


def collect_candidates(path, cutoff_dt, tax_map, source_sha):
    unknowns = []
    raw_unknowns = []
    population = []
    dedup = []
    seen = {}
    outside = 0
    in_window_lines = 0
    for line_no, record in read_jsonl(path, "would", raw_unknowns):
        event = record.get("event") or {}
        if not isinstance(event, dict):
            raw_unknowns.append({"scope": "would", "source_line": line_no, "reason": "EVENT_NOT_OBJECT"})
            continue
        t_wall_value = event.get("t_wall")
        if t_wall_value is not None:
            wall = parse_dt(t_wall_value)
            time_source = "event.t_wall"
            if wall is None:
                raw_unknowns.append({"scope": "would", "source_line": line_no, "reason": "EVENT_T_WALL_INVALID"})
                continue
        else:
            observed_value = record.get("observed_utc")
            wall = parse_dt(observed_value)
            time_source = "observed_utc_fallback"
            if wall is None:
                raw_unknowns.append({"scope": "would", "source_line": line_no, "reason": "MISSING_OR_INVALID_EVENT_UTC"})
                continue
        receipt = optional_float(event.get("elapsed_s", record.get("elapsed_s")))
        if wall < START or wall > cutoff_dt:
            outside += 1
            continue
        in_window_lines += 1
        identity = candidate_identity(record, event)
        if identity is None:
            raw_unknowns.append({"scope": "would", "source_line": line_no, "reason": "MISSING_EVENT_BLOCKHASH_OR_CALLDATASHA"})
            continue
        event_id, block_hash, calldata = identity
        dedup_key = (block_hash, calldata)
        if dedup_key in seen:
            dedup.append({"source_line": line_no, "first_seen_line": seen[dedup_key], "event_id": event_id, "block_hash": block_hash, "calldata_sha256": calldata})
            continue
        seen[dedup_key] = line_no
        ws = event.get("would_send") or event.get("stage_a") or {}
        missing = []
        values = {}
        for field in FINANCIAL_FIELDS:
            value = optional_int(ws.get(field))
            values[field] = value
            if value is None:
                missing.append(field)
        submit = optional_int(ws.get("submit_attempts", event.get("submit_attempts")))
        broadcast = optional_int(ws.get("broadcast_count", event.get("broadcast_count")))
        if submit is None:
            missing.append("submit_attempts")
        if broadcast is None:
            missing.append("broadcast_count")
        tax_ok, tax_status, tokens = tax_screen(event, tax_map)
        net = values["estimated_net_profit_wei"]
        population.append({
            "source_file_sha256": source_sha,
            "source_line": line_no,
            "event_id": event_id,
            "event_t_wall": event.get("t_wall"),
            "event_time_source": time_source,
            "collector_receipt_elapsed": receipt,
            "block": event.get("block"),
            "block_hash": block_hash,
            "calldata_sha256": calldata,
            "dedup_key": f"{block_hash}:{calldata}",
            "model_gross_profit_wei": str(values["gross_profit_wei"]) if values["gross_profit_wei"] is not None else None,
            "model_gas_cost_wei": str(values["gas_cost_wei"]) if values["gas_cost_wei"] is not None else None,
            "model_safety_margin_wei": str(values["safety_margin_wei"]) if values["safety_margin_wei"] is not None else None,
            "model_estimated_net_profit_wei": str(net) if net is not None else None,
            "is_positive_net": (net > 0) if net is not None else None,
            "missing_fields": missing,
            "submit_attempts": submit,
            "broadcast_count": broadcast,
            "tokens": tokens,
            "tax_screen_positive": tax_ok,
            "tax_screen_status": tax_status,
            "evidence_scope": "SHADOW_OBSERVATION_ONLY_NOT_PRODUCTION_ADMISSION",
        })
    unknowns.extend(raw_unknowns)
    return population, unknowns, dedup, outside, in_window_lines


def posthoc_keys(path, would_path):
    if not path:
        return None, "UNKNOWN_PENDING_NO_POSTHOC_SOURCE", 0
    if os.path.realpath(path) == os.path.realpath(would_path):
        return set(), "UNKNOWN_INVALID_POSTHOC_NOT_INDEPENDENT", 0
    if not Path(path).is_file():
        return None, "UNKNOWN_PENDING_NO_POSTHOC_SOURCE", 0
    keys = set()
    unknowns = []
    rows = 0
    for line_no, row in read_jsonl(path, "posthoc", unknowns, byte_limit=256 * 1024 * 1024):
        rows += 1
        event = row.get("event")
        if isinstance(event, dict):
            event_id = row.get("event_id") or event.get("event_id") or event.get("t_wall")
            block_hash = event.get("block_hash") or row.get("block_hash")
            ws = event.get("would_send") or event.get("stage_a") or {}
            calldata = ws.get("calldata_sha256") or row.get("calldata_sha256")
        else:
            event_id = row.get("event_id") or row.get("t_wall") or (event if isinstance(event, str) else None)
            block_hash = row.get("block_hash")
            calldata = row.get("calldata_sha256")
        if all(isinstance(x, str) and x for x in (event_id, block_hash, calldata)):
            keys.add((event_id, block_hash.lower(), calldata.lower()))
    return keys, "SOURCE_PRESENT" if not unknowns else "SOURCE_PRESENT_WITH_UNKNOWN_ROWS", rows


def safe_count(mapping, key):
    value = optional_int(mapping.get(key))
    return value if value is not None and value >= 0 else None


def analyze(mode, monitor_dir, allowlist_path, output_dir, posthoc_path=None):
    now = dt.datetime.now(dt.timezone.utc)
    cut = CUTOFF if mode == "cutoff" else min(now, CUTOFF)
    monitor = Path(monitor_dir)
    snapshots = monitor / "snapshots.jsonl"
    would = monitor / "WOULD-SEND-RESEARCH-ONLY.jsonl"
    errors = monitor / "errors.jsonl"
    snapshot_sha = sha256_file(snapshots) if snapshots.is_file() else None
    would_sha = sha256_file(would) if would.is_file() else None
    allow_sha = sha256_file(allowlist_path) if Path(allowlist_path).is_file() else None

    latest, snap_meta = snapshot_latest(snapshots, cut)
    tax_map = load_tax_map(allowlist_path)
    population, unknowns, dedup, outside, raw_count = collect_candidates(would, cut, tax_map, would_sha)
    unique_denominator = len(population) + len(unknowns)
    bound_keys, posthoc_status, posthoc_rows = posthoc_keys(posthoc_path, would)
    bound_count = None if bound_keys is None else sum(1 for p in population if (p["event_id"], p["block_hash"], p["calldata_sha256"]) in bound_keys)
    coverage_pct = (100.0 * bound_count / unique_denominator) if bound_count is not None and unique_denominator else (0.0 if bound_count == 0 and unique_denominator == 0 else None)
    if bound_keys is None or unique_denominator == 0:
        coverage_status = "UNKNOWN_PENDING"
    else:
        coverage_status = "PASS" if coverage_pct >= 70.0 else "FAIL"

    latest_remote_utc = parse_dt(snap_meta["latest_remote_utc"]) if snap_meta["latest_remote_utc"] else None
    monitor_duration_seconds = (latest_remote_utc - START).total_seconds() if latest_remote_utc else None
    monitor_duration_status = "UNKNOWN" if monitor_duration_seconds is None else ("PASS" if latest_remote_utc >= CUTOFF else "LOWER_BOUND")
    if latest is None:
        observed_utc = None
        window_elapsed = None
        collector_receipt_elapsed = None
        boundary = "WINDOW_BOUNDARY_UNKNOWN"
        gap = WINDOW_SECONDS
        snap_state = {}
        latest_line = None
    else:
        wall, collector_receipt_elapsed, snap_state, latest_line = latest
        observed_utc = wall.isoformat()
        window_elapsed = (wall - START).total_seconds()
        gap = max(0.0, WINDOW_SECONDS - window_elapsed)
        boundary = "STRICT_6H_REACHED" if window_elapsed >= WINDOW_SECONDS else "LOWER_BOUND"

    counts = snap_state.get("counts") or {}
    keys = ("node_events", "node_discovery_rows", "node_truncated", "node_deadline_hit", "node_quote_point_cap_hit", "node_touched_pool_cap_hit", "node_candidates_found", "node_cycles_tax_blocked", "node_would_send_research_only")
    selected_counts = {key: safe_count(counts, key) for key in keys}
    node_events = selected_counts["node_events"]
    discovery_rows = selected_counts["node_discovery_rows"]
    truncated = selected_counts["node_truncated"]
    trunc_event_pct = 100.0 * truncated / node_events if truncated is not None and node_events else None
    trunc_discovery_pct = 100.0 * truncated / discovery_rows if truncated is not None and discovery_rows else None

    known_sums = {}
    complete_totals = {}
    for source_field in FINANCIAL_FIELDS:
        out_field = "model_" + source_field + "_known_sum"
        values = [int(p["model_" + source_field]) for p in population if p["model_" + source_field] is not None]
        known_sums[out_field] = str(sum(values)) if values else None
        if population and len(values) == len(population) and not unknowns:
            complete_totals["model_" + source_field + "_complete_total"] = str(sum(values))
        else:
            complete_totals["model_" + source_field + "_complete_total"] = None
    missing_financial = sum(1 for p in population if any(f in p["missing_fields"] for f in FINANCIAL_FIELDS))
    missing_submit = sum(1 for p in population if "submit_attempts" in p["missing_fields"] or "broadcast_count" in p["missing_fields"])
    tax_positive = sum(1 for p in population if p["tax_screen_positive"] is True)
    positive_net = sum(1 for p in population if p["is_positive_net"] is True)
    same_event_intersection = sum(1 for p in population if p["tax_screen_positive"] is True and p["is_positive_net"] is True)
    all_financial_complete = bool(population) and missing_financial == 0 and not unknowns
    known_net_values = [int(p["model_estimated_net_profit_wei"]) for p in population if p["model_estimated_net_profit_wei"] is not None]
    net_complete_total = sum(known_net_values) if all_financial_complete and len(known_net_values) == len(population) else None
    financial_gate = "UNKNOWN" if not all_financial_complete else ("PASS" if net_complete_total > 0 else "FAIL")
    duration_gate = monitor_duration_status == "PASS" and boundary == "STRICT_6H_REACHED"
    same_event_gate = same_event_intersection >= 3
    trunc_gate = trunc_discovery_pct is not None and trunc_discovery_pct < 50.0
    submit_values_known = not unknowns and bool(population) and missing_submit == 0
    submit_total = sum(p["submit_attempts"] or 0 for p in population if p["submit_attempts"] is not None)
    broadcast_total = sum(p["broadcast_count"] or 0 for p in population if p["broadcast_count"] is not None)
    submit_status = "UNKNOWN" if not submit_values_known else ("PASS" if submit_total == 0 and broadcast_total == 0 else "FAIL")
    criteria_pass = all((duration_gate, same_event_gate, financial_gate == "PASS", trunc_gate, submit_status == "PASS", coverage_status == "PASS"))
    verdict = "PASS_RESEARCH_ONLY" if criteria_pass else "UNKNOWN_OR_FAIL_RESEARCH_ONLY"

    report = {
        "report_metadata": {
            "task": "T513", "mode": mode, "generated_utc": now.isoformat(),
            "start_utc": START_TEXT, "cutoff_utc": CUTOFF_TEXT,
            "exact_window_seconds": WINDOW_SECONDS,
            "observed_latest_in_window_utc": observed_utc,
            "observed_window_seconds": window_elapsed,
            "collector_receipt_elapsed_seconds": collector_receipt_elapsed,
            "monitoring_duration_latest_remote_utc": snap_meta["latest_remote_utc"],
            "monitoring_duration_seconds": monitor_duration_seconds,
            "monitoring_duration_status": monitor_duration_status,
            "count_snapshot_boundary_gap_seconds": gap,
            "count_snapshot_boundary_status": boundary,
            "boundary_gap_seconds": gap,
            "window_boundary_status": boundary,
            "is_6h_completed": bool(duration_gate),
            "snapshot_sampling_interval": "UNKNOWN",
            "snapshot_counter_semantics": "LOWER_BOUND; per-snapshot counters are collected after the remote UTC timestamp",
            "remote_utc_is_window_clock": True,
            "receipt_elapsed_is_diagnostic_only": True,
            "snapshot_rows_read": snap_meta["total_rows"], "snapshot_bad_or_conflicting": snap_meta["bad_or_conflicting"],
            "pre_start_dropped_snapshots": snap_meta["pre_start_dropped"], "post_cutoff_dropped_snapshots": snap_meta["post_cutoff_dropped"],
            "latest_snapshot_source_line": latest_line,
        },
        "input_sources": {
            "snapshots": {"path": str(snapshots), "sha256": snapshot_sha, "bytes": snapshots.stat().st_size if snapshots.is_file() else None},
            "would": {"path": str(would), "sha256": would_sha, "bytes": would.stat().st_size if would.is_file() else None},
            "errors": {"path": str(errors), "sha256": sha256_file(errors) if errors.is_file() else None},
            "tax_allowlist": {"path": str(allowlist_path), "sha256": allow_sha},
            "posthoc": {"path": str(posthoc_path) if posthoc_path else None, "row_count": posthoc_rows, "source_status": posthoc_status},
        },
        "events_and_discovery_denominators": {
            "denominator_1_all_node_events": node_events,
            "denominator_2_true_discovery_rows": discovery_rows,
            "node_truncated_count": truncated,
            "truncation_rate": {
                "basis_discovery_rows": {"numerator": truncated, "denominator": discovery_rows, "rate_percent": trunc_discovery_pct, "is_gate_basis": True},
                "basis_all_node_events": {"numerator": truncated, "denominator": node_events, "rate_percent": trunc_event_pct, "is_gate_basis": False},
            },
        },
        "population_and_financial_recount": {
            "raw_would_send_in_window_count": raw_count,
            "population_unique_count": len(population), "unknown_rows_count": len(unknowns),
            "conservative_population_denominator": unique_denominator,
            "outside_window_count": outside, "dedup_events_count": len(dedup),
            "tax_screen_positive_count": tax_positive,
            "posthoc_bound_count": bound_count,
            "posthoc_coverage_percent": coverage_pct,
            "posthoc_coverage_status": coverage_status,
            "tax_screen_proofscope": "TRANSFER_SCREEN_ZERO_TAX_IS_SHADOW_OBSERVATION_ONLY_NOT_BOUND",
            **known_sums, **complete_totals,
            "known_net_sum_wei": str(sum(known_net_values)) if known_net_values else None,
            "complete_net_total_wei": str(net_complete_total) if net_complete_total is not None else None,
            "missing_financial_population_rows": missing_financial,
            "missing_submit_population_rows": missing_submit,
            "positive_net_count": positive_net,
            "same_event_tax_positive_and_net_positive_count": same_event_intersection,
            "all_model_financial_complete": all_financial_complete,
            "financial_numbers_are_model_estimates_not_realized_profit": True,
        },
        "operational_invariants": {
            "connections": snap_state.get("connections") if latest else None,
            "submit_attempts_known_sum": submit_total if submit_values_known else None,
            "broadcast_count_known_sum": broadcast_total if submit_values_known else None,
            "is_submit_zero": submit_status,
        },
        "fable_b_gate_evaluation": {
            "criterion_1_exact_21600s_boundary": {"passed": bool(duration_gate), "status": "PASS" if duration_gate else "UNKNOWN_OR_LOWER_BOUND", "observed_window_seconds": window_elapsed, "monitoring_duration_status": monitor_duration_status, "monitoring_duration_seconds": monitor_duration_seconds, "count_snapshot_gap_seconds": gap},
            "criterion_2_same_event_tax_positive_and_net_positive_gte_3": {"passed": same_event_gate, "observed": same_event_intersection, "status": "PASS" if same_event_gate else "FAIL"},
            "criterion_3_complete_model_financial_total_positive": {"passed": financial_gate == "PASS", "status": financial_gate, "complete_net_total_wei": str(net_complete_total) if net_complete_total is not None else None},
            "criterion_4_discovery_truncation_under_50pct": {"passed": bool(trunc_gate), "status": "PASS" if trunc_gate else "UNKNOWN_OR_FAIL", "discovery_percent": trunc_discovery_pct, "all_node_events_reference_percent": trunc_event_pct},
            "criterion_5_submit_broadcast_zero_observed": {"passed": submit_status == "PASS", "status": submit_status},
            "criterion_6_independent_posthoc_bound_coverage_gte_70pct": {"passed": coverage_status == "PASS", "status": coverage_status, "coverage_percent": coverage_pct},
            "overall_fable_b_qualified": bool(criteria_pass), "verdict_summary": verdict,
            "production_admission": "NEVER_FROM_THIS_REPORT",
        },
        "unknown_snapshot_rows": snap_meta["unknowns"],
        "snapshot_time_domain_diagnostics": {
            "latest_remote_utc": snap_meta["latest_remote_utc"],
            "latest_post_cutoff_utc": snap_meta["latest_post_cutoff_utc"],
            "latest_window_collector_receipt_elapsed_s": snap_meta["latest_collector_receipt_elapsed_s"],
            "sampling_interval": snap_meta["sampling_interval"],
            "counter_boundary_semantics": snap_meta["counter_boundary_semantics"],
        },
    }
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    write_exclusive(out / "POPULATION.jsonl", "".join(json.dumps(x, ensure_ascii=False, sort_keys=True) + "\n" for x in population))
    write_exclusive(out / "UNKNOWN-ROWS.jsonl", "".join(json.dumps(x, ensure_ascii=False, sort_keys=True) + "\n" for x in unknowns))
    write_exclusive(out / "DEDUP-EVIDENCE.jsonl", "".join(json.dumps(x, ensure_ascii=False, sort_keys=True) + "\n" for x in dedup))
    write_json_exclusive(out / "REPORT.json", report)
    summary = (
        f"# T513 {mode} 六小时汇总\n\n"
        f"- 边界：{boundary}；严格观测时长：{monitor_duration_seconds if monitor_duration_seconds is not None else 'UNKNOWN'} 秒；真实缺口：{gap} 秒。\n"
        f"- 人口：unique={len(population)}，UNKNOWN rows={len(unknowns)}，保守分母={unique_denominator}。\n"
        f"- 截断：discovery rows={trunc_discovery_pct}%；all node events={trunc_event_pct}%（后者仅参考，不稀释前者）。\n"
        f"- 税筛阳性={tax_positive}（仅影子观察）；独立 POSTHOC BOUND={bound_count if bound_count is not None else 'UNKNOWN'}，coverage={coverage_pct if coverage_pct is not None else 'UNKNOWN'}，状态={coverage_status}。\n"
        f"- 同事件零税且模型净额正交集={same_event_intersection}；财务完整正净额判据={financial_gate}；submit/broadcast零={submit_status}。\n"
        f"- 所有金额为模型估算，非已实现收益；此报告永不构成生产准入。\n"
        f"- 源 SHA256：snapshots={snapshot_sha}；would={would_sha}；allowlist={allow_sha}。\n"
    )
    write_exclusive(out / "REPORT.md", summary)
    names = ["POPULATION.jsonl", "UNKNOWN-ROWS.jsonl", "DEDUP-EVIDENCE.jsonl", "REPORT.json", "REPORT.md"]
    index = "".join(f"{sha256_file(out / name)}  {name}\n" for name in names)
    write_exclusive(out / "SHA256SUMS", index)
    print(json.dumps({"mode": mode, "out_dir": str(out), "population": len(population), "unknown": len(unknowns), "boundary": boundary, "coverage": coverage_status, "verdict": verdict}, sort_keys=True))
    return report


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=("partial", "cutoff"), required=True)
    parser.add_argument("--monitor-dir", required=True)
    parser.add_argument("--allowlist", required=True)
    parser.add_argument("--out-dir", required=True)
    parser.add_argument("--posthoc")
    args = parser.parse_args()
    analyze(args.mode, args.monitor_dir, args.allowlist, args.out_dir, args.posthoc)


if __name__ == "__main__":
    main()
