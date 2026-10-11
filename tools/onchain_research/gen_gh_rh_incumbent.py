#!/usr/bin/env python3
"""Bounded, read-only historical RH RPC census and conservative flow replay."""
from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

RPC = "http://192.168.3.111:8547"
MAX_REQUESTS, MAX_RESPONSE = 3000, 2 * 1024**3
OLD_REQUEST_RESERVE, OLD_BYTES_RESERVE = 400, 7576901
TRANSFER = "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef"
SWAP_TOPICS = {
    "0xd78ad95fa46c994b6551d0da85fc275fe613ce37657fb8d5e3d130840159d822": "v2",
    "0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67": "v3_slipstream_algebra_unresolved",
    "0x19b47279256b2a23a1665c810c8d55a1758940ee09377d4f8d26497a3577dc83": "slipstream_type_unproven",
    "0x40e9cecb9f5f1f1c5b9c97dec2917b7ee92e57ba5563708daca94dd84ad7112f": "v4_unproven_hook_status",
}
DEPOSIT = "0xe1fffcc4923d04b559f4d29a8bfc6cda04eb5b0d3c460751c2402c5c5cc9109c"
WITHDRAWAL = "0x7fcf532c15f0a6db0bd6d0e038bea71d30d808c7d98cb3bf7268a95bf5081b65"
ALLOWED_METHODS = {"eth_chainId", "eth_blockNumber", "eth_getBlockByNumber", "eth_getLogs", "eth_getTransactionReceipt", "debug_traceBlockByNumber"}


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def atomic_json(path, value):
    path = Path(path); tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("w") as f:
        json.dump(value, f, indent=2); f.write("\n"); f.flush(); os.fsync(f.fileno())
    os.replace(tmp, path)
    fd = os.open(path.parent, os.O_RDONLY)
    try: os.fsync(fd)
    finally: os.close(fd)


def hexint(x):
    return int(x, 16) if isinstance(x, str) and x.startswith("0x") else int(x)


def classify_swap_topic(topic):
    return SWAP_TOPICS.get(str(topic).lower(), "UNKNOWN")


def require_chain_id(result):
    chain = hexint(result)
    if chain != 4663: raise ValueError(f"wrong chain id {chain}")
    return chain


def verify_trace_order(block, traces):
    hashes = [str(x.get("txHash", "")).lower() for x in traces]
    expected = [str(x.get("hash", "") if isinstance(x, dict) else x).lower() for x in block.get("transactions", [])]
    if not expected or hashes != expected:
        raise ValueError("trace tx hashes/order do not equal full ordered block hashes")
    return True


def verify_swap_receipt_logs(receipt, swap_logs):
    """Bind getLogs swap events to exact receipt logs and fingerprint them."""
    receipt_logs = {hexint(x["logIndex"]): x for x in receipt.get("logs", [])}
    proven = []
    for event in swap_logs:
        raw = event["raw_log"]; idx = hexint(raw["logIndex"]); candidate = receipt_logs.get(idx)
        if candidate is None: raise ValueError("canonical swap log absent from receipt")
        for field in ("address", "data", "blockHash", "blockNumber", "transactionHash", "transactionIndex"):
            if str(raw.get(field, "")).lower() != str(candidate.get(field, "")).lower():
                raise ValueError(f"swap receipt log {field} mismatch")
        if [str(x).lower() for x in raw.get("topics", [])] != [str(x).lower() for x in candidate.get("topics", [])]:
            raise ValueError("swap receipt log topics mismatch")
        proven.append({k:v for k,v in event.items() if k != "raw_log"} | {"log_sha256":sha(json.dumps(candidate,sort_keys=True,separators=(",",":")).encode())})
    return proven


def _address(word):
    if not isinstance(word, str) or len(word) != 66 or not word.startswith("0x"):
        raise ValueError("invalid indexed address")
    return "0x" + word[-40:].lower()


def _valid_logs(receipt):
    logs = receipt.get("logs")
    if not isinstance(logs, list):
        raise ValueError("receipt logs missing or invalid")
    last = -1
    for i, log in enumerate(logs):
        current = int(log.get("logIndex", hex(i)), 16)
        if current <= last:
            raise ValueError("receipt log order/index mismatch")
        last = current
        if str(log.get("transactionHash", receipt["transactionHash"])).lower() != receipt["transactionHash"].lower():
            raise ValueError("receipt log transaction hash mismatch")
        if receipt.get("blockHash") and str(log.get("blockHash", receipt["blockHash"])).lower() != receipt["blockHash"].lower():
            raise ValueError("receipt log block hash mismatch")
        if receipt.get("transactionIndex") is not None and log.get("transactionIndex") is not None and hexint(log["transactionIndex"]) != hexint(receipt["transactionIndex"]):
            raise ValueError("receipt log transaction index mismatch")


def signed_asset_flows(receipt, trace, expected_hash=None, expected_block=None,
                       expected_block_hash=None, expected_index=None, tx=None):
    """Return separately attributed endpoint deltas; unsupported evidence stays UNKNOWN."""
    if not isinstance(receipt, dict) or not isinstance(trace, dict):
        raise ValueError("receipt/trace required")
    h = str(receipt.get("transactionHash", "")).lower()
    if expected_hash and h != expected_hash.lower(): raise ValueError("receipt transaction hash mismatch")
    if expected_block is not None and hexint(receipt.get("blockNumber", "0x0")) != expected_block: raise ValueError("receipt block mismatch")
    if expected_block_hash and str(receipt.get("blockHash", "")).lower() != expected_block_hash.lower(): raise ValueError("receipt block hash mismatch")
    if expected_index is not None and hexint(receipt.get("transactionIndex", "0x-1")) != expected_index: raise ValueError("receipt transaction index mismatch")
    if tx is not None and (h != str(tx.get("hash", "")).lower() or hexint(tx.get("transactionIndex", "0x-1")) != expected_index): raise ValueError("transaction identity mismatch")
    if tx is not None and (str(tx.get("from", "")).lower() != str(receipt.get("from", "")).lower() or tx.get("to") != receipt.get("to") or hexint(tx.get("value", "0x0")) != hexint(trace.get("value", "0x0"))): raise ValueError("transaction endpoints/value do not bind to receipt and trace")
    status = hexint(receipt.get("status", "0x-1"))
    if status not in (0, 1): raise ValueError("invalid receipt status")
    if (status == 0) != bool(trace.get("error")): raise ValueError("receipt status and root trace success/revert contradict")
    _valid_logs(receipt)
    sender, recipient = str(receipt.get("from", "")).lower(), str(receipt.get("to", "")).lower()
    if not sender or not recipient: raise ValueError("receipt endpoint missing")
    out = {"from": {}, "to": {}, "native_wei": {"from": None, "to": None}, "fee_wei": None, "l1_fee_wei": None, "unknown": []}
    endpoint_roles = (("from", sender),) if sender == recipient else (("from", sender), ("to", recipient))
    if status == 0:
        if receipt.get("logs"): raise ValueError("failed receipt contains logs")
        out["unknown"].append("failed_tx_execution_flows_zero_by_receipt_status")
    else:
        # ERC20 Transfer is authoritative for asset flow. Wrap events are a consistency
        # witness; when a nonstandard wrapper emits only Deposit/Withdrawal, retain that
        # event as an asset delta and mark wrapper identity UNKNOWN.
        wrap_events = []
        for log in receipt["logs"]:
            topics = log.get("topics", [])
            if topics and str(topics[0]).lower() in (DEPOSIT, WITHDRAWAL):
                if len(topics) != 2: raise ValueError("malformed wrapper event topics")
                wrap_events.append((str(topics[0]).lower(), str(log.get("address", "")).lower(), _address(topics[1]), hexint(log.get("data", "0x"))))
        seen_transfers = set()
        for log in receipt["logs"]:
            topics = log.get("topics", [])
            if not topics or str(topics[0]).lower() != TRANSFER: continue
            if len(topics) != 3: raise ValueError("malformed ERC20 Transfer topics")
            token = str(log.get("address", "")).lower()
            src, dst = _address(topics[1]), _address(topics[2])
            amount = hexint(log.get("data", "0x"))
            if src == "0x" + "0" * 40: seen_transfers.add((DEPOSIT, token, dst, amount))
            if dst == "0x" + "0" * 40: seen_transfers.add((WITHDRAWAL, token, src, amount))
            for key, owner in endpoint_roles:
                delta = (amount if dst == owner else 0) - (amount if src == owner else 0)
                if delta: out[key][token] = out[key].get(token, 0) + delta
        for event, token, account, amount in wrap_events:
            out["unknown"].append("wrap_emitter_identity_unverified")
            if (event, token, account, amount) in seen_transfers: continue
            for key, owner in endpoint_roles:
                if account == owner:
                    delta = amount if event == DEPOSIT else -amount
                    out[key][token] = out[key].get(token, 0) + delta
        # callTracer value on CALL/CREATE-family frames moves native balance. DELEGATECALL,
        # CALLCODE and STATICCALL inherit or inspect context and are not transfers.
        root_error = bool(trace.get("error"))
        root_type = str(trace.get("type", "CALL")).upper()
        root_value = trace.get("value")
        if root_error:
            out["unknown"].append("root_trace_failed")
        elif root_type not in ("CALL", "CREATE", "CREATE2"):
            out["unknown"].append("unsupported_root_trace_type")
        elif root_value is None:
            out["unknown"].append("root_native_value_missing")
        else:
            root_from, root_to = str(trace.get("from", "")).lower(), str(trace.get("to", recipient)).lower()
            val = hexint(root_value)
            if root_from != sender or (recipient and root_to != recipient): raise ValueError("root trace endpoints mismatch receipt")
            txvalue = hexint(tx.get("value", "0x0")) if tx else val
            if val != txvalue: raise ValueError("root trace value mismatch transaction")
            nf, nt = (-val if root_from == sender else 0), (val if root_to == recipient and sender != recipient else 0)
            def walk(frame):
                nonlocal nf, nt
                for child in frame.get("calls", []) or []:
                    if child.get("error"): continue  # reverted ancestor suppresses its entire subtree
                    kind = str(child.get("type", "")).upper()
                    if kind in ("CALL", "CREATE", "CREATE2", "SELFDESTRUCT"):
                        if child.get("value") is None: out["unknown"].append("child_native_value_missing")
                        else:
                            value = hexint(child["value"]); src = str(child.get("from", "")).lower(); dst = str(child.get("to", "")).lower()
                            if src == sender: nf -= value
                            if dst == sender: nf += value
                            if sender != recipient:
                                if src == recipient: nt -= value
                                if dst == recipient: nt += value
                    # Delegate/callcode/staticcall value fields are not balance movements.
                    walk(child)
            walk(trace)
            out["native_wei"] = {"from": nf, "to": nt}
    if receipt.get("gasUsed") is not None and receipt.get("effectiveGasPrice") is not None:
        out["fee_wei"] = hexint(receipt["gasUsed"]) * hexint(receipt["effectiveGasPrice"])
    else: out["unknown"].append("fee_missing")
    if receipt.get("l1Fee") is not None: out["l1_fee_wei"] = hexint(receipt["l1Fee"])
    else: out["unknown"].append("l1_fee_missing_or_chain_rule_unverified")
    for key in ("from", "to"):
        out[key] = {token:amount for token,amount in out[key].items() if amount != 0}
    return out


class Collector:
    """Serial RPC collector with append-only fsynced journal and immutable raw files."""
    def __init__(self, out, cap=3000, timeout=30, endpoint=RPC, prior_requests=OLD_REQUEST_RESERVE,
                 prior_bytes=OLD_BYTES_RESERVE, run_id=None):
        self.out = Path(out); self.out.mkdir(parents=True, exist_ok=True)
        parsed = urllib.parse.urlparse(endpoint)
        if parsed.scheme != "http" or parsed.hostname != "192.168.3.111" or parsed.port != 8547 or parsed.path not in ("", "/") or parsed.username or parsed.password:
            raise ValueError("RPC endpoint must be the authorized MacLAN home node URL")
        self.endpoint = endpoint.rstrip("/")
        if timeout <= 0 or timeout > 30: raise ValueError("timeout must be 1..30 seconds")
        self.timeout = timeout; self.cap = min(int(cap), MAX_REQUESTS)
        self.ledger = self.out / "rpc_ledger.jsonl"; self.checkpoint = self.out / "checkpoint.json"
        self.lockfile = self.out / "collector.lock"; self.lock = self.lockfile.open("a+")
        try: fcntl.flock(self.lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError: raise RuntimeError("another collector owns this run directory")
        self.run_id = run_id or f"{time.time_ns()}-{os.getpid()}"
        self.count = int(prior_requests); self.raw = int(prior_bytes); self.next_id = 1
        if self.ledger.exists():
            # Count every pre-dispatch, including an orphan with no post record.
            for line in self.ledger.read_text().splitlines():
                row = json.loads(line)
                if row.get("run_id") == self.run_id:
                    self.count += row.get("dispatch") == "pre"
                    self.next_id = max(self.next_id, int(row.get("id", 0)) + 1)
                    if row.get("dispatch") == "post": self.raw += int(row.get("response_bytes", 0))
        if self.count >= self.cap:
            self.lock.close()
            raise RuntimeError("conservative request cap already exhausted")

    def close(self):
        if not self.lock.closed:
            fcntl.flock(self.lock, fcntl.LOCK_UN); self.lock.close()

    def __del__(self):
        try: self.close()
        except Exception: pass

    def _journal(self, row):
        with self.ledger.open("a") as f:
            f.write(json.dumps(row, sort_keys=True, separators=(",", ":")) + "\n"); f.flush(); os.fsync(f.fileno())

    def call(self, method, params):
        if method not in ALLOWED_METHODS: raise RuntimeError("method is not allowlisted")
        if method == "eth_getLogs":
            flt = params[0]; start, end = hexint(flt["fromBlock"]), hexint(flt["toBlock"])
            if end < start or end - start + 1 > 5000: raise RuntimeError("eth_getLogs range exceeds 5000 blocks")
        if method == "debug_traceBlockByNumber":
            if len(params) != 2 or params[1] != {"tracer": "callTracer"}: raise RuntimeError("trace must request one block with callTracer")
        if self.count >= self.cap: raise RuntimeError("conservative request cap reached before dispatch")
        rid = self.next_id; self.next_id += 1; self.count += 1
        req = {"jsonrpc": "2.0", "id": rid, "method": method, "params": params}
        body = json.dumps(req, separators=(",", ":")).encode()
        base = {"run_id": self.run_id, "id": rid, "method": method, "params": params, "request_sha256": sha(body), "dispatch_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
        self._journal({**base, "dispatch": "pre"})
        status = None; response = b""; parsed = None; err = None; original_bytes = None; truncated = False
        try:
            q = urllib.request.Request(self.endpoint, data=body, headers={"Content-Type": "application/json"})
            try:
                with urllib.request.urlopen(q, timeout=self.timeout) as r:
                    status = r.status; original_bytes = int(r.headers.get("Content-Length")) if r.headers.get("Content-Length", "").isdigit() else None
                    response = r.read(16 * 1024 * 1024 + 1)
            except urllib.error.HTTPError as e:
                status = e.code; original_bytes = int(e.headers.get("Content-Length")) if e.headers.get("Content-Length", "").isdigit() else None
                response = e.read(16 * 1024 * 1024 + 1); err = {"http_status": status}
            if len(response) > 16 * 1024 * 1024:
                err = {"type": "oversize", "limit": 16777216}; truncated = True
            self.raw += len(response)
            rawpath = self.out / f"{self.run_id}_{rid:05d}_{method}.body"
            if self.raw > MAX_RESPONSE: err = {"type": "raw_budget_exceeded"}
            if len(response) <= 16 * 1024 * 1024:
                fd = os.open(rawpath, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                with os.fdopen(fd, "wb") as f: f.write(response); f.flush(); os.fsync(f.fileno())
            if err is None:
                try: parsed = json.loads(response)
                except Exception as e: err = {"type": "invalid_json", "message": str(e)}
            if parsed is not None and parsed.get("id") != rid: err = {"type": "response_id_mismatch", "got": parsed.get("id")}
            if parsed is not None and "error" in parsed: err = {"rpc_error": parsed["error"]}
        except Exception as e:
            err = err or {"type": type(e).__name__, "message": str(e)}; rawpath = None
        post = {**base, "dispatch": "post", "http_status": status, "response_id": parsed.get("id") if parsed else None,
                "error": err, "response_sha256": sha(response) if response else None, "response_bytes": len(response), "response_bytes_original": original_bytes, "response_truncated": truncated,
                "raw_path": str(rawpath) if rawpath else None, "response_exists": bool(rawpath), "output_files": [str(rawpath)] if rawpath else []}
        self._journal(post)
        checkpoint = {"run_id": self.run_id, "dispatches_including_prior_reserve": self.count, "request_id_counter": self.next_id - 1,
                     "raw_response_bytes_including_prior_reserve": self.raw, "last_method": method, "last_id": rid, "last_error": err}
        atomic_json(self.checkpoint, checkpoint)
        if err:
            if status == 429: raise RuntimeError("HTTP 429 stop; no fallback")
            raise RuntimeError(f"RPC {method} failed: {err}")
        return parsed["result"]


def scan_block(c, number, window):
    block = c.call("eth_getBlockByNumber", [hex(number), True])
    if hexint(block["number"]) != number: raise ValueError("returned block number mismatch")
    logs = c.call("eth_getLogs", [{"fromBlock": hex(number), "toBlock": hex(number), "topics": [list(SWAP_TOPICS)]}])
    bytx = {}; topic_counts = {}
    seen_log_indexes = set(); previous_log_index = -1
    for log in logs:
        log_index = hexint(log["logIndex"])
        if log_index in seen_log_indexes or log_index <= previous_log_index: raise ValueError("duplicate or reordered canonical log index")
        seen_log_indexes.add(log_index)
        previous_log_index = log_index
        if str(log.get("blockHash", "")).lower() != block["hash"].lower() or hexint(log["blockNumber"]) != number: raise ValueError("noncanonical swap log block binding")
        idx = hexint(log["transactionIndex"]); tx = block["transactions"][idx]
        if str(tx["hash"]).lower() != str(log["transactionHash"]).lower(): raise ValueError("swap log tx/index binding mismatch")
        topic = log["topics"][0].lower(); topic_counts[topic] = topic_counts.get(topic, 0) + 1
        bytx.setdefault(tx["hash"].lower(), []).append({"topic": topic, "protocol_topic_class":classify_swap_topic(topic), "emitter": log["address"].lower(), "log_index": log_index, "raw_log":log})
    candidates = {h: events for h, events in bytx.items() if len(events) >= 2}
    if not candidates:
        return {"window": window, "block": number, "block_hash": block["hash"], "transactions": len(block["transactions"]), "swap_logs": sum(map(len, bytx.values())), "topic_counts":topic_counts,"candidate_txs_ge2": 0, "processed": True}
    traces = c.call("debug_traceBlockByNumber", [hex(number), {"tracer": "callTracer"}])
    verify_trace_order(block, traces)
    results = []
    for txhash, events in candidates.items():
        txi = next(i for i, t in enumerate(block["transactions"]) if t["hash"].lower() == txhash)
        tx = block["transactions"][txi]; receipt = c.call("eth_getTransactionReceipt", [txhash]); trace = traces[txi].get("result", {})
        events = verify_swap_receipt_logs(receipt, events)
        flows = signed_asset_flows(receipt, trace, txhash, number, block["hash"], txi, tx)
        results.append({"tx_hash": txhash, "transaction_index": txi, "swap_events": events, "protocol_evidence": "event topic plus emitter only; factory/deployment proof not collected", "flows": flows,
                        "usd_pnl": "UNKNOWN", "strict_realized_cash_pnl": "UNKNOWN"})
    return {"window": window, "block": number, "block_hash": block["hash"], "transactions": len(block["transactions"]), "swap_logs": sum(map(len, bytx.values())), "topic_counts":topic_counts,"candidate_txs_ge2": len(candidates), "cases": results, "processed": True}


def _call_key(method, params):
    return method + "\n" + json.dumps(params, sort_keys=True, separators=(",", ":"))


def replay_run(out):
    """Rebuild the sample findings offline from this run's HTTP bodies and verify hashes."""
    out=Path(out); manifest=json.loads((out/"manifest.json").read_text()); plan=json.loads((out/"plan.json").read_text())
    if manifest["source_sha256"] != sha(Path(__file__).read_bytes()): raise ValueError("source SHA differs from collection run")
    run_id=manifest["run_id"]; ledger=[json.loads(x) for x in (out/"rpc_ledger.jsonl").read_text().splitlines() if json.loads(x).get("run_id")==run_id]
    pres={}; posts={}
    for row in ledger:
        target=pres if row["dispatch"]=="pre" else posts
        if row["id"] in target: raise ValueError("duplicate request ID in replay ledger")
        target[row["id"]]=row
    if set(pres)!=set(posts): raise ValueError("orphan request pre/post row; replay cannot assert completeness")
    responses={}
    verified_files=0
    for rid, pre in pres.items():
        post=posts[rid]
        if pre["method"]!=post["method"] or pre["params"]!=post["params"] or pre["request_sha256"]!=post["request_sha256"]: raise ValueError("pre/post request binding mismatch")
        req=json.dumps({"jsonrpc":"2.0","id":rid,"method":pre["method"],"params":pre["params"]},separators=(",", ":")).encode()
        if sha(req)!=pre["request_sha256"]: raise ValueError("request body SHA mismatch")
        if post.get("error") or not post.get("raw_path"): raise ValueError("request response unavailable/errored")
        raw=Path(post["raw_path"]).read_bytes()
        if len(raw)!=post["response_bytes"] or sha(raw)!=post["response_sha256"]: raise ValueError("raw response body tampered or incomplete")
        envelope=json.loads(raw)
        if envelope.get("id")!=rid or envelope.get("error") or "result" not in envelope: raise ValueError("raw JSON-RPC response ID/result invalid")
        responses.setdefault(_call_key(pre["method"],pre["params"]),[]).append(envelope["result"]); verified_files+=1
    class Replay:
        def call(self,method,params):
            key=_call_key(method,params); values=responses.get(key,[])
            if not values: raise ValueError(f"no raw response for replay call {method} {params}")
            return values.pop(0)
    actual=[]
    for item in plan["sample_blocks"]:
        actual.append(scan_block(Replay(),item["block"],item["window"]))
    if actual != manifest["findings"]: raise ValueError("offline replay findings differ from manifest")
    result={"run_id":run_id,"status":"raw replay verified","responses_verified":verified_files,"sample_blocks":len(actual),"candidate_cases":sum(len(x.get("cases",[])) for x in actual),"source_sha256":manifest["source_sha256"],"manifest_sha256":sha((out/"manifest.json").read_bytes())}
    atomic_json(out/"replay.json",result)
    return result


def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--out", required=True); ap.add_argument("--cap", type=int, default=3000); ap.add_argument("--endpoint", default=os.environ.get("RH_RPC_ENDPOINT", RPC)); ap.add_argument("--recent-blocks", type=int, default=1); ap.add_argument("--replay", action="store_true"); args = ap.parse_args()
    if args.replay:
        print(json.dumps(replay_run(args.out),indent=2)); return
    if not 1 <= args.recent_blocks <= 20: raise SystemExit("recent-blocks must be 1..20 for a bounded pilot")
    out = Path(args.out); out.mkdir(parents=True, exist_ok=True)
    c = Collector(out, args.cap, 30, args.endpoint)
    try: chain = require_chain_id(c.call("eth_chainId", []))
    except ValueError as e: raise SystemExit(str(e))
    frozen_plan_path=out/"plan.json"
    frozen_plan=json.loads(frozen_plan_path.read_text()) if frozen_plan_path.exists() else None
    anchor_path=out/"head_anchor.json"
    anchor=json.loads(anchor_path.read_text()) if anchor_path.exists() else None
    head = frozen_plan["head_number"] if frozen_plan else (anchor["head_number"] if anchor else hexint(c.call("eth_blockNumber", [])))
    headblock = c.call("eth_getBlockByNumber", [hex(head), False]); ts = hexint(headblock["timestamp"]); cutoff = ts - 7 * 86400
    if (frozen_plan and headblock["hash"] != frozen_plan["head_hash"]) or (anchor and headblock["hash"] != anchor["head_hash"]):
        raise SystemExit("frozen safe head hash changed; stop and use a new output directory")
    if not anchor:
        anchor={"chain_id":chain,"head_number":head,"head_hash":headblock["hash"],"head_timestamp":ts}
        atomic_json(anchor_path,anchor)
    lo, hi = 0, head
    while lo < hi:
        mid = (lo + hi) // 2; b = c.call("eth_getBlockByNumber", [hex(mid), False])
        if hexint(b["timestamp"]) < cutoff: lo = mid + 1
        else: hi = mid
    start = lo; first = c.call("eth_getBlockByNumber", [hex(start), False]); wall = int(time.time())
    basis = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T010_seg6_extraction/basis_final_six_segments.jsonl")
    segments = [(81709409,81850663),(81851932,81992693),(81993884,82133809),(82134989,82274241),(82275382,82415567),(82416735,82503784)]
    # Deterministic midpoint sampling gives every disjoint legacy segment one actual block.
    choices = [("p3_seg%d" % i, (a+b)//2) for i,(a,b) in enumerate(segments,1)]
    choices.append(("recent_7d_by_safehead", max(start, head-args.recent_blocks+1)))
    findings=[]; processed=[]; errors=[]
    plan_path=out/"plan.json"
    plan={"chain_id":chain,"head_number":head,"head_hash":headblock["hash"],"head_timestamp":ts,"recent_from":start,"segments":segments,"sample_blocks":[{"window":w,"block":n} for w,n in choices],"source_sha256":sha(Path(__file__).read_bytes())}
    if plan_path.exists():
        frozen=json.loads(plan_path.read_text())
        if frozen != plan: raise SystemExit("existing frozen plan differs; use a new repair-out for a new scope")
    else:
        atomic_json(plan_path, plan)
    coverage_path=out/"coverage_checkpoint.json"
    if coverage_path.exists():
        previous=json.loads(coverage_path.read_text())
        if previous.get("plan_sha256") != sha(json.dumps(plan,sort_keys=True).encode()): raise SystemExit("coverage checkpoint plan hash mismatch")
        findings=previous.get("findings",[]); processed=previous.get("processed",[])
    done={(x["window"],x["block"]) for x in processed}
    for window, number in choices:
        if (window,number) in done: continue
        try:
            row=scan_block(c, number, window); findings.append(row); processed.append({"window":window,"from_block":number,"to_block":number,"transactions":row["transactions"],"candidate_txs_ge2":row["candidate_txs_ge2"]})
            atomic_json(coverage_path,{"plan_sha256":sha(json.dumps(plan,sort_keys=True).encode()),"processed":processed,"findings":findings,"unknown_sample_points":[x for x in plan["sample_blocks"] if (x["window"],x["block"]) not in {(p["window"],p["from_block"]) for p in processed}]})
        except Exception as e:
            errors.append({"window":window,"block":number,"error":f"{type(e).__name__}: {e}"}); break
    full_requested=[{"window":"p3_seg%d"%i,"from_block":a,"to_block":b} for i,(a,b) in enumerate(segments,1)]+[{"window":"recent_7d_by_safehead","from_block":start,"to_block":head}]
    unknown=[]
    for target in full_requested:
        points=sorted(p["from_block"] for p in processed if p["window"]==target["window"])
        cursor=target["from_block"]
        for point in points:
            if cursor < point: unknown.append({"window":target["window"],"from_block":cursor,"to_block":point-1})
            cursor=max(cursor,point+1)
        if cursor <= target["to_block"]: unknown.append({"window":target["window"],"from_block":cursor,"to_block":target["to_block"]})
    code=Path(__file__).read_bytes(); cfg={"endpoint":c.endpoint,"chain_id":4663,"request_cap":args.cap,"prior_request_reserve":OLD_REQUEST_RESERVE,"prior_bytes_reserve":OLD_BYTES_RESERVE,"recent_blocks":args.recent_blocks,"batching":False,"inflight":1,"max_getlogs_blocks":5000,"trace":"one block callTracer"}
    topic_totals={}
    for finding in findings:
        for topic,n in finding.get("topic_counts",{}).items(): topic_totals[topic]=topic_totals.get(topic,0)+n
    manifest={"run_id":c.run_id,"created_utc":time.strftime("%Y-%m-%dT%H:%M:%SZ",time.gmtime()),"source_sha256":sha(code),"replay_command":f"python3 tools/onchain_research/gen_gh_rh_incumbent.py --out '{out}' --cap {args.cap} --recent-blocks {args.recent_blocks}","config":cfg,"config_sha256":sha(json.dumps(cfg,sort_keys=True).encode()),
      "input_basis":{"path":str(basis),"sha256":sha(basis.read_bytes()),"segments":segments,"note":"six non-contiguous windows; sampled independently, never joined across gaps"},
      "head":{"chain_id":chain,"number":head,"hash":headblock["hash"],"timestamp":ts,"wallclock":wall,"staleness_seconds":wall-ts,"safehead_recent_7d":{"requested_from":start,"requested_to":head,"requested_timestamp_from":hexint(first["timestamp"]),"requested_timestamp_to":ts,"coverage":"sampled only; not complete; wall-clock tail uncovered"}},
      "coverage":{"requested_full_scope":full_requested,"sample_plan":plan["sample_blocks"],"processed":processed,"skipped":[],"unknown_ranges":unknown,"errors":errors,"counts":{"sampled_blocks_requested":len(choices),"sampled_blocks_processed":len(processed),"transaction_count":sum(x["transactions"] for x in findings),"canonical_swap_logs":sum(x["swap_logs"] for x in findings),"candidate_transactions_ge2_swaps":sum(x["candidate_txs_ge2"] for x in findings),"candidate_cases_reconciled":sum(len(x.get("cases",[])) for x in findings)}},
      "findings":findings,"protocol_strata":{"sample_topic_counts":topic_totals,"strata":[{"name":"UniswapV3","status":"UNKNOWN deployment proof","topic_family":"v3/slipstream/algebra shared signature"},{"name":"Slipstream","status":"UNKNOWN deployment proof","topic_family":"distinct known signature is type-only evidence"},{"name":"Algebra","status":"UNKNOWN deployment proof","topic_family":"v3/slipstream/algebra shared signature"},{"name":"V4 no-hook","status":"UNKNOWN factory and hook proof","topic_family":"V4 signature candidate"},{"name":"V4 hooked","status":"UNKNOWN factory and hook proof","topic_family":"V4 signature candidate"},{"name":"V2","status":"event signature only; deployment proof UNKNOWN","topic_family":"V2 signature"},{"name":"UNKNOWN","status":"unmatched or unproven emitter remains UNKNOWN"}],"pool_metadata":"UNKNOWN","weekly_usd_volume":"UNKNOWN","capture_denominator":"UNKNOWN"},"economics":{"strict_realized_cash_pnl":"UNKNOWN","weekly_usd_volume":"UNKNOWN","capture_denominator":"UNKNOWN","incumbent_beneficiary":"UNKNOWN","G015":"UNKNOWN"},"inherited_P3_baseline":{"tx":14458,"priced":14278,"unknown":180,"net_usd_estimate":2450.61,"gross_usd_estimate":2722.23,"reconciled_full_subset":False},"limitations":["pilot sample is not full P3 or seven-day census","candidate means >=2 canonical Swap logs, not closed arbitrage","protocol deployment/factory and V4 hook proof unresolved","no same-block token prices or settlement proof; inventory MTM is not realized cash PnL","owner of recipient contract not proven","foreign concurrent RPC count unverified; own collector serial with one inflight"]}
    p=out/"manifest.json"
    summary={"manifest":str(p),"requests_used_including_reserve":c.count,"raw_bytes_including_reserve":c.raw,"coverage":manifest["coverage"],"head":manifest["head"]}
    manifest["stdout_summary_sha256"]=sha((json.dumps(summary,indent=2)+"\n").encode())
    atomic_json(p,manifest); atomic_json(out/"stdout.json",summary)
    print(json.dumps(summary,indent=2))

if __name__ == "__main__": main()
