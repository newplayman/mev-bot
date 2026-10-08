#!/usr/bin/env python3
"""Two single-attempt N-1 ERC20 balance reads after loading the observed event block."""
from __future__ import annotations
import json
from datetime import datetime, timezone
from pathlib import Path
from research.base.rpc_pool import RpcCallError,RpcPool
ROOT=Path('/Volumes/My Passport/Local-Migrations/base-research-data/T-004/R015/new_liquidation')
EVENT_BLOCK=52356126; PRE=EVENT_BLOCK-1
TOKENS={'WETH':'0x4200000000000000000000000000000000000006','USDC':'0x833589fcd6edb6e08f4c7c32d4f71b54bda02913'}
ACCOUNTS={'liquidator_WETH':('0xaf1674ef4bb68bc3b6c3f765d9b42bc9a04af182','WETH'),'helper_USDC':('0xb4cb800910b228ed3d0834cf79d697127bbb00e5','USDC')}
def main():
 p=RpcPool.from_env(start_rps=.5)
 meta={'started_utc':datetime.now(timezone.utc).isoformat(),'preblock':PRE,'queries':[]}
 # Observe a live head through RpcPool; its result updates only the returning
 # endpoint's head state for this process. Never synthesize heads from the event.
 head=p.call('base','eth_blockNumber',[],return_meta=True,retries=0)
 meta['observed_head']={'provider':head.get('provider'),'block':int(head['result'],16),
                       'request_id':head.get('request_id'),'attempt_id':head.get('attempt_id')}
 print('observed_head',head.get('provider'),meta['observed_head']['block'])
 for name,(account,symbol) in ACCOUNTS.items():
  data='0x70a08231'+account.lower().removeprefix('0x').rjust(64,'0')
  try:
   out=p.call('base','eth_call',[{'to':TOKENS[symbol],'data':data},hex(PRE)],return_meta=True,retries=0)
   value=out['result'];path=ROOT/f'pre_{name}_balance_confirmed.json';path.write_text(json.dumps(value))
   row={'name':name,'status':'ok','provider':out.get('provider'),'request_id':out.get('request_id'),'attempt_id':out.get('attempt_id'),'balance_raw':str(int(value,16)),'raw_path':str(path)}
  except RpcCallError as exc:row={'name':name,'status':'error','error_type':type(exc).__name__}
  meta['queries'].append(row);(ROOT/'prebalance_metadata.json').write_text(json.dumps(meta,indent=2));print(name,row['status'],row.get('request_id','no-id'),row.get('balance_raw','-'))
 meta['finished_utc']=datetime.now(timezone.utc).isoformat();(ROOT/'prebalance_metadata.json').write_text(json.dumps(meta,indent=2))
if __name__=='__main__':main()
