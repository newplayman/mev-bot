#!/usr/bin/env python3
"""T5: check whether liquidation block B is first block of a new second (ts(B)>ts(B-1)) and its block spacing; also gasPrice."""
import sys, json, os
sys.path.insert(0, os.path.dirname(__file__))
from t5_rpc import R
D = "/Volumes/My Passport/Local-Migrations/onchain-research-data/20261009/T5/raw/"
r = R("https://rpc.mainnet.chain.robinhood.com", 1.8)
rows = [x for x in json.load(open(D + "latency_rh.json")) if x.get("unhealthy_at_B-1") is False][:int(sys.argv[1])]
ts = lambda b: int(r.call("eth_getBlockByNumber", [hex(b), False])["result"]["timestamp"], 16)
out = []
for x in rows:
    B = x["B"]; a, b = ts(B - 1), ts(B); out.append({"B": B, "ts_prev": a, "ts": b, "tick": b > a}); print(out[-1], flush=True)
print("tick share", sum(o["tick"] for o in out), "/", len(out))
print("gasPrice", r.call("eth_gasPrice", [])["result"])
json.dump(out, open(D + "tick_rh.json", "w"))
