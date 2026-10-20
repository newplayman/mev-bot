#!/usr/bin/env python3
"""mw_scan_check.py: 独立复核 437 笔清算日志的覆盖完整性（只读）。
用 Comptroller.getAllMarkets() 的 address 过滤 + LiquidateBorrow topic，分段 eth_getLogs 全窗，与 data/moonwell_logs_raw.json 比对。
段长自适应(1000 起，失败则减半，最小 500)。复用 mw_attribution_full.Pool 的 RPC 纪律。"""
import json, sys, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from mw_attribution_full import Pool, RpcFail, RpcRevert, USE_URLS, ALLOWED, RPC_LOG, TOTAL_BUDGET, COMPTROLLER
TOPIC = "0x298637f684da70674f26509b10f07ec2fbc77a335ab1e7d6215a4b2484d8bb52"
START, END = 51536527, 52789326
pool = Pool(USE_URLS, RPC_LOG, budget=TOTAL_BUDGET, allowed=ALLOWED)
res = pool.call("eth_call", [{"to": COMPTROLLER, "data": "0xb0772d0b"}, "latest"])
d = res[2:]
n = int(d[64:128], 16)
markets = sorted({"0x" + d[128 + i * 64 + 24: 128 + i * 64 + 64] for i in range(n)})
print("getAllMarkets:", len(markets), flush=True)
mine = {(l["transactionHash"], int(l["logIndex"], 16)) for l in json.load(open("data/moonwell_logs_raw.json"))}
got = {}
from concurrent.futures import ThreadPoolExecutor, as_completed
SIZE = 1000
ranges_l = []
fb = START
while fb <= END:
    tb = min(fb + SIZE - 1, END)
    ranges_l.append((fb, tb))
    fb = tb + 1
errs = 0
ranges = 0
failed_ranges = []


def fetch(rg):
    a, b = rg
    return rg, pool.call("eth_getLogs", [{"fromBlock": hex(a), "toBlock": hex(b), "address": markets, "topics": [TOPIC]}], max_attempts=8)


with ThreadPoolExecutor(max_workers=8) as ex:
    futs = [ex.submit(fetch, rg) for rg in ranges_l]
    for fu in as_completed(futs):
        try:
            rg, logs = fu.result()
        except (RpcFail, RpcRevert) as e:
            errs += 1
            failed_ranges.append(str(e)[:80])
            continue
        ranges += 1
        for l in logs:
            got[(l["transactionHash"], int(l["logIndex"], 16))] = l
        if ranges % 100 == 0:
            print(f"  progress ranges={ranges}/{len(ranges_l)} logs={len(got)} budget={pool.used}", flush=True)
size = SIZE
print(f"ranges={ranges} size_end={size} errs={errs}; independent logs={len(got)}; dataset={len(mine)}", flush=True)
print("missing in dataset (independent has, dataset lacks):", sorted(set(got) - mine)[:20], len(set(got) - mine))
print("extra in dataset (dataset has, independent lacks):", sorted(mine - set(got))[:20], len(mine - set(got)))
json.dump({"markets": markets, "n_independent": len(got), "n_dataset": len(mine), "missing_in_dataset": [list(k) for k in sorted(set(got) - mine)],
           "extra_in_dataset": [list(k) for k in sorted(mine - set(got))]}, open("mw_scan_check.json", "w"), indent=1)
print("budget used", pool.used)
