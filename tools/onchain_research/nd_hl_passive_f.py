#!/usr/bin/env python3
"""Read-only HyperCore/HyperEVM passive sampler. No signing or tx methods exist here."""
from __future__ import annotations

import argparse, gzip, hashlib, json, os, random, shutil, signal, sys, time, urllib.error, urllib.request
from collections import deque
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

HL_INFO = "https://api.hyperliquid.xyz/info"
EVM_RPC = "https://rpc.hyperliquid.xyz/evm"
CHAIN_ID = 999
V3_FACTORY = "0xf0db7b58379503491d857db50ac9ece64c653918"  # Uniswap official HyperEVM deployment docs
V3_QUOTER_V2 = "0x7dfd4f31be6814d2906bde155c3e1b146eac1468"
V3_VENUES = [
    {"name":"Uniswap V3","factory":V3_FACTORY,"quoter_v2":V3_QUOTER_V2,"source":"https://developers.uniswap.org/docs/protocols/v3/deployments/v3-hyperevm-deployments"},
    {"name":"HyperSwap V3","factory":"0xb1c0fa0b789320044a6f623cfe5ebda9562602e3","quoter_v2":"0x03a918028f22d9e1473b7959c927ad7425a45c7c","source":"https://docs.hyperswap.exchange/docs/amm/contracts/hyper-evm/v3/"},
]
V3_FEES = (100, 500, 3000, 10000)
CORE_WRITER = "0x3333333333333333333333333333333333333333"
CORE_USDC_SYSTEM = "0x6b9e773128f453f5c2c60935ee2de2cbc5390a24"
CORE_RAW_ACTION_TOPIC = "0x8c7f585fb295f7eb1e6aeb8fba61b23a4fe60beda405f0045073b185c74412e3"
V3_SWAP_TOPIC = "0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67"
MORPHO_LIQUIDATE_TOPIC = "0xa4946ede45d0c6f06a0f5ce92c9ad3b4751452d2fe0e25010783bcab57a67e41"
AAVE_LIQUIDATION_TOPIC = "0xe413a321e8681d831f4dbccbca790d2952b56f977908e45be37335533e005286"
FELIX_LIQUIDATION_TOPIC = "0x7243af9a1cff94d3429b2ee00b78c1c10589259f20dc167cb67704f38f9e824e"
MORPHO = "0x68e37de8d93d3496ae143f2e900490f6280c57cd"
HYPERLEND_POOL = "0x00a89d7a5a02160f20150ebea7a2b5e4879a1a8b"
FELIX_TROVE_MANAGERS = ["0x3100f4e7bda2ed2452d9a57eb30260ab071bbe62","0xbbe5f227275f24b64bd290a91f55723a00214885","0x7c07bb77b1cf9a5b40d92f805c10d90c90957e4a","0x58446c58caa8a6f6cc8be343f812ebf0b997c001"]
MAX_RESPONSE = 8 * 1024 * 1024
MAX_BYTES = 8 * 1024**3
STOP = False

def utc() -> str:
    return datetime.now(timezone.utc).isoformat()

def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()

def file_sha256(path: Path):
    h=hashlib.sha256()
    try:
        with path.open("rb") as f:
            for part in iter(lambda:f.read(1024*1024),b""): h.update(part)
        return h.hexdigest()
    except FileNotFoundError: return "UNKNOWN"

def summarize_pool_checks(manifest_path: Path):
    checks=[]; venue_by_factory={v["factory"].lower():v["name"] for v in V3_VENUES}
    try:
        for line in manifest_path.read_text().splitlines():
            row=json.loads(line); req=row.get("request",{}); params=req.get("params",[])
            call=params[0] if req.get("method")=="eth_call" and params and isinstance(params[0],dict) else {}
            venue=venue_by_factory.get(call.get("to","").lower())
            if not venue or not call.get("data","").lower().startswith("0x1698ee82"): continue
            path=row.get("raw_path")
            try:
                if path:
                    raw=Path(path).read_bytes(); raw=gzip.decompress(raw) if path.endswith(".gz") else raw
                    response=json.loads(raw); value=response.get("result"); error=response.get("error")
                else: value=error=None
            except Exception as e: value=None; error=str(e)
            checks.append({"venue":venue,"status":row.get("status"),"selector":call.get("data")[:10],"fee_units":int(call["data"][-64:],16),"result":value,"zero_address":bool(value and int(value,16)==0),"rpc_error":error,"response_sha256":row.get("response_sha256")})
    except FileNotFoundError: pass
    return {"calls":len(checks),"by_venue":{name:{"calls":sum(x["venue"]==name for x in checks),"zero_addresses":sum(x["venue"]==name and x["zero_address"] for x in checks),"rpc_errors":sum(x["venue"]==name and bool(x["rpc_error"]) for x in checks)} for name in venue_by_factory.values()},"zero_addresses":sum(x["zero_address"] for x in checks),"rpc_errors":sum(bool(x["rpc_error"]) for x in checks),"checks":checks}

class Budget:
    """One process-wide rolling-window request/weight limiter."""
    def __init__(self, rpc_per_min=50, hl_weight_per_min=600):
        self.rpc_cap, self.hl_cap = rpc_per_min, hl_weight_per_min
        self.rpc, self.hl = deque(), deque()
    @staticmethod
    def _wait(q, cap, cost=1, deadline=None):
        now = time.monotonic()
        while q and now - q[0][0] >= 60: q.popleft()
        used = sum(x[1] for x in q)
        if used + cost > cap:
            delay=max(.05, 60 - (now-q[0][0]) + .02)
            if deadline is not None and now+delay>=deadline: raise TimeoutError("hard deadline reached while waiting for request budget")
            if STOP: raise RuntimeError("stop requested while waiting for request budget")
            time.sleep(delay)
            return Budget._wait(q, cap, cost, deadline)
        q.append((now, cost))
    def take(self, kind, cost=1, deadline=None):
        if kind == "rpc": self._wait(self.rpc, self.rpc_cap, cost, deadline)
        else: self._wait(self.hl, self.hl_cap, cost, deadline)

class Client:
    def __init__(self, data_dir: Path, budget: Budget, timeout=12, min_free_bytes=2*1024**3, deadline=None):
        self.root, self.budget, self.timeout, self.min_free_bytes, self.deadline = data_dir, budget, timeout, min_free_bytes, deadline
        self.root.mkdir(parents=True, exist_ok=True)
        self.manifest = self.root / "manifest.jsonl"
        self.bytes_used = sum(p.stat().st_size for p in self.root.rglob("*") if p.is_file())
    def post(self, url, payload, kind, weight=1, tag="raw"):
        body = json.dumps(payload, separators=(",", ":")).encode()
        last = None
        for attempt in range(5):
            if STOP: raise RuntimeError("stop requested")
            if self.deadline is not None and time.monotonic()>=self.deadline: raise TimeoutError("hard deadline reached before request")
            self.budget.take(kind, weight, self.deadline)
            req = urllib.request.Request(url, data=body, headers={"Content-Type":"application/json","User-Agent":"nd-hl-passive/1.0"}, method="POST")
            started = time.time()
            try:
                timeout=min(self.timeout,max(.1,self.deadline-time.monotonic())) if self.deadline is not None else self.timeout
                with urllib.request.urlopen(req, timeout=timeout) as response:
                    data = response.read(MAX_RESPONSE + 1)
                    status = response.status
                if len(data) > MAX_RESPONSE: raise ValueError("response exceeds 8 MiB cap")
                if status == 429: raise urllib.error.HTTPError(url, 429, "rate limited", {}, None)
                obj = json.loads(data)
                rpc_error=obj.get("error") if isinstance(obj,dict) else None
                if rpc_error and (rpc_error.get("code")==-32005 or "rate limit" in str(rpc_error.get("message","")).lower() or "invalid block height" in str(rpc_error.get("message","")).lower()):
                    last=f"RPC retryable error: {rpc_error}"
                    self._store(tag,url,payload,status,data,started,last)
                    if attempt<4: self._retry_wait(min(60, 0.5 * (2**attempt) if "invalid block height" in str(rpc_error.get("message","")).lower() else 5*(2**attempt)))
                    continue
                self._store(tag, url, payload, status, data, started, None)
                return obj
            except urllib.error.HTTPError as e:
                last = f"HTTP {e.code}"
                self._store(tag, url, payload, e.code, b"", started, last)
                if e.code != 429 and e.code < 500: break
            except Exception as e:
                last = f"{type(e).__name__}: {e}"
                self._store(tag, url, payload, None, b"", started, last)
            if attempt < 4: self._retry_wait(min(60, 5*(2**attempt) + random.random()))
        raise RuntimeError(last or "request failed")
    def _retry_wait(self, delay):
        if STOP: raise RuntimeError("stop requested during retry backoff")
        if self.deadline is not None:
            remaining=self.deadline-time.monotonic()
            if remaining<=0: raise TimeoutError("hard deadline reached during retry backoff")
            delay=min(delay,remaining)
        time.sleep(delay)
        if self.deadline is not None and time.monotonic()>=self.deadline: raise TimeoutError("hard deadline reached during retry backoff")
    def write_bytes(self,path,data,append=False):
        path=Path(path); old=path.stat().st_size if path.exists() else 0
        # T2 T085: append adds bytes; overwrite replaces old length.
        projected=self.bytes_used+(len(data) if append else len(data)-old)
        if projected>MAX_BYTES: raise RuntimeError("8 GiB data_dir cap reached including reports and decoded events")
        if shutil.disk_usage(self.root).free-len(data)<self.min_free_bytes: raise RuntimeError("remaining disk below configured safety threshold")
        with path.open("ab" if append else "wb") as f:f.write(data)
        self.bytes_used=projected
    def _store(self, tag, url, payload, status, data, started, error):
        if data:
            if self.bytes_used + len(data) > MAX_BYTES: raise RuntimeError("8 GiB data_dir cap reached")
            if shutil.disk_usage(self.root).free < self.min_free_bytes: raise RuntimeError("remaining disk below configured safety threshold")
        stamp = datetime.fromtimestamp(started, timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")
        stored=gzip.compress(data,compresslevel=6,mtime=0) if data else b""
        name = f"{stamp}_{tag}_{sha256(data or str(error).encode())[:12]}.json.gz"
        path = self.root / name
        suffix=0
        while path.exists():
            suffix+=1; path=self.root/f"{stamp}_{tag}_{sha256(data or str(error).encode())[:12]}_{suffix}.json.gz"
        if data:
            if self.bytes_used + len(stored) > MAX_BYTES: raise RuntimeError("8 GiB data_dir cap reached including manifest")
            with path.open("xb") as f: f.write(stored)
        row = {"utc":datetime.fromtimestamp(started, timezone.utc).isoformat(),"url":url,"request":payload,"status":status,"response_bytes":len(data),"response_sha256":sha256(data) if data else "UNKNOWN","stored_bytes":len(stored),"stored_sha256":sha256(stored) if stored else "UNKNOWN","content_encoding":"gzip","raw_path":str(path) if data else None,"error":error}
        manifest_line=json.dumps(row,sort_keys=True)+"\n"
        with self.manifest.open("a") as f: f.write(manifest_line)
        self.bytes_used += len(stored) + len(manifest_line.encode())

def rpc(client, method, params, tag=None):
    result=client.post(EVM_RPC,{"jsonrpc":"2.0","id":1,"method":method,"params":params},"rpc",tag=tag or method)
    if "error" in result: raise RuntimeError(str(result["error"]))
    return result["result"]

def hl(client, payload, weight=2, tag="hl"):
    return client.post(HL_INFO,payload,"hl",weight,tag)

def topic(sig: str) -> str: return "0x"+hashlib.sha3_256(sig.encode()).hexdigest()

def chunks(a: int,b: int,size=1000):
    n=max(1,min(1000,size))
    while a<=b:
        e=min(b,a+n-1)
        yield a,e
        a=e+1

def abi_word_int(n: int) -> str:
    return format(n, "064x")

def abi_word_address(a: str) -> str:
    if len(a)!=42 or not a.startswith("0x"): raise ValueError("bad address")
    return a[2:].lower().rjust(64,"0")

def evm_call(client, to, data, tag, block_tag="latest"):
    return rpc(client,"eth_call",[{"to":to,"data":data},block_tag],tag)

def normalize_spot_meta(meta):
    """Accept the documented spotMeta object and its older [universe,tokens] wire shape."""
    if isinstance(meta, dict) and isinstance(meta.get("universe"), list) and isinstance(meta.get("tokens"), list): return meta
    if isinstance(meta, list) and meta and isinstance(meta[0], dict):
        if isinstance(meta[0].get("universe"), list) and isinstance(meta[0].get("tokens"), list): return meta[0]
        if len(meta)>=2 and isinstance(meta[0], list) and isinstance(meta[1], list): return {"universe":meta[0],"tokens":meta[1]}
    raise ValueError("spotMeta response does not contain universe and token metadata")

def pair_overlaps(meta, token_evm_overrides=None):
    meta=normalize_spot_meta(meta)
    tokens=meta.get("tokens",[]); candidates=[]
    overrides=token_evm_overrides or {}
    for market in meta.get("universe",[]):
        ids=market.get("tokens",[])
        if len(ids)!=2 or max(ids)>=len(tokens): continue
        a,b=(tokens[i] for i in ids)
        name_a,name_b=a.get("name"),b.get("name")
        override_a=overrides.get(name_a) if isinstance(overrides,dict) else None
        override_b=overrides.get(name_b) if isinstance(overrides,dict) else None
        ea=(override_a.get("address") if override_a else None) or (a.get("evmContract") or {}).get("address")
        eb=(override_b.get("address") if override_b else None) or (b.get("evmContract") or {}).get("address")
        if not ea or not eb or ea.lower()==eb.lower(): continue
        # HyperCore's native USDC system address is not the AMM-usable bridged USDC token.
        if CORE_USDC_SYSTEM in (ea.lower(),eb.lower()): continue
        extra_a=(override_a.get("evm_extra_wei_decimals") if override_a and "evm_extra_wei_decimals" in override_a else (override_a.get("evm_decimals")-a.get("weiDecimals") if override_a and "evm_decimals" in override_a and isinstance(a.get("weiDecimals"),int) else (a.get("evmContract") or {}).get("evm_extra_wei_decimals")))
        extra_b=(override_b.get("evm_extra_wei_decimals") if override_b and "evm_extra_wei_decimals" in override_b else (override_b.get("evm_decimals")-b.get("weiDecimals") if override_b and "evm_decimals" in override_b and isinstance(b.get("weiDecimals"),int) else (b.get("evmContract") or {}).get("evm_extra_wei_decimals")))
        provenance="configured token_evm_overrides" if (override_a or override_b) else "Hyperliquid public spotMeta token.evmContract.address"
        candidates.append({"core_market":market.get("name"),"market_index":market.get("index"),"base":{"name":a.get("name"),"address":ea,"wei_decimals":a.get("weiDecimals"),"evm_extra_wei_decimals":extra_a},"quote":{"name":b.get("name"),"address":eb,"wei_decimals":b.get("weiDecimals"),"evm_extra_wei_decimals":extra_b},"mapping_provenance":provenance})
    return candidates

def compute_net_bps(gross_edge_bps, core_fee_bps, gas_cost_quote_units, notional_quote_units):
    """Subtract known costs from executable gross edge; unknown inputs stay UNKNOWN."""
    vals=(gross_edge_bps,core_fee_bps,gas_cost_quote_units,notional_quote_units)
    if any(not isinstance(x,(int,float)) for x in vals) or notional_quote_units<=0: return "UNKNOWN"
    gas_bps=gas_cost_quote_units/notional_quote_units*10000
    return gross_edge_bps-core_fee_bps-gas_bps

def actor_concentration(receipts):
    """Use transaction receipt.from only; pool/router event senders are not actors."""
    actors=[]
    for receipt in receipts:
        actor=receipt.get("from") if isinstance(receipt,dict) else None
        if isinstance(actor,str) and actor.startswith("0x") and len(actor)==42: actors.append(actor.lower())
    if not actors: return {"top1_share":"UNKNOWN","actor_evidence_count":0,"unique_actors":0,"actor_counts":{},"basis":"transaction receipt.from"}
    counts={a:actors.count(a) for a in set(actors)}
    return {"top1_share":max(counts.values())/len(actors),"actor_evidence_count":len(actors),"unique_actors":len(counts),"actor_counts":counts,"basis":"transaction receipt.from"}

def continuous_one_second_blocks(rows, minimum=2):
    """Require consecutive block numbers, parent hashes, exact 1s timestamps and matched quote evidence."""
    if len(rows)<minimum: return {"persistent_one_second_blocks":"UNKNOWN","status":"UNKNOWN","reason":"insufficient matched block/book rows"}
    ordered=sorted(rows,key=lambda r:r.get("block_number",-1))
    run=1; best=1
    for prev,cur in zip(ordered,ordered[1:]):
        matched=prev.get("asset_id")==cur.get("asset_id") and prev.get("core_book_utc") and cur.get("core_book_utc") and prev.get("pool_quote_utc") and cur.get("pool_quote_utc")
        linked=cur.get("block_number")==prev.get("block_number",-2)+1 and str(cur.get("parent_hash","")).lower()==str(prev.get("block_hash","")).lower()
        timed=cur.get("timestamp",0)-prev.get("timestamp",0)==1
        run=run+1 if matched and linked and timed else 1; best=max(best,run)
    return {"persistent_one_second_blocks":best if best>=minimum else 0,"status":"MEASURED" if best>=minimum else "NOT_SUSTAINED","matched_block_rows":len(ordered)}

def verify_token_contract(client, token):
    code=rpc(client,"eth_getCode",[token["address"],"latest"],"token_code")
    if code in ("0x","0x0"): raise ValueError(f"no bytecode at token address for {token['name']}")
    decimals_error=None
    try:
        raw=evm_call(client,token["address"],"0x313ce567","token_decimals")
        decimals=int(raw,16)
    except Exception as e:
        decimals=None; decimals_error=f"{type(e).__name__}: {e}"
    extra=token.get("evm_extra_wei_decimals")
    predicted=token["wei_decimals"]+extra if isinstance(extra,int) else None
    token.update({"evm_decimals_chain":decimals if decimals is not None else "UNKNOWN","evm_decimals_meta_formula":predicted if predicted is not None else "UNKNOWN","decimals_match":decimals==predicted if decimals is not None else "UNKNOWN","decimals_error":decimals_error,"code_bytes":(len(code)-2)//2,"identity_provenance":"spotMeta address + eth_getCode; decimals eth_call separately checked"})

def discover_v3(client, pair, venue, errors=None, fees=None):
    a,b=pair["base"]["address"],pair["quote"]["address"]
    if int(a,16)>int(b,16): a,b=b,a
    pools=[]; errors=errors if errors is not None else []
    fee_list = fees if fees is not None else V3_FEES
    for fee in fee_list:
        try:
            data="0x1698ee82"+abi_word_address(a)+abi_word_address(b)+abi_word_int(fee)
            addr="0x"+evm_call(client,venue["factory"],data,"v3_get_pool_"+venue["name"].lower().replace(" ","_") )[-40:]
            if int(addr,16)==0: continue
            code=rpc(client,"eth_getCode",[addr,"latest"],"v3_pool_code")
            if code in ("0x","0x0"): errors.append({"fee_units":fee,"error":"factory returned address with no deployed bytecode"}); continue
            tok0="0x"+evm_call(client,addr,"0x0dfe1681","v3_token0")[-40:]
            tok1="0x"+evm_call(client,addr,"0xd21220a7","v3_token1")[-40:]
            actual_fee=int(evm_call(client,addr,"0xddca3f43","v3_fee"),16)
            slot0=pool_slot0(client,addr)
            try: liquidity_raw=str(int(evm_call(client,addr,"0x1a686502","v3_liquidity"),16))
            except Exception: liquidity_raw="UNKNOWN"
            pools.append({"venue":venue["name"],"address":addr,"token0":tok0,"token1":tok1,"fee_units":actual_fee,"fee_bps":actual_fee/100,"active_liquidity_raw":liquidity_raw,"code_bytes":(len(code)-2)//2,"slot0_initial":slot0,"factory_address":venue["factory"],"quoter_v2":venue["quoter_v2"],"source":venue["source"],"provenance":"official venue deployment + on-chain factory.getPool + eth_getCode/token0/token1/fee/slot0/liquidity reads"})
        except Exception as e: errors.append({"fee_units":fee,"error":f"{type(e).__name__}: {e}"})
    return pools

def pool_slot0(client,address,block_tag="latest"):
    raw=evm_call(client,address,"0x3850c7bd","pool_slot0",block_tag)
    w=_words(raw)
    if len(w)<7: raise ValueError("slot0 response missing seven ABI words")
    return {"sqrt_price_x96":str(_uint(w[0])),"tick":_int(w[1],24),"observation_index":_uint(w[2]),"observation_cardinality":_uint(w[3]),"observation_cardinality_next":_uint(w[4]),"fee_protocol":_uint(w[5]),"unlocked":bool(_uint(w[6]))}

def l2_depth(book, quote_targets=(200,300)):
    levels={}
    for side in ("bids","asks"):
        rows=book.get("levels",[[],[]])[0 if side=="bids" else 1]
        parsed=[]
        for row in rows:
            try: parsed.append({"px":float(row["px"]),"sz":float(row["sz"]),"quote_units":float(row["px"])*float(row["sz"])})
            except (KeyError,ValueError,TypeError): continue
        executions={}
        for target in quote_targets:
            remaining=float(target); base=0.0; quote=0.0
            for r in parsed:
                take=min(remaining,r["quote_units"]); base+=take/r["px"]; quote+=take; remaining-=take
                if remaining<=1e-9: break
            executions[str(target)]={"requested_quote_units":target,"filled_quote_units":quote,"filled_base":base,"unfilled_quote_units":max(0,remaining),"vwap_quote_units_per_base":quote/base if base else "UNKNOWN","full_depth":remaining<=1e-9,"usd_conversion":"UNKNOWN: no observed quote-token/USD pair or allowed independent USD oracle"}
        levels[side]={"best":parsed[0] if parsed else None,"visible_quote_depth_units":sum(r["quote_units"] for r in parsed),"quote_unit":"USDC-denominated nominal units; USD parity not verified","fixed_quote_unit_executions":executions}
    if levels["bids"]["best"] and levels["asks"]["best"]:
        levels["spread_bps"]=(levels["asks"]["best"]["px"]/levels["bids"]["best"]["px"]-1)*10000
    else: levels["spread_bps"]="UNKNOWN"
    return levels

def quote_v3(client,pool,token_in,token_out,fee,amount_in,block_tag="latest"):
    # QuoterV2 quoteExactInputSingle((address,address,uint256,uint24,uint160)) is eth_call only.
    data="0xc6a5026a"+abi_word_address(token_in)+abi_word_address(token_out)+abi_word_int(amount_in)+abi_word_int(fee)+abi_word_int(0)
    raw=evm_call(client,pool.get("quoter_v2",V3_QUOTER_V2),data,"v3_executable_quote",block_tag)
    words=[int(raw[i:i+64],16) for i in range(2,len(raw),64)]
    if len(words)<4: raise ValueError("QuoterV2 response missing four ABI words")
    return {"amount_out_raw":str(words[0]),"sqrt_price_x96_after":str(words[1]),"initialized_ticks_crossed":words[2],"quoter_gas_estimate":words[3],"pool":pool["address"],"fee_units":fee,"quote_provenance":"Uniswap QuoterV2 eth_call (read-only); amount is exact input"}

def executable_pool_quotes(client,pair,pools,book,block_tag="latest"):
    if not pools: return {"status":"NO_POOL_IN_TESTED_V3_FEES","quotes":[]}
    base,quote=pair["base"],pair["quote"]
    bd,qd=base.get("evm_decimals_chain"),quote.get("evm_decimals_chain")
    if not isinstance(bd,int) or not isinstance(qd,int):
        return {"status":"UNKNOWN","reason":"chain token decimals not both verified","quotes":[]}
    levels=book.get("levels",[[],[]]); bids=levels[0]; asks=levels[1]
    bid=float(bids[0]["px"]) if bids else None; ask=float(asks[0]["px"]) if asks else None
    if bid is None or ask is None: return {"status":"UNKNOWN","reason":"Core best bid/ask missing","quotes":[]}
    out=[]
    for pool in pools:
        if pool.get("active_liquidity_raw")=="0":
            out.append({"pool":pool["address"],"status":"NO_ACTIVE_LIQUIDITY","active_liquidity_raw":"0"});continue
        if {pool["token0"].lower(),pool["token1"].lower()}!={base["address"].lower(),quote["address"].lower()}:
            out.append({"pool":pool["address"],"status":"UNKNOWN","reason":"pool token mapping mismatch"}); continue
        for notional in (200,300):
            for side,token_in,token_out,decimals,raw_amount in (
                ("buy_base",quote["address"],base["address"],qd,int(notional*10**qd)),
                ("sell_base",base["address"],quote["address"],bd,int((notional/bid)*10**bd)),
            ):
                try:
                    q=quote_v3(client,pool,token_in,token_out,pool["fee_units"],raw_amount,block_tag)
                    out_decimals=bd if side=="buy_base" else qd
                    q.update({"status":"OK","side":side,"target_core_quote_units":notional,"amount_in_raw":str(raw_amount),"token_in_decimals":decimals,"amount_out_decimals":out_decimals,"venue":pool["venue"]})
                    out.append(q)
                except Exception as e:
                    out.append({"pool":pool["address"],"status":"UNKNOWN","side":side,"target_core_quote_units":notional,"error":f"{type(e).__name__}: {e}"})
    return {"status":"MEASURED" if out and all(x.get("status")=="OK" for x in out) else "PARTIAL_OR_UNKNOWN","quotes":out}

def book_quote_for_base(book, side, base_amount):
    levels=book.get("levels",[[],[]]); rows=levels[0 if side=="sell_base" else 1]
    remaining=float(base_amount); quote=0.0
    for row in rows:
        try: px=float(row["px"]); size=float(row["sz"])
        except (KeyError,TypeError,ValueError): continue
        take=min(remaining,size); quote+=take*px; remaining-=take
        if remaining<=1e-12: break
    return {"quote_units":quote,"filled_base":base_amount-remaining,"unfilled_base":max(0,remaining),"full_depth":remaining<=1e-12}

def compare_executable_quotes(book, executable, core_fee_bps, native_quote_price, gas_price_wei):
    edges=[]
    for q in executable.get("quotes",[]):
        if q.get("status")!="OK": continue
        amount_in=int(q["amount_in_raw"])/10**q["token_in_decimals"]
        amount_out=int(q["amount_out_raw"])/10**q["amount_out_decimals"]
        if q["side"]=="buy_base":
            core=book_quote_for_base(book,"sell_base",amount_out)
            gross=(core["quote_units"]-amount_in)/amount_in*10000 if core["full_depth"] and amount_in>0 else "UNKNOWN"
            notional=amount_in
        else:
            core=book_quote_for_base(book,"buy_base",amount_in)
            gross=(amount_out-core["quote_units"])/core["quote_units"]*10000 if core["full_depth"] and core["quote_units"]>0 else "UNKNOWN"
            notional=core["quote_units"]
        gas_native=(int(q["quoter_gas_estimate"])*int(gas_price_wei)/1e18) if isinstance(gas_price_wei,(int,str)) and str(gas_price_wei).isdigit() else None
        gas_quote=gas_native*float(native_quote_price) if gas_native is not None and isinstance(native_quote_price,(int,float)) else None
        net=compute_net_bps(gross,core_fee_bps,gas_quote,notional)
        edges.append({"venue":q.get("venue"),"pool":q.get("pool"),"side":q["side"],"target_quote_units":q["target_core_quote_units"],"gross_bps":gross,"pool_fee_units_in_quote_included_by_quoter":q.get("fee_units"),"core_fee_bps_reference":core_fee_bps,"gas_estimate":q.get("quoter_gas_estimate"),"gas_price_wei":gas_price_wei if gas_price_wei is not None else "UNKNOWN","native_quote_price":native_quote_price if native_quote_price is not None else "UNKNOWN","gas_cost_quote_units":gas_quote if gas_quote is not None else "UNKNOWN","net_bps":net,"core_depth":core,"calculation_status":"MEASURED" if isinstance(net,(int,float)) else "UNKNOWN"})
    return edges

def positive_continuity_burst(client,pair,pools,first_block,first_book,first_edges,core_fee,native_quote_price,stale_limit_ms=2000):
    """Only trigger after a fully measured positive quote; sample the immediately following block once."""
    first_net=max((x["net_bps"] for x in first_edges if isinstance(x.get("net_bps"),(int,float))),default=None)
    if first_net is None or first_net<=0:return {"status":"NOT_TRIGGERED","reason":"no fully measured positive net quote"}
    first_age=time.time()*1000-float(first_book.get("time",0)) if first_book.get("time") else None
    if first_age is None or first_age>stale_limit_ms:return {"status":"UNKNOWN","reason":"first Core book missing or stale","first_core_book_age_ms":first_age}
    first_sync_ms=abs(float(first_book["time"])/1000-int(first_block["timestamp"],16))*1000
    if first_sync_ms>stale_limit_ms:return {"status":"UNKNOWN","reason":"first Core book timestamp is outside the block synchronization threshold","first_book_block_delta_ms":first_sync_ms}
    wait=max(0,float(first_block["timestamp"])+1-time.time())
    if client.deadline is not None:wait=min(wait,max(0,client.deadline-time.monotonic()))
    if wait>0:time.sleep(wait)
    if client.deadline is not None and time.monotonic()>=client.deadline:return {"status":"UNKNOWN","reason":"hard deadline before second-block quote"}
    second=rpc(client,"eth_getBlockByNumber",[hex(int(first_block["number"],16)+1),False],"positive_burst_head")
    if not second:return {"status":"UNKNOWN","reason":"next block number is not yet readable"}
    number=int(second["number"],16);timestamp=int(second["timestamp"],16)
    if number!=int(first_block["number"],16)+1 or second.get("parentHash","").lower()!=first_block.get("hash","").lower() or timestamp-int(first_block["timestamp"],16)!=1:
        return {"status":"NOT_SUSTAINED","reason":"next observed block is not exact one-second child","block_number":number,"block_timestamp":timestamp}
    book=hl(client,{"type":"l2Book","coin":pair["core_market"]},2,"burst_l2book_"+pair["core_market"].replace("/","_"))
    age=time.time()*1000-float(book["time"]) if book.get("time") else None
    second_sync_ms=abs(float(book["time"])/1000-timestamp)*1000 if book.get("time") else None
    if age is None or age>stale_limit_ms or second_sync_ms is None or second_sync_ms>stale_limit_ms:return {"status":"UNKNOWN","reason":"second Core book missing, stale, or outside block synchronization threshold","second_core_book_age_ms":age,"second_book_block_delta_ms":second_sync_ms}
    current_pools=[]
    for pool in pools:current_pools.append({**pool,"slot0":pool_slot0(client,pool["address"],hex(number))})
    executable=executable_pool_quotes(client,pair,pools,book,hex(number))
    try:gas_price=int(rpc(client,"eth_gasPrice",[],"burst_gas_price"),16)
    except Exception:gas_price=None
    edges=compare_executable_quotes(book,executable,core_fee,native_quote_price,gas_price)
    second_net=max((x["net_bps"] for x in edges if isinstance(x.get("net_bps"),(int,float))),default=None)
    quote_time=utc()
    rows=[{"asset_id":pair["core_market"],"block_number":int(first_block["number"],16),"block_hash":first_block["hash"],"parent_hash":first_block.get("parentHash"),"timestamp":int(first_block["timestamp"],16),"core_book_utc":first_book.get("time"),"pool_quote_utc":first_block.get("quote_utc")},
          {"asset_id":pair["core_market"],"block_number":number,"block_hash":second["hash"],"parent_hash":second.get("parentHash"),"timestamp":timestamp,"core_book_utc":book.get("time"),"pool_quote_utc":quote_time}]
    continuity=continuous_one_second_blocks(rows,minimum=2)
    both_positive=second_net is not None and second_net>0
    passed=continuity.get("persistent_one_second_blocks",0)>=2 and both_positive
    return {"status":"SUSTAINED_POSITIVE" if passed else "NOT_SUSTAINED","continuity":continuity,"net_positive_on_each_block":both_positive,"first_net_bps":first_net,"second_net_bps":second_net if second_net is not None else "UNKNOWN","second_book_age_ms":age,"second_book_block_delta_ms":second_sync_ms,"second_pool_quote_status":executable.get("status"),"second_pool_slot0":current_pools,"second_edges":edges}

def _words(data):
    raw=data[2:] if data.startswith("0x") else data
    return [raw[i:i+64] for i in range(0,len(raw),64) if len(raw[i:i+64])==64]

def _uint(word): return int(word,16)
def _int(word,bits=256):
    n=int(word,16)&((1<<bits)-1); return n-(1<<bits) if n & (1<<(bits-1)) else n
def _address_topic(word): return "0x"+word[-40:].lower()

CORE_ACTIONS={1:"limit_order",2:"vault_transfer",6:"spot_send",7:"usd_class_transfer",10:"cancel_order",11:"cancel_all",12:"approve_builder_fee",13:"send_asset",15:"borrow_lend",16:"account_abstraction",17:"outcome_operation"}

def decode_log(log, protocol):
    """Decode only ABI-confirmed event schemas; preserve undecoded bytes as UNKNOWN."""
    t=[x.lower() for x in log.get("topics",[])]; words=_words(log.get("data","0x")); base={"protocol":protocol,"event_address":log.get("address"),"block_number":int(log.get("blockNumber","0x0"),16),"transaction_hash":log.get("transactionHash"),"log_index":int(log.get("logIndex","0x0"),16)}
    if protocol=="corewriter" and t and t[0]==CORE_RAW_ACTION_TOPIC and len(t)>1:
        data=log.get("data","0x"); ws=_words(data)
        try:
            offset=_uint(ws[0])*2; n=_uint(ws[offset//64]); payload=ws[offset//64+1]
            joined="".join(ws[offset//64+1:]); raw=joined[:n*2]
            action_id=int(raw[2:8],16) if len(raw)>=8 else None
            return {**base,"event_type":"RawAction","sender":_address_topic(t[1]),"action_id":action_id,"action_name":CORE_ACTIONS.get(action_id,"UNKNOWN") if action_id is not None else "UNKNOWN","encoding_version":int(raw[:2],16) if len(raw)>=2 else None,"action_payload_hex":"0x"+raw[8:] if len(raw)>=8 else "UNKNOWN","decode_status":"decoded header; payload schema retained raw"}
        except Exception as e: return {**base,"event_type":"RawAction","sender":_address_topic(t[1]),"action_id":"UNKNOWN","action_name":"UNKNOWN","action_payload_hex":log.get("data"),"decode_status":f"UNKNOWN: {type(e).__name__}"}
    if protocol=="uniswap_v3" and t and t[0]==V3_SWAP_TOPIC and len(t)>=3 and len(words)>=5:
        return {**base,"event_type":"Swap","sender":_address_topic(t[1]),"recipient":_address_topic(t[2]),"amount0_raw":str(_int(words[0])),"amount1_raw":str(_int(words[1])),"sqrt_price_x96":str(_uint(words[2])),"liquidity_raw":str(_uint(words[3])),"tick":_int(words[4],24)}
    if protocol=="morpho" and t and t[0]==MORPHO_LIQUIDATE_TOPIC and len(t)>=4 and len(words)>=5:
        names=("repaid_assets_raw","repaid_shares_raw","seized_assets_raw","bad_debt_assets_raw","bad_debt_shares_raw")
        return {**base,"event_type":"Liquidate","market_id":"0x"+t[1][2:],"caller":_address_topic(t[2]),"borrower":_address_topic(t[3]),**{n:str(_uint(w)) for n,w in zip(names,words[:5])}}
    if protocol=="hyperlend" and t and t[0]==AAVE_LIQUIDATION_TOPIC and len(t)>=4 and len(words)>=4:
        return {**base,"event_type":"LiquidationCall","collateral_asset":_address_topic(t[1]),"debt_asset":_address_topic(t[2]),"borrower":_address_topic(t[3]),"debt_to_cover_raw":str(_uint(words[0])),"liquidated_collateral_raw":str(_uint(words[1])),"liquidator":"0x"+words[2][-40:],"receive_atoken":bool(_uint(words[3]))}
    if protocol=="felix" and t and t[0]==FELIX_LIQUIDATION_TOPIC and len(words)>=10:
        names=("debt_offset_by_sp_raw","debt_redistributed_raw","feusd_gas_compensation_raw","collateral_gas_compensation_raw","collateral_sent_to_sp_raw","collateral_redistributed_raw","collateral_surplus_raw","l_eth_raw","l_feusd_debt_raw","price_raw")
        return {**base,"event_type":"Liquidation",**{n:str(_uint(w)) for n,w in zip(names,words[:10])}}
    return {**base,"event_type":"UNKNOWN","topics":log.get("topics"),"data_raw":log.get("data"),"decode_status":"UNKNOWN: topic/schema mismatch"}

def find_block_at_or_before(client, target_ts, head):
    lo=max(0,head-1000000); hi=head; answer=lo
    while lo<=hi:
        mid=(lo+hi)//2; block=rpc(client,"eth_getBlockByNumber",[hex(mid),False],"time_index")
        ts=int(block["timestamp"],16)
        if ts<=target_ts: answer=mid; lo=mid+1
        else: hi=mid-1
    boundary=rpc(client,"eth_getBlockByNumber",[hex(answer),False],"time_index_verify")
    actual_ts=int(boundary["timestamp"],16)
    if actual_ts>target_ts: raise RuntimeError(f"7-day timestamp boundary unavailable within searched block span; requested={target_ts}, oldest_found={actual_ts}")
    return answer

def scan_logs(client,address,topic0,start,end,protocol,outfile):
    calls=0; logs=0; lo=start; span=1000; last=None; actor_receipts=[];actor_lookup_errors=0
    while lo<=end and not STOP and (client.deadline is None or time.monotonic()<client.deadline):
        hi=min(end,lo+span-1)
        try:
            found=rpc(client,"eth_getLogs",[{"fromBlock":hex(lo),"toBlock":hex(hi),"address":address,"topics":[topic0]}],"events_"+protocol)
            calls+=1; logs+=len(found)
            decoded="".join(json.dumps(decode_log(item,protocol),sort_keys=True)+"\n" for item in found)
            client.write_bytes(outfile,decoded.encode(),append=True)
            if protocol=="uniswap_v3":
                txs=list(dict.fromkeys(x.get("transactionHash") for x in found if x.get("transactionHash")))
                if txs:
                    picks=[txs[round(i*(len(txs)-1)/min(19,len(txs)-1))] for i in range(min(20,len(txs)))] if len(txs)>1 else txs
                    for tx_hash in dict.fromkeys(picks):
                        try: actor_receipts.append(rpc(client,"eth_getTransactionReceipt",[tx_hash],"swap_receipt_actor"))
                        except Exception: actor_lookup_errors+=1
            lo=hi+1; last=hi; span=1000
        except Exception as e:
            if "rate limit" in str(e).lower(): raise
            if span<=50: raise
            span=max(50,span//2)
    return {"protocol":protocol,"requested_from_block":start,"last_scanned_block":last if last is not None else start-1,"requested_to_block":end,"actual_block_span":max(0,(last if last is not None else start-1)-start+1),"getLogs_calls":calls,"matching_logs":logs,"receipt_sample_limit":20 if protocol=="uniswap_v3" else 0,"receipt_lookup_errors":actor_lookup_errors,"actor_evidence":actor_concentration(actor_receipts) if protocol=="uniswap_v3" else "NOT_APPLICABLE","status":"COMPLETE" if last==end else "PARTIAL","event_file":str(outfile)}

def backfill_step(client,state,root,head):
    """Advance seven-day liquidation history by at most one bounded public RPC call."""
    if state.get("status") in ("NOT_STARTED","COMPLETE","STOPPED","ERROR"): return state
    stage=state.get("stage")
    try:
        if stage=="boundary":
            lo,hi=state["lo"],state["hi"]
            if lo<=hi:
                mid=(lo+hi)//2; block=rpc(client,"eth_getBlockByNumber",[hex(mid),False],"backfill_time_index")
                if int(block["timestamp"],16)<=state["from_timestamp"]: state["answer"]=mid; state["lo"]=mid+1
                else: state["hi"]=mid-1
                return state
            state["from_block"]=state["answer"];state["stage"]="validate";state["validation_index"]=0;state["validations"]=[]
            return state
        if stage=="validate":
            targets=state["targets"]; i=state["validation_index"]
            if i<len(targets):
                name,address,topic0=targets[i]
                try:
                    code=rpc(client,"eth_getCode",[address,"latest"],"backfill_code_"+name)
                    valid=code not in ("0x","0x0"); entry={"protocol":name,"address":address,"code_bytes":(len(code)-2)//2,"deployed":valid,"status":"VALID" if valid else "UNKNOWN_NO_CODE"}
                except Exception as e: entry={"protocol":name,"address":address,"deployed":"UNKNOWN","status":"UNKNOWN","error":f"{type(e).__name__}: {e}"}
                state["validations"].append(entry);state["validation_index"]+=1;return state
            original=targets;state["targets"]=[x for x,v in zip(original,state["validations"]) if v.get("deployed") is True]
            state["target_index"]=0;state["next_block"]=state["from_block"];state["span"]=1000;state["stage"]="scan"
            state["protocol_scans"]=[{"protocol":x[0],"address":x[1],"requested_from_block":state["from_block"],"requested_to_block":state["head_block"],"last_scanned_block":state["from_block"]-1,"actual_block_span":0,"getLogs_calls":0,"matching_logs":0,"status":"PENDING"} for x in state["targets"]]
            if not state["targets"]: state["status"]="UNKNOWN";state["error"]="no event contract passed code validation"
            return state
        if stage=="scan":
            if state["target_index"]>=len(state["targets"]):
                state["status"]="COMPLETE" if all(x["status"]=="COMPLETE" for x in state["protocol_scans"]) else "PARTIAL"
                state["stage"]="complete";return state
            name,address,topic0=state["targets"][state["target_index"]]
            lo=state["next_block"];hi=min(state["head_block"],lo+state["span"]-1)
            try:
                found=rpc(client,"eth_getLogs",[{"fromBlock":hex(lo),"toBlock":hex(hi),"address":address,"topics":[topic0]}],"backfill_events_"+name)
                decoded="".join(json.dumps(decode_log(log,"felix" if name.startswith("felix_") else name),sort_keys=True)+"\n" for log in found)
                client.write_bytes(root/"events.jsonl",decoded.encode(),append=True)
                row=state["protocol_scans"][state["target_index"]];row["getLogs_calls"]+=1;row["matching_logs"]+=len(found);row["last_scanned_block"]=hi;row["actual_block_span"]=hi-row["requested_from_block"]+1
                if hi>=state["head_block"]: row["status"]="COMPLETE";state["target_index"]+=1;state["next_block"]=state["from_block"];state["span"]=1000
                else: state["next_block"]=hi+1
            except Exception as e:
                if state["span"]>50: state["span"]=max(50,state["span"]//2)
                else:
                    state["protocol_scans"][state["target_index"]].update({"status":"UNKNOWN","error":f"{type(e).__name__}: {e}"});state["target_index"]+=1;state["next_block"]=state["from_block"];state["span"]=1000
            return state
    except Exception as e:
        state["status"]="PARTIAL" if state.get("stage") in ("scan","validate") else "UNKNOWN"
        state["last_error"]={"utc":utc(),"stage":stage,"error":f"{type(e).__name__}: {e}"}
        return state
    return state

def audit_recent_blocks(client, head, count, outfile):
    start=max(0,head-count+1); rows=[]
    for number in range(start,head+1):
        if STOP: break
        b=rpc(client,"eth_getBlockByNumber",[hex(number),False],"block_audit")
        rows.append({"number":int(b["number"],16),"timestamp":int(b["timestamp"],16),"hash":b["hash"],"parentHash":b["parentHash"]})
        with outfile.open("a") as f: f.write(json.dumps(rows[-1],sort_keys=True)+"\n")
    pair_ok=all(rows[i]["number"]==rows[i-1]["number"]+1 and rows[i]["parentHash"].lower()==rows[i-1]["hash"].lower() for i in range(1,len(rows)))
    exact_one_sec=all(rows[i]["timestamp"]-rows[i-1]["timestamp"]==1 for i in range(1,len(rows)))
    return {"count":len(rows),"start_block":rows[0]["number"] if rows else None,"end_block":rows[-1]["number"] if rows else None,"block_parent_contiguous":pair_ok if len(rows)>1 else "UNKNOWN","every_step_exactly_1s":exact_one_sec if len(rows)>1 else "UNKNOWN","status":"PASS" if len(rows)==count and pair_ok and exact_one_sec else "UNKNOWN"}

def validate_protocol_addresses(client):
    targets=[("hyperlend",HYPERLEND_POOL),("morpho",MORPHO),*(("felix_"+n.lower(),a) for n,a in zip(("whype","ubtc","khype","wsthype"),FELIX_TROVE_MANAGERS))]
    out=[]
    for name,address in targets:
        try:
            code=rpc(client,"eth_getCode",[address,"latest"],"protocol_code_"+name)
            out.append({"protocol":name,"address":address,"code_bytes":(len(code)-2)//2,"deployed":code not in ("0x","0x0"),"status":"VALID" if code not in ("0x","0x0") else "UNKNOWN_NO_CODE"})
        except Exception as e: out.append({"protocol":name,"address":address,"code_bytes":"UNKNOWN","deployed":"UNKNOWN","status":"UNKNOWN","error":f"{type(e).__name__}: {e}"})
    return out

def write_daily(samples, out_dir, index, thresholds, client=None, persistence_evidence=None, actor_evidence=None):
    persistence=list(persistence_evidence or []); actors=list(actor_evidence or [])
    def markets():
        for sample in samples:
            for market in sample.get("markets",[]):
                persistence.extend(market.get("persistence_evidence",[]));actors.extend(market.get("actor_evidence",[]));yield market
    metrics=score(markets(),persistence_evidence=persistence,actor_evidence=actors,**thresholds)
    payload={"day_index":index,"generated_utc":utc(),"sample_count":metrics["n_total"],"criteria":metrics,"conclusion":conclusions(metrics),"limitations":{"pool_quotes":"UNKNOWN unless QuoterV2 eth_call captured","net_bps":"UNKNOWN unless Core fees, pool fee, gas units, gas price and HYPE/USD conversion all present","one_second_continuity":"UNKNOWN unless a synchronized contiguous block/book series passes"}}
    stamp=datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    jp=out_dir/f"daily_{index:02d}_{stamp}.json"; mp=out_dir/f"daily_{index:02d}_{stamp}.md"
    json_bytes=(json.dumps(payload,indent=2,sort_keys=True)+"\n").encode()
    md_bytes=("# ND 当日观测\n\n"+f"- UTC 生成：{payload['generated_utc']}\n- 样本数：{payload['sample_count']}\n- 判据状态：{metrics['status']}；分母：{metrics['denominator_status']}\n- 报价有效数：{metrics['n_quote_valid']}/{metrics['n_total']}；有效比例：{metrics['valid_ratio']}；正净 bps 比例：{metrics['positive_ratio']}\n- 预注册下限：n≥{metrics['minimum_n']}、有效比例≥{metrics['minimum_valid_ratio']}、正值比例≥{metrics['minimum_positive_ratio']}\n- 结论：{payload['conclusion']}\n- USD 折算与连续区块证据按字段标注；未知值不记为 0。\n").encode()
    if client: client.write_bytes(jp,json_bytes);client.write_bytes(mp,md_bytes)
    else: jp.write_bytes(json_bytes);mp.write_bytes(md_bytes)
    return {"json":str(jp),"markdown":str(mp),"metrics":metrics}

def iter_sample_rows(path,start_offset=0):
    with Path(path).open("r") as f:
        f.seek(start_offset)
        for line in f:
            if line.strip(): yield json.loads(line)

def iter_market_rows(path,start_offset=0):
    for row in iter_sample_rows(path,start_offset):
        for market in row.get("markets",[]): yield market

def render_final_doc(result, data_dir):
    elapsed=(datetime.fromisoformat(result["ended_utc"])-datetime.fromisoformat(result["started_utc"])).total_seconds()
    seven_day_complete=elapsed>=604800 and result.get("collector_status")=="WINDOW_COMPLETE"
    if seven_day_complete:
        state="7 天采集窗口已结束"
    elif result.get("hours_requested"):
        state="7 天采集已启动但本次结束时为部分数据"
    else:
        state="7 天 collector NOT_STARTED；仅有有界 smoke"
    metrics=result.get("judgment",{})
    pairs=result.get("overlap_pairs",[])
    pair_rows=[]
    for x in pairs if isinstance(pairs,list) else []:
        pools=x.get("v3_pools",[])
        pair_rows.append(f"| {x.get('core_market')} | {x.get('base',{}).get('name')} / {x.get('quote',{}).get('name')} | {x.get('base',{}).get('address')} / {x.get('quote',{}).get('address')} | {x.get('base',{}).get('evm_decimals_chain')}/{x.get('base',{}).get('evm_decimals_meta_formula')} / {x.get('quote',{}).get('evm_decimals_chain')}/{x.get('quote',{}).get('evm_decimals_meta_formula')} | {len(pools)} |")
    rows="\n".join(pair_rows) if pair_rows else "| UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN |"
    probe=result.get("post_smoke_pool_probe",{})
    probe_line=(f"- 补查池 `{probe.get('pool_address','UNKNOWN')}`：code bytes={probe.get('code_bytes','UNKNOWN')}；token0/1=`{probe.get('token0','UNKNOWN')}` / `{probe.get('token1','UNKNOWN')}`；fee units={probe.get('fee_units','UNKNOWN')}；slot0 tick={probe.get('slot0_tick','UNKNOWN')}；liquidity raw={probe.get('liquidity_raw','UNKNOWN')}；Quoter 状态={probe.get('quoter_status','UNKNOWN')}。\n" if probe else "- 补查池证据：UNKNOWN。\n")
    book_probe=probe.get("core_book",{})
    depth_line=(f"- 同市场 Core book：best bid={book_probe.get('best_bid','UNKNOWN')}；best ask={book_probe.get('best_ask','UNKNOWN')}；200/300 quote-token-unit VWAP bids={book_probe.get('bid_vwap_200_300','UNKNOWN')} / asks={book_probe.get('ask_vwap_200_300','UNKNOWN')}；USD 折算={book_probe.get('usd_conversion','UNKNOWN')}。\n" if book_probe else "- Core book 深度：UNKNOWN。\n")
    coverage=result.get("mapping_coverage",{})
    return ("# HyperCore ↔ HyperEVM 被动观测\n\n"
      f"- 运行状态：{state}（collector_status={result.get('collector_status')}，实际秒数={elapsed:.3f}）\n"
      f"- 开始/结束 UTC：{result.get('started_utc')} / {result.get('ended_utc')}\n"
      f"- chainId / 最新块：{result.get('chain_id')} / {result.get('latest_block')}\n"
      f"- spotMeta tokens / markets：{result.get('spot_token_count')} / {result.get('spot_markets_count')}\n"
      f"- 订单簿样本数：{result.get('sample_count',len(result.get('samples',[])))}；净值有效样本：{metrics.get('n_quote_valid')}；有效比例：{metrics.get('valid_ratio')}；净正比例：{metrics.get('positive_ratio')}\n"
      f"- 连续块证据数：{metrics.get('n_persistence_measured')}；满足持续且每块净正：{metrics.get('n_persistence_sustained')}；actor receipt 样本数：{metrics.get('actor_evidence_count')}；聚合 top1：{metrics.get('actor_top1_share')}。\n"
      f"- 判据：minimum n={metrics.get('minimum_n')}；有效比例≥{metrics.get('minimum_valid_ratio')}；合格净正比例≥{metrics.get('minimum_positive_ratio')}；actor top1<0.60；持续≥2个1秒块。判据状态：{metrics.get('status')}；分母状态：{metrics.get('denominator_status')}。\n"
      f"- 结论：{result.get('conclusion_text')}\n"
      f"- 本次采样的 spotMeta 映射市场数={len(pairs) if isinstance(pairs,list) else 'UNKNOWN'}；总可映射数见下方覆盖统计。\n"
      f"- 去除 Core USDC system contract 后，可由 spotMeta 双边 EVM 地址映射的 Core market 数={coverage.get('mappable_markets','UNKNOWN')}；检查={coverage.get('tested_markets','UNKNOWN')}；未检查={coverage.get('untested_markets','UNKNOWN')}。\n"
      f"{probe_line}{depth_line}"
      "| Core market | assets | official token addresses | chain/formula decimals | sampled Uniswap V3 / HyperSwap V3 pools |\n|---|---|---|---|---|\n"+rows+"\n\n"
      f"- 官方 V3 factory `getPool` 原始调用数：{result.get('pool_discovery_summary',{}).get('calls','UNKNOWN')}；零地址：{result.get('pool_discovery_summary',{}).get('zero_addresses','UNKNOWN')}；RPC错误：{result.get('pool_discovery_summary',{}).get('rpc_errors','UNKNOWN')}。当前覆盖 venue 各四个 fee tiers。\n"
      f"- 清算历史扫描状态：{result.get('backfill_status',{}).get('status','NOT_STARTED')}；实际块跨度、RPC调用与日志数见 RESULT.json。\n"
      f"- 连续块审计：{result.get('initial_block_audit',{}).get('status','UNKNOWN')}；未通过时1秒持续性为 UNKNOWN。\n"
      f"- 工厂覆盖边界：仅检查 {', '.join(v['name'] for v in V3_VENUES)} 各四个 fee tiers；其他 HyperEVM AMM venue 状态=UNKNOWN。\n"
      "- 净利润只在价格、实际 fee、gas、奖励、本金及库存归因均有可核 raw 时才计算；任一项缺失即 UNKNOWN。清算事件计数不是奖励或净利润。\n"
      "- 结论为负是可接受、甚至预期的结果，不要粉饰。样本不足或分母退化时明确 DEGENERATE 并排除总判。\n"
      f"- raw / manifest：`{data_dir}`；响应 SHA、HTTP status、请求参数与保存路径见 manifest.jsonl。\n")

def adaptive_logs(client, address, topics, start, end, initial=1000):
    """Yield raw logs; shrink failed ranges down to 50 blocks."""
    lo=start; span=min(1000,initial)
    while lo<=end:
        hi=min(end,lo+span-1)
        try:
            result=rpc(client,"eth_getLogs",[{"fromBlock":hex(lo),"toBlock":hex(hi),"address":address,"topics":topics}],"logs")
            yield from result
            lo=hi+1; span=min(1000,max(span,initial))
        except Exception:
            if span<=50: raise
            span=max(50,span//2)

def score(samples: list[dict[str,Any]], min_n=100, min_valid=0.8, min_positive=0.15, persistence_evidence=None, actor_evidence=None):
    total=valid_n=positive_n=0
    for sample in samples:
        total+=1
        if isinstance(sample.get("net_bps"),(int,float)):
            valid_n+=1
            if sample["net_bps"]>0: positive_n+=1
    valid_ratio=valid_n/total if total else None
    positive_ratio=positive_n/valid_n if valid_n else None
    persistence_evidence=persistence_evidence or []
    actor_evidence=actor_evidence or []
    measured_persistence=[x for x in persistence_evidence if isinstance(x.get("persistent_one_second_blocks"),(int,float))]
    measured_actors=[x for x in actor_evidence if isinstance(x.get("actor_counts"),dict) and isinstance(x.get("actor_evidence_count"),(int,float))]
    sustained=sum(x["persistent_one_second_blocks"]>=2 and x.get("net_positive_on_each_block") is True for x in measured_persistence)
    combined={}
    for evidence in measured_actors:
        for actor,count in evidence["actor_counts"].items(): combined[actor]=combined.get(actor,0)+count
    actor_n=sum(combined.values());max_top1=max(combined.values())/actor_n if actor_n else None
    degenerate=total<min_n or valid_ratio is None or valid_ratio<min_valid or len(measured_persistence)<min_n or actor_n<min_n
    passes=(positive_ratio is not None and positive_ratio>=min_positive and sustained==len(measured_persistence) and max_top1 is not None and max_top1<0.60)
    return {"n_total":total,"n_quote_valid":valid_n,"valid_ratio":valid_ratio,"n_positive_quotes":positive_n,"positive_ratio":positive_ratio,"n_persistence_measured":len(measured_persistence),"n_persistence_sustained":sustained,"actor_evidence_count":actor_n,"actor_top1_share":max_top1 if max_top1 is not None else "UNKNOWN","minimum_n":min_n,"minimum_valid_ratio":min_valid,"minimum_positive_ratio":min_positive,"required_persistence_blocks":2,"required_top1_share_below":0.60,"denominator_status":"DEGENERATE" if degenerate else "ELIGIBLE","status":"DEGENERATE" if degenerate else ("PASS" if passes else "FAIL"),"eligible_for_total_judgment":not degenerate}

def conclusions(metrics):
    """Generated statements depend only on measured criterion variables."""
    status=metrics.get("status","UNKNOWN")
    if status=="DEGENERATE": return f"样本退化，当前判据状态为 DEGENERATE（n={metrics.get('n_total')}，有效比例={metrics.get('valid_ratio')}）；排除总判。"
    if status=="PASS": return f"样本判据通过（正净bps比例={metrics.get('positive_ratio')}，门槛={metrics.get('minimum_positive_ratio')}）。"
    if status=="FAIL": return f"样本判据未通过（正净bps比例={metrics.get('positive_ratio')}，门槛={metrics.get('minimum_positive_ratio')}）。"
    return "样本无法判定：必要字段为 UNKNOWN。"

def main():
    global STOP
    p=argparse.ArgumentParser()
    p.add_argument("--data-dir",required=True); p.add_argument("--duration-seconds",type=int,default=90)
    p.add_argument("--hours",type=float,default=0); p.add_argument("--interval",type=float,default=None)
    p.add_argument("--max-errors",type=int,default=5); p.add_argument("--max-pairs",type=int); p.add_argument("--config")
    args=p.parse_args(); root=Path(args.data_dir)
    if args.duration_seconds>3600 and not args.hours: p.error("foreground duration is capped at 3600 seconds")
    if args.hours and args.duration_seconds>3600: p.error("long mode uses --hours and bounded cycles")
    signal.signal(signal.SIGINT,lambda *_: setattr(sys.modules[__name__],"STOP",True))
    signal.signal(signal.SIGTERM,lambda *_: setattr(sys.modules[__name__],"STOP",True))
    cfg=json.loads(Path(args.config).read_text()) if args.config else {}
    if "rpc_url" in cfg:
        EVM_RPC = cfg["rpc_url"]
    if "hl_info_url" in cfg:
        HL_INFO = cfg["hl_info_url"]
    sample_interval = args.interval if args.interval is not None else cfg.get("sample_interval_seconds", 5)
    max_pairs=args.max_pairs or cfg.get("max_pairs",3)
    started_utc=utc(); start_mono=time.monotonic(); deadline=start_mono+(args.hours*3600 if args.hours else args.duration_seconds)
    budget=Budget(cfg.get("rpc_per_minute",50),cfg.get("hl_weight_per_minute",600)); c=Client(root,budget,min_free_bytes=cfg.get("minimum_free_disk_bytes",2*1024**3),deadline=deadline)
    thresholds={"min_n":cfg.get("minimum_samples",100),"min_valid":cfg.get("minimum_valid_quote_ratio",0.8),"min_positive":cfg.get("minimum_positive_ratio",0.15)}
    result={"started_utc":started_utc,"hours_requested":bool(args.hours),"requested_hours":args.hours if args.hours else None,"hard_deadline_utc":datetime.fromtimestamp(time.time()+max(0,deadline-time.monotonic()),timezone.utc).isoformat(),"data_dir":str(root),"chain_id":"UNKNOWN","latest_block":"UNKNOWN","spot_token_count":"UNKNOWN","overlap_pairs":"UNKNOWN","samples":[],"errors":[],"thresholds":{"quote_stale_ms":cfg.get("quote_stale_ms",2000),"l2_quote_unit_depth_levels":[200,300],"rpc_requests_per_minute":budget.rpc_cap,"hl_weight_per_minute":budget.hl_cap,**thresholds}}
    result["error_count"]=0
    def record_error(item):
        result["error_count"]+=1
        if len(result["errors"])<200: result["errors"].append(item)
    candidates=[]
    try:
        chain=int(rpc(c,"eth_chainId",[],"chain_id"),16)
        if chain!=CHAIN_ID: raise RuntimeError(f"chain id mismatch: {chain}")
        meta=normalize_spot_meta(hl(c,{"type":"spotMeta"},20,"spot_meta"))
        overrides=cfg.get("token_evm_overrides")
        all_mapped_candidates=pair_overlaps(meta, token_evm_overrides=overrides)
        # Prefer a pair already proven by a public factory response, then same-asset metadata mappings.
        preferred=cfg.get("preferred_core_market")
        candidates=sorted(all_mapped_candidates,key=lambda x:(x["core_market"]!=preferred,x["quote"]["name"] not in ("USDH","USDT0"),x["core_market"]))[:max(1,max_pairs)]
        checked=set()
        selected=[]
        for pair in candidates:
            for token in (pair["base"],pair["quote"]):
                if token["address"].lower() not in checked:
                    verify_token_contract(c,token); checked.add(token["address"].lower())
                else:
                    previous=next(t for q in selected for t in (q["base"],q["quote"]) if t["address"].lower()==token["address"].lower())
                    token.update({k:v for k,v in previous.items() if k not in token})
            booksym=pair["core_market"]
            books=hl(c,{"type":"l2Book","coin":booksym},2,"l2book_"+booksym.replace("/","_"))
            pair["core_l2_initial"]={"book_time_ms":books.get("time"),"depth":l2_depth(books),"capture_utc":utc()}
            pair["v3_pools"]=[]; pair["v3_discovery_errors"]={}
            fees_filter=cfg.get("pool_fees")
            for venue in V3_VENUES:
                tier_errors=[]; pair["v3_pools"].extend(discover_v3(c,pair,venue,tier_errors,fees=fees_filter))
                if tier_errors: pair["v3_discovery_errors"][venue["name"]]=tier_errors
            selected.append(pair)
        result["chain_id"]=chain; result["overlap_pairs"]=selected
        result["spot_token_count"]=len(meta.get("tokens",[])); result["spot_markets_count"]=len(meta.get("universe",[]))
        result["mapping_coverage"]={"mappable_markets":len(all_mapped_candidates),"tested_markets":len(selected),"untested_markets":max(0,len(all_mapped_candidates)-len(selected)),"untested_core_markets":[x["core_market"] for x in all_mapped_candidates if x["core_market"] not in {s["core_market"] for s in selected}],"hype_core_tokens_without_evm_contract":[t.get("name") for t in meta.get("tokens",[]) if t.get("name")=="HYPE" and not (t.get("evmContract") or {}).get("address")]}
    except Exception as e:
        result["bootstrap_error"]=f"{type(e).__name__}: {e}"; result["overlap_pairs"]="UNKNOWN"
    sample_path=root/"samples.jsonl"
    from_ts=int(time.time())-7*86400
    event_targets=[("hyperlend",HYPERLEND_POOL,AAVE_LIQUIDATION_TOPIC),("morpho",MORPHO,MORPHO_LIQUIDATE_TOPIC),*(("felix_"+n.lower(),a,FELIX_LIQUIDATION_TOPIC) for n,a in zip(("whype","ubtc","khype","wsthype"),FELIX_TROVE_MANAGERS))]
    backfill={"status":"IN_PROGRESS","stage":"init","from_timestamp":from_ts,"requested_start_utc":datetime.fromtimestamp(from_ts,timezone.utc).isoformat(),"lo":0,"hi":0,"answer":0,"head_block":0,"targets":event_targets,"protocol_scans":[] } if args.hours else {"status":"NOT_STARTED"}
    block_audit={"status":"UNKNOWN","reason":"5-second quotes and a block-only 50-block audit do not prove matched 1-second Core/pool prices; a budget-safe synchronized burst has not been measured"}
    next_daily=start_mono+86400; daily_reports=[]; daily_offset=sample_path.stat().st_size if sample_path.exists() else 0; hourly_scan_due=start_mono+(3600 if args.hours else float("inf"));sample_count=0;actor_evidence=[];daily_actor_evidence=[];persistence_evidence=[];daily_persistence_evidence=[]
    consecutive=0
    while (deadline - time.monotonic() > 2.0) and not STOP:
        cycle=time.monotonic(); row={"start_utc":utc()}
        try:
            block_raw=rpc(c,"eth_getBlockByNumber",["latest",False],"head")
            block=int(block_raw["number"],16)
            result["latest_block"]=block
            block_ts=int(block_raw["timestamp"],16)
            mids=hl(c,{"type":"allMids"},2,"all_mids")
            try: gas_price_wei=int(rpc(c,"eth_gasPrice",[],"gas_price"),16)
            except Exception as gas_error:
                gas_price_wei=None; record_error({"utc":utc(),"gas_price_error":f"{type(gas_error).__name__}: {gas_error}"})
            captures=[]
            for pair in candidates:
                requested=time.time()
                book=hl(c,{"type":"l2Book","coin":pair["core_market"]},2,"l2book_"+pair["core_market"].replace("/","_"))
                latency_ms=(time.time()-requested)*1000
                age_ms=(time.time()*1000-float(book["time"])) if book.get("time") else None
                pools=[]
                for pool in pair.get("v3_pools",[]):
                    pools.append({"pool":pool["address"],"slot0":pool_slot0(c,pool["address"],hex(block))})
                executable=executable_pool_quotes(c,pair,pair.get("v3_pools",[]),book,hex(block))
                core_fee=cfg.get("core_taker_fee_bps_reference")
                native_price=cfg.get("native_hype_quote_price")
                if native_price is None and isinstance(mids,dict):
                    native_price=float(mids.get("HYPE", mids.get(pair["core_market"], 0))) or None
                edges=compare_executable_quotes(book,executable,core_fee,native_price,gas_price_wei)
                finite_net=[x["net_bps"] for x in edges if isinstance(x.get("net_bps"),(int,float))]
                quote_utc=utc();capture={"core_market":pair["core_market"],"asset_id":pair["core_market"],"capture_utc":quote_utc,"response_time_ms":book.get("time"),"latency_ms":latency_ms,"age_ms":age_ms,"stale":(age_ms>result["thresholds"]["quote_stale_ms"]) if age_ms is not None else "UNKNOWN","depth":l2_depth(book),"pool_slot0":pools if pools else "NO_POOL_IN_TESTED_V3_FEES","pool_quote":executable,"executable_edges":edges,"net_bps":max(finite_net) if finite_net else "UNKNOWN","net_bps_reason":"missing executable pool quote, reference fee, gas price, or HYPE-to-quote conversion" if not finite_net else "computed from QuoterV2 exact-input output, Core executable depth, reference Core fee and estimated gas"}
                if finite_net and max(finite_net)>0:
                    burst=positive_continuity_burst(c,pair,pair.get("v3_pools",[]),{**block_raw,"quote_utc":quote_utc},book,edges,core_fee,native_price,result["thresholds"]["quote_stale_ms"])
                    capture["continuity_burst"]=burst
                    if isinstance(burst.get("continuity"),dict) and isinstance(burst["continuity"].get("persistent_one_second_blocks"),(int,float)):
                        evidence={"persistent_one_second_blocks":burst["continuity"]["persistent_one_second_blocks"],"net_positive_on_each_block":burst.get("net_positive_on_each_block") is True,"status":burst.get("status"),"asset_id":pair["core_market"]}
                        persistence_evidence.append(evidence);daily_persistence_evidence.append(evidence)
                captures.append(capture)
            row.update({"utc":utc(),"chain_id":CHAIN_ID,"block":block,"block_timestamp_utc":datetime.fromtimestamp(block_ts,timezone.utc).isoformat(),"block_hash":block_raw.get("hash"),"hl_all_mids_assets":len(mids) if isinstance(mids,dict) else "UNKNOWN","markets":captures,"pool_quotes":"MEASURED" if any(x.get("pool_quote",{}).get("status")=="MEASURED" for x in captures) else "UNKNOWN","net_bps":"MEASURED" if any(isinstance(x.get("net_bps"),(int,float)) for x in captures) else "UNKNOWN"})
            consecutive=0
        except Exception as e:
            consecutive+=1; row.update({"utc":utc(),"status":"ERROR","error":f"{type(e).__name__}: {e}"}); record_error(row)
        if not args.hours: result["samples"].append(row)
        sample_count+=1
        sample_line=json.dumps(row,sort_keys=True)+"\n"
        sample_bytes=len(sample_line.encode())
        if c.bytes_used+sample_bytes>MAX_BYTES:
            result["collector_status"]="DATA_CAP"; break
        c.write_bytes(sample_path,sample_line.encode(),append=True)
        if args.hours and backfill.get("status") not in ("NOT_STARTED","COMPLETE","STOPPED","UNKNOWN","ERROR"):
            if backfill.get("stage")=="init":
                backfill.update({"stage":"boundary","head_block":block,"lo":max(0,block-1000000),"hi":block,"answer":max(0,block-1000000)})
            backfill_step(c,backfill,root,block)
            c.write_bytes(root/"backfill_progress.json",(json.dumps(backfill,indent=2,sort_keys=True)+"\n").encode())
        result["backfill_status"]=backfill; result["initial_block_audit"]=block_audit
        if args.hours and consecutive>=args.max_errors: break
        if args.hours and time.monotonic()>=hourly_scan_due and candidates and time.monotonic()<deadline:
            hi=int(result.get("latest_block",0));lo=max(0,hi-999);ef=root/f"hourly_events_{int(time.time())}.jsonl";hs=[]
            swap_addresses=sorted({pool["address"] for pair in candidates for pool in pair.get("v3_pools",[])})
            if swap_addresses:
                try: hs.append(scan_logs(c,swap_addresses,V3_SWAP_TOPIC,lo,hi,"uniswap_v3",ef))
                except Exception as e: hs.append({"protocol":"uniswap_v3","status":"UNKNOWN","error":f"{type(e).__name__}: {e}"})
            else: hs.append({"protocol":"uniswap_v3","status":"UNKNOWN_NO_POOL_IN_TESTED_FEES"})
            try: hs.append(scan_logs(c,CORE_WRITER,CORE_RAW_ACTION_TOPIC,lo,hi,"corewriter",ef))
            except Exception as e: hs.append({"protocol":"corewriter","status":"UNKNOWN","error":f"{type(e).__name__}: {e}"})
            new_actor_evidence=[x["actor_evidence"] for x in hs if isinstance(x.get("actor_evidence"),dict) and isinstance(x["actor_evidence"].get("actor_evidence_count"),(int,float))]
            actor_evidence.extend(new_actor_evidence);daily_actor_evidence.extend(new_actor_evidence)
            result["actor_evidence"]=actor_evidence
            result.setdefault("hourly_event_scans",[]).append({"from_block":lo,"to_block":hi,"requested_span":hi-lo+1,"actual_scans":hs})
            hourly_scan_due=time.monotonic()+3600
        if args.hours and time.monotonic()>=next_daily:
            daily_reports.append(write_daily(iter_sample_rows(sample_path,daily_offset),root,len(daily_reports)+1,thresholds,c,persistence_evidence=daily_persistence_evidence,actor_evidence=daily_actor_evidence));daily_actor_evidence=[];daily_persistence_evidence=[];daily_offset=sample_path.stat().st_size;next_daily+=86400
        delay=max(0,sample_interval-(time.monotonic()-cycle))
        if delay>0:
            remaining=deadline-time.monotonic()
            if remaining<=0: break
            time.sleep(min(delay,remaining))
    result["ended_utc"]=utc(); result["sample_count"]=sample_count; result["collector_status"]="STOPPED" if STOP else ("MAX_ERRORS" if args.hours and consecutive>=args.max_errors else ("WINDOW_COMPLETE" if time.monotonic()>=deadline else "WINDOW_PARTIAL") if args.hours else "SMOKE_COMPLETE")
    result["backfill_status"]=backfill; result["initial_block_audit"]=block_audit; result["daily_reports"]=daily_reports
    final_market_rows=iter_market_rows(sample_path) if args.hours and sample_path.exists() else (m for s in result["samples"] for m in s.get("markets",[]))
    result["actor_evidence"]=actor_evidence;result["persistence_evidence"]=persistence_evidence
    final_metrics=score(final_market_rows,persistence_evidence=persistence_evidence,actor_evidence=actor_evidence,**thresholds)
    result["judgment"]=final_metrics; result["conclusion_text"]=conclusions(final_metrics)
    final=root/f"run_{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S.%fZ')}.json"
    result["pool_discovery_summary"]=summarize_pool_checks(c.manifest)
    result["evidence_hashes"]={"manifest_sha256":file_sha256(c.manifest),"samples_sha256":file_sha256(sample_path)}
    c.write_bytes(final,(json.dumps(result,indent=2,sort_keys=True)+"\n").encode())
    result_path=Path(cfg.get("result_path",str(root/"RESULT.json")))
    with result_path.open("w") as f: f.write(json.dumps(result,indent=2,sort_keys=True)+"\n")
    doc_path=Path(cfg.get("final_doc_path",str(root/"ND_HL_PASSIVE_CN.md")))
    with doc_path.open("w") as f: f.write(render_final_doc(result,root))
    print(json.dumps({k:result.get(k) for k in ("started_utc","ended_utc","collector_status","chain_id","latest_block","spot_token_count","spot_markets_count")},sort_keys=True))

if __name__=="__main__": main()
