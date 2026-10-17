#!/usr/bin/env python3
"""Stage-bound RH sender. Readonly is the only mode invoked by this task."""
from __future__ import annotations
import argparse, fcntl, hashlib, json, os, re, stat, time, urllib.error, urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Protocol

EOA='0xb9848821eEFfeec00f0Ca06ec3155F6f2B9FA91A'; PM='0x8366a39CC670B4001A1121B8F6A443A643e40951'
CHAIN=4663; RPC_URL='http://172.31.20.134:8547'; OFFICIAL_URL='https://rpc.mainnet.chain.robinhood.com'; USER_AGENT='rh-c2-sender-r2/1.0'
SOURCE_SHA='1244a476794bc4023e38b4abc2f66e9ea0ad2d24fa0acf4243364b56c2d8114e'; RUNTIME_SHA='adc63869382c378d3d5447e3dd17919e9b4d4e6406a8a23baad47d6ceb96e8d4'; INIT_SHA='789a9f874035d837486b0b09e1d07a258f36046b5045e1f63161446ed4c7444d'; PM_SHA='6eb21c69298b064e37fcf8089a941ae096fe08c0f179b2d399567aef1b10585b'; R2_SHA='5358cf6c87faa28f7efbd95b9a94798e3a2f609b34583438cbabed2ac53e933b'; AUTH_START='2026-10-14T19:38:20Z'; AUTH_END='2026-10-21T19:38:20Z'; AUTHOR_UUID='01a13b70-334d-7e31-b459-41195823c178'
DAY_CAP=10**15; ENVELOPE_CAP=2*10**15; CREATE_CAP=3*10**14; SMOKE_CAP=3*10**13; FLOOR=4*10**14; ROLLBACK_CAP=390_000_000_000_000
class Stop(Exception): pass

def sha(b:bytes)->str:return hashlib.sha256(b).hexdigest()
def strict_eoa(a:str)->str:
 if not isinstance(a,str) or not re.fullmatch(r'0x[0-9a-fA-F]{40}',a): raise Stop('ADDRESS_NOT_20_BYTES')
 if a.lower()!=EOA.lower(): raise Stop('ADDRESS_IDENTITY_MISMATCH')
 try:
  from eth_utils import to_checksum_address
  c=to_checksum_address(a)
 except Exception: raise Stop('ADDRESS_CHECKSUM_INVALID_OR_UNAVAILABLE') from None
 if a!=c: raise Stop('ADDRESS_CHECKSUM_MISMATCH')
 return c

def create_address(address:str,nonce:int)->str:
 a=strict_eoa(address)
 if nonce<0: raise Stop('NONCE_INVALID')
 try:
  from eth_utils import keccak,to_checksum_address
  def rb(b):
   if len(b)==1 and b[0]<128:return b
   if len(b)<56:return bytes([128+len(b)])+b
   n=len(b).to_bytes((len(b).bit_length()+7)//8,'big');return bytes([183+len(n)])+n+b
  items=[bytes.fromhex(a[2:]),nonce.to_bytes((nonce.bit_length()+7)//8,'big')]; payload=b''.join(rb(x) for x in items)
  if len(payload)<56: payload=bytes([192+len(payload)])+payload
  else:
   n=len(payload).to_bytes((len(payload).bit_length()+7)//8,'big');payload=bytes([247+len(n)])+n+payload
  return to_checksum_address('0x'+keccak(payload)[-20:].hex())
 except Stop:raise
 except Exception:raise Stop('CREATE_ADDRESS_HASH_UNAVAILABLE') from None

def append_json(path:Path,obj:dict):
 data=(json.dumps(obj,sort_keys=True,separators=(',',':'))+'\n').encode()
 fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_APPEND|getattr(os,'O_NOFOLLOW',0),0o600)
 with os.fdopen(fd,'ab') as f:f.write(data);f.flush();os.fsync(f.fileno())

def atomic_evidence(path:Path,data:bytes):
 # Unique names are created with exclusive mode; no replace semantics.
 fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
 with os.fdopen(fd,'wb') as f:f.write(data);f.flush();os.fsync(f.fileno())

class ReadRpc:
 def __init__(self,out:Path,url:str=RPC_URL,limit:int=48,interval:float=1.0):
  if url!=RPC_URL: raise Stop('READ_RPC_ROUTE_NOT_ALLOWED')
  self.out=out;self.url=url;self.limit=limit;self.interval=interval;self.n=0;self.last=0.0;self.requested=0
 def call(self,method:str,params:list[Any])->Any:
  if method=='eth_sendRawTransaction':raise Stop('READ_RPC_SEND_METHOD_FORBIDDEN')
  if self.n>=self.limit:raise Stop('READ_RPC_BUDGET_EXHAUSTED')
  self.n+=1;self.requested+=1;i=self.n
  req={'jsonrpc':'2.0','id':i,'method':method,'params':params};raw=json.dumps(req,separators=(',',':')).encode();stem=f'rpc-{i:02d}'
  atomic_evidence(self.out/(stem+'-request.json'),raw)
  reg={'attempt':i,'registered_unix_ns':time.time_ns(),'request_sha256':sha(raw)};atomic_evidence(self.out/(stem+'-registration.json'),(json.dumps(reg,sort_keys=True)+'\n').encode())
  if self.last:time.sleep(max(0,self.interval-(time.monotonic()-self.last)))
  self.last=time.monotonic();started=time.time_ns();u=urllib.request.Request(self.url,data=raw,headers={'Content-Type':'application/json','User-Agent':USER_AGENT},method='POST')
  try:
   with urllib.request.urlopen(u,timeout=8) as r: status=r.status;body=r.read(2*1024*1024+1)
  except urllib.error.HTTPError as e:
   body=e.read(2*1024*1024+1);status=e.code
   atomic_evidence(self.out/(stem+'-response.json'),body);atomic_evidence(self.out/(stem+'-http.json'),(json.dumps({'status':status,'start_unix_ns':started,'end_unix_ns':time.time_ns(),'bytes':len(body),'sha256':sha(body)},sort_keys=True)+'\n').encode());raise Stop(f'HTTP_{status}_NO_RETRY') from None
  except Exception as e:
   atomic_evidence(self.out/(stem+'-transport.json'),(json.dumps({'error_type':type(e).__name__,'utc_ns':time.time_ns()})+'\n').encode());raise Stop('RPC_TRANSPORT_UNKNOWN_NO_RETRY') from None
  atomic_evidence(self.out/(stem+'-response.json'),body);atomic_evidence(self.out/(stem+'-http.json'),(json.dumps({'status':status,'start_unix_ns':started,'end_unix_ns':time.time_ns(),'bytes':len(body),'sha256':sha(body)},sort_keys=True)+'\n').encode())
  if status!=200 or len(body)>2*1024*1024:raise Stop('HTTP_OR_RESPONSE_LIMIT_NO_RETRY')
  try:d=json.loads(body)
  except Exception:raise Stop('RPC_JSON_INVALID_NO_RETRY') from None
  if d.get('id')!=i or d.get('error') is not None or 'result' not in d:raise Stop('RPC_ID_OR_JSONRPC_ERROR_NO_RETRY')
  return d['result']

class SubmitTransport:
 def __init__(self,post:Callable[[str,bytes,dict],bytes]|None=None):self.post=post
 def submit_once(self,rawtx:bytes)->str:
  req={'jsonrpc':'2.0','id':1,'method':'eth_sendRawTransaction','params':['0x'+rawtx.hex()]};body=json.dumps(req,separators=(',',':')).encode();headers={'Content-Type':'application/json','User-Agent':USER_AGENT}
  try:
   if self.post:resp=self.post(OFFICIAL_URL,body,headers)
   else:
    r=urllib.request.Request(OFFICIAL_URL,data=body,headers=headers,method='POST')
    with urllib.request.urlopen(r,timeout=8) as x:resp=x.read(2*1024*1024+1)
   d=json.loads(resp)
   if d.get('id')!=1 or d.get('error') is not None or not isinstance(d.get('result'),str):raise Stop('SUBMIT_REJECTED_UNKNOWN_PERSIST_NO_RETRY')
   return d['result']
  except Stop:raise
  except Exception:raise Stop('SUBMIT_TRANSPORT_UNKNOWN_PERSIST_NO_RETRY') from None

@dataclass
class GateEvidence:
 blockers:list[str]
 checked:list[str]

def verify_bundle(manifest:Path, required:dict[str,str], stage:str)->list[str]:
 errors=[]
 try:m=json.loads(manifest.read_text())
 except Exception:return ['QUALIFICATION_MANIFEST_MISSING_OR_INVALID']
 if m.get('stage')!=stage or m.get('r2_sha256')!=R2_SHA:errors.append('QUALIFICATION_STAGE_OR_R2_BINDING_MISMATCH')
 entries=m.get('artifacts')
 if not isinstance(entries,list):return errors+['QUALIFICATION_ARTIFACT_LIST_MISSING']
 roles={'create':['independent_review','readonly_dryrun','level1_review'],'smoke':['independent_review','readonly_dryrun','level1_review'],'arb':['independent_review','readonly_dryrun','level1_review','golden','registry']}[stage]
 seen={}
 for e in entries:
  role=e.get('role') if isinstance(e,dict) else None
  try:
   p=(manifest.parent/e['path']).resolve(strict=True); expected=e['sha256']; actual=sha(p.read_bytes())
   if expected!=actual:errors.append('QUALIFICATION_SHA_MISMATCH:'+str(e.get('path')))
   seen[role]=e
   if e.get('acceptance')!='ACCEPT':errors.append('QUALIFICATION_NOT_ACCEPTED:'+str(role))
   if e.get('source_sha256')!=SOURCE_SHA or e.get('runtime_sha256')!=RUNTIME_SHA:errors.append('QUALIFICATION_EXECUTOR_BINDING_MISMATCH:'+str(role))
   if role in ('independent_review','level1_review') and (not e.get('reviewer_uuid') or e.get('reviewer_uuid')=='01a13b70-334d-7e31-b459-41195823c178'):errors.append('QUALIFICATION_REVIEWER_NOT_INDEPENDENT:'+str(role))
  except Exception:errors.append('QUALIFICATION_ARTIFACT_MISSING_OR_UNREADABLE:'+str(role))
 for role in roles:
  if role not in seen:errors.append('QUALIFICATION_REQUIRED_ROLE_MISSING:'+role)
 for role,digest in required.items():
  if role in seen and seen[role].get('sha256')!=digest:errors.append('QUALIFICATION_REQUIRED_SHA_MISMATCH:'+role)
 return errors

def verify_authorization(path:Path|None,stage:str,now_utc:str|None=None)->dict:
 if path is None or not path.is_file():raise Stop('STANDING_AUTH_FILE_MISSING')
 raw=path.read_bytes()
 if sha(raw)!=R2_SHA:raise Stop('STANDING_AUTH_SHA_MISMATCH')
 if stage not in ('create','smoke','arb'):raise Stop('AUTH_STAGE_NOT_ALLOWED')
 now=now_utc or time.strftime('%Y-%m-%dT%H:%M:%SZ',time.gmtime())
 if not (AUTH_START<=now<=AUTH_END):raise Stop('AUTH_WINDOW_CLOSED_OR_NOT_YET_OPEN')
 return {'r2_sha256':R2_SHA,'stage':stage,'route':'rh_official','chain_id':CHAIN,'deployer':EOA,'window_start_utc':AUTH_START,'window_end_utc':AUTH_END}

def parse_ledger(path:Path,now_day:str,stage:str,cost:int,balance:int)->dict:
 if not path.is_file():raise Stop('SHARED_LEDGER_MISSING_UNKNOWN_NOT_ZERO')
 raw=path.read_bytes()
 if not raw:raise Stop('SHARED_LEDGER_EMPTY_UNKNOWN_NOT_ZERO')
 events=[]
 try:
  for line in raw.splitlines():
   e=json.loads(line)
   if not isinstance(e,dict) or e.get('event') not in ('reserve','settle','stop','fuse-reset-evidence'):raise ValueError()
   events.append(e)
 except Exception:raise Stop('SHARED_LEDGER_SCHEMA_UNKNOWN') from None
 pending={};daily=0;env=0;rollbacks=0;stopped=False;loss=False;revert_streak=0;max_revert_streak=0
 for e in events:
  k=e.get('id')
  if e['event']=='reserve':
   if not k or k in pending:raise Stop('LEDGER_DUPLICATE_OR_UNKNOWN_RESERVATION')
   amount=e.get('max_cost_wei');day=e.get('utc_day');envsha=e.get('envelope_sha256')
   if not isinstance(amount,int) or amount<0 or not isinstance(day,str) or not envsha:raise Stop('LEDGER_RESERVATION_FIELDS_UNKNOWN')
   pending[k]=e
   if day==now_day:daily+=amount
   if envsha==R2_SHA:env+=amount
  elif e['event']=='settle':
   if k not in pending or not isinstance(e.get('actual_fee_wei'),int):raise Stop('LEDGER_SETTLEMENT_WITHOUT_RESERVATION')
   old=pending.pop(k);amount=e['actual_fee_wei']
   if old.get('utc_day')==now_day:daily+=amount-int(old['max_cost_wei'])
   if old.get('envelope_sha256')==R2_SHA:env+=amount-int(old['max_cost_wei'])
   if e.get('reverted') is True:
    revert_streak+=1;max_revert_streak=max(max_revert_streak,revert_streak)
    if old.get('utc_day')==now_day:rollbacks+=amount
   else:revert_streak=0
   if e.get('net_loss') is True:loss=True
  elif e['event']=='stop':stopped=True
 if pending:raise Stop('LEDGER_UNRESOLVED_RESERVATION_UNKNOWN')
 if stopped or loss or max_revert_streak>=10 or rollbacks>ROLLBACK_CAP or daily+cost>DAY_CAP or env+cost>ENVELOPE_CAP or balance-cost<FLOOR:raise Stop('SHARED_BUDGET_OR_FUSE_FAILED')
 cap={'create':CREATE_CAP,'smoke':SMOKE_CAP}.get(stage)
 if cap is None:raise Stop('ARB_STAGE_UNQUALIFIED_PREPARE_ONLY')
 if cost>cap:raise Stop('STAGE_COST_CAP_FAILED')
 return {'prior_day_spend_wei':daily,'prior_r2_spend_wei':env,'new_reserve_wei':cost,'pending':len(pending),'rollback_gas_today_wei':rollbacks}

class Signer(Protocol):
 address:str
 def sign_transaction(self,tx:dict)->bytes:...

def safe_signer_factory(path:Path,expected:str)->Signer:
 try:
  st=path.stat(follow_symlinks=False)
  if not stat.S_ISREG(st.st_mode) or stat.S_IMODE(st.st_mode)!=0o600:raise Stop('SIGNER_FILE_MODE_NOT_0600')
  from eth_account import Account
  key=path.read_text().strip()
  if not re.fullmatch(r'(0x)?[0-9a-fA-F]{64}',key):raise Stop('SIGNER_FILE_FORMAT_INVALID')
  acct=Account.from_key(bytes.fromhex(key.removeprefix('0x')))
  if acct.address.lower()!=expected.lower():raise Stop('SIGNER_ADDRESS_MISMATCH')
  class S:
   address=acct.address
   def sign_transaction(self,tx):return bytes(acct.sign_transaction(tx).raw_transaction)
  return S()
 except Stop:raise
 except Exception:raise Stop('SIGNER_LOAD_FAILED_REDACTED') from None

def check_fresh(snapshot:dict,latest:int,pending:int,block:dict,balance:int,chain:int,now_ns:int):
 age=now_ns-int(snapshot['sample_unix_ns']);gap=int(block['number'],16)-int(snapshot['block_number'])
 if age>300_000_000 or gap>1:raise Stop('SIGNING_SNAPSHOT_STALE')
 if latest!=pending or latest!=snapshot['nonce'] or chain!=CHAIN or balance<0 or block.get('baseFeePerGas') is None:raise Stop('SIGNING_SNAPSHOT_CHANGED')

def prepare_create(out:Path,rpc:ReadRpc,initcode:bytes,*,stage='create',mode='readonly',bundle:Path|None=None,ledger:Path|None=None,lock:Path|None=None,stopfile:Path|None=None,signer_factory:Callable|None=None,authorization:Path|None=None,key_path:Path|None=None)->dict:
 strict_eoa(EOA)
 if sha(initcode)!=INIT_SHA or len(initcode)!=14533:raise Stop('INITCODE_BINDING_MISMATCH')
 if stage not in ('create','smoke','arb'):raise Stop('STAGE_INVALID')
 if stage=='smoke':raise Stop('SMOKE_STAGE_BLOCKED_STATE_OVERRIDE_TRACE_L1_BOUND_NOT_IMPLEMENTED')
 if stage=='arb':raise Stop('ARB_STAGE_BLOCKED_WOULD_SEND_GOLDEN_REGISTRY_NOT_IMPLEMENTED')
 if mode not in ('readonly','live'):raise Stop('MODE_INVALID')
 auth=None
 if mode=='live':
  auth=verify_authorization(authorization,stage)
  if key_path is None:raise Stop('SIGNER_FILE_REFERENCE_MISSING')
 blockers=[];checks={}
 # Same entrypoint and gates. The readonly variant observes but never acquires the production lock.
 try:
  chain=int(rpc.call('eth_chainId',[]),16);checks['chain']=chain==CHAIN
  if not checks['chain']:blockers.append('CHAIN_ID_MISMATCH')
  sync=rpc.call('eth_syncing',[]);checks['sync']=sync is False
  if not checks['sync']:blockers.append('NODE_SYNCING_OR_UNKNOWN')
  block=rpc.call('eth_getBlockByNumber',['latest',False]);n0=int(block['number'],16);fee=int(block['baseFeePerGas'],16);blockhash=block['hash']
  ns=int(rpc.call('eth_getTransactionCount',[EOA,'latest']),16);np=int(rpc.call('eth_getTransactionCount',[EOA,'pending']),16);bal=int(rpc.call('eth_getBalance',[EOA,'latest']),16)
  pm=bytes.fromhex(rpc.call('eth_getCode',[PM,'latest'])[2:]);checks['pool_manager']=len(pm)==24009 and sha(pm)==PM_SHA
  if not checks['pool_manager']:blockers.append('POOL_MANAGER_BINDING_MISMATCH')
  tx={'from':EOA,'value':'0x0','data':'0x'+initcode.hex()};estimate=int(rpc.call('eth_estimateGas',[tx]),16)
 except Exception as e:
  blockers.append('RPC_OR_DATA_UNKNOWN:'+str(e));return {'stage':stage,'mode':mode,'checks':checks,'blockers':blockers,'rpc_count':rpc.n,'signer_factory_called':False}
 gas=(estimate*13+9)//10;maxfee=fee*3;cost=gas*maxfee
 checks.update({'nonce_match':ns==np,'estimate_positive':estimate>0,'fee_cap':maxfee<=fee*3,'stage_cap':cost<={'create':CREATE_CAP,'smoke':SMOKE_CAP}.get(stage,0),'native_floor':bal-cost>=FLOOR})
 for k in ('nonce_match','estimate_positive','fee_cap','stage_cap','native_floor'):
  if not checks[k]:blockers.append(k.upper()+'_FAILED')
 predicted=create_address(EOA,ns) if ns==np else None
 utc=time.strftime('%Y-%m-%d',time.gmtime())
 ledger_result=None
 if ledger is None:blockers.append('SHARED_LEDGER_PATH_NOT_CONFIGURED_UNKNOWN')
 else:
  try:ledger_result=parse_ledger(ledger,utc,stage,cost,bal)
  except Stop as e:blockers.append(str(e))
 if stopfile is None or not stopfile.is_file():blockers.append('STOP_FILE_STATUS_UNKNOWN')
 elif stopfile.stat().st_size: blockers.append('STOP_FILE_PRESENT')
 if bundle is None:blockers.append('QUALIFICATION_BUNDLE_NOT_CONFIGURED')
 else:blockers.extend(verify_bundle(bundle,{},stage))
 lock_observation='NOT_CONFIGURED'
 if lock is None:blockers.append('LOCK_PATH_NOT_CONFIGURED')
 else:
  try:
   st=lock.stat(follow_symlinks=False)
   if not stat.S_ISREG(st.st_mode) or lock.is_symlink():blockers.append('LOCK_FILE_INVALID')
   else:lock_observation=f'EXISTS_DEV_{st.st_dev}_INO_{st.st_ino}_NO_ACQUIRE_READONLY'
  except Exception:blockers.append('LOCK_PATH_UNKNOWN')
 sample_ns=time.time_ns();snapshot={'sample_unix_ns':sample_ns,'block_number':n0,'block_hash':blockhash,'nonce':ns,'base_fee':fee,'balance':bal}
 result={'stage':stage,'mode':mode,'authorization':auth,'source_sha256':SOURCE_SHA,'runtime_sha256':RUNTIME_SHA,'initcode_sha256':sha(initcode),'chain_id':chain,'syncing':sync,'block_number':n0,'block_hash':blockhash,'base_fee_wei':fee,'nonce_latest':ns,'nonce_pending':np,'balance_wei':bal,'pool_manager_sha256':sha(pm),'estimate_including_l1_claim_not_independently_verified':estimate,'gas_limit_ceil_1_3':gas,'max_fee_per_gas_wei':maxfee,'priority_fee_wei':0,'worst_case_cost_wei':cost,'create_address_predicted_not_deployed':predicted,'checks':checks,'ledger':ledger_result,'lock_observation':lock_observation,'blockers':blockers,'key_read':False,'sign':False,'send':False,'signer_factory_called':False,'rpc_count':rpc.n}
 if not blockers:
  result['unsigned_tx']={'chainId':CHAIN,'nonce':ns,'from':EOA,'to':None,'value':0,'data':'0x'+initcode.hex(),'gas':gas,'maxFeePerGas':maxfee,'maxPriorityFeePerGas':0}
  result['sign_boundary']='BEFORE_SIGNER_FACTORY'
  if mode=='live':
   if signer_factory is None:
    if key_path is None:raise Stop('SIGNER_FACTORY_OR_KEY_REFERENCE_MISSING')
    signer_factory=lambda:safe_signer_factory(key_path,EOA)
   if lock is None or ledger is None:raise Stop('LIVE_REQUIRED_LOCK_OR_LEDGER_MISSING')
   # Actual lock-taking live path is callable in future only; never invoked by this readonly CLI.
   try:
    return execute_live_create(rpc,signer_factory,prepare_create_tx(result,initcode),lock,ledger,stopfile,f'rh-create-{time.time_ns()}')
   except Stop:raise
 return result

def verify_receipt_identity(tx:dict,receipt:dict,canonical_hash:str,expected_from:str,expected_to:str|None,expected_data:str,expected_nonce:int,status:int)->int:
 if receipt.get('blockHash')!=canonical_hash:raise Stop('RECEIPT_REORG_OR_NONCANONICAL')
 if tx.get('from','').lower()!=expected_from.lower() or (tx.get('to') or None)!=(expected_to or None) or int(tx.get('nonce','0x0'),16)!=expected_nonce or int(tx.get('value','0x0'),16)!=0 or tx.get('input',tx.get('data','0x')).lower()!=expected_data.lower():raise Stop('CANONICAL_TX_IDENTITY_MISMATCH')
 if int(receipt.get('status','0x0'),16)!=status:raise Stop('RECEIPT_STATUS_UNEXPECTED')
 fee=int(receipt['gasUsed'],16)*int(receipt['effectiveGasPrice'],16)
 return fee

def canonical_wait(read:Callable[[str,list],Any],txhash:str,timeout_s=60.0,max_reads=60,sleeper=time.sleep)->dict:
 start=time.monotonic();overall=start+timeout_s;receipt_deadline=min(start+15.0,overall);reads=0;receipt=None
 while time.monotonic()<receipt_deadline and reads<max_reads:
  receipt=read('eth_getTransactionReceipt',[txhash]);reads+=1
  if receipt is not None:break
  sleeper(min(.3,max(0,receipt_deadline-time.monotonic())))
 if receipt is None:raise Stop('RECEIPT_NULL_15S_UNKNOWN_NO_RETRY')
 while time.monotonic()<overall and reads+3<=max_reads:
  tx=read('eth_getTransactionByHash',[txhash]);reads+=1
  block=read('eth_getBlockByNumber',[receipt['blockNumber'],False]);reads+=1
  head=read('eth_blockNumber',[]);reads+=1
  rb=int(receipt['blockNumber'],16);hn=int(head,16)
  if block.get('hash')!=receipt.get('blockHash'):raise Stop('RECEIPT_REORG_OR_NONCANONICAL')
  if hn-rb+1>=15:return {'receipt':receipt,'tx':tx,'receipt_block':block,'head_number':hn,'reads':reads}
  sleeper(.3)
 raise Stop('CANONICAL_15_CONFIRMATIONS_UNKNOWN_NO_RETRY')

def execute_live_create(rpc:ReadRpc, signer_factory:Callable[[],Signer], tx:dict, lock_path:Path, ledger_path:Path, stop_path:Path, reservation_id:str, envelope_sha:str=R2_SHA, submit:SubmitTransport|None=None)->dict:
 """Future live-only path. Caller must pass all verified stage authorization before entry."""
 if lock_path!=Path('/home/ubuntu/ohio_research/probe-wallet.lock'):raise Stop('LOCK_PATH_NOT_AUTHORIZED')
 if stop_path!=Path('/home/ubuntu/ohio_research/control/PROBE_STOP'):raise Stop('STOP_PATH_NOT_AUTHORIZED')
 if not lock_path.is_file() or lock_path.is_symlink():raise Stop('LOCK_FILE_INVALID')
 st=lock_path.stat(follow_symlinks=False);fd=os.open(lock_path,os.O_RDWR|getattr(os,'O_NOFOLLOW',0));held=os.fdopen(fd,'r+b')
 try:
  fst=os.fstat(fd)
  if (st.st_dev,st.st_ino)!=(fst.st_dev,fst.st_ino) or not stat.S_ISREG(fst.st_mode):raise Stop('LOCK_INODE_CHANGED')
  try:fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
  except BlockingIOError:raise Stop('LOCK_BUSY_NO_SIGNER') from None
  if stop_path.exists():raise Stop('STOP_FILE_PRESENT')
  # Six fresh local-node reads at most. Evidence collection interval is disabled only for this future lock-held burst.
  burst_started_ns=time.time_ns();fresh=ReadRpc(rpc.out,url=RPC_URL,limit=6,interval=0)
  chain=int(fresh.call('eth_chainId',[]),16);sync=fresh.call('eth_syncing',[]);block=fresh.call('eth_getBlockByNumber',['latest',False]);latest=int(fresh.call('eth_getTransactionCount',[EOA,'latest']),16);pending=int(fresh.call('eth_getTransactionCount',[EOA,'pending']),16);balance=int(fresh.call('eth_getBalance',[EOA,'latest']),16)
  snap={'sample_unix_ns':burst_started_ns,'block_number':int(block['number'],16),'nonce':int(tx['nonce'])}
  check_fresh(snap,latest,pending,block,balance,chain,time.time_ns())
  if sync is not False or latest!=int(tx['nonce']):raise Stop('FRESH_CHAIN_NONCE_OR_SYNC_CHANGED')
  basefee=int(block['baseFeePerGas'],16);maxfee=basefee*3;gas=int(tx['gas']);cost=gas*maxfee
  if cost>CREATE_CAP or balance-cost<FLOOR:raise Stop('FRESH_FEE_OR_NATIVE_CAP_FAILED')
  tx={**tx,'nonce':latest,'maxFeePerGas':maxfee,'maxPriorityFeePerGas':0}
  # Reserve before key access. Existing ledger is parsed; unknown/noncanonical history blocks.
  state=parse_ledger(ledger_path,time.strftime('%Y-%m-%d',time.gmtime()),'create',cost,balance)
  append_json(ledger_path,{'event':'reserve','id':reservation_id,'utc_day':time.strftime('%Y-%m-%d',time.gmtime()),'max_cost_wei':cost,'envelope_sha256':envelope_sha,'stage':'create','nonce':latest,'status':'PENDING'})
  try:
   signer=signer_factory()
   if signer.address.lower()!=EOA.lower():raise Stop('SIGNER_ADDRESS_MISMATCH')
   raw=signer.sign_transaction(tx)
   txhash=(submit or SubmitTransport()).submit_once(raw)
   settled=canonical_wait(rpc.call,txhash)
   receipt=settled['receipt'];onchain=settled['tx'];expected=create_address(EOA,latest)
   fee=verify_receipt_identity(onchain,receipt,settled['receipt_block']['hash'],EOA,None,tx['data'],latest,1)
   if fee>cost:raise Stop('ACTUAL_FEE_EXCEEDS_RESERVED_MAX')
   if receipt.get('contractAddress','').lower()!=expected.lower():raise Stop('CREATE_ADDRESS_RECEIPT_MISMATCH')
   after_nonce=int(rpc.call('eth_getTransactionCount',[EOA,'latest']),16);after_balance=int(rpc.call('eth_getBalance',[EOA,'latest']),16)
   if after_nonce!=latest+1 or balance-after_balance!=fee:raise Stop('CLOSEOUT_NONCE_OR_BALANCE_DELTA_MISMATCH')
   code=bytes.fromhex(rpc.call('eth_getCode',[expected,'latest'])[2:])
   owner='0x'+bytes.fromhex(rpc.call('eth_call',[{'to':expected,'data':'0x8da5cb5b'},'latest'])[2:])[-20:].hex()
   pm='0x'+bytes.fromhex(rpc.call('eth_call',[{'to':expected,'data':'0xdc4c90d3'},'latest'])[2:])[-20:].hex()
   if sha(code)!=RUNTIME_SHA or owner.lower()!=EOA.lower() or pm.lower()!=PM.lower():raise Stop('DEPLOYED_CODE_OWNER_PM_CLOSEOUT_MISMATCH')
   append_json(ledger_path,{'event':'settle','id':reservation_id,'actual_fee_wei':fee,'reverted':False,'tx_hash':txhash,'receipt_block':int(receipt['blockNumber'],16)})
   return {'tx_hash':txhash,'receipt':receipt,'canonical_confirmations':int(settled['head_number'])-int(receipt['blockNumber'],16)+1,'fee_wei':fee,'contract':expected,'runtime_sha256':sha(code),'owner':owner,'pool_manager':pm}
  except Exception as exc:
   append_json(ledger_path,{'event':'stop','id':reservation_id,'reason':type(exc).__name__,'status':'UNKNOWN_NO_RETRY'})
   raise
 finally:
  held.close()

def main()->int:
 ap=argparse.ArgumentParser();ap.add_argument('--stage',choices=['create','smoke','arb'],required=True);ap.add_argument('--mode',choices=['readonly','live'],default='readonly');ap.add_argument('--authorization',type=Path);ap.add_argument('--key-file',type=Path);ap.add_argument('--out',type=Path,required=True);ap.add_argument('--initcode',type=Path,required=True);ap.add_argument('--bundle',type=Path);ap.add_argument('--ledger',type=Path);ap.add_argument('--lock',type=Path);ap.add_argument('--stop-file',type=Path)
 a=ap.parse_args()
 if a.mode=='live' and (a.authorization is None or a.key_file is None):print('BLOCKED:STANDING_AUTH_OR_KEY_REFERENCE_MISSING');return 2
 a.out.mkdir(parents=True,exist_ok=False)
 try:
  b=a.initcode.read_bytes();rpc=ReadRpc(a.out);r=prepare_create(a.out,rpc,b,stage=a.stage,mode=a.mode,bundle=a.bundle,ledger=a.ledger,lock=a.lock,stopfile=a.stop_file,authorization=a.authorization,key_path=a.key_file)
  atomic_evidence(a.out/'result.json',(json.dumps(r,sort_keys=True,indent=2)+'\n').encode())
  print(json.dumps({'stage':a.stage,'mode':a.mode,'blockers':r['blockers'],'rpc_count':r['rpc_count'],'signer_factory_called':False,'key_read':False,'sign':False,'send':False},sort_keys=True))
  return 0 if not r['blockers'] else 2
 except Stop as e:print('STOP:'+str(e)+';key_read=false;sign=false;send=false');return 2
if __name__=='__main__':raise SystemExit(main())
