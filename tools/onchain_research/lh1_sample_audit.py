#!/usr/bin/env python3
"""Audit raw request/response identity for the first three verified source txs."""
import argparse
import hashlib
import json
from pathlib import Path


METHODS = ("eth_getTransactionReceipt", "debug_traceTransaction", "eth_getBlockByNumber")


def audit(summary_path: Path, raw_path: Path, output_path: Path, limit: int = 3):
    summary = json.loads(summary_path.read_text())
    samples = [row for row in summary["transactions"]
               if row.get("verified_trace") and row.get("receipt_flows_verified")][:limit]
    wanted = {row["tx"].lower(): row for row in samples}
    evidence = {tx: {} for tx in wanted}
    with raw_path.open() as stream:
        for line in stream:
            row = json.loads(line)
            tx = str(row.get("tx", "")).lower()
            if tx not in wanted:
                continue
            item = row.get("request_result", {})
            method = item.get("method")
            if method not in METHODS or method in evidence[tx]:
                continue
            raw = item.get("raw_response_body", "").encode()
            request = json.loads(item.get("request_body", "{}"))
            response = json.loads(raw)
            params = request.get("params", [])
            source = wanted[tx]
            bound = request.get("method") == method
            result = response.get("result")
            record = {
                "request_bound": False,
                "response_sha_ok": hashlib.sha256(raw).hexdigest() == item.get("response_sha256"),
                "response_id_match": request.get("id") == response.get("id"),
                "response_error": "error" in response,
                "raw_response_sha256": hashlib.sha256(raw).hexdigest(),
            }
            if method == "eth_getTransactionReceipt":
                bound = bound and len(params) == 1 and params[0].lower() == tx
                record["request_bound"] = bound
                if isinstance(result, dict):
                    record.update(
                        receipt_tx_hash_match=result.get("transactionHash", "").lower() == tx,
                        receipt_block_number_match=int(result.get("blockNumber", "0x0"), 16) == source["source_block"],
                        receipt_status_success=result.get("status") == "0x1",
                        receipt_tx_index_match=int(result.get("transactionIndex", "0x0"), 16) == source["source_txIndex"],
                        receipt_block_hash=result.get("blockHash"))
            elif method == "debug_traceTransaction":
                bound = (bound and len(params) == 2 and isinstance(params[0], str)
                         and params[0].lower() == tx and isinstance(params[1], dict)
                         and params[1].get("tracer") == "callTracer")
                record["request_bound"] = bound
                record["calltracer_result_root"] = isinstance(result, dict) and result.get("type") == "CALL"
                record["calltracer_root_keys"] = sorted(result) if isinstance(result, dict) else []
            else:
                bound = (bound and len(params) == 2 and params == [hex(source["source_block"]), True])
                record["request_bound"] = bound
                if isinstance(result, dict):
                    txs = result.get("transactions", [])
                    index = source["source_txIndex"]
                    block_tx = txs[index] if index < len(txs) else None
                    hash_at_index = (block_tx.get("hash", "").lower() if isinstance(block_tx, dict)
                                     else str(block_tx).lower() if block_tx is not None else "")
                    record.update(
                        block_number_match=int(result.get("number", "0x0"), 16) == source["source_block"],
                        block_hash=result.get("hash"),
                        block_tx_index_hash_match=hash_at_index == tx,
                        block_receipt_hash_match=result.get("hash") == source.get("block_hash"))
            evidence[tx][method] = record

    rows = []
    for tx, methods in evidence.items():
        source = wanted[tx]
        checks = []
        for method in METHODS:
            entry = methods.get(method, {})
            checks.extend(entry.get(key) is True for key in ("request_bound", "response_sha_ok", "response_id_match"))
            checks.append(entry.get("response_error") is False)
            if method == "eth_getTransactionReceipt":
                checks.extend(entry.get(key) is True for key in ("receipt_tx_hash_match", "receipt_block_number_match",
                                                                  "receipt_status_success", "receipt_tx_index_match"))
            elif method == "debug_traceTransaction":
                checks.append(entry.get("calltracer_result_root") is True)
            else:
                checks.extend(entry.get(key) is True for key in ("block_number_match", "block_tx_index_hash_match",
                                                                  "block_receipt_hash_match"))
        receipt = methods.get("eth_getTransactionReceipt", {})
        block = methods.get("eth_getBlockByNumber", {})
        checks.append(receipt.get("receipt_block_hash") == block.get("block_hash")
                      and isinstance(block.get("block_hash"), str))
        rows.append({
            "tx": tx,
            "source_block": source["source_block"],
            "source_tx_index": source["source_txIndex"],
            "summary_verified_trace": bool(source.get("verified_trace")),
            "summary_full_tx_identity_match": bool(source.get("full_tx_identity_match")),
            "sample_checks_passed": sum(checks),
            "sample_check_count": len(checks),
            "sample_pass": bool(checks) and all(checks) and set(methods) == set(METHODS),
            "methods": methods,
            "usdg_net_flows_raw": source.get("usdg_net_flows", {}),
            "erc20_net_flows_raw_by_token": source.get("erc20_net_flows_raw_by_token", {}),
            "gas_cost_native_wei": source.get("receipt_gas_cost_native_wei"),
            "l1_fee_wei": source.get("receipt_l1Fee_wei"),
        })
    output = {"sample_count": len(rows), "all_sample_pass": len(rows) == limit and all(r["sample_pass"] for r in rows),
              "samples": rows}
    output_path.write_text(json.dumps(output, sort_keys=True, indent=2) + "\n")
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--summary", type=Path, required=True)
    parser.add_argument("--raw-ledger", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    result = audit(args.summary, args.raw_ledger, args.out)
    print(json.dumps({"sample_count": result["sample_count"], "all_sample_pass": result["all_sample_pass"],
                      "sample_passes": sum(row["sample_pass"] for row in result["samples"])}, sort_keys=True))
    return 0 if result["all_sample_pass"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
