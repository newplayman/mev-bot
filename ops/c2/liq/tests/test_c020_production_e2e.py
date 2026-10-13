"""Real C020 production pipeline; only sidecar socket input, RPC and signing are simulated.
The positive test keeps the immutable 30-second cadence and wall/monotonic clocks.
"""
import importlib.util
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
from types import SimpleNamespace

import pytest
from eth_utils import keccak

ROOT=Path(__file__).resolve().parents[4]
sys.path.insert(0,str(ROOT))
ACCEPTED=ROOT/'scripts/liq_wsnet/r028_trigger_runner.py'
sys.path.insert(0,str(ACCEPTED.parents[2]))
from scripts.liq_wsnet import r011_send_prepare as r011
spec=importlib.util.spec_from_file_location('c020_e2e_controller',ROOT/'ops/c2/liq/c020_controller.py')
c=importlib.util.module_from_spec(spec);sys.modules[spec.name]=c;spec.loader.exec_module(c)
INPUTS=Path('/Volumes/My Passport/Local-Migrations/codex-t2/liq/C020-R3-root-staging')
EOA='0xb9848821eEFfeec00f0Ca06ec3155F6f2B9FA91A'

GOLDEN=Path(__file__).with_name('fixtures-c024-golden-event.json')
SIDECAR='''#!PYTHON
import json,socket,time,sys,os,signal
cfg=json.load(open(sys.argv[2])); reg=json.load(open(cfg['registry'])); reg=reg.get('trusted_router_selectors',reg); router=next(iter(reg)); selector=reg[router][0]
s=socket.socket(socket.AF_UNIX,socket.SOCK_STREAM);s.bind(cfg['socket_path']);s.listen(1);p,_=s.accept()
golden=json.load(open(os.environ['C020_GOLDEN_FIXTURE']));seq=0
while True:
 seq+=1
 mn=time.monotonic_ns();wn=time.time_ns()
 heartbeat={'protocol_version':1,'kind':'heartbeat','seq':seq,'recv_monotonic_ns':mn,'recv_wall_ns':wn}
 event={**golden,'protocol_version':1,'kind':'event','seq':seq,'recv_monotonic_ns':mn,'recv_wall_ns':wn,'decode_monotonic_ns':mn,'ordinal':0,'frame_ordinal':seq-1,'tx_ordinal':0}
 if os.environ.get('C020_MISSING_RAW_TX'): event.pop('raw_tx',None)
 p.sendall((json.dumps(heartbeat)+'\\n'+json.dumps(event)+'\\n').encode());time.sleep(.5)
'''

class Node:
    def __init__(self,mode):
        self.mode=mode;self.nonce=256;self.balance=10**18;self.receipts={};self.blocks={};self.head=1000
        self.signed=[];self.broadcasts=[];self.calls=[];self.route_calls=[];self.preflights=0;self.lock=threading.Lock()
    def receipt(self,h,own=False):
        if h not in self.receipts:
            self.head+=1;n=self.head;bh='0x'+hashlib.sha256(str(n).encode()).hexdigest()
            rec={'transactionHash':h,'blockNumber':hex(n),'blockHash':bh,'transactionIndex':'0x0','status':'0x1','from':EOA,'to':EOA,'gasUsed':hex(21000),'gasUsedForL1':'0x0','effectiveGasPrice':hex(1000000),'logs':[]}
            self.receipts[h]=rec;self.blocks[n]={'number':hex(n),'hash':bh,'transactions':[{'hash':h,'from':EOA,'to':EOA,'value':'0x0','input':'0x'}],'baseFeePerGas':hex(1000000)}
        return self.receipts[h]

class Signer:
    address=EOA
    def __init__(self,node):self.node=node
    def sign_transaction(self,tx):
        assert tx['to'].lower()==EOA.lower() and tx['value']==0 and tx['data']=='0x' and tx['chainId']==4663
        self.node.signed.append(tx.copy());return SimpleNamespace(raw_transaction=b'fake-probe-signature'+int(tx['nonce']).to_bytes(8,'big'))

OriginalTransport=r011.JsonRpcTransport
class FakeTransport(OriginalTransport):
    node=None
    def __init__(self,*_a,**_kw):
        self.connections={};self.connection_state={};self._metadata_local=threading.local();self.call_metadata={}
    def prepare_send(self,route,deadline=None):
        self._set_metadata({'socket_alive':True,'connection_reused':True,'warm_seconds':2.0});return 0.0
    def call(self,route,method,params,**_kw):
        node=self.node;node.calls.append(method);node.route_calls.append((method,route['endpoint']))
        key=self._endpoint_key(route['endpoint'])
        if key not in self.connections:
            sock=SimpleNamespace(fileno=lambda:123)
            self.connections[key]=SimpleNamespace(sock=sock,close=lambda:None)
            self.connection_state[key]={'socket_identity':self._socket_identity(sock),'warmed_at':time.monotonic()-2}
        if method=='eth_chainId':
            node.preflights+=1
            if route.get('read_methods') is False:return r011._EXPECTED_SEND_ONLY_400
            return hex(1 if node.mode=='preflight' else 4663)
        if method=='eth_getCode':return '0x'
        if method=='eth_getTransactionCount':
            if node.mode=='send_nonce_mismatch' and route['endpoint']=='https://rpc.mainnet.chain.robinhood.com' and params[1]=='latest':return hex(node.nonce-1)
            return hex(node.nonce)
        if method=='eth_estimateGas':return hex(21000)
        if method=='eth_getBalance':return hex(node.balance)
        if method=='eth_blockNumber':return hex(node.head)
        if method=='eth_getBlockByNumber':
            if params[0]=='latest':return {'number':hex(node.head),'hash':'0x'+'ab'*32,'baseFeePerGas':hex(1000000),'transactions':[]}
            return node.blocks[int(params[0],16)]
        if method=='eth_sendRawTransaction':
            assert route['endpoint']=='https://rpc.mainnet.chain.robinhood.com'
            raw=bytes.fromhex(params[0][2:]);nonce=int.from_bytes(raw[-8:],'big');assert nonce==node.nonce
            h='0x'+keccak(raw).hex();node.broadcasts.append({'nonce':nonce,'tx_hash':h,'at_ns':time.monotonic_ns()})
            node.nonce+=1;node.balance-=21000*1000000;node.receipt(h,True);return h
        if method=='eth_getTransactionReceipt':return node.receipt(params[0])
        raise AssertionError('unexpected fake RPC method '+method)

def package_command(argv,**kw):
    if argv[0]=='ps':return subprocess.CompletedProcess(argv,0,'unattended-upgr\n','')
    if argv[0]=='pgrep':return subprocess.CompletedProcess(argv,1,'0\n' if '-fc' in argv else '','')
    return subprocess.CompletedProcess(argv,1,'','')

@pytest.fixture
def campaign(monkeypatch):
    def make(mode='positive'):
        short=Path('/Volumes/My Passport/Local-Migrations/t');short.mkdir(exist_ok=True)
        d=Path(tempfile.mkdtemp(prefix='c20-',dir=short));node=Node(mode);FakeTransport.node=node
        monkeypatch.setattr(r011,'JsonRpcTransport',FakeTransport)
        # Patch only the key-loading/signature boundary in every SHA-verified module import.
        orig=c.importlib.util.spec_from_file_location
        def signed_spec(name,location,*a,**kw):
            sp=orig(name,location,*a,**kw)
            if Path(location).resolve()==ACCEPTED.resolve():
                load=sp.loader.exec_module
                def execute(mod):
                    load(mod);mod.R011CProductionAdapter.load_signer=lambda _self:Signer(node)
                sp.loader.exec_module=execute
            return sp
        monkeypatch.setattr(c.importlib.util,'spec_from_file_location',signed_spec)
        binary=d/'sidecar';binary.write_text(SIDECAR.replace('PYTHON',sys.executable,1));binary.chmod(0o700)
        registry=d/'registry.json';registry.write_bytes((INPUTS/'registry.json').read_bytes())
        evidence=d/'evidence.json';evidence.write_bytes((INPUTS/'target-pool-evidence.json').read_bytes())
        fund=json.loads((INPUTS/'r028-live-config.template.json').read_text())
        fund.update(starting_nonce=256,eth_usd_asof_utc=__import__('datetime').datetime.now(__import__('datetime').timezone.utc).isoformat(),eth_usd_max_age_seconds=3600,
                    target_pool_evidence_path=str(evidence),target_pool_evidence_sha256=c.sha256(evidence),run_timeout_seconds=900,max_triggers=20)
        fund['route_arms']=['rh_official']
        fund['c020_batch_policy']={'route_arms':['rh_official']}
        fund['canonical_rpc']={'endpoint':'https://robinhood-mainnet.g.alchemy.com/v2','auth':{'type':'none'}}
        fp=d/'fund.json';fp.write_text(json.dumps(fund))
        carry=d/'carry.jsonl';carry.write_text('')
        ledger=d/'ledger.json';ledger.write_text(json.dumps({'source_journal':{'path':str(carry),'sha256':c.sha256(carry)},'coverage_complete':True,'through_utc':time.strftime('%Y-%m-%dT00:00:00Z',time.gmtime()),'today_settled_usd':'0','cumulative_settled_usd':'0'}))
        journal=d/'journal.jsonl'
        journal.write_text(json.dumps({'run_id':'c020-c027-batch1-20261012T1615Z',
          'task_run_id':'c020-c027-batch1-20261012T1615Z','status':'RECONCILED_NOT_ONCHAIN',
          'nonce':256,'tx_hash':'0x'+'ab'*32,'spend_usd':'0',
          'timestamp_utc':__import__('datetime').datetime.now(__import__('datetime').timezone.utc).isoformat(),
          'utc_date':time.strftime('%Y-%m-%d',time.gmtime()),'reconciliation_evidence':{'status':'PASS'}})+'\n')
        if mode=='budget':
            journal.write_text(json.dumps({'task_run_id':'prior-20261012T000000Z','status':'SETTLED','nonce':1,'spend_usd':'1.01','timestamp_utc':__import__('datetime').datetime.now(__import__('datetime').timezone.utc).isoformat(),'utc_date':time.strftime('%Y-%m-%d',time.gmtime())})+'\n')
        config={'runner_path':str(ACCEPTED),'sidecar_binary':str(binary),'sidecar_sha256':c.sha256(binary),'registry_path':str(registry),'target_pool_evidence_path':str(evidence),
                'record_root':str(d/'raw'),'feed_lock_path':str(d/'feed.lock'),'wallet_lock_path':str(d/'wallet.lock'),'probe_stop_stat_path':str(d/'PROBE_STOP'),
                'shared_budget_ledger_path':str(ledger),'shared_journal_path':str(journal),'fund_config_path':str(fp),'preflight_proof_path':str(d/'preflight.json'),
                'task_run_id':'c020-e2e-20261012T080000Z','dpkg_lock_path':str(d/'dpkg.lock'),'notify_spool':str(d/'notify.jsonl'),'batch_deadline_seconds':1800}
        Path(config['dpkg_lock_path']).touch()
        monkeypatch.setenv('FEED_CONN_LEDGER',str(d/'host-feed-ledger.json'))
        monkeypatch.setenv('C020_GOLDEN_FIXTURE',str(GOLDEN))
        if mode=='missing_raw':monkeypatch.setenv('C020_MISSING_RAW_TX','1')
        backend=c.ProductionBackend(config,command=package_command)
        return d,node,backend
    return make

def run_campaign(d,node,backend,mode):
    batch=c.build_plan()[0];source=None;runner=None
    try:
        route_rows=backend.validate_dispatch_routes([batch])
        assert len(route_rows)==20 and all(row['status']=='PASS' and
            row['route_arms']==row['dispatch_routes']==['rh_official'] for row in route_rows)
        backend.check_probe_stop_and_budget()
        source=backend.start_single_feed_and_recorder('2026-10-13T01:15:00Z')
        if mode=='stop':Path(backend.c['probe_stop_stat_path']).touch()
        if mode=='reader':
            source.segment['conn'].shutdown(2)
            for _ in range(100):
                if source.error:break
                time.sleep(.01)
            assert source.error
        if mode=='missing_raw':
            for _ in range(100):
                if source.error:break
                time.sleep(.01)
            assert source.error
        prepared=backend.prepare_fund_subrun(batch,feed=source)
        runner=c.build_accepted_runner(ACCEPTED,batch,config=prepared['config'],target_pool=prepared['target_pool'],adapter=c.GuardedFundAdapter(prepared['adapter'],backend.check_probe_stop_and_budget),trigger_source=source,journal=prepared['journal'])
        result=backend.execute_fund_subrun(runner,batch,feed=source)
        backend.finish_fund_subrun(batch,runner)
        backend.notify({'event':'C020_BATCH_COMPLETE','batch':'batch1','receipt':result})
        return result
    finally:
        if runner is not None:
            backend.finish_fund_subrun(batch,runner)
            runner.executor.shutdown(wait=True,cancel_futures=True)
        else:backend.abort_fund_preparation()
        if source is not None:backend.stop_owned_feed_through_gate(source)

@pytest.mark.parametrize('mode',['stop','reader','missing_raw','budget','preflight','send_nonce_mismatch'])
def test_production_e2e_negative_stops_before_signature(campaign,mode):
    d,node,backend=campaign(mode)
    expected={'stop':'PROBE_STOP','reader':'reader UNKNOWN','missing_raw':'feed reader UNKNOWN','budget':'hard cap','preflight':'preflight mismatch','send_nonce_mismatch':'rh_official pending/latest nonce mismatch'}[mode]
    if mode=='missing_raw':
        with pytest.raises(Exception,match=expected):c.C020Controller(backend,ACCEPTED,batch_ids=('batch1',)).run()
        blocked=json.loads(Path(backend.c['notify_spool']).read_text())
        assert blocked['event']=='C020_BLOCKED' and blocked['reason']=='C020Blocked'
    else:
        with pytest.raises(Exception,match=expected):run_campaign(d,node,backend,mode)
    assert node.signed==[] and node.broadcasts==[]
    assert Path(backend.c['notify_spool']).exists() is (mode=='missing_raw')
    assert backend._wallet_fd is None


def test_production_e2e_20_settled_canonical_notify_real_cadence(campaign):
    d,node,backend=campaign();started=time.monotonic()
    result=run_campaign(d,node,backend,'positive')
    rows=[json.loads(x) for x in Path(backend.c['shared_journal_path']).read_text().splitlines()]
    settled=[x for x in rows if x['status']=='SETTLED']
    assert any(x['status']=='RECONCILED_NOT_ONCHAIN' and x['nonce']==256 for x in rows)
    assert len(settled)==20 and len(node.broadcasts)==20 and len(node.signed)==20
    assert [x['nonce'] for x in settled]==list(range(256,276))
    assert all(b['at_ns']-a['at_ns']>=30_000_000_000 for a,b in zip(node.broadcasts,node.broadcasts[1:]))
    assert node.nonce==276 and node.balance==10**18-20*21000*1000000
    assert result['canonical_confirmation']['latest_nonce']==276 and result['canonical_confirmation']['pending_nonce']==276
    assert result['canonical_confirmation']['balance_wei']==str(node.balance)
    assert result['canonical_confirmation']['estimate_gas']==21000
    assert node.preflights>=8 and 'eth_getTransactionReceipt' in node.calls and 'eth_getBlockByNumber' in node.calls
    assert ('eth_getTransactionCount','https://rpc.mainnet.chain.robinhood.com') in node.route_calls
    spool=json.loads(Path(backend.c['notify_spool']).read_text())
    assert spool['event']=='C020_BATCH_COMPLETE' and spool['receipt']['settled']==20
    assert backend._wallet_fd is None
    assert not list(Path(backend.c['record_root']).rglob('c020-trigger-spill.bin'))
    proof={'fixture_dir':str(d),'settled':20,'nonce':276,'gas_wei':str(20*21000*1000000),'elapsed_seconds':time.monotonic()-started,'real_clock':True,'real_cadence_seconds':30,'spool':spool}
    (d/'e2e-proof.json').write_text(json.dumps(proof,indent=2))
    print('C020_E2E_PROOF',d/'e2e-proof.json',flush=True)


def test_real_golden_sidecar_raw_tx_builds_calldata_without_persisting_it(tmp_path):
    runtime,modules=c.load_approved_runtime(); golden=json.loads(GOLDEN.read_text())
    raw=bytes.fromhex(golden['raw_tx'][2:]); to,calldata,_=modules['r028_feed_provider'].signed_tx_fields(raw)
    row=dict(golden); row.update(protocol_version=1,kind='event',from_=runtime.recover_sender(golden['raw_tx'],golden['tx_hash']))
    row['from']=row.pop('from_'); row.update(seq=1,ordinal=0,recv_wall_ns=time.time_ns(),recv_monotonic_ns=time.monotonic_ns())
    row['to']=to; row.pop('calldata',None); row['selector']=golden['selector']
    sock_r,sock_w=__import__('socket').socketpair(); sock_w.sendall((json.dumps(row)+'\n').encode()); sock_w.shutdown(1)
    records=__import__('queue').Queue(); failure=[]; stats={'dropped_messages':0,'calldata_parse_failures':0}
    runtime.read_sidecar(sock_r,records,failure,threading.Event(),check_clock_freshness=False,stats=stats)
    kind,_,decoded=records.get_nowait(); sock_r.close(); sock_w.close()
    assert kind=='event' and decoded['to']==to and decoded['calldata']==calldata
    assert decoded['selector']==calldata[:10].lower() and 'raw_tx' not in decoded
    assert stats['calldata_parse_failures']==0
    out=tmp_path/'recorder'; rec=modules['r046_recorder'].R046Recorder(out,min_free_bytes=0)
    rec.heartbeat(decoded['seq']); rec.accept(decoded); rec.close()
    import gzip
    saved=json.loads(gzip.open(next(out.glob('*.gz')),'rt').readline())
    assert 'calldata' not in saved and 'raw_tx' not in saved


def test_event_without_raw_tx_stops_reader_and_contract_creation_only_counts_parse_failure():
    runtime,_=c.load_approved_runtime(); sock_r,sock_w=__import__('socket').socketpair()
    missing={'protocol_version':1,'kind':'event','seq':1,'ordinal':0,'tx_hash':'0x'+'11'*32,'recv_wall_ns':time.time_ns(),'recv_monotonic_ns':time.monotonic_ns()}
    sock_w.sendall((json.dumps(missing)+'\n').encode()); sock_w.shutdown(1)
    failure=[]; runtime.read_sidecar(sock_r,__import__('queue').Queue(),failure,threading.Event(),check_clock_freshness=False)
    assert failure and 'required raw_tx missing' in str(failure[0]); sock_r.close(); sock_w.close()


def test_golden_feed_events_before_arm_are_counted_once_and_new_seq_is_consumed():
    runtime,_=c.load_approved_runtime()
    golden=json.loads(GOLDEN.read_text())
    source=object.__new__(c.R046SharedTriggerSource)
    source.triggers=c.TransientTriggerQueue(8); source._trigger_lock=threading.Lock()
    source.latest_seen_seq=8394; source._armed_seq=0; source._prearm_late_dropped=0
    source.triggers.put_nowait({**golden,'seq':8394})
    armed_seq,count=source.arm_sequence()
    assert armed_seq==8394 and count==1 and source.triggers.metrics()['dropped_messages']==0
    fresh={**golden,'seq':8395}; source.triggers.put_nowait(fresh)
    assert source.next_event(time.monotonic()+0.1)['seq']==8395
    assert source._prearm_late_dropped==0

    from eth_account import Account
    account=Account.create(); tx={'chainId':4663,'nonce':1,'value':0,'gas':60000,'gasPrice':1000000,'data':'0x1234'}
    raw=bytes(account.sign_transaction(tx).raw_transaction); h='0x'+keccak(raw).hex()
    event={'protocol_version':1,'kind':'event','seq':1,'ordinal':0,'tx_hash':h,'raw_tx':'0x'+raw.hex(),'to':None,'selector':'0x12345678','calldata_length':4,'tx_type_evidence':'signed_tx_type_2',
           'recv_wall_ns':time.time_ns(),'recv_monotonic_ns':time.monotonic_ns()}
    stream={'protocol_version':1,'kind':'heartbeat','seq':1,'recv_wall_ns':time.time_ns(),'recv_monotonic_ns':time.monotonic_ns()}
    sock_r,sock_w=__import__('socket').socketpair(); sock_w.sendall((json.dumps(stream)+'\n'+json.dumps(event)+'\n').encode()); sock_w.shutdown(1)
    rows=__import__('queue').Queue(); failure=[]; stats={'dropped_messages':0,'calldata_parse_failures':0}
    runtime.read_sidecar(sock_r,rows,failure,threading.Event(),check_clock_freshness=False,stats=stats)
    assert rows.qsize()==2 and stats['calldata_parse_failures']==1
    assert rows.get_nowait()[0]=='heartbeat'; _,_,failed=rows.get_nowait()
    assert failed['kind']=='event' and failed['selector']=='0x' and failed['to'] is None
    assert failed['tx_type_evidence']=='contract_creation_signed_tx' and 'calldata' not in failed
    sock_r.close(); sock_w.close()
