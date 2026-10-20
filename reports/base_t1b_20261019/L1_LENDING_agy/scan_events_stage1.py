#!/usr/bin/env python3
"""
scan_events_stage1.py:
快速核验候选借贷协议在窗口 [51536527, 52789326] 内的清算事件计数。
"""
import json
import time
import urllib.request
import concurrent.futures

WINDOW_START = 51536527
WINDOW_END = 52789326

TOPIC_AAVE_LIQ = "0xe413a321e8681d831f4dbccbca790d2952b56f977908e45be37335533e005286"
TOPIC_MW_LIQ = "0x298637f684da70674f26509b10f07ec2fbc77a335ab1e7d6215a4b2484d8bb52"
TOPIC_COMP_ABSORB = "0x1547a878dc89ad3c367b6338b4be6a65a5dd74fb77ae044da1e8747ef1f4f62f"
TOPIC_COMP_BUY = "0xacc7908974ffe49d43d586923a72de0b4b8670d0af63adf74645809a41112b35"

RPC_URL = "https://base.api.pocket.network"

def rpc_call(method, params, timeout=10):
    payload = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode()
    req = urllib.request.Request(RPC_URL, payload, headers={"User-Agent": "mev-research-l1/1.0", "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read())

def scan_protocol_chunks(addresses, topics, start_block, end_block, chunk_size=5000):
    chunks = []
    cur = start_block
    while cur <= end_block:
        to_b = min(cur + chunk_size - 1, end_block)
        chunks.append((cur, to_b))
        cur = to_b + 1

    total_logs = []
    # 按 2 并发，每次 sleep 0.25s 保证不超过 2 rps
    def fetch_chunk(c):
        f_b, t_b = c
        params = {
            "fromBlock": hex(f_b),
            "toBlock": hex(t_b),
            "topics": topics
        }
        if addresses:
            params["address"] = addresses
        for retry in range(3):
            try:
                res = rpc_call("eth_getLogs", [params])
                if "result" in res:
                    return res["result"]
                time.sleep(1)
            except Exception as e:
                time.sleep(1.5)
        return []

    # 为了 15 分钟内完成，我们先抽样采样或者全量扫描
    # 如果全量 250 chunks * 0.25s = 60s
    with concurrent.futures.ThreadPoolExecutor(max_workers=3) as executor:
        for logs in executor.map(fetch_chunk, chunks):
            total_logs.extend(logs)
            time.sleep(0.15)
    return total_logs

if __name__ == "__main__":
    print("[*] 开始扫描 Aave v3...")
    t0 = time.time()
    aave_logs = scan_protocol_chunks(["0xA238Dd80C259a72e81d7e4664a9801593F98d1c5"], [TOPIC_AAVE_LIQ], WINDOW_START, WINDOW_END)
    print(f"Aave v3 清算日志数: {len(aave_logs)}, 耗时: {time.time()-t0:.1f}s")
    with open("aave_logs.json", "w") as f:
        json.dump(aave_logs, f)
