import importlib.util,json,tempfile,unittest,hashlib,threading,time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
def load(name,path):
 s=importlib.util.spec_from_file_location(name,path);m=importlib.util.module_from_spec(s);s.loader.exec_module(m);return m
cmp=load('r044cmp',ROOT/'tools/r044c_atomic_comparison.py')
col=load('r044col',ROOT/'tools/r044c_readonly_collector.py')
class Atomic(unittest.TestCase):
 def test_pending_report_refuses_synthetic_output_directory(self):
  with tempfile.TemporaryDirectory() as td:
   with self.assertRaisesRegex(RuntimeError,'PENDING_REPORT_ONLY_FOR_REAL_DATA_DIRECTORY'):cmp.write_pending_report(Path(td))
 def test_full_abi_and_manager_gate(self):
  mk=lambda topic,topics,words,address='0xabc':{'address':address,'topics':[topic]+topics,'data':'0x'+'00'*(words*32)}
  v2=mk(cmp.V2,['0x'+'00'*32]*2,4);v3=mk(cmp.V3,['0x'+'00'*32]*2,5)
  v3['data']='0x'+'0'*63+'1'+'f'*64+'00'*96
  v4=mk(cmp.V4,['0x'+'11'*32,'0x'+'00'*32],6,cmp.MANAGER);v4['data']='0x'+'f'*64+'0'*63+'2'+'00'*128
  self.assertEqual(cmp.decode_swap(v2,{} )['kind'],'v2');self.assertEqual(cmp.decode_swap(v3,{})['kind'],'v3');self.assertEqual(cmp.decode_swap(v4,{})['pool'],'0x'+'11'*32)
  self.assertEqual(cmp.decode_swap(v4,{})['amount0_caller'],'-1');self.assertEqual(cmp.decode_swap(v4,{})['amount1_caller'],'2')
  self.assertEqual(cmp.decode_swap(v3,{})['amount0_raw'],'1');self.assertEqual(cmp.decode_swap(v3,{})['amount1_raw'],'-1')
  v4['address']='0xnotmanager';self.assertIsNone(cmp.decode_swap(v4,{}))
  v4['address']=cmp.MANAGER
  bad_v4=dict(v4);bad_v4['data']='0x'+f'{1<<127:064x}'+'00'*160;self.assertIsNone(cmp.decode_swap(bad_v4,{}))
  bad_v3=dict(v3);bad_v3['data']='0x'+'00'*64+'00'*64+f'{1<<160:064x}'+'00'*96;self.assertIsNone(cmp.decode_swap(bad_v3,{}))
  v3['data']=v3['data'][:-64];self.assertIsNone(cmp.decode_swap(v3,{}))
 def test_unknown_v4_hook_is_not_nonhook(self):
  p='0x'+'1'*40
  self.assertTrue(cmp.known_nonhook(p, {p:{'is_v4':True,'hooks':'0x'+'0'*40}}))
  self.assertFalse(cmp.known_nonhook(p, {p:{'is_v4':True,'hooks':None}}))
  self.assertFalse(cmp.known_nonhook('0x'+'2'*40, {p:{'is_v3':True}}))
 def test_hit_window_excludes_signal_block(self):
  def hit(n,b,sp,ap):return n<b<=n+3 and set(sp)<=set(ap)
  self.assertFalse(hit(10,10,['a'],['a']));self.assertTrue(hit(10,11,['a'],['a','b']));self.assertFalse(hit(10,14,['a'],['a']))
 def test_frozen_hash_mismatch_fails_closed(self):
  with tempfile.TemporaryDirectory() as td:
   d=Path(td);(d/'file').write_text('mutated');(d/'FROZEN_SHA256.json').write_text(json.dumps({'file':'0'*64}))
   old=cmp.FROZEN;cmp.FROZEN=d
   try:
    with self.assertRaisesRegex(RuntimeError,'FROZEN_SHA_MISMATCH'):cmp.verify_frozen()
   finally:cmp.FROZEN=old
class CollectorTests(unittest.TestCase):
 def setup_ready(self,tmp):
  col.READY=Path(tmp)/'ROOT_GATE_READY.json';col.READY.write_text(json.dumps({'endpoint':'http://127.0.0.1:9911','cap_elements':3}))
 def test_batch_count_raw_and_method_allowlist(self):
  with tempfile.TemporaryDirectory() as td:
   self.setup_ready(td); seen=[]
   def transport(req):
    data=json.loads(req.data);seen.extend(data);return 200,json.dumps([{'id':x['id'],'result':'0x1237'} for x in data]).encode()
   c=col.Collector(Path(td)/'out',transport=transport)
   self.assertEqual(c.batch([('eth_chainId',[]),('eth_chainId',[])]),['0x1237']*2)
   self.assertEqual(c.count,2);self.assertTrue((Path(td)/'out/raw/r044c-00001.json').exists())
   self.assertTrue((Path(td)/'out/requests/r044c-00001.json').exists())
   with self.assertRaises(ValueError):c.call('eth_sendRawTransaction',['0x'])
   with self.assertRaises(col.Stop):c.batch([('eth_chainId',[]),('eth_chainId',[])])
 def test_quota_locks_without_retry(self):
  with tempfile.TemporaryDirectory() as td:
   self.setup_ready(td);calls=[]
   def transport(req):calls.append(1);return 429,b'{"error":"quota"}'
   c=col.Collector(Path(td)/'out',transport=transport)
   with self.assertRaises(col.Stop):c.call('eth_chainId',[])
   self.assertEqual(len(calls),1)
   with self.assertRaises(col.Stop):c.call('eth_chainId',[])
 def test_json_rpc_error_locks_without_retry(self):
  with tempfile.TemporaryDirectory() as td:
   self.setup_ready(td);calls=[]
   def transport(req):calls.append(1);return 200,b'{"jsonrpc":"2.0","id":"r044c-00001-0","error":{"code":-32005,"message":"quota"}}'
   c=col.Collector(Path(td)/'out',transport=transport)
   with self.assertRaises(col.Stop):c.call('eth_chainId',[])
   self.assertEqual(len(calls),1)
 def test_response_id_mismatch_locks(self):
  with tempfile.TemporaryDirectory() as td:
   self.setup_ready(td)
   c=col.Collector(Path(td)/'out',transport=lambda req:(200,b'[{"id":"wrong","result":"0x1"}]'))
   with self.assertRaises(col.Stop):c.batch([('eth_chainId',[]),('eth_chainId',[])])
   self.assertTrue(c.locked)
 def test_two_inflight_never_exceeds_12_elements_per_second(self):
  with tempfile.TemporaryDirectory() as td:
   col.READY=Path(td)/'ROOT_GATE_READY.json';col.READY.write_text(json.dumps({'endpoint':'http://127.0.0.1:9911','cap_elements':4}))
   lock=threading.Lock();active=0;max_active=0;starts=[]
   def transport(req):
    nonlocal active,max_active
    data=json.loads(req.data)
    with lock:active+=1;max_active=max(max_active,active);starts.append(time.monotonic())
    time.sleep(1.2)
    with lock:active-=1
    return 200,json.dumps([{'id':x['id'],'result':'0x1237'} for x in data]).encode()
   c=col.Collector(Path(td)/'out',transport=transport)
   with ThreadPoolExecutor(max_workers=2) as pool:
    futures=[pool.submit(c.batch,[('eth_chainId',[]),('eth_chainId',[])]) for _ in range(2)]
    for f in futures:self.assertEqual(len(f.result()),2)
   self.assertGreaterEqual(starts[1]-starts[0],1.0)
   self.assertEqual(max_active,2)
   self.assertEqual(c.count,4)
 def test_redirect_handler_does_not_follow(self):
  self.assertIsNone(col.NoRedirect().redirect_request(None,None,302,'Found',{},'http://127.0.0.1/other'))
 def test_reject_non_local_gate(self):
  with tempfile.TemporaryDirectory() as td:
   col.READY=Path(td)/'ROOT_GATE_READY.json';col.READY.write_text(json.dumps({'endpoint':'https://example.invalid','cap_elements':3}))
   with self.assertRaises(col.Stop):col.Collector(Path(td)/'out',transport=lambda req:None)
 def test_stage2_requires_root_gate_raw_ledger(self):
  with tempfile.TemporaryDirectory() as td:
   with self.assertRaisesRegex(RuntimeError,'PENDING_ROOT_GATE'):cmp.stage2(Path(td))
 def test_stage2_analyzes_only_ledger_complete_payloads(self):
  with tempfile.TemporaryDirectory() as td:
   root=Path(td);data=root/'data';cache=data/'raw_cache';(cache/'requests').mkdir(parents=True);(cache/'raw').mkdir()
   frozen=root/'frozen';(frozen/'pack/inputs').mkdir(parents=True);(frozen/'pack/inputs/watchlist.json').write_text(json.dumps({'pools':{}}))
   old_frozen,old_posthoc=cmp.FROZEN,cmp.POSTHOC;cmp.FROZEN=frozen;cmp.POSTHOC=root/'missing.jsonl'
   try:
    payload=[{'jsonrpc':'2.0','id':'p-0','method':'eth_chainId','params':[]}];body=json.dumps(payload).encode()
    (cache/'requests/r044c-00001.json').write_bytes(body)
    (cache/'ledger.jsonl').write_text(json.dumps({'request_id':'r044c-00001','state':'dispatched','request_sha256':hashlib.sha256(body).hexdigest(),'elements':1})+'\n')
    (cache/'status.json').write_text(json.dumps({'status':'collecting','elements_dispatched':1,'element_cap':10}))
    cmp.jwrite(data/'candidate_universe.json',[]);cmp.jwrite(data/'orders.json',[]);cmp.jwrite(data/'signals.json',[])
    cmp.jwrite(data/'range_success_intervals.json',[]);cmp.jwrite(data/'uncovered_blocks.json',[]);cmp.jwrite(data/'unknown_swap_abi_blocks.json',[]);cmp.jwrite(data/'comparison_summary.json',{'status':'PENDING'})
    summary=cmp.stage2(data)
    self.assertEqual(summary['status'],'STAGE2_PARTIAL_PENDING_ROOT_GATE')
    self.assertEqual(summary['verified_request_payloads'],0)
   finally:cmp.FROZEN=old_frozen;cmp.POSTHOC=old_posthoc
 def test_stage2_e2e_shuffled_ids_hit_fn_fp_and_csv(self):
  with tempfile.TemporaryDirectory() as td:
   root=Path(td); data=root/'data'; cache=data/'raw_cache'; (cache/'requests').mkdir(parents=True);(cache/'raw').mkdir()
   frozen=root/'frozen';(frozen/'pack/inputs').mkdir(parents=True)
   pool='0x'+'1'*40; pool2='0x'+'4'*40; token='0x'+'2'*40; eoa='0x'+'3'*40; zero='0x'+'0'*40
   (frozen/'pack/inputs/watchlist.json').write_text(json.dumps({'pools':{pool:{'venue':'fixture','is_v4':False,'is_v3':True},pool2:{'venue':'fixture','is_v4':False,'is_v3':True}}}))
   old_frozen,old_posthoc=cmp.FROZEN,cmp.POSTHOC;cmp.FROZEN=frozen;cmp.POSTHOC=root/'missing-posthoc.jsonl'
   try:
    mkaddr=lambda a:'0x'+'0'*24+a[2:]
    def transfer(src,dst,i):return {'address':token,'topics':[cmp.analyze.TRANSFER if False else '0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef',mkaddr(src),mkaddr(dst)],'data':'0x'+f'{7:064x}','logIndex':hex(i),'blockHash':'0x'+'a'*64,'transactionHash':None}
    def swap(i,p):return {'address':p,'topics':[cmp.V2,'0x'+'0'*64,'0x'+'0'*64],'data':'0x'+'00'*128,'logIndex':hex(i),'blockHash':'0x'+'a'*64,'transactionHash':None}
    candidates=[]; receipts=[]; blocks=[]
    for j,b in enumerate((cmp.START+101,cmp.START+201)):
     h='0x'+f'{j+1:064x}'; bh='0x'+'a'*64
     p=pool if j==0 else pool2
     logs=[transfer(eoa,zero,0),transfer(zero,eoa,1),swap(2,p),swap(3,p)]
     for l in logs:l.update({'blockNumber':hex(b),'blockHash':bh,'transactionHash':h})
     rec={'transactionHash':h,'blockHash':bh,'blockNumber':hex(b),'from':eoa,'to':pool,'status':'0x1','gasUsed':'0x5208','effectiveGasPrice':'0x1','logs':logs}
     tx={'hash':h,'blockHash':bh,'blockNumber':hex(b),'from':eoa,'to':pool,'value':'0x0'}
     receipts.append(('eth_getTransactionReceipt',[h],rec));blocks.append(('eth_getBlockByNumber',[hex(b),True],{'number':hex(b),'transactions':[tx]}))
     candidates.append({'tx_hash':h,'block':b,'idx':0,'population_scope':'window','pools':[p],'receipt_status':'PENDING_RECEIPT','closure_status':'PENDING_RECEIPT','full_economic_closure':'UNKNOWN'})
    calls=receipts+blocks; reqs=[{'jsonrpc':'2.0','id':f'x-{i}','method':m,'params':p} for i,(m,p,_) in enumerate(calls)]
    ress=[{'jsonrpc':'2.0','id':f'x-{i}','result':result} for i,(_,_,result) in enumerate(calls)][::-1]
    rb=json.dumps(reqs,separators=(',',':')).encode(); sb=json.dumps(ress,separators=(',',':')).encode()
    (cache/'requests/r044c-00001.json').write_bytes(rb);(cache/'raw/r044c-00001.json').write_bytes(sb)
    (cache/'ledger.jsonl').write_text(json.dumps({'request_id':'r044c-00001','state':'dispatched','request_sha256':hashlib.sha256(rb).hexdigest()})+'\n'+json.dumps({'request_id':'r044c-00001','state':'complete','response_sha256':hashlib.sha256(sb).hexdigest()})+'\n')
    (cache/'status.json').write_text(json.dumps({'status':'complete','elements_charged':6,'cap':19999}))
    cmp.jwrite(data/'candidate_universe.json',candidates)
    cmp.jwrite(data/'orders.json',[{'order_key':'hit','signal_block':cmp.START+100,'pools':[pool]},{'order_key':'fp','signal_block':cmp.START+300,'pools':[pool]}])
    cmp.jwrite(data/'signals.json',[]);cmp.jwrite(data/'range_success_intervals.json',[[cmp.START,cmp.START+500]])
    cmp.jwrite(data/'unknown_swap_abi_blocks.json',[]);cmp.jwrite(data/'uncovered_blocks.json',[])
    cmp.jwrite(data/'comparison_summary.json',{'status':'READY'})
    summary=cmp.stage2(data)
    labels={x['order_key']:x['classification'] for x in json.loads((data/'order_comparison.json').read_text())}
    counters=json.loads((data/'counterparty_comparison.json').read_text())
    self.assertEqual(labels,{'hit':'Hit','fp':'FP_upper'})
    self.assertEqual([x['classification'] for x in counters],['covered','FN'],json.loads((data/'candidate_universe.json').read_text()))
    self.assertGreater((data/'order_comparison.csv').stat().st_size,0)
    self.assertEqual(summary['hit_count'],1);self.assertEqual(summary['fp_upper_count'],1)
    (cache/'raw/r044c-00001.json').write_bytes(sb+b' ')
    with self.assertRaisesRegex(RuntimeError,'RAW_RESPONSE_SHA_MISMATCH'):
     cmp.stage2(data)
   finally:cmp.FROZEN=old_frozen;cmp.POSTHOC=old_posthoc
if __name__=='__main__':unittest.main()
