#!/usr/bin/env python3
"""
rh_signer/tools/check_release_absence.py

Proves absence of #[cfg(test)] test injection hooks in release artifact (rlib).
Runs `cargo build --release`, then scans `target/release/librh_signer.rlib` with
both `nm` and `strings` for any test-only hook symbols and strings.

Strictly adheres to Anti-Fabrication principles:
- No hardcoded conclusion strings.
- Verdict dynamically constructed from count variables.
- Exits 0 on total_matches == 0, 1 otherwise.
"""

import os
import subprocess
import sys
from pathlib import Path

TARGET_SYMBOLS = [
    "test_signing_key_override",
    "test_signature_tamper_hook",
    "set_test_signing_key_override",
    "set_test_signature_tamper_hook",
    "with_test_signing_key_override",
]

def run_command(cmd, cwd):
    p = subprocess.run(cmd, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    return p.returncode, p.stdout, p.stderr

def main():
    script_dir = Path(__file__).resolve().parent
    signer_dir = script_dir.parent

    print(f"[*] Building release artifact in {signer_dir}...")
    ret, stdout, stderr = run_command(["cargo", "build", "--release"], cwd=signer_dir)
    if ret != 0:
        print(f"[!] `cargo build --release` failed with exit code {ret}:\n{stderr}")
        sys.exit(1)

    candidate_paths = []
    if "CARGO_TARGET_DIR" in os.environ:
        candidate_paths.append(Path(os.environ["CARGO_TARGET_DIR"]) / "release" / "librh_signer.rlib")
    candidate_paths.append(signer_dir / "target" / "release" / "librh_signer.rlib")
    candidate_paths.append(signer_dir.parent / "target" / "release" / "librh_signer.rlib")

    rlib_path = None
    for p in candidate_paths:
        if p.is_file():
            rlib_path = p
            break
    if not rlib_path:
        checked_str = "\n".join(f"  - {p}" for p in candidate_paths)
        print(f"[!] Release artifact not found. Checked locations:\n{checked_str}")
        sys.exit(1)

    rlib_size = rlib_path.stat().st_size
    print(f"[+] Found release artifact: {rlib_path.name} (size: {rlib_size} bytes)")

    # Run `nm` scan
    ret_nm, out_nm, err_nm = run_command(["nm", str(rlib_path)], cwd=signer_dir)
    # nm may return 0 or non-zero depending on platform archive format, but stdout contains symbol lines

    # Run `strings` scan
    ret_str, out_str, err_str = run_command(["strings", str(rlib_path)], cwd=signer_dir)

    results = []
    total_matches = 0

    for sym in TARGET_SYMBOLS:
        nm_matches = [line.strip() for line in out_nm.splitlines() if sym in line]
        strings_matches = [line.strip() for line in out_str.splitlines() if sym in line]
        sym_match_count = len(nm_matches) + len(strings_matches)
        total_matches += sym_match_count
        status = "ABSENT" if sym_match_count == 0 else f"PRESENT({sym_match_count})"
        results.append({
            "symbol": sym,
            "nm_count": len(nm_matches),
            "strings_count": len(strings_matches),
            "total_count": sym_match_count,
            "status": status,
        })

    # Verdict assembly strictly from data
    verdict = "PASS" if total_matches == 0 else "FAIL"

    print("\n" + "=" * 70)
    print("RELEASE ARTIFACT ABSENCE AUDIT REPORT")
    print("=" * 70)
    print(f"Artifact: {rlib_path}")
    print(f"File size: {rlib_size} bytes")
    print(f"Total target patterns checked: {len(TARGET_SYMBOLS)}")
    print(f"Total symbol/string occurrences detected: {total_matches}")
    print(f"Overall verdict: {verdict}")
    print("-" * 70)
    print(f"{'Target Symbol / Identifier':<35} | {'nm':<5} | {'strings':<8} | {'Status':<10}")
    print("-" * 70)
    for r in results:
        print(f"{r['symbol']:<35} | {r['nm_count']:<5} | {r['strings_count']:<8} | {r['status']:<10}")
    print("=" * 70 + "\n")

    if total_matches > 0:
        print(f"[!] Audit failed: detected {total_matches} occurrences of test-only identifiers in release artifact.")
        sys.exit(1)
    else:
        print("[+] Audit passed: exactly 0 test-only symbols/strings present in release artifact.")
        sys.exit(0)

if __name__ == "__main__":
    main()
