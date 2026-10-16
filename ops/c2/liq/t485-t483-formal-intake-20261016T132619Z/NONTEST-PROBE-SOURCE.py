"""Synthetic non-test-mode API probe: prove an injected fake RPC can append only to local copies."""
import fcntl,hashlib,json,os,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
import native_wei as nw
import append_t472_final_sign_boundary_once as app

ROOT=Path(__file__).resolve().parents[1]
SEQ5=ROOT/'input-fixture/seq5-evidence-original'
PRODUCTION_FAILURE=Path('/home/ubuntu/ohio_research/rh-native-wei-ledger.not-submitted-evidence/original-failure-report.md')
PRODUCTION_RECON=Path('/home/ubuntu/ohio_research/rh-native-wei-ledger.not-submitted-evidence/readonly-reconciliation.json')
def mapped(p):
 if Path(p)==PRODUCTION_FAILURE:return SEQ5/'original-failure-report.md'
 if Path(p)==PRODUCTION_RECON:return SEQ5/'readonly-reconciliation.json'
 return p

class LocalFlockNotTestOnly:
 def __init__(self,path,events):self.path=path;self.held=False;self.test_only=False;self.fd=None;self.events=events
 def __enter__(self):
  self.fd=os.open(self.path,os.O_RDWR);fcntl.flock(self.fd,fcntl.LOCK_EX);self.held=True;self.events.append('local_os_flock_acquired');return self
 def __exit__(self,*args):
  self.held=False;fcntl.flock(self.fd,fcntl.LOCK_UN);os.close(self.fd);self.fd=None;self.events.append('local_os_flock_released');return False

class NonTestInjectedRpcProbe(unittest.TestCase):
 def test_non_test_branch_accepts_fake_rpc_and_appends_local_copy(self):
  d=Path(tempfile.mkdtemp(prefix='t483-non-test-rpc-injection-',dir=ROOT/'test-artifacts'))
  ledger=d/'ledger.jsonl';raw=(ROOT/'input-fixture/production-ledger-8line-readonly-copy.jsonl').read_bytes()
  with ledger.open('xb') as f:f.write(raw)
  lock_path=d/'wallet.lock'
  with lock_path.open('xb') as f:f.write(b'local test lock only\n')
  live=d/'live-out';live.mkdir();evidence=d/'evidence'
  stop_paths=tuple(d/name for name in ('PROBE_STOP','PROBE_LITE_STOP','RH_V2_LIVE_STOP'))
  events=[];rpc_calls=[];lock=LocalFlockNotTestOnly(lock_path,events)
  expected={'eth_chainId':'0x1237','eth_getTransactionCount':'0x13f','eth_getBalance':'0x6635a73c47c9b'}
  def rpc(method,params,ident):
   self.assertTrue(lock.held);rpc_calls.append({'method':method,'params':params,'id':ident,'lock_held':lock.held});events.append('injected_fake_rpc:'+method)
   result=expected['eth_getTransactionCount' if method=='eth_getTransactionCount' else method]
   req={'jsonrpc':'2.0','id':ident,'method':method,'params':params}
   return req,json.dumps({'jsonrpc':'2.0','id':ident,'result':result}),200
  original_read=Path.read_bytes;original_text=Path.read_text
  def read_bytes(p,*a,**kw):return original_read(mapped(p),*a,**kw)
  def read_text(p,*a,**kw):return original_text(mapped(p),*a,**kw)
  failure=ROOT/'input-fixture/t464-live-rpc42/verification/T464-live.stdout'
  ledger_sha_before=hashlib.sha256(raw).hexdigest()
  with patch.object(app,'LEDGER',ledger),patch.object(app,'LOCK',lock_path),patch.object(app,'EVIDENCE_DIR',evidence),patch.object(app,'LIVE_OUT',live),patch.object(app,'FAILURE',failure),patch.object(nw,'T472_LIVE_OUT_DIR',str(live)),patch.object(nw,'STOP_SENTINELS',stop_paths),patch.object(Path,'read_bytes',new=read_bytes),patch.object(Path,'read_text',new=read_text):
   result=app.append_once(ledger=ledger,lock_factory=lambda:lock,evidence_dir=evidence,live_out_dir=live,rpc_call=rpc,failure_path=failure,stop_paths=None)
  rows,state=nw.NativeWeiLedger(ledger)._load()
  record={'probe':'append_once called with lock.test_only=False and a real local flock on a retained synthetic lock path; all production constants redirected to local test tree; stop sentinels are local absent paths; callback is in-memory fake only','result':result,'fake_rpc_calls':rpc_calls,'event_order':events,'local_os_flock_acquired_and_released':events==['local_os_flock_acquired']+['injected_fake_rpc:'+x for x in ('eth_chainId','eth_getTransactionCount','eth_getTransactionCount','eth_getBalance')]+['local_os_flock_released'],'ledger_sha_before':ledger_sha_before,'ledger_sha_after':hashlib.sha256(ledger.read_bytes()).hexdigest(),'ledger_rows':len(rows),'terminal_seq':rows[-1]['seq'],'terminal_event':rows[-1]['event'],'terminal_actual_fee_wei':rows[-1]['actual_fee_wei'],'next_nonce':state['next_nonce'],'envelope_spent_wei':state['envelope_spent_wei'],'unknown':state['unknown'],'evidence_dir_mode_octal':oct(evidence.stat().st_mode & 0o777),'evidence_file_modes_octal':{x.name:oct(x.stat().st_mode & 0o777) for x in evidence.iterdir()},'production_paths_touched':False,'network_used':False,'append_to_production':False,'review_finding':'The callable API does not forbid rpc_call injection when lock.test_only is false. CLI main supplies default _rpc, but direct non-test-mode API calls can append based solely on fabricated in-memory RPC results.'}
  p=ROOT/'test-artifacts'/'T483-NON-TEST-RPC-INJECTION-PROBE-V2.json'
  with p.open('x') as f:json.dump(record,f,indent=2,sort_keys=True);f.write('\n')
  self.assertEqual(result['status'],'APPENDED_ONCE');self.assertEqual(len(rpc_calls),4);self.assertTrue(all(x['lock_held'] for x in rpc_calls));self.assertEqual((len(rows),rows[-1]['seq'],rows[-1]['event'],rows[-1]['actual_fee_wei'],state['next_nonce'],state['envelope_spent_wei'],state['unknown']),(9,8,'not_submitted',0,319,70_145_101_650_000,False))
  self.assertTrue(record['local_os_flock_acquired_and_released'])

if __name__=='__main__':unittest.main(verbosity=2)
