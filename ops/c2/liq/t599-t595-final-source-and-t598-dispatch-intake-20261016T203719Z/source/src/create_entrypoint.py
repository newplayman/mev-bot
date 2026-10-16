#!/usr/bin/env python3
"""Frozen R2 CREATE coordinator with snapshot-bound native wei ledger bootstrap."""
from __future__ import annotations
import argparse, fcntl, hashlib, json, os, re, stat, subprocess, sys, time, urllib.error, urllib.request, uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable
import native_wei as nw
import r2_sender as rs
import head_gate as hg

RPC_URL='http://172.31.20.134:8547'; OFFICIAL_URL='https://rpc.mainnet.chain.robinhood.com'; USER_AGENT='rh-c2-create-bootstrap-r2/1.0'
R2_SENDER_FILE_SHA=nw.SENDER_SHA
AUTHOR_UUID='01a13b70-334d-7e31-b459-41195823c178'
PACKAGE_FILES=('create_entrypoint.py','native_wei.py','native_ledger_rebuild.py','r2_sender.py','head_gate.py','runtime-config.json')
R2_SOURCE_FILE_SHA=nw.SOURCE_SHA
R2_RUNTIME_SHA=nw.RUNTIME_SHA
R2_INITCODE_SHA=nw.INITCODE_SHA
PM='0x8366a39CC670B4001A1121B8F6A443A643e40951'; PM_SHA='6eb21c69298b064e37fcf8089a941ae096fe08c0f179b2d399567aef1b10585b'; PM_BYTES=24009
TRUSTED_ROOT_SHA256='908a87c7f914ad22c2e7f229a1ecbdf872affd444ccdbeb8707354caba655130'
CREATE_CAP=nw.CREATE_CAP;DAY_CAP=nw.DAY_CAP;ENVELOPE_CAP=nw.ENVELOPE_CAP;NATIVE_FLOOR=nw.NATIVE_FLOOR

class RunBlocked(Exception):pass

def hash_file(p:Path)->str:return hashlib.sha256(p.read_bytes()).hexdigest()
def exclusive_write(p:Path,data:bytes,mode=0o600)->None:
 fd=os.open(p,os.O_WRONLY|os.O_CREAT|os.O_EXCL|getattr(os,'O_NOFOLLOW',0),mode)
 with os.fdopen(fd,'wb') as f:f.write(data);f.flush();os.fsync(f.fileno())
def append_jsonl(p:Path,obj:dict)->None:
 data=nw.canonical_json(obj)+b'\n';fd=os.open(p,os.O_WRONLY|os.O_CREAT|os.O_APPEND|getattr(os,'O_NOFOLLOW',0),0o600)
 with os.fdopen(fd,'ab') as f:f.write(data);f.flush();os.fsync(f.fileno())
def unique_dir(parent:Path,label:str)->Path:
 p=parent/(label+'-'+uuid.uuid4().hex);p.mkdir(parents=True,exist_ok=False);return p

class EvidenceRpc:
 """One-route, one-attempt RPC client. Each call gets raw request/response in a unique scope."""
 def __init__(self,root:Path,*,scope:str,limit:int=48,interval:float=1.0,post:Callable|None=None):
  self.root=unique_dir(root,scope);self.limit=limit;self.interval=interval;self.post=post;self.n=0;self.calls=0;self.last=0.0;self.rows=[];self.require_fresh_cooldown=False
 def call(self,method:str,params:list)->Any:
  if method=='eth_sendRawTransaction':raise RunBlocked('READ_ONLY_RPC_FORBIDS_SEND_RAW')
  if self.calls>=self.limit:raise RunBlocked('RPC_BUDGET_EXHAUSTED')
  self.calls+=1;self.n+=1;i=self.n;body=json.dumps({'jsonrpc':'2.0','id':i,'method':method,'params':params},separators=(',',':')).encode();stem=f'{i:02d}-{uuid.uuid4().hex}'
  started_reg=time.time_ns();exclusive_write(self.root/(stem+'-request.json'),body);exclusive_write(self.root/(stem+'-registration.json'),nw.canonical_json({'attempt':i,'registered_unix_ns':started_reg,'request_sha256':hashlib.sha256(body).hexdigest()}))
  if self.last:time.sleep(max(0,self.interval-(time.monotonic()-self.last)))
  self.last=time.monotonic();started=time.time_ns();headers={'Content-Type':'application/json','User-Agent':USER_AGENT}
  try:
   if self.post:status,response=self.post(RPC_URL,body,headers)
   else:
    req=urllib.request.Request(RPC_URL,data=body,headers=headers,method='POST')
    with urllib.request.urlopen(req,timeout=8) as r:status=r.status;response=r.read(2*1024*1024+1)
  except urllib.error.HTTPError as e:
   response=e.read(2*1024*1024+1);status=e.code;self._save_response(stem,status,started,response)
   raise RunBlocked(f'HTTP_{status}_NO_RETRY') from None
  except Exception as e:
   exclusive_write(self.root/(stem+'-transport.json'),nw.canonical_json({'error_type':type(e).__name__,'utc_ns':time.time_ns()}));raise RunBlocked('RPC_TRANSPORT_UNKNOWN_NO_RETRY') from None
  self._save_response(stem,status,started,response)
  if status!=200 or len(response)>2*1024*1024:raise RunBlocked('RPC_HTTP_OR_SIZE_UNKNOWN_NO_RETRY')
  try:d=json.loads(response)
  except Exception:raise RunBlocked('RPC_JSON_INVALID_NO_RETRY') from None
  if d.get('id')!=i or d.get('error') is not None or 'result' not in d:raise RunBlocked('RPC_ID_OR_JSONRPC_ERROR_NO_RETRY')
  self.rows.append({'method':method,'request_sha256':hashlib.sha256(body).hexdigest(),'response_sha256':hashlib.sha256(response).hexdigest(),'start_ns':started,'end_ns':time.time_ns()})
  return d['result']
 def fresh_snapshot(self,*,initcode:bytes|None=None)->dict:
  """Six individual logical reads bracketed by the same explicit header N/hash.
  The timer starts before the first header request and ends after final validation.
  """
  if self.require_fresh_cooldown:time.sleep(3.0)
  began=time.time_ns()
  first=self.call('eth_getBlockByNumber',['latest',False])
  if not isinstance(first,dict) or not first.get('hash') or not first.get('number') or not first.get('baseFeePerGas'):
   raise RunBlocked('FRESH_HEADER_UNKNOWN')
  number=first['number'];block_hash=first['hash'];base_fee=nw.parse_hex(first['baseFeePerGas'])
  latest=self.call('eth_getTransactionCount',[nw.EOA,number])
  pending=self.call('eth_getTransactionCount',[nw.EOA,'pending'])
  balance=self.call('eth_getBalance',[nw.EOA,number])
  if initcode is None:initcode=Path(__file__).with_name('initcode.bin').read_bytes()
  estimate=self.call('eth_estimateGas',[{'from':nw.EOA,'value':'0x0','data':'0x'+initcode.hex()},number])
  final=self.call('eth_getBlockByNumber',['latest',False])
  if final.get('number')!=number or final.get('hash')!=block_hash or final.get('baseFeePerGas')!=first.get('baseFeePerGas'):
   raise RunBlocked('FRESH_HEADER_CHANGED_OR_HASH_UNKNOWN')
  vals={'nonce_latest':nw.parse_hex(latest),'nonce_pending':nw.parse_hex(pending),'balance_wei':nw.parse_hex(balance),'estimate_gas':nw.parse_hex(estimate)}
  if vals['nonce_latest']!=vals['nonce_pending']:raise RunBlocked('FRESH_PENDING_NOT_ATOMIC_OR_NONCE_MISMATCH')
  gas=(vals['estimate_gas']*13+9)//10;cap=gas*base_fee*3
  if cap>CREATE_CAP or vals['balance_wei']-cap<NATIVE_FLOOR:raise RunBlocked('FRESH_WEI_CAP_OR_FLOOR')
  ended=time.time_ns();elapsed=ended-began
  return {'block_number':nw.parse_hex(number),'block_hash':block_hash,'base_fee_wei':base_fee,**vals,'gas_limit':gas,'max_fee_per_gas':base_fee*3,'cost_cap_wei':cap,'sampled_start_ns':began,'sampled_end_ns':ended,'span_ns':elapsed,'logical_rpc_count':self.calls,'cooldown_required_seconds':3,'pending_is_independent_non_atomic':True}
 def _save_response(self,stem,status,started,body):
  exclusive_write(self.root/(stem+'-response.json'),body)
  exclusive_write(self.root/(stem+'-http.json'),nw.canonical_json({'status':status,'start_unix_ns':started,'end_unix_ns':time.time_ns(),'bytes':len(body),'sha256':hashlib.sha256(body).hexdigest()}))
 def _child(self,label:str,limit:int,*,interval:float|None=None)->'EvidenceRpc':
  child=EvidenceRpc(self.root,scope=label,limit=limit,interval=self.interval if interval is None else interval,post=self.post);return child
 def fresh_scope(self,limit:int=6)->'EvidenceRpc':
  child=self._child('sign-fresh',limit,interval=0.0);child.require_fresh_cooldown=True;return child
 def latest_scope(self,limit:int=8)->'EvidenceRpc':
  return self._child('latest-pre-sign',min(limit,8),interval=0.0)
 def receipt_scope(self,limit:int=600)->'EvidenceRpc':return self._child('receipt-closeout',limit)
 def settlement_scope(self,limit:int=7)->'EvidenceRpc':return self._child('settlement',limit)

class StopUnion:
 def __init__(self,paths=nw.STOP_SENTINELS):self.paths=tuple(paths)
 def inspect(self)->dict:
  found=[];absent=[];unknown=[]
  for p in self.paths:
   try:p.lstat();found.append(str(p))
   except FileNotFoundError:absent.append(str(p))
   except OSError as e:unknown.append({'path':str(p),'error':type(e).__name__})
  if found:return {'state':'STOP','found':found,'absent':absent,'unknown':unknown}
  if unknown:return {'state':'UNKNOWN','found':found,'absent':absent,'unknown':unknown}
  return {'state':'CLEAR','found':[],'absent':absent,'unknown':[]}

# This location is supplied by the running candidate, never by a review document.
REVIEW_REPOSITORY=Path(__file__).resolve().parent

def verify_review_provenance(path:Path,review:dict,provenance:dict,*,author:str)->dict:
 """Verify committed review bytes and matching dispatch/output evidence."""
 commit=provenance.get('art_git_commit');relative=provenance.get('art_review_path')
 if not isinstance(commit,str) or not re.fullmatch(r'[0-9a-f]{40}|[0-9a-f]{64}',commit):raise RunBlocked('REVIEW_ART_COMMIT_INVALID')
 if not isinstance(relative,str) or not relative or Path(relative).is_absolute() or '..' in Path(relative).parts or ':' in relative:raise RunBlocked('REVIEW_ART_PATH_INVALID')
 reviewer=review.get('reviewer_uuid')
 if not isinstance(reviewer,str) or not reviewer or reviewer==author:raise RunBlocked('REVIEWER_NOT_INDEPENDENT')
 env={k:v for k,v in os.environ.items() if not k.startswith('GIT_')}
 def git(*args):return subprocess.run(['git','-C',str(REVIEW_REPOSITORY),*args],check=True,stdout=subprocess.PIPE,stderr=subprocess.PIPE,env=env,timeout=5).stdout
 try:
  repo=Path(git('rev-parse','--show-toplevel').decode().strip()).resolve(strict=True)
  if not REVIEW_REPOSITORY.resolve().is_relative_to(repo):raise RunBlocked('REVIEW_REPOSITORY_NOT_TRUSTED')
  if git('cat-file','-t',commit).strip()!=b'commit':raise RunBlocked('REVIEW_ART_NOT_A_COMMIT')
  committed=git('cat-file','blob',commit+':'+relative)
 except (OSError,ValueError,subprocess.SubprocessError):raise RunBlocked('REVIEW_ART_COMMIT_UNAVAILABLE') from None
 actual=hash_file(path)
 if hashlib.sha256(committed).hexdigest()!=actual:raise RunBlocked('REVIEW_ART_COMMITTED_SHA_MISMATCH')
 pid=review.get('executor_pid');output=review.get('executor_output_path')
 if type(pid) is not int or pid<=0:raise RunBlocked('REVIEW_EXECUTOR_PID_INVALID')
 if review.get('author_uuid')!=author:raise RunBlocked('REVIEW_AUTHOR_IDENTITY_MISMATCH')
 try:
  dispatch_ref=review.get('executor_dispatch_path')
  if not isinstance(dispatch_ref,str) or not dispatch_ref:raise ValueError()
  dispatch_path=(path.parent/dispatch_ref).resolve(strict=True)
  dispatch_sha=hash_file(dispatch_path);dispatch=json.loads(dispatch_path.read_text())
 except (OSError,ValueError,TypeError):raise RunBlocked('REVIEW_EXECUTOR_DISPATCH_UNAVAILABLE') from None
 if review.get('executor_dispatch_sha256')!=dispatch_sha:raise RunBlocked('REVIEW_EXECUTOR_DISPATCH_SHA_MISMATCH')
 if type(dispatch.get('executor_pid')) is not int or any(dispatch.get(k)!=review.get(k) for k in ('executor_pid','author_uuid','reviewer_uuid','executor_output_path','executor_output_sha256')):raise RunBlocked('REVIEW_EXECUTOR_DISPATCH_METADATA_MISMATCH')
 try:
  if not isinstance(output,str) or not output:raise ValueError()
  raw=(path.parent/output).resolve(strict=True)
  if not raw.is_file() or raw.stat().st_size==0:raise ValueError()
  raw_sha=hash_file(raw)
 except (OSError,ValueError):raise RunBlocked('REVIEW_EXECUTOR_OUTPUT_UNAVAILABLE') from None
 if review.get('executor_output_sha256')!=raw_sha:raise RunBlocked('REVIEW_EXECUTOR_OUTPUT_SHA_MISMATCH')
 return {'art_git_commit':commit,'art_review_path':relative,'review_sha256':actual,'reviewer_uuid':reviewer,'author_uuid':author,'executor_pid':pid,'executor_dispatch_path':str(dispatch_path),'executor_dispatch_sha256':dispatch_sha,'executor_output_path':str(raw),'executor_output_sha256':raw_sha}

def write_pre_sign_proof(out:Path,*,stage:str,current:dict,rules:dict,review:dict,rpc:Any)->dict:
 # Write and fsync before constructing/loading a signer. A failed write is a stop.
 sources={name:hash_file(Path(__file__).with_name(name)) for name in ('early_smoke.py','create_entrypoint.py')}
 rpc_root=getattr(rpc,'out',getattr(rpc,'root',None));raw=[]
 if rpc_root is not None:
  for p in sorted(Path(rpc_root).rglob('*.json')):
   if p.is_file():raw.append({'path':str(p),'sha256':hash_file(p)})
 payload={'schema':'rh-pre-sign-proof/v1','stage':stage,'recorded_utc_ns':time.time_ns(),'candidate_source_sha256':sources,'current':current,'rules':rules,'review':review,'raw_rpc_evidence':raw,'sign':False,'send':False}
 target=out/('pre-sign-proof-'+uuid.uuid4().hex+'.json');exclusive_write(target,nw.canonical_json(payload)+b'\n')
 return {'path':str(target),'sha256':hash_file(target)}

class ProductionQualification:
 ROLES=('independent_review','level1_review')
 def __init__(self,manifest:Path|None,*,current_sender_sha:str,package:dict|None=None,trusted_root_sha256:str|None=None):self.manifest=manifest;self.current_sender_sha=current_sender_sha;self.package=package or {};self.trusted_root_sha256=trusted_root_sha256
 def check(self,stage:str)->dict:
  if self.manifest is None or not self.manifest.is_file():return {'state':'BLOCKED','reasons':['ACCEPTED_REVIEW_MANIFEST_MISSING']}
  try:m=json.loads(self.manifest.read_text())
  except Exception:return {'state':'BLOCKED','reasons':['REVIEW_MANIFEST_INVALID']}
  reasons=[];binding={'stage':stage,'r2_sha256':nw.R2_SHA,'sender_sha256':self.current_sender_sha,'r2_sender_sha256':R2_SENDER_FILE_SHA,**self.package}
  for k,v in binding.items():
   if m.get(k)!=v:reasons.append('REVIEW_BINDING_MISMATCH:'+k)
  artifacts=m.get('artifacts');seen={};reviewers={}
  if not isinstance(artifacts,list):return {'state':'BLOCKED','reasons':reasons+['REVIEW_ARTIFACTS_MISSING']}
  for a in artifacts:
   role=a.get('role') if isinstance(a,dict) else None
   try:
    path=(self.manifest.parent/a['path']).resolve(strict=True);actual=hash_file(path);review=json.loads(path.read_text())
    if actual!=a.get('sha256'):reasons.append('REVIEW_FILE_SHA_MISMATCH:'+str(role))
    for k,v in binding.items():
     if a.get(k)!=v or review.get(k)!=v:reasons.append('REVIEW_CONTENT_BINDING_MISMATCH:'+str(role)+':'+k)
    reviewer=a.get('reviewer_uuid')
    if role in self.ROLES:
     if not reviewer or reviewer==AUTHOR_UUID or review.get('reviewer_uuid')!=reviewer:reasons.append('REVIEWER_NOT_INDEPENDENT:'+str(role))
     try:a['verified_provenance']=verify_review_provenance(path,review,a,author=AUTHOR_UUID)
     except RunBlocked as exc:reasons.append(str(exc)+':'+str(role))
     reviewers[role]=reviewer
    if a.get('verdict')!='ACCEPT' or review.get('verdict')!='ACCEPT':reasons.append('REVIEW_VERDICT_NOT_ACCEPT:'+str(role))
    seen[role]=True
   except Exception:reasons.append('REVIEW_FILE_MISSING:'+str(role))
  for role in self.ROLES:
   if role not in seen:reasons.append('REVIEW_ROLE_MISSING:'+role)
  if all(role in reviewers for role in self.ROLES) and reviewers['independent_review']==reviewers['level1_review']:reasons.append('REVIEW_ROLES_NOT_DISTINCT')
  chain=m.get('existing_stage_chain')
  if not isinstance(chain,list) or not chain or any(not isinstance(x,dict) or x.get('verdict')!='ACCEPT' or x.get('verified') is not True for x in chain):reasons.append('EXISTING_STAGE_CHAIN_NOT_VERIFIED')
  # A bundle cannot assert its own trust. Verification roots must be supplied by the already accepted upstream chain.
  if not self.trusted_root_sha256:reasons.append('TRUST_ROOT_NOT_CONFIGURED')
  elif m.get('root_verifier_sha256')!=self.trusted_root_sha256:reasons.append('TRUST_ROOT_MISMATCH')
  chain_file=m.get('qualification_chain_file');chain_sha=m.get('qualification_chain_sha256')
  try:
   cp=(self.manifest.parent/chain_file).resolve(strict=True)
   if hash_file(cp)!=chain_sha:reasons.append('QUALIFICATION_CHAIN_SHA_MISMATCH')
  except Exception:reasons.append('QUALIFICATION_CHAIN_FILE_MISSING')
  return {'state':'ACCEPT' if not reasons else 'BLOCKED','reasons':reasons,'provenance':[a['verified_provenance'] for a in artifacts if isinstance(a,dict) and 'verified_provenance' in a]}

class FrozenBundle:
 def __init__(self,source:Path,runtime:Path,initcode:Path,r2_sender:Path,*,entrypoint:Path|None=None,native:Path|None=None,config:Path|None=None):
  self.source=source;self.runtime=runtime;self.initcode=initcode;self.r2_sender=r2_sender;self.entrypoint=entrypoint or Path(__file__);self.native=native or Path(nw.__file__);self.config=config or Path(__file__).with_name('runtime-config.json')
 def verify(self)->dict:
  head_policy=Path(hg.__file__).resolve();paths={'source':self.source,'runtime':self.runtime,'initcode':self.initcode,'r2_sender':self.r2_sender,'entrypoint':self.entrypoint,'native_wei':self.native,'ledger_rebuild':self.native.with_name(nw.REBUILD_PROGRAM),'head_gate_policy':head_policy}
  actual={k+'_sha256':hash_file(v) for k,v in paths.items()};actual['initcode_bytes']=self.initcode.stat().st_size
  expected={'source_sha256':R2_SOURCE_FILE_SHA,'runtime_sha256':R2_RUNTIME_SHA,'initcode_sha256':R2_INITCODE_SHA,'r2_sender_sha256':R2_SENDER_FILE_SHA,'initcode_bytes':14533}
  if any(actual.get(k)!=v for k,v in expected.items()):raise RunBlocked('FROZEN_BUNDLE_SHA_OR_SIZE_MISMATCH')
  if Path(nw.__file__).resolve()!=self.native.resolve() or Path(rs.__file__).resolve()!=self.r2_sender.resolve() or Path(__file__).resolve()!=self.entrypoint.resolve() or head_policy!=self.entrypoint.with_name('head_gate.py').resolve():raise RunBlocked('RUNTIME_MODULE_PATH_MISMATCH')
  try:cfg=json.loads(self.config.read_text())
  except Exception:raise RunBlocked('RUNTIME_CONFIG_INVALID') from None
  if cfg.get('files')!={k:actual[k+'_sha256'] for k in ('entrypoint','native_wei','ledger_rebuild','r2_sender','source','runtime','initcode','head_gate_policy')} or cfg.get('chain_id')!=nw.CHAIN_ID or cfg.get('eoa', '').lower()!=nw.EOA.lower() or cfg.get('r2_authorization_sha256')!=nw.R2_SHA or cfg.get('window_start_utc')!=nw.WINDOW_START or cfg.get('window_end_utc')!=nw.WINDOW_END or cfg.get('head_policy')!={'create':'latest_pre_sign','arb':'strict_prepared_snapshot'}:raise RunBlocked('RUNTIME_CONFIG_BINDING_MISMATCH')
  config_sha=hash_file(self.config);actual['runtime_config_sha256']=config_sha
  return actual
@dataclass
class FreshState:
 chain_id:int; syncing:Any; block_number:int; block_hash:str; base_fee_wei:int; nonce_latest:int; nonce_pending:int; balance_wei:int; sampled_start_ns:int; sampled_end_ns:int

def read_preflight(rpc:EvidenceRpc)->dict:
 start=time.time_ns();chain=nw.parse_hex(rpc.call('eth_chainId',[]));sync=rpc.call('eth_syncing',[]);block=rpc.call('eth_getBlockByNumber',['latest',False]);latest=nw.parse_hex(rpc.call('eth_getTransactionCount',[nw.EOA,'latest']));pending=nw.parse_hex(rpc.call('eth_getTransactionCount',[nw.EOA,'pending']));balance=nw.parse_hex(rpc.call('eth_getBalance',[nw.EOA,'latest']));pm=bytes.fromhex(rpc.call('eth_getCode',[PM,'latest'])[2:]);estimate=nw.parse_hex(rpc.call('eth_estimateGas',[{'from':nw.EOA,'value':'0x0','data':'0x'+Path(__file__).with_name('initcode.bin').read_bytes().hex()}]));end=time.time_ns()
 fee=nw.parse_hex(block.get('baseFeePerGas'));gas=(estimate*13+9)//10;maxfee=fee*3;cost=gas*maxfee
 checks={'chain_id':chain==nw.CHAIN_ID,'sync_clear':sync is False,'nonce_latest_pending':latest==pending,'pm_code_binding':len(pm)==PM_BYTES and hashlib.sha256(pm).hexdigest()==PM_SHA,'estimate_positive':estimate>0,'create_cap':cost<=CREATE_CAP,'native_floor':balance-cost>=NATIVE_FLOOR}
 return {'fresh':FreshState(chain,sync,nw.parse_hex(block['number']),block['hash'],fee,latest,pending,balance,start,end),'estimate_gas':estimate,'gas_limit':gas,'max_fee_per_gas':maxfee,'cost_cap_wei':cost,'pm_sha256':hashlib.sha256(pm).hexdigest(),'pm_code_bytes':len(pm),'checks':checks,'rpc_count':rpc.n,'quote_is_sign_fresh':False}

def build_create_tx(state:dict,initcode:bytes)->dict:
 if hashlib.sha256(initcode).hexdigest()!=R2_INITCODE_SHA or len(initcode)!=14533:raise RunBlocked('INITCODE_SHA_MISMATCH')
 c=state['checks']
 if not all(c.values()):raise RunBlocked('CREATE_DATA_GATES_NOT_PASS')
 tx={'chainId':nw.CHAIN_ID,'nonce':state['fresh'].nonce_latest,'from':nw.EOA,'value':0,'data':'0x'+initcode.hex(),'gas':state['gas_limit'],'maxFeePerGas':state['max_fee_per_gas'],'maxPriorityFeePerGas':0}
 if 'to' in tx:raise RunBlocked('CREATE_TO_MUST_BE_ABSENT')
 return tx

class R2FileSigner:
 """Constructed only after auth, bundle, wallet lock, fresh checks, ledger reserve."""
 def __init__(self,path:Path):
  fd=None
  try:
   fd=os.open(path,os.O_RDONLY|getattr(os,'O_NOFOLLOW',0));st=os.fstat(fd)
   if not stat.S_ISREG(st.st_mode) or stat.S_IMODE(st.st_mode)!=0o600:raise RunBlocked('SIGNER_FILE_MODE_NOT_0600')
   with os.fdopen(fd,'rb',closefd=False) as f:key=f.read(256).decode().strip()
   if len(key)>130:raise RunBlocked('SIGNER_FILE_FORMAT_INVALID')
   if not re.fullmatch(r'(0x)?[0-9a-fA-F]{64}',key):raise RunBlocked('SIGNER_FILE_FORMAT_INVALID')
   from eth_account import Account
   acct=Account.from_key(bytes.fromhex(key.removeprefix('0x')))
   if acct.address.lower()!=nw.EOA.lower():raise RunBlocked('SIGNER_ADDRESS_MISMATCH')
   self._acct=acct;self.address=acct.address
  except RunBlocked:raise
  except Exception:raise RunBlocked('SIGNER_LOAD_FAILED_REDACTED') from None
  finally:
   if fd is not None:os.close(fd)
 def sign_transaction(self,tx):
  try:return bytes(self._acct.sign_transaction(tx).raw_transaction)
  except Exception:raise RunBlocked('SIGN_FAILED_REDACTED') from None

class AuditedOfficialSubmit:
 def __init__(self,audit_path:Path,post:Callable|None=None):self.audit_path=audit_path;self.post=post
 def submit_once(self,rawtx:bytes)->str:
  req={'jsonrpc':'2.0','id':1,'method':'eth_sendRawTransaction','params':['0x'+rawtx.hex()]};body=json.dumps(req,separators=(',',':')).encode();headers={'Content-Type':'application/json','User-Agent':USER_AGENT};stamp=time.time_ns()
  # Signed transaction bytes remain in memory for the single transport call.
  # Never persist request/response bodies, base64, or exception representations.
  append_jsonl(self.audit_path,{'phase':'request','url':OFFICIAL_URL,'user_agent':USER_AGENT,'method':req['method'],'request_id':req['id'],'request_sha256':hashlib.sha256(body).hexdigest(),'request_bytes':len(body),'signed_tx_bytes':len(rawtx),'started_unix_ns':stamp})
  try:
   if self.post:status,response=self.post(OFFICIAL_URL,body,headers)
   else:
    request=urllib.request.Request(OFFICIAL_URL,data=body,headers=headers,method='POST')
    with urllib.request.urlopen(request,timeout=8) as r:status=r.status;response=r.read(2*1024*1024+1)
  except urllib.error.HTTPError as e:
   response=e.read(2*1024*1024+1);append_jsonl(self.audit_path,{'phase':'response','status':e.code,'response_sha256':hashlib.sha256(response).hexdigest(),'response_bytes':len(response),'ended_unix_ns':time.time_ns(),'result':'UNKNOWN_NO_RETRY'});raise RunBlocked('OFFICIAL_SUBMIT_HTTP_UNKNOWN_NO_RETRY') from None
  except Exception as e:
   append_jsonl(self.audit_path,{'phase':'transport_unknown','error_type':type(e).__name__,'ended_unix_ns':time.time_ns(),'result':'UNKNOWN_NO_RETRY'});raise RunBlocked('OFFICIAL_SUBMIT_TRANSPORT_UNKNOWN_NO_RETRY') from None
  append_jsonl(self.audit_path,{'phase':'response','status':status,'response_sha256':hashlib.sha256(response).hexdigest(),'response_bytes':len(response),'ended_unix_ns':time.time_ns()})
  if status!=200 or len(response)>2*1024*1024:raise RunBlocked('OFFICIAL_SUBMIT_STATUS_OR_SIZE_UNKNOWN_NO_RETRY')
  try:d=json.loads(response)
  except Exception:raise RunBlocked('OFFICIAL_SUBMIT_JSON_UNKNOWN_NO_RETRY') from None
  if d.get('id')!=1 or d.get('error') is not None or not isinstance(d.get('result'),str):raise RunBlocked('OFFICIAL_SUBMIT_REJECTED_UNKNOWN_NO_RETRY')
  txhash=d['result']
  if not re.fullmatch(r'0x[0-9a-fA-F]{64}',txhash):raise RunBlocked('OFFICIAL_SUBMIT_TXHASH_INVALID_NO_RETRY')
  append_jsonl(self.audit_path,{'phase':'accepted','request_id':1,'tx_hash':txhash,'ended_unix_ns':time.time_ns()})
  return txhash

def wait_canonical(rpc:EvidenceRpc,txhash:str,*,expected_status:int=1,sleeper=time.sleep,monotonic=time.monotonic)->dict:
 start=monotonic();null_deadline=start+15;full_deadline=start+60;reads=0;receipt=None
 # Polling is bounded by both elapsed time and logical calls; every retry sleeps >=300ms.
 while monotonic()<null_deadline and reads<60:
  receipt=rpc.call('eth_getTransactionReceipt',[txhash]);reads+=1
  if receipt is not None:break
  sleeper(.3)
 if receipt is None:raise RunBlocked('RECEIPT_NULL_15S_UNKNOWN')
 receipt_block=nw.parse_hex(receipt['blockNumber'])
 if expected_status not in (0,1) or int(receipt.get('status','0x0'),16)!=expected_status:raise RunBlocked('RECEIPT_STATUS_NOT_SUCCESS' if expected_status==1 else 'RECEIPT_STATUS_NOT_EXPECTED')
 tx=rpc.call('eth_getTransactionByHash',[txhash]);reads+=1
 if not isinstance(tx,dict) or tx.get('hash','').lower()!=txhash.lower() or tx.get('blockHash')!=receipt.get('blockHash'):raise RunBlocked('RECEIPT_TRANSACTION_BINDING_UNKNOWN')
 while monotonic()<full_deadline and reads+2<=600:
  block=rpc.call('eth_getBlockByNumber',[receipt['blockNumber'],False]);head=nw.parse_hex(rpc.call('eth_blockNumber',[]));reads+=2
  receipt_block=nw.parse_hex(receipt['blockNumber'])
  if block.get('hash')!=receipt.get('blockHash'):raise RunBlocked('RECEIPT_REORG_HASH_MISMATCH')
  if nw.parse_hex(block.get('number','0x0'))!=receipt_block:raise RunBlocked('RECEIPT_CANONICAL_BLOCK_NUMBER_MISMATCH')
  if head<receipt_block:raise RunBlocked('RECEIPT_FUTURE_BLOCK_UNKNOWN')
  if head>=receipt_block+15:return {'receipt':receipt,'tx':tx,'block':block,'head':head,'reads':reads}
  sleeper(.3)
 raise RunBlocked('RECEIPT_NOT_15_CANONICAL_UNKNOWN')

class CreateCoordinator:
 def __init__(self,*,bootstrap: nw.BootstrapProof,bundle:FrozenBundle,ledger:nw.NativeWeiLedger,lock_path:Path,stop_union:StopUnion,qualification:ProductionQualification,authorization_path:Path|None,signer_factory:Callable|None,submit_transport:AuditedOfficialSubmit|None,source_runtime_path:Path,initcode_path:Path,now:Callable=nw.utc_now,lock_factory:Callable|None=None):
  self.bootstrap=bootstrap;self.bundle=bundle;self.ledger=ledger;self.lock_path=lock_path;self.stop_union=stop_union;self.qualification=qualification;self.authorization_path=authorization_path;self.signer_factory=signer_factory;self.submit_transport=submit_transport;self.source_runtime_path=source_runtime_path;self.initcode_path=initcode_path;self.now=now;self.lock_factory=lock_factory or (lambda:nw.WalletLock(lock_path))
 def _latest_pre_sign(self,*,phase:str,prepared:FreshState,reserve_wei:int,max_fee_per_gas_wei:int,gas_limit:int|None=None,enforce:bool=False)->tuple[dict,dict]:
  try:
   snap=hg.read_latest_snapshot(self._active_rpc.latest_scope(limit=8),eoa=nw.EOA,prepared_block_number=prepared.block_number,prepared_block_hash=prepared.block_hash)
   decision=hg.evaluate_pre_sign(phase=phase,snapshot=snap,prepared_nonce=prepared.nonce_latest,prepared_block_number=prepared.block_number,prepared_sample_end_ns=prepared.sampled_end_ns,original_reserve_wei=reserve_wei,native_floor_wei=NATIVE_FLOOR,original_max_fee_per_gas_wei=max_fee_per_gas_wei,gas_limit=gas_limit,cost_caps_wei={'stage':CREATE_CAP,'create':CREATE_CAP,'day':DAY_CAP,'envelope':ENVELOPE_CAP,'prepared_reserve':reserve_wei} if gas_limit is not None else None)
  except hg.HeadGateError as e:raise RunBlocked(str(e)) from None
  if enforce and not decision['pass']:raise RunBlocked('LATEST_PRE_SIGN_GATE_'+','.join(decision['reasons']))
  return snap,decision
 def run(self,*,mode:str,out:Path,rpc:EvidenceRpc,stage='create')->dict:
  hg.phase_mode(stage)
  if stage!='create':raise RunBlocked('ARB_STRICT_POLICY_ONLY_NO_ARB_SENDER_IN_THIS_BUNDLE' if stage=='arb' else 'THIS_COMPONENT_ONLY_INTEGRATES_CREATE')
  if mode not in ('readonly','live'):raise RunBlocked('MODE_INVALID')
  self._active_rpc=rpc
  binding=self.bundle.verify();proof=self.bootstrap
  # Read-only and live share this exact CREATE preparation and data gates.
  pre=read_preflight(rpc);stop=self.stop_union.inspect();f=pre['fresh'];data_checks=dict(pre['checks']);data_checks['stop_clear']=stop['state']=='CLEAR'
  ledger_preview=None;ledger_state='EXISTING_LEDGER'
  if not self.ledger.exists():
   ledger_state='MISSING_WOULD_REQUIRE_LOCKED_BOOTSTRAP_NOT_ZERO'
   try:ledger_preview=proof.authorize_genesis(self.now(),f.nonce_latest,f.nonce_pending)
   except nw.GateError as e:data_checks['bootstrap_eligible']=False;data_checks['bootstrap_reason']=str(e)
   else:data_checks['bootstrap_eligible']=True
  else:
   try:ledger_preview=self.ledger.evaluate(today=self.now()[:10],observed_latest=f.nonce_latest,observed_pending=f.nonce_pending,stage='create',new_cost=pre['cost_cap_wei'],balance=f.balance_wei,daily_proof=proof if proof.daily_rebuilt else None)
   except nw.GateError as e:data_checks['ledger_current']=False;data_checks['ledger_reason']=str(e)
   else:data_checks['ledger_current']=True
  quals=self.qualification.check(stage)
  data_pass=all(v is True for v in data_checks.values() if isinstance(v,bool)) and data_checks.get('ledger_current',data_checks.get('bootstrap_eligible',False))
  age_ns=f.sampled_end_ns-f.sampled_start_ns
  result={'stage':stage,'mode':mode,'frozen_binding':binding,'bootstrap_proof_sha256':proof.proof_sha256,'bootstrap_source_sha256':proof.source_files,'bootstrap_snapshot_utc':proof.snapshot_utc,'data_gates':data_checks,'data_gates_pass':data_pass,'stage_qualification':quals,'ledger_state':ledger_state,'ledger_preview':ledger_preview,'current':{'chain_id':f.chain_id,'syncing':f.syncing,'block_number':f.block_number,'block_hash':f.block_hash,'base_fee_wei':f.base_fee_wei,'nonce_latest':f.nonce_latest,'nonce_pending':f.nonce_pending,'balance_wei':f.balance_wei,'estimate_gas_eth_estimateGas':pre['estimate_gas'],'gas_limit_ceil_1_3':pre['gas_limit'],'max_fee_per_gas_wei':pre['max_fee_per_gas'],'priority_fee_per_gas_wei':0,'worst_case_cost_wei':pre['cost_cap_wei'],'native_floor_wei':NATIVE_FLOOR,'pm_code_bytes':pre['pm_code_bytes'],'pm_code_sha256':pre['pm_sha256'],'quote_snapshot_span_ns':age_ns,'quote_is_sign_fresh':False},'rpc_count':rpc.n,'signer_factory_called':False,'key_read':False,'sign':False,'send':False}
  if stop['state']!='CLEAR':result['status']='BLOCKED_STOP_'+stop['state'];return result
  if not data_pass:
   if mode=='readonly':
    # Observe the same current-head policy even when another data gate blocks.
    fs,decision=self._latest_pre_sign(phase='create',prepared=f,reserve_wei=pre['cost_cap_wei'],max_fee_per_gas_wei=pre['max_fee_per_gas'],gas_limit=pre['gas_limit'])
    result['preflight_rpc_count']=rpc.n-fs['logical_rpc_count'];result['rpc_count']=rpc.n;result['fresh_snapshot']=fs;result['fresh_gate']=decision
    result['signer_factory_reached']=False;result['production_lock_touched']=False;result['ledger_written']=False;result['sign']=False;result['send']=False;result['key_read']=False
   result['status']='BLOCKED_DATA_GATES';return result
  # Construct from verified result; CREATE requires the `to` key be absent.
  tx=build_create_tx(pre,self.initcode_path.read_bytes());result['unsigned_tx']={'chainId':tx['chainId'],'nonce':tx['nonce'],'from':tx['from'],'to_absent':('to' not in tx),'value':tx['value'],'data_sha256':hashlib.sha256(self.initcode_path.read_bytes()).hexdigest(),'gas':tx['gas'],'maxFeePerGas':tx['maxFeePerGas'],'maxPriorityFeePerGas':tx['maxPriorityFeePerGas']}
  result['sign_boundary']='BEFORE_SIGNER_FACTORY';result['status']='READY_FOR_REVIEW' if quals['state']!='ACCEPT' else 'QUALIFIED_DATA_READY'
  if mode=='readonly':
   # Same production latest-head policy; readonly does not acquire production lock or write ledger.
   fs,decision=self._latest_pre_sign(phase='create',prepared=f,reserve_wei=pre['cost_cap_wei'],max_fee_per_gas_wei=pre['max_fee_per_gas'],gas_limit=pre['gas_limit'])
   result['preflight_rpc_count']=rpc.n-fs['logical_rpc_count'];result['fresh_snapshot']=fs;result['fresh_gate']=decision;result['rpc_count']=rpc.n
   result['fresh_data_checks']={'policy_pass':decision['pass'],'stop_union_clear':stop['state']=='CLEAR','ledger_evidence_available':bool(ledger_preview is not None),'package_binding':True}
   result['data_gates_pass']=result['data_gates_pass'] and all(result['fresh_data_checks'].values())
   result['unsigned_tx']={'chainId':tx['chainId'],'nonce':fs['nonce_latest'],'from':tx['from'],'to_absent':('to' not in tx),'value':tx['value'],'data_sha256':hashlib.sha256(self.initcode_path.read_bytes()).hexdigest(),'gas':tx['gas'],'maxFeePerGas':tx['maxFeePerGas'],'maxPriorityFeePerGas':tx['maxPriorityFeePerGas']}
   result['status']='READY_FOR_REVIEW' if result['data_gates_pass'] and quals['state']!='ACCEPT' else ('DATA_READY_QUALIFICATION_BLOCKED' if result['data_gates_pass'] else 'BLOCKED_FRESH_DATA')
   result['signer_factory_reached']=False;result['production_lock_touched']=False;result['ledger_written']=False;result['sign']=False;result['send']=False;result['key_read']=False
   return result
  if quals['state']!='ACCEPT':result['status']='BLOCKED_STAGE_QUALIFICATION';return result
  auth=verify_standing_auth(self.authorization_path,stage,self.now());result['authorization']=auth
  # Only future live mode enters the mutex; this task's CLI never selects it.
  with self.lock_factory() as held:
   locked_stop=self.stop_union.inspect()
   if locked_stop['state']!='CLEAR':raise RunBlocked('STOP_UNION_'+locked_stop['state'])
   self.bundle.verify()
   if self.qualification.check(stage)['state']!='ACCEPT':raise RunBlocked('STAGE_QUALIFICATION_CHANGED_BEFORE_SIGN')
   verify_standing_auth(self.authorization_path,stage,self.now())
   reserve=pre['cost_cap_wei'];latest=f.nonce_latest;pending=f.nonce_pending
   if reserve>CREATE_CAP or f.balance_wei-reserve<NATIVE_FLOOR:raise RunBlocked('PREPARED_CREATE_RESERVE_OR_FLOOR_FAILED')
   if not self.ledger.exists():self.ledger.initialize(proof,now_utc=self.now(),latest=latest,pending=pending,lock_token=held)
   elif proof.daily_rebuilt:self.ledger.apply_daily_proof(proof,lock_token=held)
   ledger_state=self.ledger.evaluate(today=self.now()[:10],observed_latest=latest,observed_pending=pending,stage='create',new_cost=reserve,balance=f.balance_wei,daily_proof=proof if proof.daily_rebuilt else None)
   rid='rh-create-'+uuid.uuid4().hex
   self.ledger.append({'event':'reserve','reservation_id':rid,'created_utc':self.now(),'utc_day':self.now()[:10],'window_start_utc':nw.WINDOW_START,'nonce':latest,'stage':'create','max_cost_wei':reserve,'envelope_sha256':nw.R2_SHA},lock_token=held)
   tx=build_create_tx(pre,self.initcode_path.read_bytes())
   try:
    fresh,decision=self._latest_pre_sign(phase='create',prepared=f,reserve_wei=reserve,max_fee_per_gas_wei=pre['max_fee_per_gas'],gas_limit=pre['gas_limit'],enforce=True)
    if not decision['pass']:raise RunBlocked('LATEST_PRE_SIGN_GATE_'+','.join(decision['reasons']))
    self.bundle.verify()
    final_stop=self.stop_union.inspect()
    if final_stop['state']!='CLEAR':raise RunBlocked('STOP_UNION_CHANGED_BEFORE_SIGN_'+final_stop['state'])
    if self.signer_factory is None:raise RunBlocked('SIGNER_FACTORY_NOT_CONFIGURED')
    tx=apply_pre_sign_fee(tx,decision)
    result['unsigned_tx']['maxFeePerGas']=tx['maxFeePerGas']
    result['latest_pre_sign']=fresh;result['fresh_gate']=decision
    result['prepared_max_fee_per_gas_wei']=pre['max_fee_per_gas']
    result['effective_max_fee_per_gas_wei']=tx['maxFeePerGas']
    result['effective_cost_wei']=decision['effective_cost_wei']
    fresh_snapshot=dict(fresh)
    result['pre_sign_proof']=write_pre_sign_proof(out,stage='create',current={'chain_id':nw.CHAIN_ID,'prepared_nonce':latest,'prepared_max_fee_per_gas_wei':pre['max_fee_per_gas'],'effective_max_fee_per_gas_wei':tx['maxFeePerGas'],'gas_limit':pre['gas_limit'],'effective_cost_wei':decision['effective_cost_wei'],'fresh':fresh_snapshot,'fresh_gate':decision,'unsigned_tx':result['unsigned_tx']},rules={'fee_cap_formula':'min(prepared_max_fee_per_gas_wei,3*latest_base_fee_wei)','cost_formula':'gas_limit*effective_max_fee_per_gas_wei'},review={'stage_qualification':quals},rpc=rpc)
    proof_path=Path(result['pre_sign_proof']['path'])
    if hash_file(proof_path)!=result['pre_sign_proof']['sha256']:raise RunBlocked('PRE_SIGN_PROOF_SHA_CHANGED')
    proof_body=json.loads(proof_path.read_text())
    if proof_body.get('current',{}).get('effective_max_fee_per_gas_wei')!=tx['maxFeePerGas'] or proof_body.get('current',{}).get('prepared_max_fee_per_gas_wei')!=pre['max_fee_per_gas']:raise RunBlocked('PRE_SIGN_PROOF_FEE_BINDING_MISMATCH')
    signer=self.signer_factory()
    if signer.address.lower()!=nw.EOA.lower():raise RunBlocked('SIGNER_ADDRESS_MISMATCH')
    signed=signer.sign_transaction(tx)
    submit=self.submit_transport or AuditedOfficialSubmit(out/'submit-audit.jsonl')
    txhash=submit.submit_once(signed)
    receipt_rpc=rpc.receipt_scope(limit=600);canonical=wait_canonical(receipt_rpc,txhash)
    txraw=canonical['tx'];receipt=canonical['receipt'];expected=r2create_address(latest)
    fee=verify_final_receipt(txraw,receipt,canonical['block'],expected,tx,latest,submitted_hash=txhash)
    after_rpc=rpc.settlement_scope(limit=7);after_nonce=nw.parse_hex(after_rpc.call('eth_getTransactionCount',[nw.EOA,'latest']));after_balance=nw.parse_hex(after_rpc.call('eth_getBalance',[nw.EOA,'latest']))
    verify_settlement_delta(fresh['balance_wei'],after_balance,latest,after_nonce,fee)
    code=bytes.fromhex(after_rpc.call('eth_getCode',[expected,'latest'])[2:]);owner=decode_address(after_rpc.call('eth_call',[{'to':expected,'data':'0x8da5cb5b'},'latest']));pm=decode_address(after_rpc.call('eth_call',[{'to':expected,'data':'0xdc4c90d3'},'latest']))
    if hashlib.sha256(code).hexdigest()!=R2_RUNTIME_SHA or owner.lower()!=nw.EOA.lower() or pm.lower()!=PM.lower():raise RunBlocked('DEPLOYED_CODE_OWNER_PM_MISMATCH')
    self.ledger.append({'event':'settle','reservation_id':rid,'settled_utc':self.now(),'actual_fee_wei':fee,'reverted':False,'tx_hash':txhash,'receipt_block_number':nw.parse_hex(receipt['blockNumber']),'receipt_block_hash':receipt['blockHash'],'gas_used':nw.parse_hex(receipt['gasUsed']),'effective_gas_price_wei':nw.parse_hex(receipt['effectiveGasPrice']),'nonce_after':after_nonce},lock_token=held)
    result.update({'status':'MOCK_OR_LIVE_SETTLED','receipt':receipt,'actual_fee_wei':fee,'contract_address':expected,'runtime_sha256':hashlib.sha256(code).hexdigest(),'owner':owner,'pool_manager':pm,'nonce_after':after_nonce,'signer_factory_called':True,'sign':True,'send':True})
    return result
   except Exception as exc:
    try:self.ledger.append({'event':'unknown','reservation_id':rid,'at_utc':self.now(),'reason':type(exc).__name__,'terminal':False},lock_token=held)
    except Exception:pass
    raise

def r2create_address(nonce:int)->str:
 if nonce<0:raise RunBlocked('CREATE_NONCE_INVALID')
 def enc_int(n:int)->bytes:
  if n==0:return b'\x80'
  b=n.to_bytes((n.bit_length()+7)//8,'big')
  return bytes([0x80+len(b)])+b if len(b)<56 else b'\xb8'+bytes([len(b)])+b
 addr=bytes.fromhex(nw.EOA[2:]);payload=(bytes([0x80+len(addr)])+addr if len(addr)<56 else b'\xb8'+bytes([len(addr)])+addr)+enc_int(nonce)
 enc=bytes([0xc0+len(payload)])+payload if len(payload)<56 else b'\xf8'+bytes([len(payload)])+payload
 from Crypto.Hash import keccak
 h=keccak.new(digest_bits=256);h.update(enc);return '0x'+h.digest()[-20:].hex()
def decode_address(word:str)->str:
 if not isinstance(word,str) or not re.fullmatch(r'0x[0-9a-fA-F]{64}',word):raise RunBlocked('CALL_RETURN_WORD_INVALID')
 return '0x'+word[-40:]
def verify_final_receipt(tx:dict,receipt:dict,block:dict,contract:str,expected_tx:dict,nonce:int,submitted_hash:str|None=None)->int:
 if block.get('hash')!=receipt.get('blockHash'):raise RunBlocked('RECEIPT_REORG_HASH_MISMATCH')
 if tx.get('hash') is None or (submitted_hash is not None and tx.get('hash').lower()!=submitted_hash.lower()) or tx.get('from','').lower()!=nw.EOA.lower() or tx.get('to') is not None or nw.parse_hex(tx.get('nonce'))!=nonce or nw.parse_hex(tx.get('value','0x0'))!=0 or tx.get('input',tx.get('data','')).lower()!=expected_tx['data'].lower():raise RunBlocked('CANONICAL_TX_SHAPE_MISMATCH')
 if nw.parse_hex(receipt.get('status'))!=1:raise RunBlocked('CREATE_RECEIPT_NOT_SUCCESS')
 if receipt.get('transactionHash')!=tx.get('hash'):raise RunBlocked('RECEIPT_TXHASH_MISMATCH')
 if (receipt.get('contractAddress') or '').lower()!=contract.lower():raise RunBlocked('CREATE_RECEIPT_ADDRESS_MISMATCH')
 # Arbitrum gasUsedForL1 is already represented in receipt gasUsed; do not add it again.
 return nw.parse_hex(receipt['gasUsed'])*nw.parse_hex(receipt['effectiveGasPrice'])

def verify_settlement_delta(before_balance_wei:int,after_balance_wei:int,before_nonce:int,after_nonce:int,fee_wei:int)->None:
 if after_nonce!=before_nonce+1 or before_balance_wei-after_balance_wei!=fee_wei:raise RunBlocked('ACTUAL_BALANCE_OR_NONCE_DELTA_MISMATCH')

def apply_pre_sign_fee(tx:dict,decision:dict)->dict:
 original=decision.get('original_max_fee_per_gas_wei');effective=decision.get('effective_max_fee_per_gas_wei');base=decision.get('base_fee_wei');cost=decision.get('effective_cost_wei')
 if not decision.get('pass') or tx.get('maxFeePerGas')!=original or type(effective) is not int or type(base) is not int or effective<base or effective>3*base:raise RunBlocked('PRE_SIGN_FEE_DECISION_INVALID')
 out=dict(tx);out['maxFeePerGas']=effective
 if cost is not None and cost!=out.get('gas',0)*effective:raise RunBlocked('PRE_SIGN_FEE_COST_MISMATCH')
 return out

def verify_standing_auth(path:Path|None,stage:str,now_utc:str)->dict:
 if path is None or not path.is_file() or hash_file(path)!=nw.R2_SHA:raise RunBlocked('R2_AUTH_FILE_SHA_MISMATCH')
 if not nw.WINDOW_START<=now_utc<=nw.WINDOW_END:raise RunBlocked('R2_AUTH_WINDOW_CLOSED')
 if stage!='create':raise RunBlocked('STAGE_NOT_AUTHORIZED_BY_THIS_ENTRYPOINT')
 return {'sha256':nw.R2_SHA,'stage':stage,'window_start_utc':nw.WINDOW_START,'window_end_utc':nw.WINDOW_END,'route':'rh_official','chain_id':nw.CHAIN_ID}

def binding_for_current_package(here:Path)->dict:
 b=FrozenBundle(here/'ArbExecutorV3.sol',here/'runtime.bin',here/'initcode.bin',here/'r2_sender.py',entrypoint=here/'create_entrypoint.py',native=here/'native_wei.py',config=here/'runtime-config.json').verify()
 return {'entrypoint_sha256':b['entrypoint_sha256'],'native_wei_sha256':b['native_wei_sha256'],'ledger_rebuild_sha256':b['ledger_rebuild_sha256'],'runtime_config_sha256':b['runtime_config_sha256'],'source_sha256':b['source_sha256'],'runtime_sha256':b['runtime_sha256'],'initcode_sha256':b['initcode_sha256']}

def main()->int:
 ap=argparse.ArgumentParser();ap.add_argument('--mode',choices=['readonly','live'],default='readonly');ap.add_argument('--stage',choices=['create','smoke','arb'],default='create');ap.add_argument('--out',type=Path,required=True);ap.add_argument('--bootstrap-dir',type=Path,required=True);ap.add_argument('--bundle',type=Path);ap.add_argument('--authorization',type=Path);ap.add_argument('--key-file',type=Path);ap.add_argument('--ledger',type=Path,default=Path('/home/ubuntu/ohio_research/rh-native-wei-ledger.jsonl'));ap.add_argument('--lock',type=Path,default=Path('/home/ubuntu/ohio_research/probe-wallet.lock'))
 a=ap.parse_args()
 if a.mode=='live' and (a.stage!='create' or a.bundle is None or a.authorization is None or a.key_file is None):print('BLOCKED:LIVE_REQUIRES_CREATE_AUTH_REVIEW_BUNDLE_AND_KEY_FILE_REFERENCE');return 2
 if a.mode=='live' and (a.ledger!=Path('/home/ubuntu/ohio_research/rh-native-wei-ledger.jsonl') or a.lock!=Path('/home/ubuntu/ohio_research/probe-wallet.lock')):print('BLOCKED:LIVE_PATHS_MUST_BE_CANONICAL');return 2
 a.out.mkdir(parents=True,exist_ok=False)
 try:
  here=Path(__file__).resolve().parent;bundle=FrozenBundle(here/'ArbExecutorV3.sol',here/'runtime.bin',here/'initcode.bin',here/'r2_sender.py',entrypoint=here/'create_entrypoint.py',native=here/'native_wei.py',config=here/'runtime-config.json');proof=nw.BootstrapProof.load(a.bootstrap_dir)
  qual=ProductionQualification(a.bundle,current_sender_sha=hash_file(Path(__file__)),package={k:v for k,v in binding_for_current_package(here).items()},trusted_root_sha256=TRUSTED_ROOT_SHA256)
  factory=(lambda:R2FileSigner(a.key_file)) if a.mode=='live' else None
  coordinator=CreateCoordinator(bootstrap=proof,bundle=bundle,ledger=nw.NativeWeiLedger(a.ledger),lock_path=a.lock,stop_union=StopUnion(),qualification=qual,authorization_path=a.authorization,signer_factory=factory,submit_transport=None,source_runtime_path=here/'runtime.bin',initcode_path=here/'initcode.bin')
  rpc=EvidenceRpc(a.out/'rpc',scope='preflight',limit=8,interval=1.0);result=coordinator.run(mode=a.mode,out=a.out,rpc=rpc,stage=a.stage)
  result['key_read']=False;result['sign']=False;result['send']=False;result['signer_factory_called']=False;result['run_out']=str(a.out)
  exclusive_write(a.out/'readonly-result.json',(json.dumps(result,sort_keys=True,indent=2)+'\n').encode())
  print(json.dumps({'status':result['status'],'data_gates':result['data_gates'],'data_gates_pass':result['data_gates_pass'],'stage_qualification':result['stage_qualification'],'rpc_count':result['rpc_count'],'signer_factory_called':False,'key_read':False,'sign':False,'send':False},sort_keys=True))
  return 0 if result['data_gates_pass'] else 2
 except Exception as e:print('BLOCKED:'+str(e)+';key_read=false;sign=false;send=false');return 2
if __name__=='__main__':raise SystemExit(main())
