#!/usr/bin/env python3
"""wsNET Traffic Monitor & Snapshot Tool (STRICTLY READ-ONLY).

Extracts 6-hour real liquidations, pool utilization, borrow APR, observed UTC, and source age
for the Morpho Blue wsNET market (target: 0xaa586d26a6fe62d9c0f0948fede6e2130500ac7a655587447e2d4a37e6330589).
Strictly local file-based: NO RPC, NO websocket/feed, NO external API tokens or billing.
"""

import argparse
import datetime
import hashlib
import json
import math
import os
import re
import sys
import time
from typing import Any, Dict, List, Optional, Set, Tuple

# Strict full market ID as defined in tools/onchain_research/t8_shadow.py WS mapping
TARGET_MARKET_ID = "0xaa586d26a6fe62d9c0f0948fede6e2130500ac7a655587447e2d4a37e6330589"
DEFAULT_WINDOW_SECONDS = 6 * 3600  # 6 hours = 21600 seconds
HEX32_REGEX = re.compile(r"^0x[0-9a-fA-F]{64}$")
STALE_THRESHOLD_SECONDS = 600  # 10 minutes without prediction is considered STALE
T8_EVENT_FIELDS = ("block", "ts", "tx", "txIndex", "market", "caller", "borrower", "repaid", "seized", "bad")
ADDRESS_REGEX = re.compile(r"^0x[0-9a-fA-F]{40}$")


def is_valid_finite_number(val: Any) -> bool:
    """Return True if val is a valid finite int or float (NOT bool, NOT NaN, NOT Inf)."""
    if val is None or isinstance(val, bool):
        return False
    if not isinstance(val, (int, float)):
        return False
    if math.isnan(val) or math.isinf(val):
        return False
    return True


def read_file_stabilized(
    path: Optional[str],
    max_retries: int = 3,
    max_tail_bytes: int = 50 * 1024 * 1024,
) -> Tuple[Optional[bytes], Optional[str], int, bool]:
    """Read a local file with bounded retries against concurrent append modifications.

    Returns:
        (content_bytes, sha256_hex, size_bytes, is_stable)
    """
    if not path or not os.path.exists(path) or os.path.isdir(path):
        return None, None, 0, True

    for attempt in range(max_retries):
        try:
            stat_before = os.stat(path)
            size_before = stat_before.st_size
            if size_before == 0:
                return b"", None, 0, True

            with open(path, "rb") as f:
                if size_before > max_tail_bytes:
                    f.seek(size_before - max_tail_bytes)
                    # Discard first partial line
                    f.readline()
                content = f.read()

            stat_after = os.stat(path)
            # Check if file changed during reading
            if (stat_before.st_size, stat_before.st_mtime_ns, stat_before.st_ino) == (
                stat_after.st_size, stat_after.st_mtime_ns, stat_after.st_ino
            ):
                sha = hashlib.sha256(content).hexdigest()
                return content, sha, len(content), True
            # Concurrent append detected, small backoff and retry
            time.sleep(0.05)
        except Exception:
            time.sleep(0.05)

    # If retries exhausted, return the last read content but mark un-stable
    try:
        with open(path, "rb") as f:
            content = f.read()
        sha = hashlib.sha256(content).hexdigest()
        return content, sha, len(content), False
    except Exception:
        return None, None, 0, False


def parse_json_lines_from_bytes(
    content: bytes,
) -> Tuple[List[Dict[str, Any]], int, int]:
    """Parse JSON lines from byte content.

    Returns:
        (records, malformed_count, total_count)
    """
    if not content:
        return [], 0, 0

    records: List[Dict[str, Any]] = []
    malformed = 0
    total = 0

    lines = content.split(b"\n")
    for raw_line in lines:
        line = raw_line.strip().decode("utf-8", errors="replace")
        if not line:
            continue
        total += 1
        try:
            obj = json.loads(line)
            if isinstance(obj, dict):
                records.append(obj)
            else:
                malformed += 1
        except Exception:
            malformed += 1

    return records, malformed, total


def extract_wsnet_metrics(
    predictions_path: str,
    target_market_id: str = TARGET_MARKET_ID,
    now_ts: Optional[int] = None,
) -> Dict[str, Any]:
    """Extract latest borrow APR and utilization for the target wsNET market.

    Strict equality matching on full 66-character target_market_id.
    Strictly excludes PONS and non-matching markets.
    Strict validation on finite numbers, rejection of bool/NaN/Inf/future timestamps.
    """
    if now_ts is None:
        now_ts = int(time.time())

    gaps: List[str] = []
    content, sha256_hex, size_bytes, is_stable = read_file_stabilized(predictions_path)

    if not is_stable:
        gaps.append(f"predictions file {predictions_path} was modified concurrently during read (bounded retry exhausted)")

    if content is None or size_bytes == 0:
        gaps.append(f"predictions file missing or empty: {predictions_path}")
        return {
            "borrow_apr": "UNKNOWN",
            "borrow_apr_pct": "UNKNOWN",
            "utilization": "UNKNOWN",
            "utilization_pct": "UNKNOWN",
            "source_observed_utc": "UNKNOWN",
            "source_age_seconds": "UNKNOWN",
            "source_timestamp": None,
            "source_block": None,
            "matched_market": None,
            "source_sha256": sha256_hex,
            "source_size_bytes": size_bytes,
            "malformed_lines": 0,
            "total_lines": 0,
            "gaps": gaps,
        }

    records, malformed, total = parse_json_lines_from_bytes(content)
    if malformed > 0:
        gaps.append(f"predictions file had {malformed} malformed JSON lines")

    target_norm = target_market_id.strip().lower()
    latest_target: Optional[Dict[str, Any]] = None

    for rec in reversed(records):
        market_val = str(rec.get("market", "")).strip().lower()
        kind_val = str(rec.get("kind", "")).strip().lower()

        # Strict exact match: must equal TARGET_MARKET_ID exactly
        if market_val != target_norm:
            continue
        # Strict exclusion of PONS
        if kind_val == "pons":
            continue

        latest_target = rec
        break

    if latest_target is None:
        gaps.append(f"no record strictly matching target market {target_market_id} found in {predictions_path}")
        return {
            "borrow_apr": "UNKNOWN",
            "borrow_apr_pct": "UNKNOWN",
            "utilization": "UNKNOWN",
            "utilization_pct": "UNKNOWN",
            "source_observed_utc": "UNKNOWN",
            "source_age_seconds": "UNKNOWN",
            "source_timestamp": None,
            "source_block": None,
            "matched_market": None,
            "source_sha256": sha256_hex,
            "source_size_bytes": size_bytes,
            "malformed_lines": malformed,
            "total_lines": total,
            "gaps": gaps,
        }

    # Extract & validate utilization
    raw_util = latest_target.get("util")
    if is_valid_finite_number(raw_util):
        util_val = float(raw_util)
        if 0.0 <= util_val <= 1.0:
            utilization: Any = util_val
            utilization_pct: Any = f"{util_val * 100:.2f}%"
        else:
            utilization = "UNKNOWN"
            utilization_pct = "UNKNOWN"
            gaps.append(f"utilization {util_val} out of valid bounds [0.0, 1.0]")
    else:
        utilization = "UNKNOWN"
        utilization_pct = "UNKNOWN"
        gaps.append("missing or non-finite 'util' field in target market record")

    # Extract & validate borrow APR
    raw_apr = latest_target.get("rate_apr")
    if is_valid_finite_number(raw_apr):
        apr_val = float(raw_apr)
        if 0.0 <= apr_val <= 1000.0:  # reasonable upper bound
            borrow_apr: Any = apr_val
            borrow_apr_pct: Any = f"{apr_val * 100:.2f}%"
        else:
            borrow_apr = "UNKNOWN"
            borrow_apr_pct = "UNKNOWN"
            gaps.append(f"borrow APR {apr_val} out of valid bounds [0.0, 1000.0]")
    else:
        borrow_apr = "UNKNOWN"
        borrow_apr_pct = "UNKNOWN"
        gaps.append("missing or non-finite 'rate_apr' field in target market record")

    # Extract & validate timestamp (must reject future timestamp; do NOT clamp to 0)
    raw_ts = latest_target.get("t") if latest_target.get("t") is not None else latest_target.get("ts")
    if is_valid_finite_number(raw_ts):
        source_ts = int(raw_ts)
        age = now_ts - source_ts
        if age < -5:  # more than 5s in future -> strictly reject
            source_observed_utc = "UNKNOWN"
            source_age_seconds: Any = "UNKNOWN"
            source_ts = None
            gaps.append(f"future timestamp in target record ({raw_ts} > now {now_ts}, drift={-age}s); cannot clamp to 0")
        else:
            source_age = age
            dt_obs = datetime.datetime.fromtimestamp(source_ts, tz=datetime.timezone.utc)
            source_observed_utc = dt_obs.isoformat()
            source_age_seconds = source_age
            if source_age > STALE_THRESHOLD_SECONDS:
                gaps.append(f"source observation is STALE (age={source_age}s > {STALE_THRESHOLD_SECONDS}s)")
    else:
        source_observed_utc = "UNKNOWN"
        source_age_seconds = "UNKNOWN"
        source_ts = None
        gaps.append("missing or non-finite timestamp ('t'/'ts') in target market record")

    # Extract block
    raw_block = latest_target.get("block")
    source_block = int(raw_block) if (is_valid_finite_number(raw_block) and int(raw_block) > 0) else None

    stale = (not is_stable) or source_age_seconds == "UNKNOWN" or source_age_seconds > STALE_THRESHOLD_SECONDS
    if stale and source_age_seconds != "UNKNOWN":
        gaps.append(f"metrics are STALE (age={source_age_seconds}s > {STALE_THRESHOLD_SECONDS}s)")

    return {
        "borrow_apr": "UNKNOWN" if stale else borrow_apr,
        "borrow_apr_pct": "UNKNOWN" if stale else borrow_apr_pct,
        "borrow_apr_asof": borrow_apr if is_stable and source_ts is not None else "UNKNOWN",
        "borrow_apr_pct_asof": borrow_apr_pct if is_stable and source_ts is not None else "UNKNOWN",
        "utilization": "UNKNOWN" if stale else utilization,
        "utilization_pct": "UNKNOWN" if stale else utilization_pct,
        "utilization_asof": utilization if is_stable and source_ts is not None else "UNKNOWN",
        "utilization_pct_asof": utilization_pct if is_stable and source_ts is not None else "UNKNOWN",
        "metrics_status": "UNKNOWN" if source_age_seconds == "UNKNOWN" or not is_stable else ("STALE" if stale else "CURRENT"),
        "source_observed_utc": source_observed_utc,
        "source_age_seconds": source_age_seconds,
        "source_timestamp": source_ts,
        "source_block": source_block,
        "matched_market": latest_target.get("market"),
        "source_sha256": sha256_hex if is_stable else None,
        "source_size_bytes": size_bytes,
        "malformed_lines": malformed,
        "total_lines": total,
        "gaps": gaps,
    }


def extract_real_liquidations_6h(
    events_path: str,
    aux_events_path: Optional[str] = None,
    now_ts: Optional[int] = None,
    window_seconds: int = DEFAULT_WINDOW_SECONDS,
    target_market_id: str = TARGET_MARKET_ID,
) -> Dict[str, Any]:
    """Extract count of REAL liquidation events in the last 6-hour window.

    Strict rules:
    - Target market isolation: exact match on TARGET_MARKET_ID only.
    - Aux missing market: strictly REJECTED (cannot imply market).
    - Real T8 events.py format only: block, ts, tx, txIndex, market, caller, borrower, repaid, seized, bad.
    - Exclude prediction structures (kind == "prediction" / "ws" / "pons", ratio_now, etc).
    - Use (txhash, logIndex) only when a true logIndex is present. T8 txIndex is transactionIndex.
      Without logIndex, deduplicate by complete stable event fingerprint; identical rows are ambiguous.
    - Clear distinction between observed_count (in local logs) and actual_liquidations_6h (onchain full window).
      If source is missing, empty, or corrupt, actual_liquidations_6h MUST BE "UNKNOWN" (not 0!).
    """
    if now_ts is None:
        now_ts = int(time.time())
    window_start_ts = now_ts - window_seconds
    gaps: List[str] = []

    target_norm = target_market_id.strip().lower()

    # Step 1: Read events.jsonl
    events_bytes, events_sha, events_size, events_stable = read_file_stabilized(events_path)
    if not events_stable:
        gaps.append(f"events file {events_path} modified concurrently during read")

    primary_records: List[Dict[str, Any]] = []
    primary_malformed = 0
    primary_total = 0
    primary_source_status = "MISSING"

    if events_bytes is not None:
        if events_size == 0:
            primary_source_status = "EMPTY"
        else:
            primary_records, primary_malformed, primary_total = parse_json_lines_from_bytes(events_bytes)
            if primary_malformed > 0:
                primary_source_status = "CORRUPT"
                gaps.append(f"events file contains {primary_malformed} malformed lines")
            else:
                primary_source_status = "VALID"
    if not events_stable:
        primary_source_status = "UNSTABLE"

    # Step 2: Read aux_events if provided
    aux_records: List[Dict[str, Any]] = []
    aux_source_status = "NOT_PROVIDED"
    aux_sha: Optional[str] = None
    aux_size = 0

    if aux_events_path:
        aux_bytes, aux_sha, aux_size, aux_stable = read_file_stabilized(aux_events_path)
        if not aux_stable:
            aux_source_status = "UNSTABLE"
        elif aux_bytes is None:
            aux_source_status = "MISSING"
        elif aux_size == 0:
            aux_source_status = "EMPTY"
        else:
            try:
                parsed_aux = json.loads(aux_bytes.decode("utf-8", errors="replace"))
                if isinstance(parsed_aux, list):
                    aux_records = [item for item in parsed_aux if isinstance(item, dict)]
                    aux_source_status = "VALID"
                else:
                    aux_source_status = "CORRUPT"
                    gaps.append(f"aux events file {aux_events_path} is not a JSON array")
            except Exception as e:
                aux_source_status = "CORRUPT"
                gaps.append(f"failed to parse aux events {aux_events_path}: {e}")

    # Combine candidates strictly from reliable sources
    # Candidate records to evaluate
    all_candidates: List[Tuple[str, Dict[str, Any]]] = []
    for r in primary_records:
        all_candidates.append(("primary", r))
    for r in aux_records:
        all_candidates.append(("aux", r))

    # Process and filter real liquidation events
    seen_keys: Set[Tuple[Any, ...]] = set()
    events_in_window: List[Dict[str, Any]] = []
    events_outside_window = 0
    rejected_reasons: List[str] = []

    earliest_seen_ts: Optional[int] = None
    latest_seen_ts: Optional[int] = None
    duplicate_fingerprints = 0
    identity_ambiguous = False

    for source_tag, evt in all_candidates:
        # 1. Market validation: exact equal TARGET_MARKET_ID required!
        # In aux records: missing market MUST be rejected!
        raw_market = evt.get("market")
        if not raw_market or not isinstance(raw_market, str):
            rejected_reasons.append(f"[{source_tag}] missing or non-string market; rejected")
            continue
        if raw_market.strip().lower() != target_norm:
            continue

        # 2. Require the actual T8 events.py row shape, distinct from predictions.jsonl.
        if not all(field in evt for field in T8_EVENT_FIELDS):
            rejected_reasons.append(f"[{source_tag}] missing T8 event fields; rejected")
            continue
        # Reject prediction formats even if a malformed row imitates some event fields.
        # Real T8 events do NOT have kind == "prediction", ratio_now, or oracle_step_S0
        kind = str(evt.get("kind", "")).lower()
        if kind in ("prediction", "ws", "pons"):
            rejected_reasons.append(f"[{source_tag}] prediction kind '{kind}' detected; rejected")
            continue
        if "ratio_now" in evt or "rate_apr" in evt or "oracle_step_S0" in evt:
            rejected_reasons.append(f"[{source_tag}] prediction field detected; rejected")
            continue

        # 3. Transaction hash validation: must be strictly valid 32-byte hex hash (0x + 64 hex chars)
        tx = evt.get("tx")
        if not tx or not isinstance(tx, str) or not HEX32_REGEX.match(tx.strip()):
            rejected_reasons.append(f"[{source_tag}] invalid 32-byte txhash {tx!r}; rejected")
            continue
        tx_clean = tx.strip().lower()

        # txIndex is transactionIndex in T8 and must never be treated as a log index.
        if not ADDRESS_REGEX.fullmatch(str(evt.get("caller", ""))) or not ADDRESS_REGEX.fullmatch(str(evt.get("borrower", ""))):
            rejected_reasons.append(f"[{source_tag}] invalid caller/borrower address; rejected")
            continue
        raw_block = evt.get("block")
        raw_tx_index = evt.get("txIndex")
        raw_log_idx = evt.get("logIndex")
        if not is_valid_finite_number(raw_block) or int(raw_block) <= 0 or not is_valid_finite_number(raw_tx_index) or int(raw_tx_index) < 0:
            rejected_reasons.append(f"[{source_tag}] invalid block or transactionIndex; rejected")
            continue
        if raw_log_idx is not None and (not is_valid_finite_number(raw_log_idx) or int(raw_log_idx) < 0):
            rejected_reasons.append(f"[{source_tag}] invalid logIndex; rejected")
            continue
        if any(not is_valid_finite_number(evt.get(key)) or int(evt[key]) < 0 for key in ("repaid", "seized", "bad")):
            rejected_reasons.append(f"[{source_tag}] invalid liquidation amounts; rejected")
            continue

        # 5. Timestamp validation
        raw_ts = evt.get("ts") if evt.get("ts") is not None else evt.get("t")
        if not is_valid_finite_number(raw_ts):
            rejected_reasons.append(f"[{source_tag}] missing or invalid timestamp; rejected")
            continue
        ts_val = int(raw_ts)
        if ts_val > now_ts + 5:  # Future event rejected
            rejected_reasons.append(f"[{source_tag}] future timestamp {ts_val} > {now_ts}; rejected")
            continue

        # Track global timestamps of valid target market events seen
        if earliest_seen_ts is None or ts_val < earliest_seen_ts:
            earliest_seen_ts = ts_val
        if latest_seen_ts is None or ts_val > latest_seen_ts:
            latest_seen_ts = ts_val

        # 6. Deduplicate by true log identity when available, else by every stable event field.
        if raw_log_idx is not None:
            dedup_key = (tx_clean, int(raw_log_idx))
        else:
            dedup_key = ("fingerprint",) + tuple(
                str(evt.get(k, "")).lower() if isinstance(evt.get(k), str) else evt.get(k)
                for k in T8_EVENT_FIELDS
            )
        if dedup_key in seen_keys:
            duplicate_fingerprints += 1
            if raw_log_idx is None:
                identity_ambiguous = True
            continue
        seen_keys.add(dedup_key)

        # 7. 6-hour Window check [now_ts - 21600, now_ts]
        if window_start_ts <= ts_val <= now_ts:
            events_in_window.append(evt)
        else:
            events_outside_window += 1

    observed_count = len(events_in_window)

    # T8 heartbeat has no scan range or continuity proof; observed rows never establish full coverage.
    actual_liquidations_6h: Any = "UNKNOWN"
    coverage_status = f"SOURCE_{primary_source_status}" if primary_source_status != "VALID" else "UNKNOWN_NO_SCAN_PROOF"
    gaps.append("T8 heartbeat contains liveness fields only; six-hour block/event coverage is unproven and onchain total is UNKNOWN")
    if primary_source_status != "VALID":
        gaps.append(f"primary events source is {primary_source_status}; observed_count covers only readable local records and full-window total is UNKNOWN")
    if identity_ambiguous:
        gaps.append(f"{duplicate_fingerprints} identical T8 rows without logIndex have ambiguous identity; observed count may undercount distinct logs")

    # Build coverage window object
    coverage_window = {
        "start_utc": datetime.datetime.fromtimestamp(earliest_seen_ts, tz=datetime.timezone.utc).isoformat() if earliest_seen_ts is not None else "UNKNOWN",
        "last_seen_utc": datetime.datetime.fromtimestamp(latest_seen_ts, tz=datetime.timezone.utc).isoformat() if latest_seen_ts is not None else "UNKNOWN",
        "earliest_seen_ts": earliest_seen_ts,
        "latest_seen_ts": latest_seen_ts,
        "gap_seconds": (earliest_seen_ts - window_start_ts) if (earliest_seen_ts is not None and earliest_seen_ts > window_start_ts) else None,
        "available_interval": f"[{earliest_seen_ts}, {latest_seen_ts}]" if earliest_seen_ts is not None else "NONE",
    }

    return {
        "observed_count": observed_count,
        "actual_liquidations_6h": actual_liquidations_6h,
        "events_in_window": events_in_window,
        "coverage_status": coverage_status,
        "coverage_window": coverage_window,
        "primary_source_status": primary_source_status,
        "aux_source_status": aux_source_status,
        "window_start_utc": datetime.datetime.fromtimestamp(window_start_ts, tz=datetime.timezone.utc).isoformat(),
        "window_end_utc": datetime.datetime.fromtimestamp(now_ts, tz=datetime.timezone.utc).isoformat(),
        "window_seconds": window_seconds,
        "events_source_used": events_path if primary_source_status == "VALID" else f"{events_path} ({primary_source_status})",
        "events_sha256": events_sha if events_stable else None,
        "events_size_bytes": events_size,
        "aux_sha256": aux_sha,
        "aux_size_bytes": aux_size,
        "total_historical_events_checked": len(all_candidates),
        "deduped_total_target_events": len(seen_keys),
        "duplicate_fingerprints": duplicate_fingerprints,
        "event_identity_ambiguous": identity_ambiguous,
        "rejected_event_reasons": rejected_reasons[:20],
        "gaps": gaps,
    }


def take_traffic_snapshot(
    predictions_path: str,
    events_path: str,
    heartbeat_path: Optional[str] = None,
    aux_events_path: Optional[str] = None,
    now_ts: Optional[int] = None,
) -> Dict[str, Any]:
    """Execute a single point-in-time traffic monitor snapshot."""
    if now_ts is None:
        now_ts = int(time.time())

    snapshot_utc = datetime.datetime.fromtimestamp(
        now_ts, tz=datetime.timezone.utc
    ).isoformat()

    # Read and validate heartbeat with stabilized read
    hb_info = None
    hb_sha = None
    hb_size = 0
    if heartbeat_path and os.path.exists(heartbeat_path):
        hb_bytes, hb_sha, hb_size, _ = read_file_stabilized(heartbeat_path)
        if hb_bytes:
            try:
                hb_info = json.loads(hb_bytes.decode("utf-8", errors="replace"))
            except Exception:
                hb_info = None

    metrics = extract_wsnet_metrics(predictions_path=predictions_path, now_ts=now_ts)
    liq_stats = extract_real_liquidations_6h(
        events_path=events_path,
        aux_events_path=aux_events_path,
        now_ts=now_ts,
    )

    all_gaps = sorted(list(set(metrics.get("gaps", []) + liq_stats.get("gaps", []))))

    # Status classification:
    # If metrics are UNKNOWN, status is INCOMPLETE.
    # If metrics are valid but liquidations are UNKNOWN due to empty/missing events source,
    # status is "PARTIAL_MONITORING_ACTIVE" (not falsely "HEALTHY").
    if metrics["borrow_apr"] == "UNKNOWN" or metrics["utilization"] == "UNKNOWN":
        status = "INCOMPLETE"
    elif liq_stats["actual_liquidations_6h"] == "UNKNOWN":
        status = "PARTIAL_EVENTS_UNKNOWN"
    else:
        status = "HEALTHY"

    snapshot = {
        "snapshot_utc": snapshot_utc,
        "target_market": {
            "id": TARGET_MARKET_ID,
            "symbol": "wsNET/USDG",
            "chain_id": 4663,
            "protocol": "Morpho Blue",
            "isolation_rule": "STRICT_EXACT_EQUALITY_NO_PREFIX",
        },
        "source_paths": {
            "predictions_jsonl": {
                "path": predictions_path,
                "sha256": metrics.get("source_sha256"),
                "size_bytes": metrics.get("source_size_bytes", 0),
            },
            "events_jsonl": {
                "path": events_path,
                "sha256": liq_stats.get("events_sha256"),
                "size_bytes": liq_stats.get("events_size_bytes", 0),
                "status": liq_stats.get("primary_source_status"),
            },
            "heartbeat_json": {
                "path": heartbeat_path,
                "sha256": hb_sha,
                "size_bytes": hb_size,
            },
            "aux_events_json": {
                "path": aux_events_path,
                "sha256": liq_stats.get("aux_sha256"),
                "size_bytes": liq_stats.get("aux_size_bytes", 0),
                "status": liq_stats.get("aux_source_status"),
            },
        },
        "metrics": {
            "borrow_apr": metrics["borrow_apr"],
            "borrow_apr_pct": metrics["borrow_apr_pct"],
            "borrow_apr_asof": metrics["borrow_apr_asof"],
            "borrow_apr_pct_asof": metrics["borrow_apr_pct_asof"],
            "borrow_apr_definition": "Morpho Blue borrow APR (annualized: rate / 1e18 * 31536000)",
            "utilization": metrics["utilization"],
            "utilization_pct": metrics["utilization_pct"],
            "utilization_asof": metrics["utilization_asof"],
            "utilization_pct_asof": metrics["utilization_pct_asof"],
            "metrics_status": metrics["metrics_status"],
            "utilization_definition": "Morpho Blue pool utilization (totalBorrowAssets / totalSupplyAssets)",
            "source_observed_utc": metrics["source_observed_utc"],
            "source_age_seconds": metrics["source_age_seconds"],
            "source_block": metrics["source_block"],
            "observed_count": liq_stats["observed_count"],
            "observed_count_basis": "Valid deduped Liquidate events on target market strictly observed in local log window",
            "actual_liquidations_6h": liq_stats["actual_liquidations_6h"],
            "actual_liquidations_6h_basis": (
                "Onchain 6h full-window count. UNKNOWN when local event source is empty/missing; "
                "local observed 0 does not prove onchain 0"
            ),
            "coverage_status": liq_stats["coverage_status"],
            "coverage_window": liq_stats["coverage_window"],
            "window_start_utc": liq_stats["window_start_utc"],
            "window_end_utc": liq_stats["window_end_utc"],
        },
        "source_heartbeat": hb_info,
        "heartbeat_liveness_statement": "T8 heartbeat proves process polling liveness only; it does NOT prove full-window event coverage",
        "c2_audit_reference": {
            "historical_quote_fresh": False,
            "statement": "Preserves historical C2 staleness record from independent health raw",
        },
        "status": status,
        "data_gaps": all_gaps,
    }
    return snapshot


def run_bounded_monitor(
    predictions_path: str,
    events_path: str,
    heartbeat_path: Optional[str],
    aux_events_path: Optional[str],
    output_path: Optional[str],
    once: bool = True,
    interval_seconds: int = DEFAULT_WINDOW_SECONDS,
    max_iterations: Optional[int] = 1,
    until_ts: Optional[float] = None,
) -> None:
    """Run monitor either once or in a strictly bounded watch loop."""
    if not once and max_iterations is None and until_ts is None:
        raise ValueError("watch mode requires max_iterations or an explicit UTC until timestamp")
    if not once and max_iterations is not None and max_iterations <= 0:
        raise ValueError("max_iterations must be positive in watch mode")
    if interval_seconds <= 0:
        raise ValueError("interval_seconds must be positive")
    start_time = time.time()
    iteration = 0

    while True:
        if until_ts is not None and time.time() >= until_ts:
            print("[Watch Terminated] Reached UTC until limit")
            break
        iteration += 1
        snapshot = take_traffic_snapshot(
            predictions_path=predictions_path,
            events_path=events_path,
            heartbeat_path=heartbeat_path,
            aux_events_path=aux_events_path,
        )

        output_str = json.dumps(snapshot, indent=None if not once else 2, sort_keys=True)
        if output_path:
            with open(output_path, "w" if once else "a") as f:
                f.write(output_str + "\n")
            print(f"[Snapshot #{iteration}] Saved to {output_path}")
        else:
            print(output_str)

        if once or (max_iterations is not None and iteration >= max_iterations):
            break

        if until_ts is not None and time.time() >= until_ts:
            print("[Watch Terminated] Reached UTC until limit")
            break

        sleep_seconds = interval_seconds
        if until_ts is not None:
            sleep_seconds = min(sleep_seconds, max(0, until_ts - time.time()))
        if sleep_seconds > 0:
            time.sleep(sleep_seconds)


def parse_utc_until(value: str) -> float:
    """Parse an explicit UTC cutoff (ISO-8601 ending in Z)."""
    if not value.endswith("Z"):
        raise argparse.ArgumentTypeError("--until must be an ISO-8601 UTC timestamp ending in Z")
    try:
        return datetime.datetime.fromisoformat(value[:-1] + "+00:00").timestamp()
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"invalid --until timestamp: {exc}")


def main():
    parser = argparse.ArgumentParser(
        description="wsNET Traffic Monitor & Snapshot Tool (Morpho Blue 0xaa586d26...)"
    )
    parser.add_argument(
        "--predictions",
        default="/Volumes/My Passport/Local-Migrations/onchain-research-data/20261009/T8/shadow/predictions.jsonl",
        help="Path to T8 predictions.jsonl",
    )
    parser.add_argument(
        "--events",
        default="/Volumes/My Passport/Local-Migrations/onchain-research-data/20261009/T8/shadow/events.jsonl",
        help="Path to T8 events.jsonl",
    )
    parser.add_argument(
        "--heartbeat",
        default="/Volumes/My Passport/Local-Migrations/onchain-research-data/20261009/T8/shadow/heartbeat.json",
        help="Path to T8 heartbeat.json",
    )
    parser.add_argument(
        "--aux-events",
        default="/Volumes/My Passport/Local-Migrations/onchain-research-data/20261009/T8/all_ws_events.json",
        help="Path to auxiliary historical events JSON (read-only fallback)",
    )
    parser.add_argument(
        "--output",
        default=None,
        help="Path to output snapshot JSON file",
    )
    parser.add_argument(
        "--once",
        action="store_true",
        default=False,
        help="Run one snapshot and exit immediately (default mode when --watch is absent)",
    )
    parser.add_argument(
        "--watch",
        action="store_true",
        default=False,
        help="Run in bounded watch mode with intervals",
    )
    parser.add_argument(
        "--interval",
        type=int,
        default=DEFAULT_WINDOW_SECONDS,
        help="Interval between snapshots in watch mode (seconds, default 21600 = 6h)",
    )
    parser.add_argument(
        "--max-iterations",
        type=int,
        default=None,
        help="Hard maximum number of snapshots in watch mode",
    )
    parser.add_argument(
        "--until",
        type=parse_utc_until,
        default=None,
        help="Hard UTC cutoff in ISO-8601 form, e.g. 2026-10-09T14:00:00Z",
    )

    args = parser.parse_args()

    if args.interval <= 0:
        parser.error("--interval must be positive")
    if args.max_iterations is not None and args.max_iterations <= 0:
        parser.error("--max-iterations must be positive")
    if args.watch and not args.once and args.max_iterations is None and args.until is None:
        parser.error("--watch requires --until UTC or --max-iterations as a hard stop")
    if args.watch and args.once:
        parser.error("--once and --watch cannot be used together")
    once_mode = not args.watch

    run_bounded_monitor(
        predictions_path=args.predictions,
        events_path=args.events,
        heartbeat_path=args.heartbeat,
        aux_events_path=args.aux_events,
        output_path=args.output,
        once=once_mode,
        interval_seconds=args.interval,
        max_iterations=args.max_iterations if args.watch else 1,
        until_ts=args.until if args.watch else None,
    )


if __name__ == "__main__":
    main()
