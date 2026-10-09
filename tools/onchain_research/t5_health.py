#!/usr/bin/env python3
"""Bucket borrow USD (and collateral USD) by distance to liquidation from positions_<chain>.json. HF<1 liquidatable; band = HF<1.02/1.05/1.10 (health factor = LLTV-weighted collateral/borrow)."""
import json, sys, collections
D = "/Volumes/My Passport/Local-Migrations/onchain-research-data/20261009/T5/raw"
P = json.load(open(f"{D}/positions_{sys.argv[1]}.json"))
import datetime as dt
print("fetched", dt.datetime.utcfromtimestamp(P["fetched_at"]).isoformat(), "positions", len(P["items"]))
bands = [("HF<1", 0, 1), ("1-1.02", 1, 1.02), ("1.02-1.05", 1.02, 1.05), ("1.05-1.10", 1.05, 1.10), (">=1.10", 1.10, 1e9)]
agg = collections.defaultdict(lambda: [0, 0.0, 0.0]); pm = collections.defaultdict(lambda: collections.defaultdict(lambda: [0, 0.0, 0.0]))
nohf = 0
for p in P["items"]:
    s = p["state"]; hf = p["healthFactor"]; b = s["borrowAssetsUsd"] or 0; c = s["collateralUsd"] or 0
    if hf is None: nohf += 1; continue
    for nm, lo, hi in bands:
        if lo <= hf < hi:
            for t in (agg[nm], pm[p["market"]["collateralAsset"]["symbol"] + "/" + p["market"]["loanAsset"]["symbol"] + "@" + str(round(int(p["market"]["lltv"]) / 1e16, 1))][nm]):
                t[0] += 1; t[1] += b; t[2] += c
print("no HF", nohf)
for nm, *_ in bands: print(nm, agg[nm][0], "pos  borrowUSD", round(agg[nm][1]), "collUSD", round(agg[nm][2]))
for k, v in sorted(pm.items(), key=lambda kv: -sum(x[1] for x in kv[1].values()))[:12]:
    print(k, {nm: (v[nm][0], round(v[nm][1]), round(v[nm][2])) for nm, *_ in bands if v[nm][0]})
