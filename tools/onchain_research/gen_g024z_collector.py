#!/usr/bin/env python3
"""Bounded, ledger-first public RPC diagnostics for EON, WEMIX and REI."""
from __future__ import annotations

import argparse, csv, hashlib, json, random, sys, time, urllib.error, urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path: sys.path.insert(0, str(ROOT))
from tools.onchain_research.keccak_topic import keccak256
from tools.onchain_research.cycle_closure import analyze

DATA = Path('/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g024z')
CHAINS = {
 'eon': {'id':7332,'url':'https://eon-rpc.horizenlabs.io/ethv1','fallback_urls':['https://public.1rpc.io/horizen-eon'],'symbol':'ZEN','decimals':18},
 'wemix': {'id':1111,'url':'https://api.wemix.com/','symbol':'WEMIX','decimals':18},
 'rei': {'id':47805,'url':'https://rpc.rei.network','symbol':'REI','decimals':18},
}
SIGS=['Swap(address,uint256,uint256,uint256,uint256,address)','Swap(address,address,int256,int256,uint160,uint128,int24)']
TOPICS=['0x'+keccak256(s.encode()).hex() for s in SIGS]
V4='Swap(bytes32,address,int128,int128,uint160,uint128,int24,uint24)'
V4_TOPIC='0x'+keccak256(V4.encode()).hex()
GLOBAL_LAST=0.0; HALT=False

def utc(): return datetime.now(timezone.utc).isoformat()
def hx(x): return int(x,16) if isinstance(x,str) and x.startswith('0x') else None
def safe_name(s): return ''.join(c if c.isalnum() or c in '-_' else '_' for c in s)

class RPC:
 def __init__(self, chain, root, budget=1500):
  self.chain=chain; self.cfg=CHAINS[chain]; self.root=root; self.budget=budget; self.last=0.; self.url=self.cfg['url']
  self.ledger=root/'ledger'/f'{chain}.jsonl'; self.ledger.parent.mkdir(parents=True,exist_ok=True)
  self.raw=root/chain/'raw'; self.raw.mkdir(parents=True,exist_ok=True)
  self.events=[]; self.ids=set(); self.seq=0; self.halted=False
  if self.ledger.exists():
   for line in self.ledger.read_text().splitlines():
    try:
     x=json.loads(line); self.events.append(x)
     if x.get('request_id'): self.ids.add(x['request_id']); self.seq=max(self.seq,int(x['request_id'].rsplit('-',1)[-1]))
     if x.get('status_code')==429: self.halted=True
    except Exception: pass
  global HALT,GLOBAL_LAST
  all_requests=[]
  for lp in root.glob('ledger/*.jsonl'):
   try:
    for z in lp.read_text().splitlines():
     if not z.strip(): continue
     row=json.loads(z)
     if row.get('state')=='dispatched' and row.get('request_utc'): all_requests.append(row['request_utc'])
     if row.get('status_code')==429: HALT=True
   except Exception: pass
  if all_requests:
   try: GLOBAL_LAST=max(GLOBAL_LAST,time.monotonic()-max(0,(datetime.now(timezone.utc)-datetime.fromisoformat(max(all_requests))).total_seconds()))
   except Exception: pass
  chain_requests=[x.get('request_utc') for x in self.events if x.get('state')=='dispatched' and x.get('request_utc')]
  if chain_requests:
   try: self.last=time.monotonic()-max(0,(datetime.now(timezone.utc)-datetime.fromisoformat(max(chain_requests))).total_seconds())
   except Exception: pass
  self.count=len(self.ids)
 def call(self, method, params, span=None):
  global GLOBAL_LAST,HALT
  if HALT or self.halted: raise RuntimeError('task halted: prior HTTP 429')
  if self.count>=self.budget: raise RuntimeError('per-chain request budget exhausted')
  wait=max(1.01-(time.monotonic()-self.last),.34-(time.monotonic()-GLOBAL_LAST),0)
  if wait: time.sleep(wait)
  self.seq+=1; rid=f'{self.chain}-{self.seq:06d}'; self.ids.add(rid); self.count=len(self.ids)
  req={'jsonrpc':'2.0','id':rid,'method':method,'params':params}
  pre={'request_id':rid,'chain':self.chain,'method':method,'block_span':span,'endpoint':self.url,'request_utc':utc(),'state':'dispatched'}
  with self.ledger.open('a') as f: f.write(json.dumps(pre)+'\n'); f.flush()
  self.last=GLOBAL_LAST=time.monotonic(); body=b''; status=None; err=None
  try:
   q=urllib.request.Request(self.url,data=json.dumps(req).encode(),headers={'Content-Type':'application/json','User-Agent':'G024Z-public-survey/1.0'})
   with urllib.request.urlopen(q,timeout=20) as r: status=r.status; body=r.read()
  except urllib.error.HTTPError as e:
   status=e.code
   try: body=e.read()
   except Exception: pass
   err=f'HTTP {status}: {e.reason}'
  except Exception as e: err=f'{type(e).__name__}: {e}'
  sha=hashlib.sha256(body).hexdigest() if body else None; rawpath=None
  if body:
   dest=self.raw/f'{rid}-{sha[:12]}.body'
   if dest.exists(): raise RuntimeError(f'refusing raw overwrite: {dest}')
   dest.write_bytes(body); rawpath=str(dest.relative_to(self.root))
  try: parsed=json.loads(body) if body else None
  except Exception as e: parsed=None; err=err or f'invalid JSON: {e}'
  if parsed and parsed.get('error'):
   err=f'RPC error: {parsed["error"]}'
   if '429' in err or 'rate limit' in err.lower(): status=429
  post={**pre,'response_utc':utc(),'status_code':status,'raw_sha256':sha,'raw_path':rawpath,'error':err,'state':'complete' if not err and parsed and 'result' in parsed else 'error'}
  with self.ledger.open('a') as f: f.write(json.dumps(post)+'\n'); f.flush()
  self.events.append(post)
  if status==429: self.halted=True; HALT=True
  if err: raise RuntimeError(f'{rid} {method}: {err}')
  if not parsed or 'result' not in parsed: raise RuntimeError(f'{rid}: missing result')
  return parsed['result']

def boundary(rpc, latest_num, latest_ts, target):
 hi=latest_num; step=1024; lo=None
 # Bracket the recent timestamp window with real timestamp reads. This avoids
 # probing arbitrary ancient heights on pruned public RPCs.
 while True:
  probe=max(0,hi-step); b=rpc.call('eth_getBlockByNumber',[hex(probe),False],[probe,probe]); ts=hx((b or {}).get('timestamp'))
  if ts is None: raise RuntimeError(f'boundary timestamp unavailable at block {probe}')
  if ts<=target: lo=probe; break
  if probe==0: return 0
  hi=probe; step*=2
 hi=latest_num
 while lo<hi:
  mid=(lo+hi)//2; b=rpc.call('eth_getBlockByNumber',[hex(mid),False],[mid,mid]); ts=hx((b or {}).get('timestamp'))
  if ts is None: raise RuntimeError('boundary timestamp missing')
  if ts<target: lo=mid+1
  else: hi=mid
 return lo

def scan_logs(rpc,lo,hi,topic):
 out=[]; pos=lo; step=500
 while pos<=hi:
  end=min(hi,pos+step-1)
  vals=rpc.call('eth_getLogs',[{'fromBlock':hex(pos),'toBlock':hex(end),'topics':[topic]}],[pos,end])
  if not isinstance(vals,list): raise RuntimeError('getLogs result is not list')
  out.extend(vals); pos=end+1
 return out

def run_chain(name,root):
 rpc=RPC(name,root); out=root/name; out.mkdir(parents=True,exist_ok=True); started=utc(); result={'chain':name,'endpoint':rpc.url,'expected_chainId':rpc.cfg['id'],'started_utc':started,'requests_start_cumulative':rpc.count,'status':'UNKNOWN','errors':[]}
 try:
  try: cid=hx(rpc.call('eth_chainId',[]))
  except RuntimeError:
   if HALT: raise
   fallbacks=rpc.cfg.get('fallback_urls',[])
   if not fallbacks: raise
   rpc.url=fallbacks[0]; cid=hx(rpc.call('eth_chainId',[]))
  latest=rpc.call('eth_getBlockByNumber',['latest',False]); num=hx((latest or {}).get('number')); ts=hx((latest or {}).get('timestamp'))
  result['snapshot']={'chainId':cid,'latest_number':num,'latest_timestamp':ts,'observed_utc':started}
  result['native_identity']={'symbol':rpc.cfg['symbol'],'decimals':rpc.cfg['decimals'],'source':'chain identity reference; symbol/decimals not RPC-verified'}
  if cid!=rpc.cfg['id']: raise RuntimeError(f'chainId mismatch {cid}')
  if num is None or ts is None: raise RuntimeError('latest number/timestamp missing')
  lo=boundary(rpc,num,ts,ts-3600); first=rpc.call('eth_getBlockByNumber',[hex(lo),False],[lo,lo]); firstts=hx((first or {}).get('timestamp'))
  if firstts is None: raise RuntimeError('window start timestamp missing')
  v2=scan_logs(rpc,lo,num,TOPICS[0]); v3=scan_logs(rpc,lo,num,TOPICS[1]); v4=scan_logs(rpc,lo,num,V4_TOPIC)
  good={}
  for log in v2+v3:
   topics=[str(x).lower() for x in log.get('topics',[])]; data=log.get('data') or ''; topic=topics[0] if topics else ''
   shape=(topic==TOPICS[0] and len(topics)==3 and len(data)==258 and data.startswith('0x')) or (topic==TOPICS[1] and len(topics)==3 and len(data)==322 and data.startswith('0x'))
   th=log.get('transactionHash')
   if shape and th: good.setdefault(th.lower(),[]).append(log)
  hashes=sorted(h for h,ls in good.items() if len(ls)>=2); selected=hashes[:50]
  result.update({'status':'PARTIAL','snapshot_freshness':'STALE_ENDPOINT_SNAPSHOT' if datetime.now(timezone.utc).timestamp()-ts>3600 else 'FRESH','window':{'from_block':lo,'from_timestamp':firstts,'to_block':num,'to_timestamp':ts,'actual_seconds':ts-firstts,'end_observed_utc':utc(),'log_count_v2':len(v2),'log_count_v3':len(v3),'coverage':'timestamp-bound getLogs; completeness/archive retention UNKNOWN'},'candidate_total':len(hashes),'candidate_sample':{'selection':'lexicographically lowest hashes with >=2 shape-valid V2/V3 Swap logs','selected':len(selected),'max':50},'unsupported_events':{'v4_signature':V4,'v4_topic':V4_TOPIC,'v4_count':len(v4),'classification':'UNKNOWN; hooks/nonstandard not exhaustively scanned'}})
  txjson=out/'transactions.jsonl'; txcsv=out/'transactions.csv'; rows=[]
  for h in selected:
   rc=rpc.call('eth_getTransactionReceipt',[h]); tx=rpc.call('eth_getTransactionByHash',[h]); key=hashlib.sha256((name+h).encode()).hexdigest()[:16]
   if rc is not None: (out/f'{key}.receipt.json').write_text(json.dumps(rc,indent=2)+'\n')
   if tx is not None: (out/f'{key}.tx.json').write_text(json.dumps(tx,indent=2)+'\n')
   diag=analyze(tx if tx else {'hash':h},rc if rc else {}) if rc is not None else None
   rows.append({'tx_hash':h,'tx_available':tx is not None,'receipt_available':rc is not None,'block_number':(tx or {}).get('blockNumber') if tx else ((rc or {}).get('blockNumber')),'transaction_index':(rc or {}).get('transactionIndex'),'from_signer':(tx or {}).get('from') if tx else 'UNKNOWN','to':(tx or {}).get('to') if tx else 'UNKNOWN','value_raw':(tx or {}).get('value') if tx else 'UNKNOWN','status':(rc or {}).get('status','UNKNOWN'),'closure':diag,'observed_token_cycle':diag.get('observed_token_cycle','UNKNOWN') if diag else 'UNKNOWN','closed_loop':diag.get('closed_loop','UNKNOWN') if diag else 'UNKNOWN','route':'UNKNOWN','net_profit':'UNKNOWN','bot_identity':'UNKNOWN'})
  with txjson.open('a') as f:
   for row in rows: f.write(json.dumps(row)+'\n')
  with txcsv.open('w',newline='') as f:
   fields=['tx_hash','tx_available','receipt_available','block_number','transaction_index','from_signer','to','value_raw','status','observed_token_cycle','closed_loop','route','net_profit','bot_identity']; w=csv.DictWriter(f,fieldnames=fields); w.writeheader(); [w.writerow({k:json.dumps(x[k]) if isinstance(x[k],(dict,list)) else x[k] for k in fields}) for x in rows]
  # Full-block fee sample only when candidates exist; deterministic and bounded to 20.
  fee={'sampled_block_numbers':[],'window_block_count':num-lo+1,'coverage_fraction':0,'candidate_top3_to':[],'same_to_failure_sample':'UNKNOWN','unsampled_window_fees':'UNKNOWN','full_window_failure_cost':'UNKNOWN'}
  if hashes:
   rng=random.Random(f'G024Z:{name}:{lo}:{num}'); n=min(20,num-lo+1); blocks=sorted(rng.sample(range(lo,num+1),n)); fee['sampled_block_numbers']=blocks; fee['coverage_fraction']=n/(num-lo+1)
   txs=[]
   for bn in blocks:
    b=rpc.call('eth_getBlockByNumber',[hex(bn),True],[bn,bn]); txs.extend((b or {}).get('transactions') or [])
   counts={}
   for row in rows:
    a=row.get('to')
    if isinstance(a,str): counts[a.lower()]=counts.get(a.lower(),0)+1
   targets=sorted(counts,key=lambda a:(-counts[a],a))[:3]; fee['candidate_top3_to']=targets
   all_matched=[tx for tx in txs if isinstance(tx,dict) and tx.get('hash') and (tx.get('to') or '').lower() in targets]
   # Receipt lookups are bounded by the remaining per-chain request allowance.
   # The deterministic hash prefix and omitted denominator remain explicit.
   all_matched.sort(key=lambda tx:tx['hash'].lower())
   receipt_sample=all_matched[:max(0,rpc.budget-rpc.count)]
   matched=[]; known_status=0; failed=[]
   for tx in receipt_sample:
    rc=rpc.call('eth_getTransactionReceipt',[tx['hash']]); st=hx((rc or {}).get('status'))
    if st in (0,1): known_status+=1
    if st==0:
     gas=hx(rc.get('gasUsed')); gp=hx(rc.get('effectiveGasPrice'))
     failed.append({'hash':tx['hash'],'to':tx.get('to'),'block':hx(tx.get('blockNumber')),'status':0,'execution_fee_wei':str(gas*gp) if gas is not None and gp is not None else 'UNKNOWN','l1_fee':'UNKNOWN'})
   fee.update({'same_to_failure_sample':{'matched_tx_denominator_in_sampled_blocks':len(all_matched),'receipts_queried':len(receipt_sample),'known_status_count':known_status,'unqueried_or_unknown_count':len(all_matched)-known_status,'sampled_failed_matches':len(failed),'transactions':failed,'failure_fee_sum_wei':str(sum(int(x['execution_fee_wei']) for x in failed)) if failed and all(x['execution_fee_wei']!='UNKNOWN' for x in failed) else ('0' if not failed and known_status==len(all_matched) else 'UNKNOWN'),'receipt_sample_selection':'lowest lowercase tx hashes bounded by remaining request budget','scope':'only sampled blocks/top3 recipients; not full window'}})
  result['fee_sampling']=fee
  result['closure_summary']={'selected_count':len(rows),'closed_fixture':'NOT_TESTED','WETH_native':'NOT_VALIDATED','route':'UNKNOWN','net_profit':'UNKNOWN','infrastructure_cost':'UNKNOWN','bot_count':'UNKNOWN','G015':'NOT_RATED'}
 except Exception as e: result['errors'].append(f'{type(e).__name__}: {e}')
 result['ended_utc']=utc(); result['requests_end_cumulative']=rpc.count; result['requests_this_run']=rpc.count-result['requests_start_cumulative']; result['ledger_events_cumulative']=sum(1 for line in rpc.ledger.read_text().splitlines() if line.strip()) if rpc.ledger.exists() else 0
 (out/'manifest.json').write_text(json.dumps(result,indent=2,ensure_ascii=False)+'\n')
 return result

def main():
 p=argparse.ArgumentParser(); p.add_argument('--data-dir',default=str(DATA)); p.add_argument('--chains',nargs='*',choices=CHAINS,default=list(CHAINS)); a=p.parse_args(); root=Path(a.data_dir); root.mkdir(parents=True,exist_ok=True); results=[]
 for name in a.chains:
  if HALT: break
  results.append(run_chain(name,root))
 (root/'run-summary.json').write_text(json.dumps(results,indent=2,ensure_ascii=False)+'\n'); print(json.dumps(results,ensure_ascii=False))
if __name__=='__main__': main()
