#!/usr/bin/env python3
"""Read-only, source-bound partial wsNET liquidation trace collector."""
import argparse
import hashlib
import json
import time
import urllib.request
from decimal import Decimal
from pathlib import Path


def rpc(url: str, method: str, params: list, timeout: int = 45):
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params},
                      separators=(",", ":")).encode()
    req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"})
    started = time.time_ns()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as response:
            raw = response.read()
        parsed = json.loads(raw)
        return {"method": method, "params": params, "request_body": body.decode(), "started_ns": started,
                "http_status": 200, "response_sha256": hashlib.sha256(raw).hexdigest(),
                "raw_response_body": raw.decode("utf-8"), "response": parsed}
    except Exception as exc:  # preserve failure as data, never infer success
        return {"method": method, "params": params, "started_ns": started,
                "error_type": type(exc).__name__, "error": str(exc)}


def collect(events_path: Path, receipts_path: Path, out_path: Path, url: str):
    events = json.loads(events_path.read_text())
    receipts = json.loads(receipts_path.read_text())
    event_by_hash = {}
    for row in events:
        h = row.get("tx", "").lower()
        if h:
            event_by_hash.setdefault(h, row)
    receipt_by_hash = {row.get("tx", "").lower(): row for row in receipts if row.get("tx")}
    matched = sorted(event_by_hash.keys() & receipt_by_hash.keys())
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with out_path.open("a") as out:
        for i, tx_hash in enumerate(matched, 1):
            source = event_by_hash[tx_hash]
            embedded = receipt_by_hash[tx_hash]
            identity_ok = int(source["B"]) == int(embedded["B"])
            for call, params in (
                ("eth_getTransactionReceipt", [tx_hash]),
                ("debug_traceTransaction", [tx_hash, {"tracer": "callTracer", "tracerConfig": {"onlyTopCall": False}}]),
                ("eth_getBlockByNumber", [hex(int(source["B"])), True]),
            ):
                item = rpc(url, call, params)
                result = item.get("response", {}).get("result")
                if call == "eth_getTransactionReceipt" and result:
                    item["identity_check"] = {
                        "event_tx_eq_receipt_tx": result.get("transactionHash", "").lower() == tx_hash,
                        "event_block_eq_receipt_block": int(result.get("blockNumber", "0x0"), 16) == int(source["B"]),
                        "source_event_block_eq_embedded_receipt_block": identity_ok,
                        "receipt_status": result.get("status"),
                        "transaction_index": result.get("transactionIndex"),
                    }
                if call == "eth_getBlockByNumber" and result:
                    item["block_identity_check"] = {
                        "number_eq_source": int(result.get("number", "0x0"), 16) == int(source["B"]),
                        "hash": result.get("hash"),
                        "tx_count": len(result.get("transactions", [])),
                    }
                record = {"tx": tx_hash, "source_event": source, "embedded_receipt_summary": embedded,
                          "request_result": item}
                out.write(json.dumps(record, separators=(",", ":")) + "\n")
                out.flush()
            print(f"progress={i}/{len(matched)} tx={tx_hash} source_block={source['B']}", flush=True)
    print(f"source_rows={len(events)} distinct_source_tx={len(event_by_hash)} embedded_receipts={len(receipt_by_hash)} matched={len(matched)}")


def collect_pool_states(receipts_path: Path, out_path: Path, url: str):
    """Capture read-only pool storage on B-1 and block-end B for three dual-venue samples."""
    receipts = json.loads(receipts_path.read_text())
    dual = [r for r in receipts if {s.get("v") for s in r.get("swaps", [])} >= {"v2", "v4"}]
    chosen = sorted(dual, key=lambda r: int(r["B"]), reverse=True)[:3]
    pm = "0x8366a39cc670b4001a1121b8f6a443a643e40951"
    pair = "0x59f95461e68e0c77605299791e1449f175165b54"
    slot0 = "0xd7dce0de9306caf604d6fcb28bc6891ec1282bfceec7a6bd04c0d7684d33c585"
    slot3 = "0xd7dce0de9306caf604d6fcb28bc6891ec1282bfceec7a6bd04c0d7684d33c588"
    pool_id = "0x0d662a58507a46cd6a22632228306dc0d9c26f5fce90c37ced3b8358db33deb3"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with out_path.open("a") as out:
        for row in chosen:
            b = int(row["B"])
            for label, block in (("pre", hex(b - 1)), ("block_end", hex(b))):
                calls = [
                    ("eth_call", [{"to": pair, "data": "0x0902f1ac"}, block], "v2_reserves"),
                    ("eth_call", [{"to": pm, "data": "0x1e2eaeaf" + slot0[2:]}, block], "v4_slot0_raw"),
                    ("eth_call", [{"to": pm, "data": "0x1e2eaeaf" + slot3[2:]}, block], "v4_liquidity_raw"),
                ]
                for method, params, kind in calls:
                    result = rpc(url, method, params)
                    out.write(json.dumps({"tx": row["tx"], "block": b, "state_point": label,
                                          "pool_id": pool_id, "pool_addresses": [pair, pm],
                                          "state_kind": kind, "request_result": result},
                                         separators=(",", ":")) + "\n")
                    out.flush()
            print(f"pool_state={row['tx']} block={b} phases=pre,block_end", flush=True)
    print(f"dual_venue_source_receipts={len(dual)} state_sample_count={len(chosen)}")


def summarize(trace_path: Path, state_path: Path, events_path: Path, receipts_path: Path, out_path: Path):
    trace_rows = [json.loads(x) for x in trace_path.read_text().splitlines() if x.strip()]
    state_rows = [json.loads(x) for x in state_path.read_text().splitlines() if x.strip()]
    events = json.loads(events_path.read_text())
    receipt_rows = json.loads(receipts_path.read_text())
    source_identity = {}
    source_conflicts = set()
    for row in events:
        key = row.get("tx", "").lower()
        identity = (int(row.get("B", -1)), int(row.get("txIndex", -1)))
        if key in source_identity and source_identity[key] != identity:
            source_conflicts.add(key)
        source_identity.setdefault(key, identity)
    receipts = {}
    duplicate_receipt_conflicts = set()
    for r in receipt_rows:
        key = r.get("tx", "").lower()
        if key in receipts and receipts[key] != r:
            duplicate_receipt_conflicts.add(key)
        receipts.setdefault(key, r)
    groups = {}
    for row in trace_rows:
        per_tx = groups.setdefault(row["tx"], {})
        method = row["request_result"]["method"]
        if method in per_tx and per_tx[method] != row["request_result"]:
            per_tx[method] = {"_conflicting_duplicate": True}
        else:
            per_tx[method] = row["request_result"]

    def walk(node):
        if not isinstance(node, dict):
            return []
        this = {"to": node.get("to"), "type": node.get("type"), "input_selector": node.get("input", "")[:10],
                "value": node.get("value"), "error": node.get("error"), "revertReason": node.get("revertReason")}
        out = [this]
        for child in node.get("calls", []) or []:
            out.extend(walk(child))
        return out

    def valid_trace(node):
        if not isinstance(node, dict) or node.get("type") not in {"CALL", "CREATE", "CREATE2", "SELFDESTRUCT"}:
            return False
        if node.get("error") or not all(isinstance(node.get(k), str) for k in ("from", "to", "input")):
            return False
        if any(len(node[k]) != 42 or not node[k].startswith("0x") for k in ("from", "to")):
            return False
        if not node["input"].startswith("0x") or len(node["input"]) % 2 or not isinstance(node.get("calls"), list):
            return False
        return all(valid_trace(c) for c in node["calls"])

    def request_bound(item, tx_hash):
        try:
            body = item["request_body"].encode()
            req = json.loads(body)
            raw = item["raw_response_body"].encode()
            response = json.loads(raw)
            return (hashlib.sha256(raw).hexdigest() == item["response_sha256"]
                    and req.get("method") == item.get("method") == "debug_traceTransaction"
                    and req.get("params") == item.get("params")
                    and req["params"][0].lower() == tx_hash
                    and req.get("id") == response.get("id")
                    and "error" not in response and response.get("result") == item.get("response", {}).get("result"))
        except (KeyError, TypeError, ValueError, AttributeError):
            return False

    tx_summaries = []
    for h, methods in sorted(groups.items()):
        rr = methods.get("eth_getTransactionReceipt", {})
        br = methods.get("eth_getBlockByNumber", {})
        tr = methods.get("debug_traceTransaction", {})
        receipt = (rr.get("response") or {}).get("result") or {}
        block = (br.get("response") or {}).get("result") or {}
        trace = (tr.get("response") or {}).get("result")
        source = next((x for x in events if x.get("tx", "").lower() == h), {})
        summary = receipts.get(h, {})
        calls = walk(trace) if valid_trace(trace) else []
        tx_list = block.get("transactions", []) or []
        tx_index = int(receipt.get("transactionIndex", "0x0"), 16) if receipt else None
        block_tx = tx_list[tx_index] if tx_index is not None and tx_index < len(tx_list) else None
        if not isinstance(block_tx, dict):
            block_tx = {}
        block_tx_match = bool(tx_list and tx_index is not None and tx_index < len(tx_list)
                              and (tx_list[tx_index].get("hash", "").lower() if isinstance(tx_list[tx_index], dict)
                                   else tx_list[tx_index].lower()) == h)
        source_index_match = bool(source.get("txIndex") is not None and tx_index == int(source["txIndex"]))
        transfers = {}
        swaps = []
        v2_swaps = []
        log_errors = []
        seen_log_indexes = set()
        for log in receipt.get("logs", []) or []:
            try:
                if log.get("removed") is not False or log.get("transactionHash", "").lower() != h or log.get("blockHash", "").lower() != receipt.get("blockHash", "").lower() or log.get("blockNumber") != receipt.get("blockNumber") or log.get("transactionIndex") != receipt.get("transactionIndex"):
                    raise ValueError("log identity mismatch")
                li = int(log["logIndex"], 16) if isinstance(log["logIndex"], str) else int(log["logIndex"])
                if li in seen_log_indexes:
                    raise ValueError("duplicate logIndex")
                seen_log_indexes.add(li)
                topics = [x.lower() for x in log["topics"]]
                encoded_data = log["data"]
                if not isinstance(log.get("address"), str) or len(log["address"]) != 42 or not log["address"].startswith("0x"):
                    raise ValueError("malformed log address")
                if any(not isinstance(t, str) or len(t) != 66 or not t.startswith("0x") or any(c not in "0123456789abcdef" for c in t[2:]) for t in topics):
                    raise ValueError("malformed topic")
                if not isinstance(encoded_data, str) or not encoded_data.startswith("0x"):
                    raise ValueError("malformed data prefix")
                data = encoded_data[2:]
                if len(data) % 64 or any(c not in "0123456789abcdef" for c in data.lower()):
                    raise ValueError("malformed log data")
            except (KeyError, TypeError, ValueError, AttributeError) as exc:
                log_errors.append(str(exc)); continue
            if topics and topics[0] == "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef":
                if len(topics) != 3 or len(data) != 64 or any(len(t) != 66 or not t.startswith("0x") for t in topics) or any(t[2:26] != "0" * 24 for t in topics[1:]):
                    log_errors.append("malformed Transfer ABI"); continue
                src, dst = "0x" + topics[1][-40:], "0x" + topics[2][-40:]
                amount = int(data, 16)
                token = log.get("address", "").lower()
                flow = transfers.setdefault(token, {})
                flow[src] = flow.get(src, 0) - amount
                flow[dst] = flow.get(dst, 0) + amount
            if topics and topics[0] == "0x40e9cecb9f5f1f1c5b9c97dec2917b7ee92e57ba5563708daca94dd84ad7112f":
                words = [data[i:i + 64] for i in range(0, len(data), 64)]
                if len(topics) != 4 or len(words) != 6 or len(topics[2]) != 66 or topics[2][2:26] != "0" * 24:
                    log_errors.append("malformed V4 Swap ABI"); continue
                if len(words) == 6:
                    sqrtp, liq = int(words[2], 16), int(words[3], 16)
                    tick_u = int(words[4], 16); tick = tick_u - (1 << 256) if tick_u >= (1 << 255) else tick_u
                    swaps.append({"pool": log.get("address"), "pool_id": topics[1] if len(topics) > 1 else None,
                                  "amount0": int(words[0], 16) - (1 << 256) if int(words[0], 16) >= (1 << 255) else int(words[0], 16),
                                  "amount1": int(words[1], 16) - (1 << 256) if int(words[1], 16) >= (1 << 255) else int(words[1], 16),
                                  "sqrtPriceX96": sqrtp, "liquidity": liq, "tick": tick,
                                  "fee": int(words[5], 16), "logIndex": log.get("logIndex")})
            if topics and topics[0] == "0xd78ad95fa46c994b6551d0da85fc275fe613ce37657fb8d5e3d130840159d822":
                words = [data[i:i + 64] for i in range(0, len(data), 64)]
                if len(topics) != 3 or len(words) != 4 or any(len(t) != 66 or t[2:26] != "0" * 24 for t in topics[1:]):
                    log_errors.append("malformed V2 Swap ABI"); continue
                if len(words) == 4:
                    v2_swaps.append({"pool": log.get("address"), "amount0In": int(words[0], 16),
                                     "amount1In": int(words[1], 16), "amount0Out": int(words[2], 16),
                                     "amount1Out": int(words[3], 16), "logIndex": log.get("logIndex")})
        usdg = transfers.get("0x5fc5360d0400a0fd4f2af552add042d716f1d168", {})
        usdg_flows = {a: str(v) for a, v in usdg.items() if v}
        q3_flows = summary.get("usdg_net_all", {})
        q3_delta = {}
        for a in set(usdg) | {k.lower() for k in q3_flows}:
            q3_value = Decimal(str(q3_flows.get(a, q3_flows.get(a.lower(), 0)))) * Decimal(1_000_000)
            q3_delta[a] = str(usdg.get(a, 0) - int(q3_value)) if q3_value == q3_value.to_integral_value() else "UNKNOWN_NONINTEGER_SOURCE"
        gas_used = int(receipt.get("gasUsed", "0x0"), 16) if receipt else None
        eff_price = int(receipt.get("effectiveGasPrice", "0x0"), 16) if receipt else None
        l1_fee_field = receipt.get("l1Fee") if receipt else None
        l1_fee = int(l1_fee_field, 16) if isinstance(l1_fee_field, str) and l1_fee_field.startswith("0x") else None
        full_tx_identity_match = bool(block_tx.get("hash", "").lower() == h
                                      and all(isinstance(block_tx.get(k), str) for k in ("from", "to", "input"))
                                      and block_tx.get("from", "").lower() == trace.get("from", "").lower()
                                      and block_tx.get("to", "").lower() == trace.get("to", "").lower()
                                      and block_tx.get("input", "").lower() == trace.get("input", "").lower()) if isinstance(trace, dict) else False
        receipt_identity_ok = bool(receipt and block and source and h not in duplicate_receipt_conflicts and h not in source_conflicts
                                   and receipt.get("transactionHash", "").lower() == h
                                   and int(receipt.get("blockNumber", "0x0"), 16) == int(source.get("B", -1))
                                   and receipt.get("blockHash", "").lower() == block.get("hash", "").lower()
                                   and tx_index is not None and receipt.get("transactionIndex") == hex(tx_index)
                                   and block_tx_match and source_index_match and full_tx_identity_match)
        block_identity_ok = bool(block and source
                                 and int(block.get("number", "0x0"), 16) == int(source.get("B", -1)))
        tx_summaries.append({
            "tx": h, "source_block": source.get("B"), "source_txIndex": source.get("txIndex"),
            "receipt_present": bool(receipt), "receipt_block_match": receipt_identity_ok,
            "block_present": bool(block), "block_hash": block.get("hash"), "block_number_match": block_identity_ok,
            "tx_index_membership_match": block_tx_match, "source_tx_index_match": source_index_match,
            "full_tx_identity_match": full_tx_identity_match,
            "rpc_transaction_index": tx_index, "tx_from": block_tx.get("from"),
            "tx_to": block_tx.get("to"), "tx_input_selector": block_tx.get("input", "")[:10],
            "receipt_status": receipt.get("status"), "receipt_gasUsed": gas_used,
            "receipt_effectiveGasPrice_wei": eff_price,
            "receipt_gas_cost_native_wei": gas_used * eff_price if gas_used is not None and eff_price is not None else None,
            "receipt_l1Fee_wei": l1_fee, "receipt_l1Fee_field_present": l1_fee_field is not None,
            "callTracer_present": bool(trace), "callTracer_structurally_valid": valid_trace(trace),
            "trace_request_bound": request_bound(tr, h),
            "verified_trace": bool(receipt_identity_ok and receipt.get("status") == "0x1" and valid_trace(trace) and request_bound(tr, h)),
            "log_errors": log_errors, "call_count": len(calls), "calls": calls,
            "erc20_net_flows_raw_by_token": transfers, "usdg_net_flows": usdg_flows,
            "q3_usdg_flow_delta_vs_fresh_receipt": q3_delta, "v4_swap_events_fresh_receipt": swaps,
            "v2_swap_events_fresh_receipt": v2_swaps,
            "embedded_q3_swaps": summary.get("swaps"), "embedded_q3_top_net_recipient": summary.get("usdg_net_top"),
            "rpc_errors": [x.get("error") for x in (rr, tr, br) if x.get("error")],
        })
    state_summary = []
    for row in state_rows:
        res = (row["request_result"].get("response") or {}).get("result")
        state_summary.append({"tx": row["tx"], "block": row["block"], "state_point": row["state_point"],
                              "state_kind": row["state_kind"], "raw_result": res,
                              "response_sha256": row["request_result"].get("response_sha256"),
                              "error": row["request_result"].get("error")})
    by_tx_point = {}
    for row in state_summary:
        by_tx_point.setdefault((row["tx"], row["state_point"]), {})[row["state_kind"]] = row["raw_result"]
    for tx in tx_summaries:
        tx["price_impact_metric"] = "UNKNOWN_UNATTRIBUTED_SAME_BLOCK_FLOW"
        tx["fee_estimate"] = "UNKNOWN_PROTOCOL_FEE_BINDING"
    valid_receipts = sum(x["receipt_present"] and x["receipt_block_match"] for x in tx_summaries)
    valid_blocks = sum(x["block_number_match"] and x["tx_index_membership_match"] and x["source_tx_index_match"] for x in tx_summaries)
    out = {"source_event_rows": len(events), "source_distinct_tx_hashes": len({x.get("tx", "").lower() for x in events}),
           "source_receipt_rows": len(receipts), "matched_tx_count": len(tx_summaries),
           "rpc_receipt_block_hash_matches": valid_receipts, "rpc_block_txindex_membership_matches": valid_blocks,
           "callTracer_results": sum(x["callTracer_structurally_valid"] and x["trace_request_bound"] for x in tx_summaries),
           "verified_trace_count": sum(x["verified_trace"] and not x["log_errors"] for x in tx_summaries),
           "duplicate_receipt_conflict_count": len(duplicate_receipt_conflicts),
           "source_identity_conflict_count": len(source_conflicts),
           "state_sample_count": len({x["tx"] for x in state_summary}), "state_rows": len(state_summary),
           "transactions": tx_summaries, "pool_states": state_summary}
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(out, indent=2) + "\n")
    print(f"matched={len(tx_summaries)} receipt_block_matches={valid_receipts} block_txindex_matches={valid_blocks} callTracer={out['callTracer_results']} state_samples={out['state_sample_count']}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--events", type=Path, required=True)
    ap.add_argument("--receipts", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--state-samples", type=Path)
    ap.add_argument("--state-out", type=Path)
    ap.add_argument("--summary")
    ap.add_argument("--summarize-existing", action="store_true")
    ap.add_argument("--rpc", default="http://127.0.0.1:8547")
    args = ap.parse_args()
    if not args.summarize_existing:
        collect(args.events, args.receipts, args.out, args.rpc)
    if args.state_samples and args.state_out and not args.summarize_existing:
        collect_pool_states(args.state_samples, args.state_out, args.rpc)
    if args.summary:
        summarize(Path(args.out), Path(args.state_out), args.events, args.receipts, Path(args.summary))
