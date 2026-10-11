#!/usr/bin/env python3
"""Build G024AN raw Transfer flows from RPC-bound G024AB samples."""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from tools.onchain_research import cycle_closure
from tools.onchain_research.gen_g024ai_offline import analyze as verify_g024ai

DEFAULT_SOURCE = Path("/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g024ab")
DEFAULT_OUT = Path("/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g024an/out")
from Crypto.Hash import keccak
TRANSFER = "0x" + keccak.new(digest_bits=256, data=b"Transfer(address,address,uint256)").hexdigest()
ADDR = re.compile(r"^0x[0-9a-fA-F]{40}$")
WORD = re.compile(r"^0x[0-9a-fA-F]{64}$")
HASH = re.compile(r"^0x[0-9a-fA-F]{64}$")


def sha(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def quantity(value):
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    if isinstance(value, str) and re.fullmatch(r"0x[0-9a-fA-F]+", value):
        return int(value, 16)
    return None


def load(path):
    try:
        return json.loads(path.read_text())
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"invalid or missing evidence: {path}") from exc


def decode_transfer(log):
    """Strictly decode the standard ERC20 Transfer(address,address,uint256) shape."""
    topics = log.get("topics") if isinstance(log, dict) else None
    if not isinstance(topics, list) or not topics or str(topics[0]).lower() != TRANSFER:
        return None, "not_transfer"
    emitter = str(log.get("address", "")).lower()
    if not ADDR.fullmatch(emitter): return None, "emitter_address_invalid"
    if len(topics) != 3 or not all(isinstance(t, str) and WORD.fullmatch(t) for t in topics):
        return None, "transfer_topics_shape_invalid"
    if any(t[2:26].lower() != "0" * 24 for t in topics[1:]):
        return None, "indexed_address_word_padding_invalid"
    data = log.get("data")
    if not isinstance(data, str) or not WORD.fullmatch(data):
        return None, "transfer_data_not_exact_bytes32"
    return {"emitter": emitter, "from": "0x" + topics[1][-40:].lower(),
            "to": "0x" + topics[2][-40:].lower(), "amount": int(data, 16)}, None


def accumulate_transfer(flow, tx_hash, actors, decoded, log_ref):
    """Accumulate per actor and emitter; one actor is counted once for self-tx."""
    for actor in actors:
        if decoded["from"] != actor and decoded["to"] != actor:
            continue
        row = flow[(tx_hash, actor, decoded["emitter"])]
        if decoded["from"] == actor: row["out"] += decoded["amount"]
        if decoded["to"] == actor: row["in"] += decoded["amount"]
        if decoded["from"] == actor or decoded["to"] == actor: row["refs"].append(log_ref)


def build(source: Path, out: Path):
    """Verify original RPC binding, then emit per-actor/token raw flows."""
    out.mkdir(parents=True, exist_ok=True)
    ledger_path = source / "ledger/pulsechain.jsonl"
    try:
        preliminary_ledger = [json.loads(line) for line in ledger_path.read_text().splitlines() if line.strip()]
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError("missing or invalid G024AB ledger; evidence UNKNOWN") from exc
    for row in preliminary_ledger:
        if row.get("state") != "complete":
            continue
        raw = source / row.get("raw_path", "")
        expected = row.get("raw_sha256")
        if not expected or not raw.is_file() or sha(raw) != expected:
            raise ValueError(f"raw body SHA missing/mismatch: {row.get('request_id')}; evidence UNKNOWN")
    verification = verify_g024ai(source, out / "g024ai_binding_verification")
    if verification.get("receipt_join", {}).get("overall_match") != "MATCH":
        raise ValueError("accepted G024AI original RPC result binding did not MATCH")

    ledger = preliminary_ledger
    body_by_request = {}
    receipt_body_by_hash = {}
    tx_body_by_hash = {}
    for row in ledger:
        if row.get("state") != "complete":
            continue
        body_path = source / row.get("raw_path", "")
        expected_sha = row.get("raw_sha256")
        if not expected_sha or not body_path.is_file() or sha(body_path) != expected_sha:
            raise ValueError(f"raw body SHA missing/mismatch: {row.get('request_id')}; evidence UNKNOWN")
        body_by_request[row["request_id"]] = body_path
        payload = load(body_path)
        result = payload.get("result")
        if not isinstance(result, dict):
            continue
        if row.get("method") == "eth_getTransactionReceipt":
            receipt_body_by_hash.setdefault(str(result.get("transactionHash", "")).lower(), body_path)
        elif row.get("method") == "eth_getTransactionByHash":
            tx_body_by_hash.setdefault(str(result.get("hash", "")).lower(), body_path)

    txs = {}
    for path in sorted((source / "pulsechain").glob("*.tx.json")):
        tx = load(path)
        key = str(tx.get("hash", "")).lower()
        if not HASH.fullmatch(key) or key in txs or key not in tx_body_by_hash:
            raise ValueError(f"invalid/duplicate/unbound sampled tx: {path.name}")
        txs[key] = tx
    receipts = {}
    for path in sorted((source / "pulsechain").glob("*.receipt.json")):
        receipt = load(path)
        key = str(receipt.get("transactionHash", "")).lower()
        if not HASH.fullmatch(key) or key in receipts or key not in receipt_body_by_hash:
            raise ValueError(f"invalid/duplicate/unbound sampled receipt: {path.name}")
        receipts[key] = receipt
    if len(txs) != 50 or set(txs) != set(receipts):
        raise ValueError("sample denominator/hash join is not exactly 50; evidence UNKNOWN")

    flow = defaultdict(lambda: {"in": 0, "out": 0, "refs": []})
    unknown_rows, tx_rows = [], []
    for tx_hash in sorted(txs):
        tx, receipt = txs[tx_hash], receipts[tx_hash]
        m = cycle_closure.analyze(tx, receipt, chain="pulsechain")
        tx_from = str(tx.get("from", "")).lower()
        tx_to = str(tx.get("to", "")).lower() or None
        status = quantity(receipt.get("status"))
        gas_used, gas_price = quantity(receipt.get("gasUsed")), quantity(receipt.get("effectiveGasPrice"))
        fee = gas_used * gas_price if gas_used is not None and gas_price is not None else None
        body_path = receipt_body_by_hash[tx_hash]
        body_sha = sha(body_path)
        actors = {tx_from: "from"} if tx_from and tx_from == tx_to else {a: role for a, role in ((tx_from, "from"), (tx_to, "to")) if a}
        tx_rows.append({"tx_hash": tx_hash, "from": tx_from or "UNKNOWN", "to": tx_to or "UNKNOWN",
                        "status": status if status is not None else "UNKNOWN", "value_raw": str(quantity(tx.get("value"))) if quantity(tx.get("value")) is not None else "UNKNOWN",
                        "gas_used": str(gas_used) if gas_used is not None else "UNKNOWN",
                        "effective_gas_price_wei": str(gas_price) if gas_price is not None else "UNKNOWN",
                        "actual_execution_fee_wei": str(fee) if fee is not None else "UNKNOWN",
                        "fee_actor": tx_from or "UNKNOWN", "public_m_unknown_reasons": ";".join(m["unknown_reasons"]),
                        "public_m_evidence_errors": ";".join(m["evidence_errors"])})
        logs = receipt.get("logs")
        if not isinstance(logs, list):
            unknown_rows.append({"tx_hash": tx_hash, "log_index": "UNKNOWN", "body_sha256": body_sha,
                                 "reason": "receipt_logs_missing_or_invalid"})
            continue
        seen_indices = set()
        for log_pos, log in enumerate(logs):
            if not isinstance(log, dict) or not isinstance(log.get("topics"), list) or not log["topics"] or str(log["topics"][0]).lower() != TRANSFER:
                continue
            index = quantity(log.get("logIndex"))
            idx = str(index) if index is not None else "UNKNOWN"
            reason = None
            emitter = str(log.get("address", "")).lower()
            if index is None: reason = "log_index_missing_or_invalid"
            elif index in seen_indices: reason = "duplicate_log_index"
            else: seen_indices.add(index)
            decoded, decode_error = decode_transfer(log)
            reason = reason or (decode_error if decode_error != "not_transfer" else None)
            src = decoded["from"] if decoded else None
            dst = decoded["to"] if decoded else None
            amount = decoded["amount"] if decoded else None
            if reason:
                unknown_rows.append({"tx_hash": tx_hash, "log_index": idx, "body_sha256": body_sha,
                                     "receipt_log_position": log_pos, "emitter": emitter or "UNKNOWN", "reason": reason})
                continue
            if status != 1:
                continue
            accumulate_transfer(flow, tx_hash, actors, decoded, f"{idx}@{body_sha}")

    rows = []
    for (tx_hash, actor, token), values in flow.items():
        tx = txs[tx_hash]
        rows.append({"tx_hash": tx_hash, "actor": actor, "actor_role": "from" if actor == str(tx.get("from", "")).lower() else "to",
                     "token_emitter_candidate": token, "token_identity": "UNKNOWN",
                     "transfer_in_raw": str(values["in"]), "transfer_out_raw": str(values["out"]),
                     "transfer_net_raw": str(values["in"] - values["out"]),
                     "event_refs_logIndex_at_receiptRPCBodySHA256": ";".join(values["refs"])})
    rows.sort(key=lambda r: (r["tx_hash"], r["actor"], r["token_emitter_candidate"]))
    tx_rows.sort(key=lambda r: r["tx_hash"])
    unknown_rows.sort(key=lambda r: (r["tx_hash"], r["log_index"], r["reason"]))
    flow_fields = ["tx_hash", "actor", "actor_role", "token_emitter_candidate", "token_identity", "transfer_in_raw", "transfer_out_raw", "transfer_net_raw", "event_refs_logIndex_at_receiptRPCBodySHA256"]
    tx_fields = list(tx_rows[0])
    unknown_fields = sorted({k for r in unknown_rows for k in r}) or ["tx_hash", "log_index", "body_sha256", "reason"]
    for name, records, fields in (("actor_token_flows.csv", rows, flow_fields), ("tx_execution.csv", tx_rows, tx_fields), ("unknown_events.csv", unknown_rows, unknown_fields)):
        with (out / name).open("w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore"); w.writeheader(); w.writerows(records)
    summary = {"scope": "50 sampled PulseChain tx/receipt pairs only; no 1692 candidate-window extrapolation",
               "sample_count": len(txs), "actor_token_flow_rows": len(rows), "unknown_transfer_events": len(unknown_rows),
               "receipt_join": "G024AI verified exact original RPC result binding",
               "public_diagnostic": "cycle_closure.analyze(tx, receipt) called unchanged per sample",
               "native_value": "separate tx_execution.value_raw; token flow excludes native value",
               "actual_execution_fee": "gasUsed * effectiveGasPrice; charged to tx.from",
               "identity_limits": {"token emitter": "candidate only", "decimals": "UNKNOWN", "native symbol": "UNKNOWN", "L1USD": "UNKNOWN", "net": "UNKNOWN", "infrastructure": "UNKNOWN", "G015": "evidence pending"},
               "cannot_sum_token_raw_units_across_assets_as_profit": True}
    (out / "summary.json").write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n")
    inputs = [source / "pulsechain/manifest.json", ledger_path, *sorted((source / "pulsechain/raw").glob("*.body")), *sorted((source / "pulsechain").glob("*.tx.json")), *sorted((source / "pulsechain").glob("*.receipt.json"))]
    provenance = {"inputs": [{"path": str(p), "sha256": sha(p)} for p in inputs],
                  "outputs": [{"path": str(out / n), "sha256": sha(out / n)} for n in ("actor_token_flows.csv", "tx_execution.csv", "unknown_events.csv", "summary.json")],
                  "counts": summary}
    (out / "provenance_manifest.json").write_text(json.dumps(provenance, indent=2, sort_keys=True) + "\n")
    return summary


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", type=Path, default=DEFAULT_SOURCE)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = parser.parse_args()
    print(json.dumps(build(args.source, args.out), sort_keys=True))


if __name__ == "__main__":
    main()
