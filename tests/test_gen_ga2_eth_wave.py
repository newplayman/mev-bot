import copy, hashlib, importlib.util, pathlib, unittest, base64, json, os, tempfile
from unittest.mock import patch

PATH=pathlib.Path(__file__).parents[1]/'tools/onchain_research/gen_ga2_eth_wave.py'
spec=importlib.util.spec_from_file_location('ga2',PATH); ga2=importlib.util.module_from_spec(spec); spec.loader.exec_module(ga2)

class BindingTests(unittest.TestCase):
    def test_request_reservation_response_binding_rejects_mutations(self):
        body=b'{"jsonrpc":"2.0","id":"r-1","result":"0x01"}'
        reservation={'request_id':'r-1','method':'eth_call','params':[{'to':'0x1'},'0x2'],'response_body_sha256':hashlib.sha256(body).hexdigest()}
        request={'id':'r-1','method':'eth_call','params':[{'to':'0x1'},'0x2']}; response={'jsonrpc':'2.0','id':'r-1','result':'0x01'}
        ga2.verify_binding(reservation,request,response,body)
        for mutate in ('response','params','id'):
            rr,qq,ss=copy.deepcopy(reservation),copy.deepcopy(request),copy.deepcopy(response)
            if mutate=='response': ss['result']='0x02'
            elif mutate=='params': qq['params'][1]='latest'
            else: ss['id']='wrong'
            with self.assertRaises(ValueError): ga2.verify_binding(rr,qq,ss,body)
    def test_persisted_request_and_raw_response_sha_binding(self):
        request={'jsonrpc':'2.0','id':'run-1','method':'eth_call','params':[{'to':'0x1'},'0x2']}
        response={'jsonrpc':'2.0','id':'run-1','result':'0x01'}; rb=json.dumps(request,separators=(',',':')).encode(); sb=json.dumps(response,separators=(',',':')).encode()
        reservation={'run':'run','request_id':'run-1','method':'eth_call','params':request['params'],'request_body_sha256':hashlib.sha256(rb).hexdigest()}
        record={'run_id':'run','request_id':'run-1','reservation_id':'run-1','method':'eth_call','params':request['params'],'request_body':rb.decode(),'request_body_sha256':hashlib.sha256(rb).hexdigest(),'response_id':'run-1','response_body':sb.decode(),'response_body_b64':base64.b64encode(sb).decode(),'response_body_sha256':hashlib.sha256(sb).hexdigest()}
        self.assertTrue(ga2.verify_record_binding(reservation,record))
        for field,value in [('request_id','wrong'),('params',[[], 'latest']),('response_id','wrong'),('response_body_sha256','0'*64)]:
            rr,dd=copy.deepcopy(reservation),copy.deepcopy(record)
            if field in ('request_id','response_id'): dd[field]=value
            elif field=='params': dd[field]=value
            else: dd[field]=value
            with self.assertRaises(ValueError): ga2.verify_record_binding(rr,dd)
    def test_raw_pointer_mutated_block_or_txidx_rejected(self):
        rows,meta=ga2.load_events(); e=rows[0]; pages=meta['raw_pages']
        self.assertEqual(ga2.verify_pointer(e,pages,meta['expected'])['tx_index'],e['tx_index'])
        for field in ('block','tx_index'):
            bad=dict(e); bad[field]=int(e[field])+1
            with self.assertRaises(ValueError): ga2.verify_pointer(bad,pages,meta['expected'])
    def test_cross_block_sort_is_canonical(self):
        logs=[{'blockNumber':'0x2','transactionIndex':'0x0','logIndex':'0x0','transactionHash':'b'},
              {'blockNumber':'0x1','transactionIndex':'0x9','logIndex':'0xf','transactionHash':'a'}]
        self.assertEqual([x['transactionHash'] for x in ga2.canonical_logs(logs)],['a','b'])
    def test_secret_redaction_is_recursive(self):
        sentinel='SENTINEL_RPC_SECRET_9137'; obj={'endpoint':'/v2/'+sentinel,'error':{'message':'bad '+sentinel},'raw':'0x'+sentinel}
        safe=ga2.clean(obj,sentinel)
        self.assertNotIn(sentinel,str(safe))
        persisted,redacted=ga2.guard_response_body(('response '+sentinel).encode(),sentinel)
        self.assertTrue(redacted); self.assertEqual(persisted,b'')
        self.assertEqual(ga2.guard_response_body(b'no-secret',sentinel),(b'no-secret',False))
    def test_rate_limit_and_log_range_stops_before_network(self):
        class Dummy: pass
        with self.assertRaises(RuntimeError): ga2.Client.call(Dummy(),'eth_getLogs',[{'fromBlock':'0x1','toBlock':'0xc'}])
        with self.assertRaises(RuntimeError): ga2.Client.call(Dummy(),'eth_sendRawTransaction',[])
    def test_http_429_is_reserved_then_stops_without_retry(self):
        root=pathlib.Path(tempfile.mkdtemp(dir=os.environ.get('TMPDIR'))); budget=root/'budget.jsonl'; budget.write_text('')
        class Response:
            status=429
            def __enter__(self): return self
            def __exit__(self,*args): return False
            def read(self): return b'{"jsonrpc":"2.0","id":"r","error":{"message":"rate limit"}}'
        c=ga2.Client('https://example.invalid/v2/redacted','secret',root/'out','run',budget)
        with patch('urllib.request.urlopen',return_value=Response()) as mocked:
            with self.assertRaisesRegex(RuntimeError,'RATE_LIMIT_STOP'): c.call('eth_call',[])
            self.assertEqual(mocked.call_count,1)
        reserved=[json.loads(x) for x in budget.read_text().splitlines()]
        self.assertEqual(len(reserved),1); self.assertEqual(reserved[0]['cu_reserved'],26)
    def test_budget_resume_uses_immutable_shared_journal(self):
        # Existing reservations are cumulative charges and are never reset.
        self.assertEqual(ga2.COST['eth_call'],26); self.assertEqual(ga2.LIMIT_CU,800000)
        self.assertEqual(ga2.reserved_cu([{'cu_reserved':34391},{'cu_reserved':26}]),34417)
    def test_direct_v3_selector_and_no_route_assumption(self):
        pool=ga2.v3_get_pool_calldata('0x'+'11'*20,'0x'+'22'*20,3000)
        quote=ga2.v3_quote_calldata('0x'+'11'*20,'0x'+'22'*20,3000,123)
        self.assertEqual(pool[:10],'0x1698ee82'); self.assertEqual(len(pool),10+64*3)
        self.assertEqual(quote[:10],'0xf7729d43'); self.assertEqual(len(quote),10+64*5)
        self.assertEqual(ga2.UNIV3_FACTORY.lower(),'0x1f98431c8ad98523631ae4a59f267346ea31f984')
    def test_integer_math_and_zero_debt(self):
        self.assertEqual(ga2.mul_div_up(5,3,2),8)
        self.assertEqual(ga2.calculate([0,0,10**18],[0,0,10**18,10**18,100,0],[0,0,0,0,915*10**15],10**36,0,100)['borrow_assets_raw'],'0')
        self.assertEqual(ga2.taylor(10**16,10),105166666666666666)

if __name__=='__main__': unittest.main()
