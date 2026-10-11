#!/usr/bin/env python3
"""Offline measurement of same-pool A/B/A bracket patterns."""
import argparse,csv,hashlib,importlib.util,json,os
from collections import Counter,defaultdict
from pathlib import Path
HERE=Path(__file__).resolve().parent; ROOT=Path('/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/analysis')
CACHE=[ROOT/'fleet_revenue_20261004/rpc_cache.jsonl',ROOT/'fleet_tactics_20261004/rpc_cache.jsonl']; REGISTRY=ROOT/'fleet_revenue_20261004/tools/registry_compact.json'
PINS={str(CACHE[0]):'7f4bc40952e2e5bbb400b58cf454be9b6886f273ccfcb80bb07f6871ca346653',str(CACHE[1]):'5c4882897ff3553c28724d1f1bfb1cd7b9ab4b3a7ea56429553899521f72e47a',str(REGISTRY):'772a97e347d641d4b8f259139c94c6bcb955666f6f353bc8d5928968758a0fab'}
sp=importlib.util.spec_from_file_location('r045i',HERE/'r045i_settlement_analysis.py'); I=importlib.util.module_from_spec(sp);sp.loader.exec_module(I)
def sha(p):
 h=hashlib.sha256();
 with open(p,'rb') as f:
  for b in iter(lambda:f.read(1<<20),b''):h.update(b)
 return h.hexdigest()
def num(v):
 try:return int(v,16) if isinstance(v,str) and v.startswith('0x') else int(v)
 except:return None
def classify_tuple(a,b,c):
 valid=lambda x: valid_address(x.get('from')) and valid_address(x.get('to')) and valid_hash(x.get('hash')) and valid_hash(x.get('blockHash')) and isinstance(x.get('idx'),int) and x['idx']>=0 and isinstance(x.get('logidx'),int) and x['logidx']>=0
 if not all(valid(x) for x in (a,b,c)): return 'REJECTED','IDENTITY_INVALID'
 d0,d1,d2=(x['direction'] for x in (a,b,c)); directional=d0['in']==d1['in'] and d0['out']==d1['out'] and d2['in']==d0['out'] and d2['out']==d0['in']
 distinct=len({a['hash'],b['hash'],c['hash']})==3; strict=a['from']==c['from'] and a['to']==c['to']; weak=a['from']==c['from'] and not strict; third=b['from'] not in (a['from'],a['to']) and b['to'] not in (a['from'],a['to'])
 layer='STRICT' if strict else ('WEAK_FROM_ONLY' if weak else 'REJECTED_A_IDENTITY')
 kind='OBSERVED_BRACKET_PATTERN' if directional and distinct and strict and third else ('WEAK_IDENTITY_LAYER' if directional and distinct and weak and third else 'REJECTED')
 return kind,layer
def valid_address(v): return isinstance(v,str) and len(v)==42 and v.startswith('0x') and all(c in '0123456789abcdefABCDEF' for c in v[2:])
def valid_hash(v): return isinstance(v,str) and len(v)==66 and v.startswith('0x') and all(c in '0123456789abcdefABCDEF' for c in v[2:])
def cash_observation(e):
 r=e['receipt']; f=str(r.get('from','')).lower();t=str(r.get('to','')).lower(); logs=r.get('logs')
 if not valid_address(f) or not valid_address(t) or not valid_hash(e.get('hash')) or not valid_hash(e.get('blockHash')) or not isinstance(logs,list):return {'status':'UNKNOWN','token_net_flows':None,'gas_native_wei':'UNKNOWN'}
 transfers=defaultdict(int); malformed=False; raw=[]
 for l in logs:
  ts=l.get('topics',[]) if isinstance(l,dict) else []; topic=str(ts[0]).lower() if ts else ''
  if topic!=I.TOPIC_TRANSFER:continue
  if l.get('removed') is True:malformed=True;continue
  x,err=I.parse_transfer(l)
  if err or not valid_address(l.get('address')) or not valid_hash(l.get('transactionHash')) or not valid_hash(l.get('blockHash')) or num(l.get('logIndex')) is None or num(l.get('logIndex'))<0:malformed=True;continue
  if str(l.get('transactionHash','')).lower()!=e['hash'] or num(l.get('blockNumber'))!=e['idx_block'] or str(l.get('blockHash','')).lower()!=e['blockHash'] or num(l.get('transactionIndex'))!=e['idx']:
   malformed=True;continue
  if x['to'] in (f,t):transfers[x['token']]+=x['value']
  if x['from'] in (f,t):transfers[x['token']]-=x['value']
  raw.append({'address':l.get('address'),'logIndex':l.get('logIndex'),'topics':l.get('topics'),'data':l.get('data')})
 try:
  gu=num(r.get('gasUsed')); gp=num(r.get('effectiveGasPrice')); gas=str(gu*gp) if gu is not None and gp is not None and gu>=0 and gp>=0 else 'UNKNOWN'
 except:gas='UNKNOWN'
 return {'status':'UNKNOWN' if malformed else 'OBSERVED_LOG_NET_ONLY','token_net_flows':None if malformed else {k:str(v) for k,v in sorted(transfers.items())},'transfer_raw':None if malformed else raw,'gas_native_wei':gas,'economics':'UNKNOWN'}
def direction(log,info):
 if isinstance(info,list) and len(info)>=3: info={'token0':info[0],'token1':info[1],'venue':info[2],'is_v2':'v2' in str(info[2]).lower(),'is_v3':'v3' in str(info[2]).lower()}
 if not isinstance(info,dict) or not (info.get('is_v2') or info.get('is_v3')):return None,'UNKNOWN_POOL_OR_V4'
 if info.get('is_v2'):
  x,e=I.parse_v2_swap(log)
  if e:return None,'MALFORMED_'+e
  ins=[x['amount0In']>0,x['amount1In']>0];outs=[x['amount0Out']>0,x['amount1Out']>0]
  if sum(ins)!=1 or sum(outs)!=1 or ins.index(True)==outs.index(True):return None,'AMBIGUOUS_V2_DIRECTION'
  a,b=ins.index(True),outs.index(True);return {'in':info[f'token{a}'],'out':info[f'token{b}'],'amount_in':str(x[f'amount{a}In']),'amount_out':str(x[f'amount{b}Out'])},None
 x,e=I.parse_v3_swap(log)
 if e:return None,'MALFORMED_'+e
 v=[x['amount0'],x['amount1']]
 if sum(z>0 for z in v)!=1 or sum(z<0 for z in v)!=1:return None,'AMBIGUOUS_V3_DIRECTION'
 a=next(j for j,z in enumerate(v) if z>0);b=1-a
 return {'in':info[f'token{a}'],'out':info[f'token{b}'],'amount_in':str(v[a]),'amount_out':str(-v[b])},None
def scan(data,registry):
 rec={**data['successful_receipts'],**data['failed_receipts'],**data['missing_receipts']}; infos=registry.get('pools',registry); events=defaultdict(list); rejects=Counter(); declared=set(data['audit']['complete_block_numbers']); grouped=defaultdict(list); receipts_by_block=defaultdict(list); statuses_by_block=defaultdict(list); conflict_by_block=defaultdict(bool); blocked=set()
 for h,r in rec.items():
  bn=num(r.get('blockNumber'))
  if bn in declared:
   grouped[bn].append((num(r.get('transactionIndex')),str(r.get('blockHash','')).lower())); receipts_by_block[bn].append((h,r)); statuses_by_block[bn].append(str(r.get('status'))); conflict_by_block[bn]|=h in data['conflict_hashes']
 complete=set()
 for bn,items in grouped.items():
  inds=[x[0] for x in items]; hashes={x[1] for x in items}
  statuses=statuses_by_block[bn]
  block_receipts=receipts_by_block[bn]
  identity_ok=all(valid_hash(h) and str(r.get('transactionHash','')).lower()==h and valid_address(r.get('from')) and valid_address(r.get('to')) and valid_hash(r.get('blockHash')) and (str(r.get('status')) in ('0x0','0') or isinstance(r.get('logs'),list)) for h,r in block_receipts)
  if len(items)>0 and None not in inds and len(set(inds))==len(inds) and sorted(inds)==list(range(len(items))) and len(hashes)==1 and '' not in hashes and all(s in ('0x0','0x1','0','1') for s in statuses) and not conflict_by_block[bn] and identity_ok:complete.add(bn)
  else:rejects['complete_block_receipt_sequence_invalid']+=1
 for h,r in rec.items():
  bn=num(r.get('blockNumber')); idx=num(r.get('transactionIndex')); bh=str(r.get('blockHash','')).lower(); logs=r.get('logs')
  if bn not in complete:continue
  if idx is None or not valid_hash(bh) or str(r.get('status')) not in ('0x1','1',1,'0x0','0',0):rejects['identity_or_status_unknown']+=1;blocked.add(bn);continue
  if (not valid_hash(h) or str(r.get('transactionHash','')).lower()!=h or not valid_address(r.get('from')) or not valid_address(r.get('to')) or idx<0 or bn<0):rejects['receipt_identity_invalid']+=1;blocked.add(bn);continue
  if str(r.get('status')) in ('0x0','0',0): continue
  if not isinstance(logs,list):rejects['identity_or_status_unknown']+=1;blocked.add(bn);continue
  clean,conf,err=I.sanitize_receipt_logs(logs)
  if conf or h in data['conflict_hashes']:rejects['conflict']+=1;blocked.add(bn);continue
  for l in clean:
   ts=l.get('topics',[]); t=str(ts[0]).lower() if ts else ''
   if t not in (I.TOPIC_V2_SWAP,I.TOPIC_V3_SWAP,I.TOPIC_V4_SWAP):continue
   if l.get('removed') is True:rejects['removed']+=1;events[(bn,str(l.get('address','')).lower())].append({'barrier':'removed','idx':idx,'logidx':num(l.get('logIndex')) or 0});continue
   try:ok=str(l['transactionHash']).lower()==h and num(l['blockNumber'])==bn and str(l['blockHash']).lower()==bh and num(l['transactionIndex'])==idx and num(l['logIndex']) is not None
   except:ok=False
   if not ok:rejects['identity_unknown_or_wrong']+=1;blocked.add(bn);continue
   p=str(l.get('address','')).lower();info=infos.get(p);d,e=direction(l,info)
   if e:rejects[e]+=1;events[(bn,p)].append({'barrier':e,'idx':idx,'logidx':num(l.get('logIndex')) if num(l.get('logIndex')) is not None else 0});continue
   events[(bn,p)].append({'idx':idx,'idx_block':bn,'logidx':num(l['logIndex']),'hash':h,'from':str(r.get('from','')).lower(),'to':str(r.get('to','')).lower(),'blockHash':bh,'direction':d,'receipt':r,'log':l,'pool':p})
 out=[]; seen=set(); poolseq=0; swapblocks=set(); barrier_count=Counter()
 for (bn,p),es in events.items():
  if bn in blocked: barrier_count['block_identity_conflict']+=1; continue
  swapblocks.add(bn); es.sort(key=lambda x:(x['idx'],x['logidx'])); bytx=[]
  for e in es:
   if not bytx or bytx[-1][0]['idx']!=e['idx']:bytx.append([e])
   else:bytx[-1].append(e)
  # Keep malformed/unknown events and multi-swap receipts as barriers.
  stream=[]
  for group in bytx:
   if len(group)!=1 or 'barrier' in group[0]: stream.append(None); barrier_count['multi_or_unknown_event']+=1
   else: stream.append(group[0]); poolseq+=1
  es=stream
  for i in range(len(es)-2):
   a,b,c=es[i:i+3]
   if None in (a,b,c): continue
   key=(p,a['hash'],b['hash'],c['hash'])
   if key in seen:continue
   seen.add(key); classification,identity=classify_tuple(a,b,c)
   row={'block':bn,'pool':p,'tuple':[dict(txIndex=x['idx'],txHash=x['hash'],from_address=x['from'],to_address=x['to'],direction=x['direction'],amount_raw={'in':x['direction']['amount_in'],'out':x['direction']['amount_out']},pool_tokens=[x['direction']['in'],x['direction']['out']],raw_swap={'address':x['log'].get('address'),'logIndex':x['log'].get('logIndex'),'topics':x['log'].get('topics'),'data':x['log'].get('data')},cash=cash_observation(x)) for x in (a,b,c)],'identity_layer':identity,'classification':classification,'raw_pattern_only':classification=='OBSERVED_BRACKET_PATTERN','economics':'UNKNOWN: balance/trace/transaction-value and valuation proof unavailable'}
   out.append(row)
 eligible=[x for x in out if x['identity_layer'] in ('STRICT','WEAK_FROM_ONLY')]; pool_counts=Counter(x['pool'] for x in eligible); eligible_n=len(eligible); strict_identity_n=sum(x['identity_layer']=='STRICT' for x in out); strict_n=sum(x['classification']=='OBSERVED_BRACKET_PATTERN' for x in out); weak_n=sum(x['identity_layer']=='WEAK_FROM_ONLY' for x in out)
 summary={'loader_declared_complete_blocks':len(declared),'sequence_verified_complete_blocks':len(complete),'blocks_with_directional_pool_swaps':len(swapblocks),'directional_pool_swap_events':poolseq,'failed_receipts_no_logs':sum(1 for r in rec.values() if str(r.get('status')) in ('0x0','0') and not r.get('logs')),'evaluated_tuple_n':len(out),'adjacent_pool_triples_evaluated':len(out),'barrier_rejections':sum(barrier_count.values()),'barrier_reasons':dict(barrier_count),'structure_candidates':strict_n,'weak_identity':sum(x['classification']=='WEAK_IDENTITY_LAYER' for x in out),'strict_identity_tuple_n':strict_identity_n,'strict_mode_n':strict_n,'strict_mode_status':'DEGENERATE' if strict_n<3 else 'EVALUATED','weak_mode_n':weak_n,'weak_mode_status':'DEGENERATE' if weak_n<3 else 'EVALUATED','rejected_or_nonpattern_tuples':sum(x['classification']=='REJECTED' for x in out),'candidate_count':len(out),'eligible_identity_n':eligible_n,'pool_concentration':({'top_pool_n':max(pool_counts.values()),'eligible_identity_n':eligible_n,'top_pool_share':max(pool_counts.values())/eligible_n} if eligible_n>=3 else 'UNKNOWN'),'pool_concentration_status':'DEGENERATE' if eligible_n<3 else 'EVALUATED','reject_reasons':dict(rejects),'sample_scope_only':True,'degenerate':len(out)<3,'economic_status':'UNKNOWN','conclusion':('DEGENERATE: evaluated_tuple_n='+str(len(out))+'; no aggregate verdict' if len(out)<3 else 'MEASURED: strict_pattern_n='+str(strict_n)+' of evaluated_tuple_n='+str(len(out))+'; strict_mode_status='+('DEGENERATE' if strict_n<3 else 'EVALUATED'))}
 return out,summary
def run(outdir):
 for p,v in PINS.items():
  if sha(p)!=v:raise RuntimeError('FAIL_CLOSED_SHA_MISMATCH '+p)
 registry=json.load(open(REGISTRY));data=I.load_receipts_from_rpc_cache([str(x) for x in CACHE]); rows,summary=scan(data,registry);os.makedirs(outdir,exist_ok=True)
 wanted={t['txHash'] for row in rows for t in row['tuple']}; source_index=defaultdict(list)
 # One sequential pass per pinned cache; provenance lookup never rescans per candidate.
 for src in CACHE:
  with open(src,'rb') as f:
   for ln,line in enumerate(f,1):
    try:
     pair=json.loads(line); key,val=pair[0],pair[1]; found=[]
     if key.startswith('eth_getBlockReceipts') and isinstance(val,list): found=[z for z in val if isinstance(z,dict) and str(z.get('transactionHash','')).lower() in wanted]
     elif key.startswith('eth_getTransactionReceipt') and isinstance(val,dict) and str(val.get('transactionHash','')).lower() in wanted: found=[val]
     for receipt in found: source_index[str(receipt.get('transactionHash')).lower()].append({'source':str(src.resolve()),'line':ln,'line_sha256':hashlib.sha256(line).hexdigest()})
    except Exception: continue
 for row in rows:
  for t in row['tuple']: t['receipt_sources']=source_index.get(t['txHash'],[])
 Path(outdir,'candidates.jsonl').write_text(''.join(json.dumps(x,sort_keys=True)+'\n' for x in rows));Path(outdir,'summary.json').write_text(json.dumps(summary,indent=2,sort_keys=True)+'\n')
 Path(outdir,'coverage.json').write_text(json.dumps({'loader_audit':data['audit'],'loader_declared_complete_blocks':summary['loader_declared_complete_blocks'],'sequence_verified_complete_blocks':summary['sequence_verified_complete_blocks'],'complete_block_receipts_only':True,'single_receipt_partial_blocks_excluded':True},indent=2,sort_keys=True)+'\n')
 # If no strict tuples exist, preserve up to three real receipt-backed normal negatives.
 raw=[]
 chosen=rows[:3]
 for row in chosen:
  samples=[]
  for tup in row['tuple']:
   h=tup['txHash']; r=({**data['successful_receipts'],**data['failed_receipts'],**data['missing_receipts']}.get(h) or {})
   samples.append({'txHash':h,'block':num(r.get('blockNumber')),'txIndex':num(r.get('transactionIndex')),'receipt_sources':source_index.get(h,[]),'receipt_raw_fields':{k:r.get(k) for k in ('transactionHash','blockNumber','blockHash','transactionIndex','from','to','status','gasUsed','effectiveGasPrice','logs')}})
  raw.append({'tuple_id':hashlib.sha256('|'.join(t['txHash'] for t in row['tuple']).encode()).hexdigest(),'classification':row['classification'],'samples':samples})
 raw_status='3_DISTINCT_TUPLES' if len(raw)==3 else ('NORMAL_NEGATIVE_INSUFFICIENT_STRICT_TUPLES' if len(raw)<3 else '3_TUPLES')
 Path(outdir,'source_raw3.jsonl').write_text(''.join(json.dumps(x,sort_keys=True)+'\n' for x in raw))
 summary['raw3_status']=raw_status; summary['raw3_tuple_n']=len(raw)
 Path(outdir,'summary.json').write_text(json.dumps(summary,indent=2,sort_keys=True)+'\n')
 hashes={p:sha(p) for p in PINS}; hashes.update({str(Path(__file__).resolve()):sha(__file__),'summary.json':sha(Path(outdir,'summary.json')),'coverage.json':sha(Path(outdir,'coverage.json')),'candidates.jsonl':sha(Path(outdir,'candidates.jsonl')),'source_raw3.jsonl':sha(Path(outdir,'source_raw3.jsonl'))})
 Path(outdir,'artifact_sha256.json').write_text(json.dumps(hashes,indent=2,sort_keys=True)+'\n');return summary
if __name__=='__main__':
 a=argparse.ArgumentParser();a.add_argument('--out',default='out/r045o/data');x=a.parse_args();print(json.dumps(run(x.out),sort_keys=True))
