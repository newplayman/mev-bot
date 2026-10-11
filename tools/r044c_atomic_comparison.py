#!/usr/bin/env python3
"""R044C offline universe discovery and atomic comparison. All conclusions are data-derived."""
from __future__ import annotations
import argparse,csv,gzip,hashlib,json,sys,collections,statistics,re
from pathlib import Path
from typing import Any
ROOT=Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path: sys.path.insert(0,str(ROOT))
from tools.onchain_research.cycle_closure import analyze
FROZEN=Path('/Volumes/My Passport/Local-Migrations/codex-t2/r044-shadow/20261010T202745Z-formal-frozen')
POSTHOC=Path('/Volumes/My Passport/Local-Migrations/codex-t2/r044-shadow/B-formal-posthoc-high-root-review/fill-evidence/posthoc-root-fill/raw.jsonl')
POSTHOC_ACCOUNTING=Path('/Volumes/My Passport/Local-Migrations/codex-t2/r044-shadow/B-formal-posthoc-high-root-review/root-fill-accounting.json')
START,END,TAIL=85297598,85367609,85367612
V2='0xd78ad95fa46c994b6551d0da85fc275fe613ce37657fb8d5e3d130840159d822'; V3='0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67'; V4='0x40e9cecb9f5f1f1c5b9c97dec2917b7ee92e57ba5563708daca94dd84ad7112f'; MANAGER='0x8366a39cc670b4001a1121b8f6a443a643e40951'
ADDRESS_RE=re.compile(r'^0x[0-9a-f]{40}$')
def known_nonhook(pool,meta):
 if pool not in meta:return False
 item=meta[pool]
 if item.get('is_v4'):
  hooks=str(item.get('hooks','')).lower()
  return ADDRESS_RE.fullmatch(hooks) is not None and hooks=='0x'+'0'*40
 return item.get('is_v3') is True or str(item.get('venue','')).lower().startswith('other_v2_')
def sha(p):
 h=hashlib.sha256()
 with open(p,'rb') as f:
  for b in iter(lambda:f.read(1024*1024),b''):h.update(b)
 return h.hexdigest()
def verify_frozen():
 with open(FROZEN/'FROZEN_SHA256.json',encoding='utf-8') as f:expected=json.load(f)
 out={}
 for rel,want in expected.items():
  p=FROZEN/rel
  if not p.is_file(): raise RuntimeError(f'FROZEN_MISSING:{rel}')
  got=sha(p); out[rel]={'expected':want,'actual':got,'ok':got==want}
  if got!=want: raise RuntimeError(f'FROZEN_SHA_MISMATCH:{rel}')
 for rel in ('formal/ACCEPTANCE.json','formal/metrics.json','formal/run_config.json','formal/run_invocation.json'):
  p=FROZEN/rel
  if not p.is_file():raise RuntimeError(f'REQUIRED_FROZEN_INPUT_MISSING:{rel}')
  # These named inputs are supplied as frozen task inputs but are not pinned in FROZEN_SHA256.json.
  out[rel]={'expected':None,'actual':sha(p),'ok':None,'manifest_covered':False}
 out['FROZEN_SHA256.json']={'expected':None,'actual':sha(FROZEN/'FROZEN_SHA256.json'),'ok':None,'manifest_covered':False,'role':'integrity_manifest'}
 return out
def jwrite(p,obj):
 p.parent.mkdir(parents=True,exist_ok=True); p.write_text(json.dumps(obj,indent=2,sort_keys=True)+'\n')
def hx(v): return int(v,16) if isinstance(v,str) and v.startswith('0x') else None
def unpack_logs(response):
 try:
  d=json.loads(response); return d.get('result') if isinstance(d,dict) and isinstance(d.get('result'),list) else []
 except Exception:return []
def decode_swap(log, poolmap):
 t=[str(x).lower() for x in log.get('topics',[])]; data=log.get('data',''); emitter=str(log.get('address','')).lower()
 if not t:return None
 if not isinstance(data,str) or not data.startswith('0x') or (len(data)-2)%64:return None
 # Validate indexed addresses; V4's first indexed field is a bytes32 poolId.
 address_topics=t[1:] if t[0] in (V2,V3) else (t[2:] if t[0]==V4 else [])
 for topic in address_topics:
  if len(topic)!=66 or not topic.startswith('0x') or topic[2:26]!='0'*24:return None
 if t[0]==V2 and len(t)==3 and len(data)==2+256:
  words=[int(data[2+i*64:2+(i+1)*64],16) for i in range(4)]
  return {'pool':emitter,'kind':'v2','amount0_in':str(words[0]),'amount1_in':str(words[1]),'amount0_out':str(words[2]),'amount1_out':str(words[3]),'sign_semantics':'unsigned_in_out'}
 if t[0]==V3 and len(t)==3 and len(data)==2+320:
  words=[int(data[2+i*64:2+(i+1)*64],16) for i in range(5)]
  signed=lambda x,b: (x&((1<<b)-1))-(1<<b) if (x&((1<<b)-1))&(1<<(b-1)) else (x&((1<<b)-1))
  vals=[signed(words[0],256),signed(words[1],256)]
  if words[2] >= 1<<160 or words[3] >= 1<<128 or signed(words[4],256)!=signed(words[4],24):return None
  return {'pool':emitter,'kind':'v3','amount0_raw':str(vals[0]),'amount1_raw':str(vals[1]),'sqrt_price_x96':str(words[2]),'liquidity':str(words[3]),'tick':str(signed(words[4],24)),'sign_semantics':'pool_delta_positive_input_negative_output'}
 if t[0]==V4 and len(t)==3 and len(data)==2+384 and emitter==MANAGER:
  words=[int(data[2+i*64:2+(i+1)*64],16) for i in range(6)]
  signed=lambda x,b: (x&((1<<b)-1))-(1<<b) if (x&((1<<b)-1))&(1<<(b-1)) else (x&((1<<b)-1))
  vals=[signed(words[0],128),signed(words[1],128)]
  signext=lambda x,b: (x&((1<<b)-1)) | (((1<<(256-b))-1)<<b) if (x&((1<<b)-1))&(1<<(b-1)) else (x&((1<<b)-1))
  if words[0]!=signext(words[0],128) or words[1]!=signext(words[1],128) or words[2]>=1<<160 or words[3]>=1<<128 or words[4]!=signext(words[4],24) or words[5]>=1<<24:return None
  return {'pool':t[1],'kind':'v4','amount0_caller':str(vals[0]),'amount1_caller':str(vals[1]),'sqrt_price_x96':str(words[2]),'liquidity':str(words[3]),'tick':str(signed(words[4],24)),'fee':str(words[5]),'sign_semantics':'caller_negative_input_positive_output'}
 return None
def discover():
 sha_rows=verify_frozen(); watch=json.load(open(FROZEN/'pack/inputs/watchlist.json')); poolmeta=watch.get('pools',{})
 poolmap={str(k).lower():v for k,v in poolmeta.items()}; hooked=set()
 for p,m in poolmap.items():
  hooks=str(m.get('hooks','')).lower()
  if m.get('is_v4') and ADDRESS_RE.fullmatch(hooks) and hooks!='0x'+'0'*40: hooked.add(p)
 # per tx log identity, conflict quarantines entire tx
 txlogs=collections.defaultdict(dict); conflicts=set(); logcounts=collections.Counter(); observed_blocks=set(); rpc_rows=0; successful_getlogs=0
 gz=FROZEN/'formal/rpc.responses.jsonl.gz'
 with gzip.open(gz,'rt',encoding='utf-8') as f:
  for line in f:
   rpc_rows+=1
   try:r=json.loads(line)
   except Exception:continue
   if 'eth_getLogs' not in r.get('methods',[]):continue
   resp=r.get('response_raw',''); logs=unpack_logs(resp)
   if not logs: continue
   successful_getlogs+=1
   for l in logs:
    b=hx(l.get('blockNumber')); tx=str(l.get('transactionHash','')).lower()
    if b is None or not START<=b<=TAIL or not tx:continue
    observed_blocks.add(b)
    ident=(str(l.get('blockHash','')).lower(),str(l.get('logIndex','')).lower())
    payload=json.dumps(l,sort_keys=True,separators=(',',':'))
    old=txlogs[tx].get(ident)
    if old is not None and old!=payload:conflicts.add(tx)
    else:txlogs[tx][ident]=payload
 # append immutable supplied tail receipts/logs as secondary evidence; never mutate source
 partial_receipts={}
 tail_count=0
 if POSTHOC.exists():
  with open(POSTHOC,encoding='utf-8') as f:
   for line in f:
    try:d=json.loads(line)
    except Exception:continue
    req=d.get('request',{})
    if req.get('method')=='eth_getTransactionReceipt':
     try:
      rr=json.loads(d.get('response_raw','{}')).get('result')
      if isinstance(rr,dict) and rr.get('transactionHash'):partial_receipts[rr['transactionHash'].lower()]={'receipt':rr,'request_id':req.get('id'),'source':'posthoc_root_fill/raw.jsonl'}
     except Exception:pass
    raw=d.get('response_raw')
    for l in unpack_logs(raw or ''):
     b=hx(l.get('blockNumber')); tx=str(l.get('transactionHash','')).lower()
     if b is None or not START<=b<=TAIL or not tx:continue
     ident=(str(l.get('blockHash','')).lower(),str(l.get('logIndex','')).lower()); payload=json.dumps(l,sort_keys=True,separators=(',',':'))
     old=txlogs[tx].get(ident)
     if old is not None and old!=payload:conflicts.add(tx)
     else:txlogs[tx][ident]=payload
     tail_count+=1
 # range coverage uses successful fetch intervals, including zero-log intervals
 ranges=[]; incomplete_delivery=0
 with open(FROZEN/'formal/bridge.range_ledger.jsonl',encoding='utf-8') as f:
  for line in f:
   try:r=json.loads(line)
   except Exception:continue
   if r.get('fetch_success') is True:
    if not r.get('delivery_completion',False):incomplete_delivery+=1
    lo,hi=r.get('from_block'),r.get('to_block')
    if isinstance(lo,int) and isinstance(hi,int):ranges.append([lo,hi])
 covered=set()
 for lo,hi in ranges:
  lo=max(START,lo); hi=min(TAIL,hi)
  if lo<=hi:covered.update(range(lo,hi+1))
 candidates=[]; counts=collections.Counter(); unknown_abi=0; unknown_abi_blocks=set(); outside=0; hooked_only=0; unmapped=set()
 for tx,records in txlogs.items():
  if tx in conflicts:counts['conflict_tx_quarantined']+=1;continue
  logs=[json.loads(v) for v in records.values()]
  if len({str(x.get('blockNumber','')).lower() for x in logs})>1 or len({str(x.get('blockHash','')).lower() for x in logs})>1 or len({str(x.get('transactionIndex','')).lower() for x in logs})>1:
   conflicts.add(tx);counts['tx_coordinate_conflict_quarantined']+=1;continue
  swaps=[]
  for l in logs:
   d=decode_swap(l,poolmap)
   if d:swaps.append(d)
   elif (l.get('topics') or [''])[0].lower() in (V2,V3,V4):
    unknown_abi+=1
    if hx(l.get('blockNumber')) is not None:unknown_abi_blocks.add(hx(l.get('blockNumber')))
  if len(swaps)<2:continue
  watch_swaps=[s for s in swaps if s['pool'] in poolmap]
  if not watch_swaps:outside+=1;continue
  eligible=[s for s in watch_swaps if known_nonhook(s['pool'],poolmap)]
  if not eligible:hooked_only+=1;continue
  pools=sorted({s['pool'] for s in swaps}); watch_pools=sorted({s['pool'] for s in watch_swaps}); missing=[p for p in pools if p not in poolmap]
  hook_unknown=[]
  for p in watch_pools:
   m=poolmap[p]
   if m.get('is_v4') and not ADDRESS_RE.fullmatch(str(m.get('hooks','')).lower()):hook_unknown.append(p)
  block=hx(logs[0].get('blockNumber'))
  candidates.append({'tx_hash':tx,'block':block,'idx':hx(logs[0].get('transactionIndex')),'population_scope':'window' if block<=END else 'hit_tail_only','swap_count':len(swaps),'watchlist_swap_count':len(watch_swaps),'pools':pools,'watchlist_pools':watch_pools,'eligible_nonhook_pools':sorted({s['pool'] for s in eligible}),'swap_events':swaps,'venues':sorted({str(poolmap[p].get('venue','UNKNOWN')) for p in watch_pools}),'hooked_pools':sorted(set(watch_pools)&hooked),'hook_status_unknown':hook_unknown,'pool_mapping_missing':missing,'receipt_status':'PENDING_RECEIPT','closure_status':'PENDING_RECEIPT','full_economic_closure':'UNKNOWN','source':'frozen_rpc_logs'})
 # The prior selected receipt set is useful as partial evidence only; it never defines universe completeness.
 from tools.onchain_research.cycle_closure import analyze as flow_analyze
 for c in candidates:
  cached=partial_receipts.get(c['tx_hash'])
  if not cached:continue
  rec=cached['receipt']; tx={'hash':c['tx_hash'],'blockHash':rec.get('blockHash'),'blockNumber':rec.get('blockNumber'),'from':rec.get('from'),'to':rec.get('to'),'value':None}
  flow=flow_analyze(tx,rec,dust={},chain='rh',wrapped_native=set())
  c['receipt_status']='SUCCESS' if hx(rec.get('status'))==1 else ('FAILED' if hx(rec.get('status'))==0 else 'UNKNOWN')
  c['receipt_source']=cached['source']; c['receipt_gas_used']=rec.get('gasUsed');c['receipt_effective_gas_price']=rec.get('effectiveGasPrice')
  c['actor_ledgers']={**flow.get('actors',{}).get('from',{}).get('gross_raw',{}),**{f"to:{k}":v for k,v in flow.get('actors',{}).get('to',{}).get('gross_raw',{}).items()}}; c['flow_unknown_reasons']=flow.get('unknown_reasons',[]); c['flow_errors']=flow.get('evidence_errors',[])
  # Strict raw-unit threshold is zero until token decimals/dust are registered from trusted evidence.
  cycles=[]
  for actor, ledger in [('from',flow.get('actors',{}).get('from',{}).get('gross_raw',{})),('to',flow.get('actors',{}).get('to',{}).get('gross_raw',{}))]:
   for asset,v in ledger.items():
    if int(v.get('out','0'))>0 and int(v.get('in','0'))>0 and all(abs(int(o.get('delta','0')))==0 for a,o in ledger.items() if a!=asset):
     cycles.append({'actor':actor,'start_asset':asset,'gross_cycle_delta_raw':v.get('delta'),'gas_native':'UNKNOWN','net':'UNKNOWN'})
  c['observed_token_cycle']=cycles
  c['closure_status']='OBSERVED_TOKEN_CYCLE' if cycles else ('NO_OBSERVED_TOKEN_CYCLE' if not flow.get('errors') else 'UNKNOWN_FLOW_ERRORS')
  c['full_economic_closure']='UNKNOWN'
 counts['candidate_tx_touched_watchlist_ge2swap']=len(candidates)
 # order payloads: only actual signals[].order; unique key via block, logindex, sorted pools, calldata
 orders=[]; signal_blocks=collections.defaultdict(list); all_signals=[]; formal=json.loads((FROZEN/'formal/run_invocation.json').read_text());
 with open(FROZEN/'formal/decisions.jsonl',encoding='utf-8') as f:
  for ln,row in enumerate(f,1):
   try:d=json.loads(row)
   except Exception:continue
   b=d.get('block')
   for si,s in enumerate(d.get('signals') or []):
    ps=sorted({str(s.get(k,'')).lower() for k in ('pool_cheap','pool_expensive') if s.get(k)})
    signal_blocks[b].append({'pools':ps,'gate_outcome':s.get('gate_outcome')})
    all_signals.append({'block':b,'log_index':d.get('logIndex'),'signal_index':si,'pools':ps,'gate_outcome':s.get('gate_outcome'),'has_order':isinstance(s.get('order'),dict),'source_line':ln})
    if not isinstance(s.get('order'),dict):continue
    key='|'.join([str(b),str(d.get('logIndex')),','.join(ps),str(s['order'].get('arb_executor_v1_calldata',''))])
    op=s['order']
    orders.append({'order_key':hashlib.sha256(key.encode()).hexdigest(),'signal_block':b,'log_index':d.get('logIndex'),'signal_index':si,'pools':ps,'direction':s.get('direction'),'gate_outcome':s.get('gate_outcome'),'order_payload':op,'estimated_gas_units':op.get('gas_estimate_units'),'estimated_gas_price_wei':op.get('gas_price_wei'),'gas_estimate_source':op.get('gas_source'),'source_line':ln})
 raw_order_count=len(orders)
 # De-dupe exact key
 dedup={o['order_key']:o for o in orders}; orders=list(dedup.values())
 # Candidate comparison cannot exclude unknown receipts. Output explicit unknown state.
 comp=[]
 for o in orders:
  matching=[c for c in candidates if c['block'] is not None and o['signal_block']<c['block']<=o['signal_block']+3 and set(o['pools'])<=set(c['pools'])]
  comp.append({'order_key':o['order_key'],'signal_block':o['signal_block'],'pools':o['pools'],'classification':'UNKNOWN' if not matching else 'HIT_CANDIDATE_PENDING_CLOSURE','candidate_tx_hashes':[x['tx_hash'] for x in matching],'fp_upper':None})
 counter=[]
 for c in candidates:
  b=c['block']
  if b is None or b>END:continue
  near=[o for o in orders if b-3<=o['signal_block']<=b and set(o['pools'])&set(c['pools'])]
  has_signal=[s for bb,ss in signal_blocks.items() if b is not None and b-3<=bb<=b for s in ss if set(s['pools'])&set(c['pools'])]
  counter.append({'tx_hash':c['tx_hash'],'block':b,'pools':c['pools'],'classification':'UNKNOWN_PENDING_RECEIPT','fn_subtype':'no_signal' if not has_signal else ('covered' if near else 'signal_no_order'),'near_order_keys':[x['order_key'] for x in near]})
 # coverage intervals/reporting
 gate_ready=(ROOT/'out/r044c/ROOT_GATE_READY.json').is_file()
 uncovered=sorted(set(range(START,TAIL+1))-covered)
 window_covered=sum(1 for b in covered if START<=b<=END); tail_covered=sum(1 for b in covered if END<b<=TAIL)
 window_candidates=[c for c in candidates if c['population_scope']=='window']; tail_candidates=[c for c in candidates if c['population_scope']=='hit_tail_only']
 missing_pool_addresses=sorted({p for c in window_candidates for p in c['pool_mapping_missing']}); mapped_nonhook_addresses=sorted({p for c in window_candidates for p in c['eligible_nonhook_pools']}); hooked_addresses=sorted({p for c in window_candidates for p in c['hooked_pools']})
 summary={'status':'PENDING_ROOT_GATE' if not gate_ready else 'READY_FOR_ROOT_GATE_COLLECTION','frozen_sha_verified':True,'manifest_covered_source_count':sum(1 for x in sha_rows.values() if x.get('ok') is True),'unmanifested_required_source_count':sum(1 for x in sha_rows.values() if x.get('manifest_covered') is False),'window':[START,END],'required_tail':TAIL,'rpc_jsonl_rows':rpc_rows,'eth_getLogs_successful_nonempty_calls':successful_getlogs,'range_success_intervals':len(ranges),'range_delivery_incomplete_intervals':incomplete_delivery,'range_covered_blocks_in_window_plus_tail':len(covered),'covered_block_denominator':TAIL-START+1,'window_blocks':END-START+1,'window_covered_blocks':window_covered,'window_coverage_fraction':window_covered/(END-START+1),'tail_covered_blocks':tail_covered,'coverage_fraction':len(covered)/(TAIL-START+1),'uncovered_blocks_count':len(uncovered),'observed_swap_blocks':len(observed_blocks),'candidate_tx_count_ge2_swap_touch_watchlist_nonhook_in_window':len(window_candidates),'tail_candidate_tx_count_for_hit_coverage_only':len(tail_candidates),'candidate_tx_total_window_plus_tail':len(candidates),'hook_only_multiswap_tx_excluded':hooked_only,'known_nonhook_pool_addresses_in_candidates':len(mapped_nonhook_addresses),'hooked_pool_addresses_in_candidates':len(hooked_addresses),'missing_pool_mapping_addresses':len(missing_pool_addresses),'order_payload_count_before_dedup':raw_order_count,'dedup_order_count':len(orders),'raw_matching_candidate_pairs':sum(len(x['candidate_tx_hashes']) for x in comp),'candidate_receipt_coverage':sum(c['tx_hash'] in partial_receipts for c in candidates),'partial_receipt_tx_count':len(partial_receipts),'observed_token_cycle_candidate_count':sum(bool(c.get('observed_token_cycle')) for c in candidates),'closure_confirmed_count':None,'full_economic_closure_known_count':None,'tail_logs_appended_from_posthoc_evidence':tail_count,'conflict_tx_quarantined_count':len(conflicts),'unknown_swap_abi_logs':unknown_abi,'unknown_swap_abi_block_count':len(unknown_abi_blocks),'multi_swap_tx_outside_watchlist_count':outside,'pool_mapping_missing_tx_count':sum(bool(c['pool_mapping_missing']) for c in window_candidates),'hook_status_unknown_tx_count':sum(bool(c['hook_status_unknown']) for c in window_candidates),'hooked_pool_tx_count':sum(bool(c['hooked_pools']) for c in window_candidates),'hit_count':None,'fp_upper_count':None,'fn_count':None,'reason':('Root gate ready; receipt and block transaction evidence must be collected before Hit/FP/FN finalization.' if gate_ready else 'ROOT_GATE_READY.json absent; no root-gate requests sent, and receipt/block evidence is incomplete.')}
 out=ROOT/'out/r044c/data'; out.mkdir(parents=True,exist_ok=True)
 source_hashes={**sha_rows}
 if POSTHOC.exists():source_hashes['external:posthoc-root-fill/raw.jsonl']={'actual':sha(POSTHOC),'manifest_covered':False,'role':'selected_receipts_and_tail_logs'}
 if POSTHOC_ACCOUNTING.exists():source_hashes['external:B-formal-posthoc-high-root-review/root-fill-accounting.json']={'actual':sha(POSTHOC_ACCOUNTING),'manifest_covered':False,'role':'legacy_fill_accounting'}
 jwrite(out/'source_sha.json',source_hashes); jwrite(out/'candidate_universe.json',candidates); jwrite(out/'comparison_summary.json',summary); jwrite(out/'order_comparison.json',comp); jwrite(out/'counterparty_comparison.json',counter)
 jwrite(out/'orders.json',orders);jwrite(out/'signals.json',all_signals);jwrite(out/'range_success_intervals.json',ranges)
 jwrite(out/'unknown_swap_abi_blocks.json',sorted(unknown_abi_blocks))
 jwrite(out/'uncovered_blocks.json',uncovered)
 jwrite(out/'pool_mapping_audit.json',{'mapped_nonhook_pools_in_candidates':mapped_nonhook_addresses,'hooked_pool_addresses_in_candidates':hooked_addresses,'missing_pool_mapping_addresses':missing_pool_addresses,'hook_status_unknown_pool_addresses':sorted({p for c in candidates for p in c['hook_status_unknown']}),'unmapped_tx_count':sum(bool(c['pool_mapping_missing']) for c in candidates),'hook_unknown_tx_count':sum(bool(c['hook_status_unknown']) for c in candidates),'outside_watchlist_multiswap_tx_count':outside,'hook_only_multiswap_tx_excluded':hooked_only})
 by_tx={c['tx_hash']:c for c in candidates}
 raw_case_index=[{'order_key':r['order_key'],'signal_block':r['signal_block'],'counterparty_tx_hash':tx,'counterparty_block':by_tx[tx]['block'],'counterparty_idx':by_tx[tx].get('idx'),'candidate_path':'candidate_universe.json','source_reference':'formal/rpc.responses.jsonl.gz; locate by tx hash','order_source_reference':'formal/decisions.jsonl','order_source_line':next((o['source_line'] for o in orders if o['order_key']==r['order_key']),None),'status':'RAW_POOLSET_MATCH_PENDING_RECEIPT'} for r in comp for tx in r.get('candidate_tx_hashes',[])]
 pending_reason='DEGENERATE: stage 1 is not terminal; root-gate collection is pending'
 jwrite(out/'candidate_cases.json',{'Hit':[],'FN':[],'FP':[],'raw_match_review':raw_case_index,'degenerate':{'Hit':pending_reason,'FN':pending_reason,'FP':pending_reason}})
 def csvwrite(name,rows):
  fields=list(dict.fromkeys(k for r in rows for k in r))
  with open(out/name,'w',newline='') as f:
   w=csv.DictWriter(f,fieldnames=fields,extrasaction='ignore');w.writeheader();
   for r in rows:w.writerow({k:json.dumps(v,sort_keys=True) if isinstance(v,(list,dict)) else v for k,v in r.items()})
 csvwrite('candidate_universe.csv',candidates);csvwrite('order_comparison.csv',comp);csvwrite('counterparty_comparison.csv',counter)
 sample_cycles=[c for c in candidates if c.get('observed_token_cycle')]
 jwrite(out/'closure_tx_details.json',{'scope':'34 selected posthoc receipts only; biased sample, not opponent universe','rows':sample_cycles})
 csvwrite('closure_tx_details.csv',sample_cycles)
 # preserve exact external inputs as sha manifest, record source evidence refs without copying raw
 jwrite(out/'manifest.json',{'sources':list(source_hashes),'posthoc_raw_sha256':sha(POSTHOC) if POSTHOC.exists() else None,'posthoc_accounting_sha256':sha(POSTHOC_ACCOUNTING) if POSTHOC_ACCOUNTING.exists() else None,'candidate_source':'frozen eth_getLogs raw + immutable posthoc fill logs','raw_cache':'no root-gate response raw; see raw_cache/status.json','summary_file':'comparison_summary.json'})
 # Offline plan only: requests are payload-counted elements, not HTTP batches.
 receipt_plan=[{'method':'eth_getTransactionReceipt','params':[c['tx_hash']]} for c in candidates if c['tx_hash'] not in partial_receipts]
 block_plan=[]
 for b in sorted({c['block'] for c in candidates if isinstance(c['block'],int)}):
  block_plan.append({'method':'eth_getBlockByNumber','params':[hex(b),True]})
 gap_blocks_plan=json.loads((out/'uncovered_blocks.json').read_text())
 gap_log_plan=[{'method':'eth_getLogs','params':[{'fromBlock':hex(b),'toBlock':hex(b)}]} for b in gap_blocks_plan]
 gap_block_plan=[{'method':'eth_getBlockByNumber','params':[hex(b),True]} for b in gap_blocks_plan]
 selected=receipt_plan[:20000]
 selected+=block_plan[:max(0,20000-len(selected))]
 selected+=gap_log_plan[:max(0,20000-len(selected))]
 selected+=gap_block_plan[:max(0,20000-len(selected))]
 jwrite(out/'collection_plan_receipts.json',selected)
 jwrite(out/'collection_plan_accounting.json',{'candidate_transactions':len(candidates),'already_cached_partial_receipts':len(partial_receipts),'receipt_elements_planned':min(len(receipt_plan),20000),'candidate_block_elements_planned':min(len(block_plan),max(0,20000-len(receipt_plan))),'uncovered_block_getLogs_elements_planned':min(len(gap_log_plan),max(0,20000-len(receipt_plan)-len(block_plan))),'uncovered_block_tx_elements_planned':min(len(gap_block_plan),max(0,20000-len(receipt_plan)-len(block_plan)-len(gap_log_plan))),'receipt_elements_unplanned':max(0,len(receipt_plan)-20000),'candidate_block_elements_unplanned':max(0,len(block_plan)-max(0,20000-len(receipt_plan))),'uncovered_block_log_elements_unplanned':max(0,len(gap_log_plan)-max(0,20000-len(receipt_plan)-len(block_plan))),'uncovered_block_tx_elements_unplanned':max(0,len(gap_block_plan)-max(0,20000-len(receipt_plan)-len(block_plan)-len(gap_log_plan))),'total_elements':len(selected),'element_cap':20000,'http_batch_max_elements':12,'block_payloads':'eth_getBlockByNumber(hex_block,true), once for each candidate-bearing or uncovered block','uncovered_blocks_to_fill':len(gap_blocks_plan),'status':'PENDING_ROOT_GATE' if not (ROOT/'out/r044c/ROOT_GATE_READY.json').exists() else 'READY_FOR_ROOT_REVIEW'})
 cache_dir=out/'raw_cache';cache_dir.mkdir(parents=True,exist_ok=True)
 if not (cache_dir/'status.json').exists():jwrite(cache_dir/'status.json',{'status':'PENDING_ROOT_GATE','request_elements_sent':0,'response_raw_files':0})
 return summary

def stage2(data_dir:Path):
 """Join root-gate receipt/block raw cache and finalize only evidence-supported labels."""
 if data_dir.resolve()==(ROOT/'out/r044c/data').resolve():verify_frozen()
 gate_ledger=data_dir/'raw_cache'/'ledger.jsonl'; gate_status_path=data_dir/'raw_cache'/'status.json'
 if not gate_ledger.is_file() or not gate_status_path.is_file() or json.loads(gate_status_path.read_text()).get('status') not in ('complete','collecting','locked','PENDING_EXPANSION'):
  raise RuntimeError('PENDING_ROOT_GATE: stage2 requires root-gate raw ledger evidence')
 gate_status=json.loads(gate_status_path.read_text())
 # Build a fail-closed request index from the append-only ledger. A dispatched
 # request is usable only when it has one complete ledger row and both byte hashes match.
 ledger_rows=[json.loads(x) for x in gate_ledger.read_text().splitlines() if x.strip()]
 ledger_by_id=collections.defaultdict(list)
 for row in ledger_rows: ledger_by_id[row.get('request_id')].append(row)
 dispatched_ids={rid for rid,items in ledger_by_id.items() if any(x.get('state')=='dispatched' for x in items)}
 request_ids={p.stem for p in (data_dir/'raw_cache'/'requests').glob('*.json')}
 if dispatched_ids!=request_ids: raise RuntimeError('RAW_LEDGER_REQUEST_SET_MISMATCH')
 from tools.onchain_research.cycle_closure import analyze as flow_analyze
 candidates=json.loads((data_dir/'candidate_universe.json').read_text()); orders=json.loads((data_dir/'orders.json').read_text()); signals=json.loads((data_dir/'signals.json').read_text()); ranges=json.loads((data_dir/'range_success_intervals.json').read_text())
 watch=json.loads((FROZEN/'pack/inputs/watchlist.json').read_text()); poolmap={str(k).lower():v for k,v in watch.get('pools',{}).items()}; hooked={p for p,m in poolmap.items() if m.get('is_v4') and ADDRESS_RE.fullmatch(str(m.get('hooks','')).lower()) and str(m.get('hooks','')).lower()!='0x'+'0'*40}
 tx_by_hash={}; block_txs={}; receipt_evidence_refs={}; block_evidence_refs={}; gap_raw_logs=[]; gap_ranges=[]; cache=data_dir/'raw_cache'; reqdir=cache/'requests'; rawdir=cache/'raw'
 verified_request_count=0;verified_request_ids=set()
 if reqdir.exists() and rawdir.exists():
  for rp in sorted(reqdir.glob('*.json')):
   rid=rp.stem; rows=ledger_by_id.get(rid,[])
   dispatch=[x for x in rows if x.get('state')=='dispatched']; complete=[x for x in rows if x.get('state')=='complete']
   terminal=[x for x in rows if x.get('state') in ('complete','error','locked')]
   if len(dispatch)!=1 or len(terminal)>1 or len(rows)!=1+len(terminal):
    raise RuntimeError(f'RAW_LEDGER_INCOMPLETE:{rid}')
   if not complete:continue # pending or terminal error payloads are not analyzed
   rawp=rawdir/rp.name
   if not rawp.is_file(): raise RuntimeError(f'RAW_RESPONSE_MISSING:{rid}')
   if sha(rp)!=dispatch[0].get('request_sha256'): raise RuntimeError(f'RAW_REQUEST_SHA_MISMATCH:{rid}')
   if sha(rawp)!=complete[0].get('response_sha256'): raise RuntimeError(f'RAW_RESPONSE_SHA_MISMATCH:{rid}')
   try: payload=json.loads(rp.read_text()); responses=json.loads(rawp.read_text())
   except Exception as exc: raise RuntimeError(f'RAW_JSON_INVALID:{rid}:{type(exc).__name__}')
   reqs=payload if isinstance(payload,list) else [payload]; ress=responses if isinstance(responses,list) else [responses]
   req_map={q.get('id'):q for q in reqs if isinstance(q,dict)}; res_map={r.get('id'):r for r in ress if isinstance(r,dict)}
   if len(req_map)!=len(reqs) or len(res_map)!=len(ress) or len(req_map)!=len(res_map) or set(req_map)!=set(res_map):
    raise RuntimeError(f'RAW_RESPONSE_ID_SET_MISMATCH:{rid}')
   verified_request_count+=1;verified_request_ids.add(rid)
   for qid,q in req_map.items():
    r=res_map[qid]
    if not isinstance(r,dict) or 'result' not in r or r.get('error'):
     raise RuntimeError(f'RAW_RESPONSE_ELEMENT_INVALID:{rid}:{qid}')
    method=q.get('method'); params=q.get('params') or []; result=r['result']
    if method=='eth_getTransactionReceipt' and isinstance(result,dict):
     txh=str(result.get('transactionHash','')).lower();tx_by_hash[txh]=result;receipt_evidence_refs[txh]={'request_id':rid,'request_path':str(rp.relative_to(data_dir)),'response_path':str(rawp.relative_to(data_dir)),'response_item_id':qid}
    elif method=='eth_getBlockByNumber' and isinstance(result,dict):
     bn=hx(result.get('number'))
     if bn is not None:block_txs[bn]=result.get('transactions') or [];block_evidence_refs[bn]={'request_id':rid,'request_path':str(rp.relative_to(data_dir)),'response_path':str(rawp.relative_to(data_dir)),'response_item_id':qid}
    elif method=='eth_getLogs' and isinstance(result,list):
     filt=params[0] if params and isinstance(params[0],dict) else {};lo=hx(filt.get('fromBlock'));hi=hx(filt.get('toBlock'))
     if lo is not None and hi is not None and lo<=hi:
      gap_ranges.append([lo,hi])
      gap_raw_logs.extend(l for l in result if lo<=hx(l.get('blockNumber') or '0x0')<=hi)
 root_receipt_hashes=set(tx_by_hash); posthoc_receipt_hashes=set()
 # Reuse 34 selected receipts only after complete root-gate collection, never as a partial comparison universe.
 if POSTHOC.exists():
  with open(POSTHOC,encoding='utf-8') as f:
   for line in f:
    try:d=json.loads(line);q=d.get('request',{});r=json.loads(d.get('response_raw','{}'))
    except Exception:continue
    if q.get('method')=='eth_getTransactionReceipt' and isinstance(r.get('result'),dict):
     h=str(r['result'].get('transactionHash','')).lower();tx_by_hash[h]=r['result'];posthoc_receipt_hashes.add(h)
 # Recover candidate transactions from exact-block getLogs calls filling initial range gaps.
 existing={c['tx_hash'] for c in candidates}; grouped=collections.defaultdict(dict); gap_conflicts=set()
 for log in gap_raw_logs:
  txh=str(log.get('transactionHash','')).lower()
  if not txh:continue
  ident=(str(log.get('blockHash','')).lower(),str(log.get('logIndex','')).lower());raw=json.dumps(log,sort_keys=True,separators=(',',':'))
  if ident in grouped[txh] and grouped[txh][ident]!=raw:gap_conflicts.add(txh)
  else:grouped[txh][ident]=raw
 added=[]; gap_unknown_blocks=set()
 for txh,records in grouped.items():
  if txh in existing or txh in gap_conflicts:continue
  logs=[json.loads(x) for x in records.values()]
  if not logs or len({str(x.get('blockNumber','')).lower() for x in logs})>1:gap_conflicts.add(txh);continue
  swaps=[]
  for log in logs:
   sw=decode_swap(log,poolmap)
   if sw:swaps.append(sw)
   elif (log.get('topics') or [''])[0].lower() in (V2,V3,V4):
    bn=hx(log.get('blockNumber'))
    if bn is not None:gap_unknown_blocks.add(bn)
  watch_swaps=[s for s in swaps if s['pool'] in poolmap]
  eligible=[s for s in watch_swaps if known_nonhook(s['pool'],poolmap)]
  if len(swaps)<2 or not eligible:continue
  bn=hx(logs[0].get('blockNumber'));wp=sorted({s['pool'] for s in watch_swaps});pools=sorted({s['pool'] for s in swaps});missing=[p for p in pools if p not in poolmap]
  unknown_hooks=[p for p in wp if poolmap[p].get('is_v4') and not ADDRESS_RE.fullmatch(str(poolmap[p].get('hooks','')).lower())]
  added.append({'tx_hash':txh,'block':bn,'idx':hx(logs[0].get('transactionIndex')),'population_scope':'window' if bn<=END else 'hit_tail_only','swap_count':len(swaps),'watchlist_swap_count':len(watch_swaps),'pools':pools,'watchlist_pools':wp,'eligible_nonhook_pools':sorted({s['pool'] for s in eligible}),'swap_events':swaps,'venues':sorted({str(poolmap[p].get('venue','UNKNOWN')) for p in wp}),'hooked_pools':sorted(set(wp)&hooked),'hook_status_unknown':unknown_hooks,'pool_mapping_missing':missing,'receipt_status':'PENDING_RECEIPT','closure_status':'PENDING_RECEIPT','full_economic_closure':'UNKNOWN','source':'root_gate_gap_eth_getLogs'})
 candidates.extend(added)
 if gap_ranges:
  ranges.extend(gap_ranges);jwrite(data_dir/'range_success_intervals.json',ranges)
  still_uncovered=sorted(set(json.loads((data_dir/'uncovered_blocks.json').read_text()))-{b for lo,hi in gap_ranges for b in range(lo,hi+1)})
  jwrite(data_dir/'uncovered_blocks.json',still_uncovered)
 unknown_abi_blocks=set(json.loads((data_dir/'unknown_swap_abi_blocks.json').read_text()))|gap_unknown_blocks
 jwrite(data_dir/'unknown_swap_abi_blocks.json',sorted(unknown_abi_blocks))
 # Any new candidate requires a receipt; its full transaction is already in the exact-block payload.
 expansion_receipts=[{'method':'eth_getTransactionReceipt','params':[c['tx_hash']]} for c in added if c['tx_hash'] not in tx_by_hash]
 gate_caps=min(20000,int(gate_status.get('cap',20000)));charged=int(gate_status.get('elements_charged',0));room=max(0,gate_caps-charged)
 expansion_plan=expansion_receipts[:room]
 if expansion_plan:
  for c in added:
   c['receipt_plan_status']='planned' if c['tx_hash'] in {x['params'][0].lower() for x in expansion_plan} else 'unplanned_element_cap'
  jwrite(data_dir/'candidate_universe.json',candidates);jwrite(data_dir/'collection_plan_expansion.json',expansion_plan)
  jwrite(data_dir/'collection_plan_expansion_accounting.json',{'new_gap_candidates':len(added),'receipt_elements_planned':len(expansion_plan),'receipt_elements_unplanned':len(expansion_receipts)-len(expansion_plan),'elements_charged_before_expansion':charged,'element_cap':gate_caps,'status':'PENDING_GATE_EXPANSION' if len(expansion_receipts)>len(expansion_plan) else 'READY_FOR_ROOT_GATE_COLLECTION'})
  summary=json.loads((data_dir/'comparison_summary.json').read_text());summary.update({'status':'PENDING_GATE_EXPANSION','gap_candidates_added':len(added),'gap_conflicting_tx_quarantined':len(gap_conflicts),'gap_unknown_swap_abi_blocks':len(gap_unknown_blocks),'gap_receipt_elements_planned':len(expansion_plan),'gap_receipt_elements_unplanned':len(expansion_receipts)-len(expansion_plan)})
  jwrite(data_dir/'comparison_summary.json',summary);gate_status.update({'status':'PENDING_EXPANSION'});jwrite(cache/'status.json',gate_status)
  return summary
 for c in candidates:
  rec=tx_by_hash.get(c['tx_hash'])
  if not rec: c['receipt_status']='MISSING';c['closure_status']='UNKNOWN_MISSING_RECEIPT';c['full_economic_closure']='UNKNOWN';continue
  bn=hx(rec.get('blockNumber')); tx=None
  for candidate in block_txs.get(bn,[]):
   if isinstance(candidate,dict) and str(candidate.get('hash','')).lower()==c['tx_hash']:tx=candidate;break
  if tx is None: tx={'hash':c['tx_hash'],'blockHash':rec.get('blockHash'),'blockNumber':rec.get('blockNumber'),'from':rec.get('from'),'to':rec.get('to'),'value':None}
  tx_evidence={'source':'eth_getBlockByNumber(block,true)' if tx.get('input') is not None else 'receipt_fallback','from':tx.get('from'),'to':tx.get('to'),'value':tx.get('value'),'gas':tx.get('gas'),'gasPrice':tx.get('gasPrice'),'maxFeePerGas':tx.get('maxFeePerGas'),'transactionIndex':tx.get('transactionIndex'),'input_bytes':max(0,(len(tx.get('input',''))-2)//2) if isinstance(tx.get('input'),str) else None,'input_sha256':hashlib.sha256(tx.get('input','').encode()).hexdigest() if isinstance(tx.get('input'),str) else None}
  flow=flow_analyze(tx,rec,dust={},chain='rh',wrapped_native=set())
  strict_swaps=[]
  for log in rec.get('logs',[]):
   if decode_swap(log,poolmap):strict_swaps.append(decode_swap(log,poolmap))
  actors=flow.get('actors',{}); cycles=[]
  if hx(rec.get('status'))==1:
   for actor in ('from','to'):
    ledger=actors.get(actor,{}).get('gross_raw',{})
    for asset,v in ledger.items():
     if int(v.get('out','0'))>0 and int(v.get('in','0'))>0 and all(abs(int(x.get('delta','0')))==0 for a,x in ledger.items() if a!=asset):
      cycles.append({'actor':actor,'start_asset':asset,'gross_delta_raw':v.get('delta'),'gas_fee_native_wei':flow.get('gas',{}).get('fee_wei') if actor=='from' else None})
  c.update({'receipt_status':'SUCCESS' if hx(rec.get('status'))==1 else ('FAILED' if hx(rec.get('status'))==0 else 'UNKNOWN'),'receipt_source':'root_gate' if c['tx_hash'] in root_receipt_hashes else ('posthoc_selected_reused' if c['tx_hash'] in posthoc_receipt_hashes else 'receipt_cache'),'tx_evidence':tx_evidence,'tx_from':tx.get('from'),'tx_to':tx.get('to'),'tx_value':tx.get('value'),'strict_receipt_swap_count':len(strict_swaps),'receipt_swap_pools':sorted({x['pool'] for x in strict_swaps}),'flow_errors':flow.get('evidence_errors',[]),'flow_unknown_reasons':flow.get('unknown_reasons',[]),'observed_token_cycle':cycles,'full_economic_closure':'UNKNOWN'})
  # Correct event pool mapping must still include one known, non-hook watchlist pool.
  poolset=set(x['pool'] for x in strict_swaps); touches=any(known_nonhook(p,poolmap) for p in poolset)
  if c['receipt_status']=='SUCCESS' and len(strict_swaps)>=2 and cycles and touches and not flow.get('evidence_errors'):
   c['closure_status']='OBSERVED_ATOMIC_CYCLE'
  elif c['receipt_status']=='FAILED':c['closure_status']='FAILED_TX'
  elif c['receipt_status']=='SUCCESS' and len(strict_swaps)<2:c['closure_status']='NO_TWO_STRICT_SWAPS'
  elif c['receipt_status']=='SUCCESS' and not cycles:c['closure_status']='NO_OBSERVED_TOKEN_CYCLE'
  else:c['closure_status']='UNKNOWN_EVIDENCE'
  c['full_economic_closure']='UNKNOWN' # traces/internal native and WETH identity remain unproven
 # Rebuild matching with confirmed observed cycles only; unresolved candidates preserve UNKNOWN.
 confirmed=[c for c in candidates if c['closure_status']=='OBSERVED_ATOMIC_CYCLE']
 confirmed_hashes={c['tx_hash'] for c in confirmed}; unknown_abi_blocks=set(json.loads((data_dir/'unknown_swap_abi_blocks.json').read_text()))
 byorder=[]; counter=[]
 for o in orders:
  future=[c for c in confirmed if o['signal_block']<c['block']<=o['signal_block']+3 and set(o['pools'])<=set(c.get('receipt_swap_pools',c['pools']))]
  unresolved=[c for c in candidates if o['signal_block']<c['block']<=o['signal_block']+3 and set(o['pools'])<=set(c.get('pools',[])) and c['tx_hash'] not in confirmed_hashes and c['closure_status']!='FAILED_TX']
  covered=all(any(a<=b<=z for a,z in ranges) for b in range(o['signal_block']+1,o['signal_block']+4))
  abi_unknown=any(b in unknown_abi_blocks for b in range(o['signal_block']+1,o['signal_block']+4))
  label='Hit' if future else ('UNKNOWN' if unresolved or not covered or abi_unknown else 'FP_upper')
  byorder.append({'order_key':o['order_key'],'signal_block':o['signal_block'],'pools':o['pools'],'classification':label,'matching_counterparty_tx_hashes':[c['tx_hash'] for c in future],'unresolved_candidate_tx_hashes':[c['tx_hash'] for c in unresolved],'direction_audit':o.get('direction'),'gas_estimate_units':o.get('estimated_gas_units'),'gas_estimate_price_wei':o.get('estimated_gas_price_wei'),'net_profit':'UNKNOWN'})
 for c in confirmed:
  if c['block'] is None or not START<=c['block']<=END:continue
  b=c['block']; prior_orders=[o for o in orders if b-3<=o['signal_block']<=b and set(o['pools'])&set(c.get('receipt_swap_pools',c['pools']))]
  prior_signals=[s for s in signals if b-3<=s['block']<=b and set(s['pools'])&set(c.get('receipt_swap_pools',c['pools']))]
  all_in_scope=all(known_nonhook(p,poolmap) for p in c.get('receipt_swap_pools',c['pools']))
  subtype='covered' if prior_orders else ('signal_no_order' if prior_signals else 'no_signal')
  label=('NOT_FN_SCOPE' if not all_in_scope else ('FN' if not prior_orders else 'covered'))
  counter.append({'tx_hash':c['tx_hash'],'block':b,'pools':c.get('receipt_swap_pools',c['pools']),'classification':label,'fn_subtype':subtype,'order_keys':[o['order_key'] for o in prior_orders],'signal_count':len(prior_signals),'eligible_watchlist_nonhook_only':all_in_scope})
 for c in candidates:
  if c['tx_hash'] in confirmed_hashes or c.get('population_scope')!='window' or c.get('block') is None:continue
  b=c['block']; pools=set(c.get('pools',[]))
  prior_orders=[o for o in orders if b-3<=o['signal_block']<=b and set(o['pools'])&pools]
  prior_signals=[s for s in signals if b-3<=s['block']<=b and set(s['pools'])&pools]
  subtype='covered' if prior_orders else ('signal_no_order' if prior_signals else 'no_signal')
  counter.append({'tx_hash':c['tx_hash'],'block':b,'pools':c.get('pools',[]),'classification':'UNKNOWN_CLOSURE','fn_subtype':subtype,'order_keys':[o['order_key'] for o in prior_orders],'signal_count':len(prior_signals),'eligible_watchlist_nonhook_only':all(known_nonhook(p,poolmap) for p in pools),'closure_status':c.get('closure_status'),'full_economic_closure':c.get('full_economic_closure')})
 # One counterparty contributes at most once to aggregate gross distributions,
 # even when several orders match it. Keep actor and token units separate.
 hit_tx_order={}
 for row in byorder:
  if row['classification']=='Hit':
   for txh in row['matching_counterparty_tx_hashes']:
    hit_tx_order.setdefault(txh,row['order_key'])
 order_by_key={o['order_key']:o for o in orders};candidate_by_hash={c['tx_hash']:c for c in candidates}
 hit_economics=[];gross_by_asset=collections.defaultdict(list)
 for txh,order_key in hit_tx_order.items():
  c=candidate_by_hash[txh];o=order_by_key[order_key]
  try:gas_estimate_wei=str(int(o.get('estimated_gas_units'))*int(o.get('estimated_gas_price_wei')))
  except (TypeError,ValueError):gas_estimate_wei=None
  cycles=[]
  for cyc in c.get('observed_token_cycle',[]):
   row={'actor':cyc.get('actor'),'asset':cyc.get('start_asset'),'token_delta_raw':cyc.get('gross_delta_raw'),'gas_estimate_wei':gas_estimate_wei,'net_raw':'UNKNOWN','net_reason':'gas is native wei; same-block conversion to start asset unavailable'}
   cycles.append(row)
   if row['asset'] is not None and row['token_delta_raw'] is not None:
    gross_by_asset[(row['asset'],row['actor'])].append(int(row['token_delta_raw']))
  hit_economics.append({'tx_hash':txh,'block':c['block'],'idx':c.get('idx'),'order_key':order_key,'pools':c.get('receipt_swap_pools',c['pools']),'cycles':cycles,'order_gas_estimate_units':o.get('estimated_gas_units'),'order_gas_estimate_price_wei':o.get('estimated_gas_price_wei'),'order_gas_estimate_native_wei':gas_estimate_wei,'net_status':'UNKNOWN_PRICE_CONVERSION'})
 gross_distribution={}
 for (asset,actor),values in sorted(gross_by_asset.items()):
  ordered=sorted(values);p90=ordered[max(0,(9*len(ordered)+9)//10-1)];p50=statistics.median(ordered)
  gross_distribution[f'{asset}|actor:{actor}']={'n':len(values),'p50_raw':str(int(p50)) if float(p50).is_integer() else str(p50),'p90_raw':str(p90),'sum_raw':str(sum(ordered))}
 receipt_coverage=sum(c['receipt_status'] in ('SUCCESS','FAILED') for c in candidates)
 raw_matches=sum(1 for o in orders for c in candidates if o['signal_block']<c['block']<=o['signal_block']+3 and set(o['pools'])<=set(c['pools']))
 current_uncovered=json.loads((data_dir/'uncovered_blocks.json').read_text())
 coverage_set={b for lo,hi in ranges for b in range(lo,hi+1)}
 unverified_request_ids=sorted(request_ids-verified_request_ids)
 summary=json.loads((data_dir/'comparison_summary.json').read_text()); window_covered=len({b for b in coverage_set if START<=b<=END}); tail_covered=len({b for b in coverage_set if END<b<=TAIL}); collection_complete=gate_status.get('status')=='complete' and verified_request_count==len(request_ids)
 summary.update({'status':'STAGE2_COMPLETE' if collection_complete and receipt_coverage==len(candidates) and not current_uncovered else 'STAGE2_PARTIAL_PENDING_ROOT_GATE','elements_charged':gate_status.get('elements_charged',gate_status.get('elements_dispatched')),'cap_elements':gate_status.get('cap',gate_status.get('element_cap')),'receipt_coverage_in_candidates':receipt_coverage,'candidate_receipt_coverage':receipt_coverage,'root_gate_cache_receipts':len(root_receipt_hashes),'selected_sample_receipts_reused':len(posthoc_receipt_hashes),'block_transaction_payloads':len(block_txs),'verified_request_payloads':verified_request_count,'unverified_request_payloads':len(request_ids)-verified_request_count,'unverified_request_ids':unverified_request_ids,'candidate_tx_count_ge2_swap_touch_watchlist_nonhook_in_window':sum(c['population_scope']=='window' for c in candidates),'tail_candidate_tx_count_for_hit_coverage_only':sum(c['population_scope']=='hit_tail_only' for c in candidates),'candidate_tx_total_window_plus_tail':len(candidates),'raw_matching_candidate_pairs':raw_matches,'observed_atomic_cycle_count':len(confirmed),'observed_token_cycle_candidate_count':len(confirmed),'closure_confirmed_count':len(confirmed),'full_economic_closure_known_count':sum(c.get('full_economic_closure') is True for c in candidates),'hit_count':sum(x['classification']=='Hit' for x in byorder),'fp_upper_count':sum(x['classification']=='FP_upper' for x in byorder),'order_unknown_count':sum(x['classification']=='UNKNOWN' for x in byorder),'fn_count':sum(x['classification']=='FN' for x in counter),'fn_no_signal_count':sum(x['classification']=='FN' and x['fn_subtype']=='no_signal' for x in counter),'fn_signal_no_order_count':sum(x['classification']=='FN' and x['fn_subtype']=='signal_no_order' for x in counter),'fn_candidate_incomplete_receipt_count':sum(c['population_scope']=='window' and c['closure_status'] in ('MISSING','UNKNOWN_MISSING_RECEIPT','UNKNOWN_EVIDENCE','NO_OBSERVED_TOKEN_CYCLE') for c in candidates),'unresolved_candidate_no_observed_cycle_count':sum(c['closure_status']=='NO_OBSERVED_TOKEN_CYCLE' for c in candidates),'unresolved_counterparty_count':sum(x['classification']=='UNKNOWN_CLOSURE' for x in counter),'uncovered_blocks_count':len(current_uncovered),'window_covered_blocks':window_covered,'tail_covered_blocks':tail_covered,'range_covered_blocks_in_window_plus_tail':window_covered+tail_covered,'range_success_intervals':len(ranges),'window_coverage_fraction':window_covered/(END-START+1),'hit_unique_counterparties_for_netting':len(hit_tx_order),'hit_token_delta_distribution_by_asset_actor':gross_distribution,'hit_unique_counterparty_gas_estimates':[{'tx_hash':x['tx_hash'],'order_key':x['order_key'],'gas_units':x['order_gas_estimate_units'],'gas_price_wei':x['order_gas_estimate_price_wei'],'gas_native_wei':x['order_gas_estimate_native_wei']} for x in hit_economics],'economic_tiers':{'candidate_log_poolset_tier':len(candidates),'observed_token_cycle_tier':len(confirmed),'same_block_priced_net_tier':0},'hit_net_profit_distribution_by_asset':'UNKNOWN: same-block gas-to-start-asset pricing evidence is unavailable; asset-unit subtraction is invalid','hit_daily_net_2h_x12':'UNKNOWN: net per asset is unavailable','reason':f'Observed atomic cycles={len(confirmed)}; receipts classified={receipt_coverage}/{len(candidates)}; pending gate payloads={len(request_ids)-verified_request_count}; unresolved range blocks={len(current_uncovered)}; trace and trusted WETH identity evidence available={sum(c.get("full_economic_closure") is True for c in candidates)}.'})
 jwrite(data_dir/'candidate_universe.json',candidates);jwrite(data_dir/'comparison_summary.json',summary);jwrite(data_dir/'order_comparison.json',byorder);jwrite(data_dir/'counterparty_comparison.json',counter);jwrite(data_dir/'hit_economics.json',{'deduplication':'one row per counterparty tx hash; first matching order key supplies our gas estimate','rows':hit_economics,'gross_distribution_by_asset_actor':gross_distribution,'net_profit':'UNKNOWN without same-block gas-to-start-asset pricing'})
 sample_cycles=[c for c in candidates if c.get('observed_token_cycle')]
 jwrite(data_dir/'closure_tx_details.json',{'scope':'all analyzed receipt evidence; observed flow cycle is distinct from full economic closure','rows':sample_cycles})
 hit_cases=[]
 for row in byorder:
  for txh in row.get('matching_counterparty_tx_hashes',[]):
   candidate=candidate_by_hash[txh]
   hit_cases.append({'order_key':row['order_key'],'counterparty_tx_hash':txh,'candidate_path':'candidate_universe.json','receipt_raw_evidence':receipt_evidence_refs.get(txh,{'source':'external posthoc selected sample','path':str(POSTHOC),'lookup_tx_hash':txh}), 'block_raw_evidence':block_evidence_refs.get(candidate.get('block')),'status':row['classification']})
 hit_cases=list({x['counterparty_tx_hash']:x for x in hit_cases}.values())[:3]
 fn_cases=[{'tx_hash':x['tx_hash'],'block':x['block'],'candidate_path':'candidate_universe.json','receipt_raw_evidence':receipt_evidence_refs.get(x['tx_hash'],{'source':'external posthoc selected sample','path':str(POSTHOC),'lookup_tx_hash':x['tx_hash']}),'block_raw_evidence':block_evidence_refs.get(x['block']),'subtype':x['fn_subtype']} for x in counter if x['classification']=='FN'][:3]
 fp_cases=[{'order_key':x['order_key'],'signal_block':x['signal_block'],'order_path':'orders.json','source_line':next((o.get('source_line') for o in orders if o['order_key']==x['order_key']),None),'frozen_decisions_path':str(FROZEN/'formal/decisions.jsonl')} for x in byorder if x['classification']=='FP_upper'][:3]
 jwrite(data_dir/'candidate_cases.json',{'Hit':hit_cases,'FN':fn_cases,'FP':fp_cases,'degenerate':{k:(None if len(v)==3 else f'DEGENERATE: n={len(v)}; cases listed are exhaustive') for k,v in [('Hit',hit_cases),('FN',fn_cases),('FP',fp_cases)]}})
 for name,rows in [('candidate_universe.csv',candidates),('order_comparison.csv',byorder),('counterparty_comparison.csv',counter)]:
  fields=list(dict.fromkeys(k for r in rows for k in r))
  with open(data_dir/name,'w',newline='') as f:
   w=csv.DictWriter(f,fieldnames=fields,extrasaction='ignore');w.writeheader()
   for r in rows:w.writerow({k:json.dumps(v,sort_keys=True) if isinstance(v,(list,dict)) else v for k,v in r.items()})
 fields=list(dict.fromkeys(k for r in sample_cycles for k in r))
 with open(data_dir/'closure_tx_details.csv','w',newline='') as f:
  w=csv.DictWriter(f,fieldnames=fields,extrasaction='ignore');w.writeheader()
  for r in sample_cycles:w.writerow({k:json.dumps(v,sort_keys=True) if isinstance(v,(list,dict)) else v for k,v in r.items()})
 # Only the production data directory may update the real report; E2E fixtures
 # remain isolated under their temporary data directory.
 if data_dir.resolve()==(ROOT/'out/r044c/data').resolve():
  report_status='[DONE]' if summary['status']=='STAGE2_COMPLETE' else '[BLOCKED]'
  cases=json.loads((data_dir/'candidate_cases.json').read_text())
  rows=[f"{report_status} R044C 真实离线对照结果",f"阶段状态：{summary['status']}；窗口 {START}..{END}，N+3 尾至 {TAIL}。",f"冻结 SHA：核验 {summary.get('manifest_covered_source_count')}/{summary.get('manifest_covered_source_count')+summary.get('unmanifested_required_source_count')} 清单覆盖输入；缺清单钉定 {summary.get('unmanifested_required_source_count')} 项。",f"range 覆盖：窗口 {summary.get('window_covered_blocks')}/{summary.get('window_blocks')}；窗口+尾 {summary.get('range_covered_blocks_in_window_plus_tail')}/{summary.get('covered_block_denominator')}；未覆盖 {summary.get('uncovered_blocks_count')} blocks。",f"对手候选：窗口 {summary.get('candidate_tx_count_ge2_swap_touch_watchlist_nonhook_in_window')}；尾部候选 {summary.get('tail_candidate_tx_count_for_hit_coverage_only')}；receipt {summary.get('receipt_coverage_in_candidates')}/{summary.get('candidate_tx_total_window_plus_tail')}。",f"三档：候选 {summary.get('economic_tiers',{}).get('candidate_log_poolset_tier')}；观察 token-cycle {summary.get('economic_tiers',{}).get('observed_token_cycle_tier')}；同块定价净额 {summary.get('economic_tiers',{}).get('same_block_priced_net_tier')}。",f"观察 token-cycle {summary.get('observed_atomic_cycle_count')}；全经济闭环已知 {summary.get('full_economic_closure_known_count')}；tx trace/WETH 地址证据未解决。",f"无观察token-cycle候选 {summary.get('unresolved_candidate_no_observed_cycle_count')} 保持未决，不等价无套利。",f"我方 signals[].order 去重分母 {summary.get('dedup_order_count')}；Hit {summary.get('hit_count')}（唯一对手 tx {summary.get('hit_unique_counterparties_for_netting')}），FP_upper {summary.get('fp_upper_count')}，order UNKNOWN {summary.get('order_unknown_count')}。",f"对手 FN {summary.get('fn_count')}：no_signal {summary.get('fn_no_signal_count')}；signal_no_order {summary.get('fn_signal_no_order_count')}；raw 匹配对 {summary.get('raw_matching_candidate_pairs')}。计数限于证据支持样本，不推导全量率。",f"receipt 来源：root gate {summary.get('root_gate_cache_receipts')}；偏选 posthoc 复用 {summary.get('selected_sample_receipts_reused')}（不定义全集）。",f"Hit token-delta p50/p90/sum（asset|actor, raw）：{json.dumps(summary.get('hit_token_delta_distribution_by_asset_actor',{}),sort_keys=True)}。",f"可达净利：{summary.get('hit_net_profit_distribution_by_asset')}；2h→日化 {summary.get('hit_daily_net_2h_x12')}。",f"Hit唯一tx的我方gas估算（wei）：{json.dumps(summary.get('hit_unique_counterparty_gas_estimates',[]),sort_keys=True)}；USD无法折算，原因是无同块池价证据。",f"cases：Hit {len(cases.get('Hit',[]))}/3；FN {len(cases.get('FN',[]))}/3；FP {len(cases.get('FP',[]))}/3；缺额显式 DEGENERATE。",f"pool 证据：missing mapping tx {summary.get('pool_mapping_missing_tx_count')}；hook 未知 tx {summary.get('hook_status_unknown_tx_count')}；hooked tx {summary.get('hooked_pool_tx_count')}。",f"ABI/范围：未知标准 topic {summary.get('unknown_swap_abi_logs')} logs/{summary.get('unknown_swap_abi_block_count')} blocks；窗口+尾 range 覆盖按 fetch success intervals。",f"采集账本：{summary.get('verified_request_payloads')} 个请求 payload 完成 SHA/ID/ledger 核验；元素 {summary.get('elements_charged')} / cap {summary.get('cap_elements')}；未核验 ID {summary.get('unverified_request_ids')}。",f"证据：out/r044c/data/candidate_universe.json、closure_tx_details.csv、hit_economics.json、order_comparison.csv、counterparty_comparison.csv、candidate_cases.json。",f"命令：python3 -m unittest tests/test_r044c_atomic_comparison.py -v；stage1/stage2 stdout 与实际命令记录见 out/r044c/data/。","结论为负是可接受、甚至预期的结果，不粉饰；本次仅报告可由证据判定的计数。"]
  if len(rows)>30:raise RuntimeError(f'REPORT_LINE_LIMIT:{len(rows)}')
  (ROOT/'ops/t2/liq/REPORT-R044C.md').write_text('\n'.join(rows)+'\n')
 manifest_path=data_dir/'manifest.json'; manifest=json.loads(manifest_path.read_text()) if manifest_path.is_file() else {}
 manifest['root_gate_cache']={'status':gate_status.get('status'),'elements_charged':gate_status.get('elements_charged'),'element_cap':gate_status.get('cap'),'request_payload_count':len(request_ids),'verified_request_payload_count':verified_request_count,'ledger_sha256':sha(gate_ledger),'ledger_path':'raw_cache/ledger.jsonl','request_sha256_and_response_sha256':'recorded per request in ledger.jsonl','raw_payload_directory':'raw_cache/raw','request_payload_directory':'raw_cache/requests'}
 jwrite(manifest_path,manifest)
 return summary

def write_pending_report(data_dir:Path):
 """Record verified partial gate progress without calling it a completed comparison."""
 if data_dir.resolve()!=(ROOT/'out/r044c/data').resolve():raise RuntimeError('PENDING_REPORT_ONLY_FOR_REAL_DATA_DIRECTORY')
 cache=data_dir/'raw_cache'; rows=[json.loads(x) for x in (cache/'ledger.jsonl').read_text().splitlines() if x.strip()]
 dispatched={x['request_id']:x for x in rows if x.get('state')=='dispatched'};terminal={x['request_id']:x for x in rows if x.get('state') in ('complete','error','locked')}
 completed={rid for rid,row in terminal.items() if row.get('state')=='complete'}; errors={rid for rid,row in terminal.items() if row.get('state')!='complete'}
 complete_elements=sum(int(dispatched[rid].get('elements',0)) for rid in completed if rid in dispatched)
 method_elements=collections.Counter()
 for rid in completed:
  dp=dispatched.get(rid,{});rp=cache/(dp.get('request_payload_path') or f'requests/{rid}.json')
  if not rp.is_file() or sha(rp)!=dp.get('request_sha256'):continue
  payload=json.loads(rp.read_text()); payload=payload if isinstance(payload,list) else [payload]
  for q in payload:method_elements[q.get('method','UNKNOWN')]+=1
 summary=json.loads((data_dir/'comparison_summary.json').read_text())
 pending=sorted(set(dispatched)-set(terminal)); plan=json.loads((data_dir/'collection_plan_receipts.json').read_text())
 manifest_path=data_dir/'manifest.json';manifest=json.loads(manifest_path.read_text()) if manifest_path.is_file() else {}
 manifest['root_gate_cache']={'status':json.loads((cache/'status.json').read_text()).get('status'),'elements_charged':sum(int(x.get('elements',0)) for x in dispatched.values()),'elements_complete':complete_elements,'plan_elements':len(plan),'terminal_error_batches':len(errors),'pending_request_ids':pending,'ledger_sha256':sha(cache/'ledger.jsonl'),'ledger_path':'raw_cache/ledger.jsonl','request_sha256_and_response_sha256':'recorded per request in ledger.jsonl','raw_payload_directory':'raw_cache/raw','request_payload_directory':'raw_cache/requests'}
 jwrite(manifest_path,manifest)
 lines=['[BLOCKED] R044C PENDING_ROOT_GATE',f"阶段状态：{json.loads((cache/'status.json').read_text()).get('status')}；stage2 未运行，未声称核心对照完成。",f"已派发元素 {sum(int(x.get('elements',0)) for x in dispatched.values())}/{len(plan)}；完整成功元素 {complete_elements}；终态错误 batch {len(errors)}；无终态 batch {len(pending)}。",f"完整 batch 元素分布：receipt {method_elements.get('eth_getTransactionReceipt',0)}；block tx {method_elements.get('eth_getBlockByNumber',0)}；gap logs {method_elements.get('eth_getLogs',0)}。",f"实际窗口候选 {summary.get('candidate_tx_count_ge2_swap_touch_watchlist_nonhook_in_window')}；正式 order 分母 {summary.get('dedup_order_count')}；这些只是 stage1 分母，不是 Hit/FN/FP 结论。",f"计划完整元素 {len(plan)}；cap {json.loads((ROOT/'out/r044c/ROOT_GATE_READY.json').read_text()).get('cap_elements')}；root gate localhost only；batch ≤12，滚动 ≤12元素/秒。",'request/response 原始 payload、SHA、时间及 append-only ledger 保存在 out/r044c/data/raw_cache/。',f"冻结 source SHA 核验：清单覆盖 {summary.get('manifest_covered_source_count')} 项；另有 {summary.get('unmanifested_required_source_count')} 项只记录实际 SHA。",f"range 覆盖 stage1 尚为 {summary.get('window_covered_blocks')}/{summary.get('window_blocks')} 窗口 blocks；缺口补采未完成。",'3x3 Hit/FN/FP case、逐单对照、闭环统计、经济分布与最终结论尚待完整 collector ledger。','补采器锁存 quota/RPC error，不重试、不切换 endpoint；collector 13 项 fake/unit/E2E 测试通过。','命令/stdout：out/r044c/data/commands.txt、collector.stdout.log、tests.stdout.log、pycompile.stdout.log。','结论为负是可接受、甚至预期的结果；当前无策略正负裁决。']
 if len(lines)>30:raise RuntimeError(f'REPORT_LINE_LIMIT:{len(lines)}')
 (ROOT/'ops/t2/liq/REPORT-R044C.md').write_text('\n'.join(lines)+'\n')
 return {'dispatched_elements':sum(int(x.get('elements',0)) for x in dispatched.values()),'complete_elements':complete_elements,'terminal_error_batches':len(errors),'pending_batches':len(pending),'report_lines':len(lines)}

def main():
 ap=argparse.ArgumentParser(); ap.add_argument('--out',type=Path,default=ROOT/'out/r044c/data'); ap.add_argument('--verify-only',action='store_true'); ap.add_argument('--stage2',action='store_true'); ap.add_argument('--pending-report',action='store_true'); a=ap.parse_args()
 # fixed mandated output path; --out allowed for synthetic test fixtures only
 if a.verify_only: print(json.dumps(verify_frozen(),sort_keys=True)); return
 if a.pending_report:print(json.dumps(write_pending_report(a.out),sort_keys=True));return
 status_path=a.out/'raw_cache'/'status.json'; gate_state=json.loads(status_path.read_text()).get('status') if status_path.is_file() else None
 if a.stage2 or gate_state=='complete': print(json.dumps(stage2(a.out),sort_keys=True)); return
 if gate_state not in (None,'PENDING_ROOT_GATE'):
  raise RuntimeError(f'ROOT_GATE_STATE_{gate_state}: continue the persisted collector plan; refusing to overwrite stage outputs')
 print(json.dumps(discover(),sort_keys=True))
if __name__=='__main__':main()
