#!/usr/bin/env python3
"""c2-liq: recompute R-046 criterion from C008 slack_rows under two conventions.
agy: c = creation block (end-of-c profitable). literal(tier-1 'parent state'): slack' = slack_agy - 1."""
import csv, sys, random, statistics as st
P = [1, 1, 1, 1, 1, 2, 2, 3, 3, 3, 4, 7]   # R-041 old probes, N+1 txIndex
def win(q, ps): return sum(1 for p in ps if p < q) / len(ps)
for name, path, hours in (("W0", sys.argv[1], 22.122), ("weekday", sys.argv[2], 2.664)):
    rows = [r for r in csv.DictReader(open(path)) if r["slack"].isdigit() and r["profit_usd"] not in ("", "nan")]
    def reach(shift, ps):
        full = race = 0.0
        for r in rows:
            s = int(r["slack"]) - shift; u = float(r["profit_usd"])
            if s >= 2: full += u
            elif s == 1: race += u * win(int(r["tx_index"]), ps)
        return full, race
    for conv, shift in (("agy(creation)", 0), ("literal(parent)", 1)):
        f, rc = reach(shift, P); boots = []
        random.seed(1)
        for _ in range(300):
            bp = [random.choice(P) for _ in P]; f2, r2 = reach(shift, bp); boots.append(f2 + r2)
        boots.sort(); lo, hi = boots[15], boots[284]
        k = 24 / hours
        print(f"{name:8} {conv:16} full(slack>=2) ${f:8.2f} race(slack=1)x win ${rc:7.2f} | per-day(window-rate) total ${ (f+rc)*k:8.1f} [90% {lo*k:.1f},{hi*k:.1f}] slack>=2 ${f*k:8.1f}")
