import importlib.util, json, subprocess, sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location('r046_blockrank',ROOT/'tools/r046_blockrank.py')
rank=importlib.util.module_from_spec(spec);spec.loader.exec_module(rank)

def sample():
    h=lambda c:'0x'+c*64
    blocks=[{'hash':h('a'),'number':'0x10','transactions':[]},{'hash':h('b'),'number':'0x11','transactions':[]}]
    txs=[];receipts=[]
    for block,number,hashes in [(h('a'),16,['1','2']),(h('b'),17,['3','4','5'])]:
        for i,ch in enumerate(hashes):
            th=h(ch); txs.append({'hash':th,'blockHash':block,'blockNumber':hex(number),'transactionIndex':hex(i)})
            next(b for b in blocks if b['hash']==block)['transactions'].append({'hash':th,'blockHash':block,'blockNumber':hex(number),'transactionIndex':hex(i)})
            receipts.append({'transactionHash':th,'blockHash':block,'blockNumber':hex(number),'transactionIndex':hex(i)})
    a='0x'+'a'*40;b='0x'+'b'*40;pool='0x'+'c'*40;proofbh=h('9')
    evidence={'address':pool,'token0':a,'token1':b,'chain_id':4663,'block_hash':proofbh,'receipt_identity':[proofbh,h('8')]}
    import hashlib
    digest=hashlib.sha256(json.dumps(evidence,sort_keys=True,separators=(',',':')).encode()).hexdigest()
    pools=[{'kind':'v2','address':pool,'token0':a,'token1':b,'proof_sha256':digest,'binding_proof':{'evidence':evidence,'sha256':digest,'block_hash':proofbh,'source':'test','verified':True}}]
    word=lambda n:f'{n:064x}'
    trigger=receipts[0];trigger['logs']=[{'address':pool,'topics':[rank.accepted.V2,'0x'+'0'*24+a[2:],'0x'+'0'*24+b[2:]],'data':'0x'+word(5)+word(0)+word(0)+word(4),'blockHash':h('a'),'transactionHash':h('1'),'blockNumber':'0x10','transactionIndex':'0x0','logIndex':'0x0','removed':False}]
    closure=receipts[2];closure['logs']=[dict(trigger['logs'][0],blockHash=h('b'),transactionHash=h('3'),blockNumber='0x11',transactionIndex='0x0')]
    rows=[{'identity':[h('b'),h('3')],'trigger_hash':h('1'),'eligible':True,'trigger_valid':True,'pools':[pool],'legs':2,'hook_status':'no_hook','bot_identity':'0x'+'d'*40,'amount_band':'small','amount_usd':'2'}]
    return {'fixture_classification':'FAKE_ONLY: synthetic rank fixture; not real chain or profit evidence','blocks':blocks,'transactions':txs,'receipts':receipts,'accepted_rows':rows,'pools':pools,
      'trigger_events':[{'trigger_hash':h('1'),'block_hash':h('a'),'pool':pool,'k':1}],
      'probe_pairs':[{'trigger_hash':h('1'),'probe_hash':h('4')}],
      'probe_receipts':[receipts[3]],'legacy_rows':[{'delta_ms':1.0}]}

def test_block_position_rank_and_legacy_diagnostic_only():
    out=rank.analyze(sample());assert out['opponent_k1']['n']==1
    assert out['opponent_k1']['index_p50']==0 and out['ours_k1']['index_p50']==1
    d=sample();d['trigger_events']*=2;dedup=rank.analyze(d)
    assert dedup['opponent_k1']['n']==1 and dedup['opponent_k1']['same_pool_first_n']==1
    assert out['old_delta_ms']['speed_claim_allowed'] is False
    assert out['candidate_winner']['value'] is None and out['candidate_winner']['diagnostic_value'] is False and out['candidate_winner']['status']=='DEGENERATE'

def test_malformed_identity_and_double_count_are_unknown():
    d=sample();d['receipts'].append(dict(d['receipts'][0]));d['transactions'][0]['blockHash']='0x'+'f'*64
    out=rank.analyze(d);assert 'RECEIPT_IDENTITY_MISSING_OR_DUPLICATE' in out['issues']
    assert 'TX_BLOCK_IDENTITY_UNKNOWN' in out['issues']
    d=sample();d['accepted_rows'].append(dict(d['accepted_rows'][0]))
    assert 'ACCEPTED_ROW_IDENTITY_MISSING_OR_DUPLICATE' in rank.analyze(d)['issues']
    d=sample();d['blocks'][1].pop('transactions')
    assert 'TX_BLOCK_IDENTITY_UNKNOWN' in rank.analyze(d)['issues']

def test_nonarb_and_missing_trace_excluded_by_accepted_closure_rows():
    d=sample();d['accepted_rows'][0]['eligible']=False
    assert rank.analyze(d)['opponent_k1']['n']==0
    # Missing trace is encoded by the accepted production analyzer as ineligible.
    d=sample();d['accepted_rows'][0]['trigger_valid']=False
    assert rank.analyze(d)['opponent_k1']['n']==0

def test_conflicting_or_missing_nearest_trigger_and_incomplete_prefix_are_unknown():
    d=sample();d['accepted_rows'][0].pop('trigger_hash')
    out=rank.analyze(d);assert out['opponent_k1']['n']==0 and any('TRIGGER' in x['reason'] for x in out['unknown_opponent_rows'])
    d=sample();other=d['receipts'][1];other['logs']=[dict(d['receipts'][0]['logs'][0],blockHash=other['blockHash'],transactionHash=other['transactionHash'],blockNumber=other['blockNumber'],transactionIndex=other['transactionIndex'])]
    d['trigger_events'].append({'trigger_hash':other['transactionHash'],'block_hash':other['blockHash'],'pool':d['trigger_events'][0]['pool'],'k':1})
    out=rank.analyze(d);assert out['opponent_k1']['n']==0 and any('CONFLICT' in x['reason'] for x in out['unknown_opponent_rows'])
    d=sample();d['blocks'][1]['transactions']=[d['blocks'][1]['transactions'][1],d['blocks'][1]['transactions'][2],d['blocks'][1]['transactions'][0]]
    for tx in d['transactions']:
        if tx['blockHash']==d['blocks'][1]['hash']:
            tx['transactionIndex']={'0x3'+'3'*63:'0x2','0x4'+'4'*63:'0x0','0x5'+'5'*63:'0x1'}[tx['hash']]
    for rec in d['receipts']:
        if rec['blockHash']==d['blocks'][1]['hash']:
            rec['transactionIndex']={'0x3'+'3'*63:'0x2','0x4'+'4'*63:'0x0','0x5'+'5'*63:'0x1'}[rec['transactionHash']]
            for log in rec.get('logs',[]):log['transactionIndex']=rec['transactionIndex']
    for i,member in enumerate(d['blocks'][1]['transactions']):member['transactionIndex']=hex(i)
    d['receipts']=[x for x in d['receipts'] if x['transactionHash']!='0x'+'4'*64]
    out=rank.analyze(d);assert out['opponent_k1']['n']==0 and any(x['reason']=='PRECEDING_RECEIPT_COVERAGE_INCOMPLETE' for x in out['unknown_opponent_rows'])

def test_unknown_closure_swap_binding_and_unpriced_dimensions_stay_out_of_rank():
    d=sample();d['receipts'][2]['logs']=[]
    out=rank.analyze(d);assert out['opponent_k1']['n']==0 and any(x['reason']=='CLOSURE_SWAP_IDENTITY_OR_POOL_UNKNOWN' for x in out['unknown_opponent_rows'])
    d=sample();d['pools']=[]
    out=rank.analyze(d);assert out['opponent_k1']['n']==0 and any(x['reason']=='TRIGGER_POOL_BINDING_OR_SWAP_IDENTITY_UNKNOWN' for x in out['unknown_opponent_rows'])
    d=sample();d['accepted_rows'][0]['amount_usd']='UNKNOWN'
    out=rank.analyze(d);assert out['opponent_k1']['n']==0 and 'amount_usd' in out['unknown_rank_details'][0]['unknown_fields']
    d=sample();d['accepted_rows'][0]['hook_status']='unknown'
    out=rank.analyze(d);assert out['opponent_k1']['n']==0 and 'hook' in out['unknown_rank_details'][0]['unknown_fields']

def test_opponent_block_positions_are_reported_for_each_observed_k():
    d=sample();h=lambda c:'0x'+c*64;pool=d['pools'][0]['address'];bh=h('6');th=h('6')
    block={'hash':bh,'number':'0x12','transactions':[{'hash':th,'blockHash':bh,'blockNumber':'0x12','transactionIndex':'0x0'}]};d['blocks'].append(block)
    d['transactions'].append(dict(block['transactions'][0]));log=dict(d['receipts'][2]['logs'][0],blockHash=bh,transactionHash=th,blockNumber='0x12',transactionIndex='0x0')
    d['receipts'].append({'transactionHash':th,'blockHash':bh,'blockNumber':'0x12','transactionIndex':'0x0','logs':[log]})
    row=dict(d['accepted_rows'][0]);row['identity']=[bh,th];row['trigger_hash']=h('1');d['accepted_rows'].append(row)
    d['trigger_events'].append({'trigger_hash':h('1'),'block_hash':h('a'),'pool':pool,'k':2})
    out=rank.analyze(d);assert out['opponent_by_k']['1']['n']==1 and out['opponent_by_k']['2']['n']==1
    assert out['opponent_by_k']['2']['rows'][0]['preceding_same_pool_swap_tx_count']==0

def test_cli_produces_rank_runpack(tmp_path):
    d=sample(); accepted={'rows':d.pop('accepted_rows')}; src=tmp_path/'sample.json';ap=tmp_path/'accepted.json';out=tmp_path/'rank.json';src.write_text(json.dumps(d));ap.write_text(json.dumps(accepted))
    p=subprocess.run([sys.executable,str(ROOT/'tools/r046_blockrank.py'),'--input',str(src),'--accepted-analysis',str(ap),'--out',str(out)],capture_output=True,text=True)
    result=json.loads(out.read_text());assert p.returncode==0 and result['status']=='ANALYZED' and result['input_evidence_classification'].startswith('FAKE_ONLY')

def test_production_analyzer_to_rank_full_receipt_trace_e2e():
    import importlib.util
    ts=importlib.util.spec_from_file_location('analysis_tests',ROOT/'tests/test_r046_analysis.py');tm=importlib.util.module_from_spec(ts);ts.loader.exec_module(tm)
    d=tm.fixture(trigger_block='prev');d['fixture_classification']='FAKE_ONLY: synthetic trace fixture; not real-chain evidence';asset=d['pools'][0]['token0'];block=d['receipts'][0]['blockHash']
    evidence={'block_hash':block,'asset':asset};import hashlib
    digest=hashlib.sha256(json.dumps(evidence,sort_keys=True,separators=(',',':')).encode()).hexdigest()
    d['prices']={asset:{'usd':'1','block_hash':block,'source':'synthetic block-bound fixture','proof_sha256':digest,'evidence':evidence}}
    d['token_decimals']={asset:0};d['amount_bands_raw']={asset:[{'max':1000,'label':'small'}]}
    accepted_out=tm.mod.analyze(d);assert accepted_out['n_eligible_arbs']==1
    row=accepted_out['rows'][0];trigger_hash=row['trigger_hash'];tr=next(r for r in d['receipts'] if r['transactionHash']==trigger_hash)
    pool=row['pools'][0]
    rank_input={'blocks':d['blocks'],'transactions':d['transactions'],'receipts':d['receipts'],'pools':d['pools'],'accepted_rows':accepted_out['rows'],
      'trigger_events':[{'trigger_hash':trigger_hash,'block_hash':tr['blockHash'],'pool':pool,'k':1}], 'probe_pairs':[], 'legacy_rows':accepted_out['rows']}
    # The full next block has an identified preceding same-pool Swap by a
    # non-arbitrage tx. Include every transaction and receipt for the prefix.
    arb=next(t for t in d['transactions'] if t['hash']==row['identity'][1]);fullbh=arb['blockHash']
    prefix='0x'+'1'*64;members=[]
    prefix_tx={'hash':prefix,'blockHash':fullbh,'blockNumber':arb['blockNumber'],'transactionIndex':'0x0'}
    prefix_receipt={'transactionHash':prefix,'blockHash':fullbh,'blockNumber':arb['blockNumber'],'transactionIndex':'0x0','logs':[dict(tr['logs'][0],blockHash=fullbh,transactionHash=prefix,blockNumber=arb['blockNumber'],transactionIndex='0x0',logIndex='0x0')]}
    members=[prefix_tx,dict(arb,transactionIndex='0x1')]
    rank_input['transactions']=[t for t in rank_input['transactions'] if t['hash']!=arb['hash']]+members
    rank_input['receipts']=[r for r in rank_input['receipts'] if r['transactionHash']!=arb['hash']]+[prefix_receipt,dict(next(r for r in d['receipts'] if r['transactionHash']==arb['hash']),transactionIndex='0x1')]
    for block in rank_input['blocks']:
        if block['hash']==fullbh:block['transactions']=members
        else:block['transactions']=[t for t in rank_input['transactions'] if t['blockHash']==block['hash']]
    out=rank.analyze(rank_input)
    assert out['opponent_k1']['n']==1 and out['opponent_k1']['index_p50']==1
    assert out['opponent_k1']['rows'][0]['preceding_same_pool_swap_tx_count']==1
    assert out['opponent_k1']['rows'][0]['same_pool_first'] is False
    assert not any(x.startswith('TRIGGER_BLOCK_OR_SWAP_IDENTITY_UNKNOWN') for x in out['issues'])
    assert row['flow_after_execution_gas']['native']==-21000000000000 and row['net_profit'] is None
    # Missing root trace causes the accepted analyzer to reject the closure before ranking.
    d['traces']=[];bad=tm.mod.analyze(d);rank_input['accepted_rows']=bad['rows']
    assert rank.analyze(rank_input)['opponent_k1']['n']==0

def test_production_cli_two_closures_duplicate_events_and_union_preceding_swaps(tmp_path):
    import copy, hashlib
    ts=importlib.util.spec_from_file_location('analysis_tests',ROOT/'tests/test_r046_analysis.py');tm=importlib.util.module_from_spec(ts);ts.loader.exec_module(tm)
    d=tm.fixture(trigger_block='prev');d['fixture_classification']='FAKE_ONLY: synthetic production-pipeline fixture; not real-chain evidence';asset=d['pools'][0]['token0'];prev=d['receipts'][0]['blockHash']
    evidence={'block_hash':prev,'asset':asset};digest=hashlib.sha256(json.dumps(evidence,sort_keys=True,separators=(',',':')).encode()).hexdigest()
    d['prices']={asset:{'usd':'1','block_hash':prev,'source':'fixture block-bound price','proof_sha256':digest,'evidence':evidence}}
    d['token_decimals']={asset:0};d['amount_bands_raw']={asset:[{'max':1000,'label':'small'}]}
    original=next(x for x in d['transactions'] if x['hash']==d['receipts'][0]['transactionHash'])
    original_r=next(x for x in d['receipts'] if x['transactionHash']==original['hash'])
    original_t=next(x for x in d['traces'] if x['txHash']==original['hash'])
    clone_hash='0x'+'7'*64;clone=copy.deepcopy(original);clone.update(hash=clone_hash,transactionIndex='0x2')
    clone_r=copy.deepcopy(original_r);clone_r.update(transactionHash=clone_hash,transactionIndex='0x2')
    for log in clone_r['logs']:log.update(transactionHash=clone_hash,transactionIndex='0x2')
    clone_t=copy.deepcopy(original_t);clone_t['txHash']=clone_hash;clone_t['result']['transactionIndex']='0x2' if 'transactionIndex' in clone_t['result'] else None
    d['transactions'].append(clone);d['receipts'].append(clone_r);d['traces'].append(clone_t)
    executor=d['executor_addresses'][0];d['executor_proof'][executor].append({'receipt_identity':[clone['blockHash'],clone_hash],'trace_identity':[clone['blockHash'],clone_hash]})
    d['feed'].append(dict(d['feed'][-1],ordinal=1,hash=clone_hash))
    # Preceding non-arbitrage transaction emits identified Swaps at both actual
    # closure pools; it must count once in the pool union.
    prefix_hash='0x'+'8'*64;prefix=copy.deepcopy(original);prefix.update(hash=prefix_hash,transactionIndex='0x0',value='0x0')
    prefix_r=copy.deepcopy(original_r);prefix_r.update(transactionHash=prefix_hash,transactionIndex='0x0',status='0x1')
    prefix_r['logs']=[copy.deepcopy(log) for log in original_r['logs'] if log['topics'][0].lower() in (tm.mod.V2,tm.mod.V3,tm.mod.V4)]
    for i,log in enumerate(prefix_r['logs']):log.update(transactionHash=prefix_hash,transactionIndex='0x0',logIndex=hex(i))
    d['transactions'].append(prefix);d['receipts'].append(prefix_r)
    d['blocks'][0]['transactions']=[prefix,dict(original,transactionIndex='0x1'),clone]
    d['blocks'][1]['transactions']=[x for x in d['transactions'] if x['blockHash']==d['blocks'][1]['hash']]
    trigger=next(x for x in d['receipts'] if x['transactionHash']==next(f['hash'] for f in d['feed'] if f['hash']!=clone_hash and f['hash']!=original['hash']))
    pool=d['pools'][0]['address']
    d['trigger_events']=[{'trigger_hash':trigger['transactionHash'],'block_hash':trigger['blockHash'],'pool':pool,'k':1}]*2
    src=tmp_path/'prod-input.json';accepted_out=tmp_path/'accepted.json';rank_out=tmp_path/'rank.json';src.write_text(json.dumps(d))
    a=subprocess.run([sys.executable,str(ROOT/'tools/r046_analyze.py'),'--input',str(src),'--out',str(accepted_out)],capture_output=True,text=True,timeout=10)
    assert a.returncode==0,json.dumps({'stdout':a.stdout,'stderr':a.stderr})
    accepted=json.loads(accepted_out.read_text());assert accepted['n_eligible_arbs']>=2
    p=subprocess.run([sys.executable,str(ROOT/'tools/r046_blockrank.py'),'--input',str(src),'--accepted-analysis',str(accepted_out),'--out',str(rank_out)],capture_output=True,text=True,timeout=10)
    assert p.returncode==0,json.dumps({'stdout':p.stdout,'stderr':p.stderr})
    ranked=json.loads(rank_out.read_text());assert ranked['opponent_k1']['n']==2
    assert ranked['opponent_k1']['same_pool_first_n']==0 and ranked['opponent_k1']['same_pool_first_rate']==0
    second=next(x for x in ranked['opponent_k1']['rows'] if x['tx_hash']==clone_hash)
    assert second['preceding_same_pool_swap_tx_count']==2 and len(second['preceding_swap_identities'])==2
    assert ranked['opponent_k1']['same_pool_first_rate_status']=='DEGENERATE'
    # Control with the same two accepted closures and canonical prefix receipt,
    # but no preceding Swap in the non-arbitrage tx: one of two is first (0.5).
    control=copy.deepcopy(d);control_prefix=next(r for r in control['receipts'] if r['transactionHash']==prefix_hash);control_prefix['logs']=[]
    control_src=tmp_path/'prod-control.json';control_out=tmp_path/'control-rank.json';control_src.write_text(json.dumps(control))
    cp=subprocess.run([sys.executable,str(ROOT/'tools/r046_blockrank.py'),'--input',str(control_src),'--accepted-analysis',str(accepted_out),'--out',str(control_out)],capture_output=True,text=True,timeout=10)
    assert cp.returncode==0,json.dumps({'stdout':cp.stdout,'stderr':cp.stderr})
    control_rank=json.loads(control_out.read_text())
    assert control_rank['opponent_k1']['n']==2 and control_rank['opponent_k1']['same_pool_first_n']==1
    assert control_rank['opponent_k1']['same_pool_first_rate']==0.5
