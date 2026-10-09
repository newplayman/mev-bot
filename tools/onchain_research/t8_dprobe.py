#!/usr/bin/env python3
"""T8: for events, D = ts(B) - TWAP.lastUpdate@(B-1). usage: t8_dprobe.py <events.json> <out.jsonl> <rps> (read-only; Pocket archive + official headers)"""
import sys, os, json
sys.path.insert(0, os.path.dirname(__file__))
from t5_rpc import R
ev = json.load(open(sys.argv[1])); out = sys.argv[2]; rps = float(sys.argv[3])
ra = R("https://robinhood.api.pocket.network", rps / 2 + .01); ro = R("https://rpc.mainnet.chain.robinhood.com", rps / 2 + .01)
TW = "0x929631b33f4070d6f54477fba3fd27566567daca"
done = set()
if os.path.exists(out): done = {json.loads(l)["B"] for l in open(out)}
f = open(out, "a")
for e in ev:
    B = e["B"]
    if B in done: continue
    v = ra.ec(TW, "0x1667bcec", hex(B - 1)); last = int(v, 16) if isinstance(v, str) else None
    h = ro.call("eth_getBlockByNumber", [hex(B - 1), False])["result"]; tsm1 = int(h["timestamp"], 16)
    rec = {"B": B, "ts_B": e["ts"], "ts_Bm1": tsm1, "last_obs": last, "D": (e["ts"] - last) if last else None, "D_prev": (tsm1 - last) if last else None, "txIndex": e["txIndex"]}
    f.write(json.dumps(rec) + "\n"); f.flush(); print(rec, flush=True)
