#!/usr/bin/env python3
"""Offline canonical receipt/log same-pool ordering proxy; never infers causal backrun."""
import argparse, json, re
from pathlib import Path

ADDR=re.compile(r'0x[0-9a-fA-F]{40}')
SWAP_TOPICS={'V3':'0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67',
             'V4':'0x40e9cecb9f5f1f1c5b9c97dec2917b7ee92e57ba5563708daca94dd84ad7112f'}

def pos(row):
 return (num(row.get('block_number',row.get('blockNumber'))),
         num(row.get('transaction_index',row.get('transactionIndex'))))

def num(value):
 return int(value,0) if isinstance(value,str) else int(value)

def canonical_swap_log(log,row,blocks):
 topics=log.get('topics') or []
 topic0=log.get('topic0') or (topics[0] if topics else '')
 kind=str(log.get('kind','')).upper() or next((k for k,v in SWAP_TOPICS.items() if v==str(topic0).lower()),'')
 topic=SWAP_TOPICS.get(kind)
 if log.get('removed') is True or topic is None or str(topic0).lower()!=topic:
  return False
 try:
  block_hash=log.get('block_hash',log.get('blockHash')); block_num=log.get('block_number',log.get('blockNumber'))
  tx_block_hash=row.get('block_hash',row.get('blockHash'))
  tx_block_num=row.get('block_number',row.get('blockNumber'))
  if str(block_hash).lower()!=str(tx_block_hash).lower() or num(block_num)!=num(tx_block_num): return False
  canonical=blocks[num(tx_block_num)]
  if str(canonical.get('hash','')).lower()!=str(block_hash).lower(): return False
  txhash=str(row.get('tx_hash',row.get('transactionHash',''))).lower()
  log_tx=str(log.get('transactionHash',log.get('transaction_hash',txhash))).lower()
  return log_tx==txhash
 except (KeyError,TypeError,ValueError): return False

def analyze(doc):
 out=[]; rows=doc.get('transactions',[]); byhash={str(x.get('tx_hash',x.get('transactionHash',''))).lower():x for x in rows}
 blocks={num(b.get('number',b.get('blockNumber'))):b for b in doc.get('canonical_blocks',[])
         if isinstance(b,dict) and ('number' in b or 'blockNumber' in b)}
 triggers=doc.get('triggers',[]); window=int(doc.get('window_blocks',20))
 if window<1 or window>10000: raise ValueError('window_blocks must be 1..10000')
 for t in triggers:
  tx=str(t.get('tx_hash',t.get('transactionHash',''))).lower(); tr=byhash.get(tx); base={'trigger_tx':tx,'trigger_role':'UNKNOWN','actual_pools':[],'competitors':[]}
  if not tr or tr.get('removed'):
   base['status']='UNKNOWN'; out.append(base); continue
  try:
   bp=pos(tr); block=blocks.get(bp[0]); txs=block.get('transactions',[]) if block else []
   listed=txs[bp[1]] if 0<=bp[1]<len(txs) else None
   listed=listed.get('hash') if isinstance(listed,dict) else listed
   canonical=bool(block and str(block.get('hash','')).lower()==str(tr.get('block_hash',tr.get('blockHash',''))).lower() and str(listed).lower()==tx)
  except (KeyError,TypeError,ValueError): canonical=False
  if not canonical:
   base['status']='UNKNOWN'; out.append(base); continue
  tp=pos(tr); base['trigger_role']=t.get('trigger_role','UNKNOWN')
  own_hash=str(t.get('our_tx_hash','')).lower()
  own=byhash.get(own_hash) if own_hash else None
  if own:
   try:
    op=pos(own); ob=blocks.get(op[0]); txs=ob.get('transactions',[]) if ob else []
    item=txs[op[1]] if 0<=op[1]<len(txs) else None; listed=item.get('hash') if isinstance(item,dict) else item
    if ob and str(ob.get('hash','')).lower()==str(own.get('block_hash',own.get('blockHash',''))).lower() and str(listed).lower()==own_hash:
     base['our_position']={'tx_hash':own_hash,'delta_blocks':op[0]-tp[0],
       'delta_index':op[1]-tp[1] if op[0]==tp[0] else None,'status':'CANONICAL_POSITION'}
    else: base['our_position']={'tx_hash':own_hash,'status':'UNKNOWN'}
   except (KeyError,TypeError,ValueError): base['our_position']={'tx_hash':own_hash,'status':'UNKNOWN'}
  else: base['our_position']={'tx_hash':own_hash or None,'status':'UNKNOWN'}
  coverage=doc.get('canonical_coverage',{})
  coverage_complete=(isinstance(coverage,dict) and type(coverage.get('from_block')) is int
                     and type(coverage.get('through_block')) is int
                     and coverage['from_block']<=tp[0] and coverage['through_block']>=tp[0]+window
                     and all(n in blocks for n in range(tp[0],tp[0]+window+1)))
  if tr.get('receipt_status',tr.get('status')) not in ('0x1',1,'1'):
   base['status']='NO_SWAP'; out.append(base); continue
  swaps=[]
  for log in tr.get('logs',[]):
   if not canonical_swap_log(log,tr,blocks): continue
   if not ADDR.fullmatch(str(log.get('address',''))): continue
   swaps.append(str(log['address']).lower())
  if not swaps:
   base['status']='NO_SWAP'; out.append(base); continue
  base['actual_pools']=sorted(set(swaps))
  for pool in base['actual_pools']:
   candidates=[]
   for other in rows:
    oh=str(other.get('tx_hash',other.get('transactionHash',''))).lower(); sender=str(other.get('from',other.get('sender',''))).lower()
    if oh==tx or sender in {str(t.get('sender','')).lower(),str(doc.get('probe_eoa','')).lower()}: continue
    if other.get('removed'): continue
    op=pos(other)
    oblock=blocks.get(op[0]); otxs=oblock.get('transactions',[]) if oblock else []
    olisted=otxs[op[1]] if 0<=op[1]<len(otxs) else None
    olisted=olisted.get('hash') if isinstance(olisted,dict) else olisted
    if not oblock or str(oblock.get('hash','')).lower()!=str(other.get('block_hash',other.get('blockHash',''))).lower() or str(olisted).lower()!=oh: continue
    if not (tp<op) or op[0]-tp[0]>window: continue
    if other.get('receipt_status',other.get('status')) not in ('0x1',1,'1'): continue
    if any(canonical_swap_log(log,other,blocks) and str(log.get('address','')).lower()==pool for log in other.get('logs',[])):
     candidates.append((op,oh,sender))
   if candidates:
    op,oh,sender=min(candidates)
    base['competitors'].append({'pool':pool,'tx_hash':oh,'sender':sender,'delta_blocks':op[0]-tp[0],'delta_index':op[1]-tp[1] if op[0]==tp[0] else None,'status':'SAME_POOL_ORDER_PROXY'})
   elif coverage_complete: base['competitors'].append({'pool':pool,'status':'NO_COMPETITOR_IN_WINDOW'})
   else: base['competitors'].append({'pool':pool,'status':'UNKNOWN_INCOMPLETE_WINDOW'})
  base['status']='SWAP_LOGS_CANONICAL'; out.append(base)
 return {'schema':'r037-posthoc-attribution-v1','window_blocks':window,'window_basis':'canonical block difference inclusive; same-block ordering by transaction_index','causal_claim':False,'results':out}

def main():
 p=argparse.ArgumentParser(); p.add_argument('input',type=Path); p.add_argument('output',type=Path); a=p.parse_args()
 doc=json.loads(a.input.read_text()); result=analyze(doc); a.output.write_text(json.dumps(result,sort_keys=True,indent=2)+'\n'); print(json.dumps({'results':len(result['results']),'output':str(a.output)},sort_keys=True))
if __name__=='__main__': main()
