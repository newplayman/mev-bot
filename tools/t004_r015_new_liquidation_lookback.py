#!/usr/bin/env python3
"""Limited same-market health lookbacks after an N-1 unhealthy observation."""
from __future__ import annotations
import json
from datetime import datetime, timezone
from pathlib import Path
from eth_abi import decode, encode
from eth_utils import keccak
from research.base.rpc_pool import RpcCallError, RpcPool
from tools.t004_r015_health_probe import WAD, ORACLE_SCALE, LLTV_SCALE, to_assets_up, w_taylor_compounded

ROOT=Path('/Volumes/My Passport/Local-Migrations/base-research-data/T-004/R015/new_liquidation')
MORPHO='0xbbbbbbbbbb9cc5e90e3b3af64bdaf62c37eeffcb'
BLOCK=52356126
MARKET_ID='0x9197544ad59609e7b6c00b441b2f1fd7e0bf11fc6ea234642b6434949cf14df6'
BORROWER='0x17f5c446dc942bfa92209147bec80b644bf1f132'

def cd(sig,types,values): return '0x'+(keccak(text=sig)[:4]+encode(types,values)).hex()
def main():
 prev=json.load(open(ROOT/'preblock_market_params.json'))
 mp=decode(['address','address','address','address','uint256'],bytes.fromhex(prev[2:]))
 pool=RpcPool.from_env(start_rps=.5); meta={'started_utc':datetime.now(timezone.utc).isoformat(),'market_id':MARKET_ID,'borrower':BORROWER,'points':[]}
 for back in (8,32):
  block=BLOCK-back; bn=hex(block); calls=[
   ('header','eth_getBlockByNumber',[bn,False],None),
   ('market','eth_call',[{'to':MORPHO,'data':cd('market(bytes32)',['bytes32'],[bytes.fromhex(MARKET_ID[2:])])},bn],None),
   ('position','eth_call',[{'to':MORPHO,'data':cd('position(bytes32,address)',['bytes32','address'],[bytes.fromhex(MARKET_ID[2:]),BORROWER])},bn],None),
   ('oracle','eth_call',[{'to':mp[2],'data':'0x'+keccak(text='price()')[:4].hex()},bn],None),
  ]
  values={}; point={'blocks_before_event':back,'block':block,'queries':[]}
  for name,method,params,_ in calls:
   try:
    out=pool.call('base',method,params,return_meta=True,retries=1); value=out['result']; status='ok'
    (ROOT/f'lookback_{back}_{name}.json').write_text(json.dumps(value,separators=(',',':'))); values[name]=value
    row={'name':name,'status':status,'provider':out.get('provider'),'request_id':out.get('request_id'),'attempt_id':out.get('attempt_id')}
   except RpcCallError as exc: row={'name':name,'status':'error','error_type':type(exc).__name__}
   point['queries'].append(row); print(back,name,row['status'],row.get('request_id','no-id'))
  if all(k in values for k in ('header','market','position','oracle')):
   market=tuple(int(x) for x in decode(['uint128']*6,bytes.fromhex(values['market'][2:])))
   rate_data=cd('borrowRateView((address,address,address,address,uint256),(uint128,uint128,uint128,uint128,uint128,uint128))',
    ['(address,address,address,address,uint256)','(uint128,uint128,uint128,uint128,uint128,uint128)'],[mp,market])
   try:
    out=pool.call('base','eth_call',[{'to':mp[3],'data':rate_data},bn],return_meta=True,retries=1); rate_raw=out['result']
    (ROOT/f'lookback_{back}_rate.json').write_text(json.dumps(rate_raw)); row={'name':'rate','status':'ok','provider':out.get('provider'),'request_id':out.get('request_id'),'attempt_id':out.get('attempt_id')}
   except RpcCallError as exc: row={'name':'rate','status':'error','error_type':type(exc).__name__}; rate_raw=None
   point['queries'].append(row); print(back,'rate',row['status'],row.get('request_id','no-id'))
   if rate_raw:
    pos=decode(['uint256','uint128','uint128'],bytes.fromhex(values['position'][2:])); ts=int(values['header']['timestamp'],16); rate=int(rate_raw,16)
    factor=w_taylor_compounded(rate,max(0,ts-market[4])); total=market[2]+market[2]*factor//WAD
    debt=to_assets_up(int(pos[1]),total,market[3]); price=int(values['oracle'],16)
    maxb=(int(pos[2])*price//ORACLE_SCALE)*int(mp[4])//LLTV_SCALE
    point['health']={'timestamp':ts,'market_raw':[str(x) for x in market],'borrow_shares_raw':str(pos[1]),'collateral_raw':str(pos[2]),'oracle_price_raw':str(price),'rate_per_second_wad':str(rate),'interest_elapsed':max(0,ts-market[4]),'debt_assets_up_raw':str(debt),'max_borrow_raw':str(maxb),'healthy':debt<=maxb}
  meta['points'].append(point); (ROOT/'lookback_metadata.json').write_text(json.dumps(meta,indent=2))
 meta['finished_utc']=datetime.now(timezone.utc).isoformat(); (ROOT/'lookback_metadata.json').write_text(json.dumps(meta,indent=2))
 print('health',[(p['blocks_before_event'],p.get('health',{}).get('healthy')) for p in meta['points']])
if __name__=='__main__': main()
