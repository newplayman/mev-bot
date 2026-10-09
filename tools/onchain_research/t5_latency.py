#!/usr/bin/env python3
"""T5 latency: for recent Morpho liquidations estimate first-liquidatable block via eth_call(liquidate sim) at historical blocks.
usage: t5_latency.py <name> <archive_rpc> <tx_rpc> <morpho_addr|auto> <N> [min_usd]
Predicate: liquidate(seized=1) from dead addr reverts 'position is healthy' => healthy; any other outcome => liquidatable.
Assumes monotonic (liquidatable continuously from L..B-1); borrower top-ups in between would bias. Read-only."""
import sys, os, json, collections
sys.path.insert(0, os.path.dirname(__file__))
from t5_rpc import R, sel
from keccak_topic import keccak256
import t5_analyze as A
name, arch, txrpc, morpho, N = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4], int(sys.argv[5])
minusd = float(sys.argv[6]) if len(sys.argv) > 6 else 1.0
ra, rt = R(arch, 1.8), R(txrpc, 1.5)
T = lambda s: "0x" + keccak256(s.encode()).hex()
LIQ_T = T("Liquidate(bytes32,address,address,uint256,uint256,uint256,uint256,uint256)")
ANS_T = T("AnswerUpdated(int256,uint256,uint256)"); SWAP3 = T("Swap(address,address,int256,int256,uint160,uint128,int24)"); SWAP2 = T("Swap(address,uint256,uint256,uint256,uint256,address)")
LSEL = sel("liquidate((address,address,address,address,uint256),address,uint256,uint256,bytes)")
o = A.analyze(name); rows = sorted(o["_rows"], key=lambda r: -r["t"])
rows = [r for r in rows if r["rep"] >= minusd]
seen = set(); pick = []
for r in rows:
    k = (r["borrower"], r["mk"], r["bn"])
    if k in seen: continue
    seen.add(k); pick.append(r)
    if len(pick) >= N: break
params = {}
def mparams(mid, blk="latest"):
    if mid not in params:
        v = ra.ec(morpho, sel("idToMarketParams(bytes32)") + mid[2:], blk)
        params[mid] = [v[2:][i * 64:(i + 1) * 64] for i in range(5)]
    return params[mid]
def liquidatable(mid, borrower, b):
    enc = "".join(mparams(mid)) + "0" * 24 + borrower[2:] + "1".zfill(64) + "0" * 64 + hex(32 * 9)[2:].zfill(64) + "0" * 64
    for _ in range(3):
        d = ra.call("eth_call", [{"to": morpho, "from": "0x000000000000000000000000000000000000dead", "data": LSEL + enc}, hex(b)])
        if "error" in d and isinstance(d["error"], dict):
            m = d["error"].get("message", "")
            if "position is healthy" in m: return False
            if "missing trie" in m or "historical state" in m or "not available" in m: return None
            return True  # other revert after health check (e.g. transferFrom) => unhealthy
        if "result" in d: return True
        if isinstance(d.get("error"), str): continue
    return None
def blk_ts(b):
    d = rt.call("eth_getBlockByNumber", [hex(b), False]); return int(d["result"]["timestamp"], 16)
out = []
for r in pick:
    B, mid, bor = r["bn"], r["mk"], r["borrower"]
    res = {"tx": r["tx"], "B": B, "rep_usd": round(r["rep"], 2), "bonus_usd": round(r["bonus"], 2), "col": r["col"], "liquidator": r["liq"]}
    try:
        s = liquidatable(mid, bor, B - 1)
        res["unhealthy_at_B-1"] = s
        if s:
            hi = B - 1; step = 1; lo = None
            while True:
                nb = hi - step
                v = liquidatable(mid, bor, nb)
                if v is None: res["note"] = "archive_unavailable_at_%d" % nb; break
                if not v: lo = nb; break
                hi = nb; step *= 4
                if step > 900000: res["note"] = "unhealthy_beyond_cap"; lo = None; break
            if lo is not None:
                # first liquidatable in (lo, hi], hi liquidatable
                a, z = lo, hi
                while z - a > 1:
                    m = (a + z) // 2; v = liquidatable(mid, bor, m)
                    if v is None: res["note"] = "archive_gap"; break
                    if v: z = m
                    else: a = m
                res["first_liq_block"] = z; res["lag_blocks"] = B - z
                res["lag_s"] = blk_ts(B) - blk_ts(z)
        elif s is False:
            res["first_liq_block"] = "in_block_B_before_liq_tx"
        # tx context
        t = rt.call("eth_getTransactionByHash", [r["tx"]])["result"]; rc = rt.call("eth_getTransactionReceipt", [r["tx"]])["result"]
        res.update(tx_from=t["from"], tx_to=t["to"], tx_index=int(t["transactionIndex"], 16), gas_used=int(rc["gasUsed"], 16))
        lg = rc["logs"]
        res["n_logs"] = len(lg); res["swap_logs_same_tx"] = sum(1 for l in lg if l["topics"][0] in (SWAP3, SWAP2))
        res["swap_pools"] = sorted({l["address"] for l in lg if l["topics"][0] in (SWAP3, SWAP2)})
        if res["tx_index"] > 0 and s is False:
            blk = rt.call("eth_getBlockByNumber", [hex(B), True])["result"]["transactions"]
            prev = []
            for pt in blk[max(0, res["tx_index"] - 3):res["tx_index"]]:
                prc = rt.call("eth_getTransactionReceipt", [pt["hash"]])["result"]
                prev.append({"idx": int(pt["transactionIndex"], 16), "from": pt["from"], "to": pt["to"], "answer_updated": any(l["topics"][0] == ANS_T for l in prc["logs"]), "ans_feed": [l["address"] for l in prc["logs"] if l["topics"][0] == ANS_T]})
            res["prev_txs"] = prev
    except Exception as e:
        res["error"] = repr(e)[:200]
    print(json.dumps(res), flush=True); out.append(res)
json.dump(out, open(f"/Volumes/My Passport/Local-Migrations/onchain-research-data/20261009/T5/raw/latency_{name}.json", "w"), indent=1)
