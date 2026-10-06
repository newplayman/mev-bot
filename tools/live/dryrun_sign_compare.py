#!/usr/bin/env python3
"""tools/live/dryrun_sign_compare.py -- Compare rh-signer-dryrun vs 8eef5af Python executor_signer.

Extracts executor_signer and arbplan modules from git commit 8eef5af into a temporary directory,
signs the exact same inputs using Python's ExecutorSigner, and compares the resulting raw tx
bytes and tx hash byte-for-byte against the output of rh-signer-dryrun.

Anti-fabrication rules:
- No hardcoded conclusion strings.
- All conclusions assembled dynamically from variables.
- Explicit numbers and differences.
- Degenerate cases flagged as DEGENERATE.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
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


def run_comparison(
    key_file: str,
    expected_address: str,
    orders_file: str,
    rust_out_file: str,
    commit: str = "8eef5af",
    rust_bin: Optional[str] = None,
    executor_address: str = "0x742A5a4734c8Fd002C7d0a4a6C868873cb34718D",
    max_orders: Optional[int] = None,
) -> int:
    orders_path = Path(orders_file).resolve()
    if not orders_path.exists():
        sys.stderr.write(f"Error: orders file not found: {orders_path}\n")
        return 2

    # If rust_out_file does not exist and rust_bin is given, run rh-signer-dryrun
    rust_out_path = Path(rust_out_file).resolve()
    if not rust_out_path.exists() and rust_bin:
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

    # Extract 8eef5af Python signer into tempdir
    repo_root = Path(__file__).resolve().parent.parent.parent
    if str(repo_root) not in sys.path:
        sys.path.insert(0, str(repo_root))

    with tempfile.TemporaryDirectory() as td:
        temp_pkg = Path(td)
        extract_git_files(commit, temp_pkg)
        live_dir = temp_pkg / "tools" / "live"

        try:
            import tools
            import tools.live
            tools.live.__file__ = str(live_dir / "__init__.py")
            tools.live.__path__.insert(0, str(live_dir))

            import importlib
            ap_mod = importlib.import_module("tools.live.arbplan")
            importlib.reload(ap_mod)
            es_mod = importlib.import_module("tools.live.executor_signer")
            importlib.reload(es_mod)

            ArbPlan = ap_mod.ArbPlan
            encode_execute_arb_calldata = ap_mod.encode_execute_arb_calldata
            ExecutorSigner = es_mod.ExecutorSigner
        except Exception as exc:
            sys.stderr.write(f"Failed to import modules from commit {commit}: {exc}\n")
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

        signer = ExecutorSigner.from_key_file(
            key_file,
            executor_address=executor_address,
            allowed_tokens=allowed_tokens,
            allowed_pools=allowed_pools,
            max_amount_in_by_token=max_caps,
            executor_version="v2",
        )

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

            if raw_mismatch or hash_mismatch:
                diffs.append({
                    "index": idx,
                    "case_id": case_id,
                    "raw_diff": raw_mismatch,
                    "hash_diff": hash_mismatch,
                    "python_hash": py_tx_hash,
                    "rust_hash": rust_tx_hash,
                    "python_raw_len": len(py_raw_hex),
                    "rust_raw_len": len(rust_raw_hex),
                })

        # Anti-fabrication assembly
        is_degenerate = (n_checked == 0) or (n_orders != n_rust)
        n_raw_identical = sum(1 for i in range(n_checked) if not any(d["index"] == i and d.get("raw_diff") for d in diffs))
        n_hash_identical = sum(1 for i in range(n_checked) if not any(d["index"] == i and d.get("hash_diff") for d in diffs))
        diff_count = len(diffs)

        print("=== DRYRUN SIGN COMPARISON RESULTS ===")
        print(f"PYTHON_REFERENCE_COMMIT: {commit}")
        print(f"DERIVED_SIGNER_ADDRESS: {derived_address}")
        print(f"EXPECTED_SIGNER_ADDRESS: {expected_address}")
        print(f"ORDERS_FILE: {orders_path}")
        print(f"TOTAL_ORDERS_PARSED: {n_orders}")
        print(f"RUST_OUTPUT_COUNT: {n_rust}")
        print(f"COMPARED_COUNT: {n_checked}")
        print(f"IDENTICAL_RAW_TX_BYTES: {n_raw_identical}/{n_checked} (delta={n_checked - n_raw_identical})")
        print(f"IDENTICAL_TX_HASHES: {n_hash_identical}/{n_checked} (delta={n_checked - n_hash_identical})")
        print(f"MISMATCH_COUNT: {diff_count}")

        if is_degenerate:
            print(f"VERDICT: DEGENERATE (n_orders={n_orders}, n_rust={n_rust}, compared={n_checked})")
            return 5

        if diff_count == 0 and n_checked > 0:
            print(f"VERDICT: PASS (exact byte-for-byte match: {n_checked}/{n_checked} identical, diff=0)")
            return 0
        else:
            print(f"VERDICT: FAIL (mismatches detected: {diff_count} diffs)")
            for d in diffs[:10]:
                print(f"  DIFF at index {d['index']} [{d.get('case_id')}]: {d}")
            return 1


def main():
    parser = argparse.ArgumentParser(description="Compare rh-signer-dryrun vs 8eef5af Python executor_signer")
    parser.add_argument("--key-file", required=True, help="Path to 0600 private key file")
    parser.add_argument("--expected-address", required=True, help="Expected checksummed signer address")
    parser.add_argument("--orders", default="tools/live/golden/golden_60.jsonl", help="Input orders jsonl")
    parser.add_argument("--rust-out", default="tools/live/golden/out_60.jsonl", help="Rust output jsonl")
    parser.add_argument("--rust-bin", default="rh_signer/target/release/rh-signer-dryrun", help="Path to rh-signer-dryrun binary")
    parser.add_argument("--commit", default="8eef5af", help="Git commit for reference Python signer")
    parser.add_argument("--executor-address", default="0x742A5a4734c8Fd002C7d0a4a6C868873cb34718D", help="Executor address")
    parser.add_argument("--max-orders", type=int, default=None, help="Max orders to compare")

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
    )
    sys.exit(rc)


if __name__ == "__main__":
    main()
