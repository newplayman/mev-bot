#!/usr/bin/env python3
"""Offline, SHA-pinned R045m execution-address transfer-log audit."""
import argparse, csv, hashlib, json, os, sys
from collections import defaultdict, Counter
sys.path.insert(0, os.path.dirname(__file__))
import r045i_settlement_analysis as strict

BASE='/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts'
CACHE=[BASE+'/analysis/fleet_revenue_20261004/rpc_cache.jsonl',BASE+'/analysis/fleet_tactics_20261004/rpc_cache.jsonl']
REGISTRY=BASE+'/analysis/fleet_revenue_20261004/tools/registry_compact.json'
INPUT_DEFAULT='out/r045l/data-final-20261011/candidates_ge4.csv'
PINS={INPUT_DEFAULT:'29412b8d0972d5646785a7eb06a6ded7eff4d547c109f75a7f205337b4e41a7f',
 CACHE[0]:'7f4bc40952e2e5bbb400b58cf454be9b6886f273ccfcb80bb07f6871ca346653',
 CACHE[1]:'5c4882897ff3553c28724d1f1bfb1cd7b9ab4b3a7ea56429553899521f72e47a',
 REGISTRY:'772a97e347d641d4b8f259139c94c6bcb955666f6f353bc8d5928968758a0fab'}
SWAPS={strict.TOPIC_V2_SWAP,strict.TOPIC_V3_SWAP,strict.TOPIC_V4_SWAP}

def sha(path):
 h=hashlib.sha256()
 with open(path,'rb') as f:
  for b in iter(lambda:f.read(1<<20),b''): h.update(b)
 return h.hexdigest()
def verify_pins(expected):
 actual={p:sha(p) for p in expected}
 bad={p:{'expected':expected[p],'actual':actual[p]} for p in expected if actual[p]!=expected[p]}
 if bad: raise RuntimeError('FAIL_CLOSED_SHA_MISMATCH '+json.dumps(bad,sort_keys=True))
 return actual
def read_source_line(path, line_no):
 if not isinstance(line_no,int) or line_no<1: raise ValueError('invalid source line')
 with open(path,'rb') as f:
  for n,line in enumerate(f,1):
   if n==line_no:return line
 raise ValueError('source line missing')
def verify_candidate_provenance(candidates):
 audit=[]
 for c in candidates:
  refs=json.loads(c['source_rows'])
  for ref in refs:
   raw=read_source_line(ref['source'],int(ref['line'])); actual=hashlib.sha256(raw).hexdigest(); ok=actual==ref['sha256']
   audit.append({'path':ref['source'],'line':int(ref['line']),'expected_sha256':ref['sha256'],'actual_sha256':actual,'verified':ok})
 if not audit or any(not x['verified'] for x in audit): raise RuntimeError('FAIL_CLOSED_CANDIDATE_PROVENANCE '+json.dumps(audit,sort_keys=True))
 return audit

def load_cache(paths=CACHE): return strict.load_receipts_from_rpc_cache(paths)
def load_transactions(paths=CACHE):
 found={}; conflicts=set()
 for path in paths:
  with open(path,encoding='utf-8') as f:
   for line in f:
    try:k,v=json.loads(line)
    except Exception:continue
    method=str(k).split('[',1)[0].split('(',1)[0]
    txs=v.get('transactions',[]) if isinstance(v,dict) and isinstance(v.get('transactions'),list) else ([v] if method=='eth_getTransactionByHash' else [])
    if method not in ('eth_getTransactionByHash','eth_getBlockByNumber'):continue
    for tx in txs:
     if not isinstance(tx,dict) or not isinstance(tx.get('hash'),str):continue
     h=tx['hash'].lower()
     if not all(k in tx for k in ('from','to','value','blockNumber','blockHash','transactionIndex')):continue
     if h in found and found[h]!=tx:conflicts.add(h)
     else:found[h]=tx
 for h in conflicts:found.pop(h,None)
 return found,conflicts

def as_int(v):
 if isinstance(v,bool):raise ValueError('bool is not integer')
 if isinstance(v,int):n=v
 elif isinstance(v,str):n=int(v,16) if v.startswith('0x') else int(v,10)
 else:raise ValueError('missing/non-numeric')
 if n<0:raise ValueError('negative')
 return n
def lower(v):return v.lower() if isinstance(v,str) else ''
def identity_ok(obj, h, bn, idx, bh):
 try:return lower(obj.get('transactionHash'))==h and as_int(obj.get('blockNumber'))==bn and lower(obj.get('blockHash'))==lower(bh) and as_int(obj.get('transactionIndex'))==idx
 except Exception:return False

def executor_flows(transfers, from_addr, to_addr):
 addrs=[from_addr.lower()] if from_addr.lower()==to_addr.lower() else [from_addr.lower(),to_addr.lower()]
 per={a:defaultdict(int) for a in addrs}; union=defaultdict(int); seen=set()
 for x in transfers:
  key=(x['token'].lower(),x['logIndex'],x['from'].lower(),x['to'].lower(),x['value'])
  if key in seen:continue
  seen.add(key);tok=x['token'].lower();src=x['from'].lower();dst=x['to'].lower()
  for a in addrs:
   if dst==a:per[a][tok]+=x['value']
   if src==a:per[a][tok]-=x['value']
  if dst in addrs:union[tok]+=x['value']
  if src in addrs:union[tok]-=x['value']
 return per,union

def analyze(candidates,data,transactions=None,tx_conflicts=None):
 transactions=transactions or {};tx_conflicts=tx_conflicts or set(); out=[]
 receipts={**data.get('successful_receipts',{}),**data.get('failed_receipts',{}),**data.get('missing_receipts',{})}
 for c in candidates:
  h=lower(c['tx_hash']);reason=[];r=receipts.get(h);row=None
  try:bn=as_int(c['block']);idx=as_int(c['tx_index']); f=lower(c['executor_from']);t=lower(c['executor_to'])
  except Exception:bn=idx=0;f=t='';reason.append('candidate_numeric_or_address_invalid')
  if h in data.get('conflict_hashes',set()):reason.append('receipt_conflict')
  if h in tx_conflicts:reason.append('full_transaction_conflict')
  if r is None:reason.append('receipt_missing')
  if r is not None:
   if lower(r.get('transactionHash'))!=h:reason.append('receipt_hash_mismatch')
   try:
    if as_int(r.get('blockNumber'))!=bn:reason.append('receipt_block_mismatch')
    if as_int(r.get('transactionIndex'))!=idx:reason.append('receipt_index_mismatch')
   except Exception:reason.append('receipt_block_or_index_unknown')
   if lower(r.get('from'))!=f or lower(r.get('to'))!=t:reason.append('receipt_executor_identity_mismatch')
   if str(r.get('status')) not in ('0x1','1',1):reason.append('receipt_failed_or_status_unknown')
   logs=r.get('logs')
   if not isinstance(logs,list):reason.append('logs_array_missing_or_malformed');logs=[]
   clean,conf,err=strict.sanitize_receipt_logs(logs)
   if conf:reason.append('log_identity_conflict:'+str(err))
   if not conf:
    relevant=[]
    for log in clean:
     topics=log.get('topics') if isinstance(log.get('topics'),list) else []
     topic=lower(topics[0]) if topics else ''
     if topic in SWAPS or topic==strict.TOPIC_TRANSFER:
      relevant.append(log)
      if log.get('removed') is True:reason.append('removed_log')
      if not identity_ok(log,h,bn,idx,r.get('blockHash')):reason.append('log_receipt_identity_unknown_or_mismatch')
   else:relevant=[]
   # A full receipt blockHash must be present and parse-independent exact string identity.
   if not r.get('blockHash'):reason.append('receipt_block_hash_missing')
   if not reason:
    swaps=[];tlogs=[]
    for log in relevant:
     topics=log.get('topics',[]);topic=lower(topics[0]) if topics else ''
     if topic in SWAPS:swaps.append(log)
     elif topic==strict.TOPIC_TRANSFER:
      parsed,err=strict.parse_transfer(log)
      if err:reason.append('malformed_transfer:'+str(err))
      elif parsed:tlogs.append(parsed)
    try:expected=json.loads(c['raw_swap_logs'])
    except Exception:expected=[]
    byidx={lower(x.get('logIndex')):x for x in clean}
    def same_raw(a,b):
     return lower(a.get('address'))==lower(b.get('address')) and lower(a.get('logIndex'))==lower(b.get('logIndex')) and lower(a.get('transactionHash'))==lower(b.get('transactionHash')) and lower(a.get('blockNumber'))==lower(b.get('blockNumber')) and lower(a.get('blockHash'))==lower(b.get('blockHash')) and lower(a.get('transactionIndex'))==lower(b.get('transactionIndex')) and [lower(z) for z in a.get('topics',[])]==[lower(z) for z in b.get('topics',[])] and lower(a.get('data'))==lower(b.get('data'))
    if len(expected)!=4 or any(not byidx.get(lower(x.get('logIndex'))) or not same_raw(byidx[lower(x.get('logIndex'))],x) for x in expected):reason.append('swap_candidate_identity_mismatch')
    if len(swaps)!=4:reason.append('swap_count_changed:'+str(len(swaps)))
    if reason:tlogs=[]
   if not reason:
    per,union=executor_flows(tlogs,f,t)
    try:
     gu=as_int(r.get('gasUsed'));gp=as_int(r.get('effectiveGasPrice'));gas=str(gu*gp)
    except Exception:gas='UNKNOWN';reason.append('gas_fields_missing_or_invalid')
    tx=transactions.get(h);value='UNKNOWN'
    try:
     txbn=as_int(tx['blockNumber']);txidx=as_int(tx['transactionIndex']);txvalue=as_int(tx['value'])
     if lower(tx.get('hash'))==h and lower(tx.get('from'))==f and lower(tx.get('to'))==t and txbn==bn and txidx==idx and lower(tx.get('blockHash'))==lower(r.get('blockHash')):value=str(txvalue)
    except Exception:pass
    if value=='UNKNOWN':reason.append('complete_transaction_value_or_blockhash_unavailable')
    status='OBSERVED_LOG_SURPLUS' if any(v>0 for v in union.values()) else ('OBSERVED_LOG_OUTFLOW' if any(v<0 for v in union.values()) else ('OBSERVED_LOG_NONPOSITIVE' if union else 'ATTRIBUTION_UNKNOWN'))
    route=[lower(z) for z in c['token_sequence'].split('|')];primary=route[0] if route else ''
    primary_in=any(x['token'].lower()==primary and x['to'].lower() in (f,t) and x['from'].lower() not in (f,t) for x in tlogs)
    primary_out=any(x['token'].lower()==primary and x['from'].lower() in (f,t) and x['to'].lower() not in (f,t) for x in tlogs)
    asset_coverage={x['token'].lower() for x in tlogs}
    assets_known=bool(asset_coverage) and all(tok in asset_coverage for tok in set(route))
    attributable=bool(f and t and (primary_in or primary_out))
    other_zero=bool(union) and all(v==0 for tok,v in union.items() if tok!=primary)
    shape='LOG_ONLY_SAME_TOKEN_ZERO_DUST' if len(route)>1 and primary==route[-1] and primary_in and primary_out and attributable and assets_known and other_zero else ('ATTRIBUTION_UNKNOWN' if not attributable else 'NOT_ESTABLISHED')
    poolset=set(c['pool_sequence'].lower().split('|'));involved=sorted({x['token'].lower() for x in tlogs if x['from'].lower() in poolset or x['to'].lower() in poolset})
    row=dict(tx_hash=h,block=bn,transaction_index=idx,from_address=f,to_address=t,receipt_status=r.get('status'),flow_from=json.dumps({k:str(v) for k,v in per[f].items()},sort_keys=True),flow_to=json.dumps({k:str(v) for k,v in (per[t] if t!=f else {}).items()},sort_keys=True),flow_union=json.dumps({k:str(v) for k,v in union.items()},sort_keys=True),swap_tokens=json.dumps(involved),transfer_tokens=len(asset_coverage),gas_native_wei=gas,tx_value=value,trace='UNKNOWN',cycle_shape=shape,balance_proof='UNKNOWN',economic_profit='UNKNOWN',economic_missing_proof='balance_state_and_trace_unavailable',log_status=status,unknown_reasons=';'.join(dict.fromkeys(reason)) or 'balance_state_and_trace_unavailable;asset_prices_unavailable')
  if row is None:row=dict(tx_hash=h,block=bn,transaction_index=idx,from_address=f,to_address=t,receipt_status=r.get('status') if r else 'UNKNOWN',flow_from='UNKNOWN',flow_to='UNKNOWN',flow_union='UNKNOWN',swap_tokens='UNKNOWN',transfer_tokens='UNKNOWN',gas_native_wei='UNKNOWN',tx_value='UNKNOWN',trace='UNKNOWN',cycle_shape='UNKNOWN',balance_proof='UNKNOWN',economic_profit='UNKNOWN',economic_missing_proof='receipt_or_identity_validation_failed',log_status='UNKNOWN',unknown_reasons=';'.join(dict.fromkeys(reason)))
  out.append(row)
 return out

def analyze_and_write(input_path,out_dir,cache_paths=CACHE,registry_path=REGISTRY,pins=None):
 pins=PINS if pins is None else pins
 actual=verify_pins(pins)
 with open(input_path,encoding='utf-8') as f:candidates=list(csv.DictReader(f))
 provenance=verify_candidate_provenance(candidates)
 data=load_cache(cache_paths);txs,txconf=load_transactions(cache_paths)
 results=analyze(candidates,data,txs,txconf)
 os.makedirs(out_dir,exist_ok=True)
 with open(out_dir+'/per_tx.csv','w',newline='',encoding='utf-8') as f:
  w=csv.DictWriter(f,fieldnames=list(results[0]));w.writeheader();w.writerows(results)
 counts=Counter(x['log_status'] for x in results);totals=defaultdict(lambda:defaultdict(int))
 for x in results:
  try:
   for tok,v in json.loads(x['flow_union']).items():totals[tok][x['log_status']]+=int(v)
  except Exception:pass
 with open(out_dir+'/source_hash_audit.json','w') as f:json.dump(provenance,f,indent=2)
 shape_counts=dict(Counter(x['cycle_shape'] for x in results)); degenerate_bins={k:v for k,v in {**counts,**{'cycle_shape:'+k:n for k,n in shape_counts.items()}}.items() if v<3}
 economic_verified=sum(x['economic_profit']=='VERIFIED_PROFIT' for x in results)
 proof_missing=sum(x['economic_missing_proof']!='' for x in results)
 classifier_scope=('UNASSESSED: '+str(proof_missing)+' rows lack balance-state/trace proof; no economic sign classification' if economic_verified==0 and proof_missing==len(results) else 'EVIDENCE_CLASSIFIED: '+str(economic_verified)+' verified rows')
 summary={'candidate_count':len(candidates),'result_count':len(results),'status_counts':dict(counts),'cycle_shape_counts':shape_counts,'degenerate_bins_excluded':degenerate_bins,'token_raw_unit_flow_by_status':{k:dict(v) for k,v in totals.items()},'economic_verified_count':economic_verified,'economic_classifier_scope':classifier_scope,'denominator_status':'DEGENERATE' if len(results)<3 else 'ELIGIBLE','per_bin_minimum_n':3,'dust_rule':'exact zero only; no decimals/prices evidence','receipt_audit':data['audit'],'input_sha256':sha(input_path),'source_sha256':actual,'provenance_rows':len(provenance),'provenance_verified':len(provenance),'code_sha256':sha(__file__),'test_sha256':sha('tests/test_r045m_fourhop_cashflow.py')}
 with open(out_dir+'/summary.json','w') as f:json.dump(summary,f,indent=2)
 return summary

def run(input_path=INPUT_DEFAULT,out_dir='out/r045m/repair-20261011',cache_paths=CACHE,registry_path=REGISTRY,pins=None):
 summary=analyze_and_write(input_path,out_dir,cache_paths,registry_path,pins)
 print(json.dumps(summary,sort_keys=True));return summary

def main():
 ap=argparse.ArgumentParser();ap.add_argument('--input',default=INPUT_DEFAULT);ap.add_argument('--out',default='out/r045m/repair-20261011');a=ap.parse_args();run(a.input,a.out)
if __name__=='__main__':main()
