#!/usr/bin/env python3
"""tools/chain_census/t009_newwindow_contract_preparer.py

Offline candidate contract preparer for T009 independent >=3h durable shadow window.
Enforces strict boundaries:
- Pure Mac offline verification, zero node mutation, zero auth/live admission.
- Accepts independent expected source contract / full manifest closure / allowedfileSHA input.
- Real per-file SHA256 comparison across startup closure (configs, requirements, feed proof, tools, tests).
- Rejects envclock backdating patterns in source; requires authentic parent admission material.
- Strict path isolation under /data/census_work, rejects .. escaping, collision with historical run dirs.
- Strict timing contract against unmanipulated time.time(), rejects expired/NaN/Inf/negative timestamps.
- Requires duration >= 10800s durable continuous window + 180s prep + 120s cleanup (>= 11100s total budget).
- Strict 5-process binding (owner/launcher/gate/health/log) with (pid, startticks, boot_id, exe, cwd, argv, source_sha256).
- Rejects stale PID reuse, ticks mutation, boot change, health age > 1s, consumer lag > 2s, disk >= 85% or non-finite.
- Period isolation: empty data sample yields UNKNOWN/null without synthetic dummy injection; rejects pre-delayed-feed and legacy 86min stitching.
- Degeneracy detection: reports DEGENERATE when samples or denominators are invalid.
- Dynamic conclusion assembly: no static hardcoded conclusion text.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import re
import sys
import time
from typing import Any, Dict, List, Optional, Tuple

MIN_WINDOW_DURATION_SECONDS = 10800.0  # 3 hours durable continuous window
GATE_PREP_MARGIN_SECONDS = 180.0
POST_CLEANUP_MARGIN_SECONDS = 120.0
MIN_TOTAL_RUN_BUDGET_SECONDS = (
    MIN_WINDOW_DURATION_SECONDS + GATE_PREP_MARGIN_SECONDS + POST_CLEANUP_MARGIN_SECONDS
)  # 11100.0s

EVENT_DELAYED_FEED_TIME_UTC = "2026-10-09T00:16:00Z"
EVENT_DELAYED_FEED_EPOCH = 1791504960.0
EVENT_DELAYED_FEED_LAG_MS = 500
EVENT_DELAYED_FEED_LAG_SOURCE = "USER_REPORTED_NOT_INDEPENDENTLY_MEASURED"

# Standard 17-file full pipeline startup closure
STANDARD_CLOSURE_FILES = [
    "SAFETY_REVIEW.md",
    "STARTUP_CONTRACT.md",
    "config/primary_explicit_standard_v3_catalog.json",
    "feed_source_proof.json",
    "requirements-t009.txt",
    "source_manifest.json",
    "tests/test_t009_evidence_closure.py",
    "tests/test_t009_forwardquote.py",
    "tests/test_t009_nodeactivate_owner.py",
    "tests/test_t009_shadowfiller.py",
    "tools/chain_census/nodeonly_health_watch.py",
    "tools/chain_census/nodeonly_log_summary.py",
    "tools/chain_census/nodeonly_rpc_gate.py",
    "tools/chain_census/nodeonly_stop.py",
    "tools/chain_census/nodeonly_supervisor.py",
    "tools/chain_census/t009_nodeactivate_owner.py",
    "tools/chain_census/t009_shadowfiller.py",
]

# Patterns forbidden in candidate production source: any environment-controlled clock manipulation
FORBIDDEN_ENVCLOCK_PATTERNS = [
    re.compile(r"CENSUS_CONTROLLED_CLOCK_EPOCH"),
    re.compile(r"os\.environ\.get\(\s*[\"'](?:CENSUS_)?CONTROLLED_CLOCK"),
    re.compile(r"os\.getenv\(\s*[\"'](?:CENSUS_)?CONTROLLED_CLOCK"),
]

# Historical known run paths to prevent collision
KNOWN_HISTORICAL_RUN_DIRS = [
    "/data/census_work/t009_nodeactivate_owner",
    "/data/census_work/t009_shadowfill_run",
    "/data/census_work/luna_attempt1",
    "/data/census_work/finalev_attempt2",
    "/data/census_work/windowops_attempt2",
]


def compute_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()


def audit_source_for_envclock(file_path: Path) -> Tuple[bool, List[str]]:
    """Scan source code for forbidden envclock backdating patterns.
    Returns (has_forbidden_pattern, list_of_violations).
    """
    if not file_path.is_file():
        return False, [f"FILE_NOT_FOUND: {file_path}"]
    content = file_path.read_text(encoding="utf-8", errors="replace")
    violations = []
    for pat in FORBIDDEN_ENVCLOCK_PATTERNS:
        matches = pat.findall(content)
        if matches:
            violations.append(f"Pattern '{pat.pattern}' matched {len(matches)} time(s)")
    return len(violations) > 0, violations


def verify_source_closure(
    repo_root: Path,
    expected_manifest: Optional[Dict[str, Any]] = None,
    expected_commit: Optional[str] = None,
    allowed_file_sha_map: Optional[Dict[str, str]] = None,
    parent_approval: Optional[Dict[str, Any]] = None,
    files_to_check: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """Verify source startup closure, per-file hashes, commit provenance, and parent approval."""
    file_list = files_to_check if files_to_check is not None else STANDARD_CLOSURE_FILES
    expected_shas = allowed_file_sha_map or {}
    if expected_manifest and "files" in expected_manifest:
        expected_shas = {**expected_manifest["files"], **expected_shas}

    file_results: Dict[str, Any] = {}
    missing_files = []
    hash_mutations = []
    envclock_violations = []

    for rel_p in file_list:
        p = repo_root / rel_p
        if not p.is_file():
            missing_files.append(rel_p)
            file_results[rel_p] = {
                "exists": False,
                "calculated_sha256": None,
                "expected_sha256": expected_shas.get(rel_p),
                "hash_match": False,
                "envclock_clean": True,
            }
            continue

        calc_sha = compute_sha256(p)
        exp_sha = expected_shas.get(rel_p)
        hash_match = True
        if exp_sha is not None:
            hash_match = (calc_sha == exp_sha)
            if not hash_match:
                hash_mutations.append(f"{rel_p}(calc={calc_sha[:8]}!=exp={exp_sha[:8]})")

        has_env_viol, v_list = audit_source_for_envclock(p)
        if has_env_viol:
            envclock_violations.extend([f"{rel_p}: {v}" for v in v_list])

        file_results[rel_p] = {
            "exists": True,
            "calculated_sha256": calc_sha,
            "expected_sha256": exp_sha,
            "hash_match": hash_match,
            "envclock_clean": not has_env_viol,
            "violations": v_list,
        }

    # Commit verification
    manifest_commit = expected_manifest.get("commit") if expected_manifest else None
    commit_match = True
    if expected_commit and manifest_commit:
        commit_match = (expected_commit == manifest_commit)

    # Parent approval verification
    parent_approved = False
    parent_status_reason = "NO_PARENT_APPROVAL_MATERIAL_PRESENT"
    if parent_approval:
        if parent_approval.get("approved") is True and parent_approval.get("approval_token"):
            parent_approved = True
            parent_status_reason = "PARENT_APPROVAL_VERIFIED"
        else:
            parent_status_reason = "PARENT_APPROVAL_EXPLICITLY_NOT_GRANTED_OR_INVALID"

    passed = (
        len(missing_files) == 0
        and len(hash_mutations) == 0
        and len(envclock_violations) == 0
        and commit_match
        and parent_approved
    )

    rejection_reasons = []
    if missing_files:
        rejection_reasons.append(f"MISSING_CLOSURE_FILES({len(missing_files)} files missing: {missing_files[:3]})")
    if hash_mutations:
        rejection_reasons.append(f"FILE_HASH_MUTATIONS({len(hash_mutations)} mutations: {hash_mutations[:3]})")
    if envclock_violations:
        rejection_reasons.append(f"ENVCLOCK_BACKDATING_VIOLATIONS({len(envclock_violations)} found)")
    if not commit_match:
        rejection_reasons.append(f"MANIFEST_COMMIT_MISMATCH(expected={expected_commit}, manifest={manifest_commit})")
    if not parent_approved:
        rejection_reasons.append(f"PARENT_APPROVAL_DEFICIT({parent_status_reason})")

    status_text = "READY" if passed else ("NOT_APPROVED: " + "; ".join(rejection_reasons))

    return {
        "status": status_text,
        "ready": passed,
        "parent_approved": parent_approved,
        "parent_status_reason": parent_status_reason,
        "total_files_checked": len(file_list),
        "missing_files_count": len(missing_files),
        "hash_mutations_count": len(hash_mutations),
        "envclock_violations_count": len(envclock_violations),
        "commit_match": commit_match,
        "expected_commit": expected_commit,
        "manifest_commit": manifest_commit,
        "file_results": file_results,
        "rejection_reasons": rejection_reasons,
    }


def evaluate_isolated_paths(
    target_run_dir: str,
    target_source_dir: Optional[str] = None,
    historical_run_dirs: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """Verify target paths are strictly under /data/census_work, without escaping, and without collision."""
    census_work_root = "/data/census_work"
    violations = []

    # Path normalization & escaping checks
    run_path = Path(target_run_dir)
    norm_run = os.path.normpath(target_run_dir)

    if ".." in target_run_dir.split("/"):
        violations.append("RUN_DIR_CONTAINS_PARENT_DIR_ESCAPING('..')")

    if not norm_run.startswith(census_work_root + "/") or norm_run == census_work_root:
        violations.append(f"RUN_DIR_NOT_STRICTLY_SUBDIR_OF_CENSUS_WORK({norm_run})")

    all_historical = set(KNOWN_HISTORICAL_RUN_DIRS + (historical_run_dirs or []))
    if norm_run in all_historical:
        violations.append(f"RUN_DIR_COLLIDES_WITH_HISTORICAL_DIR({norm_run})")

    # Source dir check if provided
    norm_source = None
    if target_source_dir is not None:
        norm_source = os.path.normpath(target_source_dir)
        if ".." in target_source_dir.split("/"):
            violations.append("SOURCE_DIR_CONTAINS_PARENT_DIR_ESCAPING('..')")
        if not norm_source.startswith(census_work_root + "/") or norm_source == census_work_root:
            violations.append(f"SOURCE_DIR_NOT_STRICTLY_SUBDIR_OF_CENSUS_WORK({norm_source})")
        if norm_source == norm_run:
            violations.append("RUN_DIR_EQUALS_SOURCE_DIR_OVERWRITE_HAZARD")

    passed = len(violations) == 0
    return {
        "status": "PASS" if passed else "REJECTED: " + "; ".join(violations),
        "pass": passed,
        "normalized_run_dir": norm_run,
        "normalized_source_dir": norm_source,
        "census_work_root": census_work_root,
        "violations": violations,
    }


def evaluate_window_deadline_and_budget(
    timing_contract: Dict[str, Any],
    now: Optional[float] = None,
) -> Dict[str, Any]:
    """Evaluate duration, start authorization, hard deadline, and budget against real or explicit time.
    Strictly forbids reading from environment variables for clock manipulation.
    """
    current_now = time.time() if now is None else float(now)

    req_duration = timing_contract.get("requested_duration", MIN_WINDOW_DURATION_SECONDS)
    prep_margin = timing_contract.get("prep_margin", GATE_PREP_MARGIN_SECONDS)
    cleanup_margin = timing_contract.get("cleanup_margin", POST_CLEANUP_MARGIN_SECONDS)
    not_before = timing_contract.get("not_before")
    start_time = timing_contract.get("start")
    hard_deadline = timing_contract.get("hard_deadline")
    start_auth_expires = timing_contract.get("start_authorization_expires")
    allows_walltime_borrowing = timing_contract.get("allows_walltime_borrowing", False)
    claimed_continuous_durable = timing_contract.get("claimed_continuous_durable", True)

    # Validate numbers for NaN / Inf / negative
    numeric_fields = {
        "requested_duration": req_duration,
        "prep_margin": prep_margin,
        "cleanup_margin": cleanup_margin,
        "not_before": not_before,
        "start": start_time,
        "hard_deadline": hard_deadline,
        "start_authorization_expires": start_auth_expires,
    }

    degenerate_reasons = []
    for name, val in numeric_fields.items():
        if val is None:
            degenerate_reasons.append(f"{name}_is_null")
            continue
        try:
            fval = float(val)
            if math.isnan(fval) or math.isinf(fval):
                degenerate_reasons.append(f"{name}_is_nan_or_infinite({val})")
            elif fval < 0.0:
                degenerate_reasons.append(f"{name}_is_negative({fval})")
        except (TypeError, ValueError):
            degenerate_reasons.append(f"{name}_not_a_valid_number({val})")

    if degenerate_reasons:
        return {
            "status": "DEGENERATE",
            "pass": False,
            "reason": "; ".join(degenerate_reasons),
            "calculated_total_budget_seconds": 0.0,
            "shortfall_seconds": None,
            "current_now": current_now,
        }

    req_duration = float(req_duration)
    prep_margin = float(prep_margin)
    cleanup_margin = float(cleanup_margin)
    not_before = float(not_before)
    start_time = float(start_time)
    hard_deadline = float(hard_deadline)
    start_auth_expires = float(start_auth_expires)

    total_budget_requested = req_duration + prep_margin + cleanup_margin
    shortfall_base = MIN_TOTAL_RUN_BUDGET_SECONDS - total_budget_requested

    violations = []
    if req_duration < MIN_WINDOW_DURATION_SECONDS:
        violations.append(
            f"DURATION_BELOW_3H({req_duration}s < {MIN_WINDOW_DURATION_SECONDS}s, diff={MIN_WINDOW_DURATION_SECONDS - req_duration}s)"
        )
    if total_budget_requested < MIN_TOTAL_RUN_BUDGET_SECONDS:
        violations.append(
            f"TOTAL_BUDGET_DEFICIT({total_budget_requested}s < {MIN_TOTAL_RUN_BUDGET_SECONDS}s, diff={shortfall_base}s)"
        )
    if allows_walltime_borrowing or not claimed_continuous_durable:
        violations.append("WALLTIME_BORROWING_OR_NON_DURABLE_DISALLOWED")

    # Time comparison checks
    if current_now > start_auth_expires:
        violations.append(
            f"START_AUTHORIZATION_EXPIRED(now={current_now} > expires={start_auth_expires}, diff={current_now - start_auth_expires}s)"
        )
    if current_now >= hard_deadline:
        violations.append(
            f"HARD_DEADLINE_EXPIRED(now={current_now} >= deadline={hard_deadline}, diff={current_now - hard_deadline}s)"
        )

    # Margin to hard deadline check
    effective_start = max(current_now, start_time)
    margin_to_deadline = hard_deadline - effective_start
    if margin_to_deadline < MIN_TOTAL_RUN_BUDGET_SECONDS:
        deficit = MIN_TOTAL_RUN_BUDGET_SECONDS - margin_to_deadline
        violations.append(
            f"INSUFFICIENT_WINDOW_TO_HARD_DEADLINE(margin={margin_to_deadline}s < required={MIN_TOTAL_RUN_BUDGET_SECONDS}s, diff={deficit}s)"
        )

    passed = len(violations) == 0
    status_text = "PASS" if passed else "REJECTED: " + "; ".join(violations)

    return {
        "status": status_text,
        "pass": passed,
        "current_now": current_now,
        "requested_duration_seconds": req_duration,
        "prep_margin_seconds": prep_margin,
        "cleanup_margin_seconds": cleanup_margin,
        "calculated_total_budget_seconds": total_budget_requested,
        "required_minimum_budget_seconds": MIN_TOTAL_RUN_BUDGET_SECONDS,
        "shortfall_seconds": max(0.0, shortfall_base),
        "margin_to_hard_deadline_seconds": margin_to_deadline,
        "violations": violations,
    }


def evaluate_preflight_evidence(
    evidence: Optional[Dict[str, Any]],
    expected_source_sha_map: Optional[Dict[str, str]] = None,
    historical_pids: Optional[List[int]] = None,
    expected_boot_id: Optional[str] = None,
    now: Optional[float] = None,
) -> Dict[str, Any]:
    """Evaluate full 5-process preflight evidence (owner/launcher/gate/health/log).
    If evidence is missing or null, must return NOT_RUN / UNKNOWN.
    """
    if evidence is None:
        return {
            "preflight_status": "NOT_RUN",
            "node_health": "UNKNOWN",
            "passed": False,
            "reason": "NO_PREFLIGHT_EVIDENCE_PROVIDED",
            "violations": ["EVIDENCE_NULL"],
            "reused_stale_pid": False,
        }

    current_now = time.time() if now is None else float(now)
    violations = []

    # 1. 5 Process Bindings: owner, launcher, gate, health, log
    required_roles = ["owner", "launcher", "gate", "health", "log"]
    process_bindings = evidence.get("processes", {})
    if not isinstance(process_bindings, dict):
        return {
            "preflight_status": "INVALID_EVIDENCE",
            "node_health": "UNKNOWN",
            "passed": False,
            "reason": "PROCESS_BINDINGS_NOT_A_DICT",
            "violations": ["PROCESS_BINDINGS_INVALID"],
        }

    missing_roles = [r for r in required_roles if r not in process_bindings]
    if missing_roles:
        violations.append(f"MISSING_PROCESS_ROLES({missing_roles})")

    stale_pids = set(historical_pids or [])
    observed_pids = set()
    observed_boot_ids = set()
    pid_reuse_detected = False

    for role, pinfo in process_bindings.items():
        if not isinstance(pinfo, dict):
            violations.append(f"PROCESS_INFO_NOT_DICT({role})")
            continue
        pid = pinfo.get("pid")
        ticks = pinfo.get("startticks")
        boot_id = pinfo.get("boot_id")
        exe = pinfo.get("exe")
        cwd = pinfo.get("cwd")
        argv = pinfo.get("argv")
        src_sha = pinfo.get("source_sha256")

        if pid is None or not isinstance(pid, int) or pid <= 0:
            violations.append(f"INVALID_PID({role}={pid})")
        else:
            if pid in stale_pids:
                pid_reuse_detected = True
                violations.append(f"REUSED_STALE_PID({role}={pid})")
            if pid in observed_pids:
                violations.append(f"DUPLICATE_PID_ACROSS_ROLES({role}={pid})")
            observed_pids.add(pid)

        if ticks is None or not isinstance(ticks, int) or ticks <= 0:
            violations.append(f"INVALID_STARTTICKS({role}={ticks})")

        if not boot_id or not isinstance(boot_id, str):
            violations.append(f"INVALID_BOOT_ID({role}={boot_id})")
        else:
            observed_boot_ids.add(boot_id)

        if not exe or not isinstance(exe, str):
            violations.append(f"INVALID_EXE_PATH({role}={exe})")

        if not cwd or not isinstance(cwd, str) or not os.path.normpath(cwd).startswith("/data/census_work"):
            violations.append(f"INVALID_OR_NON_ISOLATED_CWD({role}={cwd})")

        if not argv or not isinstance(argv, list):
            violations.append(f"INVALID_ARGV({role}={argv})")

        if expected_source_sha_map and role in expected_source_sha_map:
            exp_sha = expected_source_sha_map[role]
            if src_sha != exp_sha:
                violations.append(f"SOURCE_SHA_MISMATCH({role}: observed={src_sha} != expected={exp_sha})")

    # Boot ID consistency
    if len(observed_boot_ids) > 1:
        violations.append(f"INCONSISTENT_BOOT_IDS_ACROSS_PROCESSES({list(observed_boot_ids)})")
    if expected_boot_id and observed_boot_ids and expected_boot_id not in observed_boot_ids:
        violations.append(f"BOOT_ID_MISMATCH_WITH_EXPECTED(observed={list(observed_boot_ids)}, expected={expected_boot_id})")

    # 2. Dynamic Health Observation Metrics
    health_age = evidence.get("health_age_seconds")
    consumer_lag = evidence.get("consumer_lag_seconds")
    observed_clock = evidence.get("observed_clock")
    root_disk_pct = evidence.get("root_disk_usage_pct")
    data_disk_pct = evidence.get("data_disk_usage_pct")
    port_18600_exclusive = evidence.get("port_18600_exclusive", False)
    p4_present = evidence.get("p4_marker_present", False)

    if p4_present:
        violations.append("P4_MARKER_ACTIVE")

    if health_age is None or math.isnan(float(health_age)) or math.isinf(float(health_age)) or float(health_age) > 1.0:
        violations.append(f"HEALTH_AGE_EXCEEDED({health_age}s > 1.0s)")

    if consumer_lag is None or math.isnan(float(consumer_lag)) or math.isinf(float(consumer_lag)) or float(consumer_lag) > 2.0:
        violations.append(f"CONSUMER_LAG_EXCEEDED({consumer_lag}s > 2.0s)")

    if observed_clock is None or math.isnan(float(observed_clock)) or math.isinf(float(observed_clock)):
        violations.append(f"INVALID_OBSERVED_CLOCK({observed_clock})")
    else:
        clock_drift = abs(float(observed_clock) - current_now)
        if clock_drift > 5.0:
            violations.append(f"CLOCK_DRIFT_EXCEEDED(observed={observed_clock}, current={current_now}, drift={clock_drift}s > 5.0s)")

    # Finite and < 85% disk checks
    for disk_name, disk_val in [("root_disk", root_disk_pct), ("data_disk", data_disk_pct)]:
        if disk_val is None:
            violations.append(f"{disk_name}_IS_NULL")
            continue
        try:
            fdisk = float(disk_val)
            if math.isnan(fdisk) or math.isinf(fdisk):
                violations.append(f"{disk_name}_NOT_FINITE({disk_val})")
            elif fdisk >= 85.0:
                violations.append(f"{disk_name}_USAGE_HIGH({fdisk}% >= 85.0%, diff={fdisk - 85.0}%)")
        except (TypeError, ValueError):
            violations.append(f"{disk_name}_INVALID_FLOAT({disk_val})")

    if not port_18600_exclusive:
        violations.append("PORT_18600_NOT_EXCLUSIVE_TO_OWNER")

    passed = len(violations) == 0

    if pid_reuse_detected:
        status_tag = "REJECTED_STALE_PID"
    elif not passed:
        status_tag = "ISOLATION_OR_BINDING_CHECK_FAILED"
    else:
        status_tag = "VERIFIED_READY"

    return {
        "preflight_status": status_tag,
        "node_health": "HEALTHY" if passed else "UNHEALTHY",
        "passed": passed,
        "reason": "ALL_ISOLATION_AND_5_PROCESS_BINDINGS_MET" if passed else "; ".join(violations),
        "violations": violations,
        "reused_stale_pid": pid_reuse_detected,
        "observed_roles": list(process_bindings.keys()),
    }


def evaluate_period_isolation(
    data_sample: Optional[Dict[str, Any]],
) -> Dict[str, Any]:
    """Check data sample records for strict period isolation.
    If data_sample is None, returns UNKNOWN/null without synthetic dummy injection.
    """
    if data_sample is None:
        return {
            "status": "UNKNOWN",
            "pass": False,
            "reason": "NO_DATA_SAMPLE_PROVIDED_UNKNOWN",
            "records_evaluated": 0,
            "violations": ["SAMPLE_MISSING"],
        }

    records = data_sample.get("records")
    if records is None:
        # If record_count is explicitly provided but records omitted
        count = data_sample.get("record_count", 0)
        if count <= 0:
            return {
                "status": "DEGENERATE",
                "pass": False,
                "reason": f"record_count_zero_or_negative(n={count})",
                "records_evaluated": 0,
            }

    if isinstance(records, list):
        if len(records) == 0:
            return {
                "status": "DEGENERATE",
                "pass": False,
                "reason": "records_list_is_empty_n_zero",
                "records_evaluated": 0,
            }
        n_records = len(records)
        violations = []
        for i, rec in enumerate(records):
            if not isinstance(rec, dict):
                violations.append(f"RECORD_{i}_NOT_A_DICT")
                continue
            rec_ts = rec.get("timestamp")
            regime = rec.get("regime")
            run_id = rec.get("run_id", "")
            is_chain_ts = rec.get("is_chain_block_timestamp", False)

            if rec_ts is None:
                violations.append(f"RECORD_{i}_MISSING_TIMESTAMP")
                continue
            try:
                fts = float(rec_ts)
                if math.isnan(fts) or math.isinf(fts):
                    violations.append(f"RECORD_{i}_TIMESTAMP_NON_FINITE({rec_ts})")
                elif fts < EVENT_DELAYED_FEED_EPOCH:
                    diff_s = EVENT_DELAYED_FEED_EPOCH - fts
                    violations.append(
                        f"RECORD_{i}_PRE_EVENT_TIMESTAMP({fts} < {EVENT_DELAYED_FEED_EPOCH}, diff={diff_s}s)"
                    )
            except (TypeError, ValueError):
                violations.append(f"RECORD_{i}_INVALID_TIMESTAMP_TYPE({rec_ts})")

            if is_chain_ts:
                violations.append(f"RECORD_{i}_CHAIN_TIMESTAMP_IMPERSONATING_OBSERVED_CLOCK")

            if regime != "DELAYED_FEED_ONLY":
                violations.append(f"RECORD_{i}_INVALID_REGIME({regime} != DELAYED_FEED_ONLY)")

            if "86min" in str(run_id).lower():
                violations.append(f"RECORD_{i}_HISTORICAL_86MIN_STITCHING_DETECTED({run_id})")

        passed = len(violations) == 0
        return {
            "status": "PASS" if passed else "REJECTED: " + "; ".join(violations),
            "pass": passed,
            "records_evaluated": n_records,
            "violations": violations,
        }

    # Fallback if records is not a list but dict summary was supplied
    n_count = data_sample.get("record_count", 0)
    includes_pre = data_sample.get("includes_pre_delayed_feed", False)
    includes_86m = data_sample.get("includes_legacy_86min_window", False)
    feed_mode = data_sample.get("feed_mode", "UNKNOWN")

    v_fallback = []
    if includes_pre:
        v_fallback.append("PRE_DELAYED_FEED_DATA_DETECTED")
    if includes_86m:
        v_fallback.append("HISTORICAL_86MIN_DATA_DETECTED")
    if feed_mode != "DELAYED_FEED_ONLY":
        v_fallback.append(f"FEED_MODE_NOT_DELAYED_FEED_ONLY(mode={feed_mode})")

    passed_fallback = len(v_fallback) == 0
    return {
        "status": "PASS" if passed_fallback else "REJECTED: " + "; ".join(v_fallback),
        "pass": passed_fallback,
        "records_evaluated": n_count,
        "violations": v_fallback,
    }


def generate_candidate_contract(
    repo_root: Path,
    output_dir: Path,
    timing_contract: Optional[Dict[str, Any]] = None,
    expected_manifest: Optional[Dict[str, Any]] = None,
    expected_commit: Optional[str] = None,
    allowed_file_sha_map: Optional[Dict[str, str]] = None,
    parent_approval: Optional[Dict[str, Any]] = None,
    preflight_evidence: Optional[Dict[str, Any]] = None,
    historical_pids: Optional[List[int]] = None,
    data_sample: Optional[Dict[str, Any]] = None,
    target_run_dir: str = "/data/census_work/t009_shadowfill_run_newwindow_retry",
    now: Optional[float] = None,
) -> Dict[str, Any]:
    """Generate offline candidate contract specification and save artifacts.
    Enforces candidate=True, accepted=False, live_admissible=False, node_action_permitted=False.
    """
    current_now = time.time() if now is None else float(now)
    iso_now = datetime.fromtimestamp(current_now, tz=timezone.utc).isoformat()

    # 1. Timing contract setup & evaluation
    if timing_contract is None:
        # Default proposed window starting now, with 12000s deadline margin (> 11100s)
        timing_contract = {
            "not_before": current_now,
            "start": current_now + 60.0,
            "hard_deadline": current_now + 12000.0,
            "start_authorization_expires": current_now + 300.0,
            "requested_duration": MIN_WINDOW_DURATION_SECONDS,
            "prep_margin": GATE_PREP_MARGIN_SECONDS,
            "cleanup_margin": POST_CLEANUP_MARGIN_SECONDS,
            "claimed_continuous_durable": True,
            "allows_walltime_borrowing": False,
        }

    timing_eval = evaluate_window_deadline_and_budget(timing_contract, now=current_now)

    # 2. Source closure & parent approval verification
    closure_eval = verify_source_closure(
        repo_root=repo_root,
        expected_manifest=expected_manifest,
        expected_commit=expected_commit,
        allowed_file_sha_map=allowed_file_sha_map,
        parent_approval=parent_approval,
    )

    # 3. Path isolation verification
    path_eval = evaluate_isolated_paths(
        target_run_dir=target_run_dir,
        historical_run_dirs=KNOWN_HISTORICAL_RUN_DIRS,
    )

    # 4. Preflight evidence evaluation
    expected_source_map = {}
    if expected_manifest and "files" in expected_manifest:
        expected_source_map = {
            "owner": expected_manifest["files"].get("tools/chain_census/t009_nodeactivate_owner.py", ""),
            "launcher": expected_manifest["files"].get("tools/chain_census/nodeonly_supervisor.py", ""),
            "gate": expected_manifest["files"].get("tools/chain_census/nodeonly_rpc_gate.py", ""),
            "health": expected_manifest["files"].get("tools/chain_census/nodeonly_health_watch.py", ""),
            "log": expected_manifest["files"].get("tools/chain_census/nodeonly_log_summary.py", ""),
        }

    preflight_eval = evaluate_preflight_evidence(
        evidence=preflight_evidence,
        expected_source_sha_map=expected_source_map if expected_source_map else None,
        historical_pids=historical_pids,
        now=current_now,
    )

    # 5. Period isolation evaluation (no synthetic dummy sample injection!)
    sample_eval = evaluate_period_isolation(data_sample=data_sample)

    # 6. Composite decision assembly (dynamically generated without hardcoded conclusions)
    rejection_reasons = []
    if not timing_eval["pass"]:
        rejection_reasons.append(f"TIMING_CONTRACT_FAILED({timing_eval['status']})")
    if not closure_eval["ready"]:
        rejection_reasons.append(f"SOURCE_CLOSURE_FAILED({closure_eval['status']})")
    if not path_eval["pass"]:
        rejection_reasons.append(f"PATH_ISOLATION_FAILED({path_eval['status']})")
    if not preflight_eval["passed"]:
        rejection_reasons.append(f"PREFLIGHT_EVIDENCE_FAILED({preflight_eval['preflight_status']}: {preflight_eval['reason']})")
    if not sample_eval["pass"]:
        rejection_reasons.append(f"PERIOD_ISOLATION_FAILED({sample_eval['status']})")

    # Contract admissible to node only if all pass AND preflight verified ready AND parent approved
    # (Since parent approval is currently lacking and no node preflight ran, this is strictly False)
    contract_admissible_to_node = False

    contract_payload = {
        "contract_schema_version": "t009_candidate_newwindow_contract_v2",
        "generated_at_utc": iso_now,
        "clock_source": "realtime_time_dot_time_unmanipulated",
        "clock_epoch_seconds": current_now,
        "reference_base_commit": "00b31525626385210311af909981db5b027b56cd",
        "future_pipeline_reference_commit": "7d8ef5e67002c50da8cca6f1c7f1888c4997f64e",
        "parent_approval_status": closure_eval["parent_status_reason"],
        "candidate": True,
        "accepted": False,
        "live_admissible": False,
        "node_action_permitted": False,
        "node_runs_count": 0,
        "global_stop_asserted": True,
        "unfreeze_round_status": "ROUND_3_NO_GO",
        "feed_metadata": {
            "feed_mode": "DELAYED_FEED_ONLY",
            "event_time_utc": EVENT_DELAYED_FEED_TIME_UTC,
            "event_epoch_seconds": EVENT_DELAYED_FEED_EPOCH,
            "feed_lag_ms": EVENT_DELAYED_FEED_LAG_MS,
            "feed_lag_source": EVENT_DELAYED_FEED_LAG_SOURCE,
            "official_feed_restore_status": "UNKNOWN",
            "stitch_historical_86min_allowed": False,
            "pre_post_period_mixed": False,
            "ws_fresh_implies_block_win": False,
            "ws_fresh_implies_feed_restore": False,
            "early_fill_proven": False,
            "net_ev_proven": False,
        },
        "target_isolated_paths": {
            "node_run_dir": path_eval["normalized_run_dir"],
            "census_work_root": path_eval["census_work_root"],
            "mac_delivery_dir": str(output_dir),
            "path_evaluation": path_eval,
        },
        "timing_and_durability_contract": {
            "required_continuous_window_seconds": MIN_WINDOW_DURATION_SECONDS,
            "prep_gate_budget_seconds": GATE_PREP_MARGIN_SECONDS,
            "post_cleanup_margin_seconds": POST_CLEANUP_MARGIN_SECONDS,
            "total_budget_seconds": timing_eval.get("calculated_total_budget_seconds"),
            "margin_to_hard_deadline_seconds": timing_eval.get("margin_to_hard_deadline_seconds"),
            "walltime_borrowing_allowed": False,
            "timing_evaluation": timing_eval,
        },
        "source_manifest_closure": {
            "closure_status": closure_eval["status"],
            "ready": closure_eval["ready"],
            "parent_approved": closure_eval["parent_approved"],
            "total_files": closure_eval["total_files_checked"],
            "files": closure_eval["file_results"],
        },
        "preflight_binding_specification": {
            "required_roles": ["owner", "launcher", "gate", "health", "log"],
            "required_tuple": ["pid", "startticks", "boot_id", "exe", "cwd", "argv", "source_sha256"],
            "max_health_age_seconds": 1.0,
            "max_consumer_lag_seconds": 2.0,
            "max_disk_usage_pct": 85.0,
            "current_preflight_evaluation": preflight_eval,
        },
        "period_isolation_evaluation": sample_eval,
        "composite_decision": {
            "candidate_contract_valid": len(rejection_reasons) == 0,
            "node_ready_for_execution": contract_admissible_to_node,
            "rejection_reasons": rejection_reasons,
            "next_required_actions": [
                "Wait for authentic parent admission material and signed manifest",
                "Execute real preflight on node to obtain authentic 5-process bindings",
                "Verify zero P4 window and port 18600 exclusivity",
                "Confirm official unfreeze round 3 approval before any live consideration",
            ],
        },
    }

    output_dir.mkdir(parents=True, exist_ok=True)
    out_contract_file = output_dir / "candidate_newwindow_contract.json"
    out_contract_file.write_text(json.dumps(contract_payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    manifest_entries = []
    for fpath, data in closure_eval["file_results"].items():
        manifest_entries.append({
            "path": fpath,
            "calculated_sha256": data.get("calculated_sha256"),
            "expected_sha256": data.get("expected_sha256"),
            "exists": data.get("exists"),
            "hash_match": data.get("hash_match"),
            "envclock_clean": data.get("envclock_clean"),
        })
    manifest_file = output_dir / "candidate_source_manifest.json"
    manifest_file.write_text(json.dumps(manifest_entries, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    return contract_payload


def main() -> int:
    parser = argparse.ArgumentParser(description="T009 Offline New Window Contract Preparer Attempt 2")
    parser.add_argument("--repo-root", type=str, default=".", help="Worktree repository root")
    parser.add_argument("--output-dir", type=str, required=True, help="Destination directory for contract artifacts")
    parser.add_argument("--expected-manifest", type=str, default=None, help="Path to expected manifest JSON")
    parser.add_argument("--expected-commit", type=str, default=None, help="Expected commit hash")
    parser.add_argument("--preflight-evidence", type=str, default=None, help="Path to preflight evidence JSON")
    parser.add_argument("--data-sample", type=str, default=None, help="Path to data sample JSON")
    parser.add_argument("--target-run-dir", type=str, default="/data/census_work/t009_shadowfill_run_newwindow_retry", help="Target node run dir")
    args = parser.parse_args()

    repo_root = Path(args.repo_root).resolve()
    output_dir = Path(args.output_dir).resolve()

    exp_manifest = None
    if args.expected_manifest:
        p = Path(args.expected_manifest)
        if p.is_file():
            exp_manifest = json.loads(p.read_text(encoding="utf-8"))

    preflight_ev = None
    if args.preflight_evidence:
        p = Path(args.preflight_evidence)
        if p.is_file():
            preflight_ev = json.loads(p.read_text(encoding="utf-8"))

    data_sample = None
    if args.data_sample:
        p = Path(args.data_sample)
        if p.is_file():
            data_sample = json.loads(p.read_text(encoding="utf-8"))

    contract = generate_candidate_contract(
        repo_root=repo_root,
        output_dir=output_dir,
        expected_manifest=exp_manifest,
        expected_commit=args.expected_commit,
        preflight_evidence=preflight_ev,
        data_sample=data_sample,
        target_run_dir=args.target_run_dir,
    )

    print(json.dumps({
        "status": "CANDIDATE_CONTRACT_PREPARED",
        "output_dir": str(output_dir),
        "candidate": contract["candidate"],
        "accepted": contract["accepted"],
        "node_action_permitted": contract["node_action_permitted"],
        "preflight_status": contract["preflight_binding_specification"]["current_preflight_evaluation"]["preflight_status"],
        "rejection_reasons": contract["composite_decision"]["rejection_reasons"],
    }, indent=2))

    return 0


if __name__ == "__main__":
    sys.exit(main())
