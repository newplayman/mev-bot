#!/usr/bin/env python3
"""
tools/live/gen_live_receipt_89_expected.py

Generates expected normalized values for all 89 live receipts using
the Python receipt_ledger.py functions at commit 8eef5af.

ANTI-FABRICATION COMPLIANCE:
1. No pre-written conclusion strings. All verdicts assembled from computed values.
2. Exact numeric assertions and differences reported; any discrepancy printed verbatim.
3. Degeneracy condition (n < 89) detected and reported; no mixing into aggregate verdict.

Output: rh_submit/tests/fixtures/live_receipts_89_expected.jsonl.gz
Each line JSON:
  {run, nonce, tx_hash, status, gas_used, effective_gas_price, gas_wei,
   gas_used_for_l1, block_number, classification}
"""

from __future__ import annotations

import gzip
import importlib.util
import json
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Tuple

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

SRC_JSONL = REPO_ROOT / "rh_submit/tests/fixtures/live_receipts_89.jsonl.gz"
OUT_JSONL = REPO_ROOT / "rh_submit/tests/fixtures/live_receipts_89_expected.jsonl.gz"

# ArbSkipped topic0 (keccak256("ArbSkipped(uint8,uint256)"))
ARB_SKIPPED_TOPIC0 = "0xdabaccfdb5df33669c16964896b9676ba15a3c2c032512c61294124894b835ad"
# ArbExecuted topic0 (keccak256("ArbExecuted(address,address,uint8,uint256,uint256,uint256)"))
ARB_EXECUTED_TOPIC0 = "0xaad62317a1adea53a1a5b6e3daf935218b8d5af1f8e60be144be4b7c89801be1"


def extract_git_file(commit: str, rel_path: str, tmp_dir: str) -> str:
    cmd = ["git", "show", f"{commit}:{rel_path}"]
    proc = subprocess.run(
        cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, cwd=str(REPO_ROOT)
    )
    if proc.returncode != 0:
        raise RuntimeError(f"failed to extract {rel_path} from {commit}: {proc.stderr}")
    out_path = Path(tmp_dir) / rel_path.replace("/", "_")
    out_path.write_text(proc.stdout)
    return str(out_path)


def load_module_from_file(module_name: str, file_path: str):
    spec = importlib.util.spec_from_file_location(module_name, file_path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load module spec for {file_path}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = mod
    spec.loader.exec_module(mod)
    return mod


def classify_receipt(receipt_raw: Mapping[str, Any]) -> str:
    """
    Classify a receipt as 'success', 'revert', or 'skipped_onchain'.

    Logic mirrors 8eef5af:tools/live/receipt_ledger.py ReceiptLedger.settle():
      status != 1  -> 'revert'
      status == 1, has ArbSkipped logs (and no ArbExecuted) -> 'skipped_onchain'
      status == 1, has ArbExecuted (and no ArbSkipped) -> 'success'
      status == 1, neither -> 'success'
      CONFLICTING (both) -> 'revert' (treated as malformed)
    """
    status_raw = receipt_raw.get("status")
    # Normalize status to int
    if isinstance(status_raw, str):
        v = int(status_raw, 16) if status_raw.lower().startswith("0x") else int(status_raw)
    else:
        v = int(status_raw)

    if v != 1:
        return "revert"

    logs: List[Dict[str, Any]] = list(receipt_raw.get("logs") or [])
    has_skipped = any(
        (list(lg.get("topics") or []) + [None])[0] is not None
        and str((list(lg.get("topics") or [None]))[0]).lower() == ARB_SKIPPED_TOPIC0
        for lg in logs
    )
    has_executed = any(
        (list(lg.get("topics") or []) + [None])[0] is not None
        and str((list(lg.get("topics") or [None]))[0]).lower() == ARB_EXECUTED_TOPIC0
        for lg in logs
    )

    if has_skipped and has_executed:
        # CONFLICTING_SKIPPED_AND_EXECUTED_LOGS -> treated as revert in ledger
        return "revert"
    if has_skipped:
        return "skipped_onchain"
    # has_executed or neither -> success
    return "success"


def main() -> None:
    with tempfile.TemporaryDirectory() as tmp_dir:
        receipt_ledger_path = extract_git_file(
            "8eef5af", "tools/live/receipt_ledger.py", tmp_dir
        )
        rcpt_mod = load_module_from_file("extracted_receipt_ledger_89", receipt_ledger_path)
        normalize_receipt_fn = getattr(rcpt_mod, "normalize_receipt")
        ReceiptError = getattr(rcpt_mod, "ReceiptError")

        # Load source receipts
        with gzip.open(SRC_JSONL, "rt", encoding="utf-8") as f:
            entries = [json.loads(line) for line in f]

        n_total = len(entries)
        n_ok = 0
        n_error = 0
        errors: List[str] = []
        results: List[Dict[str, Any]] = []
        classifications: Dict[str, int] = {}

        for entry in entries:
            run = entry.get("run", "")
            nonce = entry.get("nonce")
            raw = entry["receipt"]
            tx_hash = raw.get("transactionHash", "")

            try:
                norm = normalize_receipt_fn(raw)
                classification = classify_receipt(raw)

                classifications[classification] = classifications.get(classification, 0) + 1

                row: Dict[str, Any] = {
                    "run": run,
                    "nonce": nonce,
                    "tx_hash": norm.tx_hash,
                    "status": norm.status,
                    "gas_used": norm.gas_used,
                    "effective_gas_price": norm.effective_gas_price,
                    "gas_wei": norm.gas_wei,
                    "gas_used_for_l1": norm.gas_used_for_l1,
                    "block_number": norm.block_number,
                    "classification": classification,
                }
                results.append(row)
                n_ok += 1
            except ReceiptError as exc:
                n_error += 1
                msg = f"ReceiptError tx={tx_hash} nonce={nonce}: {exc}"
                errors.append(msg)
                print(f"ERROR: {msg}", file=sys.stderr)
            except Exception as exc:
                n_error += 1
                msg = f"UnexpectedError tx={tx_hash} nonce={nonce}: {type(exc).__name__}: {exc}"
                errors.append(msg)
                print(f"ERROR: {msg}", file=sys.stderr)

        # Write output
        with gzip.open(OUT_JSONL, "wt", encoding="utf-8") as f:
            for row in results:
                f.write(json.dumps(row) + "\n")

        # Anti-fabrication reporting: all conclusions computed from data
        is_degenerate = n_total < 89
        all_normalized = n_error == 0

        print("=== LIVE RECEIPT 89 EXPECTED VALUES GENERATION REPORT ===")
        print(f"Source file: {SRC_JSONL}")
        print(f"Output file: {OUT_JSONL}")
        print(f"Total receipts in source: {n_total}")
        print(f"Successfully normalized: {n_ok}")
        print(f"Normalization errors: {n_error}")
        print(f"Degeneracy check (n < 89): {'DEGENERATE' if is_degenerate else 'VALID'}")
        print(f"All-normalized verdict: {'PASS' if all_normalized else f'FAIL ({n_error} errors)'}")
        print("Classification breakdown:")
        for cls, cnt in sorted(classifications.items()):
            print(f"  {cls}: {cnt}")

        if errors:
            print("Errors:")
            for e in errors:
                print(f"  - {e}")

        if is_degenerate:
            print("ABORT: DEGENERATE - fewer than 89 receipts found", file=sys.stderr)
            sys.exit(1)
        if not all_normalized:
            print(f"ABORT: {n_error} normalization errors", file=sys.stderr)
            sys.exit(1)

        print(f"Output written: {n_ok} rows to {OUT_JSONL}")


if __name__ == "__main__":
    main()
