#!/usr/bin/env python3
"""Seven bounded archive probes for a suspected WETH/WETH oracle transition."""
from __future__ import annotations
import json
from datetime import datetime, timezone
from pathlib import Path
from eth_utils import keccak
from research.base.rpc_pool import RpcCallError, RpcPool
ROOT=Path('/Volumes/My Passport/Local-Migrations/base-research-data/T-004/R015/new_liquidation')
ORACLE='0x4a73ed4d1d03a549b42c3962eb9a4b406ea7b5f5'
EVENT_BLOCK=52356126

def main():
 p=RpcPool.from_env(start_rps=.5); meta={'started_utc':datetime.now(timezone.utc).isoformat(),'event_block':EVENT_BLOCK,'oracle':ORACLE,'queries':[]}
 # The saved receipt/logs already prove this block exists; seed only an in-memory
 # lower-bound head for RpcPool's local archive-depth guard. No capability/cap changes.
 for ep in p.endpoints:
  if ep.chain=='base': ep.last_head=EVENT_BLOCK
 calls=[('current_head','eth_blockNumber',[])]
 calls += [(f'price_minus_{back}','eth_call',[{'to':ORACLE,'data':'0x'+keccak(text='price()')[:4].hex()},hex(EVENT_BLOCK-back)]) for back in range(7,1,-1)]
 calls.append(('oracle_runtime_code_preblock','eth_getCode',[ORACLE,hex(EVENT_BLOCK-1)]))
 for name,method,params in calls:
  try:
   path=ROOT/f'{name}.json'
   if name=='current_head' and path.exists():
    value=json.loads(path.read_text());out={'provider':'base_public','request_id':'c80f2c269a3b49a585004b8be89e77ba','attempt_id':'8afaad56ed794b83bad9e2b89c983915'}
   else:
    out=p.call('base',method,params,return_meta=True,retries=0);value=out['result'];path.write_text(json.dumps(value,separators=(',',':')))
   status='ok'; row={'name':name,'block':params[-1] if params else None,'status':status,'provider':out.get('provider'),'request_id':out.get('request_id'),'attempt_id':out.get('attempt_id'),'raw_path':str(path),'raw_bytes':path.stat().st_size}
   if method=='eth_call':row['price_raw']=str(int(value,16))
   elif name=='current_head':row['head_block']=int(value,16)
   else:row['runtime_bytes']=(len(value)-2)//2;row['runtime_keccak256']='0x'+keccak(hexstr=value).hex()
  except RpcCallError as exc:row={'name':name,'block':params[-1],'status':'error','error_type':type(exc).__name__}
  meta['queries'].append(row);(ROOT/'oracle_timeline_metadata.json').write_text(json.dumps(meta,indent=2));print(name,row['status'],row.get('request_id','no-id'),row.get('price_raw',row.get('runtime_bytes','-')))
 meta['finished_utc']=datetime.now(timezone.utc).isoformat();(ROOT/'oracle_timeline_metadata.json').write_text(json.dumps(meta,indent=2))
if __name__=='__main__':main()
