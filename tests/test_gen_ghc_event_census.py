import hashlib, json, sys
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from tools.onchain_research import gen_ghc_event_census as c

def test_topics_include_distinct_pancake_signature_and_unverified_slipstream():
    assert c.TOPICS['v2']=='0xd78ad95fa46c994b6551d0da85fc275fe613ce37657fb8d5e3d130840159d822'
    assert c.TOPICS['v3_family']=='0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67'
    assert c.TOPICS['pancake_v3_type']=='0x19b47279256b2a23a1665c810c8d55a1758940ee09377d4f8d26497a3577dc83'
    assert len(set(c.QUERY_TOPICS))==4 and c.TOPICS['v4_type'] in c.QUERY_TOPICS

def test_range_limits_and_priority():
    m=json.loads(c.MANIFEST.read_text()); spans=c.intervals(m)
    assert all(0<=b-a<5000 for a,b,_ in spans)
    assert [x[2][0] for x in spans[:6]]==[f'p3_seg{i}' for i in range(1,7)]
    seen=set()
    for a,b,_ in spans:
        for x,y in seen: assert b<x or a>y
        seen.add((a,b))

def test_budget_reconciles_completion_once_and_keeps_orphan_charged(tmp_path,monkeypatch):
    p=tmp_path/'journal.jsonl'; monkeypatch.setattr(c,'BUDGET',p)
    c.init_budget(); assert c.budget_totals()==(449,8509401)
    c.append(p,{'type':'reserve','request_id':'tiny','reserve_bytes':100})
    c.append(p,{'type':'complete','request_id':'tiny','reserved_bytes':100,'actual_bytes':17})
    assert c.budget_totals()==(450,8509418)
    c.append(p,{'type':'reserve','request_id':'orphan','reserve_bytes':100})
    assert c.budget_totals()==(451,8509518)
    c.append(p,{'type':'complete','request_id':'tiny','reserved_bytes':100,'actual_bytes':0})
    try: c.budget_totals(); assert False
    except ValueError as e: assert 'duplicate budget completion' in str(e)

def test_budget_rejects_duplicate_reserve_and_unpaired_completion(tmp_path,monkeypatch):
    p=tmp_path/'journal.jsonl'; monkeypatch.setattr(c,'BUDGET',p); c.init_budget()
    c.append(p,{'type':'reserve','request_id':'same','reserve_bytes':1})
    c.append(p,{'type':'reserve','request_id':'same','reserve_bytes':1})
    try: c.budget_totals(); assert False
    except ValueError as e: assert 'duplicate request id' in str(e)
    p.write_text(''); c.init_budget()
    c.append(p,{'type':'complete','request_id':'orphan','actual_bytes':1,'reserved_bytes':1})
    try: c.budget_totals(); assert False
    except ValueError as e: assert 'without reservation' in str(e)

def test_rpc_allowlist_and_range_guard_before_dispatch(monkeypatch):
    calls=[]
    monkeypatch.setattr(c.urllib.request,'urlopen',lambda *a,**k:calls.append((a,k)))
    for method,params in [('debug_traceBlockByNumber',[]),('eth_getLogs',[{'fromBlock':'0x1','toBlock':'0x1389'}])]:
        try: c.request(method,params,'x'); assert False
        except ValueError: pass
    assert calls==[]

def _fixture_request(out,rid,span,logs,window='p3_seg1'):
    lo,hi=span; params=[{'fromBlock':hex(lo),'toBlock':hex(hi),'topics':[c.QUERY_TOPICS]}]
    payload=c.canon({'jsonrpc':'2.0','id':rid,'method':'eth_getLogs','params':params})
    body=c.canon({'jsonrpc':'2.0','id':rid,'result':logs})
    rp=f'raw/{rid}.body'; (out/rp).write_bytes(body)
    c.append(out/'ledger/requests.jsonl',{'state':'complete','status':200,'method':'eth_getLogs','request_id':rid,'span':[lo,hi],'window':window,'params':params,'params_sha256':c.sha(c.canon(params)),'request_body_sha256':c.sha(payload),'source_sha256':'fixture-source','raw_path':rp,'raw_sha256':c.sha(body),'response_bytes':len(body)})

def _log(block,ix,tx='0x'+'11'*32,address='0x'+'33'*20):
    return {'address':address,'topics':[c.TOPICS['v2'],'0x'+'00'*32,'0x'+'00'*32],'data':'0x'+'00'*128,'transactionHash':tx,'blockHash':'0x'+'22'*32,'blockNumber':hex(block),'transactionIndex':'0x0','logIndex':hex(ix),'removed':False}

def test_replay_checks_id_raw_and_full_request_binding(tmp_path):
    out=tmp_path/'in'; dest=tmp_path/'dest'; (out/'ledger').mkdir(parents=True); (out/'raw').mkdir()
    block=json.loads(c.MANIFEST.read_text())['input_basis']['segments'][0][0]
    _fixture_request(out,'rid',[block,block+4999],[],'p3_seg1|recent_7d')
    row=json.loads((out/'ledger/requests.jsonl').read_text()); body=(out/row['raw_path']).read_bytes()
    (out/row['raw_path']).write_bytes(c.canon({'id':'wrong','result':[]}));
    try: c.offline_replay(out,dest); assert False
    except ValueError as e: assert 'raw response tamper' in str(e)
    (out/row['raw_path']).write_bytes(body)
    row['span']=[block+1,block+5]
    (out/'ledger/requests.jsonl').write_text(c.canon(row).decode()+'\n')
    try: c.offline_replay(out,dest); assert False
    except ValueError as e: assert 'span/window' in str(e)

def test_wrong_response_id_rejected_even_when_raw_hash_matches(tmp_path):
    out=tmp_path/'in'; dest=tmp_path/'dest'; (out/'ledger').mkdir(parents=True); (out/'raw').mkdir()
    block=json.loads(c.MANIFEST.read_text())['input_basis']['segments'][0][0]
    _fixture_request(out,'rid',[block,block+4999],[],'p3_seg1|recent_7d')
    lp=out/'ledger/requests.jsonl'; row=json.loads(lp.read_text()); wrong=c.canon({'jsonrpc':'2.0','id':'wrong','result':[]})
    (out/row['raw_path']).write_bytes(wrong); row['raw_sha256']=c.sha(wrong); row['response_bytes']=len(wrong); lp.write_text(c.canon(row).decode()+'\n')
    try: c.offline_replay(out,dest); assert False
    except ValueError as e: assert 'wrong response id' in str(e)

def test_duplicate_ledger_completion_id_rejected(tmp_path):
    out=tmp_path/'in'; dest=tmp_path/'dest'; (out/'ledger').mkdir(parents=True); (out/'raw').mkdir()
    block=json.loads(c.MANIFEST.read_text())['input_basis']['segments'][0][0]
    _fixture_request(out,'rid',[block,block+4999],[],'p3_seg1|recent_7d')
    with (out/'ledger/requests.jsonl').open('a') as f: f.write((out/'ledger/requests.jsonl').read_text())
    try: c.offline_replay(out,dest); assert False
    except ValueError as e: assert 'duplicate completion id' in str(e)

def test_duplicate_identical_dedup_and_conflicting_identity_not_covered(tmp_path):
    out=tmp_path/'in'; dest=tmp_path/'dest'; (out/'ledger').mkdir(parents=True); (out/'raw').mkdir()
    block=json.loads(c.MANIFEST.read_text())['input_basis']['segments'][0][0]
    _fixture_request(out,'r0',[block,block+4999],[_log(block,1)],'p3_seg1|recent_7d')
    _fixture_request(out,'r1',[block,block+4999],[_log(block,1)],'p3_seg1|recent_7d')
    _fixture_request(out,'r2',[block,block+4999],[_log(block,1,address='0x'+'44'*20)],'p3_seg1|recent_7d')
    res=c.offline_replay(out,dest)
    assert res['duplicate_identical_count']==1 and res['conflict_count']==1
    assert res['events']==[] and res['coverage']==[]
    assert (dest/'replay.json').exists() and not (out/'replay.json').exists()

def test_same_transaction_swaps_form_candidate_and_legacy_topic_gap_is_explicit(tmp_path):
    out=tmp_path/'in'; dest=tmp_path/'dest'; (out/'ledger').mkdir(parents=True); (out/'raw').mkdir()
    block=json.loads(c.MANIFEST.read_text())['input_basis']['segments'][0][0]
    _fixture_request(out,'r0',[block,block+4999],[_log(block,1),_log(block,2)],'p3_seg1|recent_7d')
    res=c.offline_replay(out,dest)
    assert len(res['events'])==2 and len(res['candidates'])==1
    assert res['candidates'][0]['closed_arbitrage'] is False
    assert res['topic_coverage']['coverage_scope'].startswith('FOUR_VERIFIED')

def test_v4_candidate_retains_pool_id_topic():
    pool='0x'+'ab'*32
    log={'address':'0x'+'33'*20,'topics':[c.TOPICS['v4_type'],pool,'0x'+'00'*32],'data':'0x'+'00'*192,'transactionHash':'0x'+'11'*32,'blockHash':'0x'+'22'*32,'blockNumber':'0x10','transactionIndex':'0x0','logIndex':'0x1','removed':False}
    event=c.valid_log(log,16,16)
    assert event['topic_class']=='v4_type' and event['topics'][1]==pool
