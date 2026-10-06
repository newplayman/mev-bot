#!/usr/bin/env python3
"""Record a fixed P5 correctness fixture from the local node (read-only):
per block: full block (txs), prestateTracer (non-diff, full pre-state of touched accounts/slots), receipts.
Usage: record_p5_fixture.py OUT.jsonl.gz N_BLOCKS"""
import gzip, json, sys, time, urllib.request
RPC = "http://127.0.0.1:8547"
def call(m, p):
    req = urllib.request.Request(RPC, json.dumps({"jsonrpc": "2.0", "id": 1, "method": m, "params": p}).encode(), {"content-type": "application/json"})
    r = json.load(urllib.request.urlopen(req, timeout=60))
    if "error" in r: raise RuntimeError(f"{m}: {r['error']}")
    return r["result"]
out, n = sys.argv[1], int(sys.argv[2])
head = int(call("eth_blockNumber", []), 16)
start = head - n - 5   # stay well inside the ~128-block state window
assert n <= 100, "keep inside the non-archive state window"
t0 = time.time(); txs = 0
with gzip.open(out, "wt") as f:
    f.write(json.dumps({"_meta": {"start": start, "n": n, "head_at_start": head, "chain_id": 4663, "created": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}}) + "\n")
    for b in range(start, start + n):
        h = hex(b)
        blk = call("eth_getBlockByNumber", [h, True])
        pre = call("debug_traceBlockByNumber", [h, {"tracer": "prestateTracer"}])
        diff = call("debug_traceBlockByNumber", [h, {"tracer": "prestateTracer", "tracerConfig": {"diffMode": True}}])
        rcpts = call("eth_getBlockReceipts", [h])
        txs += len(blk["transactions"])
        f.write(json.dumps({"block": b, "header": {k: v for k, v in blk.items() if k != "transactions"}, "transactions": blk["transactions"],
                            "prestate": pre, "prestate_diff": diff, "receipts": rcpts}) + "\n")
print(json.dumps({"start": start, "blocks": n, "txs": txs, "elapsed_s": round(time.time() - t0, 1), "head_after": int(call("eth_blockNumber", []), 16)}))
