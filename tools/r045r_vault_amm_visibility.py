#!/usr/bin/env python3
"""Offline, cache-backed candidate Vault event visibility audit (R045r)."""
from __future__ import annotations
import argparse, csv, hashlib, importlib.util, json, re
from collections import Counter
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
BASE=Path('/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/analysis')
REVENUE=BASE/'fleet_revenue_20261004/rpc_cache.jsonl'; TACTICS=BASE/'fleet_tactics_20261004/rpc_cache.jsonl'
REGISTRY=BASE/'fleet_revenue_20261004/tools/registry_compact.json'
EXPECTED={str(REVENUE):'7f4bc40952e2e5bbb400b58cf454be9b6886f273ccfcb80bb07f6871ca346653',str(TACTICS):'5c4882897ff3553c28724d1f1bfb1cd7b9ab4b3a7ea56429553899521f72e47a',str(REGISTRY):'772a97e347d641d4b8f259139c94c6bcb955666f6f353bc8d5928968758a0fab'}
KPATH=ROOT/'tools/onchain_research/evm_arb_census.py'
P_SUMMARY=ROOT/'out/r045p/repair-data/summary.json'; P_SUMMARY_SHA='f4a9a7f7f58bdc74da1847b6721bf38a2afecceb2ed1ccbd41bb52970bf1d7a3'
sp=importlib.util.spec_from_file_location('r045r_local_keccak',KPATH); km=importlib.util.module_from_spec(sp); sp.loader.exec_module(km)
def keccak(s): return '0x'+km.keccak256(s.encode()).hex()
SIG={'balancer_v2_swap':'Swap(bytes32,address,address,uint256,uint256)','balancer_pool_balance_changed':'PoolBalanceChanged(bytes32,address,address[],int256[],uint256[])'}
TOPICS={keccak(v):k for k,v in SIG.items()}
NORMAL={keccak(s) for s in ('Swap(address,uint256,uint256,uint256,uint256,address)','Swap(address,address,int256,int256,uint160,uint128,int24)','Swap(bytes32,address,int128,int128,uint160,uint128,int24,uint24)')}
WORD=re.compile(r'^0x[0-9a-fA-F]{64}$'); ADDR=re.compile(r'^0x[0-9a-fA-F]{40}$')
def sha(p): return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def num(v):
 try: return int(v,16) if isinstance(v,str) and v.lower().startswith('0x') else int(v)
 except (TypeError,ValueError): return None
def eid(x): return (str(x.get('transactionHash','')).lower(),num(x.get('blockNumber')),num(x.get('transactionIndex')),num(x.get('logIndex')))
def valid(x):
 tx,bn,ti,li=eid(x); bh=x.get('blockHash'); a=x.get('address')
 return bool(WORD.fullmatch(tx)) and bn is not None and bn>=0 and ti is not None and ti>=0 and li is not None and li>=0 and isinstance(bh,str) and bool(WORD.fullmatch(bh)) and isinstance(a,str) and bool(ADDR.fullmatch(a))
def payload(x): return (str(x.get('address','')).lower(),tuple(str(t).lower() for t in x.get('topics',[])),str(x.get('data','')).lower(),eid(x),str(x.get('blockHash','')).lower(),x.get('removed') is True)
def canonical_receipt(r):
 logs=r.get('logs')
 if not isinstance(logs,list): return None
 if not WORD.fullmatch(str(r.get('transactionHash','')).lower()) or not WORD.fullmatch(str(r.get('blockHash','')).lower()): return None
 if any(num(r.get(k)) is None for k in ('blockNumber','transactionIndex','gasUsed','effectiveGasPrice')): return None
 for endpoint in ('from','to'):
  if r.get(endpoint) is not None and (not isinstance(r[endpoint],str) or not ADDR.fullmatch(r[endpoint])): return None
 byid={}
 for lg in logs:
  if not isinstance(lg,dict) or not valid(lg) or lg.get('removed') is True or str(lg.get('transactionHash','')).lower()!=str(r.get('transactionHash','')).lower(): return None
  ident=eid(lg); pl=payload(lg)
  if ident in byid and byid[ident]!=pl: return None
  byid[ident]=pl
 status=r.get('status'); status='SUCCESS' if status in ('0x1',1,'1') else 'FAILED' if status in ('0x0',0,'0') else 'UNKNOWN:'+str(status)
 return (str(r.get('transactionHash','')).lower(),str(r.get('blockHash','')).lower(),num(r.get('blockNumber')),num(r.get('transactionIndex')),status,num(r.get('gasUsed')),num(r.get('effectiveGasPrice')),str(r.get('from','')).lower() if r.get('from') is not None else None,str(r.get('to','')).lower() if r.get('to') is not None else None,tuple(sorted(byid.items())))
def decode_swap(x):
 ts=x.get('topics'); d=x.get('data')
 if not isinstance(ts,list) or len(ts)!=4 or not all(isinstance(t,str) and WORD.fullmatch(t) for t in ts): return None
 if any(ts[i][2:26].lower()!='0'*24 for i in (2,3)): return None
 if not isinstance(d,str) or not re.fullmatch(r'0x[0-9a-fA-F]{128}',d): return None
 w0,w1=(int(d[2:66],16),int(d[66:],16))
 return {'pool_id':ts[1].lower(),'token_in':'0x'+ts[2][-40:].lower(),'token_out':'0x'+ts[3][-40:].lower(),'amount_in_raw':str(w0),'amount_out_raw':str(w1),'pool_key':str(x.get('address','')).lower()+':'+ts[1].lower()}
def load(paths):
 obs=[]; recs=[]; malformed=0
 for p in paths:
  with Path(p).open() as f:
   for n,line in enumerate(f,1):
    try: key,val=json.loads(line)
    except (ValueError,TypeError): malformed+=1; continue
    method=str(key).split('[',1)[0].split('(',1)[0]
    item=(val,str(Path(p).resolve()),n,hashlib.sha256(line.encode()).hexdigest())
    if method=='eth_getLogs' and isinstance(val,list): obs += [(x,*item[1:]) for x in val if isinstance(x,dict)]
    if method=='eth_getTransactionReceipt' and isinstance(val,dict): recs.append(item)
    if method=='eth_getBlockReceipts' and isinstance(val,list): recs += [(x,*item[1:]) for x in val if isinstance(x,dict)]
 return obs,recs,malformed
def run(paths=(REVENUE,TACTICS),registry=REGISTRY,check_sha=True):
 paths=list(map(Path,paths)); registry=Path(registry)
 if check_sha:
  for p in paths+[registry]:
   if str(p) in EXPECTED and sha(p)!=EXPECTED[str(p)]: raise ValueError('fixed input SHA mismatch: '+str(p))
 obs,recs,malformed=load(paths); receipts={}; receipt_logs={}; receipt_conflicts=set(); hash_records=Counter(); fingerprints={}; invalid_receipt_hashes=set()
 for rec,src,line,lsha in recs:
  tx=str(rec.get('transactionHash','')).lower(); st=rec.get('status'); hash_records[tx]+=1
  fp=canonical_receipt(rec)
  if not WORD.fullmatch(tx) or fp is None or st not in ('0x1',1,'1','0x0',0,'0'):
   invalid_receipt_hashes.add(tx); continue
  fingerprints.setdefault(tx,set()).add(fp)
  for lg in rec.get('logs',[]) if isinstance(rec.get('logs'),list) else []:
   if not isinstance(lg,dict) or not valid(lg) or lg.get('removed') is True or eid(lg)[0]!=tx: continue
   if num(lg.get('blockNumber'))!=num(rec.get('blockNumber')) or num(lg.get('transactionIndex'))!=num(rec.get('transactionIndex')) or str(lg.get('blockHash','')).lower()!=str(rec.get('blockHash','')).lower(): continue
   k=eid(lg); pl=payload(lg)
   if k in receipt_logs and receipt_logs[k]!=pl: receipt_conflicts.add(k)
   receipt_logs[k]=pl; receipts[pl]=(rec,src,line,lsha)
 # A receipt hash with nonidentical cache records is excluded even if one record succeeded.
 conflicted_hashes={h for h,fps in fingerprints.items() if len(fps)>1}|invalid_receipt_hashes
 conflicted_hashes |= {h for h,n in hash_records.items() if n>1 and h not in fingerprints}
 layers=[(x,s,l,h,'getLogs_observation') for x,s,l,h in obs]
 for rec,src,line,lsha in recs:
  layers += [(x,src,line,lsha,'receipt') for x in rec.get('logs',[]) if isinstance(x,dict)]
 topic_counts=Counter(); byid={}; conflicts=set(); removed=malformed_id=0; rejected=Counter()
 for x,src,line,lsha,layer in layers:
  ts=x.get('topics') if isinstance(x.get('topics'),list) else []; t0=str(ts[0]).lower() if ts else ''
  if t0 not in TOPICS: continue
  topic_counts[(layer,TOPICS[t0])]+=1
  if not valid(x): malformed_id+=1; rejected['malformed_identity']+=1; continue
  if x.get('removed') is True: removed+=1; rejected['removed']+=1; continue
  k=eid(x); pl=payload(x)
  if k in byid and payload(byid[k]['log'])!=pl: conflicts.add(k)
  else: byid.setdefault(k,{'log':x,'src':src,'line':line,'lsha':lsha})
 events=[]; dedup=0
 for k,item in sorted(byid.items(),key=lambda z:z[0]):
  x=item['log']
  if k in conflicts or k in receipt_conflicts or k[0] in conflicted_hashes: rejected['conflict_identity_or_receipt_hash']+=1; continue
  dedup+=1; kind=TOPICS[str(x['topics'][0]).lower()]
  if kind!='balancer_v2_swap':
   rejected['topic_shape_only_dynamic_event_not_decoded']+=1; continue
  d=decode_swap(x)
  if d is None: rejected['malformed_candidate_swap_shape']+=1; continue
  rec_info=receipts.get(payload(x)); rec=rec_info[0] if rec_info and eid(x)[0] not in conflicted_hashes else None
  backed=bool(rec and rec.get('status') in ('0x1',1,'1') and k[0] not in conflicted_hashes and k not in receipt_conflicts)
  events.append({'classification':'EVENT_SHAPE_ONLY','verification':'PRIMARY_UNKNOWN','kind':kind,'signature':SIG[kind],'emitter':str(x['address']).lower(),'pool_id':d['pool_id'],'pool_key':d['pool_key'],'token_in':d['token_in'],'token_out':d['token_out'],'amount_in_raw':d['amount_in_raw'],'amount_out_raw':d['amount_out_raw'],'transaction_hash':k[0],'block_number':k[1],'block_hash':str(x['blockHash']).lower(),'transaction_index':k[2],'log_index':k[3],'removed':False,'receipt_backed':backed,'receipt_status':'SUCCESS' if backed else ('FAILED' if rec else 'UNKNOWN_RECEIPT'),'tx_from':rec.get('from') if rec else None,'tx_to':rec.get('to') if rec else None,'gas_used_raw':str(num(rec.get('gasUsed'))) if rec and num(rec.get('gasUsed')) is not None else None,'native_gas_price_raw':str(num(rec.get('effectiveGasPrice'))) if rec and num(rec.get('effectiveGasPrice')) is not None else None,'cashflow_status':'UNKNOWN_NO_BALANCE_TRACE_COMPLETE_TRANSFERS_DECIMALS_OR_PRICES','official_deployment':'UNKNOWN','source_path':item['src'],'source_line':item['line'],'source_line_sha256':item['lsha'],'raw_topics':json.dumps(x.get('topics'),separators=(',',':')),'raw_data':x.get('data'),'raw_payload_sha256':hashlib.sha256(json.dumps(x,sort_keys=True,separators=(',',':')).encode()).hexdigest(),'receipt_source_path':rec_info[1] if backed else None,'receipt_source_line':rec_info[2] if backed else None,'receipt_source_line_sha256':rec_info[3] if backed else None})
 obs_n=sum(n for (l,_),n in topic_counts.items() if l=='getLogs_observation'); receipt_n=sum(n for (l,_),n in topic_counts.items() if l=='receipt'); backed_n=sum(e['receipt_backed'] for e in events)
 normal=[]
 for x,src,line,lsha in obs:
  ts=x.get('topics',[])
  if ts and str(ts[0]).lower() in NORMAL:
   k=eid(x); matched=receipts.get(payload(x)); rr=matched[0] if matched and k[0] not in conflicted_hashes else None
   normal.append({'classification':'NORMAL_SWAP_NEGATIVE_NOT_TARGET','transaction_hash':k[0],'block_number':k[1],'block_hash':str(x.get('blockHash','')).lower(),'transaction_index':k[2],'log_index':k[3],'emitter':str(x.get('address','')).lower(),'removed':x.get('removed') is True,'receipt_status':'SUCCESS' if rr and rr.get('status') in ('0x1',1,'1') else 'FAILED' if rr else 'OBSERVATION_ONLY','topic0':str(ts[0]).lower(),'source_path':src,'source_line':line,'source_line_sha256':lsha,'raw_topics':json.dumps(ts,separators=(',',':')),'raw_data':x.get('data')})
   if len(normal)==3: break
 # All decision text is assembled from measured gates so the label changes with input data.
 n=len(events); total=obs_n+receipt_n; degenerate=n<3
 primary_sources=[]; primary_unknown=not primary_sources
 target_state='NO_OBSERVATION_IN_CACHE' if total==0 else 'OBSERVED_IN_CACHE'
 aggregate_state='DEGENERATE_EXCLUDED' if degenerate else 'SAMPLE_THRESHOLD_MET'
 primary_state='PRIMARY_UNKNOWN' if primary_unknown else 'PRIMARY_EVIDENCE_PRESENT'
 cashflow_state='UNKNOWN' if not events or any(e['cashflow_status'].startswith('UNKNOWN') for e in events) else 'REQUIRES_ACCOUNTING_REVIEW'
 conclusion=f'target_state={target_state}; topic_rows={total}; decoded_candidate_rows={n}; aggregate_state={aggregate_state}; primary_state={primary_state}; cashflow_state={cashflow_state}'
 batch=P_SUMMARY; actual_sha=sha(batch) if batch.exists() else None; psummary_ok=actual_sha==P_SUMMARY_SHA
 cov={'full_chain_coverage':'UNKNOWN','coverage_interpretation':'cache and batch evidence only; gaps do not imply venue absence','receipt_batch_interval_evidence':{'source_path':str(batch.resolve()),'source_sha256':actual_sha,'expected_source_sha256':P_SUMMARY_SHA,'source_status':'VERIFIED_FIXED_SHA' if psummary_ok else 'UNKNOWN_MISSING_OR_SHA_MISMATCH','scope':'batch interval only'}}
 prior=json.loads(batch.read_text()) if psummary_ok else {}; pc=prior.get('coverage',{}); lo=pc.get('min_complete_block'); hi=pc.get('max_complete_block'); cnt=pc.get('receipt_complete_blocks'); span=hi-lo+1 if isinstance(lo,int) and isinstance(hi,int) and hi>=lo else None
 cov['receipt_batch_interval_evidence'].update({'complete_receipt_batch_blocks':cnt if psummary_ok else None,'min_complete_block':lo if psummary_ok else None,'max_complete_block':hi if psummary_ok else None,'interval_block_denominator':span if psummary_ok else None,'missing_blocks_between_complete_batches':pc.get('receipt_complete_block_missing_between_min_max') if psummary_ok else None,'observed_interval_batch_coverage_pct':round(cnt/span*100,6) if psummary_ok and isinstance(cnt,int) and span else None,'coverage_numeric_status':'OBSERVATION_ONLY' if psummary_ok else 'UNKNOWN'})
 summary={'inputs':{str(p.resolve()):sha(p) for p in paths},'registry':{'path':str(registry.resolve()),'sha256':sha(registry),'use':'context only; not deployment proof'},'keccak_source':{'path':str(KPATH.resolve()),'sha256':sha(KPATH),'runtime':True},'signature_catalogue_source':{'path':str(KPATH.resolve()),'sha256':sha(KPATH),'scope':'local census contains Swap signature string only; PoolBalanceChanged below is a candidate signature string with no identified primary source'},'catalogue':[{'signature':s,'topic0_runtime_keccak':keccak(s),'kind':k,'status':'EVENT_SHAPE_ONLY' if k.endswith('swap') else 'TOPIC_SHAPE_ONLY_DYNAMIC_LAYOUT_NOT_DECODED','source_status':'LOCAL_CENSUS_SIGNATURE_STRING' if k=='balancer_v2_swap' else 'PRIMARY_UNKNOWN_CANDIDATE_STRING_ONLY'} for k,s in SIG.items()],'counts':{'getLogs_topic_rows':obs_n,'receipt_topic_rows':receipt_n,'total_topic_rows_both_layers':total,'deduplicated_identity_rows':dedup,'receipt_backed_success_rows':backed_n,'decoded_candidate_shape_rows':n,'verified_deployment_rows':0},'counts_by_signature_and_layer':{f'{l}:{k}':v for (l,k),v in topic_counts.items()},'rejections':dict(rejected),'removed_rows':removed,'malformed_identity_rows':malformed_id,'receipt_hash_conflict_count':len(conflicted_hashes),'receipt_full_fingerprint_conflict_count':sum(1 for fs in fingerprints.values() if len(fs)>1),'receipt_invalid_fingerprint_count':len(invalid_receipt_hashes),'receipt_log_conflict_count':len(receipt_conflicts),'cache_lines_malformed':malformed,'raw_observation_rows':len(obs),'receipt_records_loaded':len(recs),'pool_identity_key':'(emitter,poolId)','pool_id_does_not_prove_pool_address_weight_or_fee':True,'official_abi_or_deployment_evidence':primary_sources,'primary_status':primary_state,'coverage':cov,'conclusion':conclusion,'conclusion_basis':{'decoded_candidate_rows':n,'threshold':3,'degenerate':degenerate,'excluded_from_positive_judgment':degenerate,'primary_unknown':primary_unknown},'events':events,'raw3':events+normal}
 return summary
FIELDS=['classification','verification','kind','signature','topic0','emitter','pool_id','pool_key','token_in','token_out','amount_in_raw','amount_out_raw','transaction_hash','block_number','block_hash','transaction_index','log_index','removed','receipt_backed','receipt_status','tx_from','tx_to','gas_used_raw','native_gas_price_raw','cashflow_status','official_deployment','source_path','source_line','source_line_sha256','raw_topics','raw_data','raw_payload_sha256','receipt_source_path','receipt_source_line','receipt_source_line_sha256']
def write_artifacts(out,paths=(REVENUE,TACTICS),registry=REGISTRY,check_sha=True):
 out=Path(out); out.mkdir(parents=True,exist_ok=True); s=run(paths,registry,check_sha)
 (out/'summary.json').write_text(json.dumps({k:v for k,v in s.items() if k not in ('events','raw3')},indent=2,sort_keys=True)+'\n'); (out/'events.json').write_text(json.dumps(s['events'],indent=2,sort_keys=True)+'\n')
 for name,rows in [('events.csv',s['events']),('raw3.csv',s['raw3'])]:
  with (out/name).open('w',newline='') as f:
   w=csv.DictWriter(f,fieldnames=FIELDS,extrasaction='ignore',lineterminator='\n'); w.writeheader(); w.writerows(rows)
 (out/'coverage.json').write_text(json.dumps(s['coverage'],indent=2,sort_keys=True)+'\n')
 missing=[{'evidence':'local primary official ABI/source','status':'MISSING','effect':'candidate layout only; deployment unverified'},{'evidence':'RH Vault deployment identity and chainId','status':'MISSING','effect':'PRIMARY_UNKNOWN'},{'evidence':'PoolBalanceChanged trusted tuple layout','status':'MISSING','effect':'topic shape only; no dynamic decoder'},{'evidence':'poolId to pool address/weight/fee mapping','status':'MISSING','effect':'poolId remains opaque key component'},{'evidence':'complete token balance/trace/Transfer/decimal/price evidence','status':'MISSING','effect':'cashflow/profit/capital/accessibility UNKNOWN'},{'evidence':'continuous full-chain cache coverage','status':'MISSING','effect':'not evidence of venue absence'}]
 with (out/'missing_evidence.csv').open('w',newline='') as f: w=csv.DictWriter(f,fieldnames=missing[0].keys(),lineterminator='\n');w.writeheader();w.writerows(missing)
 inputs=[Path(__file__),ROOT/'tests/test_r045r_vault_amm_visibility.py',KPATH,P_SUMMARY,*map(Path,paths),Path(registry)]; manifest={str(p.resolve()):sha(p) for p in inputs if p.exists()}
 for p in sorted(out.iterdir()):
  if p.is_file() and p.name!='artifact_sha256.json': manifest[str(p.resolve())]=sha(p)
 (out/'artifact_sha256.json').write_text(json.dumps(manifest,indent=2,sort_keys=True)+'\n')
 print(json.dumps({'conclusion':s['conclusion'],'counts':s['counts'],'rejections':s['rejections'],'artifacts':str(out.resolve())},sort_keys=True));return s
if __name__=='__main__':
 p=argparse.ArgumentParser();p.add_argument('--out',default=str(ROOT/'out/r045r/data'));p.add_argument('--cache',action='append',default=[]);p.add_argument('--registry',default=str(REGISTRY));a=p.parse_args();write_artifacts(a.out,a.cache or (REVENUE,TACTICS),a.registry)
