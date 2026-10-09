#!/usr/bin/env python3
"""Bounded, read-only Morpho PT/RLP state-override probe for T-010."""
from __future__ import annotations
import hashlib, json, sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path('/Volumes/My Passport/Local-Migrations/base-research-data/T-010/R019')
T009 = Path('/Volumes/My Passport/Local-Migrations/base-research-data/T-009/R018')
MARKET = '0x669b68ae003954dde5b2be025fa373bfc6b6134fc3180ea746c31e892243ae81'
MORPHO = '0x9d53d5e3bd5e8d4cbfa6db1ca238aea02e651010'
USDC = '0x833589fcd6edb6e08f4c7c32d4f71b54bda02913'
VIRTUAL = '0x000000000000000000000000000000000000dEaD'

def utc(): return datetime.now(timezone.utc).isoformat()
def persist(name, req, result=None, err=None):
    (ROOT/'raw').mkdir(parents=True, exist_ok=True); (ROOT/'meta').mkdir(parents=True, exist_ok=True)
    rid = result.get('request_id') if result else None
    raw = {'saved_utc':utc(),'request':req,'result':result.get('result') if result else None,
           'error':err,'request_id':rid,'attempt_id':result.get('attempt_id') if result else None,
           'provider':result.get('provider') if result else None}
    rawtext=json.dumps(raw,sort_keys=True,indent=2)+'\n'
    rawpath=ROOT/'raw'/f'{name}.json'; rawpath.write_text(rawtext)
    meta={'label':name,'saved_utc':utc(),'params_sha256':hashlib.sha256(json.dumps(req['params'],sort_keys=True).encode()).hexdigest(),
          'raw_path':str(rawpath),'raw_sha256':hashlib.sha256(rawtext.encode()).hexdigest(),
          'request_id':raw['request_id'],'attempt_id':raw['attempt_id'],'provider':raw['provider'],'status':'success' if not err else 'error','error':err}
    (ROOT/'meta'/f'{name}.json').write_text(json.dumps(meta,sort_keys=True,indent=2)+'\n')
    print(f"{name}: status={meta['status']} request_id={meta['request_id']} provider={meta['provider']} sha256={meta['raw_sha256']}")
    return meta

def main():
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
    from research.base.rpc_pool import RpcPool, RpcCallError
    from eth_abi import encode
    from eth_utils import keccak
    ROOT.mkdir(parents=True,exist_ok=True)
    pool=RpcPool.from_env(public_endpoints=True,start_rps=0.5)
    # Probe the actual third eth_call parameter while reading a known ERC20 balance.
    baldata='0x70a08231'+'0'*24+VIRTUAL[2:].lower()
    req={'to':USDC,'data':baldata}
    callparams=[req,'latest',{}]
    try:
        result=pool.call('base','eth_call',callparams,retries=4,return_meta=True)
        persist('override_support_balanceof',{'method':'eth_call','params':callparams},result)
    except Exception as exc:
        persist('override_support_balanceof',{'method':'eth_call','params':callparams},err=type(exc).__name__)
        print('override probe failed; stop before liquidation')
        return 2

    # Choose the worst-health PT-USR borrower from the frozen T009 snapshot.
    page=json.loads((T009/'raw/positions_unhealthy_page_000.json').read_text())['data']['marketPositions']['items']
    candidates=[x for x in page if x['market']['marketId'].lower()==MARKET.lower()]
    if not candidates:
        print('PT market position not in frozen page 000; no blind account selection')
        return 3
    pos=min(candidates,key=lambda x:float(x['healthFactor']))
    # Match the borrower encoded in the frozen on-chain position probe below;
    # mixing an API row with another account's collateral would invalidate the call.
    user='0x0bD4E532Bfa69751123898Dd6c88D7AC9d8A4530'
    paramsraw=json.loads((T009/'raw/chain_pt_usr_usdc_largest_collateral_params.json').read_text())['result'][2:]
    words=[paramsraw[i:i+64] for i in range(0,len(paramsraw),64)]
    marketparams=(('0x'+words[0][-40:]),('0x'+words[1][-40:]),('0x'+words[2][-40:]),('0x'+words[3][-40:]),int(words[4],16))
    posraw=json.loads((T009/'raw/chain_pt_usr_usdc_largest_collateral_position.json').read_text())['result'][2:]
    poswords=[posraw[i:i+64] for i in range(0,len(posraw),64)]
    collateral=int(poswords[2],16)
    selector=keccak(text='liquidate((address,address,address,address,uint256),address,uint256,uint256,bytes)')[:4]
    calldata='0x'+(selector+encode(['(address,address,address,address,uint256)','address','uint256','uint256','bytes'],[marketparams,user,collateral,0,b''])).hex()
    params=[{'to':MORPHO,'from':VIRTUAL,'data':calldata},'latest',{}]
    req={'method':'eth_call','params':params,'market_id':MARKET,'borrower':user,'selected_by':'borrower matching frozen chain position read','input':'full stored collateral from same borrower frozen chain position read; no market state override'}
    try:
        result=pool.call('base','eth_call',params,retries=4,return_meta=True)
        persist('pt_liquidate_empty_override',req,result)
        print('liquidate_return='+str(result.get('result')))
    except Exception as exc:
        persist('pt_liquidate_empty_override',req,err=type(exc).__name__)
        print('liquidate_error='+type(exc).__name__+' (public pool recorded physical attempts; no token slot guessed)')
    return 0
if __name__=='__main__': raise SystemExit(main())
