#!/usr/bin/env python3
"""Make every journal request digest visible in the response map, including unknown links."""
import json
from pathlib import Path

DATA = Path("/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g022")
JOURNAL = DATA / "cu_journal.jsonl"
MAPPING = DATA / "rpc_request_response_map.jsonl"
LEGACY_JOURNAL_ROWS = 4852


def main() -> None:
    journal = [json.loads(line) for line in JOURNAL.read_text(encoding="utf-8").splitlines() if line.strip()]
    existing = [json.loads(line) for line in MAPPING.read_text(encoding="utf-8").splitlines() if line.strip()]
    mapped = {row.get("request_sha256") for row in existing if row.get("request_sha256")}
    first_seen = {}
    method_by_digest = {}
    for index, row in enumerate(journal):
        digest = row.get("req_digest")
        if digest:
            first_seen.setdefault(digest, index)
            method_by_digest.setdefault(digest, row.get("method", "unknown"))

    added = 0
    with MAPPING.open("a", encoding="utf-8") as out:
        for digest, index in first_seen.items():
            if digest in mapped:
                continue
            legacy = index < LEGACY_JOURNAL_ROWS
            row = {
                "method": method_by_digest[digest],
                "request_sha256": digest,
                "response_sha256": None,
                "outcome": "UNMAPPED_LEGACY_REQUEST" if legacy else "UNMAPPED_CURRENT_REQUEST",
            }
            out.write(json.dumps(row, separators=(",", ":")) + "\n")
            out.flush()
            added += 1
    print(f"journal_unique_requests={len(first_seen)} previously_mapped={len(mapped)} explicitly_unmapped={added}")
    print(f"mapping={MAPPING}")


if __name__ == "__main__":
    main()
