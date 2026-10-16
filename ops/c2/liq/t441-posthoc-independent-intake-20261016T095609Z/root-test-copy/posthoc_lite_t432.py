#!/usr/bin/env python3
"""Read-only POSTHOC-lite replay of explicit final unsigned executeArbN calldata."""
import argparse
import json
import re
import sys
import time
import urllib.parse
import urllib.request
from collections import defaultdict

OWNER = "0xb9848821eeffeec00f0ca06ec3155f6f2b9fa91a"
TARGET = "0xfa63e26dcd9524fe7b55ff69b9bf13934f919abe"
WETH = "0x0bd7d308f8e1639fab988df18a8011f41eacad73"
SELECTOR = bytes.fromhex("ac832dd5")
ARB_EXECUTED_TOPIC = "0x29ecd370c31bea9e45d7c195e68872be4fbd1af1cffa443f665ef0c3c1ea4fbb"
RPC_METHODS = {"eth_chainId", "eth_syncing", "eth_getBlockByNumber", "eth_call", "eth_simulateV1"}

class InputError(Exception): pass
class RpcProtocolError(Exception): pass


def rpc_url_ok(url):
    p = urllib.parse.urlsplit(url)
    return (p.scheme == "http" and p.hostname == "127.0.0.1" and p.port == 8547
            and p.username is None and p.password is None and p.path in ("", "/")
            and not p.query and not p.fragment)


class RpcClient:
    def __init__(self, url, transport=None):
        if not rpc_url_ok(url): raise InputError("RPC URL must be http://127.0.0.1:8547")
        self.url, self.transport, self.next_id = url, transport, 1
        self.requests = 0

    def call(self, method, params):
        if method.startswith("eth_send") or method not in RPC_METHODS:
            raise InputError("RPC method rejected by read-only allowlist")
        req = {"jsonrpc": "2.0", "id": self.next_id, "method": method, "params": params}
        self.next_id += 1
        self.requests += 1
        if self.transport is not None:
            res = self.transport(req)
        else:
            body = json.dumps(req, separators=(",", ":")).encode()
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            http_req = urllib.request.Request(self.url, body, {"Content-Type": "application/json"})
            with opener.open(http_req, timeout=10) as response: res = json.load(response)
        if not isinstance(res, dict) or res.get("jsonrpc") != "2.0" or res.get("id") != req["id"]:
            raise RpcProtocolError("JSON-RPC response id/version mismatch")
        if "error" in res: return {"error": res["error"]}
        if "result" not in res: raise RpcProtocolError("JSON-RPC response missing result")
        return {"result": res["result"]}

    def health(self, now=None):
        chain = self.call("eth_chainId", [])
        sync = self.call("eth_syncing", [])
        head = self.call("eth_getBlockByNumber", ["latest", False])
        if "error" in chain or "error" in sync or "error" in head: raise InputError("RPC health call returned error")
        if int(chain["result"], 16) != 4663 or sync["result"] is not False: raise InputError("RPC health chain/sync gate failed")
        block = head["result"]
        if not isinstance(block, dict) or not block.get("timestamp"): raise InputError("RPC health head timestamp missing")
        age = (time.time() if now is None else now) - int(block["timestamp"], 16)
        if age < 0 or age > 30: raise InputError("RPC health head age outside 0..30 seconds")
        return {"chain_id": 4663, "syncing": False, "head_age_seconds": age}


def as_int(value):
    if isinstance(value, bool): raise ValueError("bool is not an integer field")
    if isinstance(value, int): return value
    if isinstance(value, str): return int(value, 16 if value.startswith("0x") else 10)
    raise ValueError("not an integer")


def _read_word(raw, offset):
    if offset < 0 or offset + 32 > len(raw): raise ValueError("ABI word out of bounds")
    return int.from_bytes(raw[offset:offset + 32], "big")


def _word(value):
    if isinstance(value, bool) or not isinstance(value, int) or value < 0 or value >= 1 << 256:
        raise ValueError("ABI uint256 out of range")
    return value.to_bytes(32, "big")


def _address_value(raw, offset):
    if offset < 0 or offset + 32 > len(raw): raise ValueError("ABI address out of bounds")
    word = raw[offset:offset + 32]
    if word[:12] != bytes(12): raise ValueError("non-canonical ABI address padding")
    return "0x" + word[12:].hex()


def _address_word(value):
    if not isinstance(value, str) or not re.fullmatch(r"0x[0-9a-fA-F]{40}", value):
        raise ValueError("invalid ABI address")
    return bytes(12) + bytes.fromhex(value[2:])


def _decode_leg(raw, start):
    head_end = start + 8 * 32
    if start < 0 or head_end > len(raw): raise ValueError("executeArbN leg head truncated")
    words = [_read_word(raw, start + 32 * i) for i in range(8)]
    if words[0] > 255 or words[5] > 1 or words[6] >= 1 << 160:
        raise ValueError("executeArbN leg narrow integer is non-canonical")
    if words[2] != 8 * 32: raise ValueError("executeArbN poolKey offset invalid")
    key_start = start + words[2]
    key_len = _read_word(raw, key_start)
    key_data = key_start + 32
    padded_end = key_data + ((key_len + 31) // 32) * 32
    if padded_end > len(raw): raise ValueError("executeArbN poolKey truncated")
    if any(raw[key_data + key_len:padded_end]): raise ValueError("nonzero ABI bytes padding")
    leg = {"venue": words[0], "pool": _address_value(raw, start + 32),
           "pool_key": "0x" + raw[key_data:key_data + key_len].hex(),
           "token_in": _address_value(raw, start + 3 * 32),
           "token_out": _address_value(raw, start + 4 * 32),
           "zero_for_one": bool(words[5]), "sqrt_price_limit_x96": words[6],
           "min_out_wei": words[7]}
    return leg, padded_end


def encode_plan(plan):
    """Canonical executeArbN(ArbPlanN) ABI encoder used to verify full layout."""
    legs = plan.get("legs")
    if not isinstance(legs, list): raise ValueError("executeArbN legs must be a list")
    encoded_legs = []
    for leg in legs:
        if not isinstance(leg, dict): raise ValueError("executeArbN leg must be an object")
        key = leg.get("pool_key")
        if not isinstance(key, str) or not re.fullmatch(r"0x(?:[0-9a-fA-F]{2})*", key):
            raise ValueError("invalid executeArbN poolKey bytes")
        key_bytes = bytes.fromhex(key[2:])
        venue = leg.get("venue")
        zero_for_one = leg.get("zero_for_one")
        sqrt_limit = leg.get("sqrt_price_limit_x96")
        min_out = leg.get("min_out_wei")
        if isinstance(venue, bool) or not isinstance(venue, int) or not 0 <= venue <= 255:
            raise ValueError("executeArbN venue out of range")
        if not isinstance(zero_for_one, bool): raise ValueError("executeArbN bool is invalid")
        if isinstance(sqrt_limit, bool) or not isinstance(sqrt_limit, int) or not 0 <= sqrt_limit < 1 << 160:
            raise ValueError("executeArbN sqrtPriceLimitX96 out of range")
        if isinstance(min_out, bool) or not isinstance(min_out, int): raise ValueError("executeArbN minOut invalid")
        key_tail = _word(len(key_bytes)) + key_bytes + bytes((-len(key_bytes)) % 32)
        head = (_word(venue) + _address_word(leg.get("pool")) + _word(8 * 32)
                + _address_word(leg.get("token_in")) + _address_word(leg.get("token_out"))
                + _word(int(zero_for_one)) + _word(sqrt_limit) + _word(min_out))
        encoded_legs.append(head + key_tail)
    array_head_size = 32 * len(encoded_legs)
    offsets, cursor = [], array_head_size
    for encoded in encoded_legs:
        offsets.append(_word(cursor))
        cursor += len(encoded)
    array = _word(len(encoded_legs)) + b"".join(offsets) + b"".join(encoded_legs)
    tuple_head = (_word(192) + _address_word(plan.get("quote_token"))
                  + _word(plan.get("amount_in_wei")) + _word(plan.get("min_profit_wei"))
                  + _word(plan.get("deadline")) + _word(plan.get("max_block_number")))
    return "0x" + (SELECTOR + _word(32) + tuple_head + array).hex()


def decode_plan(data):
    if not isinstance(data, str) or not data.startswith("0x"):
        raise ValueError("calldata must be 0x-prefixed hex")
    encoded = data[2:]
    if len(encoded) % 2 or not re.fullmatch(r"[0-9a-fA-F]*", encoded):
        raise ValueError("calldata hex is malformed")
    raw = bytes.fromhex(encoded)
    if len(raw) < 4 + 32 + 6 * 32 + 32 or raw[:4] != SELECTOR:
        raise ValueError("executeArbN selector/length invalid")
    tuple_offset = _read_word(raw, 4)
    if tuple_offset != 32: raise ValueError("executeArbN tuple offset invalid")
    base = 4 + tuple_offset
    legs_offset = _read_word(raw, base)
    if legs_offset != 6 * 32: raise ValueError("executeArbN legs offset invalid")
    quote_token = _address_value(raw, base + 32)
    amount_in = _read_word(raw, base + 64)
    min_profit = _read_word(raw, base + 96)
    deadline = _read_word(raw, base + 128)
    max_block = _read_word(raw, base + 160)
    array_start = base + legs_offset
    leg_count = _read_word(raw, array_start)
    table_start = array_start + 32
    table_end = table_start + 32 * leg_count
    if table_end > len(raw): raise ValueError("executeArbN legs offset table truncated")
    legs = []
    prior_end = 32 * leg_count
    for i in range(leg_count):
        relative = _read_word(raw, table_start + 32 * i)
        if relative != prior_end: raise ValueError("executeArbN leg offset/noncanonical order")
        leg, end = _decode_leg(raw, table_start + relative)
        legs.append(leg)
        prior_end = end - table_start
    plan = {"legs": legs, "quote_token": quote_token, "amount_in_wei": amount_in,
            "min_profit_wei": min_profit, "deadline": deadline, "max_block_number": max_block}
    if encode_plan(plan) != "0x" + raw.hex():
        raise ValueError("executeArbN calldata is not canonical ABI encoding")
    return plan


def replay_calldata_min_profit_one(data):
    plan = decode_plan(data)
    old_min_profit = plan["min_profit_wei"]
    raw = bytearray.fromhex(data[2:])
    min_profit_start = 4 + 32 + 3 * 32
    raw[min_profit_start:min_profit_start + 32] = _word(1)
    replay_data = "0x" + bytes(raw).hex()
    replay_plan = decode_plan(replay_data)
    expected = dict(plan, min_profit_wei=1)
    if replay_plan != expected: raise ValueError("minProfit patch changed another decoded ABI field")
    if bytes(raw[:min_profit_start]) != bytes.fromhex(data[2:])[:min_profit_start]:
        raise ValueError("minProfit patch changed calldata prefix")
    if bytes(raw[min_profit_start + 32:]) != bytes.fromhex(data[2:])[min_profit_start + 32:]:
        raise ValueError("minProfit patch changed calldata suffix")
    return replay_data, old_min_profit


def is_would_send(row):
    if not isinstance(row, dict): return False
    action = str(row.get("chain_action", "")).lower().replace("-", "_")
    return (row.get("would_send") is True or row.get("wouldSend") is True
            or row.get("kind") == "would_send" or action in {"would_send", "wouldsend"})


def contains_secret_field(value):
    forbidden = {"private_key", "privatekey", "secret_key", "secretkey", "signature",
                 "signed_tx", "raw_signed_tx", "raw_transaction", "signedtransaction", "rawtransaction"}
    if isinstance(value, dict):
        for key, child in value.items():
            name = str(key).lower().replace("-", "_")
            if name in forbidden or contains_secret_field(child): return True
    elif isinstance(value, list):
        return any(contains_secret_field(child) for child in value)
    return False


def missing_rebuild_fields(row):
    missing = []
    route = row.get("route")
    if not isinstance(route, list) or not route: missing.append("route")
    for field in ("quote_token", "amount_in_wei", "min_profit_wei", "deadline", "max_block_number"):
        if row.get(field) in (None, "", []): missing.append(field)
    nested_pool_keys = (isinstance(route, list) and bool(route)
                        and all(isinstance(leg, dict) and leg.get("pool_key") not in (None, "", []) for leg in route))
    if row.get("pool_key") in (None, "", []) and not nested_pool_keys: missing.append("pool_key")
    if isinstance(route, list):
        for index, leg in enumerate(route):
            if not isinstance(leg, dict):
                missing.append(f"route[{index}].leg_object")
                continue
            for field in ("venue", "pool", "pool_key", "token_in", "token_out", "zero_for_one",
                          "sqrt_price_limit_x96", "min_out_wei"):
                if leg.get(field) in (None, "", []): missing.append(f"route[{index}].{field}")
    return sorted(set(missing))


def prepare(row, line_no):
    if not isinstance(row, dict): return {"row": str(line_no), "tier": "ALL", "status": "UNKNOWN", "missing_fields": ["json_object"]}
    row_id = str(row.get("event_id", line_no))
    tier = str(row.get("tier", "ALL"))
    if contains_secret_field(row): return {"row": row_id, "tier": tier, "status": "UNKNOWN", "missing_fields": ["unsigned_only_input"]}
    try: block = as_int(row.get("block_number", row.get("block")))
    except (ValueError, TypeError): block = None
    data = row.get("final_unsigned_calldata", row.get("calldata"))
    missing = []
    if block is None or block < 1: missing.append("block_number_N")
    if row.get("calldata_kind") != "final_unsigned": missing.append("calldata_kind_final_unsigned")
    if not isinstance(data, str) or not data.startswith("0x"):
        rebuild_missing = missing_rebuild_fields(row)
        missing.append("final_unsigned_calldata")
        missing.extend(rebuild_missing)
        if not rebuild_missing: missing.append("frozen_encoder_module")
        return {"row": row_id, "tier": tier, "block_number": block, "status": "UNKNOWN",
                "missing_fields": sorted(set(missing)), "reason": "calldata_reconstruction_unavailable"}
    if missing: return {"row": row_id, "tier": tier, "block_number": block, "status": "UNKNOWN", "missing_fields": sorted(set(missing))}
    try:
        plan = decode_plan(data)
        replay_data, source_min_profit = replay_calldata_min_profit_one(data)
    except (ValueError, OverflowError): return {"row": row_id, "tier": tier, "block_number": block, "status": "UNKNOWN", "missing_fields": [], "reason": "calldata_abi_invalid"}
    for field, expected in (("from", OWNER), ("to", TARGET)):
        if field in row and str(row[field]).lower() != expected: return {"row": row_id, "tier": tier, "block_number": block, "status": "UNKNOWN", "missing_fields": [], "reason": field + "_mismatch"}
    try:
        for field, plan_field in (("value_wei", None), ("amount_in_wei", "amount_in_wei"),
                                  ("min_profit_wei", "min_profit_wei"), ("deadline", "deadline"),
                                  ("max_block_number", "max_block_number")):
            if field in row:
                expected_value = 0 if plan_field is None else (source_min_profit if plan_field == "min_profit_wei" else plan[plan_field])
                if as_int(row[field]) != expected_value:
                    return {"row": row_id, "tier": tier, "block_number": block, "status": "UNKNOWN",
                            "missing_fields": [], "reason": field + "_mismatch"}
    except (ValueError, TypeError, OverflowError):
        return {"row": row_id, "tier": tier, "block_number": block, "status": "UNKNOWN",
                "missing_fields": [], "reason": "input_integer_field_invalid"}
    if "quote_token" in row and str(row["quote_token"]).lower() != plan["quote_token"]:
        return {"row": row_id, "tier": tier, "block_number": block, "status": "UNKNOWN", "missing_fields": [], "reason": "quote_token_mismatch"}
    if plan["quote_token"].lower() != WETH: return {"row": row_id, "tier": tier, "block_number": block, "status": "UNKNOWN", "missing_fields": [], "reason": "quote_token_not_weth"}
    replay = block - 1
    result = {"row": row_id, "tier": tier, "block_number": block, "call_block": replay,
              "from": OWNER, "to": TARGET, "value_wei": "0", "min_profit_wei": "1",
              "max_block_number": plan["max_block_number"], "deadline": plan["deadline"],
              "amount_in_wei": str(plan["amount_in_wei"]), "input_min_profit_wei": str(source_min_profit),
              "min_profit_patch_applied": source_min_profit != 1, "calldata": replay_data, "status": "READY"}
    if plan["max_block_number"] < replay:
        result.update(status="STALE", reason="max_block_expired_before_N_minus_1")
    return result


def extract_logs(value):
    logs, logs_field = [], False
    def visit(x):
        nonlocal logs_field
        if isinstance(x, dict):
            if isinstance(x.get("logs"), list):
                logs_field = True
                for log in x["logs"]:
                    if isinstance(log, dict): logs.append(log)
            for v in x.values(): visit(v)
        elif isinstance(x, list):
            for v in x: visit(v)
    visit(value)
    return logs, logs_field


def event_profit(sim_result):
    logs, logs_field = extract_logs(sim_result)
    for log in logs:
        topics = log.get("topics", [])
        if str(log.get("address", "")).lower() == TARGET and topics and str(topics[0]).lower() == ARB_EXECUTED_TOPIC:
            try:
                raw = bytes.fromhex(str(log["data"])[2:])
                if len(raw) >= 96: return {"status": "FOUND", "profit_wei": str(int.from_bytes(raw[64:96], "big"))}
            except (KeyError, ValueError): pass
    return {"status": "NOT_FOUND" if logs_field else "UNOBSERVABLE", "profit_wei": None}


def classify_error(error):
    if not isinstance(error, dict): return ("RPC_ERROR", "malformed_rpc_error")
    message = str(error.get("message", "RPC error"))
    data = error.get("data")
    data_text = data if isinstance(data, str) else ""
    is_revert = error.get("code") == 3 or "revert" in message.lower() or data_text.startswith("0x")
    if not is_revert: return ("RPC_ERROR", message)
    try:
        raw = bytes.fromhex(data_text[2:]) if data_text.startswith("0x") else b""
        if len(raw) >= 68 and raw[:4] == bytes.fromhex("08c379a0"):
            n = int.from_bytes(raw[36:68], "big")
            reason = raw[68:68 + min(n, 512)].decode("utf-8", "replace")
        else: reason = message[:512]
    except ValueError: reason = message[:512]
    return ("REVERT", reason)


def simulation_call(client, prepared):
    payload = {"blockStateCalls": [{"calls": [{"from": OWNER, "to": TARGET, "value": "0x0", "input": prepared["calldata"]}]}], "traceTransfers": True}
    response = client.call("eth_simulateV1", [payload, hex(prepared["call_block"])])
    if "error" in response: return {"status": "RPC_ERROR", "profit_wei": None, "reason": str(response["error"].get("message", "RPC error"))[:512]}
    return event_profit(response["result"])


def call_one(client, prepared, with_simulate):
    old_block = client.call("eth_getBlockByNumber", [hex(prepared["call_block"]), False])
    if "error" in old_block: return {"row": prepared["row"], "tier": prepared["tier"], "status": "UNKNOWN", "reason": "historical_block_rpc_error"}
    block = old_block["result"]
    if not isinstance(block, dict) or not block.get("timestamp"):
        return {"row": prepared["row"], "tier": prepared["tier"], "status": "UNKNOWN", "reason": "historical_block_missing"}
    if int(block["timestamp"], 16) > prepared["deadline"]:
        return {"row": prepared["row"], "tier": prepared["tier"], "status": "STALE", "reason": "deadline_expired_at_N_minus_1"}
    tx = {"from": OWNER, "to": TARGET, "value": "0x0", "data": prepared["calldata"]}
    response = client.call("eth_call", [tx, hex(prepared["call_block"])])
    result = {"row": prepared["row"], "tier": prepared["tier"], "call_block": prepared["call_block"],
              "from": OWNER, "to": TARGET, "value_wei": "0", "min_profit_wei": "1",
              "eth_call_event_observability": "NOT_OBSERVABLE_FROM_ETH_CALL",
              "gross_profit_weth_wei": None, "net_profit_wei": None, "net_profit_status": "UNKNOWN"}
    if "error" in response:
        result["status"], result["revert_reason"] = classify_error(response["error"])
    else:
        returned = response["result"]
        if not isinstance(returned, str) or not returned.startswith("0x"): raise RpcProtocolError("eth_call result is not hex")
        result.update(status="SUCCESS", return_bytes=(len(returned) - 2) // 2)
    if with_simulate:
        sim = simulation_call(client, prepared)
        result["eth_simulateV1_event_status"] = sim["status"]
        result["eth_simulateV1_event_profit_weth_wei"] = sim.get("profit_wei")
        if sim.get("reason"): result["eth_simulateV1_reason"] = sim["reason"]
    else:
        result["eth_simulateV1_event_status"] = "NOT_RUN"
        result["eth_simulateV1_event_profit_weth_wei"] = None
    return result


def _rate_row(results, name):
    n = len(results)
    success = sum(1 for row in results if row.get("status") == "SUCCESS")
    revert = sum(1 for row in results if row.get("status") == "REVERT")
    unknown = sum(1 for row in results if row.get("status") == "UNKNOWN")
    stale = sum(1 for row in results if row.get("status") == "STALE")
    not_run = sum(1 for row in results if row.get("status") == "NOT_RUN_OFFLINE")
    verified_rate = success / n if n else None
    execution_n = success + revert
    execution_rate = success / execution_n if execution_n else None
    coverage_rate = execution_n / n if n else None
    status = "UNKNOWN" if n == 0 else ("PASS" if verified_rate >= .70 else "FAIL")
    delta = round((verified_rate - .70) * 100, 4) if verified_rate is not None else None
    return {"name": name, "would_send_n": n, "verified_success_n": success,
            "verified_success_rate": verified_rate, "verified_success_delta_pp_vs_70": delta,
            "execution_outcome_n": execution_n, "execution_success_numerator": success,
            "execution_success_rate": execution_rate, "coverage_rate": coverage_rate,
            "unknown_n": unknown, "stale_n": stale, "not_run_n": not_run,
            "decision": status,
            "conclusion": (f"{name} {status}: verified_success={success}/{n} "
                           f"({verified_rate * 100:.2f}%, Δ{delta:+.2f}pp vs 70%)"
                           if n else f"{name} UNKNOWN: verified_success denominator=0; rate=UNKNOWN"),
            "uncertainty_note": (f"Descriptive sample only, n={n}; statistical confidence is not claimed."
                                 if n else "No selected would-send rows; rate is UNKNOWN.")}


def rate_summary(results):
    names = sorted({str(row.get("tier", "ALL")) for row in results})
    tiers = {}
    for name in names:
        selected = [row for row in results if str(row.get("tier", "ALL")) == name]
        tiers[name] = _rate_row(selected, "tier=" + name)
    total = _rate_row(results, "total")
    return {"threshold_verified_success_rate": .70, "tiers": tiers, "total": total}


def read_input(path):
    f = sys.stdin if path == "-" else open(path, encoding="utf-8")
    try:
        for i, line in enumerate(f, 1):
            if line.strip(): yield i, json.loads(line)
    finally:
        if f is not sys.stdin: f.close()


def main(argv=None):
    ap = argparse.ArgumentParser(description="Offline by default; explicit loopback read-only RPC only")
    ap.add_argument("--input", required=True, help="JSONL; v31c raw log or T421 normalized input")
    ap.add_argument("--rpc-url", help="explicit allowlist: http://127.0.0.1:8547")
    ap.add_argument("--simulate", action="store_true", help="also call eth_simulateV1 at the same N-1 block")
    args = ap.parse_args(argv)
    if args.simulate and not args.rpc_url: ap.error("--simulate requires --rpc-url")
    rows, results = 0, []
    try:
        client = RpcClient(args.rpc_url) if args.rpc_url else None
        pending = []
        for line_no, row in read_input(args.input):
            rows += 1
            if not is_would_send(row): continue
            prepared = prepare(row, line_no)
            if prepared["status"] != "READY": results.append(prepared)
            elif client is None:
                results.append({k: v for k, v in prepared.items() if k != "calldata"} | {"status": "NOT_RUN_OFFLINE", "reason": "network_not_requested"})
            else: pending.append(prepared)
        if len(pending) > 10: raise InputError("RPC sample limit is 10 would-send rows")
        if pending:
            health = client.health()
            for prepared in pending:
                if prepared["status"] == "STALE": results.append({k:v for k,v in prepared.items() if k != "calldata"}); continue
                results.append(call_one(client, prepared, args.simulate))
        summary = rate_summary(results)
        out = {"schema_version": "t432.posthoc-lite.result.v1", "input_rows": rows,
               "would_send_rows": len(results), "rpc_calls": client.requests if client else 0,
               "health": health if pending else None, "results": results, "rates": summary,
               "profit_note": "eth_call does not return logs; event profit is null unless separate eth_simulateV1 logs contain ArbExecutedN; replay minProfit=1 is a guard, not realized profit"}
        print(json.dumps(out, sort_keys=True, separators=(",", ":")))
        return 0
    except (InputError, RpcProtocolError, OSError, ValueError, json.JSONDecodeError) as exc:
        print(type(exc).__name__ + ": " + str(exc), file=sys.stderr)
        return 2

if __name__ == "__main__": raise SystemExit(main())
