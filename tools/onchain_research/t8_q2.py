#!/usr/bin/env python3
"""T8 Q2 (read-only): predict T* (first second position becomes liquidatable) from state at B-600 and B-36000 (oracle frozen, const rate) vs actual ts(B).
Archive eth_call via Pocket; headers via official RPC. usage: t8_q2.py <rps>"""
import sys, os, json, math
sys.path.insert(0, os.path.dirname(__file__))
from t5_rpc import R
from t8_morpho import *
D = "/Volumes/My Passport/Local-Migrations/onchain-research-data/20261009/T8/"
rps = float(sys.argv[1]) if len(sys.argv) > 1 else 0.6
ra = R("https://robinhood.api.pocket.network", rps / 2 + 0.01)   # shared budget: archive half
ro = R("https://rpc.mainnet.chain.robinhood.com", rps / 2 + 0.01)
MID = "0xaa586d26a6fe62d9c0f0948fede6e2130500ac7a655587447e2d4a37e6330589"
ev = json.load(open(D + "q1_events.json"))
OUT = D + "q2_pred.jsonl"; done = set()
if os.path.exists(OUT): done = {json.loads(l)["B"] for l in open(OUT)}
P = get_params(ra, MID, hex(ev[0]["B"] - 1)); lltv = P["lltv"]
def hts(b):
    d = ro.call("eth_getBlockByNumber", [hex(b), False]); return int(d["result"]["timestamp"], 16)
def snap(b, bor):
    ts = hts(b); m = get_market(ra, MID, hex(b)); p = get_pos(ra, MID, bor, hex(b)); px = get_price(ra, P["oracle"], hex(b))
    if None in (m, p, px): return None
    r0 = rate_view(ra, P, m, hex(b)); ma = accrue(m, r0 or 0, ts) if m["tba"] else m
    r1 = rate_view(ra, P, ma, hex(b), ts - 1)
    return dict(b=b, ts=ts, m=m, p=p, px=px, rate_avg=r0, rate_inst=r1, ma=ma)
f = open(OUT, "a")
for e in ev:
    B = e["B"]; bor = e["borrower"]
    if B in done: continue
    rec = {"B": B, "tx": e["tx"], "borrower": bor, "ts_B": e["ts"], "txIndex": e["txIndex"]}
    try:
        s1 = snap(B - 1, bor); rec["ts_Bm1"] = s1["ts"]
        rec["tick"] = e["ts"] > s1["ts"]
        rec["px_Bm1"] = s1["px"]; rec["pos_Bm1"] = s1["p"]; rec["rate_inst_Bm1"] = s1["rate_inst"]
        ts_s, st = t_star(s1["p"], s1["ma"], s1["ts"], s1["rate_inst"], s1["px"], lltv)
        rec["hind_Tstar"] = ts_s; rec["hind_status"] = st; rec["hind_err_s"] = (ts_s - e["ts"]) if ts_s else None
        rec["debt_over_max_Bm1"] = debt(s1["p"]["bs"], s1["ma"]["tba"], s1["ma"]["tbs"]) / max(1, max_borrow(s1["p"]["col"], s1["px"], lltv))
        # price at start of block B (before tx idx>=1 only knowable via B-1 end); recorded px_Bm1 only
        for k, off in (("m600", 600), ("m36000", 36000)):
            sx = snap(B - off, bor)
            if not sx: rec[k] = {"error": "snap_fail"}; continue
            out = {"ts_X": sx["ts"], "lead_s": e["ts"] - sx["ts"], "px_X": sx["px"], "px_rel_to_Bm1": sx["px"] / s1["px"] - 1, "rate_inst_X": sx["rate_inst"],
                   "pos_changed": sx["p"] != s1["p"], "pos_X": sx["p"], "fee": sx["m"]["fee"]}
            if sx["p"]["bs"] > 0 and sx["rate_inst"]:
                ta, sta = t_star(sx["p"], sx["ma"], sx["ts"], sx["rate_inst"], sx["px"], lltv)
                out.update(Tstar_pred_px_X=ta, status_px_X=sta, err_s_px_X=(ta - e["ts"]) if ta else None)
                tb, stb = t_star(sx["p"], sx["ma"], sx["ts"], sx["rate_inst"], s1["px"], lltv)   # perfect-price oracle (isolates interest error)
                out.update(Tstar_pred_px_Bm1=tb, status_px_Bm1=stb, err_s_px_Bm1=(tb - e["ts"]) if tb else None)
            rec[k] = out
    except Exception as ex:
        rec["error"] = repr(ex)[:200]
    f.write(json.dumps(rec) + "\n"); f.flush(); print(B, rec.get("tick"), rec.get("hind_err_s"), (rec.get("m600") or {}).get("err_s_px_X"), flush=True)
print("DONE")
