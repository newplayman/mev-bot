import importlib.util, json, subprocess, sys, hashlib
from pathlib import Path
import pytest
ROOT=Path(__file__).resolve().parents[1]
def loadmod(name,path):
    s=importlib.util.spec_from_file_location(name,path);m=importlib.util.module_from_spec(s);sys.modules[name]=m;s.loader.exec_module(m);return m
mod=loadmod('r046_analyze',ROOT/'tools/r046_analyze.py')
collect=loadmod('r046_collect',ROOT/'tools/r046_collect.py')
def topic(a):return '0x'+'0'*24+a[2:].lower()
def event(sig,address,bh,tx,bn,idx,topics,data,ti=1,**kw):return {'address':address,'topics':[sig,*topics],'data':data,'blockHash':bh,'transactionHash':tx,'blockNumber':hex(bn),'transactionIndex':hex(ti),'logIndex':hex(idx),'removed':False,**kw}
def datawords(*xs):return '0x'+''.join(f'{x%(1<<256):064x}' for x in xs)
def pool_proof(fields):
    evidence={k:v for k,v in fields.items() if k in ('address','manager','poolId','hook','token0','token1')}
    evidence.update(chain_id=4663,block_hash='0x'+'9'*64,receipt_identity=['0x'+'9'*64,'0x'+'8'*64])
    sha=hashlib.sha256(json.dumps(evidence,sort_keys=True,separators=(',',':')).encode()).hexdigest()
    return sha,{'source':'frozen-receipt-backed-token0-token1-proof.json','block_hash':'0x'+'9'*64,'verified':True,'sha256':sha,'evidence':evidence}
def fixture(family='v2',kind='cycle',trigger_block='same'):
    ex='0x'+'1'*40;p1='0x'+'2'*40;p2='0x'+'3'*40;manager='0x'+'6'*40;a='0x'+'a'*40;b='0x'+'b'*40;bh='0x'+'c'*64
    tx='0x'+'d'*64;tr='0x'+'e'*64;dummy='0x'+'f'*64;dummy2='0x'+'6'*64;parent='0x'+'8'*64
    pools=[]
    for pool,pid in ((p1,'0x'+'4'*64),(p2,'0x'+'5'*64)):
        fields=({'manager':manager,'poolId':pid,'hook':mod.ZERO} if family=='v4' else {'address':pool})|{'token0':a,'token1':b}
        sha,bproof=pool_proof(fields)
        if family=='v4':pools.append({'kind':'v4',**fields,'hook_status':'no_hook','proof_sha256':sha,'binding_proof':bproof})
        else:pools.append({'kind':family,**fields,'proof_sha256':sha,'binding_proof':bproof})
    def swap(pool,pid,txh,bn,idx,ti,amount_in,amount_out,reverse=False):
        x,y=(b,a) if reverse else (a,b)
        if family=='v2':sig=mod.V2;topics=[topic(ex),topic(ex)];vals=(0,amount_in,amount_out,0) if reverse else (amount_in,0,0,amount_out);dat=datawords(*vals)
        elif family=='v3':sig=mod.V3;topics=[topic(ex),topic(ex)];v0,v1=((-amount_out,amount_in) if reverse else (amount_in,-amount_out));dat=datawords(v0,v1,0,0,0)
        else:sig=mod.V4;topics=[pid,topic(ex)];v0,v1=((-amount_out,amount_in) if reverse else (amount_in,-amount_out));dat=datawords(v0,v1,0,0,0,0)
        return event(sig,manager if family=='v4' else pool,bh,txh,bn,idx,topics,dat,ti)
    logs=[]
    ep1=manager if family=='v4' else p1;ep2=manager if family=='v4' else p2
    if kind=='cycle':
        logs += [swap(p1,'0x'+'4'*64,tx,20,0,1,100,90),swap(p2,'0x'+'5'*64,tx,20,1,1,90,110,True)]
        logs += [event(mod.TRANSFER,a,bh,tx,20,2,[topic(ex),topic(ep1)],datawords(100),1),event(mod.TRANSFER,b,bh,tx,20,3,[topic(ep1),topic(ex)],datawords(90),1),event(mod.TRANSFER,b,bh,tx,20,4,[topic(ex),topic(ep2)],datawords(90),1),event(mod.TRANSFER,a,bh,tx,20,5,[topic(ep2),topic(ex)],datawords(110),1)]
    elif kind=='mint':
        logs=[event(mod.TRANSFER,a,bh,tx,20,0,[topic(mod.ZERO),topic(ex)],datawords(10),1)]
    elif kind=='loss':
        logs += [swap(p1,'0x'+'4'*64,tx,20,0,1,100,90),swap(p2,'0x'+'5'*64,tx,20,1,1,90,80,True)]
        logs += [event(mod.TRANSFER,a,bh,tx,20,2,[topic(ex),topic(ep1)],datawords(100),1),event(mod.TRANSFER,b,bh,tx,20,3,[topic(ep1),topic(ex)],datawords(90),1),event(mod.TRANSFER,b,bh,tx,20,4,[topic(ex),topic(ep2)],datawords(90),1),event(mod.TRANSFER,a,bh,tx,20,5,[topic(ep2),topic(ex)],datawords(80),1)]
    elif kind=='zero_transfer':logs=[event(mod.TRANSFER,a,bh,tx,20,0,[topic(ex),topic(p1)],datawords(10),1)]
    receipts=[];traces=[];transactions=[];executor_proof={ex:[]}
    def addtx(txh,bhash,bn,ti,to,logs0,value='0x0'):
        rr={'blockHash':bhash,'blockNumber':hex(bn),'transactionHash':txh,'transactionIndex':hex(ti),'from':ex,'to':to,'status':'0x1','gasUsed':'0x5208','effectiveGasPrice':'0x3b9aca00','logs':logs0}
        calls=[{'from':ex,'to':l['address'],'value':'0x0','type':'CALL'} for l in logs0 if l.get('topics',[None])[0] in (mod.V2,mod.V3,mod.V4)]
        tt={'blockHash':bhash,'txHash':txh,'tracer':'callTracer','complete':True,'result':{'from':ex,'to':to,'value':value,'type':'CALL','calls':calls}}
        txx={'blockHash':bhash,'blockNumber':hex(bn),'transactionIndex':hex(ti),'hash':txh,'from':ex,'to':to,'value':value}
        receipts.append(rr);traces.append(tt);transactions.append(txx);executor_proof[ex].append({'receipt_identity':[bhash,txh],'trace_identity':[bhash,txh]})
    addtx(tx,bh,20,1,ex,logs)
    if trigger_block=='prev':
        bh0=parent;bn0=19
    else:bh0=bh;bn0=20
    trg=[swap(p1,'0x'+'4'*64,tr,bn0,0,0,1,1)]+[event(mod.TRANSFER,a,bh0,tr,bn0,1,[topic(ex),topic(ep1)],datawords(1),0),event(mod.TRANSFER,b,bh0,tr,bn0,2,[topic(ep1),topic(ex)],datawords(1),0)]
    for log in trg:log['blockHash']=bh0
    addtx(tr,bh0,bn0,0,p1,trg)
    manifest={'run_id':'run','machine_id':'host','seq_start':1,'seq_end':3,'empty_seqs':[]}
    feed=[{'run_id':'run','machine_id':'host','seq':1,'ordinal':0,'mono_ns':100,'hash':tr},{'run_id':'run','machine_id':'host','seq':1,'ordinal':1,'mono_ns':100,'hash':dummy},{'run_id':'run','machine_id':'host','seq':2,'ordinal':0,'mono_ns':150,'hash':dummy2},{'run_id':'run','machine_id':'host','seq':3,'ordinal':0,'mono_ns':200,'hash':tx}]
    blocks=[{'hash':bh,'number':'0x14','parentHash':parent},{'hash':parent,'number':'0x13','parentHash':'0x'+'7'*64}]
    policy={'source':'synthetic pre-block raw dust bounds','verified':True,'declared_before_block':'0x13','bounds':{'native':1}}
    policy['sha256']=hashlib.sha256(json.dumps(policy,sort_keys=True,separators=(',',':')).encode()).hexdigest()
    return {'fixture_notice':'FAKE synthetic fixture; no real feed/profit evidence','run_manifest':{'run_id':'run','machine_id':'host','clock':'CLOCK_MONOTONIC'},'frame_manifest':[manifest],'feed':feed,'executor_addresses':[ex],'executor_proof':executor_proof,'pools':pools,'receipts':receipts,'traces':traces,'transactions':transactions,'blocks':blocks,'declared_dust_raw':{'native':1},'dust_policy':policy,'cycle_evidence':{tx:{'closed_assets':[b],'dust_native':{'native':999999999999}}}}

@pytest.mark.parametrize('family',['v2','v3','v4'])
def test_production_fake_full_receipt_transfer_trace_cycle_and_trigger(family):
    out=mod.analyze(fixture(family));assert out['n_eligible_arbs']==1 and out['n_delta_known']==1
    row=out['rows'][0];assert row['legs']==2 and row['amount_raw']==100 and row['start_net_gain_raw']==10 and row['profit_usd'] is None
    assert row['flow_before_fees'].get('native',0)==0 and row['flow_after_execution_gas'].get('native',0)==-21000000000000
    assert row['net_profit'] is None and row['fee_coverage']['l1_data_fee']=='UNKNOWN'
    assert row['trigger_status']=='CANDIDATE_NOT_CAUSAL' and row['delta_ms']==0.0001
    assert not any(x.startswith(('MALFORMED_OR_UNBOUND_LOG','TRACE_ROOT_')) for x in out['issues'])
def test_cycle_evidence_tag_ignored_zero_mint_loss_and_missing_swaps():
    d=fixture();d['receipts'][0]['logs']=[l for l in d['receipts'][0]['logs'] if l['topics'][0].lower()!=mod.TRANSFER];assert mod.analyze(d)['n_eligible_arbs']==0
    d=fixture();d['cycle_evidence'][d['receipts'][0]['transactionHash']]={'closed_assets':[d['pools'][0]['token0']],'dust_native':{'native':999999999999}};assert mod.analyze(d)['n_eligible_arbs']==1
    assert mod.analyze(fixture(kind='mint'))['n_eligible_arbs']==0
    assert mod.analyze(fixture(kind='loss'))['n_eligible_arbs']==0
    assert mod.analyze(fixture(kind='zero_transfer'))['n_eligible_arbs']==0
def test_root_loss_plus_zero_mint_is_rejected_by_production_cli(tmp_path):
    d=fixture(kind='loss');r=d['receipts'][0];ex=d['executor_addresses'][0];a=d['pools'][0]['token0']
    r['logs'].append(event(mod.TRANSFER,a,r['blockHash'],r['transactionHash'],20,6,[topic(mod.ZERO),topic(ex)],datawords(100),1))
    src=tmp_path/'root-counterexample.json';out=tmp_path/'root-counterexample-out.json';src.write_text(json.dumps(d))
    run=subprocess.run([sys.executable,str(ROOT/'tools/r046_analyze.py'),'--input',str(src),'--out',str(out)],capture_output=True,text=True,timeout=10)
    assert run.returncode==0 and json.loads(out.read_text())['n_eligible_arbs']==0
    assert 'ZERO_ADDRESS_MINT_TO_TX_PARTICIPANT' in json.loads(out.read_text())['issues']
def test_pool_liquidity_events_and_unknown_abi_fail_closed_with_coverage():
    for topic0 in (mod.V3_MINT,mod.V3_BURN,mod.V4_MODIFY):
        d=fixture();r=d['receipts'][0];pool=d['pools'][0]['address']
        r['logs'].append(event(topic0,pool,r['blockHash'],r['transactionHash'],20,6,[topic('0x'+'1'*40)],'0x'+'0'*64,1))
        o=mod.analyze(d);assert o['n_eligible_arbs']==0
    d=fixture();r=d['receipts'][0];pool=d['pools'][0]['address']
    r['logs'].append(event('0x'+'1'*64,pool,r['blockHash'],r['transactionHash'],20,6,[topic('0x'+'1'*40)],'0x',1))
    o=mod.analyze(d);assert o['n_eligible_arbs']==0 and o['coverage_unknown']==1
def test_verified_weth_deposit_is_the_only_zero_mint_exception():
    d=fixture();r=d['receipts'][0];ex=d['executor_addresses'][0];weth='0x'+'a'*40
    r['logs'].extend([event(mod.DEPOSIT,weth,r['blockHash'],r['transactionHash'],20,6,[topic(ex)],datawords(1),1),event(mod.TRANSFER,weth,r['blockHash'],r['transactionHash'],20,7,[topic(mod.ZERO),topic(ex)],datawords(1),1)])
    evidence={'address':weth,'chain_id':4663,'block_hash':r['blockHash'],'receipt_identity':[r['blockHash'],r['transactionHash']],'code_hash':'0x'+'9'*64}
    proof={'address':weth,'verified':True,'source':'synthetic code-hash and receipt binding fixture','block_hash':r['blockHash'],'evidence':evidence}
    proof['sha256']=hashlib.sha256(json.dumps(evidence,sort_keys=True,separators=(',',':')).encode()).hexdigest()
    d['weth_wrapper_proofs']=[proof]
    d['declared_dust_raw']['0x'+'a'*40]=1;d['dust_policy']['bounds']=dict(d['declared_dust_raw']);d['dust_policy'].pop('sha256')
    d['dust_policy']['sha256']=hashlib.sha256(json.dumps(d['dust_policy'],sort_keys=True,separators=(',',':')).encode()).hexdigest()
    assert mod.analyze(d)['n_eligible_arbs']==1
    d['weth_wrapper_proofs']=[]
    assert mod.analyze(d)['n_eligible_arbs']==0
def test_declared_dust_is_prehashed_and_capped_cannot_swallow_token_debt():
    d=fixture();r=d['receipts'][0];b=d['pools'][0]['token1'];r['logs'].append(event(mod.TRANSFER,b,r['blockHash'],r['transactionHash'],20,6,[topic('0x'+'9'*40),topic(d['executor_addresses'][0])],datawords(2),1))
    d['declared_dust_raw']={b:999};d['dust_policy']={'source':'fake frozen policy','verified':True,'declared_before_block':'0x13','bounds':{b:999}}
    d['dust_policy']['sha256']=hashlib.sha256(json.dumps(d['dust_policy'],sort_keys=True,separators=(',',':')).encode()).hexdigest()
    assert mod.analyze(d)['n_eligible_arbs']==0
def test_same_frame_is_not_ordered_and_previous_block_parent_link_is_used():
    d=fixture();d['feed'][0]['seq']=3;d['feed'][0]['ordinal']=1;d['feed'][0]['mono_ns']=200;d['feed'][3]['seq']=3;d['feed'][3]['ordinal']=2;d['feed'][3]['mono_ns']=200
    o=mod.analyze(d);assert o['n_eligible_arbs']==1 and o['n_delta_known']==0
    assert o['rows'][0]['trigger_status']=='SAME_FRAME_UNORDERED'
    o=mod.analyze(fixture(trigger_block='prev'));assert o['n_delta_known']==1
def test_nonarb_pool_touch_trigger_and_bad_receipt_trigger():
    d=fixture();d['receipts'][1]['logs']=[];o=mod.analyze(d)
    assert o['n_delta_known']==1 and o['rows'][0]['trigger_hash']==d['receipts'][1]['transactionHash']
    d=fixture();d['traces'][1].pop('blockHash');o=mod.analyze(d);assert o['n_delta_known']==0
def test_ours_baseline_pairs_arrivals_not_ack():
    d=fixture();d['frame_manifest'][0]['seq_end']=4;ph='0x'+'7'*64
    d['feed'].append({'run_id':'run','machine_id':'host','seq':4,'ordinal':0,'mono_ns':300,'hash':ph})
    d['probes']=[{'route':'official','trigger_hash':d['receipts'][1]['transactionHash'],'probe_hash':ph,'ack':{'accepted':True}}]
    o=mod.analyze(d);assert o['ours_route']['official_n']==1 and o['ours_route']['probe_pair_rows'][0]['delta_ms']==0.0002
    assert o['ours_route']['probe_pair_rows'][0]['ack_ignored'] is True and o['ours_route']['comparison']=='UNKNOWN'
def test_pool_binding_unknown_and_manager_poolids_do_not_crosswire():
    d=fixture('v4');d['pools'][0]['hook_status']='unknown';o=mod.analyze(d)
    assert o['n_eligible_arbs']==0 and 'V4_BINDING_OR_HOOK_UNKNOWN' in o['issues']
    d=fixture('v4');d['pools'][1]['poolId']=d['pools'][0]['poolId'];assert mod.analyze(d)['n_eligible_arbs']==0
def test_hook_topbot_and_amount_band_are_visible_when_frozen_labels_supplied():
    d=fixture('v4');hook='0x'+'7'*40
    for p in d['pools']:
        p['hook']=hook;p['hook_status']='hooked';p['pool_tier']='top';sha,bproof=pool_proof(p);p['proof_sha256']=sha;p['binding_proof']=bproof
    a=d['pools'][0]['token0'];d['amount_bands_raw']={a:[{'max':100,'label':'small'}]}
    o=mod.analyze(d);assert o['rows'][0]['hook_status']=='hooked' and o['rows'][0]['pool_tier']=='top' and o['rows'][0]['amount_band']=='small'
def test_full_identity_malformed_transfer_conflicts_and_duplicate_receipts_quarantine():
    d=fixture();d['traces'][0].pop('blockHash');assert mod.analyze(d)['n_eligible_arbs']==0
    d=fixture();d['receipts'][0]['logs'][2]['topics'][1]='0x1234';assert mod.analyze(d)['n_eligible_arbs']==0
    d=fixture();dup=json.loads(json.dumps(d['receipts'][0]));dup['status']='0x0';d['receipts'].append(dup);assert mod.analyze(d)['n_eligible_arbs']==0
    d=fixture();d['traces'][0]['complete']=False;assert mod.analyze(d)['n_eligible_arbs']==0
    d=fixture();d['transactions'][0]['to']='0x'+'9'*40;assert mod.analyze(d)['n_eligible_arbs']==0
def test_feed_multi_tx_seq_is_valid_gap_isolated_and_adapter_needs_manifest():
    d=fixture();o=mod.analyze(d);assert 'FEED_COVERAGE_UNKNOWN' not in o['issues']
    d['feed'][2]['seq']=9;o=mod.analyze(d);assert o['n_eligible_arbs']==1 and o['n_delta_known']==0
    x=mod.adapt_input({'feed':[{'run_id':'r','machine_id':'m','seq':1,'ordinal':0,'recv_monotonic_ns':1,'recv_wall_ns':2,'tx_hash':'0x'+'a'*64}]})
    assert x['feed'][0]['mono_ns']==1 and x['run_manifest_status']=='UNKNOWN'
    d=fixture();d['feed']=[f for f in d['feed'] if f['seq']!=2];d['frame_manifest'][0]['empty_seqs']=[2]
    assert 'FEED_FRAME_GAP' not in mod.analyze(d)['issues']
    d=fixture();d['run_manifest'].update(wall_start_ns=0,wall_end_ns=50)
    for f in d['feed']:f['wall_ns']=100
    o=mod.analyze(d);assert 'FEED_TIMESTAMP_OUTSIDE_RUN' in o['issues'] and o['n_delta_known']==0
def test_native_receipt_value_requires_canonical_tx_and_missing_gas_unknown():
    d=fixture();d['transactions'][0]['value']='0x10';o=mod.analyze(d);assert o['n_eligible_arbs']==0
    d=fixture();d['receipts'][0].pop('gasUsed');o=mod.analyze(d);assert o['n_eligible_arbs']==1 and o['rows'][0]['fee_coverage']['execution_gas']=='UNKNOWN' and o['rows'][0]['net_profit'] is None
def test_trace_native_inflow_is_in_executor_net_and_must_fit_dust():
    d=fixture();ex=d['executor_addresses'][0]
    d['traces'][0]['result']['calls'].append({'from':'0x'+'7'*40,'to':ex,'value':'0x5','type':'CALL'})
    o=mod.analyze(d);row=next(x for x in o['rejected_receipts'] if x['tx_hash']==d['receipts'][0]['transactionHash'])
    assert row['net']['native']==5 and o['n_eligible_arbs']==0
def test_usd_uses_proven_same_block_net_assets_and_never_receipt_amount_usd():
    d=fixture();bh=d['receipts'][0]['blockHash'];a=d['pools'][0]['token0'];d['receipts'][0]['amount_usd']=999999;d['receipts'][0]['gasUsed']='0x1';d['receipts'][0]['effectiveGasPrice']='0x1';d['receipts'][0]['l1Fee']='0x0'
    d['token_decimals']={a:0,'native':0};d['prices']={}
    for asset,usd in ((a,'1'),('native','2')):
        evidence={'asset':asset,'block_hash':bh,'usd':usd};sha=hashlib.sha256(json.dumps(evidence,sort_keys=True,separators=(',',':')).encode()).hexdigest()
        d['prices'][asset]={'asset':asset,'block_hash':bh,'usd':usd,'source':'same-block frozen fixture price','evidence':evidence,'proof_sha256':sha}
    row=mod.analyze(d)['rows'][0];assert row['profit_usd']=='8' and row['usd_status']=='PRICED_SAME_BLOCK_NET_FLOW'
def test_execution_and_present_l1_fees_only_reduce_post_flow_profit():
    d=fixture();r=d['receipts'][0];r['l1Fee']='0x1f4';other='0x'+'9'*40
    d['transactions'][0]['from']=other;r['from']=other;d['traces'][0]['result']['from']=other
    o=mod.analyze(d);row=o['rows'][0]
    assert o['n_eligible_arbs']==1 and row['start_net_gain_raw']==10
    assert row['flow_before_fees'].get('native',0)==0
    assert row['flow_after_execution_gas'].get('native',0)==-21000000000000
    assert row['net_profit'].get('native',0)==-21000000000500
    assert row['fee_coverage']=={'execution_gas':'KNOWN','l1_data_fee':'KNOWN'}
def test_authentic_frozen_rpc_receipt_trace_without_block_identity_stays_unknown():
    base=ROOT/'tests/fixtures/gen_gh_rh_incumbent';receipt=json.loads((base/'p3_v2v3_receipt.json').read_text());trace_rows=json.loads((base/'p3_v2v3_block_trace.json').read_text())
    trace=next(x for x in trace_rows if x.get('txHash')==receipt.get('transactionHash'))
    d={'receipts':[receipt],'traces':[trace],'transactions':[],'feed':[],'executor_addresses':[],'pools':[]}
    out=mod.analyze(d)
    assert 'MISSING_TRACES_IDENTITY' in out['issues'] and out['n_eligible_arbs']==0
def test_cli_end_to_end_fake_fixture_and_csv(tmp_path):
    d=fixture();src=tmp_path/'in.json';out=tmp_path/'out.json';csvp=tmp_path/'rows.csv';src.write_text(json.dumps(d))
    r=subprocess.run([sys.executable,str(ROOT/'tools/r046_analyze.py'),'--input',str(src),'--out',str(out),'--csv',str(csvp)],capture_output=True,text=True,timeout=10)
    result=json.loads(out.read_text());assert r.returncode==0 and result['n_eligible_arbs']==1 and 'tx_hash' in csvp.read_text()
    row=result['rows'][0];assert row['flow_before_fees'].get('native',0)==0 and row['flow_after_execution_gas'].get('native',0)==-21000000000000
    assert row['net_profit'] is None and row['profit_usd'] is None and row['fee_coverage']['l1_data_fee']=='UNKNOWN'
def test_collector_raw_capture_adapter_canonicalizes_trace_identity_only_after_fulltx_join(tmp_path):
    d=fixture();directory=tmp_path/'capture';directory.mkdir();bh=d['blocks'][0]['hash'];block=dict(d['blocks'][0],transactions=d['transactions'])
    trace_items=[{'txHash':t['txHash'],'result':t['result']} for t in d['traces']]
    requests=[{'jsonrpc':'2.0','id':'block','method':'eth_getBlockByNumber','params':['0x14',True]},{'jsonrpc':'2.0','id':'receipts','method':'eth_getBlockReceipts','params':['0x14']},{'jsonrpc':'2.0','id':'trace','method':'debug_traceBlockByNumber','params':['0x14',{'tracer':'callTracer'}]}]
    results=[{'jsonrpc':'2.0','id':'trace','result':trace_items},{'jsonrpc':'2.0','id':'receipts','result':d['receipts']},{'jsonrpc':'2.0','id':'block','result':block}]
    body=json.dumps(results,separators=(',',':')).encode();(directory/'ledger.jsonl').write_text(json.dumps({'phase':'window_collection','requests':requests})+'\n')
    raw={'phase':'window_collection','request_ids':['trace','receipts','block'],'response_raw_hex':body.hex(),'response_sha256':hashlib.sha256(body).hexdigest(),'response_truncated':False,'transport_error':None}
    (directory/'raw_http.jsonl').write_text(json.dumps(raw)+'\n')
    (directory/'run.json').write_text(json.dumps({'status':'READS_COMPLETE','preflight':{'chain_id':4663},'results':results,'run_manifest':{'run_id':'collector','machine_id':'node','clock':'CLOCK_MONOTONIC'}}))
    context={k:v for k,v in d.items() if k not in ('receipts','traces','transactions','blocks')};ctx=tmp_path/'context.json';ctx.write_text(json.dumps(context))
    adapted=mod.adapt_collector_capture(directory/'run.json',ctx);assert len(adapted['traces'])==2 and all(t['complete'] and t['blockHash']==bh for t in adapted['traces'])
    assert mod.analyze(adapted)['n_eligible_arbs']==1
    cli_out=tmp_path/'capture-analysis.json';cli=subprocess.run([sys.executable,str(ROOT/'tools/r046_analyze.py'),'--capture-run',str(directory/'run.json'),'--context',str(ctx),'--out',str(cli_out)],capture_output=True,text=True,timeout=10)
    assert cli.returncode==0 and json.loads(cli_out.read_text())['n_eligible_arbs']==1
    block['transactions']=block['transactions'][:-1];(directory/'run.json').write_text(json.dumps({'status':'READS_COMPLETE','preflight':{'chain_id':4663},'results':[{'jsonrpc':'2.0','id':'block','result':block},{'jsonrpc':'2.0','id':'receipts','result':d['receipts']},{'jsonrpc':'2.0','id':'trace','result':trace_items}]}))
    (directory/'ledger.jsonl').write_text(json.dumps({'phase':'window_collection','requests':requests})+'\n')
    results_bad=[{'jsonrpc':'2.0','id':'block','result':block},{'jsonrpc':'2.0','id':'receipts','result':d['receipts']},{'jsonrpc':'2.0','id':'trace','result':trace_items}];body_bad=json.dumps(results_bad,separators=(',',':')).encode();(directory/'raw_http.jsonl').write_text(json.dumps(dict(raw,request_ids=['block','receipts','trace'],response_raw_hex=body_bad.hex(),response_sha256=hashlib.sha256(body_bad).hexdigest()))+'\n')
    (directory/'run.json').write_text(json.dumps({'status':'READS_COMPLETE','preflight':{'chain_id':4663},'results':results_bad}))
    assert mod.analyze(mod.adapt_collector_capture(directory/'run.json',ctx))['n_eligible_arbs']==0
def test_collector_bounds_id_mapping_preflight_and_response_cap(monkeypatch,tmp_path):
    with pytest.raises(ValueError,match='1..100'):collect.validate([{'id':1,'method':'eth_chainId'}],101,10000,1)
    with pytest.raises(ValueError,match='callTracer'):collect.validate([{'jsonrpc':'2.0','id':1,'method':'debug_traceBlockByNumber','params':['0x1',{}]}],10,10000,1)
    client=collect.Client(tmp_path,max_requests=5,max_bytes=10000,endpoint='http://offline.invalid')
    class Resp:
        status=200
        def __enter__(self):return self
        def __exit__(self,*a):pass
        def read(self,n):return json.dumps([{'jsonrpc':'2.0','id':'b','result':'0x2'},{'jsonrpc':'2.0','id':'a','result':'0x1237'}]).encode()
    monkeypatch.setattr(collect.urllib.request,'urlopen',lambda *a,**k:Resp())
    got=client.call([{'jsonrpc':'2.0','id':'a','method':'eth_chainId','params':[]},{'jsonrpc':'2.0','id':'b','method':'eth_blockNumber','params':[]}],'test')
    assert [x['id'] for x in got]==['a','b'] and (tmp_path/'ledger.jsonl').exists() and (tmp_path/'raw_http.jsonl').exists()
    capdir=tmp_path/'cap';capped=collect.Client(capdir,max_requests=2,max_bytes=300,endpoint='http://offline.invalid')
    class TooLarge(Resp):
        def read(self,n):return b'x'*n
    monkeypatch.setattr(collect.urllib.request,'urlopen',lambda *a,**k:TooLarge())
    with pytest.raises(RuntimeError,match='response cap'):capped.call([{'jsonrpc':'2.0','id':'x','method':'eth_chainId','params':[]}],'cap')
    raw=json.loads((capdir/'raw_http.jsonl').read_text());assert raw['response_truncated'] is True and len(raw['response_raw_hex'])<=2*(300-raw['request_bytes'])
