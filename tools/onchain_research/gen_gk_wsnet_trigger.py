#!/usr/bin/env python3
"""Read-only daily Morpho wsNET/USDG threshold monitor with raw evidence."""
from __future__ import annotations
import argparse, fcntl, hashlib, json, os, subprocess, sys, time
from datetime import datetime, timezone, timedelta
from decimal import Decimal
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

URL="https://api.morpho.org/graphql"
EXPIRY="2026-11-10T23:59:59Z"
EXPECTED_MARKET_ID='0xaa586d26a6fe62d9c0f0948fede6e2130500ac7a655587447e2d4a37e6330589'
EXPECTED_COLLATERAL='0x63c12667638f2ae6fc6ae09b43d98ec84a8586ea'
EXPECTED_LOAN='0x5fc5360d0400a0fd4f2af552add042d716f1d168'
EXCLUDED_REASON='非目标market：精确chain、marketId及抵押/借款资产地址联合过滤；非Liquidation由请求筛选并逐项复核'
MARKET_QUERY='query($first:Int!,$skip:Int!,$where:MarketFilters){markets(first:$first,skip:$skip,where:$where){items{marketId chain{id network} collateralAsset{address symbol name decimals} loanAsset{address symbol name decimals price{usd timestamp}} state{borrowAssetsUsd borrowAssets timestamp blockNumber}} pageInfo{countTotal count skip}}}'
TX_QUERY='query($first:Int!,$skip:Int!,$where:MarketTransactionFilters!){marketTransactions(first:$first,skip:$skip,orderBy:Timestamp,orderDirection:Desc,where:$where){items{chain{id network} txHash timestamp blockNumber txIndex logIndex type data{__typename ... on MarketTransactionLiquidationData{liquidator repaidAssets seizedAssets}} market{marketId lltv loanAsset{address symbol decimals price{usd timestamp}}}} pageInfo{countTotal count limit skip}}}'
def sha(b): return hashlib.sha256(b).hexdigest()
def read_capped(stream,cap,deadline=None):
 chunks=[]; total=0
 while True:
  if deadline is not None and time.monotonic()>=deadline: raise RuntimeError('WALL_DEADLINE_DURING_RESPONSE_READ')
  part=stream.read(min(65536,cap+1-total))
  if not part: break
  chunks.append(part); total+=len(part)
  if total>cap: raise RuntimeError('RESPONSE_STREAM_CAP_EXCEEDED')
 return b''.join(chunks)
def utc(): return datetime.now(timezone.utc).isoformat().replace('+00:00','Z')
class Collector:
 def __init__(self,out,shared,budget=150,timeout=12,deadline_seconds=300):
  if not isinstance(budget,int) or not 1<=budget<=150: raise ValueError('REQUEST_BUDGET_MUST_BE_1_TO_150')
  if not isinstance(deadline_seconds,(int,float)) or not 1<=deadline_seconds<=300: raise ValueError('DEADLINE_MUST_BE_1_TO_300')
  self.out=Path(out); self.out.mkdir(parents=True,exist_ok=True); self.shared=Path(shared); self.shared.mkdir(parents=True,exist_ok=True); self.budget=budget; self.timeout=timeout; self.deadline_seconds=deadline_seconds; self.started=time.monotonic(); self.n=0; self.ledger=[]
 def post(self,query,variables,label):
  remaining=self.deadline_seconds-(time.monotonic()-self.started)
  if remaining<=0: raise RuntimeError('WALL_DEADLINE_EXHAUSTED')
  if self.n>=self.budget: raise RuntimeError('REQUEST_BUDGET_EXHAUSTED')
  reqbody=json.dumps({'query':query,'variables':variables},separators=(',',':')).encode(); lockpath=self.shared.parent/'research-http-shared.lock'; state=self.shared.parent/'research-http-shared-state.json'
  with open(lockpath,'a+') as lk:
   while True:
    try: fcntl.flock(lk,fcntl.LOCK_EX|fcntl.LOCK_NB); break
    except BlockingIOError:
     if time.monotonic()-self.started>=self.deadline_seconds: raise RuntimeError('WALL_DEADLINE_WAITING_FOR_SHARED_LOCK')
     time.sleep(min(.1,self.deadline_seconds-(time.monotonic()-self.started)))
   prev=0
   try: prev=float(json.loads(state.read_text()).get('last_request_epoch',0))
   except (OSError,ValueError,TypeError): pass
   wait=max(0,prev+1-time.time())
   if wait>=remaining: raise RuntimeError('WALL_DEADLINE_DURING_SHARED_RATE_LIMIT_WAIT')
   if wait: time.sleep(wait)
   request_remaining=self.deadline_seconds-(time.monotonic()-self.started)
   if request_remaining<=0: raise RuntimeError('WALL_DEADLINE_BEFORE_REQUEST')
   sent=utc(); start=time.time(); code=None; body=b''; error=None
   rid=f'{self.n+1:03d}_{label}'; reqfile=self.out/f'{rid}.request.json'; respfile=self.out/f'{rid}.response.body'
   reqfile.write_bytes(reqbody); fd=os.open(reqfile,os.O_RDONLY); os.fsync(fd); os.close(fd)
   try:
    request=Request(URL,data=reqbody,headers={'Content-Type':'application/json'},method='POST')
    with urlopen(request,timeout=min(self.timeout,max(.1,request_remaining))) as response: code=response.status; body=read_capped(response,8*1024*1024,self.started+self.deadline_seconds)
   except HTTPError as e: code=e.code; body=read_capped(e,8*1024*1024,self.started+self.deadline_seconds)
   except (URLError,TimeoutError,OSError,RuntimeError) as e: error=type(e).__name__+': '+str(e)
   old={}
   try: old=json.loads(state.read_text())
   except (OSError,ValueError): pass
   old.update({'last_request_epoch':start,'last_request_utc':sent,'last_caller':'gk_wsnet_trigger','last_task_id':'gk_wsnet_trigger','updated_at_utc':sent})
   temp=state.with_suffix('.tmp'); temp.write_text(json.dumps(old,sort_keys=True)); os.replace(temp,state)
   fcntl.flock(lk,fcntl.LOCK_UN)
  self.n+=1; received=utc()
  prior=sum((self.out/x['response_file']).stat().st_size for x in self.ledger if (self.out/x['response_file']).exists())
  if prior+len(body)>32*1024*1024: body=b''; error='RESPONSE_TOTAL_CAP_EXCEEDED'
  respfile.write_bytes(body); fd=os.open(respfile,os.O_RDONLY); os.fsync(fd); os.close(fd)
  row={'url':URL,'label':label,'request_utc':sent,'response_utc':received,'http_status':code,'error':error,'request_file':reqfile.name,'request_sha256':sha(reqbody),'response_file':respfile.name,'response_sha256':sha(body),'variables':variables,'query':query}
  self.ledger.append(row)
  with (self.out/'request_ledger.jsonl').open('a',encoding='utf-8') as ledger_file:
   ledger_file.write(json.dumps(row,sort_keys=True)+'\n'); ledger_file.flush(); os.fsync(ledger_file.fileno())
  (self.out/'checkpoint.json').write_text(json.dumps({'status':'request_saved','last_label':label,'requests':self.n,'updated_utc':received},indent=2,sort_keys=True)+'\n')
  if error: raise RuntimeError(f'HTTP_FAILURE:{code}:{error}')
  return decode_payload(code,body)

def market_rows(payload): return ((payload.get('data') or {}).get('markets') or {}).get('items') or []
def tx_rows(payload): return ((payload.get('data') or {}).get('marketTransactions') or {}).get('items') or []
def decode_payload(status,body):
 if status==429: raise RuntimeError('HTTP_429_STOP')
 if status!=200: raise RuntimeError(f'HTTP_FAILURE:{status}')
 if not body: raise RuntimeError('EMPTY_RESPONSE_UNKNOWN')
 try: payload=json.loads(body)
 except json.JSONDecodeError as e: raise RuntimeError('INVALID_JSON_UNKNOWN') from e
 if payload.get('errors'): raise RuntimeError('GRAPHQL_ERRORS:'+json.dumps(payload['errors']))
 if 'data' not in payload: raise RuntimeError('MISSING_DATA_UNKNOWN')
 return payload
def page_terminal(seen,total,page_count):
 if total is None: raise RuntimeError('PAGINATION_COUNT_UNKNOWN')
 if seen>=int(total): return True
 if page_count==0: raise RuntimeError('EMPTY_PAGE_BEFORE_COUNT_TOTAL_UNKNOWN')
 return False
def market_identity(rows):
 matches=[]
 for m in rows:
  c=m.get('collateralAsset') or {}; l=m.get('loanAsset') or {}; chain=m.get('chain') or {}
  if str(chain.get('id'))=='4663' and chain.get('network','').lower() in ('robinhood chain','robinhood') and str(m.get('marketId','')).lower()==EXPECTED_MARKET_ID and str(c.get('address','')).lower()==EXPECTED_COLLATERAL and str(l.get('address','')).lower()==EXPECTED_LOAN: matches.append(m)
 if len(matches)!=1: raise RuntimeError(f'MARKET_IDENTITY_NOT_UNIQUE:{len(matches)}')
 return matches[0]
def evaluate(market,events,now):
 if str((market.get('chain') or {}).get('id'))!='4663' or str(market.get('marketId','')).lower()!=EXPECTED_MARKET_ID or str((market.get('collateralAsset') or {}).get('address','')).lower()!=EXPECTED_COLLATERAL or str((market.get('loanAsset') or {}).get('address','')).lower()!=EXPECTED_LOAN:
  raise ValueError('NONCANONICAL_MARKET_IDENTITY')
 state=market.get('state') or {}; borrow=state.get('borrowAssetsUsd'); borrow_value=Decimal(str(borrow)) if borrow is not None else None
 unique={}; identity_unknown=0; identity_conflicts=0; conflict_keys=set()
 for e in events:
  if (e.get('type') or '').lower()!='liquidation': continue
  mk=e.get('market') or {}
  if str(mk.get('marketId')).lower()!=EXPECTED_MARKET_ID: continue
  if str((e.get('chain') or {}).get('id'))!='4663' or str(((mk.get('loanAsset') or {}).get('address',''))).lower()!=EXPECTED_LOAN: continue
  cid=(e.get('chain') or {}).get('id'); tx=e.get('txHash'); log=e.get('logIndex')
  if cid is None or tx is None or log is None: identity_unknown+=1; continue
  try: event_ts=int(e['timestamp'])
  except (KeyError,TypeError,ValueError): event_ts=None
  if event_ts is not None and not int(now.timestamp())-7*86400<=event_ts<=int(now.timestamp()): continue
  key=f"{cid}:{str(tx).lower()}:{log}"
  if key in unique and unique[key]!=e: conflict_keys.add(key)
  elif key not in conflict_keys: unique[key]=e
 for conflict_key in conflict_keys: unique.pop(conflict_key,None)
 identity_conflicts=len(conflict_keys)
 gross=Decimal(0); gross_unknown=identity_unknown+identity_conflicts; count24=0; time_unknown=identity_unknown+identity_conflicts; end=int(now.timestamp()); cutoff=end-86400; start7=end-7*86400
 borrow_ts=state.get('timestamp')
 try: borrow_fresh=borrow_ts is not None and 0<=end-int(borrow_ts)<=86400
 except (TypeError,ValueError): borrow_fresh=False
 if not borrow_fresh: borrow_value=None
 for e in unique.values():
  try: ts=int(e['timestamp'])
  except (KeyError,TypeError,ValueError): ts=None
  if ts is None: time_unknown+=1
  elif start7<=ts<=end and ts>=cutoff: count24+=1
  d=e.get('data') or {}; loan=((e.get('market') or {}).get('loanAsset') or {}); dec=loan.get('decimals'); price=((loan.get('price') or {}).get('usd')); lltv=(e.get('market') or {}).get('lltv'); repaid=d.get('repaidAssets')
  try:
   if None in (dec,price,lltv,repaid,ts,(loan.get('price') or {}).get('timestamp')) or int(loan['price']['timestamp'])>ts or str(loan.get('address','')).lower()!=EXPECTED_LOAN or ts<start7 or ts>end: raise ValueError()
   lltv=Decimal(str(lltv)); lltv=lltv/Decimal(10**18) if lltv>1 else lltv
   lif=min(Decimal('1.15'),Decimal(1)/(Decimal('0.3')*lltv+Decimal('0.7')))
   gross+=(Decimal(str(repaid))/Decimal(10)**int(dec))*Decimal(str(price))*(lif-1)
  except Exception: gross_unknown+=1
 amount_trigger=(gross>=Decimal(3000) if gross_unknown==0 else (True if gross>=Decimal(3000) else None))
 borrow_trigger=(borrow_value>=Decimal(5000000) if borrow_value is not None else None)
 event_trigger=(True if count24>=3 else (False if time_unknown==0 else None))
 triggers=[amount_trigger,borrow_trigger,event_trigger]
 overall=True if True in triggers else (False if all(x is False for x in triggers) else None)
 return {'unique_liquidations_7d':len(unique) if identity_unknown==0 and identity_conflicts==0 else 'UNKNOWN','unknown_identity_events':identity_unknown,'identity_conflicts':identity_conflicts,'unique_rolling_24h':count24 if time_unknown==0 else 'UNKNOWN','known_rolling_24h_lower_bound':count24,'unknown_timestamp_events':time_unknown,'gross_usd_7d':str(gross) if gross_unknown==0 else 'UNKNOWN','gross_unknown_events':gross_unknown,'borrow_usd':str(borrow_value) if borrow_value is not None else 'UNKNOWN','borrow_timestamp':state.get('timestamp'),'borrow_block':state.get('blockNumber'),'trigger_gross_3000':amount_trigger,'trigger_borrow_5000000':borrow_trigger,'trigger_24h_count_3':event_trigger,'trigger':overall,'event_keys':sorted(unique)}
def notify(outcome,market,when,dry):
 state=outcome.get('trigger'); label='触发' if state is True else ('未触发' if state is False else '结果UNKNOWN')
 msg=label+f"：G-K wsNET/USDG；时间UTC={when}；marketId={market.get('marketId')}；7d毛奖励USD={outcome.get('gross_usd_7d')}，>=3000={outcome.get('trigger_gross_3000')}；借款USD={outcome.get('borrow_usd')}，>=5000000={outcome.get('trigger_borrow_5000000')}；滚动24h清算={outcome.get('unique_rolling_24h')}，>=3={outcome.get('trigger_24h_count_3')}。"
 if dry: return {'dry_run':True,'message':msg}
 env=os.environ.copy(); env['T2_NAME']='gen'; return subprocess.run(['/Volumes/My Passport/Local-Migrations/codex-t2/bin/t2-notify',msg],env=env,capture_output=True,text=True,timeout=20).__dict__
def verify_capture(directory):
 root=Path(directory); manifest=json.loads((root/'manifest.json').read_text()); result=json.loads((root/'result.json').read_text())
 listed={x['path']:x['sha256'] for x in manifest.get('files',[])}; actual={p.name for p in root.iterdir() if p.is_file() and p.name!='manifest.json'}
 if set(listed)!=actual: raise ValueError('MANIFEST_FILE_SET_MISMATCH')
 for name,digest in listed.items():
  p=root/name
  if not p.is_file() or sha(p.read_bytes())!=digest: raise ValueError('CAPTURE_HASH_MISMATCH:'+name)
 if result.get('status')!='COMPLETE': raise ValueError('CAPTURE_NOT_COMPLETE')
 ledger=[json.loads(x) for x in (root/'request_ledger.jsonl').read_text().splitlines() if x.strip()]
 if len(ledger)!=result.get('requests') or ledger!=result.get('http_ledger'): raise ValueError('RESULT_LEDGER_MISMATCH')
 if len(ledger)<3 or len(ledger)>150: raise ValueError('REQUEST_COUNT_INVALID')
 chain_rows=[]; market_rows_all=[]; events=[]; market_pages=[]; tx_pages=[]; expected_chain=None; start=end=None; total_m=None; total_t=None; off_m=0; off_t=0
 for i,row in enumerate(ledger,1):
  if row.get('http_status')!=200 or row.get('error') or row.get('url')!=URL: raise ValueError('HTTP_EVIDENCE_NOT_SUCCESS')
  reqbytes=(root/row['request_file']).read_bytes(); respbytes=(root/row['response_file']).read_bytes()
  if sha(reqbytes)!=row.get('request_sha256') or sha(respbytes)!=row.get('response_sha256'): raise ValueError('LEDGER_RAW_HASH_MISMATCH')
  req=json.loads(reqbytes); payload=decode_payload(row['http_status'],respbytes)
  if req.get('query')!=row.get('query') or req.get('variables')!=row.get('variables'): raise ValueError('REQUEST_LEDGER_BINDING_MISMATCH')
  q=req.get('query',''); v=req.get('variables') or {}
  expected_prefix='chains' if i==1 else ('markets_' if q==MARKET_QUERY else ('liquidations_' if q==TX_QUERY else 'unknown_'))
  expected_label='chains' if i==1 else expected_prefix+str(off_m if q==MARKET_QUERY else off_t)
  if row.get('label')!=expected_label or row.get('request_file')!=f'{i:03d}_{expected_label}.request.json' or row.get('response_file')!=f'{i:03d}_{expected_label}.response.body': raise ValueError('REQUEST_ID_SEQUENCE_MISMATCH')
  if i==1:
   if q!='{chains{id network}}': raise ValueError('CANONICAL_CHAIN_QUERY_MISMATCH')
   chain_rows=(payload.get('data') or {}).get('chains') or []; found=[x for x in chain_rows if str(x.get('id'))=='4663' and (x.get('network') or '').lower() in ('robinhood chain','robinhood')]
   if len(found)!=1: raise ValueError('CANONICAL_CHAIN_NOT_UNIQUE')
   expected_chain=4663; continue
  if q==MARKET_QUERY:
   if tx_pages: raise ValueError('MARKET_PAGING_AFTER_TX_STARTED')
   if v!={'first':1000,'skip':off_m,'where':{'chainId_in':[expected_chain]}}: raise ValueError('MARKET_REQUEST_FILTER_MISMATCH')
   page=(payload.get('data') or {}).get('markets') or {}; items=page.get('items') or []; pi=page.get('pageInfo') or {}
   if pi.get('skip')!=off_m or pi.get('count')!=len(items) or pi.get('countTotal') is None: raise ValueError('MARKET_PAGE_PROOF_MISMATCH')
   if total_m is None: total_m=int(pi['countTotal'])
   if int(pi['countTotal'])!=total_m or not items or len(items)>1000: raise ValueError('MARKET_PAGE_COUNT_INCONSISTENT')
   market_pages.append({'offset':off_m,'returned':len(items),'countTotal':total_m,'pointer':'/data/markets/items','response_sha256':row['response_sha256']}); market_rows_all.extend(items); off_m+=len(items)
   continue
  if q==TX_QUERY:
   if total_m is None or off_m!=total_m: raise ValueError('TX_PAGING_BEFORE_MARKET_TERMINAL')
   w=v.get('where') or {}
   if v!={'first':1000,'skip':off_t,'where':w} or w.get('chainId_in')!=[expected_chain] or w.get('type_in')!=['Liquidation'] or set(w)!={'chainId_in','type_in','timestamp_gte','timestamp_lte'}: raise ValueError('TX_REQUEST_FILTER_MISMATCH')
   if start is None: start=int(w['timestamp_gte']); end=int(w['timestamp_lte'])
   if int(w['timestamp_gte'])!=start or int(w['timestamp_lte'])!=end or end-start!=7*86400: raise ValueError('TX_WINDOW_MISMATCH')
   page=(payload.get('data') or {}).get('marketTransactions') or {}; items=page.get('items') or []; pi=page.get('pageInfo') or {}
   if pi.get('skip')!=off_t or pi.get('limit')!=1000 or pi.get('count')!=len(items) or pi.get('countTotal') is None: raise ValueError('TX_PAGE_PROOF_MISMATCH')
   if total_t is None: total_t=int(pi['countTotal'])
   if int(pi['countTotal'])!=total_t or not items or len(items)>1000: raise ValueError('TX_PAGE_COUNT_INCONSISTENT')
   for event in items:
    try: ets=int(event['timestamp'])
    except (KeyError,TypeError,ValueError): raise ValueError('TX_EVENT_TIMESTAMP_UNKNOWN')
    if str((event.get('chain') or {}).get('id'))!='4663' or (event.get('type') or '').lower()!='liquidation' or not start<=ets<=end: raise ValueError('TX_EVENT_OUTSIDE_QUERY_SCOPE')
   tx_pages.append({'offset':off_t,'returned':len(items),'countTotal':total_t,'pointer':'/data/marketTransactions/items','response_sha256':row['response_sha256']}); events.extend(items); off_t+=len(items)
   continue
  raise ValueError('UNEXPECTED_REQUEST_QUERY')
 if off_m!=total_m or off_t!=total_t or len(market_pages)+len(tx_pages)+1!=len(ledger): raise ValueError('PAGINATION_TERMINAL_NOT_PROVEN')
 market=market_identity(market_rows_all)
 replay=evaluate(market,events,datetime.fromtimestamp(end,timezone.utc))
 expected_cov={'market_pages':len(market_pages),'market_count_total':total_m,'market_terminal_proven':True,'liquidation_pages':len(tx_pages),'countTotal':total_t,'raw_items_seen':off_t,'deduplicated_market_liquidations':replay['unique_liquidations_7d'],'terminal_proven':True,'excluded_reason':EXCLUDED_REASON}
 if result.get('market')!=market or result.get('market_page_proofs')!=market_pages or result.get('pages')!=tx_pages or result.get('coverage')!=expected_cov or result.get('evaluation')!=replay: raise ValueError('DERIVED_RESULT_REPLAY_MISMATCH')
 return {'status':'VERIFIED_OFFLINE','requests':len(ledger),'raw_items_seen':off_t,'market_count_total':total_m,'unique_liquidations_7d':replay['unique_liquidations_7d'],'unique_rolling_24h':replay['unique_rolling_24h'],'trigger':replay['trigger']}
def main():
 p=argparse.ArgumentParser(); p.add_argument('--out'); p.add_argument('--shared',default='/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/research-http'); p.add_argument('--dry-run',action='store_true'); p.add_argument('--now'); p.add_argument('--budget',type=int,default=150); p.add_argument('--verify-capture'); a=p.parse_args()
 if a.verify_capture: print(json.dumps(verify_capture(a.verify_capture),sort_keys=True)); return 0
 if not a.out: p.error('--out is required unless --verify-capture is used')
 now=datetime.fromisoformat((a.now or utc()).replace('Z','+00:00')).astimezone(timezone.utc)
 out=Path(a.out); out.mkdir(parents=True,exist_ok=True); result={'status':'UNKNOWN','started_utc':utc(),'expiry_utc':EXPIRY,'requests':0,'coverage':'UNKNOWN'}; market={}; c=None
 if (out/'result.json').exists():
  try:
   previous=json.loads((out/'result.json').read_text())
   if previous.get('status')=='COMPLETE':
    print(json.dumps({'status':'ALREADY_COMPLETE','requests':0,'source_run_status':'COMPLETE'})); return 0
  except (OSError,ValueError): pass
 try:
  if now>=datetime.fromisoformat(EXPIRY.replace('Z','+00:00')):
   result.update(status='EXPIRED_NO_HTTP',coverage='NOT_TESTED',reason='expiry reached; no HTTP performed',notification={'skipped':'expiry prevents recurring stale alerts'})
   return save(out,result)
  if (out/'request_ledger.jsonl').exists(): raise RuntimeError('PARTIAL_CAPTURE_EXISTS_USE_NEW_RUN_DIR')
  guard=open(out.parent.parent/'runner.pid.lock','a+')
  try: fcntl.flock(guard,fcntl.LOCK_EX|fcntl.LOCK_NB)
  except BlockingIOError: raise RuntimeError('RUNNER_ALREADY_ACTIVE')
  guard.seek(0); guard.truncate(); guard.write(str(os.getpid())+'\n'); guard.flush(); result['_guard_handle']=guard
  remaining=300-(time.monotonic()-_START)
  if remaining<1: raise RuntimeError('WALL_DEADLINE_BEFORE_COLLECTOR')
  c=Collector(out,a.shared,a.budget,deadline_seconds=remaining)
  # Official catalog resolve chain ID, then query every market on that chain; identity is address+chain scoped, never symbol alone.
  cat=c.post('{chains{id network}}',{},'chains'); chains=(cat.get('data') or {}).get('chains') or []; found=[x for x in chains if (x.get('network') or '').lower() in ('robinhood chain','robinhood')]
  if len(found)!=1: raise RuntimeError(f'CHAIN_IDENTITY_NOT_UNIQUE:{len(found)}')
  cid=int(found[0]['id']); moffset=0; mrows=[]; mtotal=None; market_pages=[]
  while True:
   vars={'first':1000,'skip':moffset,'where':{'chainId_in':[cid]}}
   mp=c.post(MARKET_QUERY,vars,f'markets_{moffset}'); mpage=((mp.get('data') or {}).get('markets') or {}); items=market_rows(mp); mpi=mpage.get('pageInfo') or {}; mtotal=mpi.get('countTotal')
   if mtotal is None: raise RuntimeError('MARKET_PAGE_COUNT_UNKNOWN')
   market_pages.append({'offset':moffset,'returned':len(items),'countTotal':mtotal,'pointer':'/data/markets/items','response_sha256':c.ledger[-1]['response_sha256']}); mrows.extend(items); moffset+=len(items)
   if page_terminal(moffset,mtotal,len(items)): break
  if moffset!=int(mtotal): raise RuntimeError('MARKET_PAGINATION_COUNT_MISMATCH')
  rows=mrows; market=market_identity(rows)
  # Require exact asset addresses on chain; preserve API-returned addresses as canonical identity.
  chain=(market.get('chain') or {}); collateral=market.get('collateralAsset') or {}; loan=market.get('loanAsset') or {}
  if int(chain.get('id'))!=cid or not collateral.get('address') or not loan.get('address'): raise RuntimeError('MARKET_ADDRESS_OR_CHAIN_UNKNOWN')
  key=market.get('marketId')
  end=int(now.timestamp()); start=end-7*86400; offset=0; seen={}; total=None; terminal=False; page_proofs=[]
  while c.n<a.budget and time.monotonic()-_START<300:
   v={'first':1000,'skip':offset,'where':{'chainId_in':[cid],'type_in':['Liquidation'],'timestamp_gte':start,'timestamp_lte':end}}
   pl=c.post(TX_QUERY,v,f'liquidations_{offset}'); pg=((pl.get('data') or {}).get('marketTransactions') or {}); items=tx_rows(pl); pi=pg.get('pageInfo') or {}; total=pi.get('countTotal')
   page_proofs.append({'offset':offset,'returned':len(items),'countTotal':total,'pointer':'/data/marketTransactions/items','response_sha256':c.ledger[-1]['response_sha256']})
   for j,e in enumerate(items):
    if (e.get('type') or '').lower()!='liquidation': continue
    try: event_ts=int(e['timestamp'])
    except (KeyError,TypeError,ValueError): raise RuntimeError('TX_EVENT_TIMESTAMP_UNKNOWN')
    if str((e.get('chain') or {}).get('id'))!=str(cid) or not start<=event_ts<=end: raise RuntimeError('TX_EVENT_OUTSIDE_QUERY_SCOPE')
    mk=e.get('market') or {}
    if str(mk.get('marketId')).lower()!=str(key).lower(): continue
    cid_e=(e.get('chain') or {}).get('id'); tx_e=e.get('txHash'); log_e=e.get('logIndex')
    ek=f"UNKNOWN:{offset+j}" if cid_e is None or tx_e is None or log_e is None else f"{cid_e}:{str(tx_e).lower()}:{log_e}"
    if ek in seen and seen[ek]!=e: raise RuntimeError('CONFLICTING_DUPLICATE_EVENT_UNKNOWN')
    seen[ek]=e
   offset+=len(items)
   if page_terminal(offset,total,len(items)): terminal=True; break
   (out/'checkpoint.json').write_text(json.dumps({'status':'paging','market_id':key,'window_start':start,'window_end':end,'offset':offset,'count_total':total,'page_proofs':page_proofs,'updated_utc':utc()},indent=2,sort_keys=True)+'\n')
  if not terminal: raise RuntimeError('PAGINATION_INCOMPLETE_UNKNOWN')
  result.update(status='COMPLETE',coverage={'market_pages':len(market_pages),'market_count_total':mtotal,'market_terminal_proven':moffset==int(mtotal),'liquidation_pages':len(page_proofs),'countTotal':total,'raw_items_seen':offset,'deduplicated_market_liquidations':len(seen),'terminal_proven':terminal,'excluded_reason':EXCLUDED_REASON},market=market,market_pointer='/data/markets/items',market_page_proofs=market_pages,pages=page_proofs)
  result['evaluation']=evaluate(market,list(seen.values()),now); result['notification']=notify(result['evaluation'],market,utc(),a.dry_run)
 except Exception as e:
  result.update(status='ERROR_UNKNOWN',error=type(e).__name__+': '+str(e),coverage='INCOMPLETE_UNKNOWN')
  result['notification']=notify({'trigger':None,'gross_usd_7d':'UNKNOWN','borrow_usd':'UNKNOWN','trigger_gross_3000':None,'trigger_borrow_5000000':None,'trigger_24h_count_3':None,'unique_rolling_24h':'UNKNOWN'},market,utc(),a.dry_run)
 finally:
  guard=result.pop('_guard_handle',None)
  if guard: fcntl.flock(guard,fcntl.LOCK_UN); guard.close()
  if c: ledger=c.ledger
  elif (out/'request_ledger.jsonl').exists():
   try: ledger=[json.loads(line) for line in (out/'request_ledger.jsonl').read_text().splitlines() if line.strip()]
   except (OSError,ValueError): ledger=[]
  else: ledger=[]
  result['requests']=len(ledger); result['http_ledger']=ledger; save(out,result)
 print(json.dumps(result,sort_keys=True,default=str)); return 0 if result['status'] in ('COMPLETE','EXPIRED_NO_HTTP') else 2
_START=time.monotonic()
def save(out,result):
 out=Path(out); (out/'result.json').write_text(json.dumps(result,indent=2,sort_keys=True,default=str)+'\n'); files=[]
 for f in sorted(out.iterdir()):
  if f.is_file() and f.name!='manifest.json': files.append({'path':f.name,'bytes':f.stat().st_size,'sha256':sha(f.read_bytes())})
 (out/'manifest.json').write_text(json.dumps({'files':files,'generated_utc':utc()},indent=2,sort_keys=True)+'\n')
 return 0
if __name__=='__main__': sys.exit(main())
