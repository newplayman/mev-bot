#!/usr/bin/env python3
"""
scan_mw_500.py:
以严格 500 块步长扫描全网 LiquidateBorrow 事件，不传 address 数组避免 400 Bad Request。
在本地过滤是否属于 Moonwell 的 21 个 market。
"""
import os
import json
import time
import urllib.request

WINDOW_START = 51536527
WINDOW_END = 52789326
CHUNK_SIZE = 500

TOPIC_MW_LIQ = "0x298637f684da70674f26509b10f07ec2fbc77a335ab1e7d6215a4b2484d8bb52"
RPC_URL = "https://base.api.pocket.network"

def rpc_call(method, params, timeout=10):
    payload = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode()
    req = urllib.request.Request(RPC_URL, payload, headers={"User-Agent": "mev-research-l1/1.0", "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read())

def main():
    os.makedirs("data", exist_ok=True)
    out_file = "data/moonwell_logs_raw.json"

    # 获取 21 个 market
    res = rpc_call("eth_call", [{"to": "0xfBb21d0380beE3312B33c4353c8936a0F13EF26C", "data": "0xb0772d0b"}, "latest"])
    data = res["result"][2:]
    count = int(data[64:128], 16)
    mw_markets = set()
    for i in range(count):
        start = 128 + i * 64
        mw_markets.add(("0x" + data[start+24:start+64]).lower())
    print(f"Moonwell markets 集合大小: {len(mw_markets)}", flush=True)

    chunks = []
    c = WINDOW_START
    while c <= WINDOW_END:
        tb = min(c + CHUNK_SIZE - 1, WINDOW_END)
        chunks.append((c, tb))
        c = tb + 1

    existing_logs = []
    start_idx = 0
    checkpoint_file = "data/mw_checkpoint.json"
    if os.path.exists(checkpoint_file):
        try:
            with open(checkpoint_file, "r") as f:
                cp = json.load(f)
                start_idx = cp.get("next_idx", 0)
            if os.path.exists(out_file):
                with open(out_file, "r") as f:
                    existing_logs = json.load(f)
            print(f"[*] 发现断点，从 chunk #{start_idx} 续跑，已有日志 {len(existing_logs)} 条", flush=True)
        except Exception:
            pass

    t0 = time.time()
    for idx in range(start_idx, len(chunks)):
        fb, tb = chunks[idx]
        params = {
            "fromBlock": hex(fb),
            "toBlock": hex(tb),
            "topics": [TOPIC_MW_LIQ]
        }
        for retry in range(4):
            try:
                r = rpc_call("eth_getLogs", [params])
                if "result" in r:
                    raw_logs = r["result"]
                    if raw_logs:
                        for l in raw_logs:
                            if l.get("address", "").lower() in mw_markets:
                                existing_logs.append(l)
                    break
                time.sleep(0.3)
            except Exception:
                time.sleep(0.5)

        if (idx + 1) % 25 == 0 or (idx + 1) == len(chunks):
            elapsed = time.time() - t0
            print(f"[Moonwell] 进度: {idx+1}/{len(chunks)} ({((idx+1)/len(chunks))*100:.1f}%) | 耗时: {elapsed:.1f}s | 累计 Moonwell 日志: {len(existing_logs)}", flush=True)
            with open(out_file, "w") as f:
                json.dump(existing_logs, f, indent=2)
            with open(checkpoint_file, "w") as f:
                json.dump({"next_idx": idx + 1}, f)

        time.sleep(0.1) # 保证 <= 3 req/s

    with open(out_file, "w") as f:
        json.dump(existing_logs, f, indent=2)
    print(f"[+] Moonwell 全量扫描完成！共获取 {len(existing_logs)} 笔日志，存入 {out_file}", flush=True)

if __name__ == "__main__":
    main()
