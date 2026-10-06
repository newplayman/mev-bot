#!/usr/bin/env python3
"""tools/live/dryrun_sign_compare.py -- Compare rh-signer-dryrun vs 8eef5af Python executor_signer.

Signs the exact same inputs using the Python reference ExecutorSigner and compares the resulting
raw tx bytes and tx hash byte-for-byte against the output of rh-signer-dryrun.

Two ways to obtain the Python reference:
  --py-root DIR   (node mode, NO git needed) import executor_signer / arbplan and their deps
                  directly from an existing live-engine checkout (DIR contains tools/live/
                  executor_signer.py). The checkout is only read: bytecode writing is disabled
                  and nothing is written under DIR.
  (no --py-root)  git mode: extract the reference files from `--commit` with `git show` into a
                  private (0700) work directory created next to --rust-out.

Safety: the key file is only handed to the Python loader; key material is never printed or
written. All files this script creates are 0600 (O_EXCL, never overwritten) and are refused
under /tmp or in world-writable directories. There are no /tmp defaults.

Anti-fabrication rules:
- No hardcoded conclusion strings.
- All conclusions assembled dynamically from variables.
- Explicit numbers and differences.
- Degenerate cases flagged as DEGENERATE.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional


def extract_git_files(commit: str, dest_dir: Path) -> Path:
    """Extract required python files from the specified git commit into a temporary package."""
    live_dir = dest_dir / "tools" / "live"
    live_dir.mkdir(parents=True, exist_ok=True)
    files_to_extract = [
        "signer.py",
        "executor_signer.py",
        "arbplan.py",
        "arbplan_decode.py",
    ]
    for filename in files_to_extract:
        target = live_dir / filename
        rel_path = f"tools/live/{filename}"
        content = subprocess.check_output(
            ["git", "show", f"{commit}:{rel_path}"],
            stderr=subprocess.DEVNULL,
        )
        target.write_bytes(content)
    return dest_dir


FORBIDDEN_PREFIXES = ("/tmp", "/private/tmp", "/var/tmp", "/private/var/tmp", "/dev/shm")


def check_private_dir(directory: Path, what: str) -> Optional[str]:
    """Return an error string if `directory` is unsuitable for outputs, else None."""
    try:
        canon = directory.resolve(strict=True)
    except OSError as exc:
        return f"{what}: directory {directory} not accessible ({type(exc).__name__})"
    for pre in FORBIDDEN_PREFIXES:
        if canon == Path(pre) or Path(pre) in canon.parents:
            return f"{what}: directory {canon} is under shared temp location {pre}; use a private 0700 directory"
    st = canon.stat()
    if not stat.S_ISDIR(st.st_mode):
        return f"{what}: {canon} is not a directory"
    if st.st_mode & 0o002:
        return f"{what}: directory {canon} is world-writable (mode {st.st_mode & 0o777:04o})"
    if st.st_uid != os.getuid():
        return f"{what}: directory {canon} is not owned by the current user"
    return None


def check_new_output_path(path: Path, what: str) -> Optional[str]:
    """Output must be a not-yet-existing file in a private directory."""
    if path.exists() or path.is_symlink():
        return f"{what}: {path} already exists (refusing to overwrite or reuse)"
    parent = path.parent if str(path.parent) else Path(".")
    return check_private_dir(parent, what)


def write_new_0600(path: Path, data: bytes) -> None:
    fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
    except BaseException:
        raise
    os.chmod(str(path), 0o600)


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def keccak256_hex(raw: bytes) -> str:
    from Crypto.Hash import keccak  # dependency of the reference arbplan module itself

    h = keccak.new(digest_bits=256)
    h.update(raw)
    return "0x" + h.hexdigest()


def load_reference_from_py_root(py_root: Path):
    """Import the reference modules read-only from an existing checkout (no git)."""
    root = py_root.resolve()
    es_file = root / "tools" / "live" / "executor_signer.py"
    ap_file = root / "tools" / "live" / "arbplan.py"
    for f in (es_file, ap_file):
        if not f.is_file():
            raise FileNotFoundError(f"--py-root {root}: missing {f.relative_to(root)}")
    # never write bytecode into the live-engine checkout
    sys.dont_write_bytecode = True
    os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
    # drop this script's own directory (tools/live/) so sibling files cannot shadow checkout modules
    script_dir = str(Path(__file__).resolve().parent)
    sys.path[:] = [p for p in sys.path if p not in ("", script_dir)]
    for name in [n for n in sys.modules if n == "tools" or n.startswith("tools.")]:
        del sys.modules[name]
    sys.path.insert(0, str(root))
    import importlib

    ap_mod = importlib.import_module("tools.live.arbplan")
    es_mod = importlib.import_module("tools.live.executor_signer")
    for mod, f in ((ap_mod, ap_file), (es_mod, es_file)):
        if Path(mod.__file__).resolve() != f:
            raise ImportError(f"{mod.__name__} resolved to {mod.__file__}, expected {f}")
    meta = {
        "REFERENCE_MODE": "py-root",
        "REFERENCE_ROOT": str(root),
        "REFERENCE_EXECUTOR_SIGNER_SHA256": sha256_file(es_file),
        "REFERENCE_ARBPLAN_SHA256": sha256_file(ap_file),
    }
    return ap_mod, es_mod, meta


def load_reference_from_git(commit: str, work_dir: Path):
    """git mode: extract signer files from `commit` into work_dir and import them."""
    extract_git_files(commit, work_dir)
    live_dir = work_dir / "tools" / "live"
    repo_root = Path(__file__).resolve().parent.parent.parent
    if str(repo_root) not in sys.path:
        sys.path.insert(0, str(repo_root))
    sys.dont_write_bytecode = True
    import importlib
    import tools
    import tools.live

    tools.live.__file__ = str(live_dir / "__init__.py")
    tools.live.__path__.insert(0, str(live_dir))
    ap_mod = importlib.import_module("tools.live.arbplan")
    importlib.reload(ap_mod)
    es_mod = importlib.import_module("tools.live.executor_signer")
    importlib.reload(es_mod)
    meta = {
        "REFERENCE_MODE": "git-show",
        "REFERENCE_COMMIT": commit,
        "REFERENCE_EXECUTOR_SIGNER_SHA256": sha256_file(live_dir / "executor_signer.py"),
        "REFERENCE_ARBPLAN_SHA256": sha256_file(live_dir / "arbplan.py"),
    }
    return ap_mod, es_mod, meta


def run_comparison(
    key_file: str,
    expected_address: str,
    orders_file: str,
    rust_out_file: str,
    commit: str = "8eef5af",
    rust_bin: Optional[str] = None,
    executor_address: str = "0x742A5a4734c8Fd002C7d0a4a6C868873cb34718D",
    max_orders: Optional[int] = None,
    py_root: Optional[str] = None,
    report_out: Optional[str] = None,
) -> int:
    orders_path = Path(orders_file).resolve()
    if not orders_path.exists():
        sys.stderr.write(f"Error: orders file not found: {orders_path}\n")
        return 2

    rust_out_path = Path(rust_out_file).absolute()
    if rust_bin:
        # Fresh run: never reuse a stale output file; rh-signer-dryrun refuses to overwrite as well.
        err = check_new_output_path(rust_out_path, "rust-out")
        if err:
            sys.stderr.write(f"Error: {err}\n")
            return 2
        cmd = [
            rust_bin,
            "--key-file", key_file,
            "--expected-address", expected_address,
            "--orders", str(orders_path),
            "--out", str(rust_out_path),
            "--executor-address", executor_address,
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True)
        if proc.returncode != 0:
            sys.stderr.write(f"rh-signer-dryrun failed (rc={proc.returncode}):\n{proc.stderr}\n")
            return proc.returncode
    if not rust_out_path.exists():
        sys.stderr.write(f"Error: rust output file not found: {rust_out_path}\n")
        return 2
    if report_out:
        err = check_new_output_path(Path(report_out).absolute(), "report-out")
        if err:
            sys.stderr.write(f"Error: {err}\n")
            return 2

    work_dir: Optional[Path] = None
    try:
        try:
            if py_root:
                ap_mod, es_mod, ref_meta = load_reference_from_py_root(Path(py_root))
            else:
                err = check_private_dir(rust_out_path.parent, "work dir")
                if err:
                    sys.stderr.write(f"Error: {err}\n")
                    return 2
                work_dir = Path(tempfile.mkdtemp(prefix="dryrun_ref_", dir=str(rust_out_path.parent)))
                ap_mod, es_mod, ref_meta = load_reference_from_git(commit, work_dir)
            ArbPlan = ap_mod.ArbPlan
            encode_execute_arb_calldata = ap_mod.encode_execute_arb_calldata
            ExecutorSigner = es_mod.ExecutorSigner
        except Exception as exc:
            sys.stderr.write(f"Failed to import reference modules: {type(exc).__name__}: {exc}\n")
            return 3

        allowed_tokens = [
            "0x0bd7d308f8e1639fab988df18a8011f41eacad73", # WETH
            "0x5fc5360d0400a0fd4f2af552add042d716f1d168", # USDC
            "0x38b2d137f8646b2b48981442c5b967d8f4bc9243", # USDT
        ]
        allowed_pools = [
            "0x1111111111111111111111111111111111111111",
            "0x2222222222222222222222222222222222222222",
            "0x3333333333333333333333333333333333333333",
            "0x4444444444444444444444444444444444444444",
            "0x5555555555555555555555555555555555555555",
            "0x77c25b9386d47de62e0155c393696e9f43f7e6d036c6ca52f66735ccbb8808a7",
            "0xfcfae8fa0bd6da961bcf5d990f27690932deac4f093e99bf3e871691c6586593",
            "0x0e492ab6dafd5a263afd4449e73e89145182704728c61725e81914e4bbbfeeb6",
        ]
        max_caps = {
            "0x5fc5360d0400a0fd4f2af552add042d716f1d168": 500_000_000,
            "0x38b2d137f8646b2b48981442c5b967d8f4bc9243": 500_000_000,
            "0x0bd7d308f8e1639fab988df18a8011f41eacad73": 10_000_000_000_000_000_000,
        }

        try:
            signer = ExecutorSigner.from_key_file(
                key_file,
                executor_address=executor_address,
                allowed_tokens=allowed_tokens,
                allowed_pools=allowed_pools,
                max_amount_in_by_token=max_caps,
                executor_version="v2",
            )
        except Exception as exc:
            # only the exception TYPE is reported: nothing derived from key material is printed
            sys.stderr.write(f"Failed to load key / build reference signer: {type(exc).__name__}\n")
            return 4

        # Expected address check
        derived_address = signer.address
        if expected_address.lower() != derived_address.lower():
            sys.stderr.write(
                f"Expected address mismatch: derived {derived_address}, expected {expected_address}\n"
            )
            return 4

        # Read rust output lines
        rust_records: List[Dict[str, Any]] = []
        with open(rust_out_path, "r", encoding="utf-8") as f:
            for line in f:
                line_str = line.strip()
                if line_str:
                    rust_records.append(json.loads(line_str))

        # Read orders lines
        order_records: List[Dict[str, Any]] = []
        with open(orders_path, "r", encoding="utf-8") as f:
            for line in f:
                line_str = line.strip()
                if not line_str:
                    continue
                rec = json.loads(line_str)
                if rec.get("expected") and rec.get("expected") != "ok":
                    continue
                order_records.append(rec)
                if max_orders is not None and len(order_records) >= max_orders:
                    break

        n_orders = len(order_records)
        n_rust = len(rust_records)

        diffs = []
        n_integrity_bad = 0
        n_checked = min(n_orders, n_rust)

        for idx in range(n_checked):
            o_rec = order_records[idx]
            r_rec = rust_records[idx]

            case_id = o_rec.get("case_id") or o_rec.get("order_id") or f"order_{idx}"
            plan_dict = o_rec.get("plan") or o_rec.get("arb_plan")
            if plan_dict is None:
                diffs.append({"index": idx, "case_id": case_id, "error": "missing plan dict"})
                continue

            leg_a_hex = plan_dict.get("legA") or plan_dict.get("leg_a")
            leg_b_hex = plan_dict.get("legB") or plan_dict.get("leg_b")
            t_quote = plan_dict.get("tokenQuote") or plan_dict.get("token_quote")
            t_base = plan_dict.get("tokenBase") or plan_dict.get("token_base")

            leg_a_clean = leg_a_hex[2:] if leg_a_hex.startswith("0x") else leg_a_hex
            leg_b_clean = leg_b_hex[2:] if leg_b_hex.startswith("0x") else leg_b_hex

            plan = ArbPlan(
                leg_a=bytes.fromhex(leg_a_clean),
                leg_b=bytes.fromhex(leg_b_clean),
                token_quote=t_quote,
                token_base=t_base,
                direction=int(plan_dict["direction"]),
                amount_in=int(plan_dict.get("amountIn") or plan_dict.get("amount_in")),
                min_profit=int(plan_dict.get("minProfit") or plan_dict.get("min_profit")),
                deadline=int(plan_dict["deadline"]),
                max_block_number=int(plan_dict.get("maxBlockNumber") or plan_dict.get("max_block_number")),
            )
            sim_cd = encode_execute_arb_calldata(plan)
            calldata_hex = o_rec.get("calldata_hex")
            if not calldata_hex:
                diffs.append({"index": idx, "case_id": case_id, "error": "missing calldata_hex in order"})
                continue

            inputs = o_rec.get("inputs") or o_rec
            nonce = int(inputs.get("nonce", idx))
            gas_limit = int(inputs.get("gas_limit", 600_000))
            max_fee_per_gas = int(inputs.get("max_fee_per_gas", 50_000_000))
            max_prio_fee = int(inputs.get("max_priority_fee_per_gas", 0))
            current_block = int(inputs.get("l2_head_block", 80_507_010))
            now_val = float(inputs.get("now_unix", 1_791_174_746.0))

            try:
                py_signed = signer.sign_execute_arb(
                    calldata_hex=calldata_hex,
                    nonce=nonce,
                    gas_limit=gas_limit,
                    max_fee_per_gas=max_fee_per_gas,
                    max_priority_fee_per_gas=max_prio_fee,
                    current_block=current_block,
                    now=now_val,
                    sim_calldata=sim_cd,
                )
            except Exception as exc:
                diffs.append({"index": idx, "case_id": case_id, "error": f"python signing exception: {exc}"})
                continue

            py_raw_hex = "0x" + py_signed.raw.hex().lower()
            py_tx_hash = py_signed.tx_hash.lower()

            rust_raw_hex = r_rec.get("raw_tx_hex", "").lower()
            rust_tx_hash = r_rec.get("tx_hash", "").lower()

            raw_mismatch = (py_raw_hex != rust_raw_hex)
            hash_mismatch = (py_tx_hash != rust_tx_hash)
            # extra integrity checks on the Rust output itself
            rust_case = r_rec.get("case_id")
            case_mismatch = rust_case is not None and str(rust_case) != str(case_id)
            try:
                rust_hash_not_keccak = keccak256_hex(bytes.fromhex(rust_raw_hex[2:])) != rust_tx_hash
            except Exception:
                rust_hash_not_keccak = True
            if case_mismatch or rust_hash_not_keccak:
                n_integrity_bad += 1

            if raw_mismatch or hash_mismatch or case_mismatch or rust_hash_not_keccak:
                diffs.append({
                    "index": idx,
                    "case_id": case_id,
                    "raw_diff": raw_mismatch,
                    "hash_diff": hash_mismatch,
                    "case_id_diff": case_mismatch,
                    "rust_hash_not_keccak_of_raw": rust_hash_not_keccak,
                    "python_hash": py_tx_hash,
                    "rust_hash": rust_tx_hash,
                    "python_raw_len": len(py_raw_hex),
                    "rust_raw_len": len(rust_raw_hex),
                })

        # Anti-fabrication assembly: every verdict string is built from the counters below
        is_degenerate = (n_checked == 0) or (n_orders != n_rust)
        bad_raw = {d["index"] for d in diffs if d.get("raw_diff") or "error" in d}
        bad_hash = {d["index"] for d in diffs if d.get("hash_diff") or "error" in d}
        n_raw_identical = n_checked - len(bad_raw)
        n_hash_identical = n_checked - len(bad_hash)
        diff_count = len(diffs)

        lines_out = ["=== DRYRUN SIGN COMPARISON RESULTS ==="]
        for k, v in ref_meta.items():
            lines_out.append(f"{k}: {v}")
        lines_out += [
            f"DERIVED_SIGNER_ADDRESS: {derived_address}",
            f"EXPECTED_SIGNER_ADDRESS: {expected_address}",
            f"ORDERS_FILE: {orders_path}",
            f"RUST_OUT_FILE: {rust_out_path}",
            f"TOTAL_ORDERS_PARSED: {n_orders}",
            f"RUST_OUTPUT_COUNT: {n_rust}",
            f"COMPARED_COUNT: {n_checked}",
            f"IDENTICAL_RAW_TX_BYTES: {n_raw_identical}/{n_checked} (delta={n_checked - n_raw_identical})",
            f"IDENTICAL_TX_HASHES: {n_hash_identical}/{n_checked} (delta={n_checked - n_hash_identical})",
            f"RUST_INTEGRITY_VIOLATIONS (case_id mismatch or hash!=keccak(raw)): {n_integrity_bad}",
            f"MISMATCH_COUNT: {diff_count}",
        ]
        if is_degenerate:
            verdict = f"DEGENERATE (n_orders={n_orders}, n_rust={n_rust}, compared={n_checked})"
            rc = 5
        elif diff_count == 0 and n_checked > 0:
            verdict = f"PASS (exact byte-for-byte match: {n_raw_identical}/{n_checked} raw, {n_hash_identical}/{n_checked} hashes, diff={diff_count})"
            rc = 0
        else:
            verdict = f"FAIL (mismatches detected: {diff_count} diffs of {n_checked} compared)"
            rc = 1
        lines_out.append(f"VERDICT: {verdict}")
        if rc == 1:
            for d in diffs[:10]:
                lines_out.append(f"  DIFF at index {d['index']} [{d.get('case_id')}]: {d}")
        print("\n".join(lines_out))

        if report_out:
            report = {
                "reference": ref_meta,
                "derived_signer_address": derived_address,
                "expected_signer_address": expected_address,
                "n_orders": n_orders,
                "n_rust": n_rust,
                "n_compared": n_checked,
                "n_raw_identical": n_raw_identical,
                "n_hash_identical": n_hash_identical,
                "n_integrity_violations": n_integrity_bad,
                "diff_count": diff_count,
                "verdict": verdict,
                "exit_code": rc,
            }
            write_new_0600(Path(report_out).absolute(), (json.dumps(report, indent=2) + "\n").encode())
        return rc
    finally:
        if work_dir is not None:
            shutil.rmtree(work_dir, ignore_errors=True)


def main():
    parser = argparse.ArgumentParser(description="Compare rh-signer-dryrun vs the Python reference executor_signer (8eef5af)")
    parser.add_argument("--key-file", required=True, help="Path to 0600 private key file (never printed)")
    parser.add_argument("--expected-address", required=True, help="Expected checksummed signer address")
    parser.add_argument("--orders", required=True, help="Input orders jsonl (e.g. tools/live/golden/golden_60.jsonl)")
    parser.add_argument("--rust-out", required=True, help="Rust output jsonl; with --rust-bin it must NOT exist yet (created 0600), without --rust-bin it must already exist. Must not be under /tmp.")
    parser.add_argument("--rust-bin", default=None, help="Path to rh-signer-dryrun binary; if omitted, --rust-out must be a pre-computed file")
    parser.add_argument("--py-root", default=None, help="Live-engine checkout containing tools/live/executor_signer.py; imported read-only, no git needed. If omitted, git mode (--commit) is used.")
    parser.add_argument("--commit", default="8eef5af", help="git mode only: commit for the reference Python signer")
    parser.add_argument("--executor-address", default="0x742A5a4734c8Fd002C7d0a4a6C868873cb34718D", help="Executor address")
    parser.add_argument("--max-orders", type=int, default=None, help="Max orders to compare")
    parser.add_argument("--report-out", default=None, help="Optional JSON summary (created 0600, must not exist, not under /tmp)")

    args = parser.parse_args()
    rc = run_comparison(
        key_file=args.key_file,
        expected_address=args.expected_address,
        orders_file=args.orders,
        rust_out_file=args.rust_out,
        commit=args.commit,
        rust_bin=args.rust_bin,
        executor_address=args.executor_address,
        max_orders=args.max_orders,
        py_root=args.py_root,
        report_out=args.report_out,
    )
    sys.exit(rc)


if __name__ == "__main__":
    main()
