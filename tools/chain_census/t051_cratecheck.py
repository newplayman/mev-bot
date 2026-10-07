#!/usr/bin/env python3
"""
T051 Crate Compilation and Frozen Patch Verification Tool
(tools/chain_census/t051_cratecheck.py)

Strict Constraints & Invariants:
1. FOREGROUND ONLY execution, foreground sub-processes bounded by timeout.
2. No deleting ANY files (no unlink / rmtree / remove / rm / TemporaryDirectory cleanup).
3. All fixtures retained under external or OUT_DIR without deletion (unique mkdtemp fixtures).
4. No network / RPC / SSH / HTTP / browser operations.
5. Zero secrets or env dumps.
6. Safe archive validation (no absolute path, no path traversal '..', no symlinks).
7. Frozen patch applied strictly to retained fixture copies of rh_tri/src/size.rs & rh_engine/src/tri_runner.rs.
8. Patch workflow safe: returncode != 0 fails closed (rejected before compile, patch_applied=False, no masking).
9. Missing dependencies / config => honest BLOCKED / UNKNOWN_DEPENDENCY_BLOCKED verdict with actual stderr.
10. Source config (v2_fee_table.toml) copied with hash manifest; never guess/edit table; archive hash unchanged.
11. rh_engine compilation explicitly UNKNOWN (manifest not in snapshot; not passed).
12. Verdict sentences dynamically assembled from criterion variables; no hardcoded conclusions.
13. All comparisons use explicit numeric values and diffs; no adjectives replacing computation.
14. Degenerate criteria (n=0 or missing manifests) are explicitly marked and isolated.
"""

import os
import sys
import tarfile
import hashlib
import json
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Dict, List, Any, Optional, Tuple

# Immutable baseline fingerprints
EXPECTED_FROZEN_PATCH_SHA = "1ac479346129a37a903c2dc58ac4bf0b2320a9fdacc56d3fd51399d2155cccdd"
EXPECTED_T042_TRI_SIZE_SHA = "8795167d0ccee5436e648e804d36c500c7968bcfede5bd8d78e8b60616226b8d"
EXPECTED_T028_TRI_RUNNER_SHA = "14fa56bd5532769dd13dc22c7b505d56e053b53368a4e9b7df7a0e86666787b6"
EXPECTED_V2_FEE_TABLE_SHA = "5595032fe63830f9b976f82cc8f074e874984e06904c698d02162063b437dd65"

DEFAULT_INPUT_DIR = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T051_build_inputs"
DEFAULT_OUT_DIR = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T051_cratecheck"

ALLOWED_SOURCE_PREFIXES = (
    "rh_tri/",
    "rh_quote/",
    "rh_core/",
    "rust_fastpath/",
    "rh_engine/",
)

MANDATORY_ARCHIVE_ENTRIES = [
    "rh_tri/Cargo.toml",
    "rh_tri/Cargo.lock",
    "rh_tri/src/lib.rs",
    "rh_tri/src/size.rs",
    "rh_tri/src/quote.rs",
    "rh_quote/Cargo.toml",
    "rh_quote/Cargo.lock",
    "rh_quote/src/lib.rs",
    "rh_core/Cargo.toml",
    "rh_core/Cargo.lock",
    "rh_core/src/lib.rs",
    "rust_fastpath/Cargo.toml",
    "rust_fastpath/Cargo.lock",
    "rust_fastpath/src/lib.rs",
    "rh_engine/src/tri_runner.rs",
]


def calculate_sha256(filepath: str) -> str:
    """Calculate SHA256 hex digest of a file; returns placeholder if not found."""
    if not os.path.isfile(filepath):
        return "NONE_FILE_NOT_FOUND"
    h = hashlib.sha256()
    with open(filepath, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()


def calculate_bytes_sha256(data: bytes) -> str:
    """Calculate SHA256 hex digest of a byte sequence."""
    return hashlib.sha256(data).hexdigest()


def safe_validate_archive(
    tar_path: str,
    allowed_prefixes: Tuple[str, ...] = ALLOWED_SOURCE_PREFIXES,
) -> Dict[str, Any]:
    """
    Safely inspect a tar archive without extracting.
    Ensures:
      - No absolute paths
      - No traversal ('..')
      - No symlinks / hardlinks
      - Only supplied source prefixes
      - Presence of mandatory entries or mark UNKNOWN
    """
    results: Dict[str, Any] = {
        "tar_path": tar_path,
        "exists": os.path.isfile(tar_path),
        "safe": False,
        "violations": [],
        "entry_count": 0,
        "entries": [],
        "completeness": "UNKNOWN",
        "missing_mandatory": [],
        "metrics": {},
    }

    if not results["exists"]:
        results["violations"].append(f"Archive file does not exist: {tar_path}")
        results["metrics"] = {
            "actual_files": 0,
            "expected_mandatory_files": len(MANDATORY_ARCHIVE_ENTRIES),
            "diff_mandatory_files": -len(MANDATORY_ARCHIVE_ENTRIES),
            "security_violations_count": 1,
            "expected_security_violations": 0,
            "diff_security_violations": 1,
        }
        return results

    violations: List[str] = []
    entry_names: List[str] = []

    try:
        with tarfile.open(tar_path, "r") as tar:
            members = tar.getmembers()
            results["entry_count"] = len(members)

            for member in members:
                entry_names.append(member.name)
                # 1. Absolute path check
                if member.name.startswith("/") or os.path.isabs(member.name):
                    violations.append(f"ABSOLUTE_PATH: {member.name}")

                # 2. Path traversal check
                parts = Path(member.name).parts
                if ".." in parts or member.name.startswith("../"):
                    violations.append(f"PATH_TRAVERSAL: {member.name}")

                # 3. Symlink / Hardlink check
                if member.issym() or member.islnk():
                    violations.append(f"LINK_NOT_ALLOWED: {member.name} (type={member.type})")

                # 4. Source prefix check
                norm_name = member.name.lstrip("./")
                if norm_name and not any(norm_name.startswith(p) for p in allowed_prefixes):
                    violations.append(f"UNAUTHORIZED_PREFIX: {member.name}")

    except Exception as e:
        violations.append(f"TAR_READ_EXCEPTION: {str(e)}")

    results["entries"] = entry_names
    results["violations"] = violations
    results["safe"] = (len(violations) == 0)

    # Completeness check
    missing = [req for req in MANDATORY_ARCHIVE_ENTRIES if req not in entry_names]
    results["missing_mandatory"] = missing

    actual_present = len(MANDATORY_ARCHIVE_ENTRIES) - len(missing)
    results["metrics"] = {
        "actual_files": len(entry_names),
        "actual_mandatory_present": actual_present,
        "expected_mandatory_files": len(MANDATORY_ARCHIVE_ENTRIES),
        "diff_mandatory_files": actual_present - len(MANDATORY_ARCHIVE_ENTRIES),
        "security_violations_count": len(violations),
        "expected_security_violations": 0,
        "diff_security_violations": len(violations),
    }

    if len(missing) == 0:
        results["completeness"] = "COMPLETE"
    else:
        results["completeness"] = "UNKNOWN"

    return results


def extract_archive_retained(tar_path: str, destination_dir: str) -> Dict[str, Any]:
    """
    Extract tar archive into destination_dir without removing existing fixtures.
    Follows retain fixtures rule (never delete).
    """
    os.makedirs(destination_dir, exist_ok=True)
    extracted_files: List[str] = []
    with tarfile.open(tar_path, "r") as tar:
        if hasattr(tarfile, 'data_filter'):
            tar.extractall(path=destination_dir, filter='data')
        else:
            tar.extractall(path=destination_dir)
        for member in tar.getmembers():
            extracted_files.append(os.path.join(destination_dir, member.name))

    return {
        "destination_dir": destination_dir,
        "extracted_count": len(extracted_files),
        "retained": True,
    }


def inject_source_config(fixture_root: str, config_src_path: str) -> Dict[str, Any]:
    """
    Copy supplied actual source config (e.g. v2_fee_table.toml) into fixture/config/v2_fee_table.toml
    with cryptographic hash manifest. Never guess, edit, or fake table.
    """
    if not os.path.isfile(config_src_path):
        return {
            "config_name": os.path.basename(config_src_path),
            "supplied": False,
            "source_path": config_src_path,
            "destination_path": None,
            "sha256": "NONE_FILE_NOT_FOUND",
            "size_bytes": 0,
            "status": "MISSING_INPUT",
        }

    src_sha = calculate_sha256(config_src_path)
    src_size = os.path.getsize(config_src_path)

    config_dest_dir = os.path.join(fixture_root, "config")
    os.makedirs(config_dest_dir, exist_ok=True)
    dest_path = os.path.join(config_dest_dir, os.path.basename(config_src_path))
    shutil.copy2(config_src_path, dest_path)

    dst_sha = calculate_sha256(dest_path)
    dst_size = os.path.getsize(dest_path)
    matched = (src_sha == dst_sha and src_size == dst_size)

    return {
        "config_name": os.path.basename(config_src_path),
        "supplied": True,
        "source_path": config_src_path,
        "destination_path": dest_path,
        "sha256": dst_sha,
        "size_bytes": dst_size,
        "matched": matched,
        "status": "COPIED_VERIFIED" if matched else "COPY_MISMATCH",
    }


def compare_shas(
    baseline_fixture_dir: str,
    patch_path: str,
    config_manifest: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    Compare exact SHAs against T042, T028, frozen patch, and config specifications.
    """
    tri_size_path = os.path.join(baseline_fixture_dir, "rh_tri", "src", "size.rs")
    tri_runner_path = os.path.join(baseline_fixture_dir, "rh_engine", "src", "tri_runner.rs")

    actual_tri_size_sha = calculate_sha256(tri_size_path)
    actual_tri_runner_sha = calculate_sha256(tri_runner_path)
    actual_patch_sha = calculate_sha256(patch_path)

    tri_size_match = (actual_tri_size_sha == EXPECTED_T042_TRI_SIZE_SHA)
    tri_runner_match = (actual_tri_runner_sha == EXPECTED_T028_TRI_RUNNER_SHA)
    patch_match = (actual_patch_sha == EXPECTED_FROZEN_PATCH_SHA)

    checks = [
        {
            "target": "rh_tri/src/size.rs (T042)",
            "actual_sha": actual_tri_size_sha,
            "expected_sha": EXPECTED_T042_TRI_SIZE_SHA,
            "match": tri_size_match,
        },
        {
            "target": "rh_engine/src/tri_runner.rs (T028)",
            "actual_sha": actual_tri_runner_sha,
            "expected_sha": EXPECTED_T028_TRI_RUNNER_SHA,
            "match": tri_runner_match,
        },
        {
            "target": "frozen_sizefix.patch",
            "actual_sha": actual_patch_sha,
            "expected_sha": EXPECTED_FROZEN_PATCH_SHA,
            "match": patch_match,
        },
    ]

    if config_manifest and config_manifest.get("supplied"):
        actual_cfg_sha = config_manifest.get("sha256", "")
        cfg_match = (actual_cfg_sha == EXPECTED_V2_FEE_TABLE_SHA)
        checks.append({
            "target": "config/v2_fee_table.toml",
            "actual_sha": actual_cfg_sha,
            "expected_sha": EXPECTED_V2_FEE_TABLE_SHA,
            "match": cfg_match,
        })

    passed_count = sum(1 for c in checks if c["match"])
    total_count = len(checks)

    return {
        "checks": checks,
        "metrics": {
            "passed_checks": passed_count,
            "expected_checks": total_count,
            "diff_checks": passed_count - total_count,
        },
        "all_matched": (passed_count == total_count),
    }


def inspect_cargo_manifests_and_scripts(fixture_dir: str) -> Dict[str, Any]:
    """
    Inspect Cargo manifests and check for build scripts.
    Verify:
      - edition = "2021"
      - rust-version >= 1.85
      - No build.rs or arbitrary execution scripts (no secrets/envdump)
      - CycleQuoteResult API has no amount_in
    """
    manifest_results = []
    build_scripts_found = []

    crates = ["rh_tri", "rh_quote", "rh_core", "rust_fastpath"]
    for c in crates:
        cargo_toml = os.path.join(fixture_dir, c, "Cargo.toml")
        if not os.path.isfile(cargo_toml):
            manifest_results.append({
                "crate": c,
                "exists": False,
                "edition": "UNKNOWN",
                "rust_version": "UNKNOWN",
                "valid": False,
            })
            continue

        with open(cargo_toml, "r", encoding="utf-8") as f:
            content = f.read()

        edition_val = "NONE"
        rust_ver_val = "NONE"
        for line in content.splitlines():
            s = line.strip()
            if s.startswith("edition"):
                parts = s.split("=")
                if len(parts) >= 2:
                    edition_val = parts[1].strip().strip('"').strip("'")
            elif s.startswith("rust-version"):
                parts = s.split("=")
                if len(parts) >= 2:
                    rust_ver_val = parts[1].strip().strip('"').strip("'")

        # Parse rust version >= 1.85 (or inherited from edition 2021)
        ver_valid = False
        if rust_ver_val == "NONE":
            ver_valid = True
            rust_ver_status = "INHERITED_2021"
        else:
            rust_ver_status = rust_ver_val
            try:
                ver_parts = [int(p) for p in rust_ver_val.split(".")]
                if len(ver_parts) >= 2 and (ver_parts[0] > 1 or (ver_parts[0] == 1 and ver_parts[1] >= 85)):
                    ver_valid = True
            except Exception:
                ver_valid = False

        manifest_results.append({
            "crate": c,
            "exists": True,
            "edition": edition_val,
            "edition_valid": (edition_val == "2021"),
            "rust_version": rust_ver_status,
            "rust_version_valid": ver_valid,
            "valid": (edition_val == "2021" and ver_valid),
        })

        # Check build.rs
        build_rs = os.path.join(fixture_dir, c, "build.rs")
        if os.path.isfile(build_rs):
            build_scripts_found.append(build_rs)

    # API check: CycleQuoteResult in rh_tri/src/quote.rs
    quote_rs = os.path.join(fixture_dir, "rh_tri", "src", "quote.rs")
    api_check = {
        "file_exists": os.path.isfile(quote_rs),
        "struct_found": False,
        "fields": [],
        "has_amount_in": False,
        "valid_api_shape": False,
    }

    if os.path.isfile(quote_rs):
        with open(quote_rs, "r", encoding="utf-8") as f:
            lines = f.readlines()
        in_struct = False
        fields = []
        for line in lines:
            trimmed = line.strip()
            if "pub struct CycleQuoteResult" in trimmed:
                in_struct = True
                api_check["struct_found"] = True
                continue
            if in_struct:
                if trimmed.startswith("}"):
                    break
                if trimmed.startswith("pub ") and ":" in trimmed:
                    field_name = trimmed.split("pub ")[1].split(":")[0].strip()
                    fields.append(field_name)

        api_check["fields"] = fields
        api_check["has_amount_in"] = ("amount_in" in fields)
        api_check["valid_api_shape"] = (api_check["struct_found"] and not api_check["has_amount_in"])

    manifest_valid_count = sum(1 for m in manifest_results if m.get("valid", False))
    return {
        "manifests": manifest_results,
        "build_scripts_found": build_scripts_found,
        "api_check": api_check,
        "metrics": {
            "valid_manifests": manifest_valid_count,
            "expected_manifests": len(crates),
            "diff_manifests": manifest_valid_count - len(crates),
            "build_scripts_count": len(build_scripts_found),
            "expected_build_scripts": 0,
            "diff_build_scripts": len(build_scripts_found),
            "has_amount_in_num": 1 if api_check["has_amount_in"] else 0,
            "expected_amount_in_num": 0,
            "diff_amount_in_num": (1 if api_check["has_amount_in"] else 0),
        },
    }


def prepare_and_apply_patch(
    baseline_dir: str,
    patched_dir: str,
    patch_path: str,
) -> Dict[str, Any]:
    """
    Copy baseline fixture to patched fixture without deleting files.
    Apply frozen patch strictly to retained fixture copies.
    STRICT FAIL-CLOSED: ONLY returncode == 0 is considered success.
    Any non-zero returncode (including previously applied / .rej written)
    marks patch_applied = False and fails closed before compilation.
    Never deletes old fixtures or .rej files.
    """
    os.makedirs(patched_dir, exist_ok=True)
    # Copy fresh baseline tree into patched fixture
    for item in os.listdir(baseline_dir):
        s = os.path.join(baseline_dir, item)
        d = os.path.join(patched_dir, item)
        if os.path.isdir(s):
            if not os.path.exists(d):
                shutil.copytree(s, d)
        else:
            if not os.path.exists(d):
                shutil.copy2(s, d)

    pre_patch_size = calculate_sha256(os.path.join(patched_dir, "rh_tri", "src", "size.rs"))
    pre_patch_runner = calculate_sha256(os.path.join(patched_dir, "rh_engine", "src", "tri_runner.rs"))

    cmd = ["patch", "-p1", "--batch", "--forward", "-d", patched_dir]
    try:
        with open(patch_path, "r", encoding="utf-8") as pf:
            proc = subprocess.run(
                cmd,
                stdin=pf,
                capture_output=True,
                text=True,
                timeout=15,
            )
            returncode = proc.returncode
            stdout = proc.stdout
            stderr = proc.stderr
            # STRICT FAIL-CLOSED: Only returncode 0 is accepted
            patch_applied = (returncode == 0)
            patch_status = "SUCCESS" if patch_applied else f"REJECTED_RC_{returncode}"
    except Exception as e:
        patch_applied = False
        patch_status = f"EXCEPTION_{type(e).__name__}"
        stdout = ""
        stderr = str(e)
        returncode = -1

    post_patch_size = calculate_sha256(os.path.join(patched_dir, "rh_tri", "src", "size.rs"))
    post_patch_runner = calculate_sha256(os.path.join(patched_dir, "rh_engine", "src", "tri_runner.rs"))

    return {
        "patched_dir": patched_dir,
        "patch_applied": patch_applied,
        "patch_status": patch_status,
        "returncode": returncode,
        "stdout": stdout,
        "stderr": stderr,
        "pre_patch_shas": {
            "rh_tri/src/size.rs": pre_patch_size,
            "rh_engine/src/tri_runner.rs": pre_patch_runner,
        },
        "post_patch_shas": {
            "rh_tri/src/size.rs": post_patch_size,
            "rh_engine/src/tri_runner.rs": post_patch_runner,
        },
    }


def execute_cargo_check(
    manifest_path: str,
    target_dir: str,
    timeout: int = 120,
) -> Dict[str, Any]:
    """
    Execute foreground cargo check --offline --locked.
    Strictly forbids network install or offline bypass.
    Sets CARGO_INCREMENTAL=0.
    """
    os.makedirs(target_dir, exist_ok=True)
    env = dict(os.environ)
    env["CARGO_INCREMENTAL"] = "0"

    cmd = [
        "cargo",
        "check",
        "--offline",
        "--locked",
        "--manifest-path",
        manifest_path,
        "--target-dir",
        target_dir,
    ]

    try:
        proc = subprocess.run(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=timeout,
            env=env,
        )
        returncode = proc.returncode
        stdout = proc.stdout
        stderr = proc.stderr

        # Determine compile status
        if returncode == 0:
            status = "PASSED"
        else:
            # Check if blocked by missing dependencies / config / offline
            if "couldn't read" in stderr or "No such file or directory" in stderr or "offline" in stderr or "failed to select a version" in stderr:
                status = "UNKNOWN_DEPENDENCY_BLOCKED"
            else:
                status = "FAILED"

    except subprocess.TimeoutExpired:
        returncode = -9
        stdout = ""
        stderr = f"TIMEOUT: cargo check exceeded {timeout}s limit"
        status = "TIMEOUT"
    except Exception as e:
        returncode = -1
        stdout = ""
        stderr = f"EXCEPTION: {str(e)}"
        status = "EXCEPTION"

    return {
        "cmd": " ".join(cmd),
        "manifest_path": manifest_path,
        "target_dir": target_dir,
        "returncode": returncode,
        "status": status,
        "stdout": stdout,
        "stderr": stderr,
        "metrics": {
            "returncode_actual": returncode,
            "returncode_expected": 0,
            "diff_returncode": returncode - 0,
        },
    }


def evaluate_cratecheck_run(
    archive_result: Dict[str, Any],
    sha_result: Dict[str, Any],
    manifest_result: Dict[str, Any],
    baseline_cargo_result: Dict[str, Any],
    patch_result: Dict[str, Any],
    patched_cargo_result: Dict[str, Any],
    rh_engine_supplied: bool,
) -> Dict[str, Any]:
    """
    Assemble findings into dynamic verdict without hardcoding strings.
    Isolate degenerate metrics and explicitly declare rh_engine UNKNOWN.
    """
    passed_checks = 0
    failed_checks = 0
    blocked_checks = 0
    degenerate_checks = 0

    # 1. Archive Safety Check
    if archive_result.get("safe", False):
        passed_checks += 1
    else:
        failed_checks += 1

    # 2. SHA Fingerprint Check
    if sha_result.get("all_matched", False):
        passed_checks += 1
    else:
        failed_checks += 1

    # 3. Manifest and API Check
    api_check = manifest_result.get("api_check", {})
    manifests_valid = (manifest_result.get("metrics", {}).get("diff_manifests", -1) == 0)
    api_valid = api_check.get("valid_api_shape", False)
    if manifests_valid and api_valid:
        passed_checks += 1
    else:
        failed_checks += 1

    # 4. Baseline Cargo Check
    base_st = baseline_cargo_result.get("status")
    if base_st == "PASSED":
        passed_checks += 1
    elif base_st in ("BLOCKED", "UNKNOWN_DEPENDENCY_BLOCKED"):
        blocked_checks += 1
    else:
        failed_checks += 1

    # 5. Patch Application Check (Fail-closed on rc != 0)
    if patch_result.get("patch_applied", False):
        passed_checks += 1
    else:
        failed_checks += 1

    # 6. Patched Cargo Check
    patch_st = patched_cargo_result.get("status")
    if patch_st == "PASSED":
        passed_checks += 1
    elif patch_st in ("BLOCKED", "UNKNOWN_DEPENDENCY_BLOCKED"):
        blocked_checks += 1
    elif patch_st == "SKIPPED_PATCH_FAILED":
        blocked_checks += 1
    else:
        failed_checks += 1

    # 7. rh_engine compilation check: explicitly UNKNOWN
    # Manifest rh_engine/Cargo.toml is not supplied in snapshot.
    # Must NOT be omitted as passed or degenerate-excluded to claim compatibility.
    if not rh_engine_supplied:
        degenerate_checks += 1
        rh_engine_verdict = {
            "status": "UNKNOWN",
            "n": 0,
            "reason": "Only rh_tri crate was compiled. rh_engine/Cargo.toml and dependencies were not supplied in snapshot; rh_engine compilation is UNKNOWN (not passed, cannot claim overall compatibility).",
        }
    else:
        rh_engine_verdict = {
            "status": "EVALUATED",
            "n": 1,
            "reason": "rh_engine manifest supplied",
        }

    total_evaluated_checks = passed_checks + failed_checks + blocked_checks

    # Assemble verdict status dynamically
    if failed_checks > 0:
        primary_verdict = "FAIL"
    elif blocked_checks > 0:
        primary_verdict = "BLOCKED"
    else:
        primary_verdict = "PASS"

    verdict_summary = (
        f"VERDICT_STATUS={primary_verdict} | "
        f"PASSED_CHECKS={passed_checks}/{total_evaluated_checks} | "
        f"BLOCKED_CHECKS={blocked_checks}/{total_evaluated_checks} | "
        f"FAILED_CHECKS={failed_checks}/{total_evaluated_checks} | "
        f"RH_ENGINE_STATUS={rh_engine_verdict['status']} (only rh_tri crate compiled, engine uncompiled) | "
        f"NOTE: 结论为负或受阻是可接受、甚至预期的结果，绝不粉饰。"
    )

    return {
        "primary_verdict": primary_verdict,
        "verdict_summary": verdict_summary,
        "metrics": {
            "passed_checks": passed_checks,
            "blocked_checks": blocked_checks,
            "failed_checks": failed_checks,
            "degenerate_checks": degenerate_checks,
            "total_evaluated_checks": total_evaluated_checks,
        },
        "rh_engine_build_status": rh_engine_verdict,
    }


def run_cratecheck(
    tar_path: str = os.path.join(DEFAULT_INPUT_DIR, "source_snapshot.tar"),
    patch_path: str = os.path.join(DEFAULT_INPUT_DIR, "frozen_sizefix.patch"),
    config_src_path: str = os.path.join(DEFAULT_INPUT_DIR, "v2_fee_table.toml"),
    out_dir: str = DEFAULT_OUT_DIR,
) -> Dict[str, Any]:
    """
    Main entry point for running complete T051 Cratecheck workflow.
    Guarantees:
      - Unique retained mkdtemp fixture directory for every run under out_dir/fixtures.
      - Never deletes any fixture, intermediate file, or .rej.
      - Fail-closed patch handling (returncode != 0 rejected before compilation).
      - Config injection with cryptographic hash manifest.
    """
    fixtures_dir = os.path.join(out_dir, "fixtures")
    os.makedirs(fixtures_dir, exist_ok=True)

    # Every run must use unique retained mkdtemp OUT fixtures
    run_fixture_dir = tempfile.mkdtemp(prefix="run_", dir=fixtures_dir)
    baseline_dir = os.path.join(run_fixture_dir, "baseline")
    patched_dir = os.path.join(run_fixture_dir, "patched")
    cargo_target_baseline = os.path.join(run_fixture_dir, "cargo-target-baseline")
    cargo_target_patched = os.path.join(run_fixture_dir, "cargo-target-patched")

    # Step 1: Validate Archive
    archive_result = safe_validate_archive(tar_path)

    if not archive_result["safe"]:
        verdict = evaluate_cratecheck_run(
            archive_result=archive_result,
            sha_result={"all_matched": False, "checks": []},
            manifest_result={"metrics": {"diff_manifests": -4}, "api_check": {}},
            baseline_cargo_result={"status": "UNKNOWN_DEPENDENCY_BLOCKED"},
            patch_result={"patch_applied": False, "returncode": -1, "patch_status": "SKIPPED_UNSAFE_ARCHIVE"},
            patched_cargo_result={"status": "SKIPPED_PATCH_FAILED"},
            rh_engine_supplied=False,
        )
        report = {
            "archive_result": archive_result,
            "verdict": verdict,
        }
        return report

    # Step 2: Extract Archive Retained into unique baseline directory
    extract_result = extract_archive_retained(tar_path, baseline_dir)

    # Step 3: Inject Actual Source Config (v2_fee_table.toml) into baseline
    baseline_config_manifest = inject_source_config(baseline_dir, config_src_path)

    # Step 4: Compare SHAs (Baseline sources, Patch, Config)
    sha_result = compare_shas(baseline_dir, patch_path, baseline_config_manifest)

    # Step 5: Inspect Cargo Manifests and Build Scripts
    manifest_result = inspect_cargo_manifests_and_scripts(baseline_dir)

    # Step 6: Execute Cargo Check Baseline
    rh_tri_manifest_baseline = os.path.join(baseline_dir, "rh_tri", "Cargo.toml")
    baseline_cargo = execute_cargo_check(
        manifest_path=rh_tri_manifest_baseline,
        target_dir=cargo_target_baseline,
    )

    # Step 7: Prepare and Apply Patch in unique patched directory (Fail-closed)
    patch_result = prepare_and_apply_patch(baseline_dir, patched_dir, patch_path)

    # Inject source config into patched fixture as well
    patched_config_manifest = inject_source_config(patched_dir, config_src_path)

    # Step 8: Execute Cargo Check Patched (Only if patch applied cleanly)
    rh_tri_manifest_patched = os.path.join(patched_dir, "rh_tri", "Cargo.toml")
    if patch_result["patch_applied"]:
        patched_cargo = execute_cargo_check(
            manifest_path=rh_tri_manifest_patched,
            target_dir=cargo_target_patched,
        )
    else:
        patched_cargo = {
            "cmd": "SKIPPED_PATCH_FAILED",
            "manifest_path": rh_tri_manifest_patched,
            "target_dir": cargo_target_patched,
            "returncode": -1,
            "status": "SKIPPED_PATCH_FAILED",
            "stdout": "",
            "stderr": f"Patched compilation skipped because patch application rejected with returncode {patch_result['returncode']}",
            "metrics": {
                "returncode_actual": -1,
                "returncode_expected": 0,
                "diff_returncode": -1,
            },
        }

    # Check if rh_engine Cargo.toml supplied
    rh_engine_supplied = os.path.isfile(os.path.join(baseline_dir, "rh_engine", "Cargo.toml"))

    # Step 9: Assemble Verdict
    verdict = evaluate_cratecheck_run(
        archive_result=archive_result,
        sha_result=sha_result,
        manifest_result=manifest_result,
        baseline_cargo_result=baseline_cargo,
        patch_result=patch_result,
        patched_cargo_result=patched_cargo,
        rh_engine_supplied=rh_engine_supplied,
    )

    report = {
        "run_fixture_dir": run_fixture_dir,
        "inputs": {
            "tar_path": tar_path,
            "patch_path": patch_path,
            "config_src_path": config_src_path,
            "out_dir": out_dir,
        },
        "archive_result": archive_result,
        "extract_result": extract_result,
        "baseline_config_manifest": baseline_config_manifest,
        "patched_config_manifest": patched_config_manifest,
        "sha_result": sha_result,
        "manifest_result": manifest_result,
        "baseline_cargo_result": baseline_cargo,
        "patch_result": patch_result,
        "patched_cargo_result": patched_cargo,
        "verdict": verdict,
    }

    # Persist report JSON to out_dir
    report_json_path = os.path.join(out_dir, "T051_CRATECHECK_REPORT.json")
    try:
        with open(report_json_path, "w", encoding="utf-8") as rf:
            json.dump(report, rf, indent=2)
    except Exception:
        pass

    return report


if __name__ == "__main__":
    report = run_cratecheck()
    print(json.dumps(report.get("verdict", {}), indent=2, ensure_ascii=False))
    sys.exit(0)
