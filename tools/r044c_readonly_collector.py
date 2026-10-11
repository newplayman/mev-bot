#!/usr/bin/env python3
"""Root-gated, capped read-only JSON-RPC collector for R044C; no retry or redirects."""
from __future__ import annotations
import argparse,hashlib,json,os,sys,time,urllib.request,urllib.error,threading
from concurrent.futures import ThreadPoolExecutor,wait,FIRST_COMPLETED
from datetime import datetime,timezone
from pathlib import Path
from typing import Any
ROOT=Path(__file__).resolve().parents[1]
READY=ROOT/'out/r044c/ROOT_GATE_READY.json'
ALLOWED={'eth_chainId','eth_getTransactionReceipt','eth_getBlockByNumber','eth_getLogs','eth_call'}
class Stop(RuntimeError):pass
class NoRedirect(urllib.request.HTTPRedirectHandler):
 def redirect_request(self,req,fp,code,msg,headers,newurl):return None
def now():return datetime.now(timezone.utc).isoformat()
def sha(b):return hashlib.sha256(b).hexdigest()
class Collector:
 def __init__(self,root:Path,transport=None):
  self.root=root; self.transport=transport or self._transport; self.root.mkdir(parents=True,exist_ok=True)
  self.dispatch_lock=threading.Lock();self.ledger_lock=threading.Lock();self.error_event=threading.Event()
  self.ledger=self.root/'ledger.jsonl'; self.raw=self.root/'raw'; self.raw.mkdir(exist_ok=True); self.requests=self.root/'requests';self.requests.mkdir(exist_ok=True)
  if self.ledger.exists():
   rows=[json.loads(x) for x in self.ledger.read_text().splitlines() if x.strip()]
   self.count=sum(int(x.get('elements',0)) for x in rows if x.get('state')=='dispatched')
   dispatched={x.get('request_id') for x in rows if x.get('state')=='dispatched'}
   completed={x.get('request_id') for x in rows if x.get('state') in ('complete','error','locked')}
   self.locked=any(x.get('locked') or x.get('state')=='locked' for x in rows) or bool(dispatched-completed)
   self.last_dispatch=max((x.get('time_utc','') for x in rows if x.get('state')=='dispatched'),default='')
  else:self.count=0;self.locked=False;self.last_dispatch=''
  ready=json.loads(READY.read_text()); self.endpoint=ready.get('endpoint') or ready.get('localhost_endpoint');self.cap=int(ready.get('cap_elements',ready.get('cap',0)))
  if not isinstance(self.endpoint,str) or not self.endpoint.startswith(('http://127.0.0.1:','http://localhost:')):raise Stop('gate endpoint must be localhost HTTP')
  if self.cap<1 or self.cap>20000:raise Stop('gate cap invalid')
  self.cap=min(self.cap,20000)
 def _transport(self,req):
  opener=urllib.request.build_opener(urllib.request.ProxyHandler({}),NoRedirect)
  with opener.open(req,timeout=30) as r:return r.status,r.read()
 def call(self,method:str,params:Any):return self.batch([(method,params)])[0]
 def batch(self,calls):
  if not 1<=len(calls)<=12:raise ValueError('batch must contain 1..12 elements')
  if any(m not in ALLOWED for m,p in calls):raise ValueError('method not allowed')
  with self.dispatch_lock:
   if self.locked or self.error_event.is_set():raise Stop('collector locked after quota/RPC error')
   if self.count+len(calls)>self.cap:raise Stop('element cap would be exceeded')
   if self.last_dispatch:
    try:
     age=(datetime.now(timezone.utc)-datetime.fromisoformat(self.last_dispatch)).total_seconds()
     if age<1.01:time.sleep(1.01-age)
    except ValueError:raise Stop('invalid ledger dispatch timestamp; refusing unsafe rate state')
   seq=self.count+1; rid=f'r044c-{seq:05d}'; payload=[{'jsonrpc':'2.0','id':rid+f'-{i}','method':m,'params':p} for i,(m,p) in enumerate(calls)]
   body=json.dumps(payload,separators=(',',':')).encode(); request_file=self.requests/f'{rid}.json'
   if request_file.exists():raise Stop('request payload overwrite refused')
   with request_file.open('wb') as f:f.write(body);f.flush();os.fsync(f.fileno())
   entry={'request_id':rid,'time_utc':now(),'methods':[x[0] for x in calls],'elements':len(calls),'request_sha256':sha(body),'request_payload_path':str(request_file.relative_to(self.root)),'state':'dispatched'}
   # durable count before dispatch
   with self.ledger_lock,self.ledger.open('a') as f:f.write(json.dumps(entry)+'\n');f.flush();os.fsync(f.fileno())
   self.count+=len(calls);self.last_dispatch=entry['time_utc']
   (self.root/'status.json').write_text(json.dumps({'status':'collecting','elements_dispatched':self.count,'element_cap':self.cap},sort_keys=True)+'\n')
  req=urllib.request.Request(self.endpoint,data=body,headers={'Content-Type':'application/json'})
  status=None; raw=b''; error=None
  try:status,raw=self.transport(req)
  except urllib.error.HTTPError as e:status=e.code;raw=e.read();error=f'HTTP_{status}'
  except Exception as e:error=type(e).__name__
  response_sha=sha(raw) if raw else None; file=self.raw/f'{rid}.json'
  if file.exists():self.locked=True;raise Stop('raw overwrite refused')
  if raw:file.write_bytes(raw)
  parsed=None
  try:parsed=json.loads(raw) if raw else None
  except Exception:error=error or 'invalid_json'
  rpc_error=bool(isinstance(parsed,dict) and parsed.get('error')) or (isinstance(parsed,list) and any(isinstance(x,dict) and x.get('error') for x in parsed))
  response_items=parsed if isinstance(parsed,list) else ([parsed] if isinstance(parsed,dict) else [])
  expected_ids=[x['id'] for x in payload]; response_map={x.get('id'):x for x in response_items if isinstance(x,dict)}
  protocol_error=None
  if len(response_items)!=len(calls) or len(response_map)!=len(calls) or set(response_map)!=set(expected_ids):protocol_error='response_id_or_count_mismatch'
  bad=status!=200 or error or rpc_error or not isinstance(parsed,(list,dict)) or protocol_error
  result={'request_id':rid,'response_time_utc':now(),'http_status':status,'response_sha256':response_sha,'raw_path':str(file.relative_to(self.root)) if raw else None,'error':error or ('rpc_error' if rpc_error else protocol_error),'state':'error' if bad else 'complete','locked':bool(bad)}
  with self.ledger_lock,self.ledger.open('a') as f:f.write(json.dumps(result)+'\n');f.flush();os.fsync(f.fileno())
  if bad:
   self.error_event.set();self.locked=True;(self.root/'status.json').write_text(json.dumps({'status':'locked','elements_dispatched':self.count,'element_cap':self.cap,'failed_request_id':rid},sort_keys=True)+'\n')
   raise Stop(f'gate request failed; locked, no retry; raw={result["raw_path"]}')
  results=[]
  for expected_id in expected_ids:
   x=response_map[expected_id]
   if x.get('error') or 'result' not in x:self.error_event.set();self.locked=True;raise Stop('JSON-RPC error; locked')
   results.append(x['result'])
  return results

def main():
 p=argparse.ArgumentParser();p.add_argument('--plan',type=Path,required=True);p.add_argument('--out',type=Path,default=ROOT/'out/r044c/data/raw_cache');p.add_argument('--max-inflight',type=int,default=2);a=p.parse_args()
 if not 1<=a.max_inflight<=2:raise ValueError('max-inflight must be 1 or 2')
 # Plan is prepared offline and is a list of exact method/params payloads; no endpoint CLI.
 rows=json.loads(a.plan.read_text()); c=Collector(a.out); done=0
 completed=set()
 if c.ledger.exists():
  for ln in c.ledger.read_text().splitlines():
   try: entry=json.loads(ln)
   except Exception:continue
   if entry.get('state')!='complete':continue
   reqfile=c.root/(entry.get('request_payload_path') or f"requests/{entry['request_id']}.json")
   try:payload=json.loads(reqfile.read_text())
   except Exception:continue
   for q in (payload if isinstance(payload,list) else [payload]):completed.add((q.get('method'),json.dumps(q.get('params'),sort_keys=True,separators=(',',':'))))
 pending=[x for x in rows if (x['method'],json.dumps(x['params'],sort_keys=True,separators=(',',':'))) not in completed]
 parts=[pending[i:i+12] for i in range(0,len(pending),12)]; cursor=0; inflight=set(); failure=None
 with ThreadPoolExecutor(max_workers=a.max_inflight) as pool:
  while cursor<len(parts) or inflight:
   while cursor<len(parts) and len(inflight)<a.max_inflight and not c.error_event.is_set():
    part=parts[cursor];cursor+=1;inflight.add(pool.submit(c.batch,[(x['method'],x['params']) for x in part]))
   if not inflight:break
   finished,_=wait(inflight,return_when=FIRST_COMPLETED)
   for future in finished:
    inflight.remove(future)
    try:done+=len(future.result())
    except Exception as exc:failure=failure or exc;c.error_event.set()
  if failure:raise failure
 (a.out/'status.json').write_text(json.dumps({'status':'complete','elements_completed':done,'elements_charged':c.count,'cap':c.cap},sort_keys=True)+'\n')
 print(json.dumps({'elements_completed':done,'elements_charged':c.count,'cap':c.cap,'status':'complete'}))
if __name__=='__main__':main()
