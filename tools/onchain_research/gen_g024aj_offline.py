#!/usr/bin/env python3
"""Offline event-sequence audit, anchored to frozen RPC receipt/tx responses."""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
from collections import Counter
from pathlib import Path
from typing import Any

GEN = Path("/Volumes/My Passport/Local-Migrations/onchain-research-data/gen")
OUT = GEN / "g024aj/repair-offline"
ROSTERS = {
    "conflux_espace": ("g024aa/parent-review1/evidence.json", "parent_replay_raw_pairs", 39),
    "immutable_zkevm": ("g024ac/parent-review1/evidence.json", "parent_replay_raw_pairs", 11),
    "morph": ("g024ad/parent-review1/evidence.json", "raw_replay_pairs", 5),
}
LEDGERS = {
    "conflux_espace": "g024aa/ledger/conflux.jsonl",
    "immutable_zkevm": "g024ac/ledger/immutable_zkevm.jsonl",
    "morph": "g024ad/ledger/morph.jsonl",
}
SWAP_TOPICS = {
    "0xd78ad95fa46c994b6551d0da85fc275fe613ce37657fb8d5e3d130840159d822",
    "0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67",
}
V2_SWAP_TOPIC = "0xd78ad95fa46c994b6551d0da85fc275fe613ce37657fb8d5e3d130840159d822"
V3_SWAP_TOPIC = "0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67"
TRANSFER_TOPIC = "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef"


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def jread(path: Path) -> Any:
    return json.loads(path.read_text())


def norm(x: Any) -> str | None:
    return x.lower() if isinstance(x, str) and x else None


def ledger_rows(root: Path, chain: str) -> list[dict[str, Any]]:
    path = root / LEDGERS[chain]
    if not path.is_file():
        raise ValueError(f"missing frozen request ledger: {path}")
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def resolve_raw(root: Path, chain: str, raw_path: str) -> Path:
    candidate = Path(raw_path)
    if not candidate.is_absolute():
        group = {"conflux_espace": "g024aa", "immutable_zkevm": "g024ac", "morph": "g024ad"}[chain]
        options = (root / group / candidate, root / candidate)
        candidate = next((path for path in options if path.is_file()), options[0])
    if not candidate.is_file():
        raise ValueError(f"ledger raw body missing: {candidate}")
    return candidate


def verified_rpc_results(root: Path, chain: str, method: str) -> list[tuple[Any, Path, str]]:
    """Read result objects only from complete ledger rows whose recorded SHA matches."""
    results = []
    for entry in ledger_rows(root, chain):
        if entry.get("method") != method or entry.get("state") not in ("complete", "post"):
            continue
        raw_path, expected = entry.get("raw_path"), entry.get("raw_sha256")
        if not isinstance(raw_path, str) or not isinstance(expected, str):
            continue
        path = resolve_raw(root, chain, raw_path)
        digest = sha256(path.read_bytes())
        if digest != expected:
            raise ValueError(f"original body SHA mismatch: {path}")
        envelope = jread(path)
        if not isinstance(envelope, dict) or "result" not in envelope:
            raise ValueError(f"RPC body lacks result: {path}")
        results.append((envelope["result"], path, digest))
    return results


def verify_body_against_ledger(path: Path, ledger_path: Path) -> str:
    digest = sha256(path.read_bytes())
    if not ledger_path.is_file():
        raise ValueError(f"missing frozen ledger: {ledger_path}")
    records = [json.loads(line) for line in ledger_path.read_text().splitlines() if line.strip()]
    matches = [x for x in records if isinstance(x.get("raw_path"), str)
               and (x["raw_path"] == str(path) or str(path).endswith(x["raw_path"].lstrip("/")))
               and x.get("raw_sha256")]
    if not matches:
        raise ValueError(f"original body SHA is not recorded in ledger: {path}")
    if all(x["raw_sha256"] != digest for x in matches):
        raise ValueError(f"original body SHA mismatch: {path}")
    return digest


def _receipt_copy(root: Path, txh: str) -> tuple[dict[str, Any], Path]:
    cdir = root / "g024aa/conflux"
    matches = []
    for path in cdir.glob("*.receipt.json"):
        obj = jread(path)
        if norm(obj.get("transactionHash")) == txh:
            matches.append((obj, path))
    if len(matches) != 1:
        raise ValueError(f"expected one copied Conflux receipt for {txh}, got {len(matches)}")
    return matches[0]


def _tx_copy(root: Path, txh: str) -> tuple[dict[str, Any] | None, Path | None]:
    cdir = root / "g024aa/conflux"
    matches = []
    for path in cdir.glob("*.tx.json"):
        obj = jread(path)
        if norm(obj.get("hash")) == txh:
            matches.append((obj, path))
    if len(matches) > 1:
        raise ValueError(f"duplicate copied Conflux tx for {txh}")
    return matches[0] if matches else (None, None)


def index_sources(root: Path) -> dict[str, dict[str, Any]]:
    """Join frozen candidate rosters to authenticated original RPC bodies by tx hash."""
    result: dict[str, dict[str, Any]] = {}
    for chain, (evidence_rel, roster_key, expected) in ROSTERS.items():
        evidence = jread(root / evidence_rel)
        roster = evidence.get(roster_key)
        if not isinstance(roster, list) or len(roster) != expected:
            raise ValueError(f"{chain} frozen roster denominator mismatch: expected {expected}")
        hashes = [norm(x.get("txHash")) for x in roster if isinstance(x, dict)]
        if len(hashes) != expected or any(not x for x in hashes) or len(set(hashes)) != expected:
            raise ValueError(f"{chain} roster has missing/duplicate transaction hashes")
        receipt_results = verified_rpc_results(root, chain, "eth_getTransactionReceipt")
        receipts = {}
        for obj, path, digest in receipt_results:
            if isinstance(obj, dict) and norm(obj.get("transactionHash")):
                key = norm(obj["transactionHash"])
                if key in receipts and receipts[key][0] != obj:
                    raise ValueError(f"conflicting original receipts for {key}")
                receipts[key] = (obj, path, digest)
        tx_results = verified_rpc_results(root, chain, "eth_getTransactionByHash")
        transactions = {}
        for obj, path, digest in tx_results:
            if isinstance(obj, dict) and norm(obj.get("hash")):
                key = norm(obj["hash"])
                if key in transactions and transactions[key][0] != obj:
                    raise ValueError(f"conflicting original transactions for {key}")
                transactions[key] = (obj, path, digest)
        for txh in hashes:
            if txh not in receipts:
                raise ValueError(f"no original receipt RPC body join for {chain} {txh}")
            receipt, receipt_body, receipt_body_sha = receipts[txh]
            tx = transactions.get(txh)
            if chain == "conflux_espace":
                copied_receipt, copied_receipt_path = _receipt_copy(root, txh)
                if copied_receipt != receipt:
                    raise ValueError(f"copied Conflux receipt differs from RPC result: {txh}")
                copied_tx, copied_tx_path = _tx_copy(root, txh)
                if tx is None or copied_tx is None:
                    raise ValueError(f"Conflux copied tx has no original RPC body join: {txh}")
                if copied_tx != tx[0]:
                    raise ValueError(f"copied Conflux tx differs from RPC result: {txh}")
                source_receipt, source_tx = copied_receipt, copied_tx
                receipt_source, tx_source = copied_receipt_path, copied_tx_path
                receipt_sha = sha256(copied_receipt_path.read_bytes())
                tx_sha = sha256(copied_tx_path.read_bytes())
                tx_body_path, tx_body_sha = tx[1], tx[2]
            else:
                source_receipt, receipt_source = receipt, receipt_body
                receipt_sha = receipt_body_sha
                source_tx = tx[0] if tx else None
                tx_source = tx[1] if tx else None
                tx_sha = tx[2] if tx else None
                tx_body_path, tx_body_sha = (tx[1], tx[2]) if tx else (None, None)
            result[txh] = {
                "chain": chain, "receipt": source_receipt, "receipt_path": receipt_source,
                "receipt_sha": receipt_sha, "receipt_body_path": receipt_body,
                "receipt_body_sha": receipt_body_sha,
                "tx": source_tx, "tx_path": tx_source, "tx_sha": tx_sha,
                "tx_body_path": tx_body_path, "tx_body_sha": tx_body_sha,
                "body_path": receipt_body,
            }
        if sum(src["chain"] == chain for src in result.values()) != expected:
            raise ValueError(f"{chain} joined denominator mismatch: expected {expected}")
    if len(result) != sum(x[2] for x in ROSTERS.values()):
        raise ValueError(f"total candidate denominator mismatch: got {len(result)}")
    return result


def analyze_receipt(chain: str, receipt: dict[str, Any], tx: dict[str, Any] | None,
                    receipt_sha: str, tx_sha: str | None, body_sha: str | None,
                    receipt_path: str, tx_path: str | None, body_path: str | None) -> dict[str, Any]:
    logs = receipt.get("logs")
    if not isinstance(logs, list):
        logs = []
    def log_order(x: Any) -> tuple[int, str]:
        if isinstance(x, dict) and isinstance(x.get("logIndex"), str):
            try:
                return int(x["logIndex"], 16), x["logIndex"]
            except ValueError:
                pass
        return 2**256, str(x.get("logIndex", "")) if isinstance(x, dict) else ""
    ordered = sorted(logs, key=log_order)
    emitters = [norm(log.get("address")) if isinstance(log, dict) else None for log in ordered]
    freq = Counter(e for e in emitters if e is not None)
    repeated = [e for e, n in freq.items() if n > 1]
    adjacent = any(emitters[i] is not None and emitters[i] == emitters[i+1] for i in range(len(emitters)-1))
    separated = any(emitters[i] is not None and emitters[j] == emitters[i]
                    for i in range(len(emitters)) for j in range(i+2, len(emitters)))
    swap_count, nonstandard, transfers = 0, 0, []
    for log in ordered:
        if not isinstance(log, dict):
            nonstandard += 1
            continue
        topics = log.get("topics")
        topic0 = norm(topics[0]) if isinstance(topics, list) and topics else None
        v2 = topic0 == V2_SWAP_TOPIC and isinstance(topics, list) and len(topics) == 3 and isinstance(log.get("data"), str) and len(log["data"]) == 258
        v3 = topic0 == V3_SWAP_TOPIC and isinstance(topics, list) and len(topics) == 3 and isinstance(log.get("data"), str) and len(log["data"]) == 322
        if topic0 in SWAP_TOPICS and (v2 or v3):
            swap_count += 1
        elif topic0 == TRANSFER_TOPIC and isinstance(topics, list):
            frm = "0x" + topics[1][-40:].lower() if len(topics) > 1 and isinstance(topics[1], str) and len(topics[1]) >= 42 else None
            to = "0x" + topics[2][-40:].lower() if len(topics) > 2 and isinstance(topics[2], str) and len(topics[2]) >= 42 else None
            transfers.append({"logIndex": log.get("logIndex"), "emitter": norm(log.get("address")), "from": frm, "to": to})
        else:
            nonstandard += 1
    actor_path, switches = [], 0
    for transfer in transfers:
        for actor in (transfer["from"], transfer["to"]):
            if actor is not None:
                if actor_path and actor != actor_path[-1]:
                    switches += 1
                actor_path.append(actor)
    txhash = norm(receipt.get("transactionHash")) or norm((tx or {}).get("hash"))
    return {
        "chain": chain, "txHash": txhash, "tx_sha256": tx_sha or "UNKNOWN",
        "receipt_sha256": receipt_sha, "source_body_sha256": body_sha or "UNKNOWN",
        "tx_source": tx_path or "UNKNOWN", "receipt_source": receipt_path,
        "body_source": body_path or "UNKNOWN", "blockNumber": receipt.get("blockNumber", "UNKNOWN"),
        "transactionIndex": receipt.get("transactionIndex", "UNKNOWN"),
        "tx_from": norm((tx or {}).get("from")) or norm(receipt.get("from")) or "UNKNOWN",
        "tx_to": norm((tx or {}).get("to")) or norm(receipt.get("to")) or "UNKNOWN",
        "log_count": len(logs), "log_indices": [x.get("logIndex", "UNKNOWN") if isinstance(x, dict) else "UNKNOWN" for x in ordered],
        "emitter_sequence": emitters, "repeated_emitter": bool(repeated) if emitters else "UNKNOWN",
        "repeated_emitters": repeated, "adjacent_repeat_sequence": adjacent if emitters else "UNKNOWN",
        "separated_repeat_sequence": separated if emitters else "UNKNOWN",
        "supported_swap_count": swap_count, "unsupported_or_non_swap_event_count": nonstandard,
        "transfer_sequence": transfers, "transfer_actor_path": actor_path,
        "transfer_actor_switch_count": switches if transfers else "UNKNOWN",
        "token_metadata": "UNKNOWN", "swap_direction": "UNKNOWN", "real_pool_identity": "UNKNOWN",
        "economic_closure": "UNKNOWN_NOT_INFERRED_FROM_EMITTER_OR_TRANSFER",
    }


def run(root: Path = GEN, out: Path = OUT) -> list[dict[str, Any]]:
    sources = index_sources(root)
    rows = []
    for txh, src in sorted(sources.items(), key=lambda kv: (kv[1]["chain"], kv[0])):
        receipt_path: Path = src["receipt_path"]
        tx_path: Path | None = src["tx_path"]
        body_path: Path = src["body_path"]
        row = analyze_receipt(src["chain"], src["receipt"], src["tx"], src["receipt_sha"],
                              src["tx_sha"], src["receipt_body_sha"], str(receipt_path),
                              str(tx_path) if tx_path else None, str(body_path))
        if row["txHash"] != txh:
            raise ValueError(f"tx hash mismatch in authenticated receipt: {receipt_path}")
        row["original_receipt_body_source"] = str(src["receipt_body_path"])
        row["original_tx_body_source"] = str(src["tx_body_path"]) if src["tx_body_path"] else "UNKNOWN"
        row["original_tx_body_sha256"] = src["tx_body_sha"] or "UNKNOWN"
        rows.append(row)
    got = Counter(r["chain"] for r in rows)
    expected = {"conflux_espace": 39, "immutable_zkevm": 11, "morph": 5}
    if dict(got) != expected or len(rows) != 55:
        raise ValueError(f"per-chain candidate denominator mismatch: expected {expected}, got {dict(got)}")
    out.mkdir(parents=True, exist_ok=True)
    (out / "accepted_event_sequences.json").write_text(json.dumps(rows, indent=2, sort_keys=True) + "\n")
    fields = list(rows[0])
    with (out / "accepted_event_sequences.csv").open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fields); writer.writeheader()
        for row in rows:
            writer.writerow({k: json.dumps(v, separators=(",", ":")) if isinstance(v, (list, dict)) else v for k, v in row.items()})
    inputs: dict[str, dict[str, str]] = {}
    for chain, rel in LEDGERS.items():
        path = root / rel
        inputs[str(path)] = {"sha256": sha256(path.read_bytes()), "role": "frozen_request_ledger"}
        roster_path = root / ROSTERS[chain][0]
        inputs[str(roster_path)] = {"sha256": sha256(roster_path.read_bytes()), "role": "frozen_candidate_roster"}
    for row in rows:
        for key, role in (("receipt_source", "receipt_copy_or_body"), ("tx_source", "tx_copy_or_body"),
                          ("body_source", "original_rpc_receipt_body"),
                          ("original_receipt_body_source", "original_rpc_receipt_body"),
                          ("original_tx_body_source", "original_rpc_tx_body")):
            path = row[key]
            if path != "UNKNOWN" and path not in inputs:
                p = Path(path); inputs[path] = {"sha256": sha256(p.read_bytes()), "role": role}
    outputs = {name: sha256((out / name).read_bytes()) for name in ("accepted_event_sequences.json", "accepted_event_sequences.csv")}
    summary = {}
    for chain in sorted(expected):
        selected = [r for r in rows if r["chain"] == chain]
        summary[chain] = {
            "candidate_rows": len(selected), "receipt_log_total": sum(r["log_count"] for r in selected),
            "supported_swap_total": sum(r["supported_swap_count"] for r in selected),
            "unsupported_or_non_swap_total": sum(r["unsupported_or_non_swap_event_count"] for r in selected),
            "rows_with_repeated_emitter": sum(r["repeated_emitter"] is True for r in selected),
            "rows_with_adjacent_repeat": sum(r["adjacent_repeat_sequence"] is True for r in selected),
            "rows_with_separated_repeat": sum(r["separated_repeat_sequence"] is True for r in selected),
            "rows_with_transfer_observation": sum(bool(r["transfer_sequence"]) for r in selected),
            "transfer_actor_switch_total": sum(r["transfer_actor_switch_count"] for r in selected if isinstance(r["transfer_actor_switch_count"], int)),
        }
    manifest = {
        "scope": "offline replay; Conflux copied receipt/tx deep-equal original RPC result; Immutable/Morph original receipt RPC bodies SHA-bound to frozen ledgers",
        "candidate_count": len(rows), "counts_by_chain": dict(got), "expected_counts_by_chain": expected,
        "summary_by_chain": summary, "inputs": inputs, "outputs": outputs,
        "missing_or_unknown_evidence_counts": {
            "tx_source_missing": sum(r["tx_source"] == "UNKNOWN" for r in rows),
            "pool_identity_unknown": 55, "token_metadata_unknown": 55, "economic_closure_unverified": 55,
        },
        "interpretation": "log events and Transfer actor paths are per-transaction observations only; no cross-tx route, pool, protocol, bot, or net profitability inference",
    }
    (out / "provenance_manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    return rows


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, default=GEN)
    parser.add_argument("--out", type=Path, default=OUT)
    args = parser.parse_args()
    rows = run(args.root, args.out)
    print(json.dumps({"rows": len(rows), "by_chain": dict(Counter(r["chain"] for r in rows)),
                      "output": str(args.out), "economics": "UNKNOWN"}, sort_keys=True))


if __name__ == "__main__":
    main()
