#!/usr/bin/env python3
"""T1S independent acceptance check of RH_COMPETE attempts.jsonl (read-only)."""
import json, collections, sys, statistics

D = "/data2/rh_compete_20261019"
B = "/data2/rh_boundary_20261019/boundary_rows.jsonl"
E = "/data2/rhinc_b_lead/enriched_events_322.json"
WSNET = "0xaa586d26a6fe62d9c0f0948fede6e2130500ac7a655587447e2d4a37e6330589"

ev = {}
for l in open(B):
    r = json.loads(l)
    ev[f"{r['tx_hash']}:{r['log_index']}"] = r
gross = {}
for r in json.load(open(E)):
    gross[f"{r['tx']}:{r['log_index']}"] = r

att = [json.loads(l) for l in open(f"{D}/attempts.jsonl")]
print("rows", len(att), collections.Counter(a["tier"] for a in att))
print("WEAK matched_by", collections.Counter(a["matched_frame"].get("matched_by") for a in att if a["tier"] == "WEAK"))

# contracts proven to be liquidators (any STRONG or WINNER row)
proven = {a["to"] for a in att if a["tier"] in ("STRONG", "WINNER")}
weak = [a for a in att if a["tier"] == "WEAK"]
wp = sum(1 for a in weak if a["to"] in proven)
print(f"WEAK rows whose to-contract is a proven liquidator: {wp}/{len(weak)} = {wp/len(weak):.3f}")

def cat2(k):
    r = ev.get(k)
    return r and r["category"] == "CATEGORY_2_TIME_PUSH" and r["status"] == "OK"

for label, keep in (("ALL", lambda a: True),
                    ("STRONG+WINNER", lambda a: a["tier"] in ("STRONG", "WINNER")),
                    ("PROVEN_TO", lambda a: a["tier"] != "WEAK" or a["to"] in proven)):
    rows = [a for a in att if keep(a) and cat2(a["event_key"])]
    per_ev = collections.defaultdict(set)
    won = {}
    pre = collections.defaultdict(lambda: collections.defaultdict(int))
    for a in rows:
        per_ev[a["event_key"]].add(a["to"])
        if a["liquidated"]:
            won[a["event_key"]] = a["to"]
        if a["block_offset_vs_Bstar"] is not None and a["block_offset_vs_Bstar"] < 0:
            pre[a["event_key"]][a["to"]] += 1
    k = [len(v) for v in per_ev.values()]
    # contract-level (no union-find) win/attempt
    ctr_att = collections.Counter(); ctr_won = collections.Counter()
    for e, s in per_ev.items():
        for c in s:
            ctr_att[c] += 1
        if e in won:
            ctr_won[won[e]] += 1
    top = ctr_won.most_common(5)
    print(f"\n[{label}] cat2 events with attempts={len(per_ev)} contracts/event median={statistics.median(k) if k else None} mean={statistics.mean(k) if k else 0:.2f} dist={collections.Counter(min(x,4) for x in k)}")
    for c, w in top:
        npre = sum(1 for e in per_ev if c in pre[e])
        print(f"  {c} won={w} attempted={ctr_att[c]} events_with_pre_bstar_attempt={npre}")
    # advisor p: precise = won>=5 & never pre-B* attempt
    precise = {c for c, w in ctr_won.items() if w >= 5 and not any(c in pre[e] for e in per_ev)}
    sp = 0.0; sg = 0.0; n = 0
    for e, s in per_ev.items():
        r = ev[e]
        if r["market_id"] != WSNET:
            continue
        n += 1
        g = gross.get(e, {}).get("gross_incentive")
        g = (g / 1e6) if isinstance(g, (int, float)) else 0.0
        if s & precise:
            if won.get(e) in precise:
                continue
        kk = len(s - precise)
        p = 1.0 / (1 + kk)
        sp += p; sg += p * g
    print(f"  precise={sorted(precise)} wsNET cat2 events={n} sum_p={sp:.2f} sum_p_x_gross_usdg={sg:.1f}")
