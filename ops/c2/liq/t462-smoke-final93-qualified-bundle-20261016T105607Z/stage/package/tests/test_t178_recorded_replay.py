"""Replay the 15 recorded T178 read-only RPC replies; no network, signer, lock, or ledger write."""
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

import create_entrypoint as ce
import native_wei as nw

ROOT=Path(__file__).resolve().parents[1]
FIXTURE=ROOT/'test-fixtures'/'T178-recorded-rpc'

class RecordedReplay:
    def __init__(self):
        self.index=json.loads((FIXTURE/'root-verification.json').read_text())['raw_attempts']
        self.rows=[];self.n=0
        if len(self.index)!=15:raise AssertionError('T178_RPC_COUNT_MISMATCH')
        for row in self.index:
            stem=f"{row['attempt']:02d}"
            req=(FIXTURE/f'{stem}-request.raw').read_bytes()
            resp=(FIXTURE/f'{stem}-response.raw').read_bytes()
            if hashlib.sha256(req).hexdigest()!=row['request_sha256'] or hashlib.sha256(resp).hexdigest()!=row['response_sha256']:
                raise AssertionError('T178_RAW_SHA_MISMATCH:'+stem)
            request=json.loads(req);response=json.loads(resp)
            params_ok=request.get('params')==row['params']
            if not params_ok and row['method']=='eth_estimateGas' and isinstance(row['params'],list) and row['params'] and isinstance(row['params'][0],dict):
                expected=row['params'][0];actual=request.get('params',[{}])[0]
                params_ok=(actual.get('from')==expected.get('from') and actual.get('value')==expected.get('value') and
                    hashlib.sha256(bytes.fromhex(actual.get('data','')[2:])).hexdigest()==expected.get('data_sha256') and
                    actual.get('data')=='0x'+(ROOT/'initcode.bin').read_bytes().hex())
            if request.get('method')!=row['method'] or not params_ok or response.get('id')!=request.get('id') or 'error' in response:
                raise AssertionError('T178_RAW_BINDING_MISMATCH:'+stem)
            self.rows.append((request,response,row,req,resp))
    def latest_scope(self,limit=8):
        if limit<7:raise AssertionError('T178_REPLAY_SCOPE_TOO_SMALL')
        return self
    def call(self,method,params):
        if self.n>=len(self.rows):raise AssertionError('T178_REPLAY_EXHAUSTED')
        request,response,_,_,_=self.rows[self.n];self.n+=1
        if request.get('method')!=method or request.get('params')!=params:
            raise AssertionError(f'T178_REPLAY_REQUEST_ORDER_MISMATCH:{self.n}:{method}')
        return response['result']

class T178RecordedReplayTests(unittest.TestCase):
    def test_real_15_call_capture_reaches_repriced_create_sign_boundary(self):
        rpc=RecordedReplay()
        prepared=ce.read_preflight(rpc)
        coordinator=ce.CreateCoordinator.__new__(ce.CreateCoordinator)
        coordinator._active_rpc=rpc
        latest,decision=coordinator._latest_pre_sign(phase='create',prepared=prepared['fresh'],
            reserve_wei=prepared['cost_cap_wei'],max_fee_per_gas_wei=prepared['max_fee_per_gas'],
            gas_limit=prepared['gas_limit'],enforce=True)
        tx=ce.build_create_tx(prepared, (ROOT/'initcode.bin').read_bytes())
        tx=ce.apply_pre_sign_fee(tx,decision)
        self.assertEqual(rpc.n,15)
        self.assertEqual(prepared['fresh'].base_fee_wei,20_140_000)
        self.assertEqual(latest['base_fee_wei'],20_040_000)
        self.assertEqual(prepared['max_fee_per_gas'],60_420_000)
        self.assertEqual(decision['effective_max_fee_per_gas_wei'],60_120_000)
        self.assertEqual(tx['maxFeePerGas'],60_120_000)
        self.assertEqual(decision['effective_cost_wei'],prepared['gas_limit']*60_120_000)
        self.assertLessEqual(decision['effective_cost_wei'],prepared['cost_cap_wei'])
        self.assertTrue(decision['pass'],decision['reasons'])
        self.assertFalse(any(k in decision for k in ('sign','send','key_read')))

    def test_full_create_coordinator_stops_at_non_signing_signer_boundary(self):
        rpc=RecordedReplay(); signer_observation={}; boundary_log=[]
        class AcceptedQualification:
            def check(self,stage):return {'state':'ACCEPT','reasons':[],'test_fixture':'qualification-only'}
        class SignerBoundaryReached(Exception):pass
        class RecordingSigner:
            address=nw.EOA
            def sign_transaction(self,tx):
                signer_observation.update({'chainId':tx['chainId'],'nonce':tx['nonce'],'from':tx['from'],
                    'to_absent':'to' not in tx,'value':tx['value'],'data_sha256':hashlib.sha256(bytes.fromhex(tx['data'][2:])).hexdigest(),
                    'gas':tx['gas'],'maxFeePerGas':tx['maxFeePerGas'],'maxPriorityFeePerGas':tx['maxPriorityFeePerGas']})
                raise SignerBoundaryReached('test stops before any signing operation')
        temp=Path(tempfile.mkdtemp(prefix='t192-create-replay-',dir=ROOT/'test-artifacts'))
        lock_path=temp/'wallet.lock';lock_path.touch();ledger_path=temp/'budget-ledger.jsonl';out=temp/'run-output';out.mkdir()
        fixture_proof=nw.BootstrapProof('a'*64,'2026-10-15T00:00:00Z',318,'b'*64,0,(),
            {'fixture':'T178-recorded-test-only'},'2026-10-15',0,0,2_000_000_000_000_000_000,318,
            None,nw.REBUILD_PROGRAM_SHA,True)
        coordinator=ce.CreateCoordinator(bootstrap=fixture_proof,
            bundle=ce.FrozenBundle(ROOT/'ArbExecutorV3.sol',ROOT/'runtime.bin',ROOT/'initcode.bin',ROOT/'r2_sender.py',
                entrypoint=ROOT/'create_entrypoint.py',native=ROOT/'native_wei.py',config=ROOT/'runtime-config.json'),
            ledger=nw.NativeWeiLedger(ledger_path),lock_path=lock_path,stop_union=ce.StopUnion(paths=(temp/'absent-stop',)),
            qualification=AcceptedQualification(),authorization_path=ROOT/'RH-LIVE-STANDING-USER-AUTH-DRAFT-R2-20261014.md',
            signer_factory=lambda:RecordingSigner(),submit_transport=None,source_runtime_path=ROOT/'runtime.bin',
            initcode_path=ROOT/'initcode.bin',now=lambda:'2026-10-15T13:17:00Z',
            lock_factory=lambda:nw.WalletLock(lock_path,test_only=True))
        try: run_result=coordinator.run(mode='live',out=out,rpc=rpc,stage='create')
        except SignerBoundaryReached: pass
        else: self.fail('CREATE_COORDINATOR_DID_NOT_REACH_SIGNER_BOUNDARY:'+json.dumps({'rpc_calls':rpc.n,'ledger_exists':ledger_path.exists(),'result':run_result},default=str))
        self.assertEqual(rpc.n,15)
        self.assertEqual(signer_observation,{'chainId':nw.CHAIN_ID,'nonce':318,'from':nw.EOA,
            'to_absent':True,'value':0,'data_sha256':nw.INITCODE_SHA,'gas':4165346,
            'maxFeePerGas':60120000,'maxPriorityFeePerGas':0})
        events=nw.parse_jsonl(ledger_path.read_bytes())
        self.assertEqual([x['event'] for x in events],['bootstrap','reserve','unknown'])
        self.assertFalse((out/'submit-audit.jsonl').exists())
        proof_paths=list(out.glob('pre-sign-proof-*.json'));self.assertEqual(len(proof_paths),1)
        proof_body=json.loads(proof_paths[0].read_text());current=proof_body['current']
        self.assertIsInstance(current['fresh'],dict)
        self.assertEqual(current['fresh_gate']['effective_max_fee_per_gas_wei'],signer_observation['maxFeePerGas'])
        self.assertEqual(current['unsigned_tx']['maxFeePerGas'],signer_observation['maxFeePerGas'])
        for i,(request,response,row,req,resp) in enumerate(rpc.rows,1):
            boundary_log.append({'event':'recorded_rpc_replay','attempt':i,'method':row['method'],
                'request_path':f'test-fixtures/T178-recorded-rpc/{i:02d}-request.raw',
                'request_sha256':hashlib.sha256(req).hexdigest(),
                'response_path':f'test-fixtures/T178-recorded-rpc/{i:02d}-response.raw',
                'response_sha256':hashlib.sha256(resp).hexdigest(),'result_type':type(response['result']).__name__})
        boundary_log.extend([
            {'event':'coordinator_start','mode':'live','stage':'create','bundle_verified':True,'data_gates_pass':True,
                'test_qualification_fixture':'ACCEPT','temporary_lock':True,'temporary_ledger':True},
            {'event':'pre_sign_proof','exists':True,'fresh_snapshot_type':'dict','proof_fee_matches_transaction':True},
            {'event':'pre_sign_gate','pass':True,'prepared_nonce':318,'prepared_max_fee_per_gas_wei':60420000,
                'latest_base_fee_wei':20040000,'effective_max_fee_per_gas_wei':60120000,'effective_cost_wei':250420601520000},
            {'event':'temporary_ledger_events','events':[x['event'] for x in events]},
            {'event':'signer_boundary','signer':'recording-only-no-key','transaction_fields':signer_observation,
                'sign_operation_performed':False,'send_operation_performed':False,'network_used':False},
        ])
        log_path=ROOT/'T192-REPLAY-TO-SIGNER-BOUNDARY.jsonl'
        log_path.write_text(''.join(json.dumps(x,sort_keys=True,separators=(',',':'))+'\n' for x in boundary_log))

if __name__=='__main__':unittest.main(verbosity=2)
