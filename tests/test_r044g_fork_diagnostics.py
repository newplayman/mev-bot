import json
import pytest
from tools.r044g_fork_diagnostics import (StopRun, classify_result, classify_watchlist,
    make_requests, pair_responses, fork_clusters, MAX_ELEMENTS, MAX_BATCH, MAX_WORKERS)

def test_six_and_seven_word_results_are_preserved_without_f7_gate():
    a=classify_result('eth_call',{'id':1,'result':'0x'+'11'*32*6})
    b=classify_result('eth_call',{'id':2,'result':'0x'+'22'*32*7})
    assert (a['status'],a['word_count'],a['shape'])==('OK',6,'6_WORD')
    assert (b['status'],b['word_count'],b['shape'])==('OK',7,'7_WORD')

def test_revert_is_diagnostic_and_original_error_survives():
    err={'code':3,'message':'execution reverted','data':'0xdead'}
    got=classify_result('eth_call',{'id':4,'error':err})
    assert got=={'status':'REVERT','error':err}

def test_empty_code_is_distinct_from_nonempty_code():
    assert classify_result('eth_getCode',{'id':1,'result':'0x'})['status']=='EMPTY_CODE'
    assert classify_result('eth_getCode',{'id':2,'result':'0x6000'})['bytecode_bytes']==2

def test_bad_factory_pool_address_is_counted_and_never_requested():
    pools,counts=classify_watchlist({'pools':{'0x1234':{'pool':'0x1234','is_v3':True,'is_v4':False}}})
    assert pools==[] and counts['invalid_address']==1

def test_out_of_order_response_pairs_by_id():
    req=[{'id':1,'method':'eth_blockNumber'},{'id':2,'method':'eth_chainId'}]
    got=pair_responses(req,[{'jsonrpc':'2.0','id':2,'result':'0x1237'},{'jsonrpc':'2.0','id':1,'result':'0x1'}])
    assert [x['response']['id'] for x in got]==[1,2]

@pytest.mark.parametrize('responses',[ [{'id':99,'result':'0x1'}], [{'id':1,'result':'0x1'},{'id':1,'result':'0x2'}], [{'id':1,'result':'0x1'}] ])
def test_id_integrity_failures_stop(responses):
    req=[{'id':1,'method':'a'},{'id':2,'method':'b'}]
    with pytest.raises(StopRun): pair_responses(req,responses)

def test_http_429_is_no_retry_stop():
    # Transport adapter maps HTTP 429 into this terminal diagnostic; no retry loop exists.
    from tools.r044g_fork_diagnostics import http_batch
    import urllib.error
    def forbidden(*a,**k): raise urllib.error.HTTPError('x',429,'rate limited',{},None)
    import tools.r044g_fork_diagnostics as m
    old=m.urllib.request.urlopen; m.urllib.request.urlopen=forbidden
    try:
        with pytest.raises(StopRun,match='HTTP_STATUS_429'): http_batch('http://offline.invalid',[],1)
    finally: m.urllib.request.urlopen=old

def test_budget_and_concurrency_are_hard_caps():
    assert (MAX_ELEMENTS,MAX_BATCH,MAX_WORKERS)==(2048,50,8)
    pools=[{'address':f'0x{i:040x}'} for i in range(600)]
    req=make_requests(pools,'latest')
    assert len(req)==2403 and req[:3][0]['method']=='eth_chainId'
    # Caller truncates at cap, must report UNKNOWN coverage.
    assert len(req[:MAX_ELEMENTS])==2048 and len(req[:MAX_ELEMENTS])<len(req)

def test_cancel_stop_and_fake_fixture_have_no_network_pass():
    from tools.r044g_fork_diagnostics import check_cancel, fake_fixture
    import tempfile, os
    assert os.environ.get('TMPDIR')
    with tempfile.TemporaryDirectory(dir=os.environ['TMPDIR']) as d:
        stop=os.path.join(d,'STOP'); open(stop,'w').write('stop')
        with pytest.raises(StopRun,match='CANCEL_STOP'): check_cancel(stop)
    f=fake_fixture()
    assert f['network_pass'] is False
    assert f['observed']['slot0_6_word']['status']=='OK'
    assert f['observed']['slot0_7_word']['status']=='OK'
    assert f['observed']['slot0_revert']['status']=='REVERT'
    assert f['edge_coverage']['http_429']=='UNKNOWN_STOP_NO_RETRY'
    assert f['edge_coverage']['budget_over_cap']=='COVERAGE_UNKNOWN_TRUNCATED'
    assert f['edge_coverage']['cancel_stop']=='CANCEL_STOP'


def test_cluster_key_uses_factory_slot0_globalstate_and_code_sha():
    def row(probe, status, val, pool='0x'+'aa'*20):
        return {'pool':pool,'probe':probe,'status':status,'result':val}
    ok={'status':'OK','return_hex':'0x'+'0'*24+'11'*20,'return_bytes':32,'word_count':1,'shape':'OTHER_LENGTH','bytecode_keccak256':'abc','bytecode_bytes':2}
    rows=[]
    for pool in ('0x'+'aa'*20,'0x'+'bb'*20):
        rows += [row('factory','OK',ok,pool),row('slot0','OK',{'status':'OK','return_bytes':192,'word_count':6,'shape':'6_WORD'},pool),row('globalState','OK',{'status':'OK','return_bytes':192,'word_count':6,'shape':'6_WORD'},pool),row('code','OK',ok,pool)]
    result=fork_clusters(rows)
    assert result['cluster_count']==1 and result['observed_pool_count']==2


def test_factory_return_requires_canonical_nonzero_address_word():
    pool='0x'+'cc'*20
    bad={'pool':pool,'probe':'factory','status':'OK','result':{'return_hex':'0x'+'01'*32}}
    result=fork_clusters([bad])
    assert result['clusters'][0]['dimensions']['factory']['valid_address'] is False
    assert result['clusters'][0]['dimensions']['factory']['address'] is None


def test_ethereum_keccak256_empty_vector():
    from tools.r044g_fork_diagnostics import keccak256
    assert keccak256(b'').hex()=='c5d2460186f7233c927e7db2dcc703c0e500b653ca82273b7bfad8045d85a470'
