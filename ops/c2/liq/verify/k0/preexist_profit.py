#!/usr/bin/env python3
"""c2-liq: read-only. debug_traceCall (callTracer withLog) of k=0 arb txs at parent-block state vs own-block end state;
net ERC20 Transfer flow to {from,to}: positive start-asset gain with no other asset loss => opportunity pre-existed."""
import csv, json, random, sys, urllib.request
from collections import defaultdict
RPC = "http://127.0.0.1:8547"; TR = "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef"
def rpc(m, p):
    q = urllib.request.Request(RPC, json.dumps({"jsonrpc": "2.0", "id": 1, "method": m, "params": p}).encode(), {"Content-Type": "application/json"})
    return json.load(urllib.request.urlopen(q, timeout=120))
def net(trace, parts):
    n = defaultdict(int)
    def walk(c):
        for l in c.get("logs", []) or []:
            t = l.get("topics", [])
            if len(t) == 3 and t[0] == TR:
                a = int(l.get("data", "0x0"), 16); s = "0x" + t[1][-40:]; d = "0x" + t[2][-40:]; tok = l["address"].lower()
                if s in parts: n[tok] -= a
                if d in parts: n[tok] += a
        for x in c.get("calls", []) or []: walk(x)
    walk(trace); return {k: v for k, v in n.items() if v}
def verdict(n):
    if not n: return "NO_FLOW"
    pos = [k for k, v in n.items() if v > 0]; neg = [k for k, v in n.items() if v < 0]
    return "PROFIT" if pos and not neg else ("LOSS_OR_MIXED" if neg else "NO_FLOW")
rows = [r for r in csv.DictReader(open(sys.argv[1])) if r["dataset"] == sys.argv[4]]
random.seed(11); rows = random.sample(rows, min(int(sys.argv[2]), len(rows))); out = []
for r in rows:
    tx = rpc("eth_getTransactionByHash", [r["tx_hash"]])["result"]; b = int(tx["blockNumber"], 16)
    call = {"from": tx["from"], "to": tx["to"], "data": tx["input"], "value": tx["value"], "gas": tx["gas"]}
    parts = {tx["from"].lower(), tx["to"].lower()}; res = {"tx": r["tx_hash"], "mech": r["mechanism_category"], "diff_index": r["diff_index"], "usd": r["profit_usd"]}
    for tag, blk in (("pre", hex(b - 1)), ("post", hex(b))):
        t = rpc("debug_traceCall", [call, blk, {"tracer": "callTracer", "tracerConfig": {"withLog": True}}])
        tr = t.get("result") or {}
        res[tag] = "ERR" if "error" in t else ("REVERT" if tr.get("error") else verdict(net(tr, parts)))
    out.append(res)
from collections import Counter
usd=lambda o: float(o["usd"]) if o["usd"] not in ("","nan","None") else 0.0
print(json.dumps({"usd_total": round(sum(usd(o) for o in out),2), "usd_pre_profit": round(sum(usd(o) for o in out if o["pre"]=="PROFIT"),2), "n": len(out), "pre": Counter(o["pre"] for o in out), "post": Counter(o["post"] for o in out),
                  "pre_profit_by_mech": {m: f'{sum(1 for o in out if o["mech"]==m and o["pre"]=="PROFIT")}/{sum(1 for o in out if o["mech"]==m)}' for m in sorted({o["mech"] for o in out})}}, indent=1))
json.dump(out, open(sys.argv[3], "w"), indent=1)
