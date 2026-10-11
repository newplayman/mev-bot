import hashlib
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools" / "onchain_research"))
from lh1_trace_sample import summarize


def test_summary_verifies_bound_success_and_exact_flow(tmp_path):
    tx, bh = "0x" + "11" * 32, "0x" + "aa" * 32
    root = {"type": "CALL", "from": "0x" + "33" * 20, "to": "0x" + "22" * 20, "input": "0x12345678", "calls": []}
    raw = json.dumps({"jsonrpc": "2.0", "id": 1, "result": root}, separators=(",", ":"))
    req = {"jsonrpc": "2.0", "id": 1, "method": "debug_traceTransaction", "params": [tx, {"tracer": "callTracer", "tracerConfig": {"onlyTopCall": False}}]}
    receipt = {"transactionHash": tx, "blockHash": bh, "blockNumber": "0xc", "transactionIndex": "0x0", "status": "0x1", "gasUsed": "0x2", "effectiveGasPrice": "0x3", "logs": []}
    block = {"number": "0xc", "hash": bh, "transactions": [{"hash": tx, "from": root["from"], "to": root["to"], "input": root["input"]}]}
    rows = [
        {"tx": tx, "request_result": {"method": "eth_getTransactionReceipt", "response": {"result": receipt}}},
        {"tx": tx, "request_result": {"method": "debug_traceTransaction", "params": req["params"], "request_body": json.dumps(req), "raw_response_body": raw, "response_sha256": hashlib.sha256(raw.encode()).hexdigest(), "response": json.loads(raw)}},
        {"tx": tx, "request_result": {"method": "eth_getBlockByNumber", "response": {"result": block}}},
    ]
    paths = [tmp_path / n for n in ("trace.jsonl", "state.jsonl", "events.json", "receipts.json", "summary.json")]
    paths[0].write_text("".join(json.dumps(x) + "\n" for x in rows)); paths[1].write_text("")
    paths[2].write_text(json.dumps([{"tx": tx, "B": 12, "txIndex": 0}]))
    paths[3].write_text(json.dumps([{"tx": tx, "B": 12, "usdg_net_all": {}}]))
    summarize(*[paths[i] for i in (0, 1, 2, 3, 4)])
    result = json.loads(paths[4].read_text())
    assert result["verified_trace_count"] == 1
    assert result["callTracer_results"] == 1
    assert result["transactions"][0]["tx_index_membership_match"]


def test_summary_excludes_wrong_log_identity_from_flows(tmp_path):
    tx, bh = "0x" + "11" * 32, "0x" + "aa" * 32
    sender, receiver = "0x" + "33" * 20, "0x" + "22" * 20
    root = {"type": "CALL", "from": sender, "to": receiver, "input": "0x", "calls": []}
    req = {"jsonrpc": "2.0", "id": 1, "method": "debug_traceTransaction", "params": [tx, {"tracer": "callTracer"}]}
    trace_response = {"jsonrpc": "2.0", "id": 1, "result": root}
    raw = json.dumps(trace_response, separators=(",", ":"))
    log = {"address": "0x" + "55" * 20, "topics": ["0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef", "0x" + "0" * 24 + "33" * 20, "0x" + "0" * 24 + "22" * 20], "data": "0x" + (1234567).to_bytes(32, "big").hex(), "transactionHash": "0x" + "99" * 32, "blockHash": bh, "blockNumber": "0xc", "transactionIndex": "0x0", "logIndex": "0x0", "removed": False}
    receipt = {"transactionHash": tx, "blockHash": bh, "blockNumber": "0xc", "transactionIndex": "0x0", "status": "0x1", "logs": [log]}
    block = {"number": "0xc", "hash": bh, "transactions": [{"hash": tx, "from": sender, "to": receiver, "input": "0x"}]}
    rows = [
        {"tx": tx, "request_result": {"method": "eth_getTransactionReceipt", "response": {"result": receipt}}},
        {"tx": tx, "request_result": {"method": "debug_traceTransaction", "params": req["params"], "request_body": json.dumps(req), "raw_response_body": raw, "response_sha256": hashlib.sha256(raw.encode()).hexdigest(), "response": trace_response}},
        {"tx": tx, "request_result": {"method": "eth_getBlockByNumber", "response": {"result": block}}},
    ]
    paths = [tmp_path / n for n in ("trace.jsonl", "state.jsonl", "events.json", "receipts.json", "summary.json")]
    paths[0].write_text("".join(json.dumps(x) + "\n" for x in rows)); paths[1].write_text("")
    paths[2].write_text(json.dumps([{"tx": tx, "B": 12, "txIndex": 0}]))
    paths[3].write_text(json.dumps([{"tx": tx, "B": 12, "usdg_net_all": {}}]))
    summarize(paths[0], paths[1], paths[2], paths[3], paths[4])
    result = json.loads(paths[4].read_text())
    assert result["verified_trace_count"] == 0
    assert result["transactions"][0]["log_errors"] == ["log identity mismatch"]
    assert not result["transactions"][0]["erc20_net_flows_raw_by_token"]


@pytest.mark.parametrize("receipt_status,trace_result,trace_response_error,wrong_trace_hash", [
    ("0x0", {"type": "CALL"}, False, False),  # reverted transaction
    ("0x1", {"arbitrary": "nonempty"}, False, False),  # not callTracer structure
    ("0x1", {"type": "CALL", "from": "0x" + "33" * 20, "to": "0x" + "22" * 20, "input": "0x", "calls": []}, True, False),
    ("0x1", {"type": "CALL", "from": "0x" + "33" * 20, "to": "0x" + "22" * 20, "input": "0x", "calls": []}, False, True),
])
def test_summary_rejects_reverted_malformed_error_and_wrong_request(tmp_path, receipt_status, trace_result, trace_response_error, wrong_trace_hash):
    tx, bh = "0x" + "11" * 32, "0x" + "aa" * 32
    reqhash = "0x" + "44" * 32 if wrong_trace_hash else tx
    req = {"jsonrpc": "2.0", "id": 1, "method": "debug_traceTransaction", "params": [reqhash, {"tracer": "callTracer"}]}
    response = {"jsonrpc": "2.0", "id": 1, "result": trace_result}
    if trace_response_error:
        response = {"jsonrpc": "2.0", "id": 1, "error": {"code": -1, "message": "trace failed"}}
    raw = json.dumps(response, separators=(",", ":"))
    receipt = {"transactionHash": tx, "blockHash": bh, "blockNumber": "0xc", "transactionIndex": "0x0", "status": receipt_status, "logs": []}
    block = {"number": "0xc", "hash": bh, "transactions": [{"hash": tx}]}
    rows = [
        {"tx": tx, "request_result": {"method": "eth_getTransactionReceipt", "response": {"result": receipt}}},
        {"tx": tx, "request_result": {"method": "debug_traceTransaction", "params": req["params"], "request_body": json.dumps(req), "raw_response_body": raw, "response_sha256": hashlib.sha256(raw.encode()).hexdigest(), "response": response}},
        {"tx": tx, "request_result": {"method": "eth_getBlockByNumber", "response": {"result": block}}},
    ]
    paths = [tmp_path / n for n in ("trace.jsonl", "state.jsonl", "events.json", "receipts.json", "summary.json")]
    paths[0].write_text("".join(json.dumps(x) + "\n" for x in rows)); paths[1].write_text("")
    paths[2].write_text(json.dumps([{"tx": tx, "B": 12, "txIndex": 0}]))
    paths[3].write_text(json.dumps([{"tx": tx, "B": 12, "usdg_net_all": {}}]))
    summarize(paths[0], paths[1], paths[2], paths[3], paths[4])
    result = json.loads(paths[4].read_text())
    assert result["verified_trace_count"] == 0
    assert result["callTracer_results"] == 0
