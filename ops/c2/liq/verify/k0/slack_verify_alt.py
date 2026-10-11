#!/usr/bin/env python3
"""c2-liq independent check of C008 slack rows: state before block b == traceCall at block b-1."""
import csv, json, random, sys, urllib.request
from collections import defaultdict
RPC = "http://127.0.0.1:8547"; TR = "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef"
def rpc(m, p):
    q = urllib.request.Request(RPC, json.dumps({"jsonrpc": "2.0", "id": 1, "method": m, "params": p}).encode(), {"Content-Type": "application/json"})
    return json.load(urllib.request.urlopen(q, timeout=120))
def sim(tx, blk):
    call = {"from": tx["from"], "to": tx["to"], "data": tx["input"], "value": tx["value"], "gas": tx["gas"]}
    t = rpc("debug_traceCall", [call, hex(blk), {"tracer": "callTracer", "tracerConfig": {"withLog": True}}]); tr = t.get("result") or {}
    if "error" in t: return "ERR", []
    if tr.get("error"): return "REVERT", []
    parts = {tx["from"].lower(), tx["to"].lower()}; n = defaultdict(int)
    def walk(c):
        for l in c.get("logs", []) or []:
            tp = l.get("topics", [])
            if len(tp) == 3 and tp[0] == TR:
                a = int(l.get("data", "0x0"), 16); s = "0x" + tp[1][-40:]; d = "0x" + tp[2][-40:]
                if s in parts: n[l["address"].lower()] -= a
                if d in parts: n[l["address"].lower()] += a
        for x in c.get("calls", []) or []: walk(x)
    walk(tr); pos = [k for k, v in n.items() if v > 0]; neg = [k for k, v in n.items() if v < 0]
    return ("PROFIT" if pos and not neg else "LOSS_OR_MIXED" if neg else "NO_FLOW"), pos
rows = list(csv.DictReader(open(sys.argv[1]))); random.seed(5)
pick = []
for cls in ("0", "1", "2+"):
    pool = [r for r in rows if r["status"] == "PROFIT" or r["slack"] == "0"]
    pool = [r for r in pool if (r["slack"] == cls if cls != "2+" else r["slack"].isdigit() and 2 <= int(r["slack"]) < 256)]
    pick += random.sample(pool, min(4, len(pool)))
for r in pick:
    tx = rpc("eth_getTransactionByHash", [r["tx_hash"]])["result"]; N = int(r["block_number"]); c = int(r["c"])
    a, pa = sim(tx, c); b, _ = sim(tx, c - 1); z, _ = sim(tx, N - 1)
    print(f'slack={r["slack"]:>3} N={N} c={c} end_of_c={a:<13} end_of_c-1={b:<13} before_N={z:<13} asset_match={r["start_asset"].lower() in pa if pa else None} usd={r["profit_usd"]}')
