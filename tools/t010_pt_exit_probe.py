#!/usr/bin/env python3
"""Read-only PT→SY backing and bounded USR→USDC Uniswap V3 quote probes."""
from __future__ import annotations
import hashlib,json,sys,time
from datetime import datetime,timezone
from pathlib import Path
from eth_abi import decode,encode
from eth_utils import keccak

ROOT=Path('/Volumes/My Passport/Local-Migrations/base-research-data/T-010/R019/exit')
LEDGER=Path('/Volumes/My Passport/Local-Migrations/base-research-data/shared/base_rpc_requests_20261008T1820.jsonl')
USR='0x35e5db674d8e93a03d814fa0ada70731efe8a4b9'
SY='0x4665d514e82b2f9c78fa2b984e450f33d9efc842'
USDC='0x833589fcd6edb6e08f4c7c32d4f71b54bda02913'
FACTORY='0x33128a8fc17869897dce68ed026d694621f6fdfd'
QUOTER='0x3d4e44eb1374240ce5f1b871ab261cd16335b76a'
SIM_SEIZED=8234358484719378740

def utc(): return datetime.now(timezone.utc).isoformat()
def begin_count():
    n=0
    try:
        for line in LEDGER.open():
            try: row=json.loads(line)
            except ValueError: continue
            if row.get('chain')=='base' and row.get('outcome')=='begin' and row.get('utc','')>='2026-10-09T02:52:50': n+=1
    except OSError: pass
    return n
def persist(label,params,result=None,error=None):
    ROOT.mkdir(parents=True,exist_ok=True)
    rid=result.get('request_id') if result else None
    obj={'saved_utc':utc(),'method':'eth_call','params':params,'result':result.get('result') if result else None,'error':error,
         'request_id':rid,'attempt_id':result.get('attempt_id') if result else None,'provider':result.get('provider') if result else None}
    raw=json.dumps(obj,sort_keys=True,indent=2)+'\n'; name=f'{label}_{time.time_ns()}'
    rp=ROOT/'raw'/f'{name}.json'; rp.parent.mkdir(parents=True,exist_ok=True); rp.write_text(raw)
    meta={'label':label,'saved_utc':utc(),'raw_path':str(rp),'raw_sha256':hashlib.sha256(raw.encode()).hexdigest(),
          'params_sha256':hashlib.sha256(json.dumps(params,sort_keys=True).encode()).hexdigest(),'request_id':rid,
          'attempt_id':obj['attempt_id'],'provider':obj['provider'],'status':'success' if error is None else 'error','error':error}
    mp=ROOT/'meta'/f'{name}.json'; mp.parent.mkdir(parents=True,exist_ok=True); mp.write_text(json.dumps(meta,sort_keys=True,indent=2)+'\n')
    print(f'{label}: {meta["status"]} request_id={rid} provider={meta["provider"]} sha256={meta["raw_sha256"]}')
    return obj
def call(pool,label,params):
    if begin_count()+10>150: raise RuntimeError('task physical begin budget reserve reached')
    try:
        r=pool.call('base','eth_call',params,timeout=20,retries=3,return_meta=True)
        return persist(label,params,r)['result']
    except Exception as exc:
        persist(label,params,error=str(exc))
        return None
def sel(sig): return keccak(text=sig)[:4]
def main():
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
    from research.base.rpc_pool import RpcPool
    ROOT.mkdir(parents=True,exist_ok=True); pool=RpcPool.from_env(public_endpoints=True,start_rps=.5)
    try:
        baldata='0x70a08231'+SY[2:].lower().rjust(64,'0')
        balance=call(pool,'sy_usr_backing_balance',[{'to':USR,'data':baldata},'latest'])
        backing=int(balance,16) if balance else None
        found=[]
        for fee in (500,3000,10000):
            data='0x'+(sel('getPool(address,address,uint24)')+encode(['address','address','uint24'],[USR,USDC,fee])).hex()
            raw=call(pool,f'usr_usdc_pool_fee_{fee}',[{'to':FACTORY,'data':data},'latest'])
            address=('0x'+raw[-40:]) if raw and len(raw)>=42 and int(raw[-40:],16)>0 else None
            found.append((fee,address))
        active=[fee for fee,address in found if address]
        outputs=[]
        if active:
            fee=active[0]
            sig='quoteExactInputSingle((address,address,uint256,uint24,uint160))'
            amounts=(SIM_SEIZED,SIM_SEIZED//2,SIM_SEIZED//10)
            for label,amount in zip(('actual_size','half_size','tenth_size'),amounts):
                data='0x'+(sel(sig)+encode(['(address,address,uint256,uint24,uint160)'],[(USR,USDC,amount,fee,0)])).hex()
                ret=call(pool,'usr_usdc_quote_'+label,[{'to':QUOTER,'data':data},'latest'])
                out=None
                if ret:
                    try: out=decode(['uint256','uint160','uint32','uint256'],bytes.fromhex(ret[2:]))[0]
                    except Exception: out=None
                outputs.append({'size_label':label,'amount_in_raw':str(amount),'amount_out_raw':str(out) if out is not None else None,'fee':fee})
        summary={'created_utc':utc(),'block_tag':'latest per call','usr_token':USR,'sy':SY,'sy_actual_usr_balance_raw':str(backing) if backing is not None else None,
                 'simulated_pt_seized_raw':str(SIM_SEIZED),'uniswap_v3_direct_pool_by_fee':found,'selected_quote_sizes':outputs,
                 'physical_begin_total_since_task_start':begin_count(),'budget':150,'alchemy_fallback_count':'see shared ledger'}
        (ROOT/'summary.json').write_text(json.dumps(summary,sort_keys=True,indent=2)+'\n')
        print(f"sy_actual_usr_balance_raw={summary['sy_actual_usr_balance_raw']} direct_pools={found} quotes={outputs} physical_begin_total={summary['physical_begin_total_since_task_start']}")
    finally: pool.close()
    return 0
if __name__=='__main__': raise SystemExit(main())
