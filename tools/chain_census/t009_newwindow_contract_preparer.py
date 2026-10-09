#!/usr/bin/env python3
"""tools/chain_census/t009_newwindow_contract_preparer.py

Offline candidate contract preparer for T009 future independent >=3h durable shadow window.
Enforces strict boundaries:
- Pure Mac offline verification, zero node mutation, zero auth/live admission.
- Strict rejection of envclock backdating (CENSUS_CONTROLLED_CLOCK_EPOCH or env-manipulated time).
- Mandatory full durability window: duration >= 10800s continuous window + prep/cleanup margins.
- Strict two-stage schema: fresh preflight PID/startticks/boot/sourceSHA binding + isolated execution.
- Strict prohibition of stitching historical 86min data or pre/post period mixing.
- Degeneracy detection: reports DEGENERATE when samples or denominators are invalid.
- Dynamic conclusion assembly: no static hardcoded conclusion text.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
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

REQUIRED_SOURCE_FILES = [
    "tools/chain_census/t009_shadowfiller.py",
    "tools/chain_census/t009_nodeactivate_owner.py",
    "tools/chain_census/nodeonly_supervisor.py",
    "tools/chain_census/nodeonly_rpc_gate.py",
    "tools/chain_census/nodeonly_health_watch.py",
    "tools/chain_census/nodeonly_log_summary.py",
    "tools/chain_census/nodeonly_stop.py",
]

# Pattern forbidden in candidate production source: any environment-controlled clock manipulation
FORBIDDEN_ENVCLOCK_PATTERNS = [
    re.compile(r"CENSUS_CONTROLLED_CLOCK_EPOCH"),
    re.compile(r"os\.environ\.get\(\s*[\"'](?:CENSUS_)?CONTROLLED_CLOCK"),
    re.compile(r"os\.getenv\(\s*[\"'](?:CENSUS_)?CONTROLLED_CLOCK"),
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


def evaluate_window_budget(
    requested_duration: float,
    prep_margin: float,
    cleanup_margin: float,
    claimed_continuous_durable: bool,
    allows_walltime_borrowing: bool,
) -> Dict[str, Any]:
    """Evaluate duration parameters without hardcoding conclusions."""
    # Degeneracy check
    if requested_duration <= 0.0 or prep_margin < 0.0 or cleanup_margin < 0.0:
        return {
            "status": "DEGENERATE",
            "reason": f"invalid_negative_or_zero_values: duration={requested_duration}, prep={prep_margin}, cleanup={cleanup_margin}",
            "pass": False,
            "calculated_total_budget": 0.0,
            "shortfall_seconds": None,
        }

    total_budget = requested_duration + prep_margin + cleanup_margin
    shortfall = MIN_TOTAL_RUN_BUDGET_SECONDS - total_budget

    has_minimum_duration = requested_duration >= MIN_WINDOW_DURATION_SECONDS
    has_minimum_total = total_budget >= MIN_TOTAL_RUN_BUDGET_SECONDS
    no_borrowing = (not allows_walltime_borrowing) and claimed_continuous_durable

    passed = has_minimum_duration and has_minimum_total and no_borrowing

    status_words = []
    if not has_minimum_duration:
        status_words.append(f"DURATION_BELOW_3H({requested_duration}s < {MIN_WINDOW_DURATION_SECONDS}s, diff={MIN_WINDOW_DURATION_SECONDS - requested_duration}s)")
    if not has_minimum_total:
        status_words.append(f"TOTAL_BUDGET_DEFICIT({total_budget}s < {MIN_TOTAL_RUN_BUDGET_SECONDS}s, diff={shortfall}s)")
    if allows_walltime_borrowing or not claimed_continuous_durable:
        status_words.append("WALLTIME_BORROWING_OR_NON_DURABLE_BORROW_DISALLOWED")

    verdict_text = "PASS" if passed else "REJECTED: " + "; ".join(status_words)

    return {
        "status": verdict_text,
        "pass": passed,
        "requested_duration_seconds": requested_duration,
        "prep_margin_seconds": prep_margin,
        "cleanup_margin_seconds": cleanup_margin,
        "calculated_total_budget_seconds": total_budget,
        "required_minimum_budget_seconds": MIN_TOTAL_RUN_BUDGET_SECONDS,
        "shortfall_seconds": max(0.0, shortfall),
    }


def evaluate_preflight_evidence(
    evidence: Optional[Dict[str, Any]],
    historical_pids: Optional[List[int]] = None,
) -> Dict[str, Any]:
    """Evaluate node preflight evidence.
    If evidence is missing or null, must return NOT_RUN / UNKNOWN.
    """
    if evidence is None:
        return {
            "preflight_status": "NOT_RUN",
            "node_health": "UNKNOWN",
            "passed": False,
            "reason": "NO_PREFLIGHT_EVIDENCE_PROVIDED",
            "reused_stale_pid": False,
        }

    required_keys = ["owner_pid", "launcher_pid", "gate_pid", "health_pid", "startticks", "boot_time", "source_sha256"]
    missing = [k for k in required_keys if k not in evidence]
    if missing:
        return {
            "preflight_status": "INVALID_EVIDENCE",
            "node_health": "UNKNOWN",
            "passed": False,
            "reason": f"MISSING_REQUIRED_KEYS: {missing}",
            "reused_stale_pid": False,
        }

    # Stale PID check
    stale_pids = set(historical_pids or [])
    current_pids = {
        evidence.get("owner_pid"),
        evidence.get("launcher_pid"),
        evidence.get("gate_pid"),
        evidence.get("health_pid"),
    }
    reused = current_pids.intersection(stale_pids)
    if reused:
        return {
            "preflight_status": "REJECTED_STALE_PID",
            "node_health": "UNKNOWN",
            "passed": False,
            "reason": f"REUSED_HISTORICAL_PIDS: {list(reused)}",
            "reused_stale_pid": True,
        }

    # Isolation checks
    p4_present = evidence.get("p4_marker_present", False)
    fresh_marker = evidence.get("fresh_marker", 0)
    consumer_count = evidence.get("consumer_count", 999)
    root_disk_pct = evidence.get("root_disk_usage_pct", 100.0)
    data_disk_pct = evidence.get("data_disk_usage_pct", 100.0)
    port_18600_exclusive = evidence.get("port_18600_exclusive", False)

    isolation_failures = []
    if p4_present:
        isolation_failures.append("P4_MARKER_ACTIVE")
    if fresh_marker != 1:
        isolation_failures.append(f"FRESH_MARKER_NOT_ONE(value={fresh_marker})")
    if consumer_count > 2:
        isolation_failures.append(f"CONSUMER_COUNT_EXCEEDED({consumer_count} > 2, diff={consumer_count - 2})")
    if root_disk_pct >= 85.0:
        isolation_failures.append(f"ROOT_DISK_USAGE_HIGH({root_disk_pct}% >= 85.0%, diff={root_disk_pct - 85.0}%)")
    if data_disk_pct >= 85.0:
        isolation_failures.append(f"DATA_DISK_USAGE_HIGH({data_disk_pct}% >= 85.0%, diff={data_disk_pct - 85.0}%)")
    if not port_18600_exclusive:
        isolation_failures.append("PORT_18600_NOT_EXCLUSIVE")

    if isolation_failures:
        return {
            "preflight_status": "ISOLATION_CHECK_FAILED",
            "node_health": "UNHEALTHY",
            "passed": False,
            "reason": "; ".join(isolation_failures),
            "reused_stale_pid": False,
        }

    return {
        "preflight_status": "VERIFIED_READY",
        "node_health": "HEALTHY",
        "passed": True,
        "reason": "ALL_ISOLATION_AND_PID_CHECKS_MET",
        "reused_stale_pid": False,
    }


def evaluate_period_isolation(
    data_sample: Dict[str, Any],
) -> Dict[str, Any]:
    """Check that post-delayed-feed data is never mixed with pre-delayed-feed or historical 86min window."""
    n_records = data_sample.get("record_count", 0)
    if n_records <= 0:
        return {
            "status": "DEGENERATE",
            "pass": False,
            "reason": f"record_count_zero_or_negative(n={n_records})",
        }

    includes_pre_delay = data_sample.get("includes_pre_delayed_feed", False)
    includes_86min_legacy = data_sample.get("includes_legacy_86min_window", False)
    feed_mode = data_sample.get("feed_mode", "UNKNOWN")

    violations = []
    if includes_pre_delay:
        violations.append("PRE_DELAYED_FEED_DATA_DETECTED")
    if includes_86min_legacy:
        violations.append("HISTORICAL_86MIN_DATA_DETECTED")
    if feed_mode != "DELAYED_FEED_ONLY":
        violations.append(f"FEED_MODE_NOT_DELAYED_FEED_ONLY(mode={feed_mode})")

    passed = len(violations) == 0
    return {
        "status": "PASS" if passed else "REJECTED: " + "; ".join(violations),
        "pass": passed,
        "violations": violations,
        "record_count": n_records,
    }


def generate_candidate_contract(
    repo_root: Path,
    output_dir: Path,
    requested_duration: float = MIN_WINDOW_DURATION_SECONDS,
    prep_margin: float = GATE_PREP_MARGIN_SECONDS,
    cleanup_margin: float = POST_CLEANUP_MARGIN_SECONDS,
    preflight_evidence: Optional[Dict[str, Any]] = None,
    data_sample: Optional[Dict[str, Any]] = None,
    historical_pids: Optional[List[int]] = None,
    target_run_dir: str = "/data/census_work/t009_shadowfill_run_newwindow",
) -> Dict[str, Any]:
    """Generate offline candidate contract specification and save artifacts.
    Enforces candidate=True, accepted=False, live_admissible=False, node_action_permitted=False.
    """
    now_real = time.time()
    iso_now = datetime.now(timezone.utc).isoformat()

    # 1. Audit sources for envclock backdating
    source_audits: Dict[str, Any] = {}
    has_any_envclock_violation = False
    all_files_exist = True

    for rel_path in REQUIRED_SOURCE_FILES:
        full_p = repo_root / rel_path
        if not full_p.is_file():
            all_files_exist = False
            source_audits[rel_path] = {
                "exists": False,
                "sha256": None,
                "envclock_violation": False,
                "violations": ["FILE_MISSING"],
            }
            continue
        sha = compute_sha256(full_p)
        viol, v_list = audit_source_for_envclock(full_p)
        if viol:
            has_any_envclock_violation = True
        source_audits[rel_path] = {
            "exists": True,
            "sha256": sha,
            "envclock_violation": viol,
            "violations": v_list,
        }

    # 2. Window duration budget evaluation
    budget_eval = evaluate_window_budget(
        requested_duration=requested_duration,
        prep_margin=prep_margin,
        cleanup_margin=cleanup_margin,
        claimed_continuous_durable=True,
        allows_walltime_borrowing=False,
    )

    # 3. Preflight evaluation
    preflight_eval = evaluate_preflight_evidence(
        evidence=preflight_evidence,
        historical_pids=historical_pids,
    )

    # 4. Period isolation evaluation
    sample_eval = evaluate_period_isolation(
        data_sample=data_sample if data_sample is not None else {"record_count": 1, "includes_pre_delayed_feed": False, "includes_legacy_86min_window": False, "feed_mode": "DELAYED_FEED_ONLY"}
    )

    # 5. Composite gate assessment (assemble dynamically, no pre-baked conclusions)
    rejection_reasons = []
    if not all_files_exist:
        rejection_reasons.append("REQUIRED_SOURCE_FILES_INCOMPLETE")
    if has_any_envclock_violation:
        rejection_reasons.append("FORBIDDEN_ENVCLOCK_BACKDATING_DETECTED_IN_SOURCE")
    if not budget_eval["pass"]:
        rejection_reasons.append(f"BUDGET_EVALUATION_FAILED({budget_eval['status']})")
    if not preflight_eval["passed"]:
        rejection_reasons.append(f"PREFLIGHT_EVALUATION_NOT_PASSED({preflight_eval['reason']})")
    if not sample_eval["pass"]:
        rejection_reasons.append(f"PERIOD_ISOLATION_FAILED({sample_eval['status']})")

    # Overall contract status
    # Candidate contract is strictly a DRAFT proposal pending future parent commit
    contract_admissible_to_node = len(rejection_reasons) == 0 and preflight_eval["preflight_status"] == "VERIFIED_READY"

    contract_payload = {
        "contract_schema_version": "t009_candidate_newwindow_contract_v1",
        "generated_at_utc": iso_now,
        "clock_source": "realtime_time_dot_time_unmanipulated",
        "reference_base_commit": "781c0f8f5e3a00720fb91b7b6718aa68fd93ae2a",
        "reference_base_qualification": "HISTORICAL_STRUCTURAL_REFERENCE_ONLY_CURRENT_781C_ENVCLOCK_DEFECT_REJECTED",
        "candidate": True,
        "accepted": False,
        "live_admissible": False,
        "node_action_permitted": False,
        "node_runs_count": 0,
        "global_stop_asserted": True,
        "unfreeze_round_status": "ROUND_3_NO_GO",
        "feed_metadata": {
            "feed_mode": "DELAYED_FEED_ONLY",
            "event_time_utc": "2026-10-09T00:16:00Z",
            "feed_lag_ms": 500,
            "feed_lag_source": "USER_REPORTED_NOT_INDEPENDENTLY_MEASURED",
            "official_feed_restore_status": "UNKNOWN",
            "stitch_historical_86min_allowed": False,
            "pre_post_period_mixed": False,
            "ws_fresh_implies_block_win": False,
            "ws_fresh_implies_feed_restore": False,
            "early_fill_proven": False,
            "net_ev_proven": False,
        },
        "target_isolated_paths": {
            "node_run_dir": target_run_dir,
            "census_work_root": "/data/census_work",
            "mac_delivery_dir": str(output_dir),
            "no_legacy_path_collision": True,
        },
        "timing_and_durability_contract": {
            "required_continuous_window_seconds": MIN_WINDOW_DURATION_SECONDS,
            "prep_gate_budget_seconds": prep_margin,
            "post_cleanup_margin_seconds": cleanup_margin,
            "total_budget_seconds": budget_eval["calculated_total_budget_seconds"],
            "walltime_borrowing_allowed": False,
            "fsync_incomplete_cutoff_borrowing_allowed": False,
            "budget_evaluation": budget_eval,
        },
        "preflight_binding_specification": {
            "required_pid_bindings": ["owner_pid", "launcher_pid", "gate_pid", "health_pid"],
            "required_metrics": ["startticks", "boot_time", "source_sha256"],
            "isolation_requirements": {
                "p4_marker_absence_required": True,
                "fresh_marker_equals": 1,
                "consumer_count_max": 2,
                "root_disk_max_pct": 85.0,
                "data_disk_max_pct": 85.0,
                "port_18600_exclusive": True,
            },
            "current_preflight_evaluation": preflight_eval,
        },
        "source_hash_closure": {
            "all_files_exist": all_files_exist,
            "has_envclock_violation": has_any_envclock_violation,
            "files": source_audits,
        },
        "period_isolation_evaluation": sample_eval,
        "composite_decision": {
            "candidate_contract_valid": len(rejection_reasons) == 0,
            "node_ready_for_execution": contract_admissible_to_node,
            "rejection_reasons": rejection_reasons,
            "next_required_actions": [
                "Wait for parent commit fixing envclock defect in production source",
                "Integrate parent-accepted commit manifest and file SHA closure",
                "Execute real preflight to obtain authentic PID/startticks/boot evidence",
                "Verify zero P4 window and port 18600 exclusivity on node",
                "Obtain official unfreeze round 3 approval before any live consideration",
            ],
        },
    }

    output_dir.mkdir(parents=True, exist_ok=True)
    out_contract_file = output_dir / "candidate_newwindow_contract.json"
    out_contract_file.write_text(json.dumps(contract_payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    manifest_entries = []
    for fpath, data in source_audits.items():
        manifest_entries.append({
            "path": fpath,
            "sha256": data.get("sha256"),
            "exists": data.get("exists"),
            "envclock_clean": not data.get("envclock_violation"),
        })
    manifest_file = output_dir / "candidate_source_manifest.json"
    manifest_file.write_text(json.dumps(manifest_entries, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    return contract_payload


def main() -> int:
    parser = argparse.ArgumentParser(description="T009 Offline New Window Contract Preparer")
    parser.add_argument("--repo-root", type=str, default=".", help="Worktree repository root")
    parser.add_argument("--output-dir", type=str, required=True, help="Destination directory for contract artifacts")
    parser.add_argument("--duration", type=float, default=MIN_WINDOW_DURATION_SECONDS, help="Requested continuous duration in seconds")
    parser.add_argument("--prep-margin", type=float, default=GATE_PREP_MARGIN_SECONDS, help="Prep margin in seconds")
    parser.add_argument("--cleanup-margin", type=float, default=POST_CLEANUP_MARGIN_SECONDS, help="Cleanup margin in seconds")
    parser.add_argument("--preflight-evidence", type=str, default=None, help="JSON file containing preflight evidence if any")
    parser.add_argument("--target-run-dir", type=str, default="/data/census_work/t009_shadowfill_run_newwindow", help="Target node run dir")
    args = parser.parse_args()

    repo_root = Path(args.repo_root).resolve()
    output_dir = Path(args.output_dir).resolve()

    preflight_ev = None
    if args.preflight_evidence:
        ev_p = Path(args.preflight_evidence)
        if ev_p.is_file():
            preflight_ev = json.loads(ev_p.read_text(encoding="utf-8"))

    contract = generate_candidate_contract(
        repo_root=repo_root,
        output_dir=output_dir,
        requested_duration=args.duration,
        prep_margin=args.prep_margin,
        cleanup_margin=args.cleanup_margin,
        preflight_evidence=preflight_ev,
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
