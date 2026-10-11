#!/usr/bin/env python3
"""Bounded read-only Arc V3 pool enumeration for the N-C address-filtered census."""
import argparse,datetime as dt,gzip,hashlib,http.client,json,pathlib,signal,sys,time,urllib.error,urllib.request
ROOT=pathlib.Path(__file__).resolve().parents[2]
CFG=ROOT/'tools/onchain_research/nc_rpc_pools.json'
sys.path.insert(0,str(ROOT))
from tools.onchain_research.evm_arb_census import topic,SWAP_TOPICS
FACTORY='0xf0db7b58379503491d857db50ac9ece64c653918'
MANAGER='0x8366a39cc670b4001a1121b8f6a443a643e40951'
FACTORY_DEPLOY_TX='0x603dae1a5f2d5c6a98fb241550934263aab2b71a48135d174b6129886a39bf6a'
POOL_CREATED=topic('PoolCreated(address,address,uint24,int24,address)')
MAX_RESPONSE=8*1024*1024
UTC=dt.timezone.utc
STOP_REQUESTED=False

def on_signal(signum,frame):
 global STOP_REQUESTED
 STOP_REQUESTED=True

def main():
 signal.signal(signal.SIGTERM,on_signal);signal.signal(signal.SIGINT,on_signal)
 p=argparse.ArgumentParser();p.add_argument('--data-dir',required=True);p.add_argument('--max-hours',type=float,default=24);p.add_argument('--max-requests',type=int,default=300000);p.add_argument('--max-bytes',type=int,default=8*1024**3);p.add_argument('--initial-range',type=int,default=10000);a=p.parse_args()
 if not (0 < a.max_hours <= 24 and 0 < a.max_requests <= 300000 and 0 < a.max_bytes <= 8*1024**3 and a.initial_range>=1):p.error('limits must be positive and <=24h, 300000 requests, 8 GiB')
 root=pathlib.Path(a.data_dir).resolve();root.mkdir(parents=True,exist_ok=True);raw=root/'arc_factory_logs';raw.mkdir(exist_ok=True)
 cfg=json.load(open(CFG))['chains']['5042'];url=cfg['endpoints'][0]['url'];beg=time.monotonic();deadline=beg+a.max_hours*3600;calls=0;last_req=0.;backoff=1
 statefile=root/'arc_address_manifest.json';state={'schema':1,'status':'RUNNING','chain_id':5042,'factory':FACTORY,'pool_manager':MANAGER,'pool_created_topic':POOL_CREATED,'request_count':0,'completed_ranges':[],'verified_pool_count':0,'unverified_pool_count':0,'address_file':str(root/'arc_addresses.json')}
 if statefile.exists(): state=json.load(open(statefile)); calls=state.get('request_count',0)
 def save():
  state['request_count']=calls;t=statefile.with_suffix('.json.part');t.write_text(json.dumps(state,indent=2));t.replace(statefile)
 def disk_size():return sum(x.stat().st_size for x in root.rglob('*') if x.is_file())
 def rpc(method,params):
  nonlocal calls,last_req,backoff
  while time.monotonic()-last_req<1.0 and not STOP_REQUESTED:time.sleep(min(.2,1.0-(time.monotonic()-last_req)))
  if STOP_REQUESTED or time.monotonic()>=deadline or calls>=a.max_requests or disk_size()>a.max_bytes-MAX_RESPONSE:raise RuntimeError('budget_stop')
  body=json.dumps({'jsonrpc':'2.0','id':1,'method':method,'params':params}).encode()
  req=urllib.request.Request(url,body,{'Content-Type':'application/json','User-Agent':'nc-arc-enumerator/0.1'});calls+=1;last_req=time.monotonic()
  try:
   with urllib.request.urlopen(req,timeout=30) as r:resp=r.read(MAX_RESPONSE+1)
  except urllib.error.HTTPError as e:
   if e.code==429:time.sleep(backoff);backoff=min(backoff*2,60);raise RuntimeError('429 cooldown')
   raise RuntimeError(f'HTTPError {e.code}: {str(e)[:160]}')
  except http.client.IncompleteRead as e:
   raise OverflowError(f'IncompleteRead partial_bytes={len(e.partial)} expected={e.expected}; truncated=true')
  except (urllib.error.URLError,TimeoutError) as e:
   raise RuntimeError(f'transient_rpc_error {type(e).__name__}: {str(e)[:160]}')
  try:
   if len(resp)>MAX_RESPONSE:raise OverflowError('response exceeds 8 MiB; not parsed')
   d=json.loads(resp)
  except json.JSONDecodeError as e:
   raise OverflowError(f'truncated_or_invalid_json position={e.pos}; not parsed')
  if d.get('error'):
   msg=str(d['error'])
   if 'rate' in msg.lower() or 'limit' in msg.lower():time.sleep(backoff);backoff=min(backoff*2,60)
   raise RuntimeError(msg[:200])
  backoff=1;return d['result'],resp
 try:
  chain,_=rpc('eth_chainId',[]);assert int(chain,16)==5042
  head_s,_=rpc('eth_blockNumber',[]);head=int(head_s,16)-30
  rec,_=rpc('eth_getTransactionReceipt',[FACTORY_DEPLOY_TX])
  if rec and rec.get('status')=='0x1' and rec.get('contractAddress','').lower()==FACTORY:deploy=int(rec['blockNumber'],16);state['deploy_block_source']='deploy_tx_receipt'
  else:
   lo,hi_=0,head
   while lo<hi_:
    mid=(lo+hi_)//2;c,_=rpc('eth_getCode',[FACTORY,hex(mid)])
    if len(c)>2:hi_=mid
    else:lo=mid+1
   deploy=lo;state['deploy_block_source']='eth_getCode_bisect_receipt_missing'
  codes={}
  for label,addr in [('factory',FACTORY),('pool_manager',MANAGER)]:
   code,_=rpc('eth_getCode',[addr,hex(head)]);codes[label]=(len(code)-2)//2
   if codes[label]<=0:raise RuntimeError(f'{label} has empty code at {head}')
  known={int(x['from_block']):x for x in state.get('completed_ranges',[])};span=a.initial_range;start=deploy;failures={}
  while start<=head and not STOP_REQUESTED:
   end=min(start+span-1,head);chunk=known.get(start)
   if chunk and int(chunk['to_block'])==end:
    f=raw/chunk['file'];payload=f.read_bytes()
    if hashlib.sha256(payload).hexdigest()==chunk['sha256']:
     start=end+1;continue
   try:
    logs,_=rpc('eth_getLogs',[{'fromBlock':hex(start),'toBlock':hex(end),'address':FACTORY,'topics':[POOL_CREATED]}])
   except (OverflowError,RuntimeError) as e:
    if str(e)=='budget_stop':state['status']='PARTIAL_BUDGET_STOP';state['failed_ranges']=state.get('failed_ranges',[])+[{'from_block':start,'to_block':end,'error':'budget_stop'}];save();break
    state.setdefault('errors',[]).append({'from':start,'to':end,'error':str(e)[:200]});span=max(100,span//2)
    failures[start]=failures.get(start,0)+1
    if failures[start]>=3:
     state.setdefault('failed_ranges',[]).append({'from_block':start,'to_block':end,'error':str(e)[:200]});start=end+1;failures.pop(start-span,None)
    if span<=100 and ('429' in str(e).lower() or 'rate' in str(e).lower()):time.sleep(2)
    save();continue
   payload=json.dumps(logs,separators=(',',':')).encode();name=f'poolcreated_{start}_{end}.json.gz';f=raw/name
   with gzip.open(f,'wb') as z:z.write(payload)
   state['completed_ranges']=[x for x in state.get('completed_ranges',[]) if int(x['from_block'])!=start]
   state['completed_ranges'].append({'from_block':start,'to_block':end,'logs':len(logs),'file':name,'sha256':hashlib.sha256(f.read_bytes()).hexdigest()});start=end+1;save()
  pools=set()
  for chunk in state['completed_ranges']:
   for log in json.load(gzip.open(raw/chunk['file'],'rt')):
    pool=decode_pool_created(log)
    if pool:pools.add(pool)
  addresses=[MANAGER];verified=[];unverified=[]
  for addr in sorted(pools):
   try:
    code,_=rpc('eth_getCode',[addr,hex(head)])
    if len(code)>2:verified.append(addr)
    else:unverified.append(addr)
   except Exception as e:unverified.append(addr);state.setdefault('code_errors',[]).append({'address':addr,'error':str(e)[:120]})
   if STOP_REQUESTED or time.monotonic()>=deadline or calls>=a.max_requests:break
  cursor=deploy
  for item in sorted(state['completed_ranges'],key=lambda z:int(z['from_block'])):
   if int(item['from_block'])>cursor:break
   cursor=max(cursor,int(item['to_block'])+1)
  range_complete=cursor>head
  state['verified_pool_count']=len(verified);state['unverified_pool_count']=len(unverified);state['checked_block']=head;state['deployment_block']=deploy;state['code_bytes']=codes;state['max_range_observed']=span;state['enumerated_pool_count']=len(pools);state['range_coverage_complete']=range_complete;state['address_coverage']='COMPLETE_FOR_ENUMERATED_FACTORY_EVENTS' if range_complete else 'PARTIAL_UNKNOWN'
  address_list=addresses+verified
  tmp=root/'arc_addresses.json.part';tmp.write_text(json.dumps(address_list,indent=2)+'\n');tmp.replace(root/'arc_addresses.json')
  v4_topic=next(k for k,v in SWAP_TOPICS.items() if v=='uniswapv4')
  v3_topic=next(k for k,v in SWAP_TOPICS.items() if v=='v3like')
  topic_map={MANAGER:[v4_topic],**{addr:[v3_topic] for addr in verified}}
  topic_tmp=root/'arc_address_topics.json.part';topic_tmp.write_text(json.dumps(topic_map,indent=2,sort_keys=True)+'\n');topic_tmp.replace(root/'arc_address_topics.json')
  state['status']='READY' if not unverified and range_complete and len(verified)==len(pools) else 'PARTIAL_UNKNOWN';save()
 except Exception as e:
  state['status']='PARTIAL_BUDGET_STOP' if str(e)=='budget_stop' else 'PARTIAL_ERROR';state['last_error']=str(e)[:240];save()
 print(json.dumps({k:state.get(k) for k in ('status','deployment_block','checked_block','max_range_observed','enumerated_pool_count','verified_pool_count','unverified_pool_count','address_coverage','request_count','last_error')},indent=2))
 return 0 if state['status']=='READY' else 2

def decode_pool_created(log):
 if not log.get('topics') or log['topics'][0].lower()!=POOL_CREATED.lower():return None
 data=log.get('data','0x')
 if len(data)<130:return None
 return '0x'+data[2+64+24:2+128].lower()

if __name__=='__main__':raise SystemExit(main())
