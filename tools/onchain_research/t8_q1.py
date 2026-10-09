#!/usr/bin/env python3
"""T8 Q1 (read-only): for recent wsNET liquidations at block B collect ALL txs in blocks [B-30,B+5] (receipts + full tx),
flag txs that look like liquidation attempts (to/from in known liquidator set, or input contains borrower address). HTTP JSON-RPC only, ~1 rps."""
import sys, os, json, time
sys.path.insert(0, os.path.dirname(__file__))
from t5_rpc import R
D = "/Volumes/My Passport/Local-Migrations/onchain-research-data/20261009/"
OUT = D + "T8/q1_blocks.jsonl"
MID = "0xaa586d26a6fe62d9c0f0948fede6e2130500ac7a655587447e2d4a37e6330589"
N = int(sys.argv[1]) if len(sys.argv) > 1 else 36
rps = float(sys.argv[2]) if len(sys.argv) > 2 else 1.0
r = R("https://rpc.mainnet.chain.robinhood.com", rps)
L = json.load(open(D + "T5/raw/liq_rh.json"))["items"]
ev = sorted([e for e in L if e["market"]["marketId"] == MID], key=lambda e: -e["timestamp"])
seen = set(); pick = []
for e in ev:
    k = (e["blockNumber"], e["user"]["address"].lower())
    if k in seen: continue
    seen.add(k); pick.append(e)
    if len(pick) >= N: break
json.dump([{"B": e["blockNumber"], "tx": e["txHash"], "borrower": e["user"]["address"].lower(), "liquidator": e["data"]["liquidator"].lower(),
            "repaid": e["data"]["repaidAssets"], "seized": e["data"]["seizedAssets"], "ts": e["timestamp"], "txIndex": e["txIndex"]} for e in pick],
          open(D + "T8/q1_events.json", "w"), indent=1)
borrowers = {e["user"]["address"].lower()[2:] for e in L}  # any borrower in RH events: input containing it = attempt at that borrower
done = set()
if os.path.exists(OUT):
    for ln in open(OUT): done.add(json.loads(ln)["n"])
want = sorted({b for e in pick for b in range(e["blockNumber"] - 30, e["blockNumber"] + 6)})
print("events", len(pick), "blocks", len(want), "already", len(done & set(want)), flush=True)
f = open(OUT, "a")
for n, b in enumerate(want):
    if b in done: continue
    rc = r.call("eth_getBlockReceipts", [hex(b)])
    if "result" not in rc or rc["result"] is None: print("rcpt fail", b, str(rc)[:100], flush=True); continue
    rcs = rc["result"]; user = [x for x in rcs if int(x["transactionIndex"], 16) > 0 or x["from"] != x["to"]]
    blk = r.call("eth_getBlockByNumber", [hex(b), True]); blk = blk.get("result")
    if not blk: print("blk fail", b, flush=True); continue
    txs = []
    bt = {t["hash"]: t for t in blk["transactions"]}
    for x in rcs:
        t = bt.get(x["transactionHash"], {}); inp = (t.get("input") or "0x").lower()
        if x["from"] == "0x00000000000000000000000000000000000a4b05": continue
        hit = sorted(a for a in borrowers if a in inp)
        txs.append({"idx": int(x["transactionIndex"], 16), "hash": x["transactionHash"], "from": x["from"], "to": x["to"], "status": int(x["status"], 16),
                    "gasUsed": int(x["gasUsed"], 16), "gasL1": int(x.get("gasUsedForL1", "0x0"), 16), "gasPrice": int(x["effectiveGasPrice"], 16),
                    "gasLimit": int(t.get("gas", "0x0"), 16), "sel": inp[:10], "inLen": (len(inp) - 2) // 2, "nlogs": len(x["logs"]), "borrowers": hit,
                    "mid": MID[2:] in inp, "logaddrs": sorted({l["address"] for l in x["logs"]})[:6]})
    f.write(json.dumps({"n": b, "ts": int(blk["timestamp"], 16), "ntx": len(txs), "gasUsed": int(blk["gasUsed"], 16), "txs": txs}) + "\n"); f.flush()
    if n % 50 == 0: print(n, "/", len(want), b, flush=True)
print("DONE", flush=True)
