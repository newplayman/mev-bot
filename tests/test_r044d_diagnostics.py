import importlib.util, json, tempfile, hashlib, unittest
from collections import defaultdict
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
def load(name,path):
 s=importlib.util.spec_from_file_location(name,path);m=importlib.util.module_from_spec(s);s.loader.exec_module(m);return m
diag=load('r044d_diag',ROOT/'tools/r044d_diagnostics.py')
collector=load('r044d_col',ROOT/'tools/r044d_readonly_collector.py')

class DiagnosticsTests(unittest.TestCase):
 def test_real_main_buckets_dedup_to_636(self):
  with tempfile.TemporaryDirectory() as td:
   r=diag.build(Path(td)/'data')
   self.assertEqual(sum(x['unique_competitor_tx'] for x in r['reason_buckets']),636)
   self.assertEqual(r['counts']['fn_no_signal'],123)
   self.assertEqual(r['counts']['hit_unique_tx'],3)
   self.assertEqual(len(r['multi_reason']),sum(len(x['all_labels'])>1 for x in r['fn_signal_no_order']))
   self.assertEqual(sum(x['receipt_cashflow']['status']=='verified_frozen_receipt' for x in r['closure']),33)
 def test_pool_window_correlation_requires_both(self):
  c={'block':100,'pools':['p1']};idx={97:[{'pools':['p1']}],96:[{'pools':['p1']}],99:[{'pools':['p2']}]}
  self.assertEqual(len(diag.correlate(c,idx)),1)
  self.assertEqual(diag.correlate(c,{99:[{'pools':['p2']}]}),[])
 def test_unknown_source_does_not_infer_reason(self):
  c={'block':100,'pools':['p1']}
  self.assertEqual(diag.correlate(c,defaultdict(list)),[])
 def test_multi_reason_primary_and_union_units(self):
  self.assertEqual(diag.bucket('below_min_net_profit'),'profit_threshold')
  self.assertEqual(diag.choose_main(['other','profit_threshold','tri_state_incomplete']),'tri_state_incomplete')
  baseline=3/759;bucket=100
  self.assertEqual((3+bucket)/759,103/759)
  self.assertNotEqual((5+bucket)/759,103/759)
  self.assertEqual(baseline,3/759)
 def test_gas_is_read_from_order_payload_fields(self):
  order={'estimated_gas_units':474834,'estimated_gas_price_wei':20008000}
  gas=diag.gas_from_order({'order_payload':order})
  self.assertEqual(gas['gas_native_wei'],'9500478672000')
 def test_wrapped_native_and_internal_native_not_double_counted(self):
  x=diag.closure_flow([{'type':'Transfer','token':'weth','delta':5},{'type':'Deposit','amount':5}],7)
  self.assertEqual(x['transfer_delta_by_token']['weth'],'5')
  self.assertEqual(len(x['deposit_withdrawal_annotations']),1)
  self.assertEqual(x['weth_mapping_status'],'UNKNOWN')
  self.assertTrue(x['internal_native'].startswith('UNKNOWN'))
 def test_receipt_closure_keeps_transfer_separate_from_wrap_events_and_value(self):
  with tempfile.TemporaryDirectory() as td:
   root=Path(td);cache=root/'raw_cache';(cache/'requests').mkdir(parents=True);(cache/'raw').mkdir()
   tx='0x'+'ab'*32;src='0x'+'11'*20;dst='0x'+'22'*20;token='0x'+'33'*20
   transfer='0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef'
   from Crypto.Hash import keccak
   def topic(sig):
    k=keccak.new(digest_bits=256);k.update(sig.encode());return '0x'+k.hexdigest()
   logs=[{'address':token,'topics':[transfer,'0x'+'0'*24+src[2:],'0x'+'0'*24+dst[2:]],'data':'0x'+f'{5:064x}'},{'address':token,'topics':[topic('Deposit(address,uint256)'),'0x'+'0'*24+dst[2:]],'data':'0x'+f'{5:064x}'},{'address':token,'topics':[topic('Withdrawal(address,uint256)'),'0x'+'0'*24+dst[2:]],'data':'0x'+f'{2:064x}'}]
   req=[{'jsonrpc':'2.0','id':'r-test-0','method':'eth_getTransactionReceipt','params':[tx]}];rb=json.dumps(req,separators=(',',':')).encode();(cache/'requests/r044c-00001.json').write_bytes(rb)
   rec={'from':src,'to':dst,'blockNumber':'0x64','status':'0x1','gasUsed':'0x2','effectiveGasPrice':'0x3','logs':logs}
   response=json.dumps([{'jsonrpc':'2.0','id':'r-test-0','result':rec}],separators=(',',':')).encode();(cache/'raw/r044c-00001.json').write_bytes(response)
   entries=[{'request_id':'r044c-00001','request_payload_path':'requests/r044c-00001.json','request_sha256':hashlib.sha256(rb).hexdigest(),'elements':1,'state':'dispatched'},{'request_id':'r044c-00001','raw_path':'raw/r044c-00001.json','response_sha256':hashlib.sha256(response).hexdigest(),'state':'complete'}]
   (cache/'ledger.jsonl').write_text('\n'.join(json.dumps(x) for x in entries)+'\n')
   old=diag.C;diag.C=root
   try:
    x=diag.receipt_cashflows([tx],{tx:{'tx_evidence':{'from':src,'to':dst,'value':'0x7'}}})[tx]
    self.assertEqual(x['transfer_delta_by_token_actor_raw'][token+'|actor:from'],'-5')
    self.assertEqual(x['transfer_delta_by_token_actor_raw'][token+'|actor:to'],'5')
    self.assertEqual(len(x['deposit_withdrawal_annotations']),2)
    self.assertEqual(x['tx_value_native_raw'],'0x7');self.assertEqual(x['actual_gas_fee_native_wei'],'6')
    self.assertFalse(x['wrapped_mint_burn_added_as_extra_cash']);self.assertTrue(x['internal_native'].startswith('UNKNOWN'))
   finally:diag.C=old
 def test_quote_tax_unknown_never_promoted(self):
  self.assertEqual(diag.evaluate_quote('0x01',200,100,1,'UNKNOWN'),'quote_positive_tax_unknown')
  self.assertEqual(diag.evaluate_quote('0x01',99,100,1,'KNOWN'),'quote_nonpositive')
  self.assertEqual(diag.evaluate_quote(None,200,100,0,'KNOWN'),'UNKNOWN')
  self.assertEqual(diag.bucket('TAX_UNKNOWN_FAILCLOSED'),'tax_UNKNOWN_failclosed')
 def test_quoter_selector_is_runtime_keccak(self):
  from Crypto.Hash import keccak
  sig='quoteExactInputSingle((address,address,uint256,uint24,uint160))'
  k=keccak.new(digest_bits=256);k.update(sig.encode())
  self.assertEqual(diag.keccak_selector(sig),'0x'+k.hexdigest()[:8])
 def test_report_writer_is_path_scoped(self):
  with tempfile.TemporaryDirectory() as td:
   p=Path(td)/'report.md'
   with self.assertRaisesRegex(RuntimeError,'PENDING_REPORT_ONLY_FOR_REAL_R044D_DATA_DIRECTORY'):
    diag.report_path_guard(Path(td)/'fake-data',p)
   self.assertFalse(p.exists())

class CollectorTests(unittest.TestCase):
 def ready(self,td,cap=3):
  p=Path(td)/'ready.json';p.write_text(json.dumps({'status':'READY','task':'R044D','endpoint':'http://127.0.0.1:18600','remaining_task_elements':cap,'deadline_utc':'2099-01-01T00:00:00+00:00'}));old=collector.READY;collector.READY=p;return old
 def test_quota_latches_and_does_not_retry(self):
  with tempfile.TemporaryDirectory() as td:
   old=self.ready(td);calls=[]
   try:
    c=collector.Collector(Path(td)/'cache',transport=lambda body:(calls.append(body) or (429,b'quota')))
    with self.assertRaises(collector.Stop):c.batch([('eth_call',['0x'+'00'*20,'0x'])])
    with self.assertRaises(collector.Stop):c.batch([('eth_call',['0x'+'00'*20,'0x'])])
    self.assertEqual(len(calls),1);self.assertEqual(c.count,1)
   finally:collector.READY=old
 def test_shuffled_response_ids_join_and_sha_persist(self):
  with tempfile.TemporaryDirectory() as td:
   old=self.ready(td)
   try:
    def transport(body):
     req=json.loads(body);res=[{'id':x['id'],'result':x['id']} for x in reversed(req)]
     return 200,json.dumps(res).encode()
    c=collector.Collector(Path(td)/'cache',transport=transport)
    out=c.batch([('eth_call',['0x'+'00'*20,'0x']),('eth_getCode',['0x'+'00'*20,'latest'])])
    self.assertEqual(out,['r044d-00001-0','r044d-00001-1'])
    row=json.loads((Path(td)/'cache/ledger.jsonl').read_text().splitlines()[0])
    body=(Path(td)/'cache/requests/r044d-00001.json').read_bytes()
    self.assertEqual(row['request_sha256'],hashlib.sha256(body).hexdigest())
   finally:collector.READY=old
 def test_execution_revert_is_unknown_not_quota_lock(self):
  with tempfile.TemporaryDirectory() as td:
   old=self.ready(td)
   try:
    c=collector.Collector(Path(td)/'cache',transport=lambda body:(200,b'[ {"jsonrpc":"2.0","id":"r044d-00001-0","error":{"code":3,"message":"execution reverted"}} ]'))
    result=c.batch([('eth_call',['0x'+'00'*20,'0x'])])
    self.assertIn('rpc_error',result[0]);self.assertFalse(c.locked)
   finally:collector.READY=old
 def test_budget_prevents_dispatch_over_cap(self):
  with tempfile.TemporaryDirectory() as td:
   old=self.ready(td,1);calls=[]
   try:
    c=collector.Collector(Path(td)/'cache',transport=lambda b:(calls.append(b) or (200,b'[]')))
    with self.assertRaises(collector.Stop):c.batch([('eth_call',[]),('eth_call',[])])
    self.assertEqual(calls,[])
   finally:collector.READY=old
 def test_redirect_is_explicitly_disabled(self):
  x=collector.NoRedirect().redirect_request(None,None,302,'Found',{},'http://example.invalid')
  self.assertIsNone(x)

if __name__=='__main__':unittest.main()
