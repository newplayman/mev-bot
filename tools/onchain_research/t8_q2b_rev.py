#!/usr/bin/env python3
"""T8 Q2b (read-only): classify wsNET liquidation triggers and predict T* from state at B-600 / B-36000.
Oracle = TWAP(last obs aged>=1800s); price steps at lastObs+1800. Forward oracle via eth_call blockOverrides.time. usage: t8_q2b.py <rps> [events.json]"""
import sys, os, json, math
sys.path.insert(0, os.path.dirname(__file__))
from t5_rpc import R
from t8_morpho import *
D = "/Volumes/My Passport/Local-Migrations/onchain-research-data/20261009/T8/"
rps = float(sys.argv[1]); evf = sys.argv[2] if len(sys.argv) > 2 else D + "q1_events.json"
ra = R("https://robinhood.api.pocket.network", rps * 0.75); ro = R("https://rpc.mainnet.chain.robinhood.com", rps * 0.25)
MID = "0xaa586d26a6fe62d9c0f0948fede6e2130500ac7a655587447e2d4a37e6330589"
ev = json.load(open(evf)); OUT = D + "q2b_pred_rev.jsonl"
done = set()
if os.path.exists(OUT): done = {(json.loads(l)["B"], json.loads(l)["borrower"]) for l in open(OUT)}
P = get_params(ra, MID, hex(ev[0]["B"] - 1)); lltv = P["lltv"]
def hts(b): return int(ro.call("eth_getBlockByNumber", [hex(b), False])["result"]["timestamp"], 16)
def snap(b):
    ts = hts(b); m = get_market(ra, MID, hex(b)); r0 = None
    for _ in range(3):
        r0 = rate_view(ra, P, m, hex(b))
        if r0: break
    ma = accrue(m, r0 or 0, ts)
    rt = None
    for _ in range(3):
        rt = rate_view(ra, P, ma, hex(b), ts - 1)
        if rt: break
    return dict(b=b, ts=ts, m=m, ma=ma, rate=rt, last=last_update(ra, hex(b)))
def liq_at(s, pos, t, px=None):
    """is position liquidatable at integer second t (state of block s['b'], oracle override, const rate)."""
    ma = accrue(s["ma"], s["rate"], t); p = px if px else price_at(ra, hex(s["b"]), t)
    if p is None: return None, None
    return debt(pos["bs"], ma["tba"], ma["tbs"]) > max_borrow(pos["col"], p, lltv), p
def predict(s, pos, H):
    S0 = s["last"] + PERIOD; pts = set()
    for j in range(0, 4):
        Sj = S0 + j * KEEPER_CYCLE
        for t in (Sj - 1, Sj, Sj + 900):
            if s["ts"] < t <= s["ts"] + H: pts.add(t)
    pts.add(s["ts"] + H); pts = sorted(pts)
    l0, _ = liq_at(s, pos, s["ts"])
    if l0: return {"T": s["ts"], "kind": "already_liquidatable"}
    a = s["ts"]; la = False
    for b in pts:
        lb, _ = liq_at(s, pos, b)
        if lb is None:
            nrev = globals().get("_nrev", 0) + 1; globals()["_nrev"] = nrev; continue   # oracle reverted at that time: liquidation impossible there; skip point
        if lb and not la:
            if b == a + 1: return {"T": b, "kind": "step_or_tick", "S0": S0}
            lo, hi = a, b
            while hi - lo > 1:
                mid = (lo + hi) // 2; lm, _ = liq_at(s, pos, mid)
                if lm: hi = mid
                else: lo = mid
            kind = "step" if any(hi == S0 + j * KEEPER_CYCLE for j in range(4)) or hi == S0 else "continuous"
            return {"T": hi, "kind": kind, "S0": S0}
        a, la = b, lb
    return {"T": None, "kind": "none_in_horizon", "S0": S0}
f = open(OUT, "a")
for e in ev:
    B = e["B"]; bor = e["borrower"]
    if (B, bor) in done: continue
    rec = {"B": B, "tx": e["tx"], "borrower": bor, "ts_B": e["ts"], "txIndex": e["txIndex"]}
    try:
        s1 = snap(B - 1); pos1 = get_pos(ra, MID, bor, hex(B - 1)); rec["pos_Bm1"] = pos1; rec["ts_Bm1"] = s1["ts"]; rec["last_obs_Bm1"] = s1["last"]
        rec["D"] = e["ts"] - s1["last"]; rec["tick"] = e["ts"] > s1["ts"]
        pA = price_at(ra, hex(B - 1), s1["ts"]); pB = price_at(ra, hex(B - 1), e["ts"]) if rec["tick"] else pA
        rec["pA"] = pA; rec["pB"] = pB; rec["price_step_rel"] = pB / pA - 1
        mbA = max_borrow(pos1["col"], pA, lltv); mbB = max_borrow(pos1["col"], pB, lltv)
        dA = debt(pos1["bs"], s1["ma"]["tba"], s1["ma"]["tbs"]); dB = debt(pos1["bs"], accrue(s1["ma"], s1["rate"], e["ts"])["tba"], s1["ma"]["tbs"])
        rec.update(debt_over_max_A=dA / mbA, debt_over_max_B_oldprice=dB / mbA, debt_over_max_B_newprice=dB / mbB)
        if dA > mbA: cls = "ALREADY_UNHEALTHY_BEFORE_B"
        elif dB > mbA: cls = "INTEREST_TICK"
        elif dB > mbB: cls = "ORACLE_STEP_D1800" if rec["D"] == PERIOD else "ORACLE_STEP_OTHER"
        else: cls = "UNEXPLAINED_SWAP_OR_POSITION"
        rec["cls"] = cls
        for k, off in (("m600", 600), ("m17900", 17900), ("m36000", 36000)):
            sx = snap(B - off); px = get_pos(ra, MID, bor, hex(B - off))
            o = {"ts_X": sx["ts"], "lead_s": e["ts"] - sx["ts"], "last_obs_X": sx["last"], "pos_changed": px != pos1}
            if px["bs"] > 0:
                pr = predict(sx, px, 4000 if off != 36000 else 8000); o.update(pred=pr, err_s=(pr["T"] - e["ts"]) if pr["T"] else None)
                # frozen-oracle variant (price at ts_X held constant, interest only) as requested by coordinator
                pf = price_at(ra, hex(B - off), sx["ts"])
                tf, stf = t_star(px, sx["ma"], sx["ts"], sx["rate"], pf, lltv) if pf else (None, "oracle_revert_at_X")
                o.update(frozen_T=tf, frozen_status=stf, frozen_err_s=(tf - e["ts"]) if tf else None)
            rec[k] = o
    except Exception as ex:
        rec["error"] = repr(ex)[:300]
    f.write(json.dumps(rec) + "\n"); f.flush()
    print(B, rec.get("cls"), rec.get("D"), (rec.get("m600") or {}).get("err_s"), (rec.get("m36000") or {}).get("err_s"), rec.get("error"), flush=True)
print("DONE")
