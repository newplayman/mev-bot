#!/usr/bin/env python3
"""Offline analysis anchored to the frozen G024AB RPC response bodies."""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
from collections import Counter
from pathlib import Path
from Crypto.Hash import keccak

V2 = "0x" + keccak.new(digest_bits=256, data=b"Swap(address,uint256,uint256,uint256,uint256,address)").hexdigest()
V3 = "0x" + keccak.new(digest_bits=256, data=b"Swap(address,address,int256,int256,uint160,uint128,int24)").hexdigest()
HEX = re.compile(r"^0x[0-9a-fA-F]*$")
ADDRESS = re.compile(r"^0x[0-9a-fA-F]{40}$")
WORD = re.compile(r"^0x[0-9a-fA-F]{64}$")


def sha(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def norm(value):
    return value.lower() if isinstance(value, str) else value


def hx(value):
    return int(value, 16) if isinstance(value, str) and HEX.fullmatch(value) else None


def read_json(path: Path):
    try:
        return json.loads(path.read_text())
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"missing or invalid evidence: {path}") from exc


def supported_swap(log):
    """Return the recognized family only for a complete standard Swap shape."""
    if not isinstance(log, dict):
        return None
    topics = log.get("topics")
    if not isinstance(topics, list) or not topics:
        return None
    topic = norm(topics[0])
    if topic not in (V2, V3):
        return None
    if (
        not ADDRESS.fullmatch(str(log.get("address", "")))
        or len(topics) != 3
        or not all(isinstance(item, str) and WORD.fullmatch(item) for item in topics)
        or not isinstance(log.get("data"), str)
        or not re.fullmatch(r"0x[0-9a-fA-F]{256}" if topic == V2 else r"0x[0-9a-fA-F]{320}", log["data"])
    ):
        return None
    required = ("transactionHash", "blockNumber", "logIndex")
    if not all(isinstance(log.get(key), str) and HEX.fullmatch(log[key]) for key in required):
        return None
    if len(log["transactionHash"]) != 66 or hx(log["blockNumber"]) is None or hx(log["logIndex"]) is None:
        return None
    return topic


def full_log_key(log):
    """Fields required for receipt↔getLogs equality, preserving all payload data."""
    return (
        norm(log["address"]),
        tuple(norm(item) for item in log["topics"]),
        norm(log["data"]),
        norm(log["transactionHash"]),
        norm(log["blockNumber"]),
        norm(log["logIndex"]),
    )


def build_result_index(source: Path, ledger, bodies):
    complete = {row["request_id"]: row for row in ledger if row.get("state") == "complete"}
    body_by_request = {}
    for body_path in bodies:
        body_by_request[read_json(body_path).get("id")] = body_path
    index = {"eth_getTransactionByHash": {}, "eth_getTransactionReceipt": {}}
    for request_id, row in complete.items():
        if row.get("method") not in index:
            continue
        body_path = body_by_request.get(request_id)
        if body_path is None:
            raise ValueError(f"missing original raw body for {request_id}; join UNKNOWN")
        result = read_json(body_path).get("result")
        if isinstance(result, dict):
            key_field = "hash" if row["method"] == "eth_getTransactionByHash" else "transactionHash"
            key = norm(result.get(key_field))
            if key:
                index[row["method"]].setdefault(key, []).append(result)
    return index


def analyze(source: Path, out: Path):
    manifest_path = source / "pulsechain/manifest.json"
    ledger_path = source / "ledger/pulsechain.jsonl"
    manifest = read_json(manifest_path)
    window = manifest.get("window") or {}
    try:
        ledger = [json.loads(line) for line in ledger_path.read_text().splitlines() if line.strip()]
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"missing or invalid ledger: {ledger_path}") from exc
    completes = {row["request_id"]: row for row in ledger if row.get("state") == "complete"}
    bodies = sorted((source / "pulsechain/raw").glob("*.body"))
    for row in completes.values():
        body_path = source / row["raw_path"]
        if not body_path.is_file():
            raise ValueError(f"missing original raw body for {row['request_id']}; evidence UNKNOWN")
        if sha(body_path) != row.get("raw_sha256"):
            raise ValueError(f"body SHA mismatch: {row['request_id']}")
    if len(bodies) != manifest.get("requests_this_run") or len(completes) != len(bodies):
        raise ValueError("raw/ledger/request count mismatch")

    result_index = build_result_index(source, ledger, bodies)
    tx_files = sorted((source / "pulsechain").glob("*.tx.json"))
    receipt_files = sorted((source / "pulsechain").glob("*.receipt.json"))
    expected_sample = (manifest.get("candidate_sample") or {}).get("selected")
    if len(tx_files) != expected_sample or len(receipt_files) != expected_sample:
        raise ValueError("sampled tx/receipt evidence missing; sample denominator UNKNOWN")
    tx_by_hash = {}
    for path in tx_files:
        tx = read_json(path)
        tx_hash = norm(tx.get("hash"))
        originals = result_index["eth_getTransactionByHash"].get(tx_hash, [])
        if not originals or any(original != tx for original in originals):
            raise ValueError(f"sample tx has no exact original RPC result join: {path.name}")
        if tx_hash in tx_by_hash:
            raise ValueError(f"duplicate sampled tx hash: {tx_hash}")
        tx_by_hash[tx_hash] = tx
    receipts_by_hash = {}
    for path in receipt_files:
        receipt = read_json(path)
        tx_hash = norm(receipt.get("transactionHash"))
        originals = result_index["eth_getTransactionReceipt"].get(tx_hash, [])
        if not originals or any(original != receipt for original in originals):
            raise ValueError(f"sample receipt has no exact original RPC result join: {path.name}")
        if tx_hash not in tx_by_hash or tx_hash in receipts_by_hash:
            raise ValueError(f"receipt without unique sampled tx join: {path.name}")
        receipts_by_hash[tx_hash] = receipt
    if set(tx_by_hash) != set(receipts_by_hash):
        raise ValueError("sample tx/receipt hash sets differ; join UNKNOWN")

    swap_rows, shape_rejected = [], 0
    seen_idx, seen_events = set(), set()
    duplicate_idx = duplicate_events = 0
    for body_path in bodies:
        payload = read_json(body_path)
        result = payload.get("result")
        if not isinstance(result, list):
            continue
        for log in result:
            topics = log.get("topics") if isinstance(log, dict) else None
            topic = norm(topics[0]) if isinstance(topics, list) and topics and isinstance(topics[0], str) else None
            if topic not in (V2, V3):
                continue
            family = supported_swap(log)
            if family is None:
                shape_rejected += 1
                continue
            tx_hash = norm(log["transactionHash"])
            li, block = hx(log["logIndex"]), hx(log["blockNumber"])
            if (block, li) in seen_idx:
                duplicate_idx += 1
            event = full_log_key(log)
            if event in seen_events:
                duplicate_events += 1
            seen_idx.add((block, li))
            seen_events.add(event)
            swap_rows.append({"tx_hash": tx_hash, "log_index": li, "block": block,
                              "emitter": norm(log["address"]), "topic": family})
    if len(swap_rows) != window.get("v2_v3_supported_logs"):
        raise ValueError(f"supported shape-valid log count mismatch {len(swap_rows)}")

    raw_sample = Counter(full_log_key(log) for body in bodies
                         for log in (read_json(body).get("result") or [])
                         if isinstance(log, dict) and supported_swap(log)
                         and norm(log["transactionHash"]) in tx_by_hash)
    receipt_sample = Counter(full_log_key(log) for receipt in receipts_by_hash.values()
                             for log in receipt.get("logs", []) if supported_swap(log))
    receipt_rows = sum(receipt_sample.values())
    matched = sum((raw_sample & receipt_sample).values())
    raw_sample_rows, receipt_unmatched = sum(raw_sample.values()), sum(receipt_sample.values()) - matched
    raw_unmatched = raw_sample_rows - matched
    join_status = "MATCH" if not receipt_unmatched and not raw_unmatched else "MISMATCH"

    tx_counts = Counter(row["tx_hash"] for row in swap_rows)
    candidates = {tx: count for tx, count in tx_counts.items() if count >= 2}
    candidate_total = len(candidates)
    if candidate_total != manifest.get("candidate_total"):
        raise ValueError(f"candidate denominator mismatch {candidate_total}")
    by_addr = Counter(row["emitter"] for row in swap_rows)
    sample_emitter = Counter(norm(log["address"]) for receipt in receipts_by_hash.values()
                             for log in receipt.get("logs", []) if supported_swap(log))
    per_tx = Counter(candidates.values())
    cand_blocks = Counter({block: len({row["tx_hash"] for row in swap_rows
                                      if row["block"] == block and row["tx_hash"] in candidates})
                           for block in {row["block"] for row in swap_rows if row["tx_hash"] in candidates}})
    timestamps = {}
    for body_path in bodies:
        result = read_json(body_path).get("result")
        if isinstance(result, dict) and result.get("number") and result.get("timestamp"):
            timestamps[hx(result["number"])] = hx(result["timestamp"])
    t0, t1 = window.get("from_timestamp"), window.get("to_timestamp")
    bins = [{"start_offset_s": i * 600, "end_offset_s": min((i + 1) * 600, 3590),
             "swap_logs": 0, "candidate_txs": 0} for i in range(6)]
    tx_bins = {}
    for row in swap_rows:
        timestamp = timestamps.get(row["block"])
        if timestamp is not None and t0 is not None and t0 <= timestamp <= t1:
            slot = min((timestamp - t0) // 600, 5)
            bins[slot]["swap_logs"] += 1
            tx_bins.setdefault(row["tx_hash"], slot)
    for tx, slot in tx_bins.items():
        if tx in candidates:
            bins[slot]["candidate_txs"] += 1
    known_candidate_times = len(tx_bins.keys() & candidates.keys())
    senders = Counter(norm(tx.get("from")) for tx in tx_by_hash.values() if tx.get("from"))
    sender_rows = sum(senders.values())
    hhi = sum((count / sender_rows) ** 2 for count in senders.values()) if sender_rows else None
    top1 = max(senders.values(), default=0) / sender_rows if sender_rows else None

    out.mkdir(parents=True, exist_ok=True)
    emitter_rows = [{"emitter_candidate": address, "swap_logs_all_175_getlogs_bodies": count,
                     "sample_receipt_swap_logs_50_tx": sample_emitter[address],
                     "source": "175 frozen getLogs bodies and RPC-result-joined 50 tx receipts",
                     "identity": "UNKNOWN; emitter only"} for address, count in by_addr.most_common()]
    with (out / "emitter_frequency.csv").open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(emitter_rows[0]))
        writer.writeheader(); writer.writerows(emitter_rows)
    (out / "same_block_candidates.csv").write_text(
        "block,candidate_tx_count\n" + "".join(f"{block},{count}\n" for block, count in
        sorted(cand_blocks.items(), key=lambda item: (item[0] is None, item[0] or 0))))
    result = {
        "scope": "PulseChain frozen G024AB only; no new window",
        "window_seconds": window.get("actual_seconds"), "requests_this_run": manifest.get("requests_this_run"),
        "requests_start_cumulative": manifest.get("requests_start_cumulative"),
        "requests_end_cumulative": manifest.get("requests_end_cumulative"),
        "supported_swap_logs_from_bodies": len(swap_rows), "shape_rejected_supported_topic_logs": shape_rejected,
        "all_txs_with_supported_swaps": len(tx_counts), "candidate_rule": "at least 2 shape-valid V2/V3 Swap logs per tx",
        "unique_candidate_txs_denominator": candidate_total, "emitter_address_count": len(by_addr),
        "top10_emitter_candidates": [{"emitter": address, "raw_getlogs_count": count,
            "sample_receipt_count": sample_emitter[address], "source": "175 bodies plus exact RPC result joins"}
            for address, count in by_addr.most_common(10)],
        "candidate_tx_swap_log_count_distribution": {str(k): v for k, v in sorted(per_tx.items())},
        "same_block_candidate_concentration": {"block_count": len(cand_blocks),
            "max_candidates_one_block": max(cand_blocks.values(), default=0), "block_distribution_csv": "same_block_candidates.csv"},
        "ten_minute_window_bins": bins,
        "ten_minute_timestamp_coverage": {"candidate_txs_with_returned_block_timestamp": known_candidate_times,
            "candidate_txs_timestamp_unknown": candidate_total - known_candidate_times},
        "receipt_join": {"sampled_tx_count": len(tx_by_hash), "sampled_receipt_count": len(receipts_by_hash),
            "receipt_supported_swap_rows": receipt_rows, "sampled_getlogs_supported_swap_rows": raw_sample_rows,
            "receipt_to_getlogs_unmatched_count": receipt_unmatched, "getlogs_to_receipt_unmatched_count": raw_unmatched,
            "full_field_match_count": matched, "comparison_fields": ["address", "topics", "data", "transactionHash", "blockNumber", "logIndex"],
            "duplicate_getlogs_logIndex_in_block": duplicate_idx, "duplicate_getlogs_event_tuples": duplicate_events,
            "original_rpc_result_tx_joins": len(tx_by_hash), "original_rpc_result_receipt_joins": len(receipts_by_hash),
            "overall_match": join_status},
        "sampled_from_signer_only": {"denominator_rows": sender_rows, "unique_from_signers": len(senders),
            "top10": [{"from_signer": address, "sampled_tx_count": count} for address, count in senders.most_common(10)],
            "top1_share": top1, "hhi": hhi,
            "inference": "sample statistics only; not extrapolated to all candidates or bots"},
        "identity_limit": "Emitter candidates only; pool identity UNKNOWN; event signature or shape does not prove deployment or protocol.",
        "known_unknowns": ["endpoint coverage/completeness UNKNOWN", "bot count UNKNOWN",
            "route/net/closed-loop/infrastructure UNKNOWN", "source contract identity UNKNOWN",
            "G015 evidence incomplete; no grade assigned"]}
    (out / "analysis.json").write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    inputs = [manifest_path, ledger_path, *bodies, *tx_files, *receipt_files]
    outputs = [out / "analysis.json", out / "emitter_frequency.csv", out / "same_block_candidates.csv"]
    provenance = {"source_root": str(source), "accepted_body_manifest": {"path": "pulsechain/manifest.json",
        "sha256": sha(manifest_path)}, "inputs": [{"path": str(path), "sha256": sha(path)} for path in inputs],
        "outputs": [{"path": str(path), "sha256": sha(path)} for path in outputs],
        "counts": {"requests_cumulative_start": manifest.get("requests_start_cumulative"),
            "requests_this_run": manifest.get("requests_this_run"), "requests_cumulative_end": manifest.get("requests_end_cumulative"),
            "raw_body_count": len(bodies), "supported_swap_logs_recomputed": len(swap_rows),
            "candidates_recomputed": candidate_total, "sampled_tx_denominator": len(tx_by_hash),
            "sampled_receipt_denominator": len(receipts_by_hash), "receipt_join_status": join_status},
        "missing_or_unknown_evidence": result["known_unknowns"] +
            ["missing original raw bodies and absent tx/receipt joins fail closed; no count is imputed"]}
    (out / "provenance_manifest.json").write_text(json.dumps(provenance, indent=2, sort_keys=True) + "\n")
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(analyze(args.source, args.out), sort_keys=True))


if __name__ == "__main__":
    main()
