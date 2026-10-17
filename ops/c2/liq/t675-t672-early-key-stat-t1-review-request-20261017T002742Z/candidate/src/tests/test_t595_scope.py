from pathlib import Path
import copy,json,tempfile,time,unittest
from dataclasses import replace
from unittest import mock
import arb_runtime_adapter as rt
import r7_batch as batch
import record_inputs as ri
import tax_scope as ts
from test_t579_complete_cli import Environment,write

class CandidateScopeTests(unittest.TestCase):
    def setUp(self):self.e=Environment()
    def tearDown(self):self.e.close()

    def install(self,record,change,*,reseal=False):
        e=self.e;original=e.last_scope
        folder=Path(tempfile.mkdtemp(prefix='scope-negative-',dir=e.folder))
        scope=copy.deepcopy(original['scope']);facts=copy.deepcopy(original['facts'])
        rawfacts=copy.deepcopy(original['rawfacts'])
        change(scope,facts,rawfacts)
        # Rewriting an overlay/manifest cannot rewrite already pinned original facts.
        if facts!=original['facts']:
            scope['execution_facts']=write(folder/'facts.json',facts)
        if reseal:
            review={'schema':'t595-tax-scope-review/v1','origin':'synthetic-test-fixture','verdict':'MOCK_ACCEPT',
              'author_id':'SYNTHETIC-AUTHOR','reviewer_id':'SYNTHETIC-REVIEWER','scope_kind':'EXACT_CANDIDATE_POINT',
              'subject_sha256':ts.subject(scope)}
            scope['review']=write(folder/'review.json',review)
        q=copy.deepcopy(original['q']);q['candidate_tax_scope_proofs']=[write(folder/'scope.json',scope)]
        doc=dict(original['inputs'],arb_qualification=write(folder/'q.json',q))
        return write(folder/'inputs.json',doc)['path']

    def rejects(self,change,*,reseal=False):
        record=self.e.record();path=self.install(record,change,reseal=reseal)
        before=self.e.config.extension_ledger_path.read_bytes()
        rc,run,out=self.e.cli(record,inputs=path)
        self.assertEqual(rc,2,out);self.assertIn('TAX_SCOPE_',out)
        self.assertEqual(before,self.e.config.extension_ledger_path.read_bytes())
        self.assertFalse(self.e.chain.submissions);self.assertFalse(self.e.config.signer_path.exists())
        return out

    def test_same_candidate_exact_scope_complete_cli_positive(self):
        record=self.e.record();rc,run,out=self.e.cli(record)
        self.assertEqual(rc,0,out)
        result=json.loads((run/'result.jsonl').read_bytes())
        self.assertEqual(result['stage'],'pre_sign_readonly');self.assertFalse(result['signer_read'])
        self.assertTrue(result['tax_scope_context_sha256'])
        self.assertLessEqual(result['producer_to_final_gate_ns'],300000000)

    def test_wrong_token_scope_full_cli(self):
        self.rejects(lambda s,f,r:s['context']['legs'][0].update(token_in='0x'+'1'*40))
    def test_wrong_pool_scope_full_cli(self):
        self.rejects(lambda s,f,r:s['context']['legs'][0].update(pool='0x'+'1'*40))
    def test_wrong_codehash_scope_full_cli(self):
        self.rejects(lambda s,f,r:s['contracts'][0].update(runtime_keccak256='0x'+'0'*64),reseal=True)
    def test_current_token_code_changed_full_cli(self):
        record=self.e.record();self.e.chain.scope_codes[self.e.config.required_weth.lower()]=b'CURRENT-CODE-CHANGED'
        rc,_,out=self.e.cli(record);self.assertEqual(rc,2);self.assertIn('CURRENT_CODEHASH_MISMATCH',out)
    def test_proxy_implementation_metadata_cannot_wash_raw_slot(self):
        def change(s,f,r):
            n=next(n for n in s['contracts'] if n['proxy_kind']=='EIP1967_COMPILED')
            n['implementation']='0x'+'d'*40
        self.assertIn('PROXY_IMPLEMENTATION_MISMATCH',self.rejects(change,reseal=True))
    def test_missing_proxy_implementation_code_scope(self):
        def change(s,f,r):
            impl=next(n for n in s['contracts'] if n['proxy_kind']=='EIP1967_COMPILED')['implementation']
            s['contracts']=[n for n in s['contracts'] if n['address']!=impl]
        self.assertIn('IMPLEMENTATION_OR_CONTRACT_MISSING',self.rejects(change,reseal=True))
    def test_zero_slot_does_not_prove_nonproxy(self):
        def change(s,f,r):
            n=next(n for n in s['contracts'] if n['proxy_kind']=='EIP1967_COMPILED')
            n['proxy_kind']='DIRECT_COMPILED';n['implementation']=None;n['state_slots']=[]
        self.assertIn('STATIC_PROXY_RESOLUTION_NOT_REVIEWED',self.rejects(change,reseal=True))
    def test_wrong_direction_scope_full_cli(self):
        self.rejects(lambda s,f,r:s['context']['legs'][0].update(zero_for_one=not s['context']['legs'][0]['zero_for_one']))
    def test_exact_amount_metadata_cannot_wash_raw_facts(self):
        self.assertIn('RAW_FACT_METADATA_MISMATCH',self.rejects(
          lambda s,f,r:f['leg_amounts'][0].update(amount_in_wei=str(int(f['leg_amounts'][0]['amount_in_wei'])+1)),reseal=True))
    def test_range_string_is_not_range_proof(self):
        self.assertIn('RAW_FACT_METADATA_MISMATCH',self.rejects(
          lambda s,f,r:f['leg_amounts'][0].update(domain_kind='INDEPENDENTLY_APPROVED_RANGE',min_wei='0',max_wei=str(10**40)),reseal=True))
    def test_wrong_block_hash_scope_full_cli(self):
        self.rejects(lambda s,f,r:s['context'].update(block_hash='0x'+'0'*64))
    def test_old_block_cannot_cover_current_candidate(self):
        self.assertIn('ANCHOR_OR_EXPIRY_INVALID',self.rejects(
           lambda s,f,r:f.update(execution_state_block=f['execution_state_block']-1),reseal=True))
    def test_expired_scope_full_cli(self):
        self.assertIn('ANCHOR_OR_EXPIRY_INVALID',self.rejects(
           lambda s,f,r:f.update(expires_at_epoch=f['execution_timestamp_s']),reseal=True))
    def test_owner_executor_or_original_final_mapping_changed(self):
        for field,value in [('owner','0x'+'1'*40),('executor','0x'+'2'*40),('original_final_sha256','3'*64),
                            ('tightened_final_sha256','4'*64),('tightened_max_block',90000008)]:
            with self.subTest(field=field):self.rejects(lambda s,f,r:s['context'].update({field:value}))
    def test_only_primary_accept_and_token_hashes_is_insufficient(self):
        record=self.e.record();folder=Path(tempfile.mkdtemp(prefix='scope-absent-',dir=self.e.folder))
        q=copy.deepcopy(self.e.qualification)
        # T579's entire old qualification remains; the exact candidate scope is absent.
        doc=dict(self.e.inputdoc,arb_qualification=write(folder/'q.json',q))
        ref=write(folder/'inputs.json',doc)
        rc,_,out=self.e.cli(record,inputs=ref['path']);self.assertEqual(rc,2)
        self.assertIn('EXACT_POINT_PROOF_REQUIRED',out)
    def test_transfer_screen_and_unknown_evidence_kind_rejected(self):
        for kind in ['TRANSFER_SCREEN','TOKEN_TRANSFER_CONTEXT_ONLY','ZERO_TAX_OBSERVED','unknown_kind']:
            with self.subTest(kind=kind):
                self.rejects(lambda s,f,r:s.update(evidence_kind=kind),reseal=True)
    def test_original_eligible_false_cannot_become_production_by_metadata(self):
        record=self.e.record();expected=self.e.last_scope['context'];inputs=self.e.inputs
        # Production consumption cannot accept the fixture, even if wrapper flags are rewritten.
        with self.assertRaises(rt.GateFailure):
            ts.load_point(inputs,expected,replace(self.e.config,test_only_fixture=False))
        self.assertFalse(self.e.chain.submissions)
    def test_300ms_includes_tax_preparation_and_disk(self):
        record=self.e.record();original=self.e.chain.handle;delayed=False
        def slow(request):
            nonlocal delayed
            if request['method']=='eth_getCode' and not delayed:
                delayed=True;time.sleep(.301)
            return original(request)
        self.e.chain.handle=slow
        rc,_,out=self.e.cli(record);self.assertEqual(rc,2,out)
        self.assertIn('STALE_OR_FUTURE',out);self.assertFalse(self.e.chain.submissions)
    def test_current_header_change_during_scope_reads_rejected(self):
        record=self.e.record();original=self.e.chain.handle;count=0
        def drift(request):
            nonlocal count
            result=original(request)
            if request['method']=='eth_getCode':
                count+=1
                if count==2:self.e.chain.head_number+=1
            return result
        self.e.chain.handle=drift
        rc,_,out=self.e.cli(record);self.assertEqual(rc,2,out)
        self.assertTrue('BLOCK_GAP' in out or 'HEAD' in out,out)
        self.assertFalse(self.e.chain.submissions)

    def test_changed_actual_plan_cannot_reuse_unmodified_context(self):
        record=self.e.record();proof=batch.bind_t551_record(record,rt.canonical_json(record),self.e.config)
        rpc=rt.JsonRpcReadOnlyAdapter(self.e.config.rpc_url)
        intent=ri.derive_intent(record,proof,self.e.config,rpc,self.e.inputs,Path(tempfile.mkdtemp(dir=self.e.folder)))
        plan=rt.ac.decode_arb_calldata(intent.calldata)
        expected=ts.from_intent(intent,self.e.config)
        with self.assertRaises(rt.GateFailure) as caught:
            ri.qualify_route(self.e.inputs,replace(plan,amount_in=plan.amount_in+1),self.e.config,
                             scope_context=intent.tax_scope_context,expected_context=expected)
        self.assertIn('ACTUAL_PLAN_CONTEXT_MISMATCH',caught.exception.code)

    def test_real_t440_false_observation_cannot_be_upgraded_by_scope_overlay(self):
        record=self.e.record();folder=Path(tempfile.mkdtemp(prefix='real-screen-reject-',dir=self.e.folder))
        observation=Path(__file__).resolve().parents[3]/'references/shadow-screen-t440/observation_allowlist.json'
        scope=copy.deepcopy(self.e.last_scope['scope'])
        scope['execution_facts']={'path':str(observation),'sha256':rt.sha256(observation.read_bytes())}
        # Wrapper names/flags may be changed; the pinned original remains TRANSFER_SCREEN/all false.
        scope['review']=write(folder/'review.json',{'schema':'t595-tax-scope-review/v1',
             'origin':'synthetic-test-fixture','verdict':'MOCK_ACCEPT','author_id':'A','reviewer_id':'B',
             'scope_kind':'EXACT_CANDIDATE_POINT','subject_sha256':ts.subject(scope)})
        q=dict(self.e.last_scope['q'],candidate_tax_scope_proofs=[write(folder/'scope.json',scope)])
        doc=dict(self.e.inputdoc,arb_qualification=write(folder/'q.json',q))
        ref=write(folder/'inputs.json',doc)
        rc,_,out=self.e.cli(record,inputs=ref['path']);self.assertEqual(rc,2,out)
        self.assertIn('RAW_FACT_KIND_INVALID',out)

    def test_archived_proxy_slot_wrong_fork_cannot_be_relabelled(self):
        record=self.e.record();scope=copy.deepcopy(self.e.last_scope['scope'])
        folder=Path(tempfile.mkdtemp(prefix='wrong-fork-',dir=self.e.folder))
        node=next(n for n in scope['contracts'] if n['proxy_kind']=='EIP1967_COMPILED')
        slot=node['state_slots'][0]
        request=write(folder/'req.json',{'jsonrpc':'2.0','id':9000,'method':'eth_getBlockByNumber',
                         'params':[hex(record['block']),False]})
        response=write(folder/'resp.json',{'jsonrpc':'2.0','id':9000,
                         'result':{'number':hex(record['block']),'hash':'0x'+'0'*64}})
        slot['state_anchor']=write(folder/'pair.json',{'request':request,'response':response})
        scope['review']=write(folder/'review.json',{'schema':'t595-tax-scope-review/v1','origin':'synthetic-test-fixture',
            'verdict':'MOCK_ACCEPT','author_id':'A','reviewer_id':'B','scope_kind':'EXACT_CANDIDATE_POINT','subject_sha256':ts.subject(scope)})
        q=dict(self.e.last_scope['q'],candidate_tax_scope_proofs=[write(folder/'scope.json',scope)])
        inputs=dict(self.e.inputdoc,arb_qualification=write(folder/'q.json',q))
        ref=write(folder/'inputs.json',inputs)
        rc,_,out=self.e.cli(record,inputs=ref['path']);self.assertEqual(rc,2,out)
        self.assertIn('ARCHIVED_STATE_BLOCK_HASH_MISMATCH',out)

    def test_final_signing_nonce_gas_and_fee_must_match_tax_execution(self):
        record=self.e.record();proof=batch.bind_t551_record(record,rt.canonical_json(record),self.e.config)
        rpc=rt.JsonRpcReadOnlyAdapter(self.e.config.rpc_url)
        intent=ri.derive_intent(record,proof,self.e.config,rpc,self.e.inputs,Path(tempfile.mkdtemp(dir=self.e.folder)))
        ts.verify_transaction(self.e.config,intent,nonce=320,gas_limit=65000,fee=3)
        for overrides in [{'nonce':321},{'gas_limit':65001},{'fee':4}]:
            kwargs={'nonce':320,'gas_limit':65000,'fee':3};kwargs.update(overrides)
            with self.assertRaises(rt.GateFailure) as caught:ts.verify_transaction(self.e.config,intent,**kwargs)
            self.assertIn('FINAL_TRANSACTION_SCOPE_MISMATCH',caught.exception.code)
