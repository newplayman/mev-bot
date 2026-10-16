"""Snapshot-bound bootstrap and append-only wei ledger for the frozen RH CREATE."""
from __future__ import annotations
import fcntl, hashlib, json, os, re, stat, time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

EOA='0xb9848821eEFfeec00f0Ca06ec3155F6f2B9FA91A'
CHAIN_ID=4663
R2_SHA='5358cf6c87faa28f7efbd95b9a94798e3a2f609b34583438cbabed2ac53e933b'
SENDER_SHA='98ab1262c08f1e363bbda8ab5f3761249cd1fdcec1135ae9c552933787dc2262'
SOURCE_SHA='1244a476794bc4023e38b4abc2f66e9ea0ad2d24fa0acf4243364b56c2d8114e'
RUNTIME_SHA='adc63869382c378d3d5447e3dd17919e9b4d4e6406a8a23baad47d6ceb96e8d4'
INITCODE_SHA='789a9f874035d837486b0b09e1d07a258f36046b5045e1f63161446ed4c7444d'
REBUILD_PROGRAM_SHA='8a1a4523e659c9c18034ad26fdf7a2f7ecdf98212a2a7f9eec399a0e566c20d8'
REBUILD_PROGRAM='native_ledger_rebuild.py'
WINDOW_START='2026-10-14T19:38:20Z'; WINDOW_END='2026-10-21T19:38:20Z'
DAY_CAP=10**15; ENVELOPE_CAP=2*10**15; CREATE_CAP=3*10**14; SMOKE_CAP=3*10**13; NATIVE_FLOOR=4*10**14; REVERT_DAY_CAP=390_000_000_000_000
LEDGER_SCHEMA='rh-native-wei-ledger/v2'
NOT_SUBMITTED_RESERVATION='rh-smoke-3e5ddb0623504d39ae0f19e9e2a85ccb'
NOT_SUBMITTED_NONCE=319
NOT_SUBMITTED_RESERVE_WEI=9_360_000_000_000
NOT_SUBMITTED_BALANCE_WEI=1_798_090_000_727_195
NOT_SUBMITTED_PROOF_SCHEMA='rh-nonsubmitted-evidence/v1'
T472_NOT_SUBMITTED_RESERVATION='rh-smoke-26553611c0af462da7698afc7af0ae60'
T472_NOT_SUBMITTED_NONCE=319
T472_NOT_SUBMITTED_RESERVE_WEI=9_454_536_000_000
T472_FAILURE='FINAL_SIGN_COST_CAP_BOUNDARY'
T472_NOT_SUBMITTED_PROOF_SCHEMA='rh-t472-final-sign-boundary-evidence/v1'
T472_LEDGER_SHA256='a479103bbaaef568ad4f69d09e2cd47f2a420445f2f66a3efea8dd619a7495de'
T472_LIVE_OUT_DIR='/home/ubuntu/ohio_research/rh-smoke-ready-20261016T110531Z/execution/live-out-001'
T472_LIVE_OUT_ABSENCE_SCHEMA='rh-t472-live-out-absence-observation/v1'
class GateError(Exception): pass

def sha256(b:bytes)->str:return hashlib.sha256(b).hexdigest()
def canonical_json(v:Any)->bytes:return json.dumps(v,separators=(',',':'),sort_keys=True).encode()
def source_json(v:Any)->bytes:return json.dumps(v,separators=(',',':')).encode()
def _validate_not_submitted_evidence(e:dict)->str:
 if not isinstance(e,dict) or e.get('schema')!=NOT_SUBMITTED_PROOF_SCHEMA:raise GateError('NOT_SUBMITTED_EVIDENCE_SCHEMA_INVALID')
 fixed={'reservation_id':NOT_SUBMITTED_RESERVATION,'nonce_latest':NOT_SUBMITTED_NONCE,'nonce_pending':NOT_SUBMITTED_NONCE,'balance_before_wei':NOT_SUBMITTED_BALANCE_WEI,'balance_after_wei':NOT_SUBMITTED_BALANCE_WEI,'submit_audit_present':False,'onchain_trace_present':False,'failure_code':'SIGN_FAILED_REDACTED'}
 if any(type(e.get(k)) is not type(v) or e.get(k)!=v for k,v in fixed.items()):raise GateError('NOT_SUBMITTED_EVIDENCE_FACTS_INVALID')
 artifacts=e.get('artifacts')
 if not isinstance(artifacts,dict) or set(artifacts)!={'failure','readonly_reconcile'}:raise GateError('NOT_SUBMITTED_EVIDENCE_SOURCES_MISSING')
 for name,needles in (('failure',('SIGN_FAILED_REDACTED','nonce latest=pending=319','1,798,090,000,727,195','submit-audit.jsonl')),('readonly_reconcile',('\"submit_audit_exists\": false',))):
  item=artifacts[name]
  if not isinstance(item,dict) or not isinstance(item.get('path'),str) or not re.fullmatch(r'[0-9a-f]{64}',str(item.get('sha256',''))):raise GateError('NOT_SUBMITTED_EVIDENCE_SOURCE_SHA_INVALID')
  try:raw=Path(item['path']).read_bytes()
  except OSError:raise GateError('NOT_SUBMITTED_EVIDENCE_SOURCE_MISSING') from None
  if sha256(raw)!=item['sha256'] or any(n.encode() not in raw for n in needles):raise GateError('NOT_SUBMITTED_EVIDENCE_SOURCE_MISMATCH')
 try: reconciliation=json.loads(Path(artifacts['readonly_reconcile']['path']).read_text())
 except Exception:raise GateError('NOT_SUBMITTED_RECONCILIATION_JSON_INVALID') from None
 try:
  latest=parse_hex(json.loads(reconciliation['eth_getTransactionCount']['response_raw'])['result'])
  pending=parse_hex(json.loads(reconciliation['eth_getTransactionCountpending']['response_raw'])['result'])
  balance=parse_hex(json.loads(reconciliation['eth_getBalance']['response_raw'])['result'])
 except Exception:raise GateError('NOT_SUBMITTED_RECONCILIATION_FIELDS_INVALID') from None
 if latest!=NOT_SUBMITTED_NONCE or pending!=latest or balance!=NOT_SUBMITTED_BALANCE_WEI:raise GateError('NOT_SUBMITTED_RECONCILIATION_FACTS_MISMATCH')
 body={k:v for k,v in e.items() if k!='evidence_sha256'};digest=sha256(canonical_json(body))
 if e.get('evidence_sha256')!=digest:raise GateError('NOT_SUBMITTED_EVIDENCE_SHA_MISMATCH')
 return digest

def _validate_t472_not_submitted_evidence(e:dict)->str:
 if not isinstance(e,dict) or e.get('schema')!=T472_NOT_SUBMITTED_PROOF_SCHEMA:raise GateError('T472_EVIDENCE_SCHEMA_INVALID')
 fixed={'reservation_id':T472_NOT_SUBMITTED_RESERVATION,'nonce_latest':319,'nonce_pending':319,'balance_before_wei':NOT_SUBMITTED_BALANCE_WEI,'balance_after_wei':NOT_SUBMITTED_BALANCE_WEI,'signer_constructed':True,'key_read_state':True,'signing_invoked':False,'signed_transaction_returned':False,'submit_audit_present':False,'onchain_trace_present':False,'failure_code':T472_FAILURE}
 if any(type(e.get(k)) is not type(v) or e.get(k)!=v for k,v in fixed.items()):raise GateError('T472_EVIDENCE_FACTS_INVALID')
 artifacts=e.get('artifacts')
 if not isinstance(artifacts,dict) or set(artifacts)!={'failure','readonly_reconcile','live_out_absence','stop_union'}:raise GateError('T472_EVIDENCE_SOURCES_MISSING')
 for name,needles in (('failure',(T472_FAILURE,)),('readonly_reconcile',('"submit_audit_exists": false',))):
  item=artifacts[name]
  if not isinstance(item,dict) or not isinstance(item.get('path'),str) or not re.fullmatch(r'[0-9a-f]{64}',str(item.get('sha256',''))):raise GateError('T472_EVIDENCE_SOURCE_SHA_INVALID')
  try:raw=Path(item['path']).read_bytes()
  except OSError:raise GateError('T472_EVIDENCE_SOURCE_MISSING') from None
  if sha256(raw)!=item['sha256'] or any(n.encode() not in raw for n in needles):raise GateError('T472_EVIDENCE_SOURCE_MISMATCH')
 absence_item=artifacts['live_out_absence']
 if not isinstance(absence_item,dict) or not isinstance(absence_item.get('path'),str) or not re.fullmatch(r'[0-9a-f]{64}',str(absence_item.get('sha256',''))):raise GateError('T472_LIVE_OUT_OBSERVATION_INVALID')
 try:absence_raw=Path(absence_item['path']).read_bytes();absence=json.loads(absence_raw)
 except Exception:raise GateError('T472_LIVE_OUT_OBSERVATION_MISSING') from None
 expected={'schema':T472_LIVE_OUT_ABSENCE_SCHEMA,'authorized_live_out_dir':T472_LIVE_OUT_DIR,'filenames':['final-sign-gate.json','submit-audit.jsonl'],'results':{'final-sign-gate.json':{'exists':False,'lstat_errno':'ENOENT'},'submit-audit.jsonl':{'exists':False,'lstat_errno':'ENOENT'}}}
 if sha256(absence_raw)!=absence_item['sha256'] or any(absence.get(k)!=v for k,v in expected.items()) or type(absence.get('observed_utc_ns')) is not int or absence.get('observed_utc_ns',0)<=0 or type(absence.get('test_only')) is not bool or not isinstance(absence.get('checked_live_out_dir'),str):raise GateError('T472_LIVE_OUT_OBSERVATION_FACTS_INVALID')
 if not absence['test_only'] and absence['checked_live_out_dir']!=T472_LIVE_OUT_DIR:raise GateError('T472_LIVE_OUT_PATH_BINDING_INVALID')
 stop_item=artifacts['stop_union']
 if not isinstance(stop_item,dict) or not isinstance(stop_item.get('path'),str) or not re.fullmatch(r'[0-9a-f]{64}',str(stop_item.get('sha256',''))):raise GateError('T472_STOP_UNION_OBSERVATION_INVALID')
 try:stop_raw=Path(stop_item['path']).read_bytes();stop_doc=json.loads(stop_raw)
 except Exception:raise GateError('T472_STOP_UNION_OBSERVATION_MISSING') from None
 if sha256(stop_raw)!=stop_item['sha256'] or not isinstance(stop_doc,dict) or stop_doc.get('state')!='CLEAR' or stop_doc.get('found')!=[] or stop_doc.get('unknown')!=[] or not isinstance(stop_doc.get('clear'),list):raise GateError('T472_STOP_UNION_NOT_CLEAR')
 if not absence['test_only'] and stop_doc['clear']!=[str(p) for p in STOP_SENTINELS]:raise GateError('T472_STOP_UNION_PATH_BINDING_INVALID')
 try: reconciliation=json.loads(Path(artifacts['readonly_reconcile']['path']).read_text())
 except Exception:raise GateError('T472_RECONCILIATION_JSON_INVALID') from None
 try:
  calls=(('eth_chainId','eth_chainId',[]),('eth_getTransactionCount','eth_getTransactionCount',[EOA,'latest']),('eth_getTransactionCountpending','eth_getTransactionCount',[EOA,'pending']),('eth_getBalance','eth_getBalance',[EOA,'latest']))
  parsed=[]
  for ident,(key,method,params) in enumerate(calls,1):
   rec=reconciliation[key];req=rec['request'];raw=rec['response_raw'];resp=json.loads(raw)
   if rec.get('http_status')!=200 or req.get('jsonrpc')!='2.0' or req.get('id')!=ident or req.get('method')!=method or req.get('params')!=params or resp.get('jsonrpc')!='2.0' or resp.get('id')!=ident or resp.get('error') is not None or 'result' not in resp:raise ValueError()
   parsed.append(parse_hex(resp['result']))
  chain,latest,pending,balance=parsed
 except Exception:raise GateError('T472_RECONCILIATION_FIELDS_INVALID') from None
 try:
  captured=datetime.fromisoformat(str(reconciliation['captured_utc']).replace('Z','+00:00'))
  acquired=datetime.fromisoformat(str(reconciliation['lock_acquired_utc']).replace('Z','+00:00'))
  if (reconciliation.get('lock_acquired_source')!='WalletLock.__enter__ returned held=True' or
      captured.tzinfo is None or acquired.tzinfo is None or captured.astimezone(timezone.utc)<=acquired.astimezone(timezone.utc) or
      type(reconciliation.get('captured_utc_ns')) is not int or type(reconciliation.get('lock_acquired_utc_ns')) is not int or
      reconciliation['captured_utc_ns']<=reconciliation['lock_acquired_utc_ns'] or
      type(reconciliation.get('captured_monotonic_ns')) is not int or type(reconciliation.get('lock_acquired_monotonic_ns')) is not int or
      reconciliation['captured_monotonic_ns']<=reconciliation['lock_acquired_monotonic_ns']):raise ValueError()
 except Exception:raise GateError('T472_RECONCILIATION_TIME_INVALID') from None
 if chain!=CHAIN_ID or latest!=319 or pending!=319 or balance!=NOT_SUBMITTED_BALANCE_WEI or reconciliation.get('submit_audit_exists') is not False:raise GateError('T472_RECONCILIATION_FACTS_MISMATCH')
 digest=sha256(canonical_json({k:v for k,v in e.items() if k!='evidence_sha256'}))
 if e.get('evidence_sha256')!=digest:raise GateError('T472_EVIDENCE_SHA_MISMATCH')
 return digest

def _check_t472_live_out_absent(path:Path)->dict:
 try:st=path.lstat()
 except OSError:raise GateError('T472_LIVE_OUT_DIRECTORY_UNKNOWN') from None
 if not stat.S_ISDIR(st.st_mode) or stat.S_ISLNK(st.st_mode):raise GateError('T472_LIVE_OUT_DIRECTORY_INVALID')
 results={}
 for name in ('final-sign-gate.json','submit-audit.jsonl'):
  try:(path/name).lstat()
  except FileNotFoundError:results[name]={'exists':False,'lstat_errno':'ENOENT'}
  except OSError:raise GateError('T472_LIVE_OUT_ARTIFACT_LSTAT_UNKNOWN:'+name) from None
  else:raise GateError('T472_LIVE_OUT_ARTIFACT_PRESENT:'+name)
 return results
def utc_now()->str:return datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
def parse_hex(v:Any)->int:
 if not isinstance(v,str) or not re.fullmatch(r'0x[0-9a-fA-F]+',v):raise GateError('RPC_HEX_INVALID')
 return int(v,16)
def parse_jsonl(data:bytes)->list[dict]:
 if not data or not data.endswith(b'\n'):raise GateError('LEDGER_MISSING_OR_TORN_NOT_ZERO')
 out=[]
 try:
  for line in data.splitlines():
   x=json.loads(line)
   if not isinstance(x,dict):raise ValueError()
   out.append(x)
 except Exception:raise GateError('LEDGER_SCHEMA_OR_JSON_UNKNOWN') from None
 return out

def verify_raw_record(rec:dict)->dict:
 if rec.get('http_status',rec.get('status_code'))!=200:raise GateError('BOOTSTRAP_RAW_HTTP_NOT_200')
 if 'response_raw' in rec:
  raw=rec['response_raw'].encode()
  if sha256(raw)!=rec.get('response_sha256'):raise GateError('BOOTSTRAP_RAW_RESPONSE_SHA_MISMATCH')
  try:d=json.loads(raw)
  except Exception:raise GateError('BOOTSTRAP_RAW_JSON_INVALID') from None
  if d.get('id')!=rec.get('request',{}).get('id') or d.get('error') is not None:raise GateError('BOOTSTRAP_RAW_ID_OR_ERROR')
  return d
 response=rec.get('response')
 if not isinstance(response,dict) or sha256(source_json(response))!=rec.get('sha256'):raise GateError('BOOTSTRAP_RESPONSE_SHA_MISMATCH')
 if response.get('id')!=rec.get('call_id') or response.get('error') is not None:raise GateError('BOOTSTRAP_RESPONSE_ID_OR_ERROR')
 return response

def validate_legacy_reconciliation(root:Path)->dict:
 files=[root/'bootstrap-root-reconciled.json',root/'sender-r2-root-audit.json',root/'root-sample.stdout',root/'bootstrap-readonly.stdout',root/'prod-raw-rpc-evidence.json']
 if any(not p.is_file() for p in files):raise GateError('LEGACY_RECONCILIATION_RAW_MISSING')
 rs=json.loads(files[0].read_text());audit=json.loads(files[1].read_text());hist=json.loads(files[3].read_text());prod=json.loads(files[4].read_text())
 if audit.get('sender_sha')!=SENDER_SHA or audit.get('manifest_n')!=298 or audit.get('manifest_pass')!=298:raise GateError('LEGACY_SENDER_AUDIT_INVALID')
 expected={'manifest_n':9,'pass':9,'bootstrap_raw_n':7,'root_new_rpc_n':2,'snapshot_nonce_latest_pending':318,'old_journal_full_n':188,'old_pending_unknown_sendstart_n':15,'all_old_uncertainty_nonces':[256,257],'old_raw_nonce_consumed_by_chain':True,'last_nonce317_tx_chain_verified':True,'header_receipt_hash_agreement':True}
 if any(rs.get(k)!=v for k,v in expected.items()):raise GateError('LEGACY_ROOT_RECONCILIATION_FIELDS_INVALID')
 if not str(rs.get('utc','')).startswith('2026-10-14T') or rs.get('spent_today_wei_snapshot')!=0 or rs.get('envelope_spent_wei_snapshot')!=0:raise GateError('LEGACY_SNAPSHOT_SCOPE_INVALID')
 journal=hist.get('journal_rows',[])
 if len(journal)!=188 or hist.get('journal_sha256')!=prod.get('c006',{}).get('journal_sha256'):raise GateError('LEGACY_JOURNAL_SHA_OR_COUNT_INVALID')
 uncertain=[x for x in journal if x.get('status') in ('PENDING','UNKNOWN','SEND_START')]
 nonces=tuple(sorted({int(x['nonce']) for x in uncertain if x.get('nonce') is not None}))
 if len(uncertain)!=15 or nonces!=(256,257) or any(int(x.get('nonce',999999))>=318 for x in uncertain):raise GateError('LEGACY_UNCERTAINTY_SCOPE_INVALID')
 hist_results=[verify_raw_record(x) for x in hist.get('rpc_records',[])]
 tx=next((d.get('result') for d in hist_results if isinstance(d.get('result'),dict) and d['result'].get('hash')=='0xcacdefa463604adeb4a78ef88e951c883811925964a71b7aca14a5f580292139'),None)
 if tx is None or parse_hex(tx.get('nonce'))!=317 or tx.get('from','').lower()!=EOA.lower() or parse_hex(tx.get('chainId'))!=CHAIN_ID:raise GateError('LEGACY_NONCE317_TX_INVALID')
 if parse_hex(tx.get('blockNumber'))!=87736541 or tx.get('blockHash')!='0x9e2e8c161101d117307fb35f2f4085055b2c67dfb10f4269c9b9dab410037918':raise GateError('LEGACY_NONCE317_BLOCK_INVALID')
 records=prod.get('rpc_records',[]);results=[verify_raw_record(x) for x in records];methods=[x.get('method') for x in records]
 by={}
 for m,d in zip(methods,results):by.setdefault(m,[]).append(d['result'])
 if len(records)!=7 or parse_hex(by['eth_getTransactionCount'][0])!=318 or parse_hex(by['eth_getTransactionCount'][1])!=318 or by['eth_getCode'][0]!='0x':raise GateError('LEGACY_CURRENT_NONCE_OR_CODE_INVALID')
 receipt=by['eth_getTransactionReceipt'][0];header=by['eth_getBlockByNumber'][0];head=parse_hex(by['eth_blockNumber'][0])
 if receipt.get('status')!='0x1' or receipt.get('transactionHash')!=tx['hash'] or parse_hex(receipt.get('blockNumber'))!=87736541 or receipt.get('blockHash')!=header.get('hash') or parse_hex(header.get('timestamp'))!=1791917165 or head<87736541:raise GateError('LEGACY_NONCE317_RECEIPT_HEADER_INVALID')
 if parse_hex(receipt.get('gasUsed'))*parse_hex(receipt.get('effectiveGasPrice'))!=424578000000:raise GateError('LEGACY_NONCE317_FEE_INVALID')
 return {'journal_sha256':hist['journal_sha256'],'journal_rows':188,'uncertain_rows':15,'uncertain_nonces':[256,257],'covered_nonce':318,'source_sha256':{p.name:sha256(p.read_bytes()) for p in files}}

@dataclass(frozen=True)
class BootstrapProof:
 proof_sha256:str
 snapshot_utc:str
 baseline_nonce:int
 old_journal_sha256:str
 legacy_uncertain_rows:int
 legacy_uncertain_nonces:tuple[int,...]
 source_files:dict[str,str]
 utc_day:str=''
 daily_gas_spent_wei:int=0
 envelope_spent_wei:int=0
 baseline_balance_wei:int=0
 covered_through_nonce:int=0
 previous_proof_sha256:str|None=None
 rebuild_program_sha256:str=REBUILD_PROGRAM_SHA
 daily_rebuilt:bool=False
 @classmethod
 def mock_for_tests(cls)->'BootstrapProof':
  return cls('0'*64,'2026-10-14T21:35:00Z',318,'0'*64,0,(),{'fixture':'unit-test-only'},'2026-10-14',0,0,2_000_000_000_000_000_000,318,None,REBUILD_PROGRAM_SHA,False)
 @classmethod
 def load(cls,evidence_dir:Path)->'BootstrapProof':
  proof_path=evidence_dir/'daily-bootstrap-proof.json'; input_path=evidence_dir/'daily-rebuild-input.json'
  if not proof_path.is_file() or not input_path.is_file(): raise GateError('DAILY_REBUILD_PROOF_OR_INPUT_MISSING_UNKNOWN')
  try:
   import native_ledger_rebuild as rebuild
   program=evidence_dir/REBUILD_PROGRAM
   if not program.is_file() or sha256(program.read_bytes())!=REBUILD_PROGRAM_SHA: raise GateError('REBUILDER_PROGRAM_SHA_MISMATCH')
   if sha256(Path(__file__).with_name(REBUILD_PROGRAM).read_bytes())!=REBUILD_PROGRAM_SHA: raise GateError('LOADED_REBUILDER_SOURCE_SHA_MISMATCH')
   inp=json.loads(input_path.read_text()); proof=json.loads(proof_path.read_text())
   actual=rebuild.rebuild(inp,expected_program_sha256=REBUILD_PROGRAM_SHA,actual_program_sha256=sha256(program.read_bytes()))
   if actual.get('proof_mode')!='current_day': raise GateError('BOOTSTRAP_PROOF_NOT_CURRENT_DAY_MODE')
   if proof!=actual: raise GateError('DAILY_REBUILD_PROOF_REPLAY_MISMATCH')
   legacy=validate_legacy_reconciliation(evidence_dir)
   if inp.get('legacy_reconciliation')!=legacy or proof.get('legacy_reconciliation_sha256')!=sha256(canonical_json(legacy)):raise GateError('LEGACY_RECONCILIATION_NOT_BOUND_IN_DAILY_PROOF')
   source_hashes={p.name:sha256(p.read_bytes()) for p in [input_path,proof_path,program,*[evidence_dir/n for n in ('bootstrap-root-reconciled.json','sender-r2-root-audit.json','root-sample.stdout','bootstrap-readonly.stdout','prod-raw-rpc-evidence.json')]]}
   return cls(proof['proof_sha256'],proof['utc_day']+'T00:00:00Z',int(proof['baseline_nonce']),legacy['journal_sha256'],legacy['uncertain_rows'],tuple(legacy['uncertain_nonces']),source_hashes,proof['utc_day'],int(proof['daily_gas_spent_wei']),int(proof['envelope_spent_through_day_wei']),int(proof['baseline_balance_wei']),int(proof['covered_through_nonce']),proof.get('previous_proof_sha256'),REBUILD_PROGRAM_SHA,True)
  except GateError: raise
  except Exception as e: raise GateError('DAILY_REBUILD_INPUT_UNKNOWN:'+type(e).__name__+':'+str(e)) from None
 def authorize_genesis(self,now_utc:str,latest:int,pending:int,*,allow_test_fixture:bool=False)->dict:
  try: now=datetime.strptime(now_utc,'%Y-%m-%dT%H:%M:%SZ').replace(tzinfo=timezone.utc); start=datetime.strptime(WINDOW_START,'%Y-%m-%dT%H:%M:%SZ').replace(tzinfo=timezone.utc); end=datetime.strptime(WINDOW_END,'%Y-%m-%dT%H:%M:%SZ').replace(tzinfo=timezone.utc)
  except Exception: raise GateError('BOOTSTRAP_CLOCK_INVALID') from None
  if not start<=now<=end: raise GateError('BOOTSTRAP_SNAPSHOT_OUTSIDE_CURRENT_AUTH_WINDOW')
  if not self.daily_rebuilt and not allow_test_fixture: raise GateError('DAILY_REBUILD_PROOF_NOT_VERIFIED')
  if self.daily_rebuilt and (self.rebuild_program_sha256!=REBUILD_PROGRAM_SHA or self.utc_day!=now.strftime('%Y-%m-%d')): raise GateError('DAILY_PROOF_PROGRAM_OR_DAY_STALE')
  if latest!=self.covered_through_nonce or pending!=latest: raise GateError('BOOTSTRAP_EXTERNAL_NONCE_OR_PENDING_UNKNOWN')
  return {'baseline_nonce':latest,'utc_day':now.strftime('%Y-%m-%d'),'day_spent_snapshot_wei':self.daily_gas_spent_wei,'envelope_spent_snapshot_wei':self.envelope_spent_wei,'baseline_balance_wei':self.baseline_balance_wei,'legacy_scope':'verified daily rebuild proof; legacy uncertain nonce treatment is inherited only from proof inputs','proof_sha256':self.proof_sha256,'rebuild_program_sha256':self.rebuild_program_sha256,'previous_proof_sha256':self.previous_proof_sha256,'daily_rebuilt':self.daily_rebuilt}

class NativeWeiLedger:
 def __init__(self,path:Path):self.path=path
 def exists(self)->bool:
  try:self.path.lstat();return True
  except FileNotFoundError:return False
  except OSError:raise GateError('LEDGER_LSTAT_UNKNOWN') from None
 def _load(self,*,allow_pending:bool=False)->tuple[list[dict],dict]:
  try:events=parse_jsonl(self.path.read_bytes())
  except FileNotFoundError:raise GateError('LEDGER_MISSING_UNKNOWN_NOT_ZERO') from None
  if not events or events[0].get('schema')!=LEDGER_SCHEMA or events[0].get('event')!='bootstrap':raise GateError('LEDGER_GENESIS_OR_SCHEMA_INVALID')
  g=events[0]
  if type(g.get('baseline_nonce')) is not int or g['baseline_nonce']<0:raise GateError('LEDGER_GENESIS_BINDING_INVALID')
  prior_event_sha=None
  for e in events:
   body={k:v for k,v in e.items() if k!='event_sha256'}
   if e.get('previous_event_sha256')!=prior_event_sha or e.get('event_sha256')!=sha256(canonical_json(body)):raise GateError('LEDGER_EVENT_HASH_CHAIN_INVALID')
   prior_event_sha=e['event_sha256']
  if g.get('proof_sha256')!=g.get('daily_proof_sha256'):raise GateError('LEDGER_GENESIS_PROOF_BINDING_INVALID')
  expected_seq=0; reservations={};daily={};envelope=0;next_nonce=g['baseline_nonce'];unknown_reservations=set();unknown=False;stop=False;consec_reverts=0;max_reverts=0;rollback_by_day={};last_proof_sha=g.get('daily_proof_sha256');last_proof_day=g.get('utc_day');covered_nonce=int(g.get('covered_through_nonce',g['baseline_nonce']))
  for e in events:
   if e.get('schema')!=LEDGER_SCHEMA or e.get('seq')!=expected_seq:raise GateError('LEDGER_SEQUENCE_OR_SCHEMA_DRIFT')
   expected_seq+=1
   typ=e.get('event')
   if typ=='bootstrap':
    if e is not g or e.get('deployer','').lower()!=EOA.lower() or e.get('chain_id')!=CHAIN_ID or e.get('rebuild_program_sha256')!=REBUILD_PROGRAM_SHA or not re.fullmatch(r'[0-9a-f]{64}',str(e.get('proof_sha256',''))) or e.get('window_start_utc')!=WINDOW_START:raise GateError('LEDGER_GENESIS_BINDING_INVALID')
    if type(e.get('snapshot_day_spent_wei')) is not int or e['snapshot_day_spent_wei']<0 or type(e.get('snapshot_envelope_spent_wei')) is not int or e['snapshot_envelope_spent_wei']<e['snapshot_day_spent_wei']:raise GateError('LEDGER_GENESIS_SNAPSHOT_INVALID')
    daily[e['utc_day']]=e['snapshot_day_spent_wei']; envelope=e['snapshot_envelope_spent_wei']
   elif typ=='daily_proof':
    if e.get('rebuild_program_sha256')!=REBUILD_PROGRAM_SHA or not re.fullmatch(r'[0-9a-f]{64}',str(e.get('daily_proof_sha256',''))) or e.get('previous_proof_sha256')!=last_proof_sha:raise GateError('DAILY_PROOF_CHAIN_OR_PROGRAM_MISMATCH')
    day=e.get('utc_day');day_spent=e.get('daily_gas_spent_wei');env=e.get('envelope_spent_through_day_wei');covered=e.get('covered_through_nonce')
    try: parsed_day=datetime.strptime(day,'%Y-%m-%d').date(); prev_day=datetime.strptime(last_proof_day,'%Y-%m-%d').date()
    except Exception: raise GateError('DAILY_PROOF_DAY_INVALID') from None
    if parsed_day != prev_day+__import__('datetime').timedelta(days=1) or type(day_spent) is not int or day_spent<daily.get(day,0) or type(env) is not int or env<envelope or type(covered) is not int or covered<next_nonce:raise GateError('DAILY_PROOF_REPLAY_OR_CARRY_REGRESSION')
    if reservations or unknown:raise GateError('DAILY_PROOF_WITH_PENDING_RESERVATION_UNKNOWN')
    daily[day]=day_spent;envelope=env;next_nonce=covered;covered_nonce=covered;last_proof_sha=e['daily_proof_sha256'];last_proof_day=day
   elif typ=='reserve':
    rid=e.get('reservation_id');amount=e.get('max_cost_wei');nonce=e.get('nonce');stage=e.get('stage')
    if not rid or rid in reservations or not isinstance(amount,int) or amount<=0 or not isinstance(nonce,int) or stage not in ('create','smoke','arb'):raise GateError('LEDGER_RESERVE_INVALID')
    cap={'create':CREATE_CAP,'smoke':SMOKE_CAP}.get(stage)
    if cap is None or amount>cap or e.get('window_start_utc')!=WINDOW_START or not re.fullmatch(r'\d{4}-\d{2}-\d{2}',str(e.get('utc_day',''))):raise GateError('LEDGER_RESERVE_SCOPE_OR_CAP_INVALID')
    if nonce!=next_nonce:raise GateError('LEDGER_NONCE_NOT_CONTIGUOUS')
    reservations[rid]=e
    daily[e['utc_day']]=daily.get(e['utc_day'],0)+amount
    if e.get('window_start_utc')==WINDOW_START:envelope+=amount
   elif typ in ('settle','unknown','not_submitted'):
    rid=e.get('reservation_id')
    if rid not in reservations:raise GateError('LEDGER_TERMINAL_WITHOUT_RESERVATION')
    if typ=='unknown':
     if rid in unknown_reservations:raise GateError('LEDGER_DUPLICATE_UNKNOWN')
     unknown_reservations.add(rid);unknown=True;continue
    if typ=='not_submitted':
     if rid not in (NOT_SUBMITTED_RESERVATION,T472_NOT_SUBMITTED_RESERVATION) or rid not in unknown_reservations:raise GateError('NOT_SUBMITTED_NOT_AUTHORIZED_UNKNOWN')
     proof_fields=('reservation_id','nonce_latest','nonce_pending','balance_before_wei','balance_after_wei','submit_audit_present','onchain_trace_present','failure_code','artifacts','evidence_sha256')
     if rid==T472_NOT_SUBMITTED_RESERVATION:proof_fields+=('signer_constructed','key_read_state','signing_invoked','signed_transaction_returned','test_only','authorized_live_out_dir','checked_live_out_dir','lock_acquired_utc','lock_acquired_source')
     proof={'schema':e.get('evidence_schema'),**{k:e.get(k) for k in proof_fields}}
     if rid==NOT_SUBMITTED_RESERVATION:
      _validate_not_submitted_evidence(proof);expected_reserve=NOT_SUBMITTED_RESERVE_WEI;validator_nonce=NOT_SUBMITTED_NONCE
     else:
      _validate_t472_not_submitted_evidence(proof);expected_reserve=T472_NOT_SUBMITTED_RESERVE_WEI;validator_nonce=T472_NOT_SUBMITTED_NONCE
     r=reservations[rid]
     if type(r.get('nonce')) is not int or r['nonce']!=validator_nonce or type(r.get('max_cost_wei')) is not int or r['max_cost_wei']!=expected_reserve or type(e.get('released_reserve_wei')) is not int or e['released_reserve_wei']!=expected_reserve or type(e.get('actual_fee_wei')) is not int or e['actual_fee_wei']!=0 or type(e.get('nonce_after')) is not int or e['nonce_after']!=validator_nonce:raise GateError('NOT_SUBMITTED_RESERVATION_BINDING_INVALID')
     amount=expected_reserve;day=r['utc_day']
     if daily.get(day,0)<amount or envelope<amount or next_nonce!=validator_nonce:raise GateError('NOT_SUBMITTED_LEDGER_STATE_INVALID')
     reservations.pop(rid);unknown_reservations.remove(rid);daily[day]-=amount
     if r.get('window_start_utc')==WINDOW_START:envelope-=amount
     unknown=bool(unknown_reservations);continue
    r=reservations.pop(rid);fee=e.get('actual_fee_wei')
    if not isinstance(fee,int) or fee<0 or fee>int(r['max_cost_wei']):raise GateError('LEDGER_ACTUAL_FEE_INVALID')
    daily[r['utc_day']]+=fee-int(r['max_cost_wei'])
    if r.get('window_start_utc')==WINDOW_START:envelope+=fee-int(r['max_cost_wei'])
    next_nonce=max(next_nonce,int(r['nonce'])+1)
    if e.get('reverted') is True:
     consec_reverts+=1;max_reverts=max(max_reverts,consec_reverts);rollback_by_day[r['utc_day']]=rollback_by_day.get(r['utc_day'],0)+fee
    else:consec_reverts=0
    if e.get('net_loss') is True:stop=True
   elif typ=='stop':stop=True
   else:raise GateError('LEDGER_EVENT_UNKNOWN')
  if (reservations or unknown) and not allow_pending:raise GateError('LEDGER_PENDING_OR_UNKNOWN_NOT_TERMINAL')
  if stop or max_reverts>=10:raise GateError('LEDGER_FUSE_STOPPED')
  return events,{'day_spent_wei':daily,'envelope_spent_wei':envelope,'next_nonce':next_nonce,'rollback_by_day':rollback_by_day,'events':len(events),'pending_reservations':reservations,'unknown':unknown,'unknown_reservations':sorted(unknown_reservations),'consecutive_reverts':consec_reverts,'last_proof_sha256':last_proof_sha,'last_proof_day':last_proof_day,'covered_through_nonce':covered_nonce}
 def evaluate(self,*,today:str,observed_latest:int,observed_pending:int,stage:str,new_cost:int,balance:int,daily_proof:BootstrapProof|None=None)->dict:
  if not self.exists():raise GateError('LEDGER_NEEDS_BOOTSTRAP_NOT_ZERO')
  events,state=self._load()
  if observed_latest!=observed_pending:raise GateError('CHAIN_NONCE_LATEST_PENDING_MISMATCH')
  nonce_mismatch=observed_latest!=state['next_nonce']
  proof_covers_nonce=daily_proof is not None and daily_proof.daily_rebuilt and daily_proof.covered_through_nonce==observed_latest and daily_proof.previous_proof_sha256==state['last_proof_sha256']
  if nonce_mismatch and not proof_covers_nonce:raise GateError('EXTERNAL_EOA_NONCE_UNACCOUNTED_UNKNOWN')
  # A complete local hash chain through the observed nonce is already the accounting
  # source. Applying an unrelated/stale bootstrap proof here would reset or regress it.
  if not nonce_mismatch:daily_proof=None
  cap={'create':CREATE_CAP,'smoke':SMOKE_CAP}.get(stage)
  if cap is None:raise GateError('ARB_STAGE_NOT_AUTHORIZED_IN_THIS_COMPONENT')
  if new_cost>cap:raise GateError('STAGE_CAP_EXCEEDED')
  d=state['day_spent_wei'].get(today,0);e=state['envelope_spent_wei'];r=state['rollback_by_day'].get(today,0)
  if daily_proof is not None:
   if not daily_proof.daily_rebuilt or daily_proof.rebuild_program_sha256!=REBUILD_PROGRAM_SHA or daily_proof.utc_day!=today or daily_proof.covered_through_nonce!=observed_latest:raise GateError('DAILY_PROOF_NOT_CURRENT_OR_COVERING_NONCE')
   if daily_proof.proof_sha256!=state['last_proof_sha256'] and daily_proof.previous_proof_sha256!=state['last_proof_sha256']:raise GateError('DAILY_PROOF_NOT_LINKED_TO_LEDGER')
   if daily_proof.envelope_spent_wei<e or daily_proof.daily_gas_spent_wei<d:raise GateError('DAILY_PROOF_CARRY_REGRESSION')
   d=daily_proof.daily_gas_spent_wei;e=daily_proof.envelope_spent_wei
  if d+new_cost>DAY_CAP or e+new_cost>ENVELOPE_CAP or balance-new_cost<NATIVE_FLOOR or r>REVERT_DAY_CAP:raise GateError('WEI_BUDGET_OR_FLOOR_EXCEEDED')
  return {'day_prior_wei':d,'envelope_prior_wei':e,'pending_reserve_wei':0,'new_cost_wei':new_cost,'available_day_wei':DAY_CAP-d,'available_envelope_wei':ENVELOPE_CAP-e,'next_nonce':state['next_nonce'],'rollback_today_wei':r,'event_count':state['events']}
 def initialize(self,proof:BootstrapProof,*,now_utc:str,latest:int,pending:int,lock_token:object)->dict:
  if not getattr(lock_token,'held',False):raise GateError('BOOTSTRAP_REQUIRES_WALLET_FLOCK')
  genesis=proof.authorize_genesis(now_utc,latest,pending,allow_test_fixture=bool(getattr(lock_token,'test_only',False)))
  ev={'schema':LEDGER_SCHEMA,'seq':0,'event':'bootstrap','created_utc':now_utc,'deployer':EOA,'chain_id':CHAIN_ID,'sender_sha256':SENDER_SHA,'source_sha256':SOURCE_SHA,'runtime_sha256':RUNTIME_SHA,'initcode_sha256':INITCODE_SHA,'window_start_utc':WINDOW_START,'window_end_utc':WINDOW_END,'baseline_nonce':latest,'utc_day':genesis['utc_day'],'snapshot_day_spent_wei':genesis['day_spent_snapshot_wei'],'snapshot_envelope_spent_wei':genesis['envelope_spent_snapshot_wei'],'proof_sha256':proof.proof_sha256,'rebuild_program_sha256':proof.rebuild_program_sha256,'daily_proof_sha256':proof.proof_sha256,'daily_proof_previous_sha256':proof.previous_proof_sha256,'covered_through_nonce':genesis['baseline_nonce'],'proof_source_sha256':proof.old_journal_sha256,'legacy_uncertain_rows':proof.legacy_uncertain_rows,'legacy_uncertain_nonces':list(proof.legacy_uncertain_nonces),'legacy_status_terminal':False,'legacy_scope':genesis['legacy_scope'],'previous_event_sha256':None}
  ev['event_sha256']=sha256(canonical_json(ev))
  self.path.parent.mkdir(parents=True,exist_ok=True)
  fd=os.open(self.path,os.O_WRONLY|os.O_CREAT|os.O_EXCL|getattr(os,'O_NOFOLLOW',0),0o600)
  with os.fdopen(fd,'wb') as f:f.write(canonical_json(ev)+b'\n');f.flush();os.fsync(f.fileno())
  return ev
 def apply_daily_proof(self,proof:BootstrapProof,*,lock_token:object)->dict:
  if not getattr(lock_token,'held',False): raise GateError('DAILY_PROOF_APPEND_REQUIRES_WALLET_FLOCK')
  if not proof.daily_rebuilt or proof.rebuild_program_sha256!=REBUILD_PROGRAM_SHA: raise GateError('DAILY_PROOF_NOT_REBUILT_BY_PINNED_PROGRAM')
  events,state=self._load()
  if proof.proof_sha256==state['last_proof_sha256']: return {'status':'ALREADY_APPLIED','proof_sha256':proof.proof_sha256}
  try:
   if datetime.strptime(proof.utc_day,'%Y-%m-%d').date()!=datetime.strptime(state['last_proof_day'],'%Y-%m-%d').date()+__import__('datetime').timedelta(days=1):raise GateError('DAILY_PROOF_DAY_NOT_NEXT')
  except GateError: raise
  except Exception: raise GateError('DAILY_PROOF_DAY_INVALID') from None
  if proof.previous_proof_sha256!=state['last_proof_sha256'] or proof.envelope_spent_wei<state['envelope_spent_wei'] or proof.covered_through_nonce<state['next_nonce']: raise GateError('DAILY_PROOF_CHAIN_OR_CARRY_INVALID')
  ev={'event':'daily_proof','daily_proof_sha256':proof.proof_sha256,'previous_proof_sha256':proof.previous_proof_sha256,'rebuild_program_sha256':proof.rebuild_program_sha256,'utc_day':proof.utc_day,'daily_gas_spent_wei':proof.daily_gas_spent_wei,'envelope_spent_through_day_wei':proof.envelope_spent_wei,'covered_through_nonce':proof.covered_through_nonce,'baseline_nonce':proof.baseline_nonce,'source_sha256':proof.source_files}
  return self._append_event(ev,lock_token=lock_token)
 def append(self,event:dict,*,lock_token:object)->dict:
  if event.get('event')=='daily_proof':raise GateError('DAILY_PROOF_MUST_USE_VERIFIED_REBUILD_PATH')
  if event.get('event')=='not_submitted':raise GateError('NOT_SUBMITTED_MUST_USE_EVIDENCE_API')
  return self._append_event(event,lock_token=lock_token)
 def append_not_submitted(self,evidence:dict,*,lock_token:object)->dict:
  if not getattr(lock_token,'held',False):raise GateError('NOT_SUBMITTED_REQUIRES_WALLET_FLOCK')
  digest=_validate_not_submitted_evidence(evidence);_,state=self._load(allow_pending=True)
  rid=evidence['reservation_id'];r=state['pending_reservations'].get(rid)
  if r is None or rid not in state['unknown_reservations']:raise GateError('NOT_SUBMITTED_RESERVATION_NOT_PENDING_UNKNOWN')
  if r.get('nonce')!=NOT_SUBMITTED_NONCE or r.get('max_cost_wei')!=NOT_SUBMITTED_RESERVE_WEI or state['next_nonce']!=NOT_SUBMITTED_NONCE:raise GateError('NOT_SUBMITTED_RESERVATION_BINDING_INVALID')
  ev={'event':'not_submitted','reservation_id':rid,'closed_utc':utc_now(),'reason':'PROVEN_NO_SUBMISSION_NONCE_UNCONSUMED','evidence_schema':evidence['schema']}
  ev.update({k:evidence[k] for k in ('nonce_latest','nonce_pending','balance_before_wei','balance_after_wei','submit_audit_present','onchain_trace_present','failure_code','artifacts')})
  ev.update({'evidence_sha256':digest,'released_reserve_wei':NOT_SUBMITTED_RESERVE_WEI,'actual_fee_wei':0,'nonce_after':NOT_SUBMITTED_NONCE})
  return self._append_event(ev,lock_token=lock_token)
 def append_t472_final_sign_boundary_once(self,evidence:dict,*,lock_token:object,live_out_dir:Path)->dict:
  if not getattr(lock_token,'held',False):raise GateError('T472_APPEND_REQUIRES_WALLET_FLOCK')
  try:raw=self.path.read_bytes()
  except OSError:raise GateError('T472_LEDGER_READ_FAILED') from None
  if sha256(raw)!=T472_LEDGER_SHA256:raise GateError('T472_LEDGER_SHA_MISMATCH')
  events,state=self._load(allow_pending=True)
  if len(events)!=8 or state['next_nonce']!=319 or state['unknown_reservations']!=[T472_NOT_SUBMITTED_RESERVATION]:raise GateError('T472_LEDGER_STATE_MISMATCH')
  digest=_validate_t472_not_submitted_evidence(evidence)
  test_only=bool(getattr(lock_token,'test_only',False))
  if evidence.get('test_only') is not test_only:raise GateError('T472_TEST_MODE_BINDING_INVALID')
  if not test_only and (live_out_dir!=Path(T472_LIVE_OUT_DIR) or evidence.get('authorized_live_out_dir')!=T472_LIVE_OUT_DIR):raise GateError('T472_PRODUCTION_LIVE_OUT_PATH_BINDING_INVALID')
  if evidence.get('checked_live_out_dir')!=str(live_out_dir):raise GateError('T472_LIVE_OUT_PATH_BINDING_INVALID')
  _check_t472_live_out_absent(live_out_dir)
  rid=evidence.get('reservation_id');reservation=state['pending_reservations'].get(rid)
  if rid!=T472_NOT_SUBMITTED_RESERVATION or reservation is None:raise GateError('T472_TARGET_NOT_PENDING_UNKNOWN')
  if reservation.get('nonce')!=319 or reservation.get('max_cost_wei')!=T472_NOT_SUBMITTED_RESERVE_WEI:raise GateError('T472_RESERVATION_BINDING_INVALID')
  ev={'event':'not_submitted','reservation_id':rid,'closed_utc':utc_now(),'reason':T472_FAILURE,'evidence_schema':evidence['schema']}
  rec=json.loads(Path(evidence['artifacts']['readonly_reconcile']['path']).read_text())
  try:
   captured=datetime.fromisoformat(rec['captured_utc'].replace('Z','+00:00')).astimezone(timezone.utc)
   age=(datetime.now(timezone.utc)-captured).total_seconds()
  except Exception:raise GateError('T472_RECONCILIATION_TIME_INVALID') from None
  if age<0 or age>120:raise GateError('T472_RECONCILIATION_TOO_OLD')
  ev.update({k:evidence[k] for k in ('nonce_latest','nonce_pending','balance_before_wei','balance_after_wei','signer_constructed','key_read_state','signing_invoked','signed_transaction_returned','submit_audit_present','onchain_trace_present','failure_code','artifacts','test_only','authorized_live_out_dir','checked_live_out_dir','lock_acquired_utc','lock_acquired_source')})
  ev.update({'evidence_sha256':digest,'released_reserve_wei':T472_NOT_SUBMITTED_RESERVE_WEI,'actual_fee_wei':0,'nonce_after':319})
  return self._append_event(ev,lock_token=lock_token)
 def _append_event(self,event:dict,*,lock_token:object)->dict:
  if not getattr(lock_token,'held',False):raise GateError('LEDGER_APPEND_REQUIRES_WALLET_FLOCK')
  if any(k in event for k in ('schema','seq')):raise GateError('LEDGER_EVENT_RESERVED_KEYS')
  events,_=self._load(allow_pending=True);ev={'schema':LEDGER_SCHEMA,'seq':len(events),**event,'previous_event_sha256':events[-1]['event_sha256'] if events else None}
  ev['event_sha256']=sha256(canonical_json(ev))
  data=canonical_json(ev)+b'\n';fd=os.open(self.path,os.O_WRONLY|os.O_APPEND|getattr(os,'O_NOFOLLOW',0))
  with os.fdopen(fd,'ab') as f:f.write(data);f.flush();os.fsync(f.fileno())
  return ev

class WalletLock:
 def __init__(self,path:Path,*,test_only=False):self.path=path;self.test_only=test_only;self.fd=None;self.held=False;self.identity=None;self.acquired_utc=None;self.acquired_source='WalletLock.acquired_utc_after_flock'
 def __enter__(self):
  if not self.test_only and self.path!=Path('/home/ubuntu/ohio_research/probe-wallet.lock'):raise GateError('WALLET_LOCK_PATH_NOT_CANONICAL')
  st=self.path.stat(follow_symlinks=False)
  if not stat.S_ISREG(st.st_mode) or self.path.is_symlink():raise GateError('WALLET_LOCK_NOT_REGULAR')
  self.fd=os.open(self.path,os.O_RDWR|getattr(os,'O_NOFOLLOW',0));fst=os.fstat(self.fd)
  if (st.st_dev,st.st_ino)!=(fst.st_dev,fst.st_ino):raise GateError('WALLET_LOCK_INODE_CHANGED')
  try:fcntl.flock(self.fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
  except BlockingIOError:os.close(self.fd);self.fd=None;raise GateError('WALLET_LOCK_BUSY') from None
  self.held=True;self.identity=(fst.st_dev,fst.st_ino);self.acquired_utc=utc_now();return self
 def __exit__(self,*exc):
  if self.fd is not None:os.close(self.fd)
  self.held=False;return False

STOP_SENTINELS=(Path('/home/ubuntu/ohio_research/control/PROBE_STOP'),Path('/home/ubuntu/ohio_research/control/PROBE_LITE_STOP'),Path('/home/ubuntu/ohio_research/control/RH_V2_LIVE_STOP'))
def inspect_stop_union(paths=STOP_SENTINELS)->dict:
 found=[];clear=[];unknown=[]
 for p in paths:
  try:p.lstat();found.append(str(p))
  except FileNotFoundError:clear.append(str(p))
  except OSError as e:unknown.append({'path':str(p),'error':type(e).__name__})
 if found:return {'state':'STOP','found':found,'clear':clear,'unknown':unknown}
 if unknown:return {'state':'UNKNOWN','found':found,'clear':clear,'unknown':unknown}
 return {'state':'CLEAR','found':[],'clear':clear,'unknown':[]}
