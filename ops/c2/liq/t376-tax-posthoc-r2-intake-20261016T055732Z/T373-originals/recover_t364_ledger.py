#!/usr/bin/env python3
"""
Recover old 42-ledger records from T364 requests.jsonl.
Restores raw response bytes from resp_b64, checks SHA256 and JSON-RPC id,
and documents the overwrite incident.
"""
import os
import sys
import json
import base64
import hashlib
from pathlib import Path

OLD_REQS_FILE = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t364-20261016T051623Z/evidence-20261016T051623Z/requests.jsonl")
OLD_RPC_RAW_DIR = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t364-20261016T051623Z/evidence-20261016T051623Z/rpc_raw")
TARGET_ROOT = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t373-20261016T054054Z/evidence-20261016T054054Z")
OUTPUT_DIR = TARGET_ROOT / "t364_recovered_raw"
OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

def recover():
    records = []
    with open(OLD_REQS_FILE, "r", encoding="utf-8") as f:
        for line_no, line in enumerate(f, 1):
            if not line.strip():
                continue
            records.append((line_no, json.loads(line)))

    print(f"Total lines read from T364 requests.jsonl: {len(records)}")

    pids = sorted(list(set(r[1]["pid"] for r in records)))
    print(f"Distinct PIDs found in ledger: {pids}")

    recovered_manifest = []
    sha_mismatches = 0
    id_mismatches = 0

    # Map to track file collisions in original rpc_raw
    seq_pid_map = {}

    for line_no, entry in records:
        pid = entry["pid"]
        seq = entry["seq"]
        claimed_sha = entry["resp_sha256"]
        claimed_bytes_len = entry["resp_bytes"]
        method = entry["method"]
        resp_b64 = entry.get("resp_b64", "")
        
        raw_bytes = base64.b64decode(resp_b64)
        calc_sha = hashlib.sha256(raw_bytes).hexdigest()
        calc_len = len(raw_bytes)

        if calc_sha != claimed_sha or calc_len != claimed_bytes_len:
            sha_mismatches += 1
            print(f"ERROR: SHA/length mismatch at line {line_no}: pid={pid}, seq={seq}")

        # Check JSON-RPC id
        rpc_id = None
        try:
            parsed = json.loads(raw_bytes.decode("utf-8"))
            rpc_id = parsed.get("id")
        except Exception as e:
            rpc_id = f"PARSE_ERR_{e}"

        if rpc_id != seq:
            id_mismatches += 1

        # Write immutable recovered file
        rec_filename = f"resp_line{line_no:02d}_pid{pid}_seq{seq:05d}_{calc_sha[:10]}.json"
        rec_filepath = OUTPUT_DIR / rec_filename
        with open(rec_filepath, "wb") as rf:
            rf.write(raw_bytes)

        if seq not in seq_pid_map:
            seq_pid_map[seq] = []
        seq_pid_map[seq].append((pid, line_no, calc_sha))

        recovered_manifest.append({
            "line_no": line_no,
            "pid": pid,
            "seq": seq,
            "method": method,
            "params_summary": entry.get("params_summary", ""),
            "duration_sec": entry.get("duration_sec"),
            "bytes_len": calc_len,
            "sha256": calc_sha,
            "sha_verified": (calc_sha == claimed_sha),
            "rpc_id": rpc_id,
            "rpc_id_matched": (rpc_id == seq),
            "recovered_file": str(rec_filepath),
            "original_resp_file": entry.get("resp_file"),
            "status": "unbound-partial"  # marked unbound-partial due to missing full original request body
        })

    # Analyze original disk overwrite
    overwritten_seqs = {seq: entries for seq, entries in seq_pid_map.items() if len(entries) > 1}
    print(f"Sequences duplicated across PIDs: {len(overwritten_seqs)}")
    
    # Check original rpc_raw files on disk
    old_disk_files = list(OLD_RPC_RAW_DIR.glob("*.json"))
    print(f"Files surviving in original rpc_raw dir: {len(old_disk_files)}: {[f.name for f in old_disk_files]}")

    audit_summary = {
        "source_ledger": str(OLD_REQS_FILE),
        "total_records_processed": len(records),
        "distinct_pids": pids,
        "sha_mismatches": sha_mismatches,
        "id_mismatches": id_mismatches,
        "duplicated_sequences_count": len(overwritten_seqs),
        "duplicated_sequences_detail": {
            str(k): [{"pid": p, "line_no": l, "sha": s} for p, l, s in v]
            for k, v in overwritten_seqs.items()
        },
        "original_disk_surviving_files": [f.name for f in old_disk_files],
        "verdict": "OLD_42_LEDGER_RESTORED_WITH_EXPLICIT_OVERWRITE_FACTS",
        "data_scope_classification": "unbound-partial (original request bytes truncated in summary, unbindable calldata/override)"
    }

    audit_file = TARGET_ROOT / "t364_recovered_audit.json"
    with open(audit_file, "w", encoding="utf-8") as af:
        json.dump(audit_summary, af, indent=2)

    manifest_file = TARGET_ROOT / "t364_recovered_manifest.json"
    with open(manifest_file, "w", encoding="utf-8") as mf:
        json.dump(recovered_manifest, mf, indent=2)

    print(f"Recovery complete. Summary saved to {audit_file}.")
    print(f"Manifest saved to {manifest_file}.")

if __name__ == "__main__":
    recover()
