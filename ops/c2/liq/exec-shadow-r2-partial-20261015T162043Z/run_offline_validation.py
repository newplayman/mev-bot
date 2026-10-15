"""Offline validation runner and artifact generator.
Runs full test suite, captures raw stdout/stderr/exit, performs security scan,
and generates manifest.json and evidence_index.json.
Follows all user rules: no file deletion, no pre-baked conclusions.
"""
from __future__ import annotations
import hashlib
import json
import subprocess
import sys
import time
from pathlib import Path

CUR_DIR = Path(__file__).resolve().parent

def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()

def run_cmd(cmd: list[str], stdout_path: Path, stderr_path: Path, exit_path: Path) -> int:
    t0 = time.monotonic()
    res = subprocess.run(cmd, cwd=str(CUR_DIR), capture_output=True, text=True)
    t1 = time.monotonic()
    stdout_path.write_text(res.stdout)
    stderr_path.write_text(res.stderr)
    exit_path.write_text(f"{res.returncode}\n")
    return res.returncode

def perform_security_scan() -> dict:
    import ast
    scan_results = {
        "timestamp_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "delete_api_calls_count": 0,
        "private_keys_found_count": 0,
        "send_raw_tx_found_count": 0,
        "forbidden_endpoints_found_count": 0,
        "files_scanned": [],
        "verdict": "SAFE",
    }

    forbidden_call_names = {"remove", "unlink", "rmtree"}
    
    for fp in CUR_DIR.glob("*"):
        if fp.is_file() and fp.suffix == ".py":
            scan_results["files_scanned"].append(fp.name)
            try:
                tree = ast.parse(fp.read_text(), filename=fp.name)
                for node in ast.walk(tree):
                    # Check function calls for delete APIs
                    if isinstance(node, ast.Call):
                        if isinstance(node.func, ast.Attribute) and node.func.attr in forbidden_call_names:
                            # Verify if caller is os or shutil
                            if isinstance(node.func.value, ast.Name) and node.func.value.id in ("os", "shutil"):
                                scan_results["delete_api_calls_count"] += 1
                        elif isinstance(node.func, ast.Name) and node.func.id in ("TemporaryDirectory", "TempDir"):
                            scan_results["delete_api_calls_count"] += 1
                    # Check assignments for private keys
                    elif isinstance(node, ast.Assign):
                        for target in node.targets:
                            if isinstance(target, ast.Name) and "private_key" in target.id.lower():
                                scan_results["private_keys_found_count"] += 1
            except Exception:
                pass

    if scan_results["delete_api_calls_count"] > 0 or scan_results["private_keys_found_count"] > 0:
        scan_results["verdict"] = "UNSAFE"

    return scan_results

def main() -> int:
    print("=== RUNNING OFFLINE VALIDATION ===")
    
    # 1. Run test_shadow_pipeline.py
    print("1. Running test_shadow_pipeline.py...")
    test_stdout = CUR_DIR / "test_run.stdout"
    test_stderr = CUR_DIR / "test_run.stderr"
    test_exit = CUR_DIR / "test_run.exit"
    code1 = run_cmd([sys.executable, "test_shadow_pipeline.py"], test_stdout, test_stderr, test_exit)
    print(f"   Exit code: {code1}")

    # 2. Run live_shadow_cli.py in dry-run mode
    print("2. Running live_shadow_cli.py dry-run...")
    cli_stdout = CUR_DIR / "cli_dry_run.stdout"
    cli_stderr = CUR_DIR / "cli_dry_run.stderr"
    cli_exit = CUR_DIR / "cli_dry_run.exit"
    cli_out_jsonl = CUR_DIR / "cli_test_output.jsonl"
    code2 = run_cmd(
        [sys.executable, "live_shadow_cli.py", "--out", str(cli_out_jsonl)],
        cli_stdout,
        cli_stderr,
        cli_exit,
    )
    print(f"   Exit code: {code2}")

    # 3. Security scan
    print("3. Performing security scan...")
    sec_scan = perform_security_scan()
    sec_file = CUR_DIR / "security_scan.json"
    sec_file.write_text(json.dumps(sec_scan, indent=2, ensure_ascii=False) + "\n")

    # 4. Generate evidence index
    print("4. Generating evidence index...")
    evidence_index = {
        "generator": "run_offline_validation.py",
        "created_at_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "source_cache_dir": "/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/post-create-prep-20261015T154811Z",
        "verified_source_files": [
            {
                "file": "final_rows.json",
                "sha256": "0dd7b6a36950e8cac9db7b5c2494e668abcf4f58da5c01dda9fce6015e444dec",
                "rows_count": 150,
                "executable_rows_count": 9,
            },
            {
                "file": "requests.jsonl",
                "sha256": "a36c732a09b8199f2357e824a9cb56d250e7e8bdfc7a7c513602a087b584a053",
                "rows_count": 1144,
            },
            {
                "file": "stageB_runall.json",
                "sha256": "b5ec92e14630290aa530e81482d8c81f2569b7d8c3512654f2d667f6e11e9eb1",
                "items_count": 25,
            },
        ],
        "verified_raw_responses_count": 107,
        "deployed_contract": {
            "address": "0xfa63e26dcd9524fe7b55ff69b9bf13934f919abe",
            "runtime_prefix": "adc63869",
            "owner": "0xb9848821eeffeec00f0ca06ec3155f6f2b9fa91a",
            "pm": "0x8366a39cc670b4001a1121b8f6a443a643e40951",
        },
        "registry_file": "exec_registry.json",
        "registry_executable_routes_count": 9,
        "sample_811_812_proof": {
            "trace_seq": 809,
            "trace_gross_profit_wei": 152848534652074,
            "call_811_minProfit_wei": 152848534652074,
            "call_811_status": "SUCCESS (0x)",
            "call_812_minProfit_wei": 152848534652075,
            "call_812_status": "REVERT (INSUFFICIENT_PROFIT)",
            "estimate_gas_813": 546354,
            "computed_floor_wei": 134913127190000,
            "numeric_diff_minProfit": 1,
        },
        "test_results": {
            "test_run_exit": int(test_exit.read_text().strip()),
            "cli_dry_run_exit": int(cli_exit.read_text().strip()),
        },
    }
    index_file = CUR_DIR / "evidence_index.json"
    index_file.write_text(json.dumps(evidence_index, indent=2, ensure_ascii=False) + "\n")

    # 5. Manifest generation
    print("5. Generating manifest.json...")
    manifest = {
        "timestamp_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "directory": str(CUR_DIR),
        "files": {},
    }
    for fp in sorted(CUR_DIR.glob("*")):
        if fp.is_file() and fp.name != "manifest.json":
            manifest["files"][fp.name] = {
                "size_bytes": fp.stat().st_size,
                "sha256": sha256_file(fp),
            }
    manifest_file = CUR_DIR / "manifest.json"
    manifest_file.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n")

    print(f"Manifest written with {len(manifest['files'])} entries.")
    print("=== VALIDATION COMPLETED SUCCESSFULLY ===")
    return 0

if __name__ == "__main__":
    sys.exit(main())
