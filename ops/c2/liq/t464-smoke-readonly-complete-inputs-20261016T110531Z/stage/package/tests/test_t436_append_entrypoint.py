import hashlib, json, os, shutil, stat, sys, tempfile, unittest
from pathlib import Path
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
import append_not_submitted_once as app
import native_wei as nw

class FakeLock:
    held=True
    test_only=True
    def __enter__(self):return self
    def __exit__(self,*args):return False

class FakeRpc:
    def __init__(self,latest=319,pending=319,balance=1798090000727195,chain=4663):
        self.calls=[];self.latest=latest;self.pending=pending;self.balance=balance;self.chain=chain
    def __call__(self,method,params,ident):
        self.calls.append(method)
        if method=='eth_chainId':result=hex(self.chain)
        elif method=='eth_getTransactionCount':result=hex(self.pending if params[-1]=='pending' else self.latest)
        else:result=hex(self.balance)
        raw=json.dumps({'jsonrpc':'2.0','id':ident,'result':result},separators=(',',':'))
        return {'jsonrpc':'2.0','id':ident,'method':method,'params':params},raw,200

def run_in_temp(test, rpc):
    base=Path(tempfile.mkdtemp(prefix='t436-append-success-'))
    ledger=base/'rh-native-wei-ledger.jsonl';shutil.copyfile(ROOT/'test-fixtures/production-ledger-readonly-copy.jsonl',ledger)
    live=base/'live-out';live.mkdir();evdir=base/'ledger-evidence';
    patches=[patch.object(app,'LEDGER',ledger),patch.object(app,'LIVE_OUT',live),patch.object(app,'EVIDENCE_DIR',evdir)]
    for p in patches:p.start()
    try:
        result=app.reconcile_and_append_once(ledger=ledger,lock_factory=FakeLock,rpc_call=rpc,
             evidence_dir=evdir,live_out=live,failure=app.FAILURE)
        return base,ledger,evdir,result
    finally:
        for p in reversed(patches):p.stop()

class AppendEntrypointTests(unittest.TestCase):
    def test_success_records_raws_readonly_0400_and_appends_once(self):
        rpc=FakeRpc();base,ledger,evdir,result=run_in_temp(self,rpc)
        self.assertEqual(result['status'],'APPENDED_ONCE')
        self.assertEqual(rpc.calls,['eth_chainId','eth_getTransactionCount','eth_getTransactionCount','eth_getBalance'])
        events,state=nw.NativeWeiLedger(ledger)._load()
        self.assertEqual((len(events),events[-1]['event'],events[-1]['seq']),(6,'not_submitted',5))
        self.assertEqual((state['next_nonce'],state['envelope_spent_wei'],state['day_spent_wei'].get('2026-10-16',0)),(319,70145101650000,0))
        self.assertFalse(state['unknown']);self.assertEqual(state['pending_reservations'],{})
        self.assertEqual(stat.S_IMODE(evdir.stat().st_mode),0o500)
        for path in evdir.iterdir():self.assertEqual(stat.S_IMODE(path.stat().st_mode),0o400,path.name)
        proof=json.loads((evdir/'not-submitted-evidence.json').read_text())
        for artifact in proof['artifacts'].values():
            artifact_path=Path(artifact['path']).resolve()
            self.assertTrue(artifact_path.is_relative_to(evdir.resolve()),artifact['path'])
            self.assertEqual(nw.sha256(artifact_path.read_bytes()),artifact['sha256'])
        failure_copy=Path(proof['artifacts']['failure']['path'])
        self.assertEqual(failure_copy.name,'original-failure-report.md')
        self.assertEqual(stat.S_IMODE(failure_copy.stat().st_mode),0o400)
        self.assertEqual(proof['artifacts']['failure']['sha256'],app.FAILURE_SHA)
        self.assertEqual(proof['artifacts']['readonly_reconcile']['path'],str((evdir/'readonly-reconciliation.json').resolve()))
        with self.assertRaisesRegex(nw.GateError,'NOT_SUBMITTED_RESERVATION_NOT_PENDING_UNKNOWN'):
            nw.NativeWeiLedger(ledger).append_not_submitted(proof,lock_token=FakeLock())

    def test_nonce_balance_or_chain_mismatch_stops_without_ledger_append(self):
        for rpc in (FakeRpc(latest=320,pending=320),FakeRpc(latest=319,pending=318),
                    FakeRpc(balance=1798090000727196),FakeRpc(chain=1)):
            base=Path(tempfile.mkdtemp(prefix='t436-append-mismatch-'));ledger=base/'ledger.jsonl'
            shutil.copyfile(ROOT/'test-fixtures/production-ledger-readonly-copy.jsonl',ledger);before=ledger.read_bytes()
            live=base/'live';live.mkdir();evdir=base/'evidence'
            with patch.object(app,'LEDGER',ledger),patch.object(app,'LIVE_OUT',live),patch.object(app,'EVIDENCE_DIR',evdir):
                with self.subTest(rpc=rpc),self.assertRaises(app.Stop):
                    app.reconcile_and_append_once(ledger=ledger,lock_factory=FakeLock,rpc_call=rpc,evidence_dir=evdir,live_out=live,failure=app.FAILURE)
            self.assertEqual(ledger.read_bytes(),before);self.assertFalse(any(json.loads(x).get('event')=='not_submitted' for x in before.splitlines()))

    def test_submit_audit_and_ledger_drift_stop_before_rpc(self):
        for drift in ('audit','ledger','live_missing'):
            with self.subTest(drift=drift):
                base=Path(tempfile.mkdtemp(prefix='t436-append-drift-'));ledger=base/'ledger.jsonl';shutil.copyfile(ROOT/'test-fixtures/production-ledger-readonly-copy.jsonl',ledger)
                live=base/'live';evdir=base/'evidence';rpc=FakeRpc()
                if drift!='live_missing':live.mkdir()
                if drift=='audit':(live/'submit-audit.jsonl').write_text('{}\n')
                else:ledger.write_bytes(ledger.read_bytes()+b'\n')
                with patch.object(app,'LEDGER',ledger),patch.object(app,'LIVE_OUT',live),patch.object(app,'EVIDENCE_DIR',evdir):
                    with self.assertRaises(app.Stop):app.reconcile_and_append_once(ledger=ledger,lock_factory=FakeLock,rpc_call=rpc,evidence_dir=evdir,live_out=live,failure=app.FAILURE)
                self.assertEqual(rpc.calls,[]);self.assertFalse(evdir.exists())

    def test_second_run_fails_closed_after_single_append(self):
        base,ledger,evdir,result=run_in_temp(self,FakeRpc())
        rpc=FakeRpc();other=base/'second-evidence'
        with patch.object(app,'LEDGER',ledger),patch.object(app,'LIVE_OUT',base/'live-out'),patch.object(app,'EVIDENCE_DIR',other):
            with self.assertRaisesRegex(app.Stop,'LEDGER_SHA_DRIFT'):
                app.reconcile_and_append_once(ledger=ledger,lock_factory=FakeLock,rpc_call=rpc,evidence_dir=other,live_out=base/'live-out',failure=app.FAILURE)
        self.assertEqual(rpc.calls,[]);self.assertEqual(len(nw.NativeWeiLedger(ledger)._load()[0]),6)

if __name__=='__main__':unittest.main()
