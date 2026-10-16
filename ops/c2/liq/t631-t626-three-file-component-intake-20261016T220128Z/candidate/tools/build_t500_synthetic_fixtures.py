from __future__ import annotations
import copy
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
FIX = ROOT / "fixtures" / "synthetic"
sys.path.insert(0, str(SRC / "base"))
import native_wei as nw


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode()


def sha(data):
    return hashlib.sha256(data).hexdigest()


def write_new(path: Path, data: bytes):
    path.parent.mkdir(mode=0o750, parents=True, exist_ok=True)
    with path.open("xb") as stream:
        stream.write(data)


def write_json(path: Path, value):
    write_new(path, (json.dumps(value, sort_keys=True, indent=2) + "\n").encode())


def make_native_ledger(include_stale_current_day_proof: bool) -> bytes:
    events = []
    def add(body):
        row = {"schema": nw.LEDGER_SCHEMA, "seq": len(events), **body,
               "previous_event_sha256": events[-1]["event_sha256"] if events else None}
        row["event_sha256"] = sha(canonical(row))
        events.append(row)
    prior_proof = "0" * 64
    add({"event": "bootstrap", "created_utc": "2026-10-15T00:00:00Z",
         "deployer": nw.EOA, "chain_id": nw.CHAIN_ID, "sender_sha256": nw.SENDER_SHA,
         "source_sha256": nw.SOURCE_SHA, "runtime_sha256": nw.RUNTIME_SHA,
         "initcode_sha256": nw.INITCODE_SHA, "rebuild_program_sha256": nw.REBUILD_PROGRAM_SHA,
         "window_start_utc": nw.WINDOW_START, "window_end_utc": nw.WINDOW_END,
         "baseline_nonce": 315, "snapshot_day_spent_wei": 0,
         "snapshot_envelope_spent_wei": 0, "utc_day": "2026-10-15",
         "covered_through_nonce": 315, "proof_sha256": prior_proof,
         "daily_proof_sha256": prior_proof})
    prior_fee = 17_536_275_412_500
    for offset in range(4):
        nonce = 315 + offset
        rid = f"SYNTHETIC-T500-PRIOR-{offset+1}"
        reserve = prior_fee + 1_000
        add({"event": "reserve", "created_utc": "2026-10-15T01:00:00Z",
             "reservation_id": rid, "nonce": nonce, "stage": "smoke",
             "max_cost_wei": reserve, "utc_day": "2026-10-15",
             "window_start_utc": nw.WINDOW_START})
        add({"event": "settle", "settled_utc": "2026-10-15T01:01:00Z",
             "reservation_id": rid, "actual_fee_wei": prior_fee,
             "nonce_after": nonce+1, "reverted": False, "net_loss": False})
    if include_stale_current_day_proof:
        day_proof = sha(b"SYNTHETIC-ONLY daily proof covering nonce 319 before nonce 319 settle")
        add({"event": "daily_proof", "daily_proof_sha256": day_proof,
             "previous_proof_sha256": prior_proof,
             "rebuild_program_sha256": nw.REBUILD_PROGRAM_SHA,
             "utc_day": "2026-10-16", "daily_gas_spent_wei": 0,
             "envelope_spent_through_day_wei": 4 * prior_fee,
             "covered_through_nonce": 319})
        prior_proof = day_proof
    nonce = 319
    final_fee = 665_544_816_000
    rid = "SYNTHETIC-T500-TERMINAL-319"
    reserve = final_fee + 1_000_000
    add({"event": "reserve", "created_utc": "2026-10-16T01:00:00Z",
         "reservation_id": rid, "nonce": nonce, "stage": "smoke",
         "max_cost_wei": reserve, "utc_day": "2026-10-16",
         "window_start_utc": nw.WINDOW_START})
    add({"event": "settle", "settled_utc": "2026-10-16T01:01:00Z",
         "reservation_id": rid, "actual_fee_wei": final_fee,
         "nonce_after": 320, "reverted": False, "net_loss": False})
    return b"".join(canonical(row) + b"\n" for row in events)


write_json(FIX / "SYNTHETIC-ONLY.json", {
    "classification": "synthetic test fixture; not a production ledger or proof",
    "schema": nw.LEDGER_SCHEMA,
    "no_production_sha_claimed": True,
    "scenario": {"legacy_rows_before_terminal_pair": 9, "rows_after_terminal_pair": 11,
                 "nonce_after": 320, "cumulative_spent_wei": 70810646466000,
                 "new_terminal_fee_wei": 665544816000},
})
write_new(FIX / "legacy-ledger-11-no-current-proof.jsonl", make_native_ledger(False))
write_new(FIX / "legacy-ledger-12-stale-proof-319.jsonl", make_native_ledger(True))
write_json(FIX / "attempt-history-empty.json", {
    "schema": "t434-arb-attempt-history/v1", "history_complete": True, "events": []})

cross = FIX / "cross-sender"
cross.mkdir(mode=0o750, parents=True, exist_ok=True)
archive = {"provenance_class": "family_archive", "archive_id": "SYNTHETIC-T500-ARCHIVE",
           "sender_budget_count": 0}
fresh = {"provenance_class": "sender_fresh_rpc", "logical_rpc_count": 0}
write_json(cross / "source-family-archive.json", archive)
write_json(cross / "source-sender-fresh-rpc.json", fresh)
archive_sha = sha((cross / "source-family-archive.json").read_bytes())
fresh_sha = sha((cross / "source-sender-fresh-rpc.json").read_bytes())
base = {"schema": "rh-cross-sender-ledger-reconcile/v1", "chain_id": nw.CHAIN_ID,
        "deployer": nw.EOA, "open_intents": 0, "unknown_unresolved": 0,
        "uncovered_nonces": 0, "verdict": "RECONCILED"}
valid = copy.deepcopy(base)
valid["source_files"] = [
    {"path": "source-family-archive.json", "sha256": archive_sha,
     "source_class": "family_archive", "sender_budget_count": 0,
     "archive_id": archive["archive_id"]},
    {"path": "source-sender-fresh-rpc.json", "sha256": fresh_sha,
     "source_class": "sender_fresh_rpc", "logical_rpc_count": 0},
]
write_json(cross / "ledger-valid.json", valid)
missing = copy.deepcopy(valid)
missing["source_files"][0]["path"] = "missing-family-archive.json"
write_json(cross / "ledger-missing-archive.json", missing)
wrong = copy.deepcopy(valid)
wrong["source_files"][0]["sha256"] = "0" * 64
write_json(cross / "ledger-wrong-archive-sha.json", wrong)
unmodeled = copy.deepcopy(base)
unmodeled["source_files"] = [{"path": "unmodeled-hook.json", "sha256": "0" * 64,
                               "source_class": "unmodeled_hook"}]
write_json(cross / "ledger-unmodeled-hook.json", unmodeled)
