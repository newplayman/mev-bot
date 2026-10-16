import hashlib, json, sys, tempfile, unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]; sys.path.insert(0,str(ROOT))
import native_ledger_rebuild as rb
import native_wei as nw

def rec(i,method,params,result,new=False,source_class=None):
    req={'jsonrpc':'2.0','id':i,'method':method,'params':params}
    raw=json.dumps({'jsonrpc':'2.0','id':i,'result':result},separators=(',',':'))
    result={'request':req,'response_raw':raw,'response_sha256':hashlib.sha256(raw.encode()).hexdigest(),'http_status':200,'new_attempt':new,'source_class':source_class or ('sender_new' if new else 'cached')}
    if new:result.update({'sender_rpc_seq':i,'attempted_at_utc':(datetime(2026,10,14,tzinfo=timezone.utc)+timedelta(milliseconds=i*500)).strftime('%Y-%m-%dT%H:%M:%S.%f')[:23]+'Z'})
    return result
def block(n,ts,h,parent):
    return {'number':hex(n),'timestamp':hex(ts),'hash':'0x'+h*64,'parentHash':'0x'+parent*64}
def proof(day,program,previous,fee,envelope,covered=318):
    v={'schema':rb.PROOF_SCHEMA,'rebuild_program_sha256':program,'utc_day':day,'previous_proof_sha256':previous,'window_fee_spent_wei':fee,'envelope_spent_through_day_wei':envelope}
    v['proof_sha256']=hashlib.sha256(rb.canonical(v)).hexdigest(); return v

def historical_input(program,day='2026-10-14',prior=None,fee=10,nonce=317,balance=1000):
    d=datetime.strptime(day,'%Y-%m-%d').replace(tzinfo=timezone.utc); mid=int(d.timestamp())
    start_parent=99 if day=='2026-10-14' else 109; end_parent=start_parent+10
    start_hash='a' if day=='2026-10-14' else 'c'; first_hash='b' if day=='2026-10-14' else 'd'
    end_hash='e' if day=='2026-10-14' else 'f'; next_hash='1' if day=='2026-10-14' else '2'
    tx_hash='0x'+('3' if day=='2026-10-14' else '4')*64; tx_block=start_parent+3
    tx_block_value=block(tx_block,mid+(20*3600 if day=='2026-10-14' else 3*3600),('5' if day=='2026-10-14' else '6'),first_hash)
    records={}; roles={}; i=0
    def put(role,method,params,result):
        nonlocal i
        i+=1; value=rec(i,method,params,result,False,'archive'); records[str(i)]=value; roles[role]=str(i); return value
    def header(role,num,ts,h,parent):return put(role,'eth_getBlockByNumber',[hex(num),False],block(num,ts,h,parent))
    put('chain_id','eth_chainId',[],'0x1237');put('syncing','eth_syncing',[],False)
    header('day_start_parent',start_parent,mid-1,start_hash,'9');header('first_day_block',start_parent+1,mid,first_hash,start_hash)
    put('nonce_at_day_start','eth_getTransactionCount',[rb.EOA,hex(start_parent)],hex(nonce))
    put('balance_at_day_start','eth_getBalance',[rb.EOA,hex(start_parent)],hex(balance))
    header('day_end_parent',end_parent,mid+86399,end_hash,('7' if day=='2026-10-14' else '8'))
    header('first_next_day_block',end_parent+1,mid+86400,next_hash,end_hash)
    put('nonce_at_day_end','eth_getTransactionCount',[rb.EOA,hex(end_parent)],hex(nonce+1))
    put('balance_at_day_end','eth_getBalance',[rb.EOA,hex(end_parent)],hex(balance-fee))
    tx={'hash':tx_hash,'from':rb.EOA,'to':'0x'+'1'*40,'nonce':hex(nonce),'value':'0x0','blockNumber':hex(tx_block),'blockHash':tx_block_value['hash']}
    receipt={'transactionHash':tx_hash,'status':'0x1','blockNumber':hex(tx_block),'blockHash':tx_block_value['hash'],'gasUsed':hex(fee//2),'effectiveGasPrice':'0x2'}
    transaction=put('tx','eth_getTransactionByHash',[tx_hash],tx)
    tx_receipt=put('receipt','eth_getTransactionReceipt',[tx_hash],receipt)
    canonical=put('canonical','eth_getBlockByNumber',[hex(tx_block),False],tx_block_value)
    legacy=nw.validate_legacy_reconciliation(ROOT/'bootstrap-evidence')
    return {'schema':rb.SCHEMA,'rebuild_program_sha256':program,'utc_day':day,'proof_mode':'historical_closed_day','day_start_parent_number':start_parent,'day_end_parent_number':end_parent,'records':records,'record_ids':roles,'new_rpc_count':0,'new_rpc_record_ids':[],'legacy_reconciliation':legacy,'known_transactions':[{'hash':tx_hash,'transaction':transaction,'receipt':tx_receipt,'canonical_block':canonical}],'prior_daily_proofs':prior or []}

class RebuildTests(unittest.TestCase):
    def setUp(self):
        self.program=hashlib.sha256((ROOT/'native_ledger_rebuild.py').read_bytes()).hexdigest()
        self.before_n=99; self.n=100; self.day='2026-10-15'; self.mid=int(datetime(2026,10,15,tzinfo=timezone.utc).timestamp())
        self.ids={}; self.records={}; self.i=0
    def add(self,key,method,params,result,new=False):
        self.i+=1; ident=str(self.i); self.ids[key]=ident; self.records[ident]=rec(self.i,method,params,result,new)
    def build_input(self):
        self.i=0;self.ids={};self.records={}
        before=block(99,self.mid-1,'a','9'); first=block(100,self.mid,'b','a'); head=block(101,self.mid+10,'c','b')
        self.add('chain_id','eth_chainId',[],'0x1237');self.add('syncing','eth_syncing',[],False)
        self.add('day_start_parent','eth_getBlockByNumber',['0x63',False],before)
        self.add('first_day_block','eth_getBlockByNumber',['0x64',False],first)
        self.add('nonce_at_day_start','eth_getTransactionCount',[rb.EOA,'0x63'],'0x13e')
        self.add('balance_at_day_start','eth_getBalance',[rb.EOA,'0x63'],'0x3e8')
        self.add('current_head','eth_getBlockByNumber',['latest',False],head)
        self.add('nonce_latest','eth_getTransactionCount',[rb.EOA,'0x65'],'0x13f')
        self.add('nonce_pending','eth_getTransactionCount',[rb.EOA,'pending'],'0x13f')
        self.add('balance_latest','eth_getBalance',[rb.EOA,'0x65'],'0x3d4')
        txh='0x'+'d'*64
        tx={'hash':txh,'from':rb.EOA,'to':'0x'+'1'*40,'nonce':'0x13e','value':'0x0','blockNumber':'0x64','blockHash':first['hash']}
        receipt={'transactionHash':txh,'status':'0x1','blockNumber':'0x64','blockHash':first['hash'],'gasUsed':'0xa','effectiveGasPrice':'0x2'}
        self.i+=1;tid=str(self.i);self.records[tid]=rec(self.i,'eth_getTransactionByHash',[txh],tx); t=self.records[tid]
        self.i+=1;rid=str(self.i);self.records[rid]=rec(self.i,'eth_getTransactionReceipt',[txh],receipt); r=self.records[rid]
        self.i+=1;bid=str(self.i);self.records[bid]=rec(self.i,'eth_getBlockByNumber',['0x64',False],first); br=self.records[bid]
        prior_input=historical_input(self.program)
        prior_proof=rb.rebuild(prior_input,expected_program_sha256=self.program,actual_program_sha256=self.program)
        legacy=nw.validate_legacy_reconciliation(ROOT/'bootstrap-evidence')
        return {'schema':rb.SCHEMA,'rebuild_program_sha256':self.program,'utc_day':self.day,'proof_mode':'current_day','day_start_parent_number':99,'records':self.records,'record_ids':self.ids,'new_rpc_count':0,'new_rpc_record_ids':[],'legacy_reconciliation':legacy,'known_transactions':[{'hash':txh,'transaction':t,'receipt':r,'canonical_block':br}],'prior_daily_proofs':[{'input':prior_input,'proof':prior_proof}]}
    def test_daily_fee_and_carry_rebuilt_from_raw_records(self):
        p=rb.rebuild(self.build_input(),expected_program_sha256=nw.REBUILD_PROGRAM_SHA,actual_program_sha256=self.program)
        self.assertEqual((p['daily_gas_spent_wei'],p['window_fee_spent_wei'],p['envelope_spent_through_day_wei']),(20,20,30))
        self.assertEqual((p['baseline_nonce'],p['covered_through_nonce'],p['balance_delta_wei']),(318,319,20))
    def test_production_proof_loader_replays_input_and_rejects_forged_proof(self):
        from shutil import copyfile
        d=Path(tempfile.mkdtemp(prefix='rh-native-proof-',dir=ROOT/'test-artifacts'))
        value=self.build_input(); built=rb.rebuild(value,expected_program_sha256=nw.REBUILD_PROGRAM_SHA,actual_program_sha256=self.program)
        copyfile(ROOT/'native_ledger_rebuild.py',d/'native_ledger_rebuild.py')
        for name in ('bootstrap-root-reconciled.json','sender-r2-root-audit.json','root-sample.stdout','bootstrap-readonly.stdout','prod-raw-rpc-evidence.json'):
            copyfile(ROOT/'bootstrap-evidence'/name,d/name)
        (d/'daily-rebuild-input.json').write_text(json.dumps(value,sort_keys=True))
        (d/'daily-bootstrap-proof.json').write_text(json.dumps(built,sort_keys=True))
        got=nw.BootstrapProof.load(d)
        self.assertEqual((got.proof_sha256,got.daily_rebuilt,got.utc_day),(built['proof_sha256'],True,'2026-10-15'))
        forged=dict(built);forged['daily_gas_spent_wei']+=1
        (d/'daily-bootstrap-proof.json').write_text(json.dumps(forged,sort_keys=True))
        with self.assertRaisesRegex(nw.GateError,'REPLAY_MISMATCH'):nw.BootstrapProof.load(d)
    def test_raw_request_binding_sha_id_hash_and_program_mutations_fail(self):
        x=self.build_input();x['records'][self.ids['chain_id']]['response_sha256']='0'*64
        with self.assertRaisesRegex(ValueError,'RPC_RAW_SHA'):rb.rebuild(x,expected_program_sha256=self.program,actual_program_sha256=self.program)
        x=self.build_input();x['record_ids']['current_head']='absent'
        with self.assertRaisesRegex(ValueError,'REQUIRED_RECORD_MISSING'):rb.rebuild(x,expected_program_sha256=self.program,actual_program_sha256=self.program)
        with self.assertRaisesRegex(ValueError,'PROGRAM_SHA_MISMATCH'):rb.rebuild(self.build_input(),expected_program_sha256='0'*64,actual_program_sha256=self.program)
    def test_canonical_nonce_coverage_and_unknown_balance_fail_closed(self):
        x=self.build_input();x['known_transactions'][0]['canonical_block']['response_raw']=json.dumps({'jsonrpc':'2.0','id':self.records[list(self.records)[-1]]['request']['id'],'result':block(100,self.mid,'e','a')},separators=(',',':'))
        x['known_transactions'][0]['canonical_block']['response_sha256']=hashlib.sha256(x['known_transactions'][0]['canonical_block']['response_raw'].encode()).hexdigest()
        with self.assertRaisesRegex(ValueError,'NOT_CANONICAL'):rb.rebuild(x,expected_program_sha256=self.program,actual_program_sha256=self.program)
        x=self.build_input();x['known_transactions']=[]
        with self.assertRaisesRegex(ValueError,'NONCE_COVERAGE'):rb.rebuild(x,expected_program_sha256=self.program,actual_program_sha256=self.program)
        x=self.build_input();self.records[self.ids['balance_latest']]['response_raw']=json.dumps({'jsonrpc':'2.0','id':self.records[self.ids['balance_latest']]['request']['id'],'result':'0x3d5'},separators=(',',':'));self.records[self.ids['balance_latest']]['response_sha256']=hashlib.sha256(self.records[self.ids['balance_latest']]['response_raw'].encode()).hexdigest()
        with self.assertRaisesRegex(ValueError,'BALANCE_DELTA'):rb.rebuild(x,expected_program_sha256=self.program,actual_program_sha256=self.program)
    def test_call_cap_and_previous_proof_replay_fail_closed(self):
        x=self.build_input();x['records']['100']=rec(100,'eth_chainId',[],'0x1237',True);x['new_rpc_count']=0
        x['new_rpc_record_ids']=['100']
        with self.assertRaisesRegex(ValueError,'RPC_COUNT_MISMATCH'):rb.rebuild(x,expected_program_sha256=self.program,actual_program_sha256=self.program)
        x=self.build_input();x['records']['100']=rec(100,'eth_chainId',[],'0x1237',True);x['new_rpc_count']=1;x['new_rpc_record_ids']=['100']
        for j in range(2,50):x['records'][str(100+j)]=rec(100+j,'eth_chainId',[],'0x1237',True)
        x['new_rpc_count']=49;x['new_rpc_record_ids']=[str(100+j) for j in range(1,50)]
        with self.assertRaisesRegex(ValueError,'CAP_EXCEEDED'):rb.rebuild(x,expected_program_sha256=self.program,actual_program_sha256=self.program)
        x=self.build_input();x['prior_daily_proofs'][0]['proof']['proof_sha256']='f'*64
        with self.assertRaisesRegex(ValueError,'PRIOR_CLOSED_DAY_REPLAY_MISMATCH'):rb.rebuild(x,expected_program_sha256=self.program,actual_program_sha256=self.program)
    def test_sender_remaining_cap_counts_records_and_rejects_invalid_counts(self):
        x=self.build_input()
        for j in range(46):x['records'][str(100+j)]=rec(100+j,'eth_syncing',[] ,False,True)
        x['new_rpc_count']=46;x['new_rpc_record_ids']=[str(100+j) for j in range(46)]
        p=rb.rebuild(x,expected_program_sha256=self.program,actual_program_sha256=self.program)
        self.assertEqual((p['new_rpc_count'],p['daily_gas_spent_wei'],p['envelope_spent_through_day_wei']),(46,20,30))
        for invalid in (-1,True,48.0,None):
            y=self.build_input();y['new_rpc_count']=invalid
            with self.subTest(invalid=invalid),self.assertRaisesRegex(ValueError,'NEW_RPC_COUNT_INVALID'):
                rb.rebuild(y,expected_program_sha256=self.program,actual_program_sha256=self.program)
        y=self.build_input();y['new_rpc_count']=1
        with self.assertRaisesRegex(ValueError,'NEW_RPC_COUNT_MISMATCH'):rb.rebuild(y,expected_program_sha256=self.program,actual_program_sha256=self.program)
        y=self.build_input();y['records']['100']=rec(100,'eth_syncing',[],False,False);y['new_rpc_record_ids']=['100']
        with self.assertRaisesRegex(ValueError,'NEW_RPC_RECORD_IDS_MISMATCH'):rb.rebuild(y,expected_program_sha256=self.program,actual_program_sha256=self.program)
        y=self.build_input()
        for j in range(47):y['records'][str(100+j)]=rec(100+j,'eth_syncing',[],False,True)
        y['new_rpc_count']=47;y['new_rpc_record_ids']=[str(100+j) for j in range(47)]
        with self.assertRaisesRegex(ValueError,'SENDER_REMAINING_RPC_CAP_EXCEEDED'):rb.rebuild(y,expected_program_sha256=self.program,actual_program_sha256=self.program)
        y=self.build_input();y['records']['100']=rec(100,'eth_syncing',[],False,False);y['records']['100']['source_class']='sender_new';y['new_rpc_record_ids']=['100']
        with self.assertRaisesRegex(ValueError,'RPC_SOURCE_CLASS_ATTEMPT_MISMATCH'):rb.rebuild(y,expected_program_sha256=self.program,actual_program_sha256=self.program)

class LedgerCarryTests(unittest.TestCase):
    def test_t045_local_nonce_match_needs_no_daily_proof_and_keeps_cumulative_spend(self):
        testroot=ROOT/'test-artifacts';testroot.mkdir(exist_ok=True);d=Path(tempfile.mkdtemp(prefix='t045-ledger-match-',dir=testroot));ledger=nw.NativeWeiLedger(d/'ledger.jsonl')
        p1=nw.BootstrapProof('a'*64,'2026-10-15T00:00:00Z',318,'',0,(),{'historical':'source-sha'},'2026-10-15',100,1000,10**18,318,None,nw.REBUILD_PROGRAM_SHA,True)
        class TestLock:held=True;test_only=True
        lock=TestLock();ledger.initialize(p1,now_utc='2026-10-15T01:00:00Z',latest=318,pending=318,lock_token=lock)
        ledger.append({'event':'reserve','reservation_id':'offline-fixture-reserve','created_utc':'2026-10-15T02:00:00Z','utc_day':'2026-10-15','window_start_utc':nw.WINDOW_START,'nonce':318,'stage':'create','max_cost_wei':1000,'envelope_sha256':'f'*64},lock_token=lock)
        ledger.append({'event':'settle','reservation_id':'offline-fixture-reserve','settled_utc':'2026-10-15T02:00:01Z','actual_fee_wei':250,'reverted':False},lock_token=lock)
        decision=ledger.evaluate(today='2026-10-15',observed_latest=319,observed_pending=319,stage='create',new_cost=1000,balance=10**18)
        self.assertEqual((decision['next_nonce'],decision['day_prior_wei'],decision['envelope_prior_wei']),(319,350,1250))
        with self.assertRaisesRegex(nw.GateError,'EXTERNAL_EOA_NONCE_UNACCOUNTED_UNKNOWN'):
            ledger.evaluate(today='2026-10-15',observed_latest=320,observed_pending=320,stage='create',new_cost=1000,balance=10**18)

    def test_t045_nonce_mismatch_requires_same_day_rebuilt_proof(self):
        testroot=ROOT/'test-artifacts';testroot.mkdir(exist_ok=True);d=Path(tempfile.mkdtemp(prefix='t045-ledger-proof-',dir=testroot));ledger=nw.NativeWeiLedger(d/'ledger.jsonl')
        p1=nw.BootstrapProof('a'*64,'2026-10-15T00:00:00Z',318,'',0,(),{},'2026-10-15',100,1000,10**18,318,None,nw.REBUILD_PROGRAM_SHA,True)
        class TestLock:held=True;test_only=True
        ledger.initialize(p1,now_utc='2026-10-15T01:00:00Z',latest=318,pending=318,lock_token=TestLock())
        stale=nw.BootstrapProof('b'*64,'2026-10-15T00:00:00Z',318,'',0,(),{},'2026-10-15',200,1200,10**18,320,'a'*64,nw.REBUILD_PROGRAM_SHA,True)
        with self.assertRaisesRegex(nw.GateError,'DAILY_PROOF_NOT_CURRENT_OR_COVERING_NONCE'):
            ledger.evaluate(today='2026-10-16',observed_latest=320,observed_pending=320,stage='create',new_cost=1000,balance=10**18,daily_proof=stale)
        current=nw.BootstrapProof('c'*64,'2026-10-16T00:00:00Z',318,'',0,(),{'daily':'new-source-sha'},'2026-10-16',200,1200,10**18,320,'a'*64,nw.REBUILD_PROGRAM_SHA,True)
        decision=ledger.evaluate(today='2026-10-16',observed_latest=320,observed_pending=320,stage='create',new_cost=1000,balance=10**18,daily_proof=current)
        self.assertEqual((decision['day_prior_wei'],decision['envelope_prior_wei']),(200,1200))

    def test_t045_broken_local_hash_chain_blocks_nonce_match_without_proof(self):
        testroot=ROOT/'test-artifacts';testroot.mkdir(exist_ok=True);d=Path(tempfile.mkdtemp(prefix='t045-ledger-broken-',dir=testroot));ledger=nw.NativeWeiLedger(d/'ledger.jsonl')
        p=nw.BootstrapProof('a'*64,'2026-10-15T00:00:00Z',318,'',0,(),{},'2026-10-15',100,1000,10**18,318,None,nw.REBUILD_PROGRAM_SHA,True)
        class TestLock:held=True;test_only=True
        ledger.initialize(p,now_utc='2026-10-15T01:00:00Z',latest=318,pending=318,lock_token=TestLock())
        row=json.loads(ledger.path.read_text());row['snapshot_day_spent_wei']+=1;ledger.path.write_bytes(nw.canonical_json(row)+b'\n')
        with self.assertRaisesRegex(nw.GateError,'EVENT_HASH_CHAIN_INVALID'):
            ledger.evaluate(today='2026-10-15',observed_latest=318,observed_pending=318,stage='create',new_cost=1000,balance=10**18)

    def test_production_ledger_reader_carries_daily_and_window_spend(self):
        testroot=ROOT/'test-artifacts';testroot.mkdir(exist_ok=True);d=Path(tempfile.mkdtemp(prefix='rh-native-carry-',dir=testroot));ledger=nw.NativeWeiLedger(d/'ledger.jsonl')
        p1=nw.BootstrapProof('a'*64,'2026-10-15T00:00:00Z',318,'',0,(),{},'2026-10-15',100,1000,10**18,318,None,nw.REBUILD_PROGRAM_SHA,True)
        class TestLock:held=True;test_only=True
        ledger.initialize(p1,now_utc='2026-10-15T01:00:00Z',latest=318,pending=318,lock_token=TestLock())
        with self.assertRaisesRegex(nw.GateError,'EXTERNAL_EOA_NONCE_UNACCOUNTED_UNKNOWN'):
            ledger.evaluate(today='2026-10-15',observed_latest=319,observed_pending=319,stage='create',new_cost=1,balance=10**18)
        p2=nw.BootstrapProof('b'*64,'2026-10-16T00:00:00Z',318,'',0,(),{},'2026-10-16',250,1250,10**18,318,'a'*64,nw.REBUILD_PROGRAM_SHA,True)
        ledger.apply_daily_proof(p2,lock_token=TestLock())
        decision=ledger.evaluate(today='2026-10-16',observed_latest=318,observed_pending=318,stage='create',new_cost=1000,balance=nw.NATIVE_FLOOR+1000,daily_proof=p2)
        self.assertEqual((decision['day_prior_wei'],decision['envelope_prior_wei']),(250,1250))
        p3=nw.BootstrapProof('c'*64,'2026-10-17T00:00:00Z',318,'',0,(),{},'2026-10-17',5,1300,10**18,318,'b'*64,nw.REBUILD_PROGRAM_SHA,True)
        ledger.apply_daily_proof(p3,lock_token=TestLock())
        d3=ledger.evaluate(today='2026-10-17',observed_latest=318,observed_pending=318,stage='create',new_cost=1000,balance=nw.NATIVE_FLOOR+1000,daily_proof=p3)
        self.assertEqual((d3['day_prior_wei'],d3['envelope_prior_wei']),(5,1300))
        tampered=Path(tempfile.mkdtemp(prefix='rh-native-tamper-',dir=ROOT/'test-artifacts'))/'ledger.jsonl'
        rows=[json.loads(line) for line in (d/'ledger.jsonl').read_text().splitlines()]
        rows[0]['snapshot_envelope_spent_wei']+=1
        with tampered.open('xb') as f:f.write(b'\n'.join(nw.canonical_json(row) for row in rows)+b'\n')
        with self.assertRaisesRegex(nw.GateError,'EVENT_HASH_CHAIN'):nw.NativeWeiLedger(tampered)._load()
    def test_ledger_reader_rejects_missing_torn_old_and_nonce_gap(self):
        d=Path(tempfile.mkdtemp(prefix='rh-native-negative-',dir=ROOT/'test-artifacts'));l=nw.NativeWeiLedger(d/'missing.jsonl')
        with self.assertRaisesRegex(nw.GateError,'NEEDS_BOOTSTRAP'):l.evaluate(today='2026-10-15',observed_latest=318,observed_pending=318,stage='create',new_cost=1,balance=10**18)
        l.path.write_bytes(b'{"schema":"torn"}')
        with self.assertRaisesRegex(nw.GateError,'TORN_NOT_ZERO'):l._load()
        l.path.write_bytes(b'{"schema":"rh-native-wei-ledger/v1","seq":0,"event":"bootstrap","deployer":"'+nw.EOA.encode()+b'"}\n')
        with self.assertRaisesRegex(nw.GateError,'GENESIS_OR_SCHEMA'):l._load()

    def test_create_production_coordinator_and_ledger_reader_block_old_torn_ledger_pre_factory(self):
        import create_entrypoint as ce
        d=Path(tempfile.mkdtemp(prefix='rh-native-coordinator-',dir=ROOT/'test-artifacts')); ledger_path=d/'ledger.jsonl';ledger_path.write_bytes(b'{"partial":true}')
        code_resp=json.loads((ROOT/'root-preflight-evidence/remote-evidence/harness-audit/rpc-07-resp.raw').read_text())['result']
        class Rpc:
            def __init__(self): self.n=0
            def call(self,m,p):
                self.n+=1
                if m=='eth_chainId':return '0x1237'
                if m=='eth_syncing':return False
                if m=='eth_getBlockByNumber':return {'number':'0x100','hash':'0x'+'11'*32,'baseFeePerGas':'0x1000000','timestamp':'0x69000000'}
                if m=='eth_getTransactionCount':return '0x13e'
                if m=='eth_getBalance':return hex(2_000_000_000_000_000)
                if m=='eth_getCode':return code_resp
                if m=='eth_estimateGas':return '0x30e410'
                raise AssertionError(m)
            def latest_scope(self,limit=8):return self
        class Bundle:
            def verify(self):return {'mock':True}
        class Qualification:
            def check(self,stage):return {'state':'BLOCKED','reasons':['unit fixture']}
        called=[]; rpc=Rpc();co=ce.CreateCoordinator(bootstrap=nw.BootstrapProof.mock_for_tests(),bundle=Bundle(),ledger=nw.NativeWeiLedger(ledger_path),lock_path=d/'never-lock',stop_union=ce.StopUnion(paths=(d/'absent',)),qualification=Qualification(),authorization_path=None,signer_factory=lambda:called.append('factory'),submit_transport=None,source_runtime_path=ROOT/'runtime.bin',initcode_path=ROOT/'initcode.bin',now=lambda:'2026-10-15T04:00:00Z')
        result=co.run(mode='readonly',out=d,rpc=rpc,stage='create')
        self.assertEqual(result['status'],'BLOCKED_DATA_GATES');self.assertFalse(result['data_gates_pass']);self.assertFalse(result['signer_factory_called']);self.assertEqual(called,[])
        self.assertIn('LEDGER_MISSING_OR_TORN_NOT_ZERO',result['data_gates']['ledger_reason'])
