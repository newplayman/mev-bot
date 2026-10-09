#!/usr/bin/env python3
"""T8: duty cycle of the per-block revert spam. Sample blocks (receipts only) at random times over the last ~3 days and at fixed offsets before events; count txs to spam entry contracts."""
import sys, os, json, random, collections
sys.path.insert(0, os.path.dirname(__file__))
from t5_rpc import R
D = "/Volumes/My Passport/Local-Migrations/onchain-research-data/20261009/T8/"
r = R("https://rpc.mainnet.chain.robinhood.com", float(sys.argv[1]))
S = json.load(open(D + "q1_summary.json")); cnt = collections.Counter(a["to"] for o in S for a in o["att"])
SPAM = {t for t, c in cnt.items() if c >= 10}
hn = int(r.call("eth_blockNumber", [])["result"], 16); random.seed(8)
blocks = [("rand", hn - int(random.random() * 3 * 86400 * 9.88)) for _ in range(40)]
for o in S[::3]:
    for off in (-100, -1000, -5000, 1000): blocks.append(("evt%+d" % off, o["B"] + off))
out = []
for tag, b in blocks:
    d = r.call("eth_getBlockReceipts", [hex(b)]); rc = d.get("result")
    if rc is None: continue
    sp = [x for x in rc if x["to"] and x["to"].lower() in SPAM]
    rec = {"tag": tag, "b": b, "ntx": len(rc), "spam_n": len(sp), "spam_rev": sum(1 for x in sp if x["status"] == "0x0"), "spam_gas": sum(int(x["gasUsed"], 16) for x in sp),
           "spam_gasprice": sorted({int(x["effectiveGasPrice"], 16) for x in sp})[:1], "idx1_spam": any(int(x["transactionIndex"], 16) == 1 for x in sp), "senders": len({x["from"] for x in sp})}
    out.append(rec); print(json.dumps(rec), flush=True)
json.dump({"spam_entries": sorted(SPAM), "rows": out}, open(D + "duty.json", "w"), indent=1)
