#!/usr/bin/env python3
"""
scan_all_stage1.py:
在 U26D 上多线程拉取 4 个借贷协议在窗口 [51536527, 52789326] 内的全部清算日志。
断点续跑：每个协议扫描完成后保存到 <protocol>_logs_raw.json。
"""
import os
import sys
import json
import time
import urllib.request
import urllib.error
from collections import deque

WINDOW_START = 51536527
WINDOW_END = 52789326

TOPIC_AAVE_LIQ = "0xe413a321e8681d831f4dbccbca790d2952b56f977908e45be37335533e005286"
TOPIC_MW_LIQ = "0x298637f684da70674f26509b10f07ec2fbc77a335ab1e7d6215a4b2484d8bb52"
TOPIC_COMP_ABSORB = "0x1547a878dc89ad3c367b6338b4be6a65a5dd74fb77ae044da1e8747ef1f4f62f"
TOPIC_COMP_BUY = "0xacc7908974ffe49d43d586923a72de0b4b8670d0af63adf74645809a41112b35"

RPC_URLS = [
    "https://base.api.pocket.network",
    "https://base.gateway.tenderly.co"
]

def rpc_call(url, method, params, timeout=12):
    payload = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode()
    req = urllib.request.Request(url, payload, headers={"User-Agent": "mev-research-l1/1.0", "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read())

def scan_address_topic(name, addresses, topics, out_file, chunk_size=4000):
    if os.path.exists(out_file):
        with open(out_file, "r") as f:
            data = json.load(f)
        print(f"[{name}] 已存在 {out_file}，包含 {len(data)} 条日志，跳过扫描")
        return data

    print(f"[{name}] 开始全窗扫描 blocks {WINDOW_START}..{WINDOW_END} (共 {WINDOW_END - WINDOW_START + 1} 块)...")
    cur = WINDOW_START
    chunks = []
    while cur <= WINDOW_END:
        to_b = min(cur + chunk_size - 1, WINDOW_END)
        chunks.append((cur, to_b))
        cur = to_b + 1

    all_logs = []
    t0 = time.time()
    for idx, (f_b, t_b) in enumerate(chunks):
        params = {
            "fromBlock": hex(f_b),
            "toBlock": hex(t_b),
            "topics": topics
        }
        if addresses:
            params["address"] = addresses

        # 轮询 pocket
        success = False
        for retry in range(5):
            try:
                res = rpc_call("https://base.api.pocket.network", "eth_getLogs", [params])
                if "result" in res:
                    logs = res["result"]
                    if logs:
                        all_logs.extend(logs)
                    success = True
                    break
                else:
                    err = res.get("error")
                    print(f"[{name}] chunk {f_b}..{t_b} 错误: {err}, retry {retry}...")
                    time.sleep(1.0)
            except Exception as e:
                time.sleep(1.0 + retry * 0.5)

        if not success:
            print(f"[!] [{name}] chunk {f_b}..{t_b} 失败!")

        if (idx + 1) % 25 == 0 or (idx + 1) == len(chunks):
            elapsed = time.time() - t0
            print(f"[{name}] 进度: {idx+1}/{len(chunks)} ({((idx+1)/len(chunks))*100:.1f}%) | 耗时: {elapsed:.1f}s | 累计日志: {len(all_logs)}")
        time.sleep(0.3)  # 严格保持 <=3 rps

    with open(out_file, "w") as f:
        json.dump(all_logs, f, indent=2)
    print(f"[{name}] 扫描完成！共获取 {len(all_logs)} 条日志，写入 {out_file}")
    return all_logs

def main():
    os.makedirs("data", exist_ok=True)

    # 1. Aave v3
    scan_address_topic(
        "Aave_v3",
        ["0xA238Dd80C259a72e81d7e4664a9801593F98d1c5"],
        [TOPIC_AAVE_LIQ],
        "data/aave_logs_raw.json",
        chunk_size=4000
    )

    # 2. Seamless
    scan_address_topic(
        "Seamless",
        ["0x8F44Fd754285aa6A2b8B9B97739B79746e0475a7"],
        [TOPIC_AAVE_LIQ],
        "data/seamless_logs_raw.json",
        chunk_size=4000
    )

    # 3. Compound v3 (Comet)
    comet_markets = [
        "0xb125E6687d4313864e53df431d5425969c15Eb2F", # cUSDCv3
        "0x46e6b214b524310239732D51387075E0e70970bf", # cWETHv3
        "0x9c4ec768c28520B50860ea7a15bd7213a9fF58bf"  # cUSDbCv3
    ]
    # AbsorbDebt + BuyCollateral
    scan_address_topic(
        "Compound_v3",
        comet_markets,
        [[TOPIC_COMP_ABSORB, TOPIC_COMP_BUY]],
        "data/compound_logs_raw.json",
        chunk_size=4000
    )

    # 4. Moonwell
    # 从 Comptroller 取 21 个 markets
    res = rpc_call("https://base.api.pocket.network", "eth_call", [{"to": "0xfBb21d0380beE3312B33c4353c8936a0F13EF26C", "data": "0xb0772d0b"}, "latest"])
    data = res["result"][2:]
    count = int(data[64:128], 16)
    mw_markets = []
    for i in range(count):
        start = 128 + i * 64
        addr = "0x" + data[start+24:start+64]
        mw_markets.append(addr)
    print(f"Moonwell markets 数量: {len(mw_markets)}")

    scan_address_topic(
        "Moonwell",
        mw_markets,
        [TOPIC_MW_LIQ],
        "data/moonwell_logs_raw.json",
        chunk_size=3000
    )

if __name__ == "__main__":
    main()
