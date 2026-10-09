#!/usr/bin/env python3
"""T8 shadow predictor (STRICTLY READ-ONLY; no keys, no signing, no tx sending, HTTP JSON-RPC only, no websocket/feed).
Enumerates open wsNET / PONS borrow positions (Morpho GraphQL for the address list, extSloads for state), predicts T* (first second a position becomes
liquidatable) incl. the TWAP-oracle step at lastObs+1800, logs predictions + actual Liquidate events. Total RH RPC budget ~0.3 rps. Auto-exits after 7 days.
usage: nohup python3 t8_shadow.py > shadow.out 2>&1 &    stop: kill $(cat <T8>/shadow/shadow.pid)"""
import sys, os, json, time, signal, math
sys.path.insert(0, os.path.dirname(__file__))
from t5_rpc import R, sel
from t5_gql import q as gql
from keccak_topic import keccak256
from t8_morpho import *
OUTD = "/Volumes/My Passport/Local-Migrations/onchain-research-data/20261009/T8/shadow/"; os.makedirs(OUTD, exist_ok=True)
PIDF = OUTD + "shadow.pid"; PRED = OUTD + "predictions.jsonl"; EVT = OUTD + "events.jsonl"; HB = OUTD + "heartbeat.json"
LIFE = 7 * 86400; T_START = time.time()
RPS = float(os.environ.get("T8_RPS", "0.28"))
r = R("https://rpc.mainnet.chain.robinhood.com", RPS)
WS = {"0xaa586d26a6fe62d9c0f0948fede6e2130500ac7a655587447e2d4a37e6330589": 0.625, "0xf47c7a7a1ff6c7444e6fcfa20a71f439e4525f4f9640fe6ba5c080f6f2a9d33f": 0.385}
PONS = ["0xaba3ac501ce4c6b80c08ed0dba19e1ac0de495f17af3ed692a38e92d176a6c9e", "0x1a31d1c8c05a98b94777663912e4166bf50f3fcdc9c3c3d29deb55634ac58239",
        "0x0b6969a5312a72617720a9c992760b12884a6faab277ce8f410b939b17ce52d5", "0x8b5bc0a1e34399c96931c6b645c02bec416d1b3e4bbc09b7cde95594dea7426d"]
LIQ_T = "0x" + keccak256(b"Liquidate(bytes32,address,address,uint256,uint256,uint256,uint256,uint256)").hex()
stop = [False]
def _sig(*a): stop[0] = True
signal.signal(signal.SIGTERM, _sig); signal.signal(signal.SIGINT, _sig)
open(PIDF, "w").write(str(os.getpid()))
def log(path, o): open(path, "a").write(json.dumps(o) + "\n")
def head():
    d = r.call("eth_getBlockByNumber", ["latest", False])["result"]; return int(d["number"], 16), int(d["timestamp"], 16)
def slot_pos(mid, u):
    inner = keccak256(bytes.fromhex(mid[2:]) + (2).to_bytes(32, "big")); s = int.from_bytes(keccak256(bytes.fromhex("0" * 24 + u[2:].lower()) + inner), "big"); return s
def ext(slots):
    arr = [hex(s)[2:].zfill(64) for s in slots]
    v = r.ec(MORPHO, sel("extSloads(bytes32[])") + hex(32)[2:].zfill(64) + hex(len(arr))[2:].zfill(64) + "".join(arr))
    if not isinstance(v, str): return None
    b = v[2:]; n = int(b[64:128], 16); return [int(b[128 + i * 64:128 + (i + 1) * 64], 16) for i in range(n)]
def read_positions(mid, users):
    """chunks of 40 users -> 80 slots per call"""
    out = {}
    for i in range(0, len(users), 40):
        ch = users[i:i + 40]; sl = []
        for u in ch: s = slot_pos(mid, u); sl += [s, s + 1]
        v = ext(sl)
        if v is None: continue
        for k, u in enumerate(ch):
            w1 = v[2 * k + 1]; out[u] = dict(ss=v[2 * k], bs=w1 & (2 ** 128 - 1), col=w1 >> 128)
    return out
def read_market(mid):
    inner = int.from_bytes(keccak256(bytes.fromhex(mid[2:]) + (3).to_bytes(32, "big")), "big"); v = ext([inner, inner + 1, inner + 2])
    if not v: return None
    M = 2 ** 128 - 1; return dict(tsa=v[0] & M, tss=v[0] >> 128, tba=v[1] & M, tbs=v[1] >> 128, last=v[2] & (2 ** 128 - 1), fee=v[2] >> 128)
POS = {}   # mid -> [users]
def refresh_positions():
    Q = """query($first:Int!,$skip:Int!,$w:MarketPositionFilters){marketPositions(first:$first,skip:$skip,where:$w,orderBy:BorrowShares,orderDirection:Desc){items{market{marketId} user{address}} pageInfo{countTotal}}}"""
    items = []; skip = 0; want = set(WS) | set(PONS)
    while True:
        d = gql(Q, {"first": 100, "skip": skip, "w": {"chainId_in": [4663], "borrowShares_gte": "1"}})
        if "errors" in d: print("gql err", str(d["errors"])[:200], flush=True); return
        m = d["data"]["marketPositions"]; items += m["items"]; skip += 100
        if not m["items"] or skip >= m["pageInfo"]["countTotal"]: break
    new = {}
    for it in items:
        mid = it["market"]["marketId"]
        if mid in want: new.setdefault(mid, []).append(it["user"]["address"].lower())
    POS.clear(); POS.update(new)
    print("positions refreshed", {k[:8]: len(v) for k, v in POS.items()}, flush=True)
PARAMS = {}
def params(mid):
    if mid not in PARAMS: PARAMS[mid] = get_params(r, mid)
    return PARAMS[mid]
def mb_of(pos, price, lltv): return max_borrow(pos["col"], price, lltv)
def predict_ws(mid, ts0, mkt, pos_map, rate):
    """price curve from oracle override: p(t0), p(S0-1), p(S0), p(S0+600). Returns market-level + per-position predictions."""
    lltv = params(mid)["lltv"]; last = last_update(r, "latest"); S0 = last + PERIOD
    ma = accrue(mkt, rate, ts0)
    p_now = price_at(r, "latest", ts0)
    curve = [(ts0, p_now)]; stale = S0 <= ts0
    if not stale:
        curve += [(S0 - 1, price_at(r, "latest", S0 - 1)), (S0, price_at(r, "latest", S0)), (S0 + 600, price_at(r, "latest", S0 + 600))]
    else:
        curve += [(ts0 + 300, price_at(r, "latest", ts0 + 300))]
    if curve[0][1] is None: return {"oracle_revert_now": True, "S0": S0, "last_obs": last, "n_pos": len(pos_map), "top": []}
    n_rev = sum(1 for _, p in curve if p is None); curve = [(t, p) for t, p in curve if p is not None]
    cd = dict(curve)
    def px(t):
        if t in cd: return cd[t]
        for (ta, pa), (tb, pb) in zip(curve, curve[1:]):
            if ta < t < tb: return pa + (pb - pa) * (t - ta) // (tb - ta)
        return curve[-1][1]
    def liq(pos, t):
        m2 = accrue(ma, rate, t); p = px(t)
        return debt(pos["bs"], m2["tba"], m2["tbs"]) > mb_of(pos, p, lltv)
    horizon = curve[-1][0]; rows = []; flip = 0; flip_usd = 0.0; ndust = 0
    for u, pos in pos_map.items():
        if pos["bs"] == 0: continue
        d_now = debt(pos["bs"], ma["tba"], ma["tbs"]); ratio = d_now / max(1, mb_of(pos, p_now, lltv))
        if d_now < 50_000: ndust += 1; continue   # < $0.05 debt: dust (rounding artefacts), not tracked
        if ratio < 0.8: continue
        T = None; kind = None
        if ratio > 1: T, kind = ts0, "liquidatable_now"
        else:
            # scan curve points then bisect on first flip (price piecewise-linear except exact step between S0-1 and S0)
            pts = sorted({t for t, _ in curve} | ({S0 - 1, S0} if not stale else set()))
            a = ts0
            for b in pts:
                if b <= a: continue
                if liq(pos, b):
                    lo, hi = a, b
                    while hi - lo > 1:
                        mid_ = (lo + hi) // 2
                        if liq(pos, mid_): hi = mid_
                        else: lo = mid_
                    T = hi; kind = "oracle_step_S0" if (not stale and hi == S0) else "interest_or_drift"; break
                a = b
        if kind == "oracle_step_S0": flip += 1; flip_usd += d_now / 1e6
        rows.append({"u": u, "ratio_now": round(ratio, 6), "debt_usd": round(d_now / 1e6, 2), "T": T, "kind": kind})
    rows.sort(key=lambda x: -x["ratio_now"])
    return {"oracle_revert_pts": n_rev, "S0": S0, "last_obs": last, "stale": stale, "p_now": p_now, "p_S0m1": dict(curve).get(S0 - 1), "p_S0": dict(curve).get(S0), "n_pos": len(pos_map),
            "n_ge_0.8": len(rows), "n_dust": ndust, "n_flip_at_S0": flip, "usd_flip_at_S0": round(flip_usd, 2), "top": rows[:15]}
def predict_simple(mid, ts0, mkt, pos_map, rate):
    p = params(mid); price = get_price(r, p["oracle"], "latest")
    if price is None: return None
    ma = accrue(mkt, rate, ts0); rows = []
    for u, pos in pos_map.items():
        if pos["bs"] == 0: continue
        d0 = debt(pos["bs"], ma["tba"], ma["tbs"]); ratio = d0 / max(1, mb_of(pos, price, p["lltv"]))
        if d0 < 50_000 or ratio < 0.9: continue
        T, st = t_star(pos, ma, ts0, rate, price, p["lltv"]); rows.append({"u": u, "ratio_now": round(ratio, 6), "debt_usd": round(d0 / 1e6, 4), "T": T, "kind": st})
    rows.sort(key=lambda x: -x["ratio_now"]); return {"price": price, "n_pos": len(pos_map), "n_ge_0.9": len(rows), "top": rows[:10]}
def cycle(kind):
    bn, ts0 = head()
    mids = list(WS) if kind == "ws" else PONS
    for mid in mids:
        if mid not in POS: continue
        mkt = read_market(mid)
        if not mkt or mkt["fee"] != 0 and False: continue
        p = params(mid); mk = dict(mkt)
        r0 = rate_view(r, p, mk); ma = accrue(mk, r0 or 0, ts0); rate = rate_view(r, p, ma, "latest", ts0 - 1)
        if not rate: continue
        pm = read_positions(mid, POS[mid])
        res = predict_ws(mid, ts0, mk, pm, rate) if kind == "ws" else predict_simple(mid, ts0, mk, pm, rate)
        if res is None: continue
        res.update(t=int(time.time()), block=bn, ts=ts0, market=mid, rate_apr=round(rate / 1e18 * 31536000, 4), util=round(ma["tba"] / max(1, ma["tsa"]), 4), kind=kind)
        log(PRED, res)
last_blk = [None]
def events():
    bn, ts0 = head(); fr = (last_blk[0] + 1) if last_blk[0] else bn - 20
    if bn < fr: return
    ids = list(WS) + PONS
    d = r.call("eth_getLogs", [{"fromBlock": hex(fr), "toBlock": hex(bn), "address": MORPHO, "topics": [LIQ_T, ids]}])
    for l in d.get("result", []) or []:
        data = l["data"][2:]; b = int(l["blockNumber"], 16); h = r.call("eth_getBlockByNumber", [hex(b), False])["result"]
        log(EVT, {"block": b, "ts": int(h["timestamp"], 16), "tx": l["transactionHash"], "txIndex": int(l["transactionIndex"], 16), "market": l["topics"][1], "caller": "0x" + l["topics"][2][26:],
                  "borrower": "0x" + l["topics"][3][26:], "repaid": int(data[0:64], 16), "seized": int(data[128:192], 16), "bad": int(data[192:256], 16)})
    if "result" in d: last_blk[0] = bn
refresh_positions(); last_ref = time.time(); last_simple = 0; nloop = 0
events()
while not stop[0] and time.time() - T_START < LIFE:
    t0 = time.time()
    try:
        if t0 - last_ref > 600: refresh_positions(); last_ref = t0
        cycle("ws")
        if t0 - last_simple > 300: cycle("pons"); last_simple = t0
        events()
        json.dump({"t": int(time.time()), "loops": nloop, "pid": os.getpid(), "started": int(T_START), "expires": int(T_START + LIFE)}, open(HB, "w"))
    except Exception as ex:
        print("loop error", repr(ex)[:300], flush=True); time.sleep(10)
    nloop += 1
    time.sleep(max(0, 60 - (time.time() - t0)))
try:
    if open(PIDF).read().strip() == str(os.getpid()): os.remove(PIDF)
except Exception: pass
print("exit", flush=True)
