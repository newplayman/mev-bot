import json, time, urllib.request, collections
U = ["https://base.gateway.tenderly.co", "https://base.gateway.tenderly.co"]
H = {"Content-Type": "application/json", "User-Agent": "mev-research-t1check/1.0"}
n = [0]
def rpc(m, p):
    for k in range(6):
        url = U[(n[0] + k) % 2]; n[0] += 1
        try:
            time.sleep(1.0)
            r = json.loads(urllib.request.urlopen(urllib.request.Request(url, data=json.dumps({"jsonrpc": "2.0", "id": 1, "method": m, "params": p}).encode(), headers=H), timeout=30).read())
            if "error" in r: raise RuntimeError(r["error"])
            return r["result"]
        except Exception as e:
            err = e; time.sleep(30 * (k + 1))
    raise err
M = "0xedc817a28e8b93b03976fbd4a3ddbc9f7d176c22"
TR = "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef"
A = "0x0d9d7517fbfcd4a3a7b54f5267f45f6b98e9166d"
t = "0x" + A[2:].rjust(64, "0")
head = int(rpc("eth_blockNumber", []), 16)
out = []; inn = []
b = 52492000
while b <= head:
    e = min(b + 999, head)
    out += rpc("eth_getLogs", [{"fromBlock": hex(b), "toBlock": hex(e), "address": M, "topics": [TR, t]}])
    inn += rpc("eth_getLogs", [{"fromBlock": hex(b), "toBlock": hex(e), "address": M, "topics": [TR, None, t]}])
    b = e + 1
er = int(rpc("eth_call", [{"to": M, "data": "0x182df0f5"}, "latest"]), 16)
f = lambda x: int(x, 16) * er / 1e18 / 1e6
print("IN:", [(int(l["blockNumber"], 16), "0x" + l["topics"][1][-40:], round(f(l["data"]), 2)) for l in inn])
print("OUT:", [(int(l["blockNumber"], 16), "0x" + l["topics"][2][-40:], round(f(l["data"]), 2), l["transactionHash"]) for l in out])
