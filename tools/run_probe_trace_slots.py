#!/usr/bin/env python3
"""Bounded trace-guided tax-cache refresh; never writes raw SLOAD keys as slots."""
from __future__ import annotations
import argparse, copy, hashlib, json, math, os, re, shutil, sys, time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional
ROOT=Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path: sys.path.insert(0,str(ROOT))
from tools import rh_tax_probe_cache as cache_mod, r13h4_exec_sim as exec_sim, radar_full_scanner as rfs
from tools.node_readonly_rpc_client import NodeReadOnlyRpcClient, BudgetExceeded, ProbeInterrupted

TARGET=exec_sim.TARGET_OVERRIDE_ADDR
ZERO='0x'+'0'*40
TRACE_OPTIONS={'disableMemory':True,'disableStorage':True,'disableStack':False}
SENTINELS=(1234567890,987654321)
MAX_CANDIDATES=8
EXPECTED_SOURCE_CACHE_SHA256='ace2664dd07fea074e8bb39157c294de62f79a05f15b059b061a6ad81c482e39'
EXPECTED_SOURCE_CACHE_KEY_COUNT=1471
PRODUCTION_OUTPUT_DIR=Path('/data/taxcache_staging/20261008c/trace-slots')
EXPECTED_BYTECODE_SHA256='e04e2e37c46d91ce73d53e223d26fba9a351e6774c9b8431aa1a2e1b7c8847b0'
EXPECTED_FAILED_KEYS_SHA256='99534b3c20f70037a9acc383f7ab5f8620e673a0f584f756db5b849fbad70681'

def _addr(word: str)->str:
    return '0x'+word[-40:].lower()
def _word(value: int)->str:
    return '0x'+format(value,'064x')
def _balance_data(): return '0x70a08231'+TARGET[2:].rjust(64,'0')

def normalize_stack_word(value: Any)->str:
    """Normalize a JSON-RPC stack word without coercing non-string values."""
    if not isinstance(value,str): raise ValueError('stackword-not-string')
    raw=value[2:] if value.startswith('0x') else value
    if not 1<=len(raw)<=64 or not re.fullmatch(r'[0-9a-fA-F]+',raw):
        raise ValueError('stackword-invalid-hex-or-width')
    return raw.lower().rjust(64,'0')

def _invalid_stackword_diagnostic(value: Any, op: str, index: int)->Dict[str,Any]:
    # Keep only the smallest useful mismatch sample; never persist a full trace here.
    if isinstance(value,str): text=value
    elif value is None or type(value) in (int,float,bool): text=repr(value)
    else: text='<'+type(value).__name__+'>'
    diagnostic={'op':op,'index':index,'value_type':type(value).__name__,'value_preview':text[:80]}
    if len(text)>80: diagnostic['value_length']=len(text)
    return diagnostic

def extract_sloads(trace: Dict[str,Any], token: str)->Dict[str,Any]:
    """Reconstruct EVM storage context for Geth structLogs; unknown on ambiguity."""
    if not isinstance(trace,dict) or trace.get('failed') or trace.get('error') or not isinstance(trace.get('structLogs'),list):
        return {'status':'UNKNOWN','reason':'TRACE_ERROR_OR_MISSING_STRUCTLOGS','candidates':[],'external':[]}
    token=token.lower(); logs=trace['structLogs']; frames={}; pending={}; candidates=[]; external=[]; prev_depth=None; prev_op=None; invalid_stackword=None
    for i,step in enumerate(logs):
        try:
            depth=int(step['depth']); op=str(step['op']).upper(); stack=step['stack']
            if not isinstance(stack,list): raise ValueError('stack')
            if prev_depth is not None and depth==prev_depth and prev_op in ('CALL','STATICCALL','DELEGATECALL','CALLCODE'):
                # A call that did not enter a child has no next-depth frame; do not
                # let its target leak into a later CREATE or unrelated call.
                pending.pop(depth,None)
            if prev_depth is None:
                if depth!=1: raise ValueError('root-depth')
                frames[depth]=(token,token)
            elif depth>prev_depth:
                if depth!=prev_depth+1 or prev_depth not in pending: raise ValueError('depth-jump')
                frames[depth]=pending.pop(prev_depth)
            elif depth<prev_depth:
                if depth<1: raise ValueError('depth-underflow')
                frames={d:f for d,f in frames.items() if d<=depth}
                pending={d:f for d,f in pending.items() if d<depth}
                if depth not in frames: raise ValueError('missing-frame')
            code,storage=frames[depth]
            if op in ('CREATE','CREATE2'):
                raise ValueError('unsupported-create-frame')
            if op in ('CALL','STATICCALL','DELEGATECALL','CALLCODE'):
                minimum=7 if op in ('CALL','CALLCODE') else 6
                if len(stack)<minimum: raise ValueError('call-stack-short')
                try:
                    call_target_word=normalize_stack_word(stack[-2])
                except ValueError:
                    invalid_stackword=_invalid_stackword_diagnostic(stack[-2],op,i)
                    raise ValueError('call-target-malformed')
                target=_addr(call_target_word)
                child_storage=storage if op in ('DELEGATECALL','CALLCODE') else target
                pending[depth]=(target,child_storage)
            elif op=='SLOAD':
                if len(stack)<1: raise ValueError('sload-stack-short')
                try:
                    key=normalize_stack_word(stack[-1])
                except ValueError:
                    invalid_stackword=_invalid_stackword_diagnostic(stack[-1],op,i)
                    raise ValueError('sload-key-malformed')
                row={'key':'0x'+key,'code_address':code,'storage_address':storage,'depth':depth,'step':i}
                (candidates if storage==token else external).append(row)
            prev_depth=depth
            prev_op=op
        except Exception as exc:
            result={'status':'UNKNOWN','reason':'MALFORMED_TRACE:'+str(exc),'candidates':candidates,'candidate_records':candidates,'external':external}
            if invalid_stackword is not None: result['invalid_stackword']=invalid_stackword
            return result
    if not candidates: return {'status':'UNKNOWN','reason':'NO_ROOT_STORAGE_SLOAD','candidates':[],'external':external}
    if prev_depth!=1: return {'status':'UNKNOWN','reason':'TRUNCATED_NESTED_FRAME','candidates':[],'candidate_records':candidates,'external':external}
    seen=[]
    for c in candidates:
        if c['key'] not in seen: seen.append(c['key'])
    return {'status':'OK','reason':None,'candidates':seen[:MAX_CANDIDATES],'candidate_records':candidates,'external':external}

def validate_candidate(client, token: str, key: str, block_ref: Dict[str,Any])->Dict[str,Any]:
    observations=[]
    for sentinel in SENTINELS:
        override={token.lower():{'stateDiff':{key:_word(sentinel)}}}
        r=client.call_raw('eth_call',[{'to':token.lower(),'data':_balance_data()},block_ref,override])
        observations.append({'sentinel':sentinel,'ok':bool(r.get('ok')),'result':r.get('result'),'error':r.get('error')})
        try: matched=bool(r.get('ok')) and int(r.get('result'),16)==sentinel
        except Exception: matched=False
        if not matched: return {'ok':False,'observations':observations}
    return {'ok':True,'observations':observations}

class PinnedClient:
    """Reuse original test_transfer_tax while pinning its `latest` to trace block hash."""
    def __init__(self,client,block_ref): self.client=client; self.block_ref=block_ref
    def call_raw(self,method,params,*args,**kwargs):
        if method=='eth_call' and len(params)>=2 and params[1]=='latest': params=list(params); params[1]=self.block_ref
        return self.client.call_raw(method,params,*args,**kwargs)

def read_health()->Dict[str,Any]:
    load1,_,_=os.getloadavg(); cpus=os.cpu_count()
    if not cpus or not math.isfinite(load1) or load1<0: raise RuntimeError('CPU_LOAD_UNAVAILABLE')
    mem=None
    for line in Path('/proc/meminfo').read_text().splitlines():
        if line.startswith('MemAvailable:'): mem=int(line.split()[1])*1024; break
    if mem is None: raise RuntimeError('MEMAVAILABLE_UNAVAILABLE')
    return {'load_per_cpu':load1/cpus,'mem_available_bytes':mem}

def check_health(client, output_dir: Path, health_fn: Callable[[],Dict[str,Any]], now_fn=time.monotonic)->Dict[str,Any]:
    h=health_fn(); disk=shutil.disk_usage(output_dir).free
    if not isinstance(h,dict) or isinstance(h.get('load_per_cpu'),bool) or not isinstance(h.get('load_per_cpu'),(int,float)) or not math.isfinite(h['load_per_cpu']) or h['load_per_cpu']<0: raise RuntimeError('HEALTH_LOAD_UNAVAILABLE')
    if isinstance(h.get('mem_available_bytes'),bool) or not isinstance(h.get('mem_available_bytes'),int) or h['mem_available_bytes']<0: raise RuntimeError('HEALTH_MEMORY_UNAVAILABLE')
    if isinstance(disk,bool) or not isinstance(disk,int) or disk<0: raise RuntimeError('HEALTH_DISK_UNAVAILABLE')
    h['staging_free_bytes']=disk
    if h['load_per_cpu']>1.5: raise RuntimeError('HEALTH_LOAD_HIGH')
    if h['mem_available_bytes']<2*1024**3: raise RuntimeError('HEALTH_MEMORY_LOW')
    if disk<5*1024**3: raise RuntimeError('HEALTH_DISK_LOW')
    return h

class RuntimeGuard:
    """Per-request local checks plus a bounded latest-head freshness refresh."""
    def __init__(self, client, output_dir, health_fn=read_health, wall_fn=time.time):
        self.client=client; self.output_dir=output_dir; self.health_fn=health_fn; self.wall_fn=wall_fn
        self.last_head_check=0.0; self.head_timestamp=None; self.in_head_check=False; self.measurements=[]
    def seed_head(self, block):
        if not isinstance(block,dict) or not re.fullmatch(r'0x[0-9a-fA-F]{64}',str(block.get('hash',''))) or not re.fullmatch(r'0x[0-9a-fA-F]+',str(block.get('timestamp',''))): raise RuntimeError('HEAD_MALFORMED')
        self.head_timestamp=int(block['timestamp'],16); self.last_head_check=time.monotonic()
        self._check_head_age()
    def _check_head_age(self):
        if self.head_timestamp is None: raise RuntimeError('HEAD_TIMESTAMP_UNAVAILABLE')
        age=self.wall_fn()-self.head_timestamp
        if age<0 or age>30: raise RuntimeError('HEAD_STALE_GT_30S')
    def __call__(self, method):
        measured=check_health(self.client,self.output_dir,self.health_fn)
        measured['method']=method; self.measurements.append(measured)
        if self.head_timestamp is None or method=='eth_getBlockByNumber':
            return
        if time.monotonic()-self.last_head_check>=30:
            raise RuntimeError('HEAD_REFRESH_REQUIRED')
        self._check_head_age()
    def refresh_if_due(self):
        if self.head_timestamp is None: raise RuntimeError('HEAD_TIMESTAMP_UNAVAILABLE')
        if time.monotonic()-self.last_head_check>=30:
            self.in_head_check=True
            try:
                result=self.client.call_raw('eth_getBlockByNumber',['latest',False])
            finally:
                self.in_head_check=False
            if not result.get('ok') or not isinstance(result.get('result'),dict): raise RuntimeError('HEAD_REFRESH_FAILED')
            if not re.fullmatch(r'0x[0-9a-fA-F]{64}',str(result['result'].get('hash',''))) or not re.fullmatch(r'0x[0-9a-fA-F]+',str(result['result'].get('timestamp',''))): raise RuntimeError('HEAD_REFRESH_MALFORMED')
            self.head_timestamp=int(result['result']['timestamp'],16); self.last_head_check=time.monotonic(); self._check_head_age()
        else:
            self._check_head_age()

class GuardedClient:
    """Refresh head on demand, then let the transport enforce per-request local gates."""
    def __init__(self,client,guard): self.client=client; self.guard=guard
    def __getattr__(self,name): return getattr(self.client,name)
    def call_raw(self,method,params,*args,**kwargs):
        if method!='eth_getBlockByNumber': self.guard.refresh_if_due()
        return self.client.call_raw(method,params,*args,**kwargs)

def tax_result(client, bytecode: str, token: str, recipient: str, kind: str, key: str)->Dict[str,Any]:
    amount=rfs.V2_TAX_PROBE_AMOUNT_DEFAULT
    raw=exec_sim.test_transfer_tax(client,bytecode,token,key,recipient,amount)
    if raw.get('error'): return {'status':'TAX_PROBE_FAILED','sent':None,'received':None,'deficit_bps':None,'error':raw['error']}
    try: sent=int(raw['sent']); received=int(raw['received'])
    except Exception as exc: return {'status':'TAX_PROBE_FAILED','sent':None,'received':None,'deficit_bps':None,'error':'MALFORMED_RESULT:'+str(exc)}
    if sent<=0: return {'status':'TAX_PROBE_FAILED','sent':sent,'received':received,'deficit_bps':None,'error':'SENT_ZERO'}
    return {'status':'OK','sent':sent,'received':received,'deficit_bps':(sent-received)/sent*10000.0}

def trace_token(client, token: str, block_ref: Dict[str,Any])->Dict[str,Any]:
    tx={'to':token.lower(),'data':_balance_data()}
    return client.call_raw('debug_traceCall',[tx,block_ref,TRACE_OPTIONS])

def atomic_json(path:Path,data:Any):
    path.parent.mkdir(parents=True,exist_ok=True); tmp=path.with_name(path.name+'.tmp')
    if path.exists() or tmp.exists(): raise FileExistsError('refusing overwrite: '+str(path))
    with tmp.open('x',encoding='utf-8') as f: json.dump(data,f,sort_keys=True,indent=2); f.write('\n'); f.flush(); os.fsync(f.fileno())
    os.replace(tmp,path)

def prepare_cache(source:Path,expected_old:int=EXPECTED_SOURCE_CACHE_KEY_COUNT)->Dict[str,Any]:
    with source.open(encoding='utf-8') as f: raw=json.load(f)
    if not isinstance(raw,dict) or not isinstance(raw.get('slots'),dict) or not isinstance(raw.get('tax_results'),dict): raise ValueError('invalid source cache')
    if len(raw['tax_results'])!=expected_old: raise ValueError(f'expected {expected_old} existing OK keys, got {len(raw["tax_results"])}')
    if any(not isinstance(row,dict) or row.get('status')!='OK' or not row.get('probed_at_utc') for row in raw['tax_results'].values()): raise ValueError('source cache contains non-OK/missing-timestamp tax result')
    return copy.deepcopy(raw)

def validate_failed_input(failed:Dict[str,Any])->None:
    if not isinstance(failed,dict) or len(failed)!=85: raise ValueError('expected the exact 85-record T004 failure detail input')
    statuses={}; tokens={}; tax_tokens={}; zero_rows=0
    for key,row in failed.items():
        if not isinstance(row,dict) or row.get('key')!=key: raise ValueError('failure key record mismatch')
        token=str(row.get('tok_base','')).lower(); kind=row.get('recipient_kind'); recipient=str(row.get('recipient','')).lower()
        if not re.fullmatch(r'0x[0-9a-f]{40}',token) or not re.fullmatch(r'0x[0-9a-f]{40}',recipient) or kind not in ('V2_PAIR','V3_POOL','V4_POOLMANAGER'): raise ValueError('malformed T004 failure key')
        status=row.get('outcome',{}).get('status'); statuses[status]=statuses.get(status,0)+1; tokens.setdefault(token,[]).append(status)
        if status=='TAX_PROBE_FAILED': tax_tokens.setdefault(token,0); tax_tokens[token]+=1
        if token==ZERO: zero_rows+=1
    if statuses!={'SLOT_PROBE_FAILED':82,'TAX_PROBE_FAILED':3} or len(tokens)!=48 or len(tax_tokens)!=1 or next(iter(tax_tokens.values()))!=3 or zero_rows!=1: raise ValueError('T004 failure set does not match audited 82 SLOT / 3 TAX / 48 token shape')

def validate_output_path(output_dir:Path,dry_run:bool)->None:
    if not dry_run and output_dir.resolve()!=PRODUCTION_OUTPUT_DIR.resolve():
        raise SystemExit('output path must be the fixed 20261008c staging directory')

def run_round(client,cache:Dict[str,Any],failed:Dict[str,Any],bytecode:str,block_ref:Dict[str,Any],health_fn,output_dir:Path,stop_after=500)->Dict[str,Any]:
    original=copy.deepcopy(cache); token_rows={}; skipped_existing=0
    for key,row in failed.items():
        status=row.get('outcome',{}).get('status'); token=row.get('tok_base','').lower()
        if status not in ('SLOT_PROBE_FAILED','TAX_PROBE_FAILED') or token==ZERO: continue
        if key in original['tax_results']:
            skipped_existing+=1; continue
        token_rows.setdefault(token,[]).append(row)
    evidence=[]; inserted=0; stop=None; traced=0
    for token,rows in sorted(token_rows.items()):
        try:
            check_health(client,output_dir,health_fn)
            tr=trace_token(client,token,block_ref); traced+=1
            if not tr.get('ok'):
                evidence.append({'token':token,'trace_status':'RPC_ERROR','trace_block_hash':block_ref.get('blockHash'),'error':tr.get('error')})
                if client.transport_failures: stop='RPC_TRANSPORT_FAILURE'; break
                continue
            parsed=extract_sloads(tr.get('result'),token)
            rowev={'token':token,'trace_block_hash':block_ref.get('blockHash'),'trace_status':parsed['status'],'reason':parsed.get('reason'),'candidate_evidence':parsed.get('candidate_records',[]),'external_sloads':parsed.get('external',[]),'candidate_checks':[]}
            if 'invalid_stackword' in parsed: rowev['invalid_stackword']=parsed['invalid_stackword']
            if parsed['status']!='OK':
                evidence.append(rowev); continue
            chosen=None
            for candidate in parsed.get('candidates',[])[:MAX_CANDIDATES]:
                check_health(client,output_dir,health_fn)
                verdict=validate_candidate(client,token,candidate,block_ref)
                rowev['candidate_checks'].append({'raw_sload_key':candidate,**verdict})
                if verdict['ok']: chosen=candidate; break
                if client.transport_failures:
                    rowev['trace_status']='STOPPED'; rowev['reason']='RPC_TRANSPORT_FAILURE'
                    evidence.append(rowev); stop='RPC_TRANSPORT_FAILURE'; break
            if stop: break
            if not chosen:
                evidence.append(rowev); continue
            for failed_row in rows:
                recipient=failed_row['recipient'].lower(); kind=failed_row['recipient_kind']
                if failed_row['key'] in original['tax_results']:
                    rowev.setdefault('skipped_old_ok_keys',[]).append(failed_row['key']); continue
                if kind not in ('V2_PAIR','V3_POOL','V4_POOLMANAGER'):
                    rowev.setdefault('tax_results',[]).append({'key':failed_row['key'],'error':'UNSUPPORTED_RECIPIENT_KIND'}); continue
                if kind=='V4_POOLMANAGER' and recipient!=rfs.V4_POOL_MANAGER_ADDRESS.lower():
                    rowev.setdefault('tax_results',[]).append({'key':failed_row['key'],'error':'V4_RECIPIENT_MISMATCH'}); continue
                if kind=='V2_PAIR': rv=rfs.V2_TAX_PROBE_RULE_VERSION
                else: rv=rfs.TAXV34_PROBE_RULE_VERSION
                check_health(client,output_dir,health_fn)
                outcome=tax_result(PinnedClient(client,block_ref),bytecode,token,recipient,kind,chosen)
                rowev.setdefault('tax_results',[]).append({'key':failed_row['key'],'outcome':outcome})
                if outcome['status']=='OK':
                    cache_mod.put_tax_result(cache,token,kind,recipient,rv,outcome); inserted+=1
            evidence.append(rowev)
        except (BudgetExceeded,ProbeInterrupted,RuntimeError, OSError) as exc:
            stop=type(exc).__name__+':'+str(exc); evidence.append({'token':token,'trace_status':'STOPPED','error':stop}); break
        if client.attempts_count>=stop_after: stop='HARD_CAP'; break
    if cache['slots']!=original['slots']: raise AssertionError('trace runner modified legacy slots')
    for k,v in original['tax_results'].items():
        if cache['tax_results'].get(k)!=v: raise AssertionError('trace runner changed old tax result '+k)
    return {'status':'PARTIAL' if stop else 'COMPLETE_WITH_FAILURES','stop_reason':stop,'tokens':len(token_rows),'traced':traced,'new_ok':inserted,'skipped_existing_ok_keys':skipped_existing,'attempts':client.attempts_count,'evidence':evidence}

def main(argv=None)->int:
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--rpc-url',default='http://127.0.0.1:8547'); p.add_argument('--source-cache',required=True); p.add_argument('--failed-keys',required=True); p.add_argument('--bytecode-dir',required=True); p.add_argument('--output-dir',default=str(PRODUCTION_OUTPUT_DIR)); p.add_argument('--pause-marker',default='/data/census_work/P4_WINDOW'); p.add_argument('--cap',type=int,default=500); p.add_argument('--timeout',type=float,default=15); p.add_argument('--deadline-seconds',type=float,default=1800); p.add_argument('--rate-limit',type=float); p.add_argument('--dry-run',action='store_true')
    a=p.parse_args(argv)
    out=Path(a.output_dir)
    validate_output_path(out,a.dry_run)
    if not a.dry_run and a.pause_marker!='/data/census_work/P4_WINDOW': raise SystemExit('--pause-marker is fixed to /data/census_work/P4_WINDOW')
    if not a.dry_run and a.rpc_url not in ('http://127.0.0.1:8547','http://localhost:8547','http://[::1]:8547'): raise SystemExit('production RPC endpoint must be literal loopback port 8547')
    if a.cap<1 or a.cap>500: raise SystemExit('--cap must be 1..500')
    if not math.isfinite(a.deadline_seconds) or a.deadline_seconds<=0: raise SystemExit('--deadline-seconds must be positive and finite')
    if not a.dry_run and (out.exists() or not out.parent.is_dir()): raise SystemExit('output must be a new staging directory')
    client=NodeReadOnlyRpcClient(a.rpc_url,rate_limit=a.rate_limit,pause_marker_path=a.pause_marker,cap=a.cap,timeout=a.timeout,deadline_monotonic=time.monotonic()+a.deadline_seconds)
    if a.dry_run:
        print(json.dumps({'status':'DRY_RUN_ONLY','endpoint':a.rpc_url,'rate_limit':a.rate_limit,'cap':a.cap,'attempts':0})); return 0
    source_path=Path(a.source_cache)
    source_hash=hashlib.sha256(source_path.read_bytes()).hexdigest()
    if source_hash!=EXPECTED_SOURCE_CACHE_SHA256: raise SystemExit('accepted 20261008b source cache hash mismatch')
    cache=prepare_cache(source_path); failure_path=Path(a.failed_keys)
    if hashlib.sha256(failure_path.read_bytes()).hexdigest()!=EXPECTED_FAILED_KEYS_SHA256: raise SystemExit('T004 failed-key input hash mismatch')
    failed=json.loads(failure_path.read_text()); validate_failed_input(failed); bpath=Path(a.bytecode_dir)/'ExecSimArb.bin-runtime.hex'
    if hashlib.sha256(bpath.read_bytes()).hexdigest()!=EXPECTED_BYTECODE_SHA256: raise SystemExit('ExecSimArb bytecode hash mismatch against T004 manifest')
    bytecode=bpath.read_text().strip(); bytecode=bytecode if bytecode.startswith('0x') else '0x'+bytecode
    out.mkdir(parents=True,exist_ok=False)
    guard=RuntimeGuard(client,out); client._pre_send_check=guard
    try:
        chain=client.call_raw('eth_chainId',[])
        if not chain.get('ok') or int(chain['result'],16)!=4663: raise RuntimeError('CHAIN_ID_MISMATCH')
        head=client.call_raw('eth_getBlockByNumber',['latest',False])
        if not head.get('ok') or not isinstance(head.get('result'),dict): raise RuntimeError('HEAD_UNAVAILABLE')
        block=head['result']; block_ref={'blockHash':block['hash'],'requireCanonical':True}; guard.seed_head(block)
    except Exception as exc:
        stop={'status':'STOPPED_PRECHECK','stop_reason':type(exc).__name__+':'+str(exc),'attempts':client.attempts_count,'health_observations':guard.measurements,'base_cache_sha256':source_hash}
        atomic_json(out/'rh_tax_probe_cache.engine.20261008c.json',cache)
        stop['new_cache_sha256']=hashlib.sha256((out/'rh_tax_probe_cache.engine.20261008c.json').read_bytes()).hexdigest(); stop['new_cache_key_count']=len(cache['tax_results'])
        atomic_json(out/'checkpoint.json',stop); atomic_json(out/'probelog.json',stop)
        print(json.dumps(stop,sort_keys=True)); return 2
    summary=run_round(GuardedClient(client,guard),cache,failed,bytecode,block_ref,read_health,out,a.cap)
    summary['health_observations']=guard.measurements
    summary['base_cache_sha256']=source_hash
    summary['failed_keys_sha256']=hashlib.sha256(Path(a.failed_keys).read_bytes()).hexdigest()
    summary['exec_sim_bytecode_sha256']=hashlib.sha256(bpath.read_bytes()).hexdigest()
    atomic_json(out/'rh_tax_probe_cache.engine.20261008c.json',cache)
    summary['new_cache_sha256']=hashlib.sha256((out/'rh_tax_probe_cache.engine.20261008c.json').read_bytes()).hexdigest()
    summary['new_cache_key_count']=len(cache['tax_results'])
    now=datetime.now(timezone.utc); ttl=cache_mod.DEFAULT_TAX_RESULT_TTL_SECONDS; ages=[]; expired=0
    for rec in cache['tax_results'].values():
        try:
            dt=datetime.fromisoformat(rec['probed_at_utc'].replace('Z','+00:00'))
            if dt.tzinfo is None: raise ValueError('naive timestamp')
            age=max(0.0,(now-dt).total_seconds()); ages.append(age); expired+=age>ttl
        except Exception: expired+=1
    summary['cache_ttl_seconds']=ttl; summary['cache_expired_key_count']=expired
    summary['cache_oldest_age_seconds']=round(max(ages),3) if ages else None
    summary['cache_newest_age_seconds']=round(min(ages),3) if ages else None
    atomic_json(out/'checkpoint.json',{'base_cache_sha256':source_hash,'summary':{k:v for k,v in summary.items() if k!='evidence'}})
    atomic_json(out/'probelog.json',summary)
    print(json.dumps({k:v for k,v in summary.items() if k!='evidence'},sort_keys=True)); return 0
if __name__=='__main__': raise SystemExit(main())
