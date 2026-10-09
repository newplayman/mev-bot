#!/usr/bin/env python3
"""T8 Q1 analysis (offline): attempts around each wsNET liquidation, from q1_blocks.jsonl + q1_events.json + q3_receipts.json."""
import json, collections, sys
D = "/Volumes/My Passport/Local-Migrations/onchain-research-data/20261009/T8/"
blocks = {}
for l in open(D + "q1_blocks.jsonl"):
    b = json.loads(l); blocks[b["n"]] = b
ev0 = json.load(open(D + "q1_events.json")); q3 = {x["tx"]: x for x in json.load(open(D + "q3_receipts.json"))}
# entry contracts (tx.to) of winning txs + winners' EOAs
ENTRY = {x["to"] for x in q3.values()}; WINEOA = {x["from"] for x in q3.values()}
byblk = collections.defaultdict(list)
for e in ev0: byblk[e["B"]].append(e)
out = []
for B, evs in sorted(byblk.items(), reverse=True):
    win = [b for b in range(B - 30, B + 6)]
    if any(b not in blocks for b in win): continue
    bors = {e["borrower"][2:] for e in evs}; wtx = {e["tx"] for e in evs}
    att = []
    for b in win:
        bl = blocks[b]
        for t in bl["txs"]:
            hit_b = bool(bors & set(t["borrowers"])); is_entry = t["to"] in ENTRY; is_eoa = t["from"] in WINEOA
            if hit_b or is_entry or is_eoa:
                att.append(dict(off=b - B, blk=b, ts=bl["ts"], idx=t["idx"], hash=t["hash"], frm=t["from"], to=t["to"], st=t["status"], gas=t["gasUsed"], gp=t["gasPrice"], sel=t["sel"], inLen=t["inLen"],
                                nb=len(t["borrowers"]), hit_b=hit_b, win=t["hash"] in wtx, nlogs=t["nlogs"]))
    ts_B = blocks[B]["ts"]; ts_Bm1 = blocks[B - 1]["ts"]
    pre = [a for a in att if a["off"] < 0]; same = [a for a in att if a["off"] == 0 and not a["win"]]; post = [a for a in att if a["off"] > 0]
    winners = [a for a in att if a["win"]]
    out.append(dict(B=B, ts_B=ts_B, tick=ts_B > ts_Bm1, n_events=len(evs), n_att=len(att), n_pre=len(pre), n_pre_rev=sum(1 for a in pre if a["st"] == 0), n_same_nonwin=len(same), n_post=len(post),
                    senders=len({a["frm"] for a in att}), entries=len({a["to"] for a in att}), winner=winners[0] if winners else None, att=att))
json.dump(out, open(D + "q1_summary.json", "w"), indent=1)
print("events analysed", len(out))
for o in out:
    w = o["winner"]
    print(o["B"], "tick" if o["tick"] else "    ", "att", o["n_att"], "pre", o["n_pre"], "(rev %d)" % o["n_pre_rev"], "same-blk-nonwin", o["n_same_nonwin"], "post", o["n_post"], "senders", o["senders"], "winIdx", w and w["idx"], "winTo", w and w["to"][:8])
