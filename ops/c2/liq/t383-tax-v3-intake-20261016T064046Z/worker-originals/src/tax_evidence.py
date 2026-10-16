"""Offline parsers and invariants for the T377 historical swap evidence."""

from __future__ import annotations

import copy
import hashlib
import json
import os
from collections import Counter, defaultdict
from typing import Any

EXECUTOR = "0xfa63e26dcd9524fe7b55ff69b9bf13934f919abe"
OWNER = "0xb9848821eeffeec00f0ca06ec3155f6f2b9fa91a"
LENDER = "0x9d53d5e3bd5e8d4cbfa6db1ca238aea02e651010"
RUNTIME_SHA256 = "adc63869382c378d3d5447e3dd17919e9b4d4e6406a8a23baad47d6ceb96e8d4"
TRANSFER_TOPIC = "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef"
ARB_EXECUTED_TOPIC = "0x29ecd370c31bea9e45d7c195e68872be4fbd1af1cffa443f665ef0c3c1ea4fbb"
SUCCESS_SEQUENCES = ((12, 13), (19, 20))
ALL_SEQUENCES = (12, 13, 19, 20, 26, 27)


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def read_json(path: str) -> tuple[bytes, Any]:
    raw = open(path, "rb").read()
    return raw, json.loads(raw)


def hex_int(value: Any) -> int:
    if not isinstance(value, str) or not value.startswith("0x"):
        raise ValueError("hex quantity unavailable")
    return int(value, 16)


def decode_address_word(word: str) -> str:
    return "0x" + word[-40:].lower()


def balance_calldata(holder: str) -> str:
    return "0x70a08231" + holder.lower().removeprefix("0x").rjust(64, "0")


def decode_balance(return_data: Any) -> int | None:
    if not isinstance(return_data, str) or len(return_data) != 66 or not return_data.startswith("0x"):
        return None
    try:
        return int(return_data, 16)
    except ValueError:
        return None


def load_raw_pairs(raw_request_dir: str, raw_response_dir: str) -> dict[int, dict[str, Any]]:
    requests: dict[int, tuple[str, bytes, dict[str, Any]]] = {}
    responses: dict[int, tuple[str, bytes, dict[str, Any]]] = {}
    for directory, output, prefix in ((raw_request_dir, requests, "req_"), (raw_response_dir, responses, "resp_")):
        for name in sorted(os.listdir(directory)):
            if not name.startswith(prefix) or not name.endswith(".json"):
                continue
            path = os.path.join(directory, name)
            raw, payload = read_json(path)
            if not isinstance(payload, dict) or not isinstance(payload.get("id"), int):
                raise ValueError("raw JSON-RPC object or integer id missing")
            output[payload["id"]] = (path, raw, payload)
    if len(requests) != 27 or len(responses) != 27 or set(requests) != set(responses):
        raise ValueError("historical request/response cardinality differs from 27")
    pairs: dict[int, dict[str, Any]] = {}
    for request_id in sorted(requests):
        qpath, qraw, q = requests[request_id]
        spath, sraw, s = responses[request_id]
        pairs[request_id] = {
            "request_path": qpath, "request_bytes": qraw, "request": q,
            "response_path": spath, "response_bytes": sraw, "response": s,
            "request_sha256": sha256(qraw), "response_sha256": sha256(sraw),
            "id_match": q["id"] == s.get("id"),
        }
    return pairs


def verify_old_ledger(pairs: dict[int, dict[str, Any]], ledger_path: str) -> dict[str, Any]:
    rows = [json.loads(line) for line in open(ledger_path, "rb") if line.strip()]
    matches = []
    for index, row in enumerate(rows):
        request_id = index + 1
        pair = pairs.get(request_id, {})
        matches.append(
            row.get("seq") == request_id
            and row.get("req_sha256") == pair.get("request_sha256")
            and row.get("resp_sha256") == pair.get("response_sha256")
        )
    return {"ledger_rows": len(rows), "pairs": len(pairs), "hash_rows_match": len(matches) == 27 and all(matches)}


def transfer_events(simulation: dict[str, Any]) -> list[dict[str, Any]]:
    blocks = simulation.get("result")
    if not isinstance(blocks, list) or len(blocks) != 1:
        return []
    calls = blocks[0].get("calls")
    if not isinstance(calls, list):
        return []
    tx_index = next((i for i, call in enumerate(calls) if call.get("status") in ("0x0", "0x1") and call.get("logs")), None)
    if tx_index is None:
        return []
    result: list[dict[str, Any]] = []
    for log_index, log in enumerate(calls[tx_index].get("logs") or []):
        topics = log.get("topics") or []
        data = log.get("data")
        if len(topics) == 3 and str(topics[0]).lower() == TRANSFER_TOPIC and isinstance(data, str) and len(data) == 66:
            result.append({
                "token": str(log.get("address", "")).lower(),
                "from": decode_address_word(topics[1]),
                "to": decode_address_word(topics[2]),
                "amount": int(data, 16), "log_index": log_index,
            })
    return result


def trace_transfer_calls(trace: dict[str, Any]) -> list[dict[str, Any]]:
    root = trace.get("result")
    found: list[dict[str, Any]] = []

    def walk(node: Any) -> None:
        if not isinstance(node, dict):
            return
        call_type = str(node.get("type", node.get("callType", ""))).upper()
        data = node.get("input", node.get("data", ""))
        if call_type != "DELEGATECALL" and isinstance(data, str):
            selector = data[:10].lower()
            body = data[10:]
            if selector == "0xa9059cbb" and len(body) >= 128:
                found.append({
                    "token": str(node.get("to", "")).lower(),
                    "from": str(node.get("from", "")).lower(),
                    "to": decode_address_word(body[:64]),
                    "amount": int(body[64:128], 16), "frame_type": call_type,
                })
            elif selector == "0x23b872dd" and len(body) >= 192:
                found.append({
                    "token": str(node.get("to", "")).lower(),
                    "from": decode_address_word(body[:64]),
                    "to": decode_address_word(body[64:128]),
                    "amount": int(body[128:192], 16), "frame_type": call_type,
                })
        for child in node.get("calls") or []:
            walk(child)

    walk(root)
    return found


def event_signature(simulation: dict[str, Any]) -> list[dict[str, Any]]:
    blocks = simulation.get("result")
    if not isinstance(blocks, list) or len(blocks) != 1:
        return []
    calls = blocks[0].get("calls") or []
    tx_call = next((call for call in calls if call.get("logs")), None)
    if tx_call is None:
        return []
    rows = []
    for log in tx_call.get("logs") or []:
        topics = log.get("topics") or []
        data = log.get("data", "")
        if topics and str(topics[0]).lower() == ARB_EXECUTED_TOPIC:
            words = [data[i:i + 64] for i in range(2, len(data), 64)] if isinstance(data, str) else []
            rows.append({
                "emitter": str(log.get("address", "")).lower(),
                "topic0": str(topics[0]).lower(),
                "data_bytes": (len(data) - 2) // 2 if isinstance(data, str) and data.startswith("0x") else None,
                "leg_count": int(words[0], 16) if len(words) == 3 and all(len(x) == 64 for x in words) else None,
                "amount_in": int(words[1], 16) if len(words) == 3 and all(len(x) == 64 for x in words) else None,
                "profit": int(words[2], 16) if len(words) == 3 and all(len(x) == 64 for x in words) else None,
            })
    return rows


def balance_observations(request: dict[str, Any], response: dict[str, Any]) -> dict[tuple[str, str], dict[str, int | None]]:
    try:
        group = request["params"][0]["blockStateCalls"][0]
        calls = group["calls"]
        result_calls = response["result"][0]["calls"]
        tx_index = next(i for i, call in enumerate(calls) if call.get("to", "").lower() == EXECUTOR and call.get("data", "")[:10].lower() != "0x70a08231")
    except (KeyError, TypeError, IndexError, StopIteration):
        return {}
    values: dict[tuple[str, str], dict[str, int | None]] = {}
    for index, call in enumerate(calls):
        if call.get("data", "")[:10].lower() != "0x70a08231":
            continue
        token = str(call.get("to", "")).lower()
        holder = decode_address_word(call["data"][-64:])
        try:
            output_call = result_calls[index]
            value = decode_balance(output_call.get("returnData")) if output_call.get("status") == "0x1" else None
        except (IndexError, TypeError):
            value = None
        phase = "before" if index < tx_index else "after"
        values.setdefault((token, holder), {})[phase] = value
    return values


def augment_balance_params(params: list[Any], extra_holders: tuple[str, ...] = (LENDER, OWNER)) -> tuple[list[Any], dict[str, Any]]:
    amended = copy.deepcopy(params)
    group = amended[0]["blockStateCalls"][0]
    calls = group["calls"]
    tx_index = next(i for i, call in enumerate(calls) if call.get("to", "").lower() == EXECUTOR and call.get("data", "")[:10].lower() != "0x70a08231")
    before = calls[:tx_index]
    after = calls[tx_index + 1:]
    templates: dict[str, dict[str, Any]] = {}
    for call in before:
        if call.get("data", "")[:10].lower() == "0x70a08231":
            templates.setdefault(str(call.get("to", "")).lower(), call)
    tokens = sorted(templates)
    if len(tokens) != 2:
        raise ValueError("historical transaction does not expose exactly two observed tokens")
    new_before: list[dict[str, Any]] = []
    new_after: list[dict[str, Any]] = []
    for holder in extra_holders:
        for token in tokens:
            template = copy.deepcopy(templates[token])
            template["data"] = balance_calldata(holder)
            new_before.append(template)
            new_after.append(copy.deepcopy(template))
    group["calls"] = before + new_before + calls[tx_index:] + new_after
    return amended, {
        "original_call_count": len(calls), "amended_call_count": len(group["calls"]),
        "original_swap_index": tx_index, "amended_swap_index": tx_index + len(new_before),
        "extra_holders": list(extra_holders), "tokens": tokens,
        "preserved_prefix": group["calls"][:tx_index] == before,
        "preserved_transaction": group["calls"][tx_index + len(new_before)] == calls[tx_index],
        "preserved_suffix": group["calls"][tx_index + len(new_before) + 1:tx_index + len(new_before) + 1 + len(after)] == after,
        "state_overrides_preserved": group.get("stateOverrides") == params[0]["blockStateCalls"][0].get("stateOverrides"),
        "parent_tag_preserved": amended[1] == params[1],
    }


def validate_overrides(sim_request: dict[str, Any], trace_request: dict[str, Any]) -> dict[str, Any]:
    try:
        sim_override = sim_request["params"][0]["blockStateCalls"][0]["stateOverrides"]
        trace_override = trace_request["params"][2]["stateOverrides"]
    except (KeyError, IndexError, TypeError):
        return {"status": "UNKNOWN"}
    account_keys = sorted(str(key).lower() for key in sim_override)
    entry = sim_override.get(EXECUTOR) or sim_override.get(EXECUTOR.upper())
    if entry is None and sim_override:
        entry = next((v for k, v in sim_override.items() if str(k).lower() == EXECUTOR), None)
    state_diff = entry.get("stateDiff", {}) if isinstance(entry, dict) else {}
    code = entry.get("code") if isinstance(entry, dict) else None
    runtime_hash = sha256(bytes.fromhex(code[2:])) if isinstance(code, str) and code.startswith("0x") else None
    slot_owner = state_diff.get("0x" + "0" * 64)
    exact_layout = set(state_diff) == {"0x" + "0" * 64, "0x" + "0" * 63 + "1", "0x" + "0" * 63 + "2"}
    return {
        "status": "OK" if sim_override == trace_override and account_keys == [EXECUTOR] and runtime_hash == RUNTIME_SHA256 and exact_layout and isinstance(slot_owner, str) and slot_owner.lower().endswith(OWNER[2:]) else "UNKNOWN",
        "override_account_keys": account_keys, "runtime_sha256": runtime_hash,
        "runtime_nonempty": bool(code and code != "0x"), "storage_slots": sorted(state_diff),
        "owner_slot_matches": isinstance(slot_owner, str) and slot_owner.lower().endswith(OWNER[2:]),
        "trace_override_equal": sim_override == trace_override,
    }


def summarize_case(pairs: dict[int, dict[str, Any]], sim_id: int, trace_id: int, supplemental: dict[str, Any] | None = None) -> dict[str, Any]:
    sim_pair = pairs[sim_id]
    trace_pair = pairs[trace_id]
    sim_req = sim_pair["request"]
    sim_resp = sim_pair["response"]
    trace_req = trace_pair["request"]
    trace_resp = trace_pair["response"]
    tx = sim_req["params"][0]["blockStateCalls"][0]["calls"][6]
    trace_tx = trace_req["params"][0]
    trace_block = trace_req["params"][1]
    state_block = sim_req["params"][1]
    sim_calls = sim_resp.get("result", [{}])[0].get("calls", [])
    swap = sim_calls[6] if len(sim_calls) > 6 else {}
    events = transfer_events(sim_resp)
    traced = trace_transfer_calls(trace_resp)
    trace_counter = Counter((x["token"], x["from"], x["to"], x["amount"]) for x in traced)
    event_counter = Counter((x["token"], x["from"], x["to"], x["amount"]) for x in events)
    arb = event_signature(sim_resp)
    raw_book = balance_observations(sim_req, sim_resp)
    added_book: dict[tuple[str, str], dict[str, int | None]] = {}
    if supplemental is not None:
        sup_req = supplemental.get("request") or {}
        sup_resp = supplemental.get("response") or {}
        if sup_req.get("method") == "eth_simulateV1":
            added_book = balance_observations(sup_req, sup_resp)
    book = dict(raw_book)
    for key, values in added_book.items():
        book.setdefault(key, {}).update(values)
    holders = sorted({x["from"] for x in events} | {x["to"] for x in events} | {EXECUTOR, OWNER, LENDER})
    tokens = sorted({x["token"] for x in events})
    expected_net: dict[tuple[str, str], int] = defaultdict(int)
    for event in events:
        expected_net[(event["token"], event["from"])] -= event["amount"]
        expected_net[(event["token"], event["to"])] += event["amount"]
    balance_rows = []
    flow_match = True
    for token in tokens:
        for holder in holders:
            pair = book.get((token, holder))
            before = pair.get("before") if pair else None
            after = pair.get("after") if pair else None
            diff = after - before if before is not None and after is not None else None
            expected = expected_net.get((token, holder), 0)
            matched = diff is not None and diff == expected
            flow_match = flow_match and matched
            balance_rows.append({"token": token, "holder": holder, "before": before, "after": after, "diff": diff, "transfer_net": expected, "matches": matched})
    loans = [x for x in events if x["token"] == (events[0]["token"] if events else "") and ((x["from"] == LENDER and x["to"] == EXECUTOR) or (x["from"] == EXECUTOR and x["to"] == LENDER))]
    borrowed = next((x["amount"] for x in loans if x["from"] == LENDER), None)
    repaid = next((x["amount"] for x in loans if x["from"] == EXECUTOR), None)
    profit = next((row.get("profit") for row in arb), None)
    executor_weth = next((row["diff"] for row in balance_rows if row["token"] == (events[0]["token"] if events else "") and row["holder"] == EXECUTOR), None)
    closure = bool(
        sim_pair["id_match"] and trace_pair["id_match"]
        and sim_req.get("method") == "eth_simulateV1" and trace_req.get("method") == "debug_traceCall"
        and state_block == trace_block and tx.get("from", "").lower() == trace_tx.get("from", "").lower()
        and tx.get("to", "").lower() == trace_tx.get("to", "").lower()
        and tx.get("data") == trace_tx.get("data") and tx.get("gas") == trace_tx.get("gas")
        and trace_tx.get("value", "0x0") == tx.get("value", "0x0")
        and trace_resp.get("result", {}).get("error") is None
        and swap.get("status") == "0x1" and len(arb) == 1
        and arb[0].get("emitter") == EXECUTOR and arb[0].get("leg_count") == 2
        and arb[0].get("amount_in") == borrowed and borrowed == repaid
        and profit is not None and profit == executor_weth
        and trace_counter == event_counter and flow_match and len(tokens) == 2
    )
    return {
        "case_ids": {"simulate": sim_id, "trace": trace_id},
        "source_sha256": {"request": sim_pair["request_sha256"], "response": sim_pair["response_sha256"], "trace_request": trace_pair["request_sha256"], "trace_response": trace_pair["response_sha256"]},
        "request_id_matches": sim_pair["id_match"] and trace_pair["id_match"],
        "parent_block_tag": state_block, "target_block": sim_resp.get("result", [{}])[0].get("number"),
        "target_block_hash": sim_resp.get("result", [{}])[0].get("hash"),
        "target_parent_hash": sim_resp.get("result", [{}])[0].get("parentHash"),
        "transaction": {"from": tx.get("from"), "to": tx.get("to"), "value": tx.get("value", "0x0"), "gas_limit": tx.get("gas"), "data_sha256": sha256(tx.get("data", "").encode())},
        "override_audit": validate_overrides(sim_req, trace_req),
        "simulate_status": swap.get("status"), "simulate_gas_used": hex_int(swap["gasUsed"]) if isinstance(swap.get("gasUsed"), str) else None,
        "trace_status": "UNKNOWN" if trace_resp.get("result", {}).get("error") else "OK",
        "trace_gas_used": hex_int(trace_resp["result"]["gasUsed"]) if isinstance(trace_resp.get("result", {}).get("gasUsed"), str) else None,
        "tokens": tokens, "holders": holders, "transfer_events": events, "trace_transfer_calls": traced,
        "delegatecall_transfer_frames_excluded": sum(1 for row in traced if row.get("frame_type") == "DELEGATECALL"),
        "loan_borrowed": borrowed, "loan_repaid": repaid, "loan_net": (repaid - borrowed) if borrowed is not None and repaid is not None else None,
        "arb_executed_n": arb, "balance_rows": balance_rows,
        "all_holder_balance_deltas_match_transfer_net": flow_match,
        "historical_sample_closed": closure,
        "supplemented_balance_keys": len(added_book),
    }
