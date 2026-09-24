#!/usr/bin/env python3
"""
tools/incumbent_fetch_receipts.py

R14-INCMKT Round 3: Offline/Audit-compliant Receipt Fetcher.
Dispatches eth_getTransactionReceipt calls via AlchemyAuditClient for transactions
marked RECEIPT_MISSING, caching raw JSON-RPC responses in data/rpc_raw/ with SHA-256
response hashes conforming strictly to repo standards.

Cache Naming & Retrieval Rules:
1. Naming: tools/alchemy_audit_client.py:177-181
   Cached responses are saved as data/rpc_raw/{resp_sha256}.json, where resp_sha256
   is the hex-encoded SHA-256 digest of the raw JSON-RPC response bytes.
2. Retrieval: tools/incumbent_reaccount.py:64-85
   build_receipt_cache() indexes all *.json files in data/rpc_raw/, parsing
   data.get("result") and keying by lowercase result["transactionHash"].
3. Realized Engine Invocation: tools/incumbent_realized.py:142
   Receipts are retrieved via client.get_transaction_receipt(tx_h).
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import sys
from typing import Any, Dict, List, Optional, Sequence, Tuple

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.alchemy_audit_client import AlchemyAuditClient
from tools.incumbent_reaccount import build_receipt_cache, RPC_RAW_DIR

DEFAULT_CANDIDATES_FILE = ROOT / "data" / "observation" / "cached_analyzed_1500.json"


def load_candidate_hashes(candidates_path: Path) -> List[str]:
    """Loads candidate transaction hashes from cached analyzed file or multi-swap list."""
    with open(candidates_path, "r", encoding="utf-8") as f:
        data = json.load(f)

    tx_hashes: List[str] = []
    if isinstance(data, dict):
        if "analyzed_txs" in data:
            tx_hashes = [t["tx_hash"] for t in data["analyzed_txs"] if "tx_hash" in t]
        elif "candidates" in data:
            tx_hashes = [t["tx_hash"] for t in data["candidates"] if "tx_hash" in t]
    elif isinstance(data, list):
        tx_hashes = [t["tx_hash"] if isinstance(t, dict) and "tx_hash" in t else str(t) for t in data]

    return [h.lower() for h in tx_hashes]


def identify_missing_receipts(candidate_hashes: Sequence[str], rpc_dir: Optional[Path] = None) -> List[str]:
    """
    Identifies which candidate transaction hashes are missing from data/rpc_raw.
    Returns: list of lowercase transaction hashes missing cached receipts.
    """
    cache = build_receipt_cache(rpc_dir or RPC_RAW_DIR)
    missing = [th.lower() for th in candidate_hashes if th.lower() not in cache]
    return missing


def fetch_and_cache_receipt(
    client: AlchemyAuditClient,
    tx_hash: str,
    rpc_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """
    Fetches receipt via AlchemyAuditClient and writes to rpc_raw conforming to
    tools/alchemy_audit_client.py:177-181 and tools/incumbent_reaccount.py:64-85.
    """
    target_dir = rpc_dir or RPC_RAW_DIR
    target_dir.mkdir(parents=True, exist_ok=True)

    tx_h = tx_hash.lower()
    res = client.call_raw("eth_getTransactionReceipt", [tx_h])

    if not res.get("ok") or not res.get("result"):
        return {
            "tx_hash": tx_h,
            "status": "FAILED",
            "error": res.get("error"),
            "cached_file": None,
        }

    receipt = res["result"]
    resp_obj = {
        "jsonrpc": "2.0",
        "id": client.req_counter,
        "result": receipt,
    }
    raw_bytes = json.dumps(resp_obj, separators=(",", ":")).encode("utf-8")
    resp_sha256 = hashlib.sha256(raw_bytes).hexdigest()
    raw_file = target_dir / f"{resp_sha256}.json"

    if not raw_file.exists():
        with open(raw_file, "wb") as rf:
            rf.write(raw_bytes)

    return {
        "tx_hash": tx_h,
        "status": "CACHED",
        "sha256": resp_sha256,
        "cached_file": str(raw_file),
    }


def run_fetch_missing_receipts(
    candidates_path: Path = DEFAULT_CANDIDATES_FILE,
    rpc_dir: Path = RPC_RAW_DIR,
    max_calls: int = 500,
    dry_run: bool = False,
    client: Optional[AlchemyAuditClient] = None,
) -> Dict[str, Any]:
    """
    Main orchestration routine.
    Identifies RECEIPT_MISSING hashes and fetches up to max_calls receipts.
    Skips already cached receipts.
    """
    candidate_hashes = load_candidate_hashes(candidates_path)
    missing_hashes = identify_missing_receipts(candidate_hashes, rpc_dir)

    total_candidates = len(candidate_hashes)
    already_cached = total_candidates - len(missing_hashes)
    to_fetch = missing_hashes[:max_calls]
    remaining_skipped = len(missing_hashes) - len(to_fetch)

    summary: Dict[str, Any] = {
        "candidates_path": str(candidates_path),
        "rpc_dir": str(rpc_dir),
        "total_candidates": total_candidates,
        "already_cached_count": already_cached,
        "missing_receipt_count": len(missing_hashes),
        "max_calls_limit": max_calls,
        "planned_calls_count": len(to_fetch),
        "skipped_beyond_limit_count": remaining_skipped,
        "dry_run": dry_run,
        "fetched_success_count": 0,
        "fetched_failed_count": 0,
        "results": [],
    }

    if dry_run:
        print(f"[!] DRY-RUN MODE: {len(to_fetch)} missing receipts planned for fetch (limit: {max_calls}). Zero RPC dispatched.")
        return summary

    if not to_fetch:
        print("[+] All candidates have cached receipts in data/rpc_raw. Nothing to fetch.")
        return summary

    rpc_client = client or AlchemyAuditClient()
    for idx, tx_h in enumerate(to_fetch):
        print(f"[{idx+1}/{len(to_fetch)}] Fetching receipt for {tx_h}...")
        res = fetch_and_cache_receipt(rpc_client, tx_h, rpc_dir)
        summary["results"].append(res)
        if res["status"] == "CACHED":
            summary["fetched_success_count"] += 1
        else:
            summary["fetched_failed_count"] += 1

    return summary


def main():
    parser = argparse.ArgumentParser(description="Fetch missing transaction receipts for incumbent market size analysis.")
    parser.add_argument("--candidates", default=str(DEFAULT_CANDIDATES_FILE), help="Path to candidates JSON file")
    parser.add_argument("--rpc-dir", default=str(RPC_RAW_DIR), help="Path to data/rpc_raw cache directory")
    parser.add_argument("--max-calls", type=int, default=500, help="Maximum number of receipts to fetch (default: 500)")
    parser.add_argument("--dry-run", action="store_true", help="Inspect missing receipts without dispatching network calls")

    args = parser.parse_args()

    summary = run_fetch_missing_receipts(
        candidates_path=Path(args.candidates),
        rpc_dir=Path(args.rpc_dir),
        max_calls=args.max_calls,
        dry_run=args.dry_run,
    )

    print("\nReceipt Fetch Summary:")
    print(f"  Total Candidates:       {summary['total_candidates']}")
    print(f"  Already Cached:         {summary['already_cached_count']}")
    print(f"  Missing Receipts:       {summary['missing_receipt_count']}")
    print(f"  Max Calls Limit:        {summary['max_calls_limit']}")
    print(f"  Fetched Success:        {summary['fetched_success_count']}")
    print(f"  Fetched Failed:         {summary['fetched_failed_count']}")
    print(f"  Skipped Beyond Limit:   {summary['skipped_beyond_limit_count']}")


if __name__ == "__main__":
    main()
