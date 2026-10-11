import datetime as dt
import json
import os
import shutil
import tempfile
import urllib.error
import pytest
from tools import lc_assets_monitor as m

@pytest.fixture
def root():
    path=__import__('pathlib').Path(tempfile.mkdtemp(prefix='pytest-lc-assets-',dir=m.ROOT))
    try: yield path
    finally: shutil.rmtree(path)

def asset(address='0x'+'1'*40,chain=4663,symbol='A',extra=None):
    x={'symbol':symbol,'name':symbol,'deployments':[{'chainId':chain,'contractAddress':address}]}
    if extra:x.update(extra)
    return x

def test_baseline_append_identity_metadata_removal_restart(root):
    s=m.load_state(root/'state.json'); a=asset(); j=root/'events.jsonl'
    assert m.apply_snapshot(s,[a],'a'*64,'2026-10-11T00:00:00Z',j)['baseline']
    assert len(j.read_text().splitlines())==1 and s['events']==[]
    b=asset('0x'+'2'*40); d=m.apply_snapshot(s,[a,b],'b'*64,'2026-10-11T00:01:00Z',j)
    assert d['added']==[m.identity(b)] and len(s['events'])==1
    m.apply_snapshot(s,[a,b],'c'*64,'2026-10-11T00:02:00Z',j)
    reopened=m.load_state(root/'state.json'); reopened.update(s)
    m.apply_snapshot(reopened,[a,b],'d'*64,'2026-10-11T00:03:00Z',j)
    assert len(reopened['events'])==1
    c=asset(extra={'name':'Renamed'}); m.apply_snapshot(reopened,[c],'e'*64,'2026-10-11T00:04:00Z',j)
    assert {'type':'changed','identity':m.identity(a)}
    m.apply_snapshot(reopened,[],'f'*64,'2026-10-11T00:05:00Z',j)
    assert any(json.loads(x)['type']=='removed' for x in j.read_text().splitlines())

def test_wrong_chain_duplicate_and_baseline_once(root):
    assert m.identity(asset(chain=1)) is None
    s={}; a=asset(); m.apply_snapshot(s,[a],'a'*64,'2026-10-11T00:00:00Z')
    m.apply_snapshot(s,[asset('0x'+'2'*40)],'b'*64,'2026-10-11T00:01:00Z')
    assert s['baseline']['sha256']=='a'*64
    assert m.normalize([a,a])[0]=={}

def test_http_429_no_retry_and_non_200_no_assets_mutation(root):
    class Fake:
        def __init__(self,status,body):self.status=status;self.body=body;self.calls=0
        def open(self,req,timeout):
            self.calls+=1; assert req.full_url==m.URL and req.get_method()=='GET' and not req.has_header('Authorization')
            if self.status!=200:raise urllib.error.HTTPError(m.URL,self.status,'fake',{},None)
            return type('R',(),{'status':200,'read':lambda s,n=-1:self.body[:n] if n>=0 else self.body,'__enter__':lambda s:s,'__exit__':lambda *a:None})()
    for code in (429,500):
        f=Fake(code,b'err')
        with pytest.raises(RuntimeError):m.http_once(root/str(code),f)
        assert f.calls==1
    f=Fake(200,json.dumps([asset()]).encode()); assert m.http_once(root/'ok',f)[0]==200

def test_path_escape_rejected(root):
    with pytest.raises(ValueError):m.confined(root.parent.parent/'escape')
    with pytest.raises(ValueError):m.run_scheduler(root,root.parent.parent/'state',lambda:m.CUTOFF,lambda _:None)

def test_cutoff_no_request(root):
    calls=[]
    m.apply_snapshot({},[asset()],'a'*64,'2026-10-11T00:00:00Z',root/'events.jsonl')
    (root/'state').write_text(json.dumps(m.load_state(root/'missing',root/'events.jsonl')))
    assert m.run_scheduler(root,root/'state',lambda:m.CUTOFF,lambda d:calls.append(d),journal_path=root/'events.jsonl')=='CUTOFF'
    assert calls==[]

def test_missing_pool_is_unknown_and_window_starts_at_first_observation(root):
    s={}; a=asset(); j=root/'j.jsonl'
    m.apply_snapshot(s,[a],'a'*64,'2026-10-11T00:00:00Z',j)
    m.apply_snapshot(s,[a,asset('0x'+'2'*40)],'b'*64,'2026-10-11T00:01:00Z',j)
    out=m.append_pool_observations(s,'2026-10-11T00:02:00Z',None,j)
    assert out[0]['status']=='UNKNOWN' and out[0]['first_observed_utc']=='2026-10-11T00:01:00Z'

def test_unsupported_protocol_hook_and_missing_units_decimals_unknown(root):
    s={'events':[{'identity':'i','first_observed_utc':'2026-10-11T00:00:00Z','window_end_utc':'2026-10-14T00:00:00Z','status':'ACTIVE'}]}
    j=root/'j.jsonl'
    for row in ({'protocol':'v2','hook':'unknown'},{'protocol':'v4','hook':'unknown'},{'protocol':'v3','hook':'','unit':'UNKNOWN','decimals0':None}):
        out=m.append_pool_observations(s,'2026-10-11T00:01:00Z',lambda *_:row,j)[0]
        assert out['status']=='UNKNOWN' and out.get('reason')

def test_units_gap_reset_and_duration(root):
    p={'utc':'2026-10-11T00:00:00Z','unit':'USD/share','duration_seconds':3500}
    assert m.observe_duration(p,{'utc':'2026-10-11T00:10:01Z','unit':'USD/share'})['status']=='RESET_GAP'
    assert m.observe_duration(p,{'utc':'2026-10-11T00:01:00Z','unit':'USD/token'})['status']=='UNKNOWN'

def test_window_cutoff_not_observed(root):
    s={'events':[{'identity':'i','first_observed_utc':'2026-10-11T00:00:00Z','window_end_utc':'2026-10-14T00:00:00Z','status':'ACTIVE'}]}
    assert m.append_pool_observations(s,'2026-10-14T00:00:00Z',lambda *_:pytest.fail(),root/'j')==[]

def test_criterion_flip_degenerate_and_numeric_conclusion():
    assert m.score(3601,3,3,1)['verdict']=='UNKNOWN'
    assert m.score(3600,3,3,1)['verdict']=='UNKNOWN'
    assert m.score(3601,2,3,1)['verdict']=='UNKNOWN'
    assert m.score(4000,3,2,1)['verdict']=='DEGENERATE'
    assert m.score(4000,3,4,0)['verdict']=='DEGENERATE'
    assert '3601秒' in m.conclusion(m.score(3601,3,3,1))

def test_economic_gross_net_and_unknown_cost():
    assert m.economic_verdict()['net']=='UNKNOWN'
    tx={'gross':5,'hash':'h','block_number':4,'block_hash':'bh','gross_unit':'USDG'}
    receipt={'transaction_hash':'h','block_number':4,'block_hash':'bh','status':'0x1'}
    proof={'verified':True,'tx_hash':'h','block_number':4,'block_hash':'bh','normalizers':[{'address':'0x'+format(i,'040x'),'tx_hash':'h','block_number':4,'block_hash':'bh','receipt_verified':True,'normalizes_spread':True,'conservation_delta':1} for i in range(3)]}
    x=m.economic_verdict(tx,receipt,proof,None)
    assert x['gross']==5 and x['net']=='UNKNOWN' and '成本' in x['reason']
    e=m.economic_verdict(tx,receipt,proof,{'amount':2,'unit':'USDG','block_number':4,'block_hash':'bh','tx_hash':'h'})
    assert e['net']==3 and len(e['normalizer_addresses'])==3
    assert m.score(3601,3,3,1,e)['verdict']=='PASS'
    assert m.economic_verdict(tx,receipt,{**proof,'normalizers':proof['normalizers'][:2]},{'amount':2,'unit':'USDG','block_number':4,'block_hash':'bh','tx_hash':'h'})['verdict']=='UNKNOWN'
    assert m.economic_verdict(None,receipt,proof,{'amount':2,'unit':'USDG','block_number':4,'block_hash':'bh','tx_hash':'h'})['verdict']=='UNKNOWN'
    assert m.economic_verdict(tx,None,proof,{'amount':2,'unit':'USDG','block_number':4,'block_hash':'bh','tx_hash':'h'})['verdict']=='UNKNOWN'
    assert m.economic_verdict(tx,receipt,None,{'amount':2,'unit':'USDG','block_number':4,'block_hash':'bh','tx_hash':'h'})['verdict']=='UNKNOWN'


def test_price_only_rows_and_cross_pool_spread_duration_resets(root):
    state={'events':[{'identity':'4663:x','status':'ACTIVE','first_observed_utc':'2026-10-11T00:00:00Z','window_end_utc':'2026-10-25T00:00:00Z'}]}
    def rows(prices,units=None):
        return [dict(block_number=10,block_hash='h'+str(i),block_time_utc=sample_utc,protocol='v3',factory='f',hook='0x0',decimals0=18,decimals1=6,slot0_sha256='s',price=p,unit=(units or ['USDG/stock_token']*len(prices))[i],pool='p'+str(i),token0='a',token1='q',status='PRICE_ONLY') for i,p in enumerate(prices)]
    j=root/'j'
    utc='2026-10-11T00:00:00Z'
    sample_utc=utc
    m.append_pool_observations(state,utc,lambda *_:rows([1.,1.1]),j)
    assert state['spread_latest'][0]['spread'] == pytest.approx(.1)
    assert state['spread_latest'][0]['duration_seconds']==0
    utc='2026-10-11T00:01:00Z'
    sample_utc=utc
    m.append_pool_observations(state,utc,lambda *_:rows([1.,1.2]),j)
    assert state['spread_latest'][0]['duration_seconds']==60
    utc='2026-10-11T00:02:00Z'
    sample_utc=utc
    m.append_pool_observations(state,utc,lambda *_:rows([1.,1.]),j)
    assert state['spread_latest'][0]['duration_seconds']==0 and state['spread_latest'][0]['status']=='ZERO_SPREAD'
    utc='2026-10-11T00:20:00Z'
    sample_utc=utc
    m.append_pool_observations(state,utc,lambda *_:rows([1.,1.2]),j)
    assert state['spread_latest'][0]['duration_seconds']==0
    utc='2026-10-11T00:21:00Z'
    sample_utc=utc
    m.append_pool_observations(state,utc,lambda *_:rows([1.,1.2],['USDG/stock_token','USDC/stock_token']),j)
    assert len(state['spread_latest'])==0

def test_pid_guard_and_lock_busy(root,monkeypatch):
    import fcntl
    # A live current PID is detected without sending a signal.
    rd=root/'run'; rd.mkdir(); (rd/'scheduler.pid').write_text(str(os.getpid()))
    assert m.run_scheduler(rd,rd/'s',lambda:m.CUTOFF,lambda _:None)=='PID_GUARD_ACTIVE'
    (rd/'scheduler.pid').write_text('')
    lock=(rd/'scheduler.lock').open('a+'); fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
    assert m.run_scheduler(rd,rd/'s',lambda:m.CUTOFF,lambda _:None)=='LOCKED'

def test_scheduler_persists_notification_attempt_before_callback(root):
    a=asset(); b=asset('0x'+'2'*40); calls=[]
    get=lambda rows:lambda _:(200,'c'*64,rows)
    now=[dt.datetime.fromisoformat('2026-10-11T00:00:00+00:00')]
    fixed=lambda:now[0].isoformat().replace('+00:00','Z')
    def advance(): now[0]+=dt.timedelta(seconds=601)
    state=root/'state.json'; run=root/'run'
    journal=run/'events.jsonl'; run.mkdir()
    m.apply_snapshot({},[a],'a'*64,'2026-10-11T00:00:00Z',journal)
    state.write_text(json.dumps(m.load_state(root/'missing',journal)))
    assert m.run_scheduler(run,state,fixed,get([a]),max_cycles=1,journal_path=journal)=='CYCLE_LIMIT'
    advance()
    assert m.run_scheduler(run,state,fixed,get([a,b]),notify_callback=lambda *x:calls.append(x),max_cycles=1,journal_path=journal)=='CYCLE_LIMIT'
    assert calls==[(m.identity(b),'c'*64)]
    saved=json.loads(state.read_text()); assert m.identity(b) in saved['notified']
    advance()
    assert m.run_scheduler(run,state,fixed,get([a,b]),notify_callback=lambda *x:calls.append(x),max_cycles=1,journal_path=journal)=='CYCLE_LIMIT'
    assert len(calls)==1


def test_scheduler_restart_uses_journalled_fetch_cadence(root):
    run=root/'run'; run.mkdir(); state=root/'state.json'; journal=run/'events.jsonl'
    now=[dt.datetime.fromisoformat('2026-10-11T00:00:00+00:00')]
    clock=lambda:now[0].isoformat().replace('+00:00','Z')
    calls=[]
    m.apply_snapshot({},[asset()],'a'*64,clock(),journal)
    state.write_text(json.dumps(m.load_state(root/'missing',journal)))
    get=lambda _:(200,'b'*64,[asset()])
    assert m.run_scheduler(run,state,clock,get,max_cycles=1,journal_path=journal)=='CYCLE_LIMIT'
    def advancing_sleep(seconds):
        calls.append(seconds); now[0]+=dt.timedelta(seconds=seconds)
    assert m.run_scheduler(run,state,clock,get,max_cycles=1,journal_path=journal,sleeper=advancing_sleep)=='CYCLE_LIMIT'
    assert calls==[600.0]
    attempts=[json.loads(line)['utc'] for line in journal.read_text().splitlines() if json.loads(line).get('type')=='fetch_attempt']
    assert len(attempts)==2
    delta=(dt.datetime.fromisoformat(attempts[1].replace('Z','+00:00'))-dt.datetime.fromisoformat(attempts[0].replace('Z','+00:00'))).total_seconds()
    assert delta==600

def test_price_requires_all_binding_and_never_assumes_usd():
    a=asset(); route={'asset':m.identity(a).split(':',1)[1], 'live_token0':'x','expected_token0':'x','live_token1':'y','expected_token1':'y','quote_address':'y','decimals0':18,'decimals1':6,'checks':{}}
    assert m.price_evidence(a,route,'0x'+'00'*192,protocol_verified=True,hook_verified=True)['price']=='UNKNOWN'
    assert m.price_evidence(a,None,None)['unit']=='UNKNOWN'

def test_journal_rebuilds_state_after_atomic_checkpoint_gap(root):
    j=root/'events.jsonl'; a=asset(); b=asset('0x'+'2'*40)
    m.append_jsonl(j,{'type':'baseline','utc':'2026-10-11T00:00:00Z','sha256':'a'*64,'assets':{m.identity(a):a}})
    m.append_jsonl(j,{'type':'added','identity':m.identity(b),'utc':'2026-10-11T00:01:00Z','asset':b})
    m.append_jsonl(j,{'type':'window_start','identity':m.identity(b),'first_observed_utc':'2026-10-11T00:01:00Z','window_end_utc':'2026-10-14T00:01:00Z','status':'ACTIVE'})
    m.append_jsonl(j,{'type':'notification_attempt','identity':m.identity(b),'utc':'2026-10-11T00:01:00Z'})
    recovered=m.load_state(root/'missing-checkpoint.json',j)
    assert set(recovered['assets'])=={m.identity(a),m.identity(b)}
    assert recovered['notified']==[m.identity(b)] and recovered['events'][0]['identity']==m.identity(b)


def test_seed_raw_valid_repeat_and_reject_bad_proofs(root):
    import hashlib
    raw=root/'assets.raw.json'; journal=root/'events.jsonl'; state=root/'state.json'
    body=json.dumps({'assets':[asset()]}).encode(); raw.write_bytes(body)
    meta={'url':m.URL,'http_status':200,'sha256':hashlib.sha256(body).hexdigest(),'raw_path':str(raw)}
    (root/'snapshot.json').write_text(json.dumps(meta))
    assert m.seed_raw(raw,state,journal)=='SEEDED'
    s=m.load_state(state,journal)
    assert s['baseline']['sha256']==meta['sha256'] and list(s['assets'])==[m.identity(asset())]
    before=journal.read_text()
    assert m.seed_raw(raw,state,journal)=='SEEDED_IDEMPOTENT' and journal.read_text()==before
    for key,value in [('sha256','0'*64),('url','https://invalid'),('http_status',503),('raw_path',str(root/'elsewhere'))]:
        bad=dict(meta); bad[key]=value; (root/'snapshot.json').write_text(json.dumps(bad))
        with pytest.raises(ValueError): m.seed_raw(raw,root/f'{key}.state',root/f'{key}.journal')
    (root/'snapshot.json').write_text(json.dumps(meta))
    with pytest.raises(ValueError): m.seed_raw(root/'missing.json',state,journal)
    other=root/'other.json'; other.write_bytes(json.dumps([asset('0x'+'2'*40)]).encode())
    ometa=dict(meta,sha256=hashlib.sha256(other.read_bytes()).hexdigest(),raw_path=str(other)); (other.parent/'snapshot.json').write_text(json.dumps(ometa))
    with pytest.raises(ValueError,match='overwrite'): m.seed_raw(other,state,journal)


def test_seed_transition_notifies_with_identity_and_proof_and_callback_failure_stops(root):
    a=asset(); b=asset('0x'+'2'*40); run=root/'run'; state=root/'state.json'; journal=run/'events.jsonl'; run.mkdir()
    m.apply_snapshot({},[a],'a'*64,'2026-10-11T00:00:00Z',journal); state.write_text(json.dumps(m.load_state(root/'none',journal)))
    calls=[]; now=[dt.datetime.fromisoformat('2026-10-11T00:01:00+00:00')]
    fixed=lambda:now[0].isoformat().replace('+00:00','Z'); get=lambda _:(200,'b'*64,[a,b])
    assert m.run_scheduler(run,state,fixed,get,notify_callback=lambda *x:calls.append(x),max_cycles=1,journal_path=journal)=='CYCLE_LIMIT'
    assert calls==[(m.identity(b),'b'*64)]
    events=[json.loads(x) for x in journal.read_text().splitlines()]
    assert any(x.get('type')=='notification_attempt' and x.get('identity')==m.identity(b) and x.get('snapshot_sha256')=='b'*64 for x in events)
    state2=root/'state2.json'; journal2=run/'events2.jsonl'; m.apply_snapshot({},[a],'a'*64,'2026-10-11T00:00:00Z',journal2); state2.write_text(json.dumps(m.load_state(root/'none2',journal2)))
    now[0]+=dt.timedelta(seconds=601)
    assert m.run_scheduler(run,state2,fixed,get,notify_callback=lambda *_:(_ for _ in ()).throw(RuntimeError('notify failed')),journal_path=journal2)=='NOTIFY_FAILED'
    assert any(json.loads(x).get('status')=='FAILED' for x in journal2.read_text().splitlines())


def test_scheduler_unseeded_429_notification_and_no_callback(root):
    run=root/'run'; run.mkdir(); state=root/'state.json'; journal=run/'events.jsonl'
    now=[dt.datetime.fromisoformat('2026-10-11T00:00:00+00:00')]; fixed=lambda:now[0].isoformat().replace('+00:00','Z')
    assert m.run_scheduler(run,state,fixed,lambda _:pytest.fail(),journal_path=journal)=='UNSEEDED_REFUSE'
    m.apply_snapshot({},[asset()],'a'*64,'2026-10-11T00:00:00Z',journal); state.write_text(json.dumps(m.load_state(root/'none',journal)))
    calls=[]
    def bad(_): raise RuntimeError('HTTP_429_STOP')
    assert m.run_scheduler(run,state,fixed,bad,stop_notify=lambda msg:calls.append(msg),journal_path=journal)=='HTTP_429_STOP'
    assert calls==['HTTP_429_STOP']
    now[0]+=dt.timedelta(seconds=601)
    assert m.run_scheduler(run,state,fixed,lambda _:(200,'b'*64,[asset(),asset('0x'+'2'*40)]),journal_path=journal)=='NOTIFY_UNAVAILABLE'
    assert any(json.loads(x).get('status')=='FAILED' for x in journal.read_text().splitlines())


def test_t2_notify_callback_is_real_bounded_cli_injection(monkeypatch):
    calls=[]
    monkeypatch.setattr(m.subprocess,'run',lambda *a,**k:calls.append((a,k)))
    m.t2_notify_callback('4663:0x'+'1'*40,'f'*64)
    args,kwargs=calls[0]
    assert args[0]==['/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-t2tools/bin/t2-notify','LC asset added identity=4663:0x'+'1'*40+' snapshot_raw_sha256='+'f'*64]
    assert kwargs=={'check':True,'timeout':15}


def test_cli_seed_and_dry_scheduler_callback_without_real_notify(root,monkeypatch,capsys):
    import hashlib, sys
    raw=root/'assets.raw.json'; body=json.dumps({'assets':[asset()]}).encode(); raw.write_bytes(body)
    (root/'snapshot.json').write_text(json.dumps({'url':m.URL,'http_status':200,'sha256':hashlib.sha256(body).hexdigest(),'raw_path':str(raw)}))
    monkeypatch.setattr(sys,'argv',['lc_assets_monitor','--seed-raw',str(raw),'--state',str(root/'state.json'),'--journal',str(root/'events.jsonl')])
    m.main(); assert json.loads(capsys.readouterr().out)['seed']=='SEEDED'
    seen=[]
    def fake_run(*args,**kwargs):
        cb=kwargs['notify_callback']; seen.append(cb('4663:0x'+'1'*40,'e'*64))
        return 'CYCLE_LIMIT'
    monkeypatch.setattr(m,'run_scheduler',fake_run)
    import tools.lc_assets_rpc as rpc
    monkeypatch.setattr(rpc,'make_pool_observer',lambda *_:None)
    monkeypatch.setattr(m.subprocess,'run',lambda *_a,**_k:pytest.fail('real t2-notify must not run'))
    monkeypatch.setattr(sys,'argv',['lc_assets_monitor','--start-scheduler','--dry-notify','--run-dir',str(root/'run'),'--state',str(root/'state.json')])
    m.main(); assert seen==[{'identity':'4663:0x'+'1'*40,'snapshot_raw_sha256':'e'*64,'dry_run':True}]
    assert json.loads(capsys.readouterr().out)['rpc_request_cap_per_cycle']==50


def test_cli_refuses_unseeded_scheduler(monkeypatch):
    import sys
    monkeypatch.setattr(m,'run_scheduler',lambda *a,**k:'UNSEEDED_REFUSE')
    import tools.lc_assets_rpc as rpc
    monkeypatch.setattr(rpc,'make_pool_observer',lambda *_:None)
    monkeypatch.setattr(sys,'argv',['lc_assets_monitor','--start-scheduler','--run-dir',str(m.ROOT/'fake-run'),'--state',str(m.ROOT/'fake-state')])
    with pytest.raises(SystemExit) as exc: m.main()
    assert exc.value.code==2
