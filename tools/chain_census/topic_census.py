"""Read-only, deterministic full-chain event-signature census."""
from __future__ import annotations
import argparse, json, random, sys, time
from collections import defaultdict
from pathlib import Path
from typing import Any
from Crypto.Hash import keccak
from tools.chain_census.collect import SharedP5RateLimiter, RpcRangeOrLimitError

def topic(signature: str) -> str:
    h = keccak.new(digest_bits=256); h.update(signature.encode()); return "0x" + h.hexdigest()

# Event names are kept as ABI signatures; hashes are always computed at runtime.
SIGNATURES = {
    "Curve TokenExchange": "TokenExchange(address,int128,uint256,int128,uint256)",
    "Curve TokenExchangeUnderlying": "TokenExchangeUnderlying(address,int128,uint256,int128,uint256)",
    "Balancer V2 Swap": "Swap(bytes32,address,address,uint256,uint256)",
    "Solidly/Aerodrome Swap": "Swap(address,uint256,uint256,uint256,uint256,address)",
    "Morpho Blue Liquidate": "Liquidate(bytes32,address,address,uint256,uint256,uint256,uint256,uint256)",
    "Unverified Morpho-like Liquidate": "Liquidate(address,address,address,uint256,uint256,uint256)",
    "Aave LiquidationCall": "LiquidationCall(address,address,address,uint256,uint256,address,bool)",
    "Compound LiquidateBorrow": "LiquidateBorrow(address,address,uint256,address,uint256)",
    "Chainlink AnswerUpdated": "AnswerUpdated(int256,uint256,uint256)",
    "PairCreated": "PairCreated(address,address,address,uint256)",
    "PoolCreated": "PoolCreated(address,address,uint24,int24,address)",
    "V4 Initialize": "Initialize(bytes32,address,address,uint24,int24,address,uint160,int24)",
    "ERC4626 Deposit": "Deposit(address,address,uint256,uint256)",
    "ERC4626 Withdraw": "Withdraw(address,address,address,uint256,uint256)",
    "WETH Deposit": "Deposit(address,uint256)", "WETH Withdrawal": "Withdrawal(address,uint256)",
    "ERC20 Transfer": "Transfer(address,address,uint256)", "ERC20 Approval": "Approval(address,address,uint256)",
}
KNOWN = {topic(v).lower(): k for k,v in SIGNATURES.items()}

class ReadOnlyRpc:
    ALLOWED = frozenset({"eth_getLogs", "eth_getTransactionByHash", "eth_getTransactionReceipt", "eth_getBlockByNumber", "eth_blockNumber", "debug_traceTransaction"})
    def __init__(self, url: str, max_rps: float = 5, health_url: str | None = None):
        from tools.chain_census.collect import HttpRpcClient
        self.client = HttpRpcClient(url, SharedP5RateLimiter(max_rps))
        self.health = HttpRpcClient(health_url or url, self.client.rate_limiter)

    def wait_healthy(self) -> None:
        while True:
            head = int(self.health.call("eth_blockNumber", []).get("result", "0x0"), 16)
            row = self.health.call("eth_getBlockByNumber", [hex(head), False]).get("result") or {}
            try:
                lag = time.time() - int(row["timestamp"], 16)
            except (KeyError, TypeError, ValueError):
                raise RuntimeError("health check returned no valid head timestamp")
            if lag <= 2:
                return
            time.sleep(1)
    def call(self, method: str, params: list[Any]):
        if method not in self.ALLOWED: raise PermissionError(f"RPC method denied: {method}")
        if method not in ("eth_blockNumber", "eth_getBlockByNumber"):
            self.wait_healthy()
        return self.client.call(method, params)

def sampled_blocks(start: int, end: int, frac: float, seed: int = 5091) -> list[int]:
    if not 0 < frac <= 1: raise ValueError("sample-frac must be in (0,1]")
    blocks = list(range(start, end+1)); n = min(len(blocks), max(1, round(len(blocks)*frac)))
    return sorted(random.Random(seed).sample(blocks, n))

def fetch_range(rpc: Any, lo: int, hi: int) -> list[dict]:
    try:
        result = rpc.call("eth_getLogs", [{"fromBlock":hex(lo), "toBlock":hex(hi)}]).get("result")
        if not isinstance(result, list): raise ValueError("eth_getLogs result must be list")
        return result
    except Exception as e:
        if hi > lo and any(x in str(e).lower() for x in ("limit", "range", "too many", "-32005", "timeout")):
            mid=(lo+hi)//2; return fetch_range(rpc,lo,mid)+fetch_range(rpc,mid+1,hi)
        raise

def census(rpc: Any, start: int, end: int, sample_frac: float=.1, chunk: int=50, seed: int=5091) -> dict:
    sampled=set(sampled_blocks(start,end,sample_frac,seed)); ranges=[]; ordered=sorted(sampled)
    if ordered:
        a=b=ordered[0]
        for x in ordered[1:]:
            if x==b+1 and x-a<chunk: b=x
            else: ranges.append((a,b)); a=b=x
        ranges.append((a,b))
    groups=defaultdict(lambda:{"count":0,"first_block":None,"last_block":None,"examples":[]})
    for lo,hi in ranges:
        for log in fetch_range(rpc,lo,hi):
            ts=log.get("topics") or []; t0=str(ts[0]).lower() if ts else "UNKNOWN"; emitter=str(log.get("address") or "").lower()
            row=groups[(t0,emitter)]; b=int(log.get("blockNumber","0x0"),16)
            row["count"]+=1; row["first_block"]=b if row["first_block"] is None else min(b,row["first_block"]); row["last_block"]=max(b,row["last_block"] or b)
            if len(row["examples"])<3: row["examples"].append(log.get("transactionHash"))
    rows=[{"topic0":t,"emitter":e,"name":KNOWN.get(t,"UNKNOWN"),**v} for (t,e),v in groups.items()]
    return {"window":{"from":start,"to":end},"sample_frac":sample_frac,"seed":seed,"sampled_blocks":len(sampled),"groups":sorted(rows,key=lambda x:(x["name"]=="UNKNOWN",-x["count"])) ,"unknown": [r for r in rows if r["name"]=="UNKNOWN"]}

def parse_args(argv=None):
    p=argparse.ArgumentParser(); p.add_argument("--rpc",required=True); p.add_argument("--from-block",type=int,required=True); p.add_argument("--to-block",type=int,required=True); p.add_argument("--out",type=Path,required=True); p.add_argument("--sample-frac",type=float,default=.1); p.add_argument("--chunk",type=int,default=50); p.add_argument("--max-rps",type=float,default=5); p.add_argument("--health-url",default=None); p.add_argument("--seed",type=int,default=5091)
    return p.parse_args(argv)
def main(argv=None):
    a=parse_args(argv)
    if a.max_rps <= 0 or a.max_rps > SharedP5RateLimiter.GLOBAL_MAX_RPS:
        raise ValueError(f"--max-rps must be in (0,{SharedP5RateLimiter.GLOBAL_MAX_RPS:g}]")
    data=census(ReadOnlyRpc(a.rpc,a.max_rps,a.health_url),a.from_block,a.to_block,a.sample_frac,a.chunk,a.seed); a.out.write_text(json.dumps(data,indent=2)+"\n"); print(json.dumps({"groups":len(data["groups"]),"sampled_blocks":data["sampled_blocks"]})); return 0
if __name__=="__main__": sys.exit(main())
