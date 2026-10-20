import json, sys, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from mw_attribution_full import Pool, USE_URLS, ALLOWED, RPC_LOG, TOTAL_BUDGET, COMPTROLLER, pad32_addr, SEL_GET_ACCOUNT_LIQUIDITY, parse_moonwell_liquidity
new = {r["tx_hash"][:12]: r for r in (json.loads(l) for l in open("l1_rows_moonwell_full.jsonl"))}
old = {r["tx_hash"][:12]: r for r in (json.loads(l) for l in open("l1_rows_prev_final_0424.jsonl")) if r["protocol"] == "Moonwell"}
t = "0x6f66352384"
n, o = new[t], old[t]
print("old window", o["window_blocks"], "new window", n["window_blocks"], "new F", n["first_liquidatable_block"], "L", n["block_number"], "non_mono", n["non_monotonic"])
pool = Pool(USE_URLS, RPC_LOG, budget=TOTAL_BUDGET, allowed=ALLOWED)
L = n["block_number"]; b = n["borrower"]
cd = "0x" + SEL_GET_ACCOUNT_LIQUIDITY + pad32_addr(b)
for blk in [L - 1800, L - 1700, L - 1600, L - 1544, L - 1543, L - 1400, L - 1]:
    r = pool.call("eth_call", [{"to": COMPTROLLER, "data": cd}, hex(blk)])
    e, lq, sf, liqd = parse_moonwell_liquidity(r)
    print(f"  L-{L-blk}: shortfall={sf/1e18:.6f} liquidity={lq/1e18:.6f} liquidatable={liqd}")
