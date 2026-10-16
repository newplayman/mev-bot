#!/usr/bin/env python3
"""R2-locked empty-leg early-revert sender; network use is only through ReadRpc/OfficialSubmit."""
from __future__ import annotations
import argparse, hashlib, json, os, re, stat, time, uuid, urllib.request, urllib.error
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable
import create_entrypoint as ce
import native_wei as nw
import r2_sender as rs
import head_gate as hg

AUTHOR='01a13b70-334d-7e31-b459-41195823c178'
SOURCE_MANIFEST='SOURCE-MANIFEST-T045-FINAL.json'
GAS_INTERPRETATION_EVIDENCE='gas-interpretation-evidence.json'
WETH='0x0bd7d308f8e1639fab988df18a8011f41eacad73'
MORPHO='0x9D53d5E3bd5E8d4Cbfa6DB1ca238AEA02E651010'
NODE_INTERFACE='0x00000000000000000000000000000000000000C8'
EXEC_SELECTOR='0xac832dd5'
EXEC_SIGNATURE='executeArbN(((uint8,address,bytes,address,address,bool,uint160,uint256)[],address,uint256,uint256,uint256,uint256))'
MAX_SMOKE=30_000_000_000_000
PRODUCTION_LEDGER=Path('/home/ubuntu/ohio_research/rh-native-wei-ledger.jsonl')
PRODUCTION_LOCK=Path('/home/ubuntu/ohio_research/probe-wallet.lock')
CALLDATA_TEMPLATE_RULES={
 'function_signature':EXEC_SIGNATURE,'selector':EXEC_SELECTOR,'tuple_layout':'single_dynamic_tuple_empty_legs',
 'legs':0,'quote_token':WETH,'amount_in_wei':1,'min_profit_wei':20_000_000_000_000,
 'deadline_delta_seconds':60,'max_block_delta':1,'value_wei':0,'external_calls':0,
 'destination':'verified_deployment_evidence_address','identity':'probe_eoa_from_frozen_runtime',
 'profit_unit':'wei_of_WETH_18_decimals'
}
CROSS_SENDER_RULES={
 'schema':'rh-cross-sender-ledger-reconcile/v1','chain_id':4663,'deployer':'probe_eoa',
 'current_head':'same_process_canonical_header','nonce':'latest_equals_pending',
 'required_counters':{'open_intents':0,'unknown_unresolved':0,'uncovered_nonces':0},
 'sources':['family_archive','sender_fresh_rpc'],
 'sender_rpc_count_semantics':'observed_logical_requests_with_source_hash_no_limit','unknown_policy':'fail_closed'
}

def canonical_sha(value:Any)->str:
 return sha(json.dumps(value,sort_keys=True,separators=(',',':')).encode())

def calldata_template_sha()->str:return canonical_sha(CALLDATA_TEMPLATE_RULES)
def cross_sender_rules_sha()->str:return canonical_sha(CROSS_SENDER_RULES)

class SmokeBlocked(Exception): pass
class RpcError(Exception):
 def __init__(self,method:str,error:dict):self.method=method;self.error=error;super().__init__(method+':'+str(error.get('message','RPC_ERROR')))

def sha(b:bytes)->str:return hashlib.sha256(b).hexdigest()
def hash_file(p:Path)->str:return sha(p.read_bytes())
def word(n:int)->bytes:
 if n<0 or n>=2**256:raise SmokeBlocked('ABI_UINT_RANGE')
 return n.to_bytes(32,'big')
def addrword(a:str)->bytes:
 if not isinstance(a,str) or not re.fullmatch(r'0x[0-9a-fA-F]{40}',a):raise SmokeBlocked('ADDRESS_WIDTH_INVALID')
 return bytes(12)+bytes.fromhex(a[2:])
def inthex(v:Any)->int:
 if not isinstance(v,str) or not re.fullmatch(r'0x[0-9a-fA-F]+',v):raise SmokeBlocked('RPC_HEX_INVALID')
 return int(v,16)
def decode_word(v:str)->int:
 if not isinstance(v,str) or not re.fullmatch(r'0x[0-9a-fA-F]{64}',v):raise SmokeBlocked('CALL_WORD_INVALID')
 return int(v,16)
def decode_addr(v:str)->str:return '0x'+decode_word(v).to_bytes(32,'big')[-20:].hex()
def selector(sig:str)->str:
 from Crypto.Hash import keccak
 k=keccak.new(digest_bits=256);k.update(sig.encode());return '0x'+k.hexdigest()[:8]
def encode_smoke_calldata(*,timestamp:int,block_number:int)->str:
 if selector(EXEC_SIGNATURE)!=EXEC_SELECTOR:raise SmokeBlocked('EXEC_SELECTOR_SOURCE_BINDING_MISMATCH')
 # ABI: one dynamic tuple; six tuple head words, followed by an empty Leg[] tail.
 tuple_head=word(6*32)+addrword(WETH)+word(1)+word(20_000_000_000_000)+word(timestamp+60)+word(block_number+1)
 args=word(32)+tuple_head+word(0)
 return '0x'+EXEC_SELECTOR[2:]+args.hex()

def validate_dynamic_calldata(*,calldata:str,timestamp:int,block_number:int,to:str,value_wei:int=0)->dict:
 if type(timestamp) is not int or timestamp<=0 or type(block_number) is not int or block_number<0:raise SmokeBlocked('DYNAMIC_BLOCK_TIME_UNKNOWN')
 if value_wei!=0 or not isinstance(to,str) or not re.fullmatch(r'0x[0-9a-fA-F]{40}',to):raise SmokeBlocked('SMOKE_IDENTITY_OR_VALUE_INVALID')
 expected=encode_smoke_calldata(timestamp=timestamp,block_number=block_number)
 if calldata!=expected:raise SmokeBlocked('DYNAMIC_CALLDATA_CONSTRUCTION_MISMATCH')
 decoded=decode_smoke_calldata(calldata)
 if decoded!={'legs':0,'quote':WETH.lower(),'amount_in':1,'min_profit':20_000_000_000_000,'deadline':timestamp+60,'max_block_number':block_number+1}:
  raise SmokeBlocked('SMOKE_FIXED_CALLDATA_FIELDS_MISMATCH')
 return {'block_number':block_number,'timestamp':timestamp,'deadline':timestamp+60,'max_block_number':block_number+1,
         'calldata_sha256':sha(bytes.fromhex(calldata[2:])),'selector':EXEC_SELECTOR,'legs':0,'value_wei':0,
         'destination':to.lower(),'external_calls':0,'decoded':decoded}
def decode_smoke_calldata(data:str)->dict:
 if not isinstance(data,str) or not data.startswith('0x'+EXEC_SELECTOR[2:]):raise SmokeBlocked('CALLDATA_SELECTOR_MISMATCH')
 b=bytes.fromhex(data[2:]);base=4
 if len(b)<4+8*32:raise SmokeBlocked('CALLDATA_TRUNCATED')
 outer=int.from_bytes(b[base:base+32],'big');t=base+outer
 if outer!=32 or t+7*32>len(b):raise SmokeBlocked('CALLDATA_TUPLE_OFFSET_INVALID')
 legs_off=int.from_bytes(b[t:t+32],'big');quote='0x'+b[t+32+12:t+64].hex();amount=int.from_bytes(b[t+64:t+96],'big');min_profit=int.from_bytes(b[t+96:t+128],'big');deadline=int.from_bytes(b[t+128:t+160],'big');max_block=int.from_bytes(b[t+160:t+192],'big')
 arr=t+legs_off
 if legs_off!=6*32 or arr+32>len(b):raise SmokeBlocked('CALLDATA_LEGS_OFFSET_INVALID')
 count=int.from_bytes(b[arr:arr+32],'big')
 if count!=0 or arr+32!=len(b):raise SmokeBlocked('CALLDATA_NOT_EMPTY_LEGS_CANONICAL')
 return {'legs':count,'quote':quote,'amount_in':amount,'min_profit':min_profit,'deadline':deadline,'max_block_number':max_block}
def intrinsic_gas(data:str)->int:
 b=bytes.fromhex(data[2:]);return 21_000+sum(4 if x==0 else 16 for x in b)

def encode_node_interface(to:str,data:str)->str:
 evidence=Path(__file__).with_name('node-interface-abi-evidence.json')
 try: proof=json.loads(evidence.read_text())
 except Exception: raise SmokeBlocked('NODE_INTERFACE_ABI_EVIDENCE_MISSING') from None
 source=Path(__file__).with_name('evidence')/'NodeInterface.sol';provenance=Path(__file__).with_name('evidence')/'manifest.json'
 if not source.is_file() or not provenance.is_file():raise SmokeBlocked('NODE_INTERFACE_SOURCE_EVIDENCE_MISSING')
 pm=json.loads(provenance.read_text());sig='gasEstimateL1Component(address,bool,bytes)';source_sha=hash_file(source)
 if proof.get('state')!='VERIFIED' or proof.get('signature')!=sig or proof.get('source_sha256')!=source_sha or source_sha!='f42de11ff893d17ed7e490094f4d21730f9720a93dbb6e190de35a7e9481d752' or pm.get('commit')!='67487333202561b74492d07de62a4f56be28560e' or pm.get('source_sha256')!=source_sha or proof.get('provenance_sha256')!=hash_file(provenance):raise SmokeBlocked('NODE_INTERFACE_ABI_PROOF_BINDING_INVALID')
 if proof.get('return_types')!=['uint64','uint256','uint256'] or proof.get('virtual_rpc')!=NODE_INTERFACE or proof.get('contract_creation') is not False:raise SmokeBlocked('NODE_INTERFACE_ABI_SIGNATURE_INVALID')
 if not re.fullmatch(r'0x[0-9a-fA-F]{40}',to):raise SmokeBlocked('NODE_INTERFACE_TO_INVALID')
 computed=selector(sig)
 if computed!=proof.get('selector') or computed!='0x77d488a2':raise SmokeBlocked('NODE_INTERFACE_SELECTOR_EVIDENCE_MISMATCH')
 # ABI encoding for (address to, bool contractCreation, bytes data): three head words.
 if not isinstance(data,str) or not re.fullmatch(r'0x(?:[0-9a-fA-F]{2})*',data):raise SmokeBlocked('NODE_INTERFACE_DATA_INVALID')
 raw=bytes.fromhex(data[2:]);payload=addrword(to)+word(0)+word(96)+word(len(raw))+raw;payload+=bytes((-len(raw))%32)
 result=computed+payload.hex();body=bytes.fromhex(result[10:])
 if body[12:32]!=bytes.fromhex(to[2:]) or body[32:64]!=bytes(32) or int.from_bytes(body[64:96],'big')!=96:raise SmokeBlocked('NODE_INTERFACE_ENCODING_SELF_CHECK_FAILED')
 return result

def exclusive(path:Path,data:bytes)->None:
 fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL|getattr(os,'O_NOFOLLOW',0),0o600)
 with os.fdopen(fd,'wb') as f:f.write(data);f.flush();os.fsync(f.fileno())

class ReadRpc:
 def __init__(self,out:Path,*,post:Callable|None=None,budget:dict|None=None):
  self.out=out;self.post=post;self._budget=budget or {'calls':0};self.last=0.0
 @property
 def calls(self):return self._budget['calls']
 def receipt_scope(self,limit:int=60):return ReadRpc(self.out,post=self.post,budget=self._budget)
 def call(self,method:str,params:list[Any])->Any:
  if method=='eth_sendRawTransaction':raise SmokeBlocked('READ_ONLY_SEND_METHOD_FORBIDDEN')
  return self._call(method,params,allow_error=False)
 def expected_error(self,method:str,params:list[Any],reason:str)->dict:
  v=self._call(method,params,allow_error=True)
  if not isinstance(v,RpcError):raise SmokeBlocked('EXPECTED_REVERT_DID_NOT_REVERT')
  msg=str(v.error.get('message',''))
  if reason not in msg:raise SmokeBlocked('EXPECTED_ESTIMATE_REASON_MISMATCH')
  return v.error
 def _call(self,method,params,allow_error):
  self._budget['calls']+=1;i=self._budget['calls'];req={'jsonrpc':'2.0','id':i,'method':method,'params':params};body=json.dumps(req,separators=(',',':')).encode();stem=f'rpc-{i:03d}-{uuid.uuid4().hex}'
  exclusive(self.out/(stem+'-request.json'),body);exclusive(self.out/(stem+'-registration.json'),json.dumps({'attempt':i,'registered_ns':time.time_ns(),'request_sha256':sha(body)},sort_keys=True).encode()+b'\n')
  self.last=time.monotonic();started=time.time_ns();headers={'Content-Type':'application/json','User-Agent':'rh-early-smoke-r2/1.0'}
  try:
   if self.post:status,raw=self.post(rs.RPC_URL,body,headers)
   else:
    q=urllib.request.Request(rs.RPC_URL,data=body,headers=headers,method='POST')
    with urllib.request.urlopen(q,timeout=8) as r:status,raw=r.status,r.read(2*1024*1024+1)
  except urllib.error.HTTPError as e:
   raw=e.read(2*1024*1024+1);self._save(stem,e.code,started,raw);raise SmokeBlocked('RPC_HTTP_'+str(e.code)+'_NO_RETRY') from None
  except Exception as e:
   exclusive(self.out/(stem+'-transport.json'),json.dumps({'type':type(e).__name__,'utc_ns':time.time_ns()}).encode());raise SmokeBlocked('RPC_TRANSPORT_UNKNOWN_NO_RETRY') from None
  self._save(stem,status,started,raw)
  if status!=200 or len(raw)>2*1024*1024:raise SmokeBlocked('RPC_HTTP_OR_SIZE_UNKNOWN_NO_RETRY')
  try:d=json.loads(raw)
  except Exception:raise SmokeBlocked('RPC_JSON_INVALID_NO_RETRY') from None
  if d.get('id')!=i:raise SmokeBlocked('RPC_ID_MISMATCH_NO_RETRY')
  if d.get('error') is not None:
   if allow_error:return RpcError(method,d['error'])
   raise SmokeBlocked('RPC_JSONRPC_ERROR_NO_RETRY')
  if 'result' not in d:raise SmokeBlocked('RPC_RESULT_MISSING_NO_RETRY')
  return d['result']
 def _save(self,stem,status,start,raw):
  exclusive(self.out/(stem+'-response.json'),raw);exclusive(self.out/(stem+'-http.json'),json.dumps({'status':status,'start_ns':start,'end_ns':time.time_ns(),'bytes':len(raw),'sha256':sha(raw)},sort_keys=True).encode()+b'\n')

def call_data4(sig:str,*args:str)->str:
 from Crypto.Hash import keccak
 h=keccak.new(digest_bits=256);h.update(sig.encode());return '0x'+h.hexdigest()[:8]+''.join(a.lower().removeprefix('0x').rjust(64,'0') for a in args)
def call_u256(rpc:ReadRpc,to:str,data:str,block:str)->int:return decode_word(rpc.call('eth_call',[{'to':to,'data':data},block]))
def call_address(rpc:ReadRpc,to:str,data:str,block:str)->str:return decode_addr(rpc.call('eth_call',[{'to':to,'data':data},block]))

class SmokeQualification:
 ROLES=('independent_review','level1_review')
 def __init__(self,manifest:Path|None,binding:dict,*,stage:str='smoke',trusted_root_path:Path|None=None,trusted_root_sha256:str|None=None):self.manifest=manifest;self.binding=binding;self.stage=stage;self.trusted_root_path=trusted_root_path;self.trusted_root_sha256=trusted_root_sha256
 def check(self)->dict:
  reasons=[]
  if self.manifest is None or not self.manifest.is_file():return {'state':'BLOCKED','reasons':['QUALIFICATION_MANIFEST_MISSING']}
  try:m=json.loads(self.manifest.read_text())
  except Exception:return {'state':'BLOCKED','reasons':['QUALIFICATION_MANIFEST_INVALID']}
  if m.get('stage')!=self.stage:reasons.append('QUALIFICATION_STAGE_MISMATCH')
  for k,v in self.binding.items():
   if m.get(k)!=v:reasons.append('QUALIFICATION_BINDING_MISMATCH:'+k)
  roles={};arts=m.get('artifacts')
  if not isinstance(arts,list):arts=[];reasons.append('QUALIFICATION_ARTIFACTS_MISSING')
  for a in arts:
   role=a.get('role') if isinstance(a,dict) else None
   try:
    p=(self.manifest.parent/a['path']).resolve(strict=True);actual=hash_file(p);d=json.loads(p.read_text())
    if a.get('sha256')!=actual:reasons.append('QUALIFICATION_FILE_SHA_MISMATCH:'+str(role))
    if a.get('verdict')!='ACCEPT' or d.get('verdict')!='ACCEPT':reasons.append('QUALIFICATION_VERDICT_NOT_ACCEPT:'+str(role))
    for k,v in self.binding.items():
     if a.get(k)!=v or d.get(k)!=v:reasons.append('QUALIFICATION_REVIEW_BINDING_MISMATCH:'+str(role)+':'+k)
    reviewer=a.get('reviewer_uuid')
    if not reviewer or reviewer==AUTHOR or d.get('reviewer_uuid')!=reviewer:reasons.append('QUALIFICATION_REVIEWER_INVALID:'+str(role))
    try:a['verified_provenance']=ce.verify_review_provenance(p,d,a,author=AUTHOR)
    except ce.RunBlocked as exc:reasons.append(str(exc)+':'+str(role))
    roles[role]=reviewer
   except Exception:reasons.append('QUALIFICATION_ARTIFACT_INVALID:'+str(role))
  required_roles=self.ROLES
  for role in required_roles:
   if role not in roles:reasons.append('QUALIFICATION_ROLE_MISSING:'+role)
  if len(set(roles.get(x) for x in required_roles if x in roles))!=len(required_roles):reasons.append('QUALIFICATION_REVIEWERS_NOT_DISTINCT')
  if self.stage=='smoke':
   try:
    root_sha=hash_file(self.trusted_root_path) if self.trusted_root_path is not None else None
    if root_sha is None or root_sha!=self.trusted_root_sha256:reasons.append('TRUST_ROOT_FILE_SHA_MISMATCH')
    if m.get('trusted_root_path')!=self.trusted_root_path.name or m.get('trusted_root_sha256')!=root_sha:reasons.append('TRUST_ROOT_BINDING_MISMATCH')
   except Exception:reasons.append('TRUST_ROOT_FILE_MISSING')
  elif not self.trusted_root_sha256 or m.get('trusted_root_sha256')!=self.trusted_root_sha256:reasons.append('TRUST_ROOT_NOT_CONFIGURED_OR_MISMATCH')
  if self.stage!='smoke' and m.get('create_stage_qualification_sha256') is None:reasons.append('CREATE_STAGE_QUALIFICATION_MISSING')
  return {'state':'ACCEPT' if not reasons else 'BLOCKED','reasons':reasons,'provenance':[a['verified_provenance'] for a in arts if isinstance(a,dict) and 'verified_provenance' in a]}

class SmokeBundle:
 def __init__(self,root:Path):self.root=root
 def verify(self)->dict:
  manifest_path=self.root/SOURCE_MANIFEST
  try:
   manifest=json.loads(manifest_path.read_text());entries=manifest.get('files');seen=set()
   if manifest.get('self_sha_excluded') is not True or not isinstance(entries,list):raise SmokeBlocked('SOURCE_MANIFEST_SCHEMA_INVALID')
   for item in entries:
    rel=item.get('path') if isinstance(item,dict) else None
    if not isinstance(rel,str) or rel in seen or rel==SOURCE_MANIFEST or Path(rel).is_absolute() or '..' in Path(rel).parts:raise SmokeBlocked('SOURCE_MANIFEST_PATH_INVALID')
    seen.add(rel);fp=(self.root/rel).resolve(strict=True)
    if self.root.resolve() not in fp.parents:raise SmokeBlocked('SOURCE_MANIFEST_PATH_ESCAPE')
    blob=fp.read_bytes()
    if item.get('sha256')!=sha(blob) or item.get('size_bytes')!=len(blob):raise SmokeBlocked('SOURCE_MANIFEST_FILE_BINDING_MISMATCH:'+rel)
   closure=hashlib.sha256(json.dumps(entries,sort_keys=True,separators=(',',':')).encode()).hexdigest()
   if manifest.get('source_closure_sha256')!=closure:raise SmokeBlocked('SOURCE_MANIFEST_CLOSURE_SHA_MISMATCH')
  except SmokeBlocked:raise
  except Exception:raise SmokeBlocked('SOURCE_MANIFEST_INVALID') from None
  names=['early_smoke.py','early_smoke_entry.py','early-smoke-config.json','create_entrypoint.py','native_wei.py','native_ledger_rebuild.py','r2_sender.py','head_gate.py','runtime-config.json','ArbExecutorV3.sol','runtime.bin','initcode.bin','storage-layout.json','node-interface-abi-evidence.json','REVIEW-T1-RH-STANDING-R2-20261014T1935Z.md']
  if Path(__file__).resolve()!=(self.root/'early_smoke.py').resolve():raise SmokeBlocked('EARLY_SMOKE_IMPORTED_MODULE_PATH_MISMATCH')
  actual={n:hash_file(self.root/n) for n in names}
  if actual['r2_sender.py']!=nw.SENDER_SHA:raise SmokeBlocked('CREATE_MODULE_SHA_MISMATCH')
  if actual['ArbExecutorV3.sol']!=nw.SOURCE_SHA or actual['runtime.bin']!=nw.RUNTIME_SHA or actual['initcode.bin']!=nw.INITCODE_SHA:raise SmokeBlocked('FROZEN_EXECUTOR_SHA_MISMATCH')
  if actual['storage-layout.json']!='8e7720d731f9249075feaabb787f2f169e6313f779237ffe2537cd6b72429731':raise SmokeBlocked('STORAGE_LAYOUT_SHA_MISMATCH')
  layout=json.loads((self.root/'storage-layout.json').read_text())['contracts']['contracts/ArbExecutorV3.sol']['ArbExecutorV3']['storageLayout']['storage']
  slots={x['label']:(int(x['slot']),int(x['offset'])) for x in layout}
  if slots.get('pendingOwner')!=(1,0) or slots.get('paused')!=(1,20) or slots.get('locked')!=(2,0):raise SmokeBlocked('STORAGE_LAYOUT_CONTROL_SLOT_MISMATCH')
  import native_ledger_rebuild as lr
  for name,module in [('create_entrypoint.py',ce),('native_wei.py',nw),('native_ledger_rebuild.py',lr),('r2_sender.py',rs),('head_gate.py',hg)]:
   if Path(module.__file__).resolve()!= (self.root/name).resolve():raise SmokeBlocked('IMPORTED_MODULE_PATH_MISMATCH:'+name)
  cfg=json.loads((self.root/'runtime-config.json').read_text())
  sc=json.loads((self.root/'early-smoke-config.json').read_text())
  if sc.get('files')!={'early_smoke.py':actual['early_smoke.py'],'early_smoke_entry.py':actual['early_smoke_entry.py'],'head_gate.py':actual['head_gate.py'],'native_ledger_rebuild.py':actual['native_ledger_rebuild.py'],'native_wei.py':actual['native_wei.py'],'create_entrypoint.py':actual['create_entrypoint.py'],'node_interface_abi_evidence':actual['node-interface-abi-evidence.json'],'invariant_review':actual['REVIEW-T1-RH-STANDING-R2-20261014T1935Z.md']} or sc.get('node_interface_abi_state')!='VERIFIED_FROM_OFFICIAL_SOURCE_RUNTIME_UNKNOWN' or sc.get('node_interface_selector')!='0x77d488a2' or sc.get('simulation_method')!='eth_simulateV1' or sc.get('head_bounds')!={'prepare_advance_max_blocks':30,'pre_sign_header_max_age_seconds':5,'execution_head_max_age_seconds':30} or sc.get('read_rpc_policy')!={'max_requests':None,'minimum_spacing_seconds':0} or sc.get('head_policy')!={'create':'latest_pre_sign','early_smoke':'latest_pre_sign','arb':'strict_prepared_snapshot'} or sc.get('runtime_sha256')!=nw.RUNTIME_SHA or sc.get('source_sha256')!=nw.SOURCE_SHA or sc.get('initcode_sha256')!=nw.INITCODE_SHA or sc.get('calldata_template_sha256')!=calldata_template_sha() or sc.get('cross_sender_rules_sha256')!=cross_sender_rules_sha():raise SmokeBlocked('SMOKE_CONFIG_BINDING_MISMATCH')
  gas_evidence=self.root/GAS_INTERPRETATION_EVIDENCE
  if sc.get('intrinsic_gas_relation')!='includes_intrinsic' or sc.get('all_in_upper_gas_units')!=120000 or sc.get('gas_interpretation_evidence')!=GAS_INTERPRETATION_EVIDENCE or not gas_evidence.is_file() or sc.get('gas_interpretation_evidence_sha256')!=hash_file(gas_evidence):raise SmokeBlocked('SMOKE_GAS_EVIDENCE_PIN_MISMATCH')
  if cfg.get('files',{}).get('entrypoint')!=actual['create_entrypoint.py'] or cfg.get('files',{}).get('native_wei')!=actual['native_wei.py'] or cfg.get('files',{}).get('ledger_rebuild')!=actual['native_ledger_rebuild.py'] or cfg.get('files',{}).get('r2_sender')!=actual['r2_sender.py'] or cfg.get('files',{}).get('head_gate_policy')!=actual['head_gate.py'] or cfg.get('head_policy')!={'create':'latest_pre_sign','arb':'strict_prepared_snapshot'}:raise SmokeBlocked('FROZEN_RUNTIME_CONFIG_MISMATCH')
  return {'files':actual,'runtime_config_sha256':hash_file(self.root/'runtime-config.json'),'smoke_config_sha256':hash_file(self.root/'early-smoke-config.json'),'early_bundle_sha256':actual['early_smoke.py'],'entry_sha256':actual['early_smoke_entry.py']}

class StageAssets:
 def __init__(self,path:Path):self.path=path
 def load(self)->dict:
  if not self.path.is_file():raise SmokeBlocked('ASSET_PROBE_PLAN_MISSING')
  d=json.loads(self.path.read_text())
  if d.get('schema')!='rh-early-smoke-asset-probes/v1' or d.get('complete') is not True:raise SmokeBlocked('ASSET_PROBE_PLAN_NOT_COMPLETE')
  for key in ('tokens','allowances','debts'):
   if not isinstance(d.get(key),list):raise SmokeBlocked('ASSET_PROBE_LIST_MISSING:'+key)
  return d
 def sample(self,rpc:ReadRpc,contract:str,block:str,plan:dict)->dict:
  values={'tokens':{},'allowances':{},'debts':{}}
  if len(plan['tokens'])+len(plan['allowances'])+len(plan['debts'])>32:raise SmokeBlocked('ASSET_PROBE_PLAN_COUNT_LIMIT')
  for token in plan['tokens']:
   addr=token
   if not re.fullmatch(r'0x[0-9a-fA-F]{40}',addr):raise SmokeBlocked('ASSET_TOKEN_ADDRESS_INVALID')
   key=addr.lower();values['tokens'][key]=call_u256(rpc,addr,call_data4('balanceOf(address)',contract[2:]),block)
  for item in plan['allowances']:
   token=item['token'];spender=item['spender'];key=token.lower()+':'+spender.lower()
   values['allowances'][key]=call_u256(rpc,token,call_data4('allowance(address,address)',contract[2:],spender[2:]),block)
  for item in plan['debts']:
   target=item['target'];data=item['calldata'];key=item['id']
   if item.get('block_number')!=int(block,16):raise SmokeBlocked('DEBT_PROBE_BLOCK_MISMATCH')
   values['debts'][key]=call_u256(rpc,target,data,block)
  return values

class GasPlan:
 def __init__(self,path:Path):self.path=path
 def evaluate(self,plan:dict,*,block_number:int,block_hash:str,timestamp:int,base_fee:int,to:str,calldata:str,simulation:dict,ni:dict,estimate_error:dict,allow_mock_review:bool=False,max_fee_per_gas_override:int|None=None)->dict:
  if plan.get('schema')!='rh-early-smoke-gas-plan/v1':raise SmokeBlocked('GAS_PLAN_SCHEMA_INVALID')
  if not isinstance(to,str) or not re.fullmatch(r'0x[0-9a-fA-F]{40}',to) or int(to,16)==0:raise SmokeBlocked('CURRENT_DESTINATION_INVALID')
  dynamic=validate_dynamic_calldata(calldata=calldata,timestamp=timestamp,block_number=block_number,to=to,value_wei=0)
  gas_rules=plan.get('gas_rules')
  expected={'calldata_template_sha256':calldata_template_sha(),'gas_rules_sha256':canonical_sha(gas_rules) if isinstance(gas_rules,dict) else None,
            'runtime_sha256':nw.RUNTIME_SHA,'candidate_source_sha256':{'early_smoke.py':hash_file(Path(__file__)),'create_entrypoint.py':hash_file(Path(ce.__file__))}}
  for k,v in expected.items():
   if plan.get(k)!=v:raise SmokeBlocked('GAS_PLAN_BINDING_MISMATCH:'+k)
  rules=gas_rules
  if not isinstance(rules,dict):raise SmokeBlocked('GAS_RULES_MISSING')
  fixed={'gas_limit_formula':'ceil(all_in_upper_gas_units*13/10)','max_fee_formula':'3*base_fee_wei','smoke_cap_wei':MAX_SMOKE,'create_cap_wei':nw.CREATE_CAP,'day_cap_wei':nw.DAY_CAP,'envelope_cap_wei':nw.ENVELOPE_CAP,'native_floor_wei':nw.NATIVE_FLOOR}
  if set(rules)!=set(fixed)|{'trace_gas_relation_to_intrinsic','relation_evidence_sha256','all_in_upper_gas_units'} or any(rules.get(k)!=v for k,v in fixed.items()):raise SmokeBlocked('GAS_RULE_OR_WEI_CAP_MISMATCH')
  relation=rules.get('trace_gas_relation_to_intrinsic');upper=rules.get('all_in_upper_gas_units')
  evidence_path=Path(__file__).with_name(GAS_INTERPRETATION_EVIDENCE)
  try:evidence=json.loads(evidence_path.read_text());evidence_sha=hash_file(evidence_path)
  except Exception:raise SmokeBlocked('GAS_INTERPRETATION_EVIDENCE_UNKNOWN') from None
  if relation!='includes_intrinsic' or rules.get('relation_evidence_sha256')!=evidence_sha or evidence.get('schema')!='rh-smoke-gas-interpretation-evidence/v1' or evidence.get('eth_simulateV1_intrinsic_included') is not True:raise SmokeBlocked('TRACE_INTRINSIC_RELATION_UNKNOWN')
  if type(upper) is not int or upper!=120000:raise SmokeBlocked('GAS_UPPER_BOUND_INVALID')
  review_path=plan.get('gas_bound_review_path');review_sha=plan.get('gas_bound_review_sha256')
  if not isinstance(review_path,str) or not review_sha:raise SmokeBlocked('GAS_BOUND_REVIEW_MISSING')
  try:
   rp=(self.path.parent/review_path).resolve(strict=True);actual_review_sha=hash_file(rp);review=json.loads(rp.read_text())
  except Exception:raise SmokeBlocked('GAS_BOUND_REVIEW_FILE_UNKNOWN') from None
  if actual_review_sha!=review_sha:raise SmokeBlocked('GAS_BOUND_REVIEW_SHA_MISMATCH')
  static={'candidate_source_sha256':expected['candidate_source_sha256'],'calldata_template_sha256':expected['calldata_template_sha256'],
          'gas_rules_sha256':expected['gas_rules_sha256'],'runtime_sha256':nw.RUNTIME_SHA,'gas_rules':rules}
  if any(review.get(k)!=v for k,v in static.items()):raise SmokeBlocked('GAS_BOUND_REVIEW_BINDING_MISMATCH')
  plan_metadata={'schema','gas_bound_review_path','gas_bound_review_sha256','art_git_commit','art_review_path'}
  review_metadata={'verdict','author_uuid','reviewer_uuid','executor_pid','executor_dispatch_path','executor_dispatch_sha256','executor_output_path','executor_output_sha256'}
  if allow_mock_review:review_metadata.add('unit_test_only')
  if set(plan)-set(static)-plan_metadata or set(review)-set(static)-review_metadata:raise SmokeBlocked('GAS_REVIEW_STATIC_FIELDS_ONLY')
  if allow_mock_review:
   if review.get('verdict')!='MOCK_ACCEPT' or review.get('unit_test_only') is not True:raise SmokeBlocked('MOCK_GAS_REVIEW_NOT_TEST_FIXTURE')
   provenance={'unit_test_only':True,'review_sha256':actual_review_sha}
  else:
   if review.get('verdict')!='ACCEPT':raise SmokeBlocked('GAS_BOUND_REVIEW_NOT_TRUSTED_ACCEPT')
   try:provenance=ce.verify_review_provenance(rp,review,plan,author=AUTHOR)
   except ce.RunBlocked as exc:raise SmokeBlocked(str(exc)) from None
  # Only the current program's RPC results supply block/gas/fees; reviews bind rules.
  if type(block_number) is not int or block_number<0 or not isinstance(block_hash,str) or not re.fullmatch(r'0x[0-9a-fA-F]{64}',block_hash):raise SmokeBlocked('CURRENT_GAS_BLOCK_UNKNOWN')
  if simulation.get('reason')!='BAD_LEG_COUNT' or simulation.get('status')!=0 or simulation.get('logs')!=[] or type(simulation.get('gas_used')) is not int or simulation['gas_used']<=0:raise SmokeBlocked('CURRENT_SIMULATION_NOT_EXPECTED_EARLY_REVERT')
  if estimate_error.get('reason')!='BAD_LEG_COUNT':raise SmokeBlocked('ESTIMATE_GAS_REASON_UNKNOWN')
  if (ni.get('abi_verified') is not True or ni.get('selector')!='0x77d488a2' or ni.get('abi_source_sha256')!='f42de11ff893d17ed7e490094f4d21730f9720a93dbb6e190de35a7e9481d752' or ni.get('return_bytes')!=96 or ni.get('return_types')!=['uint64','uint256','uint256'] or
      any(type(ni.get(k)) is not int for k in ('l1_gas_units','base_fee','l1_base_fee_estimate'))):raise SmokeBlocked('NODE_INTERFACE_VALUE_UNKNOWN')
  if any(ni[k]<0 for k in ('l1_gas_units','base_fee','l1_base_fee_estimate')):raise SmokeBlocked('NODE_INTERFACE_VALUE_UNKNOWN')
  if type(base_fee) is not int or base_fee<=0 or ni['base_fee']<=0:raise SmokeBlocked('NODE_INTERFACE_BASE_FEE_UNKNOWN')
  zero_l1=(ni['l1_gas_units']==0 and ni['l1_base_fee_estimate']==0)
  if zero_l1:l1_quote_mode='verified_explicit_zero'
  elif ni['l1_gas_units']>0 and ni['base_fee']==base_fee:l1_quote_mode='verified_positive'
  elif ni['l1_gas_units']<=0:raise SmokeBlocked('NODE_INTERFACE_VALUE_UNKNOWN')
  else:raise SmokeBlocked('NODE_INTERFACE_BASE_FEE_MISMATCH')
  intrinsic=intrinsic_gas(calldata);allin=simulation['gas_used']+ni['l1_gas_units']
  if allin>upper:raise SmokeBlocked('CURRENT_GAS_EXCEEDS_REVIEWED_UPPER')
  gas_limit=(upper*13+9)//10;max_fee=3*base_fee if max_fee_per_gas_override is None else max_fee_per_gas_override
  if type(max_fee) is not int or max_fee<base_fee or max_fee>3*base_fee:raise SmokeBlocked('CURRENT_MAX_FEE_OUTSIDE_LATEST_BASE_FEE_RANGE')
  cost=gas_limit*max_fee
  if cost>MAX_SMOKE or cost>nw.DAY_CAP or cost>nw.ENVELOPE_CAP:raise SmokeBlocked('SMOKE_CAP_EXCEEDED')
  return {'simulation_gas':simulation['gas_used'],'intrinsic_gas':intrinsic,'trace_relation':relation,'l1_gas_units':ni['l1_gas_units'],'l1_quote_mode':l1_quote_mode,'node_interface_base_fee_wei':ni['base_fee'],'node_interface_l1_base_fee_estimate_wei':ni['l1_base_fee_estimate'],'all_in_gas_units':allin,'all_in_upper_gas_units':upper,'gas_limit':gas_limit,'base_fee_wei':base_fee,'max_fee_per_gas_wei':max_fee,'cost_cap_wei':cost,'review_provenance':provenance,'gas_rules':rules,'gas_rules_sha256':expected['gas_rules_sha256'],'calldata_template_sha256':expected['calldata_template_sha256'],'dynamic_calldata':dynamic}

class CrossSenderLedger:
 def __init__(self,path:Path):self.path=path
 def verify(self,*,block_number:int,block_hash:str,nonce:int,nonce_pending:int|None=None)->dict:
  if not self.path.is_file():raise SmokeBlocked('CROSS_SENDER_LEDGER_MISSING')
  d=json.loads(self.path.read_text())
  wanted={'schema':'rh-cross-sender-ledger-reconcile/v1','chain_id':nw.CHAIN_ID,'deployer':nw.EOA,'open_intents':0,'unknown_unresolved':0,'uncovered_nonces':0,'verdict':'RECONCILED'}
  for k,v in wanted.items():
   got=d.get(k)
   if isinstance(v,str) and k=='deployer':got=str(got).lower();v=v.lower()
   if got!=v:raise SmokeBlocked('CROSS_SENDER_LEDGER_BINDING_MISMATCH:'+k)
  if type(block_number) is not int or block_number<0 or not isinstance(block_hash,str) or not re.fullmatch(r'0x[0-9a-fA-F]{64}',block_hash):raise SmokeBlocked('CROSS_SENDER_CURRENT_HEADER_UNKNOWN')
  if type(nonce) is not int or nonce<0 or type(nonce_pending) is not int or nonce_pending!=nonce:raise SmokeBlocked('CROSS_SENDER_CURRENT_NONCE_AMBIGUOUS')
  sources=d.get('source_files')
  if not isinstance(sources,list) or not sources or any(not isinstance(x,dict) or not x.get('sha256') for x in sources):raise SmokeBlocked('CROSS_SENDER_LEDGER_SOURCE_SHA_MISSING')
  source_hashes=[]
  sender_rpc_count=0
  for source in sources:
   source_class=source.get('source_class')
   if source_class=='family_archive':
    if source.get('sender_budget_count')!=0 or not source.get('archive_id'):raise SmokeBlocked('CROSS_SENDER_ARCHIVE_PROVENANCE_INVALID')
   elif source_class=='sender_fresh_rpc':
    count=source.get('logical_rpc_count')
    if isinstance(count,bool) or not isinstance(count,int) or count<0:raise SmokeBlocked('CROSS_SENDER_FRESH_PROVENANCE_INVALID')
    sender_rpc_count+=count
   else:raise SmokeBlocked('CROSS_SENDER_SOURCE_CLASS_UNKNOWN')
   try:
    p=(self.path.parent/source['path']).resolve(strict=True);actual=hash_file(p);payload=json.loads(p.read_text())
   except Exception:raise SmokeBlocked('CROSS_SENDER_SOURCE_FILE_UNKNOWN') from None
   if source['sha256']!=actual:raise SmokeBlocked('CROSS_SENDER_SOURCE_SHA_MISMATCH')
   if payload.get('provenance_class')!=source_class:raise SmokeBlocked('CROSS_SENDER_SOURCE_PROVENANCE_MISMATCH')
   if source_class=='family_archive' and payload.get('archive_id')!=source.get('archive_id'):raise SmokeBlocked('CROSS_SENDER_ARCHIVE_ID_MISMATCH')
   if source_class=='sender_fresh_rpc' and payload.get('logical_rpc_count')!=source.get('logical_rpc_count'):raise SmokeBlocked('CROSS_SENDER_FRESH_COUNT_PROVENANCE_MISMATCH')
   source_hashes.append({'path':source['path'],'sha256':actual})
  return {'input_sha256':hash_file(self.path),'rules_sha256':cross_sender_rules_sha(),'sources':source_hashes,'state':'RECONCILED',
          'sender_rpc_count':sender_rpc_count,'family_archive_source_count':sum(1 for x in sources if x.get('source_class')=='family_archive'),
          'block_number':block_number,'block_hash':block_hash.lower(),'nonce_latest':nonce,'nonce_pending':nonce_pending,
          'open_intents':0,'unknown_unresolved':0,'uncovered_nonces':0}

class EarlySmokeCoordinator:
 def __init__(self,*,root:Path,rpc:ReadRpc,gas_plan:Path,asset_plan:Path,deployment_path:Path,cross_sender_ledger:Path,qualification:SmokeQualification,create_qualification:SmokeQualification|None=None,auth_path:Path|None,ledger:nw.NativeWeiLedger,bootstrap:nw.BootstrapProof|None,lock_path:Path,signer_factory:Callable|None,submit:Any,stop:ce.StopUnion,now:Callable=nw.utc_now,lock_factory:Callable|None=None,mock_live:bool=False):
  self.root=root;self.rpc=rpc;self.gas_plan_path=gas_plan;self.asset_plan=StageAssets(asset_plan);self.deployment_path=deployment_path;self.cross_sender_ledger=CrossSenderLedger(cross_sender_ledger);self.qualification=qualification;self.create_qualification=create_qualification;self.auth_path=auth_path;self.ledger=ledger;self.bootstrap=bootstrap;self.lock_path=lock_path;self.signer_factory=signer_factory;self.submit=submit;self.stop=stop;self.now=now;self.lock_factory=lock_factory or (lambda:nw.WalletLock(lock_path));self.mock_live=mock_live;self.reservation=None;self.lock_token=None;self.key_read_state=False
 def _required_bootstrap(self)->nw.BootstrapProof:
  if self.bootstrap is None:self.bootstrap=nw.BootstrapProof.load(self.root/'bootstrap-evidence')
  return self.bootstrap
 def _clock_epoch(self)->float:
  try:
   return time.time() if self.now is nw.utc_now else datetime.strptime(self.now(),'%Y-%m-%dT%H:%M:%SZ').replace(tzinfo=timezone.utc).timestamp()
  except Exception:raise SmokeBlocked('CLOCK_UNKNOWN') from None
 def _latest_pre_sign(self,result:dict,*,phase:str='early_smoke',enforce:bool=False)->tuple[dict,dict]:
  gas=result.get('gas')
  reserve=gas.get('cost_cap_wei') if isinstance(gas,dict) else None
  prepared_max_fee=(gas.get('prepared_max_fee_per_gas_wei',gas.get('max_fee_per_gas_wei')) if isinstance(gas,dict) else None)
  if not isinstance(gas,dict):raise SmokeBlocked('GAS_PLAN_NOT_READY')
  try:
   prepared_block=result.get('block_number');prepared_hash=result.get('block_hash')
   snapshot=hg.read_latest_snapshot(self.rpc,eoa=nw.EOA,prepared_block_number=prepared_block,prepared_block_hash=prepared_hash)
   tag=hex(snapshot['block_number']);h=self.rpc.call('eth_getBlockByNumber',[tag,False])
   if not isinstance(h,dict) or inthex(h.get('number'))!=snapshot['block_number'] or h.get('hash','').lower()!=snapshot['block_hash'].lower():raise SmokeBlocked('PRE_SIGN_DYNAMIC_HEADER_BINDING_UNKNOWN')
   if self.rpc.call('eth_syncing',[]) is not False:raise SmokeBlocked('PRE_SIGN_NODE_SYNCING')
   latest_base_fee=inthex(h['baseFeePerGas']);timestamp=inthex(h['timestamp']);block_number=snapshot['block_number']
   gap=block_number-prepared_block
   if gap<0:raise SmokeBlocked('PRE_SIGN_HEAD_ROLLBACK')
   if gap>30:raise SmokeBlocked('PRE_SIGN_HEAD_ADVANCED_OVER_30_BLOCKS')
   now_epoch=self._clock_epoch()
   head_age=now_epoch-timestamp
   if head_age<0:raise SmokeBlocked('PRE_SIGN_HEADER_FROM_FUTURE')
   if head_age>5:raise SmokeBlocked('PRE_SIGN_HEADER_OVER_5S_OLD')
   if type(prepared_max_fee) is not int or latest_base_fee>prepared_max_fee:raise SmokeBlocked('LATEST_BASE_FEE_EXCEEDS_FROZEN_MAX_FEE')
   effective_max_fee=min(prepared_max_fee,3*latest_base_fee)
   calldata=encode_smoke_calldata(timestamp=timestamp,block_number=block_number)
   dynamic=validate_dynamic_calldata(calldata=calldata,timestamp=timestamp,block_number=block_number,to=result['deployment_address'],value_wei=0)
   tx={'from':nw.EOA,'to':result['deployment_address'],'value':'0x0','data':calldata}
   err=self.rpc.expected_error('eth_estimateGas',[tx,tag],'BAD_LEG_COUNT')
   simulation=extract_simulation(self.rpc.call('eth_simulateV1',[{'blockStateCalls':[{'calls':[tx]}],'validation':False},tag]))
   ni=decode_ni(self.rpc.call('eth_call',[{'to':NODE_INTERFACE,'data':encode_node_interface(result['deployment_address'],calldata)},tag]));ni['abi_verified']=True
   current=GasPlan(self.gas_plan_path).evaluate(json.loads(self.gas_plan_path.read_text()),block_number=block_number,block_hash=h['hash'],timestamp=timestamp,base_fee=latest_base_fee,to=result['deployment_address'],calldata=calldata,simulation=simulation,ni=ni,estimate_error={'reason':'BAD_LEG_COUNT','message':err.get('message','')},allow_mock_review=self.mock_live,max_fee_per_gas_override=effective_max_fee)
   if simulation.get('reason')!='BAD_LEG_COUNT' or simulation.get('status')!=0 or simulation.get('logs')!=[]:raise SmokeBlocked('PRE_SIGN_BAD_LEG_COUNT_SIMULATION_INVALID')
   if reserve is None:raise SmokeBlocked('PREPARED_RESERVE_UNKNOWN')
   current['prepared_max_fee_per_gas_wei']=prepared_max_fee;current['effective_max_fee_per_gas_wei']=effective_max_fee
   if current['cost_cap_wei']>reserve:raise SmokeBlocked('CURRENT_COST_EXCEEDS_PREPARED_RESERVE')
   cross=self.cross_sender_ledger.verify(block_number=block_number,block_hash=h['hash'],nonce=snapshot['nonce_latest'],nonce_pending=snapshot['nonce_pending'])
   if cross['state']!='RECONCILED' or cross['rules_sha256']!=cross_sender_rules_sha():raise SmokeBlocked('PRE_SIGN_CROSS_SENDER_NOT_RECONCILED')
   latest_nonce=inthex(self.rpc.call('eth_getTransactionCount',[nw.EOA,'latest']))
   pending_nonce=inthex(self.rpc.call('eth_getTransactionCount',[nw.EOA,'pending']))
   final_balance=inthex(self.rpc.call('eth_getBalance',[nw.EOA,'latest']))
   if latest_nonce!=result['nonce_latest'] or pending_nonce!=result['nonce_latest'] or latest_nonce!=pending_nonce:raise SmokeBlocked('PRE_SIGN_NONCE_DRIFT')
   if final_balance!=result['native_balance_wei']:raise SmokeBlocked('PRE_SIGN_BALANCE_DRIFT')
   final_header=self.rpc.call('eth_getBlockByNumber',[tag,False])
   if not isinstance(final_header,dict) or final_header.get('number')!=h.get('number') or final_header.get('hash','').lower()!=h['hash'].lower():raise SmokeBlocked('PRE_SIGN_SELECTED_HEADER_REORG')
   snapshot['nonce_latest']=latest_nonce;snapshot['nonce_pending']=pending_nonce;snapshot['balance_wei']=final_balance
   snapshot['head_gap_from_prepared']=gap;snapshot['head_age_seconds']=head_age
   result['prepared_max_fee_per_gas_wei']=prepared_max_fee;result['gas']=current;result['calldata']=calldata
   result['calldata_sha256']=dynamic['calldata_sha256'];result['decoded_calldata']=dynamic['decoded']
   result['block_number']=block_number;result['block_hash']=h['hash'];result['base_fee_wei']=latest_base_fee
   result['dynamic_pre_sign']=dynamic;result['cross_sender_proof']=cross
   result['sign_current_gas']={'block_number':block_number,'block_hash':h['hash'],'timestamp':timestamp,'simulation':simulation,'node_interface':ni,'estimate_error':err}
   if snapshot['nonce_latest']!=snapshot['nonce_pending'] or snapshot['nonce_latest']!=result['nonce_latest']:raise SmokeBlocked('LATEST_PRE_SIGN_GATE_NONCE_CHANGED')
   if snapshot['balance_wei']<nw.NATIVE_FLOOR+current['cost_cap_wei']:raise SmokeBlocked('LATEST_PRE_SIGN_GATE_CURRENT_COST_PLUS_FLOOR')
   decision=hg.evaluate_pre_sign(phase=phase,snapshot=snapshot,prepared_nonce=result['nonce_latest'],prepared_block_number=prepared_block,prepared_sample_end_ns=result['fresh_end_ns'],original_reserve_wei=reserve,native_floor_wei=nw.NATIVE_FLOOR,original_max_fee_per_gas_wei=prepared_max_fee,gas_limit=current['gas_limit'],cost_caps_wei={'stage':nw.SMOKE_CAP,'smoke':nw.SMOKE_CAP,'create':nw.CREATE_CAP,'day':nw.DAY_CAP,'envelope':nw.ENVELOPE_CAP,'prepared_reserve':reserve})
  except hg.HeadGateError as e:raise SmokeBlocked(str(e)) from None
  if enforce and not decision['pass']:raise SmokeBlocked('LATEST_PRE_SIGN_GATE_'+','.join(decision['reasons']))
  return snapshot,decision
 def _final_sign_gate(self,result:dict,prior_snapshot:dict,transaction:dict)->dict:
  """Final RPC sample immediately before signing. Block age uses UTC; elapsed_ns is monotonic diagnostic time."""
  started_mono_ns=time.monotonic_ns()
  try:
   snapshot=hg.read_latest_snapshot(self.rpc,eoa=nw.EOA,prepared_block_number=result['block_number'],prepared_block_hash=result['block_hash'])
  except hg.HeadGateError as e:raise SmokeBlocked('FINAL_SIGN_'+str(e)) from None
  final_header=self.rpc.call('eth_getBlockByNumber',['latest',False])
  if not isinstance(final_header,dict):raise SmokeBlocked('FINAL_SIGN_HEADER_UNKNOWN')
  try:
   final_number=inthex(final_header.get('number'));final_timestamp=inthex(final_header.get('timestamp'));final_base_fee=inthex(final_header.get('baseFeePerGas'))
  except SmokeBlocked:raise SmokeBlocked('FINAL_SIGN_HEADER_FIELDS_UNKNOWN') from None
  final_hash=final_header.get('hash')
  if not re.fullmatch(r'0x[0-9a-fA-F]{64}',str(final_hash)):raise SmokeBlocked('FINAL_SIGN_HEADER_HASH_UNKNOWN')
  if final_number<snapshot['block_number']:raise SmokeBlocked('FINAL_SIGN_HEAD_REGRESSION')
  if final_number!=snapshot['block_number'] or final_hash.lower()!=snapshot['block_hash'].lower():
   canonical=self.rpc.call('eth_getBlockByNumber',[hex(snapshot['block_number']),False])
   if not isinstance(canonical,dict) or canonical.get('number')!=hex(snapshot['block_number']) or canonical.get('hash','').lower()!=snapshot['block_hash'].lower():
    raise SmokeBlocked('FINAL_SIGN_SNAPSHOT_NOT_CANONICAL')
  snapshot={**snapshot,'block_number':final_number,'block_hash':final_hash.lower(),'base_fee_wei':final_base_fee,'timestamp':final_timestamp}
  ended_mono_ns=time.monotonic_ns()
  gap=snapshot['block_number']-result['block_number']
  if gap<0:raise SmokeBlocked('FINAL_SIGN_HEAD_ROLLBACK')
  if gap>30:raise SmokeBlocked('FINAL_SIGN_HEAD_ADVANCED_OVER_30_BLOCKS')
  try:head_age=self._clock_epoch()-int(snapshot['timestamp'])
  except (KeyError,TypeError,ValueError):raise SmokeBlocked('FINAL_SIGN_HEADER_TIME_UNKNOWN') from None
  if head_age<0:raise SmokeBlocked('FINAL_SIGN_HEADER_FROM_FUTURE')
  if head_age>5:raise SmokeBlocked('FINAL_SIGN_HEADER_OVER_5S_OLD')
  gas=result.get('gas')
  if not isinstance(gas,dict):raise SmokeBlocked('FINAL_SIGN_GAS_UNKNOWN')
  actual_max_fee=transaction.get('maxFeePerGas')
  actual_gas=transaction.get('gas')
  base_fee=snapshot.get('base_fee_wei')
  if type(actual_max_fee) is not int or type(actual_gas) is not int or type(base_fee) is not int or base_fee<=0 or base_fee>actual_max_fee:
   raise SmokeBlocked('FINAL_SIGN_MAX_FEE_BOUNDARY')
  if actual_gas!=gas.get('gas_limit') or actual_max_fee!=gas.get('max_fee_per_gas_wei'):
   raise SmokeBlocked('FINAL_SIGN_TRANSACTION_FEE_FIELDS_MISMATCH')
  final_cost=actual_gas*actual_max_fee
  reserve=gas.get('cost_cap_wei')
  preview=result.get('ledger_preview') if isinstance(result.get('ledger_preview'),dict) else {}
  day_prior=preview.get('day_prior_wei',0);envelope_prior=preview.get('envelope_prior_wei',0)
  day_cap=preview.get('day_cap_wei',nw.DAY_CAP);envelope_cap=preview.get('envelope_cap_wei',nw.ENVELOPE_CAP)
  rollback_today=preview.get('rollback_today_wei',0)
  if (type(reserve) is not int or actual_max_fee<base_fee or final_cost>reserve or
      final_cost>nw.SMOKE_CAP or final_cost>nw.DAY_CAP or final_cost>nw.ENVELOPE_CAP or
      type(day_prior) is not int or type(envelope_prior) is not int or type(day_cap) is not int or
      type(envelope_cap) is not int or type(rollback_today) is not int or
      day_prior+final_cost>day_cap or envelope_prior+final_cost>envelope_cap or
      rollback_today>nw.REVERT_DAY_CAP):
   raise SmokeBlocked('FINAL_SIGN_COST_CAP_BOUNDARY')
  if snapshot['nonce_latest']!=result['nonce_latest'] or snapshot['nonce_pending']!=result['nonce_latest']:
   raise SmokeBlocked('FINAL_SIGN_NONCE_DRIFT')
  if snapshot['balance_wei']!=result['native_balance_wei']:
   raise SmokeBlocked('FINAL_SIGN_BALANCE_DRIFT')
  if snapshot['balance_wei']<nw.NATIVE_FLOOR+final_cost:
   raise SmokeBlocked('FINAL_SIGN_BALANCE_BELOW_FLOOR')
  final_snapshot={**prior_snapshot,**snapshot,'head_gap_from_prepared':gap,'head_age_seconds':head_age,
                  'final_sign_sample_elapsed_monotonic_ns':ended_mono_ns-started_mono_ns,
                  'final_sign_sample_clock':'monotonic_ns; block age evaluated in UTC epoch seconds'}
  result['gas']['cost_cap_wei']=final_cost
  result['gas']['final_base_fee_wei']=base_fee
  result['final_sign_snapshot']=final_snapshot
  return final_snapshot
 def _prepare(self,*,locked:bool)->dict:
  binding=SmokeBundle(self.root).verify();q_smoke=self.qualification.check();stop=self.stop.inspect()
  began=time.time_ns();chain=inthex(self.rpc.call('eth_chainId',[]));sync=self.rpc.call('eth_syncing',[]);header=self.rpc.call('eth_getBlockByNumber',['latest',False])
  n=inthex(header['number']);tag=header['number'];bh=header['hash'];bf=inthex(header['baseFeePerGas']);ts=inthex(header['timestamp'])
  try:head_age=self._clock_epoch()-ts
  except SmokeBlocked:head_age=-1
  nonce=inthex(self.rpc.call('eth_getTransactionCount',[nw.EOA,tag]));pending=inthex(self.rpc.call('eth_getTransactionCount',[nw.EOA,'pending']));native=inthex(self.rpc.call('eth_getBalance',[nw.EOA,tag]))
  contract=self.deployment_address
  code=self.rpc.call('eth_getCode',[contract,tag]);owner=call_address(self.rpc,contract,'0x8da5cb5b',tag);pending_owner=call_address(self.rpc,contract,'0xe30c3978',tag);pm=call_address(self.rpc,contract,'0xdc4c90d3',tag)
  slot1=inthex(self.rpc.call('eth_getStorageAt',[contract,'0x1',tag]));slot2=inthex(self.rpc.call('eth_getStorageAt',[contract,'0x2',tag]));paused=bool((slot1>>160)&0xff);locked_value=slot2
  cd=encode_smoke_calldata(timestamp=ts,block_number=n);decoded=decode_smoke_calldata(cd);tx={'from':nw.EOA,'to':contract,'value':'0x0','data':cd}
  err=self.rpc.expected_error('eth_estimateGas',[tx,tag],'BAD_LEG_COUNT');estimate_error={'reason':'BAD_LEG_COUNT','message':err.get('message','')}
  simulation=extract_simulation(self.rpc.call('eth_simulateV1',[{'blockStateCalls':[{'calls':[tx]}],'validation':False},tag]))
  try:
   ni_data=encode_node_interface(contract,cd);ni_words=self.rpc.call('eth_call',[{'to':NODE_INTERFACE,'data':ni_data},tag]);ni=decode_ni(ni_words);ni['abi_verified']=True
  except SmokeBlocked as exc:ni={'state':'UNKNOWN','reason':str(exc),'abi_verified':False}
  ap=self.asset_plan.load();before_assets=self.asset_plan.sample(self.rpc,contract,tag,ap)
  cross=self.cross_sender_ledger.verify(block_number=n,block_hash=bh,nonce=nonce,nonce_pending=pending)
  final=self.rpc.call('eth_getBlockByNumber',['latest',False]);ended=time.time_ns();final_n=inthex(final['number']);head_gap=final_n-n
  if head_gap<0 or not re.fullmatch(r'0x[0-9a-fA-F]{64}',final.get('hash','')):raise SmokeBlocked('PREPARE_HEAD_UNKNOWN')
  base_checks={'chain_id':chain==nw.CHAIN_ID,'sync_clear':sync is False,'execution_head_age_le_30s':0<=head_age<=30,'nonce_latest_pending':nonce==pending,'contract_code':sha(bytes.fromhex(code[2:]))==nw.RUNTIME_SHA,'owner':owner.lower()==nw.EOA.lower(),'pending_owner_zero':int(pending_owner,16)==0,'pool_manager':pm.lower()==ce.PM.lower(),'paused_false':not paused,'locked_one':locked_value==1,'selector':cd[:10]==EXEC_SELECTOR,'empty_legs':decoded['legs']==0,'value_zero':tx['value']=='0x0','simulation_bad_leg_count':simulation['reason']=='BAD_LEG_COUNT' and simulation['status']==0 and simulation['logs']==[],'estimate_expected_reason':estimate_error['reason']=='BAD_LEG_COUNT','node_interface_abi_verified':ni.get('abi_verified') is True,'prepare_head_observed':True,'state_probe_complete':ap['complete'] is True,'cross_sender_reconciled':cross['state']=='RECONCILED','stop_clear':stop['state']=='CLEAR'}
  gp=json.loads(self.gas_plan_path.read_text()) if self.gas_plan_path.is_file() else None
  gas=None;gas_error=None
  if gp is None:gas_error='GAS_PLAN_MISSING'
  else:
   try:
    if ni.get('abi_verified') is not True:raise SmokeBlocked('NODE_INTERFACE_ABI_UNKNOWN')
    gas=GasPlan(self.gas_plan_path).evaluate(gp,block_number=n,block_hash=bh,timestamp=ts,base_fee=bf,to=contract,calldata=cd,simulation=simulation,ni=ni,estimate_error=estimate_error,allow_mock_review=self.mock_live)
   except SmokeBlocked as e:gas_error=str(e)
  if gas is not None:base_checks['gas_plan_pass']=True
  else:base_checks['gas_plan_pass']=False
  ledger_preview=None;ledger_error=None
  try:
   if self.ledger.exists():
    _,local_state=self.ledger._load()
    if nonce!=pending:raise nw.GateError('CHAIN_NONCE_LATEST_PENDING_MISMATCH')
    daily_proof=None if nonce==local_state['next_nonce'] else self._required_bootstrap()
    ledger_preview=self.ledger.evaluate(today=self.now()[:10],observed_latest=nonce,observed_pending=pending,stage='smoke',new_cost=gas['cost_cap_wei'] if gas else 0,balance=native,daily_proof=daily_proof)
    if daily_proof is not None and (daily_proof.utc_day!=self.now()[:10] or daily_proof.covered_through_nonce!=nonce):raise nw.GateError('DAILY_PROOF_NOT_CURRENT_OR_EXACT_NONCE')
    if daily_proof is None:ledger_preview['bootstrap_proof_loaded']=False
   else:
    proof=self._required_bootstrap()
    genesis=proof.authorize_genesis(self.now(),nonce,pending,allow_test_fixture=self.mock_live)
    cost=gas['cost_cap_wei'] if gas else 0
    if cost>nw.SMOKE_CAP or cost>nw.DAY_CAP or cost>nw.ENVELOPE_CAP or native-cost<nw.NATIVE_FLOOR:raise nw.GateError('GENESIS_PREVIEW_BUDGET_OR_FLOOR')
    ledger_preview={'prospective_bootstrap':True,'day_prior_wei':0,'envelope_prior_wei':0,'new_cost_wei':cost,'day_cap_wei':nw.DAY_CAP,'envelope_cap_wei':nw.ENVELOPE_CAP,'bootstrap':genesis}
  except nw.GateError as e:ledger_error=str(e);base_checks['ledger_budget']=False
  else:base_checks['ledger_budget']=True
  data_pass=all(base_checks.values()) and ledger_preview is not None
  return {'deployment_address':contract,'block_number':n,'block_hash':bh,'base_fee_wei':bf,'nonce_latest':nonce,'nonce_pending':pending,'native_balance_wei':native,'runtime_sha256':sha(bytes.fromhex(code[2:])),'owner':owner,'pending_owner':pending_owner,'pool_manager':pm,'paused':paused,'locked':locked_value,'calldata':cd,'calldata_sha256':sha(bytes.fromhex(cd[2:])),'decoded_calldata':decoded,'simulation':simulation,'node_interface':ni,'estimate_error':estimate_error,'assets_before':before_assets,'cross_sender_ledger':cross,'data_checks':base_checks,'data_pass':data_pass,'gas':gas,'gas_blocker':gas_error,'ledger_preview':ledger_preview,'ledger_blocker':ledger_error,'smoke_qualification':q_smoke,'stop':stop,'execution_head_age_seconds':head_age,'snapshot_span_ns':ended-began,'prepare_head_number':final_n,'prepare_head_gap':head_gap,'fresh_start_ns':began,'fresh_end_ns':ended,'frozen_binding':binding,'rpc_count':self.rpc.calls,'signer_factory_called':False,'key_read':False,'sign':False,'send':False,'production_lock_touched':locked,'ledger_written':False}
 def run(self,*,mode:str,out:Path)->dict:
  if mode not in ('readonly','live','mock-live'):raise SmokeBlocked('MODE_INVALID')
  self.deployment_address=self._load_deployment_address()
  if mode=='mock-live' and not self.mock_live:raise SmokeBlocked('MOCK_LIVE_NOT_ENABLED')
  if mode=='readonly':
   result=self._prepare(locked=False);result['stage_qualification_pass']=result['smoke_qualification']['state']=='ACCEPT'
   try:
    fs,decision=self._latest_pre_sign(result,phase='early_smoke')
    result['latest_pre_sign']=fs;result['head_gate']=decision
   except SmokeBlocked as exc:
    result['head_gate']={'pass':False,'reasons':[str(exc)]}
   result['status']='READY_FOR_REVIEW' if result['data_pass'] and result['stage_qualification_pass'] and result['head_gate']['pass'] else 'BLOCKED_DATA_QUALIFICATION_OR_HEAD'
   result.update({'signer_factory_called':False,'key_read':False,'sign':False,'send':False,'production_lock_touched':False,'ledger_written':False})
   return result
  if mode=='live' and self.mock_live:raise SmokeBlocked('LIVE_MODE_FORBIDDEN_IN_MOCK_COORDINATOR')
  if mode=='mock-live' and not self.mock_live:raise SmokeBlocked('MOCK_ONLY_PATH_REQUIRED')
  q2=self.qualification.check()
  if q2['state']!='ACCEPT':raise SmokeBlocked('STAGE_QUALIFICATION_BLOCKED')
  if self.auth_path is None or hash_file(self.auth_path)!=nw.R2_SHA:raise SmokeBlocked('R2_AUTH_BINDING_BLOCKED')
  with self.lock_factory() as held:
   self.lock_token=held
   result=self._prepare(locked=True)
   if not result['data_pass']:raise SmokeBlocked('DATA_GATES_BLOCKED')
   if not self.ledger.exists():
    self.ledger.initialize(self.bootstrap,now_utc=self.now(),latest=result['nonce_latest'],pending=result['nonce_pending'],lock_token=held);result['ledger_written']=True
   else:
    _,ledger_state=self.ledger._load()
    if result['nonce_latest']!=ledger_state['next_nonce']:
     proof=self._required_bootstrap() if self.bootstrap is None or not self.bootstrap.daily_rebuilt else self.bootstrap
     if proof.utc_day!=self.now()[:10] or proof.covered_through_nonce!=result['nonce_latest'] or proof.previous_proof_sha256!=ledger_state['last_proof_sha256']:
      raise nw.GateError('DAILY_PROOF_REQUIRED_FOR_NONCE_LEDGER_MISMATCH')
     self.ledger.apply_daily_proof(proof,lock_token=held)
   result['ledger_preview']=self.ledger.evaluate(today=self.now()[:10],observed_latest=result['nonce_latest'],observed_pending=result['nonce_pending'],stage='smoke',new_cost=result['gas']['cost_cap_wei'],balance=result['native_balance_wei'])
   self.reservation='rh-smoke-'+uuid.uuid4().hex
   self.ledger.append({'event':'reserve','reservation_id':self.reservation,'created_utc':self.now(),'utc_day':self.now()[:10],'window_start_utc':nw.WINDOW_START,'nonce':result['nonce_latest'],'stage':'smoke','max_cost_wei':result['gas']['cost_cap_wei'],'envelope_sha256':nw.R2_SHA},lock_token=held)
   try:
    fresh,head_decision=self._latest_pre_sign(result,phase='early_smoke',enforce=True)
    if not head_decision['pass']:raise SmokeBlocked('LATEST_PRE_SIGN_GATE_'+','.join(head_decision['reasons']))
    result['latest_pre_sign']=fresh;result['head_gate']=head_decision
    SmokeBundle(self.root).verify()
    if self.qualification.check()['state']!='ACCEPT':raise SmokeBlocked('STAGE_QUALIFICATION_CHANGED_BEFORE_SIGN')
    if self.stop.inspect()['state']!='CLEAR':raise SmokeBlocked('STOP_CHANGED_BEFORE_SIGN')
    if self.signer_factory is None:raise SmokeBlocked('SIGNER_FACTORY_NOT_CONFIGURED')
    final_review=self.qualification.check()
    if final_review['state']!='ACCEPT':raise SmokeBlocked('STAGE_QUALIFICATION_CHANGED_BEFORE_PROOF')
    result['pre_sign_proof']=ce.write_pre_sign_proof(out,stage='smoke',current={'chain_id':nw.CHAIN_ID,'eoa':nw.EOA,'to':result['deployment_address'],'value_wei':0,'prepared_nonce':result['nonce_latest'],'calldata':result['calldata'],'calldata_sha256':result['calldata_sha256'],'dynamic_calldata':result['dynamic_pre_sign'],'cross_sender_proof':result['cross_sender_proof'],**fresh,**result['sign_current_gas'],'gas':result['gas'],'prepared_max_fee_per_gas_wei':result['prepared_max_fee_per_gas_wei'],'effective_max_fee_per_gas_wei':result['gas']['max_fee_per_gas_wei'],'runtime_sha256':result['runtime_sha256']},rules=result['gas']['gas_rules'],review=final_review,rpc=self.rpc)
    proof=result['pre_sign_proof'];recorded=json.loads(Path(proof['path']).read_text());cur=recorded['current']
    if hash_file(Path(proof['path']))!=proof['sha256'] or recorded['candidate_source_sha256']!={name:hash_file(self.root/name) for name in ('early_smoke.py','create_entrypoint.py')}:raise SmokeBlocked('PRE_SIGN_PROOF_SHA_CHANGED')
    proof_dynamic=validate_dynamic_calldata(calldata=cur['calldata'],timestamp=cur['timestamp'],block_number=cur['block_number'],to=cur['to'],value_wei=cur['value_wei'])
    sim=cur.get('simulation')
    if cur['calldata_sha256']!=proof_dynamic['calldata_sha256'] or cur['dynamic_calldata']!=proof_dynamic or cur['cross_sender_proof']['state']!='RECONCILED' or cur['cross_sender_proof']['block_number']!=cur['block_number'] or cur['cross_sender_proof']['block_hash'].lower()!=cur['block_hash'].lower() or cur['cross_sender_proof']['nonce_latest']!=cur['nonce_latest'] or cur['cross_sender_proof']['nonce_pending']!=cur['nonce_pending'] or cur['nonce_latest']!=cur['nonce_pending'] or cur['nonce_latest']!=cur['prepared_nonce'] or cur['balance_wei']<nw.NATIVE_FLOOR+cur['gas']['cost_cap_wei'] or not isinstance(sim,dict) or sim.get('reason')!='BAD_LEG_COUNT' or sim.get('status')!=0 or sim.get('logs')!=[] or cur['gas']['all_in_gas_units']>cur['gas']['all_in_upper_gas_units'] or cur['effective_max_fee_per_gas_wei']!=cur['gas']['max_fee_per_gas_wei'] or cur['gas']['cost_cap_wei']!=cur['gas']['gas_limit']*cur['effective_max_fee_per_gas_wei'] or cur['gas']['max_fee_per_gas_wei']>3*cur['base_fee_wei'] or cur['gas']['max_fee_per_gas_wei']>cur['prepared_max_fee_per_gas_wei']:raise SmokeBlocked('PRE_SIGN_PROOF_GATE_FAILED')
    cross_final=self.cross_sender_ledger.verify(block_number=cur['block_number'],block_hash=cur['block_hash'],nonce=cur['nonce_latest'],nonce_pending=cur['nonce_pending'])
    if canonical_sha(cross_final)!=canonical_sha(cur['cross_sender_proof']):raise SmokeBlocked('PRE_SIGN_CROSS_SENDER_PROOF_CHANGED')
    if self.stop.inspect()['state']!='CLEAR':raise SmokeBlocked('STOP_CHANGED_AFTER_PROOF')
    tx_to_sign={'chainId':nw.CHAIN_ID,'nonce':fresh['nonce_latest'],'from':nw.EOA,'to':result['deployment_address'],'value':0,'data':result['calldata'],'gas':result['gas']['gas_limit'],'maxFeePerGas':result['gas']['max_fee_per_gas_wei'],'maxPriorityFeePerGas':0}
    fresh=self._final_sign_gate(result,fresh,tx_to_sign)
    exclusive(out/'final-sign-gate.json',(json.dumps({'gate_pass':True,'prepared_block_number':result['block_number'],'prepared_block_hash':result['block_hash'],'nonce_latest':fresh['nonce_latest'],'nonce_pending':fresh['nonce_pending'],'balance_wei':fresh['balance_wei'],'base_fee_wei':fresh['base_fee_wei'],'max_fee_per_gas_wei':result['gas']['max_fee_per_gas_wei'],'cost_cap_wei':result['gas']['cost_cap_wei'],'final_snapshot':result['final_sign_snapshot'],'pre_sign_proof_sha256':result['pre_sign_proof']['sha256']},sort_keys=True,indent=2)+'\n').encode())
    self.key_read_state='UNKNOWN';result['key_read']='UNKNOWN'
    signer=self.signer_factory();result['signer_factory_called']=True
    self.key_read_state=True;result['key_read']=True
    if signer.address.lower()!=nw.EOA.lower():raise SmokeBlocked('SIGNER_IDENTITY_MISMATCH')
    signed=signer.sign_transaction(tx_to_sign)
    result['sign']=True;txhash=self.submit.submit_once(signed);result['send']=True;result['tx_hash']=txhash;result['stage_qualification_pass']=True
    receipt_rpc=self.rpc.receipt_scope(limit=600) if hasattr(self.rpc,'receipt_scope') else self.rpc
    canonical=ce.wait_canonical(receipt_rpc,txhash,expected_status=0)
    receipt=canonical['receipt'];tx=canonical['tx']
    if canonical['block'].get('hash')!=receipt.get('blockHash') or canonical['tx'].get('blockHash')!=receipt.get('blockHash'):raise SmokeBlocked('SMOKE_RECEIPT_CANONICAL_BINDING_MISMATCH')
    self._verify_failed_smoke(tx,receipt,result)
    if receipt.get('logs')!=[]:raise SmokeBlocked('SMOKE_RECEIPT_LOGS_NOT_EMPTY')
    receipt_block=inthex(receipt['blockNumber']);receipt_header=self.rpc.call('eth_getBlockByNumber',[hex(receipt_block),False])
    if not isinstance(receipt_header,dict) or inthex(receipt_header.get('number'))!=receipt_block or receipt_header.get('hash','').lower()!=receipt.get('blockHash','').lower():raise SmokeBlocked('SMOKE_RECEIPT_HEADER_BINDING_MISMATCH')
    post_call={'from':tx.get('from',nw.EOA),'to':tx['to'],'value':tx.get('value','0x0'),'data':tx.get('input',tx.get('data',''))}
    actual=extract_simulation(self.rpc.call('eth_simulateV1',[{'blockStateCalls':[{'calls':[post_call]}],'validation':False},hex(receipt_block)]))
    if actual['reason']!='BAD_LEG_COUNT' or actual['status']!=0 or actual['logs']!=[]:raise SmokeBlocked('ACTUAL_RECEIPT_SIMULATION_MISMATCH')
    fee=inthex(receipt['gasUsed'])*inthex(receipt['effectiveGasPrice'])
    after_nonce=inthex(self.rpc.call('eth_getTransactionCount',[nw.EOA,'latest']));after_pending=inthex(self.rpc.call('eth_getTransactionCount',[nw.EOA,'pending']));after_native=inthex(self.rpc.call('eth_getBalance',[nw.EOA,'latest']))
    post_code=self.rpc.call('eth_getCode',[result['deployment_address'],'latest']);post_owner=call_address(self.rpc,result['deployment_address'],'0x8da5cb5b','latest');post_pending_owner=call_address(self.rpc,result['deployment_address'],'0xe30c3978','latest');post_pm=call_address(self.rpc,result['deployment_address'],'0xdc4c90d3','latest');post_slot1=inthex(self.rpc.call('eth_getStorageAt',[result['deployment_address'],'0x1','latest']));post_slot2=inthex(self.rpc.call('eth_getStorageAt',[result['deployment_address'],'0x2','latest']))
    if sha(bytes.fromhex(post_code[2:]))!=nw.RUNTIME_SHA or post_owner.lower()!=nw.EOA.lower() or int(post_pending_owner,16)!=0 or post_pm.lower()!=ce.PM.lower() or ((post_slot1>>160)&0xff)!=0 or post_slot2!=1:raise SmokeBlocked('POST_SMOKE_CODE_OR_OWNER_STATE_CHANGED')
    after_assets=self.asset_plan.sample(self.rpc,result['deployment_address'],'latest',self.asset_plan.load())
    if after_nonce!=result['nonce_latest']+1 or after_pending!=after_nonce or result['native_balance_wei']-after_native!=fee:raise SmokeBlocked('NONCE_OR_NATIVE_FEE_DELTA_MISMATCH')
    if result['assets_before']!=after_assets:raise SmokeBlocked('ASSET_DEBT_ALLOWANCE_DELTA')
    self.ledger.append({'event':'settle','reservation_id':self.reservation,'settled_utc':self.now(),'actual_fee_wei':fee,'reverted':True,'tx_hash':txhash,'receipt_block_number':inthex(receipt['blockNumber']),'receipt_block_hash':receipt['blockHash'],'gas_used':inthex(receipt['gasUsed']),'effective_gas_price_wei':inthex(receipt['effectiveGasPrice']),'nonce_after':after_nonce},lock_token=held)
    result.update({'status':'MOCK_EXPECTED_REVERT_SETTLED' if mode=='mock-live' else 'EXPECTED_REVERT_SETTLED','receipt_status':0,'actual_reason':actual['reason'],'actual_simulation_status':actual['status'],'actual_fee_wei':fee,'nonce_after':after_nonce,'assets_after':after_assets,'canonical_head':canonical['head']})
   except Exception as exc:
    if self.reservation:
     try:self.ledger.append({'event':'unknown','reservation_id':self.reservation,'at_utc':self.now(),'reason':type(exc).__name__,'terminal':False},lock_token=held)
     except Exception:pass
    raise
   return result
 def _load_deployment_address(self)->str:
  p=self.deployment_path
  if not p.is_file():raise SmokeBlocked('DEPLOYMENT_EVIDENCE_MISSING')
  d=json.loads(p.read_text());a=d.get('contract_address','')
  if not re.fullmatch(r'0x[0-9a-fA-F]{40}',a):raise SmokeBlocked('DEPLOYED_ADDRESS_INVALID')
  if d.get('chain_id')!=nw.CHAIN_ID or d.get('deployer','').lower()!=nw.EOA.lower() or d.get('runtime_sha256')!=nw.RUNTIME_SHA or d.get('owner','').lower()!=nw.EOA.lower() or d.get('pool_manager','').lower()!=ce.PM.lower() or d.get('pending_owner','').lower()!='0x'+'0'*40 or d.get('paused') is not False or d.get('locked')!=1 or d.get('receipt_canonical_15') is not True:raise SmokeBlocked('DEPLOYMENT_EVIDENCE_BINDING_INVALID')
  return a
 def _verify_failed_smoke(self,tx:dict,receipt:dict,result:dict)->None:
  if inthex(receipt.get('status','0x1'))!=0:raise SmokeBlocked('SMOKE_RECEIPT_STATUS_NOT_EXPECTED_REVERT')
  if receipt.get('logs')!=[]:raise SmokeBlocked('SMOKE_RECEIPT_LOGS_NOT_EMPTY')
  if (receipt.get('transactionHash') or '').lower()!=(tx.get('hash') or '').lower():raise SmokeBlocked('SMOKE_RECEIPT_TXHASH_MISMATCH')
  if tx.get('from','').lower()!=nw.EOA.lower() or tx.get('to','').lower()!=result['deployment_address'].lower() or inthex(tx.get('value','0x0'))!=0 or inthex(tx.get('nonce'))!=result['nonce_latest'] or tx.get('input',tx.get('data','')).lower()!=result['calldata'].lower():raise SmokeBlocked('SMOKE_TX_SHAPE_MISMATCH')

def extract_simulation(raw:Any)->dict:
 if not isinstance(raw,list) or len(raw)!=1 or not isinstance(raw[0],dict):raise SmokeBlocked('SIMULATION_BLOCK_SHAPE_UNKNOWN')
 calls=raw[0].get('calls')
 if not isinstance(calls,list) or len(calls)!=1 or not isinstance(calls[0],dict):raise SmokeBlocked('SIMULATION_CALL_SHAPE_UNKNOWN')
 call=calls[0];logs=call.get('logs')
 if not isinstance(logs,list):raise SmokeBlocked('SIMULATION_LOGS_UNKNOWN')
 error=call.get('error')
 message=error.get('message','') if isinstance(error,dict) else call.get('revertReason','')
 reason=str(message).strip()
 if reason.startswith('execution reverted:'):reason=reason[len('execution reverted:'):].strip()
 if reason.startswith('execution reverted '):reason=reason[len('execution reverted '):].strip()
 try:status=inthex(call.get('status'))
 except SmokeBlocked:raise SmokeBlocked('SIMULATION_STATUS_UNKNOWN') from None
 gas=call.get('gasUsed')
 try:gas=inthex(gas) if isinstance(gas,str) else gas
 except SmokeBlocked:raise SmokeBlocked('SIMULATION_GAS_UNKNOWN') from None
 if type(gas) is not int or gas<=0:raise SmokeBlocked('SIMULATION_GAS_UNKNOWN')
 return {'reason':reason,'status':status,'logs':logs,'gas_used':gas,'error':error}
def decode_ni(raw:str)->dict:
 if not isinstance(raw,str) or not re.fullmatch(r'0x[0-9a-fA-F]{192}',raw):raise SmokeBlocked('NODE_INTERFACE_RETURN_SHAPE_UNKNOWN')
 b=bytes.fromhex(raw[2:]);first=int.from_bytes(b[:32],'big')
 if first>=2**64:raise SmokeBlocked('NODE_INTERFACE_UINT64_UPPER_BITS_NONZERO')
 return {'l1_gas_units':first,'base_fee':int.from_bytes(b[32:64],'big'),'l1_base_fee_estimate':int.from_bytes(b[64:96],'big'),'abi_source_sha256':'f42de11ff893d17ed7e490094f4d21730f9720a93dbb6e190de35a7e9481d752','selector':'0x77d488a2','return_bytes':len(b),'return_types':['uint64','uint256','uint256']}

def main(argv:list[str]|None=None,*,_test_rpc_factory:Callable|None=None,_test_stop_factory:Callable|None=None,_test_bootstrap:Any=None,_test_ledger_path:Path|None=None,_test_mock_live:bool=False)->int:
 ap=argparse.ArgumentParser();ap.add_argument('--mode',choices=['readonly','live'],default='readonly');ap.add_argument('--out',type=Path,required=True);ap.add_argument('--gas-plan',type=Path,required=True);ap.add_argument('--asset-plan',type=Path,required=True);ap.add_argument('--deployment-evidence',type=Path,required=True);ap.add_argument('--cross-sender-ledger',type=Path,required=True);ap.add_argument('--qualification',type=Path);ap.add_argument('--authorization',type=Path);ap.add_argument('--key-file',type=Path);ap.add_argument('--ledger',type=Path,required=True);ap.add_argument('--lock',type=Path,required=True);ap.add_argument('--enable-live',action='store_true');a=ap.parse_args(argv)
 if a.mode=='live' and not a.enable_live:print('BLOCKED:LIVE_FLAG_REQUIRED');return 2
 if a.mode=='live' and (a.authorization is None or a.key_file is None or a.qualification is None):print('BLOCKED:LIVE_INPUTS_MISSING');return 2
 try:
  ledger_path=a.ledger.resolve();lock_path=a.lock.resolve()
  if a.mode=='live' and (ledger_path!=PRODUCTION_LEDGER.resolve() or lock_path!=PRODUCTION_LOCK.resolve()):print('BLOCKED:LIVE_LEDGER_OR_LOCK_PATH_MISMATCH');return 2
  if a.mode=='readonly' and (ledger_path==PRODUCTION_LEDGER.resolve() or lock_path==PRODUCTION_LOCK.resolve()):print('BLOCKED:READONLY_PRODUCTION_PATH_FORBIDDEN');return 2
 except OSError:print('BLOCKED:LEDGER_OR_LOCK_PATH_UNKNOWN');return 2
 a.out.mkdir(parents=True,exist_ok=False);root=Path(__file__).resolve().parent
 try:
  bundle=SmokeBundle(root).verify();binding={'stage':'smoke','smoke_entry_sha256':bundle['entry_sha256'],'smoke_module_sha256':bundle['early_bundle_sha256'],'create_entry_sha256':bundle['files']['create_entrypoint.py'],'create_native_sha256':bundle['files']['native_wei.py'],'create_sender_sha256':bundle['files']['r2_sender.py'],'runtime_config_sha256':bundle['runtime_config_sha256'],'runtime_sha256':nw.RUNTIME_SHA,'source_sha256':nw.SOURCE_SHA,'initcode_sha256':nw.INITCODE_SHA,'stage_manifest_sha256':hash_file(root/SOURCE_MANIFEST),'smoke_config_sha256':bundle['smoke_config_sha256'],'calldata_template_sha256':calldata_template_sha(),'cross_sender_rules_sha256':cross_sender_rules_sha()}
  binding.update({'gas_plan_sha256':hash_file(a.gas_plan),'asset_plan_sha256':hash_file(a.asset_plan),'deployment_evidence_sha256':hash_file(a.deployment_evidence),'candidate_manifest_sha256':hash_file(root/SOURCE_MANIFEST)})
  if a.qualification is None or not a.qualification.is_file():
   print('BLOCKED_QUALIFICATION:QUALIFICATION_MANIFEST_MISSING;data_gates=NOT_RUN;key_read=false;sign=false;send=false');return 2
  trust=root/'REVIEW-T1-RH-STANDING-R2-20261014T1935Z.md'
  qual=SmokeQualification(a.qualification,binding,stage='smoke',trusted_root_path=trust,trusted_root_sha256=hash_file(trust))
  rpc=_test_rpc_factory(a.out) if _test_rpc_factory else ReadRpc(a.out);proof=_test_bootstrap;key_factory=(lambda:ce.R2FileSigner(a.key_file)) if a.mode=='live' else None
  ledger_path=_test_ledger_path if _test_ledger_path is not None else a.ledger
  stop=_test_stop_factory() if _test_stop_factory else ce.StopUnion()
  coord=EarlySmokeCoordinator(root=root,rpc=rpc,gas_plan=a.gas_plan,asset_plan=a.asset_plan,deployment_path=a.deployment_evidence,cross_sender_ledger=a.cross_sender_ledger,qualification=qual,auth_path=a.authorization,ledger=nw.NativeWeiLedger(ledger_path),bootstrap=proof,lock_path=a.lock,signer_factory=key_factory,submit=ce.AuditedOfficialSubmit(a.out/'submit-audit.jsonl'),stop=stop,lock_factory=None,mock_live=_test_mock_live)
  result=coord.run(mode=a.mode,out=a.out);result.update({'rpc_count':rpc.calls,'key_read':False if a.mode=='readonly' else result.get('signer_factory_called',False),'sign':result.get('sign',False),'send':result.get('send',False)})
  exclusive(a.out/'readonly-result.json',(json.dumps(result,sort_keys=True,indent=2)+'\n').encode());print(json.dumps({'status':result['status'],'data_pass':result['data_pass'],'stage_qualification':result['stage_qualification_pass'],'gas':result['gas'],'rpc_count':result['rpc_count'],'signer_factory_called':result['signer_factory_called'],'sign':result['sign'],'send':result['send']},sort_keys=True));return 0 if result['status']=='READY_FOR_REVIEW' and result['data_pass'] and result['stage_qualification_pass'] else 2
 except Exception as e:
  c=locals().get('coord');key_state=(getattr(c,'key_read_state',False) if c is not None else False)
  key_text='UNKNOWN' if key_state=='UNKNOWN' else ('true' if key_state is True else 'false')
  print('BLOCKED:'+type(e).__name__+':'+str(e)+';key_read='+key_text+';sign=false;send=false');return 2
if __name__=='__main__':raise SystemExit(main())
