#!/usr/bin/env python3
"""Materialize a T006 remote_reader.py JSONL stream as a local snapshot.

No SSH/RPC is started implicitly. Optional RPC enrichment is explicit and uses
only the fixed T006 allowlist, at no more than 10 calls/second.
"""
import argparse
import base64
import hashlib
import glob
import json
import os
import re
import shutil
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
ALLOWED_RPC = {"eth_getTransactionReceipt", "eth_getBlockByNumber", "eth_getLogs", "eth_getTransactionByHash"}
SWAP_TOPICS = [
    "0xd78ad95fa46c994b6551d0da85fc275fe613ce37657fb8d5e3d130840159d822",
    "0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67",
    "0x40e9cecb9f5f1f1c5b9c97dec2917b7ee92e57ba5563708daca94dd84ad7112f",
    "0x19b47279256b2a23a1665c810c8d55a1758940ee09377d4f8d26497a3577dc83",
]
V2V3_SWAP_TOPICS = [SWAP_TOPICS[0], SWAP_TOPICS[1], SWAP_TOPICS[3]]
V4_SWAP_TOPIC = SWAP_TOPICS[2]
V4_POOL_MANAGER = "0x8366a39cc670b4001a1121b8f6a443a643e40951"
SENSITIVE = re.compile(r"private_?key|mnemonic|seed|password|api_?key|bearer|access_?token|secret", re.I)


def competition_block_numbers(quote_block, landing_block):
    """Return up to four qb-window blocks and always include the receipt block."""
    last_window = min(landing_block, quote_block + 3)
    numbers = list(range(quote_block, last_window + 1)) if last_window >= quote_block else []
    clipped = landing_block > quote_block + 3
    if landing_block not in numbers:
        numbers.append(landing_block)
    return numbers, clipped


def build_log_filters(block_number, pools):
    """Split V2/V3 pool addresses from V4 pool IDs using PoolManager topic1."""
    addresses = sorted({x.lower() for x in pools if len(x) == 42})
    pool_ids = sorted({x.lower() for x in pools if len(x) == 66})
    filters = []
    if addresses:
        filters.append(("v2v3", {"fromBlock":hex(block_number),"toBlock":hex(block_number),"address":addresses,"topics":[V2V3_SWAP_TOPICS]}))
    if pool_ids:
        filters.append(("v4", {"fromBlock":hex(block_number),"toBlock":hex(block_number),"address":V4_POOL_MANAGER,"topics":[V4_SWAP_TOPIC,pool_ids]}))
    return filters


def validate_rpc_endpoint(endpoint):
    from urllib.parse import urlsplit
    u = urlsplit(endpoint)
    if (u.scheme not in ("http", "https") or not u.hostname or u.username or u.password
            or u.hostname.lower() not in ("127.0.0.1", "localhost", "::1") or u.port != 8547):
        raise ValueError("RPC endpoint must be an explicit loopback:8547 URL with no embedded credentials")
    return endpoint


def compact_block_transactions(transactions):
    """Retain placement and calldata evidence, omitting nonce/value/balance fields."""
    out = []
    for i, tx in enumerate(transactions or []):
        if isinstance(tx, dict):
            out.append({"hash":tx.get("hash"),"transactionIndex":tx.get("transactionIndex",hex(i)),"from":tx.get("from"),"to":tx.get("to"),"input":tx.get("input",tx.get("data"))})
        elif isinstance(tx, str):
            out.append({"hash":tx,"transactionIndex":hex(i)})
    return out


def allowed_rel(s):
    p = Path(s)
    if p.is_absolute() or ".." in p.parts:
        return False
    return (len(p.parts) == 4 and p.parts[0] == "run" and p.parts[1] in ("canary", "window")
            and ((p.parts[2] == "state" and p.name in ("events.jsonl", "ctl_trace.jsonl"))
                 or (p.parts[2] == "diag" and (p.name == "blockfinal_timing.jsonl" or re.fullmatch(r"engine_diag.*\.jsonl", p.name))))
            or (len(p.parts) == 3 and p.parts[:2] == ("run", "canary") and p.name == "engine.log")
            or (len(p.parts) == 3 and p.parts[:2] == ("run", "window") and p.name == "engine.log")
            or (len(p.parts) == 4 and p.parts[0] == "run" and p.parts[1] in ("canary", "window") and p.parts[2] == "bridge_out" and p.name == "runner_orders.jsonl")
            or p.as_posix() == "bridge-state/ledger/receipt_ledger.jsonl")


def jsonl_lines(path):
    try:
        with open(path, "r", encoding="utf-8") as f:
            for no, line in enumerate(f, 1):
                if not line.strip():
                    continue
                try:
                    yield json.loads(line)
                except ValueError:
                    continue
    except OSError:
        return


def rpc_enrich(snapshot, endpoint, pools, max_orders):
    if not endpoint or not pools:
        return {"enabled": False, "reason": "RPC requires explicit --rpc-url and at least one --pool"}
    validate_rpc_endpoint(endpoint)
    if len(pools) > 500 or any(not re.fullmatch(r"0x[0-9a-fA-F]{40}|0x[0-9a-fA-F]{64}", x) for x in pools):
        raise ValueError("pool inputs must be at most 500 explicit 20-byte addresses or 32-byte IDs")
    orders = {}
    for stage in ("canary", "window"):
        base = snapshot / "files" / "run" / stage
        candidates = [base / "state" / "events.jsonl", base / "state" / "ctl_trace.jsonl", base / "bridge_out" / "runner_orders.jsonl"]
        for p in candidates:
            for e in jsonl_lines(p):
                msg = e.get("message") or e.get("msg")
                if isinstance(msg, str):
                    try: msg = json.loads(msg)
                    except ValueError: msg = {}
                if not isinstance(msg, dict): msg = {}
                x = dict(msg); x.update(e)
                typ = x.get("event_type") or x.get("msg_type") or msg.get("type")
                sent = typ == "order_sent" or (p.name == "runner_orders.jsonl" and x.get("outcome") == "sent")
                h = x.get("tx_hash")
                qb = x.get("quote_block") or x.get("head_block_at_send")
                if sent and isinstance(h, str) and re.fullmatch(r"0x[0-9a-fA-F]{64}", h) and qb is not None:
                    try: orders[h.lower()] = int(qb, 16) if isinstance(qb, str) else int(qb)
                    except (ValueError, TypeError): pass
    out = snapshot / "rpc"
    out.mkdir(exist_ok=True)
    records = {name: open(out / name, "w", encoding="utf-8") for name in ("receipts.jsonl", "blocks.jsonl", "trigger_logs.jsonl")}
    try:
        base_total = json.loads((snapshot / "manifest.json").read_text()).get("total_stored_bytes", 0)
    except (OSError, ValueError):
        base_total = 0
    rpc_budget = max(0, 256 * 1024 * 1024 - int(base_total or 0))
    rpc_bytes = 0; rpc_truncated = False; orders_queried = 0
    def write_record(name, obj):
        nonlocal rpc_bytes, rpc_truncated
        line = json.dumps(obj, separators=(",", ":"), ensure_ascii=False) + "\n"
        n = len(line.encode("utf-8"))
        if rpc_bytes + n > rpc_budget:
            rpc_truncated = True
            return False
        records[name].write(line); rpc_bytes += n
        return True
    last = 0.0; calls = 0
    def call(method, params):
        nonlocal last, calls
        if method not in ALLOWED_RPC:
            raise ValueError("RPC method is outside T006 allowlist")
        wait = 0.1 - (time.monotonic() - last)
        if wait > 0: time.sleep(wait)
        body = json.dumps({"jsonrpc":"2.0", "id":calls + 1, "method":method, "params":params}).encode()
        req = urllib.request.Request(endpoint, data=body, headers={"Content-Type":"application/json"})
        with urllib.request.urlopen(req, timeout=10) as response:
            ans = json.load(response)
        last = time.monotonic(); calls += 1
        return ans.get("result"), ans.get("error")
    try:
        selected = list(orders.items())[:max_orders]
        for tx_hash, qb in selected:
            if rpc_truncated: break
            orders_queried += 1
            try:
                receipt, error = call("eth_getTransactionReceipt", [tx_hash])
                if isinstance(receipt, dict):
                    receipt = {k:receipt.get(k) for k in ("transactionHash","status","blockNumber","transactionIndex","gasUsed","effectiveGasPrice","cumulativeGasUsed","logs")}
                if not write_record("receipts.jsonl", {"tx_hash":tx_hash,"method":"eth_getTransactionReceipt","result":receipt,"error":error}): break
                if not isinstance(receipt, dict) or not receipt.get("blockNumber"):
                    continue
                landing = int(receipt["blockNumber"], 16)
                block_numbers, truncated = competition_block_numbers(qb, landing)
                for bn in block_numbers:
                    block, err = call("eth_getBlockByNumber", [hex(bn), True])
                    txs = compact_block_transactions(block.get("transactions")) if isinstance(block, dict) else []
                    if not write_record("blocks.jsonl", {"order_tx_hash":tx_hash,"quote_block":qb,"number":bn,"hash":block.get("hash") if isinstance(block,dict) else None,"transactions":txs,"truncated_after_qb_plus_3":truncated,"landing_block":landing,"range_role":"landing_required" if bn == landing and (truncated or landing < qb) else "qb_window","error":err}): break
                    for filter_kind, filt in build_log_filters(bn, pools):
                        logs, lerr = call("eth_getLogs", [filt])
                        for lg in logs or []:
                            # Keep evidence needed for pool/tx position matching only.
                            if not write_record("trigger_logs.jsonl", {"order_tx_hash":tx_hash,"block":bn,"filter_kind":filter_kind,"address":lg.get("address"),"topics":lg.get("topics"),"transactionHash":lg.get("transactionHash"),"transactionIndex":lg.get("transactionIndex"),"logIndex":lg.get("logIndex"),"error":lerr}): break
                        if rpc_truncated: break
                    if rpc_truncated: break
            except (OSError, ValueError, urllib.error.URLError, TimeoutError) as exc:
                write_record("receipts.jsonl", {"tx_hash":tx_hash,"error_type":type(exc).__name__})
    finally:
        for f in records.values(): f.close()
    return {"enabled": True, "scope_label":"explicitallow_T006", "orders_found": len(orders), "orders_queried": orders_queried, "rpc_calls": calls, "rpc_stored_bytes": rpc_bytes, "rpc_truncated_at_snapshot_budget": rpc_truncated, "max_rps": 10, "endpoint_policy":"explicit loopback:8547 only; no default endpoint", "methods": sorted(ALLOWED_RPC), "block_range": "up to qb..qb+3 plus landing block when outside; truncated_after_qb_plus_3 marks clipped qb window"}


def ingest(stream, out_dir):
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=False)
    (out_dir / "files").mkdir()
    active = None; active_meta = None; hashes = None; file_bytes = 0; total = 0; manifest = None
    for raw in stream:
        if not raw.strip(): continue
        rec = json.loads(raw)
        typ = rec.get("type")
        if typ == "file_start":
            rel = rec.get("path", "")
            if not allowed_rel(rel) or active is not None:
                raise ValueError("unsafe or nested file_start path")
            dest = out_dir / "files" / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            active = open(dest, "wb"); active_meta = dict(rec); hashes = hashlib.sha256(); file_bytes = 0
        elif typ == "file_chunk":
            if active is None or rec.get("path") != active_meta["path"]:
                raise ValueError("orphan/mismatched file chunk")
            b = base64.b64decode(rec.get("data_b64", ""), validate=True)
            if len(b) > 192 * 1024 or rec.get("offset") != file_bytes:
                raise ValueError("invalid chunk size or offset")
            active.write(b); hashes.update(b); total += len(b); file_bytes += len(b)
            cap = 8 * 1024 * 1024 if active_meta["path"].endswith("/events.jsonl") else 32 * 1024 * 1024
            if file_bytes > cap:
                raise ValueError("per-file cap exceeded")
            if total > 256 * 1024 * 1024:
                raise ValueError("snapshot exceeds 256 MiB")
        elif typ == "file_end":
            if active is None or rec.get("path") != active_meta["path"]:
                raise ValueError("orphan/mismatched file_end")
            active.close()
            if hashes.hexdigest() != active_meta.get("sha256"):
                raise ValueError("file checksum mismatch")
            if file_bytes != active_meta.get("stored_bytes"):
                raise ValueError("stored_bytes does not match received chunks")
            active = None
        elif typ == "manifest":
            if active is not None: raise ValueError("manifest inside open file")
            manifest = rec
        elif typ in ("snapshot_start",):
            continue
        else:
            raise ValueError("unknown stream record type")
    if active is not None or manifest is None:
        raise ValueError("incomplete snapshot stream; no complete manifest")
    manifest["materialized_total_bytes"] = total
    manifest["materialized_utc"] = datetime.now(timezone.utc).isoformat()
    tmp = out_dir / "manifest.json"
    tmp.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return manifest


def offline(source, out_dir):
    """Materialize a fixture laid out as the remote relative paths under source."""
    source = Path(source)
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=False)
    files_dir = out_dir / "files"; files_dir.mkdir()
    manifest = {"type":"manifest","schema":"t006.snapshot.v1","mode":"offline","files":[],"missing_paths":[],"not_captured_paths":[]}
    requested = [f"run/{s}/{p}" for s in ("canary","window") for p in ("state/events.jsonl","state/ctl_trace.jsonl","diag/blockfinal_timing.jsonl","engine.log","bridge_out/runner_orders.jsonl")]
    requested += ["bridge-state/ledger/receipt_ledger.jsonl"]
    for stage in ("canary", "window"):
        matches = glob.glob(str(source / "run" / stage / "diag" / "engine_diag*.jsonl"))
        if matches:
            requested.extend(os.path.relpath(p, source) for p in matches)
        else:
            manifest["missing_paths"].append(f"run/{stage}/diag/engine_diag*.jsonl")
    total = 0
    for rel in requested:
        src = source / rel
        if not src.is_file():
            manifest["missing_paths"].append(rel); continue
        if not allowed_rel(rel): continue
        data = src.read_bytes()
        limit = 8 * 1024 * 1024 if rel.endswith("/events.jsonl") else 32 * 1024 * 1024
        truncated = len(data) > limit
        if truncated:
            data = data[-limit:]
        remaining = max(0, 256 * 1024 * 1024 - total)
        if not remaining:
            manifest["not_captured_paths"].append(rel)
            continue
        if len(data) > remaining:
            data = data[:remaining]
            truncated = True
        dst = files_dir / rel; dst.parent.mkdir(parents=True, exist_ok=True); dst.write_bytes(data)
        manifest["files"].append({"path":rel,"source_bytes":src.stat().st_size,"stored_bytes":len(data),"truncated":truncated,"selection":"offline-tail" if truncated else "full","sha256":hashlib.sha256(data).hexdigest(),"missing":False})
        total += len(data)
    manifest["snapshot_truncated"] = bool(manifest["missing_paths"] or manifest["not_captured_paths"]) or any(x["truncated"] for x in manifest["files"])
    manifest["total_stored_bytes"] = total
    (out_dir / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True)+"\n", encoding="utf-8")
    return manifest


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--emit-remote-body", action="store_true", help="write remote_reader.py to stdout for ssh stdin")
    g.add_argument("--ingest", action="store_true", help="read remote JSONL stream from stdin")
    g.add_argument("--offline", metavar="FIXTURE_DIR", help="materialize local fixture paths for offline checks")
    ap.add_argument("--out-dir", help="new local snapshot directory; must not already exist")
    ap.add_argument("--rpc-url", help="explicit local/forwarded HTTP RPC endpoint; optional")
    ap.add_argument("--pool", action="append", default=[], help="explicit allowed pool address or V4 pool ID; repeatable")
    ap.add_argument("--max-orders", type=int, default=300)
    args = ap.parse_args()
    if args.emit_remote_body:
        sys.stdout.write((HERE / "remote_reader.py").read_text(encoding="utf-8")); return
    if not args.out_dir:
        ap.error("--out-dir is required for --ingest and --offline")
    if args.max_orders < 0 or args.max_orders > 300:
        ap.error("--max-orders must be between 0 and 300")
    manifest = ingest(sys.stdin, args.out_dir) if args.ingest else offline(args.offline, args.out_dir)
    if args.rpc_url:
        manifest["rpc_enrichment"] = rpc_enrich(Path(args.out_dir), args.rpc_url, args.pool, args.max_orders)
        manifest["total_stored_bytes"] = int(manifest.get("total_stored_bytes", 0)) + int(manifest["rpc_enrichment"].get("rpc_stored_bytes", 0))
        (Path(args.out_dir) / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True)+"\n", encoding="utf-8")
    print(json.dumps({"snapshot_dir":str(Path(args.out_dir).resolve()),"files":len(manifest.get("files",[])),"missing":len(manifest.get("missing_paths",[])),"truncated":manifest.get("snapshot_truncated",False),"rpc_enrichment":manifest.get("rpc_enrichment",{"enabled":False})},sort_keys=True))


if __name__ == "__main__":
    main()
