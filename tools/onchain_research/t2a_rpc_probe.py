#!/usr/bin/env python3
"""T2a RPC probe (stdlib only, read-only, <=1 rps, public free endpoints only).

Usage: python3 t2a_rpc_probe.py <chains_input.json> <out.json>
chains_input.json: [{"chainId": int, "name": str, "rpcs": ["https://..", ...]}, ...]
For each RPC: eth_blockNumber, then eth_getLogs over the last 1000 blocks filtered by
topic0 = UniswapV2 Swap (keccak256 of the event signature, computed in keccak_topic.py).
Records OK / error text / latency. 429 -> backoff and retry once, then record.
"""
import json
import sys
import time
import urllib.error
import urllib.request

sys.path.insert(0, __file__.rsplit("/", 1)[0])
from keccak_topic import keccak256  # noqa: E402

TOPIC0 = "0x" + keccak256(b"Swap(address,uint256,uint256,uint256,uint256,address)").hex()
UA = "t2a-chain-research/1.0 (read-only)"
GAP_S = 1.05  # <= 1 rps


def rpc_call(url, method, params, timeout=20):
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode()
    req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json", "User-Agent": UA})
    t0 = time.time()
    for attempt in range(2):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                raw = r.read().decode("utf-8", "replace")
            ms = int((time.time() - t0) * 1000)
            data = json.loads(raw)
            if "error" in data:
                return {"ok": False, "ms": ms, "error": json.dumps(data["error"])[:300]}
            return {"ok": True, "ms": ms, "result": data.get("result")}
        except urllib.error.HTTPError as e:
            if e.code == 429 and attempt == 0:
                time.sleep(10)
                continue
            return {"ok": False, "ms": int((time.time() - t0) * 1000), "error": f"HTTP {e.code}"}
        except Exception as e:  # network / timeout / bad json
            return {"ok": False, "ms": int((time.time() - t0) * 1000), "error": f"{type(e).__name__}: {str(e)[:200]}"}
    return {"ok": False, "error": "unreachable"}


def probe(url):
    out = {"url": url, "topic0": TOPIC0}
    bn = rpc_call(url, "eth_blockNumber", [])
    time.sleep(GAP_S)
    out["blockNumber"] = bn
    if not bn.get("ok") or not isinstance(bn.get("result"), str):
        out["getlogs_ok"] = False
        out["note"] = "eth_blockNumber failed; getLogs skipped"
        return out
    latest = int(bn["result"], 16)
    frm = max(0, latest - 999)
    gl = rpc_call(url, "eth_getLogs", [{
        "fromBlock": hex(frm), "toBlock": hex(latest), "topics": [TOPIC0],
    }], timeout=40)
    time.sleep(GAP_S)
    out["getLogs"] = {"from": frm, "to": latest, **{k: v for k, v in gl.items() if k != "result"}}
    if gl.get("ok"):
        out["getlogs_ok"] = True
        out["getLogs"]["log_count"] = len(gl.get("result") or [])
        out["note"] = "ok"
    else:
        out["getlogs_ok"] = False
        out["note"] = gl.get("error", "error")
    return out


def main():
    with open(sys.argv[1], encoding="utf-8") as f:
        chains = json.load(f)
    results = []
    for c in chains:
        entry = {"chainId": c["chainId"], "name": c["name"], "rpcs": []}
        for url in c["rpcs"]:
            entry["rpcs"].append(probe(url))
        results.append(entry)
    with open(sys.argv[2], "w", encoding="utf-8") as f:
        json.dump({"topic0": TOPIC0, "results": results}, f, ensure_ascii=False, indent=1)
    print("topic0", TOPIC0)


if __name__ == "__main__":
    main()
