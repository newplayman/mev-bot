#!/usr/bin/env python3
"""Offline R037 evidence builder and R029 proxy-selector replay; performs no network I/O."""
import argparse, gzip, hashlib, json, sys
from collections import Counter, defaultdict
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools import r029_offline_decoder as dec
from scripts.liq_wsnet.r028_feed_provider import signed_tx_fields
from scripts.liq_wsnet.r028_trigger_runner import SWAP_TOPIC

BASE=Path('/Volumes/My Passport/Local-Migrations/onchain-research-data')
RAW=BASE/'20261009/R029-phase2/feed_raw/feed_20261009_21.raw.gz'
SUMMARY=BASE/'20261009/R029-phase2/feed_summary.jsonl'
G018=BASE/'gen/g018/run'
V4_SWAP_TOPIC='0x40e9cecb9f5f1f1c5b9c97dec2917b7ee92e57ba5563708daca94dd84ad7112f'

def sha(p):
 h=hashlib.sha256()
 with open(p,'rb') as f:
  for b in iter(lambda:f.read(1024*1024),b''): h.update(b)
 return h.hexdigest()

def main():
 ap=argparse.ArgumentParser(); ap.add_argument('--evidence',type=Path,required=True); ap.add_argument('--stats',type=Path,required=True); a=ap.parse_args()
 rank=Counter(); candidates=defaultdict(list); tuple_sets=defaultdict(set); relevant=set()
 with open(G018/'candidate_pairs.jsonl') as f:
  for line in f:
   d=json.loads(line); raw_pool=d.get('pool','')
   if isinstance(raw_pool,list):
    if len(raw_pool)<2: continue
    kind=str(raw_pool[0]).upper(); pool=str(raw_pool[1]).lower()
   else: kind='V3'; pool=str(raw_pool).lower()
   if not pool.startswith('0x'): continue
   key=(kind,pool,str(d.get('trigger_tx','')).lower(),str(d.get('bot_tx','')).lower(),str(d.get('bot_sender','')).lower())
   tuple_sets[pool].add(key); candidates[pool].append(key)
 for pool, rows in tuple_sets.items(): rank[pool]=len(rows)
 top=sorted(rank,key=lambda x:(-rank[x],x))[:5]
 for p in top:
  for _,_,t,b,_ in candidates[p]: relevant.update((t,b))
 logs={};
 with open(G018/'validated_swap_logs.jsonl') as f:
  for line in f:
   d=json.loads(line); tx=str(d.get('transactionHash','')).lower(); pool=str(d.get('address','')).lower()
   topics=d.get('topics') or []
   expected=V4_SWAP_TOPIC if d.get('kind')=='V4' else SWAP_TOPIC
   if tx in relevant and pool in top and d.get('removed') is False and topics and str(topics[0]).lower()==expected:
    logs[(pool,tx)] = d
 arrival={}
 with open(SUMMARY) as f:
  for line in f:
   d=json.loads(line); arrival[d['frame_sha256']]=(d.get('sequence'),d.get('first_arrival_monotonic_ns'))
 tx_raw={}; seen=set(); eligible=[]; arrivals=[]
 for frame in dec.stream_raw_gz_frames(RAW):
  if frame.decode_status!='SUCCESS': continue
  seq,mono=arrival.get(frame.frame_sha256,(None,None))
  frame_seqs=[m.sequence_number for m in frame.messages if type(m.sequence_number) is int]
  latest_seq=max(frame_seqs) if frame_seqs else None
  for msg in frame.messages:
   for tx in msg.txs:
    if tx.tx_hash.lower() in relevant and tx.tx_hash.lower() not in tx_raw: tx_raw[tx.tx_hash.lower()]=(tx.raw_bytes,frame.frame_index,msg.sequence_number)
    if tx.tx_hash.lower() in seen: continue
    seen.add(tx.tx_hash.lower())
    try: to,data,_=signed_tx_fields(tx.raw_bytes)
    except Exception: continue
    if len(data)>=10 and (seq is not None) and (to,data[:10],tx.tx_hash.lower()) not in []:
     event_seq=msg.sequence_number if type(msg.sequence_number) is int else seq
     seqdiff=(latest_seq-event_seq) if type(latest_seq) is int and type(event_seq) is int else None
     eligible.append((tx.tx_hash.lower(),to,data[:10].lower(),event_seq,mono,frame.frame_index,tx.raw_bytes,seqdiff))
 samples=[]; routes=defaultdict(set); sample_seen=set(); sample_counts=Counter()
 for pool in top:
  for pair in candidates[pool]:
   kind,_,trigger,bot,sender=pair
   for txh in (trigger,bot):
    if (pool,txh) not in logs or (pool,txh) in sample_seen or txh not in tx_raw or sample_counts[pool]>=20: continue
    raw,frame_i,seq=tx_raw[txh]
    try: to,calldata,_=signed_tx_fields(raw)
    except Exception: continue
    selector=calldata[:10].lower()
    if len(selector)!=10: continue
    log=logs[(pool,txh)]; topics=log['topics']
    sample={'pool':pool,'pool_kind':kind,'tx_hash':txh,'router':to.lower(),'selector':selector,'calldata':calldata.lower(),
      'calldata_sha256':hashlib.sha256(bytes.fromhex(calldata[2:])).hexdigest(),'frame_index':frame_i,'seq':seq,
      'candidate_pair':{'pool':pool,'pool_kind':kind,'trigger_tx':trigger,'bot_tx':bot,'bot_sender':sender},
      'swap_log':{'transaction_hash':txh,'pool_address':pool,'kind':log.get('kind'),'removed':False,
      'topic0':str(topics[0]).lower(),'block_number':log.get('blockNumber'),'block_hash':log.get('blockHash'),'log_index':log.get('logIndex')}}
    samples.append(sample); routes[to.lower()].add(selector); sample_seen.add((pool,txh)); sample_counts[pool]+=1
 if not samples: raise SystemExit('BLOCKED: no candidate tx raw/log joins for top-five pools')
 evidence={'schema':'r037-g018-router-selector-evidence-v1','status':'PASS','method':'top5 candidate pool + decoded signed tx + successful canonical-topic Swap log join; selector proxy only',
  'pool_kind':'V3','swap_topic':SWAP_TOPIC,'candidate_pools':top,
  'ranked_top5':[{'rank':i+1,'pool_address':p,'unique_pool_trigger_candidate_sender_tuples':rank[p]} for i,p in enumerate(top)],
  'source_artifacts':{'candidate_pairs.jsonl':sha(G018/'candidate_pairs.jsonl'),'validated_swap_logs.jsonl':sha(G018/'validated_swap_logs.jsonl'),'analysis_result.json':sha(G018/'analysis_result.json'),'feed_tx_index.jsonl':sha(G018/'feed_tx_index.jsonl'),'feed_raw_gzip':sha(RAW)},
  'trusted_router_selectors':{r:sorted(v) for r,v in sorted(routes.items())},'samples':samples}
 a.evidence.parent.mkdir(parents=True,exist_ok=True); a.evidence.write_text(json.dumps(evidence,sort_keys=True,indent=2)+'\n')
 route_set={(r,s) for r,ss in routes.items() for s in ss}
 # Uniqueness is by signed tx hash, replay timing comes only from captured monotonic arrivals.
 unique={}
 for tx,to,sel,seq,mono,fi,raw,seqdiff in eligible:
  if (to,sel) in route_set and tx not in unique: unique[tx]=(to,sel,seq,mono,fi,seqdiff)
 times=[x[3] for x in unique.values() if type(x[3]) is int]
 span=(max(times)-min(times))/1e9 if len(times)>1 else 0
 window=1800.0
 raw_rate=len(unique)/window*60
 eligible_timed=sorted((v[3],v[4],tx,v[5]) for tx,v in unique.items() if type(v[3]) is int)
 sent=[]; last=None; stale=0; now_sim=0
 for mono,fi,tx,seqdiff in eligible_timed:
  if seqdiff is None or seqdiff>=2: stale+=1; continue
  if last is not None and mono-last<30_000_000_000: continue
  sent.append({'tx_hash':tx,'arrival_monotonic_ns':mono,'frame_index':fi}); last=mono
  if len(sent)>=20: break
 stats={'schema':'r037-r029-replay-v1','input_sha256':{'feed_raw_gzip':sha(RAW),'feed_summary.jsonl':sha(SUMMARY),'candidate_pairs.jsonl':evidence['source_artifacts']['candidate_pairs.jsonl'],'validated_swap_logs.jsonl':evidence['source_artifacts']['validated_swap_logs.jsonl']},
  'capture_window_seconds_assumption':window,'capture_monotonic_span_seconds':span,'capture_frames':len(arrival),'top5_candidate_pools':top,'evidence_sample_count':len(samples),
  'evidence_samples_per_candidate_pool':{p:sample_counts[p] for p in top},
  'router_selector_pair_count':len(route_set),'unique_raw_tx_count':len(seen),'raw_router_selector_eligible_unique_tx':len(unique),'raw_eligible_per_minute':raw_rate,
  'simulated_sends_min_30s':len(sent),'simulated_send_tx_hashes':[x['tx_hash'] for x in sent], 'send_cadence_min_seconds':30,
  'runner_stale_gate_max_age_ms':50,'simulated_event_age_ms_assumption':0,'runner_sequence_lag_gate':2,'sequence_lag_rejected_unique_tx':stale,'send_window_budget_max':20,'run_timeout_seconds_max':1800,
  'rate_gate_pass':raw_rate>=2,'timing_basis':'R029 feed_summary first_arrival_monotonic_ns joined by frame SHA; dedup tx hash; fixed 1800s capture window','replay_mode':'no live send; eligible events are selector proxy, candidate actual pool unknown'}
 a.stats.parent.mkdir(parents=True,exist_ok=True); a.stats.write_text(json.dumps(stats,sort_keys=True,indent=2)+'\n')
 print(json.dumps(stats,sort_keys=True,indent=2))
if __name__=='__main__': main()
