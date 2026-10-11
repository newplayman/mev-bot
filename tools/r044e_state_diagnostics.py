#!/usr/bin/env python3
"""Offline, evidence-preserving R044E tri-state diagnostics."""
import argparse,csv,gzip,hashlib,json,subprocess,re
from collections import Counter,defaultdict
from pathlib import Path

FROZEN=Path('/Volumes/My Passport/Local-Migrations/codex-t2/r044-shadow/20261010T202745Z-formal-frozen')
SOURCE=Path('/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-r044-alchemy-tenblock')
ROOT=Path(__file__).resolve().parents[1]
D_DATA=ROOT/'out/r044d/data'
EXPECTED_D516_BASELINE=516

def sha(p):
 h=hashlib.sha256()
 with open(p,'rb') as f:
  for b in iter(lambda:f.read(1024*1024),b''):h.update(b)
 return h.hexdigest()
def readj(p):return json.loads(Path(p).read_text())
def writej(p,x):Path(p).write_text(json.dumps(x,indent=2,sort_keys=True)+'\n')
def bootstrap_summary(metrics):
 c=metrics.get('bootstrap_job_counts') if isinstance(metrics,dict) else None
 if not isinstance(c,dict) or not all(isinstance(c.get(k),int) for k in ('jobs_ok','jobs_failed')):return {'jobs_ok':None,'jobs_failed':None,'total':None,'failure_rate':None,'status':'UNKNOWN_MISSING_METRICS'}
 ok,failed=c['jobs_ok'],c['jobs_failed'];n=ok+failed
 return {'jobs_ok':ok,'jobs_failed':failed,'total':n,'failure_rate':failed/n if n else None,'status':'OK' if n else 'DEGENERATE'}
def bootstrap_join_evidence(metrics):
 c=metrics.get('bootstrap_job_counts') if isinstance(metrics,dict) else None
 return bool(isinstance(c,dict) and (c.get('failed_job_associations') or c.get('job_tx_pool_join')))
def bootstrap_tx_attribution(global_counts, join_evidence):return 'ATTRIBUTED' if join_evidence else 'UNKNOWN'
def route_evidence(evidence):return any(x.get('same_path_proven') is True for x in evidence)
def causal_category(reason,evidence=None):
 e=evidence or {}
 if e.get('source_fixable') and e.get('engine_change'):return 'BOTH_PROVEN'
 if e.get('source_fixable'):return 'SOURCE_FIXABLE_PROVEN'
 if e.get('engine_change'):return 'ENGINE_CHANGE_PROVEN'
 return 'UNKNOWN'
def reconcile_metric(file_rows,metrics):
 reported=metrics.get('tri',{}).get('state_incomplete_count'); truncated=metrics.get('tri',{}).get('records_truncated');delta=None if reported is None else reported-file_rows
 return {'reported':reported,'delta':delta,'status':'METRIC_RECORDS_TRUNCATED' if delta is not None and delta==truncated else ('MATCH' if delta==0 else 'UNKNOWN')}
def validate_frozen(manifest,root):
 errors=[]
 for rel,want in manifest.items():
  p=Path(root)/rel
  if not p.is_file():errors.append('MISSING:'+rel)
  elif sha(p)!=want:errors.append('SHA_MISMATCH:'+rel)
 if errors:raise ValueError('frozen input validation failed: '+','.join(errors))
 return {rel:{'sha256':want,'expected':want,'match':True} for rel,want in manifest.items()}
def pools(r):
 c=r.get('cycle') or {}; return list(dict.fromkeys([x.lower() for x in ([r.get('trigger_pool')] + (c.get('pools') or [])) if x]))
def source_index():
 files=['rh_engine/src/tri_runner.rs','rh_tri/src/quote.rs','rh_tri/src/size.rs','rh_engine/src/main.rs']
 out=[]
 for f in files:
  p=SOURCE/f
  if p.exists():
   lines=p.read_text(errors='replace').splitlines()
   for n,s in enumerate(lines,1):
    if any(k in s for k in ['MISSING_LOCAL_MARKET_REFERENCE','LOCAL_STATE_NOT_INITIALIZED','window.initialized','cycle_windows','quote_cycle','Eager bootstrap complete']):out.append({'file':f,'line':n,'text':s.strip()})
 return out

def finalize(outdir):
 outdir=Path(outdir); mp=outdir/'manifest.json'; obj=readj(mp); obj['outputs']={p.name:sha(p) for p in sorted(outdir.iterdir()) if p.is_file() and p.name!='manifest.json'}; obj['artifact_sources']={str(p.relative_to(ROOT)):sha(p) for p in [ROOT/'tools/r044e_state_diagnostics.py',ROOT/'tests/test_r044e_state_diagnostics.py',ROOT/'ops/t2/liq/REPORT-R044E.md'] if p.exists()}; writej(mp,obj)

def run(outdir):
 outdir=Path(outdir);outdir.mkdir(parents=True,exist_ok=True)
 frozen_manifest=readj(FROZEN/'FROZEN_SHA256.json'); hashes=validate_frozen(frozen_manifest,FROZEN)
 tri=FROZEN/'formal/tri_decisions.jsonl'; ctr=Counter(); reasonvenues=defaultdict(Counter); causal_counts=Counter(); pool_rows=defaultdict(lambda:{'rows':0,'blocks':set(),'reasons':Counter(),'venues':Counter(),'legs':Counter()}); cyc=defaultdict(lambda:{'rows':0,'pools':set(),'reasons':Counter(),'blocks':set()}); rows=0; invalid=0; cases=[]; case_families=set(); venue_missing_rows=0; tri_block_pools=set()
 watchlist=readj(FROZEN/'pack/inputs/watchlist.json').get('pools',{})
 with tri.open() as f, (outdir/'tri_incomplete_rows.csv').open('w') as cf:
  w=csv.DictWriter(cf,lineterminator='\n',fieldnames=['source_line','block','trigger_pool','cycle_pools','reason_pool_id','venue','leg_count','reason','state_complete','candidate_class','cycle_key','raw_sha256','raw_json']);w.writeheader()
  for ln,line in enumerate(f,1):
   try:r=json.loads(line)
   except Exception:invalid+=1;continue
   if r.get('state_complete') is not False:continue
   rows+=1; reason=str(r.get('state_incomplete_reason') or 'UNKNOWN_REASON'); pp=pools(r); block=r.get('block'); venue=r.get('venue') or 'UNKNOWN'; venue_missing_rows += int(not r.get('venue')); legs=len(r.get('cycle',{}).get('pools') or [])
   ctr[reason]+=1; causal_counts[causal_category(reason)]+=1; reasonvenues[reason][venue]+=1; ck=f"{block}|"+'|'.join(sorted(pp))
   cl='UNKNOWN'
   if reason.startswith('LOCAL_STATE_NOT_INITIALIZED'):cl='INITIALIZATION_OR_RUNTIME_WINDOW_REASON'
   elif reason=='MISSING_LOCAL_MARKET_REFERENCE':cl='REFERENCE_FIELD_MISSING_CAUSE_UNRESOLVED'
   rawsha=hashlib.sha256(line.encode()).hexdigest()
   w.writerow({'source_line':ln,'block':block,'trigger_pool':r.get('trigger_pool'),'cycle_pools':';'.join(pp),'reason_pool_id':(re.search(r'(?:MISSING_POOL_STATE|MISSING_POOL_META|MISSING_WINDOW):\s*(0x[0-9a-fA-F]+)',reason).group(1).lower() if re.search(r'(?:MISSING_POOL_STATE|MISSING_POOL_META|MISSING_WINDOW):\s*(0x[0-9a-fA-F]+)',reason) else ''),'venue':venue,'leg_count':legs,'reason':reason,'state_complete':False,'candidate_class':cl,'cycle_key':ck,'raw_sha256':rawsha,'raw_json':line.rstrip()})
   cy=cyc[ck];cy['rows']+=1;cy['pools'].update(pp);cy['blocks'].add(block);cy['reasons'][reason]+=1
   for pool in pp:
    tri_block_pools.add((block,pool))
    x=pool_rows[pool];x['rows']+=1;x['blocks'].add(block);x['reasons'][reason]+=1;x['venues'][venue]+=1;x['legs'][legs]+=1
   family=reason.split(':',1)[0]
   if family not in case_families and len(cases)<10:
    case_families.add(family);cases.append({'family':family,'source_line':ln,'raw_sha256':rawsha,'reason':reason,'block':block,'trigger_pool':r.get('trigger_pool'),'pools':pp,'cycle':r.get('cycle'),'venue':venue,'metadata_fields':sorted(r.keys()),'raw_json':line.rstrip()})
 # pool and cycle association
 with (outdir/'pool_associations.csv').open('w') as f:
  w=csv.writer(f,lineterminator='\n');w.writerow(['pool','incomplete_rows','unique_blocks','watchlist_venue','watchlist_is_v3','watchlist_is_v4','metadata_present','reasons_json','venues_json','leg_counts_json'])
  for p,x in sorted(pool_rows.items()):
   meta=watchlist.get(p,{})
   w.writerow([p,x['rows'],len(x['blocks']),meta.get('venue','UNKNOWN'),meta.get('is_v3','UNKNOWN'),meta.get('is_v4','UNKNOWN'),bool(meta),json.dumps(x['reasons'],sort_keys=True),json.dumps(x['venues'],sort_keys=True),json.dumps(x['legs'],sort_keys=True)])
 with (outdir/'cycle_associations.csv').open('w') as f:
  w=csv.writer(f,lineterminator='\n');w.writerow(['cycle_key','rows','unique_pools','unique_blocks','reasons_json'])
  for k,x in sorted(cyc.items()):w.writerow([k,x['rows'],len(x['pools']),len(x['blocks']),json.dumps(x['reasons'],sort_keys=True)])
 # One streaming pass over frozen responses; do not assign global failures to transactions.
 rpc_ctr=Counter(); rpc_sample=[]; rpc_n=0; gz=FROZEN/'formal/rpc.responses.jsonl.gz'
 with gzip.open(gz,'rt',errors='replace') as f:
  for ln,line in enumerate(f,1):
   try:o=json.loads(line)
   except Exception:rpc_ctr['parse_error']+=1;continue
   rpc_n+=1; methods=o.get('methods') or []; meth=','.join(methods) if isinstance(methods,list) else str(methods); rawresp=o.get('response_raw'); resp=json.loads(rawresp) if isinstance(rawresp,str) and rawresp.startswith('{') else {}; err=resp.get('error'); result=resp.get('result')
   if err: rpc_ctr['error:'+str(err.get('code','?'))+':'+str(err.get('message',''))[:100]]+=1
   elif result is not None:rpc_ctr['ok:'+str(meth)]+=1
   else:rpc_ctr['no_result:'+str(meth)]+=1
   if len(rpc_sample)<5 and (err or 'bootstrap' in str(meth).lower()):rpc_sample.append({'line':ln,'id':resp.get('id'),'method':meth,'params':o.get('params'),'error':err})
 # D516 linked rows are evidence-level correlations only.
 d=readj(D_DATA/'reason_buckets.json'); txmap={}
 for bucket in ('rows',):
  for x in d.get(bucket,[]):
   if x.get('primary_bucket')=='tri_state_incomplete' or any('tri_state_incomplete' in str(z) for z in x.get('labels',[])):
    tx=str(x.get('tx_hash') or x.get('tx') or x.get('transaction_hash') or '');
    if tx:txmap[tx]=x
 # derive D evidence as available from entries, preserve UNKNOWN when unjoined
 with (outdir/'d516_associations.csv').open('w') as f:
  w=csv.writer(f,lineterminator='\n');w.writerow(['tx_hash','evidence_status','block','shared_pools','tri_same_route_proven','tri_evidence_count','reason','D_tri_decision_pool_window_matches','same_window_pool_match_count','same_window_pool_matches'])
  for tx,x in sorted(txmap.items()):
   ev=x.get('evidence') or []; tri_ev=[e for e in ev if e.get('kind')=='tri']; shared=sorted(set(p.lower() for e in ev for p in e.get('shared_pools',[])))
   block=x.get('block'); candidate_pools=sorted(set(str(p).lower() for p in (x.get('pools') or [])))
   matched=sorted(p for p in candidate_pools if any((b,p) in tri_block_pools for b in range(int(block)-3,int(block)+1))) if block is not None else []
   w.writerow([tx,'CORRELATED_SHARED_POOL' if shared else 'NO_POOL_LINK',block,';'.join(shared),route_evidence(ev),len(tri_ev),x.get('primary_bucket'),x.get('tri_decision_pool_window_matches',0),len(matched),';'.join(matched)])
 # Source hashes and provenance
 git=subprocess.run(['git','-C',str(SOURCE),'rev-parse','HEAD'],capture_output=True,text=True).stdout.strip()
 srcsha={p.relative_to(SOURCE).as_posix():sha(p) for p in [SOURCE/'rh_engine/src/tri_runner.rs',SOURCE/'rh_tri/src/quote.rs',SOURCE/'rh_tri/src/size.rs',SOURCE/'rh_engine/src/main.rs'] if p.exists()}
 writej(outdir/'source_sha.json',{'git_head':git,'expected_head':'b2e94381cd4d4bed8053c3c792340faf59320e21','head_match':git=='b2e94381cd4d4bed8053c3c792340faf59320e21','files':srcsha,'binary_sha256':'d3430b5002964365c476582d60bb9ab1eadec9146039e0867133f2d86cd2e7f3','runtime_binary_source_correspondence':'UNKNOWN'})
 for case in cases: case['pool_metadata']={p:watchlist.get(p,'UNKNOWN') for p in case['pools']}
 writej(outdir/'raw_cases.json',{'cases':cases,'source_gates':source_index(),'binary_provenance':'UNKNOWN'})
 metrics=readj(FROZEN/'formal/metrics.json'); reported=metrics.get('tri',{}).get('state_incomplete_count')
 if len(txmap)!=EXPECTED_D516_BASELINE: raise ValueError(f'D516 baseline mismatch observed={len(txmap)} expected={EXPECTED_D516_BASELINE}')
 # Decisions strictly evidence-derived; unproved causes remain UNKNOWN.
 ntri=rows; known_source=causal_counts['SOURCE_FIXABLE_PROVEN']; known_engine=causal_counts['ENGINE_CHANGE_PROVEN']; known_both=causal_counts['BOTH_PROVEN']; unknown=causal_counts['UNKNOWN']
 categories={'SOURCE_FIXABLE_PROVEN':known_source,'ENGINE_CHANGE_PROVEN':known_engine,'BOTH_PROVEN':known_both,'UNKNOWN':unknown}
 route_count=sum(1 for x in txmap.values() if route_evidence(x.get('evidence') or []))
 boot_join=bootstrap_join_evidence(metrics)
 bounds={'tri_incomplete_rows':{'denominator':ntri,'categories':categories,'source_fixable_proven_fraction':[0,0], 'engine_change_proven_fraction':[0,0], 'potential_source_fraction_bound':[0,1 if ntri else None], 'potential_engine_fraction_bound':[0,1 if ntri else None], 'unknown_fraction':[1 if ntri else None,1 if ntri else None], 'status':'DEGENERATE' if ntri==0 else 'OK'},'tri_unique_touched_pools':{'denominator':len(pool_rows),'categories':{'SOURCE_FIXABLE_PROVEN':0,'ENGINE_CHANGE_PROVEN':0,'BOTH_PROVEN':0,'UNKNOWN':len(pool_rows)},'unknown_fraction':[1,1]},'tri_unique_block_cycle_pool_keys':{'denominator':len(cyc),'categories':{'SOURCE_FIXABLE_PROVEN':0,'ENGINE_CHANGE_PROVEN':0,'BOTH_PROVEN':0,'UNKNOWN':len(cyc)},'unknown_fraction':[1,1]},'d516_unique_competition_txs':{'denominator':len(txmap),'expected_baseline':EXPECTED_D516_BASELINE,'joined_d516_rows':len(txmap),'D516_D_source_overlap_rows':sum(1 for x in txmap.values() if x.get('tri_decision_pool_window_matches',0)), 'same_window_pool_linked_txs':sum(1 for x in txmap.values() if x.get('tri_decision_pool_window_matches',0)),'same_route_proven':route_count,'source_fixable_proven':0,'engine_change_proven':0,'unknown':len(txmap),'source_proven_fraction':[0,0],'engine_proven_fraction':[0,0],'source_potential_fraction_bound':[0,1],'engine_potential_fraction_bound':[0,1],'unknown_fraction':[1,1],'status':'UNKNOWN_CAUSAL_LINK'},'bootstrap_jobs':{**bootstrap_summary(metrics),'unique_failed_pools':'UNKNOWN','tx_level_mapping':bootstrap_tx_attribution(bootstrap_summary(metrics),boot_join),'rpc_lines_streamed':rpc_n,'rpc_outcome_counts':rpc_ctr}}
 writej(outdir/'repairability_bounds.json',bounds)
 # Locate any metric value by recursive keys.
 def seek(o,k):
  if isinstance(o,dict):
   for a,b in o.items():
    if a==k:return b
    v=seek(b,k)
    if v is not None:return v
  return None
 reported=reported if reported is not None else seek(metrics,'state_incomplete_count')
 summary={'tri_incomplete_rows':rows,'tri_unique_trigger_and_cycle_pools':len(pool_rows),'tri_unique_block_cycle_pool_keys':len(cyc),'reason_counts':dict(ctr),'raw_parse_errors':invalid,'metrics_reported_incomplete':reported,'tri_count_delta_vs_metric':None if reported is None else reported-rows,'metric_difference_status':('METRIC_RECORDS_TRUNCATED_10' if reconcile_metric(rows,metrics)['status']=='METRIC_RECORDS_TRUNCATED' else 'DIFFERENCE_UNRESOLVED') if reported is not None and reported!=rows else 'MATCH_OR_METRIC_ABSENT','unique_d516_correlations':len(txmap), 'D516_tri_decision_pool_window_match_rows':sum(1 for x in txmap.values() if x.get('tri_decision_pool_window_matches',0)), 'D516_observed_swap_count_distribution':dict(Counter(str(x.get('observed_swap_count','UNKNOWN')) for x in txmap.values())), 'D516_strict_local_recompute_pool_link_rows':'computed in d516 CSV; narrower local predicate', 'D_summary_FN636_common_pool_same_window_rows':readj(D_DATA/'summary.json').get('tri_pool_window_overlap_tx_count'), 'D516_same_route_proven':sum(1 for x in txmap.values() if route_evidence(x.get('evidence') or [])), 'D516_scope_source':'out/r044d/data/reason_buckets.json rows with primary_bucket=tri_state_incomplete','D516_is_not_tri_route_failure_count':True,'tri_venue_unknown_rows':venue_missing_rows,'bootstrap_jobs_ok':bootstrap_summary(metrics)['jobs_ok'],'bootstrap_jobs_failed':bootstrap_summary(metrics)['jobs_failed'],'bootstrap_total':bootstrap_summary(metrics)['total'],'bootstrap_failed_fraction':bootstrap_summary(metrics)['failure_rate'],'bootstrap_failed_error_to_tx_or_pool_link':bootstrap_tx_attribution(bootstrap_summary(metrics),bootstrap_join_evidence(metrics)),'metrics_bootstrap_job_counts':metrics.get('bootstrap_job_counts',{}),'bootstrap_failed_pools':'UNKNOWN','rpc_response_rows':rpc_n,'rpc_error_classes':dict(rpc_ctr),'rpc_sample_failures':rpc_sample,'tri_reason_family_counts':dict(Counter(k.split(':',1)[0] for k in ctr.elements())), 'reason_unique_pool_and_cycle_counts':{reason:{'rows':n,'unique_touched_pools':len({p for p,x in pool_rows.items() if x['reasons'].get(reason,0)}),'unique_block_cycle_keys':sum(1 for x in cyc.values() if x['reasons'].get(reason,0)),'encoded_target_pools':len({re.search(r'(0x[0-9a-fA-F]+)$',reason).group(1).lower()}) if re.search(r'(0x[0-9a-fA-F]+)$',reason) else None} for reason,n in ctr.items()}, 'reason_venue_row_counts':{reason:dict(v) for reason,v in reasonvenues.items()}, 'watchlist_venue_pool_counts':dict(Counter(watchlist.get(p,{}).get('venue','UNKNOWN') for p in pool_rows)), 'watchlist_metadata_missing_pools':sum(1 for p in pool_rows if p not in watchlist), 'state_type_counts':{'v3_tick_bitmap':'UNKNOWN','tick_window_out_of_range':'UNKNOWN','v2_reserves':'UNKNOWN','tax':'UNKNOWN','decimals':'UNKNOWN','initialization_vs_runtime':'UNKNOWN'},'state_complete_truth_condition':'tri_runner source requires local market reference and initialized local windows; runtime reason labels do not disaggregate underlying state type','repairability':categories,'degeneracy':{'threshold_n_lt':5,'small_raw_reason_strata':{k:v for k,v in ctr.items() if v<5},'small_raw_reason_strata_count':sum(1 for v in ctr.values() if v<5),'rpc_error_sample_n':sum(v for k,v in rpc_ctr.items() if k.startswith('error:')),'rpc_error_sample_status':'DEGENERATE' if sum(v for k,v in rpc_ctr.items() if k.startswith('error:'))<5 else 'OK','excluded_from_repairability_verdict':True}}
 writej(outdir/'summary.json',summary)
 supplemental={str(p):sha(p) for p in [FROZEN/'formal/metrics.json',FROZEN/'formal/run_config.json',D_DATA/'reason_buckets.json',D_DATA/'summary.json',ROOT/'ops/t2/liq/REPORT-R044D.md',ROOT/'ops/t2/liq/T001/R044D-ROOT-ACCEPTANCE.json'] if p.exists()}
 writej(outdir/'manifest.json',{'frozen_input_sha256':hashes,'supplemental_evidence_sha256':supplemental,'outputs':{},'source_gate_index':'raw_cases.json','analysis':'offline only; no RPC/network calls','runtime_note':'input binary-to-source provenance UNKNOWN'})
 for p in outdir.iterdir():
  if p.is_file() and p.name!='manifest.json': readj(outdir/'manifest.json')['outputs'][p.name]=sha(p)
 writej(outdir/'manifest.json',readj(outdir/'manifest.json'))
 print(json.dumps({'tri_incomplete_rows':rows,'reason_family_counts':dict(Counter(k.split(':',1)[0] for k in ctr.elements())),'unique_pools':len(pool_rows),'unique_cycles':len(cyc),'metrics_reported':reported,'delta':summary['tri_count_delta_vs_metric'],'delta_status':summary['metric_difference_status'],'bootstrap_failed':bootstrap_summary(metrics)['jobs_failed'],'bootstrap_failed_pools':'UNKNOWN','rpc_rows':rpc_n,'rpc_errors':sum(v for k,v in rpc_ctr.items() if k.startswith('error:')),'degenerate_reason_strata_n_lt5':sum(1 for v in ctr.values() if v<5),'rpc_error_status':'DEGENERATE' if sum(v for k,v in rpc_ctr.items() if k.startswith('error:'))<5 else 'OK','d516_unique_txs_joined':len(txmap),'d516_tri_overlap_rows':sum(1 for x in txmap.values() if x.get('tri_decision_pool_window_matches',0)),'repairability':categories},sort_keys=True))

if __name__=='__main__':
 ap=argparse.ArgumentParser();ap.add_argument('--out',default=str(ROOT/'out/r044e/data'));ap.add_argument('--finalize-manifest',action='store_true');a=ap.parse_args();finalize(a.out) if a.finalize_manifest else run(a.out)
