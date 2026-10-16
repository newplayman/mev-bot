#!/usr/bin/env python3
"""Read-only POSTHOC-lite replay of explicit final unsigned executeArbN calldata."""
import argparse
import json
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


def decode_plan(data):
    if not isinstance(data, str) or not data.startswith("0x"): raise ValueError("calldata must be hex")
    raw = bytes.fromhex(data[2:])
    if len(raw) < 228 or raw[:4] != SELECTOR: raise ValueError("executeArbN selector/length invalid")
    tuple_offset = int.from_bytes(raw[4:36], "big")
    if tuple_offset != 32: raise ValueError("executeArbN tuple offset invalid")
    base = 4 + tuple_offset
    word = lambda n: int.from_bytes(raw[base + 32*n:base + 32*(n+1)], "big")
    quote_word = raw[base + 32:base + 64]
    quote = "0x" + quote_word[-20:].hex()
    return {"quote_token": quote, "amount_in_wei": word(2), "min_profit_wei": word(3),
            "deadline": word(4), "max_block_number": word(5)}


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
        missing.append("final_unsigned_calldata")
        for field in ("route", "pool_key", "amount_in_wei", "deadline", "max_block_number"):
            if row.get(field) in (None, "", []): missing.append(field)
        return {"row": row_id, "tier": tier, "block_number": block, "status": "UNKNOWN",
                "missing_fields": sorted(set(missing)), "reason": "calldata_reconstruction_not_attempted"}
    if missing: return {"row": row_id, "tier": tier, "block_number": block, "status": "UNKNOWN", "missing_fields": sorted(set(missing))}
    try: plan = decode_plan(data)
    except (ValueError, OverflowError): return {"row": row_id, "tier": tier, "block_number": block, "status": "UNKNOWN", "missing_fields": [], "reason": "calldata_abi_invalid"}
    for field, expected in (("from", OWNER), ("to", TARGET)):
        if field in row and str(row[field]).lower() != expected: return {"row": row_id, "tier": tier, "block_number": block, "status": "UNKNOWN", "missing_fields": [], "reason": field + "_mismatch"}
    if "value_wei" in row and as_int(row["value_wei"]) != 0: return {"row": row_id, "tier": tier, "block_number": block, "status": "UNKNOWN", "missing_fields": [], "reason": "value_mismatch"}
    if plan["min_profit_wei"] != 1: return {"row": row_id, "tier": tier, "block_number": block, "status": "UNKNOWN", "missing_fields": [], "reason": "calldata_min_profit_not_1"}
    if plan["quote_token"].lower() != WETH: return {"row": row_id, "tier": tier, "block_number": block, "status": "UNKNOWN", "missing_fields": [], "reason": "quote_token_not_weth"}
    if "max_block_number" in row and as_int(row["max_block_number"]) != plan["max_block_number"]:
        return {"row": row_id, "tier": tier, "block_number": block, "status": "UNKNOWN", "missing_fields": [], "reason": "max_block_mismatch"}
    replay = block - 1
    result = {"row": row_id, "tier": tier, "block_number": block, "call_block": replay,
              "from": OWNER, "to": TARGET, "value_wei": "0", "min_profit_wei": "1",
              "max_block_number": plan["max_block_number"], "deadline": plan["deadline"],
              "amount_in_wei": str(plan["amount_in_wei"]), "calldata": data, "status": "READY"}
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


def rate_summary(results, min_n):
    groups = defaultdict(lambda: {"success": 0, "revert": 0})
    for row in results:
        if row.get("status") in ("SUCCESS", "REVERT"):
            groups[row.get("tier", "ALL")][row["status"].lower()] += 1
    tiers, eligible_n, eligible_s, eligible_r = {}, 0, 0, 0
    for name in sorted({r.get("tier", "ALL") for r in results} | set(groups)):
        s, rv = groups[name]["success"], groups[name]["revert"]
        n = s + rv
        if n == 0:
            tiers[name] = {"n": 0, "success_rate": None, "revert_rate": None, "status": "UNKNOWN", "conclusion": f"tier={name} n=0; rate=UNKNOWN"}
        elif n < min_n:
            tiers[name] = {"n": n, "success_rate": s/n, "revert_rate": rv/n, "status": "DEGENERATE", "conclusion": f"tier={name} n={n} < min_n={min_n}; excluded from total"}
        else:
            sp, rp = s/n, rv/n
            passed = sp >= .70 and rp <= .30
            label = "PASS" if passed else "FAIL"
            tiers[name] = {"n": n, "success_rate": sp, "revert_rate": rp, "status": label,
                           "success_delta_pp_vs_70": round((sp-.70)*100, 4), "revert_delta_pp_vs_30": round((.30-rp)*100, 4),
                           "conclusion": f"tier={name} {label}: success={s}/{n} ({sp*100:.2f}%, Δ{(sp-.70)*100:+.2f}pp vs 70%); revert={rv}/{n} ({rp*100:.2f}%, Δ{(.30-rp)*100:+.2f}pp vs 30%)"}
            eligible_n += n; eligible_s += s; eligible_r += rv
    if eligible_n == 0:
        total = {"n": 0, "success_rate": None, "revert_rate": None, "status": "UNKNOWN", "conclusion": "total n=0 eligible; rate=UNKNOWN"}
    else:
        sp, rp = eligible_s/eligible_n, eligible_r/eligible_n
        label = "PASS" if sp >= .70 and rp <= .30 else "FAIL"
        total = {"n": eligible_n, "success_rate": sp, "revert_rate": rp, "status": label,
                 "success_delta_pp_vs_70": round((sp-.70)*100, 4), "revert_delta_pp_vs_30": round((.30-rp)*100, 4),
                 "conclusion": f"total {label} over non-degenerate n={eligible_n}: success={eligible_s}/{eligible_n} ({sp*100:.2f}%, Δ{(sp-.70)*100:+.2f}pp vs 70%); revert={eligible_r}/{eligible_n} ({rp*100:.2f}%, Δ{(.30-rp)*100:+.2f}pp vs 30%)"}
    return {"min_n": min_n, "tiers": tiers, "total": total}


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
    ap.add_argument("--min-n", type=int, default=5)
    args = ap.parse_args(argv)
    if args.min_n < 1: ap.error("--min-n must be >=1")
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
        summary = rate_summary(results, args.min_n)
        out = {"schema_version": "t421.posthoc-lite.result.v1", "input_rows": rows,
               "would_send_rows": sum(1 for r in results), "rpc_calls": client.requests if client else 0,
               "health": health if pending else None, "results": results, "rates": summary,
               "profit_note": "eth_call does not return logs; event profit is null unless separate eth_simulateV1 logs contain ArbExecutedN; minProfit=1 is a guard, not realized profit"}
        print(json.dumps(out, sort_keys=True, separators=(",", ":")))
        return 0
    except (InputError, RpcProtocolError, OSError, ValueError, json.JSONDecodeError) as exc:
        print(type(exc).__name__ + ": " + str(exc), file=sys.stderr)
        return 2

if __name__ == "__main__": raise SystemExit(main())
