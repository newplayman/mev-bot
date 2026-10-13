#!/usr/bin/env python3
"""Offline incremental collector and pair audit verifier for C112 S0.

Strictly offline, read-only, deterministic, bounded memory (<300MiB RSS).
Enforces fail-closed validation, UNKNOWN auditing, and atomic ledger outputs.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import resource
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

# Domain constants
LIQUIDATE_TOPIC = "0xa4946ede45d0c6f06a0f5ce92c9ad3b4751452d2fe0e25010783bcab57a67e41".lower()
BASE_MORPHO_BLUE = "0xbbbbbbbbbbc5e90e3b3af64bdaf62c37eeffcb".lower()
BORROW_TOKENS = {"usdc", "weth", "eurc", "cbbtc"}
ALLOWED_ORACLES = {"chainlink", "morpho_official_adapter", "morpho_chainlink_v2"}
DUMMY_TO_ADDRESS = "0x0000000000000000000000000000000000000001".lower()

# Approved collateral registry criteria (vetted 30 markets)
EXPECTED_REGISTRY_SHA256 = "588bb46c7e2753fb73f7804b497aa29460f18c0ec52deef4899fde15726c17c6"
EXPECTED_APPROVED_MARKETS_COUNT = 30

MARKET_ID_RE = re.compile(r"^0x[0-9a-fA-F]{64}$")
ADDRESS_RE = re.compile(r"^0x[0-9a-fA-F]{40}$")
RAW_UINT_RE = re.compile(r"^[0-9]+$")
HEX_DATA_RE = re.compile(r"^0x(?:[0-9a-fA-F]{2})*$")

KNOWN_GAP_START = 52526188
KNOWN_GAP_END = 52551025
CALM_WINDOW_SECONDS = 60
CALM_BURST_LIMIT = 3
FULL_DAY_MIN_SECONDS = 86400
MAX_RSS_BYTES = 300 * 1024 * 1024  # 300 MiB
EMPTY_SHA256 = "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"


def sha256_file(path: Path) -> str:
    if not path.is_file():
        return "UNKNOWN_MISSING_FILE"
    h = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()


def compute_prefix_hash(path: Path, offset: int) -> str:
    """Compute sha256 of the file prefix [0:offset]."""
    if not path.is_file() or offset <= 0:
        return EMPTY_SHA256
    h = hashlib.sha256()
    with path.open("rb") as f:
        remaining = offset
        while remaining > 0:
            chunk = f.read(min(65536, remaining))
            if not chunk:
                break
            h.update(chunk)
            remaining -= len(chunk)
    return h.hexdigest()


def check_rss(max_bytes: int = MAX_RSS_BYTES) -> int:
    """Return current RSS in bytes, raise MemoryError if exceeded."""
    rss = 0
    if sys.platform == "darwin":
        # macOS ru_maxrss is bytes
        rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    else:
        # Linux ru_maxrss is KiB
        rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * 1024
    if rss > max_bytes:
        raise MemoryError(f"RSS exceeded budget: {rss} > {max_bytes} bytes")
    return rss


def atomic_write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.tmp.{os.getpid()}")
    with tmp.open("w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, sort_keys=True)
        f.write("\n")
        f.flush()
        os.fsync(f.fileno())
    tmp.replace(path)


def atomic_append_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    if not rows:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, sort_keys=True, separators=(",", ":")) + "\n")
        f.flush()
        os.fsync(f.fileno())


def load_offset_state(state_file: Path, file_path: Path) -> dict[str, Any]:
    """Load incremental offset state with stable prefix-hash validation."""
    if not state_file.is_file():
        init_prefix = compute_prefix_hash(file_path, 0)
        return {
            "offset": 0,
            "line_no": 0,
            "source_version": init_prefix,
            "prefix_hash": init_prefix,
            "source_file": str(file_path),
            "processed_records": 0,
            "unknown_records": 0,
            "cumulative_records": 0,
            "cumulative_valid": 0,
            "cumulative_unknown": 0,
            "status": "INITIALIZED",
        }
    try:
        content = state_file.read_text(encoding="utf-8")
        data = json.loads(content)
        recorded_offset = int(data.get("offset", 0))
        recorded_prefix = data.get("prefix_hash") or data.get("source_version", EMPTY_SHA256)

        if not file_path.is_file():
            return {
                **data,
                "status": "MISSING_SOURCE_FILE",
                "reason": f"Source file does not exist: {file_path}",
            }

        file_size = file_path.stat().st_size
        if file_size < recorded_offset:
            # File was truncated! Fail-closed, preserve evidence
            return {
                **data,
                "status": "INVALIDATED_FILE_TRUNCATED",
                "reason": f"Current file size {file_size} < recorded offset {recorded_offset}",
            }

        # Check prefix hash to detect replacement / reorg while permitting append
        current_prefix = compute_prefix_hash(file_path, recorded_offset)
        if recorded_offset > 0 and current_prefix != recorded_prefix:
            return {
                **data,
                "status": "INVALIDATED_PREFIX_HASH_MISMATCH",
                "reason": f"Recorded prefix hash {recorded_prefix} != current prefix hash {current_prefix}",
            }

        return data
    except Exception as exc:
        empty_prefix = compute_prefix_hash(file_path, 0)
        return {
            "offset": 0,
            "line_no": 0,
            "source_version": empty_prefix,
            "prefix_hash": empty_prefix,
            "source_file": str(file_path),
            "status": "CORRUPT_STATE_RESET_BLOCKED",
            "reason": str(exc),
            "processed_records": 0,
            "unknown_records": 0,
            "cumulative_records": 0,
            "cumulative_valid": 0,
            "cumulative_unknown": 0,
        }


def read_incremental_jsonl(
    path: Path,
    current_offset: int,
    base_line_no: int,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], int, int]:
    """Read full lines from current_offset.
    Returns (valid_rows, invalid_or_partial_rows, new_offset, new_line_no).
    Preserves corrupted / partial lines as evidence marked UNKNOWN.
    Crucial: Unfinished trailing partial line at EOF does NOT advance offset.
    """
    if not path.is_file():
        return [], [], current_offset, base_line_no

    valid_rows: list[dict[str, Any]] = []
    evidence_rows: list[dict[str, Any]] = []
    file_size = path.stat().st_size

    if file_size < current_offset:
        evidence_rows.append({
            "status": "UNKNOWN_TRUNCATED_SOURCE",
            "byte_offset": current_offset,
            "file_size": file_size,
            "recorded_at_utc": datetime.now(timezone.utc).isoformat(),
        })
        return valid_rows, evidence_rows, current_offset, base_line_no

    new_offset = current_offset
    line_no = base_line_no

    with path.open("rb") as stream:
        stream.seek(current_offset)
        while True:
            line_start = stream.tell()
            line_bytes = stream.readline()
            if not line_bytes:
                # Reached clean EOF
                break

            # If the line does not end with newline, it is a trailing partial line at EOF
            if not (line_bytes.endswith(b"\n") or line_bytes.endswith(b"\r")):
                # Do NOT advance offset past partial line!
                # Keep new_offset at line_start so future append completes this line
                evidence_rows.append({
                    "status": "UNKNOWN_PARTIAL_TRAILING_LINE_AT_EOF",
                    "line_no": line_no + 1,
                    "byte_offset_start": line_start,
                    "byte_offset_end": line_start + len(line_bytes),
                    "raw_snippet": line_bytes[:200].decode("utf-8", errors="replace"),
                    "recorded_at_utc": datetime.now(timezone.utc).isoformat(),
                })
                break

            line_no += 1
            line_end = stream.tell()
            line_str = line_bytes.decode("utf-8", errors="replace").strip()
            if not line_str:
                new_offset = line_end
                continue

            try:
                row = json.loads(line_str)
                row["_byte_offset_start"] = line_start
                row["_byte_offset_end"] = line_end
                row["_line_no"] = line_no
                valid_rows.append(row)
                new_offset = line_end
            except json.JSONDecodeError as exc:
                evidence_rows.append({
                    "status": "UNKNOWN_MALFORMED_JSON_LINE",
                    "line_no": line_no,
                    "byte_offset_start": line_start,
                    "byte_offset_end": line_end,
                    "error": str(exc),
                    "raw_snippet": line_str[:200],
                    "recorded_at_utc": datetime.now(timezone.utc).isoformat(),
                })
                # For fully newline-terminated corrupt lines, advance to next line
                new_offset = line_end

    return valid_rows, evidence_rows, new_offset, line_no


def validate_position_schema(row: dict[str, Any]) -> list[str]:
    issues = []
    mid = row.get("market_id")
    if not isinstance(mid, str) or not MARKET_ID_RE.fullmatch(mid):
        issues.append("market_id must be 32-byte hex")
    borrower = row.get("borrower")
    if not isinstance(borrower, str) or not ADDRESS_RE.fullmatch(borrower):
        issues.append("borrower must be 20-byte address")
    for key in ("first_liq_block_B0", "block_timestamp"):
        v = row.get(key)
        if not isinstance(v, int) or isinstance(v, bool) or v <= 0:
            issues.append(f"{key} must be positive integer")
    hf = row.get("hf_at_b0")
    if not isinstance(hf, (int, float)) or isinstance(hf, bool) or hf < 0:
        issues.append("hf_at_b0 must be finite non-negative number")
    for key in ("borrow_assets_raw", "max_borrow_raw"):
        v = row.get(key)
        if not isinstance(v, str) or not RAW_UINT_RE.fullmatch(v):
            issues.append(f"{key} must be decimal integer string")
    if not isinstance(row.get("b0_censored"), bool):
        issues.append("b0_censored must be boolean")
    return issues


def validate_candidate_schema(row: dict[str, Any]) -> tuple[bool, list[str], dict[str, Any]]:
    """Validate candidate against schema and test real sendable completeness.
    Returns (schema_valid, issues, completeness_report).
    Enforces strict typing: gas must be positive integer, not negative, not boolean.
    """
    issues = []
    required_s0 = {
        "market_id", "borrower", "signal_block", "signal_fb_index", "nonce",
        "to", "data", "gas", "max_fee_per_gas", "max_priority_fee_per_gas", "base_fee_per_gas"
    }
    for k in sorted(required_s0 - row.keys()):
        issues.append(f"missing field {k}")

    if not isinstance(row.get("market_id"), str) or not MARKET_ID_RE.fullmatch(row.get("market_id", "")):
        issues.append("market_id must be 32-byte hex")
    if not isinstance(row.get("borrower"), str) or not ADDRESS_RE.fullmatch(row.get("borrower", "")):
        issues.append("borrower must be 20-byte address")

    # Strict gas check: gas MUST be strictly positive integer (> 0), never negative or boolean
    gas_val = row.get("gas")
    if not isinstance(gas_val, int) or isinstance(gas_val, bool) or gas_val <= 0:
        issues.append("gas must be strictly positive integer (> 0)")

    for key in ("max_fee_per_gas", "max_priority_fee_per_gas", "base_fee_per_gas"):
        v = row.get(key)
        if not isinstance(v, int) or isinstance(v, bool) or v < 0:
            issues.append(f"{key} must be non-negative integer")

    for key in ("signal_block", "signal_fb_index", "nonce"):
        v = row.get(key)
        if not isinstance(v, int) or isinstance(v, bool) or v < 0:
            issues.append(f"{key} must be non-negative integer")

    to_addr = str(row.get("to", "")).lower()
    if not ADDRESS_RE.fullmatch(to_addr):
        issues.append("to must be 20-byte address")
    data_hex = str(row.get("data", ""))
    if not HEX_DATA_RE.fullmatch(data_hex):
        issues.append("data must be hex byte string")

    # Evaluate real sendable completeness
    is_template_placeholder = (
        to_addr == DUMMY_TO_ADDRESS or
        data_hex in ("0x", "") or
        row.get("template_only") is True or
        row.get("s0_signable") is False
    )

    # Check if actual sender reconstructable from parameters (sender.py:939-956)
    mp = row.get("market_params") or {}
    route = row.get("route") or []
    seized = row.get("seized_assets")
    est_profit = row.get("est_profit_usd", row.get("min_profit"))

    calldata_rebuild_missing = []
    if not isinstance(mp, dict) or not mp:
        calldata_rebuild_missing.append("market_params")
    else:
        for req_mp in ("loan_token", "collateral_token", "oracle", "irm", "lltv"):
            if not mp.get(req_mp):
                calldata_rebuild_missing.append(f"market_params.{req_mp}")
    
    if seized is None:
        calldata_rebuild_missing.append("seized_assets")
    elif isinstance(seized, bool):
        calldata_rebuild_missing.append("seized_assets cannot be boolean")
    elif isinstance(seized, int):
        if seized <= 0:
            calldata_rebuild_missing.append("seized_assets <= 0")
    elif isinstance(seized, str) and seized.isdigit():
        if int(seized) <= 0:
            calldata_rebuild_missing.append("seized_assets <= 0")
    else:
        calldata_rebuild_missing.append("seized_assets invalid integer")

    if not isinstance(route, list) or len(route) == 0:
        calldata_rebuild_missing.append("route")
    else:
        for idx, hop in enumerate(route):
            if not isinstance(hop, dict) or "kind" not in hop or "pool" not in hop or "zero_for_one" not in hop or "min_out" not in hop:
                calldata_rebuild_missing.append(f"route[{idx}] missing fields")
            else:
                mo = hop.get("min_out")
                if isinstance(mo, bool) or not isinstance(mo, (int, str)) or int(mo) <= 0:
                    calldata_rebuild_missing.append(f"route[{idx}].min_out <= 0")

    # Economics & profit check
    unverified_economics = []
    if est_profit is None:
        unverified_economics.append("est_profit_usd_missing")
    elif isinstance(est_profit, bool) or not isinstance(est_profit, (int, float)) or est_profit <= 0:
        unverified_economics.append("est_profit_usd_non_positive")

    schema_is_valid = len(issues) == 0
    calldata_reconstructable = len(calldata_rebuild_missing) == 0 and len(unverified_economics) == 0

    completeness_report = {
        "is_template_placeholder": is_template_placeholder,
        "dummy_to": to_addr == DUMMY_TO_ADDRESS,
        "dummy_data": data_hex in ("0x", ""),
        "calldata_reconstructable": calldata_reconstructable,
        "calldata_missing_items": calldata_rebuild_missing,
        "unverified_economics": unverified_economics,
        "diagnostic_fields_present": schema_is_valid and (not is_template_placeholder) and calldata_reconstructable,
        "is_sendable_ready": False,
        "verification_status": "UNKNOWN_CALLDATA_ECONOMICS_NOT_VERIFIED",
        "sender_builder_source": "tools/base_liq/sender/sender.py:939-956 calldata_for()",
    }

    return schema_is_valid, issues, completeness_report


def load_and_verify_registry(registry_path: Path | None) -> tuple[bool, str, set[str], dict[str, Any]]:
    """Strictly loads approved collateral registry and verifies SHA588bb46c evidence.
    Returns (is_verified, status_code, approved_market_ids, metadata).
    """
    if not registry_path:
        return False, "REGISTRY_NOT_PROVIDED_UNKNOWN", set(), {"reason": "No registry path provided"}
    if not registry_path.is_file():
        return False, "REGISTRY_FILE_MISSING_UNKNOWN", set(), {"path": str(registry_path)}

    actual_sha = sha256_file(registry_path)
    if actual_sha.lower() != EXPECTED_REGISTRY_SHA256.lower():
        return False, "REGISTRY_SHA_MISMATCH_UNKNOWN", set(), {
            "expected_sha": EXPECTED_REGISTRY_SHA256,
            "actual_sha": actual_sha,
            "path": str(registry_path),
        }

    try:
        data = json.loads(registry_path.read_text(encoding="utf-8"))
        markets = data.get("markets", [])
        approved = set()
        for m in markets:
            if m.get("review_status") == "approved":
                mid = str(m.get("market_id", "")).lower()
                if MARKET_ID_RE.fullmatch(mid):
                    approved.add(mid)

        if len(approved) != EXPECTED_APPROVED_MARKETS_COUNT:
            return False, "REGISTRY_APPROVED_COUNT_MISMATCH", approved, {
                "expected_count": EXPECTED_APPROVED_MARKETS_COUNT,
                "actual_count": len(approved),
            }

        return True, "REGISTRY_VERIFIED_PASS", approved, {
            "sha256": actual_sha,
            "approved_markets_count": len(approved),
        }
    except Exception as exc:
        return False, "REGISTRY_CORRUPT_JSON_UNKNOWN", set(), {
            "error": str(exc),
            "path": str(registry_path),
        }


def analyze_calm_windows(
    morpho_events: list[dict[str, Any]],
    gaps: list[dict[str, Any]],
    coverage_start_timestamp: int | None,
    coverage_end_timestamp: int | None,
    head_fresh: bool = True,
) -> dict[str, Any]:
    """Evaluate calm day and 60-second sliding window under P7 MorphoCrashGate.
    P7 definition: strictly > 3 Liquidate events within any 60s window triggers burst/pause.
    Requires genuine on-chain block timestamps; observed_at cannot substitute.
    Full day calm requires >= 86400s continuous gap-free fresh coverage.
    """
    has_unbackfilled_gaps = any(g.get("status") == "UNBACKFILLED_GAP" for g in gaps)
    unbackfilled_blocks = sum(g.get("missing_blocks", 0) for g in gaps if g.get("status") == "UNBACKFILLED_GAP")

    # Filter liquidations by topic0
    liq_events = []
    missing_onchain_timestamp = 0
    for ev in morpho_events:
        t0 = str(ev.get("topic0", "")).lower()
        if t0 == LIQUIDATE_TOPIC:
            # Must strictly use on-chain timestamp, not observed_at
            ts = ev.get("block_timestamp", ev.get("timestamp"))
            if isinstance(ts, (int, float)) and not isinstance(ts, bool):
                liq_events.append({"event": ev, "timestamp": float(ts)})
            else:
                missing_onchain_timestamp += 1

    # Sliding 60s window calculation
    liq_events.sort(key=lambda x: x["timestamp"])
    burst_triggered = False
    max_60s_count = 0
    n = len(liq_events)
    left = 0
    for right in range(n):
        while left < right and (liq_events[right]["timestamp"] - liq_events[left]["timestamp"]) > CALM_WINDOW_SECONDS:
            left += 1
        window_count = right - left + 1
        if window_count > max_60s_count:
            max_60s_count = window_count
        if window_count > CALM_BURST_LIMIT:
            burst_triggered = True

    span_seconds = 0
    if coverage_start_timestamp and coverage_end_timestamp and (coverage_end_timestamp >= coverage_start_timestamp):
        span_seconds = coverage_end_timestamp - coverage_start_timestamp

    # Determine status
    if has_unbackfilled_gaps:
        calm_day_status = "UNKNOWN_DUE_TO_UNBACKFILLED_GAP"
        calm_window_status = "BURST_TRIGGERED" if burst_triggered else "CALM_WINDOW_OK"
    elif span_seconds < FULL_DAY_MIN_SECONDS:
        # Small window fixture or incomplete day: calm-window only, full day is UNKNOWN
        calm_day_status = "UNKNOWN_INSUFFICIENT_COVERAGE_SPAN"
        calm_window_status = "BURST_TRIGGERED" if burst_triggered else "CALM_WINDOW_OK"
    else:
        calm_window_status = "BURST_TRIGGERED" if burst_triggered else "CALM_WINDOW_OK"
        calm_day_status = "CALM_DAY_PASS" if (not burst_triggered and head_fresh) else ("BURST_TRIGGERED" if burst_triggered else "UNKNOWN")

    if calm_day_status == "CALM_DAY_PASS":
        calm_day_status = "UNKNOWN_CONTINUOUS_COVERAGE_NOT_VERIFIED"
    if missing_onchain_timestamp:
        calm_window_status = "UNKNOWN_MISSING_ONCHAIN_TIMESTAMP"

    return {
        "total_liquidations_observed": len(liq_events) + missing_onchain_timestamp,
        "valid_timestamped_liquidations": len(liq_events),
        "missing_onchain_timestamp_count": missing_onchain_timestamp,
        "max_liquidations_in_60s_window": max_60s_count,
        "burst_limit_threshold": CALM_BURST_LIMIT,
        "burst_triggered": burst_triggered,
        "has_unbackfilled_gaps": has_unbackfilled_gaps,
        "unbackfilled_missing_blocks": unbackfilled_blocks,
        "coverage_span_seconds": span_seconds,
        "full_day_required_seconds": FULL_DAY_MIN_SECONDS,
        "calm_window_status": calm_window_status,
        "calm_day_status": calm_day_status,
        "calm_criterion": "P7 MorphoCrashGate: Liquidate events in 60s window > 3 triggers burst (crash_gate.py:24-25)",
        "explanation": (
            "Cannot assert full calm-day coverage when unbackfilled gap exists or duration < 86400s. "
            "observed_at cannot substitute for genuine block timestamps."
        ),
    }


def match_pair_exact(
    candidate: dict[str, Any],
    actual_liquidation: dict[str, Any],
    morpho_event: dict[str, Any] | None,
) -> dict[str, Any]:
    """Pairwise exact matching by market_id + borrower + B0 / block.
    Outputs verified and unverified fields, competitor priority fee / L1 gas calculations.
    Fails closed: Any mismatched key (e.g. wrong tx_hash or timing violation) sets pair_match_pass = False.
    """
    cand_mid = str(candidate.get("market_id", "")).lower()
    cand_borrower = str(candidate.get("borrower", "")).lower()
    cand_b0 = int(candidate.get("signal_block", candidate.get("first_liq_block_B0", 0)))
    cand_fb = candidate.get("signal_fb_index")

    act_mid = str(actual_liquidation.get("market_id", "")).lower()
    act_borrower = str(actual_liquidation.get("borrower", "")).lower()
    act_b0 = int(actual_liquidation.get("first_liq_block_B0", actual_liquidation.get("block", 0)))
    act_block = int(actual_liquidation.get("block", 0))
    act_tx_hash = actual_liquidation.get("tx_hash")

    verified_fields = {}
    unverified_fields = {}

    # Exact match on market_id and borrower
    mid_match = (cand_mid == act_mid) and bool(cand_mid)
    borrower_match = (cand_borrower == act_borrower) and bool(cand_borrower)
    b0_match = (cand_b0 == act_b0) or (cand_b0 == act_block)

    if mid_match:
        verified_fields["market_id"] = cand_mid
    else:
        unverified_fields["market_id"] = {"candidate": cand_mid, "actual": act_mid}

    if borrower_match:
        verified_fields["borrower"] = cand_borrower
    else:
        unverified_fields["borrower"] = {"candidate": cand_borrower, "actual": act_borrower}

    if b0_match:
        verified_fields["block_or_b0"] = cand_b0
    else:
        unverified_fields["block_or_b0"] = {"candidate_b0": cand_b0, "actual_b0": act_b0, "actual_block": act_block}

    # Timing causality check: candidate signal cannot arrive later than actual event block
    timing_pass = (cand_b0 <= act_block) if (cand_b0 > 0 and act_block > 0) else False
    if timing_pass:
        verified_fields["timing_causality"] = {"candidate_block": cand_b0, "actual_block": act_block}
    else:
        unverified_fields["timing_causality"] = {
            "status": "INVALID_TIMING_ORDER_OR_LATE_CANDIDATE",
            "candidate_block": cand_b0,
            "actual_block": act_block,
        }

    # Flashblock index
    unverified_fields["competitor_fb_index"] = "UNKNOWN_NO_FLASHBLOCK_FEED_IN_OFFLINE_RECORD"

    # Actual competitor fees
    competitor_fees: dict[str, Any] = {
        "gross_estimate_usd": actual_liquidation.get("gross_estimate_usd"),
        "net_estimate_usd": actual_liquidation.get("net_estimate_usd"),
        "is_estimate_only": True,
        "actual_priority_fee_wei": "UNKNOWN",
        "actual_l1_fee_wei": "UNKNOWN",
        "actual_gas_used": "UNKNOWN",
    }

    tx_hash_match = True
    receipt_evidence_complete = False

    if morpho_event:
        m_tx = str(morpho_event.get("tx_hash", "")).lower()
        a_tx = str(act_tx_hash or "").lower()
        if not a_tx or not m_tx or (a_tx != m_tx):
            # WRONG TX HASH: Strictly INVALID! Must fail match!
            tx_hash_match = False
            unverified_fields["tx_hash"] = {
                "actual_liq_tx": act_tx_hash,
                "morpho_tx": m_tx,
                "status": "INVALID_TX_HASH_MISMATCH",
            }
        else:
            verified_fields["tx_hash"] = act_tx_hash
            verified_fields["block_hash"] = morpho_event.get("block_hash")
            verified_fields["receipt_method"] = morpho_event.get("receipt_method")
            gu = morpho_event.get("gas_used")
            egp = morpho_event.get("effective_gas_price")
            l1f = morpho_event.get("l1_fee")
            base_fee = morpho_event.get("base_fee_per_gas", morpho_event.get("base_fee"))
            log_idx = morpho_event.get("log_index")

            if gu is not None:
                competitor_fees["actual_gas_used"] = gu
                verified_fields["gas_used"] = gu
            if l1f is not None:
                competitor_fees["actual_l1_fee_wei"] = l1f
                verified_fields["l1_fee"] = l1f
            if egp is not None:
                competitor_fees["effective_gas_price_wei"] = egp
                verified_fields["effective_gas_price"] = egp

            if log_idx is not None:
                verified_fields["log_index"] = log_idx
            else:
                unverified_fields["log_index"] = "UNKNOWN_MISSING_LOG_INDEX"

            if egp is not None and base_fee is not None:
                actual_prio = egp - base_fee
                competitor_fees["actual_priority_fee_wei"] = actual_prio
                competitor_fees["is_estimate_only"] = False
                verified_fields["priority_fee_wei"] = actual_prio
            else:
                unverified_fields["block_base_fee"] = "UNKNOWN_MISSING_IN_MORPHO_EVENTS_LOG"
                competitor_fees["actual_priority_fee_wei"] = "UNKNOWN_REQUIRES_BLOCK_BASE_FEE"

            receipt_evidence_complete = (
                log_idx is not None and
                competitor_fees["actual_priority_fee_wei"] not in ("UNKNOWN", "UNKNOWN_REQUIRES_BLOCK_BASE_FEE")
            )
    else:
        unverified_fields["morpho_event_receipt"] = "UNKNOWN_NO_MATCHING_MORPHO_EVENT_OR_LOG"

    # Strict pair matching pass criteria
    pair_match_pass = (
        mid_match and
        borrower_match and
        b0_match and
        timing_pass and
        tx_hash_match
    )

    return {
        "pair_match_pass": pair_match_pass,
        "market_id": cand_mid,
        "borrower": cand_borrower,
        "signal_block": cand_b0,
        "signal_fb_index": cand_fb,
        "actual_competitor_block": act_block,
        "actual_competitor_tx_index": actual_liquidation.get("tx_index"),
        "actual_competitor_tx_hash": act_tx_hash,
        "verified_fields": verified_fields,
        "unverified_fields": unverified_fields,
        "competitor_fees": competitor_fees,
        "receipt_evidence_complete": receipt_evidence_complete,
    }


def generate_need_rpc_evidence_checklist() -> dict[str, Any]:
    return {
        "policy": "FAIL_CLOSED_NO_LIVE_RPC_RUN",
        "remaining_s1_rpc_budget_impact": 0,
        "suggested_max_requests": 20,
        "suggested_rate_limit": "<= 1 rps",
        "forbidden_endpoints": ["key2 (CU forbidden)", "429 backoff 600s"],
        "required_rpc_evidence": [
            {
                "field": "block.baseFeePerGas",
                "purpose": "Compute competitor actual priority fee = effectiveGasPrice - baseFee",
                "method": "eth_getBlockByNumber",
                "params": ["<hex_block_number>", False],
                "cacheable": True,
            },
            {
                "field": "transactionReceipt.logs[].logIndex",
                "purpose": "Unique log identity and confirm exact Liquidate topic index within tx",
                "method": "eth_getTransactionReceipt",
                "params": ["<tx_hash>"],
                "cacheable": True,
            },
            {
                "field": "flashblock_index",
                "purpose": "Verify competitor sub-block arrival frame index vs our signal frame index",
                "method": "Flashblocks WS (historical block frames if archived) or UNKNOWN fallback",
                "params": ["<block_number>"],
                "cacheable": True,
            },
        ],
    }


def run_audit(
    run_7d_dir: Path,
    candidates_path: Path | None,
    registry_path: Path | None,
    output_ledger_dir: Path,
    state_file: Path | None = None,
) -> dict[str, Any]:
    check_rss()
    out_dir = run_7d_dir / "out"
    runtime_dir = run_7d_dir / "runtime"

    positions_file = out_dir / "positions_liq.jsonl"
    liquidations_file = out_dir / "liquidations.jsonl"
    morpho_events_file = out_dir / "morpho_events.jsonl"
    gaps_file = out_dir / "gaps.jsonl"
    cursor_file = runtime_dir / "cursor.json"
    heartbeat_file = runtime_dir / "heartbeat.json"
    gate_file = runtime_dir / "gate.json"

    # 1. Compute input SHAs & metadata
    shas = {
        "positions_liq": sha256_file(positions_file),
        "liquidations": sha256_file(liquidations_file),
        "morpho_events": sha256_file(morpho_events_file),
        "gaps": sha256_file(gaps_file),
        "cursor": sha256_file(cursor_file),
        "heartbeat": sha256_file(heartbeat_file),
        "gate": sha256_file(gate_file),
    }
    if candidates_path:
        shas["candidates"] = sha256_file(candidates_path)
    if registry_path:
        shas["registry"] = sha256_file(registry_path)

    # 2. Approved Registry check
    reg_verified, reg_status, approved_mids, reg_meta = load_and_verify_registry(registry_path)

    # 3. Incremental state handling for positions_liq.jsonl
    state_path = state_file or (output_ledger_dir / "positions_offset_state.json")
    state = load_offset_state(state_path, positions_file)

    # Fail-closed check on state status
    state_is_blocked = state.get("status") in (
        "CORRUPT_STATE_RESET_BLOCKED",
        "INVALIDATED_PREFIX_HASH_MISMATCH",
        "INVALIDATED_FILE_TRUNCATED",
        "MISSING_SOURCE_FILE",
    )

    valid_pos: list[dict[str, Any]] = []
    invalid_pos: list[dict[str, Any]] = []
    new_offset = state.get("offset", 0)
    new_line = state.get("line_no", 0)

    if not state_is_blocked:
        valid_pos, invalid_pos, new_offset, new_line = read_incremental_jsonl(
            positions_file,
            state.get("offset", 0),
            state.get("line_no", 0),
        )

    # Validate schema of positions delta
    schema_failures = []
    gap_contamination_rows = []
    approved_market_positions = []

    for p in valid_pos:
        issues = validate_position_schema(p)
        if issues:
            schema_failures.append({"row": p, "issues": issues})
        b0 = p.get("first_liq_block_B0", 0)
        if KNOWN_GAP_START <= b0 <= KNOWN_GAP_END:
            gap_contamination_rows.append(p)
        if str(p.get("market_id", "")).lower() in approved_mids:
            approved_market_positions.append(p)

    # Update state metrics (preserving cumulative counts on EOF restarts)
    delta_valid_count = len(valid_pos)
    delta_unknown_count = len(invalid_pos)
    cumulative_records = state.get("cumulative_records", 0) + delta_valid_count + delta_unknown_count
    cumulative_valid = state.get("cumulative_valid", 0) + delta_valid_count
    cumulative_unknown = state.get("cumulative_unknown", 0) + delta_unknown_count

    if not state_is_blocked:
        state["offset"] = new_offset
        state["line_no"] = new_line
        new_prefix = compute_prefix_hash(positions_file, new_offset)
        state["prefix_hash"] = new_prefix
        state["source_version"] = new_prefix
        state["processed_records"] = state.get("processed_records", 0) + delta_valid_count
        state["unknown_records"] = state.get("unknown_records", 0) + delta_unknown_count
        state["cumulative_records"] = cumulative_records
        state["cumulative_valid"] = cumulative_valid
        state["cumulative_unknown"] = cumulative_unknown
        state["status"] = "OK"

    # 4. Read liquidations & gaps with UNKNOWN preservation
    liquidations = []
    liquidations_unknown = 0
    if liquidations_file.is_file():
        with liquidations_file.open("r", encoding="utf-8", errors="replace") as f:
            for line in f:
                stripped = line.strip()
                if stripped:
                    try:
                        liquidations.append(json.loads(stripped))
                    except Exception:
                        liquidations_unknown += 1

    gaps = []
    gaps_unknown = 0
    if gaps_file.is_file():
        with gaps_file.open("r", encoding="utf-8", errors="replace") as f:
            for line in f:
                stripped = line.strip()
                if stripped:
                    try:
                        gaps.append(json.loads(stripped))
                    except Exception:
                        gaps_unknown += 1

    # Read morpho events with LIQUIDATE_TOPIC filtering
    liquidate_morpho_events: list[dict[str, Any]] = []
    total_morpho_events_count = 0
    morpho_unknown_lines = 0
    if morpho_events_file.is_file():
        with morpho_events_file.open("r", encoding="utf-8", errors="replace") as f:
            for line in f:
                stripped = line.strip()
                if stripped:
                    total_morpho_events_count += 1
                    try:
                        ev = json.loads(stripped)
                        if str(ev.get("topic0", "")).lower() == LIQUIDATE_TOPIC:
                            liquidate_morpho_events.append(ev)
                    except Exception:
                        morpho_unknown_lines += 1

    # Calm window evaluation
    cursor_data = {}
    if cursor_file.is_file():
        try:
            cursor_data = json.loads(cursor_file.read_text(encoding="utf-8"))
        except Exception:
            pass
    heartbeat_data = {}
    if heartbeat_file.is_file():
        try:
            heartbeat_data = json.loads(heartbeat_file.read_text(encoding="utf-8"))
        except Exception:
            pass

    head_fresh = heartbeat_data.get("data_fresh", True)
    # Extract timestamps from cursor or positions
    start_ts = cursor_data.get("window_start_timestamp")
    end_ts = cursor_data.get("window_end_timestamp")
    if not start_ts or not end_ts:
        # Check positions for span
        valid_ts = [p.get("block_timestamp") for p in valid_pos if isinstance(p.get("block_timestamp"), int)]
        if valid_ts:
            start_ts = min(valid_ts)
            end_ts = max(valid_ts)

    calm_report = analyze_calm_windows(
        morpho_events=liquidate_morpho_events,
        gaps=gaps,
        coverage_start_timestamp=start_ts,
        coverage_end_timestamp=end_ts,
        head_fresh=head_fresh,
    )

    # 5. Process Candidates & Pairwise Deduplication
    candidate_rows: list[dict[str, Any]] = []
    distinct_candidates: list[dict[str, Any]] = []
    duplicate_candidates: list[dict[str, Any]] = []
    candidates_available = False
    candidates_note = "candidates source file not provided or not present"
    candidate_unknown_count = 0

    if candidates_path and candidates_path.is_file():
        candidates_available = True
        candidates_note = f"candidates file analyzed: {candidates_path}"
        seen_cand_ids = set()
        with candidates_path.open("r", encoding="utf-8", errors="replace") as f:
            for idx, line in enumerate(f):
                stripped = line.strip()
                if stripped:
                    try:
                        cand = json.loads(stripped)
                        candidate_rows.append(cand)
                        # Distinct candidate identity: market_id + borrower + signal_block + nonce + to + data
                        cand_id = (
                            str(cand.get("market_id", "")).lower(),
                            str(cand.get("borrower", "")).lower(),
                            cand.get("signal_block"),
                            cand.get("nonce"),
                            str(cand.get("to", "")).lower(),
                            str(cand.get("data", "")),
                        )
                        if cand_id in seen_cand_ids:
                            duplicate_candidates.append(cand)
                        else:
                            seen_cand_ids.add(cand_id)
                            distinct_candidates.append(cand)
                    except Exception as exc:
                        candidate_unknown_count += 1
    else:
        candidates_note = "candidates source UNKNOWN (production earlier snapshot was 0 rows, path /home/ubuntu/base/c112/s0/candidates.jsonl)"

    # Deduplicate actual liquidations
    distinct_actuals: list[dict[str, Any]] = []
    seen_act_ids = set()
    for act in liquidations:
        act_id = (
            str(act.get("market_id", "")).lower(),
            str(act.get("borrower", "")).lower(),
            act.get("first_liq_block_B0", act.get("block")),
            str(act.get("tx_hash", "")).lower(),
        )
        if act_id not in seen_act_ids:
            seen_act_ids.add(act_id)
            distinct_actuals.append(act)

    # Validate distinct candidates
    evaluated_candidates = []
    candidate_schema_valid_count = 0
    candidate_sendable_ready_count = 0

    for cand in distinct_candidates:
        is_schema_valid, c_issues, comp_rep = validate_candidate_schema(cand)
        cand_mid = str(cand.get("market_id", "")).lower()

        # Check registry approval
        if not reg_verified:
            reg_status_cand = f"UNVERIFIED_{reg_status}"
            is_approved = False
        else:
            is_approved = cand_mid in approved_mids
            reg_status_cand = "APPROVED" if is_approved else "NOT_APPROVED"

        if is_schema_valid:
            candidate_schema_valid_count += 1

        is_sendable = is_schema_valid and is_approved and comp_rep["is_sendable_ready"]
        if is_sendable:
            candidate_sendable_ready_count += 1

        evaluated_candidates.append({
            "candidate": cand,
            "schema_valid": is_schema_valid,
            "schema_issues": c_issues,
            "completeness": comp_rep,
            "registry_status": reg_status_cand,
            "is_sendable": is_sendable,
        })

    # 6. Strict One-to-One Matching
    # Target requires: IDENTICAL single record satisfying schema, economics, approved registry,
    # sendable completeness, AND exact verified pairwise match with actual liquidation!
    qualified_sendable_pairs: list[dict[str, Any]] = []
    all_pair_matches: list[dict[str, Any]] = []
    matched_candidate_indices = set()
    matched_actual_indices = set()

    for c_idx, ev_c in enumerate(evaluated_candidates):
        cand = ev_c["candidate"]
        for a_idx, act in enumerate(distinct_actuals):
            matching_ev = None
            act_tx = str(act.get("tx_hash", "")).lower()
            for ev in liquidate_morpho_events:
                if str(ev.get("tx_hash", "")).lower() == act_tx:
                    matching_ev = ev
                    break

            match_res = match_pair_exact(cand, act, matching_ev)
            match_res["candidate_completeness"] = ev_c["completeness"]
            match_res["candidate_schema_valid"] = ev_c["schema_valid"]
            match_res["candidate_registry_status"] = ev_c["registry_status"]
            match_res["candidate_sendable"] = ev_c["is_sendable"]
            all_pair_matches.append(match_res)

            # Check if this forms a qualified sendable pair
            if (
                c_idx not in matched_candidate_indices and
                a_idx not in matched_actual_indices and
                match_res["pair_match_pass"] and
                ev_c["is_sendable"] and
                match_res.get("receipt_evidence_complete", False)
            ):
                matched_candidate_indices.add(c_idx)
                matched_actual_indices.add(a_idx)
                qualified_sendable_pairs.append({
                    "candidate": cand,
                    "actual": act,
                    "morpho_event": matching_ev,
                    "match_details": match_res,
                })

    pairwise_matched_actual_count = len(matched_actual_indices)

    # 7. Determine Final Target Progress
    # If state was corrupted/blocked or gaps unbackfilled, fail closed!
    if state_is_blocked:
        target_status = "BLOCKED_CORRUPT_STATE"
        goal_met = False
    elif not candidates_available or len(distinct_candidates) == 0:
        target_status = "NOT_MET"
        goal_met = False
    elif len(qualified_sendable_pairs) >= 3 and calm_report.get("calm_day_status") != "UNKNOWN_DUE_TO_UNBACKFILLED_GAP":
        target_status = "PASS"
        goal_met = True
    else:
        target_status = "NOT_MET"
        goal_met = False

    target_progress = {
        "required_sendable_pairs": 3,
        "qualified_sendable_pairs": len(qualified_sendable_pairs),
        "sendable_ready_candidates": candidate_sendable_ready_count,
        "pairwise_matched_actual": pairwise_matched_actual_count,
        "target_status": target_status,
        "denominator_reason": (
            "0 candidates or unsendable placeholders (dummy to=0x..01 or data=0x); "
            "denominator is 0, status is NOT_MET (marked UNKNOWN/NOT_MET, never falsified as 0 profit or failure)"
            if candidate_sendable_ready_count == 0 else
            f"Qualified sendable pairs: {len(qualified_sendable_pairs)}/3 (target requires identical record passing all schema, registry, economics and receipt evidence)"
        ),
    }

    if not state_is_blocked and candidates_available and distinct_candidates:
        target_progress["target_status"] = "UNKNOWN_DIAGNOSTIC_ONLY"
    target_progress["verification_scope"] = "DIAGNOSTIC_ONLY_NOT_A_LIVE_GATE"
    target_progress["denominator_reason"] = "No independently verified sendable pairs; field-presence checks are diagnostic only."

    report = {
        "audit_timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "input_shas": shas,
        "source_files": {
            "positions_liq": str(positions_file),
            "liquidations": str(liquidations_file),
            "morpho_events": str(morpho_events_file),
            "gaps": str(gaps_file),
            "cursor": str(cursor_file),
            "heartbeat": str(heartbeat_file),
        },
        "incremental_snapshot": {
            "delta_records_read": delta_valid_count,
            "delta_unknown_records": delta_unknown_count,
            "cumulative_records": cumulative_records,
            "cumulative_valid": cumulative_valid,
            "cumulative_unknown": cumulative_unknown,
            "current_offset": new_offset,
            "current_line_no": new_line,
            "prefix_hash": state.get("prefix_hash"),
            "state_status": state.get("status"),
        },
        "registry_audit": {
            "path": str(registry_path) if registry_path else None,
            "verified": reg_verified,
            "status": reg_status,
            "meta": reg_meta,
        },
        "target_progress": target_progress,
        "observer_source_audit": {
            "positions_lines_total": new_line,
            "positions_valid_schema": delta_valid_count - len(schema_failures),
            "schema_failures_count": len(schema_failures),
            "evidence_unknown_count": delta_unknown_count,
            "gap_contamination_count": len(gap_contamination_rows),
            "approved_30_markets_matching_positions": len(approved_market_positions),
            "total_liquidations_rows": len(liquidations),
            "total_morpho_events_rows": total_morpho_events_count,
            "morpho_liquidate_topic_events_count": len(liquidate_morpho_events),
        },
        "candidates_audit": {
            "candidates_available": candidates_available,
            "candidates_note": candidates_note,
            "total_candidates_rows": len(candidate_rows),
            "distinct_candidates_count": len(distinct_candidates),
            "duplicate_candidates_count": len(duplicate_candidates),
            "schema_valid_candidates": candidate_schema_valid_count,
            "sendable_ready_candidates": candidate_sendable_ready_count,
            "unsendable_or_unknown_candidates": candidate_unknown_count + (len(distinct_candidates) - candidate_sendable_ready_count),
        },
        "calm_day_audit": calm_report,
        "qualified_sendable_pairs": qualified_sendable_pairs,
        "pairwise_matches": all_pair_matches,
        "need_rpc_evidence": generate_need_rpc_evidence_checklist(),
        "memory_rss_bytes": check_rss(),
    }

    # Atomic write: First durable ledger, then confirm offset state
    ledger_path = output_ledger_dir / "audit_ledger.json"
    atomic_write_json(ledger_path, report)
    if all_pair_matches:
        atomic_append_jsonl(output_ledger_dir / "pair_matches.jsonl", all_pair_matches)

    # Finally write confirmed state
    atomic_write_json(state_path, state)

    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--run-7d-dir",
        type=Path,
        required=True,
        help="Path to run_7d directory containing out and runtime subdirectories",
    )
    parser.add_argument(
        "--candidates",
        type=Path,
        default=None,
        help="Path to S0 candidates.jsonl file snapshot (if available)",
    )
    parser.add_argument(
        "--registry",
        type=Path,
        default=None,
        help="Path to approved collateral registry JSON file",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        required=True,
        help="Output directory for atomic audit ledger and evidence",
    )
    parser.add_argument(
        "--state-file",
        type=Path,
        default=None,
        help="Custom offset state JSON file path",
    )
    args = parser.parse_args()

    report = run_audit(
        run_7d_dir=args.run_7d_dir,
        candidates_path=args.candidates,
        registry_path=args.registry,
        output_ledger_dir=args.output_dir,
        state_file=args.state_file,
    )
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
