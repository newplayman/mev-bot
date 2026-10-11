"""c2-liq acceptance check for C001-LB-LOOKBACK (run inside wt-c2liq-lb-lookback/out/lb_lookback).
Recomputes D with perp price synchronized to T_s (candle open when T_s on the hour), entry at T_s+1h
(candle close, no look-ahead), exit at 13:00Z candle open; plus perp-only 1h reversal control."""
import csv, json, statistics as st, collections
SYMS = "MU SPCX SNDK NVDA INTC SKHY MSTR TSLA".split()
C = {s: {c["t"]: c for c in json.load(open(f"raw_candles/{s}_1h.json"))} for s in SYMS}
rows = [x for x in csv.DictReader(open("rows.csv")) if x["token_px_share"] not in ("UNKNOWN", "")]
for lab in ["Sun 22:00Z", "Sun 23:50Z", "Mon 00:00Z", "Mon 01:00Z", "Mon 02:00Z"]:
    out, W = [], collections.defaultdict(list)
    for x in rows:
        if x["t_s_label"] != lab: continue
        ts = int(x["t_s_ts"]); c = C[x["symbol"]].get((ts // 3600) * 3600 * 1000)
        to = C[x["symbol"]].get((int(x["t_o_ts"]) // 3600) * 3600 * 1000)
        if not c or not to: continue
        p_sync = float(c["o"]) if ts % 3600 == 0 else float(c["c"])
        D = float(x["token_px_share"]) / p_sync - 1; R = float(to["o"]) / float(c["c"]) - 1
        if abs(D) < 5e-4: continue
        g = (1 if D > 0 else -1) * R; out.append((D, R, g)); W[x["weekend"]].append(g)
    if not out: continue
    gw = [st.mean(v) * 1e4 for v in W.values()]
    print(f"{lab}: n={len(out)} hit={sum((d>0)==(r>0) for d,r,_ in out)/len(out):.1%} "
          f"meanG={st.mean(g for *_, g in out)*1e4:.1f}bps weekends={len(W)} posW={sum(g>0 for g in gw)} "
          f"net20_posW={sum(m-20>0 for m in gw)}")
A = []
for x in rows:
    if x["t_s_label"] != "Mon 01:00Z": continue
    ts = int(x["t_s_ts"]); c = C[x["symbol"]].get(ts * 1000); to = C[x["symbol"]].get((int(x["t_o_ts"]) // 3600) * 3600 * 1000)
    if not c or not to: continue
    R = float(to["o"]) / float(c["c"]) - 1; rev = -(float(c["c"]) / float(c["o"]) - 1)
    if abs(rev) >= 5e-4: A.append(((rev > 0) == (R > 0), (1 if rev > 0 else -1) * R))
print(f"control perp-only 1h reversal @01:00Z: n={len(A)} hit={sum(h for h,_ in A)/len(A):.1%} meanG={st.mean(g for _,g in A)*1e4:.1f}bps")
