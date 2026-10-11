import importlib.util
import json
from pathlib import Path

MODULE = Path(__file__).resolve().parents[1] / 'tools/r045t_unknown_topic_semantics.py'
spec = importlib.util.spec_from_file_location('r045t', MODULE)
r = importlib.util.module_from_spec(spec)
spec.loader.exec_module(r)


def word(value): return f'{value:064x}'
def event_topic(sig): return r.topic(sig)


def test_runtime_keccak_and_positive_layout_fixture_for_three_groups():
    # Synthetic fixtures only; they are not chain observations or deployed-address claims.
    sig = 'FeeCollected(address,uint256)'
    topic = event_topic(sig)
    abi = {'name':'FeeCollected','inputs':[{'type':'address','indexed':True},{'type':'uint256','indexed':False}]}
    sources = {topic:[{'signature':sig,'kind':'ABI_JSON','indexed':[True,False],'layout_known':True,'inputs':abi['inputs']}]}
    assert r.classify_sources(topic, sources)[0] == 'LOCAL_ABI_LAYOUT_MATCH'
    logs = [{'topics':[topic,'0x'+'0'*24+'1'*40],'data':'0x'+word(17)} for _ in range(3)]
    assert [r.abi_decode(x,abi)[0] for x in logs] == [['0x'+'1'*40,17]]*3


def test_multiple_same_hash_indexed_layouts_are_ambiguous():
    t=event_topic('Created(address,uint256)')
    sources={t:[{'kind':'ABI_JSON','signature':'Created(address,uint256)','indexed':[True,False],'layout_known':True},{'kind':'ABI_JSON','signature':'Created(address,uint256)','indexed':[False,True],'layout_known':True}]}
    assert r.classify_sources(t,sources)[0]=='AMBIGUOUS_LAYOUT'


def test_bad_source_sha_is_detectable():
    import tempfile, hashlib
    with tempfile.TemporaryDirectory() as d:
        p=Path(d)/'x.json';p.write_text('{}')
        assert r.sha(p)==hashlib.sha256(b'{}').hexdigest()
        assert r.sha(p)!='0'*64


def test_wrong_tx_block_hash_or_log_index_rejected():
    log={'transactionHash':'0x'+'1'*64,'blockNumber':'0x2','blockHash':'0x'+'2'*64,'transactionIndex':'0x0','logIndex':'0x3','removed':False,'topics':['0x'+'a'*64],'data':'0x'}
    assert r.validate_log(log,'0x'+'1'*64,2,'0x'+'2'*64,0,3)
    assert not r.validate_log(log,'0x'+'3'*64,2,'0x'+'2'*64,0,3)
    assert not r.validate_log(log,'0x'+'1'*64,2,'0x'+'4'*64,0,3)
    assert not r.validate_log(log,'0x'+'1'*64,2,'0x'+'2'*64,0,4)


def test_malformed_abi_and_dynamic_payload_fail_closed():
    log={'topics':['0x'+'a'*64],'data':'0x'+word(0)}
    dynamic={'inputs':[{'type':'string','indexed':False}]}
    assert r.abi_decode(log,dynamic)[1]=='DYNAMIC_OFFSET_BOUNDS'
    assert r.abi_decode(log,{'inputs':[{'type':'wat','indexed':False}]})[1]=='UNSUPPORTED_OR_DYNAMIC_TYPE:wat'
    assert r.abi_decode(log,{'inputs':[{'type':'uint256','indexed':False}]})[0]==[0]


def test_strict_padding_and_signed_bounds():
    log={'topics':['0x'+'a'*64],'data':'0x'+word(1<<160)}
    assert r.abi_decode(log,{'inputs':[{'type':'address','indexed':False}]})[1]=='ADDRESS_PADDING'
    log={'topics':['0x'+'a'*64],'data':'0x'+word(255)}
    assert r.abi_decode(log,{'inputs':[{'type':'int8','indexed':False}]})[1]=='INT_SIGN_PADDING'
    log={'topics':['0x'+'a'*64],'data':'0x'+word(1)+'00'}
    assert r.abi_decode(log,{'inputs':[{'type':'uint256','indexed':False}]})[1]=='DATA_WORD_ALIGNMENT'


def test_unknown_topic_never_gets_invented_name_and_degenerate_rule():
    unknown='0x'+'f'*64
    assert r.classify_sources(unknown,{})==('NO_MATCH',[])
    assert r.judgment(2,0)=='DEGENERATE_EXCLUDED'
    assert r.judgment(3,0)=='NO_LOCAL_SIGNATURE_MATCH'
    assert r.judgment(3,1)=='LOCAL_SIGNATURE_COVERAGE_FOUND'


def test_three_fixture_groups_are_explicitly_synthetic():
    fixture={'synthetic':True,'groups':[{'emitter':f'0x{i:040x}','topic0':event_topic('Created(uint256)')} for i in range(1,4)]}
    assert fixture['synthetic'] is True and len(fixture['groups'])==3


def test_getlogs_payload_must_match_exact_receipt_fields():
    receipt={'address':'0x'+'1'*40,'topics':['0x'+'a'*64],'data':'0x'+'00'*32,'transactionHash':'0x'+'b'*64,'blockNumber':'0x2','blockHash':'0x'+'c'*64,'transactionIndex':'0x0','logIndex':'0x3','removed':False}
    candidate=dict(receipt)
    assert r.receipt_payload_match(receipt,candidate)
    candidate['data']='0x'+'01'*32
    assert not r.receipt_payload_match(receipt,candidate)


def test_local_solidity_and_abi_fixture_provenance_and_layout(tmp_path):
    sol=tmp_path/'Local.sol'
    sol.write_text('contract X { event E(address indexed a, uint256 b); }')
    event_abi={'type':'event','name':'E','inputs':[{'type':'address','indexed':True},{'type':'uint256','indexed':False}]}
    abi=tmp_path/'A.json';abi.write_text(json.dumps([event_abi]))
    found=r.scan_local_sources(tmp_path)
    t=event_topic('E(address,uint256)')
    assert {x['kind'] for x in found[t]}=={'SOLIDITY_EVENT','ABI_JSON'}
    assert all(x['sha256'] for x in found[t])
    assert r.classify_sources(t,found)[0]=='LOCAL_ABI_LAYOUT_MATCH'


def test_dynamic_bounds_and_padding_are_strict():
    sigtopic='0x'+'d'*64; abi={'inputs':[{'type':'string','indexed':False}]}
    good='0x'+word(32)+word(3)+('616263'+'00'*29)
    assert r.abi_decode({'topics':[sigtopic],'data':good},abi)==(['abc'],None)
    bad='0x'+word(32)+word(3)+('616263'+'01'+'00'*28)
    assert r.abi_decode({'topics':[sigtopic],'data':bad},abi)[1]=='DYNAMIC_PADDING'
    oob='0x'+word(96)+word(0)
    assert r.abi_decode({'topics':[sigtopic],'data':oob},abi)[1]=='DYNAMIC_OFFSET_BOUNDS'


def test_bad_abi_shape_and_bad_source_digest_fail_closed(tmp_path):
    assert r.abi_decode({'topics':['0x'+'a'*64],'data':'0x'}, {'inputs':[None]})[1]=='MALFORMED_ABI'
    p=tmp_path/'source';p.write_text('event X();')
    assert not r.source_digest_ok(p,'0'*64)
    assert r.source_digest_ok(p,r.sha(p))


def test_fixed_pipeline_shape_to_csv_json_fixture_is_synthetic(tmp_path):
    import csv
    # Mimics the output path contract with synthetic local ABI and three emitters.
    sig='FeeCollected(address,uint256)'; t=event_topic(sig)
    abi={'type':'event','name':'FeeCollected','inputs':[{'type':'address','indexed':True},{'type':'uint256','indexed':False}]}
    (tmp_path/'Local.sol').write_text('contract X { event FeeCollected(address indexed account, uint256 amount); }')
    (tmp_path/'abi.json').write_text(json.dumps([abi]))
    sources=r.scan_local_sources(tmp_path)
    groups=[]
    for i in range(1,4):
        groups.append({'emitter':f'0x{i:040x}','topic0':t,'match_level':r.classify_sources(t,sources)[0],'synthetic':True})
    data=tmp_path/'path_fixture.json';data.write_text(json.dumps(groups))
    table=tmp_path/'path_fixture.csv'
    with table.open('w',newline='') as f:
        w=csv.DictWriter(f,fieldnames=['emitter','topic0','match_level','synthetic']);w.writeheader();w.writerows(groups)
    assert len(json.loads(data.read_text()))==3
    assert len(list(csv.DictReader(table.open())))==3
    assert all(x['synthetic'] and x['match_level']=='LOCAL_ABI_LAYOUT_MATCH' for x in groups)


def test_configured_production_entry_decodes_and_quarantines_bad_receipts(tmp_path):
    import hashlib
    root=tmp_path/'src'; root.mkdir(); sin=tmp_path/'s'; sin.mkdir(); out=tmp_path/'out'
    cache=tmp_path/'cache.jsonl'; registry=tmp_path/'registry.json'
    sig='FeeCollected(address,uint256)'; topic=event_topic(sig)
    abi={'type':'event','name':'FeeCollected','inputs':[{'type':'address','indexed':True},{'type':'uint256','indexed':False}]}
    (root/'events.json').write_text(json.dumps([abi]))
    emitters=[f'0x{i:040x}' for i in range(1,4)]
    groups=[]; top=[]; raws=[]; records=[]
    for gi,emitter in enumerate(emitters):
        pair=[emitter,topic]; top.append({'key':pair})
        txhashes=[]
        for j in range(3):
            tx='0x'+f'{gi*10+j+1:064x}'; bh='0x'+f'{gi+1:064x}'; txhashes.append(tx)
            log={'address':emitter,'topics':[topic,'0x'+'0'*63+'1'],'data':'0x'+word(17),'transactionHash':tx,'blockNumber':hex(100+gi*3+j),'blockHash':bh,'transactionIndex':'0x0','logIndex':'0x1','removed':False}
            receipt={'transactionHash':tx,'blockNumber':log['blockNumber'],'blockHash':bh,'transactionIndex':'0x0','status':'0x1','logs':[log]}
            records.append(['eth_getTransactionReceipt',receipt])
            if gi==0 and j==0:
                failed=dict(receipt,status='0x0'); records.append(['eth_getTransactionReceipt',failed])
                # An unrelated getLogs payload cannot repair or join a receipt.
                wrong=dict(log,data='0x'+word(99)); records.append(['eth_getLogs',[wrong]])
        groups.append({'key':pair,'events':3,'unique_txs':3,'unique_blocks':3,'tx_hashes':txhashes})
        raws.append({'group':pair,'log':{k:v for k,v in log.items()}})
    (cache).write_text(''.join(json.dumps(x)+'\n' for x in records)); registry.write_text('{}')
    for name,obj in [('top20.json',top),('groups.json',groups),('summary.json',{'inputs':{str(cache):r.sha(cache)},'registry':{'sha256':r.sha(registry)}}),('raw3.json',raws)]:
        (sin/name).write_text(json.dumps(obj))
    (sin/'root_manifest.json').write_text(json.dumps({n:r.sha(sin/n) for n in ('top20.json','groups.json','summary.json','raw3.json')}))
    result=r.run(out,root,sin,[cache],registry,source_pins={root/'events.json':r.sha(root/'events.json')})
    rows=json.loads((out/'groups.json').read_text())
    assert sum(x['decoded_shape_count'] for x in rows)>=3
    assert all(x['decoded_shape_count']<=2 for x in rows)
    assert all(x['receipt_join_status']=='JOINED' for x in rows[1:])
    assert rows[0]['receipt_join_status']=='JOIN_CARDINALITY_MISMATCH'
    assert rows[0]['joined_tx_count']==2  # success + failed variants quarantine that transaction
    assert rows[0]['decoded_shape_count']==2
    assert result['unique_tx_count_across_groups']==8
    assert result['matched_unique_tx_count']==8
    # Same production entry point with two local indexed layouts must abstain from decoding.
    (root/'conflict.json').write_text(json.dumps([{'type':'event','name':'FeeCollected','inputs':[{'type':'address','indexed':False},{'type':'uint256','indexed':True}]}]))
    ambiguous_out=tmp_path/'ambiguous-out'
    r.run(ambiguous_out,root,sin,[cache],registry)
    ambiguous_rows=json.loads((ambiguous_out/'groups.json').read_text())
    assert all(x['match_level']=='AMBIGUOUS_LAYOUT' and x['decoded_shape_count']==0 for x in ambiguous_rows)
    assert r.validate_log({'transactionHash':'0x'+'1'*64,'blockNumber':'0x1','blockHash':'0x'+'2'*64,'transactionIndex':'0x0','logIndex':'0x1','removed':False,'topics':[topic],'data':'0x'},'0x'+'3'*64,1,'0x'+'2'*64,0,1) is False
    try:
        r.run(tmp_path/'badout',root,sin,[cache],registry,source_pins={root/'events.json':'0'*64})
    except ValueError as e:
        assert 'SOURCE_SHA_MISMATCH' in str(e)
    else: assert False, 'bad source pin must reject the production run'


def test_dynamic_head_count_excludes_indexed_topics():
    topic='0x'+'a'*64
    abi={'inputs':[{'type':'address','indexed':True},{'type':'string','indexed':False}]}
    log={'topics':[topic,'0x'+'0'*63+'1'],'data':'0x'+word(32)+word(3)+('616263'+'00'*29)}
    assert r.abi_decode(log,abi)==(['0x'+'0'*39+'1','abc'],None)
