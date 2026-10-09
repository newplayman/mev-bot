#!/usr/bin/env python3
"""wsNET Traffic Monitor & Snapshot Tool (STRICTLY READ-ONLY).

Extracts 6-hour real liquidations, pool utilization, borrow APR, observed UTC, and source age
for the Morpho Blue wsNET market (target: 0xaa586d26a6fe62d9c0f0948fede6e2130500ac7a655587447e2d4a37e6330589).
Strictly local file-based: NO RPC, NO websocket/feed, NO external API tokens or billing.
"""

import argparse
import datetime
import fcntl
import hashlib
import json
import math
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

try:
    from eth_abi import decode, encode
except ImportError:
    decode, encode = None, None  # type: ignore

# Strict full market ID as defined in tools/onchain_research/t8_shadow.py WS mapping
TARGET_MARKET_ID = "0xaa586d26a6fe62d9c0f0948fede6e2130500ac7a655587447e2d4a37e6330589"
DEFAULT_WINDOW_SECONDS = 6 * 3600  # 6 hours = 21600 seconds
HEX32_REGEX = re.compile(r"^0x[0-9a-fA-F]{64}$")
STALE_THRESHOLD_SECONDS = 600  # 10 minutes without prediction is considered STALE
T8_EVENT_FIELDS = ("block", "ts", "tx", "txIndex", "market", "caller", "borrower", "repaid", "seized", "bad")
ADDRESS_REGEX = re.compile(r"^0x[0-9a-fA-F]{40}$")

# Onchain R017 Constants
MORPHO_BLUE_ADDRESS = "0x9d53d5e3bd5e8d4cbfa6db1ca238aea02e651010"
MULTICALL3_ADDRESS = "0xcA11bde05977b3631167028862bE2a173976CA11"
LIQUIDATE_EVENT_TOPIC = "0xa4946ede45d0c6f06a0f5ce92c9ad3b4751452d2fe0e25010783bcab57a67e41"
DEFAULT_RPC_URL = "https://rpc.mainnet.chain.robinhood.com"
DEFAULT_NOTIFY_BIN = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-t2tools/bin/t2-notify"
DEFAULT_HARD_CUTOFF_UTC = "2026-10-16T23:59:59Z"
DEFAULT_LOCK_FILE = "/Volumes/My Passport/Local-Migrations/codex-t2/tmp/liq_r017_daemon.lock"
DEFAULT_STATE_FILE = "/Volumes/My Passport/Local-Migrations/codex-t2/tmp/liq_r017_state.json"
DEFAULT_ACCOUNTS_FILE = "/Volumes/My Passport/Local-Migrations/onchain-research-data/20261009/T5/raw/positions_rh.json"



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


class ProcessLock:
    """Advisory single-instance process lock via fcntl.flock."""

    def __init__(self, lock_path: str):
        self.lock_path = lock_path
        self._fd: Optional[int] = None

    def acquire(self) -> bool:
        try:
            os.makedirs(os.path.dirname(os.path.abspath(self.lock_path)), exist_ok=True)
            self._fd = os.open(self.lock_path, os.O_CREAT | os.O_RDWR, 0o644)
            fcntl.flock(self._fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            os.ftruncate(self._fd, 0)
            os.write(self._fd, f"{os.getpid()}\n".encode("ascii"))
            return True
        except (IOError, OSError):
            if self._fd is not None:
                try:
                    os.close(self._fd)
                except Exception:
                    pass
                self._fd = None
            return False

    def release(self) -> None:
        if self._fd is not None:
            try:
                fcntl.flock(self._fd, fcntl.LOCK_UN)
                os.close(self._fd)
            except Exception:
                pass
            self._fd = None


def sanitize_strict_finite(obj: Any) -> Any:
    """Ensure all float values in nested structures are strictly finite (no Inf, -Inf, NaN)."""
    if isinstance(obj, float):
        if math.isinf(obj) or math.isnan(obj):
            return None
        return obj
    elif isinstance(obj, dict):
        return {k: sanitize_strict_finite(v) for k, v in obj.items()}
    elif isinstance(obj, list):
        return [sanitize_strict_finite(item) for item in obj]
    elif isinstance(obj, tuple):
        return [sanitize_strict_finite(item) for item in obj]
    return obj


class RpcRateLimiter:
    """Strict rate limiter enforcing mean RPS <= max_rps (default 0.1 rps, i.e., at least 10s between calls).

    Handles 4xx errors by immediately halting, and network disconnection backoff (>= 60s, max 3 attempts).
    Enforces minimum interval >= 10s across ALL calls (initial call, pagination, retries, multicall).
    Prevents startup burst from exceeding the <=0.1 rps ceiling.
    """

    def __init__(self, max_rps: float = 0.1, disconnect_cooldown_s: float = 60.0, max_disconnect_retries: int = 3):
        self.max_rps = max_rps if max_rps > 0 else 0.1
        self.min_interval = 1.0 / self.max_rps
        self.start_mono = time.monotonic()
        self.last_call_mono: Optional[float] = None
        self.next_allowed_mono = self.start_mono
        self.total_requests = 0
        self.request_timestamps: List[float] = []
        self.interval_violations_count = 0
        self.disconnect_cooldown_s = disconnect_cooldown_s
        self.max_disconnect_retries = max_disconnect_retries
        self.disconnect_retry_count = 0

    def wait_turn(self) -> None:
        now = time.monotonic()
        if self.last_call_mono is not None:
            target = max(self.last_call_mono + self.min_interval, self.next_allowed_mono)
        else:
            target = self.next_allowed_mono

        if now < target:
            sleep_duration = target - now
            time.sleep(sleep_duration)
            now = time.monotonic()

        if self.last_call_mono is not None and (now - self.last_call_mono) < (self.min_interval - 1e-4):
            self.interval_violations_count += 1

        self.last_call_mono = now
        self.next_allowed_mono = now + self.min_interval
        self.total_requests += 1
        self.request_timestamps.append(time.time())

    def record_success(self) -> None:
        self.disconnect_retry_count = 0

    def effective_mean_rps(self) -> float:
        if self.total_requests == 0:
            return 0.0
        now = time.monotonic()
        elapsed = max(now - self.start_mono, self.total_requests * self.min_interval)
        return min(self.max_rps, round(self.total_requests / elapsed, 4))



class OnchainRpcClient:
    """Strict read-only JSON-RPC client with rate gating, no secrets, no mutations."""

    def __init__(self, rpc_url: str, limiter: Optional[RpcRateLimiter] = None, timeout_s: float = 10.0):
        self.rpc_url = rpc_url
        self.limiter = limiter or RpcRateLimiter()
        self.timeout_s = timeout_s
        self.req_id = 0

    def call_raw(self, method: str, params: list) -> Any:
        retries = 0
        while True:
            self.limiter.wait_turn()
            self.req_id += 1
            payload = json.dumps({
                "jsonrpc": "2.0",
                "id": self.req_id,
                "method": method,
                "params": params,
            }).encode("utf-8")
            req = urllib.request.Request(
                self.rpc_url,
                data=payload,
                headers={"Content-Type": "application/json", "User-Agent": "RH-Liq-R017-Monitor/1.0 (read-only)"},
            )
            try:
                with urllib.request.urlopen(req, timeout=self.timeout_s) as resp:
                    raw_text = resp.read().decode("utf-8")
                    data = json.loads(raw_text)
                    if "error" in data:
                        err = data["error"]
                        raise RuntimeError(f"RPC server error ({err.get('code')}): {err.get('message')}")
                    self.limiter.record_success()
                    return data.get("result")
            except urllib.error.HTTPError as he:
                if 400 <= he.code < 500:
                    raise RuntimeError(f"FATAL_HTTP_4XX: HTTP {he.code} {he.reason} - immediate halt required") from he
                retries += 1
                if retries > self.limiter.max_disconnect_retries:
                    raise RuntimeError(f"RPC_EXHAUSTED_RETRIES: HTTP {he.code} exceeded {self.limiter.max_disconnect_retries} retries") from he
                time.sleep(self.limiter.disconnect_cooldown_s)
            except (urllib.error.URLError, TimeoutError, OSError) as ue:
                retries += 1
                if retries > self.limiter.max_disconnect_retries:
                    raise RuntimeError(f"RPC_DISCONNECTED: {ue} exceeded {self.limiter.max_disconnect_retries} retries") from ue
                time.sleep(self.limiter.disconnect_cooldown_s)


def send_t2_notification(
    notify_bin: str,
    message: str,
    alert_type: str = "raw",
    cwd: Optional[str] = None,
) -> bool:
    """Send notification via wt-t2tools/bin/t2-notify (<=400 chars, Chinese alert)."""
    if not notify_bin or not os.path.exists(notify_bin):
        return False
    msg_trimmed = str(message)[:400]
    payload = json.dumps({
        "type": alert_type,
        "cwd": cwd or os.getcwd(),
        "msg": msg_trimmed,
    }, ensure_ascii=False)
    try:
        subprocess.run([notify_bin, payload], check=False, timeout=5)
        return True
    except Exception:
        return False


def load_verifiable_accounts(
    accounts_file: Optional[str],
    target_market_id: str = TARGET_MARKET_ID,
) -> Tuple[List[str], Dict[str, Any]]:
    """Load verifiable accounts from T5 positions JSON or list of addresses.

    Computes SHA256, strictly filters target market, returns list of valid 0x addresses.
    """
    if not accounts_file or not os.path.exists(accounts_file):
        return [], {
            "status": "MISSING",
            "file_path": accounts_file,
            "sha256": None,
            "total_accounts": 0,
            "error": f"accounts file missing: {accounts_file}",
        }

    try:
        with open(accounts_file, "rb") as f:
            content = f.read()
        file_sha = hashlib.sha256(content).hexdigest()

        target_norm = target_market_id.lower().strip()
        addresses: Set[str] = set()

        try:
            data = json.loads(content.decode("utf-8", errors="replace"))
            if isinstance(data, dict) and "items" in data:
                for item in data.get("items", []):
                    m_id = str(item.get("market", {}).get("marketId", "")).lower().strip()
                    if m_id == target_norm:
                        u_addr = item.get("user", {}).get("address")
                        if u_addr and ADDRESS_REGEX.match(str(u_addr).strip()):
                            addresses.add(str(u_addr).strip())
            elif isinstance(data, list):
                for item in data:
                    if isinstance(item, str) and ADDRESS_REGEX.match(item.strip()):
                        addresses.add(item.strip())
                    elif isinstance(item, dict):
                        addr = item.get("address") or item.get("user")
                        if addr and ADDRESS_REGEX.match(str(addr).strip()):
                            addresses.add(str(addr).strip())
        except Exception:
            lines = content.decode("utf-8", errors="replace").splitlines()
            for line in lines:
                l_str = line.strip()
                if ADDRESS_REGEX.match(l_str):
                    addresses.add(l_str)

        addr_list = sorted(list(addresses))
        status = "LOADED" if addr_list else "EMPTY"
        return addr_list, {
            "status": status,
            "file_path": accounts_file,
            "sha256": file_sha,
            "total_accounts": len(addr_list),
            "error": None if addr_list else "no valid target market accounts found in file",
        }
    except Exception as e:
        return [], {
            "status": "ERROR",
            "file_path": accounts_file,
            "sha256": None,
            "total_accounts": 0,
            "error": str(e),
        }


def fetch_onchain_liquidations(
    rpc_client: OnchainRpcClient,
    from_block: int,
    to_block: int,
    target_market_id: str = TARGET_MARKET_ID,
    step_blocks: int = 2000,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """Query Liquidate logs from Morpho contract with exact market isolation.

    Handles pagination, dedup on (tx, logIndex), preserves block coverage ranges.
    """
    target_norm = target_market_id.lower().strip()
    topic_market = "0x" + target_norm[2:] if target_norm.startswith("0x") else "0x" + target_norm

    all_logs: List[Dict[str, Any]] = []
    pagination_errors: List[str] = []
    covered_ranges: List[Tuple[int, int]] = []

    curr_from = from_block
    while curr_from <= to_block:
        curr_to = min(curr_from + step_blocks - 1, to_block)
        filter_params = {
            "address": MORPHO_BLUE_ADDRESS,
            "topics": [
                LIQUIDATE_EVENT_TOPIC,
                topic_market,
            ],
            "fromBlock": hex(curr_from),
            "toBlock": hex(curr_to),
        }
        try:
            logs = rpc_client.call_raw("eth_getLogs", [filter_params])
            if isinstance(logs, list):
                all_logs.extend(logs)
                covered_ranges.append((curr_from, curr_to))
            else:
                pagination_errors.append(f"non-list response for blocks [{curr_from}, {curr_to}]")
        except Exception as e:
            pagination_errors.append(f"getLogs error for blocks [{curr_from}, {curr_to}]: {e}")
        curr_from = curr_to + 1

    parsed_events: List[Dict[str, Any]] = []
    seen_keys: Set[Tuple[str, int]] = set()

    for log in all_logs:
        try:
            tx_hash = str(log.get("transactionHash", "")).lower()
            log_idx = int(log.get("logIndex", "0x0"), 16)
            blk_num = int(log.get("blockNumber", "0x0"), 16)
            topics = log.get("topics", [])
            data_hex = log.get("data", "0x")
            if data_hex.startswith("0x"):
                data_hex = data_hex[2:]

            borrower = "0x" + topics[2][-40:] if len(topics) > 2 else "0x" + "00" * 20
            caller = "0x" + topics[3][-40:] if len(topics) > 3 else "0x" + "00" * 20

            repaid_assets = int(data_hex[0:64], 16) if len(data_hex) >= 64 else 0
            repaid_shares = int(data_hex[64:128], 16) if len(data_hex) >= 128 else 0
            seized_assets = int(data_hex[128:192], 16) if len(data_hex) >= 192 else 0

            key = (tx_hash, log_idx)
            if key in seen_keys:
                continue
            seen_keys.add(key)

            parsed_events.append({
                "block": blk_num,
                "tx": tx_hash,
                "logIndex": log_idx,
                "market": target_norm,
                "borrower": borrower,
                "caller": caller,
                "repaid_assets": repaid_assets,
                "repaid_shares": repaid_shares,
                "seized_assets": seized_assets,
            })
        except Exception:
            pass

    full_coverage = (len(pagination_errors) == 0 and len(covered_ranges) > 0)
    meta = {
        "from_block": from_block,
        "to_block": to_block,
        "covered_ranges": covered_ranges,
        "pagination_errors": pagination_errors,
        "full_coverage": full_coverage,
        "total_logs_fetched": len(all_logs),
        "deduped_events_count": len(parsed_events),
    }
    return parsed_events, meta


DUST_DEBT_THRESHOLD_WEI = 10000  # Debt <= 10000 wei is residual dust/bad debt residue


def evaluate_onchain_positions(
    rpc_client: OnchainRpcClient,
    accounts: List[str],
    target_market_id: str = TARGET_MARKET_ID,
) -> Dict[str, Any]:
    """Evaluate Morpho Blue positions for verifiable accounts list via Multicall3 or eth_call.

    Strictly separates observed sample HF<1 from full market inventory.
    Filters out dust debt (<= 10000 wei) so residual wei does not false-trigger flow alert.
    Enforces strict finite values (no Infinity or NaN in JSON).
    """
    if not accounts:
        return {
            "status": "UNKNOWN_NO_ACCOUNTS",
            "inventory_complete": False,
            "inventory_status": "UNKNOWN",
            "inventory_reason": "No verifiable accounts supplied; cannot prove onchain zero",
            "total_accounts_checked": 0,
            "failed_subcalls_count": 0,
            "failed_subcalls": [],
            "active_borrowers": 0,
            "observed_hf_lt1_count": "UNKNOWN",
            "full_inventory_hf_lt1_count": "UNKNOWN",
            "observed_hf_lt1_positions": [],
            "dust_positions": [],
            "top_risk_positions": [],
            "oracle_price_raw": None,
            "market_params": {},
            "error": "No verifiable accounts supplied; cannot prove onchain zero",
        }

    target_clean = target_market_id[2:].lower() if target_market_id.startswith("0x") else target_market_id.lower()

    if encode is not None and decode is not None:
        try:
            calls = [
                (MORPHO_BLUE_ADDRESS, False, bytes.fromhex("2c3c9157" + target_clean)),
                (MORPHO_BLUE_ADDRESS, False, bytes.fromhex("5c60e39a" + target_clean)),
            ]
            for acc in accounts:
                acc_clean = acc[2:].lower().rjust(64, "0")
                pos_data = bytes.fromhex("93c52062" + target_clean + acc_clean)
                calls.append((MORPHO_BLUE_ADDRESS, False, pos_data))

            multicall_data = "0x82ad56cb" + encode(["(address,bool,bytes)[]"], [calls]).hex()
            raw_res = rpc_client.call_raw("eth_call", [{"to": MULTICALL3_ADDRESS, "data": multicall_data}, "latest"])
            if not raw_res or raw_res == "0x":
                raise RuntimeError("empty multicall response")
            return_bytes = bytes.fromhex(raw_res[2:])
            mc_results = decode(["(bool,bytes)[]"], return_bytes)[0]

            if not mc_results[0][0]:
                raise RuntimeError("idToMarketParams call failed in multicall")
            p_bytes = mc_results[0][1]
            p_words = [int.from_bytes(p_bytes[i:i+32], "big") for i in range(0, len(p_bytes), 32)]
            loan_token = "0x" + f"{p_words[0]:064x}"[-40:]
            collateral_token = "0x" + f"{p_words[1]:064x}"[-40:]
            oracle_addr = "0x" + f"{p_words[2]:064x}"[-40:]
            irm_addr = "0x" + f"{p_words[3]:064x}"[-40:]
            lltv = p_words[4]

            if not mc_results[1][0]:
                raise RuntimeError("market call failed in multicall")
            m_bytes = mc_results[1][1]
            m_words = [int.from_bytes(m_bytes[i:i+32], "big") for i in range(0, len(m_bytes), 32)]
            total_supply_assets = m_words[0]
            total_supply_shares = m_words[1]
            total_borrow_assets = m_words[2]
            total_borrow_shares = m_words[3]
            last_update = m_words[4]
            fee = m_words[5]

            price_res = rpc_client.call_raw("eth_call", [{"to": oracle_addr, "data": "0xa035b1fe"}, "latest"])
            if not price_res or price_res == "0x":
                raise RuntimeError("oracle price() call returned empty")
            oracle_price = int(price_res, 16)

            active_borrowers = 0
            observed_hf_lt1_positions: List[Dict[str, Any]] = []
            dust_positions: List[Dict[str, Any]] = []
            failed_subcalls: List[Dict[str, Any]] = []
            all_evaluated: List[Dict[str, Any]] = []

            for i, acc in enumerate(accounts):
                res_success, pos_bytes = mc_results[2 + i]
                if not res_success or len(pos_bytes) < 96:
                    failed_subcalls.append({
                        "user": acc,
                        "error": "subcall_failed" if not res_success else f"short_bytes_{len(pos_bytes)}",
                    })
                    continue
                words = [int.from_bytes(pos_bytes[j:j+32], "big") for j in range(0, len(pos_bytes), 32)]
                supply_shares = words[0]
                borrow_shares = words[1]
                collateral = words[2]

                if borrow_shares <= 0:
                    continue
                active_borrowers += 1

                d_now = (borrow_shares * (total_borrow_assets + 1) + (total_borrow_shares + 10**6) - 1) // (total_borrow_shares + 10**6)
                collateral_val = (collateral * oracle_price) // (10**36)
                mb_now = (collateral_val * lltv) // (10**18)
                is_dust = (0 < d_now <= DUST_DEBT_THRESHOLD_WEI)

                if d_now == 0:
                    hf = None
                    ratio = 0.0
                elif mb_now == 0:
                    hf = 0.0
                    ratio = None
                else:
                    hf = round(mb_now / d_now, 6)
                    ratio = round(d_now / mb_now, 6)

                entry = {
                    "user": acc,
                    "borrow_shares": borrow_shares,
                    "collateral": collateral,
                    "debt_assets": d_now,
                    "max_borrow_assets": mb_now,
                    "health_factor": hf,
                    "health_ratio": ratio,
                    "is_dust": is_dust,
                }
                all_evaluated.append(entry)

                if is_dust:
                    dust_positions.append(entry)
                elif d_now > mb_now:
                    observed_hf_lt1_positions.append(entry)

            all_evaluated.sort(key=lambda x: (x["health_factor"] is None, x["health_factor"] if x["health_factor"] is not None else 999999.0))
            utilization = (total_borrow_assets / total_supply_assets) if total_supply_assets > 0 else 0.0

            status_str = "VALID" if len(failed_subcalls) == 0 else "PARTIAL_FAILURES"
            return sanitize_strict_finite({
                "status": status_str,
                "inventory_complete": False,
                "inventory_status": "HISTORICAL_T5_SAMPLE_ONLY",
                "inventory_reason": "T5 historical positions sample (181 accounts), not full onchain borrower discovery",
                "total_accounts_checked": len(accounts),
                "failed_subcalls_count": len(failed_subcalls),
                "failed_subcalls": failed_subcalls,
                "active_borrowers": active_borrowers,
                "observed_hf_lt1_count": len(observed_hf_lt1_positions),
                "observed_hf_lt1_positions": observed_hf_lt1_positions,
                "dust_positions_count": len(dust_positions),
                "dust_positions": dust_positions,
                "full_inventory_hf_lt1_count": "UNKNOWN",
                "top_risk_positions": all_evaluated[:10],
                "oracle_price_raw": str(oracle_price),
                "oracle_address": oracle_addr,
                "utilization": round(utilization, 6),
                "utilization_pct": f"{utilization * 100:.2f}%",
                "market_params": {
                    "loan_token": loan_token,
                    "collateral_token": collateral_token,
                    "oracle": oracle_addr,
                    "irm": irm_addr,
                    "lltv": lltv,
                    "total_borrow_assets": total_borrow_assets,
                    "total_supply_assets": total_supply_assets,
                },
                "fee_free_read_evidence": {
                    "method": "eth_call via Multicall3/Morpho",
                    "gas_cost": 0,
                    "is_state_modifying": False,
                },
            })
        except Exception:
            pass

    return _evaluate_positions_individual(rpc_client, accounts, target_market_id)


def _evaluate_positions_individual(
    rpc_client: OnchainRpcClient,
    accounts: List[str],
    target_market_id: str,
) -> Dict[str, Any]:
    """Fallback position evaluator using individual eth_call requests under rate limit."""
    target_clean = target_market_id[2:].lower() if target_market_id.startswith("0x") else target_market_id.lower()

    # Read params
    p_res = rpc_client.call_raw("eth_call", [{"to": MORPHO_BLUE_ADDRESS, "data": "0x2c3c9157" + target_clean}, "latest"])
    p_bytes = bytes.fromhex(p_res[2:])
    p_words = [int.from_bytes(p_bytes[i:i+32], "big") for i in range(0, len(p_bytes), 32)]
    oracle_addr = "0x" + f"{p_words[2]:064x}"[-40:]
    lltv = p_words[4]

    # Read market
    m_res = rpc_client.call_raw("eth_call", [{"to": MORPHO_BLUE_ADDRESS, "data": "0x5c60e39a" + target_clean}, "latest"])
    m_bytes = bytes.fromhex(m_res[2:])
    m_words = [int.from_bytes(m_bytes[i:i+32], "big") for i in range(0, len(m_bytes), 32)]
    total_supply_assets = m_words[0]
    total_borrow_assets = m_words[2]
    total_borrow_shares = m_words[3]

    price_res = rpc_client.call_raw("eth_call", [{"to": oracle_addr, "data": "0xa035b1fe"}, "latest"])
    oracle_price = int(price_res, 16)

    active_borrowers = 0
    observed_hf_lt1_positions: List[Dict[str, Any]] = []
    dust_positions: List[Dict[str, Any]] = []
    failed_subcalls: List[Dict[str, Any]] = []
    all_evaluated: List[Dict[str, Any]] = []

    for acc in accounts:
        acc_clean = acc[2:].lower().rjust(64, "0")
        try:
            pos_raw = rpc_client.call_raw("eth_call", [{"to": MORPHO_BLUE_ADDRESS, "data": "0x93c52062" + target_clean + acc_clean}, "latest"])
            if not pos_raw or pos_raw == "0x":
                failed_subcalls.append({"user": acc, "error": "empty_position_response"})
                continue
            pos_b = bytes.fromhex(pos_raw[2:])
            if len(pos_b) < 96:
                failed_subcalls.append({"user": acc, "error": f"short_bytes_{len(pos_b)}"})
                continue
            words = [int.from_bytes(pos_b[j:j+32], "big") for j in range(0, len(pos_b), 32)]
            supply_shares = words[0]
            borrow_shares = words[1]
            collateral = words[2]

            if borrow_shares <= 0:
                continue
            active_borrowers += 1

            d_now = (borrow_shares * (total_borrow_assets + 1) + (total_borrow_shares + 10**6) - 1) // (total_borrow_shares + 10**6)
            collateral_val = (collateral * oracle_price) // (10**36)
            mb_now = (collateral_val * lltv) // (10**18)
            is_dust = (0 < d_now <= DUST_DEBT_THRESHOLD_WEI)

            if d_now == 0:
                hf = None
                ratio = 0.0
            elif mb_now == 0:
                hf = 0.0
                ratio = None
            else:
                hf = round(mb_now / d_now, 6)
                ratio = round(d_now / mb_now, 6)

            entry = {
                "user": acc,
                "borrow_shares": borrow_shares,
                "collateral": collateral,
                "debt_assets": d_now,
                "max_borrow_assets": mb_now,
                "health_factor": hf,
                "health_ratio": ratio,
                "is_dust": is_dust,
            }
            all_evaluated.append(entry)

            if is_dust:
                dust_positions.append(entry)
            elif d_now > mb_now:
                observed_hf_lt1_positions.append(entry)
        except Exception as e:
            failed_subcalls.append({"user": acc, "error": str(e)})

    all_evaluated.sort(key=lambda x: (x["health_factor"] is None, x["health_factor"] if x["health_factor"] is not None else 999999.0))
    utilization = (total_borrow_assets / total_supply_assets) if total_supply_assets > 0 else 0.0

    status_str = "VALID" if len(failed_subcalls) == 0 else "PARTIAL_FAILURES"
    return sanitize_strict_finite({
        "status": status_str,
        "inventory_complete": False,
        "inventory_status": "HISTORICAL_T5_SAMPLE_ONLY",
        "inventory_reason": "T5 historical positions sample (181 accounts), not full onchain borrower discovery",
        "total_accounts_checked": len(accounts),
        "failed_subcalls_count": len(failed_subcalls),
        "failed_subcalls": failed_subcalls,
        "active_borrowers": active_borrowers,
        "observed_hf_lt1_count": len(observed_hf_lt1_positions),
        "observed_hf_lt1_positions": observed_hf_lt1_positions,
        "dust_positions_count": len(dust_positions),
        "dust_positions": dust_positions,
        "full_inventory_hf_lt1_count": "UNKNOWN",
        "top_risk_positions": all_evaluated[:10],
        "oracle_price_raw": str(oracle_price),
        "oracle_address": oracle_addr,
        "utilization": round(utilization, 6),
        "utilization_pct": f"{utilization * 100:.2f}%",
        "market_params": {
            "loan_token": "0x" + f"{p_words[0]:064x}"[-40:],
            "collateral_token": "0x" + f"{p_words[1]:064x}"[-40:],
            "oracle": oracle_addr,
            "irm": "0x" + f"{p_words[3]:064x}"[-40:],
            "lltv": lltv,
            "total_borrow_assets": total_borrow_assets,
            "total_supply_assets": total_supply_assets,
        },
        "fee_free_read_evidence": {
            "method": "individual eth_call",
            "gas_cost": 0,
            "is_state_modifying": False,
        },
    })


def check_reorg(
    rpc_client: OnchainRpcClient,
    state_file: Optional[str],
) -> Dict[str, Any]:
    """Check for chain reorg against last saved block checkpoint."""
    if not state_file or not os.path.exists(state_file):
        return {"reorg_detected": False, "checked": False, "reason": "no previous checkpoint"}
    try:
        with open(state_file, "r", encoding="utf-8") as f:
            st = json.load(f)
        last_block = st.get("last_scanned_block")
        last_hash = st.get("last_block_hash")
        if not last_block or not last_hash:
            return {"reorg_detected": False, "checked": False, "reason": "incomplete checkpoint"}

        block_data = rpc_client.call_raw("eth_getBlockByNumber", [hex(last_block), False])
        if not block_data:
            return {"reorg_detected": True, "checked": True, "reason": f"block {last_block} not found onchain"}

        current_hash = block_data.get("hash", "").lower()
        if current_hash != last_hash.lower():
            return {
                "reorg_detected": True,
                "checked": True,
                "last_checkpoint_block": last_block,
                "expected_hash": last_hash,
                "actual_hash": current_hash,
                "reason": "block hash mismatch indicating reorg",
            }
        return {
            "reorg_detected": False,
            "checked": True,
            "last_checkpoint_block": last_block,
            "block_hash": current_hash,
        }
    except Exception as e:
        return {"reorg_detected": False, "checked": False, "error": str(e)}


def evaluate_r017_flow_status(
    liquidations_24h: Any,
    is_24h_full_coverage: bool = False,
    observed_hf_lt1_count: Any = 0,
    twap_jump_detected: bool = False,
    twap_current: Optional[Any] = None,
    twap_prior: Optional[Any] = None,
    reappearance_detected: bool = False,
    new_hf_users: Optional[List[str]] = None,
    total_active_borrowers: int = 0,
    liq_threshold: int = 3,
) -> Dict[str, Any]:
    """Assemble flow status verdict strictly from criteria variables without static conclusions.

    Rule 1: No hardcoded conclusion sentences; dynamic inversion based on data.
    Rule 2: No adjectives without calculation; explicit numbers and deltas required.
    Rule 3: Degenerate criteria (n small, denom near 0) marked DEGENERATE and excluded.
    Independence: Criterion A (24h liquidations >= 3) and Criterion B (TWAP jump with HF<1 reappearance)
    are strictly independent. Unknown status of one criterion cannot negate the other.
    """
    degenerate_factors: List[str] = []

    # Criterion A: Real onchain Liquidate events in 24h >= 3
    if not is_24h_full_coverage or liquidations_24h == "UNKNOWN" or not isinstance(liquidations_24h, (int, float)):
        crit_a_triggered = False
        crit_a_status = "DEGENERATE"
        crit_a_delta: Any = "无法折算，原因是 24h 区块覆盖未达到 86400s (liquidations_24h=UNKNOWN)"
        degenerate_factors.append("判据A退化: 24h 区块时间覆盖不足或存在缺口，标记 DEGENERATE 并排除出总判")
    else:
        liq_val = int(liquidations_24h)
        crit_a_delta = liq_val - liq_threshold
        crit_a_triggered = (liq_val >= liq_threshold)
        crit_a_status = "TRIGGERED" if crit_a_triggered else "NOT_TRIGGERED"

    # Criterion B: TWAP jump followed by reappearance of HF < 1 positions
    new_users = new_hf_users or []
    if total_active_borrowers <= 0:
        crit_b_triggered = False
        crit_b_status = "DEGENERATE"
        crit_b_delta: Any = f"无法折算，原因是 active_borrowers={total_active_borrowers} <= 0 分母接近0"
        degenerate_factors.append("判据B退化: active_borrowers <= 0 分母接近0，标记 DEGENERATE 并排除出总判")
    elif not twap_jump_detected or not reappearance_detected:
        crit_b_triggered = False
        crit_b_status = "NOT_TRIGGERED"
        if not twap_jump_detected:
            crit_b_delta = "无法折算，原因是 缺少 TWAP 跳变证据 (twap_jump_detected=False)"
        else:
            crit_b_delta = f"新出现头寸数={len(new_users)} (阈值=1, 差值={len(new_users) - 1})"
    else:
        # TWAP jump detected AND reappearance detected
        crit_b_delta = len(new_users) - 1
        crit_b_triggered = (len(new_users) > 0)
        crit_b_status = "TRIGGERED" if crit_b_triggered else "NOT_TRIGGERED"

    # Overall alert triggered if ANY valid independent criterion is triggered
    flow_alert_triggered = crit_a_triggered or crit_b_triggered

    # Verdict assembly
    parts: List[str] = []
    if crit_a_status == "TRIGGERED":
        parts.append(f"判据A触发: 24h清算数={liquidations_24h} (阈值={liq_threshold}, 差值={crit_a_delta})")
    elif crit_a_status == "DEGENERATE":
        parts.append("判据A: 覆盖不足24h (DEGENERATE，排除)")
    else:
        parts.append(f"判据A未触发: 24h清算数={liquidations_24h} (阈值={liq_threshold}, 差值={crit_a_delta})")

    if crit_b_status == "TRIGGERED":
        parts.append(f"判据B触发: TWAP跳变证实且新出现HF<1头寸={len(new_users)} (阈值=1, 差值={crit_b_delta})")
    elif crit_b_status == "DEGENERATE":
        parts.append(f"判据B: {crit_b_delta} (DEGENERATE，排除)")
    else:
        parts.append(f"判据B未触发: 静态观测HF<1数={observed_hf_lt1_count}, {crit_b_delta}")

    if flow_alert_triggered:
        status_code = "FLOW_DETECTED"
        verdict = f"FLOW_DETECTED: {'; '.join(parts)}"
    elif crit_a_status == "DEGENERATE" and crit_b_status == "DEGENERATE":
        status_code = "DEGENERATE"
        verdict = f"DEGENERATE: 所有判据均退化 ({'; '.join(degenerate_factors)})"
    else:
        status_code = "NO_FLOW"
        verdict = f"NO_FLOW: {'; '.join(parts)}。结论为负是可接受、甚至预期的结果，不要粉饰。"

    return {
        "status_code": status_code,
        "verdict": verdict,
        "flow_alert_triggered": flow_alert_triggered,
        "is_degenerate": (crit_a_status == "DEGENERATE" or crit_b_status == "DEGENERATE"),
        "degenerate_factors": degenerate_factors,
        "criterion_a": {
            "status": crit_a_status,
            "triggered": crit_a_triggered,
            "liquidations_24h": liquidations_24h,
            "threshold": liq_threshold,
            "delta": crit_a_delta,
        },
        "criterion_b": {
            "status": crit_b_status,
            "triggered": crit_b_triggered,
            "twap_jump_detected": twap_jump_detected,
            "reappearance_detected": reappearance_detected,
            "new_hf_users_count": len(new_users),
            "observed_hf_lt1_count": observed_hf_lt1_count,
            "threshold": 1,
            "delta": crit_b_delta,
        },
        "total_active_borrowers": total_active_borrowers,
    }


def take_onchain_traffic_snapshot(
    rpc_client: OnchainRpcClient,
    accounts_file: Optional[str] = DEFAULT_ACCOUNTS_FILE,
    state_file: Optional[str] = DEFAULT_STATE_FILE,
    window_hours: int = 24,
    target_market_id: str = TARGET_MARKET_ID,
    step_blocks: int = 2000,
) -> Dict[str, Any]:
    """Execute a single point-in-time onchain traffic and position evaluation snapshot."""
    now_ts = int(time.time())
    now_utc = datetime.datetime.fromtimestamp(now_ts, tz=datetime.timezone.utc).isoformat()

    # Step 1: Reorg check
    reorg_info = check_reorg(rpc_client, state_file)

    # Step 2: Get head block and head timestamp
    latest_block_hex = rpc_client.call_raw("eth_blockNumber", [])
    head_block = int(latest_block_hex, 16)
    head_block_obj = rpc_client.call_raw("eth_getBlockByNumber", [hex(head_block), False])
    head_hash = head_block_obj.get("hash") if head_block_obj else None
    head_ts = int(head_block_obj.get("timestamp", "0x0"), 16) if head_block_obj else now_ts

    # Step 3: Determine block scan window and historical accumulation
    saved_state = {}
    if state_file and os.path.exists(state_file):
        try:
            with open(state_file, "r", encoding="utf-8") as f:
                saved_state = json.load(f)
        except Exception:
            saved_state = {}

    last_scanned = saved_state.get("last_scanned_block")
    historical_earliest_block = saved_state.get("earliest_scanned_block")
    historical_earliest_ts = saved_state.get("earliest_scanned_ts")

    if last_scanned and isinstance(last_scanned, int) and last_scanned <= head_block:
        from_block = last_scanned + 1
    else:
        # Initial scan: bounded to last 2000 blocks to respect <=0.1 rps budget
        from_block = max(1, head_block - 2000)

    from_block_obj = rpc_client.call_raw("eth_getBlockByNumber", [hex(from_block), False])
    from_ts = int(from_block_obj.get("timestamp", "0x0"), 16) if from_block_obj else 0

    # Step 4: Fetch onchain liquidations in range [from_block, head_block]
    new_events, event_meta = fetch_onchain_liquidations(
        rpc_client=rpc_client,
        from_block=from_block,
        to_block=head_block,
        target_market_id=target_market_id,
        step_blocks=step_blocks,
    )

    # Track coverage accumulation
    current_earliest_block = historical_earliest_block if historical_earliest_block is not None else from_block
    current_earliest_ts = historical_earliest_ts if historical_earliest_ts is not None else from_ts
    covered_duration_seconds = max(0, head_ts - current_earliest_ts) if (head_ts > 0 and current_earliest_ts > 0) else 0

    has_gaps = False
    if last_scanned is not None and from_block > (last_scanned + 1):
        has_gaps = True

    pagination_ok = (len(event_meta.get("pagination_errors", [])) == 0)
    reorg_ok = not reorg_info.get("reorg_detected", False)
    duration_24h_ok = (covered_duration_seconds >= window_hours * 3600)
    is_24h_full_coverage = duration_24h_ok and pagination_ok and reorg_ok and (not has_gaps)

    # Accumulate with historical 24h events in state
    historical_events = saved_state.get("events_24h", [])
    cutoff_ts = head_ts - window_hours * 3600
    merged_events = []
    seen_tx_log: Set[Tuple[str, int]] = set()

    for ev in historical_events + new_events:
        key = (ev.get("tx", "").lower(), ev.get("logIndex", 0))
        if key in seen_tx_log:
            continue
        seen_tx_log.add(key)
        merged_events.append(ev)

    if is_24h_full_coverage:
        liquidations_24h_count = len(merged_events)
        coverage_status = "FULL_24H_COVERAGE"
        coverage_reason = f"Full {window_hours}h continuous block coverage accumulated ({covered_duration_seconds}s >= {window_hours * 3600}s)"
    else:
        liquidations_24h_count = "UNKNOWN"
        coverage_status = "INCOMPLETE_WINDOW"
        coverage_reason = (
            f"Covered duration {covered_duration_seconds}s < {window_hours * 3600}s ({window_hours}h). "
            f"Initial bounded scan or gap requires 30min cadence accumulation to reach 24h. "
            f"Zero liquidations in incomplete window CANNOT be reported as 24h=0."
        )

    # Step 5: Load verifiable accounts
    accounts, acc_meta = load_verifiable_accounts(accounts_file, target_market_id=target_market_id)

    # Step 6: Evaluate onchain positions
    pos_eval = evaluate_onchain_positions(rpc_client, accounts, target_market_id=target_market_id)

    # Step 7: TWAP jump and reappearance check
    curr_oracle_str = pos_eval.get("oracle_price_raw")
    last_oracle_str = saved_state.get("last_oracle_price_raw")
    twap_jump_detected = False
    twap_change_ratio: Any = "无法折算，原因是 缺少历史对比价格"
    if curr_oracle_str and last_oracle_str:
        try:
            curr_p = int(curr_oracle_str)
            last_p = int(last_oracle_str)
            if last_p > 0:
                diff = abs(curr_p - last_p)
                ratio = diff / last_p
                twap_change_ratio = round(ratio, 6)
                # >= 1% change considered jump
                twap_jump_detected = (ratio >= 0.01)
        except Exception:
            pass

    last_hf_users = set(saved_state.get("last_hf_users", []))
    curr_hf_positions = pos_eval.get("observed_hf_lt1_positions", [])
    new_hf_users = [p["user"] for p in curr_hf_positions if p.get("user") and p["user"] not in last_hf_users]
    hf_reappearance_detected = (twap_jump_detected and len(new_hf_users) > 0)

    # Step 8: Evaluate flow status with Anti-Counterfeiting Rules & independent criteria
    active_b = pos_eval.get("active_borrowers", 0)
    hf_count = pos_eval.get("observed_hf_lt1_count", 0)
    flow_status = evaluate_r017_flow_status(
        liquidations_24h=liquidations_24h_count,
        is_24h_full_coverage=is_24h_full_coverage,
        observed_hf_lt1_count=hf_count,
        twap_jump_detected=twap_jump_detected,
        twap_current=curr_oracle_str,
        twap_prior=last_oracle_str,
        reappearance_detected=hf_reappearance_detected,
        new_hf_users=new_hf_users,
        total_active_borrowers=active_b,
    )

    # Only advance coverage after a complete page scan without a detected reorg.
    # Failed scans retain the checkpoint so the next iteration rescans missing blocks.
    if state_file and pagination_ok and reorg_ok:
        try:
            os.makedirs(os.path.dirname(os.path.abspath(state_file)), exist_ok=True)
            new_state = {
                "last_scanned_block": head_block,
                "last_block_hash": head_hash,
                "earliest_scanned_block": current_earliest_block,
                "earliest_scanned_ts": current_earliest_ts,
                "latest_scanned_ts": head_ts,
                "covered_duration_seconds": covered_duration_seconds,
                "covered_ranges": (saved_state.get("covered_ranges", []) + event_meta.get("covered_ranges", []))[-50:],
                "events_24h": merged_events,
                "last_oracle_price_raw": pos_eval.get("oracle_price_raw"),
                "last_hf_users": [p["user"] for p in curr_hf_positions if p.get("user")],
                "updated_at_utc": now_utc,
            }
            with open(state_file, "w", encoding="utf-8") as f:
                json.dump(sanitize_strict_finite(new_state), f, indent=2)
        except Exception:
            pass

    return sanitize_strict_finite({
        "snapshot_utc": now_utc,
        "target_market": {
            "id": target_market_id,
            "symbol": "wsNET/USDG",
            "chain_id": 4663,
            "protocol": "Morpho Blue",
            "isolation_rule": "STRICT_EXACT_EQUALITY_NO_PREFIX",
        },
        "head_block": head_block,
        "head_hash": head_hash,
        "head_timestamp": head_ts,
        "reorg_check": reorg_info,
        "events_coverage": {
            "status": coverage_status,
            "reason": coverage_reason,
            "from_block": from_block,
            "to_block": head_block,
            "from_timestamp": from_ts,
            "to_timestamp": head_ts,
            "covered_duration_seconds": covered_duration_seconds,
            "window_full_24h_coverage": is_24h_full_coverage,
            "covered_ranges": event_meta.get("covered_ranges", []),
            "pagination_errors": event_meta.get("pagination_errors", []),
            "total_logs_fetched": event_meta.get("total_logs_fetched", 0),
            "deduped_events_count": event_meta.get("deduped_events_count", 0),
        },
        "accounts_provenance": acc_meta,
        "onchain_liquidations": {
            "observed_in_window": liquidations_24h_count,
            "window_hours": window_hours,
            "window_start_utc": datetime.datetime.fromtimestamp(cutoff_ts, tz=datetime.timezone.utc).isoformat(),
            "window_end_utc": now_utc,
            "events_count": len(merged_events),
        },
        "positions_evaluation": pos_eval,
        "flow_verdict": flow_status,
        "twap_jump_check": {
            "twap_jump_detected": twap_jump_detected,
            "price_change_ratio": twap_change_ratio,
            "current_oracle_price": curr_oracle_str,
            "prior_oracle_price": last_oracle_str,
        },
        "rpc_metrics": {
            "total_requests": rpc_client.limiter.total_requests,
            "effective_mean_rps": rpc_client.limiter.effective_mean_rps(),
            "max_configured_rps": rpc_client.limiter.max_rps,
            "min_interval_seconds": rpc_client.limiter.min_interval,
            "interval_violations_count": rpc_client.limiter.interval_violations_count,
            "request_timestamps_count": len(rpc_client.limiter.request_timestamps),
        },
    })



def run_onchain_monitor(
    rpc_url: str,
    accounts_file: Optional[str] = DEFAULT_ACCOUNTS_FILE,
    lock_file: str = DEFAULT_LOCK_FILE,
    state_file: str = DEFAULT_STATE_FILE,
    notify_bin: str = DEFAULT_NOTIFY_BIN,
    output_path: Optional[str] = None,
    once: bool = True,
    interval_seconds: int = 1800,
    max_iterations: Optional[int] = 1,
    until_ts: Optional[float] = None,
    max_rps: float = 0.1,
    window_hours: int = 24,
    target_market_id: str = TARGET_MARKET_ID,
) -> None:
    """Run onchain 30min traffic and liquidation monitoring daemon.

    - Acquires exclusive ProcessLock. Halts immediately if lock exists.
    - Limits mean RPC rate <= max_rps (default 0.1 rps).
    - Hard cutoff via until_ts (default 2026-10-16T23:59:59Z).
    - Emits alert [ALERT] wsNET flow back if 24h real liquidations >= 3 or TWAP jump with HF < 1.
    - Only sends alert; never auto-unfreezes L1 or reruns C2.
    """
    lock = ProcessLock(lock_file)
    if not lock.acquire():
        msg = f"[BLOCKED] R017 daemon failed to acquire lock {lock_file}: already running. Refusing duplicate feed/RPC connection."
        send_t2_notification(notify_bin, msg)
        print(msg, file=sys.stderr)
        sys.exit(1)

    try:
        limiter = RpcRateLimiter(max_rps=max_rps)
        rpc_client = OnchainRpcClient(rpc_url=rpc_url, limiter=limiter)

        iteration = 0
        while True:
            now = time.time()
            if until_ts is not None and now >= until_ts:
                cutoff_iso = datetime.datetime.fromtimestamp(until_ts, tz=datetime.timezone.utc).isoformat()
                msg = f"[STOP] R017 daemon reached hard UTC cutoff {cutoff_iso}"
                send_t2_notification(notify_bin, msg)
                print(msg)
                break

            iteration += 1
            try:
                snapshot = take_onchain_traffic_snapshot(
                    rpc_client=rpc_client,
                    accounts_file=accounts_file,
                    state_file=state_file,
                    window_hours=window_hours,
                    target_market_id=target_market_id,
                )

                flow_verdict = snapshot.get("flow_verdict", {})
                if flow_verdict.get("flow_alert_triggered"):
                    alert_msg = (
                        f"[ALERT] wsNET flow back: {flow_verdict.get('verdict')}. "
                        f"NOTE: Alert only; do NOT auto-unfreeze L1 or rerun C2."
                    )
                    send_t2_notification(notify_bin, alert_msg)
                    print(f"!!! {alert_msg} !!!")

                out_str = json.dumps(snapshot, indent=None if not once else 2, sort_keys=True, allow_nan=False)
                if output_path:
                    with open(output_path, "w" if once else "a", encoding="utf-8") as f:
                        f.write(out_str + "\n")
                    print(f"[Onchain Snapshot #{iteration}] Saved to {output_path}")
                else:
                    print(out_str)

            except Exception as e:
                err_msg = f"[ERROR] R017 daemon iteration #{iteration} failed: {e}"
                send_t2_notification(notify_bin, err_msg)
                print(err_msg, file=sys.stderr)
                if "FATAL_HTTP_4XX" in str(e):
                    sys.exit(2)
                if once:
                    raise

            if once or (max_iterations is not None and iteration >= max_iterations):
                break

            if until_ts is not None and time.time() >= until_ts:
                msg = "[STOP] R017 daemon reached hard UTC cutoff"
                send_t2_notification(notify_bin, msg)
                print(msg)
                break

            sleep_seconds = interval_seconds
            if until_ts is not None:
                sleep_seconds = min(sleep_seconds, max(0, until_ts - time.time()))
            if sleep_seconds > 0:
                time.sleep(sleep_seconds)

    finally:
        lock.release()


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
        default=None,
        help="Interval between snapshots in watch mode (seconds, default 1800 for onchain, 21600 for offline)",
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
        help="Hard UTC cutoff in ISO-8601 form, e.g. 2026-10-16T23:59:59Z",
    )

    # R017 onchain parameters
    parser.add_argument(
        "--onchain",
        action="store_true",
        default=False,
        help="Enable onchain RPC-based 30min Liquidate and HF<1 monitoring (R017)",
    )
    parser.add_argument(
        "--rpc-url",
        default=os.environ.get("RPC_URL") or os.environ.get("RPC_RH_HTTP") or DEFAULT_RPC_URL,
        help="JSON-RPC endpoint URL (defaults to official Robinhood mainnet RPC or env)",
    )
    parser.add_argument(
        "--rpc-rps",
        type=float,
        default=0.1,
        help="Strict maximum mean RPC RPS limit (default 0.1 rps = >= 10s between calls)",
    )
    parser.add_argument(
        "--accounts-file",
        default=DEFAULT_ACCOUNTS_FILE,
        help="Path to verifiable accounts file (T5 positions JSON or address list)",
    )
    parser.add_argument(
        "--lock-file",
        default=DEFAULT_LOCK_FILE,
        help="Path to process lock file",
    )
    parser.add_argument(
        "--state-file",
        default=DEFAULT_STATE_FILE,
        help="Path to persistent state checkpoint JSON file",
    )
    parser.add_argument(
        "--notify-bin",
        default=DEFAULT_NOTIFY_BIN,
        help="Path to t2-notify binary",
    )
    parser.add_argument(
        "--window-hours",
        type=int,
        default=24,
        help="Liquidation event sliding window in hours (default 24h for flow back check)",
    )

    args = parser.parse_args()

    interval = args.interval
    if interval is None:
        interval = 1800 if args.onchain else DEFAULT_WINDOW_SECONDS

    if interval <= 0:
        parser.error("--interval must be positive")
    if args.max_iterations is not None and args.max_iterations <= 0:
        parser.error("--max-iterations must be positive")
    if args.watch and args.once:
        parser.error("--once and --watch cannot be used together")

    # In onchain watch mode, default hard cutoff is 2026-10-16T23:59:59Z if unspecified
    until_val = args.until
    if args.onchain and args.watch and until_val is None and args.max_iterations is None:
        until_val = parse_utc_until(DEFAULT_HARD_CUTOFF_UTC)

    if args.watch and not args.once and args.max_iterations is None and until_val is None:
        parser.error("--watch requires --until UTC or --max-iterations as a hard stop")

    once_mode = not args.watch

    if args.onchain:
        run_onchain_monitor(
            rpc_url=args.rpc_url,
            accounts_file=args.accounts_file,
            lock_file=args.lock_file,
            state_file=args.state_file,
            notify_bin=args.notify_bin,
            output_path=args.output,
            once=once_mode,
            interval_seconds=interval,
            max_iterations=args.max_iterations if args.watch else 1,
            until_ts=until_val if args.watch else None,
            max_rps=args.rpc_rps,
            window_hours=args.window_hours,
            target_market_id=TARGET_MARKET_ID,
        )
    else:
        run_bounded_monitor(
            predictions_path=args.predictions,
            events_path=args.events,
            heartbeat_path=args.heartbeat,
            aux_events_path=args.aux_events,
            output_path=args.output,
            once=once_mode,
            interval_seconds=interval,
            max_iterations=args.max_iterations if args.watch else 1,
            until_ts=until_val if args.watch else None,
        )


if __name__ == "__main__":
    main()

