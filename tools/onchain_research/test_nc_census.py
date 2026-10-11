import http.client
import unittest
from unittest.mock import patch
from tools.onchain_research.evm_arb_census import Endpoint, RangeError, ResponseTooLarge, RANGE_HINTS, UNSUPPORTED_HINTS, RpcPool, evaluate_gate, is_dust, net_after_observed_failures

class CensusDefectFixtures(unittest.TestCase):
    def test_f1_too_big_is_range_hint(self):
        self.assertTrue(any(x in 'response is too big' for x in RANGE_HINTS))
        self.assertTrue(any(x in 'too big' for x in RANGE_HINTS))

    def test_f1_adaptive_split_completes_range(self):
        class P:
            def __init__(self): self.ep=Endpoint({'alias':'fixture','max_range':100,'rps':100},'https://invalid');self.eps=[self.ep];self.seen=[];self.ok=[]
            def _pick(self,*args): return self.ep,0
            def call(self,method,params):
                a=int(params[0]['fromBlock'],16);b=int(params[0]['toBlock'],16);self.seen.append((a,b))
                if b-a+1>20: raise RangeError('fixture: Response is too big')
                self.ok.append((a,b));return [{'block':x} for x in range(a,b+1)],self.ep
        p=P(); rows=RpcPool.get_logs(p,1,101,['topic'])
        self.assertEqual(len(rows),101);self.assertEqual(set(x['block'] for x in rows),set(range(1,102)))
        self.assertLessEqual(max(b-a+1 for a,b in p.ok),20)

    def test_f1_reduces_range_to_single_block_before_giving_up(self):
        class P:
            def __init__(self): self.ep=Endpoint({'alias':'fixture','max_range':20,'rps':100},'https://invalid');self.eps=[self.ep];self.ok=[]
            def _pick(self,*args):return self.ep,0
            def call(self,method,params):
                a=int(params[0]['fromBlock'],16);b=int(params[0]['toBlock'],16)
                if a!=b:raise RangeError('fixture: requested range too large')
                self.ok.append(a);return [{'block':a}],self.ep
        p=P(); rows=RpcPool.get_logs(p,1,4,['topic'])
        self.assertEqual(sorted(x['block'] for x in rows),[1,2,3,4]);self.assertEqual(sorted(p.ok),[1,2,3,4])

    def test_arc_address_topic_map_separates_v4_manager_and_v3_pool_filters(self):
        from tools.onchain_research.evm_arb_census import stage1,SWAP_TOPICS
        from pathlib import Path
        import tempfile
        class P:
            def __init__(self):self.calls=[]
            def get_logs(self,a,b,topics,addresses):self.calls.append((topics,addresses));return []
            def reserve_disk(self,n):pass
        # Use the designated external data volume for this raw cache fixture.
        import os
        raw=Path('/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/nc/20261011T055925Z/test_artifacts')/f'topic_map_case_{os.getpid()}'
        manager='0x'+'1'*40;pool='0x'+'2'*40
        v4=next(t for t,k in SWAP_TOPICS.items() if k=='uniswapv4');v3=next(t for t,k in SWAP_TOPICS.items() if k=='v3like')
        p=P();stage1(p,1,1,raw,1,addresses=[manager,pool],address_topics={manager:[v4],pool:[v3]})
        self.assertEqual({x[0][0] for x in p.calls},{v4,v3})
        self.assertEqual({x[1][0] for x in p.calls},{manager,pool})

    def test_f2_incomplete_read_is_http_exception_and_marked_truncated(self):
        self.assertTrue(issubclass(http.client.IncompleteRead, http.client.HTTPException))
        ep=Endpoint({'alias':'fixture','rps':100},'https://example.invalid')
        pool=RpcPool.__new__(RpcPool); pool.eps=[ep]; pool.cfg={}; pool.ua='test'; pool.skipped=[]; pool.fallbacks=[]; pool._fb_seen=set(); pool.lock=__import__('threading').Lock(); pool.quiet=True; pool.max_requests=4; pool.request_count=0
        with patch.object(pool,'_http',side_effect=http.client.IncompleteRead(b'{"partial":',12)), patch('tools.onchain_research.evm_arb_census.time.sleep'):
            with self.assertRaises(RangeError): pool.call('eth_getLogs',[{}],max_attempts=1)
        self.assertEqual(ep.last_error['type'],'IncompleteRead')
        self.assertTrue(ep.last_error['truncated'])

    def test_f1_oversize_rpc_response_becomes_range_error(self):
        ep=Endpoint({'alias':'fixture','rps':100},'https://example.invalid')
        pool=RpcPool.__new__(RpcPool);pool.eps=[ep];pool.cfg={};pool.ua='test';pool.skipped=[];pool.fallbacks=[];pool._fb_seen=set();pool.lock=__import__('threading').Lock();pool.quiet=True;pool.max_requests=2;pool.request_count=0
        with patch.object(pool,'_http',side_effect=ResponseTooLarge('oversize')):
            with self.assertRaises(RangeError):pool.call('eth_getLogs',[{}],max_attempts=1)
        self.assertTrue(ep.last_error['truncated'])

    def test_f3_chain_specific_small_spans(self):
        import json
        with open('tools/onchain_research/nc_rpc_pools.json') as f: c=json.load(f)['chains']
        self.assertEqual(c['999']['endpoints'][0]['max_range'],50)
        self.assertEqual(c['143']['endpoints'][0]['max_range'],50)
        self.assertEqual(c['146']['endpoints'][0]['max_range'],500)
        self.assertEqual(c['100']['endpoints'][0]['max_range'],1000)
        self.assertEqual(c['5042']['endpoints'][0]['max_range'],10000)
        self.assertEqual(c['8453']['endpoints'][0]['max_range'],40)

    def test_arc_pool_created_address_decode(self):
        from tools.onchain_research.nc_arc_prepare import POOL_CREATED, decode_pool_created
        address='1234567890abcdef1234567890abcdef12345678'
        log={'topics':[POOL_CREATED,'0x'+'0'*64,'0x'+'0'*64,'0x'+'0'*64],
             'data':'0x'+(60).to_bytes(32,'big').hex()+bytes.fromhex(address).rjust(32,b'\0').hex()}
        self.assertEqual(decode_pool_created(log),'0x'+address)
        self.assertIsNone(decode_pool_created({'topics':[POOL_CREATED],'data':'0x'}))

    def test_f4_only_explicit_method_absence_is_disable_hint(self):
        self.assertIn('method not found',UNSUPPORTED_HINTS)
        self.assertNotIn('not available',UNSUPPORTED_HINTS)
        self.assertNotIn('not supported',UNSUPPORTED_HINTS)

    def test_f4_transient_error_does_not_permanently_disable_method(self):
        ep=Endpoint({'alias':'fixture','rps':100},'https://example.invalid')
        pool=RpcPool.__new__(RpcPool);pool.eps=[ep];pool.cfg={};pool.ua='test';pool.skipped=[];pool.fallbacks=[];pool._fb_seen=set();pool.lock=__import__('threading').Lock();pool.quiet=True;pool.max_requests=5;pool.request_count=0
        with patch.object(pool,'_http',return_value={'error':{'code':-32000,'message':'historical data unavailable'}}):
            with self.assertRaises(Exception):pool.call('eth_getBlockByNumber',['0x1',False],max_attempts=1)
        self.assertNotIn('eth_getBlockByNumber',ep.disabled_methods)
        pool.request_count=0
        with patch.object(pool,'_http',return_value={'error':{'code':-32601,'message':'method not found'}}):
            with self.assertRaises(Exception):pool.call('eth_getBlockByNumber',['0x1',False],max_attempts=1)
        self.assertIn('eth_getBlockByNumber',ep.disabled_methods)

    def test_m9_positive_minimum_and_gas_threshold_flip(self):
        self.assertTrue(is_dust(0.004,0.01,0.0))
        self.assertFalse(is_dust(0.02,0.01,0.0))
        self.assertTrue(is_dust(0.02,0.01,0.03))

    def test_m10_failure_fee_changes_net_and_unknown_not_zero(self):
        self.assertEqual(net_after_observed_failures(4.0,1.25),2.75)
        self.assertIsNone(net_after_observed_failures(4.0,None))

    def test_judgment_flip_and_degenerate_exclusion(self):
        self.assertEqual(evaluate_gate(24,30,900,500,20,0.5,'COMPLETE')['status'],'PASS')
        self.assertEqual(evaluate_gate(24,30,900,200,6.6,0.5,'COMPLETE')['status'],'STOP')
        self.assertEqual(evaluate_gate(24,30,900,500,20,0.6,'COMPLETE')['status'],'STOP')
        self.assertEqual(evaluate_gate(24,30,900,500,20,0.7,'PARTIAL','COMPLETE')['status'],'STOP')
        self.assertEqual(evaluate_gate(24,30,900,500,20,0.7,'PARTIAL','PARTIAL')['status'],'UNKNOWN_PARTIAL_COVERAGE')
        d=evaluate_gate(1,10,900,500,20,0.5,'COMPLETE')
        self.assertEqual(d['status'],'DEGENERATE');self.assertTrue(d['excluded_from_total'])
        self.assertEqual(evaluate_gate(24,30,900,500,20,0.5,'PARTIAL')['status'],'UNKNOWN_PARTIAL_COVERAGE')

    def test_request_and_disk_budgets_stop_at_boundaries(self):
        ep=Endpoint({'alias':'fixture','rps':100},'https://example.invalid')
        pool=RpcPool.__new__(RpcPool);pool.eps=[ep];pool.cfg={};pool.ua='test';pool.skipped=[];pool.fallbacks=[];pool._fb_seen=set();pool.lock=__import__('threading').Lock();pool.quiet=True;pool.max_requests=1;pool.request_count=0;pool.max_bytes=5;pool.disk_used=0;pool.disk_lock=__import__('threading').Lock()
        with patch.object(pool,'_http',return_value={'result':'0x1'}):
            self.assertEqual(pool.call('eth_blockNumber',[])[0],'0x1')
            with self.assertRaises(Exception):pool.call('eth_blockNumber',[])
        with self.assertRaises(Exception):pool.reserve_disk(6)
        self.assertEqual(pool.request_count,1);self.assertEqual(pool.disk_used,0)

    def test_global_ledger_survives_pool_restart_and_deadline_blocks_next_request(self):
        import json,os,time
        from pathlib import Path
        ledger=Path('/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/nc/20261011T055925Z/test_artifacts')/f'rpc_ledger_{os.getpid()}.json'
        ledger.parent.mkdir(parents=True,exist_ok=True);ledger.write_text('{"requests_used":0}\n')
        def pool():
            p=RpcPool.__new__(RpcPool);p.eps=[Endpoint({'alias':'fixture','rps':100},'https://invalid')];p.cfg={};p.ua='test';p.skipped=[];p.fallbacks=[];p._fb_seen=set();p.lock=__import__('threading').Lock();p.quiet=True;p.max_requests=1;p.request_count=0;p.max_bytes=16;p.disk_used=0;p.disk_lock=__import__('threading').Lock();p.request_ledger=ledger;p.deadline_epoch=None;return p
        first=pool()
        with patch.object(first,'_http',return_value={'result':'0x1'}):self.assertEqual(first.call('eth_blockNumber',[])[0],'0x1')
        second=pool()
        with patch.object(second,'_http',return_value={'result':'0x1'}):
            with self.assertRaises(Exception):second.call('eth_blockNumber',[])
        self.assertEqual(json.loads(ledger.read_text())['requests_used'],1)
        second.deadline_epoch=time.time()-1
        with self.assertRaises(Exception):second.call('eth_blockNumber',[])

if __name__=='__main__': unittest.main()
