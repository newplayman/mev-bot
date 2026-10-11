#!/usr/bin/env python3
"""c2-liq: for slack>=256 rows, show where positive flows to {from,to} come from (pool w/ Swap vs other) at real block."""
import csv, json, random, sys, urllib.request
from collections import defaultdict
RPC = "http://127.0.0.1:8547"; TR = "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef"
SW = {"0xd78ad95fa46c994b6551d0da85fc275fe613ce37d1ea4ec3d4ad4d6f6c1b3e4", "0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67", "0x40e9cecb9f5f1f1c5b9c97dec2917b7ee92e57ba5563708daca94dd84ad7112f", "0x19b47279256b2a23a1665c810c8d55a1758940ee09377d4f8d26497a3577dc83"}
def rpc(m, p):
    q = urllib.request.Request(RPC, json.dumps({"jsonrpc": "2.0", "id": 1, "method": m, "params": p}).encode(), {"Content-Type": "application/json"})
    return json.load(urllib.request.urlopen(q, timeout=120))["result"]
rows = [r for r in csv.DictReader(open(sys.argv[1])) if not r["slack"].isdigit() or int(r["slack"]) >= 256]
print("n_ge256", len(rows), "usd", round(sum(float(r["profit_usd"]) for r in rows if r["profit_usd"] not in ("", "nan")), 2), "slack_labels", sorted({r["slack"] for r in rows})[:5])
random.seed(3)
for r in random.sample(rows, 6):
    tx = rpc("eth_getTransactionByHash", [r["tx_hash"]]); rc = rpc("eth_getTransactionReceipt", [r["tx_hash"]])
    parts = {tx["from"].lower(), tx["to"].lower()}; swappers = {l["address"].lower() for l in rc["logs"] if l["topics"][0] in SW}
    src = defaultdict(int); dst = defaultdict(int)
    for l in rc["logs"]:
        t = l["topics"]
        if t[0] == TR and len(t) == 3:
            s, d = "0x" + t[1][-40:], "0x" + t[2][-40:]
            if d in parts and s not in parts: src["pool" if s in swappers else ("zero" if int(s, 16) == 0 else "other:" + s[:10])] += 1
            if s in parts and d not in parts: dst["pool" if d in swappers else "other:" + d[:10]] += 1
    print(r["tx_hash"][:12], "slack", r["slack"], "usd", r["profit_usd"][:8], "n_swaps", len(swappers), "in_from", dict(src), "out_to", dict(dst), "to", tx["to"][:10])
