#!/usr/bin/env python3
"""T5 census analysis from raw files. USD = repaid loan units x CURRENT loan priceUsd (label). bonus = repaid*(LIF-1), LIF=min(1.15,1/(1-0.3*(1-lltv)))."""
import json, sys, collections, statistics, datetime as dt
D = "/Volumes/My Passport/Local-Migrations/onchain-research-data/20261009/T5/raw"
def load(n):
    L = json.load(open(f"{D}/liq_{n}.json")); M = json.load(open(f"{D}/markets_{n}.json"))
    return L, {m["marketId"]: m for m in M["items"]}
def lif(l): return min(1.15, 1 / (1 - 0.3 * (1 - l / 1e18)))
def analyze(n):
    L, M = load(n); ev = L["items"]
    out = {"chain": n, "events": len(ev)}
    if not ev: return out
    ts = [e["timestamp"] for e in ev]; first, last = min(ts), max(ts)
    span = max((L["fetched_at"] - max(first, L["fetched_at"] - 90 * 86400)) / 86400, 1e-9)
    out.update(first=dt.datetime.utcfromtimestamp(first).isoformat(), last=dt.datetime.utcfromtimestamp(last).isoformat(),
               window_days_first_to_fetch=round((L["fetched_at"] - first) / 86400, 1))
    rows = []
    for e in ev:
        m = M.get(e["market"]["marketId"]); la = e["market"]["loanAsset"]
        px = (m["loanAsset"].get("priceUsd") if m else None)
        rep = int(e["data"]["repaidAssets"]) / 10 ** la["decimals"]
        bd = int(e["data"]["badDebtAssets"] or 0) / 10 ** la["decimals"]
        l = int(e["market"]["lltv"])
        rows.append(dict(t=e["timestamp"], rep=rep * (px or 0), px=px, bonus=rep * (px or 0) * (lif(l) - 1), bd=bd * (px or 0),
                         liq=e["data"]["liquidator"].lower(), borrower=e["user"]["address"].lower(), mk=e["market"]["marketId"],
                         col=e["market"]["collateralAsset"]["symbol"], loan=la["symbol"], lltv=l / 1e18, tx=e["txHash"], bn=e["blockNumber"]))
    out["window_days"] = round(out["window_days_first_to_fetch"], 1)
    d = out["window_days"] or 1
    rep = [r["rep"] for r in rows]; out["repaid_usd"] = round(sum(rep)); out["bonus_usd"] = round(sum(r["bonus"] for r in rows))
    out["baddebt_events"] = sum(1 for r in rows if r["bd"] > 0); out["baddebt_usd"] = round(sum(r["bd"] for r in rows))
    out["events_per_day"] = round(len(rows) / d, 2); out["bonus_per_day"] = round(out["bonus_usd"] / d, 1); out["repaid_per_day"] = round(out["repaid_usd"] / d)
    c = collections.Counter(r["liq"] for r in rows); b = collections.defaultdict(float)
    for r in rows: b[r["liq"]] += r["bonus"]
    out["liquidators"] = len(c); tot = len(rows)
    out["top1_cnt_share"] = round(c.most_common(1)[0][1] / tot, 3); out["top3_cnt_share"] = round(sum(v for _, v in c.most_common(3)) / tot, 3)
    tb = sum(b.values()) or 1; bs = sorted(b.values(), reverse=True)
    out["top1_bonus_share"] = round(bs[0] / tb, 3); out["top3_bonus_share"] = round(sum(bs[:3]) / tb, 3)
    out["top_liquidators"] = [(a, v, round(b[a])) for a, v in c.most_common(5)]
    q = sorted(rep); P = lambda p: round(q[min(len(q) - 1, int(p * len(q)))], 2)
    out["size_usd_p10_50_90_99_max"] = [P(.1), P(.5), P(.9), P(.99), round(q[-1], 2)]
    out["bonus_p50_p90_max"] = [round(x, 2) for x in (sorted(r["bonus"] for r in rows)[len(rows) // 2], sorted(r["bonus"] for r in rows)[int(.9 * len(rows))], max(r["bonus"] for r in rows))]
    out["bonus_gt_100"] = sum(1 for r in rows if r["bonus"] >= 100); out["bonus_gt_1000"] = sum(1 for r in rows if r["bonus"] >= 1000)
    cm = collections.defaultdict(lambda: [0, 0.0, 0.0])
    for r in rows: x = cm[(r["col"], r["loan"])]; x[0] += 1; x[1] += r["rep"]; x[2] += r["bonus"]
    out["pair_mix"] = sorted(([k[0] + "/" + k[1], v[0], round(v[1]), round(v[2])] for k, v in cm.items()), key=lambda z: -z[3])[:8]
    out["distinct_borrowers"] = len({r["borrower"] for r in rows}); out["distinct_markets"] = len({r["mk"] for r in rows})
    out["daily_events"] = collections.Counter(dt.datetime.utcfromtimestamp(r["t"]).strftime("%Y-%m-%d") for r in rows)
    out["_rows"] = rows
    return out
if __name__ == "__main__":
    for n in sys.argv[1:]:
        o = analyze(n); o.pop("_rows", None); dd = o.pop("daily_events", None)
        if dd: o["active_days"] = len(dd); o["max_day_events"] = max(dd.values())
        print(json.dumps(o, indent=1, default=str))
