from __future__ import annotations
import hashlib, json, os, tempfile, unittest
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest import mock
import arb_runtime_adapter as runtime
import native_wei as nw

CANDIDATE=Path(__file__).resolve().parents[2]
FIXTURE=CANDIDATE/'fixtures'/'real-ledger'
LEDGER=FIXTURE/'rh-native-wei-ledger.jsonl'
MAP_DOC=json.loads((FIXTURE/'offline-artifact-map.json').read_bytes())
TEST_ARTIFACTS=CANDIDATE/'test-artifacts'
LEDGER_SHA='b1a090720174fb1b90ad14b037f78b94d66cb78bfe28be4843be5278f3b5d41a'
EXPECTED_CUMULATIVE=70810646466000
EXPECTED_DAY_FEE=665544816000
EXPECTED_NONCE=320

def sha(raw): return hashlib.sha256(raw).hexdigest()
def write_exclusive(path,data):
    path.parent.mkdir(parents=True,exist_ok=True)
    fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
    with os.fdopen(fd,'wb') as f: f.write(data); f.flush(); os.fsync(f.fileno())
def unique_dir(prefix): return Path(tempfile.mkdtemp(prefix=prefix,dir=str(TEST_ARTIFACTS)))

@contextmanager
def offline_mapping(overrides=None):
    overrides=overrides or {}
    map_by_source={row['source_path']:CANDIDATE/row['offline_fixture_path'] for row in MAP_DOC['mappings']}
    original_read_bytes=Path.read_bytes
    original_read_text=Path.read_text
    def mapped_path(path):
        key=str(path)
        if key in map_by_source:
            return overrides.get(key,map_by_source[key])
        return None
    def read_bytes(path,*args,**kwargs):
        target=mapped_path(path)
        return original_read_bytes(target,*args,**kwargs) if target is not None else original_read_bytes(path,*args,**kwargs)
    def read_text(path,*args,**kwargs):
        target=mapped_path(path)
        return original_read_text(target,*args,**kwargs) if target is not None else original_read_text(path,*args,**kwargs)
    with mock.patch.object(Path,'read_bytes',read_bytes),mock.patch.object(Path,'read_text',read_text):
        yield map_by_source

def load_adapter_state(attempt_path=None):
    if attempt_path is None: attempt_path=CANDIDATE/'fixtures'/'synthetic'/'attempt-history-empty.json'
    return runtime.verify_native_ledger(LEDGER,expected_owner=runtime.ac.EOA,
                                        attempt_history_path=attempt_path)

def verified_extension_state(native):
    with offline_mapping(): _, loaded_native, attempts = load_adapter_state()
    if loaded_native.source_sha256 != native.source_sha256:
        raise AssertionError('unexpected native anchor in extension test helper')
    path=unique_dir('t518-verified-extension-')/'extension.jsonl'
    class TestLock: held=True
    ledger=runtime.ArbExtensionLedger(path)
    ledger.initialize(config=SimpleNamespace(test_only_fixture=True),native_state=native,
                      attempts=attempts,lock=TestLock(),test_only_fixture=True)
    _, state=ledger.load(config=SimpleNamespace(),native_state=native,attempts=attempts,
                         rollback_cap_wei=runtime.ac.NATIVE_WEI.REVERT_DAY_CAP)
    state['source_ledger_sha256']=native.source_sha256
    state['native_state']=native
    state['_verified_progress_sha256']=runtime._verified_extension_progress_sha256(state)
    return state

def write_synthetic_attempt_history(path):
    rows=[]
    def add(doc):
        row={'schema':runtime.ac.JOURNAL_SCHEMA,'seq':len(rows),**doc,
             'previous_event_sha256':rows[-1]['event_sha256'] if rows else None}
        row['event_sha256']=sha(runtime.canonical_json(row)); rows.append(row)
    add({'event':'attempt','attempt_id':'t518-attempt-count-source','kind':'arb','nonce':999,
         'max_cost_wei':100,'registered_unix_ns':1})
    add({'event':'aborted','attempt_id':'t518-attempt-count-source','aborted_unix_ns':2})
    doc={'schema':runtime.ATTEMPT_IMPORT_SCHEMA,'history_complete':True,'events':rows}
    payload=json.dumps(doc,sort_keys=True,separators=(',',':')).encode()+b'\n'
    write_exclusive(path,payload)

class NativeLoaderAuthorityT518Tests(unittest.TestCase):
    def test_01_exact_real_ledger_and_offline_artifact_pins(self):
        raw=LEDGER.read_bytes(); self.assertEqual(sha(raw),LEDGER_SHA); self.assertEqual(len(raw.splitlines()),11)
        self.assertEqual(MAP_DOC['ledger_sha256'],LEDGER_SHA); self.assertEqual(len(MAP_DOC['mappings']),6)
        events=[json.loads(line) for line in raw.splitlines()]
        self.assertEqual([events[i]['event'] for i in (5,8)],['not_submitted','not_submitted'])
        self.assertTrue(all(row['mapping_scope'].startswith('test-process-only') for row in MAP_DOC['mappings']))
        for row in MAP_DOC['mappings']:
            fixture=CANDIDATE/row['offline_fixture_path']; self.assertEqual(sha(fixture.read_bytes()),row['source_sha256'])
            self.assertEqual(events[row['ledger_seq']]['artifacts'][row['artifact_name']]['sha256'],row['source_sha256'])

    def test_02_frozen_loader_is_authoritative_for_real_state(self):
        with offline_mapping(): events,state=nw.NativeWeiLedger(LEDGER)._load(allow_pending=True)
        self.assertEqual(len(events),11); self.assertEqual(state['next_nonce'],EXPECTED_NONCE)
        self.assertEqual(state['envelope_spent_wei'],EXPECTED_CUMULATIVE)
        self.assertEqual(state['day_spent_wei']['2026-10-16'],EXPECTED_DAY_FEE)
        self.assertEqual(len(state['pending_reservations']),0); self.assertFalse(state['unknown'])
        self.assertEqual(state['rollback_by_day']['2026-10-16'],EXPECTED_DAY_FEE)
        self.assertEqual(state['consecutive_reverts'],1)
        self.assertEqual(state['last_proof_day'],'2026-10-15'); self.assertEqual(state['covered_through_nonce'],318)
        self.assertTrue(all('net_loss' not in events[i] for i in (2,10)))

    def test_03_adapter_maps_frozen_native_state_without_parallel_replay(self):
        with offline_mapping(): events,state,attempts=load_adapter_state()
        self.assertEqual(state.source_sha256,LEDGER_SHA); self.assertEqual(state.source_events,11)
        self.assertEqual(state.next_nonce,EXPECTED_NONCE); self.assertEqual(state.cumulative_spent_wei,EXPECTED_CUMULATIVE)
        self.assertEqual(state.daily_spent_wei['2026-10-16'],EXPECTED_DAY_FEE)
        self.assertEqual(state.rollback_by_day['2026-10-16'],EXPECTED_DAY_FEE)
        self.assertEqual(state.consecutive_reverts,1); self.assertEqual(state.pending,()); self.assertFalse(state.unknown)
        self.assertFalse(state.stopped); self.assertEqual(state.attempts,{'arb':0,'probe':0})
        self.assertEqual(state.last_proof_day,'2026-10-15'); self.assertEqual(state.proof_covered_through_nonce,318)
        self.assertEqual(attempts['counts'],state.attempts)
        reserve_nonces={row['nonce'] for row in events if row.get('event')=='reserve'}
        self.assertTrue(reserve_nonces.issubset(set(state.used_nonces)))
        extension_state=verified_extension_state(state)
        runtime.require_native_nonce_match(state,extension_state,EXPECTED_NONCE,EXPECTED_NONCE)

    def test_04_missing_permanent_seq8_artifact_fails_closed(self):
        target=next(row['source_path'] for row in MAP_DOC['mappings'] if row['ledger_seq']==8 and row['artifact_name']=='failure')
        missing=TEST_ARTIFACTS/'t518-intentionally-missing-seq8-artifact.json'
        with offline_mapping({target:missing}):
            with self.assertRaises(runtime.GateFailure) as caught: load_adapter_state()
        self.assertEqual(caught.exception.code,'NATIVE_LEDGER_FROZEN_LOAD_REJECTED')
        self.assertEqual(caught.exception.details['native_error'],'T472_EVIDENCE_SOURCE_MISSING')

    def test_05_tampered_permanent_artifact_fails_frozen_sha_check(self):
        row=next(row for row in MAP_DOC['mappings'] if row['ledger_seq']==5 and row['artifact_name']=='failure')
        original=(CANDIDATE/row['offline_fixture_path']).read_bytes(); tampered=bytes([original[0]^1])+original[1:]
        target=unique_dir('t518-tampered-')/'seq5-failure.bin'; write_exclusive(target,tampered)
        with offline_mapping({row['source_path']:target}):
            with self.assertRaises(runtime.GateFailure) as caught: load_adapter_state()
        self.assertEqual(caught.exception.code,'NATIVE_LEDGER_FROZEN_LOAD_REJECTED')
        self.assertEqual(caught.exception.details['native_error'],'NOT_SUBMITTED_EVIDENCE_SOURCE_MISMATCH')

    def test_06_attempt_counts_remain_bound_to_attempt_history_source(self):
        path=unique_dir('t518-attempt-source-')/'attempt-history.json'
        write_synthetic_attempt_history(path)
        with offline_mapping(): _,state,attempts=load_adapter_state(path)
        self.assertEqual(attempts['counts'],{'arb':1,'probe':0})
        self.assertEqual(state.attempts,{'arb':1,'probe':0})
        self.assertIn(999,state.used_nonces)

    def test_07_extension_import_does_not_double_count_native_and_applies_arb_only(self):
        with offline_mapping(): _,native,attempts=load_adapter_state()
        path=unique_dir('t518-extension-')/'extension.jsonl'
        summary=runtime._state_summary(native,attempts['sha256'])
        genesis=runtime._chain_event({'event':'import','created_utc':'2026-10-17T00:00:00Z',
            'source_native_schema':runtime.ac.NATIVE_WEI.LEDGER_SCHEMA,'source_ledger_sha256':native.source_sha256,
            'source_native_ledger_sha256':native.source_sha256,'source_last_event_sha256':native.source_last_event_sha256,
            'source_summary_sha256':sha(runtime.canonical_json(summary)),'attempt_history_sha256':attempts['sha256'],
            'attempt_counts':attempts['counts'],'submit_started_counts':{'arb':0,'probe':0},
            'daily_spent_wei':native.daily_spent_wei,
            'cumulative_spent_wei':native.cumulative_spent_wei,'next_nonce':native.next_nonce,
            'used_nonces':list(native.used_nonces),'schema_approval_sha256':'4'*64},None,0)
        write_exclusive(path,runtime.canonical_json(genesis)+b'\n')
        ledger=runtime.ArbExtensionLedger(path); config=SimpleNamespace()
        _,before=ledger.load(config=config,native_state=native,attempts=attempts,rollback_cap_wei=runtime.ac.NATIVE_WEI.REVERT_DAY_CAP)
        self.assertEqual(before['next_nonce'],EXPECTED_NONCE); self.assertEqual(before['cumulative_spent_wei'],EXPECTED_CUMULATIVE)
        self.assertEqual(before['daily_spent_wei']['2026-10-16'],EXPECTED_DAY_FEE)
        self.assertEqual(before['rollback_by_day']['2026-10-16'],EXPECTED_DAY_FEE)
        tx_hash='0x'+'6'*64
        events=[{'event':'reserve','attempt_id':'t518-synthetic-arb','kind':'arb','nonce':EXPECTED_NONCE,
                 'max_cost_wei':100,'utc_day':'2026-10-17','registered_unix_ns':1,'state':'reserved'},
                {'event':'signed','attempt_id':'t518-synthetic-arb','nonce':EXPECTED_NONCE,
                 'expected_tx_hash':tx_hash,'signed_tx_sha256':'5'*64,'signed_tx_bytes':1},
                {'event':'submit_started','attempt_id':'t518-synthetic-arb','nonce':EXPECTED_NONCE,
                 'expected_tx_hash':tx_hash,'started_unix_ns':2},
                {'event':'submitted','attempt_id':'t518-synthetic-arb','nonce':EXPECTED_NONCE,
                 'signed_tx_sha256':'5'*64,'tx_hash':tx_hash,'accepted_unix_ns':3},
                {'event':'settled','attempt_id':'t518-synthetic-arb','nonce':EXPECTED_NONCE,'tx_hash':tx_hash,
                 'actual_fee_wei':90,'gas_used':90,'effective_gas_price_wei':1,'net_profit_wei':20,
                 'status':1,'reverted':False,'confirmations':15,
                 'receipt_binding':{'transaction_hash':tx_hash,'block_hash':'0x'+'7'*64,
                  'block_number':3,'receipt_sha256':'8'*64,'status':1,'gas_used':90,
                  'effective_gas_price_wei':1,'actual_fee_wei':90,'confirmations':15}}]
        class TestLock: held=True
        for event in events: ledger.append(event,lock=TestLock())
        _,after=ledger.load(config=config,native_state=native,attempts=attempts,rollback_cap_wei=runtime.ac.NATIVE_WEI.REVERT_DAY_CAP)
        self.assertEqual(after['next_nonce'],EXPECTED_NONCE+1)
        self.assertEqual(after['cumulative_spent_wei'],EXPECTED_CUMULATIVE+90)
        self.assertEqual(after['daily_spent_wei']['2026-10-16'],EXPECTED_DAY_FEE)
        self.assertEqual(after['daily_spent_wei']['2026-10-17'],90)
        self.assertEqual(after['rollback_by_day']['2026-10-16'],EXPECTED_DAY_FEE)
        self.assertEqual(after['consecutive_reverts'],0); self.assertIn(EXPECTED_NONCE,after['used_nonces'])

    def test_08_native_unknown_and_pending_states_block_extension_import(self):
        with offline_mapping(): _,native,attempts=load_adapter_state()
        class TestLock: held=True
        for bad in (SimpleNamespace(**{**native.__dict__,'unknown':True}),
                    SimpleNamespace(**{**native.__dict__,'pending':({'reservation_id':'synthetic-pending'},)})):
            path=unique_dir('t518-blocked-import-')/'extension.jsonl'
            with self.assertRaises(runtime.GateFailure) as caught:
                runtime.ArbExtensionLedger(path).initialize(config=SimpleNamespace(test_only_fixture=True),
                    native_state=bad,attempts=attempts,lock=TestLock(),test_only_fixture=True)
            self.assertEqual(caught.exception.code,'ARB_EXTENSION_IMPORT_SOURCE_NOT_TERMINAL')
            self.assertFalse(path.exists())
