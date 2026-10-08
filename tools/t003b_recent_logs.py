#!/usr/bin/env python3
"""Bounded, resumable Base Swap-log windows for the T-003b current-pair set.

All JSON-RPC calls go through the shared T-005 RpcPool and its unified ledger.
The default endpoint is one measured public provider; this runner never uses
Alchemy for historical log pages.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import time
from pathlib import Path
import sys
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from research.base.rpc_pool import RpcCallError, RpcPool

DEFAULT_DATA = Path("/Volumes/My Passport/Local-Migrations/base-research-data")
SWAP_TOPIC0 = "0x6abc2d6699315cdd965afdaa01e9bfd32b512397f6ed431a17b64af87b2c3555"
WINDOW_SPAN = 1_000
FREEZE_CUTOFF = 52_344_937
FREEZE_HASH = "0xc8bc5220ca9fa49be2e367dbdee3cb621aefe9d8e631873bb4da53c5ee2d91aa"


def load_pairs(path: Path) -> list[str]:
    pairs = [json.loads(line)["pair"] for line in path.read_text().splitlines() if line.strip()]
    lowered = [x.lower() for x in pairs]
    if len(pairs) != 91 or len(set(lowered)) != 91:
        raise ValueError("expected exactly 91 unique current-factory pair addresses")
    return pairs


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-root", type=Path, default=DEFAULT_DATA)
    parser.add_argument("--state-dir", type=Path, default=DEFAULT_DATA / "T-003b/recent30d-progress")
    parser.add_argument("--start-upper", type=int, help="inclusive upper block for a new scan")
    parser.add_argument("--stop-at", type=int, default=51_048_938, help="inclusive lower block boundary")
    parser.add_argument("--limit-windows", type=int, default=100)
    parser.add_argument("--rpc-retries", type=int, default=0,
                        help="pool retries per window; keep zero for bounded recovery probes")
    parser.add_argument("--resume", action="store_true", help="resume exact next window from state.json")
    args = parser.parse_args()
    if args.limit_windows <= 0:
        parser.error("--limit-windows must be positive")

    pairs_path = args.data_root / "T-003/base_current_factory_pairs.jsonl"
    pairs = load_pairs(pairs_path)
    state_path = args.state_dir / "state.json"
    args.state_dir.mkdir(parents=True, exist_ok=True)
    if args.resume:
        state = json.loads(state_path.read_text())
        if state.get("cutoff_block") != FREEZE_CUTOFF or state.get("cutoff_hash") != FREEZE_HASH:
            raise ValueError("resume state does not match the frozen cutoff")
        if state.get("address_count") != 91 or state.get("topic0") != SWAP_TOPIC0:
            raise ValueError("resume state query fingerprint mismatch")
    else:
        if args.start_upper is None:
            parser.error("new scans require --start-upper; use --resume for a saved checkpoint")
        state = {
            "chain": "base", "cutoff_block": FREEZE_CUTOFF, "cutoff_hash": FREEZE_HASH,
            "address_count": len(pairs), "topic0": SWAP_TOPIC0,
            "window_span": WINDOW_SPAN, "stop_at_inclusive": args.stop_at,
            "next_upper_inclusive": args.start_upper, "windows": [],
        }

    pool = RpcPool.from_env(
        ledger_path=args.data_root / "shared/base_rpc_requests.json",
        start_rps=0.5,
    )
    batch_start = time.monotonic()
    batch_rows: list[dict[str, Any]] = []
    for _ in range(args.limit_windows):
        hi = int(state["next_upper_inclusive"])
        if hi < args.stop_at:
            break
        lo = max(args.stop_at, hi - WINDOW_SPAN + 1)
        if hi > FREEZE_CUTOFF:
            raise ValueError("window exceeds frozen cutoff")
        params = [{
            "fromBlock": hex(lo), "toBlock": hex(hi), "address": pairs,
            "topics": [SWAP_TOPIC0],
        }]
        try:
            response = pool.call_with_meta(
                "base", "eth_getLogs", params, endpoint_alias="base_tenderly",
                retries=args.rpc_retries, timeout=60,
            )
        except RpcCallError as exc:
            state["last_error"] = {
                "from_block": lo, "to_block": hi,
                "error_type": type(exc).__name__, "error_code": getattr(exc, "code", None),
                "message": str(exc)[:180],
            }
            state_path.write_text(json.dumps(state, indent=2) + "\n")
            print(json.dumps({"status": "stopped_on_error", **state["last_error"]}, sort_keys=True), flush=True)
            return 2

        logs = response.get("result") or []
        page = {
            "query": {
                "chain": "base", "provider_alias": response.get("provider"),
                "address_count": len(pairs), "topic0": SWAP_TOPIC0,
                "from_block": lo, "to_block": hi, "span": hi - lo + 1,
            },
            "request_id": response.get("request_id"),
            "attempt_id": response.get("attempt_id"),
            "logs": logs,
        }
        canonical = json.dumps(page, sort_keys=True, separators=(",", ":")).encode()
        window_row = {
            "from_block": lo, "to_block": hi, "count": len(logs),
            "distinct_txs": len({x.get("transactionHash") for x in logs}),
            "distinct_pairs": len({str(x.get("address", "")).lower() for x in logs}),
            "request_id": response.get("request_id"), "attempt_id": response.get("attempt_id"),
            "sha256": hashlib.sha256(canonical).hexdigest(),
            "raw_path": str(args.state_dir / f"page-{lo}-{hi}.json"),
        }
        Path(window_row["raw_path"]).write_text(json.dumps(page, indent=2) + "\n")
        state["windows"].append(window_row)
        state["next_upper_inclusive"] = lo - 1
        state.pop("last_error", None)
        state_path.write_text(json.dumps(state, indent=2) + "\n")
        batch_rows.append(window_row)
        print(json.dumps({"status": "page_complete", **window_row}, sort_keys=True), flush=True)

    batch_logs = sum(x["count"] for x in batch_rows)
    print(json.dumps({
        "status": "batch_checkpoint",
        "completed_in_batch": len(batch_rows),
        "completed_total": len(state["windows"]),
        "logs_in_batch": batch_logs,
        "logs_total": sum(x["count"] for x in state["windows"]),
        "next_upper_inclusive": state["next_upper_inclusive"],
        "state_path": str(state_path),
        "elapsed_seconds": round(time.monotonic() - batch_start, 1),
    }, sort_keys=True), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
