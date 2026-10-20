#!/usr/bin/env python3
"""verify_samples.py - independent re-computation of every spread sample from its stored RAW eth_call returns.

Does NOT import launch_redo.py. Inputs: spread_samples_S.jsonl (raw returns inside), token_meta.json, refs_S.json.
Checks per sample:
  1. price/deviation recomputed from raw returns == stored values (rel. tol 1e-9)
  2. both sample blocks are 30 apart, both deviations > 1% with the same sign
  3. persistence points: >=2, same sign, >1%
  4. arb_check: zero non-suspect cyclic rows touching the new pool inside the interval, zero swap txs without analysed receipt
Also derives (arithmetic on stored raw numbers, no inference of causes): depth buckets, nominal fee-tier netting.
Writes verify_samples.json.
"""
import collections
import json
from pathlib import Path

H = Path(__file__).resolve().parent
WETH = "0x4200000000000000000000000000000000000006"
NATIVE = "0x" + "00" * 20
V3LIKE = ("uniswap_v3", "slipstream", "pancake_v3")


def canon(a):
    return WETH if a == NATIVE else a


def price_from(pool, rets, dec, base):
    ok, r = rets[0]
    if not ok or r == "0x":
        return None
    k = pool["kind"]
    if k in V3LIKE:
        sq = int(r[2:66], 16)
        ratio = (sq / 2 ** 96) ** 2 if sq else None
    elif k == "uniswap_v4":
        sq = int(r, 16) & ((1 << 160) - 1)
        ratio = (sq / 2 ** 96) ** 2 if sq else None
    else:
        r0, r1 = int(r[2:66], 16), int(r[66:130], 16)
        ratio = (r1 / r0) if r0 and r1 else None
    if ratio is None:
        return None
    p01 = ratio * 10 ** (dec[pool["token0"]] - dec[pool["token1"]])
    return p01 if canon(pool["token0"]) == base else 1.0 / p01


def fee_frac(kind, fee):
    if kind in ("uniswap_v3", "pancake_v3", "uniswap_v4") and fee is not None and fee < 0x800000:
        return fee / 1e6
    if kind == "uniswap_v2":
        return 0.003          # Uniswap V2 constant 0.3 %
    return None               # aerodrome / slipstream / dynamic-fee flag: not derivable from stored fields


def main():
    S = [json.loads(ln) for ln in (H / "spread_samples_S.jsonl").open()]
    meta = json.loads((H / "token_meta.json").read_text())
    dec = {t: (18 if t == NATIVE else m["decimals"]) for t, m in meta.items()}
    dec[NATIVE] = 18
    refs = json.loads((H / "refs_S.json").read_text())
    out = {"n": len(S), "price_mismatch": 0, "block_gap_bad": 0, "dev_sign_bad": 0, "persistence_bad": 0, "arb_check_bad": 0}
    rows = []
    for s in S:
        npool = {**s["new_pool"]}
        base = s["base"]
        # reference pool token0/token1 as stored
        rp = s["ref_pool"]
        ok = True
        for tag in ("eth_call_a", "eth_call_b"):
            e = s[tag]
            pn = price_from(npool, [tuple(x) for x in e["raw_new"]], dec, base)
            pr = price_from(rp, [tuple(x) for x in e["raw_ref"]], dec, base)
            dev = pn / pr - 1 if pn and pr else None
            if dev is None or abs(dev - e["deviation"]) > 1e-9 * max(1, abs(dev)) or abs(pn - e["price_new"]) > 1e-9 * abs(pn):
                out["price_mismatch"] += 1
                ok = False
        a, b = s["eth_call_a"], s["eth_call_b"]
        if b["block"] - a["block"] != 30:
            out["block_gap_bad"] += 1
        if not (abs(a["deviation"]) > 0.01 and abs(b["deviation"]) > 0.01 and (a["deviation"] > 0) == (b["deviation"] > 0)):
            out["dev_sign_bad"] += 1
        pts = s["persistence_coarse_points"]
        if len(pts) < 2 or any(abs(p["deviation"]) <= 0.01 for p in pts) or len({p["deviation"] > 0 for p in pts}) != 1:
            out["persistence_bad"] += 1
        ck = s["arb_check"]
        if ck["cyclic_non_suspect_touching"] != 0 or ck["swap_txs_without_analysed_receipt"] != 0:
            out["arb_check_bad"] += 1
        # derived (arithmetic only)
        dn = s["depth_at_block_a"]["new_pool"]
        dr = s["depth_at_block_a"]["ref_pool"]
        liq = dn.get("liquidity_L")
        new_zero_liq = (liq is not None and int(liq) == 0)
        vq = dn.get("in_range_virtual_quote_reserve_usd")
        val = dn.get("pool_value_usd_est_2x_quote_side")
        qb = dn.get("quote_balance_usd")
        depth_new = vq if vq is not None else val
        fee_new = fee_frac(npool["kind"], s["new_pool_params"].get("fee"))
        rfee = None
        for c in refs[npool["pool"]]["candidates"]:
            if c["pool"] == rp["pool"]:
                rfee = fee_frac(c["kind"], c.get("fee"))
        net = None
        if fee_new is not None and rfee is not None:
            net = abs(a["deviation"]) - fee_new - rfee
        # ESTIMATE (arithmetic on stored raw numbers, not a measurement): fee-less constant-product arbitrage between the new pool (quote-side
        # virtual reserve yA) and the reference pool (yB), no gas: profit ~= yeff * (sqrt(1+d') - 1)^2 with yeff = yA*yB/(yA+yB) and
        # d' = ref/new - 1.  Ignores fees, gas, tick-range boundaries and any price impact beyond the constant-product model.
        yA = dn.get("in_range_virtual_quote_reserve_usd") if dn.get("in_range_virtual_quote_reserve_usd") is not None else dn.get("quote_reserve_usd")
        yB = dr.get("in_range_virtual_quote_reserve_usd") if dr.get("in_range_virtual_quote_reserve_usd") is not None else dr.get("quote_reserve_usd")
        dprime = 1.0 / (1.0 + a["deviation"]) - 1.0 if a["deviation"] > -1 else None
        est = None
        if yA is not None and yB is not None and dprime is not None and dprime > -1 and (yA + yB) > 0:
            est = (yA * yB / (yA + yB)) * ((1.0 + dprime) ** 0.5 - 1.0) ** 2
        rows.append({"est_gross_usd": est, "sample_id": s["sample_id"], "pool": npool["pool"], "pair": f"{s['base_symbol']}/{s['quote_symbol']}",
                     "new_kind": npool["kind"], "ref_kind": rp["kind"], "dev_a": a["deviation"], "dev_b": b["deviation"],
                     "persist_blocks": s["persistence_blocks"], "new_zero_liquidity": new_zero_liq, "depth_new_usd": depth_new,
                     "quote_balance_usd_new": qb, "fee_new": fee_new, "fee_ref": rfee, "dev_minus_fees_a": net,
                     "ref_depth_usd": dr.get("pool_value_usd_est_2x_quote_side") or dr.get("quote_balance_usd")})
    out["rows"] = rows
    # bucket summaries
    def cnt(f):
        sel = [r for r in rows if f(r)]
        return {"samples": len(sel), "distinct_pools": len({r["pool"] for r in sel}), "distinct_pairs": len({r["pair"] for r in sel})}
    d = lambda r: r["depth_new_usd"] if r["depth_new_usd"] is not None else -1
    out["buckets"] = {
        "all_spec_samples": cnt(lambda r: True),
        "new_pool_liquidity_zero_at_block_a": cnt(lambda r: r["new_zero_liquidity"]),
        "new_pool_liquidity_gt0": cnt(lambda r: not r["new_zero_liquidity"]),
        "gt0_and_inrange_virtual_quote_ge_100usd": cnt(lambda r: not r["new_zero_liquidity"] and d(r) >= 100),
        "gt0_and_inrange_virtual_quote_ge_1000usd": cnt(lambda r: not r["new_zero_liquidity"] and d(r) >= 1000),
        "gt0_and_inrange_virtual_quote_ge_10000usd": cnt(lambda r: not r["new_zero_liquidity"] and d(r) >= 10000),
        "fees_known_both": cnt(lambda r: r["dev_minus_fees_a"] is not None),
        "gt0_and_dev_exceeds_nominal_fees_both_pools": cnt(lambda r: not r["new_zero_liquidity"] and r["dev_minus_fees_a"] is not None and r["dev_minus_fees_a"] > 0),
        "gt0_depth_ge_1000usd_and_dev_exceeds_nominal_fees": cnt(lambda r: not r["new_zero_liquidity"] and d(r) >= 1000 and r["dev_minus_fees_a"] is not None and r["dev_minus_fees_a"] > 0),
    }
    e = lambda r: r["est_gross_usd"] if r["est_gross_usd"] is not None else -1
    out["estimate_buckets_gross_usd"] = {
        "ge_0.5": cnt(lambda r: e(r) >= 0.5), "ge_1": cnt(lambda r: e(r) >= 1), "ge_5": cnt(lambda r: e(r) >= 5),
        "ge_10": cnt(lambda r: e(r) >= 10), "ge_100": cnt(lambda r: e(r) >= 100)}
    ests = sorted(e(r) for r in rows if r["est_gross_usd"] is not None)
    out["estimate_summary_usd"] = {"n": len(ests), "median": ests[len(ests) // 2] if ests else None, "max": ests[-1] if ests else None,
                                   "sum": sum(ests)}
    pc = collections.Counter(r["pair"] for r in rows)
    out["samples_per_pair"] = pc.most_common()
    (H / "verify_samples.json").write_text(json.dumps(out, indent=1))
    print({k: v for k, v in out.items() if k not in ("rows",)})


if __name__ == "__main__":
    main()
