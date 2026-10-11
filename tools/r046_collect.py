#!/usr/bin/env python3
"""Bounded read-only RPC window collector; never retries and is never run in this task."""
import argparse, fcntl, hashlib, json, os, socket, time, uuid, urllib.error, urllib.request
from datetime import datetime, timezone
from pathlib import Path

ENDPOINT='http://192.168.3.111:8547'; CHAIN=4663
ALLOWED={'eth_chainId','eth_getBlockByNumber','eth_getBlockReceipts','debug_traceBlockByNumber','eth_getLogs','eth_getBlockByHash','eth_syncing','eth_blockNumber'}
def utc():return datetime.now(timezone.utc).isoformat()
def validate(reqs,max_requests,max_bytes,concurrency):
    if not 1<=max_requests<=10000 or not 1<=concurrency<=8:raise ValueError('request cap must be 1..10000 and concurrency 1..8')
    if not isinstance(reqs,list) or not reqs:raise ValueError('request file must be non-empty array')
    if len(reqs)>100 or len(reqs)>max_requests:raise ValueError('batch exceeds 100 or request cap')
    ids=[r.get('id') for r in reqs]
    if any(x is None for x in ids) or len(set(map(str,ids)))!=len(ids):raise ValueError('missing/duplicate request ids')
    if any(r.get('jsonrpc')!='2.0' for r in reqs):raise ValueError('JSON-RPC 2.0 request envelope required')
    if any(r.get('method') not in ALLOWED for r in reqs):raise ValueError('method outside read-only allowlist')
    for r in reqs:
        m=r['method'];p=r.get('params',[])
        if m=='debug_traceBlockByNumber':
            if len(p)!=2 or p[0] in ('latest','pending','safe','finalized') or p[1].get('tracer')!='callTracer':raise ValueError('trace requires one fixed block and explicit callTracer')
        if m=='eth_getLogs':
            if len(p)!=1:raise ValueError('getLogs params shape')
            f=p[0].get('fromBlock');t=p[0].get('toBlock')
            if not f or not t or f in ('latest','pending') or t in ('latest','pending') or not 1<=int(t,16)-int(f,16)+1<=10000:raise ValueError('getLogs fixed block span must be 1..10000')
        if m=='debug_traceBlockByNumber' and hx_range(p[0])!=1:raise ValueError('trace must be bounded to exactly one fixed block')
    if len(json.dumps(reqs,separators=(',',':')).encode())>max_bytes:raise ValueError('request byte budget exceeded')
    return ids
def hx_range(v):return int(v,16) if isinstance(v,str) and v.startswith('0x') else int(v)
def authorize_phase1(request_file,review_file,preflight_block,lease_file):
    request_bytes=Path(request_file).read_bytes();review=json.loads(Path(review_file).read_text())
    if review.get('status')!='APPROVED' or review.get('phase')!=1 or not review.get('reviewer') or not review.get('approved_at_utc') or not review.get('request_plan_sha256'):
        raise ValueError('root phase-1 review absent or invalid; zero requests issued')
    if hashlib.sha256(request_bytes).hexdigest()!=review.get('request_plan_sha256') or str(review.get('preflight_block','')).lower()!=str(preflight_block).lower() or str(review.get('lease_file',''))!=str(lease_file):
        raise ValueError('root review SHA, preflight block or global lease mismatch; zero requests issued')
    return {'plan':json.loads(request_bytes),'used_ids':set(),'preflight_block':str(preflight_block).lower(),'preflight_stage':0}
class Client:
    def __init__(self,out,max_requests=100,max_bytes=2000000,deadline_s=30,concurrency=1,endpoint=ENDPOINT,authorization=None):
        if authorization is None:raise ValueError('root-approved phase-1 authorization required; zero requests issued')
        if not 1<=max_bytes<=10_000_000 or not 1<=deadline_s<=300:raise ValueError('byte cap must be 1..10MB and deadline 1..300s')
        self.out=Path(out);self.out.mkdir(parents=True,exist_ok=True);self.cap=max_requests;self.bytes=max_bytes;self.bytes_used=0;self.deadline=deadline_s;self.concurrency=concurrency;self.endpoint=endpoint;self.used=0;self.started=time.monotonic();self.ledger=self.out/'ledger.jsonl';self.raw=self.out/'raw_http.jsonl';self.authorization=authorization
    def _append(self,path,row):
        with open(path,'a') as f:f.write(json.dumps(row,sort_keys=True)+'\n');f.flush();os.fsync(f.fileno())
    def call(self,reqs,phase):
        if phase=='preflight_chain':
            if self.authorization['preflight_stage']!=0 or reqs!=[{'jsonrpc':'2.0','id':'preflight-chain','method':'eth_chainId','params':[]}]:raise RuntimeError('request is outside root-approved preflight plan')
            self.authorization['preflight_stage']=1
        elif phase=='preflight_history':
            expected=[{'jsonrpc':'2.0','id':'preflight-history','method':'eth_getBlockByNumber','params':[self.authorization['preflight_block'],False]}]
            if self.authorization['preflight_stage']!=1 or reqs!=expected:raise RuntimeError('request is outside root-approved preflight plan')
            self.authorization['preflight_stage']=2
        elif phase=='window_collection':
            planned={str(r.get('id')):r for r in self.authorization['plan']}
            if self.authorization['preflight_stage']!=2 or any(str(r.get('id')) not in planned or planned[str(r.get('id'))]!=r or str(r.get('id')) in self.authorization['used_ids'] for r in reqs):raise RuntimeError('request is outside exact root-reviewed plan')
            self.authorization['used_ids'].update(str(r.get('id')) for r in reqs)
        else:raise RuntimeError('unreviewed collector phase')
        ids=validate(reqs,self.cap-self.used,self.bytes-self.bytes_used,self.concurrency)
        if self.used+len(reqs)>self.cap:raise RuntimeError('request cap exhausted')
        if time.monotonic()-self.started>=self.deadline:raise RuntimeError('deadline exhausted')
        reservation={'phase':phase,'request_ids':ids,'requests':reqs,'reserved_at':utc(),'count':len(reqs)}
        self._append(self.ledger,reservation);self.used+=len(reqs)
        body=json.dumps(reqs,separators=(',',':')).encode()
        if self.bytes_used+len(body)>self.bytes:raise RuntimeError('cumulative request byte cap exhausted before send')
        self.bytes_used+=len(body);t0=time.monotonic_ns();wall0=utc();raw=b'';status=None;err=None
        request=urllib.request.Request(self.endpoint,data=body,headers={'Content-Type':'application/json'})
        try:
            with urllib.request.urlopen(request,timeout=max(.1,min(20,self.deadline-(time.monotonic()-self.started)))) as resp:
                status=resp.status;raw=resp.read(self.bytes-self.bytes_used+1)
        except urllib.error.HTTPError as e:
            status=e.code;raw=e.read(self.bytes-self.bytes_used+1);err='HTTP_ERROR'
        except Exception as e:err=type(e).__name__+': '+str(e)
        t1=time.monotonic_ns();remaining=max(0,self.bytes-self.bytes_used);truncated=len(raw)>remaining;retained=raw[:remaining];self.bytes_used+=len(retained)
        rawrow={'phase':phase,'request_ids':ids,'http_status':status,'wall_start':wall0,'wall_end':utc(),'mono_start_ns':t0,'mono_end_ns':t1,'request_sha256':hashlib.sha256(body).hexdigest(),'request_bytes':len(body),'response_bytes_read':len(raw),'cumulative_bytes_charged':self.bytes_used,'response_truncated':truncated,'transport_error':err,'response_sha256':hashlib.sha256(retained).hexdigest(),'response_raw_hex':retained.hex(),'response_text_prefix':retained[:8192].decode('utf-8','replace')}
        self._append(self.raw,rawrow)
        if err or truncated or self.bytes_used>self.bytes:raise RuntimeError('HTTP error/transport error/response cap; stop without retry')
        try:payload=json.loads(raw)
        except Exception as e:raise RuntimeError('invalid JSON response; stop without retry') from e
        results=payload if isinstance(payload,list) else [payload]
        got=[str(x.get('id')) for x in results if isinstance(x,dict)]
        if len(results)!=len(reqs) or len(got)!=len(reqs) or set(got)!=set(map(str,ids)) or len(set(got))!=len(got):raise RuntimeError('response id set/count/duplicate mismatch')
        if any(x.get('jsonrpc')!='2.0' or (('result' in x)==('error' in x)) for x in results):raise RuntimeError('invalid JSON-RPC 2.0 response envelope')
        byid={str(x['id']):x for x in results};ordered=[byid[str(i)] for i in ids]
        if any('error' in x for x in ordered):raise RuntimeError('RPC error response; stop without retry')
        return ordered
    def preflight(self,block):
        # Separate HTTP envelopes ensure chain and fixed-history availability are independently observable.
        chain=self.call([{'jsonrpc':'2.0','id':'preflight-chain','method':'eth_chainId','params':[]}],'preflight_chain')
        if int(chain[0].get('result','0x0'),16)!=CHAIN:raise RuntimeError('chain id is not 4663')
        hist=self.call([{'jsonrpc':'2.0','id':'preflight-history','method':'eth_getBlockByNumber','params':[block,False]}],'preflight_history')
        if not isinstance(hist[0].get('result'),dict) or hist[0]['result'].get('hash') is None:raise RuntimeError('requested historical block unavailable')
        return {'chain_id':CHAIN,'fixed_block':block,'block_hash':hist[0]['result']['hash'],'status':'PREFLIGHT_PASS'}
def run(reqs,out,max_requests=100,max_bytes=2000000,deadline_s=30,concurrency=1,endpoint=ENDPOINT,preflight_block=None,lease_file=None,request_file=None,root_phase1_review=None):
    if not lease_file:raise ValueError('explicit shared --lease-file is required')
    if not request_file or not root_phase1_review:raise ValueError('root-reviewed request plan and phase-1 review are required; zero requests issued')
    authorization=authorize_phase1(request_file,root_phase1_review,preflight_block,lease_file)
    if reqs!=authorization['plan']:raise ValueError('request array differs from root-reviewed plan; zero requests issued')
    out=Path(out);out.mkdir(parents=True,exist_ok=True)
    lease=Path(lease_file);lease.parent.mkdir(parents=True,exist_ok=True);lock=open(lease,'a+')
    try:fcntl.flock(lock.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)
    except BlockingIOError:raise RuntimeError('R046 node lease already held')
    client=Client(out,max_requests,max_bytes,deadline_s,concurrency,endpoint,authorization)
    result={'status':'NOT_STARTED','endpoint':endpoint,'request_cap':max_requests,'byte_cap':max_bytes,'deadline_s':deadline_s,'concurrency':concurrency,'run_manifest':{'run_id':str(uuid.uuid4()),'machine_id':socket.gethostname(),'clock':'CLOCK_MONOTONIC','started_wall':utc(),'started_mono_ns':time.monotonic_ns()}}
    try:
        if preflight_block is None:raise ValueError('preflight_block is required')
        result['preflight']=client.preflight(preflight_block)
        result['status']='PREFLIGHT_ONLY'
        if reqs:
            result['results']=client.call(reqs,'window_collection');result['status']='READS_COMPLETE'
    except Exception as e:result.update(status='STOPPED_ERROR',error=type(e).__name__+': '+str(e))
    result['requests_reserved']=client.used;result['bytes_charged']=client.bytes_used;result['ledger_path']=str(client.ledger);result['raw_path']=str(client.raw)
    (out/'run.json').write_text(json.dumps(result,indent=2,sort_keys=True)+'\n')
    return result
def main():
    p=argparse.ArgumentParser();p.add_argument('--request-file',required=True);p.add_argument('--out',required=True);p.add_argument('--lease-file',required=True);p.add_argument('--root-phase1-review',required=True,help='root-installed review JSON; must explicitly authorize phase 1');p.add_argument('--preflight-block',required=True);p.add_argument('--max-requests',type=int,default=10000);p.add_argument('--max-bytes',type=int,default=2_000_000);p.add_argument('--deadline-s',type=int,default=30);p.add_argument('--concurrency',type=int,default=1);a=p.parse_args()
    review=json.loads(Path(a.root_phase1_review).read_text())
    if review.get('status')!='APPROVED' or review.get('phase')!=1 or not review.get('reviewer') or not review.get('approved_at_utc') or not review.get('request_plan_sha256'):
        raise SystemExit('root phase-1 review absent or invalid; zero requests issued')
    request_bytes=Path(a.request_file).read_bytes()
    if hashlib.sha256(request_bytes).hexdigest()!=review.get('request_plan_sha256') or str(review.get('preflight_block','')).lower()!=a.preflight_block.lower() or str(review.get('lease_file',''))!=a.lease_file:
        raise SystemExit('root review SHA, preflight block or global lease mismatch; zero requests issued')
    reqs=json.loads(request_bytes);out=run(reqs,a.out,a.max_requests,a.max_bytes,a.deadline_s,a.concurrency,preflight_block=a.preflight_block,lease_file=a.lease_file,request_file=a.request_file,root_phase1_review=a.root_phase1_review);print(json.dumps({k:out.get(k) for k in ('status','requests_reserved','error')},sort_keys=True))
    if out['status']=='STOPPED_ERROR':raise SystemExit(1)
if __name__=='__main__':main()
