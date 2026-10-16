import hashlib, json, shutil, sys, tempfile, unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
import native_wei as nw

class TestLock:
    held=True
    test_only=True

def evidence(root):
    base=root/'test-fixtures/original-failure'
    e={'schema':nw.NOT_SUBMITTED_PROOF_SCHEMA,'reservation_id':nw.NOT_SUBMITTED_RESERVATION,
       'nonce_latest':319,'nonce_pending':319,'balance_before_wei':1798090000727195,
       'balance_after_wei':1798090000727195,'submit_audit_present':False,
       'onchain_trace_present':False,'failure_code':'SIGN_FAILED_REDACTED',
       'artifacts':{}}
    for key,name in [('failure','REPORT-T273-LIVE-001.md'),('readonly_reconcile','readonly-reconcile.stdout')]:
        path=base/name;e['artifacts'][key]={'path':str(path.resolve()),'sha256':hashlib.sha256(path.read_bytes()).hexdigest()}
    e['evidence_sha256']=hashlib.sha256(nw.canonical_json(e)).hexdigest()
    return e

class NotSubmittedTerminalTests(unittest.TestCase):
    def test_true_ledger_copy_appends_one_terminal_preserving_history_and_totals(self):
        path=Path(tempfile.mkdtemp(prefix='t273-terminal-ledger-'))/'ledger.jsonl';shutil.copyfile(ROOT/'test-fixtures/production-ledger-readonly-copy.jsonl',path)
        before=path.read_bytes();old=before.splitlines()
        self.assertEqual([json.loads(x)['seq'] for x in old],[0,1,2,3,4])
        event=nw.NativeWeiLedger(path).append_not_submitted(evidence(ROOT),lock_token=TestLock())
        events,state=nw.NativeWeiLedger(path)._load()
        after=path.read_bytes().splitlines()
        self.assertEqual(after[:5],old);self.assertEqual(event['event'],'not_submitted')
        self.assertEqual((state['next_nonce'],state['day_spent_wei']['2026-10-16'],state['envelope_spent_wei']),
                         (319,0,70145101650000))
        self.assertEqual((state['unknown'],state['pending_reservations']), (False,{}))
        self.assertEqual(events[-1]['actual_fee_wei'],0)
        self.assertEqual(events[-1]['released_reserve_wei'],9360000000000)
        self.assertEqual(events[-1]['seq'],5)
        with self.assertRaisesRegex(nw.GateError,'NOT_SUBMITTED_RESERVATION_NOT_PENDING_UNKNOWN'):
            nw.NativeWeiLedger(path).append_not_submitted(evidence(ROOT),lock_token=TestLock())

    def test_tampered_proof_and_changed_nonce_or_balance_are_rejected(self):
        for field,value,reason in [('nonce_latest',320,'EVIDENCE_FACTS_INVALID'),
                                   ('balance_after_wei',1798090000727196,'EVIDENCE_FACTS_INVALID'),
                                   ('failure_code','OTHER','EVIDENCE_FACTS_INVALID')]:
            proof=evidence(ROOT);proof[field]=value
            with self.subTest(field=field),self.assertRaisesRegex(nw.GateError,reason):nw._validate_not_submitted_evidence(proof)
        proof=evidence(ROOT);proof['nonce_pending']=320
        with self.assertRaisesRegex(nw.GateError,'EVIDENCE_FACTS_INVALID'):nw._validate_not_submitted_evidence(proof)
        proof=evidence(ROOT);proof['evidence_sha256']='0'*64
        with self.assertRaisesRegex(nw.GateError,'EVIDENCE_SHA_MISMATCH'):nw._validate_not_submitted_evidence(proof)

    def test_missing_or_changed_source_and_generic_append_are_rejected(self):
        proof=evidence(ROOT);proof['artifacts']['failure']['sha256']='0'*64
        proof['evidence_sha256']=hashlib.sha256(nw.canonical_json({k:v for k,v in proof.items() if k!='evidence_sha256'})).hexdigest()
        with self.assertRaisesRegex(nw.GateError,'SOURCE_MISMATCH'):nw._validate_not_submitted_evidence(proof)
        path=Path(tempfile.mkdtemp(prefix='t273-terminal-generic-'))/'ledger.jsonl';shutil.copyfile(ROOT/'test-fixtures/production-ledger-readonly-copy.jsonl',path)
        with self.assertRaisesRegex(nw.GateError,'EVIDENCE_API'):
            nw.NativeWeiLedger(path).append({'event':'not_submitted'},lock_token=TestLock())

    def test_terminal_does_not_clear_a_different_unknown(self):
        path=Path(tempfile.mkdtemp(prefix='t273-terminal-other-unknown-'))/'ledger.jsonl';shutil.copyfile(ROOT/'test-fixtures/production-ledger-readonly-copy.jsonl',path)
        l=nw.NativeWeiLedger(path)
        l.append({'event':'reserve','reservation_id':'other-unknown-fixture','created_utc':'2026-10-16T10:00:00Z','utc_day':'2026-10-16','window_start_utc':nw.WINDOW_START,'nonce':319,'stage':'smoke','max_cost_wei':1,'envelope_sha256':'f'*64},lock_token=TestLock())
        l.append({'event':'unknown','reservation_id':'other-unknown-fixture','at_utc':'2026-10-16T10:00:01Z','reason':'fixture'},lock_token=TestLock())
        l.append_not_submitted(evidence(ROOT),lock_token=TestLock())
        _,state=l._load(allow_pending=True)
        self.assertTrue(state['unknown']);self.assertEqual(state['unknown_reservations'],['other-unknown-fixture'])
        with self.assertRaisesRegex(nw.GateError,'PENDING_OR_UNKNOWN'):l._load()

class ChecksumMaterialAndSyntheticKeyTests(unittest.TestCase):
    def test_only_contract_address_changes_and_numeric_value_is_identical(self):
        old=json.loads((ROOT/'inputs/deployment-evidence.original.json').read_text())
        new=json.loads((ROOT/'inputs/deployment-evidence.json').read_text())
        self.assertEqual(set(old),set(new));self.assertEqual({k:v for k,v in old.items() if k!='contract_address'},
                         {k:v for k,v in new.items() if k!='contract_address'})
        self.assertEqual(old['contract_address'].lower(),new['contract_address'].lower())
        self.assertEqual(new['contract_address'],'0xfa63e26DCD9524Fe7b55ff69b9Bf13934F919abE')

    def test_synthetic_key_rejects_lowercase_to_and_accepts_checksummed_copy(self):
        from eth_account import Account
        acct=Account.from_key(bytes.fromhex('11'*32))
        lower='0xfa63e26dcd9524fe7b55ff69b9bf13934f919abe'
        checksum='0xfa63e26DCD9524Fe7b55ff69b9Bf13934F919abE'
        tx={'chainId':4663,'nonce':0,'gas':21000,'gasPrice':1,'value':0,'data':'0x'}
        with self.assertRaises(TypeError):acct.sign_transaction({**tx,'to':lower})
        signed=acct.sign_transaction({**tx,'to':checksum})
        self.assertTrue(bytes(signed.raw_transaction))

if __name__=='__main__':unittest.main()
