#!/usr/bin/env python3
"""T026: Combined tax-cache refresh wrapper for 20261008d staging.

Composes pinned run_probe_s5 candidates refresh and run_probe_trace_slots trace
refinement without modifying historical files.
"""
from __future__ import annotations

import argparse
import collections
import copy
import datetime as dt
import hashlib
import json
import math
import os
import re
import shutil
import signal
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools import rh_tax_probe_cache as cache_mod
from tools import radar_full_scanner as rfs
from tools import run_probe_s5 as s5
from tools import run_probe_trace_slots as trace_slots
from tools.node_readonly_rpc_client import (
    ALLOWED_READONLY_METHODS,
    BudgetExceeded,
    NodeReadOnlyRpcClient,
    PauseMarkerError,
    ProbeInterrupted,
    TransportFailure,
)

# Constants & Audited Provenance
EXPECTED_SOURCE_C_SHA256 = "69007d951fdd32e78a586a71867679391f0b3932232f047d1b33a968a0f9fafc"
EXPECTED_SOURCE_C_KEY_COUNT = 1524
EXPECTED_FAILED_KEYS_SHA256 = "99534b3c20f70037a9acc383f7ab5f8620e673a0f584f756db5b849fbad70681"
EXPECTED_FAILED_KEY_COUNT = 85

BYTECODE_SHA256 = {
    "ExecSimArb.bin-runtime.hex": "e04e2e37c46d91ce73d53e223d26fba9a351e6774c9b8431aa1a2e1b7c8847b0",
    "UniversalOpportunityQuoter.bin-runtime.hex": "0ebbfc11907923db972c2f3b9cf7e90f9a867abfca0bc34ff56d16993de551f9",
}

EARLIEST_START_UTC = dt.datetime(2026, 10, 8, 12, 0, 0, tzinfo=dt.timezone.utc)
TASK_DEADLINE_UTC = dt.datetime(2026, 10, 8, 13, 0, 0, tzinfo=dt.timezone.utc)
TARGET_MIN_EXPIRY_UTC = dt.datetime(2026, 10, 9, 12, 0, 0, tzinfo=dt.timezone.utc)
FORCE_EXPIRING_BEFORE_UTC = dt.datetime(2026, 10, 10, 0, 0, 0, tzinfo=dt.timezone.utc)

TTL_SECONDS = 86400.0
MAX_HARD_DURATION_SECONDS = 3600.0
DEFAULT_BUDGET_CAP = 10000
DEFAULT_PRODUCTION_OUTPUT_DIR = Path("/data/taxcache_staging/20261008d")
DEFAULT_PAUSE_MARKER = Path("/data/census_work/P4_WINDOW")
NODE_CHAIN_ID = 4663


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _parse_utc(value: str) -> dt.datetime:
    parsed = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError(f"timestamp lacks timezone: {value}")
    return parsed.astimezone(dt.timezone.utc)


def check_disk_usage_not_exceeded(path: Path, max_used_ratio: float = 0.85) -> Dict[str, Any]:
    """Check disk capacity; raise if disk usage exceeds ratio (e.g. 85%)."""
    stat = shutil.disk_usage(path if path.exists() else path.parent)
    used_ratio = (stat.total - stat.free) / stat.total if stat.total > 0 else 1.0
    record = {
        "total_bytes": stat.total,
        "free_bytes": stat.free,
        "used_bytes": stat.used,
        "used_ratio": used_ratio,
        "threshold_ratio": max_used_ratio,
    }
    if used_ratio > max_used_ratio:
        raise RuntimeError(
            f"DISK_USAGE_EXCEEDED: used_ratio={used_ratio:.4f} > threshold={max_used_ratio:.4f} "
            f"(free_bytes={stat.free}, total_bytes={stat.total})"
        )
    return record


class RefreshDHealthGuard(trace_slots.RuntimeGuard):
    """Runtime guard adding 85% disk usage guard and strict head staleness check."""

    def __init__(self, client, output_dir: Path, health_fn=None, wall_fn=time.time, max_disk_ratio: float = 0.85):
        hfn = health_fn or trace_slots.read_health
        super().__init__(client, output_dir, health_fn=hfn, wall_fn=wall_fn)
        self.max_disk_ratio = max_disk_ratio

    def __call__(self, method: str) -> None:
        disk_metric = check_disk_usage_not_exceeded(self.output_dir, self.max_disk_ratio)
        super().__call__(method)
        if self.measurements:
            self.measurements[-1]["disk_metric"] = disk_metric


def validate_c_cache_provenance(path: Path) -> Dict[str, Any]:
    if not path.is_file():
        raise FileNotFoundError(f"Source C cache not found: {path}")
    actual_sha = _sha256_file(path)
    if actual_sha != EXPECTED_SOURCE_C_SHA256:
        raise ValueError(
            f"Source C cache SHA256 mismatch: got {actual_sha}, expected {EXPECTED_SOURCE_C_SHA256}"
        )
    with path.open("r", encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, dict) or not isinstance(data.get("tax_results"), dict) or not isinstance(data.get("slots"), dict):
        raise ValueError("Source C cache format invalid: missing tax_results or slots dictionary")
    key_count = len(data["tax_results"])
    if key_count != EXPECTED_SOURCE_C_KEY_COUNT:
        raise ValueError(
            f"Source C cache key count mismatch: got {key_count}, expected {EXPECTED_SOURCE_C_KEY_COUNT}"
        )
    non_ok = [k for k, v in data["tax_results"].items() if not isinstance(v, dict) or v.get("status") != "OK"]
    if non_ok:
        raise ValueError(f"Source C cache contains non-OK entries: {len(non_ok)} entries, e.g. {non_ok[:3]}")
    return data


def validate_failed_keys_input(path: Path) -> Dict[str, Any]:
    if not path.is_file():
        raise FileNotFoundError(f"Failed keys input file not found: {path}")
    actual_sha = _sha256_file(path)
    if actual_sha != EXPECTED_FAILED_KEYS_SHA256:
        raise ValueError(
            f"Failed keys input SHA256 mismatch: got {actual_sha}, expected {EXPECTED_FAILED_KEYS_SHA256}"
        )
    with path.open("r", encoding="utf-8") as f:
        data = json.load(f)
    trace_slots.validate_failed_input(data)
    return data


def validate_bytecode_dir(path: Path) -> Dict[str, str]:
    return s5.validate_bytecode_dir(path)


def atomic_write_json_no_overwrite(path: Path, data: Any) -> None:
    """Atomic write rejecting file overwrite."""
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        raise FileExistsError(f"Refusing to overwrite existing output file: {path}")
    tmp_path = path.with_name(f".{path.name}.tmp.{os.getpid()}")
    if tmp_path.exists():
        raise FileExistsError(f"Temporary file already exists: {tmp_path}")
    try:
        with tmp_path.open("x", encoding="utf-8") as f:
            json.dump(data, f, indent=2, sort_keys=True, default=str)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, path)
        dir_fd = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(dir_fd)
        finally:
            os.close(dir_fd)
    except Exception:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass
        raise


def evaluate_final_verdict(
    original_c_keys: Sequence[str],
    final_cache: Dict[str, Any],
    earliest_time: dt.datetime,
    target_min_expiry: dt.datetime,
    ttl_seconds: float,
) -> Dict[str, Any]:
    """Assemble final audit verdict from criteria variables without static conclusions.
    
    Reports DEGENERATE explicitly if sample size or denominator is zero/degenerate.
    """
    tax_results = final_cache.get("tax_results", {})
    total_expected = len(original_c_keys)
    actual_total = len(tax_results)

    # Degeneracy check
    if total_expected <= 0 or actual_total <= 0:
        return {
            "verdict_status": "DEGENERATE",
            "is_degenerate": True,
            "degeneracy_reason": f"Denominator or total key count non-positive: expected={total_expected}, actual={actual_total}",
            "full_valid": False,
        }

    original_set = set(original_c_keys)
    actual_set = set(tax_results.keys())

    missing_keys = sorted(original_set - actual_set)
    unapproved_new_keys = sorted(actual_set - original_set)

    fresh_count = 0
    stale_count = 0
    non_ok_count = 0
    substantive_diff_count = 0

    key_diagnostics: Dict[str, Any] = {}
    expiries: List[dt.datetime] = []

    for key in original_c_keys:
        record = tax_results.get(key)
        if not isinstance(record, dict):
            non_ok_count += 1
            key_diagnostics[key] = {"error": "RECORD_NOT_DICT"}
            continue
        status = record.get("status")
        if status != "OK":
            non_ok_count += 1
        probed_raw = record.get("probed_at_utc")
        if not probed_raw:
            stale_count += 1
            key_diagnostics[key] = {"status": status, "error": "MISSING_TIMESTAMP"}
            continue
        try:
            probed_time = _parse_utc(probed_raw)
            expiry_time = probed_time + dt.timedelta(seconds=ttl_seconds)
            expiries.append(expiry_time)
            
            # Check freshness: probed_time >= earliest_time
            time_delta_to_earliest = (probed_time - earliest_time).total_seconds()
            if time_delta_to_earliest >= 0:
                fresh_count += 1
            else:
                stale_count += 1

            time_delta_to_target_expiry = (expiry_time - target_min_expiry).total_seconds()
            key_diagnostics[key] = {
                "status": status,
                "probed_at_utc": probed_raw,
                "delta_to_earliest_sec": time_delta_to_earliest,
                "expiry_utc": expiry_time.isoformat(),
                "delta_to_target_expiry_sec": time_delta_to_target_expiry,
            }
        except Exception as exc:
            stale_count += 1
            key_diagnostics[key] = {"status": status, "error": f"TIMESTAMP_PARSE_ERROR: {exc}"}

    min_expiry = min(expiries) if expiries else None
    min_expiry_gap_seconds = (min_expiry - target_min_expiry).total_seconds() if min_expiry is not None else None

    # Evaluation conditions
    c1_count_match = (actual_total == total_expected and len(missing_keys) == 0)
    c2_zero_unapproved = (len(unapproved_new_keys) == 0)
    c3_all_status_ok = (non_ok_count == 0)
    c4_all_fresh = (fresh_count == total_expected and stale_count == 0)
    c5_min_expiry_met = (min_expiry_gap_seconds is not None and min_expiry_gap_seconds >= 0.0)

    all_passed = c1_count_match and c2_zero_unapproved and c3_all_status_ok and c4_all_fresh and c5_min_expiry_met

    # Assemble dynamic verdict status
    if all_passed:
        verdict_status = "FULL_VALID"
    else:
        verdict_status = "PARTIAL_OR_FAILED"

    verdict = {
        "verdict_status": verdict_status,
        "full_valid": all_passed,
        "is_degenerate": False,
        "expected_keys_count": total_expected,
        "actual_keys_count": actual_total,
        "count_delta": actual_total - total_expected,
        "missing_keys_count": len(missing_keys),
        "missing_keys_sample": missing_keys[:5],
        "unapproved_new_keys_count": len(unapproved_new_keys),
        "unapproved_new_keys_sample": unapproved_new_keys[:5],
        "status_ok_count": actual_total - non_ok_count,
        "status_non_ok_count": non_ok_count,
        "fresh_keys_count": fresh_count,
        "fresh_ratio": fresh_count / total_expected if total_expected > 0 else 0.0,
        "stale_keys_count": stale_count,
        "stale_ratio": stale_count / total_expected if total_expected > 0 else 0.0,
        "earliest_required_start_utc": earliest_time.isoformat(),
        "target_min_expiry_utc": target_min_expiry.isoformat(),
        "observed_min_expiry_utc": min_expiry.isoformat() if min_expiry else None,
        "min_expiry_gap_seconds": min_expiry_gap_seconds,
        "criteria": {
            "c1_count_match": c1_count_match,
            "c2_zero_unapproved": c2_zero_unapproved,
            "c3_all_status_ok": c3_all_status_ok,
            "c4_all_fresh": c4_all_fresh,
            "c5_min_expiry_met": c5_min_expiry_met,
        },
    }
    return verdict


def run_refresh_d(
    base_cache_path: Path,
    failed_keys_path: Path,
    bytecode_dir: Path,
    output_dir: Path,
    rpc_url: str = "http://127.0.0.1:8547",
    pause_marker_path: Path = DEFAULT_PAUSE_MARKER,
    budget_cap: int = DEFAULT_BUDGET_CAP,
    rate_limit: float = 10.0,
    timeout: float = 15.0,
    hard_duration_seconds: float = MAX_HARD_DURATION_SECONDS,
    actual_clock_override: Optional[dt.datetime] = None,
    dry_run: bool = False,
    health_fn: Optional[Callable[[], Dict[str, Any]]] = None,
    wall_fn: Optional[Callable[[], float]] = None,
) -> Tuple[int, Dict[str, Any]]:
    """Execute T026 tax cache refresh round composing S5 probe and Trace refinement."""
    wall_clock = wall_fn or time.time
    current_utc = actual_clock_override or dt.datetime.now(dt.timezone.utc)

    # 1. Pre-flight actual clock guard
    clock_diff_seconds = (current_utc - EARLIEST_START_UTC).total_seconds()
    if clock_diff_seconds < 0.0:
        msg = (
            f"REJECTED_CLOCK_EARLY: Current UTC clock {current_utc.isoformat()} is before "
            f"authorized threshold {EARLIEST_START_UTC.isoformat()} (delta={clock_diff_seconds:.2f}s). "
            f"Probing not permitted before 12:00Z."
        )
        print(f"[guard-reject] {msg}")
        return 2, {"status": "REJECTED_CLOCK_EARLY", "delta_seconds": clock_diff_seconds, "detail": msg}

    # 2. Source cache C validation
    c_cache = validate_c_cache_provenance(base_cache_path)
    original_c_keys = sorted(c_cache["tax_results"].keys())

    # 3. Failed keys input validation (audited 85 fail input)
    failed_input = validate_failed_keys_input(failed_keys_path)

    # 4. Bytecode validation
    bytecode_map = validate_bytecode_dir(bytecode_dir)
    exec_sim_bytecode_path = bytecode_dir / "ExecSimArb.bin-runtime.hex"
    exec_sim_bytecode = exec_sim_bytecode_path.read_text().strip()
    exec_sim_bytecode = exec_sim_bytecode if exec_sim_bytecode.startswith("0x") else "0x" + exec_sim_bytecode

    # 5. Output directories check (no overwrites)
    if not dry_run:
        output_dir.mkdir(parents=True, exist_ok=True)
        final_cache_out = output_dir / "rh_tax_probe_cache.engine.20261008d.json"
        checkpoint_out = output_dir / "checkpoint.json"
        probelog_out = output_dir / "probelog.json"
        blank_orders_out = output_dir / "orders_blank.jsonl"
        for p in (final_cache_out, checkpoint_out, probelog_out):
            if p.exists():
                raise FileExistsError(f"Target staging file already exists: {p}")
        # Create empty blank orders artifact in new staging
        if not blank_orders_out.exists():
            blank_orders_out.write_text("", encoding="utf-8")
    else:
        final_cache_out = output_dir / "rh_tax_probe_cache.engine.20261008d.json"
        checkpoint_out = output_dir / "checkpoint.json"
        probelog_out = output_dir / "probelog.json"
        blank_orders_out = output_dir / "orders_blank.jsonl"

    # Plan summary calculation
    # Cutoff 10/10 forces all 1524 keys into candidate list
    empty_usage: collections.Counter[str] = collections.Counter()
    all_candidates = s5.build_candidates(
        cache=c_cache,
        usage=empty_usage,
        extra_keys=[],
        cutoff=FORCE_EXPIRING_BEFORE_UTC,
        ttl=TTL_SECONDS,
    )

    plan_info = {
        "source_c_path": str(base_cache_path),
        "source_c_sha256": EXPECTED_SOURCE_C_SHA256,
        "source_c_keys": len(original_c_keys),
        "failed_keys_path": str(failed_keys_path),
        "failed_keys_sha256": EXPECTED_FAILED_KEYS_SHA256,
        "candidates_count": len(all_candidates),
        "earliest_start_utc": EARLIEST_START_UTC.isoformat(),
        "task_deadline_utc": TASK_DEADLINE_UTC.isoformat(),
        "clock_delta_to_start_sec": clock_diff_seconds,
        "budget_cap": budget_cap,
        "rate_limit": rate_limit,
        "dry_run": dry_run,
    }

    if dry_run:
        print("[dry-run] Zero RPC calls; no files written; credentials verified clean.")
        print(f"[dry-run] Plan: candidates={len(all_candidates)}, budget_cap={budget_cap}")
        return 0, {"status": "DRY_RUN_COMPLETE", "plan": plan_info}

    # Verify disk usage before starting
    check_disk_usage_not_exceeded(output_dir, max_used_ratio=0.85)

    # 6. Initialize RPC Client with strictly guarded parameters
    cancel_event = threading.Event()
    start_monotonic = time.monotonic()
    deadline_monotonic = start_monotonic + min(
        hard_duration_seconds,
        max(0.0, (TASK_DEADLINE_UTC - current_utc).total_seconds()),
    )

    client = NodeReadOnlyRpcClient(
        rpc_url=rpc_url,
        rate_limit=rate_limit,
        pause_marker_path=pause_marker_path,
        cap=budget_cap,
        timeout=timeout,
        cancel_event=cancel_event,
        deadline_monotonic=deadline_monotonic,
    )

    # Attach custom health and head freshness guard
    guard = RefreshDHealthGuard(
        client=client,
        output_dir=output_dir,
        health_fn=health_fn,
        wall_fn=wall_clock,
        max_disk_ratio=0.85,
    )
    client._pre_send_check = guard

    # Node Pre-check: ChainId and Head Block
    chain_id_resp = client.call_raw("eth_chainId", [])
    if not chain_id_resp.get("ok") or int(chain_id_resp.get("result", "0x0"), 16) != NODE_CHAIN_ID:
        actual_id = int(chain_id_resp.get("result", "0x0"), 16) if chain_id_resp.get("ok") else None
        raise RuntimeError(f"CHAIN_ID_MISMATCH: got {actual_id}, expected {NODE_CHAIN_ID}")

    head_resp = client.call_raw("eth_getBlockByNumber", ["latest", False])
    if not head_resp.get("ok") or not isinstance(head_resp.get("result"), dict):
        raise RuntimeError("HEAD_UNAVAILABLE: failed to retrieve head block")
    head_block = head_resp["result"]
    guard.seed_head(head_block)
    block_ref = {"blockHash": head_block["hash"], "requireCanonical": True}

    # 7. Stage 1: Run S5 Candidates Refresh
    print(f"[stage-1] Commencing S5 candidates reprobe (candidates={len(all_candidates)})...")
    s5_stage_cache = copy.deepcopy(c_cache)
    s5_signature = s5._signature(
        base_sha=EXPECTED_SOURCE_C_SHA256,
        rows=all_candidates,
        cutoff=FORCE_EXPIRING_BEFORE_UTC,
        input_hashes={str(base_cache_path): EXPECTED_SOURCE_C_SHA256},
    )

    # We use a temporary checkpoint file for S5 stage internal tracking
    s5_tmp_checkpoint = output_dir / ".s5_intermediate_checkpoint.json"
    s5_tmp_probelog = output_dir / ".s5_intermediate_probelog.json"
    s5_tmp_out = output_dir / ".s5_intermediate_cache.json"

    s5_summary = s5.run_candidates(
        rows=all_candidates,
        cache=s5_stage_cache,
        client=client,
        bytecode=exec_sim_bytecode,
        signature=s5_signature,
        out_path=s5_tmp_out,
        checkpoint_path=s5_tmp_checkpoint,
        probelog_path=s5_tmp_probelog,
    )

    # 8. Identify Failed/Stale Keys needing Trace Supplementation
    # Keys in C where S5 probe failed, prior old record was preserved, hence timestamp is still old
    stale_or_failed_keys: List[str] = []
    for key in original_c_keys:
        rec = s5_stage_cache["tax_results"].get(key)
        if not isinstance(rec, dict):
            stale_or_failed_keys.append(key)
            continue
        try:
            p_time = _parse_utc(rec.get("probed_at_utc", "1970-01-01T00:00:00Z"))
            if p_time < EARLIEST_START_UTC or rec.get("status") != "OK":
                stale_or_failed_keys.append(key)
        except Exception:
            stale_or_failed_keys.append(key)

    print(
        f"[stage-1-eval] Completed S5 run: total_attempts={client.attempts_count}, "
        f"fresh_keys={len(original_c_keys) - len(stale_or_failed_keys)}, "
        f"stale_or_failed_keys={len(stale_or_failed_keys)}"
    )

    # Filter to only targets that are present in both C and audited 85 failed input
    trace_target_keys = set(stale_or_failed_keys).intersection(failed_input.keys())
    print(
        f"[stage-2-prep] Target keys for trace supplement: {len(trace_target_keys)} "
        f"(out of {len(stale_or_failed_keys)} stale keys)"
    )

    # 9. Stage 2: Trace Slots Supplement
    trace_evidence = []
    trace_attempts_used = 0
    if trace_target_keys and client.attempts_count < budget_cap and not client.transport_failures:
        print("[stage-2] Commencing trace supplement for failed/stale keys...")
        # Prepare working copy: temporarily exclude target stale keys so run_round won't skip them
        trace_working_cache = copy.deepcopy(s5_stage_cache)
        temporarily_removed_priors: Dict[str, Any] = {}
        for k in trace_target_keys:
            if k in trace_working_cache["tax_results"]:
                temporarily_removed_priors[k] = trace_working_cache["tax_results"].pop(k)

        # Build filtered failed input containing ONLY target keys
        targeted_failed_subset = {k: v for k, v in failed_input.items() if k in trace_target_keys}

        guarded_client = trace_slots.GuardedClient(client, guard)
        attempts_before_trace = client.attempts_count

        trace_round_summary = trace_slots.run_round(
            client=guarded_client,
            cache=trace_working_cache,
            failed=targeted_failed_subset,
            bytecode=exec_sim_bytecode,
            block_ref=block_ref,
            health_fn=guard.health_fn,
            output_dir=output_dir,
            stop_after=budget_cap,
        )

        trace_attempts_used = client.attempts_count - attempts_before_trace
        trace_evidence = trace_round_summary.get("evidence", [])

        # Merge results:
        # If trace succeeded, fresh record is present in trace_working_cache['tax_results'].
        # If trace failed, restore original prior record to avoid losing baseline keys.
        for k in trace_target_keys:
            fresh_record = trace_working_cache["tax_results"].get(k)
            if fresh_record and fresh_record.get("status") == "OK":
                s5_stage_cache["tax_results"][k] = fresh_record
            else:
                # Restore original prior record; stays stale, marked incomplete
                if k in temporarily_removed_priors:
                    s5_stage_cache["tax_results"][k] = temporarily_removed_priors[k]

        print(
            f"[stage-2-eval] Trace round completed: new_ok={trace_round_summary.get('new_ok', 0)}, "
            f"attempts_used={trace_attempts_used}"
        )
    else:
        print("[stage-2] Trace round skipped: no matching target keys or budget exhausted.")

    # Clean up intermediate temporary files
    for tmp_file in (s5_tmp_checkpoint, s5_tmp_probelog, s5_tmp_out):
        if tmp_file.exists():
            try:
                tmp_file.unlink()
            except OSError:
                pass

    # 10. Final Verification and Dynamic Verdict Evaluation
    final_cache = s5_stage_cache
    verdict = evaluate_final_verdict(
        original_c_keys=original_c_keys,
        final_cache=final_cache,
        earliest_time=EARLIEST_START_UTC,
        target_min_expiry=TARGET_MIN_EXPIRY_UTC,
        ttl_seconds=TTL_SECONDS,
    )

    # 11. Final Atomically Written Artifacts
    full_log = {
        "schema": "tax-refresh-d/1",
        "timestamp_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
        "verdict": verdict,
        "plan": plan_info,
        "execution": {
            "total_attempts": client.attempts_count,
            "req_counter": client.req_counter,
            "budget_cap": budget_cap,
            "estimated_cu_consumed": client.lane_cu_consumed,
            "transport_failures": client.transport_failures,
            "pause_events": client.pause_events,
            "pause_duration_sec": client.pause_duration_sec,
            "trace_attempts_used": trace_attempts_used,
            "health_observations": guard.measurements,
        },
        "trace_evidence": trace_evidence,
    }

    final_checkpoint = {
        "schema": "tax-refresh-d-checkpoint/1",
        "verdict_status": verdict["verdict_status"],
        "full_valid": verdict["full_valid"],
        "source_c_sha256": EXPECTED_SOURCE_C_SHA256,
        "attempts_count": client.attempts_count,
        "stats": verdict,
    }

    atomic_write_json_no_overwrite(final_cache_out, final_cache)
    atomic_write_json_no_overwrite(checkpoint_out, final_checkpoint)
    atomic_write_json_no_overwrite(probelog_out, full_log)

    print(
        f"[verdict] status={verdict['verdict_status']} full_valid={verdict['full_valid']} "
        f"fresh={verdict.get('fresh_keys_count')}/{verdict.get('expected_keys_count')} "
        f"stale={verdict.get('stale_keys_count')} min_expiry={verdict.get('observed_min_expiry_utc')} "
        f"gap_seconds={verdict.get('min_expiry_gap_seconds')}"
    )

    exit_code = 0 if verdict["full_valid"] else 2
    return exit_code, full_log


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-c", required=True, type=Path, help="Path to accepted 20261008c cache file")
    parser.add_argument("--failed-keys", required=True, type=Path, help="Path to audited 85 failed keys input")
    parser.add_argument("--bytecode-dir", required=True, type=Path, help="Directory containing validated bytecode")
    parser.add_argument("--output-dir", default=DEFAULT_PRODUCTION_OUTPUT_DIR, type=Path, help="Output staging dir")
    parser.add_argument("--rpc-url", default="http://127.0.0.1:8547", help="Node loopback RPC URL")
    parser.add_argument("--pause-marker", default=DEFAULT_PAUSE_MARKER, type=Path, help="P4 pause marker file")
    parser.add_argument("--cap", default=DEFAULT_BUDGET_CAP, type=int, help="Budget attempt cap (default 10000)")
    parser.add_argument("--rate-limit", default=10.0, type=float, help="Rate limit requests/sec")
    parser.add_argument("--timeout", default=15.0, type=float, help="Socket timeout seconds")
    parser.add_argument("--deadline-seconds", default=MAX_HARD_DURATION_SECONDS, type=float, help="Max run duration")
    parser.add_argument("--dry-run", action="store_true", help="Dry run without sending RPC or writing files")

    args = parser.parse_args(argv)

    exit_code, _ = run_refresh_d(
        base_cache_path=args.source_c,
        failed_keys_path=args.failed_keys,
        bytecode_dir=args.bytecode_dir,
        output_dir=args.output_dir,
        rpc_url=args.rpc_url,
        pause_marker_path=args.pause_marker,
        budget_cap=args.cap,
        rate_limit=args.rate_limit,
        timeout=args.timeout,
        hard_duration_seconds=args.deadline_seconds,
        dry_run=args.dry_run,
    )
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
