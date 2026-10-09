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
import ast
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import re
import sys
import subprocess
import tarfile
import time
import uuid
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

RUNTIME_OWNER_ENTRYPOINT = "tools/chain_census/t009_nodeactivate_owner.py"
RUNTIME_LOCAL_MODULE_PREFIX = "tools.chain_census."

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
    """Find actual env reads of the forbidden clock key in production Python syntax trees."""
    if not file_path.is_file():
        return False, [f"FILE_NOT_FOUND: {file_path}"]
    try:
        tree = ast.parse(file_path.read_text(encoding="utf-8"), filename=str(file_path))
    except (OSError, UnicodeDecodeError, SyntaxError) as exc:
        return True, [f"PYTHON_PARSE_FAILED({type(exc).__name__})"]

    os_aliases = {"os"}
    getenv_aliases = set()
    environ_aliases = set()
    constants: Dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for item in node.names:
                if item.name == "os":
                    os_aliases.add(item.asname or "os")
        elif isinstance(node, ast.ImportFrom) and node.module == "os":
            for item in node.names:
                if item.name == "getenv":
                    getenv_aliases.add(item.asname or item.name)
                elif item.name == "environ":
                    environ_aliases.add(item.asname or item.name)
        elif isinstance(node, (ast.Assign, ast.AnnAssign)):
            value = node.value
            if isinstance(value, ast.Constant) and isinstance(value.value, str):
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                for target in targets:
                    if isinstance(target, ast.Name):
                        constants[target.id] = value.value

    def key_value(node: ast.AST) -> Optional[str]:
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            return node.value
        if isinstance(node, ast.Name):
            return constants.get(node.id)
        return None

    def is_os_environ(node: ast.AST) -> bool:
        return (
            isinstance(node, ast.Attribute)
            and node.attr == "environ"
            and isinstance(node.value, ast.Name)
            and node.value.id in os_aliases
        ) or (isinstance(node, ast.Name) and node.id in environ_aliases)

    violations = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            func = node.func
            reads_env = (
                isinstance(func, ast.Attribute)
                and func.attr == "getenv"
                and isinstance(func.value, ast.Name)
                and func.value.id in os_aliases
            ) or (isinstance(func, ast.Name) and func.id in getenv_aliases) or (
                isinstance(func, ast.Attribute) and func.attr == "get" and is_os_environ(func.value)
            )
            if reads_env and node.args:
                key = key_value(node.args[0])
                if key == "CENSUS_CONTROLLED_CLOCK_EPOCH" or key == "CENSUS_CONTROLLED_CLOCK":
                    violations.append(f"ENV_CLOCK_READ(line={node.lineno}, key={key})")
        elif isinstance(node, ast.Subscript) and is_os_environ(node.value):
            key = key_value(node.slice)
            if key == "CENSUS_CONTROLLED_CLOCK_EPOCH" or key == "CENSUS_CONTROLLED_CLOCK":
                violations.append(f"ENV_CLOCK_READ(line={node.lineno}, key={key})")
    return len(violations) > 0, violations


def discover_runtime_python_closure(repo_root: Path) -> Dict[str, Any]:
    """Follow Python script references and local chain_census imports from the owner entrypoint.

    A referenced file remains in the runtime closure regardless of its directory
    name, including a file under ``tests/`` if production startup code launches it.
    """
    root = Path(repo_root).resolve()
    pending = [RUNTIME_OWNER_ENTRYPOINT]
    discovered = set()
    violations = []

    def resolve_script(reference: str, parent: Path) -> Optional[str]:
        raw = Path(reference)
        options = []
        if raw.is_absolute():
            options.append(raw)
        else:
            options.extend([root / raw, parent / raw])
            if raw.name == reference:
                options.extend((root / "tools" / "chain_census" / raw.name, root / "tests" / raw.name))
        resolved = []
        for option in options:
            try:
                candidate = option.resolve()
                if candidate.is_relative_to(root) and candidate.is_file() and candidate.suffix == ".py":
                    rel = candidate.relative_to(root).as_posix()
                    if rel not in resolved:
                        resolved.append(rel)
            except OSError:
                continue
        return resolved[0] if len(resolved) == 1 else None

    while pending:
        rel = pending.pop()
        if rel in discovered:
            continue
        source = root / rel
        if not source.is_file():
            violations.append(f"RUNTIME_ENTRY_MISSING({rel})")
            continue
        discovered.add(rel)
        try:
            tree = ast.parse(source.read_text(encoding="utf-8"), filename=rel)
        except (OSError, UnicodeDecodeError, SyntaxError) as exc:
            violations.append(f"RUNTIME_PYTHON_PARSE_FAILED({rel},{type(exc).__name__})")
            continue

        references = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and node.value.endswith(".py"):
                references.add(node.value)
            if isinstance(node, ast.Import):
                for item in node.names:
                    if item.name.startswith(RUNTIME_LOCAL_MODULE_PREFIX):
                        references.add(item.name.replace(".", "/") + ".py")
            elif isinstance(node, ast.ImportFrom) and node.module:
                if node.module.startswith(RUNTIME_LOCAL_MODULE_PREFIX):
                    module_path = node.module.replace(".", "/") + ".py"
                    if (root / module_path).is_file():
                        references.add(module_path)
                    for item in node.names:
                        if item.name == "*":
                            continue
                        imported_path = f"{node.module}.{item.name}".replace(".", "/") + ".py"
                        if (root / imported_path).is_file():
                            references.add(imported_path)

        for reference in references:
            target = resolve_script(reference, source.parent)
            if target is None:
                violations.append(f"RUNTIME_REFERENCE_UNRESOLVED({rel}:{reference})")
            elif target not in discovered:
                pending.append(target)

    return {
        "entrypoint": RUNTIME_OWNER_ENTRYPOINT,
        "files": sorted(discovered),
        "pass": not violations,
        "violations": sorted(set(violations)),
    }


def verify_source_closure(
    repo_root: Path,
    expected_manifest: Optional[Dict[str, Any]] = None,
    expected_commit: Optional[str] = None,
    allowed_file_sha_map: Optional[Dict[str, str]] = None,
    parent_approval: Optional[Dict[str, Any]] = None,
    files_to_check: Optional[List[str]] = None,
    expected_manifest_sha256: Optional[str] = None,
    package_file_sha_map: Optional[Dict[str, str]] = None,
    package_sha256: Optional[str] = None,
    actual_package_path: Optional[Path] = None,
    run_id: Optional[str] = None,
    now: Optional[float] = None,
    expected_process_bindings: Optional[Dict[str, Dict[str, Any]]] = None,
    preparer_root: Optional[Path] = None,
) -> Dict[str, Any]:
    """Require complete source provenance and independently supplied admission material.

    ``expected_manifest_sha256`` is the SHA256 of canonical UTF-8 JSON
    (sorted keys, compact separators) for ``expected_manifest``. Approval is a
    structured, run-bound material check; no token string is treated as proof.
    """
    file_list = files_to_check if files_to_check is not None else STANDARD_CLOSURE_FILES
    manifest_files = expected_manifest.get("files") if isinstance(expected_manifest, dict) else None
    expected_shas = dict(manifest_files) if isinstance(manifest_files, dict) else {}
    runtime_closure = discover_runtime_python_closure(repo_root)
    runtime_files = set(runtime_closure["files"])
    runtime_manifest_bound = runtime_files.issubset(set(file_list))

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
                "runtime_scanned": rel_p in runtime_files,
                "envclock_clean": None,
            }
            continue

        calc_sha = compute_sha256(p)
        exp_sha = expected_shas.get(rel_p)
        package_sha = package_file_sha_map.get(rel_p) if isinstance(package_file_sha_map, dict) else None
        hash_match = _is_sha256(exp_sha) and calc_sha == exp_sha
        package_match = _is_sha256(package_sha) and calc_sha == package_sha
        if not hash_match:
            hash_mutations.append(f"{rel_p}(expected_sha_missing_or_mismatch)")
        if not package_match:
            hash_mutations.append(f"{rel_p}(package_sha_missing_or_mismatch)")

        is_runtime_file = rel_p in runtime_files and p.suffix == ".py"
        has_env_viol, v_list = audit_source_for_envclock(p) if is_runtime_file else (False, [])
        if has_env_viol:
            envclock_violations.extend([f"{rel_p}: {v}" for v in v_list])

        file_results[rel_p] = {
            "exists": True,
            "calculated_sha256": calc_sha,
            "expected_sha256": exp_sha,
            "hash_match": hash_match,
            "package_sha256": package_sha,
            "package_match": package_match,
            "runtime_scanned": is_runtime_file,
            "envclock_clean": not has_env_viol if is_runtime_file else None,
            "violations": v_list,
        }

    # Commit verification
    manifest_commit = expected_manifest.get("commit") if isinstance(expected_manifest, dict) else None
    try:
        preparer_commit = subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=preparer_root or repo_root, capture_output=True, text=True, check=True
        ).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        preparer_commit = None
    commit_match = (
        _is_git_sha(expected_commit)
        and _is_git_sha(manifest_commit)
        and expected_commit == manifest_commit
    )
    manifest_sha_actual = _canonical_sha256(expected_manifest) if isinstance(expected_manifest, dict) else None
    manifest_sha_match = _is_sha256(expected_manifest_sha256) and manifest_sha_actual == expected_manifest_sha256
    file_keys_match = (
        len(file_list) == len(STANDARD_CLOSURE_FILES)
        and set(file_list) == set(STANDARD_CLOSURE_FILES)
        and isinstance(manifest_files, dict)
        and set(manifest_files) == set(file_list)
        and isinstance(package_file_sha_map, dict)
        and set(package_file_sha_map) == set(file_list)
        and (allowed_file_sha_map is None or allowed_file_sha_map == manifest_files)
    )
    actual_package_sha = (
        compute_sha256(Path(actual_package_path))
        if actual_package_path is not None and Path(actual_package_path).is_file()
        else None
    )
    package_sha_valid = _is_sha256(package_sha256) and actual_package_sha == package_sha256
    archive_file_map = _archive_sha_map(Path(actual_package_path), file_list) if actual_package_sha else None
    archive_manifest = _archive_manifest(Path(actual_package_path)) if actual_package_sha else None
    archive_internal_files = archive_manifest.get("files") if isinstance(archive_manifest, dict) else None
    source_manifest_key = "source_manifest.json"
    non_recursive_filemap_match = (
        isinstance(archive_internal_files, dict)
        and set(archive_internal_files) == set(manifest_files or {})
        and all(archive_internal_files.get(path) == manifest_files.get(path) for path in (set(manifest_files or {}) - {source_manifest_key}))
        and _is_sha256(archive_internal_files.get(source_manifest_key))
    )
    package_contents_match = (
        isinstance(archive_file_map, dict)
        and set(archive_file_map) == set(file_list)
        and archive_file_map == package_file_sha_map
        and isinstance(archive_manifest, dict)
        and archive_manifest.get("commit") == expected_commit
        and archive_manifest.get("files_count") == len(file_list)
        and non_recursive_filemap_match
    )
    expected_preflight_binding_match = _validate_expected_bindings(expected_process_bindings, manifest_files)

    # Parent approval verification
    parent_approved = False
    parent_status_reason = "NO_PARENT_APPROVAL_MATERIAL_PRESENT"
    approval_reasons = []
    current_now = time.time() if now is None or isinstance(now, bool) else float(now)
    if isinstance(now, bool) or not math.isfinite(current_now):
        approval_reasons.append("CURRENT_TIME_INVALID")
    if not isinstance(parent_approval, dict):
        approval_reasons.append("NO_PARENT_APPROVAL_MATERIAL_PRESENT")
    else:
        required_approval = {
            "source_commit": expected_commit,
            "manifest_sha256": expected_manifest_sha256,
            "package_sha256": package_sha256,
            "file_sha_map": package_file_sha_map,
            "run_id": run_id,
            "preflight_bindings": expected_process_bindings,
        }
        for key, expected_value in required_approval.items():
            if expected_value is None or parent_approval.get(key) != expected_value:
                approval_reasons.append(f"APPROVAL_BINDING_MISSING_OR_MISMATCH({key})")
        valid_from = _finite_number(parent_approval.get("valid_from"))
        expires_at = _finite_number(parent_approval.get("expires_at"))
        if valid_from is None or expires_at is None or valid_from < 0.0 or expires_at < 0.0 or expires_at <= valid_from:
            approval_reasons.append("APPROVAL_VALIDITY_WINDOW_INVALID")
        elif current_now < valid_from or current_now >= expires_at:
            approval_reasons.append("APPROVAL_OUTSIDE_VALIDITY_WINDOW")
        if parent_approval.get("approved") is not True:
            approval_reasons.append("APPROVAL_NOT_EXPLICITLY_GRANTED")
    source_integrity_verified = (
        not missing_files
        and not hash_mutations
        and not envclock_violations
        and runtime_closure["pass"]
        and runtime_manifest_bound
        and commit_match
        and manifest_sha_match
        and file_keys_match
        and package_sha_valid
        and package_contents_match
    )
    parent_approved = isinstance(parent_approval, dict) and not approval_reasons and source_integrity_verified
    if parent_approved:
        parent_status_reason = "PARENT_APPROVAL_MATERIAL_MATCHED"
    elif approval_reasons:
        parent_status_reason = ";".join(approval_reasons)
    else:
        parent_status_reason = "PARENT_MATERIAL_PRESENT_BUT_SOURCE_BINDING_FAILED"

    passed = (
        len(missing_files) == 0
        and len(hash_mutations) == 0
        and len(envclock_violations) == 0
        and runtime_closure["pass"]
        and runtime_manifest_bound
        and commit_match
        and manifest_sha_match
        and file_keys_match
        and package_sha_valid
        and package_contents_match
        and expected_preflight_binding_match
        and parent_approved
    )

    rejection_reasons = []
    if missing_files:
        rejection_reasons.append(f"MISSING_CLOSURE_FILES({len(missing_files)} files missing: {missing_files[:3]})")
    if hash_mutations:
        rejection_reasons.append(f"FILE_HASH_MUTATIONS({len(hash_mutations)} mutations: {hash_mutations[:3]})")
    if envclock_violations:
        rejection_reasons.append(f"ENVCLOCK_BACKDATING_VIOLATIONS({len(envclock_violations)} found)")
    if not runtime_closure["pass"]:
        rejection_reasons.append(f"RUNTIME_CLOSURE_INVALID({runtime_closure['violations']})")
    if not runtime_manifest_bound:
        rejection_reasons.append(f"RUNTIME_CLOSURE_NOT_MANIFEST_BOUND({sorted(runtime_files - set(file_list))})")
    if not commit_match:
        rejection_reasons.append(f"MANIFEST_COMMIT_MISMATCH(expected={expected_commit}, manifest={manifest_commit})")
    if not manifest_sha_match:
        rejection_reasons.append("MANIFEST_SHA_MISSING_OR_MISMATCH")
    if not file_keys_match:
        rejection_reasons.append("FULL_17_FILEMAP_MISSING_OR_MISMATCH")
    if not package_sha_valid:
        rejection_reasons.append("PACKAGE_SHA_MISSING_OR_INVALID")
    if not package_contents_match:
        rejection_reasons.append("ACTUAL_PACKAGE_CONTENTS_DO_NOT_MATCH_FULL_FILEMAP")
    if not expected_preflight_binding_match:
        rejection_reasons.append("EXPECTED_PREFLIGHT_BINDINGS_MISSING_OR_INVALID")
    if not parent_approved:
        rejection_reasons.append(f"PARENT_APPROVAL_DEFICIT({parent_status_reason})")

    status_text = "READY" if passed else ("NOT_APPROVED: " + "; ".join(rejection_reasons))

    return {
        "status": status_text,
        "ready": passed,
        "parent_approved": parent_approved,
        "parent_status_reason": parent_status_reason,
        "source_integrity_verified": source_integrity_verified,
        "runtime_closure": runtime_closure,
        "runtime_manifest_bound": runtime_manifest_bound,
        "total_files_checked": len(file_list),
        "missing_files_count": len(missing_files),
        "hash_mutations_count": len(hash_mutations),
        "envclock_violations_count": len(envclock_violations),
        "commit_match": commit_match,
        "manifest_sha256_expected": expected_manifest_sha256,
        "manifest_sha256_calculated": manifest_sha_actual,
        "manifest_sha256_match": manifest_sha_match,
        "full_filemap_match": file_keys_match,
        "package_sha256": package_sha256,
        "actual_package_sha256": actual_package_sha,
        "actual_package_file_map_match": package_contents_match,
        "package_internal_nonrecursive_filemap_match": non_recursive_filemap_match,
        "expected_preflight_bindings_match": expected_preflight_binding_match,
        "expected_commit": expected_commit,
        "manifest_commit": manifest_commit,
        "preparer_commit": preparer_commit,
        "source_package_commit": manifest_commit,
        "file_results": file_results,
        "rejection_reasons": rejection_reasons,
    }


def _is_sha256(value: Any) -> bool:
    return isinstance(value, str) and re.fullmatch(r"[0-9a-fA-F]{64}", value) is not None


def _validate_expected_bindings(bindings: Any, manifest_files: Any) -> bool:
    roles = {
        "owner": "tools/chain_census/t009_nodeactivate_owner.py",
        "launcher": "tools/chain_census/nodeonly_supervisor.py",
        "gate": "tools/chain_census/nodeonly_rpc_gate.py",
        "health": "tools/chain_census/nodeonly_health_watch.py",
        "log": "tools/chain_census/nodeonly_log_summary.py",
    }
    required = {"pid", "startticks", "boot_id", "exe", "cwd", "argv", "source_sha256"}
    if not isinstance(bindings, dict) or set(bindings) != set(roles) or not isinstance(manifest_files, dict):
        return False
    for role, path in roles.items():
        info = bindings.get(role)
        if not isinstance(info, dict) or not required.issubset(info):
            return False
        if (isinstance(info["pid"], bool) or not isinstance(info["pid"], int) or info["pid"] <= 0
                or isinstance(info["startticks"], bool) or not isinstance(info["startticks"], int) or info["startticks"] <= 0):
            return False
        if not isinstance(info["boot_id"], str) or not info["boot_id"]:
            return False
        if not isinstance(info["exe"], str) or not info["exe"].startswith("/"):
            return False
        if not isinstance(info["cwd"], str) or not os.path.normpath(info["cwd"]).startswith("/data/census_work/"):
            return False
        if not isinstance(info["argv"], list) or not info["argv"] or any(not isinstance(arg, str) for arg in info["argv"]):
            return False
        if not _is_sha256(info["source_sha256"]) or info["source_sha256"] != manifest_files.get(path):
            return False
    return True


def _is_git_sha(value: Any) -> bool:
    return isinstance(value, str) and re.fullmatch(r"[0-9a-fA-F]{40}", value) is not None


def _canonical_sha256(value: Any) -> str:
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _archive_sha_map(archive_path: Path, required_paths: List[str]) -> Optional[Dict[str, str]]:
    """Hash expected regular files inside a tar archive without extracting it."""
    try:
        with tarfile.open(archive_path, "r:*") as archive:
            members = {}
            for member in archive.getmembers():
                if not member.isfile():
                    continue
                name = member.name
                if name.startswith("/") or ".." in name.split("/"):
                    continue
                name = name.removeprefix("./")
                if name.startswith("package/"):
                    name = name[len("package/"):]
                if name in required_paths:
                    if name in members:
                        return None
                    stream = archive.extractfile(member)
                    if stream is None:
                        return None
                    members[name] = hashlib.sha256(stream.read()).hexdigest()
            return members
    except (OSError, tarfile.TarError):
        return None


def _archive_manifest(archive_path: Path) -> Optional[Dict[str, Any]]:
    """Read source_manifest.json as data; never execute archive contents."""
    try:
        with tarfile.open(archive_path, "r:*") as archive:
            matches = [m for m in archive.getmembers() if m.isfile() and Path(m.name).name == "source_manifest.json"]
            if len(matches) != 1:
                return None
            stream = archive.extractfile(matches[0])
            if stream is None:
                return None
            value = json.loads(stream.read().decode("utf-8"))
            return value if isinstance(value, dict) else None
    except (OSError, tarfile.TarError, UnicodeDecodeError, json.JSONDecodeError):
        return None


def _finite_number(value: Any) -> Optional[float]:
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def evaluate_isolated_paths(
    target_run_dir: str,
    target_source_dir: Optional[str] = None,
    run_id: Optional[str] = None,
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
    if not isinstance(run_id, str) or not run_id.strip():
        violations.append("RUN_ID_MISSING")
    elif Path(norm_run).name != run_id:
        violations.append("RUN_DIR_NOT_BOUND_TO_RUN_ID")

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
        if Path(norm_source).name == run_id:
            violations.append("SOURCE_DIR_REUSES_RUN_ID_PATH")
        if norm_source in all_historical:
            violations.append("SOURCE_DIR_COLLIDES_WITH_HISTORICAL_RUN_PATH")
    else:
        violations.append("SOURCE_DIR_MISSING")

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
    if isinstance(now, bool):
        return {
            "status": "DEGENERATE", "pass": False,
            "reason": "CURRENT_TIME_NOT_A_VALID_NUMBER", "calculated_total_budget_seconds": 0.0,
            "shortfall_seconds": None, "current_now": None,
        }
    current_now = time.time() if now is None else float(now)
    if not math.isfinite(current_now):
        return {
            "status": "DEGENERATE", "pass": False,
            "reason": "CURRENT_TIME_NOT_FINITE", "calculated_total_budget_seconds": 0.0,
            "shortfall_seconds": None, "current_now": current_now,
        }

    req_duration = timing_contract.get("requested_duration")
    prep_margin = timing_contract.get("prep_margin")
    cleanup_margin = timing_contract.get("cleanup_margin")
    not_before = timing_contract.get("not_before")
    start_time = timing_contract.get("start")
    hard_deadline = timing_contract.get("hard_deadline")
    start_auth_expires = timing_contract.get("start_authorization_expires")
    allows_walltime_borrowing = timing_contract.get("allows_walltime_borrowing")
    claimed_continuous_durable = timing_contract.get("claimed_continuous_durable")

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
        if isinstance(val, bool):
            degenerate_reasons.append(f"{name}_is_boolean_not_number")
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
    if allows_walltime_borrowing is not False or claimed_continuous_durable is not True:
        violations.append("WALLTIME_BORROWING_OR_NON_DURABLE_DISALLOWED")
    if not_before > start_time:
        violations.append(f"START_BEFORE_NOT_BEFORE(start={start_time} < not_before={not_before})")
    if start_auth_expires < start_time:
        violations.append(f"START_AUTHORIZATION_EXPIRES_BEFORE_START(expires={start_auth_expires} < start={start_time})")
    if current_now < not_before:
        violations.append(f"NOT_BEFORE_NOT_REACHED(now={current_now} < not_before={not_before})")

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
    expected_process_bindings: Optional[Dict[str, Dict[str, Any]]] = None,
    historical_pids: Optional[List[int]] = None,
    expected_boot_id: Optional[str] = None,
    now: Optional[float] = None,
) -> Dict[str, Any]:
    """Evaluate full 5-process preflight evidence (owner/launcher/gate/health/log).
    If evidence is missing or null, must return NOT_RUN / UNKNOWN.
    """
    if evidence is None or expected_process_bindings is None or expected_source_sha_map is None:
        reason = "NO_PREFLIGHT_EVIDENCE_PROVIDED" if evidence is None else "EXPECTED_ROLE_AND_SOURCE_BINDINGS_MISSING"
        return {
            "preflight_status": "NOT_RUN",
            "node_health": "UNKNOWN",
            "passed": False,
            "reason": reason,
            "violations": ["EVIDENCE_NULL" if evidence is None else "EXPECTED_BINDINGS_MISSING"],
            "reused_stale_pid": False,
        }

    if isinstance(now, bool):
        return {"preflight_status": "UNKNOWN", "node_health": "UNKNOWN", "passed": False, "reason": "CURRENT_TIME_NOT_A_VALID_NUMBER", "violations": ["INVALID_NOW"]}
    current_now = time.time() if now is None else float(now)
    if not math.isfinite(current_now):
        return {"preflight_status": "UNKNOWN", "node_health": "UNKNOWN", "passed": False, "reason": "CURRENT_TIME_NOT_FINITE", "violations": ["INVALID_NOW"]}
    violations = []

    # 1. 5 Process Bindings: owner, launcher, gate, health, log
    required_roles = ["owner", "launcher", "gate", "health", "log"]
    if set(expected_process_bindings) != set(required_roles) or set(expected_source_sha_map) != set(required_roles):
        return {
            "preflight_status": "UNKNOWN",
            "node_health": "UNKNOWN",
            "passed": False,
            "reason": "EXPECTED_ROLE_SET_INCOMPLETE",
            "violations": ["EXPECTED_ROLE_SET_INCOMPLETE"],
        }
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
        observed_at = _finite_number(pinfo.get("observed_at"))

        if pid is None or isinstance(pid, bool) or not isinstance(pid, int) or pid <= 0:
            violations.append(f"INVALID_PID({role}={pid})")
        else:
            if pid in stale_pids:
                pid_reuse_detected = True
                violations.append(f"REUSED_STALE_PID({role}={pid})")
            if pid in observed_pids:
                violations.append(f"DUPLICATE_PID_ACROSS_ROLES({role}={pid})")
            observed_pids.add(pid)

        if ticks is None or isinstance(ticks, bool) or not isinstance(ticks, int) or ticks <= 0:
            violations.append(f"INVALID_STARTTICKS({role}={ticks})")

        if not boot_id or not isinstance(boot_id, str):
            violations.append(f"INVALID_BOOT_ID({role}={boot_id})")
        else:
            observed_boot_ids.add(boot_id)

        if not exe or not isinstance(exe, str):
            violations.append(f"INVALID_EXE_PATH({role}={exe})")

        if not cwd or not isinstance(cwd, str) or not os.path.normpath(cwd).startswith("/data/census_work/"):
            violations.append(f"INVALID_OR_NON_ISOLATED_CWD({role}={cwd})")

        if not argv or not isinstance(argv, list):
            violations.append(f"INVALID_ARGV({role}={argv})")

        expected = expected_process_bindings.get(role)
        for field in ("pid", "startticks", "boot_id", "exe", "cwd", "argv", "source_sha256"):
            if field not in expected or pinfo.get(field) != expected.get(field):
                violations.append(f"PROCESS_BINDING_MISMATCH({role}.{field})")
        if not _is_sha256(src_sha) or src_sha != expected_source_sha_map[role]:
            violations.append(f"SOURCE_SHA_MISSING_OR_MISMATCH({role})")
        if observed_at is None or observed_at > current_now or current_now - observed_at > 5.0:
            age = None if observed_at is None else current_now - observed_at
            violations.append(f"PROCESS_OBSERVATION_STALE_OR_FUTURE({role},age={age})")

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
    p4_present = evidence.get("p4_marker_present")

    if p4_present:
        violations.append("P4_MARKER_ACTIVE")

    h_age = _finite_number(health_age)
    if isinstance(health_age, bool) or h_age is None or h_age < 0.0 or h_age > 1.0:
        violations.append(f"HEALTH_AGE_EXCEEDED({health_age}s > 1.0s)")

    c_lag = _finite_number(consumer_lag)
    if isinstance(consumer_lag, bool) or c_lag is None or c_lag < 0.0 or c_lag > 2.0:
        violations.append(f"CONSUMER_LAG_EXCEEDED({consumer_lag}s > 2.0s)")

    observed_clock_num = _finite_number(observed_clock)
    if isinstance(observed_clock, bool) or observed_clock_num is None or observed_clock_num < 0.0:
        violations.append(f"INVALID_OBSERVED_CLOCK({observed_clock})")
    else:
        if observed_clock_num > current_now:
            violations.append(f"OBSERVED_CLOCK_IN_FUTURE(observed={observed_clock_num}, now={current_now}, ahead={observed_clock_num - current_now}s)")
        clock_drift = abs(observed_clock_num - current_now)
        if clock_drift > 5.0:
            violations.append(f"CLOCK_DRIFT_EXCEEDED(observed={observed_clock}, current={current_now}, drift={clock_drift}s > 5.0s)")

    # Finite and < 85% disk checks
    for disk_name, disk_val in [("root_disk", root_disk_pct), ("data_disk", data_disk_pct)]:
        if disk_val is None:
            violations.append(f"{disk_name}_IS_NULL")
            continue
        try:
            if isinstance(disk_val, bool):
                raise ValueError("boolean is not a disk percentage")
            fdisk = float(disk_val)
            if math.isnan(fdisk) or math.isinf(fdisk):
                violations.append(f"{disk_name}_NOT_FINITE({disk_val})")
            elif fdisk < 0.0:
                violations.append(f"{disk_name}_NEGATIVE({fdisk})")
            elif fdisk >= 85.0:
                violations.append(f"{disk_name}_USAGE_HIGH({fdisk}% >= 85.0%, diff={fdisk - 85.0}%)")
        except (TypeError, ValueError):
            violations.append(f"{disk_name}_INVALID_FLOAT({disk_val})")

    if port_18600_exclusive is not True:
        violations.append("PORT_18600_NOT_EXCLUSIVE_TO_OWNER")
    if p4_present is not False:
        violations.append("P4_MARKER_STATE_NOT_EXPLICITLY_ABSENT")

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
    now: Optional[float] = None,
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

    if isinstance(now, bool):
        return {"status": "DEGENERATE", "pass": False, "reason": "CURRENT_TIME_NOT_A_VALID_NUMBER", "records_evaluated": None, "violations": ["INVALID_NOW"]}
    current_now = time.time() if now is None else float(now)
    if not math.isfinite(current_now):
        return {"status": "DEGENERATE", "pass": False, "reason": "CURRENT_TIME_NOT_FINITE", "records_evaluated": None, "violations": ["INVALID_NOW"]}

    records = data_sample.get("records")
    if records is None:
        return {
            "status": "UNKNOWN",
            "pass": False,
            "reason": "RECORDS_MISSING_CALLER_SUMMARY_NOT_EVIDENCE",
            "records_evaluated": None,
            "violations": ["RECORDS_MISSING"],
        }

    if isinstance(records, list):
        if len(records) == 0:
            return {
                "status": "UNKNOWN",
                "pass": False,
                "reason": "records_list_is_empty_n_zero",
                "records_evaluated": None,
            }
        n_records = len(records)
        violations = []
        run_ids = set()
        for i, rec in enumerate(records):
            if not isinstance(rec, dict):
                violations.append(f"RECORD_{i}_NOT_A_DICT")
                continue
            rec_ts = rec.get("timestamp")
            regime = rec.get("regime")
            run_id = rec.get("run_id", "")
            is_chain_ts = rec.get("is_chain_block_timestamp", False)
            event = rec.get("event")
            event_epoch = _finite_number(rec.get("event_epoch_seconds"))
            source = rec.get("source")
            timestamp_basis = rec.get("timestamp_basis")
            observed_at = _finite_number(rec.get("observed_at"))
            if isinstance(run_id, str) and run_id:
                run_ids.add(run_id)
            else:
                violations.append(f"RECORD_{i}_MISSING_RUN_ID")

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
            if timestamp_basis != "independent_observed_wall_clock":
                violations.append(f"RECORD_{i}_TIMESTAMP_BASIS_NOT_INDEPENDENT({timestamp_basis})")

            if event != "DELAYED_FEED_ONLY":
                violations.append(f"RECORD_{i}_INVALID_EVENT({event})")
            if event_epoch is None or event_epoch != EVENT_DELAYED_FEED_EPOCH:
                violations.append(f"RECORD_{i}_EVENT_EPOCH_MISMATCH({event_epoch})")
            if not isinstance(source, str) or not source.strip() or source == EVENT_DELAYED_FEED_LAG_SOURCE:
                violations.append(f"RECORD_{i}_SOURCE_MISSING_OR_USER_REPORTED({source})")
            try:
                timestamp_num = float(rec_ts)
            except (TypeError, ValueError):
                timestamp_num = None
            if observed_at is None or observed_at > current_now or (timestamp_num is not None and observed_at < timestamp_num):
                violations.append(f"RECORD_{i}_OBSERVATION_TIME_INVALID_OR_BEFORE_EVENT({observed_at})")

            if regime != "DELAYED_FEED_ONLY":
                violations.append(f"RECORD_{i}_INVALID_REGIME({regime} != DELAYED_FEED_ONLY)")

            if "86min" in str(run_id).lower():
                violations.append(f"RECORD_{i}_HISTORICAL_86MIN_STITCHING_DETECTED({run_id})")

        if len(run_ids) > 1:
            violations.append(f"MULTIPLE_RUN_IDS_CANNOT_BE_COMBINED({sorted(run_ids)})")

        passed = len(violations) == 0
        return {
            "status": "PASS" if passed else "REJECTED: " + "; ".join(violations),
            "pass": passed,
            "records_evaluated": n_records,
            "violations": violations,
        }

    return {
        "status": "UNKNOWN",
        "pass": False,
        "reason": "RECORDS_MALFORMED_CALLER_SUMMARY_NOT_EVIDENCE",
        "records_evaluated": None,
        "violations": ["RECORDS_MALFORMED"],
    }


def generate_candidate_contract(
    repo_root: Path,
    output_dir: Path,
    timing_contract: Optional[Dict[str, Any]] = None,
    expected_manifest: Optional[Dict[str, Any]] = None,
    expected_manifest_sha256: Optional[str] = None,
    expected_commit: Optional[str] = None,
    allowed_file_sha_map: Optional[Dict[str, str]] = None,
    package_file_sha_map: Optional[Dict[str, str]] = None,
    package_sha256: Optional[str] = None,
    actual_package_path: Optional[Path] = None,
    parent_approval: Optional[Dict[str, Any]] = None,
    preflight_evidence: Optional[Dict[str, Any]] = None,
    expected_process_bindings: Optional[Dict[str, Dict[str, Any]]] = None,
    historical_pids: Optional[List[int]] = None,
    data_sample: Optional[Dict[str, Any]] = None,
    target_run_dir: Optional[str] = None,
    target_source_dir: Optional[str] = None,
    run_id: Optional[str] = None,
    preparer_root: Optional[Path] = None,
    now: Optional[float] = None,
) -> Dict[str, Any]:
    """Generate offline candidate contract specification and save artifacts.
    Enforces candidate=True, accepted=False, live_admissible=False, node_action_permitted=False.
    """
    current_now = time.time() if now is None else float(now)
    iso_now = datetime.fromtimestamp(current_now, tz=timezone.utc).isoformat()

    # Missing authorization data stays missing; no synthetic window is minted.
    if run_id is None:
        run_id = f"t009-newwindow-{uuid.uuid4().hex}"
    if target_run_dir is None:
        target_run_dir = f"/data/census_work/{run_id}"
    if target_source_dir is None:
        target_source_dir = f"/data/census_work/source-{uuid.uuid4().hex}"
    timing_contract = timing_contract or {}

    timing_eval = evaluate_window_deadline_and_budget(timing_contract, now=current_now)

    # 2. Source closure & parent approval verification
    closure_eval = verify_source_closure(
        repo_root=repo_root,
        expected_manifest=expected_manifest,
        expected_commit=expected_commit,
        allowed_file_sha_map=allowed_file_sha_map,
        parent_approval=parent_approval,
        expected_manifest_sha256=expected_manifest_sha256,
        package_file_sha_map=package_file_sha_map,
        package_sha256=package_sha256,
        actual_package_path=actual_package_path,
        run_id=run_id,
        now=current_now,
        expected_process_bindings=expected_process_bindings,
        preparer_root=preparer_root,
    )

    # 3. Path isolation verification
    path_eval = evaluate_isolated_paths(
        target_run_dir=target_run_dir,
        target_source_dir=target_source_dir,
        run_id=run_id,
        historical_run_dirs=KNOWN_HISTORICAL_RUN_DIRS,
    )

    # 4. Preflight evidence evaluation
    role_to_source = {
        "owner": "tools/chain_census/t009_nodeactivate_owner.py",
        "launcher": "tools/chain_census/nodeonly_supervisor.py",
        "gate": "tools/chain_census/nodeonly_rpc_gate.py",
        "health": "tools/chain_census/nodeonly_health_watch.py",
        "log": "tools/chain_census/nodeonly_log_summary.py",
    }
    manifest_map = expected_manifest.get("files", {}) if isinstance(expected_manifest, dict) else {}
    expected_source_map = {role: manifest_map.get(path) for role, path in role_to_source.items()}

    preflight_eval = evaluate_preflight_evidence(
        evidence=preflight_evidence,
        expected_source_sha_map=expected_source_map,
        expected_process_bindings=expected_process_bindings,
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
    candidate_contract_valid = len(rejection_reasons) == 0
    unfreeze_status = "ROUND_3_READY_FOR_REVIEW" if candidate_contract_valid else "ROUND_3_NO_GO"

    contract_payload = {
        "contract_schema_version": "t009_candidate_newwindow_contract_v3",
        "generated_at_utc": iso_now,
        "clock_source": "realtime_time_dot_time_unmanipulated",
        "clock_epoch_seconds": current_now,
        "parent_approval_status": closure_eval["parent_status_reason"],
        "run_id": run_id,
        "candidate": True,
        "accepted": False,
        "live_admissible": False,
        "node_action_permitted": False,
        "node_runs_count": 0,
        "global_stop_asserted": True,
        "unfreeze_round_status": unfreeze_status,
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
            "early_fill_status": "UNKNOWN",
            "gas_status": "UNKNOWN",
            "net_ev_proven": False,
            "net_ev_status": "UNKNOWN",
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
            "source_integrity_verified": closure_eval["source_integrity_verified"],
            "parent_approved": closure_eval["parent_approved"],
            "parent_status_reason": closure_eval["parent_status_reason"],
            "preparer_commit": closure_eval["preparer_commit"],
            "source_package_commit": closure_eval["source_package_commit"],
            "manifest_sha256_expected": closure_eval["manifest_sha256_expected"],
            "manifest_sha256_calculated": closure_eval["manifest_sha256_calculated"],
            "manifest_sha256_match": closure_eval["manifest_sha256_match"],
            "package_sha256_expected": closure_eval["package_sha256"],
            "package_sha256_actual": closure_eval["actual_package_sha256"],
            "package_contents_match": closure_eval["actual_package_file_map_match"],
            "runtime_closure": closure_eval["runtime_closure"],
            "runtime_manifest_bound": closure_eval["runtime_manifest_bound"],
            "envclock_violations_count": closure_eval["envclock_violations_count"],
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
            "candidate_contract_valid": candidate_contract_valid,
            "node_ready_for_execution": contract_admissible_to_node,
            "rejection_reasons": rejection_reasons,
            "next_required_actions": [
                reason for reason, condition in [
                    ("Supply complete parent source commit, canonical manifest SHA, package SHA and 17-file SHA map bound to this run", not closure_eval["ready"]),
                    ("Run an authorized fresh node preflight against all five approved process tuples", not preflight_eval["passed"]),
                    ("Supply complete finite window authorization and fresh observed period records", not timing_eval["pass"] or not sample_eval["pass"]),
                    ("Review this offline candidate before any separate authorization decision", True),
                ] if condition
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
    parser = argparse.ArgumentParser(description="T009 offline new window contract preparer")
    parser.add_argument("--repo-root", type=str, default=".", help="Worktree repository root")
    parser.add_argument("--output-dir", type=str, required=True, help="Destination directory for contract artifacts")
    parser.add_argument("--expected-manifest", type=str, default=None, help="Path to expected manifest JSON")
    parser.add_argument("--expected-manifest-sha256", type=str, default=None, help="Canonical JSON SHA256 from parent material")
    parser.add_argument("--expected-commit", type=str, default=None, help="Expected commit hash")
    parser.add_argument("--package-sha256", type=str, default=None, help="Parent-bound package SHA256")
    parser.add_argument("--actual-package", type=str, default=None, help="Package archive to hash against parent material")
    parser.add_argument("--package-file-sha-map", type=str, default=None, help="JSON path containing exact 17-file package SHA map")
    parser.add_argument("--parent-approval", type=str, default=None, help="JSON path containing run-bound approval fields")
    parser.add_argument("--timing-contract", type=str, default=None, help="JSON path containing finite authorization window fields")
    parser.add_argument("--preflight-evidence", type=str, default=None, help="Path to preflight evidence JSON")
    parser.add_argument("--expected-process-bindings", type=str, default=None, help="JSON path containing exact five approved process tuples")
    parser.add_argument("--data-sample", type=str, default=None, help="Path to data sample JSON")
    parser.add_argument("--target-run-dir", type=str, default=None, help="Target node run dir; generated unique path if omitted")
    parser.add_argument("--target-source-dir", type=str, default=None, help="Distinct source staging path under /data/census_work")
    parser.add_argument("--run-id", type=str, default=None, help="Unique run ID bound by parent approval material")
    args = parser.parse_args()

    repo_root = Path(args.repo_root).resolve()
    output_dir = Path(args.output_dir).resolve()

    exp_manifest = None
    if args.expected_manifest:
        p = Path(args.expected_manifest)
        if p.is_file():
            exp_manifest = json.loads(p.read_text(encoding="utf-8"))

    def read_json_arg(value: Optional[str]) -> Optional[Dict[str, Any]]:
        if value and Path(value).is_file():
            parsed = json.loads(Path(value).read_text(encoding="utf-8"))
            return parsed if isinstance(parsed, dict) else None
        return None

    package_map = read_json_arg(args.package_file_sha_map)
    approval = read_json_arg(args.parent_approval)
    timing = read_json_arg(args.timing_contract)
    expected_bindings = read_json_arg(args.expected_process_bindings)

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
        timing_contract=timing,
        expected_manifest=exp_manifest,
        expected_manifest_sha256=args.expected_manifest_sha256,
        expected_commit=args.expected_commit,
        package_file_sha_map=package_map,
        package_sha256=args.package_sha256,
        actual_package_path=Path(args.actual_package) if args.actual_package else None,
        parent_approval=approval,
        preflight_evidence=preflight_ev,
        expected_process_bindings=expected_bindings,
        data_sample=data_sample,
        target_run_dir=args.target_run_dir,
        target_source_dir=args.target_source_dir,
        run_id=args.run_id,
    )

    print(json.dumps({
        "status": contract["composite_decision"]["rejection_reasons"][0] if contract["composite_decision"]["rejection_reasons"] else "CANDIDATE_CHECKS_PASS_REVIEW_REQUIRED",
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
