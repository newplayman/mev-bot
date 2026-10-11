import hashlib
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools" / "onchain_research"))
from lh1_sample_audit import audit


def test_raw_sample_request_response_and_identity_bindings(tmp_path):
    summary_path, raw_path, out_path = (tmp_path / n for n in ("summary.json", "raw.jsonl", "audit.json"))
    transactions, rows = [], []
    for i in range(3):
        tx = "0x" + f"{i+1:02x}" * 32
        block_hash = "0x" + f"{i+8:02x}" * 32
        sender, recipient = "0x" + "11" * 20, "0x" + "22" * 20
        trace = {"type": "CALL", "from": sender, "to": recipient, "input": "0x", "value": "0x0"}
        receipt = {"transactionHash": tx, "blockHash": block_hash, "blockNumber": hex(100+i),
                   "transactionIndex": "0x1", "status": "0x1"}
        block = {"hash": block_hash, "number": hex(100+i), "transactions": [{"hash": "0x"+"33"*32}, {"hash": tx}]}
        transactions.append({"tx": tx, "source_block": 100+i, "source_txIndex": 1,
                             "verified_trace": True, "receipt_flows_verified": True,
                             "full_tx_identity_match": True, "block_hash": block_hash,
                             "usdg_net_flows": {recipient: "7"}, "erc20_net_flows_raw_by_token": {},
                             "receipt_gas_cost_native_wei": 5, "receipt_l1Fee_wei": None})
        expected = [("eth_getTransactionReceipt", [tx], receipt),
                    ("debug_traceTransaction", [tx, {"tracer": "callTracer"}], trace),
                    ("eth_getBlockByNumber", [hex(100+i), True], block)]
        for method, params, result in expected:
            response = {"jsonrpc": "2.0", "id": 1, "result": result}
            raw = json.dumps(response, separators=(",", ":"))
            request = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
            rows.append({"tx": tx, "request_result": {"method": method, "request_body": json.dumps(request),
                         "raw_response_body": raw, "response_sha256": hashlib.sha256(raw.encode()).hexdigest()}})
    summary_path.write_text(json.dumps({"transactions": transactions}))
    raw_path.write_text("".join(json.dumps(row) + "\n" for row in rows))
    result = audit(summary_path, raw_path, out_path)
    assert result["all_sample_pass"] is True
    assert all(row["sample_checks_passed"] == row["sample_check_count"] for row in result["samples"])
