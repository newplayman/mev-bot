"""Full argv CLI against 127; synthetic qualification, no key reads or signing."""
from pathlib import Path
import copy,contextlib,io,json,sys,tempfile,threading,time,unittest
from unittest import mock
from dataclasses import replace
import arb_runtime_adapter as rt
import r7_batch as batch
import record_inputs as ri
import frozen_bridge as bridge
import test_t545_two_attempt_serial_sender as serial
import test_t518_native_loader_authority as nf
from eth_utils import to_checksum_address

CANDIDATE=Path(__file__).resolve().parents[2]
ART=CANDIDATE/'src/test-artifacts'
ROOT=CANDIDATE.parent

def write(path,doc):
    path.parent.mkdir(parents=True,exist_ok=True)
    raw=doc if isinstance(doc,bytes) else rt.canonical_json(doc)+b'\n'
    with path.open('xb') as f:f.write(raw)
    return {'path':str(path),'sha256':rt.sha256(raw)}


class Chain(serial.SyntheticChain):
    def __init__(self):
        super().__init__(90000000,90000020)
        self.estimate_gas=50000;self.estimate_delay=0;self.corrupt_result=False;self.estimate_revert=False
    def handle(self,request):
        if request.get('method')=='eth_getCode' and request['params'][0].lower()!=self.contract.lower():
            address=request['params'][0].lower()
            self.requests.append(copy.deepcopy(request))
            return '0x'+getattr(self,'scope_codes',{}).get(address,b'').hex()
        if request.get('method')=='eth_estimateGas':
            self.requests.append(copy.deepcopy(request))
            shape=request['params'][0]
            plan=rt.ac.decode_arb_calldata(shape['data'])
            assert shape['from']==self.owner and shape['to']==self.contract and shape['value']=='0x0'
            assert shape['nonce']==hex(self.nonce) and plan.max_block_number==self.head_number+1
            assert request['params'][1]==hex(self.head_number)
            if self.estimate_revert:raise RuntimeError('SYNTHETIC_ESTIMATE_REVERT')
            if self.estimate_delay:time.sleep(self.estimate_delay)
            return hex(self.estimate_gas)
        return super().handle(request)


class Environment:
    def __init__(self,template=None):
        self.folder=Path(tempfile.mkdtemp(prefix='t579-cli-',dir=ART))
        self.chain=Chain();self.server=serial.SyntheticRPCServer(self.chain)
        self.thread=threading.Thread(target=self.server.serve_forever,daemon=True)
        write(self.folder/'native-original-copy.jsonl',nf.LEDGER.read_bytes())
        write(self.folder/'attempts.json',(CANDIDATE/'fixtures/synthetic/attempt-history-empty.json').read_bytes())
        self.cfgdoc={'schema':rt.CONFIG_SCHEMA,'chain_id':rt.CHAIN_ID,
          'window_start_utc':rt.AUTH_START_UTC,'window_end_utc':rt.AUTH_END_UTC,
          'runtime_sha256':rt.ac.RUNTIME_SHA256,'r2_sender_sha256':rt.ac.R2_SENDER_SHA256,
          'contract_address':self.chain.contract,'owner_address':self.chain.owner,
          'rpc_url':f'http://127.0.0.1:{self.server.server_address[1]}',
          'readonly_state':{'extension_ledger_path':str(self.folder/'readonly-extension.jsonl'),'wallet_lock_path':str(self.folder/'readonly-wallet.lock')},
          'test_only_fixture':True,'caps':{'day_wei':rt.DAY_CAP_WEI,'envelope_wei':rt.ENVELOPE_CAP_WEI,
            'floor_wei':rt.FLOOR_WEI,'arb_single_wei':rt.ARB_SINGLE_CAP_WEI,'probe_single_wei':0,
            'rollback_day_wei':rt.ROLLBACK_CAP_WEI,'max_submit_started':20,'stop_at_utc':rt.BATCH_STOP_UTC},
          'native_ledger_path':str(self.folder/'native-original-copy.jsonl'),'extension_ledger_path':str(self.folder/'extension.jsonl'),
          'attempt_history_path':str(self.folder/'attempts.json'),
          'wallet_lock_path':str(self.folder/'test-wallet.lock'),'signer_path':str(self.folder/'NEVER-READ-SYNTHETIC-REFERENCE'),
          'signer_sha256':'4'*64,'stop_sentinels':[str(self.folder/'absent-stop')],
          'required_weth':to_checksum_address(bridge.WETH),'final_level1_record_path':str(self.folder/'RESERVED-NOT-ISSUED-FINAL.json')}
        self.template=serial.synthetic_bound_record(serial.fixture_items()[0],block=self.chain.head_number,now_epoch=int(time.time()))
        if template is not None:
            self.template=template
            self.chain.head_number=template['bridge_output']['block']
        self.cfgdoc['approved_v3_pools']=list(dict.fromkeys(to_checksum_address(l['pool']) for l in self.template['bridge_output']['route']))
        self.cfgdoc['pool_registry_sha256']=rt.sha256(rt.canonical_json({'schema':'t566-v3-pool-registry/v1','pools':self.cfgdoc['approved_v3_pools']}))
        write(self.folder/'config.json',self.cfgdoc);self.config=rt.load_config(self.folder/'config.json')
        self.make_inputs()
        with nf.offline_mapping():_,native,attempts=nf.load_adapter_state()
        self.native=native;self.attempts=attempts
        self.make_evidence()
        write(self.config.wallet_lock_path,b'SYNTHETIC TEST LOCK ONLY\n')
        lock=rt.WalletLock(self.config.wallet_lock_path)
        with lock:
            rt.ArbExtensionLedger(self.config.extension_ledger_path).initialize(config=self.config,native_state=native,
                attempts=attempts,lock=lock,bundle=self.bundle,test_only_fixture=True)

        write(self.config.readonly_extension_ledger_path,self.config.extension_ledger_path.read_bytes())
        write(self.config.readonly_wallet_lock_path,b'SYNTHETIC READONLY LOCK ONLY\n')
        self.thread.start()

    def start_cli_process_before_producer(self):
        import subprocess
        self.child_folder=Path(tempfile.mkdtemp(prefix='ready-before-producer-',dir=self.folder))
        self.child_command=[sys.executable,str(CANDIDATE/'src/tests/offline_cli_entry.py'),
            '--guard-output',str(self.child_folder/'egress.json'),'--await-argv',str(self.child_folder/'argv.json'),
            '--ready-output',str(self.child_folder/'ready.txt')]
        self.ready_child=subprocess.Popen(self.child_command,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
        start=time.monotonic()
        while not (self.child_folder/'ready.txt').exists():
            if self.ready_child.poll() is not None or time.monotonic()-start>8:
                raise AssertionError('offline sender child could not become ready')
            time.sleep(.001)

    def close(self):
        child=getattr(self,'ready_child',None)
        if child is not None and child.poll() is None:
            child.terminate();child.communicate(timeout=5)
        self.server.shutdown();self.server.server_close();self.thread.join(2)

    def make_inputs(self):
        originals=ROOT/'references/four-input-originals/inputs'
        refs={}
        for name,filename in [('gas','gas-plan.json'),('asset','asset-plan.json'),('deploy','deployment-evidence.json')]:
            # Copy exact public originals; references are resolved in their original copied directory.
            p=originals/filename;refs[name]={'path':str(p),'sha256':rt.sha256(p.read_bytes())}
        cross=json.loads((originals/'cross-sender-ledger.json').read_bytes())
        archive={'provenance_class':'family_archive','archive_id':'SYNTHETIC-ARCHIVE','origin':'synthetic-test-fixture'}
        aref=write(self.folder/'synthetic-cross-archive.json',archive)
        cross['source_files']=[dict(aref,source_class='family_archive',archive_id='SYNTHETIC-ARCHIVE',sender_budget_count=0)]
        refs['cross']=write(self.folder/'synthetic-cross.json',cross)
        qsource=write(self.folder/'synthetic-review-source.json',{'origin':'synthetic-test-fixture','warning':'NO PRODUCTION PROOF'})
        q={'schema':'t579-arb-qualification/v1','input_sha256':{k:r['sha256'] for k,r in refs.items()},
           'chain_id':rt.CHAIN_ID,'runtime_sha256':rt.ac.RUNTIME_SHA256,'test_only_fixture':True,
           'origin':'synthetic-test-fixture','review_verdict':'MOCK_ACCEPT','author_id':'SYNTHETIC-AUTHOR',
           'reviewer_id':'SYNTHETIC-REVIEWER','source_files':[qsource],
           'gas_policy':{'method':'eth_estimateGas','rh_l1_included':True,'margin_numerator':13,'margin_denominator':10},
           'approved_v3_pools':self.cfgdoc['approved_v3_pools'],'tokens':[]}
        tokens=sorted({l['token_in'] for l in self.template['bridge_output']['route']}|{l['token_out'] for l in self.template['bridge_output']['route']})
        for i,token in enumerate(tokens):
            tref=write(self.folder/f'synthetic-tax-proof-{i}.json',{'schema':'rh-asset-tax-proof/v1','chain_id':rt.CHAIN_ID,
                'token':token,'state':'PROVEN_ZERO_TAX','origin':'synthetic-test-fixture','evidence_kind':'asset_tax_gate'})
            q['tokens'].append({'address':token,'state':'PROVEN_ZERO_TAX','source_files':[tref]})
        self.qualification=q
        qref=write(self.folder/'synthetic-arb-qualification.json',q)
        self.inputdoc={'schema':'t579-four-inputs/v1','test_only_fixture':True,'inputs':refs,'arb_qualification':qref}
        self.inputref=write(self.folder/'four-inputs.json',self.inputdoc)
        self.inputs=ri.load_inputs(self.inputref['path'],self.config)

    def make_evidence(self):
        digest=rt.candidate_digest();refs={}
        for name in rt.REQUIRED_EVIDENCE:
            d={'schema':rt.EVIDENCE_SCHEMA,'type':name,'status':'pass','candidate_sha256':digest,
               'window_start_utc':rt.AUTH_START_UTC,'window_end_utc':rt.AUTH_END_UTC,
               'origin':'synthetic-test-fixture','test_only_fixture':True}
            if name=='onchain_smoke':d.update(transaction_hash='0x'+'1'*64,confirmations=15)
            elif name=='six_hour_would':d.update(duration_seconds=21600,non_tax_net_positive_count=3)
            elif name=='posthoc_lite':d.update(would_count=2,net_positive_count=2,calldata_bridge_records=serial.fixture_items())
            elif name in ('independent_review','readonly_review'):
                d.update(reviewer_id='SYNTHETIC-REVIEWER',author_id='SYNTHETIC-AUTHOR',reviewed_candidate_sha256=digest)
            elif name=='arb_ledger_extension_approval':
                d.update(allow_schema_create=True,allow_arb_events=True,source_native_ledger_sha256=self.native.source_sha256,
                    source_attempt_history_sha256=rt.sha256(self.config.attempt_history_path.read_bytes()))
            elif name=='user_batch_authorization':
                d.update(scope='T566_R7_BATCH',authorized_candidate_sha256=digest,max_submit_started=20,max_probe_attempts=0,
                    batch_stop_utc=rt.BATCH_STOP_UTC,caps_wei={k:self.cfgdoc['caps'][k] for k in ['day_wei','envelope_wei','floor_wei','arb_single_wei','probe_single_wei','rollback_day_wei']})
            elif name=='signer_reference':
                d.update(signer_path=str(self.config.signer_path),signer_sha256=self.config.signer_sha256,owner_address=self.config.owner)
            elif name=='host_config_approval':
                d.update(rpc_url_sha256=rt.sha256(self.config.rpc_url.encode()),config_sha256=self.config.config_sha256,
                  approved_rpc_host='127.0.0.1',wallet_lock_path_sha256=rt.sha256(str(self.config.wallet_lock_path).encode()),
                  native_ledger_path_sha256=rt.sha256(str(self.config.native_ledger_path).encode()),
                  extension_ledger_path_sha256=rt.sha256(str(self.config.extension_ledger_path).encode()))
            fields=rt.SOURCE_FIELD_REQUIREMENTS.get(name)
            if fields:
                source={'schema':'t434-source-artifact/v1','type':name,'candidate_sha256':digest,'source_id':'SYNTHETIC-'+name,
                        'fields':{k:d[k] for k in fields}}
                d['source_files']=[write(self.folder/f'evidence-{name}-source.json',source)]
            refs[name]=write(self.folder/f'evidence-{name}.json',d)
        write(self.folder/'evidence.json',{'schema':rt.MANIFEST_SCHEMA,'config_sha256':self.config.config_sha256,
                                        'candidate_sha256':digest,'evidence':refs})
        self.bundle=rt.load_evidence_bundle(self.folder/'evidence.json',self.config,now_utc=rt._parse_utc_now()[0],allow_fixture=True)

    def record(self,min_profit=50_000_000_000_000):
        item=serial.synthetic_bound_record(serial.fixture_items()[0],block=self.chain.head_number,
                                         now_epoch=int(time.time()),min_profit=min_profit)
        event=item['event_record']['event'];event.update(outcome='NODESTATE_WOULD_SEND',path='nodestate',read_mode='receipts',
                         block_hash=self.chain.block_hash(self.chain.head_number))
        p=item['bridge_output'];would=event['would_send']
        would.update(calldata_hex=p['final_calldata_hex'],max_block_number=p['maxBlock'],deadline=p['deadline'],
             min_profit_wei=str(min_profit),calldata_constructed_mono_ns=time.clock_gettime_ns(time.CLOCK_MONOTONIC),
             producer_boot_id='T566-TEST-BOOT',clock_basis=batch.TEST_CLOCK_BASIS,sequence=1,
             signed_tx_sha256='b'*64,search_source='nodestate_receipts_dirty')
        event['stage_a']=copy.deepcopy(would)
        # Match the original NODESTATE discovery: execution bounds exist only in public final bytes.
        for leg in event['discovery']['legs']:
            leg.pop('min_out_wei',None);leg.pop('sqrt_price_limit_x96',None)
        event['exec_sim']['gas_cost_wei']=str(event['exec_sim']['gas_cost_wei'])
        event['exec_sim']['safety_margin_wei']=str(event['exec_sim']['safety_margin_wei'])
        import synthetic_scope_support
        self.last_scope=synthetic_scope_support.attach(self,event)
        return event

    def cli(self,record,*,inputs=None,subprocess_cli=False):
        run=Path(tempfile.mkdtemp(prefix='invocation-',dir=self.folder))
        records=record if isinstance(record,list) else [record]
        raw=b''.join(rt.canonical_json(r)+b'\n' for r in records)
        write(run/'nodestate-events.jsonl',raw)
        journal=[]
        for r in records:
            w=r['would_send']
            journal.append({'event_id':str(r['block'])+':nodestate','calldata_sha256':w['calldata_sha256'],
                'sequence':w.get('sequence'),'signed_tx_sha256':w.get('signed_tx_sha256')})
        write(run/'nodestate-would-send-journal.jsonl',b''.join(rt.canonical_json(r)+b'\n' for r in journal))
        argv=['arb_candidate.py','--mode','readonly','--config',str(self.config.path),
              '--evidence-manifest',str(self.folder/'evidence.json'),'--journal',str(run/'nodestate-events.jsonl'),
              '--producer-journal',str(run/'nodestate-would-send-journal.jsonl'),'--inputs',str(inputs or self.inputref['path']),
              '--output',str(run/'result.jsonl'),'--extension-ledger',str(self.config.readonly_extension_ledger_path or self.config.extension_ledger_path),
              '--wallet-lock',str(self.config.readonly_wallet_lock_path or self.config.wallet_lock_path),'--final-level1-record',str(self.config.final_level1_record_path),
              '--test-only-fixture']
        out=io.StringIO();err=io.StringIO()
        if subprocess_cli:
            import subprocess
            if hasattr(self,'ready_child'):
                write(run/'process-command.json',self.child_command)
                write(self.child_folder/'argv.json',[str(CANDIDATE/'src/arb_candidate.py'),*argv[1:]])
                stdout,stderr=self.ready_child.communicate(timeout=10)
                rc=self.ready_child.returncode;out.write(stdout.decode());err.write(stderr.decode())
                write(run/'child-egress.json',(self.child_folder/'egress.json').read_bytes())
            else:
                command=[sys.executable,str(CANDIDATE/'src/tests/offline_cli_entry.py'),'--guard-output',str(run/'child-egress.json'),*argv[1:]]
                write(run/'process-command.json',command)
                result=subprocess.run(command,capture_output=True,timeout=10)
                rc=result.returncode;out.write(result.stdout.decode());err.write(result.stderr.decode())
        else:
            with nf.offline_mapping(),mock.patch.object(sys,'argv',argv),contextlib.redirect_stdout(out),contextlib.redirect_stderr(err):
                rc=rt.ac.main()
        write(run/'argv.json',argv);write(run/'stdout.raw',out.getvalue().encode());write(run/'stderr.raw',err.getvalue().encode())
        write(run/'exit-code.txt',(str(rc)+'\n').encode())
        return rc,run,out.getvalue()


class CompleteCLI(unittest.TestCase):
    def setUp(self):self.e=Environment()
    def tearDown(self):self.e.close()
    def test_full_formal_argv_positive_to_pre_sign(self):
        e=self.e;record=e.record();before=e.config.extension_ledger_path.read_bytes()
        rc,run,out=e.cli(record)
        self.assertEqual(rc,0,out)
        result=json.loads((run/'result.jsonl').read_bytes())
        self.assertEqual(result['stage'],'pre_sign_readonly');self.assertFalse(result['signer_read'])
        self.assertTrue(result['test_wallet_lock_acquired']);self.assertLessEqual(result['producer_to_final_gate_ns'],300000000)
        self.assertFalse(e.config.signer_path.exists());self.assertFalse(e.config.final_level1_record_path.exists())
        self.assertEqual(before,e.config.extension_ledger_path.read_bytes())
        gas=json.loads(Path(result['gas_evidence_path']).read_bytes())
        self.assertTrue(gas['test_only_fixture']);self.assertEqual(gas['measured_gas'],50000)
        self.assertEqual(gas['shape']['nonce'],'0x140')
        self.assertEqual(rt.ac.decode_arb_calldata(gas['shape']['data']).max_block_number,record['block']+1)
        self.assertNotEqual(gas['original_calldata_sha256'],gas['final_calldata_sha256'])
        self.assertEqual(len([r for r in e.chain.requests if r['method']=='eth_estimateGas']),1)
        self.assertFalse(e.chain.submissions)
    def test_formal_cli_separate_process_to_pre_sign(self):
        self.e.start_cli_process_before_producer()
        rc,run,out=self.e.cli(self.e.record(),subprocess_cli=True)
        self.assertEqual(rc,0,out+(run/'stderr.raw').read_text())
        guard=json.loads((run/'child-egress.json').read_bytes())
        self.assertFalse(guard['denied']);self.assertTrue(guard['allowed'])
        result=json.loads((run/'result.jsonl').read_bytes())
        self.assertEqual(result['stage'],'pre_sign_readonly')
        self.assertLessEqual(result['producer_to_final_gate_ns'],300000000)
        self.assertFalse(self.e.chain.submissions)

    def test_missing_original_projection_fields_rejects(self):
        record=self.e.record();record['would_send'].pop('calldata_hex');record['stage_a'].pop('calldata_hex')
        rc,_,out=self.e.cli(record);self.assertEqual(rc,2);self.assertIn('PROJECTION_FIELDS_MISSING',out)
    def test_future_301ms_boot_lab_rejects_complete_cli(self):
        for kind in ['future','301ms','boot','lab']:
            record=self.e.record();w=record['would_send']
            if kind=='future':w['calldata_constructed_mono_ns']+=1000000000
            if kind=='301ms':w['calldata_constructed_mono_ns']-=301000000
            if kind=='boot':w['producer_boot_id']='wrong-boot'
            if kind=='lab':w['clock_basis']=batch.LAB_CLOCK_BASIS
            record['stage_a']=copy.deepcopy(w)
            rc,_,out=self.e.cli(record);self.assertEqual(rc,2,(kind,out))
        self.assertFalse(self.e.chain.requests)
    def test_estimate_latency_cannot_reset_300ms(self):
        self.e.chain.estimate_delay=.301
        rc,_,out=self.e.cli(self.e.record());self.assertEqual(rc,2,out);self.assertIn('STALE_OR_FUTURE',out)
        self.assertFalse(self.e.chain.submissions)
    def test_v2_hook_over_cap_complete_cli(self):
        for kind in ['v2','hook','cap']:
            record=self.e.record()
            if kind=='v2':record['discovery']['legs'][0]['venue']='V2'
            if kind=='hook':record['discovery']['legs'][0]['hook']='0x'+'1'*40
            if kind=='cap':self.e.chain.estimate_gas=30_000_000_000_000
            rc,_,out=self.e.cli(record);self.assertEqual(rc,2,(kind,out))
        self.assertFalse(self.e.chain.submissions)
    def test_tax_proof_and_cross_file_missing_complete_cli(self):
        for kind in ['tax','cross']:
            folder=Path(tempfile.mkdtemp(prefix='bad-input-',dir=self.e.folder))
            doc=copy.deepcopy(self.e.inputdoc)
            if kind=='tax':
                q=copy.deepcopy(self.e.qualification);q['tokens']=[]
                doc['arb_qualification']=write(folder/'q.json',q)
            else:
                cross=json.loads(Path(doc['inputs']['cross']['path']).read_bytes())
                cross['source_files'][0]['path']=str(folder/'MISSING-ARCHIVE.json')
                doc['inputs']['cross']=write(folder/'cross.json',cross)
            ref=write(folder/'inputs.json',doc)
            rc,_,out=self.e.cli(self.e.record(),inputs=ref['path']);self.assertEqual(rc,2,out)
            self.assertIn('TAX_PROOF_MISSING' if kind=='tax' else 'FILE_REFERENCE_MISSING',out)
    def test_estimate_missing_or_revert_fail_with_raw_receipts(self):
        for kind in ['zero','revert']:
            self.e.chain.estimate_gas=0
            self.e.chain.estimate_revert=kind=='revert'
            rc,run,out=self.e.cli(self.e.record())
            self.assertEqual(rc,2,out)
            self.assertIn('RPC_ID_OR_ERROR_INVALID' if kind=='revert' else 'ESTIMATE_GAS_INVALID',out)
            raw_estimates=[]
            for req in run.glob('rpc-*/request.raw'):
                if json.loads(req.read_bytes())['method']=='eth_estimateGas':
                    raw_estimates.append(req)
                    self.assertTrue(req.with_name('response.raw').exists())
            self.assertEqual(len(raw_estimates),1)
            self.assertFalse(self.e.chain.submissions)

    def test_observation_tax_document_cannot_be_production_proof(self):
        e=self.e;folder=Path(tempfile.mkdtemp(prefix='observation-tax-',dir=e.folder))
        q=copy.deepcopy(e.qualification)
        bad=write(folder/'observation-only.json',{'schema':'rh-asset-tax-proof/v1','chain_id':rt.CHAIN_ID,
             'token':q['tokens'][0]['address'],'state':'PROVEN_ZERO_TAX','origin':'synthetic-test-fixture',
             'evidence_kind':'observation_only'})
        q['tokens'][0]['source_files']=[bad]
        doc=dict(e.inputdoc,arb_qualification=write(folder/'q.json',q))
        ref=write(folder/'inputs.json',doc)
        rc,_,out=e.cli(e.record(),inputs=ref['path']);self.assertEqual(rc,2,out)
        self.assertIn('TAX_ORIGINAL_NOT_ASSET_GATE_PROOF',out)

    def test_estimate_wrong_request_shape_rejected(self):
        e=self.e;record=e.record();raw=rt.canonical_json(record)+b'\n'
        proof=batch.bind_t551_record(record,raw,e.config)
        rpc=rt.JsonRpcReadOnlyAdapter(e.config.rpc_url)
        intent=ri.derive_intent(record,proof,e.config,rpc,e.inputs,Path(tempfile.mkdtemp(dir=e.folder)))
        original_call=rpc.call
        def poisoned(method,params):
            result=original_call(method,params)
            if method=='eth_estimateGas':
                req=json.loads(bytes.fromhex(rpc.exchanges[-1]['request_hex']))
                req['params'][0]['data']=proof['calldata']
                rpc.exchanges[-1]['request_hex']=rt.canonical_json(req).hex()
            return result
        rpc.call=poisoned
        snapshot=rt.Snapshot(320,320,10**18,record['block'],record['block_hash'],1)
        with self.assertRaises(rt.GateFailure) as caught:rt.estimate_final_shape(rpc,e.config,intent,snapshot,3)
        self.assertEqual(caught.exception.code,'ESTIMATE_REQUEST_FINAL_SHAPE_MISMATCH')
    def test_production_config_false_exact_url_and_near_misses(self):
        e=self.e;doc=copy.deepcopy(e.cfgdoc);doc['test_only_fixture']=False
        doc['wallet_lock_path']='/home/ubuntu/ohio_research/probe-wallet.lock'
        doc['rpc_url']=rt.READ_URL_LITERAL
        registry=write(e.folder/'real-branch-registry.json',{'schema':'t566-v3-pool-registry/v1','pools':doc['approved_v3_pools']})
        doc['pool_registry_path']=registry['path'];doc['pool_registry_sha256']=registry['sha256']
        ref=write(e.folder/'production-config-offline.json',doc)
        self.assertFalse(rt.load_config(ref['path']).test_only_fixture)
        for i,url in enumerate([rt.READ_URL_LITERAL+'/',rt.READ_URL_LITERAL+'?x=1',rt.READ_URL_LITERAL+'#x',
                'http://user@172.31.20.134:8547','http://172.31.20.134:8548','https://172.31.20.134:8547',
                'http://localhost:8547','http://172.031.20.134:8547','http://172.31.20.134:8547?','http://172.31.20.134:8547#']):
            bad=dict(doc,rpc_url=url);p=write(e.folder/f'production-url-negative-{i}.json',bad)
            with self.assertRaises(rt.GateFailure):rt.load_config(p['path'])
        for method in ['eth_sendRawTransaction','eth_sendTransaction','eth_sendBundle']:
            rpc=rt.JsonRpcReadOnlyAdapter(rt.READ_URL_LITERAL)
            with self.assertRaises(rt.GateFailure) as c:rpc.call(method,[])
            self.assertEqual(c.exception.code,'RPC_METHOD_NOT_READ_ONLY')
        self.assertFalse(e.chain.requests)
    def test_rpc_address_lowercase_and_strict_negative_identity(self):
        e=self.e;record=e.record();raw=rt.canonical_json(record)+b'\n';proof=batch.bind_t551_record(record,raw,e.config)
        rpc=rt.JsonRpcReadOnlyAdapter(e.config.rpc_url)
        intent=ri.derive_intent(record,proof,e.config,rpc,e.inputs,Path(tempfile.mkdtemp(dir=e.folder)))
        txhash='0x'+'a'*64;bh='0x'+'b'*64
        tx={'hash':txhash,'blockHash':bh,'from':e.config.owner.lower(),'to':e.config.contract.lower(),
            'nonce':'0x140','value':'0x0','chainId':hex(rt.CHAIN_ID),'gas':'0x10000',
            'maxFeePerGas':'0x3','maxPriorityFeePerGas':'0x0','input':intent.calldata}
        receipt={'transactionHash':txhash,'blockHash':bh,'blockNumber':'0x1','status':'0x0','gasUsed':'0x5208',
                 'effectiveGasPrice':'0x1','logs':[]}
        def verify(t):return rt.verify_receipt({'receipt':receipt,'tx':t,'receipt_block':{'hash':bh}},tx_hash=txhash,
                    config=e.config,intent=intent,nonce=320,gas_limit=65536,max_fee_per_gas_wei=3,reserved_cost_wei=196608,confirmations=15)
        self.assertEqual(verify(tx)['actual_fee_wei'],21000)
        from eth_utils import keccak
        plan=rt.ac.decode_arb_calldata(intent.calldata)
        receipt['status']='0x1'
        receipt['logs']=[{'address':e.config.contract.lower(),
            'topics':['0x'+keccak(text='ArbExecutedN(uint256,uint256,uint256)').hex()],
            'data':'0x'+''.join(f'{v:064x}' for v in (len(plan.legs),plan.amount_in,plan.min_profit+1))}]
        self.assertGreater(verify(tx)['net_profit_wei'],0)
        for field in ['from','to']:
            for value in [None,True,'','0x'+'a'*38,'0x'+'a'*42,'0x'+'z'*40,'0x'+'1'*40]:
                bad=dict(tx);bad[field]=value
                with self.assertRaises(rt.GateFailure):verify(bad)
    def test_historical_golden130_exact_bytes_and_profit_floor_reject(self):
        row=json.loads((ROOT/'references/t551/samples/T551-writer-offline-records.jsonl').read_bytes().splitlines()[0])
        config=type('Config',(),{'approved_v3_pools':[to_checksum_address(x['pool']) for x in row['discovery']['legs']],
                                   'required_weth':bridge.WETH})()
        p=batch.bind_t551_record(row,rt.canonical_json(row),config)
        self.assertEqual(p['original_sha256'],'98caa9b444571654e290272534ae6e60afa3f07831916a1378d813321c998f2b')
        self.assertEqual(p['min_profit_wei'],14373384492287)
        self.assertLess(p['min_profit_wei'],rt.ac.required_min_profit(1,1))
        # Same minProfit, clearly synthetic current timing/bytes: complete amount gate must reject.
        rc,_,out=self.e.cli(self.e.record(min_profit=14373384492287));self.assertEqual(rc,2,out)
        self.assertIn('MIN_PROFIT_BELOW_SIGN_TIME_FEE_FLOOR',out)




class FullDerivedSender(unittest.TestCase):
    def test_two_record_derived_shared_coordinator_nonce_320_then_321(self):
        e=Environment();signers=[]
        def post(r2,url,body,headers):
            self.assertEqual(url,r2.OFFICIAL_URL);self.assertEqual(headers['User-Agent'],r2.USER_AGENT)
            return rt.loopback_post(e.config.rpc_url,body,headers)
        def signer():
            s=serial.SyntheticSigningStub(e.chain);signers.append(s);return s
        try:
            rpc=rt.JsonRpcReadOnlyAdapter(e.config.rpc_url,audit_dir=e.folder)
            coordinator=rt.ArbCoordinator(e.config,rpc,e.bundle)
            native_sha=rt.sha256(e.config.native_ledger_path.read_bytes())
            with nf.offline_mapping(),mock.patch.object(rt,'official_submit_post',side_effect=post):
                for expected in [320,321]:
                    record=e.record();raw=rt.canonical_json(record)+b'\n';proof=batch.bind_t551_record(record,raw,e.config)
                    intent=ri.derive_intent(record,proof,e.config,rpc,e.inputs,Path(tempfile.mkdtemp(dir=e.folder)))
                    now,epoch=rt._parse_utc_now()
                    result=coordinator.send_once(intent,now_utc=now,now_epoch=epoch,now_unix_ns=time.time_ns(),
                            allow_fixture=True,signer_factory=signer,sleeper=lambda _:None)
                    self.assertEqual(result['status'],'settled');self.assertEqual(signers[-1].transaction['nonce'],expected)
                    _,state=coordinator._ledger_state();self.assertEqual(state['next_nonce'],expected+1)
                    self.assertEqual(state['submit_started_counts']['arb'],expected-319)
                self.assertEqual(rt.sha256(e.config.native_ledger_path.read_bytes()),native_sha)
            estimates=[r for r in e.chain.requests if r['method']=='eth_estimateGas']
            self.assertEqual(len(estimates),2)
            for req,s in zip(estimates,signers):
                self.assertEqual(req['params'][0]['data'],s.transaction['data'])
                self.assertEqual(req['params'][0]['nonce'],hex(s.transaction['nonce']))
                self.assertEqual(s.transaction['gas'],65000)
        finally:e.close()

    def test_real_golden130_original_bytes_complete_cli_floor_reject(self):
        row=json.loads((ROOT/'references/t551/samples/T551-writer-offline-records.jsonl').read_bytes().splitlines()[0])
        cfg=type('Config',(),{'approved_v3_pools':[to_checksum_address(x['pool']) for x in row['discovery']['legs']],
                            'required_weth':bridge.WETH})()
        proof=batch.bind_t551_record(row,rt.canonical_json(row),cfg)
        e=Environment(template=proof['bridge_binding'])
        try:
            record=copy.deepcopy(row);record.pop('sample_context');record.pop('calldata_plan_projection')
            record.update(outcome='NODESTATE_WOULD_SEND',path='nodestate',read_mode='receipts',
                 head_ts_s=row['would_send']['deadline']-60,
                 block_hash=e.chain.block_hash(row['block']),
                 historical_test_envelope=True,
                 exec_sim={'gas_cost_wei':'1','safety_margin_wei':'14373384492286','max_block_number':row['would_send']['max_block_number']})
            w=record['would_send'];w.update(calldata_constructed_mono_ns=time.clock_gettime_ns(time.CLOCK_MONOTONIC),
                  clock_basis=batch.TEST_CLOCK_BASIS,producer_boot_id='T566-TEST-BOOT',sequence=1,signed_tx_sha256='b'*64)
            record['stage_a']=copy.deepcopy(w)
            with mock.patch.object(rt.time,'time',return_value=w['deadline']-1):
                __import__('synthetic_scope_support').attach(e,record)
                rc,run,out=e.cli(record)
            self.assertEqual(rc,2,out);self.assertIn('MIN_PROFIT_BELOW_SIGN_TIME_FEE_FLOOR',out)
            archive=[json.loads(p.read_bytes()) for p in run.glob('record-*/estimate-*/estimate.json')]
            self.assertEqual(len(archive),1)
            self.assertEqual(archive[0]['original_calldata_sha256'],proof['original_sha256'])
            self.assertEqual(bridge.decode_plan(archive[0]['shape']['data'])['min_profit_wei'],14373384492287)
            self.assertFalse(e.chain.submissions)
        finally:e.close()

    def test_real_old_nodestate_record_missing_projection(self):
        row=json.loads((CANDIDATE/'fixtures/bridge/nodestate-events-would-send-selected.jsonl').read_bytes().splitlines()[1])
        event=row['event']
        cfg=type('Config',(),{'approved_v3_pools':[to_checksum_address(x['pool']) for x in event['discovery']['legs']],
                            'required_weth':bridge.WETH})()
        with self.assertRaises(batch.BatchFailure) as caught:
            batch.bind_t551_record(row,rt.canonical_json(row),cfg)
        self.assertIn(caught.exception.code,('T551_UNSIGNED_PROJECTION_FIELDS_MISSING','R7_NON_V3_ROUTE_REJECTED'))

    def test_final_estimate_shape_recheck_rejects_every_signed_identity_change(self):
        e=Environment()
        try:
            record=e.record();proof=batch.bind_t551_record(record,rt.canonical_json(record),e.config)
            rpc=rt.JsonRpcReadOnlyAdapter(e.config.rpc_url)
            intent=ri.derive_intent(record,proof,e.config,rpc,e.inputs,Path(tempfile.mkdtemp(dir=e.folder)))
            snap=rt.Snapshot(320,320,10**18,record['block'],record['block_hash'],1)
            estimated=rt.estimate_final_shape(rpc,e.config,intent,snap,3)
            rt.verify_estimated_signing_shape(estimated,e.config,nonce=320,gas_limit=65000,fee=3)
            for change in [{'nonce':321},{'gas_limit':65001},{'fee':4}]:
                kwargs=dict(nonce=320,gas_limit=65000,fee=3);kwargs.update(change)
                with self.assertRaises(rt.GateFailure):rt.verify_estimated_signing_shape(estimated,e.config,**kwargs)
            for field,value in [('calldata',proof['calldata']),('inputs_sha256','1'*64),('source_record_sha256','2'*64)]:
                with self.assertRaises(rt.GateFailure):
                    rt.verify_estimated_signing_shape(replace(estimated,**{field:value}),e.config,nonce=320,gas_limit=65000,fee=3)
        finally:e.close()

    def test_exact_read_transport_target_and_redirect_rejection_no_network(self):
        import http.client
        events=[]
        class Response:
            status=302
            def read(self,n):return b'{}'
        class Connection:
            def __init__(self,host,port,timeout):events.append((host,port,timeout))
            def request(self,method,target,body,headers):events.append((method,target))
            def getresponse(self):return Response()
            def close(self):pass
        with mock.patch.object(http.client,'HTTPConnection',Connection):
            with self.assertRaises(rt.GateFailure) as c:
                rt._single_http_post(rt.READ_URL_LITERAL,b'{}',{})
        self.assertEqual(c.exception.code,'RPC_HTTP_STATUS_UNKNOWN_NO_RETRY')
        self.assertEqual(events,[('172.31.20.134',8547,8.0),('POST','/')])

    def test_synthetic_key_in_memory_frozen_primitive_roundtrip(self):
        from eth_account import Account
        from hexbytes import HexBytes
        from eth_account.typed_transactions import TypedTransaction
        account=Account.create()
        e=Environment()
        try:
            record=e.record();proof=batch.bind_t551_record(record,rt.canonical_json(record),e.config)
            rpc=rt.JsonRpcReadOnlyAdapter(e.config.rpc_url)
            intent=ri.derive_intent(record,proof,e.config,rpc,e.inputs,Path(tempfile.mkdtemp(dir=e.folder)))
            tx=rt.build_signing_dict(chain_id=rt.CHAIN_ID,from_address=account.address,nonce=320,to_address=e.config.contract,
                  value_wei=0,calldata=intent.calldata,gas_limit=65000,max_fee_per_gas_wei=3,priority_fee_per_gas_wei=0)
            signed=account.sign_transaction(tx);raw=bytes(signed.raw_transaction)
            decoded=TypedTransaction.from_bytes(HexBytes(raw)).as_dict()
            self.assertEqual(Account.recover_transaction(raw),account.address)
            for field,value in [('chainId',rt.CHAIN_ID),('nonce',320),('value',0),('gas',65000),('maxFeePerGas',3),('maxPriorityFeePerGas',0)]:
                self.assertEqual(decoded[field],value)
            self.assertEqual(bytes(decoded['data']),bytes.fromhex(intent.calldata[2:]))
            # Never write synthetic key, signature, or raw signed transaction.
            write(e.folder/'synthetic-signing-check.json',{'test_only_fixture':True,'recovered':True,'checked_fields':9})
        finally:e.close()


class MultiRecordCLI(unittest.TestCase):
    def test_two_records_same_formal_cli_snapshot_and_final_shape_for_each(self):
        e=Environment()
        try:
            first=e.record();first_block=e.chain.head_number
            e.chain.head_number+=20;second=e.record();second_block=e.chain.head_number
            e.chain.head_number=first_block
            original=e.chain.handle;count=0
            def transition(request):
                nonlocal count
                result=original(request)
                if request['method']=='eth_getBlockByNumber' and request['params'][0]=='latest':
                    count+=1
                    if count==4:e.chain.head_number=second_block
                return result
            e.chain.handle=transition
            rc,run,out=e.cli([first,second]);self.assertEqual(rc,0,out)
            results=[json.loads(r) for r in (run/'result.jsonl').read_bytes().splitlines()]
            self.assertEqual(len(results),2)
            self.assertEqual([r['unsigned_transaction_shape']['nonce'] for r in results],[320,320])
            self.assertTrue(all(r['stage']=='pre_sign_readonly' and r['producer_to_final_gate_ns']<=300000000 for r in results))
            estimates=[json.loads(Path(r['gas_evidence_path']).read_bytes()) for r in results]
            self.assertEqual([r['block_number'] for r in estimates],[first_block,second_block])
            self.assertFalse(e.chain.submissions)
        finally:e.close()
