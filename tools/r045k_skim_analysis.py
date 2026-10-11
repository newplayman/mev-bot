#!/usr/bin/env python3
"""Offline, evidence-bounded audit for V2 skim(address)/sync() cache visibility."""
from __future__ import annotations
import argparse, csv, hashlib, importlib.util, json, re
from collections import Counter, defaultdict
from pathlib import Path

BASE = Path('/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/analysis')
REV = BASE / 'fleet_revenue_20261004/rpc_cache.jsonl'
TACT = BASE / 'fleet_tactics_20261004/rpc_cache.jsonl'
REG = BASE / 'fleet_revenue_20261004/tools/registry_compact.json'
ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location('r045i', ROOT / 'tools/r045i_settlement_analysis.py')
_r = importlib.util.module_from_spec(_spec); _spec.loader.exec_module(_r)

def sha(path):
 h=hashlib.sha256()
 with open(path,'rb') as f:
  for b in iter(lambda:f.read(1<<20),b''): h.update(b)
 return h.hexdigest()

def selector(sig):
 try:
  from Crypto.Hash import keccak
  k=keccak.new(digest_bits=256); k.update(sig.encode()); return '0x'+k.hexdigest()[:8]
 except Exception as e: raise RuntimeError('runtime Keccak unavailable: '+str(e))

def decode_calldata(inp, skim_selector, sync_selector):
 """Return a shape only after exact selector/length/hex/address-padding checks."""
 if not isinstance(inp,str) or not inp.startswith('0x') or len(inp)<10: return None
 data=inp[10:]
 if inp[:10].lower()==skim_selector and len(data)==64 and re.fullmatch(r'[0-9a-fA-F]{64}',data) and data[:24]=='0'*24:
  return ('skim_shape','0x'+data[24:].lower())
 if inp[:10].lower()==sync_selector and data=='': return ('sync_shape','')
 return None

def run(outdir: Path, rev=REV, tact=TACT, reg=REG):
 outdir.mkdir(parents=True,exist_ok=True)
 input_shas={str(Path(rev)):sha(Path(rev)),str(Path(tact)):sha(Path(tact))}
 methods=Counter(); tx_objs={}; tx_conflicts=set(); tx_hashes=0; block_nums=set(); line_count=0; pool_transfers=[]; malformed=0; receipt_line_sha={}
 paths=[Path(rev),Path(tact)]
 for path in paths:
  with path.open(encoding='utf8') as f:
   for line in f:
    line_count+=1
    try: row=json.loads(line); key,val=row[0],row[1]
    except Exception: malformed+=1; continue
    method=str(key).split('[')[0].split('(')[0]; methods[method]+=1
    if method in ('eth_getBlockReceipts','eth_getTransactionReceipt') and isinstance(val,list):
     for rcrow in val:
      if isinstance(rcrow,dict) and rcrow.get('transactionHash'): receipt_line_sha[str(rcrow['transactionHash']).lower()]=(str(path),hashlib.sha256(line.encode()).hexdigest())
    elif method=='eth_getTransactionReceipt' and isinstance(val,dict) and val.get('transactionHash'):
     receipt_line_sha[str(val['transactionHash']).lower()]=(str(path),hashlib.sha256(line.encode()).hexdigest())
    if method=='eth_getBlockByNumber' and isinstance(val,dict):
     try: block_nums.add(int(val['number'],16))
     except Exception: pass
     txs=val.get('transactions',[])
     for tx in txs if isinstance(txs,list) else []:
      if isinstance(tx,dict) and tx.get('hash'):
       h=str(tx['hash']).lower(); serialized=json.dumps(tx,sort_keys=True)
       if h in tx_objs and json.dumps(tx_objs[h],sort_keys=True)!=serialized: tx_conflicts.add(h)
       elif h not in tx_conflicts: tx_objs[h]=tx
      elif isinstance(tx,str): tx_hashes+=1
 # reuse strict receipt loader and strict Transfer ABI parser
 receipts=_r.load_receipts_from_rpc_cache([str(x) for x in paths])
 registry=_r.load_registry(str(reg))
 strict_join=set()
 for h,tx in tx_objs.items():
  if h in tx_conflicts: continue
  rc=receipts['successful_receipts'].get(h)
  if not rc: continue
  try:
   same=(str(tx.get('hash','')).lower()==h and int(tx['blockNumber'],16)==int(rc['blockNumber'],16) and str(tx.get('blockHash','')).lower()==str(rc.get('blockHash','')).lower() and int(tx['transactionIndex'],16)==int(rc['transactionIndex'],16) and str(tx.get('from','')).lower()==str(rc.get('from','')).lower() and str(tx.get('to','')).lower()==str(rc.get('to','')).lower())
   if same: strict_join.add(h)
  except Exception: pass
 swap_topic=_r.get_keccak256('Swap(address,uint256,uint256,uint256,uint256,address)').lower()
 mint_topic=_r.get_keccak256('Mint(address,uint256,uint256)').lower(); burn_topic=_r.get_keccak256('Burn(address,uint256,uint256,address)').lower()
 selector_skim=selector('skim(address)'); selector_sync=selector('sync()')
 callshape=[]; classified=[]; gaps=[]; succ=receipts['successful_receipts']
 transfer_parse_errors=Counter(); ambiguous_pool_events=Counter(); missing_receipt_identity=Counter()
 for h,rc in succ.items():
  tx=tx_objs.get(h) if h in strict_join and h not in tx_conflicts else None
  logs=rc.get('logs',[])
  logs, log_conflict, _ = _r.sanitize_receipt_logs(logs if isinstance(logs,list) else [])
  if log_conflict: continue
  # Receipt-scope pool transfers do not require a full transaction object.
  parsed=[]
  for log in logs if isinstance(logs,list) else []:
   if not isinstance(log,dict) or log.get('removed') is True: continue
   try:
    if log.get('transactionHash') is not None and str(log['transactionHash']).lower()!=h: continue
    identity_conflict=False
    for lf,rf in [('blockNumber','blockNumber'),('transactionIndex','transactionIndex')]:
     if log.get(lf) is not None and rc.get(rf) is not None and int(log[lf],16)!=int(rc[rf],16): identity_conflict=True
     if log.get(lf) is None or rc.get(rf) is None: missing_receipt_identity[lf]+=1
    if identity_conflict: continue
    tr,err=_r.parse_transfer(log)
    if not err: parsed.append((log,tr))
    elif err!='topic0_mismatch_transfer': transfer_parse_errors[err]+=1
   except Exception: transfer_parse_errors['malformed_log_identity']+=1; continue
  pool_topics=defaultdict(set)
  for x in logs:
   if isinstance(x,dict) and isinstance(x.get('topics'),list) and x.get('topics'):
    addr=str(x.get('address') or '').lower(); topic=str(x['topics'][0]).lower()
    if addr in registry and (registry[addr].get('is_v2') or registry[addr].get('is_v3')): pool_topics[addr].add(topic)
  for log,tr in parsed:
   if tr['from'] in registry and tr['to']!=tr['from']:
    topics=pool_topics[tr['from']]
    has_ambiguous=bool(topics & {swap_topic,mint_topic,burn_topic,_r.TOPIC_V3_SWAP,_r.TOPIC_V3_MINT,_r.TOPIC_V3_BURN,_r.TOPIC_V3_FLASH}) or any(t not in {_r.TOPIC_TRANSFER,_r.TOPIC_V2_SYNC} for t in topics)
    if not has_ambiguous:
     meta=registry[tr['from']]
     src=receipt_line_sha.get(h,("UNKNOWN","UNKNOWN"))
     classified.append({'txhash':h,'block':rc.get('blockNumber','UNKNOWN'),'log_index':log.get('logIndex','UNKNOWN'),'tx_index':rc.get('transactionIndex','UNKNOWN'),'raw_tx_from':rc.get('from','UNKNOWN'),'raw_tx_to':rc.get('to','UNKNOWN'),'pool':tr['from'],'receiver':tr['to'],'token':tr['token'],'amount_raw':str(tr['value']),'raw_log_topics':json.dumps(log.get('topics')),'raw_log_data':log.get('data'),'event_class':'UNCLASSIFIED_POOL_TRANSFER','same_asset_as_pool_token':tr['token'] in (meta['token0'],meta['token1']),'tx_from':(tx or {}).get('from') or rc.get('from') or 'UNKNOWN','tx_to':(tx or {}).get('to') or rc.get('to') or 'UNKNOWN','receipt_source_path':src[0],'receipt_source_line_sha256':src[1],'source_sha256_revenue':input_shas[str(Path(rev))],'source_sha256_tactics':input_shas[str(Path(tact))]})
    else: ambiguous_pool_events['pool_transfer_with_swap_mint_burn_or_v3_topic']+=1
  if h not in strict_join or h in tx_conflicts: continue
  pool=str(rc.get('to') or '').lower()
  topics=[str((x.get('topics') or [''])[0]).lower() for x in logs if isinstance(x,dict)]
  if tx and isinstance(tx.get('input'),str):
   inp=tx['input']; decoded=decode_calldata(inp,selector_skim,selector_sync)
   if decoded and pool in registry and registry[pool].get('is_v2') and not any(t in topics for t in {_r.TOPIC_V3_SWAP,_r.TOPIC_V3_MINT,_r.TOPIC_V3_BURN,_r.TOPIC_V3_FLASH}):
    shape,receiver=decoded
    verified=False  # registry metadata cannot prove deployed primary ABI/interface ownership
    callshape.append({'txhash':h,'block':rc.get('blockNumber'),'tx_index':rc.get('transactionIndex'),'pool':pool,'receiver':receiver,'method':shape,'classification':'VERIFIED_V2' if verified else 'CALLDATA_SHAPE_ONLY','primary_abi_proof':'UNVERIFIED','tx_from':tx.get('from'),'tx_to':tx.get('to'),'value':tx.get('value'),'gasUsed':rc.get('gasUsed'),'effectiveGasPrice':rc.get('effectiveGasPrice')})
  elif any(str(x).lower().startswith('0x') for x in [rc.get('to')]):
   pass
 # cache coverage, block gaps among known full blocks
 blocks=sorted(block_nums); gaps_blocks=[f'{a+1}-{b-1}' if b-a>1 else str(a+1) for a,b in zip(blocks,blocks[1:]) if b-a>1]
 candidate_n=len(callshape); verified_n=sum(x['classification']=='VERIFIED_V2' for x in callshape)
 total_receipts=receipts['audit']['total_dedup_txs']; joined=len(strict_join)
 tx_fields={field:sum(field in t for t in tx_objs.values() if str(t.get('hash','')).lower() not in tx_conflicts) for field in ['input','from','to','value','blockNumber','blockHash','transactionIndex']}
 audit={'line_count':line_count,'malformed_lines':malformed,'methods':dict(methods),'source_coverage':{'fulltx_objects_unique':len(tx_objs),'fulltx_hash_only_items':tx_hashes,'fulltx_conflicting_hashes':len(tx_conflicts),'raw_receipts_dedup':total_receipts,'raw_receipts_success':len(succ),'raw_receipts_failed':len(receipts['failed_receipts']),'pool_tx_candidates':len({x['txhash'] for x in classified}),'pool_transfer_logs':len(classified)},'full_transaction_objects_unique':len(tx_objs),'transaction_hash_only_items':tx_hashes,'fulltx_field_counts':tx_fields,'fulltx_field_unknown_counts':{f:len(tx_objs)-n for f,n in tx_fields.items()},'successful_receipts':len(succ),'all_dedup_receipts':total_receipts,'fulltx_success_receipt_join':joined,'join_coverage_denominator_success_receipts':len(succ),'join_coverage':joined/len(succ) if succ else None,'full_block_count':len(blocks),'block_min':min(blocks) if blocks else None,'block_max':max(blocks) if blocks else None,'block_gaps':gaps_blocks,'receipt_blocks':receipts['audit']['complete_blocks_count'],'receipt_audit':receipts['audit'],'receipt_transfer_parse_errors':dict(transfer_parse_errors),'pool_event_ambiguities':dict(ambiguous_pool_events),'missing_receipt_identity_observations':dict(missing_receipt_identity),'pool_metadata_count':len(registry),'skim_selector':selector_skim,'sync_selector':selector_sync,'callshape_n':candidate_n,'verified_calls_n':verified_n,'distinct_pool_n':len({x['pool'] for x in callshape}),'distinct_receiver_n':len({x['receiver'] for x in callshape if x['receiver']}),'unclassified_pool_transfer_n':len(classified),'economic_n':0,'economic_status':'UNKNOWN','prestate_reachability':'UNKNOWN','internal_trace_status':'UNKNOWN'}
 tx_inputs=sum(isinstance(t.get('input'),str) for t in tx_objs.values())
 audit['fulltx_with_input']=tx_inputs
 conclusion=('NO_CALLDATA_COVERAGE' if tx_inputs==0 else ('OBSERVED_CALLSHAPE' if candidate_n else 'NO_MATCHING_CALLSHAPE_IN_JOINED_FULLTX'))
 status='DEGENERATE' if candidate_n<3 else 'EVIDENCE_REVIEW_REQUIRED'
 limitations=[]
 if audit['internal_trace_status']=='UNKNOWN': limitations.append('internal_trace=UNKNOWN')
 if audit['prestate_reachability']=='UNKNOWN': limitations.append('prestate_reachability=UNKNOWN')
 if audit['economic_status']=='UNKNOWN': limitations.append('economic_status=UNKNOWN; valuation_basis=missing')
 if verified_n==0: limitations.append(f'verified_calls_n={verified_n}; primary_abi_proof=missing')
 if classified: limitations.append(f'unclassified_pool_transfer_n={len(classified)}; balance_realization=unproven')
 summary={'conclusion':conclusion,'tier':status,'audit':audit,'limitations':limitations}
 for name,data in [('summary.json',summary),('coverage.json',audit),('gaps.json',{'block_gaps':gaps_blocks,'uncovered_success_receipts':len(succ)-joined,'missing_calldata_visibility':not bool(tx_objs)})]: (outdir/name).write_text(json.dumps(data,indent=2,sort_keys=True)+'\n')
 with (outdir/'call_candidates.csv').open('w',newline='') as f:
  w=csv.DictWriter(f,fieldnames=sorted({k for x in callshape for k in x}) or ['txhash'],lineterminator='\n'); w.writeheader(); w.writerows(callshape)
 with (outdir/'pool_transfers.csv').open('w',newline='') as f:
  w=csv.DictWriter(f,fieldnames=sorted({k for x in classified for k in x}) or ['txhash'],lineterminator='\n'); w.writeheader(); w.writerows(classified)
 manifest={'inputs':input_shas,'registry':{str(reg):sha(Path(reg))},'outputs':{},'command':'python3 tools/r045k_skim_analysis.py --out out/r045k/repair-data'}
 for p in sorted(outdir.iterdir()):
  if p.is_file() and p.name!='manifest.json': manifest['outputs'][p.name]=sha(p)
 (outdir/'manifest.json').write_text(json.dumps(manifest,indent=2,sort_keys=True)+'\n')
 return summary

def main():
 ap=argparse.ArgumentParser(); ap.add_argument('--out',default='out/r045k/data'); a=ap.parse_args(); print(json.dumps(run(Path(a.out)),indent=2,sort_keys=True))
if __name__=='__main__': main()
