import csv, importlib.util, json
from pathlib import Path

SPEC=importlib.util.spec_from_file_location('r045n',Path(__file__).parents[1]/'tools/r045n_v4_multihop.py')
m=importlib.util.module_from_spec(SPEC);SPEC.loader.exec_module(m)

def word(v): return f'{v%(1<<256):064x}'
def signedword(v,b): return word(v)
def addr_topic(a): return '0x'+'0'*24+a[2:]
def v4log(pool_id,tx,bn,bh,ti,li,a0=10,a1=-9,emitter=None):
    words=[a0,a1,7,8,-3,500]
    return {'address':emitter or m.MANAGER,'topics':[m.V4_TOPIC,pool_id,addr_topic('0x'+'9'*40)],
      'data':'0x'+''.join(word(x) for x in words),'transactionHash':tx,'blockNumber':hex(bn),'blockHash':bh,
      'transactionIndex':hex(ti),'logIndex':hex(li)}
def v3log(pool,tx,bn,bh,ti,li,sender,recipient,a0,a1):
    data='0x'+''.join(word(x) for x in (a0,a1,7,8,-3))
    return {'address':pool,'topics':[m.r045i.TOPIC_V3_SWAP,addr_topic(sender),addr_topic(recipient)],'data':data,
      'transactionHash':tx,'blockNumber':hex(bn),'blockHash':bh,'transactionIndex':hex(ti),'logIndex':hex(li)}
def transfer(token,frm,to,value,tx,bn,bh,ti,li):
    return {'address':token,'topics':[m.r045i.TOPIC_TRANSFER,addr_topic(frm),addr_topic(to)],'data':'0x'+word(value),
      'transactionHash':tx,'blockNumber':hex(bn),'blockHash':bh,'transactionIndex':hex(ti),'logIndex':hex(li)}

def test_runtime_topic_and_strict_abi_ranges():
    assert m.V4_TOPIC==m.r045i.get_keccak256(m.V4_SIGNATURE)
    pid='0x'+'1'*64; log=v4log(pid,'0x'+'a'*64,1,'0x'+'b'*64,0,0)
    p,e=m.parse_v4(log);assert e is None and (p['amount0'],p['amount1'],p['tick'],p['fee'])==(10,-9,-3,500)
    bad=json.loads(json.dumps(log));bad['topics'][2]='0x'+'1'*64;assert m.parse_v4(bad)[1]=='v4_sender_padding_or_length'
    bad=json.loads(json.dumps(log));bad['data']='0x'+bad['data'][2:]+'00';assert m.parse_v4(bad)[1]=='v4_data_length'
    for change,reason in [(lambda w:w.__setitem__(0,1<<127),'v4_int128_padding'),(lambda w:w.__setitem__(2,1<<160),'v4_uint160_range'),(lambda w:w.__setitem__(3,1<<128),'v4_uint128_range'),(lambda w:w.__setitem__(4,1<<24),'v4_int24_padding'),(lambda w:w.__setitem__(5,1<<24),'v4_uint24_range')]:
        x=json.loads(json.dumps(log));ws=[int(x['data'][2+i*64:2+(i+1)*64],16) for i in range(6)];change(ws);x['data']='0x'+''.join(word(i) for i in ws);assert m.parse_v4(x)[1]==reason
    bad=json.loads(json.dumps(log));bad['topics'][0]='0x'+'0'*64;assert m.parse_v4(bad)[1]=='v4_topic0_mismatch'

def test_actual_run_mixed_four_edge_v4_transfer_proof_and_poolid_key(tmp_path):
    tx='0x'+'a'*64;bh='0x'+'b'*64;bn=10;ti=2; pid='0x'+'1'*64
    tokens=['0x'+f'{i:040x}' for i in (11,12,13,14)]
    v4=v4log(pid,tx,bn,bh,ti,0,-10,9)
    # Exact aggregate transfer net is opposite to PoolManager deltas: trader paid token0 and received token1.
    logs=[v4,transfer(tokens[0],'0x'+'9'*40,m.MANAGER,10,tx,bn,bh,ti,1),transfer(tokens[1],m.MANAGER,'0x'+'9'*40,9,tx,bn,bh,ti,2)]
    registry={}
    for i in (1,2,3):
        p='0x'+f'{i:040x}';a=tokens[i];b=tokens[(i+1)%4]
        registry[p]=[a,b,'uniswap_v3',3000,'','0x'+'f'*40]
        logs.append(v3log(p,tx,bn,bh,ti,i+2,'0x'+'8'*40,'0x'+'7'*40,5,-4))
    receipt={'transactionHash':tx,'status':'0x1','blockNumber':hex(bn),'blockHash':bh,'transactionIndex':hex(ti),
      'from':'0x'+'8'*40,'to':'0x'+'7'*40,'logs':logs}
    rev=tmp_path/'rev.jsonl';tac=tmp_path/'tac.jsonl';reg=tmp_path/'registry.json';watch=tmp_path/'watch.json'
    rev.write_text(json.dumps(['eth_getTransactionReceipt',receipt])+'\n');tac.write_text('');reg.write_text(json.dumps(registry))
    watch.write_text(json.dumps({'pools':{pid:{'pool':pid,'is_v4':True,'venue':'uniswap_v4','token0':tokens[0],'token1':tokens[1],'hooks':'0x'+'0'*40}}}))
    # Fixture runner requires the actual frozen SHA, so test processor primitives as production functions and monkeypatch only SHA expectation.
    old=m.EXPECTED_WATCHLIST_SHA;m.EXPECTED_WATCHLIST_SHA=m.sha(watch)
    try:s=m._run(rev,tac,reg,watch,tmp_path/'out')
    finally:m.EXPECTED_WATCHLIST_SHA=old
    assert s['ge4_input_count']==1 and s['classification_counts']['EMPIRICALLY_CORROBORATED_CYCLE']==1
    row=next(csv.DictReader((tmp_path/'out'/'transactions.csv').open()))
    assert row['pool_sequence'].split('|')[0]==pid
    assert row['v4_sign_transfer_evidence']=='EXACT_SINGLE_V4_TRANSFER_CORROBORATION'
    assert s['strict_positive_unique_tx_count']==0 and s['primary_sign_semantics']=='PRIMARY_SIGN_SEMANTICS_UNVERIFIED'

def test_wrong_manager_unknown_id_hooked_nonclosed_repeat_and_removed_fail_closed():
    pid='0x'+'1'*64; tx='0x'+'a'*64
    p,e=m.parse_v4(v4log(pid,tx,1,'0x'+'b'*64,0,0,emitter='0x'+'2'*40));assert p is not None
    assert 'pool_key' not in p and p['pool_id']==pid
    a={'pool_key':pid,'token_in':'A','token_out':'B'};b={'pool_key':'P2','token_in':'B','token_out':'C'}
    c={'pool_key':'P3','token_in':'C','token_out':'D'};d={'pool_key':'P4','token_in':'D','token_out':'A'}
    assert m.classify([a,b,c,d])=='OBSERVED_SIMPLE_CYCLE_GE4'
    assert m.classify([a,b,c,{**d,'token_out':'X'}])=='OTHER_MULTISWAP'
    assert m.classify([a,b,c,{**d,'pool_key':pid}])=='OTHER_MULTISWAP'
    assert m.classify([a,b,c,{**d,'token_out':'B'}])=='OTHER_MULTISWAP'
    assert m.classify([a,b,None,d])=='DIRECTION_UNKNOWN'
    assert m.v4_transfer_sign_evidence([],[])==({},'NO_V4')
    removed=v4log(pid,tx,1,'0x'+'b'*64,0,0);removed['removed']=True
    logs,bad,reason=m.r045i.sanitize_receipt_logs([removed]);assert not bad and logs[0]['removed'] is True
    conflict=json.loads(json.dumps(removed));conflict['data']='0x00';logs,bad,reason=m.r045i.sanitize_receipt_logs([removed,conflict]);assert bad

def test_production_run_negative_v4_gates_and_receipt_identity(tmp_path):
    pid='0x'+'1'*64;tx='0x'+'a'*64;bh='0x'+'b'*64;bn=10;ti=2
    tokens=['0x'+f'{i:040x}' for i in (11,12,13,14)]
    def make(name, *, emitter=None, pool_id=None, hooks='0x'+'0'*40, sign=( -10,9), malformed=None, removed=False, cross_tx=False, conflict=False, extra=None, missing_transfer=False, second_v4=False):
        h='0x'+(name.encode().hex().ljust(64,'0'))[:64]
        pool_id=pool_id or ('0x'+name.encode().hex().ljust(64,'0'))
        logs=[v4log(pool_id,h,bn,bh,ti,0,*sign,emitter=emitter),
          transfer(tokens[0],'0x'+'9'*40,m.MANAGER,10,h,bn,bh,ti,1),
          transfer(tokens[1],m.MANAGER,'0x'+'9'*40,9,h,bn,bh,ti,2)]
        if missing_transfer: logs=logs[:1]+logs[2:]
        if extra=='bad_transfer': logs[1]['data']='0x12'
        if extra=='crosshash_transfer': logs[1]['transactionHash']='0x'+'f'*64
        if extra=='missing_identity': logs[1].pop('blockHash')
        if extra=='unknown_v4': logs.insert(1,v4log('0x'+'f'*64,h,bn,bh,ti,10))
        if extra=='wrong_manager_v4': logs.insert(1,v4log('0x'+'f'*64,h,bn,bh,ti,10,emitter='0x'+'2'*40))
        if extra=='manager_other': logs.append({'address':m.MANAGER,'topics':['0x'+'a'*64],'data':'0x','transactionHash':h,'blockNumber':hex(bn),'blockHash':bh,'transactionIndex':hex(ti),'logIndex':hex(9)})
        if second_v4: logs.insert(1,v4log(pool_id,h,bn,bh,ti,10,10,-9))
        if malformed=='padding': logs[0]['topics'][2]='0x'+'1'*64
        if malformed=='data': logs[0]['data']='0x12'
        if malformed=='topic': logs[0]['topics'][0]='0x'+'0'*64
        if removed: logs[0]['removed']=True
        if cross_tx: logs[0]['transactionHash']='0x'+'f'*64
        for i in (1,2,3):
            p='0x'+f'{i:040x}';logs.append(v3log(p,h,bn,bh,ti,i+2,'0x'+'8'*40,'0x'+'7'*40,5,-4))
        receipt={'transactionHash':h,'status':'0x1','blockNumber':hex(bn),'blockHash':bh,'transactionIndex':hex(ti),'logs':logs,'from':'0x'+'8'*40,'to':'0x'+'7'*40}
        return receipt,{'pool':pool_id,'is_v4':True,'venue':'uniswap_v4','token0':tokens[0],'token1':tokens[1],'hooks':hooks},conflict
    scenarios=[
      make('wrong-manager',emitter='0x'+'2'*40),
      make('unknown-pool',pool_id='0x'+'3'*64),
      make('hooked',hooks='0x'+'4'*40),
      make('sign-transfer-disagree',sign=(10,-9)),
      make('bad-padding',malformed='padding'),make('bad-data',malformed='data'),make('bad-topic',malformed='topic'),
      make('removed',removed=True),make('cross-tx',cross_tx=True),make('receipt-conflict',conflict=True)]
    scenarios += [make('bad-transfer',extra='bad_transfer'),make('crosshash-transfer',extra='crosshash_transfer'),
      make('missing-transfer-identity',extra='missing_identity'),make('missing-transfer',missing_transfer=True),
      make('known-plus-unknown-v4',extra='unknown_v4'),make('known-plus-wrong-manager-v4',extra='wrong_manager_v4'),make('manager-other-event',extra='manager_other'),
      make('two-v4-cancel',second_v4=True),make('hook-unknown',hooks=None)]
    rows=[];metadata={};conflict_receipts=[]
    for rec,meta,conf in scenarios:
        rows.append(['eth_getTransactionReceipt',rec])
        if meta['pool']!='0x'+'3'*64:metadata[meta['pool']]=meta
        if conf:
            other=json.loads(json.dumps(rec));other['from']='0x'+'6'*40;conflict_receipts.append(['eth_getTransactionReceipt',other])
    rev=tmp_path/'revenue.jsonl';tac=tmp_path/'tactics.jsonl';reg=tmp_path/'registry.json';watch=tmp_path/'watch.json';out=tmp_path/'out'
    rev.write_text(''.join(json.dumps(x)+'\n' for x in rows+conflict_receipts));tac.write_text('')
    reg.write_text(json.dumps({f'0x{i:040x}':[tokens[i],tokens[(i+1)%4],'uniswap_v3',3000,'','0x'+'f'*40] for i in (1,2,3)}))
    watch.write_text(json.dumps({'pools':metadata}))
    old=m.EXPECTED_WATCHLIST_SHA;m.EXPECTED_WATCHLIST_SHA=m.sha(watch)
    try:s=m._run(rev,tac,reg,watch,out)
    finally:m.EXPECTED_WATCHLIST_SHA=old
    assert s['ge4_input_count']<=18
    assert s['v4_decode_counts']['wrong_manager']>=1
    assert s['v4_decode_counts']['unknown_pool_id']>=1
    assert s['v4_decode_counts']['hooked_excluded']==1
    assert s['v4_decode_counts']['direction_unknown']>=1
    assert s['strict_scope']['receipt_conflicts']==1
    assert s['strict_scope']['excluded'].get('swap_identity_conflict_tx',0)>=1
    assert s['strict_scope']['excluded'].get('SIGN_EVIDENCE_INVALID_REMOVED_LOG',0)>=1
    assert s['strict_positive_unique_tx_count']==0
    assert all(x['classification']!='OBSERVED_SIMPLE_CYCLE_GE4' for x in csv.DictReader((out/'transactions.csv').open()))
    assert s['v4_decode_counts']['hook_unknown']>=1
    assert (out/'raw_review.csv').exists()
    unknown_rows=[x for x in csv.DictReader((out/'transactions.csv').open()) if x['classification']=='DIRECTION_UNKNOWN']
    assert len(unknown_rows)>0 and all(json.loads(x['transfer_audit'])['transfer_count']>=1 for x in unknown_rows)
    assert all(json.loads(x['transfer_audit'])['source_identities'] for x in unknown_rows)
    by_hash={x['tx_hash']:x for x in unknown_rows}
    def tx_for(name): return '0x'+(name.encode().hex().ljust(64,'0'))[:64]
    assert by_hash[tx_for('bad-transfer')]['v4_sign_transfer_evidence'].startswith('SIGN_EVIDENCE_INVALID_MALFORMED_TRANSFER')
    assert by_hash[tx_for('crosshash-transfer')]['v4_sign_transfer_evidence'].startswith('SIGN_EVIDENCE_INVALID_IDENTITY_CONFLICT')
    assert by_hash[tx_for('missing-transfer-identity')]['v4_sign_transfer_evidence'].startswith('SIGN_EVIDENCE_INVALID_IDENTITY_MISSING')
    assert by_hash[tx_for('missing-transfer')]['v4_sign_transfer_evidence']=='TRANSFER_NET_NOT_EXACT_OPPOSITE'
    assert by_hash[tx_for('known-plus-unknown-v4')]['v4_sign_transfer_evidence']=='AGGREGATE_NOT_PER_SWAP_PROOF'
    assert by_hash[tx_for('known-plus-wrong-manager-v4')]['v4_sign_transfer_evidence']=='AGGREGATE_NOT_PER_SWAP_PROOF'
    assert by_hash[tx_for('two-v4-cancel')]['v4_sign_transfer_evidence']=='AGGREGATE_NOT_PER_SWAP_PROOF'
    assert by_hash[tx_for('manager-other-event')]['v4_sign_transfer_evidence']=='SIGN_EVIDENCE_INVALID_MANAGER_OTHER_EVENT'

def test_pin_tamper_stops_before_receipt_parse(tmp_path,monkeypatch):
    src=tmp_path/'cache.jsonl';src.write_text('not json\n')
    pins=dict(m.EXPECTED_INPUT_SHA);pins[str(src)]='0'*64
    monkeypatch.setattr(m,'EXPECTED_INPUT_SHA',pins)
    with __import__('pytest').raises(ValueError,match='pinned input SHA mismatch'):
        m._run(src,tmp_path/'missing',tmp_path/'missing-reg',tmp_path/'missing-watch',tmp_path/'out')
