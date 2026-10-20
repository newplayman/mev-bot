#!/usr/bin/env python3
"""mw_arrival_diag.py: 对 window>=2 平静日净额 Top-N 的清算，复盘“机会到达时点”：
在 L-1800..L-1 若干块读取 借款人在抵押 mToken 的余额(USD 估值) 与 shortfall，区分
(a) 头寸长期可清算且抵押一直在 -> 真“慢”机会；(b) 抵押/资金是临近 L 才出现 -> 其实是到达时点竞速。
只读；复用 mw_attribution_full.Pool（同一 RPC 纪律与日志）。"""
import json, sys, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from mw_attribution_full import Pool, RpcRevert, RpcFail, USE_URLS, ALLOWED, RPC_LOG, TOTAL_BUDGET, COMPTROLLER, pad32_addr, SEL_GET_ACCOUNT_LIQUIDITY

N = int(sys.argv[1]) if len(sys.argv) > 1 else 20
rows = [json.loads(l) for l in open("l1_rows_moonwell_full.jsonl")]
sub = [r for r in rows if r["trigger_class"] == "PRE_BLOCK" and (r["window_blocks"] or 0) >= 2 and not r["is_burst"]]
sub.sort(key=lambda r: -(r["net_est_usd"] or 0))
sub = sub[:N]
pool = Pool(USE_URLS, RPC_LOG, budget=TOTAL_BUDGET, allowed=ALLOWED)
OFFS = [1800, 600, 200, 60, 20, 5, 2, 1]
out = open("mw_arrival_diag.jsonl", "a")
for r in sub:
    L = r["block_number"]
    b = r["borrower"]
    usd_per = r["seized_usd"] / r["collateral_amount"] if r["collateral_amount"] else 0
    rec = {"tx_hash": r["tx_hash"], "day": r["day_utc"], "net": r["net_est_usd"], "repay_usd": r["repay_usd"], "borrower": b, "points": []}
    for o in OFFS:
        blk = L - o
        try:
            bal = int(pool.call("eth_call", [{"to": r["collateral_asset"], "data": "0x70a08231" + pad32_addr(b)}, hex(blk)]), 16)
            liq = pool.call("eth_call", [{"to": COMPTROLLER, "data": "0x" + SEL_GET_ACCOUNT_LIQUIDITY + pad32_addr(b)}, hex(blk)])
            sf = int(liq[2 + 128:2 + 192], 16) / 1e18
            lq = int(liq[2 + 64:2 + 128], 16) / 1e18
            rec["points"].append({"L_minus": o, "coll_usd": round(bal * usd_per, 2), "shortfall_usd": round(sf, 2), "liquidity_usd": round(lq, 2)})
        except (RpcRevert, RpcFail) as e:
            rec["points"].append({"L_minus": o, "err": str(e)[:80]})
    out.write(json.dumps(rec) + "\n")
    out.flush()
    print(r["tx_hash"][:12], r["day_utc"], "net", r["net_est_usd"], "repay", r["repay_usd"], "borrower", b[:8])
    print("   ", [(p["L_minus"], p.get("coll_usd"), p.get("shortfall_usd")) for p in rec["points"]], flush=True)
print("budget used", pool.used)
