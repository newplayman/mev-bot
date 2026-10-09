#!/usr/bin/env python3
"""T5: walk back Chainlink-style feed rounds on RH (getRoundData). usage: t5_feed.py <feed> <start_offset> <count> <out.jsonl>  (appends)"""
import sys, json, os
sys.path.insert(0, os.path.dirname(__file__))
from t5_rpc import R, sel
r = R("https://rpc.mainnet.chain.robinhood.com", 1.8)
feed, off, n, out = sys.argv[1], int(sys.argv[2]), int(sys.argv[3]), sys.argv[4]
w = lambda x, i: int(x[2:][i * 64:(i + 1) * 64], 16)
rid = w(r.ec(feed, sel("latestRoundData()")), 0) if off >= 0 else None
base = int(sys.argv[5]) if len(sys.argv) > 5 else rid
gd = sel("getRoundData(uint80)")
with open(out, "a") as f:
    for i in range(off, off + n):
        q = base - i
        v = r.ec(feed, gd + hex(q)[2:].zfill(64))
        if not isinstance(v, str): print("stop", i, str(v)[:100]); break
        f.write(json.dumps({"round": q, "answer": w(v, 1), "updatedAt": w(v, 3)}) + "\n"); f.flush()
print("base", base, "done", off, n)
