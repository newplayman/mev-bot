"""T148: real local git provenance; mock RPC only, no key or real signer."""
import copy
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import create_entrypoint as ce
import early_smoke as es
import native_wei as nw

ROOT = Path(__file__).resolve().parents[1]
TMP = ROOT / 'test-artifacts'
TMP.mkdir(exist_ok=True)
REVIEWER = 'non-author-high-reviewer'
CONTRACT = '0x' + '11' * 20
BLOCK_HASH = '0x' + 'ab' * 32
BF = 20_000_000

class T148Tests(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp(prefix='t148-', dir=TMP))
        self.addCleanup(patch.stopall)
        patch('urllib.request.urlopen', side_effect=AssertionError('NETWORK_FORBIDDEN')).start()

    def git(self, *args):
        return subprocess.run(['git', '-C', str(self.d), *args], check=True,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE).stdout.decode().strip()

    def committed_review(self, extra=None, suffix=''):
        self.git('init')
        stem=('-'+suffix) if suffix else ''
        output = self.d / ('executor'+stem+'.stdout')
        output.write_text('actual local test executor original output\n')
        review = {'verdict':'ACCEPT', 'author_uuid':es.AUTHOR, 'reviewer_uuid':REVIEWER,
                  'executor_pid':os.getpid(), 'executor_output_path':output.name,
                  'executor_output_sha256':ce.hash_file(output), **(extra or {})}
        dispatch = self.d / ('dispatch'+stem+'.json')
        dispatch.write_text(json.dumps({k:review[k] for k in ('executor_pid','author_uuid','reviewer_uuid','executor_output_path','executor_output_sha256')}))
        review.update(executor_dispatch_path=dispatch.name, executor_dispatch_sha256=ce.hash_file(dispatch))
        path = self.d / ('review'+stem+'.json')
        path.write_text(json.dumps(review, sort_keys=True))
        self.git('add', path.name)
        self.git('-c','user.name=Offline Test','-c','user.email=offline@example.invalid',
                 'commit','--no-gpg-sign','--allow-empty','-m','test: commit review evidence')
        provenance = {'art_git_commit':self.git('rev-parse','HEAD'),
                      'art_review_path':path.name}
        patch.object(ce, 'REVIEW_REPOSITORY', self.d).start()
        return path, review, provenance

    def plan(self, upper=60_000):
        calldata = es.encode_smoke_calldata(timestamp=1792000000, block_number=100)
        rules = {'trace_gas_relation_to_intrinsic':'includes_intrinsic',
                 'relation_evidence_sha256':ce.hash_file(ROOT/'gas-interpretation-evidence.json'),
                 'all_in_upper_gas_units':120000,
                 'gas_limit_formula':'ceil(all_in_upper_gas_units*13/10)',
                 'max_fee_formula':'3*base_fee_wei', 'smoke_cap_wei':es.MAX_SMOKE,
                 'create_cap_wei':nw.CREATE_CAP, 'day_cap_wei':nw.DAY_CAP,
                 'envelope_cap_wei':nw.ENVELOPE_CAP, 'native_floor_wei':nw.NATIVE_FLOOR}
        static = {'candidate_source_sha256':{
                      'early_smoke.py':ce.hash_file(Path(es.__file__)),
                      'create_entrypoint.py':ce.hash_file(Path(ce.__file__))},
                  'calldata_template_sha256':es.calldata_template_sha(),
                  'gas_rules_sha256':es.canonical_sha(rules),
                  'runtime_sha256':nw.RUNTIME_SHA, 'gas_rules':rules}
        path, review, provenance = self.committed_review(static)
        plan = {'schema':'rh-early-smoke-gas-plan/v1', **static,
                'gas_bound_review_path':path.name,
                'gas_bound_review_sha256':ce.hash_file(path), **provenance}
        gp = self.d / 'gas.json'
        gp.write_text(json.dumps(plan))
        return gp, plan, calldata

    def evaluate(self, gp, plan, calldata, **changes):
        args = {'block_number':100, 'block_hash':BLOCK_HASH, 'timestamp':1792000000, 'base_fee':BF,
                'to':CONTRACT, 'calldata':calldata,
                'simulation':{'reason':'BAD_LEG_COUNT','status':0,'logs':[],'gas_used':32767},
                'ni':{'l1_gas_units':1000,'base_fee':BF,'l1_base_fee_estimate':1,'abi_verified':True,
                      'selector':'0x77d488a2','abi_source_sha256':'f42de11ff893d17ed7e490094f4d21730f9720a93dbb6e190de35a7e9481d752','return_bytes':96,'return_types':['uint64','uint256','uint256']},
                'estimate_error':{'reason':'BAD_LEG_COUNT'}}
        args.update(changes)
        return es.GasPlan(gp).evaluate(plan, **args)

    def test_unsigned_review_requires_real_committed_bytes_and_executor(self):
        path, review, provenance = self.committed_review()
        self.assertNotIn('signature_verified', review)
        got = ce.verify_review_provenance(path, review, provenance, author=es.AUTHOR)
        self.assertEqual(got['art_git_commit'], self.git('rev-parse','HEAD'))
        self.assertEqual(got['review_sha256'],ce.hash_file(path))
        self.assertEqual(got['executor_output_sha256'],ce.hash_file(self.d/review['executor_output_path']))

    def test_uncommitted_modified_review_is_rejected(self):
        path, review, provenance = self.committed_review()
        path.write_text(path.read_text()+'\n')
        with self.assertRaisesRegex(ce.RunBlocked,'COMMITTED_SHA_MISMATCH'):
            ce.verify_review_provenance(path,review,provenance,author=es.AUTHOR)

    def test_missing_commit_path_and_arbitrary_repository_cannot_self_assert(self):
        path, review, provenance = self.committed_review()
        for bad in ({'art_git_commit':'f'*40}, {'art_review_path':'missing.json'},
                    {'art_review_path':'../review.json'}, {'art_git_commit':'true'}):
            with self.subTest(bad=bad), self.assertRaises(ce.RunBlocked):
                ce.verify_review_provenance(path,review,{**provenance,**bad,
                    'art_repository':'/arbitrary/untrusted'},author=es.AUTHOR)

    def test_review_author_is_rejected(self):
        path, review, provenance = self.committed_review({'reviewer_uuid':es.AUTHOR})
        with self.assertRaisesRegex(ce.RunBlocked,'NOT_INDEPENDENT'):
            ce.verify_review_provenance(path,review,provenance,author=es.AUTHOR)

    def test_completed_executor_is_accepted_without_process_liveness(self):
        path, review, provenance = self.committed_review({'executor_pid':999999999})
        with patch.object(ce.os,'kill',side_effect=AssertionError('LIVENESS_FORBIDDEN')):
            got=ce.verify_review_provenance(path,review,provenance,author=es.AUTHOR)
        self.assertEqual(got['executor_pid'],999999999)
        self.assertEqual(got['executor_dispatch_sha256'],ce.hash_file(self.d/'dispatch.json'))

    def test_dispatch_sha_and_each_identity_binding_fail_closed(self):
        for field,value in [('executor_pid',12345),('author_uuid','different-author'),
                            ('reviewer_uuid','different-reviewer'),('executor_output_path','other.out'),
                            ('executor_output_sha256','0'*64)]:
            with self.subTest(field=field):
                path,review,provenance=self.committed_review()
                dispatch=self.d/'dispatch.json';d=json.loads(dispatch.read_text());d[field]=value
                dispatch.write_text(json.dumps(d))
                with self.assertRaisesRegex(ce.RunBlocked,'DISPATCH_SHA_MISMATCH'):
                    ce.verify_review_provenance(path,review,provenance,author=es.AUTHOR)
                review['executor_dispatch_sha256']=ce.hash_file(dispatch)
                path.write_text(json.dumps(review,sort_keys=True));self.git('add',path.name)
                self.git('-c','user.name=Offline Test','-c','user.email=offline@example.invalid',
                         'commit','--no-gpg-sign','--allow-empty','-m','test: changed dispatch binding')
                provenance['art_git_commit']=self.git('rev-parse','HEAD')
                with self.assertRaisesRegex(ce.RunBlocked,'DISPATCH_METADATA_MISMATCH'):
                    ce.verify_review_provenance(path,review,provenance,author=es.AUTHOR)

    def test_missing_dispatch_and_author_mismatch_stop(self):
        path,review,provenance=self.committed_review()
        (self.d/'dispatch.json').rename(self.d/'dispatch.saved.json')
        with self.assertRaisesRegex(ce.RunBlocked,'DISPATCH_UNAVAILABLE'):
            ce.verify_review_provenance(path,review,provenance,author=es.AUTHOR)
        path,review,provenance=self.committed_review({'author_uuid':'wrong-author'})
        with self.assertRaisesRegex(ce.RunBlocked,'AUTHOR_IDENTITY_MISMATCH'):
            ce.verify_review_provenance(path,review,provenance,author=es.AUTHOR)

    def test_empty_missing_and_changed_original_output_are_rejected(self):
        path, review, provenance = self.committed_review()
        output = self.d / 'executor.stdout'
        output.write_text('')
        with self.assertRaisesRegex(ce.RunBlocked,'OUTPUT_UNAVAILABLE'):
            ce.verify_review_provenance(path,review,provenance,author=es.AUTHOR)
        output.write_text('changed original output')
        with self.assertRaisesRegex(ce.RunBlocked,'OUTPUT_SHA_MISMATCH'):
            ce.verify_review_provenance(path,review,provenance,author=es.AUTHOR)

    def test_smoke_qualification_accepts_two_distinct_roles_with_real_provenance(self):
        path, review, provenance = self.committed_review({'sender_sha256':'s'})
        second, second_review, second_provenance = self.committed_review({'sender_sha256':'s','reviewer_uuid':'level1-reviewer'},suffix='level1')
        trust = self.d / 'trusted-root.md'; trust.write_text('accepted root review')
        manifest = {'stage':'smoke','sender_sha256':'s','trusted_root_path':trust.name,
                    'trusted_root_sha256':ce.hash_file(trust), 'artifacts':[{
                    'role':'independent_review','path':path.name,'sha256':ce.hash_file(path),
                    'reviewer_uuid':REVIEWER,'verdict':'ACCEPT','sender_sha256':'s',**provenance},
                    {'role':'level1_review','path':second.name,'sha256':ce.hash_file(second),
                    'reviewer_uuid':'level1-reviewer','verdict':'ACCEPT','sender_sha256':'s',**second_provenance}]}
        p = self.d / 'qualification.json'; p.write_text(json.dumps(manifest))
        q = es.SmokeQualification(p,{'sender_sha256':'s'},trusted_root_path=trust,
                                  trusted_root_sha256=ce.hash_file(trust))
        got = q.check()
        self.assertEqual(got['state'],'ACCEPT',got)
        self.assertEqual(got['provenance'][0]['art_git_commit'],provenance['art_git_commit'])

    def test_create_qualification_uses_same_no_signature_provenance(self):
        binding = {'stage':'create','r2_sha256':nw.R2_SHA,
                   'sender_sha256':'sender','r2_sender_sha256':ce.R2_SENDER_FILE_SHA}
        path, review, provenance = self.committed_review(binding)
        chain = self.d/'chain.json';chain.write_text('{"chain":"fixture"}')
        # Distinct committed reviews for independent and level1 roles.
        second = {**review,'reviewer_uuid':'level1-non-author'}
        dispatch=self.d/'level1-dispatch.json';dispatch.write_text(json.dumps({k:second[k] for k in ('executor_pid','author_uuid','reviewer_uuid','executor_output_path','executor_output_sha256')}))
        second.update(executor_dispatch_path=dispatch.name,executor_dispatch_sha256=ce.hash_file(dispatch))
        p2=self.d/'level1.json';p2.write_text(json.dumps(second))
        self.git('add',p2.name);self.git('-c','user.name=Offline Test','-c',
            'user.email=offline@example.invalid','commit','--no-gpg-sign','--allow-empty','-m','test: level1')
        arts=[]
        for role,p,r,commit in [('independent_review',path,review,provenance['art_git_commit']),
                                ('level1_review',p2,second,self.git('rev-parse','HEAD'))]:
            arts.append({'role':role,'path':p.name,'sha256':ce.hash_file(p),
                         'reviewer_uuid':r['reviewer_uuid'],'verdict':'ACCEPT',**binding,
                         'art_git_commit':commit,'art_review_path':p.name})
        m={'stage':'create',**binding,'artifacts':arts,
           'existing_stage_chain':[{'verdict':'ACCEPT','verified':True}],
           'root_verifier_sha256':'root','qualification_chain_file':chain.name,
           'qualification_chain_sha256':ce.hash_file(chain)}
        manifest=self.d/'manifest.json';manifest.write_text(json.dumps(m))
        q=ce.ProductionQualification(manifest,current_sender_sha='sender',trusted_root_sha256='root')
        got=q.check('create');self.assertEqual(got['state'],'ACCEPT',got)
        self.assertEqual(len(got['provenance']),2)

    def test_new_dynamic_block_simulation_and_l1_do_not_invalidate_static_review(self):
        gp, plan, calldata = self.plan()
        review=json.loads((self.d/'review.json').read_text())
        self.assertFalse({'block_hash','block_number','trace_gas','l1_gas_units','calldata_sha256'} & review.keys())
        a=self.evaluate(gp,plan,calldata)
        fresh_calldata=es.encode_smoke_calldata(timestamp=1792000300,block_number=300)
        b=self.evaluate(gp,plan,fresh_calldata,block_number=300,timestamp=1792000300,block_hash='0x'+'cd'*32,
                        simulation={'reason':'BAD_LEG_COUNT','status':0,'logs':[],'gas_used':30000},
                        ni={'l1_gas_units':1200,'base_fee':BF,'l1_base_fee_estimate':1,'abi_verified':True,
                            'selector':'0x77d488a2','abi_source_sha256':'f42de11ff893d17ed7e490094f4d21730f9720a93dbb6e190de35a7e9481d752','return_bytes':96,'return_types':['uint64','uint256','uint256']})
        self.assertNotEqual(a['all_in_gas_units'],b['all_in_gas_units'])
        self.assertEqual(a['gas_limit'],b['gas_limit'])
        self.assertEqual(b['gas_limit'],156000)

    def test_review_and_plan_bind_exactly_four_static_categories(self):
        gp,plan,calldata=self.plan()
        review=json.loads((self.d/'review.json').read_text())
        metadata={'verdict','author_uuid','reviewer_uuid','executor_pid','executor_dispatch_path','executor_dispatch_sha256','executor_output_path','executor_output_sha256'}
        self.assertEqual(set(review)-metadata,
             {'candidate_source_sha256','calldata_template_sha256','gas_rules_sha256','runtime_sha256','gas_rules'})
        self.assertFalse({'chain_id','from','to','value_wei','calldata_sha256','block_hash','block_number','trace_gas','l1_gas_units'} & set(plan))
        self.evaluate(gp,plan,calldata)
        for field,value in [('chain_id',4663),('from',nw.EOA),('to',CONTRACT),
                            ('value_wei',0),('block_hash',BLOCK_HASH),('trace_gas',30000),
                            ('l1_gas_units',1200)]:
            with self.subTest(field=field),self.assertRaisesRegex(es.SmokeBlocked,'STATIC_FIELDS_ONLY'):
                self.evaluate(gp,{**plan,field:value},calldata)
        with self.assertRaisesRegex(es.SmokeBlocked,'CURRENT_DESTINATION_INVALID'):
            self.evaluate(gp,plan,calldata,to='0x'+'00'*20)

    def test_dynamic_gas_over_approved_upper_and_wrong_revert_stop(self):
        gp,plan,calldata=self.plan()
        for simulation,reason in [({'reason':'BAD_LEG_COUNT','status':0,'logs':[],'gas_used':130000},'EXCEEDS_REVIEWED'),
                             ({'reason':'OTHER','status':0,'logs':[],'gas_used':30000},'CURRENT_SIMULATION'),
                             ({'reason':'BAD_LEG_COUNT','status':1,'logs':[],'gas_used':30000},'CURRENT_SIMULATION'),
                             ({'reason':'BAD_LEG_COUNT','status':0,'logs':[{'data':'0x'}],'gas_used':30000},'CURRENT_SIMULATION')]:
            with self.subTest(reason=reason),self.assertRaisesRegex(es.SmokeBlocked,reason):
                self.evaluate(gp,plan,calldata,simulation=simulation)

    def test_static_source_calldata_runtime_and_rule_tampering_stop(self):
        gp,plan,calldata=self.plan()
        for field,value in [('candidate_source_sha256',{}),('runtime_sha256','0'*64),
                            ('calldata_template_sha256','0'*64),('gas_rules',{**plan['gas_rules'],'smoke_cap_wei':es.MAX_SMOKE+1})]:
            with self.subTest(field=field),self.assertRaises(es.SmokeBlocked):
                self.evaluate(gp,{**plan,field:value},calldata)

    def test_bad_l1_basefee_estimate_and_wei_caps_stop(self):
        gp,plan,calldata=self.plan()
        verified={'abi_verified':True,'selector':'0x77d488a2','abi_source_sha256':'f42de11ff893d17ed7e490094f4d21730f9720a93dbb6e190de35a7e9481d752','return_bytes':96,'return_types':['uint64','uint256','uint256']}
        for changes in [{'ni':{'l1_gas_units':0,'base_fee':BF,'l1_base_fee_estimate':1,**verified}},
                        {'ni':{'l1_gas_units':True,'base_fee':BF,'l1_base_fee_estimate':0,**verified}},
                        {'ni':{'l1_gas_units':-1,'base_fee':BF,'l1_base_fee_estimate':0,**verified}},
                        {'ni':{'l1_gas_units':0,'base_fee':BF,'l1_base_fee_estimate':False,**verified}},
                        {'ni':{'l1_gas_units':1000,'base_fee':BF+1,'l1_base_fee_estimate':1,**verified}},
                        {'estimate_error':{'reason':'OTHER'}},
                        {'base_fee':70_000_000,'ni':{'l1_gas_units':1000,'base_fee':70_000_000,'l1_base_fee_estimate':1,**verified}}]:
            with self.subTest(changes=changes),self.assertRaises(es.SmokeBlocked):
                self.evaluate(gp,plan,calldata,**changes)

    def test_proof_fsync_has_source_review_and_raw_rpc_hashes(self):
        raw=self.d/'rpc';raw.mkdir();(raw/'request.json').write_text('{"method":"fixture"}')
        class Rpc: out=raw
        ref=ce.write_pre_sign_proof(self.d,stage='smoke',current={'nonce_latest':318},
              rules={'native_floor_wei':nw.NATIVE_FLOOR},review={'art_git_commit':'a'*40},rpc=Rpc())
        payload=json.loads(Path(ref['path']).read_text())
        self.assertEqual(ref['sha256'],ce.hash_file(Path(ref['path'])))
        self.assertEqual(payload['candidate_source_sha256']['early_smoke.py'],ce.hash_file(Path(es.__file__)))
        self.assertEqual(payload['raw_rpc_evidence'][0]['sha256'],ce.hash_file(raw/'request.json'))
        self.assertFalse(payload['sign']);self.assertFalse(payload['send'])

    def test_proof_write_failure_does_not_return_permission(self):
        with patch.object(ce,'exclusive_write',side_effect=OSError('disk failure')):
            with self.assertRaises(OSError):
                ce.write_pre_sign_proof(self.d,stage='create',current={},rules={},review={},rpc=None)

    def coordinator(self, *, mutation=None):
        gp, plan, calldata = self.plan()
        mutation = mutation or {}
        outer = self
        class Rpc:
            calls = 0
            def expected_error(self, method, params, reason):
                self.calls += 1
                self.last_estimate = params
                return {'message':'execution reverted: BAD_LEG_COUNT'}
            def call(self, method, params):
                self.calls += 1
                if method == 'eth_syncing': return False
                if method == 'eth_simulateV1': self.last_simulation=params; return [{'calls':[{'status':hex(mutation.get('status',0)),'logs':mutation.get('logs',[]),'gasUsed':hex(mutation.get('gas',30000)),'error':{'code':3,'message':'execution reverted: '+mutation.get('reason','BAD_LEG_COUNT')}}]}]
                if method == 'eth_getBlockByNumber':
                    n=mutation.get('head',101) if params[0]=='latest' else int(params[0],16)
                    h=mutation.get('prepared_hash',BLOCK_HASH) if n==100 else mutation.get('head_hash',BLOCK_HASH)
                    return {'number':hex(n),'hash':h,'baseFeePerGas':hex(mutation.get('base_fee',BF)),
                            'timestamp':hex(mutation.get('timestamp',1792013700))}
                if method == 'eth_getTransactionCount': return hex(mutation.get('nonce',318))
                if method == 'eth_getBalance': return hex(mutation.get('balance',2*10**18))
                if method == 'eth_simulateV1':
                    reason=mutation.get('reason','BAD_LEG_COUNT')
                    return [{'calls':[{'status':hex(mutation.get('status',0)),'logs':mutation.get('logs',[]),
                        'gasUsed':hex(mutation.get('gas',30000)),
                        'error':{'code':3,'message':'execution reverted: '+reason}}]}]
                if method == 'eth_call':
                    return '0x'+(1200).to_bytes(32,'big').hex()+mutation.get('base_fee',BF).to_bytes(32,'big').hex()+(1).to_bytes(32,'big').hex()
                raise AssertionError(method)
        rpc=Rpc()
        cross_source=self.d/'cross-source.json';cross_source.write_text(json.dumps({'provenance_class':'sender_fresh_rpc','logical_rpc_count':0}))
        cross_path=self.d/'cross.json';cross_path.write_text(json.dumps({'schema':'rh-cross-sender-ledger-reconcile/v1','chain_id':nw.CHAIN_ID,'deployer':nw.EOA,'open_intents':0,'unknown_unresolved':0,'uncovered_nonces':0,'verdict':'RECONCILED','source_files':[{'path':cross_source.name,'sha256':es.hash_file(cross_source),'source_class':'sender_fresh_rpc','logical_rpc_count':0}]}))
        result={'deployment_address':CONTRACT,'calldata':calldata,
                'calldata_sha256':es.sha(bytes.fromhex(calldata[2:])),'runtime_sha256':nw.RUNTIME_SHA,
                'block_number':100,'block_hash':BLOCK_HASH,'nonce_latest':318,
                'nonce_pending':318,'native_balance_wei':2*10**18,
                'fresh_end_ns':es.time.time_ns(),'gas':self.evaluate(gp,plan,calldata),
                'data_pass':True}
        class Qual:
            def check(self): return {'state':'ACCEPT','fixture_only':True}
        class Ledger:
            def exists(self): return True
            def _load(self): return [],{'next_nonce':318,'last_proof_sha256':'0'*64}
            def evaluate(self,**kw): return {'fixture_only':True}
            def append(self,row,**kw): pass
        class Lock:
            def __enter__(self):return self
            def __exit__(self,*args):pass
        class Coordinator(es.EarlySmokeCoordinator):
            def _load_deployment_address(self):return CONTRACT
            def _prepare(self,**kwargs):return copy.deepcopy(result)
        coordinator=Coordinator(root=ROOT,rpc=rpc,gas_plan=gp,asset_plan=self.d/'unused-assets',
                    deployment_path=self.d/'unused-deploy',cross_sender_ledger=cross_path,
                    qualification=Qual(),auth_path=ROOT/'RH-LIVE-STANDING-USER-AUTH-DRAFT-R2-20261014.md',
                    ledger=Ledger(),bootstrap=nw.BootstrapProof.mock_for_tests(),
                    lock_path=self.d/'fixture.lock',signer_factory=None,submit=None,
                    stop=ce.StopUnion(paths=(self.d/'absent-stop',)),now=lambda:'2026-10-14T21:35:00Z',
                    lock_factory=Lock,mock_live=False)
        return coordinator,result

    def test_real_coordinator_reloads_dynamic_rpc_and_refreshes_block_bound_calldata(self):
        c,result=self.coordinator()
        prepared_calldata=result['calldata']
        snap,decision=c._latest_pre_sign(result,enforce=True)
        self.assertTrue(decision['pass'])
        self.assertEqual(result['gas']['simulation_gas'],30000)
        self.assertEqual(result['gas']['l1_gas_units'],1200)
        self.assertEqual(result['sign_current_gas']['block_number'],101)
        self.assertEqual(c.rpc.last_estimate[0]['data'],result['calldata'])
        self.assertEqual(c.rpc.last_estimate[1],hex(101))
        self.assertEqual(c.rpc.last_simulation[1],hex(101))
        self.assertEqual(c.rpc.last_simulation[0]['validation'],False)
        self.assertEqual(c.rpc.last_simulation[0]['blockStateCalls'][0]['calls'][0]['data'],result['calldata'])
        self.assertNotEqual(result['calldata'],prepared_calldata)
        self.assertEqual(result['dynamic_pre_sign']['timestamp'],1792013700)
        self.assertEqual(result['dynamic_pre_sign']['max_block_number'],102)

    def test_pre_sign_accepts_thirty_blocks_and_rejects_rollback_or_over_30(self):
        c,result=self.coordinator(mutation={'head':130})
        snap,decision=c._latest_pre_sign(result,enforce=True)
        self.assertEqual((snap['block_number'],decision['head_gap_from_prepared']),(130,30))
        for head,reason in [(99,'PRE_SIGN_HEAD_ROLLBACK'),(131,'PRE_SIGN_HEAD_ADVANCED_OVER_30_BLOCKS')]:
            c,result=self.coordinator(mutation={'head':head})
            with self.subTest(head=head),self.assertRaisesRegex(es.SmokeBlocked,reason):c._latest_pre_sign(result,enforce=True)

    def test_pre_sign_rejects_stale_header_reorg_nonce_and_balance_drift(self):
        cases=[({'timestamp':1792013694},'PRE_SIGN_HEADER_OVER_5S_OLD'),
               ({'prepared_hash':'0x'+'ef'*32},'PREPARED_BLOCK_NOT_CANONICAL'),
               ({'nonce':319},'PRE_SIGN_NONCE_DRIFT'),
               ({'balance':2*10**18-1},'PRE_SIGN_BALANCE_DRIFT')]
        for mutation,reason in cases:
            c,result=self.coordinator(mutation=mutation)
            with self.subTest(reason=reason),self.assertRaisesRegex(es.SmokeBlocked,reason):c._latest_pre_sign(result,enforce=True)

    def test_pre_sign_rejects_wrong_simulation_reason_or_logs(self):
        for mutation in ({'reason':'OTHER'},{'logs':[{'address':CONTRACT,'data':'0x'}]}):
            c,result=self.coordinator(mutation=mutation)
            with self.subTest(mutation=mutation),self.assertRaisesRegex(es.SmokeBlocked,'CURRENT_SIMULATION_NOT_EXPECTED_EARLY_REVERT'):
                c._latest_pre_sign(result,enforce=True)

    def test_reprice_and_gas_caps_fail_closed(self):
        c,result=self.coordinator(mutation={'base_fee':50_000_000})
        _,decision=c._latest_pre_sign(result,enforce=True)
        self.assertTrue(decision['pass'])
        self.assertEqual((result['base_fee_wei'],result['gas']['max_fee_per_gas_wei']),(50_000_000,60_000_000))
        c,result=self.coordinator(mutation={'base_fee':400_000_000})
        with self.assertRaisesRegex(es.SmokeBlocked,'LATEST_BASE_FEE_EXCEEDS_FROZEN_MAX_FEE'):
            c._latest_pre_sign(result,enforce=True)
        gp,plan,calldata=self.plan(upper=100_000)
        with self.assertRaisesRegex(es.SmokeBlocked,'SMOKE_CAP_EXCEEDED'):
            self.evaluate(gp,plan,calldata,base_fee=70_000_000,max_fee_per_gas_override=210_000_000,
                          ni={'l1_gas_units':1000,'base_fee':70_000_000,'l1_base_fee_estimate':1,'abi_verified':True,
                              'selector':'0x77d488a2','abi_source_sha256':'f42de11ff893d17ed7e490094f4d21730f9720a93dbb6e190de35a7e9481d752','return_bytes':96,'return_types':['uint64','uint256','uint256']})

    def test_sign_boundary_nonce_and_balance_drift_stop(self):
        for mutation in ({'nonce':319},{'balance':nw.NATIVE_FLOOR}):
            with self.subTest(mutation=mutation):
                c,result=self.coordinator(mutation=mutation)
                with self.assertRaisesRegex(es.SmokeBlocked,'PRE_SIGN_(NONCE|BALANCE)_DRIFT|LATEST_PRE_SIGN_GATE'):
                    c._latest_pre_sign(result,enforce=True)

    def test_proof_exists_before_signer_factory_and_no_signature_is_created(self):
        c,result=self.coordinator();called=[]
        class ReachedBoundary(Exception):pass
        def factory():
            proofs=list(self.d.glob('pre-sign-proof-*.json'))
            self.assertEqual(len(proofs),1)
            proof=json.loads(proofs[0].read_text())
            self.assertEqual(proof['current']['simulation']['reason'],'BAD_LEG_COUNT')
            self.assertEqual(proof['current']['nonce_latest'],318)
            called.append(True)
            raise ReachedBoundary()
        c.signer_factory=factory
        with patch.object(es.SmokeBundle,'verify',return_value={'fixture_only':True}):
            with self.assertRaises(ReachedBoundary):c.run(mode='live',out=self.d)
        self.assertEqual(called,[True])

    def test_latest_base_fee_reprices_mock_signer_tx_and_persisted_proof(self):
        c,result=self.coordinator(mutation={'base_fee':20_040_000});captured={}
        class ReachedAfterCapture(Exception):pass
        class Signer:
            address=nw.EOA
            def sign_transaction(self,tx):captured.update(tx);raise ReachedAfterCapture()
        c.signer_factory=lambda:Signer()
        with patch.object(es.SmokeBundle,'verify',return_value={'fixture_only':True}):
            with self.assertRaises(ReachedAfterCapture):c.run(mode='live',out=self.d)
        proofs=list(self.d.glob('pre-sign-proof-*.json'));self.assertEqual(len(proofs),1)
        proof=json.loads(proofs[0].read_text())['current']
        self.assertEqual(proof['prepared_max_fee_per_gas_wei'],3*BF)
        self.assertEqual(captured['maxFeePerGas'],60_000_000)
        self.assertEqual(proof['effective_max_fee_per_gas_wei'],captured['maxFeePerGas'])
        self.assertEqual(proof['gas']['cost_cap_wei'],proof['gas']['gas_limit']*captured['maxFeePerGas'])

    def test_base_fee_above_prepared_max_stops_before_mock_signer(self):
        c,result=self.coordinator(mutation={'base_fee':3*BF+1});called=[]
        c.signer_factory=lambda:called.append(True)
        with self.assertRaisesRegex(es.SmokeBlocked,'LATEST_BASE_FEE_EXCEEDS_FROZEN_MAX_FEE'):
            c._latest_pre_sign(result,enforce=True)
        self.assertEqual(called,[])

    def test_repriced_fee_is_in_signer_transaction_and_proof(self):
        c,result=self.coordinator(mutation={'base_fee':BF//2});captured={}
        class ReachedAfterCapture(Exception):pass
        class Signer:
            address=nw.EOA
            def sign_transaction(self,tx):captured.update(tx);raise ReachedAfterCapture()
        c.signer_factory=lambda:Signer()
        with patch.object(es.SmokeBundle,'verify',return_value={'fixture_only':True}):
            with self.assertRaises(ReachedAfterCapture):c.run(mode='live',out=self.d)
        proofs=list(self.d.glob('pre-sign-proof-*.json'));self.assertEqual(len(proofs),1)
        proof=json.loads(proofs[0].read_text())['current']
        self.assertEqual(captured['maxFeePerGas'],3*(BF//2))
        self.assertEqual(proof['prepared_max_fee_per_gas_wei'],3*BF)
        self.assertEqual(proof['effective_max_fee_per_gas_wei'],captured['maxFeePerGas'])
        self.assertEqual(proof['gas']['cost_cap_wei'],proof['gas']['gas_limit']*captured['maxFeePerGas'])

    def test_proof_write_failure_stops_before_signer_factory(self):
        c,result=self.coordinator();called=[];c.signer_factory=lambda:called.append(True)
        with patch.object(es.SmokeBundle,'verify',return_value={'fixture_only':True}), \
             patch.object(ce,'write_pre_sign_proof',side_effect=OSError('disk full')):
            with self.assertRaises(OSError):c.run(mode='live',out=self.d)
        self.assertEqual(called,[])

    def test_proof_tampering_stops_before_signer_factory(self):
        c,result=self.coordinator();called=[];c.signer_factory=lambda:called.append(True)
        original=ce.write_pre_sign_proof
        def tamper(*args,**kwargs):
            ref=original(*args,**kwargs)
            p=Path(ref['path']);d=json.loads(p.read_text());d['current']['nonce_pending']=319
            p.write_text(json.dumps(d))
            return ref
        with patch.object(es.SmokeBundle,'verify',return_value={'fixture_only':True}), \
             patch.object(ce,'write_pre_sign_proof',side_effect=tamper):
            with self.assertRaisesRegex(es.SmokeBlocked,'PROOF_SHA_CHANGED'):
                c.run(mode='live',out=self.d)
        self.assertEqual(called,[])

    def test_wei_identity_confirmation_constants_unchanged(self):
        self.assertEqual(nw.CHAIN_ID,4663)
        self.assertEqual(nw.EOA.lower(),'0xb9848821eeffeec00f0ca06ec3155f6f2b9fa91a')
        self.assertEqual((nw.CREATE_CAP,nw.SMOKE_CAP,nw.DAY_CAP,nw.ENVELOPE_CAP,nw.NATIVE_FLOOR),
                         (300_000_000_000_000,30_000_000_000_000,1_000_000_000_000_000,
                          2_000_000_000_000_000,400_000_000_000_000))
        text=Path(ce.__file__).read_text()
        self.assertIn('null_deadline=start+15',text);self.assertIn('sleeper(.3)',text);self.assertIn('receipt_block+15',text)

    def test_create_fee_application_and_success_settlement_have_no_undefined_balance(self):
        decision={'pass':True,'original_max_fee_per_gas_wei':60_420_000,
                  'effective_max_fee_per_gas_wei':60_120_000,'base_fee_wei':20_040_000,
                  'effective_cost_wei':60_120_000*100}
        tx=ce.apply_pre_sign_fee({'gas':100,'maxFeePerGas':60_420_000},decision)
        self.assertEqual(tx['maxFeePerGas'],60_120_000)
        self.assertEqual(tx['gas']*tx['maxFeePerGas'],decision['effective_cost_wei'])
        ce.verify_settlement_delta(1_000,900,318,319,100)
        with self.assertRaisesRegex(ce.RunBlocked,'ACTUAL_BALANCE_OR_NONCE_DELTA_MISMATCH'):
            ce.verify_settlement_delta(1_000,900,318,319,99)
        source=Path(ce.__file__).read_text()
        self.assertIn("verify_settlement_delta(fresh['balance_wei'],after_balance,latest,after_nonce,fee)",source)
        self.assertNotRegex(source,r'\bbal\b')

if __name__=='__main__':unittest.main(verbosity=2)
