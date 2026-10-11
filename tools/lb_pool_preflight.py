#!/usr/bin/env python3
"""Read-only Robinhood V3 candidate validator, limited to the official public RPC."""
import argparse, datetime as dt, json, pathlib, time, urllib.error, urllib.request

RPC='https://rpc.mainnet.chain.robinhood.com'
SEL={'token0':'0x0dfe1681','token1':'0xd21220a7','fee':'0xddca3f43','liquidity':'0x1a686502','slot0':'0x3850c7bd','decimals':'0x313ce567'}
USD_QUOTES={'USDG'}

class Rpc:
    def __init__(self,out): self.out=pathlib.Path(out); self.last=0; self.count=0; self.stopped=False
    def call(self,method,params):
        if self.stopped or self.count>=199:
            self.stopped=True
            raise RuntimeError('stopped at 199-request safety budget')
        wait=1-(time.monotonic()-self.last)
        if wait>0: time.sleep(wait)
        payload=json.dumps({'jsonrpc':'2.0','id':self.count+1,'method':method,'params':params}).encode()
        start=dt.datetime.now(dt.timezone.utc).isoformat().replace('+00:00','Z'); m0=time.monotonic_ns()
        req=urllib.request.Request(RPC,data=payload,headers={'Content-Type':'application/json','User-Agent':'lb-pool-preflight/1'})
        try:
            with urllib.request.urlopen(req,timeout=10) as r: status=r.status; raw=r.read()
        except urllib.error.HTTPError as e: status=e.code; raw=e.read()
        except Exception as e: status=None; raw=json.dumps({'transport_error':str(e)}).encode()
        recv=dt.datetime.now(dt.timezone.utc).isoformat().replace('+00:00','Z'); self.last=time.monotonic(); self.count+=1
        try: parsed=json.loads(raw)
        except Exception: parsed={'raw_text':raw.decode('utf8','replace')}
        record={'url':RPC,'method':method,'params':params,'request_utc':start,'recv_utc':recv,'monotonic_ns':m0,'roundtrip_ns':time.monotonic_ns()-m0,'http_status':status,'raw':parsed}
        with (self.out/'rpc_raw.jsonl').open('a') as f: f.write(json.dumps(record,sort_keys=True)+'\n')
        if status==429: self.stopped=True
        return record

def decode_uint(v):
    if not isinstance(v,str) or not v.startswith('0x') or len(v)<66: return None
    try:return int(v[2:66],16)
    except ValueError:return None

def result(record): return record.get('raw',{}).get('result') if isinstance(record.get('raw'),dict) else None
def main():
    p=argparse.ArgumentParser(description=__doc__); p.add_argument('--out',default='out/lb/preflight'); p.add_argument('--bindings',default='out/lb/preflight/probe_actual/sourcebindings.jsonl'); p.add_argument('--registry',default='data/stock_tokens_detail.json'); p.add_argument('--token-registry',default='data/token_registry.json'); a=p.parse_args()
    out=pathlib.Path(a.out); out.mkdir(parents=True,exist_ok=True); bindings=[json.loads(x) for x in open(a.bindings)]; registry=json.load(open(a.registry)); token_registry=json.load(open(a.token_registry)); rpc=Rpc(out)
    chain=rpc.call('eth_chainId',[])
    if chain['http_status']!=200 or result(chain)!='0x1237':
        (out/'routes.json').write_text(json.dumps({'state':'BLOCKED','reason':'official RPC chainId not 0x1237','observed':result(chain)},indent=2)+'\n'); return 2
    candidates=[]
    for b in bindings:
        asset=b['rh_contract_address'].lower(); detail=registry.get(asset)
        if not detail or detail.get('address','').lower()!=asset: continue
        for pool in detail.get('pools',[]):
            if pool.get('is_v3') is not True or str(pool.get('paired_asset_symbol','')).upper() not in USD_QUOTES: continue
            candidates.append({'symbol':b['symbol'],'asset':asset,'multiplier':b.get('currentMultiplier',detail.get('uiMultiplier')),'pool':pool['pool_address'].lower(),'expected_token0':pool.get('token0','').lower(),'expected_token1':pool.get('token1','').lower(),'expected_fee':pool.get('fee'),'quote':pool.get('paired_asset_symbol'),'quote_address':pool.get('paired_asset_address','').lower(),'registry_venue':pool.get('venue')})
    ranked=[]
    for c in candidates:
        r=rpc.call('eth_call',[{'to':c['pool'],'data':SEL['liquidity']},'latest']); raw=result(r); liq=decode_uint(raw)
        c.update({'liquidity_http_status':r['http_status'],'liquidity_raw':liq,'liquidity_rpc_error':r.get('raw',{}).get('error') if isinstance(r.get('raw'),dict) else None})
        if r['http_status']==429: break
        if r['http_status']==200 and liq is not None: ranked.append(c)
    routes=[]
    if not rpc.stopped:
        top=[]
        for sym in sorted({x['symbol'] for x in ranked}):
            # Same stock asset and same quote asset (USDG), ranked by live V3 liquidity raw.
            top.append(max((x for x in ranked if x['symbol']==sym),key=lambda x:x['liquidity_raw']))
        for c in top:
            verified={}; failed=False
            for name,sel in (('token0',SEL['token0']),('token1',SEL['token1']),('fee',SEL['fee']),('slot0',SEL['slot0'])):
                r=rpc.call('eth_call',[{'to':c['pool'],'data':sel},'latest']); verified[name]=result(r)
                if r['http_status']!=200: failed=True
                if rpc.stopped: break
            if rpc.stopped: break
            code=rpc.call('eth_getCode',[c['pool'],'latest']); verified['code']=result(code)
            token0='0x'+str(verified.get('token0',''))[-40:].lower() if verified.get('token0') else ''
            token1='0x'+str(verified.get('token1',''))[-40:].lower() if verified.get('token1') else ''
            dec0r=rpc.call('eth_call',[{'to':token0,'data':SEL['decimals']},'latest']) if token0 else {'http_status':None,'raw':{}}
            dec1r=rpc.call('eth_call',[{'to':token1,'data':SEL['decimals']},'latest']) if token1 else {'http_status':None,'raw':{}}
            d0=decode_uint(result(dec0r)); d1=decode_uint(result(dec1r))
            if rpc.stopped: break
            fee=decode_uint(verified.get('fee')); sq=decode_uint(verified.get('slot0'))
            try: sqrt=int(str(verified['slot0'])[2:66],16); ratio_raw=(sqrt*sqrt)/(2**192)
            except Exception: ratio_raw=None
            price_quote=None
            if ratio_raw is not None and d0 is not None and d1 is not None:
                ratio=ratio_raw*(10**(int(d0)-int(d1)))
                price_quote=(ratio if token0==c['asset'] else (1/ratio if token1==c['asset'] and ratio else None))
            checks={'token0_match':token0==c['expected_token0'],'token1_match':token1==c['expected_token1'],'fee_match':fee==int(c['expected_fee']),'code_nonempty':isinstance(verified['code'],str) and len(verified['code'])>2,'liquidity_positive':c['liquidity_raw']>0,'slot0_decoded':sq is not None}
            c.update({'live_token0':token0 or 'UNKNOWN','live_token1':token1 or 'UNKNOWN','live_fee':fee,'slot0_sqrtPriceX96':sq,'decimals0':d0 if d0 is not None else 'UNKNOWN','decimals1':d1 if d1 is not None else 'UNKNOWN','price_quote_per_stock_token':price_quote if price_quote is not None else 'UNKNOWN','price_usd':'UNKNOWN','quote_usd_conversion':'UNKNOWN: USDG/USD reference not verified','checks':checks,'verified':all(checks.values()),'v4_poolmanager_method':'NOT_APPLICABLE; registry marks this candidate V3'})
            routes.append(c)
    doc={'rpc_url':RPC,'chain_id':4663,'requests':rpc.count,'stopped_on_429':rpc.stopped,'candidate_count':len(candidates),'liquidity_read_count':len(ranked),'routes':routes,'unverified_candidate_count':sum(1 for x in candidates if x not in top) if 'top' in locals() else len(candidates),'source_registry':a.registry,'source_binding':a.bindings,'price_limit':'USD price UNKNOWN until quote asset conversion verified'}
    (out/'routes.json').write_text(json.dumps(doc,indent=2,sort_keys=True)+'\n')
    return 2 if rpc.stopped else 0
if __name__=='__main__': raise SystemExit(main())
