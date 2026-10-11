#!/usr/bin/env python3
"""Offline census of successful receipt logs with unlisted topic0 values."""
from __future__ import annotations
import argparse, csv, hashlib, importlib.util, json, re
from collections import Counter, defaultdict
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
BASE=Path('/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/analysis')
INPUTS=[BASE/'fleet_revenue_20261004/rpc_cache.jsonl',BASE/'fleet_tactics_20261004/rpc_cache.jsonl']
REGISTRY=BASE/'fleet_revenue_20261004/tools/registry_compact.json'
EXPECTED={str(INPUTS[0]):'7f4bc40952e2e5bbb400b58cf454be9b6886f273ccfcb80bb07f6871ca346653',str(INPUTS[1]):'5c4882897ff3553c28724d1f1bfb1cd7b9ab4b3a7ea56429553899521f72e47a',str(REGISTRY):'772a97e347d641d4b8f259139c94c6bcb955666f6f353bc8d5928968758a0fab'}
KECCAK_PATH=ROOT/'tools/onchain_research/evm_arb_census.py'
sp=importlib.util.spec_from_file_location('r045s_keccak',KECCAK_PATH); km=importlib.util.module_from_spec(sp); sp.loader.exec_module(km)
def keccak(s): return '0x'+km.keccak256(s.encode()).hex()
def sha(p):
 h=hashlib.sha256()
 with Path(p).open('rb') as f:
  for b in iter(lambda:f.read(1024*1024),b''): h.update(b)
 return h.hexdigest()
def num(v):
 try: return int(v,16) if isinstance(v,str) and v.lower().startswith('0x') else int(v)
 except (ValueError,TypeError): return None
HEX32=re.compile(r'^0x[0-9a-f]{64}$'); ADDR=re.compile(r'^0x[0-9a-f]{40}$')
SIGS={
 'erc20_transfer':'Transfer(address,address,uint256)','erc20_approval':'Approval(address,address,uint256)',
 'v2_swap':'Swap(address,uint256,uint256,uint256,uint256,address)','v2_mint':'Mint(address,uint256,uint256)','v2_burn':'Burn(address,uint256,uint256,address)','v2_sync':'Sync(uint112,uint112)',
 'v3_swap':'Swap(address,address,int256,int256,uint160,uint128,int24)','v3_mint':'Mint(address,address,int24,int24,uint128,uint256,uint256)','v3_burn':'Burn(address,int24,int24,uint128,uint256,uint256)','v3_flash':'Flash(address,address,uint256,uint256,uint256,uint256)',
 'v4_swap':'Swap(bytes32,address,int128,int128,uint160,uint128,int24,uint24)','v4_initialize':'Initialize(bytes32,address,address,uint24,int24,address,uint160,int24)','v4_modify_liquidity':'ModifyLiquidity(bytes32,address,int24,int24,int256,bytes32)','v4_donate':'Donate(bytes32,address,uint256,uint256)',
 'deposit_eth':'Deposit(address,uint256)','withdrawal_eth':'Withdrawal(address,uint256)','weth_deposit':'Deposit(address,uint256)','weth_withdrawal':'Withdrawal(address,uint256)',
 'r045n_v4_swap':'Swap(bytes32,address,int128,int128,uint160,uint128,int24,uint24)',
 'balancer_v2_swap':'Swap(bytes32,address,address,uint256,uint256)','balancer_pool_balance_changed':'PoolBalanceChanged(bytes32,address,address[],int256[],uint256[])',
 'r045r_pool_balance_changed':'PoolBalanceChanged(bytes32,address,address[],int256[],uint256[])',
}
CAT={keccak(s):{'signature':s,'labels':sorted(k for k,v in SIGS.items() if v==s),'keccak_source_path':str(KECCAK_PATH),'keccak_source_sha256':sha(KECCAK_PATH),'signature_source_path':str(Path(__file__).resolve()),'signature_source_sha256':sha(__file__),'abi_boundary':'locally stated signature shape only; primary ABI and deployment identity not proven'} for s in sorted(set(SIGS.values()))}
def identity(l): return (str(l.get('transactionHash','')).lower(),num(l.get('blockNumber')),str(l.get('blockHash','')).lower(),num(l.get('transactionIndex')),num(l.get('logIndex')))
def log_payload(l): return json.dumps({k:l.get(k) for k in ('address','topics','data','transactionHash','blockNumber','blockHash','transactionIndex','logIndex','removed')},sort_keys=True,separators=(',',':'))
def valid_identity(l,tx,bn,bh,ti):
 tid,ln,lbh,lti,li=identity(l)
 return bool(HEX32.fullmatch(tid) and tid==tx and bn is not None and bn>=0 and ti is not None and ti>=0 and ln==bn and HEX32.fullmatch(lbh) and lbh==bh and lti==ti and li is not None and li>=0 and ADDR.fullmatch(str(l.get('address','')).lower()) and isinstance(l.get('topics'),list) and isinstance(l.get('data'),str) and l.get('removed') is not True)
def load_records(paths):
 records=[]; observations=[]; malformed_lines=[]
 for p in paths:
  with Path(p).open('rb') as f:
   for n,raw in enumerate(f,1):
    line=raw.decode('utf-8')
    try: k,v=json.loads(line); method=str(k).split('[',1)[0].split('(',1)[0]
    except Exception: malformed_lines.append([str(p.resolve()),n]); continue
    item={'path':str(p.resolve()),'line':n,'line_sha256':hashlib.sha256(raw).hexdigest()}
    if method=='eth_getTransactionReceipt' and isinstance(v,dict): records.append((v,item,'single'))
    elif method=='eth_getBlockReceipts' and isinstance(v,list): records.extend((r,item,'block') for r in v if isinstance(r,dict))
    elif method=='eth_getLogs' and isinstance(v,list): observations.extend((l,item) for l in v if isinstance(l,dict))
 return records,observations,malformed_lines
def census(paths=INPUTS,registry_path=REGISTRY,check_sha=True):
 paths=list(map(Path,paths)); registry_path=Path(registry_path)
 if check_sha:
  for p in paths+[registry_path]:
   if str(p) in EXPECTED and sha(p)!=EXPECTED[str(p)]: raise ValueError('fixed input sha mismatch: '+str(p))
 records,obs,badlines=load_records(paths); totals=Counter(); receipts={}; variants=defaultdict(set); provenance=defaultdict(list); invalid_receipt=set(); receipt_conflict_tx_set=set(); removed=0; badlogs=0
 for r,src,kind in records:
  totals['receipt_records']+=1; totals['receipt_log_records']+=len(r.get('logs',[])) if isinstance(r.get('logs'),list) else 0; tx=str(r.get('transactionHash','')).lower(); bn=num(r.get('blockNumber')); bh=str(r.get('blockHash','')).lower(); ti=num(r.get('transactionIndex')); st=r.get('status')
  if not HEX32.fullmatch(tx) or bn is None or bn<0 or not HEX32.fullmatch(bh) or ti is None or ti<0 or not isinstance(r.get('logs'),list): invalid_receipt.add(tx); totals['invalid_receipts']+=1; continue
  if st in ('0x1',1,'1'): status='success'
  elif st in ('0x0',0,'0'): status='failed'
  else: status='unknown'
  identity_ok=True; bylog={}
  for l in r['logs']:
   if not isinstance(l,dict) or not valid_identity(l,tx,bn,bh,ti):
    identity_ok=False; badlogs+=1; removed+=bool(isinstance(l,dict) and l.get('removed') is True); continue
   ident=identity(l); payload=log_payload(l)
   if ident in bylog and bylog[ident]!=payload: identity_ok=False; totals['internal_log_conflicts']+=1
   elif ident in bylog: totals['exact_duplicate_log_rows']+=1
   bylog[ident]=payload
  # Same log identity/payload repeated inside a receipt is deduplicated.
  canonical=tuple(sorted(bylog.items())) if identity_ok else None
  if not identity_ok: invalid_receipt.add(tx); totals['invalid_receipts']+=1; continue
  normalized=dict(r); normalized['logs']=[json.loads(v) for _,v in sorted(bylog.items())]
  fp=(bn,bh,ti,status,canonical,json.dumps(normalized,sort_keys=True,separators=(',',':')))
  variants[tx].add(fp); provenance[tx].append({'source':src,'kind':kind,'fingerprint':fp,'receipt':r})
 for tx,vs in variants.items():
  if tx in invalid_receipt: continue
  if len(vs)>1:
   receipt_conflict_tx_set.add(tx)
   totals['receipt_conflict_txs']+=1
   if len({z['kind'] for z in provenance[tx]})>1: totals['cross_source_conflict_txs']+=1
   else: totals['same_source_conflict_txs']+=1
   continue
  receipts[tx]=provenance[tx][0]
  receipts[tx]['canonical_logs']=dict(next(iter(vs))[4])
  receipts[tx]['status']=next(iter(vs))[3]
 totals['unique_candidate_txs']=len(set(variants)); totals['exact_duplicate_receipt_records']=sum(max(0,len(provenance[tx])-len(variants[tx])) for tx in provenance)
 totals['conflict_txs']=totals['receipt_conflict_txs']+len(invalid_receipt)
 totals['dedup_txs']=len(receipts)
 totals['success_txs']=sum(x['status']=='success' for x in receipts.values()); totals['failed_txs']=sum(x['status']=='failed' for x in receipts.values()); totals['unknown_status_txs']=sum(x['status']=='unknown' for x in receipts.values())
 totals['removed_logs']=removed; totals['bad_logs']=badlogs; totals['malformed_cache_lines']=len(badlines); totals['deduplicated_receipt_log_rows']=sum(len(x['canonical_logs']) for x in receipts.values())
 # Per transaction, collapse exact duplicate identities and scan only successful receipts.
 rows=[]; all_topic=Counter(); unknown=defaultdict(list); registry=json.loads(registry_path.read_text()) if registry_path.exists() else {}; tagged=0
 for tx,x in receipts.items():
  if x['status']!='success': continue
  for ident,pay in x['canonical_logs'].items():
   l=json.loads(pay); ts=l.get('topics') or []; topic=str(ts[0]).lower() if ts else None; emitter=str(l.get('address','')).lower()
   all_topic[topic or 'ANONYMOUS']+=1
   # A malformed topic/data log is counted but excluded from group findings (entire tx invalidated below when present).
   good_topic=(topic is None or bool(HEX32.fullmatch(topic))); good_topics=all(isinstance(t,str) and HEX32.fullmatch(t.lower()) for t in ts); good_data=bool(re.fullmatch(r'0x(?:[0-9a-fA-F]{2})*',l.get('data','')))
   if not good_topic or not good_topics or not good_data: totals['malformed_topics_or_data']+=1; invalid_receipt.add(tx); continue
   if topic is None: totals['anonymous_logs']+=1; continue
   if topic in CAT: totals['known_catalogue_logs']+=1; continue
   pair=(emitter,topic); xreg=registry.get(emitter); tag=bool(xreg); tagged+=tag
   rows.append({'tx':tx,'block':num(l.get('blockNumber')),'emitter':emitter,'topic0':topic,'topics_n':len(ts),'data_bytes':(len(l['data'])-2)//2,'log_index':num(l.get('logIndex')),'log':l,'receipt_src':x['source'],'tx_logs':x['canonical_logs'],'registry_tag':xreg if tag else None})
 # If malformed topic/data exists, strict policy isolates that whole receipt and removes its candidate rows.
 rows=[a for a in rows if a['tx'] not in invalid_receipt]
 for tx in invalid_receipt: receipts.pop(tx,None)
 totals['invalid_receipts']=len(invalid_receipt); totals['conflict_txs']=len(receipt_conflict_tx_set|invalid_receipt)
 totals['dedup_txs']=len(receipts); totals['success_txs']=sum(x['status']=='success' for x in receipts.values()); totals['failed_txs']=sum(x['status']=='failed' for x in receipts.values()); totals['unknown_status_txs']=sum(x['status']=='unknown' for x in receipts.values()); totals['deduplicated_receipt_log_rows']=sum(len(x['canonical_logs']) for x in receipts.values())
 total_blocks=sorted({num(x['receipt'].get('blockNumber')) for x in receipts.values() if x['status']=='success'}); totals['success_observed_blocks']=len(total_blocks)
 totals['block_min']=min(total_blocks) if total_blocks else None; totals['block_max']=max(total_blocks) if total_blocks else None; totals['block_span_inclusive']=(max(total_blocks)-min(total_blocks)+1) if total_blocks else 0; totals['missing_blocks_between_min_max']=totals['block_span_inclusive']-len(total_blocks)
 totals['all_success_receipt_logs_after_identity_dedup']=sum(len(x['canonical_logs']) for x in receipts.values() if x['status']=='success')
 all_topic=Counter(); totals['known_catalogue_logs']=0; totals['anonymous_logs']=0
 for x in receipts.values():
  if x['status']!='success': continue
  for pay in x['canonical_logs'].values():
   ts=json.loads(pay).get('topics') or []; topic=str(ts[0]).lower() if ts else None
   all_topic[topic or 'ANONYMOUS']+=1
   if topic is None: totals['anonymous_logs']+=1
   elif topic in CAT: totals['known_catalogue_logs']+=1
 def aggregate(rs,keyfn):
  g=defaultdict(list)
  for a in rs:g[keyfn(a)].append(a)
  out=[]
  for k,v in g.items():
   txs=sorted({a['tx'] for a in v}); blocks=sorted({a['block'] for a in v}); out.append({'key':list(k) if isinstance(k,tuple) else k,'unique_txs':len(txs),'unique_blocks':len(blocks),'events':len(v),'topics_n_distribution':dict(sorted(Counter(a['topics_n'] for a in v).items())),'data_bytes_distribution':dict(sorted(Counter(a['data_bytes'] for a in v).items())),'tx_hashes':txs,'block_numbers':blocks})
  return sorted(out,key=lambda x:(-x['unique_txs'],str(x['key'])))
 groups=aggregate(rows,lambda a:(a['emitter'],a['topic0']))
 for group in groups:
  group['sample_status']='DEGENERATE' if group['unique_txs']<3 else 'OBSERVATION_ONLY'
  group['excluded_from_positive_judgment']=group['unique_txs']<3
 eligible_groups=sum(g['unique_txs']>=3 for g in groups)
 totals['degenerate_unknown_groups']=len(groups)-eligible_groups; totals['eligible_unknown_groups']=eligible_groups
 topics=aggregate(rows,lambda a:a['topic0']); totals['unknown_success_logs']=len(rows); totals['unknown_groups']=len(groups); totals['unknown_topic_count']=len(topics)
 totals['known_logs']=totals['known_catalogue_logs']; totals['unknown_tx_n']=len(set(a['tx'] for a in rows))
 swap_topics={keccak(SIGS[x]) for x in ('v2_swap','v3_swap','v4_swap')}
 totals['txs_with_unknown_plus_known_swap']=len({a['tx'] for a in rows if any((json.loads(v).get('topics') or [None])[0] in swap_topics for v in a['tx_logs'].values())})
 top_pairs=set((a['key'][0],a['key'][1]) for a in groups[:10]); chosen=[]
 # Up to three distinct groups, selected by ranking; source line points to source receipt record.
 for g in groups:
  pair=tuple(g['key']); candidates=[a for a in rows if (a['emitter'],a['topic0'])==pair]
  if candidates: chosen.append((g,candidates[0]))
  if len(chosen)>=3: break
 raw=[]
 for g,a in chosen:
  txlogs=[json.loads(v) for v in a['tx_logs'].values()]; known_swaps=sum(1 for l in txlogs if (l.get('topics') or [None])[0] in {keccak(SIGS[x]) for x in ('v2_swap','v3_swap','v4_swap')}); transfers=sum(1 for l in txlogs if (l.get('topics') or [None])[0]==keccak(SIGS['erc20_transfer']))
  ordered=sorted(txlogs,key=lambda l:identity(l)[4]); target_identity=identity(a['log']); pos=next((i for i,l in enumerate(ordered) if identity(l)==target_identity),None)
  if pos is None: raise ValueError('raw sample log identity missing from canonical transaction logs')
  raw.append({'group':g['key'],'transactionHash':a['tx'],'blockNumber':hex(a['block']),'blockHash':a['log']['blockHash'],'transactionIndex':a['log']['transactionIndex'],'logIndex':a['log']['logIndex'],'emitter':a['emitter'],'topic0':a['topic0'],'topics':a['log']['topics'],'data':a['log']['data'],'removed':False,'known_swap_logs_same_tx':known_swaps,'transfer_logs_same_tx':transfers,'neighboring_log_identities':[identity(l) for l in ordered[max(0,pos-1):pos+2]],'source_receipt_path':a['receipt_src']['path'],'source_receipt_line':a['receipt_src']['line'],'source_receipt_line_sha256':a['receipt_src']['line_sha256'],'receipt_payload_sha256':hashlib.sha256(json.dumps(next(y['receipt'] for y in provenance[a['tx']] if y['source']==a['receipt_src']),sort_keys=True,separators=(',',':')).encode()).hexdigest(),'asset_direction_netflow_contract_identity':'UNKNOWN; association counts only; no primary deployment/token-flow evidence'})
 # Deterministic priority and dynamic conclusion.
 degenerate=(totals['dedup_txs']==0 or totals['success_observed_blocks']==0 or eligible_groups<3)
 verdict='DEGENERATE_EXCLUDED' if degenerate else 'CENSUS_THRESHOLD_MET'
 conclusion=f"successful_receipt_logs={totals['all_success_receipt_logs_after_identity_dedup']}; unknown_logs={len(rows)}; unknown_groups={len(groups)}; distinct_unknown_txs={totals['unknown_tx_n']}; judge={verdict}; unknown_events_do_not_imply_protocol_or_profit"
 return {'inputs':{str(p.resolve()):sha(p) for p in paths},'registry':{'path':str(registry_path.resolve()),'sha256':sha(registry_path),'use':'local metadata label only'},'keccak_source':{'path':str(KECCAK_PATH.resolve()),'sha256':sha(KECCAK_PATH),'runtime':True},'catalogue':[{'topic0':k,**v} for k,v in sorted(CAT.items())],'totals':dict(totals),'all_topic_counts':dict(sorted(all_topic.items(),key=lambda x:(-x[1],x[0]))),'unknown_topic_groups':groups,'unknown_emitter_topic_groups':groups,'unknown_topic_aggregate':topics,'raw3':raw,'coverage':{'success_blocks':len(total_blocks),'min_block':totals['block_min'],'max_block':totals['block_max'],'inclusive_span_blocks':totals['block_span_inclusive'],'observed_blocks':len(total_blocks),'missing_blocks_inside_span':totals['missing_blocks_between_min_max'],'interpretation':'fixed-cache receipt sample interval only; not full-chain event frequency; getLogs is separate observation-only layer','getLogs_observation_rows':len(obs),'malformed_cache_lines':badlines},'decision':{'conclusion':conclusion,'threshold_groups':3,'eligible_groups':eligible_groups,'degenerate':degenerate,'excluded_from_total_judgment':degenerate,'rule':'fewer than three groups with unique_txs>=3 or zero successful deduplicated receipts/blocks => DEGENERATE_EXCLUDED'},'followup_evidence_requests':[{'need':'primary verified ABI for emitted unknown topic0','basis':f"unknown groups={len(groups)}; unknown logs={len(rows)}"},{'need':'primary deployed bytecode/address identity at sampled block','basis':f"distinct sampled emitters={len(set(a['emitter'] for a in rows))}"},{'need':'complete same-transaction token balance/Transfer traces and decimals/prices','basis':f"source-backed raw samples={len(raw)}; direction/netflow remain UNKNOWN"}],'missing_evidence':['No primary ABI/source for unknown topic0','No verified deployment identity','No accounting trace, token decimals or prices','Cache gaps prevent full-chain frequency estimate'],'known_catalogue_source_boundary':'catalogue is finite, signatures are locally stated with local ABI-shape boundaries; no full-protocol coverage claim'}

def write(out,paths=INPUTS,registry=REGISTRY,check_sha=True):
 out=Path(out);out.mkdir(parents=True,exist_ok=True);s=census(paths,registry,check_sha)
 (out/'summary.json').write_text(json.dumps({k:v for k,v in s.items() if k not in ('unknown_emitter_topic_groups','unknown_topic_aggregate','unknown_topic_groups','raw3')},indent=2,sort_keys=True)+'\n')
 (out/'groups.json').write_text(json.dumps(s['unknown_emitter_topic_groups'],indent=2,sort_keys=True)+'\n');(out/'top20.json').write_text(json.dumps(s['unknown_emitter_topic_groups'][:20],indent=2,sort_keys=True)+'\n');(out/'topics.json').write_text(json.dumps(s['unknown_topic_aggregate'],indent=2,sort_keys=True)+'\n')
 (out/'known_catalogue.json').write_text(json.dumps(s['catalogue'],indent=2,sort_keys=True)+'\n');(out/'raw3.json').write_text(json.dumps(s['raw3'],indent=2,sort_keys=True)+'\n');(out/'missing_evidence.json').write_text(json.dumps(s['missing_evidence']+s['followup_evidence_requests'],indent=2,sort_keys=True)+'\n')
 with (out/'groups.csv').open('w',newline='') as f:
  w=csv.DictWriter(f,fieldnames=['key','unique_txs','unique_blocks','events','topics_n_distribution','data_bytes_distribution','tx_hashes','block_numbers','sample_status','excluded_from_positive_judgment'],lineterminator='\n');w.writeheader()
  for x in s['unknown_emitter_topic_groups']:
   w.writerow({**x,'key':json.dumps(x['key'],separators=(',',':')),'topics_n_distribution':json.dumps(x['topics_n_distribution'],sort_keys=True),'data_bytes_distribution':json.dumps(x['data_bytes_distribution'],sort_keys=True),'tx_hashes':json.dumps(x['tx_hashes']),'block_numbers':json.dumps(x['block_numbers'])})
 print(json.dumps({'decision':s['decision'],'totals':s['totals'],'outputs':str(out.resolve())},sort_keys=True));return s
if __name__=='__main__':
 ap=argparse.ArgumentParser();ap.add_argument('--out',default=str(ROOT/'out/r045s/data'));ap.add_argument('--cache',action='append',default=[]);ap.add_argument('--registry',default=str(REGISTRY));a=ap.parse_args();write(a.out,a.cache or INPUTS,a.registry)
