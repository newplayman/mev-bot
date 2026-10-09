#!/usr/bin/env python3
"""T8 Q3 (read-only): realized economics of the wsNET liquidation txs from receipts (USDG flows), gas cost at ETH~WETH/USDG pool. usage: t8_q3.py <rps>"""
import sys, os, json
sys.path.insert(0, os.path.dirname(__file__))
from t5_rpc import R
from keccak_topic import keccak256
D = "/Volumes/My Passport/Local-Migrations/onchain-research-data/20261009/T8/"
r = R("https://rpc.mainnet.chain.robinhood.com", float(sys.argv[1]))
T = lambda s: "0x" + keccak256(s.encode()).hex()
TR = T("Transfer(address,address,uint256)"); SW2 = T("Swap(address,uint256,uint256,uint256,uint256,address)"); SW3 = T("Swap(address,address,int256,int256,uint160,uint128,int24)")
SW4 = "0x40e9cecb9f5f1f1c5b9c97dec2917b7ee92e57ba5563708daca94dd84ad7112f"
LIQ = T("Liquidate(bytes32,address,address,uint256,uint256,uint256,uint256,uint256)")
USDG = "0x5fc5360d0400a0fd4f2af552add042d716f1d168"; MORPHO = "0x9d53d5e3bd5e8d4cbfa6db1ca238aea02e651010"; WS = "0x63c12667638f2ae6fc6ae09b43d98ec84a8586ea"
ev0 = json.load(open(D + "q1_events.json")); out = []; seen = set(); ev = []
for e in ev0:
    if e["tx"] not in seen: seen.add(e["tx"]); ev.append(e)
for e in ev:
    rc = r.call("eth_getTransactionReceipt", [e["tx"]])["result"]
    swaps = []; net = {}; pools = {}; liq = {"n": 0, "repaid": 0, "seized": 0, "bad": 0, "borrowers": []}
    for l in rc["logs"]:
        t0 = l["topics"][0]
        if t0 == TR and l["address"] == USDG:
            a, b, v = "0x" + l["topics"][1][26:], "0x" + l["topics"][2][26:], int(l["data"], 16)
            net[a] = net.get(a, 0) - v; net[b] = net.get(b, 0) + v
        if t0 == SW4:
            dd = l["data"][2:]; sg = lambda x: int(x, 16) - (1 << 256) if int(x, 16) >> 255 else int(x, 16)
            swaps.append({"v": "v4", "pool": l["address"], "id": l["topics"][1], "a0": sg(dd[0:64]), "a1": sg(dd[64:128]), "sqrtP": int(dd[128:192], 16), "liq": int(dd[192:256], 16), "tick": sg(dd[256:320]) if int(dd[256:320], 16) < (1 << 255) else int(dd[256:320], 16) - (1 << 256), "fee": int(dd[320:384], 16)})
        if t0 == SW2:
            dd = l["data"][2:]; swaps.append({"v": "v2", "pool": l["address"], "in0": int(dd[0:64], 16), "in1": int(dd[64:128], 16), "out0": int(dd[128:192], 16), "out1": int(dd[192:256], 16)})
        if t0 in (SW2, SW3): pools[l["address"]] = "v2" if t0 == SW2 else "v3"
        if t0 == LIQ and l["address"] == MORPHO:
            d = l["data"][2:]; liq["n"] += 1; liq["repaid"] += int(d[0:64], 16); liq["seized"] += int(d[128:192], 16); liq["bad"] += int(d[192:256], 16); liq["borrowers"].append("0x" + l["topics"][3][26:])
    skip = {MORPHO, *pools}
    prof = sorted(((v, a) for a, v in net.items() if a not in skip and v > 0), reverse=True)
    gas = int(rc["gasUsed"], 16); gp = int(rc["effectiveGasPrice"], 16)
    rec = {"B": e["B"], "tx": e["tx"], "status": int(rc["status"], 16), "gasUsed": gas, "gasL1": int(rc.get("gasUsedForL1", "0x0"), 16), "gasPrice": gp, "gas_eth": gas * gp / 1e18,
           "liq": liq, "pools": pools, "swaps": swaps, "usdg_net_top": [(a, v / 1e6) for v, a in prof[:3]], "usdg_net_all": {a: v / 1e6 for a, v in net.items()}, "morpho_usdg_in": net.get(MORPHO, 0) / 1e6,
           "pool_usdg_out": {p: -net.get(p, 0) / 1e6 for p in pools}, "to": rc["to"], "from": rc["from"]}
    out.append(rec); print(json.dumps(rec)[:300], flush=True)
json.dump(out, open(D + "q3_receipts.json", "w"), indent=1)
