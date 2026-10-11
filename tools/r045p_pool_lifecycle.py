#!/usr/bin/env python3
"""Offline R045p pool lifecycle evidence scanner. Conclusions are data-derived."""
from __future__ import annotations
import argparse, csv, hashlib, importlib.util, json, re
from collections import Counter, defaultdict
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
I=importlib.util.spec_from_file_location('r045i',ROOT/'tools/r045i_settlement_analysis.py')
r045i=importlib.util.module_from_spec(I); I.loader.exec_module(r045i)
REVENUE=Path('/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/analysis/fleet_revenue_20261004/rpc_cache.jsonl')
TACTICS=Path('/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/analysis/fleet_tactics_20261004/rpc_cache.jsonl')
REGISTRY=Path('/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/analysis/fleet_revenue_20261004/tools/registry_compact.json')
EXPECTED_INPUT_SHA={str(REVENUE):'7f4bc40952e2e5bbb400b58cf454be9b6886f273ccfcb80bb07f6871ca346653',str(TACTICS):'5c4882897ff3553c28724d1f1bfb1cd7b9ab4b3a7ea56429553899521f72e47a',str(REGISTRY):'772a97e347d641d4b8f259139c94c6bcb955666f6f353bc8d5928968758a0fab'}
SPECS={
 'v2_pair_created':'PairCreated(address,address,address,uint256)',
 'v3_pool_created':'PoolCreated(address,address,uint24,int24,address)',
 'v3_initialize':'Initialize(uint160,int24)',
 'v4_initialize':'Initialize(bytes32,address,address,uint24,int24,address,uint160,int24)',
 'v2_mint':'Mint(address,uint256,uint256)', 'v2_sync':'Sync(uint112,uint112)',
 'v3_mint':'Mint(address,address,int24,int24,uint128,uint256,uint256)',
 'v2_swap':'Swap(address,uint256,uint256,uint256,uint256,address)',
 'v3_swap':'Swap(address,address,int256,int256,uint160,uint128,int24)',
 'v4_swap':'Swap(bytes32,address,int128,int128,uint160,uint128,int24,uint24)'}
TOP={k:r045i.get_keccak256(v) for k,v in SPECS.items()}
WORD=re.compile(r'^0x[0-9a-fA-F]{64}$'); ADDR=re.compile(r'^0x[0-9a-fA-F]{40}$')

def sha(p):
 h=hashlib.sha256()
 with open(p,'rb') as f:
  for b in iter(lambda:f.read(1<<20),b''): h.update(b)
 return h.hexdigest()
def num(x):
 try:return int(x,16) if isinstance(x,str) and x.startswith('0x') else int(x)
 except:return None
def addrtopic(x):
 if not isinstance(x,str) or not WORD.fullmatch(x) or x[2:26]!='0'*24:return None
 return '0x'+x[-40:].lower()
def words(x,n):
 if not isinstance(x,str) or not x.startswith('0x') or len(x)!=2+64*n:return None
 try:return [int(x[2+i*64:2+(i+1)*64],16) for i in range(n)]
 except:return None
def event_parse(log):
 topics=log.get('topics') or []; t=str(topics[0]).lower() if topics else ''
 for k,v in TOP.items():
  if t==v:
   return k,topics
 return None,topics
def event_identity(log):
 return (str(log.get('transactionHash','')).lower(),num(log.get('blockNumber')),num(log.get('transactionIndex')),num(log.get('logIndex')))
def valid_identity(x):
 tx,bn,bh,ti,li=(x.get('transactionHash'),num(x.get('blockNumber')),x.get('blockHash'),num(x.get('transactionIndex')),num(x.get('logIndex')))
 return bool(isinstance(tx,str) and WORD.fullmatch(tx) and isinstance(bh,str) and WORD.fullmatch(bh) and bn is not None and bn>=0 and ti is not None and ti>=0 and li is not None and li>=0 and isinstance(x.get('address'),str) and ADDR.fullmatch(x['address']))
def log_payload(x):
 return (str(x.get('address','')).lower(),tuple(str(t).lower() for t in x.get('topics',[])),str(x.get('data','')).lower(),event_identity(x),str(x.get('blockHash','')).lower(),x.get('removed') is True)
def decode(k,topics,data):
 if k=='v2_pair_created':
  if len(topics)!=3 or not addrtopic(topics[1]) or not addrtopic(topics[2]):return None
  w=words(data,2)
  if not w or w[0]>>160:return None
  return {'token0':addrtopic(topics[1]),'token1':addrtopic(topics[2]),'pool':'0x'+format(w[0],'040x'),'ordinal':w[1]}
 if k=='v3_pool_created':
  if len(topics)!=4 or not addrtopic(topics[1]) or not addrtopic(topics[2]) or not WORD.fullmatch(topics[3]) or int(topics[3],16)>=1<<24:return None
  w=words(data,2)
  if not w or w[1]>>160:return None
  tick=w[0]-(1<<256) if w[0]>>255 else w[0]
  if not -(1<<23)<=tick<(1<<23) or (w[0]>>24 not in (0,(1<<232)-1)):return None
  return {'token0':addrtopic(topics[1]),'token1':addrtopic(topics[2]),'fee':int(topics[3],16),'tick_spacing':tick,'pool':'0x'+format(w[1],'040x')}
 if k=='v3_initialize':
  w=words(data,2)
  if len(topics)!=1 or not w or w[0]>=1<<160:return None
  tick=w[1]-(1<<256) if w[1]>>255 else w[1]
  if not -(1<<23)<=tick<(1<<23):return None
  return {'sqrtPriceX96':str(w[0]),'tick':tick,'raw_price_token1_per_token0_numerator':str(w[0]*w[0]),'raw_price_token1_per_token0_denominator':str(1<<192)}
 if k=='v4_initialize':
  if len(topics)!=4 or not WORD.fullmatch(topics[1]) or not addrtopic(topics[2]) or not addrtopic(topics[3]):return None
  w=words(data,5)
  if not w or w[0]>=1<<24 or w[2]>>160 or w[3]>=1<<160:return None
  spacing=w[1]-(1<<256) if w[1]>>255 else w[1]; tick=w[4]-(1<<256) if w[4]>>255 else w[4]
  if not -(1<<23)<=spacing<(1<<23) or not -(1<<23)<=tick<(1<<23) or (w[1]>>24 not in (0,(1<<232)-1)) or (w[4]>>24 not in (0,(1<<232)-1)):return None
  return {'pool_id':topics[1].lower(),'currency0':addrtopic(topics[2]),'currency1':addrtopic(topics[3]),'fee':w[0],'tick_spacing':spacing,'hook':'0x'+format(w[2],'040x'),'sqrtPriceX96':str(w[3]),'tick':tick}
 if k=='v2_mint':
  if len(topics)!=2 or not addrtopic(topics[1]) or not words(data,2):return None
  return {}
 if k=='v2_sync':
  if len(topics)!=1:return None
  w=words(data,2)
  if not w or any(x>=1<<112 for x in w):return None
  return {'reserve0_raw':str(w[0]),'reserve1_raw':str(w[1])}
 if k=='v3_mint':
  if len(topics)!=4 or any(not WORD.fullmatch(x) for x in topics[1:]) or not words(data,3):return None
  return {'owner':addrtopic(topics[1])}
 if k=='v2_swap':
  if len(topics)!=3 or not addrtopic(topics[1]) or not addrtopic(topics[2]) or not words(data,4):return None
  return {'from':addrtopic(topics[1]),'to':addrtopic(topics[2]),'amount0_in':str(words(data,4)[0]),'amount1_in':str(words(data,4)[1]),'amount0_out':str(words(data,4)[2]),'amount1_out':str(words(data,4)[3])}
 if k=='v3_swap':
  if len(topics)!=3 or not addrtopic(topics[1]) or not addrtopic(topics[2]):return None
  w=words(data,5)
  if not w or w[2]>=1<<160 or w[3]>=1<<128:return None
  a=[x-(1<<256) if x>>255 else x for x in w[:2]]; tick=w[4]-(1<<256) if w[4]>>255 else w[4]
  if not -(1<<23)<=tick<(1<<23):return None
  return {'from':addrtopic(topics[1]),'to':addrtopic(topics[2]),'amount0':str(a[0]),'amount1':str(a[1]),'sqrtPriceX96':str(w[2])}
 if k=='v4_swap':
  if len(topics)!=3 or not WORD.fullmatch(topics[1]) or not addrtopic(topics[2]):return None
  w=words(data,6)
  if not w or w[2]>=1<<160 or w[3]>=1<<128 or w[5]>=1<<24:return None
  return {'pool_id':topics[1].lower(),'from':addrtopic(topics[2]),'amount0':str(w[0]-(1<<256) if w[0]>>255 else w[0]),'amount1':str(w[1]-(1<<256) if w[1]>>255 else w[1]),'sqrtPriceX96':str(w[2])}
 return None

def load_observations(paths):
 logs=[]; batches=[]; rpc_counts=Counter(); source_rows={}
 for p in paths:
  with open(p,encoding='utf8') as f:
   for ln,line in enumerate(f,1):
    try: rec=json.loads(line); key,val=rec[0],rec[1]
    except Exception:continue
    if isinstance(val,dict) and isinstance(val.get('transactionHash'),str):
     source_rows.setdefault(val['transactionHash'].lower(),[]).append({'path':str(p.resolve()),'line':ln,'sha256':hashlib.sha256(line.encode()).hexdigest()})
     for item in val.get('logs',[]) if isinstance(val.get('logs'),list) else []:
      item_tx=item.get('transactionHash',val['transactionHash']) if isinstance(item,dict) else None
      if isinstance(item_tx,str):source_rows.setdefault(item_tx.lower(),[]).append({'path':str(p.resolve()),'line':ln,'sha256':hashlib.sha256(line.encode()).hexdigest(),'payload':log_payload(item)})
    if isinstance(val,list):
     for item in val:
      if isinstance(item,dict) and isinstance(item.get('transactionHash'),str):
       source_rows.setdefault(item['transactionHash'].lower(),[]).append({'path':str(p.resolve()),'line':ln,'sha256':hashlib.sha256(line.encode()).hexdigest()})
       for lg in item.get('logs',[]) if isinstance(item.get('logs'),list) else []:
        if isinstance(lg,dict) and isinstance(lg.get('transactionHash'),str):source_rows.setdefault(lg['transactionHash'].lower(),[]).append({'path':str(p.resolve()),'line':ln,'sha256':hashlib.sha256(line.encode()).hexdigest(),'payload':log_payload(lg)})
    method=key.split('[')[0].split('(')[0]; rpc_counts[method]+=1
    if method!='eth_getLogs':continue
    ok=isinstance(val,list)
    batches.append({'path':str(p),'line':ln,'key':key,'ok':ok,'count':len(val) if ok else None,'error':None if ok else str(val)[:240]})
    if ok:
     for x in val:
      if isinstance(x,dict): logs.append((x,str(p),ln))
 return logs,batches,rpc_counts,source_rows

def direction(e,creation):
 d=e['data']; c=creation.get('data',{}) if creation else {}
 if e['kind']=='v3_swap':
  a,b=int(d['amount0']),int(d['amount1'])
  if a>0 and b<0:return c.get('token0','UNKNOWN')+'->'+c.get('token1','UNKNOWN')
  if a<0 and b>0:return c.get('token1','UNKNOWN')+'->'+c.get('token0','UNKNOWN')
 if e['kind']=='v2_swap':
  a,b,c0,d0=map(int,(d['amount0_in'],d['amount1_in'],d['amount0_out'],d['amount1_out']))
  if a>0 and d0>0 and b==0 and c0==0:return c.get('token0','UNKNOWN')+'->'+c.get('token1','UNKNOWN')
  if b>0 and c0>0 and a==0 and d0==0:return c.get('token1','UNKNOWN')+'->'+c.get('token0','UNKNOWN')
 return None

def run(paths=(REVENUE,TACTICS), registry=REGISTRY):
 inp=[Path(x) for x in paths]
 if tuple(map(str,inp))==(str(REVENUE),str(TACTICS)):
  for p in inp+[Path(registry)]:
   expected=EXPECTED_INPUT_SHA[str(p)]
   actual=sha(p)
   if actual!=expected: raise ValueError('fixed input SHA mismatch: '+str(p))
 audit=r045i.load_receipts_from_rpc_cache([str(x) for x in inp]); recs={**audit['successful_receipts'],**audit['failed_receipts'],**audit['missing_receipts']}
 raw,batches,rpc_counts,source_rows=load_observations(inp)
 # Strict receipt/log identity join; eth_getLogs can only corroborate an identical receipt log.
 receipt_logs=[]; excluded=Counter(); receipt_log_keys=set(); receipt_identity={}
 for tx,r in recs.items():
  if tx in audit['conflict_hashes']:excluded['receipt_conflict']+=1;continue
  if not valid_identity({**r,'address':'0x'+'0'*40,'logIndex':0}) or str(r.get('transactionHash','')).lower()!=tx:
   excluded['receipt_identity_invalid']+=1;continue
  receipt_identity[tx]=(num(r.get('blockNumber')),str(r.get('blockHash','')).lower(),num(r.get('transactionIndex')))
  for log in r.get('logs') or []:
   if not isinstance(log,dict) or not valid_identity(log): excluded['receipt_log_identity_invalid']+=1;continue
   if (str(log['transactionHash']).lower(),num(log['blockNumber']),str(log['blockHash']).lower(),num(log['transactionIndex']))!= (tx,*receipt_identity[tx]): excluded['receipt_log_identity_mismatch']+=1;continue
   if log.get('removed') is True: excluded['receipt_log_removed']+=1;continue
   receipt_logs.append((log,'receipt',None));receipt_log_keys.add(log_payload(log))
 # Completeness is reconstructed from raw block-receipt batches: exact positions, one block hash,
 # known receipt statuses and no duplicate/conflicting tx. Loader labels alone are not sufficient.
 complete_blocks=set(); batch_members={}; block_hashes=defaultdict(set); batch_conflicts=set(); batch_excluded=Counter(); receipt_sources={}; receipt_sources_by_id={}
 for p in inp:
  for ln,line in enumerate(open(p,encoding='utf8'),1):
   try:k,v=json.loads(line)[:2]
   except Exception:continue
   if not str(k).startswith('eth_getBlockReceipts') or not isinstance(v,list):continue
   m=re.search(r'eth_getBlockReceipts\[([^]]+)\]',str(k)); bn=num(m.group(1).strip('\"\'')) if m else None
   if bn is None:batch_excluded['invalid_block_key']+=1;continue
   if not v:batch_excluded['empty_batch']+=1;continue
   idx=[]; hashes=[]; ok=True; txs=[]
   for rr in v:
    for lg in rr.get('logs',[]) if isinstance(rr,dict) and isinstance(rr.get('logs'),list) else []:
     if isinstance(lg,dict) and isinstance(lg.get('transactionHash'),str):
      loc={'path':str(p.resolve()),'line':ln,'sha256':hashlib.sha256(line.encode()).hexdigest(),'payload':log_payload(lg)}
      receipt_sources[repr(log_payload(lg))]=loc
      receipt_sources_by_id[event_identity(lg)]=loc
      source_rows.setdefault(lg['transactionHash'].lower(),[]).append(loc)
    st=rr.get('status') if isinstance(rr,dict) else None; ri=num(rr.get('transactionIndex')) if isinstance(rr,dict) else None
    if st not in ('0x1',1,'1','0x0',0,'0') or not isinstance(rr.get('transactionHash'),str) or not WORD.fullmatch(rr['transactionHash']) or num(rr.get('blockNumber'))!=bn or not isinstance(rr.get('blockHash'),str) or not WORD.fullmatch(rr['blockHash']) or ri is None or ri<0:ok=False;continue
    idx.append(ri);hashes.append(rr['blockHash'].lower());txs.append(rr['transactionHash'].lower())
   if not ok:batch_excluded['unknown_or_malformed_receipt']+=1;continue
   if len(set(txs))!=len(txs) or len(set(idx))!=len(idx) or sorted(idx)!=list(range(len(v))) or len(set(hashes))!=1:
    batch_conflicts.add(bn);batch_excluded['index_hash_or_duplicate_conflict']+=1;continue
   if set(txs).intersection(audit['conflict_hashes']):batch_conflicts.add(bn);batch_excluded['loader_receipt_conflict']+=1;continue
   member=(tuple(sorted(zip(idx,txs))),tuple(sorted((ri,str(rr.get('status')) if isinstance(rr,dict) else '') for ri,rr in zip(idx,v))))
   if bn in batch_members and batch_members[bn]!=(member,hashes[0]):batch_conflicts.add(bn);batch_excluded['duplicate_batch_conflict']+=1
   batch_members[bn]=(member,hashes[0]);block_hashes[bn].add(hashes[0])
 for bn,(txs,bh) in batch_members.items():
  if bn not in batch_conflicts and block_hashes[bn]=={bh}:complete_blocks.add(bn)
 all_obs=raw+receipt_logs; uniq={}; conflicts=set()
 for log,src,line in all_obs:
  key=event_identity(log)
  if not valid_identity(log): excluded['observation_identity_invalid']+=1;continue
  if key[0] not in receipt_identity or receipt_identity[key[0]]!=(key[1],str(log.get('blockHash','')).lower(),key[2]): excluded['observation_receipt_identity_unmatched']+=1
  old=uniq.get(key)
  if old:
   if log_payload(old[0])!=log_payload(log): conflicts.add(key)
   elif src=='receipt': uniq[key]=(log,src,line)
  else:uniq[key]=(log,src,line)
 events=[]; rejected=Counter()
 for key,(log,src,line) in uniq.items():
  if key in conflicts: rejected['log_conflict']+=1;continue
  if log.get('removed') is True: rejected['removed_log']+=1;continue
  k,topics=event_parse(log)
  if not k:continue
  d=decode(k,topics,log.get('data',''))
  if d is None:rejected['malformed_'+k]+=1;continue
  exact=log_payload(log) in receipt_log_keys
  rr=recs.get(key[0]) if exact and key[0] not in audit['conflict_hashes'] else None
  events.append({'kind':k,'data':d,'log':log,'source':src,'source_line':line,'identity':key,'receipt':rr,'receipt_backed':bool(rr and rr.get('status') in ('0x1',1,'1')),'observation_class':'RECEIPT_SUCCESS' if rr and rr.get('status') in ('0x1',1,'1') else 'RECEIPT_FAILED' if rr and rr.get('status') in ('0x0',0,'0') else 'OBSERVATION_UNVERIFIED'})
 # Instance identity for V2/V3 is pool address; V4 is PoolId only when paired with singleton Initialize evidence.
 creations=[]; initializations=[]
 for e in events:
  if e['kind'] in ('v2_pair_created','v3_pool_created'):
   creations.append(e)
  elif e['kind']=='v3_initialize': pass  # no local primary ABI/source proves this signature; retain shape-only observation
  elif e['kind']=='v4_initialize': pass  # N-guided local shape only; not counted as protocol initialization
 events.sort(key=lambda e:(e['identity'][1],e['identity'][2],e['identity'][3],e['identity'][0]))
 bypool=defaultdict(list)
 for e in creations:bypool[e['data']['pool'].lower()].append(e)
 created={p:es[0] for p,es in bypool.items() if len({(e['identity'],json.dumps(e['data'],sort_keys=True)) for e in es})==1}
 creation_conflicts={p for p,es in bypool.items() if len({(e['identity'],json.dumps(e['data'],sort_keys=True)) for e in es})>1}
 # V2 pairs have no Initialize event; only a receipt-backed Sync after PairCreated is an observable initial reserve snapshot.
 for c in creations:
  if c['kind']!='v2_pair_created': continue
  pool=c['data']['pool'].lower()
  syncs=[e for e in events if e['kind']=='v2_sync' and str(e['log'].get('address','')).lower()==pool and e['identity'][1:]>=c['identity'][1:] and e['receipt_backed']]
  if syncs and pool not in creation_conflicts: initializations.append(syncs[0])
 lifecycle=[]
 for init in initializations:
  log=init['log']; addr=str(log.get('address','')).lower(); poolid=init['data'].get('pool_id')
  creation=created.get(addr)
  if not creation or creation.get('receipt_backed') is not True:continue
  # V4 initializer is manager-global and PoolId is retained as opaque identity.
  identity=poolid if poolid else addr
  if creation and creation['kind']=='v2_pair_created': identity=addr
  elif creation: identity=addr
  initpos=init['identity'][1:]
  status='UNKNOWN'
  if init['receipt'] is None: status='INIT_OBSERVATION_ONLY_NO_STRICT_RECEIPT'
  elif init['receipt'].get('status') not in ('0x1',1,'1'):status='INIT_RECEIPT_NOT_SUCCESS'
  elif creation and creation.get('receipt') and creation['receipt'].get('status') in ('0x1',1,'1'): status='CREATION_LINKED_INIT_RECEIPT_BACKED'
  elif creation: status='CREATION_OBSERVATION_ONLY_INIT_RECEIPT_BACKED'
  else:status='INIT_RECEIPT_BACKED_CREATION_UNKNOWN'
  related=[e for e in events if e['kind'] in ('v2_mint','v3_mint','v2_sync','v2_swap','v3_swap','v4_swap') and (str(e['log'].get('address','')).lower()==addr or (poolid and e['data'].get('pool_id')==poolid))]
  after=[e for e in related if e['identity'][1:] > initpos]
  swaps=[e for e in after if e['kind'] in ('v2_swap','v3_swap','v4_swap')]
  firstswap=next((e for e in swaps if e['receipt_backed']),None)
  initblock=initpos[0]
  # Only receipt-complete explicitly observed blocks prove continuity, no eth_getLogs batch implies completeness.
  blocks=sorted(complete_blocks)
  preceding=[b for b in blocks if b<=initblock]
  continuous=bool(preceding and preceding[-1]==initblock)
  first_status='UNKNOWN'
  if firstswap:
   first_status='FIRST_SUCCESSFUL_SWAP_AFTER_OBSERVED_SNAPSHOT_IN_PROVEN_WINDOW'
   if firstswap['identity'][1]==initblock and firstswap['identity'][2]==initpos[1]: first_status='SAME_TX_SEQUENCE_NOT_PUBLICLY_AHEAD'
   elif continuous and firstswap['identity'][1]>initblock:
    covered=set(range(initblock,firstswap['identity'][1]+1))
    if covered.issubset(complete_blocks):first_status='FIRST_SUCCESSFUL_SWAP_AFTER_OBSERVED_SNAPSHOT_IN_PROVEN_WINDOW'
   if firstswap['identity'][1]>initblock and not all(b in complete_blocks for b in range(initblock,firstswap['identity'][1]+1)):first_status='UNKNOWN'
  successful_window=[e for e in related if e['receipt_backed'] and initblock<=e['identity'][1]<=initblock+3]
  obs_window=[e for e in related if initblock<=e['identity'][1]<=initblock+3]
  block_window_complete=all(b in complete_blocks for b in range(initblock,initblock+4)) and not any(e['observation_class']=='OBSERVATION_UNVERIFIED' for e in obs_window)
  lifecycle.append({'identity':identity,'protocol_shape':'v2_sync_observed_reserves_snapshot','snapshot_semantics':'first_observed_reserves; V2 Sync is not protocol Initialize','event_identity_status':'PRIMARY_UNKNOWN/LOCAL_SHAPE','creation_conflict':str(addr) in creation_conflicts,'creation_success':bool(creation and creation['receipt_backed']),'snapshot_success':bool(init['receipt_backed']),'created':bool(creation),'creation_pos':list(creation['identity'][1:]) if creation else None,'snapshot_pos':list(initpos),'first_observed_reserves':init['data'],'creation_to_snapshot_shape':'creation_to_snapshot_shape','creation_to_snapshot_censored':not all(b in complete_blocks for b in range(creation['identity'][1],initblock+1)) if creation else True,'token_decimals':'UNKNOWN','first_observed_swap_pos':list(firstswap['identity'][1:]) if firstswap else None,'first_swap_status':first_status,'unknown_observed_swaps':[{'pos':list(e['identity'][1:]),'class':e['observation_class']} for e in swaps if not e['receipt_backed']],'snapshot_to_first_swap_block_span':(firstswap['identity'][1]-initblock if firstswap else None),'window_N_to_Nplus3_events':[{'kind':e['kind'],'pos':list(e['identity'][1:]),'receipt_status':e['observation_class']} for e in obs_window],'window_complete':block_window_complete,'window_transactions':len({e['identity'][0] for e in successful_window}) if block_window_complete else None,'window_observed_lower_bound_transactions':len({e['identity'][0] for e in successful_window}),'window_directional_swaps':sum(1 for e in successful_window if direction(e,creation) is not None) if block_window_complete else None,'window_direction_statuses':[{'pos':list(e['identity'][1:]),'direction':direction(e,creation) or 'UNKNOWN','receipt_status':e['observation_class']} for e in obs_window if e['kind'] in ('v2_swap','v3_swap','v4_swap')],'window_unique_participants':sorted({a for e in successful_window for a in (e['data'].get('from'),e['data'].get('to')) if isinstance(a,str)}) if block_window_complete else None,'economics':'UNKNOWN: cannot convert without balances, decimals, capital, tax, trace and valuation','same_tx_public_opportunity':False if first_status=='SAME_TX_SEQUENCE_NOT_PUBLICLY_AHEAD' else None})
 # confirmed counts derive only receipt-backed initialization and linked creation; current source provenance is shape only.
 qualifying=[x for x in lifecycle if x['created'] and x['creation_success'] and x['snapshot_success'] and not x['creation_conflict']]
 normal=[]
 for e in events:
  if e['kind'] in ('v2_swap','v3_swap') and e['receipt'] and e['receipt'].get('status') in ('0x1',1,'1'):
   normal.append(e)
   if len(normal)>=1: break
 def provenance(e):
  exact=log_payload(e['log']); loc=receipt_sources.get(repr(exact))
  byid=receipt_sources_by_id.get(e['identity'])
  if loc is None and byid and byid.get('payload')==exact:loc=byid
  if loc is None:loc=next((z for z in source_rows.get(e['identity'][0],[]) if z.get('payload')==exact),{})
  return {'kind':e['kind'],'transaction_hash':e['identity'][0],'block_number':e['identity'][1],'transaction_index':e['identity'][2],'log_index':e['identity'][3],'source_path':loc.get('path',e['source']),'source_line':loc.get('line',e['source_line']),'source_sha256':loc.get('sha256'),'receipt_backed':bool(e['receipt_backed']),'raw_address':e['log'].get('address'),'raw_topics':e['log'].get('topics'),'raw_data':e['log'].get('data')}
 real_candidates=[]
 raw_lifecycle_events=[e for e in events if e['kind']=='v3_initialize']+initializations
 raw_lifecycle_events=sorted(raw_lifecycle_events,key=lambda e:e['identity'][1:])
 for e in raw_lifecycle_events[:3]:
  item=provenance(e)
  item['event_evidence_status']='EVENT_SHAPE_ONLY' if e['kind']=='v3_initialize' else 'RECEIPT_BACKED_V2_CREATION_SYNC_CANDIDATE'
  emitter=str(e['log'].get('address','')).lower()
  linked=created.get(emitter)
  item['creation_event']=provenance(linked) if linked else None
  item['candidate_factory']=str(linked['log'].get('address','')).lower() if linked else None
  item['primary_factory_identity']='UNKNOWN'
  life=next((z for z in lifecycle if z['identity']==emitter),None)
  sp=life.get('first_observed_swap_pos') if life else None
  swap_event=next((z for z in events if z['kind'] in ('v2_swap','v3_swap','v4_swap') and sp==list(z['identity'][1:]) and z['receipt_backed']),None) if sp else None
  item['first_successful_swap_event']=provenance(swap_event) if swap_event else None
  real_candidates.append(item)
 n=len(qualifying); shape_n=sum(e['kind'] in ('v3_initialize','v4_initialize') for e in events)
 conclusion=('NO_RECEIPT_BACKED_CREATION_SNAPSHOT_SHAPE_FOUND; successful_n=0' if n==0 else ('RECEIPT_BACKED_CREATION_SNAPSHOT_SHAPE_PRESENT; DEGENERATE successful_n='+str(n)+' < 3' if n<3 else 'RECEIPT_BACKED_CREATION_SNAPSHOT_SHAPE_PRESENT; successful_n='+str(n)+' >= 3')+'; PRIMARY_UNKNOWN; economicUNKNOWN')
 return {'inputs':{str(x):sha(x) for x in inp},'registry':{'path':str(registry),'sha256':sha(registry) if Path(registry).exists() else None,'identity_use':'metadata only; not primary factory proof'},'loader':{'audit':audit['audit'],'excluded_conflict_transactions':len(audit['conflict_hashes'])},'eth_getLogs':{'batch_count':len(batches),'successful_batches':sum(x['ok'] for x in batches),'failed_batches':sum(not x['ok'] for x in batches),'observed_log_rows':len(raw),'counts_by_method':dict(rpc_counts)},'coverage':{'receipt_complete_blocks':len(complete_blocks),'min_complete_block':min(complete_blocks,default=None),'max_complete_block':max(complete_blocks,default=None),'strict_batch_conflict_blocks':len(batch_conflicts),'strict_batch_exclusions':dict(batch_excluded),'strict_identity_exclusions':dict(excluded),'event_observed_block_count':len(set(e['identity'][1] for e in events)),'receipt_complete_block_missing_between_min_max':sum(max(0,b-a-1) for a,b in zip(sorted(complete_blocks),sorted(complete_blocks)[1:])),'continuity_rule':'strict eth_getBlockReceipts batch with txIndex 0..n-1, one blockHash, known statuses, no tx conflicts; eth_getLogs cannot prove completeness'},'abi_evidence':{'layout_sources':[{'path':'config/topics.toml','sha256':sha(ROOT/'config/topics.toml'),'scope':'local event signature/origin annotations; not deployed-code proof'},{'path':'evidence/tools/rh_w1_pool_catalog.py','sha256':sha(ROOT/'evidence/tools/rh_w1_pool_catalog.py'),'scope':'local event signature layouts; not primary deployment proof'},{'path':'tools/r045i_settlement_analysis.py','sha256':sha(ROOT/'tools/r045i_settlement_analysis.py'),'scope':'runtime Keccak implementation and strict receipt loader'}],'primary_chain_id':'UNKNOWN: no cached eth_chainId response','v3_initialize':'EVENT_SHAPE_ONLY: no local primary ABI/source evidence found','v4_initialize':'EVENT_SHAPE_ONLY: N-guided local layout only','primary_factory_deployment':'UNKNOWN: no local deployment proof in accepted evidence'},'event_shapes':{k:{'signature':v,'topic0_runtime_keccak':TOP[k],'evidence':'local layout evidence only; deployed RH primary identity UNKNOWN'} for k,v in SPECS.items()},'events':dict(Counter(e['kind'] for e in events)),'v4_initialize_shape_only_count':sum(e['kind']=='v4_initialize' for e in events),'malformed':dict(rejected),'lifecycle':lifecycle,'candidate_count':len(qualifying),'candidate_degenerate':len(qualifying)<3,'overall_conclusion':conclusion,'conclusion_basis':{'receipt_backed_created_observed_snapshot_shapes':len(qualifying),'threshold':3,'factory_primary_deployment':'UNKNOWN','economic_result':'UNKNOWN'},'normal_swap_negative_examples':[provenance(e) for e in normal],'shape_only_observations':[dict(provenance(e),protocol_shape=e['kind'],decoded_layout=e['data'],classification='EVENT_SHAPE_ONLY') for e in events if e['kind'] in ('v3_initialize','v4_initialize')],'eth_getLogs_batches':batches,'raw3_candidates':real_candidates}

def write(out):
 out=Path(out);out.mkdir(parents=True,exist_ok=True); data=run()
 (out/'summary.json').write_text(json.dumps(data,indent=2,sort_keys=True)+'\n')
 fields=['identity','protocol_shape','created','creation_pos','snapshot_pos','first_observed_swap_pos','first_swap_status','snapshot_to_first_swap_block_span','window_complete','window_transactions','window_observed_lower_bound_transactions','window_directional_swaps','economics']
 with (out/'lifecycle.csv').open('w',newline='') as f:
  w=csv.DictWriter(f,fieldnames=fields);w.writeheader();w.writerows([{k:json.dumps(r[k]) if isinstance(r.get(k),(list,dict)) else r.get(k) for k in fields} for r in data['lifecycle']])
 (out/'raw3.json').write_text(json.dumps({'candidates':data['raw3_candidates'],'normal_swap_negative_examples':data['normal_swap_negative_examples']},indent=2)+'\n')
 (out/'shape_only_events.json').write_text(json.dumps(data['shape_only_observations'],indent=2)+'\n')
 with (out/'shape_only_events.csv').open('w',newline='') as f:
  fields=['protocol_shape','transaction_hash','block_number','transaction_index','log_index','source_path','source_line','source_sha256','raw_address','raw_topics','raw_data','decoded_layout','classification'];w=csv.DictWriter(f,fieldnames=fields);w.writeheader()
  for x in data['shape_only_observations']: w.writerow({k:json.dumps(x[k]) if isinstance(x.get(k),(list,dict)) else x.get(k) for k in fields})
 with (out/'raw3.csv').open('w',newline='') as f:
  fields=['rank','record_type','identity','protocol_shape','snapshot_pos','first_observed_swap_pos','first_swap_status','tx_hash','block_number','tx_index','log_index','source_path','source_line','source_sha256','raw_topics','raw_data','provenance']
  w=csv.DictWriter(f,fieldnames=fields);w.writeheader()
  for n,x in enumerate(data['raw3_candidates'],1):
   life=next((z for z in data['lifecycle'] if z['identity']==x.get('raw_address')),None)
   w.writerow({'rank':n,'record_type':x['event_evidence_status'],'identity':x.get('raw_address'),'protocol_shape':x.get('kind'),'snapshot_pos':[x.get('block_number'),x.get('transaction_index'),x.get('log_index')],'first_observed_swap_pos':life.get('first_observed_swap_pos') if life else None,'first_swap_status':life.get('first_swap_status') if life else x['event_evidence_status'],'tx_hash':x.get('transaction_hash'),'block_number':x.get('block_number'),'tx_index':x.get('transaction_index'),'log_index':x.get('log_index'),'source_path':x.get('source_path'),'source_line':x.get('source_line'),'source_sha256':x.get('source_sha256'),'raw_topics':json.dumps(x.get('raw_topics')),'raw_data':x.get('raw_data'),'provenance':'raw3.json includes linked creation, snapshot and swap source coordinates'})
  for x in data['normal_swap_negative_examples']:
   w.writerow({'rank':'NEG','record_type':'ordinary_swap_negative_not_initialization','identity':x['raw_address'],'protocol_shape':x['kind'],'tx_hash':x['transaction_hash'],'block_number':x['block_number'],'tx_index':x['transaction_index'],'log_index':x['log_index'],'source_path':x['source_path'],'source_line':x['source_line'],'source_sha256':x['source_sha256'],'raw_topics':json.dumps(x['raw_topics']),'raw_data':x['raw_data'],'provenance':'receipt-backed normal Swap with no linked creation/initialization'})
 with (out/'raw3_provenance.csv').open('w',newline='') as f:
  fields=['record_type','tx_hash','block_number','tx_index','log_index','source_path','source_line','source_sha256','raw_address','raw_topics','raw_data','event_evidence_status']
  w=csv.DictWriter(f,fieldnames=fields);w.writeheader()
  for x in data['raw3_candidates']+data['normal_swap_negative_examples']:
   row={'record_type':'candidate' if 'event_evidence_status' in x else 'normal_swap_negative_not_initialization'}
   for k in fields:
    if k in x: row[k]=json.dumps(x[k]) if isinstance(x[k],(list,dict)) else x[k]
   w.writerow(row)
 audit={k:v for k,v in data['loader']['audit'].items() if k!='complete_block_numbers'}
 print(json.dumps({'conclusion':data['overall_conclusion'],'candidate_count':data['candidate_count'],'event_counts':data['events'],'receipt_audit':audit,'logs':data['eth_getLogs']},sort_keys=True))
 return data
if __name__=='__main__':
 p=argparse.ArgumentParser();p.add_argument('--out',default=str(ROOT/'out/r045p/data'));a=p.parse_args();write(a.out)
