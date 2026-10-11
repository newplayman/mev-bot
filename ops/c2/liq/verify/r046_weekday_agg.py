#!/usr/bin/env python3
"""c2-liq: aggregate sampled weekday slices (S_*) vs weekend W0. Run in ~/mev-research/liq/r046-weekday-c2 on amd-mi50."""
import csv, glob, json, statistics as st
W0 = "/home/d3/mev-research/liq/r046-analysis-c2/opponent_full_c2fix"
def load(d):
    s = json.load(open(d + "/summary.json"))["summary"]; r = list(csv.DictReader(open(d + "/arbs.csv")))
    u = [(x, float(x["profit_usd"])) for x in r if x["profit_usd"] not in ("", "None", "UNKNOWN")]
    return s, r, u
def stats(rows, usd, hours):
    v = sorted((p for _, p in usd), reverse=True); tot = sum(v); n1 = max(1, len(v) // 100)
    k0 = [p for x, p in usd if x["k"] == "0"]; spf = sum(1 for x in rows if x.get("same_pool_first") in ("True", "true", "1"))
    return {"hours": round(hours, 3), "arbs": len(rows), "usd_n": len(usd), "usd_sum": round(tot, 2), "usd_per_h": round(tot / hours, 2),
            "trimmed_per_h": round((tot - sum(v[:n1])) / hours, 2), "top3_share": round(sum(v[:3]) / tot, 3) if tot else None,
            "k0_count_share": round(sum(1 for x in rows if x["k"] == "0") / len(rows), 3) if rows else None,
            "k0_usd_share": round(sum(k0) / tot, 3) if tot else None, "same_pool_first": round(spf / len(rows), 3) if rows else None,
            "max_arb": round(v[0], 2) if v else None}
out = {}; allr, allu, allh = {}, {}, {}
for d in sorted(glob.glob("S_2026*")):
    try: s, r, u = load(d)
    except Exception as e: out[d] = {"status": f"MISSING {type(e).__name__}"}; continue
    h = s["trimmed_net"]["days_covered"] * 24; out[d] = stats(r, u, h)
    day = d.split("_")[1]; allr.setdefault(day, []).extend(r); allu.setdefault(day, []).extend(u); allh[day] = allh.get(day, 0) + h
for day in allr: out["DAY_" + day] = stats(allr[day], allu[day], allh[day])
R = sum(allr.values(), []); U = sum(allu.values(), []); H = sum(allh.values())
if R: out["WEEKDAY_ALL"] = stats(R, U, H)
s, r, u = load(W0); out["W0_WEEKEND"] = stats(r, u, s["trimmed_net"]["days_covered"] * 24)
if R:
    a = out["WEEKDAY_ALL"]; out["session_6p5h_est_usd"] = {"untrimmed": round(a["usd_per_h"] * 6.5, 1), "trimmed": round(a["trimmed_per_h"] * 6.5, 1),
        "note": "sampled 20-min slices scaled to 13:30-20:00Z session only; off-session weekday hours NOT measured"}
print(json.dumps(out, indent=1))
