#!/usr/bin/env python3
"""T8 helper (read-only): Morpho Blue state decoding + liquidation-time (T*) prediction math. No signing, no tx sending."""
import math
from t5_rpc import sel
MORPHO = "0x9d53d5e3bd5e8d4cbfa6db1ca238aea02e651010"
WAD = 10 ** 18
w = lambda x, i: int(x[2:][i * 64:(i + 1) * 64], 16)
def hx(n): return hex(n)[2:].zfill(64)
S_MARKET = sel("market(bytes32)"); S_POS = sel("position(bytes32,address)"); S_PARAMS = sel("idToMarketParams(bytes32)")
S_PRICE = sel("price()")
S_BRV = sel("borrowRateView((address,address,address,address,uint256),(uint128,uint128,uint128,uint128,uint128,uint128))")
def get_market(r, mid, blk="latest"):
    v = r.ec(MORPHO, S_MARKET + mid[2:], blk)
    if not isinstance(v, str): return None
    return dict(tsa=w(v, 0), tss=w(v, 1), tba=w(v, 2), tbs=w(v, 3), last=w(v, 4), fee=w(v, 5))
def get_pos(r, mid, user, blk="latest"):
    v = r.ec(MORPHO, S_POS + mid[2:] + "0" * 24 + user[2:], blk)
    if not isinstance(v, str): return None
    return dict(ss=w(v, 0), bs=w(v, 1), col=w(v, 2))
def get_params(r, mid, blk="latest"):
    v = r.ec(MORPHO, S_PARAMS + mid[2:], blk)
    if not isinstance(v, str): return None
    return dict(loan=v[2:][24:64], coll=v[2:][64 + 24:128], oracle="0x" + v[2:][128 + 24:192], irm="0x" + v[2:][192 + 24:256], lltv=w(v, 4), raw=[v[2:][i * 64:(i + 1) * 64] for i in range(5)])
def get_price(r, oracle, blk="latest"):
    v = r.ec(oracle, S_PRICE, blk)
    return w(v, 0) if isinstance(v, str) else None
def rate_view(r, params, m, blk="latest", last_override=None):
    """per-second WAD borrow rate from IRM.borrowRateView; last_override sets market.lastUpdate (instantaneous-rate trick)."""
    mk = [m["tsa"], m["tss"], m["tba"], m["tbs"], last_override if last_override is not None else m["last"], m["fee"]]
    data = S_BRV + "".join(params["raw"]) + "".join(hx(x) for x in mk)
    v = r.ec(params["irm"], data, blk)
    return w(v, 0) if isinstance(v, str) else None
def muldiv_up(a, b, c): return (a * b + c - 1) // c
def max_borrow(col, price, lltv): return (col * price // 10 ** 36) * lltv // WAD
def debt(bs, tba, tbs): return muldiv_up(bs, tba + 1, tbs + 10 ** 6)
def accrue(m, rate_ps, t):
    """market after continuous accrual to timestamp t at constant per-second rate (WAD). fee==0 assumed (asserted by caller)."""
    dt = max(0, t - m["last"]); x = rate_ps * dt / WAD
    f = math.expm1(x); tba = int(m["tba"] * (1 + f)); inc = tba - m["tba"]
    return dict(m, tba=tba, tsa=m["tsa"] + inc, last=t)
def t_star(pos, m_at_t0, t0, rate_ps, price, lltv):
    """first integer second T>t0 where debt>maxBorrow assuming const rate & price; m_at_t0 already accrued to t0. returns (T*, status)."""
    mb = max_borrow(pos["col"], price, lltv); d0 = debt(pos["bs"], m_at_t0["tba"], m_at_t0["tbs"])
    if pos["bs"] == 0: return None, "noborrow"
    if d0 > mb: return t0, "already_liquidatable"
    if rate_ps <= 0: return None, "norate"
    need = mb * (m_at_t0["tbs"] + 10 ** 6) / pos["bs"] - 1   # tba threshold
    if need <= m_at_t0["tba"]: return t0, "already_liquidatable"
    sec = math.log(need / m_at_t0["tba"]) / (rate_ps / WAD)
    return t0 + math.floor(sec) + 1, "ok"   # first integer second strictly past threshold

# ---- oracle (TWAP w/ time override) helpers; read-only eth_call with blockOverrides.time ----
ORACLE = "0xCDE9599059f8Ae6D6B9F33A0aF7877827ec75F16"; TWAP = "0x929631b33f4070d6f54477fba3fd27566567daca"
PERIOD = 1800; KEEPER_CYCLE = 1875   # observed median spacing of update() calls (T8 dprobe: 1832-1923 s)
def price_at(r, blk, t, oracle=ORACLE):
    """oracle.price() evaluated on state of block blk but with block.timestamp=t (t >= header ts of blk required)."""
    d = r.call("eth_call", [{"to": oracle, "data": S_PRICE}, blk, {}, {"time": hex(t)}])
    v = d.get("result") if isinstance(d, dict) else None
    return int(v, 16) if v else None
def last_update(r, blk):
    v = r.ec(TWAP, "0x1667bcec", blk); return int(v, 16) if isinstance(v, str) else None
