import json
import os
import sys
import tempfile
import unittest
import contextlib
import io
import subprocess
import time
from unittest.mock import patch
from pathlib import Path

import early_smoke as es
import native_wei as nw
import create_entrypoint as ce

ROOT = Path(__file__).resolve().parents[1]
TEST_ROOT = ROOT / 'test-artifacts'
TEST_ROOT.mkdir(exist_ok=True)
AUTH = ROOT / 'RH-LIVE-STANDING-USER-AUTH-DRAFT-R2-20261014.md'
RUNTIME = (ROOT / 'runtime.bin').read_bytes()
CONTRACT = '0x1111111111111111111111111111111111111111'
HASH = '0x' + 'ab' * 32
TXHASH = '0x' + 'cd' * 32
N = 100
BF = 20_000_000
EGP = 60_000_000
GAS_USED = 32767
FEE = GAS_USED * EGP


def write_gas_plan(d, calldata, upper=None):
    upper = upper or 120000
    evidence=ROOT/'gas-interpretation-evidence.json'
    rules={'trace_gas_relation_to_intrinsic':'includes_intrinsic',
           'relation_evidence_sha256':es.hash_file(evidence), 'all_in_upper_gas_units':120000,
           'gas_limit_formula':'ceil(all_in_upper_gas_units*13/10)',
           'max_fee_formula':'3*base_fee_wei','smoke_cap_wei':es.MAX_SMOKE,
           'create_cap_wei':nw.CREATE_CAP,'day_cap_wei':nw.DAY_CAP,
           'envelope_cap_wei':nw.ENVELOPE_CAP,'native_floor_wei':nw.NATIVE_FLOOR}
    static={'candidate_source_sha256':{n:es.hash_file(ROOT/n) for n in ('early_smoke.py','create_entrypoint.py')},
            'calldata_template_sha256':es.calldata_template_sha(),'gas_rules_sha256':es.canonical_sha(rules),
            'runtime_sha256':nw.RUNTIME_SHA,'gas_rules':rules}
    review=d/'gas-review.json';review.write_text(json.dumps({**static,'verdict':'MOCK_ACCEPT','unit_test_only':True}))
    plan={'schema':'rh-early-smoke-gas-plan/v1',**static,
          'gas_bound_review_path':review.name,'gas_bound_review_sha256':es.hash_file(review)}
    return plan

def commit_review(d, payload):
    stem=''.join(c if c.isalnum() else '-' for c in str(payload.get('reviewer_uuid','review')))
    output=d/f'executor-{stem}.stdout';output.write_text('original offline fixture executor output\n')
    payload.update(author_uuid=es.AUTHOR,executor_pid=999999999,
                   executor_output_path=output.name,executor_output_sha256=es.hash_file(output))
    dispatch=d/f'dispatch-{stem}.json';dispatch.write_text(json.dumps({k:payload[k] for k in
        ('executor_pid','author_uuid','reviewer_uuid','executor_output_path','executor_output_sha256')}))
    payload.update(executor_dispatch_path=dispatch.name,executor_dispatch_sha256=es.hash_file(dispatch))
    art=d/f'high-review-{stem}.json';art.write_text(json.dumps(payload))
    def git(*args):
        return subprocess.run(['git','-C',str(d),*args],check=True,stdout=subprocess.PIPE,stderr=subprocess.PIPE).stdout.decode().strip()
    git('init');git('add',art.name)
    git('-c','user.name=Offline Test','-c','user.email=offline@example.invalid','commit','--no-gpg-sign','-m','test: committed qualification')
    return art,{'art_git_commit':git('rev-parse','HEAD'),'art_review_path':art.name}

class FakeRpc:
    def __init__(self, mutation=None):
        self.mutation = mutation or {}
        self.receipts = 0
        self.calls = 0
        self.simulation_params=[]
        self.nonce = 318
        self.balance = 2_000_000_000_000_000_000
    def receipt_scope(self, limit=60): return self
    def expected_error(self, method, params, reason):
        if self.mutation.get('estimate_reason', reason) != reason:
            raise es.SmokeBlocked('EXPECTED_ESTIMATE_REASON_MISMATCH')
        return {'message':'execution reverted: '+reason,'code':3}
    def call(self, method, params):
        self.calls += 1
        if method == 'eth_chainId': return hex(nw.CHAIN_ID)
        if method == 'eth_syncing': return self.mutation.get('syncing',False)
        if method == 'eth_getBlockByNumber':
            if params[0] == 'latest': return {'number':hex(N),'hash':HASH,'baseFeePerGas':hex(BF),'timestamp':hex(self.mutation.get('timestamp',1792013700))}
            return {'number':hex(N),'hash':HASH,'baseFeePerGas':hex(BF),'timestamp':hex(self.mutation.get('timestamp',1792013700))}
        if method == 'eth_blockNumber': return hex(N + 15)
        if method == 'eth_getTransactionCount': return hex(self.nonce)
        if method == 'eth_getBalance': return hex(self.balance)
        if method == 'eth_getCode': return '0x' + RUNTIME.hex()
        if method == 'eth_getStorageAt': return hex(1 if params[1] == '0x2' else 0)
        if method == 'eth_call':
            tx, block = params
            data = tx.get('data','')
            sig = data[:10]
            if tx.get('to','').lower() == CONTRACT.lower():
                if sig == '0x8da5cb5b': return '0x' + '0'*24 + nw.EOA[2:].lower()
                if sig == '0xe30c3978': return '0x' + '0'*64
                if sig == '0xdc4c90d3': return '0x' + '0'*24 + ce.PM[2:].lower()
            if tx.get('to','').lower() == es.NODE_INTERFACE.lower():
                return '0x' + (1000).to_bytes(32,'big').hex() + BF.to_bytes(32,'big').hex() + (1).to_bytes(32,'big').hex()
            return '0x' + (777).to_bytes(32,'big').hex()
        if method == 'eth_estimateGas':
            raise es.RpcError(method, {'message':'execution reverted: BAD_LEG_COUNT'})
        if method == 'eth_simulateV1':
            self.simulation_params.append(params)
            call=params[0]['blockStateCalls'][0]['calls'][0];self.calldata=call.get('data',getattr(self,'calldata',None))
            reason=self.mutation.get('simulation_reason','BAD_LEG_COUNT')
            logs=self.mutation.get('simulation_logs',[])
            return [{'calls':[{'status':'0x0','logs':logs,'gasUsed':hex(GAS_USED),'error':{'code':3,'message':'execution reverted: '+reason}}]}]
        if method == 'eth_getTransactionReceipt':
            self.receipts += 1
            if self.receipts == 1: return None
            self.nonce = 319; self.balance -= FEE
            return {'transactionHash':TXHASH,'status':'0x0','blockNumber':hex(N),'blockHash':HASH,'gasUsed':hex(GAS_USED),'effectiveGasPrice':hex(EGP),'logs':[]}
        if method == 'eth_getTransactionByHash':
            return {'hash':TXHASH,'blockHash':HASH,'from':nw.EOA,'to':CONTRACT,'value':'0x0','nonce':hex(318),'input':self.calldata}
        raise AssertionError('unexpected RPC method '+method)

class Qual:
    def check(self): return {'state':'ACCEPT','unit_test_only':True}

class FakeLock:
    held = True
    test_only = True
    def __enter__(self): return self
    def __exit__(self,*args): self.held=False

class FakeSigner:
    address=nw.EOA
    def sign_transaction(self,tx): return b'unit-mock-signed-payload'

class EarlySmokeTests(unittest.TestCase):
    def fresh_dir(self):
        p=Path(tempfile.mkdtemp(prefix='rh-early-smoke-test-',dir=TEST_ROOT))
        return p
    def test_calldata_is_exact_empty_leg_case(self):
        cd=es.encode_smoke_calldata(timestamp=1792000000,block_number=N)
        d=es.decode_smoke_calldata(cd)
        self.assertEqual((d['legs'],d['amount_in'],d['min_profit']),(0,1,20_000_000_000_000))
        self.assertEqual(cd[:10],es.EXEC_SELECTOR)
    def test_selector_and_intrinsic_are_numeric(self):
        self.assertEqual(es.selector(es.EXEC_SIGNATURE),es.EXEC_SELECTOR)
        self.assertGreater(es.intrinsic_gas('0x0001'),21_000)
    def test_node_interface_selector_encoding_and_uint64_decode(self):
        cd='0x123456';encoded=es.encode_node_interface(CONTRACT,cd);body=bytes.fromhex(encoded[10:])
        self.assertEqual(encoded[:10],'0x77d488a2')
        self.assertEqual(body[12:32],bytes.fromhex(CONTRACT[2:]))
        self.assertEqual(body[32:64],bytes(32));self.assertEqual(int.from_bytes(body[64:96],'big'),96)
        self.assertEqual(int.from_bytes(body[96:128],'big'),3);self.assertEqual(body[128:131],bytes.fromhex('123456'))
        self.assertEqual(es.decode_ni('0x'+(5).to_bytes(32,'big').hex()+(7).to_bytes(32,'big').hex()+(9).to_bytes(32,'big').hex())['l1_gas_units'],5)
        with self.assertRaisesRegex(es.SmokeBlocked,'UPPER_BITS'):
            es.decode_ni('0x'+(2**64).to_bytes(32,'big').hex()+(7).to_bytes(32,'big').hex()+(9).to_bytes(32,'big').hex())
        with self.assertRaisesRegex(es.SmokeBlocked,'RETURN_SHAPE'):
            es.decode_ni('0x'+'00'*95)
    def test_node_interface_selector_and_arguments_are_bound(self):
        with patch('early_smoke.selector',return_value='0x00000000'):
            with self.assertRaisesRegex(es.SmokeBlocked,'SELECTOR_EVIDENCE'):
                es.encode_node_interface(CONTRACT,'0x1234')
        with self.assertRaisesRegex(es.SmokeBlocked,'TO_INVALID'):
            es.encode_node_interface('0x'+'11'*19,'0x1234')
    def test_read_rpc_has_no_spacing_or_shared_request_cap(self):
        d=self.fresh_dir();out=d/'rpc';out.mkdir();sleeps=[]
        def post(url,body,headers):
            self.assertEqual(url,ce.RPC_URL);self.assertEqual(headers.get('User-Agent'),'rh-early-smoke-r2/1.0')
            req=json.loads(body);return 200,json.dumps({'jsonrpc':'2.0','id':req['id'],'result':'0x1'}).encode()
        rpc=es.ReadRpc(out,post=post)
        with patch('early_smoke.time.sleep',side_effect=lambda n:sleeps.append(n)):
            for _ in range(50): rpc.call('eth_chainId',[])
        self.assertEqual(rpc.calls,50);self.assertEqual(sleeps,[])
    def test_receipt_scope_shares_observation_count_without_enforcing_a_cap(self):
        d=self.fresh_dir();out=d/'rpc';out.mkdir()
        def post(url,body,headers):
            req=json.loads(body);return 200,json.dumps({'jsonrpc':'2.0','id':req['id'],'result':'0x1'}).encode()
        rpc=es.ReadRpc(out,post=post);child=rpc.receipt_scope(limit=1)
        for _ in range(50):child.call('eth_chainId',[])
        self.assertEqual(rpc.calls,50)

    def test_socket_guard_blocks_network_connect(self):
        env={'PYTHONPATH':str(ROOT/'network-guard')}
        run=subprocess.run([sys.executable,'-c',"import socket; socket.create_connection(('172.31.20.134',8547), timeout=0.1)"],
                           env=env,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
        self.assertNotEqual(run.returncode,0)
        self.assertIn('WORKER_SOCKET_BLOCKED_NO_NETWORK',run.stderr)
    def test_author_qualification_missing_is_blocked(self):
        q=es.SmokeQualification(None,{},trusted_root_sha256=None)
        self.assertEqual(q.check()['state'],'BLOCKED')
    def test_cli_missing_qualification_is_explicit_block_not_path_exception(self):
        d=self.fresh_dir();gas=d/'gas';assets=d/'assets';dep=d/'dep';cross=d/'cross'
        for p in (gas,assets,dep,cross):p.write_text('{}')
        out=io.StringIO();argv=['--mode','readonly','--out',str(d/'out'),'--gas-plan',str(gas),'--asset-plan',str(assets),'--deployment-evidence',str(dep),'--cross-sender-ledger',str(cross),'--ledger',str(d/'ledger.jsonl'),'--lock',str(d/'wallet.lock')]
        with contextlib.redirect_stdout(out):status=es.main(argv)
        self.assertEqual(status,2);self.assertIn('BLOCKED_QUALIFICATION:QUALIFICATION_MANIFEST_MISSING',out.getvalue());self.assertNotIn('FileNotFoundError',out.getvalue())
    def test_cli_mock_qualified_readonly_uses_entrypoint_and_exits_zero(self):
        d=self.fresh_dir();outdir=d/'cli-out';now=lambda:'2026-10-14T21:35:00Z'
        cd=es.encode_smoke_calldata(timestamp=1792000000,block_number=N);rpc=FakeRpc({'timestamp':int(time.time())});rpc.calldata=cd
        ni_units=1000;allin=GAS_USED+ni_units;gl=(120000*13+9)//10;cap=gl*3*BF
        gas=write_gas_plan(d,cd)
        gp=d/'gas.json';gp.write_text(json.dumps(gas));ap=d/'assets.json';ap.write_text(json.dumps({'schema':'rh-early-smoke-asset-probes/v1','complete':True,'tokens':[es.WETH],'allowances':[{'token':es.WETH,'spender':es.MORPHO}],'debts':[]}))
        dep=d/'deployment.json';dep.write_text(json.dumps({'contract_address':CONTRACT,'chain_id':nw.CHAIN_ID,'deployer':nw.EOA,'runtime_sha256':nw.RUNTIME_SHA,'owner':nw.EOA,'pool_manager':ce.PM,'pending_owner':'0x'+'0'*40,'paused':False,'locked':1,'receipt_canonical_15':True}))
        cs=d/'cross-source.json';cs.write_text(json.dumps({'fixture':'mock-only','provenance_class':'sender_fresh_rpc','logical_rpc_count':0}))
        cross=d/'cross.json';cross.write_text(json.dumps({'schema':'rh-cross-sender-ledger-reconcile/v1','chain_id':nw.CHAIN_ID,'deployer':nw.EOA,'block_number':N,'block_hash':HASH,'nonce_latest':318,'nonce_pending':318,'open_intents':0,'unknown_unresolved':0,'uncovered_nonces':0,'verdict':'RECONCILED','source_files':[{'path':'cross-source.json','sha256':es.hash_file(cs),'source_class':'sender_fresh_rpc','logical_rpc_count':0}]}))
        root=ROOT;bundle=es.SmokeBundle(root).verify();binding={'stage':'smoke','smoke_entry_sha256':bundle['entry_sha256'],'smoke_module_sha256':bundle['early_bundle_sha256'],'create_entry_sha256':bundle['files']['create_entrypoint.py'],'create_native_sha256':bundle['files']['native_wei.py'],'create_sender_sha256':bundle['files']['r2_sender.py'],'runtime_config_sha256':bundle['runtime_config_sha256'],'runtime_sha256':nw.RUNTIME_SHA,'source_sha256':nw.SOURCE_SHA,'initcode_sha256':nw.INITCODE_SHA,'stage_manifest_sha256':es.hash_file(root/es.SOURCE_MANIFEST),'smoke_config_sha256':bundle['smoke_config_sha256'],'calldata_template_sha256':es.calldata_template_sha(),'cross_sender_rules_sha256':es.cross_sender_rules_sha(),'gas_plan_sha256':es.hash_file(gp),'asset_plan_sha256':es.hash_file(ap),'deployment_evidence_sha256':es.hash_file(dep),'candidate_manifest_sha256':es.hash_file(root/es.SOURCE_MANIFEST)}
        trust=root/'REVIEW-T1-RH-STANDING-R2-20261014T1935Z.md';reviewer='87654321-1111-4111-8111-111111111111'
        art,provenance=commit_review(d,{'verdict':'ACCEPT','reviewer_uuid':reviewer,**binding})
        second_art,second_prov=commit_review(d,{'verdict':'ACCEPT','reviewer_uuid':'level1-offline-distinct',**binding})
        q=d/'qualification.json';q.write_text(json.dumps({'stage':'smoke',**binding,'trusted_root_path':trust.name,'trusted_root_sha256':es.hash_file(trust),'artifacts':[{'role':'independent_review','path':art.name,'sha256':es.hash_file(art),'reviewer_uuid':reviewer,'verdict':'ACCEPT',**binding,**provenance},{'role':'level1_review','path':second_art.name,'sha256':es.hash_file(second_art),'reviewer_uuid':'level1-offline-distinct','verdict':'ACCEPT',**binding,**second_prov}]}))
        argv=['--mode','readonly','--out',str(outdir),'--gas-plan',str(gp),'--asset-plan',str(ap),'--deployment-evidence',str(dep),'--cross-sender-ledger',str(cross),'--qualification',str(q),'--ledger',str(d/'readonly-ledger.jsonl'),'--lock',str(d/'readonly-wallet.lock')]
        printed=io.StringIO()
        with patch.object(ce,'REVIEW_REPOSITORY',d), contextlib.redirect_stdout(printed):status=es.main(argv,_test_rpc_factory=lambda _out:rpc,_test_stop_factory=lambda:ce.StopUnion(paths=(d/'absent-stop',)),_test_bootstrap=nw.BootstrapProof.mock_for_tests(),_test_ledger_path=d/'ledger.jsonl',_test_mock_live=True)
        self.assertEqual(status,0,printed.getvalue());self.assertIn('READY_FOR_REVIEW',printed.getvalue());self.assertFalse((outdir/'submit-audit.jsonl').exists())
        result=json.loads((outdir/'readonly-result.json').read_text());self.assertGreater(result['rpc_count'],0);self.assertFalse(result['signer_factory_called']);self.assertFalse(result['key_read']);self.assertFalse(result['sign']);self.assertFalse(result['send']);self.assertFalse(result['production_lock_touched'])
    def test_cli_requires_explicit_isolated_paths_for_readonly_and_production_paths_for_live(self):
        d=self.fresh_dir();base=['--out',str(d/'out'),'--gas-plan',str(d/'g'),'--asset-plan',str(d/'a'),'--deployment-evidence',str(d/'d'),'--cross-sender-ledger',str(d/'c')]
        for name in ('g','a','d','c'):(d/name).write_text('{}')
        stdout=io.StringIO();argv=['--mode','readonly',*base,'--ledger',str(es.PRODUCTION_LEDGER),'--lock',str(d/'tmp.lock')]
        with contextlib.redirect_stdout(stdout):status=es.main(argv)
        self.assertEqual(status,2);self.assertIn('READONLY_PRODUCTION_PATH_FORBIDDEN',stdout.getvalue())
        stdout=io.StringIO();argv=['--mode','live','--enable-live',*base,'--qualification',str(d/'q'),'--authorization',str(d/'auth'),'--key-file',str(d/'key'),'--ledger',str(d/'tmp-ledger'),'--lock',str(d/'tmp-lock')]
        with contextlib.redirect_stdout(stdout):status=es.main(argv)
        self.assertEqual(status,2);self.assertIn('LIVE_LEDGER_OR_LOCK_PATH_MISMATCH',stdout.getvalue());self.assertFalse((d/'out').exists())
    def test_author_uuid_cannot_create_review_acceptance(self):
        d=self.fresh_dir();review=d/'review.json';review.write_text(json.dumps({'verdict':'ACCEPT','reviewer_uuid':es.AUTHOR,'signature_verified':True}))
        manifest=d/'manifest.json';manifest.write_text(json.dumps({'stage':'smoke','artifacts':[{'path':'review.json','sha256':es.hash_file(review),'role':'independent_review','reviewer_uuid':es.AUTHOR,'verdict':'ACCEPT'}]}))
        q=es.SmokeQualification(manifest,{},trusted_root_sha256='0'*64)
        self.assertEqual(q.check()['state'],'BLOCKED')
        self.assertTrue(any('REVIEWER_INVALID' in r for r in q.check()['reasons']))
    def test_smoke_qualification_requires_both_distinct_review_roles(self):
        d=self.fresh_dir();review=d/'review.json';review.write_text(json.dumps({'verdict':'ACCEPT','reviewer_uuid':'external-reviewer'}))
        art={'path':review.name,'sha256':es.hash_file(review),'reviewer_uuid':'external-reviewer','verdict':'ACCEPT'}
        one=d/'one-role.json';one.write_text(json.dumps({'stage':'smoke','artifacts':[{'role':'independent_review',**art}]}))
        got=es.SmokeQualification(one,{},trusted_root_sha256='0'*64).check()
        self.assertIn('QUALIFICATION_ROLE_MISSING:level1_review',got['reasons'])
        both=d/'same-reviewer.json';both.write_text(json.dumps({'stage':'smoke','artifacts':[{'role':'independent_review',**art},{'role':'level1_review',**art}]}))
        got=es.SmokeQualification(both,{},trusted_root_sha256='0'*64).check()
        self.assertIn('QUALIFICATION_REVIEWERS_NOT_DISTINCT',got['reasons'])
    def test_stop_union_detects_any_present_sentinel(self):
        d=self.fresh_dir();stopfile=d/'stop';stopfile.write_text('stop')
        self.assertEqual(ce.StopUnion(paths=(d/'absent',stopfile)).inspect()['state'],'STOP')
        self.assertEqual(ce.StopUnion(paths=(d/'absent',)).inspect()['state'],'CLEAR')
    def test_cross_sender_new_nonce_is_blocked(self):
        d=self.fresh_dir();p=d/'cross.json';p.write_text(json.dumps({'schema':'rh-cross-sender-ledger-reconcile/v1','chain_id':nw.CHAIN_ID,'deployer':nw.EOA,'block_number':N,'block_hash':HASH,'nonce_latest':319,'nonce_pending':319,'open_intents':0,'unknown_unresolved':0,'uncovered_nonces':0,'verdict':'RECONCILED','source_files':[{'sha256':'x'}]}))
        with self.assertRaisesRegex(es.SmokeBlocked,'CURRENT_NONCE'): es.CrossSenderLedger(p).verify(block_number=N,block_hash=HASH,nonce=318,nonce_pending=319)
    def test_family_archive_is_separate_and_sender_fresh_cannot_be_relabelled(self):
        d=self.fresh_dir();src=d/'archive.json';src.write_text(json.dumps({'provenance_class':'family_archive','archive_id':'fam-1'}))
        ledger=d/'ledger.json';ledger.write_text(json.dumps({'schema':'rh-cross-sender-ledger-reconcile/v1','chain_id':nw.CHAIN_ID,'deployer':nw.EOA,'block_number':N,'block_hash':HASH,'nonce_latest':318,'nonce_pending':318,'open_intents':0,'unknown_unresolved':0,'uncovered_nonces':0,'verdict':'RECONCILED','source_files':[{'path':'archive.json','sha256':es.hash_file(src),'source_class':'family_archive','archive_id':'fam-1','sender_budget_count':0}]}))
        result=es.CrossSenderLedger(ledger).verify(block_number=N,block_hash=HASH,nonce=318,nonce_pending=318);self.assertEqual((result['sender_rpc_count'],result['family_archive_source_count']),(0,1))
        src.write_text(json.dumps({'provenance_class':'sender_fresh_rpc','logical_rpc_count':1}));entry=json.loads(ledger.read_text())['source_files'][0];entry['sha256']=es.hash_file(src);ledger.write_text(json.dumps({'schema':'rh-cross-sender-ledger-reconcile/v1','chain_id':nw.CHAIN_ID,'deployer':nw.EOA,'block_number':N,'block_hash':HASH,'nonce_latest':318,'nonce_pending':318,'open_intents':0,'unknown_unresolved':0,'uncovered_nonces':0,'verdict':'RECONCILED','source_files':[entry]}))
        with self.assertRaisesRegex(es.SmokeBlocked,'PROVENANCE_MISMATCH'):es.CrossSenderLedger(ledger).verify(block_number=N,block_hash=HASH,nonce=318,nonce_pending=318)

    def test_cross_sender_proof_refreshes_dynamic_head_nonce_without_pinning_result_sha(self):
        d=self.fresh_dir();src=d/'source.json';src.write_text(json.dumps({'provenance_class':'sender_fresh_rpc','logical_rpc_count':1}))
        p=d/'cross.json';p.write_text(json.dumps({'schema':'rh-cross-sender-ledger-reconcile/v1','chain_id':nw.CHAIN_ID,'deployer':nw.EOA,'block_number':N,'block_hash':HASH,'nonce_latest':318,'nonce_pending':318,'open_intents':0,'unknown_unresolved':0,'uncovered_nonces':0,'verdict':'RECONCILED','source_files':[{'path':src.name,'sha256':es.hash_file(src),'source_class':'sender_fresh_rpc','logical_rpc_count':1}]}))
        proof=es.CrossSenderLedger(p).verify(block_number=N+5,block_hash='0x'+'cd'*32,nonce=318,nonce_pending=318)
        self.assertEqual((proof['block_number'],proof['block_hash'],proof['nonce_latest'],proof['nonce_pending']),(N+5,'0x'+'cd'*32,318,318))
        self.assertEqual(proof['sender_rpc_count'],1);self.assertEqual(proof['input_sha256'],es.hash_file(p))

    def test_cross_sender_valid_fresh_rpc_count_above_old_limit_is_observed_not_rejected(self):
        d=self.fresh_dir();count=47
        src=d/'source.json';src.write_text(json.dumps({'provenance_class':'sender_fresh_rpc','logical_rpc_count':count,'fixture':'synthetic-count-only'}))
        p=d/'cross.json';p.write_text(json.dumps({'schema':'rh-cross-sender-ledger-reconcile/v1','chain_id':nw.CHAIN_ID,'deployer':nw.EOA,'block_number':N,'block_hash':HASH,'nonce_latest':318,'nonce_pending':318,'open_intents':0,'unknown_unresolved':0,'uncovered_nonces':0,'verdict':'RECONCILED','source_files':[{'path':src.name,'sha256':es.hash_file(src),'source_class':'sender_fresh_rpc','logical_rpc_count':count}]}))
        proof=es.CrossSenderLedger(p).verify(block_number=N,block_hash=HASH,nonce=318,nonce_pending=318)
        self.assertEqual(proof['sender_rpc_count'],47)
        self.assertEqual(proof['sources'],[{'path':'source.json','sha256':es.hash_file(src)}])
        self.assertEqual(proof['state'],'RECONCILED')
    def test_source_binding_detects_modified_copy(self):
        d=self.fresh_dir()
        for src in ROOT.iterdir():
            if src.is_file() and src.name in ('early_smoke.py','early_smoke_entry.py','early-smoke-config.json','create_entrypoint.py','native_wei.py','native_ledger_rebuild.py','r2_sender.py','head_gate.py','runtime-config.json','ArbExecutorV3.sol','runtime.bin','initcode.bin','storage-layout.json','node-interface-abi-evidence.json','REVIEW-T1-RH-STANDING-R2-20261014T1935Z.md'):
                (d/src.name).write_bytes(src.read_bytes())
        (d/'SOURCE-MANIFEST-T036-FINAL.json').write_text('{}')
        (d/'create_entrypoint.py').write_bytes((d/'create_entrypoint.py').read_bytes()+b'\n')
        with self.assertRaises(es.SmokeBlocked): es.SmokeBundle(d).verify()
    def test_full_mock_early_revert_lifecycle_completes_with_verified_node_interface_abi(self):
        d=self.fresh_dir(); (d/'rpc').mkdir(); (d/'out').mkdir()
        now=lambda:'2026-10-14T21:35:00Z'
        proof=nw.BootstrapProof.mock_for_tests()
        rpc=FakeRpc()
        cd=es.encode_smoke_calldata(timestamp=1792000000,block_number=N);rpc.calldata=cd
        ni={'l1_gas_units':1000,'base_fee':BF,'l1_base_fee_estimate':1,'abi_verified':True,
            'selector':'0x77d488a2','abi_source_sha256':'f42de11ff893d17ed7e490094f4d21730f9720a93dbb6e190de35a7e9481d752',
            'return_bytes':96,'return_types':['uint64','uint256','uint256']}
        simulation={'reason':'BAD_LEG_COUNT','status':0,'logs':[],'gas_used':GAS_USED}
        allin=GAS_USED+1000; gl=(120000*13+9)//10; cap=gl*3*BF
        gas=write_gas_plan(d,cd)
        gp=d/'gas.json';gp.write_text(json.dumps(gas));ap=d/'assets.json';ap.write_text(json.dumps({'schema':'rh-early-smoke-asset-probes/v1','complete':True,'tokens':[es.WETH],'allowances':[{'token':es.WETH,'spender':es.MORPHO}],'debts':[]}))
        dep=d/'deployment.json';dep.write_text(json.dumps({'contract_address':CONTRACT,'chain_id':nw.CHAIN_ID,'deployer':nw.EOA,'runtime_sha256':nw.RUNTIME_SHA,'owner':nw.EOA,'pool_manager':ce.PM,'pending_owner':'0x'+'0'*40,'paused':False,'locked':1,'receipt_canonical_15':True}))
        cross_source=d/'cross-source.json';cross_source.write_text(json.dumps({'fixture':'mock-only','provenance_class':'sender_fresh_rpc','logical_rpc_count':0}))
        cross=d/'cross.json';cross.write_text(json.dumps({'schema':'rh-cross-sender-ledger-reconcile/v1','chain_id':nw.CHAIN_ID,'deployer':nw.EOA,'block_number':N,'block_hash':HASH,'nonce_latest':318,'nonce_pending':318,'open_intents':0,'unknown_unresolved':0,'uncovered_nonces':0,'verdict':'RECONCILED','source_files':[{'path':'cross-source.json','sha256':es.hash_file(cross_source),'source_class':'sender_fresh_rpc','logical_rpc_count':0}]}))
        stop=ce.StopUnion(paths=(d/'absent-stop',)); ledger=nw.NativeWeiLedger(d/'ledger.jsonl')
        posts=[]
        def post(url,body,headers):
            posts.append((url,headers.get('User-Agent')))
            self.assertEqual(url,rs_url())
            return 200,json.dumps({'jsonrpc':'2.0','id':1,'result':TXHASH}).encode()
        submit=ce.AuditedOfficialSubmit(d/'submit-audit.jsonl',post=post)
        factory=[]
        def make_signer(): factory.append(True);return FakeSigner()
        class TestCoordinator(es.EarlySmokeCoordinator):
            def _prepare(self,*,locked):
                result=super()._prepare(locked=locked)
                return result
        c=TestCoordinator(root=ROOT,rpc=rpc,gas_plan=gp,asset_plan=ap,deployment_path=dep,cross_sender_ledger=cross,qualification=Qual(),create_qualification=Qual(),auth_path=AUTH,ledger=ledger,bootstrap=proof,lock_path=d/'wallet.lock',signer_factory=make_signer,submit=submit,stop=stop,now=now,lock_factory=lambda:FakeLock(),mock_live=True)
        result=c.run(mode='mock-live',out=d/'out')
        self.assertEqual(result['status'],'MOCK_EXPECTED_REVERT_SETTLED')
        self.assertEqual((len(factory),len(posts)),(1,1))
        self.assertEqual(result['node_interface']['l1_gas_units'],1000)
        self.assertEqual(result['gas']['all_in_gas_units'],allin)
        self.assertEqual(result['actual_fee_wei'],FEE)
        self.assertEqual(result['native_balance_wei']-rpc.balance,FEE)
        self.assertEqual(rpc.simulation_params[-1][1],hex(N))
        self.assertEqual(rpc.simulation_params[-1][0]['blockStateCalls'][0]['calls'][0]['data'],result['calldata'])
        self.assertTrue((d/'ledger.jsonl').is_file())
        for field,value in [('calldata_template_sha256','0'*64),('runtime_sha256','0'*64),
                            ('gas_rules',{**gas['gas_rules'],'smoke_cap_wei':es.MAX_SMOKE+1})]:
            bad={**gas,field:value};gp.write_text(json.dumps(bad));called=[]
            badcoord=es.EarlySmokeCoordinator(root=ROOT,rpc=FakeRpc(),gas_plan=gp,asset_plan=ap,deployment_path=dep,cross_sender_ledger=cross,qualification=Qual(),auth_path=AUTH,ledger=nw.NativeWeiLedger(d/f'ledger-{field}.jsonl'),bootstrap=proof,lock_path=d/'wallet.lock',signer_factory=lambda:called.append(True),submit=submit,stop=stop,now=now,lock_factory=lambda:FakeLock(),mock_live=True)
            with self.assertRaisesRegex(es.SmokeBlocked,'DATA_GATES_BLOCKED'):badcoord.run(mode='mock-live',out=d/'out')
            self.assertEqual(called,[])

    def test_prepare_stops_on_syncing_node_or_execution_head_over_30s(self):
        d=self.fresh_dir();cd=es.encode_smoke_calldata(timestamp=1792013700,block_number=N)
        gp=d/'gas.json';gp.write_text(json.dumps(write_gas_plan(d,cd)))
        ap=d/'assets.json';ap.write_text(json.dumps({'schema':'rh-early-smoke-asset-probes/v1','complete':True,'tokens':[es.WETH],'allowances':[{'token':es.WETH,'spender':es.MORPHO}],'debts':[]}))
        dep=d/'deployment.json';dep.write_text(json.dumps({'contract_address':CONTRACT,'chain_id':nw.CHAIN_ID,'deployer':nw.EOA,'runtime_sha256':nw.RUNTIME_SHA,'owner':nw.EOA,'pool_manager':ce.PM,'pending_owner':'0x'+'0'*40,'paused':False,'locked':1,'receipt_canonical_15':True}))
        source=d/'cross-source.json';source.write_text(json.dumps({'provenance_class':'sender_fresh_rpc','logical_rpc_count':0}))
        cross=d/'cross.json';cross.write_text(json.dumps({'schema':'rh-cross-sender-ledger-reconcile/v1','chain_id':nw.CHAIN_ID,'deployer':nw.EOA,'open_intents':0,'unknown_unresolved':0,'uncovered_nonces':0,'verdict':'RECONCILED','source_files':[{'path':source.name,'sha256':es.hash_file(source),'source_class':'sender_fresh_rpc','logical_rpc_count':0}]}))
        for mutation,check in [({'syncing':{'startingBlock':'0x1'}},'sync_clear'),({'timestamp':1792013669},'execution_head_age_le_30s')]:
            with self.subTest(check=check),patch.object(es.SmokeBundle,'verify',return_value={}):
                rpc=FakeRpc(mutation);c=es.EarlySmokeCoordinator(root=ROOT,rpc=rpc,gas_plan=gp,asset_plan=ap,deployment_path=dep,cross_sender_ledger=cross,qualification=Qual(),auth_path=None,ledger=nw.NativeWeiLedger(d/f'ledger-{check}.jsonl'),bootstrap=nw.BootstrapProof.mock_for_tests(),lock_path=d/f'{check}.lock',signer_factory=None,submit=None,stop=ce.StopUnion(paths=(d/'absent',)),now=lambda:'2026-10-14T21:35:00Z',mock_live=True)
                c.deployment_address=CONTRACT;result=c._prepare(locked=False)
                self.assertFalse(result['data_checks'][check]);self.assertFalse(result['data_pass'])
    def test_missing_deployment_stops_before_factory(self):
        d=self.fresh_dir(); called=[]
        c=es.EarlySmokeCoordinator(root=ROOT,rpc=FakeRpc(),gas_plan=d/'missing',asset_plan=d/'missing-assets',deployment_path=d/'missing-deploy',cross_sender_ledger=d/'missing-cross',qualification=Qual(),create_qualification=Qual(),auth_path=AUTH,ledger=nw.NativeWeiLedger(d/'ledger'),bootstrap=nw.BootstrapProof.mock_for_tests(),lock_path=d/'lock',signer_factory=lambda:called.append(1),submit=None,stop=ce.StopUnion(paths=(d/'absent',)),now=lambda:'2026-10-14T21:35:00Z',mock_live=True)
        with self.assertRaises(es.SmokeBlocked): c.run(mode='mock-live',out=d)
        self.assertEqual(called,[])
    def test_lock_busy_prevents_factory_and_submit(self):
        d=self.fresh_dir(); called=[]
        dep=d/'deployment.json';dep.write_text(json.dumps({'contract_address':CONTRACT,'chain_id':nw.CHAIN_ID,'deployer':nw.EOA,'runtime_sha256':nw.RUNTIME_SHA,'owner':nw.EOA,'pool_manager':ce.PM,'pending_owner':'0x'+'0'*40,'paused':False,'locked':1,'receipt_canonical_15':True}))
        class Busy:
            def __enter__(self): raise nw.GateError('WALLET_LOCK_BUSY')
            def __exit__(self,*a): return False
        c=es.EarlySmokeCoordinator(root=ROOT,rpc=FakeRpc(),gas_plan=d/'g',asset_plan=d/'a',deployment_path=dep,cross_sender_ledger=d/'c',qualification=Qual(),create_qualification=Qual(),auth_path=AUTH,ledger=nw.NativeWeiLedger(d/'l'),bootstrap=nw.BootstrapProof.mock_for_tests(),lock_path=d/'lock',signer_factory=lambda:called.append(1),submit=None,stop=ce.StopUnion(paths=(d/'absent',)),lock_factory=Busy,now=lambda:'2026-10-14T21:35:00Z',mock_live=True)
        with self.assertRaises(nw.GateError): c.run(mode='mock-live',out=d)
        self.assertEqual(called,[])

class T281ZeroL1AndIntrinsicTests(unittest.TestCase):
    def setUp(self):
        self.d=Path(tempfile.mkdtemp(prefix='t281-gas-',dir=TEST_ROOT))
        self.cd=es.encode_smoke_calldata(timestamp=1792000000,block_number=N)
        self.plan=write_gas_plan(self.d,self.cd)
        self.gp=self.d/'gas.json';self.gp.write_text(json.dumps(self.plan))
        self.sim={'reason':'BAD_LEG_COUNT','status':0,'logs':[],'gas_used':32779}
        self.estimate={'reason':'BAD_LEG_COUNT'}
        self.ni={'l1_gas_units':0,'base_fee':21_722_000,'l1_base_fee_estimate':0,
                 'abi_verified':True,'selector':'0x77d488a2',
                 'abi_source_sha256':'f42de11ff893d17ed7e490094f4d21730f9720a93dbb6e190de35a7e9481d752',
                 'return_bytes':96,'return_types':['uint64','uint256','uint256']}

    def evaluate(self,**changes):
        args={'block_number':N,'block_hash':HASH,'timestamp':1792000000,
              'base_fee':21_706_000,'to':CONTRACT,'calldata':self.cd,
              'simulation':self.sim,'ni':self.ni,'estimate_error':self.estimate,
              'allow_mock_review':True}
        args.update(changes)
        return es.GasPlan(self.gp).evaluate(self.plan,**args)

    def test_exact_abi_verified_zero_l1_and_basefee_metadata_are_accepted(self):
        got=self.evaluate()
        self.assertEqual(got['l1_quote_mode'],'verified_explicit_zero')
        self.assertEqual(got['node_interface_base_fee_wei'],21_722_000)
        self.assertEqual(got['base_fee_wei'],21_706_000)
        self.assertEqual(got['all_in_gas_units'],32779)
        self.assertEqual(got['intrinsic_gas'],es.intrinsic_gas(self.cd))
        self.assertEqual(got['gas_limit'],156000)
        self.assertEqual(got['cost_cap_wei'],156000*3*21_706_000)

    def test_real_t266_smoke_capture_and_t269_intrinsic_control_are_hash_bound(self):
        import hashlib
        proof=ROOT/'gas-evidence'/'t266-chain-proofs'
        req=(proof/'rpc-11-eth_simulateV1-request.json').read_bytes()
        resp=(proof/'rpc-11-eth_simulateV1-response.json').read_bytes()
        row=json.loads(req);out=json.loads(resp)
        self.assertEqual(hashlib.sha256(req).hexdigest(),'1730cee935893878efee84d3b243ba01988b6253768560db892358b901abba5c')
        self.assertEqual(hashlib.sha256(resp).hexdigest(),'799e8a2d747bfe94ee00dcd2d3f4f24f8d731841b21b4937a10f95ce9cc5cc15')
        raw=out['result'];sim=es.extract_simulation(raw)
        data=row['params'][0]['blockStateCalls'][0]['calls'][0]['data']
        self.assertEqual(sim,{'reason':'BAD_LEG_COUNT','status':0,'logs':[],'gas_used':32779,'error':raw[0]['calls'][0]['error']})
        self.assertEqual(es.intrinsic_gas(data),22520)
        self.assertEqual(len(bytes.fromhex(data[2:])),260)
        self.assertEqual(sum(x==0 for x in bytes.fromhex(data[2:])),220)
        estimate=json.loads((proof/'rpc-10-eth_estimateGas-response.json').read_text())
        sim_request_tx=row['params'][0]['blockStateCalls'][0]['calls'][0]
        estimate_request=json.loads((proof/'rpc-10-eth_estimateGas-request.json').read_text())
        self.assertEqual(sim_request_tx,estimate_request['params'][0])
        header=json.loads((proof/'rpc-03-eth_getBlockByNumber-response.json').read_text())['result']
        ni_raw=json.loads((proof/'rpc-12-eth_call-response.json').read_text())['result']
        ni=es.decode_ni(ni_raw);ni['abi_verified']=True
        actual=es.GasPlan(self.gp).evaluate(self.plan,block_number=int(header['number'],16),
            block_hash=header['hash'],timestamp=int(header['timestamp'],16),
            base_fee=int(header['baseFeePerGas'],16),to=sim_request_tx['to'],calldata=data,
            simulation=sim,ni=ni,estimate_error={'reason':'BAD_LEG_COUNT','message':estimate['error']['message']},
            allow_mock_review=True)
        self.assertEqual(actual['l1_quote_mode'],'verified_explicit_zero')
        self.assertEqual(actual['all_in_gas_units'],32779)
        self.assertEqual(actual['gas_limit'],156000)
        control=json.loads((ROOT/'gas-evidence'/'t269-root-probes'/'summary.json').read_text())
        original=json.loads((ROOT/'gas-evidence'/'t269-root-probes'/'stdout.json').read_text())
        self.assertEqual(control['eoa_simulated_calls'][0][0]['gasUsed'],'0x5208')
        self.assertEqual(int(control['eoa_simulated_calls'][0][0]['gasUsed'],16),21000)
        self.assertFalse(original['signed']);self.assertFalse(original['sent_transaction'])

    def test_zero_l1_does_not_bypass_fee_range_or_budget(self):
        with self.assertRaisesRegex(es.SmokeBlocked,'CURRENT_MAX_FEE_OUTSIDE'):
            self.evaluate(max_fee_per_gas_override=21_705_999)
        with self.assertRaisesRegex(es.SmokeBlocked,'SMOKE_CAP_EXCEEDED'):
            self.evaluate(base_fee=70_000_000,max_fee_per_gas_override=210_000_000)

    def test_missing_error_negative_bool_and_bad_abi_zero_quotes_fail_closed(self):
        invalid=[{}, {'l1_gas_units':0,'base_fee':21_722_000,'l1_base_fee_estimate':0},
                 {**self.ni,'l1_gas_units':True}, {**self.ni,'l1_gas_units':-1},
                 {**self.ni,'l1_base_fee_estimate':False}, {**self.ni,'l1_base_fee_estimate':1},
                 {**self.ni,'abi_verified':False}, {**self.ni,'selector':'0x00000000'},
                 {**self.ni,'return_bytes':95}, {**self.ni,'return_types':['uint256']},
                 {**self.ni,'base_fee':0}]
        for ni in invalid:
            with self.subTest(ni=ni),self.assertRaises(es.SmokeBlocked):self.evaluate(ni=ni)
        with self.assertRaises(es.SmokeBlocked):self.evaluate(base_fee=0)

    def test_positive_l1_keeps_basefee_equality_requirement(self):
        positive={**self.ni,'l1_gas_units':1,'base_fee':21_706_000,'l1_base_fee_estimate':1}
        got=self.evaluate(ni=positive)
        self.assertEqual(got['l1_quote_mode'],'verified_positive')
        self.assertEqual(got['all_in_gas_units'],32780)
        with self.assertRaisesRegex(es.SmokeBlocked,'NODE_INTERFACE_VALUE_UNKNOWN'):
            self.evaluate(ni={**positive,'l1_base_fee_estimate':-1})
        with self.assertRaisesRegex(es.SmokeBlocked,'NODE_INTERFACE_BASE_FEE_MISMATCH'):
            self.evaluate(ni={**positive,'base_fee':21_722_000})

    def test_intrinsic_is_not_double_counted_and_actual_calldata_is_recomputed(self):
        first=self.evaluate();fresh=es.encode_smoke_calldata(timestamp=1792000300,block_number=300)
        second=self.evaluate(calldata=fresh,block_number=300,timestamp=1792000300)
        self.assertEqual(first['all_in_gas_units'],32779)
        self.assertEqual(first['intrinsic_gas'],es.intrinsic_gas(self.cd))
        self.assertEqual(second['intrinsic_gas'],es.intrinsic_gas(fresh))
        self.assertEqual(second['all_in_gas_units'],32779)

    def test_missing_gas_upper_and_excludes_intrinsic_are_rejected(self):
        bad={**self.plan,'gas_rules':{**self.plan['gas_rules'],'all_in_upper_gas_units':0}}
        bad['gas_rules_sha256']=es.canonical_sha(bad['gas_rules'])
        review=self.d/'bad-upper-review.json';review.write_text(json.dumps({**{k:bad[k] for k in ('candidate_source_sha256','calldata_template_sha256','gas_rules_sha256','runtime_sha256','gas_rules')},'verdict':'MOCK_ACCEPT','unit_test_only':True}))
        bad['gas_bound_review_path']=review.name;bad['gas_bound_review_sha256']=es.hash_file(review)
        badpath=self.d/'bad.json';badpath.write_text(json.dumps(bad))
        with self.assertRaisesRegex(es.SmokeBlocked,'GAS_UPPER_BOUND_INVALID'):
            es.GasPlan(badpath).evaluate(bad,block_number=N,block_hash=HASH,timestamp=1792000000,
                base_fee=21_706_000,to=CONTRACT,calldata=self.cd,simulation=self.sim,ni=self.ni,
                estimate_error=self.estimate,allow_mock_review=True)

        badrules={**self.plan['gas_rules'],'trace_gas_relation_to_intrinsic':'excludes_intrinsic'}
        bad2={**self.plan,'gas_rules':badrules,'gas_rules_sha256':es.canonical_sha(badrules)}
        review=self.d/'bad-review.json';review.write_text(json.dumps({**{k:bad2[k] for k in ('candidate_source_sha256','calldata_template_sha256','gas_rules_sha256','runtime_sha256','gas_rules')},'verdict':'MOCK_ACCEPT','unit_test_only':True}))
        bad2['gas_bound_review_path']=review.name;bad2['gas_bound_review_sha256']=es.hash_file(review)
        with self.assertRaisesRegex(es.SmokeBlocked,'TRACE_INTRINSIC_RELATION_UNKNOWN'):
            es.GasPlan(self.gp).evaluate(bad2,block_number=N,block_hash=HASH,timestamp=1792000000,
                base_fee=21_706_000,to=CONTRACT,calldata=self.cd,simulation=self.sim,ni=self.ni,
                estimate_error=self.estimate,allow_mock_review=True)

def rs_url(): return 'https://rpc.mainnet.chain.robinhood.com'

if __name__=='__main__': unittest.main(verbosity=2)
