#!/usr/bin/env python3
"""c2-liq: read-only. For k=0 arb txs, eth_call the same tx (from,to,input,value,gas) at parent-block state and at own-block end state."""
import csv, json, random, sys, urllib.request
RPC = "http://127.0.0.1:8547"
def rpc(m, p):
    q = urllib.request.Request(RPC, json.dumps({"jsonrpc": "2.0", "id": 1, "method": m, "params": p}).encode(), {"Content-Type": "application/json"})
    return json.load(urllib.request.urlopen(q, timeout=60))
rows = [r for r in csv.DictReader(open(sys.argv[1])) if r["dataset"] == "wd"]
random.seed(11); rows = random.sample(rows, int(sys.argv[2]))
out = []
for r in rows:
    tx = rpc("eth_getTransactionByHash", [r["tx_hash"]])["result"]; b = int(tx["blockNumber"], 16)
    call = {"from": tx["from"], "to": tx["to"], "data": tx["input"], "value": tx["value"], "gas": tx["gas"]}
    pre = rpc("eth_call", [call, hex(b - 1)]); post = rpc("eth_call", [call, hex(b)])
    out.append({"tx": r["tx_hash"], "block": b, "mech": r["mechanism_category"], "diff_index": r["diff_index"], "usd": r["profit_usd"],
                "pre_ok": "result" in pre, "post_ok": "result" in post,
                "pre_err": (pre.get("error") or {}).get("message", "")[:60], "post_err": (post.get("error") or {}).get("message", "")[:60]})
n = len(out); po = sum(o["pre_ok"] for o in out); qo = sum(o["post_ok"] for o in out)
print(json.dumps({"n": n, "pre_parent_state_success": po, "post_own_block_success": qo,
                  "by_mech": {m: [sum(1 for o in out if o["mech"] == m and o["pre_ok"]), sum(1 for o in out if o["mech"] == m)] for m in sorted({o["mech"] for o in out})}}, indent=1))
json.dump(out, open(sys.argv[3], "w"), indent=1)
