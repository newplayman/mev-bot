from __future__ import annotations
import importlib.util, json, queue, threading, hashlib
import time
from pathlib import Path
import pytest

ROOT=Path(__file__).resolve().parents[4]
MOD=ROOT/'ops/c2/liq/c020_controller.py'
spec=importlib.util.spec_from_file_location('c020_controller',MOD)
c=importlib.util.module_from_spec(spec)
import sys
sys.modules[spec.name]=c
spec.loader.exec_module(c)
ACCEPTED_PATH=ROOT/'scripts/liq_wsnet/r028_trigger_runner.py'

class FakeBackend:
    def __init__(self, *, busy_at=None, stop_at=None, stop_gate_call=None, unknown_budget_at=None, cancel=False):
        self.feed_checks=0; self.os_checks=0; self.leases=0; self.feed_starts=0; self.send_runs=0
        self.busy_at=busy_at; self.stop_at=stop_at; self.unknown_budget_at=unknown_budget_at
        self.stop_gate_call=stop_gate_call; self.gate_calls=0; self.fund_calls={'key':0,'sign':0,'send':0}
        self.cancel=cancel; self.released=False; self.events=[]; self.shared_journal=[]
        self.rehearsal=False; self.gates=[]; self.flow=[]
    def record_gate(self,name,expected,actual,status='PASS'):
        self.gates.append({'name':name,'expected':expected,'actual':actual,'status':status})
    def verify_shared_journal_unchanged(self): return 'unchanged'
    def validate_dispatch_routes(self,plan):
        self.flow.append('validate_dispatch_routes')
        return [{'batch':b['id'],'trigger':i,'route_arms':[route],
                 'dispatch_routes':[route],'status':'PASS'}
                for b in plan for i,route in enumerate(b['routes'],1)]
    def check_feed_processes_and_lock(self): self.flow.append('check_feed_processes_and_lock'); self.feed_checks+=1; assert self.feed_starts==0
    def check_unattended_gate(self):
        self.flow.append('check_unattended_gate')
        self.os_checks+=1
        if self.busy_at==self.os_checks: raise c.C020Blocked('unattended process gate busy: 1')
        return {'count':0}
    def check_probe_stop_and_budget(self):
        self.flow.append('check_probe_stop_and_budget')
        self.gate_calls+=1
        if self.stop_gate_call==self.gate_calls: raise c.C020Blocked('PROBE_STOP during protected fund call')
        if self.stop_at==self.send_runs+1: raise c.C020Blocked('PROBE_STOP exists')
        if self.unknown_budget_at==self.send_runs+1: raise c.C020Blocked('shared budget UNKNOWN')
    def start_single_feed_and_recorder(self, deadline_utc):
        self.flow.append('start_single_feed_and_recorder')
        self.feed_starts+=1; self.feed={'id':'one-shared-feed','recording':True,'deadline':deadline_utc}; return self.feed
    def prepare_fund_subrun(self,batch,*,feed):
        self.flow.append('prepare_fund_subrun')
        assert feed is self.feed
        assert self.leases==0 # no cross-batch wallet lease is retained
        self.leases+=1
        backend=self
        class FakeFundAdapter:
            def load_signer(self): backend.fund_calls['key']+=1; return object()
            def sign(self,*_a): backend.fund_calls['sign']+=1; return b'fake-signed', '0x'+'11'*32
            def send(self,*_a): backend.fund_calls['send']+=1; return {'ack':'fake'}
        return {'config':{'gas_limit':21000,'gas_hard_limit':21000,'starting_nonce':257,
                          'route_arms':['rh_official','blockrazor_us']},'target_pool':'0x'+'11'*20,
                'adapter':FakeFundAdapter(),'journal':self.shared_journal,'trigger_source':feed}
    def execute_fund_subrun(self,runner,batch,*,feed):
        self.flow.append('execute_fund_subrun')
        assert feed is self.feed and runner.max_triggers==20
        assert runner.config['route_arms']==batch['routes'] and runner.config['delay_arms_ms']==batch['delays_ms']
        self.send_runs+=1
        if self.cancel: raise KeyboardInterrupt('fake SIGINT')
        signer=runner.adapter.load_signer()
        raw,txhash=runner.adapter.sign(signer,0)
        ack=runner.adapter.send(batch['routes'][0],raw,txhash,0)
        assert ack['ack']=='fake'
        row={'batch':batch['id'],'n':batch['n'],'feed_connections':self.feed_starts,
             'journal':'shared-journal','lease_busy_during_send':self.leases,'status':'SETTLED'}
        self.shared_journal.append(row); return row
    def finish_fund_subrun(self,batch,runner):
        self.flow.append('finish_fund_subrun')
        self.leases-=1
    def keep_recording_until(self,deadline_utc,*,feed,hourly_gate):
        assert feed is self.feed and deadline_utc==feed['deadline']; hourly_gate(); self.events.append('recording_deadline')
    def stop_owned_feed_through_gate(self,feed): assert feed is self.feed; self.released=True
    def notify(self,event): self.events.append(event)

def test_full_fake_controller_one_feed_three_batches_four_cells(tmp_path,monkeypatch):
    backend=FakeBackend()
    result=c.C020Controller(backend,ACCEPTED_PATH).run()
    assert result['status']=='COMPLETE' and result['feed_connections']==1
    assert [x['receipt']['n'] for x in result['batches']]==[20,20,20]
    cells={(r,d):0 for r in ('rh_official','blockrazor_us') for d in (0,8)}
    for b in c.build_plan():
        for r,d in zip(b['routes'],b['delays_ms']): cells[r,d]+=1
    assert cells=={('rh_official',0):30,('rh_official',8):10,('blockrazor_us',0):10,('blockrazor_us',8):10}
    assert backend.feed_starts==1 and len(backend.shared_journal)==3 and backend.leases==0
    assert backend.os_checks>=5 and backend.events[-1]=='recording_deadline'
    nonce_gate=next(g for g in backend.gates if g['name']=='fresh preflight, evidence, nonce and budget bindings')
    assert nonce_gate['expected']=='PASS; key unopened; nonce bound to current RH pending/latest'
    assert 'nonce 256 available' not in nonce_gate['expected']
    assert json.loads(nonce_gate['actual'])['current_nonce']==257

def test_batch_selection_allows_only_named_accepted_batch_ids_and_defaults_unchanged():
    one=FakeBackend()
    result=c.C020Controller(one,ACCEPTED_PATH,batch_ids=('batch1',)).run()
    assert result['status']=='COMPLETE'
    assert [x['batch'] for x in result['batches']]==['batch1']
    assert [x['receipt']['n'] for x in result['batches']]==[20]
    invalid=FakeBackend()
    with pytest.raises(c.C020Blocked,match='unique accepted batch IDs'):
        c.C020Controller(invalid,ACCEPTED_PATH,batch_ids=('batch1','batch1')).run()
    assert invalid.feed_starts==0

def test_rehearse_matches_activate_gate_sequence_and_never_signs_or_sends():
    live=FakeBackend(); c.C020Controller(live,ACCEPTED_PATH,batch_ids=('batch1',)).run()
    rehearsal=FakeBackend(); rehearsal.rehearsal=True
    result=c.C020Controller(rehearsal,ACCEPTED_PATH,batch_ids=('batch1',)).run()
    execute_index=live.flow.index('execute_fund_subrun')
    assert rehearsal.flow[:execute_index]==live.flow[:execute_index]
    assert 'execute_fund_subrun' not in rehearsal.flow
    assert result['status']=='REHEARSAL_READY'
    assert result['dispatch_route_comparison']
    assert len(result['dispatch_route_comparison'])==20
    assert all(row['route_arms']==row['dispatch_routes']==['rh_official']
               and row['status']=='PASS' for row in result['dispatch_route_comparison'])
    assert rehearsal.flow.index('validate_dispatch_routes') < rehearsal.flow.index('start_single_feed_and_recorder')
    assert rehearsal.fund_calls=={'key':0,'sign':0,'send':0} and rehearsal.send_runs==0
    assert rehearsal.released and result['signing'] is False and result['broadcast'] is False

def test_rehearsal_readonly_journal_preserves_shared_sha_and_rejects_append(tmp_path):
    import hashlib
    path=tmp_path/'shared.jsonl'
    path.write_text(json.dumps({'run_id':'c020-c027-batch1-20261012T1615Z','nonce':256,
        'status':'RECONCILED_NOT_ONCHAIN','spend_usd':'0'})+'\n')
    before=hashlib.sha256(path.read_bytes()).hexdigest()
    journal=c.ReadOnlyR028Journal(path,'c020-rehearsal',prior_spent=0,cumulative_spent=0,today_trigger_count=0)
    with pytest.raises(c.C020Blocked,match='read-only'): journal.append({'status':'INTENT'})
    journal.close()
    assert hashlib.sha256(path.read_bytes()).hexdigest()==before

def test_rehearsal_arm_and_prearm_drain_uses_received_golden_trigger_only():
    class Recorder: transaction_count=1
    class Source:
        recorder=Recorder(); error=None; segment=None
        def __init__(self): self.triggers=type('TriggerBox',(),{'queue':queue.Queue()})(); self.triggers.queue.put({'seq':12})
        def arm_sequence(self):
            with self.triggers.queue.mutex:
                n=len(self.triggers.queue.queue); self.triggers.queue.queue.clear()
            return 12,n
    backend=c.ProductionBackend({'runner_path':str(ACCEPTED_PATH)}); source=Source()
    result=backend.rehearse_arm_and_drain(source)
    assert result=={'armed_seq':12,'drained':1}
    assert [g['name'] for g in backend.gates]==['ARM sequence cutoff','PRE_ARM_DRAIN']
    assert all(g['status']=='PASS' for g in backend.gates)

def test_gate_report_never_serializes_auth_reference_from_prepared_config():
    backend=FakeBackend()
    auth_ref='/private/reference/must-not-print'
    prepared={'config':{'canonical_rpc':{'auth':{'type':'bearer_file','path':auth_ref}}},
              'adapter':object(),'journal':object(),'target_pool':'pool'}
    c._checked_gate(backend,'fresh preflight, evidence, nonce and budget bindings','PASS',lambda:prepared)
    assert auth_ref not in json.dumps(backend.gates)
    assert backend.gates[0]['actual'].startswith('{"adapter_type"')

def test_verify_v2_pins_python_runtime_dependencies(tmp_path):
    import shutil
    approved=tmp_path/'ops/c2/liq/c020_approved_v2'; approved.mkdir(parents=True)
    for name in c.V2_SHAS:
        shutil.copyfile(c.APPROVED/name,approved/name)
    for name in c.RUNTIME_DEPENDENCY_SHAS:
        target=tmp_path/name; target.parent.mkdir(parents=True,exist_ok=True)
        shutil.copyfile(ROOT/name,target)
    verified=c.verify_v2(approved)
    assert all(verified[name]==sha for name,sha in c.RUNTIME_DEPENDENCY_SHAS.items())
    (tmp_path/'tools/feed_recorder.py').write_text('changed')
    with pytest.raises(c.C020Blocked,match='runtime dependency'):
        c.verify_v2(approved)


def test_controller_fail_closed_path_emits_blocked_notification():
    class UnknownFeedBackend(FakeBackend):
        def execute_fund_subrun(self,runner,batch,*,feed):
            self.send_runs+=1
            raise c.C020Blocked('feed fanout UNKNOWN: ValueError')
    backend=UnknownFeedBackend()
    with pytest.raises(c.C020Blocked,match='feed fanout UNKNOWN'):
        c.C020Controller(backend,ACCEPTED_PATH,batch_ids=('batch1',)).run()
    assert backend.fund_calls=={'key':0,'sign':0,'send':0} and backend.released
    assert backend.events[-1]=={'event':'C020_BLOCKED','reason':'C020Blocked'}


def test_trigger_queue_is_bounded_memory_only_and_counts_drop():
    q=c.TransientTriggerQueue(1)
    assert q.put_nowait({'calldata':'memory'}) is True
    assert q.put_nowait({'calldata':'dropped'}) is False
    assert q.metrics()['dropped_messages']==1 and q.get(timeout=0)['calldata']=='memory'
    assert not hasattr(q,'path')
    arbitrary=FakeBackend()
    with pytest.raises(c.C020Blocked,match='unique accepted batch IDs'):
        c.C020Controller(arbitrary,ACCEPTED_PATH,batch_ids=('batch1','batch2a','20')).run()
    assert arbitrary.feed_starts==0

def test_verify_cli_reports_only_staged_batch1_and_rejects_arbitrary_count(tmp_path,capsys):
    config=tmp_path/'config.json'
    config.write_text(json.dumps({'schema':'c020-production-config-v1','runner_path':str(ACCEPTED_PATH),
      'runner_sha256':c.ACCEPTED_RUNNER_SHA256,'batch_ids':['batch1']}))
    assert c.main(['--verify-only','--config',str(config)])==0
    result=json.loads(capsys.readouterr().out)
    assert [row['id'] for row in result['batches']]==['batch1']
    config.write_text(json.dumps({'schema':'c020-production-config-v1','runner_path':str(ACCEPTED_PATH),
      'runner_sha256':c.ACCEPTED_RUNNER_SHA256,'batch_ids':['batch1','20']}))
    with pytest.raises(c.C020Blocked,match='unique accepted batch IDs'):
        c.main(['--verify-only','--config',str(config)])

def test_unattended_gate_fails_closed_for_unknown_or_nonzero():
    for stdout,code in [('',1),('weird',0),('1',0),('0\n1',0)]:
        with pytest.raises(c.C020Blocked): c.parse_unattended_count(stdout,code)
    assert c.parse_unattended_count('0\n',1)==0

def test_c037_live_ledger_direct_validation_requires_today_and_binds_sha(tmp_path):
    from datetime import datetime, timezone, timedelta
    today=datetime.now(timezone.utc).date().isoformat()
    carry=tmp_path/'carry.jsonl'; carry.write_bytes(b'')
    journal=tmp_path/'shared.jsonl'; journal.write_bytes(b'')
    ledger=tmp_path/'ledger.json'
    ledger.write_text(json.dumps({'coverage_complete':True,'through_utc':today+'T00:00:00Z',
        'cumulative_settled_usd':'0','today_settled_usd':'0',
        'source_journal':{'path':str(carry),'sha256':hashlib.sha256(b'').hexdigest()}}))
    checked=c.validate_current_budget_ledger(ledger,journal,utc_today=today)
    assert checked['through_utc']==today+'T00:00:00Z'
    assert checked['sha256']==hashlib.sha256(ledger.read_bytes()).hexdigest()
    stale=(datetime.now(timezone.utc).date()-timedelta(days=1)).isoformat()
    doc=json.loads(ledger.read_text());doc['through_utc']=stale+'T00:00:00Z'
    ledger.write_text(json.dumps(doc))
    with pytest.raises(c.C020Blocked,match='live shared budget ledger is stale'):
        c.validate_current_budget_ledger(ledger,journal,utc_today=today)

def test_c037_activation_budget_gate_fails_closed_on_stale_live_ledger(tmp_path):
    from datetime import datetime, timezone, timedelta
    yesterday=(datetime.now(timezone.utc).date()-timedelta(days=1)).isoformat()
    carry=tmp_path/'carry.jsonl';carry.write_bytes(b'')
    ledger=tmp_path/'ledger.json'
    ledger.write_text(json.dumps({'coverage_complete':True,'through_utc':yesterday+'T00:00:00Z',
        'cumulative_settled_usd':'0','today_settled_usd':'0',
        'source_journal':{'path':str(carry),'sha256':hashlib.sha256(b'').hexdigest()}}))
    journal=tmp_path/'shared.jsonl';journal.write_bytes(b'')
    backend=c.ProductionBackend({'runner_path':str(ACCEPTED_PATH),
        'probe_stop_stat_path':str(tmp_path/'PROBE_STOP'),
        'shared_budget_ledger_path':str(ledger),'shared_journal_path':str(journal)})
    with pytest.raises(c.C020Blocked,match='live shared budget ledger is stale'):
        backend.check_probe_stop_and_budget()

def test_c037_rehearsal_directly_validates_staged_locks_ledger_journal_and_config(tmp_path):
    from datetime import datetime, timezone
    today=datetime.now(timezone.utc).date().isoformat()
    stage=tmp_path/'stage';stage.mkdir()
    carry=stage/'budget-carry.jsonl';carry.write_bytes(b'')
    shared=tmp_path/'live-shared.jsonl'
    row={'run_id':'c020-c027-batch1-20261012T1615Z','nonce':256,
         'status':'RECONCILED_NOT_ONCHAIN','spend_usd':'0'}
    shared.write_text(json.dumps(row)+'\n')
    (stage/'shared-journal.snapshot.jsonl').write_bytes(shared.read_bytes())
    ledger={'coverage_complete':True,'through_utc':today+'T00:00:00Z',
        'cumulative_settled_usd':'0','today_settled_usd':'0',
        'source_journal':{'path':str(carry),'sha256':hashlib.sha256(b'').hexdigest()}}
    (stage/'budget-ledger.json').write_text(json.dumps(ledger))
    (stage/'feed.lock').touch();(stage/'wallet.lock').touch()
    fund=stage/'fund-config.json';fund.write_text('{}')
    (stage/'controller-config.json').write_text(json.dumps({
        'feed_lock_path':str(stage/'feed.lock'),'wallet_lock_path':str(stage/'wallet.lock'),
        'shared_budget_ledger_path':str(stage/'budget-ledger.json'),
        'shared_journal_path':str(stage/'shared-journal.snapshot.jsonl'),
        'fund_config_path':str(fund)}))
    backend=c.RehearsalBackend({'runner_path':str(ACCEPTED_PATH),
        'shared_journal_path':str(stage/'shared-journal.snapshot.jsonl'),
        'shared_budget_ledger_path':str(stage/'budget-ledger.json'),
        'fund_config_path':str(fund),
        '_live_fund_config_sha256':hashlib.sha256(fund.read_bytes()).hexdigest(),
        '_staged_fund_config_sha256':hashlib.sha256(fund.read_bytes()).hexdigest(),
        '_live_shared_journal_path':str(shared)},stage_root=stage,
        fixture=Path(__file__).with_name('fixtures-c024-golden-event.json'))
    result=backend.verify_staged_snapshot_inputs()
    assert result['lock_paths']=='PASS'
    assert result['journal_sha256']==hashlib.sha256(shared.read_bytes()).hexdigest()
    (stage/'wallet.lock').unlink()
    with pytest.raises(c.C020Blocked,match='staged wallet_lock_path direct validation failed'):
        backend.verify_staged_snapshot_inputs()

def test_shared_budget_includes_journal_and_fails_duplicate_or_unknown_nonce(tmp_path):
    from datetime import datetime,timezone
    today=datetime.now(timezone.utc).date().isoformat(); compact=today.replace('-','')
    carry=tmp_path/'carry.jsonl'; shared=tmp_path/'shared.jsonl'
    def row(run,nonce,status,spend='0.1'):
        return {'task_run_id':run,'nonce':nonce,'status':status,'spend_usd':spend,
                'timestamp_utc':datetime.now(timezone.utc).isoformat(),'utc_date':today}
    source_rows=[row(f'{compact}Tcarry',1,'SETTLED','0.95')]
    carry.write_text(''.join(json.dumps(x)+'\n' for x in source_rows))
    ledger={'source_journal':{'path':str(carry),'sha256':hashlib.sha256(carry.read_bytes()).hexdigest()},
            'coverage_complete':True,'through_utc':today+'T00:00:00Z',
            'cumulative_settled_usd':'0.95','today_settled_usd':'0.95'}
    ledger_path=tmp_path/'ledger.json'; ledger_path.write_text(json.dumps(ledger))
    stop=tmp_path/'PROBE_STOP'
    cfg={'runner_path':str(ACCEPTED_PATH),'shared_budget_ledger_path':str(ledger_path),
         'shared_journal_path':str(shared),'probe_stop_stat_path':str(stop)}
    shared.write_text(json.dumps(row(f'{compact}Tother',2,'SETTLED','0.2'))+'\n')
    with pytest.raises(c.C020Blocked,match='hard cap'):
        c.ProductionBackend(cfg).check_probe_stop_and_budget()
    shared.write_text(json.dumps(row(f'{compact}Tcarry',1,'SETTLED','0.1'))+'\n')
    with pytest.raises(c.C020Blocked,match='hard cap'):
        c.ProductionBackend(cfg).check_probe_stop_and_budget()
    owned=f'{compact}Tc020'; shared.write_text(json.dumps(row(owned,4,'ARMED','0'))+'\n')
    backend=c.ProductionBackend(cfg)
    backend._active={'runner_module':backend._load_fund_runner(),'nonce_reserved':True,
                     'task_run_id':owned,'allowed_nonces':range(4,5)}
    backend.check_probe_stop_and_budget()  # only this in-flight nonce is permitted
    shared.write_text(json.dumps(row(f'{compact}Tother',3,'UNKNOWN','0'))+'\n')
    with pytest.raises(c.C020Blocked,match='UNKNOWN'):
        backend.check_probe_stop_and_budget()

def test_shared_budget_gate_reports_combined_carry_and_journal_totals(tmp_path):
    from datetime import datetime,timezone,timedelta
    today=datetime.now(timezone.utc).date().isoformat(); compact=today.replace('-','')
    previous=(datetime.now(timezone.utc).date()-timedelta(days=1)).isoformat()
    carry_date=(datetime.now(timezone.utc).date()-timedelta(days=2)).isoformat()
    carry=tmp_path/'carry.jsonl'; shared=tmp_path/'shared.jsonl'
    def row(run,nonce,status,spend):
        return {'task_run_id':run,'nonce':nonce,'status':status,'spend_usd':spend,
                'timestamp_utc':datetime.now(timezone.utc).isoformat(),'utc_date':today}
    carried=row(carry_date.replace('-','')+'Tcarry',8,'SETTLED','0.0627742242384663010')
    carried.update(timestamp_utc=carry_date+'T00:00:00Z',utc_date=carry_date)
    carry_rows=[carried]
    carry.write_text(''.join(json.dumps(x)+'\n' for x in carry_rows))
    ledger={'source_journal':{'path':str(carry),'sha256':hashlib.sha256(carry.read_bytes()).hexdigest()},
            'coverage_complete':True,'through_utc':today+'T00:00:00Z',
            'cumulative_settled_usd':'0.0627742242384663010','today_settled_usd':'0'}
    ledger_path=tmp_path/'ledger.json'; ledger_path.write_text(json.dumps(ledger))
    settled=row('c020-c027-batch1-'+previous.replace('-','')+'T2013Z',256,'SETTLED','0.0011714409657720')
    settled.update(timestamp_utc=previous+'T20:13:00Z',utc_date=previous)
    shared.write_text(json.dumps(settled)+'\n')
    cfg={'runner_path':str(ACCEPTED_PATH),'shared_budget_ledger_path':str(ledger_path),
         'shared_journal_path':str(shared),'probe_stop_stat_path':str(tmp_path/'PROBE_STOP')}
    totals=c.ProductionBackend(cfg).check_probe_stop_and_budget()
    assert totals=={'status':'PASS','ledger_today_usd':'0','shared_journal_today_usd':'0',
        'combined_today_usd':'0','ledger_cumulative_usd':'0.0627742242384663010',
        'shared_journal_cumulative_usd':'0.0011714409657720',
        'combined_cumulative_usd':'0.0639456652042383010','ledger_settled_rows':1,
        'shared_settled_rows':1,'unresolved_nonce_count':0}

def test_reconciled_not_onchain_releases_shared_nonce_at_zero_spend(tmp_path):
    from datetime import datetime,timezone
    today=datetime.now(timezone.utc).date().isoformat(); compact=today.replace('-','')
    carry=tmp_path/'carry-empty.jsonl'; carry.write_text('')
    shared=tmp_path/'shared.jsonl'
    run=f'{compact}Tc020-c033'
    row={'task_run_id':run,'run_id':run,'nonce':256,'status':'RECONCILED_NOT_ONCHAIN',
         'tx_hash':'0x'+'ab'*32,'spend_usd':'0','timestamp_utc':datetime.now(timezone.utc).isoformat(),
         'utc_date':today,'reconciliation_evidence':{'status':'PASS'}}
    shared.write_text(json.dumps(row)+'\n')
    ledger={'source_journal':{'path':str(carry),'sha256':hashlib.sha256(carry.read_bytes()).hexdigest()},
            'coverage_complete':True,'through_utc':today+'T00:00:00Z',
            'cumulative_settled_usd':'0','today_settled_usd':'0'}
    ledger_path=tmp_path/'ledger.json'; ledger_path.write_text(json.dumps(ledger))
    runner_path=Path(__file__).resolve().parents[4]/'scripts/liq_wsnet/r028_trigger_runner.py'
    cfg={'runner_path':str(runner_path),'shared_budget_ledger_path':str(ledger_path),
         'shared_journal_path':str(shared),'probe_stop_stat_path':str(tmp_path/'PROBE_STOP')}
    c.ProductionBackend(cfg).check_probe_stop_and_budget()

def test_recording_wait_checks_stop_and_reader_error_at_two_second_bound(tmp_path):
    from datetime import datetime,timezone,timedelta
    class Feed: error=None
    feed=Feed(); sleeps=[]
    cfg={'runner_path':str(ACCEPTED_PATH),'probe_stop_stat_path':str(tmp_path/'PROBE_STOP')}
    backend=c.ProductionBackend(cfg,sleep=lambda s:(sleeps.append(s),setattr(feed,'error',RuntimeError('reader'))))
    backend.feed=feed; backend.record_until=(datetime.now(timezone.utc)+timedelta(hours=1)).isoformat()
    def stop_gate():
        if Path(cfg['probe_stop_stat_path']).exists(): raise c.C020Blocked('PROBE_STOP present')
    backend.check_probe_stop_and_budget=stop_gate
    with pytest.raises(c.C020Blocked,match='reader UNKNOWN'):
        backend.keep_recording_until('2026-10-13T01:15:00Z',feed=feed,hourly_gate=lambda:None)
    assert sleeps and max(sleeps)<=2
    (tmp_path/'PROBE_STOP').touch()
    with pytest.raises(c.C020Blocked,match='PROBE_STOP'):
        backend.keep_recording_until('2026-10-13T01:15:00Z',feed=feed,hourly_gate=lambda:None)

def test_notify_bridge_requires_settled_rows_and_canonical_confirmation():
    path=ROOT/'ops/c2/liq/bin/c020_notify_bridge.py'
    bridge_spec=importlib.util.spec_from_file_location('c020_notify_bridge',path)
    bridge=importlib.util.module_from_spec(bridge_spec); bridge_spec.loader.exec_module(bridge)
    proof={'latest_nonce':25,'pending_nonce':25,'balance_wei':'100','estimate_gas':21000}
    valid={'event':'C020_BATCH_COMPLETE','batch':'batch1','receipt':{
        'settled':20,'rows':[{'status':'SETTLED'} for _ in range(20)],'canonical_confirmation':proof}}
    assert bridge.validate_event(valid)==('batch1',25)
    for invalid in ({**valid,'receipt':{**valid['receipt'],'settled':0}},
                    {**valid,'receipt':{**valid['receipt'],'canonical_confirmation':{**proof,'pending_nonce':24}}}):
        with pytest.raises(ValueError): bridge.validate_event(invalid)

def test_c021_pid845_identity_exemption_and_other_apt_or_lock_fail_closed():
    class Proc:
        def __init__(self,rc,out=''): self.returncode=rc; self.stdout=out
    def clean(argv,**_kw):
        if argv[0]=='ps': return Proc(0,'unattended-upgr\n')
        if argv[0]=='pgrep': return Proc(1,'')
        return Proc(1,'')
    assert c.check_c021_package_gate(run=clean,lock_exists=lambda _p:True)['status']=='PASS'
    with pytest.raises(c.C020Blocked,match='identity mismatch'):
        c.check_c021_package_gate(run=lambda argv,**kw: Proc(0,'apt\n') if argv[0]=='ps' else Proc(1,''),lock_exists=lambda _p:True)
    def apt_busy(argv,**_kw):
        if argv[0]=='ps': return Proc(0,'unattended-upgr\n')
        if argv[:2]==['pgrep','-x'] and argv[2]=='dpkg': return Proc(0,'900\n')
        return Proc(1,'')
    with pytest.raises(c.C020Blocked,match='process gate busy'):
        c.check_c021_package_gate(run=apt_busy,lock_exists=lambda _p:True)
    # Kernel comm truncation is the real Linux identity. A same-name process
    # other than the approved PID must block even when PID 845 is valid.
    def truncated_replacement(argv,**_kw):
        if argv[0]=='ps': return Proc(0,'unattended-upgr\n')
        if argv[:2]==['pgrep','-x'] and argv[2]=='unattended-upgr': return Proc(0,'901\n')
        return Proc(1,'')
    with pytest.raises(c.C020Blocked,match='process gate busy'):
        c.check_c021_package_gate(run=truncated_replacement,lock_exists=lambda _p:True)
    def malicious_exemption(argv,**_kw):
        if argv[0]=='ps': return Proc(0,'apt\n')
        return Proc(1,'')
    with pytest.raises(c.C020Blocked,match='identity mismatch'):
        c.check_c021_package_gate(run=malicious_exemption,lock_exists=lambda _p:True)
    def lock_busy(argv,**_kw):
        if argv[0]=='ps': return Proc(0,'unattended-upgr\n')
        if argv[0]=='fuser': return Proc(0,'')
        return Proc(1,'')
    with pytest.raises(c.C020Blocked,match='lock-frontend'):
        c.check_c021_package_gate(run=lock_busy,lock_exists=lambda _p:True)

def test_stop_and_budget_unknown_prevent_next_fund_subrun(monkeypatch,tmp_path):
    for kwargs in ({'stop_at':2},{'unknown_budget_at':2}):
        b=FakeBackend(**kwargs)
        with pytest.raises(c.C020Blocked): c.C020Controller(b,ACCEPTED_PATH).run()
        assert b.send_runs==1 and b.released and b.feed_starts==1

def test_probe_stop_checked_immediately_before_fake_key_sign_send(monkeypatch,tmp_path):
    b=FakeBackend(stop_gate_call=5)
    with pytest.raises(c.C020Blocked,match='during protected fund call'):
        c.C020Controller(b,ACCEPTED_PATH).run()
    assert b.fund_calls=={'key':1,'sign':1,'send':0}
    assert b.released and b.send_runs==1

def test_busy_package_manager_blocks_before_feed(monkeypatch,tmp_path):
    b=FakeBackend(busy_at=1)
    with pytest.raises(c.C020Blocked): c.C020Controller(b,ACCEPTED_PATH).run()
    assert b.feed_starts==0 and b.send_runs==0

def test_production_backend_uses_real_source_recorder_and_immutable_runner_offline(tmp_path,monkeypatch):
    class Proc:
        def __init__(self,rc,out=''): self.returncode=rc; self.stdout=out
    def cmd(argv,**_kw):
        if argv[0]=='ps': return Proc(0,'unattended-upgr\n')
        if argv[0]=='pgrep' and argv[1]=='-fc': return Proc(1,'0\n')
        if argv[0]=='pgrep': return Proc(1,'')
        return Proc(1,'')
    binary=tmp_path/'sidecar'; binary.write_bytes(b'fixture sidecar')
    golden=json.loads((Path(__file__).with_name('fixtures-c024-golden-event.json')).read_text())
    router=golden['to'].lower(); selector=golden['selector'].lower(); tx=golden['tx_hash']; pool='0x'+'12'*20
    sys.path.insert(0,str(ACCEPTED_PATH.parents[2]))
    runtime,modules=c.load_approved_runtime(); raw=bytes.fromhex(golden['raw_tx'][2:])
    real_to,real_calldata,_=modules['r028_feed_provider'].signed_tx_fields(raw)
    registry=tmp_path/'registry.json'; registry.write_text(json.dumps({router:[selector]}))
    evidence=tmp_path/'evidence.json'; evidence.write_text(json.dumps({'candidate_pools':[pool]}))
    release_event=threading.Event()
    class Records:
        def __init__(self): self.heartbeat_sent=False; self.event_sent=False
        def get(self,timeout=None):
            if not self.heartbeat_sent:
                self.heartbeat_sent=True; return ('heartbeat',1,{})
            if self.event_sent or not release_event.wait(timeout): raise queue.Empty
            self.event_sent=True
            row=dict(golden); row.update(seq=1,ordinal=0,recv_wall_ns=time.time_ns(),recv_monotonic_ns=time.monotonic_ns())
            row['from']=runtime.recover_sender(golden['raw_tx'],tx)
            row['to']=real_to; row['calldata']=real_calldata; row['selector']=real_calldata[:10].lower()
            row['candidate_pools']=[pool]; row['swap_topic']='0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67'
            return ('event',1,row)
        def task_done(self): pass
    class Child:
        def poll(self): return None
    class Runtime:
        def _spawn_segment(self,*_args):
            return {'records':Records(),'failure':[],'child':Child()}
        def _close_segment(self,_segment,totals): totals.update({'dropped_messages':0,'spilled_messages':0})
    monkeypatch.setattr(c,'load_approved_runtime',lambda:(Runtime(),{}))
    cfg={'runner_path':str(ACCEPTED_PATH),'sidecar_binary':str(binary),'sidecar_sha256':c.sha256(binary),
      'registry_path':str(registry),'target_pool_evidence_path':str(evidence),'record_root':str(tmp_path/'raw'),
      'feed_lock_path':str(tmp_path/'feed.lock'),'wallet_lock_path':str(tmp_path/'wallet.lock'),
      'probe_stop_stat_path':str(tmp_path/'PROBE_STOP'),'shared_budget_ledger_path':str(tmp_path/'ledger'),
      'shared_journal_path':str(tmp_path/'journal'),'fund_config_path':str(tmp_path/'fund.json'),
      'task_run_id':'fake-only','dpkg_lock_path':str(tmp_path/'dpkg.lock')}
    Path(cfg['dpkg_lock_path']).touch()
    backend=c.ProductionBackend(cfg,command=cmd)
    source=backend.start_single_feed_and_recorder('2026-10-13T01:15:00Z')
    assert source.stats['feed_connections']==1 and source.error is None
    accepted=c.build_accepted_runner(ACCEPTED_PATH,{'id':'batch1','n':1,'routes':['rh_official'],'delays_ms':[0]},
        config={'gas_limit':21000,'gas_hard_limit':70000,'gas_margin':1000,'max_fee_gwei':'1','reserve_factor':'1',
                'eth_usd_upper_bound':'2500','prior_spent':'0','cumulative_spent':'0','starting_nonce':5,
                'timeout_seconds':1,'confirmations':1,'fee_refresh_threshold_gwei':'0.005',
                'eoa':'0xb9848821eEFfeec00f0Ca06ec3155F6f2B9FA91A','route_arms':['rh_official']},
        target_pool=[pool],adapter=object(),trigger_source=source,journal=object())
    try:
        assert type(accepted).__name__=='R028TriggerRunner'
        assert accepted.trigger_source is source and accepted.max_triggers==1
        release_event.set()
        event=source.next_event(time.monotonic()+2)
        assert event['tx_hash']==tx and accepted_trigger(event,accepted,pool,router,selector)
        assert source.recorder.transaction_count==1 and source.error is None
    finally: accepted.executor.shutdown(wait=True)
    backend.stop_owned_feed_through_gate(source)
    assert list((tmp_path/'raw').glob('feed-*.jsonl.gz'))

def accepted_trigger(event,runner,pool,router,selector):
    matcher=c.accepted_trigger_matcher(runner,pool,{router:[selector]})
    return matcher(event)

def test_sigint_stops_owned_feed_and_preserves_completed_shared_journal(monkeypatch,tmp_path):
    b=FakeBackend(cancel=True)
    with pytest.raises(KeyboardInterrupt): c.C020Controller(b,ACCEPTED_PATH).run()
    assert b.feed_starts==1 and b.released and b.shared_journal==[] and b.leases==0

def test_spill_queue_overflow_counts_drop_without_queue_full_or_disconnect(tmp_path):
    spill_path=ROOT/'ops/c2/liq/c020_approved_v2/feed_spill_queue.py'
    spill_spec=importlib.util.spec_from_file_location('c020_approved_spill',spill_path)
    spill_mod=importlib.util.module_from_spec(spill_spec); spill_spec.loader.exec_module(spill_mod)
    SpillQueue=spill_mod.SpillQueue
    q=SpillQueue(1,tmp_path/'spool.bin',encode=lambda x:json.dumps(x).encode(),decode=lambda x:json.loads(x),max_spool_bytes=1)
    assert q.put_nowait({'n':1}) is True
    # Oversized spool record is counted as a dropped newest item; producer remains usable.
    assert q.put_nowait({'large':'x'*100}) is False
    assert q.metrics()['dropped_messages']==1
    assert q.get_nowait()=={'n':1}
    assert q.put_nowait({'n':2}) is True and q.get_nowait()=={'n':2}
    q.close()

def test_shared_feed_adapter_records_everything_and_stamps_before_decode(tmp_path):
    spill_path=ROOT/'ops/c2/liq/c020_approved_v2/feed_spill_queue.py'
    spill_spec=importlib.util.spec_from_file_location('c020_adapter_spill',spill_path)
    spill_mod=importlib.util.module_from_spec(spill_spec); spill_spec.loader.exec_module(spill_mod)
    rows=[]; matched=[]; stamps=[]
    recordq=spill_mod.SpillQueue(1,tmp_path/'records.spool',encode=lambda x:json.dumps(x).encode(),decode=lambda x:json.loads(x))
    triggerq=spill_mod.SpillQueue(2,tmp_path/'triggers.spool',encode=lambda x:json.dumps(x).encode(),decode=lambda x:json.loads(x))
    adapter=c.SharedFeedAdapter(recordq,triggerq,rows.append,lambda r:r.get('target') is True,clock_ns=lambda:123456)
    adapter.start_writer()
    def decode(raw,recv_ns):
        stamps.append(recv_ns); return [{'raw':raw.decode(),'recv_monotonic_ns':recv_ns,'target':raw.endswith(b'!')}, {'raw':'unknown-type','recv_monotonic_ns':recv_ns}]
    adapter.on_frame(b'ordinary',decode); adapter.on_frame(b'hit!',decode)
    assert adapter.next_event(time.monotonic()+1)['raw']=='hit!'
    adapter.close()
    assert stamps==[123456,123456] and len(rows)==4
    assert sum(1 for r in rows if r['raw']=='unknown-type')==2
    assert adapter.metrics['received']==4 and adapter.metrics['trigger_matches']==1
    assert adapter.metrics['recorded']==4 and adapter.metrics['dropped']==0
    recordq.close(); triggerq.close()

def test_trigger_spill_loss_fails_sends_closed_without_stopping_recording(tmp_path):
    spill_path=ROOT/'ops/c2/liq/c020_approved_v2/feed_spill_queue.py'
    spill_spec=importlib.util.spec_from_file_location('c020_trigger_loss_spill',spill_path)
    spill_mod=importlib.util.module_from_spec(spill_spec); spill_spec.loader.exec_module(spill_mod)
    written=[]
    recordq=spill_mod.SpillQueue(4,tmp_path/'record.bin',encode=lambda x:json.dumps(x).encode(),decode=lambda x:json.loads(x))
    triggerq=spill_mod.SpillQueue(1,tmp_path/'trigger.bin',encode=lambda x:json.dumps(x).encode(),decode=lambda x:json.loads(x),max_spool_bytes=1)
    adapter=c.SharedFeedAdapter(recordq,triggerq,written.append,lambda _r:True,clock_ns=lambda:7)
    adapter.start_writer()
    adapter.on_frame(b'a',lambda raw,ns:[{'tx':raw.decode(),'recv_monotonic_ns':ns}])
    adapter.on_frame(b'b',lambda raw,ns:[{'tx':raw.decode(),'recv_monotonic_ns':ns}])
    assert adapter.metrics['trigger_dropped']==1 and adapter.sender_blocked
    with pytest.raises(c.C020Blocked,match='trigger spill loss'): adapter.next_event(time.monotonic()+1)
    adapter.close()
    assert [r['tx'] for r in written]==['a','b']
    recordq.close(); triggerq.close()

def test_runner_sha_is_pinned_and_local_old_runner_rejected(tmp_path):
    old=tmp_path/'r028_trigger_runner.py'
    old.write_bytes(b'old immutable runner 99f9')
    with pytest.raises(c.C020Blocked,match='SHA mismatch'): c.verify_accepted_runner(old)

def test_t028_dispatch_routes_are_rejected_against_rh_official_authorization():
    assert c.compare_dispatch_routes(['rh_official'],['rh_official'])['status']=='PASS'
    with pytest.raises(c.C020Blocked,match='dispatch route set differs'):
        c.compare_dispatch_routes(['rh_official'],['eira_az3','blockrazor_us'])

def test_production_route_preflight_rejects_batch_outside_fund_arms(tmp_path):
    fund=tmp_path/'fund.json'
    fund.write_text(json.dumps({'route_arms':['rh_official'],
        'c020_batch_policy':{'route_arms':['rh_official']}}))
    backend=c.ProductionBackend({'runner_path':str(ACCEPTED_PATH),'fund_config_path':str(fund)})
    batch={'id':'t028','n':1,'routes':['eira_az3'],'delays_ms':[0]}
    with pytest.raises(c.C020Blocked,match='exceeds route_arms'):
        backend.validate_dispatch_routes([batch])

def test_production_route_preflight_requires_policy_and_runtime_arms_to_match(tmp_path):
    fund=tmp_path/'fund.json'
    fund.write_text(json.dumps({'route_arms':['rh_official'],
        'c020_batch_policy':{'route_arms':['eira_az3']}}))
    backend=c.ProductionBackend({'runner_path':str(ACCEPTED_PATH),'fund_config_path':str(fund)})
    with pytest.raises(c.C020Blocked,match='disagree with batch policy'):
        backend.validate_dispatch_routes(c.build_plan()[:1])

def test_exact_immutable_99f9_runner_digest_is_rejected(monkeypatch,tmp_path):
    old=tmp_path/'immutable-99f9-runner.py'; old.write_bytes(b'read-only digest fixture')
    monkeypatch.setattr(c,'sha256',lambda _path:'99f9b55042f9e6a3a1f4afb604cddc7bc5c275f6beecd1b9da4f5faed93b25ef')
    with pytest.raises(c.C020Blocked,match='SHA mismatch'): c.verify_accepted_runner(old)

@pytest.mark.parametrize('name', list(c.ACCEPTED_RUNNER_COMPANION_SHAS))
def test_runner_companion_sha_mismatch_blocks(tmp_path,name):
    source_dir=ROOT/'scripts/liq_wsnet'
    target_dir=tmp_path/'src/scripts/liq_wsnet'; target_dir.mkdir(parents=True)
    for filename in ('r028_trigger_runner.py', *c.ACCEPTED_RUNNER_COMPANION_SHAS):
        (target_dir/filename).write_bytes((source_dir/filename).read_bytes())
    (target_dir/name).write_bytes(b'old companion')
    with pytest.raises(c.C020Blocked,match=f'companion SHA mismatch: {name}'):
        c.verify_accepted_runner(target_dir/'r028_trigger_runner.py')

def test_runner_rejects_cached_companion_from_another_tree(monkeypatch):
    from types import SimpleNamespace
    key='scripts.liq_wsnet.r011_send_prepare'
    monkeypatch.setitem(sys.modules,key,SimpleNamespace(__file__='/old/src/scripts/liq_wsnet/r011_send_prepare.py'))
    with pytest.raises(c.C020Blocked,match='companion import path mismatch: r011_send_prepare.py'):
        c.verify_accepted_runner(ACCEPTED_PATH)

def test_constructs_actual_immutable_accepted_r028_class_without_transport_io():
    accepted=ACCEPTED_PATH
    assert c.verify_accepted_runner(accepted)==c.ACCEPTED_RUNNER_SHA256
    batch=c.build_plan()[1]
    runner=c.build_accepted_runner(accepted,batch,config={'gas_limit':21000,'gas_hard_limit':21000,
        'route_arms':['rh_official','blockrazor_us']},
        target_pool='0x'+'11'*20,adapter=object(),trigger_source=object(),journal=object())
    try:
        assert runner.max_triggers==20
        assert runner.config['route_arms']==batch['routes'] and runner.config['delay_arms_ms']==batch['delays_ms']
        assert runner.config['trigger_source']=='feed'
        golden=json.loads((Path(__file__).with_name('fixtures-c024-golden-event.json')).read_text())
        sys.path.insert(0,str(accepted.parents[2])); _runtime,modules=c.load_approved_runtime()
        to,calldata,_=modules['r028_feed_provider'].signed_tx_fields(bytes.fromhex(golden['raw_tx'][2:]))
        selector=calldata[:10].lower(); router=to.lower()
        evidence_path=Path('/Volumes/My Passport/Local-Migrations/codex-t2/liq/C020-R3-root-staging/target-pool-evidence.json')
        pools=json.loads(evidence_path.read_text())['candidate_pools']
        valid={'seq':golden['seq'],'recv_monotonic_ns':golden['recv_monotonic_ns'],'tx_hash':golden['tx_hash'],
               'pool_address':'','candidate_pools':pools,'swap_topic':'0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67',
               'match_method':'router_selector_proxy','evidence_sha256':hashlib.sha256(bytes.fromhex(calldata[2:])).hexdigest(),
               'router_address':router,'selector':selector,'calldata':calldata}
        matcher=c.accepted_trigger_matcher(runner,pools,{router:[selector]})
        assert matcher(valid) is True
        assert matcher({**valid,'candidate_pools':['0x'+'99'*20]}) is False
    finally: runner.executor.shutdown(wait=True)

def test_approved_feed_guard_freezes_permanently_on_4xx_and_challenge(tmp_path):
    path=ROOT/'ops/c2/liq/c020_approved_v2/feed_conn_guard.py'
    guard_spec=importlib.util.spec_from_file_location('c020_guard_test',path)
    guard_mod=importlib.util.module_from_spec(guard_spec); guard_spec.loader.exec_module(guard_mod)
    for code,text in [(403,'Forbidden'),(429,'rate limited'),(200,'cf-mitigated: challenge')]:
        g=guard_mod.FeedConnGuard(tmp_path/f'guard-{code}.json',pid=lambda:123,pid_alive=lambda _p:False)
        assert g.record_http_status(code,text=text,now=lambda:1000) is True
        status=g.status(now=lambda:1001)
        assert status['banned'] is not None
        with pytest.raises(guard_mod.FeedGuardRefused): g.acquire(guard_mod.ROBINHOOD_FEED_TAG,now=lambda:1002)

def test_cli_is_explicitly_offline(capsys):
    assert c.main(['--verify-only','--config',str(ROOT/'ops/c2/liq/c020-config.template.json'),
                   '--runner',str(ACCEPTED_PATH)])==0
    out=json.loads(capsys.readouterr().out)
    assert out['mode']=='OFFLINE_ONLY' and out['sender_status']=='UNARMED'
    assert out['network'] is False and out['key_access'] is False and out['broadcast'] is False
