#!/usr/bin/env python3
"""Backfill only checkpoint-linked primary state responses from earlier runs."""
import hashlib
import json
from pathlib import Path

DATA = Path("/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g022")
JOURNAL = DATA / "cu_journal.jsonl"
CHECKPOINT = DATA / "replay_checkpoint.jsonl"
RAW = DATA / "raw_rpc"
MAPPING = DATA / "rpc_request_response_map.jsonl"


def request_digest(method: str, params: list) -> str:
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode("utf-8")
    return hashlib.sha256(body).hexdigest()


def main() -> None:
    journal_hashes = {
        row.get("req_digest")
        for row in (json.loads(line) for line in JOURNAL.read_text(encoding="utf-8").splitlines() if line.strip())
        if row.get("req_digest")
    }
    mapped = {
        row.get("request_sha256")
        for row in (json.loads(line) for line in MAPPING.read_text(encoding="utf-8").splitlines() if line.strip())
        if row.get("request_sha256")
    } if MAPPING.exists() else set()

    added = 0
    checked = 0
    with MAPPING.open("a", encoding="utf-8") as out:
        for line in CHECKPOINT.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            record = json.loads(line)
            qb = int(record["qb"])
            for state in record.get("pool_states", []):
                response_sha = state.get("resp_sha256")
                pool = state.get("pool_id")
                if not response_sha or not pool:
                    continue
                raw_path = RAW / f"{response_sha}.json"
                if not raw_path.exists() or hashlib.sha256(raw_path.read_bytes()).hexdigest() != response_sha:
                    continue
                response = json.loads(raw_path.read_text(encoding="utf-8"))
                result = response.get("result", "")
                if state.get("is_v3"):
                    if isinstance(result, str) and len(result) >= 2 + 224 * 2:
                        method, params = "eth_call", [{"to": pool, "data": "0x3850c7bd"}, hex(qb)]
                    elif isinstance(result, str) and result.startswith("0x"):
                        method, params = "eth_getStorageAt", [pool, "0x0", hex(qb)]
                    else:
                        continue
                else:
                    method, params = "eth_call", [{"to": pool, "data": "0x0902f1ac"}, hex(qb)]
                digest = request_digest(method, params)
                checked += 1
                if digest not in journal_hashes or digest in mapped:
                    continue
                row = {
                    "method": method,
                    "params": params,
                    "request_sha256": digest,
                    "response_sha256": response_sha,
                    "outcome": "LEGACY_CHECKPOINT_PRIMARY_RESPONSE",
                }
                out.write(json.dumps(row, separators=(",", ":")) + "\n")
                out.flush()
                mapped.add(digest)
                added += 1
    print(f"primary_links_checked={checked} backfilled={added} mapped_request_hashes={len(mapped)}")
    print(f"mapping={MAPPING}")


if __name__ == "__main__":
    main()
