import hashlib, socket, threading, time

import pytest
from scripts.liq_wsnet import r028_feed_provider as provider_mod
from scripts.liq_wsnet import r028_trigger_runner as runner
from tools.r037_posthoc_attribution import analyze

POOL='0x'+'11'*20; ROUTER='0x'+'22'*20; SELECTOR='0x12345678'

def test_proxy_trigger_has_candidate_set_without_pool_literal():
    calldata='0x'+SELECTOR[2:]+'00'*32
    event={'seq':1,'recv_monotonic_ns':1,'tx_hash':'0x'+'33'*32,'pool_address':'','candidate_pools':[POOL],
      'swap_topic':runner.SWAP_TOPIC,'match_method':'router_selector_proxy','router_address':ROUTER,
      'selector':SELECTOR,'calldata':calldata,'evidence_sha256':hashlib.sha256(bytes.fromhex(calldata[2:])).hexdigest()}
    got=runner.validate_trigger(event,[POOL],{ROUTER:[SELECTOR]})
    assert got.pool_address=='' and got.match_method=='router_selector_proxy'
    for change in ({'router_address':'0x'+'44'*20},{'selector':'0x87654321'},{'evidence_sha256':'0'*64}):
        with pytest.raises(runner.RunnerError): runner.validate_trigger({**event,**change},[POOL],{ROUTER:[SELECTOR]})

def test_global_send_cadence_boundary():
    assert runner.cadence_remaining_seconds(None, 1)==0
    assert runner.cadence_remaining_seconds(10,39.999)==pytest.approx(0.001)
    assert runner.cadence_remaining_seconds(10,40)==0

def test_close_interrupts_real_blocked_recv_and_releases_after_join(tmp_path):
    local,peer=socket.socketpair(); entered=threading.Event()
    class Client:
        sock=local
        def read_frame(self): entered.set(); return self.sock.recv(1)
        def close(self): self.sock.close()
    provider=provider_mod.NitroFeedProvider(POOL,{},client=Client(),lock_path=tmp_path/'lock')
    provider.lock_fd=provider_mod.feed_recorder.acquire_feed_lock(provider.lock_path)
    provider.reader=threading.Thread(target=provider._reader_loop,daemon=False); provider.reader.start()
    assert entered.wait(1)
    start=time.monotonic(); provider.close(); elapsed=time.monotonic()-start; peer.close()
    assert elapsed<=2 and provider.reader is None and provider.lock_fd is None

def test_posthoc_canonical_same_pool_proxy_and_no_swap():
    topic=runner.SWAP_TOPIC; sender='0x'+'aa'*20; probe='0x'+'bb'*20; pool='0x'+'cc'*20
    def row(tx,fr,b,i,logs): return {'tx_hash':tx,'from':fr,'block_number':b,'transaction_index':i,'block_hash':'0x'+'ee'*32,'removed':False,'receipt_status':'0x1','logs':logs}
    log={'address':pool,'topic0':topic,'kind':'V3','removed':False,'block_hash':'0x'+'ee'*32,'block_number':100}
    doc={'swap_topic':topic,'probe_eoa':probe,'window_blocks':10,'triggers':[{'tx_hash':'0x1','sender':sender,'trigger_role':'selector_proxy'}],
      'canonical_coverage':{'from_block':100,'through_block':110},
      'canonical_blocks':[{'number':100,'hash':'0x'+'ee'*32,'transactions':['0x0','0x0','0x1','0x3','0x2']},
                          *[{'number':n,'hash':'0x'+'ff'*32,'transactions':[]} for n in range(101,111)]],
      'transactions':[row('0x1',sender,100,2,[log]),row('0x2','0x'+'dd'*20,100,4,[log]) ]}
    result=analyze(doc)['results'][0]
    assert result['competitors'][0]['delta_blocks']==0 and result['competitors'][0]['delta_index']==2
    doc['transactions'][0]['logs']=[]
    assert analyze(doc)['results'][0]['status']=='NO_SWAP'

def test_posthoc_multi_pool_excludes_sender_and_probe_and_marks_reorg_unknown():
    topic=runner.SWAP_TOPIC; sender='0x'+'aa'*20; probe='0x'+'bb'*20; p1='0x'+'cc'*20; p2='0x'+'dd'*20
    def tx(h,fr,i,logs,block=100,bhash='0x'+'ee'*32):
        return {'tx_hash':h,'from':fr,'block_number':block,'transaction_index':i,'block_hash':bhash,
          'removed':False,'receipt_status':1,'logs':logs}
    l1={'address':p1,'topic0':topic,'kind':'V3','removed':False,'block_hash':'0x'+'ee'*32,'block_number':100}; l2={**l1,'address':p2}
    hashes=['0x1','0x2','0x3','0x4','0x5']
    doc={'swap_topic':topic,'probe_eoa':probe,'window_blocks':10,'canonical_coverage':{'from_block':100,'through_block':110},
      'canonical_blocks':[{'number':100,'hash':'0x'+'ee'*32,'transactions':hashes},
        *[{'number':n,'hash':'0x'+'ff'*32,'transactions':[]} for n in range(101,111)]],
      'triggers':[{'tx_hash':'0x1','sender':sender}],
      'transactions':[tx('0x1',sender,0,[l1,l2]),tx('0x2',sender,1,[l1]),tx('0x3',probe,2,[l1]),
        tx('0x4','0x'+'99'*20,3,[l1]),tx('0x5','0x'+'99'*20,4,[l1],bhash='0x'+'00'*32)]}
    result=analyze(doc)['results'][0]
    assert result['actual_pools']==sorted([p1,p2])
    assert result['competitors'][0]['tx_hash']=='0x4'
    assert result['competitors'][1]['status']=='NO_COMPETITOR_IN_WINDOW'
    assert analyze({**doc,'triggers':[{'tx_hash':'0x5'}]})['results'][0]['status']=='UNKNOWN'

def test_posthoc_accepts_captured_rpc_receipt_and_log_field_names():
    topic=runner.SWAP_TOPIC; tx='0x1'; bh='0x'+'ee'*32; pool='0x'+'cc'*20
    log={'address':pool,'topics':[topic],'blockHash':bh,'blockNumber':'0x64','transactionHash':tx}
    row={'transactionHash':tx,'from':'0x'+'aa'*20,'blockNumber':'0x64','transactionIndex':'0x0',
      'blockHash':bh,'status':'0x1','logs':[log]}
    doc={'window_blocks':1,'canonical_coverage':{'from_block':100,'through_block':101},
      'canonical_blocks':[{'number':100,'hash':bh,'transactions':[tx]}, {'number':101,'hash':'0x'+'ff'*32,'transactions':[]}],
      'triggers':[{'transactionHash':tx}], 'transactions':[row]}
    assert analyze(doc)['results'][0]['actual_pools']==[pool]

def test_new_evidence_hash_bound_and_tamper_rejected():
    import copy, json
    from pathlib import Path
    path=Path('ops/t2/liq/T001/R037-G018-EVIDENCE.json')
    if not path.exists(): pytest.skip('offline evidence builder not run yet')
    doc=json.loads(path.read_text())
    pools, trusted=runner._validate_r037_router_evidence(doc)
    assert len(pools)==5 and trusted==doc['trusted_router_selectors']
    bad=copy.deepcopy(doc); bad['samples'][0]['swap_log']['pool_address']='0x'+'aa'*20
    with pytest.raises(runner.RunnerError): runner._validate_r037_router_evidence(bad)
    bad=copy.deepcopy(doc); bad['samples'][0]['selector']='0xdeadbeef'
    with pytest.raises(runner.RunnerError): runner._validate_r037_router_evidence(bad)
    bad=copy.deepcopy(doc); bad['samples'][0].pop('calldata_sha256')
    with pytest.raises(runner.RunnerError): runner._validate_r037_router_evidence(bad)

def test_real_async_journal_three_trigger_two_cadence_e2e(tmp_path):
    import json
    from datetime import datetime, timezone
    from scripts.liq_wsnet.r028_funds_path import AppendOnlyJournal, AsyncAppendOnlyJournal
    from tests.test_r028_trigger_runner import FakeAdapter, full_config, EVENT, POOL
    utc_today=datetime.now(timezone.utc).date().isoformat()
    path=tmp_path/'r037-real-journal.jsonl'; run_id='r037-'+utc_today.replace('-','')+'T090100Z'
    base=AppendOnlyJournal(path,run_id)
    base.prior_spent=base.cumulative_spent=0
    base.today_trigger_count=0; base.route_samples={}; base.ledger_ready=True
    journal=AsyncAppendOnlyJournal(base)
    class AdvancingNonceAdapter(FakeAdapter):
        next_nonce=6
        def latest_nonce(self,deadline):
            n=self.next_nonce; self.next_nonce+=1; return n
    class TimedFeed:
        seq=0
        def next_event(self,deadline):
            time.sleep(min(1.0,max(0,deadline-time.monotonic())))
            self.seq+=1; ns=time.monotonic_ns()
            return {**EVENT,'seq':self.seq,'recv_monotonic_ns':ns,'match_monotonic_ns':ns}
    class TestClock:
        def __call__(self): return time.monotonic()
        def sleep(self,seconds): time.sleep(seconds)
    cfg=full_config(); cfg.update(run_timeout_seconds=120)
    clock=TestClock()
    work=runner.R028TriggerRunner(cfg,[POOL,'0x'+'55'*20],AdvancingNonceAdapter(),TimedFeed(),journal,
                                  clock=clock,sleep=clock.sleep,max_triggers=3,observation_timeout_seconds=0)
    results=work.run()
    journal.close()
    rows=[json.loads(line) for line in path.read_text().splitlines()]
    starts={}
    ack_routes={}
    for row in rows:
        if row['status']=='SEND_START':
            starts.setdefault(row['nonce'],[]).append((row['route'],row['send_start_mono_ns']))
        elif row['status']=='ACK':
            ack_routes.setdefault(row['nonce'],set()).add(row['route'])
    assert len(results)==3 and len(starts)==3
    ordered=sorted(starts.items())
    assert all({route for route,_ in group}=={'eira_az3','blockrazor_us'} for _,group in ordered)
    assert all(ack_routes[nonce]=={'eira_az3','blockrazor_us'} for nonce,_ in ordered)
    first_starts=[min(ts for _,ts in group) for _,group in ordered]
    assert all(b-a>=30_000_000_000 for a,b in zip(first_starts,first_starts[1:]))
    assert [r['status'] for r in rows].count('CADENCE_WAIT')==2
    assert [r['status'] for r in rows].count('CADENCE_RESUME')==2
    assert len([r for r in rows if r['status']=='SKIPPED_CADENCE'])>=50
    summary=runner.summarize_r028_journal(path,utc_today=utc_today)
    assert summary['unresolved_nonce_count']==0 and summary['today_trigger_count']==3
    source=tmp_path/'carry-source.jsonl'; source.write_bytes(path.read_bytes())
    ledger=tmp_path/'carry.json'; ledger.write_text(json.dumps({'coverage_complete':True,
      'through_utc':f'{utc_today}T00:00:00Z','cumulative_settled_usd':str(summary['cumulative_spent']),
      'today_settled_usd':str(summary['today_spent']),
      'source_journal':{'path':str(source),'sha256':hashlib.sha256(source.read_bytes()).hexdigest()}}))
    carry=runner.validate_budget_ledger(ledger,tmp_path/'independent.jsonl',utc_today=utc_today)
    assert carry['cumulative_spent']==summary['cumulative_spent'] and carry['settled_rows']==3
