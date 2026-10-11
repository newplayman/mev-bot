import hashlib
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools" / "onchain_research"))
from lh1_trace_sample import summarize


def bind_missing_request_evidence(rows, tx, block_number):
    for row in rows:
        item = row["request_result"]
        method = item["method"]
        if "raw_response_body" in item:
            continue
        if method == "eth_getTransactionReceipt":
            item["params"] = [tx]
        elif method == "eth_getBlockByNumber":
            item["params"] = [hex(block_number), True]
        request = {"jsonrpc": "2.0", "id": 1, "method": method, "params": item["params"]}
        item["request_body"] = json.dumps(request, separators=(",", ":"))
        response = item["response"]
        if "error" in response:
            payload = {"jsonrpc": "2.0", "id": 1, "error": response["error"]}
        else:
            payload = {"jsonrpc": "2.0", "id": 1, "result": response.get("result")}
        item["raw_response_body"] = json.dumps(payload, separators=(",", ":"))
        item["response_sha256"] = hashlib.sha256(item["raw_response_body"].encode()).hexdigest()
        item["response"] = payload
    return rows


@pytest.mark.parametrize("nested_calls,malformed_v4,wrong_v4_emitter", [(False, False, False), (True, False, False), (True, True, False), (True, False, True)])
def test_summary_verifies_geth_calltree_and_v4_abi(tmp_path, nested_calls, malformed_v4, wrong_v4_emitter):
    tx, bh = "0x" + "11" * 32, "0x" + "aa" * 32
    root = {"type": "CALL", "from": "0x" + "33" * 20, "to": "0x" + "22" * 20, "input": "0x12345678"}
    if nested_calls:
        root["calls"] = [{"type": "STATICCALL", "from": "0x" + "22" * 20, "to": "0x" + "44" * 20, "input": "0x"},
                         {"type": "DELEGATECALL", "from": "0x" + "22" * 20, "to": "0x" + "55" * 20, "input": "0x", "error": "execution reverted"}]
    raw = json.dumps({"jsonrpc": "2.0", "id": 1, "result": root}, separators=(",", ":"))
    req = {"jsonrpc": "2.0", "id": 1, "method": "debug_traceTransaction", "params": [tx, {"tracer": "callTracer", "tracerConfig": {"onlyTopCall": False}}]}
    def word(value):
        return f"{value % (1 << 256):064x}"
    words = [word((1 << 128) + 5 if malformed_v4 else 5), word(-7), word(1 << 96), word(123), word(-2), word(3000)]
    v4_log = {"address": "0x" + "66" * 20, "topics": ["0x40e9cecb9f5f1f1c5b9c97dec2917b7ee92e57ba5563708daca94dd84ad7112f", "0x" + "ab" * 32, "0x" + "0" * 24 + "33" * 20], "data": "0x" + "".join(words), "transactionHash": tx, "blockHash": bh, "blockNumber": "0xc", "transactionIndex": "0x0", "logIndex": "0x0", "removed": False}
    v4_log["address"] = "0x" + "77" * 20 if wrong_v4_emitter else "0x8366a39cc670b4001a1121b8f6a443a643e40951"
    transfer_log = {"address": "0x5fc5360d0400a0fd4f2af552add042d716f1d168", "topics": ["0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef", "0x" + "0" * 24 + "33" * 20, "0x" + "0" * 24 + "22" * 20], "data": "0x" + word(1234567), "transactionHash": tx, "blockHash": bh, "blockNumber": "0xc", "transactionIndex": "0x0", "logIndex": "0x1", "removed": False}
    v2_log = {"address": "0x59f95461e68e0c77605299791e1449f175165b54", "topics": ["0xd78ad95fa46c994b6551d0da85fc275fe613ce37657fb8d5e3d130840159d822", "0x" + "0" * 24 + "33" * 20, "0x" + "0" * 24 + "22" * 20], "data": "0x" + word(0) + word(3) + word(2) + word(0), "transactionHash": tx, "blockHash": bh, "blockNumber": "0xc", "transactionIndex": "0x0", "logIndex": "0x2", "removed": False}
    receipt = {"transactionHash": tx, "blockHash": bh, "blockNumber": "0xc", "transactionIndex": "0x0", "status": "0x1", "gasUsed": "0x2", "effectiveGasPrice": "0x3", "logs": [v4_log, transfer_log, v2_log]}
    block = {"number": "0xc", "hash": bh, "transactions": [{"hash": tx, "from": root["from"], "to": root["to"], "input": root["input"]}]}
    rows = [
        {"tx": tx, "request_result": {"method": "eth_getTransactionReceipt", "response": {"result": receipt}}},
        {"tx": tx, "request_result": {"method": "debug_traceTransaction", "params": req["params"], "request_body": json.dumps(req), "raw_response_body": raw, "response_sha256": hashlib.sha256(raw.encode()).hexdigest(), "response": json.loads(raw)}},
        {"tx": tx, "request_result": {"method": "eth_getBlockByNumber", "response": {"result": block}}},
    ]
    rows = bind_missing_request_evidence(rows, tx, 12)
    paths = [tmp_path / n for n in ("trace.jsonl", "state.jsonl", "events.json", "receipts.json", "summary.json")]
    paths[0].write_text("".join(json.dumps(x) + "\n" for x in rows)); paths[1].write_text("")
    paths[2].write_text(json.dumps([{"tx": tx, "B": 12, "txIndex": 0}]))
    paths[3].write_text(json.dumps([{"tx": tx, "B": 12, "usdg_net_all": {"0x" + "33" * 20: "-1.234567", "0x" + "22" * 20: "1.234567", "0x" + "77" * 20: "0.000001"}}]))
    summarize(*[paths[i] for i in (0, 1, 2, 3, 4)])
    result = json.loads(paths[4].read_text())
    assert result["callTracer_results"] == 1
    assert result["transactions"][0]["tx_index_membership_match"]
    if malformed_v4 or wrong_v4_emitter:
        assert result["verified_trace_count"] == 0
        expected_error = "malformed V4 Swap ABI" if wrong_v4_emitter else "malformed V4 Swap signed extension or uint bounds"
        assert result["transactions"][0]["log_errors"] == [expected_error]
        assert result["transactions"][0]["v4_swap_events_fresh_receipt"] == []
        assert result["transactions"][0]["usdg_net_flows"] == {}
    else:
        assert result["verified_trace_count"] == 1
        assert len(result["transactions"][0]["v4_swap_events_fresh_receipt"]) == 1
        assert result["transactions"][0]["usdg_net_flows"]["0x" + "22" * 20] == "1234567"
        assert result["transactions"][0]["q3_usdg_flow_delta_vs_fresh_receipt"]["0x" + "77" * 20] == "-1"
        assert result["transactions"][0]["v2_swap_events_fresh_receipt"][0]["amount1In"] == 3
        if nested_calls:
            assert result["transactions"][0]["calls"][-1]["error"] == "execution reverted"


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
    rows = bind_missing_request_evidence(rows, tx, 12)
    paths = [tmp_path / n for n in ("trace.jsonl", "state.jsonl", "events.json", "receipts.json", "summary.json")]
    paths[0].write_text("".join(json.dumps(x) + "\n" for x in rows)); paths[1].write_text("")
    paths[2].write_text(json.dumps([{"tx": tx, "B": 12, "txIndex": 0}]))
    paths[3].write_text(json.dumps([{"tx": tx, "B": 12, "usdg_net_all": {}}]))
    summarize(paths[0], paths[1], paths[2], paths[3], paths[4])
    result = json.loads(paths[4].read_text())
    assert result["verified_trace_count"] == 0
    assert result["transactions"][0]["log_errors"] == ["log identity mismatch"]
    assert not result["transactions"][0]["erc20_net_flows_raw_by_token"]


@pytest.mark.parametrize("receipt_status,trace_result,trace_response_error,wrong_trace_hash,wrong_tracer,bad_response_sha,wrong_response_id,bad_receipt_index,missing_trace_params,duplicate_kind", [
    ("0x0", {"type": "CALL", "from": "0x" + "33" * 20, "to": "0x" + "22" * 20, "input": "0x"}, False, False, False, False, False, False, False, "none"),  # reverted transaction
    ("0x1", {"arbitrary": "nonempty"}, False, False, False, False, False, False, False, "none"),  # not callTracer structure
    ("0x1", {"type": "CALL", "from": "0x" + "33" * 20, "to": "0x" + "22" * 20, "input": "0x"}, True, False, False, False, False, False, False, "none"),
    ("0x1", {"type": "CALL", "from": "0x" + "33" * 20, "to": "0x" + "22" * 20, "input": "0x"}, False, True, False, False, False, False, False, "none"),
    ("0x1", {"type": "CALL", "from": "0x" + "33" * 20, "to": "0x" + "22" * 20, "input": "0x"}, False, False, True, False, False, False, False, "none"),
    ("0x1", {"type": "CALL", "from": "0x" + "33" * 20, "to": "0x" + "22" * 20, "input": "0x"}, False, False, False, True, False, False, False, "none"),
    ("0x1", {"type": "CALL", "from": "0x" + "33" * 20, "to": "0x" + "22" * 20, "input": "0x"}, False, False, False, False, True, False, False, "none"),
    ("0x1", {"type": "CALL", "from": "0x" + "33" * 20, "to": "0x" + "22" * 20, "input": "0x"}, False, False, False, False, False, True, False, "none"),
    ("0x1", {"type": "CALL", "from": "0x" + "33" * 20, "to": "0x" + "22" * 20, "input": "0x"}, False, False, False, False, False, False, True, "none"),
    ("0x1", {"type": "CALL", "from": "0x" + "33" * 20, "to": "0x" + "22" * 20, "input": "0x"}, False, False, False, False, False, False, False, "receipt"),
    ("0x1", {"type": "CALL", "from": "0x" + "33" * 20, "to": "0x" + "22" * 20, "input": "0x"}, False, False, False, False, False, False, False, "source"),
])
def test_summary_rejects_bad_status_trace_binding_hash_and_duplicates(tmp_path, receipt_status, trace_result, trace_response_error, wrong_trace_hash, wrong_tracer, bad_response_sha, wrong_response_id, bad_receipt_index, missing_trace_params, duplicate_kind):
    tx, bh = "0x" + "11" * 32, "0x" + "aa" * 32
    reqhash = "0x" + "44" * 32 if wrong_trace_hash else tx
    tracer = "4byteTracer" if wrong_tracer else "callTracer"
    req = {"jsonrpc": "2.0", "id": 1, "method": "debug_traceTransaction", "params": [reqhash, {"tracer": tracer}]}
    response = {"jsonrpc": "2.0", "id": 1, "result": trace_result}
    if wrong_response_id:
        response["id"] = 2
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
    rows = bind_missing_request_evidence(rows, tx, 12)
    if bad_receipt_index:
        rows[0]["request_result"]["response"]["result"]["transactionIndex"] = "not-hex"
    if missing_trace_params:
        del rows[1]["request_result"]["params"]
    if bad_response_sha:
        rows[1]["request_result"]["response_sha256"] = "0" * 64
    paths = [tmp_path / n for n in ("trace.jsonl", "state.jsonl", "events.json", "receipts.json", "summary.json")]
    paths[0].write_text("".join(json.dumps(x) + "\n" for x in rows)); paths[1].write_text("")
    event_rows = [{"tx": tx, "B": 12, "txIndex": 0}]
    receipt_rows = [{"tx": tx, "B": 12, "usdg_net_all": {}}]
    if duplicate_kind == "source":
        event_rows.append({"tx": tx, "B": 12, "txIndex": 1})
    if duplicate_kind == "receipt":
        receipt_rows.append({"tx": tx, "B": 13, "usdg_net_all": {}})
    paths[2].write_text(json.dumps(event_rows))
    paths[3].write_text(json.dumps(receipt_rows))
    summarize(paths[0], paths[1], paths[2], paths[3], paths[4])
    result = json.loads(paths[4].read_text())
    assert result["verified_trace_count"] == 0
    assert result["callTracer_results"] == int((duplicate_kind in ("receipt", "source") or bad_receipt_index or receipt_status == "0x0")
                                                and not trace_response_error and not wrong_trace_hash and not wrong_tracer and not bad_response_sha and not wrong_response_id and not missing_trace_params)
    if duplicate_kind == "receipt":
        assert result["duplicate_receipt_conflict_count"] == 1
    if duplicate_kind == "source":
        assert result["source_identity_conflict_count"] == 1
