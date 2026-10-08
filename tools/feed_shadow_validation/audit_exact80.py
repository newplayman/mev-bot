#!/usr/bin/env python3
"""Audit T-005 exact80 source completeness; this is not a prediction score."""
from __future__ import annotations
import argparse, hashlib, json
from collections import Counter
from pathlib import Path
import sys

TOOL_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(TOOL_ROOT))
from feed_stage0_decoder import FeedStage0Decoder


def audit(path: Path) -> dict:
    max_bytes = 256 * 1024 * 1024
    if path.stat().st_size > max_bytes:
        raise ValueError(f"input size {path.stat().st_size} exceeds bounded audit cap {max_bytes}")
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    with path.open("r", encoding="utf-8") as f:
        rows = json.load(f)
    count = Counter()
    samples = []
    decoded_chain_ids = Counter()
    actual_states = Counter()
    entry_fields = Counter()
    sender_fields = Counter()
    for row in rows:
        count["rows"] += 1
        req = row.get("request") or {}
        params = req.get("params") or []
        call = params[0] if params and isinstance(params[0], dict) else {}
        sender = str(call.get("from", "")).lower()
        entry = str(call.get("to", "")).lower()
        prestate = row.get("prestate") or {}
        pre = {str(k).lower(): v for k, v in (prestate.get("pre") or {}).items()}
        sender_account = pre.get(sender)
        account = pre.get(entry)
        count["sender_missing"] += sender_account is None
        count["entry_missing"] += account is None
        count["entry_present"] += account is not None
        count["entry_storage_slots"] += len((account or {}).get("storage") or {})
        entry_fields.update((account or {}).keys())
        sender_fields.update((sender_account or {}).keys())
        count["prefix_complete_true"] += bool((row.get("expected") or {}).get("prefix_complete"))
        count["has_full_block_prefix"] += bool(row.get("full_block_prefix"))
        count["known_readset_provided"] += bool(row.get("known_readset"))
        count["has_raw_feed_message"] += bool(row.get("feed_message"))
        for state in (row.get("expected") or {}).get("actual_states", []):
            if state and len(state) >= 3:
                actual_states[str(state[0]).upper()] += 1
        frame = row.get("feed_message")
        decode_info = {"status": "missing", "signed_tx_count": None,
                       "target_signed_ordinal": None, "signed_prefix_hashes": None,
                       "decode_error": None}
        if isinstance(frame, dict):
            decoded = FeedStage0Decoder.decode_frame_line(json.dumps({"messages": [frame]}))
            decode_info["status"] = decoded.status
            if decoded.status == "OK":
                txs = decoded.transactions
                decode_info["signed_tx_count"] = len(txs)
                target_i = next((i for i, tx in enumerate(txs)
                                 if tx.tx_hash.lower() == str(row.get("hash", "")).lower()), None)
                decode_info["target_signed_ordinal"] = target_i
                decode_info["signed_prefix_hashes"] = [tx.tx_hash for tx in txs[:target_i]] if target_i is not None else None
                decoded_chain_ids.update(str(tx.chain_id) for tx in txs if tx.chain_id is not None)
            else:
                decode_info["decode_error"] = decoded.error_message
        samples.append({"hash": row.get("hash"), "seq": row.get("seq"),
                        "sender": sender or None,
                        "sender_account_present": sender_account is not None,
                        "sender_account_fields": sorted(sender_account) if sender_account else [],
                        "entry_address": entry or None,
                        "entry_account_present": account is not None,
                        "entry_account_fields": sorted(account) if account else [],
                        "entry_storage_slot_count": len((account or {}).get("storage") or {}),
                        "reported_prediction_prefix_complete": (row.get("expected") or {}).get("prefix_complete"),
                        "full_block_prefix_present": bool(row.get("full_block_prefix")),
                        "known_readset_present": bool(row.get("known_readset")),
                        "parent_hash": None,
                        "parent_state_source": "not_present_in_exact80_source",
                        "feed_recv_mono_ns": row.get("feed_recv_mono_ns"),
                        "feed_frame": frame,
                        "prestate_diff_diagnostic": prestate,
                        "historical_expected_diagnostic": row.get("expected"),
                        "historical_predicted_logs_diagnostic": row.get("predicted_logs"),
                        "decoded_feed_block": decode_info})
    denom = count["rows"]
    return {
        "schema": "feed-shadow-input-audit/v1",
        "source": str(path), "source_sha256": digest,
        "classification": "partial_diagnostic_only" if (count["entry_missing"] or
            count["known_readset_provided"] < denom or count["has_full_block_prefix"] < denom)
            else "candidate_for_further_validation",
        "exact_rows": denom, "idx0_rows": sum(r.get("tx_index") == 0 for r in rows),
        "sender_account_missing": count["sender_missing"],
        "sender_account_field_counts": dict(sender_fields),
        "entry_account_missing": count["entry_missing"],
        "entry_account_present": count["entry_present"],
        "entry_account_field_counts": dict(entry_fields),
        "entry_storage_slot_total": count["entry_storage_slots"],
        "reported_prediction_prefix_complete_rows": count["prefix_complete_true"],
        "full_block_prefix_rows": count["has_full_block_prefix"],
        "known_readset_rows": count["known_readset_provided"],
        "raw_feed_message_rows": count["has_raw_feed_message"],
        "observed_actual_state_events_by_pool_type": dict(actual_states),
        "signed_transaction_chain_id_counts": dict(decoded_chain_ids),
        "network_chain_context": "UNKNOWN; signed transaction chain_id is reported separately and is not used as network identity",
        "arbos_0x6a_pool_effect": "UNKNOWN",
        "qualification_gaps": [
            "T-005 exact80 records are historical diagnostics, not a forward shadow prediction dataset.",
            "Missing called-entry account entries cannot be replaced with empty/default accounts.",
            "The prestateTracer diff is not a complete known-readset or full parent-state snapshot.",
            "T-004 predicted prefix completeness was not established for all rows; the full raw feed frame is retained per row and its signed transaction prefix is decoded where possible.",
            "No evidence in this source isolates the pool-state effect of ArbOS internal type 0x6a."
        ],
        "rows": samples,
    }


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--exact80", required=True, type=Path)
    p.add_argument("--output", required=True, type=Path)
    a = p.parse_args()
    result = audit(a.exact80)
    a.output.parent.mkdir(parents=True, exist_ok=True)
    a.output.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps({k: result[k] for k in ("source_sha256", "exact_rows", "idx0_rows",
          "sender_account_missing", "entry_account_missing", "entry_account_present", "reported_prediction_prefix_complete_rows",
          "full_block_prefix_rows", "known_readset_rows", "arbos_0x6a_pool_effect")}, sort_keys=True))
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
