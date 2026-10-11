#!/usr/bin/env python3
"""Offline WorldChain ERC20 Transfer accounting bound to frozen RPC bodies."""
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
from Crypto.Hash import keccak

DEFAULT_SOURCE = Path("/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g024ae")
DEFAULT_OUT = Path("/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g024ap/out")
TRANSFER = "0x" + keccak.new(digest_bits=256, data=b"Transfer(address,address,uint256)").hexdigest()
ADDR = re.compile(r"^0x[0-9a-fA-F]{40}$")
WORD = re.compile(r"^0x[0-9a-fA-F]{64}$")
HASH = WORD


def sha(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def load(path: Path):
    try:
        return json.loads(path.read_text())
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"missing or invalid evidence: {path}") from exc


def quantity(value):
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    if isinstance(value, str) and re.fullmatch(r"0x[0-9a-fA-F]+", value):
        return int(value, 16)
    return None


def decode_transfer(log):
    topics = log.get("topics") if isinstance(log, dict) else None
    if not isinstance(topics, list) or not topics or not isinstance(topics[0], str) or topics[0].lower() != TRANSFER:
        return None, "not_transfer"
    emitter = str(log.get("address", "")).lower()
    if not ADDR.fullmatch(emitter):
        return None, "emitter_address_invalid"
    if len(topics) != 3 or not all(isinstance(t, str) and WORD.fullmatch(t) for t in topics):
        return None, "transfer_topics_shape_invalid"
    if any(t[2:26].lower() != "0" * 24 for t in topics[1:]):
        return None, "indexed_address_word_padding_invalid"
    data = log.get("data")
    if not isinstance(data, str) or not WORD.fullmatch(data):
        return None, "transfer_data_not_exact_bytes32"
    return {"emitter": emitter, "from": "0x" + topics[1][-40:].lower(),
            "to": "0x" + topics[2][-40:].lower(), "amount": int(data, 16)}, None


def account_successful_transfer(flow, tx_hash, actors, decoded, status, ref):
    """Add only successful receipt flow, de-duplicating the actor set."""
    if status != 1:
        return
    for actor in set(actors):
        if actor not in (decoded["from"], decoded["to"]):
            continue
        row = flow[(actor, decoded["emitter"])]
        if decoded["from"] == actor: row["out"] += decoded["amount"]
        if decoded["to"] == actor: row["in"] += decoded["amount"]
        row["txs"].add(tx_hash)
        row["refs"].append(ref)


def _body_results(source: Path, ledger_path: Path):
    try:
        ledger = [json.loads(line) for line in ledger_path.read_text().splitlines() if line.strip()]
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError("missing/invalid original RPC ledger; evidence UNKNOWN") from exc
    grouped = defaultdict(list)
    for row in ledger:
        if not row.get("request_id"):
            raise ValueError("missing request_id in original RPC ledger")
        grouped[row["request_id"]].append(row)
    for request_id, events in grouped.items():
        starts = [r for r in events if r.get("state") == "dispatched"]
        ends = [r for r in events if r.get("state") in ("complete", "recovered_error")]
        if len(starts) != 1 or len(ends) > 1 or len(events) != len(starts) + len(ends):
            raise ValueError(f"invalid pre/post ledger event pairing: {request_id}")
    result_index = {"eth_getTransactionByHash": defaultdict(list),
                    "eth_getTransactionReceipt": defaultdict(list)}
    body_sha_by_request = {}
    unresolved = 0
    terminal_rows = [rows[-1] for rows in grouped.values() if rows[-1].get("state") != "dispatched"]
    unresolved = sum(rows[-1].get("state") == "dispatched" for rows in grouped.values())
    for row in terminal_rows:
        if row.get("state") != "complete":
            continue
        rel = row.get("raw_path")
        expected = row.get("raw_sha256")
        if not isinstance(rel, str) or not expected:
            raise ValueError(f"raw path/SHA missing for {row.get('request_id')}; evidence UNKNOWN")
        body_path = source / rel
        if not body_path.is_file() or sha(body_path) != expected:
            raise ValueError(f"raw body missing/SHA mismatch for {row.get('request_id')}; evidence UNKNOWN")
        payload = load(body_path)
        if payload.get("id") != row["request_id"]:
            raise ValueError(f"raw response id does not bind ledger request {row['request_id']}")
        body_sha_by_request[row["request_id"]] = sha(body_path)
        method = row.get("method")
        if method in result_index:
            result = payload.get("result")
            field = "hash" if method == "eth_getTransactionByHash" else "transactionHash"
            if isinstance(result, dict) and isinstance(result.get(field), str):
                result_index[method][result[field].lower()].append((result, body_path, row))
    return ledger, result_index, body_sha_by_request, unresolved


def _exact_original(value, method, field, index, path):
    key = value.get(field)
    if not isinstance(key, str) or not HASH.fullmatch(key):
        raise ValueError(f"sample hash malformed: {path.name}")
    originals = index[method].get(key.lower(), [])
    if not originals or any(original[0] != value for original in originals):
        raise ValueError(f"sample has no exact original RPC result join: {path.name}")
    # Repeated identical ledger observations bind to the same immutable result;
    # conflicting observations are rejected above.
    return originals[0][1]


def build(source: Path, out: Path):
    chain_dir, ledger_path = source / "worldchain", source / "ledger/worldchain.jsonl"
    manifest = load(chain_dir / "manifest.json")
    if manifest.get("chain") != "worldchain" or manifest.get("expected_chainId") != 480:
        raise ValueError("source manifest does not identify WorldChain mainnet")
    ledger, index, body_shas, unresolved = _body_results(source, ledger_path)
    tx_paths, receipt_paths = sorted(chain_dir.glob("*.tx.json")), sorted(chain_dir.glob("*.receipt.json"))
    if len(tx_paths) != 50 or len(receipt_paths) != 50 or manifest.get("candidate_sample", {}).get("selected") != 50:
        raise ValueError("frozen sample denominator is not exactly 50")
    txs, receipts, receipt_binding = {}, {}, {}
    for path in tx_paths:
        tx = load(path); key = str(tx.get("hash", "")).lower()
        if not HASH.fullmatch(key) or key in txs:
            raise ValueError(f"invalid/duplicate sampled transaction: {path.name}")
        _exact_original(tx, "eth_getTransactionByHash", "hash", index, path)
        txs[key] = tx
    for path in receipt_paths:
        receipt = load(path); key = str(receipt.get("transactionHash", "")).lower()
        if not HASH.fullmatch(key) or key in receipts or key not in txs:
            raise ValueError(f"invalid/duplicate/unpaired sampled receipt: {path.name}")
        receipt_binding[key] = _exact_original(receipt, "eth_getTransactionReceipt", "transactionHash", index, path)
        receipts[key] = receipt
    if set(txs) != set(receipts):
        raise ValueError("sample transaction/receipt hash sets differ")

    flows = defaultdict(lambda: {"in": 0, "out": 0, "refs": [], "txs": set()})
    tx_rows, unknown, sample_flow_rows = [], [], []
    for tx_hash in sorted(txs):
        tx, receipt = txs[tx_hash], receipts[tx_hash]
        # Public diagnostic is invoked unchanged; its result is reported verbatim.
        diag = cycle_closure.analyze(tx, receipt)
        sender = str(tx.get("from", "")).lower()
        recipient = str(tx.get("to", "")).lower() or None
        actors = {a for a in (sender, recipient) if a}
        status = quantity(receipt.get("status"))
        gas_used, gas_price = quantity(receipt.get("gasUsed")), quantity(receipt.get("effectiveGasPrice"))
        body = receipt_binding[tx_hash]
        body_digest = sha(body)
        native_value = quantity(tx.get("value"))
        fee = gas_used * gas_price if gas_used is not None and gas_price is not None else None
        tx_rows.append({"tx_hash": tx_hash, "from": sender or "UNKNOWN", "to": recipient or "UNKNOWN",
                        "receipt_status": status if status is not None else "UNKNOWN",
                        "native_value_raw": str(native_value) if native_value is not None else "UNKNOWN",
                        "execution_gas_used": str(gas_used) if gas_used is not None else "UNKNOWN",
                        "effective_gas_price_wei": str(gas_price) if gas_price is not None else "UNKNOWN",
                        "actual_execution_fee_wei": str(fee) if fee is not None else "UNKNOWN",
                        "fee_charged_to": sender or "UNKNOWN", "receipt_rpc_body_sha256": body_digest,
                        "cycle_closure_unknown_reasons": ";".join(diag.get("unknown_reasons", [])),
                        "cycle_closure_evidence_errors": ";".join(diag.get("evidence_errors", []))})
        logs = receipt.get("logs")
        if not isinstance(logs, list):
            unknown.append({"tx_hash": tx_hash, "log_index": "UNKNOWN", "receipt_body_sha256": body_digest,
                            "reason": "receipt_logs_missing_or_invalid"})
            continue
        per_tx_flow = defaultdict(lambda: {"in": 0, "out": 0, "refs": [], "txs": set()})
        seen = set()
        for pos, log in enumerate(logs):
            topics = log.get("topics") if isinstance(log, dict) else None
            if not isinstance(topics, list) or not topics or not isinstance(topics[0], str) or topics[0].lower() != TRANSFER:
                continue
            decoded, err = decode_transfer(log)
            idx = quantity(log.get("logIndex")) if isinstance(log, dict) else None
            reason = err
            if idx is None: reason = reason or "log_index_missing_or_invalid"
            elif idx in seen: reason = reason or "duplicate_log_index"
            else: seen.add(idx)
            if reason:
                unknown.append({"tx_hash": tx_hash, "log_index": str(idx) if idx is not None else "UNKNOWN",
                                "receipt_body_sha256": body_digest, "receipt_log_position": pos,
                                "emitter": str(log.get("address", "")).lower() or "UNKNOWN", "reason": reason})
                continue
            account_successful_transfer(flows, tx_hash, actors, decoded, status,
                                        f"{tx_hash}:{idx}@{body_digest}")
            account_successful_transfer(per_tx_flow, tx_hash, actors, decoded, status,
                                        f"{tx_hash}:{idx}@{body_digest}")
        for (actor, emitter), v in per_tx_flow.items():
            sample_flow_rows.append({"tx_hash": tx_hash, "actor": actor,
                                     "actor_role": "from" if sender == actor else "to",
                                     "token_emitter_candidate": emitter,
                                     "transfer_in_raw": str(v["in"]), "transfer_out_raw": str(v["out"]),
                                     "transfer_net_raw": str(v["in"] - v["out"]),
                                     "event_refs_logIndex_receiptRPCBodySHA256": ";".join(v["refs"])})

    rows = []
    for (actor, emitter), v in flows.items():
        roles = sorted({"from" if txs[h].get("from", "").lower() == actor else "to"
                        for h in v["txs"] if txs[h].get("from", "").lower() == actor or
                        (isinstance(txs[h].get("to"), str) and txs[h]["to"].lower() == actor)})
        rows.append({"actor": actor, "actor_roles": ";".join(roles) or "UNKNOWN",
                     "token_emitter_candidate": emitter, "token_identity": "UNKNOWN",
                     "successful_tx_count": len(v["txs"]), "transfer_in_raw": str(v["in"]),
                     "transfer_out_raw": str(v["out"]), "transfer_net_raw": str(v["in"]-v["out"]),
                     "event_refs_txhash_logIndex_receiptRPCBodySHA256": ";".join(sorted(v["refs"]))})
    rows.sort(key=lambda r: (r["actor"], r["token_emitter_candidate"]))
    tx_rows.sort(key=lambda r: r["tx_hash"])
    sample_flow_rows.sort(key=lambda r: (r["tx_hash"], r["actor"], r["token_emitter_candidate"]))
    unknown.sort(key=lambda r: (r["tx_hash"], r["log_index"], r["reason"]))
    out.mkdir(parents=True, exist_ok=True)
    fields = ["actor", "actor_roles", "token_emitter_candidate", "token_identity", "successful_tx_count",
              "transfer_in_raw", "transfer_out_raw", "transfer_net_raw", "event_refs_txhash_logIndex_receiptRPCBodySHA256"]
    tx_fields = list(tx_rows[0]) if tx_rows else []
    sample_fields = ["tx_hash", "actor", "actor_role", "token_emitter_candidate", "transfer_in_raw",
                     "transfer_out_raw", "transfer_net_raw", "event_refs_logIndex_receiptRPCBodySHA256"]
    unk_fields = sorted({k for x in unknown for k in x}) or ["tx_hash", "log_index", "receipt_body_sha256", "reason"]
    for name, records, cols in (("actor_token_flows.csv", rows, fields), ("tx_execution.csv", tx_rows, tx_fields),
                                ("sample_receipt_actor_token_deltas.csv", sample_flow_rows, sample_fields),
                                ("unknown_events.csv", unknown, unk_fields)):
        with (out / name).open("w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=cols); w.writeheader(); w.writerows(records)
    summary = {"chain": "WorldChain mainnet", "scope": "frozen 50 sampled transaction/receipt pairs only",
               "candidate_window_total": manifest.get("candidate_count_total", "UNKNOWN"),
               "sampled_pair_count": len(txs), "successful_receipts": sum(quantity(r.get("status")) == 1 for r in receipts.values()),
               "failed_receipts": sum(quantity(r.get("status")) == 0 for r in receipts.values()),
               "actor_token_rows": len(rows), "sample_receipt_actor_token_delta_rows": len(sample_flow_rows),
               "unknown_transfer_events": len(unknown),
               "complete_rpc_ledger_entries": sum(r.get("state") == "complete" for r in ledger),
               "unresolved_ledger_entries": unresolved, "ledger_sha256": sha(ledger_path),
               "binding": "each of 50 copied tx and receipt objects exactly equals unique result from its ledger-bound original RPC body; per-body SHA and response id independently checked",
               "diagnostic": "cycle_closure.analyze(tx, receipt) invoked unchanged for every sample",
               "self_transfer": "from=to counted once for actor; in and out equal so net zero",
               "native_value": "separate native_value_raw field; excluded from ERC20 flow",
               "actual_execution_fee": "gasUsed * effectiveGasPrice charged to tx.from when both values present",
               "limits": {"token_identity_decimals": "UNKNOWN", "native_value_usd": "UNKNOWN", "L1_fee": "UNKNOWN",
                          "infrastructure_cost": "UNKNOWN", "net_profit": "UNKNOWN", "bot_route": "UNKNOWN", "G015": "UNKNOWN"},
               "cross_token_raw_sum_as_profit": False}
    (out / "summary.json").write_text(json.dumps(summary, indent=2, sort_keys=True)+"\n")
    stdout_line = json.dumps(summary, sort_keys=True)
    (out / "actualstdout.json").write_text(stdout_line + "\n")
    inputs = [source / "worldchain/manifest.json", ledger_path,
              *sorted((source / "worldchain/raw").glob("*.body")), *tx_paths, *receipt_paths]
    manifest_out = {"input_files": [{"path": str(p), "sha256": sha(p)} for p in inputs if p.is_file()],
                    "outputs": [{"path": str(out/n), "sha256": sha(out/n)} for n in
                                ("actor_token_flows.csv", "tx_execution.csv", "sample_receipt_actor_token_deltas.csv",
                                 "unknown_events.csv", "summary.json", "actualstdout.json")],
                    "summary": summary}
    (out / "provenance_manifest.json").write_text(json.dumps(manifest_out, indent=2, sort_keys=True)+"\n")
    return summary


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", type=Path, default=DEFAULT_SOURCE)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = parser.parse_args()
    print(json.dumps(build(args.source, args.out), sort_keys=True))


if __name__ == "__main__":
    main()
