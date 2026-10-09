#!/usr/bin/env python3
"""Bounded, read-only Morpho PT/RLP state-override probe for T-010."""
from __future__ import annotations
import hashlib, json, sys, time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path('/Volumes/My Passport/Local-Migrations/base-research-data/T-010/R019')
T009 = Path('/Volumes/My Passport/Local-Migrations/base-research-data/T-009/R018')
MARKET = '0x669b68ae003954dde5b2be025fa373bfc6b6134fc3180ea746c31e892243ae81'
MORPHO = '0xbbbbbbbbbb9cc5e90e3b3af64bdaf62c37eeffcb'
USDC = '0x833589fcd6edb6e08f4c7c32d4f71b54bda02913'
VIRTUAL = '0x000000000000000000000000000000000000c0de'

def utc(): return datetime.now(timezone.utc).isoformat()
def persist(name, req, result=None, err=None):
    (ROOT/'raw').mkdir(parents=True, exist_ok=True); (ROOT/'meta').mkdir(parents=True, exist_ok=True)
    rid = result.get('request_id') if result else None
    raw = {'saved_utc':utc(),'request':req,'result':result.get('result') if result else None,
           'error':err,'request_id':rid,'attempt_id':result.get('attempt_id') if result else None,
           'provider':result.get('provider') if result else None}
    rawtext=json.dumps(raw,sort_keys=True,indent=2)+'\n'
    suffix=f'_{time.time_ns()}'
    rawpath=ROOT/'raw'/f'{name}{suffix}.json'; rawpath.write_text(rawtext)
    meta={'label':name,'saved_utc':utc(),'params_sha256':hashlib.sha256(json.dumps(req['params'],sort_keys=True).encode()).hexdigest(),
          'raw_path':str(rawpath),'raw_sha256':hashlib.sha256(rawtext.encode()).hexdigest(),
          'request_id':raw['request_id'],'attempt_id':raw['attempt_id'],'provider':raw['provider'],'status':'success' if not err else 'error','error':err}
    (ROOT/'meta'/f'{name}{suffix}.json').write_text(json.dumps(meta,sort_keys=True,indent=2)+'\n')
    print(f"{name}: status={meta['status']} request_id={meta['request_id']} provider={meta['provider']} sha256={meta['raw_sha256']}")
    return meta

def main():
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
    from research.base.rpc_pool import RpcPool, RpcCallError
    from eth_abi import encode, decode
    from eth_utils import keccak
    ROOT.mkdir(parents=True,exist_ok=True)
    pool=RpcPool.from_env(public_endpoints=True,start_rps=0.5)
    def rpc(label, method, params):
        req={'method':method,'params':params}
        try:
            result=pool.call('base',method,params,retries=3,return_meta=True)
            persist('v2_'+label,req,result)
            return result['result']
        except Exception as exc:
            persist('v2_'+label,req,err=type(exc).__name__)
            raise

    # Confirm that both relevant contracts have deployed code and the market is nonzero.
    code=rpc('morpho_code','eth_getCode',[MORPHO,'latest'])
    usdc_code=rpc('usdc_code','eth_getCode',[USDC,'latest'])
    virtual_code=rpc('virtual_account_code','eth_getCode',[VIRTUAL,'latest'])
    if code in ('0x','0x0') or usdc_code in ('0x','0x0') or virtual_code not in ('0x','0x0'):
        print('target or USDC has no code; stop')
        return 2

    # Use the actual deployed market and confirm it is initialized.
    market_data='0x'+keccak(text='market(bytes32)')[:4].hex()+(MARKET[2:].lower().rjust(64,'0'))
    marketret=rpc('pt_market_control','eth_call',[{'to':MORPHO,'data':market_data},'latest'])
    if not marketret or int(marketret[2:],16)==0:
        print('PT market control returned empty/zero; stop')
        return 2

    # Verify Base FiatTokenV2_2 mapping leaves against Circle's published storage layout:
    # slot 9 balanceAndBlacklistStates; slot 10 nested allowed[owner][spender].
    # Only stateDiff mapping leaves for VIRTUAL are set; no proxy/admin slots are touched.
    # Large virtual balance/capacity avoids an artificial underfunded liquidation;
    # it exists only in this eth_call and only in a mapping leaf for VIRTUAL.
    bal_marker=10**18
    owner_word=VIRTUAL[2:].lower().rjust(64,'0')
    slot_word=lambda n: int(n).to_bytes(32,'big')
    bal_slot='0x'+keccak(bytes.fromhex(owner_word)+slot_word(9)).hex()
    allow_inner=keccak(bytes.fromhex(owner_word)+slot_word(10))
    allow_slot='0x'+keccak(bytes.fromhex(MORPHO[2:].lower().rjust(64,'0'))+allow_inner).hex()
    allow_marker=10**18
    def word(n): return '0x'+int(n).to_bytes(32,'big').hex()
    bal_call='0x70a08231'+owner_word
    allow_call='0xdd62ed3e'+owner_word+MORPHO[2:].lower().rjust(64,'0')
    baseline_balance=rpc('usdc_balance_baseline','eth_call',[{'to':USDC,'data':bal_call},'latest'])
    baseline_allowance=rpc('usdc_allowance_baseline','eth_call',[{'to':USDC,'data':allow_call},'latest'])
    over={USDC:{'stateDiff':{bal_slot:word(bal_marker),allow_slot:word(allow_marker)}}}
    checked_balance=rpc('usdc_balance_override_control','eth_call',[{'to':USDC,'data':bal_call},'latest',over])
    checked_allowance=rpc('usdc_allowance_override_control','eth_call',[{'to':USDC,'data':allow_call},'latest',over])
    if int(baseline_balance,16)!=0 or int(baseline_allowance,16)!=0 or int(checked_balance,16)!=bal_marker or int(checked_allowance,16)!=allow_marker:
        print('USDC override control did not return unique markers; stop before liquidation')
        return 2
    print(f'override_controls=PASS baseline_balance={int(baseline_balance,16)} baseline_allowance={int(baseline_allowance,16)} balance_marker={bal_marker} allowance_marker={allow_marker}')

    # Choose a frozen T009 PT borrower with corresponding on-chain position read.
    page=json.loads((T009/'raw/positions_unhealthy_page_000.json').read_text())['data']['marketPositions']['items']
    candidates=[x for x in page if x['market']['marketId'].lower()==MARKET.lower()]
    if not candidates:
        print('PT market position not in frozen page 000; no blind account selection')
        return 3
    pos=min(candidates,key=lambda x:float(x['healthFactor']))
    # The frozen chain position raw is specifically for this account.
    user='0x0bD4E532Bfa69751123898Dd6c88D7AC9d8A4530'
    paramsraw=json.loads((T009/'raw/chain_pt_usr_usdc_largest_collateral_params.json').read_text())['result'][2:]
    words=[paramsraw[i:i+64] for i in range(0,len(paramsraw),64)]
    marketparams=(('0x'+words[0][-40:]),('0x'+words[1][-40:]),('0x'+words[2][-40:]),('0x'+words[3][-40:]),int(words[4],16))
    current_position_data='0x'+keccak(text='position(bytes32,address)')[:4].hex()+MARKET[2:].lower().rjust(64,'0')+user[2:].lower().rjust(64,'0')
    current_pos=rpc('pt_current_position_control','eth_call',[{'to':MORPHO,'data':current_position_data},'latest'])
    poswords=[current_pos[i:i+64] for i in range(2,len(current_pos),64)]
    if len(poswords)<3 or int(poswords[1],16)==0:
        print('current PT borrower has no debt; stop')
        return 2
    collateral=int(poswords[2],16)
    selector=keccak(text='liquidate((address,address,address,address,uint256),address,uint256,uint256,bytes)')[:4]
    calldata='0x'+(selector+encode(['(address,address,address,address,uint256)','address','uint256','uint256','bytes'],[marketparams,user,collateral,0,b''])).hex()
    params=[{'to':MORPHO,'from':VIRTUAL,'data':calldata},'latest',over]
    req={'method':'eth_call','params':params,'market_id':MARKET,'borrower':user,'selected_by':'borrower matching frozen chain position read','input':'full stored collateral from same borrower; stateDiff only USDC balance and allowance leaves for virtual caller'}
    try:
        result=pool.call('base','eth_call',params,retries=3,return_meta=True)
        raw=persist('v2_pt_liquidate_verified_override',req,result)
        data=result.get('result','0x')
        if len(data)==130:
            seized,repaid=decode(['uint256','uint256'],bytes.fromhex(data[2:]))
            print(f'liquidate_return_bytes=64 seized={seized} repaid={repaid}')
        else:
            print(f'liquidate_return_bytes={(len(data)-2)//2} return={data}')
    except Exception as exc:
        safe_reason=str(exc)
        persist('v2_pt_liquidate_verified_override',req,err=safe_reason)
        print('liquidate_error='+safe_reason+' (shared ledger contains physical attempts)')
    return 0
if __name__=='__main__': raise SystemExit(main())
