import importlib.util, json
from pathlib import Path

SPEC=importlib.util.spec_from_file_location('r045l',Path(__file__).parents[1]/'tools/r045l_multihop_analysis.py')
m=importlib.util.module_from_spec(SPEC);SPEC.loader.exec_module(m)

def edge(i,a,b,p=None):return {'pool':p or f'0x{i:040x}','token_in':a,'token_out':b,'amount_in':'10','amount_out':'9','venue':'uniswap_v2'}

def test_route_classifier_real_four_edge_direction_and_degradations():
    a,b,c,d='A','B','C','D'
    cycle=[edge(1,a,b),edge(2,b,c),edge(3,c,d),edge(4,d,a)]
    assert m.classify(cycle)=='OBSERVED_SIMPLE_CYCLE_GE4'
    assert m.classify(cycle[:3])=='LT4'
    assert m.classify(cycle[:-1]+[edge(4,d,'Z')])=='OTHER_MULTISWAP'
    assert m.classify([cycle[0],edge(2,'Q',c),cycle[2],cycle[3]])=='OTHER_MULTISWAP'
    assert m.classify([cycle[0],cycle[1],cycle[2],edge(1,d,a)])=='OTHER_MULTISWAP'
    assert m.classify([cycle[0],cycle[1],None,cycle[3]])=='UNKNOWN'

def test_direction_v2_v3_signed_and_unknown_pool():
    topic=lambda addr:'0x'+'0'*24+addr[2:]
    def words(vals):return '0x'+''.join(f'{v%(1<<256):064x}' for v in vals)
    info={'token0':'A','token1':'B','is_v2':True,'is_v3':False,'venue':'uniswap_v2'}
    log={'address':'0x'+'1'*40,'topics':[m.r045i.TOPIC_V2_SWAP,topic('0x'+'2'*40),topic('0x'+'3'*40)],'data':words([7,0,0,6]),'logIndex':'0x1'}
    e,err=m.directed(log,info);assert not err and (e['token_in'],e['token_out'])==('A','B')
    log['data']=words([7,0,6,0]);assert m.directed(log,info)[1]=='V2_DIRECTION_AMBIGUOUS'
    v3=dict(info,is_v2=False,is_v3=True)
    log['topics'][0]=m.r045i.TOPIC_V3_SWAP;log['data']=words([7,-6,1,1,0])
    e,err=m.directed(log,v3);assert not err and (e['token_in'],e['token_out'])==('A','B')
    log['data']=words([-7,6,1,1,0]);e,err=m.directed(log,v3);assert not err and (e['token_in'],e['token_out'])==('B','A')
    log['data']='0x12';assert m.directed(log,v3)[1].startswith('MALFORMED_')
    assert m.directed(log,None)[1]=='UNKNOWN_POOL_OR_V4'

def test_production_run_outputs_dynamic_fixture_summary(tmp_path):
    revenue=tmp_path/'a.jsonl';tactics=tmp_path/'b.jsonl';registry=tmp_path/'registry.json';out=tmp_path/'out'
    registry.write_text('{}')
    receipt={'transactionHash':'0x'+'a'*64,'status':'0x1','blockNumber':'0x10','from':'0x'+'b'*40,'to':'0x'+'c'*40,'gasUsed':'0x5208','effectiveGasPrice':'0x2','logs':[]}
    failed={'transactionHash':'0x'+'d'*64,'status':'0x0','blockNumber':'0x11','logs':[]}
    revenue.write_text(json.dumps(['eth_getTransactionReceipt',receipt])+'\n'+json.dumps(['eth_getTransactionReceipt',failed])+'\n');tactics.write_text('')
    s=m._run(revenue,tactics,registry,out,tmp_path/'absent-watchlist.json')
    assert s['candidate_tx_count']==0 and s['receipts']['successful_receipts_count']==1 and s['receipts']['failed_receipts_count']==1
    assert json.loads((out/'summary.json').read_text())['distribution']['raw_swap_tx_count']=={'1':0,'2':0,'3':0,'4':0,'5':0,'6+':0}

def test_same_index_conflict_and_removed_log_are_quarantined():
    log={'address':'0x'+'1'*40,'topics':['0xabc'],'data':'0x00','logIndex':'0x1'}
    same=dict(log)
    clean,bad,_=m.r045i.sanitize_receipt_logs([log,same]);assert not bad and len(clean)==1
    different=dict(log,data='0x01')
    _,bad,reason=m.r045i.sanitize_receipt_logs([log,different]);assert bad and 'internal_conflict' in reason
    assert m.classify([None,None,None,None])=='UNKNOWN'

def test_run_level_receipt_identity_and_real_v2_v3_cycle_fail_closed(tmp_path):
    import csv
    tx='0x'+'a'*64; bh='0x'+'b'*64; txi='0x2'; bn='0x10'
    pools=[f'0x{i:040x}' for i in range(1,5)]
    tokens=[f'0x{i:040x}' for i in range(11,15)]
    topic=lambda a:'0x'+'0'*24+a[2:]
    words=lambda vs:'0x'+''.join(f'{v%(1<<256):064x}' for v in vs)
    infos={}
    logs=[]
    for i,p in enumerate(pools):
        v2=i%2==0; ti,tj=tokens[i],tokens[(i+1)%4]
        infos[p]={'token0':ti,'token1':tj,'is_v2':v2,'is_v3':not v2,'venue':'uniswap_v2' if v2 else 'uniswap_v3'}
        if v2: topics=[m.r045i.TOPIC_V2_SWAP,topic('0x'+'1'*40),topic('0x'+'2'*40)]; data=words([9,0,0,8])
        else: topics=[m.r045i.TOPIC_V3_SWAP,topic('0x'+'1'*40),topic('0x'+'2'*40)]; data=words([9,-8,1,1,0])
        logs.append({'transactionHash':tx,'blockNumber':bn,'blockHash':bh,'transactionIndex':txi,'address':p,'topics':topics,'data':data,'logIndex':hex(i+1)})
    base={'transactionHash':tx,'blockNumber':bn,'blockHash':bh,'transactionIndex':txi,'status':'0x1','gasUsed':'0x5208','effectiveGasPrice':'0x2','from':'0x'+'c'*40,'to':'0x'+'d'*40,'logs':logs}
    def run_case(name, receipt, registry=infos, extra=None):
        d=tmp_path/name;d.mkdir(); rev=d/'revenue.jsonl'; tac=d/'tactics.jsonl';reg=d/'registry.json';out=d/'out'
        rows=[['eth_getTransactionReceipt',receipt]]+(extra or [])
        regdata={p:[v['token0'],v['token1'],v['venue']] for p,v in registry.items()}
        rev.write_text(''.join(json.dumps(x)+'\n' for x in rows));tac.write_text('');reg.write_text(json.dumps(regdata))
        s=m._run(rev,tac,reg,out,tmp_path/'absent-watchlist.json')
        return s,out
    good,out=run_case('positive',base)
    assert good['candidate_tx_count']==1
    row=next(csv.DictReader((out/'candidates_ge4.csv').open()))
    assert row['token_sequence']=='|'.join(tokens+[tokens[0]])
    assert row['tx_index']=='2' and row['identity_evidence']=='MATCH_ALL_4_FIELDS_PER_SWAP_LOG'
    assert row['gas_native_wei']=='42000'
    for name,mut in [('cross_tx',lambda l:l.update(transactionHash='0x'+'e'*64)),('cross_block',lambda l:l.update(blockNumber='0x11')),('cross_index',lambda l:l.update(transactionIndex='0x3'))]:
        r=json.loads(json.dumps(base));mut(r['logs'][0]);s,_=run_case(name,r);assert s['candidate_tx_count']==0 and s['distribution']['reject_reasons'].get('identity_conflict',0)==1
    r=json.loads(json.dumps(base));r['logs'][0]['logIndex']='bad';s,_=run_case('bad_log_index',r);assert s['candidate_tx_count']==0 and s['distribution']['reject_reasons'].get('log_invalid_logIndex')==1
    r=json.loads(json.dumps(base));r['logs'][0].pop('blockHash');s,_=run_case('missing_identity',r);assert s['candidate_tx_count']==0 and s['distribution']['reject_reasons'].get('identity_unknown')==1
    r=json.loads(json.dumps(base));r['logs'][0]['removed']=True;s,_=run_case('removed',r);assert s['distribution']['reject_reasons'].get('removed_log')==1
    second=json.loads(json.dumps(base));second['gasUsed']='0x1';s,_=run_case('receipt_conflict',base,extra=[['eth_getTransactionReceipt',second]]);assert s['distribution']['reject_reasons'].get('receipt_conflict')==1
    s,_=run_case('unknown_pool',base,registry={});assert s['candidate_tx_count']==0
    r=json.loads(json.dumps(base));r['logs'][0]['data']='0x12';s,_=run_case('malformed',r);assert s['candidate_tx_count']==0 and s['distribution']['reject_reasons'].get('swap_malformed_v2_data_invalid_data_length_expected_256_got_2')==1
    for name in ('nonclosed','fork','repeat_pool','repeat_token'):
        r=json.loads(json.dumps(base));ri=json.loads(json.dumps(infos))
        if name=='nonclosed': ri[pools[3]]['token1']=tokens[1]
        if name=='fork': r['logs'][1]['address']='0x'+'f'*40
        if name=='repeat_pool': r['logs'][3]['address']=pools[0]
        if name=='repeat_token': ri[pools[3]]['token1']=tokens[1]
        s,_=run_case(name,r,ri);assert s['candidate_tx_count']==0
    r=json.loads(json.dumps(base));r['logs']=r['logs'][:3];s,_=run_case('three_hop',r);assert s['raw3_negative_count']==1 and s['candidate_tx_count']==0
    r=json.loads(json.dumps(base));r.pop('gasUsed');s,out=run_case('missing_gas',r);assert s['candidate_tx_count']==1
    row=next(csv.DictReader((out/'candidates_ge4.csv').open()));assert row['gas_native_wei']=='UNKNOWN'
