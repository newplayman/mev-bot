#!/usr/bin/env python3
"""Join Rust replay output onto the frozen 300-row manifest without dropping UNKNOWN rows."""
import json
from pathlib import Path

DATA = Path("/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g022")
MANIFEST = DATA / "sample_300_manifest.json"
ENGINE = DATA / "rust_replay_output.json"
JOURNAL = DATA / "cu_journal.jsonl"
MAPPING = DATA / "rpc_request_response_map.jsonl"
OUTPUT = DATA / "g022_replay_table.jsonl"


def main() -> None:
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    engine_rows = json.loads(ENGINE.read_text(encoding="utf-8")) if ENGINE.exists() else []
    by_hash = {row["tx_hash"].lower(): row for row in engine_rows}
    if len(by_hash) != len(engine_rows):
        raise ValueError("duplicate tx hash in Rust replay output")

    digest_to_request = {}
    for line in MAPPING.read_text(encoding="utf-8").splitlines():
        mapping = json.loads(line)
        digest = mapping.get("request_sha256")
        params = mapping.get("params")
        if digest and params and mapping.get("method") in ("eth_call", "eth_getStorageAt"):
            try:
                block = int(params[-1], 16)
            except (TypeError, ValueError):
                continue
            digest_to_request[digest] = (mapping["method"], block)

    rpc_by_block = {}
    unmapped_request_hashes = set()
    for line in JOURNAL.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        journal_row = json.loads(line)
        digest = journal_row.get("req_digest")
        link = digest_to_request.get(digest)
        if link is None:
            if digest:
                unmapped_request_hashes.add(digest)
            continue
        method, block = link
        stats = rpc_by_block.setdefault(block, {"calls": 0, "cu": 0, "methods": {}})
        stats["calls"] += 1
        stats["cu"] += int(journal_row.get("cu_cost", 0))
        stats["methods"][method] = stats["methods"].get(method, 0) + 1

    rows = []
    for tx in manifest["samples"]:
        row = by_hash.get(tx["tx_hash"].lower())
        if row is None:
            row = {
                "tx_hash": tx["tx_hash"],
                "segment": tx["segment"],
                "settle_block": tx["block_number"],
                "qb": tx["block_number"] - 1,
                "trigger_evidence": "UNKNOWN_NOT_COLLECTED",
                "pools": tx["pools"],
                "tokens": tx["tokens"],
                "cycles_enumerated": None,
                "discovery_status": "UNKNOWN",
                "state_status": "UNKNOWN_NOT_COLLECTED",
                "quote_ok": False,
                "quote_reason": "UNKNOWN_NOT_COLLECTED",
                "our_optimal_size": None,
                "our_gross_raw": None,
                "our_gross_unit_status": "UNKNOWN",
                "our_gross_is_pos": False,
                "our_gas_status": "UNMODELED",
                "our_net_status": "UNKNOWN_NO_TRACE_OR_RECEIPT",
                "token_semantics_status": "UNKNOWN_DECIMALS_PRICE_TRANSFER_TAX",
                "opponent_gross_usd": tx.get("confirmed_gross_usd"),
                "opponent_gross_status": "INHERITED_ESTIMATE" if tx.get("confirmed_gross_usd") is not None else "UNKNOWN_MISSING_SOURCE_VALUE",
                "opponent_gas_usd": tx.get("gas_usd"),
                "opponent_net_usd": tx.get("net_usd"),
                "opponent_net_status": "INHERITED_ESTIMATE" if tx.get("net_usd") is not None else "UNKNOWN_MISSING_SOURCE_VALUE",
                "opponent_actual_net_usd": None,
                "opponent_actual_net_status": "UNKNOWN_NO_PER_TX_RECEIPT_PRICE_EXIT",
                "state_response_shas": [],
            }
        rpc = rpc_by_block.get(tx["block_number"] - 1, {"calls": 0, "cu": 0, "methods": {}})
        row["rpc_call_count_mapped"] = rpc["calls"]
        row["rpc_cu_mapped"] = rpc["cu"]
        row["rpc_method_counts_mapped"] = rpc["methods"]
        row["rpc_accounting_status"] = "PARTIAL_REQUEST_RESPONSE_LINKS" if unmapped_request_hashes else "LINKED"
        rows.append(row)

    with OUTPUT.open("w", encoding="utf-8") as f:
        for row in rows:
            f.write(json.dumps(row, separators=(",", ":"), ensure_ascii=False) + "\n")
    print(f"rows={len(rows)} engine_rows={len(by_hash)} unknown_not_collected={sum(r['state_status']=='UNKNOWN_NOT_COLLECTED' for r in rows)} unmapped_request_hashes={len(unmapped_request_hashes)}")
    print(f"output={OUTPUT}")


if __name__ == "__main__":
    main()
