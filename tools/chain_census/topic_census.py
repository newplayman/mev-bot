"""Read-only, deterministic full-chain event-signature census."""
from __future__ import annotations
import argparse, gzip, json, os, random, sys, time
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
MAX_EVENT_RPS = 5.0

class ReadOnlyRpc:
    ALLOWED = frozenset({"eth_getLogs", "eth_getTransactionByHash", "eth_getTransactionReceipt", "eth_getBlockByNumber", "eth_blockNumber", "debug_traceTransaction"})
    def __init__(self, url: str, max_rps: float = 5, health_url: str | None = None,
                 pause_file: Path|None=None, stop_file: Path|None=None):
        if max_rps<=0 or max_rps>MAX_EVENT_RPS: raise ValueError(f"event RPC max-rps must be in (0,{MAX_EVENT_RPS:g}]")
        from tools.chain_census.collect import HttpRpcClient
        from tools.chain_census.onchain_quoter import MeteredClient, Pacer, TokenBucket
        self.client = HttpRpcClient(url, SharedP5RateLimiter(max_rps))
        self.health = HttpRpcClient(health_url or url, self.client.rate_limiter)
        self.pause_file,self.stop_file=pause_file,stop_file
        self._pacer_bucket=TokenBucket(max_rps)
        self.pacer=Pacer(self._pacer_bucket,MeteredClient(self.health,self._pacer_bucket),max_rps,max_rps,
                         None,pause_file,2.0,10.0)

    def wait_healthy(self) -> None:
        while True:
            if self.stop_file and self.stop_file.exists(): raise InterruptedError("stop-file requested")
            if self.pacer.tick()=="RUN": return
            time.sleep(.5)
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

def _topics_for_events(names: list[str]) -> list[str]:
    unknown=set(names)-set(SIGNATURES)
    if unknown: raise ValueError(f"unknown event names: {sorted(unknown)}")
    return sorted({topic(SIGNATURES[name]).lower() for name in names})

def _progress_path(out: Path) -> Path:
    return out.with_suffix(out.suffix + ".progress.json")

def _append_gzip_rows(out: Path, rows: list[dict]) -> None:
    out.parent.mkdir(parents=True,exist_ok=True)
    with gzip.open(out,"at",encoding="utf8") as f:
        for row in rows: f.write(json.dumps(row,separators=(",",":"))+"\n")
        f.flush()

def _run_ranges(rpc: Any, ranges: list[tuple[int,int]], out: Path, *, topics: list[str] | None,
                pause_file: Path | None, stop_file: Path | None) -> dict:
    progress=_progress_path(out)
    signature={"topics":topics,"requested_ranges":[[a,b] for a,b in ranges]}
    state=json.loads(progress.read_text()) if progress.exists() else {"completed":[],**signature}
    if any(state.get(k)!=v for k,v in signature.items()): raise ValueError("resume parameters differ from existing progress file")
    completed={(int(x[0]),int(x[1])) for x in state.get("completed",[])}
    for lo,hi in ranges:
        if (lo,hi) in completed: continue
        if stop_file and stop_file.exists(): break
        while pause_file and pause_file.exists() and not (stop_file and stop_file.exists()): time.sleep(.5)
        if stop_file and stop_file.exists(): break
        logs=fetch_range(rpc,lo,hi) if not topics else _fetch_filtered(rpc,lo,hi,topics)
        _append_gzip_rows(out,logs)
        completed.add((lo,hi))
        state={"completed":[[a,b] for a,b in sorted(completed)],**signature}
        tmp=progress.with_suffix(progress.suffix+".tmp")
        tmp.write_text(json.dumps(state,indent=2)+"\n"); os.replace(tmp,progress)
    return {"completed_chunks":len(completed),"stopped":bool(stop_file and stop_file.exists()),"progress":str(progress)}

def _fetch_filtered(rpc: Any, lo: int, hi: int, topics: list[str]) -> list[dict]:
    try:
        result=rpc.call("eth_getLogs",[{"fromBlock":hex(lo),"toBlock":hex(hi),"topics":[topics]}]).get("result")
        if not isinstance(result,list): raise ValueError("eth_getLogs result must be list")
        return result
    except Exception as e:
        if hi>lo and any(x in str(e).lower() for x in ("limit","range","too many","-32005","timeout")):
            mid=(lo+hi)//2
            return _fetch_filtered(rpc,lo,mid,topics)+_fetch_filtered(rpc,mid+1,hi,topics)
        raise

def event_fetch(rpc: Any, start: int, end: int, out: Path, events: list[str], chunk: int=1000,
                pause_file: Path|None=None, stop_file: Path|None=None) -> dict:
    if start<0 or end<start or chunk<1: raise ValueError("invalid block range or chunk")
    topics=_topics_for_events(events)
    ranges=[(lo,min(end,lo+chunk-1)) for lo in range(start,end+1,chunk)]
    return _run_ranges(rpc,ranges,out,topics=topics,pause_file=pause_file,stop_file=stop_file)

def census(rpc: Any, start: int, end: int, sample_frac: float=.1, chunk: int=50, seed: int=5091,
           out: Path|None=None, pause_file: Path|None=None, stop_file: Path|None=None) -> dict:
    sampled=set(sampled_blocks(start,end,sample_frac,seed)); ranges=[]; ordered=sorted(sampled)
    if ordered:
        a=b=ordered[0]
        for x in ordered[1:]:
            if x==b+1 and x-a<chunk: b=x
            else: ranges.append((a,b)); a=b=x
        ranges.append((a,b))
    groups=defaultdict(lambda:{"count":0,"first_block":None,"last_block":None,"examples":[]})
    if out:
        _run_ranges(rpc,ranges,out,topics=None,pause_file=pause_file,stop_file=stop_file)
        raw=[]
        if out.exists():
            with gzip.open(out,"rt",encoding="utf8") as f: raw=[json.loads(line) for line in f if line.strip()]
        log_source=raw
    else:
        log_source=(log for lo,hi in ranges for log in fetch_range(rpc,lo,hi))
    for log in log_source:
        ts=log.get("topics") or []; t0=str(ts[0]).lower() if ts else "UNKNOWN"; emitter=str(log.get("address") or "").lower()
        row=groups[(t0,emitter)]; b=int(log.get("blockNumber","0x0"),16)
        row["count"]+=1; row["first_block"]=b if row["first_block"] is None else min(b,row["first_block"]); row["last_block"]=max(b,row["last_block"] or b)
        if len(row["examples"])<3: row["examples"].append(log.get("transactionHash"))
    rows=[{"topic0":t,"emitter":e,"name":KNOWN.get(t,"UNKNOWN"),**v} for (t,e),v in groups.items()]
    return {"window":{"from":start,"to":end},"sample_frac":sample_frac,"seed":seed,"sampled_blocks":len(sampled),"groups":sorted(rows,key=lambda x:(x["name"]=="UNKNOWN",-x["count"])) ,"unknown": [r for r in rows if r["name"]=="UNKNOWN"]}

def parse_args(argv=None):
    actual=list(sys.argv[1:] if argv is None else argv)
    if actual and actual[0] not in ("census","event_fetch","-h","--help"): actual.insert(0,"census")
    p=argparse.ArgumentParser(); sub=p.add_subparsers(dest="command")
    for command in ("census","event_fetch"):
        q=sub.add_parser(command); q.add_argument("--rpc",required=True); q.add_argument("--from-block",type=int,required=True); q.add_argument("--to-block",type=int,required=True); q.add_argument("--out",type=Path,required=True); q.add_argument("--chunk",type=int,default=50 if command=="census" else 1000); q.add_argument("--max-rps",type=float,default=5); q.add_argument("--health-url",default=None); q.add_argument("--pause-file",type=Path); q.add_argument("--stop-file",type=Path)
        if command=="census": q.add_argument("--sample-frac",type=float,default=.1); q.add_argument("--seed",type=int,default=5091)
        else: q.add_argument("--events",nargs="+",default=["Morpho Blue Liquidate","Aave LiquidationCall","Compound LiquidateBorrow","Chainlink AnswerUpdated","Unverified Morpho-like Liquidate"])
    return p.parse_args(actual)
def main(argv=None):
    a=parse_args(argv)
    if a.max_rps <= 0 or a.max_rps > MAX_EVENT_RPS:
        raise ValueError(f"--max-rps must be in (0,{MAX_EVENT_RPS:g}]")
    rpc=ReadOnlyRpc(a.rpc,a.max_rps,a.health_url,a.pause_file,a.stop_file)
    if a.command=="event_fetch":
        result=event_fetch(rpc,a.from_block,a.to_block,a.out,a.events,a.chunk,a.pause_file,a.stop_file)
    else:
        raw_out=a.out.with_suffix(a.out.suffix+".jsonl.gz")
        data=census(rpc,a.from_block,a.to_block,a.sample_frac,a.chunk,a.seed,raw_out,a.pause_file,a.stop_file)
        data["collection"]={"raw_jsonl_gz":str(raw_out),"progress":str(_progress_path(raw_out))}
        a.out.write_text(json.dumps(data,indent=2)+"\n"); result={"groups":len(data["groups"]),"sampled_blocks":data["sampled_blocks"]}
    print(json.dumps(result)); return 0
if __name__=="__main__": sys.exit(main())
