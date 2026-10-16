import unittest
import tempfile
import json
from test_early_smoke import write_gas_plan, ROOT, CONTRACT, GAS_USED

import head_gate as hg
import create_entrypoint as ce
import early_smoke as es
import native_wei as nw
from pathlib import Path


EOA = '0xb9848821eEFfeec00f0Ca06ec3155F6f2B9FA91A'
HASH_A = '0x' + 'aa' * 32
HASH_B = '0x' + 'bb' * 32
BF = 20_000_000
RESERVE = 10**12
FLOOR = 400_000_000_000_000


class Rpc:
    def __init__(self, first=104, final=None, prepared_hash=HASH_A, canonical_first=None, base_fee=BF):
        self.first = first
        self.final = first if final is None else final
        self.prepared_hash = prepared_hash
        self.canonical_first = canonical_first
        self.base_fee = base_fee
        self.calls = 0

    def expected_error(self, method, params, reason):
        self.calls += 1
        return {'message':'execution reverted: BAD_LEG_COUNT'}

    def call(self, method, params):
        self.calls += 1
        if method == 'eth_getBlockByNumber':
            tag = params[0]
            if tag == 'latest':
                n = self.first if self.calls == 1 else self.final
                h = HASH_B if n == self.final and self.final != self.first else HASH_A
                return {'number': hex(n), 'hash': h, 'baseFeePerGas': hex(self.base_fee), 'timestamp':hex(1792000100)}
            n = int(tag, 16)
            if n == 100:
                return {'number': hex(n), 'hash': self.prepared_hash, 'baseFeePerGas': hex(self.base_fee), 'timestamp':hex(1792000000)}
            return {'number': hex(n), 'hash': self.canonical_first or HASH_A, 'baseFeePerGas': hex(self.base_fee), 'timestamp':hex(1792000100)}
        if method == 'eth_getTransactionCount':
            return hex(318)
        if method == 'eth_getBalance':
            return hex(10**18)
        if method == 'eth_syncing': return False
        if method == 'eth_simulateV1': return [{'calls':[{'status':'0x0','logs':[],'gasUsed':hex(GAS_USED),'error':{'code':3,'message':'execution reverted: BAD_LEG_COUNT'}}]}]
        if method == 'eth_call': return '0x'+(1000).to_bytes(32,'big').hex()+self.base_fee.to_bytes(32,'big').hex()+(1).to_bytes(32,'big').hex()
        raise AssertionError(method)


def snap(**changes):
    d = {
        'block_number': 104, 'block_hash': HASH_A, 'first_block_number': 104,
        'first_block_hash': HASH_A, 'canonical_start_hash': HASH_A,
        'prepared_block_canonical': True, 'head_gap': 4,
        'nonce_latest': 318, 'nonce_pending': 318,
        'balance_wei': RESERVE + FLOOR, 'base_fee_wei': BF,
        'sampled_start_ns': 1_000_000_000, 'sampled_end_ns': 1_100_000_000,
    }
    d.update(changes)
    return d


class HeadGateTests(unittest.TestCase):
    def smoke_fixture(self, rpc, reserve=None):
        d=Path(tempfile.mkdtemp(prefix='t154-head-',dir=ROOT/'test-artifacts'))
        cd=es.encode_smoke_calldata(timestamp=1792000000,block_number=100)
        plan=write_gas_plan(d,cd);gp=d/'gas.json';gp.write_text(json.dumps(plan))
        gas=es.GasPlan(gp).evaluate(plan,block_number=100,block_hash=HASH_A,timestamp=1792000000,base_fee=BF,
            to=CONTRACT,calldata=cd,simulation={'reason':'BAD_LEG_COUNT','status':0,'logs':[],'gas_used':GAS_USED},
            ni={'l1_gas_units':1000,'base_fee':BF,'l1_base_fee_estimate':1,'abi_verified':True,
                'selector':'0x77d488a2','abi_source_sha256':'f42de11ff893d17ed7e490094f4d21730f9720a93dbb6e190de35a7e9481d752','return_bytes':96,'return_types':['uint64','uint256','uint256']},
            estimate_error={'reason':'BAD_LEG_COUNT'},allow_mock_review=True)
        if reserve is not None:gas['cost_cap_wei']=reserve
        source=d/'cross-source.json';source.write_text(json.dumps({'provenance_class':'sender_fresh_rpc','logical_rpc_count':0}))
        cross=d/'c';cross.write_text(json.dumps({'schema':'rh-cross-sender-ledger-reconcile/v1','chain_id':nw.CHAIN_ID,'deployer':nw.EOA,'open_intents':0,'unknown_unresolved':0,'uncovered_nonces':0,'verdict':'RECONCILED','source_files':[{'path':source.name,'sha256':es.hash_file(source),'source_class':'sender_fresh_rpc','logical_rpc_count':0}]}))
        coordinator=es.EarlySmokeCoordinator(root=ROOT,rpc=rpc,gas_plan=gp,
            asset_plan=d/'a',deployment_path=d/'d',cross_sender_ledger=cross,
            qualification=None,create_qualification=None,auth_path=None,ledger=None,
            bootstrap=None,lock_path=d/'never-opened',signer_factory=None,
            submit=None,stop=None,now=lambda:'2026-10-14T17:48:20Z',mock_live=True)
        result={'deployment_address':CONTRACT,'calldata':cd,'nonce_latest':318,
                'native_balance_wei':10**18,'block_number':100,'block_hash':HASH_A,'fresh_end_ns':1,'gas':gas}
        return coordinator,result

    def test_create_frozen_bundle_binds_new_policy_and_unchanged_executor(self):
        root = Path(__file__).resolve().parents[1]
        bundle = ce.FrozenBundle(root/'ArbExecutorV3.sol', root/'runtime.bin', root/'initcode.bin',
            root/'r2_sender.py', entrypoint=root/'create_entrypoint.py',
            native=root/'native_wei.py', config=root/'runtime-config.json').verify()
        self.assertEqual(bundle['runtime_sha256'], 'adc63869382c378d3d5447e3dd17919e9b4d4e6406a8a23baad47d6ceb96e8d4')
        self.assertEqual(bundle['head_gate_policy_sha256'], hg.hash_file(root/'head_gate.py') if hasattr(hg,'hash_file') else __import__('hashlib').sha256((root/'head_gate.py').read_bytes()).hexdigest())

    def test_phase_mapping_and_unknown_rejection(self):
        self.assertEqual(hg.phase_mode('create'), 'latest_pre_sign')
        self.assertEqual(hg.phase_mode('early_smoke'), 'latest_pre_sign')
        self.assertEqual(hg.phase_mode('arb'), 'strict_prepared_snapshot')
        with self.assertRaisesRegex(hg.HeadGateError, 'PHASE_UNKNOWN'):
            hg.phase_mode('surprise')

    def test_prepare_older_than_300ms_and_multiblock_progress_passes_create_smoke(self):
        for phase in ('create', 'early_smoke'):
            got = hg.evaluate_pre_sign(phase=phase, snapshot=snap(), prepared_nonce=318,
                prepared_block_number=100, prepared_sample_end_ns=1,
                original_reserve_wei=RESERVE, native_floor_wei=FLOOR,
                original_max_fee_per_gas_wei=3 * BF, now_ns=2_000_000_000)
            self.assertTrue(got['pass'], got['reasons'])
            self.assertEqual(got['head_advanced_blocks'], 4)

    def test_arb_retains_300ms_and_one_block_limits(self):
        got = hg.evaluate_pre_sign(phase='arb', snapshot=snap(), prepared_nonce=318,
            prepared_block_number=100, prepared_sample_end_ns=1,
            original_reserve_wei=RESERVE, native_floor_wei=FLOOR,
            original_max_fee_per_gas_wei=3 * BF, now_ns=2_000_000_000)
        self.assertFalse(got['pass'])
        self.assertEqual(got['reasons'], ['ARB_PREPARED_SNAPSHOT_OVER_300MS', 'ARB_HEAD_GAP_OVER_ONE'])

    def test_latest_sample_checks_prepared_canonical_identity(self):
        rpc = Rpc()
        got = hg.read_latest_snapshot(rpc, eoa=EOA, prepared_block_number=100, prepared_block_hash=HASH_A)
        self.assertTrue(got['prepared_block_canonical'])
        self.assertEqual(got['head_gap'], 0)
        self.assertEqual(rpc.calls, 6)

    def test_create_coordinator_uses_shared_latest_pre_sign_function(self):
        class Scope:
            def latest_scope(self, limit=8):
                return Rpc(first=104, prepared_hash=HASH_A)
        coordinator = ce.CreateCoordinator(bootstrap=None, bundle=None, ledger=None,
            lock_path=None, stop_union=None, qualification=None, authorization_path=None,
            signer_factory=None, submit_transport=None, source_runtime_path=None,
            initcode_path=None)
        coordinator._active_rpc = Scope()
        prepared = ce.FreshState(chain_id=4663, syncing=False, block_number=100,
            block_hash=HASH_A, base_fee_wei=BF, nonce_latest=318, nonce_pending=318,
            balance_wei=RESERVE+FLOOR, sampled_start_ns=1, sampled_end_ns=2)
        snapshot, decision = coordinator._latest_pre_sign(phase='create', prepared=prepared,
            reserve_wei=RESERVE, max_fee_per_gas_wei=3*BF)
        self.assertTrue(decision['pass'], decision['reasons'])
        self.assertEqual(decision['head_advanced_blocks'], 4)

    def test_early_smoke_coordinator_uses_shared_latest_pre_sign_function(self):
        coordinator,prepared=self.smoke_fixture(Rpc())
        snapshot, decision = coordinator._latest_pre_sign(prepared, phase='early_smoke')
        self.assertTrue(decision['pass'], decision['reasons'])
        self.assertEqual(decision['head_advanced_blocks'], 4)
        self.assertEqual(snapshot['nonce_pending'], 318)

    def test_prepared_block_reorg_is_rejected(self):
        rpc = Rpc(prepared_hash=HASH_B)
        with self.assertRaisesRegex(hg.HeadGateError, 'PREPARED_BLOCK_NOT_CANONICAL'):
            hg.read_latest_snapshot(rpc, eoa=EOA, prepared_block_number=100, prepared_block_hash=HASH_A)

    def test_head_movement_during_sample_requires_canonical_lookup(self):
        rpc = Rpc(first=104, final=105, canonical_first=HASH_A)
        got = hg.read_latest_snapshot(rpc, eoa=EOA, prepared_block_number=100, prepared_block_hash=HASH_A)
        self.assertEqual(got['head_gap'], 1)
        self.assertTrue(got['canonical_lookup'])
        self.assertEqual(rpc.calls, 7)

    def test_nonce_pending_fee_balance_and_unknown_reserve_fail_closed(self):
        base = dict(phase='create', prepared_nonce=318, prepared_block_number=100,
            prepared_sample_end_ns=1, original_reserve_wei=RESERVE,
            native_floor_wei=FLOOR, original_max_fee_per_gas_wei=3 * BF, now_ns=2_000_000_000)
        for changed in (
            {'nonce_latest': 319}, {'nonce_pending': 319},
            {'balance_wei': RESERVE + FLOOR - 1}, {'prepared_block_canonical': False},
        ):
            got = hg.evaluate_pre_sign(snapshot=snap(**changed), **base)
            self.assertFalse(got['pass'], changed)
        got = hg.evaluate_pre_sign(snapshot=snap(), **{**base, 'original_reserve_wei': None})
        self.assertFalse(got['pass'])
        self.assertIn('ORIGINAL_RESERVE_NOT_POSITIVE_INTEGER', got['reasons'])

    def test_fee_interval_is_closed_and_preserves_both_original_bounds(self):
        scenarios = [
            (100_000_000, 100_000_000, True, None, 100_000_000),
            (100_000_000, 300_000_000, True, None, 300_000_000),
            (300_000_000, 300_000_000, True, None, 300_000_000),
            (300_000_001, 300_000_000, False, 'LATEST_BASE_FEE_EXCEEDS_FROZEN_MAX_FEE', 300_000_000),
            (600_000_000, 300_000_000, False, 'LATEST_BASE_FEE_EXCEEDS_FROZEN_MAX_FEE', 300_000_000),
            (50_000_000, 300_000_000, True, None, 150_000_000),
            (10_000_000, 300_000_000, True, None, 30_000_000),
            (100_000_000, 300_000_001, True, None, 300_000_000),
            (20_040_000, 60_420_000, True, None, 60_120_000),
            (20_140_000, 60_420_000, True, None, 60_420_000),
            (60_420_001, 60_420_000, False, 'LATEST_BASE_FEE_EXCEEDS_FROZEN_MAX_FEE', 60_420_000),
        ]
        for base_fee, max_fee, expected, reason, effective in scenarios:
            with self.subTest(base_fee=base_fee, max_fee=max_fee):
                got = hg.evaluate_pre_sign(phase='create', snapshot=snap(base_fee_wei=base_fee),
                    prepared_nonce=318, prepared_block_number=100, prepared_sample_end_ns=1,
                    original_reserve_wei=RESERVE, native_floor_wei=FLOOR,
                    original_max_fee_per_gas_wei=max_fee, now_ns=2_000_000_000)
                self.assertEqual(got['pass'], expected)
                self.assertEqual(got['effective_max_fee_per_gas_wei'],effective)
                if reason:
                    self.assertIn(reason, got['reasons'])
                else:
                    self.assertEqual(got['reasons'], [])

    def test_repriced_cost_obeys_stage_and_prepared_reserve_caps(self):
        args=dict(phase='create',snapshot=snap(base_fee_wei=20_040_000),prepared_nonce=318,
            prepared_block_number=100,prepared_sample_end_ns=1,original_reserve_wei=6_042_000_000,
            native_floor_wei=FLOOR,original_max_fee_per_gas_wei=60_420_000,gas_limit=100,
            cost_caps_wei={'stage':10_000_000_000,'create':10_000_000_000,'day':20_000_000_000,
                           'envelope':30_000_000_000,'prepared_reserve':6_042_000_000},now_ns=2_000_000_000)
        got=hg.evaluate_pre_sign(**args)
        self.assertTrue(got['pass'],got['reasons'])
        self.assertEqual(got['effective_max_fee_per_gas_wei'],60_120_000)
        self.assertEqual(got['effective_cost_wei'],6_012_000_000)
        bad=dict(args);bad['cost_caps_wei']={**args['cost_caps_wei'],'prepared_reserve':6_011_999_999}
        got=hg.evaluate_pre_sign(**bad)
        self.assertFalse(got['pass'])
        self.assertIn('REPRICED_COST_EXCEEDS_PREPARED_RESERVE',got['reasons'])

    def test_missing_bool_zero_and_negative_fee_inputs_fail_closed(self):
        invalid = (None, True, False, 0, -1, '100')
        for value in invalid:
            with self.subTest(field='base_fee', value=value):
                got = hg.evaluate_pre_sign(phase='create', snapshot=snap(base_fee_wei=value),
                    prepared_nonce=318, prepared_block_number=100, prepared_sample_end_ns=1,
                    original_reserve_wei=RESERVE, native_floor_wei=FLOOR,
                    original_max_fee_per_gas_wei=3*BF, now_ns=2_000_000_000)
                self.assertFalse(got['pass'])
                self.assertIn('LATEST_BASE_FEE_NOT_POSITIVE_INTEGER', got['reasons'])
            with self.subTest(field='max_fee', value=value):
                got = hg.evaluate_pre_sign(phase='create', snapshot=snap(),
                    prepared_nonce=318, prepared_block_number=100, prepared_sample_end_ns=1,
                    original_reserve_wei=RESERVE, native_floor_wei=FLOOR,
                    original_max_fee_per_gas_wei=value, now_ns=2_000_000_000)
                self.assertFalse(got['pass'])
                self.assertIn('ORIGINAL_MAX_FEE_NOT_POSITIVE_INTEGER', got['reasons'])
        missing = snap(); missing.pop('base_fee_wei')
        got = hg.evaluate_pre_sign(phase='create', snapshot=missing, prepared_nonce=318,
            prepared_block_number=100, prepared_sample_end_ns=1, original_reserve_wei=RESERVE,
            native_floor_wei=FLOOR, original_max_fee_per_gas_wei=3*BF, now_ns=2_000_000_000)
        self.assertIn('LATEST_BASE_FEE_NOT_POSITIVE_INTEGER', got['reasons'])

    def test_latest_rpc_fee_missing_or_nonhex_type_stops_before_more_reads(self):
        class MalformedRpc:
            def __init__(self, fee):self.fee=fee;self.calls=0
            def call(self,method,params):
                self.calls+=1
                if method!='eth_getBlockByNumber':raise AssertionError('no further RPC expected')
                h={'number':'0x68','hash':HASH_A}
                if self.fee!='MISSING':h['baseFeePerGas']=self.fee
                return h
        for fee in ('MISSING',True,-1,None):
            with self.subTest(fee=fee):
                rpc=MalformedRpc(fee)
                with self.assertRaisesRegex(hg.HeadGateError,'FRESH_BASE_FEE_UNKNOWN'):
                    hg.read_latest_snapshot(rpc,eoa=EOA,prepared_block_number=100,prepared_block_hash=HASH_A)
                self.assertEqual(rpc.calls,1)

    def test_both_real_coordinator_helpers_enforce_fee_interval_before_factory(self):
        factory_calls=[]; submit_calls=[]
        coordinator=ce.CreateCoordinator(bootstrap=None,bundle=None,ledger=None,lock_path=None,
            stop_union=None,qualification=None,authorization_path=None,
            signer_factory=lambda:factory_calls.append('create'),submit_transport=lambda *a:submit_calls.append('create'),
            source_runtime_path=None,initcode_path=None)
        class Scope:
            def __init__(self,bf):self.rpc=Rpc(base_fee=bf)
            def latest_scope(self,limit=8):return self.rpc
        prepared=ce.FreshState(chain_id=4663,syncing=False,block_number=100,block_hash=HASH_A,
            base_fee_wei=BF,nonce_latest=318,nonce_pending=318,balance_wei=RESERVE+FLOOR,
            sampled_start_ns=1,sampled_end_ns=2)
        cases=[(100_000_000,300_000_000,True,None),(50_000_000,300_000_000,True,None),(300_000_000,300_000_000,True,None),
               (300_000_001,300_000_000,False,'LATEST_BASE_FEE_EXCEEDS_FROZEN_MAX_FEE'),
               (600_000_000,300_000_000,False,'LATEST_BASE_FEE_EXCEEDS_FROZEN_MAX_FEE')]
        for bf,max_fee,expected,reason in cases:
            with self.subTest(coordinator='create',base_fee=bf,max_fee=max_fee):
                coordinator._active_rpc=Scope(bf)
                if expected:
                    _,decision=coordinator._latest_pre_sign(phase='create',prepared=prepared,
                        reserve_wei=RESERVE,max_fee_per_gas_wei=max_fee,enforce=True)
                    self.assertTrue(decision['pass'])
                    self.assertEqual(decision['effective_max_fee_per_gas_wei'],min(max_fee,3*bf))
                else:
                    with self.assertRaisesRegex(ce.RunBlocked,reason):
                        coordinator._latest_pre_sign(phase='create',prepared=prepared,
                            reserve_wei=RESERVE,max_fee_per_gas_wei=max_fee,enforce=True)
        for bf,expected in [(BF,True),(BF//2,True),(BF+1,True),(3*BF,True),(3*BF+1,False)]:
            with self.subTest(coordinator='early_smoke',base_fee=bf):
                smoke,result=self.smoke_fixture(Rpc(base_fee=bf))
                smoke.signer_factory=lambda:factory_calls.append('smoke')
                smoke.submit=lambda *args:submit_calls.append('smoke')
                if expected:
                    _,decision=smoke._latest_pre_sign(result,phase='early_smoke',enforce=True)
                    self.assertTrue(decision['pass'])
                    prepared=3*BF
                    self.assertEqual(result['gas']['max_fee_per_gas_wei'],min(prepared,3*bf))
                else:
                    with self.assertRaisesRegex(es.SmokeBlocked,'LATEST_BASE_FEE_EXCEEDS_FROZEN_MAX_FEE'):
                        smoke._latest_pre_sign(result,phase='early_smoke',enforce=True)
        self.assertEqual(factory_calls,[])
        self.assertEqual(submit_calls,[])


if __name__ == '__main__':
    unittest.main(verbosity=2)
