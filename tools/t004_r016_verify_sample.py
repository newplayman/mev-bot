#!/usr/bin/env python3
"""Verify a deterministic R016 sample against Base receipts through RpcPool."""
from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "research" / "base"))
from rpc_pool import RpcCallError, RpcPool  # noqa: E402

BASE = Path("/Volumes/My Passport/Local-Migrations/base-research-data/T-004/R016")
PLAN = BASE / "analysis/meta/selected_10_manifest.json"
OUT_RAW = BASE / "chain_verify/raw"
OUT_META = BASE / "chain_verify/meta"
LEDGER = Path("/Volumes/My Passport/Local-Migrations/base-research-data/shared/base_rpc_requests_20261008T1820.jsonl")
SEED_TX = "0x214dee8ea2a7a8da16a8a3ad841f60619e1710a1c515fbbde2ad8d35baddccd1"
FORWARD_TX = "0xcc5953dfdd0ba1e8f6bfa7fa5fd62cce7ff5f8ac5fb8309ac3a6eba2046b9bbe"
OLD = {
    SEED_TX: Path("/Volumes/My Passport/Local-Migrations/base-research-data/T-004/raw/receipt_214dee8ea2a7a8da16a8a3ad841f60619e1710a1c515fbbde2ad8d35baddccd1.json"),
    FORWARD_TX: Path("/Volumes/My Passport/Local-Migrations/base-research-data/T-004/R015/new_liquidation/receipt.json"),
}


def ledger_length() -> int:
    try:
        return sum(1 for _ in LEDGER.open())
    except FileNotFoundError:
        return 0


def ledger_rows_after(count: int) -> list[dict]:
    try:
        with LEDGER.open() as stream:
            lines = stream.readlines()[count:]
        return [json.loads(line) for line in lines if line.strip()]
    except (FileNotFoundError, json.JSONDecodeError):
        return []


def write_json(path: Path, obj: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, indent=2, sort_keys=True))


def run() -> int:
    plan = json.loads(PLAN.read_text())
    hashes = [x.lower() for x in plan["tx_hashes"]]
    if len(hashes) != 10 or len(set(hashes)) != 10:
        raise SystemExit("sample plan must contain exactly 10 distinct tx")
    started = datetime.now(timezone.utc).isoformat()
    ledger_start = ledger_length()
    pool = RpcPool.from_env(start_rps=0.5)
    failures = 0
    metadata = []
    try:
        try:
            head = pool.call("base", "eth_blockNumber", [], return_meta=True, retries=2)
            metadata.append({"purpose": "real_head", "request_id": head["request_id"], "attempt_id": head["attempt_id"], "provider": head["provider"], "result": head["result"], "status": "success"})
        except Exception as exc:
            failures += 1
            metadata.append({"purpose": "real_head", "status": "error", "error_class": type(exc).__name__})
            print(json.dumps({"stop": "head_failed", "error_class": type(exc).__name__}))
            return 2

        queried = 0
        reused = 0
        for tx_hash in hashes:
            if tx_hash in OLD:
                p = OLD[tx_hash]
                receipt = json.loads(p.read_text())
                if "result" in receipt:
                    receipt = receipt["result"]
                reused += 1
                meta = {"txHash": tx_hash, "source": "reused_R015_receipt", "source_path": str(p), "status": "success"}
            else:
                try:
                    response = pool.call("base", "eth_getTransactionReceipt", [tx_hash], return_meta=True, retries=2)
                    receipt = response.get("result")
                    queried += 1
                    meta = {"txHash": tx_hash, "source": "RpcPool", "provider": response.get("provider"), "request_id": response.get("request_id"), "attempt_id": response.get("attempt_id"), "status": "success" if receipt else "not_found"}
                    if not receipt:
                        failures += 1
                except Exception as exc:
                    failures += 1
                    meta = {"txHash": tx_hash, "source": "RpcPool", "status": "error", "error_class": type(exc).__name__}
                    receipt = None
            if receipt:
                write_json(OUT_RAW / f"receipt_{tx_hash[2:]}.json", receipt)
            write_json(OUT_META / f"receipt_{tx_hash[2:]}.json", meta)
            metadata.append(meta)
            if failures >= 3:
                break
        ledger_end = ledger_length()
        new_rows = ledger_rows_after(ledger_start)
        new_begins = [row for row in new_rows if row.get("outcome") == "begin"]
        new_errors = [row for row in new_rows if row.get("outcome") == "error"]
        summary = {"started_utc": started, "finished_utc": datetime.now(timezone.utc).isoformat(),
                   "sample_distinct_tx": len(hashes), "receipt_rpc_successes": queried,
                   "reused_receipts": reused, "failures": failures,
                   "sample_terminal_failures": failures,
                   "shared_ledger_rows_delta": max(0, ledger_end - ledger_start),
                   "shared_ledger_unique_begin_count": len({row.get("request_id") for row in new_begins}),
                   "shared_ledger_error_count": len({row.get("request_id") for row in new_errors}),
                   "shared_ledger_errors": [{"provider": row.get("provider"), "method": row.get("method"), "request_id": row.get("request_id")} for row in new_errors],
                   "ledger_start_line_count": ledger_start, "ledger_end_line_count": ledger_end,
                   "actual_head": metadata[0], "records": metadata[1:], "alchemy_providers": sorted({m.get("provider") for m in metadata if str(m.get("provider", "")).startswith("alchemy_")})}
        write_json(OUT_META / "verification_run.json", summary)
        print(json.dumps({"sample_distinct_tx": len(hashes), "receipt_rpc_successes": queried, "reused_receipts": reused,
                          "sample_terminal_failures": failures, "shared_ledger_rows_delta": summary["shared_ledger_rows_delta"],
                          "shared_ledger_unique_begin_count": summary["shared_ledger_unique_begin_count"],
                          "shared_ledger_error_count": summary["shared_ledger_error_count"],
                          "head_provider": metadata[0].get("provider"), "alchemy_providers": summary["alchemy_providers"],
                          "run_meta": str(OUT_META / "verification_run.json")}, sort_keys=True))
        return 0 if failures < 3 else 3
    finally:
        pool.close()


if __name__ == "__main__":
    raise SystemExit(run())
