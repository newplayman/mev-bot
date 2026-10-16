import hashlib,importlib.util,json,os,shutil,socket,stat,sys,tempfile
from pathlib import Path
from unittest.mock import patch
root=Path(__file__).parent/'candidate'; retained=Path(__file__).parent/'retained-tempdirs';tempfile.tempdir=str(retained);sys.path.insert(0,str(root));import native_wei as nw;import append_not_submitted_once as app
# No networking or deletion in this offline manual counterexample harness.
def deny(*a,**k):raise PermissionError('T452_OFFLINE_OR_NO_DELETE_GUARD')
socket.create_connection=deny;socket.socket.connect=deny;socket.socket.connect_ex=deny;socket.socket.sendto=deny
os.unlink=deny;os.remove=deny;os.rmdir=deny;Path.unlink=deny;Path.rmdir=deny;shutil.rmtree=deny
fixture=root/'test-fixtures/production-ledger-readonly-copy.jsonl'
def proof():
 base=root/'test-fixtures/original-failure';e={'schema':nw.NOT_SUBMITTED_PROOF_SCHEMA,'reservation_id':nw.NOT_SUBMITTED_RESERVATION,'nonce_latest':319,'nonce_pending':319,'balance_before_wei':1798090000727195,'balance_after_wei':1798090000727195,'submit_audit_present':False,'onchain_trace_present':False,'failure_code':'SIGN_FAILED_REDACTED','artifacts':{}}
 for key,name in [('failure','REPORT-T273-LIVE-001.md'),('readonly_reconcile','readonly-reconcile.stdout')]:
  p=base/name;e['artifacts'][key]={'path':str(p.resolve()),'sha256':hashlib.sha256(p.read_bytes()).hexdigest()}
 e['evidence_sha256']=hashlib.sha256(nw.canonical_json(e)).hexdigest();return e
class FakeLock:
 held=True
 def __enter__(self):return self
 def __exit__(self,*a):return False
class FakeRpc:
 def __init__(self):self.calls=[]
 def __call__(self,m,p,i):
  self.calls.append(m);v={'eth_chainId':'0x1237','eth_getTransactionCount':'0x13f','eth_getBalance':'0x6663f76dd1a7b'}[m]
  if m=='eth_getTransactionCount' and p[-1]=='latest':v='0x13f'
  if m=='eth_getTransactionCount' and p[-1]=='pending':v='0x13f'
  return {'jsonrpc':'2.0','id':i,'method':m,'params':p},json.dumps({'jsonrpc':'2.0','id':i,'result':v}),200
# Permanent path references: a separate valid copy then self-consistent altered copies that point to missing/changed artifacts.
base=Path(tempfile.mkdtemp(prefix='t452-negative-artifact-',dir=retained));ledger=base/'valid.jsonl';shutil.copyfile(fixture,ledger)
nw.NativeWeiLedger(ledger).append_not_submitted(proof(),lock_token=FakeLock())
valid_events=nw.NativeWeiLedger(ledger)._load()[0]
old_prefix=Path(fixture).read_bytes().splitlines();new_prefix=ledger.read_bytes().splitlines()[:5]
assert old_prefix==new_prefix and [json.loads(x)['seq'] for x in new_prefix]==[0,1,2,3,4]
def altered_ledger(label,path,create_copy=False):
 events=[json.loads(x) for x in ledger.read_bytes().splitlines()]
 e=events[-1];e['artifacts']['failure']['path']=str(path)
 body={'schema':e['evidence_schema'],**{k:e.get(k) for k in ('reservation_id','nonce_latest','nonce_pending','balance_before_wei','balance_after_wei','submit_audit_present','onchain_trace_present','failure_code','artifacts','evidence_sha256')}}
 body.pop('evidence_sha256',None);e['evidence_sha256']=nw.sha256(nw.canonical_json(body))
 evbody={k:v for k,v in e.items() if k!='event_sha256'};e['event_sha256']=nw.sha256(nw.canonical_json(evbody))
 dest=base/(label+'.jsonl')
 with dest.open('xb') as f:f.write(b'\n'.join(nw.canonical_json(x) for x in events)+b'\n')
 try:nw.NativeWeiLedger(dest)._load();return 'UNEXPECTED_ACCEPT'
 except nw.GateError as ex:return type(ex).__name__+':'+str(ex)
missing=base/'never-created'/'original-failure-report.md'
missing_result=altered_ledger('missing-path',missing)
changed=base/'tamper-copy'/'original-failure-report.md';changed.parent.mkdir();b=(root/'test-fixtures/original-failure/REPORT-T273-LIVE-001.md').read_bytes()
with changed.open('xb') as f:f.write(b+b' ')
changed_result=altered_ledger('changed-copy',changed)
# Existing permanent directory must fail before any RPC/ledger mutation.
base2=Path(tempfile.mkdtemp(prefix='t452-existing-evidence-',dir=retained));l2=base2/'ledger.jsonl';shutil.copyfile(fixture,l2);live=base2/'live';live.mkdir();ev=base2/'evidence';ev.mkdir();sentinel=ev/'sentinel';sentinel_bytes=b'keep-existing';
with sentinel.open('xb') as f:f.write(sentinel_bytes)
rpc=FakeRpc();before=l2.read_bytes()
with patch.object(app,'LEDGER',l2),patch.object(app,'LIVE_OUT',live),patch.object(app,'EVIDENCE_DIR',ev):
 try:app.reconcile_and_append_once(ledger=l2,lock_factory=FakeLock,rpc_call=rpc,evidence_dir=ev,live_out=live,failure=app.FAILURE);existing='UNEXPECTED_ACCEPT'
 except app.Stop as ex:existing=str(ex)
assert l2.read_bytes()==before and rpc.calls==[] and sentinel.read_bytes()==sentinel_bytes
# Simulate a file collision between exclusive mkdir and O_EXCL create; existing bytes must survive and no RPC/append follows.
base3=Path(tempfile.mkdtemp(prefix='t452-existing-file-',dir=retained));l3=base3/'ledger.jsonl';shutil.copyfile(fixture,l3);live3=base3/'live';live3.mkdir();ev3=base3/'evidence';rpc3=FakeRpc();before3=l3.read_bytes();orig=app._write0400;sent=b'do-not-overwrite'
def inject(path,data):
 if path.name=='original-failure-report.md' and not path.exists():
  with path.open('xb') as f:f.write(sent)
 return orig(path,data)
with patch.object(app,'LEDGER',l3),patch.object(app,'LIVE_OUT',live3),patch.object(app,'EVIDENCE_DIR',ev3),patch.object(app,'_write0400',inject):
 try:app.reconcile_and_append_once(ledger=l3,lock_factory=FakeLock,rpc_call=rpc3,evidence_dir=ev3,live_out=live3,failure=app.FAILURE);collision='UNEXPECTED_ACCEPT'
 except app.Stop as ex:collision=str(ex)
assert l3.read_bytes()==before3 and rpc3.calls==[] and (ev3/'original-failure-report.md').read_bytes()==sent
result={'schema':'t452-offline-negative-examples/v1','production_touched':False,'network_calls':0,'real_key_used':False,'valid_fixture':{'loaded':True,'historical_seq_0_4_byte_identical':old_prefix==new_prefix,'terminal_events':len(valid_events),'next_nonce':nw.NativeWeiLedger(ledger)._load()[1]['next_nonce'],'envelope_spent_wei':nw.NativeWeiLedger(ledger)._load()[1]['envelope_spent_wei']},'permanent_artifact_missing_path':missing_result,'permanent_artifact_changed_copy':changed_result,'existing_evidence_directory':{'result':existing,'rpc_calls':rpc.calls,'ledger_unchanged':l2.read_bytes()==before,'sentinel_unchanged':sentinel.read_bytes()==sentinel_bytes},'exclusive_file_collision':{'result':collision,'rpc_calls':rpc3.calls,'ledger_unchanged':l3.read_bytes()==before3,'sentinel_unchanged':(ev3/'original-failure-report.md').read_bytes()==sent},'limitations':['These are retained temporary fixture copies; they do not establish production lock acquisition or live chain state.']}
print(json.dumps(result,indent=2,sort_keys=True))
