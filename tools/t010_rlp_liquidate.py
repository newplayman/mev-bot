#!/usr/bin/env python3
"""One bounded RLP liquidation eth_call using T009 frozen inputs and proven USDC leaves."""
from __future__ import annotations
import hashlib,json,sys,time
from datetime import datetime,timezone
from pathlib import Path
from eth_abi import encode,decode
from eth_utils import keccak

ROOT=Path('/Volumes/My Passport/Local-Migrations/base-research-data/T-010/R019')
T009=Path('/Volumes/My Passport/Local-Migrations/base-research-data/T-009/R018')
LEDGER=Path('/Volumes/My Passport/Local-Migrations/base-research-data/shared/base_rpc_requests_20261008T1820.jsonl')
MARKET='0x1478d70d1fde3fd5b8eb5766e82b03aa56a1df72a54fc8cd33aad666b0bd5008'
MORPHO='0xbbbbbbbbbb9cc5e90e3b3af64bdaf62c37eeffcb'
VIRTUAL='0x000000000000000000000000000000000000c0de'
START='2026-10-09T02:52:50'

def utc(): return datetime.now(timezone.utc).isoformat()
def persist(label,params,result=None,error=None):
    rid=result.get('request_id') if result else None
    obj={'saved_utc':utc(),'method':'eth_call','params':params,'result':result.get('result') if result else None,
         'error':error,'request_id':rid,'attempt_id':result.get('attempt_id') if result else None,
         'provider':result.get('provider') if result else None}
    text=json.dumps(obj,sort_keys=True,indent=2)+'\n'; stem=f'{label}_{time.time_ns()}'
    raw=ROOT/'raw'/f'{stem}.json'; meta=ROOT/'meta'/f'{stem}.json'
    raw.parent.mkdir(parents=True,exist_ok=True); meta.parent.mkdir(parents=True,exist_ok=True); raw.write_text(text)
    info={'label':label,'stored_at_utc':utc(),'raw_path':str(raw),'raw_sha256':hashlib.sha256(text.encode()).hexdigest(),
          'params_sha256':hashlib.sha256(json.dumps(params,sort_keys=True).encode()).hexdigest(),
          'request_id':rid,'attempt_id':obj['attempt_id'],'provider':obj['provider'],'status':'success' if error is None else 'error','error':error}
    meta.write_text(json.dumps(info,sort_keys=True,indent=2)+'\n')
    print(f"{label}: status={info['status']} request_id={rid} provider={info['provider']} raw_sha256={info['raw_sha256']}")
    return info

def count_begins():
    n=0
    with LEDGER.open() as f:
        for line in f:
            try: d=json.loads(line)
            except ValueError: continue
            if d.get('chain')=='base' and d.get('outcome')=='begin' and d.get('utc','')>=START: n+=1
    return n

def main():
    if count_begins()+30>=150:
        print(f'budget_stop begins={count_begins()} reserve=30 cap=150'); return 2
    # Reuse the exact stateDiff leaves that were proven by balanceOf/allowance
    # returning unique markers for this synthetic EOA. No override fields added.
    prior=None
    for p in sorted((ROOT/'raw').glob('v2_pt_liquidate_verified_override_*.json')):
        d=json.loads(p.read_text())
        if d.get('request_id')=='122ab0a1a0b04087ad933b1f2ad61d10': prior=d; break
    if prior is None: raise RuntimeError('verified PT override evidence not found')
    override=prior['request']['params'][2]
    token='0x833589fcd6edb6e08f4c7c32d4f71b54bda02913'
    state_diff=override.get(token,{}).get('stateDiff',{})
    marker='0x'+(10**18).to_bytes(32,'big').hex()
    if set(override)!={token} or len(state_diff)!=2 or set(state_diff.values())!={marker}:
        raise RuntimeError('unexpected override layout')
    # Match the T009 selected-largest-collateral RLP account to its stored chain reads.
    checks=json.loads((T009/'meta/chain_checks.json').read_text())['checks']
    row=next(x for x in checks if x.get('label')=='RLP_USDC_largest_collateral' and x['marketId'].lower()==MARKET.lower())
    user=row['user']
    paramsraw=json.loads((T009/'raw/chain_rlp_usdc_largest_collateral_params.json').read_text())['result'][2:]
    words=[paramsraw[i:i+64] for i in range(0,len(paramsraw),64)]
    marketparams=('0x'+words[0][-40:],'0x'+words[1][-40:],'0x'+words[2][-40:],'0x'+words[3][-40:],int(words[4],16))
    posraw=json.loads((T009/'raw/chain_rlp_usdc_largest_collateral_position.json').read_text())['result'][2:]
    poswords=[posraw[i:i+64] for i in range(0,len(posraw),64)]
    borrow_shares,collateral=int(poswords[1],16),int(poswords[2],16)
    if borrow_shares!=int(row['chain_position_borrow_shares']) or collateral!=int(row['chain_position_collateral_raw']):
        raise RuntimeError('T009 chain position mismatch; refusing stale/mixed input')
    selector=keccak(text='liquidate((address,address,address,address,uint256),address,uint256,uint256,bytes)')[:4]
    data='0x'+(selector+encode(['(address,address,address,address,uint256)','address','uint256','uint256','bytes'],[marketparams,user,collateral,0,b''])).hex()
    params=[{'to':MORPHO,'from':VIRTUAL,'data':data},'latest',override]
    req={'market_id':MARKET,'borrower':user,'input_collateral_raw':str(collateral),'input_borrow_shares_raw':str(borrow_shares),
         'input_source':'T009 frozen RLP chain_checks + matching position/params raw','override_source_request_id':prior['request_id'],
         'method':'eth_call','params':params}
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
    from research.base.rpc_pool import RpcPool
    pool=RpcPool.from_env(public_endpoints=True,start_rps=.5)
    try:
        # One logical attempt only. Do not widen retries or select another borrower.
        result=pool.call('base','eth_call',params,timeout=20,retries=0,return_meta=True)
        persist('rlp_liquidate_state_override',req,result=result)
        ret=result.get('result','0x')
        if len(ret)==130:
            seized,repaid=decode(['uint256','uint256'],bytes.fromhex(ret[2:]))
            print(f'RLP_return_bytes=64 seized_raw={seized} repaid_USDC_raw={repaid}')
        else: print(f'RLP_return_bytes={(len(ret)-2)//2} return={ret}')
    except Exception as exc:
        persist('rlp_liquidate_state_override',req,error=type(exc).__name__)
        print('RLP_liquidate_error='+str(exc)+'; do not infer asset non-transferability without decoded revert reason')
    finally: pool.close()
    print(f'physical_begin_total={count_begins()} reserve_after_attempt={150-count_begins()}')
    return 0

if __name__=='__main__': raise SystemExit(main())
