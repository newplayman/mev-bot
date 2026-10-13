#!/usr/bin/env python3
"""P5 S0 Candidate Loop: continuous observer ingestion -> pricer cache -> opportunity candidates.

Offline-first daemon designed to run on the new box (c2 deployment).
Checks run_7d/out/positions_liq.jsonl every POLL seconds, increments file offset,
invokes position_pricer_b for sized quotes, builds opportunity templates, writes
candidates.jsonl for s0_continuous, tracks stats and heartbeats, respects S0_STOP.
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import os
import sys
import threading
import time
import traceback
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

# Ensure tools/base_liq is on sys.path so 'research' can be imported both directly and as package
_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

try:
    from research import g1_hf_evaluation as ghe
    from research import opportunity_generator as og
    from research import position_pricer_b as pb
    from research import watchlist_precompute as wp
    from research.route_quote_producer import GateTrip, RpcFailure, SerializedRpc
    from research.schema_validation import (
        SchemaValidationError,
        emit_schema_alert,
        observer_issues,
        read_registry,
        s0_candidate_issues,
        validate_or_alert,
    )
except ModuleNotFoundError:
    import g1_hf_evaluation as ghe
    import opportunity_generator as og
    import position_pricer_b as pb
    import watchlist_precompute as wp
    from route_quote_producer import GateTrip, RpcFailure, SerializedRpc
    from schema_validation import (
        SchemaValidationError,
        emit_schema_alert,
        observer_issues,
        read_registry,
        s0_candidate_issues,
        validate_or_alert,
    )


DEFAULT_POLL_INTERVAL = 2.0
DEFAULT_MAX_QUOTE_AGE_BLOCKS = 5
DEFAULT_MAX_RPS = 3.0
DEFAULT_PER_POSITION_BUDGET = 120
DUMMY_TO_ADDRESS = "0x0000000000000000000000000000000000000001"
DUMMY_DATA = "0x"


def count_lines_up_to_offset(filepath: Path, target_offset: int) -> int:
    """Accurately count number of newlines up to target_offset in file."""
    if target_offset <= 0 or not filepath.is_file():
        return 0
    cnt = 0
    with filepath.open("rb") as f:
        remaining = target_offset
        while remaining > 0:
            chunk = f.read(min(remaining, 65536))
            if not chunk:
                break
            cnt += chunk.count(b"\n")
            remaining -= len(chunk)
    return cnt


def load_offset(offset_file: Path) -> int:
    if not offset_file.is_file():
        return 0
    try:
        content = offset_file.read_text(encoding="utf-8").strip()
        data = json.loads(content)
        if isinstance(data, dict):
            return int(data.get("offset", 0))
        return int(data)
    except Exception:
        return 0


def save_offset(offset_file: Path, offset: int, line_count: int = 0) -> None:
    offset_file.parent.mkdir(parents=True, exist_ok=True)
    temp_file = offset_file.with_name(f"{offset_file.name}.tmp.{os.getpid()}")
    data = {
        "offset": offset,
        "line_count": line_count,
        "updated_at_utc": datetime.now(timezone.utc).isoformat(),
    }
    with temp_file.open("w", encoding="utf-8") as f:
        f.write(json.dumps(data, indent=2) + "\n")
        f.flush()
        os.fsync(f.fileno())
    temp_file.replace(offset_file)
    try:
        dfd = os.open(str(offset_file.parent), os.O_RDONLY)
        try:
            os.fsync(dfd)
        finally:
            os.close(dfd)
    except Exception:
        pass


def read_new_positions(
    positions_file: Path,
    current_offset: int,
    alert_file: Path | None = None,
    hf_ledger: Any | None = None,
) -> tuple[list[dict[str, Any]], int, int]:
    """Read new lines starting from current_offset with schema validation."""
    if not positions_file.is_file():
        return [], current_offset, 0

    new_rows: list[dict[str, Any]] = []
    file_size = positions_file.stat().st_size
    if file_size < current_offset:
        # File was truncated or rotated; reset to 0
        current_offset = 0

    new_offset = current_offset
    read_lines = 0
    base_line_no = count_lines_up_to_offset(positions_file, current_offset)

    with positions_file.open("r", encoding="utf-8") as stream:
        stream.seek(current_offset)
        line_no = base_line_no
        while True:
            line_start = stream.tell()
            line = stream.readline()
            if not line:
                break
            line_no += 1
            line_end = stream.tell()
            stripped = line.strip()
            if not stripped:
                new_offset = line_end
                continue
            try:
                row = json.loads(stripped)
            except json.JSONDecodeError as exc:
                emit_schema_alert(
                    positions_file,
                    line_no,
                    [f"invalid JSON: {exc.msg}"],
                    alert_file,
                )
                if hf_ledger is not None:
                    c_hash = hashlib.sha256(line.encode("utf-8")).hexdigest()
                    rec = {
                        "schema_version": 1,
                        "record_id": f"unknown:unknown:UNKNOWN:{c_hash}:{line_start}",
                        "market_id": "unknown",
                        "borrower": "unknown",
                        "observer_block": "UNKNOWN",
                        "source_file": str(positions_file.resolve()),
                        "source_line": line_no,
                        "source_offset": line_start,
                        "source_sha": c_hash,
                        "observer_hf_at_b0": "UNKNOWN",
                        "state_block": "UNKNOWN",
                        "current_state_hf": "UNKNOWN",
                        "repay_usd": "UNKNOWN",
                        "route_depth_usd": "UNKNOWN",
                        "est_profit_usd": "UNKNOWN",
                        "loan_token_usd": "UNKNOWN",
                        "gas_cost_usd": "UNKNOWN",
                        "strategy_thresholds": {},
                        "exclusion_reasons": ["invalid_schema"],
                        "quote_status": "invalid_schema",
                        "budget_requested": "UNKNOWN",
                        "budget_used": "UNKNOWN",
                        "budget_limit": 120,
                        "sendable": False,
                        "evaluated_at_utc": datetime.now(timezone.utc).isoformat(),
                        "evaluation_status": "UNKNOWN",
                    }
                    try:
                        hf_ledger.append_record(rec)
                    except Exception as exc:
                        raise ghe.LedgerWriteError("Fail-closed: diagnostic ledger write failed") from exc
                raise SchemaValidationError(f"{positions_file}:{line_no}: invalid JSON")

            # Validate against schema
            try:
                validate_or_alert(row, observer_issues, positions_file, line_no, alert_file)
            except SchemaValidationError:
                if hf_ledger is not None:
                    c_hash = hashlib.sha256(line.encode("utf-8")).hexdigest()
                    rec = {
                        "schema_version": 1,
                        "record_id": f"unknown:unknown:UNKNOWN:{c_hash}:{line_start}",
                        "market_id": str(row.get("market_id", "unknown")).lower(),
                        "borrower": str(row.get("borrower", "unknown")).lower(),
                        "observer_block": row.get("first_liq_block_B0", "UNKNOWN"),
                        "source_file": str(positions_file.resolve()),
                        "source_line": line_no,
                        "source_offset": line_start,
                        "source_sha": c_hash,
                        "observer_hf_at_b0": row.get("hf_at_b0", "UNKNOWN"),
                        "state_block": "UNKNOWN",
                        "current_state_hf": "UNKNOWN",
                        "repay_usd": "UNKNOWN",
                        "route_depth_usd": "UNKNOWN",
                        "est_profit_usd": "UNKNOWN",
                        "loan_token_usd": "UNKNOWN",
                        "gas_cost_usd": "UNKNOWN",
                        "strategy_thresholds": {},
                        "exclusion_reasons": ["invalid_schema"],
                        "quote_status": "invalid_schema",
                        "budget_requested": "UNKNOWN",
                        "budget_used": "UNKNOWN",
                        "budget_limit": 120,
                        "sendable": False,
                        "evaluated_at_utc": datetime.now(timezone.utc).isoformat(),
                        "evaluation_status": "UNKNOWN",
                    }
                    try:
                        hf_ledger.append_record(rec)
                    except Exception as exc:
                        raise ghe.LedgerWriteError("Fail-closed: diagnostic ledger write failed") from exc
                raise

            row["_line_start_offset"] = line_start
            row["_line_end_offset"] = line_end
            row["_input_line_no"] = line_no
            row["_raw_line"] = line
            new_rows.append(row)
            new_offset = line_end
            read_lines += 1

    return new_rows, new_offset, read_lines


def write_heartbeat(
    heartbeat_file: Path,
    loop_index: int,
    status: str,
    extra: dict[str, Any] | None = None,
) -> None:
    heartbeat_file.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "loop_index": loop_index,
        "status": status,
        "utc": datetime.now(timezone.utc).isoformat(),
    }
    if extra:
        payload.update(extra)
    temp_file = heartbeat_file.with_name(f"{heartbeat_file.name}.tmp.{os.getpid()}")
    with temp_file.open("w", encoding="utf-8") as f:
        f.write(json.dumps(payload, indent=2) + "\n")
        f.flush()
        os.fsync(f.fileno())
    temp_file.replace(heartbeat_file)


def append_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    if not rows:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as stream:
        for row in rows:
            stream.write(json.dumps(row, sort_keys=True, separators=(",", ":")) + "\n")
        stream.flush()
        os.fsync(stream.fileno())


def template_to_candidate(template: dict[str, Any], default_to: str = DUMMY_TO_ADDRESS) -> dict[str, Any]:
    """Ensure a generated template has all fields required by s0_candidate_issues."""
    cand = dict(template)
    quote_block = int(template.get("quote_block", 0))
    signal_block = int(template.get("signal_block", quote_block))

    defaults = {
        "signal_block": signal_block,
        "signal_fb_index": int(template.get("signal_fb_index", 0)),
        "nonce": int(template.get("nonce", 0)),
        "to": template.get("to") or default_to,
        "data": template.get("data") or DUMMY_DATA,
        "gas": int(template.get("gas", 500000)),
        "max_fee_per_gas": int(template.get("max_fee_per_gas", 50000000)),
        "max_priority_fee_per_gas": int(template.get("max_priority_fee_per_gas", 1000000)),
        "base_fee_per_gas": int(template.get("base_fee_per_gas", 30000000)),
    }
    for key, val in defaults.items():
        if key not in cand or cand[key] is None:
            cand[key] = val
    return cand


def load_watchlist_cache(cache_file: Path | None) -> dict[tuple[str, str], dict[str, Any]]:
    """Load latest watchlist cache indexed by (market_id, borrower)."""
    cache: dict[tuple[str, str], dict[str, Any]] = {}
    if cache_file is None or not cache_file.is_file():
        return cache
    try:
        for line in cache_file.read_text(encoding="utf-8").splitlines():
            stripped = line.strip()
            if not stripped:
                continue
            row = json.loads(stripped)
            mid = str(row.get("market_id", "")).lower()
            borrower = str(row.get("borrower", "")).lower()
            if mid and borrower:
                prev = cache.get((mid, borrower))
                if prev is None or int(row.get("quote_block", -1)) >= int(prev.get("quote_block", -1)):
                    cache[(mid, borrower)] = row
    except Exception:
        pass
    return cache


def run_pricer_for_position(
    position: dict[str, Any],
    pricer_cache_file: Path,
    pool_cache_file: Path,
    rpc_log_file: Path,
    registry_file: Path | None,
    checkpoint_dir: Path,
    rpc_client: Any,
    max_requests: int = DEFAULT_PER_POSITION_BUDGET,
) -> list[dict[str, Any]]:
    """Invoke position_pricer_b for a single observer row and return generated cache rows."""
    mid = position["market_id"]
    borrower = position["borrower"]
    state_block = int(position["first_liq_block_B0"])

    watch = [position] if float(position["hf_at_b0"]) < pb.HF_WATCH_MAX else []
    if not watch:
        return []

    hints: dict[str, Any] = {}
    symbols: dict[str, Any] = {}
    if registry_file and registry_file.is_file():
        try:
            # Check if it is a JSON object with 'markets' list
            reg_content = registry_file.read_text(encoding="utf-8").strip()
            if reg_content.startswith("{"):
                parsed = json.loads(reg_content)
                markets_list = parsed.get("markets", [])
                for row in markets_list:
                    if "market_params" in row and "market_id" in row:
                        p = row["market_params"]
                        params = pb.pa.MarketParams(
                            p["loan_token"].lower(),
                            p["collateral_token"].lower(),
                            p["oracle"].lower(),
                            p["irm"].lower(),
                            int(p["lltv"]),
                        )
                        reg_mid = row["market_id"].lower()
                        if pb.pa.market_id(params).lower() == reg_mid:
                            hints[reg_mid] = params
                        symbols[reg_mid] = p
            else:
                hints = pb._load_hints(registry_file)
                symbols = pb._load_registry_symbols(registry_file)
        except Exception:
            hints = {}
            symbols = {}

    # c2 fix: per-position checkpoint — a block-only key made later positions in the same block reuse a state without them.
    checkpoint = checkpoint_dir / f"checkpoint_{state_block}_{mid.lower()[:10]}_{borrower[:10]}.json"
    producer = pb.QuoteProducer(
        rpc_client,
        runtime_dir=checkpoint_dir,
        registry_out=checkpoint_dir / "unused",
        quotes_out=pricer_cache_file,
        pool_cache_path=pool_cache_file,
        pool_ttl_s=pb.POOL_TTL_S,
    )

    block_checkpoint = checkpoint_dir / f"checkpoint_{state_block}.json"
    if not checkpoint.is_file() and block_checkpoint.is_file():
        # Reuse a block-level state only if it actually contains this position (else recollect).
        try:
            legacy = json.loads(block_checkpoint.read_text(encoding="utf-8"))
            if any(str(x.get("market_id", "")).lower() == mid.lower() and str(x.get("borrower", "")).lower() == borrower.lower()
                   for x in legacy.get("positions", [])):
                checkpoint = block_checkpoint
        except Exception:
            pass
    if checkpoint.is_file():
        state = json.loads(checkpoint.read_text(encoding="utf-8"))
        if state.get("state_block") != state_block or pb.state_has_read_errors(state):
            state = pb.collect_state(rpc_client, watch, hints, state_block)
            if not pb.state_has_read_errors(state):
                checkpoint.write_text(json.dumps(state, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    else:
        state = pb.collect_state(rpc_client, watch, hints, state_block)
        checkpoint_dir.mkdir(parents=True, exist_ok=True)
        if not pb.state_has_read_errors(state):
            checkpoint.write_text(json.dumps(state, indent=1, sort_keys=True) + "\n", encoding="utf-8")

    producer.current_block_number = state_block
    producer.current_block_tag = state["state_tag"]

    # We quote specifically for this market/borrower
    tmp_out = checkpoint_dir / f"tmp_quote_{mid[:10]}_{borrower[:10]}.jsonl"
    if tmp_out.exists():
        tmp_out.unlink()

    result = pb.quote_positions(
        producer,
        rpc_client,
        state,
        symbols,
        {mid.lower()},
        tmp_out,
        pool_cache_file,
        rpc_log_file,
    )

    if result.get("stop_reason"):
        reason = result["stop_reason"]
        if "GateTrip" in reason or "BudgetExhausted" in reason:
            raise GateTrip(reason)
        if "RpcFailure" in reason:
            raise RpcFailure(reason)

    rows: list[dict[str, Any]] = []
    if tmp_out.is_file():
        for line in tmp_out.read_text(encoding="utf-8").splitlines():
            if line.strip():
                rows.append(json.loads(line))
        tmp_out.unlink()

    return rows


def candidate_loop(
    observer_file: Path,
    offset_file: Path,
    pricer_cache_file: Path,
    candidates_file: Path,
    loop_stats_file: Path,
    heartbeat_file: Path,
    stop_file: Path,
    collateral_registry_file: Path,
    pool_cache_file: Path,
    rpc_log_file: Path,
    checkpoint_dir: Path,
    poll_interval: float = DEFAULT_POLL_INTERVAL,
    max_quote_age_blocks: int = DEFAULT_MAX_QUOTE_AGE_BLOCKS,
    rpc_client: Any = None,
    max_iterations: int | None = None,
    watchlist_cache_file: Path | None = None,
    stop_event: Any = None,
    watch_worker_thread: threading.Thread | None = None,
    watch_ret_codes: dict[str, int] | None = None,
    hf_ledger_file: Path | None = None,
    min_profit_usd: float = 0.0,
) -> int:
    """Core loop function."""
    _global_write_hb = globals()["write_heartbeat"]

    def write_heartbeat(hb_file: Path, idx: int, status: str, extra: dict[str, Any] | None = None) -> None:
        merged = dict(extra or {})
        if watch_worker_thread is not None:
            w_alive = watch_worker_thread.is_alive()
            w_code = watch_ret_codes.get("watchlist") if watch_ret_codes is not None else None
            merged["watch_worker_alive"] = w_alive
            if not w_alive:
                merged["watch_worker_exit_code"] = w_code
                if not (stop_event and stop_event.is_set()) and not stop_file.is_file():
                    sys.stderr.write(f"[candidate_loop] WARN: WatchlistPrecomputeWorker is DEAD (exit_code={w_code})\n")
                    sys.stderr.flush()
        _global_write_hb(hb_file, idx, status, merged)

    if rpc_client is None:
        rpc_client = pb.BudgetedRpc(pb.ENDPOINT, max_requests=DEFAULT_PER_POSITION_BUDGET, max_rps=DEFAULT_MAX_RPS)

    if watchlist_cache_file is None:
        watchlist_cache_file = pricer_cache_file.parent / "watchlist_cache.jsonl"

    ledger: ghe.HFEvaluationLedger | None = None
    if hf_ledger_file is not None:
        ledger = ghe.HFEvaluationLedger(hf_ledger_file)

    current_offset = load_offset(offset_file)
    schema_alert_file = observer_file.with_name(f"{observer_file.name}.schema_alerts.jsonl")
    loop_alert_file = loop_stats_file.with_name("s0_candidate_loop.alerts.jsonl")

    loop_index = 0
    total_lines = count_lines_up_to_offset(observer_file, current_offset)
    checkpoint_dir.mkdir(parents=True, exist_ok=True)

    # Ensure registry exists and is readable
    registry: dict[str, Any] = {}
    if collateral_registry_file.is_file():
        try:
            registry = read_registry(collateral_registry_file)
        except SchemaValidationError:
            raise
        except Exception:
            registry = json.loads(collateral_registry_file.read_text(encoding="utf-8"))

    while True:
        loop_index += 1

        # Check S0_STOP or stop_event
        if (stop_event is not None and stop_event.is_set()) or stop_file.is_file():
            write_heartbeat(
                heartbeat_file,
                loop_index,
                "stopped_by_s0_stop",
                {
                    "line_no": total_lines,
                    "byte_offset": current_offset,
                    "total_lines": total_lines,
                },
            )
            return 0

        # Read new observer lines
        try:
            new_positions, new_offset, read_count = read_new_positions(
                observer_file, current_offset, schema_alert_file, hf_ledger=ledger
            )
        except SchemaValidationError as exc:
            write_heartbeat(
                heartbeat_file,
                loop_index,
                "stopped_schema_validation",
                {"error": str(exc), "line_no": total_lines, "byte_offset": current_offset},
            )
            return 2

        if read_count > 0:
            # Reload registry if file changed/available
            if collateral_registry_file.is_file():
                try:
                    registry = read_registry(collateral_registry_file)
                except Exception:
                    pass

            # Process each new position with watchlist lookup first
            all_new_cache_rows: list[dict[str, Any]] = []
            valid_candidates: list[dict[str, Any]] = []
            cache_hits = 0
            cache_misses = 0
            hit_latencies_ms: list[float] = []

            # Reload watchlist cache at the beginning of processing new rows
            watchlist_cache = load_watchlist_cache(watchlist_cache_file)

            for pos in new_positions:
                pos_start = pos.get("_line_start_offset", current_offset)
                pos_end = pos.get("_line_end_offset", current_offset)
                pos_line_no = pos.get("_input_line_no", total_lines + 1)

                mid = str(pos.get("market_id", "")).lower()
                borrower = str(pos.get("borrower", "")).lower()
                b0 = int(pos.get("first_liq_block_B0", 0))

                pos_raw_line = pos.get("_raw_line", "")
                content_hash = hashlib.sha256(pos_raw_line.encode("utf-8")).hexdigest() if pos_raw_line else ""

                # Track HF < 1 positions entering observer -> S0 prior to filtration
                raw_hf = pos.get("hf_at_b0")
                is_below_1 = False
                if raw_hf is not None:
                    try:
                        is_below_1 = (float(raw_hf) < 1.0)
                    except (ValueError, TypeError):
                        is_below_1 = False

                hf_tracker: Any | None = None
                if ledger is not None and is_below_1:
                    hf_tracker = ghe.HFEvaluationTracker(
                        ledger=ledger,
                        observer_row=pos,
                        source_file=str(observer_file.resolve()),
                        source_line=pos_line_no,
                        source_offset=pos_start,
                        source_sha=content_hash,
                        strategy_thresholds={"min_profit_usd": min_profit_usd, "audit_only": True},
                    )
                    hf_tracker.record_intent()

                # Check S0_STOP during batch
                if (stop_event is not None and stop_event.is_set()) or stop_file.is_file():
                    write_heartbeat(
                        heartbeat_file,
                        loop_index,
                        "stopped_by_s0_stop",
                        {
                            "line_no": total_lines,
                            "byte_offset": current_offset,
                            "current_position": f"{mid}:{borrower}",
                            "total_lines": total_lines,
                        },
                    )
                    return 0

                # Durable per-row budget recovery and state management
                row_budget_file = checkpoint_dir / "current_row_budget.json"
                used_requests = 0
                if row_budget_file.is_file():
                    try:
                        budget_raw = row_budget_file.read_text(encoding="utf-8").strip()
                        if not budget_raw:
                            raise GateTrip("current_row_budget file is empty / truncated")
                        b_data = json.loads(budget_raw)
                        if not isinstance(b_data, dict):
                            raise GateTrip("current_row_budget file schema invalid")
                        b_status = b_data.get("status")
                        if b_status == "in_progress":
                            b_src = b_data.get("source")
                            b_offset = b_data.get("byte_offset")
                            b_hash = b_data.get("content_hash")
                            if b_src == str(observer_file.resolve()) and b_offset == pos_start:
                                if content_hash and b_hash and b_hash != content_hash:
                                    raise SchemaValidationError(f"input line content changed while in progress at offset {pos_start}; failclosed")
                                used_requests = int(b_data.get("attempts_used", 0))
                            else:
                                raise SchemaValidationError(f"durable row budget mismatch: expected offset {b_offset}, got {pos_start}; failclosed")
                    except SchemaValidationError as exc:
                        emit_schema_alert(
                            observer_file,
                            pos_line_no,
                            [f"durable budget schema/content validation failed: {exc}"],
                            loop_alert_file,
                        )
                        write_heartbeat(
                            heartbeat_file,
                            loop_index,
                            "stopped_schema_validation",
                            {"error": str(exc), "line_no": pos_line_no, "byte_offset": pos_start},
                        )
                        return 2
                    except GateTrip:
                        raise
                    except Exception as exc:
                        raise GateTrip(f"failed to read current_row_budget: {exc}") from exc

                def persist_row_state(attempts: int, st: str = "in_progress") -> None:
                    payload = {
                        "source": str(observer_file.resolve()),
                        "byte_offset": pos_start,
                        "line_no": pos_line_no,
                        "content_hash": content_hash,
                        "market_id": mid,
                        "borrower": borrower,
                        "attempts_used": attempts,
                        "max_budget": DEFAULT_PER_POSITION_BUDGET,
                        "status": st,
                        "updated_at_utc": datetime.now(timezone.utc).isoformat(),
                    }
                    tmp_b = row_budget_file.with_name(f"{row_budget_file.name}.tmp.{os.getpid()}")
                    tmp_b.parent.mkdir(parents=True, exist_ok=True)
                    with tmp_b.open("w", encoding="utf-8") as f:
                        f.write(json.dumps(payload, indent=2) + "\n")
                        f.flush()
                        os.fsync(f.fileno())
                    tmp_b.replace(row_budget_file)

                # If previously exhausted 120 across restarts/pauses, terminate as UNKNOWN immediately
                if used_requests >= DEFAULT_PER_POSITION_BUDGET:
                    if hf_tracker is not None:
                        hf_tracker.add_exclusion_reason(ghe.REASON_BUDGET_EXHAUSTED)
                        hf_tracker.finalize(status="UNKNOWN")
                    unknown_record = {
                        "status": "UNKNOWN",
                        "quote_status": "unknown",
                        "market_id": mid,
                        "borrower": borrower,
                        "first_liq_block_B0": b0,
                        "input_line_no": pos_line_no,
                        "input_byte_offset": pos_start,
                        "budget_limit": DEFAULT_PER_POSITION_BUDGET,
                        "budget_used": used_requests,
                        "reason": f"BudgetExhausted: request cap {DEFAULT_PER_POSITION_BUDGET} reached for this round across restarts",
                        "source_ref": "tools/base_liq/research/s0_candidate_loop.py:run_pricer_for_position",
                        "utc": datetime.now(timezone.utc).isoformat(),
                    }
                    append_jsonl(pricer_cache_file, [unknown_record])
                    all_new_cache_rows.append(unknown_record)
                    persist_row_state(used_requests, st="unknown")
                    write_heartbeat(
                        heartbeat_file,
                        loop_index,
                        "budget_exhausted_unknown",
                        {
                            "reason": unknown_record["reason"],
                            "line_no": pos_line_no,
                            "byte_offset": pos_start,
                            "current_position": f"{mid}:{borrower}",
                            "total_lines": total_lines,
                            "budget_remaining": 0,
                            "budget_used": used_requests,
                        },
                    )
                    current_offset = pos_end
                    total_lines = pos_line_no
                    save_offset(offset_file, current_offset, total_lines)
                    continue

                persist_row_state(used_requests, st="in_progress")
                if hasattr(rpc_client, "reset_round_budget"):
                    rpc_client.reset_round_budget(
                        max_requests=DEFAULT_PER_POSITION_BUDGET,
                        initial_requests=used_requests,
                        persistence_cb=lambda attempts: persist_row_state(attempts, "in_progress"),
                    )

                write_heartbeat(
                    heartbeat_file,
                    loop_index,
                    "processing",
                    {
                        "line_no": pos_line_no,
                        "byte_offset": pos_start,
                        "current_position": f"{mid}:{borrower}",
                        "total_lines": total_lines,
                        "budget_remaining": max(0, DEFAULT_PER_POSITION_BUDGET - used_requests),
                        "budget_used": used_requests,
                    },
                )

                t_start = time.time()
                obs_utc_str = pos.get("observed_at_utc")
                elapsed_ms_from_obs = 0.0
                if obs_utc_str:
                    try:
                        obs_dt = datetime.fromisoformat(obs_utc_str)
                        elapsed_ms_from_obs = (datetime.now(timezone.utc) - obs_dt).total_seconds() * 1000.0
                    except Exception:
                        elapsed_ms_from_obs = (time.time() - t_start) * 1000.0
                else:
                    elapsed_ms_from_obs = (time.time() - t_start) * 1000.0

                cached = watchlist_cache.get((mid, borrower))
                hit = False
                if cached is not None and cached.get("quote_status") == "quoted":
                    quote_block = int(cached.get("quote_block", -1))
                    if quote_block >= 0 and b0 >= quote_block and (b0 - quote_block) <= max_quote_age_blocks:
                        hit = True

                if hit and cached is not None:
                    try:
                        new_price_val = pos.get("oracle_price") or pos.get("oracle_price_used") or pos.get("price")
                        new_oracle_price = int(new_price_val) if new_price_val is not None else int(cached["oracle_price_used"])
                        repriced_row = pb.reprice(cached, new_oracle_price)
                    except Exception:
                        repriced_row = {"reprice_status": "reprice_error"}

                    if repriced_row.get("reprice_status") == "ok":
                        repriced_row["head_block"] = b0
                        repriced_row["cache_hit"] = True
                        all_new_cache_rows.append(repriced_row)
                        append_jsonl(pricer_cache_file, [repriced_row])
                        cache_hits += 1

                        pos_clean = {k: v for k, v in pos.items() if not k.startswith("_")}
                        pos_templates, _ = og.build_templates(
                            [pos_clean],
                            [repriced_row],
                            registry,
                            max_quote_age_blocks=max_quote_age_blocks,
                        )
                        hit_cands: list[dict[str, Any]] = []
                        for tmpl in pos_templates:
                            cand = template_to_candidate(tmpl)
                            cand["cache_hit"] = True
                            cand["latency_ms_from_observer"] = elapsed_ms_from_obs
                            if not s0_candidate_issues(cand):
                                hit_cands.append(cand)

                        if hf_tracker is not None:
                            cur_hf = "UNKNOWN"
                            cur_status = "unknown"
                            if checkpoint_dir.is_dir():
                                cur_hf, cur_status = ghe.extract_state_hf_from_checkpoint(
                                    checkpoint_dir, b0, mid, borrower
                                )
                            hf_tracker.set_state_details(state_block=b0, current_state_hf=cur_hf)
                            if cur_status == "healthy" or (isinstance(cur_hf, (int, float)) and not isinstance(cur_hf, bool) and cur_hf >= 1.0):
                                hf_tracker.add_exclusion_reason(ghe.REASON_HEALTHY_AT_STATE)

                            reg_row = ghe.get_market_from_registry(registry, mid)
                            reasons, _ = ghe.evaluate_filter_reasons(
                                pos,
                                repriced_row,
                                reg_row,
                                min_profit_usd=min_profit_usd,
                                max_quote_age_blocks=max_quote_age_blocks,
                                state_status=cur_status,
                                current_state_hf=cur_hf,
                            )
                            for r in reasons:
                                hf_tracker.add_exclusion_reason(r)

                            hf_tracker.set_quote_economics(
                                quote_status=repriced_row.get("quote_status", "unknown"),
                                repay_usd=repriced_row.get("repay_usd", "UNKNOWN"),
                                route_depth_usd=repriced_row.get("route_depth_usd", "UNKNOWN"),
                                est_profit_usd=repriced_row.get("est_profit_usd", "UNKNOWN"),
                                loan_token_usd=repriced_row.get("loan_token_usd", "UNKNOWN"),
                                gas_cost_usd=repriced_row.get("gas_cost_usd", "UNKNOWN"),
                                budget_used=used_requests,
                            )
                            hf_tracker.mark_sendable(any(c.get("s0_signable") is True for c in hit_cands))
                            hf_tracker.finalize()

                        if hit_cands:
                            append_jsonl(candidates_file, hit_cands)
                            valid_candidates.extend(hit_cands)

                        hit_latencies_ms.append(elapsed_ms_from_obs)

                        persist_row_state(used_requests, st="completed")
                        current_offset = pos_end
                        total_lines = pos_line_no
                        save_offset(offset_file, current_offset, total_lines)
                        continue

                # Cache miss fallback
                cache_misses += 1
                try:
                    pos_clean = {k: v for k, v in pos.items() if not k.startswith("_")}
                    cache_rows = run_pricer_for_position(
                        pos_clean,
                        pricer_cache_file,
                        pool_cache_file,
                        rpc_log_file,
                        collateral_registry_file if collateral_registry_file.is_file() else None,
                        checkpoint_dir,
                        rpc_client,
                        max_requests=DEFAULT_PER_POSITION_BUDGET,
                    )
                    for r in cache_rows:
                        r["cache_hit"] = False
                    all_new_cache_rows.extend(cache_rows)
                    if cache_rows:
                        append_jsonl(pricer_cache_file, cache_rows)

                    pos_templates, _ = og.build_templates(
                        [pos_clean],
                        cache_rows,
                        registry,
                        max_quote_age_blocks=max_quote_age_blocks,
                    )
                    miss_cands: list[dict[str, Any]] = []
                    for tmpl in pos_templates:
                        cand = template_to_candidate(tmpl)
                        cand["cache_hit"] = False
                        cand["latency_ms_from_observer"] = elapsed_ms_from_obs
                        if not s0_candidate_issues(cand):
                            miss_cands.append(cand)

                    if hf_tracker is not None:
                        cur_hf = "UNKNOWN"
                        cur_status = "unknown"
                        if checkpoint_dir.is_dir():
                            cur_hf, cur_status = ghe.extract_state_hf_from_checkpoint(
                                checkpoint_dir, b0, mid, borrower
                            )
                        hf_tracker.set_state_details(state_block=b0, current_state_hf=cur_hf)
                        if cur_status == "healthy" or (isinstance(cur_hf, (int, float)) and not isinstance(cur_hf, bool) and cur_hf >= 1.0):
                            hf_tracker.add_exclusion_reason(ghe.REASON_HEALTHY_AT_STATE)

                        reg_row = ghe.get_market_from_registry(registry, mid)
                        quote_obj = cache_rows[0] if cache_rows else None
                        reasons, _ = ghe.evaluate_filter_reasons(
                            pos,
                            quote_obj,
                            reg_row,
                            min_profit_usd=min_profit_usd,
                            max_quote_age_blocks=max_quote_age_blocks,
                            state_status=cur_status,
                            current_state_hf=cur_hf,
                        )
                        for r in reasons:
                            hf_tracker.add_exclusion_reason(r)

                        if quote_obj:
                            hf_tracker.set_quote_economics(
                                quote_status=quote_obj.get("quote_status", "unknown"),
                                repay_usd=quote_obj.get("repay_usd", "UNKNOWN"),
                                route_depth_usd=quote_obj.get("route_depth_usd", "UNKNOWN"),
                                est_profit_usd=quote_obj.get("est_profit_usd", "UNKNOWN"),
                                loan_token_usd=quote_obj.get("loan_token_usd", "UNKNOWN"),
                                gas_cost_usd=quote_obj.get("gas_cost_usd", "UNKNOWN"),
                                budget_used=getattr(rpc_client, "round_requests", used_requests),
                            )
                        hf_tracker.mark_sendable(any(c.get("s0_signable") is True for c in miss_cands))
                        hf_tracker.finalize()

                    if miss_cands:
                        append_jsonl(candidates_file, miss_cands)
                        valid_candidates.extend(miss_cands)

                    cur_used = getattr(rpc_client, "round_requests", used_requests)
                    persist_row_state(cur_used, st="completed")
                    current_offset = pos_end
                    total_lines = pos_line_no
                    save_offset(offset_file, current_offset, total_lines)

                except Exception as exc:
                    exc_str = str(exc)
                    cur_used = getattr(rpc_client, "round_requests", used_requests)
                    emit_schema_alert(
                        "SerializedRpc",
                        pos_line_no,
                        [f"{type(exc).__name__}: {exc}"],
                        loop_alert_file,
                    )

                    is_403 = ("403" in exc_str)
                    is_budget = ("request cap" in exc_str and "hourly" not in exc_str) or ("BudgetExhausted" in exc_str)
                    is_exhausted_fail = isinstance(exc, RpcFailure) or ("RpcFailure" in type(exc).__name__) or is_403 or is_budget

                    if is_exhausted_fail:
                        if hf_tracker is not None:
                            if is_403:
                                hf_tracker.add_exclusion_reason("http_403")
                            elif is_budget:
                                hf_tracker.add_exclusion_reason(ghe.REASON_BUDGET_EXHAUSTED)
                            else:
                                hf_tracker.add_exclusion_reason(ghe.REASON_RPC_FAILURE)
                            hf_tracker.finalize(status="UNKNOWN")

                        # HTTP 403 archive rejection, budget exhaustion, or all endpoints failed:
                        # durable UNKNOWN record -> persist -> advance offset & proceed to next position
                        if is_403:
                            status_label = "http_403_unknown"
                        elif is_budget:
                            status_label = "budget_exhausted_unknown"
                        else:
                            status_label = "rpc_failure_unknown"

                        unknown_record = {
                            "status": "UNKNOWN",
                            "quote_status": "unknown",
                            "market_id": mid,
                            "borrower": borrower,
                            "first_liq_block_B0": b0,
                            "input_line_no": pos_line_no,
                            "input_byte_offset": pos_start,
                            "budget_limit": DEFAULT_PER_POSITION_BUDGET,
                            "budget_used": cur_used,
                            "reason": f"{type(exc).__name__}: {exc}",
                            "source_ref": "tools/base_liq/research/s0_candidate_loop.py:run_pricer_for_position",
                            "utc": datetime.now(timezone.utc).isoformat(),
                        }
                        append_jsonl(pricer_cache_file, [unknown_record])
                        all_new_cache_rows.append(unknown_record)
                        persist_row_state(cur_used, st="unknown")
                        write_heartbeat(
                            heartbeat_file,
                            loop_index,
                            status_label,
                            {
                                "reason": str(exc),
                                "line_no": pos_line_no,
                                "byte_offset": pos_start,
                                "current_position": f"{mid}:{borrower}",
                                "total_lines": total_lines,
                                "budget_remaining": max(0, DEFAULT_PER_POSITION_BUDGET - cur_used),
                                "budget_used": cur_used,
                            },
                        )
                        current_offset = pos_end
                        total_lines = pos_line_no
                        save_offset(offset_file, current_offset, total_lines)
                        continue

                    # Otherwise (429 rate limit or hourly cap reached):
                    # do NOT advance offset; retain position in progress; pause and retry
                    persist_row_state(cur_used, st="in_progress")
                    write_heartbeat(
                        heartbeat_file,
                        loop_index,
                        "gate_tripped",
                        {
                            "reason": str(exc),
                            "line_no": pos_line_no,
                            "byte_offset": pos_start,
                            "current_position": f"{mid}:{borrower}",
                            "total_lines": total_lines,
                            "budget_remaining": max(0, DEFAULT_PER_POSITION_BUDGET - cur_used),
                            "budget_used": cur_used,
                        },
                    )
                    if max_iterations is not None:
                        return 3
                    if stop_event is not None:
                        if stop_event.wait(600):
                            return 0
                    else:
                        for _ in range(600):
                            if stop_file.is_file():
                                return 0
                            time.sleep(1)
                    break

            stats_entry = {
                "loop_index": loop_index,
                "utc": datetime.now(timezone.utc).isoformat(),
                "new_positions": len(new_positions),
                "cache_hits": cache_hits,
                "cache_misses": cache_misses,
                "hit_latencies_ms": hit_latencies_ms,
                "cache_rows_written": len(all_new_cache_rows),
                "candidates_written": len(valid_candidates),
            }
            if watch_worker_thread is not None:
                stats_entry["watch_worker_alive"] = watch_worker_thread.is_alive()
            append_jsonl(loop_stats_file, [stats_entry])

        write_heartbeat(
            heartbeat_file,
            loop_index,
            "running",
            {"line_no": total_lines, "byte_offset": current_offset, "total_lines": total_lines},
        )

        if max_iterations is not None and loop_index >= max_iterations:
            break

        if stop_event is not None:
            if stop_event.wait(poll_interval):
                break
        else:
            time.sleep(poll_interval)

    if watch_worker_thread is not None and not watch_worker_thread.is_alive():
        write_heartbeat(
            heartbeat_file,
            loop_index,
            "stopped_by_s0_stop" if (stop_file.is_file() or (stop_event and stop_event.is_set())) else "idle_completed",
            {"line_no": total_lines, "byte_offset": current_offset, "total_lines": total_lines},
        )

    return 0


def s0_pipeline_loop(
    observer_file: Path,
    offset_file: Path,
    pricer_cache_file: Path,
    candidates_file: Path,
    loop_stats_file: Path,
    heartbeat_file: Path,
    stop_file: Path,
    collateral_registry_file: Path,
    pool_cache_file: Path,
    rpc_log_file: Path,
    checkpoint_dir: Path,
    watchlist_cache_file: Path | None = None,
    watchlist_heartbeat_file: Path | None = None,
    poll_interval: float = DEFAULT_POLL_INTERVAL,
    watchlist_interval: float = wp.DEFAULT_INTERVAL_S,
    watchlist_requests_per_round: int = pb.MAX_REQUESTS,
    fallback_requests_per_position: int = 120,
    max_quote_age_blocks: int = DEFAULT_MAX_QUOTE_AGE_BLOCKS,
    shared_gate: Any = None,
    api_client: Any = None,
    max_iterations: int | None = None,
    threading_mode: bool = True,
    hf_ledger_file: Path | None = None,
) -> int:
    """Unified single-process pipeline runner scheduling candidate loop + watchlist precompute.

    Both loops share the EXACT same underlying on-chain RPC gate instance.
    Candidate loop polls observer every poll_interval (2s).
    Watchlist precompute runs every watchlist_interval (300s) with per-round request budget.
    """
    if shared_gate is None:
        shared_gate = wp.SharedRpcGate(pb.ENDPOINT, max_rps=1.0)

    if watchlist_cache_file is None:
        watchlist_cache_file = pricer_cache_file.parent / "watchlist_cache.jsonl"
    if watchlist_heartbeat_file is None:
        watchlist_heartbeat_file = heartbeat_file.parent / "watchlist_heartbeat.json"

    stop_event = threading.Event()
    ret_codes: dict[str, int] = {}

    def watchlist_worker():
        budgeted_rpc = None
        try:
            budgeted_rpc = wp.RoundBudgetedRpc(shared_gate, max_requests=watchlist_requests_per_round)
            rc = wp.watchlist_precompute_loop(
                registry_file=collateral_registry_file,
                watchlist_cache_file=watchlist_cache_file,
                pool_cache_file=pool_cache_file,
                rpc_log_file=rpc_log_file,
                heartbeat_file=watchlist_heartbeat_file,
                stop_file=stop_file,
                checkpoint_dir=checkpoint_dir,
                interval_s=watchlist_interval,
                rpc_client=budgeted_rpc,
                api_client=api_client,
                max_iterations=max_iterations,
                requests_per_round=watchlist_requests_per_round,
                stop_event=stop_event,
            )
            ret_codes["watchlist"] = rc
        except Exception as exc:
            raw_tb = traceback.format_exc()
            safe_tb = wp.sanitize_key_materials(raw_tb)
            safe_err = wp.sanitize_key_materials(str(exc))
            ret_codes["watchlist"] = 1
            sys.stderr.write(f"[WatchlistWorker CRASHED] {type(exc).__name__}: {safe_err}\n{safe_tb}\n")
            sys.stderr.flush()

            last_known = {}
            if watchlist_heartbeat_file.is_file():
                try:
                    old_hb = json.loads(watchlist_heartbeat_file.read_text(encoding="utf-8"))
                    last_known = {
                        "loop_index": old_hb.get("loop_index"),
                        "status": old_hb.get("status"),
                        "watchlist_size": old_hb.get("watchlist_size"),
                        "coverage": old_hb.get("coverage"),
                        "groups": old_hb.get("groups"),
                        "rpc_requests_count": old_hb.get("rpc_requests_count"),
                        "timestamp_utc": old_hb.get("timestamp_utc"),
                    }
                except Exception:
                    pass

            cur_reqs = None
            if budgeted_rpc is not None and hasattr(budgeted_rpc, "seq"):
                cur_reqs = budgeted_rpc.seq
            elif hasattr(shared_gate, "seq"):
                cur_reqs = shared_gate.seq
            if cur_reqs is None:
                cur_reqs = "UNKNOWN"

            try:
                wp.write_watchlist_heartbeat(
                    heartbeat_file=watchlist_heartbeat_file,
                    loop_index=-1,
                    status=f"worker_crashed_unknown: {type(exc).__name__}: {safe_err[:100]}",
                    watchlist_size="UNKNOWN",
                    hf_distribution={},
                    rpc_requests_count=cur_reqs,
                    duration_ms="UNKNOWN",
                    skipped_dust="UNKNOWN",
                    batch_calls="UNKNOWN",
                    groups="UNKNOWN",
                    fallback_count="UNKNOWN",
                    coverage="UNKNOWN",
                    round_seconds="UNKNOWN",
                    extra={
                        "traceback": safe_tb[:1000],
                        "error": safe_err[:200],
                        "last_known": last_known,
                    },
                )
            except Exception as hb_exc:
                sys.stderr.write(f"[WatchlistWorker] ERROR: WBfault - failed to persist crash heartbeat: {hb_exc}\n")
                sys.stderr.flush()
        finally:
            if stop_file.is_file():
                stop_event.set()

    if threading_mode:
        t = threading.Thread(target=watchlist_worker, name="WatchlistPrecomputeWorker", daemon=True)
        t.start()
        try:
            rc_cand = candidate_loop(
                observer_file=observer_file,
                offset_file=offset_file,
                pricer_cache_file=pricer_cache_file,
                candidates_file=candidates_file,
                loop_stats_file=loop_stats_file,
                heartbeat_file=heartbeat_file,
                stop_file=stop_file,
                collateral_registry_file=collateral_registry_file,
                pool_cache_file=pool_cache_file,
                rpc_log_file=rpc_log_file,
                checkpoint_dir=checkpoint_dir,
                poll_interval=poll_interval,
                max_quote_age_blocks=max_quote_age_blocks,
                rpc_client=wp.RoundBudgetedRpc(shared_gate, max_requests=fallback_requests_per_position),
                max_iterations=max_iterations,
                watchlist_cache_file=watchlist_cache_file,
                stop_event=stop_event,
                watch_worker_thread=t,
                watch_ret_codes=ret_codes,
                hf_ledger_file=hf_ledger_file,
            )
            ret_codes["candidate"] = rc_cand
        finally:
            stop_event.set()
            t.join(timeout=2.0)
            if not t.is_alive() and ret_codes.get("watchlist", 0) != 0:
                try:
                    if heartbeat_file.is_file():
                        cand_hb_dict = json.loads(heartbeat_file.read_text(encoding="utf-8"))
                        if cand_hb_dict.get("watch_worker_alive") is True or cand_hb_dict.get("watch_worker_exit_code") is None:
                            cand_hb_dict["watch_worker_alive"] = False
                            cand_hb_dict["watch_worker_exit_code"] = ret_codes.get("watchlist", 1)
                            heartbeat_file.write_text(json.dumps(cand_hb_dict, indent=2) + "\n", encoding="utf-8")
                except Exception:
                    pass
        rc_cand = ret_codes.get("candidate", 0)
        rc_watch = ret_codes.get("watchlist", 0)
        if rc_cand != 0:
            return rc_cand
        if rc_watch != 0:
            return rc_watch
        return 0
    else:
        # Time-slice cooperative single-threaded mode
        budgeted_rpc = wp.RoundBudgetedRpc(shared_gate, max_requests=watchlist_requests_per_round)
        loop_cnt = 0
        last_watchlist_ts = 0.0
        while True:
            loop_cnt += 1
            if stop_file.is_file():
                return 0
            now = time.time()
            if now - last_watchlist_ts >= watchlist_interval:
                last_watchlist_ts = now
                try:
                    wp.watchlist_precompute_loop(
                        registry_file=collateral_registry_file,
                        watchlist_cache_file=watchlist_cache_file,
                        pool_cache_file=pool_cache_file,
                        rpc_log_file=rpc_log_file,
                        heartbeat_file=watchlist_heartbeat_file,
                        stop_file=stop_file,
                        checkpoint_dir=checkpoint_dir,
                        interval_s=watchlist_interval,
                        rpc_client=budgeted_rpc,
                        api_client=api_client,
                        max_iterations=1,
                        requests_per_round=watchlist_requests_per_round,
                        stop_event=stop_event,
                    )
                except Exception as exc:
                    raw_tb = traceback.format_exc()
                    safe_tb = wp.sanitize_key_materials(raw_tb)
                    safe_err = wp.sanitize_key_materials(str(exc))
                    sys.stderr.write(f"[WatchlistSync CRASHED] {type(exc).__name__}: {safe_err}\n{safe_tb}\n")
                    sys.stderr.flush()
                    last_known = {}
                    if watchlist_heartbeat_file.is_file():
                        try:
                            old_hb = json.loads(watchlist_heartbeat_file.read_text(encoding="utf-8"))
                            last_known = {
                                "loop_index": old_hb.get("loop_index"),
                                "status": old_hb.get("status"),
                                "watchlist_size": old_hb.get("watchlist_size"),
                                "coverage": old_hb.get("coverage"),
                                "groups": old_hb.get("groups"),
                                "rpc_requests_count": old_hb.get("rpc_requests_count"),
                                "timestamp_utc": old_hb.get("timestamp_utc"),
                            }
                        except Exception:
                            pass
                    cur_reqs = None
                    if hasattr(budgeted_rpc, "seq"):
                        cur_reqs = budgeted_rpc.seq
                    elif hasattr(shared_gate, "seq"):
                        cur_reqs = shared_gate.seq
                    if cur_reqs is None:
                        cur_reqs = "UNKNOWN"
                    try:
                        wp.write_watchlist_heartbeat(
                            heartbeat_file=watchlist_heartbeat_file,
                            loop_index=-1,
                            status=f"worker_crashed_unknown: {type(exc).__name__}: {safe_err[:100]}",
                            watchlist_size="UNKNOWN",
                            hf_distribution={},
                            rpc_requests_count=cur_reqs,
                            duration_ms="UNKNOWN",
                            skipped_dust="UNKNOWN",
                            batch_calls="UNKNOWN",
                            groups="UNKNOWN",
                            fallback_count="UNKNOWN",
                            coverage="UNKNOWN",
                            round_seconds="UNKNOWN",
                            extra={"traceback": safe_tb[:1000], "error": safe_err[:200], "last_known": last_known},
                        )
                    except Exception as hb_exc:
                        sys.stderr.write(f"[WatchlistSync] ERROR: WBfault - failed to persist crash heartbeat: {hb_exc}\n")
                        sys.stderr.flush()
            candidate_loop(
                observer_file=observer_file,
                offset_file=offset_file,
                pricer_cache_file=pricer_cache_file,
                candidates_file=candidates_file,
                loop_stats_file=loop_stats_file,
                heartbeat_file=heartbeat_file,
                stop_file=stop_file,
                collateral_registry_file=collateral_registry_file,
                pool_cache_file=pool_cache_file,
                rpc_log_file=rpc_log_file,
                checkpoint_dir=checkpoint_dir,
                poll_interval=poll_interval,
                max_quote_age_blocks=max_quote_age_blocks,
                rpc_client=wp.RoundBudgetedRpc(shared_gate, max_requests=fallback_requests_per_position),
                max_iterations=1,
                watchlist_cache_file=watchlist_cache_file,
                stop_event=stop_event,
                hf_ledger_file=hf_ledger_file,
            )
            if max_iterations is not None and loop_cnt >= max_iterations:
                break
            time.sleep(poll_interval)
        return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    base_dir = Path.home() / "base/c112"
    parser.add_argument(
        "--with-watchlist",
        action="store_true",
        help="Run single-process unified pipeline with watchlist precompute",
    )
    parser.add_argument(
        "--observer",
        type=Path,
        default=base_dir / "run_7d/out/positions_liq.jsonl",
        help="Observer positions JSONL",
    )
    parser.add_argument(
        "--offset-file",
        type=Path,
        default=base_dir / "s0/positions_offset.json",
        help="Persistent file offset",
    )
    parser.add_argument(
        "--pricer-cache",
        type=Path,
        default=base_dir / "s0/pricer_cache.jsonl",
        help="Sized pricer quote cache JSONL",
    )
    parser.add_argument(
        "--watchlist-cache",
        type=Path,
        default=base_dir / "s0/watchlist_cache.jsonl",
        help="Precomputed watchlist cache JSONL",
    )
    parser.add_argument(
        "--candidates",
        type=Path,
        default=base_dir / "s0/candidates.jsonl",
        help="S0 candidates JSONL",
    )
    parser.add_argument(
        "--loop-stats",
        type=Path,
        default=base_dir / "s0/loop_stats.jsonl",
        help="Loop statistics JSONL",
    )
    parser.add_argument(
        "--heartbeat",
        type=Path,
        default=base_dir / "s0/candidate_loop_heartbeat.json",
        help="Heartbeat JSON",
    )
    parser.add_argument(
        "--watchlist-heartbeat",
        type=Path,
        default=base_dir / "s0/watchlist_heartbeat.json",
        help="Watchlist heartbeat JSON",
    )
    parser.add_argument(
        "--stop-file",
        type=Path,
        default=Path.home() / "base/secrets/S0_STOP",
        help="Emergency stop file",
    )
    parser.add_argument(
        "--registry",
        type=Path,
        default=base_dir / "opportunities/collateral_registry.json",
        help="Collateral registry JSON",
    )
    parser.add_argument(
        "--pool-cache",
        type=Path,
        default=base_dir / "s0/pool_cache.json",
        help="Pool cache JSON",
    )
    parser.add_argument(
        "--rpc-log",
        type=Path,
        default=base_dir / "s0/rpc_log.json",
        help="RPC log JSON",
    )
    parser.add_argument(
        "--checkpoint-dir",
        type=Path,
        default=base_dir / "s0/checkpoints",
        help="Directory for state checkpoints",
    )
    parser.add_argument(
        "--poll-interval",
        type=float,
        default=DEFAULT_POLL_INTERVAL,
        help="Poll interval in seconds",
    )
    parser.add_argument(
        "--watchlist-interval",
        type=float,
        default=wp.DEFAULT_INTERVAL_S,
        help="Watchlist precompute interval in seconds (default 300s)",
    )
    parser.add_argument(
        "--watchlist-requests-per-round",
        type=int,
        default=pb.MAX_REQUESTS,
        help="Watchlist precompute request budget per round (default 150)",
    )
    parser.add_argument(
        "--max-quote-age-blocks",
        type=int,
        default=DEFAULT_MAX_QUOTE_AGE_BLOCKS,
        help="Max age of quote in blocks",
    )
    parser.add_argument(
        "--max-iterations",
        type=int,
        default=None,
        help="Exit after N iterations (for testing)",
    )
    parser.add_argument(
        "--hf-ledger",
        type=Path,
        default=None,
        help="Optional path to HF < 1 evaluation ledger JSONL",
    )
    args = parser.parse_args(argv)

    if args.with_watchlist:
        return s0_pipeline_loop(
            observer_file=args.observer,
            offset_file=args.offset_file,
            pricer_cache_file=args.pricer_cache,
            candidates_file=args.candidates,
            loop_stats_file=args.loop_stats,
            heartbeat_file=args.heartbeat,
            stop_file=args.stop_file,
            collateral_registry_file=args.registry,
            pool_cache_file=args.pool_cache,
            rpc_log_file=args.rpc_log,
            checkpoint_dir=args.checkpoint_dir,
            watchlist_cache_file=args.watchlist_cache,
            watchlist_heartbeat_file=args.watchlist_heartbeat,
            poll_interval=args.poll_interval,
            watchlist_interval=args.watchlist_interval,
            watchlist_requests_per_round=args.watchlist_requests_per_round,
            max_quote_age_blocks=args.max_quote_age_blocks,
            max_iterations=args.max_iterations,
            hf_ledger_file=args.hf_ledger,
        )

    return candidate_loop(
        observer_file=args.observer,
        offset_file=args.offset_file,
        pricer_cache_file=args.pricer_cache,
        candidates_file=args.candidates,
        loop_stats_file=args.loop_stats,
        heartbeat_file=args.heartbeat,
        stop_file=args.stop_file,
        collateral_registry_file=args.registry,
        pool_cache_file=args.pool_cache,
        rpc_log_file=args.rpc_log,
        checkpoint_dir=args.checkpoint_dir,
        poll_interval=args.poll_interval,
        max_quote_age_blocks=args.max_quote_age_blocks,
        max_iterations=args.max_iterations,
        watchlist_cache_file=args.watchlist_cache,
        hf_ledger_file=args.hf_ledger,
    )


def main_pipeline(argv: list[str] | None = None) -> int:
    """Entry point for s0_pipeline which always enables --with-watchlist."""
    if argv is None:
        argv = sys.argv[1:]
    if "--with-watchlist" not in argv:
        argv = ["--with-watchlist"] + list(argv)
    return main(argv)


if __name__ == "__main__":
    raise SystemExit(main())
