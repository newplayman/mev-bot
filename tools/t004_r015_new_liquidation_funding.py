#!/usr/bin/env python3
"""Read pre-block balances and same-block inbound token transfers for one candidate."""
from __future__ import annotations
import json
from datetime import datetime, timezone
from pathlib import Path
from eth_utils import keccak
from research.base.rpc_pool import RpcCallError, RpcPool

ROOT=Path('/Volumes/My Passport/Local-Migrations/base-research-data/T-004/R015/new_liquidation')
BLOCK=52356126; PRE=BLOCK-1
TOKENS={'WETH':'0x4200000000000000000000000000000000000006','USDC':'0x833589fcd6edb6e08f4c7c32d4f71b54bda02913'}
ACCOUNTS={'liquidator':'0xaf1674ef4bb68bc3b6c3f765d9b42bc9a04af182','helper':'0xb4cb800910b228ed3d0834cf79d697127bbb00e5'}
TRANSFER='0x'+keccak(text='Transfer(address,address,uint256)').hex()
def word(addr):return '0x'+addr.lower().removeprefix('0x').rjust(64,'0')
def main():
 pool=RpcPool.from_env(start_rps=.5); meta={'started_utc':datetime.now(timezone.utc).isoformat(),'block':BLOCK,'preblock':PRE,'queries':[]}
 calls=[]
 for label,account in ACCOUNTS.items():
  for token_name,token in TOKENS.items():
   if (label,token_name) in (('helper','USDC'),('liquidator','WETH')):
    calls.append((f'pre_{label}_{token_name}_balance','eth_call',[{'to':token,'data':'0x70a08231'+word(account)[2:]},hex(PRE)]))
 for token_name,token in TOKENS.items():
  calls.append((f'block_{token_name}_inbound_to_helper','eth_getLogs',[{'address':token,'fromBlock':hex(BLOCK),'toBlock':hex(BLOCK),'topics':[TRANSFER,None,word(ACCOUNTS['helper'])]}]))
 for name,method,params in calls:
  try:
   out=pool.call('base',method,params,return_meta=True,retries=1); value=out['result']; status='ok'
   raw=ROOT/f'{name}.json';raw.write_text(json.dumps(value,separators=(',',':')))
   row={'name':name,'method':method,'status':status,'provider':out.get('provider'),'request_id':out.get('request_id'),'attempt_id':out.get('attempt_id'),'raw_path':str(raw),'raw_bytes':raw.stat().st_size}
   if isinstance(value,list):row['count']=len(value);row['preceding_before_liquidation']=[{'transactionIndex':x.get('transactionIndex'),'logIndex':x.get('logIndex'),'transactionHash':x.get('transactionHash'),'from':x.get('topics',[None,None])[1],'amount_raw':x.get('data')} for x in value if int(x.get('transactionIndex','0x0'),16)<0x13]
   else:row['balance_raw']=str(int(value,16))
  except RpcCallError as exc:row={'name':name,'method':method,'status':'error','error_type':type(exc).__name__}
  meta['queries'].append(row);(ROOT/'funding_metadata.json').write_text(json.dumps(meta,indent=2))
  print(name,row['status'],row.get('request_id','no-id'),row.get('balance_raw',row.get('count','-')),row.get('error_type','-'))
 meta['finished_utc']=datetime.now(timezone.utc).isoformat();(ROOT/'funding_metadata.json').write_text(json.dumps(meta,indent=2))
if __name__=='__main__':main()
