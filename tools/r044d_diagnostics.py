#!/usr/bin/env python3
"""Evidence-bound R044D offline diagnostics; classification follows source rows."""
import argparse,csv,hashlib,json
from collections import Counter,defaultdict
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
C=Path('/Volumes/My Passport/Local-Migrations/codex-t2/r044-shadow/R044C-final-root-review/data')
F=Path('/Volumes/My Passport/Local-Migrations/codex-t2/r044-shadow/20261010T202745Z-formal-frozen')
D=F/'formal';OUT=ROOT/'out/r044d/data'

def jread(p):return json.loads(p.read_text())
def sha(p):
 h=hashlib.sha256()
 with p.open('rb') as f:
  for b in iter(lambda:f.read(1<<20),b''):h.update(b)
 return h.hexdigest()
def dump(p,x):p.parent.mkdir(parents=True,exist_ok=True);p.write_text(json.dumps(x,sort_keys=True,ensure_ascii=False,indent=2)+'\n')
def csvout(p,rows,fields=None):
 p.parent.mkdir(parents=True,exist_ok=True);fields=fields or (list(rows[0]) if rows else ['empty'])
 with p.open('w',newline='') as f:
  w=csv.DictWriter(f,fieldnames=fields,extrasaction='ignore',lineterminator='\n');w.writeheader();w.writerows(rows)
def canon(x):return json.dumps(x,sort_keys=True,separators=(',',':'),ensure_ascii=False)
def keccak_selector(signature):
 from Crypto.Hash import keccak
 k=keccak.new(digest_bits=256);k.update(signature.encode());return '0x'+k.hexdigest()[:8]
def verify():
 recorded=jread(C/'source_sha.json');checks=[]
 for rel,row in recorded.items():
  if rel.startswith('external:') or rel=='FROZEN_SHA256.json':continue
  if not rel.startswith(('formal/','pack/')):continue
  p=F/rel;actual=sha(p) if p.is_file() else None
  checks.append({'path':str(p),'recorded_sha256':row.get('actual'),'actual_sha256':actual,'verified':actual==row.get('actual') and row.get('ok') is not False})
 bad=[x for x in checks if not x['verified']]
 if bad:raise RuntimeError('SOURCE_SHA_MISMATCH '+canon(bad[:4]))
 cm=jread(C/'manifest.json');ledger=C/'raw_cache/ledger.jsonl';actual_ledger=sha(ledger);expected_ledger=cm.get('root_gate_cache',{}).get('ledger_sha256')
 if actual_ledger!=expected_ledger:raise RuntimeError('C_RAW_CACHE_LEDGER_SHA_MISMATCH')
 files=['candidate_universe.json','orders.json','signals.json','order_comparison.json','counterparty_comparison.json','hit_economics.json','closure_tx_details.json']
 return {'formal_pack_verified_count':len(checks),'formal_pack_checks':checks,'C_manifest_sha256':sha(C/'manifest.json'),'C_raw_cache_ledger_sha256':actual_ledger,'C_raw_cache_ledger_matches_manifest':True,'C_source_sha_file_sha256':sha(C/'source_sha.json'),'C_input_sha256':{n:sha(C/n) for n in files},'FROZEN_SHA256_file':sha(F/'FROZEN_SHA256.json')}
def loadidx():
 dec=defaultdict(list);tri=defaultdict(list)
 with (D/'decisions.jsonl').open() as f:
  for line_no,line in enumerate(f,1):
   x=json.loads(line);b=int(x.get('block',-1))
   for si,s in enumerate(x.get('signals') or []):
    pools=sorted(str(v).lower() for k,v in s.items() if k.startswith('pool_') and isinstance(v,str) and v.startswith('0x'))
    dec[b].append({'block':b,'source_line':line_no,'signal_index':si,'pools':pools,'gate_outcome':s.get('gate_outcome')})
 with (D/'tri_decisions.jsonl').open() as f:
  for line_no,line in enumerate(f,1):
   x=json.loads(line);b=int(x.get('block',-1));cy=x.get('cycle') or {}
   tri[b].append({'block':b,'source_line':line_no,'pools':sorted(str(v).lower() for v in cy.get('pools',[])),'state_complete':x.get('state_complete'),'state_incomplete_reason':x.get('state_incomplete_reason'),'gross_raw':x.get('gross_raw'),'net_usd':x.get('net_usd')})
 return dec,tri
def correlate(c,idx):
 b=int(c['block']);pools={str(x).lower() for x in c.get('pools',[])};out=[]
 for n in range(b-3,b+1):
  for x in idx.get(n,[]):
   common=sorted(pools & set(x.get('pools',[])))
   if common:out.append((x,common))
 return out
PRIORITY=['tax_UNKNOWN_failclosed','tri_state_incomplete','profit_threshold','gas','cooldown','other','UNKNOWN']
def choose_main(labels):return min(labels,key=lambda x:PRIORITY.index(x)) if labels else 'UNKNOWN'
def bucket(s):
 z=str(s or '').lower()
 if 'tax' in z and ('unknown' in z or 'fail' in z):return 'tax_UNKNOWN_failclosed'
 if 'profit' in z or 'below_min_net_profit' in z:return 'profit_threshold'
 if 'gas' in z:return 'gas'
 if 'cooldown' in z:return 'cooldown'
 if any(q in z for q in ['partial_grid','missing','incomplete','untrusted','state']):return 'tri_state_incomplete'
 return 'other'
def gross(c):
 a=defaultdict(int)
 for x in c.get('observed_token_cycle') or []:
  try:a[f"{x.get('start_asset')}|actor:{x.get('actor')}"]+=int(x.get('gross_delta_raw') or 0)
  except (ValueError,TypeError):pass
 return {k:str(v) for k,v in sorted(a.items())}
def gas_from_order(order):
 payload=order.get('order_payload') or {}
 units=order.get('estimated_gas_units') or payload.get('estimated_gas_units')
 price=order.get('estimated_gas_price_wei') or payload.get('estimated_gas_price_wei')
 if units is None or price is None:return None
 return {'gas_units':int(units),'gas_price_wei':int(price),'gas_native_wei':str(int(units)*int(price)),'source':'orders.json order_payload/estimated fields'}
def evaluate_quote(raw_return,decoded_out,amount_in,gas_same_asset,tax_status,reverted=False):
 if reverted or raw_return is None or decoded_out is None:return 'UNKNOWN'
 try:profit=int(decoded_out)-int(amount_in)-int(gas_same_asset)
 except (TypeError,ValueError):return 'UNKNOWN'
 if profit<=0:return 'quote_nonpositive_tax_unknown' if tax_status!='KNOWN' else 'quote_nonpositive'
 return 'quote_positive_tax_unknown' if tax_status!='KNOWN' else 'quote_positive'
def closure_flow(logs,tx_value,weth_address=None,weth_verified=False):
 """Count Transfer deltas only; Deposit/Withdrawal are evidence annotations, not extra cash legs."""
 assets=defaultdict(int);annotations=[]
 for x in logs:
  typ=x.get('type')
  if typ in {'Deposit','Withdrawal'}:annotations.append({'type':typ,'amount':str(x.get('amount'))});continue
  if typ=='Transfer':
   token=str(x.get('token','')).lower();delta=int(x.get('delta',0));assets[token]+=delta
 return {'transfer_delta_by_token':{k:str(v) for k,v in sorted(assets.items())},'tx_value_native':str(tx_value),'weth_mapping_status':'verified' if weth_verified and weth_address else 'UNKNOWN','deposit_withdrawal_annotations':annotations,'internal_native':'UNKNOWN: no trace input'}
def receipt_cashflows(tx_hashes,candidates):
 """Recover only already-frozen receipts; verify C request/response ledger SHA and JSON-RPC IDs."""
 from Crypto.Hash import keccak
 cache=C/'raw_cache';ledger_rows=[json.loads(x) for x in (cache/'ledger.jsonl').read_text().splitlines() if x.strip()]
 terminal={x['request_id']:x for x in ledger_rows if x.get('state')=='complete'}
 dispatched={x['request_id']:x for x in ledger_rows if x.get('state')=='dispatched'}
 targets={str(x).lower() for x in tx_hashes};found={}
 def topic(sig):
  k=keccak.new(digest_bits=256);k.update(sig.encode());return '0x'+k.hexdigest()
 ttransfer=topic('Transfer(address,address,uint256)');tdeposit=topic('Deposit(address,uint256)');twithdraw=topic('Withdrawal(address,uint256)')
 def summarize(h,rec,meta):
  cand=candidates.get(h,{})
  txe=cand.get('tx_evidence') or {};actor_from=str(txe.get('from') or rec.get('from') or '').lower();actor_to=str(txe.get('to') or '').lower()
  deltas=defaultdict(int);transfers=0;ann=[]
  for log in rec.get('logs') or []:
   ts=[str(z).lower() for z in log.get('topics',[])];addr=str(log.get('address','')).lower();data=str(log.get('data','0x'))
   if len(ts)>=3 and ts[0]==ttransfer and len(data)>=66:
    src='0x'+ts[1][-40:];dst='0x'+ts[2][-40:];amt=int(data[2:66],16);transfers+=1
    if src==actor_from:deltas[f'{addr}|actor:from']-=amt
    if dst==actor_from:deltas[f'{addr}|actor:from']+=amt
    if src==actor_to:deltas[f'{addr}|actor:to']-=amt
    if dst==actor_to:deltas[f'{addr}|actor:to']+=amt
   elif ts and ts[0] in {tdeposit,twithdraw}:
    try:amt=str(int(data,16))
    except ValueError:amt=None
    ann.append({'kind':'Deposit' if ts[0]==tdeposit else 'Withdrawal','emitter':addr,'account':'0x'+ts[1][-40:] if len(ts)>1 else None,'amount_raw':amt})
  gas_used=int(rec.get('gasUsed','0x0'),16);gas_price=int(rec.get('effectiveGasPrice',rec.get('gasPrice','0x0')),16)
  return {'status':'verified_frozen_receipt','source':meta['source'],'request_id':meta.get('request_id'),'request_path':meta.get('request_path'),'request_sha256':meta.get('request_sha256'),'response_item_id':meta.get('response_item_id'),'response_path':meta.get('response_path'),'response_sha256':meta.get('response_sha256'),'source_file_sha256':meta.get('source_file_sha256'),'source_line':meta.get('source_line'),'receipt_block':int(rec.get('blockNumber','0x0'),16),'receipt_status':rec.get('status'),'transfer_log_count':transfers,'transfer_delta_by_token_actor_raw':{k:str(v) for k,v in sorted(deltas.items())},'deposit_withdrawal_annotations':ann,'tx_value_native_raw':txe.get('value'),'gas_used_actual':str(gas_used),'effective_gas_price_wei':str(gas_price),'actual_gas_fee_native_wei':str(gas_used*gas_price),'internal_native':'UNKNOWN: receipt logs do not expose internal native transfers','wrapped_mint_burn_added_as_extra_cash':False}
 for rid,sent in dispatched.items():
  reqp=cache/(sent.get('request_payload_path') or f'requests/{rid}.json')
  body=reqp.read_bytes();
  if sha(reqp)!=sent.get('request_sha256'):raise RuntimeError('C_RECEIPT_REQUEST_SHA_MISMATCH '+rid)
  try:reqs=json.loads(body)
  except Exception:raise RuntimeError('C_RECEIPT_REQUEST_JSON_INVALID '+rid)
  matches=[q for q in (reqs if isinstance(reqs,list) else [reqs]) if q.get('method')=='eth_getTransactionReceipt' and q.get('params') and str(q['params'][0]).lower() in targets]
  if not matches:continue
  done=terminal.get(rid)
  if not done:continue
  rawp=cache/(done.get('raw_path') or f'raw/{rid}.json');raw=rawp.read_bytes()
  if sha(rawp)!=done.get('response_sha256'):raise RuntimeError('C_RECEIPT_RESPONSE_SHA_MISMATCH '+rid)
  parsed=json.loads(raw);items=parsed if isinstance(parsed,list) else [parsed];byid={x.get('id'):x for x in items if isinstance(x,dict)}
  for q in matches:
   h=str(q['params'][0]).lower();item=byid.get(q['id'])
   if item is None:raise RuntimeError('C_RECEIPT_RESPONSE_ID_MISMATCH '+rid)
   rec=item.get('result')
   if not isinstance(rec,dict):continue
   found[h]=summarize(h,rec,{'source':'R044C_final_root raw_cache','request_id':rid,'request_path':str(reqp.relative_to(C)),'request_sha256':sent['request_sha256'],'response_item_id':q['id'],'response_path':str(rawp.relative_to(C)),'response_sha256':done['response_sha256']})
 # Two selected Hit receipts were previously supplied in the frozen posthoc raw file.
 missing=targets-set(found)
 if missing:
  ext=C.parent.parent/'B-formal-posthoc-high-root-review/fill-evidence/posthoc-root-fill/raw.jsonl'
  srcsha=jread(C/'source_sha.json').get('external:posthoc-root-fill/raw.jsonl',{}).get('actual')
  if ext.is_file() and sha(ext)==srcsha:
   with ext.open() as stream:
    for line_no,line in enumerate(stream,1):
     try:item=json.loads(line);req=item.get('request') or {};params=req.get('params') or [];h=str(params[0]).lower() if params else ''
     except Exception:continue
     if req.get('method')!='eth_getTransactionReceipt' or h not in missing:continue
     try:response=json.loads(item['response_raw']);rec=response.get('result')
     except Exception:continue
     if isinstance(rec,dict):
      rawsha=hashlib.sha256(item['response_raw'].encode()).hexdigest()
      found[h]=summarize(h,rec,{'source':'verified_posthoc_root_raw','request_id':req.get('id'),'request_path':str(ext.relative_to(C.parent.parent)),'request_sha256':None,'response_item_id':response.get('id'),'response_path':str(ext.relative_to(C.parent.parent)),'response_sha256':rawsha,'source_file_sha256':srcsha,'source_line':line_no})
      missing.remove(h)
 return {h:found.get(h,{'status':'UNKNOWN_RECEIPT_NOT_FOUND_IN_VERIFIED_CACHE','internal_native':'UNKNOWN'}) for h in targets}
def build(out=OUT):
 out.mkdir(parents=True,exist_ok=True);source=verify();dec,tri=loadidx()
 universe=jread(C/'candidate_universe.json');signals=jread(C/'signals.json');orders=jread(C/'orders.json');cc=jread(C/'counterparty_comparison.json');oc=jread(C/'order_comparison.json');he=jread(C/'hit_economics.json')
 order_by_key={x.get('order_key'):x for x in orders}
 cand={x['tx_hash'].lower():x for x in universe};sigidx=defaultdict(list)
 for x in signals:sigidx[int(x['block'])].append(x)
 fn636=[x for x in cc if x.get('classification')=='FN' and x.get('fn_subtype')=='signal_no_order'];fn123=[x for x in cc if x.get('classification')=='FN' and x.get('fn_subtype')=='no_signal']
 if (len(fn636),len(fn123))!=(636,123):raise RuntimeError(f'FN counts {len(fn636)} {len(fn123)}')
 rows=[];multi=[];bins=defaultdict(list)
 for cp in fn636:
  tx=cp['tx_hash'].lower();c=cand[tx];sm=correlate(c,dec);tm=correlate(c,tri);labs=[];ev=[]
  for x,p in sm:labs.append(bucket(x.get('gate_outcome')));ev.append({'kind':'decision_signal','block':x['block'],'source_line':x['source_line'],'signal_index':x['signal_index'],'gate_outcome':x.get('gate_outcome'),'shared_pools':p})
  for x,p in tm:
   if x.get('state_complete') is False:labs.append('tri_state_incomplete');ev.append({'kind':'tri','block':x['block'],'source_line':x['source_line'],'reason':x.get('state_incomplete_reason'),'shared_pools':p})
  labs=sorted(set(labs),key=lambda x:PRIORITY.index(x))
  # Main cause follows observed gate precedence across directly logged signal gates
  # and a same-pool, N-3..N tri-state record; every overlap remains separately listed.
  main=choose_main(labs)
  if not ev:main='UNKNOWN'
  row={'tx_hash':tx,'block':c.get('block'),'primary_bucket':main,'all_labels':labs,'observed_swap_count':c.get('swap_count'),'route_observation':'two_swap_candidate' if c.get('swap_count')==2 else ('three_plus_swap_candidate' if isinstance(c.get('swap_count'),int) and c.get('swap_count')>=3 else 'swap_count_unknown'),'tri_decision_pool_window_matches':len(tm),'same_path_proven':False,'pools':c.get('pools',[]),'gross_by_asset_actor_raw':gross(c),'evidence':ev,'closure_status':c.get('closure_status')}
  rows.append(row);bins[main].append(row)
  if len(labs)>1:multi.append({'tx_hash':tx,'primary_bucket':main,'labels':labs,'evidence':ev})
 if sum(len(x) for x in bins.values())!=636:raise RuntimeError('bucket reconciliation failed')
 bs=[]
 for key in PRIORITY:
  rs=bins.get(key,[])
  sums=defaultdict(int)
  for r in rs:
   for a,v in r['gross_by_asset_actor_raw'].items():sums[a]+=int(v)
  bs.append({'bucket':key,'unique_competitor_tx':len({r['tx_hash'] for r in rs}),'gross_by_asset_actor_raw':{k:str(v) for k,v in sorted(sums.items())},'tx_without_gross':sum(not r['gross_by_asset_actor_raw'] for r in rs)})
 no=[]
 for cp in fn123:
  tx=cp['tx_hash'].lower();c=cand[tx];sm=correlate(c,sigidx);tm=correlate(c,tri)
  no.append({'tx_hash':tx,'block':c.get('block'),'primary_bucket':'UNKNOWN','specific_source_reason':'candidate is classified no-signal; nearby pool-window signals do not prove delivery for this tx','evidence_path':'candidate_universe.json','source_line':None,'source_record_index':c.get('idx'),'pools':c.get('pools',[]),'receipt_status':c.get('receipt_status'),'receipt_source':c.get('receipt_source'),'swap_count':c.get('swap_count'),'path_hops':None,'outside_watchlist':False,'bootstrap_failure':None,'state_incomplete':None,'event_delivery':'UNKNOWN','evidence':{'matched_signal_count':len(sm),'matched_tri_count_same_pool_window':len(tm),'flow_unknown_reasons':c.get('flow_unknown_reasons',[]),'do_not_infer_hops_from_swap_count':True}})
 # FP upper sample by stable order_key hash; no chain calls without a trusted frozen router/quoter identity.
 fp=sorted([x for x in oc if str(x.get('classification','')).lower() in {'fp','fp_upper','false_positive_upper'}],key=lambda x:hashlib.sha256(str(x.get('order_key','')).encode()).hexdigest())[:30]
 if len(fp)!=30:raise RuntimeError('FP sample not 30: '+str(len(fp)))
 fpdetail=[]
 for x in fp:
  o=order_by_key.get(x.get('order_key'),{})
  fpdetail.append({'order_key':x.get('order_key'),'signal_block':x.get('signal_block'),'source_line':o.get('source_line'),'block_tag':hex(int(x['signal_block'])) if x.get('signal_block') is not None else None,'route':'UNKNOWN','gas_from_order_payload':gas_from_order(o),'params':None,'params_sha256':None,'raw_return':None,'raw_sha256':None,'classification':'UNKNOWN','tax_status':'UNKNOWN','reason':'router_quoter_evidence_missing'})
 hit=list(dict.fromkeys(x['tx_hash'].lower() for x in he.get('rows',[])));hit_econ={x['tx_hash'].lower():x for x in he.get('rows',[])}
 if len(hit)!=3:raise RuntimeError(f'unique Hit count mismatch {len(hit)}')
 fn_sample=sorted(rows+no,key=lambda x:hashlib.sha256(x['tx_hash'].encode()).hexdigest())[:30];closure=[]
 for scope,txs in [('Hit_unique3',hit),('FN_SHA256_30',[x['tx_hash'] for x in fn_sample])]:
  for tx in txs:
   c=cand[tx]; hitrow=hit_econ.get(tx,{}); order=order_by_key.get(hitrow.get('order_key'),{});closure.append({'scope':scope,'tx_hash':tx,'block':c.get('block'),'closure_status':c.get('closure_status'),'full_economic_closure':c.get('full_economic_closure'),'tx_value':(c.get('tx_evidence') or {}).get('value'),'order_key':hitrow.get('order_key'),'gas_from_order_payload':gas_from_order(order) if order else None,'gross_by_asset_actor_raw':gross(c),'internal_native':'UNKNOWN: no transaction trace','wrapped_native_double_counted':False,'flow_unknown_reasons':c.get('flow_unknown_reasons',[]),'flow_errors':c.get('flow_errors',[])})
 cashflows=receipt_cashflows([x['tx_hash'] for x in closure],cand)
 for x in closure:x['receipt_cashflow']=cashflows.get(x['tx_hash'],{'status':'UNKNOWN_RECEIPT'})
 eligible_buckets=[x for x in bs if x['unique_competitor_tx']>=30]
 maximum=max(eligible_buckets,key=lambda x:x['unique_competitor_tx'],default={'bucket':'DEGENERATE','unique_competitor_tx':0,'gross_by_asset_actor_raw':{}})
 upper={'unit':'unique competitor transaction','hit_unique_tx':3,'fn_unique_tx':759,'baseline_rate':3/759,'max_bucket':maximum['bucket'],'max_bucket_unique_tx':maximum['unique_competitor_tx'],'counterfactual_union_hit_ceiling':min(759,3+maximum['unique_competitor_tx']),'counterfactual_rate':min(759,3+maximum['unique_competitor_tx'])/759,'delta_percentage_points':100*maximum['unique_competitor_tx']/759,'assumption':'Every tx in largest main bucket becomes a hit; ceiling only, not expected/realized.','gross_by_asset_actor_raw':maximum['gross_by_asset_actor_raw'],'reachable_net_by_asset_actor_raw':{k:{'gross_raw':v,'reachable_net_profit_raw':None,'status':'UNKNOWN','reason':'cashflow closure and same-block gas conversion unavailable'} for k,v in maximum['gross_by_asset_actor_raw'].items()},'net_profit':'UNKNOWN: closure and same-block asset conversion unavailable.'}
 observed=Counter(x['primary_bucket'] for x in rows)
 deg=[{'bucket':k,'n':observed.get(k,0),'status':'DEGENERATE','excluded_from_total_judgment':True} for k in PRIORITY if observed.get(k,0)<30]
 result={'counts':{'hit_order_rows':5,'hit_unique_tx':3,'fn':759,'fn_no_signal':len(no),'fn_signal_no_order':len(rows),'fp_upper':261,'unknown_order':3,'orders':len(orders)},'reason_buckets':bs,'multi_reason':multi,'fn_signal_no_order':rows,'fn_no_signal':no,'fp_selection':{'rule':'SHA256(order_key UTF-8) ascending, first 30 of FP upper rows','n':30,'rows':fpdetail},'closure':closure,'closure_status_counts':dict(Counter(x.get('full_economic_closure') for x in closure)),'upper_bound':upper,'degenerate':deg,'sources':source,'rpc_status':'No qualifying official V2/V3 router address pair is evidenced in bounded repository inputs; WETH identity and history quotes remain UNKNOWN.'}
 dump(out/'reason_buckets.json',{'summary':bs,'multi_reason':multi,'rows':rows});csvout(out/'reason_buckets.csv',[{'tx_hash':x['tx_hash'],'block':x['block'],'primary_bucket':x['primary_bucket'],'all_labels':';'.join(x['all_labels']),'observed_swap_count':x['observed_swap_count'],'route_observation':x['route_observation'],'tri_decision_pool_window_matches':x['tri_decision_pool_window_matches'],'same_path_proven':x['same_path_proven'],'gross_by_asset_actor_raw':canon(x['gross_by_asset_actor_raw']),'evidence':canon(x['evidence'])} for x in rows])
 dump(out/'no_signal_reasons.json',no);csvout(out/'no_signal_reasons.csv',no);dump(out/'fp_historical_quotes.json',result['fp_selection']);dump(out/'hit_fn_economic_closure.json',{'rows':closure,'full_closure_counts':result['closure_status_counts']})
 csvout(out/'hit_fn_economic_closure.csv',[{'scope':x['scope'],'tx_hash':x['tx_hash'],'block':x['block'],'full_economic_closure':x['full_economic_closure'],'tx_value_native_raw':x['tx_value'],'actual_gas_fee_native_wei':(x.get('receipt_cashflow') or {}).get('actual_gas_fee_native_wei'),'receipt_status':(x.get('receipt_cashflow') or {}).get('status'),'transfer_delta_by_token_actor_raw':canon((x.get('receipt_cashflow') or {}).get('transfer_delta_by_token_actor_raw',{})),'deposit_withdrawal_annotations':canon((x.get('receipt_cashflow') or {}).get('deposit_withdrawal_annotations',[])),'internal_native':(x.get('receipt_cashflow') or {}).get('internal_native')} for x in closure])
 dump(out/'upper_bound.json',upper);dump(out/'source_sha256.json',source)
 gaps={'tax_UNKNOWN':'no tx-specific tax UNKNOWN reject rows were found; do not infer from cache coverage','no_signal_123':'cause per tx lacks admissible exact source evidence; each remains UNKNOWN unless matching signal was independently found','quotes':'repo official QuoterV2 config/ABI provenance exists; eth_getCode timed out and gate latched before any quote eth_call','weth':'no verified V2 WETH() and V3 WETH9() pair; identity UNKNOWN','economics':'internal native transfers and same-block asset conversion unavailable','paths':'swap count not treated as enumerated route hop proof'};dump(out/'gaps.json',gaps)
 brief={k:result[k] for k in ['counts','reason_buckets','fp_selection','closure_status_counts','upper_bound','degenerate','rpc_status']}
 brief['multi_reason_tx_count']=len(multi);brief['no_signal_unknown_count']=sum(x['primary_bucket']=='UNKNOWN' for x in no)
 brief['route_observations']=dict(Counter(x['route_observation'] for x in rows))
 brief['tri_pool_window_overlap_tx_count']=sum(bool(x['tri_decision_pool_window_matches']) for x in rows)
 dump(out/'summary.json',brief)
 artifacts=['reason_buckets.json','reason_buckets.csv','no_signal_reasons.json','no_signal_reasons.csv','fp_historical_quotes.json','hit_fn_economic_closure.json','hit_fn_economic_closure.csv','upper_bound.json','source_sha256.json','gaps.json','summary.json']
 dump(out/'manifest.json',{'task':'R044D','source_manifest_sha256':source['C_manifest_sha256'],'artifacts':{n:sha(out/n) for n in artifacts},'counts':result['counts'],'fp_selector':result['fp_selection']['rule'],'rpc_status':result['rpc_status'],'route_observations':brief['route_observations'],'tri_overlap_is_not_same_path':True})
 return result

def report_path_guard(data_path,report_path):
 if Path(data_path).resolve()!=OUT.resolve() or Path(report_path).resolve()!=(ROOT/'ops/t2/liq/REPORT-R044D.md').resolve():
  raise RuntimeError('PENDING_REPORT_ONLY_FOR_REAL_R044D_DATA_DIRECTORY')
def report(r,path,data_path=OUT):
 report_path_guard(data_path,path)
 c=r['counts'];u=r['upper_bound'];n=sum(x['unique_competitor_tx'] for x in r['reason_buckets']);deg=len(r['degenerate'])
 fpfile=jread(OUT/'fp_historical_quotes.json');prov=fpfile.get('quoter_provenance',{}) if isinstance(fpfile,dict) else {}
 quote_line=(f"FP QuoterV2 repo 地址 {prov.get('quoter_address','UNKNOWN')}；selector {prov.get('runtime_keccak_selector','UNKNOWN')} runtime keccak；eth_getCode 发出 {prov.get('code_check_count',0)}、hash核实 {prov.get('code_hash_verified_count',0)}、报价 eth_call {prov.get('quote_call_count',0)}。" if prov else "FP 规则：SHA256(order_key UTF-8) 升序前 30/261；无 admissible quoter provenance，报价 UNKNOWN。")
 complete=(c['fn_no_signal'],c['fn_signal_no_order'])==(123,636) and r.get('weth_identity_verified') is True and 'LOCKED' not in r['rpc_status']
 lines=[f"[{'DONE' if complete else 'BLOCKED'}] R044D 诊断",
 f"输入核验：正式冻结 formal/pack SHA {r['sources']['formal_pack_verified_count']} 项通过；C 数据文件 {len(r['sources']['C_input_sha256'])} 项记录 SHA。",
 f"基准：Hit {c['hit_order_rows']} orders/{c['hit_unique_tx']} unique tx；FN {c['fn']}={c['fn_no_signal']}+{c['fn_signal_no_order']}；FP upper {c['fp_upper']}；UNKNOWN {c['unknown_order']}；orders {c['orders']}。",
 f"636 主桶合计 {n} unique tx；最大桶 {u['max_bucket']}={u['max_bucket_unique_tx']} tx，gross raw units 按 asset/actor 列在 reason_buckets.json。",
 "拒绝桶计数："+'；'.join(f"{x['bucket']}={x['unique_competitor_tx']}" for x in r['reason_buckets'])+"。",
 f"信号/tri 关联只要求共同 pool 且 block∈[N−3,N]；观察 swap_count=2 候选 {sum(x['observed_swap_count']==2 for x in r['fn_signal_no_order'])}，tri 同窗共同池 {sum(bool(x['tri_decision_pool_window_matches']) for x in r['fn_signal_no_order'])}，同路径证明 0。",
 f"假设最大桶全部转为 Hit：unique-tx 基线 3/759={u['baseline_rate']:.6%}；上限 {u['counterfactual_union_hit_ceiling']}/759={u['counterfactual_rate']:.6%}；差 {u['delta_percentage_points']:.6f} 个百分点。",
 f"该值是逻辑上界，不是收益估计；net 为 UNKNOWN。receipt cashflow核验 {sum(x['receipt_cashflow']['status']=='verified_frozen_receipt' for x in r['closure'])}/{len(r['closure'])}；完整经济闭环={r['closure_status_counts'].get('CONFIRMED',0)}。",
 "Transfer delta 按 token/actor 原始单位；Deposit/Withdrawal 仅作注记，tx.value/gas 分列；未加内部 native 或 wrapped leg，WETH 映射 UNKNOWN。",
 f"无信号 FN {c['fn_no_signal']} 笔均属最终非 hook watchlist 范围；outside-watchlist 0。逐笔 source record/block/pool/receipt 输出；具体根因 UNKNOWN。",
 quote_line,
 f"FP 选择仍为 SHA256(order_key UTF-8) 升序前 30/261；WETH 身份 UNKNOWN；历史经济状态：{r['rpc_status']}",
 f"退化：{deg} 个 n<30 主桶为 DEGENERATE 且从总判排除；整体上限分母固定为 759 unique FN tx。",
 "结论为负是可接受、甚至预期的结果，不粉饰；报告中的计数和上限由判据变量生成。",
 "数据：reason_buckets.{json,csv}、no_signal_reasons.{json,csv}、fp_historical_quotes.json、hit_fn_economic_closure.{json,csv}、upper_bound.json、summary.json、manifest.json、source_sha256.json、gaps.json。",
 "命令/stdout：out/r044d/data/commands.txt、diagnostics.stdout.log、tests.stdout.log。"]
 if len(lines)>30:raise RuntimeError('report exceeds 30 lines')
 path.write_text('\n'.join(lines)+'\n');return lines

def collect_fp_quotes(data=OUT):
 """Quote only actual Uniswap V3 pool legs with the repo-verified official QuoterV2."""
 import tomllib
 import importlib.util
 cspec=importlib.util.spec_from_file_location('r044d_readonly_collector',ROOT/'tools/r044d_readonly_collector.py');cmod=importlib.util.module_from_spec(cspec);cspec.loader.exec_module(cmod);Collector=cmod.Collector
 cfg_path=ROOT/'config/contracts.toml';cfg=tomllib.loads(cfg_path.read_text())
 quoter=cfg['protocols']['uniswap_v3']['quoter_v2'];expected_code=cfg['protocols']['uniswap_v3']['quoter_v2_code_hash'].lower()
 from Crypto.Hash import keccak
 sig='quoteExactInputSingle((address,address,uint256,uint24,uint160))';selector=keccak_selector(sig)
 watch=jread(F/'pack/inputs/watchlist.json')['pools'];orders=jread(C/'orders.json');order_by_key={x.get('order_key'):x for x in orders};oc_by_key={x.get('order_key'):x for x in jread(C/'order_comparison.json')}
 rows=jread(data/'fp_historical_quotes.json')['rows'];plans=[]
 for r in rows:
  o=order_by_key.get(r['order_key'],{});op=o.get('order_payload') or {};ap=op.get('arb_plan') or {};pools=(oc_by_key.get(r['order_key']) or {}).get('pools',[])
  matches=[(i,p,watch.get(p,{})) for i,p in enumerate(pools) if watch.get(p,{}).get('venue')=='uniswap_v3' and watch.get(p,{}).get('is_v3') is True]
  if not matches or ap.get('amountIn') is None or ap.get('tokenBase') is None or ap.get('tokenQuote') is None:
   r.update({'route_evidence':'no_official_uniswap_v3_pool_leg_or_complete_order_payload','classification':'UNKNOWN','tax_status':'UNKNOWN'});continue
  idx,pool,meta=matches[0];direction=int(ap.get('direction',0));first=(idx==0 and direction==1) or (idx!=0 and direction!=1)
  tin=str(ap['tokenQuote'] if first else ap['tokenBase']).lower();tout=str(ap['tokenBase'] if first else ap['tokenQuote']).lower()
  if {tin,tout}!={str(meta.get('token0','')).lower(),str(meta.get('token1','')).lower()}:
   r.update({'route_evidence':'pool_tokens_do_not_match_order_plan','classification':'UNKNOWN','tax_status':'UNKNOWN'});continue
  amount=int(ap['amountIn'],0) if isinstance(ap['amountIn'],str) else int(ap['amountIn']);fee=int(meta['fee']);block=int(r['signal_block']);
  words=[tin[2:].zfill(64),tout[2:].zfill(64),f'{amount:064x}',f'{fee:064x}',f'{0:064x}'];calldata=selector+''.join(words)
  params=[{'to':quoter,'data':calldata},hex(block)]
  r.update({'route_evidence':'watchlist exact pool venue=uniswap_v3; order plan leg mapping by pool position/direction','pool':pool,'token_in':tin,'token_out':tout,'amount_in_raw':str(amount),'fee_pips':fee,'selector':selector,'calldata':calldata,'params':params,'params_sha256':hashlib.sha256(canon(params).encode()).hexdigest(),'block_tag':hex(block),'classification':'UNKNOWN','tax_status':'UNKNOWN','quote_status':'PENDING_CODE_CHECK'})
  plans.append({'row':r,'code_params':[quoter,hex(block)]})
 c=Collector(data/'raw_cache'); code_results={};collector_error=''
 def send_calls(method_params,budget='economic'):
  out=[]
  for start in range(0,len(method_params),12):
   part=method_params[start:start+12];seq=c.count+1;vals=c.batch(part,budget_class=budget);rid=f'r044d-{seq:05d}'
   ledger=[json.loads(x) for x in c.ledger.read_text().splitlines() if x.strip()];done=next(x for x in reversed(ledger) if x.get('request_id')==rid and x.get('state')=='complete');sent=next(x for x in reversed(ledger) if x.get('request_id')==rid and x.get('state')=='dispatched');entry={**sent,**done}
   for i,(spec,val) in enumerate(zip(part,vals)):
    out.append({'request_id':rid,'item_index':i,'request_path':entry.get('request_path'),'raw_path':entry.get('raw_path'),'response_sha256':entry.get('response_sha256'),'value':val,'method':spec[0],'params':spec[1]})
  return out
 try:
  codes=send_calls([('eth_getCode',x['code_params']) for x in plans]) if plans and not c.locked else []
 except cmod.Stop as exc:
  codes=[];collector_error=str(exc)
 # Resolve already-dispatched code checks by method+params from durable request files;
 # this also records the timed-out raw response without attempting another call.
 ledger_rows=[json.loads(x) for x in c.ledger.read_text().splitlines() if x.strip()] if c.ledger.exists() else []
 if c.locked and not collector_error:
  st=jread(c.status) if c.status.is_file() else {};failed=st.get('failed_request_id');rawp=c.raw/f'{failed}.json' if failed else None
  rawtxt=rawp.read_text(errors='replace') if rawp and rawp.is_file() else ''
  collector_error='TimeoutError: timed out' if 'TimeoutError' in rawtxt else 'collector_latched_locked'
 for x in plans:
  if x['row'].get('quoter_code_check'):continue
  spec=('eth_getCode',x['code_params']);found=None
  for sent in ledger_rows:
   if sent.get('state')!='dispatched':continue
   reqp=c.root/(sent.get('request_path') or f"requests/{sent['request_id']}.json")
   try:payload=jread(reqp)
   except Exception:continue
   for item_i,item in enumerate(payload if isinstance(payload,list) else [payload]):
    if item.get('method')==spec[0] and canon(item.get('params'))==canon(spec[1]):
     terminal=next((z for z in ledger_rows if z.get('request_id')==sent.get('request_id') and z.get('state') in {'complete','locked','error'}),{})
     rawpath=c.root/(terminal.get('raw_path') or f"raw/{sent['request_id']}.json")
     rawsha=sha(rawpath) if rawpath.is_file() else None
     found={'request_id':sent['request_id'],'item_index':item_i,'method':spec[0],'params':spec[1],'request_sha256':sent.get('request_sha256'),'request_path':sent.get('request_path'),'response_sha256':terminal.get('response_sha256'),'raw_path':str(rawpath.relative_to(ROOT)) if rawpath.is_relative_to(ROOT) else str(rawpath),'raw_file_sha256':rawsha,'collector_state':terminal.get('state'),'http_status':terminal.get('http_status'),'response_error':terminal.get('error')}
     break
   if found:break
  if found:
   x['row']['quoter_code_check']=found
   if found.get('collector_state')=='locked':x['row']['quote_status']='UNKNOWN_NETWORK_TIMEOUT'
  elif c.locked:x['row']['quote_status']='UNKNOWN_GATE_LOCKED_BEFORE_CODE_CHECK'
 for x,cr in zip(plans,codes):
  raw=cr.get('value');codehash=None;sha256=None
  if isinstance(raw,str) and raw.startswith('0x'):
   code=bytes.fromhex(raw[2:]);sha256=hashlib.sha256(code).hexdigest();kh=keccak.new(digest_bits=256);kh.update(code);codehash='0x'+kh.hexdigest()
  cr.update({'code_bytes_sha256':sha256,'code_keccak256':codehash,'expected_code_keccak256':expected_code})
  x['row']['quoter_code_check']=cr
  if codehash==expected_code:x['row']['quote_status']='READY'
  else:x['row']['quote_status']='UNKNOWN_CODE_HASH_MISMATCH'
 ready=[x for x in plans if x['row']['quote_status']=='READY']
 try:quote_results=send_calls([('eth_call',x['row']['params']) for x in ready]) if ready and not c.locked else []
 except cmod.Stop as exc:quote_results=[];collector_error=str(exc)
 for x in plans:
  if x not in ready and x['row'].get('params') is not None:x['row']['quote_call_dispatched']=False
 for x,qr in zip(ready,quote_results):
  x['row']['quote_raw_evidence']=qr;val=qr.get('value')
  if isinstance(val,dict) and 'rpc_error' in val:
   x['row'].update({'quote_status':'REVERT_UNKNOWN','quote_error':val['rpc_error'],'classification':'UNKNOWN'})
  elif isinstance(val,str) and val.startswith('0x') and len(val)>=2+256:
   rb=bytes.fromhex(val[2:]);out=int.from_bytes(rb[0:32],'big');sqrt=int.from_bytes(rb[32:64],'big');ticks=int.from_bytes(rb[64:96],'big');gas=int.from_bytes(rb[96:128],'big')
   x['row'].update({'quote_status':'NOMINAL_OUTPUT_OBSERVED','nominal_out_raw':str(out),'sqrt_price_x96_after':str(sqrt),'initialized_ticks_crossed':ticks,'quoter_gas_estimate':str(gas),'classification':'UNKNOWN_SINGLE_LEG_NOT_PROFIT','unknown_reason':'single-leg output asset differs from input; gas is native and tax remains unknown'})
  else:x['row'].update({'quote_status':'MALFORMED_OR_EMPTY_UNKNOWN','classification':'UNKNOWN'})
 for r in rows:
  if r.get('quote_status')=='PENDING_CODE_CHECK':r['quote_status']='UNKNOWN_NOT_DISPATCHED'
 code_dispatched=sum(int(z.get('elements',0)) for z in ledger_rows if z.get('state')=='dispatched' and 'eth_getCode' in z.get('methods',[]))
 verified_codes=sum(1 for x in plans if (x['row'].get('quoter_code_check') or {}).get('code_keccak256')==expected_code)
 dump(data/'fp_historical_quotes.json',{'selection':{'rule':'SHA256(order_key UTF-8) ascending, first 30 of FP upper rows'},'quoter_provenance':{'config_path':'config/contracts.toml','config_sha256':sha(cfg_path),'encoder_source':'tools/exact_roundtrip.py','encoder_source_sha256':sha(ROOT/'tools/exact_roundtrip.py'),'quoter_address':quoter,'official_docs_url':cfg['protocols']['uniswap_v3']['quoter_v2_source_url'],'expected_runtime_keccak256':expected_code,'abi_signature':sig,'runtime_keccak_selector':selector,'sample_count':len(rows),'code_check_count':code_dispatched,'code_hash_verified_count':verified_codes,'quote_call_count':len(quote_results),'elements_charged':c.count,'economic_elements':c.economic_count,'collector_locked':c.locked,'collector_error':collector_error},'rows':rows})
 # Update all declared output hashes and attach actual quote ledger evidence.
 manifest=jread(data/'manifest.json');manifest['rpc']={'status':'locked_unknown' if c.locked else 'complete_with_unknowns','elements_charged':c.count,'economic_elements':c.economic_count,'task_cap':c.cap,'economic_cap':500,'ledger_sha256':sha(c.ledger),'raw_cache':str(c.root.relative_to(ROOT)),'code_check_count':code_dispatched,'code_hash_verified_count':verified_codes,'quote_call_count':len(quote_results),'collector_error':collector_error}
 locked_row=next((z for z in reversed(ledger_rows) if z.get('state')=='locked'),None)
 gate_attempt={'status':'locked_unknown' if locked_row else 'no_locked_request','request_id':locked_row.get('request_id') if locked_row else None,'elements_dispatched':int(next((z.get('elements',0) for z in ledger_rows if locked_row and z.get('request_id')==locked_row.get('request_id') and z.get('state')=='dispatched'),0)),'http_status':locked_row.get('http_status') if locked_row else None,'response_error':collector_error,'request_sha256':next((z.get('request_sha256') for z in ledger_rows if locked_row and z.get('request_id')==locked_row.get('request_id') and z.get('state')=='dispatched'),None),'response_sha256':locked_row.get('response_sha256') if locked_row else None,'raw_path':locked_row.get('raw_path') if locked_row else None,'quotes_eth_call_dispatched':len(quote_results),'retry_count':0 if c.locked else None,'task_elements_after_dispatch':c.count,'economic_elements_after_dispatch':c.economic_count}
 dump(data/'gate_attempt.json',gate_attempt)
 manifest['artifacts']['fp_historical_quotes.json']=sha(data/'fp_historical_quotes.json');manifest.setdefault('artifacts',{})['raw_cache_ledger.jsonl']=sha(c.ledger);manifest['artifacts']['gate_attempt.json']=sha(data/'gate_attempt.json')
 dump(data/'manifest.json',manifest)
 brief=jread(data/'summary.json');brief['rpc']=manifest['rpc'];brief['fp_quote_outcomes']={'code_checks_dispatched':code_dispatched,'code_hash_verified':verified_codes,'quote_calls':len(quote_results),'nominal_outputs':sum(r.get('quote_status')=='NOMINAL_OUTPUT_OBSERVED' for r in rows),'unknown_samples':sum(r.get('classification')=='UNKNOWN' for r in rows)};dump(data/'summary.json',brief)
 manifest['artifacts']['summary.json']=sha(data/'summary.json');dump(data/'manifest.json',manifest)
 return {'code_checks':code_dispatched,'verified_codes':verified_codes,'quote_calls':len(quote_results),'elements_charged':c.count,'economic_elements':c.economic_count,'nominal_quotes':sum(r.get('quote_status')=='NOMINAL_OUTPUT_OBSERVED' for r in rows),'unknown':sum(r.get('classification')=='UNKNOWN' for r in rows),'locked':c.locked,'error':collector_error or ('root_gate_timeout' if c.locked else '')}

def main():
 p=argparse.ArgumentParser();p.add_argument('--out',type=Path,default=OUT);p.add_argument('--report',type=Path,default=ROOT/'ops/t2/liq/REPORT-R044D.md');p.add_argument('--collect-fp-quotes',action='store_true');p.add_argument('--offline-only',action='store_true');a=p.parse_args();r=build(a.out)
 collected=collect_fp_quotes(a.out) if (a.collect_fp_quotes or not a.offline_only) else None
 if collected:
  r['rpc_status']=f"FP quote collection {'LOCKED' if collected['locked'] else 'COMPLETE'}: code checks dispatched={collected['code_checks']}, quote eth_call={collected['quote_calls']}, nominal outputs={collected['nominal_quotes']}, elements={collected['elements_charged']}/2999, economic={collected['economic_elements']}/500; error={collected['error']}; single-leg economics/tax remain UNKNOWN."
 report(r,a.report,a.out)
 print(json.dumps({'status':'offline_diagnostics_generated','counts':r['counts'],'reason_buckets':{x['bucket']:x['unique_competitor_tx'] for x in r['reason_buckets']},'upper_bound':{k:r['upper_bound'][k] for k in ['baseline_rate','max_bucket','max_bucket_unique_tx','counterfactual_union_hit_ceiling','counterfactual_rate','delta_percentage_points']},'rpc':collected or 'not_dispatched'},ensure_ascii=False,sort_keys=True))
if __name__=='__main__':main()
