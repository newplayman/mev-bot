#!/usr/bin/env python3
"""Foreground, bounded N-C window runner. No daemonization; each census window is resumable."""
import argparse, datetime as dt, json, os, pathlib, signal, subprocess, sys, time
import importlib.util
ROOT=pathlib.Path(__file__).resolve().parents[2]
CENSUS=ROOT/'tools/onchain_research/evm_arb_census.py'
CFG=ROOT/'tools/onchain_research/nc_rpc_pools.json'
spec=importlib.util.spec_from_file_location('census',CENSUS); census=importlib.util.module_from_spec(spec); spec.loader.exec_module(census)
UTC=dt.timezone.utc

def parse(s): return dt.datetime.fromisoformat(s.replace('Z','+00:00')).astimezone(UTC)
def main():
 p=argparse.ArgumentParser()
 p.add_argument('--data-dir',required=True); p.add_argument('--plan',default=str(ROOT/'ops/t2/nevm/NC/CONFIG.json'))
 p.add_argument('--max-hours',type=float,default=24); p.add_argument('--max-requests',type=int,default=300000); p.add_argument('--max-bytes',type=int,default=8*1024**3)
 a=p.parse_args()
 if not (0 < a.max_hours <= 24 and 0 < a.max_requests <= 300000 and 0 < a.max_bytes <= 8*1024**3):p.error('limits must be positive and <=24h, 300000 requests, 8 GiB')
 root=pathlib.Path(a.data_dir).resolve(); root.mkdir(parents=True,exist_ok=True)
 plan=json.load(open(a.plan)); started=time.monotonic(); stop=started+a.max_hours*3600; calls=0
 manifest=root/'manifest.json'; ledger=root/'request_ledger.json'
 manifest_state={'schema':1,'started_utc':dt.datetime.now(UTC).isoformat(),'data_dir':str(root),'status':'RUNNING','completed':[],'pending':plan['windows'],'request_budget':a.max_requests,'byte_budget':a.max_bytes}
 state=manifest_state
 if manifest.exists():
  old=json.load(open(manifest)); state.update(old); state['status']='RUNNING'
 if not ledger.exists():ledger.write_text(json.dumps({'requests_used':int(state.get('requests_used',0))})+'\n')
 os.environ['NC_REQUEST_LEDGER']=str(ledger)
 def read_calls():
  try:return int(json.load(open(ledger)).get('requests_used',0))
  except (OSError,ValueError,TypeError):return int(state.get('requests_used',0))
 calls=read_calls(); stop_requested=False; active_child=None
 deferred=[]
 os.environ['NC_DEADLINE_EPOCH']=str(time.time()+(stop-time.monotonic()))
 def on_signal(signum,frame):
  nonlocal stop_requested
  stop_requested=True
  if active_child and active_child.poll() is None: active_child.terminate()
 signal.signal(signal.SIGTERM,on_signal); signal.signal(signal.SIGINT,on_signal)
 def save():
  tmp=manifest.with_suffix('.json.part'); tmp.write_text(json.dumps(state,indent=2)); os.replace(tmp,manifest)
 def size(): return sum(x.stat().st_size for x in root.rglob('*') if x.is_file())
 save()
 while state['pending']:
  calls=read_calls()
  if stop_requested or time.monotonic()>=stop or size()>=a.max_bytes or calls>=a.max_requests:
   state['status']='PARTIAL_BUDGET_STOP'; break
  w=state['pending'][0]
  if w.get('status') in ('UNKNOWN','ENUMERATE_ON_LAUNCH') and w.get('chain_id')==5042:
   remaining_hours=max(0.01,(stop-time.monotonic())/3600);arc_counted=int(state.get('arc_requests_counted',0));arc_request_cap=max(1,a.max_requests-calls+arc_counted);remaining_bytes=max(1,a.max_bytes-size())
   enum_cmd=[sys.executable,str(ROOT/'tools/onchain_research/nc_arc_prepare.py'),'--data-dir',str(root),'--max-hours',str(remaining_hours),'--max-requests',str(arc_request_cap),'--max-bytes',str(remaining_bytes)]
   state['last_command']=enum_cmd;save()
   arc_counted=int(state.get('arc_requests_counted',0))
   try:
    active_child=subprocess.Popen(enum_cmd)
    while active_child.poll() is None and time.monotonic()<stop and not stop_requested:time.sleep(.25)
    if active_child.poll() is None:active_child.terminate();active_child.wait(timeout=35)
    active_child=None
   except (OSError,subprocess.TimeoutExpired):active_child=None
   if stop_requested or time.monotonic()>=stop:
    enum_manifest=root/'arc_address_manifest.json';calls=read_calls()
    if enum_manifest.exists():
     em=json.load(open(enum_manifest));enum_count=int(em.get('request_count',0));calls+=max(0,enum_count-int(state.get('arc_requests_counted',0)));state['arc_requests_counted']=enum_count;ledger.write_text(json.dumps({'requests_used':calls})+'\n')
    state['status']='PARTIAL_INTERRUPTED';state['requests_used']=calls;save();break
   enum_manifest=root/'arc_address_manifest.json'
   if enum_manifest.exists():
    em=json.load(open(enum_manifest));enum_count=int(em.get('request_count',0));calls+=max(0,enum_count-arc_counted);state['arc_requests_counted']=enum_count
    ledger.write_text(json.dumps({'requests_used':calls})+'\n')
    if em.get('status')=='READY' and (root/'arc_addresses.json').exists():w['status']='READY';w['address_file']=str(root/'arc_addresses.json');state['requests_used']=calls;save()
    else:
     state.setdefault('attempts',[]).append({'window':w.get('id'),'status':'ARC_ENUMERATION_PARTIAL','request_count':enum_count,'reason':str(em.get('status'))})
     deferred.append(w);state['pending'].pop(0);state['requests_used']=calls;save();continue
   else:
    state.setdefault('attempts',[]).append({'window':w.get('id'),'status':'ARC_ENUMERATION_NO_MANIFEST'})
    deferred.append(w);state['pending'].pop(0);save();continue
  elif w.get('status')=='UNKNOWN':
   state['completed'].append(w);state['pending'].pop(0);save();continue
  if not w.get('from_block') or not w.get('to_block'):
   cfg=json.load(open(CFG)); pool=census.RpcPool({**cfg['chains'][str(w['chain_id'])],'max_requests':a.max_requests})
   try:
    chain_hex,_=pool.call('eth_chainId',[])
    if int(chain_hex,16)!=int(w['chain_id']):
     state['status']='PARTIAL_CHAIN_ID_MISMATCH';state['last_error']=f"expected {w['chain_id']}, received {int(chain_hex,16)}";save();break
    latest,_=pool.call('eth_blockNumber',[]); hi=census.hx(latest)-30
    def timestamp(n):
     block,_=pool.call('eth_getBlockByNumber',[hex(n),False]); return census.hx(block['timestamp'])
    bt=float(cfg['chains'][str(w['chain_id'])].get('block_time_s',1.0));lo0=0
    if not w.get('from_utc','').startswith('RELATIVE_'):lo0=max(0,hi-int((time.time()-parse(w['from_utc']).timestamp())/max(bt,0.05)*1.5)-2000)
    def first_at_or_after(target):
     lo,upper=lo0,hi
     while lo<upper:
      mid=(lo+upper)//2
      if timestamp(mid)<target:lo=mid+1
      else:upper=mid
     return lo
    if w.get('from_utc','').startswith('RELATIVE_'):
     end=(timestamp(hi)//3600)*3600; start=end-6*3600
    else:start=int(parse(w['from_utc']).timestamp());end=int(parse(w['to_utc']).timestamp())
    first=first_at_or_after(start); end_first=first_at_or_after(end);last=end_first-1
    if last<first:
     calls=read_calls();state['status']='PARTIAL_BOUNDARY_ERROR';state['last_error']='invalid timestamp bounds';state['requests_used']=calls;save();break
    first_ts=timestamp(first);prev_ts=timestamp(first-1) if first>0 else 0;last_ts=timestamp(last);next_ts=timestamp(end_first)
    calls=read_calls()
    if calls>=a.max_requests:
     state['status']='PARTIAL_BOUNDARY_ERROR';state['last_error']='request cap reached while verifying boundaries';state['requests_used']=calls;save();break
    if not (prev_ts < start <= first_ts and last_ts < end <= next_ts):
     state['status']='PARTIAL_BOUNDARY_ERROR';state['last_error']='timestamp bracket verification failed';save();break
    w['from_block']=first;w['to_block']=last;w['actual_from_utc']=dt.datetime.fromtimestamp(first_ts,UTC).isoformat();w['actual_to_utc']=dt.datetime.fromtimestamp(last_ts,UTC).isoformat();w['chain_id_verified']=int(chain_hex,16);w['timestamp_brackets_verified']=True
    state['requests_used']=calls;save()
   except Exception as e:
    calls=read_calls();state['status']='PARTIAL_BOUNDARY_ERROR';state['last_error']=type(e).__name__+': '+str(e)[:200];state['requests_used']=calls;save();break
  out=root/w['id']; raw=out/'raw'; out.mkdir(parents=True,exist_ok=True)
  cmd=[sys.executable,str(CENSUS),'--chain-id',str(w['chain_id']),'--rpc-file',str(CFG),'--from-block',str(w['from_block']),'--to-block',str(w['to_block']),'--out',str(out),'--raw-dir',str(raw),'--workers','2','--min-gross-usd','0','--max-requests',str(a.max_requests),'--max-bytes',str(a.max_bytes),'--no-competition','--scan-actor-failures']
  if w.get('address_file'):cmd.extend(['--address-file',w['address_file']])
  topic_map=root/'arc_address_topics.json'
  if w.get('chain_id')==5042 and topic_map.exists():cmd.extend(['--address-topic-map-file',str(topic_map)])
  arc_evidence=root/'arc_address_manifest.json'
  if w.get('chain_id')==5042 and arc_evidence.exists():cmd.extend(['--address-coverage-evidence-file',str(arc_evidence)])
  state['last_command']=cmd;save()
  env={**os.environ,'NC_REQUEST_LEDGER':str(ledger),'NC_DEADLINE_EPOCH':str(time.time()+(stop-time.monotonic()))}
  try:
   active_child=subprocess.Popen(cmd,env=env)
   while active_child.poll() is None and time.monotonic()<stop and not stop_requested:time.sleep(.25)
   if active_child.poll() is None:active_child.terminate();active_child.wait(timeout=10)
   code=active_child.returncode;active_child=None;calls=read_calls()
   if code!=0:
    if stop_requested or time.monotonic()>=stop:
     w['status']='INTERRUPTED_RESUMABLE';w['reason']=f'collector_exit_{code}; requests_used={calls}; raw cache retained'
     state['requests_used']=calls;state['status']='PARTIAL_INTERRUPTED';save();break
    state.setdefault('attempts',[]).append({'window':w.get('id'),'status':'FAILED_PARTIAL','exit_code':code,'requests_used':calls,'raw_cache_retained':True})
    deferred.append(w);state['pending'].pop(0);state['requests_used']=calls;save()
    if stop_requested or time.monotonic()>=stop or calls>=a.max_requests:state['status']='PARTIAL_BUDGET_STOP';break
    continue
  except (OSError,subprocess.TimeoutExpired) as e:
   active_child=None;calls=read_calls();state.setdefault('attempts',[]).append({'window':w.get('id'),'status':'FAILED_PARTIAL','reason':type(e).__name__,'raw_cache_retained':True})
   deferred.append(w);state['pending'].pop(0);state['requests_used']=calls;save();continue
  result=json.load(open(out/'result.json')); used=result.get('rpc_usage',{}).get('_pool',{}).get('requests',0);calls=read_calls()
  state['completed'].append({**w,'result':str(out/'result.json'),'requests':used,'result_sha256':__import__('hashlib').sha256((out/'result.json').read_bytes()).hexdigest()})
  state['pending'].pop(0);state['request_budget']=a.max_requests-calls;state['bytes_used']=size();save()
 if deferred:
  state['pending'].extend(deferred)
  if state['status']=='RUNNING':state['status']='PARTIAL_WINDOWS_REMAIN'
 state['ended_utc']=dt.datetime.now(UTC).isoformat();state.setdefault('bytes_used',size());state['requests_used']=read_calls()
 if state['status']=='RUNNING' and not state['pending']:state['status']='COMPLETE'
 elif state['status']=='RUNNING':state['status']='PARTIAL_INTERRUPTED'
 save();print(json.dumps({k:state[k] for k in ('status','data_dir','requests_used','bytes_used','completed','pending')},indent=2))
 return 0 if state['status']=='COMPLETE' else 2
if __name__=='__main__':raise SystemExit(main())
